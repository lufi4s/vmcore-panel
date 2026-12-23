# Work log

Test levels: **real** = real software doing the real thing; **stub** = virsh/nft replaced by stubs;
**emulated** = no hardware KVM; **none** = written, never run. Details and results: [VALIDATION.md](VALIDATION.md).

| Feature | State | Best test so far |
|---|---|---|
| Installer (idempotent, SELinux enforcing) | done | emulated AlmaLinux 9; 8 and 10 none |
| One-line install (`get.sh`) | done | emulated AlmaLinux 9, over an existing install |
| Update notice + Update now | done | emulated AlmaLinux 9 from the real GitHub repo |
| Extra nodes (`--node-only`) | done | none |
| Admin / customer panel, API tokens, roles, quota | done | real panel; browser on emulated host |
| Transactional IP / resource allocation | done | real panel, stub agent backend |
| Node-agent auth (HMAC + pinned TLS) | done | real |
| Image discovery, checksum / signature | done | real upstream for checks; 2 images downloaded |
| Create, cloud-init, console, snapshot, backup | done | nested KVM on the pilot server |
| Anti-spoofing, customer firewall | done | real packets on AlmaLinux 9 kernel (namespaces, not VMs) |
| Reboot recovery | done | emulated host reboot |
| NAT / bridge networking | done | NAT and public IPv4 bridge on the pilot server |
| VLAN | done | none |
| Private second NIC per VM | done | real packets on AlmaLinux 9; domain with both NICs on emulated host; traffic inside booted VMs none |
| Email (server ready) | done | one real test mail through Gmail; fake SMTP tests; mail sent by a finished job none |
| IPv6 pools | done | allocation and packet tests |
| Windows templates (Cloudbase-Init) | done | none |
| Bandwidth accounting | done | emulated; 1 Mbps throttle none |

Usage history (CPU, RAM, network, disk I/O): one sample a minute, kept 7 days (`PANEL_METRICS_DAYS`), graphs on the
server page. Tested with `tests/test_metrics.py` and, on real libvirt without KVM, in the lifecycle test (37/37).
Not yet observed over time on the KVM server.

## Open
- `tests/real/real_e2e.py`: 43/43 on the pilot server (nested KVM, private network). Repeat on the main server with
  its public network before any production use.
- Debian has only two supported releases (12, 13), so "latest three" gives two.
- Debian cloud images are not signed upstream: checksum only.
- Not included: billing, live migration, floating IPs, routed IPv6 prefixes per VM, two-factor login.
