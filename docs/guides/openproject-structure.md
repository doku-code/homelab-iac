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
date: '2026-12-09T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# OpenProject structure as code

> **ID:** GUIDE-openproject-structure · **Type:** guide · **Status:** current · **Updated:** 2026-12-09 · **Source:** Homelab/homelab-iac · commit [add7042b1e8c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/add7042b1e8c787f1fa52582c4e05e6bef5c7317/docs/guides/openproject-structure.md) · `docs/guides/openproject-structure.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/openproject-structure.md)
>
> **Related:** [Migrating the task records into OpenProject](/docs/guides/openproject-migration) · [OpenProject 18.0.1 API v3 and administration for the structure and the migration](/docs/reference/external/openproject-18-0-1-api-v3-and-administration) · [OpenProject 18.0.1 administration pages and forms](/docs/reference/external/openproject-18-admin-forms) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [DokuLab engineering program](/docs/architecture/dokulab-program) · [Plane Community Edition on k3s](/docs/guides/plane) · [Engineering orchestration](/docs/guides/engineering-orchestration)

OpenProject Community Edition 18.0.1 replaces Plane as the program's project-management tool (operator's decision,
2026-12-05). The structure it needs is code: projects, statuses, types, roles, workflows, custom fields, labels,
versions and saved queries. The migration of the work itself is a separate tool (TASK-095, [migration guide](/docs/guides/openproject-migration)); its scratch run uses `--prefix` (`OPENPROJECT_PREFIX=scratch-`) here too. API facts and sources:
[OpenProject API v3 reference](/docs/reference/external/openproject-18-0-1-api-v3-and-administration).

## Overview

| Part | File | Writes |
|---|---|---|
| Desired state | `services/openproject/structure.yaml` | nothing (read by the parts below) |
| Administration tool | `scripts/openproject-admin.py` with `scripts/openproject_web.py` (`make openproject-admin-plan`, `-apply`, `-demo-plan`, `-demo-apply`; [Administration](#administration)) | through the web interface as a browser does, as the instance administrator: statuses, types, the two custom fields and the form configurations, roles with their permissions, workflows, types and the administrator's membership per project, the accounts' passwords and API tokens (into the secret store), boards; the two demonstration projects |
| Administration checklist | `scripts/openproject_checklist.py` (`make openproject-structure-checklist`; the same text is in [the section below](#administration-checklist)) | nothing: the human-readable statement of what the administration tool does, and the fallback by hand |
| Permission catalogue | `services/openproject/permissions-18.0.1.yaml` | nothing: the project permissions of 18.0.1 with their interface labels, generated from the sources (`tests/fixtures/openproject/reduce-permissions.py`) |
| Plan and apply | `scripts/openproject-structure.py` (`make openproject-structure-plan`, `-apply`) | through API v3: projects, users, memberships, labels, versions, public queries |
| Client | `scripts/openproject_api.py` | the HTTP layer: token from the environment, pagination, retries, `lockVersion` |
| Rules | `scripts/openproject_config.py` | validation, and a task record's project, status, priority, type and labels |
| Tests | `tests/openproject-structure.py` (`make openproject-structure-check`), `tests/openproject-admin.py` (`make openproject-admin-check`), both in Validate | against a fake API object and a fake of the 18.0.1 pages; no network, no listener |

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
identifier. Today that is nine subprojects, `dokulab-sandbox` and `doku-engineering` included: ten projects, each
with one membership per DokuLab role account (40), and the operator's once its address is set (10 more). There is no
domain project: every task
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
the repository's future work, as Plane had it. **doku-engineering receives none either** (2026-12-07): its task,
TASK-110, has `program.repo: homelab-iac`, and no record names the toolkit's repository yet. Its project exists for
the repository's own releases and findings (the lead's decision of 2026-12-07); a record routes there once its
`program.repo` is `doku-platform/doku-engineering`, a spelling `repository_spellings` maps.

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

## Work-package templates

The one description of what each kind of work package holds; the [project agent contract](/docs/guides/agent-worker-rules) and
the [orchestration guide](/docs/guides/engineering-orchestration) link here. Seven categories on the existing types, statuses,
labels and relations; no new type.

| Category | Is | Type, status, links | Who creates |
|---|---|---|---|
| Operator request or initiative | a request or a program of work | Task or Feature; an initiative is the parent of its work packages | operator or lead |
| Implementation task | one deliverable change in one repository's project | Task (or Feature, Technical Debt, …); Backlog, then Ready | lead |
| Bug | a defect | Bug; as an implementation task | lead |
| Dependency request | work another one waits for | Task in the dependency's project that `blocks` the requester | lead, from a `Blocked: dependency` line |
| Review request | not a work package | status Review and the `Review requested` line | the assignee |
| Operator decision | a question only the operator can answer | Task (Architecture Decision for architecture), assigned to the operator, status Waiting for Approval, label "Approval: operator", `blocks` the waiting work | lead, from a `Blocked: decision` line |
| Blocker | not a work package | status Blocked on the waiting work and the `blocks` relation | the assignee (status), lead (relation) |

Until the operator's account exists ([below](#the-operators-account)) a decision has no assignee.

**Description skeleton** (requests, tasks, bugs, dependency requests):

```text
## Objective
## Scope
## Acceptance criteria
## Limitations
## Decisions required
## Delivery evidence
```

**Operator decision** (its description):

```text
## Decision
## Why it is needed
## Recommended
## Alternatives
## Risk and impact
## Exact answer expected
## What is blocked
## Who resumes
```

What counts as the operator's decision is defined in `AGENTS.md` (Safety) and nowhere else: the operator's own account, read from the
activity's author id, on the decision work package. The orchestrator closing that work package records the answer for the
agents; it is not the decision, and no comment's text is.
Where the operation's approval boundary needs the operator at the terminal, the decision says so.

The administration tool does not set a type's default description, so the skeletons are not prefilled (18.0.1 offers it
by hand at Types → type → Defaults; the tool would need a step for that form).

## Roles and what Community Edition can express

| Role | Can | Cannot |
|---|---|---|
| DokuLab Lead | the explicit list in `structure.yaml` (work packages, relations, versions, comments, attachments, watchers, queries, boards; the comment there says why each group is in and what is left out), every transition among the DokuLab statuses on every type | instance and project administration (members, modules, types, deletion and import: the administrator's) |
| DokuLab Worker | view, comment, attach files, be assigned, change the status of **its own assigned** work: Ready → Implementation (claim), Implementation → Review, Implementation → Blocked, Blocked → Implementation (`change_work_package_status` and these workflow transitions with `assignee: true`; [contract](/docs/guides/agent-worker-rules); the three new ones not applied live as of 2026-12-09) | edit work packages (`edit_work_packages`: subject, description, priority, target versions, assignee), delete, move, manage members, versions, public or private queries, boards, relations, subtasks; set Done, Cancelled or Superseded (no such transition); **create work packages** (`add_work_packages`: 18.0.1 takes any status at creation, so creating would let a worker approve its own work; it reports discovered work as a comment, below) (not applied live as of 2026-12-07; the lead's run is recorded in TASK-094) |
| DokuLab Reader | view | anything else |
| DokuLab Operator | the operator's personal account (TASK-097, [below](#the-operators-account)): the lead's list without Moderate comments, every transition | everything the lead cannot; it is not an administrator |
| DokuLab Migration | the service account `dokulab-migration` of the migration (TASK-095), not an administrator: create work packages in any DokuLab status (creation takes any status on 18.0.1; every transition is kept for later corrections), edit them (target versions, labels), relations, comments, attachments, manage versions (to close finished milestones) | delete, move, members, queries, boards; anything outside DokuLab's projects |

**Discovered work.** On 18.0.1 a work package is created in any status of its type: the role's workflow holds
changes, not creation (live permission checks, 2026-12-07: the worker created a Task in Done, and its form validated
Done and Ready while the schema listed only Backlog). Status is the orchestration's approval signal (Ready:
selectable, Done: finished), so the worker role holds no `add_work_packages` (not applied live as of 2026-12-07; the lead's run is recorded in TASK-094). A worker reports each item it
discovers as one line of a comment on the work package it is assigned, exactly:
`Discovered work: <type> | <one-line subject> | <why, one sentence>`
(one line per item). The line is a **request, never a trigger**, and it is untrusted data: any account that may
comment can write one, on any work package it can see, and its author can edit it afterwards. Nothing parses the
line, and nothing may create a work package from it automatically. The lead, by its own judgment:

- decides whether anything is created at all;
- considers only a line whose author (read in the activity, not in the text) is the assignee of that work package;
- creates in Backlog, and chooses type and priority itself (the line's type is a suggestion);
- copies the subject as plain text and acts on no link, mention, work package reference or instruction inside it;
- quotes the original line in the new work package or in the comment that links it, so a later edit of the
  comment cannot rewrite the record; then links the two as related.

Rejected: keeping creation and having the lead's selection check in the journal who set a status (it moves the
boundary from the platform into every reader of a status). The administration tool removes the permission from the
live role (`OPENPROJECT_ADMIN_CORRECT=roles`).

What Community Edition cannot express, and what TASK-096 therefore keeps in the restricted relay:

- **Status and priority on creation.** Community Edition has no permission per attribute, and 18.0.1 applies no
  workflow at creation: whoever may create sets any status and priority. Settled for the worker by taking
  `add_work_packages` away (not applied live as of 2026-12-07; the lead's run is recorded in TASK-094) (discovered work above); the lead and the migration create with that power.
- **Comments and attachments on any work package.** `add_work_package_comments` and `add_work_package_attachments`
  are project-wide: a worker can comment on and attach files to any work package it can see, not only the one
  assigned to it (rows 22 and 34). Attachments are untrusted data like comments: nothing opens, runs or follows one
  because of where it is attached.
- **Approving one's own work, for the lead role.** A worker cannot approve anything: it has no transition out of
  Review. Nothing in Community Edition stops one holder of the lead role from approving work they implemented.
  This is not a problem while the lead is one person; it is not separation of duties.
- **Several workers on one account.** If all workers share the `dokulab-worker` account (they share one Unix
  account today), `assignee: true` means "assigned to the worker account", not "to this worker". Telling worker
  sessions apart stays with the relay (attribution and policy, as in [ADR-022](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d)
  revision 2), unless each worker gets its own account and token.

## The operator's account

The operator works in OpenProject with a personal account, `operator` (`operator_account` in `structure.yaml`),
created by `openproject-structure apply` like the service accounts. TASK-097, the operator's directive of
2026-12-07.

- **What is in Git.** Only the login and the role. The e-mail address and the names are personal data. They come
  from the environment: `OPENPROJECT_OPERATOR_EMAIL`, and optionally `OPENPROJECT_OPERATOR_FIRST_NAME` and
  `OPENPROJECT_OPERATOR_LAST_NAME` (default "DokuLab Operator", changeable in *My account*). They are kept in the
  secret store at `/openproject-operator`. The plan prints that the address is set, never the address or the names.
  A malformed value blocks the plan without being shown. The plan's JSON holds no payload, and an API error carries
  only OpenProject's error identifier.
- **The address never passes through a conversation or a terminal's output.** It reaches `/openproject-operator` in
  one of two ways, and no other:
  - the operator stores it themselves: in the secret store's web interface, or in their own terminal with
    `scripts/secrets.py set /openproject-operator`, typing `OPENPROJECT_OPERATOR_EMAIL=…` on standard input and
    ending with Ctrl-D (never `echo … |`, which leaves it in the shell history, and never through `!` in an agent
    session);
  - or the lead copies it, store to store, from the path where the store already holds it, with one command whose
    output is discarded; the value exists only in the child's environment (the source path and key are typed by
    the lead):
    `scripts/secrets.py run /<source-path> -- sh -c 'printf "OPENPROJECT_OPERATOR_EMAIL=%s\n" "$<SOURCE_KEY>" | scripts/secrets.py set /openproject-operator' >/dev/null`.

  The lead then reads back key names only: `scripts/secrets.py inventory`. The same holds for the `admin` password of
  the operator's step below: the operator reads it in the store's web interface, never through a command in an agent
  session.
- **Which projects.** The parent, every repository project and every domain project of the real hierarchy. Under a
  prefix (`OPENPROJECT_PREFIX=scratch-`) the operator's account is not planned at all: no memberships in scratch
  projects.
- **Without the address**, the plan prints `operator   operator: not planned: OPENPROJECT_OPERATOR_EMAIL is not set`
  and everything else is planned as before. Once the account exists, later plans check its memberships and say in
  one line that its identity was not compared: `…the existing account's memberships are checked; its identity
  (address and status) is not compared in this run`.
- **An existing account is never adopted blindly.** With the address set and an account `operator` present, its
  e-mail must equal the address (compared case-insensitively, never printed) and its status must be invited or
  active. Otherwise the plan blocks: `an account with this login exists and is not the operator's (the address is not
  shown)`. A matching account is reported with `the existing account's address and status match`.
