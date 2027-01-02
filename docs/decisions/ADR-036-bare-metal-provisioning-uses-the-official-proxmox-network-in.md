---
id: ADR-036
title: Bare-metal provisioning uses the official Proxmox network installer
summary: "A machine boots from the network, is identified read-only, and the official installer runs once with one approved plan; our code keeps identity, approval and verification; USB is the fallback"
type: decision
status: proposed
importance: 5
created: 2027-01-01
updated: 2027-01-01
tags: [provisioning, proxmox, installation, pxe, authorization, netbox, phase]
component: proxmox-install
related: [ADR-035, ADR-037, ADR-034, ADR-016, ADR-004, ADR-008, GUIDE-network-provisioning, GUIDE-proxmox-ve-automated-installation]
related_tasks: []
related_milestones: []
supersedes: []
superseded_by: []
topics: [physical host, installation, bare metal, pxe, usb, approval]
---

# Bare-metal provisioning uses the official Proxmox network installer

The operator took these decisions on 2027-01-01 and they guide the work now; this record awaits their acceptance
(#1265). Once accepted it replaces [ADR-035](ADR-035-connected-provisioning-the-official-installer-fetches-its-an.md).

## Context

The project assembles mature tools and writes no provisioning engine ([vision](../project-overview.md)). Physical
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
- Procedure: [network provisioning](../guides/network-provisioning.md). Data formats:
  [contracts](../guides/provisioning-data-contracts.md).
