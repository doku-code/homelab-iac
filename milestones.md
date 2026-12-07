---
title: Milestones
description: 'Milestones: index of milestones/ in the homelab-iac repository'
published: true
tags:
- index
editor: markdown
---

# Milestones

> Generated from the repository: [milestones/](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/)

## Documents

| Document | Status | Summary |
|----------|--------|---------|
| [M000 — Infrastructure inventory and migration planning](/milestones/m000-inventory-and-migration-planning) | active | Accurate live inventory of hosts, guests, services, data and backups, and a migration order that avoids unnecessary downtime. |
| [M001 — Management workstation](/milestones/m001-bootstrap-pve-management) | completed | Existing infrastructure provisions and configures the management workstation VM on pve-management from IaC, and operations move to it. |
| [M002 — New Proxmox cluster (four nodes)](/milestones/m002-proxmox-compute-capacity) | completed | The new cluster doku-lab runs on pve-management, pve-core, pve-infra and the new pve-lab (.16), quorate, with its hardware and capacity inventoried. |
| [M003 — Dedicated Forgejo deployment runner](/milestones/m003-deployment-runner) | completed | A dedicated runner VM, built with OpenTofu and Ansible, executes approved infrastructure workflows from the existing Forgejo with scoped credentials. |
| [M004 — k3s bootstrap](/milestones/m004-k3s-bootstrap) | completed | The first k3s cluster (one or more VMs, embedded etcd) is provisioned with OpenTofu, configured with Ansible and reachable with kubectl. |
| [M005 — Headlamp](/milestones/m005-headlamp) | completed | Headlamp is deployed with its official Helm chart, RBAC-based authentication and network restriction, and shows nodes, workloads, storage objects, events and logs. |
| [M006 — External NVMe-backed storage](/milestones/m006-external-nvme-storage) | completed | Kubernetes provisions PVCs through CSI from an NVMe-backed storage service outside k3s; data survives pod and k3s VM replacement; the failure domain is documented. |
| [M007 — PostgreSQL platform](/milestones/m007-postgresql-platform) | completed | PostgreSQL 17 runs on three Patroni VMs outside k3s (one per Proxmox host) with automatic failover and a virtual IP; per-application databases and roles. |
| [M008 — Phase](/milestones/m008-phase) | completed | Phase runs on k3s with its supported database and storage, issues service identities, and new deployments read their secrets from it. |
| [M009 — Argo CD and Windmill](/milestones/m009-argocd-windmill) | active | Argo CD reconciles Kubernetes applications from Forgejo and Windmill runs operational workflows integrated with the repository and the runner. |
| [M010 — Rolling application migration](/milestones/m010-rolling-application-migration) | active | Applications move one at a time to k3s with their data, secrets and databases, are validated, cut over, and the old workloads retired; freed hosts join the cluster. |
| [M011 — Ceph and infrastructure expansion](/milestones/m011-ceph-and-expansion) | planned | With enough hosts and NVMe devices, Ceph (RBD, CephFS) provides distributed storage through CSI, selected PVCs migrate to it and PostgreSQL replicas spread across hosts. |
| [M012 — Backups and finalization](/milestones/m012-backups-and-finalization) | planned | Persistent data is inventoried and backed up to TrueNAS with tested, database-aware restores, and the obsolete infrastructure is retired. |
| [M013 — NetBox inventory and IPAM](/milestones/m013-netbox-inventory-and-ipam) | active | NetBox runs on k3s as the inventory and IPAM source of truth, is populated from OpenTofu outputs and read-only Proxmox discovery, and Ansible can read its inventory from it. |
| [M014 — Single sign-on with Authentik](/milestones/m014-single-sign-on-with-authentik) | active | Authentik runs on k3s and signs the operator in to the web interfaces of the platform; each new service is added to it in the same change, and every service keeps a local administrator. |
| [M015 — Recovery-critical services outside k3s](/milestones/m015-recovery-critical-services-outside-k3s) | active | Edge proxy pair, then Phase, observability, Forgejo, Authentik and Vaultwarden on their own Proxmox guests (ADR-020). |
| [M016 — Engineering orchestration and the modular platform program](/milestones/m016-engineering-orchestration-and-the-modular-platform-program) | active | One lead Claude Code session coordinates up to four delegated agents across repositories, with a durable backlog in tasks/ and a verified recovery procedure; foundation for the modular SDK initiative. |
| [M017 — Engineering infrastructure: Forgejo organizations, package publication, Renovate and Plane](/milestones/m017-engineering-infrastructure-forgejo-organizations-package-pub) | active | Program M02: organizations and repository conventions, native package publication from CI, Renovate proposing pull requests, Plane operational with API-driven task management. |
| [M018 — Automation SDK foundation](/milestones/m018-automation-sdk-foundation) | active | Program M03: independently versioned secrets and NetBox SDKs, reusable OpenTofu modules, an Ansible collection, a reusable automation runtime and a deployment engine. |
| [M019 — First operational workflow: a disposable Linux VM end to end](/milestones/m019-first-operational-workflow-a-disposable-linux-vm-end-to-end) | active | Program M04: one documented CLI (later Windmill) provisions a disposable VM with inventory-based allocation, Phase credentials, OpenTofu, Ansible, monitoring and post-deployment verification. |
| [M020 — Independent sandbox consumer](/milestones/m020-independent-sandbox-consumer) | planned | Program M05: a separate infrastructure repository consumes only published SDK artifacts, never homelab-iac internals. |
| [M021 — Incremental homelab adoption of the SDKs](/milestones/m021-incremental-homelab-adoption-of-the-sdks) | planned | Program M06: homelab-iac adopts versioned SDKs without unintended replacement, interruption or data loss. |
| [M022 — Advanced infrastructure engineering](/milestones/m022-advanced-infrastructure-engineering) | planned | Program M07: service catalog, automated dependency promotion, observability and topology, unattended installation and recovery exercises. |
| [M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](/milestones/m023-p0-storage-backup-pool-proxmox-backup-server-shared-installa) | active | backup-pool carries the PBS datastore, shared Proxmox installation media and Garage S3; data services centralized, PostgreSQL first; backups proven by restores. |
| [M024 — CI/CD performance: runner pool, runtime images, caching, workflow architecture and observability](/milestones/m024-ci-cd-performance-runner-pool-runtime-images-caching-workflo) | active | Measured CI capacity for four parallel workstreams: a general-purpose runner pool with pve-lab, trusted publication kept apart, prebuilt runtime images, caching, leaner workflows, runner observabilit… |
| [M025 — OpenProject replaces Plane: native MCP, project hierarchy and work packages as the operational backlog](/milestones/m025-openproject-replaces-plane-native-mcp-project-hierarchy-and) | active | Replace Plane with self-hosted OpenProject Community Edition on k3s: deployment, migration of every task record, native MCP for lead and workers, cutover, Plane retirement |
| [M026 — Platform accessibility and authentication: every service reachable, signed in and verified as a person uses it](/milestones/m026-platform-accessibility-and-authentication-every-service-reac) | active | Inventory, Homepage, DNS, TLS and routes, Authentik, machine credentials, request logs and synthetic checks, so that each service is usable by its human and automated consumers |
| [M027 — Engineering assurance: verified SDK adoption, shared engineering standards, documentation publication and CI performance](/milestones/m027-engineering-assurance-verified-sdk-adoption-shared-engineeri) | active | Audit what the program built against what is used; then one shared toolkit, Git documentation published to Wiki.js, meaningful releases, and measured CI performance with regression detection |
