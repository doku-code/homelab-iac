---
title: TASK-076 — Per-application connection limits on the shared PostgreSQL
description: postgresql-apps.yml gains a connection limit per role (ALTER ROLE ... CONNECTION LIMIT), sized from observed use, so that one application cannot exhaust max_connections for the others.
published: true
tags:
- task
- planned
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-076 — Per-application connection limits on the shared PostgreSQL

> **ID:** TASK-076 · **Type:** task · **Status:** planned · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-076-per-application-connection-limits-on-the-shared-postgresql.md)

## Goal

No application can use up the shared cluster's connections: each role has a connection limit.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).
- Policy: [ADR-023](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage)
  (proposed); finding and current state: [data-service inventory](/docs/architecture/data-services) (TASK-069,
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
