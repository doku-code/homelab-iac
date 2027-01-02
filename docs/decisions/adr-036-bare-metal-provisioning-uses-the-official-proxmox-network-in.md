---
title: ADR-036 — Bare-metal provisioning uses the official Proxmox network installer
description: A machine boots from the network, is identified read-only, and the official installer runs once with one approved plan; our code keeps identity, approval and verification; USB is the fallback
published: true
tags:
- decision
- proposed
- provisioning
- proxmox
- installation
- pxe
- authorization
- netbox
- phase
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2027-01-01T00:00:00.000Z'
---

# ADR-036 — Bare-metal provisioning uses the official Proxmox network installer

> **ID:** ADR-036 · **Type:** decision · **Status:** proposed · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [f8fac9863db1](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f8fac9863db1d85688ca9bee58454b9605b96961/docs/decisions/ADR-036-bare-metal-provisioning-uses-the-official-proxmox-network-in.md) · `docs/decisions/ADR-036-bare-metal-provisioning-uses-the-official-proxmox-network-in.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-036-bare-metal-provisioning-uses-the-official-proxmox-network-in.md)
>
> **Related:** [ADR-035 — Connected provisioning: the official installer fetches its answer once from a single-use authorization on the controller](/docs/decisions/adr-035-connected-provisioning-the-official-installer-fetches-its-an) · [ADR-037 — Physical identity and hardware inventory in NetBox](/docs/decisions/adr-037-physical-identity-and-hardware-inventory-in-netbox) · [ADR-034 — Field-level ownership of physical infrastructure data](/docs/decisions/adr-034-field-level-ownership-of-physical-infrastructure-data) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [Network boot for Proxmox installations](/docs/guides/network-provisioning) · [Proxmox VE automated installation](/docs/guides/proxmox-ve-automated-installation)

The operator took these decisions on 2027-01-01 and they guide the work now; this record awaits their acceptance
(#1265). Once accepted it replaces [ADR-035](/docs/decisions/adr-035-connected-provisioning-the-official-installer-fetches-its-an).

## Context

The project assembles mature tools and writes no provisioning engine ([vision](/docs/project-overview)). Physical
hosts had drifted from that: a USB stick with its own boot path, its own hand-over and a planned coordinator grew
around an installer that already fetches its answer over the network, checks it before writing and reports when it is
done. Discovery, approval and installation also need to stay three separate things: seeing a machine must never be a
step towards erasing it.

## Decision

**One path, from an unknown machine to a managed host:**

| Step | What happens | Owner |
|---|---|---|
| 1. Boot | the machine starts from the network and gets a menu; nothing starts alone | iPXE on the provisioning VM; pfSense stays the only DHCP server |
| 2. Discover | its hardware is read in memory; no disk is mounted or written | our collector (ADR-037) |
| 3. Reconcile | the machine is matched to its inventory record; a doubt stops here | NetBox, through `doku-netbox` |
| 4. Plan | what will be installed, on which disk, with a digest | `doku_proxmox_bootstrap` |
| 5. Approve | the operator approves that plan; it opens once, for a short time | the operator |
| 6. Install | the installer fetches the approved answer and writes one disk | the official Proxmox VE installer |
| 7. Verify | SSH with the host's own keys, facts read again, NetBox updated | our verification, then Ansible |

**The rules that hold on every path:**

1. **The installer is Proxmox's.** What it offers is used as it is. Our code is limited to what it does not do:
   recognize the machine, tie an approval to one plan, protect the disks, prepare credentials, verify the result.
2. **An approval covers one machine, one disk, one plan, once.** It expires. Older plans, changed hardware or an
   ambiguous disk are refused. A finished installation is never offered again.
3. **Discovery is the default.** An unknown machine can be read; it can never approve itself. The goal is
   that an unregistered machine reaches discovery by itself; today each one first needs its entry in pfSense.
4. **One system disk, ext4.** Disks are chosen by their permanent identity. Every other disk is left alone. No mirror.
5. **Secrets stay in Phase.** Boot files, menus and answers hold none; the root password is set over SSH after the
   installation. Serial numbers and addresses select a machine, they do not authenticate it. The host accepts named SSH
   keys only, never a copy of another machine's list.
6. **Joining a cluster is another operation.** A standalone host stays standalone.
7. **A host is operational after its verification**, not when the installer ends.

**Where it lives.** The boot service is one small VM in the cluster, never on a host it may have to install. Images are
in the private Garage storage. The NAS or this VM being down never stops an installed machine from starting.

**USB is the fallback**, with the same plan, answer and checks. It is kept as it is and not developed further.

**Trust limit, accepted for this network.** The first boot files travel unprotected on the LAN, so someone already on it
could interfere. That is why no reusable secret is ever in them, and why the operator looks at the machine's own screen
before the real password is set.

## Alternatives considered

- **Our own installation logic:** repeats what the vendor maintains. Rejected.
- **The coordinator on the workstation (ADR-035):** the same single-use principle, with more parts. Its principle is
  kept; the process on the workstation, the pairing codes and the two modes are not.
- **Ironic, MAAS, Foreman, Proxmox Datacenter Manager:** a platform to run for a handful of hosts, or no single-use
  approval. Rejected.
- **USB as the main path:** a person at each machine, and a stick to keep current. Fallback only.

## Consequences

- The older paths are removed only after a network installation is proven on `pve-rack`, the first host and test machine.
- Network, USB and remote media are ways to start the same path, not separate installers. Remote management such as Intel
  AMT is optional, and has nothing to do with joining a cluster.
- `pve-k3s-01` to `03` follow. Each physical installation needs its own approval.
- Other boot media and result import stay deferred (#1291) and would reuse this path, not add a second one.
- Procedure: [network provisioning](/docs/guides/network-provisioning). Data formats:
  [contracts](/docs/guides/provisioning-data-contracts).
