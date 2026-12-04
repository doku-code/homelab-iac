---
id: TASK-065
title: 'Storage foundation on backup-pool: datasets, zvols and quotas as code, capacity monitoring'
summary: TrueNAS datasets, zvols, quotas and NFS shares described as files with plan/apply over the supported API; backup-pool laid out as allocated; capacity alerts.
type: task
status: in-progress
priority: critical
milestone: M023
created: 2026-12-04
updated: 2026-12-04
tags:
- program
depends_on: []
related:
- ARCH-dokulab-program
- ADR-021
- ADR-012
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence: []
program:
  repo: homelab-iac
  stage: implementation
  agent: task-065-storage (claude-worker, claude-opus-5-5, medium)
  workspace: /srv/agent-work/task-065-storage
  branch: task/task-065-storage
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-04: the operator''s P0 storage directive (backup-pool confirmed; additive datasets and zvols)'
  workstream: Infrastructure
---

# Storage foundation on backup-pool: datasets, zvols and quotas as code, capacity monitoring

## Goal

TrueNAS storage objects become code: what backup-pool and apps-pool should hold is described in files, planned and applied through the TrueNAS API, and its capacity is monitored, so PBS, the installation media and Garage cannot exhaust the pool.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).
- Discovery 2026-12-04 (read-only): TrueNAS 25.10.7 (Intel N100, 15.4 GiB, VMs supported, 11.7 GB free for VMs), API over
  WebSocket JSON-RPC (`services/observability/truenas-exporter.py`, key in `/truenas`). Destination: the existing, empty
  pool `backup-pool` on a 1 TB USB Seagate Backup Plus Slim (899 GiB available), confirmed by the operator; a temporary
  single-disk location until a real backup disk is added, explicitly not resilient. SSD pool `apps-pool` (133 GiB free)
  holds an empty leftover `apps-pool/pbs_os`. The Garage app is in the TrueNAS community catalog (app 1.3.0, Garage
  v2.6.0). Proxmox: 30 guests, 1.5 TiB provisioned (788 GiB of it four stopped Windows VMs), no shared storage yet.
- Allocation on `backup-pool`: PBS datastore zvol 500 GiB (fully reserved); installation media dataset quota 100 GiB;
  Garage data quota 120 GiB and metadata quota 10 GiB; about 170 GiB (19 %) kept free. PBS system disk: a 32 GiB zvol on
  `apps-pool`. Retention: keep-last 3, daily 7, weekly 4, monthly 3.

## Acceptance criteria

- [ ] `services/truenas/storage.yaml` (or equivalent) describes datasets, zvols (size, sparse or reserved), quotas, reservations and NFS shares; `make truenas-storage-plan` shows differences, `truenas-storage-apply` (approval variable) creates and updates, never deletes or shrinks
- [ ] backup-pool and apps-pool laid out as allocated, applied live and planned empty afterwards
- [ ] capacity: alerts at 80 % and 90 % per pool and per quota through the existing Alertmanager route (Discord)
- [ ] tests with a fake TrueNAS API cover plan, apply, refusals (shrink, delete, unknown pool)
- [ ] documented: the single-disk failure domain, and the expansion path to a real backup disk (replication or pool migration)

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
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
