---
title: Changelog
description: ''
published: true
tags: []
editor: markdown
---

# Changelog

> **Source:** doku-automation/doku-plane-sdk · commit [0ce9d769e79f](https://git.doku-lab.net/doku-automation/doku-plane-sdk/src/commit/0ce9d769e79fccb4d632541a0c7f3cbf095b77a0/CHANGELOG.md) · `CHANGELOG.md` · [on v0.3.0](https://git.doku-lab.net/doku-automation/doku-plane-sdk/src/tag/v0.3.0/CHANGELOG.md)

All notable changes to this package. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the package uses [Semantic Versioning](https://semver.org/).

## \[0.3.0\] - 2026-12-04

The collaborative multi-agent model (TASK-063, design revision 2). Workers work offline on a mirror and an outbox;
only the broker, on the orchestrator's account, holds the key. Orchestrator operations work across projects.
Permissions, token scope, relations across projects, workspace reach and identifier changes were verified from
the Plane CE v1.5.1 source (`docs/plane-api.md`, section 0.3.0, live checks 13–20).

### Added

- `doku_plane.protocol`: the worker request schema `doku-plane-request/1`.
  - It covers the request id, worker, session, operation, item and fields of the nine operations: `progress`,
    `evidence`, `blocker`, `clarify`, `review-request`, `ready-for-review`, `ack`, `create` and
    `propose-dependency`.
  - Unknown fields and operations are refused.
  - Control, bidirectional and zero-width characters are removed, and limits refuse rather than truncate.
  - Reserved markers are defanged.
- `doku_plane.worker` (CLI `doku-plane worker …`) is offline, with no network and no key.
  - Reads: `mine`, `backlog [--project]`, `show ITEM`, `comments ITEM`, `inbox`.
  - Writes: each operation appends one validated line to `<spool>/<worker>/outbox.jsonl`.
- `doku_plane.broker`:
  - `Policy` (`doku-plane-policy/1`): per worker an assignment, allowed projects and operations; global limits,
    reserved markers, the create and dependency labels, and per-operation transitions, never into a completed or
    cancelled state.
  - `process_outbox`: validates each request and executes it idempotently, with event key
    `relay:<worker>:<request id>` and a provisional identity on created items. Outcomes go to `relayed.jsonl` or
    `rejected.jsonl` with the reason. Worker text is posted escaped and defanged in a fixed quoted frame.
  - `export_mirror`: writes the open items per project, one file per assigned item, and the comments on the
    assigned and related items, with modes 0640/0750.
  - `deliver_messages`: a durable cursor plus processed ids, exactly-once delivery, and re-delivery without
    duplicates until `ack`. Trust is decided by `created_by` in `trusted_authors`, a matching `actor`, and not
    being relayed text.
- `doku_plane.orchestrator`:
  - `ItemRef` / `Workspace`: a key `PROJ-12`, a Plane id, or an external identity;
  - `create_work_item` in any project, with relations across projects;
  - `adopt`;
  - `accept_dependency` / `decline_dependency`;
  - `program_board`: ready, blocked, unblocked, proposals, orphaned relations and unacknowledged messages;
  - `ensure_project` / `update_project` (an identifier change needs explicit consent).
- Client: `get_work_item_by_key` (`work-items/{IDENT}-{n}/`), `search_work_items`. Events: `item_event` (by Plane
  id, with a caller-built HTML body).
- CLI: `broker process|mirror|deliver`, `program`, `create-item`, `adopt`, `accept-dependency`,
  `decline-dependency`, `project create|update|archive` (`archive-project` stays).
- `examples/policy.json`.

### Changed

- AGENTS invariant 2 now applies to the sync, the board and `transition`. The orchestrator and the broker address
  items by key or id, never by title. New invariant 10: workers never hold the key.
- The fake Plane groups relations like v1.5.1, with each related item's own project and every relation type. It
  enforces project identifier rules, a 409 on a PATCH that takes another item's external pair, key lookup,
  search and workspace members.

### Security and robustness (re-review of 0.3.0)

- **Spool and ledger.** The broker keeps every record in a ledger directory its caller passes (`--ledger`, e.g.
  `.local/plane-sync/broker/`): relayed and rejected requests, outbox positions and attempts, the delivery
  state. In the workers' spool it reads only `outbox.jsonl` and publishes copies: `inbox.jsonl`,
  `rejected.jsonl` and the new `status.json`.
  - Every spool name is opened relative to the worker directory's descriptor with `O_NOFOLLOW`, and must be a
    regular file with one link.
  - A copy is written to an `O_EXCL` temporary file and renamed over its name; a name that is not a regular file is
    refused.
  - This closes a hole: before, a worker could symlink `rejected.jsonl` to the lead's `~/.bashrc` and have the
    broker append to it.
- **Acks** are checked against the ledger: the message must be pending for that worker. Deleting or rewriting
  spool files neither replays a request nor drops a message. Under one shared uid, though, a co-worker can append
  an ack in another worker's name and so acknowledge that worker's message: a limit of shared-uid deployments.
- **Relays.**
  - Plain comments carry no compare-and-set.
  - A race on a transition is a transient failure, retried on the next run.
  - A transition the guard refuses is not applied, and the text is still posted with the reason.
  - No transition from or to a completed or cancelled state, whatever the policy.
  - `process_outbox` and `deliver_messages` take one `flock` (`--lock`).
- **Hostile input.** The outbox is read line by line, with per-line and per-run limits (`limits.run_requests`,
  `limits.run_bytes`). Garbage, deep nesting (`RecursionError`) and oversized lines are rejected one by one. A
  spool the broker refuses is reported for that worker only.
- **Failures.** A deterministic 4xx (not 408 or 429) rejects the line with Plane's reason. A transient failure is
  retried up to `limits.attempts` times (default 5), then rejected.
- **Binding.** Requests are bound to their item: `item` is required for every operation but `ack`, and the
  worker CLI stamps it from the mirror. The broker refuses a request whose item is no longer the assignment.
- **Delivery.** Cursors are per worker and item: comment ids with a version hash, and an overlap window for
  trimming. An edited comment is delivered again as a new version (`version`, `supersedes`), and a late comment
  is still delivered.
- **Mirror trust.** Comments carry `trusted_for`, the workers assigned to their item; any other worker reads them
  as untrusted.
- **Provenance.** A state-change activity newer than the last `sync-state` comment removes the base. Numbers are
  never reused (they are time-based). Adoption records the state the sync wrote.
- **Fake Plane.** The `updated_at` save after a comment is asynchronous (`bump_delay`, `settle()`).
- **API changes.** `deliver_messages(api, assignments, trusted_authors, *, spool_dir, ledger_dir, …)` replaces
  the cursors-file form, and `program_board(..., ledger=…)` replaces `cursors=`.
- **README.** It now says that consumers who assign agents by label must pass `--exclusive-label-prefix`; it
  stays opt-in.

### Bounded broker runs (third review of 0.3.0)

- **Outbox reading.** An oversized line is identified by its offset and the hash of its first `limits.request`
  bytes, and its end is looked for within `limits.line_scan` (1 MiB) only. An outbox with more than
  `limits.outbox_unread` (64 MiB) unread bytes is refused. A sparse 16 TiB outbox no longer holds the lock for
  hours.
- **Run-wide failures.** 401, 403, and a 404 on a path that is not a work item stop the run (`aborted`); nothing
  is recorded for the line.
- **Attempts.** Plane being unavailable (no answer, 408, 429, 5xx) never counts as an attempt; only failures
  specific to the line do. A line still failing after `limits.give_up_after` (24 h) is rejected, but only in a
  run where Plane answered something.
- **Fairness.** Workers are served round-robin, one request per turn, within per-run budgets: `run_requests`
  (now 20), `run_bytes` (4 MiB), `run_calls` (60 Plane requests) and `run_rejections` (20).
- **Ledger growth.**
  - A compact `handled.tsv` index replaces re-reading the record files on each run.
  - Record files rotate to `.1` past `limits.record_bytes`.
  - The status totals live in the state.
  - A worker past `limits.reject_alarm` rejections is listed in `warnings`.
- **Roots.**
  - The spool root, the ledger root and the lock's directory are opened with `O_NOFOLLOW` and must belong to the
    broker's user (or root) with no group or other write access.
  - A ledger or lock inside the spool is refused.
  - A worker directory on another filesystem (a mount, FUSE) is refused.
  - Worker directories are created with mode 2770 whatever the umask.
- **Ledger writes.**
  - Appends complete short writes and start a fresh line after a crash.
  - A ledger save that fails for one worker is that worker's problem only.
- **Client.** `Plane.answered` counts 2xx answers.
- **Documented deployment requirements.**
  - Every parent of the spool closed to workers.
  - The ledger on another filesystem.
  - The group and setgid bit of worker directories.
  - No FUSE for workers.
  - A runtime limit on the broker unit.
  - The shared-uid limit (a co-worker can forge an ack).

### Fixed (review of 0.2.0)

- Events: the guard and compare-and-set apply to every event that writes anything (state, priority, labels, a
  comment). A comment-only event re-reads the item first. New `exclusive_label_prefix` (`event
  --exclusive-label-prefix agent:`) refuses a second label of the prefix. An event counts as recorded only through
  the comment's `external_source`/`external_id` pair written by the key's user; a text marker never counts.
- Sync: every work-item PATCH is compare-and-set. The sync re-reads the item, merges the labels it does not own
  from that read, writes, and reads back. A concurrent label is no longer overwritten by a title, description or
  label update.
- Sync, guarded policy: planning states move when the item is still in the state the sync wrote last. Provenance
  is kept in `sync-state:<external_id>:<n>` comments; a person's state is kept and reported as `people_state`.
- Demo cleanup: "never edited" no longer rests on `updated_by`. It means `updated_at` within `--edit-window`
  seconds of `created_at`, plus no activity after creation by an actor who is not a bot. At apply, module and
  cycle members are re-read too. Each candidate module or cycle carries its `members` (an added field).
- Docs: a comment does move the item's `updated_at` (Plane's activity task saves it), contrary to 0.2.0. Activities
  cannot tell the automation from the operator. The fake bumps `updated_at` on every API comment.

No plan or result JSON shape changed: `PLAN_FORMAT` and `RESULT_FORMAT` stay `/2`.

## \[0.2.0\] - 2026-12-04

Orchestration capabilities (TASK-063): the board, guarded transitions, ownership policies and a planned demo
cleanup, verified against the Plane CE v1.5.1 source (see `docs/plane-api.md`, section 0.2.0, and its live checks).

### Breaking

- Plan and result JSON: `PLAN_FORMAT` `doku-plane-plan/2`, `RESULT_FORMAT` `doku-plane-apply/2`. Both gain
  `drift[]` and `conflicts[]` (and their counts in `summary`); relations the input no longer lists move from
  `orphaned` (`kind: relation`) to `drift` (`kind: stale_relation`); state and priority updates and orphan moves
  carry `expect` (the values the compare-and-set checks).
- Retries: at most `max_attempts` attempts per request, default **3** (0.1.0: 6). `max_retries` is still accepted
  (attempts = retries + 1).
- `SyncResult.ok` is false when a conflict remains; `apply` exits 3 when there are conflicts and no failure.

### Added

- Client: archive/unarchive of projects, cycles and modules (`archive_*`, `unarchive_*`, `list_archived_*`);
  `remove_module_work_item`; `list_activities`; `list_project_members` / `list_project_members_lite` (`is_bot`);
  `get_comment`; `list_work_items(order_by=)`; `client.Destructive` (`delete_work_item`, `delete_module`,
  `delete_cycle`) for the demo cleanup only. The public API at v1.5.1 has **no work-item archive** and **no
  relation removal**; server-side filters (state group, labels, `updated_at`) do not exist on the Community
  Edition: `board.select` filters client side.
- `doku_plane.board`: `read_board` → `BoardItem` (external id, id, sequence id, title, state name and group,
  priority, cycle and whether it is active, modules, assignee display names, labels, `updated_at`, `updated_by`);
  `ready` (priority, then active cycle, then natural external-id order; no `agent:` label), `in_flight`,
  `select`. CLI `doku-plane board [--ready --ready-state S | --in-flight]`.
- `doku_plane.events`: `transition` and `set_priority` with compare-and-set (expected values, `updated_at`
  re-read before the write, read-back after) and one comment per event key (`external_source`
  `doku-plane:event`, `external_id` the key, and a visible `<code>` marker that survives Plane's sanitisers).
  Statuses `applied`, `unchanged`, `conflict`, `refused`, `failed`. CLI `doku-plane event` and
  `doku-plane priority` (exit 0 applied/unchanged, 3 conflict, 1 refused/failed).
- Sync: `DesiredItem.modules` (several), `SyncOptions.owned_modules` (membership removed only inside them),
  module specs in the items file (`modules: [{name, description, status}]`, created or updated, never deleted),
  `priority_policy` `own|create-only`, `state_policy` `guarded` with `StateGuard` (people states kept, event states
  set otherwise reported as drift, an unbacked Done reverted with a comment) and per-item `done_backed`,
  `owned_label_groups`, `remove_relations` (refused: no endpoint), drift `restored` for a person's edit of a field
  the source owns (guarded mode). CLI flags `--state-policy guarded --guard F`, `--priority-policy`,
  `--owned-module`, `--owned-label-group`, `--max-attempts`.
- `doku_plane.projects`: `ensure_states` (renames from `rename_from` keep the state id), `ensure_labels` (label
  groups), `plan_setup` / `apply_setup`; CLI `doku-plane setup plan|apply --spec F`.
- `doku_plane.demo`: `plan_demo_cleanup` (exact names, no external source, `updated_by` the creator or a bot, no
  member comment, modules/cycles holding no other item) and `apply_demo_cleanup` (re-checks each record; deletes
  work items, archives modules (set to cancelled first when needed) and ended cycles, deletes other cycles). CLI
  `doku-plane demo-cleanup plan|apply --names-file F [--bot-id ID]`.
- CLI `doku-plane archive-project --project P --confirm IDENTIFIER [--dry-run]`.
- Examples: `guard.json`, `setup.json`, `demo-names.json`.
- Fake Plane: timestamps and actors, activities, comment 409s (project-wide) stored as sent, archive rules, soft
  deletes, module-membership removal, members-lite, label parents, `before` hooks for concurrent edits.

### Safety

- Invariant 1 now reads "never delete, except the demo cleanup"; a test asserts that only `demo.py` reaches
  `Destructive` and that no other module sends a raw DELETE. A DELETE is never retried after a 5xx.
- Key-leak tests extended to the event, archive and demo-cleanup paths.

## \[0.1.0\] - 2026-12-04

First release (TASK-056, part 1): a client for the public API of Plane Community Edition v1.5.1 and a generic,
idempotent one-way synchronisation of work items.

### Added

- `doku_plane.client.Plane`: list/get/create/update for projects, states, labels, work items (`work-items/`),
  relations, comments, cycles and their items, modules and their items; members and `users/me`; lookup of a work
  item by external source and id; project resolution by id, identifier or name. Standard library only (`urllib`),
  cursor pagination (`per_page`/`cursor`, `next_cursor`/`next_page_results`), TLS always verified.
- Retries: 429 for every method (Plane's throttle refuses before writing), 500/502/503/504 and connection errors
  for GET and PATCH only; the wait honours `Retry-After`, then `X-RateLimit-Reset`, else exponential backoff with
  jitter, capped at 120 s.
- `PlaneError` with `method`, `path`, `status`, Plane's `reason` and the decoded body (409 answers carry the
  existing id).
- `doku_plane.sync`: `load_items` (validation), `read_live`, `compute_plan` (pure), `apply_plan`. Matching by
  `external_source` + `external_id`; creates, updates of the changed fields only, cycle/module membership,
  `blocked_by` relations after every item exists, orphans reported (moved to a state only with a flag), labels and
  states created only with a flag, a 409 on create adopts an item created meanwhile, per-item failures.
- Ownership options: `--owned-label-prefix` / `SyncOptions.owned_label_prefixes` (the sync owns only labels in
  those namespaces and keeps every other label; without a prefix labels are only added; an input label outside
  the prefixes is an `ItemsError`; a prefix must end with `:` or `/`), and `--state-policy own|create-only` / `SyncOptions.state_policy` (default
  `own`: a state changed by hand in Plane is set back; `create-only`: set on creation only, so a missing state
  is a problem only for items to be created and for the orphan state).
- `SyncOptions.validate` and `OptionsError`; `compute_plan` and `read_live` validate before anything else.
- A missing label or state is one problem per name, with `name` and the affected `items`.
- `doku_plane.markdown`: a small, safe Markdown → HTML renderer (emphasis applies to text only, never inside links
  or code; nested placeholders, such as a code span inside a link label, are fully expanded, and a placeholder
  left unexpanded raises `MarkdownError` instead of reaching Plane; NUL in the text passed to it is dropped) and
  the canonical form used to compare descriptions with what Plane stores. Control characters in titles,
  descriptions (fenced code included) and metadata are refused earlier, by `load_items`.
- Console script `doku-plane` with `plan`, `apply`, `whoami` and `items list`; JSON on standard output, the log on
  standard error.
- `docs/plane-api.md`: what was verified of the Plane API v1 at v1.5.1, with links to the source and the reference.
- Offline tests with a fake Plane HTTP server (pagination, 409, 429 with `Retry-After`, redirects, failure
  injection) that sanitises descriptions with Plane v1.5.1's own pipeline (lxml 6.1.0, nh3 0.2.18 and its
  allow-lists, test dependencies only; `renovate.json` disables updates of nh3 and lxml, which follow Plane's
  pins); Forgejo CI and release workflows.
- README: ownership rules and when to switch them, and the steps of the verification against a live instance.

### Safety

- No delete method, no delete operation; tests assert that no DELETE request is sent.
- The API key is read from `PLANE_API_KEY` only, refused without echo when it holds whitespace or control
  characters, and scrubbed from every error (HTTP reason phrase included), log line and answer body.
- No redirect is followed: a 3xx fails with its status and the target's scheme and host, so the key never
  reaches another host or plain http, and a POST is never turned into a GET.
- `load_items` refuses control characters other than tab, newline and carriage return (U+0000–U+0008, U+000B,
  U+000C, U+000E–U+001F, U+007F) in titles, descriptions and metadata keys and values, with an `ItemsError` naming
  the item and the field (never the text). NUL makes Plane answer 400 on every apply; the others would be stored
  as invisible noise.
- An external source or id with leading or trailing whitespace is refused (Plane trims it, which would defeat
  matching and duplicate the item on every run).
- Transport errors outside `OSError` (`http.client.HTTPException`) are `PlaneError`s; an answer without an `id` is
  a failure of that item, never a crash of the run. An item seen twice across shifting pages is not a duplicate.
- `X-RateLimit-Reset` is used for 429 only; 5xx retries use `Retry-After` or the backoff.
