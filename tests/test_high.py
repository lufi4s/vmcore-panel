"""Regressions for the High findings of the audit. The node agent is faked; nothing outside a temp dir changes.

    python3 tests/test_high.py
"""
import json
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp()
os.environ.update(PANEL_DB=f"{T}/panel.db", PANEL_NO_BG="1")
sys.path[:0] = [os.path.join(ROOT, "panel"), os.path.join(ROOT, "agent"), os.path.join(ROOT, "common")]

import app as panel  # noqa: E402
import engine  # noqa: E402
import hypervisor  # noqa: E402
import util  # noqa: E402
from agentclient import AgentError  # noqa: E402

fails = 0


def check(name, ok, detail=""):
    global fails
    fails += not ok
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  -> {detail}"), flush=True)


class Node:
    down = False
    calls = []
    stats = {}

    def __init__(self, n):
        pass

    def call(self, method, path, body=None, **k):
        if self.down:
            raise AgentError("node unreachable", transient=True)
        if path == "/v1/stats":
            return self.stats
        return {"cpus": 16, "mem_total": 64 << 30, "disk_total": 1 << 40, "disk_free": 1 << 39, "kvm": True,
                "virt_type": "kvm"}

    def vm(self, method, uuid, suffix="", body=None, timeout=None):
        if self.down:
            raise AgentError("node unreachable", transient=True)
        self.calls.append((method, uuid, suffix, body))
        return {}


panel.Agent = engine.Agent = Node
panel.agent_for = lambda v: Node(None)
panel.start_job = engine.start_job = lambda jid: None
H = {"X-Requested-With": "panel"}
B = "https://localhost/api"
panel.cli(["create-admin", "admin@test.local", "Admin-pass-12345"])
c = panel.connect()
c.execute("insert into nodes(name,url,key,fingerprint,bridge) values('n1','https://127.0.0.1:1','k','f','vcnat0')")
c.execute("insert into images(node_id,key,distro,version,label) values(1,'debian-13','debian','13','Debian 13')")
c.execute("insert into plans(name,cores,ram,disk) values('s',1,1024,20),('l',2,4096,40)")
c.execute("insert into subnets(name,cidr,gateway,bridge) values('nat','10.77.0.0/24','10.77.0.1','vcnat0')")


def client(email, pw):
    cl = panel.app.test_client()
    cl.environ_base["wsgi.url_scheme"] = "https"
    cl.post(B + "/login", json={"email": email, "password": pw}, headers=H)
    return cl


admin = client("admin@test.local", "Admin-pass-12345")


def user(email, limit=1):
    r = admin.post(B + "/users", json={"email": email, "role": "customer", "password": "Cust-pass-12345",
                                       "vm_limit": limit}, headers=H)
    return r.get_json()["id"], client(email, "Cust-pass-12345")


# ---- reused user id
old_id, old = user("old@test.local")
admin.delete(f"{B}/users/{old_id}", headers=H)
new_id, _ = user("new@test.local")
check("a deleted user's cookie does not open the account that reuses its id",
      new_id == old_id and old.get(B + "/me").status_code == 401, (old_id, new_id, old.get(B + "/me").get_json()))

# ---- console cap
taken = [panel.console_slot(1, 1) for _ in range(5)]
check("consoles per VM are capped", taken == [True] * 3 + [False] * 2, taken)
check("consoles per user are capped", [panel.console_slot(1, 2), panel.console_slot(1, 3)] == [True, False])
for n in range(100):
    panel.console_slot(100 + n, 100 + n)
check("consoles in total are capped below the thread count", len(panel._open_consoles) == panel.MAX_CONSOLES < 48)
panel.console_release(1, 1)
check("a closed console frees its slot", panel.console_slot(200, 200))

# ---- quota
_, cust = user("c@test.local")
order = {"plan_id": 1, "image": "debian-13", "name": "a", "password": "Guest-pass-12345"}
vid = cust.post(B + "/vms", json=order, headers=H).get_json()["id"]
check("limit reached while the server exists", cust.post(B + "/vms", json=order, headers=H).status_code == 403)
c.execute("update vms set status='failed' where id=?", (vid,))
c.execute("delete from jobs")
r = cust.post(B + "/vms", json=order, headers=H)
check("a failed server does not use up the limit", r.status_code == 200, r.get_json())
vid = r.get_json()["id"]
c.execute("delete from jobs")
c.execute("update vms set status='active' where id=?", (vid,))

# ---- resize rollback
admin.post(f"{B}/vms/{vid}/resize", json={"plan_id": 2}, headers=H)


class Refuse(Node):
    def vm(self, method, uuid, suffix="", body=None, timeout=None):
        if body and body.get("spec", {}).get("ram") == 4096:
            raise AgentError("no memory")
        return super().vm(method, uuid, suffix, body)


engine.Agent = Refuse
engine.run_job(c.execute("select max(id) from jobs").fetchone()[0])
engine.Agent = Node
row = c.execute("select plan_id,status,error,needs_reboot from vms where id=?", (vid,)).fetchone()
check("a failed plan change keeps the old plan", row["plan_id"] == 1 and row["needs_reboot"] == 0
      and "undone" in row["error"], dict(row))

# ---- suspend enforced
Node.down = True
r = admin.post(f"{B}/vms/{vid}/suspend", json={"suspend": True}, headers=H)
check("suspend with an unreachable node says it is still running", r.status_code == 502
      and "retried" in r.get_json()["error"], r.get_json())
Node.down = False
uuid = c.execute("select uuid from vms where id=?", (vid,)).fetchone()[0]
Node.stats, Node.calls = {uuid: {"state": "running"}}, []
node = dict(c.execute("select * from nodes").fetchone())
engine.collect_usage(c, node)
check("the engine powers off a suspended server that is still running",
      ("POST", uuid, "/power", {"action": "stop"}) in Node.calls, Node.calls)

# ---- force delete
r = admin.delete(f"{B}/vms/{vid}?force=1", headers=H)
check("force delete is refused while the node answers", r.status_code == 409, r.get_json())
Node.down = True
check("customers cannot force delete", cust.delete(f"{B}/vms/{vid}?force=1", headers=H).status_code == 403)
r = admin.delete(f"{B}/vms/{vid}?force=1", headers=H)
ips = [dict(x) for x in c.execute("select ip,vm_id,reserved from ips")]
check("force delete removes the record and keeps the address reserved", r.status_code == 200
      and not c.execute("select 1 from vms where id=?", (vid,)).fetchone()
      and any(i["reserved"] and i["vm_id"] is None for i in ips), (r.get_json(), ips))
Node.down = False

# ---- NAT pool stays on its own node
nat = dict(c.execute("select * from subnets").fetchone())
check("NAT pool is not offered to a bridged or remote node",
      not panel.subnet_problem(nat, "vcnat0", True) and panel.subnet_problem(nat, "br0", True)
      and panel.subnet_problem(nat, "vcnat0", False))

# ---- disk space for snapshots and backups
hv = hypervisor.Hypervisor.__new__(hypervisor.Hypervisor)
hv.cfg = {"disk_reserve_gb": 10}
try:
    hv.require_space(T, 1 << 60)
    refused = False
except util.AgentError as e:
    refused = e.code == 409
check("a backup that would fill the disk is refused", refused)
print("\nALL PASSED" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
