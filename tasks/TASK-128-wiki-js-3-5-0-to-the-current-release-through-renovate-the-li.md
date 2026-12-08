---
id: TASK-128
title: "Wiki.js 3.5.0 to the current release through Renovate: the lifecycle's first end-to-end proof"
summary: "Renovate sees chart 3.5.0 to 3.8.1 but holds it under 'Pending Status Checks', and values.yaml pins image.tag without a repository so the image would stay behind: fix the declaration, let Renovate open the PR, review, merge, reconcile, verify live"
type: task
status: planned
priority: high
milestone: M017
created: 2026-12-08
updated: 2026-12-08
tags: []
depends_on: []
related:
- TASK-111
- TASK-029
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence: []
program:
  repo: homelab-iac
  stage: planned
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-08: the directive N of the operator (engineering integration, platform polish and software lifecycle), saved under .local/reviews/directives; approval boundaries unchanged except the decommissioning of Plane within its stated prerequisites'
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

# Wiki.js 3.5.0 to the current release through Renovate: the lifecycle's first end-to-end proof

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
