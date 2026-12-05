---
id: TASK-067
title: 'Shared Proxmox installation media on TrueNAS NFS: storage on every node, audit and consolidation, consumers'
summary: One NFS dataset on backup-pool holds ISOs, templates, import images and snippets for every Proxmox node; existing copies audited and consolidated; provisioning consumes it.
type: task
status: in-progress
priority: high
milestone: M023
created: 2026-12-04
updated: '2026-12-05'
tags:
- program
depends_on:
- TASK-065
related:
- ARCH-dokulab-program
- ADR-021
- ADR-012
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- 2026-12-05 worker branch imported (5 commits), merged as cand/067 with main, verification passed after adding the new root to the Renovate rules (tests/renovate.py); not yet reviewed, not live
- 2026-12-05 part 1 merged to main through the merge gate (storage definition, grants, consumers prepared); the storage is not registered yet
program:
  repo: homelab-iac
  stage: operational-verification
  agent: task-067-media (claude-worker, claude-opus-5-5, medium), stopped; lead for the live steps
  workspace: /srv/agent-work/task-067-media
  branch: task/task-067-media
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - 'live: pre-checks, then the one-time root pvesm add approved by the operator (printed command must equal the reviewed one), import into the root; then part 2 (worker/task-067-part2 e1447d716) through review and the gate'
  authorization: 'granted 2026-12-04: the operator''s P0 storage directive; removing a node-local copy needs it verified unused'
  workstream: Infrastructure
---

# Shared Proxmox installation media on TrueNAS NFS: storage on every node, audit and consolidation, consumers

## Goal

Installation media lives once, on shared storage, and every provisioning path uses it.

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

- [ ] NFS export of the media dataset restricted to the Proxmox hosts; storage `media` (or the chosen name) with the content types the installed Proxmox supports, on every node
- [ ] audit of node-local media with checksums and guest references; consolidation procedure; removal only of verified unused copies
- [ ] OpenTofu modules, image acquisition, the disposable-VM workflow and SDK consumers use the shared storage, with download locking and checksum reuse; no silent fallback to node-local storage
- [ ] tests for the consumers' storage selection and the fallback refusal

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
