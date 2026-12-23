#!/usr/bin/env bash
# VMCore installer for AlmaLinux Minimal (8, 9, 10) x86_64. Every step is safe to repeat: if the run is
# interrupted, run it again with the same options and it continues.
#
#   bash install.sh --admin-email you@example.com [--bridge br0] [--vlan-parent eno1] [--panel-port 8443]
#   bash install.sh --node-only --panel-ip 192.0.2.5 [--bridge br0]      # extra compute node
#   bash install.sh --check                                               # validate the host, change nothing
#
# Run without options again (or update) and the options of the last run are reused.
# It never edits existing network interfaces, never changes the SELinux mode, and never opens libvirt to the network.
set -Eeuo pipefail

NOVNC_VER=1.7.0
NOVNC_SHA256=32689f18d6abe96bc6530828a6bd0b9ae33bda07c083a6575ed255b5a8f2e903
SRC=$(cd "$(dirname "$0")" && pwd)
APP=/opt/vmcore
ETC=/etc/vmcore
VMCORE=/root/vmcore
DATA=/var/lib/vmcore
NAT_NET=vmcore-nat
NAT_BRIDGE=vcnat0
PRIV_NET=vmcore-private
PRIV_BRIDGE=vcpriv0
NAT_PREFIX=10.77.0

ADMIN_EMAIL="" BRIDGE="" VLAN_PARENT="" PANEL_PORT=8443 AGENT_PORT=8765 NODE_ONLY=0 PANEL_IP="" CHECK=0 SKIP_IMAGES=0

say()  { echo "[*] $*"; }
ok()   { echo "[+] $*"; }
warn() { echo "[!] $*" >&2; }
die()  { echo "[x] $*" >&2; exit 1; }
trap 'die "failed at line $LINENO. Fix the cause and run install.sh again; completed steps are kept."' ERR
ARGS_FILE=$VMCORE/state/install.args
UPDATE=${VMCORE_UPDATE:-0}
if (($# == 0)) && [[ -r $ARGS_FILE ]]; then
  mapfile -t saved <"$ARGS_FILE"
  set -- ${saved[@]+"${saved[@]}"}
fi
ARGS=("$@")

while (($#)); do
  case $1 in
    --admin-email) ADMIN_EMAIL=${2:?}; shift 2 ;;
    --bridge)      BRIDGE=${2:?}; shift 2 ;;
    --vlan-parent) VLAN_PARENT=${2:?}; shift 2 ;;
    --panel-port)  PANEL_PORT=${2:?}; shift 2 ;;
    --agent-port)  AGENT_PORT=${2:?}; shift 2 ;;
    --panel-ip)    PANEL_IP=${2:?}; shift 2 ;;
    --node-only)   NODE_ONLY=1; shift ;;
    --skip-images) SKIP_IMAGES=1; shift ;;
    --check)       CHECK=1; shift ;;
    -h|--help)     sed -n '2,10p' "$0"; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
done

# ---------------------------------------------------------------- preflight (read only)
preflight() {
  [[ $EUID -eq 0 ]] || die "run as root"
  # shellcheck disable=SC1091
  . /etc/os-release
  [[ ${ID:-} == almalinux ]] || die "AlmaLinux required (found ${PRETTY_NAME:-unknown})"
  ELVER=${VERSION_ID%%.*}
  [[ $ELVER == 8 || $ELVER == 9 || $ELVER == 10 ]] || die "unsupported AlmaLinux version $VERSION_ID"
  [[ $(uname -m) == x86_64 ]] || die "x86_64 required"
  ok "$PRETTY_NAME"

  grep -Eqw 'vmx|svm' /proc/cpuinfo || die "CPU has no VT-x/AMD-V (enable it in firmware; in a VM enable nested virtualization)"
  if [[ ! -e /dev/kvm ]]; then
    ((CHECK)) && die "/dev/kvm missing (load kvm_intel or kvm_amd)"
    modprobe kvm_intel 2>/dev/null || modprobe kvm_amd 2>/dev/null || true
  fi
  [[ -e /dev/kvm ]] || die "/dev/kvm missing: virtualization is disabled or blocked"
  ok "hardware virtualization available"
  ok "SELinux: $(getenforce 2>/dev/null || echo not present) (left unchanged)"

  local free_gb
  free_gb=$(df -BG --output=avail /var/lib | tail -1 | tr -dc 0-9)
  ((free_gb >= 20)) || die "need at least 20 GB free under /var/lib (have ${free_gb} GB)"
  [[ $(cat /proc/sys/net/bridge/bridge-nf-call-iptables 2>/dev/null || echo 0) == 0 ]] ||
    warn "br_netfilter is active (Docker?): bridged VM traffic also passes through iptables FORWARD rules"
  if [[ -n $BRIDGE ]]; then
    [[ -d /sys/class/net/$BRIDGE/bridge ]] || die "--bridge $BRIDGE is not an existing Linux bridge (see docs/NETWORK.md)"
  fi
  if [[ -n $VLAN_PARENT ]]; then
    [[ -e /sys/class/net/$VLAN_PARENT ]] || die "--vlan-parent $VLAN_PARENT does not exist"
  fi
}

