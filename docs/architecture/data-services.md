---
title: 'Data services: inventory and consolidation'
description: 'Every database, cache, broker and object store in the homelab: version, owner, consumers, data, backup, external-service support, security boundary and the ADR-023 recommendation.'
published: true
tags:
- architecture
- current
- data-services
- postgresql
- garage
- valkey
- redis
- rabbitmq
- minio
editor: markdown
date: '2026-12-31T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# Data services: inventory and consolidation

> **ID:** ARCH-data-services · **Type:** architecture · **Status:** current · **Updated:** 2026-12-31 · **Source:** Homelab/homelab-iac · commit [cabc43af51d3](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/cabc43af51d31be542b92b449762467438710d91/docs/architecture/data-services.md) · `docs/architecture/data-services.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/architecture/data-services.md)
>
> **Related:** [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [Target homelab platform architecture](/docs/architecture/platform) · [M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M023-p0-storage-backup-pool-proxmox-backup-server-shared-installa.md) · [TASK-069 — Data-service audit and the PostgreSQL-first contract: inventory, ADR, validation of new deployments](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-069-data-service-audit-and-the-postgresql-first-contract-invento.md)

## Overview

Every database, cache, broker and object store that runs in the homelab, what uses it and what should happen to it
under [ADR-023](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) (PostgreSQL first,
Garage for S3, central caches and brokers where compatible, explicit exceptions). Audit of 2026-12-04 (TASK-069):
the repository, plus the lead's read-only discovery of the same day (k3s workloads and volumes, Proxmox guests,
TrueNAS pools, datasets and apps). Versions are those running or pinned on that date.

The machine-readable part is two files that `tests/data-services.py` checks in CI: the central instances in
[`services/data-services.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/data-services.yaml) and the allowed bundled ones in
[`services/data-services-exceptions.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/data-services-exceptions.yaml). This page is the human view;
when they disagree, the files and the test win.

## Structure

### Central services (the targets)

| Service | Technology, version | Owner | Consumers | Data, persistence | Backup today | Security boundary | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `doku-pg` | PostgreSQL 18 (PGDG), Patroni, quorum synchronous replication; virtual address 192.168.0.60 (vip-manager) | platform: role `patroni_postgresql`, [ADR-015](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) | databases `phase`, `grafana`, `netbox`, `windmill`, `authentik`, `vaultwarden`, `wiki`, `openproject` (extensions `pg_trgm`, `btree_gist`, `unaccent` created by the role, TASK-092), `vulnlookup` (#543), `penpot` (#683), `seerr`, `radarr` (+`radarr_log`), `sonarr` (+`sonarr_log`), `prowlarr` (+`prowlarr_log`) — `ansible/vars/postgresql-apps.yml` | pg-01..03 (VMs 361, 362, 363 on three nodes), data disk `/var/lib/postgresql/18/doku-pg`, three copies | **none scheduled yet**; designed: pgBackRest into Garage `doku-pg-backup`, daily, point in time ([guide](/docs/guides/postgresql-backups), TASK-070); a full dump during `make postgresql-upgrade` | TLS and SCRAM only; `hostssl sameuser +app` per client range (`patroni_clients`: k3s nodes, media containers and the guests of the services listed), each database closed to other roles, superuser without a network rule; nftables on 5432; one role per application, no per-role connection limit yet (TASK-076) | central |
| Patroni's etcd | etcd from Debian (`etcd-server`, not pinned) | role `patroni_postgresql` | Patroni and vip-manager only | `/var/lib/etcd/doku-pg` on pg-01..03 | rebuilt from the members | member addresses only (2379, 2380) | internal to the cluster, not offered to applications |
| Garage (S3) | TrueNAS community app 1.3.0 (Garage v2.6.0), one node, replication factor 1; `https://s3.doku-lab.net`, path style, region `garage` ([guide](/docs/guides/garage)) | TASK-068: `services/truenas/apps/garage.yaml`, buckets and keys `services/garage/buckets.yaml` | `garage-selftest` (two buckets, two keys); `openproject-attachments` (TASK-092: one read-write key, quota 20 GiB, CORS GET/HEAD from OpenProject's origin, set through the admin API); `plane-uploads` (no longer declared: Plane is decommissioned, TASK-126; the bucket and its three keys stay in Garage, left alone by `make garage-buckets-apply`, until the runbook's D6); `doku-pg-backup` (TASK-070: pgBackRest of `doku-pg`, a write key for the members and a read-only key for the restore drill, both in `/postgresql`, quota 40 GiB); `k3s-etcd-snapshots` (#723: the k3s servers' etcd snapshots, one read-write key for `/k3s`, no quota, retention 42 snapshots; designed only: neither bucket nor key exists or is declared before the operator's decision: [design](/docs/architecture/backup-and-recovery#k3s-etcd-snapshots-in-garage)); all consumers audited in the [guide](/docs/guides/garage#s3-consumers-audit-task-071) | data `fast-pool/garage/data` (quota 120 GiB), metadata `fast-pool/garage/meta` (10 GiB), one copy on one NVMe disk (moved from `backup-pool` on 2026-12-06; the old datasets there deleted on 2026-12-07) | ZFS snapshots of `fast-pool/garage` hourly (48 h) and daily (35 d), replicated to `backup-pool/backups/garage` with its own retention (#720, declared, applied by the lead); Garage's metadata snapshot hourly (last two) in `fast-pool/garage/metadata-snapshots`, inside them ([guide](/docs/guides/garage#backup-and-recovery)) | a bucket and a key per consumer, key in the consumer's store path; admin token only in `/garage`; S3 through the edge, LAN only; admin API not routed; no anonymous or website access | central in code; **deployment pending** (the lead's checklist in the guide) |

### Application instances and bundled services

"External supported" says whether the application can use a central service of that kind, and where that was
checked ([chart toggles and catalog apps](/docs/reference/external/helm-charts-and-truenas-apps-bundled-data-services)).

| Service, component | Technology, version | Owner | Consumers | Data, persistence | Backup today | External supported | Security boundary | Recommendation |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| OpenProject cache | memcached 1.6.45 (`memcached:1.6.45-alpine@sha256:…`, the chart openproject 15.0.0's own Deployment, `memcached.bundled: true`) | OpenProject (`services/openproject`) | web, worker (Rails cache) | 64 MiB in memory, no volume; transient | none needed (cache) | yes: `memcached.bundled: false` with `memcached.connection`; a Redis cache store: not checked | namespace `openproject`, no password, reachable inside the cluster | **migrate later**: central cache, TASK-072 ([OpenProject guide](/docs/guides/openproject)) |
| NetBox queue and cache | Valkey 9.1.3 (`docker.io/valkey/valkey:9.1.3-alpine`, own Deployment in `services/netbox/access.yaml`; the chart's sub-chart is off) | NetBox | NetBox web and worker (RQ tasks, cache) | no volume: `--save ""`, no AOF; 192 MB, `noeviction` | none needed | yes: `tasksDatabase.host`, `cachingDatabase.host` (chart 8.3.107) | namespace `netbox`, password from Secret `netbox-secrets` | **migrate later**: central Valkey, TASK-072 |
| Penpot coordination | Valkey 9.1.3 (`docker.io/valkey/valkey:9.1.3-alpine`, own Deployment in `services/penpot/access.yaml`; chart 1.17.0 bundles none) | Penpot (#683) | backend (WebSocket notifications), exporter, MCP server (task routing) | no volume: `--save ""`, no AOF; 128 MB, `noeviction` | none needed | yes: `config.redis.existingSecret` (`redisUriKey`) | namespace `penpot`, password from Secret `penpot-valkey`, NetworkPolicy: backend, exporter, MCP server | **migrate later**: central Valkey, TASK-072 |
| Argo CD cache | Redis 8.6.4 (chart argo-cd 10.18.1, `redis.enabled` default true) | Argo CD (`services/argocd`) | application controller, repo server, server | no volume | none needed (cache) | yes: `redis.enabled: false` with `externalRedis.host` | namespace `argocd`; cache of the tool with cluster-wide write access | **keep** (exception): stays inside Argo CD's boundary |
| Phase queue and cache | Redis `docker.io/library/redis:alpine3.19` (a moving tag, version not pinned) | Phase (role `phase_console`, mgmt-secrets-01) | Phase backend and worker | container only; transient | none needed | yes: `REDIS_HOST`, `REDIS_PORT`, `REDIS_PASSWORD`, `REDIS_USER` (Phase docs) | bound to 127.0.0.1 on the VM, own password, none of Phase's keys | **keep** (exception, ADR-020): the secret store must not depend on k3s. Pin the image (open point) |
| Forgejo database | PostgreSQL bundled by the TrueNAS app `forgejo` (chart 1.2.61; PostgreSQL version not read) | Forgejo, TrueNAS catalog app, not described in the repository | Forgejo | dataset `fast-pool/apps/forgejo/postgres` (one NVMe disk, not redundant, since 2026-12-06); repositories on `tank/forgejo_repos` | declared, not applied (#761): snapshots replicated to `backup-pool/backups/forgejo` and a daily `pg_dump` ([Forgejo backup](/docs/guides/forgejo-backup)); none on TrueNAS until the lead applies the storage file | yes: Forgejo's `[database]` section; the catalog app always deploys its `postgres` container | TrueNAS app network; live PostgreSQL on TrueNAS is against ADR-012 | **migrate**: database `forgejo` on `doku-pg`, TASK-073 (after a verified backup, TASK-070; with or before Forgejo's own guest, ADR-020) |
| Nextcloud database | PostgreSQL bundled by the TrueNAS app `nextcloud` (chart 2.3.98; versions not read) | Nextcloud, TrueNAS catalog app, not described in the repository | Nextcloud | dataset `fast-pool/apps/nextcloud/postgres_data` (one disk, since 2026-12-06); files on its data dataset on `tank` | **none** | yes: Nextcloud's `dbhost`; the catalog app always deploys its `postgres` container | TrueNAS app network; against ADR-012 | **migrate**: database `nextcloud` on `doku-pg`, TASK-074 |
| Nextcloud cache | Redis bundled by the same app (no volume) | Nextcloud | file locking and memory cache | transient | none needed | yes (Nextcloud `memcache.locking`); the catalog app always deploys it | TrueNAS app network | decided in TASK-074 (keep while Nextcloud is a catalog app) |
| Vulnerability-Lookup store | Kvrocks 2.17.0 (`docker.io/apache/kvrocks:2.17.0@sha256:…`, own Deployment in `services/vulnerability-lookup/access.yaml`) | Vulnerability-Lookup (#543) | the website and the feeders (records, indexes, Pub/Sub) | PVC `vulnerability-lookup-kvrocks` 60 GiB on `nvme-shared` (RocksDB) | none: rebuilt from the public sources by the feeders, or upstream's `import_dump` ([guide](/docs/guides/vulnerability-lookup#backup-and-recovery)) | no: the application's only store; no password in its client | namespace `vulnerability-lookup`, NetworkPolicy: the application pod only | **keep** (exception, ADR-023): part of the application, directive AG |
| Vulnerability-Lookup cache | Valkey 9.1.3 (`docker.io/valkey/valkey:9.1.3-alpine`, sidecar of the application pod) | Vulnerability-Lookup | website and feeders through the Unix socket `cache/cache.sock` | memory only, `--save ""`, 256 MB `volatile-lru`; transient | none needed | no: upstream's core reaches the cache only through the socket | TCP off (port 0): nothing outside the pod reaches it | **keep** (exception, ADR-023) |

### TrueNAS storage

What each pool of the NAS is for: the operator's decisions of 2026-12-21 (#728, #741) and 2026-12-22 (the placement
policy below, #749; the five pools' responsibilities, the media exception and the capacity budget, #757), the one
authoritative table; the other documents link here. *Holds today* is the state of 2026-12-22: what is on another pool than its row's
responsibilities stays there until its own decision moves it (#730, #731, #732; the PBS system disk moved on 2026-12-22, #731).

| Pool | Device | Responsibilities | Holds today | Resilience |
|---|---|---|---|---|
| `boot-pool` | Intel SATA SSD, 180 GB | TrueNAS's operating system only; never touched by the repository | TrueNAS 25.10 | none: one disk ([recovery](/docs/guides/truenas-metrics-alerts-and-apps-as-files#boot-disk-recovery)) |
| `app-pool` (created 2026-12-21) | Intel SATA SSD, 400 GB, enterprise, power-loss protection; single-disk vdev | the TrueNAS-hosted apps' installations, configuration and internal state; application datasets where appropriate; the system disks of the VMs TrueNAS runs | the PBS system disk (`app-pool/vms/pbs-os`, since 2026-12-22, #731) | none: one disk |
| `fast-pool` | Kingston NVMe, 1 TB; single-disk stripe | Garage's data and metadata, Forgejo's Git repositories, performance-sensitive datasets; not app installations or general VM system disks | Garage, the PBS system disk's detached rollback copy until 2027-01-05 at least (#731), the apps' datasets (`fast-pool/apps/{forgejo,plex,nextcloud,qbit-vpn}`, their bundled PostgreSQL), TrueNAS's `fast-pool/ix-apps`, the system dataset | none: one disk; its snapshots are not a backup, Garage's replica on `backup-pool` is (#720) |
| `tank` (name and topology kept) | two HDDs, 8 TB each, mirror | media libraries, documents, archives, bulk user content, explicitly designated capacity-oriented data, large binary objects where appropriate | Forgejo's repositories (`tank/forgejo_repos`), Nextcloud's files, Plex's media | a mirror |
| `backup-pool` | external USB disk, 1 TB | PBS's datastore, Garage's replica, application backups, configuration and state recovery, other durable backups; and the installation and recovery media (ISO images, LXC templates: the declared exception below, #757) | PBS's datastore, the installation media, `backup-pool/backups` (Penpot's assets copy; Garage's replica, `backup-pool/backups/garage`, declared by #720, not applied yet); no copy of Forgejo (#738) | none: one disk, SUSPENDED once (2026-12-06) |

Rules: no permanent backup repository on a Proxmox compute node (temporary processing and disposable restore
environments are fine; a backup job may run on k3s or a compute node when its durable destination is `backup-pool`:
[storage policy](/docs/architecture/backup-and-recovery#storage-policy)). The k3s cluster, the PostgreSQL Patroni members and the other
Proxmox workloads do not move to TrueNAS. Outside the five: `fastpool` (a USB SSD, 1 TB) holds `fastpool/downloads`
until that disk dies (the operator's word); `apps-pool` was destroyed on 2026-12-06. Datasets, zvols and shares:
[TrueNAS guide](/docs/guides/truenas-metrics-alerts-and-apps-as-files#storage-as-files).

### Placement policy

The operator's decision of 2026-12-22 (#749), stated here once; the other documents link to it. It decides where a
new service's data goes ([adding a service](/docs/guides/adding-a-service)) and every move of existing data.

- **Active data on SSD or NVMe.** Every active application workload and its performance-sensitive data live on SSD or
  NVMe: runtime data, databases, configuration, Git repositories, active object storage (Penpot's production assets
  included), active application metadata.
- **`app-pool`** (the Intel enterprise SSD): application installations, runtime state, configuration, and VM system
  disks where appropriate.
- **`fast-pool`** (NVMe): high-performance application datasets, Garage's S3 storage, Forgejo's Git repositories.
- **`tank`** (HDD mirror): media libraries, documents, archives, bulk user content, and data explicitly designated as
  capacity-oriented. A file on HDD is not by itself a violation: user content belongs on `tank`.
- **`backup-pool`** (HDD): backup copies, replication targets, recovery datasets and PBS's datastore, and the
  installation and recovery media (one declared exception, below); nothing else.
- **No live application may need `backup-pool`** for normal operation, the backup services themselves and approved
  installation or recovery operations excepted: an outage of the backup storage must not keep an application from
  starting or running. A backup job that mounts it mounts it `soft`, so that its I/O fails instead of hanging when the
  disk drops.

Checked by `tests/backup-coverage.py`: in the k3s manifests, only the backup and recovery Jobs and CronJobs it lists
mount a PersistentVolume or an NFS volume on `backup-pool`, every such PersistentVolume declares the `soft` mount
option (the manifest; the options in effect on a node are not read), and every other file that names a path on
`backup-pool` is a backup or recovery tool, the storage declaration, a known violation below, or part of the declared
exception, which may name `backup-pool/media` and nothing else on the pool. A new consumer fails the test until it is
one of those, and an entry whose file no longer names `backup-pool` fails it too.

### Known placement violations

The audit of 2026-12-22 (read-only: the repository, the application storage inventory #730, the Forgejo study #719,
the cluster's PersistentVolumes). Each one stays until its own work package moves it; none is moved by this policy.

| Item | Where today | Verdict | Remediation | Work package |
|---|---|---|---|---|
| Forgejo's Git repositories | `tank/forgejo_repos` (HDD), 48.7 GiB | violation: active Git data on HDD | replicate to `fast-pool` and change the host path, Forgejo stopped for the copy | #719, #732 (after a demonstrated backup, #738, and a separate approval) |
| The TrueNAS apps' installations and configuration (`fast-pool/ix-apps`, Plex, qbit-vpn, Nextcloud's html and database, Garage's ix volumes), the system dataset | `fast-pool` (NVMe) | on the SSD tier, but the policy names `app-pool` | each move is its own decision | #730 |
| Nextcloud's user files | its data dataset on `tank`, 212 GB | doubtful: user documents on HDD | the operator's decision | to be opened |
| qBittorrent's downloads | `fastpool/downloads` (a USB SSD outside the five pools), 312 GB | doubtful: active scratch on a USB disk | the operator's decision | to be opened |
| a personal SMB share's dataset on `tank` | 938 GB, purpose not documented | to confirm as bulk data | the operator's word | to be opened |

### Declared exception: installation media on `backup-pool`

The operator's decision of 2026-12-22 (#757): the installation and recovery media stay on `backup-pool/media`, an
intentional, approved exception to "`backup-pool` holds backups only". It covers the Proxmox storage `media` (ISO images,
LXC templates and disk images to import; NFS on the four nodes, quota 25 GiB,
[installation media](/docs/guides/proxmox-installation-media)) and PBS's installer ISO on the VM's CD-ROM (PBS is
itself a backup service on this pool). No migration to `tank` is planned (#751 is cancelled), and its 25 GiB are part
of the capacity budget ([storage policy](/docs/architecture/backup-and-recovery#storage-policy)), not space to reclaim. The cost
accepted with it: `media` is a `hard` NFS storage on all four nodes, so while `backup-pool` is away a request to it
waits instead of failing. Installing or creating a guest from an image stalls; the storage status and content listings
on every node can stall too (the web interface's storage views, `pvesm status`, whatever polls them); and a guest whose
CD-ROM points at a file there may not start (today PBS's VM, whose installer ISO is still attached until its detachment
under #745). Running guests that do not read it carry on
([installation media, failures](/docs/guides/proxmox-installation-media)).
`tests/backup-coverage.py` holds the files of the exception as a fixed list and fails if one of them names any other
path on `backup-pool` (by its mount, a zvol or the dataset's name), a path with `..`, or if another file claims the
exception.

Conform: Penpot (its assets in Garage on `fast-pool`; the copy on `backup-pool` mounted only by the backup jobs, the
lead's check of 2026-12-22 on the cluster and the test above), Garage, PBS's datastore, the k3s volumes (NVMe), the
Patroni VMs (NVMe), the media containers (SATA SSD). Not determined without a live read: whether a Proxmox guest has
an ISO of `media` attached; Forgejo's and Nextcloud's internal storage settings; what that SMB share is for (the operator's word, not a read).

### Where the TrueNAS apps keep their data (since 2026-12-06)

Garage, the configuration of the TrueNAS apps (Forgejo, Nextcloud, Plex, qbit-vpn), their bundled PostgreSQL and
TrueNAS's own `ix-apps` are on `fast-pool`: **one NVMe disk, no redundancy**. A ZFS snapshot on it is on the same disk
and is not a backup; the backup of what it holds is tracked in the backlog (TASK-070). The bulk data stays on `tank` (a mirror):
Forgejo's repositories, Nextcloud's files, Plex's media. The apps' installations and state belong on `app-pool` (table
above); none has moved.

### Embedded engines (not violations, ADR-023 §5)

| Service | Engine | Data | Backup today |
| --- | --- | --- | --- |
| Jellyfin (CT381) | SQLite (Jellyfin supports nothing else) | `/var/lib/jellyfin` | `make media-backup` to the workstation, manual ([media stack](/docs/guides/media-stack)) |
| Plex (TrueNAS app) | SQLite | `fast-pool/apps/plex` (one disk) | none known |
| Home Assistant (VM 390) | SQLite recorder | VM disk | Home Assistant's own backups on the VM's disk ([guide](/docs/guides/home-assistant-the-vm-first-sign-in-devices-backups-and-rest)) |
| Observability (infra-observability-01) | VictoriaMetrics, Loki (filesystem), Alertmanager and vmalert state | the VM's data disk | none (TASK-070 scope) |
| k3s | embedded etcd on the three servers | the servers' disks | none |
| AdGuard Home (dns-01, dns-02) | files (configuration from Git, statistics, query log) | the guests' disks | configuration rebuilt from Git |
| Garage | LMDB (its metadata engine) | `fast-pool/garage/meta` (one disk) | Garage's own snapshots every 6 h, kept on the same disk (TrueNAS's `fast-pool/ix-apps`): they help after a corrupt database, not after a lost disk ([guide](/docs/guides/garage#backup-and-recovery)); data: TASK-070 |

### Services with no data service of their own

Authentik (only `doku-pg`, which also holds its sessions and tasks: no Redis), Vaultwarden (`doku-pg`, attachments and its key in
`/var/lib/vaultwarden` on mgmt-vault-01), Windmill in k3s (`doku-pg`; the chart's PostgreSQL and MinIO are off), the
wiki (`doku-pg`; chart PostgreSQL off), Grafana (`doku-pg`), the media tools Seerr, Radarr, Sonarr and Prowlarr
(`doku-pg`), Homepage, Headlamp, Hubble, Renovate (its cache lives as long as the pod), the edge proxies,
qBittorrent (configuration files on `fast-pool/apps/qbit-vpn`), cert-manager, Alloy (write-ahead log only).

## Constraints

- The check sees only what the repository describes: the Forgejo and Nextcloud TrueNAS apps are `unmanaged`
  exceptions until they are files; versions of their bundled PostgreSQL were not read.
- Nothing in this inventory has a scheduled backup today; what covers each service and in which order it comes back: [backup and recovery](/docs/architecture/backup-and-recovery) (TASK-070). Garage and the shared cluster become the
  failure domain of every consumer.

### Repository leftovers

- None since #826 (2026-12-23), which removed `services/monitoring/compose.yml` with the deleted VM 208's playbooks.

## Key flows

- **A new service** names its database, bucket, cache or broker in the change that deploys it
  ([adding a service](/docs/guides/adding-a-service)); a database is an entry in `ansible/vars/postgresql-apps.yml`.
- **A consolidation** (TASK-071..076) moves one consumer, verifies it, and removes its exception in the same change.

### How the check works

`tests/data-services.py` (CI: the Validate workflow; locally in the offline-tests command) finds bundled data services
by image name (PostgreSQL, MySQL/MariaDB, MongoDB, Redis/Valkey/KeyDB, Memcached, RabbitMQ, Kafka, NATS, MinIO/Silo/
SeaweedFS/Garage, etcd; exporters and clients excluded), by chart toggle (read from the values, or the chart's
default when absent, `CHART_TOGGLES`), by server package in Ansible tasks, and by TrueNAS app (`CATALOG_APPS` for
catalog apps, images for custom ones). Each finding is keyed `(service, component)`: the directory under
`services/`, the Ansible role or the TrueNAS app, and the component family. A finding must be central or an
exception; an entry without a finding fails, except an exception marked `unmanaged`. Its self-test runs the scanner
on `tests/fixtures/data-services`.
