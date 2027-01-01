---
title: Architecture decisions
description: Every decision record, its status and what it replaced.
published: true
tags:
- guide
- current
- map
- decisions
editor: markdown
date: '2026-11-25T00:00:00.000Z'
dateCreated: '2026-11-25T00:00:00.000Z'
---

# Architecture decisions

> **ID:** GUIDE-map-decisions · **Type:** guide · **Status:** current · **Updated:** 2026-11-25 · **Source:** Homelab/homelab-iac · commit [b0b6f5879363](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/b0b6f58793638264b8ab8eb1af6a09b4920bb721/docs/hubs/architecture-decisions.md) · `docs/hubs/architecture-decisions.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/hubs/architecture-decisions.md)
>
> **Related:** [homelab-iac — project vision and overview](/docs/project-overview)

A decision record states one choice, why it was made and what it costs. A record is a snapshot: a later record
replaces it, it is not rewritten. New one: `.venv/bin/harness new decision "<title>" --summary "<one line>"`.

<!-- map:decisions:start -->
| ID | Decision | Status | Date | Notes |
|---|---|---|---|---|
| ADR-001 | [Rolling infrastructure rebuild — the old infrastructure builds the new](/docs/decisions/adr-001-rolling-infrastructure-rebuild) | accepted | 2026-11-12 |  |
| ADR-002 | [pve-management is a standalone bootstrap, orchestration and recovery host](/docs/decisions/adr-002-pve-management-standalone-host) | superseded | 2026-11-12 | replaced by ADR-010 |
| ADR-003 | [OpenTofu for new infrastructure roots; legacy Terraform roots migrate individually](/docs/decisions/adr-003-opentofu-for-new-infrastructure) | accepted | 2026-11-12 |  |
| ADR-004 | [Phase for runtime secrets, SOPS + age for bootstrap and recovery secrets](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) | accepted | 2026-11-12 |  |
| ADR-005 | [Windmill is the operations UI over a versioned service catalog](/docs/decisions/adr-005-windmill-service-catalog) | accepted | 2026-11-12 |  |
| ADR-006 | [Docker Compose first; k3s and Argo CD later, only where they add value](/docs/decisions/adr-006-compose-first-kubernetes-later) | superseded | 2026-11-12 | replaced by ADR-011 |
| ADR-007 | [Archive the legacy Codex workflow; keep live legacy IaC roots in place until migrated](/docs/decisions/adr-007-archive-legacy-workflow-keep-live-roots) | accepted | 2026-11-12 |  |
| ADR-008 | [Bootstrap runs from the operator workstation; CT301 stays validation-only](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) | accepted | 2026-11-12 |  |
| ADR-009 | [The management VM is the operator's GNOME admin workstation](/docs/decisions/adr-009-management-vm-gnome-admin-workstation) | accepted | 2026-11-14 |  |
| ADR-010 | [The new Proxmox cluster is founded on pve-management and grows with reclaimed hosts](/docs/decisions/adr-010-new-proxmox-cluster-on-pve-management) | accepted | 2026-11-14 | replaces ADR-002 |
| ADR-011 | [k3s is the application platform from the start, reconciled by Argo CD and administered with Headlamp](/docs/decisions/adr-011-k3s-first-argocd-headlamp) | accepted | 2026-11-14 | replaces ADR-006 |
| ADR-012 | [Kubernetes persistent data lives on NVMe-backed storage outside k3s; TrueNAS is the backup destination; Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) | accepted | 2026-11-14 |  |
| ADR-013 | [A central PostgreSQL platform with Patroni replication serves the applications](/docs/decisions/adr-013-central-postgresql-patroni) | accepted | 2026-11-14 |  |
| ADR-014 | [A dedicated Forgejo runner VM executes approved infrastructure workflows](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner) | accepted | 2026-11-14 |  |
| ADR-015 | [PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) | accepted | 2026-11-17 |  |
| ADR-016 | [NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f) | accepted | 2026-11-18 |  |
| ADR-017 | [Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) | accepted | 2026-11-18 |  |
| ADR-018 | [NetBox holds the physical inventory: Git says what a device is, machines report their hardware, people place it](/docs/decisions/adr-018-netbox-holds-the-physical-inventory-git-says-what-a-device-i) | accepted | 2026-11-21 |  |
| ADR-019 | [Cilium is the pod network of the k3s cluster: native routing, kube-proxy replaced, installed by the k3s role](/docs/decisions/adr-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing) | accepted | 2026-12-01 |  |
| ADR-020 | [Recovery-critical services run on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) | accepted | 2026-12-01 |  |
| ADR-021 | [Autonomous engineering program: standing authorization, approval boundaries and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) | accepted | 2026-12-04 |  |
| ADR-022 | [Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) | superseded | 2026-12-04 | replaced by ADR-030 |
| ADR-023 | [Data services: PostgreSQL first on the shared cluster, Garage for S3, centralized caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) | accepted | 2026-12-04 |  |
| ADR-024 | [Backups go to Proxmox Backup Server on TrueNAS, encrypted by the clients from the first backup; the cluster side is a declared file applied as a controlled operation](/docs/decisions/adr-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien) | accepted | 2026-12-04 |  |
| ADR-025 | [CI execution architecture: one validation label on a general-purpose runner pool, trusted publication and deployment apart](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general) | proposed | 2026-12-05 |  |
| ADR-026 | [Guests route internal names to the internal DNS servers only; the VMs outside k3s list the internal pair alone](/docs/decisions/adr-026-guests-route-internal-names-to-the-internal-dns-servers-only) | proposed | 2026-12-05 |  |
| ADR-027 | [OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio) | accepted | 2026-12-05 |  |
| ADR-028 | [Package and image publication credentials live in Phase and are used from the workstation](/docs/decisions/adr-028-package-and-image-publication-credentials-live-in-phase-and) | proposed | 2026-12-07 |  |
| ADR-029 | [Git and Forgejo hold the documentation; Wiki.js is its one portal](/docs/decisions/adr-029-git-and-forgejo-hold-the-documentation-wiki-js-is-its-one-po) | proposed | 2026-12-07 |  |
| ADR-030 | [OpenProject owns the operational backlog after the cutover; Git keeps desired state, decisions and evidence](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g) | proposed | 2026-12-07 | replaces ADR-022 |
| ADR-031 | [OpenProject coordinates independent project agents; a dispatcher finds actionable work; operator decisions are read from OpenProject](/docs/decisions/adr-031-openproject-coordinates-independent-project-agents-a-dispatc) | accepted | 2026-12-09 |  |
| ADR-032 | [Topology in Grafana: NetBox is the model, live metrics the state, Business Charts the view](/docs/decisions/adr-032-topology-in-grafana-netbox-is-the-model-live-metrics-the-sta) | proposed | 2026-12-11 |  |
| ADR-033 | [Suricata on pfSense is a passive IDS on the LAN; its EVE events go through syslog-ng over TCP to Alloy](/docs/decisions/adr-033-suricata-on-pfsense-is-a-passive-ids-on-the-lan-its-eve-event) | proposed | 2026-12-12 |  |
| ADR-034 | [Field-level ownership of physical infrastructure data](/docs/decisions/adr-034-field-level-ownership-of-physical-infrastructure-data) | accepted | 2026-12-31 |  |
| ADR-035 | [Connected provisioning: the official installer fetches its answer once from a single-use authorization on the controller](/docs/decisions/adr-035-connected-provisioning-the-official-installer-fetches-its-an) | proposed | 2026-12-31 |  |
| ADR-036 | [Bare-metal provisioning uses the official Proxmox network installer](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in) | proposed | 2027-01-01 |  |
| ADR-037 | [Physical identity and hardware inventory in NetBox](/docs/decisions/adr-037-physical-identity-and-hardware-inventory-in-netbox) | proposed | 2027-01-01 |  |
<!-- map:decisions:end -->

Which decision governs which concern: [architecture map](/docs/hubs/architecture-map), "Responsibilities".
