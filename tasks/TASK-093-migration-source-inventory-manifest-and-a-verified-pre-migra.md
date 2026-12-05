---
id: TASK-093
title: Migration source inventory, manifest and a verified pre-migration backup of Plane
summary: What Plane and Git hold today, which is authoritative per field, the migration manifest, and a recoverable backup of Plane's database, uploads and configuration
type: task
status: in-progress
priority: high
milestone: M025
created: 2026-12-05
updated: 2026-12-05
tags:
- openproject
- plane
- migration
- backup
depends_on: []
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
- i
- n
- v
- e
- n
- t
- o
- r
- y
- ','
- ' '
- a
- u
- t
- h
- o
- r
- i
- t
- y
- ' '
- p
- e
- r
- ' '
- f
- i
- e
- l
- d
- ','
- ' '
- e
- x
- c
- l
- u
- s
- i
- o
- n
- s
- ' '
- a
- n
- d
- ' '
- t
- h
- e
- ' '
- v
- e
- r
- i
- f
- i
- e
- d
- ' '
- b
- a
- c
- k
- u
- p
- ' '
- r
- e
- c
- o
- r
- d
- e
- d
- ' '
- i
- n
- ' '
- d
- o
- c
- s
- /
- i
- n
- v
- e
- s
- t
- i
- g
- a
- t
- i
- o
- n
- s
- /
- p
- l
- a
- n
- e
- '-'
- t
- o
- '-'
- o
- p
- e
- n
- p
- r
- o
- j
- e
- c
- t
- '-'
- m
- i
- g
- r
- a
- t
- i
- o
- n
- '-'
- s
- o
- u
- r
- c
- e
- '-'
- i
- n
- v
- e
- n
- t
- o
- r
- y
- '-'
- f
- i
- e
- l
- d
- '-'
- a
- u
- t
- h
- o
- r
- .
- m
- d
- ' '
- (
- '6'
- '4'
- ' '
- l
- i
- v
- e
- ' '
- i
- t
- e
- m
- s
- ' '
- a
- l
- l
- ' '
- w
- i
- t
- h
- ' '
- a
- ' '
- G
- i
- t
- ' '
- i
- d
- e
- n
- t
- i
- f
- i
- e
- r
- ','
- ' '
- '5'
- '3'
- ' '
- r
- e
- l
- a
- t
- i
- o
- n
- s
- ','
- ' '
- '1'
- ' '
- c
- o
- m
- m
- e
- n
- t
- ','
- ' '
- '0'
- ' '
- a
- t
- t
- a
- c
- h
- m
- e
- n
- t
- s
- ;
- ' '
- d
- u
- m
- p
- ' '
- r
- e
- s
- t
- o
- r
- e
- d
- ' '
- i
- n
- t
- o
- ' '
- a
- ' '
- d
- i
- s
- p
- o
- s
- a
- b
- l
- e
- ' '
- P
- o
- s
- t
- g
- r
- e
- S
- Q
- L
- ' '
- '1'
- '8'
- ' '
- w
- i
- t
- h
- ' '
- e
- q
- u
- a
- l
- ' '
- c
- o
- u
- n
- t
- s
- )
- .
- ' '
- O
- p
- e
- n
- ':'
- ' '
- t
- h
- e
- ' '
- m
- a
- c
- h
- i
- n
- e
- '-'
- r
- e
- a
- d
- a
- b
- l
- e
- ' '
- m
- a
- n
- i
- f
- e
- s
- t
- ' '
- c
- o
- m
- e
- s
- ' '
- f
- r
- o
- m
- ' '
- T
- A
- S
- K
- '-'
- '0'
- '9'
- '5'
- ' '
- p
- l
- a
- n
- ;
- ' '
- a
- ' '
- c
- o
- p
- y
- ' '
- o
- f
- ' '
- t
- h
- e
- ' '
- d
- u
- m
- p
- ' '
- o
- u
- t
- s
- i
- d
- e
- ' '
- t
- h
- e
- ' '
- w
- o
- r
- k
- s
- t
- a
- t
- i
- o
- n
program:
  repo: homelab-iac
  stage: implementation
  agent: lead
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

# Migration source inventory, manifest and a verified pre-migration backup of Plane

## Goal

A written inventory of what the Plane installation and the Git task records hold today, which of the two is authoritative for each field, a migration manifest with the counts and identifiers the destination must reproduce, and a pre-migration backup of Plane that has been restored once.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's decision of 2026-12-05: OpenProject Community Edition replaces Plane (reasons: native MCP for agents, REST API v3, project hierarchy, work package relations, saved queries and boards). A migration of the project-management backend, not a restart of the program: every task identifier, milestone, dependency, decision and piece of evidence is kept. The other workstreams (M023, M024) keep their capacity.
- Read on 2026-12-05 (lead, read-only): `make plane-sync-plan` reports ownership `git`, 64 items, 25 modules, 8 projects, 0 drift, 0 conflicts, 47 items awaiting the repository-project migration that will now not be run; `make plane-export` lists 64 active work items (62 in Program Management, 2 in the homelab-iac project, none in the six other repository projects), 106 relation ends (53 blocked-by pairs), one comment, no assignee, no parent; every Plane item carries the external id of a Git task record and no item exists only in Plane. Git holds 91 task records (64 with a program block) and 25 milestones.
- So the source of nearly every field is Git; Plane adds one comment, its states as last synchronized, uploads if any, and whatever archived, intake or draft items the export cannot list (to be read from the database backup).
- The backup uses supported means: a logical dump of Plane's database from the shared cluster, a copy of its object store (the bucket copy already made in Garage for TASK-071 is checked against the source), its chart values and secrets' names (values stay in Phase). Restored into a disposable target to prove it; nothing of Plane is deleted.

## Acceptance criteria

- [ ] The inventory is recorded (projects, identifiers, states, priorities, labels, modules, cycles, relations, comments, attachments, views, pages, members and service identities, archived or cancelled items, the synchronization state, the relay and broker), with the authority of each field stated.
- [ ] The migration manifest lists every source object with its stable identifier, its expected destination object and the mappings that have no exact equivalent, with their fallback.
- [ ] A consistent backup of Plane's database, uploads and configuration exists outside the cluster, and a restore into a disposable target reproduces the item and comment counts.
- [ ] Archived, intake and draft items are counted from the backup and either listed in the manifest or shown to be demonstration content.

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
