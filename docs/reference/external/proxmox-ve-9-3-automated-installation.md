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
date: '2026-12-31T00:00:00.000Z'
dateCreated: '2026-12-30T00:00:00.000Z'
---

# Proxmox VE 9.3: automated installation (pins and the behaviour the generator relies on)

> **ID:** REF-proxmox-ve-9-3-automated-installation · **Type:** cli-reference · **Status:** current · **Updated:** 2026-12-31 · **Source:** Homelab/homelab-iac · commit [17ab1a6d11ba](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/17ab1a6d11ba16676415276242e6eba8d65e9aa2/docs/reference/external/proxmox-ve-9-3-automated-installation.md) · `docs/reference/external/proxmox-ve-9-3-automated-installation.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/proxmox-ve-9-3-automated-installation.md)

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

## Commands

| Command | Purpose | Notes |
|---------|---------|-------|
| `proxmox-auto-install-assistant validate-answer /work/answer.toml` | syntax and semantic check of the answer file | in the pinned container, before `prepare-iso` |
| `proxmox-auto-install-assistant prepare-iso <iso> --fetch-from iso --answer-file answer.toml --on-first-boot first-boot.sh --output out.iso --tmp /work` | embeds the answer file and the first-boot script | the official ISO is mounted read-only. `--tmp <dir>`: where it stages its copy of the input ISO (`<output>.tmp`) and `auto-installer-mode.toml`, by default the input ISO's directory (9.2.14's `proxmox-auto-install-assistant/src/main.rs`, read 2026-12-31): with the input read-only and no `--tmp` it fails with "Read-only file system (os error 30)" (#1107, a real run) |
| `proxmox-auto-install-assistant inspect-iso out.iso --show-sensitive` | prints the embedded answer, secrets included | read back and compared with the planned answer; the output is deleted at once |
| `openssl passwd -6 -salt <salt> -stdin` | SHA-512 crypt of the root password | the password on standard input only; the salt from the asset |

## Usage example

```
scripts/secrets.py run <the input's secret path> -- make proxmox-install-plan PROXMOX_DEVICE=<device>
scripts/secrets.py run <the input's secret path> -- make proxmox-install-iso PROXMOX_DEVICE=<device> PROXMOX_PLAN_DIGEST=<the authorized digest> PROXMOX_ISO_DOWNLOAD=yes
```

## Known limitations

- One disk per answer file: two exact identities cannot be named (one value per filter key, no alternation;
  `disk-list` names devices), so a ZFS mirror waits for the target-side gate (#1107 step 3).
- The installer re-checks nothing beyond the filters; a disk changed after the observation is caught only by the
  target-side gate or a new observation.
- The assistant's newest published version (9.2.14) is older than the ISO (9.3-1); `validate-answer` of 9.2.14 knows
  every key the generator writes (none is newer than 9.1-1).

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-30 | `curl` of SHA256SUMS and the pve-no-subscription Packages index | the ISO line and the assistant's newest version as recorded above |
