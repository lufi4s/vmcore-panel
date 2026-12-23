"""Provisioning engine: persistent jobs, transactional capacity/IP allocation, guest verification, rollback,
usage accounting and node reconciliation.

Every step is idempotent on the node agent and its position is stored in `jobs`, so a restarted panel resumes.
Transient errors (node unreachable) are retried with backoff and never cause a rollback.
"""
import datetime
import ipaddress
import json
import socket
import threading
import time

import config
import crypto
import mailer
from agentclient import Agent, AgentError
from db import VM_SQL, audit, connect, qrow, qrows, tx

MiB, GiB = 2 ** 20, 2 ** 30
_ACTIVE, _ALOCK = set(), threading.Lock()

STEPS = {
    "create": ["ensure", "start", "verify"],
    "rebuild": ["ensure", "start", "verify"],
    "resize": ["ensure", "restart"],
    "verify": ["verify"],
    "delete": ["delete"],
    "backup": ["backup"],
    "restore": ["restore", "settle"],
    "snapshot": ["snapshot", "settle"],
}
# job kinds whose failure says nothing about the health of the VM itself
SIDE_JOBS = ("backup", "snapshot", "resize")


class JobError(Exception):
    pass


class CapacityError(JobError):
    pass


class Halt(Exception):
    """Stop the job loop; the handler already stored the final state."""


class Gone(Exception):
    """The VM row disappeared while the job was running."""


def set_vm(c, vid, **kw):
    c.execute(f"update vms set {','.join(k + '=?' for k in kw)} where id=?", [*kw.values(), vid])


def release_ips(c, vid):
    c.execute("delete from ips where vm_id=?", (vid,))


# --------------------------------------------------------------------------- capacity
def check_capacity(c, node, health, ram_mb, cores, disk_gb, exclude_vm=None):
    """Arguments are *additional* resources. Call inside tx() so two requests cannot both take the last slot."""
    used = qrow(c, """select coalesce(sum(p.ram),0) ram, coalesce(sum(p.cores),0) cores, coalesce(sum(p.disk),0) disk
                      from vms v join plans p on p.id=v.plan_id
                      where v.node_id=? and v.status != 'failed' and v.id != ?""", node["id"], -1)
    lim_ram = health["mem_total"] // MiB * node["ram_ratio"] - node["ram_reserve_mb"]
    lim_cpu = health["cpus"] * node["cpu_ratio"]
    lim_disk = health["disk_total"] // GiB - node["disk_reserve_gb"]
    if used["ram"] + ram_mb > lim_ram:
        raise CapacityError(f"not enough RAM ({used['ram']} + {ram_mb} MB > {int(lim_ram)} MB)")
    if cores > health["cpus"] or used["cores"] + cores > lim_cpu:
        raise CapacityError(f"not enough vCPU ({used['cores']} + {cores} > {int(lim_cpu)})")
    if used["disk"] + disk_gb > lim_disk or health["disk_free"] // GiB <= node["disk_reserve_gb"]:
        raise CapacityError(f"not enough storage ({used['disk']} + {disk_gb} GB > {int(lim_disk)} GB)")


# --------------------------------------------------------------------------- spec sent to the node
def spec_for(c, vm):
    node = qrow(c, "select * from nodes where id=?", vm["node_id"])
    plan = qrow(c, "select * from plans where id=?", vm["plan_id"])
    net = {"mac": vm["mac"], "bridge": node["bridge"], "vlan": None, "isolated": False,
           "mbps": 1 if vm["throttled"] else plan["net_mbps"], "dns": [], "ipv4": None, "ipv6": None}
    for v in (6, 4):  # IPv4 subnet settings win for bridge/VLAN when both exist
        if not vm[f"ip{v}"]:
            continue
        s = qrow(c, "select * from subnets where id=?", vm[f"subnet{v}_id"])
        prefix = ipaddress.ip_network(s["cidr"]).prefixlen
        net[f"ipv{v}"] = {"ip": vm[f"ip{v}"], "prefix": prefix, "gateway": s["gateway"]}
        net.update(bridge=s["bridge"] or node["bridge"], vlan=s["vlan"], isolated=bool(s["isolated"]))
        net["dns"] += [d.strip() for d in (s["dns"] or "").split(",") if d.strip()]
    if vm["ip_priv"]:
        u = vm["uuid"]
        net["private"] = {"mac": f"52:54:01:{u[0:2]}:{u[2:4]}:{u[4:6]}", "ip": vm["ip_priv"],
                          "prefix": ipaddress.ip_network(config.PRIVATE_NET).prefixlen, "group": vm["user_id"] or 0}
    return {"id": vm["uuid"], "hostname": vm["name"], "cores": plan["cores"], "ram": plan["ram"], "disk": plan["disk"],
            "iops": plan["iops"], "generation": vm["generation"], "image": vm["image_key"],
            "ssh_key": vm["ssh_key"] or "", "net": net, "firewall": json.loads(vm["firewall"] or "null")}


