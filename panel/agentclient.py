"""Node-agent client: TLS with a pinned certificate fingerprint plus HMAC-signed requests."""
import hashlib
import http.client
import json
import ssl
import urllib.parse

import config
import crypto
from signing import sign


class AgentError(Exception):
    def __init__(self, msg, transient=False, status=None):
        super().__init__(msg)
        self.transient = transient
        self.status = status


class Agent:
    def __init__(self, node):
        u = urllib.parse.urlsplit(node["url"])
        if u.scheme != "https" or not u.hostname:
            raise AgentError("agent URL must be https://host:port")
        self.host, self.port = u.hostname, u.port or 8765
        self.key = crypto.dec(node["key"])
        self.fingerprint = node["fingerprint"].replace(":", "").lower()

    def _connect(self, timeout):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # replaced by the pin check below, before anything is sent
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        conn = http.client.HTTPSConnection(self.host, self.port, timeout=timeout, context=ctx)
        try:
            conn.connect()
        except (OSError, ssl.SSLError) as e:
            raise AgentError(f"node unreachable: {type(e).__name__}", transient=True) from None
        if hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest() != self.fingerprint:
            conn.close()
            raise AgentError("node certificate does not match the pinned fingerprint")
        return conn

    def call(self, method, path, body=None, timeout=None):
        data = json.dumps(body).encode() if body is not None else b""
        conn = self._connect(timeout or config.AGENT_TIMEOUT)
        try:
            conn.request(method, path, body=data, headers=sign(self.key, method, path, data))
            r = conn.getresponse()
            out = json.loads(r.read() or b"{}")
        except (OSError, http.client.HTTPException, ValueError) as e:
            raise AgentError(f"connection to node lost: {type(e).__name__}", transient=True) from None
        finally:
            conn.close()
        if r.status >= 400:
            raise AgentError(out.get("error") or f"agent returned {r.status}", transient=r.status == 503,
                             status=r.status)
        return out

    def vm(self, method, uuid, suffix="", body=None, timeout=None):
        return self.call(method, f"/v1/vms/{uuid}{suffix}", body, timeout)

    def console(self, uuid):
        """Return (tls_socket, already_received_bytes) carrying raw VNC."""
        path = f"/v1/vms/{uuid}/console"
        conn = self._connect(config.AGENT_TIMEOUT)
        sock = conn.sock
        head = [f"GET {path} HTTP/1.1", f"Host: {self.host}", "Connection: Upgrade", "Upgrade: vnc"]
        head += [f"{k}: {v}" for k, v in sign(self.key, "GET", path).items()]
        try:
            sock.sendall(("\r\n".join(head) + "\r\n\r\n").encode())
            buf = b""
            while b"\r\n\r\n" not in buf and len(buf) < 8192:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
        except OSError:
            sock.close()
            raise AgentError("connection to node lost", transient=True) from None
        head_end = buf.find(b"\r\n\r\n")
        if head_end < 0 or not buf.startswith(b"HTTP/1.1 101"):
            sock.close()
            raise AgentError("console not available", status=409)
        return sock, buf[head_end + 4:]
