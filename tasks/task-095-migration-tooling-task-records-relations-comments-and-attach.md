---
title: 'TASK-095 — Migration tooling: task records, relations, comments and attachments into OpenProject with a durable identity mapping'
description: Idempotent, resumable, dry-run-first migration of the 64 program tasks and the historical records into self-contained work packages with stable TASK identifiers, verified against the manifest
published: true
tags:
- task
- in-progress
- openproject
- plane
- migration
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-095 — Migration tooling: task records, relations, comments and attachments into OpenProject with a durable identity mapping

> **ID:** TASK-095 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [c061ccd753c4](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/c061ccd753c4d3fef7ca4d66ee5dae4e80f210af/tasks/TASK-095-migration-tooling-task-records-relations-comments-and-attach.md) · `tasks/TASK-095-migration-tooling-task-records-relations-comments-and-attach.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-095-migration-tooling-task-records-relations-comments-and-attach.md)
>
> **Related:** [M025 — OpenProject replaces Plane: native MCP, project hierarchy and work packages as the operational backlog](/milestones/m025-openproject-replaces-plane-native-mcp-project-hierarchy-and) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio) · [TASK-092 — OpenProject on k3s through Argo CD: external PostgreSQL, Garage attachments, Phase, edge route and the platform integrations](/tasks/task-092-openproject-on-k3s-through-argo-cd-external-postgresql-garag) · [TASK-093 — Migration source inventory, manifest and a verified pre-migration backup of Plane](/tasks/task-093-migration-source-inventory-manifest-and-a-verified-pre-migra) · [TASK-094 — OpenProject engineering structure as code: project hierarchy, types, statuses, workflows, roles, custom fields, saved queries and boards](/tasks/task-094-openproject-engineering-structure-as-code-project-hierarchy)

## Goal

Every program task and historical record becomes one self-contained work package in the right project, with its relations, comments and attachments, through a tool that can be run again without creating a duplicate and that keeps a durable mapping from each TASK identifier to its source and destination.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's decision of 2026-12-05: OpenProject Community Edition replaces Plane (reasons: native MCP for agents, REST API v3, project hierarchy, work package relations, saved queries and boards). A migration of the project-management backend, not a restart of the program: every task identifier, milestone, dependency, decision and piece of evidence is kept. The other workstreams (M023, M024) keep their capacity.
- The content renderer already exists: `scripts/plane_content.py` and `scripts/plane_description.py` turn a task record into a self-contained description (goal, context, scope, acceptance criteria, verification, tests, evidence, completion summary, links pinned to a commit). Reuse it with an OpenProject output (Markdown is native there) rather than writing another.
- Order: projects, then work packages, then relations and parents, then comments and attachments. Supported API v3 only; no write to either database. A comment whose author or time cannot be set is imported as a quoted historical note naming the original author, time and source; nobody is impersonated.
- States come from the evidence (`program.stage`, status), not a blanket Backlog. Demonstration and onboarding content of Plane is not migrated.
- The mapping (TASK identifier, Plane project and item, OpenProject project and work package, source document and commit, status, evidence) is a file kept with the export under `.local/` and its non-sensitive form in Git.

## Acceptance criteria

- [ ] Dry run, explicit mappings, pagination, bounded retries, a resumable checkpoint, duplicate and conflict detection, and attachment checksums are implemented and tested offline with a fake API (interrupted run resumed; second run creates nothing).
- [ ] A run against a controlled destination (a scratch project hierarchy on the instance) and then the real one; a repeated run reports zero operations.
- [ ] Verification report against the manifest: counts by project and state, identifiers, priorities, milestones, relations, comments, attachments, acceptance criteria present in the description, PR, CI and release references, assignments, blockers and approvals; every unsupported mapping listed with its fallback.
- [ ] A work package read alone tells a worker what to do without the Markdown file (checked on three items by a reader that has no repository).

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
