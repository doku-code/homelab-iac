---
title: 'TASK-072 — Central Valkey for k3s applications: NetBox and Plane leave their own instances'
description: One Valkey in k3s with an ACL user per application; NetBox's queue and cache and Plane's cache move to it, or a recorded incompatibility keeps an application instance.
published: true
tags:
- task
- planned
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-072 — Central Valkey for k3s applications: NetBox and Plane leave their own instances

> **ID:** TASK-072 · **Type:** task · **Status:** planned · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [937f462bc5a2](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/937f462bc5a23c8478ed05ac6e78a0f7cda77a3d/tasks/TASK-072-central-valkey-for-k3s-applications-netbox-and-plane-leave-t.md) · `tasks/TASK-072-central-valkey-for-k3s-applications-netbox-and-plane-leave-t.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-072-central-valkey-for-k3s-applications-netbox-and-plane-leave-t.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [Data services: inventory and consolidation](/docs/architecture/data-services) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [TASK-069 — Data-service audit and the PostgreSQL-first contract: inventory, ADR, validation of new deployments](/tasks/task-069-data-service-audit-and-the-postgresql-first-contract-invento)

## Goal

NetBox and Plane use one central Valkey in k3s instead of an instance each, without losing isolation; or a recorded incompatibility keeps an application instance.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).
- Policy: [ADR-023](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage)
  (proposed); finding and current state: [data-service inventory](/docs/architecture/data-services) (TASK-069,
  2026-12-04). The exception this task removes is listed in `services/data-services-exceptions.yaml`;
  `tests/data-services.py` fails once the bundled service is gone and the exception is still there, so both change
  together.
- Today: NetBox runs Valkey 9.1.3 of its own (`services/netbox/access.yaml`, no persistence, `noeviction`, 192 MB;
  RQ tasks and cache); Plane runs the chart's Valkey 7.2.11 (`redis.local_setup: true`, 256 Mi `local-path`).
  Argo CD's Redis and Phase's Redis stay (ADR-023 exceptions). Both applications take an external address:
  NetBox `tasksDatabase`/`cachingDatabase`, Plane `REDIS_URL` with `redis.local_setup: false`.
- Isolation: an ACL user per application restricted to its key prefix (`~netbox:*`, `~plane:*`) or a database
  number each; NetBox's queue needs `noeviction`, which then applies to Plane's cache too: size `maxmemory` for both.

## Acceptance criteria

- [ ] central Valkey in k3s (pinned image, Argo CD, NetworkPolicy admitting only the consumers' namespaces, an ACL user and password per application from Phase, metrics and an alert)
- [ ] NetBox moved (tasks and cache), its own Valkey removed; background jobs and the sync checked
- [ ] Plane moved (`redis.local_setup: false`, `REDIS_URL`), its Valkey StatefulSet and PVC removed after the check
- [ ] the two exceptions removed from `services/data-services-exceptions.yaml`, the central instance listed in `services/data-services.yaml`; `tests/data-services.py`, `tests/netbox.py`, `tests/plane.py` pass
- [ ] or: the incompatibility found, recorded as the exception's reason with ADR-023 as its task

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