packages() {
  say "installing packages"
  local pkgs=(qemu-kvm qemu-img libvirt libvirt-client edk2-ovmf nftables iproute openssl gnupg2 xorriso tar curl)
  if [[ $ELVER == 8 ]]; then pkgs+=(python3.11 python3.11-pip); PY=/usr/bin/python3.11
  else pkgs+=(python3 python3-pip); PY=/usr/bin/python3; fi
  dnf install -y --setopt=install_weak_deps=False --setopt=keepcache=1 --setopt=cachedir="$VMCORE/dnf" "${pkgs[@]}"
  ok "packages present"
}

libvirt_services() {
  local units
  units=$(systemctl list-unit-files virtqemud.socket 2>/dev/null || true)
  if [[ $units == *virtqemud* ]] && ! systemctl is-enabled -q libvirtd 2>/dev/null; then
    for d in qemu network storage nodedev secret; do
      systemctl enable --now "virt${d}d.socket"
    done
    systemctl enable virtqemud.service >/dev/null 2>&1 || true
  else
    systemctl enable --now libvirtd
  fi
  # libvirt must never listen on the network
  local s
  for s in libvirtd-tcp.socket libvirtd-tls.socket virtproxyd-tcp.socket virtproxyd-tls.socket; do
    systemctl is-active -q "$s" 2>/dev/null && die "$s is active: disable it (libvirt must not be reachable over the network)"
  done
  virsh -c qemu:///system version >/dev/null
  ok "libvirt running (local socket only)"
}

