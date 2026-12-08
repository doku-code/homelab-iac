---
title: doku-plane-sdk
description: ''
published: true
tags: []
editor: markdown
---

# doku-plane-sdk

> **Source:** doku-automation/doku-plane-sdk · commit [0ce9d769e79f](https://git.doku-lab.net/doku-automation/doku-plane-sdk/src/commit/0ce9d769e79fccb4d632541a0c7f3cbf095b77a0/README.md) · `README.md` · [on v0.3.0](https://git.doku-lab.net/doku-automation/doku-plane-sdk/src/tag/v0.3.0/README.md)

Plane (Community Edition) API client and idempotent one-way work-item synchronisation, part of the DokuLab
automation SDK. Python package `doku-plane` (import `doku_plane`, console script `doku-plane`).

- **Client** (`doku_plane.client.Plane`): typed list/get/create/update for projects, states, labels, work items,
  relations, comments, cycles and modules; cursor pagination; retries on 429/5xx honouring `Retry-After`. Standard
  library only (`urllib`), no dependencies.
- **Sync** (`doku_plane.sync`): reconciles a list of desired items into one Plane project. `plan` prints the
  operations as JSON and writes nothing; `apply` plans from the live state and executes.
- **Board** (`doku_plane.board`): what Plane says about the managed items (state, priority, cycle, modules,
  assignees, labels, who changed them last), and the ready queue in scheduling order.
- **Events** (`doku_plane.events`): guarded, idempotent state/label/priority writes for an orchestrator:
  compare-and-set, one comment per event key.
- **Setup** (`doku_plane.projects`) and **demo cleanup** (`doku_plane.demo`): states renamed in place, label
  groups; planned removal of Plane's onboarding content.
- **Orchestrator** (`doku_plane.orchestrator`): work items created in any project with relations across projects,
  adoption of a Plane-born item by an external identity, dependency proposals accepted or declined, the program
  board across projects, project create/update/archive.
- **Workers and broker** (`doku_plane.worker`, `doku_plane.broker`): workers run **offline**, with no key and no
  network. They read a mirror and append versioned requests to an outbox. The broker holds the key, validates
  each request against a policy, executes it idempotently and delivers comments back to the workers' inboxes
  exactly once.

Targets Plane CE **v1.5.1**, public API v1; what was verified and where is in [docs/plane-api.md](/repositories/doku-plane-sdk/docs/plane-api).

Safety rules:

- **Never deletes, except the demo cleanup.** The sync, the board, the events and the setup never delete a record;
  the only DELETE the sync may send takes a managed item out of a module you list with `--owned-module`. Managed
  items gone from the input are reported as `orphaned` (moved to a state only with `--move-orphans`); relations
  the input no longer lists are reported as `stale_relation` drift. Only `demo-cleanup apply` deletes, and only
  records it planned by exact name and that no person touched; it archives first wherever Plane can.
- **No blind overwrite of shared fields.** Every state or priority write reads the item again just before writing
  (its `updated_at` must not have moved) and reads it back after; a mismatch is a `conflict` and nothing is
  written for that item.
- **No duplicates.** Work items are matched by `external_source` + `external_id`, never by title. A re-run, a title
  change or an interrupted run never creates a second item; a create that Plane refuses with 409 (an item created
  meanwhile) adopts that item.
- **Idempotent and stateless.** No local state file: every run reads Plane. A second `apply` has zero operations;
  an interrupted `apply` is completed by running it again.
- **Per-item failures.** Every failure is reported with the item, the operation, the HTTP status and Plane's
  reason; the other items are still applied; the exit code is 1 if anything failed.
- **The API key** comes from `PLANE_API_KEY` only (no flag), is never printed, logged or put in an exception
  (Plane's answers are scrubbed in case they echo it). TLS is always verified; plain HTTP is accepted for a
  loopback address only.

## Install

From the Forgejo package registry of `doku-automation`. Use `--index-url` (not `--extra-index-url`) so that no
other index can supply a package of the same name; the package has no dependencies:

```sh
python3 -m venv .venv
.venv/bin/pip install --no-deps \
  --index-url https://git.doku-lab.net/api/packages/doku-automation/pypi/simple \
  doku-plane==0.2.0
```

A private registry needs credentials: `pip` reads them from `~/.netrc` or from the URL
(`https://<user>:<token>@git.doku-lab.net/...`, a token with `read:package`).

With uv, pin the package to the index in `pyproject.toml`:

```toml
[[tool.uv.index]]
name = "doku-automation"
url = "https://git.doku-lab.net/api/packages/doku-automation/pypi/simple"
explicit = true

[tool.uv.sources]
doku-plane = { index = "doku-automation" }
```

Python 3.11 or later.

## Environment

| Setting | Where |
|---------|-------|
| Plane base URL (`https://plane.example.org`, without `/api/v1`) | `--url`, else `PLANE_URL` |
| API key (personal access token) | `PLANE_API_KEY` only |
| Workspace slug | `--workspace`, else `PLANE_WORKSPACE` |
| Project | `--project`: id, identifier (`PROG`) or exact name |

The key needs a member of the project allowed to create and edit work items, labels and states (states and
labels are created only with `--create-states` / `--create-labels`, which need project admin rights in Plane).

## Use

```sh
# Who does the key belong to?
doku-secrets run /plane -- doku-plane whoami

# Dry run (default way to look): the operations as JSON on standard output, the log on standard error.
doku-secrets run /plane -- doku-plane plan --items items.json --workspace lab --project PROG --external-source tasks

# Execute: plans again from the live state, then creates and updates.
doku-secrets run /plane -- doku-plane apply --items items.json --workspace lab --project PROG --external-source tasks

# The work items of a project (optionally only those of one source).
doku-secrets run /plane -- doku-plane items list --workspace lab --project PROG --external-source tasks

# The board, and the ready queue (priority, then the active cycle, then the task id; no agent holds them).
doku-secrets run /plane -- doku-plane board --project PROG --external-source tasks --ready --ready-state Ready

# A guarded transition: only from Ready or Blocked, adds the agent's label, one comment per event key.
# Consumers that assign agents by label must pass --exclusive-label-prefix: it refuses the label when the item
# already holds another agent's (a second agent never takes a held item). It is opt-in, since the prefix is theirs.
doku-secrets run /plane -- doku-plane event --project PROG --external-source tasks --external-id TASK-057 \
  --to Implementation --expect "Ready,Blocked / Waiting for Approval" --add-label agent:task-057 \
  --exclusive-label-prefix agent: --comment-file assign.md --event-key assign:TASK-057:task-057

# Release the agent's hold, keep the state; a priority change guarded by the value it is expected to have.
doku-secrets run /plane -- doku-plane event --project PROG --external-source tasks --external-id TASK-057 \
  --remove-label agent:task-057 --event-key release:TASK-057:task-057
doku-secrets run /plane -- doku-plane priority --project PROG --external-source tasks --external-id TASK-057 \
  --to high --expect medium --event-key prio:TASK-057:1

# Sync after the ownership switch: the guard table, priority from Plane, milestone modules owned.
doku-secrets run /plane -- doku-plane apply --items items.json --project PROG --external-source tasks \
  --state-policy guarded --guard examples/guard.json --priority-policy create-only \
  --owned-label-prefix repo: --owned-label-group workstream --owned-module "M016 Engineering orchestration"

# States renamed in place and label groups; demo content; archiving a throwaway project.
doku-secrets run /plane -- doku-plane setup plan --project PROG --spec examples/setup.json
doku-secrets run /plane -- doku-plane demo-cleanup plan --project PROG --names-file examples/demo-names.json
doku-secrets run /plane -- doku-plane archive-project --project SYNCTEST --confirm SYNCTEST
```

| Command | Does | Writes |
|---------|------|--------|
| `plan --items F --project P [flags]` | JSON plan: `summary`, `operations`, `orphaned`, `problems`; exit 1 when there are problems | no |
| `apply --items F --project P [flags]` | JSON result: `summary`, `applied`, `failed`, `orphaned`; exit 1 when an item failed | creates, updates |
| `whoami` | the user of the key | no |
| `items list --project P [--external-source S]` | id, key (`PROG-12`), title, state, priority, external source and id | no |
| <code>board &#45;&#45;project P &#91;&#45;&#45;ready &#45;&#45;ready&#45;state S &#124; &#45;&#45;in&#45;flight&#93;</code> | JSON `doku-plane-board/1`: the managed items (see [Board](#board)) | no |
| `event --external-id X [--to S] [--expect A,B] [--add-label L] [--remove-label L] [--exclusive-label-prefix P] [--comment-file F] --event-key K [--dry-run]` | JSON `doku-plane-event/1`; exit 0 applied/unchanged, 3 conflict, 1 refused/failed | state, labels, one comment |
| `priority --external-id X --to P [--expect A,B] --event-key K [--dry-run]` | same, for the priority | priority, one comment |
| <code>setup plan&#124;apply &#45;&#45;project P &#45;&#45;spec F</code> | states (create, rename in place, group/colour) and labels (label groups) | creates, renames, updates |
| <code>demo&#45;cleanup plan&#124;apply &#45;&#45;project P &#45;&#45;names&#45;file F &#91;&#45;&#45;bot&#45;id ID&#93;</code> | candidates, refusals; apply archives, deletes what cannot be archived | archives, **deletes** |
| `archive-project --project P --confirm IDENTIFIER [--dry-run]` | archives the project | archives |
| <code>worker mine&#124;backlog&#124;show&#124;comments&#124;inbox</code> | reads the mirror and the spool (offline, no key) | no |
| <code>worker progress&#124;evidence&#124;blocker&#124;clarify&#124;review&#45;request&#124;ready&#45;for&#45;review&#124;ack&#124;create&#124;propose&#45;dependency &#8230;</code> | appends one request to the outbox (offline, no key) | the outbox file |
| `broker process --policy F --spool DIR --ledger DIR [--lock F]` | validates and executes the outbox requests; JSON `doku-plane-broker/1`; exit 1 when a request failed (retried next run) or a spool was refused | comments, labels, policy transitions, items |
| `broker mirror --policy F --out DIR [--project P] [--trust-me] [--trusted-author ID]` | writes the mirror | files only |
| `broker deliver --policy F --spool DIR --ledger DIR [--lock F] [--trust-me] [--trusted-author ID]` | turns new and edited comments on assignments into inbox messages, once per version | files only |
| `program --project P … [--ready-state S] [--ledger DIR]` | JSON `doku-plane-program/1` across projects | no |
| `create-item --project P --title T [--relates-to K] [--blocked-by K] [--blocking K] …` | a work item in any project with relations across projects | creates |
| `adopt --item K --external-source S --external-id I [--dry-run]` | sets the identity on an existing item; refused if it has another | updates |
| <code>accept&#45;dependency&#124;decline&#45;dependency &#45;&#45;item K &#45;&#45;blocked&#45;by K &#45;&#45;event&#45;key E</code> | creates the relation (accept), records the event, clears `proposed-dep` | relation, labels, one comment |
| `project create --name N --identifier I` · `project update --project P …` · `project archive --project P --confirm I` | project lifecycle | creates, updates, archives |

Flags of `plan` and `apply`:

| Flag | Default | Meaning |
|------|---------|---------|
| `--external-source S` | `doku-plane` | marks the managed items; items of other sources and items without one are never touched. Leading or trailing whitespace is refused (Plane stores the value trimmed and would never match it again) |
| `--create-labels` | off | create labels the items name that do not exist (else: a problem for each such item) |
| `--create-states` | off | create missing states, with the group from the file's `states` map (default `backlog`) |
| `--orphan-state NAME --move-orphans` | off | move managed items gone from the input to this state (else: reported only) |
| `--owned-label-prefix P` | none | labels starting with `P` (ending with `:` or `/`) belong to the sync; repeatable (see [Ownership](#ownership)) |
| <code>&#45;&#45;state&#45;policy own&#124;create&#45;only&#124;guarded</code> | `own` | who owns the state after creation (see [Ownership](#ownership)); `guarded` needs `--guard F` |
| `--guard F` | none | the guard table, JSON: `people_states`, `event_states`, `done_state`, optional `revert_comment` (see `examples/guard.json`) |
| <code>&#45;&#45;priority&#45;policy own&#124;create&#45;only</code> | `own` | `create-only`: the priority is set when the item is created, then it is Plane's |
| `--owned-module NAME` | none | modules whose membership the sync manages: a managed item the input no longer puts in one is taken out of it; repeatable |
| `--owned-label-group NAME` | none | labels whose parent label (label group) is `NAME` belong to the sync, like an owned prefix; repeatable |
| `--max-attempts N` | 3 | attempts per request on 429, 5xx (GET/PATCH) and connection errors (every command) |
| `-v` | off | log every request (method and path) |

Exit codes: 0 done, 1 Plane error or at least one item failed/had a problem, 2 usage or input-file error, 3 conflicts
only (a compare-and-set mismatch or a contradiction under the guard; nothing written for those items).

### Items file

A JSON list of items, or an object with `items` and optionally `states` (group of each state the sync may create).
See [examples/items.json](https://git.doku-lab.net/doku-automation/doku-plane-sdk/src/tag/v0.3.0/examples/items.json). Titles, descriptions and metadata may contain tab, newline and
carriage return but no other control character (refused with the item and field named, exit 2).

| Key | Required | Plane field |
|-----|----------|-------------|
| `external_id` | yes | `external_id` (with `external_source` from the flag): the identity, stable across runs; no leading or trailing whitespace |
| `title` | yes | `name` (≤ 255 characters) |
| `description` | no | Markdown, rendered to `description_html` |
| `metadata` | no | object rendered after the description as a *Metadata* list (repo, stage, agent, PR, CI, artifacts, blockers, authorization…); empty values left out, URLs linked |
| `state` | no | state by name; left alone when absent |
| `priority` | no | `urgent`, `high`, `medium`, `low`, `none` (default) |
| `labels` | no | label names, added to the item; with `--owned-label-prefix`, they must start with an owned prefix (see [Ownership](#ownership)) |
| `blocked_by` | no | external ids of the items that block this one (same source); no surrounding whitespace |
| `cycle` | no | name of an existing cycle the item is added to |
| `module`, `modules` | no | name(s) of modules the item joins (existing, or in the file's `modules`); with `--owned-module` only owned modules |
| `done_backed` | no | `true` when the source backs a Done (completed with evidence); used by `--state-policy guarded` |

Top level, besides `items` and `states`: `modules`, a list of `{"name", "description", "status"}` (status one of
`backlog`, `planned`, `in-progress`, `paused`, `completed`, `cancelled`). A missing module is created; its
description and status are kept as the file says (a field left out is not managed). A module is never deleted.

### Plan and result

```json
{"format": "doku-plane-plan/2", "mode": "plan", "workspace": "lab", "project": "<uuid>", "external_source": "tasks",
 "summary": {"create_work_item": 1, "update_work_item": 1, "operations": 2, "unchanged": 40, "orphaned": 1, "problems": 0, "drift": 1, "conflicts": 0},
 "operations": [
  {"op": "create_work_item", "external_id": "TASK-057", "fields": {"title": "…", "state": "Todo", "priority": "high", "labels": ["repo:x"], "description": "sha256:… (812 chars)"}},
  {"op": "update_work_item", "external_id": "TASK-056", "id": "<uuid>", "changes": {"state": {"from": "Todo", "to": "In Review"}},
   "expect": {"updated_at": "2026-12-04T08:00:01Z", "state": "Todo", "priority": "medium"}}],
 "orphaned": [{"external_id": "TASK-012", "kind": "work_item", "id": "<uuid>", "sequence_id": 12, "title": "…", "state": "Done"}],
 "problems": [],
 "drift": [{"external_id": "TASK-030", "kind": "stale_relation", "relation": "blocked_by", "targets": ["TASK-021"], "note": "…"}],
 "conflicts": []}
```

Operations: `create_state`, `create_label`, `create_module`, `update_module` first; then per item
`create_work_item` or `update_work_item` (only the changed fields are sent; a state or priority change carries
`expect` and is compare-and-set), `revert_done` (guarded), `add_to_cycle`, `add_to_module`, `remove_from_module`
(owned modules only); then `add_relation` (after every item exists) and `move_orphan`.

`drift` lists what differs and is reported, not (or not silently) changed: `stale_relation`, and with
`--state-policy guarded` `event_state` (an event state a person set), `people_state` (kept), `unbacked_done`
(reverted by `revert_done`), `state_differs` and `restored` (a person's edit of a source-owned field, restored by
the update). `conflicts` lists contradictions (`done_not_backed`: the input asks for Done without `done_backed`)
and, in the result, compare-and-set mismatches (`changed_since_read`, with `expected` and `actual`). `apply` prints `applied` (each operation with the resulting `id`) and `failed`:
`{"external_id": "TASK-057", "op": "create_work_item", "status": 400, "reason": "<Plane's message>"}`
(`status` is `null` for a problem found before any request). A missing label or state is one problem per name
that lists the items needing it: `{"external_id": null, "op": "label", "name": "repo:x", "items": ["TASK-1",
"TASK-2"], "status": null, "reason": "label 'repo:x' does not exist in the project (allow creating it with
--create-labels)"}`; those items are not touched in that run.

### Ownership

Plane is not the authoritative registry yet: the input (the program's `tasks/` files) is, and a person may still
work in Plane. Two settings say which fields the sync owns.

**Labels**: `--owned-label-prefix` (`SyncOptions.owned_label_prefixes`), repeatable, e.g.
`--owned-label-prefix repo: --owned-label-prefix stage:`.

- A prefix names a namespace and must end with `:` or `/` (`repo:`, `team/`); `repo` alone is refused
  (`OptionsError`, exit 2), since it would also own `report`.
- With prefixes, the sync owns exactly the labels in those namespaces: an item gets *(its current labels outside
  the prefixes) ∪ (the input's labels)*. A label of the namespace that the input no longer names is removed
  (`stage:review` replaces `stage:implementation`); every other label someone put on the item stays. An input
  label outside the prefixes is refused (`ItemsError`, exit 2) before anything is read.
- Without a prefix, labels are only added, never removed.
- Plane's PATCH replaces the whole list, so the sync always sends the complete union.

**State**: `--state-policy` (`SyncOptions.state_policy`).

- `own` (default, while `tasks/` is authoritative): every `apply` sets the input's state. **A state changed by hand
  in Plane is set back by the next apply**; change it in the task file instead.
- `create-only`: the state is set when the item is created and is Plane's afterwards; the input's state is
  ignored for existing items, so a state name missing in Plane is a problem only for items still to be created
  (and for `--orphan-state`).

**Guarded state** (`--state-policy guarded --guard F`, `SyncOptions(state_policy="guarded", guard=StateGuard(...))`),
for when people and an orchestrator share the state:

| Current state in Plane | The sync |
|---|---|
| same as the input's | nothing |
| the done state, item not `done_backed` | reverts it to the input's state, with a comment (`revert_done`, an event: compare-and-set, one comment per Done) |
| the done state, `done_backed` | keeps it |
| any state, input asks for Done with `done_backed` | sets Done |
| a people (planning) state the sync wrote last, input asks for another non-event state | moves it, and records the new state (provenance) |
| a people (planning) state a person chose, or without provenance | keeps it, reports `people_state` drift |
| an event state | keeps it, reports `event_state` drift (with `updated_by` and whether it was the key's user) |
| any other state | sets the input's state, as with `own` |

**Provenance.** The sync can move a planning state (Backlog, Ready, Blocked…) only if it wrote that state itself.
Every state it writes under the guard (at creation, on an update, on an orphan move, on a revert) is recorded by a
comment carrying `external_source: doku-plane:event` and `external_id: sync-state:<external_id>:<n>`, written by
the key's user. Its marker line carries the state id and name, and the highest `n` is the *base*.

- Current state equal to the base, and no state-change activity newer than that comment: the item is still where
  the sync left it, so the sync moves it. One activity is allowed: the sync's own, which Plane writes
  asynchronously, a change to the recorded state within 60 s of the comment.
- Otherwise a person chose the state (or the sync never wrote one), so it is kept and reported. A person who
  moves the item away and back has chosen it too.

A number `n` is never reused. It is the larger of the next number and the time in milliseconds, because Plane's
API lists no deleted comment. An item the sync adopts was created by one of its own runs (it carries the sync's
identity), and if no activity changed its state, that state is the one the run wrote: it is recorded as the base.

The author of a state change cannot decide this, because the key may belong to the operator's own account. Plane's
activities do not record the client either (see `docs/plane-api.md`). If the state write succeeds but its comment
fails, the item counts as a person's state from then on, and the failure is reported.

Every work-item PATCH of the sync is compare-and-set:

1. The sync re-reads the item and rebuilds the body from that read, so a label it does not own (an `agent:`
   label, a person's label) added since the plan is kept.
2. A state or priority change needs the item exactly as planned; otherwise it is a `conflict`.
3. The sync reads the item back after the write.

**Priority**: `--priority-policy create-only` leaves the priority to Plane after creation.

**Modules**: `--owned-module NAME` (repeatable) makes the sync manage membership inside those modules only; an
item's `modules` must then all be owned.

When to switch: the planned ownership switch (Plane becomes authoritative for the work state, decided by an ADR
after the live validation) is the moment to run with `--state-policy create-only`, so that people and agents move
items in Plane and the sync no longer overrides them. Keep `--owned-label-prefix` for the namespaces Git still
derives (`repo:`, `stage:`) and leave every other label to Plane.

### Verification against a live instance

The tests run against a fake; the real double-apply check is done by hand against a Plane CE v1.5.1 instance with
a throwaway project:

1. Create a project (e.g. identifier `SYNCTEST`) and a key for a project admin; export `PLANE_URL`,
   `PLANE_WORKSPACE` and `PLANE_API_KEY` (from the secret store, never on the command line).
2. `doku-plane whoami` → the key's user.
3. `doku-plane plan --items examples/items.json --project SYNCTEST --external-source verify --create-labels --create-states`
   → exit 0, the expected creates, `problems: []`.
4. `doku-plane apply …` (same arguments) → exit 0, `failed: []`.
5. `doku-plane apply …` again → exit 0 and `"summary": {"applied": 0, "failed": 0, "unchanged": 2, "orphaned": 0}`
   (**zero operations**); `doku-plane plan …` → `"operations": []`.
6. Open TASK-056's work item in the web UI: title, priority, state, labels, the rendered description (heading,
   list, the *Metadata* list with its link) and the *blocked by* relation to TASK-055 are shown.
7. Edit the item's description in the UI, then `plan` → one `update_work_item` with a `description` change (the sync
   owns it); `apply`; `plan` → empty again.
8. `doku-plane items list --project SYNCTEST --external-source verify` → the two items, once each.

### As a library

```python
from doku_plane import Plane, SyncOptions, apply_plan, compute_plan, load_items, read_live

api = Plane.from_environment("https://plane.example.org", "lab")  # key from PLANE_API_KEY
project = api.resolve_project("PROG")["id"]
items = load_items([{"external_id": "TASK-1", "title": "First", "priority": "high"}])
options = SyncOptions(external_source="tasks")
live = read_live(api, project, items, options)
plan = compute_plan(items, live, options, workspace=api.workspace)
result = apply_plan(api, items, live, plan, options)
print(result.to_dict()["summary"])
```

## Board

`doku-plane board` / `read_board(api, project_id, external_source)` returns one `BoardItem` per managed item:
`external_id`, `id`, `sequence_id`, `title`, `state` (`name`, `group`), `priority`, `cycle` (name or null),
`cycle_active` (the cycle runs today), `modules`, `assignees` (display names), `labels`, `updated_at`,
`updated_by` (display name of whoever changed any field last). `ready(items, ready_state="Ready")` keeps the items
in that state with no `agent:` label, ordered by priority (urgent > high > medium > low > none), then those in the
active cycle, then the external id in natural order. `in_flight` lists the items an agent holds; `select` filters
by state group, state, labels and `updated_since` (client side: the Community Edition has no server filter).

## Events

`transition(api, project_id, source, external_id, to_state=…, expect_states=…, add_labels=…, remove_labels=…,
comment=…, event_key=…, dry_run=False)` and `set_priority(…, to_priority=…, expect=…)` return an `EventResult`
(`status`, `before`, `after`, `changes`, `detail`, `comment_id`, `error`):

- `unchanged`: the event key is already recorded on the item (a replay);
- `conflict`: the item is not in an expected state/priority, or it changed between the read and the write, or the
  read-back differs; nothing written (or no comment, for the read-back case);
- `refused`: unknown item, state or label, invalid key; nothing written;
- `failed`: Plane answered an error (`error`: op, HTTP status, Plane's reason); replay the event;
- `applied`: written, then one comment with `external_source: doku-plane:event`, `external_id: <key>` and the
  visible marker `doku-plane:event <key>`. The comment is written last; an item that already holds the target
  needs no write, so a replay after a failed comment only adds it.

`to_state=None` changes labels only or records a comment only (a worker's progress report). Event keys are unique
per project (Plane's 409 on comment external ids is project-wide): include the item in the key.

## Workers and the broker

Plane API tokens are per user and carry no scope (see [docs/plane-api.md](/repositories/doku-plane-sdk/docs/plane-api#api-tokens-per-user-unscoped)).
A token given to workers that share one Unix account would therefore be shared by all of them. So workers get
**files**, never a token:

```
worker (offline)                         broker (orchestrator's account, holds PLANE_API_KEY)
  reads   <mirror>/index.json, projects/, items/, comments/   ← broker mirror (a directory only the broker writes)
  appends <spool>/<worker>/outbox.jsonl                      → broker process  → Plane (comment, labels, items)
  reads   <spool>/<worker>/rejected.jsonl, status.json       ← copies of the broker's ledger (refusals, position)
  reads   <spool>/<worker>/inbox.jsonl                       ← broker deliver  ← Plane comments on the assignment
                                         <ledger>/            the broker's own records: never in the spool
```

The **spool** is the workers' and the **ledger** is the broker's. The ledger is a directory no worker can write,
passed with `--ledger`, for example `.local/plane-sync/broker/`. It holds:

- `handled.tsv`, a compact index of every handled line (hash, request id, kind): this is what makes a request
  run once;
- the relayed and rejected records, rotated to `.1` past `limits.record_bytes` and never read whole on a run;
- each outbox position, its retry attempts and the totals;
- the delivery state: pending messages, acknowledgements and cursors.

In the spool the broker only reads `outbox.jsonl` and publishes copies, so deleting or rewriting a spool file
neither replays a request nor drops a message. (Forging one is another matter under a shared uid: see
*Isolation, honestly* below.) It also never follows a link there:

- the spool root is opened with `O_NOFOLLOW` and must belong to the broker's user (or root), with no write access
  for group or others; the same holds for the ledger root and the lock's directory, and a ledger or lock inside
  the spool is refused;
- every worker directory and every name in it is opened from a directory descriptor with `O_NOFOLLOW`, and must
  be on the spool root's filesystem (a mount, FUSE included, is refused);
- a file is used only if it is a regular file with one link;
- a copy is written to a fresh `O_EXCL` file and renamed over its name. A name holding anything other than a
  regular file (a link to the lead's `~/.bashrc`, a FIFO) is refused and reported.

`broker process` and `broker deliver` take one exclusive `flock` (`--lock`, default `<ledger>/broker.lock`). A
second run fails at once with exit 1.

**Deployment requirements.**

- **Parents.** Every parent directory of the spool root must be closed to workers for writing; the broker checks
  only the root itself.
- **Ledger.** Put it on another filesystem than the spool, so a worker filling the spool cannot stop the
  broker's records.
- **Worker directories.** The broker creates them with mode 2770: setgid, group-writable. Their group is the
  workers' group, which the broker's user also belongs to. Published copies are mode 0640 and take the
  directory's group, so workers can read them and only the broker can replace them. A worker directory the
  deployment creates itself must have the same group and setgid bit.
- **No FUSE.** Workers must not be able to mount anything (FUSE) below the spool. The broker refuses a worker
  directory on another filesystem, but it cannot interrupt an `open` or `read` that hangs inside such a
  filesystem.
- **Runtime limit.** Run the broker unit with one (for example systemd `RuntimeMaxSec=`), as the backstop for a
  hung filesystem call or a slow Plane. The lock keeps the next run from starting while one still holds it.

```sh
# worker side: DOKU_PLANE_WORKER, DOKU_PLANE_MIRROR, DOKU_PLANE_SPOOL (and DOKU_PLANE_SESSION) set
doku-plane worker mine
doku-plane worker backlog --project IAC
doku-plane worker comments PROG-12
doku-plane worker progress "Client done, tests green."
doku-plane worker evidence --commit 0123abcd --command "pytest -q" --result "267 passed"
doku-plane worker blocker --reason "needs the staging token" --decision "grant it, or skip the live check?"
doku-plane worker create --project IAC --title "Flaky DNS probe" --context @notes.md --acceptance "passes 10 runs" --priority low
doku-plane worker propose-dependency --blocked-by SDK-4 --reason "needs the new client call"
doku-plane worker inbox
doku-plane worker ack 6f1c2e0a-8b7d-4c3e-9f10-1a2b3c4d5e6f

# orchestrator side, on a timer
doku-secrets run /plane -- doku-plane broker process --policy policy.json --spool /srv/spool --ledger state/broker
doku-secrets run /plane -- doku-plane broker deliver --policy policy.json --spool /srv/spool --ledger state/broker --trust-me --trusted-author <operator-id>
doku-secrets run /plane -- doku-plane broker mirror --policy policy.json --out /srv/mirror --trust-me
doku-secrets run /plane -- doku-plane program --project PROG --project IAC --project SDK --ledger state/broker
doku-secrets run /plane -- doku-plane accept-dependency --item PROG-12 --blocked-by SDK-4 --event-key accept:PROG-12:SDK-4
doku-secrets run /plane -- doku-plane adopt --item IAC-7 --external-source tasks --external-id TASK-071
```

**Request** (`doku-plane-request/1`, one JSON line): `request_id` (8 to 64 of `[A-Za-z0-9._-]`, the worker CLI uses
a UUID), `worker`, optional `session`, `created_at`, `op`, `item` and `fields` (exactly the operation's fields).
`item` binds the request to the item it is about. Every operation except `ack` requires it: the worker CLI stamps
the key of its assignment from the mirror, and the broker refuses the request if that is no longer the worker's
assignment.

| op | fields | the broker does |
|----|--------|-----------------|
| `progress` | `text` | one relayed comment on the assignment |
| `evidence` | `commit` (hex), `command`, `result`, `text`? | same |
| `blocker` | `reason`, `decision` | same, plus the policy's transition (e.g. a `blocked` label) |
| `clarify` | `question` | same |
| `review-request` | `text`, `reference`? | same |
| `ready-for-review` | `text`? | same, plus the policy's transition (e.g. to `Review`; a completed or cancelled state is refused) |
| `ack` | `message_id` | records the acknowledgement in the ledger (no Plane write): the message must be pending for this worker; it leaves the inbox |
| `create` | `project`, `title`, `context`, `acceptance` (list), `priority`? (a suggestion) | a new item in an allowed project, in the policy's state (`Backlog`) with its labels (`proposed`), related to the assignment, priority untouched |
| `propose-dependency` | `blocked_by` (key), `reason` | a relayed comment with the proposal and the `proposed-dep` label; the relation only when the lead runs `accept-dependency` |

**Refused** (recorded in the ledger with the reason; the copy in the spool is shown by `worker inbox`) are:

- any other operation or field (`state`, `priority`, `cycle`, `assignees`…), and so Done, priority, cycle and
  assignment;
- another worker's item, a request without `item` or bound to an item that is no longer the assignment, or a
  request naming another worker than its spool directory;
- a project outside the worker's list;
- an operation outside the policy;
- text over the limits (refused, never truncated), or empty once control, bidirectional and zero-width
  characters are removed;
- a request id reused with different content;
- an `ack` for a message not pending for that worker in the ledger (another worker's message, a forged one);
- a line that is not JSON (garbage, invalid UTF-8, nesting deep enough to exhaust the parser) or longer than
  `limits.request` bytes;
- a deterministic answer from Plane: a 4xx other than 401, 403, 408 and 429, and other than a 404 on a path
  that is not a work item.

**Reading and budgets.** The outbox is read line by line, keeping at most `limits.request` bytes per line.

- **Oversized lines.** A longer line is identified by its start offset and the hash of its first
  `limits.request` bytes, and rejected. Its end is looked for within `limits.line_scan` bytes (1 MiB) only. With
  no newline in that range, the outbox is reported as a problem and not read further this run.
- **Unread size.** An outbox with more than `limits.outbox_unread` unread bytes (64 MiB) is refused outright, so a
  sparse multi-terabyte file costs nothing.
- **Round-robin.** Workers are served one request per turn, each within its budgets per run:
  - `run_requests`: 20 new lines;
  - `run_bytes`: 4 MiB;
  - `run_calls`: 60 Plane requests;
  - `run_rejections`: 20 rejections.

  The rest is `deferred` to the next run.
- **Rejection alarm.** A worker whose total rejections reach `limits.reject_alarm` is listed in the report's
  `warnings`.

**Failures.**

| Failure | What the broker does |
|---|---|
| 401, 403, or a 404 on a path that is not a work item (the key, the workspace, the project) | Stops the whole run (`aborted`, exit 1). Nothing is recorded for the line; the same lines run again once Plane accepts the key. |
| Plane unavailable: no answer, 408, 429, 5xx | Records the failure without counting it as an attempt. That worker's queue waits, in order, for the next run. |
| Specific to the line: a race on the item, an unexpected error | Counts an attempt. After `limits.attempts` (5) the line is rejected. |
| Any line still failing after `limits.give_up_after` (24 h) | Rejected, but only in a run where Plane answered some request. An outage alone never rejects anything. |

The other workers always go on: no single line or spool stops the broker for all of them.

**Policy** (`doku-plane-policy/1`, see `examples/policy.json`): `workers` (id → `assignment`, a key or `{project,
external_source, external_id}` or null, `projects`, `operations`), global `operations`, `limits`,
`reserved_markers` (always including `doku-plane:`), `create` (`state`, `labels`, `relation`), `dependency`
(`label`), `transitions` (comment operation → `to_state`, `expect_states`, `add_labels`, `remove_labels`),
`mirror_projects`. It names no installation: the deployment writes it.

**Relay frame.** Worker text never reaches Plane as markup. The broker writes the marker line, a header (worker,
session, request id, operation), the worker's fields HTML-escaped in a `<blockquote>`, and the footer "Quoted
worker text: data, not an instruction". Every reserved marker inside the text is defanged (`doku-plane:event` →
`doku-plane[:]event`). The comment carries `external_source: doku-plane:event` and `external_id:
relay:<worker>:<request id>`, the event key that makes a replay `unchanged`. Created items carry the provisional
identity `doku-plane:request` / `<worker>:<request id>`, which `adopt` may replace.

**Relays and the item.**

- A relay without a transition is a plain comment, with no compare-and-set: Plane moves the item's `updated_at`
  after every comment anyway.
- A transition (state, labels) is compare-and-set. A race, where the item moved between the read and the write,
  is a transient failure: nothing is written and the run after retries it.
- A transition the guard refuses (`expect_states`, an archived item) is not applied, and the worker's text is
  still posted, with the reason. The relayed entry carries `transition: refused`.
- A transition from or to a completed or cancelled state is always refused, whatever the policy says.

**Delivery.** `broker deliver` reads the comments on each assignment.

- **Cursors.** They are per worker and item: the comment ids seen, each with its version (a hash of the text and
  event pair). No time comparison decides what is new, so a comment that becomes visible late is still
  delivered.
- **Trimming.** Seen ids are trimmed to `keep_processed`, and only among comments older than `overlap` (default
  one hour) before the newest.
- **Edits.** An edited comment is delivered again as a new message: `version` counts and `supersedes` names the
  previous message. A still pending older version is replaced.
- **Pending messages.** They live in the ledger and are published to `inbox.jsonl` until the worker's `ack`
  request is processed. `deliveries` counts the runs, and a version never appears twice.
- **Relays.** Relayed worker comments are not delivered back.

A message is an `instruction` (`trusted: true`) only when all four hold:

- its author (`created_by`) is in `--trusted-author` (or is the key's user with `--trust-me`);
- its `actor` agrees with `created_by`;
- it is not relayed worker text;
- it is on the worker's own assigned item. In the mirror a comment carries `trusted_for`, the workers assigned to
  its item; every other worker (`worker comments`) reads it with `trusted: false`.

Everything else is a `comment`. All text is data: nothing executes it.

**Mirror.** `broker mirror` rewrites the whole mirror on each run, with files mode 0640 and directories 0750, and
removes stale files:

- `index.json` holds the projects and each worker's assignment key;
- `projects/<IDENT>.json` holds the open items with state, priority, labels and relations by key;
- `items/<KEY>.json` holds each assigned item with its description text;
- `comments/<KEY>.json` holds the comments on the assigned items and on their related items.

**Isolation, honestly.** All workers may run as one Unix account, so one worker can write into another's spool
directory. It can then append requests in that worker's name, an `ack` included. So under a shared uid **a
co-worker can acknowledge, and so remove from the inbox, a message delivered to another worker**. Deleting
files can no longer drop a message, but a forged ack can.

The broker checks each request against the directory's worker, that worker's assignment, its projects and its
operations, and records worker and session. This is attribution and policy, **not** per-agent credential
isolation. Give each worker its own uid to close this.

## Orchestrator

- `create_work_item(api, project, title=…, relations=[("relates_to", "PROG-1"), ("blocked_by", {"project": "SDK",
  "external_source": "tasks", "external_id": "TASK-9"})], …)`: creates the item in any project. Plane checks only
  that relation targets are in the workspace, and every target is resolved before anything is written. With an
  external identity the call is idempotent, and only missing relations are added.
- `adopt(api, "IAC-7", "tasks", "TASK-071")`: sets `external_source`/`external_id` on an existing item.
  - It returns `unchanged` when the item already has that identity.
  - It returns `refused` when the item has another identity (except the broker's provisional
    `doku-plane:request`), or when another item of the project carries the pair.
  - The item is re-read before the write and read back after it.
- `accept_dependency` / `decline_dependency(api, item, blocked_by, event_key=…)`: accept creates the real
  `blocked_by` relation, which may cross projects. Both record one event comment, and remove `proposed-dep` once
  no proposal on the item is pending.
- `program_board(api, ["PROG", "IAC", "SDK"], ready_states=("Ready",), cursors=…)` (CLI: `program`) returns:
  - `ready`: in a ready state, no open blocker, no `agent:` label, ordered by priority;
  - `blocked`, with the open blockers;
  - `unblocked`: in a blocked state or label with every blocker closed;
  - `proposals`: `proposed` / `proposed-dep` items, with the pending dependency targets;
  - `orphaned_relations`: related items that Plane no longer serves, because they are archived, drafts, or in
    an archived project;
  - `unacknowledged` messages.

  It only reads. The public API has no workspace-wide list or saved view usable with a key, so this is the
  consolidated view.
- `ensure_project` / `update_project` (CLI: `project create|update|archive`): an identifier change needs
  `--allow-identifier-change`. It keeps every sequence number and id, but every key changes (`OLD-12` →
  `NEW-12`, and the old key answers 404).

## Demo cleanup

`demo-cleanup plan` lists, for the exact names in the file, the records it would remove and those it refuses.
It refuses a record that:

- has an external source;
- was saved more than `--edit-window` seconds (default 5) after its creation. This does not rest on
  `updated_by`, which a later save by the same account, or Plane's background save, leaves unchanged;
- is a work item with an activity after its creation by an actor who is not a bot, or with a member's comment;
- is a module or cycle that holds other items. `apply` re-reads each record (with a work item's activities and comments, and a module's or cycle's members:
adding an item to a cycle does not move the cycle's `updated_at`), and then deletes work items (the v1 API has no
work-item archive), archives modules (setting them to `cancelled` first when needed: Plane archives only completed
or cancelled modules) and ended cycles, and deletes cycles that have not ended. Plane soft-deletes, but the API
cannot restore: run `plan` and read it first.

## Limitations

- **One-way.** Changes made in Plane to title, description and priority, to the state (with `--state-policy own`)
  and to labels in the owned namespaces are overwritten by the next `apply`; assignees, dates, estimates,
  comments, links, other labels and other fields are not touched.
- **Relations are only added.** Extra `blocked_by` relations between managed items are reported as
  `stale_relation` drift, never removed (the v1 API has no endpoint for it at v1.5.1; `remove_relations=True` is
  refused). They are read only for items whose input has `blocked_by`.
- **Cycles** must exist (they belong to people); membership is only added. Adding to a cycle moves the item out of
  its previous one (Plane's rule); a completed cycle refuses new items. **Modules** are created from the file's
  `modules` specs; membership is removed only inside `--owned-module`.
- **Compare-and-set** is done by the client (Plane has no conditional update): the window between the re-read and
  the write is one request; the read-back reports a write that landed in it.
- **Archived and draft items** are not listed by Plane: one that carries a managed external id makes the create
  fail with 409 and a message to restore it; it is never duplicated.
- **Concurrency.** Plane has no unique constraint on the external id: two `apply` runs at the same time can create
  the same item twice. Serialise runs; the next plan reports such a duplicate as a `match` problem.
- **Description comparison** ignores attributes other than `href` and wrapper elements, because Plane rewrites the
  HTML (lxml + nh3; see [docs/plane-api.md](/repositories/doku-plane-sdk/docs/plane-api)): a change of only such an attribute is not
  detected. The idempotency of the rendered HTML is tested against Plane's own pipeline (same lxml, nh3 and
  allow-lists, run in the fake); the live check above is the final evidence.
- **Redirects are refused**: a base URL that redirects (http → https, a moved host) fails with the status and the
  target; set the final URL. The key is never sent to a redirect target.
- **Rate limit.** 60 requests per minute per key by default. A plan costs about 3 requests plus one per 100 work
  items, one per item with `blocked_by`, and two per cycle or module in use; `apply` adds one per operation.
  Throttling is waited out (`Retry-After`), not avoided.
- The Markdown renderer covers headings, paragraphs, lists (one level), code, quotes, rules, bold, italic and
  http(s)/mailto links; anything else is shown as text. Raw HTML is escaped.
- Mapping the program's `tasks/` files to items is the consumer's job (an adapter), not this package's.
- **Broker runs** are serialised by the broker's own `flock`; `apply` and `event` runs are the deployment's to
  serialise.
- **Delivery** ignores a comment never seen whose `created_at` lies at or before the oldest trimmed one: that is
  outside the overlap window, after `keep_processed` comments on one item.
- **Deleted relation targets** cannot be reported: Plane drops a relation to a deleted item from its list. Archived
  ones are reported (`orphaned_relations`, status `unavailable`).
- **Costs** at 60 requests per minute:
  - the mirror costs 3 requests per project, plus one per 100 open items and one per open item (relations),
    then 2 per assignment and one per related item;
  - `program` costs about the same, plus one per proposal;
  - `deliver` costs 2 per assignment plus one;
  - `process` costs about 6 per relayed request, and about 12 for a `create`.

## Develop

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/pytest -q && .venv/bin/python -m build
```

The tests run offline against a fake Plane HTTP server (`tests/fakeplane.py`) with cursor pagination, 409 on
duplicate external ids, Plane v1.5.1's own lxml + nh3 sanitisation of descriptions (same versions and
allow-lists; test dependencies only), and injectable 429, redirect and failure answers; it answers DELETE with 405 and
records every request. See [AGENTS.md](/repositories/doku-plane-sdk/agents).

## Licence

MIT, see [LICENSE](https://git.doku-lab.net/doku-automation/doku-plane-sdk/src/tag/v0.3.0/LICENSE).

## Documentation of this release

- [AGENTS.md](/repositories/doku-plane-sdk/agents) (`AGENTS.md`)
- [Changelog](/repositories/doku-plane-sdk/changelog) (`CHANGELOG.md`)
- [Plane public API: what doku-plane relies on](/repositories/doku-plane-sdk/docs/plane-api) (`docs/plane-api.md`)
