#!/usr/bin/env python3
"""VMCore node agent: the only component that talks to libvirt. TLS + HMAC-signed requests.

  vmagent.py serve
  vmagent.py firewall          (load the isolation rules; run at boot before the agent)
  vmagent.py images sync [key ...]
  vmagent.py images list
  vmagent.py images import-windows --version 2022 --file X.qcow2 --sha256 HEX [--bios]
"""
import argparse
import json
import os
import re
import select
import socket
import ssl
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "common")]

import images  # noqa: E402
from hypervisor import Hypervisor  # noqa: E402
from signing import Verifier  # noqa: E402
from util import AgentError, load_config  # noqa: E402

MAX_BODY = 64 * 1024
RECOVER_EVERY = 30


class Agent:
    def __init__(self, cfg):
        self.cfg, self.hv, self.auth = cfg, Hypervisor(cfg), Verifier(cfg["key"])
        self.sync_state = {"running": False, "results": {}}
        self._sync = threading.Lock()

    def sync_images(self, only):
        with self._sync:
            if self.sync_state["running"]:
                return self.sync_state
            self.sync_state = {"running": True, "results": {}}

        def work():
            res = {}
            try:
                res = images.sync(self.cfg, only)
            finally:
                self.sync_state = {"running": False, "results": res}
        threading.Thread(target=work, daemon=True).start()
        return self.sync_state

    def sync_status(self):
        state = images.sync_status(self.cfg)
        state["running"] = state["running"] or self.sync_state["running"]
        return state

    def route(self, method, path, body):
        hv = self.hv
        if (method, path) == ("GET", "/v1/health"):
            return hv.health()
        if (method, path) == ("GET", "/v1/images"):
            cat = {k: {x: v[x] for x in v if x != "path"} for k, v in images.catalog(self.cfg).items()}
            return {"images": cat, "sync": self.sync_status()}
        if (method, path) == ("POST", "/v1/images/sync"):
            self.sync_images(body.get("only"))
            return self.sync_status()
        if (method, path) == ("GET", "/v1/stats"):
            return hv.stats()
        m = re.fullmatch(r"/v1/vms/([0-9a-f]{32})(?:/(power|password|seal|firewall|snapshots|backups))?"
                         r"(?:/([a-z0-9][a-z0-9._-]{0,47}))?(?:/(revert|restore))?", path)
        if not m:
            raise AgentError("not found", 404)
        vm_id, what, name, op = m.groups()
        key = (method, what, bool(name), op)
        table = {
            ("PUT", None, False, None): lambda: self._ensure(vm_id, body),
            ("GET", None, False, None): lambda: hv.info(vm_id),
            ("DELETE", None, False, None): lambda: hv.delete(vm_id),
            ("POST", "power", False, None): lambda: hv.power(vm_id, body.get("action")),
            ("POST", "password", False, None): lambda: hv.set_password(vm_id, body.get("password")),
            ("POST", "seal", False, None): lambda: hv.seal(vm_id),
            ("PUT", "firewall", False, None): lambda: hv.set_firewall(vm_id, body),
            ("GET", "snapshots", False, None): lambda: {"snapshots": hv.snapshots(vm_id)},
            ("POST", "snapshots", True, None): lambda: hv.snapshot(vm_id, name, "create"),
            ("POST", "snapshots", True, "revert"): lambda: hv.snapshot(vm_id, name, "revert"),
            ("DELETE", "snapshots", True, None): lambda: hv.snapshot(vm_id, name, "delete"),
            ("GET", "backups", False, None): lambda: {"backups": hv.backups(vm_id)},
            ("POST", "backups", True, None): lambda: hv.backup_create(vm_id, name),
            ("POST", "backups", True, "restore"): lambda: hv.backup_restore(vm_id, name),
            ("DELETE", "backups", True, None): lambda: hv.backup_delete(vm_id, name),
        }
        if key not in table:
            raise AgentError("not found", 404)
        return table[key]()

    def _ensure(self, vm_id, body):
        spec = body.get("spec") or {}
        if spec.get("id") != vm_id:
            raise AgentError("spec id does not match URL")
        return self.hv.ensure(spec, body.get("password"))

    def recovery_loop(self):
        while True:
            try:
                self.hv.recover()
            except Exception as e:  # noqa: BLE001 - the loop must never die
                print(f"recovery: {e}", flush=True)
            time.sleep(RECOVER_EVERY)


