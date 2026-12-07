---
id: TASK-094
title: 'OpenProject engineering structure as code: project hierarchy, types, statuses, workflows, roles, custom fields, saved queries and boards'
summary: The Program Management parent with a project per participating repository, the engineering state model, worker and lead roles, saved queries and boards, applied idempotently through API v3
type: task
status: in-progress
priority: high
milestone: M025
created: 2026-12-05
updated: 2026-12-07
tags:
- openproject
- workflow
- configuration
depends_on:
- TASK-092
related:
- M025
- ADR-022
related_decisions:
- ADR-027
- ADR-022
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-05: started with the brief for TASK-094 and TASK-095 (client, structure file, plan and apply, migration tool); no delivery yet'
- '2026-12-05 delivered with TASK-095 (worker/task-094-structure ebf910a30): structure.yaml, the seed, plan and apply through API v3, the migration tool; tests pass on the workstation; nothing has run against an OpenProject. Operator''s requirements of 2026-12-05 for the review: the seeding mechanism for statuses, types, roles and workflows reviewed independently; supported, reproducible, upgrade-safe mechanisms only, no direct database manipulation to get around a missing API operation.'
- '2026-12-05 independent review (opus, high) of ebf910a30 with TASK-095: six majors, four minors. Decisions (lead, on the operator''s instruction of the same day): the seed creates and changes nothing: statuses, types, custom fields, roles and workflows are entered in the administration interface from a checklist generated from structure.yaml and verified by the plan and by a permission and transition table under non-administrator accounts; the role DokuLab Lead gets an explicit permission list; migrate and verify run as a non-administrator account; https only. With the worker (.local/reviews/094-095-findings.md).'
- '2026-12-07: make openproject-admin-plan and -apply (scripts/openproject-admin.py with scripts/openproject_web.py) script the administrator checklist: sign-in, version guard, statuses, types, roles, custom fields, form configurations, workflows, accounts with their API tokens into the store, boards, the demonstration projects behind their own approval. Reviewed in three rounds (opus, high): one blocker and nine majors over the rounds, all fixed; merged to main in 4c7c79a6.'
- '2026-12-07 08:30Z first live plan (lead): signs in as admin, OpenProject 18.0.1, the 12 statuses planned as create; stops at the type creation because the live wizard serves its form at the step details and not on its first page. Nothing written. Form structure read with the tool''s library and sent to the worker (no value kept); the worker also makes the plan report every differing form in one run.'
- '2026-12-07 live runs of the administration tool from main: plan 24 changes, 42 waiting, 0 problems (the type wizard''s details step read as 18.0.1 serves it); apply stopped at its first write, safely: status Backlog was created as the default, but 18.0.1 renders the default status''s box checked and disabled (and its hidden companion disabled) and the tool''s reader skipped disabled fields: read back differs in default. Nothing else was written. Fixed by the worker (a reader of what the page shows, nothing sent for a disabled control, an unexpected disabled control is a PROBLEM line in the plan; every state reader checked against the 18.0.1 source); the plan from the candidate then reads status Backlog: ok, 23 changes, 42 waiting, 0 problems.'
- '2026-12-07 third live run (main 96fb9fda; logs .local/reviews/openproject-admin/plan-6, apply-3, plan-7, diag3 to diag6): plan 23 changes, 0 problems, ''status Backlog: ok''. Apply: 11 statuses, 5 types, 4 roles and 2 custom fields created and read back (22 lines), then stopped at the first workflow (''read back with other transitions'') after eight form PROBLEM lines. Causes read on the live pages and in the source at the tag: the form editor''s row key is custom_field_<id>, the tool looks up custom_field<id>; the matrix boxes are named status[old][new][] (Primer''s array scheme), the tool matches the name without the brackets and so never read a box; and a matrix asked with status_ids[] renders the pairs of statuses the role has nothing saved for pre-checked (676 of 676), so it is no reading of what is saved. Read without status_ids[]: workflow 1, DokuLab Lead, always holds exactly the 132 wanted transitions (the one PATCH sent was stored); every other DokuLab role and tab is empty; the seeded roles are untouched. No administrator token was minted. Brief to the worker with the facts and the pages the tool meets next (token dialog, type projects tab, user forms, board form) read ahead: .local/reviews/094-admin-live-3.md.'
- '2026-12-07 fourth live run, from main 0da79c0b (.local/reviews/openproject-admin/plan-9.log, apply-4.log): plan 17 changes, 13 waiting, 0 problems; apply made the 17 and read each back: Task identifier and Source reference added to Details in the four form configurations (8), the transitions of DokuLab Worker (1, assignee) and DokuLab Migration (132) on workflow 1, of Lead (132), Worker and Migration on workflows 4 and 7 (8), and the administrator''s API token minted and stored in /openproject (read back; never printed). Then guide step 4, make openproject-structure-plan: exit 0, every status, type, role and priority ok, 106 to create, 0 blocking, 9 manual (the boards). Step 5, the first structure apply: 64 created (9 projects, 4 accounts, the 4 memberships of dokulab-program, 28 versions, 9 labels, 10 global queries), then stopped at the query Recently completed: POST /api/v3/queries/form 422 ResourceTypeMismatch. Cause read live (validation only, nothing saved): 18.0.1 takes an operator link only with its id percent-encoded where it holds ''>'' (the API''s own links read %3Et-); ''='', ''!*'' and ''*'' are taken in either form. Corrected in the tool (every operator id encoded), the fake API refuses what the live one refuses, the reference records it. The plan after the stop: 42 to create (32 memberships, 10 queries), 0 blocking. Not done yet: the rest of step 5 and steps 6 to 9, from main once this correction is gated.'
- '2026-12-07 15:05Z from main 45aae7f7: openproject-structure-apply created 33 objects (members of the nine projects, the global queries with the percent-encoded operator) and stopped at the first grouped query: POST /api/v3/queries/form 422 on showHierarchies (a new query shows the hierarchy by default and 18.0.1 refuses that together with a grouping). Corrected (showHierarchies false when a query is grouped), verified read-only against the live form endpoint from the candidate (no validation error with the field, the same error without it), fake and test extended. 9 queries remain to create after the next integration'
- '2026-12-07 15:42-15:50Z from main bf7a1ecf (CI success): structure apply created the 9 remaining queries (42 in all), second apply 0; administration plan 76 changes, 0 problems; administration apply 85 changes: types enabled per project, the administrator a member of nothing, the four role accounts active with a token each stored in the secret store and read back (passwords not kept), a Status board with 10 columns per project (read back); administration plan and structure plan then ''nothing to do'', the task identifier field is customField1; the two seeded demonstration projects scheduled for deletion. Permission checks: rows 1 to 3 ok, then the tool stopped: GET /api/v3/users answers 403 to the lead''s role (the test stand-in allowed it); corrected in the next candidate (accounts resolved from each role''s own users/me, verified read-only that all three tokens see their login and id; the stand-in refuses the listing to non-administrators). Open: the 34 rows from main, the removal of the scratch work packages the checks leave (two exist from the stopped run)'
- '2026-12-07 16:27Z from main 4fbc0d62 (CI success): make openproject-structure-checks, 34 rows, 32 as expected, 2 not. Row 16 (reader comments): 404 where 403 was expected, a refusal either way. Row 21 (worker creates in Done): 201, and the work package is in Done. Verified without writing, through the form endpoint as the worker: creation with status Done or Ready validates with no error although the form''s schema lists only Backlog; on an existing work package the worker can change neither the type (not writable) nor the status outside its workflow. So OpenProject 18.0.1 does not apply the role''s workflow at creation: the guide''s rule was modelled from the documentation and is false as observed. Lead''s decision: the worker role loses add_work_packages; discovered work is reported as a marked comment line and registered by the lead (rejected: keeping creation and checking in the journal who set a status, which moves the boundary out of the platform). Change in work on task/task-094-worker-creation; not applied live yet. Both seeded demonstration projects absent (15:59Z). Scratch work packages left by the two runs in homelab-iac: 38 to 43 (only the administrator can delete them)'
- '2026-12-07 (worker role loses add_work_packages, reviewed, not yet applied live): the correction (486fab64) is merged: 45 permission rows, the worker role''s exact permission set is asserted, discovered work goes through a comment the lead decides on (the comment is untrusted data). Independent review: merge after one major (the procedure''s wording), fixed. The live role correction (openproject-admin-plan, apply with OPENPROJECT_ADMIN_CORRECT=roles, the 45 rows) is the lead''s next step once this is on main; until then the guides say ''not applied live''.'
- '2026-12-07 22:03Z, live from main 74a3349f: make openproject-admin-plan showed exactly one difference (role DokuLab Worker: extra add_work_packages; 0 changes, 0 waiting, 1 problem); make openproject-admin-apply OPENPROJECT_ADMIN_APPROVED=yes OPENPROJECT_ADMIN_CORRECT=roles: ''role DokuLab Worker: updated (read back)''; plan again: ''role DokuLab Worker: ok'', ''plan: nothing to do''. make openproject-structure-checks (45 rows, as the three role accounts): 43 as expected, 2 unexpected, neither a permission hole, both read by the lead with read-backs: row 29 (the worker relates a work package that is not its own) is refused with 422 MultipleErrors (''you do not have edit permissions for the selected work package''), not 403, and the relation count stayed at the lead''s one; row 32 (the worker edits the lead''s comment) got 400 ''comment is invalid'' because the table''s body {comment: {raw}} is not what 18.0.1 takes: the same body is refused for the lead on its own comment; with {comment: text} the worker gets 403 MissingPermission (comment unchanged) and the lead 200. The table and the fake are corrected by the rows'' author before the 108-row run; the worker token stays unissued. make openproject-ready OPENPROJECT_PREFIX=scratch-: query #140, 12 ready, 0 blocked, 0 undecided, 20 requests. Logs: .local/reviews/openproject-live/.'
- '2026-12-07 22:41Z, live (lead, administrator token, logs .local/reviews/openproject-live/admin-*-op3-*): make openproject-admin-apply with OPENPROJECT_ADMIN_CORRECT=roles removed edit_own_work_package_comments from DokuLab Worker (read back); at 22:46Z the worker account''s PATCH of its own comment answered 403 MissingPermission (string form). make openproject-admin-plan at 22:44Z: nothing to do.'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: "worker session task-092-openproject (claude-opus-5-5, medium); reviewer review-094-worker-creation (opus, high), retired"
  workspace: /srv/agent-work/task-092-openproject
  branch: task/task-094-worker-creation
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

