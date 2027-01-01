---
title: OpenProject 18.0.1 API v3 and administration for the structure and the migration
description: OpenProject 18.0.1 API v3 (endpoints, filters, pagination, errors, labels, queries), the 18.0 models of statuses, types, workflows, roles and fields, and the Rails console.
published: true
tags:
- api-reference
- current
- reference
- external
- openproject
- api
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# OpenProject 18.0.1 API v3 and administration for the structure and the migration

> **ID:** REF-openproject-api-v3 · **Type:** api-reference · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [d9c6987b403d](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/d9c6987b403df2cb9a9dc5256bc715c522e67218/docs/reference/external/openproject-18-0-1-api-v3-and-administration.md) · `docs/reference/external/openproject-18-0-1-api-v3-and-administration.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/openproject-18-0-1-api-v3-and-administration.md)
>
> **Related:** [OpenProject structure as code](/docs/guides/openproject-structure) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [DokuLab engineering program](/docs/architecture/dokulab-program)

## Purpose

The program moves its project management from Plane to self-hosted OpenProject Community Edition 18.0.1 (operator's
decision, 2026-12-05). The structure (projects, users, memberships, versions, labels, saved queries) is created
through API v3 by `scripts/openproject-structure.py`. Statuses, types, roles, workflows and custom fields have no
write API: a person enters them in the administration interface from a generated checklist, and the plan verifies
what the API can read (the operator's rule: supported, upgrade-safe mechanisms only; no seed through the
application's internals). The migration of the task records (TASK-095) reuses
the same client. Guide: [structure as code](/docs/guides/openproject-structure).

Read on 2026-12-05 from the tag's sources: `OP:` = `https://github.com/opf/openproject/blob/v18.0.1/`. The tests
use a reduced copy of the specification's paths, `tests/fixtures/openproject/api-v3-reduced.yml`, which records the
SHA-256 of `openapi-spec.yml`. Nothing here was run against a live instance.

## Endpoint or function

Every path below is in `OP:docs/api/apiv3/openapi-spec.yml` \[verified: source\]:

| Use | Method and path |
|---|---|
| current user | `GET /api/v3/users/{id}` with `me` ("Use `me` to reference current user") |
| users | `GET`, `POST /api/v3/users` (`login`, `email`, `firstName`, `lastName`, `admin`, `language` required; `status` writable on create only); `GET /api/v3/users/{id}`: `admin` has the condition "admin" (shown to an administrator caller; `components/schemas/user_model.yml`) |
| statuses, types, roles, priorities | `GET` collections only: no create endpoint |
| custom fields | no list endpoint (`/custom_fields/{id}` and its items only): read them from `GET /api/v3/work_packages/schemas/{project}-{type}`, where each field is a `customField<N>` property with its `name` |
| projects | `GET`, `POST /api/v3/projects` (parent in `_links.parent`); `GET /projects/{id}/types`, `/projects/{id}/versions` |
| memberships | `GET`, `POST /api/v3/memberships` (`_links.project`, `_links.principal`, `_links.roles[]`; `_meta.sendNotification`). Filters include `project` (its id) and `principal`; a membership's `_links.principal` links to `/api/v3/users/{id}` or a group (`membership_read_model.yml`: `_embedded.principal` is a user or group model; the collection example `membership-simple-collection-response.yml` embeds no principal, so the plan reads `users/{id}`) |
| labels (new in 18.0) | `GET`, `POST /api/v3/labels`: "Creates a label with the given name, or returns the existing label whose name matches case-insensitively" (200 existing, 201 created). Labels are global and carry no author in the API |
| versions | `POST /api/v3/versions`, `PATCH /versions/{id}`; `sharing`: none, descendants, hierarchy, tree, system |
| queries | `GET`, `POST /api/v3/queries`, `POST /queries/form`, `GET /queries/filters/{id}`; the `project` filter with `!*` returns global queries; `public` needs `manage_public_queries` |
| grids (boards) | `GET /api/v3/grids`; the documentation names `/my/page` only. Boards are grids in the code, but the documentation does not cover creating them |
| work packages | `GET`, `POST /api/v3/work_packages`, `/projects/{id}/work_packages`, `PATCH /work_packages/{id}` with `lockVersion`, `/work_packages/{id}/relations`, `/activities`, `/attachments` |

