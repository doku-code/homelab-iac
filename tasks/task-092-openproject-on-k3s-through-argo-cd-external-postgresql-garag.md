---
title: 'TASK-092 — OpenProject on k3s through Argo CD: external PostgreSQL, Garage attachments, Phase, edge route and the platform integrations'
description: OpenProject Community Edition pinned and deployed by the official chart with the shared PostgreSQL, a Garage bucket, Phase credentials, DNS/TLS/route, Homepage, monitoring, NetBox, Renovate and backup
published: true
tags:
- task
- in-progress
- openproject
- k3s
- argocd
- postgresql
- garage
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-092 — OpenProject on k3s through Argo CD: external PostgreSQL, Garage attachments, Phase, edge route and the platform integrations

> **ID:** TASK-092 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [c061ccd753c4](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/c061ccd753c4d3fef7ca4d66ee5dae4e80f210af/tasks/TASK-092-openproject-on-k3s-through-argo-cd-external-postgresql-garag.md) · `tasks/TASK-092-openproject-on-k3s-through-argo-cd-external-postgresql-garag.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-092-openproject-on-k3s-through-argo-cd-external-postgresql-garag.md)
>
> **Related:** [M025 — OpenProject replaces Plane: native MCP, project hierarchy and work packages as the operational backlog](/milestones/m025-openproject-replaces-plane-native-mcp-project-hierarchy-and) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio)

## Goal

OpenProject Community Edition runs at https://openproject.doku-lab.net on k3s, deployed by its official Helm chart through Argo CD at a pinned release with immutable image references, using the shared PostgreSQL cluster, a dedicated Garage bucket for attachments and Phase for its credentials, with every integration of the service contract that applies.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's decision of 2026-12-05: OpenProject Community Edition replaces Plane (reasons: native MCP for agents, REST API v3, project hierarchy, work package relations, saved queries and boards). A migration of the project-management backend, not a restart of the program: every task identifier, milestone, dependency, decision and piece of evidence is kept. The other workstreams (M023, M024) keep their capacity.
- Verified facts about the release, the chart, the database requirements, S3 settings, authentication in Community Edition and the MCP server are collected first in `docs/reference/external/` (the lead's research of 2026-12-05 is the starting point); nothing is taken from memory, and the release line the operator named (18.0.x) is checked against the release notes on the day of the deployment.
- Layer ownership (AGENTS.md): Argo CD application from the start (ADR-011), no bundled PostgreSQL (ADR-023, `services/data-services-exceptions.yaml` for any bundled cache that has no central counterpart, with the reason), one database and one application role on the shared cluster through the existing PostgreSQL tooling, bucket and scoped key through `services/garage/buckets.yaml`, secrets through `scripts/secrets.py` into a Kubernetes Secret (never in Git).
- The shared PostgreSQL is not upgraded or changed for this service; an extension the release requires and the cluster lacks is a separate reviewed task. pgvector is assessed separately and is not installed unless the release cannot start without it.
- k3s capacity read on 2026-12-05: three servers with 8, 8 and 6 GiB allocatable, 51 to 62 % of memory in use, memory limits already overcommitted (123 to 153 %): requests and limits are set from the chart's documented needs and measured after the rollout; Plane's pods are freed only at its retirement.
- Authentik (ADR-017): single sign-on only if this release supports OpenID Connect in Community Edition without a licence; otherwise local accounts, and the blueprint is left for later. A local administrator is kept in every case. The operator's own account is the operator's step: the task gives the exact minimal procedure.
- Garage runs on the NAS's single USB-backed pool: fine for attachments, never described as resilient. Direct browser uploads need a CORS rule on the bucket or are turned off: decide from the release's documentation and test both the upload and the download path through the edge pair.

## Acceptance criteria

- [ ] The release, chart version and image digests are pinned in Git and tracked by Renovate; no floating tag.
- [ ] `make openproject-check` (offline: values, rendered objects, no bundled database, secrets by reference, resource limits) runs in Validate and passes without helm where the gate has none (SKIPPED lines named).
- [ ] The database and role exist on the shared cluster (created by the existing mechanism, plan before apply), with the encoding, collation and extensions the release documents; no superuser for the application.
- [ ] The Garage bucket and its scoped key exist; upload, download, deletion and a refused access to another bucket are shown with the application's key; object integrity is checked by checksum.
- [ ] DNS answer, route and TLS through the front door that applies (`tests/edge.py` or the Traefik route), Homepage card with a health indicator, monitoring and alerting, NetBox registration, service catalog and guide, backup requirement in the coverage matrix (`docs/architecture/backup-and-recovery.md`).
- [ ] Public registration is off; the initial administrator is created without its password appearing in any output; service identities are separate from the operator's account.
- [ ] Operational acceptance from a browser and through the API: sign in, create a project and a work package, attach a file, read it back; healthy pods alone do not count.
- [ ] An isolated restore of the database with its attachments and application secrets is demonstrated before cutover (with TASK-070's mechanism when it is live, a dump and a bucket copy before that).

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
