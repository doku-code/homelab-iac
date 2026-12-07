---
id: TASK-124
title: "Merge gate units: the gate account's kernel keyrings outlive its units"
summary: claude-gate's user and persistent keyrings are shared by every gate unit and seen by no search; filter add_key, keyctl and request_key on the units after one full run proves no step needs them
type: task
status: planned
priority: medium
milestone: M024
created: 2026-12-07
updated: 2026-12-07
tags: []
depends_on: []
related:
- TASK-118
- TASK-064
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
  authorization: 'granted 2026-12-07: discovered work registered by the lead under ADR-021 (routine engineering); approval boundaries unchanged'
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

# Merge gate units: the gate account's kernel keyrings outlive its units

## Goal

A gate unit can leave nothing behind for a later one: the gate account's kernel keyrings are the one place no search sees.

## Context

Found by the security review of TASK-118 part 2 (2026-12-07, older than that change):

- `scripts/lead-integrate.sh` checks between and after units that the gate account runs nothing (`pgrep`) and owns no
  file outside its runs directory (`find -user`). systemd's default `KeyringMode=private` gives each unit a new session
  keyring, but the account's user keyring and its persistent keyring (`keyctl get_persistent`, kept about three days
  after last use) are shared by every unit of the account, a later candidate's included.
- The author's analysis (worker, read of the repository, nothing run): no gate step uses kernel keyrings. `keyctl`
  appears only as a container feature in OpenTofu roots; the Python `keyring` package is only in the SDK upload
  environment and uses the D-Bus Secret Service; nothing calls `add_key`, `keyctl` or `request_key`.
- Proposed: `-p SystemCallFilter=~add_key keyctl request_key` with `-p SystemCallErrorNumber=EPERM` (without it a
  denied call kills the process) on both units' `gate_argv`; `expected_unit_argv` in `tests/merge-gate.py` changes
  with it. Not verified: that the manager sets up the unit's session keyring before it applies the filter, and that
  a full gate run passes with it. A cleanup with `keyctl` between units is the weaker alternative.

## Acceptance criteria

- [ ] the steps and checks units refuse `add_key`, `keyctl` and `request_key` (or the weaker cleanup, with the reason), in `gate_argv` and its test
- [ ] one full gate run with the filter passes with the same step results as without it, recorded
- [ ] the guide's security section names the keyrings among what a unit cannot leave behind
- [ ] a gate change: its own candidate with `--accept-gate-change` and an independent review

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
