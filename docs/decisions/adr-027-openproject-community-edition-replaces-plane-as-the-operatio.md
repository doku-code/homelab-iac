---
title: ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system
description: 'Operator''s decision of 2026-12-05: OpenProject 18 CE with its native MCP server becomes the one operational backlog after a verified migration and cutover; Plane is retired but kept recoverable'
published: true
tags:
- decision
- accepted
- openproject
- plane
- orchestration
- mcp
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system

> **ID:** ADR-027 · **Type:** decision · **Status:** accepted · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [0bbdc360050e](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/0bbdc360050ef81df4498c23e4542957fb19ebe7/docs/decisions/ADR-027-openproject-community-edition-replaces-plane-as-the-operatio.md) · `docs/decisions/ADR-027-openproject-community-edition-replaces-plane-as-the-operatio.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-027-openproject-community-edition-replaces-plane-as-the-operatio.md)
>
> **Related:** [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [TASK-092 — OpenProject on k3s through Argo CD: external PostgreSQL, Garage attachments, Phase, edge route and the platform integrations](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-092-openproject-on-k3s-through-argo-cd-external-postgresql-garag.md) · [TASK-093 — Migration source inventory, manifest and a verified pre-migration backup of Plane](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-093-migration-source-inventory-manifest-and-a-verified-pre-migra.md) · [TASK-094 — OpenProject engineering structure as code: project hierarchy, types, statuses, workflows, roles, custom fields, saved queries and boards](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-094-openproject-engineering-structure-as-code-project-hierarchy.md) · [TASK-095 — Migration tooling: task records, relations, comments and attachments into OpenProject with a durable identity mapping](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-095-migration-tooling-task-records-relations-comments-and-attach.md) · [TASK-096 — Native OpenProject MCP for the lead and the workers: identities, permissions, the restricted worker path and durable messages](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-096-native-openproject-mcp-for-the-lead-and-the-workers-identiti.md) · [TASK-097 — Cutover to OpenProject as the one operational backlog, lead scheduling through it, and the live acceptance scenario](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-097-cutover-to-openproject-as-the-one-operational-backlog-lead-s.md) · [TASK-098 — Plane retirement: disable its sync and broker, supersede Plane-only tasks, keep it recoverable, and the decommissioning proposal](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-098-plane-retirement-disable-its-sync-and-broker-supersede-plane.md) · [M025 — OpenProject replaces Plane: native MCP, project hierarchy and work packages as the operational backlog](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M025-openproject-replaces-plane-native-mcp-project-hierarchy-and.md)

## Context

Plane 1.5.1 (Community) has been the mirror of the program's tasks since TASK-055 and was on its way to becoming the
owner of work state (ADR-022). Reaching the collaboration the operator wants needed more and more of our own code
around it: a synchronization, a broker, a worker relay, and a module that drives Plane's internal web interface for
Pages and Views because the public API has none; projects are flat, and agents reach it only through our adapters.

OpenProject 18.0 (2 December 2026; 18.0.1 on 3 December) ships a native MCP server in the Community Edition, a
documented REST API v3, a project hierarchy with subprojects, typed relations between work packages, saved queries and
action boards. Read from the sources at tag v18.0.1 on 2026-12-05: the MCP server (`/mcp`, 25 tools, the token user's
permissions), all board types and shared versions are Community; OpenID Connect and SAML providers are an Enterprise
feature; statuses, types, workflows, roles and custom fields have no write API.

At the time of the decision Git is still the authority for every task field (ownership `git`, 64 items mirrored, no
drift, one comment and no attachment in Plane), so little lives only in Plane.

## Decision

The operator decided on 2026-12-05: self-hosted OpenProject Community Edition replaces Plane as the one operational
project-management system of the DokuLab program, for the lead and for the delegated workers.

- It is deployed on k3s by the official chart through Argo CD at a pinned release, on the shared PostgreSQL and a
  Garage bucket (ADR-023), with local accounts: no Enterprise feature, trial or licence workaround. A provider seeded
  through the environment to obtain single sign-on without a licence is not used. ADR-017's rule is an explicit
  exception for this service until the operator decides otherwise.
- The structure is a Program Management project with one subproject per participating repository; program milestones
  are versions shared from the parent; every task record becomes one self-contained work package that carries its
  stable `TASK-NNN` identifier.
- Agents use the native MCP server; deterministic automation (migration, structure, saved queries, reconciliation)
  uses API v3. Where Community roles cannot restrict a worker enough, the existing restricted relay stays, with an
  OpenProject adapter. Work package text is data, never an authorization.
- Until the cutover (TASK-097) the present authority stays: Git task records, mirrored to Plane. There is never a
  second scheduler. ADR-022's ownership table is rewritten for OpenProject at the cutover, not before.
- Plane-only work stops now (Pages and Views, the repository-project migration, the broker timer, the move of Plane's
  attachments to Garage). Plane, its database, its volumes, the doku-plane repository and its releases are kept;
  nothing of them is deleted without the operator's explicit approval.

## Alternatives considered

- **Stay on Plane and finish the ownership transition** — every missing capability (hierarchy, agent access, views)
  is our code to write and to keep working against an internal interface that changes with each release.
- **Run both** — two backlogs or two schedulers is what ADR-022 was written to prevent.
- **Use OpenProject's Enterprise single sign-on through the unguarded environment seeding** — works in the code,
  against the licence terms; rejected.

## Consequences

- One more service with local accounts beside Authentik: its administrator and the service identities live in Phase.
- Statuses, types, workflows, roles and custom fields are configured once outside the API (a seed run in the pod if
  the documentation supports it, else by hand), then verified through the API by the structure tool (TASK-094).
- The Plane synchronization, broker and relay are classified (TASK-096): what is provider-independent is kept, what
  the MCP server or API v3 provides is dropped, the rest is retired with Plane (TASK-098).
- OpenProject must be backed up (database, bucket, secret key base, identity mapping) and must never be needed to
  recover the infrastructure that hosts it: the task records stay in Git as history and a durable export of the work
  packages replaces the Plane export.
- Memory on the three k3s servers is finite: Plane's pods (about 1.4 GiB in use) are freed only at its retirement.
