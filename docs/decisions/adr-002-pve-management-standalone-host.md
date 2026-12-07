---
title: 'ADR-002: pve-management as a standalone host'
description: The fresh Proxmox host pve-management stays outside the compute cluster and runs only management VMs (IaC toolchain, runner, later Windmill/Phase).
published: true
tags:
- decision
- superseded
- management
- bootstrap
- proxmox
editor: markdown
date: '2026-11-14T00:00:00.000Z'
dateCreated: '2026-11-12T00:00:00.000Z'
---

# ADR-002: pve-management as a standalone host

> **ID:** ADR-002 · **Type:** decision · **Status:** superseded · **Updated:** 2026-11-14 · **Source:** Homelab/homelab-iac · commit [002a65a6d044](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/002a65a6d044d9e90cb99c93606b84e11dd82acc/docs/decisions/ADR-002-pve-management-standalone-host.md) · `docs/decisions/ADR-002-pve-management-standalone-host.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-002-pve-management-standalone-host.md)
>
> **Related:** [Target homelab platform architecture](/docs/architecture/platform) · [TASK-007 — Scoped Proxmox API token and SSH access for pve-management](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-007-pve-management-access.md) · [TASK-008 — Reusable OpenTofu guest module and management VM root](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-008-proxmox-guest-module-and-management-vm.md) · [TASK-009 — Ansible baseline for the management VM (toolchain and runner)](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-009-management-vm-ansible-baseline.md) · [M001 — Management workstation](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M001-bootstrap-pve-management.md) · [ADR-010: New Proxmox cluster founded on pve-management](/docs/decisions/adr-010-new-proxmox-cluster-on-pve-management)

> Superseded on 2026-11-14 by [ADR-010](/docs/decisions/adr-010-new-proxmox-cluster-on-pve-management): pve-management founds the new cluster.

## Context

Recovery and orchestration should not depend on the compute cluster they manage. A fresh
Proxmox VE host, `pve-management`, is installed and empty.

## Decision

- `pve-management` remains independent of the future compute cluster (no cluster join).
- The hypervisor stays minimal: no application stacks on the host itself.
- The first guest is an Ubuntu Server management VM holding the IaC toolchain and a
  dedicated Forgejo runner; Windmill and Phase get their own VMs when resources allow.
- It is first provisioned from the existing infrastructure (current runner/workstation), so
  the management VM is never a prerequisite of its own creation.
- Access uses a dedicated, scoped Proxmox API token and SSH key; both must be verified, not assumed.

## Consequences

- Bootstrap must also run from an administrator workstation (disaster recovery path).
- Capacity of `pve-management` limits how many management services it hosts; placement of
  Windmill/Phase is confirmed per milestone.
