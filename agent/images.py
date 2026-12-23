"""OS image library: discover supported releases, download, verify (GPG + checksum, fail closed), catalog.

Signing keys are shipped in agent/keys and pinned by fingerprint. A release without a pinned key is refused,
except Debian, which does not sign cloud-image checksum files (recorded as "checksum" verification).
"""
import datetime
import fcntl
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import urllib.request

from util import NAME_RE, AgentError, need, run, write_atomic

KEYS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "keys")
UA = {"User-Agent": "vmcore-image-sync"}

# used only when the release-calendar service cannot be reached
FALLBACK = {
    "ubuntu": {"26.04": "2031-05-29", "24.04": "2029-05-31", "22.04": "2027-04-30"},
    "debian": {"13": "2030-06-30", "12": "2028-06-30", "11": "2026-08-31"},
    "almalinux": {"10": "2035-05-31", "9": "2032-05-31", "8": "2029-05-31"},
    "rocky": {"10": "2035-05-31", "9": "2032-05-31", "8": "2029-05-31"},
}
SLUG = {"ubuntu": "ubuntu", "debian": "debian", "almalinux": "almalinux", "rocky": "rocky-linux"}
DEBIAN_CODENAMES = {"11": "bullseye", "12": "bookworm", "13": "trixie", "14": "forky", "15": "duke"}
NAMES = {"ubuntu": "Ubuntu", "debian": "Debian", "almalinux": "AlmaLinux", "rocky": "Rocky Linux"}

FINGERPRINTS = {
    "ubuntu": "D2EB44626FDDC30B513D5BB71A5D6C4C7DB87C81",
    "alma8": "BC5EDDCADF502C077F1582882AE81E8ACED7258B",
    "alma9": "BF18AC2876178908D6E71267D36CB86CB86B3716",
    "alma10": "EE6DB7B98F5BF5EDD9DA0DE5DEE5C11CC2A1E572",
    "rocky8": "7051C470A929F454CEBE37B715AF5DAC6D745A60",
    "rocky9": "21CB256AE16FC54C6E652949702D426D350D275D",
    "rocky10": "FC226859C0860BF0DDB95B085B106C736FEDFC85",
}


def http(url, headers=None, timeout=60):
    return urllib.request.urlopen(urllib.request.Request(url, headers=dict(UA, **(headers or {}))), timeout=timeout)


def fetch(url):
    with http(url) as r:
        return r.read(2 * 1024 * 1024)


def supported_releases(distro, today=None, cycles=None):
    """The newest three releases that still receive security updates (fewer if upstream supports fewer)."""
    today = today or datetime.date.today().isoformat()
    if cycles is None:
        try:
            cycles = json.loads(fetch(f"https://endoflife.date/api/{SLUG[distro]}.json"))
        except (OSError, ValueError):
            cycles = [{"cycle": k, "eol": v, "lts": True} for k, v in FALLBACK[distro].items()]
    out = []
    for c in cycles:
        v, eol = str(c.get("cycle", "")), c.get("eol")
        if not re.fullmatch(r"\d{1,2}(\.\d{2})?", v) or (distro == "ubuntu" and not c.get("lts")):
            continue
        if eol is True or (isinstance(eol, str) and eol <= today):
            continue
        if c.get("releaseDate", "0") > today:
            continue
        out.append(v)
    return sorted(out, key=lambda v: [int(x) for x in v.split(".")], reverse=True)[:3]


def source(distro, v):
    """Where an image and its checksum/signature live."""
    if distro == "ubuntu":
        base = f"https://cloud-images.ubuntu.com/releases/{v}/release/"
        return {"base": base, "file": f"ubuntu-{v}-server-cloudimg-amd64.img", "sums": "SHA256SUMS",
                "algo": "sha256", "sig": "SHA256SUMS.gpg", "key": "ubuntu"}
    if distro == "debian":
        code = DEBIAN_CODENAMES.get(v)
        if not code:
            raise AgentError(f"no codename known for Debian {v}")
        return {"base": f"https://cloud.debian.org/images/cloud/{code}/latest/",
                "file": f"debian-{v}-genericcloud-amd64.qcow2", "sums": "SHA512SUMS", "algo": "sha512",
                "sig": None, "key": None}
    if distro == "almalinux":
        return {"base": f"https://repo.almalinux.org/almalinux/{v}/cloud/x86_64/images/",
                "file": f"AlmaLinux-{v}-GenericCloud-latest.x86_64.qcow2", "sums": "CHECKSUM", "algo": "sha256",
                "sig": "CHECKSUM.asc", "key": f"alma{v}"}
    if distro == "rocky":
        return {"base": f"https://dl.rockylinux.org/pub/rocky/{v}/images/x86_64/",
                "file": f"Rocky-{v}-GenericCloud-Base.latest.x86_64.qcow2", "sums": "CHECKSUM", "algo": "sha256",
                "sig": "CHECKSUM.sig" if v == "8" else "CHECKSUM.asc", "key": f"rocky{v}"}
    raise AgentError("unknown distribution")


