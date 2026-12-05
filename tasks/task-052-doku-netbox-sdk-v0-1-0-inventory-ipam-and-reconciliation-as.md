---
title: 'TASK-052 — doku-netbox-sdk v0.1.0: inventory, IPAM and reconciliation as a package'
description: Extract the NetBox sync (plan before apply, never deletes, Proxmox observation, allocation checks) into the doku-netbox Python package with a CLI, offline tests, PR CI and a tag release.
published: true
tags:
- task
- cancelled
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-052 — doku-netbox-sdk v0.1.0: inventory, IPAM and reconciliation as a package

> **ID:** TASK-052 · **Type:** task · **Status:** cancelled · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [9d2ad357bb91](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/9d2ad357bb9166d2de20370bae6d851b61457b4f/tasks/TASK-052-doku-netbox-sdk-v0-1-0-inventory-ipam-and-reconciliation-as.md) · `tasks/TASK-052-doku-netbox-sdk-v0-1-0-inventory-ipam-and-reconciliation-as.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-052-doku-netbox-sdk-v0-1-0-inventory-ipam-and-reconciliation-as.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv)

## Goal

Inventory, IPAM and reconciliation logic is reusable by any DokuLab consumer and by Windmill, independent of homelab-iac's layout.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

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

## Completion summary

_Not completed._
