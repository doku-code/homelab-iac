---
id: TASK-059
title: Independent sandbox consumer repository using only published artifacts
summary: doku-platform/dokulab-sandbox provisions and configures disposable resources with pinned SDK packages and module tags, without importing homelab-iac.
type: task
status: planned
priority: medium
milestone: M020
created: 2026-12-04
updated: 2026-12-07
tags:
- program
depends_on:
- TASK-050
- TASK-057
- TASK-061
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
  repo: doku-platform/dokulab-sandbox
  stage: planned
  agent: ''
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: none
  workstream: Automation SDK
---

# Independent sandbox consumer repository using only published artifacts

## Goal

Prove the SDKs are usable outside homelab-iac.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Acceptance criteria

- [ ] Repository with its own CI installing only published packages and tags
- [ ] One disposable VM cycle from the sandbox repository
- [ ] No path or file of homelab-iac referenced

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
| Records pass (TASK-114) | Dependency on TASK-052 removed: it is cancelled and superseded by TASK-061, which is listed | TASK-052 | 2026-12-07 |

## Completion summary

_Not completed._
