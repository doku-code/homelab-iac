---
title: 'Discovery and installation USB sticks: preparation on the Mac'
description: 'Preparing the discovery sticks and the per-machine installer stick from a Mac: what each stick holds, the commands, what is not ready yet.'
published: true
tags:
- guide
- current
- proxmox
- bare-metal
- usb
- operator-procedure
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2026-12-31T00:00:00.000Z'
---

# Discovery and installation USB sticks: preparation on the Mac

> **ID:** GUIDE-operator-media-preparation-mac · **Type:** guide · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [16b3bfdaa803](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/16b3bfdaa8035e4293b7de0e095c22eaca8359bf/docs/guides/operator-media-preparation-mac.md) · `docs/guides/operator-media-preparation-mac.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/operator-media-preparation-mac.md)
>
> **Related:** [Proxmox VE automated installation](/docs/guides/proxmox-ve-automated-installation) · [ThinkStation P340 Tiny: BIOS, Intel AMT and remote power](/docs/guides/operator-procedure-p340-amt) · [`pve-rack`: first physical installation](/docs/guides/operator-procedure-pve-rack)

Date: 2026-12-31. For the Beelink and the three P340 Tiny machines.

**Fallback only** ([ADR-036](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in)): use it when a
machine cannot start from the network. The normal path is [network provisioning](/docs/guides/network-provisioning).

State of this document:

- **Discovery sticks: ready now.** Exact commands below.
- **Installer stick: not ready.** No ISO for a physical machine exists. Only the pattern is given. The exact file name and checksum are given when the ISO exists.
- The discovery procedure was tested twice in a disposable VM, not yet from a physical stick. None of the Mac commands below has been run on your Mac.
- **open:** marks a question nobody has answered yet.

| Stick | Content | Reusable | Sensitive |
|---|---|---|---|
| A | Debian live system | Yes, for every machine | No |
| B, label `DOKUSTICK` | `collector.py` | Yes, for every machine | Only while `observation.json` is on it |
| Installer | Proxmox installer for one machine | No: overwrite after use | **Yes** |

---

## 1. Is one reusable discovery USB sufficient?

One **set** is sufficient for all machines: two sticks, A and B. One single stick is not.

- Stick A is the unmodified Debian image, written raw.
- Stick B holds the collector and receives the result.

Both must be in the machine at the same time, plus a USB keyboard. Do one machine at a time: each run writes the same file name on stick B.

## 2. Must the installation USB be generated separately for each machine?

Yes. Each installer ISO embeds the answer for one machine: its disk identity, its address, a hash of the root password and public SSH keys. The same physical stick can be used again after it is overwritten.

A stick made for another machine is expected to stop with an error, because the disk identity does not match. Do not rely on it: it has not been tested on hardware.

## 3. Is a combined discovery and installation workflow practical?

It is not offered: discovery must come first, and its result must be checked and reconciled with NetBox. The installer is generated from that result, so it cannot exist before it.

## 4. Required USB capacity

| Stick | Capacity |
|---|---|
| A | Larger than the Debian image. open: the image size is not recorded in the sources. Step 7.1 shows it |
| B | Any small stick |
| Installer | 4 GB or larger. The ISO is about 1.8 GB |

## 5. Required software on macOS

Nothing to install. The commands ship with macOS: `diskutil`, `dd`, `shasum`, `curl`, `ssh`, `scp`. Your SSH key for `ubuntu@192.168.0.30` must work.

---

## 6. Safe USB device selection

Do this **every time**, before each command that names a disk. `dd` and `eraseDisk` ask nothing. **With a wrong number, they destroy the content of that disk, and there is no undo.**

1. Without the stick:

   ```sh
   diskutil list external physical
   ```

2. Insert the stick, wait a few seconds, and run the same command again.
3. The stick is the entry that was not there before. Check its size and name.
4. Look at it once more, with its number in place of `N`:

   ```sh
   diskutil info /dev/diskN
   ```

   Stop if it says that the disk is internal, or if the size is wrong.
5. The number can change each time you insert a stick. Never reuse the number from last time.

Disconnect external backup disks first. They appear in the same list.

In all commands below, replace `diskN` with the disk you identified. `/dev/rdiskN` is the same disk, accessed raw and faster.

---

## 7. Discovery sticks: exact commands (ready now)

### 7.1 Stick A: get and check the Debian image

```sh
mkdir -p ~/doku-media
cd ~/doku-media
curl -fLO https://cdimage.debian.org/debian-cd/13.8.0-live/amd64/iso-hybrid/debian-live-13.8.0-amd64-standard.iso
ls -l debian-live-13.8.0-amd64-standard.iso
shasum -a 256 debian-live-13.8.0-amd64-standard.iso
```

The checksum must be exactly:

```
fc9822eea307a45ad3ff0ab4649c977658710c681cadbf2ae5efef4347c67394
```

- If it differs, delete the file and download it again. Do not use it.
- If the download is not found, Debian has moved the image to `https://cdimage.debian.org/cdimage/archive/`. Use the same version and the same checksum.
- `ls -l` shows the size in bytes. The stick must be larger.

