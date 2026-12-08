---
id: TASK-114
title: "Records pass before the OpenProject migration: registry, superseded work, statuses against evidence, dependencies"
summary: "The program registry states what exists, superseded and Plane-only records are marked, completed records match their evidence, and checks keep it so, before the real migration plan"
type: task
status: in-progress
priority: high
milestone: M027
created: 2026-12-07
updated: 2026-12-08
tags:
- records
- openproject
- registry
depends_on:
- TASK-107
related: []
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence: []
program:
  repo: homelab-iac
  stage: implementation
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: "granted 2026-12-07: the operator's directive 'Post-Migration Engineering Assurance, Shared Engineering Standards and Performance Optimization' and ADR-021 (routine engineering; no destructive cleanup; approval boundaries unchanged)"
  workstream: Engineering Platform
---

<!--
Task: the operational unit that guides an agent through one implementation step.
Create when: work spans a session boundary or needs explicit verification evidence.
Status vocabulary: planned | in-progress | blocked | completed | cancelled.
Rules:
- Never mark completed without evidence (command output, test result, commit).
- If a command failed, record the failure. If nothing was verified, write "not verified".
- Keep summaries proportional: a small task needs two factual sentences, not a log.
- A feature or fix ships with its tests in the project's test framework, written in this task and listed in
  `related_tests`. If no test is possible, say why in `tests_justification`; `harness check` refuses a completed
  task that has implementation paths but neither.
-->

# Records pass before the OpenProject migration: registry, superseded work, statuses against evidence, dependencies

## Goal

The task records and the program registry are what the OpenProject migration copies and what the wiki export reads: make them true before the real run, and keep them true with checks instead of a person's memory.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- [audit part 4](../docs/investigations/engineering-audit-2026-12-part-4-operational-workflows-proje.md) A4-01 (fixed with this task's first change), A4-06, A4-07, A4-08, A4-14; [part 1](../docs/investigations/engineering-audit-2026-12-part-1-repository-architecture-sdk.md) A1-01, A1-08, A1-09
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
