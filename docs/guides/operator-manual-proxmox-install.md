---
id: GUIDE-operator-manual-proxmox-install
title: "Install Proxmox by hand from the official stick: pve-rack and the P340"
summary: "Printable operator procedure: the official Proxmox VE 9.3-1 stick made on a Mac, the values to type for pve-rack and pve-k3s-01 to 03, and the first SSH access."
type: guide
status: current
importance: 4
created: 2027-01-01
updated: 2027-01-01
tags: [guide, proxmox, bare-metal, operator-procedure]
related: [GUIDE-proxmox-ve-automated-installation, GUIDE-operator-procedure-pve-rack, GUIDE-operator-procedure-p340-amt, GUIDE-operator-media-preparation-mac]
---

# Install Proxmox by hand from the official stick

**Ready to use.** One ordinary stick for all four machines. It holds no password and no key. Nothing is erased until you
press **Install** on the last screen. The installer's screens come from Proxmox's own guide; they have not been seen on
these machines yet, and no Mac command here was run on your Mac.

## Values to type

| Machine | Hostname (FQDN) | IP address | Gateway | DNS | Password in Phase |
|---|---|---|---|---|---|
| Beelink | `pve-rack.doku-lab.net` | `192.168.0.12/24` | `192.168.0.1` | `192.168.0.20` | `/hosts/pve-rack` |
| P340 no. 1 | `pve-k3s-01.doku-lab.net` | `192.168.0.17/24` | `192.168.0.1` | `192.168.0.20` | `/hosts/pve-k3s-01` |
| P340 no. 2 | `pve-k3s-02.doku-lab.net` | `192.168.0.18/24` | `192.168.0.1` | `192.168.0.20` | `/hosts/pve-k3s-02` |
| P340 no. 3 | `pve-k3s-03.doku-lab.net` | `192.168.0.19/24` | `192.168.0.1` | `192.168.0.20` | `/hosts/pve-k3s-03` |

Password: open Phase (`https://phase.doku-lab.net`), app `homelab-iac`, environment `development`, the path above, key
`PROXMOX_ROOT_PASSWORD`. 20 letters and digits, unique per machine. It is also your recovery access at the console.

## 1. Make the stick (Mac, once)

A stick of 2 GB or more. It will be erased. Unplug external backup disks first.

```sh
mkdir -p ~/doku-media && cd ~/doku-media
curl -fLO https://enterprise.proxmox.com/iso/proxmox-ve_9.3-1.iso
shasum -a 256 proxmox-ve_9.3-1.iso
```

It must print `cc4fc97b9ac3a5712ad5b665195753571923a18e11f5c2ebb113fdc29a50bd36`. If not, delete the file and start again.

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

- [ ] Display, USB keyboard, power, and one network cable in the **onboard** port. No other USB storage.
- [ ] **P340: fit only the NVMe meant for Proxmox.** The installer lists disks by name, size and model, so two identical
      drives could be confused. Fit the second one after the installation. Nothing needs it.
- [ ] BIOS: virtualization on (Intel VT-x and VT-d), and start again after a power cut. P340: **F1** opens the BIOS,
      **Power > After Power Loss > Power On**. Save.
- [ ] Secure Boot can stay as it is: Proxmox supports it since 8.1. If the stick is refused, note the message.

## 3. Install

1. Start from the stick. P340: **F12** at the logo. Beelink: watch for the key shown at power-on.
2. **Install Proxmox VE (Graphical)**. If the screen stays black, use **Terminal UI**.
3. Accept the licence.
4. **Target harddisk:** the one internal disk.
   - Beelink: the SATA SSD of about 256 GB. It holds the old `pve-infra`, emptied and out of the cluster since
     2026-12-30. Nothing on it is needed.
   - P340: the one NVMe fitted. If two are listed, stop, power off and remove the second.
   - Leave **Options** alone: the default is ext4. Never choose ZFS or RAID.
5. Country, time zone, and **the layout of the keyboard you are typing on**.
6. The password from Phase, twice, and your e-mail address.
7. Management interface: the onboard port, shown with a filled circle when its cable is connected. Then the values from
   the table.
8. **Summary: check the disk, ext4, the name and the address.** This is the last point where nothing is erased.
   **Install** erases that disk.
9. It copies for several minutes and restarts by itself. Take the stick out then. If it stays in, the installer's menu
   or its first screen comes back; it erases nothing unless you go through to **Install** again. Power off and remove it.

## 4. Give access (Mac, one minute)

On the machine's screen, log in as `root` and run:

```sh
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

On the Mac, with the machine's address. The first connection shows a fingerprint: answer `yes` only if it is the same.
Type the password from Phase.

```sh
ssh ubuntu@192.168.0.30 cat .ssh/authorized_keys | ssh root@192.168.0.12 'cat >> /root/.ssh/authorized_keys'
ssh root@192.168.0.12 'hostname -f; pveversion; lsblk -d -o NAME,SIZE,MODEL'
```

That adds the two public keys the workstation trusts: yours (`doku-lab-admin`) and the automation's. The second command
must answer without a password. The web interface is `https://<address>:8006`, user `root`, realm PAM.

## 5. Tell the lead

- [ ] The machine's name, and its fingerprint (the `SHA256:...` text).
- [ ] P340: ME firmware version and the exact **Manageability Type** text, if you read them
      ([phase B](operator-procedure-p340-amt.md)).

The lead then compares the fingerprint, limits root's SSH login to keys, reads the hardware over SSH and prepares the
NetBox update for review. Nothing joins the cluster. AMT comes later and is not needed.

## If something goes wrong

- **The installer shows an error:** photograph it. `Ctrl+Alt+F2` shows the details. Nothing else is affected.
- **No answer on the network:** log in at the console with the password from Phase. `ip a` shows the address and
  `cat /etc/network/interfaces` the port in use.
- **The old system starts on the Beelink:** unplug the network cable, shut it down, start from the stick again.

Source: [Proxmox VE Administration Guide, "Using the Proxmox VE Installer"](https://pve.proxmox.com/pve-docs/pve-admin-guide.html)
(read 2027-01-01); the checksum is Proxmox's published one (`https://enterprise.proxmox.com/iso/SHA256SUMS`).
