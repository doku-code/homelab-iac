---
title: 'Plane public API: what doku-plane relies on'
description: ''
published: true
tags: []
editor: markdown
---

# Plane public API: what doku-plane relies on

> **Source:** doku-automation/doku-plane-sdk · commit [0ce9d769e79f](https://git.doku-lab.net/doku-automation/doku-plane-sdk/src/commit/0ce9d769e79fccb4d632541a0c7f3cbf095b77a0/docs/plane-api.md) · `docs/plane-api.md` · [on v0.3.0](https://git.doku-lab.net/doku-automation/doku-plane-sdk/src/tag/v0.3.0/docs/plane-api.md)

Marks: **(source)** read in the server code at the tag; **(docs)** stated by the official reference only; **(live)**
must be checked against a running instance (listed at the end).

Target: **Plane Community Edition v1.5.1** (tag `v1.5.1`, released 2026-11-25), public REST API v1.
Verified on 2026-12-04, offline, by reading the server source at that tag and the official API reference. No
call was made to a live Plane. Source links point at the tag, so they stay valid.

- Official reference: <https://developers.plane.so/api-reference/introduction>
- Server source: <https://github.com/makeplane/plane/tree/v1.5.1/apps/api/plane/api> (`urls/`, `views/`,
  `serializers/`), pagination in
  [`utils/paginator.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/utils/paginator.py),
  throttle in [`api/rate_limit.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/api/rate_limit.py),
  base view in [`api/views/base.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/api/views/base.py)

When Plane is upgraded, re-check the points marked **(source)** below: they come from the code, not from the
documentation, and the two disagree in places.

## Base URL and authentication

- Every path is under `<base>/api/v1/`; the client takes the base URL (`https://plane.example.org`) and adds it.
- `X-API-Key: <personal access token>` (Profile settings → Personal access tokens). Invalid key:
  `{"detail": "Given API token is not valid"}`; missing key: `{"detail": "Authentication credentials were not
  provided."}`. Both are **HTTP 403**, not 401: the authentication class defines no `authenticate_header`, and DRF
  then turns 401 into 403 (source).
  Source: [`api/middleware/api_authentication.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/api/middleware/api_authentication.py).
- `GET users/me/` returns the key's user — used by `doku-plane whoami`.

## `work-items/` or `issues/`

v1.5.1 serves **both** prefixes with the same views
([`urls/work_item.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/api/urls/work_item.py)):
`projects/{project_id}/issues/…` (older name) and `projects/{project_id}/work-items/…`. **Relations exist only
under `work-items/`**. doku-plane uses `work-items/` everywhere.

## Endpoints used (all under `workspaces/{slug}/`)

| Resource | Paths | Methods | Notes |
|----------|-------|---------|-------|
| projects | `projects/`, `projects/{id}/` | GET, POST, PATCH | `--project` is resolved by id, identifier or name |
| members | `projects/{id}/members/`, `projects/{id}/project-members-lite/` | GET | `members/`: `UserLiteSerializer`, **not paginated** (source); `project-members-lite/`: paginated, with `role`, `is_active`, `is_bot` (source) |
| states | `projects/{id}/states/`, `…/states/{state_id}/` | GET, POST, PATCH | group: backlog, unstarted, started, completed, cancelled (`triage` refused); 409 on a duplicate name |
| labels | `projects/{id}/labels/`, `…/labels/{id}/` | GET, POST, PATCH | 409 on a duplicate name |
| work items | `projects/{id}/work-items/`, `…/work-items/{id}/` | GET, POST, PATCH | see below |
| relations | `…/work-items/{id}/relations/` | GET, POST | GET is **not paginated**: an object grouped by type (source) |
| comments | `…/work-items/{id}/comments/`, `…/comments/{id}/` | GET, POST, PATCH | `comment_html`; `external_id`/`external_source` with 409 |
| cycles | `projects/{id}/cycles/`, `…/cycles/{id}/`, `…/cycles/{id}/cycle-issues/` | GET, POST, PATCH | membership: POST `{"issues": [ids]}`; an item is in one cycle at most |
| modules | `projects/{id}/modules/`, `…/modules/{id}/`, `…/modules/{id}/module-issues/` | GET, POST, PATCH | membership: POST `{"issues": [ids]}` |

