---
title: AGENTS.md
description: ''
published: true
tags: []
editor: markdown
---

# AGENTS.md

> **Source:** doku-automation/doku-netbox-sdk · commit [5a962fbab14b](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/commit/5a962fbab14b844abb2a389a1d701196961012f7/AGENTS.md) · `AGENTS.md` · [on v0.8.0](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/tag/v0.8.0/AGENTS.md)

Guidance for people and coding agents working on `doku-netbox`.

## Layout

```
src/doku_netbox/
  client.py      NetBox REST client (urllib): list/get/create/update. No delete, by design.
  models.py      Ref, Operation, Plan (the plan file format "doku-netbox-plan/3"), IntendedMachine, PlannedMachine
  config.py      YAML configuration and its validation
  observe.py     Proxmox observations as data: recording -> snapshot (no Proxmox client, no credentials); observed,
                 not observed, confirmed absent (`observation`)
  intended.py    intended machines from a list or a saved `tofu output`
  plan.py        compute_plan: read-only reconciliation -> Plan; Planner (public: planner_factory, Planner.key); DEVICE_FIELDS, the device
                 custom fields of the hardware identity (system_uuid, firmware, hardware_fingerprint, ssh_host_key)
  apply.py       apply_plan: preflight checks, then creates/updates from the plan only
  allocation.py  allocation check of a saved OpenTofu plan; next free VMID/address
  hardware.py    a hardware observation (`doku.hardware-observation/1`) bound to a device and reconciled as a plan; `fill_device`, `fill_primary_mac`, `fill_inventory_item`: the fill-only rule for single observed fields, public (conflicts in `Planner.conflicts`)
  guards.py      facts a plan read and relied on without writing (`guard` of an operation): checked in apply's preflight and again at the write
  installation.py an installation result (`doku.installation-result/1`) read with the contract's consumer rules and reconciled as a lifecycle move
  hosts.py       resolve a host, reserve addresses, lifecycle state, host intent (`doku.host-intent/1`)
  leases.py      lease acquire/release/list of fixed slots, each write through a plan and apply_plan
  jsonschema.py  a small JSON Schema validator (stdlib); schemas/ holds the contract schemas this package carries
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
   text that is cut goes through `redact.clip` (redact first, then cut); identities (serial, system UUID, WWN, hardware fingerprint, SSH host key) in a line for people are `redact.fingerprint`s
   (`redact.shown`), also in a `Conflict`. Only a plan's `body` and `lookup` and
   the snapshot of `discover` (never to a terminal without `--stdout`) hold a hardware address. TLS
   verification stays on.
6. **No installation names in code.** No URLs, organisation, site or tag names, and no repository layout
   (such as `terraform/stacks`) in `src/`: they belong in the configuration. `tests/test_config.py` checks
   for some of them.
7. **Observations are data.** This package does not talk to Proxmox and holds no Proxmox credential.
   Three states, never mixed: a guest is *observed* (listed and described), *not observed* (listed, not described:
   node down or not answering, configuration unreadable, state `unknown`) or *confirmed absent* (not listed while
   the node that held it answered). Nothing is planned from a guest that is not observed, and nothing is flagged
   gone unless its absence is confirmed (`observe.observation`); an empty listing, or one that shares no guest with
   the NetBox records of its cluster (lease slots and records tagged `gone` aside), confirms nothing, records no
   new guest and revives no gone-tagged record, and a listing item is never dropped.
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
  `.forgejo/workflows/release.yml` releases only a tag on a commit reachable from `main` whose name is
  `v` + the package version. Its first job (`verify`, read-only token) tests, builds and checks the files against the
  tag (`.forgejo/scripts/sdk_release_check.py`, a copy of homelab-iac's; change it there first) and hands them with their
  SHA-256 to the second job (`release`, the job's own write token, no secret, standard-library Python only:
  `.forgejo/scripts/forgejo_release.py`, ported from doku-ansible-collection), which checks them again and attaches them
  to the repository's release for the tag, their SHA-256 in its notes. The workflow creates no tag and uploads nothing to the
  registry; a version is installed from its release URL, pinned by hash. A file already attached under another size is an error.
- CI tooling is pinned: actions by commit SHA, the build backend exactly (`pyproject.toml`), and `twine check`'s tool
  by hash in `.forgejo/requirements/upload.txt` (regenerate it with the command at its top).
