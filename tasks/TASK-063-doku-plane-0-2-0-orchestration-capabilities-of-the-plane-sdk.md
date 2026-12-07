---
id: TASK-063
title: "doku-plane 0.2.0: orchestration capabilities of the Plane SDK"
summary: Ready-work queries, assignment labels, comments, guarded state and priority transitions, modules and cycles, field ownership and conflict detection; reviewed release.
type: task
status: cancelled
superseded_by: [TASK-098]
priority: medium
milestone: M018
created: 2026-12-04
updated: 2026-12-07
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
  stage: consumer-integration
  agent: none
  workspace: ''
  branch: ''
  pr: doku-plane-sdk#4 (merged)
  ci: passed
  artifacts:
  - 'PyPI doku-plane 0.3.0 (doku-automation registry): wheel sha256 ce9125f65f3a44426eb10f0e9b81fa5f63b74f272baf1c1123df472cf9ba2e53, sdist 279da9546c2cd216a75bcc41bb5fc71a53699ff396dcc0a2e9aa35097ad71a00 (0.2.0 was never released: its fixes ship in 0.3.0)'
  blockers:
  - 'homelab-iac pins 0.3.0 and adapts the broker integration and its deployment constraints (TASK-056)'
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
| Reviews | four independent rounds: 0.2.0 (5 findings), the broker three times. Round 2 blocker: the broker appended to worker-owned spool files and followed symlinks (a planted link to ~/.bashrc), fixed with a lead-owned ledger, O_NOFOLLOW reads of the outbox only, O_EXCL publication. Round 3 blocker: an unbounded scan of an oversized line held the lock (sparse 16 TiB outbox), fixed with bounded reads and per-worker budgets; 401/403 and outages no longer reject requests. All should-fix items fixed; the shared-uid ack limit is documented | review-plane2, review-plane3; lead read of the bounded reader | 2026-12-04 |
| Release | lead in a clean clone as claude-worker: 333 tests, ruff check and format, build; PR CI green on 0ce9d76, fast-forward merged, tag v0.3.0, release job green; the registry wheel matches the tagged source | doku-plane-sdk#4, tag v0.3.0 | 2026-12-04 |
| Superseded by TASK-098 (records pass, TASK-114) | Delivered and kept: doku-plane 0.3.0 was released (tag v0.3.0, release job green, registry wheel matching the source, Release row above) and is the version homelab-iac pins (requirements-doku.txt doku-plane==0.3.0) until Plane is retired. Stops here: the broker integration of TASK-056 and further Plane SDK work; the SDK repository and its releases are kept and marked deprecated or archived after cutover (TASK-098) | Release row above; requirements-doku.txt; TASK-098 Context | 2026-12-07 |

## Completion summary

_Not completed._
