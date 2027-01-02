---
title: Changelog
description: ''
published: true
tags: []
editor: markdown
---

# Changelog

> **Source:** doku-automation/doku-netbox-sdk · commit [5a962fbab14b](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/commit/5a962fbab14b844abb2a389a1d701196961012f7/CHANGELOG.md) · `CHANGELOG.md` · [on v0.8.0](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/tag/v0.8.0/CHANGELOG.md)

All notable changes to this package. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the package uses [Semantic Versioning](https://semver.org/).

## \[Unreleased\]

## \[0.8.0\] - 2027-01-02

### Added
- Device fields of the hardware identity (work package 1296, first step; approved by the operator on 2027-01-02):
  `plan.DEVICE_FIELDS` and `plan.ensure_device_fields` declare the `dcim.device` custom fields `system_uuid`,
  `firmware_version`, `firmware_date` (a date), `hardware_fingerprint` and `ssh_host_key` in the plan that first writes them.
  Fill-only: written while empty; a different held value is a conflict, except the firmware, where a newer one (by its date)
  is a review line; nothing held is written over.
- `hardware_fingerprint`: a short digest of the identity evidence (`hardware.fingerprint_of`, `HardwareObservation.fingerprint`),
  a hint, never proof. It names the identity form it was made from (`system:` serial and UUID; `cards-parts:` wired cards and
  component serials, the rule of 1293), holds no time, temporary name, dynamic address or health value, and is not made from
  an incomplete read (a review line says why): an anomaly stops it, except a maker's `placeholder`.
- `ssh_host_key`: the SHA256 fingerprint of the installed system's ed25519 host key, written from a passed installation result
  that fits its device only (`installation.write_ssh_host_key`), never from an observation: filled while empty, and another held
  key replaced (a new installation has a new key; ADR-034 as amended), as an update line that says so, with no value.
- `host fields` (`hardware.plan_device_fields`): declares the device fields and moves each system UUID out of
  `local_context_data.system_uuid` into its field, one update per device that clears that one key and keeps the others.
- `HardwareObservation.firmware_version` and `firmware_date` (as `YYYY-MM-DD`).

### Changed
- The system UUID is the device field `system_uuid`. It is read from the field and, during the move, from
  `local_context_data.system_uuid` too; when they disagree nothing is bound, moved or filled by it (a conflict), and
  `hardware.held_uuid` and `host resolve` refuse. It is written to the field only: `reconcile` moves a UUID held in the local
  context in its one update of the device.
- A passed installation result may now plan one update (the host key) where it planned none.
- Printed plans show the hardware fingerprint and the SSH host key as fingerprints, as serials are (`redact.IDENTITY_FIELDS`).
- The guard of a device identified by its cards and components covers the field `system_uuid` as well.

### Compatibility
- The plan format stays `doku-netbox-plan/3`. A NetBox token that writes these plans needs to add custom fields once (or
  run `host fields` with one that may).

## \[0.7.0\] - 2027-01-01

### Added
- A machine without a usable system serial or UUID (the maker left placeholders) is identified by every permanent address of its
  wired cards and its component serials (work package 1293). `bind_device`, and through it `classify_hardware`,
  `reconcile_observation` and `hosts.plan_repurpose`: a device matches when its ports hold every observed wired address, its
  inventory at least one observed serial of a memory module or fixed disk, and it holds no hardware address the observation does
  not show (a management-only or virtual port aside) unless every observed card and every observed component is on it: then
  such an address (an unplugged USB adapter, a Wi-Fi card without a driver) is a review line. It is bound by
  `cards_and_components` (`hardware.HARDWARE_EVIDENCE`) and a review line names its ports and inventory items (no value).
- What counts is the installation package's rule: a wired card is not wireless, is on the PCI bus (`pci_slot`: a USB or
  virtual card has none) and has a universally administered unicast address; a component serial is no placeholder, is made
  of letters, digits, `.`, `_` and `-` only, and is compared cut to the 50 characters NetBox stores; removable and USB disks
  do not count. A wired PCI card whose permanent address is unknown, two wired cards with the same permanent address, and
  two components with the same serial, refuse.
