#!/bin/bash
# Rootless test sandbox (no sudo, no KVM): extracted QEMU/libvirt/nftables packages overlaid on /usr,
# private /run and /var, own network namespace.
#   SANDBOX_ROOT=<dir with `dpkg -x` output> unshare -Urnm --pid --fork --kill-child tests/sandbox/enter.sh CMD...
set -e
R=${SANDBOX_ROOT:?}
for d in bin sbin share libexec lib/x86_64-linux-gnu; do
  [ -d "$R/usr/$d" ] && mount -t overlay overlay -o "lowerdir=$R/usr/$d:/usr/$d" "/usr/$d"
done
E=$(mktemp -d)
mount -t tmpfs t "$E"
mkdir "$E/u" "$E/w"
mount -t overlay overlay -o "lowerdir=$R/etc:/etc,upperdir=$E/u,workdir=$E/w" /etc
mount -t tmpfs t /run
mount -t tmpfs t /var/lib
mount -t tmpfs t /var/log
mount -t tmpfs t /var/cache
mkdir -p /var/log/libvirt /var/lib/libvirt /var/cache/libvirt
mount -t proc proc /proc
# libvirt resolves its build-time default user before reading qemu.conf
for f in passwd group; do cat /etc/$f > "$E/$f"; done
echo "libvirt-qemu:x:0:0::/nonexistent:/usr/sbin/nologin" >> "$E/passwd"
echo "kvm:x:0:" >> "$E/group"
for f in passwd group; do mount --bind "$E/$f" /etc/$f; done
ip link set lo up
# not exec: bash stays PID 1 and reaps the daemonized QEMU processes, otherwise libvirt cannot kill VMs
"$@"
exit $?
