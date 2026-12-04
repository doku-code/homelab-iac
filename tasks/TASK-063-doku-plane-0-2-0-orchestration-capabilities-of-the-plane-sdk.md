---
id: TASK-063
title: "doku-plane 0.2.0: orchestration capabilities of the Plane SDK"
summary: Ready-work queries, assignment labels, comments, guarded state and priority transitions, modules and cycles, field ownership and conflict detection; reviewed release.
type: task
status: in-progress
priority: medium
milestone: M018
created: 2026-12-04
updated: 2026-12-04
tags: []
depends_on: []
related: [TASK-056, ADR-022, GUIDE-plane]
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence: []
program:
  repo: doku-automation/doku-plane-sdk
  stage: implementation
  agent: task-063-plane-sdk (claude-worker)
  workspace: /srv/agent-work/task-063-plane-sdk
  branch: task/task-063-plane-sdk
  pr: none
  ci: none
  artifacts: []
  blockers: []
  authorization: none
  workstream: Automation SDK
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

# doku-plane 0.2.0: orchestration capabilities of the Plane SDK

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
