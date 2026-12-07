---
id: TASK-052
title: 'doku-netbox-sdk v0.1.0: inventory, IPAM and reconciliation as a package'
summary: Extract the NetBox sync (plan before apply, never deletes, Proxmox observation, allocation checks) into the doku-netbox Python package with a CLI, offline tests, PR CI and a tag release.
type: task
status: cancelled
superseded_by: [TASK-061]
priority: high
milestone: M018
created: 2026-12-04
updated: 2026-12-07
tags:
- program
depends_on: []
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
  repo: doku-automation/doku-netbox-sdk
  stage: consumer-integration
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - '0.1.0 not published separately; its interface ships in 0.2.0 (TASK-061); homelab-iac adoption TASK-053'
  authorization: none
  workstream: Automation SDK
---

# doku-netbox-sdk v0.1.0: inventory, IPAM and reconciliation as a package

## Goal

Inventory, IPAM and reconciliation logic is reusable by any DokuLab consumer and by Windmill, independent of homelab-iac's layout.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Acceptance criteria

- [ ] Package `doku-netbox` (import `doku_netbox`, console script `doku-netbox`) with the plan/apply/discover/allocation-check capabilities of `scripts/netbox-sync.py`
- [ ] No hard-coded URLs, organization names or `terraform/stacks` layout: all configuration and inputs are explicit
- [ ] Never deletes; apply requires a plan; tests prove both
- [ ] Offline tests with recorded API fixtures; README, AGENTS.md, CHANGELOG, PR CI and tag release
- [ ] v0.1.0 published and installed from the registry (lead verifies)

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
| Cancelled | superseded by TASK-061: doku-netbox was released as 0.2.0, so the criterion 'v0.1.0 published' can never be met; the consumer adoption is TASK-053 | TASK-061 | 2026-12-04 |
| Superseded (records pass, TASK-114) | superseded_by TASK-061 recorded, as the Cancelled row above says; workspace and branch cleared (the interface shipped in doku-netbox 0.2.0) | Cancelled row above | 2026-12-07 |

## Completion summary

_Not completed._