def pipe(client, backend, limit=3600):
    """Single-threaded relay (an SSL socket must not be used from two threads at once)."""
    end = time.time() + limit
    client.settimeout(30)
    while time.time() < end:
        pending = getattr(client, "pending", lambda: 0)()
        ready = [client] if pending else select.select([client, backend], [], [], 1)[0]
        for src in ready:
            data = src.recv(65536)
            if not data:
                return
            (backend if src is client else client).sendall(data)


def make_server(agent, use_tls=True):
    cfg = agent.cfg

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 60

        def log_message(self, fmt, *args):
            print(f"{self.client_address[0]} {fmt % args}", flush=True)

        def reply(self, code, obj):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)
            self.close_connection = True

        def handle_any(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 <= length <= MAX_BODY:
                    return self.reply(413, {"error": "request too large"})
                raw = self.rfile.read(length)
                if not agent.auth.check(self.command, self.path, self.headers, raw):
                    return self.reply(401, {"error": "authentication failed"})
                console = re.fullmatch(r"/v1/vms/([0-9a-f]{32})/console", self.path)
                if console and self.command == "GET":
                    return self.console(console.group(1))
                body = json.loads(raw) if raw else {}
                if not isinstance(body, dict):
                    raise AgentError("body must be a JSON object")
                self.reply(200, agent.route(self.command, self.path, body))
            except AgentError as e:
                self.reply(e.code, {"error": str(e)})
            except ValueError:
                self.reply(400, {"error": "bad request"})
            except Exception as e:  # noqa: BLE001
                print(f"internal error: {type(e).__name__}: {e}", flush=True)
                self.reply(500, {"error": "internal agent error"})

        def console(self, vm_id):
            path = agent.hv.vnc_socket(vm_id)
            backend = socket.socket(socket.AF_UNIX)
            try:
                try:
                    backend.connect(path)
                except OSError:
                    return self.reply(409, {"error": "console not available"})
                self.send_response(101)
                self.send_header("Upgrade", "vnc")
                self.send_header("Connection", "Upgrade")
                self.end_headers()
                self.wfile.flush()
                self.close_connection = True
                pipe(self.connection, backend)
            except OSError:
                self.close_connection = True
            finally:
                backend.close()

        do_GET = do_PUT = do_POST = do_DELETE = handle_any

    server = ThreadingHTTPServer((cfg["listen"], cfg["port"]), Handler)
    server.daemon_threads = True
    if use_tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(cfg["tls_cert"], cfg["tls_key"])
        # handshake happens in the worker thread, so a stalled client cannot block accept()
        server.socket = ctx.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    return server


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    sub.add_parser("firewall")
    img = sub.add_parser("images").add_subparsers(dest="op", required=True)
    img.add_parser("sync").add_argument("keys", nargs="*")
    img.add_parser("list")
    win = img.add_parser("import-windows")
    for flag in ("--version", "--file", "--sha256"):
        win.add_argument(flag, required=True)
    win.add_argument("--bios", action="store_true")
    a = ap.parse_args()
    cfg = load_config()
    try:
        if a.cmd == "firewall":
            Hypervisor(cfg).apply_firewall()
        elif a.cmd == "serve":
            agent = Agent(cfg)
            server = make_server(agent)
            threading.Thread(target=agent.recovery_loop, daemon=True).start()
            print(f"vmcore agent listening on {cfg['listen']}:{cfg['port']}", flush=True)
            server.serve_forever()
        elif a.op == "sync":
            res = images.sync(cfg, a.keys or None)
            sys.exit(0 if res and all(v == "ok" for v in res.values()) else 1)
        elif a.op == "list":
            for k, v in sorted(images.catalog(cfg).items()):
                print(f"{k:16} {v['verification']:15} {v['path']}")
        else:
            print("imported " + images.import_windows(cfg, a.version, a.file, a.sha256, uefi=not a.bios))
    except AgentError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
