---
id: GUIDE-map-decisions
title: "Architecture decisions"
summary: "Every decision record, its status and what it replaced."
type: guide
status: current
importance: 4
created: 2026-11-25
updated: 2026-11-25
tags: [map, decisions]
nav_order: 9
related: [DOC-project-overview]
related_decisions: []
source_paths: [scripts/docs-maps.py]
---

# Architecture decisions

A decision record states one choice, why it was made and what it costs. A record is a snapshot: a later record
replaces it, it is not rewritten. New one: `.venv/bin/harness new decision "<title>" --summary "<one line>"`.

<!-- map:decisions:start -->
| ID | Decision | Status | Date | Notes |
|---|---|---|---|---|
| ADR-001 | [Rolling infrastructure rebuild — the old infrastructure builds the new](../decisions/ADR-001-rolling-infrastructure-rebuild.md) | accepted | 2026-11-12 |  |
| ADR-002 | [pve-management is a standalone bootstrap, orchestration and recovery host](../decisions/ADR-002-pve-management-standalone-host.md) | superseded | 2026-11-12 | replaced by ADR-010 |
| ADR-003 | [OpenTofu for new infrastructure roots; legacy Terraform roots migrate individually](../decisions/ADR-003-opentofu-for-new-infrastructure.md) | accepted | 2026-11-12 |  |
| ADR-004 | [Phase for runtime secrets, SOPS + age for bootstrap and recovery secrets](../decisions/ADR-004-secrets-phase-runtime-sops-bootstrap.md) | accepted | 2026-11-12 |  |
| ADR-005 | [Windmill is the operations UI over a versioned service catalog](../decisions/ADR-005-windmill-service-catalog.md) | accepted | 2026-11-12 |  |
| ADR-006 | [Docker Compose first; k3s and Argo CD later, only where they add value](../decisions/ADR-006-compose-first-kubernetes-later.md) | superseded | 2026-11-12 | replaced by ADR-011 |
| ADR-007 | [Archive the legacy Codex workflow; keep live legacy IaC roots in place until migrated](../decisions/ADR-007-archive-legacy-workflow-keep-live-roots.md) | accepted | 2026-11-12 |  |
| ADR-008 | [Bootstrap runs from the operator workstation; CT301 stays validation-only](../decisions/ADR-008-workstation-bootstrap-ct301-validation-only.md) | accepted | 2026-11-12 |  |
| ADR-009 | [The management VM is the operator's GNOME admin workstation](../decisions/ADR-009-management-vm-gnome-admin-workstation.md) | accepted | 2026-11-14 |  |
| ADR-010 | [The new Proxmox cluster is founded on pve-management and grows with reclaimed hosts](../decisions/ADR-010-new-proxmox-cluster-on-pve-management.md) | accepted | 2026-11-14 | replaces ADR-002 |
| ADR-011 | [k3s is the application platform from the start, reconciled by Argo CD and administered with Headlamp](../decisions/ADR-011-k3s-first-argocd-headlamp.md) | accepted | 2026-11-14 | replaces ADR-006 |
| ADR-012 | [Kubernetes persistent data lives on NVMe-backed storage outside k3s; TrueNAS is the backup destination; Ceph later](../decisions/ADR-012-external-nvme-storage-truenas-backups.md) | accepted | 2026-11-14 |  |
| ADR-013 | [A central PostgreSQL platform with Patroni replication serves the applications](../decisions/ADR-013-central-postgresql-patroni.md) | accepted | 2026-11-14 |  |
| ADR-014 | [A dedicated Forgejo runner VM executes approved infrastructure workflows](../decisions/ADR-014-dedicated-forgejo-deployment-runner.md) | accepted | 2026-11-14 |  |
| ADR-015 | [PostgreSQL runs on three Patroni VMs outside k3s](../decisions/ADR-015-postgresql-runs-on-three-patroni-vms-outside-k3s.md) | accepted | 2026-11-17 |  |
| ADR-016 | [NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](../decisions/ADR-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f.md) | accepted | 2026-11-18 |  |
| ADR-017 | [Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](../decisions/ADR-017-authentik-is-the-single-sign-on-of-the-platform-declared-in.md) | accepted | 2026-11-18 |  |
| ADR-018 | [NetBox holds the physical inventory: Git says what a device is, machines report their hardware, people place it](../decisions/ADR-018-netbox-holds-the-physical-inventory-git-says-what-a-device-i.md) | accepted | 2026-11-21 |  |
| ADR-019 | [Cilium is the pod network of the k3s cluster: native routing, kube-proxy replaced, installed by the k3s role](../decisions/ADR-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing.md) | accepted | 2026-12-01 |  |
| ADR-020 | [Recovery-critical services run on their own guests outside k3s, behind an edge proxy pair](../decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md) | accepted | 2026-12-01 |  |
| ADR-021 | [Autonomous engineering program: standing authorization, approval boundaries and repository organizations](../decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md) | accepted | 2026-12-04 |  |
| ADR-022 | [Plane owns the work state of program tasks; Git keeps their definition (proposal)](../decisions/ADR-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d.md) | superseded | 2026-12-04 | replaced by ADR-030 |
| ADR-023 | [Data services: PostgreSQL first on the shared cluster, Garage for S3, centralized caches and brokers, explicit exceptions](../decisions/ADR-023-data-services-postgresql-first-on-the-shared-cluster-garage.md) | accepted | 2026-12-04 |  |
| ADR-024 | [Backups go to Proxmox Backup Server on TrueNAS, encrypted by the clients from the first backup; the cluster side is a declared file applied as a controlled operation](../decisions/ADR-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien.md) | accepted | 2026-12-04 |  |
| ADR-025 | [CI execution architecture: one validation label on a general-purpose runner pool, trusted publication and deployment apart](../decisions/ADR-025-ci-execution-architecture-one-validation-label-on-a-general.md) | proposed | 2026-12-05 |  |
| ADR-026 | [Guests route internal names to the internal DNS servers only; the VMs outside k3s list the internal pair alone](../decisions/ADR-026-guests-route-internal-names-to-the-internal-dns-servers-only.md) | proposed | 2026-12-05 |  |
| ADR-027 | [OpenProject Community Edition replaces Plane as the operational project-management system](../decisions/ADR-027-openproject-community-edition-replaces-plane-as-the-operatio.md) | accepted | 2026-12-05 |  |
| ADR-028 | [Package and image publication credentials live in Phase and are used from the workstation](../decisions/ADR-028-package-and-image-publication-credentials-live-in-phase-and.md) | proposed | 2026-12-07 |  |
| ADR-029 | [Git and Forgejo hold the documentation; Wiki.js is its one portal](../decisions/ADR-029-git-and-forgejo-hold-the-documentation-wiki-js-is-its-one-po.md) | proposed | 2026-12-07 |  |
| ADR-030 | [OpenProject owns the operational backlog after the cutover; Git keeps desired state, decisions and evidence](../decisions/ADR-030-openproject-owns-the-operational-backlog-after-the-cutover-g.md) | proposed | 2026-12-07 | replaces ADR-022 |
| ADR-031 | [OpenProject coordinates independent project agents; a dispatcher finds actionable work; operator decisions are read from OpenProject](../decisions/ADR-031-openproject-coordinates-independent-project-agents-a-dispatc.md) | accepted | 2026-12-09 |  |
| ADR-032 | [Topology in Grafana: NetBox is the model, live metrics the state, Business Charts the view](../decisions/ADR-032-topology-in-grafana-netbox-is-the-model-live-metrics-the-sta.md) | proposed | 2026-12-11 |  |
| ADR-033 | [Suricata on pfSense is a passive IDS on the LAN; its EVE events go through syslog-ng over TCP to Alloy](../decisions/ADR-033-suricata-on-pfsense-is-a-passive-ids-on-the-lan-its-eve-event.md) | proposed | 2026-12-12 |  |
| ADR-034 | [Field-level ownership of physical infrastructure data](../decisions/ADR-034-field-level-ownership-of-physical-infrastructure-data.md) | accepted | 2026-12-31 |  |
| ADR-035 | [Connected provisioning: the official installer fetches its answer once from a single-use authorization on the controller](../decisions/ADR-035-connected-provisioning-the-official-installer-fetches-its-an.md) | proposed | 2026-12-31 |  |
| ADR-036 | [Bare-metal provisioning uses the official Proxmox network installer](../decisions/ADR-036-bare-metal-provisioning-uses-the-official-proxmox-network-in.md) | proposed | 2027-01-01 |  |
| ADR-037 | [Physical identity and hardware inventory in NetBox](../decisions/ADR-037-physical-identity-and-hardware-inventory-in-netbox.md) | proposed | 2027-01-01 |  |
<!-- map:decisions:end -->

Which decision governs which concern: [architecture map](architecture-map.md), "Responsibilities".
