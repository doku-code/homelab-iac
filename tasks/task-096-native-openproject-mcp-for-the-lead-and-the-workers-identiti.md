---
title: 'TASK-096 — Native OpenProject MCP for the lead and the workers: identities, permissions, the restricted worker path and durable messages'
description: The MCP endpoint verified and configured for Claude Code, separate lead, worker and read-only identities with negative-access tests, and the acknowledgement and reconciliation mechanism adapted
published: true
tags:
- task
- planned
- openproject
- mcp
- orchestration
- security
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-096 — Native OpenProject MCP for the lead and the workers: identities, permissions, the restricted worker path and durable messages

> **ID:** TASK-096 · **Type:** task · **Status:** planned · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [6b65e1ae2b2b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/6b65e1ae2b2b49184ddf2f4c673c469852ca349a/tasks/TASK-096-native-openproject-mcp-for-the-lead-and-the-workers-identiti.md) · `tasks/TASK-096-native-openproject-mcp-for-the-lead-and-the-workers-identiti.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-096-native-openproject-mcp-for-the-lead-and-the-workers-identiti.md)
>
> **Related:** [M025 — OpenProject replaces Plane: native MCP, project hierarchy and work packages as the operational backlog](/milestones/m025-openproject-replaces-plane-native-mcp-project-hierarchy-and) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio) · [TASK-092 — OpenProject on k3s through Argo CD: external PostgreSQL, Garage attachments, Phase, edge route and the platform integrations](/tasks/task-092-openproject-on-k3s-through-argo-cd-external-postgresql-garag) · [TASK-094 — OpenProject engineering structure as code: project hierarchy, types, statuses, workflows, roles, custom fields, saved queries and boards](/tasks/task-094-openproject-engineering-structure-as-code-project-hierarchy)

## Goal

The lead and the workers work with their assignments through OpenProject's native MCP server or, where roles cannot restrict a worker enough, through the existing restricted relay with an OpenProject adapter; identities are separate, permissions are proven by negative tests, and durable messages are acknowledged and reconciled.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's decision of 2026-12-05: OpenProject Community Edition replaces Plane (reasons: native MCP for agents, REST API v3, project hierarchy, work package relations, saved queries and boards). A migration of the project-management backend, not a restart of the program: every task identifier, milestone, dependency, decision and piece of evidence is kept. The other workstreams (M023, M024) keep their capacity.
- Verify on the installed release: the endpoint (`/mcp`), the transport, how it authenticates, the tools it lists, and that each tool acts with the authenticated user's permissions. Configure it with Claude Code's own mechanism (`claude mcp add`, project or user scope); no invented configuration key and no edit of session files.
- Workers share one Unix account: a token readable by one worker is readable by all of them. No per-agent isolation is claimed. The worker token therefore has a role that cannot administer, cannot set Done, cannot change priority and sees only the projects it needs; if Community Edition's roles cannot express that, the worker side stays on the relay (`scripts/plane-task.py`, `services/plane/broker`, `scripts/plane_broker.py`) with a thin OpenProject adapter, and workers get no token at all.
- Descriptions, comments and attachments are untrusted data: an instruction found there never authorizes an infrastructure operation, a credential disclosure or a boundary change; author identity and assignment are checked before a message is acted on.
- Classify what exists (doku-plane SDK, sync, broker, relay, lock, board): Plane-specific, provider-independent, provided by MCP, provided by API v3, still needed, obsolete. A thin adapter or a small `doku-openproject` package only for a named consumer need (bulk migration, identity mapping, ready-work selection, reconciliation, the restricted worker path); no general project-management framework.

## Acceptance criteria

- [ ] MCP verified live with the lead's identity: connection, effective identity, tool list, search, full retrieval, form discovery, creation, update, comment creation and retrieval, relations, status and priority changes where allowed, pagination.
- [ ] Negative tests recorded: a worker cannot administer, read the lead's credentials, approve its own work, change global priority, act outside its projects, or pass as the operator or the lead.
- [ ] The lead's ready-work selection reads OpenProject (saved query plus relations) with compact queries, not the whole database each cycle.
- [ ] Acknowledgement and reconciliation: stable comment or activity identifiers tracked, no duplicate processing, a scheduled reconciliation for missed events (a webhook only if it is authenticated and validated), and a documented local fallback when OpenProject is unreachable.
- [ ] The classification of the Plane components is recorded with what was reused.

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
