# Fake doku-plane 0.2.0 (offline tests only)

An in-memory stand-in for the doku-plane 0.2.0 interface that `scripts/plane_api.py` calls (TASK-063 as built):
`Plane` (with the 0.1.0 client primitives the broker and promotion use: projects, work items, comments, relations,
labels, states, workspace members), `PlaneError`, `load_items`, `SyncOptions` (owned label prefixes and groups,
owned modules, guarded state, create-only priority), `ensure_states`, `read_live`, `compute_plan`, `apply_plan`
(formats `doku-plane-plan/2` and `doku-plane-apply/2`: `failed` and `conflicts` under the real names), `board.read_board`/`board.ready` (BoardItem with title, cycle_active, state {name, group}),
`events.transition` (to_state None for a label- or comment-only event). The tests put this directory first on
`PYTHONPATH`; the real package is never needed.

State lives in the JSON file named by `FAKE_PLANE_STORE` (or in a file of that name beside the package), so several
processes (Make, plane-task.py, plane-board.py) see one Plane. Projects HOMEL, IAC, PSDK, NSDK and ASDK exist;
`items` holds the synced items keyed by external id (`project` defaults to HOMEL) and Plane-owned items keyed
`#PROJECT-n`. Members: `u-admin` (admin) and `u-guest` (visitor). Switches: `"down": true` makes every call fail
like an unreachable server; `"fail_events": true` makes `transition` answer `failed`; `"race": ["TASK-x"]` moves the
item's `updated_at` between the read and the write of the next transition (a concurrent edit); `"apply_trouble":
{"TASK-x": "failed" | "conflict"}` makes `apply_plan` record that item's operations as refused or as a
compare-and-set conflict found while writing.
