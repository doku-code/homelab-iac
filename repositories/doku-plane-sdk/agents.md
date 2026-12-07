---
title: AGENTS.md
description: ''
published: true
tags: []
editor: markdown
---

# AGENTS.md

> **Source:** doku-automation/doku-plane-sdk · commit [0ce9d769e79f](https://git.doku-lab.net/doku-automation/doku-plane-sdk/src/commit/0ce9d769e79fccb4d632541a0c7f3cbf095b77a0/AGENTS.md) · `AGENTS.md` · [on v0.3.0](https://git.doku-lab.net/doku-automation/doku-plane-sdk/src/tag/v0.3.0/AGENTS.md)

Guidance for people and coding agents working on `doku-plane`.

## Layout

```
src/doku_plane/
  client.py      Plane REST client (urllib): typed list/get/create/update/archive, pagination, bounded retries.
                 Plane has no record delete; Destructive (work items, modules, cycles) is for demo.py only.
  markdown.py    Markdown -> HTML for descriptions; canonical_html to compare with what Plane stores
  sync.py        load_items (validation), read_live (reads), compute_plan (pure), apply_plan (writes)
  board.py       read_board (reads), ready / in_flight / select (pure)
  events.py      transition / set_priority: compare-and-set, one comment per event key
  projects.py    setup: ensure_states (renames keep ids), ensure_labels (label groups)
  demo.py        plan_demo_cleanup (reads), apply_demo_cleanup (archives, deletes what cannot be archived)
  orchestrator.py ItemRef/Workspace (keys, ids, external identities), create_work_item (relations across projects),
                 adopt, accept/decline_dependency, program_board (reads), ensure_project, update_project
  protocol.py    the worker request schema (doku-plane-request/1), text cleaning, limits, marker defanging
  worker.py      offline worker: reads the mirror, appends to its outbox; imports nothing that talks to Plane
  broker.py      Policy, Ledger (broker-owned records), process_outbox, export_mirror, deliver_messages; spool files
                 opened without following links, copies published by O_EXCL + rename, one flock per run
  cli.py         the `doku-plane` console script
docs/plane-api.md  what was verified of the Plane API, with source links and the version
tests/           pytest, offline: fakeplane.py (in-memory store + HTTP server with 429/failure injection)
examples/        an items file
```

## Invariants: do not break these

1. **Never delete, except the demo cleanup.** No sync, board, event, setup, orchestrator or broker code path removes a
   record from Plane.
   The only DELETE they may send takes a managed work item out of a module listed in `owned_modules` (a link;
   the item stays). Deleting work items, modules and cycles lives in `client.Destructive`, which only `demo.py`
   uses, for records it planned by exact name and re-checked; it archives first where Plane can. Tests assert
   both (`test_only_the_demo_cleanup_reaches_the_deletes`, DELETE counts). Orphans and stale relations are
   reported, never removed.
2. **Match by external id only, in the sync.** The sync, the board and `transition` identify work items by
   `external_source` + `external_id`, never by title or sequence number; items of another source, or without one,
   are never touched by them. The orchestrator and the broker address an item explicitly (a key such as `PROJ-12`,
   resolved at call time, or a Plane id) and never by title; `adopt` never replaces an identity other than the
   broker's provisional `doku-plane:request`.
3. **Idempotent and stateless.** `compute_plan` after a successful `apply` is empty; no local state file. Every
   comparison must survive Plane's rewriting of what it stores (trimmed names, re-serialised HTML, id lists).
4. **Plan before apply.** `plan`, `board`, `program`, `setup plan`, `demo-cleanup plan`, `broker mirror`,
   `broker deliver` and `--dry-run` send GET requests only. `apply` executes only operations its plan made. A state or priority write is compare-and-set (read
   again before, read back after); a mismatch is a `conflict` and nothing is written for it.
5. **Per-item failures.** One item's failure never stops the others; each failure names the item, the operation,
   the HTTP status and Plane's reason. Exit 1 when anything failed.
6. **Secrets.** The key is read from `PLANE_API_KEY` only, never accepted as a flag, never printed, logged, or put in
   an exception, a plan or a result; answers that echo it are scrubbed. TLS verification stays on. No redirect is
   ever followed (urllib would forward the key to the target).
9. **Ownership.** Labels: only the configured prefixes (`owned_label_prefixes`, each ending with `:` or `/`) and
   label groups (`owned_label_groups`) are owned; without either, labels are only added. Modules: membership is
   removed only inside `owned_modules`. State: `state_policy` `own` (default), `create-only` or `guarded`
   (`StateGuard`). Priority: `priority_policy` `own` or `create-only`. External source and ids are refused, never
   stripped, when they carry surrounding whitespace.
10. **Workers never hold the key.** `worker.py` and `protocol.py` open no connection and read no key (a test runs
   every `worker` command under an audit hook that fails on any socket). Worker text is untrusted data: the broker
   validates every request against the policy, refuses rather than truncates, posts the text escaped and
   defanged inside its fixed frame, and never executes anything from a comment or a description. A message is an
   instruction only from a trusted author (`created_by`, with a matching `actor`), never from relayed text, and
   only for the workers assigned to the item it is on (`trusted_for`).
11. **The spool is the workers', the ledger the broker's.** The broker keeps every record (relayed, rejected,
   positions, attempts, delivery state) in the ledger directory its caller passes, never in the spool. In the
   spool it reads only `outbox.jsonl` and publishes copies. Each spool name is opened relative to the worker
   directory's descriptor with `O_NOFOLLOW`, must be a regular file with one link, and copies are written to an
   `O_EXCL` temporary file renamed over the name. Tests plant a link for every name. The spool root, the ledger
   root and the lock's directory belong to the broker's user and are closed to others; the ledger is never in the
   spool. Every read is bounded (per line, per run, per worker). One bad line or one bad spool never stops the
   broker for the other workers; only a run-wide failure (401, 403, a 404 not about an item) stops the run.
7. **Generic.** No installation names (URLs, workspaces, projects, label or state names) and nothing about the
   program's `tasks/` layout in `src/`: mapping tasks to items is the consumer's adapter.
8. **Dependencies.** None at run time; HTTP through the standard library.

## Work

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/pytest -q && .venv/bin/python -m build
```

- Every behaviour change comes with a test; tests stay offline (the fake server, no network).
- The fake must follow Plane's real behaviour (see `docs/plane-api.md`); when Plane is upgraded, re-verify the
  points marked *(source)* there and update the fake and the document together. The test extras pin `nh3` and
  `lxml` to the versions Plane pins, and `tests/fakeplane.py` copies its sanitiser allow-lists: keep them in step
  with the Plane version targeted (do not let a dependency bot bump them alone).
- Fixtures use documentation names only (`example.org`).
- Commits follow Conventional Commits (`feat(sync): …`, `fix(client): …`, `test(…)`, `docs(…)`, `ci(…)`).
- A change to the plan or result JSON shape bumps `PLAN_FORMAT` / `RESULT_FORMAT` in `sync.py` and is a breaking
  change.
- Release: bump `__version__` in `src/doku_plane/__init__.py` (the only place the version is written; hatch
  reads it), add a `CHANGELOG.md` entry, merge to `main`, then tag that commit `vX.Y.Z`.
  `.forgejo/workflows/release.yml` publishes only a tag on a commit reachable from `main` whose name is
  `v` + the package version; it tests, builds and uploads to the Forgejo PyPI registry. A version cannot be
  uploaded twice.
- CI tooling is pinned: actions by commit SHA, the build backend exactly (`pyproject.toml`), and the upload
  tool by hash in `.forgejo/requirements/twine.txt` (regenerate it with the command at its top).
