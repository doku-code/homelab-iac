---
title: Backup and recovery
description: 'Per service: data, backup mechanism, consistency, restore and its order, state, and whether a copy outside backup-pool is needed; the one-disk failure domain; follow-ups'
published: true
tags:
- architecture
- current
- backup
- recovery
- pbs
- garage
- postgresql
- pgbackrest
editor: markdown
date: '2026-12-28T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# Backup and recovery

> **ID:** ARCH-backup-and-recovery · **Type:** architecture · **Status:** current · **Updated:** 2026-12-28 · **Source:** Homelab/homelab-iac · commit [c60983618d1b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/c60983618d1bb04fc061637921adbe3d3a7cf23e/docs/architecture/backup-and-recovery.md) · `docs/architecture/backup-and-recovery.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/architecture/backup-and-recovery.md)
>
> **Related:** [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md) · [TASK-066 — Proxmox Backup Server on TrueNAS through IaC: datastore, retention, verification, Proxmox registration, restore test](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten.md) · [TASK-068 — Garage on TrueNAS: s3.doku-lab.net, scoped buckets and keys, compatibility and negative-access tests](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-068-garage-on-truenas-s3-doku-lab-net-scoped-buckets-and-keys-co.md) · [TASK-071 — Object-storage consolidation: Plane's bundled MinIO and other S3 consumers move to Garage](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-071-object-storage-consolidation-plane-s-bundled-minio-and-other.md) · [TASK-073 — Forgejo's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-073-forgejo-s-database-moves-from-the-truenas-app-s-bundled-post.md) · [ADR-024: Proxmox Backup Server on TrueNAS, client-side encryption, the cluster side as a controlled operation](/docs/decisions/adr-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [Data services: inventory and consolidation](/docs/architecture/data-services) · [PostgreSQL backups](/docs/guides/postgresql-backups) · [Forgejo backup](/docs/guides/forgejo-backup)

## Overview

Two mechanisms carry the platform's backups, both on TrueNAS
([ADR-012](/docs/decisions/adr-012-external-nvme-storage-truenas-backups)):

- **Proxmox Backup Server** ([ADR-024](/docs/decisions/adr-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien),
  TASK-066, [guide](/docs/guides/proxmox-backup-server-on-truenas-install-configure-register)): whole guests, client-side
  encrypted, the jobs of `services/pbs/backup-jobs.yaml`. **Crash-consistent** images: what a power cut would leave.
  Not running yet (its VM exists, stopped; 2026-12-05).
- **Native backups into Garage** ([Garage](/docs/guides/garage), bucket per consumer): **application-consistent** copies
  made by the application's own tool. The first is PostgreSQL's ([guide](/docs/guides/postgresql-backups), pgBackRest
  into `doku-pg-backup`), which covers every application database on the shared cluster at once.

Git holds everything that defines the platform (roots, roles, values, blueprints, dashboards, rules); the recovery
bundle (age-encrypted, [ADR-004](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap)) holds the bootstrap
secrets (`/pve-management`, `/postgresql`, `/k3s`, `/ingress`, `/phase`, `/pbs`). A backup covers only what neither
can rebuild: data.

## Structure

### Storage policy

Where a durable backup may land (the operator's rule, recorded on #685, 2026-12-21). The coverage matrix's *Covered by*
column follows it, and every new service's backup item does too ([adding a service](/docs/guides/adding-a-service)):

- **Durable backups land on TrueNAS.** `backup-pool` is mandatory: every durable copy has one there. `fast-pool` is
  operational storage (Garage and the PostgreSQL repository live there) and may hold an *additional* copy when it buys
  something operational, never the only one.
- **No permanent backup repository on a Proxmox compute node** or on a volume served from one (storage-01's
  `nvme-shared` included): those disks are the ones a backup must survive.
- **Jobs may run anywhere** (k3s, a guest, the NAS itself) as long as their durable destination is the NAS. One dataset
  per copied service under `backup-pool/backups/` (`services/truenas/storage.yaml`), with its own quota. Temporary
  processing and disposable restore environments on a compute node are fine; a permanent repository there is not.
- **What each pool of the NAS is for** (the operator's decision of 2026-12-21): the five-pool table in
  [data services](/docs/architecture/data-services#truenas-storage). The k3s cluster, the PostgreSQL members and the other Proxmox
  workloads do not move to TrueNAS.
- **`backup-pool` holds backups, and nothing live needs it** (the operator's placement policy of 2026-12-22, stated
  once in [data services](/docs/architecture/data-services#placement-policy), with its known violations): an outage of the backup
  storage must not keep an application from starting or running, the backup services and approved installation or
  recovery operations excepted. One declared exception: the installation and recovery media stay on
  `backup-pool/media` (#757, [the exception](/docs/architecture/data-services#declared-exception-installation-media-on-backup-pool)).
- **Capacity** (the operator's decision of 2026-12-22, #757): at most 75 % of `backup-pool`'s usable 899 GiB promised
  (674.25 GiB, #726). The target budget, reservations and quotas apart:

  | Item | GiB | Kind |
  |---|---|---|
  | PBS's datastore (zvol 500 GiB, with its metadata) | 501.96 | reservation, never reduced |
  | Installation media `backup-pool/media` | 25 | quota (the declared exception) |
  | Penpot's assets copy `backup-pool/backups/penpot-assets` | 10 | quota (25 until 2026-12-26, #792) |
  | Garage's replica `backup-pool/backups/garage` | 25 | quota |
  | Forgejo's copy `backup-pool/backups/forgejo` (#761) | 95 | quota (80 until 2026-12-26, #792) |
  | Configuration and state copy (planned) | 8 | quota, with its implementation |
  | **Target** | **664.96** | about 74 % of 899 GiB (73.95 % as the decision states it) |

  The storage file promised 575 GiB after the apply of 2026-12-22 (PBS 500, media 25, Penpot 25, Garage 25); with
  Forgejo's copy (#761) it promises 655 GiB, unchanged by #792, which moved 15 GiB from Penpot's copy to Forgejo's. The restore exercises add 2 GiB (Garage) and 4 GiB
  (Forgejo) while they run (661 GiB; 670.96 GiB against the target). A quota is a ceiling,
  not consumption; anything beyond this budget needs its own sizing decision. Figures as the pool reports them:
  [TrueNAS guide](/docs/guides/truenas-metrics-alerts-and-apps-as-files#storage-as-files).

Honest limit: both pools are in one NAS chassis, `backup-pool` is a single USB disk that has dropped off the bus before,
and nothing leaves the site. Off-site copies are not designed here.

### Failure domain: one NAS

PBS's datastore (500 GiB zvol) is on `backup-pool`, the NAS's **single USB disk** (TASK-065); Garage's data (120 GiB),
and with it the PostgreSQL repository, is on `fast-pool`, the NAS's **single NVMe disk** (`services/truenas/storage.yaml`;
moved there from `backup-pool` on 2026-12-06). This is **not resilient, not highly available and not 3-2-1**: each pool
is one disk, and both sit in one chassis, in the same house as the hosts. A copy on `backup-pool` of what lives on
`fast-pool` survives the loss of one disk, not of the NAS. The column *Outside `backup-pool`* of the matrix lists what
needs a further copy; the follow-up tasks below add them.

**Garage and Forgejo: designed, not yet applied (#720).** Until the lead applies `services/truenas/storage.yaml`,
Garage's data (`fast-pool/garage/data`, one NVMe disk) has no copy (its old datasets on `backup-pool` were deleted by
the operator on 2026-12-07) and Forgejo's repositories and database have no snapshot. Once applied, by the operator's
decisions on #737 and #738: a recursive ZFS snapshot of `fast-pool/garage` every hour (kept 48 hours) and every day
(kept 35 days), replicated to `backup-pool/backups/garage` (quota 25 GiB, #743) with its own retention, read-only,
never from scratch ([Garage guide](/docs/guides/garage#backup-and-recovery)). No option protects the replica from a
rollback or a deletion of the source's newest snapshots (the next forced receive would destroy their copies): a guard
(a cron job on TrueNAS holding the replica's newest snapshot of each dataset) makes that run fail instead, so the
replication stops and reports until the operator decides. Recovery from the loss of `fast-pool` is designed, not
shown until the restore exercise passes. Forgejo's three datasets get snapshots (hourly 48 hours, daily 14 days),
replicated to `backup-pool/backups/forgejo` (quota 95 GiB) with a daily `pg_dump` of its database beside them (#761,
declared, [Forgejo backup](/docs/guides/forgejo-backup)). Only what a
consumer copies out itself exists twice today (Penpot's assets, below). The pools named here are the NAS's of
2026-12-21; `apps-pool` no longer exists (destroyed on 2026-12-06).

Garage is never a dependency of PBS recovery: PBS reads its own datastore, with keys from the bundle or the paper copy.
Garage's own recovery needs neither PBS nor PostgreSQL (its metadata snapshots and Git).

### Coverage matrix

One row per service. The first column names the service and, in backticks, the keys `tests/backup-coverage.py` matches:
every Argo CD application (`services/argocd/apps/*.yaml`) and every `services/<name>/service.yaml` must appear in one
row, and so must the services of TASK-070. *Consistency*: **app** = application-consistent (the application's tool,
a dump or WAL-consistent backup), **crash** = crash-consistent image, **Git** = rebuilt from the repository. *State
today* (2026-12-05): **covered** (works now), **designed** (built in the repository, not deployed), **blocked** (named
blocker), **out of scope**. Anything not checked against the repository is marked *unverified*.

| Service | Data lives | Covered by | Consistency | Restore (one line) | Needs first | State today | Outside `backup-pool` |
|---|---|---|---|---|---|---|---|
| Shared PostgreSQL `postgresql` `doku-pg` | pg-01..03 (VMs 361–363), data disk 40 GiB each, NVMe; every application database below | pgBackRest → Garage `doku-pg-backup` (daily, WAL continuous); PBS images of 361–363 (daily) | app, point in time (≤ 15 min loss); PBS crash | a member lost: Patroni re-clones it; data lost: `pgbackrest restore` ([guide](/docs/guides/postgresql-backups#restore-drill)), proven by the drill into a disposable VM | Garage, reached through the edge pair (or Garage's own port, Restore order below); passphrase and read key from the bundle (`/postgresql`); Git. Not Phase | designed (TASK-070 part 2; checklist in the guide); PBS blocked on TASK-066 | yes: follow-up 1 (a second pgBackRest repository) |
| Plane `plane` | decommissioned (TASK-126): its final state is one age-encrypted archive in the lead's `.local/recovery/` (`pg_dump -Fc` of the database, the uploads bucket with 0 objects, the last export, the sync state, the two secret keys in `keys/plane.env`) | the archive, its dump restored into a disposable PostgreSQL with equal counts before anything was destroyed ([record](/docs/guides/plane-decommissioning)) | app (taken with Plane stopped) | `age -d`, `tar x`, `pg_restore --no-owner` into a new database ([record](/docs/guides/plane-decommissioning#restoring-the-database)) | the operator's recovery identity (`keys/operator-recovery.age.pub` is its recipient) | out of scope: decommissioned, only the archive remains | kept beside the recovery bundle |
| OpenProject `openproject` | database `openproject` (doku-pg); attachments in Garage `openproject-attachments` (quota 20 GiB); memcached and temporary volumes hold nothing; secret key base and administrator password in Phase `/openproject` ([guide](/docs/guides/openproject#backup)) | database: row 1; attachments: **none** (one copy in Garage, on its single disk); secrets: Phase, whose database is in row 1 | database app; attachments — | database from row 1 together with the secret key base of `/openproject` (it encrypts stored tokens), then `make openproject-deploy`; attachments cannot be restored | k3s, doku-pg, Garage, Phase `/openproject`; nothing needs OpenProject | designed (database); attachments have no mechanism yet (open item of TASK-092) | yes for the attachments once people or agents attach files: no second copy exists |
| Penpot `penpot` | database `penpot` (doku-pg): profiles, teams and the file data (`fileDataBackend: db`); assets in Garage `penpot-assets` (images, fonts, thumbnails; quota 20 GiB); Valkey and the pods' emptyDirs hold nothing; secret key, Valkey and administrator passwords in Phase `/penpot` ([guide](/docs/guides/penpot#backup-and-recovery)) | database: row 1; assets: hourly copy to `backup-pool/backups/penpot-assets` over NFS (CronJob `penpot-assets-copy`, read-only key `penpot-assets-read`; removed objects kept 35 days; mounted soft; daily check `penpot-assets-verify`); both rehearsed by `make penpot-restore-exercise` (throwaway database, bucket and namespace, #685); secrets: Phase, whose database is in row 1 | database app; assets: a copy fits a database recovery point it is younger than, while it keeps what the bucket removed since ([rule](/docs/guides/penpot#database-and-assets-which-pairs-fit-together)) | database from row 1 (the drill dumps `penpot` from the restored copy) together with `PENPOT_SECRET_KEY` of `/penpot` (it signs sessions and tokens), loaded with Penpot stopped; assets with the copy's restore mode into the bucket ([procedure](/docs/guides/penpot#recovery-procedure)) | k3s, doku-pg, Garage, Phase `/penpot`; the copy needs k3s and the NAS's NFS export; nothing needs Penpot | designed (database and assets copy; the exercise's live run is recorded on #685) | no beyond the policy: the assets copy is on `backup-pool`, a disk other than Garage's; one chassis (Storage policy) |
| Forgejo (TrueNAS app) `forgejo` | repositories `tank/forgejo_repos`; bundled PostgreSQL `fast-pool/apps/forgejo/postgres`; packages, LFS and attachments in the app's data (`fast-pool/apps/forgejo/data`) | ZFS snapshots of the three datasets, hourly (48 h) and daily (14 d), replicated to `backup-pool/backups/forgejo` (quota 95 GiB; guarded like Garage's); a daily `pg_dump -Fc` of the database by a TrueNAS cron job into `backup-pool/backups/forgejo/database-dump` (root 0700, its own daily snapshot, 14 d); declared in `services/truenas/storage.yaml` (#720, #761), not applied yet; rehearsed by `make forgejo-restore-exercise` | database app (the dump); data and repositories crash, per dataset (two pools: not one instant; the exercise checks them against each other) | from the replicas and the night's dump ([Forgejo backup](/docs/guides/forgejo-backup#recovery-outline)) | TrueNAS, its API key (`/truenas`) | designed (#761): the lead applies the storage file, then runs the exercise; the copies are unencrypted on `backup-pool` (open decision); database moves to doku-pg with TASK-073 | yes: one chassis (follow-up 3), and the source of truth of the repository itself |
| Phase `phase` | VM 308 `mgmt-secrets-01`, Compose in `/opt/phase` (Redis cache); database `phase` (doku-pg); server keys `/phase` | database: row 1; VM: PBS daily; configuration Git + bundle `/phase` | database app; VM crash | rebuild with `make phase-configure` from the bundle's `/phase`, database from row 1 (or the VM from PBS) | doku-pg, the bundle; Phase itself never | designed (database); VM image blocked on TASK-066 | the bundle is it (operator's copy, open) |
| Authentik `authentik` | VM 354 `infra-identity-01`, `/opt/authentik` (media, certificates); database `authentik` (doku-pg); blueprints Git; secret key Phase `/authentik` | database: row 1; VM: PBS daily | database app; files crash | `make authentik-deploy` (Git, `/authentik`), database from row 1, media from the VM image | doku-pg, Phase; no tool needs Authentik (ADR-017) | designed (database); files blocked on TASK-066 | no (rebuildable, database covered) |
| Vaultwarden `vaultwarden` | CT 309 `mgmt-vault-01`, `/var/lib/vaultwarden` (attachments, sends, RSA key); database `vaultwarden` (doku-pg) | database: row 1; container: PBS daily | database app; files crash | container from PBS (or `make vaultwarden-configure`), database from row 1 | doku-pg, PBS key (bundle or paper) | designed (database); files blocked on TASK-066 | yes: the vaults (design note) |
| NetBox `netbox` | database `netbox` (doku-pg); media 1 Gi and plugins 1 Gi PVCs `nvme-shared` (storage-01); Valkey cache and queue | database: row 1; PVCs: storage-01's image | database app; PVCs crash | `make netbox-deploy`, database from row 1, media from storage-01; Git-owned objects again with `scripts/netbox-sync.py` | k3s, doku-pg, storage-01; nothing needs NetBox (ADR-016) | designed (database); media blocked on TASK-066 | no |
| Windmill `windmill` | database `windmill` (doku-pg: scripts, schedules, run history, workspace-encrypted variables); scripts in Git (`windmill/`) | database: row 1; scripts Git | app | `make windmill-deploy`, database from row 1 | k3s, doku-pg; nothing needs Windmill (ADR-005) | designed | no |
| Wiki.js `wiki` | database `wiki` (doku-pg); pages generated from Git; no volume ([wiki guide](/docs/guides/wiki#backup-and-recovery)) | database: row 1; pages Git | app | `make wiki-deploy`, `make wiki-configure`; database from row 1 | k3s, doku-pg; nothing needs the wiki | designed | no |
| Vulnerability-Lookup `vulnerability-lookup` | database `vulnlookup` (doku-pg: accounts, KEV catalogues, comments); Kvrocks PVC 60 Gi and feeds PVC 30 Gi `nvme-shared` (storage-01): records and the git clones of public sources; Valkey in memory; secrets Phase `/vulnerability-lookup` ([guide](/docs/guides/vulnerability-lookup#backup-and-recovery)) | database: row 1; PVCs: **none on purpose**, rebuilt from the public sources | database app; PVCs — | `make vulnerability-lookup-deploy`, database from row 1; empty PVCs refill by the feeders (hours to a day) or from upstream's dumps (`import_dump`) | k3s, doku-pg, Phase; nothing needs Vulnerability-Lookup to be rebuilt | designed | no (public data) |
| Observability `monitoring` `grafana` `victoriametrics` `loki` | VM 355 `infra-observability-01`: VictoriaMetrics (90 days), Loki (7 days), Alertmanager state; Grafana's database `grafana` (doku-pg); dashboards and rules Git; collectors in k3s (`monitoring`, stateless) | Grafana: row 1; VM: PBS daily; the rest Git | Grafana app; history crash | `make observability-configure` (empty history) or the VM from PBS; `make observability-deploy` for the collectors | nothing of this list (history is expendable) | designed (Grafana); history blocked on TASK-066 | no |
| Home Assistant `home-assistant` | VM 390, its own disk (SQLite recorder, configuration); Home Assistant's own backups on the same disk ([guide](/docs/guides/home-assistant-the-vm-first-sign-in-devices-backups-and-rest)) | PBS daily; Home Assistant's backups | crash (image); app (its backup file) | the VM from PBS, or a new VM and its backup file | PBS | blocked on TASK-066 (own backups on the same disk only) | recommended: its backup file (operator) |
| DNS pair `dns` | VMs 370/371; settings from Git (`ansible/vars/dns.yml`); query logs only | Git; PBS daily | Git | rebuild with the root and `configure-dns.yml`; the other member answers meanwhile | nothing | covered (Git) | no |
| Edge pair `edge` `ingress` | CTs 372/373; sites from Git (`ansible/vars/edge.yml`); the wildcard certificate (Let's Encrypt, re-issued); cert-manager in k3s (`ingress`) likewise | Git; PBS daily | Git | rebuild with `configure-edge.yml` (token `/ingress`, a bootstrap path); `make ingress-certs-deploy` in k3s | the bundle's `/ingress` | covered (Git) | no |
| k3s and Argo CD `k3s` `argocd` `headlamp` `homepage` `renovate` `scheduling` | VMs 310–312, embedded etcd; Argo CD and every application (the priority classes too) rebuilt from Git, Secrets written from Phase by the `*-deploy` targets; volumes on storage-01 (next row) or `local-path` (transient) | Git and Phase; PBS weekly images; etcd snapshots by k3s's defaults (every 12 h, 5 kept, on each server's disk; not set in the role: unverified on the nodes) | Git; etcd snapshot app; image crash | rebuild the cluster from its roots and roles, Argo CD syncs; or `k3s server --cluster-reset --cluster-reset-restore-path=<snapshot>` | Phase or the bundle (`/k3s`); storage-01 for volumes | covered (Git); images blocked on TASK-066 | no |
| Shared volumes `storage` (storage-01) | VM 350, data disk 300 GiB (NFS, `nvme-shared`): Plane's MinIO, NetBox's media and plugins | PBS daily | crash | the VM from PBS (or a file from it) | PBS | blocked on TASK-066 | yes while Plane's attachments have no other copy (TASK-071) |
| OpenTofu state `opentofu-state` | local `terraform.tfstate` of every root on agent-compute-01 (VM 300, since 2026-12-20; on mgmt-control-01, VM 100, before); the only state of `pve-management-control` | PBS daily image of VM 300 (VM 100 is excluded since #1040, its copy of 2026-12-28 kept) | crash (files at rest between runs) | a file from VM 300's backup (PBS file restore) | PBS, its key from the bundle or paper | blocked on TASK-066; no copy outside the VM today | yes: follow-up 4 (age-encrypted export beside the bundle) |
| Orchestration VM `agent-compute` | VM 300 `agent-compute-01` on pve-compute (#595, applied 2026-12-16): after the migration the repositories with their `.local/` (the local OpenTofu states included, row above), both accounts' Claude Code configuration and session history, the worker clones under `/srv/agents/workers` | PBS daily image of VM 300 in `pbs-recovery-daily` (its line is in `services/pbs/backup-jobs.yaml` since #634; [runbook](/docs/guides/agent-compute#migration-runbook)) | crash (files at rest between runs) | the VM from PBS, or a file from it | PBS | designed: no copy until the jobs are applied (held until the key's recovery is verified); mgmt-control-01 (row above) stays until then | yes: the same follow-up 4 as the OpenTofu state |
| Media `media` (Jellyfin, Seerr, Radarr, Sonarr, Prowlarr, FlareSolverr) | CTs 381–385; CT 386 FlareSolverr holds no data (#601, `excluded` in `services/pbs/backup-jobs.yaml`, rebuilt from Git); the Arr tools' databases on doku-pg; Jellyfin's SQLite on its container | databases: row 1; containers: PBS media daily; `make media-backup` (manual, [guide](/docs/guides/media-stack)) | databases app; containers crash | containers from PBS, databases from row 1 | doku-pg, PBS | designed (databases); containers blocked on TASK-066 | no |
| Garage itself `garage` | TrueNAS app; metadata `fast-pool/garage/meta`, data `fast-pool/garage/data`, Garage's metadata snapshots `fast-pool/garage/metadata-snapshots`, one NVMe disk | recursive ZFS snapshot of `fast-pool/garage` hourly (48 h) and daily (35 d), replicated to `backup-pool/backups/garage` (48 h, the daily ones 35 d; read-only, never from scratch; its newest copy held by a guard), declared in `services/truenas/storage.yaml` (#720, not applied yet); Garage's own metadata snapshot every hour inside it | crash, one instant across data and metadata (`zfs snapshot -r`); the metadata snapshot as fallback | [Garage guide](/docs/guides/garage#backup-and-recovery), rehearsed by `make garage-restore-exercise` | TrueNAS, Git; the RPC secret and admin token from the bundle (proposal in the guide) | designed (#720): the lead applies the storage file and Garage's volume change, then runs the exercise | yes: the replica shares the NAS chassis (and an object deleted on purpose lives on only for the snapshots' lifetime) |
| PBS itself `pbs` | VM on TrueNAS; system disk on `app-pool` (`app-pool/vms/pbs-os` since 2026-12-22, #731; the detached `fast-pool/vms/pbs-os` is rollback material until 2027-01-05 at least), datastore zvol on `backup-pool`; configuration in the bundle's PBS companion | the companion file, Git | — | [PBS guide](/docs/guides/proxmox-backup-server-on-truenas-install-configure-register#recovery) | Git, the bundle, the paper master key | blocked on TASK-066 | the datastore itself (ADR-024: a second copy is follow-up) |
| Runners and remote access `runners` `tailscale` | VMs 302, 303; CTs 306, 307; Git | Git; PBS daily (303 excluded) | Git | rebuild from their roots and roles | nothing | covered (Git) | no |
| Rack display kiosk `kiosk` | VM 356 `infra-kiosk-01` on pve-lab (#465); no data of its own: the root, the kiosk role (#466) and the dashboards and playlist (#467) are in Git, its Grafana identity's secret in Phase | Git; no PBS job (listed under `excluded` in `services/pbs/backup-jobs.yaml`: a rebuild is faster than a restore) | Git | rebuild with `make kiosk-plan`/`kiosk-apply` and the role ([kiosk runbook](/docs/guides/kiosk-vm)) | Grafana | covered (Git) | no |
| Recovery bundle `recovery-bundle` | `.local/recovery/` on mgmt-control-01, age-encrypted | the operator's copy outside the homelab (**not made yet**, handoff) | — | open with the age identity | the age identity (operator) | blocked: the operator's copy | yes: it is the independent path for every key |
| Other TrueNAS apps `nextcloud` `plex` | TrueNAS apps and pools | not in TASK-070 | — | — | — | out of scope (operator, 2026-12-05) | — |

### Data that needs a copy outside `backup-pool`

1. PostgreSQL's repository (every application database): follow-up 1.
2. Forgejo's repositories, database and packages: copied to `backup-pool` by #761 (declared); outside the chassis: follow-up 3.
3. The OpenTofu state of the workstation: follow-up 4.
4. The recovery bundle and the PBS companion: the operator's copy outside the homelab.
5. Vaultwarden's vaults: the operator's encrypted export outside the homelab is the simplest second copy.
6. PBS's datastore as a whole (ADR-024's second copy): a second disk, then a sync job.
7. OpenProject's attachments (Garage `openproject-attachments`): no copy of any kind yet. The mechanism of Penpot's
   assets fits without redesign (#685): a read-only key `openproject-attachments-read`, a dataset
   `backup-pool/backups/openproject-attachments` with its quota and NFS export, and the same script and CronJobs in the
   namespace `openproject` (open item of TASK-092).
8. Penpot's assets (Garage `penpot-assets`): copied hourly to `backup-pool` since #685 (Storage policy): a disk other
   than Garage's, the same NAS. Nothing of them leaves the chassis.
9. Garage as a whole (every bucket, PostgreSQL's repository included): replicated to `backup-pool` by #720, the same
   NAS. Nothing of it leaves the chassis.

## Key flows

**Restore order** (nothing needs what it restores): Git and the recovery bundle → PBS (Git, bundle, paper master key)
and Garage (TrueNAS, Git) → the edge pair (Git, bundle `/ingress`) → the shared PostgreSQL (Garage through the edge
pair, bundle) → Phase (PostgreSQL, bundle) → DNS, k3s (bundle or Phase) → everything else. Plane and the wiki are needed
by nothing. pgBackRest reaches Garage only at `s3.doku-lab.net`, pinned to the edge pair's address: while the edge pair
itself is being rebuilt, `pgbackrest_s3_storage_host: http://192.168.0.13:30188` (role pgbackrest) connects straight to
Garage's S3 port on the NAS, plain HTTP on the LAN with the same signed name (the repository is encrypted before it
leaves the member; the request signatures and object names are not). That pgBackRest option is verified in its 2.60.1
source; that Garage accepts the requests that way is *unverified* until it is first used.

**A new service** gets its row in the change that deploys it ([adding a service](/docs/guides/adding-a-service));
`tests/backup-coverage.py` fails for an Argo CD application or a `services/<name>/service.yaml` without one.

## Constraints

- One NAS holds PBS (USB disk, `backup-pool`) and Garage (NVMe disk, `fast-pool`), each pool a single disk (above): not
  3-2-1.
- Garage has no object lock or versioning: a key with write rights can delete (the PostgreSQL members' key can).
- TrueNAS apps other than Forgejo and Garage (Nextcloud, Plex) are outside TASK-070 (operator, 2026-12-05); the
  workstation has no SSH to TrueNAS, only its API key.
- Client-side encryption from the first backup, and no key whose only usable copy depends on what it protects
  (ADR-024; the operator's rule for every backup).

## Design notes for the rest of TASK-070

The smallest mechanism per service, its blocker, the follow-up. PostgreSQL itself is built ([guide](/docs/guides/postgresql-backups)).

- **PostgreSQL, considered and not built.** (1) `archive_mode=always` on every member would close the unplanned-failover
  gap the guide's limits describe (a standby archives what it streamed too). pgBackRest refuses it unless
  `archive-mode-check=n`, and its reference warns that this is "critical to ensure that only one archiver is writing to
  the repository": three members pushing the same segments to one repository is the case that warning is about. Weigh it
  only with a second repository or after a failover drill shows the gap matters. (2) A weekly `pgbackrest verify` (it
  checks that the backups' and archive's files in the repository are valid, reading them back from Garage), as a timer on
  the primary with its result in the metrics: the restore drill covers the newest backup only. Neither is built.

- **Plane** (decommissioned, TASK-126). Nothing runs; the final recovery archive is the only copy of its data, made
  and restore-tested before any destruction ([record](/docs/guides/plane-decommissioning)). It holds the two secret
  keys a restored database needs (`keys/plane.env`), so its recovery needs nothing from Phase.
- **Forgejo on TrueNAS** ([Forgejo backup](/docs/guides/forgejo-backup), #761). No SSH to TrueNAS; the API key
  (`/truenas`) is the path. Periodic snapshot tasks on `tank/forgejo_repos` and the app's datasets
  (`fast-pool/apps/forgejo/data` and `/postgres`), three local replications to `backup-pool/backups/forgejo` and a
  daily `pg_dump` run by a TrueNAS cron job in the app's PostgreSQL container, all declared in
  `services/truenas/storage.yaml` and reconciled by `scripts/truenas-storage.py` (the source datasets stay the app's,
  listed under `observed`). The dump is the application-consistent copy of the database; the replica of PostgreSQL's
  files is a crash-consistent fallback; the repositories and the data are crash-consistent per dataset and not one
  instant with the database (the restore exercise checks them against each other). One retention for every repository
  class: they share one dataset. The copies are unencrypted (ZFS replication of an unencrypted dataset): the operator's
  rule asks for client-side encryption of backups; on the NAS that means an encrypted target dataset, an open decision.
  The restore check without a shell is `make forgejo-restore-exercise` (clones exported to a disposable VM, Forgejo on
  an internal Docker network there). TASK-073 (the database on doku-pg) replaces the dump with pgBackRest. Outside the
  chassis: follow-up 3.
- **Phase.** Database by PostgreSQL's backups; its server keys are `/phase`, a bootstrap path of the bundle; the VM by PBS.
  Without its keys a restored database is unreadable, which is why the bundle holds them. Nothing new to build; a
  restore drill of Phase itself (database restored with the drill, Phase started against it on a disposable VM, one
  secret read back) is follow-up 5.
- **Authentik.** Database by PostgreSQL's backups; `/opt/authentik` (media, certificates) by PBS's image; blueprints in
  Git. No blocker beyond TASK-066. A file-level restore of `/opt/authentik/media` belongs to follow-up 6.
- **Vaultwarden.** Database by PostgreSQL's backups; `/var/lib/vaultwarden` (attachments, sends, the RSA key that signs
  sessions) by PBS's image of CT 309. A lost RSA key only signs everyone out. No blocker beyond TASK-066; the vaults are
  the users' most valuable data: the operator's encrypted export, kept outside, is the second copy (operator's).
- **NetBox.** Database by PostgreSQL's backups; media and plugins PVCs by storage-01's image; plugins are reinstalled
  from pinned versions anyway. No blocker beyond TASK-066.
- **Windmill.** Database by PostgreSQL's backups (its variables are encrypted with a key held in the same database, so
  the restored database is complete); scripts and flows in Git. Nothing new.
- **OpenTofu state.** Files on agent-compute-01 (VM 300), in its nightly PBS image. The smallest independent copy: a Make target that
  writes every root's `terraform.tfstate` into one age-encrypted archive beside the bundle (same recipients, same
  handling as `make pbs-recovery-export`), run after every apply. No new tool; no remote state (postponed by the
  handoff). Follow-up 4.

## Follow-up tasks

For the lead to register (titles and one line each):

1. **PostgreSQL backups: a second repository outside `backup-pool`** — pgBackRest `repo2` (another disk or an off-site S3
   store) with its own retention and the same passphrase custody; the drill against it.
2. **PostgreSQL: restore runbooks for the whole cluster and for one database** — Patroni's custom bootstrap from
   pgBackRest (cluster in place) and drill-restore → `pg_dump` → `pg_restore` (one application), each exercised once.
3. **Forgejo: a copy outside the NAS chassis and encryption at rest** — the snapshots, the replication to
   `backup-pool`, the daily dump and the restore exercise are #761; an encrypted target and an off-site copy remain.
4. **OpenTofu state: age-encrypted export of every root's state beside the recovery bundle** — after each apply,
   copied off with the bundle.
5. **Phase restore drill** — the database from PostgreSQL's backup and `/phase` from the bundle on a disposable VM; one
   secret read back.
6. **File-level restore drill from PBS** — Vaultwarden's data directory, Authentik's media, NetBox's media from the
   guests' images, after TASK-066.
7. **Recovery bundle copy outside the homelab** (operator) — the independent key path of PBS and PostgreSQL depends on it.