def parse_checksum(text, filename, algo):
    n, hexlen = re.escape(filename), {"sha256": 64, "sha512": 128}[algo]
    for pattern in (rf"^([0-9a-fA-F]{{{hexlen}}})[ \t]+\*?{n}\s*$",
                    rf"^{algo.upper()} \({n}\) = ([0-9a-fA-F]{{{hexlen}}})\s*$"):
        m = re.search(pattern, text, re.M)
        if m:
            return m.group(1).lower()
    raise AgentError(f"no {algo} checksum for {filename} in the checksum file")


def verify_signature(data, signature, key_name):
    key = next((os.path.join(KEYS, f) for f in (f"{key_name}.asc", f"{key_name}-cloudimage.gpg")
                if os.path.exists(os.path.join(KEYS, f))), None)
    fpr = FINGERPRINTS.get(key_name)
    if not key or not fpr:
        raise AgentError(f"no pinned signing key for '{key_name}'; refusing the image")
    home = tempfile.mkdtemp()
    try:
        for name, content in (("data", data), ("sig", signature)):
            with open(os.path.join(home, name), "wb") as h:
                h.write(content)
        gpg = ["gpg", "--homedir", home, "--batch", "--no-autostart"]
        run(gpg + ["--import", key])
        p = run(gpg + ["--status-fd", "1", "--verify", os.path.join(home, "sig"), os.path.join(home, "data")],
                check=False)
        lines = [ln.split() for ln in p.stdout.splitlines() if ln.startswith("[GNUPG:] VALIDSIG ")]
        if p.returncode != 0 or not any(fpr in (ln[2], ln[-1]) for ln in lines):
            raise AgentError(f"BAD SIGNATURE on checksum file ({key_name})")
    finally:
        shutil.rmtree(home, ignore_errors=True)


def digest(path, algo):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def download(url, dest, report=lambda *a: None):
    part = dest + ".part"
    have = os.path.getsize(part) if os.path.exists(part) else 0
    try:
        r = http(url, {"Range": f"bytes={have}-"} if have else None, timeout=120)
    except urllib.error.HTTPError as e:
        if e.code != 416:
            raise
        os.unlink(part)
        return download(url, dest, report)
    done = have if have and r.status == 206 else 0
    length = r.headers.get("Content-Length")
    size = done + int(length) if length else 0
    with r, open(part, "ab" if done else "wb") as out:
        for block in iter(lambda: r.read(1024 * 1024), b""):
            out.write(block)
            done += len(block)
            report("download", done, size)
    os.replace(part, dest)


def check_image(path):
    """Refuse anything that could make qemu read other host files (backing file / external data file)."""
    info = json.loads(run(["qemu-img", "info", "--output=json", path]).stdout)
    if info.get("format") != "qcow2" or info.get("backing-filename") or \
            (info.get("format-specific", {}).get("data", {}) or {}).get("data-file"):
        raise AgentError("image must be a standalone qcow2 file")


# ---------------------------------------------------------------- progress
class Progress:
    """Kept in a file so the agent can show a sync run by another process (the daily timer, the CLI)."""

    def __init__(self, cfg, keys):
        self.path = os.path.join(cfg["image_dir"], "progress.json")
        self.state = {"keys": list(keys), "total": len(keys), "done": 0, "results": {}, "current": None}
        self.saved = 0.0
        self.save()

    def save(self):
        write_atomic(self.path, json.dumps(self.state))
        self.saved = time.monotonic()

    def start(self, key):
        self.state["current"] = {"key": key, "stage": "check", "bytes": 0, "size": 0}
        self.save()

    def report(self, stage, done=0, size=0):
        cur = self.state["current"]
        changed = cur["stage"] != stage
        cur.update(stage=stage, bytes=done, size=size)
        if changed or time.monotonic() - self.saved >= 1:
            self.save()

    def finish(self, key, result):
        self.state["results"][key] = result
        self.state.update(done=self.state["done"] + 1, current=None)
        self.save()


