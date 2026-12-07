---
title: 'TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state'
description: Native, application-consistent backups of the critical services into Garage or PBS, each with a verified restore, an independent recovery path for keys, and the shared failure domain documented.
published: true
tags:
- task
- in-progress
- program
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state

> **ID:** TASK-070 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [00862b5baea4](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/00862b5baea4051cf5dc650e598861eb1399dbd2/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md) · `tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [TASK-066 — Proxmox Backup Server on TrueNAS through IaC: datastore, retention, verification, Proxmox registration, restore test](/tasks/task-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten) · [TASK-068 — Garage on TrueNAS: s3.doku-lab.net, scoped buckets and keys, compatibility and negative-access tests](/tasks/task-068-garage-on-truenas-s3-doku-lab-net-scoped-buckets-and-keys-co)

## Goal

Every critical service can be restored, and that has been shown.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).
- Discovery 2026-12-04 (read-only): TrueNAS 25.10.7 (Intel N100, 15.4 GiB, VMs supported, 11.7 GB free for VMs), API over
  WebSocket JSON-RPC (`services/observability/truenas-exporter.py`, key in `/truenas`). Destination: the existing, empty
  pool `backup-pool` on a 1 TB USB Seagate Backup Plus Slim (899 GiB available), confirmed by the operator; a temporary
  single-disk location until a real backup disk is added, explicitly not resilient. SSD pool `apps-pool` (133 GiB free)
  holds an empty leftover `apps-pool/pbs_os`. The Garage app is in the TrueNAS community catalog (app 1.3.0, Garage
  v2.6.0). Proxmox: 30 guests, 1.5 TiB provisioned (788 GiB of it four stopped Windows VMs), no shared storage yet.
- Wiki (requirement from TASK-088, [guide](/docs/guides/wiki#backup-and-recovery)): the database `wiki` on the shared
  PostgreSQL holds the wiki's settings, accounts, menus and page history and is covered by the PostgreSQL backup;
  configuration is Git plus Phase `/wiki`; no volume and no uploaded assets. The pages are generated from Git, and
  nothing needs the wiki to be recovered.
- Allocation on `backup-pool`: PBS datastore zvol 500 GiB (fully reserved); installation media dataset quota 100 GiB;
  Garage data quota 120 GiB and metadata quota 10 GiB; about 170 GiB (19 %) kept free. PBS system disk: a 32 GiB zvol on
  `apps-pool`. Retention: keep-last 3, daily 7, weekly 4, monthly 3.

## Acceptance criteria

- [ ] PostgreSQL native backups through the existing authorized path (no new root SSH, no broader access) into Garage, with a verified restore into a disposable instance
- [ ] Plane database and attachments, Forgejo repositories, database and packages, Phase, Authentik, Vaultwarden, NetBox and OpenTofu state: a backup and a restore each, or a recorded blocker
- [ ] encryption keys and bootstrap credentials have a recovery path independent of PBS and Garage
- [ ] documented: PBS and Garage share one disk, so this is not 3-2-1; the data that needs another copy is listed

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
