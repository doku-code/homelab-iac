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

> **ID:** TASK-053 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-053-homelab-iac-adopts-doku-netbox-netbox-sync-and-the-autosync.md)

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

## Completion summary

_Not completed._
