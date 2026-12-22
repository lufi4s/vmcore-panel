#!/usr/bin/env bash
# VMCore one-line installer for AlmaLinux 8/9/10. Run as root:
#   curl -fsSL https://raw.githubusercontent.com/lufi4s/vmcore-panel/main/get.sh | bash -s -- --admin-email you@example.com
# Every option is passed on to install.sh. Safe to run again.
set -euo pipefail

main() {
  local repo=${VMCORE_REPO:-https://github.com/lufi4s/vmcore-panel.git}
  local src=${VMCORE_SRC:-/root/vmcore/src}
  [[ $EUID -eq 0 ]] || { echo "[x] run as root" >&2; exit 1; }
  command -v git >/dev/null || dnf install -y --setopt=install_weak_deps=False git-core
  if [[ -d $src/.git ]]; then
    git -C "$src" fetch -q --depth 1 origin main
    git -C "$src" reset -q --hard FETCH_HEAD
  else
    mkdir -p "$(dirname "$src")"
    git clone -q --depth 1 --branch main "$repo" "$src"
  fi
  exec bash "$src/install.sh" "$@" </dev/null
}

main "$@"
