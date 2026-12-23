"""Image sync progress: images.sync() against a local slow web server (signature and qemu-img checks stubbed).

    python3 tests/test_progress.py
"""
import hashlib
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "agent"))
import images  # noqa: E402

BODY = os.urandom(6 * 1024 * 1024)
fails = 0


def check(name, ok, detail=""):
    global fails
    fails += not ok
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  -> {detail}"), flush=True)


class Web(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.endswith("SUMS"):
            name = "good.img" if "/good/" in self.path else "bad.img"
            want = hashlib.sha256(BODY).hexdigest() if name == "good.img" else "0" * 64
            data = f"{want}  {name}\n".encode()
        else:
            data = BODY
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        for i in range(0, len(data), 1024 * 1024):
            self.wfile.write(data[i:i + 1024 * 1024])
            self.wfile.flush()
            time.sleep(0.8)

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), Web)
threading.Thread(target=srv.serve_forever, daemon=True).start()
images.SLUG = {"ubuntu": "x"}
images.supported_releases = lambda d: ["24.04", "22.04"]
images.check_image = lambda path: None


def source(distro, v):
    n = "good" if v == "24.04" else "bad"
    return {"base": f"http://127.0.0.1:{srv.server_port}/{n}/", "file": f"{n}.img", "sums": "SHA256SUMS",
            "algo": "sha256", "sig": None, "key": None}


images.source = source
cfg = {"image_dir": tempfile.mkdtemp()}
check("nothing run yet: not running", images.sync_status(cfg)["running"] is False)
seen = []
t = threading.Thread(target=images.sync, args=(cfg,), kwargs={"log": lambda m: None})
t.start()
while t.is_alive():
    seen.append(images.sync_status(cfg))
    time.sleep(0.2)
mid = [s["current"] for s in seen if s["running"] and s["current"] and s["current"]["stage"] == "download"
       and 0 < s["current"]["bytes"] < s["current"]["size"]]
check("partial byte counts visible while downloading", bool(mid), seen[-3:])
check("total size comes from the server", all(c["size"] == len(BODY) for c in mid), mid)
check("all image names listed from the start", any(s.get("keys") == ["ubuntu-24.04", "ubuntu-22.04"] and s["done"] == 0
                                                  for s in seen), seen[:3])
end = images.sync_status(cfg)
check("finished: not running, both counted", not end["running"] and end["done"] == end["total"] == 2, end)
check("success and failure reported per image", end["results"]["ubuntu-24.04"] == "ok"
      and "mismatch" in end["results"]["ubuntu-22.04"], end)
print("\nALL PASSED" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
