---
id: TASK-124
title: "Merge gate units: the gate account's kernel keyrings outlive its units"
summary: claude-gate's user and persistent keyrings are shared by every gate unit and seen by no search; filter add_key, keyctl and request_key on the units after one full run proves no step needs them
type: task
status: completed
priority: medium
milestone: M024
created: 2026-12-07
updated: 2026-12-08
tags: []
depends_on: []
related:
- TASK-118
- TASK-064
related_decisions: []
related_implementations: [scripts/lead-integrate.sh, ansible/roles/agent_worker/tasks/merge_gate.yml, docs/guides/engineering-orchestration.md]
related_tests: [tests/merge-gate.py, tests/agent-worker.py]
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-07/08: worker/task-124-keyrings 1bebdce6: both gate units and the role''s sandbox proof refuse add_key, keyctl and request_key with EPERM (SystemCallFilter deny-list), OOMPolicy=stop pinned, stamp line syscall_deny=; tests/merge-gate.py rc 0 (335 s), tests/agent-worker.py ok. LIVE 2026-12-07 23:42Z (lead): a transient unit as claude-gate with the sandbox properties and the filter starts (no 237/KEYRING), keyctl(GET_KEYRING_ID) and add_key return EPERM; the same unit without the filter returns a keyring id. Independent security review (opus high, .local/reviews/124-keyrings-memory-review.md): nothing blocks; every other route to the shared keyrings closed (all local ABIs filtered, ProcSubset=pid, NoNewPrivileges, KeyringMode=private); no gate step uses these calls by reading. NOT yet verified: a full gate under the new properties (the rehearsal in a throwaway clone by the guide''s ''Accepting a change to the units'' properties'', then the first real integration with the new script on main).'
- '2026-12-08 02:20Z (lead), LIVE from main 196e734a: make agent-worker-configure rc=0 (ok=67 changed=1 failed=0: the workers'' slice file gained the explicit MemoryMax=infinity; the role''s proofs of the gate units ran in the same apply). The two gates that followed ran under these units: cand/op7 1916 s and cand/op8 1830 s, 75 steps ok each, memory peak of the steps unit 1.1 GiB on the second.'
program:
  repo: homelab-iac
  stage: done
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

- [x] the steps and checks units refuse `add_key`, `keyctl` and `request_key` (or the weaker cleanup, with the reason), in `gate_argv` and its test
- [x] one full gate run with the filter passes with the same step results as without it, recorded
- [x] the guide's security section names the keyrings among what a unit cannot leave behind
- [x] a gate change: its own candidate with `--accept-gate-change` and an independent review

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

The gate's steps and checks units refuse add_key, keyctl and request_key and carry their memory limits; the role proves both at apply (applied 2026-12-08) and two full gate runs passed under them with the same 75 step results (1916 s and 1830 s).
