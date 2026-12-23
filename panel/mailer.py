"""Outgoing email over SMTP with TLS. Settings live in the database; the password is encrypted.

No password or other secret is ever put into a message."""
import json
import smtplib
import ssl
import threading
from email.message import EmailMessage

import crypto
from db import VM_SQL, audit, connect, qrow


class MailError(Exception):
    pass


def load(c):
    r = qrow(c, "select value from settings where key='smtp'")
    return json.loads(crypto.dec(r["value"])) if r else {}


def save(c, cfg):
    c.execute("insert into settings(key,value) values('smtp',?) on conflict(key) do update set value=excluded.value",
              (crypto.enc(json.dumps(cfg)),))


def public_config(c):
    cfg = load(c)
    return {"configured": bool(cfg), "host": cfg.get("host", ""), "port": cfg.get("port", 587),
            "user": cfg.get("user", "")}


def send(c, to, subject, body):
    cfg = load(c)
    if not cfg:
        raise MailError("email is not set up")
    try:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = cfg["user"], to, subject
        msg.set_content(body)
        tls = ssl.create_default_context()   # verifies the server certificate
        if cfg["port"] == 465:
            server = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=30, context=tls)
        else:
            server = smtplib.SMTP(cfg["host"], cfg["port"], timeout=30)
        with server:
            if cfg["port"] != 465:
                server.starttls(context=tls)   # no plaintext fallback
            server.login(cfg["user"], cfg["password"])
            server.send_message(msg)
    except (OSError, ValueError, smtplib.SMTPException) as e:
        raise MailError(f"sending failed: {e}"[:300]) from None


def ready_message(vm):
    login = "Administrator (Remote Desktop)" if vm["image_type"] == "windows" else "root (SSH)"
    lines = [f"Your server {vm['name']} is ready.", "",
             f"Operating system: {vm['image_label']}",
             f"Plan: {vm['plan_name']} ({vm['cores']} vCPU, {vm['ram']} MB RAM, {vm['disk']} GB disk)",
             f"IP address: {', '.join(i for i in (vm['ip4'], vm['ip6']) if i)}"]
    if vm["ip_priv"]:
        lines.append(f"Private IP: {vm['ip_priv']}")
    lines += [f"Login: {login}", "Password: the one set when the server was ordered (it is never sent by email)."]
    return f"Your server {vm['name']} is ready", "\n".join(lines) + "\n"


def _vm_ready(vm_id):
    c = connect()
    try:
        vm = qrow(c, VM_SQL + " where v.id=?", vm_id)
        if not vm or not vm["owner"] or not load(c):
            return
        try:
            send(c, vm["owner"], *ready_message(vm))
            audit(c, "mailer", "email_sent", vm_id, "server ready")
        except MailError as e:
            audit(c, "mailer", "email_failed", vm_id, str(e))
    finally:
        c.close()


def vm_ready(vm_id):
    """Never delays or fails a job: sends in the background and records the outcome in the audit log."""
    threading.Thread(target=_vm_ready, args=(vm_id,), daemon=True).start()
