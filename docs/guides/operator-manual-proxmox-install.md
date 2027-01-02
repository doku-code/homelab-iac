---
title: Install Proxmox VE by hand from the official ISO
description: 'Printable, reusable operator procedure: the official Proxmox VE 9.3-1 ISO on a Ventoy stick or its own stick, the installer''s answers, and two named SSH keys with their fingerprints checked. Real values are in a private sheet.'
published: true
tags:
- guide
- current
- proxmox
- bare-metal
- operator-procedure
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2027-01-01T00:00:00.000Z'
---

# Install Proxmox VE by hand from the official ISO

> **ID:** GUIDE-operator-manual-proxmox-install · **Type:** guide · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [16b3bfdaa803](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/16b3bfdaa8035e4293b7de0e095c22eaca8359bf/docs/guides/operator-manual-proxmox-install.md) · `docs/guides/operator-manual-proxmox-install.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/operator-manual-proxmox-install.md)
>
> **Related:** [Proxmox VE automated installation](/docs/guides/proxmox-ve-automated-installation) · [`pve-rack`: first physical installation](/docs/guides/operator-procedure-pve-rack) · [ThinkStation P340 Tiny: BIOS, Intel AMT and remote power](/docs/guides/operator-procedure-p340-amt) · [Discovery and installation USB sticks: preparation on the Mac](/docs/guides/operator-media-preparation-mac)

**Fallback.** The normal path is [network provisioning](/docs/guides/network-provisioning).

One ordinary stick for every machine. It holds no password and no key. Nothing is erased until you
press **Install** on the last screen. The installer's screens come from Proxmox's own guide; they have not been seen on
our machines yet, and no Mac command here was run on a Mac.

## Values to type

The real values are not in this guide: they are in the operator's **private sheet**, made for each installation from the
inventory. The examples below are synthetic.

| Value | Example |
|---|---|
| `<FQDN>` | `host-01.example.net` |
| `<ADDRESS>` with its prefix | `192.0.2.12/24` |
| `<GATEWAY>`, `<DNS>` | `192.0.2.1`, `192.0.2.53` |
| `<PASSWORD PATH>` in the secret store, key `PROXMOX_ROOT_PASSWORD` | `/hosts/host-01` |
| Two public SSH keys, yours and the automation's, and their fingerprints | `ssh-ed25519 AAAA... operator`, `SHA256:...` |

The password is unique per machine. It is also your recovery access at the console.

## 1. Prepare the stick (Mac, once)

Download the ISO and check it:

```sh
mkdir -p ~/doku-media && cd ~/doku-media
curl -fLO https://enterprise.proxmox.com/iso/proxmox-ve_9.3-1.iso
shasum -a 256 proxmox-ve_9.3-1.iso
```

It must print `cc4fc97b9ac3a5712ad5b665195753571923a18e11f5c2ebb113fdc29a50bd36`. If not, delete the file and start again.
Then take A or B.

### A. An existing Ventoy stick (nothing on it is erased)

**Not tested by us with 9.3-1.** Copy the file, never write an image to this stick:

```sh
cp proxmox-ve_9.3-1.iso /Volumes/Ventoy/
shasum -a 256 /Volumes/Ventoy/proxmox-ve_9.3-1.iso      # the same checksum
diskutil eject /Volumes/Ventoy
```

- In Ventoy's menu choose the ISO, then **Boot in normal mode**. Not **grub2 mode**: with Proxmox VE 9.0 it left a
  Ventoy setting (`rdinit=/vtoy/vtoy`) in the installed system, which then did not start
  ([report](https://forum.proxmox.com/posts/862604/)).
- With Secure Boot on, Ventoy may ask once per machine to enrol its key. If you do not want that, use B.
- The installer may list the Ventoy stick itself as a disk. Never choose it.
- If it does not start or shows an error, use B. Nothing was erased.

### B. A stick of its own (it is erased)

2 GB or more. **Never use these commands on a Ventoy stick.** Unplug the Ventoy stick and external backup disks first.

```sh
diskutil list external physical      # before inserting the stick
diskutil list external physical      # after: the new entry is the stick
diskutil info /dev/diskN             # check size and name; stop if it says Internal
```

Replace `N` with that number, and check it again: `dd` asks nothing.

```sh
diskutil unmountDisk /dev/diskN
sudo dd if=proxmox-ve_9.3-1.iso of=/dev/rdiskN bs=4m
sudo dd if=/dev/rdiskN bs=4m | head -c 1808074752 | shasum -a 256
diskutil eject /dev/diskN
```

The second checksum must be the same. If macOS says it cannot read the disk, choose **Eject**, never **Initialize**.

## 2. Prepare the machine

- [ ] Display, USB keyboard and power. No other USB storage.
- [ ] **A machine that was a cluster member before: keep its network cable out** until the new installer's first screen
      shows. Its old system must never start on the cluster's network. Any other machine: one cable in the **onboard**
      port now.
- [ ] **Two identical NVMe (P340): fit only the NVMe meant for Proxmox.** The installer lists disks by name, size and model, so two identical
      drives could be confused. Fit the second one after the installation. Nothing needs it.
- [ ] BIOS: virtualization on (Intel VT-x and VT-d), and start again after a power cut. P340: **F1** opens the BIOS,
      **Power > After Power Loss > Power On**. Save.
- [ ] Secure Boot can stay as it is: Proxmox supports it since 8.1. If the stick is refused, note the message.

## 3. Install

1. Start from the stick. P340: **F12** at the logo. Other machines: watch for the key shown at power-on.
2. **Install Proxmox VE (Graphical)**. If the screen stays black, use **Terminal UI**.
3. The licence screen: the new installer is running. Connect the cable to the onboard port if it is still out. Accept.
4. **Target harddisk:** the one internal disk the private sheet names, by type, size and model.
   - Never the stick. If two internal disks could be meant, stop, power off and remove the other one.
   - Leave **Options** alone: the default is ext4. Never choose ZFS or RAID.
5. Country, time zone, and **the layout of the keyboard you are typing on**.
6. The password from Phase, twice, and your e-mail address.
7. Management interface: the onboard port, shown with a filled circle when its cable is connected. Then the values from
   the private sheet. Type them: a card connected late shows no suggestion.
8. **Summary: check the disk, ext4, the name and the address.** This is the last point where nothing is erased.
   **Install** erases that disk.
9. It copies for several minutes and restarts by itself. Take the stick out then. If it stays in, the installer's menu
   or its first screen comes back; it erases nothing unless you go through to **Install** again. Power off and remove it.

## 4. Give access (Mac, one minute)

On the machine's screen, log in as `root` and run:

```sh
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

