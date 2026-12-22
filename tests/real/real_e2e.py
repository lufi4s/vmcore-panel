#!/opt/vmcore/venv/bin/python
"""Real-server validation. Run as root ON an installed all-in-one VMCore host:

    /opt/vmcore/venv/bin/python tests/real/real_e2e.py [--image debian-13] [--image2 almalinux-9] [--slow 1]

It creates two throwaway customers and VMs through the public API, checks them from inside the guests,
removes everything it created and writes evidence-<date>.json. VMs it did not create are never modified.
Requires the private NAT subnet (or any subnet this host can SSH into) with two free addresses.
--slow N multiplies every timeout (nested / emulated test hosts).
"""
import argparse
import http.cookiejar
import json
import os
import platform
import re
import secrets
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from simple_websocket import Client

ap = argparse.ArgumentParser()
ap.add_argument("--panel", default="https://127.0.0.1:8443")
ap.add_argument("--image", default="debian-13")
ap.add_argument("--image2", default="almalinux-9")
ap.add_argument("--slow", type=float, default=1.0)
ap.add_argument("--keep", action="store_true", help="keep the test VMs for manual inspection")
A = ap.parse_args()
RESULTS = []
TAG = "e2e" + secrets.token_hex(3)
PW = "E2e-" + secrets.token_hex(8) + "!"
TMP = tempfile.mkdtemp()
CTX = ssl.create_default_context()
CTX.check_hostname, CTX.verify_mode = False, ssl.CERT_NONE  # local self-signed certificate


def record(name, status, detail=""):
    RESULTS.append({"test": name, "result": status, "detail": str(detail)[:600], "at": time.strftime("%F %T")})
    print(f"{status:4} {name}" + (f"   -> {str(detail)[:400]}" if status != "PASS" else ""), flush=True)


def check(name, ok, detail=""):
    record(name, "PASS" if ok else "FAIL", "" if ok else detail)
    return bool(ok)


def sh(cmd, timeout=120, **kw):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout * A.slow, stdin=subprocess.DEVNULL, **kw)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "timeout")


def wait(fn, timeout, step=5):
    end = time.time() + timeout * A.slow
    while time.time() < end:
        try:
            value = fn()
        except (OSError, ValueError, KeyError, TypeError):
            value = None
        if value:
            return value
        time.sleep(step)
    return None


class Api:
    def __init__(self, email, password):
        self.jar = http.cookiejar.CookieJar()
        self.open = urllib.request.build_opener(urllib.request.HTTPSHandler(context=CTX),
                                                urllib.request.HTTPCookieProcessor(self.jar)).open
        code, body = self("POST", "/login", email=email, password=password)
        if code != 200:
            sys.exit(f"login failed for {email}: {code} {body}")

    def __call__(self, method, path, **data):
        req = urllib.request.Request(A.panel + "/api" + path, method=method,
                                     data=json.dumps(data).encode() if method != "GET" else None,
                                     headers={"X-Requested-With": "panel", "Content-Type": "application/json"})
        try:
            with self.open(req, timeout=180 * A.slow) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.load(e)
            except ValueError:
                return e.code, {}


def ssh(ip, command, password=None, timeout=90):
    opts = ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
            "-o", f"ConnectTimeout={int(20 * A.slow)}"]
    env = None
    if password:
        ask = f"{TMP}/askpass"
        with open(ask, "w") as h:
            h.write('#!/bin/sh\nprintf "%s\\n" "$SSH_PW"\n')
        os.chmod(ask, 0o700)
        opts += ["-o", "PubkeyAuthentication=no", "-o", "NumberOfPasswordPrompts=1"]
        env = dict(os.environ, SSH_ASKPASS=ask, SSH_ASKPASS_REQUIRE="force", SSH_PW=password, DISPLAY=":0")
    else:
        opts += ["-i", f"{TMP}/id", "-o", "BatchMode=yes"]
    return sh(["ssh", *opts, f"root@{ip}", command], timeout=timeout, env=env, start_new_session=True)


def up(ip, timeout=600):
    return wait(lambda: ssh(ip, "true").returncode == 0, timeout)


def ping(ip):
    return sh(["ping", "-c2", "-W4", ip]).returncode == 0


def virsh(*args):
    return sh(["virsh", "-c", "qemu:///system", *args]).stdout.strip()


