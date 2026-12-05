---
title: M012 — Backups and finalization
description: Persistent data is inventoried and backed up to TrueNAS with tested, database-aware restores, and the obsolete infrastructure is retired.
published: true
tags:
- milestone
- planned
- roadmap
editor: markdown
date: '2026-11-14T00:00:00.000Z'
dateCreated: '2026-11-12T00:00:00.000Z'
---

# M012 — Backups and finalization

> **ID:** M012 · **Type:** milestone · **Status:** planned · **Updated:** 2026-11-14 · **Source:** Homelab/homelab-iac · commit [002a65a6d044](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/002a65a6d044d9e90cb99c93606b84e11dd82acc/milestones/M012-backups-and-finalization.md) · `milestones/M012-backups-and-finalization.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M012-backups-and-finalization.md)
>
> **Related:** [Target homelab platform architecture](/docs/architecture/platform) · [homelab-iac — project vision and overview](/docs/project-overview) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [TASK-004 — Representative PBS restore test](/tasks/task-004-pbs-representative-restore) · [TASK-011 — SOPS + age bootstrap secrets](/tasks/task-011-sops-age-bootstrap-secrets) · [TASK-012 — Independent bootstrap and recovery runbook](/tasks/task-012-bootstrap-and-recovery-runbook) · [M010 — Rolling application migration](/milestones/m010-rolling-application-migration)

## Objective

Review dependencies and recovery once the new platform has taken shape.

**Completion criterion:** Persistent data is inventoried and backed up to TrueNAS with tested, database-aware restores, and the obsolete infrastructure is retired.

## Scope

In scope:

- Dependency and persistent-data review; backup workflows to TrueNAS
- PostgreSQL-aware backups, PBS, restore tests
- Bootstrap secrets (SOPS + age) and the recovery runbook; remote state if a second executor needs it

Out of scope:

- Destroying live data during earlier milestones (basic migration safety always applies)

## Expected deliverables

- Backup jobs, restore evidence, recovery runbook

## Dependencies

- M010

## Acceptance criteria

- [ ] A representative restore of each data class succeeded
- [ ] No workload depends on retired infrastructure

## Verification evidence

| Criterion | Command / check | Result | Date |
|-----------|-----------------|--------|------|
| | | not verified | |

## Completion summary

_Not completed._
