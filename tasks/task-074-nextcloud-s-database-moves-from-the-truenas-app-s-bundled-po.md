---
title: TASK-074 — Nextcloud's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster
description: Nextcloud described as a TrueNAS app file, its PostgreSQL moved to doku-pg with a verified rollback; its bundled Redis assessed.
published: true
tags:
- task
- planned
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-074 — Nextcloud's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster

> **ID:** TASK-074 · **Type:** task · **Status:** planned · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [937f462bc5a2](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/937f462bc5a23c8478ed05ac6e78a0f7cda77a3d/tasks/TASK-074-nextcloud-s-database-moves-from-the-truenas-app-s-bundled-po.md) · `tasks/TASK-074-nextcloud-s-database-moves-from-the-truenas-app-s-bundled-po.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-074-nextcloud-s-database-moves-from-the-truenas-app-s-bundled-po.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [Data services: inventory and consolidation](/docs/architecture/data-services) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [TASK-069 — Data-service audit and the PostgreSQL-first contract: inventory, ADR, validation of new deployments](/tasks/task-069-data-service-audit-and-the-postgresql-first-contract-invento) · [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](/tasks/task-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha)

## Goal

Nextcloud's database lives on the shared PostgreSQL cluster, and the app is described as a file in this repository.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).
- Policy: [ADR-023](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage)
  (proposed); finding and current state: [data-service inventory](/docs/architecture/data-services) (TASK-069,
  2026-12-04). The exception this task removes is listed in `services/data-services-exceptions.yaml`;
  `tests/data-services.py` fails once the bundled service is gone and the exception is still there, so both change
  together.
- Today: the TrueNAS catalog app `nextcloud` (chart 2.3.98) always deploys `postgres` (`apps-pool/apps/nextcloud/postgres_data`)
  and `redis` beside Nextcloud; files on `tank/nextcloud/data`; no backup on the NAS. Live PostgreSQL on TrueNAS is
  against ADR-012. Describing the app as a file is the open item of TASK-037.
- The catalog app has no switch for an external database: moving it may mean a custom app (`services/truenas/apps`,
  `kind: custom`) or Nextcloud on its own guest. The bundled Redis is a transient lock and cache.

## Acceptance criteria

- [ ] Nextcloud described as a TrueNAS app file (`make truenas-plan` empty)
- [ ] target decided: catalog app pointed at `doku-pg`, custom app, or a guest; Redis kept as an application instance or moved to a central cache, recorded
- [ ] database `nextcloud` and role on `doku-pg`; the NAS (or the new guest) added to `patroni_clients` with the operator's approval
- [ ] backup verified, database migrated (`occ db:convert-type` or dump and restore), files and sharing checked; rollback kept until the operator's word
- [ ] the `nextcloud/*` exceptions updated or removed; `tests/data-services.py` passes

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
.venv/bin/python tests/data-services.py
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._
