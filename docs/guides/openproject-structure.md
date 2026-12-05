---
id: GUIDE-openproject-structure
title: OpenProject structure as code
summary: "The DokuLab structure in OpenProject 18.0.1 CE: structure.yaml, the seed, plan/apply through API v3, queries, boards, roles, and the live checklist with expected outputs."
type: guide
status: current
importance: 3
created: 2026-12-05
updated: 2026-12-05
tags: [guide, openproject, program]
topics: [openproject, project-management, structure, roles, workflows, queries, boards, seed]
source_paths: [services/openproject/structure.yaml, services/openproject/seed/structure.rb, scripts/openproject_api.py, scripts/openproject_config.py, scripts/openproject-structure.py, tests/openproject-structure.py, tests/fixtures/openproject]
related: [GUIDE-openproject-migration, REF-openproject-api-v3, ADR-021, ADR-022, ARCH-dokulab-program, GUIDE-plane, GUIDE-engineering-orchestration]
---

# OpenProject structure as code

OpenProject Community Edition 18.0.1 replaces Plane as the program's project-management tool (operator's decision,
2026-12-05). The structure it needs is code: projects, statuses, types, roles, workflows, custom fields, labels,
versions and saved queries. The migration of the work itself is a separate tool (TASK-095, [migration guide](openproject-migration.md)); its scratch run uses `--prefix` (`OPENPROJECT_PREFIX=scratch-`) here too. API facts and sources:
[OpenProject API v3 reference](../reference/external/openproject-18-0-1-api-v3-and-administration.md).

## Overview

| Part | File | Writes |
|---|---|---|
| Desired state | `services/openproject/structure.yaml` | nothing (read by the three below) |
| Seed | `services/openproject/seed/structure.rb` | statuses, types, project roles and their permissions, workflows, work-package custom fields (application models, in the web pod, once) |
| Plan and apply | `scripts/openproject-structure.py` (`make openproject-structure-plan`, `-apply`) | through API v3: projects, users, memberships, labels, versions, public queries |
| Client | `scripts/openproject_api.py` | the HTTP layer: token from the environment, pagination, retries, `lockVersion` |
| Rules | `scripts/openproject_config.py` | validation, and a task record's project, status, priority, type and labels |
| Tests | `tests/openproject-structure.py` (`make openproject-structure-check`, in Validate) | against a fake API object; no network, no listener |

Nothing deletes or changes an existing object. An object is ours only when its key and its owner both match:
- a project: identifier, name and parent;
- a version: name and defining project;
- a query: name, author and `public`.

An object that matches the key but not the owner is **foreign**: the plan reports it, nothing adopts it, and
apply writes nothing while one exists. The plan is also the gate for the seed: it reads statuses (with their
category), types, roles, priorities, the types enabled in each project and the custom fields in each work-package
schema, and refuses to go on while any of them differs.

## Projects and the mapping of task records

