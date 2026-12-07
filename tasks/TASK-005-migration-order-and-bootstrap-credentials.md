---
id: TASK-005
title: "Migration order and bootstrap credential requirements"
summary: "Decide the service migration order and list every bootstrap credential and recovery prerequisite."
type: task
status: cancelled
priority: high
milestone: M010
created: 2026-11-12
updated: 2026-12-07
tags: [planning, migration]
depends_on: [TASK-003, TASK-004]
related: [ARCH-platform]
related_decisions: [ADR-001, ADR-004]
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence: []
---

# TASK-005 — Migration order and bootstrap credential requirements

> Roadmap 2026-11-14: moved from M000 to M010.

**Authorization:** READ_ONLY. A task status never authorizes a live change by itself.

## Goal

Turn the inventory into an executable migration sequence.

## Context

- TASK-002..004
- [ADR-001](../docs/decisions/ADR-001-rolling-infrastructure-rebuild.md)
- [ADR-004](../docs/decisions/ADR-004-secrets-phase-runtime-sops-bootstrap.md)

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
| Cancelled, no successor (records pass, TASK-114) | The rolling migration this order was to plan has happened: the old host was emptied and joined doku-lab as pve-compute on 2026-11-24 (handoff, cluster table); the bootstrap paths are defined by the recovery bundle (TASK-019, TASK-070). The dependency on TASK-002 (cancelled, superseded by TASK-030) is removed | docs/handoff.md; TASK-002 Cancelled row | 2026-12-07 |

## Completion summary

_Not completed._
