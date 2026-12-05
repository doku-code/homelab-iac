---
id: GUIDE-proxmox-backup-server-on-truenas-install-configure-register
title: "Proxmox Backup Server on TrueNAS: install, configure, register, restore test and recover"
summary: How the PBS VM on TrueNAS is built from the repository (VM file, unattended ISO, role pbs), registered on doku-lab, monitored, restore-tested and recovered; coverage table and the lead's deployment checklist
type: guide
status: current
importance: 4
created: 2026-12-04
updated: 2026-12-05
tags: [guide, pbs, backup, truenas, proxmox, recovery]
topics: [pbs, backup, restore-test, truenas-vm, recovery-bundle, monitoring]
related: [TASK-066, TASK-065, TASK-067, TASK-058, ADR-024, ADR-004, ADR-012, ADR-017, ADR-020, REF-proxmox-backup-server-4-2-unattended-installation-proxmox-ba, GUIDE-adding-a-service, GUIDE-disposable-vm]
source_paths: [services/truenas/vms/pbs.yaml, scripts/truenas-vms.py, services/pbs/pbs.yaml, services/pbs/answer.toml.j2, services/pbs/first-boot.sh, services/pbs/backup-jobs.yaml, scripts/pbs-iso.py, ansible/roles/pbs, ansible/playbooks/configure-pbs.yml, ansible/inventories/pbs.yml, scripts/pbs-proxmox.py, scripts/pbs-restore-test.py, tests/pbs.py, tests/truenas-vms.py, Makefile]
---

# Proxmox Backup Server on TrueNAS

The backups of the doku-lab cluster's guests go to Proxmox Backup Server (PBS) 4.2, a VM run by TrueNAS itself
([TASK-066](../../tasks/TASK-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten.md), decisions in
[ADR-024](../decisions/ADR-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien.md)). Everything that makes
it is in the repository; facts about PBS and its tools, with versions and sources, are in the
[reference](../reference/external/proxmox-backup-server-4-2-unattended-installation-proxmox-ba.md).

| What | Where |
|---|---|
| Name, address | `pbs.doku-lab.net` (edge pair, LAN only) → `https://192.168.0.15:8007`; the previous PBS's address (NetBox: VM `pbs`, cluster `truenas`, reserved) |
| VM | `services/truenas/vms/pbs.yaml`: 2 vCPU (host CPU), 4 GiB, UEFI, autostart; virtio disks on `apps-pool/vms/pbs-os` (32 GiB, serial `PBS-OS`) and `backup-pool/pbs-datastore` (500 GiB, serial `PBS-DATASTORE`, attached after the installation); virtio NIC on `bond0` (macvtap: the API offers no bridge; the NAS itself cannot reach the VM, nothing needs it to); CD-ROM `/mnt/backup-pool/media/template/iso/pbs-installer.iso` |
| Shared values | `services/pbs/pbs.yaml` (address, gateway, DNS, MAC, ISO and checksum, the assistant's container) |
| Installation | `services/pbs/answer.toml.j2` + `services/pbs/first-boot.sh`, prepared by `scripts/pbs-iso.py` |
| Configuration | `ansible/roles/pbs`, `ansible/playbooks/configure-pbs.yml`, `ansible/inventories/pbs.yml` |
| Cluster side | `services/pbs/backup-jobs.yaml`, `scripts/pbs-proxmox.py` |
| Restore test | `scripts/pbs-restore-test.py` |
| Secrets | Phase `/pbs`: `PBS_ROOT_PASSWORD`, `PBS_ROOT_SSH_PUBLIC_KEY`, `PBS_ROOT_SSH_PRIVATE_KEY` (base64), `PBS_DOKU_LAB_TOKEN_SECRET`; `/authentik`: `SSO_PBS_CLIENT_SECRET` |
| Offline checks | `make pbs-check` (`tests/pbs.py`, `tests/truenas-vms.py`, playbook syntax) |

## The VM as a file

`scripts/truenas-vms.py` (`make truenas-vms-plan|apply|start`) compares `services/truenas/vms/*.yaml` with TrueNAS
through its JSON-RPC API (the client of `services/observability/truenas-exporter.py`, key in `/truenas`) and only calls
methods of the installed API (TrueNAS 25.10.7): `vm.query`, `vm.create`, `vm.update`, `vm.device.create`,
`vm.device.disk_choices`, `vm.device.nic_attach_choices`, `filesystem.stat`, `vm.start`. It creates a missing VM and
missing devices and updates VM settings; it never deletes a VM or a device and leaves a VM without a file alone. That API
has no method to change or remove a device: a device that differs is reported as *manual* (change it in the TrueNAS
interface); the plan ends with 1 and `apply` changes nothing at all until it matches. A disk is an existing zvol
(TASK-065 creates them), never one another VM uses. `attach: after-install` keeps the datastore disk away from the
installer: it is attached only with `TRUENAS_VMS_INSTALLED=yes`, to an existing, stopped VM.

A VM this tool manages ends its description with `Managed by scripts/truenas-vms.py` (each file's description carries
it, so a VM it creates has it). A VM of the same name without it is reported and left alone, and the run stops: NetBox
still records an older `pbs` on TrueNAS, and whatever has that name now is not taken over by accident. Rename or remove
it in TrueNAS after checking its disks, or take it over deliberately with `TRUENAS_VMS_ADOPT=yes` (`--adopt`): the
settings and the marker are written, missing devices attached, its own devices left as they are.

The VM has a SPICE display bound to the NAS's loopback, reached through the TrueNAS interface (*Virtualization → pbs →
Display*): the installer's progress and, after the first boot, the SSH host key fingerprints on the login screen.

