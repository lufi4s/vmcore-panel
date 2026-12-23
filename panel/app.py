"""VMCore panel: admin + customer web UI and REST API on top of KVM node agents."""
import hashlib
import ipaddress
import json
import os
import re
import secrets
import select
import sqlite3
import sys
import threading
import time
import uuid as uuidlib
from functools import wraps
from urllib.parse import urlsplit

from flask import Flask, g, jsonify, request, send_from_directory, session
from flask_sock import Sock
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

import config
import crypto
import engine
import mailer
import updates
from agentclient import Agent, AgentError
from db import VM_SQL, audit as db_audit, connect, init_db, qrow, qrows, tx
from engine import CapacityError, active_job, new_job, start_job

BASE = config.BASE
app = Flask(__name__, static_folder=os.path.join(BASE, "static"), static_url_path="/static")
sock = Sock(app)
if config.TRUSTED_PROXIES:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=config.TRUSTED_PROXIES, x_proto=config.TRUSTED_PROXIES)


def _secret():
    if os.environ.get("PANEL_SECRET"):
        return os.environ["PANEL_SECRET"]
    os.makedirs(config.DATA_DIR, exist_ok=True)
    f = os.path.join(config.DATA_DIR, ".panel_secret")
    if not os.path.exists(f):
        try:
            fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as h:
                h.write(secrets.token_hex(32))
        except FileExistsError:
            pass
    with open(f) as h:
        return h.read().strip()


app.secret_key = _secret()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=64 * 1024,
                  SESSION_COOKIE_SECURE=config.COOKIE_SECURE, PERMANENT_SESSION_LIFETIME=60 * 60 * 8)


# ------------------------------------------------------------------------- helpers
def db():
    if "db" not in g:
        g.db = connect()
    return g.db


@app.teardown_appcontext
def _close(_):
    c = g.pop("db", None)
    if c is not None:
        c.close()


def rows(sql, *a): return qrows(db(), sql, *a)
def row(sql, *a): return qrow(db(), sql, *a)
def execute(sql, *a): return db().execute(sql, a)


class ApiError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def is_admin():
    u = getattr(g, "user", None)
    return bool(u) and u["role"] == "admin"


@app.errorhandler(ApiError)
def _api_err(e): return jsonify(error=str(e)), e.code


@app.errorhandler(CapacityError)
def _cap_err(e):
    return jsonify(error=f"Insufficient capacity: {e}" if is_admin() else "No capacity available for this plan"), 409


@app.errorhandler(AgentError)
def _agent_err(e):
    # backend details are for admins only
    msg = f"Node: {e}" if is_admin() else "The server could not complete this request"
    return jsonify(error=msg), 502 if e.transient else (e.status if e.status in (404, 409) else 500)


@app.errorhandler(404)
def _404(_):
    if request.path.startswith("/api/"):
        return jsonify(error="not found"), 404
    return send_from_directory(app.static_folder, "app/index.html")


@app.after_request
def _headers(r):
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["Referrer-Policy"] = "same-origin"
    r.headers["Content-Security-Policy"] = ("default-src 'self'; script-src 'self' 'unsafe-inline'; "
                                            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
    if config.COOKIE_SECURE:
        r.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.path.startswith("/api/"):
        r.headers["Cache-Control"] = "no-store"
    return r


def body():
    d = request.get_json(silent=True)
    return d if isinstance(d, dict) else {}


def text(d, key, default=""):
    v = d.get(key)
    return str(v).strip() if v not in (None, "") else default


def need(d, *keys):
    for k in keys:
        if d.get(k) in (None, ""):
            raise ApiError(f"'{k}' is required")


def to_int(v, name, lo=0, hi=2 ** 40):
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ApiError(f"'{name}' must be a number") from None
    if not lo <= n <= hi:
        raise ApiError(f"'{name}' must be between {lo} and {hi}")
    return n


HOST_RE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
PASSWORD_RE = re.compile(r"[!#-&(-\[\]-_a-~]{10,72}")  # same rule as the node agent
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
SSH_KEY_RE = re.compile(r"(ssh-(rsa|ed25519)|ecdsa-sha2-nistp\d+|sk-ssh-ed25519@openssh\.com|"
                        r"sk-ecdsa-sha2-nistp256@openssh\.com) [A-Za-z0-9+/=]+( [^\r\n]*)?")
NAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,47}")


def genpass():
    return secrets.token_hex(9) + "aA1!"


def check_pw(pw):
    if not isinstance(pw, str) or not PASSWORD_RE.fullmatch(pw):
        raise ApiError("password must be 10-72 characters without spaces, quotes, backslashes or backticks")
    return pw


def check_key(k):
    k = (k or "").strip()
    if k and not SSH_KEY_RE.fullmatch(k):
        raise ApiError("invalid SSH public key (one single line, e.g. ssh-ed25519 AAAA...)")
    return k


def audit(action, target="", detail=""):
    u = getattr(g, "user", None)
    db_audit(db(), u["email"] if u else "anon", action, target, detail, request.remote_addr)


# ------------------------------------------------------------------------- auth
def token_hash(t): return hashlib.sha256(t.encode()).hexdigest()


def current_user():
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        t = row("select * from tokens where hash=?", token_hash(auth[7:].strip()))
        u = t and row("select * from users where id=? and active=1", t["user_id"])
        if u:
            execute("update tokens set last_used=current_timestamp where id=?", t["id"])
            g.via_token = True
        return u
    uid = session.get("uid")
    if not uid:
        return None
    u = row("select * from users where id=? and active=1", uid)
    if not u or session.get("epoch") != u["session_epoch"]:
        return None
    return u


@app.before_request
def _csrf():
    # Bearer-token requests carry no ambient credential, so they need no CSRF header.
    if request.path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS"):
        if request.headers.get("X-Requested-With") != "panel" \
                and not request.headers.get("Authorization", "").startswith("Bearer "):
            raise ApiError("bad request", 400)


def login_required(f):
    @wraps(f)
    def w(*a, **k):
        u = current_user()
        if not u:
            raise ApiError("login required", 401)
        g.user = u
        return f(*a, **k)
    return w


def admin_required(f):
    @wraps(f)
    @login_required
    def w(*a, **k):
        if g.user["role"] != "admin":
            raise ApiError("admin only", 403)
        return f(*a, **k)
    return w


def session_only():
    if getattr(g, "via_token", False):
        raise ApiError("sign in with a password for this action", 403)


_attempts, _alock = {}, threading.Lock()


def throttle(keys, ok=None, window=600):
    now = time.time()
    with _alock:
        for k in keys:
            limit = 50 if k.startswith("ip:") else 10
            n, t = _attempts.get(k, (0, now))
            if now - t > window:
                n, t = 0, now
            if ok is None and n >= limit:
                raise ApiError("too many attempts, try again later", 429)
            if ok is False:
                _attempts[k] = (n + 1, t)
            elif ok is True:
                _attempts.pop(k, None)


