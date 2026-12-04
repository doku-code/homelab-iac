# Fake doku-plane 0.2.0 (offline tests only)

An in-memory stand-in for the doku-plane 0.2.0 interface that `scripts/plane_api.py` calls (TASK-063's
contract): `Plane`, `PlaneError`, `load_items`, `SyncOptions`, `ensure_states`, `read_live`, `compute_plan`,
`apply_plan`, `board.read_board`/`board.ready`, `events.transition`. The tests put this directory first on
`PYTHONPATH`; the real package is never needed. State lives in the JSON file named by `FAKE_PLANE_STORE` (or in a file of that name beside the package), so
several processes (Make, plane-task.py, plane-board.py) see one Plane. `"down": true` in the store makes every
call fail like an unreachable server; `"race": ["TASK-x"]` moves the item's `updated_at` between the read and
the write of the next transition (a concurrent edit).
