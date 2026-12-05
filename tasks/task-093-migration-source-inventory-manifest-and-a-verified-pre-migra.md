---
title: TASK-093 — Migration source inventory, manifest and a verified pre-migration backup of Plane
description: What Plane and Git hold today, which is authoritative per field, the migration manifest, and a recoverable backup of Plane's database, uploads and configuration
published: true
tags:
- task
- in-progress
- openproject
- plane
- migration
- backup
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-093 — Migration source inventory, manifest and a verified pre-migration backup of Plane

> **ID:** TASK-093 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [8395c08f3f3c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/8395c08f3f3c079061c1e1ea4979beb95c883dd7/tasks/TASK-093-migration-source-inventory-manifest-and-a-verified-pre-migra.md) · `tasks/TASK-093-migration-source-inventory-manifest-and-a-verified-pre-migra.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-093-migration-source-inventory-manifest-and-a-verified-pre-migra.md)
>
> **Related:** [M025 — OpenProject replaces Plane: native MCP, project hierarchy and work packages as the operational backlog](/milestones/m025-openproject-replaces-plane-native-mcp-project-hierarchy-and) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio)

## Goal

A written inventory of what the Plane installation and the Git task records hold today, which of the two is authoritative for each field, a migration manifest with the counts and identifiers the destination must reproduce, and a pre-migration backup of Plane that has been restored once.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's decision of 2026-12-05: OpenProject Community Edition replaces Plane (reasons: native MCP for agents, REST API v3, project hierarchy, work package relations, saved queries and boards). A migration of the project-management backend, not a restart of the program: every task identifier, milestone, dependency, decision and piece of evidence is kept. The other workstreams (M023, M024) keep their capacity.
- Read on 2026-12-05 (lead, read-only): `make plane-sync-plan` reports ownership `git`, 64 items, 25 modules, 8 projects, 0 drift, 0 conflicts, 47 items awaiting the repository-project migration that will now not be run; `make plane-export` lists 64 active work items (62 in Program Management, 2 in the homelab-iac project, none in the six other repository projects), 106 relation ends (53 blocked-by pairs), one comment, no assignee, no parent; every Plane item carries the external id of a Git task record and no item exists only in Plane. Git holds 91 task records (64 with a program block) and 25 milestones.
- So the source of nearly every field is Git; Plane adds one comment, its states as last synchronized, uploads if any, and whatever archived, intake or draft items the export cannot list (to be read from the database backup).
- The backup uses supported means: a logical dump of Plane's database from the shared cluster, a copy of its object store (the bucket copy already made in Garage for TASK-071 is checked against the source), its chart values and secrets' names (values stay in Phase). Restored into a disposable target to prove it; nothing of Plane is deleted.

## Acceptance criteria

- [ ] The inventory is recorded (projects, identifiers, states, priorities, labels, modules, cycles, relations, comments, attachments, views, pages, members and service identities, archived or cancelled items, the synchronization state, the relay and broker), with the authority of each field stated.
- [ ] The migration manifest lists every source object with its stable identifier, its expected destination object and the mappings that have no exact equivalent, with their fallback.
- [ ] A consistent backup of Plane's database, uploads and configuration exists outside the cluster, and a restore into a disposable target reproduces the item and comment counts.
- [ ] Archived, intake and draft items are counted from the backup and either listed in the manifest or shown to be demonstration content.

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
