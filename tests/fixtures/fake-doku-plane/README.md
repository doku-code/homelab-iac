# Fake doku-plane 0.2.0+ (offline tests only)

An in-memory stand-in for the doku-plane 0.2.0 interface that `scripts/plane_api.py` calls (TASK-063 as built):
`Plane` (with the 0.1.0 client primitives the broker and promotion use: projects, work items, comments, relations,
labels, states, workspace members), `PlaneError`, `load_items`, `SyncOptions` (owned label prefixes and groups,
owned modules, guarded state, create-only priority), `ensure_states`, `read_live`, `compute_plan`, `apply_plan`
(formats `doku-plane-plan/2` and `doku-plane-apply/2`: `failed` and `conflicts` under the real names), `board.read_board`/`board.ready` (BoardItem with title, cycle_active, state {name, group}),
`events.transition` (to_state None for a label- or comment-only event). The tests put this directory first on
`PYTHONPATH`; the real package is never needed.

State lives in the JSON file named by `FAKE_PLANE_STORE` (or in a file of that name beside the package), so several
processes (Make, plane-task.py, plane-board.py) see one Plane. Projects HOMEL and SYNCTEST exist, like the live
workspace before TASK-056 (`FAKE_PLANE_PROJECTS`, comma-separated, overrides); the reconciliation creates the others
(`create_project`, `list_projects`). `items` holds the synced items keyed by external id (`project` defaults to HOMEL)
and Plane-owned items keyed `#PROJECT-n`; when a task's item is created in a second project (a migration) the older
copy is re-keyed `TASK-x@PROJECT`, and the new item gets its own id. Members: `aaaaaaaa-0000-4000-8000-000000000001` (admin) and `aaaaaaaa-0000-4000-8000-000000000002` (visitor). Switches: `"down": true` makes every call fail
like an unreachable server; `"fail_events": true` makes `transition` answer `failed`; `"race": ["TASK-x"]` moves the
item's `updated_at` between the read and the write of the next transition (a concurrent edit); `"apply_trouble":
{"TASK-x": "failed" | "conflict"}` makes `apply_plan` record that item's operations as refused or as a
compare-and-set conflict found while writing.

Guarded state (0.3.0): `sync_state` on an item stands for its `sync-state:` provenance comments (the state the sync
wrote last under the guard; set on a guarded create or state write). A planning state that differs from the input
moves only while it equals `sync_state`; otherwise it is `people_state` drift. Owned label groups: `ensure_labels`
records each label's group in `label_parents`; `"setup_fail": true` fails every setup write.

`doku_plane.broker` (0.3.0 interface, `broker.py`): `Policy.from_dict`, `process_outbox` (one comment per outbox line
on the worker's assigned item, the policy's transitions, positions in the ledger), `deliver_messages` (each new
comment on a worker's item into its `inbox.jsonl`, trusted when its author is a trusted author; relayed comments
skipped), `export_mirror` (`index.json` only), `load_delivery_state`, `BrokerBusy`, `SpoolError`. Like the SDK it
refuses a spool root, ledger or lock directory not owned by the user or writable by group or others, and `lock` is a
required argument. `"broker_abort": "<reason>"` makes `process_outbox` answer `aborted` (a 401, 403 or 404 off the
item). It tests the deployment around the broker (`scripts/plane_broker.py`); the SDK's own validation, framing,
budgets and trust rule are checked against the release by `tests/plane-contract.py`.

TASK-056 (repository projects): `list_members`/`request` (POST `projects/<id>/members`, refused with 403 for a
project in `"members_forbidden"`, 400 for a user who is not a workspace member), `update_work_item` with priority,
assignees, labels and `external_source` (the migration's retirement), comments with an external source and id (409 on
a duplicate in the project, like Plane), relations across projects (workspace-scoped), items with `created_at`,
`created_by` and the `activities` a test writes (`field`, `old_value`, `new_value`, `actor`) for the cycle.

Since the review of 3de4d09: `list_activities` (a state activity, stamped with the fake's clock, for every state
change by an event, the sync or the broker; `stamp(clock)` is the time format), comments carry `created_by`, the
fake mirror writes `comments/<KEY>.json` (`trusted_for`, `event_key`) for each assigned item, and inbox lines carry
`comment_id`: enough for the board's block evidence and the worker's inbox view.