def main():
    sh(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", f"{TMP}/id"])
    with open(f"{TMP}/id.pub") as h:
        pubkey = h.read().strip()
    with open("/root/vmcore/admin-login.txt") as h:
        login = dict(re.findall(r"^(Admin|Password): (\S+)", h.read(), re.M))
    admin = Api(login["Admin"], login["Password"])
    before = set(virsh("list", "--all", "--name").split())

    check("SELinux is enforcing", sh(["getenforce"]).stdout.strip() == "Enforcing", sh(["getenforce"]).stdout)
    listeners = sh(["ss", "-Hltnp"]).stdout
    check("libvirt has no network listener", not re.search(r'"(libvirtd|virtproxyd|virtqemud)"', listeners), listeners)
    check("node agent listens on loopback only", re.search(r"127\.0\.0\.1:8765\b", listeners), listeners)
    check("panel and agent services active",
          sh(["systemctl", "is-active", "vmcore-panel", "vmcore-agent"]).stdout.split() == ["active", "active"])
    nodes = admin("GET", "/nodes")[1]
    code, health = admin("GET", f"/nodes/{nodes[0]['id']}/health")
    check("node healthy: KVM + libvirt", code == 200 and health["kvm"] and health["libvirt"], health)
    admin("GET", f"/nodes/{nodes[0]['id']}/image-status")
    have = {i["key"]: i for i in admin("GET", "/images")[1]}
    if not check(f"test images present ({A.image}, {A.image2})", A.image in have and A.image2 in have,
                 "run: systemctl start vmcore-images"):
        return

    plan = admin("POST", "/plans", name=TAG, cores=2, ram=1024, disk=12, public=True)[1]["id"]
    plan2 = admin("POST", "/plans", name=TAG + "-big", cores=2, ram=1536, disk=14, public=True)[1]["id"]
    users, clients, vms = [], [], []
    for n in (1, 2):
        email = f"{TAG}-{n}@example.invalid"
        users.append(admin("POST", "/users", email=email, password=PW, vm_limit=1)[1]["id"])
        clients.append(Api(email, PW))
    c1, c2 = clients

    def vm(vid):
        return admin("GET", f"/vms/{vid}")[1]

    def settled(vid, timeout=900):
        wait(lambda: (vm(vid).get("job") or {}).get("state") not in ("queued", "running", "rollback_pending"), timeout)
        return vm(vid).get("status")

    try:
        t0 = time.time()
        code, r = c1("POST", "/vms", image=A.image, plan_id=plan, name=f"{TAG}-a", password=PW, ssh_key=pubkey)
        if not check("customer creates a server", code == 200, r):
            return
        vid = r["id"]
        vms.append(vid)
        status = settled(vid, 1200)
        if not check("server provisioned and SSH verified", status == "active", vm(vid)):
            return
        record("first boot time", "PASS", f"{int(time.time() - t0)} s")
        info = vm(vid)
        ip, uid, dom = info["ip4"], info["uuid"], "vc-" + info["uuid"]
        ssh(ip, "cloud-init status --wait", timeout=600)
        p = ssh(ip, "hostname; ip -o addr show eth0; nproc; lsblk -bdno SIZE /dev/vda; systemd-detect-virt")
        check("cloud-init applied hostname and static address", f"{TAG}-a" in p.stdout and ip + "/" in p.stdout, p.stdout + p.stderr)
        check("vCPU and disk size match plan", "\n2\n" in p.stdout and str(12 * 2 ** 30) in p.stdout, p.stdout)
        check("guest runs under KVM", p.stdout.strip().endswith("kvm"), p.stdout)
        check("root password works over SSH", ssh(ip, "id -u", password=PW).stdout.strip() == "0")
        gw = ssh(ip, "ip -4 route show default").stdout.split()[2]
        xml = virsh("dumpxml", dom)
        check("host-passthrough CPU, VirtIO disk and NIC", "host-passthrough" in xml and "bus='virtio'" in xml
              and "<model type='virtio'/>" in xml, xml)
        check("VNC is a unix socket (no TCP port)", re.search(r"<graphics type='vnc'[^>]*>\s*<listen type='socket'", xml), xml)
        check("QEMU is confined by SELinux (sVirt)", "svirt_t" in sh(["ps", "-eZ"]).stdout or "svirt_tcg_t" in sh(["ps", "-eZ"]).stdout)

        # ---- anti-spoofing, from inside the guest
        check("nftables isolation chain loaded", "o_vc-" in sh(["nft", "list", "table", "bridge", "vmcore"]).stdout)
        fake = ".".join(ip.split(".")[:3] + ["99"])
        p = ssh(ip, f"ping -c2 -W3 {gw} >/dev/null; echo legit=$?; ip addr add {fake}/32 dev eth0; "
                    f"ping -c3 -W3 -I {fake} {gw} >/dev/null; echo spoof=$?; ip addr del {fake}/32 dev eth0")
        check("spoofed IPv4 source is dropped", "legit=0" in p.stdout and "spoof=1" in p.stdout, p.stdout + p.stderr)
        ssh(ip, f"nohup sh -c 'ip link set eth0 address 52:54:00:de:ad:01; ip neigh flush all; ping -c3 -W3 {gw} >/dev/null; "
                f"echo mac=$? > /root/mac.txt; ip link set eth0 address {info['mac']}; reboot' >/dev/null 2>&1 &")
        time.sleep(30 * A.slow)
        up(ip)
        p = ssh(ip, "cat /root/mac.txt")
        check("spoofed MAC is dropped", "mac=1" in p.stdout, p.stdout + p.stderr)

        # ---- customer firewall
        code, r = c1("PUT", f"/vms/{vid}/firewall", default_in="drop", rules=[{"action": "accept", "proto": "icmp"}])
        time.sleep(2)
        check("firewall: default drop blocks SSH, ICMP rule passes", code == 200 and ssh(ip, "true", timeout=40).returncode != 0 and ping(ip), r)
        c1("PUT", f"/vms/{vid}/firewall", default_in="drop", rules=[{"action": "accept", "proto": "tcp", "ports": "22"}])
        check("firewall: port 22 rule restores SSH and ICMP is blocked", up(ip, 90) and not ping(ip))
        c1("PUT", f"/vms/{vid}/firewall", default_in="accept", rules=[])

        # ---- isolation between customers
        check("other customer cannot see or control the server",
              c2("GET", f"/vms/{vid}")[0] == 404 and c2("POST", f"/vms/{vid}/action", action="stop")[0] == 404
              and c2("POST", f"/vms/{vid}/console")[0] == 404 and c2("GET", f"/vms/{vid}/backups")[0] == 404)

        # ---- usage and console
        c1("GET", f"/vms/{vid}/live")
        time.sleep(8)
        live = c1("GET", f"/vms/{vid}/live")[1]
        check("usage: CPU, RAM, network and disk", live.get("cpu") is not None and live.get("mem") and live.get("netin") and live.get("disk_used"), live)
        code, tok = c1("POST", f"/vms/{vid}/console")
        cookie = "; ".join(f"{c.name}={c.value}" for c in c1.jar)
        try:
            ws = Client.connect("wss" + A.panel[5:] + tok["ws"], headers=[("Cookie", cookie)], ssl_context=CTX)
            banner = bytes(ws.receive(timeout=30 * A.slow) or b"")
            ws.close()
        except Exception as e:  # noqa: BLE001
            banner = repr(e).encode()
        check("console: VNC handshake through the panel", banner.startswith(b"RFB 003."), banner)

        # ---- snapshots and backups
        ssh(ip, "echo one > /root/marker; sync")
        c1("POST", f"/vms/{vid}/snapshots", name="s1")
        settled(vid)
        check("snapshot of a running server", c1("GET", f"/vms/{vid}/snapshots")[1] == ["s1"], vm(vid))
        ssh(ip, "echo two > /root/marker; sync")
        c1("POST", f"/vms/{vid}/snapshots/s1/revert")
        settled(vid)
        up(ip)
        check("snapshot revert", ssh(ip, "cat /root/marker").stdout.strip() == "one", vm(vid))
        c1("DELETE", f"/vms/{vid}/snapshots/s1")
        settled(vid)
        c1("POST", f"/vms/{vid}/backups", name="b1")
        settled(vid)
        backups = c1("GET", f"/vms/{vid}/backups")[1]
        check("online backup", [b["name"] for b in backups] == ["b1"], (backups, vm(vid)))
        ssh(ip, "echo three > /root/marker; sync")
        c1("POST", f"/vms/{vid}/backups/b1/restore")
        settled(vid)
        up(ip)
        check("restore from backup", ssh(ip, "cat /root/marker").stdout.strip() == "one", vm(vid))

        # ---- power, suspend, recovery, password
        c1("POST", f"/vms/{vid}/action", action="stop")
        check("stop", wait(lambda: c1("GET", f"/vms/{vid}/live")[1].get("state") == "shut off", 120))
        c1("POST", f"/vms/{vid}/action", action="start")
        check("start", up(ip))
        admin("POST", f"/vms/{vid}/suspend", suspend=True)
        check("suspend powers off and locks out the customer", c1("POST", f"/vms/{vid}/action", action="start")[0] == 403
              and virsh("domstate", dom) == "shut off")
        admin("POST", f"/vms/{vid}/suspend", suspend=False)
        check("unsuspend", up(ip))
        sh(["pkill", "-KILL", "-f", f"guest={dom}"])
        check("killed QEMU process is restarted automatically", up(ip, 900), virsh("domstate", dom, "--reason"))
        sh(["systemctl", "restart", "vmcore-agent", "vmcore-panel"])
        check("services restart without touching the running server", wait(lambda: admin("GET", "/me")[0] == 200, 120)
              and ssh(ip, "true").returncode == 0 and "o_vc-" in sh(["nft", "list", "table", "bridge", "vmcore"]).stdout)
        code, r = c1("POST", f"/vms/{vid}/password", password=PW + "2")
        check("password reset", code == 200 and wait(lambda: ssh(ip, "id -u", password=PW + "2").stdout.strip() == "0", 900), (code, r))
        record("password reset method (first image)", "PASS", r.get("method"))

        # ---- second tenant
        code, r = c2("POST", "/vms", image=A.image2, plan_id=plan2, name=f"{TAG}-b", password=PW, ssh_key=pubkey)
        vid2 = r.get("id")
        if vid2:
            vms.append(vid2)
        if check(f"second server ({A.image2}) provisions", code == 200 and settled(vid2, 1800) == "active", vm(vid2) if vid2 else r):
            b = vm(vid2)
            ssh(b["ip4"], "cloud-init status --wait", timeout=900)
            ssh(b["ip4"], f"ip addr add {ip}/32 dev eth0; command -v arping && arping -c3 -A -I eth0 {ip}; ping -c2 -W2 -I {ip} {gw}; ip addr del {ip}/32 dev eth0")
            sh(["ip", "neigh", "flush", "dev", "vcnat0"])
            ping(ip)
            neigh = sh(["ip", "neigh", "show", ip]).stdout.lower()
            check("tenant cannot take over another tenant's IP (ARP)", info["mac"] in neigh, neigh)
            if wait(lambda: ssh(b["ip4"], "systemctl is-active qemu-guest-agent").stdout.strip() == "active", 300):
                code, r = c2("POST", f"/vms/{vid2}/password", password=PW + "3")
                check("password reset through guest agent without reboot", code == 200 and r.get("method") == "guest-agent"
                      and ssh(b["ip4"], "id -u", password=PW + "3").stdout.strip() == "0", r)
            else:
                record("password reset through guest agent", "SKIP", "agent not active in the guest")

        # ---- resize and rebuild
        admin("POST", f"/vms/{vid}/resize", plan_id=plan2, reboot=True)
        settled(vid)
        up(ip)
        out = ssh(ip, "awk '/MemTotal/{print int($2/1024)}' /proc/meminfo; lsblk -bdno SIZE /dev/vda").stdout.split()
        check("plan change grows RAM and disk", len(out) == 2 and int(out[0]) > 1200 and int(out[1]) == 14 * 2 ** 30, out)
        c1("POST", f"/vms/{vid}/rebuild", image=A.image, password=PW, ssh_key=pubkey)
        status = settled(vid, 1200)
        up(ip)
        check("rebuild: fresh disk, same address", status == "active" and ssh(ip, "test -e /root/marker").returncode == 1, vm(vid))
    finally:
        if not A.keep:
            uuids = [vm(v).get("uuid") for v in vms]
            for v in vms:
                settled(v, 600)
                admin("DELETE", f"/vms/{v}")
            gone = wait(lambda: not [x for x in admin("GET", "/vms")[1] if x["id"] in vms], 300)
            left = [u for u in uuids if u and any(f.startswith(u) for f in os.listdir("/var/lib/libvirt/images/vmcore"))]
            check("delete removes domains and disks", gone and not left and set(virsh("list", "--all", "--name").split()) == before,
                  (left, virsh("list", "--all")))
            for u in users:
                admin("DELETE", f"/users/{u}")
            for p in (plan, plan2):
                admin("DELETE", f"/plans/{p}")
        leak = sh(["journalctl", "-u", "vmcore-agent", "-u", "vmcore-panel", "--no-pager", "-q"]).stdout
        check("no test password in service logs", PW not in leak)


if __name__ == "__main__":
    if os.geteuid() != 0:
        sys.exit("run as root on the VMCore host")
    try:
        main()
    except Exception as e:  # noqa: BLE001
        record("test run aborted", "FAIL", repr(e))
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
        out = f"evidence-{time.strftime('%Y%m%d-%H%M%S')}.json"
        with open("/proc/cpuinfo") as h:
            cpu = re.search(r"model name\s*: (.*)", h.read())
        with open(out, "w") as h:
            json.dump({"host": platform.platform(), "cpu": cpu and cpu.group(1),
                       "virt": sh(["systemd-detect-virt"]).stdout.strip(), "results": RESULTS}, h, indent=1)
        bad = [r for r in RESULTS if r["result"] == "FAIL"]
        print(f"\n{len(RESULTS)} checks, {len(bad)} failed. Evidence: {out}")
        sys.exit(1 if bad else 0)
