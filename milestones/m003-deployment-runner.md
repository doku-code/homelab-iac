---
title: M003 — Dedicated Forgejo deployment runner
description: A dedicated runner VM, built with OpenTofu and Ansible, executes approved infrastructure workflows from the existing Forgejo with scoped credentials.
published: true
tags:
- milestone
- completed
- roadmap
editor: markdown
date: '2026-11-17T00:00:00.000Z'
dateCreated: '2026-11-12T00:00:00.000Z'
---

# M003 — Dedicated Forgejo deployment runner

> **ID:** M003 · **Type:** milestone · **Status:** completed · **Updated:** 2026-11-17 · **Source:** Homelab/homelab-iac · commit [c8415e618ebf](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/c8415e618ebfe9f82a8b242cc5877f87d56963d0/milestones/M003-deployment-runner.md) · `milestones/M003-deployment-runner.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M003-deployment-runner.md)
>
> **Related:** [Target homelab platform architecture](/docs/architecture/platform) · [homelab-iac — project vision and overview](/docs/project-overview) · [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) · [ADR-014: Dedicated Forgejo deployment runner](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [TASK-014 — Bootstrap deployment runner VM on pve-core](/tasks/task-014-bootstrap-deployment-runner-vm) · [M002 — New Proxmox cluster (four nodes)](/milestones/m002-proxmox-compute-capacity)

## Objective

Automate approved OpenTofu, Ansible, k3s and Helm jobs from Forgejo without giving CT301 deployment credentials.

**Completion criterion:** A dedicated runner VM, built with OpenTofu and Ansible, executes approved infrastructure workflows from the existing Forgejo with scoped credentials.

Placement (operator, 2026-11-17): the bootstrap runner `deploy-runner-01` runs on `pve-core` (6 vCPU / 8 GiB;
`pve-management` was too small); design and runbook in [TASK-014](/tasks/task-014-bootstrap-deployment-runner-vm).

## Scope

In scope:

- Runner VM (OpenTofu `headless-vm` module) and Ansible role
- Registration with the current Forgejo; protected-ref, approval-gated workflows
- Scoped Proxmox and Kubernetes credentials
- State access for the roots the runner applies (TASK-010 decides the backend at that point)

Out of scope:

- Migrating Forgejo
- Credentials on CT301

## Expected deliverables

- Runner root, role and one approved workflow

## Dependencies

- M002

## Acceptance criteria

- [x] A reviewed workflow plans and applies a disposable resource through the runner
- [x] Validation jobs never receive deployment credentials

## Verification evidence

| Criterion | Command / check | Result | Date |
|-----------|-----------------|--------|------|
| Reviewed workflow plans and applies a disposable resource | `deploy.yml` dispatch on `main` → `make deploy-runner-review` / `deploy-runner-approve` → dispatch apply | PASS: VM 9900 created (runs 92–93) and destroyed (runs 94–95) through the runner with `deploy-runner@pve!ci` (TASK-014) | 2026-11-17 |
| Validation jobs never receive deployment credentials | `tests/deploy-runner.py` (only `deploy.yml` targets `homelab-deploy`; other workflows reference no Proxmox/deploy secrets); runner's token readable only by `deploy` | PASS | 2026-11-17 |

## Completion summary

Completed 2026-11-17 with TASK-014: `deploy-runner-01` on pve-core runs approved OpenTofu workflows from
Forgejo with a pool-scoped Proxmox token; approval is out-of-band over SSH; CT301 stays validation-only.
Deferred: Kubernetes credentials (M004), shared-state roots (TASK-010); branch protection on `main` set 2026-11-17.
