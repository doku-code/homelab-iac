---
title: Troubleshooting
description: 'Domain: Known issues, investigations and what they found.'
published: true
tags:
- domain
editor: markdown
---

# Troubleshooting

> Known issues, investigations and what they found. Documents whose front matter names one of: `audit`, `issue`, `performance`, `type:investigation`, `type:known-issue`. [All domains](/domains)

| Document | Type | Status | Summary |
|----------|------|--------|---------|
| [CI/CD baseline and runner topology (2026-12-04)](/docs/investigations/ci-cd-baseline-and-runner-topology-2026-12-04) | investigation | current | Measured runner topology, run durations and where a Validate run spends its time, before the M024 optimisations; the numbers TASK-082 compares against. |
| [Legacy homelab inventory](/docs/investigations/legacy-inventory) | investigation | needs-review | Legacy hosts, guests, services and local Terraform states, with retired hosts, stale state and endpoint hazards; starting point for the M000 live inventory. |
| [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) | investigation | current | Authoritative read-only audit of the new doku-lab cluster (pve-management, pve-core, pve-infra, new pve-lab .16): membership, hardware, NVMe, network, guests, capacity, placement. |
| [Performance audit, baseline and Cilium adoption plan (2026-12-01)](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12) | investigation | current | Measured audit of hosts, Proxmox, network, storage, PostgreSQL, k3s and monitoring on 2026-12-01: findings by severity, the performance baseline to compare against, and the plan to replace Flannel wi… |
| [Plane to OpenProject: migration source inventory, field authority and manifest (2026-12-05)](/docs/investigations/plane-to-openproject-migration-source-inventory-field-author) | investigation | current | What Plane and the Git task records hold, which is authoritative per field, what the destination must reproduce, and the verified pre-migration backup |
| [pve-management bootstrap — readiness and implementation plan](/docs/investigations/pve-management-bootstrap) | investigation | current | Readiness, exact API privileges, SSH/TLS/state decisions, proposed VM values and the next step for provisioning mgmt-control-01 on pve-management; nothing applied. |
| [Bursts of full-size frames are lost on the way into the Intel I219 hosts](/docs/issues/bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte) | known-issue | open | pve-management's Intel I219 port loses 3-7 % of back-to-back full-size frames it receives; a new cable changed nothing (2026-12-02); next step another adapter |
