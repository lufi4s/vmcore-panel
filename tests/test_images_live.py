"""Against the REAL upstream mirrors (network needed): release discovery, checksum files, GPG signatures.
Downloads only the small checksum/signature files, not images.   python3 tests/test_images_live.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "agent"))
import images  # noqa: E402
from util import AgentError  # noqa: E402

fails = 0


def check(name, ok, detail=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))
    fails += not ok


def rejects(fn):
    try:
        fn()
    except AgentError:
        return True
    return False


for distro in images.SLUG:
    releases = images.supported_releases(distro)
    print(f"     {distro}: supported releases {releases}")
    check(f"{distro}: at least two supported releases", len(releases) >= 2, releases)
    for v in releases:
        s = images.source(distro, v)
        try:
            sums = images.fetch(s["base"] + s["sums"])
            digest = images.parse_checksum(sums.decode(), s["file"], s["algo"])
            if s["sig"]:
                sig = images.fetch(s["base"] + s["sig"])
                images.verify_signature(sums, sig, s["key"])
                check(f"{distro}-{v}: GPG signature valid for pinned key, checksum listed", True)
                check(f"{distro}-{v}: tampered checksum file rejected",
                      rejects(lambda: images.verify_signature(sums.replace(digest.encode(), b"0" * len(digest)), sig, s["key"])))
                other = "ubuntu" if s["key"] != "ubuntu" else "alma9"
                check(f"{distro}-{v}: signature by a different key rejected",
                      rejects(lambda: images.verify_signature(sums, sig, other)))
            else:
                check(f"{distro}-{v}: checksum listed (upstream does not sign it)", bool(digest))
            images.http(s["base"] + s["file"], {"Range": "bytes=0-3"}).read(4)
            check(f"{distro}-{v}: image URL reachable", True)
        except Exception as e:  # noqa: BLE001
            check(f"{distro}-{v}", False, f"{type(e).__name__}: {e}")
check("unknown release has no pinned key: refused", rejects(lambda: images.verify_signature(b"x", b"y", "alma11")))
sys.exit(1 if fails else 0)
