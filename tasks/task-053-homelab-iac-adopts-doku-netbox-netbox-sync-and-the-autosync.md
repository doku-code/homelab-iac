---
title: 'TASK-053 — homelab-iac adopts doku-netbox: netbox-sync and the autosync timer use the pinned package'
description: homelab-iac pins doku-netbox and keeps make netbox-* targets and netbox-autosync.timer working with identical plans.
published: true
tags:
- task
- in-progress
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-053 — homelab-iac adopts doku-netbox: netbox-sync and the autosync timer use the pinned package

> **ID:** TASK-053 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [910357af4422](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/910357af44226c09018e9191bf04f3ad523d4040/tasks/TASK-053-homelab-iac-adopts-doku-netbox-netbox-sync-and-the-autosync.md) · `tasks/TASK-053-homelab-iac-adopts-doku-netbox-netbox-sync-and-the-autosync.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-053-homelab-iac-adopts-doku-netbox-netbox-sync-and-the-autosync.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [TASK-052 — doku-netbox-sdk v0.1.0: inventory, IPAM and reconciliation as a package](/tasks/task-052-doku-netbox-sdk-v0-1-0-inventory-ipam-and-reconciliation-as) · [TASK-049 — Forgejo program conventions: organization CI runners, branch protection, package and bot credentials](/tasks/task-049-forgejo-program-conventions-organization-ci-runners-branch-p) · [TASK-061 — doku-netbox v0.2.0: disposable leases and plan-file allocation checks](/tasks/task-061-doku-netbox-v0-2-0-disposable-leases-and-plan-file-allocatio)

## Goal

The live inventory synchronisation runs on the published package with no change in what it writes.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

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
