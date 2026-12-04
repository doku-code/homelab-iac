---
id: GUIDE-proxmox-backup-server-on-truenas-install-configure-register
title: "Proxmox Backup Server on TrueNAS: install, configure, register, restore test and recover"
summary: How the PBS VM on TrueNAS is built from the repository (VM file, unattended ISO, role pbs), registered on doku-lab, monitored, restore-tested and recovered; coverage table and the lead's deployment checklist
type: guide
status: current
importance: 4
created: 2026-12-04
updated: 2026-12-04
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
| VM | `services/truenas/vms/pbs.yaml`: 2 vCPU (host CPU), 4 GiB, UEFI, autostart; virtio disks on `apps-pool/vms/pbs-os` (32 GiB, serial `PBS-OS`) and `backup-pool/pbs-datastore` (500 GiB, serial `PBS-DATASTORE`, attached after the installation); virtio NIC on `bond0` (macvtap: the API offers no bridge; the NAS itself cannot reach the VM, nothing needs it to); CD-ROM `/mnt/backup-pool/install-media/template/iso/pbs-installer.iso` |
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
interface) and the run ends with 1. A disk is an existing zvol (TASK-065 creates them), never one another VM uses.
`attach: after-install` keeps the datastore disk away from the installer: it is attached only with
`TRUENAS_VMS_INSTALLED=yes`, to an existing, stopped VM.

## Unattended installation

The answer file installs on the disk whose serial is `PBS-OS` (ext4 on LVM, 2 GiB swap), sets the static address on
the card whose name is `enx00a098660015` (the fixed MAC), the root password as a SHA-512 hash, root's SSH key, and
powers the VM off when done (`reboot-mode = "power-off"`). There is no size filter in the installer; the serial and the
late attachment are the two guards. The first boot writes the SSH host key fingerprints to the console's login screen,
the second channel for pinning the host key (`make pbs-hostkey`). The prepared ISO holds the hash and the public key:
once the server is installed it is overwritten on the NAS by the official ISO, under the same name (the VM's CD-ROM
must keep pointing at an existing file, and the disk boots first).

## Configuration (role pbs)

