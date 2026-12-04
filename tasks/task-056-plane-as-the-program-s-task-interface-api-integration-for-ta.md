---
title: 'TASK-056 — Plane as the program''s task interface: API integration for tasks, dependencies, boards and agent assignments'
description: A client and sync path that mirror the program backlog into Plane (work items, states, relations, assignees, labels per repository and stage), validated before Plane becomes authoritative.
published: true
tags:
- task
- in-progress
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-056 — Plane as the program's task interface: API integration for tasks, dependencies, boards and agent assignments

> **ID:** TASK-056 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-056-plane-as-the-program-s-task-interface-api-integration-for-ta.md)

## Goal

Agents and the operator manage the program in Plane through its API, with one authoritative registry at any time.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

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
