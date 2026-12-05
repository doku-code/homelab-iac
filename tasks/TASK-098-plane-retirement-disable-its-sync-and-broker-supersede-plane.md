---
id: TASK-098
title: 'Plane retirement: disable its sync and broker, supersede Plane-only tasks, keep it recoverable, and the decommissioning proposal'
summary: Plane stopped but recoverable for the rollback period, its Plane-only tasks superseded with explicit relations, and the resources eligible for removal proposed to the operator
type: task
status: planned
priority: medium
milestone: M025
created: 2026-12-05
updated: 2026-12-05
tags:
- plane
- retirement
depends_on:
- TASK-097
related:
- M025
- ADR-022
related_decisions:
- ADR-027
- ADR-022
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- '2'
- '0'
- '2'
- '6'
- '-'
- '1'
- '2'
- '-'
- '0'
- '5'
- ':'
- ' '
- M
- '0'
- '2'
- '6'
- ':'
- ' '
- u
- n
- t
- i
- l
- ' '
- c
- u
- t
- o
- v
- e
- r
- ' '
- t
- h
- e
- ' '
- P
- l
- a
- n
- e
- ' '
- c
- a
- r
- d
- ' '
- i
- s
- ' '
- m
- a
- r
- k
- e
- d
- ' '
- l
- e
- g
- a
- c
- y
- ' '
- (
- T
- A
- S
- K
- '-'
- '1'
- '0'
- '0'
- )
- ;
- ' '
- a
- t
- ' '
- c
- u
- t
- o
- v
- e
- r
- ' '
- i
- t
- s
- ' '
- p
- r
- i
- m
- a
- r
- y
- ' '
- H
- o
- m
- e
- p
- a
- g
- e
- ' '
- c
- a
- r
- d
- ' '
- a
- n
- d
- ' '
- a
- n
- y
- ' '
- A
- u
- t
- h
- e
- n
- t
- i
- k
- ' '
- e
- n
- t
- r
- y
- ' '
- a
- r
- e
- ' '
- r
- e
- m
- o
- v
- e
- d
- ' '
- h
- e
- r
- e
- ;
- ' '
- i
- t
- s
- ' '
- d
- a
- t
- a
- ' '
- s
- t
- a
- y
- s
- ' '
- r
- e
- c
- o
- v
- e
- r
- a
- b
- l
- e
- ' '
- a
- n
- d
- ' '
- n
- o
- t
- h
- i
- n
- g
- ' '
- i
- s
- ' '
- d
- e
- l
- e
- t
- e
- d
- ' '
- w
- i
- t
- h
- o
- u
- t
- ' '
- t
- h
- e
- ' '
- o
- p
- e
- r
- a
- t
- o
- r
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
  authorization: 'granted 2026-12-05: the operator''s directive ''Autonomous Engineering Continuation and OpenProject Migration'' and ADR-021; Community Edition only (no purchase, trial or Enterprise feature); no deletion of Plane''s database, object storage, volumes or repositories without the operator''s explicit approval'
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

# Plane retirement: disable its sync and broker, supersede Plane-only tasks, keep it recoverable, and the decommissioning proposal

## Goal

Plane no longer acts as a backlog: its synchronization, broker and hooks are off, its Plane-only tasks are superseded with explicit relations, its entries and credentials are cleaned up, and it stays stopped but recoverable for the rollback period, with a proposal to the operator for what may be removed.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's decision of 2026-12-05: OpenProject Community Edition replaces Plane (reasons: native MCP for agents, REST API v3, project hierarchy, work package relations, saved queries and boards). A migration of the project-management backend, not a restart of the program: every task identifier, milestone, dependency, decision and piece of evidence is kept. The other workstreams (M023, M024) keep their capacity.
- Logical retirement and destruction of data are separate: nothing of Plane's database, object storage, volumes, repositories or backups is deleted without the operator's explicit approval.
- Plane-only work stops now: TASK-089 (description write policy), the Pages and Views module, the repository-project migration (47 items awaiting it), the broker timer and TASK-071's switch of Plane's attachments to Garage (taken out of the candidate on 2026-12-05; the attachments go from Plane's store straight into OpenProject's bucket). Completed Plane work stays completed: it is superseded, not failed.
- The doku-plane SDK repository and its releases are kept, marked deprecated or archived after cutover.

## Acceptance criteria

- [ ] Each open Plane-specific task is classified (continues for the migration, replaced, adapted, superseded, kept as history) with a supersession relation recorded.
- [ ] Sync jobs, the broker timer, scheduling hooks and port-forwards are off; the Homepage entry, service catalog, NetBox, monitoring, documentation and backup procedures name OpenProject; a legacy Plane entry stays only while it serves verification or rollback.
- [ ] Plane is scaled down or read-only and its restore has been shown (TASK-093's backup); obsolete automation credentials are revoked once nothing uses them.
- [ ] The decommissioning proposal lists the exact resources eligible for removal and the recovery evidence for each.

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
