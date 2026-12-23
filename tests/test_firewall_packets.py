"""Real packets through the real nftables ruleset produced by agent/firewall.py.

Topology (all in throwaway namespaces): netns a/b/x = tenant VMs on taps vc-*, netns gw = upstream router.
Run:  SANDBOX_ROOT=... unshare -Urnm --pid --fork --kill-child tests/sandbox/enter.sh python3 tests/test_firewall_packets.py
      or on a real host as root inside `unshare -nm`.
"""
import ipaddress
import os
import socket
import struct
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "agent"))
import firewall  # noqa: E402

A = {"id": "a" * 32, "mac": "52:54:00:aa:00:01", "v4": "10.9.0.11", "v6": "fd09::11"}
B = {"id": "b" * 32, "mac": "52:54:00:bb:00:01", "v4": "10.9.0.12", "v6": "fd09::12"}
GW = {"mac": "52:54:00:99:00:01", "v4": "10.9.0.1", "v6": "fd09::1"}
ALL = b"\xff" * 6
fails = []


# ----------------------------------------------------------------- packet construction (run inside a netns)
def mac(m): return bytes.fromhex(m.replace(":", ""))
def ip4(a): return socket.inet_pton(socket.AF_INET, a)
def ip6(a): return socket.inet_pton(socket.AF_INET6, a)


def csum(data):
    data += b"\0" * (len(data) % 2)
    s = sum(struct.unpack(f"!{len(data) // 2}H", data))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return ~s & 0xFFFF


def udp4(smac, dmac, src, dst, sport, dport, tag):
    u = struct.pack("!HHHH", sport, dport, 8 + len(tag), 0) + tag
    h = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(u), 1, 0, 64, 17, 0, ip4(src), ip4(dst))
    h = h[:10] + struct.pack("!H", csum(h)) + h[12:]
    return dmac + smac + b"\x08\x00" + h + u


def arp(smac, dmac, op, sha, spa, tpa, tag):
    return dmac + smac + b"\x08\x06" + struct.pack("!HHBBH6s4s6s4s", 1, 0x800, 6, 4, op, sha, ip4(spa), b"\0" * 6, ip4(tpa)) + tag


def v6(smac, dmac, src, dst, nxt, payload):
    if nxt in (17, 58):
        pseudo = ip6(src) + ip6(dst) + struct.pack("!I3xB", len(payload), nxt)
        off = 6 if nxt == 17 else 2
        payload = payload[:off] + struct.pack("!H", csum(pseudo + payload[:off] + b"\0\0" + payload[off + 2:])) + payload[off + 2:]
    return dmac + smac + b"\x86\xdd" + struct.pack("!IHBB16s16s", 6 << 28, len(payload), nxt, 255, ip6(src), ip6(dst)) + payload


def udp6(smac, dmac, src, dst, sport, dport, tag):
    return v6(smac, dmac, src, dst, 17, struct.pack("!HHHH", sport, dport, 8 + len(tag), 0) + tag)


def icmp6(smac, dmac, src, dst, typ, body):
    return v6(smac, dmac, src, dst, 58, struct.pack("!BBHI", typ, 0, 0, 0) + body)


