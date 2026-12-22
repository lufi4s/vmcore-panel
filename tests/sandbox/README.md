# Rootless test sandbox (development only, never used on a real host)

Runs the real panel, agent, libvirt and QEMU without root or KVM. Guests use TCG emulation.

Needs, in this order:

1. `SANDBOX_ROOT`: a directory holding `dpkg -x` output of QEMU, libvirt, qemu-utils, nftables and xorriso
   (written against Debian/Ubuntu packages; the overlays in `enter.sh` assume that layout).
2. `SANDBOX_SHIM`: `gcc -shared -fPIC -o nosetgroups.so tests/sandbox/nosetgroups.c -ldl`
3. A Python venv with `requirements.txt` plus `requests`.
4. `VMCORE_TEST_DIR`: a directory with tens of GB free (not a small tmpfs); images are synced into it.

```bash
SANDBOX_ROOT=... SANDBOX_SHIM=... VMCORE_TEST_DIR=... unshare -Urnm --pid --fork --kill-child tests/sandbox/enter.sh venv/bin/python -u tests/sandbox/libvirt_e2e.py
```

If the kernel lacks the nftables bridge family (WSL does), `libvirt_e2e.py` stubs `nft` and prints a `SKIP`
line: anti-spoofing and customer-firewall behaviour is then NOT tested by that run. Use
`tests/test_firewall_packets.py` on a capable kernel.
