---
title: 'TASK-106 — pve-core: unexplained freeze of 2026-12-06 and the corosync retransmissions since 2026-12-01'
description: Find why pve-core froze with power on, decide on a watchdog, and explain about 27,000 corosync retransmit lines per day on that node only
published: true
tags:
- task
- planned
- proxmox
- pve-core
- reliability
- corosync
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# TASK-106 — pve-core: unexplained freeze of 2026-12-06 and the corosync retransmissions since 2026-12-01

> **ID:** TASK-106 · **Type:** task · **Status:** planned · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [448b2f786354](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/448b2f786354a524f72ac5ec6bdf1e898d47d551/tasks/TASK-106-pve-core-unexplained-freeze-of-2026-12-06-and-the-corosync-r.md) · `tasks/TASK-106-pve-core-unexplained-freeze-of-2026-12-06-and-the-corosync-r.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-106-pve-core-unexplained-freeze-of-2026-12-06-and-the-corosync-r.md)
>
> **Related:** [M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](/milestones/m023-p0-storage-backup-pool-proxmox-backup-server-shared-installa) · [Proxmox hosts](/docs/guides/proxmox-hosts) · [TASK-105 — Hardware maintenance of 2026-12-06: Proxmox boot disks, guest storage per node, TrueNAS fast-pool and boot disk](/tasks/task-105-hardware-maintenance-of-2026-12-06-proxmox-boot-disks-guest)

## Goal

`pve-core` stays reachable, or restarts by itself when it does not, and the cluster network of that node is as
quiet as the other four.

## Context

- 2026-12-06 20:12:38Z: `pve-core` froze with its power on (the operator's observation); its journal ends
  mid-stream with no error, temperatures and load were normal a minute before, the network card's error counters
  are zero, both disks pass SMART. It was power-cycled at 23:03Z and booted unattended. It carried k3s-server-02,
  pg-01, dns-01, ts-router-01 and infra-edge-02; the platform kept serving on the other members for three hours and
  nobody was told: no alert reached the operator.
- The freeze happened hours after the node's boot disk was replaced and its guests moved to a second NVMe
  (TASK-105), and while the NAS was off (its NFS storage `media` timing out on every node).
- Since 2026-12-01 `pve-core` logs about 27,000 corosync `Retransmit List` lines per day; `pve-compute` logged
  eleven on 2026-12-06. The node is the one on the SFP28 card. Not shown to be related to the freeze.
- [Proxmox hosts](/docs/guides/proxmox-hosts).

## Acceptance criteria

- [ ] A hang of a Proxmox host ends in a reboot without a person (hardware or systemd watchdog; the operator decides:
      it also reboots a node that is merely very slow) and leaves evidence (pstore or a crash dump).
- [ ] A Proxmox node that leaves the cluster raises an alert that reaches the operator (find why this one did not).
- [ ] The retransmissions are explained (link, switch port, MTU, the card's firmware) and gone, or shown harmless.
- [ ] If it freezes again: kernel, firmware and both NVMe disks examined with what the evidence shows.

## Verification

```
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._
