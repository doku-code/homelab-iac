---
title: TASK-008 — Reusable OpenTofu guest module and management VM root
description: Write modules/opentofu/proxmox-guest (bpg/proxmox, cloud-init) and the stacks/management root that creates the Ubuntu management VM.
published: true
tags:
- task
- completed
- opentofu
- pve-management
editor: markdown
date: '2026-11-16T00:00:00.000Z'
dateCreated: '2026-11-12T00:00:00.000Z'
---

# TASK-008 — Reusable OpenTofu guest module and management VM root

> **ID:** TASK-008 · **Type:** task · **Status:** completed · **Updated:** 2026-11-16 · **Source:** Homelab/homelab-iac · commit [2f2f2d55bada](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2f2f2d55bada87fa8d885972ad5a03533c7cf58c/tasks/TASK-008-proxmox-guest-module-and-management-vm.md) · `tasks/TASK-008-proxmox-guest-module-and-management-vm.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-008-proxmox-guest-module-and-management-vm.md)
>
> **Related:** [Target homelab platform architecture](/docs/architecture/platform) · [ADR-002: pve-management as a standalone host](/docs/decisions/adr-002-pve-management-standalone-host) · [ADR-003: OpenTofu for new infrastructure](/docs/decisions/adr-003-opentofu-for-new-infrastructure) · [TASK-006 — Target repository layout, OpenTofu toolchain and management Make targets](/tasks/task-006-target-layout-and-service-contract) · [TASK-007 — Scoped Proxmox API token and SSH access for pve-management](/tasks/task-007-pve-management-access) · [TASK-010 — OpenTofu state management and backups](/tasks/task-010-state-management-and-backups)

**Authorization:** OFFLINE_CODE, then LIVE_CHANGE apply with approval. A task status never authorizes a live change by itself.

## Goal

Provision the management VM declaratively and idempotently.

## Context

- Plan, reusable assets and acceptance tests: [INV-pve-management-bootstrap](/docs/investigations/pve-management-bootstrap)
- TASK-006 layout
- TASK-007 access
- Legacy `terraform/examples/cloud-image-vm` as a reference only

## Acceptance criteria

- [x] Existing `headless-vm` module reused (engine-agnostic, legacy defaults kept); root tested with mocked provider (`tofu test`)
- [x] Root plans the management VM with explicit placement/storage/network inputs
- [x] Apply (approved) creates it; second plan shows no changes

## Verification

- tofu fmt/validate/test offline
- Approved plan and apply on pve-management

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| `tofu test` (contract + 4 refusal cases) | PASS 5/5 | terraform/stacks/pve-management-control/tests | 2026-11-12 |
| Legacy mocked Terraform tests after the module change | PASS 13/13 | tests/vm-profiles.py | 2026-11-12 |
| Allocation confirmed (VMID 100, 192.168.0.39/24, 8 vCPU, 8 GiB, 120 GiB with discard, Ubuntu 26.04) | Recorded in private tfvars + example; root validates | INV-pve-management-bootstrap | 2026-11-14 |
| Readiness pass: CPU type `host`, 10 GiB proposed; discovery re-run (VMID 100 free, no missing privileges); `make mgmt-plan` | Plan: 2 to add (image download + VM 100), 0 change, 0 destroy; saved plan SHA256 `32cc53fb…4815b` | `make mgmt-check`, `tests/mgmt-control.py` | 2026-11-14 |
| `make mgmt-apply` of that plan (operator approval) | Apply complete: 2 added, 0 changed, 0 destroyed; image download 32 s; VM 100 created in 15m10s (only warning: guest agent not yet installed). SSH key login works; Ubuntu 26.04.1, kernel 7.0.0-38, 8 vCPU with AVX2, 10 GiB, 120 GiB disk, DNS 192.168.0.20; cloud-init done (only a deprecation notice from the Proxmox-generated config). State local and git-ignored | SSH checks | 2026-11-14 |
| Re-plan after apply | No changes, infrastructure matches the configuration (refresh waits ~15 min for the guest agent until `mgmt-configure` installs it) | `make mgmt-plan` | 2026-11-14 |
| Desktop reinstall in place (operator request; first Desktop install had no SSH key because cloud-init was disabled) | Output-only apply, then seed URL update (0 added, 1 changed, 0 destroyed); ISO booted first, autoinstall 20:47→21:08, poweroff, disk boot restored. Ubuntu 26.04.1 LTS, 192.168.0.39/24, SSH key login works, password login refused, `sudo -n` ok, password status P, GDM active | `make mgmt-apply`, SSH checks | 2026-11-14 |
| Re-plan after the reinstall | No changes, infrastructure matches the configuration | `make mgmt-plan` | 2026-11-14 |

## Completion summary

Completed 2026-11-16: VM 100 runs Ubuntu Desktop 26.04.1 from the official ISO (autoinstall), the
plan is a no-op from the Mac and from the VM itself; the in-place reinstall is documented in the stack README.
