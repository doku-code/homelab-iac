---
title: 'Proxmox Backup Server 4.2: unattended installation, proxmox-backup-manager and the cluster side'
description: PBS 4.2-1 ISO, proxmox-auto-install-assistant 9.2.14 answer file and prepare-iso, proxmox-backup-manager datastore/job/token/ACL/OpenID commands, proxmox-backup-client 4.2.15 key commands and client-side encryption, pbs-exporter 0.11.0, Proxmox VE s…
published: true
tags:
- cli-reference
- current
- reference
- external
- cli
- pbs
- backup
editor: markdown
date: '2026-12-09T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# Proxmox Backup Server 4.2: unattended installation, proxmox-backup-manager and the cluster side

> **ID:** REF-proxmox-backup-server-4-2-unattended-installation-proxmox-ba · **Type:** cli-reference · **Status:** current · **Updated:** 2026-12-09 · **Source:** Homelab/homelab-iac · commit [a0c942f7560b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/a0c942f7560b885a565022de326262e470feeae4/docs/reference/external/proxmox-backup-server-4-2-unattended-installation-proxmox-ba.md) · `docs/reference/external/proxmox-backup-server-4-2-unattended-installation-proxmox-ba.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/proxmox-backup-server-4-2-unattended-installation-proxmox-ba.md)
>
> **Related:** [TASK-066 — Proxmox Backup Server on TrueNAS through IaC: datastore, retention, verification, Proxmox registration, restore test](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten.md) · [M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M023-p0-storage-backup-pool-proxmox-backup-server-shared-installa.md)

## Purpose

What TASK-066 needed to know about Proxmox Backup Server (PBS) to build it from the repository: the release, its
unattended installer, the manager CLI the role `pbs` drives, the exporter, and what Proxmox VE needs to use it.
Researched 2026-12-04 from the official documentation and repository indexes; nothing was run against a live PBS.
Labels: \[verified: source\] read in the source; \[inferred\] deduced, to be confirmed at the first deployment.

## Releases

- PBS 4.2 released 2026-04-29 (Debian 13.4 "Trixie", kernel 7.0, ZFS 2.4); 4.1 on 2025-11-26; 4.0 on 2025-08-06.
  \[verified: pbs.proxmox.com roadmap\]
- ISO `proxmox-backup-server_4.2-1.iso`, SHA-256 `2fb299deac3929253712c9c3dfc9237edbe70af83c8848467616b771a1d5453e`.
  \[verified: https://enterprise.proxmox.com/iso/SHA256SUMS, fetched 2026-12-04\]
- Package `proxmox-backup-server` 4.2.15-1 and `proxmox-auto-install-assistant` 9.2.14 are the newest in
  `http://download.proxmox.com/debian/pbs trixie pbs-no-subscription` (Packages index, 2026-12-04). \[verified: index\]
- Archive keyring `proxmox-archive-keyring-trixie.gpg`, SHA-256
  `136673be77aba35dcce385b28737689ad64fd785a797e57897589aed08db6e45`. \[verified: docs and download\]

## Unattended installation (proxmox-auto-install-assistant)

Supported for PBS since 3.2; `[first-boot]`, `post-installation-webhook` and hashed passwords since 3.3; snake_case keys
deprecated since 4.0 (kebab-case only). \[verified: roadmap, wiki "Automated Installation"\]

| Command | Purpose | Notes |
|---------|---------|-------|
| `proxmox-auto-install-assistant validate-answer answer.toml` | syntax and semantic check | run in the container by `scripts/pbs-iso.py` |
| `proxmox-auto-install-assistant prepare-iso <iso> --fetch-from iso --answer-file answer.toml --on-first-boot first-boot.sh --output out.iso` | embeds the answer file and the first-boot executable | `--fetch-from partition` / `http` are the alternatives |
| `proxmox-auto-install-assistant device-info -t disk` | udev properties a filter can match | on a live system |
| `proxmox-auto-install-assistant device-match disk ID_SERIAL='LvZQ5aZp'` | which disks a filter selects (the exact serial of `services/truenas/vms/pbs.yaml`, no glob) | JSON list |
| `proxmox-auto-install-assistant inspect-iso <iso>` | shows the embedded answer (secrets redacted) | `--show-sensitive` to see them |

