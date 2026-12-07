---
title: OpenProject structure as code
description: 'The DokuLab structure in OpenProject 18.0.1 CE: structure.yaml, the administration checklist, plan/apply through API v3, queries, boards, roles, live checks.'
published: true
tags:
- guide
- current
- openproject
- program
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# OpenProject structure as code

> **ID:** GUIDE-openproject-structure · **Type:** guide · **Status:** current · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [1972c7cabe1f](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/1972c7cabe1f8a2370b40a113d8bd57772bc1a91/docs/guides/openproject-structure.md) · `docs/guides/openproject-structure.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/openproject-structure.md)
>
> **Related:** [Migrating the task records into OpenProject](/docs/guides/openproject-migration) · [OpenProject 18.0.1 API v3 and administration for the structure and the migration](/docs/reference/external/openproject-18-0-1-api-v3-and-administration) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [DokuLab engineering program](/docs/architecture/dokulab-program) · [Plane Community Edition on k3s](/docs/guides/plane) · [Engineering orchestration](/docs/guides/engineering-orchestration)

OpenProject Community Edition 18.0.1 replaces Plane as the program's project-management tool (operator's decision,
2026-12-05). The structure it needs is code: projects, statuses, types, roles, workflows, custom fields, labels,
versions and saved queries. The migration of the work itself is a separate tool (TASK-095, [migration guide](/docs/guides/openproject-migration)); its scratch run uses `--prefix` (`OPENPROJECT_PREFIX=scratch-`) here too. API facts and sources:
[OpenProject API v3 reference](/docs/reference/external/openproject-18-0-1-api-v3-and-administration).

## Overview

| Part | File | Writes |
|---|---|---|
| Desired state | `services/openproject/structure.yaml` | nothing (read by the parts below) |
| Administration checklist | `scripts/openproject_checklist.py` (`make openproject-structure-checklist`; the same text is in [the section below](#administration-checklist)) | nothing: a person enters statuses, types, the two custom fields, roles with their permissions and workflows in the administration interface |
| Permission catalogue | `services/openproject/permissions-18.0.1.yaml` | nothing: the project permissions of 18.0.1 with their interface labels, generated from the sources (`tests/fixtures/openproject/reduce-permissions.py`) |
| Plan and apply | `scripts/openproject-structure.py` (`make openproject-structure-plan`, `-apply`) | through API v3: projects, users, memberships, labels, versions, public queries |
| Client | `scripts/openproject_api.py` | the HTTP layer: token from the environment, pagination, retries, `lockVersion` |
| Rules | `scripts/openproject_config.py` | validation, and a task record's project, status, priority, type and labels |
| Tests | `tests/openproject-structure.py` (`make openproject-structure-check`, in Validate) | against a fake API object; no network, no listener |

Nothing deletes or changes an existing object. An object is ours only when its key and its owner both match:
- a project: identifier, name and parent;
- a version: name and defining project;
- a query: name, author and `public`.

An object that matches the key but not the owner is **foreign**: the plan reports it, nothing adopts it, and
apply writes nothing while one exists. The plan is also the acceptance check of the administration checklist: it
reads statuses (category, default, excluded from totals), types, roles, priorities, the types enabled in each
project and the custom fields in each work-package schema (with their maximum length), and refuses to go on while
any of them differs. What API v3 cannot read (role permissions, workflow transitions, a custom field's regular
expression) is checked by hand and with the permission and transition table below.

Nothing writes these objects through the database or the application's internals: the operator's rule is to use
supported, reproducible and upgrade-safe mechanisms. An earlier Rails-runner seed was removed for that reason
(review of 2026-12-05).

## Projects and the mapping of task records

The parent project is `dokulab-program`, "DokuLab Engineering — Program Management". It has one subproject per
repository of the [registry](/docs/architecture/dokulab-program#registry), with the repository's name as name and
identifier. Today that is eight subprojects, `dokulab-sandbox` included. There is no domain project: every task
record belongs to a repository or, for work across repositories, to the parent. A domain project is added only for
records that belong to no repository; `tests/openproject-structure.py` refuses a domain project that would stay
empty.

A record's project comes from `program.repo` through `repository_spellings`. That table lists every spelling found
in `tasks/` explicitly (`Homelab/homelab-iac` and `homelab-iac`, for example). A spelling that names several
repositories, or something that is not a repository of the registry, maps to `parent`. A spelling the table does
not list is refused by the tests, the plan and the migration. The records without a program block are this
repository's history and go to `homelab-iac`.

At commit 27996dfd7 (2026-12-07) the 106 records (77 with a program block, 29 older) map to: homelab-iac 93,
parent 4, doku-tofu-modules 3, doku-netbox-sdk 2, and one each for doku-secrets-sdk, doku-plane-sdk,
doku-ansible-collection and dokulab-sandbox; the counts grow with the task records (the migration plan prints them). **renovate-config receives
none**: its only task (TASK-054) also concerns homelab-iac, so it goes to the parent. The project still exists, for
the repository's future work, as Plane had it.

## Statuses

There are twelve statuses. Each needs a category in 18.0.1 (`to_do`, `in_progress` or `closed`); the default for
a new work package is Backlog. A record's status is the first rule that applies (the same rules as Plane's state
table, with Blocked, Waiting for Approval, Publication and Superseded now separate):

1. `completed` → Done. `cancelled` → Superseded when the record names `superseded_by`, otherwise Cancelled.
2. `blocked`, or `program.blockers` set while no agent works on it → Waiting for Approval when
   `program.authorization` starts with "needs the operator", "needs operator" or "required"; otherwise Blocked.
3. A stage past planned → Implementation, Review, Waiting for CI or Publication; `consumer-integration` and
   `operational-verification` → Integration / Operational Verification.
4. Stage planned → Backlog while a dependency is open or no workstream is set; otherwise Ready. A record without
   a program block was never triaged for the program, so it is Backlog when planned (and Done, Cancelled or
   Implementation by its status otherwise).

A status that contradicts its stage (planned with stage review, for example) is an error, never guessed.

## Types, priorities, labels, custom fields, versions

- **Types**: Task, Feature and Bug come with OpenProject's standard data and are reused. The checklist adds Technical
  Debt, Infrastructure Change, Security Finding, Operational Verification and Architecture Decision. A migrated
  record is a Task unless `type_overrides` names it (empty today). The other seeded types (Milestone, Epic, …) stay
  as they are; the plan reports a type of ours missing from a project, not the extra ones.
- **Priorities**: OpenProject's seeded Low, Normal, High and Immediate. critical → Immediate, high → High, medium →
  Normal, low → Low.
- **Custom fields**: Task identifier (`TASK-NNN`, text, searchable, checked by a pattern) and Source reference
  (`<repository>:<path>@<commit>`). Both are on every type and in every project (`is_for_all`).
- **Labels** (new in 18.0, global): one per workstream ("Workstream: Infrastructure", …) and "Approval: operator".
  Labels are better than a custom field here: they can be created through the API and filtered on. They have no
  owner in the API, so an existing label of the same name is shared, never foreign.
- **Versions**: one per milestone record in `milestones/`, named `<id> <title>`, defined in the parent and
  shared with its descendants, with no dates. They are created open. The migration closes the versions of
  completed and cancelled milestones after it has assigned the work packages, because a closed version takes none.
  Package releases are not versions here.

## Roles and what Community Edition can express

| Role | Can | Cannot |
|---|---|---|
| DokuLab Lead | the explicit list in `structure.yaml` (work packages, relations, versions, comments, attachments, watchers, queries, boards; the comment there says why each group is in and what is left out), every transition among the DokuLab statuses on every type | instance and project administration (members, modules, types, deletion and import: the administrator's) |
| DokuLab Worker | view, comment, create work packages (they start in Backlog: the worker has no transition out of it), attach files, be assigned, change the status of **its own assigned** work from Implementation to Review (`change_work_package_status` and one workflow transition with `assignee: true`) | edit work packages (`edit_work_packages`: subject, description, priority, version, assignee), delete, move, manage members, versions, public or private queries, boards, relations, subtasks; set Done, Cancelled or Superseded (no such transition) |
| DokuLab Reader | view | anything else |
| DokuLab Migration | the service account `dokulab-migration` of the migration (TASK-095), not an administrator: create work packages in any DokuLab status (every transition), edit them (versions, labels), relations, comments, attachments, manage versions (to close finished milestones) | delete, move, members, queries, boards; anything outside DokuLab's projects |

What Community Edition cannot express, and what TASK-096 therefore keeps in the restricted relay:

- **Priority on creation.** Without `edit_work_packages` a worker cannot change the priority of an existing work
  package. `add_work_packages` still lets it set the priority of a work package it creates: Community Edition has
  no permission per attribute, and read-only work packages are an Enterprise feature. Either worker creation goes
  through the relay, or the lead checks the priority of new work.
- **Approving one's own work, for the lead role.** A worker cannot approve anything: it has no transition out of
  Review. Nothing in Community Edition stops one holder of the lead role from approving work they implemented.
  This is not a problem while the lead is one person; it is not separation of duties.
- **Several workers on one account.** If all workers share the `dokulab-worker` account (they share one Unix
  account today), `assignee: true` means "assigned to the worker account", not "to this worker". Telling worker
  sessions apart stays with the relay (attribution and policy, as in [ADR-022](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d)
  revision 2), unless each worker gets its own account and token.

## Queries

Twelve public queries are created. Eleven are global (no project: every project); "Status by repository" is created
once in each project. Filters combine with AND only.

| Query | Filter | What the filter cannot express |
|---|---|---|
| Active assignments | status in Implementation, Review, Waiting for CI, Publication, Integration; assignee set | |
| Dependency-ready work | status Ready; no assignee | "not blocked by an open work package": the `blocked` filter takes work-package ids, not the blocker's status. **The lead's selection** reads each candidate's `blocked` relations (`GET /api/v3/work_packages/{id}/relations`) and keeps it only when every blocker's status is closed |
| Unassigned backlog | status Backlog or Ready; no assignee | |
| Review queue, Waiting for CI, Waiting for publication, Blocked, Operational verification | the one status | |
| Operator decisions and approvals | open; label "Approval: operator" | no OR across filters. Waiting for Approval work carries the label too, so the label alone selects both |
| P0 work | open; priority Immediate | |
| Recently completed | Done; updated in the last 14 days | no "closed on" filter: a later edit counts as recent |
| Status by repository (per project) | open; grouped by status | |

The plan checks every filter name with `GET /api/v3/queries/filters/<name>` before it creates anything. Each query
goes through `POST /api/v3/queries/form` first; a validation error stops that query and creates nothing.

## Boards

Boards are not automated. `POST /api/v3/grids` creates boards in the code, but the documentation does not cover it.
The plan reports which projects have a board named "Status board". Once per project (the parent and each
subproject):

1. Open the project → **Boards** → **+ Board** → **Status board** (the action board by status; Community
   Edition since 17.3).
2. Name it `Status board`.
3. Columns, in this order: Backlog, Ready, Implementation, Review, Waiting for CI, Blocked, Waiting for Approval,
   Publication, Integration / Operational Verification, Done. Remove any other column the template adds.
   Cancelled and Superseded have no column.
4. `make openproject-structure-plan` then shows `board <project>/Status board: present`. If it still says missing,
   the board's scope differs from `/projects/<identifier>/boards`: record what the plan reads and tell the
   maintainer of this guide.

## Live checklist (the lead)

Prerequisites:
- OpenProject 18.0.1 is deployed and reachable at `OPENPROJECT_URL` (default `https://openproject.doku-lab.net`;
  override it if the deployment uses another name).
