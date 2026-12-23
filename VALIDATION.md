# Validation report (December 2026)

**Verdict: passed on a pilot server, not yet proven for production.** See the KVM run below for what it covered,
and "Never tested" for what it did not.

## Real KVM run (23 December 2026)
`tests/real/real_e2e.py` on a pilot host (AlmaLinux 10.3, SELinux enforcing, 8 vCPU / 15 GB, itself a VM, so
**nested** KVM), private NAT network, commit `aefd6e0`: **43 checks, 0 failed.** Debian 13 and AlmaLinux 9 guests.

Covered: provisioning with SSH login (first boot 30 s), cloud-init, KVM + host-passthrough + VirtIO, sVirt, IPv4 and
MAC spoofing drop, tenant ARP takeover, customer firewall, tenant separation, usage, console, snapshot and revert,
online backup and restore, stop/start, suspend, killed-QEMU recovery, service restart, password reset (guest agent),
plan change, rebuild, delete, no password in logs. The test removed its own VMs, users and addresses.

Not covered by it: a public IP, IPv6 spoofing, VLAN, Windows, a second node, host reboot (checked by hand below), email.

Public bridge, checked by hand afterwards on the same host: the host address moved onto `br0` with a timed
rollback; a Debian 13 VM got a public IPv4, answered ping and SSH from outside, reached the gateway, the internet
and DNS, and a ping from a second (not assigned) address got no reply while the assigned one still did. After
a host reboot `br0`, the panel, the running VM, its public address and the isolation rules all came back. When systemd runs the rollback script from `/root` it must be called through
`/bin/sh`; SELinux refuses to execute it directly.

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
| One-line install from GitHub over an existing install | B | pass; keys and admin password unchanged |
| Panel shows a new commit, Update now installs it | B | pass (three updates). The lock files caused SELinux denials; fixed, last update had 0 |
| `install.sh` full run, then repeat runs | B | pass; repeat keeps keys and password; no SELinux denials seen then (the lock-file denials below were found later) |
| Exposure: firewalld opens only 8443, agent on loopback, no libvirt listener | B | pass |
| Host reboot: network, VM auto-start, isolation rules | B | pass (after fixing NAT network not starting) |
| Anti-spoofing and customer firewall packets (real nftables, namespaces) | B | 30/30 in the last two runs; earlier runs had 2 and 4 failures, partly start-up timing |
| Browser: admin pages, forms, order page, noVNC console | B | 16/16 pass |
| VM lifecycle (`tests/sandbox/libvirt_e2e.py`) | A | 26/26 across two runs, see below |
| Full VM lifecycle with KVM on B | B | **not verified**: nested VM too slow or crashed the emulator |

## First real server (AlmaLinux 10.3, KVM, SELinux enforcing)
The first in-panel update there failed and left the panel unreachable: `virsh` may not read `/tmp` files written by
the update service, and the failed run left `/etc/vmcore` at mode 700. Both fixed; the update then completed.
Observed afterwards: panel reachable from outside, node healthy with KVM, one VM `active`, 11 Linux images present,
private network defined. SELinux logged a few `virtqemud_t` denials in permissive mode (not blocking).
Earlier "update passes" results below missed this because the test
install was also run from SSH.

## Private network and email (added later)
- `tests/test_private_email.py` (A): pass. Security tests re-run: pass.
- `tests/test_firewall_packets.py` on B, now including the private network (same customer passes; other customer,
  host, spoofed address and unmanaged tap blocked): all passed.
- B: update-mode install creates the private network; a new VM gets both cards with rules loaded; 0 SELinux denials.
- One test email sent through Gmail from A.
- Not tested: traffic on `eth1` inside booted VMs, Windows second card, a public subnet, the email sent when a job
  finishes. The lifecycle run below was made before this change.

## Lifecycle on host A
All 26 checks passed, across two runs: 24 in the full run; the two cloud-init checks (hostname and static
addresses, vCPU count and disk size) failed there because the test command waited for `cloud-init status --wait`
and timed out, and passed in a second run without that wait. In that second run cloud-init still reported
`running` (no errors) after the checks, so a fully finished first boot was **not observed**.

Passed: create, panel killed mid-job and resumed, root password over SSH, gateway reachability (IPv4 and IPv6),
VirtIO devices, live usage, console handshake and single-use token, snapshot and revert, live backup and restore,
stop/start, suspend/unsuspend, crashed VM restarted, password reset (cloud-init and guest agent), AlmaLinux 9
server, per-customer limit, plan change, rebuild, delete, no passwords in logs. Anti-spoofing and customer
firewall were skipped on this host (kernel).

## Never tested
KVM on a physical (not nested) host; AlmaLinux 8 and 10 guests; Windows guests; VLAN; IPv6 public addresses; IPv6 from outside the host; multi-node
and `--node-only`; 1 Mbps throttle; host disk full; node disconnect during a job; resuming an interrupted install;
the in-panel update on an extra node; the one-line install on a fresh server.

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
