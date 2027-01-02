---
title: ADR-037 — Physical identity and hardware inventory in NetBox
description: Each physical device has a permanent HL tag and a readable hardware record in NetBox; identity, composition and firmware are told apart; one collector built on maintained tools feeds it
published: true
tags:
- decision
- proposed
- netbox
- inventory
- hardware
- identity
- provisioning
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2027-01-01T00:00:00.000Z'
---

# ADR-037 — Physical identity and hardware inventory in NetBox

> **ID:** ADR-037 · **Type:** decision · **Status:** proposed · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [f8fac9863db1](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f8fac9863db1d85688ca9bee58454b9605b96961/docs/decisions/ADR-037-physical-identity-and-hardware-inventory-in-netbox.md) · `docs/decisions/ADR-037-physical-identity-and-hardware-inventory-in-netbox.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-037-physical-identity-and-hardware-inventory-in-netbox.md)
>
> **Related:** [ADR-034 — Field-level ownership of physical infrastructure data](/docs/decisions/adr-034-field-level-ownership-of-physical-infrastructure-data) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f) · [ADR-018 — NetBox holds the physical inventory: Git says what a device is, machines report their hardware, people place it](/docs/decisions/adr-018-netbox-holds-the-physical-inventory-git-says-what-a-device-i) · [ADR-036 — Bare-metal provisioning uses the official Proxmox network installer](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in) · [Hardware inventory: which collector, and how NetBox holds components](/docs/investigations/hardware-inventory-collectors-and-netbox-components) · [Provisioning data contracts](/docs/guides/provisioning-data-contracts)

The operator took these decisions on 2027-01-01 and they guide the work now; this record awaits their acceptance
(#1265). It extends [ADR-034](/docs/decisions/adr-034-field-level-ownership-of-physical-infrastructure-data), which says who owns
each field, and gives [ADR-036](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in) the identity it
installs on.

## Context

A machine keeps existing while its name, role, system and parts change, and some have no usable serial number at all.
One identifier cannot carry that. Hardware facts were also collected in two ways and stored in a NetBox object that is
being retired.

## Decision

**Six things are kept apart:**

| What | Answers | Changes when | Where |
|---|---|---|---|
| Asset tag | which physical machine is this | never | NetBox `asset_tag` |
| Name and role | what is it used for | it gets another purpose | Git, then NetBox |
| Identity evidence | how is it recognized: serial, UUID, wired cards, component serials | a part is replaced | NetBox |
| Composition | what is inside | a part is replaced | NetBox components |
| Firmware | which versions | an update | NetBox |
| Health and load | how is it doing | all the time | monitoring, never NetBox |

1. **Asset tags are `HL-0001` onwards**, one sequence for all physical equipment. A tag is never reused, and a
   replacement machine gets a new one even under an old name. Virtual machines, containers, services and single
   components get none. NetBox is the register.
2. **Recognition is explained.** Identity, composition and firmware each have their own fingerprint, with the
   identifiers behind it, so that one new memory stick does not make a machine unknown. A match says what it rests on.
   A doubt is reported and never resolved silently. A fingerprint authorizes nothing: installing still needs ADR-036's
   approval.
3. **One collector, built on maintained tools.** Ours stays for what matters here: rejecting factory placeholders and
   giving one format. Detection itself comes from standard utilities. Appliances are read through the access they
   offer, into the same format. It only reads: it never updates firmware, changes a setting, or opens files,
   keys or personal data.
4. **NetBox is where a person looks.** Current identity, components, firmware, date and source of the last reading, and
   the changes that matter are reached from the device's page, with NetBox's own features first.
5. **Components are Modules** in their physical bays, replacing the retired Inventory Items. A component is installed in
   one machine at a time; a moved part is reported as moved.
6. **Missing is not removed.** A failed or partial reading never erases a validated fact. Only meaningful changes are
   recorded, not every reading.

## Alternatives considered

- **One fingerprint for the whole machine:** breaks at the first replaced part, and cannot say why. Rejected.
- **The system serial or UUID alone:** some machines report only placeholders. Rejected.
- **GLPI (agent or server), Ironic's inspector:** compared on disposable machines
  ([results](/docs/investigations/hardware-inventory-collectors-and-netbox-components)); they accept placeholders as real
  values or need their own platform. Their useful coverage is taken into ours through the same standard tools.
- **A NetBox plugin or an inventory service:** only if NetBox's own features prove insufficient.

## Consequences

- In ADR-034's table, the asset tag is written by the operator's assignment, and "inventory items" reads "Modules" once
  the migration is done; the ownership of each field does not change.
- The synchronization learns Modules before any record is migrated (#1295). The old records are deleted only by a
  separate decision.
- Fingerprints and device reports are #1296, the single collector and its coverage #1297. None of them delays an
  installation.