- **Repository**: `pbs-no-subscription`; the enterprise one disabled (`Enabled: false`), not removed.
- **Datastore disk**: `/dev/disk/by-id/virtio-PBS-DATASTORE`, refused if it is the system disk or smaller than 400 GiB.
  `blkid -p` must find nothing at all (no filesystem, no partition table) before `mkfs.xfs -L pbs-datastore`; a disk
  carrying our own XFS label is mounted, anything else stops the run. Mounted by UUID at `/mnt/datastore/main` (fstab,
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
  `metrics@pbs!exporter` has `Audit` on `/`; its secret stays on the server (`/etc/pbs-exporter/env`), replaced if lost.
  `root@pam` is never touched by the role.
- **Sign-in** (ADR-017): realm `authentik` (OpenID Connect, client `pbs`, `preferred_username`, autocreate); blueprint
  `services/authentik/blueprints/homelab-pbs.yaml`, open to `homelab-admins`. PBS has no group claim: a person signing in
  for the first time has no rights until root grants them (`pbs_admins: [<username>@authentik]` in the role's variables,
  or `proxmox-backup-manager acl update / Admin --auth-id <username>@authentik`). Root keeps its password.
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
the fingerprint is read on the server over SSH (`proxmox-backup-manager cert info`) and must equal the certificate the
server presents on 8007, otherwise nothing is written; the token secret travels on standard input. Jobs not in the file
are left alone; nothing is removed.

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
| Root password, root SSH key, the cluster's token secret | Phase `/pbs`, and the recovery bundle (**proposed**: `/pbs` in `bootstrap_paths` of `doku-secrets.toml`) | Phase itself is a guest backed up here: restoring it must not need Phase |
| Datastore encryption key | none: no client-side encryption (ADR-024) | nothing to lose |
| Server configuration copy | `make pbs-config-backup` → `.local/pbs/config-<date>.tar.gz` on the workstation (holds secrets: never committed) | everything in it is also rebuilt by the role; the copy shortens a rebuild and keeps the token hashes |
| The chunks | the zvol `backup-pool/pbs-datastore` | survives a lost system disk; the single USB disk is the open risk below |

**Rebuild after a lost system disk** (the datastore zvol intact): recreate `apps-pool/vms/pbs-os` (TASK-065), steps 3-9
of the checklist; the role mounts the existing XFS (its label is checked) and takes the datastore over without emptying
it; new tokens come back, `make pbs-proxmox-apply` sees the new fingerprint and the storage is updated (for the new
token secret run `pvesm set pbs --password` on pve-management with the value from `/pbs`).
**Without Phase**: the same four `/pbs` values come from the recovery bundle (`scripts/secrets.py recovery-export`),
and Phase is the first guest to restore. **Open risk**: one USB disk holds every backup; a second copy (another disk on
the NAS, or a PBS sync job to Garage with server-side encryption) is follow-up work.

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

Prerequisites: this change merged; TASK-065 applied (zvols `apps-pool/vms/pbs-os` and `backup-pool/pbs-datastore`, the
installation media dataset at `/mnt/backup-pool/install-media`, mounted on the NAS). Docker on the workstation.

```sh
# 1. Secrets: root password and SSH key (/pbs), Authentik client secret (/authentik), then the blueprint.
make pbs-secrets PBS_SECRETS_APPROVED=yes
make authentik-secrets AUTHENTIK_SECRETS_APPROVED=yes
scripts/secrets.py run /authentik /postgresql -- make authentik-deploy AUTHENTIK_DEPLOY_APPROVED=yes

# 2. The installation ISO, then onto the NAS (TrueNAS shell or SCP as its administrator; the path of pbs.yaml).
scripts/secrets.py run /pbs -- make pbs-iso
scp .local/pbs/pbs-installer.iso <truenas-admin>@192.168.0.13:/mnt/backup-pool/install-media/template/iso/pbs-installer.iso

# 3. The VM without its datastore disk: plan, apply, start. The installer powers the VM off when done (~10 min).
scripts/secrets.py run /truenas -- make truenas-vms-plan TRUENAS_VMS=pbs
scripts/secrets.py run /truenas -- make truenas-vms-apply TRUENAS_VMS=pbs TRUENAS_VMS_APPROVED=yes
scripts/secrets.py run /truenas -- make truenas-vms-start TRUENAS_VMS=pbs TRUENAS_VMS_APPROVED=yes

# 4. Installed and powered off: attach the datastore disk, start again.
scripts/secrets.py run /truenas -- make truenas-vms-plan TRUENAS_VMS=pbs TRUENAS_VMS_INSTALLED=yes
scripts/secrets.py run /truenas -- make truenas-vms-apply TRUENAS_VMS=pbs TRUENAS_VMS_INSTALLED=yes TRUENAS_VMS_APPROVED=yes
scripts/secrets.py run /truenas -- make truenas-vms-start TRUENAS_VMS=pbs TRUENAS_VMS_APPROVED=yes

# 5. Replace the prepared ISO on the NAS by the official one (same name): the hash and key leave the NAS.
scp .local/pbs/proxmox-backup-server_4.2-1.iso <truenas-admin>@192.168.0.13:/mnt/backup-pool/install-media/template/iso/pbs-installer.iso
rm -f .local/pbs/pbs-installer.iso .local/pbs/answer.toml

# 6. Pin the host key: compare with the fingerprint on the VM's console (TrueNAS → Virtualization → pbs → Display).
make pbs-hostkey
ssh-keygen -F 192.168.0.15 >/dev/null && echo pinned

# 7. Record the installed version (evidence), then configure: check mode first, then for real.
scripts/secrets.py run /pbs -- sh -c 'umask 077; printf %s "$PBS_ROOT_SSH_PRIVATE_KEY" | base64 -d > .local/pbs/id && ssh -i .local/pbs/id root@192.168.0.15 proxmox-backup-manager versions; rm -f .local/pbs/id'
scripts/secrets.py run /pbs /authentik -- make pbs-configure PBS_CONFIGURE_APPROVED=yes PBS_ANSIBLE_ARGS=--check
scripts/secrets.py run /pbs /authentik -- make pbs-configure PBS_CONFIGURE_APPROVED=yes

# 8. Observability: scrape, alert rules, the firewall rule for 9093 (review the diff first).
scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes OBSERVABILITY_ANSIBLE_ARGS=--check
scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes

# 9. The cluster: plan (shows the fingerprint check), apply, plan again (empty).
scripts/secrets.py run /pbs -- make pbs-proxmox-plan
scripts/secrets.py run /pbs -- make pbs-proxmox-apply PBS_PROXMOX_APPROVED=yes
scripts/secrets.py run /pbs -- make pbs-proxmox-plan

# 10. Edge route (lan_only) and Homepage card; sign-in check.
scripts/secrets.py run /ingress -- make edge-configure EDGE_CONFIGURE_APPROVED=yes
scripts/secrets.py run / /homepage -- make homepage-deploy HOMEPAGE_DEPLOY_APPROVED=yes
scripts/secrets.py run /authentik -- .venv/bin/python scripts/sso-check.py pbs

# 11. First backups: run the daily job once by hand (or wait for 01:30), then the restore test.
ssh root@192.168.0.10 pvesh create /nodes/pve-compute/vzdump --vmid 309 --storage pbs --mode snapshot   # a small one first
make disposable-vm-up DISPOSABLE_VM_APPROVED=yes DISPOSABLE_OWNER=lead DISPOSABLE_TTL=24h
scripts/secrets.py run /pbs -- make pbs-restore-test PBS_RESTORE_TEST_APPROVED=yes PBS_RESTORE_SOURCE=901
make disposable-vm-down DISPOSABLE_VM_APPROVED=yes DISPOSABLE_NAME=lab-disp-01
scripts/secrets.py run /pbs -- make pbs-config-backup

# 12. NetBox: in services/netbox/inventory.yaml set the VM pbs to status active, address_status active and a new
#     description; run `.venv/bin/python scripts/netbox-sync.py doku-config`, update the two lines of tests/netbox.py
#     that expect "offline"/"reserved"; then plan and apply.
scripts/secrets.py run /netbox -- make netbox-plan
scripts/secrets.py run /netbox -- make netbox-apply NETBOX_APPLY_APPROVED=yes
```

After step 11, record in TASK-066: the PBS version, the plans' outputs, the restore test's JSON, the first job's
duration and `pbs_used` after a week.
