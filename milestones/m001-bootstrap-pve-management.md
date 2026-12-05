---
title: M001 — Management workstation
description: Existing infrastructure provisions and configures the management workstation VM on pve-management from IaC, and operations move to it.
published: true
tags:
- milestone
- completed
- bootstrap
- pve-management
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-11-12T00:00:00.000Z'
---

# M001 — Management workstation

> **ID:** M001 · **Type:** milestone · **Status:** completed · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [0c6fbecd6cfc](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/0c6fbecd6cfc4b9036d54b04510f19ef9bd6694c/milestones/M001-bootstrap-pve-management.md) · `milestones/M001-bootstrap-pve-management.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M001-bootstrap-pve-management.md)
>
> **Related:** [Target homelab platform architecture](/docs/architecture/platform) · [pve-management bootstrap — readiness and implementation plan](/docs/investigations/pve-management-bootstrap) · [ADR-009: Management VM as a GNOME admin workstation](/docs/decisions/adr-009-management-vm-gnome-admin-workstation) · [ADR-003: OpenTofu for new infrastructure](/docs/decisions/adr-003-opentofu-for-new-infrastructure) · [ADR-010: New Proxmox cluster founded on pve-management](/docs/decisions/adr-010-new-proxmox-cluster-on-pve-management) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [TASK-006 — Target repository layout, OpenTofu toolchain and management Make targets](/tasks/task-006-target-layout-and-service-contract) · [TASK-007 — Scoped Proxmox API token and SSH access for pve-management](/tasks/task-007-pve-management-access) · [TASK-008 — Reusable OpenTofu guest module and management VM root](/tasks/task-008-proxmox-guest-module-and-management-vm) · [TASK-009 — Ansible baseline for the management VM (toolchain and runner)](/tasks/task-009-management-vm-ansible-baseline) · [TASK-010 — OpenTofu state management and backups](/tasks/task-010-state-management-and-backups) · [TASK-028 — Workstation VM renders on the host's graphics adapter](/tasks/task-028-workstation-vm-renders-on-the-host-s-graphics-adapter)

## Objective

Establish the independent management foundation on the fresh pve-management host.

Implementation plan: [INV-pve-management-bootstrap](/docs/investigations/pve-management-bootstrap).

**Completion criterion:** Existing infrastructure provisions and configures the management workstation
VM on pve-management from IaC, and the operator works from it.

Re-scoped by the operator on 2026-11-14: the state stays local on the workstation; SOPS bootstrap
secrets (TASK-011) and the recovery runbook (TASK-012) are deferred to M012. No Forgejo runner on the
management VM (dedicated runner: M003). The VM is a genuine Ubuntu Desktop installed from the official ISO
(ADR-009); the first Ubuntu Server-based VM was replaced on 2026-11-14.

## Scope

In scope:

- Connectivity, scoped Proxmox API token, TLS trust and SSH access
- OpenTofu root `terraform/stacks/pve-management-control`: Desktop ISO, VM 100, autoinstall
- Ansible baseline and `admin_workstation` role: toolchain, Zed, Claude Code, Codex, GNOME Remote Login
- Local OpenTofu state, handed over from the Mac to the workstation

Out of scope:

- Phase, Windmill and application services
- Creating the new Proxmox cluster (M002, [ADR-010](/docs/decisions/adr-010-new-proxmox-cluster-on-pve-management))

## Expected deliverables

- `terraform/stacks/pve-management-control` (Desktop ISO + autoinstall)
- `ansible/playbooks/configure-mgmt-control.yml` and `ansible/roles/admin_workstation`
- [Handoff](/docs/handoff) for sessions on the workstation

## Dependencies

- None

## Acceptance criteria

- [x] A plan/apply from a workstation creates the management VM on pve-management (TASK-008, first install)
- [x] The Ubuntu Desktop VM is installed from the official ISO; a second plan is a no-op (TASK-008)
- [x] Ansible converges the VM; a second run reports no changes (TASK-009)
- [x] Thincast RDP, Zed, Claude Code, Codex, OpenTofu, Ansible, Git and Forgejo access work as `ubuntu` (TASK-009)
- [x] The OpenTofu state is handed over to the VM and recognized there (TASK-010)

## Verification evidence

| Criterion | Command / check | Result | Date |
|-----------|-----------------|--------|------|
| Desktop install, no-op plan | `make mgmt-plan` (Mac, then VM) | No changes | 2026-11-16 |
| Convergence + idempotency | `make mgmt-configure` ×2 | changed=0 on rerun | 2026-11-14 |
| State handover | `tofu state list` + plan on the VM | 2 resources, No changes | 2026-11-16 |
| Thincast two-stage login | operator, Thincast client | PASS, both stages | 2026-11-17 |
| RDP limited to the LAN | `sudo ufw status verbose` | deny incoming; 3389 only from 192.168.0.0/24 (ruleset, not an external connection test) | 2026-11-17 |
| Tools and Forgejo access as `ubuntu` | versions, `git ls-remote origin` | PASS for fetch; push access is a first-session operator step (handoff) | 2026-11-17 |

## Completion summary

Completed 2026-11-17. VM 100 `mgmt-control-01` was created by OpenTofu from the official Ubuntu Desktop
ISO, converged by Ansible (idempotent), took over the OpenTofu state, and is the operator's workstation
(Thincast two-stage login confirmed). RDP exposure outside the LAN is limited by the ufw ruleset; that
criterion was checked from the configuration, not with a connection attempt from outside.
