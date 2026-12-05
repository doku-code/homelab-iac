---
title: 'TASK-078 — General-purpose runner pool: ci-runner-02 on pve-lab through IaC, shared label, tuned capacity on ci-runner-01'
description: A second CI runner VM on pve-lab from the published modules and collection, one shared validation label across organizations and repositories, capacity and memory of the existing runner set from measurements.
published: true
tags:
- task
- in-progress
- program
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-078 — General-purpose runner pool: ci-runner-02 on pve-lab through IaC, shared label, tuned capacity on ci-runner-01

> **ID:** TASK-078 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [5516013fd3bf](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/5516013fd3bf9ceee166cc9e7123c7c5c04548cd/tasks/TASK-078-general-purpose-runner-pool-ci-runner-02-on-pve-lab-through.md) · `tasks/TASK-078-general-purpose-runner-pool-ci-runner-02-on-pve-lab-through.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-078-general-purpose-runner-pool-ci-runner-02-on-pve-lab-through.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [TASK-077 — CI baseline and execution architecture: runner topology, measured bottlenecks, pool and trust-boundary decision](/tasks/task-077-ci-baseline-and-execution-architecture-runner-topology-measu)

## Goal

Validation jobs of any repository run on any free pool runner; four workstreams do not queue behind one VM.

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

- [ ] ci-runner-02 on pve-lab from an OpenTofu root using the published module, configured by the runner role; sized from the baseline without overcommitting pve-lab (it is also the holding node)
- [ ] one general-purpose label served by both runners for homelab-iac and the organizations; repository-specific labels only where a workload needs them
- [ ] ci-runner-01: capacity and memory from measurements (6 GiB with 5.8 used today), volumes pruned by a timer, job timeouts
- [ ] no publication or deployment credential on pool runners; the podman socket volume only on the trusted path
- [ ] registered in NetBox, Phase, monitoring and the catalog; rebuild procedure documented
- [ ] two repositories' jobs observed running at the same time on different runners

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