The parent project is `dokulab-program`, "DokuLab Engineering — Program Management". It has one subproject per
repository of the [registry](../architecture/dokulab-program.md#registry), with the repository's name as name and
identifier. Today that is eight subprojects, `dokulab-sandbox` included. There is no domain project: every task
record belongs to a repository or, for work across repositories, to the parent. A domain project is added only for
records that belong to no repository; `tests/openproject-structure.py` refuses a domain project that would stay
empty.

A record's project comes from `program.repo` through `repository_spellings`. That table lists every spelling found
in `tasks/` explicitly (`Homelab/homelab-iac` and `homelab-iac`, for example). A spelling that names several
repositories, or something that is not a repository of the registry, maps to `parent`. A spelling the table does
not list is refused by the tests, the plan and the migration. The 27 records without a program block are this
repository's history and go to `homelab-iac`.

On 2026-12-05 the 91 records map to: homelab-iac 78, parent 4, doku-tofu-modules 3, doku-netbox-sdk 2, and one
each for doku-secrets-sdk, doku-plane-sdk, doku-ansible-collection and dokulab-sandbox. **renovate-config receives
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

- **Types**: Task, Feature and Bug come with OpenProject's standard data and are reused. The seed adds Technical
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
- **Versions**: one per milestone record (M000 to M024 today), named `<id> <title>`, defined in the parent and
  shared with its descendants, with no dates. They are created open. The migration closes the versions of
  completed and cancelled milestones after it has assigned the work packages, because a closed version takes none.
  Package releases are not versions here.

## Roles and what Community Edition can express

| Role | Can | Cannot |
|---|---|---|
| DokuLab Lead | every project permission (`OpenProject::AccessControl.project_permissions`), every transition among the twelve statuses on every type | instance administration (global permissions are not project permissions) |
| DokuLab Worker | view, comment, create work packages (they start in Backlog: the worker has no transition out of it), attach files, be assigned, change the status of **its own assigned** work from Implementation to Review (`change_work_package_status` and one workflow transition with `assignee: true`) | edit work packages (`edit_work_packages`: subject, description, priority, version, assignee), delete, move, manage members, versions, public or private queries, boards, relations, subtasks; set Done, Cancelled or Superseded (no such transition) |
| DokuLab Reader | view | anything else |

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
  sessions apart stays with the relay (attribution and policy, as in [ADR-022](../decisions/ADR-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d.md)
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
- The lead's administrator account `dokulab-lead` has an API token in the secret store at `/openproject` as
  `OPENPROJECT_API_TOKEN` (Account → Access tokens → API).
- The demo projects seeded on a fresh database (research §10) are archived or deleted by hand, or at least none of
  them uses one of our names.

1. **Offline check.** `make openproject-structure-check` → `PASS: openproject-structure (…)`.
2. **Before the seed.** `make openproject-structure-plan` → exit 1, with `status Backlog: BLOCKING missing (run
   the seed …)` and the same for the other statuses, the five new types and the three roles. Priorities show `ok`.
3. **Seed, dry run.** Copy the two files into the web pod and run with `SEED_DRY_RUN=1` (commands at the top of
   `structure.rb`). Expected: `status Backlog: created` … `type Task: found (seeded by OpenProject, reused)` …
   `role DokuLab Lead: created with N permissions` … `workflow Task/DokuLab Lead: 132 transitions created` (12 × 11)
   … `workflow Task/DokuLab Worker: 1 transitions created` … `field Task identifier: created` … `dry run: rolled
   back`. Any `DIFFERS` line, `refused: …` or a Ruby error: stop and report.
4. **Seed.** The same without `SEED_DRY_RUN` → `seed: done`. Run it again → only `found`, then `seed: done`.
5. **Plan.** `make openproject-structure-plan` → exit 0. Every status, type, role and priority shows `ok`; then
   `project dokulab-program: create` and the subprojects `create (after project dokulab-program)`; users
   `dokulab-worker`, `dokulab-reader`: create; `dokulab-lead: ok`; nine labels, 25 versions and the queries: create
   or after; nine manual board lines; `plan: N to create, 0 blocking, 9 manual`.
6. **Apply.** `make openproject-structure-apply OPENPROJECT_STRUCTURE_APPROVED=yes` → one `created …` line per
   object, then `applied: N created; now nothing to do`. Run it again → `applied: 0 created; nothing to do`.
7. **Plan after apply.** Exit 0, every line `ok`, the custom fields found in every project and type, `plan: …
   0 blocking, 9 manual` (the boards). `.local/openproject/structure-plan.json` has `facts.custom_fields.task_id`
   = `customField<N>`: the migration reads it.
8. **Accounts.** For `dokulab-worker` and `dokulab-reader`: Administration → Users → the user → set a password,
   activate; log in as the user, create an API token, store it in the secret store (not in `/openproject`; for
   example `/openproject-checks` as `OPENPROJECT_WORKER_TOKEN` and `OPENPROJECT_READER_TOKEN`).
9. **Boards.** Create them (section above); the plan shows them present.
10. **Permission checks.** Below; each line has its expected status. Record the observed results in the task.

### Permission checks with each role's token

Use a scratch work package in `homelab-iac`. The lead creates it (Task, Backlog), assigns it to `dokulab-worker`
and moves it to Implementation; call its id `WP` and its `lockVersion` `LV`. Never put a token on the command
line: give curl the credentials in a config read from a pipe.

```bash
op() {  # op <TOKEN variable name> <method> <path> [json]
  local token="${!1}"
  curl -sS -o /dev/null -w '%{http_code}\n' -X "$2" -K <(printf 'user = "apikey:%s"\n' "$token") \
    -H 'Content-Type: application/json' ${4:+--data "$4"} "$OPENPROJECT_URL/api/v3/$3"
}
```

| Role | Call | Expected |
|---|---|---|
| reader | `op OPENPROJECT_READER_TOKEN GET projects/homelab-iac` | 200 |
| reader | `GET work_packages/WP` | 200 |
| reader | `POST work_packages/WP/activities '{"comment":{"raw":"x"}}'` | 403 |
| reader | `POST projects/homelab-iac/work_packages '{"subject":"x"}'` | 403 or 422 |
| worker | `GET work_packages/WP` | 200 |
| worker | `POST work_packages/WP/activities '{"comment":{"raw":"check"}}'` | 201 |
| worker | `POST projects/homelab-iac/work_packages '{"subject":"worker check"}'` | 201, status Backlog |
| worker | the same with `"_links":{"status":{"href":"/api/v3/statuses/<Done>"}}` | 422 (status not allowed) |
| worker | `PATCH work_packages/WP '{"lockVersion":LV,"_links":{"priority":{"href":"/api/v3/priorities/<High>"}}}'` | 422 `PropertyIsReadOnly` or 403 |
| worker | `PATCH work_packages/WP '{"lockVersion":LV,"subject":"x"}'` | 422 or 403 |
| worker | `PATCH work_packages/WP '{"lockVersion":LV,"_links":{"status":{"href":"/api/v3/statuses/<Review>"}}}'` | 200 |
| worker | then the same to `<Done>` (Review → Done), with the new lockVersion | 422 |
| worker | `PATCH` to Review on a work package **not** assigned to it | 422 |
| worker | `DELETE work_packages/WP` | 403 |
| worker | `POST memberships …`, `POST versions …`, `POST queries '{"name":"x","public":true}'` | 403 or 422 each |
| lead | `PATCH work_packages/WP` Review → Done | 200 |
| lead | `DELETE` the scratch work packages | 204 |

Any other result is a finding: record it in the task. Fix it through `structure.yaml` and the seed (the seed never
changes an existing role: change it by hand in Administration → Roles and permissions, then see `found` in the
next dry run), or keep the operation in the relay (TASK-096).

## Not verified against a live instance

- The seed as a whole. No Ruby or OpenProject ran here; the model calls were read in the v18.0.1 sources:
  `Status.create!` with `category`, `Type.create!` building its default variant, `TypeVariant#enabled_in_new_projects`,
  `ProjectRole#permissions=`, `Workflows::StatusTransition`, `FormConfiguration#custom_field_ids=`.
- Whether a project created after the seed has our types enabled (`enabled_in_new_projects`). The plan reports a
  missing type as manual (Project settings → Work package types).
- The users payload with `status: invited` and an `.invalid` address. The invitation mail cannot be delivered, and
  the administrator activates the account by hand (step 8).
- The saved query body: columns as `_links.columns`, the operator href `>t-`, label values as `/api/v3/labels/<id>`,
  `groupBy`. The form endpoint is the check.
- The board scope string the plan matches (`/projects/<identifier or id>/boards`) and the name of the status
  board template in the UI.
- Every expected status code in the permission table.
