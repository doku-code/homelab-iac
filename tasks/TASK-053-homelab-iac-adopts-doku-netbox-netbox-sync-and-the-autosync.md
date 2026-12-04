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
| Live adoption | before: `make netbox-plan` with the old script 0/0; after the switch: 4 to create (tag disposable, custom fields lease_id/lease_owner/lease_expires), 1 to update (defined_in description), as accepted; the unattended 18:30 autosync applied exactly those (4 created, 1 updated, nothing deleted); the next plan 0/0. Review (review-053): 3 should-fix (child environments from an allowlist, one shared planner, golden file bound to d846c79) and 3 nits fixed; verified as claude-worker; main 6596214, CI green | 6596214 | 2026-12-04 |

## Completion summary

_Not completed._
