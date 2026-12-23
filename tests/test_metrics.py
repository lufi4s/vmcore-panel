"""Usage history: sampling, rates, gaps, retention and who may read it. The node agent is faked.

    python3 tests/test_metrics.py
"""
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

fails = 0


def check(name, ok, detail=""):
    global fails
    fails += not ok
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  -> {detail}"), flush=True)


H = {"X-Requested-With": "panel"}
B = "https://localhost/api"
panel.cli(["create-admin", "admin@test.local", "Admin-pass-12345"])
c = panel.connect()
c.execute("insert into nodes(name,url,key,fingerprint,bridge) values('n1','https://127.0.0.1:1','k','f','vcnat0')")
c.execute("insert into plans(name,cores,ram,disk) values('s',2,1024,20)")


def client(email, pw):
    cl = panel.app.test_client()
    cl.environ_base["wsgi.url_scheme"] = "https"
    cl.post(B + "/login", json={"email": email, "password": pw}, headers=H)
    return cl


admin = client("admin@test.local", "Admin-pass-12345")
for who in ("a", "b"):
    admin.post(B + "/users", json={"email": f"{who}@test.local", "password": "Cust-pass-12345", "name": who}, headers=H)
uid = engine.qrow(c, "select id from users where email='a@test.local'")["id"]
c.execute("insert into vms(uuid,user_id,node_id,name,plan_id,mac,status) values('u1',?,1,'web01',1,'52:54:00:00:00:01','active')", (uid,))
vm = engine.qrow(c, panel.VM_SQL + " where v.id=1")


def sample(at, cpu_s, rx, state="running"):
    engine.record_sample(c, vm, {"state": state, "cpu_ns": int(cpu_s * 1e9), "netin": rx, "netout": 0,
                                 "diskrd": 0, "diskwr": 0, "mem": 512 << 20}, at)


def points():
    return engine.qrows(c, "select * from metrics order by ts")


t = int(time.time()) - 600
sample(t, 10, 1000)
sample(t + 60, 70, 7000)          # 60 CPU-seconds on 2 cores in 60 s = 50%; 6000 bytes in 60 s
p = points()
check("first sample has no rate", p[0]["cpu"] is None and p[0]["rx"] is None, p[0])
check("cpu is a share of the plan's cores", abs(p[1]["cpu"] - 0.5) < 1e-6, p[1])
check("network is bytes per second", abs(p[1]["rx"] - 100) < 1e-6, p[1])
sample(t + 120, 1, 50)            # the VM restarted: counters began again
check("a counter restart is not a negative or huge rate", points()[2]["cpu"] is None and points()[2]["rx"] is None, points()[2])
sample(t + 180, 1, 50, state="shut off")
sample(t + 240, 5, 90)
check("a stopped server records nothing, and the next sample starts over",
      len(points()) == 4 and points()[3]["rx"] is None, points())

r = client("a@test.local", "Cust-pass-12345").get(B + "/vms/1/metrics?range=1h")
check("owner reads the history", r.status_code == 200 and len(r.json["points"]) >= 3 and r.json["step"] == 60, r.json)
r = client("b@test.local", "Cust-pass-12345").get(B + "/vms/1/metrics")
check("another customer cannot", r.status_code == 404, r.status_code)
r = panel.app.test_client().get(B + "/vms/1/metrics")
check("signed out cannot", r.status_code == 401, r.status_code)
r = admin.get(B + "/vms/1/metrics?range=bogus")
check("unknown range falls back to 12h", r.status_code == 200 and r.json["step"] == 300, r.json)
sample(t - 8 * 86400, 1, 1)
engine.prune_history(c)
check("points older than the retention are removed", points() and points()[0]["ts"] >= t, points()[:1])
c.execute("delete from vms where id=1")
check("history goes with the server", not points(), points())
engine.record_sample(c, vm, {"state": "running"}, t + 300)
check("a sample for a deleted server is dropped", not points(), points())
sys.exit(1 if fails else 0)