### 7.2 Stick A: write it

This erases the stick. Identify it first (section 6).

```sh
cd ~/doku-media
diskutil unmountDisk /dev/diskN
sudo dd if=debian-live-13.8.0-amd64-standard.iso of=/dev/rdiskN bs=4m
```

`sudo` asks for your Mac password. `dd` shows nothing until it ends.

Read the stick back and compare it with the same checksum:

```sh
sudo dd if=/dev/rdiskN bs=4m | head -c $(stat -f %z debian-live-13.8.0-amd64-standard.iso) | shasum -a 256
diskutil eject /dev/diskN
```

If macOS says that it cannot read the disk, choose **Eject** or **Ignore**, never **Initialize**. Label the stick "A: Debian live".

### 7.3 Stick B: format it and add the collector

This erases the stick. Identify it first (section 6).

```sh
diskutil eraseDisk FAT32 DOKUSTICK MBRFormat /dev/diskN
ssh ubuntu@192.168.0.30 'git -C repos/homelab-iac show d958a7f1:tools/doku_proxmox_bootstrap/src/doku_proxmox_bootstrap/collector.py' > /Volumes/DOKUSTICK/collector.py
shasum -a 256 /Volumes/DOKUSTICK/collector.py
```

The checksum must be exactly:

```
2e36a4903f4dedc925938d869648bcd11db2ea85985ea2f47acb51afaa46bed6
```

If it differs, do not use the stick. Run the `ssh` line again. Then:

```sh
diskutil eject /dev/diskN
```

Label the stick "B: DOKUSTICK". The volume label must stay `DOKUSTICK`: the discovery finds the stick by it.

### 7.4 After each discovery: copy the result