## Unattended installation

The answer file installs on the disk whose serial is `PBS-OS` (ext4 on LVM, 2 GiB swap), sets the static address on
the card whose name is `enx00a098660015` (the fixed MAC), the root password as a SHA-512 hash, root's SSH key, and
powers the VM off when done (`reboot-mode = "power-off"`). There is no size filter in the installer; the serial and the
late attachment are the two guards. The first boot writes the SSH host key fingerprints to the console's login screen,
the second channel for pinning the host key (`make pbs-hostkey`).

Where the ISO lives: `scripts/pbs-iso.py` writes the prepared ISO to `.local/pbs/pbs-installer.iso` on the workstation
(with `.local/pbs/answer.toml`, mode 0600, and the checked official ISO `.local/pbs/proxmox-backup-server_4.2-1.iso`).
The lead copies it to the installation media dataset `backup-pool/media` (TASK-065, a Proxmox NFS storage, hence
`template/iso/`): `/mnt/backup-pool/media/template/iso/pbs-installer.iso`, the VM's CD-ROM. It holds the root password's
hash and root's public key, and every Proxmox host mounts that dataset: as soon as the installer has powered the VM off,
the official ISO overwrites it under the same name (the CD-ROM keeps pointing at an existing file; the system disk boots
first), before the VM starts again, and the local prepared ISO and answer file are deleted.

## Configuration (role pbs)

- **Repository**: `pbs-no-subscription`; the enterprise one disabled (`Enabled: false`), not removed.
- **Datastore disk**: `/dev/disk/by-id/virtio-PBS-DATASTORE`, examined by `files/datastore-disk.sh` (changes nothing):
  refused if it is any disk the root filesystem lives on (`lsblk -rnso NAME,TYPE` of the root device, through LVM and
  partitions) or smaller than 400 GiB, or if it cannot be read. It is *empty* only when `blkid -p` exits 2 with nothing
  on standard error **and** `wipefs` lists no signature; only then `mkfs.xfs -L pbs-datastore` (never `-f`: mkfs.xfs
  itself refuses a device with a signature the probes missed). A disk carrying our own XFS label is mounted; anything
  else, or any probe error, stops the run. Mounted by UUID at `/mnt/datastore/main` (fstab,
  `defaults`: garbage collection uses access times); the empty mount point is immutable (`chattr +i`), so a missing disk
  makes backups fail instead of filling the system disk.
  **Why XFS**: inodes are allocated as needed (65,536 chunk directories plus one file per chunk never exhaust them), no
  `lost+found` in the datastore directory, and `mkfs` finishes at once where ext4's lazy initialisation keeps writing to
  the single USB disk for hours; PBS supports ext4, XFS and ZFS alike (ZFS inside a zvol would be copy-on-write twice).
