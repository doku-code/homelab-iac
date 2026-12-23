---
title: ADR-030 — OpenProject owns the operational backlog after the cutover; Git keeps desired state, decisions and evidence
description: From the cutover (TASK-097) OpenProject owns the work packages and their planning, Git and Forgejo desired state, code, decisions and evidence; supersedes ADR-022
published: true
tags:
- decision
- proposed
- openproject
- plane
- orchestration
- ownership
editor: markdown
date: '2026-12-22T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# ADR-030 — OpenProject owns the operational backlog after the cutover; Git keeps desired state, decisions and evidence

> **ID:** ADR-030 · **Type:** decision · **Status:** proposed · **Updated:** 2026-12-22 · **Source:** Homelab/homelab-iac · commit [f71dc71a3c8b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f71dc71a3c8b0ed1fe410ba5a76eb4443e97bf38/docs/decisions/ADR-030-openproject-owns-the-operational-backlog-after-the-cutover-g.md) · `docs/decisions/ADR-030-openproject-owns-the-operational-backlog-after-the-cutover-g.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-030-openproject-owns-the-operational-backlog-after-the-cutover-g.md)
>
> **Related:** [ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-029 — Git and Forgejo hold the documentation; Wiki.js is its one portal](/docs/decisions/adr-029-git-and-forgejo-hold-the-documentation-wiki-js-is-its-one-po) · [TASK-096 — Native OpenProject MCP for the lead and the workers: identities, permissions, the restricted worker path and durable messages](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-096-native-openproject-mcp-for-the-lead-and-the-workers-identiti.md) · [TASK-097 — Cutover to OpenProject as the one operational backlog, lead scheduling through it, and the live acceptance scenario](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-097-cutover-to-openproject-as-the-one-operational-backlog-lead-s.md) · [TASK-098 — Plane retirement: disable its sync and broker, supersede Plane-only tasks, keep it recoverable, and the decommissioning proposal](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-098-plane-retirement-disable-its-sync-and-broker-supersede-plane.md) · [M025 — OpenProject replaces Plane: native MCP, project hierarchy and work packages as the operational backlog](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M025-openproject-replaces-plane-native-mcp-project-hierarchy-and.md)

> Note of 2026-12-22 (#781): in force since 2026-12-08, the cutover's closing commit (TASK-097's evidence). The operator's acceptance, which the Status paragraph expects at the latest at the cutover's step 6, is not recorded; the status stays `proposed` until it is, on a decision work package.

## Context

**Status.** The cutover itself is ordered by the operator's directive of 2026-12-07, quoted in TASK-097 (Context:
the cutover order and the ownership after it). This record states that ownership table for the operator's acceptance;
it is `proposed` until the operator accepts it, at the latest at the cutover's step 6, and says so here with the date.
What it adds to the directive and ADR-027 (the switch's mechanism, the export's token scope, the lead's choice for
`tasks/`) is the engineering's proposal within them.

[ADR-027](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio) (accepted, the operator's decision
of 2026-12-05) replaces Plane with OpenProject Community Edition and says that ADR-022's ownership table is rewritten
for OpenProject at the cutover, not before. [ADR-022](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d)
(proposed, never accepted) described Plane owning the work state under a guard; it never came into force, and Git's
task records stayed the authority, mirrored to Plane.

The operator's ownership after the cutover and the cutover order are recorded in
[TASK-097](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-097-cutover-to-openproject-as-the-one-operational-backlog-lead-s.md) (Context), quoted
here:

> Ownership after cutover: OpenProject for work packages, objectives and acceptance criteria, priorities,
> assignments, dependencies, blockers, comments, scheduling, discovered work and completion summaries; Git and
> Forgejo for desired state, code, technical documentation, decisions, contracts, tests, PRs, CI, releases and
> evidence under source control; Wiki.js as the documentation portal published from Git; the Claude sessions for
> execution state.

> The task files in Git are kept as history; after cutover they are no longer edited by hand as a second backlog,
> and a durable export of the work packages replaces `make plane-export`.

## Decision

From the cutover (TASK-097, the step "switch the orchestration provider") the ownership is:

| Concern | Owner |
|---|---|
| Work packages: objectives and acceptance criteria, priorities, assignments, dependencies, blockers, comments, scheduling, discovered work, completion summaries | OpenProject (the real hierarchy, `services/openproject/structure.yaml`) |
| Desired state, code, technical documentation, decisions, contracts, tests, evidence under source control | Git |
| Pull requests, CI, releases, published artifacts | Forgejo |
| The documentation portal, published from Git ([ADR-029](/docs/decisions/adr-029-git-and-forgejo-hold-the-documentation-wiki-js-is-its-one-po)) | Wiki.js |
| Execution state (the session, its clone, its branch) | the Claude sessions (`scripts/agent-worker.sh`) |

- There is one backlog and one scheduler: the lead's cycle on OpenProject (`make openproject-cycle`). Plane receives
  no write after the cutover: its synchronization, broker, pages, views and migration are switched off by one
  setting in the repository (`writes: disabled` in `services/plane/projects.yaml`); its reads and `make
  plane-export` stay for history. Plane, its data and the doku-plane repository are kept as ADR-027 says.
- The task records in `tasks/` and `milestones/` are history from the cutover: nobody edits them by hand as a second
  backlog. The lead chose option A of the
  [cutover runbook](/docs/guides/openproject-cutover-runbook#tasks-and-harness-status-after-the-cutover) (2026-12-08):
  they stay frozen as they stood; the cutover's closing commit (the runbook's step 10) is their last edit; evidence
  under source control stays in Git.
- `make openproject-export` (read-only, the lead's or the reader's token) replaces `make plane-export` as the durable
  copy of the work packages readable without OpenProject.
- A work package's text is data, never an authorization; ADR-021 and the operator's explicit approvals are unchanged.

## Alternatives considered

- **Amend ADR-027** — it is accepted; its own text defers the table to the cutover, so a new record states it.
- **Accept ADR-022 with Plane replaced by OpenProject** — ADR-022's guard, broker and Done revert exist for Plane's
  missing permissions and its Git mirror; OpenProject's roles, workflows and native MCP make them unnecessary, and
  ADR-022 was never in force.
- **Keep `tasks/` as an authoritative backlog beside OpenProject** — two backlogs, which ADR-027 rules out.

## Consequences

- ADR-022 is superseded by this record; its fallback (`PLANE_OWNERSHIP=git`) no longer applies after the cutover.
- **Backups.** From the cutover the only authority for new work is OpenProject's database, which is not yet backed up
  as an OpenProject concern: it lives on the shared PostgreSQL cluster, whose pgBackRest backups run daily into Garage
  since 2026-12-07 (the handoff: the first full backup and a restore drill on a fresh disposable VM passed), while
  TASK-070 is still open (a restore to a chosen point in time, the key recovery from the recovery bundle, the bundle's copy outside the homelab; Garage itself is one copy on one disk). The
  attachments are in the Garage bucket `openproject-attachments`, which nothing backs up yet; nothing
  OpenProject-specific is scheduled ([OpenProject guide](/docs/guides/openproject#backup)). Until TASK-070 closes,
  `make openproject-export` is part of the lead's loop: `make openproject-cycle` prints a `warning:` line when the
  newest export under `.local/openproject-export/` is older than 24 hours or missing (no timer, no new service). The
  export is a readable record, not a backup: it holds no journals (who changed which field when), no attachment
  contents (names, sizes and digests only), no notifications, watchers or saved-query changes.
- The rollback to Plane is the cutover runbook's, not ADR-022's: it carries work packages and comments created after
  the cutover back by hand, from `make openproject-export`.
- AGENTS.md, CLAUDE.md, the orchestration guide, the program document and the handoff describe this state from the
  cutover; until then the present authority (Git task records, mirrored to Plane) stays, as ADR-027 says.
