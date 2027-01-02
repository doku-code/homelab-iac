---
id: ADR-037
title: Physical identity and hardware inventory in NetBox
summary: "Each physical device has a permanent HL tag and a readable hardware record in NetBox; identity, composition and firmware are told apart; one collector built on maintained tools feeds it"
type: decision
status: proposed
importance: 5
created: 2027-01-01
updated: 2027-01-01
tags: [netbox, inventory, hardware, identity, provisioning]
component: netbox
related: [ADR-034, ADR-016, ADR-018, ADR-036, INV-hardware-inventory-collectors-and-netbox-components, GUIDE-provisioning-data-contracts]
related_tasks: []
related_milestones: []
supersedes: []
superseded_by: []
topics: [asset tag, owner, serial number, physical device, lifecycle]
---

# Physical identity and hardware inventory in NetBox

The operator took these decisions on 2027-01-01 and they guide the work now; this record awaits their acceptance
(#1265). It extends [ADR-034](ADR-034-field-level-ownership-of-physical-infrastructure-data.md), which says who owns
each field, and gives [ADR-036](ADR-036-bare-metal-provisioning-uses-the-official-proxmox-network-in.md) the identity it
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
  ([results](../investigations/hardware-inventory-collectors-and-netbox-components.md)); they accept placeholders as real
  values or need their own platform. Their useful coverage is taken into ours through the same standard tools.
- **A NetBox plugin or an inventory service:** only if NetBox's own features prove insufficient.

## Consequences

- In ADR-034's table, the asset tag is written by the operator's assignment, and "inventory items" reads "Modules" once
  the migration is done; the ownership of each field does not change.
- The synchronization learns Modules before any record is migrated (#1295). The old records are deleted only by a
  separate decision.
- Fingerprints and device reports are #1296, the single collector and its coverage #1297. None of them delays an
  installation.
