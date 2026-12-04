---
id: TASK-058
title: 'First operational workflow: provision a disposable Linux VM from one CLI'
summary: "One command: NetBox allocation, Phase credentials, OpenTofu, Ansible, monitoring and verification of a disposable VM, then teardown."
type: task
status: planned
priority: high
milestone: M019
created: 2026-12-04
updated: 2026-12-04
tags:
- program
depends_on:
- TASK-050
- TASK-052
- TASK-057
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
  repo: Homelab/homelab-iac
  stage: planned
  agent: ''
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-04: ADR-021 (disposable sandbox resources)'
---

# First operational workflow: provision a disposable Linux VM from one CLI

## Goal

The first vertical capability of the program: a person or agent gets a verified, monitored VM in one step and can remove it.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Acceptance criteria

- [ ] Command and Make target using only published SDK versions and the module tag
- [ ] Allocation from NetBox, credentials from Phase, apply and configure, monitoring target present, post-deployment checks pass
- [ ] Teardown removes the VM and its NetBox records' allocation flag; run recorded twice on pve-lab
- [ ] Windmill form calling the same versioned entry point listed as the follow-up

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