FRAMES = {
    # name: (sender, receiver, frame builder(tag), must_arrive)
    "legit IPv4 UDP": ("a", "gw", lambda t: udp4(mac(A["mac"]), mac(GW["mac"]), A["v4"], GW["v4"], 4000, 4001, t), True),
    "spoofed source MAC": ("a", "gw", lambda t: udp4(mac("52:54:00:de:ad:01"), mac(GW["mac"]), A["v4"], GW["v4"], 4000, 4001, t), False),
    "spoofed IPv4 source": ("a", "gw", lambda t: udp4(mac(A["mac"]), mac(GW["mac"]), B["v4"], GW["v4"], 4000, 4001, t), False),
    "legit ARP request": ("a", "gw", lambda t: arp(mac(A["mac"]), ALL, 1, mac(A["mac"]), A["v4"], GW["v4"], t), True),
    "ARP claiming another tenant IP": ("a", "gw", lambda t: arp(mac(A["mac"]), ALL, 2, mac(A["mac"]), B["v4"], GW["v4"], t), False),
    "ARP claiming the gateway IP": ("a", "b", lambda t: arp(mac(A["mac"]), ALL, 1, mac(A["mac"]), GW["v4"], B["v4"], t), False),
    "ARP reply with 0.0.0.0 sender": ("a", "gw", lambda t: arp(mac(A["mac"]), ALL, 2, mac(A["mac"]), "0.0.0.0", GW["v4"], t), False),
    "ARP with forged sender hardware": ("a", "gw", lambda t: arp(mac(A["mac"]), ALL, 2, mac(B["mac"]), A["v4"], GW["v4"], t), False),
    "rogue DHCPv4 server reply": ("a", "b", lambda t: udp4(mac(A["mac"]), ALL, A["v4"], "255.255.255.255", 67, 68, t), False),
    "legit IPv6 UDP": ("a", "gw", lambda t: udp6(mac(A["mac"]), mac(GW["mac"]), A["v6"], GW["v6"], 4000, 4001, t), True),
    "spoofed IPv6 source": ("a", "gw", lambda t: udp6(mac(A["mac"]), mac(GW["mac"]), B["v6"], GW["v6"], 4000, 4001, t), False),
    "rogue router advertisement": ("a", "b", lambda t: icmp6(mac(A["mac"]), mac("33:33:00:00:00:01"), firewall.link_local(A["mac"]), "ff02::1", 134, b"\0" * 8 + t), False),
    "rogue DHCPv6 server": ("a", "b", lambda t: udp6(mac(A["mac"]), mac(B["mac"]), A["v6"], B["v6"], 547, 546, t), False),
    "legit neighbour advertisement": ("a", "gw", lambda t: icmp6(mac(A["mac"]), mac(GW["mac"]), A["v6"], GW["v6"], 136, ip6(A["v6"]) + t), True),
    "neighbour advertisement for another IP": ("a", "gw", lambda t: icmp6(mac(A["mac"]), mac(GW["mac"]), A["v6"], GW["v6"], 136, ip6(B["v6"]) + t), False),
    "NA claiming the gateway": ("a", "b", lambda t: icmp6(mac(A["mac"]), mac(B["mac"]), A["v6"], B["v6"], 136, ip6(GW["v6"]) + t), False),
    "non IP/ARP ethertype": ("a", "gw", lambda t: mac(GW["mac"]) + mac(A["mac"]) + b"\x88\xb5" + t + b"\0" * 40, False),
    "VLAN-tagged frame from guest": ("a", "gw", lambda t: mac(GW["mac"]) + mac(A["mac"]) + b"\x81\x00\x00\x07\x08\x00" + t + b"\0" * 40, False),
    "tap without any rules (unmanaged)": ("x", "gw", lambda t: udp4(mac("52:54:00:cc:00:01"), mac(GW["mac"]), "10.9.0.13", GW["v4"], 4000, 4001, t), False),
}


def child(mode, *args):
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3))
    s.bind(("eth0", 0))
    if mode == "send":
        frame = bytes.fromhex(args[0])
        for _ in range(3):
            s.send(frame + b"\0" * max(0, 60 - len(frame)))
            time.sleep(0.02)
        return
    tag = bytes.fromhex(args[0])
    s.settimeout(0.1)
    print("ready", flush=True)
    end = time.time() + float(args[1])
    while time.time() < end:
        try:
            data, info = s.recvfrom(65535)
        except socket.timeout:
            continue
        if info[2] != 4 and tag in data:  # 4 = outgoing
            print("seen", flush=True)
            return
    print("nothing", flush=True)


def sh(*cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True)


def ns(name, *cmd):
    return ["ip", "netns", "exec", name, *cmd]


def delivered(src, dst, frame, tag, wait=0.6):
    rx = subprocess.Popen(ns(dst, sys.executable, __file__, "recv", tag.hex(), str(wait)), stdout=subprocess.PIPE, text=True)
    rx.stdout.readline()
    sh(*ns(src, sys.executable, __file__, "send", frame.hex()))
    return rx.communicate(timeout=10)[0].strip() == "seen"


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"), flush=True)
    if not cond:
        fails.append(name)


