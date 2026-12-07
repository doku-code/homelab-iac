---
id: TASK-061
title: 'doku-netbox v0.2.0: disposable leases and plan-file allocation checks'
summary: lease acquire|release|list by status changes only (never deletes), reconcile ignores released disposable records, allocation-check from a plan JSON anywhere.
type: task
status: in-progress
priority: high
milestone: M018
created: 2026-12-04
updated: 2026-12-07
tags:
- program
depends_on: []
related:
- ARCH-dokulab-program
- ADR-021
- TASK-058
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence: []
program:
  repo: doku-automation/doku-netbox-sdk
  stage: consumer-integration
  agent: none
  workspace: ''
  branch: ''
  pr: doku-netbox-sdk#2, doku-netbox-sdk#5 (merged)
  ci: passed
  artifacts:
  - 'PyPI doku-netbox 0.2.1 (doku-automation registry): wheel sha256 79ed59c2c024695ee393a3f26f2b1755dbbbb396d5cf64a9dd48a87126c27afd, sdist 09e9cbf51a74984dcf3b3318a34f075950b88d6de056b3ca8ad8943ca059f41c'
  - 'PyPI doku-netbox 0.2.0 (doku-automation registry): wheel sha256 6e14892d504d69053c2e239f8538282edf304fb5d13d9f89facabc4c6862a86d (0.1.0 was never published: main moved to 0.2.0 before the publishing bot existed)'
  blockers:
  - 'criterion 3: a netbox-plan after a disposable-vm-down that shows no review line for the released slot (the lead''s live read); the first uninterrupted live run it waited for is done (TASK-058, completed: run 3 and run 4 on 2026-12-05)'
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

# doku-netbox v0.2.0: disposable leases and plan-file allocation checks

## Goal

The disposable-VM workflow (TASK-058) claims and releases fixed slots in NetBox through the SDK, never deleting a record.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

-

## Acceptance criteria

- [x] `doku-netbox lease acquire --role disposable --owner X --ttl 24h` takes the first slot whose IP is `reserved`, sets it `active`, assigns it to the slot's VM record (status `active`, custom fields lease id, owner, expires), re-reads to confirm; conflicts exit non-zero
- [x] `lease release <name>`: record `offline`, lease fields cleared, IP `reserved` and unassigned; `lease list`
- [ ] reconcile does not flag released `disposable`-tagged records as missing
- [x] `allocation-check --plan-json FILE` (plan JSON from any path)
- [x] tests with a fake API that has no DELETE; release v0.2.0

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
| Implementation and review | lease acquire/release/show/list, allocation-check --plan-json; independent review round 1: 1 blocker (two acquires could both exit 0: the decision and the plan came from different reads), 3 should-fix, 3 nits; all closed (decide and plan from one read, release checks holder and assignment before writing, duplicate first-use record = conflict, documented residual: no conditional writes in NetBox, callers serialise and confirm with `lease show`); re-review: ship. Verified as claude-worker: ruff, 125 tests, build; PR CI success on 3fd4817; fast-forward merged | doku-netbox-sdk#2 | 2026-12-04 |
| Publication | tag v0.2.0 on 3fd4817 (main, CI green); release job published wheel and sdist through doku-ci | anonymous install as claude-worker in a clean venv: `doku-netbox --version` 0.2.0, `doku-netbox lease --help` lists acquire/release/show/list | 2026-12-04 |
| 0.2.1: no hardware address in any output, public extension hook | review: no blockers, 5 should-fix and 4 nits, all fixed (redact before cutting, review lines stored redacted, redacted reprs, `discover` refuses a terminal without `--stdout`, `apply_plan(extra_paths=)`); the new leak tests fail against the old code. Lead in a clean clone as claude-worker: 185 tests, ruff, build. PR CI green, fast-forward merged, tag v0.2.1, release job green; the registry wheel matches the tagged source | doku-netbox-sdk#5, tag v0.2.1 | 2026-12-04 |
| Consumer on 0.2.1 | homelab-iac pins 0.2.1 by hash; `scripts/netbox-sync.py` uses only the public API (`planner_factory`, `Planner.key`, `extra_paths`), and `tests/netbox.py` fails on any private name; human text redacted with `redact_text`. Every Validate test as claude-worker, including collection-adoption and stage-a; `netbox-equivalence` unchanged. Live, read-only: `make netbox-plan` with 0.2.1 installed, before and after the merge: 0 to create, 0 to update, nothing deleted | a74bda7, 3ca858c | 2026-12-04 |
| Records pass (TASK-114) | Criteria 1, 2, 4 and 5 checked on the Implementation and Publication rows (acquire/release/show/list, --plan-json, fake API tests, v0.2.0); the empty criterion removed; criterion 3 stays open (a live read). Dependency on TASK-052 removed: this record superseded it | rows above; TASK-058 | 2026-12-07 |

## Completion summary

_Not completed._