network() {
  if [[ -z $BRIDGE && -f $ETC/agent.json ]]; then
    BRIDGE=$("$PY" -c 'import json,sys;print((json.load(open(sys.argv[1])).get("bridges") or [""])[0])' "$ETC/agent.json")
  fi
  if [[ -z $BRIDGE ]]; then
    local dev
    dev=$(ip -4 route show default | awk '{print $5; exit}')
    [[ -n $dev && -d /sys/class/net/$dev/bridge ]] && BRIDGE=$dev
  fi
  if [[ -z $BRIDGE || $BRIDGE == "$NAT_BRIDGE" ]]; then
    BRIDGE=$NAT_BRIDGE
    if ! virsh -c qemu:///system net-info "$NAT_NET" >/dev/null 2>&1; then
      [[ -z $(ip -4 route show "$NAT_PREFIX.0/24") ]] || die "$NAT_PREFIX.0/24 is already routed on this host; pass --bridge"
      local xml=$ETC/$NAT_NET.xml
      cat >"$xml" <<XML
<network><name>$NAT_NET</name><forward mode='nat'/><bridge name='$NAT_BRIDGE' stp='off'/>
<ip address='$NAT_PREFIX.1' netmask='255.255.255.0'/></network>
XML
      virsh -c qemu:///system net-define "$xml"
      rm -f "$xml"
    fi
    virsh -c qemu:///system net-autostart "$NAT_NET" >/dev/null
    # with socket-activated modular daemons, autostart networks only come up at boot if the service is enabled
    if [[ $(systemctl is-enabled virtnetworkd.socket 2>/dev/null) == enabled ]]; then
      systemctl enable virtnetworkd.service >/dev/null 2>&1
    fi
    [[ $(virsh -c qemu:///system net-info "$NAT_NET" | awk '/^Active:/{print $2}') == yes ]] ||
      virsh -c qemu:///system net-start "$NAT_NET"
    warn "no existing bridge used: VMs get private NAT addresses. For public IPs see docs/NETWORK.md"
  fi
  ok "VM bridge: $BRIDGE"
  private_network
}

# isolated bridge for the VMs' second interface: no uplink, no host address
private_network() {
  if ! virsh -c qemu:///system net-info "$PRIV_NET" >/dev/null 2>&1; then
    local xml=$ETC/$PRIV_NET.xml
    echo "<network><name>$PRIV_NET</name><bridge name='$PRIV_BRIDGE' stp='off'/></network>" >"$xml"
    virsh -c qemu:///system net-define "$xml"
    rm -f "$xml"
  fi
  virsh -c qemu:///system net-autostart "$PRIV_NET" >/dev/null
  if [[ $(systemctl is-enabled virtnetworkd.socket 2>/dev/null) == enabled ]]; then
    systemctl enable virtnetworkd.service >/dev/null 2>&1
  fi
  [[ $(virsh -c qemu:///system net-info "$PRIV_NET" | awk '/^Active:/{print $2}') == yes ]] ||
    virsh -c qemu:///system net-start "$PRIV_NET"
  ok "private VM network: $PRIV_BRIDGE"
}

app_files() {
  say "installing application to $APP"
  install -d -m 755 "$APP"
  # 711, not 700: the panel user must keep reading its TLS key in $ETC/panel-tls, also if a later step fails
  install -d -m 711 "$ETC"
  install -d -m 700 "$VMCORE" "$VMCORE"/{images,windows,downloads,logs,state}
  install -d -m 755 "$DATA"
  install -d -m 700 "$DATA/state"
  install -d -m 711 /var/lib/libvirt/images/vmcore /var/lib/libvirt/images/vmcore-backups
  command -v restorecon >/dev/null && restorecon -R /var/lib/libvirt/images
  local d
  for d in common agent panel docs; do
    [[ -d $SRC/$d ]] || continue
    rm -rf "${APP:?}/$d.new"
    cp -R "$SRC/$d" "$APP/$d.new"
    find "$APP/$d.new" -name __pycache__ -prune -exec rm -rf {} +
    find "$APP/$d.new" -name '*.db*' -delete
    rm -rf "${APP:?}/$d"
    mv "$APP/$d.new" "$APP/$d"
  done
  cp "$SRC/requirements.txt" "$APP/"
  install -m 755 "$SRC/update.sh" "$APP/update.sh"
  ln -sfn "$APP/update.sh" /usr/local/sbin/vmcore-update
  chown -R root:root "$APP"
  chmod -R go-w "$APP"
  command -v restorecon >/dev/null && restorecon -R "$APP"
  ok "files installed"
}

new_cert() { # name cn
  [[ -s $ETC/$1.crt && -s $ETC/$1.key ]] && return 0
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 -subj "/CN=$2" \
    -addext "subjectAltName=DNS:$2" -keyout "$ETC/$1.key" -out "$ETC/$1.crt" 2>/dev/null
  chmod 600 "$ETC/$1.key"
}

agent_setup() {
  new_cert agent vmcore-agent
  local listen=127.0.0.1
  ((NODE_ONLY)) && listen=0.0.0.0
  "$PY" - "$ETC/agent.json" "$listen" "$AGENT_PORT" "$BRIDGE" "$VLAN_PARENT" <<'PYEOF'
import json, os, secrets, sys
path, listen, port, bridge, vlan = sys.argv[1:]
old = json.load(open(path)) if os.path.exists(path) else {}
cfg = dict(old, listen=listen, port=int(port), key=old.get("key") or secrets.token_hex(32))
cfg["bridges"] = [bridge] + [b for b in old.get("bridges", []) if b != bridge]
cfg["vlan_parent"] = vlan or old.get("vlan_parent", "")
fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as h:
    json.dump(cfg, h, indent=1)
os.replace(path + ".tmp", path)
PYEOF
  cat >/etc/systemd/system/vmcore-agent.service <<UNIT
[Unit]
Description=VMCore node agent
After=network-online.target libvirtd.service virtqemud.socket virtnetworkd.socket
Wants=network-online.target
# isolation rules must be loaded before libvirt-guests may resume any VM at boot
Before=libvirt-guests.service

[Service]
ExecStartPre=$PY $APP/agent/vmagent.py firewall
ExecStart=$PY $APP/agent/vmagent.py serve
Restart=always
RestartSec=3
PrivateTmp=true

[Install]
WantedBy=multi-user.target
UNIT
  cat >/etc/systemd/system/vmcore-images.service <<UNIT
[Unit]
Description=VMCore OS image sync
After=network-online.target

[Service]
Type=oneshot
TimeoutStartSec=6h
ExecStart=$PY $APP/agent/vmagent.py images sync
UNIT
  cat >/etc/systemd/system/vmcore-images.timer <<UNIT
[Unit]
Description=Daily VMCore OS image sync

[Timer]
OnCalendar=daily
RandomizedDelaySec=4h
Persistent=true

[Install]
WantedBy=timers.target
UNIT
  systemctl daemon-reload
  systemctl enable vmcore-agent vmcore-images.timer >/dev/null
  systemctl restart vmcore-agent
  systemctl start vmcore-images.timer
  ok "node agent running"
}

novnc() {
  local tgz=$VMCORE/downloads/novnc-$NOVNC_VER.tgz dest=$APP/panel/static/novnc tmp
  if ! echo "$NOVNC_SHA256  $tgz" | sha256sum -c --status 2>/dev/null; then
    curl -fL --retry 3 -o "$tgz.part" "https://registry.npmjs.org/@novnc/novnc/-/novnc-$NOVNC_VER.tgz"
    echo "$NOVNC_SHA256  $tgz.part" | sha256sum -c --status || die "noVNC checksum mismatch"
    mv "$tgz.part" "$tgz"
  fi
  tmp=$(mktemp -d)
  tar -xzf "$tgz" -C "$tmp" package/core package/vendor
  rm -rf "$dest"
  mv "$tmp/package" "$dest"
  rmdir "$tmp"
  chmod -R a+rX,go-w "$dest"
  command -v restorecon >/dev/null && restorecon -R "$dest"
  ok "noVNC $NOVNC_VER (checksum verified)"
}

panel_cli() {
  env PANEL_DB="$DATA/panel/panel.db" PANEL_NO_BG=1 "$APP/venv/bin/python" "$APP/panel/app.py" "$@"
}

panel_setup() {
  say "setting up the web panel"
  id vmcore >/dev/null 2>&1 || useradd --system --home "$DATA/panel" --shell /sbin/nologin vmcore
  install -d -m 700 -o vmcore -g vmcore "$DATA/panel"
  [[ -x $APP/venv/bin/python ]] || "$PY" -m venv "$APP/venv"
  if ! "$APP/venv/bin/python" -m pip install -q --no-index --find-links "$VMCORE/downloads/wheels" -r "$APP/requirements.txt" 2>/dev/null; then
    "$APP/venv/bin/python" -m pip download -q -d "$VMCORE/downloads/wheels" -r "$APP/requirements.txt"
    "$APP/venv/bin/python" -m pip install -q --no-index --find-links "$VMCORE/downloads/wheels" -r "$APP/requirements.txt"
  fi
  command -v restorecon >/dev/null && restorecon -R "$APP/venv"
  novnc
  new_cert panel "$(hostname -f 2>/dev/null || hostname)"
  install -d -m 750 -g vmcore "$ETC/panel-tls"
  install -m 640 -g vmcore "$ETC/panel.crt" "$ETC/panel.key" "$ETC/panel-tls/"
  chmod 711 "$ETC"

  local fpr
  fpr=$(openssl x509 -in "$ETC/agent.crt" -noout -fingerprint -sha256 | cut -d= -f2)
  # an update must not bring back an admin, node, plan or subnet that was changed or removed in the panel
  if ! ((UPDATE)) || [[ ! -f $DATA/panel/panel.db ]]; then
  local admin_out
  admin_out=$(panel_cli create-admin "${ADMIN_EMAIL:-admin@localhost.local}")
  if grep -q '^Password:' <<<"$admin_out"; then
    (umask 077; echo "$admin_out" >"$VMCORE/admin-login.txt")
  fi
  panel_cli register-node "$(hostname -s)" "https://127.0.0.1:$AGENT_PORT" "$ETC/agent.json" "$fpr" "$BRIDGE"
  panel_cli seed-plans
  if [[ $BRIDGE == "$NAT_BRIDGE" ]]; then
    panel_cli add-subnet "NAT (private)" "$NAT_PREFIX.0/24" "$NAT_PREFIX.1" "$NAT_PREFIX.10" "$NAT_PREFIX.250" "$NAT_BRIDGE"
  fi
  fi
  chown -R vmcore:vmcore "$DATA/panel"

  cat >/etc/systemd/system/vmcore-panel.service <<UNIT
[Unit]
Description=VMCore web panel
After=network-online.target vmcore-agent.service

[Service]
User=vmcore
WorkingDirectory=$APP/panel
Environment=PANEL_DB=$DATA/panel/panel.db
# exactly one worker: console tokens and login throttling live in this process
ExecStart=$APP/venv/bin/python -m gunicorn -w 1 -k gthread --threads 48 --timeout 120 -b 0.0.0.0:$PANEL_PORT --certfile $ETC/panel-tls/panel.crt --keyfile $ETC/panel-tls/panel.key app:app
Restart=always
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$DATA/panel
PrivateTmp=true

[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable vmcore-panel >/dev/null
  systemctl restart vmcore-panel
  ok "panel running"
}

update_service() {
  cat >/etc/systemd/system/vmcore-update.service <<UNIT
[Unit]
Description=VMCore update from GitHub
After=network-online.target

[Service]
Type=oneshot
TimeoutStartSec=2h
ExecStart=/bin/bash $APP/update.sh
UNIT
  cat >/etc/systemd/system/vmcore-update.path <<UNIT
[Unit]
Description=Start a VMCore update when the panel asks for one

[Path]
PathExists=$DATA/panel/update-request

[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable --now vmcore-update.path >/dev/null 2>&1
}

write_version() {
  local commit=""
  [[ -d $SRC/.git ]] && commit=$(git -C "$SRC" rev-parse HEAD)
  printf '{"commit":"%s"}\n' "$commit" >"$APP/version.json"
  chmod 644 "$APP/version.json"
}

open_firewall() {
  systemctl is-active -q firewalld || { warn "firewalld not active: restrict access to the panel/agent ports yourself"; return 0; }
  if ((NODE_ONLY)); then
    firewall-cmd -q --permanent --add-rich-rule="rule family=ipv4 source address=$PANEL_IP port port=$AGENT_PORT protocol=tcp accept"
  else
    firewall-cmd -q --permanent --add-port="$PANEL_PORT/tcp"
  fi
  firewall-cmd -q --reload
  ok "firewall rule added"
}

verify() {
  local i
  for i in $(seq 1 30); do
    "$PY" - "$APP" "$ETC/agent.json" <<'PYEOF' && break
import json, ssl, sys, urllib.request
sys.path.insert(0, sys.argv[1] + "/common")
from signing import sign
cfg = json.load(open(sys.argv[2]))
ctx = ssl.create_default_context(cafile="/etc/vmcore/agent.crt")
ctx.check_hostname = False
req = urllib.request.Request(f"https://127.0.0.1:{cfg['port']}/v1/health", headers=sign(cfg["key"], "GET", "/v1/health"))
try:
    h = json.load(urllib.request.urlopen(req, context=ctx, timeout=5))
except OSError:
    sys.exit(1)
sys.exit(0 if h["kvm"] and h["libvirt"] else 1)
PYEOF
    ((i == 30)) && die "node agent is not healthy: journalctl -u vmcore-agent"
    sleep 1
  done
  ok "node agent healthy (KVM + libvirt)"
  if ! ((NODE_ONLY)); then
    curl -fsk --retry 20 --retry-connrefused --retry-delay 1 "https://127.0.0.1:$PANEL_PORT/" >/dev/null
    ok "panel answering on https://<this-host>:$PANEL_PORT"
  fi
}

main() {
  preflight
  if ((CHECK)); then ok "host checks passed; nothing was changed"; return 0; fi
  if ((NODE_ONLY)); then [[ -n $PANEL_IP ]] || die "--node-only needs --panel-ip"; fi
  install -d -m 700 "$VMCORE" "$VMCORE/logs" "$VMCORE/state"
  # flock -o: no child inherits the lock descriptor (SELinux denies it to ip, virsh, restorecon)
  if [[ ${VMCORE_INSTALL_LOCKED:-} != 1 ]]; then
    local rc=0
    VMCORE_INSTALL_LOCKED=1 flock -n -o -E 75 "$VMCORE/state/install.lock" bash "$SRC/install.sh" "${ARGS[@]}" || rc=$?
    ((rc == 75)) && die "another install is running"
    exit "$rc"
  fi
  exec > >(tee -a "$VMCORE/logs/install.log") 2>&1
  if ((${#ARGS[@]})); then printf '%s\n' "${ARGS[@]}" >"$ARGS_FILE"; else : >"$ARGS_FILE"; fi
  ((UPDATE)) && SKIP_IMAGES=1
  local route_before
  route_before=$(ip route show default)

  packages
  app_files
  libvirt_services
  network
  agent_setup
  ((NODE_ONLY)) || { panel_setup; update_service; }
  open_firewall
  verify
  write_version
  [[ $(ip route show default) == "$route_before" ]] || warn "default route changed during install - check networking"

  if ! ((SKIP_IMAGES)); then
    systemctl start --no-block vmcore-images.service
    ok "OS images are downloading in the background: journalctl -fu vmcore-images"
  fi
  if ((NODE_ONLY)); then
    echo
    echo "Add this node in the panel:"
    echo "  Agent URL:   https://<this-node-ip>:$AGENT_PORT"
    echo "  Fingerprint: $(openssl x509 -in "$ETC/agent.crt" -noout -fingerprint -sha256 | cut -d= -f2)"
    echo "  Bridge:      $BRIDGE"
    echo "  Agent key:   field \"key\" in $ETC/agent.json"
  else
    echo
    ok "done. Admin login: $VMCORE/admin-login.txt"
  fi
}

main "$@"
