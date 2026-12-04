---
title: 'M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services'
description: backup-pool carries the PBS datastore, shared Proxmox installation media and Garage S3; data services centralized, PostgreSQL first; backups proven by restores.
published: true
tags:
- milestone
- active
- storage
- backup
- recovery
- truenas
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services

> **ID:** M023 · **Type:** milestone · **Status:** active · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M023-p0-storage-backup-pool-proxmox-backup-server-shared-installa.md)

## Objective

The operator's P0 directive of 2026-12-04: backups and recovery come back, on infrastructure rebuilt from the
repository. TrueNAS keeps the disk; the pool `backup-pool` (a 1 TB USB disk, temporary until a real backup disk is
added, confirmed by the operator) carries separate zvols and datasets for the PBS datastore, the shared Proxmox
installation media and Garage. Data services are inventoried and centralized: PostgreSQL first, Garage for S3.


## Scope

In scope: TASK-065 (storage as code), TASK-066 (PBS), TASK-067 (installation media), TASK-068 (Garage), TASK-069
(data-service audit and ADR), TASK-070 (application backups and restores), TASK-071 (object-storage consolidation).

Out of scope: redundancy or a second backup location (the single disk is one failure domain; documented, not solved),
hardware purchases, moving running workloads onto backup-pool, migrating every application at once.

## Expected deliverables

- Storage objects on TrueNAS as code, capacity alerts.
- PBS VM from code, schedules, retention, verification, a real restore.
- One shared media storage on every Proxmox node, used by provisioning.
- Garage at s3.doku-lab.net with per-consumer buckets and keys.
- The data-service inventory, a PostgreSQL-first ADR and a validation test.

## Dependencies

- TASK-065 before TASK-066, TASK-067 and TASK-068; TASK-066 and TASK-068 before TASK-070; TASK-068 and TASK-069 before
  TASK-071. TASK-069 is independent.

## Acceptance criteria

- [ ] backup-pool laid out with quotas and reservations, capacity monitored
- [ ] PBS deployed from code; VM and LXC backup coverage established; a disposable guest restored and checked
- [ ] installation media shared on the Proxmox nodes and used by the provisioning workflows
- [ ] Garage serves s3.doku-lab.net; scoped keys and negative-access tests pass
- [ ] existing S3 consumers have verified migration plans or completed migrations (tracked per consumer)
- [ ] PostgreSQL-first ADR accepted; data services inventoried and triaged; new deployments validated
- [ ] backup and restore procedures verified; Homepage, NetBox, Phase, monitoring and catalog integrations present
- [ ] the shared failure domain, capacity limits and the expansion path documented

## Verification evidence

| Criterion | Command / check | Result | Date |
|-----------|-----------------|--------|------|
| | | not verified | |

## Completion summary

_Not completed._