- **Datastore `main`**: garbage collection `sun 05:30`; prune job `main-retention` `daily 04:30`, keep-last 3, daily 7,
  weekly 4, monthly 3, root namespace only; namespace `restore-test` with its own prune (keep-last 1); verify job
  `main-verify` `daily 06:00`, new snapshots and every snapshot older than 30 days. A reinstalled server finding chunks
  on the disk takes the datastore over (`--reuse-datastore`), it never empties it.
- **Identities**: `doku-lab@pbs` and its token `doku-lab@pbs!pve`, `DatastoreBackup` on `/datastore/main` for both
  (a token's rights are the intersection). The token's secret is printed once by PBS, written by the role to
  `.local/pbs/new-secrets.env` on the workstation, put into Phase `/pbs` by `make pbs-configure` and the file removed.
  Tokens are generated last (after the jobs, realm and notifications), then granted their rights; if anything fails after
  a token was generated, its secret is still written to that file before the run stops, and `make pbs-configure` stores
  it even when the playbook failed (the file stays if storing fails). Before anything is generated the role checks that
  the run has `/pbs` loaded and that no earlier run left unstored secrets in the file. A token that exists while the
  store holds no secret for it (said explicitly: `stored: false` when `PBS_DOKU_LAB_TOKEN_SECRET` is not in the run's
  environment) is replaced and the plan says so; afterwards the cluster needs the new secret
  (`make pbs-proxmox-apply … PBS_PROXMOX_SET_PASSWORD=yes`).
  `metrics@pbs!exporter` has `Audit` on `/`; its secret stays on the server (`/etc/pbs-exporter/env`), replaced if lost.
  `root@pam` is never touched by the role.
- **Sign-in** (ADR-017): realm `authentik` (OpenID Connect, client `pbs`, `preferred_username`, autocreate); blueprint
  `services/authentik/blueprints/homelab-pbs.yaml`, open to `homelab-admins`. PBS has no group claim: a person signing in
  for the first time has no rights until root grants them (`pbs_admins: [<username>@authentik]` in the role's variables,
  or `proxmox-backup-manager acl update / Admin --auth-id <username>@authentik`). Root keeps its password. Without
  `SSO_PBS_CLIENT_SECRET` in the environment (`/authentik` not loaded, e.g. while the store itself is being recovered)
  the realm is left as it is with a warning, and root@pam (password, SSH key) is the way in.
- **Notifications**: webhook target `alertmanager` (`http://192.168.0.55:9093/api/v2/alerts`, alert `PBSJobFailed`) and
  matcher `failures` (severity `error`): failed garbage collection, prune, verify and sync jobs reach Discord through
  Alertmanager. The cluster's failed backup jobs take the same path (`backup-failures` matcher, `type=vzdump`). The
  observability VM's firewall lets the PBS and the Proxmox hosts reach port 9093 only (`observability_alert_senders`).
- **Exporter**: pbs-exporter 0.11.0 (checksum pinned, Renovate) on port 10019, readable only by
  `infra-observability-01` (nftables table `homelab`).

All PBS objects go through `files/pbs-apply.py` on the server: created when missing, updated when a managed key differs,
never removed; `PBS_ANSIBLE_ARGS=--check` lists the actions without changing anything.

## The cluster side

`scripts/pbs-proxmox.py` (`make pbs-proxmox-plan|apply`) runs as root over SSH on pve-management (ADR-024): storage `pbs`
(all nodes) and `pbs-restore-test` (namespace `restore-test`, pve-lab only), `keep-all=1` (retention is the server's);
the fingerprint is read on the server over SSH (`proxmox-backup-manager cert info --output-format json`, or
`openssl x509 -in /etc/proxmox-backup/proxy.pem -noout -fingerprint -sha256` when that has no JSON form) and must equal
the certificate the server presents on 8007, otherwise nothing is written. An existing storage of that name that points
at another server, datastore or user is refused, never repointed. Every create or update of a storage writes the token
secret too (it cannot be read back); `PBS_PROXMOX_SET_PASSWORD=yes` writes it when nothing else differs. Jobs not in the
file are left alone; nothing is removed.

Where secrets travel: from the workstation, the token secret goes to pve-management on SSH's standard input, never on a
command line of the workstation; there `pvesm` takes it as an argument (`--password`), so it is briefly in that root-only
host's process list. On PBS, the OpenID client secret reaches `pbs-apply` through its environment and
`proxmox-backup-manager openid create|update` as an argument; generated token secrets are printed by
`proxmox-backup-manager` to the helper, which returns them to Ansible (`no_log`). The secret store's values reach the
workstation's commands through `scripts/secrets.py run` (environment), the root SSH key through a mode-0600 file removed
after each run.

### Coverage

| Job | Schedule | Guests | Provisioned |
|---|---|---|---|
| `pbs-recovery-daily` | daily 01:30 | 100 mgmt-control-01 (holds the only state of pve-management-control), 302 deploy-runner-01, 306/307 ts-router-01/02, 308 mgmt-secrets-01, 309 mgmt-vault-01, 350 storage-01, 354 infra-identity-01, 355 infra-observability-01, 361/362/363 pg-01..03, 370/371 dns-01/02, 372/373 infra-edge-01/02, 390 home-assistant-01 | 421 GiB (17 guests) |
| `pbs-media-daily` | daily 03:00 | 381 jellyfin, 382 seerr, 383 radarr, 384 sonarr, 385 prowlarr | 64 GiB, 10.7 GiB used |
| `pbs-k3s-weekly` | Sunday 02:30 | 310/311/312 k3s-server-01..03 (rebuilt from Git and PostgreSQL; a weekly image shortens a full-cluster recovery) | 192 GiB |
| excluded | | 303 ci-runner-01 (rebuilt from code, caches only); 501 w11-game, 502 w11-dev, 700 w10-d2services, 701 w10-d2farmers: stopped Windows VMs, 788 GiB provisioned on a 500 GiB datastore, the operator's own; a one-off `vzdump` when one is needed | 836 GiB |

`tests/pbs.py` fails when a guest of the 30 is missing, listed twice, or excluded without a reason.

### Datastore estimate

PBS stores only used, compressed (zstd) and deduplicated chunks. Containers report their use (5.2 GiB for the five in
the daily job); VMs do not without their agent's file system data, so their use is estimated: mgmt-control-01 30-50 GiB,
infra-observability-01 15-30, home-assistant-01 8-15, nine headless Debian VMs 4-8 each, k3s servers 10-20 each.

| Part | Estimate on the datastore |
|---|---|
| First full of the daily jobs (94-172 GiB used, ~0.6 after compression and deduplication of the Debian guests) | 60-110 GiB |
| Media containers | ~7 GiB |
| k3s servers, first full | 20-40 GiB |
| Changes kept by the retention (7 daily, 4 weekly, 3 monthly points; metrics, logs and PostgreSQL churn most) | 50-140 GiB |
| **Total after three months** | **140-300 GiB of 500 (28-60 %)** |

Measure instead of trusting this: `pbs_used / pbs_size` on the Grafana explore page after two weeks; the alerts fire at
80 % and 90 %. If the use crosses 70 %, shorten the k3s job or the monthly points before adding the Windows VMs to
anything.

## Monitoring and alerts

`services/observability/infrastructure.alloy` scrapes the exporter (job `pbs`, allow-listed metrics) and
`services/observability/alerts.yml` group `backups` raises: `PBSDown` (critical, 10 min), `PBSDatastoreAbove80`
(warning), `PBSDatastoreAbove90` (critical), `PBSBackupMissing` (a daily-job guest without a backup for 36 h),
`PBSWeeklyBackupMissing` (k3s servers, 8 days), `PBSJobFailed` (a job's last run failed). A guest that never had a
backup is not caught by `PBSBackupMissing`; its job's failure notification is (the cluster's matcher). The Homepage card
`pbs-service` shows whether the interface answers.

## Restore test

`make pbs-restore-test PBS_RESTORE_TEST_APPROVED=yes PBS_RESTORE_SOURCE=90N` (`scripts/pbs-restore-test.py`), with a
disposable VM running (`make disposable-vm-up`, [guide](disposable-vm.md)):

1. writes a random marker into the disposable VM through its guest agent;
2. backs it up to `pbs-restore-test` (namespace `restore-test`);
3. integrity: `proxmox-backup-manager verify main --ns restore-test` on the server, then the snapshot's verification
   state must be `ok` as the cluster lists it;
4. restores it as VMID 999 `pbs-restore-test` on pve-lab (`--unique`, network card `link_down=1`: the copy has the
   source's address), boots it, waits for its agent, reads the marker back and compares;
5. removes the copy (only VMID 999, only if this run created it and it carries the copy's or the source's name).

It prints one JSON result (checks `backup`, `verify`, `restore`, `boot`, `marker`, `cleanup`) to record as the task's
evidence. Exit 0 passed, 2 refused (source not 901-904 or not running, 999 exists), 4 a check failed, 1 a tool failed.
Run it after every PBS upgrade and at least monthly; a full-size restore of a real guest is a separate, manual exercise.

## Recovery

What must exist outside PBS, and where it lives:

| Item | Where | Why it is enough |
|---|---|---|
| The way to rebuild the server | Git (this guide's files) | VM file, ISO preparation, role, jobs |
| Root password, root SSH key, the cluster's token secret | Phase `/pbs`, **and the recovery bundle once `/pbs` is a bootstrap path** (proposed below; until then Phase only) | Phase is a guest backed up here: rebuilding PBS must not need Phase |
| Authentik client secret | Phase `/authentik` | not needed to rebuild: without it the sign-in realm is left alone and root@pam is the way in |
| Datastore encryption key | none: no client-side encryption ([ADR-024](../decisions/ADR-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien.md)) | nothing to lose |
| Server configuration copy | `make pbs-config-backup` → `.local/pbs/config-<date>.tar.gz` on the workstation (holds secrets: never committed) | everything in it is also rebuilt by the role; the copy shortens a rebuild and keeps the token hashes |
| The chunks | the zvol `backup-pool/pbs-datastore` | survives a lost system disk; the single USB disk is the open risk below |

**Proposed change, the lead's to apply** (secret architecture, ADR-004): add `"/pbs"` to `bootstrap_paths` in
`doku-secrets.toml` line 12 (`bootstrap_paths = ["/pve-management", "/postgresql", "/k3s", "/ingress", "/phase", "/pbs"]`),
to the same default in `scripts/secrets.py` (its `bootstrap_paths`, which `tests/secrets.py` `cli_settings()` compares
with the file; this worker could not open that script), and to the expected tuple in `tests/secrets.py` line 218; then
`scripts/secrets.py recovery-export` (with `AGE_RECIPIENTS_FILE`) writes a bundle that holds `/pbs`. `/pbs` holds four
values (`PBS_ROOT_PASSWORD`, `PBS_ROOT_SSH_PUBLIC_KEY`, `PBS_ROOT_SSH_PRIVATE_KEY`, `PBS_DOKU_LAB_TOKEN_SECRET`).

Which case needs what:

- **Phase lost, PBS running**: the cluster's storage `pbs` keeps its own copy of the token secret
  (`/etc/pve/priv/storage/pbs.pw` on the cluster): restore `mgmt-secrets-01` (VM 308) from the cluster (*Backup* of
  the VM, or `qmrestore` on its node) without Phase. Nothing here needs the store.
- **PBS system disk lost, Phase running** (the datastore zvol intact): recreate `apps-pool/vms/pbs-os` (TASK-065), then
  checklist steps 2 to 9. The role finds the labelled XFS on the datastore disk, mounts it and takes the datastore over
  without emptying it (`--reuse-datastore`). The tokens are gone with `/etc/proxmox-backup`: the role generates new ones
  and `make pbs-configure` stores them; then `make pbs-proxmox-apply … PBS_PROXMOX_SET_PASSWORD=yes` writes the new
  fingerprint and secret to both storages.
- **PBS system disk and Phase both lost**: the same steps with the recovery bundle as the store (`/pbs` from the bundle,
  as the handoff describes for Phase itself; `/truenas` is not in the bundle: do the TrueNAS steps 3 to 5 in its
  interface with the values of `services/truenas/vms/pbs.yaml`). `make pbs-configure` runs without `/authentik` (the
  realm is left alone); the new token secret cannot be stored in the bundle, so it stays in `.local/pbs/new-secrets.env`
  (the target says so and keeps the file). `make pbs-proxmox-apply` takes the token secret from that file while it
  exists (newer than any store), so the cluster gets the new one; restore Phase from the storage `pbs`, then store it:
  ```sh
  scripts/secrets.py run /pbs -- make pbs-proxmox-apply PBS_PROXMOX_APPROVED=yes PBS_PROXMOX_SET_PASSWORD=yes  # recovery store selected
  # restore VM 308 (Phase) from the storage pbs; select Phase again as the store, then:
  scripts/secrets.py set /pbs < .local/pbs/new-secrets.env && rm -f .local/pbs/new-secrets.env
  ```

**Open risk**: one USB disk holds every backup; a second copy (another disk on the NAS, or a PBS sync job to Garage with
server-side encryption) is follow-up work.

## Service integration

| Integration | State |
|---|---|
| Homepage card and health | `pbs-service` (Infrastructure), `HEALTH_CARDS`, `sources.json` check of `https://192.168.0.15:8007/` |
| DNS, TLS, route | `pbs.doku-lab.net` → edge pair (existing answer), route LAN only, backend certificate self-signed (`tls: insecure`); the cluster pins the fingerprint |
| Authentication | blueprint `homelab-pbs`, `PBS` in `AUTHENTIK_CLIENTS`, `tests/authentik.py`, `scripts/sso-check.py pbs`; root@pam kept |
| Credentials | Phase `/pbs`, `/authentik` |
| Data services | none (PBS keeps its own configuration files; no database, cache or object store) |
| NetBox | VM `pbs` on cluster `truenas`, `192.168.0.15/24`: status `offline` → `active` after deployment (checklist step 12) |
| Monitoring and alerting | exporter, six alerts, failed-job notifications |
| Backup and recovery | the section above |
| Renovate | `pbs_exporter_version` annotated; the ISO and the assistant's version are bumped by hand with their checksums |

## Runbook

- **A backup job failed** (Discord `PBSJobFailed` or the cluster's `vzdump` failure): the task log on pve-management
  (*Datacenter → Backup*, or `pvesh get /cluster/tasks`) and on PBS (*Tasks*). Datastore full → run the prune job now
  (*Datastore main → Prune & GC Jobs → Run now*), then `proxmox-backup-manager garbage-collection start main`.
- **PBSDown**: the VM in TrueNAS (*Virtualization*); its console; `systemctl status proxmox-backup-proxy`. If the
  datastore is not mounted, `findmnt /mnt/datastore/main` and the disk in TrueNAS.
- **Verify failed**: the snapshot shows *failed* in the datastore view; the next backup of that guest writes the bad
  chunks again. Run `proxmox-backup-manager verify main` after it; a repeated failure points at the USB disk (TrueNAS pool
  status, scrub).
- **Certificate renewed or server rebuilt**: `make pbs-proxmox-plan` shows the fingerprint change; apply it.
- **Upgrade**: `apt full-upgrade` on PBS within 4.x (the role refuses another major version), then the restore test.

## Deployment checklist (the lead, in order)

Prerequisites: this change merged; TASK-065 applied (`make truenas-storage-apply`: zvols `apps-pool/vms/pbs-os` and
`backup-pool/pbs-datastore`, dataset `backup-pool/media` with `template/iso/` in it); no VM named `pbs` on TrueNAS, or
one deliberately adopted (step 3); Docker on the workstation; SSH to TrueNAS as its administrator for the two copies.
The prepared ISO exists from step 2 until step 4, on the workstation and on the NAS, and nowhere afterwards.

```sh
# 1. Secrets: root password and SSH key (/pbs), the Authentik client (/authentik), then the blueprint.
make pbs-secrets PBS_SECRETS_APPROVED=yes
#    prints: what ensure-secrets created or kept for PBS_ROOT_PASSWORD, then "/pbs: SSH key pair created" (or
#    "…exists, kept"); "/pbs could not be read (exit N): nothing created" means the store failed: fix that first.
make authentik-secrets AUTHENTIK_SECRETS_APPROVED=yes
scripts/secrets.py run /authentik /postgresql -- make authentik-deploy AUTHENTIK_DEPLOY_APPROVED=yes

# 2. The prepared ISO, in .local/pbs/ (official ISO checked against its SHA-256, answer file 0600, assistant in a
#    pinned container), then onto the media dataset as the VM's CD-ROM.
scripts/secrets.py run /pbs -- make pbs-iso
#    prints: ".local/pbs/pbs-installer.iso: sha256 <hex>" and "next: copy it to the NAS as /mnt/backup-pool/media/…"
scp .local/pbs/pbs-installer.iso <truenas-admin>@192.168.0.13:/mnt/backup-pool/media/template/iso/pbs-installer.iso

# 3. The VM without its datastore disk: plan, apply, start. The installer runs unattended (~10 min; watch it on the
#    VM's display: TrueNAS → Virtualization → pbs → Display) and powers the VM off when done.
scripts/secrets.py run /truenas -- make truenas-vms-plan TRUENAS_VMS=pbs
#    prints: "pbs: to create (2 vCPU, 4096 MiB)", four devices "to attach (order 1000…1004)", the datastore disk
#    "attached after the installation (run again with --installed)". "exists … and is not managed here" means another
#    VM has the name: check it, then rename it in TrueNAS or add TRUENAS_VMS_ADOPT=yes to plan and apply.
scripts/secrets.py run /truenas -- make truenas-vms-apply TRUENAS_VMS=pbs TRUENAS_VMS_APPROVED=yes
#    prints: the plan, "pbs: created (id N)", "pbs: attached …" for each device; exit 0
scripts/secrets.py run /truenas -- make truenas-vms-start TRUENAS_VMS=pbs TRUENAS_VMS_APPROVED=yes
#    prints: "pbs: started (console: the VM's display in the TrueNAS interface)". Wait until TrueNAS shows it stopped.

# 4. Installed and powered off: the official ISO replaces the prepared one under the same name before anything starts
#    the VM again (the CD-ROM must point at an existing file; the hash and key leave the shared dataset), and the
#    local prepared ISO and answer file go.
scp .local/pbs/proxmox-backup-server_4.2-1.iso <truenas-admin>@192.168.0.13:/mnt/backup-pool/media/template/iso/pbs-installer.iso
ssh <truenas-admin>@192.168.0.13 sha256sum /mnt/backup-pool/media/template/iso/pbs-installer.iso
#    prints: 2fb299deac3929253712c9c3dfc9237edbe70af83c8848467616b771a1d5453e (the official ISO, services/pbs/pbs.yaml)
rm -f .local/pbs/pbs-installer.iso .local/pbs/answer.toml

# 5. Attach the datastore disk to the stopped VM, start it again.
scripts/secrets.py run /truenas -- make truenas-vms-plan TRUENAS_VMS=pbs TRUENAS_VMS_INSTALLED=yes
#    prints: "pbs: exists (id N, STOPPED)" and "device DISK /dev/zvol/backup-pool/pbs-datastore: to attach (order 1003)"
scripts/secrets.py run /truenas -- make truenas-vms-apply TRUENAS_VMS=pbs TRUENAS_VMS_INSTALLED=yes TRUENAS_VMS_APPROVED=yes
scripts/secrets.py run /truenas -- make truenas-vms-start TRUENAS_VMS=pbs TRUENAS_VMS_APPROVED=yes

# 6. Pin the host key: compare with the fingerprints the first boot wrote on the VM's login screen (its display).
make pbs-hostkey
#    prints: the ED25519 fingerprint, asks "Type yes to pin it", then "pinned"

# 7. Record the installed version (evidence), then configure: check mode first, then for real.
scripts/secrets.py run /pbs -- sh -c 'umask 077; k="$(mktemp)"; printf %s "$PBS_ROOT_SSH_PRIVATE_KEY" | base64 -d > "$k"; ssh -i "$k" root@192.168.0.15 proxmox-backup-manager versions; rm -f "$k"'
#    prints: proxmox-backup-server 4.2.x running version …
scripts/secrets.py run /pbs /authentik -- make pbs-configure PBS_CONFIGURE_APPROVED=yes PBS_ANSIBLE_ARGS=--check
#    prints: the disk examination ("state": "empty"), "No secret in the store for doku-lab@pbs!pve … generated or
#    replaced", and under "Show what changed" the list of actions (create datastore main …, generate token …);
#    nothing is changed. A refusal of the disk ("…; nothing formatted") stops here.
scripts/secrets.py run /pbs /authentik -- make pbs-configure PBS_CONFIGURE_APPROVED=yes
#    prints: the same actions done, then "new token secrets stored under /pbs". Run it again: "Show what changed" is [].

# 8. Observability: scrape, alert rules, port 9093 for the PBS and Proxmox hosts (review the diff first).
scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes OBSERVABILITY_ANSIBLE_ARGS=--check
scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes

# 9. The cluster: plan (the fingerprint check), apply, plan again.
scripts/secrets.py run /pbs -- make pbs-proxmox-plan
#    prints: "storage pbs: to create on 192.168.0.15 (main)", the same for pbs-restore-test, three "job …: to create",
#    "notification target alertmanager: to create", "notification matcher backup-failures: to create"
scripts/secrets.py run /pbs -- make pbs-proxmox-apply PBS_PROXMOX_APPROVED=yes
#    prints: the plan, then "storage-create pbs: done" … "matcher-create backup-failures: done"; exit 0
scripts/secrets.py run /pbs -- make pbs-proxmox-plan
#    prints: "storage pbs: no change", "job …: no change" for each: nothing left

# 10. Edge route (LAN only) and Homepage card; the sign-in check.
scripts/secrets.py run /ingress -- make edge-configure EDGE_CONFIGURE_APPROVED=yes
scripts/secrets.py run / /homepage -- make homepage-deploy HOMEPAGE_DEPLOY_APPROVED=yes
scripts/secrets.py run /authentik -- .venv/bin/python scripts/sso-check.py pbs

# 11. First backups: a small one by hand (or wait for 01:30), then the restore test with a disposable VM.
ssh root@192.168.0.10 pvesh create /nodes/pve-compute/vzdump --vmid 309 --storage pbs --mode snapshot
make disposable-vm-up DISPOSABLE_VM_APPROVED=yes DISPOSABLE_OWNER=lead DISPOSABLE_TTL=24h
scripts/secrets.py run /pbs -- make pbs-restore-test PBS_RESTORE_TEST_APPROVED=yes PBS_RESTORE_SOURCE=901
#    prints: one JSON line, checks backup/verify/restore/boot/marker "ok", cleanup "removed", exit_code 0
make disposable-vm-down DISPOSABLE_VM_APPROVED=yes DISPOSABLE_NAME=lab-disp-01
scripts/secrets.py run /pbs -- make pbs-config-backup
#    prints: "<sha256>  .local/pbs/config-<date>.tar.gz"

# 12. NetBox: in services/netbox/inventory.yaml set the VM pbs to status active, address_status active and a new
#     description; run `.venv/bin/python scripts/netbox-sync.py doku-config`, update the two lines of tests/netbox.py
#     that expect "offline"/"reserved"; then plan and apply.
scripts/secrets.py run /netbox -- make netbox-plan
scripts/secrets.py run /netbox -- make netbox-apply NETBOX_APPLY_APPROVED=yes
```

After step 11, record in TASK-066: the PBS version, the plans' outputs, the restore test's JSON, the first job's
duration and `pbs_used` after a week.
