---
title: 'ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions'
description: Applications use the shared PostgreSQL, Garage and central caches and brokers; a bundled data server needs a listed exception with reason and task; embedded engines are fine.
published: true
tags:
- decision
- accepted
- postgresql
- garage
- s3
- valkey
- redis
- rabbitmq
- data-services
editor: markdown
date: '2026-12-22T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions

> **ID:** ADR-023 · **Type:** decision · **Status:** accepted · **Updated:** 2026-12-22 · **Source:** Homelab/homelab-iac · commit [f71dc71a3c8b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f71dc71a3c8b0ed1fe410ba5a76eb4443e97bf38/docs/decisions/ADR-023-data-services-postgresql-first-on-the-shared-cluster-garage.md) · `docs/decisions/ADR-023-data-services-postgresql-first-on-the-shared-cluster-garage.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-023-data-services-postgresql-first-on-the-shared-cluster-garage.md)
>
> **Related:** [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [Data services: inventory and consolidation](/docs/architecture/data-services) · [Adding a service](/docs/guides/adding-a-service) · [TASK-069 — Data-service audit and the PostgreSQL-first contract: inventory, ADR, validation of new deployments](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-069-data-service-audit-and-the-postgresql-first-contract-invento.md) · [TASK-068 — Garage on TrueNAS: s3.doku-lab.net, scoped buckets and keys, compatibility and negative-access tests](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-068-garage-on-truenas-s3-doku-lab-net-scoped-buckets-and-keys-co.md) · [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md) · [TASK-071 — Object-storage consolidation: Plane's bundled MinIO and other S3 consumers move to Garage](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-071-object-storage-consolidation-plane-s-bundled-minio-and-other.md) · [TASK-072 — Central Valkey for k3s applications: NetBox and Plane leave their own instances](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-072-central-valkey-for-k3s-applications-netbox-and-plane-leave-t.md) · [TASK-073 — Forgejo's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-073-forgejo-s-database-moves-from-the-truenas-app-s-bundled-post.md) · [TASK-074 — Nextcloud's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-074-nextcloud-s-database-moves-from-the-truenas-app-s-bundled-po.md) · [TASK-075 — Retire legacy definitions of deleted data servers: Windmill Compose, tfstate and Garage roles](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-075-retire-legacy-definitions-of-deleted-data-servers-windmill-c.md) · [TASK-076 — Per-application connection limits on the shared PostgreSQL](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-076-per-application-connection-limits-on-the-shared-postgresql.md) · [M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M023-p0-storage-backup-pool-proxmox-backup-server-shared-installa.md)

> Note of 2026-12-22 (#781): Plane, named below as a consumer and in the consolidation tasks (its Silo, RabbitMQ and Valkey; TASK-071, TASK-072), was destroyed on 2026-12-09 ([decommissioning](/docs/guides/plane-decommissioning), TASK-126).

## Context

Most applications already use the shared PostgreSQL cluster `doku-pg` (pg-01..03, Patroni, [ADR-015](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s)):
Phase, Grafana, NetBox, Windmill, Authentik, Vaultwarden, Plane, the wiki and the media tools. The audit of
2026-12-04 ([data services](/docs/architecture/data-services), TASK-069) found the rest: Plane bundles Silo (a MinIO
fork), RabbitMQ and Valkey; NetBox, Argo CD and Phase run their own Valkey or Redis; Forgejo and Nextcloud on TrueNAS
each bundle a PostgreSQL server, against [ADR-012](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) (no live
PostgreSQL on TrueNAS); two retired definitions (the Windmill Compose file, the tfstate role) still describe
PostgreSQL servers of deleted guests. Every bundled server is one more thing to back up, upgrade, secure and monitor,
and none of them has a backup today (TASK-070). Garage on TrueNAS (TASK-068) gives the homelab its S3 service.

## Decision

Proposed by the TASK-069 audit, for the lead and the operator to accept.

1. **PostgreSQL first.** An application that needs a relational database uses `doku-pg`: one database and one login
   role of the application's name (`ansible/vars/postgresql-apps.yml`), the database closed to every other role,
   `pg_hba` by client range and database name, TLS and SCRAM, the password in Phase (`/postgresql`), a connection
   limit per role (TASK-076), and the cluster's backups (TASK-070). An application that supports only MySQL or MariaDB
   is an exception until a shared instance is justified by a second consumer.
2. **Garage for S3.** An application that stores objects uses Garage (TASK-068): one bucket and one key per consumer,
   the key allowed on its own bucket only. No bundled MinIO, Silo or SeaweedFS.
3. **Central caches and brokers where compatible.** A cache or queue (Redis, Valkey) or a broker (RabbitMQ) is shared
   when the applications can use it without losing isolation: an ACL user and key prefix (or database number) per
   application, no persistence for a pure cache. An application keeps its own instance when isolation or
   compatibility requires it, and that is a listed exception with its reason:
   - a recovery-critical service on its own guest (ADR-020) does not depend on a cache in k3s (Phase);
   - a tool with cluster-wide write access keeps its cache inside its own boundary (Argo CD);
   - a broker with a single consumer is that consumer's instance until a second one appears (Plane's RabbitMQ).
4. **No bundled database server when the application supports an external one.** Chart toggles that deploy a
   database (`postgresql.enabled`, `postgres.local_setup`, …) are off; the service's values point at `doku-pg`.
5. **Embedded engines are not violations.** SQLite (Jellyfin, Plex, Home Assistant's recorder), a time-series store
   that *is* the service (VictoriaMetrics, Loki, Alertmanager's state), Garage's own metadata, Patroni's etcd and
   k3s's datastore are part of their product, not bundled servers.
6. **Exceptions are explicit.** `services/data-services-exceptions.yaml` lists each allowed bundled server: service,
   component, reason, and the consolidation task (or this ADR for a permanent exception). `services/data-services.yaml`
   lists the central instances. `tests/data-services.py` (CI) scans manifests, Helm values and chart defaults, Compose
   files, Ansible roles and TrueNAS apps, and fails for a bundled data service in neither file, and for an entry that
   no longer matches anything.
7. **A new service states its data services** in the change that deploys it: which database, bucket, cache or broker
   it uses ([adding a service](/docs/guides/adding-a-service)), bundled dependencies disabled.

## Alternatives considered

- **Each application keeps its bundled services** (the chart defaults) — simplest to deploy, but every application
  then carries its own backup, upgrade, monitoring and security work, and none of it is done today.
- **Everything central, no exceptions** — would make the secret store depend on k3s (against ADR-020) and put Argo
  CD's cache on an instance other applications can reach, for no operational gain at one user.
- **A PostgreSQL operator in k3s (CloudNativePG)** — a second PostgreSQL platform beside `doku-pg`, inside the cluster
  that recovery-critical services must survive (ADR-015, ADR-020).
- **A policy without a test** — the bundled services found by this audit came in through chart defaults nobody
  switched off; only a check in CI keeps the next one out.

## Consequences

- Consolidation tasks (M023): TASK-071 (Plane's S3 to Garage), TASK-072 (a central Valkey for NetBox and Plane),
  TASK-073 and TASK-074 (Forgejo's and Nextcloud's databases to `doku-pg`, which needs TrueNAS added to the cluster's
  allowed clients: a network and authentication change, the operator's approval), TASK-075 (retire the definitions of
  deleted data servers), TASK-076 (connection limits). Backups of the central services: TASK-070.
- The shared cluster and Garage become the failure domain of every application that uses them: their backups,
  monitoring and capacity are what this policy depends on (TASK-070, TASK-065).
- A new chart fails the test until its data-service toggles are listed in `CHART_TOGGLES`; a new TrueNAS catalog app
  until its bundled services are listed in `CATALOG_APPS`. That is the point: a reviewer decides once.
- The test sees only what the repository describes. Deployments installed by hand (the Forgejo and Nextcloud TrueNAS
  apps) are listed as `unmanaged` exceptions until they are described as files.
