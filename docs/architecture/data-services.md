---
id: ARCH-data-services
title: "Data services: inventory and consolidation"
summary: "Every database, cache, broker and object store in the homelab: version, owner, consumers, data, backup, external-service support, security boundary and the ADR-023 recommendation."
type: architecture
status: current
importance: 4
created: 2026-12-04
updated: 2026-12-06
tags: [architecture, data-services, postgresql, garage, valkey, redis, rabbitmq, minio]
component: data-services
topics: [postgresql, s3, cache, broker, bundled-database, backup]
related: [ADR-023, ADR-015, ADR-012, ADR-020, ARCH-platform, M023, TASK-069]
related_decisions: [ADR-023, ADR-015, ADR-012, ADR-020]
related_implementations: [services/data-services.yaml, services/data-services-exceptions.yaml, tests/data-services.py, ansible/vars/postgresql-apps.yml]
source_paths: [services/data-services.yaml, services/truenas/apps/garage.yaml, services/garage/buckets.yaml, services/data-services-exceptions.yaml, tests/data-services.py]
---

# Data services: inventory and consolidation

## Overview

Every database, cache, broker and object store that runs in the homelab, what uses it and what should happen to it
under [ADR-023](../decisions/ADR-023-data-services-postgresql-first-on-the-shared-cluster-garage.md) (PostgreSQL first,
Garage for S3, central caches and brokers where compatible, explicit exceptions). Audit of 2026-12-04 (TASK-069):
the repository, plus the lead's read-only discovery of the same day (k3s workloads and volumes, Proxmox guests,
TrueNAS pools, datasets and apps). Versions are those running or pinned on that date.

The machine-readable part is two files that `tests/data-services.py` checks in CI: the central instances in
[`services/data-services.yaml`](../../services/data-services.yaml) and the allowed bundled ones in
[`services/data-services-exceptions.yaml`](../../services/data-services-exceptions.yaml). This page is the human view;
when they disagree, the files and the test win.

## Structure

### Central services (the targets)

