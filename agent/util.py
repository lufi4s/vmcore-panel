"""Node-agent configuration, subprocess helper and strict input validators.

Every value that reaches virsh, qemu-img, nft or domain XML goes through a validator here first.
Commands are always argument lists (never a shell).
"""
import ipaddress
import json
import os
import re
import subprocess

DEFAULTS = {
    "listen": "127.0.0.1", "port": 8765, "key": "", "tls_cert": "/etc/vmcore/agent.crt",
    "tls_key": "/etc/vmcore/agent.key", "state_dir": "/var/lib/vmcore/state",
    "vm_dir": "/var/lib/libvirt/images/vmcore", "backup_dir": "/var/lib/libvirt/images/vmcore-backups",
    "image_dir": "/root/vmcore/images", "windows_dir": "/root/vmcore/windows",
    "virsh_uri": "qemu:///system", "virt_type": "kvm", "bridges": [], "vlan_parent": "",
    "nat_bridge": "vcnat0", "nat_network": "vmcore-nat",
    "disk_reserve_gb": 10, "private_bridge": "vcpriv0", "private_network": "vmcore-private",
}


class AgentError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def load_config(path=None):
    path = path or os.environ.get("VMCORE_AGENT_CONF", "/etc/vmcore/agent.json")
    cfg = dict(DEFAULTS)
    with open(path) as h:
        cfg.update(json.load(h))
    return cfg


def run(cmd, input_text=None, timeout=120, check=True):
    """Run a command (argument list). Raises AgentError with the tail of stderr on failure."""
    try:
        p = subprocess.run(cmd, input=input_text, capture_output=True, text=True, timeout=timeout,
                           env=dict(os.environ, LC_ALL="C"))
    except FileNotFoundError:
        raise AgentError(f"required command not installed: {cmd[0]}", 500) from None
    except subprocess.TimeoutExpired:
        raise AgentError(f"{os.path.basename(cmd[0])} timed out", 500) from None
    if check and p.returncode != 0:
        raise AgentError(f"{os.path.basename(cmd[0])} failed: {(p.stderr or p.stdout).strip()[-300:]}", 500)
    return p


def write_atomic(path, data, mode=0o600):
    tmp = f"{path}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "wb" if isinstance(data, bytes) else "w") as h:
        h.write(data)
        h.flush()
        os.fsync(h.fileno())
    os.replace(tmp, path)


# ---------------------------------------------------------------- validators
ID_RE = re.compile(r"[0-9a-f]{32}")
MAC_RE = re.compile(r"52:54:0[01](:[0-9a-f]{2}){3}")
HOST_RE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
NAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,47}")
IFACE_RE = re.compile(r"[A-Za-z0-9_.-]{1,15}")
KEY_RE = re.compile(r"(ssh-(rsa|ed25519)|ecdsa-sha2-nistp\d+|sk-ssh-ed25519@openssh\.com|"
                    r"sk-ecdsa-sha2-nistp256@openssh\.com) [A-Za-z0-9+/=]+( [^\r\n]*)?")
# printable ASCII without space, quotes, backslash, backtick: safe for virsh's tokenizer and YAML/JSON
PASSWORD_RE = re.compile(r"[!#-&(-\[\]-_a-~]{10,72}")


def need(value, regex, what):
    if not isinstance(value, str) or not regex.fullmatch(value):
        raise AgentError(f"invalid {what}")
    return value


def integer(value, what, lo, hi):
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise AgentError(f"invalid {what}")
    return value


def _ip(value, version, what):
    try:
        a = ipaddress.ip_address(value)
    except ValueError:
        raise AgentError(f"invalid {what}") from None
    if a.version != version or a.is_multicast or a.is_unspecified or a.is_loopback:
        raise AgentError(f"invalid {what}")
    return str(a)


def clean_net(net):
    if not isinstance(net, dict):
        raise AgentError("invalid network")
    out = {"mac": need(net.get("mac"), MAC_RE, "MAC"), "bridge": need(net.get("bridge"), IFACE_RE, "bridge"),
           "vlan": net.get("vlan") or None, "isolated": bool(net.get("isolated")),
           "mbps": integer(net.get("mbps") or 0, "mbps", 0, 100000), "dns": []}
    if out["vlan"] is not None:
        integer(out["vlan"], "vlan", 1, 4094)
    for d in net.get("dns") or []:
        try:
            out["dns"].append(str(ipaddress.ip_address(d)))
        except ValueError:
            raise AgentError("invalid DNS server") from None
    for v in (4, 6):
        a = net.get(f"ipv{v}")
        out[f"ipv{v}"] = None
        if a:
            gw = a.get("gateway")
            out[f"ipv{v}"] = {"ip": _ip(a.get("ip"), v, f"IPv{v} address"),
                              "prefix": integer(a.get("prefix"), "prefix", 1, 32 if v == 4 else 128),
                              "gateway": _ip(gw, v, f"IPv{v} gateway") if gw else None}
    a = net.get("private")
    out["private"] = None
    if a:
        out["private"] = {"mac": need(a.get("mac"), MAC_RE, "private MAC"), "ip": _ip(a.get("ip"), 4, "private IP"),
                          "prefix": integer(a.get("prefix"), "prefix", 8, 30),
                          "group": integer(a.get("group") or 0, "group", 0, 2 ** 31)}
    if not (out["ipv4"] or out["ipv6"]):
        raise AgentError("a VM needs at least one static address (anti-spoofing is bound to it)")
    return out


def clean_firewall(fw):
    fw = fw or {}
    default = fw.get("default_in", "accept")
    if default not in ("accept", "drop"):
        raise AgentError("invalid firewall default")
    rules = []
    if len(fw.get("rules") or []) > 100:
        raise AgentError("too many firewall rules (max 100)")
    for r in fw.get("rules") or []:
        action, proto = r.get("action"), r.get("proto")
        if action not in ("accept", "drop") or proto not in ("tcp", "udp", "icmp", "any"):
            raise AgentError("invalid firewall rule")
        ports = str(r.get("ports") or "")
        if ports:
            m = re.fullmatch(r"([0-9]{1,5})(?:-([0-9]{1,5}))?", ports)   # \d would also take non-ASCII digits
            if proto not in ("tcp", "udp") or not m or not 1 <= int(m.group(1)) <= int(m.group(2) or m.group(1)) <= 65535:
                raise AgentError("invalid firewall port")
        source = str(r.get("source") or "")
        if source:
            # This text goes into the nftables script. An IPv6 zone id ("::%anything") is accepted by ipaddress
            # and may hold newlines and braces, so allow only address characters before parsing.
            if not re.fullmatch(r"[0-9A-Fa-f.:]{2,45}(/[0-9]{1,3})?", source):
                raise AgentError("invalid firewall source")
            try:
                source = str(ipaddress.ip_network(source, strict=False))
            except ValueError:
                raise AgentError("invalid firewall source") from None
        rules.append({"action": action, "proto": proto, "ports": ports, "source": source})
    return {"default_in": default, "rules": rules}
