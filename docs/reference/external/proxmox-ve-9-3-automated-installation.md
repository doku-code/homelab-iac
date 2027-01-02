---
title: 'Proxmox VE 9.3: automated installation (pins and the behaviour the generator relies on)'
description: Proxmox VE 9.3-1 ISO and proxmox-auto-install-assistant 9.2.14 pins, and the installer behaviour the generator relies on (filters, refusals, first boot, inspect-iso).
published: true
tags:
- cli-reference
- current
- reference
- external
- cli
- proxmox
- installation
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2026-12-30T00:00:00.000Z'
---

# Proxmox VE 9.3: automated installation (pins and the behaviour the generator relies on)

> **ID:** REF-proxmox-ve-9-3-automated-installation · **Type:** cli-reference · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [89383a9bc71c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/89383a9bc71cc25e50f63aea06511566790473c1/docs/reference/external/proxmox-ve-9-3-automated-installation.md) · `docs/reference/external/proxmox-ve-9-3-automated-installation.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/proxmox-ve-9-3-automated-installation.md)

## Purpose

What `tools/doku_proxmox_bootstrap` (#1107) pins and assumes about Proxmox VE's automated installer. Read 2026-12-30;
nothing was run against an installer yet. Labels: \[verified: index\] read in the published file; \[verified: wiki\] read
in the official documentation; \[source, summarised\] read in the installer's source through a summarising fetch by the
lead (design comment 4616 on #1107), to be quote-checked; \[unverified\] to be observed in the disposable VM (#1107
step 3). The answer file's keys and the assistant's subcommands are those of the
[PBS 4.2 reference](/docs/reference/external/proxmox-backup-server-4-2-unattended-installation-proxmox-ba), the same assistant.

## Pins

- ISO `proxmox-ve_9.3-1.iso`, SHA-256 from `https://enterprise.proxmox.com/iso/SHA256SUMS`, the line:
  `cc4fc97b9ac3a5712ad5b665195753571923a18e11f5c2ebb113fdc29a50bd36  proxmox-ve_9.3-1.iso`. The same file lists
  9.2-1 (`4e88fe416df9b527624a175f24c9aa07c714d3332afb1ee3dbf3879573ef2c6c`) and 9.1-1. \[verified: index, 2026-12-30\]
- `proxmox-auto-install-assistant` 9.2.14 is the newest version in `http://download.proxmox.com/debian/pve trixie
  pve-no-subscription` (`binary-amd64/Packages`, 2026-12-30; no 9.3 version is published there). It is the version the
  PBS installer pins. \[verified: index\]
- Archive keyring `proxmox-archive-keyring-trixie.gpg`, the checksum of `services/pbs/pbs.yaml`. \[verified: PBS
  reference\]

## Behaviour relied on

- `[disk-setup]` takes `disk-list` or `filter.<UDEV_PROPERTY>` (never both); properties `ID_SERIAL`,
  `ID_SERIAL_SHORT`, `ID_WWN`, `ID_MODEL`, `DEVNAME`; globs `? * [abc] [!a]`; no size filter. \[verified: wiki\]
