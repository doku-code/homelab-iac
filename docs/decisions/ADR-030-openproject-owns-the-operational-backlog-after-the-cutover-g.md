---
id: ADR-030
title: OpenProject owns the operational backlog after the cutover; Git keeps desired state, decisions and evidence
summary: From the cutover (TASK-097) OpenProject owns the work packages and their planning, Git and Forgejo desired state, code, decisions and evidence; supersedes ADR-022
type: decision
status: proposed
importance: 4
created: 2026-12-07
updated: 2026-12-22
tags:
- openproject
- plane
- orchestration
- ownership
component: engineering-platform
related:
- ADR-027
- ADR-022
- ADR-021
- ADR-029
related_tasks:
- TASK-096
- TASK-097
- TASK-098
related_milestones:
- M025
supersedes:
- ADR-022
superseded_by: []
---

<!--
Architectural decision record.
Create when: a choice between viable alternatives shapes architecture or conventions.
Status vocabulary: proposed | accepted | superseded | rejected | deprecated.
Keep it short: a reader should understand the tradeoff in under two minutes.
-->

# OpenProject owns the operational backlog after the cutover; Git keeps desired state, decisions and evidence

> Note of 2026-12-22 (#781): in force since 2026-12-08, the cutover's closing commit (TASK-097's evidence). The operator's acceptance, which the Status paragraph expects at the latest at the cutover's step 6, is not recorded; the status stays `proposed` until it is, on a decision work package.

## Context

**Status.** The cutover itself is ordered by the operator's directive of 2026-12-07, quoted in TASK-097 (Context:
the cutover order and the ownership after it). This record states that ownership table for the operator's acceptance;
it is `proposed` until the operator accepts it, at the latest at the cutover's step 6, and says so here with the date.
What it adds to the directive and ADR-027 (the switch's mechanism, the export's token scope, the lead's choice for
`tasks/`) is the engineering's proposal within them.

[ADR-027](ADR-027-openproject-community-edition-replaces-plane-as-the-operatio.md) (accepted, the operator's decision
of 2026-12-05) replaces Plane with OpenProject Community Edition and says that ADR-022's ownership table is rewritten
for OpenProject at the cutover, not before. [ADR-022](ADR-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d.md)
(proposed, never accepted) described Plane owning the work state under a guard; it never came into force, and Git's
task records stayed the authority, mirrored to Plane.

The operator's ownership after the cutover and the cutover order are recorded in
[TASK-097](../../tasks/TASK-097-cutover-to-openproject-as-the-one-operational-backlog-lead-s.md) (Context), quoted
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
| The documentation portal, published from Git ([ADR-029](ADR-029-git-and-forgejo-hold-the-documentation-wiki-js-is-its-one-po.md)) | Wiki.js |
| Execution state (the session, its clone, its branch) | the Claude sessions (`scripts/agent-worker.sh`) |

- There is one backlog and one scheduler: the lead's cycle on OpenProject (`make openproject-cycle`). Plane receives
  no write after the cutover: its synchronization, broker, pages, views and migration are switched off by one
  setting in the repository (`writes: disabled` in `services/plane/projects.yaml`); its reads and `make
  plane-export` stay for history. Plane, its data and the doku-plane repository are kept as ADR-027 says.
- The task records in `tasks/` and `milestones/` are history from the cutover: nobody edits them by hand as a second
  backlog. The lead chose option A of the
  [cutover runbook](../guides/openproject-cutover-runbook.md#tasks-and-harness-status-after-the-cutover) (2026-12-08):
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
  OpenProject-specific is scheduled ([OpenProject guide](../guides/openproject.md#backup)). Until TASK-070 closes,
  `make openproject-export` is part of the lead's loop: `make openproject-cycle` prints a `warning:` line when the
  newest export under `.local/openproject-export/` is older than 24 hours or missing (no timer, no new service). The
  export is a readable record, not a backup: it holds no journals (who changed which field when), no attachment
  contents (names, sizes and digests only), no notifications, watchers or saved-query changes.
- The rollback to Plane is the cutover runbook's, not ADR-022's: it carries work packages and comments created after
  the cutover back by hand, from `make openproject-export`.
- AGENTS.md, CLAUDE.md, the orchestration guide, the program document and the handoff describe this state from the
  cutover; until then the present authority (Git task records, mirrored to Plane) stays, as ADR-027 says.