# OpenProject engineering structure as code: project hierarchy, types, statuses, workflows, roles, custom fields, saved queries and boards

## Goal

The engineering structure exists in OpenProject from a file in Git: the Program Management project with one subproject per participating repository and the domain projects that have real work, the work package types, the state model with its workflow per role, the custom fields that carry the stable identifiers, the saved queries and the boards.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's decision of 2026-12-05: OpenProject Community Edition replaces Plane (reasons: native MCP for agents, REST API v3, project hierarchy, work package relations, saved queries and boards). A migration of the project-management backend, not a restart of the program: every task identifier, milestone, dependency, decision and piece of evidence is kept. The other workstreams (M023, M024) keep their capacity.
- Repositories come from the registry in `docs/architecture/dokulab-program.md` and `services/plane/projects.yaml`, not from a proposed list: a project is created only for a participating repository or a domain with work in it (no empty projects).
- State model wanted by the operator: Backlog, Ready, Implementation, Review, Waiting for CI, Blocked, Waiting for Approval, Publication, Integration / Operational Verification, Done, Cancelled or Superseded. Completion is the lead's: a worker's role can move its own work package to Review, never to Done, and cannot change priority.
- Milestones (M000 to M025) keep their identifiers; program milestones are not package versions. No invented dates or durations.
- What API v3 cannot create (the research lists it per object: types, statuses, workflows, custom fields, boards) is done once by hand from an exact written procedure, and the tool then verifies it; no internal web interface is automated for cosmetic configuration.
- Reuse `scripts/plane_projects.py`, `services/plane/projects.yaml` and `views.yaml` as the source of names and filters where they are provider-independent.

## Acceptance criteria

- [ ] A plan-then-apply tool, idempotent, creates and verifies the project hierarchy, memberships and roles, versions or milestone objects, custom fields' use and the saved queries through API v3; a second apply changes nothing.
- [ ] The saved queries exist and return the right items: active assignments, dependency-ready work, unassigned backlog, review queue, waiting for CI, waiting for publication, blocked, operator decisions, P0 work, operational verification, recently completed, per-repository status.
- [ ] A board per active project reflects the states; what had to be done by hand is listed with its procedure.
- [ ] Positive and negative permission tests for the worker, lead and read-only roles, run against the live instance and recorded.
- [ ] Offline tests with a fake API in Validate.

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
