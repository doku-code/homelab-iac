---
title: 'Single provisioning stick: feasibility of one USB medium for discovery and the Proxmox VE installation'
description: 'One GPT stick for discovery and the unmodified installer: the ISO in its initial RAM disk (--pxe, GRUB newc:), the answer from a partition, a one-time GRUB flag (#1234, #1236).'
published: true
tags:
- investigation
- current
- proxmox
- installation
- provisioning
- usb
- secure-boot
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2026-12-31T00:00:00.000Z'
---

# Single provisioning stick: feasibility of one USB medium for discovery and the Proxmox VE installation

> **ID:** INV-single-provisioning-stick-feasibility-of-one-usb-medium-for · **Type:** investigation · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [4e36ec7f7daf](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/4e36ec7f7dafe28592a02eeaf5c67f47825b7496/docs/investigations/single-provisioning-stick-feasibility-of-one-usb-medium-for.md) · `docs/investigations/single-provisioning-stick-feasibility-of-one-usb-medium-for.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/single-provisioning-stick-feasibility-of-one-usb-medium-for.md)
>
> **Related:** [Proxmox VE 9.3: automated installation (pins and the behaviour the generator relies on)](/docs/reference/external/proxmox-ve-9-3-automated-installation) · [Proxmox VE automated installation](/docs/guides/proxmox-ve-automated-installation)

The assessment of OpenProject #1234, read on 2026-12-31, as the source of #1236's design. Scope: Proxmox VE 9.3
(`proxmox-ve_9.3-1.iso`), `proxmox-auto-install-assistant` 9.2.14, Debian 13 as the live system, UEFI machines.
**Nothing was booted when it was written.** The first VM run (#1236 increment 1, `make
proxmox-install-validate-single-stick`) proves or refutes experiments 1 and 2; its result is recorded on the work
package, not here.

Labels: **\[verified in source\]** read in source code or in a file shipped on the ISO; **\[documented\]** stated by
official documentation or by a developer on the project's list; **\[assumption\]** reasoned, not confirmed (community
reports only support one); **\[limitation\]** a limit or risk to design around.

## Question

Can one USB stick carry the live discovery system and the official Proxmox VE installer, start the installer only
once after an approved plan, and keep every signature check, without forking the installer?

## Method

Reading only: the installer's source (`pve-installer` at commit `9868a860f802a8ed0c861b7d70e7a82e849b009f`, "bump
version to 9.2.14"; `proxmox-installer-types` 0.3.1 at `8600067cb86b592f213c15a90636186a202812c3`), the files of the
pinned ISO (SHA-256 `cc4fc97b9ac3a5712ad5b665195753571923a18e11f5c2ebb113fdc29a50bd36`, extracted, not run), Debian's
GRUB 2.12-9+deb13u4 and shim 16.1 sources, Linux v7.0, and the official documentation (sources below). The worker
re-read `Install.pm` and the assistant's `main.rs` at the same commit for the points marked so.

## Verdict

Feasible without a fork, by one route: the installer is not left to search for its medium. GRUB gives it the prepared
ISO as the file `/proxmox.iso` inside the initial RAM disk, which is Proxmox's own network-boot mechanism
(`prepare-iso --pxe`), fed from a partition. Both sides support it in their code; the combination is an \[assumption\]
until experiment 1 passes. The obvious layout, the prepared ISO written into one partition of a GPT stick, does not work.

## Findings

### A. The assistant and `prepare-iso`

- Options \[verified in source: `main.rs`\]: `--fetch-from iso|http|partition` (required); `--answer-file` (mode iso);
  `--url`, `--cert-fingerprint` (mode http); `--answer-auth-token`; `--partition-label` (mode partition, default
  `proxmox-ais`); `--on-first-boot` (at most 1 MiB); `--vlan-id` (9.3-1 and newer); `--pxe`, `--pxe-loader ipxe`;
  `--output`, `--tmp`.
- It adds files to the ISO root and changes nothing else: `/auto-installer-mode.toml` always, `/answer.toml` and
  `/proxmox-first-boot` when asked; it keeps the boot images and the volume UUID \[verified in source\].
- It does not edit the boot menu: the shipped `/boot/grub/grub.cfg` already starts the automated installer after 10
  seconds when `auto-installer-mode.toml` is present \[verified in source: ISO\].
- `--pxe` works with every fetch mode; it recompresses the initrd from zstd to gzip and removes `/boot` from the ISO
  \[verified in source\]. With `--pxe`, `--output` must be an existing directory; the ISO is written there as
  `<input stem>-auto-from-partition.iso` beside `vmlinuz` and `initrd.img` (worker, `main.rs`). `inspect-iso` prints
  `Fetch mode:    partition`, and a `Partition label:` line only for a label other than the default (worker).
- **Limitation: the official `inspect-iso` (9.2.14) cannot read back the official `--pxe` output** \[observed: run 1 of
  #1236, 2027-01-01, comments 5245 and 5246\]. `--pxe` removes `/boot`, but the El Torito catalogue still names its
  boot image, now past the end of the shortened image. xorriso 1.5.6 then reports `SORRY : Read start address … larger
  than number of readable blocks …` and exits 32. It has extracted the file all the same, yet `inspect-iso` takes any
  non-zero exit as an error. Read with `xorriso -return_with FAILURE 32 -osirrox on -indev pve.iso -extract …`, the
  same read exits 0 and restores `/auto-installer-mode.toml`, `/proxmox-first-boot` and `/.disk/info`; a file that
  is not in the image still exits 5. The release stage therefore proves the image itself with that one tolerant call:
  - the fetch mode `partition` with the default label and no HTTP setting;
  - product `pve` and the pinned release from `/.disk/info` (the cd builder's `KEY='value'` lines, as the assistant
    reads them);
  - the planned first-boot script by digest;
  - no `/answer.toml`;
  - no SORRY in xorriso's log other than that one.

  `inspect-iso` stays in use for the per-host ISO of the two-stick path, which keeps `/boot`. The offline tests fake
  the assistant, so they could not show this.

### B. Answer from a partition

- The installer looks for a filesystem label (not a GPT partition name) under `/dev/disk/by-label/`, as given, then
  upper, then lower case; it mounts it read-only and reads `answer.toml` from its root \[verified in source:
  `partition.rs`\].
- FAT32 is the safe choice (`vfat` is built into the installer kernel, ext4 too); FAT labels hold 11 characters and
  `proxmox-ais` is exactly 11 \[verified in source; limitation\].
- Missing partition or file: one attempt, no retry, no fallback. The message is `Could not find any answer file!`, then
  a shell ("Installation aborted - unable to continue (type exit or CTRL-D to reboot)"). No disk has been written then
  \[verified in source: fetch-answer, `unconfigured.sh`\].
- With the ISO written over the whole stick, the installer mounts the whole disk and Linux refuses to mount one of its
  partitions \[verified in source: `block/bdev.c`\]; that the installer fails for this reason is an \[assumption\]. With the
  ISO in RAM nothing claims the stick, so the answer partition can be on it \[assumption; experiment 2\].

### C. Answer over HTTP (not used by the stick)

A JSON `POST` with the machine's DMI and network interfaces, no disks; URL from the ISO, DHCP option 250 or DNS TXT; a
SHA-256 certificate fingerprint instead of certificate validation, no client certificate; one attempt of 60 seconds;
the token stored in clear text in the ISO \[verified in source; documented\].

### D. The answer file and the disks

- Unknown keys are rejected (`deny_unknown_fields`) \[verified in source: `answer.rs`\].
- ZFS and Btrfs use **every** disk that matches; `filter-match` is `any` (default) or `all` \[verified in source:
  `utils.rs`\]. **Two exact disks for a ZFS mirror can be named** by two different keys with `filter-match = "any"`
  (one identity per key) \[verified in source; documented: "by using different properties"\]; the result on two disks is
  an \[assumption\] until experiment 7. A third match makes a three-way mirror; fewer than two disks, or sizes more than
  10 % apart, stop the installation before any wipe \[verified in source: `Install.pm`\].
- ext4, XFS and the network filter **ignore `filter-match`**: the first device that matches any key wins, so a second
  key widens the choice. Exactly one identity key is used \[verified in source: `utils.rs`\].
- \[limitation\] **Disks that are not targets can be written.** The automated installer sets
  `existing_storage_auto_rename`, and the rename is filesystem-specific (worker, `Install.pm`): a ZFS installation
  (`zfs_create_rpool`, `zfs_ask_existing_zpool_rename`) imports an existing `rpool` and renames it `rpool-OLD-<id>`; an
  ext4 or XFS installation (`create_lvm_volumes`, `ask_existing_vg_rename_or_abort` for product `pve`) renames an
  existing volume group `pve` to `pve-OLD-<hex>`; neither asks. The package's input check refuses an excluded disk
  holding a ZFS member for ZFS, and an LVM or RAID member (md, Intel or DDF) for ext4 and XFS (#1236; an array can hold a volume group
  `pve` the observation cannot see).
- The `from-iso` first-boot script is part of the prepared ISO, so it is the same for every machine \[verified in source\].
- The post-installation webhook is a JSON POST (schema 1.3) sent after a successful installation, before the reboot or
  power-off, with versions, boot mode and Secure Boot state, DMI, disks, network interfaces and the SSH public host
  keys; it is not retried \[verified in source: `proxmox-post-hook`\].

### E. How the installer finds its medium

From `/init` in the shipped `/boot/initrd.img` \[verified in source: ISO\]:

| Question | Answer |
|---|---|
| Whole devices or partitions? | Whole devices only (`/sys/block/sd*` lists disks) |
| Filesystem | `iso9660` only |
| How it recognizes the ISO | `/.pve-cd-id.txt` equal on the medium and in the initrd |
| An ISO file on a partition | Not searched |
| An ISO file in the initramfs | Yes: `/proxmox.iso`, loop-mounted, without the id check ("found proxmox ISO image inside initrd image") |
| Failure | "no device with valid ISO found, please check your installation medium", then a shell |

GRUB adds a file to the initramfs while loading it: `initrd /initrd.img newc:proxmox.iso:/pve.iso`; the `newc:` code is
in Debian's GRUB and in the signed Proxmox GRUB \[verified in source\]. No kernel parameter names an ISO file, a label or
a UUID; `root=/dev/sdXn` would work only with volatile names and was rejected \[verified in source\]. Parameters the
installer does not know are copied to the installed system's command line \[limitation; verified in source\].

### F. Boot chain and Secure Boot

| File on the ISO | What it is | Signed by |
|---|---|---|
| `efi.img:/EFI/BOOT/BOOTX64.EFI` | Proxmox shim 16.1 | Microsoft UEFI CA 2011 and 2023 |
| `/boot/grubx64.efi.signed` | GRUB 2.12 for a disk, prefix `/EFI/proxmox` | Proxmox |
| `/boot/linux26` | Kernel 7.0.14-30-pve | Proxmox |

- Debian GRUB chainloading the Proxmox shim keeps the signature chain; Debian GRUB loading the Proxmox kernel, or kexec
  from the live system, would be refused under Secure Boot unless a key is enrolled on each machine \[assumption;
  experiment 4\]. GRUB does not check initrds, loopback files, its configuration or its environment block
  \[verified in source: `kern/efi/sb.c`\].
- Debian 13's signed GRUB has `chain`, `fat`, `ext2`, `iso9660`, `part_gpt`, `loadenv`, `loopback`, `search_label`,
  `regexp`, `smbios` and `tpm` built in \[verified in source: `debian/build-efi-images`\].
- \[limitation\] **The TPM verifier** asks GRUB to buffer every opened file whole: about 1.7 GiB for the installer, below
  4 GiB of address space \[verified in source\]. The installer entry runs `rmmod tpm` first (in the signed Proxmox GRUB;
  that it is enough is an \[assumption\]); that boot is then no longer fully measured.
- \[limitation\] Secure Boot does not cover the initrd or `/proxmox.iso`: the release's SHA-256 sums are checked before an
  installation is armed.

### G. One-time boot

- GRUB does not clear `next_entry` by itself; the configuration must (`set next_entry=`, `save_env next_entry`)
  \[verified in source: `00_header.in`\]. `save_env` overwrites an existing 1024-byte file in place, FAT included
  \[verified in source\]; that real firmware commits the write is an \[assumption\].
- `BootNext` and systemd-boot's one-shot entry are firmware variables: state in each machine, not on the stick
  \[documented\].
- The installer never marks a medium as used and never deletes the answer \[verified in source, by absence\].

### H. Community practice (supporting evidence only)

Proxmox documents `--pxe`; a Proxmox developer reported 6 GB of RAM enough and 4 GB not, the ISO, the initramfs and the
installer all being in RAM \[documented\]. Ventoy patches `/init`; forum reports agree that an ISO on another partition is
not found, that `disk-list` once chose the USB stick as a target, and that iPXE failed once with "No buffer space
available" on 8 GB.

## Inferences

- **RAM**: the prepared ISO (about 1.7 GiB) and the unpacked initrd (about 350 MiB) live in a tmpfs limited to half of
  the RAM: about 5.8 GiB estimated; the requirement is set at 8 GB \[assumption; experiment 5\]. The validation's
  `single-stick` machine has 8192 MiB.
- **The stick is a candidate target**: the installer hides a disk only when the whole disk is `iso9660` or a CD-ROM, so a
  GPT stick is not hidden \[verified in source: `Sys/Block.pm`\]; exact identities protect it, never `disk-list` or
  wildcards.
- **Load time**: GRUB reads 1.7 GiB through the firmware without progress; minutes on a slow stick \[assumption;
  experiment 9\].
- **Removing the stick** after the answer is read: with the ISO in RAM the installation should complete \[assumption;
  experiment 8\].
- **Secrets**: the answer holds the root password's hash; FAT has no access control and deletion on flash is not
  erasure. The stick is sensitive from the moment it holds an answer.

### Recommended layout (the one #1236 builds)

GPT, one stick for every machine:

| # | Filesystem, label | Content |
|---|---|---|
| 1 | FAT32 `PROVBOOT` (ESP) | Debian shim and GRUB, Proxmox shim and GRUB, both `grub.cfg`, `grubenv` |
| 2 | FAT32 `PVEREL` | `vmlinuz`, `initrd.img`, `pve.iso`, `SHA256SUMS` of one release |
| 3 | ext4 `PROVLIVE` | the Debian live image |
| 4 | FAT32 `PROXMOX-AIS` (64 MiB) | `answer.toml` only, between approval and the next discovery |
| 5 | ext4 `PROVDATA` | observations, plans, results |

The partitions are sized to their content (`stick.layout`); on partition 1, the Debian shim is `EFI/BOOT/BOOTX64.EFI`,
Debian's GRUB `EFI/BOOT/grubx64.efi`, our menu `EFI/debian/grub.cfg` with `grubenv`, the Proxmox shim and GRUB
`EFI/pve-installer/`, the installer entry `EFI/proxmox/grub.cfg` (the prefix built into that GRUB).

### Recommended handoff

A reboot, a flag in GRUB's environment block on the stick, then Proxmox's signed chain with the ISO in the initramfs:
the live system checks the release's sums, writes the answer, sets `next_entry`, reboots; Debian GRUB reads the flag,
clears it, reads it back and defines the installer entry only when it reads back cleared; it chainloads the Proxmox
shim; Proxmox GRUB loads the kernel, the initrd and the ISO; the installer reads the answer from partition 4. Any later
start from the stick is a discovery boot, which deletes an old answer first. Three independent barriers against a
repeated installation: the cleared flag, the missing answer, the exact disk identities.

### Rejected alternatives

The prepared ISO in a partition (not searched); `root=/dev/sdXn` (volatile names); the ISO over the whole stick with
partitions behind it (the answer partition cannot be mounted, the ISO's own menu installs after 10 s); Debian GRUB
loading the Proxmox kernel, or kexec (refused under Secure Boot without an enrolled key; kexec is the fallback with
Secure Boot off); `BootNext` or systemd-boot one-shot (firmware state); Ventoy and an own `/init` (patch or fork the
installer); one ISO per machine (what this design replaces).

## Experiments

On a disposable VM, UEFI, the stick image attached as a USB disk:

| # | Experiment | Passes when | Negative control |
|---|---|---|---|
| 1 | Secure Boot off, no TPM, 8 GB: GRUB loads the `--pxe` files with `newc:proxmox.iso` | "found proxmox ISO image inside initrd image", the installer starts | without `newc:`: "no device with valid ISO found" |
| 2 | The answer on partition 4 of the same stick | the answer is read, the installation passes | no answer: the shell, no disk written; the default boot without the flag never reaches the installer |
| 3 | The one-time flag under power cuts (after approval, while loading, during and after the installation) | never a second installation | a flag that cannot be cleared: discovery |
| 4 | Secure Boot on, with a TPM, with and without `rmmod tpm` | the installer starts, Secure Boot reported on | Debian GRUB loading the Proxmox kernel: refused |
| 5 | RAM 4, 6, 8 GB | the minimum is known | 4 GB fails |
| 6 | The stick among the installer's disks, exact filter | the stick's hash unchanged after the installation | a wide filter lists the stick |
| 7 | Two keys with `any`, `raid1`, three disks; then an old `rpool` on the third | exactly two disks in the mirror | whether the third disk is written |
| 8 | Remove the stick after the answer is read | the installation completes | |
| 9 | One real small machine | load time, flag cleared after a cold start | |

If experiment 1 fails, the remaining choices are kexec with Secure Boot off, or two media.

## Open questions

- Proxmox bug 8027 (the installer not finding its medium on some platforms in 9.2, according to a comment in Ventoy issue
  3770): its page refused automated reading.
- `BootNext` rests on the EDK2 guide; the UEFI specification's page returned no usable text.
- Debian's CA in Debian's shim is reasoned, not read in the binary; the kexec statement rests on Linux v7.0, not the
  Debian 13 kernel; GRUB's behaviour was read in Debian's source, not in Proxmox's patches (`2.12-9+pmx4`).
- The exact installer package version inside the ISO: its files are dated 2026-11-24, before the 9.2.14 release.

## Sources

- Proxmox: `pve-installer` at `9868a860` (`proxmox-auto-install-assistant/src/main.rs`,
  `proxmox-fetch-answer/src/fetch_plugins/partition.rs` and `http.rs`, `proxmox-installer-common/src/http.rs` and
  `dmi.rs`, `proxmox-auto-installer/src/utils.rs`, `proxmox-post-hook/src/main.rs`, `unconfigured.sh`,
  `Proxmox/Install.pm`, `Proxmox/Install/Config.pm`, `Proxmox/Sys/Block.pm`, `Proxmox/Sys/ZFS.pm`, `debian/changelog`);
  `proxmox-installer-types` 0.3.1 (`answer.rs`, `lib.rs`); the ISO's `/boot/initrd.img:/init`, `/boot/grub/grub.cfg`,
  `efi.img`, `/boot/grubx64.efi.signed`, `/boot/linux26`, `pve-installer.squashfs`.
- Boot components: Debian grub2 2.12-9+deb13u4 (`debian/build-efi-images`, `loader/linux.c`, `loader/efi/linux.c`,
  `kern/efi/sb.c`, `kern/verifiers.c`, `commands/tpm.c`, `commands/loadenv.c`, `fs/fat.c`, `util/grub.d/00_header.in`);
  shim 16.1 (`shim.c`, `verify.c`); Linux v7.0 (`block/bdev.c`, `fs/super.c`, `kernel/kexec_file.c`, `init/`,
  `mm/shmem.c`).
- Documentation: https://pve.proxmox.com/wiki/Automated_Installation, https://pve.proxmox.com/wiki/Secure_Boot_Setup,
  https://pve.proxmox.com/wiki/Prepare_Installation_Media, the Proxmox development list (2026-02-16, PXE RAM),
  https://systemd.io/BOOT_LOADER_INTERFACE/, the EDK2 UEFI Driver Writer's Guide (3.15.11), https://ipxe.org/cmd/initrd.
- Community: Ventoy issue 3770 and `pve-hook.sh`; Proxmox forum threads 102993, 182972, 184217 and post 858114;
  Launchpad bug 1851311.
