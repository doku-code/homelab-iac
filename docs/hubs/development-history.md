---
id: GUIDE-map-history
title: "Development history"
summary: "Milestones, the tasks under each and what is open now."
type: guide
status: current
importance: 4
created: 2026-11-25
updated: 2026-11-25
tags: [map, roadmap, history]
nav_order: 11
related: [DOC-project-overview, GUIDE-handoff]
related_decisions: []
source_paths: [scripts/docs-maps.py]
---

# Development history

Git is the history; milestones and tasks record why and with what evidence. Progress bars:
[dashboard](../dashboard.md). The order of the milestones as a picture: [dependency map](dependency-map.md).

## Open tasks

<!-- map:tasks:start -->
| ID | Task | Status | Milestone | Updated |
|---|---|---|---|---|
| TASK-001 | [Reset repository to the agent harness and record the rebuild direction](../../tasks/TASK-001-repository-reset-and-alignment.md) | in-progress | M000 | 2026-12-04 |
| TASK-002 | [Live read-only inventory of Proxmox hosts, guests and storage](../../tasks/TASK-002-live-proxmox-inventory.md) | planned | M000 | 2026-11-12 |
| TASK-003 | [Service dependency, network/DNS and data/backup map](../../tasks/TASK-003-service-dependency-and-data-map.md) | planned | M010 | 2026-12-04 |
| TASK-004 | [Representative PBS restore test](../../tasks/TASK-004-pbs-representative-restore.md) | planned | M012 | 2026-12-04 |
| TASK-005 | [Migration order and bootstrap credential requirements](../../tasks/TASK-005-migration-order-and-bootstrap-credentials.md) | planned | M010 | 2026-11-14 |
| TASK-006 | [Target repository layout, OpenTofu toolchain and management Make targets](../../tasks/TASK-006-target-layout-and-service-contract.md) | in-progress | M001 | 2026-12-04 |
| TASK-011 | [SOPS + age bootstrap secrets](../../tasks/TASK-011-sops-age-bootstrap-secrets.md) | planned | M012 | 2026-12-04 |
| TASK-012 | [Independent bootstrap and recovery runbook](../../tasks/TASK-012-bootstrap-and-recovery-runbook.md) | planned | M012 | 2026-12-04 |
| TASK-019 | [Phase on k3s with the shared PostgreSQL and migration from Infisical](../../tasks/TASK-019-phase-on-k3s-with-the-shared-postgresql-and-migration-from-i.md) | in-progress | M008 | 2026-12-04 |
| TASK-022 | [Edge migration: certificates, Caddy sites on Traefik, AdGuard as code](../../tasks/TASK-022-edge-migration-certificates-caddy-sites-on-traefik-adguard-a.md) | in-progress | M010 | 2026-12-04 |
| TASK-030 | [NetBox as the full inventory: real hardware, ports, cables, guests and diagram plugins](../../tasks/TASK-030-netbox-as-the-full-inventory-real-hardware-ports-cables-gues.md) | in-progress | M013 | 2026-12-04 |
| TASK-035 | [Documentation maps: hub pages generated from the repository and a wiki with a curated sidebar](../../tasks/TASK-035-documentation-maps-hub-pages-generated-from-the-repository-a.md) | in-progress | M010 | 2026-12-04 |
| TASK-036 | [Media services on pve-infra: Jellyfin, Seerr, Radarr, Sonarr and Prowlarr, one container each](../../tasks/TASK-036-media-stack-on-pve-infra-jellyfin-seerr-radarr-sonarr-prowla.md) | in-progress | M010 | 2026-12-04 |
| TASK-037 | [TrueNAS under management: metrics in Grafana, apps as code, housekeeping](../../tasks/TASK-037-truenas-under-management-metrics-in-grafana-apps-as-code-hou.md) | in-progress | M010 | 2026-12-04 |
| TASK-039 | [Charcoal Titanium: one design system for the services' interfaces](../../tasks/TASK-039-charcoal-titanium-one-design-system-for-the-services-interfa.md) | in-progress | M010 | 2026-12-04 |
| TASK-040 | [Home Assistant OS on pve-management: a dedicated VM for home automation](../../tasks/TASK-040-home-assistant-os-on-pve-management-a-dedicated-vm-for-home.md) | in-progress | M010 | 2026-12-04 |
| TASK-041 | [Cilium replaces Flannel and kube-proxy on the k3s cluster, with Hubble](../../tasks/TASK-041-cilium-replaces-flannel-and-kube-proxy-on-the-k3s-cluster-wi.md) | in-progress | M004 | 2026-12-04 |
| TASK-042 | [Edge proxy pair outside k3s: infra-edge-01 and infra-edge-02 with a shared address](../../tasks/TASK-042-edge-proxy-pair-outside-k3s-infra-edge-01-and-infra-edge-02.md) | in-progress | M015 | 2026-12-04 |
| TASK-043 | [Phase on its own VM: mgmt-secrets-01 under Docker Compose behind the edge pair](../../tasks/TASK-043-phase-on-its-own-vm-mgmt-secrets-01-under-docker-compose-beh.md) | in-progress | M015 | 2026-12-04 |
| TASK-044 | [Vaultwarden in its own container: mgmt-vault-01 behind the edge pair](../../tasks/TASK-044-vaultwarden-in-its-own-container-mgmt-vault-01-behind-the-ed.md) | in-progress | M015 | 2026-12-04 |
| TASK-045 | [Authentik on its own VM: infra-identity-01 under Docker Compose behind the edge pair](../../tasks/TASK-045-authentik-on-its-own-vm-infra-identity-01-under-docker-compo.md) | in-progress | M015 | 2026-12-04 |
| TASK-048 | [Separate Unix identity for delegated worker sessions on mgmt-control-01](../../tasks/TASK-048-separate-unix-identity-for-delegated-worker-sessions-on-mgmt.md) | in-progress | M016 | 2026-12-04 |
| TASK-049 | [Forgejo program conventions: organization CI runners, branch protection, package and bot credentials](../../tasks/TASK-049-forgejo-program-conventions-organization-ci-runners-branch-p.md) | in-progress | M017 | 2026-12-04 |
| TASK-050 | [doku-secrets-sdk v0.1.0: the secret-store client as a package](../../tasks/TASK-050-doku-secrets-sdk-v0-1-0-the-secret-store-client-as-a-package.md) | in-progress | M018 | 2026-12-04 |
| TASK-052 | [doku-netbox-sdk v0.1.0: inventory, IPAM and reconciliation as a package](../../tasks/TASK-052-doku-netbox-sdk-v0-1-0-inventory-ipam-and-reconciliation-as.md) | in-progress | M018 | 2026-12-04 |
| TASK-053 | [homelab-iac adopts doku-netbox: netbox-sync and the autosync timer use the pinned package](../../tasks/TASK-053-homelab-iac-adopts-doku-netbox-netbox-sync-and-the-autosync.md) | planned | M021 | 2026-12-04 |
| TASK-054 | [Renovate on k3s: scheduled CronJob, shared presets, explicit onboarding, pull requests only](../../tasks/TASK-054-renovate-on-k3s-scheduled-cronjob-shared-presets-explicit-on.md) | in-progress | M017 | 2026-12-04 |
| TASK-055 | [Plane Community Edition on k3s: deployment, data services, authentication and backups](../../tasks/TASK-055-plane-community-edition-on-k3s-deployment-data-services-auth.md) | in-progress | M017 | 2026-12-04 |
| TASK-056 | [Plane as the program's task interface: API integration for tasks, dependencies, boards and agent assignments](../../tasks/TASK-056-plane-as-the-program-s-task-interface-api-integration-for-ta.md) | in-progress | M017 | 2026-12-04 |
| TASK-057 | [doku-tofu-modules: the headless-vm OpenTofu module as a versioned Git-tagged module](../../tasks/TASK-057-doku-tofu-modules-the-headless-vm-opentofu-module-as-a-versi.md) | in-progress | M018 | 2026-12-04 |
| TASK-058 | [First operational workflow: provision a disposable Linux VM from one CLI](../../tasks/TASK-058-first-operational-workflow-provision-a-disposable-linux-vm-f.md) | in-progress | M019 | 2026-12-04 |
| TASK-059 | [Independent sandbox consumer repository using only published artifacts](../../tasks/TASK-059-independent-sandbox-consumer-repository-using-only-published.md) | planned | M020 | 2026-12-04 |
| TASK-060 | [Ansible collection doku.infra: generic roles as a versioned collection](../../tasks/TASK-060-ansible-collection-doku-infra-generic-roles-as-a-versioned-c.md) | in-progress | M018 | 2026-12-04 |
| TASK-061 | [doku-netbox v0.2.0: disposable leases and plan-file allocation checks](../../tasks/TASK-061-doku-netbox-v0-2-0-disposable-leases-and-plan-file-allocatio.md) | in-progress | M018 | 2026-12-04 |
| TASK-062 | [Service integration contract: Homepage, catalog and platform integration for every deployed service](../../tasks/TASK-062-service-integration-contract-homepage-catalog-and-platform-i.md) | in-progress | M017 | 2026-12-04 |
| TASK-063 | [doku-plane 0.2.0: orchestration capabilities of the Plane SDK](../../tasks/TASK-063-doku-plane-0-2-0-orchestration-capabilities-of-the-plane-sdk.md) | in-progress | M018 | 2026-12-04 |
| TASK-064 | [Enforced pre-merge validation of homelab-iac merge candidates](../../tasks/TASK-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate.md) | in-progress | M016 | 2026-12-04 |
<!-- map:tasks:end -->

## Milestones

<!-- map:milestones:start -->
| ID | Milestone | Status | After | Tasks |
|---|---|---|---|---|
| M000 | [Infrastructure inventory and migration planning](../../milestones/M000-inventory-and-migration-planning.md) | active |  | [TASK-001](../../tasks/TASK-001-repository-reset-and-alignment.md) (in-progress), [TASK-002](../../tasks/TASK-002-live-proxmox-inventory.md) (planned) |
| M001 | [Management workstation](../../milestones/M001-bootstrap-pve-management.md) | completed |  | [TASK-006](../../tasks/TASK-006-target-layout-and-service-contract.md) (in-progress), [TASK-007](../../tasks/TASK-007-pve-management-access.md) (completed), [TASK-008](../../tasks/TASK-008-proxmox-guest-module-and-management-vm.md) (completed), [TASK-009](../../tasks/TASK-009-management-vm-ansible-baseline.md) (completed), [TASK-010](../../tasks/TASK-010-state-management-and-backups.md) (completed), [TASK-028](../../tasks/TASK-028-workstation-vm-renders-on-the-host-s-graphics-adapter.md) (completed) |
| M002 | [New Proxmox cluster (four nodes)](../../milestones/M002-proxmox-compute-capacity.md) | completed | M001 | [TASK-013](../../tasks/TASK-013-reinstall-pve-core-and-form-cluster.md) (completed) |
| M003 | [Dedicated Forgejo deployment runner](../../milestones/M003-deployment-runner.md) | completed | M002 | [TASK-014](../../tasks/TASK-014-bootstrap-deployment-runner-vm.md) (completed) |
| M004 | [k3s bootstrap](../../milestones/M004-k3s-bootstrap.md) | completed | M002 | [TASK-015](../../tasks/TASK-015-k3s-cluster-on-doku-lab-first-server-on-pve-lab.md) (completed), [TASK-021](../../tasks/TASK-021-k3s-servers-on-pve-core-and-pve-lab-three-etcd-members.md) (completed), [TASK-041](../../tasks/TASK-041-cilium-replaces-flannel-and-kube-proxy-on-the-k3s-cluster-wi.md) (in-progress) |
| M005 | [Headlamp](../../milestones/M005-headlamp.md) | completed | M004 | [TASK-016](../../tasks/TASK-016-headlamp-on-k3s-with-lan-only-ingress-and-token-login.md) (completed) |
| M006 | [External NVMe-backed storage](../../milestones/M006-external-nvme-storage.md) | completed | M004 | [TASK-017](../../tasks/TASK-017-shared-nfs-storage-vm-on-pve-core-and-nvme-shared-storagecla.md) (completed) |
| M007 | [PostgreSQL platform](../../milestones/M007-postgresql-platform.md) | completed | M006 | [TASK-018](../../tasks/TASK-018-postgresql-platform-three-patroni-vms-outside-k3s-with-a-vir.md) (completed), [TASK-038](../../tasks/TASK-038-shared-postgresql-from-17-to-18-project-repository-rehearsed.md) (completed) |
| M008 | [Phase](../../milestones/M008-phase.md) | completed | M007 | [TASK-019](../../tasks/TASK-019-phase-on-k3s-with-the-shared-postgresql-and-migration-from-i.md) (in-progress) |
| M009 | [Argo CD and Windmill](../../milestones/M009-argocd-windmill.md) | active | M005, M008 | [TASK-024](../../tasks/TASK-024-argo-cd-on-k3s-and-netbox-as-its-first-application.md) (completed), [TASK-025](../../tasks/TASK-025-windmill-on-k3s-reading-its-data-from-netbox.md) (completed) |
| M010 | [Rolling application migration](../../milestones/M010-rolling-application-migration.md) | planned | M009 | [TASK-003](../../tasks/TASK-003-service-dependency-and-data-map.md) (planned), [TASK-005](../../tasks/TASK-005-migration-order-and-bootstrap-credentials.md) (planned), [TASK-020](../../tasks/TASK-020-lean-observability-prometheus-loki-grafana-and-alloy.md) (completed), [TASK-022](../../tasks/TASK-022-edge-migration-certificates-caddy-sites-on-traefik-adguard-a.md) (in-progress), [TASK-027](../../tasks/TASK-027-homepage-on-k3s-behind-authentik-rearranged-for-the-doku-lab.md) (completed), [TASK-029](../../tasks/TASK-029-wiki-js-3-on-k3s-showing-this-repository-s-documentation.md) (completed), [TASK-031](../../tasks/TASK-031-switch-port-counters-over-snmp-in-prometheus-and-grafana.md) (completed), [TASK-032](../../tasks/TASK-032-vaultwarden-on-k3s-with-its-vault-in-the-shared-postgresql.md) (completed), [TASK-033](../../tasks/TASK-033-clean-ci-runner-ci-runner-01-on-the-new-cluster-replacing-ct.md) (completed), [TASK-034](../../tasks/TASK-034-victoriametrics-replaces-prometheus-vmalert-evaluates-the-ru.md) (completed), [TASK-035](../../tasks/TASK-035-documentation-maps-hub-pages-generated-from-the-repository-a.md) (in-progress), [TASK-036](../../tasks/TASK-036-media-stack-on-pve-infra-jellyfin-seerr-radarr-sonarr-prowla.md) (in-progress), [TASK-037](../../tasks/TASK-037-truenas-under-management-metrics-in-grafana-apps-as-code-hou.md) (in-progress), [TASK-039](../../tasks/TASK-039-charcoal-titanium-one-design-system-for-the-services-interfa.md) (in-progress), [TASK-040](../../tasks/TASK-040-home-assistant-os-on-pve-management-a-dedicated-vm-for-home.md) (in-progress) |
| M011 | [Ceph and infrastructure expansion](../../milestones/M011-ceph-and-expansion.md) | planned | M010 |  |
| M012 | [Backups and finalization](../../milestones/M012-backups-and-finalization.md) | planned | M010 | [TASK-004](../../tasks/TASK-004-pbs-representative-restore.md) (planned), [TASK-011](../../tasks/TASK-011-sops-age-bootstrap-secrets.md) (planned), [TASK-012](../../tasks/TASK-012-bootstrap-and-recovery-runbook.md) (planned) |
| M013 | [NetBox inventory and IPAM](../../milestones/M013-netbox-inventory-and-ipam.md) | active | M004, M006, M007 | [TASK-023](../../tasks/TASK-023-netbox-on-k3s-initial-inventory-reconciliation-and-ansible-i.md) (completed), [TASK-025](../../tasks/TASK-025-windmill-on-k3s-reading-its-data-from-netbox.md) (completed), [TASK-030](../../tasks/TASK-030-netbox-as-the-full-inventory-real-hardware-ports-cables-gues.md) (in-progress) |
| M014 | [Single sign-on with Authentik](../../milestones/M014-single-sign-on-with-authentik.md) | active | M004, M007, M009 | [TASK-026](../../tasks/TASK-026-authentik-on-k3s-and-single-sign-on-for-argo-cd-grafana-netb.md) (completed) |
| M015 | [Recovery-critical services outside k3s](../../milestones/M015-recovery-critical-services-outside-k3s.md) | active |  | [TASK-042](../../tasks/TASK-042-edge-proxy-pair-outside-k3s-infra-edge-01-and-infra-edge-02.md) (in-progress), [TASK-043](../../tasks/TASK-043-phase-on-its-own-vm-mgmt-secrets-01-under-docker-compose-beh.md) (in-progress), [TASK-044](../../tasks/TASK-044-vaultwarden-in-its-own-container-mgmt-vault-01-behind-the-ed.md) (in-progress), [TASK-045](../../tasks/TASK-045-authentik-on-its-own-vm-infra-identity-01-under-docker-compo.md) (in-progress), [TASK-046](../../tasks/TASK-046-observability-on-its-own-vm-infra-observability-01-with-vict.md) (completed) |
| M016 | [Engineering orchestration and the modular platform program](../../milestones/M016-engineering-orchestration-and-the-modular-platform-program.md) | active |  | [TASK-047](../../tasks/TASK-047-orchestration-foundations-lead-role-worker-boundaries-progra.md) (completed), [TASK-048](../../tasks/TASK-048-separate-unix-identity-for-delegated-worker-sessions-on-mgmt.md) (in-progress), [TASK-064](../../tasks/TASK-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate.md) (in-progress) |
| M017 | [Engineering infrastructure: Forgejo organizations, package publication, Renovate and Plane](../../milestones/M017-engineering-infrastructure-forgejo-organizations-package-pub.md) | active |  | [TASK-049](../../tasks/TASK-049-forgejo-program-conventions-organization-ci-runners-branch-p.md) (in-progress), [TASK-054](../../tasks/TASK-054-renovate-on-k3s-scheduled-cronjob-shared-presets-explicit-on.md) (in-progress), [TASK-055](../../tasks/TASK-055-plane-community-edition-on-k3s-deployment-data-services-auth.md) (in-progress), [TASK-056](../../tasks/TASK-056-plane-as-the-program-s-task-interface-api-integration-for-ta.md) (in-progress), [TASK-062](../../tasks/TASK-062-service-integration-contract-homepage-catalog-and-platform-i.md) (in-progress) |
| M018 | [Automation SDK foundation](../../milestones/M018-automation-sdk-foundation.md) | active | M016 | [TASK-050](../../tasks/TASK-050-doku-secrets-sdk-v0-1-0-the-secret-store-client-as-a-package.md) (in-progress), [TASK-052](../../tasks/TASK-052-doku-netbox-sdk-v0-1-0-inventory-ipam-and-reconciliation-as.md) (in-progress), [TASK-057](../../tasks/TASK-057-doku-tofu-modules-the-headless-vm-opentofu-module-as-a-versi.md) (in-progress), [TASK-060](../../tasks/TASK-060-ansible-collection-doku-infra-generic-roles-as-a-versioned-c.md) (in-progress), [TASK-061](../../tasks/TASK-061-doku-netbox-v0-2-0-disposable-leases-and-plan-file-allocatio.md) (in-progress), [TASK-063](../../tasks/TASK-063-doku-plane-0-2-0-orchestration-capabilities-of-the-plane-sdk.md) (in-progress) |
| M019 | [First operational workflow: a disposable Linux VM end to end](../../milestones/M019-first-operational-workflow-a-disposable-linux-vm-end-to-end.md) | planned | M016 | [TASK-058](../../tasks/TASK-058-first-operational-workflow-provision-a-disposable-linux-vm-f.md) (in-progress) |
| M020 | [Independent sandbox consumer](../../milestones/M020-independent-sandbox-consumer.md) | planned | M016 | [TASK-059](../../tasks/TASK-059-independent-sandbox-consumer-repository-using-only-published.md) (planned) |
| M021 | [Incremental homelab adoption of the SDKs](../../milestones/M021-incremental-homelab-adoption-of-the-sdks.md) | planned | M016 | [TASK-051](../../tasks/TASK-051-homelab-iac-adopts-doku-secrets-scripts-secrets-py-becomes-a.md) (completed), [TASK-053](../../tasks/TASK-053-homelab-iac-adopts-doku-netbox-netbox-sync-and-the-autosync.md) (planned) |
| M022 | [Advanced infrastructure engineering](../../milestones/M022-advanced-infrastructure-engineering.md) | planned | M016 |  |
<!-- map:milestones:end -->
