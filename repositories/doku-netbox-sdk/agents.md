---
title: AGENTS.md
description: ''
published: true
tags: []
editor: markdown
---

# AGENTS.md

> **Source:** doku-automation/doku-netbox-sdk · commit [9f332b17e268](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/commit/9f332b17e26884ec4400ebae2d23bf175b356bf8/AGENTS.md) · `AGENTS.md` · [on v0.2.1](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/tag/v0.2.1/AGENTS.md)

Guidance for people and coding agents working on `doku-netbox`.

## Layout

```
src/doku_netbox/
  client.py      NetBox REST client (urllib): list/get/create/update. No delete, by design.
  models.py      Ref, Operation, Plan (the plan file format "doku-netbox-plan/1"), IntendedMachine, PlannedMachine
  config.py      YAML configuration and its validation
  observe.py     Proxmox observations as data: recording -> snapshot (no Proxmox client, no credentials)
  intended.py    intended machines from a list or a saved `tofu output`
  plan.py        compute_plan: read-only reconciliation -> Plan; Planner (public: planner_factory, Planner.key)
  apply.py       apply_plan: preflight checks, then creates/updates from the plan only
  allocation.py  allocation check of a saved OpenTofu plan; next free VMID/address
  leases.py      lease acquire/release/list of fixed slots, each write through a plan and apply_plan
  cli.py         the `doku-netbox` console script
  redact.py      hardware addresses shortened in every message, exception and line for people
tests/           pytest, offline: fixtures/ (recorded inputs), fakenetbox.py (in-memory store + HTTP server)
examples/        a documented configuration
```

## Invariants: do not break these

1. **Never delete.** No client method, plan action or code path may remove a NetBox record. A plan holds only
   `create` and `update`; `Plan.from_dict` rejects anything else. Tests assert that no DELETE request is sent.
   Releasing a lease sets the record offline and the address reserved; it removes nothing.
2. **Apply only from a plan.** `apply_plan` writes what the plan file says and nothing else, after a
   read-only preflight that refuses the whole plan if NetBox changed since it was made. The lease commands
   build their plan in memory and write through `apply_plan` too (paths limited to `LEASE_PATHS`).
3. **Idempotent.** Applying a plan twice writes nothing the second time; planning after an apply is empty.
4. **Ownership.** Fields the configuration or the observations own are written; everything else a person
   entered (placement, asset tag, comments, extra tags, names of discovered guests) is never overwritten.
   Tags are only added, except the ones the plan explicitly drops (`gone`, `needs_review`).
5. **Secrets.** The token is read from `DOKU_NETBOX_TOKEN` only, never accepted as a flag, never printed,
   logged, put in an exception or in the plan file. Serial numbers and hardware addresses never appear in
   printed output: every exception class mixes in `redact.Redacted`; review lines are `redact.RedactedLines`;
   text for people (an operation's `label` and `display`, result lines, `repr`) goes through `redact.redact`;
   text that is cut goes through `redact.clip` (redact first, then cut). Only a plan's `body` and `lookup` and
   the snapshot of `discover` (never to a terminal without `--stdout`) hold a hardware address. TLS
   verification stays on.
6. **No installation names in code.** No URLs, organisation, site or tag names, and no repository layout
   (such as `terraform/stacks`) in `src/`: they belong in the configuration. `tests/test_config.py` checks
   for some of them.
7. **Observations are data.** This package does not talk to Proxmox and holds no Proxmox credential.
8. **Dependencies.** PyYAML only at run time; HTTP through the standard library.

## Work

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/pytest -q && .venv/bin/python -m build
```

- Every behaviour change comes with a test; tests stay offline (fixtures and the fake server, no network).
- Fixtures use documentation names and addresses only (`example.org`, `192.0.2.0/24`, `198.51.100.0/24`).
- Commits follow Conventional Commits (`feat(plan): …`, `fix(apply): …`, `test(…)`, `docs(…)`, `ci(…)`).
- A change to the plan file format bumps `PLAN_FORMAT` in `models.py` and is a breaking change.
- Release: bump `__version__` in `src/doku_netbox/__init__.py` (the only place the version is written; hatch
  reads it), add a `CHANGELOG.md` entry, merge to `main`, then tag that commit `vX.Y.Z`.
  `.forgejo/workflows/release.yml` publishes only a tag on a commit reachable from `main` whose name is
  `v` + the package version; it tests, builds and uploads to the Forgejo PyPI registry. A version cannot be
  uploaded twice.
- CI tooling is pinned: actions by commit SHA, the build backend exactly (`pyproject.toml`), and the upload
  tool by hash in `.forgejo/requirements/twine.txt` (regenerate it with the command at its top).