Answer file sections used: `[global]` (`keyboard`, `country`, `fqdn`, `mailto`, `timezone`, exactly one of
`root-password` / `root-password-hashed`, `root-ssh-keys`, `reboot-on-error`, `reboot-mode = "reboot" | "power-off"`),
`[network]` (`source = "from-answer"` with `cidr`, `gateway`, `dns`, `filter.<UDEV_PROPERTY> = "<glob>"`, first match
wins), `[disk-setup]` (`filesystem = ext4 | xfs | zfs`; `disk-list` or `filter.*`, never both; `lvm.swapsize`, …),
`[first-boot]` (`source = "from-iso" | "from-url"`, `ordering = before-network | network-online | fully-up`; at most
1 MiB, a script with a shebang of an interpreter the installed system has). \[verified: wiki\]

- **There is no size filter for disks**: only udev properties (`ID_SERIAL`, `ID_SERIAL_SHORT`, `ID_MODEL`, `ID_WWN`,
  `DEVNAME`). A virtio disk's serial becomes `ID_SERIAL` (TrueNAS `vm.device.create` `attributes.serial`). \[verified:
  wiki; the virtio udev rule: systemd's 60-persistent-storage.rules, see the
  [TrueNAS VM API reference](/docs/reference/external/truenas-25-10-7-virtual-machine-api)\]. TASK-066 therefore selects the system disk by the
  serial `services/truenas/vms/pbs.yaml` records (`LvZQ5aZp`, fixed by TrueNAS at creation) **and** attaches
  the datastore disk only after the installation (`attach: after-install`, `scripts/truenas-vms.py --installed`).
