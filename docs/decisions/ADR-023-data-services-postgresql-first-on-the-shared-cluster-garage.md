---
id: ADR-023
title: "Data services: PostgreSQL first on the shared cluster, Garage for S3, centralized caches and brokers, explicit exceptions"
summary: Applications use the shared PostgreSQL, Garage and central caches and brokers; a bundled data server needs a listed exception with reason and task; embedded engines are fine.
type: decision
status: accepted
importance: 4
created: 2026-12-04
updated: 2026-12-22
tags: [decision, postgresql, garage, s3, valkey, redis, rabbitmq, data-services]
component: data-services
topics: [postgresql, garage, s3, cache, broker, bundled-database, exceptions]
related: [ADR-012, ADR-015, ADR-020, ADR-011, ARCH-data-services, GUIDE-adding-a-service]
related_tasks: [TASK-069, TASK-068, TASK-070, TASK-071, TASK-072, TASK-073, TASK-074, TASK-075, TASK-076]
related_milestones: [M023]
supersedes: []
superseded_by: []
---

# ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions

> Note of 2026-12-22 (#781): Plane, named below as a consumer and in the consolidation tasks (its Silo, RabbitMQ and Valkey; TASK-071, TASK-072), was destroyed on 2026-12-09 ([decommissioning](../guides/plane-decommissioning.md), TASK-126).

## Context

Most applications already use the shared PostgreSQL cluster `doku-pg` (pg-01..03, Patroni, [ADR-015](ADR-015-postgresql-runs-on-three-patroni-vms-outside-k3s.md)):
Phase, Grafana, NetBox, Windmill, Authentik, Vaultwarden, Plane, the wiki and the media tools. The audit of
2026-12-04 ([data services](../architecture/data-services.md), TASK-069) found the rest: Plane bundles Silo (a MinIO
fork), RabbitMQ and Valkey; NetBox, Argo CD and Phase run their own Valkey or Redis; Forgejo and Nextcloud on TrueNAS
each bundle a PostgreSQL server, against [ADR-012](ADR-012-external-nvme-storage-truenas-backups.md) (no live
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
   it uses ([adding a service](../guides/adding-a-service.md)), bundled dependencies disabled.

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