# --------------------------------------------------------------------------- guest probes
def probe(ip, kind):
    """True only if the guest really answers: SSH banner (Linux) or RDP/X.224 handshake (Windows)."""
    port = config.PORT_RDP if kind == "windows" else config.PORT_SSH
    try:
        fam = socket.AF_INET6 if ipaddress.ip_address(ip).version == 6 else socket.AF_INET
        with socket.socket(fam, socket.SOCK_STREAM) as s:
            s.settimeout(4)
            s.connect((ip, port))
            if kind == "windows":
                s.sendall(bytes.fromhex("0300001306e000000000000100080003000000"))
                return s.recv(4)[:1] == b"\x03"
            return s.recv(4) == b"SSH-"
    except (OSError, ValueError):
        return False


# --------------------------------------------------------------------------- jobs
def active_job(c, vm_id):
    return qrow(c, "select * from jobs where vm_id=? and state in ('queued','running','rollback_pending','stalled') "
                   "order by id desc limit 1", vm_id)


def new_job(c, vm_id, kind, data=None):
    cur = c.execute("insert into jobs(vm_id,kind,state,data,heartbeat) values(?,?, 'queued', ?, ?)",
                    (vm_id, kind, crypto.enc(json.dumps(data)) if data else None, time.time()))
    return cur.lastrowid


class Ctx:
    def __init__(self, c, jid):
        self.c, self.jid = c, jid
        self.reload()

    def reload(self):
        self.job = qrow(self.c, "select * from jobs where id=?", self.jid)
        self.vm = qrow(self.c, VM_SQL + " where v.id=?", self.job["vm_id"]) if self.job else None
        if not self.vm:
            raise Gone()
        self.node = qrow(self.c, "select * from nodes where id=?", self.vm["node_id"])
        self.agent = Agent(self.node)

    def beat(self):
        self.c.execute("update jobs set heartbeat=? where id=?", (time.time(), self.jid))

    def step(self, name):
        self.c.execute("update jobs set step=?, heartbeat=?, updated=current_timestamp where id=?",
                       (name, time.time(), self.jid))

    def state(self, state, error=None):
        self.c.execute("update jobs set state=?, error=?, updated=current_timestamp where id=?",
                       (state, error and error[:500], self.jid))

    def data(self):
        d = self.job["data"]
        return json.loads(crypto.dec(d)) if d else {}

    def wipe(self):
        self.c.execute("update jobs set data=null where id=?", (self.jid,))

    def long(self, fn):
        """Run a slow agent call while keeping the job heartbeat alive, so it is not picked up twice."""
        stop = threading.Event()

        def beat():
            c = connect()
            try:
                while not stop.wait(max(0.5, config.STALE_SECS / 3)):
                    c.execute("update jobs set heartbeat=? where id=?", (time.time(), self.jid))
            finally:
                c.close()
        t = threading.Thread(target=beat, daemon=True)
        t.start()
        try:
            return fn()
        finally:
            stop.set()
            t.join()

    def vmcall(self, method, suffix="", body=None):
        return self.long(lambda: self.agent.vm(method, self.vm["uuid"], suffix, body, config.LONG_TIMEOUT))


def h_ensure(x):
    x.vmcall("PUT", body={"spec": spec_for(x.c, x.vm), "password": x.data().get("password")})
    if x.job["kind"] != "resize":
        x.wipe()  # the plaintext password must not outlive this step


def h_start(x):
    if x.vm["suspended"]:
        return
    set_vm(x.c, x.vm["id"], status="booting")
    x.vmcall("POST", "/power", {"action": "start"})


def h_restart(x):
    if x.data().get("reboot") and not x.vm["suspended"]:
        # a full stop/start: an in-guest reboot would not pick up new CPU/RAM values
        x.vmcall("POST", "/power", {"action": "stop"})
        x.vmcall("POST", "/power", {"action": "start"})
        set_vm(x.c, x.vm["id"], needs_reboot=0)
    x.wipe()


