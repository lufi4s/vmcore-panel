"""Update feature: panel API against a fake GitHub, and get.sh / update.sh against a local git repo with a
stub install.sh. Changes nothing outside a temporary directory.

    unshare -Ur python3 tests/test_update.py        (or as root)
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp()
HEAD = {"sha": "b" * 40}
fails = 0


def check(name, ok, detail=""):
    global fails
    fails += not ok
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  -> {detail}"), flush=True)


class GitHub(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"sha": HEAD["sha"], "commit": {"message": "<img src=x> fix\n\nbody",
                                                          "committer": {"date": "2026-12-22T00:00:00Z"}}}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), GitHub)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update(PANEL_DB=f"{T}/panel.db", PANEL_NO_BG="1", PANEL_VERSION_FILE=f"{T}/version.json",
                  PANEL_UPDATE_STATUS=f"{T}/status.json", PANEL_UPDATE_URL=f"http://127.0.0.1:{srv.server_port}/")
sys.path[:0] = [os.path.join(ROOT, "panel"), os.path.join(ROOT, "common")]
import app as panel  # noqa: E402

panel.cli(["create-admin", "admin@test.local", "Admin-pass-12345"])
with open(f"{T}/version.json", "w") as h:
    json.dump({"commit": "a" * 40}, h)
H = {"X-Requested-With": "panel"}


def client(email, pw):
    c = panel.app.test_client()
    c.environ_base["wsgi.url_scheme"] = "https"
    c.post("https://localhost/api/login", json={"email": email, "password": pw}, headers=H)
    return c


admin = client("admin@test.local", "Admin-pass-12345")
u = "https://localhost/api/update"
s = admin.get(u).get_json()
check("new commit on GitHub shows as available", s["available"] and s["latest"]["commit"] == "b" * 40, s)
admin.post("https://localhost/api/users", json={"email": "c@test.local", "role": "customer",
                                                 "password": "Cust-pass-12345"}, headers=H)
cust = client("c@test.local", "Cust-pass-12345")
check("customer cannot see or start updates", cust.get(u).status_code == 403 and cust.post(u, headers=H).status_code == 403)
check("anonymous cannot start an update", panel.app.test_client().post(u, headers=H).status_code == 401)
token = admin.post("https://localhost/api/tokens", json={"name": "t"}, headers=H).get_json().get("token")
r = panel.app.test_client().post(u, headers={"Authorization": f"Bearer {token}"})
check("API token cannot start an update", r.status_code == 403, r.get_json())
check("update needs the CSRF header", admin.post(u).status_code == 400)
check("admin can request an update", admin.post(u, headers=H).status_code == 200
      and os.path.exists(f"{T}/update-request"))
check("state says updating", admin.get(u).get_json()["updating"])
check("second request is refused", admin.post(u, headers=H).status_code == 409)

# ------------------------------------------------------------------ the shell side
repo, src = f"{T}/repo", f"{T}/src"


def git(*a):
    subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@test", *a], check=True,
                   capture_output=True)


def release(body):
    with open(f"{repo}/install.sh", "w") as h:
        h.write(body)
    git("add", "-A")
    git("commit", "-qm", "x")


os.makedirs(repo)
git("init", "-qb", "main")
release(f'echo "v1 $* update=${{VMCORE_UPDATE:-0}}" >>{T}/ran\n')
env = dict(os.environ, VMCORE_REPO=f"file://{repo}", VMCORE_SRC=src, VMCORE_ROOT=f"{T}/root",
           VMCORE_UPDATE_STATE=f"{T}/state", VMCORE_PANEL_DATA=f"{T}/data", VMCORE_UPDATE_REQUEST=f"{T}/update-request")


def sh(script, *a):
    return subprocess.run(["bash", os.path.join(ROOT, script), *a], env=env, capture_output=True, text=True)


def ran():
    with open(f"{T}/ran") as h:
        return h.read().splitlines()


def status():
    with open(f"{T}/state/status.json") as h:
        return json.load(h)["state"]


r = sh("get.sh", "--admin-email", "a@b.c")
check("get.sh clones and passes options to install.sh", r.returncode == 0 and ran()[-1] == "v1 --admin-email a@b.c update=0",
      r.stderr)
release(f'echo "v2 update=${{VMCORE_UPDATE:-0}}" >>{T}/ran\n')
os.makedirs(f"{T}/data")
import sqlite3  # noqa: E402
with sqlite3.connect(f"{T}/data/panel.db") as db_:
    db_.execute("create table marker(x)")
r = sh("update.sh")
check("update.sh copies the panel database first", any("panel.db" in f for _, _, f in os.walk(f"{T}/root/panel-backups")), r.stderr)
check("update.sh pulls the new commit and runs it in update mode", r.returncode == 0 and ran()[-1] == "v2 update=1", r.stderr)
check("update.sh removes the request and reports ok", not os.path.exists(f"{T}/update-request") and status() == "ok")
release("exit 3\n")
r = sh("update.sh")
check("a failing install is reported as failed", r.returncode != 0 and status() == "failed", r.stderr)

print("\nALL PASSED" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