def me_json(u):
    return {k: u[k] for k in ("id", "email", "name", "role", "vm_limit")}


@app.get("/")
def index(): return send_from_directory(app.static_folder, "app/index.html")


@app.get("/console/<int:vid>")
def console_page(vid): return send_from_directory(app.static_folder, "console.html")


@app.post("/api/login")
def login():
    d = body()
    email = text(d, "email").lower()
    keys = [f"ip:{request.remote_addr}", f"em:{email}"]
    throttle(keys)
    u = row("select * from users where email=? and active=1", email)
    if not u or not check_password_hash(u["password_hash"], str(d.get("password") or "")):
        throttle(keys, ok=False)
        db_audit(db(), email or "anon", "login_failed", ip=request.remote_addr)
        raise ApiError("wrong email or password", 401)
    throttle(keys, ok=True)
    session.clear()
    session.permanent = True
    session.update(uid=u["id"], epoch=u["session_epoch"], sid=secrets.token_hex(8))
    db_audit(db(), email, "login", ip=request.remote_addr)
    return jsonify(me_json(u))


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
@login_required
def me(): return jsonify(me_json(g.user))


@app.post("/api/me/password")
@login_required
def me_password():
    session_only()
    d = body()
    if not check_password_hash(g.user["password_hash"], str(d.get("current") or "")):
        raise ApiError("current password is wrong")
    execute("update users set password_hash=?, session_epoch=session_epoch+1 where id=?",
            generate_password_hash(check_pw(d.get("new"))), g.user["id"])
    execute("delete from tokens where user_id=?", g.user["id"])
    session["epoch"] = g.user["session_epoch"] + 1  # keep this session, end every other one
    audit("password_changed", g.user["id"])
    return jsonify(ok=True)


@app.get("/api/tokens")
@login_required
def tokens_list():
    return jsonify(rows("select id,name,created,last_used from tokens where user_id=? order by id", g.user["id"]))


@app.post("/api/tokens")
@login_required
def tokens_add():
    session_only()
    if row("select count(*) c from tokens where user_id=?", g.user["id"])["c"] >= 10:
        raise ApiError("token limit reached")
    t = "vmc_" + secrets.token_urlsafe(32)
    execute("insert into tokens(user_id,name,hash) values(?,?,?)", g.user["id"], text(body(), "name", "api")[:60],
            token_hash(t))
    audit("token_created")
    return jsonify(token=t)


@app.delete("/api/tokens/<int:tid>")
@login_required
def tokens_del(tid):
    execute("delete from tokens where id=? and user_id=?", tid, g.user["id"])
    audit("token_revoked", tid)
    return jsonify(ok=True)


# ------------------------------------------------------------------------- nodes
def get_node(nid):
    n = row("select * from nodes where id=?", nid)
    if not n:
        raise ApiError("node not found", 404)
    return n


def node_fields(d, partial=False):
    if not partial:
        need(d, "name", "url", "key", "fingerprint", "bridge")
    out = {}
    for k in ("name", "url", "bridge", "verify_mode"):
        if text(d, k):
            out[k] = text(d, k)
    if "url" in out and not re.fullmatch(r"https://[A-Za-z0-9.\-\[\]:]+", out["url"]):
        raise ApiError("url must look like https://host:8765")
    if out.get("verify_mode") not in (None, "tcp", "none"):
        raise ApiError("verify_mode must be 'tcp' or 'none'")
    if text(d, "fingerprint"):
        out["fingerprint"] = text(d, "fingerprint").replace(":", "").lower()
        if not re.fullmatch(r"[0-9a-f]{64}", out["fingerprint"]):
            raise ApiError("fingerprint must be the SHA-256 of the agent certificate")
    if text(d, "key"):
        if len(text(d, "key")) < 32:
            raise ApiError("agent key is too short")
        out["key"] = crypto.enc(text(d, "key"))
    for k in ("ram_reserve_mb", "disk_reserve_gb"):
        if d.get(k) not in (None, ""):
            out[k] = to_int(d[k], k)
    for k in ("ram_ratio", "cpu_ratio"):
        if d.get(k) not in (None, ""):
            try:
                out[k] = float(d[k])
            except ValueError:
                raise ApiError(f"'{k}' must be a number") from None
    if "enabled" in d:
        out["enabled"] = 1 if d["enabled"] else 0
    return out


@app.get("/api/nodes")
@admin_required
def nodes_list():
    return jsonify([{k: v for k, v in n.items() if k != "key"} for n in rows("select * from nodes order by id")])


@app.post("/api/nodes")
@admin_required
def nodes_add():
    f = node_fields(body())
    try:
        cur = db().execute(f"insert into nodes({','.join(f)}) values({','.join('?' * len(f))})", list(f.values()))
    except sqlite3.IntegrityError:
        raise ApiError("node name already exists") from None
    audit("node_added", cur.lastrowid, f["name"])
    return jsonify(id=cur.lastrowid)


@app.put("/api/nodes/<int:nid>")
@admin_required
def nodes_edit(nid):
    get_node(nid)
    f = node_fields(body(), partial=True)
    if f:
        db().execute(f"update nodes set {','.join(k + '=?' for k in f)} where id=?", [*f.values(), nid])
        audit("node_edited", nid, ",".join(k for k in f if k != "key"))
    return jsonify(ok=True)


@app.delete("/api/nodes/<int:nid>")
@admin_required
def nodes_del(nid):
    if row("select 1 from vms where node_id=?", nid):
        raise ApiError("node still has VMs")
    execute("delete from nodes where id=?", nid)
    audit("node_deleted", nid)
    return jsonify(ok=True)


@app.get("/api/nodes/<int:nid>/health")
@admin_required
def nodes_health(nid): return jsonify(Agent(get_node(nid)).call("GET", "/v1/health"))


@app.post("/api/nodes/<int:nid>/sync-images")
@admin_required
def nodes_sync(nid):
    n = get_node(nid)
    state = Agent(n).call("POST", "/v1/images/sync", {})
    added = engine.refresh_images(db(), n)
    audit("images_sync", nid)
    return jsonify(added=added, running=state.get("running", False))


@app.get("/api/nodes/<int:nid>/image-status")
@admin_required
def nodes_image_status(nid):
    n = get_node(nid)
    r = Agent(n).call("GET", "/v1/images")
    engine.refresh_images(db(), n)
    return jsonify(r["sync"])


# ------------------------------------------------------------------------- images / plans / catalog
@app.get("/api/images")
@login_required
def images_list():
    if is_admin():
        return jsonify(rows("select i.*, n.name node_name from images i join nodes n on n.id=i.node_id "
                            "order by i.node_id, i.key"))
    return jsonify(rows("select id,node_id,key,distro,version,label,type from images where enabled=1 order by key"))


@app.put("/api/images/<int:iid>")
@admin_required
def images_edit(iid):
    d = body()
    if text(d, "label"):
        execute("update images set label=? where id=?", text(d, "label")[:80], iid)
    if "enabled" in d:
        execute("update images set enabled=? where id=?", 1 if d["enabled"] else 0, iid)
    return jsonify(ok=True)


