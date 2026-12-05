---
id: REF-proxmox-backup-server-4-2-unattended-installation-proxmox-ba
title: "Proxmox Backup Server 4.2: unattended installation, proxmox-backup-manager and the cluster side"
summary: PBS 4.2-1 ISO, proxmox-auto-install-assistant 9.2.14 answer file and prepare-iso, proxmox-backup-manager datastore/job/token/ACL/OpenID/notification commands, pbs-exporter 0.11.0, Proxmox VE registration and job privileges, as researched for TASK-066
type: cli-reference
status: current
importance: 3
technology: Proxmox Backup Server
version: "PBS 4.2-1 ISO (package 4.2.15-1 current), proxmox-auto-install-assistant 9.2.14, pbs-exporter 0.11.0"
source: https://pbs.proxmox.com/docs/ ; https://pve.proxmox.com/wiki/Automated_Installation ; pve-manager PVE/API2/Backup.pm
source_authority: official
verified: 2026-12-04
created: 2026-12-04
updated: 2026-12-05
tags: [reference, external, cli, pbs, backup]
related_tasks: [TASK-066]
related_milestones: [M023]
related_implementations: [scripts/pbs-iso.py, ansible/roles/pbs, scripts/pbs-proxmox.py, scripts/pbs-restore-test.py, scripts/truenas-vms.py]
---

# Proxmox Backup Server 4.2: unattended installation, proxmox-backup-manager and the cluster side

## Purpose

What TASK-066 needed to know about Proxmox Backup Server (PBS) to build it from the repository: the release, its
unattended installer, the manager CLI the role `pbs` drives, the exporter, and what Proxmox VE needs to use it.
Researched 2026-12-04 from the official documentation and repository indexes; nothing was run against a live PBS.
Labels: [verified: source] read in the source; [inferred] deduced, to be confirmed at the first deployment.

## Releases

- PBS 4.2 released 2026-04-29 (Debian 13.4 "Trixie", kernel 7.0, ZFS 2.4); 4.1 on 2025-11-26; 4.0 on 2025-08-06.
  [verified: pbs.proxmox.com roadmap]
- ISO `proxmox-backup-server_4.2-1.iso`, SHA-256 `2fb299deac3929253712c9c3dfc9237edbe70af83c8848467616b771a1d5453e`.
  [verified: https://enterprise.proxmox.com/iso/SHA256SUMS, fetched 2026-12-04]
- Package `proxmox-backup-server` 4.2.15-1 and `proxmox-auto-install-assistant` 9.2.14 are the newest in
  `http://download.proxmox.com/debian/pbs trixie pbs-no-subscription` (Packages index, 2026-12-04). [verified: index]
- Archive keyring `proxmox-archive-keyring-trixie.gpg`, SHA-256
  `136673be77aba35dcce385b28737689ad64fd785a797e57897589aed08db6e45`. [verified: docs and download]

## Unattended installation (proxmox-auto-install-assistant)

Supported for PBS since 3.2; `[first-boot]`, `post-installation-webhook` and hashed passwords since 3.3; snake_case keys
deprecated since 4.0 (kebab-case only). [verified: roadmap, wiki "Automated Installation"]

| Command | Purpose | Notes |
|---------|---------|-------|
| `proxmox-auto-install-assistant validate-answer answer.toml` | syntax and semantic check | run in the container by `scripts/pbs-iso.py` |
| `proxmox-auto-install-assistant prepare-iso <iso> --fetch-from iso --answer-file answer.toml --on-first-boot first-boot.sh --output out.iso` | embeds the answer file and the first-boot executable | `--fetch-from partition` / `http` are the alternatives |
| `proxmox-auto-install-assistant device-info -t disk` | udev properties a filter can match | on a live system |
| `proxmox-auto-install-assistant device-match disk ID_SERIAL='PBS-OS*'` | which disks a filter selects | JSON list |
| `proxmox-auto-install-assistant inspect-iso <iso>` | shows the embedded answer (secrets redacted) | `--show-sensitive` to see them |

Answer file sections used: `[global]` (`keyboard`, `country`, `fqdn`, `mailto`, `timezone`, exactly one of
`root-password` / `root-password-hashed`, `root-ssh-keys`, `reboot-on-error`, `reboot-mode = "reboot" | "power-off"`),
`[network]` (`source = "from-answer"` with `cidr`, `gateway`, `dns`, `filter.<UDEV_PROPERTY> = "<glob>"`, first match
wins), `[disk-setup]` (`filesystem = ext4 | xfs | zfs`; `disk-list` or `filter.*`, never both; `lvm.swapsize`, …),
`[first-boot]` (`source = "from-iso" | "from-url"`, `ordering = before-network | network-online | fully-up`; at most
1 MiB, a script with a shebang of an interpreter the installed system has). [verified: wiki]

- **There is no size filter for disks**: only udev properties (`ID_SERIAL`, `ID_SERIAL_SHORT`, `ID_MODEL`, `ID_WWN`,
  `DEVNAME`). A virtio disk's serial becomes `ID_SERIAL` (TrueNAS `vm.device.create` `attributes.serial`). [verified:
  wiki; inferred for the virtio udev rule]. TASK-066 therefore selects the system disk by serial `PBS-OS` **and** attaches
  the datastore disk only after the installation (`attach: after-install`, `scripts/truenas-vms.py --installed`).
