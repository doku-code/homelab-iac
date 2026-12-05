---
title: 'TASK-080 — Workflow architecture: parallel jobs, superseded runs, merge-gate evidence reuse, reusable conventions for repositories'
description: Validate split into independent jobs, superseded validation runs cancelled where safe, the merge gate's result reused for the identical commit, and one reusable CI contract for the SDK repositories.
published: true
tags:
- task
- planned
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-080 — Workflow architecture: parallel jobs, superseded runs, merge-gate evidence reuse, reusable conventions for repositories

> **ID:** TASK-080 · **Type:** task · **Status:** planned · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [2d98eb62e939](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2d98eb62e9396f6ccd7959bc3974bd33fe2d29e7/tasks/TASK-080-workflow-architecture-parallel-jobs-superseded-runs-merge-ga.md) · `tasks/TASK-080-workflow-architecture-parallel-jobs-superseded-runs-merge-ga.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-080-workflow-architecture-parallel-jobs-superseded-runs-merge-ga.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [TASK-078 — General-purpose runner pool: ci-runner-02 on pve-lab through IaC, shared label, tuned capacity on ci-runner-01](/tasks/task-078-general-purpose-runner-pool-ci-runner-02-on-pve-lab-through) · [TASK-079 — CI runtime images and caching: prebuilt, digest-pinned tools instead of per-run installation](/tasks/task-079-ci-runtime-images-and-caching-prebuilt-digest-pinned-tools-i)

## Goal

The same or stronger validation in less wall-clock time, without copied workflow files.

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
