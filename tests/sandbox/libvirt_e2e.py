"""Full-stack test with REAL libvirt, REAL QEMU (TCG emulation, not KVM), REAL cloud images, REAL nftables.
Only hardware virtualization is missing. Run inside tests/sandbox/enter.sh; see tests/sandbox/README.md.

  env: VMCORE_TEST_DIR (holds images/ from `vmagent.py images sync debian-13 almalinux-9`), VENV (panel deps)
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import time

import requests
from simple_websocket import Client

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
W = os.environ["VMCORE_TEST_DIR"]
PY = sys.executable
P = "http://127.0.0.1:8080"
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"   -> {str(extra)[:400]}"), flush=True)
    if not cond:
        fails.append(name)


def sh(cmd, check_=True, **kw):
    p = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if check_ and p.returncode:
        raise SystemExit(f"{cmd}: {p.stderr}")
    return p


def wait(fn, timeout, step=3):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = fn()
        except Exception:  # noqa: BLE001
            v = None
        if v:
            return v
        time.sleep(step)
    return None


class Api:
    def __init__(self, email, pw):
        self.s = requests.Session()
        r = self.call("POST", "/login", email=email, password=pw)
        assert r[0] == 200, r

    def call(self, m, path, **j):
        r = self.s.request(m, P + "/api" + path, json=j if m != "GET" else None,
                           headers={"X-Requested-With": "panel"}, timeout=120)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {}


# ------------------------------------------------------------------ environment
for d in ("state", "vms", "backups", "panel", "ssh"):
    shutil.rmtree(f"{W}/{d}", ignore_errors=True)
    os.makedirs(f"{W}/{d}")
sh(["ip", "link", "add", "br0", "type", "bridge"])
sh(["ip", "link", "add", "vcpriv0", "type", "bridge"]); sh(["ip", "link", "set", "vcpriv0", "up"])  # second NIC
sh(["ip", "addr", "add", "10.77.0.1/24", "dev", "br0"])
sh(["ip", "-6", "addr", "add", "fd00:77::1/64", "dev", "br0", "nodad"])
sh(["ip", "link", "set", "br0", "up"])
with open("/etc/libvirt/qemu.conf", "w") as h:
    h.write('user="root"\ngroup="root"\nsecurity_driver="none"\ncgroup_controllers=[]\nnamespaces=[]\n'
            'remember_owner=0\nhugetlbfs_mount=[]\n')
sh(["virtlogd", "-d"])
sh(["libvirtd", "-d"], env=dict(os.environ, LD_PRELOAD=os.environ["SANDBOX_SHIM"]))
check("libvirt system daemon answers", wait(lambda: sh(["virsh", "-c", "qemu:///system", "version"], False).returncode == 0, 30))
for name in ("a", "p"):
    sh(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2",
        "-subj", "/CN=test", "-keyout", f"{W}/{name}.key", "-out", f"{W}/{name}.crt"])
fpr = sh(["openssl", "x509", "-in", f"{W}/a.crt", "-noout", "-fingerprint", "-sha256"]).stdout.split("=")[1].strip()
sh(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", f"{W}/ssh/id"])
with open(f"{W}/ssh/id.pub") as h:
    PUBKEY = h.read().strip()

env = dict(os.environ, VMCORE_AGENT_CONF=f"{W}/agent.json", PANEL_DB=f"{W}/panel/panel.db", PANEL_ALLOW_HTTP="1",
           PANEL_RECONCILE_EVERY="3", PANEL_USAGE_EVERY="10", PANEL_VERIFY_TIMEOUT_LINUX="1800",
           PANEL_PROBE_INTERVAL="3", PANEL_STALE_SECS="30", PANEL_RETRY_BASE="1")
logs = {n: open(f"{W}/{n}.log", "w") for n in ("agent", "panel")}
procs = {}


# Kernels without nftables bridge support (e.g. WSL) cannot enforce the isolation rules: stub nft there and
# skip those checks (they are covered by tests/test_firewall_packets.py on a capable kernel).
NFT = subprocess.run(["nft", "add", "table", "bridge", "probe"], capture_output=True).returncode == 0
if not NFT:
    os.makedirs(f"{W}/stub", exist_ok=True)
    with open(f"{W}/stub/nft", "w") as h:
        h.write("#!/bin/sh\ncat >/dev/null\n")
    os.chmod(f"{W}/stub/nft", 0o755)
    env["PATH"] = f"{W}/stub:" + env["PATH"]
    print("SKIP anti-spoofing and customer-firewall checks: kernel lacks nftables bridge family", flush=True)


def start_agent():
    procs["agent"] = subprocess.Popen([PY, f"{ROOT}/agent/vmagent.py", "serve"], env=env, stdout=logs["agent"],
                                      stderr=subprocess.STDOUT)


def start_panel():
    procs["panel"] = subprocess.Popen([PY, "-m", "gunicorn", "-w", "1", "-k", "gthread", "--threads", "48", "-b",
                                       "127.0.0.1:8080", "app:app"], cwd=f"{ROOT}/panel", env=env,
                                      stdout=logs["panel"], stderr=subprocess.STDOUT, start_new_session=True)
    wait(lambda: requests.get(P, timeout=1).ok, 30, 0.3)


def cli(*args):
    return sh([PY, f"{ROOT}/panel/app.py", *args], env=dict(env, PANEL_NO_BG="1")).stdout


cli("create-admin", "admin@test.local", "AdminPass123!")
cli("register-node", "local", "https://127.0.0.1:8765", f"{W}/agent.json", fpr, "br0")
cli("add-subnet", "v4", "10.77.0.0/24", "10.77.0.1", "10.77.0.10", "10.77.0.20", "br0")
cli("add-subnet", "v6", "fd00:77::/64", "fd00:77::1", "fd00:77::10", "fd00:77::20", "br0")
start_agent()
start_panel()
admin = Api("admin@test.local", "AdminPass123!")
nid = admin.call("GET", "/nodes")[1][0]["id"]
r = admin.call("GET", f"/nodes/{nid}/health")
check("panel reaches agent over pinned TLS + HMAC", r[0] == 200 and r[1]["libvirt"], r)
admin.call("GET", f"/nodes/{nid}/image-status")
keys = {i["key"]: i["verification"] for i in admin.call("GET", "/images")[1]}
check("verified images appear in the panel", keys.get("debian-13") and keys.get("almalinux-9") == "gpg+checksum", keys)
plan = admin.call("POST", "/plans", name="t1", cores=2, ram=1024, disk=10, bandwidth_gb=1000)[1]["id"]
big = admin.call("POST", "/plans", name="t2", cores=2, ram=1536, disk=12)[1]["id"]
admin.call("POST", "/users", email="cust@test.local", password="CustPass123!", vm_limit=2)
cust = Api("cust@test.local", "CustPass123!")

SSH_OPTS = ["-F", "/dev/null", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=20",
            "-o", "LogLevel=ERROR"]


def ssh(ip, command, password=None, timeout=90):
    if password:
        ask = f"{W}/ssh/askpass"
        with open(ask, "w") as h:
            h.write('#!/bin/sh\nprintf "%s\\n" "$SSH_PW"\n')
        os.chmod(ask, 0o700)
        cmd = ["ssh", *SSH_OPTS, "-o", "PubkeyAuthentication=no", "-o", "NumberOfPasswordPrompts=1", f"root@{ip}", command]
        e = dict(os.environ, SSH_ASKPASS=ask, SSH_ASKPASS_REQUIRE="force", SSH_PW=password, DISPLAY=":0")
    else:
        cmd = ["ssh", *SSH_OPTS, "-i", f"{W}/ssh/id", "-o", "BatchMode=yes", f"root@{ip}", command]
        e = None
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=e, stdin=subprocess.DEVNULL,
                              start_new_session=True)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "timeout")


def vm(api, vid):
    return api.call("GET", f"/vms/{vid}")[1]


def settled(api, vid, timeout=1800):
    """Wait until no job is running for the VM; returns the final status."""
    def done():
        j = vm(admin, vid).get("job") or {}
        return j.get("state") not in ("queued", "running", "rollback_pending")
    wait(done, timeout)
    return vm(api, vid).get("status")


def up(ip, timeout=600):
    return wait(lambda: ssh(ip, "true").returncode == 0, timeout, 5)


# ------------------------------------------------------------------ create
t0 = time.time()
r = cust.call("POST", "/vms", image="debian-13", plan_id=plan, name="web01", password="Guest-Passw0rd!", ssh_key=PUBKEY)
check("customer creates a server (OS, plan, hostname, password)", r[0] == 200, r)
vid = r[1]["id"]
# kill the panel in the middle of provisioning: the persistent job must resume
time.sleep(2)
os.killpg(procs["panel"].pid, signal.SIGKILL)
procs["panel"].wait()
start_panel()
admin, cust = Api("admin@test.local", "AdminPass123!"), Api("cust@test.local", "CustPass123!")
status = settled(cust, vid)
check("provisioning resumes after panel kill -9 and SSH-verifies the guest", status == "active", vm(admin, vid))
print(f"     (first boot under emulation took {int(time.time() - t0)}s)", flush=True)
info = vm(admin, vid)
ip, ip6, uid = info["ip4"], info["ip6"], info["uuid"]
# not `cloud-init status --wait`: under emulation it can outlast the ssh timeout and hide the facts
p = ssh(ip, "hostname; ip -o addr show eth0; nproc; lsblk -bdno SIZE /dev/vda", timeout=600)
check("cloud-init: hostname, static IPv4 and IPv6 applied", "web01" in p.stdout and ip + "/24" in p.stdout and ip6 + "/64" in p.stdout, p.stdout + p.stderr)
check("vCPU count and grown disk match the plan", "\n2\n" in p.stdout and str(10 * 2 ** 30) in p.stdout, p.stdout)
check("root password set at build time works over SSH", ssh(ip, "id -u", password="Guest-Passw0rd!").stdout.strip() == "0")
check("wrong password is rejected", ssh(ip, "true", password="Wrong-Passw0rd!").returncode != 0)
check("guest reaches gateway over IPv4 and IPv6", ssh(ip, "ping -c2 -W3 10.77.0.1 && ping -c2 -W3 fd00:77::1").returncode == 0)
xml = sh(["virsh", "-c", "qemu:///system", "dumpxml", "vc-" + uid]).stdout
check("virtio disk + NIC, VNC on unix socket only", "bus='virtio'" in xml and "<model type='virtio'/>" in xml and "type='vnc'" in xml and "port='" not in xml.split("<graphics")[1].split("</graphics>")[0].replace("target port", ""), xml)

if NFT:
    # ------------------------------------------------------------------ anti-spoofing from inside the guest
    p = ssh(ip, "ip addr add 10.77.0.99/32 dev eth0; ping -c2 -W2 -I 10.77.0.99 10.77.0.1; echo rc4=$?; ip addr del 10.77.0.99/32 dev eth0;"
                "ip -6 addr add fd00:77::99/128 dev eth0 nodad; ping -c2 -W2 -I fd00:77::99 fd00:77::1; echo rc6=$?; ip -6 addr del fd00:77::99/128 dev eth0;"
                "ping -c2 -W3 10.77.0.1 >/dev/null; echo legit=$?")
    check("spoofed IPv4 source from inside the guest is dropped", "rc4=1" in p.stdout and "legit=0" in p.stdout, p.stdout + p.stderr)
    check("spoofed IPv6 source from inside the guest is dropped", "rc6=1" in p.stdout, p.stdout + p.stderr)
    ssh(ip, "nohup sh -c 'ip link set eth0 address 52:54:00:de:ad:01; ip neigh flush all; ping -c3 -W2 10.77.0.1 > /root/mac.txt 2>&1; echo rc=$? >> /root/mac.txt; "
            f"ip link set eth0 address {info['mac']}; ip link set eth0 down; ip link set eth0 up; networkctl reconfigure eth0' >/dev/null 2>&1 &", timeout=30)
    time.sleep(20)
    up(ip, 120)
    p = ssh(ip, "cat /root/mac.txt")
    check("spoofed MAC from inside the guest is dropped", "rc=1" in p.stdout or "100% packet loss" in p.stdout, p.stdout + p.stderr)

    # ------------------------------------------------------------------ customer firewall
    r = cust.call("PUT", f"/vms/{vid}/firewall", default_in="drop", rules=[{"action": "accept", "proto": "icmp"}])
    time.sleep(1)
    check("firewall default drop blocks new SSH, keeps allowed ICMP", r[0] == 200 and ssh(ip, "true", timeout=30).returncode != 0
          and sh(["ping", "-c1", "-W3", ip], False).returncode == 0, r)
    cust.call("PUT", f"/vms/{vid}/firewall", default_in="drop", rules=[{"action": "accept", "proto": "tcp", "ports": "22"}])
    check("firewall rule allows SSH again and blocks ICMP", up(ip, 60) and sh(["ping", "-c1", "-W2", ip], False).returncode != 0)
    r = cust.call("PUT", f"/vms/{vid}/firewall", default_in="accept", rules=[{"action": "accept", "proto": "tcp", "ports": "22; drop"}])
    check("firewall injection attempt rejected", r[0] == 400, r)
    cust.call("PUT", f"/vms/{vid}/firewall", default_in="accept", rules=[])

# ------------------------------------------------------------------ monitoring + console
time.sleep(12)
cust.call("GET", f"/vms/{vid}/live")
time.sleep(3)
live = cust.call("GET", f"/vms/{vid}/live")[1]
check("live CPU / RAM / network / disk usage", live.get("state") == "running" and live.get("cpu") is not None
      and live.get("mem") and live.get("netin") and live.get("disk_used"), live)
check("counters for the usage graphs (CPU time, disk read/write)",
      all(isinstance(live.get(k), int) for k in ("cpu_ns", "diskrd", "diskwr")), live)
check("history has samples with CPU, network and disk rates",
      wait(lambda: any(p["cpu"] is not None and p["rx"] is not None and p["rd"] is not None
                       for p in cust.call("GET", f"/vms/{vid}/metrics?range=1h")[1]["points"]), 240),
      cust.call("GET", f"/vms/{vid}/metrics?range=1h")[1])
check("monthly traffic accumulates", wait(lambda: vm(cust, vid)["rx_total"] + vm(cust, vid)["tx_total"] > 0, 40))
tok = cust.call("POST", f"/vms/{vid}/console")[1]
cookie = "; ".join(f"{k}={v}" for k, v in cust.s.cookies.items())
ws = Client.connect("ws://127.0.0.1:8080" + tok["ws"], headers=[("Cookie", cookie)])
banner = ws.receive(timeout=20)
check("console: real VNC handshake through panel -> agent -> unix socket", bytes(banner or b"").startswith(b"RFB 003."), banner)
ws.close()
try:
    ws = Client.connect("ws://127.0.0.1:8080" + tok["ws"], headers=[("Cookie", cookie)])
    again = ws.receive(timeout=5)
except Exception:  # noqa: BLE001
    again = None
check("console token is single use", not again, again)

# ------------------------------------------------------------------ snapshots + backups (running VM)
ssh(ip, "echo one > /root/marker; sync")
r = cust.call("POST", f"/vms/{vid}/snapshots", name="s1")
check("snapshot of running VM", r[0] == 200 and settled(cust, vid) == "active"
      and cust.call("GET", f"/vms/{vid}/snapshots")[1] == ["s1"], vm(admin, vid))
ssh(ip, "echo two > /root/marker; sync")
cust.call("POST", f"/vms/{vid}/snapshots/s1/revert")
settled(cust, vid)
up(ip, 200)
check("snapshot revert restores the disk", ssh(ip, "cat /root/marker").stdout.strip() == "one", vm(admin, vid))
cust.call("DELETE", f"/vms/{vid}/snapshots/s1")
settled(cust, vid)
r = cust.call("POST", f"/vms/{vid}/backups", name="b1")
settled(cust, vid)
bk = cust.call("GET", f"/vms/{vid}/backups")[1]
check("live backup of running VM (libvirt backup-begin)", r[0] == 200 and [b["name"] for b in bk] == ["b1"], (bk, vm(admin, vid)))
ssh(ip, "echo three > /root/marker; sync")
cust.call("POST", f"/vms/{vid}/backups/b1/restore")
settled(cust, vid)
up(ip, 600)
check("restore brings back the backed-up disk", ssh(ip, "cat /root/marker").stdout.strip() == "one", vm(admin, vid))

# ------------------------------------------------------------------ power, suspend, crash recovery, password
cust.call("POST", f"/vms/{vid}/action", action="stop")
check("stop", wait(lambda: cust.call("GET", f"/vms/{vid}/live")[1].get("state") == "shut off", 60))
cust.call("POST", f"/vms/{vid}/action", action="start")
check("start", up(ip))
admin.call("POST", f"/vms/{vid}/suspend", suspend=True)
r = cust.call("POST", f"/vms/{vid}/action", action="start")
check("suspend stops the VM and locks the customer out", r[0] == 403
      and admin.call("GET", f"/vms/{vid}/live")[1].get("state") == "shut off"
      and cust.call("POST", f"/vms/{vid}/console")[0] == 403, r)
admin.call("POST", f"/vms/{vid}/suspend", suspend=False)
check("unsuspend starts it again", up(ip))
with open(f"/run/libvirt/qemu/vc-{uid}.pid") as h:
    os.kill(int(h.read()), signal.SIGKILL)
check("crashed QEMU process is restarted by the agent", up(ip, 600))
r = cust.call("POST", f"/vms/{vid}/password", password="Second-Passw0rd!")
check("password reset without guest agent falls back to cloud-init", r[0] == 200 and r[1]["method"] == "cloud-init", r)
check("new password works after the restart", wait(lambda: ssh(ip, "id -u", password="Second-Passw0rd!").stdout.strip() == "0", 600, 10))

# ------------------------------------------------------------------ second tenant VM: AlmaLinux, guest agent, isolation
r = cust.call("POST", "/vms", image="almalinux-9", plan_id=big, name="db01", password="Alma-Passw0rd!", ssh_key=PUBKEY)
vid2 = r[1].get("id")
check("AlmaLinux 9 server provisions", r[0] == 200 and settled(cust, vid2, 1500) == "active", vm(admin, vid2) if vid2 else r)
a = vm(admin, vid2)
check("second VM got distinct IPs and MAC", a["ip4"] != ip and a["ip6"] != ip6 and a["mac"] != info["mac"])
r3 = cust.call("POST", "/vms", image="debian-13", plan_id=plan, name="x", password="Guest-Passw0rd!")
check("per-customer server limit enforced", r3[0] == 403, r3)
ssh(a["ip4"], "cloud-init status --wait", timeout=600)
if NFT:
    p = ssh(a["ip4"], f"ip neigh flush all; ip addr add {ip}/32 dev eth0; arping -c3 -A -I eth0 {ip}; sleep 1; ip addr del {ip}/32 dev eth0")
    sh(["ip", "neigh", "flush", "dev", "br0"])
    sh(["ping", "-c2", "-W3", ip], False)
    neigh = sh(["ip", "neigh", "show", ip, "dev", "br0"]).stdout
    check("tenant cannot steal another tenant's IP by ARP", info["mac"] in neigh.lower(), neigh + p.stdout + p.stderr)
if wait(lambda: ssh(a["ip4"], "systemctl is-active qemu-guest-agent").stdout.strip() == "active", 200, 10):
    r = cust.call("POST", f"/vms/{vid2}/password", password="Agent-Passw0rd!")
    check("password reset through QEMU guest agent, no reboot", r[0] == 200 and r[1]["method"] == "guest-agent"
          and ssh(a["ip4"], "id -u", password="Agent-Passw0rd!").stdout.strip() == "0", r)
else:
    print("SKIP guest-agent password reset: agent not running in this image", flush=True)

# ------------------------------------------------------------------ resize, rebuild, delete
r = admin.call("POST", f"/vms/{vid}/resize", plan_id=big, reboot=True)
settled(cust, vid)
up(ip)
p = ssh(ip, "free -m | awk '/Mem:/{print $2}'; lsblk -bdno SIZE /dev/vda")
out = p.stdout.split()
check("plan change grows RAM and disk", r[0] == 200 and len(out) == 2 and int(out[0]) > 1200 and int(out[1]) == 12 * 2 ** 30, (r, p.stdout))
r = cust.call("POST", f"/vms/{vid}/rebuild", image="debian-13", password="Third-Passw0rd!", ssh_key=PUBKEY)
status = settled(cust, vid)
up(ip)
check("rebuild gives a fresh disk on the same addresses", r[0] == 200 and status == "active"
      and ssh(ip, "test -e /root/marker").returncode == 1 and vm(admin, vid)["ip4"] == ip, vm(admin, vid))
for v in (vid, vid2):
    admin.call("DELETE", f"/vms/{v}")
check("delete removes VMs, disks, backups and frees IPs", wait(lambda: not admin.call("GET", "/vms")[1], 120)
      and not os.listdir(f"{W}/vms") and not os.path.exists(f"{W}/backups/{uid}")
      and admin.call("GET", "/dashboard")[1]["ips_used"] == 0, (os.listdir(f"{W}/vms"), admin.call("GET", "/vms")[1]))
check("no libvirt domains left", not sh(["virsh", "-c", "qemu:///system", "list", "--all", "--name"]).stdout.strip())
check("no password appears in panel or agent logs", not sh(["grep", "-l", "-e", "Passw0rd", f"{W}/agent.log", f"{W}/panel.log"], False).stdout)

os.killpg(procs["panel"].pid, signal.SIGTERM)
procs["agent"].terminate()
print(f"\n{len(fails)} failure(s): {fails}" if fails else "\nALL PASSED", flush=True)
sys.exit(1 if fails else 0)
