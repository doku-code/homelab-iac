---
id: TASK-134
title: "Validation coverage guard: every test file is run by the validation or listed as an exception"
summary: Twelve test files ran in no workflow; a guard test fails when a test file is neither run by validate.yml nor excused with a reason. Review round 1 refused the first branch; a fix round is assigned.
type: task
status: in-progress
priority: medium
milestone: M024
created: 2026-12-08
updated: 2026-12-08
tags: []
depends_on: []
related: []
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-08: first branch (worker/task-126-gate-test-coverage 2cd12c72; its commits name TASK-126, which is the Plane retirement) reviewed: not mergeable (behind main: a stale exception for netbox-equivalence; the guard is textual; helm absent in the gate; make guards read the caller''s environment). Fix round assigned under this id; review saved by the lead'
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

# Validation coverage guard: every test file is run by the validation or listed as an exception

## Goal



## Context

Relevant documents, prior decisions and existing implementations to reuse:

-

## Acceptance criteria

- [ ]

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
