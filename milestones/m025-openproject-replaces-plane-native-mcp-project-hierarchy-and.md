---
title: 'M025 — OpenProject replaces Plane: native MCP, project hierarchy and work packages as the operational backlog'
description: 'Replace Plane with self-hosted OpenProject Community Edition on k3s: deployment, migration of every task record, native MCP for lead and workers, cutover, Plane retirement'
published: true
tags:
- milestone
- active
- openproject
- plane
- orchestration
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# M025 — OpenProject replaces Plane: native MCP, project hierarchy and work packages as the operational backlog

> **ID:** M025 · **Type:** milestone · **Status:** active · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [8e56b9f3b11a](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/8e56b9f3b11a10d9a8642a52f038ee2761debaad/milestones/M025-openproject-replaces-plane-native-mcp-project-hierarchy-and.md) · `milestones/M025-openproject-replaces-plane-native-mcp-project-hierarchy-and.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M025-openproject-replaces-plane-native-mcp-project-hierarchy-and.md)
>
> **Related:** [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [TASK-092 — OpenProject on k3s through Argo CD: external PostgreSQL, Garage attachments, Phase, edge route and the platform integrations](/tasks/task-092-openproject-on-k3s-through-argo-cd-external-postgresql-garag) · [TASK-093 — Migration source inventory, manifest and a verified pre-migration backup of Plane](/tasks/task-093-migration-source-inventory-manifest-and-a-verified-pre-migra) · [TASK-094 — OpenProject engineering structure as code: project hierarchy, types, statuses, workflows, roles, custom fields, saved queries and boards](/tasks/task-094-openproject-engineering-structure-as-code-project-hierarchy) · [TASK-095 — Migration tooling: task records, relations, comments and attachments into OpenProject with a durable identity mapping](/tasks/task-095-migration-tooling-task-records-relations-comments-and-attach) · [TASK-096 — Native OpenProject MCP for the lead and the workers: identities, permissions, the restricted worker path and durable messages](/tasks/task-096-native-openproject-mcp-for-the-lead-and-the-workers-identiti) · [TASK-097 — Cutover to OpenProject as the one operational backlog, lead scheduling through it, and the live acceptance scenario](/tasks/task-097-cutover-to-openproject-as-the-one-operational-backlog-lead-s) · [TASK-098 — Plane retirement: disable its sync and broker, supersede Plane-only tasks, keep it recoverable, and the decommissioning proposal](/tasks/task-098-plane-retirement-disable-its-sync-and-broker-supersede-plane)

## Objective

Replace Plane with self-hosted OpenProject Community Edition as the shared operational project-management interface of the lead and the delegated workers, keeping every objective, identifier, milestone, dependency, decision and piece of evidence of the program (the operator's decision of 2026-12-05). Not a restart of the program and not allowed to stall M023 and M024.



## Scope

In scope:

-

Out of scope:

-

## Expected deliverables

-

## Dependencies

-

## Acceptance criteria

- [ ]

## Verification evidence

| Criterion | Command / check | Result | Date |
|-----------|-----------------|--------|------|
| | | not verified | |

## Completion summary

_Not completed._
