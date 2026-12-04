---
id: TASK-061
title: 'doku-netbox v0.2.0: disposable leases and plan-file allocation checks'
summary: lease acquire|release|list by status changes only (never deletes), reconcile ignores released disposable records, allocation-check from a plan JSON anywhere.
type: task
status: in-progress
priority: high
milestone: M018
created: 2026-12-04
updated: 2026-12-04
tags:
- program
depends_on:
- TASK-052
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
  agent: task-061-leases (claude-worker session pending)
  workspace: /srv/agent-work/task-061-leases
  branch: task/task-061-leases
  pr: doku-netbox-sdk#2 (merged)
  ci: passed
  artifacts:
  - 'PyPI doku-netbox 0.2.0 (doku-automation registry): wheel sha256 6e14892d504d69053c2e239f8538282edf304fb5d13d9f89facabc4c6862a86d (0.1.0 was never published: main moved to 0.2.0 before the publishing bot existed)'
  blockers:
  - 'follow-up 0.2.1: apply.py:154 prints the lookup (a MAC address for dcim/mac-addresses) in the "N objects match" refusal; hardware addresses must never be printed (review-053 nit 5)'
  - 'consumer adoption in homelab-iac (TASK-053) and the first live disposable-VM run (TASK-058)'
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

- [ ] `doku-netbox lease acquire --role disposable --owner X --ttl 24h` takes the first slot whose IP is `reserved`, sets it `active`, assigns it to the slot's VM record (status `active`, custom fields lease id, owner, expires), re-reads to confirm; conflicts exit non-zero
- [ ] `lease release <name>`: record `offline`, lease fields cleared, IP `reserved` and unassigned; `lease list`
- [ ] reconcile does not flag released `disposable`-tagged records as missing
- [ ] `allocation-check --plan-json FILE` (plan JSON from any path)
- [ ] tests with a fake API that has no DELETE; release v0.2.0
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
| Implementation and review | lease acquire/release/show/list, allocation-check --plan-json; independent review round 1: 1 blocker (two acquires could both exit 0: the decision and the plan came from different reads), 3 should-fix, 3 nits; all closed (decide and plan from one read, release checks holder and assignment before writing, duplicate first-use record = conflict, documented residual: no conditional writes in NetBox, callers serialise and confirm with `lease show`); re-review: ship. Verified as claude-worker: ruff, 125 tests, build; PR CI success on 3fd4817; fast-forward merged | doku-netbox-sdk#2 | 2026-12-04 |
| Publication | tag v0.2.0 on 3fd4817 (main, CI green); release job published wheel and sdist through doku-ci | anonymous install as claude-worker in a clean venv: `doku-netbox --version` 0.2.0, `doku-netbox lease --help` lists acquire/release/show/list | 2026-12-04 |

## Completion summary

_Not completed._
