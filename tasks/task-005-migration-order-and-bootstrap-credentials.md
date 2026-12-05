---
title: TASK-005 — Migration order and bootstrap credential requirements
description: Decide the service migration order and list every bootstrap credential and recovery prerequisite.
published: true
tags:
- task
- planned
- planning
- migration
editor: markdown
date: '2026-11-14T00:00:00.000Z'
dateCreated: '2026-11-12T00:00:00.000Z'
---

# TASK-005 — Migration order and bootstrap credential requirements

> **ID:** TASK-005 · **Type:** task · **Status:** planned · **Updated:** 2026-11-14 · **Source:** Homelab/homelab-iac · commit [002a65a6d044](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/002a65a6d044d9e90cb99c93606b84e11dd82acc/tasks/TASK-005-migration-order-and-bootstrap-credentials.md) · `tasks/TASK-005-migration-order-and-bootstrap-credentials.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-005-migration-order-and-bootstrap-credentials.md)
>
> **Related:** [Target homelab platform architecture](/docs/architecture/platform) · [ADR-001: Rolling infrastructure rebuild](/docs/decisions/adr-001-rolling-infrastructure-rebuild) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [TASK-002 — Live read-only inventory of Proxmox hosts, guests and storage](/tasks/task-002-live-proxmox-inventory) · [TASK-003 — Service dependency, network/DNS and data/backup map](/tasks/task-003-service-dependency-and-data-map) · [TASK-004 — Representative PBS restore test](/tasks/task-004-pbs-representative-restore)

> Roadmap 2026-11-14: moved from M000 to M010.

**Authorization:** READ_ONLY. A task status never authorizes a live change by itself.

## Goal

Turn the inventory into an executable migration sequence.

## Context

- TASK-002..004
- [ADR-001](/docs/decisions/adr-001-rolling-infrastructure-rebuild)
- [ADR-004](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap)

## Acceptance criteria

- [ ] Ordered migration list with rationale, downtime and rollback per service
- [ ] Bootstrap credential list (names, owners, storage location type — no values)
- [ ] Hardware reclaim order (which host empties first)

## Verification

- Operator review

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
