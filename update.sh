#!/usr/bin/env bash
# Update this server to the latest commit on GitHub. Started by the panel's "Update now" button
# (vmcore-update.service) or by hand: vmcore-update
# It takes no input from the panel: the request file only says "please update".
set -Eeuo pipefail

# the whole script is inside main: install.sh replaces this file while it runs
main() {
  local src=${VMCORE_SRC:-/root/vmcore/src} root=${VMCORE_ROOT:-/root/vmcore}
  local state=${VMCORE_UPDATE_STATE:-/var/lib/vmcore/update} request=${VMCORE_UPDATE_REQUEST:-/var/lib/vmcore/panel/update-request}
  [[ $EUID -eq 0 ]] || { echo "run as root" >&2; exit 1; }
  install -d -m 700 "$root" "$root/logs" "$root/state"
  install -d -m 755 "$state"
  # flock -o: no child inherits the lock descriptor
  if [[ ${VMCORE_UPDATE_LOCKED:-} != 1 ]]; then
    local rc=0
    VMCORE_UPDATE_LOCKED=1 flock -n -o -E 75 "$root/state/update.lock" bash "$0" || rc=$?
    ((rc != 75)) || echo "another update is running" >&2
    exit "$rc"
  fi
  rm -f "$request"
  STATUS=$state/status.json
  status running
  trap 'status failed' EXIT
  exec > >(tee -a "$root/logs/update.log") 2>&1
  echo "=== update started $(date '+%F %T')"
  backup_database "$root"
  git -C "$src" fetch -q --depth 1 origin main
  git -C "$src" reset -q --hard FETCH_HEAD
  VMCORE_UPDATE=1 bash "$src/install.sh" </dev/null
  trap - EXIT
  status ok
  echo "=== update finished $(date '+%F %T')"
}

# a copy of the panel database and its key before the new code touches it; the last five are kept
backup_database() {
  local data=${VMCORE_PANEL_DATA:-/var/lib/vmcore/panel} dest=$1/panel-backups
  [[ -f $data/panel.db ]] || return 0
  dest=$dest/$(date +%Y%m%d-%H%M%S)-$$
  install -d -m 700 "$1/panel-backups" "$dest"
  python3 -c 'import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close()' \
    "$data/panel.db" "$dest/panel.db"
  chmod 600 "$dest/panel.db"
  [[ ! -f $data/.enc_key ]] || install -m 600 "$data/.enc_key" "$dest/.enc_key"
  # shellcheck disable=SC2012
  ls -1d "$1"/panel-backups/* | head -n -5 | xargs -r rm -rf --
}

status() {
  printf '{"state":"%s","at":%s}\n' "$1" "$(date +%s)" >"$STATUS.tmp"
  chmod 644 "$STATUS.tmp"
  mv "$STATUS.tmp" "$STATUS"
}

main "$@"
exit
