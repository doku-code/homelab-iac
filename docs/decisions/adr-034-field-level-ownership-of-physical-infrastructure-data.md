---
title: ADR-034 — Field-level ownership of physical infrastructure data
description: 'NetBox is the authoritative inventory and IPAM of physical infrastructure; per field: owner, writer, when, on a difference, public or private (extends ADR-016 and ADR-018)'
published: true
tags:
- decision
- accepted
- netbox
- inventory
- ipam
- provisioning
- ownership
editor: markdown
date: '2027-01-02T00:00:00.000Z'
dateCreated: '2026-12-31T00:00:00.000Z'
---

# ADR-034 — Field-level ownership of physical infrastructure data

> **ID:** ADR-034 · **Type:** decision · **Status:** accepted · **Updated:** 2027-01-02 · **Source:** Homelab/homelab-iac · commit [a5bfc7ad3727](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/a5bfc7ad3727a7133260371a16005f3b5c52fdda/docs/decisions/ADR-034-field-level-ownership-of-physical-infrastructure-data.md) · `docs/decisions/ADR-034-field-level-ownership-of-physical-infrastructure-data.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-034-field-level-ownership-of-physical-infrastructure-data.md)
>
> **Related:** [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f) · [ADR-018 — NetBox holds the physical inventory: Git says what a device is, machines report their hardware, people place it](/docs/decisions/adr-018-netbox-holds-the-physical-inventory-git-says-what-a-device-i)

Accepted by the operator on 2027-01-01 (#1233, #1099 comment 5545), amended on 2027-01-02 (#1296); proposed in #1155. It extends
[ADR-016](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f) (who owns which table) and
[ADR-018](/docs/decisions/adr-018-netbox-holds-the-physical-inventory-git-says-what-a-device-i) (three owners per device) down to
the field, for the NetBox-first host lifecycle (#1099) and its provisioning contracts (#1152: the guide
`provisioning-data-contracts.md`). Neither is rewritten; ADR-018 is amended for the serial and the hardware
addresses (Consequences).

## Context

Today one reconciliation (`scripts/netbox-sync.py` on doku-netbox 0.2.1, `requirements-doku.txt`) writes NetBox from
two sources: what `services/netbox/inventory.yaml` declares and what the machines report. Its header states who owns
what (`inventory.yaml`, lines 3 to 24). The field-level behaviour, as the code has it today:

- Declared device fields (name, type, role, site, platform, status, description, cluster) are written whenever they
  differ from NetBox (doku-netbox `plan.py`: `compute_plan`'s device `fields`, through `Planner.ensure`, whose
  `fields` are "written whenever they differ"). `rack`, `position` and `face` are a `fill`: written only while NetBox
  holds nothing.
- A device without a `cluster` key keeps what NetBox holds; `cluster: null` takes it out of every cluster
  (`netbox-sync.py`, `unclustered_devices`).
- Observed facts are written as observed, also over a different value: the serial number goes through the same
  `ensure` as a `field` (`netbox-sync.py`, `Local`, the "Devices" block), a port's hardware address becomes its primary
  MAC (`Planner.hardware_address`), the processor, memory modules and disks become inventory items with their serials
  (`hardware_items`). Serials and hardware addresses are never printed in a plan (`SENSITIVE`).
- `scripts/host-facts.py` also reads the firmware (`bios_version`, `bios_date`, the board serial); none of these is
  written to NetBox.
- No field sets a device's out-of-band address (`oob_ip`): an AMT interface is a declared `mgmt_only` port with its
  address (`inventory.yaml`, pve-core).
- `make netbox-plan` prints a plan and saves nothing; `make netbox-apply` computes its own plan again and writes it
  (`Makefile`, `netbox-plan`, `netbox-apply`). The snapshot it reads must be under 24 hours old
  (`SNAPSHOT_MAX_AGE_HOURS`). The timer `netbox-autosync.timer` (`OnCalendar=*:0/15`) runs discovery and `apply`
  every 15 minutes without review (`make netbox-autosync`).
- The reconciliation never deletes; `make netbox-prune` removes only what `inventory.yaml` retires.

The lifecycle needs more than this: an installation binds a plan to a device's identity (`doku.deployment-plan/1`)
and reports back (`doku.installation-result/1`), and a discovery that overwrites a declared value, or reads a failure
as an absence, would let the inventory drift from what a person decided.

## Decision

NetBox is the authoritative inventory and IPAM of the physical infrastructure. Each field has one owner, one way to be
written, and one answer to a difference. The owners:

- **Git:** `services/netbox/inventory.yaml`, written by changing the declaration and applying its reviewed plan.
- **NetBox, a person:** a field a person enters or validates in NetBox. No automation writes it.
- **NetBox, host intent:** the device's rendered configuration context (`install_profile`, `install`), which
  doku-netbox reads as `doku.host-intent/1`.
- **Observed, fill-only:** an observation writes the field while it is empty. Every difference is a conflict or a review
  line, never an overwrite.
- **Lifecycle:** written only by the lifecycle command that owns it (reservation, `reconcile`, a state move,
  `repurpose`), with its evidence.
- **Never:** not stored in NetBox.

**Facts are fields; configuration context is for settings.** What a machine is has its own field, so that it can be a
column, a filter and a link. Configuration context holds only what provisioning applies to a machine: the site's network
settings, the installation profile and its parameters. No plugin is needed. (Amended by the operator on 2027-01-02: until
then the system UUID lived in the configuration context and no new custom field was allowed.)

| Field | Owner | Where in NetBox | Written by, when | On a difference | Public or private |
|---|---|---|---|---|---|
| Name | Git | device `name` | the declaration, when the device is created. Afterwards only `repurpose` changes it (below) | a discovered host name is a review line. A renamed declaration alone would plan a second device (the planner finds a device by name and site), so a rename is never done that way | public |
| Role | Git | device `role` | the declaration; `repurpose` sets the new one | the declaration wins | public |
| Site | Git | device `site` | the declaration | the declaration wins | public |
| Location, rack, position, face | NetBox, a person | device fields | the declaration only while empty (`fill`, as today); then a person in NetBox | NetBox wins; no review line | public |
| Device type | Git | device `device_type` | the declaration | an observed model that disagrees is a review line (`inventory.yaml` comments record what the firmware reports) | public |
| Lifecycle status | lifecycle | device `status` | a state move of `LIFECYCLE_MOVES` (below); a lifecycle device is created `planned`. Declared, as today, for a device outside the lifecycle | a move not in the list is refused; the synchronization never writes it for a lifecycle device | public |
| Serial (system, board) | observed | device `serial`; the parts' serials on their inventory items | discovery, fill-only (`host reconcile`) | a different observed serial is a conflict: reported, never written | private: NetBox only |
| Asset tag | NetBox, a person | device `asset_tag` | a person in NetBox | not written by any automation (the synchronization leaves it to the lifecycle, which does not set it) | private: NetBox only |
| System UUID | observed | custom field `system_uuid` | discovery, fill-only (`reconcile` fills it while empty) | a conflict, as the serial | private: NetBox only |
| Hardware fingerprint | observed | custom field `hardware_fingerprint`: a short digest of the identity evidence | discovery, fill-only | a conflict. It is a hint to compare, never proof of identity and never an authorization | private: NetBox only |
| SSH host key | observed | custom field `ssh_host_key`: the fingerprint of the installed host's key | the installation result | a new installation writes the new one; any other difference is a conflict | private: NetBox only |
| Interfaces (names, types) | Git | the device type's ports and the device's own interfaces | the declaration | an observed port the declaration lacks, or the reverse, is a review line (as today) | public |
| Hardware addresses | observed | an interface's `primary_mac_address` | discovery, fill-only | a different address on a declared port is a conflict, as the serial. An address already recorded on another device is not recorded twice (`holders_guard`). A new port is a review line | private: NetBox only |
| Cabling | Git | cables | the declaration (`cables`); LLDP only as a review line (as today) | the declaration wins; what LLDP hears is reported | public |
| Addresses | Git (IPAM) | IP address records | the declaration; a lease by doku-netbox's lease command. For a lifecycle device they are created `reserved`, and the lifecycle activates them | an address assigned to another object is never taken over: a review line. An observed address not declared is a review line | public, as the network plan (#1180, item L2). An address that would identify a person's device is not declared: NetBox only |
| Address status | lifecycle, for a lifecycle device; Git otherwise | the record's `status` | the lifecycle's reservation and activation | the synchronization never writes it for a lifecycle device: a review line | public |
| Primary address | lifecycle, for a lifecycle device; Git otherwise (`primary: true`) | device `primary_ip4`, `primary_ip6` | the reservation of the device's addresses | the synchronization never writes it for a lifecycle device: a review line | public |
| Out-of-band address | lifecycle, for a lifecycle device; Git otherwise. The `mgmt_only` port and its address are Git's | device `oob_ip` | the reservation, from the declared management port | the synchronization never writes it for a lifecycle device; a discovered management interface is a review line | public |
| Cluster membership, intended | NetBox, host intent | `install.cluster` of the configuration context | the host intent | the deployment input copies it (`intended_cluster`), and the deployment profile must agree | public |
| Cluster membership, actual | observed | device `cluster` | today the declaration (`cluster`, or `cluster: null`). Under the lifecycle, only what the Proxmox observation shows | a difference from the intended membership is a review line, never written over the intent | public |
| Installation profile | NetBox, host intent | `install_profile` of the configuration context | the host intent | the plan copies it and is refused when it no longer matches | public |
| Installation parameters | NetBox, host intent | `install` of the configuration context (`secret_refs` as references) | the host intent | the plan copies them and is refused when they no longer match | public; references, never values |
| Installed state | lifecycle | no field of its own: the device `status` plus the plan's review lines | the reconciliation of `doku.installation-result/1`, read by its consumer | a result whose bound identity differs from the device's is refused | public |
| Components (processor, memory, disks) | observed | inventory items (lifecycle-owned whole for a lifecycle device) | discovery, fill-only per component | a different component is a conflict; a removed one is reported, never deleted | public; their serials private: NetBox only |
| Firmware | observed | custom fields `firmware_version`, `firmware_date` | discovery, fill-only | a newer version is a report, not a conflict | public |
| Management capability | observed | inventory items | discovery, fill-only (`hardware.py` of the library; not written today) | a report | public |
| Credentials | Phase | none | the secrets stage | never in NetBox | private: Phase only |
| Credential references | NetBox, host intent | `install.secret_refs`: `{store, path, key}` | the host intent; the deployment input carries them (`secrets.root_password`) | a value instead of a reference is refused | a reference, never a value |
| Power state and health | telemetry | none | monitoring (VictoriaMetrics, alerts); the topology model reads it | never written to NetBox as a field | public as metrics |

**Standalone hosts.** A standalone hypervisor has no intended cluster (`install.cluster` empty) and no cluster on its
device. It is never represented as a member of `doku-lab` (operator, 2026-12-31). Its guests belong to a NetBox cluster
of its own, named after the host (proposed on #1221).

**A name changes only through `repurpose`.** The device keeps its object, its components, its hardware addresses and its
history. The device must be `offline` or `inventory`; it moves to `planned` with its new name and role (`plan_repurpose`).
The declared name in `inventory.yaml` follows in the same change. The former `pve-infra` becoming `pve-rack` is the
first case (#1104).

**Lifecycle states and installation.** The states are planned, staged, active, offline, decommissioning and failed
(`LIFECYCLE_STATES`). The allowed moves are `LIFECYCLE_MOVES`:
- planned to staged;
- staged to active, planned or failed;
- failed to planned or staged;
- active to offline or decommissioning;
- offline to active;
- back to planned from offline or inventory, only through `repurpose`.

**A passed installation does not make a device active** (lead's decision on #1153, comment 5068). It stays `staged`.
Activation is an explicit move after the post-installation configuration and the final validation. A failed result
plans the guarded move to `failed`.

**Desired and observed stay apart.** An observation never edits a Git, person or host-intent field to match what it
found. An unexpected hardware change is reported, never absorbed: a new board, disk or card is a conflict or a review
line, and the declaration or the intent changes only by a person's decision. Hardware that replaces other hardware is a
new device: it never inherits the old one's serial, UUID, hardware addresses or components (the library's `hardware.py`).
An observation fills what is empty and reports the rest.

**An offline or unreachable machine deletes nothing.** A missing observation from a partial or failed read changes no
field and sets no "gone" or offline marker. A host that did not answer keeps its last facts, as `make netbox-autosync`
already does ("the last ones are used"). An offline node's guests are left out of the plan (`observed_only` in
`netbox-sync.py`). The guest marker `gone` is set only from a complete read of a reachable node.

**No automatic transfer.** An IP address assigned to another object is never reassigned (the library's `plan.py`). A
hardware address recorded on another device is never recorded again (`holders_guard`). Moving either is a person's
decision.

**The legacy synchronization.** For a device under the lifecycle (`lifecycle: true` on its entry; no device sets it
today), `scripts/netbox-sync.py` stops writing the fields of `LIFECYCLE_OWNED` (the library's `plan.py`). That constant
is the list, and today it holds:
- the device's status, serial, asset tag, configuration context, primary addresses and out-of-band address;
- the primary hardware address of its interfaces;
- the status of the addresses assigned to them;
- every field of its inventory items.

A difference is a review line. Over time the public inventory file keeps the schema (types, roles, platforms, prefixes)
and the declared devices; what a person validates moves to NetBox, as ADR-018 already says of rack and asset tag.

**Plans.** The reviewed plan is the plan applied. `netbox-plan` saves the plan and prints its digest. `netbox-apply` is
given that digest and applies the saved plan. It refuses any other plan, and refuses a plan whose objects or fields
changed in NetBox since it was read. Nothing is recomputed at apply time.

**The 15-minute timer** (a requirement, not implemented). An unattended run writes only:
- fill-only observed facts;
- Git fields of objects outside the lifecycle.

Anything that touches a lifecycle-owned field waits for a reviewed plan applied by its digest. A conflict is reported
and blocks no unrelated write: the timer applies a plan computed without the conflicting operations, never one with
conflicts accepted.

**What exists and what is required.**

| Part | Exists in doku-netbox's main (0.5.0, unreleased at this writing) | Required of the pin in homelab-iac (#1104) | Required of `netbox-sync.py` and the Make targets (#1104) |
|---|---|---|---|
| Lifecycle-owned fields | `LIFECYCLE_OWNED`; a lifecycle device created `planned`, its addresses `reserved` | pin 0.5.0 | set `lifecycle: true` per device; stop writing those fields |
| Reviewed plan | `Plan.digest()`, `expect_digest`, the field-level drift refusal, the guards of `guards.py` | pin 0.5.0 | `netbox-plan` saves the plan and prints its digest; `netbox-apply` applies it by digest |
| Conflicts | the refusal of a plan with conflicts unless `accept_conflicts` | pin 0.5.0 | the timer as above |
| Identity, fill-only | `host reconcile`, `bind_device`, `held_serial`, `held_uuid` | pin 0.5.0 | read observations as `doku.hardware-observation/1` |
| Lifecycle moves, repurpose | `LIFECYCLE_MOVES`, `plan_state`, `plan_repurpose` | pin 0.5.0 | the repurpose of `pve-infra` as `pve-rack` |
| Host intent | `doku.host-intent/1`, `REPRESENTATION` | pin 0.5.0 | the input stage builds the deployment input from it (#1137) |

**Private identifiers.** Serials, hardware addresses, UUIDs and disk identities live in two places only:
- NetBox;
- the operator's private files on the workstation (the discovery snapshots and hardware facts that `netbox-sync.py`
  keeps there).

They are never in this public repository; fixtures are synthetic (the provisioning package's tests check it, #1152).

Today's public inventory holds none of them: no serial, UUID, asset tag or hardware address key or value
(`services/netbox/inventory.yaml`; it names the hardware address of an AMT port in words, not by value). It does hold:
- private-range addresses: ports, `addresses`, `prefixes`, `ranges`, `leases`, and the `facts` address of each host;
- port descriptions with card models.

Both are network plan, not identifiers, and they stay: the publication audit (#1180, item L2) found the LAN addresses
deliberate.

**Recovery.** NetBox being authoritative does not make it a dependency of rebuilding:
- No root needs NetBox to plan or apply (ADR-016).
- The deployment input is a file the installation reads offline (`doku.deployment-input/1`).
- The inventory can be exported to files (`make netbox-export`).

How a rebuild runs without NetBox is the offline recovery mode's design (#721, #1154). This decision constrains that
design and does not make it.

## Alternatives considered

- **Git owns every field, NetBox mirrors it.** The serials and hardware addresses would have to be committed, which a
  public repository cannot hold. People's placement (rack, asset tag) would need a commit each time.
- **Observation wins, as the serial and the hardware addresses do today.** A replaced board or a misread would silently
  rewrite a device's identity, and the installation plan bound to it would no longer find its machine.
- **NetBox owns every field, Git keeps nothing.** This loses the review of declared changes and the rebuild without
  NetBox.
- **A rename by editing the declaration.** The planner would create a second device and leave the first, with its
  history.

## Consequences

- **This amends ADR-018** for the serial and the hardware addresses: they change from written as observed to fill-only,
  with a conflict on a difference. A board replacement becomes an explicit review, not a silent update.
- homelab-iac adopts the library's lifecycle with the 0.5.0 pin (#1104): `lifecycle: true` per device, the saved plan
  applied by digest, the timer as stated above.
- The table is the reference for doku-netbox's reconciliation of `doku.hardware-observation/1` and
  `doku.installation-result/1`.