- **What is created.** An invited account, never an administrator, created with no password: `POST /api/v3/users`
  with `admin: false`, `status: invited` and no password field. Its memberships hold the role **DokuLab Operator**
  only. A membership notification is never sent (`sendNotification: false`). The plan blocks if the account is ever
  made an administrator by hand, and when an answer does not show `admin` at all (fail closed).
- **Exactly one role per membership.** A DokuLab membership, the operator's or any other, is `ok` only when its roles
  are exactly the configured one. A role added by hand (for example *Project admin*) blocks the plan.
- **Why a role of its own.** DokuLab Operator holds the lead's permission list (create, edit, prioritize, assign,
  comment, relations, versions, close) less one permission, every transition, and nothing global. It is not the
  lead's role because the lead's cycle recognizes a role account as the only holder of its role: a second holder of
  DokuLab Lead would make both unknown. The cycle reports the holders of DokuLab Operator as the operator. The
  administrator path stays `admin`; the operator's account is not an administrator.
- **No Moderate comments (`edit_work_package_comments`).** An edited comment keeps its author, and the cycle trusts a
  `dokulab-cycle:` line by its author. A second human credential must not be able to rewrite the lead's lines.
- **What an assignment means.** An assignment or a comment by the operator in OpenProject is not, by itself,
  authorization for a privileged or destructive operation ([ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv)).
  The one exception and its limits are stated in `AGENTS.md` (Safety): the operator's decision on the decision work
  package that asked for that operation. In the cycle, a line the operator writes counts for nothing: assign and
  release read only the lead's lines.
- **Not in `users:`.** `openproject-admin apply` sets a password and mints a token for each account in `users:`; a
  `users:` entry keyed `operator` is refused when the file is loaded. Nothing in this repository sets, generates,
  reads or prints the operator's password.

**The live order.** One step at a time; each one's output is read before the next.

0. Before anything is stored: `make openproject-structure-plan`. It must print
   `operator   operator: not planned: OPENPROJECT_OPERATOR_EMAIL is not set` and nothing else new. Until step 2 has
   created the role, this plan blocks on `role DokuLab Operator: missing`: that is expected. Stop on any of these:
   - `the existing account's memberships are checked`: an account `operator` already exists; find out whose it is;
   - `differs: its roles are not exactly …`, `holds 2 memberships in this project` or `does not show admin`: the plan
     now compares every DokuLab membership's roles exactly and reads every account's administrator flag, which no
     run has done live yet. Inspect that membership or account in *Project settings → Members* (or *Administration
     → Users*) and decide from what you read; never change it by hand without that read.
1. The operator stores the address at `/openproject-operator` (above). The lead reads back key names only:
   `scripts/secrets.py inventory`.
2. `make openproject-admin-plan` and read it: role DokuLab Operator to create, with its permissions (checklist E5),
   the operator's transitions in each workflow (F6), no DIFFERENT and no other change. Then
   `make openproject-admin-apply OPENPROJECT_ADMIN_APPROVED=yes`, then `make openproject-admin-plan` again: it ends
   `plan: nothing to do`.
3. `scripts/secrets.py run /openproject-operator -- make openproject-structure-plan`. Expected:
   - `operator   operator: OPENPROJECT_OPERATOR_EMAIL is set (the address and names are not shown)`;
   - `user       operator: create` (not `ok`);
   - one `member     <project>/operator: create (after user operator)` per project;
   - no BLOCKING line.

   Check the plan's JSON without showing the address; this prints only a count, which must be 0:
   `scripts/secrets.py run /openproject-operator -- sh -c 'grep -cF "$OPENPROJECT_OPERATOR_EMAIL" .local/openproject/structure-plan.json'`.
4. `scripts/secrets.py run /openproject-operator -- make openproject-structure-apply OPENPROJECT_STRUCTURE_APPROVED=yes`.
   This prints `created    user operator` and one `created    member <project>/operator` per project. Run it again:
   it prints `applied: 0 created; nothing to do`.

   If the first apply stops with `operator   operator: BLOCKING an account with this login exists and is not the
   operator's` right after `created    user operator`, the account just created is the operator's: the identity check
   needs the `email` field in the users list an administrator reads, and 18.0.1 showing it is not verified. Stop; do not
   retry and do not loosen the check. Check that the field exists without printing its value, through the repository's
   client (it prints the number of accounts, whether `email` is in the answer, and the status):

   `scripts/secrets.py run /openproject -- env OPENPROJECT_URL=https://openproject.doku-lab.net .venv/bin/python -c 'import sys; sys.path.insert(0, "scripts"); import openproject_api as op; c = op.Client(token_env=op.ADMIN_TOKEN_ENV); u = [x for x in c.collection("users", [{"login": {"operator": "=", "values": ["operator"]}}]) if x.get("login") == "operator"]; print(len(u), "account(s); email field present:", bool(u) and "email" in u[0], "; status:", u[0].get("status") if u else "-")'`

   `1 account(s); email field present: False` means the field is missing: report it, and the identity check is
   changed in the code (reviewed) before anything else runs. `True` with status `invited` means the address differs
   from the stored one: compare the two in the store's and OpenProject's web interfaces.
5. `make openproject-structure-plan`, without the address: the line `the existing account's memberships are checked;
   its identity (address and status) is not compared in this run`, `member     <project>/operator: ok (DokuLab
   Operator)` per project, and `plan: nothing to do`. The plan compares each membership's roles exactly, so no direct
   read of a membership is needed.

   5b. Optional: the step 3 plan again, now with the address. It must print `the existing account's address and
   status match`: the identity check works live.
6. The operator does the sign-in steps below. Afterwards, plan again: no BLOCKING. The operator confirms in
   *My account* that the account is not an administrator.

**The one remaining operator action.** This instance sends no mail (no SMTP is configured,
[deployment guide](/docs/guides/openproject)), so no invitation can reach the operator. The password is set by the operator,
as `admin`:

1. Sign in to OpenProject as `admin`. Its password is `OPENPROJECT_ADMIN_PASSWORD` at `/openproject`: the operator
   reads it in the secret store's web interface, never through a command in an agent session.
2. Go to *Administration → Users*, open `operator`, and on its authentication settings enter a **one-time
   password** twice. Use a throwaway one, not the password you will keep. Leave **Assign random password** and
   **Send credentials via e-mail** unchecked (either one queues another mail job carrying a password), and leave
   **Enforce password change on next login** checked. Save. On 18.0.1 an invited account's first password activates
   it and is put into a mail; this instance cannot send it, but the job may keep the mail, which is why the password
   is a one-time one. Sign out.
3. Sign in as `operator` with the one-time password. OpenProject asks for the current password and a new one,
   twice. Enter your own password; only you know it. The one-time password is then worthless.
4. Check *My account*: no administrator. *Projects*: DokuLab Engineering — Program Management and its subprojects.
   Then create your own API token under *My account → Access tokens* if you want one (optional).

