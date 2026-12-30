---
title: Garage object storage
description: 'Domain: The S3-compatible object store and its buckets.'
published: true
tags:
- domain
editor: markdown
---

# Garage object storage

> The S3-compatible object store and its buckets. Documents whose front matter names one of: `buckets`, `garage`, `minio`, `object-storage`, `s3`. [All domains](/domains)

| Document | Type | Status | Summary |
|----------|------|--------|---------|
| [Garage v2 admin API](/docs/reference/external/garage-v2-admin-api) | api-reference | current | Garage v2.6.0 admin API v2 endpoints, auth, layout, buckets, keys, metrics and health as TASK-068 uses them; the TrueNAS catalog app's configuration |
| [Garage web admin 0.2.2 behind forward authentication](/docs/reference/external/garage-web-admin-0-2-2-behind-forward-authentication) | api-reference | current | What Garage 2.6.0's built-in web interface loads and calls, how it authenticates, and what Traefik 3.7 forwardAuth and Authentik 2026.8.5's outpost do with its Authorization header |
| [OpenProject 18.0.1 Helm chart 15.0.0 external PostgreSQL Garage MCP](/docs/reference/external/openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar) | api-reference | current | OpenProject 18.0.1 and chart 15.0.0 under Argo CD: pins, lookup values, external PostgreSQL and extensions, S3 on Garage, editions, MCP, API v3, sizing; sourced, UNVERIFIED marked |
| [TrueNAS 25.10 periodic snapshot and replication tasks](/docs/reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks) | api-reference | current | TrueNAS 25.10 snapshot task, replication and cron job API; zettarepl's receive and retention; the options and the guard that keep a local replica safe |
| [Backup and recovery](/docs/architecture/backup-and-recovery) | architecture | current | Per service: data, backup mechanism, consistency, restore and its order, state, and whether a copy outside backup-pool is needed; the one-disk failure domain; follow-ups |
| [Data services: inventory and consolidation](/docs/architecture/data-services) | architecture | current | Every database, cache, broker and object store in the homelab: version, owner, consumers, data, backup, external-service support, security boundary and the ADR-023 recommendation. |
| [k3s v1.35.8 etcd snapshots to S3: flags, credentials, on-demand save, restore, ETCDSnapshotFile](/docs/reference/external/k3s-v1-35-8-etcd-snapshots-to-s3-flags-credentials-on-demand) | cli-reference | current | The etcd-s3 options of k3s v1.35.8+k3s1 as used for Garage (#723): flag names and defaults, credentials from the environment, on-demand save without restart, listing, cluster-reset restore, and the E… |
| [pgBackRest 2.60: S3 repository on Garage, encryption and Patroni](/docs/reference/external/pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro) | cli-reference | current | pgBackRest 2.60.1 (trixie-pgdg) for PostgreSQL 18 under Patroni: package, S3 calls Garage v2.6.0 serves, client-side encryption, settings and restore options |
| [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) | decision | accepted | Applications use the shared PostgreSQL, Garage and central caches and brokers; a bundled data server needs a listed exception with reason and task; embedded engines are fine. |
| [Garage](/docs/guides/garage) | guide | current | The central S3 service on TrueNAS: administration interface behind Authentik, deployment, consumers, ZFS snapshots and replica, restore exercise, recovery, addressing style |
| [OpenProject Community Edition](/docs/guides/openproject) | guide | current | OpenProject 18.0.1 CE on k3s via Argo CD: shared PostgreSQL, Garage, Phase secrets, Authentik identity over LDAPS (ADR-017 exception), live checklist, backup, rollback (TASK-092) |
| [Penpot](/docs/guides/penpot) | guide | current | Penpot 2.20.0 on k3s (chart 1.17.0): shared PostgreSQL, Garage, own Valkey, Authentik OIDC, no SMTP; runbook with the compatibility check (#683) |
| [Plane Community Edition on k3s](/docs/guides/plane) | guide | archived | Plane CE in k3s: deployment, sign-in, backups, and the program in Plane: projects, states, ownership, reconciliation, events, the worker broker, messages, promotion, recovery. |
| [PostgreSQL backups](/docs/guides/postgresql-backups) | guide | current | Native backups of doku-pg with pgBackRest into the Garage bucket doku-pg-backup: design, sizing, key custody and recovery, alerts, the restore drill and the lead's live checklist |
| [Penpot 2.20.0 deployment readiness](/docs/investigations/penpot-2-20-deployment-readiness-chart-1-17-mcp-and-data-services) | investigation | current | Penpot 2.20.0 and chart penpot-1.17.0: versions, dependencies, MCP architecture (a connected browser tab is required), chosen values for #683, one Valkey exception |
| [Garage 2.6 metadata snapshots: layout and restore](/docs/reference/external/garage-2-6-metadata-snapshots-layout-and-restore) | library-reference | current | What Garage v2.6.0 writes as a metadata snapshot (one file per engine in a UTC-time directory) and how it goes back in place; the upstream recovery page differs. |
| [Plane 1.5.1 on an external S3 store, and Garage v2.6.0's S3 API](/docs/reference/external/plane-1-5-1-external-s3-and-garage-s3-api) | library-reference | archived | Which values and variables of plane-ce 1.9.2 and Plane 1.5.1 select an external S3 store, how uploads and downloads reach the browser, and what Garage v2.6.0 supports of what Plane uses |