- Refused with a reason and nothing planned: either kind of evidence missing or unusable (`no_identity`); an address or
  serial held by another device (`held_elsewhere`) or by several (`several`); a device holding a usable serial or UUID
  (`unproven`); a device holding hardware addresses that were not observed, such as a card and a module moved from one
  machine into another whose own card is disabled (`contradiction`; `other_hardware` when it also holds other component
  serials and none of the observed evidence). Without a device name, a partial match (cards without a component, the
  reverse, some cards) is refused (`contradiction`). A named planned, staged or offline device that holds part of the
  evidence, or none, and nothing that contradicts it is bound by the argument (`explicit`): what it lacks is not recorded
  yet (a port skipped on a first run and named afterwards, parts recorded before the cards); one that holds component
  serials the observation does not show is refused (a module moved into another machine observed under this name). A
  mainboard part counts only when the observation reads a board serial (equal: observed); CPU, firmware and management
  parts are no components here. The contradictions the reconciliation finds (device type,
  hardware addresses) plan nothing for this binding, as for an explicit one.
- The evidence is a guard on every operation planned from such a binding (`BindResult.guard`): two new holder kinds,
  `mac_device` and `part_device` (`guards.evidence_guard`), hold the devices other than the bound one that hold each address
  and serial (none), and whether the bound one must still hold it; an object guard holds the device's `serial` and
  `local_context_data.system_uuid` (an object guard can name a key of a mapping field). `apply` refuses the plan when one
  changed; a partly applied plan can be applied again.
- `HardwareObservation.wired_cards()`, `component_serials()`, `evidence_problems()` and `has_hardware_evidence()`, the
  companion of `has_identity()`.

### Fixed
- A part whose serial number a part of **another** device holds (a memory module moved between hosts) is a conflict
  (`inventory_owned`) that names both devices and parts, never a second record: nothing is planned for it, in
  `reconcile_observation` and `fill_inventory_item`, and nothing is changed on the other device, whatever its state. A
  placeholder serial never counts. A part's serial that is created or filled is guarded against being recorded meanwhile
  on another device (a placeholder is not guarded so: one plan may write it on two devices).

### Compatibility
- `has_identity()` keeps its meaning (a usable system serial or UUID). For an observation with one the binding is the
  same as in 0.6.0 (the rule is not read, also when it would agree); an observation without one that 0.6.0 refused as
  `no_identity` is now bound when the evidence allows it.
- The plan format stays `doku-netbox-plan/3` and plans that 0.6.0 made read and digest the same. A plan made now that
  creates or fills a part's serial, or is made for a machine identified by its cards and components, carries the new holder
  kinds, which 0.6.x refuses to read (it applies nothing).

## \[0.6.0\] - 2027-01-01

