---
title: Development history
description: Milestones, the tasks under each and what is open now.
published: true
tags:
- guide
- current
- map
- roadmap
- history
editor: markdown
date: '2026-11-25T00:00:00.000Z'
dateCreated: '2026-11-25T00:00:00.000Z'
---

# Development history

> **ID:** GUIDE-map-history · **Type:** guide · **Status:** current · **Updated:** 2026-11-25 · **Source:** Homelab/homelab-iac · commit [32c6b61ff1ca](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/32c6b61ff1ca8d7e6a4cd77e55ae94cecca3daf7/docs/hubs/development-history.md) · `docs/hubs/development-history.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/hubs/development-history.md)
>
> **Related:** [homelab-iac — project vision and overview](/docs/project-overview) · [Current handoff and next steps](/docs/handoff)

Git is the history; milestones and tasks record why and with what evidence. Progress bars:
[dashboard](/docs/dashboard). The order of the milestones as a picture: [dependency map](/docs/hubs/dependency-map).

## Open tasks

<!-- map:tasks:start -->
| ID | Task | Status | Milestone | Updated |
|---|---|---|---|---|
| TASK-001 | [Reset repository to the agent harness and record the rebuild direction](/tasks/task-001-repository-reset-and-alignment) | in-progress | M000 | 2026-12-04 |
| TASK-003 | [Service dependency, network/DNS and data/backup map](/tasks/task-003-service-dependency-and-data-map) | planned | M010 | 2026-12-04 |
| TASK-004 | [Representative PBS restore test](/tasks/task-004-pbs-representative-restore) | planned | M012 | 2026-12-04 |
| TASK-005 | [Migration order and bootstrap credential requirements](/tasks/task-005-migration-order-and-bootstrap-credentials) | planned | M010 | 2026-11-14 |
| TASK-006 | [Target repository layout, OpenTofu toolchain and management Make targets](/tasks/task-006-target-layout-and-service-contract) | in-progress | M001 | 2026-12-04 |
| TASK-011 | [SOPS + age bootstrap secrets](/tasks/task-011-sops-age-bootstrap-secrets) | planned | M012 | 2026-12-04 |
| TASK-012 | [Independent bootstrap and recovery runbook](/tasks/task-012-bootstrap-and-recovery-runbook) | planned | M012 | 2026-12-04 |
| TASK-019 | [Phase on k3s with the shared PostgreSQL and migration from Infisical](/tasks/task-019-phase-on-k3s-with-the-shared-postgresql-and-migration-from-i) | blocked | M008 | 2026-12-04 |
| TASK-022 | [Edge migration: certificates, Caddy sites on Traefik, AdGuard as code](/tasks/task-022-edge-migration-certificates-caddy-sites-on-traefik-adguard-a) | in-progress | M010 | 2026-12-04 |
| TASK-030 | [NetBox as the full inventory: real hardware, ports, cables, guests and diagram plugins](/tasks/task-030-netbox-as-the-full-inventory-real-hardware-ports-cables-gues) | blocked | M013 | 2026-12-04 |
| TASK-035 | [Documentation maps: hub pages generated from the repository and a wiki with a curated sidebar](/tasks/task-035-documentation-maps-hub-pages-generated-from-the-repository-a) | in-progress | M010 | 2026-12-04 |
| TASK-036 | [Media services on pve-infra: Jellyfin, Seerr, Radarr, Sonarr and Prowlarr, one container each](/tasks/task-036-media-stack-on-pve-infra-jellyfin-seerr-radarr-sonarr-prowla) | in-progress | M010 | 2026-12-04 |
| TASK-037 | [TrueNAS under management: metrics in Grafana, apps as code, housekeeping](/tasks/task-037-truenas-under-management-metrics-in-grafana-apps-as-code-hou) | in-progress | M010 | 2026-12-04 |
| TASK-039 | [Charcoal Titanium: one design system for the services' interfaces](/tasks/task-039-charcoal-titanium-one-design-system-for-the-services-interfa) | in-progress | M010 | 2026-12-04 |
| TASK-040 | [Home Assistant OS on pve-management: a dedicated VM for home automation](/tasks/task-040-home-assistant-os-on-pve-management-a-dedicated-vm-for-home) | blocked | M010 | 2026-12-04 |
| TASK-041 | [Cilium replaces Flannel and kube-proxy on the k3s cluster, with Hubble](/tasks/task-041-cilium-replaces-flannel-and-kube-proxy-on-the-k3s-cluster-wi) | in-progress | M004 | 2026-12-04 |
| TASK-042 | [Edge proxy pair outside k3s: infra-edge-01 and infra-edge-02 with a shared address](/tasks/task-042-edge-proxy-pair-outside-k3s-infra-edge-01-and-infra-edge-02) | in-progress | M015 | 2026-12-04 |
| TASK-043 | [Phase on its own VM: mgmt-secrets-01 under Docker Compose behind the edge pair](/tasks/task-043-phase-on-its-own-vm-mgmt-secrets-01-under-docker-compose-beh) | blocked | M015 | 2026-12-04 |
| TASK-044 | [Vaultwarden in its own container: mgmt-vault-01 behind the edge pair](/tasks/task-044-vaultwarden-in-its-own-container-mgmt-vault-01-behind-the-ed) | in-progress | M015 | 2026-12-04 |
| TASK-045 | [Authentik on its own VM: infra-identity-01 under Docker Compose behind the edge pair](/tasks/task-045-authentik-on-its-own-vm-infra-identity-01-under-docker-compo) | in-progress | M015 | 2026-12-04 |
| TASK-048 | [Separate Unix identity for delegated worker sessions on mgmt-control-01](/tasks/task-048-separate-unix-identity-for-delegated-worker-sessions-on-mgmt) | in-progress | M016 | 2026-12-04 |
| TASK-049 | [Forgejo program conventions: organization CI runners, branch protection, package and bot credentials](/tasks/task-049-forgejo-program-conventions-organization-ci-runners-branch-p) | in-progress | M017 | 2026-12-04 |
| TASK-053 | [homelab-iac adopts doku-netbox: netbox-sync and the autosync timer use the pinned package](/tasks/task-053-homelab-iac-adopts-doku-netbox-netbox-sync-and-the-autosync) | in-progress | M021 | 2026-12-04 |
| TASK-054 | [Renovate on k3s: scheduled CronJob, shared presets, explicit onboarding, pull requests only](/tasks/task-054-renovate-on-k3s-scheduled-cronjob-shared-presets-explicit-on) | in-progress | M017 | 2026-12-04 |
| TASK-055 | [Plane Community Edition on k3s: deployment, data services, authentication and backups](/tasks/task-055-plane-community-edition-on-k3s-deployment-data-services-auth) | in-progress | M017 | 2026-12-04 |
| TASK-056 | [Plane as the program's task interface: API integration for tasks, dependencies, boards and agent assignments](/tasks/task-056-plane-as-the-program-s-task-interface-api-integration-for-ta) | in-progress | M017 | 2026-12-05 |
| TASK-057 | [doku-tofu-modules: the headless-vm OpenTofu module as a versioned Git-tagged module](/tasks/task-057-doku-tofu-modules-the-headless-vm-opentofu-module-as-a-versi) | in-progress | M018 | 2026-12-04 |
| TASK-059 | [Independent sandbox consumer repository using only published artifacts](/tasks/task-059-independent-sandbox-consumer-repository-using-only-published) | planned | M020 | 2026-12-04 |
| TASK-061 | [doku-netbox v0.2.0: disposable leases and plan-file allocation checks](/tasks/task-061-doku-netbox-v0-2-0-disposable-leases-and-plan-file-allocatio) | in-progress | M018 | 2026-12-04 |
| TASK-062 | [Service integration contract: Homepage, catalog and platform integration for every deployed service](/tasks/task-062-service-integration-contract-homepage-catalog-and-platform-i) | in-progress | M017 | 2026-12-04 |
| TASK-063 | [doku-plane 0.2.0: orchestration capabilities of the Plane SDK](/tasks/task-063-doku-plane-0-2-0-orchestration-capabilities-of-the-plane-sdk) | in-progress | M018 | 2026-12-04 |
| TASK-064 | [Enforced pre-merge validation of homelab-iac merge candidates](/tasks/task-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate) | in-progress | M016 | 2026-12-05 |
| TASK-066 | [Proxmox Backup Server on TrueNAS through IaC: datastore, retention, verification, Proxmox registration, restore test](/tasks/task-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten) | in-progress | M023 | 2026-12-05 |
| TASK-067 | [Shared Proxmox installation media on TrueNAS NFS: storage on every node, audit and consolidation, consumers](/tasks/task-067-shared-proxmox-installation-media-on-truenas-nfs-storage-on) | in-progress | M023 | 2026-12-05 |
| TASK-070 | [Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](/tasks/task-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha) | in-progress | M023 | 2026-12-05 |
| TASK-071 | [Object-storage consolidation: Plane's bundled MinIO and other S3 consumers move to Garage](/tasks/task-071-object-storage-consolidation-plane-s-bundled-minio-and-other) | in-progress | M023 | 2026-12-04 |
| TASK-072 | [Central Valkey for k3s applications: NetBox and Plane leave their own instances](/tasks/task-072-central-valkey-for-k3s-applications-netbox-and-plane-leave-t) | planned | M023 | 2026-12-04 |
| TASK-073 | [Forgejo's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster](/tasks/task-073-forgejo-s-database-moves-from-the-truenas-app-s-bundled-post) | planned | M023 | 2026-12-04 |
| TASK-074 | [Nextcloud's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster](/tasks/task-074-nextcloud-s-database-moves-from-the-truenas-app-s-bundled-po) | planned | M023 | 2026-12-04 |
| TASK-075 | [Retire legacy definitions of deleted data servers: Windmill Compose, tfstate and Garage roles](/tasks/task-075-retire-legacy-definitions-of-deleted-data-servers-windmill-c) | planned | M023 | 2026-12-04 |
| TASK-076 | [Per-application connection limits on the shared PostgreSQL](/tasks/task-076-per-application-connection-limits-on-the-shared-postgresql) | planned | M023 | 2026-12-04 |
| TASK-077 | [CI baseline and execution architecture: runner topology, measured bottlenecks, pool and trust-boundary decision](/tasks/task-077-ci-baseline-and-execution-architecture-runner-topology-measu) | in-progress | M024 | 2026-12-05 |
| TASK-078 | [General-purpose runner pool: ci-runner-02 on pve-lab through IaC, shared label, tuned capacity on ci-runner-01](/tasks/task-078-general-purpose-runner-pool-ci-runner-02-on-pve-lab-through) | in-progress | M024 | 2026-12-05 |
| TASK-079 | [CI runtime images and caching: prebuilt, digest-pinned tools instead of per-run installation](/tasks/task-079-ci-runtime-images-and-caching-prebuilt-digest-pinned-tools-i) | planned | M024 | 2026-12-04 |
| TASK-080 | [Workflow architecture: parallel jobs, superseded runs, merge-gate evidence reuse, reusable conventions for repositories](/tasks/task-080-workflow-architecture-parallel-jobs-superseded-runs-merge-ga) | planned | M024 | 2026-12-04 |
| TASK-081 | [Runner observability: host metrics, Forgejo Actions queue and duration metrics, dashboard and alerts](/tasks/task-081-runner-observability-host-metrics-forgejo-actions-queue-and) | planned | M024 | 2026-12-04 |
| TASK-082 | [CI throughput verification: representative concurrent workloads against the baseline](/tasks/task-082-ci-throughput-verification-representative-concurrent-workloa) | planned | M024 | 2026-12-04 |
| TASK-083 | [Disposable VM: provisioning waits 15 minutes for a guest agent that Ansible installs later](/tasks/task-083-disposable-vm-provisioning-waits-15-minutes-for-a-guest-agen) | in-progress | M019 | 2026-12-05 |
| TASK-084 | [Windmill form for the disposable VM workflow (same versioned entry point)](/tasks/task-084-windmill-form-for-the-disposable-vm-workflow-same-versioned) | planned | M019 | 2026-12-05 |
| TASK-086 | [Serial console getty restart loop on the Debian cloud-image VMs](/tasks/task-086-serial-console-getty-restart-loop-on-the-debian-cloud-image) | planned | M019 | 2026-12-05 |
| TASK-087 | [Self-contained Plane work items and the documentation ownership model (Plane, Git and Forgejo, Wiki.js)](/tasks/task-087-self-contained-plane-work-items-and-the-documentation-owners) | in-progress | M017 | 2026-12-05 |
| TASK-088 | [Wiki.js as the DokuLab documentation portal: domain navigation, provenance, several repositories, publication checks](/tasks/task-088-wiki-js-as-the-dokulab-documentation-portal-domain-navigatio) | in-progress | M017 | 2026-12-05 |
| TASK-089 | [doku-plane: description write policy (overwrite or unless-edited) and tables and task lists in the editor's form](/tasks/task-089-doku-plane-description-write-policy-overwrite-or-unless-edit) | planned | M018 | 2026-12-05 |
| TASK-090 | [helm in the CI base image and the merge gate's tools, so the chart-render checks run everywhere](/tasks/task-090-helm-in-the-ci-base-image-and-the-merge-gate-s-tools-so-the) | planned | M024 | 2026-12-05 |
| TASK-091 | [Guests keep resolving internal names: no public resolver beside the internal pair, and an alert when a guest cannot resolve one](/tasks/task-091-guests-keep-resolving-internal-names-no-public-resolver-besi) | in-progress | M015 | 2026-12-05 |
<!-- map:tasks:end -->

## Milestones

<!-- map:milestones:start -->
| ID | Milestone | Status | After | Tasks |
|---|---|---|---|---|
| M000 | [Infrastructure inventory and migration planning](/milestones/m000-inventory-and-migration-planning) | active |  | [TASK-001](/tasks/task-001-repository-reset-and-alignment) (in-progress), [TASK-002](/tasks/task-002-live-proxmox-inventory) (cancelled) |
| M001 | [Management workstation](/milestones/m001-bootstrap-pve-management) | completed |  | [TASK-006](/tasks/task-006-target-layout-and-service-contract) (in-progress), [TASK-007](/tasks/task-007-pve-management-access) (completed), [TASK-008](/tasks/task-008-proxmox-guest-module-and-management-vm) (completed), [TASK-009](/tasks/task-009-management-vm-ansible-baseline) (completed), [TASK-010](/tasks/task-010-state-management-and-backups) (completed), [TASK-028](/tasks/task-028-workstation-vm-renders-on-the-host-s-graphics-adapter) (completed) |
| M002 | [New Proxmox cluster (four nodes)](/milestones/m002-proxmox-compute-capacity) | completed | M001 | [TASK-013](/tasks/task-013-reinstall-pve-core-and-form-cluster) (completed) |
| M003 | [Dedicated Forgejo deployment runner](/milestones/m003-deployment-runner) | completed | M002 | [TASK-014](/tasks/task-014-bootstrap-deployment-runner-vm) (completed) |
| M004 | [k3s bootstrap](/milestones/m004-k3s-bootstrap) | completed | M002 | [TASK-015](/tasks/task-015-k3s-cluster-on-doku-lab-first-server-on-pve-lab) (completed), [TASK-021](/tasks/task-021-k3s-servers-on-pve-core-and-pve-lab-three-etcd-members) (completed), [TASK-041](/tasks/task-041-cilium-replaces-flannel-and-kube-proxy-on-the-k3s-cluster-wi) (in-progress) |
| M005 | [Headlamp](/milestones/m005-headlamp) | completed | M004 | [TASK-016](/tasks/task-016-headlamp-on-k3s-with-lan-only-ingress-and-token-login) (completed) |
| M006 | [External NVMe-backed storage](/milestones/m006-external-nvme-storage) | completed | M004 | [TASK-017](/tasks/task-017-shared-nfs-storage-vm-on-pve-core-and-nvme-shared-storagecla) (completed) |
| M007 | [PostgreSQL platform](/milestones/m007-postgresql-platform) | completed | M006 | [TASK-018](/tasks/task-018-postgresql-platform-three-patroni-vms-outside-k3s-with-a-vir) (completed), [TASK-038](/tasks/task-038-shared-postgresql-from-17-to-18-project-repository-rehearsed) (completed) |
| M008 | [Phase](/milestones/m008-phase) | completed | M007 | [TASK-019](/tasks/task-019-phase-on-k3s-with-the-shared-postgresql-and-migration-from-i) (blocked) |
| M009 | [Argo CD and Windmill](/milestones/m009-argocd-windmill) | active | M005, M008 | [TASK-024](/tasks/task-024-argo-cd-on-k3s-and-netbox-as-its-first-application) (completed), [TASK-025](/tasks/task-025-windmill-on-k3s-reading-its-data-from-netbox) (completed) |
| M010 | [Rolling application migration](/milestones/m010-rolling-application-migration) | active | M009 | [TASK-003](/tasks/task-003-service-dependency-and-data-map) (planned), [TASK-005](/tasks/task-005-migration-order-and-bootstrap-credentials) (planned), [TASK-020](/tasks/task-020-lean-observability-prometheus-loki-grafana-and-alloy) (completed), [TASK-022](/tasks/task-022-edge-migration-certificates-caddy-sites-on-traefik-adguard-a) (in-progress), [TASK-027](/tasks/task-027-homepage-on-k3s-behind-authentik-rearranged-for-the-doku-lab) (completed), [TASK-029](/tasks/task-029-wiki-js-3-on-k3s-showing-this-repository-s-documentation) (completed), [TASK-031](/tasks/task-031-switch-port-counters-over-snmp-in-prometheus-and-grafana) (completed), [TASK-032](/tasks/task-032-vaultwarden-on-k3s-with-its-vault-in-the-shared-postgresql) (completed), [TASK-033](/tasks/task-033-clean-ci-runner-ci-runner-01-on-the-new-cluster-replacing-ct) (completed), [TASK-034](/tasks/task-034-victoriametrics-replaces-prometheus-vmalert-evaluates-the-ru) (completed), [TASK-035](/tasks/task-035-documentation-maps-hub-pages-generated-from-the-repository-a) (in-progress), [TASK-036](/tasks/task-036-media-stack-on-pve-infra-jellyfin-seerr-radarr-sonarr-prowla) (in-progress), [TASK-037](/tasks/task-037-truenas-under-management-metrics-in-grafana-apps-as-code-hou) (in-progress), [TASK-039](/tasks/task-039-charcoal-titanium-one-design-system-for-the-services-interfa) (in-progress), [TASK-040](/tasks/task-040-home-assistant-os-on-pve-management-a-dedicated-vm-for-home) (blocked) |
| M011 | [Ceph and infrastructure expansion](/milestones/m011-ceph-and-expansion) | planned | M010 |  |
| M012 | [Backups and finalization](/milestones/m012-backups-and-finalization) | planned | M010 | [TASK-004](/tasks/task-004-pbs-representative-restore) (planned), [TASK-011](/tasks/task-011-sops-age-bootstrap-secrets) (planned), [TASK-012](/tasks/task-012-bootstrap-and-recovery-runbook) (planned) |
| M013 | [NetBox inventory and IPAM](/milestones/m013-netbox-inventory-and-ipam) | active | M004, M006, M007 | [TASK-023](/tasks/task-023-netbox-on-k3s-initial-inventory-reconciliation-and-ansible-i) (completed), [TASK-025](/tasks/task-025-windmill-on-k3s-reading-its-data-from-netbox) (completed), [TASK-030](/tasks/task-030-netbox-as-the-full-inventory-real-hardware-ports-cables-gues) (blocked) |
| M014 | [Single sign-on with Authentik](/milestones/m014-single-sign-on-with-authentik) | active | M004, M007, M009 | [TASK-026](/tasks/task-026-authentik-on-k3s-and-single-sign-on-for-argo-cd-grafana-netb) (completed) |
| M015 | [Recovery-critical services outside k3s](/milestones/m015-recovery-critical-services-outside-k3s) | active |  | [TASK-042](/tasks/task-042-edge-proxy-pair-outside-k3s-infra-edge-01-and-infra-edge-02) (in-progress), [TASK-043](/tasks/task-043-phase-on-its-own-vm-mgmt-secrets-01-under-docker-compose-beh) (blocked), [TASK-044](/tasks/task-044-vaultwarden-in-its-own-container-mgmt-vault-01-behind-the-ed) (in-progress), [TASK-045](/tasks/task-045-authentik-on-its-own-vm-infra-identity-01-under-docker-compo) (in-progress), [TASK-046](/tasks/task-046-observability-on-its-own-vm-infra-observability-01-with-vict) (completed) |
| M016 | [Engineering orchestration and the modular platform program](/milestones/m016-engineering-orchestration-and-the-modular-platform-program) | active |  | [TASK-047](/tasks/task-047-orchestration-foundations-lead-role-worker-boundaries-progra) (completed), [TASK-048](/tasks/task-048-separate-unix-identity-for-delegated-worker-sessions-on-mgmt) (in-progress), [TASK-064](/tasks/task-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate) (in-progress) |
| M017 | [Engineering infrastructure: Forgejo organizations, package publication, Renovate and Plane](/milestones/m017-engineering-infrastructure-forgejo-organizations-package-pub) | active |  | [TASK-049](/tasks/task-049-forgejo-program-conventions-organization-ci-runners-branch-p) (in-progress), [TASK-054](/tasks/task-054-renovate-on-k3s-scheduled-cronjob-shared-presets-explicit-on) (in-progress), [TASK-055](/tasks/task-055-plane-community-edition-on-k3s-deployment-data-services-auth) (in-progress), [TASK-056](/tasks/task-056-plane-as-the-program-s-task-interface-api-integration-for-ta) (in-progress), [TASK-062](/tasks/task-062-service-integration-contract-homepage-catalog-and-platform-i) (in-progress) |
| M018 | [Automation SDK foundation](/milestones/m018-automation-sdk-foundation) | active | M016 | [TASK-050](/tasks/task-050-doku-secrets-sdk-v0-1-0-the-secret-store-client-as-a-package) (completed), [TASK-052](/tasks/task-052-doku-netbox-sdk-v0-1-0-inventory-ipam-and-reconciliation-as) (cancelled), [TASK-057](/tasks/task-057-doku-tofu-modules-the-headless-vm-opentofu-module-as-a-versi) (in-progress), [TASK-060](/tasks/task-060-ansible-collection-doku-infra-generic-roles-as-a-versioned-c) (completed), [TASK-061](/tasks/task-061-doku-netbox-v0-2-0-disposable-leases-and-plan-file-allocatio) (in-progress), [TASK-063](/tasks/task-063-doku-plane-0-2-0-orchestration-capabilities-of-the-plane-sdk) (in-progress) |
| M019 | [First operational workflow: a disposable Linux VM end to end](/milestones/m019-first-operational-workflow-a-disposable-linux-vm-end-to-end) | active | M016 | [TASK-058](/tasks/task-058-first-operational-workflow-provision-a-disposable-linux-vm-f) (completed) |
| M020 | [Independent sandbox consumer](/milestones/m020-independent-sandbox-consumer) | planned | M016 | [TASK-059](/tasks/task-059-independent-sandbox-consumer-repository-using-only-published) (planned) |
| M021 | [Incremental homelab adoption of the SDKs](/milestones/m021-incremental-homelab-adoption-of-the-sdks) | planned | M016 | [TASK-051](/tasks/task-051-homelab-iac-adopts-doku-secrets-scripts-secrets-py-becomes-a) (completed), [TASK-053](/tasks/task-053-homelab-iac-adopts-doku-netbox-netbox-sync-and-the-autosync) (in-progress) |
| M022 | [Advanced infrastructure engineering](/milestones/m022-advanced-infrastructure-engineering) | planned | M016 |  |
| M023 | [P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](/milestones/m023-p0-storage-backup-pool-proxmox-backup-server-shared-installa) | active |  | [TASK-065](/tasks/task-065-storage-foundation-on-backup-pool-datasets-zvols-and-quotas) (completed), [TASK-066](/tasks/task-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten) (in-progress), [TASK-067](/tasks/task-067-shared-proxmox-installation-media-on-truenas-nfs-storage-on) (in-progress), [TASK-068](/tasks/task-068-garage-on-truenas-s3-doku-lab-net-scoped-buckets-and-keys-co) (completed), [TASK-069](/tasks/task-069-data-service-audit-and-the-postgresql-first-contract-invento) (completed), [TASK-070](/tasks/task-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha) (in-progress), [TASK-071](/tasks/task-071-object-storage-consolidation-plane-s-bundled-minio-and-other) (in-progress) |
| M024 | [CI/CD performance: runner pool, runtime images, caching, workflow architecture and observability](/milestones/m024-ci-cd-performance-runner-pool-runtime-images-caching-workflo) | active |  |  |
<!-- map:milestones:end -->
