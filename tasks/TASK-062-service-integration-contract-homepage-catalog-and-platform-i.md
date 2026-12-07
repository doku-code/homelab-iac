---
id: TASK-062
title: 'Service integration contract: Homepage, catalog and platform integration for every deployed service'
summary: Every deployed service gets its Homepage entry, DNS, TLS, auth, Phase, NetBox, monitoring, backup and documentation integrations, checked by a test; Plane and Renovate first
type: task
status: completed
priority: medium
milestone: M017
created: 2026-12-04
updated: 2026-12-07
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
- '2026-12-05: the operator directive on platform accessibility makes the contract permanent and adds accessibility evidence (the intended human and machine consumers shown to use the service, logging, verified machine authentication); milestone M026 carries the audit and the checks (TASK-099 to TASK-104), this task keeps the contract text and its consistency tests'
- '2026-12-07: records pass (TASK-114): completed. Criteria 1 to 3 on the Homepage and contract row (2026-12-04: cards, the AGENTS.md contract, docs/guides/adding-a-service.md, tests/service-integration.py; 17ffad4 is on main); criterion 4 moved to M026 (TASK-099 to TASK-104)'
program:
  repo: Homelab/homelab-iac
  stage: done
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: passed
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

- [x] Homepage entries for Plane (application, health indicator) and Renovate (headless: link to its Forgejo
      activity or documentation, CronJob health), in the existing groups and style
- [x] The service integration contract is recorded in the project instructions (`AGENTS.md`), in the service
      deployment documentation, and as an acceptance-criteria checklist for new service tasks
- [x] An offline test checks catalog/Homepage consistency: every routed host (IngressRoute or edge route) has a
      Homepage entry or an explicit, justified exemption
- [ ] Audit of recently deployed services; any missing integration becomes a corrective item — moved to M026 (TASK-099 to TASK-104), per the 2026-12-05 line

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

Completed 2026-12-07 (records pass, TASK-114): the Homepage cards for Plane and Renovate, the contract in AGENTS.md and the adding-a-service guide, and tests/service-integration.py are on main; the audit of deployed services moved to M026 (TASK-099 to TASK-104).
