---
title: 'TASK-077 — CI baseline and execution architecture: runner topology, measured bottlenecks, pool and trust-boundary decision'
description: The verified runner topology and a measured baseline of queue and execution times across repositories, and the ADR for the general-purpose pool, the trusted publication path and the capacity policy.
published: true
tags:
- task
- in-progress
- program
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-077 — CI baseline and execution architecture: runner topology, measured bottlenecks, pool and trust-boundary decision

> **ID:** TASK-077 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [5e76f7ee1691](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/5e76f7ee16913f0358c6c99beaca655300221223/tasks/TASK-077-ci-baseline-and-execution-architecture-runner-topology-measu.md) · `tasks/TASK-077-ci-baseline-and-execution-architecture-runner-topology-measu.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-077-ci-baseline-and-execution-architecture-runner-topology-measu.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only)

## Goal

We know what limits CI today and what the target execution architecture is.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).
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