- Logs on the installer: `/tmp/fetch_answer.log`, `/tmp/auto_installer.log`, `/tmp/install-low-level-start-session.log`.
- The assistant is a Debian package; the workstation is Ubuntu, so `scripts/pbs-iso.py` runs it in
  `debian:13-slim` pinned by digest, after checking the keyring's SHA-256.

## proxmox-backup-manager (as the role's helper uses it)

All accept `--output-format json` for reading. [verified: Command Syntax appendix, 4.2]

| Command | Purpose | Notes |
|---------|---------|-------|
| `datastore create <name> <path> [--gc-schedule] [--notification-mode notification-system] [--comment] [--reuse-datastore true]` | create | `--reuse-datastore` takes over an existing chunk store (reinstalled server) |
| `datastore update <name> --gc-schedule 'sun 05:30'` / `datastore show <name>` / `datastore list` | GC schedule, read | `remove` deletes only the configuration, never data |
| `prune-job create <id> --store --schedule [--ns] [--max-depth] --keep-last/daily/weekly/monthly` | retention | `prune.cfg` |
| `verify-job create <id> --store [--schedule] [--ignore-verified true] [--outdated-after <days>]` | verification | defaults 1 reader, 4 verify threads |
| `verify <store> [--ns] [--ignore-verified]` | one verification run now | used by the restore test |
| `user create <userid> [--comment]`, `user generate-token <userid> <name> --output-format json`, `user list-tokens <userid>`, `user delete-token` | identities | the token's secret is printed once (`value`) [inferred field name] |
| `acl update <path> <role> --auth-id <user or token>` | rights | a token's rights are the intersection of its own ACL and its user's |
| `openid create <realm> --issuer-url --client-id [--client-key] [--username-claim] [--autocreate] [--scopes] [--default]` | sign-in realm | **no group claim** in PBS 4.2: autocreated users have no rights |
| `notification endpoint webhook create <name> --url --method post [--header name=..,value=<base64>] [--body <base64>] [--secret name=..,value=<base64>]` | target | body and header values base64 [inferred from PVE's identical API] |
| `notification matcher create <name> --target <t> --match-severity error` | routing | `--expression` (JSON) is the newer form; `match-*` still accepted |
| `cert info` | the certificate and its SHA-256 fingerprint | what Proxmox VE pins |

Notification events: `gc`, `prune`, `verification`, `sync`, `tape-backup`, `tape-load`, `acme`, `package-updates`,
`system-mail`; fields `type`, `datastore`, `hostname`, `job-id`, `media-pool`. Webhook templates (Handlebars):
`{{ title }}`, `{{ message }}`, `{{ severity }}`, `{{ timestamp }}`, `{{ fields.<name> }}`, `{{ secrets.<name> }}`, helpers
`escape`, `url-encode`, `json`. Targets: sendmail, SMTP, Gotify, webhook (since 3.3). [verified: notifications chapter]

Datastore filesystem: a directory on ext4, xfs or ZFS with at least 65,538 subdirectories per directory (65,536 chunk
directories); FAT is not supported. [verified: storage chapter]

Repositories: the subscription-less repository is the deb822 stanza
`Types: deb / URIs: http://download.proxmox.com/debian/pbs / Suites: trixie / Components: pbs-no-subscription /
Signed-By: /usr/share/keyrings/proxmox-archive-keyring.gpg`; the enterprise one (`pbs-enterprise.sources`) is disabled
with `Enabled: false`. [verified: installation chapter]

## pbs-exporter (natrontech/pbs-exporter)

v0.11.0 (2026-12-01), asset `pbs-exporter_v0.11.0_linux_amd64.tar.gz` (binary `pbs-exporter-linux-amd64`), SHA-256
`be554cd6ea2fa46946cfbe5e9dab174b3af4ae8916634eb82885cc6fdbd60b55` (computed on download and equal to its
`checksums.txt`). Environment: `PBS_ENDPOINT`, `PBS_USERNAME`, `PBS_API_TOKEN_NAME`, `PBS_API_TOKEN`,
`PBS_INSECURE`, `PBS_LISTEN_ADDRESS` (default `:10019`). Metrics used: `pbs_up`, `pbs_size`, `pbs_used`,
`pbs_available`, `pbs_snapshot_vm_last_timestamp`, `pbs_snapshot_vm_last_verify`, `pbs_job_last_run_success`, … A token
with `Audit` on `/` sees every job. Its README says it was tested with PBS 3.x. [verified: release, README]

## Proxmox VE side

- Storage: `pvesm add pbs <id> --server --datastore --username user@realm!token --password <secret> --fingerprint
  <sha256> [--namespace] [--nodes] --content backup --prune-backups keep-all=1`; needs `Datastore.Allocate` on
  `/storage`. [verified: pvesm; inferred for the privilege from the storage API]
- Backup jobs (`/cluster/backup`, pve-manager `PVE/API2/Backup.pm`): list and read need `Sys.Audit` on `/`; create,
  update and delete need `Sys.Modify` on `/`, plus `Datastore.Allocate` on `/storage/<storage>`; a job selecting a pool
  needs `VM.Backup` on `/pool/<pool>`; `tmpdir`, `dumpdir`, `script`, `job-id` are root-only. Running a backup by hand
  needs `VM.Backup` on the guest and `Datastore.AllocateSpace` on the storage. [verified: Backup.pm]
- Notifications (since PVE 8.3): `/cluster/notifications/endpoints/webhook`, `/cluster/notifications/matchers`;
  `--match-field exact:type=vzdump` selects backup jobs. [inferred from the shared proxmox-notify implementation]

## Known limitations

- PBS's OpenID realm has no group claim (4.2): rights are granted per person by root.
- Field names of `--output-format json` for webhook headers and token generation are inferred; the role's helper runs in
  check mode first (`PBS_ANSIBLE_ARGS=--check`), so a mismatch shows before anything changes. A `generate-token` answer
  without `value` is kept whole (`<name>_UNPARSED`) for the store before the run fails.
- `proxmox-backup-manager cert info --output-format json` is not confirmed to exist with that output; `scripts/pbs-proxmox.py`
  falls back to `openssl x509 -in /etc/proxmox-backup/proxy.pem -noout -fingerprint -sha256` (the certificate the
  proxy serves). [inferred]
- Deleting an API token removes its ACL entries (the helper grants them again after replacing a token). [inferred]
- `verify <store> --ns <namespace>` limiting a manual verification to one namespace [inferred from the verify job's
  `ns` option]; the restore test also checks the snapshot's verification state as the cluster lists it.
- pbs-exporter is community software, tested by its authors against PBS 3.x.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-04 | ISO and keyring checksums fetched from enterprise.proxmox.com; Packages index of pbs-no-subscription read | as listed above |
| 2026-12-04 | pbs-exporter v0.11.0 asset downloaded, SHA-256 computed | equal to its checksums.txt |
| 2026-12-04 | `tests/pbs.py` exercises the commands above on a fake proxmox-backup-manager | pass; not verified against a live PBS |