- The instance administrator (the account made at installation) has an API token in the secret store at
  `/openproject` as `OPENPROJECT_ADMIN_TOKEN` (Account → Access tokens → API). Only `openproject-structure plan` and
  `apply` use it (users, projects and memberships need an administrator); the tool refuses a token of a
  non-administrator. The administrator is a member of no project and holds no DokuLab role: it enters the
  administration checklist and creates the accounts, nothing else. The lead works as `dokulab-lead`, a
  non-administrator account that holds DokuLab Lead (step 8); the plan blocks a role holder that is an
  administrator, and any administrator or group among the members of a DokuLab project, configured or added by hand.
- The demo projects seeded on a fresh database (research §10) are archived or deleted by hand, or at least none of
  them uses one of our names.

1. **Offline check.** `make openproject-structure-check` → `PASS: openproject-structure (…)`.
2. **Before the administration steps.** `make openproject-structure-plan` → exit 1, with `status Backlog: BLOCKING
   missing (checklist section B)` and the same for the other statuses, the new types (section C) and the DokuLab
   roles (section E). Priorities show `ok`.
3. **Administration.** Work through [the checklist](#administration-checklist) as the administrator, in order.
4. **Re-run the checklist output** (`make openproject-structure-checklist`) and compare it with what you entered
   if `structure.yaml` changed since this guide was generated (a test keeps the two equal at every commit).
5. **Plan.** `make openproject-structure-plan` → exit 0. Every status, type, role and priority shows `ok`; then
   `project dokulab-program: create` and the subprojects `create (after project dokulab-program)`; the users of
   `users:` create; one label per entry of `labels:`, one version per milestone file and the
   queries: create or after; one manual board line per project; `plan: N to create, 0 blocking, M manual`.
6. **Apply.** `make openproject-structure-apply OPENPROJECT_STRUCTURE_APPROVED=yes` → one `created …` line per
   object, then `applied: N created; now nothing to do`. Run it again → `applied: 0 created; nothing to do`.
7. **Plan after apply.** Exit 0, every line `ok`, the custom fields found in every project and type, `plan: …
   0 blocking, M manual` (the boards). `.local/openproject/structure-plan.json` has `facts.custom_fields.task_id`
   = `customField<N>`: the migration reads it.
8. **Accounts.** For `dokulab-lead`, `dokulab-worker`, `dokulab-reader` and `dokulab-migration`: Administration →
   Users → the user → set a password, activate; log in as the user, create an API token and store it in the secret
   store, never in `/openproject`. None of the four is an administrator.

   | Account | Role | Store path | Variable | Used by |
   |---|---|---|---|---|
   | the instance administrator | none (member of nothing) | `/openproject` | `OPENPROJECT_ADMIN_TOKEN` | `openproject-structure plan`/`apply` |
   | `dokulab-lead` | DokuLab Lead | `/openproject-lead` | `OPENPROJECT_LEAD_TOKEN` | the lead's work, the permission checks |
   | `dokulab-worker` | DokuLab Worker | `/openproject-checks` | `OPENPROJECT_WORKER_TOKEN` | the permission checks (workers get their own) |
   | `dokulab-reader` | DokuLab Reader | `/openproject-checks` | `OPENPROJECT_READER_TOKEN` | the permission checks |
   | `dokulab-migration` | DokuLab Migration | `/openproject-migration` | `OPENPROJECT_MIGRATION_TOKEN` | `openproject-migrate` (refuses an administrator) |
9. **Boards.** Create them (section above); the plan shows them present.
10. **Permission checks.** Below; each line has its expected status. Record the observed results in the task.

### Permission checks with each role's token

`make openproject-structure-checks` runs the table below in order with the lead's, the worker's and the reader's
tokens; each account must be a non-administrator (the command refuses an administrator: one bypasses every role
and workflow). The rows live in `services/openproject/permission-checks.yaml`; the tests run the same rows against
the fake, which enforces the role permissions and workflows as the checklist enters them, and keep this table equal
to the file. Expected: one `ok` line per row, then `checks: 34 row(s), 0 unexpected`, exit 0 (exit 2 lists `FAIL`
lines). The run leaves three scratch work packages in `homelab-iac` (Done, Cancelled, Cancelled): the lead may not
delete them (row 32), the administrator does (Work packages → the three → Delete).

<!-- permission-table:start -->
| # | Role | Call | Expected |
|---|---|---|---|
| 1 | lead | `POST projects/{project}/work_packages` | 201, status Backlog |
| 2 | lead | `POST projects/{project}/work_packages` | 201 |
| 3 | lead | `PATCH work_packages/{wp}` (edit) | 200 |
| 4 | lead | `PATCH work_packages/{wp}` (assign) | 200 |
| 5 | lead | `PATCH work_packages/{wp}` (Backlog → Ready) | 200 |
| 6 | lead | `PATCH work_packages/{wp}` (Ready → Implementation) | 200 |
| 7 | lead | `PATCH work_packages/{other}` (Backlog → Implementation) | 200 |
| 8 | lead | `POST work_packages/{wp}/activities` (comment) | 201 |
| 9 | lead | `POST work_packages/{wp}/relations` (relate) | 201 |
| 10 | lead | `PATCH work_packages/{wp}` (set version) | 200 |
| 11 | lead | `POST memberships` (add a member) | 403 or 422 |
| 12 | lead | `PATCH projects/{project}` (edit the project) | 403 or 422 |
| 13 | lead | `POST users` (create an account) | 403 or 422 |
| 14 | reader | `GET projects/{project}` | 200 |
| 15 | reader | `GET work_packages/{wp}` | 200 |
| 16 | reader | `POST work_packages/{wp}/activities` | 403 |
| 17 | reader | `POST projects/{project}/work_packages` | 403 or 422 |
| 18 | worker | `GET work_packages/{wp}` | 200 |
| 19 | worker | `POST work_packages/{wp}/activities` | 201 |
| 20 | worker | `POST projects/{project}/work_packages` | 201, status Backlog |
| 21 | worker | `POST projects/{project}/work_packages` (created in Done) | 422 |
| 22 | worker | `PATCH work_packages/{wp}` (priority) | 403 or 422 |
| 23 | worker | `PATCH work_packages/{wp}` (subject) | 403 or 422 |
| 24 | worker | `PATCH work_packages/{wp}` (Implementation → Review (its own)) | 200 |
| 25 | worker | `PATCH work_packages/{wp}` (Review → Done) | 422 |
| 26 | worker | `PATCH work_packages/{other}` (Implementation → Review (not its own)) | 422 |
| 27 | worker | `DELETE work_packages/{wp}` | 403 |
| 28 | worker | `POST memberships` (add a member) | 403 or 422 |
| 29 | worker | `POST versions` (create a version) | 403 or 422 |
| 30 | worker | `POST queries` (a public query) | 403 or 422 |
| 31 | lead | `PATCH work_packages/{wp}` (Review → Done) | 200 |
| 32 | lead | `DELETE work_packages/{wp}` (the role leaves out delete_work_packages) | 403 |
| 33 | lead | `PATCH work_packages/{other}` (Implementation → Cancelled) | 200 |
| 34 | lead | `PATCH work_packages/{mine}` (Backlog → Cancelled) | 200 |
<!-- permission-table:end -->

Any other result is a finding: record it in the task. Fix it in `structure.yaml`, regenerate the checklist, make
the same change by hand in the administration interface and run the table again; or keep the operation in the relay
(TASK-096).

### Transition checks

The worker's workflow has exactly the transitions of `workflows.worker`, only on work assigned to it; the lead's
role reaches every DokuLab status; the reader's none. The permission table above checks Implementation → Review
(allowed), Review → Done (refused) and a work package not assigned to the worker (refused). Also, for each type the
checklist copied the workflow to (section F), repeat the worker's Implementation → Review on one scratch work
package of that type: 200 each.

## Administration checklist

Generated by `make openproject-structure-checklist` from `structure.yaml`; `tests/openproject-structure.py` fails
when this text and the generated one differ.

<!-- checklist:start -->
```text
OpenProject 18.0.1 administration checklist for the DokuLab structure (generated from services/openproject/structure.yaml by `make openproject-structure-checklist`; enter exactly these values and change nothing else)

A. Before you start
A1. Log in as the instance administrator. Keep everything OpenProject seeded as it is: its statuses, types, priorities and roles (Non member, Anonymous, Member, Reader, Project admin, Work package editor, Work package commenter, Work package viewer, Project query viewer, Project query editor). Unmark, rename or delete nothing.
A2. The seeded roles are given to nobody in DokuLab's projects (openproject-structure apply assigns only the DokuLab roles). Their workflows do not know the DokuLab statuses: a work package created under a seeded role would start in Backlog with no way out. A person who needs access gets a DokuLab role.

B. Statuses (Administration → Work packages → Status → + Status), in this order
B1. Name "Backlog"; Category "To-do"; Default: checked; Exclude from calculation of totals in hierarchy: unchecked; Work package read-only: unchecked; % Complete and colour: leave as offered; Save.
B2. Name "Ready"; Category "To-do"; Default: unchecked; Exclude from calculation of totals in hierarchy: unchecked; Work package read-only: unchecked; % Complete and colour: leave as offered; Save.
B3. Name "Implementation"; Category "In progress"; Default: unchecked; Exclude from calculation of totals in hierarchy: unchecked; Work package read-only: unchecked; % Complete and colour: leave as offered; Save.
B4. Name "Review"; Category "In progress"; Default: unchecked; Exclude from calculation of totals in hierarchy: unchecked; Work package read-only: unchecked; % Complete and colour: leave as offered; Save.
B5. Name "Waiting for CI"; Category "In progress"; Default: unchecked; Exclude from calculation of totals in hierarchy: unchecked; Work package read-only: unchecked; % Complete and colour: leave as offered; Save.
B6. Name "Blocked"; Category "To-do"; Default: unchecked; Exclude from calculation of totals in hierarchy: unchecked; Work package read-only: unchecked; % Complete and colour: leave as offered; Save.
B7. Name "Waiting for Approval"; Category "To-do"; Default: unchecked; Exclude from calculation of totals in hierarchy: unchecked; Work package read-only: unchecked; % Complete and colour: leave as offered; Save.
B8. Name "Publication"; Category "In progress"; Default: unchecked; Exclude from calculation of totals in hierarchy: unchecked; Work package read-only: unchecked; % Complete and colour: leave as offered; Save.
B9. Name "Integration / Operational Verification"; Category "In progress"; Default: unchecked; Exclude from calculation of totals in hierarchy: unchecked; Work package read-only: unchecked; % Complete and colour: leave as offered; Save.
B10. Name "Done"; Category "Closed"; Default: unchecked; Exclude from calculation of totals in hierarchy: unchecked; Work package read-only: unchecked; % Complete and colour: leave as offered; Save.
B11. Name "Cancelled"; Category "Closed"; Default: unchecked; Exclude from calculation of totals in hierarchy: checked; Work package read-only: unchecked; % Complete and colour: leave as offered; Save.
B12. Name "Superseded"; Category "Closed"; Default: unchecked; Exclude from calculation of totals in hierarchy: checked; Work package read-only: unchecked; % Complete and colour: leave as offered; Save.
B13. Making Backlog the default unmarks the seeded default (New): that is the only change to a seeded object.

C. Types (Administration → Work packages → Types)
C1. Keep Task, Feature, Bug as seeded (name, colour, settings).
C2. + Type: Name "Technical Debt"; leave every other field as offered; Create.
C3. + Type: Name "Infrastructure Change"; leave every other field as offered; Create.
C4. + Type: Name "Security Finding"; leave every other field as offered; Create.
C5. + Type: Name "Operational Verification"; leave every other field as offered; Create.
C6. + Type: Name "Architecture Decision"; leave every other field as offered; Create.

D. Work package custom fields (Administration → Custom fields → Work packages → + Custom field)
D1. Format "Text"; Name "Task identifier"; Maximum length 16; Regular expression ^TASK-[0-9]{3,}$; Required: unchecked; For all projects: checked if the form offers it (verify live: otherwise enable the field per project, step H2); Searchable: checked; Save.
D2. Format "Text"; Name "Source reference"; Maximum length 255; Regular expression: empty; Required: unchecked; For all projects: checked if the form offers it (verify live: otherwise enable the field per project, step H2); Searchable: checked; Save.
D3. Types → Task → Form configuration: add "Task identifier" and "Source reference" to the Details group; Save.
D4. Types → Feature → Form configuration: add "Task identifier" and "Source reference" to the Details group; Save.
D5. Types → Bug → Form configuration: add "Task identifier" and "Source reference" to the Details group; Save.
D6. Types → Technical Debt → Form configuration: add "Task identifier" and "Source reference" to the Details group; Save.
D7. Types → Infrastructure Change → Form configuration: add "Task identifier" and "Source reference" to the Details group; Save.
D8. Types → Security Finding → Form configuration: add "Task identifier" and "Source reference" to the Details group; Save.
D9. Types → Operational Verification → Form configuration: add "Task identifier" and "Source reference" to the Details group; Save.
D10. Types → Architecture Decision → Form configuration: add "Task identifier" and "Source reference" to the Details group; Save.

E. Roles (Administration → Users and permissions → Roles and permissions → + Role)
E1. Name "DokuLab Lead"; Global role: unchecked; Copy workflow from: none; check exactly these 28 permissions and no other:
     - View projects (view_project)
     - Search project (search_project)
     - View members (view_members)
     - View project attributes (view_project_attributes)
     - View project activity (view_project_activity)
     - Manage versions (manage_versions)
     - View work packages (view_work_packages)
     - Add work packages (add_work_packages)
     - Edit work packages (edit_work_packages)
     - Move work packages (move_work_packages)
     - Duplicate work packages (copy_work_packages)
     - Export work packages (export_work_packages)
     - Add comments (add_work_package_comments)
     - Edit own comments (edit_own_work_package_comments)
     - Moderate comments (edit_work_package_comments)
     - Add attachments (add_work_package_attachments)
     - Manage work package relations (manage_work_package_relations)
     - Manage work package hierarchies (manage_subtasks)
     - Assign versions (assign_versions)
     - Change work package status (change_work_package_status)
     - Become assignee/responsible (work_package_assigned)
     - View watchers list (view_work_package_watchers)
     - Add watchers (add_work_package_watchers)
     - Delete watchers (delete_work_package_watchers)
     - Save views (save_queries)
     - Manage public views (manage_public_queries)
     - View boards (show_board_views)
     - Manage boards (manage_board_views)
   Create.
E2. Name "DokuLab Worker"; Global role: unchecked; Copy workflow from: none; check exactly these 10 permissions and no other:
     - View projects (view_project)
     - View members (view_members)
     - View work packages (view_work_packages)
     - Add work packages (add_work_packages)
     - Add comments (add_work_package_comments)
     - Edit own comments (edit_own_work_package_comments)
     - Add attachments (add_work_package_attachments)
     - Change work package status (change_work_package_status)
     - Become assignee/responsible (work_package_assigned)
     - View watchers list (view_work_package_watchers)
   Create.
E3. Name "DokuLab Reader"; Global role: unchecked; Copy workflow from: none; check exactly these 4 permissions and no other:
     - View projects (view_project)
     - View members (view_members)
     - View work packages (view_work_packages)
     - View watchers list (view_work_package_watchers)
   Create.
E4. Name "DokuLab Migration"; Global role: unchecked; Copy workflow from: none; check exactly these 9 permissions and no other:
     - View projects (view_project)
     - View work packages (view_work_packages)
     - Add work packages (add_work_packages)
     - Edit work packages (edit_work_packages)
     - Add comments (add_work_package_comments)
     - Add attachments (add_work_package_attachments)
     - Manage work package relations (manage_work_package_relations)
     - Assign versions (assign_versions)
     - Manage versions (manage_versions)
   Create.

F. Workflows (Administration → Work packages → Workflows → Edit)
F1. Role "DokuLab Lead", type "Task", uncheck "Only display statuses that are used by this type": check every transition between the 12 DokuLab statuses (tab Default); Save.
F2. Role "DokuLab Worker", type "Task": check only these transitions; Save:
     - Implementation → Review (tab User is assignee)
F3. Role "DokuLab Reader": no transition on any type (leave every box unchecked).
F4. Role "DokuLab Migration", type "Task", uncheck "Only display statuses that are used by this type": check every transition between the 12 DokuLab statuses (tab Default); Save.
F5. Copy workflow: from type "Task" and each role above to the types "Feature", "Bug", "Technical Debt", "Infrastructure Change", "Security Finding", "Operational Verification", "Architecture Decision" (same role); Copy.

G. Check
G1. make openproject-structure-plan: no BLOCKING line for a status, type or custom field. The plan cannot read a custom field's regular expression: open each field once and compare it with step D.
G2. Role permissions and workflow transitions: after the accounts have tokens, run make openproject-structure-checks (the lead, worker and reader accounts, none an administrator; the administrator holds no role) and record the result in the task.

H. In each DokuLab project, after make openproject-structure-apply created it (verify live)
H1. Types: in each of the 9 projects (dokulab-program, homelab-iac, doku-secrets-sdk, doku-netbox-sdk, doku-plane-sdk, doku-tofu-modules, doku-ansible-collection, renovate-config, dokulab-sandbox), Project settings → Work packages → Types: check "Task", "Feature", "Bug", "Technical Debt", "Infrastructure Change", "Security Finding", "Operational Verification", "Architecture Decision" (the 5 types of step C are not enabled in a project by themselves; the seeded ones usually are); Save. The plan's `enable type` lines name each project and type still missing.
H2. Custom fields, one of two (verify live which the 18.0.1 form offers): (a) step D's "For all projects" was checked: nothing to do here; (b) it was not offered: in each of the same projects, Project settings → Work packages → Custom fields: check "Task identifier" and "Source reference"; Save. Either way the plan then shows no `missing in the work package schema` line.
H3. Members: in each of the same projects, Project settings → Members lists only the DokuLab accounts. If the administrator who ran apply is listed (verify live: whether creating a project through the API makes an administrator its member), remove that membership: the plan blocks every administrator member.
H4. make openproject-structure-plan again: no `enable type` manual line, no BLOCKING field or member line.
```
<!-- checklist:end -->

## Not verified against a live instance

- The administration menu paths and form labels of the checklist on the deployed instance (labels are those of
  the 18.0.1 English locale; menu paths follow the administration guide).
- That the plan's `maxLength` check sees the custom field's length in the schema (the specification documents
  `maxLength` for text properties; the regular expression is not exposed and is compared by hand).
- Whether a project created after the types exist has them enabled, and whether 18.0.1's custom field form offers
  "For all projects": checklist steps H1 and H2 cover both answers; the plan reports a missing type as manual
  (pointing to step H1) and a field missing from a project's schema as blocking (pointing to D and H2).
- Whether an administrator who creates a project through the API becomes its member. The 18.0.1 setting is
  labelled "Role given to a non-admin user who creates a project" (`config/locales/en.yml`,
  `setting_new_project_user_role_id`), so probably not; the project creation service was not read. If it does,
  every structure apply leaves the administrator in each new project and the plan blocks until it is removed:
  checklist step H3 has it checked and removed by hand.
- Whether a group's users are listed as memberships of their own. The plan blocks any group member outright, so
  this matters only if groups are wanted later.
- Whether the internal-comment permissions are an Enterprise feature (left out of the lead role either way).
- The users payload with `status: invited` and an `.invalid` address. The invitation mail cannot be delivered, and
  the administrator activates the account by hand (step 8).
- The saved query body: columns as `_links.columns`, the operator href `>t-`, label values as `/api/v3/labels/<id>`,
  `groupBy`. The form endpoint is the check.
- The board scope string the plan matches (`/projects/<identifier or id>/boards`) and the name of the status
  board template in the UI.
- Every expected status code in the permission table.
- The rules the fake (`tests/fixtures/openproject/fake_openproject.py`) applies as OpenProject would, each
  modelled from the documentation, not observed:
  - a non-administrator creates a work package only in a status its role's workflow reaches from the default,
    closed statuses included (DokuLab Migration has every transition for that reason);
  - whether an administrator bypasses workflows at creation (the migration never runs as one);
  - filtering the work package collection on the "Task identifier" custom field (`customFieldN` with `=` and `*`);
  - the collection's default filter (open statuses only unless a status filter is given; the tools send `status *`);
  - the refusal (422) to assign a work package to a closed or locked version;
  - the custom field's pattern and length enforced on write (the schema exposes the length only);
  - `createdAt` refused without an administrator and the setting "Write access to read-only attributes";
  - the relation type read back after a posted `blocked`: the fake stores `blocks` with the ends swapped; the
    tools accept both forms, and the tests run both.
