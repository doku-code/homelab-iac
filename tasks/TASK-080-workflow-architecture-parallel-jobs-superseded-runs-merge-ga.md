---
id: TASK-080
title: 'Workflow architecture: parallel jobs, superseded runs, merge-gate evidence reuse, reusable conventions for repositories'
summary: Validate split into independent jobs, superseded validation runs cancelled where safe, the merge gate's result reused for the identical commit, and one reusable CI contract for the SDK repositories.
type: task
status: planned
priority: medium
milestone: M024
created: 2026-12-04
updated: 2026-12-04
tags:
- program
depends_on:
- TASK-078
- TASK-079
related:
- ARCH-dokulab-program
- ADR-021
- ADR-008
related_decisions: []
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
  authorization: 'granted 2026-12-04: the operator''s CI/CD performance directive'
  workstream: Engineering Platform
---

# Workflow architecture: parallel jobs, superseded runs, merge-gate evidence reuse, reusable conventions for repositories

## Goal

The same or stronger validation in less wall-clock time, without copied workflow files.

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

- [ ] Validate's independent test groups run as parallel jobs; no required check removed
- [ ] concurrency groups cancel superseded validation runs; publication, deployment and state workflows are never cancelled
- [ ] the three workflows a push starts reviewed for duplication (documentation validation, wiki publication, validate)
- [ ] evidence reuse between the TASK-064 gate and CI for the exact same commit, fail closed, documented
- [ ] reusable workflows or a template verified against the deployed Forgejo version; SDK repositories consume it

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
