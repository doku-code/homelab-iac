---
id: M023
title: 'P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services'
summary: backup-pool carries the PBS datastore, shared Proxmox installation media and Garage S3; data services centralized, PostgreSQL first; backups proven by restores.
type: milestone
status: active
priority: critical
created: 2026-12-04
updated: 2026-12-04
tags:
- storage
- backup
- recovery
- truenas
- program
related_tasks:
- TASK-065
- TASK-066
- TASK-067
- TASK-068
- TASK-069
- TASK-070
- TASK-071
related_decisions: []
related:
- ARCH-dokulab-program
- ADR-021
- ADR-012
- ADR-020
depends_on: []
completion_criteria:
- PBS restore of a disposable guest verified
- shared installation media used by provisioning
- Garage scoped keys and negative-access tests pass
- data services inventoried and the PostgreSQL-first ADR accepted
- critical service restores verified or blockers recorded
---

<!--
Milestone: a meaningful development outcome, not daily activity.
Create when: a body of work produces a verifiable outcome worth tracking as a unit.
Status vocabulary: planned | active | blocked | completed | cancelled.
Rule: status becomes `completed` only after every acceptance criterion is verified
and the evidence is recorded below. An agent's claim is not evidence.
-->

# P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services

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
