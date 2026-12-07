---
title: 'TASK-066 — Proxmox Backup Server on TrueNAS through IaC: datastore, retention, verification, Proxmox registration, restore test'
description: A PBS VM on TrueNAS from code, its datastore on a backup-pool zvol, schedules and retention for every recovery-critical guest, registered on the cluster, proven by a real restore.
published: true
tags:
- task
- in-progress
- program
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-066 — Proxmox Backup Server on TrueNAS through IaC: datastore, retention, verification, Proxmox registration, restore test

> **ID:** TASK-066 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [6b65e1ae2b2b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/6b65e1ae2b2b49184ddf2f4c673c469852ca349a/tasks/TASK-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten.md) · `tasks/TASK-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [TASK-065 — Storage foundation on backup-pool: datasets, zvols and quotas as code, capacity monitoring](/tasks/task-065-storage-foundation-on-backup-pool-datasets-zvols-and-quotas)

## Goal

Backups of the Proxmox guests exist again, on a PBS that can be rebuilt from the repository, and a restore has been shown to work.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).
- Discovery 2026-12-04 (read-only): TrueNAS 25.10.7 (Intel N100, 15.4 GiB, VMs supported, 11.7 GB free for VMs), API over
  WebSocket JSON-RPC (`services/observability/truenas-exporter.py`, key in `/truenas`). Destination: the existing, empty
  pool `backup-pool` on a 1 TB USB Seagate Backup Plus Slim (899 GiB available), confirmed by the operator; a temporary
  single-disk location until a real backup disk is added, explicitly not resilient. SSD pool `apps-pool` (133 GiB free)
  holds an empty leftover `apps-pool/pbs_os`. The Garage app is in the TrueNAS community catalog (app 1.3.0, Garage
  v2.6.0). Proxmox: 30 guests, 1.5 TiB provisioned (788 GiB of it four stopped Windows VMs), no shared storage yet.
- Allocation on `backup-pool`: PBS datastore zvol 500 GiB (fully reserved); installation media dataset quota 100 GiB;
  Garage data quota 120 GiB and metadata quota 10 GiB; about 170 GiB (19 %) kept free. PBS system disk: a 32 GiB zvol on
  `apps-pool`. Retention: keep-last 3, daily 7, weekly 4, monthly 3.

## Acceptance criteria

- [ ] PBS VM on TrueNAS from code (system disk on apps-pool, datastore on the backup-pool zvol, ext4 or xfs inside), unattended installation where supported, version recorded
- [ ] DNS name, TLS with a verified fingerprint, Phase-managed credentials (`/pbs`), a scoped backup identity per client, API tokens not root
- [ ] datastore with prune (keep-last 3, daily 7, weekly 4, monthly 3), garbage collection and verify jobs
- [ ] PBS storage registered on the doku-lab cluster; backup jobs cover the recovery-critical and management guests (coverage table in the guide; the stopped Windows VMs excluded with the reason)
- [ ] a real restore of a disposable guest, booted and checked
- [ ] PBS configuration, credentials and the encryption key have a recovery copy outside PBS (recovery bundle)
- [ ] Homepage card, NetBox, monitoring and failure notifications, catalog entry, runbook (service integration contract)

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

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
