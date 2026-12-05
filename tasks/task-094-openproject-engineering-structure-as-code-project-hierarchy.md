---
title: 'TASK-094 — OpenProject engineering structure as code: project hierarchy, types, statuses, workflows, roles, custom fields, saved queries and boards'
description: The Program Management parent with a project per participating repository, the engineering state model, worker and lead roles, saved queries and boards, applied idempotently through API v3
published: true
tags:
- task
- in-progress
- openproject
- workflow
- configuration
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-094 — OpenProject engineering structure as code: project hierarchy, types, statuses, workflows, roles, custom fields, saved queries and boards

> **ID:** TASK-094 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [fffa0a2cec4f](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/fffa0a2cec4f8390ae0d83a5ab69771c30adb32f/tasks/TASK-094-openproject-engineering-structure-as-code-project-hierarchy.md) · `tasks/TASK-094-openproject-engineering-structure-as-code-project-hierarchy.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-094-openproject-engineering-structure-as-code-project-hierarchy.md)
>
> **Related:** [M025 — OpenProject replaces Plane: native MCP, project hierarchy and work packages as the operational backlog](/milestones/m025-openproject-replaces-plane-native-mcp-project-hierarchy-and) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio) · [TASK-092 — OpenProject on k3s through Argo CD: external PostgreSQL, Garage attachments, Phase, edge route and the platform integrations](/tasks/task-092-openproject-on-k3s-through-argo-cd-external-postgresql-garag)

## Goal

The engineering structure exists in OpenProject from a file in Git: the Program Management project with one subproject per participating repository and the domain projects that have real work, the work package types, the state model with its workflow per role, the custom fields that carry the stable identifiers, the saved queries and the boards.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's decision of 2026-12-05: OpenProject Community Edition replaces Plane (reasons: native MCP for agents, REST API v3, project hierarchy, work package relations, saved queries and boards). A migration of the project-management backend, not a restart of the program: every task identifier, milestone, dependency, decision and piece of evidence is kept. The other workstreams (M023, M024) keep their capacity.
- Repositories come from the registry in `docs/architecture/dokulab-program.md` and `services/plane/projects.yaml`, not from a proposed list: a project is created only for a participating repository or a domain with work in it (no empty projects).
- State model wanted by the operator: Backlog, Ready, Implementation, Review, Waiting for CI, Blocked, Waiting for Approval, Publication, Integration / Operational Verification, Done, Cancelled or Superseded. Completion is the lead's: a worker's role can move its own work package to Review, never to Done, and cannot change priority.
- Milestones (M000 to M025) keep their identifiers; program milestones are not package versions. No invented dates or durations.
- What API v3 cannot create (the research lists it per object: types, statuses, workflows, custom fields, boards) is done once by hand from an exact written procedure, and the tool then verifies it; no internal web interface is automated for cosmetic configuration.
- Reuse `scripts/plane_projects.py`, `services/plane/projects.yaml` and `views.yaml` as the source of names and filters where they are provider-independent.

## Acceptance criteria

- [ ] A plan-then-apply tool, idempotent, creates and verifies the project hierarchy, memberships and roles, versions or milestone objects, custom fields' use and the saved queries through API v3; a second apply changes nothing.
- [ ] The saved queries exist and return the right items: active assignments, dependency-ready work, unassigned backlog, review queue, waiting for CI, waiting for publication, blocked, operator decisions, P0 work, operational verification, recently completed, per-repository status.
- [ ] A board per active project reflects the states; what had to be done by hand is listed with its procedure.
- [ ] Positive and negative permission tests for the worker, lead and read-only roles, run against the live instance and recorded.
- [ ] Offline tests with a fake API in Validate.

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