Every detail endpoint also accepts DELETE. **The synchronisation, the board and the events never delete a record**
(0.2.0): the only DELETE they may send removes a work item from a module the caller owns (`module-issues/{id}/`,
see below). Deleting work items, modules and cycles is confined to `client.Destructive`, used only by the demo
cleanup. There is no endpoint to remove a relation in the v1 public API at v1.5.1 (source:
`IssueRelationListCreateAPIEndpoint` serves GET and POST only; `IssueRelationRemoveSerializer` exists but no route
uses it), so `remove_relations=True` is refused.

Reference pages: [work items](https://developers.plane.so/api-reference/issue/overview),
[list](https://developers.plane.so/api-reference/issue/list-issues),
[create](https://developers.plane.so/api-reference/issue/add-issue),
[relations](https://developers.plane.so/api-reference/work-item-relations/overview),
[states](https://developers.plane.so/api-reference/state/overview),
[labels](https://developers.plane.so/api-reference/label/overview),
[cycles](https://developers.plane.so/api-reference/cycle/overview),
[modules](https://developers.plane.so/api-reference/module/overview),
[comments](https://developers.plane.so/api-reference/issue-comment/overview),
[members](https://developers.plane.so/api-reference/members/overview),
[current user](https://developers.plane.so/api-reference/user/get-current-user).

## Work items

Fields written by doku-plane: `name` (≤ 255, trimmed), `description_html`, `priority` (`urgent`, `high`,
`medium`, `low`, `none`), `state` (state id of the same project, else 400 "State is not valid…"), `labels` (list
of label ids; ids of another project are **silently dropped**), `external_source` and `external_id` (≤ 255
each). Answers carry `labels` and `assignees` as id lists, `state` as an id, `sequence_id`.
Source: [`serializers/issue.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/api/serializers/issue.py),
[`views/issue.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/api/views/issue.py).

**External ids** (source):

- `POST work-items/` with `external_id` and `external_source` answers **409**
  `{"error": "Issue with the same external id and external source already exists", "id": "<existing>"}` when
  the pair exists in the project — including archived items (`Issue.objects`).
- `PATCH` refuses (409) a change of `external_id` to a pair that exists.
- `GET work-items/?external_id=X&external_source=S` answers **one object** (not a page), or 404 when there is
  none; it also finds archived items.
- The plain list (`GET work-items/`) uses `Issue.issue_objects`: **archived, draft and triage items are not
  listed**.
- There is no uniqueness constraint in the database: two concurrent creates can both succeed.

**Description** (source): `IssueSerializer.validate` parses `description_html` with lxml
(`html.fromstring` → `html.tostring(…, encoding="unicode")`), then `validate_html_content` cleans it with nh3:

- serializer: [`api/serializers/issue.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/api/serializers/issue.py)
  (`IssueSerializer.validate`);
- sanitiser, with the allowed tags (`nh3.ALLOWED_TAGS` plus `mention-component`, `label`, `input`,
  `image-component`), attributes per tag and URL schemes (`http`, `https`, `mailto`, `tel`):
  [`utils/content_validator.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/utils/content_validator.py)
  (`validate_html_content`);
- versions pinned by Plane: `lxml==6.1.0`, `nh3==0.2.18`
  ([`apps/api/pyproject.toml`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/pyproject.toml)).

Effects observed by running that exact pipeline (the test fake does, with the same versions and lists): a
fragment of several top-level elements comes back wrapped in a `<div>`; nh3 adds `rel="noopener noreferrer"`
to every link; a single element comes back unchanged. An empty string makes lxml fail: Plane answers 400
"Invalid HTML passed", so doku-plane never sends `""` (an empty description is `<p></p>`). doku-plane compares a
canonical form (tags, `href`, text; wrappers and other attributes ignored), so that the second run sees no change.

**Control characters** (source, and measured with the fake's copy of the pipeline): DRF's `CharField`
(`djangorestframework==3.18.3` in Plane's pins) carries `ProhibitNullCharactersValidator`, so a NUL in `name` or
`description_html` is answered 400 "Null characters are not allowed."; lxml would also turn it into U+FFFD. The
other C0 control characters and DEL pass through lxml and nh3 unchanged and are stored as sent. doku-plane refuses
all of them except tab, newline and carriage return in titles, descriptions and metadata (`ItemsError`).

**Does the list return the description?** Yes (source): `GET work-items/` serialises every item with
`IssueSerializer`, whose `Meta.exclude` is only `description_json` and `description_stripped`; `description_html`
is in each listed item unless `?fields=` narrows it. doku-plane therefore compares
against the listed `description_html` and needs no per-item GET. `description_binary` (the editor's document) is
not written by doku-plane; whether the web editor shows an API-written `description_html` is part of the live
verification (README).

**Filters**: `pql` and `filters` answer 400 on the Community Edition ("not supported on this Plane edition");
filtering is client side. `order_by` is checked against an allowlist; default `-created_at`.

## Relations

`POST …/work-items/{A}/relations/` with `{"relation_type": "blocked_by", "issues": [B, C]}` records that A is
blocked by B and C. Types: `blocking`, `blocked_by`, `duplicate`, `relates_to`, `start_before`, `start_after`,
`finish_before`, `finish_after` (`blocking`, `start_after`, `finish_after` are stored reversed). Creation uses
`bulk_create(ignore_conflicts=True)`: re-posting an existing relation is harmless. Ids from another workspace are
silently dropped.

`GET …/work-items/{A}/relations/` answers `{"blocked_by": [{"project_id", "issue_id"}], "blocking": [...], …}`
for all eight types (source).

## Cycles and modules

`POST …/cycles/{id}/cycle-issues/` with `{"issues": [ids]}` adds the items and **moves** those that are in another
cycle (one cycle per item); a cycle whose `end_date` has passed answers 400 `CYCLE_COMPLETED` (source:
[`views/cycle.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/api/views/cycle.py)).
`POST …/modules/{id}/module-issues/` adds items to a module; an item can be in several modules. The `GET` of both
lists answers the member work items, paginated.

## Pagination

Request: `per_page` and `cursor`. Cursor format `value:page:is_prev` (e.g. `100:1:0`: page size 100, second
page). Answer:

```json
{"grouped_by": null, "sub_grouped_by": null, "total_count": 230, "next_cursor": "100:1:0", "prev_cursor": "100:-1:1",
 "next_page_results": true, "prev_page_results": false, "count": 100, "total_pages": 3, "total_results": 230,
 "extra_stats": null, "results": [...]}
```

The client follows `next_cursor` while `next_page_results` is true.

Discrepancy: the reference says `per_page` defaults to 100 with a maximum of 100; at v1.5.1 `BasePaginator.paginate`
defaults to 1000 and refuses more than 1000 with 400 (source). doku-plane sends `per_page=100`, valid under both.

## Rate limit and errors

- Throttle per API key: `API_KEY_RATE_LIMIT`, default `60/minute` (DRF `SimpleRateThrottle`, source:
  [`settings/common.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/settings/common.py)).
- Successful answers carry `X-RateLimit-Remaining` and `X-RateLimit-Reset` (Unix epoch seconds).
- Over the limit: **429** with DRF's `Retry-After: <seconds>` header and
  `{"detail": "Request was throttled. Expected available in N seconds."}`. The throttle is checked before the
  view runs, so a refused POST wrote nothing.
- Error bodies: `{"error": "..."}` (Plane's own), `{"detail": "..."}` (DRF), or field errors
  `{"field": ["message"]}`. Unhandled errors: 500 `{"error": "Something went wrong please try again later"}`.

doku-plane retries 429 for every method (honouring `Retry-After`, then `X-RateLimit-Reset`, else exponential
backoff), and 500/502/503/504 and connection errors for GET and PATCH only (`Retry-After` or backoff; the
throttle's reset time is not used for them), so that a create is never sent twice.

## Redirects

The API answers JSON directly; a redirect means a wrong base URL or a proxy rule. doku-plane follows **no
redirect**: urllib's default handler would send every header, `X-API-Key` included, to the new location (another
host, or plain http) and turn a redirected POST into a GET. A 3xx is reported as an error naming the status and
the target's scheme and host.

## 0.2.0: orchestration endpoints

Verified on 2026-12-04, offline, in the v1.5.1 source (`apps/api/plane/api/urls/*.py`, `views/*.py`,
`serializers/*.py`, `db/mixins.py`, `app/serializers/issue.py`) and the official reference.

**The reference now documents an `/api/v2/` API** (e.g.
[archive work item](https://developers.plane.so/api-reference/v2/work-items/archive-work-item.md):
`POST /api/v2/workspaces/{slug}/projects/{project_id}/work-items/{pk}/archive/`, plan-gated with 402). v1.5.1
mounts only `api/v1/` for the public API (`plane/urls.py`) (source). Everything below is `/api/v1/`; v2-only
features (work-item archive, relation delete, bulk endpoints, upserts) are **not available** on the target.

### Archive and unarchive

| Object | Archive | Unarchive | List archived | Rule (source) |
|---|---|---|---|---|
| project | `POST projects/{id}/archive/` | `DELETE projects/{id}/archive/` | (none) | project admin or member, or workspace admin (`ProjectArchiveUnarchivePermission`) |
| cycle | `POST cycles/{id}/archive/` | `DELETE archived-cycles/{id}/unarchive/` | `GET archived-cycles/` | 400 `"Only completed cycles can be archived"` unless `end_date` has passed (`None` refused too) |
| module | `POST modules/{id}/archive/` | `DELETE archived-modules/{id}/unarchive/` | `GET archived-modules/` | 400 `"Only completed or cancelled modules can be archived"` for any other `status` |
| work item | **none in v1** | — | — | `archived_at` is read-only in `IssueSerializer`; no archive route (source) |

Archive answers 204 without a body. The cycle and module lists exclude archived records (`archived_at__isnull=True`)
(source). Unarchive uses DELETE on Plane's routes; nothing is deleted. The client sends `{}` as the POST body.

### Deletes (demo cleanup only)

`DELETE work-items/{id}/`, `modules/{id}/`, `cycles/{id}/`: project admin or the record's creator, else 403
(`"Only admin or creator can delete …"`) (source). Plane **soft-deletes** (`SoftDeleteModel.delete` sets
`deleted_at`, `db/mixins.py`) (source); no public endpoint restores a deleted record. The client never retries a
DELETE after a 5xx or a connection error (only after 429, which the throttle answers before the view runs).

### Module and cycle membership removal

`DELETE modules/{module_id}/module-issues/{issue_id}/` removes the item from the module (the item stays; an
activity is recorded); 404 when it is not a member (source). `DELETE cycles/{cycle_id}/cycle-issues/{issue_id}/`
exists too; doku-plane does not use it (cycles belong to people).

### Activities

`GET work-items/{id}/activities/` (and `…/activities/{pk}/`): paginated; `order_by` limited to `created_at`,
`updated_at` (default `created_at`, oldest first); fields `verb`, `field`, `old_value`, `new_value`,
`old_identifier`, `new_identifier`, `actor`, `epoch`, `created_at`; `created_by`/`updated_by` are excluded; comment,
vote, reaction and draft activities are filtered out (source). The reference claims filtering "by activity type and
date range"; the view reads no such parameter (source vs docs). Activities are written by a Celery task
(`issue_activity.delay`), so the newest change can appear late (source). For a state change, `old_value` and
`new_value` are state names (live).

What activities **cannot** tell (source, checked for review item 3):

- The `IssueActivity` model has `verb`, `field`, `old_value`, `new_value`, `comment`, `actor`,
  `old_identifier`, `new_identifier` and `epoch`, and nothing about the client.
- The `origin` that the views pass to `issue_activity` (`base_host(request, is_app=True)`) is only put in Redis
  for ten minutes, for webhooks (`bgtasks/issue_activities_task.py`). It is never stored with the activity.
- `actor` is the request's user. When the key belongs to the operator's own account, a change the operator makes
  in the web UI and one the automation makes through the API carry the same actor.

Activities therefore cannot attribute a state change to the synchronisation. The guarded sync relies on its
provenance comments (`sync-state:<external_id>:<n>`) instead, and does not read activities.

### Comments and the event marker

- `POST …/comments/` with `external_source` + `external_id`: **409** `{"error": "Work item comment with the same
  external id and external source already exists", "id": "<comment>"}` when the pair exists **anywhere in the
  project** (not only on that item) (source). doku-plane uses `external_source = "doku-plane:event"` and the event
  key as `external_id`: Plane enforces one comment per key.
- The public API's create and PATCH use `IssueCommentCreateSerializer`, which has **no validation**: `comment_html`
  is stored as sent (source). The web app's comment serializer (`app/serializers/issue.py`
  `IssueCommentSerializer.validate`) runs `validate_html_content` (nh3 with Plane's allow-lists) when a person edits
  a comment (source).
- The marker is a visible paragraph: `<p><code>doku-plane:event</code> <code>KEY</code></p>`. `p` and `code` are in
  nh3's default tag set (Plane adds to it); text is never removed by nh3; so the marker survives both paths. An HTML
  comment (`<!-- … -->`) is stripped by nh3 and an unlisted attribute (`data-event`) is dropped: neither is used.
  Tested by running the marker through the fake's copy of the pipeline (lxml 6.1.0, nh3 0.2.18, same allow-lists).
  Detection reads the text (`doku-plane:event` followed by the key), so a person's edit around it keeps it.
  Whether the web editor (TipTap) shows `code` marks and keeps them on edit: (live).
- The comment list is ordered `-created_at`, paginated; each comment has `actor`, `created_by`, `updated_by`,
  `external_source`, `external_id` (source). `is_member` says whether the **requesting** user is a project member,
  not the author: the demo cleanup looks at `actor`/`created_by` instead (source).

### No conditional write

No view reads `If-Match`, an ETag or a version; `PATCH work-items/{id}/` takes `updated_at` as read-only (source).
Compare-and-set is therefore done by the client: read, compare `updated_at` and the guarded fields, PATCH, read
back. The window between the second read and the PATCH is one round trip; the read-back reports what landed in it.
`updated_at` is Django's `auto_now`, so every save moves it.

**Correction (0.2.0 said otherwise):** `issue_activity` (`bgtasks/issue_activities_task.py`) runs in Celery after
every activity that names an item, the API's comment create (`comment.activity.created`) and every work-item update
included. It does `issue.updated_at = timezone.now(); issue.save(update_fields=["updated_at"])`. Consequences:

- A comment moves the item's `updated_at`, asynchronously.
- An update moves it twice: the save, then the task.
- `updated_by` stays as it was, because the task saves only `updated_at` (source).
- Bulk cycle and module membership additions pass `issue_id=None` and do not move it (source).

So a compare-and-set read taken just after a comment (an event's own comment, a broker relay) can see
`updated_at` move under it. That conflict is spurious but safe: nothing is written, and the next run retries.

The fake models the bump as asynchronous: it lands `bump_delay` requests after the comment's answer (default 0,
before the next request), and `settle()` lands every pending one. Tests can place it inside a read-to-write window
to show the race. The broker therefore relays plain comments without compare-and-set, and treats a race on a
transition as a transient failure.

**Deleted comments** (source): `IssueComment` is a soft-delete model. The API's comment list and its 409 check on
`external_source`/`external_id` both use the default manager, which excludes deleted rows. So a deleted
comment's pair is neither listed nor reserved. That is why provenance numbers (`sync-state:<id>:<n>`) are
time-based rather than counted: a count could repeat after a deletion.

### Work-item fields used by the board

`updated_at`, `updated_by`, `created_by`, `assignees` (ids), `labels` (ids), `state` (id) are in every list and
detail answer (`IssueSerializer` excludes only `description_json`, `description_stripped`) (source). The list
annotates `cycle_id` but `IssueSerializer` does not output it (source), so the board reads cycle and module
membership from `cycle-issues/` and `module-issues/`.

### Filters

The Community Edition refuses `pql` and `filters` with 400 (source). No other filter parameter is read by
`IssueListCreateAPIEndpoint.get` (state group, labels, `updated_at`: none) (source). `order_by` is checked against
`ISSUE_ORDER_BY_ALLOWLIST` (`created_at`, `updated_at`, `sequence_id`, `sort_order`, `target_date`, `start_date`,
`completed_at`, `archived_at`, `priority`, `state__name`, `state__group`, `assignees__first_name`,
`labels__name`, each also with `-`); an unknown value falls back to `-created_at` (source). doku-plane filters
client side (`board.select`). `cycles/?cycle_view=current|upcoming|completed|draft|incomplete` exists; `current`
answers a **plain list** (not paginated) (source); the board computes "active" from `start_date`/`end_date` instead.

### Modules, states, labels

- Module statuses: `backlog`, `planned` (default), `in-progress`, `paused`, `completed`, `cancelled` (source,
  `db/models/module.py`). Writable: `name`, `description` (plain text), `start_date`, `target_date`, `status`,
  `lead`, `members`, `external_source`, `external_id` (source). A duplicate name answers 400 `"Module with this name
  already exists"`; archived modules count (the constraint is on `deleted_at`) (source).
- State rename: `PATCH states/{id}/ {"name": …}` keeps the id (and every item in it). A name that exists makes the
  database refuse it: 400 `{"error": "The payload is not valid"}` (IntegrityError mapped by `BaseAPIView`) (source).
- Labels have a writable `parent` (a label id): a label group is a parent label with children (source). Plane does
  not stop deeper nesting; doku-plane keeps one level. Whether the web UI shows API-created children under the
  group: (live).

### Members

`members/` lists active project members (`UserLiteSerializer`: `id`, names, `display_name`, `avatar`,
`avatar_url`, `email` unless the caller is a workspace guest), not paginated (source). `project-members-lite/`
adds `role`, `is_active`, `is_bot`, paginated (source). Whether the system bot (`Plane`) is a project member, and
so appears with `is_bot: true`: (live). The demo cleanup also takes bot ids explicitly (`--bot-id`).

## 0.3.0: permissions, tokens, projects and workspace reach

Read in the source at the tag, 2026-12-04, offline. Paths are under
[`apps/api/plane/`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/). The roles are `ROLE.ADMIN = 20`, `ROLE.MEMBER = 15`, `ROLE.GUEST = 5`
([`app/permissions/base.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/app/permissions/base.py)) (source).

### API tokens: per user, unscoped

- `APIKeyAuthentication` ([`api/middleware/api_authentication.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/api/middleware/api_authentication.py))
  looks the `X-Api-Key` up among active, unexpired tokens of an active user and authenticates the request **as that
  user**. Nothing else is attached to the request (source).
- `APIToken` ([`db/models/api.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/db/models/api.py)) has `label`, `description`, `is_active`, `expired_at`,
  `user`, `user_type` (human/bot) and a nullable `workspace`. Token creation
  ([`app/views/api.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/app/views/api.py)) never sets `workspace`, and no permission class reads it (source).
- **No scopes.** No field, view or permission restricts a token to a workspace, project, item, operation or
  read-only use. A token can do everything its user's workspace and project roles allow, in every workspace the
  user belongs to. The only limits are expiry (`expired_at`) and deactivation (source).
- The throttle is per token: 60 requests/minute ([`api/rate_limit.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/api/rate_limit.py)) (source).
- **Consequence:** a token handed to several agents running under one Unix account is shared by all of them. That
  is why 0.3.0 keeps the token on the orchestrator's side (the broker) and gives workers only files.

### What each role may do through the public API (`/api/v1`)

Project-level checks use the caller's `ProjectMember` row on the project in the URL (active). Workspace-level checks
use `WorkspaceMember` ([`app/permissions/project.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/app/permissions/project.py),
[`app/permissions/workspace.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/app/permissions/workspace.py), the views in `api/views/`) (source).

| Operation | Admin | Member | Guest |
|---|---|---|---|
| list projects | yes | yes | yes (only projects they belong to) |
| create a project (`ProjectBasePermission`, POST) | workspace Admin | workspace Member | no |
| update a project (PATCH) | project Admin, or workspace Admin with any project role | no | no |
| archive/unarchive a project | yes | yes (project Member) | no (unless workspace Admin) |
| read states, labels, cycles, modules, work items, activities, relations (`ProjectEntityPermission`, GET) | yes | yes | yes¹ |
| create/update work items, states, cycles, modules, relations, links; module/cycle membership | yes | yes | no |
| create/update labels (`ProjectMemberPermission`) | yes | yes | no |
| delete a work item | project Admin, or its creator | its creator | no |
| comment (`ProjectLitePermission`: any project member) | yes | yes | yes¹ |
| edit/delete a comment | any (project or workspace Admin) | own comments | own comments |
| list project members | yes | yes | yes |
| list workspace members (`WorkSpaceAdminPermission`) | yes | yes | no |

¹ A *restricted guest* has the Guest role on a project whose `guest_view_all_features` is off. They see only the
work items they created, and anything else answers 404 (`is_restricted_guest`, `guest_cannot_view_issue` in
[`api/views/issue.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/api/views/issue.py)) (source).

- There is **no per-item and no per-operation permission**. A Member can change every item of the project, and
  a Guest who can comment can comment on every item they can see (source).
- The project creator is added as project Admin (`ProjectMember … role=20`) (source).

### Relations across projects: accepted

`IssueRelationListCreateAPIEndpoint.post` ([`api/views/issue.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/api/views/issue.py)) checks the URL item in
the URL project. It filters the target ids by **workspace only** ("Relations can cross projects so only workspace
scope is enforced"). The caller needs Admin or Member on the URL project and **no role at all on the target's
project**. Ids from another workspace are dropped silently (source).

`GET …/relations/` gives each related item's **own** `project_id`
(`issue__project_id`/`related_issue__project_id`). It lists only items the caller may view (`visible_issue_q`)
and keeps archived items (`Issue.objects`). `relates_to` and `duplicate` are listed from both ends,
de-duplicated (source). The detail `GET work-items/{id}/`, however, uses `Issue.issue_objects`, which excludes
archived items, drafts and items of archived projects, and answers 404 for them (source). So a relation to an
archived item still shows, but its target cannot be read. The orchestrator's `program` view reports such a target
as an orphaned relation with status `unavailable`. A relation to a deleted item no longer shows at all, because
soft-deleted items are outside every manager, so Plane's API cannot report it. Only a desired state, as the sync
has, can detect it (`stale_relation`).

### Workspace-wide views and queries: none usable with a key

- Saved views (`IssueView`, workspace and project views) are served only by the web app's API
  (`app/urls/views.py`: `workspaces/<slug>/views/`, `…/projects/<id>/views/`). That API authenticates by
  **session only** (`DEFAULT_AUTHENTICATION_CLASSES = SessionAuthentication` in
  [`settings/common.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/settings/common.py)). `APIKeyAuthentication` is used only by
  `api/views/base.py`, so an API key cannot read or create views (source).
- The public API has **no workspace-wide list** of work items. Its two workspace-level routes are
  `GET workspaces/{slug}/work-items/search/?search=…&workspace_search=true[&limit=10]`, which matches by
  name, sequence number or project identifier (`icontains`), excludes archived projects and returns `name, id,
  sequence_id, project__identifier, project_id`, and `GET workspaces/{slug}/work-items/{IDENT}-{n}/`, which
  looks one item up by its key (source).
- The consolidated view is therefore built by the orchestrator, one project at a time
  (`doku_plane.orchestrator.program_board`). The operator can save a workspace view in the UI for people.

### Project identifier changes

- The public API's `PATCH projects/{id}/` accepts `identifier` (`ProjectUpdateSerializer` fields), rejects
  special characters, and `Project.save` upper-cases and strips it ([`db/models/project.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/db/models/project.py)).
  The identifier is at most 12 characters, and an archived project answers 400 "Archived project cannot be
  updated" (source).
- A duplicate is caught by the unique constraint (`identifier`, `workspace`, live rows). The resulting
  `IntegrityError` answers **409 `{"name": "The project name is already taken"}`**, a misleading message for an
  identifier clash (source).
- **Sequence ids survive.** `Issue.sequence_id` and `IssueSequence` are integers per project
  ([`db/models/issue.py`](https://github.com/makeplane/plane/blob/v1.5.1/apps/api/plane/db/models/issue.py)), independent of the identifier. Nothing renumbers. Ids (UUIDs),
  relations, external ids and comments are untouched (source).
- **Keys change.** The key shown and looked up is `identifier-sequence_id`, so `HOMEL-12` becomes `PROG-12`, and
  `GET work-items/HOMEL-12/` answers 404 from then on (the lookup filters `project__identifier`). Text that
  quotes old keys (descriptions, comments, Git documents) is not rewritten (source).
- The API's update path does not touch the `ProjectIdentifier` table, which project creation checks. The old
  identifier stays reserved for new projects, and the new one is guarded only by the unique constraint above
  (source). The web UI may behave differently: (live).
- The orchestrator stores item **ids** and external ids, never keys. Keys in the mirror are regenerated on each
  broker run. A rename therefore costs nothing but the old keys in prose.

### Comments and authorship (for the broker)

- Every comment the broker relays is made with the orchestrator's key, so Plane records its user as `actor` and
  `created_by`. A relayed worker comment is told apart from the lead's own comments by `external_source =
  doku-plane:event` with an `external_id` starting with `relay:`. The web UI never sets these two fields, but
  its API does not protect them: `app/serializers/issue.py` `IssueCommentSerializer` has `fields = "__all__"`
  and does not list them as read-only. A signed-in member could therefore send them by hand (source). The
  classification is safe in that direction, because the relay marker only **removes** trust (a comment that
  carries it is never an instruction). Trust itself comes from the author being in the broker's
  `trusted_authors`. The author is taken from `created_by`, which both serializers keep read-only and the server
  fills from the session or key. `actor` is set from the request user on create, but the web app's
  `IssueCommentSerializer` leaves it writable, so a comment's author could re-attribute it on edit. A comment
  whose `actor` differs from `created_by` is therefore never trusted (source). Worker text cannot carry a marker at all, because the
  broker escapes every `doku-plane:` inside it and posts it in a quoted frame.
- Comment lists are ordered `-created_at`, paginated, and include each comment's `actor` (source).

### Live checks for 0.3.0 (lead, on SYNCTEST and a second throwaway project)

13. **Token reach**: `whoami` with the orchestrator's key, then `GET projects/` shows every project the user is a
    member of. Confirm in the profile's API-token page that tokens have no scope setting.
14. **Cross-project relation**: `doku-plane create-item --project SYNCTEST2 --relates-to SYNCTEST-1 …` →
    `GET …/relations/` on both ends lists the other with its own `project_id`. The UI shows the link on both boards.
15. **Key lookup**: `GET work-items/SYNCTEST-1/` answers the item, and `work-items/search/?search=…&workspace_search=true`
    finds it.
16. **Identifier change** (on the throwaway project only): `doku-plane project update --project SYNCTEST2
    --identifier SYNCTESTB --allow-identifier-change` → sequence numbers unchanged, `SYNCTEST2-1` answers 404,
    `SYNCTESTB-1` answers. Check what the UI shows for old links. Decide HOMEL→PROG from this.
17. **Adopt**: a UI-created item; `doku-plane adopt --item SYNCTEST-n --external-source verify --external-id
    TASK-900` sets the pair, and a second adopt with another id is refused.
18. **Broker round trip**: a policy with one worker on a SYNCTEST item, `doku-plane worker progress …`, then
    `doku-plane broker process` → one relay comment with the quoted frame (escaped marker text shows as typed).
    Run it again → nothing new. `broker deliver` copies an operator comment into the inbox once. After `worker ack`
    and another `broker process` + `deliver`, it is gone from the inbox.
19. **Worker create / propose-dependency**: lands in Backlog with `proposed`, related to the assignment. A
    proposal adds `proposed-dep`, and `doku-plane accept-dependency` creates `blocked_by` and removes the label.
20. **Mirror permissions**: `broker mirror --out …` leaves files mode 0640 and directories 0750, readable by the
    workers' group.

## Live checks for 0.2.0 (lead, on the throwaway project SYNCTEST)

1. **Marker**: `doku-plane event --project SYNCTEST --external-source verify --external-id TASK-056 --to <state>
   --event-key live-1 --comment-file note.md` → `applied`; the comment shows `doku-plane:event live-1` in the web
   UI; edit the comment's text in the UI and run the same command again → `unchanged`. `GET …/comments/` still
   carries `external_source: doku-plane:event`, `external_id: live-1`.
2. **Project-wide comment 409**: same `--event-key live-1` on TASK-055 → `failed`, `status 409`.
3. **updated_at**: after step 1, the comment moves the item's `updated_at` within seconds (the Celery task;
   corrected from 0.2.0), while `updated_by` stays the key's user. Measure the delay: an event run right after
   another may report a spurious `conflict`.
4. **Conflict**: start an `event` with `--dry-run` to read, change the state in the UI, run the event → `conflict`
   (exit 3), nothing written.
5. **Archive**: a module with status `planned` → `archive` answers 400 (the message above); set `cancelled`,
   archive → gone from `modules/`, listed in `archived-modules/`; unarchive restores it. A cycle with a future
   `end_date` → 400; a past one archives. `archive-project` on SYNCTEST at the end (`--confirm SYNCTEST`).
6. **Module membership removal**: sync with `--owned-module`, drop an item's module in the input, apply → the item
   leaves the module and stays in the project.
7. **Activities**: `GET …/activities/` after a state change shows `field: state` with state **names** and the
   key's user as `actor`.
8. **Members**: `project-members-lite/` answers for an API key; check whether the `Plane` bot appears with
   `is_bot: true` (else pass its id with `--bot-id`).
9. **Label groups**: `doku-plane setup apply --spec setup.json` with a group and children → the UI shows them grouped.
10. **State rename**: `setup` renaming `Todo` → `Ready` keeps the items in it (same state id).
11. **Demo cleanup** (HOMEL, after SYNCTEST): `demo-cleanup plan` lists the 7 onboarding items, 3 modules, 2
    cycles as candidates before any `apply`. Record, for the seed data, `updated_at - created_at` (the default
    `--edit-window` of 5 s must cover the seed's own saves, else they are refused: the safe outcome) and the
    actors of their activities after creation (the seed's must be bots or absent).
12. **Rate**: a `board` on HOMEL costs about 5 requests plus one per cycle and per module; confirm against the
    60/minute throttle with `-v`.