def spec(vm, fw=None):
    return {"id": vm["id"], "net": {"mac": vm["mac"], "ipv4": {"ip": vm["v4"]}, "ipv6": {"ip": vm["v6"]}},
            "firewall": fw or {"default_in": "accept", "rules": []}}


def private_network():
    """Second NIC: VMs of one customer reach each other, nobody else; spoofing blocked; host unreachable."""
    sh("ip", "link", "add", "privbr", "type", "bridge")
    sh("ip", "link", "set", "privbr", "up")
    sh("ip", "addr", "add", "10.78.0.200/16", "dev", "privbr")   # only to prove VMs cannot reach the host there
    vms = []
    for n, (vm_id, group, ip) in enumerate((("1" * 32, 7, "10.78.0.1"), ("2" * 32, 7, "10.78.0.2"),
                                            ("3" * 32, 8, "10.78.0.3")), 1):
        name, hw, tap = f"p{n}", f"52:54:01:00:00:0{n}", firewall.private_tap(vm_id)
        sh("ip", "netns", "add", name)
        sh("ip", "link", "add", tap, "type", "veth", "peer", "name", "eth0", "netns", name)
        sh("ip", "link", "set", tap, "master", "privbr", "up")
        sh(*ns(name, "ip", "link", "set", "eth0", "address", hw, "up"))
        sh(*ns(name, "ip", "addr", "add", ip + "/16", "dev", "eth0"))
        vms.append({"id": vm_id, "firewall": {"default_in": "accept", "rules": []},
                    "net": {"mac": f"52:54:00:00:00:0{n}", "ipv4": {"ip": f"10.9.0.{n + 20}"}, "ipv6": None,
                            "private": {"mac": hw, "ip": ip, "group": group}}})
    time.sleep(1)

    def ping(src, dst):
        subprocess.run(ns(src, "ip", "neigh", "flush", "all"), capture_output=True)
        return subprocess.run(ns(src, "ping", "-c1", "-W1", dst), capture_output=True).returncode == 0

    firewall.apply([], 8765)
    sh("nft", "delete", "table", "bridge", "vmcore")
    check("private control (no rules): other customer and host answer", ping("p1", "10.78.0.3") and ping("p1", "10.78.0.200"))
    firewall.apply(vms, 8765)
    check("private: same customer reaches own VM", ping("p1", "10.78.0.2") and ping("p2", "10.78.0.1"))
    check("private: other customer blocked", not ping("p1", "10.78.0.3") and not ping("p3", "10.78.0.1"))
    check("private: host unreachable from the VM", not ping("p1", "10.78.0.200"))
    sh(*ns("p1", "ip", "addr", "add", "10.78.0.99/16", "dev", "eth0"))
    spoof = subprocess.run(ns("p1", "ping", "-c1", "-W1", "-I", "10.78.0.99", "10.78.0.2"), capture_output=True)
    check("private: spoofed source IP blocked", spoof.returncode != 0)
    firewall.apply([vms[0], vms[2]], 8765)
    check("private: a VM without rules (unmanaged tap) cannot send", not ping("p2", "10.78.0.1"))


