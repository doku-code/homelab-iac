---
title: 'Beelink mini PC (`pve-rack`, former `pve-infra`): operator procedure, phases A to M'
description: The operator's procedure for the Beelink mini PC reinstalled as the standalone pve-rack (the former pve-infra), phases A to M, G to J not applicable.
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

# Beelink mini PC (`pve-rack`, former `pve-infra`): operator procedure, phases A to M

> **ID:** GUIDE-operator-procedure-pve-rack · **Type:** guide · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [67de3f7e743b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/67de3f7e743be06171779c541c014a270453f694/docs/guides/operator-procedure-pve-rack.md) · `docs/guides/operator-procedure-pve-rack.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/operator-procedure-pve-rack.md)
>
> **Related:** [Proxmox VE automated installation](/docs/guides/proxmox-ve-automated-installation) · [ThinkStation P340 Tiny with Intel AMT: operator procedure, phases A to M](/docs/guides/operator-procedure-p340-amt) · [Discovery and installation USB sticks: preparation on the Mac](/docs/guides/operator-media-preparation-mac)

Date: 2026-12-31. This machine is installed first, as a standalone host, without AMT.

Status: the machine left the cluster on 2026-12-30 and is powered off. This document authorizes no firmware change, power operation, disk wipe, installation or cluster join. Each needs your explicit authorization, each time.

**The name is `pve-rack`** (your decision of 2026-12-31, evening): same physical machine and same NetBox device as the former `pve-infra`, standalone permanently, 16 GiB kept. NetBox still names the device `pve-infra` until it is renamed through the lifecycle (#1104); this changes nothing in the steps below. The rename waits for this machine's hardware observation: the lead makes the rename's plan (`make netbox-repurpose`) from the file of phase C, so only after you have booted discovery on the machine and the lead has checked that file.

How to read it:

- **(to validate on our hardware)** means: not yet seen on this machine.
- **open:** marks a question nobody has answered yet.
- **\[S..\]** points to the source list at the end.
- "The lead" is the coordinating agent session on `agent-compute-01`.

**To install now, use [Install Proxmox VE by hand from the official ISO](/docs/guides/operator-manual-proxmox-install)** (2027-01-01). It replaces phases C, E, F and K below for the
first installation: the address is 192.168.0.12, the password is in Phase, and nothing on the old SSD is still needed
(evacuated and removed from the cluster on 2026-12-30, #1100).

**Keep its network cable out until the new installer's first screen shows.** Its old system was a member of the production
cluster and was removed from it: it must never start on the cluster's network again.

## Overview

| Phase | What | Can you do it now? | Basis |
|---|---|---|---|
| A | Offline physical inspection | **Yes, now** | Our inventory; to validate on our hardware |
| B | BIOS and firmware assessment | **Yes, now** (look only) | No maker's document in the sources; to validate on our hardware |
| C | Bootable hardware discovery | **Yes, now** | Tested twice in a disposable VM; not yet from a physical USB stick |
| D | NetBox asset reconciliation | After engineering: two library versions are merged and being released (no credential needed, #1178) | Our tooling; not yet run for a physical machine |
| E | Network address reservation | After engineering: same as D | Our tooling |
| F | Phase credential preparation | After engineering: same as D | Our tooling |
| G | MEBx and AMT activation | Not applicable: no AMT expected | Processor without vPro |
| H | Management network connection | Not applicable for AMT. Ordinary cabling is in phase K | |
| I | TLS configuration for AMT | Not applicable | |
| J | Remote management validation | Not applicable. Display and keyboard at the machine, then SSH | |
| K | Automated Proxmox installation | After engineering: no installer for a physical machine can be produced yet. Then needs your authorization | ISO generator tested in a VM; a complete installation succeeded in a disposable VM on 2026-12-31 (two refusals proven, 32 checks); not yet on hardware |
| L | Post-installation configuration | After engineering: not implemented for this machine | Nothing to verify yet |
| M | Optional cluster membership | Needs your authorization: separate operation, never automatic | Not covered by the sources |

**What to do today:** prepare the two discovery sticks ([the stick preparation on the Mac](/docs/guides/operator-media-preparation-mac)), then do A, B and C. Stop there.

---

## A. Offline physical inspection

**You can do this now.** Power off, power cord out, no network cable.

1. Check that this is the right machine. The inventory describes a Beelink Mini S (the firmware calls it `AZW MINI S`) with an Intel Celeron N5095A.
2. Do not copy the serial number, UUID or MAC address. Phase C collects them. Use the label only for comparing.
3. Find the network port. The inventory lists one: Realtek RTL8111, 1 GbE. There is also Wi-Fi, which is not used.
4. Expect 16 GB of memory and one 256 GB SATA SSD in M.2 format, no NVMe. You do not need to open the machine: phase C reads both.
5. Remove every USB storage device.

Report to the lead: anything damaged, missing or added.

---

## B. BIOS and firmware assessment

**You can do this now.** Look only: change nothing, and leave without saving. Keep the network cable unplugged. Connect a display, a USB keyboard and power.

1. Open the firmware setup.
   - open: which key opens it, and which key opens the one-time boot menu? The sources do not say for this machine. Look for a prompt at power-on and note both keys.
2. You do not need to copy the BIOS version or date: phase C reads them. (to validate on our hardware)
3. Look for a boot order menu and a Secure Boot setting. Note what they show. Do not change them. (to validate on our hardware)
4. Look for a menu that names Intel AMT or MEBx. None is expected: the Celeron N5095A has no vPro. **If you find one, stop and tell the lead.** (to validate on our hardware)
5. Leave without saving.

Do not start the old system on the SSD. It is the former cluster node, and the network cable stays out until phase K.

---

## C. Bootable hardware discovery

**You can do this now.** It needs no network and no credentials. The collector only reads. In both VM test runs it wrote nothing to the target disks. Those disks were prepared to look like an old Proxmox disk, which is what this machine holds.

Prepare sticks A and B first: [the stick preparation on the Mac](/docs/guides/operator-media-preparation-mac).

1. Check that the network cable is unplugged.
2. Insert stick A (Debian live) and stick B (`DOKUSTICK`).
3. Power on, open the one-time boot menu and choose stick A. (to validate on our hardware)
   - If the old Proxmox system starts instead, shut it down and try again.
4. In the menu, choose the first entry, `Live system (amd64)`. Add no boot parameter. It logs in by itself. (to validate on our hardware)
5. At the shell, type exactly:

   ```sh
   sudo mount -o uid=$(id -u),gid=$(id -g) LABEL=DOKUSTICK /mnt
   sudo python3 -I -B /mnt/collector.py > /mnt/observation.json; echo collector exit $?
   sync; sudo umount /mnt
   sudo poweroff
   ```

   - Expect `collector exit 0`. With any other number, note the message and continue with the last two lines.
   - If `mount` fails, stop: do not run the second line.
   - If the power-off asks you to remove the medium and press Enter, press Enter.
6. Remove both sticks.
7. Insert stick B in the Mac and copy the result (the directory exists already):

   ```sh
   scp /Volumes/DOKUSTICK/observation.json ubuntu@192.168.0.30:repos/homelab-iac/.local/proxmox-install/pve-rack/
   ```

   `scp` overwrites without asking. Do not use the stick for another machine before step 9: the next run writes the same file name.
8. Tell the lead. The lead checks the file with `make proxmox-install-check-observation PROXMOX_DEVICE=pve-rack`.
9. After the lead confirms, delete the file from stick B. It holds serial numbers and MAC addresses.

Know this:

- On some machines, booting the stick changes the firmware's boot order. (to validate on our hardware)
- An installation plan is accepted for 7 days after the observation. **Expect to repeat phase C shortly before phase K.**
- **If the discovery shows a management engine, stop and tell the lead.** Do not enter MEBx and do not activate anything.
  - You do not have to judge this: the lead reads it in the observation. Linux seeing an Intel ME device is common on Intel machines and is not AMT; only a provisioned or provisionable AMT would change the plan.
- open: will this firmware start the Debian image if Secure Boot is on? If it refuses, stop and report the message.
- open: which keyboard layout does the live system use? The sources do not say. Check `$`, `(`, `/` and `>` on screen before you press Enter.

---

## D. NetBox asset reconciliation

**After engineering:** needs two library versions that are merged and being released (no credential needed, #1178).

1. The tooling compares the observation with the NetBox device. It fills empty fields, reports conflicts and never deletes.
2. NetBox already holds the old node, with its hardware and serial number. Compare the end of the serial number the lead shows you with the label.
3. Decide on each conflict the lead reports.

- NetBox has this machine as `offline` under its old name. The lead moves the same device to `pve-rack` and to `staged` through the reviewed lifecycle change (#1104); no second device is created.

---

## E. Network address reservation

**After engineering:** same dependency as D.

1. The lead reserves one static address in NetBox, free and outside the DHCP range. There is no AMT address.
2. The installer binds to the onboard network card by its MAC address, read in phase C.

- Proposed: it keeps 192.168.0.12 (free in NetBox and DNS, nothing answers). One thing to settle first: the NAS still exports two media shares to that address; details on #1108.

---

## F. Phase credential preparation

**After engineering:** same dependency as D.

1. The tooling creates the Proxmox root password in Phase. You do not invent it.
2. You need it only at the console and in the web interface. Read it from Phase at that moment. Never type it into a chat, a work package or a document.
   - open: what is the exact command to read it? The lead gives it when it exists.
3. Only its hash goes into the installer. SSH uses keys.

There is no AMT or MEBx password.

---

## G to J. Intel AMT activation, connection, TLS, remote validation

**Not applicable: no AMT expected. If the discovery shows a management engine, stop and tell the lead.**

A processor must be vPro eligible for AMT \[S11\]; this one is not. In place of AMT:

| Need | On this machine |
|---|---|
| Remote screen (KVM) | None. Display and keyboard at the machine |
| Serial console | None planned |
| Remote power control | None. The power button. While the system runs: SSH |
| Boot-device selection | One-time boot menu at the machine |
| Recovery when the system does not start | A person at the machine, with display and keyboard |

---

## K. Automated Proxmox installation

**After engineering**, then **needs your authorization.** No ISO for a physical machine can be produced yet. A complete installation succeeded in a disposable VM on 2026-12-31; none on hardware yet.

### Before

1. Repeat phase C if the observation is older than 7 days or any part changed.
2. The lead confirms in writing that nothing on the old SSD is still needed. The installation erases it.
3. The lead prepares the plan. Read it: machine, target disk, existing data on the target, network, release. The old Proxmox volumes appear as existing data, and each must be approved for destruction.
4. Authorize the plan by its digest. The authorization covers that digest only. Any change gives a new digest and needs a new authorization.
5. Write the installer stick for **this** machine: [the stick preparation on the Mac](/docs/guides/operator-media-preparation-mac).

The settings pin Proxmox VE 9.3-1; a standalone host may run any supported release.

- open: will this firmware start the generated ISO if Secure Boot is on?

### At the machine

**This stick starts an automatic installation that erases the target disk. It asks nothing.**

6. Connect display, keyboard, network cable and power. Remove every other USB storage device.
7. Compare the name on the stick with the machine.
8. Insert the stick, power on, and choose it in the one-time boot menu. (to validate on our hardware)
9. Do not type anything. The machine powers off when it is finished. (to validate on our hardware)
10. Remove the stick **before** you power on again. Otherwise the installer could start again.
11. Power on. The login screen shows the SSH host key fingerprints. Read them to the lead, who compares them before the first connection. (to validate on our hardware)
12. Erase the stick once the lead accepts the installation.

### If it does not finish

- **The screen shows an error and the machine stays on.** Expected when the disk or the card does not match the plan. Photograph the error. Power off, remove the stick, tell the lead.
- **The old Proxmox system starts.** The stick was not chosen. Shut it down and use the boot menu again.
- **You do not know whether the disk was written.** Assume it was. Repeat phase C; the lead makes a new plan, which needs a new authorization.

---

## L. Post-installation configuration

**After engineering:** the Ansible configuration for this machine is not implemented.

What the installer's first start does by itself (written, not yet proven by a complete installation):

- It shows the host key fingerprints on the login screen.
- It writes a read-only report on the machine.
- It limits root's SSH login to keys. The password still works at the console and in the web interface.
- It joins no cluster and sends nothing.

1. The lead verifies over SSH: release, name, address, disk, and that the host is standalone.
2. Restart it once without display and keyboard, and check that SSH answers. There is no remote console if it does not. (to validate on our hardware)

---

## M. Optional cluster membership

**Needs your authorization.** The machine is installed standalone. Joining is a separate approved operation, never automatic.

- Settled: `pve-rack` never joins the cluster (your decision of 2026-12-31). This phase does not apply to it.
- Nothing to do here.

---

## Not verified

1. The name, the address, and the cluster question (open items above).
2. The firmware keys, the boot menu and the Secure Boot state.
3. Whether the machine starts from either stick.
4. Whether the collector run from a physical stick behaves as in the VM. There, the live system was a CD-ROM and the small stick a SCSI disk.
5. A complete automated installation, on any machine.
6. That the machine still matches the inventory.

## Sources

- **S11** \[official\] Intel, How Do I Know If the Processor Is Eligible for vPro: https://www.intel.com/content/www/us/en/support/articles/000059876/processors.html
- That the N5095A has no vPro comes from the brief for this document, not from a source read for it.
- Hardware: `docs/investigations/new-proxmox-cluster-inventory.md` and `services/netbox/inventory.yaml` in homelab-iac. The older inventory says 8 GB of memory; the newer one says 16 GB, used here.
- Discovery, plan and installer: `docs/guides/proxmox-ve-automated-installation.md` and `services/proxmox-install/settings.yaml`.
