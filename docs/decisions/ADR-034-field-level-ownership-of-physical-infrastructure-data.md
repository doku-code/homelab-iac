---
id: ADR-034
title: Field-level ownership of physical infrastructure data
summary: "NetBox is the authoritative inventory and IPAM of physical infrastructure; per field: owner, writer, when, on a difference, public or private (extends ADR-016 and ADR-018)"
type: decision
status: proposed
importance: 4
created: 2026-12-31
updated: 2026-12-31
tags: [netbox, inventory, ipam, provisioning, ownership]
component: netbox
related: [ADR-016, ADR-018]
related_tasks: []
related_milestones: []
supersedes: []
superseded_by: []
---

# Field-level ownership of physical infrastructure data

Proposed (#1155, the operator's requirement of 2026-12-31 on #1099). Acceptance is the operator's. It extends
[ADR-016](ADR-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f.md) (who owns which table) and
[ADR-018](ADR-018-netbox-holds-the-physical-inventory-git-says-what-a-device-i.md) (three owners per device) down to
the field, for the NetBox-first host lifecycle (#1099) and its provisioning contracts (#1152: the guide
`provisioning-data-contracts.md` lands with them). Neither is rewritten.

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
written, and one answer to a difference:

- **Declared** (Git: `inventory.yaml` today; a NetBox field a person owns once the lifecycle of doku-netbox-sdk #1153
  takes over): written by the declaration, changed only by changing the declaration.
- **Discovered, fill-only:** an observation writes the field while it is empty and reports every difference as a
  review line; it never overwrites.
- **Lifecycle transition:** written only by the lifecycle step that owns it (the installation result, a join), with its
  evidence.
- **Never:** not stored in NetBox.

| Field | Owner | Written by, when | On a difference | Public or private |
|---|---|---|---|---|
| Name | declared | the declaration; a rename is a declared change of the same device | the declaration wins; a discovered host name is a review line | public |
| Role | declared | the declaration | the declaration wins | public |
| Site | declared | the declaration | the declaration wins | public |
| Rack, position, face | NetBox (a person) | the declaration only while empty (`fill`, as today); then a person in NetBox | NetBox wins; no review line | public |
| Device type | declared | the declaration | an observed model that disagrees is a review line (`inventory.yaml` comments record what the firmware reports) | public |
| Lifecycle status | lifecycle | a lifecycle transition (planned, staged, active, offline, decommissioning), declared until #1103 defines the transitions | a transition that does not follow from the current status is refused | public |
| Serial (system, board) | observed | discovery, fill-only | a different observed serial is a conflict: refused, with a review line; never overwritten | private |
| Asset tag | NetBox (a person) | a person in NetBox | not written by any tool | private |
| System UUID | observed | discovery, fill-only | a conflict, as the serial | private |
| Interfaces (names, types) | declared (the device type's ports and the device's own) | the declaration | an observed port the declaration lacks, or the reverse, is a review line (as today) | public |
| Hardware addresses | observed | discovery, fill-only | a different address on a declared port is a conflict, as the serial; a new port is a review line | private |
| Cabling | declared | the declaration (`cables`), and LLDP as a review line only (as today) | the declaration wins; what LLDP hears is reported | public |
| Addresses and their status | declared (IPAM) | the declaration; a lease by doku-netbox's lease command | the declaration wins; an observed address not declared is a review line | public for the plan of the network; private where an address identifies a person's device |
| Primary address | declared | the declaration (`primary: true`) | the declaration wins | public |
| Out-of-band address | declared | the declaration (a `mgmt_only` port with its address); `oob_ip` set from it once the lifecycle writes it | the declaration wins; a discovered management interface is a review line | public |
| Cluster membership, intended | declared | the declaration (`cluster`, `cluster: null`) | the declaration wins | public |
| Cluster membership, actual | observed | discovery (the Proxmox API's view), as a report | a difference from the intended is a review line; never written over the intended | public |
| Installation profile and intent | declared | the host intent (doku-netbox, #1153) | the declaration wins; the plan copies it and is refused when it no longer matches | public |
| Installed state | lifecycle | the installation result's reconciliation, from a `passed` `doku.installation-result/1` read by its consumer | a result whose bound identity differs from the device's is refused | public |
| Components (processor, memory, disks) | observed | discovery, fill-only per component | a different component is a review line; a removed one is reported, never deleted | public, their serials private |
| Firmware | observed | discovery, fill-only once written (not written today) | a newer version is a report, not a conflict | public |
| Credentials | Phase | the secrets stage | never in NetBox | private: Phase only |
| Credential references | the deployment input (`secrets.root_password`: where the secrets stage reads the value) | its producer | never in NetBox | a reference, never a value |
| Power state and health | telemetry | the monitoring (VictoriaMetrics, alerts); the topology model reads it | never written to NetBox as a field | public as metrics |

**Desired and observed stay apart.** Declared intent is never overwritten by discovery. An observation fills what is
empty and reports the rest. A failed discovery is never an absence: a host that did not answer keeps its last facts
(as `make netbox-autosync` already does: "the last ones are used"), and no field is cleared because a read failed.

**The legacy synchronization.** Under the lifecycle, `scripts/netbox-sync.py` stops writing, for a device the
lifecycle manages: the lifecycle status, the cluster membership, the installed state and the observed identities
(serial, UUID, hardware addresses). The exact list is the one doku-netbox-sdk enforces (#1153); this repository adopts
it with the pin. Over time the public inventory file keeps the schema (types, roles, platforms, prefixes) and the
declared devices; what a person validates moves to NetBox, as ADR-018 already says of rack and asset tag.

**Plans.** The reviewed plan is the plan applied: `netbox-plan` saves the plan, `netbox-apply` applies that saved plan
and refuses it when NetBox changed since (stale-plan detection, #1153), instead of computing a new one. The 15-minute
timer stays for observations only: it writes what is fill-only and reports the rest; a declared or lifecycle field is
never written by it.

**Private identifiers.** Serials, hardware addresses, UUIDs and disk identities live in NetBox and in the operator's
private files on the workstation (the discovery snapshots and hardware facts that `netbox-sync.py` keeps there), never
in this public repository; fixtures are synthetic (the provisioning package's tests check it, #1152).
Today's public inventory holds none of them: no serial, UUID, asset tag or hardware address key or value
(`services/netbox/inventory.yaml`; it names the hardware address of an AMT port in words, not by value). It does hold
private-range addresses (ports, `addresses`, `prefixes`, `ranges`, `leases`, the `facts` address of each host) and port
descriptions with card models; both are network plan, not identifiers, and stay: the publication audit (#1180, item
L2) found the LAN addresses deliberate.

**Recovery.** NetBox being authoritative does not make it a dependency of rebuilding. No root needs NetBox to plan or
apply (ADR-016), the deployment input is a file the installation reads offline (`doku.deployment-input/1`), and the
inventory can be exported to files (`make netbox-export`). How a rebuild runs without NetBox is the offline recovery
mode's design (#721, #1154), which this decision constrains and does not make.

## Alternatives considered

- **Git owns every field, NetBox mirrors it** — the serials and hardware addresses would have to be committed, which a
  public repository cannot hold; people's placement (rack, asset tag) would need a commit for each.
- **Observation wins, as the serial and the hardware addresses do today** — a replaced board or a misread would
  silently rewrite a device's identity, and the installation plan bound to it would no longer find its machine.
- **NetBox owns every field, Git keeps nothing** — loses the review of declared changes and the rebuild without NetBox.

## Consequences

- doku-netbox-sdk (#1153) implements fill-only observation, the conflict on an identity, the saved and stale-checked
  plan, and the list of fields the legacy synchronization stops writing; this repository adopts them with its pin.
- The serial's and hardware addresses' behaviour changes from overwrite to conflict: a board replacement becomes an
  explicit review, not a silent update.
- The 15-minute timer stops writing declared fields; a declared change waits for a reviewed `netbox-apply`.
- The table is the reference for doku-netbox's reconciliation of `doku.hardware-observation/1` and
  `doku.installation-result/1`.