def h_verify(x):
    vm = x.vm
    typ, target = vm["image_type"], vm["ip4"] or vm["ip6"]
    if vm["suspended"]:
        set_vm(x.c, vm["id"], status="active", error=None)
        return
    if x.node["verify_mode"] == "none":
        set_vm(x.c, vm["id"], status="active", verified=0, error=None)
        audit(x.c, "engine", "unverified", vm["id"], "verification disabled for this node")
        return
    set_vm(x.c, vm["id"], status="booting")
    deadline = time.time() + config.VERIFY_TIMEOUT[typ]
    while time.time() < deadline:
        if probe(target, typ):
            if typ == "windows":
                x.vmcall("POST", "/seal", {})  # drop the admin password from the config drive
            set_vm(x.c, vm["id"], status="active", verified=1, error=None)
            return
        x.beat()
        time.sleep(config.PROBE_INTERVAL)
    what = "RDP" if typ == "windows" else "SSH"
    set_vm(x.c, vm["id"], status="unreachable", verified=0,
           error=f"{what} did not answer on {target} within {int(config.VERIFY_TIMEOUT[typ])}s")
    x.state("failed_verify", f"{what} not reachable on {target}")
    raise Halt()


def h_delete(x):
    x.vmcall("DELETE")
    with tx(x.c):
        release_ips(x.c, x.vm["id"])
        x.c.execute("delete from vms where id=?", (x.vm["id"],))
        audit(x.c, "engine", "vm_deleted", x.vm["id"], x.vm["name"])
    raise Halt()


def h_backup(x):
    x.vmcall("POST", f"/backups/{x.data()['name']}", {})


def h_restore(x):
    x.vmcall("POST", f"/backups/{x.data()['name']}/restore", {})


def h_snapshot(x):
    d = x.data()
    name = d["name"]
    if d["op"] == "delete":
        x.vmcall("DELETE", f"/snapshots/{name}")
    else:
        x.vmcall("POST", f"/snapshots/{name}" + ("/revert" if d["op"] == "revert" else ""), {})


def h_settle(x):
    set_vm(x.c, x.vm["id"], status="active", error=None)


HANDLERS = {"ensure": h_ensure, "start": h_start, "restart": h_restart, "verify": h_verify, "delete": h_delete,
            "backup": h_backup, "restore": h_restore, "snapshot": h_snapshot, "settle": h_settle}


def rollback_create(x, msg):
    """Remove whatever this job built, release IPs, mark the VM failed."""
    vm = x.vm
    try:
        x.vmcall("DELETE")
    except AgentError as e:
        if e.transient:  # cannot reach the node: keep the job, the supervisor retries the rollback
            x.state("rollback_pending", msg)
            return
        audit(x.c, "engine", "rollback_error", vm["id"], str(e))
    with tx(x.c):
        release_ips(x.c, vm["id"])
        x.c.execute("update vms set status='failed', error=?, ip4=null, ip6=null, ip_priv=null, verified=0 where id=?",
                    (msg[:500], vm["id"]))
        x.wipe()
        x.state("rolled_back", msg)
        audit(x.c, "engine", "rolled_back", vm["id"], msg)


def restore_plan(x, old, msg):
    """A failed plan change must not leave the panel claiming the new plan."""
    new_disk = x.vm["disk"]
    set_vm(x.c, x.vm["id"], plan_id=old["old_plan"], needs_reboot=old.get("old_needs_reboot", 0))
    x.reload()
    try:
        x.vmcall("PUT", body={"spec": spec_for(x.c, x.vm), "password": None})
    except AgentError as e:
        audit(x.c, "engine", "plan_restore_error", x.vm["id"], str(e))
    if new_disk != x.vm["disk"]:
        msg = f"plan change failed and was undone; the disk may already be {new_disk} GB, change the plan again: {msg}"
    return msg[:500]


def fail(x, err):
    msg = str(err)[:500]
    audit(x.c, "engine", "job_failed", x.vm["id"], f"{x.job['kind']}/{x.job['step']}: {msg}")
    if x.job["kind"] == "create":
        x.state("rollback_pending", msg)
        x.reload()
        return rollback_create(x, msg)
    old = x.data() if x.job["kind"] == "resize" else {}
    if old.get("old_plan"):
        msg = restore_plan(x, old, msg)
    status = "active" if x.job["kind"] in SIDE_JOBS else "error"
    set_vm(x.c, x.vm["id"], status=status, error=msg)
    x.wipe()
    x.state("failed", msg)