### Added
- Fill-only with conflict for single observed fields, for a caller that holds a `Planner`: `hardware.fill_device` (serial number and system
  UUID), `hardware.fill_primary_mac` (a port's primary hardware address) and `hardware.fill_inventory_item` (the fields of a part). Written
  while NetBox holds nothing, left alone when equal; a different held value is a `Conflict` in the new `Planner.conflicts` and never an
  operation; an empty, unreadable or placeholder observation plans nothing and clears nothing. `reconcile_observation` now calls the same code.
- `compute_plan` returns a plan whose `conflicts` is the planner's own list (as `operations` and `review` already were).

### Compatibility
- Additive: nothing changes for a caller that does not use the new functions. The plan format (`doku-netbox-plan/3`) and the digests of plans
  that worked before are unchanged; `reconcile_observation` plans the same operations, conflicts and review lines as 0.5.x (checked on a
  fixture against the 0.5.1 code). `apply_plan`'s `accept_conflicts` keeps its meaning: a plan with conflicts is refused, nothing written,
  unless it is given; then the operations are written and the conflicts stay open.

## \[0.5.1\] - 2027-01-01

### Fixed
- A `retired` cable entry (`between`) naming a device NetBox no longer has reads as "matches nothing": NetBox answers HTTP 400 to the
  interface filter of an unknown device, which failed the whole plan (and every sync and prune) until the entry was edited. The device is
  looked up first, as the cluster of a retired guest already was; every other error still fails. The plan format and digests do not change.
  The in-memory NetBox of the tests refuses an unknown device (interfaces) and an unknown cluster (guests) as the real one does.

## \[0.5.0\] - 2026-12-31

Host lifecycle (work package 1137). **Breaking:** the plan file format is `doku-netbox-plan/3` (it can hold conflicts and carries a `digest`);
plan files made by 0.4.0 or earlier are refused and must be made again.

### Changed
- The release workflow (work package 1222) attaches the checked wheel and sdist to the repository's release for the tag, their
  SHA-256 in the release notes, in a second job with the job's own write token and standard-library Python only
  (`.forgejo/scripts/forgejo_release.py`; files already attached are read back and compared by SHA-256 before any write, and the
  authenticated calls never follow a redirect); it no longer leaves the files for an upload to the package registry. Install from
  the release URL pinned by hash; the registry keeps the versions published there.

### Documentation
- Quick start, versioning policy and supported versions in the README, and `CONTRIBUTING.md` for people (work package 1200).
  Examples and test fixtures use documentation-range addresses and locally administered hardware addresses only.

### Added
- `doku.installation-result/1` (work package 1153, item 3): `schemas/installation-result-1.schema.json` and the contract's fixtures are
  byte-identical copies with their SHA-256 beside them. `installation.load_installation_result` validates against the schema,
  refuses another major version and applies the consumer rules (required checks listed once, status passed exactly when every check
  is ok, no null fact and a host key and a first-boot fact in a passed result); `installation.reconcile_installation` and
  `doku-netbox host installed --result FILE` plan the move of the device to `failed` for a failed result, nothing but review lines for a passed one (activation stays an explicit `host state`), or conflicts when the result does not fit the device (for a failed result a hostname that is not the device's is a review line, so the failure is still recorded); the guard of the move holds name, asset tag, serial and status. Review lines say when the device changed in NetBox after the result was verified and when NetBox holds neither serial nor system UUID.
  The validator knows `minProperties`. The `hardware-observation-1` schema copy is the one with the `$id` base `https://doku.invalid/schemas/`.
- Guards (work package 1153, review): an operation can carry `guard`, the facts the plan read and relied on without
  writing them (`doku_netbox/guards.py`): an object that must still hold values (an address still assigned to the same
  interface when it is activated; the device a hardware observation was bound to, still in its state) and the holders of
  an identity (serial number, system UUID, hardware address, a part's serial) that must still be the ones the plan saw.
  The guard is part of the plan and of its digest, checked in the preflight of `apply` and again just before the
  operation writes; a message names the fact, never the value. A write landing between the last check and the write
  remains possible. A guard ignores the ids an apply created only among the objects of its own path, is checked in the
  preflight also for an operation that depends on a planned object, and is on every operation of a reconcile plan.
  `plan_repurpose` guards the identity that selected the device. Hardware addresses are compared on their hex digits.
  The lines of a plan and of a conflict carry no control character. The port review line of a lifecycle host appears
  only when NetBox holds another primary hardware address.
- `apply --plan FILE` needs `--digest` (the reviewed plan) or `--unreviewed`; `apply_host_plan`, `set_state` and
  `reserve_addresses` take `expect_digest`; `host reserve|state --apply` say that the plan they write was made in the
  same run and print what was written before a failure. Control characters in machine text are replaced in lines for
  people; a schema keyword this version does not know and a document nested too deeply end with a message, not a traceback.
- Fields the lifecycle owns are not written by the synchronization (work package 1153): a device entry with
  `lifecycle: true` makes `compute_plan` leave `status`, `serial`, `asset_tag`, `local_context_data`, `primary_ip4`,
  `primary_ip6` and `oob_ip` of the device, the `status` of its addresses and the parts recorded for it to the lifecycle
  commands; the list is `plan.LIFECYCLE_OWNED`, applied in `Planner.ensure` and `Planner.primary`, and a difference is
  a review line. The status of the addresses of such a host is its own whatever the path (a planned interface, an
  address assigned by the plan), a new address is created `reserved`, the primary hardware address of its ports is owned
  as well, an ambiguous device name raises `PlanError`, and an unmarked device held `planned` or `staged` gets a review line.
- `doku.host-intent/1` (renamed from `doku.netbox-host-intent/1` before the first release: no tool name in a contract id),
  with its closed JSON Schema `schemas/host-intent-1.schema.json`, authoritative here. The document has two named
  sections and definitions, `physical_host` (`PhysicalHost`: device, type, role, site, platform, lifecycle state, cluster,
  identity and whether one is held, parts) and `deployment_intent` (`DeploymentIntent`: profile, intended cluster,
  management interface and addresses, network values, `secret_refs`), and `provenance`. `host_intent` validates what it
  emits. The fixture `tests/fixtures/host-intent.json` is produced by the real code against the fake NetBox; a test fails
  when it is out of date (`DOKU_NETBOX_REGENERATE_FIXTURES=1` writes it again).
- `doku.hardware-observation/1` (authoritative in the collector's package): `schemas/hardware-observation-1.schema.json` and
  the collector's committed fixture `tests/fixtures/hardware-observation.json` are byte-identical copies with their SHA-256
  beside them (`*.sha256`) and in `tests/test_contracts.py`, which fails when a copy differs. The reader validates the
  observation against the schema before anything else (`doku_netbox.jsonschema`, standard library only; it refuses a
  schema keyword it does not know) and refuses another major version. The schema is closed, so `section_status` is no
  longer accepted: every section is partial. A test runs the real fixture through the reader and a reconciliation.
- The plan reviewed is the plan applied (work package 1153): a plan file carries the SHA-256 of its content (`Plan.digest()`);
  a file changed afterwards or without one is refused when read; `apply --digest` and `apply_plan(expect_digest=)` refuse any
  other plan than the one reviewed; `host reserve` and `host state` can save their plan with `--output`. Already there: the
  validity (`max_age_hours`), the NetBox it was made for, stale snapshots, and the refusal of the whole plan when an
  object it touches changed since.
- The hardware observation reader takes the collector's shape of `doku.hardware-observation/1`: `cpu` is one object (one
  part `CPU`; no part and a review line when the socket count is unknown), the firmware is `identity.bios`, a disk's serial
  is `udev.ID_SERIAL_SHORT`, or `ID_SERIAL` when there is no short one and it is not the model, `management` is two flags
  (`ipmi`, `mei`; a part only while true, a review line when null), there is no section status (every section is partial),
  every anomaly is a review line (also when nothing binds), a disk is a part only when `removable` is false, a port without
  a permanent hardware address is never recorded from the current one, and the schema name must be exactly
  `doku.hardware-observation/1`.

- `hosts`: `resolve_host`, `reserve_addresses` / `plan_reservation`, `set_state` / `plan_state`, `plan_repurpose`,
  `host_intent` (`doku.host-intent/1`), `apply_host_plan`, and `REPRESENTATION` (what NetBox does not model
  for a host and the smallest representation used).
- `hardware`: `load_observation` (`doku.hardware-observation/1`), `bind_device`, `classify_hardware`,
  `reconcile_observation`: fills what is empty, reports what differs, deletes nothing.
- `models.Conflict` and `Plan.conflicts` (the last field of `Plan`): structured conflicts (kind, object, field, held,
  observed), in the plan file under `conflicts` when there are any. `apply` refuses a plan file with conflicts
  (exit 4) unless `--accept-conflicts`.
- `redact.fingerprint` and `redact.shown`: identities (serial, UUID, WWN, asset tag) as a short stable hash in text for
  people; hardware addresses stay shortened.
- `allocation.address_holder`; an address assigned to an object of another kind (a virtual IP) is reported as such.
- CLI: `host resolve|reconcile|classify|repurpose|reserve|state|intent`; `host reserve` and `host state` show their plan
  and write only with `--apply`.
- `host_intent` / `host intent` (`doku.host-intent/1`): NetBox's part of an installation's input, with its
  list of what is missing; secret references are `{store, path, key}` objects (store `phase`).
- `apply_plan(accept_conflicts=)`: a plan that holds conflicts is refused unless it is accepted.
- Lifecycle: `planned`, `staged`, `active`, `offline`, `decommissioning`, `failed` with a table of allowed moves
  (`hosts.LIFECYCLE_MOVES`; `offline` -> `active` is allowed); the move to `active` also activates the device's reserved addresses.
- Placeholder serials and UUIDs are no identity; UUIDs match in both byte orders; one-sided evidence is `unknown`.
- `compute_plan`: a device entry with `status: null` gets no status planned (its status belongs to the lifecycle commands);
  a new one starts `planned`.
- `dcim/inventory-items` is a path the planner may write; the plan's `local_context_data` is compared as JSON.

## \[0.4.0\] - 2026-12-23

Fixes from the Phase 2 source review (work package 801). Additions to the public API only; nothing is removed or renamed.

### Fixed

- A failed apply keeps the record of what it wrote: the exception raised in the write loop (`NetBoxError`, `PlanError`,
  with its type unchanged) carries `.partial`, the `ApplyResult` so far, and `doku-netbox apply` prints those lines
  before the error. (N1)
- The CLI refuses an incomplete configuration with exit 2 and a message instead of a traceback: each entry of
  `roles`, `platforms`, `devices`, `prefixes`, `ranges`, `addresses`, `virtual_machines`, `cables`, `services` and
  `device_services` needs its keys, `iac.roots` entries must be mappings, and a missing `--ca-file` is a `NetBoxError`. (N2)
- `NetBox._request`: an answer that is not UTF-8 is reported as such (it used to say that the request "could not be
  sent", though a POST or PATCH may have been applied), and `http.client.HTTPException` (a cut connection, a bad
  status line) is a `NetBoxError`. (N3)
- A failed apply also keeps `.partial` on an interrupt (Ctrl-C), and the CLI says when the last POST or PATCH may or may not have been applied (its answer was cut). A cut error body is a `NetBoxError`. A service name with no list (`services: {dns: null}`) is still accepted.
- `compute_plan` no longer has a local named `host` that shadows `host()`. (N5)
- A plan or snapshot file that already exists is made private (mode 0600) before the content is written into it. (N8)

### Added

- `NetBoxError.method`, `.path` and `.status` (`None` when not known); the lease conflict check uses them instead of
  parsing the message. (N4)
- `__all__` in `plan`, `observe`, `allocation` and `intended`: the names listed there are the public API of those
  modules (see the README); the package ships `py.typed`. (N6, N7)
- `leases.acquire` and `leases.release` (and `claim_plan`, `release_plan`) take `netbox_url=`, for a writer that has
  no `url` attribute; without either, they raise `LeaseError` instead of writing a plan "for NetBox (unknown)". (N7)

### Compatibility

- Nothing removed or renamed. A configuration that used to crash later (a list entry without its keys) is now refused at load.
- Not changed: `compute_plan` is still one function (splitting it is optional and larger); the build backend stays
  pinned exactly (`hatchling==1.27.0`) and the release workflow's build tools are not hash-locked. (N9)
- The upload requirements are now `.forgejo/requirements/upload.in` and `upload.txt` (were `twine.*`); the test extras are pinned.

## \[0.3.0\] - 2026-12-07

Observed, not observed, confirmed absent (operator directive of 2026-12-07). A behaviour change of the plan.

**Why.** On 2026-12-07 a Proxmox node was down for two and a half hours. Proxmox still listed its guests, without
name, state or size; 0.2.1 took that list for an observation and planned to overwrite NetBox with the empty values
(`update vm …: disk: 65536 -> 0, memory: 8192 -> 0, vcpus: 4.0 -> None`, a container `'active' -> 'offline'`) and
printed the outage as disagreements (`name is '…' in Git and None on Proxmox`, `defined in Git but unknown on
Proxmox`). NetBox refused the first write, so nothing was overwritten, by luck; the scheduled apply failed every
15 minutes and applied nothing else meanwhile. Temporary unreachability is now never read as a deletion, an empty
inventory or a change.

### Changed

- `discover` reads every node and guest on its own: an error or a timeout on one (any exception; recorded by kind
  only) no longer aborts the snapshot or leaves an emptied guest. Only a failure to read the cluster's resource
  list fails it, as before (now also for a timeout, with the kind of error in the message).
- A guest Proxmox lists but whose configuration could not be read (its node is offline or did not answer, or the
  call failed), or whose state Proxmox reports as `unknown`, or whose size the list does not carry (memory, vCPUs
  or disk), is **not observed**. Before, such a guest was compared with the values the list carried (sizes `0` on a node that is
  down). A recording without a guest's `…/config` now leaves that guest not observed (it used to give "sizing
  only").
- `compute_plan` plans nothing for a guest that is not observed, nor for what derives from it (record, ports,
  hardware addresses, disks, addresses, primary address, services, tags, status), prints no disagreement about it,
  and prints one review line per node naming the guests it could not observe. A Git machine whose guest is not
  observed is left as NetBox holds it, its addresses (also those under `addresses` bound to it) stay claimed.
- A guest missing from the listing is **confirmed absent**, and flagged `gone`/`decommissioning` (or reported "defined
  in Git … but not found") as before, only when the listing holds at least one guest, holds at least one of the
  guests NetBox records on the cluster (lease slots aside), and the node that held it answered: the host NetBox
  records for it, else the node Git names, or every node when neither says (or NetBox names a host that is no node
  of the snapshot). Otherwise nothing is flagged and a review line says what was not decided, why, and what
  decides it. A listing that is empty (a token without `VM.Audit` on `/vms` gets exactly that) or shares no guest
  with the NetBox records of its cluster (lease slots and records tagged `gone` aside) decides nothing, and nothing
  is recorded from it (no discovered guest, no listed Git machine NetBox does not hold, and no listed discovered
  guest whose record is tagged `gone` is compared, which would drop the tag), so the protection holds on every run; one filtered only in part cannot be detected (README). If the guests were really removed, a person
  tags the records `gone` (or deletes them) and the next plan proceeds. Each VMID is decided once, whether Git or
  NetBox asks first. 0.2.1 already flagged every record of an empty listing.
- A record without a cluster is no record of a cluster still to be created: it is neither flagged gone nor counted
  for its listing, nor does it name a guest or say which node held a Git machine.
- A snapshot is complete only when its listing holds at least one guest, besides every node answering and every
  listed guest being observed.
- A listing item without `vmid` or `node` (or with a VMID that is not a number) fails `discover` with an
  `ObservationError`. 0.2.1 raised a `KeyError` in that case; it is never dropped, which would make its guest look
  removed.
- After two calls in a row to a node that could not reach it (connection failure or timeout, `OSError`), its
  remaining guests are not asked (recorded as not observed, and the node's review line says why): a node that hangs
  costs at most two client timeouts. An error answer (HTTP status, urllib's `HTTPError` included) resets the count.
- A released lease slot is never mentioned as "not decided"; a leased slot's guest is reported missing only when
  its absence is confirmed.
- A node that did not answer and has no listed guest is named in a review line (it keeps the discovery incomplete).

### Added

- Snapshot fields (additive): per node `answered` and `missing`; per guest `observed` and `missing`; `completeness`
  (`listing`, `complete`, `guests_listed`, `nodes_answered`, `nodes_not_answered`, `guests_observed`, `guests_not_observed`). Sizes
  the list does not carry are `null` instead of `0`.
- `doku_netbox.observe.observation(snapshot)` and `Observation`: the three states for a library caller
  (`observed`, `not_observed`, `answered`, `complete`, `absence_confirmed(node)`).
- The plan file's `snapshots` entries carry the completeness (`complete`, `guests_listed`, `nodes_answered`, `nodes_not_answered`,
  `guests_observed`, `guests_not_observed`). The plan file format is unchanged (`doku-netbox-plan/1`).

### Compatibility

- Snapshots written before 0.3.0 still work, read conservatively: a guest in state `unknown` or on a node listed
  `online: false` is not observed; a node listed online answered; a node not listed answered when one of its
  guests is observed, otherwise nobody knows and nothing is flagged gone on it.
- `compute_plan`, `planner_factory`, `discover`, `snapshot_from_recording`, `load_snapshot` and `plan --observed`
  keep their signatures. Nothing is written to NetBox about observation: no custom field to create.
- A consumer that filtered not-observed guests itself (homelab-iac's interim `observed_only`) keeps working; the
  filter becomes unnecessary. Additions of its own that read the snapshot (tunnel ends) should skip guests that
  `observation(snapshot).not_observed` lists.
- The keys of a snapshot are additions, but some values changed meaning for a reader older than 0.3.0: sizes of a
  guest that is not observed are `null` (0.2.1 wrote `0`), a missing state is `unknown`, and a node known only
  through its guests has `online: null`. Plan with the version that discovered.

### Release process and packaging documentation

- Release without any credential in CI (homelab-iac TASK-113, audit A2-01): `release.yml` gates the tag, tests,
  builds, checks both files against `git archive` of the tag (`.forgejo/scripts/sdk_release_check.py`, a copy of
  homelab-iac's) and keeps them as the run's artifact `dist`. The upload runs on the lead's workstation
  (`make sdk-release-upload` in homelab-iac), which checks the artifact again with its own copy and uploads with
  hash-locked twine. No workflow reads a Forgejo secret any more.
- One `actions/checkout` pin (v4.4.0) in every workflow.
- README: the install commands pin the release by the sha256 of its wheel and sdist and use the Forgejo index only;
  CI runs them as written against the registry (`readme-install`). No token in a URL: `~/.netrc` only.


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