- A filter matching no disk stops the installation (ext4/xfs "filter did not match any device", zfs/btrfs "…any
  devices"). Several matches: ext4/xfs take the first, zfs/btrfs take all. \[source, summarised\]
- ZFS and Btrfs use every disk that matches, with `filter-match` `any` (default) or `all`: **two exact disks for a ZFS
  mirror are named by two different keys** (`filter.ID_SERIAL = "<disk A>"`, `filter.ID_SERIAL_SHORT = "<disk B>"`,
  `filter-match = "any"`); a third match makes a three-way mirror. ext4, XFS and the network filter ignore
  `filter-match` (the first device matching any key wins), so a second key widens the choice: **exactly one identity
  key for ext4 and XFS**. (`proxmox-auto-installer/src/utils.rs` at the 9.2.14 commit; the wiki: "by using different
  properties"; the result on two disks is \[unverified\], #1234's experiment 7.)
- **The automated installer renames an existing pool or volume group on a disk that is not a target, without asking**,
  which writes to that disk (it sets `existing_storage_auto_rename`; `Proxmox/Install.pm` at the 9.2.14 commit): a ZFS
  installation renames an existing `rpool` to `rpool-OLD-<id>` (`zfs_create_rpool`), an ext4 or XFS installation an
  existing volume group `pve` to `pve-OLD-<hex>` (`create_lvm_volumes`). The generator refuses such an excluded disk:
  a ZFS member for ZFS, an LVM or RAID member (md, Intel or DDF firmware RAID) for ext4 and XFS (see the limitations).
- `[network]` `filter.ID_NET_NAME_MAC = "enx<mac without colons>"` selects the card; the first match is used.
  \[verified: wiki; the PBS installation used it\]. Whether a card that matches nothing stops the installer before the
  disks are partitioned is \[unverified\].
- Existing partitions, LVM or ZFS labels on the selected disk: no documented refusal; assumed overwritten. \[unverified\]
- `reboot-on-error = false` keeps the installer on its error; `reboot-mode = "power-off"` powers off when done (8.4-1
  and later). \[verified: wiki\]
- `[first-boot]` `source = "from-iso"`, `ordering = "fully-up"`: a script of at most 1 MiB with a shebang, run once by
  the installed system's `proxmox-first-boot` unit; as root is \[unverified\].
- `inspect-iso <iso> --show-sensitive` prints the embedded answer, re-serialised (comments and key order lost); the
  generator parses it as TOML (after an eventual heading) and compares the parsed documents. Its exact output form is
  \[unverified\].
- `root-password-hashed` is written to `/etc/shadow` as given (a crypt string). \[verified: wiki\]
- `prepare-iso --pxe` (any fetch mode) also writes `vmlinuz` and `initrd.img` (gzip) into `--output`, which must then be
  an existing directory; the ISO is `<input stem>-auto-from-partition.iso` there (for `--fetch-from partition`; `-auto-from-http-url-fp.iso`
  with `--fetch-from http --url --cert-fingerprint`, seen 2027-01-01), with
  `/boot` removed. The installer's `/init` loop-mounts a file `/proxmox.iso` found inside its initial RAM disk without
  searching any device ("found proxmox ISO image inside initrd image"); otherwise it searches whole disks only, for an
  ISO 9660 filesystem with its id file ("no device with valid ISO found"). GRUB adds the file while loading:
  `initrd /initrd.img newc:proxmox.iso:/pve.iso`. (`main.rs`; the ISO's `initrd.img:/init`; the single stick,
  [investigation](/docs/investigations/single-provisioning-stick-feasibility-of-one-usb-medium-for); \[unverified\]
  until #1236's VM run.)
- `[post-installation-webhook]` (`url`, `cert-fingerprint`, `auth-token`): a JSON POST (schema 1.3) after a successful
  installation, before the reboot or power-off, with versions, boot mode and Secure Boot state, DMI, disks, interfaces
  and the SSH public host keys; not retried; a failure ends in the installer's shell (`proxmox-post-hook`). Not used by
  the generator.

## Commands

| Command | Purpose | Notes |
|---------|---------|-------|
| `proxmox-auto-install-assistant validate-answer /work/answer.toml` | syntax and semantic check of the answer file | in the pinned container, before `prepare-iso` |
| `proxmox-auto-install-assistant prepare-iso <iso> --fetch-from iso --answer-file answer.toml --on-first-boot first-boot.sh --output out.iso --tmp /work` | embeds the answer file and the first-boot script | the official ISO is mounted read-only. `--tmp <dir>`: where it stages its copy of the input ISO (`<output>.tmp`) and `auto-installer-mode.toml`, by default the input ISO's directory (9.2.14's `proxmox-auto-install-assistant/src/main.rs`, read 2026-12-31): with the input read-only and no `--tmp` it fails with "Read-only file system (os error 30)" (#1107, a real run) |
| `proxmox-auto-install-assistant prepare-iso <iso> --fetch-from partition --on-first-boot first-boot.sh --pxe --output <dir> --tmp /work` | the single stick's release (#1236): no answer in it, the answer read from the partition labelled `proxmox-ais` | not readable by `inspect-iso` (9.2.14 exits on xorriso's SORRY for the removed `/boot`); read with `xorriso -return_with FAILURE 32`: `auto-installer-mode.toml` `mode = "partition"`, `partition_label = "proxmox-ais"` \[observed: #1236 run 1\] |
| `proxmox-auto-install-assistant inspect-iso out.iso --show-sensitive` | prints the embedded answer, secrets included | read back and compared with the planned answer; the output is deleted at once |
| `openssl passwd -6 -salt <salt> -stdin` | SHA-512 crypt of the root password | the password on standard input only; the salt from the asset |

## Usage example

```
scripts/secrets.py run <the input's secret path> -- make proxmox-install-plan PROXMOX_DEVICE=<device>
scripts/secrets.py run <the input's secret path> -- make proxmox-install-iso PROXMOX_DEVICE=<device> PROXMOX_PLAN_DIGEST=<the authorized digest> PROXMOX_ISO_DOWNLOAD=yes
```

## Known limitations

- `inspect-iso` (9.2.14) cannot read a `--pxe` output: `--pxe` removes `/boot`, the El Torito catalogue still names its boot image past the image's end, and xorriso's SORRY exit (32) fails the read although the file is extracted \[observed: #1236 run 1, comments 5245 and 5246\]. The single stick's release stage reads it back with xorriso itself.
- One disk per answer file in the generator's profiles. Two exact identities can be named for a ZFS mirror, by two
  different keys (above; corrected on 2026-12-31 from "cannot be named"); the generator does not do it yet, and it is
  unproven on two disks (#1234, experiment 7). For ext4 and XFS exactly one identity key.
- An excluded disk that is a RAID member (md, Intel or DDF firmware RAID) is refused for ext4 and XFS as well: a volume group `pve` behind the
  array cannot be ruled out from the observation, and the installer would rename it (#1236). Such a disk is detached,
  or approved for destruction as a target.
- The installer re-checks nothing beyond the filters; a disk changed after the observation is caught only by the
  target-side gate or a new observation.
- The assistant's newest published version (9.2.14) is older than the ISO (9.3-1); `validate-answer` of 9.2.14 knows
  every key the generator writes (none is newer than 9.1-1).

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-30 | `curl` of SHA256SUMS and the pve-no-subscription Packages index | the ISO line and the assistant's newest version as recorded above |
| 2026-12-31 | the installer's source at the 9.2.14 commit (`utils.rs`, `Install.pm`, `main.rs`) and the ISO's `/init` (#1234's assessment, the rename and `--pxe` re-read by the worker) | the ZFS mirror by two keys, one key for ext4/XFS, the renames, `--pxe` and the ISO in the initial RAM disk, the webhook |
