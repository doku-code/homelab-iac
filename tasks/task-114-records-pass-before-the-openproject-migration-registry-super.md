---
title: 'TASK-114 — Records pass before the OpenProject migration: registry, superseded work, statuses against evidence, dependencies'
description: The program registry states what exists, superseded and Plane-only records are marked, completed records match their evidence, and checks keep it so, before the real migration plan
published: true
tags:
- task
- planned
- records
- openproject
- registry
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# TASK-114 — Records pass before the OpenProject migration: registry, superseded work, statuses against evidence, dependencies

> **ID:** TASK-114 · **Type:** task · **Status:** planned · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [2a5197db3953](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2a5197db395331de5ab66847c96737ae98f29031/tasks/TASK-114-records-pass-before-the-openproject-migration-registry-super.md) · `tasks/TASK-114-records-pass-before-the-openproject-migration-registry-super.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-114-records-pass-before-the-openproject-migration-registry-super.md)
>
> **Related:** [TASK-107 — Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject](/tasks/task-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt)

## Goal

The task records and the program registry are what the OpenProject migration copies and what the wiki export reads: make them true before the real run, and keep them true with checks instead of a person's memory.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- [audit part 4](/docs/investigations/engineering-audit-2026-12-part-4-operational-workflows-proje) A4-01 (fixed with this task's first change), A4-06, A4-07, A4-08, A4-14; [part 1](/docs/investigations/engineering-audit-2026-12-part-1-repository-architecture-sdk) A1-01, A1-08, A1-09
- the real migration plan (TASK-095) freezes the fields Git owns: this pass comes before it

## Acceptance criteria

- [ ] No list field of a record holds one-character items (twelve repaired on 2026-12-07; `program-board --check` refuses it).
- [ ] The registry rows of `docs/architecture/dokulab-program.md` match the tags, releases and packages that exist, with the six maturity stages as columns (with TASK-108), and a check compares the rows with the pinned versions the repository consumes; the wiki export then publishes the current SDK releases.
- [ ] Superseded records carry `superseded_by` (TASK-052, TASK-089, the Plane-only records per TASK-098); no open record depends on a cancelled one without a note.
- [ ] Completed records have their criteria checked or a stated reason; implementation tasks whose package runs in production are closed at their stage; `program` blocks agree with Git.
- [ ] The orchestration guide says the Plane path is suspended; ADR-022 is superseded at the cutover (TASK-097).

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
