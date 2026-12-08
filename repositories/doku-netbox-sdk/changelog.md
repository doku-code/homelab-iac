---
title: Changelog
description: ''
published: true
tags: []
editor: markdown
---

# Changelog

> **Source:** doku-automation/doku-netbox-sdk · commit [9f332b17e268](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/commit/9f332b17e26884ec4400ebae2d23bf175b356bf8/CHANGELOG.md) · `CHANGELOG.md` · [on v0.2.1](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/tag/v0.2.1/CHANGELOG.md)

All notable changes to this package. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the package uses [Semantic Versioning](https://semver.org/).

## \[0.2.1\] - 2026-12-04

No hardware address in any output, and a supported way to extend a plan (TASK-061 follow-up). Backwards
compatible: the plan file format is unchanged (`doku-netbox-plan/1`).

### Added

- `compute_plan(..., planner_factory=None)`: the caller builds the planner (a `Planner` or a subclass, called once
  with `api`) and keeps it to add its own operations after `compute_plan` returns. They share the planner's
  cache, claimed addresses, cabled ports and pending custom fields with the package's; the plan's `operations`
  and `review` are the planner's lists. See "Extending the plan" in the README.
- `Planner.key(path, query)`: the planner's cache key, public. `doku_netbox.plan.value_key` is public; `_key`
  stays as its alias.
- `apply_plan(..., extra_paths=frozenset())` and `check_plan(..., extra_paths=...)`: API paths the caller's own
  operations write to, accepted besides `WRITABLE_PATHS` for that one call, so that a caller no longer patches
  `doku_netbox.apply.WRITABLE_PATHS`. `doku_netbox.apply.allowed_paths` gives the union and checks the paths.
- `doku-netbox discover --stdout`: print the snapshot even to a terminal.
- `doku_netbox.Planner` and `doku_netbox.redact_text` (the function `doku_netbox.redact.redact`) are exported from
  the package; the module `doku_netbox.redact` keeps its name.
- `doku_netbox.redact`: `redact`, `clip` (redact, then cut), `redact_message`, and `RedactedLines`, a list that
  stores its lines redacted.

### Changed

- `Planner.ensure` computes its cache key with `self.key(path, query)`: a subclass that overrides `key` changes
  the key `ensure` uses (before, `ensure` built the key itself).
- `Plan.review` and `Planner.review` are `RedactedLines`: a line is stored redacted when it is added (`append`,
  `extend`, `insert`, `+=`, item and slice assignment). Review lines are text for people, never keys; one that
  quotes a hardware address reads `BC:24:11:…`.
- `doku-netbox discover` without `--output` refuses (exit 2) to write the snapshot to a terminal: it holds every
  guest's hardware addresses, the one output that does so by design. A pipe or a file gets it as before.
- `repr` of `Operation` and `Plan` no longer shows the bodies, lookups and before-values (which hold hardware
  addresses for NetBox): an operation shows its id, action, path, label and field names, a plan its counts.
  `repr` of a `Ref` redacts its label.

### Fixed

- `apply` printed the lookup of a create that matched several records ("2 objects match {…}"): for
  `dcim/mac-addresses` that held the hardware address. It is now shortened to the first three octets and `…`
  (`BC:24:11:…`), as in every other message.

### Security

- Hardware addresses are redacted in every message and exception of the package (`PlanError`, `ApplyRefused`,
  the lease errors, `NetBoxError` including NetBox's own validation text, `ConfigError`, `ObservationError`,
  `AllocationError`, the CLI's usage errors including a YAML parser's quote of an input file), in review lines
  as `Plan.review` stores them (not only when printed or saved), in apply result lines and allocation lines, in
  the `label` and `display` of every operation, in `repr` of operations, plans and references, and in the CLI
  output. The `body` and `lookup` of a plan keep the value: `apply` sends it to NetBox. The snapshot of
  `discover` holds the addresses by design.
- A text is redacted before it is cut (NetBox's error answer at 400 characters, a connection error at 200), so
  no address is cut in half and shown in part; a run of two to five octets left at a cut, or next to the ` ... `
  with which PyYAML shortens a quoted line, is shortened as an address.
- An IPv6 address whose groups have two hex digits (`2001:db8:10:20:30:40:50:60`) is no longer taken for one.

## \[0.2.0\] - 2026-12-04

Leases of fixed slots for disposable machines (TASK-061), and the allocation check of a plan JSON from any path.

### Added

- `doku-netbox lease acquire --role R --owner O --ttl 24h [--name N]`: takes the first slot of the role's pool
  whose address is `reserved` (or slot N), sets the address `active` and assigns it to the slot's VM record
  (created when missing; status `active`, lease tag, custom fields lease id (UUID4), owner and expiry in ISO 8601
  UTC), then reads both again and exits 3 if another lease id is there. Prints one JSON object (name, vmid,
  address, lease_id, owner, expires). Exits 3 when no slot is free.
- `doku-netbox lease release NAME [--lease-id ID]`: record `offline`, lease fields cleared, address `reserved` and
  unassigned; nothing deleted. Refused (exit 3) when the given lease id does not hold the slot, and before any
  write when the address is assigned outside the slot's record (exit 3) or missing while the record exists
  (exit 1); releasing a free slot writes nothing.
- `doku-netbox lease show NAME [--lease-id ID]`: one slot and its holder as JSON; with `--lease-id`, exit 3
  unless that lease holds the slot (the check before using it).
- `doku-netbox lease list [--role R]`: the slots as JSON with their state (`free`, `leased`, `expired`,
  `inconsistent`, `missing`), lease id, owner, expiry and the statuses of record and address.
- Configuration section `leases` (optional): the tag, the names of the three custom fields, `max_ttl`, and pools
  of slots (role, cluster, slots with name, VMID and address). Validated: known role and cluster, no slot name,
  VMID or address used twice, no clash with the reconciliation's tags and custom fields.
- `allocation-check --plan-json FILE`: a `tofu show -json` plan read as JSON from any path, or `-` for standard
  input; refused (exit 2) when the file is not such a plan.
- `doku_netbox.leases` (`acquire`, `release`, `list_slots`) as a library.

### Changed

- `plan` creates the lease tag, the lease custom fields and each slot's address (once, as `reserved`) when
  `leases` is configured.
- `plan` no longer flags a record tagged with the lease tag whose guest is missing: a released one (no lease id)
  is not reported at all, a leased one gets a review line instead of the `gone` tag and status.
- The fake NetBox of the tests merges custom fields on PATCH, as NetBox does.

### Safety

- Every lease write goes through a plan applied by `apply_plan`: the planner's path allowlist (and the narrower
  `LEASE_PATHS`), the read-only preflight that refuses when NetBox changed since it was read, creates and updates
  only. Missing lease custom fields and the tag are created by the same plan.
- Acquire and release decide on one read of the slot and build their plan from that same read (`before` holds
  the free values), so `apply_plan`'s preflight refuses when another acquire got there first. A first-use
  acquire whose record NetBox refuses as a duplicate name exits 3 (conflict), not 1.
- NetBox has no transactions or conditional writes: the second read detects a lost race; it does not prevent
  one, and a losing acquire mid-apply can still overwrite a winner. Callers serialise acquires and confirm with
  `lease show --lease-id` before using a slot. Lease ids are not secrets. See the README.
- `Planner.ensure` takes the caller's read of an object (`current`), so a plan's `before` is that read.

## \[0.1.0\] - 2026-12-04

First release, extracted from the NetBox reconciliation of homelab-iac (`scripts/netbox-sync.py`, ADR-016,
ADR-018) and the Windmill `next_free` script.

### Added

- `doku_netbox.client.NetBox`: GET, POST and PATCH against the NetBox REST API with the standard library
  (`urllib`), pagination, v1/v2 tokens, TLS always verified, token from `DOKU_NETBOX_TOKEN` and never shown in
  messages, `repr` or exceptions. No delete method.
- `doku_netbox.observe`: Proxmox observations as data: `discover` turns a recording of the Proxmox API into a
  snapshot; `load_snapshot` reads it back with its age.
- `doku_netbox.intended`: intended machines from a list or from a saved `tofu output -json ansible_inventory`.
- `doku_netbox.plan.compute_plan`: the reconciliation as a read-only plan of creates and updates, with
  references between planned objects, review lines for what needs a person, and the ownership rules of the
  original (Git, observations and people each own their fields; addresses held by others are never taken;
  missing guests are flagged, not deleted).
- `doku_netbox.apply.apply_plan`: applies a plan file only; checks every field against NetBox first and writes
  nothing if NetBox changed since the plan; idempotent; refuses stale snapshots, old plans and plans for
  another NetBox.
- `doku_netbox.allocation`: the allocation check of a saved OpenTofu plan and the next free VMID/address of
  a role.
- Console script `doku-netbox` with `plan`, `apply --plan FILE`, `discover`, `allocation-check` and `next-free`.
- YAML configuration with no built-in installation names (tags, custom fields, site, sources, URLs and paths
  of the infrastructure code are all configured); `examples/config.yaml`.
- Offline tests with recorded fixtures and a fake NetBox HTTP server; Forgejo CI and release workflows.

### Security and safety (review before the first release)

- Tokens with whitespace, control or non-Latin-1 characters are refused without being echoed; an invalid
  header reaching `http.client` no longer surfaces its value.
- `apply` writes only to the API paths the planner uses, never lets a plan file raise the age limit, judges
  snapshot age at apply time, and takes over an existing object only when it already holds the planned values.
- VMs are never matched through a custom field NetBox does not have yet (NetBox ignores such a filter), and
  custom-field and address lookups are checked on the results; addresses match by host whatever the mask.
- `next-free` walks every range of a role; the README states what the allocation checks do not guarantee.
- Release publishes only tags on `main` that match the package version; actions pinned by SHA, hatchling
  pinned, twine installed from hash-pinned wheels in its own venv.

### Not ported from netbox-sync.py

- Hardware facts of the hosts and cables heard through LLDP (`discover-hardware`: runs a script over root SSH).
- Tailscale tunnel ends (`discover-tailscale`: SSH into containers) and Wi-Fi networks with the private overlay file.
- `prune` (deletes records; this package never deletes), `identities` (creates accounts and tokens),
  `icons` (a plugin endpoint), `export` and `document` (homelab-iac's history and documentation page).
