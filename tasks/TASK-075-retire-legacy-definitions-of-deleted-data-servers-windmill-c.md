---
id: TASK-075
title: "Retire legacy definitions of deleted data servers: Windmill Compose, tfstate and Garage roles"
summary: services/windmill/compose.yml (CT210), ansible/roles/tfstate (CT300) and ansible/roles/garage (CT209) describe deleted guests; remove them with their CI steps and tests once nothing reads them.
type: task
status: planned
priority: low
milestone: M023
created: 2026-12-04
updated: 2026-12-04
tags:
- program
depends_on:
- TASK-069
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
  authorization: 'none needed: repository files only; nothing running is touched'
  workstream: Infrastructure
---

# Retire legacy definitions of deleted data servers: Windmill Compose, tfstate and Garage roles

## Goal

The repository no longer describes PostgreSQL and Garage servers of guests that were deleted.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).
- Policy: [ADR-023](../docs/decisions/ADR-023-data-services-postgresql-first-on-the-shared-cluster-garage.md)
  (proposed); finding and current state: [data-service inventory](../docs/architecture/data-services.md) (TASK-069,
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