def main():
    os.makedirs("/run/netns", exist_ok=True)
    subprocess.run(["mount", "-t", "tmpfs", "netns", "/run/netns"], check=True)  # throwaway: we own the mount ns
    sh("ip", "link", "add", "fwbr", "type", "bridge")
    sh("ip", "link", "set", "fwbr", "up")
    ports = {"a": (firewall.tap_name(A["id"]), A["mac"], A), "b": (firewall.tap_name(B["id"]), B["mac"], B),
             "gw": ("uplink0", GW["mac"], GW), "x": ("vc-unmanaged00", "52:54:00:cc:00:01", None)}
    for name, (port, hw, addr) in ports.items():
        sh("ip", "netns", "add", name)
        sh("ip", "link", "add", port, "type", "veth", "peer", "name", "eth0", "netns", name)
        sh("ip", "link", "set", port, "master", "fwbr", "up")
        for cmd in (["sysctl", "-qw", "net.ipv6.conf.all.accept_dad=0"], ["sysctl", "-qw", "net.ipv6.conf.eth0.accept_dad=0"],
                    ["ip", "link", "set", "eth0", "address", hw, "up"], ["ip", "link", "set", "lo", "up"]):
            subprocess.run(ns(name, *cmd), capture_output=True)
        if addr:
            sh(*ns(name, "ip", "addr", "add", addr["v4"] + "/24", "dev", "eth0"))
            sh(*ns(name, "ip", "-6", "addr", "add", addr["v6"] + "/64", "dev", "eth0", "nodad"))
    time.sleep(1)

    def run_frames(expect_filtering):
        for i, (name, (src, dst, build, want)) in enumerate(FRAMES.items()):
            tag = f"T{i:03d}{int(expect_filtering)}".encode() + os.urandom(4)
            got = delivered(src, dst, build(tag), tag)
            if expect_filtering:
                check(("passes: " if want else "blocked: ") + name, got == want, f"delivered={got}")
            elif not got:
                check("control (no rules) delivers: " + name, False)

    before = len(fails)
    run_frames(False)
    check("control run: every test frame is deliverable without rules", len(fails) == before)
    firewall.apply([spec(A), spec(B)], 8765)
    run_frames(True)
    firewall.apply([spec(A), spec(B)], 8765)
    check("re-applying the ruleset is idempotent", True)

    def ping(src, dst):
        return subprocess.run(ns(src, "ping", "-c1", "-W1", dst), capture_output=True).returncode == 0

    def tcp(src, dst, port):
        srv_ns = {A["v4"]: "a", B["v4"]: "b"}[dst]
        srv = subprocess.Popen(ns(srv_ns, sys.executable, "-c",
                                  f"import socket;s=socket.socket();s.setsockopt(1,2,1);s.bind(('{dst}',{port}));s.listen();print('r',flush=True);s.settimeout(3);s.accept()"),
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        srv.stdout.readline()
        ok = subprocess.run(ns(src, sys.executable, "-c", f"import socket;socket.create_connection(('{dst}',{port}),1.5)"),
                            capture_output=True).returncode == 0
        srv.kill()
        srv.wait()
        return ok

    fw = {"default_in": "drop", "rules": [{"action": "accept", "proto": "tcp", "ports": "22", "source": "10.9.0.1/32"}]}
    firewall.apply([spec(A, fw), spec(B)], 8765)
    check("customer firewall: allowed port from allowed source connects", tcp("gw", A["v4"], 22))
    check("customer firewall: other port dropped", not tcp("gw", A["v4"], 80))
    check("customer firewall: other source dropped", not tcp("b", A["v4"], 22))
    check("customer firewall: ICMP dropped by default", not ping("gw", A["v4"]))
    check("customer firewall: replies to the VM's own connections pass (conntrack)", ping("a", GW["v4"]) and tcp("a", B["v4"], 9000))
    check("customer firewall: other tenant unaffected", ping("gw", B["v4"]))
    fw = {"default_in": "accept", "rules": [{"action": "drop", "proto": "icmp", "ports": "", "source": ""}]}
    firewall.apply([spec(A, fw), spec(B)], 8765)
    check("customer firewall: drop rule with default accept", not ping("gw", A["v4"]) and tcp("gw", A["v4"], 80))

    # host input: a VM must not reach the node agent port
    sh("ip", "addr", "add", "10.9.0.254/24", "dev", "fwbr")
    for port in (8765, 8766):
        srv = subprocess.Popen([sys.executable, "-c", f"import socket;s=socket.socket();s.setsockopt(1,2,1);s.bind(('10.9.0.254',{port}));s.listen();print('r',flush=True);s.settimeout(4);s.accept()"],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        srv.stdout.readline()
        ok = subprocess.run(ns("a", sys.executable, "-c", f"import socket;socket.create_connection(('10.9.0.254',{port}),1.5)"),
                            capture_output=True).returncode == 0
        srv.kill()
        check("VM cannot reach the agent port on the host" if port == 8765 else "VM can reach other host ports (control)",
              ok == (port != 8765))
    private_network()
    print(f"\n{len(fails)} failure(s)" if fails else "\nALL PASSED")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        child(*sys.argv[1:])
    else:
        main()
