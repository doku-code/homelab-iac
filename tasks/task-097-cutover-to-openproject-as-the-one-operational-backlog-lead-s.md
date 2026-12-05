---
title: TASK-097 — Cutover to OpenProject as the one operational backlog, lead scheduling through it, and the live acceptance scenario
description: Ownership contracts updated, freeze and final reconciliation, the orchestration provider switched, Plane writes disabled, and the fifteen-step collaborative scenario demonstrated live
published: true
tags:
- task
- planned
- openproject
- plane
- cutover
- orchestration
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-097 — Cutover to OpenProject as the one operational backlog, lead scheduling through it, and the live acceptance scenario

> **ID:** TASK-097 · **Type:** task · **Status:** planned · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [0bbdc360050e](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/0bbdc360050ef81df4498c23e4542957fb19ebe7/tasks/TASK-097-cutover-to-openproject-as-the-one-operational-backlog-lead-s.md) · `tasks/TASK-097-cutover-to-openproject-as-the-one-operational-backlog-lead-s.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-097-cutover-to-openproject-as-the-one-operational-backlog-lead-s.md)
>
> **Related:** [M025 — OpenProject replaces Plane: native MCP, project hierarchy and work packages as the operational backlog](/milestones/m025-openproject-replaces-plane-native-mcp-project-hierarchy-and) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio) · [TASK-095 — Migration tooling: task records, relations, comments and attachments into OpenProject with a durable identity mapping](/tasks/task-095-migration-tooling-task-records-relations-comments-and-attach) · [TASK-096 — Native OpenProject MCP for the lead and the workers: identities, permissions, the restricted worker path and durable messages](/tasks/task-096-native-openproject-mcp-for-the-lead-and-the-workers-identiti)

## Goal

OpenProject becomes the one operational backlog: ownership documents updated, a short freeze, final reconciliation, the provider switched, Plane's writes off, scheduling resumed from OpenProject, and the collaborative scenario demonstrated live with two workers.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's decision of 2026-12-05: OpenProject Community Edition replaces Plane (reasons: native MCP for agents, REST API v3, project hierarchy, work package relations, saved queries and boards). A migration of the project-management backend, not a restart of the program: every task identifier, milestone, dependency, decision and piece of evidence is kept. The other workstreams (M023, M024) keep their capacity.
- Until this task's cutover the current authority stays as it is (Git task records, synchronized to Plane). No second scheduler runs at any time.
- Cutover order given by the operator: freeze task-state writes; checkpoint assignments and sessions; capture final source changes; final migration reconciliation; verify the destination; switch the orchestration provider; update active assignment mappings; disable Plane's write synchronization and broker; resume scheduling; verify new writes land only in OpenProject.
- Ownership after cutover: OpenProject for work packages, objectives and acceptance criteria, priorities, assignments, dependencies, blockers, comments, scheduling, discovered work and completion summaries; Git and Forgejo for desired state, code, technical documentation, decisions, contracts, tests, PRs, CI, releases and evidence under source control; Wiki.js as the documentation portal published from Git; the Claude sessions for execution state.
- The task files in Git are kept as history; after cutover they are no longer edited by hand as a second backlog, and a durable export of the work packages replaces `make plane-export`.

## Acceptance criteria

- [ ] ADR-022 superseded or amended by a decision that records the platform change and the ownership table; AGENTS.md, CLAUDE.md, the orchestration guide and the program document updated; Wiki.js links follow.
- [ ] Rollback written down, including how work packages and comments created after cutover would be carried back.
- [ ] The fifteen-step scenario of the directive (a work package created in OpenProject, discovered by the lead, assigned by priority and dependency, worker A reports and registers a real prerequisite, worker B implements it, review and CI evidence in OpenProject, A resumes, completion only after operational verification, an operator-created task or priority change recognized without a terminal instruction, session recovery without duplicate execution) is carried out on real work and recorded step by step.
- [ ] After cutover a plan of the Plane synchronization shows it disabled, and no write reaches Plane.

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