On the Mac, with the machine's address and the two public keys of the private sheet. The first connection shows a
fingerprint: answer `yes` only if it is the same. Type the password.

```sh
ssh root@<ADDRESS> 'f=/root/.ssh/authorized_keys; while read -r type key name; do
  [ "$type" = ssh-ed25519 ] || continue
  grep -qF "$key" "$f" 2>/dev/null || echo "$type $key $name" >> "$f"; done; ssh-keygen -lf "$f"' <<'KEYS'
<PUBLIC KEY OF THE OPERATOR>
<PUBLIC KEY OF THE AUTOMATION>
KEYS
```

It adds only these two keys, once each, and prints the fingerprints of all keys in the file. Compare the two with the
sheet. The machine's own `root@<name>` key may be listed too; any other key does not belong there. Then, without a
password:

```sh
ssh root@<ADDRESS> 'hostname -f; pveversion; lsblk -d -o NAME,SIZE,MODEL; grep -l vtoy /proc/cmdline /etc/default/grub /boot/grub/grub.cfg'
```

If the last part names a file, Ventoy left its setting behind: tell the lead before the next restart. The web interface
is `https://<ADDRESS>:8006`, user `root`, realm PAM.

## 5. Tell the lead

- [ ] The machine's name, and its fingerprint (the `SHA256:...` text).
- [ ] P340: ME firmware version and the exact **Manageability Type** text, if you read them
      ([the P340's page](/docs/guides/operator-procedure-p340-amt#good-to-know)).

The lead then compares the fingerprint, limits root's SSH login to keys, reads the hardware over SSH and prepares the
NetBox update for review. Nothing joins the cluster. AMT comes later and is not needed.

## If something goes wrong

- **The installer shows an error:** photograph it. `Ctrl+Alt+F2` shows the details. Nothing else is affected.
- **No answer on the network:** log in at the console with the password from Phase. `ip a` shows the address and
  `cat /etc/network/interfaces` the port in use.
- **The machine's old system starts:** keep or pull the network cable out, shut it down, start from the stick again.

Source: [Proxmox VE Administration Guide, "Using the Proxmox VE Installer"](https://pve.proxmox.com/pve-docs/pve-admin-guide.html)
(read 2027-01-01); the checksum is Proxmox's published one (`https://enterprise.proxmox.com/iso/SHA256SUMS`).
