"""Panel <-> node-agent request authentication: HMAC-SHA256 over method, path, time, nonce and body hash.

Used on top of TLS (the panel pins the agent certificate fingerprint). The shared key never travels on the wire,
a captured request cannot be replayed (nonce cache + clock window) or altered (body hash is signed).
"""
import hashlib
import hmac
import secrets
import threading
import time

WINDOW = 90  # seconds of tolerated clock skew


def _mac(key, method, path, ts, nonce, body):
    msg = "\n".join((method.upper(), path, ts, nonce, hashlib.sha256(body or b"").hexdigest()))
    return hmac.new(key.encode(), msg.encode(), hashlib.sha256).hexdigest()


def sign(key, method, path, body=b""):
    ts, nonce = str(int(time.time())), secrets.token_hex(16)
    return {"X-VC-Time": ts, "X-VC-Nonce": nonce, "X-VC-Sign": _mac(key, method, path, ts, nonce, body)}


class Verifier:
    def __init__(self, key):
        if len(key or "") < 32:
            raise ValueError("agent key must be at least 32 characters")
        self.key, self.seen, self.lock = key, {}, threading.Lock()

    def check(self, method, path, headers, body=b""):
        ts, nonce, mac = (headers.get(h) or "" for h in ("X-VC-Time", "X-VC-Nonce", "X-VC-Sign"))
        try:
            age = abs(time.time() - int(ts))
        except ValueError:
            return False
        if age > WINDOW or not 16 <= len(nonce) <= 64:
            return False
        if not hmac.compare_digest(mac.encode(), _mac(self.key, method, path, ts, nonce, body).encode()):
            return False
        with self.lock:
            now = time.time()
            for n in [n for n, t in self.seen.items() if now - t > 2 * WINDOW]:
                del self.seen[n]
            if nonce in self.seen:
                return False
            self.seen[nonce] = now
        return True
