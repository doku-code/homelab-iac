---
title: '`pve-rack`: first physical installation'
description: 'First physical installation: pve-rack, over the network, with the operator at the machine; its old disk never starts on the network.'
published: true
tags:
- guide
- current
- proxmox
- bare-metal
- operator-procedure
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2026-12-31T00:00:00.000Z'
---

# `pve-rack`: first physical installation

> **ID:** GUIDE-operator-procedure-pve-rack · **Type:** guide · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [f8fac9863db1](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f8fac9863db1d85688ca9bee58454b9605b96961/docs/guides/operator-procedure-pve-rack.md) · `docs/guides/operator-procedure-pve-rack.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/operator-procedure-pve-rack.md)
>
> **Related:** [Proxmox VE automated installation](/docs/guides/proxmox-ve-automated-installation) · [ThinkStation P340 Tiny with Intel AMT: operator procedure, phases A to M](/docs/guides/operator-procedure-p340-amt) · [Discovery and installation USB sticks: preparation on the Mac](/docs/guides/operator-media-preparation-mac)

`pve-rack` is the former `pve-infra`: same machine, same NetBox device, standalone for good. It is installed over the
network ([ADR-036](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in)); the commands
are in [network provisioning](/docs/guides/network-provisioning). If the network path fails, use the
[official ISO by hand](/docs/guides/operator-manual-proxmox-install).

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
