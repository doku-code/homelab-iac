---
id: TASK-064
title: Enforced pre-merge validation of homelab-iac merge candidates
summary: One lead integration command runs the complete Validate suite on the exact merge candidate and refuses to merge or push on any failure; a pre-push hook enforces it for main.
type: task
status: in-progress
priority: medium
milestone: M016
created: 2026-12-04
updated: 2026-12-04
tags: []
depends_on: []
related: [ADR-021]
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence: []
program:
  repo: homelab-iac
  stage: review
  agent: task-064-merge-gate (claude-worker, claude-opus-5-5, medium); lead integrates
  workspace: /srv/agent-work/task-064-merge-gate
  branch: task/task-064-merge-gate
  pr: none
  ci: none
  artifacts: []
  blockers:
  - 'operator: approve the live apply of the agent_worker role on mgmt-control-01 (creates the claude-gate account and /opt/merge-gate-tools; the permission system refused it on 2026-12-04; check mode passes: ok=54 failed=0)'
  authorization: none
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

# Enforced pre-merge validation of homelab-iac merge candidates

## Goal

A homelab-iac merge candidate reaches `main` only after the complete validation suite has passed on that exact commit, run as the unprivileged worker account; any failure stops the chain before a merge or push.


## Context

Relevant documents, prior decisions and existing implementations to reuse:

-

## Acceptance criteria

- [ ] `scripts/merge-gate.sh` runs every applicable step of the workflows that run on a push to `main`, parsed from them, with a tested skip-list
- [ ] `scripts/lead-integrate.sh` is the one integration path: merge, indexes, gate as claude-worker, stamp, fast-forward and push only on success
- [ ] A pre-push hook refuses an unstamped push to `main`; the emergency bypass is logged
- [ ] `make` with no target no longer recreates the venv
- [ ] Tests offline in CI; the orchestration guide describes the path; the lead uses it for every integration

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
