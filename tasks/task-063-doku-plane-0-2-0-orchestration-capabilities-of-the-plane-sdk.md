---
title: 'TASK-063 — doku-plane 0.2.0: orchestration capabilities of the Plane SDK'
description: Ready-work queries, assignment labels, comments, guarded state and priority transitions, modules and cycles, field ownership and conflict detection; reviewed release.
published: true
tags:
- task
- in-progress
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-063 — doku-plane 0.2.0: orchestration capabilities of the Plane SDK

> **ID:** TASK-063 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-063-doku-plane-0-2-0-orchestration-capabilities-of-the-plane-sdk.md)

## Goal

The orchestrator reads and changes Plane through one reviewed, generic SDK: board and ready work, guarded state and priority transitions with compare-and-set, idempotent event comments, milestone modules, demo cleanup, archive, and a guarded sync policy (design: ADR-022 and the Plane guide).


## Context

Relevant documents, prior decisions and existing implementations to reuse:

-

## Acceptance criteria

- [ ] Every capability verified against the Plane CE v1.5.1 server source; unsupported operations documented, none invented
- [ ] Board read and ready ordering; guarded transitions (compare-and-set, event keys) and priority changes; tests for conflicts and idempotency
- [ ] Sync: several modules per item, owned modules, create-only priority, guarded state policy, stale relations reported, drift and conflicts in the plan
- [ ] Demo cleanup that refuses anything a person edited; project archive
- [ ] Independent review, release 0.2.0 published, wheel and sdist checksums verified; the lead's live checks on SYNCTEST recorded
- [ ] Collaboration surfaces (operator's directive 2): offline worker CLI (mirror reads, outbox requests) separated from the orchestrator broker (policy-validated relay, mirror export, message delivery with durable cursors and acks), create across projects with relations, adopt, program board across projects, accept-dependency; Plane CE v1.5.1 permissions researched and documented

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
```

## Tests

Tests added or updated for this change (paths also listed in `related_tests`):

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._
