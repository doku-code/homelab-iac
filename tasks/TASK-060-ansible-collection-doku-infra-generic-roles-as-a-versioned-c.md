---
id: TASK-060
title: 'Ansible collection doku.infra: generic roles as a versioned collection'
summary: Generic roles move to the doku.infra collection with environment values out of defaults, tests and a release.
type: task
status: in-progress
priority: medium
milestone: M018
created: 2026-12-04
updated: '2026-12-04'
tags:
- program
depends_on:
- TASK-049
related:
- ARCH-dokulab-program
- ADR-021
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence: []
program:
  repo: doku-automation/doku-ansible-collection
  stage: review
  agent: task-060-collection (claude-worker session pending)
  workspace: /srv/agent-work/task-060-collection
  branch: task/task-060-collection
  pr: doku-ansible-collection#1
  ci: pending
  artifacts: []
  blockers: []
  authorization: none
---

# Ansible collection doku.infra: generic roles as a versioned collection

## Goal

Configuration building blocks are reusable and versioned.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Acceptance criteria

- [ ] Collection `doku.infra` with the first roles whose defaults carry no DokuLab value
- [ ] Tests and release published to the organization registry; installation from requirements.yml verified
- [ ] homelab-iac adoption planned role by role

## Verification

Commands are fixed when the work is assigned; the release and consumer checks are run by the lead.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._
