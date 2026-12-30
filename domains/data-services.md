---
title: Databases and data services
description: 'Domain: The shared PostgreSQL, caches and brokers.'
published: true
tags:
- domain
editor: markdown
---

# Databases and data services

> The shared PostgreSQL, caches and brokers. Documents whose front matter names one of: `broker`, `bundled-database`, `cache`, `data-services`, `database`, `failover`, `patroni`, `pg_upgrade`, `postgresql`, `rabbitmq`, `redis`, `replication`, `valkey`, `zalando`. [All domains](/domains)

| Document | Type | Status | Summary |
|----------|------|--------|---------|
| [OpenProject 18.0.1 Helm chart 15.0.0 external PostgreSQL Garage MCP](/docs/reference/external/openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar) | api-reference | current | OpenProject 18.0.1 and chart 15.0.0 under Argo CD: pins, lookup values, external PostgreSQL and extensions, S3 on Garage, editions, MCP, API v3, sizing; sourced, UNVERIFIED marked |
| [Backup and recovery](/docs/architecture/backup-and-recovery) | architecture | current | Per service: data, backup mechanism, consistency, restore and its order, state, and whether a copy outside backup-pool is needed; the one-disk failure domain; follow-ups |
| [Data services: inventory and consolidation](/docs/architecture/data-services) | architecture | current | Every database, cache, broker and object store in the homelab: version, owner, consumers, data, backup, external-service support, security boundary and the ADR-023 recommendation. |
| [Target homelab platform architecture](/docs/architecture/platform) | architecture | current | Layers and owners of the rebuilt homelab: Proxmox cluster, k3s, Headlamp, external NVMe storage via CSI, PostgreSQL/Patroni, Phase, Argo CD, Windmill, runner; TrueNAS for backups. |
| [pgBackRest 2.60: S3 repository on Garage, encryption and Patroni](/docs/reference/external/pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro) | cli-reference | current | pgBackRest 2.60.1 (trixie-pgdg) for PostgreSQL 18 under Patroni: package, S3 calls Garage v2.6.0 serves, client-side encryption, settings and restore options |
| [ADR-013: Central PostgreSQL with Patroni](/docs/decisions/adr-013-central-postgresql-patroni) | decision | accepted | Applications get their own database, role and credentials on a shared PostgreSQL platform managed by Patroni (Zalando Postgres Operator pending validation), on external NVMe-backed PVCs. |
| [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) | decision | accepted | Operator decision 2026-11-17: the shared PostgreSQL platform is three Patroni VMs outside k3s with etcd and a virtual IP, not an operator inside k3s. |
| [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) | decision | accepted | Applications use the shared PostgreSQL, Garage and central caches and brokers; a bundled data server needs a listed exception with reason and task; embedded engines are fine. |
| [Forgejo backup](/docs/guides/forgejo-backup) | guide | current | What of Forgejo is copied to backup-pool and how (three replications, a daily pg_dump), its budget and alerts, the inventory, and make forgejo-restore-exercise |
| [Garage](/docs/guides/garage) | guide | current | The central S3 service on TrueNAS: administration interface behind Authentik, deployment, consumers, ZFS snapshots and replica, restore exercise, recovery, addressing style |
| [Media services (parked)](/docs/guides/media-stack) | guide | current | Parked since 2026-12-30 and how to un-park; what runs where, how a request travels from Seerr to the real library, what of the NAS is writable and why, the recycling bin, and how to operate, test, ba… |
| [OpenProject Community Edition](/docs/guides/openproject) | guide | current | OpenProject 18.0.1 CE on k3s via Argo CD: shared PostgreSQL, Garage, Phase secrets, Authentik identity over LDAPS (ADR-017 exception), live checklist, backup, rollback (TASK-092) |
| [Penpot](/docs/guides/penpot) | guide | current | Penpot 2.20.0 on k3s (chart 1.17.0): shared PostgreSQL, Garage, own Valkey, Authentik OIDC, no SMTP; runbook with the compatibility check (#683) |
| [Plane Community Edition on k3s](/docs/guides/plane) | guide | archived | Plane CE in k3s: deployment, sign-in, backups, and the program in Plane: projects, states, ownership, reconciliation, events, the worker broker, messages, promotion, recovery. |
| [PostgreSQL backups](/docs/guides/postgresql-backups) | guide | current | Native backups of doku-pg with pgBackRest into the Garage bucket doku-pg-backup: design, sizing, key custody and recovery, alerts, the restore drill and the lead's live checklist |
| [PostgreSQL major-version upgrade](/docs/guides/postgresql-major-version-upgrade-how-the-shared-cluster-move) | guide | current | What make postgresql-upgrade does, what it leaves behind, how to go back, and what the move from 17 to 18 on 2026-11-27 showed. |
| [Penpot 2.20.0 deployment readiness](/docs/investigations/penpot-2-20-deployment-readiness-chart-1-17-mcp-and-data-services) | investigation | current | Penpot 2.20.0 and chart penpot-1.17.0: versions, dependencies, MCP architecture (a connected browser tab is required), chosen values for #683, one Valkey exception |
| [Performance audit, baseline and Cilium adoption plan (2026-12-01)](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12) | investigation | current | Measured audit of hosts, Proxmox, network, storage, PostgreSQL, k3s and monitoring on 2026-12-01: findings by severity, the performance baseline to compare against, and the plan to replace Flannel wi… |
| [Helm charts and TrueNAS apps: bundled data services and external-service settings](/docs/reference/external/helm-charts-and-truenas-apps-bundled-data-services) | library-reference | current | Chart values that switch on bundled databases, caches, brokers and object stores, their defaults and external settings; what the TrueNAS apps and Phase bundle. |
| [homelab-iac — project vision and overview](/docs/project-overview) | overview | current | Authoritative vision, rolling-rebuild strategy, target stack and roadmap M000-M012, current status, confirmed decisions vs pending technical choices; read first. |
