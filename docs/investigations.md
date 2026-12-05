---
title: Investigations
description: 'Investigations: index of docs/investigations/ in the homelab-iac repository'
published: true
tags:
- index
editor: markdown
---

# Investigations

> Generated from the repository: [docs/investigations/](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/)

## Documents

| Document | Status | Summary |
|----------|--------|---------|
| [CI/CD baseline and runner topology (2026-12-04)](/docs/investigations/ci-cd-baseline-and-runner-topology-2026-12-04) | current | Measured runner topology, run durations and where a Validate run spends its time, before the M024 optimisations; the numbers TASK-082 compares against. |
| [Legacy homelab inventory](/docs/investigations/legacy-inventory) | needs-review | Legacy hosts, guests, services and local Terraform states, with retired hosts, stale state and endpoint hazards; starting point for the M000 live inventory. |
| [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) | current | Authoritative read-only audit of the new doku-lab cluster (pve-management, pve-core, pve-infra, new pve-lab .16): membership, hardware, NVMe, network, guests, capacity, placement. |
| [Performance audit, baseline and Cilium adoption plan (2026-12-01)](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12) | current | Measured audit of hosts, Proxmox, network, storage, PostgreSQL, k3s and monitoring on 2026-12-01: findings by severity, the performance baseline to compare against, and the plan to replace Flannel wi… |
| [Plane to OpenProject: migration source inventory, field authority and manifest (2026-12-05)](/docs/investigations/plane-to-openproject-migration-source-inventory-field-author) | current | What Plane and the Git task records hold, which is authoritative per field, what the destination must reproduce, and the verified pre-migration backup |
| [pve-management bootstrap — readiness and implementation plan](/docs/investigations/pve-management-bootstrap) | current | Readiness, exact API privileges, SSH/TLS/state decisions, proposed VM values and the next step for provisioning mgmt-control-01 on pve-management; nothing applied. |