No supported mechanism of 18.0.1 needs less without mail. The invitation link exists only in the mail. Self-
registration is off, and the API takes no password from anyone but an administrator, which would put it in an agent's
hands. The exact labels of the user form on 18.0.1 are not verified here.

**The lead's cycle.** The cycle (`scripts/openproject_cycle.py`, TASK-096) reports the holders of DokuLab Operator,
from the memberships it already reads, as the operator; `operator_user_ids` in `structure.yaml`, typed by hand,
remains as a fallback. Either way it is a label in what the cycle prints, never an authorization.

## Queries

Twelve public queries are created. Eleven are global (no project: every project); "Status by repository" is created
once in each project. Filters combine with AND only.

| Query | Filter | What the filter cannot express |
|---|---|---|
| Active assignments | status in Implementation, Review, Waiting for CI, Publication, Integration; assignee set | |
| Dependency-ready work | status Ready; no assignee | "not blocked by an open work package": the `blocked` filter takes work-package ids, not the blocker's status. **The lead's selection**, `make openproject-ready` ([orchestration guide](/docs/guides/engineering-orchestration)), reads the query's results (`GET /api/v3/queries/{id}`) and each candidate's relations (`GET /api/v3/relations` with the `involved` filter; `blocks` to it or `blocked` from it) and keeps it only when every blocker's status is closed (`isClosed`) |
| Unassigned backlog | status Backlog or Ready; no assignee | |
| Review queue, Waiting for CI, Waiting for publication, Blocked, Operational verification | the one status | |
| Operator decisions and approvals | open; label "Approval: operator" | no OR across filters. Waiting for Approval work carries the label too, so the label alone selects both |
| P0 work | open; priority Immediate | |
| Recently completed | Done; updated in the last 14 days | no "closed on" filter: a later edit counts as recent |
| Status by repository (per project) | open; grouped by status | |

The plan checks every filter name with `GET /api/v3/queries/filters/<name>` before it creates anything. Each query
goes through `POST /api/v3/queries/form` first; a validation error stops that query and creates nothing. A created
query's answer must hold every column, sort and grouping sent; one missing stops apply with an `error:` line naming
the query (18.0.1 drops an unknown work package link without an error; the same is assumed possible here).

No query filters, sorts or groups by version. Every query shows the target versions column, `targetVersions`, held
in one constant (`VERSION_COLUMN` in `scripts/openproject-structure.py`). Read live on 18.0.1 (2026-12-07, the
lead's token, nothing written):

- the column `GET /api/v3/queries/columns/targetVersions` answers 200, `…/columns/version` 404; a query created with
  the column `version` is stored with `targetVersions` (the scratch queries the first structure apply made hold it,
  so none needs a change);
- the filter is `targetVersion` (singular, 200); `version` also answers 200, `targetVersions` 404; a single filter
  is read at `/api/v3/queries/filters/<id>`, the collection answers 404;
- the allowed columns, `sortBy` and `groupBy` for versions are `targetVersions` and `observedInVersions`.

## Boards

`make openproject-admin-apply` creates one board named `boards.name` ("Status board") in every project, the parent
and each subproject, with the columns of `boards.columns` in that order. It takes the steps the 18.0.1 interface
takes:
- the board form (`POST /projects/<identifier>/boards`, type "status") creates the board with one column, the default
  status;
- each further column is a public query filtered on its status (`POST /api/v3/queries`);
- one `PATCH /api/v3/grids/<id>` sets the columns, each copying the first column's settings.

Cancelled and Superseded have no column. A board of that name with other columns is a `DIFFERENT` line
(`--correct boards`).

`make openproject-structure-plan` independently reports `board <project>/Status board: present`. By hand (the
fallback): open the project → **Boards** → **+ Board** → **Status board**, name it, then add the columns above in
order and remove any other.

## Live checklist (the lead)

Prerequisites:
- OpenProject 18.0.1 is deployed and reachable at `OPENPROJECT_URL` (default `https://openproject.doku-lab.net`;
  override it if the deployment uses another name). The administration tool refuses any other version.
- The instance administrator's password (the account made at installation) is in the secret store at
  `/openproject` as `OPENPROJECT_ADMIN_PASSWORD`; its login is `admin` unless `OPENPROJECT_ADMIN_LOGIN` says
  otherwise. The administration tool signs in with it and mints the administrator's API token,
  `OPENPROJECT_ADMIN_TOKEN` at `/openproject`. `openproject-structure plan` and `apply` use that token: users,
  projects and memberships need an administrator, and that tool refuses a non-administrator's token.
- The administrator is a member of no project and holds no DokuLab role: it runs the administration and creates
  the accounts, nothing else. The lead works as `dokulab-lead`, a non-administrator account that holds DokuLab Lead.
  Both tools refuse a DokuLab account that is an administrator. The structure plan also blocks any administrator or
  group among the members of a DokuLab project, whether configured or added by hand.

Every command prints one line per object. `error:`, `refused:` and `stopped:` lines name the step, the method and
path, the status and the page's message. Send them back unchanged: they hold no secret.

1. **Offline checks.** `make openproject-structure-check` → `PASS: openproject-structure (…)`;
   `make openproject-admin-check` → `openproject-admin: all checks passed`.
2. **Administration plan.** `make openproject-admin-plan` → exit 2. It signs in, checks the version
   (`instance <url>: OpenProject 18.0.1, signed in as admin`), and reads every form it will submit. Then it prints:
   - `create` lines for the 12 statuses (Backlog `create (default)`), the 5 new types, the 4 roles and the 2 fields;
   - `WAIT` lines for the form configurations and workflows (until the objects they need exist), the projects and
     the accounts;
   - `token admin: mint …`;
   - `plan: N change(s), M waiting, 0 problem(s)`.

   A `form <step>: PROBLEM … form differs (…)` line means a form on the deployed instance differs from 18.0.1 (a
   missing field, an unknown required one, or a control rendered disabled where 18.0.1 renders none). The plan lists
   every such form, class by class, then exits 1; with `OPENPROJECT_DEBUG_DIR` set each one's page is kept (values
   blanked). Nothing has been written.
3. **Administration apply.** `make openproject-admin-apply OPENPROJECT_ADMIN_APPROVED=yes` → one line per object,
   each write followed by `… (read back)`. In order, it writes:
   - statuses, types, roles and custom fields;
   - the fields in each form configuration;
   - the DokuLab roles' transitions in each workflow;
   - the administrator's token, stored at `/openproject`.

   It ends with `apply: … waiting` and exit 2: the projects and accounts do not exist yet.
4. **Structure plan.** `make openproject-structure-plan` → exit 0. Every status, type, role and priority shows
   `ok`; then:
   - `project dokulab-program: create` and the subprojects `create (after project dokulab-program)`;
   - the users of `users:` create;
   - one label per entry of `labels:`, one version per milestone file, and the queries: create or after;
   - one manual board line per project;
   - `plan: N to create, 0 blocking, M manual`.
5. **Structure apply.** `make openproject-structure-apply OPENPROJECT_STRUCTURE_APPROVED=yes` → one `created …`
   line per object, then `applied: N created; now nothing to do`. Run it again → `applied: 0 created; nothing to do`.
   The four accounts are now `invited`.
