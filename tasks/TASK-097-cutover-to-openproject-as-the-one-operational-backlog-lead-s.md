---
id: TASK-097
title: Cutover to OpenProject as the one operational backlog, lead scheduling through it, and the live acceptance scenario
summary: Ownership contracts updated, freeze and final reconciliation, the orchestration provider switched, Plane writes disabled, and the fifteen-step collaborative scenario demonstrated live
type: task
status: in-progress
priority: high
milestone: M025
created: 2026-12-05
updated: 2026-12-08
tags:
- openproject
- plane
- cutover
- orchestration
depends_on:
- TASK-095
- TASK-096
related:
- M025
- ADR-022
related_decisions:
- ADR-027
- ADR-022
related_implementations:
- services/plane/projects.yaml
- scripts/plane_projects.py
- scripts/plane-sync.py
- scripts/plane-task.py
- scripts/plane_broker.py
- scripts/plane-board.py
- scripts/plane_web.py
- scripts/agent-worker.sh
- windmill/f/plane/reconcile.py
- scripts/openproject-export.py
- scripts/openproject-admin.py
- scripts/openproject_cycle.py
- docs/guides/openproject-cutover-runbook.md
related_tests:
- tests/plane-sync.py
- tests/plane-broker.py
- tests/plane-orchestration.py
- tests/plane-views.py
- tests/plane-contract.py
- tests/fixtures/plane_writes.py
- tests/openproject-export.py
- tests/openproject-admin.py
- tests/openproject-structure.py
- tests/openproject-migrate.py
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-07 22:40Z-22:44Z, live after main 87503b05 (lead; logs .local/reviews/openproject-live/*-op3-*), the amended live order of the second security review: step 0 structure plan without the address: no ''differs'', no ''does not show admin'', only the expected blocking ''role DokuLab Operator: missing''; step 2 admin apply: role DokuLab Operator created with 24 permissions (read back), its 132 transitions in each of the three workflows (read back); structure apply: project doku-engineering, its four service-account memberships and its query created; admin apply: its eight types and its board; then both plans: nothing to do (the operator: not planned). NOT done: the operator''s account (steps 1 and 3 to 6). The address was to be copied store to store, but the source key holds two addresses (counted without reading them); choosing one is identity establishment, so it is the operator''s step: store OPENPROJECT_OPERATOR_EMAIL at /openproject-operator.'
- '2026-12-08 05:22Z: make openproject-admin-plan from main b7767686 (read-only, live): 84 lines, ''plan: nothing to do'' (the paging fix reads every collection whole); wiki-verify after the publication of b7767686: 156 pages, no difference'
- '2026-12-08 13:49Z (lead, live, runbook Before the freeze): make openproject-admin-scratch-archive-plan listed 9 scratch projects to archive (scratch-doku-engineering absent), 0 waiting, 0 problems; apply made 9 changes, each read back; the plan then says nothing to do; make openproject-export OPENPROJECT_PREFIX=scratch- as the lead is refused with not visible to dokulab-lead for the nine projects, the expected proof that they left the lead queries. Nothing deleted. make openproject-notifications-plan: nothing to do. Record pass from an audit of the 77 open records applied in this change (24 records, front matter only).'
- '2026-12-08 18:48Z runbook step 1 and 2 (lead). Step 1: windmill/f/plane/reconcile_every_15min.schedule.yaml line 8 enabled: false; plane-broker.timer disabled and inactive. Step 2: every worker session idle or ended (agent-worker.sh list: no session busy); checkpoints written in TASK-112 and TASK-126, both set to program.stage planned. Sessions that continue after the cutover, as <TASK> <slug> <branch>: TASK-112 task-112-gate-speed task/task-112-affected-tests ; TASK-126 task-126-plane-decommission task/task-126-plane-decommission-r4. No other session holds a task: the wiki worker (TASK-111) and the version-visibility worker (TASK-131, TASK-130, TASK-104) ended with their work merged.'
program:
  repo: homelab-iac
  stage: review
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-05: the operator''s directive ''Autonomous Engineering Continuation and OpenProject Migration'' and ADR-021; Community Edition only (no purchase, trial or Enterprise feature); no deletion of Plane''s database, object storage, volumes or repositories without the operator''s explicit approval'
  workstream: Engineering Platform
---

<!--
Task: the operational unit that guides an agent through one implementation step.
Create when: work spans a session boundary or needs explicit verification evidence.
Status vocabulary: planned | in-progress | blocked | completed | cancelled.
Rules:
- Never mark completed without evidence (command output, test result, commit).
- If a command failed, record the failure. If nothing was verified, write "not verified".
- Keep summaries proportional: a small task needs two factual sentences, not a log.
- A feature or fix ships with its tests in the project's test framework, written in this task and listed in
  `related_tests`. If no test is possible, say why in `tests_justification`; `harness check` refuses a completed
  task that has implementation paths but neither.
-->

# Cutover to OpenProject as the one operational backlog, lead scheduling through it, and the live acceptance scenario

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
