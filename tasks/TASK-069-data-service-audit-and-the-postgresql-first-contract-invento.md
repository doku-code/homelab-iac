---
id: TASK-069
title: 'Data-service audit and the PostgreSQL-first contract: inventory, ADR, validation of new deployments'
summary: Every database, cache, broker and object store in the homelab inventoried; a PostgreSQL-first, centralized data-service ADR; a test that refuses unapproved bundled data services.
type: task
status: in-progress
priority: high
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
  agent: task-069-dataservices (claude-worker, claude-opus-5-5, medium)
  workspace: /srv/agent-work/task-069-dataservices
  branch: task/task-069-dataservices
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: none (inventory and documentation; live discovery by the lead)
  workstream: Infrastructure
---

# Data-service audit and the PostgreSQL-first contract: inventory, ADR, validation of new deployments

## Goal

We know every data service that runs, and new deployments reuse the central ones by default.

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

- [ ] inventory (k3s, TrueNAS apps, Proxmox guests, Compose): technology, version, owner, consumers, data location, backup coverage, external-service support, recommendation
- [ ] ADR: PostgreSQL first on the shared cluster, Garage for S3, centralized caches and brokers where compatible, explicit exceptions
- [ ] a test in the Validate suite that finds bundled data services in manifests, Helm values and Compose files and refuses them unless listed as exceptions
- [ ] consolidation tasks registered for each actionable finding; the service-integration checklist and catalog updated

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
