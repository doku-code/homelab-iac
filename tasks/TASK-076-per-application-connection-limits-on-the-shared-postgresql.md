---
id: TASK-076
title: Per-application connection limits on the shared PostgreSQL
summary: postgresql-apps.yml gains a connection limit per role (ALTER ROLE ... CONNECTION LIMIT), sized from observed use, so that one application cannot exhaust max_connections for the others.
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
  authorization: 'additive configuration of the shared PostgreSQL through its Make target (ADR-021); no access broadened'
  workstream: Infrastructure
---

# Per-application connection limits on the shared PostgreSQL

## Goal

No application can use up the shared cluster's connections: each role has a connection limit.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).
- Policy: [ADR-023](../docs/decisions/ADR-023-data-services-postgresql-first-on-the-shared-cluster-garage.md)
  (proposed); finding and current state: [data-service inventory](../docs/architecture/data-services.md) (TASK-069,
  2026-12-04). The exception this task removes is listed in `services/data-services-exceptions.yaml`;
  `tests/data-services.py` fails once the bundled service is gone and the exception is still there, so both change
  together.
- Today: `max_connections: 200` for the cluster (`ansible/roles/patroni_postgresql/defaults/main.yml`), no limit per
  role. ADR-023 makes the shared cluster the default for every application.
- Size from observed use (`pg_stat_activity` per role at peak, read on a member) plus headroom; Windmill workers and
  Plane's Celery workers open the most.

## Acceptance criteria

- [ ] `connection_limit` per entry in `ansible/vars/postgresql-apps.yml`, applied by the role (`ALTER ROLE … CONNECTION LIMIT`), sum below `max_connections` minus reserved superuser and replication slots
- [ ] `tests/postgresql.py` checks the field and the sum
- [ ] applied; no application refused a connection afterwards (logs and the PostgreSQL dashboard)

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
