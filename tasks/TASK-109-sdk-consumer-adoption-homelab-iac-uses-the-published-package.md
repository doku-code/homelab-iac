---
id: TASK-109
title: "SDK consumer adoption: homelab-iac uses the published packages, duplicate implementations reconciled and retired"
summary: "Each reusable package runs as a published artifact in an operational path of its consumer; local copies are reconciled into the library and retired or justified, with a check against reappearance"
type: task
status: planned
priority: high
milestone: M027
created: 2026-12-07
updated: 2026-12-07
tags:
- sdk
- adoption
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
  stage: planned
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: "granted 2026-12-07: the operator's directive 'Post-Migration Engineering Assurance, Shared Engineering Standards and Performance Optimization' and ADR-021 (routine engineering; read-only audit first; no destructive cleanup, no change to the operator's own agent harness upstream, approval boundaries unchanged)"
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

# SDK consumer adoption: homelab-iac uses the published packages, duplicate implementations reconciled and retired

## Goal

The packages the program published are what homelab-iac actually runs: for each one the intended consumer uses the published immutable artifact in an operational path, and the local copy is gone or justified.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- the adoption matrix and duplicate inventory of TASK-107 decide the order
- OpenTofu state addresses and resource ownership are preserved: adopting a published module needs a plan with no replacement; adopting a collection role needs equal rendered configuration; bootstrap and recovery paths stay independently recoverable

## Acceptance criteria

- [ ] For every reusable package: the consumer's dependency pin, the runtime path that invokes it, and evidence of an operational run; or the package is recorded as awaiting a consumer, an approved experiment, premature, obsolete or to consolidate.
- [ ] Each duplicate or diverging implementation is reconciled into the authoritative library (new release where needed), the consumer updated, behaviour shown equal or better, and the copy retired; deliberately kept recovery implementations are documented and tested.
- [ ] A proportionate automated check fails when an extracted generic implementation reappears in a consumer repository.
- [ ] No consumer is invented to improve the figures.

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
