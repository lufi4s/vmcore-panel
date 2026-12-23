"""Seed ISO generation: cloud-init NoCloud for Linux, ConfigDrive for Cloudbase-Init (Windows).

JSON is valid YAML, so no YAML library is needed and nothing can be injected through string values.
"""
import ipaddress
import json
import os
import shutil
import tempfile

from util import run


def hash_password(password):
    return run(["openssl", "passwd", "-6", "-stdin"], input_text=password + "\n").stdout.strip()


def linux_files(spec, password_hash, instance_id):
    net = spec["net"]
    addresses, routes = [], []
    for v, default in ((4, "0.0.0.0/0"), (6, "::/0")):
        a = net[f"ipv{v}"]
        if not a:
            continue
        addresses.append(f"{a['ip']}/{a['prefix']}")
        if a["gateway"]:
            route = {"to": default, "via": a["gateway"]}
            if ipaddress.ip_address(a["gateway"]) not in ipaddress.ip_network(f"{a['ip']}/{a['prefix']}", strict=False):
                route["on-link"] = True
            routes.append(route)
    nic = {"match": {"macaddress": net["mac"]}, "set-name": "eth0", "dhcp4": False, "dhcp6": False,
           "accept-ra": False, "addresses": addresses, "routes": routes}
    if net["dns"]:
        nic["nameservers"] = {"addresses": net["dns"]}
    nics = {"nic0": nic}
    private = net.get("private")
    if private:
        nics["nic1"] = {"match": {"macaddress": private["mac"]}, "set-name": "eth1", "dhcp4": False, "dhcp6": False,
                        "accept-ra": False, "addresses": [f"{private['ip']}/{private['prefix']}"]}
    root = {"name": "root", "lock_passwd": False}
    if spec.get("ssh_key"):
        root["ssh_authorized_keys"] = [spec["ssh_key"]]
    user = {
        "hostname": spec["hostname"], "manage_etc_hosts": True, "preserve_hostname": False,
        "disable_root": False, "ssh_pwauth": True, "ssh_deletekeys": bool(spec.get("fresh", True)),
        "users": [root],
        "write_files": [{"path": "/etc/ssh/sshd_config.d/00-vmcore.conf", "permissions": "0644",
                         "content": "PermitRootLogin yes\nPasswordAuthentication yes\n"}],
        "packages": ["qemu-guest-agent"],
        "runcmd": [["sh", "-c", "systemctl enable --now qemu-guest-agent || true"],
                   ["sh", "-c", "systemctl restart sshd || systemctl restart ssh"]],
    }
    if password_hash:
        user["chpasswd"] = {"expire": False, "users": [{"name": "root", "password": password_hash}]}
    return {
        "meta-data": json.dumps({"instance-id": instance_id, "local-hostname": spec["hostname"]}),
        "user-data": "#cloud-config\n" + json.dumps(user, indent=1),
        "network-config": json.dumps({"version": 2, "ethernets": nics}, indent=1),
    }


def windows_files(spec, password, instance_id):
    net = spec["net"]
    meta = {"uuid": instance_id, "hostname": spec["hostname"], "name": spec["hostname"]}
    if password:
        meta["admin_pass"] = password
    if spec.get("ssh_key"):
        meta["public_keys"] = {"key": spec["ssh_key"]}
    networks = []
    for v in (4, 6):
        a = net[f"ipv{v}"]
        if not a:
            continue
        iface = ipaddress.ip_interface(f"{a['ip']}/{a['prefix']}")
        n = {"id": f"net{v}", "type": f"ipv{v}", "link": "nic0", "ip_address": a["ip"],
             "netmask": str(iface.netmask), "routes": []}
        if a["gateway"]:
            zero = "0.0.0.0" if v == 4 else "::"
            n["routes"] = [{"network": zero, "netmask": zero, "gateway": a["gateway"]}]
        networks.append(n)
    links = [{"id": "nic0", "type": "phy", "ethernet_mac_address": net["mac"]}]
    private = net.get("private")
    if private:
        iface = ipaddress.ip_interface(f"{private['ip']}/{private['prefix']}")
        links.append({"id": "nic1", "type": "phy", "ethernet_mac_address": private["mac"]})
        networks.append({"id": "private", "type": "ipv4", "link": "nic1", "ip_address": private["ip"],
                         "netmask": str(iface.netmask), "routes": []})
    data = {"links": links, "networks": networks,
            "services": [{"type": "dns", "address": d} for d in net["dns"]]}
    return {"openstack/latest/meta_data.json": json.dumps(meta),
            "openstack/latest/network_data.json": json.dumps(data)}


def make_iso(files, label, out_path):
    tmp = tempfile.mkdtemp()
    try:
        for name, content in files.items():
            path = os.path.join(tmp, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as h:
                h.write(content)
        tool = [shutil.which("genisoimage")] if shutil.which("genisoimage") else ["xorriso", "-as", "mkisofs"]
        run(tool + ["-quiet", "-output", out_path + ".tmp", "-volid", label, "-joliet", "-rock", tmp])
        os.chmod(out_path + ".tmp", 0o600)
        os.replace(out_path + ".tmp", out_path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def make_seed(spec, password, instance_id, out_path):
    if spec["os_type"] == "windows":
        make_iso(windows_files(spec, password, instance_id), "config-2", out_path)
    else:
        make_iso(linux_files(spec, password and hash_password(password), instance_id), "cidata", out_path)
