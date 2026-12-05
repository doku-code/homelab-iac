---
id: TASK-062
title: 'Service integration contract: Homepage, catalog and platform integration for every deployed service'
summary: Every deployed service gets its Homepage entry, DNS, TLS, auth, Phase, NetBox, monitoring, backup and documentation integrations, checked by a test; Plane and Renovate first
type: task
status: in-progress
priority: medium
milestone: M017
created: 2026-12-04
updated: 2026-12-04
tags:
- program
- homepage
depends_on: []
related:
- TASK-055
- TASK-054
- TASK-039
- ARCH-dokulab-program
related_decisions: []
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
- ' '
- d
- i
- r
- e
- c
- t
- i
- v
- e
- ' '
- o
- n
- ' '
- p
- l
- a
- t
- f
- o
- r
- m
- ' '
- a
- c
- c
- e
- s
- s
- i
- b
- i
- l
- i
- t
- y
- ' '
- m
- a
- k
- e
- s
- ' '
- t
- h
- e
- ' '
- c
- o
- n
- t
- r
- a
- c
- t
- ' '
- p
- e
- r
- m
- a
- n
- e
- n
- t
- ' '
- a
- n
- d
- ' '
- a
- d
- d
- s
- ' '
- a
- c
- c
- e
- s
- s
- i
- b
- i
- l
- i
- t
- y
- ' '
- e
- v
- i
- d
- e
- n
- c
- e
- ' '
- (
- t
- h
- e
- ' '
- i
- n
- t
- e
- n
- d
- e
- d
- ' '
- h
- u
- m
- a
- n
- ' '
- a
- n
- d
- ' '
- m
- a
- c
- h
- i
- n
- e
- ' '
- c
- o
- n
- s
- u
- m
- e
- r
- s
- ' '
- s
- h
- o
- w
- n
- ' '
- t
- o
- ' '
- u
- s
- e
- ' '
- t
- h
- e
- ' '
- s
- e
- r
- v
- i
- c
- e
- ','
- ' '
- l
- o
- g
- g
- i
- n
- g
- ','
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
- m
- a
- c
- h
- i
- n
- e
- ' '
- a
- u
- t
- h
- e
- n
- t
- i
- c
- a
- t
- i
- o
- n
- )
- ;
- ' '
- m
- i
- l
- e
- s
- t
- o
- n
- e
- ' '
- M
- '0'
- '2'
- '6'
- ' '
- c
- a
- r
- r
- i
- e
- s
- ' '
- t
- h
- e
- ' '
- a
- u
- d
- i
- t
- ' '
- a
- n
- d
- ' '
- t
- h
- e
- ' '
- c
- h
- e
- c
- k
- s
- ' '
- (
- T
- A
- S
- K
- '-'
- '0'
- '9'
- '9'
- ' '
- t
- o
- ' '
- T
- A
- S
- K
- '-'
- '1'
- '0'
- '4'
- )
- ','
- ' '
- t
- h
- i
- s
- ' '
- t
- a
- s
- k
- ' '
- k
- e
- e
- p
- s
- ' '
- t
- h
- e
- ' '
- c
- o
- n
- t
- r
- a
- c
- t
- ' '
- t
- e
- x
- t
- ' '
- a
- n
- d
- ' '
- i
- t
- s
- ' '
- c
- o
- n
- s
- i
- s
- t
- e
- n
- c
- y
- ' '
- t
- e
- s
- t
- s
program:
  repo: Homelab/homelab-iac
  stage: review
  agent: task-062-integration
  workspace: /srv/agent-work/task-062-integration
  branch: task/task-062-integration
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-04: operator (mandatory service integration contract; Homepage changes are pushed directly)'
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

# Service integration contract: Homepage, catalog and platform integration for every deployed service

## Goal

A deployed service is not operationally complete until it is integrated into the platform. The integrations it
needs are the Homepage directory entry, DNS, TLS and edge routing, authentication, Phase credentials, NetBox,
monitoring, backup and documentation. Plane and Renovate are fixed first.

## Context

- The operator noticed on 2026-12-04 that Plane (TASK-055) and Renovate (TASK-054) are missing from Homepage.
- Homepage is the central service directory (`services/homepage/config/services.yaml`, Charcoal Titanium design
  system TASK-039). A headless service gets an operational entry linked to an existing interface, never an
  invented dashboard.

## Acceptance criteria

- [ ] Homepage entries for Plane (application, health indicator) and Renovate (headless: link to its Forgejo
      activity or documentation, CronJob health), in the existing groups and style
- [ ] The service integration contract is recorded in the project instructions (`AGENTS.md`), in the service
      deployment documentation, and as an acceptance-criteria checklist for new service tasks
- [ ] An offline test checks catalog/Homepage consistency: every routed host (IngressRoute or edge route) has a
      Homepage entry or an explicit, justified exemption
- [ ] Audit of recently deployed services; any missing integration becomes a corrective item

## Verification

`.venv/bin/python tests/homepage.py`, the new consistency test, `make docs-maps-check`, `.venv/bin/harness check`;
live: Homepage shows the entries after the Argo CD sync (checked by the lead).

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Homepage and contract | 17ffad4, 6486886, dbf7e86, review fixes 5343e13, f209f92, d1e0099: cards for Plane (health on /api/instances/), Renovate (bot's Forgejo page, last CronJob run, late after one missed run), Hubble; AGENTS.md contract; GUIDE-adding-a-service; tests/service-integration.py | review-062: ship after 2 should-fix, re-review ship; verified as claude-worker (homepage, homepage-k3s, service-integration, theme, edge, renovate, plane; check-quality; harness check 0 errors; docs maps; gitleaks) | 2026-12-04 |

## Completion summary

_Not completed._