def sync_status(cfg):
    """{"running": bool, "total", "done", "current", "results"} of the sync in progress or the last one."""
    try:
        with open(os.path.join(cfg["image_dir"], "progress.json")) as h:
            state = json.load(h)
    except (OSError, ValueError):
        state = {"keys": [], "total": 0, "done": 0, "current": None, "results": {}}
    state["running"] = False
    try:
        with open(os.path.join(cfg["image_dir"], ".sync.lock")) as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)   # released again when the file closes
    except BlockingIOError:
        state["running"] = True
    except OSError:
        pass
    return state


# ---------------------------------------------------------------- catalog
def catalog(cfg):
    try:
        with open(os.path.join(cfg["image_dir"], "catalog.json")) as h:
            return json.load(h)
    except FileNotFoundError:
        return {}


def _put(cfg, key, entry):
    with open(os.path.join(cfg["image_dir"], ".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        c = catalog(cfg)
        c[key] = entry
        write_atomic(os.path.join(cfg["image_dir"], "catalog.json"), json.dumps(c, indent=1))


def lookup(cfg, key):
    entry = catalog(cfg).get(need(key, NAME_RE, "image"))
    if not entry or not os.path.exists(entry["path"]):
        raise AgentError(f"image '{key}' is not available on this node", 409)
    return entry


def sync_one(cfg, distro, v, report=lambda *a: None):
    s = source(distro, v)
    sums = fetch(s["base"] + s["sums"])
    if s["sig"]:
        verify_signature(sums, fetch(s["base"] + s["sig"]), s["key"])
    want = parse_checksum(sums.decode(), s["file"], s["algo"])
    key = f"{distro}-{v}"
    path = os.path.join(cfg["image_dir"], f"{key}-{want[:16]}.qcow2")
    report("verify")
    if not (os.path.exists(path) and digest(path, s["algo"]) == want):
        report("download")
        download(s["base"] + s["file"], path, report)
        report("verify")
        if digest(path, s["algo"]) != want:
            os.unlink(path)
            raise AgentError(f"{key}: checksum mismatch, download discarded")
    check_image(path)
    old = catalog(cfg).get(key)
    _put(cfg, key, {"distro": distro, "version": v, "label": f"{NAMES[distro]} {v}", "type": "linux", "path": path,
                    "uefi": False, "digest": f"{s['algo']}:{want}",
                    "verification": "gpg+checksum" if s["sig"] else "checksum-only", "fetched": int(time.time())})
    if old and old["path"] != path:  # VM disks are full copies, so old images are safe to drop
        try:
            os.unlink(old["path"])
        except FileNotFoundError:
            pass


def sync(cfg, only=None, log=print):
    """Returns {key: "ok" | error}. One failing image never blocks or replaces the others."""
    os.makedirs(cfg["image_dir"], mode=0o700, exist_ok=True)
    results = {}
    with open(os.path.join(cfg["image_dir"], ".sync.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        wanted = [(d, v) for d in SLUG for v in supported_releases(d) if not only or f"{d}-{v}" in only]
        progress = Progress(cfg, [f"{d}-{v}" for d, v in wanted])
        for distro, v in wanted:
            key = f"{distro}-{v}"
            progress.start(key)
            try:
                sync_one(cfg, distro, v, progress.report)
                results[key] = "ok"
            except (AgentError, OSError, ValueError) as e:
                results[key] = str(e)[:300]
            progress.finish(key, results[key])
            log(f"{key}: {results[key]}")
    return results


def import_windows(cfg, version, file, sha256, uefi=True):
    """Register an admin-supplied, licensed Windows Server template (see docs/WINDOWS.md)."""
    if version not in ("2019", "2022", "2025"):
        raise AgentError("Windows version must be 2019, 2022 or 2025")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", sha256 or ""):
        raise AgentError("--sha256 of the template is required")
    if digest(file, "sha256") != sha256.lower():
        raise AgentError("checksum mismatch")
    check_image(file)
    os.makedirs(cfg["windows_dir"], mode=0o700, exist_ok=True)
    os.makedirs(cfg["image_dir"], mode=0o700, exist_ok=True)
    key = f"windows-{version}"
    dest = os.path.join(cfg["windows_dir"], f"{key}-{sha256[:16].lower()}.qcow2")
    shutil.copyfile(file, dest + ".part")
    os.replace(dest + ".part", dest)
    _put(cfg, key, {"distro": "windows", "version": version, "label": f"Windows Server {version}", "type": "windows",
                    "path": dest, "uefi": bool(uefi), "digest": "sha256:" + sha256.lower(),
                    "verification": "admin-checksum", "fetched": int(time.time())})
    return key