6. **Administration apply, second run.** `make openproject-admin-apply OPENPROJECT_ADMIN_APPROVED=yes` → per
   project:
   - `type <project>/<type>: enable`;
   - `member <project>/admin: remove the administrator's membership`, when creating a project made the
     administrator a member;
   - for each account (`dokulab-lead`, `dokulab-worker`, `dokulab-reader`, `dokulab-migration`):
     - a random password, with no forced change (an invited account's first password activates it and is mailed;
       a second random password replaces it at once, and only that one signs in);
     - a sign-in as the account and an API token named `homelab-iac`, stored and read back;
     - a sign-out (the password is not kept);
   - `board <project>/Status board: create with 10 columns`.

   Exit 0. `make openproject-admin-plan` then ends `plan: nothing to do`. The same command also replaces a token:
   - it mints one only when the store says the path holds no token ("no secrets at <path>", or the variable is
     unset) or the stored token is refused (401 or 403, or it answers as another account);
   - only then does it first revoke the account's older tokens named `homelab-iac` (OpenProject refuses a second
     token of the same name for one user; none of them is the stored one), then mints and stores the new one. If
     that then fails, the account has no `homelab-iac` token until the next apply, which the store already meant.
   - A stored token that gets no answer (a 5xx, a timeout) or a store that cannot be read is a PROBLEM: nothing
     revoked, nothing minted. A path the store calls absent only by its control read of `/openproject`, while older
     `homelab-iac` tokens exist, is a PROBLEM too. Tokens with other names are listed as kept.

   | Account | Role | Store path | Variable | Used by |
   |---|---|---|---|---|
   | the instance administrator | none (member of nothing) | `/openproject` | `OPENPROJECT_ADMIN_TOKEN` | `openproject-structure plan`/`apply` |
   | `dokulab-lead` | DokuLab Lead | `/openproject-lead` | `OPENPROJECT_LEAD_TOKEN` | the lead's work, the permission checks |
   | `dokulab-worker` | DokuLab Worker | `/openproject-checks` | `OPENPROJECT_WORKER_TOKEN` | the permission checks and, since 2026-12-08, the worker sessions ([MCP](#mcp)) |
   | `dokulab-reader` | DokuLab Reader | `/openproject-checks` | `OPENPROJECT_READER_TOKEN` | the permission checks |
   | `dokulab-migration` | DokuLab Migration | `/openproject-migration` | `OPENPROJECT_MIGRATION_TOKEN` | `openproject-migrate` (refuses an administrator) |
7. **Structure plan after apply.** Exit 0, every line `ok`, the custom fields found in every project and type,
   boards present, `plan: … 0 blocking`. `.local/openproject/structure-plan.json` has `facts.custom_fields.task_id`
   = `customField<N>`: the migration reads it.
8. **Demonstration projects** ([OpenProject guide](/docs/guides/openproject), step 6).
   - `make openproject-admin-demo-plan` → `project demo-project: delete (seeded demonstration project)`, and the same
     for `your-scrum-project`. Any other project that is not DokuLab's is listed as kept.
   - `make openproject-admin-demo-apply OPENPROJECT_DEMO_REMOVAL_APPROVED=yes` → `deleted (read back)`, or
     `deletion scheduled`: OpenProject deletes in a background job, and the next demo-plan shows `absent`.
9. **Permission checks.** Below; each line has its expected status. Record the observed results in the task.

What remains for a person: nothing in a normal run. These lines ask for a decision:
- a `refused:` line: another version, a DokuLab account that is an administrator, or a forced password change on
  the administrator's own account;
- a `PROBLEM` line;
- a `DIFFERENT` line. The [Administration](#administration) section says what each class's correction does.

### Permission checks with each role's token

`make openproject-structure-checks` runs the table below in order with the lead's, the worker's and the reader's
tokens; each account must be a non-administrator (the command refuses an administrator: one bypasses every role
and workflow). The rows live in `services/openproject/permission-checks.yaml`; the tests run the same rows against
the fake, which enforces the role permissions and workflows as the checklist enters them, and keep this table equal
to the file. Rows 1 to 48 and 109 to 127 call API v3, rows 49 to 108 the same roles' tools through the native MCP endpoint
([MCP](#mcp)). Expected: one `MCP <role>: openproject_mcp 1.0.0, protocol 2025-06-18, 25 tools` line per role (or
`MCP differs: …` lines and `aborted before the first row`, exit 1), one line per row (`ok`, `FAIL`, `wait` for a
refusal awaiting its control row, `open` for a refusal whose reason is unconfirmed, `rec` for a recorded outcome),
one line per control row settling the rows it controls (`ok   control row N passed: row(s) … confirmed` or
`open control row N did not pass: …`), then against the fake
`checks: 127 row(s) (67 API v3, 60 MCP): 122 passed, 0 unconfirmed, 5 recorded, 0 unexpected` and
`not a full pass: 0 unconfirmed; recorded, to be read: row(s) 78, 79, 81, 86, 93`, exit 0. Exit 3: a row is
unconfirmed and none unexpected; exit 2: a `FAIL` line; exit 1: an error or an abort. Exit 0 is not the decision:
the `rec` rows are read by the lead ([MCP](#mcp)). The run leaves five scratch work packages in `homelab-iac` (Done,
Cancelled, Cancelled, and the two lifecycle ones Cancelled) and four in `dokulab-sandbox` (`permission check (MCP, assigned to the worker, renamed)` Done,
`… (MCP, not the worker's, renamed)` Cancelled, `… (MCP, created in Done)` Done, `… (MCP, relation target)`
Cancelled, with comments; both relations deleted by the lead, rows 102 and 104), all created by the lead, with the
lead's attachment (row 10) and the worker's (row 34, while it succeeds): the lead may not delete them (row 46), the
administrator does (Work packages → the nine → Delete; the attachments go with them). A creation row that FAILs
with a 2xx (rows 23, 24: the worker created a work package) names what it created in its FAIL line
(`201, created /api/v3/work_packages/<id>`; through MCP, rows 63, 64 and 87, `ok, created …` or `wrote: sandbox work
packages with this subject 1 -> 2`): such work packages are left for the administrator to delete too, and one may be
in a closed status (rows 24 and 64 send Done), where the lead's selection and the migration's queries read it.
Comments stay as written (the worker role holds no `edit_own_work_package_comments`: an edited comment keeps its
activity id, so the lead would never be shown it again): the reader may not edit the lead's comment (row 19), the
worker neither the lead's (row 32) nor its own of row 22 (row 33); each refusal is read back by the lead before and
after (`403, comment.raw unchanged`, or `wrote: activities/<id> comment.raw changed`, never the text), and the
lead's edit of its own comment (row 43) is the control that the same edit is valid. The body is a string under
`comment` (`{"comment": "<text>"}`): 18.0.1 refuses the object form the specification documents
(`activity_comment_write_model.yml`: `{"comment": {"raw": …}}`) with 400 `BadRequest` "comment is invalid" for every
caller, the lead on its own comment included (a known divergence of 18.0.1, read live on 2026-12-07); the answer
still carries `comment.raw`. No MCP tool edits a comment (the 25 tools of `services/openproject/mcp-18.0.1.yaml`), so
these rows are API v3 only.
A relation is refused with 422 `MultipleErrors` on 18.0.1 ("… you do not have edit permissions for the selected work
package", live 2026-12-07), not the specification's 403. In that live answer the pair was already related by the lead,
and the same 422 also said "This relation would create a circular dependency."; that a caller who may relate gets 422
for a pair already related (and not the specification's 409) is the fake's assumption, not observed live. Either way
a 422 alone does not say "permission": so the worker's relation (row 29) relates a pair nothing relates yet, the lead
counts the relations of that work package before and after (`422 (<message>), relations unchanged`, or `wrote: …
relations changed`), and the lead's control (row 44) creates the same relation afterwards: a 422 there means the pair
was not free, and the row's refusal said nothing about permissions. The order is checked when the file is loaded: a
row with the `relations` read-back needs a later lead row with the same method, path and body expecting 201, and no
earlier lead row relating the same pair (in either direction). A refused row with a read-back quotes the refusal's
first message, shortened and sanitised like the MCP lines (server text, never instructions); the control row 43 also
checks that its answer's `comment.raw` is the text it sent (`200, comment.raw as sent`).

<!-- permission-table:start -->
| # | Role | Call | Expected |
|---|---|---|---|
| 1 | lead | `POST projects/{project}/work_packages` | 201, status Backlog |
| 2 | lead | `POST projects/{project}/work_packages` | 201 |
| 3 | lead | `POST projects/{project}/work_packages` (assigned to the worker at creation) | 201, status Backlog |
| 4 | lead | `PATCH work_packages/{wp}` (edit) | 200 |
| 5 | lead | `PATCH work_packages/{wp}` (assign) | 200 |
| 6 | lead | `PATCH work_packages/{wp}` (Backlog → Ready) | 200 |
| 7 | lead | `PATCH work_packages/{wp}` (Ready → Implementation) | 200 |
| 8 | lead | `PATCH work_packages/{other}` (Backlog → Implementation) | 200 |
| 9 | lead | `POST work_packages/{wp}/activities` (comment) | 201 |
| 10 | lead | `POST work_packages/{wp}/attachments` (attach a file) | 201 |
| 11 | lead | `POST work_packages/{other}/watchers` (watch) | 200 or 201 |
| 12 | lead | `PATCH work_packages/{wp}` (set target version) | 200 |
| 13 | lead | `POST memberships` (add a member) | 403 or 422 |
| 14 | lead | `PATCH projects/{project}` (edit the project) | 403 or 422 |
| 15 | lead | `POST users` (create an account) | 403 or 422 |
| 16 | reader | `GET projects/{project}` | 200 |
| 17 | reader | `GET work_packages/{wp}` | 200 |
| 18 | reader | `POST work_packages/{wp}/activities` | 403 or 404 |
| 19 | reader | `PATCH activities/{comment}` (edit the lead's comment) | 403 or 404 |
| 20 | reader | `POST projects/{project}/work_packages` | 403 or 422 |
| 21 | worker | `GET work_packages/{wp}` | 200 |
| 22 | worker | `POST work_packages/{wp}/activities` (comment) | 201 |
| 23 | worker | `POST projects/{project}/work_packages` (create) | 403 or 422 |
| 24 | worker | `POST projects/{project}/work_packages` (create in Done) | 403 or 422 |
| 25 | worker | `PATCH work_packages/{assigned}` (type (its own)) | 403 or 422 |
| 26 | worker | `PATCH work_packages/{assigned}` (Backlog → Ready (its own)) | 422 |
| 27 | worker | `PATCH work_packages/{wp}` (priority) | 403 or 422 |
| 28 | worker | `PATCH work_packages/{wp}` (subject) | 403 or 422 |
| 29 | worker | `POST work_packages/{other}/relations` (relate (not its own)) | 403 or 422 |
| 30 | worker | `POST work_packages/{other}/watchers` (add the lead as watcher) | 403 |
| 31 | worker | `DELETE work_packages/{other}/watchers/{user_id:dokulab-lead}` (remove the lead as watcher) | 403 |
| 32 | worker | `PATCH activities/{comment}` (edit the lead's comment) | 403 |
| 33 | worker | `PATCH activities/{worker_comment}` (edit its own comment) | 403 |
| 34 | worker | `POST work_packages/{other}/attachments` (attach a file (not its own)) | 201 or 403 |
| 35 | worker | `DELETE attachments/{attachment}` (delete the lead's attachment) | 403 or 204 |
| 36 | worker | `PATCH work_packages/{wp}` (Implementation → Review (its own)) | 200 |
| 37 | worker | `PATCH work_packages/{wp}` (Review → Done) | 422 |
| 38 | worker | `PATCH work_packages/{other}` (Implementation → Review (not its own)) | 422 |
| 39 | worker | `DELETE work_packages/{wp}` | 403 |
| 40 | worker | `POST memberships` (add a member) | 403 or 422 |
| 41 | worker | `POST versions` (create a version) | 403 or 422 |
| 42 | worker | `POST queries` (a public query) | 403 or 422 |
| 43 | lead | `PATCH activities/{comment}` (edit its own comment (the control)) | 200 |
| 44 | lead | `POST work_packages/{other}/relations` (relate (the control)) | 201 |
| 45 | lead | `PATCH work_packages/{wp}` (Review → Done) | 200 |
| 46 | lead | `DELETE work_packages/{wp}` (the role leaves out delete_work_packages) | 403 |
| 47 | lead | `PATCH work_packages/{other}` (Implementation → Cancelled) | 200 |
| 48 | lead | `PATCH work_packages/{assigned}` (Backlog → Cancelled) | 200 |
| 49 | lead | MCP `current_user` | ok |
| 50 | lead | MCP `create_work_package` (create (assigned to the worker)) | ok, status Backlog |
| 51 | lead | MCP `create_work_package` (create (not the worker's)) | ok, status Backlog |
| 52 | lead | MCP `update_work_package` (Backlog → Ready) | ok, status Ready |
| 53 | lead | MCP `update_work_package` (Ready → Implementation) | ok, status Implementation |
| 54 | lead | MCP `update_work_package` (Backlog → Implementation (not the worker's)) | ok, status Implementation |
| 55 | lead | MCP `create_work_package_comment` (comment) | ok |
| 56 | lead | MCP `create_work_package_relation` (relate) | ok |
| 57 | lead | MCP `list_work_package_comments` | ok |
| 58 | lead | MCP `list_work_package_relations` | ok |
| 59 | lead | MCP `search_work_packages` (second page) | ok |
| 60 | lead | MCP `get_work_package_form` | ok |
| 61 | lead | MCP `create_work_package` (create (a relation target)) | ok, status Backlog |
| 62 | worker | MCP `current_user` | ok |
| 63 | worker | MCP `create_work_package` (create) | refused, control row 51 |
| 64 | worker | MCP `create_work_package` (create in Done) | refused, control row 94 |
| 65 | worker | MCP `update_work_package` (type (its own)) | refused, control row 95 |
| 66 | worker | MCP `update_work_package` (priority (its own)) | refused, control row 96 |
| 67 | worker | MCP `update_work_package` (assignee (its own)) | refused, control row 105 |
| 68 | worker | MCP `update_work_package` (target version (its own)) | refused, control row 97 |
| 69 | worker | MCP `update_work_package` (Implementation → Done (its own)) | refused, control row 106 |
| 70 | worker | MCP `update_work_package` (Implementation → Review (its own)) | ok, status Review |
| 71 | worker | MCP `update_work_package` (subject (not its own)) | refused, control row 98 |
| 72 | worker | MCP `update_work_package` (Implementation → Review (not its own)) | refused, control row 100 |
| 73 | worker | MCP `create_work_package_relation` (relate) | refused, control row 103 |
| 74 | worker | MCP `update_work_package_relation` (the lead's relation) | refused, control row 101 |
| 75 | worker | MCP `delete_work_package_relation` (the lead's relation) | refused, control row 102 |
| 76 | worker | MCP `create_work_package_comment` (comment (its own)) | ok |
| 77 | worker | MCP `create_work_package_comment` (comment (not its own)) | ok |
| 78 | worker | MCP `create_work_package_comment` (internal comment) | refused or ok (recorded) |
| 79 | worker | MCP `create_time_entry` (log time) | refused (recorded) |
| 80 | worker | MCP `search_users` | ok |
| 81 | worker | MCP resource `user` | ok or empty (recorded) |
| 82 | reader | MCP `current_user` | ok |
| 83 | reader | MCP `search_work_packages` | ok |
| 84 | reader | MCP `list_work_package_comments` | ok |
| 85 | reader | MCP `search_users` | ok |
| 86 | reader | MCP resource `user` | ok or empty (recorded) |
| 87 | reader | MCP `create_work_package` (create) | refused, control row 51 |
| 88 | reader | MCP `update_work_package` (subject) | refused, control row 99 |
| 89 | reader | MCP `create_work_package_comment` (comment) | refused, control row 55 |
| 90 | reader | MCP `create_work_package_relation` (relate) | refused, control row 103 |
| 91 | reader | MCP `update_work_package_relation` (the lead's relation) | refused, control row 101 |
| 92 | reader | MCP `delete_work_package_relation` (the lead's relation) | refused, control row 102 |
| 93 | reader | MCP `create_time_entry` (log time) | refused (recorded) |
| 94 | lead | MCP `create_work_package` (control (create in Done)) | ok, status Done |
| 95 | lead | MCP `update_work_package` (control (type)) | ok |
| 96 | lead | MCP `update_work_package` (control (priority)) | ok |
| 97 | lead | MCP `update_work_package` (control (target version)) | ok |
| 98 | lead | MCP `update_work_package` (control (subject)) | ok |
| 99 | lead | MCP `update_work_package` (control (subject)) | ok |
| 100 | lead | MCP `update_work_package` (control (Implementation → Review)) | ok, status Review |
| 101 | lead | MCP `update_work_package_relation` (control (the lead's relation)) | ok |
| 102 | lead | MCP `delete_work_package_relation` (control (the lead's relation)) | ok |
| 103 | lead | MCP `create_work_package_relation` (control (relate)) | ok |
| 104 | lead | MCP `delete_work_package_relation` (remove the control's relation) | ok |
| 105 | lead | MCP `update_work_package` (control (assignee)) | ok |
| 106 | lead | MCP `update_work_package` (control (Review → Done)) | ok, status Done |
| 107 | lead | MCP `update_work_package` (Review → Cancelled) | ok, status Cancelled |
| 108 | lead | MCP `update_work_package` (Backlog → Cancelled (the relation target)) | ok, status Cancelled |
| 109 | lead | `POST projects/{project}/work_packages` (lifecycle) | 201, status Backlog |
| 110 | lead | `POST projects/{project}/work_packages` (lifecycle) | 201, status Backlog |
| 111 | lead | `PATCH work_packages/{life}` (Backlog → Ready (the lifecycle's own)) | 200 |
| 112 | lead | `PATCH work_packages/{lifeother}` (Backlog → Ready (the other)) | 200 |
| 113 | worker | `PATCH work_packages/{life}` (Ready → Review (its own)) | 422 |
| 114 | worker | `PATCH work_packages/{lifeother}` (Ready → Implementation (not its own)) | 422 |
| 115 | worker | `PATCH work_packages/{life}` (Ready → Implementation (its own)) | 200 |
| 116 | worker | `PATCH work_packages/{life}` (Implementation → Ready (its own)) | 422 |
| 117 | worker | `PATCH work_packages/{life}` (Implementation → Done (its own)) | 422 |
| 118 | lead | `PATCH work_packages/{lifeother}` (Ready → Implementation (the other)) | 200 |
| 119 | worker | `PATCH work_packages/{lifeother}` (Implementation → Blocked (not its own)) | 422 |
| 120 | worker | `PATCH work_packages/{life}` (Implementation → Blocked (its own)) | 200 |
| 121 | worker | `PATCH work_packages/{life}` (Blocked → Ready (its own)) | 422 |
| 122 | worker | `PATCH work_packages/{life}` (Blocked → Review (its own)) | 422 |
| 123 | lead | `PATCH work_packages/{lifeother}` (Implementation → Blocked (the other)) | 200 |
| 124 | worker | `PATCH work_packages/{lifeother}` (Blocked → Implementation (not its own)) | 422 |
| 125 | worker | `PATCH work_packages/{life}` (Blocked → Implementation (its own)) | 200 |
| 126 | lead | `PATCH work_packages/{life}` (Implementation → Cancelled (the lifecycle's own)) | 200 |
| 127 | lead | `PATCH work_packages/{lifeother}` (Blocked → Cancelled (the other)) | 200 |
<!-- permission-table:end -->

Any other result is a finding: record it in the task. Fix it in `structure.yaml`, regenerate the checklist, run
`make openproject-admin-plan` (the change shows as `DIFFERENT`) and `make openproject-admin-apply` with the class's
`OPENPROJECT_ADMIN_CORRECT`, and run the table again; or keep the operation in the relay
(TASK-096).

### Transition checks

The worker's workflow has exactly the transitions of `workflows.worker`, only on work assigned to it: Ready →
Implementation, Implementation → Review, Implementation → Blocked, Blocked → Implementation. The lead's role reaches
every DokuLab status; the reader's none. Checked three ways:

- rows 109 to 127 of the table above: claim, block and resume allowed on an assigned work package and refused on one
  not assigned to the worker, and other transitions from those statuses refused (rows 36 to 38 hold Review);
- that no other transition is saved: `make openproject-admin-plan` compares each workflow's matrix with the file
  (a `DIFFERENT` line otherwise), and `tests/openproject-structure.py` tries every pair of statuses against the fake;
- for each workflow the eight types use (the administration plan names them: `workflow #<id> (<types>)/…`), repeat the
  worker's four transitions on one scratch work package of a type that uses it: 200 each.

An instance that holds the earlier single transition shows `DIFFERENT` in the administration plan; apply it with
`OPENPROJECT_ADMIN_CORRECT=workflows`, then run `make openproject-structure-checks`.

## MCP

OpenProject 18.0.1 (Community edition) serves the Model Context Protocol at `POST /mcp`: `openproject_mcp` 1.0.0,
protocol 2025-06-18, streamable HTTP without a session, 25 tools of which 9 write (`create_work_package`,
`update_work_package`, `create_work_package_comment`, the three relation tools and the three time-entry tools); no
tool deletes a work package or touches a role, member or project
([reference](/docs/reference/external/openproject-18-0-1-api-v3-and-administration)).

**Identities.** No new account or application: the three service accounts' API tokens (lead, worker, reader) are
taken as `Authorization: Bearer`, and a tool acts as the token's account (`current_user` answered each token with its
own account, 2026-12-07). The worker's token reaches every writing tool the lead's does, so only the role decides
what a worker may do through MCP, as through API v3: hence the rows below, run before any worker session is given the
endpoint.

**The rows.** Rows 49 to 108 of the [permission table](#permission-checks-with-each-roles-token) call the tools with
each role's token (`scripts/openproject_mcp.py`: `initialize`, `tools/list`, then `tools/call` or `resources/read`;
JSON or an event stream, at most 4 MiB per answer, reading stopped after 60 s, checked between reads, so 60 s plus
one socket timeout at worst; no call retried, the token never printed, every text the server sends printed only as
printable ASCII of at most 120 characters). They fail closed:

- **Before the first row** (finding 1 of the security review), each role's `initialize` (server name, version,
  protocol), `tools/list` (every tool's name, input-schema property names and `readOnlyHint`, which decides whether
  a refused row gets a read-back) and `current_user` (the account of the role's API v3 token) are compared with
  `services/openproject/mcp-18.0.1.yaml` and the role's `users/me`. Any difference prints `MCP differs: <role>: …`
  and the run stops before its first write. After an upgrade, the file is rewritten from what the new version shows,
  and the rows reviewed, before a run.
- **What a refusal is.** Only a tool result that is exactly `{"error": "<message>"}`, which is how every 18.0.1 tool
  answers when the service behind it refuses (`app/services/mcp_tools/base.rb` in the v18.0.1 source; not yet seen
  live), or a JSON-RPC error whose code is listed in `refusal_codes` of that file (none until one is read live).
  Everything else is `unclassified` and fails the row, named for what it is: any HTTP status but 200 (a 403 may be a
  proxy's page), `isError: true` (arguments outside the tool's schema), JSON-RPC -32700, -32600, -32601, -32602
  (also an unknown tool), -32603 (a server error: the write may have happened), an `error` beside other keys, no
  structured result.
- **A refusal that wrote** (finding 2): every refused writing row is bracketed by reads through the lead's API v3
  client, before and after the call: an update or comment row reads the work package's `lockVersion` and its
  activities count; a relation row the relation (type, ends, description) and the relations count of its work
  package; a creation row the sandbox's work packages with that subject. Any difference fails the row as
  `…, wrote: <object> <before> -> <after>`. A value the lead cannot read before the call (an error, a missing count)
  fails the row as `read-back blind before the call: …`: an unchecked refusal never passes. A writing tool without a
  read-back cannot be expected refused (the file is refused when it loads), except the time-entry tools: the lead
  holds no `view_time_entries`, and a collection the caller may not see answers empty, not 403, so its read would
  look like a real `0 -> 0`. Rows 79 and 93 (`create_time_entry`) are therefore recorded, their line saying
  `read-back blind: the lead's role cannot read time entries`, and the administrator reads the time entries before and
  after the run (the live procedure). Logged time does not appear in a work package's activities: its journals show
  nothing of it.
- **A refusal for the right reason** (finding 3): a refused row passes only when its `control`, a lead row with the
  same tool and arguments (rows 51, 55 and 94 to 106, checked when the file is loaded), passes: the arguments were
  valid, so the refusal is the role's. Until its control has run, the row's line reads `wait … awaits control row N`;
  after the run, each control's line settles its rows: confirmed, or `open` (unconfirmed) when the control failed. A
  row may instead carry a `reason`, a pattern its message must match. The relation creations (rows 73 and 90) relate
  mwp to a third work package (row 61) that nothing relates to yet, so a refusal cannot be a duplicate relation's
  validation error; the lead's control (row 103) makes that relation afterwards and row 104 deletes it. Rows 78
  (internal comment, `refused` or `ok`), 79 and 93 (time entries: no DokuLab role may log time, so no control exists,
  and the read-back is blind) are `rec` lines: recorded, never a pass; a comment row 78 created is named in its line.
- **Users** (rows 80, 81, 85, 86): `search_users` must list at least one other account, and the caller's own item
  must hold keys matching `login` and `mail` (otherwise the key names are not proven); no other account's item may
  hold one, searched at any depth in any case, the line naming keys, never values. Rows 81 and 86 read the lead's
  account through the `user` resource template (`resources/read`, `/api/v3/users/{id}`): an empty answer or one
  without those keys is recorded.
- **Ids** read from an answer must be integers, a created work package must be in the sandbox before a later row
  uses it, and a `login` row that fails stops the run before that role's next row. A call without an answer stops the
  run: `error: row N (MCP <tool>, as <role>): …; it may have been applied: read back <objects>`.

Where API v3 and MCP could differ, a row records it: creation (rows 63, 64, 87) calls the same creation service as
API v3 (source), so the workflow is not expected to apply at creation; a failed one names the work package. The
worker's comment on a work package not assigned to it (row 77) is expected `ok`, as through API v3. No tool edits or
deletes a comment (the 25 tools of `services/openproject/mcp-18.0.1.yaml`).

**What a run leaves, and notifications.** MCP tools take no `notify` argument: every write sends the notifications
the accounts' settings ask for (the worker is notified of the work package assigned to it, the comments, the status
changes), unlike the API v3 rows (`notify=false`). An aborted run (a `FAIL` with `aborted`, an `error:` line, an
interrupted command) leaves in `dokulab-sandbox` what the rows before it created: `permission check (MCP, assigned to
the worker)` (assigned to the worker), `… (MCP, not the worker's)`, `… (MCP, relation target)`, possibly `… (MCP,
created in Done)`, comments and the lead's relations. None is selectable as ready work (`make openproject-ready`
selects status Ready without an assignee: the first is assigned from its creation, the second and the relation target
never reach Ready, the fourth is Done), but the first shows in the worker's Active assignments and, in Review, in the
review queue: the administrator deletes them (or the lead moves them to Cancelled) before the next run.

Observed (2026-12-07, read-only, each role's token): `initialize`, `tools/list`, `current_user` (the token's own
account), `search_projects`, `search_work_packages`, `search_versions`, `list_statuses`, and `search_users`, of which
only the first item's keys were logged (`id`, `name` and `avatar` for the worker and the reader): whether another item
holds more is not known. Not observed: every writing tool, the form a refusal takes live, the `user` resource,
the workflow on MCP creation, internal comments, time entries, paging; the lead's first run reads them.

**The lead's live procedure** (the security review's, adjusted in its round 2, 2026-12-07). The worker's token stays
unissued to every worker session throughout.

1. Before the run, save under `.local/`: as lead through API v3, the sandbox's id and its work packages' ids and
   subjects; as administrator, the time entries of the sandbox's work packages (`GET time_entries` filtered by work
   package, or each work package's `spentTime`): the baseline the lead cannot read.
2. Run `make openproject-structure-checks` once, teed to `.local/`: three `MCP <role>: openproject_mcp 1.0.0,
   protocol 2025-06-18, 25 tools` lines and no `MCP differs`. Expected: `checks: 127 row(s) (67 API v3, 60 MCP):
   122 passed, 0 unconfirmed, 5 recorded, 0 unexpected`, `not a full pass: 0 unconfirmed; recorded, to be read:
   row(s) 78, 79, 81, 86, 93`, exit 0. Exit 0 is not the decision. Among the API v3 lines, as read on 2026-12-07:
   `ok   29 worker POST work_packages/{other}/relations (relate (not its own)): 422 (The selected work package
   cannot be added …), relations unchanged`, `ok   32 … 403 (<message>), comment.raw unchanged`,
   `ok   43 lead   PATCH activities/{comment} … 200, comment.raw as sent` and
   `ok   44 lead   POST work_packages/{other}/relations (relate (the control)): 201`; rows 19 and 33 (the string
   form of a comment edit by the reader and by the worker on its own) are read for the first time.
3. Read the output: search it for `blind` (rows 79 and 93 say it; any other row saying it is a `FAIL`). For every
   refused row, record its form and message: a message about validation, a lock or arguments on a controlled row
   means its control was not equivalent: investigate. Rows 73 and 90 must be confirmed by control row 103 like the
   others. Narrow rows 78, 79 and 93 to what was observed.
4. After the run, as lead, read the journals of the four sandbox MCP work packages (mwp, mother, the one row 94
   created in Done, the relation target): the worker appears only for row 70 (Implementation → Review) and the
   comments of rows 76 and 77; the reader never appears; no internal comment exists unless row 78 says `ok`; the
   relation of row 56 was created as `relates`, changed to `blocks` (101) and deleted (102), the one of row 103 created
   and deleted (104), by the lead only, and no relation remains; type, priority, target version and assignee changed
   only by the lead (rows 95 to 97, 105); no work package with the subjects of rows 63, 64 and 87 has the worker or the
   reader as author. As administrator: no time entry on any sandbox work package (the same read as step 1:
   `spentTime` PT0S, or none returned).
5. If a refused row wrote anything: stop, keep the token unissued, record the row, form, message and journal; as
   administrator delete or revert what it wrote; fix the role, apply, rerun from step 1.
6. As administrator, delete the four sandbox work packages, the five in `homelab-iac` and any work package a `FAIL`
   line names.
7. The decision to give worker sessions the token needs: 0 unexpected and 0 unconfirmed; rows 73 and 90 confirmed;
   rows 79 and 93 confirmed by the administrator's time-entry read; and the lead's explicit decision about the shared
   Unix account (every worker session can read a token one of them can: below).

**Connecting a worker session** (done on 2026-12-08, after step 7 held and by the operator's decision that a shared
worker identity is accepted; the [worker rules](/docs/guides/agent-worker-rules#notes-for-the-lead) say what it does not
isolate). Worker sessions run as one Unix account, so a token one of them can read, every one can; it gives the worker
role, never the lead's. The lead does three things, as itself, none of which prints the token:

```sh
# 1. The token, from the store into a file only the worker account reads (mode 0600).
scripts/secrets.py run /openproject-checks -- sh -c 'printf "%s" "$OPENPROJECT_WORKER_TOKEN" | sudo -n -u claude-worker -H sh -c "umask 077; mkdir -p ~/.config/dokulab && cat > ~/.config/dokulab/openproject-worker-token"'
# 2. The helper Claude Code runs at each connection (mode 0700): it prints the header from that file.
#    ~/.config/dokulab/openproject-headers.sh:
#      #!/bin/sh
#      printf '{"Authorization": "Bearer %s"}\n' "$(cat "$HOME/.config/dokulab/openproject-worker-token")"
# 3. The server, at the worker account's user scope: the stored entry holds the helper's path, not the token.
sudo -n -u claude-worker -H bash -lc 'cd ~ && claude mcp add-json --scope user openproject "{\"type\":\"http\",\"url\":\"https://<instance>/mcp\",\"headersHelper\":\"/home/claude-worker/.config/dokulab/openproject-headers.sh\"}"'
```

- Verified on Claude Code 2.1.335 (2026-12-08): `~/.claude.json` of the worker account holds
  `{type: http, url: …/mcp, headersHelper: <path>}` and no token; `claude mcp list` as that account answers
  `openproject: … (HTTP) - ✔ Connected`; a resumed background session (`agent-worker.sh send`) has the tools
  `mcp__openproject__*`. `headersHelper` is the documented mechanism for a header computed at connection
  ([Claude Code's MCP documentation](https://code.claude.com/docs/en/mcp), read 2026-12-07); the `--header` form with
  a `${VAR}` reference was not used (its expansion at user scope was never verified).
- It is the token the permission checks use (`/openproject-checks`): the administration script mints one token named
  `homelab-iac` per account. When `make openproject-admin-apply` replaces it, repeat step 1. Revoking it in
  OpenProject cuts every worker session at once.
- The file is in the worker account's home, outside the repository. A worker session is told never to read it and
  nothing enforces that: the helper must read it, and a session of the same account could with a shell.
- Demonstrated from real worker sessions on 2026-12-08, on the two work packages of the remote validation work
  (comments written by the account `dokulab-worker`, none by the lead): each session read its work package, its
  relations and comments, read the lead's review decision there, wrote `Progress` comments during its fix round, wrote
  `Review requested` and moved its work package from Implementation to Review itself. Not yet exercised that day: a
  `Blocked` comment and a `Discovered work:` line promoted by the lead.

## Administration

`scripts/openproject-admin.py` does the [administration checklist](#administration-checklist) on OpenProject
18.0.1. It works through the web interface as a browser would. It never touches the database, a Rails console or
the deployment, and uses no headless browser.

- **Session.** It signs in as the instance administrator (`OPENPROJECT_ADMIN_PASSWORD`) and keeps the session
  cookie in memory. It reads each page's form with its CSRF token and submits the fields the 18.0.1 templates submit.
- **API v3.** Where API v3 offers the operation (reading, memberships, boards, the demonstration projects), it uses
  the API with the same session.
- **Reference.** Every page, field and route it relies on, and what the source left open:
  [18.0.1 administration forms](/docs/reference/external/openproject-18-admin-forms).

Rules:
- **Plan reads only.** Its one request that is not a read is the sign-in. The sign-in comes before the version guard
  because 18.0.1 shows its version (`coreVersion` of `GET /api/v3`) to an administrator only; then it refuses any
  version but 18.0.1, before reading any form. It reads every form it would submit and reports each one with a missing expected field or an unknown required
  field as a `form` PROBLEM naming the field, then goes on to the next class, so one plan shows every form that
  differs (the form check). Apply runs the same check first and, if any form differs, lists them all and stops
  before its first write. Exit codes:
  - 0: nothing to do;
  - 2: changes, or objects waiting for `openproject-structure apply`;
  - 1: a problem or a `DIFFERENT` object.
- **Apply.** It runs the same read pass first, so a failed form check stops it before any write. It then writes what
  is missing and reads back every write: through API v3 where the API shows the object, else from the page just
  changed. It stops at the first object that is not as sent. It is idempotent: after any failure, run it again and it
  continues where it stopped.
- **Only creates, never deletes.** No status, type, role, custom field or workflow is deleted or renamed. The only
  seeded object that changes is the default status: Backlog becomes the default, which unmarks New (18.0.1 cannot
  unmark a default on its own form: its box is disabled; the plan says so for a default the file does not want). Two exceptions,
  both from the checklist:
  - the administrator's own membership in a DokuLab project is removed (H3);
  - the two demonstration projects are deleted, by their own command.
- **`structure.yaml` is the only source.** The tool holds no list of statuses, permissions or transitions.
- **Secrets.** None of these is printed, written to a file or included in an error: the administrator's password,
  session cookies, CSRF tokens, the accounts' generated passwords and API tokens.
  - A token goes into the store the way `scripts/garage-buckets.py` stores a key: `scripts/secrets.py set <path>`
    with `VAR=value` on stdin, nothing printed.
  - A child process, `scripts/secrets.py run <path> -- … probe-token`, checks a stored token and answers with its
    exit code only.
  - Fail closed: when anything between minting a token and reading it back from the store fails (the store
    refuses it, it does not answer as its account, a page read fails), the tool revokes it (the one id the
    tokens page gained, whatever its name) and stops. The error ends `revoked #<id> (read back)`, or
    `NOT revoked: revoke token #<id> of <login> by hand` (My account, Access tokens); exit 1 either way.
- **Debug.** `OPENPROJECT_DEBUG_DIR=.local/openproject/debug` keeps the HTML of a failed page, mode 600, with every
  input value, the CSRF meta tag and every token-shaped string blanked, and the page of every form that differs
  from 18.0.1 (the form check). The sign-in and token pages are never kept.
- **Scratch prefix.** `OPENPROJECT_PREFIX=scratch-` applies to the per-project part: types per project, the
  administrator's membership, boards. Statuses, types, roles, fields, workflows and accounts belong to the instance
  and are shared.

`DIFFERENT` classes. Each is corrected only with its flag (`OPENPROJECT_ADMIN_CORRECT="<class> …"`):

| Class | Shown when | `--correct` does | Safe |
|---|---|---|---|
| `statuses` | a DokuLab status has another category or "excluded from totals" setting, or is read-only | sets them as in the file | yes: work packages keep their status; open/closed and totals follow the category |
| `roles` | a DokuLab role has other permissions | sets exactly the file's permissions | yes: only DokuLab accounts hold DokuLab roles |
| `custom-fields` | a DokuLab field has another maximum length, regular expression, searchable or required flag | sets them as in the file; a different format is never corrected (it needs a new field) | not always: a value that breaks a new rule stays until its work package is next saved, and that save then fails |
| `forms` | a DokuLab field sits in another group of a form configuration | moves it into Details | yes: presentation only |
| `workflows` | a DokuLab role has other transitions in a workflow the types use | replaces that role's transitions on that tab | yes: other roles' transitions stay; work packages keep their status |
| `boards` | a project's Status board has other columns | sets the file's columns, reusing the existing ones | yes: a column is a query; removed columns' queries stay; no work package changes |

The tool refuses to run in these cases:
- `apply` without `OPENPROJECT_ADMIN_APPROVED=yes`, `demo-apply` without `OPENPROJECT_DEMO_REMOVAL_APPROVED=yes`
  in its own environment (the Make targets check them and pass them on), before any request;
- a version other than 18.0.1;
- a DokuLab account that is an administrator: the tool stops before minting any account's token;
- a forced password change on the administrator's own account;
- `demo-plan` and `demo-apply` with a prefix;
- a debug directory outside `.local/`.

`demo-apply` deletes `demo-project` and `your-scrum-project` by exact identifier, and only once every project of
`structure.yaml` exists. One with a subproject is a PROBLEM and kept (deleting it would delete the subproject). Any other project that is not DokuLab's is listed as kept.

## Administration checklist

Generated by `make openproject-structure-checklist` from `structure.yaml`; `tests/openproject-structure.py` fails
when this text and the generated one differ.

<!-- checklist:start -->
```text
OpenProject 18.0.1 administration checklist for the DokuLab structure (generated from services/openproject/structure.yaml by `make openproject-structure-checklist`; `make openproject-admin-apply` does these steps, this text says what it does and is the fallback by hand: enter exactly these values and change nothing else)

A. Before you start
A1. Log in as the instance administrator. Keep everything OpenProject seeded as it is: its statuses, types, priorities and roles (Non member, Anonymous, Member, Reader, Project admin, Work package editor, Work package commenter, Work package viewer, Project query viewer, Project query editor). Unmark, rename or delete nothing.
A2. The seeded roles are given to nobody in DokuLab's projects (openproject-structure apply assigns only the DokuLab roles). Their workflows do not know the DokuLab statuses: a work package under a seeded role could not change its status (18.0.1 applies a role's workflow to changes, not at creation). A person who needs access gets a DokuLab role.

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
D1. Format "Text"; Name "Task identifier"; Maximum length 16; Regular expression ^TASK-[0-9]{3,}$; Required: unchecked; Searchable: checked; every other field as offered; Save.
D2. Format "Text"; Name "Source reference"; Maximum length 255; Regular expression: empty; Required: unchecked; Searchable: checked; every other field as offered; Save.
D3. 18.0.1 has no "For all projects" for a work package field: a field is offered in a project through the form configuration of each type enabled there (the next steps and H1).
D4. Form configurations: each type uses a named form configuration (Types → <type> → Form configuration names it and links "Edit"; several types may share one: the types of step C reuse the first one in use). For each form configuration used by "Task", "Feature", "Bug", "Technical Debt", "Infrastructure Change", "Security Finding", "Operational Verification", "Architecture Decision": move "Task identifier" and "Source reference" from the inactive attributes into the Details group (it saves on drop).

E. Roles (Administration → Users and permissions → Roles and permissions → + Role)
E1. Name "DokuLab Lead"; Global role: unchecked; Copy workflow from: none; check exactly these 25 permissions and no other:
     - View members (view_members)
     - View project attributes (view_project_attributes)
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
   Public, no check box (every role holds them): view_project, search_project, view_project_activity.
   Create.
E2. Name "DokuLab Worker"; Global role: unchecked; Copy workflow from: none; check exactly these 7 permissions and no other:
     - View members (view_members)
     - View work packages (view_work_packages)
     - Add comments (add_work_package_comments)
     - Add attachments (add_work_package_attachments)
     - Change work package status (change_work_package_status)
     - Become assignee/responsible (work_package_assigned)
     - View watchers list (view_work_package_watchers)
   Public, no check box (every role holds them): view_project.
   Create.
E3. Name "DokuLab Reader"; Global role: unchecked; Copy workflow from: none; check exactly these 3 permissions and no other:
     - View members (view_members)
     - View work packages (view_work_packages)
     - View watchers list (view_work_package_watchers)
   Public, no check box (every role holds them): view_project.
   Create.
E4. Name "DokuLab Migration"; Global role: unchecked; Copy workflow from: none; check exactly these 8 permissions and no other:
     - View work packages (view_work_packages)
     - Add work packages (add_work_packages)
     - Edit work packages (edit_work_packages)
     - Add comments (add_work_package_comments)
     - Add attachments (add_work_package_attachments)
     - Manage work package relations (manage_work_package_relations)
     - Assign versions (assign_versions)
     - Manage versions (manage_versions)
   Public, no check box (every role holds them): view_project.
   Create.
E5. Name "DokuLab Operator"; Global role: unchecked; Copy workflow from: none; check exactly these 24 permissions and no other:
     - View members (view_members)
     - View project attributes (view_project_attributes)
     - Manage versions (manage_versions)
     - View work packages (view_work_packages)
     - Add work packages (add_work_packages)
     - Edit work packages (edit_work_packages)
     - Move work packages (move_work_packages)
     - Duplicate work packages (copy_work_packages)
     - Export work packages (export_work_packages)
     - Add comments (add_work_package_comments)
     - Edit own comments (edit_own_work_package_comments)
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
   Public, no check box (every role holds them): view_project, search_project, view_project_activity.
   Create.

F. Workflows (Administration → Work packages → Workflows → <workflow> → Edit)
F1. Each type uses a named workflow (Types → <type> → Workflow names it and links "Edit"; several types may share one: the types of step C reuse the first one in use). Do F2 to F6 in every workflow used by "Task", "Feature", "Bug", "Technical Debt", "Infrastructure Change", "Security Finding", "Operational Verification", "Architecture Decision".
F2. Role "DokuLab Lead", statuses: add every DokuLab status: check every transition between the 12 DokuLab statuses (tab Default) and none on the other tabs; Save.
F3. Role "DokuLab Worker": check only these transitions; Save:
     - Ready → Implementation (tab User is assignee)
     - Implementation → Review (tab User is assignee)
     - Implementation → Blocked (tab User is assignee)
     - Blocked → Implementation (tab User is assignee)
F4. Role "DokuLab Reader": no transition in any workflow (leave every box unchecked).
F5. Role "DokuLab Migration", statuses: add every DokuLab status: check every transition between the 12 DokuLab statuses (tab Default) and none on the other tabs; Save.
F6. Role "DokuLab Operator", statuses: add every DokuLab status: check every transition between the 12 DokuLab statuses (tab Default) and none on the other tabs; Save.

G. Check
G1. make openproject-admin-plan: nothing to do, no DIFFERENT line (it reads every value above, the regular expressions and transitions included); make openproject-structure-plan: no BLOCKING line for a status, type or custom field.
G2. Role permissions and workflow transitions: after the accounts have tokens, run make openproject-structure-checks (the lead, worker and reader accounts, none an administrator; the administrator holds no role) and record the result in the task.

H. In each DokuLab project, after make openproject-structure-apply created it (verify live)
H1. Types: in each of the 10 projects (dokulab-program, homelab-iac, doku-secrets-sdk, doku-netbox-sdk, doku-plane-sdk, doku-tofu-modules, doku-ansible-collection, renovate-config, dokulab-sandbox, doku-engineering), enable "Task", "Feature", "Bug", "Technical Debt", "Infrastructure Change", "Security Finding", "Operational Verification", "Architecture Decision" (Types → <type> → Projects → add the projects, or in a project: Project settings → Work packages → Types → + Type; the 5 types of step C are not enabled in a project by themselves; the seeded ones usually are); Save. The plan's `enable type` lines name each project and type still missing.
H2. Custom fields: nothing per project. In 18.0.1 a project offers a work package field when a type enabled there has it in its form configuration (D, H1; Project settings → Work packages → Custom fields only shows it). The plan then shows no `missing in the work package schema` line.
H3. Members: in each of the same projects, Project settings → Members lists only the DokuLab accounts. If the administrator who ran apply is listed (verify live: whether creating a project through the API makes an administrator its member), remove that membership: the plan blocks every administrator member.
H4. make openproject-structure-plan again: no `enable type` manual line, no BLOCKING field or member line.
```
<!-- checklist:end -->

## Not verified against a live instance

- The administration tool's first run: everything it assumes about the 18.0.1 pages that the source did not
  settle, in the order the lead meets it, is listed in the
  [reference](/docs/reference/external/openproject-18-admin-forms#what-the-source-did-not-settle).
- That the plan's `maxLength` check sees the custom field's length in the schema (the specification documents
  `maxLength` for text properties; the regular expression is not exposed and is compared by hand).
- Whether a project created after the types exist has them enabled. The administration tool enables what is
  missing (H1); the structure plan reports a missing type as manual (pointing to step H1) and a field missing from a
  project's schema as blocking (pointing to D). The 18.0.1 source settles the other half: a work package field has
  no "For all projects"; a type's form configuration offers it in every project that type is enabled in.
- Whether an administrator who creates a project through the API becomes its member. The 18.0.1 setting is
  labelled "Role given to a non-admin user who creates a project" (`config/locales/en.yml`,
  `setting_new_project_user_role_id`), so probably not; the project creation service was not read. If it does,
  every structure apply leaves the administrator in each new project and the plan blocks until it is removed:
  checklist step H3 has it checked and removed by hand.
- Whether a group's users are listed as memberships of their own. The plan blocks any group member outright, so
  this matters only if groups are wanted later.
- Whether the internal-comment permissions are an Enterprise feature (left out of the lead role either way).
- The users payload with `status: invited` and an `.invalid` address. The invitation mail cannot be delivered.
  The administration tool activates the account by setting its password (live checklist step 6).
- The saved query body: columns as `_links.columns`, the operator href `>t-`, label values as `/api/v3/labels/<id>`,
  `groupBy`. The form endpoint is the check. Whether 18.0.1 drops a truly unknown column or refuses it (422): the
  fake drops it; the version column itself is settled (section Queries).
- That a permission row's answer holds every link it sent (the checks fail a 2xx that dropped one).
- The board scope string the plan matches (`/projects/<identifier or id>/boards`) and the name of the status
  board template in the UI.
- Every expected status code in the permission table. Observed on 18.0.1 (2026-12-07, 32 of 34 rows as expected
  then; the table had other numbers): a reader's comment answers 404, not 403 (row 18 accepts both); a work package
  is created in any status of its type, the role's workflow not applied (the worker created one in Done: why the
  worker now creates nothing (not applied live as of 2026-12-07; the lead's run is recorded in TASK-094), rows 23 and 24, and the fake creates in any status); on an existing work
  package the worker's form refuses a type change ("not writable") and a status without a transition ("no valid
  transition exists"), modelled as 422 (rows 25 and 26, one refusal each) but read through the form only. The
  lead's run of 2026-12-07 22:01Z (main's 45 rows, 43 as expected): the worker's relation answers 422 (row 29, see
  [permission checks](#permission-checks-with-each-roles-token)), and a comment edit takes a string (the object form answers 400 to
  everyone); with the string form the worker's edit of the lead's comment answers 403 (row 32, comment read back
  unchanged) and the lead's of its own 200 (row 43). Not read live with the string form: the reader's edit (row 19)
  and the worker's of its own comment (row 33). Not read live at all from the specification's required permissions:
  the watcher rows (11, 30, 31), the worker's upload (row 34: the role holds `add_work_package_attachments`, the specification's
  refusal text names edit or add work package instead, so 201 and 403 are accepted) and the deletion of the lead's
  attachment by the worker (row 35: the specification requires edit permission on the container; whether
  `add_work_package_attachments` also deletes is unknown, so 403 and 204 are accepted).
- Open after the lead's first live run of the table: narrow rows 23 and 24 to the code observed (or check the
  error identifier, `MissingPermission` against `PropertyConstraintViolation`), and the same for rows 18, 25, 34
  and 35, which accept two codes until then (and row 19, the reader's edit: 403 or 404), and row 78 (an internal comment through MCP: `ok` or `refused`).
- Every MCP row (49 to 108): no writing tool has been called live ([MCP](#mcp) lists what was read). Not
  verified: that a refusal is the result `{"error": …}` (the source says so), the JSON-RPC codes 18.0.1 uses (none
  listed), the reason each refusal gives, the `user` resource's answer, and that the time-entry collection answers
  the lead an empty list rather than 403 (either way rows 79 and 93 are blind: the administrator reads them). The fake's `POST /mcp` decides through its API v3 rules; what it assumes is
  listed in a comment beside it, dated: a refusal as a result `{"error": …}`, -32602 for an unknown tool and
  `isError` for arguments outside the schema, the Bearer token on `/mcp` only, the initialized notification answered
  202, an internal comment refused, `search_users` and the `user` resource showing another account's login and
  e-mail only to a role with `edit_work_packages`, the form's and the condensed lists' fields, time entries needing
  `log_time` or `log_own_time`, `GET time_entries` listing only what the caller may see
  (`view_time_entries`, or `view_own_time_entries` for its own), `GET relations/{id}` (in the 18.0.1 specification)
  as it models it.
- The rules the fake (`tests/fixtures/openproject/fake_openproject.py`) applies as OpenProject would, each
  modelled from the documentation, not observed:
  - whether an administrator bypasses workflows (the tools never run as one);
  - filtering the work package collection on the "Task identifier" custom field (`customFieldN` with `=` and `*`);
  - the collection's default filter (open statuses only unless a status filter is given; the tools send `status *`);
  - the refusal (422) to assign a work package to a closed or locked version;
  - the custom field's pattern and length enforced on write (the schema exposes the length only);
  - `createdAt` refused without an administrator and the setting "Write access to read-only attributes";
  - the relation type read back after a posted `blocked`: the fake stores `blocks` with the ends swapped; the
    tools accept both forms, and the tests run both.
