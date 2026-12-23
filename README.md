# VMCore: KVM VPS hosting panel for AlmaLinux (no Proxmox)

**Status: not production-ready.** It has not run on physical hardware. See [VALIDATION.md](VALIDATION.md).

## Install
AlmaLinux 8, 9 or 10, x86_64, VT-x/AMD-V enabled, 20 GB+ free under /var/lib. Run as root on the server:

```bash
curl -fsSL https://raw.githubusercontent.com/lufi4s/vmcore-panel/main/get.sh | bash -s -- --admin-email you@example.com
```

Check the host first without installing VMCore (it may install `git`):

```bash
curl -fsSL https://raw.githubusercontent.com/lufi4s/vmcore-panel/main/get.sh | bash -s -- --check
```

Other options: `--bridge br0`, `--vlan-parent eno1`, `--panel-port 8443`, `--skip-images`. Every step is safe to
repeat, and a run without options reuses the last ones. The panel is on `https://<host>:8443` (self-signed
certificate); the first admin password is in `/root/vmcore/admin-login.txt`.

## Public and private addresses
Every new VM has two network cards. `eth0` has its main address: from a public subnet if you added one under
**IP Pools** (needs a bridge, see docs/NETWORK.md), otherwise a NAT address. `eth1` has a private address from
10.78.0.0/16. Only servers of the same customer can reach each other on it. The private network does not span
nodes, and VMs created before this feature keep one card.

A public pool is only accepted with a public bridge or VLAN, a gateway, and a pool start and end. Enter only the
addresses your provider assigned to you. The server's own addresses are never given to a VM.

## Email
Under **Email** in the panel enter the SMTP server, address and password (for Gmail: `smtp.gmail.com`, port 587,
an app password). The customer gets an email when a new server is ready. Passwords are never emailed.

## Updates
Push to `main` on GitHub. Within about 10 minutes the admin panel shows **Update available** (or press
**Check for updates** on the Dashboard). **Update now** pulls the new commit and re-runs the installer; the panel
and agent restart, running VMs are not stopped. Do not update while backups or other jobs are running.
From a shell: `vmcore-update`. Log: `/root/vmcore/logs/update.log`. Extra nodes are updated one by one with
`vmcore-update`; the button updates only the panel server.

An update runs whatever is on `main` as root. Whoever can push to the repository controls your servers: protect
the GitHub account with two-factor login.

Without an existing bridge, VMs get private NAT addresses. For public IPs read [docs/NETWORK.md](docs/NETWORK.md).

## Extra compute nodes
    curl -fsSL https://raw.githubusercontent.com/lufi4s/vmcore-panel/main/get.sh | bash -s -- --node-only --panel-ip <panel address> --bridge br0
Then add the printed URL, fingerprint and key under **Nodes**.

## Layout
| Path | What |
|---|---|
| `panel/` | Flask web UI and REST API, job engine, SQLite |
| `agent/` | node agent: libvirt, disks, cloud-init, nftables, images. Only component that touches libvirt |
| `common/signing.py` | panel to agent request signing |
| `/root/vmcore/` | downloads: `images/`, `windows/`, `downloads/`, `dnf/`, `logs/` |
| `/var/lib/libvirt/images/vmcore*` | VM disks and backups (SELinux `virt_image_t`) |
| `/var/lib/vmcore/` | panel database and keys, agent state |

## Operations
    systemctl status vmcore-panel vmcore-agent
    journalctl -u vmcore-agent -u vmcore-panel
    systemctl start vmcore-images            # fetch / refresh OS images now
**Back up** `/var/lib/vmcore/` (database plus `.enc_key`), `/etc/vmcore/` and the VM backup directory to another
machine. The panel's VM backups live on the same host as the VMs and do not protect against disk loss.

## Behaviour to know about
- VMs are started by the agent, not by libvirt autostart, so isolation rules are loaded first.
- A VM shut down from inside the guest stays off; a crashed one, or one running before a host reboot, is started.
- Snapshots are internal qcow2 snapshots. UEFI guests may need libvirt 10.10+ (untested).
- Exceeding the monthly traffic limit throttles the VM to 1 Mbps until the next calendar month.
- One panel process only (SQLite, in-memory console tokens).
- Not included: billing, live migration, floating IPs, routed IPv6 prefixes per VM, two-factor login.

The web interface lives in `ui/` (React + Astryx); see `ui/README.md`.
