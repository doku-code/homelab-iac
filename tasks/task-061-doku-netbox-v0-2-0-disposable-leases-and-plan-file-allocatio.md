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

> **ID:** TASK-061 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-061-doku-netbox-v0-2-0-disposable-leases-and-plan-file-allocatio.md)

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
| | not verified | | |

## Completion summary

_Not completed._