| Service | Technology, version | Owner | Consumers | Data, persistence | Backup today | Security boundary | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `doku-pg` | PostgreSQL 18 (PGDG), Patroni, quorum synchronous replication; virtual address 192.168.0.60 (vip-manager) | platform: role `patroni_postgresql`, [ADR-015](../decisions/ADR-015-postgresql-runs-on-three-patroni-vms-outside-k3s.md) | databases `phase`, `grafana`, `netbox`, `windmill`, `authentik`, `vaultwarden`, `plane`, `wiki`, `openproject` (extensions `pg_trgm`, `btree_gist`, `unaccent` created by the role, TASK-092), `seerr`, `radarr` (+`radarr_log`), `sonarr` (+`sonarr_log`), `prowlarr` (+`prowlarr_log`) — `ansible/vars/postgresql-apps.yml` | pg-01..03 (VMs 361, 362, 363 on three nodes), data disk `/var/lib/postgresql/18/doku-pg`, three copies | **none scheduled yet**; designed: pgBackRest into Garage `doku-pg-backup`, daily, point in time ([guide](../guides/postgresql-backups.md), TASK-070); a full dump during `make postgresql-upgrade` | TLS and SCRAM only; `hostssl sameuser +app` per client range (`patroni_clients`: k3s nodes, media containers and the guests of the services listed), each database closed to other roles, superuser without a network rule; nftables on 5432; one role per application, no per-role connection limit yet (TASK-076) | central |
| Patroni's etcd | etcd from Debian (`etcd-server`, not pinned) | role `patroni_postgresql` | Patroni and vip-manager only | `/var/lib/etcd/doku-pg` on pg-01..03 | rebuilt from the members | member addresses only (2379, 2380) | internal to the cluster, not offered to applications |
| Garage (S3) | TrueNAS community app 1.3.0 (Garage v2.6.0), one node, replication factor 1; `https://s3.doku-lab.net`, path style, region `garage` ([guide](../guides/garage.md)) | TASK-068: `services/truenas/apps/garage.yaml`, buckets and keys `services/garage/buckets.yaml` | `garage-selftest` (two buckets, two keys); `openproject-attachments` (TASK-092: one read-write key, quota 20 GiB, CORS GET/HEAD from OpenProject's origin, set through the admin API); `plane-uploads` (bucket and three keys defined, TASK-071: Plane's read-write key, a read-only key for the mirror and backups, an owner-only admin key for CORS; Plane still on its bundled MinIO); `doku-pg-backup` (TASK-070: pgBackRest of `doku-pg`, a write key for the members and a read-only key for the restore drill, both in `/postgresql`, quota 40 GiB); all consumers audited in the [guide](../guides/garage.md#s3-consumers-audit-task-071) | data `backup-pool/garage/data` (quota 120 GiB), metadata `backup-pool/garage/meta` (10 GiB), one copy on a USB disk | metadata snapshots every 6 h (last two) on the apps pool; data: none (TASK-070) | a bucket and a key per consumer, key in the consumer's store path; admin token only in `/garage`; S3 through the edge, LAN only; admin API not routed; no anonymous or website access | central in code; **deployment pending** (the lead's checklist in the guide) |

### Application instances and bundled services

"External supported" says whether the application can use a central service of that kind, and where that was
checked ([chart toggles and catalog apps](../reference/external/helm-charts-and-truenas-apps-bundled-data-services.md)).

| Service, component | Technology, version | Owner | Consumers | Data, persistence | Backup today | External supported | Security boundary | Recommendation |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Plane object store | Silo (MinIO fork) `pgsty/silo:RELEASE.2026-09-16T00-00-00Z`, chart plane-ce 1.9.2 (`minio.local_setup: true`) | Plane (`services/plane`) | Plane api and worker: bucket `uploads` (attachments, uploads) | PVC 10 Gi `nvme-shared` (storage-01) | manual rclone copy ([Plane guide](../guides/plane.md#backups)), no schedule; after the switch it is the second copy, mirrored from Garage hourly | yes: `USE_MINIO=0`, `AWS_S3_ENDPOINT_URL`, `AWS_REGION`, key and bucket in `plane-garage-store`; the browser then reaches the endpoint ([reference](../reference/external/plane-1-5-1-external-s3-and-garage-s3-api.md)) | namespace `plane`, NetworkPolicies; root credentials in Secret `plane-doc-store` (Plane reads it while it uses MinIO; MinIO, its bucket Job and the mirror always); served under `plane.doku-lab.net/uploads` | **migrate**: Garage, TASK-071; reversible switch prepared (`services/plane/object-store.yaml`, [Plane guide](../guides/plane.md#object-storage)); Plane's live attachments then on `backup-pool`, the USB disk that is also the backup destination and is shared with PBS (ADR-023 allows it; not a PVC: ADR-012 holds); the store stays as the hourly-mirrored second copy until TASK-070's backups exist and the operator retires it |
| Plane cache | Valkey 7.2.11 (`valkey/valkey:7.2.11-alpine`, chart default image) | Plane | api, worker, beat-worker, live | PVC 256 Mi `local-path`; transient | none needed (cache) | yes: `redis.local_setup: false`, `REDIS_URL` in `plane-app-env` and `plane-live-env` | namespace `plane`, NetworkPolicies, no password inside the namespace | **migrate later**: central Valkey, TASK-072 |
| Plane broker | RabbitMQ 3.13.6 (`rabbitmq:3.13.6-management-alpine`) | Plane | Celery: api, worker, beat-worker | PVC 512 Mi `local-path`; queues transient | none needed | yes: `rabbitmq.local_setup: false`, `AMQP_URL` | namespace `plane`, NetworkPolicies; credentials in Secret `plane-rabbitmq` | **keep** (exception): the only AMQP consumer; a central broker would have one tenant. Reconsider with a second consumer |
| OpenProject cache | memcached 1.6.45 (`memcached:1.6.45-alpine@sha256:…`, the chart openproject 15.0.0's own Deployment, `memcached.bundled: true`) | OpenProject (`services/openproject`) | web, worker (Rails cache) | 64 MiB in memory, no volume; transient | none needed (cache) | yes: `memcached.bundled: false` with `memcached.connection`; a Redis cache store: not checked | namespace `openproject`, no password, reachable inside the cluster | **migrate later**: central cache, TASK-072 ([OpenProject guide](../guides/openproject.md)) |
| NetBox queue and cache | Valkey 9.1.3 (`docker.io/valkey/valkey:9.1.3-alpine`, own Deployment in `services/netbox/access.yaml`; the chart's sub-chart is off) | NetBox | NetBox web and worker (RQ tasks, cache) | no volume: `--save ""`, no AOF; 192 MB, `noeviction` | none needed | yes: `tasksDatabase.host`, `cachingDatabase.host` (chart 8.3.107) | namespace `netbox`, password from Secret `netbox-secrets` | **migrate later**: central Valkey, TASK-072 |
| Argo CD cache | Redis 8.6.4 (chart argo-cd 10.18.1, `redis.enabled` default true) | Argo CD (`services/argocd`) | application controller, repo server, server | no volume | none needed (cache) | yes: `redis.enabled: false` with `externalRedis.host` | namespace `argocd`; cache of the tool with cluster-wide write access | **keep** (exception): stays inside Argo CD's boundary |
| Phase queue and cache | Redis `docker.io/library/redis:alpine3.19` (a moving tag, version not pinned) | Phase (role `phase_console`, mgmt-secrets-01) | Phase backend and worker | container only; transient | none needed | yes: `REDIS_HOST`, `REDIS_PORT`, `REDIS_PASSWORD`, `REDIS_USER` (Phase docs) | bound to 127.0.0.1 on the VM, own password, none of Phase's keys | **keep** (exception, ADR-020): the secret store must not depend on k3s. Pin the image (open point) |
| Forgejo database | PostgreSQL bundled by the TrueNAS app `forgejo` (chart 1.2.61; PostgreSQL version not read) | Forgejo, TrueNAS catalog app, not described in the repository | Forgejo | dataset `fast-pool/apps/forgejo/postgres` (one NVMe disk, not redundant, since 2026-12-06); repositories on `tank/forgejo_repos` | **none** (no snapshot task, replication or cloud sync on TrueNAS, TASK-037) | yes: Forgejo's `[database]` section; the catalog app always deploys its `postgres` container | TrueNAS app network; live PostgreSQL on TrueNAS is against ADR-012 | **migrate**: database `forgejo` on `doku-pg`, TASK-073 (after a verified backup, TASK-070; with or before Forgejo's own guest, ADR-020) |
| Nextcloud database | PostgreSQL bundled by the TrueNAS app `nextcloud` (chart 2.3.98; versions not read) | Nextcloud, TrueNAS catalog app, not described in the repository | Nextcloud | dataset `fast-pool/apps/nextcloud/postgres_data` (one disk, since 2026-12-06); files on `tank/nextcloud/data` | **none** | yes: Nextcloud's `dbhost`; the catalog app always deploys its `postgres` container | TrueNAS app network; against ADR-012 | **migrate**: database `nextcloud` on `doku-pg`, TASK-074 |
| Nextcloud cache | Redis bundled by the same app (no volume) | Nextcloud | file locking and memory cache | transient | none needed | yes (Nextcloud `memcache.locking`); the catalog app always deploys it | TrueNAS app network | decided in TASK-074 (keep while Nextcloud is a catalog app) |
| Windmill legacy Compose | `postgres:18` in `services/windmill/compose.yml` | none: CT210 deleted 2026-11-21; Windmill runs in k3s on `doku-pg` | — | — | — | — | — | **retire** the file, TASK-075 |
| tfstate legacy role | PostgreSQL 17 (Debian) in `ansible/roles/tfstate` | none: CT300 deleted before 2026-11-24; OpenTofu state is local on the workstation | — | — | — | — | — | **retire**, TASK-075 |

### Where the TrueNAS apps keep their data (since 2026-12-06)

Garage, the configuration of the TrueNAS apps (Forgejo, Nextcloud, Plex, qbit-vpn), their bundled PostgreSQL and
TrueNAS's own `ix-apps` are on `fast-pool`: **one NVMe disk, no redundancy**. A ZFS snapshot on it is on the same disk
and is not a backup, and nothing on `fast-pool` is backed up today (TASK-070). The bulk data stays on `tank` (a mirror):
Forgejo's repositories, Nextcloud's files, Plex's media.

### Embedded engines (not violations, ADR-023 §5)

| Service | Engine | Data | Backup today |
| --- | --- | --- | --- |
| Jellyfin (CT381) | SQLite (Jellyfin supports nothing else) | `/var/lib/jellyfin` | `make media-backup` to the workstation, manual ([media stack](../guides/media-stack.md)) |
| Plex (TrueNAS app) | SQLite | `fast-pool/apps/plex` (one disk) | none known |
| Home Assistant (VM 390) | SQLite recorder | VM disk | Home Assistant's own backups on the VM's disk ([guide](../guides/home-assistant-the-vm-first-sign-in-devices-backups-and-rest.md)) |
| Observability (infra-observability-01) | VictoriaMetrics, Loki (filesystem), Alertmanager and vmalert state | the VM's data disk | none (TASK-070 scope) |
| k3s | embedded etcd on the three servers | the servers' disks | none |
| AdGuard Home (dns-01, dns-02) | files (configuration from Git, statistics, query log) | the guests' disks | configuration rebuilt from Git |
| Garage | LMDB (its metadata engine) | `fast-pool/garage/meta` (one disk) | Garage's own snapshots every 6 h, kept on the same disk (TrueNAS's `fast-pool/ix-apps`): they help after a corrupt database, not after a lost disk ([guide](../guides/garage.md#backup-and-recovery)); data: TASK-070 |

### Services with no data service of their own

Authentik (only `doku-pg`, which also holds its sessions and tasks: no Redis), Vaultwarden (`doku-pg`, attachments and its key in
`/var/lib/vaultwarden` on mgmt-vault-01), Windmill in k3s (`doku-pg`; the chart's PostgreSQL and MinIO are off), the
wiki (`doku-pg`; chart PostgreSQL off), Grafana (`doku-pg`), the media tools Seerr, Radarr, Sonarr and Prowlarr
(`doku-pg`), Homepage, Headlamp, Hubble, Renovate (its cache lives as long as the pod), the edge proxies,
qBittorrent (configuration files on `fast-pool/apps/qbit-vpn`), cert-manager, Alloy (write-ahead log only).

## Constraints

- The check sees only what the repository describes: the Forgejo and Nextcloud TrueNAS apps are `unmanaged`
  exceptions until they are files; versions of their bundled PostgreSQL were not read.
- Nothing in this inventory has a scheduled backup today; what covers each service and in which order it comes back: [backup and recovery](backup-and-recovery.md) (TASK-070). Garage and the shared cluster become the
  failure domain of every consumer.

### Repository leftovers

- `ansible/roles/garage` (Garage 2.4.1 for the deleted CT209) is not what TASK-068 deploys (a TrueNAS app) and is
  not reused; TASK-075 retires it, with the legacy `garage-plan`/`garage-apply`/`garage-configure` Make targets. The scanner does not see it (a binary download, not an image or package).
- `services/monitoring/compose.yml` (deleted VM 208) holds no data service in the ADR-023 sense; it stays out of scope.

## Key flows

- **A new service** names its database, bucket, cache or broker in the change that deploys it
  ([adding a service](../guides/adding-a-service.md)); a database is an entry in `ansible/vars/postgresql-apps.yml`.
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