## Parameters

- **Collections**: `pageSize` and `offset`. `offset` is the **page number**, starting at 1 ("Page number inside
  the requested collection"). The answer has `total`, `count`, `pageSize`, `offset` and `_embedded.elements`. The
  maximum page size defaults to 1000 (`OPENPROJECT_APIV3__MAX__PAGE__SIZE`).
- **Filters**: JSON `[{"<name>": {"operator": "<op>", "values": [...]}}]`. Names come from the model's key through
  `API::Utilities::PropertyNameConverter`: `_id` is dropped and the rest camel-cased (`label_id` becomes `label`,
  `status_id` becomes `status`, `cf_12` becomes `customField12`) \[verified: source,
  `OP:lib/api/utilities/property_name_converter.rb`\]. Filters combine with AND only.
- **Saved query body**: `name`, `public`, `filters[]` as filter instances (`_links.filter`, `_links.operator` as
  `/api/v3/queries/operators/<op>`, `_links.values` for object values or `values` for literals), and `_links`
  `project` (null for global), `columns`, `sortBy` (`/api/v3/queries/sort_bys/<attr>-<asc|desc>`) and `groupBy`.
  The create schema says "There are additional properties not mentioned here" \[verified: source,
  `components/schemas/query_create_form.yml`\]. The tool posts to `/queries/form` first \[inferred\] and creates
  nothing if the form reports validation errors. The operator's id is percent-encoded in its link, as the API's own
  links carry it (`%3D`, `%21%2A`, `%2A`, `%3Et-`): `=`, `!*` and `*` are also taken raw, `>t-` is not (422
  `ResourceTypeMismatch`: "a link like '/api/v3/queries/operators/:id' is expected"). `GET /api/v3/queries/operators`
  is a 404; `GET /api/v3/queries/filter_instance_schemas/<filter>` lists a filter's operators \[verified: live,
  2026-12-07\].

## Request

```http
POST /api/v3/labels
Authorization: Basic base64("apikey:<token>")
Content-Type: application/json

{"name": "Workstream: Infrastructure"}
```

## Response

```json
{"_type": "Error", "errorIdentifier": "urn:openproject-org:api:v3:errors:UpdateConflict", "message": "..."}
```

Errors carry `errorIdentifier`; a stale `lockVersion` gives 409 `UpdateConflict`. The tools print only method, path,
status and this identifier.

## Usage example

`OPENPROJECT_URL=https://openproject.example scripts/openproject-structure.py plan`, with
`OPENPROJECT_ADMIN_TOKEN` from the secret store (`make openproject-structure-plan`); the migration uses
`OPENPROJECT_MIGRATION_TOKEN` of the non-administrator account `dokulab-migration` (`make openproject-migrate-plan`).

## Known limitations