def plan_fields(d):
    need(d, "name", "cores", "ram", "disk")
    return (text(d, "name"), to_int(d["cores"], "cores", 1, 256), to_int(d["ram"], "ram", 256, 4 * 1024 * 1024),
            to_int(d["disk"], "disk", 1, 65536), to_int(d.get("net_mbps") or 0, "net_mbps", 0, 100000),
            to_int(d.get("iops") or 0, "iops", 0, 10 ** 7), to_int(d.get("bandwidth_gb") or 0, "bandwidth_gb"),
            1 if d.get("public", True) else 0)


@app.get("/api/plans")
@login_required
def plans_list():
    return jsonify(rows("select * from plans" + ("" if is_admin() else " where public=1") + " order by cores, ram"))


@app.post("/api/plans")
@admin_required
def plans_add():
    try:
        cur = db().execute("insert into plans(name,cores,ram,disk,net_mbps,iops,bandwidth_gb,public) "
                           "values(?,?,?,?,?,?,?,?)", plan_fields(body()))
    except sqlite3.IntegrityError:
        raise ApiError("plan name exists") from None
    audit("plan_added", cur.lastrowid)
    return jsonify(id=cur.lastrowid)


@app.put("/api/plans/<int:pid>")
@admin_required
def plans_edit(pid):
    old = row("select * from plans where id=?", pid)
    if not old:
        raise ApiError("not found", 404)
    f = plan_fields(body())
    if row("select 1 from vms where plan_id=?", pid) and (f[1], f[2], f[3]) != (old["cores"], old["ram"], old["disk"]):
        raise ApiError("CPU/RAM/disk of a plan in use cannot change; create a new plan and move VMs to it")
    execute("update plans set name=?,cores=?,ram=?,disk=?,net_mbps=?,iops=?,bandwidth_gb=?,public=? where id=?", *f, pid)
    audit("plan_edited", pid)
    return jsonify(ok=True)


@app.delete("/api/plans/<int:pid>")
@admin_required
def plans_del(pid):
    if row("select 1 from vms where plan_id=?", pid):
        raise ApiError("plan is used by VMs")
    execute("delete from plans where id=?", pid)
    audit("plan_deleted", pid)
    return jsonify(ok=True)


# ------------------------------------------------------------------------- subnets / IPs
def subnet_bounds(s):
    net = ipaddress.ip_network(s["cidr"])
    a = ipaddress.ip_address(s["range_start"]) if s["range_start"] else net.network_address + 1
    last = net.broadcast_address - 1 if net.version == 4 else net.broadcast_address
    b = ipaddress.ip_address(s["range_end"]) if s["range_end"] else last
    return net, a, b


@app.get("/api/subnets")
@admin_required
def subnets_list():
    out = rows("select s.*, n.name node_name from subnets s left join nodes n on n.id=s.node_id order by s.id")
    for s in out:
        net, a, b = subnet_bounds(s)
        s["version"], s["total"] = net.version, min(int(b) - int(a) + 1, 10 ** 12)
        s["used"] = row("select count(*) c from ips where subnet_id=?", s["id"])["c"]
        bridges = [n["bridge"] for n in rows("select id,bridge from nodes") if s["node_id"] in (None, n["id"])] or [""]
        problems = [subnet_problem(s, b) for b in bridges]
        s["problem"] = problems[0] if all(problems) else ""   # shown for pools saved before this check existed
    return jsonify(out)


def add_subnet(c, d):
    need(d, "name", "cidr")
    try:
        net = ipaddress.ip_network(text(d, "cidr"), strict=False)
    except ValueError:
        raise ApiError("invalid CIDR") from None
    vals = {"name": text(d, "name"), "cidr": str(net)}
    for k in ("gateway", "range_start", "range_end"):
        if text(d, k):
            try:
                ip = ipaddress.ip_address(text(d, k))
            except ValueError:
                raise ApiError(f"invalid {k}") from None
            # an IPv6 router may live outside the delegated prefix (link-local gateway)
            if ip not in net and not (k == "gateway" and ip.version == net.version and net.version == 6):
                raise ApiError(f"{k} is outside {net}")
            vals[k] = str(ip)
    if net.version == 6 and not (vals.get("range_start") and vals.get("range_end")):
        raise ApiError("IPv6 subnet needs range_start and range_end")
    if d.get("node_id"):
        if not qrow(c, "select 1 from nodes where id=?", to_int(d["node_id"], "node_id")):
            raise ApiError("node not found", 404)
        vals["node_id"] = to_int(d["node_id"], "node_id")
    if text(d, "bridge"):
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", text(d, "bridge")):
            raise ApiError("invalid bridge name")
        vals["bridge"] = text(d, "bridge")
    if text(d, "dns"):
        try:
            vals["dns"] = ",".join(str(ipaddress.ip_address(x.strip())) for x in text(d, "dns").split(","))
        except ValueError:
            raise ApiError("invalid DNS server") from None
    if d.get("vlan"):
        vals["vlan"] = to_int(d["vlan"], "vlan", 1, 4094)
    vals["isolated"] = 1 if d.get("isolated") else 0
    bridges = [n["bridge"] for n in qrows(c, "select id,bridge from nodes")
               if not vals.get("node_id") or n["id"] == vals["node_id"]] or [""]
    problems = [subnet_problem(vals, b) for b in bridges]
    if all(problems):   # usable on no node: refuse it now instead of building servers without a network
        raise ApiError(problems[0])
    _, a, b = subnet_bounds({"cidr": vals["cidr"], "range_start": vals.get("range_start"),
                             "range_end": vals.get("range_end")})
    if int(b) < int(a):
        raise ApiError("range_end is before range_start")
    with tx(c):
        for other in qrows(c, "select name,cidr from subnets"):
            o = ipaddress.ip_network(other["cidr"])
            if o.version == net.version and o.overlaps(net):
                raise ApiError(f"overlaps subnet '{other['name']}' ({o})")
        return c.execute(f"insert into subnets({','.join(vals)}) values({','.join('?' * len(vals))})",
                         list(vals.values())).lastrowid


@app.post("/api/subnets")
@admin_required
def subnets_add():
    sid = add_subnet(db(), body())
    audit("subnet_added", sid, text(body(), "cidr"))
    return jsonify(id=sid)


@app.delete("/api/subnets/<int:sid>")
@admin_required
def subnets_del(sid):
    with tx(db()):
        if row("select 1 from ips where subnet_id=? and vm_id is not null", sid):
            raise ApiError("subnet has IPs assigned to VMs")
        execute("delete from subnets where id=?", sid)
    audit("subnet_deleted", sid)
    return jsonify(ok=True)


