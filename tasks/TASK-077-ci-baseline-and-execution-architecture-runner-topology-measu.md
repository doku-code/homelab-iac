---
id: TASK-077
title: 'CI baseline and execution architecture: runner topology, measured bottlenecks, pool and trust-boundary decision'
summary: The verified runner topology and a measured baseline of queue and execution times across repositories, and the ADR for the general-purpose pool, the trusted publication path and the capacity policy.
type: task
status: in-progress
priority: high
milestone: M024
created: 2026-12-04
updated: 2026-12-07
tags:
- program
depends_on: []
related:
- ARCH-dokulab-program
- ADR-021
- ADR-008
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-05 baseline and topology recorded: docs/investigations/ci-cd-baseline-and-runner-topology-2026-12-04.md (Validate p50 168 s, p90 191 s; 148 of 183 runs in 7 days created with both slots taken; setup 39 s, tests 130 s sequential); the architecture ADR is being written with TASK-078'
- '2026-12-07: records pass (TASK-114): stage implementation → review: the ADR the 2026-12-05 line says is being written is on main as ADR-025 (status proposed, added in 74c417d4 and bd3c764a, 2026-12-05); what remains is its acceptance, the reconciliation with NetBox and the repository, and the stale-documentation check'
program:
  repo: homelab-iac
  stage: review
  agent: lead
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-04: the operator''s CI/CD performance directive (read-only discovery)'
  workstream: Engineering Platform
---

# CI baseline and execution architecture: runner topology, measured bottlenecks, pool and trust-boundary decision

## Goal

We know what limits CI today and what the target execution architecture is.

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

- [ ] runner topology recorded as observed (instances, versions, scopes, labels, capacity, host, resources, image, cache) and reconciled with Proxmox, NetBox and the repository
- [ ] baseline per workflow: median and p90 duration, concurrency, where the time goes inside Validate (setup, tests, scans), host pressure
- [ ] ADR: one general-purpose label for validation on every pool runner, trusted publication and deployment on separate runners or labels, capacity per runner from measurements, cache and image policy
- [ ] stale documentation corrected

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
