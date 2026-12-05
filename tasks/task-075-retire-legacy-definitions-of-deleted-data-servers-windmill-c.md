---
title: 'TASK-075 — Retire legacy definitions of deleted data servers: Windmill Compose, tfstate and Garage roles'
description: services/windmill/compose.yml (CT210), ansible/roles/tfstate (CT300) and ansible/roles/garage (CT209) describe deleted guests; remove them with their CI steps and tests once nothing reads them.
published: true
tags:
- task
- planned
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-075 — Retire legacy definitions of deleted data servers: Windmill Compose, tfstate and Garage roles

> **ID:** TASK-075 · **Type:** task · **Status:** planned · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [937f462bc5a2](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/937f462bc5a23c8478ed05ac6e78a0f7cda77a3d/tasks/TASK-075-retire-legacy-definitions-of-deleted-data-servers-windmill-c.md) · `tasks/TASK-075-retire-legacy-definitions-of-deleted-data-servers-windmill-c.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-075-retire-legacy-definitions-of-deleted-data-servers-windmill-c.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [Data services: inventory and consolidation](/docs/architecture/data-services) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [TASK-069 — Data-service audit and the PostgreSQL-first contract: inventory, ADR, validation of new deployments](/tasks/task-069-data-service-audit-and-the-postgresql-first-contract-invento)

## Goal

The repository no longer describes PostgreSQL and Garage servers of guests that were deleted.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).
- Policy: [ADR-023](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage)
  (proposed); finding and current state: [data-service inventory](/docs/architecture/data-services) (TASK-069,
  2026-12-04). The exception this task removes is listed in `services/data-services-exceptions.yaml`;
  `tests/data-services.py` fails once the bundled service is gone and the exception is still there, so both change
  together.
- `services/windmill/compose.yml` (Windmill with `postgres:18` on CT210, deleted 2026-11-21; Windmill runs in k3s on
  `doku-pg`): read by `tests/windmill.py`, the compose-config verification command and its Validate step.
- `ansible/roles/tfstate`, `ansible/playbooks/configure-tfstate.yml`, `ansible/inventories/tfstate.yml` (PostgreSQL 17
  for the OpenTofu pg backend on CT300, deleted before 2026-11-24): read by `tests/tfstate-backups.py` and the
  Makefile. OpenTofu state is local on the workstation now; check the handoff before removing anything state-related.
- `ansible/roles/garage`, `configure-garage.yml`, `ansible/inventories/garage.yml` (Garage 2.4.1 on CT209, deleted):
  retire unless TASK-068 reuses them (it deploys the TrueNAS app).

## Acceptance criteria

- [ ] each definition confirmed unused (no guest, no Make target that reaches a live host)
- [ ] files removed with the tests, CI steps, verification commands and Make targets that read only them; `harness.yaml` and `AGENTS.md` commands updated
- [ ] the `windmill/postgresql` and `tfstate/postgresql` exceptions removed; `tests/data-services.py` passes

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
