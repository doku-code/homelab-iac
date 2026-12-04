---
id: TASK-056
title: 'Plane as the program''s task interface: API integration for tasks, dependencies, boards and agent assignments'
summary: A client and sync path that mirror the program backlog into Plane (work items, states, relations, assignees, labels per repository and stage), validated before Plane becomes authoritative.
type: task
status: in-progress
priority: medium
milestone: M017
created: 2026-12-04
updated: 2026-12-04
tags:
- program
depends_on:
- TASK-055
related:
- ARCH-dokulab-program
- ADR-021
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence: []
program:
  repo: doku-automation/doku-plane-sdk + Homelab/homelab-iac
  stage: review
  agent: task-056-plane
  workspace: /srv/agent-work/task-056-plane
  branch: task/task-056-plane
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-04: ADR-021 (new SDK repository in doku-automation)'
---

# Plane as the program's task interface: API integration for tasks, dependencies, boards and agent assignments

## Goal

Agents and the operator manage the program in Plane through its API, with one authoritative registry at any time.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Acceptance criteria

- [ ] Package `doku-plane` with typed operations for work items, states, relations (blocked by), labels, assignees and comments; offline tests
- [ ] One-way sync from `tasks/` program blocks to a Plane project, idempotent, dry-run first
- [ ] A proposal ADR for the ownership switch (what Plane owns, what Git keeps) with the validation evidence

## Verification

Commands are fixed when the work is assigned; the release and consumer checks are run by the lead.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| doku-plane 0.1.0 (part 1) | 6 commits on task/task-056-plane: stdlib client (work-items, states, labels, relations, comments, cycles, modules; cursor paging; 429/5xx retry, never re-POST), generic sync by external_source+external_id, plan/apply CLI, docs/plane-api.md (verified against v1.5.1 source and developers.plane.so) | verified as claude-worker in a fresh clone: 60 passed, ruff clean, sdist+wheel built, gitleaks clean; independent review running | 2026-12-04 |

## Completion summary

_Not completed._