def run_job(jid):
    c = connect()
    try:
        j = qrow(c, "select * from jobs where id=?", jid)
        if not j:
            return
        stale = j["state"] == "running" and time.time() - (j["heartbeat"] or 0) > config.STALE_SECS
        if j["state"] not in ("queued", "rollback_pending") and not stale:
            return
        new_state = j["state"] if j["state"] == "rollback_pending" else "running"
        got = c.execute("update jobs set state=?, heartbeat=? where id=? and state=?",
                        (new_state, time.time(), jid, j["state"]))
        if got.rowcount == 0:
            return
        x = Ctx(c, jid)
        if j["state"] == "rollback_pending":
            return rollback_create(x, j["error"] or "rollback requested")
        steps = STEPS[x.job["kind"]]
        if not x.job["step"]:
            x.step(steps[0])
        while True:
            x.reload()
            step = x.job["step"]
            if step == "done":
                break
            try:
                HANDLERS[step](x)
            except Halt:
                return
            except Gone:
                return
            except AgentError as e:
                if e.transient:
                    n = x.job["attempts"] + 1
                    c.execute("update jobs set attempts=? where id=?", (n, jid))
                    if n > config.MAX_TRANSIENT:
                        set_vm(c, x.vm["id"], error="Node unreachable, operation paused")
                        return x.state("stalled", str(e))
                    time.sleep(min(60, config.RETRY_BASE * 2 ** (n - 1)))
                    x.beat()
                    continue
                return fail(x, e)
            except Exception as e:  # noqa: BLE001
                return fail(x, e)
            x.step(steps[steps.index(step) + 1] if steps.index(step) + 1 < len(steps) else "done")
            c.execute("update jobs set attempts=0 where id=?", (jid,))
        x.wipe()
        x.state("done")
        if x.job["kind"] == "create":
            mailer.vm_ready(x.vm["id"])
    except Gone:
        pass
    finally:
        c.close()


def start_job(jid):
    with _ALOCK:
        if jid in _ACTIVE:
            return
        _ACTIVE.add(jid)

    def runner():
        try:
            run_job(jid)
        finally:
            with _ALOCK:
                _ACTIVE.discard(jid)
    threading.Thread(target=runner, daemon=True, name=f"job-{jid}").start()


# --------------------------------------------------------------------------- images, usage, reconciliation
def refresh_images(c, node):
    """Mirror the node's verified image catalog into the panel."""
    cat = Agent(node).call("GET", "/v1/images")["images"]
    added = 0
    with tx(c):
        have = {r["key"]: r["id"] for r in qrows(c, "select id,key from images where node_id=?", node["id"])}
        for key, e in cat.items():
            if key in have:
                c.execute("update images set verification=?, type=? where id=?",
                          (e["verification"], e["type"], have[key]))
            else:
                c.execute("insert into images(node_id,key,distro,version,label,type,verification) values(?,?,?,?,?,?,?)",
                          (node["id"], key, e["distro"], e["version"], e["label"], e["type"], e["verification"]))
                added += 1
    return added


_counters = {}  # vm id -> (time, cpu_ns, rx, tx, disk read, disk write) of the previous sample


def record_sample(c, vm, s, now):
    """One point of usage history. Rates need two samples, so the first one after a start has none."""
    if s.get("state") != "running":
        _counters.pop(vm["id"], None)          # a gap in the graph, not a flat line
        return
    cur = (now, s.get("cpu_ns"), s.get("netin"), s.get("netout"), s.get("diskrd"), s.get("diskwr"))
    prev = _counters.get(vm["id"])
    _counters[vm["id"]] = cur
    gap = now - prev[0] if prev else 0
    fresh = 0 < gap <= 5 * max(config.USAGE_EVERY, config.RECONCILE_EVERY)

    def rate(i):
        if not fresh or cur[i] is None or prev[i] is None or cur[i] < prev[i]:  # counters restart with the VM
            return None
        return (cur[i] - prev[i]) / gap

    cpu = rate(1)
    cpu = min(1.0, cpu / 1e9 / max(vm["cores"] or 1, 1)) if cpu is not None else s.get("cpu")  # older agents
    c.execute("insert or replace into metrics select ?,?,?,?,?,?,?,? where exists(select 1 from vms where id=?)",
              (vm["id"], int(now), cpu, s.get("mem"), rate(2), rate(3), rate(4), rate(5), vm["id"]))


