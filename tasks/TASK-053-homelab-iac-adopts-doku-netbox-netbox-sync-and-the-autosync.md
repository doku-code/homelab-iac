---
id: TASK-053
title: 'homelab-iac adopts doku-netbox: netbox-sync and the autosync timer use the pinned package'
summary: homelab-iac pins doku-netbox and keeps make netbox-* targets and netbox-autosync.timer working with identical plans.
type: task
status: in-progress
priority: medium
milestone: M021
created: 2026-12-04
updated: 2026-12-04
tags:
- program
depends_on:
- TASK-052
- TASK-049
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
  repo: Homelab/homelab-iac
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: none
  workstream: Automation SDK
---

# homelab-iac adopts doku-netbox: netbox-sync and the autosync timer use the pinned package

## Goal

The live inventory synchronisation runs on the published package with no change in what it writes.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Acceptance criteria

- [ ] Pinned version; `scripts/netbox-sync.py` becomes configuration plus a call into the package
- [ ] A `make netbox-plan` before and after adoption gives the same plan (recorded)
- [ ] The autosync timer runs one cycle on the package without errors (journal)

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
