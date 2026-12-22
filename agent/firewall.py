"""nftables (bridge family) tenant isolation: MAC/ARP/IPv4/IPv6/NDP anti-spoofing plus per-VM inbound rules.

The whole `table bridge vmcore` is regenerated from the saved VM specs and replaced atomically, so it is always
consistent with agent state and safe to re-apply after a reboot. Other nftables tables (firewalld, libvirt)
are never touched. Fail closed: a `vc-*` tap without its own egress chain cannot send anything.
"""
import ipaddress

from util import run

TABLE = "bridge vmcore"


def tap_name(vm_id):
    return "vc-" + vm_id[:12]


def link_local(mac):
    b = [int(x, 16) for x in mac.split(":")]
    b[0] ^= 2
    eui = bytes(b[:3] + [0xFF, 0xFE] + b[3:])
    return str(ipaddress.IPv6Address(b"\xfe\x80" + b"\x00" * 6 + eui))


def egress_chain(spec):
    """Traffic coming FROM the VM."""
    net = spec["net"]
    mac, tap = net["mac"], tap_name(spec["id"])
    v4 = net["ipv4"] and net["ipv4"]["ip"]
    v6 = net["ipv6"] and net["ipv6"]["ip"]
    out = [f"chain o_{tap} {{", f"  ether saddr != {mac} drop"]
    if v4:
        out += [f"  ether type arp arp saddr ether != {mac} drop",
                f"  ether type arp arp operation reply arp saddr ip != {v4} drop",
                f"  ether type arp arp saddr ip != {{ {v4}, 0.0.0.0 }} drop",
                f"  ether type ip ip saddr != {v4} drop",
                "  ether type ip udp sport 67 drop"]
    else:
        out += ["  ether type arp drop", "  ether type ip drop"]
    if v6:
        ll = link_local(mac)
        out += [f"  ether type ip6 ip6 saddr != {{ {v6}, {ll}, :: }} drop",
                "  ether type ip6 icmpv6 type { nd-router-advert, nd-redirect } drop",
                "  ether type ip6 udp sport 547 drop",
                "  ether type ip6 ip6 saddr :: meta l4proto != icmpv6 drop",
                # neighbour advertisement may only claim our own address (target field)
                f"  ether type ip6 icmpv6 type nd-neighbor-advert @th,64,128 != {_hex(v6)} "
                f"@th,64,128 != {_hex(ll)} drop"]
    else:
        out.append("  ether type ip6 drop")
    out += ["  ether type != { ip, ip6, arp } drop", "}"]
    return out


def _hex(ip):
    return "0x" + ipaddress.IPv6Address(ip).packed.hex()


def ingress_chain(spec):
    """Customer firewall: traffic going TO the VM."""
    fw, tap = spec["firewall"], tap_name(spec["id"])
    if fw["default_in"] == "accept" and not fw["rules"]:
        return None
    out = [f"chain i_{tap} {{", "  ether type arp accept",
           "  ether type ip6 icmpv6 type { nd-neighbor-solicit, nd-neighbor-advert, nd-router-advert, "
           "packet-too-big, time-exceeded, parameter-problem } accept",
           "  ct state established,related accept"]
    for r in fw["rules"]:
        fams = ["ip", "ip6"]
        if r["source"]:
            fams = ["ip6" if ":" in r["source"] else "ip"]
        for fam in fams:
            m = [f"ether type {fam}"]
            if r["source"]:
                m.append(f"{fam} saddr {r['source']}")
            if r["proto"] in ("tcp", "udp"):
                m.append(f"{r['proto']} dport {r['ports']}" if r["ports"] else f"meta l4proto {r['proto']}")
            elif r["proto"] == "icmp":
                m.append("meta l4proto icmp" if fam == "ip" else "meta l4proto ipv6-icmp")
            out.append("  " + " ".join(m) + " " + r["action"])
    out += [f"  {fw['default_in']}", "}"]
    return out


def ruleset(specs, agent_port):
    specs = sorted(specs, key=lambda s: s["id"])
    body, out_map, in_map = [], [], []
    for s in specs:
        tap = tap_name(s["id"])
        body += egress_chain(s)
        out_map.append(f'"{tap}" : goto o_{tap}')
        ing = ingress_chain(s)
        if ing:
            body += ing
            in_map.append(f'"{tap}" : goto i_{tap}')
    # goto + implicit return lands back in forward/input/output, skipping the trailing drop of `egress`
    body += ["chain egress {"] + ([f"  iifname vmap {{ {', '.join(out_map)} }}"] if out_map else [])
    body += ['  iifname "vc-*" jump unmanaged', "}"]
    managed = ", ".join(f'"{tap_name(s["id"])}"' for s in specs)
    body += ["chain unmanaged {"] + ([f"  iifname {{ {managed} }} return"] if managed else []) + ["  drop", "}"]
    body += ["chain ingress {"] + ([f"  oifname vmap {{ {', '.join(in_map)} }}"] if in_map else []) + ["}"]
    body += [
        "chain forward { type filter hook forward priority 0; policy accept;",
        '  iifname "vc-*" jump egress', '  oifname "vc-*" jump ingress', "}",
        "chain input { type filter hook input priority 0; policy accept;",
        '  iifname "vc-*" jump egress',
        f'  iifname "vc-*" ether type ip tcp dport {int(agent_port)} drop',
        f'  iifname "vc-*" ether type ip6 tcp dport {int(agent_port)} drop', "}",
        "chain output { type filter hook output priority 0; policy accept;",
        '  oifname "vc-*" jump ingress', "}",
    ]
    return "\n".join([f"table {TABLE} {{}}", f"delete table {TABLE}", f"table {TABLE} {{"]
                     + ["  " + line for line in body] + ["}"]) + "\n"


def apply(specs, agent_port, nft="nft"):
    run([nft, "-f", "-"], input_text=ruleset(specs, agent_port))
