"""Encryption at rest for secrets stored in the DB (Proxmox token secrets, job payloads).

The key lives outside the database (env PANEL_ENC_KEY or <data dir>/.enc_key, mode 600), so a leaked DB
file or backup alone does not expose the Proxmox API token.
"""
import os

from cryptography.fernet import Fernet

import config

_box = None


def box():
    global _box
    if _box is None:
        key = os.environ.get("PANEL_ENC_KEY")
        if not key:
            path = os.path.join(config.DATA_DIR, ".enc_key")
            os.makedirs(config.DATA_DIR, exist_ok=True)
            if not os.path.exists(path):
                try:
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "wb") as h:
                        h.write(Fernet.generate_key())
                except FileExistsError:
                    pass
            with open(path, "rb") as h:
                key = h.read().strip()
        _box = Fernet(key)
    return _box


def enc(text):
    return "enc:" + box().encrypt(text.encode()).decode()


def dec(text):
    if text is None:
        return None
    return box().decrypt(text[4:].encode()).decode() if text.startswith("enc:") else text
