---
id: GUIDE-operator-procedure-pve-rack
title: "pve-rack: first physical installation"
summary: "First physical installation: pve-rack, over the network, with the operator at the machine; its old disk never starts on the network."
type: guide
status: current
importance: 3
created: 2026-12-31
updated: 2027-01-01
tags: [guide, proxmox, bare-metal, operator-procedure]
related: [GUIDE-proxmox-ve-automated-installation, GUIDE-operator-procedure-p340-amt, GUIDE-operator-media-preparation-mac]
topics: [pve-rack, physical installation, operator procedure]
---

# `pve-rack`: first physical installation

`pve-rack` is the former `pve-infra`: same machine, same NetBox device, standalone for good. It is installed over the
network ([ADR-036](../decisions/ADR-036-bare-metal-provisioning-uses-the-official-proxmox-network-in.md)); the commands
are in [network provisioning](network-provisioning.md). If the network path fails, use the
[official ISO by hand](operator-manual-proxmox-install.md).

**Its old disk must never start on this network:** it holds a former member of the production cluster.

1. Cable unplugged. In the firmware: UEFI only, Secure Boot off, IPv4 network boot on, the old disk's boot entry off.
2. Restart once, still without the cable. The old system must not start. If it does, power off and disconnect the disk.
3. Connect the cable, start from the network, choose the discovery entry. Nothing is written to a disk.
4. The lead shows the hardware found, the NetBox change and the installation plan.
5. You approve that plan, for that disk, once. **Before this, nothing is erased.**
6. Start from the network again and choose "Install Proxmox VE as authorized". Watch this screen until it ends.
7. Tell the lead that you saw it finish. Only then is the real root password set.
8. Put the disk first in the boot order. The lead verifies the host and removes the network boot entry.

Not verified yet on this machine: its firmware keys, its network boot, and a restart without a display.
