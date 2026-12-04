---
id: TASK-074
title: Nextcloud's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster
summary: Nextcloud described as a TrueNAS app file, its PostgreSQL moved to doku-pg with a verified rollback; its bundled Redis assessed.
type: task
status: planned
priority: medium
milestone: M023
created: 2026-12-04
updated: 2026-12-04
tags:
- program
depends_on:
- TASK-069
- TASK-070
related:
- ARCH-dokulab-program
- ARCH-data-services
- ADR-023
- ADR-021
related_decisions:
- ADR-023
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence: []
program:
  repo: homelab-iac
  stage: planned
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'needs the operator: TrueNAS as a client of the shared PostgreSQL is an authentication and network change; the switch is a migration of a stateful service'
  workstream: Infrastructure
---

# Nextcloud's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster

## Goal

Nextcloud's database lives on the shared PostgreSQL cluster, and the app is described as a file in this repository.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).
- Policy: [ADR-023](../docs/decisions/ADR-023-data-services-postgresql-first-on-the-shared-cluster-garage.md)
  (proposed); finding and current state: [data-service inventory](../docs/architecture/data-services.md) (TASK-069,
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
