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
| [Agent orchestration references: OpenAI Symphony, OpenHands V1 and ACP against our harness](/docs/investigations/agent-orchestration-references-openai-symphony-openhands-v1) | current | Symphony, OpenHands V1 and ACP compared with our worker launcher and dispatcher on the problems met in #643; build versus reuse; prioritized recommendations for review |
| [CI/CD baseline and runner topology (2026-12-04)](/docs/investigations/ci-cd-baseline-and-runner-topology-2026-12-04) | current | Measured runner topology, run durations and where a Validate run spends its time, before the M024 optimisations; the numbers TASK-082 compares against. |
| [Engineering audit 2026-12: executive assessment and remediation backlog](/docs/investigations/engineering-audit-2026-12-executive-assessment-and-remediati) | current | What the four audit parts of 2026-12-07 establish, what the lead verified live, and the remediation order with its tasks |
| [Engineering audit 2026-12, part 1: repository architecture, SDK adoption and duplicate implementations](/docs/investigations/engineering-audit-2026-12-part-1-repository-architecture-sdk) | current | Inventory, six-stage adoption matrix, libraries without consumers, duplicate implementations and ownership boundaries of the DokuLab packages against homelab-iac, 2026-12-07. |
| [Engineering audit 2026-12, part 2: packaging, releases, CI/CD performance and supply chain](/docs/investigations/engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe) | current | Read-only audit of published packages, releases, CI/CD durations, workflow structure and supply chain across homelab-iac and the doku SDKs (TASK-107, findings A2). |
| [Engineering audit 2026-12, part 3: repository presentation, documentation publication and shared conventions](/docs/investigations/engineering-audit-2026-12-part-3-repository-presentation-doc) | current | READMEs, conventions, reusable tooling, documentation publication (Forgejo wiki, Wiki.js), external wiki and PR descriptions of the seven DokuLab repositories; findings A3-01 to A3-19. |
| [Engineering audit 2026-12, part 4: operational workflows, project management and obsolete integrations](/docs/investigations/engineering-audit-2026-12-part-4-operational-workflows-proje) | current | Audit part 4 (TASK-107): vertical workflow coverage, Windmill, task records as OpenProject will see them, the orchestration path, Plane and other obsolete integrations, human-facing acceptance. |
| [Guest definitions of the live roots against headless-vm v1.2.0 and a container module](/docs/investigations/guest-definitions-of-the-live-roots-against-doku-tofu-module) | current | Gap table of every live OpenTofu root that defines a Proxmox VM or container against headless-vm v1.2.0, the inputs the modules lack, the pilot choice and the no-change plan method (WP #350). |
| [Infrastructure capacity, workload placement and agent-compute-01: assessment of 2026-12-13](/docs/investigations/infrastructure-capacity-workload-placement-and-agent-compute) | current | Read-only inventory, 120 hours of utilization, three placement scenarios, the agent VM's sizing and a migration sequence for the doku-lab cluster; nothing was changed |
| [Legacy homelab inventory](/docs/investigations/legacy-inventory) | needs-review | Legacy hosts, guests, services and local Terraform states, with retired hosts, stale state and endpoint hazards; starting point for the M000 live inventory. |
| [Local Ansible roles against the doku.infra collection](/docs/investigations/local-ansible-roles-against-the-doku-infra-collection) | current | The 25 local roles against doku.infra: generic or one service's own, and the interface requested for the first two to move. |
| [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) | current | Authoritative read-only audit of the new doku-lab cluster (pve-management, pve-core, pve-infra, new pve-lab .16): membership, hardware, NVMe, network, guests, capacity, placement. |
| [Penpot 2.20.0 deployment readiness](/docs/investigations/penpot-2-20-deployment-readiness-chart-1-17-mcp-and-data-services) | current | Penpot 2.20.0 and chart penpot-1.17.0: versions, dependencies, MCP architecture (a connected browser tab is required), chosen values for #683, one Valkey exception |
| [Performance audit, baseline and Cilium adoption plan (2026-12-01)](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12) | current | Measured audit of hosts, Proxmox, network, storage, PostgreSQL, k3s and monitoring on 2026-12-01: findings by severity, the performance baseline to compare against, and the plan to replace Flannel wi… |
| [Plane to OpenProject: migration source inventory, field authority and manifest (2026-12-05)](/docs/investigations/plane-to-openproject-migration-source-inventory-field-author) | current | What Plane and the Git task records hold, which is authoritative per field, what the destination must reproduce, and the verified pre-migration backup |
| [Pre-merge validation of integration and recovery scripts against realistic environments (lesson of #819)](/docs/investigations/pre-merge-validation-of-integration-and-recovery-scripts-aga) | current | Why #819 took eleven live runs, what each pre-merge validation option would have caught and what it costs the four boundaries; recommends a read-only survey and fixture first |
| [pve-core outage of 2026-12-07: resilience assessment](/docs/investigations/pve-core-outage-of-2026-12-07-resilience-assessment) | current | What the platform did while one Proxmox node was down for 2 h 25 min: PostgreSQL failover, k3s memory exhaustion and control-plane restarts, missing alerts, NetBox sync, restore drill; verified obser… |
| [pve-management bootstrap — readiness and implementation plan](/docs/investigations/pve-management-bootstrap) | current | Readiness, exact API privileges, SSH/TLS/state decisions, proposed VM values and the next step for provisioning mgmt-control-01 on pve-management; nothing applied. |
| [Remote validation capacity for merge candidates and its trust model](/docs/investigations/remote-validation-capacity-for-merge-candidates-and-its-trus) | current | Can the merge gate's heavy steps run on the Forgejo runners or a dedicated guest with evidence bound to candidate, gate and tools? Options, trust, costs; recommends a guest (TASK-118) |
| [Single provisioning stick: feasibility of one USB medium for discovery and the Proxmox VE installation](/docs/investigations/single-provisioning-stick-feasibility-of-one-usb-medium-for) | current | One GPT stick for discovery and the unmodified installer: the ISO in its initial RAM disk (--pxe, GRUB newc:), the answer from a partition, a one-time GRUB flag (#1234, #1236). |
| [Tooling inventory of scripts: repetition and extraction candidates (2026-12)](/docs/investigations/tooling-inventory-of-scripts-repetition-and-extraction-candi) | current | Every file in scripts/ with its callers, tests and verdict; the mechanisms written several times, measured; the smallest extraction per group, OpenProject tooling first (work package #360). |
