---
title: 'Hardware inventory: which collector, and how NetBox holds components'
description: GLPI Agent, Proxmox's tool, Ironic and our collector compared on disposable VMs; NetBox inventory items against modules; what to keep, replace, simplify and retire (#1107).
published: true
tags:
- investigation
- current
- inventory
- netbox
- provisioning
- hardware
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2027-01-01T00:00:00.000Z'
---

# Hardware inventory: which collector, and how NetBox holds components

> **ID:** INV-hardware-inventory-collectors-and-netbox-components · **Type:** investigation · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [3d60adae54fd](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/3d60adae54fdabe4577a9d7ad38d875879e7fc6b/docs/investigations/hardware-inventory-collectors-and-netbox-components.md) · `docs/investigations/hardware-inventory-collectors-and-netbox-components.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/hardware-inventory-collectors-and-netbox-components.md)
>
> **Related:** [Proxmox VE 9.3: automated installation (pins and the behaviour the generator relies on)](/docs/reference/external/proxmox-ve-9-3-automated-installation)

Asked by the operator on 2027-01-01. Labels: **\[VM\]** observed on a disposable QEMU machine with known, synthetic
identities; **\[source\]** read upstream; **\[documented\]** stated by upstream. **No tool was compared on physical hardware.**

## Collectors

Three boots of the discovery system (Debian live 13.8.0 in memory) on `pve-lab`: a normal machine, one with factory
placeholders, one with an LVM disk. Two network cards (one given a software address), NVMe, SATA and USB disks, one
memory module. Disk contents were the same before and after every run.

| | Ours (`collector.py`) | GLPI Agent 1.22 (`glpi-inventory --json`) | Proxmox assistant 9.2.14 |
|---|---|---|---|
| System, board, firmware | all | all | all but the firmware version |
| Placeholder serial / UUID / memory serial | all three marked as not an identity | serial dropped; **UUID and memory serial `00000000` reported as real** | reported as real |
| Memory module serial, part, speed | yes | yes (size wrong for one module in the VM) | no |
| Network card, permanent address | yes | **no: reports the current one** | yes in `device-info`; `system-info`, what the installer sends, has the current one |
| Disk serial | NVMe, SATA, USB | NVMe, SATA; USB only with its USB category | all, as udev properties |
| Disk WWN / firmware | WWN / not filled | SATA WWN / yes | WWN / yes (SATA) |
| Existing data on a disk | signatures, fingerprinted | LVM volumes | no |
| PCI controllers | no | yes | no |
| Virtualization support | yes | not seen in its output | no |
| SMART health | no | no (it calls `smartctl` for identity) | no |
| Time, peak memory | 0.15 s, 20 MB | 0.8 to 1.3 s limited, 4.3 s in full, 85 to 91 MB | 0.04 s, 11 MB |
| To install in the live system | nothing | Perl and about twenty libraries | one package |
| Licence | ours | GPL-2.0 | Proxmox's own |

Also seen in GLPI, categories limited to hardware **\[VM\]**: it opened `/etc/passwd` and `/etc/shadow` and started `ssh-keyscan`; why was
not established. It made no connection outside the machine. Scanning home directories is off by default **\[documented\]**. For
a disk without a serial it can fall back on the LVM volume's UUID or the partition table's identifier **\[source\]**, which is not a
hardware identity; not reproduced (QEMU gives every disk a serial).
GLPI is maintained (a release every one or two months) and runs without a server **\[documented, VM\]**.

`smartctl -j` and `nvme-cli` answer health and firmware and can be read by any collector.

**Ironic Python Agent** **\[source, documented; not run\]**: it can post its inventory to any HTTP address without Ironic. The standard
inventory has total memory only, no memory serial, no system UUID and one address per card. Enrolling unknown machines needs the
Ironic service. The image is about 350 MB. Nothing our discovery lacks.

## Recommendation

- **Keep** our collector for the discovery before an installation: it alone rejects every
  placeholder and fingerprints what a disk holds, which the erase approval depends on. GLPI would need both added around it, and the
  permanent address.
- **Use the official Proxmox tool** for everything of the installation: matching, validation, network files, answer retrieval.
- **Simplify**: two collectors of ours exist. Retire `scripts/host-facts.py`: the 15-minute job runs `collector.py`, with what it
  lacks (switch port by LLDP, PCI controllers by `lspci`, disk firmware and health by `smartctl`).
- **Not adopted**: GLPI Agent, as it would be a third source to correct. Revisit it if desktops or laptops are to be inventoried.
- **Network equipment**: SNMP as today. The switch and the access point do not report their serial; it is typed once from the label.
- **Retire later**: the USB console and its envelope, once the network installation has worked on pve-rack and the three P340.

## NetBox

NetBox 4.7.5 holds 54 components, all **inventory items, deprecated since 4.3** in favour of modules; removal was discussed for
5.0, without a date **\[documented\]**. A module has a serial, an asset tag and a status, and since 4.7 can be moved to another
device **\[documented\]**: the case of the memory module that changed machine.

Proposed mapping (**not applied; needs the operator's approval**):

| Today | Count | Becomes |
|---|---|---|
| Processor, memory, disk | 7, 10, 16 | a module in a named bay (`CPU`, the memory slot, the disk slot), with a module type per model; the profiles exist |
| Add-in network card | 3 | a module (profile Expansion card) that owns its ports |
| On-board network and Wi-Fi chip | 11 | no component: the port holds the address, its description the chip; a Wi-Fi card becomes a module only when seen to be removable |
| Mainboard | 7 | a module with a profile to add, or the device's own fields; to decide |

Impact: `doku-netbox`, `scripts/netbox-sync.py` and the generated tables write or read inventory items and change first. A card's
existing ports carry cables and addresses, so they are adopted, not recreated. Order: code, modules beside the items,
comparison, then the items stop being written; their deletion is a separate approval.

### Rules for a component

1. A serial is installed in one device. Seen on B while NetBox holds it on A: nothing is written for that part, and a conflict
   names both (in #1293, with the real move as its test).
2. A part not seen stays, and is reported as not seen after a complete reading; an unreachable machine reports nothing.
3. A different serial in the same place is a replacement: a conflict, decided by a person.
4. A placeholder is never a serial. Disks are identified by the drive's serial (and WWN), never by a partition or filesystem id.

Not covered today: rule 2's report, the router, the NAS and network equipment in the periodic job, and the UUIDs, boards and cards
added once on 2027-01-01 by hand-run script.

## GLPI Server and NetBox

| Need | GLPI | NetBox |
|---|---|---|
| Racks, cabling | yes | yes, deeper (ports, traces) |
| Addresses, VLAN, VRF | no such module found in its documentation index | yes |
| Components and their history | yes, filled by its agent | yes; filled by our job, change log |
| Finding machines by itself | yes | no |
| Contracts, suppliers, budgets | yes | no |
| Source for provisioning | REST API; would need a rewrite of our integrations | in use: OpenTofu inventory, library, installation plans |

GLPI would add purchases, contracts and desktop inventory. It would not replace addresses and provisioning. For twelve devices it is a
second inventory to keep in step: not recommended.