- A disk filter that matches no disk (an ISO prepared for another serial): the installer is expected to stop with an
  error and, with `reboot-on-error = false`, stay on it, installing nothing. \[unverified: neither read in the
  installer's source nor observed\]
- Logs on the installer: `/tmp/fetch_answer.log`, `/tmp/auto_installer.log`, `/tmp/install-low-level-start-session.log`.
- The assistant is a Debian package; the workstation is Ubuntu, so `scripts/pbs-iso.py` runs it in
  `debian:13-slim` pinned by digest, after checking the keyring's SHA-256.

## proxmox-backup-manager (as the role's helper uses it)

All accept `--output-format json` for reading. \[verified: Command Syntax appendix, 4.2\]

| Command | Purpose | Notes |
|---------|---------|-------|
| `datastore create <name> <path> [--gc-schedule] [--notification-mode notification-system] [--comment] [--reuse-datastore true]` | create | `--reuse-datastore` takes over an existing chunk store (reinstalled server) |
| `datastore update <name> --gc-schedule 'sun 05:30'` / `datastore show <name>` / `datastore list` | GC schedule, read | `remove` deletes only the configuration, never data |
| `prune-job create <id> --store --schedule [--ns] [--max-depth] --keep-last/daily/weekly/monthly` | retention | `prune.cfg` |
| `verify-job create <id> --store [--schedule] [--ignore-verified true] [--outdated-after <days>]` | verification | defaults 1 reader, 4 verify threads |
| `verify <store> [--ns] [--ignore-verified]` | one verification run now | used by the restore test |
| `user create <userid> [--comment]`, `user list`, `user generate-token <userid> <name>` (no `--output-format`: refused live on 4.2; it prints `Result: {…}` with the secret once), `user list-tokens <userid>`, `user delete-token` | identities | the token's secret is printed once (`value`) \[inferred field name\]; `user list` objects carry `userid`, `list-tokens` objects `tokenid` (`user@realm!name`) \[inferred\]; `list-tokens` for a user that does not exist exits non-zero \[inferred\], so `make homepage-pbs-token` asks `user list` first and refuses on any failure |
| `acl update <path> <role> --auth-id <user or token>` | rights | a token's rights are the intersection of its own ACL and its user's |
| `openid create <realm> --issuer-url --client-id [--client-key] [--username-claim] [--autocreate] [--scopes] [--default]` | sign-in realm | **no group claim** in PBS 4.2: autocreated users have no rights |
| `cert info` | the certificate and its SHA-256 fingerprint | what Proxmox VE pins |

PBS's notification system (sendmail, SMTP, Gotify, webhook targets) is not used: TASK-066 alerts from the exporter's
metrics and the Proxmox hosts' journals (ADR-024 item 5).

Namespaces: `proxmox-backup-manager` has no namespace command; the role creates the directory `ns/<a>/ns/<b>` of the
datastore owned by `backup` (PBS's on-disk layout); `proxmox-backup-client namespace create` and the API
(`POST /admin/datastore/{store}/namespace`, also `proxmox-backup-debug api create …`) are the supported ways. ACL paths
`/datastore/<store>/<namespace>`; `DatastoreBackup` grants `Datastore.Backup` (back up, read and restore own groups);
pruning and removing need `Datastore.Prune` or `Datastore.Modify`. \[verified: command syntax for the client and
proxmox-backup-debug api; inferred for the directory layout and the role's privileges from the API's permission texts\]

Datastore filesystem: a directory on ext4, xfs or ZFS with at least 65,538 subdirectories per directory (65,536 chunk
directories); FAT is not supported. \[verified: storage chapter\]

Repositories: the subscription-less repository is the deb822 stanza
`Types: deb / URIs: http://download.proxmox.com/debian/pbs / Suites: trixie / Components: pbs-no-subscription /
Signed-By: /usr/share/keyrings/proxmox-archive-keyring.gpg`; the enterprise one (`pbs-enterprise.sources`) is disabled
with `Enabled: false`. \[verified: installation chapter\]

## proxmox-backup-client (keys and client-side encryption)

Package `proxmox-backup-client` 4.2.15-1 (pbs-no-subscription, trixie); `scripts/pbs-keys.py` runs it in the assistant's
pinned `debian:13-slim`. \[verified: Packages index 2026-12-05\]

| Command | Purpose | Notes |
|---|---|---|
| <code>key create &#91;&#60;path&#62;&#93; &#91;&#45;&#45;kdf none&#124;scrypt&#124;pbkdf2&#93; &#91;&#45;&#45;hint&#93;</code> | client key (AES-256-GCM) | default scrypt (password); Proxmox VE's `autogen` runs `key create --kdf none <storage>.enc` |
| `key create-master-key` | RSA master key pair | asks for the master password; writes `master-public.pem`, `master-private.pem` in the current directory |
| `key import-with-master-key [<path>] --encrypted-keyfile <f> --master-keyfile <f> [--kdf …]` | recover the client key from a backup's `rsa-encrypted.key` | asks for the master password |
| <code>key show &#91;&#60;path&#62;&#93; &#91;&#45;&#45;output&#45;format text&#124;json&#124;json&#45;pretty&#93;</code> | a key's fingerprint, kdf, dates | |
| <code>key paperkey &#91;&#60;path&#62;&#93; &#91;&#45;&#45;output&#45;format text&#124;html&#93; &#91;&#45;&#45;subject&#93;</code> | printable copy (QR code + text) | works for master private keys too |
| `restore <snapshot> rsa-encrypted.key <target> [--ns] [--repository]` | fetch the encrypted key copy | needs no encryption key |
| `snapshot list [<group>] [--ns] [--output-format json]` | snapshots | |
| `namespace create [<ns>]` | namespaces | |

Environment: `PBS_REPOSITORY` (`user@realm!token@host:datastore`), `PBS_PASSWORD` (a token secret works),
`PBS_FINGERPRINT`, `PBS_ENCRYPTION_PASSWORD` (+ `_FD`, `_FILE`, `_CMD`). Each encrypted backup made with a master
public key carries `rsa-encrypted.key`. \[verified: client chapter and command syntax\]

Paper key of a master private key (`key paperkey <master-private.pem> --output-format text`, pbs-datastore
`paperkey.rs`): the PEM lines numbered (`{:-2}: {line}`) in blocks of five, each block followed by a UTF-8 QR code of
its lines and a form feed. Rebuilding the PEM: the lines without their `NN: ` prefix. \[verified: source\]

Prune (retention; PBS documentation *Maintenance → Prune* and its prune simulator's documentation): "The retention
options are processed in the order given above. Each option only covers backups within its time period. The next
option does not take care of already covered backups. It will only consider older backups." Per day, week (ISO,
Monday to Sunday), month or year only the newest backup counts; periods without backups do not count. So the options
stack: keep-last 3, daily 7, weekly 4, monthly 3 keeps up to 17 snapshots (3 + 7 + 4 + 3). A weekly job gets seven
"daily" snapshots too, a week apart. `scripts/pbs-capacity.py` `prune_keep` reproduces this selection
(pbs-datastore `prune.rs`, `mark_selections`: periods that already hold a kept snapshot are skipped). \[verified:
documentation; the code's form inferred from it\]

Rights of a backup client: role `DatastoreBackup` = `Datastore.Backup` (create backups, read its own); forgetting a
snapshot needs `Datastore.Modify`, or `Datastore.Prune` on one's own group. So a DatastoreBackup token gets 403 on
`snapshot forget` \[inferred from the role list\]. `make pbs-forget-check` checks it live; the error text's form
("permission check failed", 403) is \[inferred\].

## pbs-exporter (natrontech/pbs-exporter)

v0.11.0 (2026-12-01), asset `pbs-exporter_v0.11.0_linux_amd64.tar.gz` (binary `pbs-exporter-linux-amd64`), SHA-256
`be554cd6ea2fa46946cfbe5e9dab174b3af4ae8916634eb82885cc6fdbd60b55` (computed on download and equal to its
`checksums.txt`). Environment: `PBS_ENDPOINT`, `PBS_USERNAME`, `PBS_API_TOKEN_NAME`, `PBS_API_TOKEN`,
`PBS_INSECURE`, `PBS_LISTEN_ADDRESS` (default `:10019`). Metrics used: `pbs_up`, `pbs_size`, `pbs_used`,
`pbs_available`, `pbs_snapshot_vm_last_timestamp`, `pbs_snapshot_vm_last_verify`, the `pbs_host_*` CPU, memory and
disk figures. It has **no job metric** (no `pbs_job_*` in v0.11.0's `main.go` nor in any release's notes, read
2026-12-08; the full list is `tests/pbs.py` `EXPORTER_METRICS`). Its README says it was tested with PBS 3.x.
\[verified: release, README, main.go\]

## Proxmox VE side

- Storage: `pvesm add pbs <id> --server --datastore --username user@realm!token --password [<secret>] --fingerprint
  <sha256> [--namespace] [--nodes] --content backup --prune-backups keep-all=1 [--encryption-key <file>|autogen]
  [--master-pubkey <PEM file>]`; `pvesm set <id> … [--delete <options>]`. \[verified: pvesm(1)\]. The CLI maps
  (pve-storage `PVE/CLI/pvesm.pm`, `param_mapping` of create and update): `encryption-key` is a file name whose
  content is sent (or `autogen`), `master-pubkey` a file name whose content is base64-encoded (the API takes the key
  JSON and the base64 PEM); `password` is the interactive mapping: with no value, `PVE::PTY::read_password` reads it,
  one line from standard input when that is not a terminal (pve-common `PVE/JSONSchema.pm` `get_options`: interactive
  options get an optional value, `:s`; `PVE/PTY.pm`). \[verified: source\]. That a piped bare `--password` works on a
  live 9.2 host is \[inferred from that source\]; TASK-066 relies on it to keep the secret out of the process list.
- Encryption (pve-storage `PBSPlugin.pm`): sensitive properties `password`, `encryption-key`, `master-pubkey` (not
  written to `storage.cfg`); a given key must be JSON with `data`, is written to `/etc/pve/priv/storage/<id>.enc`, and
  `storage.cfg` keeps `encryption-key <the key's fingerprint>` (or `1` without one); the master key is base64-decoded to
  `/etc/pve/priv/storage/<id>.master.pem`, `storage.cfg` keeps `master-pubkey 1`; `master-pubkey` on add needs an
  encryption key; autogen renames an existing `.enc` to `.enc.old`; removing the storage deletes `.enc` and
  `.master.pem`; backups get `--crypt-mode=encrypt --keyfd`, `--master-pubkey-fd`, restores `--keyfd` only.
  \[verified: source\]. The wiki: "Without a copy of the private key recovery is not possible!" and `paperkey` for both
  keys. \[verified: wiki\]
- Storage API (pve-storage `API2/Storage/Config.pm`): `GET /storage` lists only storages with `Datastore.Audit` or
  `Datastore.AllocateSpace` on `/storage/<id>` (`user => 'all'`); `GET /storage/{id}` needs `Datastore.Allocate`;
  create and update need `Datastore.Allocate` on `/storage` \[verified: source\]. That `GET /storage` returns the
  `encryption-key` fingerprint and `master-pubkey` as stored is \[inferred: the index does not strip keys\].
- Backup jobs (`/cluster/backup`, pve-manager `PVE/API2/Backup.pm`, re-read 2026-12-05): index and read need
  `Sys.Audit` on `/`; create and update need `Sys.Modify` on `/`, plus `Datastore.Allocate` on `/storage/<storage>`
  (`assert_param_permission_create|update`); a job selecting a pool needs `VM.Backup` on `/pool/<pool>`; `bwlimit`,
  `ionice`, `performance` need `Sys.Modify` on `/`; `tmpdir`, `dumpdir`, `script` are root@pam-only. Running a backup by
  hand needs `VM.Backup` on the guest and `Datastore.AllocateSpace` on the storage. \[verified: Backup.pm\]
- Read-only comparison of TASK-066's declaration: `Sys.Audit` on `/` and `Datastore.Audit` on each storage path;
  `GET /access/permissions?path=<p>` tells the caller its own privileges. \[verified: the two sources above\]
- Guest disks: `/cluster/resources` `maxdisk` is a VM's boot disk only; every disk is in
  `GET /nodes/{node}/{qemu|lxc}/{vmid}/config` (`scsiN`/`virtioN`/`sataN`/`ideN`, `efidisk0`, `tpmstate0` with `size=`,
  `media=cdrom`, `backup=0`; a container's `rootfs` and `mpN`, mount points backed up only with `backup=1`), which needs
  `VM.Audit` on the guest \[inferred: the API viewer's permission for config reads\].
- Guest disk use: `/cluster/resources?type=vm` (`maxdisk`, `disk`; a VM's `disk` is 0) needs `VM.Audit` per guest;
  `GET /nodes/{node}/qemu/{vmid}/agent/get-fsinfo` (`{"result": [{name, mountpoint, type, used-bytes, total-bytes}]}`)
  needs `VM.GuestAgent.Audit` (PVE 9). \[verified for VM.Audit; inferred for the answer's fields from the agent's
  guest-get-fsinfo\]
- Matching a file system to a VM disk: each file system's `disk` list holds GuestDiskAddress entries (QEMU QAPI
  schema, qga/qapi-schema.json: `bus-type`, `bus`, `target`, `unit`, optional `serial` since 3.1 and `dev` since 5.2).
  `dev` is the partition's device (`/dev/sda1`, `/dev/sda15`), so it does not identify a disk; `serial` is the udev
  serial of the disk under it. A disk's serial is its `serial=` option when set; QEMU's scsi-hd without one reports
  the drive id, which Proxmox names `drive-<key>`, and udev shows it as `0QEMU_QEMU_HARDDISK_drive-scsi1`
  (`/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi1`). virtio-blk without `serial=` has none; IDE and SATA
  default to `QM000NN`, which does not name the drive. pbs-capacity matches by the suffix `drive-<key>` or the
  `serial=` value and fails closed otherwise. \[verified: QAPI schema fields; the default SCSI serial from the
  `/dev/disk/by-id` names commonly seen on Proxmox guests; NOT verified live against a guest of this cluster:
  check one `get-fsinfo` answer before relying on a step-0 verdict\]
- Notifications (`/cluster/notifications/…`, `Notifications.pm`): listing webhook targets needs `Mapping.Audit` on
  `/mapping/notifications`; creating one needs `Mapping.Modify` there and `Sys.Audit`+`Sys.Modify` or
  `Sys.AccessNetwork` on `/`. Not used by TASK-066. \[verified: source\]
- vzdump's journal lines (pve-manager `VZDump.pm` `debugmsg(…, $syslog=1)`, pve-guest-common `VZDump/Plugin.pm`
  `syslog($level, "$pre $msg")`): `ERROR: Backup of VM <vmid> failed - <reason>` per guest, `ERROR: Backup job failed -
  <reason>`, `INFO: Backup job finished with errors`. \[verified: source\]. That a guest locked with `qm set --lock backup`
  fails inside the per-guest step (and so writes the first line) is \[inferred\].

## Known limitations

- PBS's OpenID realm has no group claim (4.2): rights are granted per person by root.
- Field names of `--output-format json` for token generation are inferred; the role's helper runs in
  check mode first (`PBS_ANSIBLE_ARGS=--check`), so a mismatch shows before anything changes. A `generate-token` answer
  without `value` is kept whole (`<name>_UNPARSED`) for the store before the run fails.
- `proxmox-backup-manager cert info --output-format json` is not confirmed to exist with that output; `scripts/pbs-proxmox.py`
  falls back to `openssl x509 -in /etc/proxmox-backup/proxy.pem -noout -fingerprint -sha256` (the certificate the
  proxy serves). \[inferred\]
- **A token secret's shape**: a lowercase UUID, 36 characters, `[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}`.
  \[inferred, unconfirmed for PBS 4.x: recollection of PBS's `token_shadow` generating `format!("{:x}", Uuid::generate())`,
  not read at the 4.2 tag\]. `make homepage-pbs-token` (TASK-127) stores the dashboard's secret only when it has this
  shape; a refused value is reported by length and character classes only (`length 36; a-f:… 0-9:… -:4 …`). The first
  live run confirms it (a stored token) or corrects it from that line: change `PBS_ANSWER_PY` in the Makefile and this
  entry together, never by rotating again. The role's own tokens (`pbs-apply` for `/pbs`) are not shape-checked.
- Deleting an API token removes its ACL entries (the helper grants them again after replacing a token). \[inferred\]
- `verify <store> --ns <namespace>` limiting a manual verification to one namespace \[inferred from the verify job's
  `ns` option\]; the restore test also checks the snapshot's verification state as the cluster lists it.
- pbs-exporter is community software, tested by its authors against PBS 3.x; its namespace label for nested namespaces
  (`doku-lab/restore-test`) is \[inferred\]: the alert excludes `(.*/)?restore-test`.
- `key import-with-master-key … --kdf none` writing an unprotected key without asking for a new password, and
  `key create-master-key` asking for the password on the container's terminal, are \[inferred from the option list\].

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-04 | ISO and keyring checksums fetched from enterprise.proxmox.com; Packages index of pbs-no-subscription read | as listed above |
| 2026-12-04 | pbs-exporter v0.11.0 asset downloaded, SHA-256 computed | equal to its checksums.txt |
| 2026-12-04 | `tests/pbs.py` exercises the commands above on a fake proxmox-backup-manager | pass; not verified against a live PBS |
| 2026-12-05 | pvesm(1), the PBS storage wiki page, PBS client chapter and command syntax read; pve-manager Backup.pm, Notifications.pm, VZDump.pm, pve-storage PBSPlugin.pm and Config.pm, pve-guest-common VZDump/Plugin.pm read at HEAD; Packages index (proxmox-backup-client 4.2.15-1) | as labelled above |
| 2026-12-05 | `tests/pbs.py` exercises encryption, key recovery, the drill, the read-only plan and the capacity arithmetic on fakes | pass; not verified against a live PBS 4.2 / PVE 9.2 |
| 2026-12-05 | pvesm.pm, pve-common JSONSchema.pm, PTY.pm, CLIHandler.pm, RESTHandler.pm read at HEAD; PBS Prune documentation and prune simulator documentation; pbs-datastore paperkey.rs | as labelled above; the remote pvesm command run for real against a fake pvesm in tests/pbs.py |
| 2026-12-08 | none: the token secret's shape and `user list`/`list-tokens` JSON keys recorded as \[inferred\] for TASK-127 | to confirm at the first `make homepage-pbs-token` |
