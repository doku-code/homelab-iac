---
title: 'TASK-098 — Plane retirement: disable its sync and broker, supersede Plane-only tasks, keep it recoverable, and the decommissioning proposal'
description: Plane stopped but recoverable for the rollback period, its Plane-only tasks superseded with explicit relations, and the resources eligible for removal proposed to the operator
published: true
tags:
- task
- planned
- plane
- retirement
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-098 — Plane retirement: disable its sync and broker, supersede Plane-only tasks, keep it recoverable, and the decommissioning proposal

> **ID:** TASK-098 · **Type:** task · **Status:** planned · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [6b65e1ae2b2b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/6b65e1ae2b2b49184ddf2f4c673c469852ca349a/tasks/TASK-098-plane-retirement-disable-its-sync-and-broker-supersede-plane.md) · `tasks/TASK-098-plane-retirement-disable-its-sync-and-broker-supersede-plane.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-098-plane-retirement-disable-its-sync-and-broker-supersede-plane.md)
>
> **Related:** [M025 — OpenProject replaces Plane: native MCP, project hierarchy and work packages as the operational backlog](/milestones/m025-openproject-replaces-plane-native-mcp-project-hierarchy-and) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio) · [TASK-097 — Cutover to OpenProject as the one operational backlog, lead scheduling through it, and the live acceptance scenario](/tasks/task-097-cutover-to-openproject-as-the-one-operational-backlog-lead-s)

## Goal

Plane no longer acts as a backlog: its synchronization, broker and hooks are off, its Plane-only tasks are superseded with explicit relations, its entries and credentials are cleaned up, and it stays stopped but recoverable for the rollback period, with a proposal to the operator for what may be removed.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's decision of 2026-12-05: OpenProject Community Edition replaces Plane (reasons: native MCP for agents, REST API v3, project hierarchy, work package relations, saved queries and boards). A migration of the project-management backend, not a restart of the program: every task identifier, milestone, dependency, decision and piece of evidence is kept. The other workstreams (M023, M024) keep their capacity.
- Logical retirement and destruction of data are separate: nothing of Plane's database, object storage, volumes, repositories or backups is deleted without the operator's explicit approval.
- Plane-only work stops now: TASK-089 (description write policy), the Pages and Views module, the repository-project migration (47 items awaiting it), the broker timer and TASK-071's switch of Plane's attachments to Garage (taken out of the candidate on 2026-12-05; the attachments go from Plane's store straight into OpenProject's bucket). Completed Plane work stays completed: it is superseded, not failed.
- The doku-plane SDK repository and its releases are kept, marked deprecated or archived after cutover.

## Acceptance criteria

- [ ] Each open Plane-specific task is classified (continues for the migration, replaced, adapted, superseded, kept as history) with a supersession relation recorded.
- [ ] Sync jobs, the broker timer, scheduling hooks and port-forwards are off; the Homepage entry, service catalog, NetBox, monitoring, documentation and backup procedures name OpenProject; a legacy Plane entry stays only while it serves verification or rollback.
- [ ] Plane is scaled down or read-only and its restore has been shown (TASK-093's backup); obsolete automation credentials are revoked once nothing uses them.
- [ ] The decommissioning proposal lists the exact resources eligible for removal and the recovery evidence for each.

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
