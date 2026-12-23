"""Private NIC (allocation, cloud-init, firewall text, upgrade of an old database) and email settings.
Changes nothing outside a temporary directory; smtplib is replaced, so no mail is sent.

    python3 tests/test_private_email.py
"""
import json
import os
import smtplib
import sqlite3
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp()
os.environ.update(PANEL_DB=f"{T}/panel.db", PANEL_NO_BG="1")
sys.path[:0] = [os.path.join(ROOT, "panel"), os.path.join(ROOT, "agent"), os.path.join(ROOT, "common")]

# a database from before this release: vms without ip_priv
old = sqlite3.connect(f"{T}/panel.db")
old.execute("create table vms(id integer primary key, uuid text unique not null, user_id integer, node_id integer,"
            " name text, plan_id integer, image_id integer, status text default 'creating', error text,"
            " subnet4_id integer, subnet6_id integer, ip4 text, ip6 text, mac text unique not null, ssh_key text,"
            " generation integer default 1, suspended integer default 0, firewall text, needs_reboot integer default 0,"
            " verified integer default 0, rx_total integer default 0, tx_total integer default 0, rx_last integer default 0,"
            " tx_last integer default 0, period text, throttled integer default 0, created text)")
old.commit()
old.close()

import app as panel  # noqa: E402
import cloudinit  # noqa: E402
import firewall  # noqa: E402
import mailer  # noqa: E402
import util  # noqa: E402

fails = 0


def check(name, ok, detail=""):
    global fails
    fails += not ok
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  -> {detail}"), flush=True)


c = panel.connect()
check("old database gains the ip_priv column", "ip_priv" in [r["name"] for r in c.execute("pragma table_info(vms)")])

with panel.app.app_context():
    a = panel.alloc_private(1)
    c.execute("insert into vms(uuid,node_id,mac,ip_priv) values('u1',1,'m1',?)", (a,))
    b = panel.alloc_private(1)
check("private addresses are unique per node", (a, b) == ("10.78.0.1", "10.78.0.2"), (a, b))

net = util.clean_net({"mac": "52:54:00:aa:bb:cc", "bridge": "br0", "ipv4": {"ip": "203.0.113.5", "prefix": 24,
                      "gateway": "203.0.113.1"}, "private": {"mac": "52:54:01:aa:bb:cc", "ip": a, "prefix": 16, "group": 3}})
spec = {"id": "a" * 32, "hostname": "h", "net": net, "ssh_key": "", "firewall": {"default_in": "accept", "rules": []}}
nics = json.loads(cloudinit.linux_files(spec, "x", "i")["network-config"])["ethernets"]
check("cloud-init: public on eth0, private on eth1 without a default route",
      nics["nic0"]["addresses"] == ["203.0.113.5/24"] and nics["nic1"]["addresses"] == [a + "/16"]
      and "routes" not in nics["nic1"], nics)
win = json.loads(cloudinit.windows_files(spec, None, "i")["openstack/latest/network_data.json"])
check("cloudbase-init gets both interfaces", len(win["links"]) == 2 and len(win["networks"]) == 2, win)
rules = firewall.ruleset([spec], 8765)
check("firewall: private tap anti-spoofed, isolated and barred from the host",
      "chain o_vp-aaaaaaaaaaaa" in rules and 'iifname "vp-aaaaaaaaaaaa" drop' in rules and 'iifname "vp-*" drop' in rules)


# ------------------------------------------------------------------ email
class FakeSMTP:
    sent, events = [], []

    def __init__(self, host, port, timeout=None, context=None):
        self.events.append(("connect", host, port))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        self.events.append(("tls", context.check_hostname, context.verify_mode.name))

    def login(self, user, password):
        self.events.append(("login", user, password))

    def send_message(self, msg):
        self.sent.append(msg)


smtplib.SMTP = smtplib.SMTP_SSL = FakeSMTP
H = {"X-Requested-With": "panel"}
panel.cli(["create-admin", "admin@test.local", "Admin-pass-12345"])
cl = panel.app.test_client()
cl.environ_base["wsgi.url_scheme"] = "https"
cl.post("https://localhost/api/login", json={"email": "admin@test.local", "password": "Admin-pass-12345"}, headers=H)
u = "https://localhost/api/settings/email"
cfg = {"host": "smtp.gmail.com", "port": 587, "user": "me@gmail.com", "password": "abcd efgh ijkl mnop"}
check("save settings", cl.put(u, json=cfg, headers=H).status_code == 200)
check("password is never returned", "password" not in cl.get(u).get_json() and "abcdefgh" not in cl.get(u).get_data(True))
check("password is encrypted in the database", "abcdefgh" not in c.execute("select value from settings").fetchone()[0])
check("changing the server requires the password again",
      cl.put(u, json=dict(cfg, host="evil.example", password=""), headers=H).status_code == 400)
check("blank password keeps the saved one", cl.put(u, json=dict(cfg, password=""), headers=H).status_code == 200
      and mailer.load(c)["password"] == "abcdefghijklmnop")
check("anonymous cannot read or send", panel.app.test_client().get(u).status_code == 401
      and panel.app.test_client().post(u + "/test", json={"to": "x@y.io"}, headers=H).status_code == 401)
r = cl.post(u + "/test", json={"to": "me@gmail.com"}, headers=H)
check("test email: verified TLS before login", r.status_code == 200
      and [e[0] for e in FakeSMTP.events] == ["connect", "tls", "login"] and FakeSMTP.events[1][1:] == (True, "CERT_REQUIRED"),
      FakeSMTP.events)
check("header injection refused", cl.post(u + "/test", json={"to": "a@b.io\nBcc: x@y.io"}, headers=H).status_code == 400)
subject, body = mailer.ready_message({"name": "web1", "image_type": "linux", "image_label": "Debian 13", "plan_name": "s",
                                      "cores": 1, "ram": 1024, "disk": 20, "ip4": "203.0.113.5", "ip6": None,
                                      "ip_priv": a})
check("ready mail has both addresses", "203.0.113.5" in body and a in body and "web1" in subject, body)
print("\nALL PASSED" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
