# Validation report (December 2026)

**Verdict: not production-ready.** Nothing has run on physical KVM hardware.

## Test hosts
- A: rootless sandbox on WSL2, real libvirt + QEMU (TCG, no KVM), no nftables bridge support.
- B: AlmaLinux 9.9 VM under QEMU emulation with emulated SVM, SELinux enforcing.

## Results
| What | Host | Result |
|---|---|---|
| Upstream checksum and GPG verification, tamper and wrong-key rejection | A | pass. Debian images are checksum only |
| Image download | A, B | Debian 13 and AlmaLinux 9 only |
| Security and allocation (`tests/test_security.py`; virsh/nft stubbed) | A | 31/31 pass |
| Update feature (`tests/test_update.py`; fake GitHub, stub install.sh) | A | 12/12 pass |
| Update card and button in a headless browser | A | pass |
| One-line install from GitHub over an existing install | B | pass; keys and admin password unchanged, 0 SELinux denials |
| `install.sh` full run, then repeat runs | B | pass; repeat keeps keys and password; 0 SELinux denials |
| Exposure: firewalld opens only 8443, agent on loopback, no libvirt listener | B | pass |
| Host reboot: network, VM auto-start, isolation rules | B | pass (after fixing NAT network not starting) |
| Anti-spoofing and customer firewall packets (real nftables, namespaces) | B | 30/30 in the last two runs; earlier runs had 2 and 4 failures, partly start-up timing |
| Browser: admin pages, forms, order page, noVNC console | B | 16/16 pass |
| Full VM lifecycle (`tests/sandbox/libvirt_e2e.py`) | A | see below |
| Full VM lifecycle with KVM on B | B | **not verified**: nested VM too slow or crashed the emulator |

## Lifecycle on host A
Run in progress; results are added in a follow-up commit.

## Never tested
Physical KVM; AlmaLinux 8 and 10; Windows guests; VLAN; public bridge; IPv6 from outside the host; multi-node
and `--node-only`; 1 Mbps throttle; host disk full; node disconnect during a job; resuming an interrupted install;
the in-panel update on an extra node.

## Validate a real server
1. Install, then wait for images: `journalctl -fu vmcore-images`.
2. As root on the server, from `/root/vmcore/src`:

```bash
/opt/vmcore/venv/bin/python tests/real/real_e2e.py
```

It creates two throwaway VMs, checks them from inside, removes them and writes `evidence-<date>.json`.

3. By hand: from another machine confirm only 8443 is reachable; with a public bridge try a spoofed source IP and
   MAC from inside a VM and confirm the upstream sees nothing; test VLAN and a Windows template if you use them;
   reboot the host; restore a backup.
