"""KVM backend: libvirt (via virsh on the local socket), qcow2 disks, seed ISOs, snapshots and backups.

Every operation is idempotent and keyed by the panel-generated VM id, so the panel can safely retry after a lost
connection or a crash. The saved spec in state_dir is the source of truth for recovery; passwords are never stored.
"""
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
import xml.etree.ElementTree as ET

import cloudinit
import firewall
import images
from util import (ID_RE, HOST_RE, KEY_RE, NAME_RE, PASSWORD_RE, AgentError, clean_firewall, clean_net, integer,
                  need, run, write_atomic)

GiB = 2 ** 30
BACKUP_TIMEOUT = 6 * 3600


def host_addresses():
    """The node's own addresses, so the panel never gives one of them to a VM."""
    p = run(["ip", "-j", "addr", "show"], check=False)
    try:
        return [a["local"] for link in json.loads(p.stdout) for a in link.get("addr_info", []) if a.get("local")]
    except (ValueError, KeyError, TypeError):
        return []


class Hypervisor:
    def __init__(self, cfg):
        self.cfg = cfg
        self.specs_dir = os.path.join(cfg["state_dir"], "vms")
        for d, mode in ((self.specs_dir, 0o700), (cfg["vm_dir"], 0o711), (cfg["backup_dir"], 0o711)):
            os.makedirs(d, mode=mode, exist_ok=True)
        self._locks, self._guard, self._fw = {}, threading.Lock(), threading.Lock()
        self._cpu = {}

    # ------------------------------------------------------------------ small helpers
    def lock(self, vm_id):
        with self._guard:
            return self._locks.setdefault(vm_id, threading.RLock())

    def virsh(self, *args, check=True, timeout=120):
        return run(["virsh", "-c", self.cfg["virsh_uri"], *args], check=check, timeout=timeout)

    def path(self, vm_id, suffix):
        return os.path.join(self.cfg["vm_dir"], vm_id + suffix)

    def _spec_path(self, vm_id):
        return os.path.join(self.specs_dir, vm_id + ".json")

    def load(self, vm_id, required=True):
        need(vm_id, ID_RE, "VM id")
        try:
            with open(self._spec_path(vm_id)) as h:
                return json.load(h)
        except FileNotFoundError:
            if required:
                raise AgentError("VM not found", 404) from None
            return None

    def save(self, spec):
        write_atomic(self._spec_path(spec["id"]), json.dumps(spec))

    def all_specs(self):
        out = []
        for f in sorted(os.listdir(self.specs_dir)):
            if f.endswith(".json") and ID_RE.fullmatch(f[:-5]):
                out.append(self.load(f[:-5]))
        return out

    def firewall_specs(self):
        """All specs with their customer rules re-validated: one bad stored rule must not stop the whole node's
        ruleset from loading. A VM whose rules are invalid keeps anti-spoofing and accepts nothing inbound."""
        specs = self.all_specs()
        for s in specs:
            try:
                s["firewall"] = clean_firewall(s["firewall"])
            except (AgentError, AttributeError, TypeError) as e:
                print(f"firewall: {s['id']}: invalid stored rules, inbound blocked: {e}", flush=True)
                s["firewall"] = {"default_in": "drop", "rules": []}
        return specs

    def state(self, vm_id):
        """(state, reason) from libvirt, or (None, None) if the domain is not defined."""
        p = self.virsh("domstate", "vc-" + vm_id, "--reason", check=False)
        if p.returncode != 0:
            if "failed to get domain" in p.stderr.lower() or "domain not found" in p.stderr.lower():
                return None, None
            raise AgentError("libvirt unavailable: " + p.stderr.strip()[-200:], 503)
        m = re.match(r"(.*?)\s*(?:\((.*)\))?$", p.stdout.strip())
        return m.group(1), m.group(2) or ""

    def is_active(self, vm_id):
        return self.state(vm_id)[0] not in (None, "shut off", "crashed")

    def apply_firewall(self):
        with self._fw:
            firewall.apply(self.firewall_specs(), self.cfg["port"])

    # ------------------------------------------------------------------ host network
    def private_bridge(self):
        bridge = self.cfg["private_bridge"]
        if run(["ip", "link", "show", bridge], check=False).returncode:
            self.virsh("net-start", self.cfg["private_network"], check=False)
        return bridge

    def bridge_for(self, net):
        if net.get("private"):
            self.private_bridge()
        if not net["vlan"]:
            if net["bridge"] not in self.cfg["bridges"]:
                raise AgentError(f"bridge '{net['bridge']}' is not allowed on this node")
            # our NAT network is started by virtnetworkd, which may not be running yet after a host reboot
            if net["bridge"] == self.cfg["nat_bridge"] and run(["ip", "link", "show", net["bridge"]], check=False).returncode:
                self.virsh("net-start", self.cfg["nat_network"], check=False)
            return net["bridge"]
        parent, vlan = self.cfg["vlan_parent"], net["vlan"]
        if not parent:
            raise AgentError("this node has no VLAN parent interface configured")
        br, sub = f"vcbr{vlan}", f"vcv{vlan}"
        # only ADDS devices; existing interfaces and addresses are never modified
        if run(["ip", "link", "show", br], check=False).returncode != 0:
            run(["ip", "link", "add", br, "type", "bridge"])
        if run(["ip", "link", "show", sub], check=False).returncode != 0:
            run(["ip", "link", "add", "link", parent, "name", sub, "type", "vlan", "id", str(vlan)])
        run(["ip", "link", "set", sub, "master", br])
        run(["ip", "link", "set", sub, "up"])
        run(["ip", "link", "set", br, "up"])
        return br

    # ------------------------------------------------------------------ spec / XML
    def clean_spec(self, raw):
        if not isinstance(raw, dict):
            raise AgentError("invalid spec")
        key = need(raw.get("image"), NAME_RE, "image")
        ssh_key = (raw.get("ssh_key") or "").strip()
        if ssh_key:
            need(ssh_key, KEY_RE, "SSH key")
        return {
            "id": need(raw.get("id"), ID_RE, "VM id"), "hostname": need(raw.get("hostname"), HOST_RE, "hostname"),
            "cores": integer(raw.get("cores"), "cores", 1, 256), "ram": integer(raw.get("ram"), "ram", 256, 4 * 1024 * 1024),
            "disk": integer(raw.get("disk"), "disk", 1, 65536), "iops": integer(raw.get("iops") or 0, "iops", 0, 10 ** 7),
            "generation": integer(raw.get("generation"), "generation", 1, 10 ** 9), "image": key, "ssh_key": ssh_key,
            "net": clean_net(raw.get("net")), "firewall": clean_firewall(raw.get("firewall")),
        }

    def xml(self, spec, bridge):
        vm_id, net, win = spec["id"], spec["net"], spec["os_type"] == "windows"
        d = ET.Element("domain", type=self.cfg["virt_type"])

        def sub(parent, tag, text=None, **attrs):
            e = ET.SubElement(parent, tag, {k: str(v) for k, v in attrs.items()})
            if text is not None:
                e.text = str(text)
            return e

        sub(d, "name", "vc-" + vm_id)
        sub(d, "uuid", str(uuid.UUID(vm_id)))
        sub(d, "memory", spec["ram"], unit="MiB")
        sub(d, "vcpu", spec["cores"])
        os_el = sub(d, "os", **({"firmware": "efi"} if spec["uefi"] else {}))
        sub(os_el, "type", "hvm", arch="x86_64", machine="q35")
        features = sub(d, "features")
        sub(features, "acpi")
        sub(features, "apic")
        if win:
            hv = sub(features, "hyperv")
            sub(hv, "relaxed", state="on")
            sub(hv, "vapic", state="on")
            sub(hv, "spinlocks", state="on", retries=8191)
        if self.cfg["virt_type"] == "kvm":
            sub(d, "cpu", mode="host-passthrough", migratable="on")
        elif self.cfg["virt_type"] == "qemu":  # emulation, used only by the test sandbox
            sub(d, "cpu", mode="maximum")
        sub(d, "clock", offset="localtime" if win else "utc")
        sub(d, "on_poweroff", "destroy")
        sub(d, "on_reboot", "restart")
        sub(d, "on_crash", "restart")
        dev = sub(d, "devices")

        disk = sub(dev, "disk", type="file", device="disk")
        sub(disk, "driver", name="qemu", type="qcow2", cache="none", discard="unmap")
        sub(disk, "source", file=self.path(vm_id, ".qcow2"))
        sub(disk, "target", dev="vda", bus="virtio")
        sub(disk, "boot", order=1)
        if spec["iops"]:
            sub(sub(disk, "iotune"), "total_iops_sec", spec["iops"])
        # Linux reads the seed from a virtio disk (some cloud kernels have no SATA driver); Windows from a CD-ROM.
        seed = sub(dev, "disk", type="file", device="cdrom" if win else "disk", snapshot="no")
        sub(seed, "driver", name="qemu", type="raw")
        sub(seed, "source", file=self.path(vm_id, "-seed.iso"))
        sub(seed, "target", dev="sda" if win else "vdb", bus="sata" if win else "virtio")
        sub(seed, "readonly")

        nic = sub(dev, "interface", type="bridge")
        sub(nic, "source", bridge=bridge)
        sub(nic, "mac", address=net["mac"])
        sub(nic, "model", type="virtio")
        sub(nic, "target", dev=firewall.tap_name(vm_id))
        if net["mbps"]:
            bw = sub(nic, "bandwidth")
            sub(bw, "inbound", average=net["mbps"] * 125)
            sub(bw, "outbound", average=net["mbps"] * 125)
        if net["isolated"]:
            sub(nic, "port", isolated="yes")
        if net.get("private"):
            nic2 = sub(dev, "interface", type="bridge")
            sub(nic2, "source", bridge=self.cfg["private_bridge"])
            sub(nic2, "mac", address=net["private"]["mac"])
            sub(nic2, "model", type="virtio")
            sub(nic2, "target", dev=firewall.private_tap(vm_id))

        sub(sub(dev, "serial", type="pty"), "target", port=0)
        sub(sub(dev, "console", type="pty"), "target", type="serial", port=0)
        sub(sub(dev, "channel", type="unix"), "target", type="virtio", name="org.qemu.guest_agent.0")
        sub(dev, "input", type="tablet", bus="usb")
        sub(sub(dev, "graphics", type="vnc"), "listen", type="socket")  # unix socket only, never TCP
        sub(sub(dev, "video"), "model", type="vga")
        sub(sub(dev, "rng", model="virtio"), "backend", "/dev/urandom", model="random")
        sub(sub(dev, "memballoon", model="virtio"), "stats", period=10)
        return ET.tostring(d, encoding="unicode")

    def define(self, spec):
        bridge = self.bridge_for(spec["net"])
        with tempfile.NamedTemporaryFile("w", suffix=".xml") as h:
            h.write(self.xml(spec, bridge))
            h.flush()
            self.virsh("define", h.name)

    # ------------------------------------------------------------------ disks
    def disk_info(self, path):
        return json.loads(run(["qemu-img", "info", "--output=json", "-U", path]).stdout)

    def require_space(self, folder, need_bytes):
        """Snapshots and backups are not part of a plan: never let them fill the disk other VMs write to."""
        free = shutil.disk_usage(folder).free
        if free - need_bytes < self.cfg["disk_reserve_gb"] * GiB:
            raise AgentError("not enough free disk space on the node for this operation", 409)

    def copy_disk(self, src, dst, size_gb, compress=False):
        """Standalone qcow2 copy (no backing file), grown to size_gb, moved into place atomically."""
        tmp = dst + ".tmp"
        cmd = ["qemu-img", "convert", "-O", "qcow2"] + (["-c"] if compress else []) + [src, tmp]
        try:
            run(cmd, timeout=BACKUP_TIMEOUT)
            if size_gb:
                have = self.disk_info(tmp)["virtual-size"]
                if have > size_gb * GiB:
                    raise AgentError(f"image needs at least {-(-have // GiB)} GB, plan disk is {size_gb} GB")
                run(["qemu-img", "resize", tmp, f"{size_gb}G"])
            os.replace(tmp, dst)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def grow_disk(self, vm_id, size_gb):
        path = self.path(vm_id, ".qcow2")
        have = self.disk_info(path)["virtual-size"]
        if size_gb * GiB <= have:
            return
        if self.is_active(vm_id):
            self.virsh("blockresize", "vc-" + vm_id, path, f"{size_gb}G")
        else:
            run(["qemu-img", "resize", path, f"{size_gb}G"])

    # ------------------------------------------------------------------ lifecycle
    def ensure(self, raw_spec, password=None):
        spec = self.clean_spec(raw_spec)
        vm_id = spec["id"]
        if password:
            need(password, PASSWORD_RE, "password (10-72 printable characters, no spaces, quotes or backslashes)")
        with self.lock(vm_id):
            image = images.lookup(self.cfg, spec["image"])
            spec.update(os_type=image["type"], uefi=bool(image.get("uefi")))
            old = self.load(vm_id, required=False)
            spec["desired"] = old["desired"] if old else "off"
            spec["ci_rev"] = old.get("ci_rev", 0) if old else 0
            rebuild = bool(old) and old["generation"] != spec["generation"]
            if old and spec["generation"] < old["generation"]:
                raise AgentError("stale request: a newer generation of this VM already exists", 409)
            if rebuild:
                self._remove_domain(vm_id)
                for suffix in (".qcow2", "-seed.iso"):
                    _unlink(self.path(vm_id, suffix))
                spec["desired"], spec["ci_rev"] = "off", 0
            self.bridge_for(spec["net"])
            disk, seed = self.path(vm_id, ".qcow2"), self.path(vm_id, "-seed.iso")
            if not os.path.exists(seed) or not os.path.exists(disk):
                if not password and not spec["ssh_key"]:
                    raise AgentError("a password or SSH key is required to build a VM", 409)
                if not os.path.exists(disk):
                    self.copy_disk(image["path"], disk, spec["disk"])
                cloudinit.make_seed(spec, password, self.instance_id(spec), seed)
            else:
                self.grow_disk(vm_id, spec["disk"])
            self.save(spec)
            self.apply_firewall()  # rules exist before the tap can ever come up
            self.define(spec)
            if old and not rebuild and self.is_active(vm_id):
                rate = str(spec["net"]["mbps"] * 125)
                self.virsh("domiftune", "vc-" + vm_id, firewall.tap_name(vm_id), "--live",
                           "--inbound", rate, "--outbound", rate)
            return {"ok": True}

    def instance_id(self, spec):
        return f"{spec['id']}-{spec['generation']}-{spec.get('ci_rev', 0)}"

    def seal(self, vm_id):
        """Windows ConfigDrive carries the admin password in clear text: rewrite it without after first boot."""
        with self.lock(vm_id):
            spec = self.load(vm_id)
            if spec["os_type"] == "windows":
                cloudinit.make_seed(spec, None, self.instance_id(spec), self.path(vm_id, "-seed.iso"))
            return {"ok": True}

    def set_firewall(self, vm_id, fw):
        with self.lock(vm_id):
            spec = self.load(vm_id)
            old = spec["firewall"]
            spec["firewall"] = clean_firewall(fw)
            self.save(spec)
            try:
                self.apply_firewall()
            except AgentError:
                spec["firewall"] = old      # never leave rules on disk that nftables refuses
                self.save(spec)
                raise
            return {"ok": True}

    def power(self, vm_id, action):
        if action not in ("start", "shutdown", "reboot", "stop"):
            raise AgentError("invalid action")
        with self.lock(vm_id):
            spec = self.load(vm_id)
            active = self.is_active(vm_id)
            spec["desired"] = "off" if action in ("shutdown", "stop") else "running"
            self.save(spec)
            if action == "start" and not active:
                self.bridge_for(spec["net"])
                self.apply_firewall()
                self.virsh("start", "vc-" + vm_id)
            elif action == "stop" and active:
                self.virsh("destroy", "vc-" + vm_id)
            elif action in ("shutdown", "reboot") and active:
                self.virsh(action, "vc-" + vm_id)
            elif action == "reboot":
                self.power(vm_id, "start")
            return {"ok": True}

    def set_password(self, vm_id, password):
        need(password, PASSWORD_RE, "password")
        with self.lock(vm_id):
            spec = self.load(vm_id)
            user = "Administrator" if spec["os_type"] == "windows" else "root"
            if self.is_active(vm_id):
                # sent on stdin so the password never appears in the process list
                p = run(["virsh", "-c", self.cfg["virsh_uri"]],
                        input_text=f"set-user-password vc-{vm_id} {user} {password}\n", check=False)
                if p.returncode == 0 and "error:" not in p.stderr:
                    return {"method": "guest-agent", "reboot": False}
            # fallback: new cloud-init instance id, applied on the next boot (keeps SSH host keys)
            spec["ci_rev"] = spec.get("ci_rev", 0) + 1
            cloudinit.make_seed(dict(spec, fresh=False), password, self.instance_id(spec), self.path(vm_id, "-seed.iso"))
            self.save(spec)
            was_running = spec["desired"] == "running"
            if self.is_active(vm_id):
                self.virsh("destroy", "vc-" + vm_id)
            if was_running:
                self.power(vm_id, "start")
            return {"method": "cloud-init", "reboot": was_running}

    def _remove_domain(self, vm_id):
        state, _ = self.state(vm_id)
        if state is None:
            return
        if state != "shut off":
            self.virsh("destroy", "vc-" + vm_id, check=False)
        self.virsh("undefine", "vc-" + vm_id, "--nvram", "--snapshots-metadata", "--checkpoints-metadata")

    def delete(self, vm_id):
        need(vm_id, ID_RE, "VM id")
        with self.lock(vm_id):
            self._remove_domain(vm_id)
            for suffix in (".qcow2", "-seed.iso"):
                _unlink(self.path(vm_id, suffix))
            shutil.rmtree(os.path.join(self.cfg["backup_dir"], vm_id), ignore_errors=True)
            _unlink(self._spec_path(vm_id))
            self.apply_firewall()
            return {"ok": True}

    # ------------------------------------------------------------------ monitoring
    def info(self, vm_id):
        spec = self.load(vm_id)
        state, reason = self.state(vm_id)
        out = {"state": state or "undefined", "reason": reason, "cpus": spec["cores"], "maxmem": spec["ram"] * 2 ** 20,
               "disk_total": spec["disk"] * GiB, "generation": spec["generation"]}
        if state is None:
            return out
        p = self.virsh("domstats", "vc-" + vm_id, "--cpu-total", "--balloon", "--interface", "--block", check=False)
        kv = dict(line.strip().split("=", 1) for line in p.stdout.splitlines() if "=" in line)

        def num(k):
            try:
                return int(kv[k])
            except (KeyError, ValueError):
                return None

        now, cpu_ns = time.monotonic(), num("cpu.time")
        if cpu_ns is not None:
            prev = self._cpu.get(vm_id)
            if prev and now - prev[0] > 0.5 and cpu_ns >= prev[1]:
                out["cpu"] = min(1.0, (cpu_ns - prev[1]) / 1e9 / (now - prev[0]) / spec["cores"])
            self._cpu[vm_id] = (now, cpu_ns)
        total, unused = num("balloon.available"), num("balloon.unused")
        if total is not None and unused is not None:
            out["mem"] = (total - unused) * 1024
        out["netin"], out["netout"] = num("net.0.rx.bytes"), num("net.0.tx.bytes")
        # raw counters: the panel turns them into rates from its own samples, so a live view cannot disturb history
        out["cpu_ns"], out["diskrd"], out["diskwr"] = cpu_ns, num("block.0.rd.bytes"), num("block.0.wr.bytes")
        out["disk_used"] = num("block.0.allocation")
        return out

    def stats(self):
        out = {}
        for s in self.all_specs():
            try:
                out[s["id"]] = self.info(s["id"])
            except AgentError as e:
                out[s["id"]] = {"state": "unknown", "error": str(e)}
        return out

    def health(self):
        with open("/proc/meminfo") as h:
            mem = int(re.search(r"MemTotal:\s+(\d+)", h.read()).group(1)) * 1024
        disk = shutil.disk_usage(self.cfg["vm_dir"])
        version = self.virsh("version", check=False)
        return {"cpus": os.cpu_count(), "mem_total": mem, "disk_total": disk.total, "disk_free": disk.free,
                "kvm": os.path.exists("/dev/kvm"), "libvirt": version.returncode == 0,
                "virt_type": self.cfg["virt_type"], "bridges": self.cfg["bridges"],
                "vlan": bool(self.cfg["vlan_parent"]), "vms": len(self.all_specs()), "addresses": host_addresses()}

    def vnc_socket(self, vm_id):
        self.load(vm_id)
        root = ET.fromstring(self.virsh("dumpxml", "vc-" + vm_id).stdout)
        g = root.find("./devices/graphics[@type='vnc']")
        if g is not None:
            listen = g.find("listen[@type='socket']")
            path = g.get("socket") or (listen.get("socket") if listen is not None else None)
            if path:
                return path
        raise AgentError("console not available (VM is not running)", 409)

    # ------------------------------------------------------------------ snapshots
    def snapshots(self, vm_id):
        self.load(vm_id)
        return self.virsh("snapshot-list", "vc-" + vm_id, "--name").stdout.split()

    def snapshot(self, vm_id, name, op):
        need(name, NAME_RE, "snapshot name")
        with self.lock(vm_id):
            spec = self.load(vm_id)
            exists = name in self.snapshots(vm_id)
            dom = "vc-" + vm_id
            if op == "create":
                if not exists:
                    self.require_space(self.cfg["vm_dir"], 0)
                    self.virsh("snapshot-create-as", dom, name, "--atomic", timeout=BACKUP_TIMEOUT)
            elif op == "revert":
                if not exists:
                    raise AgentError("snapshot not found", 404)
                self.apply_firewall()
                self.virsh("snapshot-revert", dom, name, "--running" if spec["desired"] == "running" else "--force",
                           timeout=BACKUP_TIMEOUT)
                self.define(spec)  # current limits win over those stored in the snapshot
            elif op == "delete":
                if exists:
                    self.virsh("snapshot-delete", dom, name, timeout=BACKUP_TIMEOUT)
            return {"ok": True}

    # ------------------------------------------------------------------ backups
    def backup_path(self, vm_id, name):
        need(name, NAME_RE, "backup name")
        return os.path.join(self.cfg["backup_dir"], need(vm_id, ID_RE, "VM id"), name + ".qcow2")

    def backups(self, vm_id):
        self.load(vm_id)
        folder, out = os.path.join(self.cfg["backup_dir"], vm_id), []
        for f in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            if f.endswith(".qcow2"):
                st = os.stat(os.path.join(folder, f))
                out.append({"name": f[:-6], "size": st.st_size, "created": int(st.st_mtime)})
        return out

    def backup_create(self, vm_id, name):
        with self.lock(vm_id):
            spec = self.load(vm_id)
            dst = self.backup_path(vm_id, name)
            if os.path.exists(dst):
                return {"ok": True}
            os.makedirs(os.path.dirname(dst), mode=0o711, exist_ok=True)
            self.require_space(os.path.dirname(dst), self.disk_info(self.path(vm_id, ".qcow2")).get("actual-size", 0))
            if not self.is_active(vm_id):
                self.copy_disk(self.path(vm_id, ".qcow2"), dst, 0, compress=True)
                return {"ok": True}
            # running VM: libvirt push backup gives a point-in-time (crash-consistent) copy without downtime
            partial = dst + ".partial"
            self._wait_job(vm_id)
            _unlink(partial)
            root = ET.Element("domainbackup", mode="push")
            disks = ET.SubElement(root, "disks")
            d = ET.SubElement(disks, "disk", name="vda", backup="yes", type="file")
            ET.SubElement(d, "driver", type="qcow2")
            ET.SubElement(d, "target", file=partial)
            ET.SubElement(disks, "disk", name="sda" if spec["os_type"] == "windows" else "vdb", backup="no")
            with tempfile.NamedTemporaryFile("w", suffix=".xml") as h:
                h.write(ET.tostring(root, encoding="unicode"))
                h.flush()
                self.virsh("backup-begin", "vc-" + vm_id, h.name)
            self._wait_job(vm_id)
            done = self.virsh("domjobinfo", "vc-" + vm_id, "--completed", check=False).stdout
            if not re.search(r"Job type:\s+Completed", done) or not os.path.exists(partial):
                _unlink(partial)
                raise AgentError("backup job did not complete", 500)
            os.replace(partial, dst)
            return {"ok": True}

    def _wait_job(self, vm_id):
        end = time.time() + BACKUP_TIMEOUT
        while time.time() < end:
            out = self.virsh("domjobinfo", "vc-" + vm_id, check=False).stdout
            if not re.search(r"Job type:\s+(Bounded|Unbounded)", out):
                return
            time.sleep(2)
        raise AgentError("libvirt job timed out", 500)

    def backup_restore(self, vm_id, name):
        with self.lock(vm_id):
            spec = self.load(vm_id)
            src = self.backup_path(vm_id, name)
            if not os.path.exists(src):
                raise AgentError("backup not found", 404)
            if self.is_active(vm_id):
                self.virsh("destroy", "vc-" + vm_id)
            # internal snapshots live in the old disk file: drop their metadata with it
            for snap in self.snapshots(vm_id):
                self.virsh("snapshot-delete", "vc-" + vm_id, snap, "--metadata")
            have = self.disk_info(src)["virtual-size"]
            self.copy_disk(src, self.path(vm_id, ".qcow2"), max(spec["disk"], -(-have // GiB)))
            if spec["desired"] == "running":
                self.power(vm_id, "start")
            return {"ok": True}

    def backup_delete(self, vm_id, name):
        with self.lock(vm_id):
            self.load(vm_id)
            _unlink(self.backup_path(vm_id, name))
            return {"ok": True}

    # ------------------------------------------------------------------ recovery
    def recover(self):
        """Re-apply isolation rules, then start VMs that should be running (after host reboot or qemu crash)."""
        specs = self.all_specs()
        for s in specs:
            try:
                self.bridge_for(s["net"])
            except AgentError as e:
                print(f"recover: {s['id']}: {e}", flush=True)
        self.apply_firewall()
        marker = os.path.join(self.cfg["state_dir"], "boot_id")
        boot = _read("/proc/sys/kernel/random/boot_id")
        rebooted = _read(marker) != boot
        for s in specs:
            if s["desired"] != "running":
                continue
            try:
                state, reason = self.state(s["id"])
                crashed = state == "crashed" or (state == "shut off" and reason in ("crashed", "failed"))
                if state is None or crashed or (state == "shut off" and rebooted):
                    with self.lock(s["id"]):
                        if state is None:
                            self.define(s)
                        self.power(s["id"], "start")
            except AgentError as e:
                print(f"recover: {s['id']}: {e}", flush=True)
                rebooted = False  # keep the old marker so this VM is retried
                boot = _read(marker)
        write_atomic(marker, boot)


def _unlink(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _read(path):
    try:
        with open(path) as h:
            return h.read().strip()
    except OSError:
        return ""
