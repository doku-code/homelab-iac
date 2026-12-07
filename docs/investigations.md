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
| [Engineering audit 2026-12: executive assessment and remediation backlog](/docs/investigations/engineering-audit-2026-12-executive-assessment-and-remediati) | current | What the four audit parts of 2026-12-07 establish, what the lead verified live, and the remediation order with its tasks |
| [Engineering audit 2026-12, part 1: repository architecture, SDK adoption and duplicate implementations](/docs/investigations/engineering-audit-2026-12-part-1-repository-architecture-sdk) | current | Inventory, six-stage adoption matrix, libraries without consumers, duplicate implementations and ownership boundaries of the DokuLab packages against homelab-iac, 2026-12-07. |
| [Engineering audit 2026-12, part 2: packaging, releases, CI/CD performance and supply chain](/docs/investigations/engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe) | current | Read-only audit of published packages, releases, CI/CD durations, workflow structure and supply chain across homelab-iac and the doku SDKs (TASK-107, findings A2). |
| [Engineering audit 2026-12, part 3: repository presentation, documentation publication and shared conventions](/docs/investigations/engineering-audit-2026-12-part-3-repository-presentation-doc) | current | READMEs, conventions, reusable tooling, documentation publication (Forgejo wiki, Wiki.js), external wiki and PR descriptions of the seven DokuLab repositories; findings A3-01 to A3-19. |
| [Engineering audit 2026-12, part 4: operational workflows, project management and obsolete integrations](/docs/investigations/engineering-audit-2026-12-part-4-operational-workflows-proje) | current | Audit part 4 (TASK-107): vertical workflow coverage, Windmill, task records as OpenProject will see them, the orchestration path, Plane and other obsolete integrations, human-facing acceptance. |
| [Legacy homelab inventory](/docs/investigations/legacy-inventory) | needs-review | Legacy hosts, guests, services and local Terraform states, with retired hosts, stale state and endpoint hazards; starting point for the M000 live inventory. |
| [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) | current | Authoritative read-only audit of the new doku-lab cluster (pve-management, pve-core, pve-infra, new pve-lab .16): membership, hardware, NVMe, network, guests, capacity, placement. |
| [Performance audit, baseline and Cilium adoption plan (2026-12-01)](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12) | current | Measured audit of hosts, Proxmox, network, storage, PostgreSQL, k3s and monitoring on 2026-12-01: findings by severity, the performance baseline to compare against, and the plan to replace Flannel wi… |
| [Plane to OpenProject: migration source inventory, field authority and manifest (2026-12-05)](/docs/investigations/plane-to-openproject-migration-source-inventory-field-author) | current | What Plane and the Git task records hold, which is authoritative per field, what the destination must reproduce, and the verified pre-migration backup |
| [pve-core outage of 2026-12-07: resilience assessment](/docs/investigations/pve-core-outage-of-2026-12-07-resilience-assessment) | current | What the platform did while one Proxmox node was down for 2 h 25 min: PostgreSQL failover, k3s memory exhaustion and control-plane restarts, missing alerts, NetBox sync, restore drill; verified obser… |
| [pve-management bootstrap — readiness and implementation plan](/docs/investigations/pve-management-bootstrap) | current | Readiness, exact API privileges, SSH/TLS/state decisions, proposed VM values and the next step for provisioning mgmt-control-01 on pve-management; nothing applied. |
| [Remote validation capacity for merge candidates and its trust model](/docs/investigations/remote-validation-capacity-for-merge-candidates-and-its-trus) | current | Can the merge gate's heavy steps run on the Forgejo runners or a dedicated guest with evidence bound to candidate, gate and tools? Options, trust, costs; recommends a guest (TASK-118) |
