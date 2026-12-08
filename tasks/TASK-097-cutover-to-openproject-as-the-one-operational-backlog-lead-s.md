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
- '2026-12-08 19:42Z runbook step 3 and the decisions of step 4 (lead), at main 9b63c8de. Step 3: git status of tasks and milestones empty; harness check 0 errors; plane-sync plan 6 operations (the descriptions of TASK-097, 104, 111, 112, 126, 130 and the two stage changes of step 2), read before the apply; apply 19:16Z: 6 operations, 0 drift, 0 conflicts, 0 failed (the last write to Plane); plan after it: 0 operations; the final export plane-export-20261208T193609Z.json, 107 items (HOMEL 62, IAC 44, NSDK 1), SHA-256 9182ba593e7d5ffd60b50e79390ec436a0fcf7863f5b2fe7196f4b4040bc6b5d; plan after the export: 0 operations. Plane database dump taken after the last write: plane-20261208T193614Z.dump, 7030543 bytes, SHA-256 beginning 7f802473d363b617, pg_dump stderr empty, restored into a disposable PostgreSQL 18 without network: pg_restore exit 0, 110 tables, 28 counts equal on source and restore (issues 112, soft-deleted 7, comments 1, activities 656, relations 81, subscribers 158, modules 40, module memberships 107, cycles 2, cycle items 0, attachments 0, file assets 0, links 0, reactions 0, parents 0, dates 0, estimates 0, types 0, archived 0, intake 0, drafts 0). Cycles and modules reconciled with the milestones: the 2 cycles are the onboarding samples of Plane, empty; 37 modules carry the 28 milestone ids of milestones/ (28 in the program project, 9 copies in two repository projects), 3 are onboarding samples without items; every item is in exactly one milestone module; 5 items without a module are the synchronisation test project. Migration plan with the final export: 134 to create, 18 undecided, 1 problem (attachments required). Decisions written in this commit: 16 accepted losses, each with its count and the dump as fallback (the operator accepted on 2026-12-08 that subscriptions and activity records stay in the recovery archive), 2 conflicts chosen for Git (a relation TASK-052 to TASK-061 that exists only in Plane; kept as a note on the work package), attachments 0 with the export SHA-256. Checked before committing: the plan with these decisions prints 0 undecided, 0 problems.'
- '2026-12-08 20:23Z-22:02Z (lead, live; runbook steps 3 to 6; files under .local/reviews and .local/openproject/cutover-20261208): Plane last written 20:23Z by plane-sync-apply (1 description); final export plane-export-20261208T202808Z.json (107 items, sha256 6bcd7c44fa8faf5b...); freeze dump plane-20261208T202808Z.dump (sha256 d640c003587fe234...) restored into a disposable PostgreSQL: 110 tables, 28 counts equal to the source (656 activity rows, 112 items, 158 subscriptions, 81 relations, 40 modules, 2 cycles without items, 0 attachments); decisions merged at 4b3a747f (16 accepted with counts and the dump as fallback, 2 conflicts for Git, attachments 0). At 4b3a747f: plane-sync-plan 0 operations; migrate plan 134 to create, 0 undecided, 0 problem(s), manifest sha256 25436faaa262df74...; apply: 134 work package(s) created; second apply: 0 created, 134 in OpenProject; verify: equal. Step 5: export 150 work packages = 134 migrated + 16 closed permission-check fixtures of 2026-12-07/08; ready: 9 ready, 0 blocked, 0 undecided, the nine tasks the records made Ready; read through the API, the browser look of three work packages NOT done. Step 6: merge 514c35ad, main moved 22:02Z = T (a first gate run failed on tests/authentik.py reading task file names in the committed mapping; the mapping and the manifest are kept outside Git, the manifest checksum is committed).'
- '2026-12-08 22:02Z-23:01Z (lead, live; runbook steps 7 to 10): make openproject-assign: #288 (TASK-112) to session task-112-gate-speed, #302 (TASK-126) to task-126-plane-decommission on branch task/task-126-plane-decommission-round5 (the assignment line refuses a branch ending in r and a digit); new work packages #311 and #312 under #294 assigned to two new sessions, #313 blocked by both (make openproject-ready shows it blocked). Step 8: merge e6d87ce5 (22:55Z; a first gate run failed on tests/agent-worker.py, which expected the Plane interface the switch removes: test corrected in the same merge); make plane-sync-plan prints reconcile disabled: Plane takes no writes since the cutover; make plane-broker answers status refused, exit 3. Step 9: cycle: 4 active, 0 unread, 0 missed, 0 problem(s). Step 10: openproject-export-20261208T225639Z.json holds the four assignment lines; plane-export-20261208T230044Z.json compared with the final export: plane unchanged: 107 item(s). Criterion 4 met. Criterion 3 (the demonstration): on work package #273; workers hold no OpenProject credential yet and report through the lead. From this commit on the record of this task is work package #273.'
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

- [x] ADR-022 superseded or amended by a decision that records the platform change and the ownership table; AGENTS.md, CLAUDE.md, the orchestration guide and the program document updated; Wiki.js links follow.
- [x] Rollback written down, including how work packages and comments created after cutover would be carried back.
- [ ] The fifteen-step scenario of the directive (a work package created in OpenProject, discovered by the lead, assigned by priority and dependency, worker A reports and registers a real prerequisite, worker B implements it, review and CI evidence in OpenProject, A resumes, completion only after operational verification, an operator-created task or priority change recognized without a terminal instruction, session recovery without duplicate execution) is carried out on real work and recorded step by step.
- [x] After cutover a plan of the Plane synchronization shows it disabled, and no write reaches Plane.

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
