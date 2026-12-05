---
title: TASK-012 — Independent bootstrap and recovery runbook
description: Write and exercise the runbook that rebuilds the management VM from a clean workstation.
published: true
tags:
- task
- planned
- recovery
- runbook
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-11-12T00:00:00.000Z'
---

# TASK-012 — Independent bootstrap and recovery runbook

> **ID:** TASK-012 · **Type:** task · **Status:** planned · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [9d2ad357bb91](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/9d2ad357bb9166d2de20370bae6d851b61457b4f/tasks/TASK-012-bootstrap-and-recovery-runbook.md) · `tasks/TASK-012-bootstrap-and-recovery-runbook.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-012-bootstrap-and-recovery-runbook.md)
>
> **Related:** [Target homelab platform architecture](/docs/architecture/platform) · [ADR-010: New Proxmox cluster founded on pve-management](/docs/decisions/adr-010-new-proxmox-cluster-on-pve-management) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [TASK-008 — Reusable OpenTofu guest module and management VM root](/tasks/task-008-proxmox-guest-module-and-management-vm) · [TASK-009 — Ansible baseline for the management VM (toolchain and runner)](/tasks/task-009-management-vm-ansible-baseline) · [TASK-010 — OpenTofu state management and backups](/tasks/task-010-state-management-and-backups) · [TASK-011 — SOPS + age bootstrap secrets](/tasks/task-011-sops-age-bootstrap-secrets)

> Deferred by the operator on 2026-11-14: not a prerequisite for the rebuild (moved from M001 to M012, backups and finalization).

**Authorization:** LIVE_CHANGE with approval. A task status never authorizes a live change by itself.

## Goal

Recovery of the management layer is documented and proven.

## Context

- TASK-008..011

## Acceptance criteria

- [ ] Runbook lists prerequisites (repo mirror, age key, backups) and exact commands
- [ ] Followed once end to end from a workstation; gaps fixed

## Verification

- Recorded run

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
