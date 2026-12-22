# Windows Server templates (2019, 2022, 2025)

You must supply your own licensed media and activation. Nothing is downloaded or activated for you.

Build a template VM on any KVM host:
1. Install Windows with the VirtIO storage and network drivers (virtio-win ISO, from the Fedora project; verify it
   yourself, no official checksum file is published).
2. Install the QEMU guest agent from the same ISO.
3. Install Cloudbase-Init (official MSI). In `cloudbase-init.conf` and `cloudbase-init-unattend.conf` set:
       username=Administrator
       inject_user_password=true
       metadata_services=cloudbaseinit.metadata.services.configdrive.ConfigDriveService
4. Enable Remote Desktop and allow it through the firewall.
5. Run Cloudbase-Init's sysprep option so the machine generalizes and shuts down.

Copy the qcow2 to the node, then:

    sha256sum win2022.qcow2
    python3 /opt/vmcore/agent/vmagent.py images import-windows --version 2022 --file win2022.qcow2 --sha256 <hex>

Add `--bios` for a BIOS (non-UEFI) template. Plans must have a disk at least as large as the template.
The admin password is placed on a config drive for first boot and removed after RDP first answers.

**Windows provisioning has never been tested** (no licensed media was available).
