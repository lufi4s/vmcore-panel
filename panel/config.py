"""Central configuration (environment driven)."""
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.append(os.path.join(BASE, "..", "common"))
DB = os.environ.get("PANEL_DB", os.path.join(BASE, "panel.db"))
DATA_DIR = os.path.dirname(DB) or "."


def _f(name, default):
    return float(os.environ.get(name, default))


RETRY_BASE = _f("PANEL_RETRY_BASE", 5)
MAX_TRANSIENT = int(_f("PANEL_MAX_TRANSIENT", 8))
STALE_SECS = _f("PANEL_STALE_SECS", 90)
RECONCILE_EVERY = _f("PANEL_RECONCILE_EVERY", 30)
USAGE_EVERY = _f("PANEL_USAGE_EVERY", 60)
METRICS_DAYS = _f("PANEL_METRICS_DAYS", 7)
IMAGES_EVERY = _f("PANEL_IMAGES_EVERY", 300)
AGENT_TIMEOUT = _f("PANEL_AGENT_TIMEOUT", 30)
LONG_TIMEOUT = _f("PANEL_LONG_TIMEOUT", 6 * 3600)   # disk copies, backups

VERIFY_TIMEOUT = {"linux": _f("PANEL_VERIFY_TIMEOUT_LINUX", 600), "windows": _f("PANEL_VERIFY_TIMEOUT_WINDOWS", 1500)}
PROBE_INTERVAL = _f("PANEL_PROBE_INTERVAL", 5)
PORT_SSH = int(_f("PANEL_PORT_SSH", 22))
PORT_RDP = int(_f("PANEL_PORT_RDP", 3389))

CONSOLE_TTL = _f("PANEL_CONSOLE_TTL", 30)
CONSOLE_MAX_SECS = _f("PANEL_CONSOLE_MAX_SECS", 1800)

MIN_PASSWORD = 10
NAT_BRIDGE = "vcnat0"   # the installer's private NAT bridge; public addresses cannot work on it
PRIVATE_NET = os.environ.get("PANEL_PRIVATE_NET", "10.78.0.0/16")   # second NIC of every new VM, per node
CUSTOMER_SNAPSHOTS = int(_f("PANEL_CUSTOMER_SNAPSHOTS", 3))
CUSTOMER_BACKUPS = int(_f("PANEL_CUSTOMER_BACKUPS", 3))
COOKIE_SECURE = not bool(os.environ.get("PANEL_ALLOW_HTTP"))
TRUSTED_PROXIES = int(_f("PANEL_TRUSTED_PROXIES", 0))
