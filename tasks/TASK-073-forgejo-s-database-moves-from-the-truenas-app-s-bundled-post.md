---
id: TASK-073
title: Forgejo's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster
summary: Dump, restore into database forgejo on doku-pg, switch, verify, rollback kept; done with or before Forgejo's move to its own guest (ADR-020).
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
  authorization: 'needs the operator: TrueNAS as a client of the shared PostgreSQL (pg_hba and firewall) is an authentication and network change; the switch is a migration of a stateful service'
  workstream: Infrastructure
---

# Forgejo's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster

## Goal

Forgejo's database lives on the shared PostgreSQL cluster, not in the TrueNAS app's bundled PostgreSQL (against ADR-012).

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).
- Policy: [ADR-023](../docs/decisions/ADR-023-data-services-postgresql-first-on-the-shared-cluster-garage.md)
  (proposed); finding and current state: [data-service inventory](../docs/architecture/data-services.md) (TASK-069,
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
