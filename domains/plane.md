---
title: Work tracking and orchestration
description: 'Domain: OpenProject, the retiring Plane, and how the agents of the program are coordinated.'
published: true
tags:
- domain
editor: markdown
---

# Work tracking and orchestration

> OpenProject, the retiring Plane, and how the agents of the program are coordinated. Documents whose front matter names one of: `agents`, `background-sessions`, `backlog`, `brief-template`, `claude-code`, `delegation`, `intake`, `openproject`, `orchestration`, `plane`, `program`, `program-sync`, `project-management`, `reconciliation`, `roadmap`, `session-recovery`, `subagents`, `worker-broker`, `worker-rules`, `worktrees`. [All domains](/domains)

| Document | Type | Status | Summary |
|----------|------|--------|---------|
| [Development history](/docs/hubs/development-history) | map | current | Milestones, the tasks under each and what is open now. |
| [OpenProject 18.0.1 administration pages and forms](/docs/reference/external/openproject-18-admin-forms) | api-reference | current | The 18.0.1 routes, form fields, data attributes and API v3 calls scripts/openproject-admin.py relies on, file by file, and what the source did not settle. |
| [OpenProject 18.0.1 API v3 and administration for the structure and the migration](/docs/reference/external/openproject-18-0-1-api-v3-and-administration) | api-reference | current | OpenProject 18.0.1 API v3 (endpoints, filters, pagination, errors, labels, queries), the 18.0 models of statuses, types, workflows, roles and fields, and the Rails console. |
| [OpenProject 18.0.1 Helm chart 15.0.0 external PostgreSQL Garage MCP](/docs/reference/external/openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar) | api-reference | current | OpenProject 18.0.1 and chart 15.0.0 under Argo CD: pins, lookup values, external PostgreSQL and extensions, S3 on Garage, editions, MCP, API v3, sizing; sourced, UNVERIFIED marked |
| [DokuLab engineering program](/docs/architecture/dokulab-program) | architecture | current | Roadmap, repositories, package contracts, milestones, acceptance scenarios and the registry of actual repositories, packages, versions and consumers of the DokuLab program. |
| [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) | decision | accepted | The lead session runs the DokuLab program under a standing authorization with a short operator decision list; SDKs in doku-automation, platform in doku-platform; homelab-iac stays the consumer. |
| [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) | decision | superseded | Proposal: Plane owns the work state of program tasks under a guard; tasks/ keeps definition and evidence; work may start in Plane and be promoted; workers act only through the lead's broker. |
| [ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio) | decision | accepted | Operator's decision of 2026-12-05: OpenProject 18 CE with its native MCP server becomes the one operational backlog after a verified migration and cutover; Plane is retired but kept recoverable |
| [ADR-030 — OpenProject owns the operational backlog after the cutover; Git keeps desired state, decisions and evidence](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g) | decision | proposed | From the cutover (TASK-097) OpenProject owns the work packages and their planning, Git and Forgejo desired state, code, decisions and evidence; supersedes ADR-022 |
| [Engineering orchestration](/docs/guides/engineering-orchestration) | guide | current | How the lead Claude Code session delegates, isolates and tracks work across repositories, how many agents run at once, what a worker may touch, and how a resumed session reconciles state. |
| [Migrating the task records into OpenProject](/docs/guides/openproject-migration) | guide | current | scripts/openproject-migrate.py plan\|apply\|verify: the task records and the last Plane export into OpenProject, scratch run first, then the real run, rerun, verify, and the cutover freeze. |
| [OpenProject Community Edition](/docs/guides/openproject) | guide | current | OpenProject 18.0.1 CE on k3s via Argo CD: shared PostgreSQL, Garage attachments, Phase secrets, local accounts only (ADR-017 exception), live checklist, backup scope, rollback (TASK-092) |
| [OpenProject cutover runbook](/docs/guides/openproject-cutover-runbook) | guide | current | TASK-097: the operator's ten cutover steps as lead commands with the expected last lines, stop conditions, the rollback to Plane and the proof that no write reaches Plane |
| [OpenProject structure as code](/docs/guides/openproject-structure) | guide | current | The DokuLab structure in OpenProject 18.0.1 CE: structure.yaml, the administration checklist, plan/apply through API v3, queries, boards, roles, live checks. |
| [Plane Community Edition on k3s](/docs/guides/plane) | guide | current | Plane CE in k3s: deployment, sign-in, backups, and the program in Plane: projects, states, ownership, reconciliation, events, the worker broker, messages, promotion, recovery. |
| [Worker rules: how a delegated worker learns its assignment, reports and records discoveries](/docs/guides/agent-worker-rules) | guide | current | Worker rules: a worker reads its work package in OpenProject itself as the shared worker account (MCP), reports, requests review and records discoveries there; the lead decides and promotes. |
| [Engineering audit 2026-12, part 4: operational workflows, project management and obsolete integrations](/docs/investigations/engineering-audit-2026-12-part-4-operational-workflows-proje) | investigation | current | Audit part 4 (TASK-107): vertical workflow coverage, Windmill, task records as OpenProject will see them, the orchestration path, Plane and other obsolete integrations, human-facing acceptance. |
| [Plane 1.5.1 on an external S3 store, and Garage v2.6.0's S3 API](/docs/reference/external/plane-1-5-1-external-s3-and-garage-s3-api) | library-reference | current | Which values and variables of plane-ce 1.9.2 and Plane 1.5.1 select an external S3 store, how uploads and downloads reach the browser, and what Garage v2.6.0 supports of what Plane uses |
| [homelab-iac — project vision and overview](/docs/project-overview) | overview | current | Authoritative vision, rolling-rebuild strategy, target stack and roadmap M000-M012, current status, confirmed decisions vs pending technical choices; read first. |