def prune_history(c):
    c.execute("delete from metrics where ts<?", (int(time.time() - config.METRICS_DAYS * 86400),))


def collect_usage(c, node, period=None):
    """Accumulate monthly traffic, apply/lift the bandwidth throttle, mark VMs that vanished from the node."""
    stats = Agent(node).call("GET", "/v1/stats")
    period = period or datetime.date.today().strftime("%Y-%m")
    for vm in qrows(c, VM_SQL + " where v.node_id=? and v.status not in ('failed','creating')", node["id"]):
        s = stats.get(vm["uuid"])
        if s is None or s.get("state") == "undefined":
            with tx(c):
                if vm["status"] in ("active", "unreachable") and not active_job(c, vm["id"]):
                    set_vm(c, vm["id"], status="missing", error="VM not found on the node")
                    audit(c, "reconcile", "vm_missing", vm["id"], vm["name"])
            continue
        if vm["status"] == "missing":
            set_vm(c, vm["id"], status="active", error=None)
        record_sample(c, vm, s, time.time())
        rx, tx_ = s.get("netin"), s.get("netout")
        total_rx, total_tx = (vm["rx_total"], vm["tx_total"]) if vm["period"] == period else (0, 0)
        if rx is not None and tx_ is not None:
            # counters restart from zero when the VM restarts
            total_rx += rx - vm["rx_last"] if rx >= vm["rx_last"] else rx
            total_tx += tx_ - vm["tx_last"] if tx_ >= vm["tx_last"] else tx_
        else:
            rx, tx_ = 0, 0
        if vm["suspended"] and s.get("state") == "running" and not active_job(c, vm["id"]):
            # the power-off failed when the admin suspended it: enforce it now
            Agent(node).vm("POST", vm["uuid"], "/power", {"action": "stop"})
            audit(c, "reconcile", "suspend_enforced", vm["id"], vm["name"])
        over = bool(vm["bandwidth_gb"]) and total_rx + total_tx > vm["bandwidth_gb"] * 10 ** 9
        set_vm(c, vm["id"], rx_total=total_rx, tx_total=total_tx, rx_last=rx, tx_last=tx_, period=period)
        if over != bool(vm["throttled"]):
            with tx(c):
                if active_job(c, vm["id"]):
                    continue
                set_vm(c, vm["id"], throttled=int(over))
                jid = new_job(c, vm["id"], "resize")
                audit(c, "engine", "bandwidth_throttled" if over else "bandwidth_restored", vm["id"])
            start_job(jid)


# --------------------------------------------------------------------------- supervisor
def supervise_once():
    c = connect()
    try:
        now = time.time()
        for j in qrows(c, "select id from jobs where state in ('queued','rollback_pending') "
                          "or (state='running' and heartbeat<?)", now - config.STALE_SECS):
            start_job(j["id"])
        for j in qrows(c, "select j.id, v.node_id from jobs j join vms v on v.id=j.vm_id where j.state='stalled'"):
            try:
                Agent(qrow(c, "select * from nodes where id=?", j["node_id"])).call("GET", "/v1/health")
            except AgentError:
                continue
            c.execute("update jobs set state='queued', attempts=0 where id=?", (j["id"],))
            start_job(j["id"])
    finally:
        c.close()


def supervisor_loop():
    last = {"usage": 0, "images": 0, "prune": 0}
    while True:
        try:
            supervise_once()
            for name, every, fn in (("usage", config.USAGE_EVERY, collect_usage),
                                    ("images", config.IMAGES_EVERY, refresh_images)):
                if time.time() - last[name] < every:
                    continue
                last[name] = time.time()
                c = connect()
                try:
                    for node in qrows(c, "select * from nodes"):
                        try:
                            fn(c, node)
                        except AgentError:
                            pass
                finally:
                    c.close()
            if time.time() - last["prune"] >= 3600:
                last["prune"] = time.time()
                c = connect()
                try:
                    prune_history(c)
                finally:
                    c.close()
        except Exception as e:  # noqa: BLE001 - the supervisor must never die
            print(f"supervisor: {type(e).__name__}: {e}", flush=True)
        time.sleep(config.RECONCILE_EVERY)


def start_supervisor():
    threading.Thread(target=supervisor_loop, daemon=True, name="supervisor").start()
