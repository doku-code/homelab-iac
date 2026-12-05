---
id: TASK-070
title: 'Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state'
summary: Native, application-consistent backups of the critical services into Garage or PBS, each with a verified restore, an independent recovery path for keys, and the shared failure domain documented.
type: task
status: planned
priority: high
milestone: M023
created: 2026-12-04
updated: 2026-12-05
tags:
- program
depends_on:
- TASK-066
- TASK-068
related:
- ARCH-dokulab-program
- ADR-021
- ADR-012
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence: []
program:
  repo: homelab-iac
  stage: planned
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: granted 2026-12-04 for backups and restores into disposable targets; no broadening of PostgreSQL access
  workstream: Security and Recovery
---

# Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state

## Goal

Every critical service can be restored, and that has been shown.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).
- Discovery 2026-12-04 (read-only): TrueNAS 25.10.7 (Intel N100, 15.4 GiB, VMs supported, 11.7 GB free for VMs), API over
  WebSocket JSON-RPC (`services/observability/truenas-exporter.py`, key in `/truenas`). Destination: the existing, empty
  pool `backup-pool` on a 1 TB USB Seagate Backup Plus Slim (899 GiB available), confirmed by the operator; a temporary
  single-disk location until a real backup disk is added, explicitly not resilient. SSD pool `apps-pool` (133 GiB free)
  holds an empty leftover `apps-pool/pbs_os`. The Garage app is in the TrueNAS community catalog (app 1.3.0, Garage
  v2.6.0). Proxmox: 30 guests, 1.5 TiB provisioned (788 GiB of it four stopped Windows VMs), no shared storage yet.
- Wiki (requirement from TASK-088, [guide](../docs/guides/wiki.md#backup-and-recovery)): the database `wiki` on the shared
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