@app.get("/api/subnets/<int:sid>/ips")
@admin_required
def subnet_ips(sid):
    s = row("select * from subnets where id=?", sid)
    if not s:
        raise ApiError("not found", 404)
    net, a, b = subnet_bounds(s)
    page, size = to_int(request.args.get("page", 0), "page"), 256
    used = {r["ip"]: r for r in rows("select ips.*, vms.name vm_name from ips left join vms on vms.id=ips.vm_id "
                                     "where subnet_id=?", sid)}
    out, start, cls = [], int(a) + page * size, type(a)
    for n in range(start, min(start + size, int(b) + 1)):
        ip = str(cls(n))
        u = used.get(ip)
        status = "gateway" if ip == s["gateway"] else ("free" if not u else ("reserved" if u["reserved"] else "used"))
        out.append({"ip": ip, "status": status, "vm_name": u and u["vm_name"], "note": u and u["note"],
                    "ip_id": u and u["id"]})
    return jsonify(ips=out, page=page, pages=(int(b) - int(a)) // size + 1)


@app.post("/api/subnets/<int:sid>/reserve")
@admin_required
def subnet_reserve(sid):
    d = body()
    need(d, "ip")
    s = row("select * from subnets where id=?", sid)
    if not s:
        raise ApiError("not found", 404)
    net, a, b = subnet_bounds(s)
    try:
        ip = ipaddress.ip_address(text(d, "ip"))
    except ValueError:
        raise ApiError("invalid IP") from None
    if ip not in net or not int(a) <= int(ip) <= int(b):
        raise ApiError("IP outside the pool range")
    try:
        execute("insert into ips(subnet_id,ip,reserved,note) values(?,?,1,?)", sid, str(ip), text(d, "note")[:100])
    except sqlite3.IntegrityError:
        raise ApiError("IP already in use or reserved") from None
    audit("ip_reserved", sid, str(ip))
    return jsonify(ok=True)


@app.delete("/api/ips/<int:ipid>")
@admin_required
def ip_unreserve(ipid):
    if not execute("delete from ips where id=? and reserved=1 and vm_id is null", ipid).rowcount:
        raise ApiError("only reserved, unassigned IPs can be released")
    audit("ip_released", ipid)
    return jsonify(ok=True)


def alloc_ip(c, s, vm_id, exclude=()):
    """First free address of the pool. Must run inside tx()."""
    _, a, b = subnet_bounds(s)
    used = {r["ip"] for r in qrows(c, "select ip from ips where subnet_id=?", s["id"])}
    cls, n = type(a), int(a)
    while n <= int(b):
        ip = str(cls(n))
        if ip not in used and ip != s["gateway"] and ip not in exclude:
            c.execute("insert into ips(subnet_id,ip,vm_id) values(?,?,?)", (s["id"], ip, vm_id))
            return ip
        n += 1
    return None


# ------------------------------------------------------------------------- users
def user_public(uid=None):
    sql = """select u.id,u.email,u.name,u.role,u.active,u.vm_limit,u.created,
             (select count(*) from vms where user_id=u.id) vms from users u"""
    return rows(sql + " order by u.id")


@app.get("/api/users")
@admin_required
def users_list(): return jsonify(user_public())


@app.post("/api/users")
@admin_required
def users_add():
    d = body()
    need(d, "email")
    email, role = text(d, "email").lower(), text(d, "role", "customer")
    if not EMAIL_RE.fullmatch(email):
        raise ApiError("invalid email")
    if role not in ("admin", "customer"):
        raise ApiError("invalid role")
    if role == "admin":
        session_only()
    pw = check_pw(d.get("password") or genpass())
    try:
        # SQLite reuses the id of a deleted row: a random epoch keeps the old user's cookie from fitting the new one
        cur = execute("insert into users(session_epoch,email,name,password_hash,role,vm_limit) values(?,?,?,?,?,?)",
                      secrets.randbits(40), email,
                      text(d, "name", email.split("@")[0]), generate_password_hash(pw), role,
                      to_int(d.get("vm_limit", 1), "vm_limit", 0, 10000))
    except sqlite3.IntegrityError:
        raise ApiError("email already exists") from None
    audit("user_added", cur.lastrowid, f"{email} {role}")
    return jsonify(id=cur.lastrowid, password=pw)


@app.put("/api/users/<int:uid>")
@admin_required
def users_edit(uid):
    d, out = body(), {}
    with tx(db()):
        u = row("select * from users where id=?", uid)
        if not u:
            raise ApiError("not found", 404)
        if u["role"] == "admin":
            session_only()
        if "active" in d and not d["active"]:
            if uid == g.user["id"]:
                raise ApiError("you cannot disable yourself")
            execute("delete from tokens where user_id=?", uid)
        if "active" in d:
            execute("update users set active=?, session_epoch=session_epoch+1 where id=?", 1 if d["active"] else 0, uid)
        if text(d, "name"):
            execute("update users set name=? where id=?", text(d, "name")[:80], uid)
        if "vm_limit" in d:
            execute("update users set vm_limit=? where id=?", to_int(d["vm_limit"], "vm_limit", 0, 10000), uid)
        if d.get("reset_password"):
            out["password"] = check_pw(d.get("password") or genpass())
            execute("update users set password_hash=?, session_epoch=session_epoch+1 where id=?",
                    generate_password_hash(out["password"]), uid)
            execute("delete from tokens where user_id=?", uid)
    audit("user_edited", uid, ",".join(k for k in ("active", "reset_password", "vm_limit") if k in d))
    return jsonify(**out)


@app.delete("/api/users/<int:uid>")
@admin_required
def users_del(uid):
    session_only()
    with tx(db()):
        if uid == g.user["id"]:
            raise ApiError("you cannot delete yourself")
        if row("select 1 from vms where user_id=?", uid):
            raise ApiError("user still has VMs")
        execute("delete from users where id=?", uid)
    audit("user_deleted", uid)
    return jsonify(ok=True)


# ------------------------------------------------------------------------- VMs
CUSTOMER_FIELDS = ("id", "name", "plan_name", "cores", "ram", "disk", "bandwidth_gb", "image_label", "image_type",
                   "image_key", "ip4", "ip6", "ip_priv", "status", "created", "verified", "needs_reboot", "suspended",
                   "rx_total", "tx_total", "throttled")


def ser_vm(v, admin):
    if admin:
        return {k: x for k, x in v.items() if k not in ("firewall", "ssh_key")}
    out = {k: v[k] for k in CUSTOMER_FIELDS}
    out["error"] = "There is a problem with this server. Please contact support." if v["status"] in (
        "failed", "error", "unreachable", "missing") else None
    return out


def get_vm(vid, mutate=False):
    v = row(VM_SQL + " where v.id=?", vid)
    if not v or (not is_admin() and v["user_id"] != g.user["id"]):
        raise ApiError("VM not found", 404)
    if mutate and v["suspended"] and not is_admin():
        raise ApiError("this server is suspended", 403)
    return v


def agent_for(v):
    return Agent(row("select * from nodes where id=?", v["node_id"]))


def require_status(v, *allowed):
    if v["status"] not in allowed:
        raise ApiError(f"server is {v['status']}", 409)


def require_idle(v):
    if active_job(db(), v["id"]):
        raise ApiError("another operation is in progress", 409)


def queue_job(vid, kind, data=None, allowed=("active", "unreachable"), **changes):
    """Check-and-queue atomically, so one VM never has two jobs."""
    with tx(db()):
        v = row("select * from vms where id=?", vid)
        if not v or v["status"] not in allowed:
            raise ApiError("server is busy or not ready", 409)
        require_idle(v)
        if changes:
            engine.set_vm(db(), vid, **changes)
        jid = new_job(db(), vid, kind, data)
    start_job(jid)
    return jid


@app.get("/api/vms")
@login_required
def vms_list():
    if is_admin():
        rs = rows(VM_SQL + " order by v.id desc")
    else:
        rs = rows(VM_SQL + " where v.user_id=? order by v.id desc", g.user["id"])
    return jsonify([ser_vm(v, is_admin()) for v in rs])


@app.get("/api/vms/<int:vid>")
@login_required
def vms_get(vid):
    out = ser_vm(get_vm(vid), is_admin())
    if is_admin():
        out["job"] = row("select id,kind,state,step,attempts,error,updated from jobs where vm_id=? "
                         "order by id desc limit 1", vid)
    return jsonify(out)


def placements(d, key):
    """Candidate (node, image) pairs for an OS, with the node's live health."""
    nodes = rows("select n.*, i.id image_id from nodes n join images i on i.node_id=n.id "
                 "where n.enabled=1 and i.enabled=1 and i.key=? order by n.id", key)
    if is_admin() and d.get("node_id"):
        nodes = [n for n in nodes if n["id"] == to_int(d["node_id"], "node_id")]
    out = []
    for n in nodes:
        try:
            h = Agent(n).call("GET", "/v1/health")
        except AgentError:
            continue
        if h["kvm"] or h["virt_type"] != "kvm":
            out.append((n, h))
    return out


def subnet_problem(s, node_bridge, local=True):
    """Why a pool cannot be used on a node, or "" if it can. local: the node is on the panel server itself."""
    net = ipaddress.ip_network(s["cidr"])
    if net.is_private and s.get("bridge") == config.NAT_BRIDGE and not s.get("vlan"):
        if node_bridge != config.NAT_BRIDGE or (not s.get("node_id") and not local):
            return "this NAT pool belongs to the panel server only"
    if net.is_private:
        return ""
    if not s.get("vlan") and (s.get("bridge") or node_bridge) == config.NAT_BRIDGE:
        return "public addresses need a public bridge (or VLAN); they do not work on the NAT bridge"
    if net.version == 4 and not (s.get("range_start") and s.get("range_end") and s.get("gateway")):
        return "set the gateway, pool start and pool end to the addresses your provider assigned to you"
    return ""


def node_addresses(node, health):
    """Addresses that belong to the node itself and must never be given to a VM."""
    out = set(health.get("addresses") or [])
    try:
        out.add(str(ipaddress.ip_address(urlsplit(node["url"]).hostname)))
    except ValueError:
        pass    # the agent URL uses a host name
    return out


def candidate_subnets(node, version, wanted=None):
    out = []
    for s in rows("select * from subnets where node_id is null or node_id=? order by id", node["id"]):
        if ipaddress.ip_network(s["cidr"]).version == version and (not wanted or s["id"] == wanted) \
                and not subnet_problem(s, node["bridge"], urlsplit(node["url"]).hostname in ("127.0.0.1", "::1", "localhost")):
            out.append(s)
    if version == 4 and not wanted:
        # once a public pool exists, never hand out a private (NAT) address as the VM's main address
        public = [s for s in out if not ipaddress.ip_network(s["cidr"]).is_private]
        return public or out
    return out


def alloc_private(node_id):
    """Call inside tx()."""
    used = {r["ip_priv"] for r in rows("select ip_priv from vms where node_id=? and ip_priv is not null", node_id)}
    for ip in ipaddress.ip_network(config.PRIVATE_NET).hosts():
        if str(ip) not in used:
            return str(ip)
    raise CapacityError("no free private IP address")


@app.post("/api/vms")
@login_required
def vms_create():
    d, admin = body(), is_admin()
    need(d, "plan_id", "image", "name")
    owner = row("select * from users where id=?", to_int(d["user_id"], "user_id")) if admin and d.get("user_id") else g.user
    plan = row("select * from plans where id=?", to_int(d["plan_id"], "plan_id"))
    if not owner or not plan or (not admin and not plan["public"]):
        raise ApiError("user or plan not found")
    name = text(d, "name").lower()
    if not HOST_RE.fullmatch(name):
        raise ApiError("hostname may only contain letters, digits and hyphens")
    password, key = check_pw(d.get("password") or genpass()), check_key(d.get("ssh_key"))
    want4 = to_int(d["subnet_id"], "subnet_id") if admin and d.get("subnet_id") else None
    want6 = to_int(d["subnet6_id"], "subnet6_id") if admin and d.get("subnet6_id") else None
    nodes = placements(d, text(d, "image"))
    if not nodes:
        raise ApiError("this operating system is not available right now", 409)
    c, problem = db(), CapacityError("no free IP address")
    for node, health in nodes:
        try:
            with tx(c):  # quota + capacity + VM row + IPs + job: all or nothing
                if not admin and row("select count(*) c from vms where user_id=? and status != 'failed'", owner["id"])["c"] >= owner["vm_limit"]:
                    raise ApiError(f"you have reached your limit of {owner['vm_limit']} server(s)", 403)
                engine.check_capacity(c, node, health, plan["ram"], plan["cores"], plan["disk"])
                uid = uuidlib.uuid4().hex
                mac = "52:54:00:" + ":".join(uid[i:i + 2] for i in (0, 2, 4))
                vid = c.execute("insert into vms(uuid,user_id,node_id,name,plan_id,image_id,mac,ssh_key,status) "
                                "values(?,?,?,?,?,?,?,?,'creating')",
                                (uid, owner["id"], node["id"], name, plan["id"], node["image_id"], mac, key)).lastrowid
                got = []
                for version, wanted in ((4, want4), (6, want6)):
                    for s in candidate_subnets(node, version, wanted):
                        ip = alloc_ip(c, s, vid, node_addresses(node, health))
                        if ip:
                            c.execute(f"update vms set subnet{version}_id=?, ip{version}=? where id=?", (s["id"], ip, vid))
                            got.append(version)
                            break
                    if wanted and version not in got:
                        raise ApiError("the selected IP pool has no free address on this node", 409)
                if not got:
                    raise CapacityError("no free IP address")
                c.execute("update vms set ip_priv=? where id=?", (alloc_private(node["id"]), vid))
                jid = new_job(c, vid, "create", {"password": password})
        except CapacityError as e:
            problem = e
            continue
        audit("vm_create", vid, f"{name} user={owner['email']} plan={plan['name']} node={node['name']}")
        start_job(jid)
        return jsonify(id=vid, password=password)
    raise problem


@app.post("/api/vms/<int:vid>/action")
@login_required
def vms_action(vid):
    v = get_vm(vid, mutate=True)
    act = body().get("action")
    if act not in ("start", "shutdown", "reboot", "stop"):
        raise ApiError("invalid action")
    if v["suspended"]:
        raise ApiError("unsuspend the server first", 409)
    require_status(v, "active", "unreachable")
    require_idle(v)
    agent_for(v).vm("POST", v["uuid"], "/power", {"action": act})
    audit("vm_" + act, vid)
    return jsonify(ok=True)


@app.post("/api/vms/<int:vid>/suspend")
@admin_required
def vms_suspend(vid):
    v = get_vm(vid)
    on = bool(body().get("suspend", True))
    require_status(v, "active", "unreachable", "error")
    require_idle(v)
    # mark first: even if the node call fails, the customer is already locked out
    execute("update vms set suspended=? where id=?", int(on), vid)
    audit("vm_suspend" if on else "vm_unsuspend", vid)
    try:
        agent_for(v).vm("POST", v["uuid"], "/power", {"action": "stop" if on else "start"})
    except AgentError as e:
        if not on:
            raise
        raise ApiError(f"suspended, but the server is still running: {e}. Power-off is retried every minute.", 502) from None
    return jsonify(ok=True)


@app.get("/api/vms/<int:vid>/live")
@login_required
def vms_live(vid):
    v = get_vm(vid)
    if v["status"] not in ("active", "unreachable", "booting"):
        return jsonify(state=v["status"])
    return jsonify(agent_for(v).vm("GET", v["uuid"]))


# range -> (seconds covered, seconds per point)
HISTORY = {"1h": (3600, 60), "12h": (43200, 300), "24h": (86400, 600), "7d": (604800, 3600)}


@app.get("/api/vms/<int:vid>/metrics")
@login_required
def vms_metrics(vid):
    v = get_vm(vid)
    span, step = HISTORY.get(request.args.get("range", "12h"), HISTORY["12h"])
    end = int(time.time())
    start = end - span
    pts = rows("select (ts/?)*? t, avg(cpu) cpu, avg(mem) mem, avg(rx) rx, avg(tx) tx, avg(rd) rd, avg(wr) wr "
               "from metrics where vm_id=? and ts>=? group by t order by t", step, step, v["id"], start)
    return jsonify(start=start, end=end, step=step, ram=v["ram"] * 2 ** 20, points=pts)


@app.post("/api/vms/<int:vid>/password")
@login_required
def vms_password(vid):
    v = get_vm(vid, mutate=True)
    require_status(v, "active", "unreachable")
    require_idle(v)
    pw = check_pw(body().get("password") or genpass())
    r = agent_for(v).vm("POST", v["uuid"], "/password", {"password": pw})
    audit("vm_password", vid, r["method"])
    return jsonify(password=pw, **r)


@app.post("/api/vms/<int:vid>/rebuild")
@login_required
def vms_rebuild(vid):
    v = get_vm(vid, mutate=True)
    d = body()
    need(d, "image")
    img = row("select * from images where node_id=? and key=? and enabled=1", v["node_id"], text(d, "image"))
    if not img:
        raise ApiError("image not available on this node")
    pw, key = check_pw(d.get("password") or genpass()), check_key(d.get("ssh_key"))
    queue_job(vid, "rebuild", {"password": pw}, allowed=("active", "unreachable", "error"), status="reinstalling",
              image_id=img["id"], ssh_key=key, generation=v["generation"] + 1, error=None, verified=0)
    audit("vm_rebuild", vid, img["key"])
    return jsonify(password=pw)


@app.post("/api/vms/<int:vid>/resize")
@admin_required
def vms_resize(vid):
    v = get_vm(vid)
    d = body()
    new = row("select * from plans where id=?", to_int(d.get("plan_id"), "plan_id"))
    old = row("select * from plans where id=?", v["plan_id"])
    if not new:
        raise ApiError("plan not found")
    if new["disk"] < old["disk"]:
        raise ApiError("disk cannot be shrunk; choose a plan with the same or a larger disk")
    node = get_node(v["node_id"])
    health = Agent(node).call("GET", "/v1/health")
    reboot = bool(d.get("reboot"))
    with tx(db()):
        cur = row("select * from vms where id=?", vid)
        if cur["status"] not in ("active", "unreachable"):
            raise ApiError("server is busy or not ready", 409)
        require_idle(cur)
        engine.check_capacity(db(), node, health, max(0, new["ram"] - old["ram"]), max(0, new["cores"] - old["cores"]),
                              max(0, new["disk"] - old["disk"]))
        engine.set_vm(db(), vid, plan_id=new["id"], needs_reboot=int((new["ram"], new["cores"]) != (old["ram"], old["cores"])))
        jid = new_job(db(), vid, "resize", {"reboot": reboot, "old_plan": old["id"], "old_needs_reboot": cur["needs_reboot"]})
    start_job(jid)
    audit("vm_resize", vid, f"{old['name']} -> {new['name']}")
    return jsonify(ok=True)


@app.post("/api/vms/<int:vid>/verify")
@admin_required
def vms_verify(vid):
    get_vm(vid)
    queue_job(vid, "verify", status="booting")
    return jsonify(ok=True)


def force_delete(v):
    """Drop the record of a server on a node that cannot be reached. Its addresses stay reserved, because the
    machine may still be running: release them under IP Pools once the node is gone for good."""
    session_only()
    try:
        Agent(get_node(v["node_id"])).call("GET", "/v1/health", timeout=10)
    except AgentError:
        pass
    else:
        raise ApiError("the node answers, so use the normal Delete", 409)
    with tx(db()):
        execute("update ips set vm_id=null, reserved=1, note=? where vm_id=?", f"held: force-deleted {v['name']}", v["id"])
        execute("delete from vms where id=?", v["id"])
    audit("vm_force_delete", v["id"], v["name"])
    return jsonify(ok=True)


@app.delete("/api/vms/<int:vid>")
@admin_required
def vms_delete(vid):
    v = get_vm(vid)
    if request.args.get("force") == "1":
        return force_delete(v)
    queue_job(vid, "delete", allowed=("active", "unreachable", "error", "failed", "missing", "deleting"),
              status="deleting")
    audit("vm_delete", vid, v["name"])
    return jsonify(ok=True)


@app.route("/api/vms/<int:vid>/firewall", methods=["GET", "PUT"])
@login_required
def vms_firewall(vid):
    v = get_vm(vid, mutate=request.method == "PUT")
    if request.method == "GET":
        return jsonify(json.loads(v["firewall"] or "null") or {"default_in": "accept", "rules": []})
    require_status(v, "active", "unreachable")
    require_idle(v)
    d = body()
    rules = d.get("rules") or []
    if not isinstance(rules, list) or not all(isinstance(r, dict) for r in rules) or len(rules) > 100:
        raise ApiError("invalid rules")
    fw = {"default_in": d.get("default_in", "accept"),
          "rules": [{k: str(r.get(k) or "") for k in ("action", "proto", "ports", "source")} for r in rules]}
    try:
        agent_for(v).vm("PUT", v["uuid"], "/firewall", fw)  # the node validates strictly
    except AgentError as e:
        if e.status == 400:
            raise ApiError(str(e)) from None
        raise
    execute("update vms set firewall=? where id=?", json.dumps(fw), vid)
    audit("vm_firewall", vid, f"{fw['default_in']} {len(rules)} rule(s)")
    return jsonify(ok=True)


def item_name(d, prefix):
    name = text(d, "name") or f"{prefix}-{time.strftime('%Y%m%d-%H%M%S')}"
    if not NAME_RE.fullmatch(name):
        raise ApiError("name: lower-case letters, digits, dot, dash, underscore")
    return name


@app.route("/api/vms/<int:vid>/snapshots", methods=["GET", "POST"])
@login_required
def vms_snapshots(vid):
    v = get_vm(vid, mutate=request.method == "POST")
    if request.method == "GET":
        return jsonify(agent_for(v).vm("GET", v["uuid"], "/snapshots")["snapshots"])
    name = item_name(body(), "snap")
    have = agent_for(v).vm("GET", v["uuid"], "/snapshots")["snapshots"]
    if not is_admin() and len(have) >= config.CUSTOMER_SNAPSHOTS:
        raise ApiError(f"snapshot limit reached ({config.CUSTOMER_SNAPSHOTS})", 403)
    queue_job(vid, "snapshot", {"name": name, "op": "create"}, status="busy")
    audit("vm_snapshot", vid, name)
    return jsonify(name=name)


@app.post("/api/vms/<int:vid>/snapshots/<name>/revert")
@app.delete("/api/vms/<int:vid>/snapshots/<name>")
@login_required
def vms_snapshot_change(vid, name):
    get_vm(vid, mutate=True)
    if not NAME_RE.fullmatch(name):
        raise ApiError("invalid name")
    op = "delete" if request.method == "DELETE" else "revert"
    queue_job(vid, "snapshot", {"name": name, "op": op}, allowed=("active", "unreachable", "error"), status="busy")
    audit("vm_snapshot_" + op, vid, name)
    return jsonify(ok=True)


@app.route("/api/vms/<int:vid>/backups", methods=["GET", "POST"])
@login_required
def vms_backups(vid):
    v = get_vm(vid, mutate=request.method == "POST")
    if request.method == "GET":
        return jsonify(agent_for(v).vm("GET", v["uuid"], "/backups")["backups"])
    name = item_name(body(), "backup")
    have = agent_for(v).vm("GET", v["uuid"], "/backups")["backups"]
    if not is_admin() and len(have) >= config.CUSTOMER_BACKUPS:
        raise ApiError(f"backup limit reached ({config.CUSTOMER_BACKUPS})", 403)
    # the server stays usable while it is backed up, so its status does not change
    queue_job(vid, "backup", {"name": name})
    audit("vm_backup", vid, name)
    return jsonify(name=name)


@app.post("/api/vms/<int:vid>/backups/<name>/restore")
@login_required
def vms_restore(vid, name):
    get_vm(vid, mutate=True)
    if not NAME_RE.fullmatch(name):
        raise ApiError("invalid name")
    queue_job(vid, "restore", {"name": name}, allowed=("active", "unreachable", "error"), status="busy")
    audit("vm_restore", vid, name)
    return jsonify(ok=True)


@app.delete("/api/vms/<int:vid>/backups/<name>")
@login_required
def vms_backup_delete(vid, name):
    v = get_vm(vid, mutate=True)
    if not NAME_RE.fullmatch(name):
        raise ApiError("invalid name")
    require_idle(v)
    agent_for(v).vm("DELETE", v["uuid"], f"/backups/{name}")
    audit("vm_backup_delete", vid, name)
    return jsonify(ok=True)


# ------------------------------------------------------------------------- jobs (admin)
@app.post("/api/jobs/<int:jid>/retry")
@admin_required
def jobs_retry(jid):
    r = execute("update jobs set state='queued', attempts=0, error=null where id=? and state in ('stalled','failed_verify')",
                jid)
    if not r.rowcount:
        raise ApiError("job cannot be retried", 409)
    audit("job_retry", jid)
    start_job(jid)
    return jsonify(ok=True)


@app.post("/api/jobs/<int:jid>/rollback")
@admin_required
def jobs_rollback(jid):
    r = execute("update jobs set state='rollback_pending', error='rolled back by admin' "
                "where id=? and kind='create' and state in ('stalled','failed_verify')", jid)
    if not r.rowcount:
        raise ApiError("only stalled or unverified create jobs can be rolled back", 409)
    audit("job_rollback", jid)
    start_job(jid)
    return jsonify(ok=True)


# ------------------------------------------------------------------------- console (short-lived, VM-scoped)
_console, _clock = {}, threading.Lock()
_open_consoles = []                                  # (user_id, vm_id) of every live websocket
MAX_CONSOLES, MAX_PER_USER, MAX_PER_VM = 24, 4, 3    # each one holds a worker thread (48 in total)


def console_slot(user_id, vm_id):
    with _clock:
        if len(_open_consoles) >= MAX_CONSOLES or sum(u == user_id for u, _ in _open_consoles) >= MAX_PER_USER \
                or sum(v == vm_id for _, v in _open_consoles) >= MAX_PER_VM:
            return False
        _open_consoles.append((user_id, vm_id))
        return True


def console_release(user_id, vm_id):
    with _clock:
        _open_consoles.remove((user_id, vm_id))


@app.post("/api/vms/<int:vid>/console")
@login_required
def console_issue(vid):
    session_only()
    v = get_vm(vid, mutate=True)
    require_status(v, "active", "unreachable", "booting")
    token = secrets.token_urlsafe(32)
    with _clock:
        now = time.time()
        for k in [k for k, e in _console.items() if e["exp"] < now]:
            _console.pop(k)
        _console[token_hash(token)] = {"exp": now + config.CONSOLE_TTL, "vm_id": vid, "user_id": g.user["id"],
                                       "sid": session.get("sid")}
    audit("console_token", vid)
    return jsonify(ws=f"/ws/console/{token}", ttl=config.CONSOLE_TTL)


@sock.route("/ws/console/<token>")
def console_ws(ws, token):
    with _clock:  # single use: popped atomically
        e = _console.pop(token_hash(token), None)
    u = current_user()
    origin = request.headers.get("Origin", "")
    if origin and origin.split("//", 1)[-1] != request.host:
        e = None
    if not e or e["exp"] < time.time() or not u or u["id"] != e["user_id"] or session.get("sid") != e["sid"]:
        ws.close(reason=1008, message="unauthorized")
        return
    v = qrow(db(), VM_SQL + " where v.id=?", e["vm_id"])
    if not v or (u["role"] != "admin" and (v["user_id"] != u["id"] or v["suspended"])):
        ws.close(reason=1008, message="unauthorized")
        return
    if not console_slot(u["id"], v["id"]):
        ws.close(reason=1013, message="too many open consoles")
        return
    try:
        console_relay(ws, u, v, e)
    finally:
        console_release(u["id"], v["id"])


def console_relay(ws, u, v, e):
    try:
        backend, first = agent_for(v).console(v["uuid"])
    except AgentError:
        ws.close(reason=1011, message="backend unavailable")
        return
    db_audit(db(), u["email"], "console_open", e["vm_id"], ip=request.remote_addr)
    end, checked = time.time() + config.CONSOLE_MAX_SECS, time.time()
    try:
        if first:
            ws.send(first)
        backend.settimeout(30)
        while time.time() < end:
            data = ws.receive(timeout=0.01)
            while data is not None:
                backend.sendall(data.encode() if isinstance(data, str) else data)
                data = ws.receive(timeout=0)
            if backend.pending() or select.select([backend], [], [], 0.01)[0]:
                chunk = backend.recv(65536)
                if not chunk:
                    break
                ws.send(chunk)
            if time.time() - checked > 10:  # suspension or account disable ends an open console
                checked = time.time()
                now = qrow(db(), "select v.suspended, u.active, u.session_epoch from vms v, users u "
                                 "where v.id=? and u.id=?", v["id"], u["id"])
                if not now or not now["active"] or now["session_epoch"] != u["session_epoch"] \
                        or (now["suspended"] and u["role"] != "admin"):
                    break
    except Exception:  # noqa: BLE001 - either side closing ends the session
        pass
    finally:
        backend.close()
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------------- dashboard / audit
@app.get("/api/dashboard")
@admin_required
def dashboard():
    nodes = []
    for n in rows("select * from nodes"):
        item = {"id": n["id"], "name": n["name"], "online": False}
        try:
            item.update(Agent(n).call("GET", "/v1/health", timeout=5), online=True)
        except AgentError as e:
            item["error"] = str(e)[:120]
        nodes.append(item)
    c = lambda sql: row(sql)["c"]  # noqa: E731
    return jsonify(
        vms=c("select count(*) c from vms"), customers=c("select count(*) c from users where role='customer'"),
        ips_used=c("select count(*) c from ips"), subnets=c("select count(*) c from subnets"),
        errors=c("select count(*) c from vms where status in ('error','failed','unreachable','missing')"),
        stalled_jobs=c("select count(*) c from jobs where state in ('stalled','failed_verify','rollback_pending')"),
        nodes=nodes)


@app.get("/api/update")
@admin_required
def update_state(): return jsonify(updates.state(force=request.args.get("check") == "1"))


@app.post("/api/update")
@admin_required
def update_start():
    session_only()
    s = updates.state()
    if s["updating"]:
        raise ApiError("an update is already running", 409)
    updates.request_update()
    audit("panel_update", "", (s["latest"] or {}).get("commit", "")[:12])
    return jsonify(ok=True)


@app.get("/api/settings/email")
@admin_required
def email_get(): return jsonify(mailer.public_config(db()))


@app.put("/api/settings/email")
@admin_required
def email_put():
    session_only()
    d, old = body(), mailer.load(db())
    host, user = text(d, "host").strip().lower(), text(d, "user").strip()
    password, port = text(d, "password"), to_int(d.get("port") or 587, "port", 1, 65535)
    if not re.fullmatch(r"[a-z0-9.-]{1,253}", host) or not EMAIL_RE.fullmatch(user):
        raise ApiError("enter the SMTP server and the email address")
    if "gmail" in host:
        password = password.replace(" ", "")   # Google shows app passwords in groups of four
    if not password:
        # never send the saved password to a different server or account
        if (host, user) != (old.get("host"), old.get("user")):
            raise ApiError("enter the password again for a new server or address")
        password = old.get("password", "")
    mailer.save(db(), {"host": host, "port": port, "user": user, "password": password})
    audit("email_settings", host, user)
    return jsonify(ok=True)


@app.post("/api/settings/email/test")
@admin_required
def email_test():
    session_only()
    to = text(body(), "to").strip()
    if not EMAIL_RE.fullmatch(to):
        raise ApiError("enter a valid email address")
    try:
        mailer.send(db(), to, "VMCore test email", "Email from your VMCore panel is working.\n")
    except mailer.MailError as e:
        raise ApiError(str(e), 502) from None
    return jsonify(ok=True)


@app.get("/api/audit")
@admin_required
def audit_list(): return jsonify(rows("select * from audit order by id desc limit 300"))


# ------------------------------------------------------------------------- CLI / boot
def cli(argv):
    """Used by install.sh. Every command is safe to run again."""
    init_db()
    c = connect()
    cmd = argv[0]
    if cmd == "create-admin":
        email = argv[1].lower()
        if len(argv) < 3 and qrow(c, "select 1 from users where email=?", email):
            print(f"Admin {email} already exists (password unchanged)")
            return
        pw = check_pw(argv[2] if len(argv) > 2 else genpass())
        c.execute("insert into users(session_epoch,email,name,password_hash,role) values(?,?,'Administrator',?,'admin') "
                  "on conflict(email) do update set password_hash=excluded.password_hash, role='admin', active=1, "
                  "session_epoch=session_epoch+1", (secrets.randbits(40), email, generate_password_hash(pw)))
        print(f"Admin: {email}\nPassword: {pw}")
    elif cmd == "register-node":  # name url key-file fingerprint bridge
        name, url, keyfile, fpr, bridge = argv[1:6]
        with open(keyfile) as h:
            key = crypto.enc(json.load(h)["key"])
        c.execute("insert into nodes(name,url,key,fingerprint,bridge) values(?,?,?,?,?) on conflict(name) do update "
                  "set url=excluded.url, key=excluded.key, fingerprint=excluded.fingerprint, bridge=excluded.bridge",
                  (name, url, key, fpr.replace(":", "").lower(), bridge))
        print(f"node {name} registered")
    elif cmd == "add-subnet":  # name cidr gateway range_start range_end bridge
        d = dict(zip(("name", "cidr", "gateway", "range_start", "range_end", "bridge"), argv[1:]))
        if not qrow(c, "select 1 from subnets where name=?", d["name"]):
            add_subnet(c, d)
        print(f"subnet {d['name']} ready")
    elif cmd == "seed-plans":
        if not qrow(c, "select 1 from plans"):
            for p in (("small", 1, 1024, 20), ("medium", 2, 4096, 40), ("large", 4, 8192, 80)):
                c.execute("insert into plans(name,cores,ram,disk) values(?,?,?,?)", p)
        print("plans ready")
    else:
        sys.exit("unknown command")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        try:
            cli(sys.argv[1:])
        except ApiError as e:
            sys.exit(f"error: {e}")
    else:
        print("Run with gunicorn: gunicorn -w 1 -k gthread --threads 32 app:app")
else:
    init_db()
    if not os.environ.get("PANEL_NO_BG"):
        engine.start_supervisor()
