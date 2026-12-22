# Networking

The installer never edits existing interfaces. Creating a bridge on your uplink is a manual step, because a
mistake cuts you off: **have console/IPMI access before you do it.**

## Public bridge (NetworkManager, AlmaLinux)
Replace the NIC name and addresses. The host's IP moves from the NIC to the bridge.

    nmcli con add type bridge ifname br0 con-name br0 bridge.stp no \
      ipv4.method manual ipv4.addresses 203.0.113.5/24 ipv4.gateway 203.0.113.1 ipv4.dns 1.1.1.1
    nmcli con add type bridge-slave ifname eno1 master br0 con-name br0-eno1
    # one line, so it completes even if your SSH session drops:
    nmcli con down "<current connection name>"; nmcli con up br0

Then `bash install.sh --bridge br0 ...` and add your subnet under **IP Pools** (gateway and range).
Many providers filter by MAC address: ask for additional/virtual MACs or a routed setup first. Routed
(non-bridged) delivery is not supported by this version.

## VLANs
Install with `--vlan-parent eno1` (the NIC carrying tagged frames) and set the VLAN number on the subnet.
The agent adds `vcv<id>` (VLAN sub-interface) and `vcbr<id>` (bridge); it does not modify other devices.

## Isolation
`nft list table bridge vmcore` shows the rules: each VM tap may send only its own MAC, IPv4, IPv6 and link-local
addresses; rogue DHCP, router advertisements, redirects and foreign ARP/NDP claims are dropped; a `vc-*` tap with no
rules can send nothing. "Block direct VM-to-VM traffic" on a subnet additionally enables bridge port isolation.
Without it, VMs on one bridge can reach each other like any two hosts on a LAN.
