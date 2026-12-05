---
title: TASK-073 — Forgejo's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster
description: Dump, restore into database forgejo on doku-pg, switch, verify, rollback kept; done with or before Forgejo's move to its own guest (ADR-020).
published: true
tags:
- task
- planned
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-073 — Forgejo's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster

> **ID:** TASK-073 · **Type:** task · **Status:** planned · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [937f462bc5a2](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/937f462bc5a23c8478ed05ac6e78a0f7cda77a3d/tasks/TASK-073-forgejo-s-database-moves-from-the-truenas-app-s-bundled-post.md) · `tasks/TASK-073-forgejo-s-database-moves-from-the-truenas-app-s-bundled-post.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-073-forgejo-s-database-moves-from-the-truenas-app-s-bundled-post.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [Data services: inventory and consolidation](/docs/architecture/data-services) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [TASK-069 — Data-service audit and the PostgreSQL-first contract: inventory, ADR, validation of new deployments](/tasks/task-069-data-service-audit-and-the-postgresql-first-contract-invento) · [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](/tasks/task-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha)

## Goal

Forgejo's database lives on the shared PostgreSQL cluster, not in the TrueNAS app's bundled PostgreSQL (against ADR-012).

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).
- Policy: [ADR-023](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage)
  (proposed); finding and current state: [data-service inventory](/docs/architecture/data-services) (TASK-069,
  2026-12-04). The exception this task removes is listed in `services/data-services-exceptions.yaml`;
  `tests/data-services.py` fails once the bundled service is gone and the exception is still there, so both change
  together.
- Today: the TrueNAS catalog app `forgejo` (chart 1.2.61) bundles PostgreSQL on `apps-pool/apps/forgejo/postgres`;
  repositories on `tank/forgejo_repos`; no backup on the NAS (TASK-037 inventory). Forgejo is the source of truth of
  this repository: never migrate it before a verified backup (TASK-070).
- ADR-020 moves Forgejo to its own guest `mgmt-git-01` with its database on the shared PostgreSQL. Doing the database
  first means the NAS (192.168.0.13) becomes a client of `doku-pg`; doing it with the guest move avoids that. Decide
  which, with the operator.

## Acceptance criteria

- [ ] decision recorded: database move alone (TrueNAS as a PostgreSQL client) or together with the move to `mgmt-git-01`
- [ ] database `forgejo` and role in `ansible/vars/postgresql-apps.yml`; client range added to `patroni_clients` only for the guest that runs Forgejo
- [ ] dump of the bundled database and of the repositories verified before the switch; restore into `forgejo`; row counts compared
- [ ] Forgejo switched (`[database]` to 192.168.0.60, `SSL_MODE=require`); sign-in, push, pull, Actions and packages checked; rollback path (the bundled database, untouched) kept until the operator's word
- [ ] the `forgejo/postgresql` exception removed; the Forgejo app described as a file or retired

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
