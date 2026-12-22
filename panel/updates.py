"""Update check against GitHub and the request flag that starts the root update service."""
import json
import os
import threading
import time
import urllib.request

import config

REPO = "lufi4s/vmcore-panel"
VERSION_FILE = os.environ.get("PANEL_VERSION_FILE", os.path.join(config.BASE, "..", "version.json"))
STATUS_FILE = os.environ.get("PANEL_UPDATE_STATUS", "/var/lib/vmcore/update/status.json")
REQUEST_FILE = os.path.join(config.DATA_DIR, "update-request")
URL = os.environ.get("PANEL_UPDATE_URL", f"https://api.github.com/repos/{REPO}/commits/main")
CACHE_SECS = 600
STUCK_SECS = 3600

_cache = {"at": 0.0, "latest": None, "error": ""}
_lock = threading.Lock()


def _read(path):
    try:
        with open(path) as h:
            data = json.load(h)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _latest(force):
    with _lock:
        age = time.time() - _cache["at"]
        # even a forced check waits a little: GitHub allows 60 anonymous requests an hour
        if age > CACHE_SECS or (force and age > 20):
            _cache["at"] = time.time()
            try:
                req = urllib.request.Request(URL, headers={"Accept": "application/vnd.github+json",
                                                           "User-Agent": "vmcore-panel"})
                with urllib.request.urlopen(req, timeout=8) as r:
                    c = json.load(r)
                _cache["latest"] = {"commit": str(c["sha"]), "date": str(c["commit"]["committer"]["date"]),
                                    "message": str(c["commit"]["message"]).split("\n")[0][:200]}
                _cache["error"] = ""
            except (OSError, ValueError, KeyError, TypeError) as e:
                _cache["error"] = f"could not reach GitHub: {e}"[:200]
        return _cache["latest"], _cache["error"]


def state(force=False):
    current = _read(VERSION_FILE).get("commit", "")
    latest, error = _latest(force)
    last = _read(STATUS_FILE)
    running = last.get("state") == "running" and time.time() - last.get("at", 0) < STUCK_SECS
    return {"current": current, "latest": latest, "error": error,
            "available": bool(current and latest and latest["commit"] != current),
            "updating": running or os.path.exists(REQUEST_FILE),
            "failed": last.get("state") == "failed"}


def request_update():
    with open(REQUEST_FILE, "w") as h:
        h.write("update\n")