- **Checked after the review of 2026-12-05** \[verified: source or specification as named; not yet a live call\]:
  - Status: API v3 reads `category`, `isDefault`, `excludedFromTotals`, `isClosed`, `isReadonly`, `color`,
    `position` (`components/schemas/status_model.yml`): the plan compares the first three with `structure.yaml`.
  - Schema properties of a text custom field carry `minLength`/`maxLength`; no property exposes a regular expression
    (`schema_property_model.yml`, `example_schema_model.yml`): the expression is compared by hand.
  - Project permissions and their labels: `config/initializers/permissions.rb`, the boards module's
    `engine.rb` (`show_board_views` "View boards", `manage_board_views` "Manage boards") and the `permission_<name>`
    labels of the English locales: `services/openproject/permissions-18.0.1.yaml`. Seeded project roles:
    Non member and Anonymous (built in), Member, Reader, Project admin; work-package roles Work package
    editor/commenter/viewer; project-query roles (`app/seeders/common.yml`). Seeded default status: New.
  - `createdAt` on create: "writable by admins with the `apiv3_write_readonly_attributes` setting enabled"
    (`work_package_model.yml`); the locale says the same ("allow administrators to write static read-only
    attributes during creation, such as createdAt and author"). A non-administrator cannot set it.
  - `notify` (boolean, default true) is documented on `POST /work_packages`, `POST /projects/{id}/work_packages`,
    `PATCH /work_packages/{id}` and `POST /work_packages/{id}/activities`; not on relations, versions or attachments.
  - Relations of a work package are read with `GET /api/v3/relations?filters=[{"involved":…}]` (filters `from`,
    `to`, `involved`, `type`); `/work_packages/{id}/relations` documents only POST. Whether a posted `blocked` is
    read back as `blocked` or as `blocks` with the ends swapped is not documented (`reverseType` exists): the tools
    accept both, the fake returns the swapped form.
  - A relation's read model (`relation_read_model.yml`) embeds both work packages, `_embedded.from` and
    `_embedded.to`; **read live 2026-12-07** (lead's token): the `GET /relations` collection carries no `_embedded`;
    every relation reads back as `type: blocks`, `reverseType: blocked`, `from` the blocker and `to` the blocked
    one, whatever form created it; a relations filter the server does not know answers `400 InvalidQuery` (it is
    not ignored). `make openproject-ready` reads each blocker once per run.
  - A saved query's results: `GET /api/v3/queries/{id}` (`query.yml`) answers the query with `_embedded.results`, a
    WorkPackageCollection paged by `pageSize` and `offset`; without a `filters` parameter the persisted filters
    apply (a `filters` parameter overrides them, it is not added). Its `_links.columns` carry each column's title
    (the example, `components/examples/query.yml`). **Read live 2026-12-07** on the scratch "Dependency-ready work":
    filters `status = Ready` and `assignee !*` (operator ids percent-encoded, `%3D`, `%21%2A`), sortBy
    `priority-desc`, `id-asc`, `showHierarchies` false although apply sent none, public; without a page size the
    results come 20 a page; `pageSize=5&offset=2` gave the 6th to 10th: `offset` is a page number.
  - `GET /work_packages` without `filters` defaults to `[{"status_id":{"operator":"o"}}]` (open only). Whether the
    open-only default also applies when other filters are given without a status filter is not documented: the
    tools always send `status *`.
  - The work packages' `project` filter adds each named project's descendants when the query includes subprojects
    (v18.0.1 source: `Queries::WorkPackages::Filter::ProjectFilter`, its projects with descendants when
    `context.include_subprojects?`). `GET /api/v3/work_packages?includeSubprojects=false` (or `true`) sets it
    (`API::V3::ParseQueryParamsService`, a boolean); without the parameter the query's default is the setting
    `display_subprojects_work_packages`. `scripts/openproject-export.py` sends `false` and still checks each answered
    work package's project (#1289). Read in the source; the live behaviour is shown by the export after the merge.
  - Rich-text link forms (`docs/user-guide/wysiwyg/README.md`): `#12`, `##12`, `###12`, `version#3`,
    `version:"…"`, `project#12`, `project:"…"`, `meeting#…`, `document#…`, `user#4`, `user:"login"`,
    `message#…`, the `workPackageValue:`/`workPackageLabel:`/`projectValue:`/`projectLabel:` macros, `@` and `#`
    mentions; "preceding them with a bang `!` … will prevent linking". The format is GitHub-flavoured CommonMark
    "with additional HTML for e.g. mentions".
- **No write API** for statuses, types, roles, workflows or custom fields \[verified: source, the GET-only paths\].
- **The Rails console is documented as an administration interface.** `OP:docs/installation-and-operations/operation/control/README.md`
  ("Process control") says: "Launch an interactive console to directly interact with the underlying Ruby on Rails
  application". For Kubernetes it gives `kubectl exec -it {POD_ID} -- bash -c "RAILS_ENV=production bundle exec rails console"`.
  Other pages use it for administration too: the FAQ resets the admin account "through the Rails console", the
  incoming-mail page changes a setting with `bundle exec rails runner "Setting.mail_suffix_separators = ''"`, and
  restoring a deleted project runs code in `openproject run console`. The models behind it are internal and change
  between versions, so DokuLab does not write its structure through it (review of 2026-12-05).
- **18.0 models** \[verified: source\]:
  - `Status.category` is an enum: `to_do`, `in_progress` or `closed`. API v3 shows `category` and derives
    `isClosed` from it.
  - A `Type` has variants. Its default variant holds a named `Workflow` and a `FormConfiguration`.
  - Transitions are `Workflows::StatusTransition` records (workflow, role, old status, new status, author,
    assignee). The `author` and `assignee` flags allow a transition only on one's own or one's assigned work.
  - A work-package custom field reaches a type through the form configuration's memberships
    (`FormConfiguration#custom_field_ids=`).
  - `ProjectRole#permissions=` sets a role's permissions. `OpenProject::AccessControl.project_permissions` lists
    every project permission.
- **Permissions** (`OP:config/initializers/permissions.rb`):
  - `change_work_package_status`: "WP status can be changed with :edit_work_packages, this permission allows it
    without Edit WP as well".
  - `add_work_package_comments` replaced the older notes permission (migration `20250422072119_rename_comment_permissions`).
  - Community Edition has no permission per attribute. Without `edit_work_packages` a user cannot change priority
    on an existing work package. With `add_work_packages` a user can still set any writable attribute on create,
    priority included. Read-only work packages (`readonly_work_packages`) are an Enterprise feature.
- **The `blocked` filter** takes the ids of the blocking work packages (`Queries::WorkPackages::Filter::BlockedFilter`),
  not their status. A query cannot say "not blocked by an open work package".
- **Seeded standard data** (`OP:app/seeders/standard.yml`):
  - types: Task, Milestone, Summary task, Feature, Epic, User story, Bug;
  - priorities: Low, Normal (default), High, Immediate;
  - statuses: New (default), In specification, …, Closed, On hold, Rejected;
  - demo labels: Website, Marketing, Speakers, Security, UX.
- **No API creates API tokens.** A token is created in the user's own account page.
- **Notifications, preferences and activities (the lead's cycle, TASK-096).** Read live on 2026-12-07 as the lead,
  read-only:
  - `GET /notifications`: elements with `id`, `reason`, `readIAN`, `createdAt` and the links `activity`, `actor`,
    `project`, `resource` and `readIAN`. The filter `readIAN = f` works.
  - `GET /my_preferences` (followed through its redirect, below): `notifications` holds one global entry
    (`_links.project.href` null). Its flags are `watched`, `assignee`, `responsible`, `mentioned`, `shared` and the
    `workPackage*` events; the specification's example says
    `involved` instead of the first two.
  - `GET /work_packages/{id}/activities`: elements with `id`, `version`, `comment`, `details`, `internal`, `createdAt`
    and the links `user` and `workPackage`.

  From the specification (notifications.yml, notification.yml, notification_read.yml, my_preferences.yml):
  - the filters are `id`, `project`, `readIAN`, `reason`, `resourceId` and `resourceType`; sorting is by `id`,
    `reason` or `readIAN`;
  - `POST /notifications/{id}/read_ian` answers 204. Observed live on 18.0.1 (2026-12-08): without
    `Content-Type: application/json` it answers 406 and changes nothing; with an empty JSON object as its body it
    answers 204, so the cycle sends `{}`;
  - another user's notification answers 404;
  - the bulk `POST /notifications/read_ian` marks every match read, and the cycle never calls it;
  - `PATCH /my_preferences` takes the properties to change.

  Read live at 22:45Z as the lead: **the specification's `/my_preferences` is a redirect on 18.0.1.** `GET` answers 301
  and `PATCH` 308, both with `Location: /api/v3/users/me/preferences` (relative). `GET` and `PATCH
  /api/v3/users/me/preferences` answer 200; an empty `{}` PATCH left the document byte-identical. The repository's client
  follows a redirect on a GET only and refuses one on a write, so the lead's notification settings are written to
  `users/me/preferences` (`scripts/openproject_cycle.py` `PREFERENCES`).

  Read live at 20:15Z as the lead:
  - a saved query's result elements carry `lockVersion`;
  - `GET memberships` gives every principal and role a link title;
  - a comment does not change a work package's `lockVersion`: a lead comment left it at 85, while the activities went
    from 1 to 2 and the new one (`version` 2) was by users/me.

  From OpenProject's documentation, not read on this instance: consecutive changes by one author within the journal
  aggregation window (five minutes by default) become one activity, and notifications are created only after the
  window.

  Not read live:
  - whether that PATCH replaces or merges the `notifications` list (the tool sends the whole list and reads it back);
  - the wording of an activity's `details` (the cycle shows those that start with Status, Priority or Assignee);
  - the reason OpenProject picks when several apply;
  - this instance's aggregation window.

  The lead cannot read other accounts' logins (user_model.yml).

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-05 | read the v18.0.1 sources (specification, paths, models, seeders, permissions, docs) | as above; not yet verified against a live call |

## Native MCP endpoint (read without credentials on 2026-12-07)

Facts read from the deployed 18.0.1 (Community edition), before any token was used; what an authenticated session
offers is not verified yet (TASK-096).

| Read | Answer |
|---|---|
| `POST /mcp` with a JSON-RPC `initialize`, no token | `401`, body `unauthorized`, header `WWW-Authenticate: Bearer realm="OpenProject API", resource_metadata="…/.well-known/oauth-protected-resource", scope="mcp"` |
| `GET /mcp` | `500` (the endpoint takes `POST` only) |
| `GET /api/mcp`, `GET /mcp/sse` | `404` |
| `GET /.well-known/oauth-protected-resource` | `scopes_supported`: `api_v3`, `scim_v2`, `mcp`, `bcf_v2_1`; `bearer_methods_supported`: `header`; the authorization server is the instance itself |
| `GET /.well-known/oauth-authorization-server` | `authorization_endpoint` `/oauth/authorize`, `token_endpoint` `/oauth/token`, grant types `authorization_code`, `client_credentials`, `refresh_token`; no `registration_endpoint` (no dynamic client registration) |

So the endpoint is a streamable-HTTP MCP server behind the instance's own OAuth server with a scope of its own.
### Read with the role accounts' API tokens on 2026-12-07 (read-only calls)

`initialize`, `tools/list`, `resources/list`, `resources/templates/list`, `prompts/list` and five read-only tool
calls, each as the lead, the worker and the reader service account (TASK-096; nothing was written).

| Question | Observed |
|---|---|
| Does the Community edition serve the tools? | Yes: `serverInfo` `openproject_mcp` 1.0.0, protocol `2025-06-18`, capabilities `tools`, `resources`, `prompts`, `logging` |
| Which credential? | The account's ordinary API token as `Authorization: Bearer <token>` answers `200` for all three accounts; no OAuth application and no `mcp`-scoped access token was needed. Basic authentication (`apikey:<token>`) was not tried after the bearer form answered |
| Session | No `Mcp-Session-Id` header: every request stands alone; answers are `application/json` (no event stream seen) |
| Effective identity | `current_user` returns the token's own account (`dokulab-lead`, `dokulab-worker`, `dokulab-reader`): a tool acts as the account whose token is sent |
| Tools (25) | read-only by their own annotation: `current_user`, `search_projects`, `search_programs`, `search_portfolios`, `search_work_packages`, `get_work_package_form`, `list_work_package_comments`, `list_work_package_relations`, `list_statuses`, `list_types`, `search_versions`, `search_users`, `search_labels`, `search_custom_fields`, `search_custom_field_items`, `search_time_entries`; writing: `create_work_package`, `update_work_package`, `create_work_package_comment` (with an `internal` argument), `create_work_package_relation`, `update_work_package_relation`, `delete_work_package_relation`, `create_time_entry`, `update_time_entry`, `delete_time_entry` |
| Resources | `current_user`, `status_list`, `type_list`; templates `work_package`, `project`, `version`, `status`, `type`, `user`, `label`, `custom_field`; no prompt |
| What each role reads | all three: 18 projects, 126 work packages, 56 versions, 26 statuses (the real and the scratch hierarchy). `search_users`: 4 users for each; only the first item's keys were logged: the lead's first item carries `login` and `email`, the worker's and the reader's first item only `id`, `name` and `avatar`; the other items' keys were not read |
| A difference with API v3 | `GET /api/v3/users` answers `403` for the lead, while `search_users` lists users for every role: the MCP tool has its own visibility rule |

Not verified: any writing tool (which role may create, update, comment, relate; whether a refusal is an MCP error or a
tool result with `isError`); whether `create_work_package` applies the role's workflow (API v3 creation does not);
`search_work_packages`' filters, `level_of_detail` and paging; what `internal` comments are in the Community edition;
time-entry tools against roles that hold no time-tracking permission; an OAuth client-credentials application.

Consequences for the design (TASK-096): the three existing service accounts and their tokens are the identities;
no new application or identity is needed for MCP. No tool deletes a work package, changes a role, a member or a
project. The worker's token reaches the same writing tools as the lead's, so what a worker may do is decided by its
role alone: the permission rows must be run through MCP as well as through API v3 before a worker gets the endpoint.

### The tools in the v18.0.1 source (read 2026-12-07)

Read in the tag's source (`lib/api/mcp.rb`, `app/services/mcp_tools/*.rb`, `modules/costs/app/services/mcp_tools/*.rb`,
`spec/requests/mcp/**`, `app/contracts/work_packages/create_note_contract.rb`), not in a live call:

| Question | The source |
|---|---|
| How a tool refuses | A service's refusal (`Failure(message)`) becomes an ordinary tool result `{"error": "<message>"}` (structured content and its JSON as text), `isError` false (`McpTools::Base#handle_request`); the specs read `structuredContent.error` ("The given work package could not be found.", a contract's message). `isError: true` comes from arguments outside a tool's input schema (an unknown relation type). A failure of the request itself is a JSON-RPC error (`API::Mcp::ErrorRepresenter`: `-32600`, `-32603` for 5xx) |
| Arguments | `create_work_package {data}` and `update_work_package {id, data}`: `data` is an API v3 work package payload (`_links.project`, `type`, `status`, …; `lockVersion` required on update), parsed by API v3's `ParseParamsService` and written by the same `WorkPackages::CreateService`/`UpdateService` as API v3, so the same contracts apply (no workflow at creation is expected through MCP either). `create_work_package_comment {work_package_id, comment, internal}`; the relation tools take `from_work_package_id`, `to_work_package_id`, `type` (enum), `description`, `lag`, or `id`; a work package id may be numeric or the display id |
| Visibility | Every work package argument is looked up with `WorkPackage.visible(current_user)`: one the account cannot see answers "could not be found", never another error |
| Internal comments | `WorkPackages::CreateNoteContract` refuses `internal: true` without the Enterprise feature `internal_comments`, without the project's setting and without `add_internal_comments` |
| Paging | Search tools take `page` (from 1); 40 items per page (100 for users), answers `{items, total}`; `search_work_packages` answers a condensed item unless `level_of_detail: full` |
| Users | `search_users` lists `User.visible`: in the specs an account with no global permission to see users and no shared project finds only itself (live, each role listed four users: they share projects); each item is API v3's user representer, whose `login` and `email` depend on the caller's permissions |
| Response format | The administration setting "full" (default) answers both structured content and text; "structured only" and "content only" drop one |

So a refusal by the service behind a tool is an ordinary result `{"error": "<message>"}`; `isError` means arguments
outside the tool's schema and a JSON-RPC error a protocol or server failure, neither a permission decision. The
permission checks count only the first, and a JSON-RPC code once one is read live as a refusal; everything else
fails the row (scripts/openproject_mcp.py, services/openproject/mcp-18.0.1.yaml, TASK-096 review round 1).
