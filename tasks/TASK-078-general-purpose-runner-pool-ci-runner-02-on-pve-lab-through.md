---
id: TASK-078
title: 'General-purpose runner pool: ci-runner-02 on pve-lab through IaC, shared label, tuned capacity on ci-runner-01'
summary: A second CI runner VM on pve-lab from the published modules and collection, one shared validation label across organizations and repositories, capacity and memory of the existing runner set from measurements.
type: task
status: blocked
priority: high
milestone: M024
created: 2026-12-04
updated: 2026-12-07
tags:
- program
depends_on:
- TASK-077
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
- 2026-12-05 worker branch imported (3 commits), merged as cand/078, decision renumbered ADR-025, verification passed; reviewed, not merged, not live
- '2026-12-05 Forgejo read-only: homelab-iac, the five doku-automation repositories and renovate-config are public with pull requests and Actions enabled; no fork and no fork pull request exists'
- '2026-12-05 review round 1 fixed by the worker (head bd3c764a3): fork-reachable registrations on the pool runner only, publication off by default with its registration removed, digest-pinned base image, job memory slice, scrape monitoring without widening the edge allow-list, read-only pool preflight'
- '2026-12-05 reviewed implementation merged to main through the merge gate (pool root, runner role with trusted placement, publication label homelab-publish off by default, capacity from size, monitoring by scrape); publish-ci-base.yml now asks for homelab-publish and is manual only: do not dispatch it before the publication process is enabled'
- '2026-12-07: records pass (TASK-114): status blocked: the implementation is merged to main (2026-12-05 line; d4081584 on main) and nothing live may start before the operator''s decisions in program.blockers; worker fields cleared (stopped, merged)'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: passed
  artifacts: []
  blockers:
  - 'operator decisions before any live step: apply the egress filter or accept its absence in writing (recommended: apply), the node for ci-runner-02, the optional trusted label on ci-runner-01'
  authorization: 'needs the operator: the decisions named in the blockers, before any live step; granted 2026-12-04: the operator''s CI/CD performance directive (additional runner capacity on pve-lab through IaC, runner identities and registration)'
  workstream: Engineering Platform
---

# General-purpose runner pool: ci-runner-02 on pve-lab through IaC, shared label, tuned capacity on ci-runner-01

## Goal

Validation jobs of any repository run on any free pool runner; four workstreams do not queue behind one VM.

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
