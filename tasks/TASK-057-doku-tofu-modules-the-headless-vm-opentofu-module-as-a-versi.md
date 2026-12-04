---
id: TASK-057
title: 'doku-tofu-modules: the headless-vm OpenTofu module as a versioned Git-tagged module'
summary: Move terraform/modules/headless-vm into doku-automation/doku-tofu-modules with tests and a v1.0.0 tag; homelab-iac stacks consume it by tag with a no-change plan.
type: task
status: planned
priority: medium
milestone: M018
created: 2026-12-04
updated: 2026-12-04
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
  repo: doku-automation/doku-tofu-modules
  stage: planned
  agent: ''
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: none
---

# doku-tofu-modules: the headless-vm OpenTofu module as a versioned Git-tagged module

## Goal

Provisioning building blocks are reusable modules with versions, the first step of the provisioning SDK.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Acceptance criteria

- [ ] Module with `tofu test` (mocked provider), examples, README, CHANGELOG; PR CI runs fmt/validate/test
- [ ] Tag v1.0.0; the deploy-runner root uses `git::…?ref=v1.0.0` and its plan shows no changes (state addresses preserved)
- [ ] Consumer authentication to the private repository documented and working in CI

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
