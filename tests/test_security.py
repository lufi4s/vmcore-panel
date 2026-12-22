"""Panel + agent security and allocation tests. REAL panel (gunicorn), REAL agent over TLS; virsh and nft are
STUBS and no VM runs. Needs qemu-img + xorriso on PATH and the panel requirements + requests installed.

    python3 tests/test_security.py
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "common")]
from signing import sign  # noqa: E402

W = tempfile.mkdtemp(dir=os.environ.get("VMCORE_TEST_TMP"))  # needs >20 GB free: capacity checks are real
P, AG = "http://127.0.0.1:18080", "https://127.0.0.1:18765"
H = {"X-Requested-With": "panel"}
KEY = "k" * 64
fails = 0


def check(name, ok, detail=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   -> {str(detail)[:300]}"), flush=True)
    fails += not ok


os.makedirs(f"{W}/bin")
os.makedirs(f"{W}/images")
STUB = """#!/bin/sh
case "$*" in *define*) sleep 30 ;; *domstate*) echo "error: failed to get domain" >&2; exit 1 ;; esac
exit 0
"""
for name, script in (("virsh", STUB), ("nft", "#!/bin/sh\ncat >/dev/null\n")):
    with open(f"{W}/bin/{name}", "w") as h:
        h.write(script)
    os.chmod(f"{W}/bin/{name}", 0o755)
subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", f"{W}/images/base.qcow2", "1G"], check=True)
with open(f"{W}/images/catalog.json", "w") as h:
    json.dump({"debian-13": {"distro": "debian", "version": "13", "label": "Debian 13", "type": "linux",
                             "path": f"{W}/images/base.qcow2", "uefi": False, "verification": "test"}}, h)
subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                "-days", "2", "-subj", "/CN=t", "-keyout", f"{W}/a.key", "-out", f"{W}/a.crt"], check=True, capture_output=True)
fpr = subprocess.run(["openssl", "x509", "-in", f"{W}/a.crt", "-noout", "-fingerprint", "-sha256"], check=True,
                     capture_output=True, text=True).stdout.split("=")[1].strip()
with open(f"{W}/agent.json", "w") as h:
    json.dump({"port": 18765, "key": KEY, "tls_cert": f"{W}/a.crt", "tls_key": f"{W}/a.key", "state_dir": f"{W}/state",
               "vm_dir": f"{W}/vms", "backup_dir": f"{W}/bk", "image_dir": f"{W}/images", "bridges": ["br0"], "virt_type": "test"}, h)  # no /dev/kvm here
env = dict(os.environ, PATH=f"{W}/bin:" + os.environ["PATH"], VMCORE_AGENT_CONF=f"{W}/agent.json",
           PANEL_DB=f"{W}/panel.db", PANEL_ALLOW_HTTP="1")


def cli(*a):
    subprocess.run([sys.executable, f"{ROOT}/panel/app.py", *a], env=dict(env, PANEL_NO_BG="1"), check=True,
                   capture_output=True)


cli("create-admin", "admin@t.io", "AdminPass123!")
cli("register-node", "n1", AG, f"{W}/agent.json", fpr, "br0")
cli("add-subnet", "three", "10.5.0.0/24", "10.5.0.1", "10.5.0.10", "10.5.0.12", "br0")
log = open(f"{W}/log", "w")
procs = [subprocess.Popen([sys.executable, f"{ROOT}/agent/vmagent.py", "serve"], env=env, stdout=log, stderr=log),
         subprocess.Popen([sys.executable, "-m", "gunicorn", "-w", "1", "-k", "gthread", "--threads", "32", "-b",
                           "127.0.0.1:18080", "app:app"], cwd=f"{ROOT}/panel", env=env, stdout=log, stderr=log)]
try:
    for _ in range(100):
        try:
            requests.get(P, timeout=1)
            requests.get(AG, verify=False, timeout=1)
            break
        except requests.RequestException:
            time.sleep(0.2)
    requests.packages.urllib3.disable_warnings()

    # -- node agent authentication
    def agent(path, headers, method="GET", data=b""):
        return requests.request(method, AG + path, headers=headers, data=data, verify=False, timeout=10).status_code
    check("agent: unsigned request rejected", agent("/v1/health", {}) == 401)
    check("agent: wrong key rejected", agent("/v1/health", sign("x" * 64, "GET", "/v1/health")) == 401)
    h = sign(KEY, "GET", "/v1/health")
    check("agent: signed request accepted", agent("/v1/health", h) == 200)
    check("agent: replayed request rejected", agent("/v1/health", h) == 401)
    check("agent: signature bound to path", agent("/v1/stats", sign(KEY, "GET", "/v1/health")) == 401)
    check("agent: signature bound to body", agent("/v1/images/sync", sign(KEY, "POST", "/v1/images/sync", b"{}"), "POST", b'{"only":[]}') == 401)
    old = sign(KEY, "GET", "/v1/health")
    old["X-VC-Time"] = str(int(time.time()) - 3600)
    check("agent: stale timestamp rejected", agent("/v1/health", old) == 401)
    check("agent: path traversal id rejected", agent("/v1/vms/..%2f..", sign(KEY, "GET", "/v1/vms/..%2f..")) in (401, 404))

    # -- panel authentication
    def login(email, pw):
        s = requests.Session()
        r = s.post(P + "/api/login", json={"email": email, "password": pw}, headers=H)
        return s, r.status_code

    def call(s, m, path, headers=H, **j):
        r = s.request(m, P + "/api" + path, json=j or None, headers=headers, timeout=60)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {}

    admin, code = login("admin@t.io", "AdminPass123!")
    check("panel: admin login", code == 200)
    check("panel: missing CSRF header rejected", call(admin, "POST", "/plans", headers={}, name="x", cores=1, ram=512, disk=2)[0] == 400)
    plan = call(admin, "POST", "/plans", name="p", cores=1, ram=512, disk=2)[1]["id"]
    for n in range(6):
        call(admin, "POST", "/users", email=f"c{n}@t.io", password="CustPass123!", vm_limit=1 if n else 3)
    custs = [login(f"c{n}@t.io", "CustPass123!")[0] for n in range(6)]
    check("panel: customer blocked from admin API", all(call(custs[0], "GET", p)[0] == 403 for p in
                                                        ("/nodes", "/users", "/subnets", "/audit", "/dashboard")))
    node = call(admin, "GET", "/nodes")[1][0]
    check("panel: node list never exposes the agent key", "key" not in node and KEY not in json.dumps(node))
    with sqlite3.connect(f"{W}/panel.db") as c:
        check("panel: agent key encrypted at rest", c.execute("select key from nodes").fetchone()[0].startswith("enc:"))
    check("panel: overlapping subnet rejected", call(admin, "POST", "/subnets", name="o", cidr="10.5.0.128/25")[0] == 400)
    call(admin, "GET", f"/nodes/{node['id']}/image-status")

    # -- certificate pinning
    call(admin, "PUT", f"/nodes/{node['id']}", fingerprint="0" * 64)
    r = call(admin, "GET", f"/nodes/{node['id']}/health")
    check("panel: refuses an agent whose certificate does not match the pin", r[0] >= 500 and "fingerprint" in r[1]["error"], r)
    call(admin, "PUT", f"/nodes/{node['id']}", fingerprint=fpr)

    # -- validation
    base = {"image": "debian-13", "plan_id": plan, "name": "web"}
    check("panel: bad hostname rejected", call(custs[1], "POST", "/vms", **dict(base, name="a b;rm"))[0] == 400)
    check("panel: password with quote/space rejected", call(custs[1], "POST", "/vms", **dict(base, password='abc "defghij'))[0] == 400)
    check("panel: multi-line SSH key rejected", call(custs[1], "POST", "/vms", **dict(base, ssh_key="ssh-ed25519 AAAA\nx: y"))[0] == 400)

    # -- transactional allocation: 6 customers race for 3 addresses
    results = []
    threads = [threading.Thread(target=lambda s=s: results.append(call(s, "POST", "/vms", **base))) for s in custs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    codes = sorted(r[0] for r in results)
    with sqlite3.connect(f"{W}/panel.db") as c:
        ips = [r[0] for r in c.execute("select ip from ips")]
        vms = c.execute("select count(*) from vms").fetchone()[0]
    check("allocation: 6 parallel orders, 3 IPs -> exactly 3 succeed", codes == [200, 200, 200, 409, 409, 409], (codes, results))
    check("allocation: no duplicate IP and no orphan rows", len(ips) == len(set(ips)) == 3 and vms == 3, (ips, vms))

    # -- quota race: one customer (limit 3) fires more orders than allowed, with room for them
    call(admin, "POST", "/subnets", name="more", cidr="10.6.0.0/24", gateway="10.6.0.1", bridge="br0")
    greedy = custs[0]
    results = []
    threads = [threading.Thread(target=lambda: results.append(call(greedy, "POST", "/vms", **base)[0])) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    owned = len(call(greedy, "GET", "/vms")[1])
    check("quota: parallel orders cannot exceed the per-customer limit", owned == 3, (owned, results))

    # -- tenant separation and API tokens
    mine = call(greedy, "GET", "/vms")[1][0]["id"]
    other = custs[5]
    check("tenant: other customer gets 404 on every VM route", all(call(other, m, f"/vms/{mine}{p}")[0] == 404 for m, p in
          (("GET", ""), ("GET", "/live"), ("POST", "/action"), ("POST", "/password"), ("POST", "/rebuild"), ("POST", "/console"),
           ("GET", "/firewall"), ("GET", "/snapshots"), ("GET", "/backups"), ("POST", "/backups/x/restore"))))
    seen = call(greedy, "GET", f"/vms/{mine}")[1]
    check("tenant: customer view hides node, uuid, MAC and backend errors", not {"node_id", "node_name", "uuid", "mac", "owner", "job"} & set(seen), seen)
    check("tenant: a VM cannot have two jobs", call(greedy, "POST", f"/vms/{mine}/rebuild", image="debian-13")[0] == 409)
    token = call(greedy, "POST", "/tokens", name="t")[1]["token"]
    bearer = {"Authorization": "Bearer " + token}
    check("API token: works without cookie or CSRF header", requests.get(P + "/api/vms", headers=bearer).status_code == 200)
    check("API token: cannot open a console or mint tokens",
          requests.post(P + f"/api/vms/{mine}/console", headers=bearer, json={}).status_code == 403
          and requests.post(P + "/api/tokens", headers=bearer, json={}).status_code == 403)
    with sqlite3.connect(f"{W}/panel.db") as c:
        check("API token: stored only as a hash", token not in str(c.execute("select * from tokens").fetchall()))
        uid = c.execute("select id from users where email='c0@t.io'").fetchone()[0]
        check("queued passwords are encrypted in the database",
              all(r[0] is None or r[0].startswith("enc:") for r in c.execute("select data from jobs")))
    call(admin, "PUT", f"/users/{uid}", active=False)
    check("disabling a user ends sessions and tokens", call(greedy, "GET", "/vms")[0] == 401
          and requests.get(P + "/api/vms", headers=bearer).status_code == 401)

    for _ in range(12):
        code = login("admin@t.io", "wrong-password")[1]
    check("panel: login throttled after repeated failures", code == 429, code)
    r = requests.get(P)
    check("panel: security headers", "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
          and r.headers["X-Content-Type-Options"] == "nosniff")
finally:
    for p in procs:
        p.terminate()
print(f"\n{fails} failure(s), logs in {W}" if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