What to type at the machine is in [the live-stick route](/docs/guides/proxmox-ve-automated-installation#the-live-stick-route-proven-on-a-vm). Back at the Mac, insert stick B. The example is for `pve-k3s-01`; use the name of the machine you discovered.

1. See what is already there:

   ```sh
   ssh ubuntu@192.168.0.30 'ls -l repos/homelab-iac/.local/proxmox-install/pve-k3s-01/'
   ```

   - The directory does not exist: create it.

     ```sh
     ssh ubuntu@192.168.0.30 'mkdir -p -m 700 repos/homelab-iac/.local/proxmox-install/pve-k3s-01'
     ```

   - An `observation.json` is already there: check the name, then ask the lead. `scp` would overwrite it without asking.
2. Copy it:

   ```sh
   scp /Volumes/DOKUSTICK/observation.json ubuntu@192.168.0.30:repos/homelab-iac/.local/proxmox-install/pve-k3s-01/
   ```

3. Tell the lead, and wait until the lead confirms that the file is good.
4. Delete it from the stick and eject the stick:

   ```sh
   rm /Volumes/DOKUSTICK/observation.json
   diskutil eject DOKUSTICK
   ```

For the Beelink the name is `pve-rack`, and its directory exists already: `scp /Volumes/DOKUSTICK/observation.json ubuntu@192.168.0.30:repos/homelab-iac/.local/proxmox-install/pve-rack/`

---

## 8. Artifact retrieval from agent-compute-01

| Artifact | How | Ready |
|---|---|---|
| `collector.py` | `ssh` command in 7.3 | Yes |
| Debian live image | From Debian, not from `agent-compute-01` | Yes |
| Installer ISO | `scp` pattern in 10 | No |

## 9. Artifact integrity verification

- Always compare the full SHA-256, not only the first characters.
- Debian image and collector: against the values in this document.
- Installer ISO: against the value the lead gives with the ISO. The lead reads it from the ISO's `manifest.json`.
- After writing an image, read the stick back as in 7.2.

---

## 10. Installer stick: pattern only (not ready)

**Do not run this yet.** The exact file name and checksum are given when the ISO exists. You also need the authorized plan for this machine. Replace `DEVICE` with the machine's name and `diskN` with the disk identified in section 6.

```sh
mkdir -p -m 700 ~/doku-installer
cd ~/doku-installer
scp ubuntu@192.168.0.30:repos/homelab-iac/.local/proxmox-install/DEVICE/DEVICE-installer.iso .
shasum -a 256 DEVICE-installer.iso
diskutil unmountDisk /dev/diskN
sudo dd if=DEVICE-installer.iso of=/dev/rdiskN bs=4m
sudo dd if=/dev/rdiskN bs=4m | head -c $(stat -f %z DEVICE-installer.iso) | shasum -a 256
diskutil eject /dev/diskN
rm DEVICE-installer.iso
```

Go past `shasum` only if the checksum is the one the lead gave you. Run `rm` only after the second checksum matches too.

Label the stick with the machine's name and "ERASES DISK".

## 11. Handling media with sensitive provisioning information

The installer ISO contains the machine's disk identity and address, a hash of the root password, and public SSH keys. It never contains a private key or a plaintext password. Someone with the hash can still try to guess the password.

- Keep the ISO only in the device's directory on `agent-compute-01`, briefly on the Mac, and on the stick.
- Do not put it in a synced folder, on a share, in a chat or on a work package.
- Keep the stick with you until it is overwritten.
- **Never leave it in a machine, and never start another machine from it.** It installs without asking.
- `observation.json` holds serial numbers and MAC addresses. Do not post it anywhere.

## 12. Secure disposal or reuse

**Installer stick.** Overwrite it once the installation is accepted or the plan has expired. Formatting alone leaves the data readable. Identify the stick again (section 6), then:

```sh
diskutil unmountDisk /dev/diskN
sudo dd if=/dev/zero of=/dev/rdiskN bs=4m
diskutil eraseDisk FAT32 EMPTY MBRFormat /dev/diskN
diskutil eject /dev/diskN
```

`dd` ends with an error saying that the end of the device is reached. That is expected here. It can take long on a large stick. After this, the stick can hold the next installer.

If a stick with an installer is lost, tell the lead. The root password must then be treated as exposed.

**Stick A.** Keep and reuse it. It holds nothing private.

**Stick B.** Keep and reuse it. Check that no `observation.json` is on it. Before you give it away, overwrite it as above: `rm` does not erase the data itself.

**The Mac.** Check that `~/doku-installer` is empty.

---

## What to do now

1. Prepare stick A (7.1, 7.2).
2. Prepare stick B (7.3).
3. Go to phases A, B and C of the machine's procedure.

## Not verified

1. Every Mac command here: written from the brief and the tooling's guide, not run on your Mac.
2. Whether the P340 or the Beelink starts from stick A, with or without Secure Boot.
3. The size of the Debian image.
4. The size and name of an installer ISO for a physical machine. The name pattern comes from the guide, the size from the VM build.

Sources: `docs/guides/proxmox-ve-automated-installation.md` and `services/proxmox-install/settings.yaml` in homelab-iac, and the brief for this document. The advice on the macOS "cannot read the disk" message, on reading a stick back, and on overwriting before reuse is general practice, not taken from those sources.
