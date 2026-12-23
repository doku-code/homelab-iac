---
title: Backup and recovery
description: 'Domain: Backups, the recovery bundle and how the platform comes back after a loss.'
published: true
tags:
- domain
editor: markdown
---

# Backup and recovery

> Backups, the recovery bundle and how the platform comes back after a loss. Documents whose front matter names one of: `backup`, `backups`, `break-glass`, `pbs`, `recovery`, `state`. [All domains](/domains)

| Document | Type | Status | Summary |
|----------|------|--------|---------|
| [TrueNAS 25.10 periodic snapshot and replication tasks](/docs/reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks) | api-reference | current | TrueNAS 25.10 snapshot task, replication and cron job API; zettarepl's receive and retention; the options and the guard that keep a local replica safe |
| [Backup and recovery](/docs/architecture/backup-and-recovery) | architecture | current | Per service: data, backup mechanism, consistency, restore and its order, state, and whether a copy outside backup-pool is needed; the one-disk failure domain; follow-ups |
| [Data services: inventory and consolidation](/docs/architecture/data-services) | architecture | current | Every database, cache, broker and object store in the homelab: version, owner, consumers, data, backup, external-service support, security boundary and the ADR-023 recommendation. |
| [pgBackRest 2.60: S3 repository on Garage, encryption and Patroni](/docs/reference/external/pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro) | cli-reference | current | pgBackRest 2.60.1 (trixie-pgdg) for PostgreSQL 18 under Patroni: package, S3 calls Garage v2.6.0 serves, client-side encryption, settings and restore options |
| [Proxmox Backup Server 4.2: unattended installation, proxmox-backup-manager and the cluster side](/docs/reference/external/proxmox-backup-server-4-2-unattended-installation-proxmox-ba) | cli-reference | current | PBS 4.2-1 ISO, proxmox-auto-install-assistant 9.2.14 answer file and prepare-iso, proxmox-backup-manager datastore/job/token/ACL/OpenID commands, proxmox-backup-client 4.2.15 key commands and client-… |
| [ADR-007: Archive the legacy workflow, keep live roots](/docs/decisions/adr-007-archive-legacy-workflow-keep-live-roots) | decision | accepted | Old AGENTS.md, roadmap, tasks and docs moved verbatim to docs/archive/codex-2026; legacy Terraform/Ansible code that still manages live resources stays at its path. |
| [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) | decision | accepted | PVCs come through CSI from NVMe-backed storage outside k3s on the physical hosts; TrueNAS only receives backups; Ceph (RBD, CephFS) is the future distributed layer. |
| [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) | decision | accepted | Authentik on k3s signs people in to the web interfaces; applications and groups are blueprints in Git, people live in Authentik, and each service keeps a local administrator. |
| [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) | decision | accepted | Phase, observability, Forgejo, Authentik and Vaultwarden move to one guest each on Proxmox; an edge proxy pair with a shared address fronts every name outside k3s; Traefik in k3s keeps the names of k… |
| [ADR-024: Proxmox Backup Server on TrueNAS, client-side encryption, the cluster side as a controlled operation](/docs/decisions/adr-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien) | decision | accepted | PBS 4.2 VM on TrueNAS, datastore on backup-pool; client-side encryption with independently recoverable keys (master key on paper and in the bundle's companion) and jobs created only after a verified… |
| [Current handoff and next steps](/docs/handoff) | guide | current | Read first in a new session: what exists, where the state lives, how to work from agent-compute-01, what the operator still has to do. |
| [Forgejo backup](/docs/guides/forgejo-backup) | guide | current | What of Forgejo is copied to backup-pool and how (three replications, a daily pg_dump), its budget and alerts, the inventory, and make forgejo-restore-exercise |
| [Garage](/docs/guides/garage) | guide | current | The central S3 service on TrueNAS: administration interface behind Authentik, deployment, consumers, ZFS snapshots and replica, restore exercise, recovery, addressing style |
| [OpenProject Community Edition](/docs/guides/openproject) | guide | current | OpenProject 18.0.1 CE on k3s via Argo CD: shared PostgreSQL, Garage, Phase secrets, Authentik identity over LDAPS (ADR-017 exception), live checklist, backup, rollback (TASK-092) |
| [Penpot](/docs/guides/penpot) | guide | current | Penpot 2.20.0 on k3s (chart 1.17.0): shared PostgreSQL, Garage, own Valkey, Authentik OIDC, no SMTP; runbook with the compatibility check (#683) |
| [Plane Community Edition on k3s](/docs/guides/plane) | guide | archived | Plane CE in k3s: deployment, sign-in, backups, and the program in Plane: projects, states, ownership, reconciliation, events, the worker broker, messages, promotion, recovery. |
| [Plane decommissioning: what was removed, the recovery archive, how to restore](/docs/guides/plane-decommissioning) | guide | current | TASK-126: Plane destroyed live on 2026-12-09; the age-encrypted final archive (where, checksum, contents), how to restore its database, what stays on purpose and the five live steps after the removal… |
| [PostgreSQL backups](/docs/guides/postgresql-backups) | guide | current | Native backups of doku-pg with pgBackRest into the Garage bucket doku-pg-backup: design, sizing, key custody and recovery, alerts, the restore drill and the lead's live checklist |
| [Proxmox Backup Server on TrueNAS](/docs/guides/proxmox-backup-server-on-truenas-install-configure-register) | guide | current | How the PBS VM on TrueNAS is built from the repository (VM file, unattended ISO, role pbs), its clients and their encryption keys, registered on doku-lab as a controlled operation, monitored, capacit… |
| [Wiki.js documentation portal](/docs/guides/wiki) | guide | current | How the documentation reaches Wiki.js, its one portal: the export, what stays on Forgejo, navigation, provenance, SDK repositories, Wiki tabs, alerts, the Charcoal Titanium theme, access and backup. |
| [Legacy homelab inventory](/docs/investigations/legacy-inventory) | investigation | needs-review | Legacy hosts, guests, services and local Terraform states, with retired hosts, stale state and endpoint hazards; starting point for the M000 live inventory. |
| [Performance audit, baseline and Cilium adoption plan (2026-12-01)](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12) | investigation | current | Measured audit of hosts, Proxmox, network, storage, PostgreSQL, k3s and monitoring on 2026-12-01: findings by severity, the performance baseline to compare against, and the plan to replace Flannel wi… |
| [pve-management bootstrap — readiness and implementation plan](/docs/investigations/pve-management-bootstrap) | investigation | current | Readiness, exact API privileges, SSH/TLS/state decisions, proposed VM values and the next step for provisioning mgmt-control-01 on pve-management; nothing applied. |
