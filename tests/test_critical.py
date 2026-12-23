"""Regressions for the two critical audit findings: nftables injection through a customer firewall rule, and
public IP pools that build dead or conflicting servers. Changes nothing outside a temporary directory.

    python3 tests/test_critical.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp()
os.environ.update(PANEL_DB=f"{T}/panel.db", PANEL_NO_BG="1")
sys.path[:0] = [os.path.join(ROOT, "panel"), os.path.join(ROOT, "agent"), os.path.join(ROOT, "common")]

import app as panel  # noqa: E402
import firewall  # noqa: E402
import hypervisor  # noqa: E402
import util  # noqa: E402

fails = 0


def check(name, ok, detail=""):
    global fails
    fails += not ok
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  -> {detail}"), flush=True)


def rejected(**rule):
    try:
        util.clean_firewall({"rules": [dict({"action": "accept", "proto": "tcp", "ports": "", "source": ""}, **rule)]})
        return False
    except util.AgentError:
        return True


# ------------------------------------------------------------------ 1. injection
for bad in ("::%x\n accept\n }\n chain zz {", "::%eth0", "fe80::1%1", "10.0.0.1\n", "10.0.0.1 accept", "1.2.3.4}"):
    check(f"source rejected: {bad!r}", rejected(source=bad))
check("non-ASCII digits rejected as port", rejected(ports="\u0662\u0662"))
good = util.clean_firewall({"default_in": "drop", "rules": [
    {"action": "accept", "proto": "tcp", "ports": "22", "source": "203.0.113.7/24"},
    {"action": "accept", "proto": "tcp", "ports": "80-90", "source": "2001:db8::1/64"}]})
check("normal sources still work", [r["source"] for r in good["rules"]] == ["203.0.113.0/24", "2001:db8::/64"], good)

# a rule already saved on a node before this fix must not stop the ruleset
specs = os.path.join(T, "specs")
os.makedirs(specs)
poisoned = {"id": "a" * 32, "net": {"mac": "52:54:00:aa:bb:cc", "ipv4": {"ip": "10.0.0.2"}, "ipv6": None},
            "firewall": {"default_in": "accept", "rules": [{"action": "accept", "proto": "tcp", "ports": "",
                                                            "source": "::%x\n accept\n }"}]}}
with open(f"{specs}/{'a' * 32}.json", "w") as h:
    json.dump(poisoned, h)
hv = hypervisor.Hypervisor.__new__(hypervisor.Hypervisor)
hv.specs_dir = specs
clean = hv.firewall_specs()
rules = firewall.ruleset(clean, 8765)
check("stored bad rule is dropped, inbound blocked, anti-spoofing kept",
      "%x" not in rules and clean[0]["firewall"] == {"default_in": "drop", "rules": []} and "chain o_vc-" in rules, rules)
if shutil.which("nft"):
    probe = subprocess.run(["nft", "-c", "-f", "-"], input=rules, capture_output=True, text=True)
    check("nft finds no syntax error in the resulting ruleset", probe.returncode == 0 or "syntax" not in probe.stderr, probe.stderr[:300])

# ------------------------------------------------------------------ 2. public pools
H = {"X-Requested-With": "panel"}
panel.cli(["create-admin", "admin@test.local", "Admin-pass-12345"])
c = panel.connect()
c.execute("insert into nodes(name,url,key,fingerprint,bridge) values('n1','https://127.0.0.1:1','k','f','vcnat0')")
cl = panel.app.test_client()
cl.environ_base["wsgi.url_scheme"] = "https"
cl.post("https://localhost/api/login", json={"email": "admin@test.local", "password": "Admin-pass-12345"}, headers=H)


def add(**d):
    r = cl.post("https://localhost/api/subnets", json=d, headers=H)
    return r.status_code, r.get_json()


# 93.184.216.0/24 stands in for a provider subnet (documentation ranges count as private in Python)
base = {"cidr": "93.184.216.0/24", "gateway": "93.184.216.1", "range_start": "93.184.216.10",
        "range_end": "93.184.216.12"}
r = add(name="p1", **base)
check("public pool on the NAT bridge is refused", r[0] == 400 and "bridge" in r[1]["error"], r)
r = add(name="p2", cidr=base["cidr"], gateway=base["gateway"], bridge="br0")
check("public pool without a range is refused", r[0] == 400 and "pool start" in r[1]["error"], r)
check("public pool with bridge, gateway and range is accepted", add(name="p3", bridge="br0", **base)[0] == 200)
check("private NAT pool is unaffected", add(name="nat", cidr="10.77.0.0/24", gateway="10.77.0.1")[0] == 200)

# a pool saved by the old code
c.execute("delete from subnets")
c.execute("insert into subnets(name,cidr,gateway) values('nat','10.77.0.0/24','10.77.0.1')")
c.execute("insert into subnets(name,cidr,gateway) values('old','93.184.216.0/24','93.184.216.1')")
listed = {s["name"]: s["problem"] for s in cl.get("https://localhost/api/subnets").get_json()}
check("the old pool is flagged in the panel", bool(listed["old"]) and not listed["nat"], listed)
node = dict(c.execute("select * from nodes").fetchone())
with panel.app.app_context():
    check("the old pool is not used; new servers get NAT",
          [s["name"] for s in panel.candidate_subnets(node, 4)] == ["nat"])
    check("picking the old pool by hand gives nothing", panel.candidate_subnets(node, 4, 2) == [])
    br = dict(node, bridge="br0", url="https://93.184.216.10:8765")
    c.execute("update subnets set range_start='93.184.216.10', range_end='93.184.216.12' where name='old'")
    pool = panel.candidate_subnets(br, 4)
    check("with a real bridge the public pool is preferred", [s["name"] for s in pool] == ["old"], pool)
    own = panel.node_addresses(br, {"addresses": ["93.184.216.11"]})
    c.execute("begin immediate")
    got = panel.alloc_ip(c, pool[0], None, own)
    c.execute("rollback")
check("the node's own addresses are never allocated", got == "93.184.216.12", (got, own))
print("\nALL PASSED" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
