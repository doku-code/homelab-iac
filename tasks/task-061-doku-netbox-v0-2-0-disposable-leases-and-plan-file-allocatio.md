---
title: 'TASK-061 — doku-netbox v0.2.0: disposable leases and plan-file allocation checks'
description: lease acquire|release|list by status changes only (never deletes), reconcile ignores released disposable records, allocation-check from a plan JSON anywhere.
published: true
tags:
- task
- in-progress
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-061 — doku-netbox v0.2.0: disposable leases and plan-file allocation checks

> **ID:** TASK-061 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [45fe44e88e9f](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/45fe44e88e9ff3d3386bed3d0d72de002cbfcc5b/tasks/TASK-061-doku-netbox-v0-2-0-disposable-leases-and-plan-file-allocatio.md) · `tasks/TASK-061-doku-netbox-v0-2-0-disposable-leases-and-plan-file-allocatio.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-061-doku-netbox-v0-2-0-disposable-leases-and-plan-file-allocatio.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [TASK-058 — First operational workflow: provision a disposable Linux VM from one CLI](/tasks/task-058-first-operational-workflow-provision-a-disposable-linux-vm-f) · [TASK-052 — doku-netbox-sdk v0.1.0: inventory, IPAM and reconciliation as a package](/tasks/task-052-doku-netbox-sdk-v0-1-0-inventory-ipam-and-reconciliation-as)

## Goal

The disposable-VM workflow (TASK-058) claims and releases fixed slots in NetBox through the SDK, never deleting a record.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

-

## Acceptance criteria

- [ ] `doku-netbox lease acquire --role disposable --owner X --ttl 24h` takes the first slot whose IP is `reserved`, sets it `active`, assigns it to the slot's VM record (status `active`, custom fields lease id, owner, expires), re-reads to confirm; conflicts exit non-zero
- [ ] `lease release <name>`: record `offline`, lease fields cleared, IP `reserved` and unassigned; `lease list`
- [ ] reconcile does not flag released `disposable`-tagged records as missing
- [ ] `allocation-check --plan-json FILE` (plan JSON from any path)
- [ ] tests with a fake API that has no DELETE; release v0.2.0
- [ ]

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
```

## Tests

Tests added or updated for this change (paths also listed in `related_tests`):

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Implementation and review | lease acquire/release/show/list, allocation-check --plan-json; independent review round 1: 1 blocker (two acquires could both exit 0: the decision and the plan came from different reads), 3 should-fix, 3 nits; all closed (decide and plan from one read, release checks holder and assignment before writing, duplicate first-use record = conflict, documented residual: no conditional writes in NetBox, callers serialise and confirm with `lease show`); re-review: ship. Verified as claude-worker: ruff, 125 tests, build; PR CI success on 3fd4817; fast-forward merged | doku-netbox-sdk#2 | 2026-12-04 |
| Publication | tag v0.2.0 on 3fd4817 (main, CI green); release job published wheel and sdist through doku-ci | anonymous install as claude-worker in a clean venv: `doku-netbox --version` 0.2.0, `doku-netbox lease --help` lists acquire/release/show/list | 2026-12-04 |
| 0.2.1: no hardware address in any output, public extension hook | review: no blockers, 5 should-fix and 4 nits, all fixed (redact before cutting, review lines stored redacted, redacted reprs, `discover` refuses a terminal without `--stdout`, `apply_plan(extra_paths=)`); the new leak tests fail against the old code. Lead in a clean clone as claude-worker: 185 tests, ruff, build. PR CI green, fast-forward merged, tag v0.2.1, release job green; the registry wheel matches the tagged source | doku-netbox-sdk#5, tag v0.2.1 | 2026-12-04 |
| Consumer on 0.2.1 | homelab-iac pins 0.2.1 by hash; `scripts/netbox-sync.py` uses only the public API (`planner_factory`, `Planner.key`, `extra_paths`), and `tests/netbox.py` fails on any private name; human text redacted with `redact_text`. Every Validate test as claude-worker, including collection-adoption and stage-a; `netbox-equivalence` unchanged. Live, read-only: `make netbox-plan` with 0.2.1 installed, before and after the merge: 0 to create, 0 to update, nothing deleted | a74bda7, 3ca858c | 2026-12-04 |

## Completion summary

_Not completed._
