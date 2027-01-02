---
id: INDEX-knowledge-map
title: Knowledge map
type: index
status: generated
generated: true
generator: harness docs index
tags: [index]
---

# Knowledge map

Generated navigation index. Do not edit; regenerate with `harness docs index`.
Documents are the source of truth; this map only lists them.

How to use: find the row that matches your task (by type, tag, component or ID), open only that document, then follow its `related*` links. Use `harness docs search <terms>` for anything not visible here.

## Milestones

| ID | Status | Priority | Title | Tasks | Summary |
|----|--------|----------|-------|-------|---------|
| M000 | active | critical | [Infrastructure inventory and migration planning](../milestones/M000-inventory-and-migration-planning.md) | cancelled: 1, completed: 1 | Accurate live inventory of hosts, guests, services, data and backups, and a migration order that avoids unnecessary downtime. |
| M009 | active | medium | [Argo CD and Windmill](../milestones/M009-argocd-windmill.md) | completed: 2 | Argo CD reconciles Kubernetes applications from Forgejo and Windmill runs operational workflows integrated with the repository and the runner. |
| M010 | active | high | [Rolling application migration](../milestones/M010-rolling-application-migration.md) | blocked: 4, cancelled: 1, completed: 9, planned: 1 | Applications move one at a time to k3s with their data, secrets and databases, are validated, cut over, and the old workloads retired; freed hosts join the cluster. |
| M013 | active | medium | [NetBox inventory and IPAM](../milestones/M013-netbox-inventory-and-ipam.md) | blocked: 1, completed: 1 | NetBox runs on k3s as the inventory and IPAM source of truth, is populated from OpenTofu outputs and read-only Proxmox discovery, and Ansible can read its inventory from it. |
| M014 | active | medium | [Single sign-on with Authentik](../milestones/M014-single-sign-on-with-authentik.md) | completed: 1 | Authentik runs on k3s and signs the operator in to the web interfaces of the platform; each new service is added to it in the same change, and every service keeps a local administrator. |
| M015 | active | high | [Recovery-critical services outside k3s](../milestones/M015-recovery-critical-services-outside-k3s.md) | blocked: 2, completed: 2, in-progress: 2 | Edge proxy pair, then Phase, observability, Forgejo, Authentik and Vaultwarden on their own Proxmox guests (ADR-020). |
| M016 | active | high | [Engineering orchestration and the modular platform program](../milestones/M016-engineering-orchestration-and-the-modular-platform-program.md) | completed: 4, in-progress: 1 | One lead Claude Code session coordinates up to four delegated agents across repositories, with a durable backlog in tasks/ and a verified recovery procedure; foundation for the modular SDK initiative. |
| M017 | active | high | [Engineering infrastructure: Forgejo organizations, package publication, Renovate and Plane](../milestones/M017-engineering-infrastructure-forgejo-organizations-package-pub.md) | cancelled: 3, completed: 1, in-progress: 6 | Program M02: organizations and repository conventions, native package publication from CI, Renovate proposing pull requests, Plane operational with API-driven task management. |
| M018 | active | high | [Automation SDK foundation](../milestones/M018-automation-sdk-foundation.md) | cancelled: 3, completed: 3, in-progress: 1 | Program M03: independently versioned secrets and NetBox SDKs, reusable OpenTofu modules, an Ansible collection, a reusable automation runtime and a deployment engine. |
| M019 | active | high | [First operational workflow: a disposable Linux VM end to end](../milestones/M019-first-operational-workflow-a-disposable-linux-vm-end-to-end.md) | completed: 1, in-progress: 1, planned: 2 | Program M04: one documented CLI (later Windmill) provisions a disposable VM with inventory-based allocation, Phase credentials, OpenTofu, Ansible, monitoring and post-deployment verification. |
| M023 | active | critical | [P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](../milestones/M023-p0-storage-backup-pool-proxmox-backup-server-shared-installa.md) | blocked: 2, cancelled: 1, completed: 3, in-progress: 4, planned: 5 | backup-pool carries the PBS datastore, shared Proxmox installation media and Garage S3; data services centralized, PostgreSQL first; backups proven by restores. |
| M024 | active | high | [CI/CD performance: runner pool, runtime images, caching, workflow architecture and observability](../milestones/M024-ci-cd-performance-runner-pool-runtime-images-caching-workflo.md) | blocked: 1, completed: 2, in-progress: 6, planned: 4 | Measured CI capacity for four parallel workstreams: a general-purpose runner pool with pve-lab, trusted publication kept apart, prebuilt runtime images, caching, leaner workflows, runner observability. |
| M025 | active | high | [OpenProject replaces Plane: native MCP, project hierarchy and work packages as the operational backlog](../milestones/M025-openproject-replaces-plane-native-mcp-project-hierarchy-and.md) | in-progress: 8 | Replace Plane with self-hosted OpenProject Community Edition on k3s: deployment, migration of every task record, native MCP for lead and workers, cutover, Plane retirement |
| M026 | active | high | [Platform accessibility and authentication: every service reachable, signed in and verified as a person uses it](../milestones/M026-platform-accessibility-and-authentication-every-service-reac.md) | in-progress: 8 | Inventory, Homepage, DNS, TLS and routes, Authentik, machine credentials, request logs and synthetic checks, so that each service is usable by its human and automated consumers |
| M027 | active | high | [Engineering assurance: verified SDK adoption, shared engineering standards, documentation publication and CI performance](../milestones/M027-engineering-assurance-verified-sdk-adoption-shared-engineeri.md) | completed: 2, in-progress: 12 | Audit what the program built against what is used; then one shared toolkit, Git documentation published to Wiki.js, meaningful releases, and measured CI performance with regression detection |
| M011 | planned | medium | [Ceph and infrastructure expansion](../milestones/M011-ceph-and-expansion.md) | none | With enough hosts and NVMe devices, Ceph (RBD, CephFS) provides distributed storage through CSI, selected PVCs migrate to it and PostgreSQL replicas spread across hosts. |
| M012 | planned | medium | [Backups and finalization](../milestones/M012-backups-and-finalization.md) | planned: 3 | Persistent data is inventoried and backed up to TrueNAS with tested, database-aware restores, and the obsolete infrastructure is retired. |
| M020 | planned | high | [Independent sandbox consumer](../milestones/M020-independent-sandbox-consumer.md) | planned: 1 | Program M05: a separate infrastructure repository consumes only published SDK artifacts, never homelab-iac internals. |
| M021 | planned | high | [Incremental homelab adoption of the SDKs](../milestones/M021-incremental-homelab-adoption-of-the-sdks.md) | completed: 2 | Program M06: homelab-iac adopts versioned SDKs without unintended replacement, interruption or data loss. |
| M022 | planned | high | [Advanced infrastructure engineering](../milestones/M022-advanced-infrastructure-engineering.md) | none | Program M07: service catalog, automated dependency promotion, observability and topology, unattended installation and recovery exercises. |
| M001 | completed | critical | [Management workstation](../milestones/M001-bootstrap-pve-management.md) | completed: 6 | Existing infrastructure provisions and configures the management workstation VM on pve-management from IaC, and operations move to it. |
| M002 | completed | critical | [New Proxmox cluster (four nodes)](../milestones/M002-proxmox-compute-capacity.md) | completed: 1 | The new cluster doku-lab runs on pve-management, pve-core, pve-infra and the new pve-lab (.16), quorate, with its hardware and capacity inventoried. |
| M003 | completed | high | [Dedicated Forgejo deployment runner](../milestones/M003-deployment-runner.md) | completed: 1 | A dedicated runner VM, built with OpenTofu and Ansible, executes approved infrastructure workflows from the existing Forgejo with scoped credentials. |
| M004 | completed | high | [k3s bootstrap](../milestones/M004-k3s-bootstrap.md) | completed: 2, in-progress: 1 | The first k3s cluster (one or more VMs, embedded etcd) is provisioned with OpenTofu, configured with Ansible and reachable with kubectl. |
| M005 | completed | high | [Headlamp](../milestones/M005-headlamp.md) | completed: 1 | Headlamp is deployed with its official Helm chart, RBAC-based authentication and network restriction, and shows nodes, workloads, storage objects, events and logs. |
| M006 | completed | high | [External NVMe-backed storage](../milestones/M006-external-nvme-storage.md) | completed: 1 | Kubernetes provisions PVCs through CSI from an NVMe-backed storage service outside k3s; data survives pod and k3s VM replacement; the failure domain is documented. |
| M007 | completed | high | [PostgreSQL platform](../milestones/M007-postgresql-platform.md) | completed: 2 | PostgreSQL 17 runs on three Patroni VMs outside k3s (one per Proxmox host) with automatic failover and a virtual IP; per-application databases and roles. |
| M008 | completed | high | [Phase](../milestones/M008-phase.md) | blocked: 1 | Phase runs on k3s with its supported database and storage, issues service identities, and new deployments read their secrets from it. |

## Tasks

| ID | Status | Priority | Milestone | Title | Summary |
|----|--------|----------|-----------|-------|---------|
| TASK-041 | in-progress | high | M004 | [Cilium replaces Flannel and kube-proxy on the k3s cluster, with Hubble](../tasks/TASK-041-cilium-replaces-flannel-and-kube-proxy-on-the-k3s-cluster-wi.md) | In-place conversion of the three k3s servers to Cilium 1.20.5 after a rehearsal; Hubble for flow visibility |
| TASK-042 | in-progress | high | M015 | [Edge proxy pair outside k3s: infra-edge-01 and infra-edge-02 with a shared address](../tasks/TASK-042-edge-proxy-pair-outside-k3s-infra-edge-01-and-infra-edge-02.md) | Two unprivileged containers running Traefik behind a keepalived address front every name whose backend is outside k3s (ADR-020). |
| TASK-049 | in-progress | critical | M017 | [Forgejo program conventions: organization CI runners, branch protection, package and bot credentials](../tasks/TASK-049-forgejo-program-conventions-organization-ci-runners-branch-p.md) | CI runners for the new organizations, protected main with required checks, package publish and read credentials, the Renovate bot account. |
| TASK-054 | in-progress | high | M017 | [Renovate on k3s: scheduled CronJob, shared presets, explicit onboarding, pull requests only](../tasks/TASK-054-renovate-on-k3s-scheduled-cronjob-shared-presets-explicit-on.md) | Renovate as a k3s CronJob (Forbid) from homelab-iac, bot token from Phase, presets in doku-platform/renovate-config, explicit onboarding, PRs only. |
| TASK-061 | in-progress | high | M018 | [doku-netbox v0.2.0: disposable leases and plan-file allocation checks](../tasks/TASK-061-doku-netbox-v0-2-0-disposable-leases-and-plan-file-allocatio.md) | lease acquire|release|list by status changes only (never deletes), reconcile ignores released disposable records, allocation-check from a plan JSON anywhere. |
| TASK-064 | in-progress | medium | M016 | [Enforced pre-merge validation of homelab-iac merge candidates](../tasks/TASK-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate.md) | One lead integration command runs the complete Validate suite on the exact merge candidate and refuses to merge or push on any failure; a pre-push hook enforces it for main. |
| TASK-066 | in-progress | critical | M023 | [Proxmox Backup Server on TrueNAS through IaC: datastore, retention, verification, Proxmox registration, restore test](../tasks/TASK-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten.md) | A PBS VM on TrueNAS from code, its datastore on a backup-pool zvol, schedules and retention for every recovery-critical guest, registered on the cluster, proven by a real restore. |
| TASK-067 | in-progress | high | M023 | [Shared Proxmox installation media on TrueNAS NFS: storage on every node, audit and consolidation, consumers](../tasks/TASK-067-shared-proxmox-installation-media-on-truenas-nfs-storage-on.md) | One NFS dataset on backup-pool holds ISOs, templates, import images and snippets for every Proxmox node; existing copies audited and consolidated; provisioning consumes it. |
| TASK-070 | in-progress | high | M023 | [Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](../tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md) | Native, application-consistent backups of the critical services into Garage or PBS, each with a verified restore, an independent recovery path for keys, and the shared failure domain documented. |
| TASK-077 | in-progress | high | M024 | [CI baseline and execution architecture: runner topology, measured bottlenecks, pool and trust-boundary decision](../tasks/TASK-077-ci-baseline-and-execution-architecture-runner-topology-measu.md) | The verified runner topology and a measured baseline of queue and execution times across repositories, and the ADR for the general-purpose pool, the trusted publication path and the capacity policy. |
| TASK-083 | in-progress | medium | M019 | [Disposable VM: provisioning waits 15 minutes for a guest agent that Ansible installs later](../tasks/TASK-083-disposable-vm-provisioning-waits-15-minutes-for-a-guest-agen.md) | OpenTofu waits the provider's full agent timeout because the image has no qemu-guest-agent; make the wait configurable in the published module (or ship the agent in the image) so a small VM is ready in minutes. |
| TASK-088 | in-progress | medium | M017 | [Wiki.js as the DokuLab documentation portal: domain navigation, provenance, several repositories, publication checks](../tasks/TASK-088-wiki-js-as-the-dokulab-documentation-portal-domain-navigatio.md) | The one-way publication to Wiki.js gains a portal home, domain pages, provenance, SDK repositories, freshness alerts and a backup requirement |
| TASK-090 | in-progress | medium | M024 | [helm in the CI base image and the merge gate's tools, so the chart-render checks run everywhere](../tasks/TASK-090-helm-in-the-ci-base-image-and-the-merge-gate-s-tools-so-the.md) | The chart-render checks of the Plane, Wiki.js and observability tests print SKIPPED or fail outside the workstation because neither the CI base image nor the gate's verified tools carry helm; add it pinned by version and checksum and make those cases required. |
| TASK-091 | in-progress | high | M015 | [Guests keep resolving internal names: no public resolver beside the internal pair, and an alert when a guest cannot resolve one](../tasks/TASK-091-guests-keep-resolving-internal-names-no-public-resolver-besi.md) | systemd-resolved on a guest moved to the public fallback resolver in its list and stayed there, so internal names failed and eight services were reported down for two hours; remove the trap from the roots and make the condition visible. |
| TASK-092 | in-progress | critical | M025 | [OpenProject on k3s through Argo CD: external PostgreSQL, Garage attachments, Phase, edge route and the platform integrations](../tasks/TASK-092-openproject-on-k3s-through-argo-cd-external-postgresql-garag.md) | OpenProject Community Edition pinned and deployed by the official chart with the shared PostgreSQL, a Garage bucket, Phase credentials, DNS/TLS/route, Homepage, monitoring, NetBox, Renovate and backup |
| TASK-093 | in-progress | high | M025 | [Migration source inventory, manifest and a verified pre-migration backup of Plane](../tasks/TASK-093-migration-source-inventory-manifest-and-a-verified-pre-migra.md) | What Plane and Git hold today, which is authoritative per field, the migration manifest, and a recoverable backup of Plane's database, uploads and configuration |
| TASK-094 | in-progress | high | M025 | [OpenProject engineering structure as code: project hierarchy, types, statuses, workflows, roles, custom fields, saved queries and boards](../tasks/TASK-094-openproject-engineering-structure-as-code-project-hierarchy.md) | The Program Management parent with a project per participating repository, the engineering state model, worker and lead roles, saved queries and boards, applied idempotently through API v3 |
| TASK-095 | in-progress | high | M025 | [Migration tooling: task records, relations, comments and attachments into OpenProject with a durable identity mapping](../tasks/TASK-095-migration-tooling-task-records-relations-comments-and-attach.md) | Idempotent, resumable, dry-run-first migration of the 64 program tasks and the historical records into self-contained work packages with stable TASK identifiers, verified against the manifest |
| TASK-096 | in-progress | high | M025 | [Native OpenProject MCP for the lead and the workers: identities, permissions, the restricted worker path and durable messages](../tasks/TASK-096-native-openproject-mcp-for-the-lead-and-the-workers-identiti.md) | The MCP endpoint verified and configured for Claude Code, separate lead, worker and read-only identities with negative-access tests, and the acknowledgement and reconciliation mechanism adapted |
| TASK-097 | in-progress | high | M025 | [Cutover to OpenProject as the one operational backlog, lead scheduling through it, and the live acceptance scenario](../tasks/TASK-097-cutover-to-openproject-as-the-one-operational-backlog-lead-s.md) | Ownership contracts updated, freeze and final reconciliation, the orchestration provider switched, Plane writes disabled, and the fifteen-step collaborative scenario demonstrated live |
| TASK-098 | in-progress | medium | M025 | [Plane retirement: disable its sync and broker, supersede Plane-only tasks, keep it recoverable, and the decommissioning proposal](../tasks/TASK-098-plane-retirement-disable-its-sync-and-broker-supersede-plane.md) | Plane stopped but recoverable for the rollback period, its Plane-only tasks superseded with explicit relations, and the resources eligible for removal proposed to the operator |
| TASK-099 | in-progress | high | M026 | [Platform service inventory and remediation matrix: every deployed service against Homepage, DNS, routes, Authentik, NetBox and monitoring](../tasks/TASK-099-platform-service-inventory-and-remediation-matrix-every-depl.md) | A live, classified inventory of every service and a remediation matrix of what a person or a machine consumer cannot use, with evidence per finding |
| TASK-100 | in-progress | high | M026 | [Homepage audit and corrections: every card a usable destination (Hubble, Garage, Plane as legacy, OpenProject) and a test that keeps it so](../tasks/TASK-100-homepage-audit-and-corrections-every-card-a-usable-destinati.md) | Each card verified from the operator network and corrected; cards for machine-only services open a dashboard or a guide; a check fails for a card whose destination has no page |
| TASK-101 | in-progress | high | M026 | [Garage for people: the native administration interface at garage.doku-lab.net and an S3 object browser at storage.doku-lab.net behind Authentik](../tasks/TASK-101-garage-for-people-the-native-administration-interface-at-gar.md) | Garage 2.6.0's own web interface routed LAN-only behind Authentik, StorageUI evaluated against Garage and deployed on k3s if it passes, read-only keys for backup buckets, S3 endpoint unchanged |
| TASK-102 | in-progress | high | M026 | [Authentik integration audit and remediation: applications, providers, outposts and flows against deployed services, Forgejo sign-in, documented exceptions](../tasks/TASK-102-authentik-integration-audit-and-remediation-applications-pro.md) | Authentik's inventory reconciled with reality, Forgejo's authentication verified without breaking Git, API, registry, runners or Renovate, and every exception stated with its reason |
| TASK-103 | in-progress | high | M026 | [Request and authentication logs: access logs of Traefik and the edge pair with redaction, Authentik and outpost logs in Loki, an accessibility dashboard](../tasks/TASK-103-request-and-authentication-logs-access-logs-of-traefik-and-t.md) | A failed click can be traced from the edge to the application in Grafana: status, upstream, redirect and authentication errors, with no token, cookie or secret collected |
| TASK-104 | in-progress | high | M026 | [Automated accessibility verification: synthetic checks of every user-facing URL (DNS, TLS, expected response or login redirect) with alerts and an overview](../tasks/TASK-104-automated-accessibility-verification-synthetic-checks-of-eve.md) | Probes that tell an expected login redirect from a failure, certificate expiry, redirect loops and latency per service, alerts without noise, and one overview of the platform |
| TASK-106 | in-progress | high | M023 | [pve-core: unexplained freeze of 2026-12-06 and the corosync retransmissions since 2026-12-01](../tasks/TASK-106-pve-core-unexplained-freeze-of-2026-12-06-and-the-corosync-r.md) | Find why pve-core froze with power on, decide on a watchdog, and explain about 27,000 corosync retransmit lines per day on that node only |
| TASK-108 | in-progress | high | M027 | [Engineering quality contract: ownership of documentation and tasks, SDK maturity lifecycle, recurring assurance](../tasks/TASK-108-engineering-quality-contract-ownership-of-documentation-and.md) | One ADR and the project instructions state who owns what (Git, Wiki.js, OpenProject), the six maturity stages of a package, the release, README and PR standards, and the review cadence |
| TASK-109 | in-progress | high | M027 | [SDK consumer adoption: homelab-iac uses the published packages, duplicate implementations reconciled and retired](../tasks/TASK-109-sdk-consumer-adoption-homelab-iac-uses-the-published-package.md) | Each reusable package runs as a published artifact in an operational path of its consumer; local copies are reconciled into the library and retired or justified, with a check against reappearance |
| TASK-110 | in-progress | high | M027 | [Shared engineering toolkit: repository archetypes, document templates, release notes and pull request conventions, versioned and adopted](../tasks/TASK-110-shared-engineering-toolkit-repository-archetypes-document-te.md) | The smallest versioned toolkit that initializes and checks repositories, renders templates and assembles release notes, adopted by homelab-iac and the SDK repositories |
| TASK-111 | in-progress | high | M027 | [Documentation publication to Wiki.js from every repository and the Forgejo external wiki links](../tasks/TASK-111-documentation-publication-to-wiki-js-from-every-repository-a.md) | One-way publication of Git documentation into owned Wiki.js namespaces with provenance, dry run and freshness checks, navigation by topic, and each repository's Wiki tab pointing at its section |
| TASK-112 | in-progress | high | M027 | [CI performance reporting, history in VictoriaMetrics and regression detection across the repositories](../tasks/TASK-112-ci-performance-reporting-history-in-victoriametrics-and-regr.md) | Workflows and the merge gate write a summary and a structured report with stage durations, a collector feeds the existing monitoring, regressions against a rolling baseline raise a warning |
| TASK-113 | in-progress | critical | M027 | [Publication trust and supply chain: SDK releases on a trusted runner, CI image rebuilt and pinned by digest, safe install instructions, wiki readers not administrators](../tasks/TASK-113-publication-trust-and-supply-chain-sdk-releases-on-a-trusted.md) | Audit 2026-12 security findings: publishing credentials leave the shared validation runner, the CI image is rebuilt by its workflow and pinned by digest, READMEs stop inviting dependency confusion |
| TASK-114 | in-progress | high | M027 | [Records pass before the OpenProject migration: registry, superseded work, statuses against evidence, dependencies](../tasks/TASK-114-records-pass-before-the-openproject-migration-registry-super.md) | The program registry states what exists, superseded and Plane-only records are marked, completed records match their evidence, and checks keep it so, before the real migration plan |
| TASK-115 | in-progress | high | M027 | [k3s capacity for the loss of one node (N-1): assessment, VM memory, requests and reserved memory](../tasks/TASK-115-k3s-capacity-for-the-loss-of-one-node-n-1-assessment-vm-memo.md) | Assess the three k3s servers and their hosts, set an N-1 memory target, then apply VM memory, kubelet reserved memory, requests and priorities one member at a time. |
| TASK-116 | in-progress | high | M027 | [Alerts for what the pve-core outage showed: OOM, etcd leader, control plane, stuck pods, N-1 capacity](../tasks/TASK-116-alerts-for-what-the-pve-core-outage-showed-oom-etcd-leader-c.md) | Rules and collection for node NotReady, API and etcd, memory pressure and OOM kills, stuck workloads, N-1 capacity and blind in-cluster sources; delivery verified through Discord. |
| TASK-117 | in-progress | high | M027 | [doku-netbox: observed, not observed, confirmed absent; homelab-iac consumes the release](../tasks/TASK-117-doku-netbox-observed-not-observed-confirmed-absent-homelab-i.md) | The reconciliation never overwrites or retires what an unavailable provider could not describe; fix in doku-netbox-sdk with regression tests, release, then remove the interim filter in homelab-iac. |
| TASK-118 | in-progress | high | M024 | [Merge-gate execution budget on the workstation, redundant validation and remote validation capacity](../tasks/TASK-118-merge-gate-execution-budget-on-the-workstation-redundant-val.md) | The gate and the workers' local runs get an enforced CPU and memory budget, the gate's stacked parallelism and repeated work are audited and removed without weakening a check, heavy validation moves to runner capacity with evidence bound to the candidate, and the gate report gains CPU time, process peak and repeated work |
| TASK-119 | in-progress | high | M024 | [Merge gate without public registries at run time: provider and module mirror on the workstation](../tasks/TASK-119-merge-gate-without-public-registries-at-run-time-provider-an.md) | The gate's OpenTofu and Terraform inits fetch providers and a module from public registries on every run; a local, checksum-verified mirror removes that dependency |
| TASK-122 | in-progress | medium | M024 | [Orphan terraform-provider processes after interrupted validation and test runs](../tasks/TASK-122-orphan-terraform-provider-processes-after-interrupted-valida.md) | Interrupted runs leave terraform-provider-* processes: a signal reaches only the direct child; tests and Make checks run OpenTofu in their own process group |
| TASK-123 | in-progress | high | M027 | [netbox-equivalence: the golden file no longer reproduces, the test runs nowhere](../tasks/TASK-123-netbox-equivalence-the-golden-file-no-longer-reproduces-the.md) | The golden file is not reproduced (the old script reads today's inventory) and the test runs nowhere; bind it to its inputs, run it in Validate, use it for TASK-117 |
| TASK-126 | in-progress | high | M025 | [Plane retirement: card removed, then the full decommissioning and the SDK's archival after the verified cutover](../tasks/TASK-126-plane-retirement-card-removed-then-the-full-decommissioning.md) | The operator retires Plane (2026-12-08): Homepage card removed at once; after TASK-097 an inventory of what Plane alone owns, a verified encrypted recovery archive, removal through IaC and GitOps, and doku-plane-sdk archived |
| TASK-128 | in-progress | high | M017 | [Wiki.js 3.5.0 to the current release through Renovate: the lifecycle's first end-to-end proof](../tasks/TASK-128-wiki-js-3-5-0-to-the-current-release-through-renovate-the-li.md) | Renovate sees chart 3.5.0 to 3.8.1 but holds it under 'Pending Status Checks', and values.yaml pins image.tag without a repository so the image would stay behind: fix the declaration, let Renovate open the PR, review, merge, reconcile, verify live |
| TASK-129 | in-progress | medium | M026 | [Wiki.js in the Charcoal Titanium theme through its supported theme configuration](../tasks/TASK-129-wiki-js-in-the-dokulab-charcoal-titanium-theme-through-its-s.md) | The wiki's theme as data: Wiki.js theme settings from the shared tokens and a small content-variable stylesheet, set by wiki-admin.py with plan, apply and read-back. |
| TASK-130 | in-progress | high | M017 | [Renovate in operation: audit of runs and limits, dependency coverage inventory, custom managers and the risk-based policy](../tasks/TASK-130-renovate-in-operation-audit-of-runs-and-limits-dependency-co.md) | The dashboard issue shows 18 updates awaiting schedule, 16 pending status checks, 4 open PRs and one failed lookup: read why, resume normal processing, inventory every deployed component against what Renovate extracts, close the gaps with native or narrow custom managers |
| TASK-131 | in-progress | medium | M017 | [Software lifecycle visibility: live, desired and upstream versions on one Grafana dashboard, with proportionate alerts](../tasks/TASK-131-software-lifecycle-visibility-live-desired-and-upstream-vers.md) | No place shows deployed version against Git against upstream: bounded-cardinality metrics from the service inventory and Renovate's own report, a Grafana dashboard that keeps the six states apart, alerts for failed or suspended Renovate and persistent drift |
| TASK-132 | in-progress | medium | M027 | [Operating-system patch management: inventory of how guests, Proxmox, PBS and TrueNAS are updated, with maintenance windows](../tasks/TASK-132-operating-system-patch-management-inventory-of-how-guests-pr.md) | Renovate does not patch operating systems: record the mechanism, last patch date and reboot need per class of host from Ansible and native tools, and show it beside the software lifecycle without artificial Renovate declarations |
| TASK-133 | in-progress | medium | M026 | [Homepage reconciled with the service inventory: no retired service, no installation placeholder, native widgets where they exist](../tasks/TASK-133-homepage-reconciled-with-the-service-inventory-no-retired-se.md) | After Plane's card and the PBS card: every card checked against what is deployed (destination, name, icon, widget, state, authentication, link), OpenProject accurate, Garage administration, object browser and Hubble continued |
| TASK-134 | in-progress | medium | M024 | [Validation coverage guard: every test file is run by the validation or listed as an exception](../tasks/TASK-134-validation-coverage-guard-every-test-file-is-run-by-the-vali.md) | Twelve test files ran in no workflow; a guard test fails when a test file is neither run by validate.yml nor excused with a reason. Review round 1 refused the first branch; a fix round is assigned. |
| TASK-019 | blocked | high | M008 | [Phase on k3s with the shared PostgreSQL and migration from Infisical](../tasks/TASK-019-phase-on-k3s-with-the-shared-postgresql-and-migration-from-i.md) | Phase Console v2.79.0 runs on k3s with its database on the shared PostgreSQL; scripts/secrets.py selects the store, migrates and verifies; cutover waits for the operator's Phase account. |
| TASK-030 | blocked | medium | M013 | [NetBox as the full inventory: real hardware, ports, cables, guests and diagram plugins](../tasks/TASK-030-netbox-as-the-full-inventory-real-hardware-ports-cables-gues.md) | NetBox holds named hardware models, ports, hardware facts, the cables the switch announces and what every guest is, draws diagrams through plugins, and the roots check their plans against it. |
| TASK-035 | blocked | medium | M010 | [Documentation maps: hub pages generated from the repository and a wiki with a curated sidebar](../tasks/TASK-035-documentation-maps-hub-pages-generated-from-the-repository-a.md) | docs/hubs holds one map per question, with tables and diagrams generated from the repository's own files; the Forgejo wiki opens on docs/home.md and lists the maps in its sidebar. |
| TASK-036 | blocked | medium | M010 | [Media services on pve-infra: Jellyfin, Seerr, Radarr, Sonarr and Prowlarr, one container each](../tasks/TASK-036-media-stack-on-pve-infra-jellyfin-seerr-radarr-sonarr-prowla.md) | One unprivileged container per media service on pve-infra, the NAS's qBittorrent as download client; shared PostgreSQL, NAS read-only, a test area. |
| TASK-039 | blocked | medium | M010 | [Charcoal Titanium: one design system for the services' interfaces](../tasks/TASK-039-charcoal-titanium-one-design-system-for-the-services-interfa.md) | Shared design tokens, a static preview, and theme adapters for the services that support safe appearance customization; Homepage first. |
| TASK-040 | blocked | medium | M010 | [Home Assistant OS on pve-management: a dedicated VM for home automation](../tasks/TASK-040-home-assistant-os-on-pve-management-a-dedicated-vm-for-home.md) | home-assistant-01 (VM 390, 192.168.0.91) from the pinned HAOS image, OpenTofu root, DNS name, Homepage, monitoring, NetBox |
| TASK-043 | blocked | high | M015 | [Phase on its own VM: mgmt-secrets-01 under Docker Compose behind the edge pair](../tasks/TASK-043-phase-on-its-own-vm-mgmt-secrets-01-under-docker-compose-beh.md) | The secret store leaves k3s: same release, keys and database on a VM, served by the edge proxy pair, so it is up while the cluster is repaired (ADR-020). |
| TASK-044 | blocked | medium | M015 | [Vaultwarden in its own container: mgmt-vault-01 behind the edge pair](../tasks/TASK-044-vaultwarden-in-its-own-container-mgmt-vault-01-behind-the-ed.md) | The password manager leaves k3s: the pinned image under Podman in an unprivileged container, vault still in the shared PostgreSQL, served by the edge proxy pair (ADR-020). |
| TASK-078 | blocked | high | M024 | [General-purpose runner pool: ci-runner-02 on pve-lab through IaC, shared label, tuned capacity on ci-runner-01](../tasks/TASK-078-general-purpose-runner-pool-ci-runner-02-on-pve-lab-through.md) | A second CI runner VM on pve-lab from the published modules and collection, one shared validation label across organizations and repositories, capacity and memory of the existing runner set from measurements. |
| TASK-105 | blocked | high | M023 | [Hardware maintenance of 2026-12-06: Proxmox boot disks, guest storage per node, TrueNAS fast-pool and boot disk](../tasks/TASK-105-hardware-maintenance-of-2026-12-06-proxmox-boot-disks-guest.md) | pve-core and pve-compute boot from 256 GB NVMe disks and keep guests on core-vms and lab-vms; TrueNAS runs its apps and Garage from fast-pool and boots from the Intel SSD; repository reconciled |
| TASK-127 | blocked | high | M023 | [Proxmox Backup Server on the dashboard: the native widget with a read-only identity, and backup monitoring with alerts](../tasks/TASK-127-proxmox-backup-server-on-the-dashboard-the-native-widget-wit.md) | The PBS card still says 'being installed' and shows nothing: state of TASK-066 read live, Homepage's proxmoxbackupserver widget with an audit-only token from Phase, freshness and failure alerts from PBS's own API and exporters |
| TASK-003 | planned | high | M010 | [Service dependency, network/DNS and data/backup map](../tasks/TASK-003-service-dependency-and-data-map.md) | Map every service's dependencies (DNS, proxy, auth, secrets, storage), its persistent data and its backup coverage. |
| TASK-004 | planned | medium | M012 | [Representative PBS restore test](../tasks/TASK-004-pbs-representative-restore.md) | Restore one representative guest backup from PBS to an isolated, disposable target and verify it boots and holds its data. |
| TASK-011 | planned | medium | M012 | [SOPS + age bootstrap secrets](../tasks/TASK-011-sops-age-bootstrap-secrets.md) | Introduce .sops.yaml, an encrypted secrets/bootstrap/ file for the Proxmox token and SSH material, and decryption in Ansible/OpenTofu workflows. |
| TASK-012 | planned | medium | M012 | [Independent bootstrap and recovery runbook](../tasks/TASK-012-bootstrap-and-recovery-runbook.md) | Write and exercise the runbook that rebuilds the management VM from a clean workstation. |
| TASK-059 | planned | medium | M020 | [Independent sandbox consumer repository using only published artifacts](../tasks/TASK-059-independent-sandbox-consumer-repository-using-only-published.md) | doku-platform/dokulab-sandbox provisions and configures disposable resources with pinned SDK packages and module tags, without importing homelab-iac. |
| TASK-072 | planned | low | M023 | [Central Valkey for k3s applications: NetBox and Plane leave their own instances](../tasks/TASK-072-central-valkey-for-k3s-applications-netbox-and-plane-leave-t.md) | One Valkey in k3s with an ACL user per application; NetBox's queue and cache and Plane's cache move to it, or a recorded incompatibility keeps an application instance. |
| TASK-073 | planned | medium | M023 | [Forgejo's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster](../tasks/TASK-073-forgejo-s-database-moves-from-the-truenas-app-s-bundled-post.md) | Dump, restore into database forgejo on doku-pg, switch, verify, rollback kept; done with or before Forgejo's move to its own guest (ADR-020). |
| TASK-074 | planned | medium | M023 | [Nextcloud's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster](../tasks/TASK-074-nextcloud-s-database-moves-from-the-truenas-app-s-bundled-po.md) | Nextcloud described as a TrueNAS app file, its PostgreSQL moved to doku-pg with a verified rollback; its bundled Redis assessed. |
| TASK-075 | planned | low | M023 | [Retire legacy definitions of deleted data servers: Windmill Compose, tfstate and Garage roles](../tasks/TASK-075-retire-legacy-definitions-of-deleted-data-servers-windmill-c.md) | services/windmill/compose.yml (CT210), ansible/roles/tfstate (CT300) and ansible/roles/garage (CT209) describe deleted guests; remove them with their CI steps and tests once nothing reads them. |
| TASK-076 | planned | low | M023 | [Per-application connection limits on the shared PostgreSQL](../tasks/TASK-076-per-application-connection-limits-on-the-shared-postgresql.md) | postgresql-apps.yml gains a connection limit per role (ALTER ROLE ... CONNECTION LIMIT), sized from observed use, so that one application cannot exhaust max_connections for the others. |
| TASK-079 | planned | high | M024 | [CI runtime images and caching: prebuilt, digest-pinned tools instead of per-run installation](../tasks/TASK-079-ci-runtime-images-and-caching-prebuilt-digest-pinned-tools-i.md) | Versioned CI runtime images with the controller Python, OpenTofu, Terraform, Ansible, gitleaks and the validation dependencies, built reproducibly and scanned, consumed by digest; dependency caches where Forgejo supports them. |
| TASK-080 | planned | medium | M024 | [Workflow architecture: parallel jobs, superseded runs, merge-gate evidence reuse, reusable conventions for repositories](../tasks/TASK-080-workflow-architecture-parallel-jobs-superseded-runs-merge-ga.md) | Validate split into independent jobs, superseded validation runs cancelled where safe, the merge gate's result reused for the identical commit, and one reusable CI contract for the SDK repositories. |
| TASK-081 | planned | medium | M024 | [Runner observability: host metrics, Forgejo Actions queue and duration metrics, dashboard and alerts](../tasks/TASK-081-runner-observability-host-metrics-forgejo-actions-queue-and.md) | Runner hosts in monitoring, a small read-only collector for Forgejo Actions runs and runners, a Grafana dashboard, alerts for offline runners, sustained queueing and repeated failures, a Homepage entry. |
| TASK-082 | planned | medium | M024 | [CI throughput verification: representative concurrent workloads against the baseline](../tasks/TASK-082-ci-throughput-verification-representative-concurrent-workloa.md) | Real workflows from several repositories run concurrently after the changes; capacity, queueing and durations compared with the baseline; trusted paths shown intact. |
| TASK-084 | planned | medium | M019 | [Windmill form for the disposable VM workflow (same versioned entry point)](../tasks/TASK-084-windmill-form-for-the-disposable-vm-workflow-same-versioned.md) | A Windmill form and flow that call scripts/disposable-vm.py up/down/list with the published SDK versions; Windmill stays an interface, never the engine or a recovery dependency (ADR-005). |
| TASK-086 | planned | low | M019 | [Serial console getty restart loop on the Debian cloud-image VMs](../tasks/TASK-086-serial-console-getty-restart-loop-on-the-debian-cloud-image.md) | serial-getty@ttyS0 restarts every 10 s on VMs without a serial device (kernel console=ttyS0): give the VMs a serial device through the module or mask the unit in the baseline role, fleet-wide |
| TASK-001 | completed | critical | M000 | [Reset repository to the agent harness and record the rebuild direction](../tasks/TASK-001-repository-reset-and-alignment.md) | Install the agent harness, archive the legacy Codex workflow, and document vision, architecture, decisions and roadmap. |
| TASK-006 | completed | critical | M001 | [Target repository layout, OpenTofu toolchain and management Make targets](../tasks/TASK-006-target-layout-and-service-contract.md) | Keep the terraform/ tree, pin OpenTofu 1.13.9 for new roots, add guarded mgmt-* Make targets and offline CI validation (make mgmt-check). |
| TASK-007 | completed | critical | M001 | [Scoped Proxmox API token and SSH access for pve-management](../tasks/TASK-007-pve-management-access.md) | Define and verify the dedicated automation identity, role and token on pve-management, and SSH access for Ansible. |
| TASK-008 | completed | critical | M001 | [Reusable OpenTofu guest module and management VM root](../tasks/TASK-008-proxmox-guest-module-and-management-vm.md) | Write modules/opentofu/proxmox-guest (bpg/proxmox, cloud-init) and the stacks/management root that creates the Ubuntu management VM. |
| TASK-009 | completed | high | M001 | [Ansible baseline for the management VM (toolchain and runner)](../tasks/TASK-009-management-vm-ansible-baseline.md) | Configure the management VM with Ansible: SSH hardening, guest agent, OpenTofu, Ansible environment, SOPS/age. No runner in M001 (ADR-008). |
| TASK-010 | completed | critical | M001 | [OpenTofu state: one local authority, handed over to the workstation](../tasks/TASK-010-state-management-and-backups.md) | Keep new-root state local on the single operator workstation, move it from the Mac to mgmt-control-01, and never let an empty state recreate existing guests. |
| TASK-013 | completed | critical | M002 | [Reinstall pve-core and form the new Proxmox cluster](../tasks/TASK-013-reinstall-pve-core-and-form-cluster.md) | Confirm the emptied pve-core holds nothing to keep, inventory its NVMe, reinstall Proxmox VE, create the cluster on pve-management and join pve-core with an explicit two-node quorum plan. |
| TASK-014 | completed | high | M003 | [Bootstrap deployment runner VM on pve-core](../tasks/TASK-014-bootstrap-deployment-runner-vm.md) | Runner VM deploy-runner-01 (VMID 302, .32) on pve-core via headless-vm, deploy_runner role, main-only wrapper, approval-gated dispatch workflow and a disposable proof root (ADR-014). |
| TASK-015 | completed | high | M004 | [k3s cluster on doku-lab: first server on pve-lab](../tasks/TASK-015-k3s-cluster-on-doku-lab-first-server-on-pve-lab.md) | terraform/stacks/k3s VMs (for_each, rebuildable), k3s role with embedded etcd, token in Infisical /k3s, host keys pinned out-of-band, workstation kubeconfig (ADR-011). |
| TASK-016 | completed | high | M005 | [Headlamp on k3s with LAN-only ingress and token login](../tasks/TASK-016-headlamp-on-k3s-with-lan-only-ingress-and-token-login.md) | Official chart 0.46.0, no cluster rights for the app, admin ServiceAccount token in Infisical dev:/headlamp, HTTPS ingress limited to 192.168.0.0/24. |
| TASK-017 | completed | high | M006 | [Shared NFS storage VM on pve-core and nvme-shared StorageClass](../tasks/TASK-017-shared-nfs-storage-vm-on-pve-core-and-nvme-shared-storagecla.md) | storage-01 (VM 350, .50, 300 GiB data disk) exports NFSv4 to the k3s nodes only; csi-driver-nfs 4.13.6 with a Retain class for user data; app data stays on local-path. |
| TASK-018 | completed | high | M007 | [PostgreSQL platform: three Patroni VMs outside k3s with a virtual IP](../tasks/TASK-018-postgresql-platform-three-patroni-vms-outside-k3s-with-a-vir.md) | Three Debian 13 VMs (pg-01..03 on pve-core, pve-lab, pve-infra) run PostgreSQL 17 under Patroni with etcd and a virtual IP; per-application databases and roles. |
| TASK-020 | completed | medium | M010 | [Lean observability: Prometheus, Loki, Grafana and Alloy](../tasks/TASK-020-lean-observability-prometheus-loki-grafana-and-alloy.md) | Prometheus, Loki and Grafana on k3s; Alloy collects a small allow-list of metrics and logs from the cluster and from every VM; Grafana state on the shared PostgreSQL. |
| TASK-021 | completed | medium | M004 | [k3s servers on pve-core and pve-lab: three etcd members](../tasks/TASK-021-k3s-servers-on-pve-core-and-pve-lab-three-etcd-members.md) | k3s-server-02 on pve-core and k3s-server-03 on pve-lab join the embedded etcd; Traefik runs on every node so ingress survives a reschedule. |
| TASK-022 | completed | high | M010 | [Edge migration: certificates, Caddy sites on Traefik, AdGuard as code](../tasks/TASK-022-edge-migration-certificates-caddy-sites-on-traefik-adguard-a.md) | Let's Encrypt wildcard on Traefik, the active Caddy sites as Traefik routes, then AdGuard rebuilt from code and the names moved from Caddy to the cluster. |
| TASK-023 | completed | medium | M013 | [NetBox on k3s, initial inventory, reconciliation and Ansible inventory](../tasks/TASK-023-netbox-on-k3s-initial-inventory-reconciliation-and-ansible-i.md) | Deploy NetBox with the official chart on the shared PostgreSQL, populate it from the OpenTofu outputs and read-only Proxmox discovery, and let Ansible read its inventory from it. |
| TASK-024 | completed | medium | M009 | [Argo CD on k3s and every service of the cluster under it](../tasks/TASK-024-argo-cd-on-k3s-and-netbox-as-its-first-application.md) | Install Argo CD, restrict it to this repository and named namespaces, and move every service of the cluster under it without a restart. |
| TASK-025 | completed | medium | M009 | [Windmill on k3s reading its data from NetBox](../tasks/TASK-025-windmill-on-k3s-reading-its-data-from-netbox.md) | Deploy Windmill under Argo CD on the shared PostgreSQL, bootstrap it without default credentials, and publish scripts from Git that read roles, ranges and free addresses from NetBox. |
| TASK-026 | completed | medium | M014 | [Authentik on k3s and single sign-on for Argo CD, Grafana, NetBox and Windmill](../tasks/TASK-026-authentik-on-k3s-and-single-sign-on-for-argo-cd-grafana-netb.md) | Authentik 2026.8.5 under Argo CD on the shared PostgreSQL; applications and groups as blueprints; OIDC sign-in wired for Argo CD, Grafana, NetBox and Windmill with local administrators kept. |
| TASK-027 | completed | medium | M010 | [Homepage on k3s behind Authentik, rearranged for the doku-lab cluster, with a new widget data API](../tasks/TASK-027-homepage-on-k3s-behind-authentik-rearranged-for-the-doku-lab.md) | The dashboard moved from legacy CT201 to k3s under Argo CD, behind Authentik forward authentication, with cards for the new platform and a widget API fed by Proxmox, Prometheus and HTTP checks. |
| TASK-028 | completed | medium | M001 | [Workstation VM renders on the host's graphics adapter](../tasks/TASK-028-workstation-vm-renders-on-the-host-s-graphics-adapter.md) | VM 100 gets the Intel UHD 630 of pve-management through a resource mapping, all twelve host threads and Proxmox protection; cold start with automatic rollback. |
| TASK-029 | completed | medium | M010 | [Wiki.js 3 on k3s showing this repository's documentation](../tasks/TASK-029-wiki-js-3-on-k3s-showing-this-repository-s-documentation.md) | Wiki.js 3.5 on k3s under Argo CD with the shared PostgreSQL and Authentik sign-in; its pages are generated from this repository and pulled by the wiki's Git storage. |
| TASK-031 | completed | medium | M010 | [Switch port counters over SNMP in Prometheus and Grafana](../tasks/TASK-031-switch-port-counters-over-snmp-in-prometheus-and-grafana.md) | Alloy reads the QNAP switch's interface table over SNMPv3 every 15 seconds and pushes it to Prometheus; dashboard and four alerts; sign-in from the secret store. |
| TASK-032 | completed | medium | M010 | [Vaultwarden on k3s with its vault in the shared PostgreSQL](../tasks/TASK-032-vaultwarden-on-k3s-with-its-vault-in-the-shared-postgresql.md) | Vaultwarden moves from the container on the old host to k3s; its SQLite vault is copied into the shared PostgreSQL; same name, same account. |
| TASK-033 | completed | medium | M010 | [Clean CI runner ci-runner-01 on the new cluster, replacing CT301](../tasks/TASK-033-clean-ci-runner-ci-runner-01-on-the-new-cluster-replacing-ct.md) | One validation runner VM built by OpenTofu and Ansible serves every repository; the hand-grown CT301 on the old host is retired |
| TASK-034 | completed | medium | M010 | [VictoriaMetrics replaces Prometheus; vmalert evaluates the rules](../tasks/TASK-034-victoriametrics-replaces-prometheus-vmalert-evaluates-the-ru.md) | VictoriaMetrics single node stores the metrics Alloy pushes, vmalert evaluates the alert rules, kube-state-metrics is its own chart; Prometheus is retired |
| TASK-037 | completed | medium | M010 | [TrueNAS under management: metrics in Grafana, apps as code, housekeeping](../tasks/TASK-037-truenas-under-management-metrics-in-grafana-apps-as-code-hou.md) | The NAS's metrics and alerts in the monitoring stack, its apps described in the repository with a plan-before-apply path, and the leftovers of the old environment cleaned up |
| TASK-038 | completed | high | M007 | [Shared PostgreSQL from 17 to 18: project repository, rehearsed upgrade playbook, cluster upgraded](../tasks/TASK-038-shared-postgresql-from-17-to-18-project-repository-rehearsed.md) | PostgreSQL 18.7 from apt.postgresql.org on the three Patroni members; make postgresql-upgrade rehearsed on a disposable cluster, then run; the 17 data kept as the way back. |
| TASK-045 | completed | high | M015 | [Authentik on its own VM: infra-identity-01 under Docker Compose behind the edge pair](../tasks/TASK-045-authentik-on-its-own-vm-infra-identity-01-under-docker-compo.md) | Single sign-on leaves k3s: same release, keys, database and blueprints on a VM, served by the edge proxy pair; the cluster keeps a Service that names the VM for forward authentication (ADR-020). |
| TASK-046 | completed | high | M015 | [Observability on its own VM: infra-observability-01 with VictoriaMetrics, vmalert, Alertmanager, Loki and Grafana](../tasks/TASK-046-observability-on-its-own-vm-infra-observability-01-with-vict.md) | Metrics, logs, alerts and dashboards leave k3s for a VM behind the edge pair; the cluster keeps only its collectors (ADR-020). |
| TASK-047 | completed | high | M016 | [Orchestration foundations: lead role, worker boundaries, program backlog fields and session recovery](../tasks/TASK-047-orchestration-foundations-lead-role-worker-boundaries-progra.md) | Verified Claude Code multi-agent mechanics, worker permission profile, the program block on tasks, a board script and the orchestration guide; first read-only assessment round. |
| TASK-048 | completed | high | M016 | [Separate Unix identity for delegated worker sessions on mgmt-control-01](../tasks/TASK-048-separate-unix-identity-for-delegated-worker-sessions-on-mgmt.md) | Worker sessions run as a user without the operator's SSH keys, kubeconfig, Phase/Infisical login, Forgejo credentials or .local; managed by the mgmt_control role. |
| TASK-050 | completed | high | M018 | [doku-secrets-sdk v0.1.0: the secret-store client as a package](../tasks/TASK-050-doku-secrets-sdk-v0-1-0-the-secret-store-client-as-a-package.md) | scripts/secrets.py becomes the doku-secrets Python package with a CLI, offline tests, PR CI and a tag release to the doku-automation PyPI registry. |
| TASK-051 | completed | high | M021 | [homelab-iac adopts doku-secrets: scripts/secrets.py becomes a thin consumer of the pinned package](../tasks/TASK-051-homelab-iac-adopts-doku-secrets-scripts-secrets-py-becomes-a.md) | homelab-iac installs doku-secrets at an exact version from the private registry and keeps its command line and Make targets working unchanged. |
| TASK-053 | completed | medium | M021 | [homelab-iac adopts doku-netbox: netbox-sync and the autosync timer use the pinned package](../tasks/TASK-053-homelab-iac-adopts-doku-netbox-netbox-sync-and-the-autosync.md) | homelab-iac pins doku-netbox and keeps make netbox-* targets and netbox-autosync.timer working with identical plans. |
| TASK-057 | completed | medium | M018 | [doku-tofu-modules: the headless-vm OpenTofu module as a versioned Git-tagged module](../tasks/TASK-057-doku-tofu-modules-the-headless-vm-opentofu-module-as-a-versi.md) | Move terraform/modules/headless-vm into doku-automation/doku-tofu-modules with tests and a v1.0.0 tag; homelab-iac stacks consume it by tag with a no-change plan. |
| TASK-058 | completed | high | M019 | [First operational workflow: provision a disposable Linux VM from one CLI](../tasks/TASK-058-first-operational-workflow-provision-a-disposable-linux-vm-f.md) | One command: NetBox allocation, Phase credentials, OpenTofu, Ansible, monitoring and verification of a disposable VM, then teardown. |
| TASK-060 | completed | medium | M018 | [Ansible collection doku.infra: generic roles as a versioned collection](../tasks/TASK-060-ansible-collection-doku-infra-generic-roles-as-a-versioned-c.md) | Generic roles move to the doku.infra collection with environment values out of defaults, tests and a release. |
| TASK-062 | completed | medium | M017 | [Service integration contract: Homepage, catalog and platform integration for every deployed service](../tasks/TASK-062-service-integration-contract-homepage-catalog-and-platform-i.md) | Every deployed service gets its Homepage entry, DNS, TLS, auth, Phase, NetBox, monitoring, backup and documentation integrations, checked by a test; Plane and Renovate first |
| TASK-065 | completed | critical | M023 | [Storage foundation on backup-pool: datasets, zvols and quotas as code, capacity monitoring](../tasks/TASK-065-storage-foundation-on-backup-pool-datasets-zvols-and-quotas.md) | TrueNAS datasets, zvols, quotas and NFS shares described as files with plan/apply over the supported API; backup-pool laid out as allocated; capacity alerts. |
| TASK-068 | completed | high | M023 | [Garage on TrueNAS: s3.doku-lab.net, scoped buckets and keys, compatibility and negative-access tests](../tasks/TASK-068-garage-on-truenas-s3-doku-lab-net-scoped-buckets-and-keys-co.md) | Garage from the TrueNAS catalog as code, data and metadata on backup-pool datasets, TLS endpoint s3.doku-lab.net, one bucket and key per consumer, proven by S3 and negative-access tests. |
| TASK-069 | completed | high | M023 | [Data-service audit and the PostgreSQL-first contract: inventory, ADR, validation of new deployments](../tasks/TASK-069-data-service-audit-and-the-postgresql-first-contract-invento.md) | Every database, cache, broker and object store in the homelab inventoried; a PostgreSQL-first, centralized data-service ADR; a test that refuses unapproved bundled data services. |
| TASK-085 | completed | high | M016 | [DNS: a dry run that applied; read-only plan target, unknown *_ARGS refused, one resolver at a time](../tasks/TASK-085-dns-a-dry-run-that-applied-read-only-plan-target-unknown-arg.md) | make dns-configure DNS_ANSIBLE_ARGS=--check applied for real on 2026-12-04 because the target read no such variable; reconstruct and verify the change, add a genuine read-only plan and a guard against ignored pass-through variables. |
| TASK-107 | completed | high | M027 | [Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject](../tasks/TASK-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt.md) | Point-in-time audit with revisions and evidence: inventory, adoption matrix, duplicates, release and README quality, CI baseline, workflow coverage, obsolete integrations, remediation backlog |
| TASK-120 | completed | high | M024 | [Metrics and logs of the workstation mgmt-control-01: Alloy without an operator's desktop content](../tasks/TASK-120-metrics-and-logs-of-the-workstation-mgmt-control-01-alloy-wi.md) | The workstation is the only managed host without Alloy, so the 2026-12-07 saturation was invisible; host metrics and system logs only, and a CPU and swap alert |
| TASK-121 | completed | medium | M016 | [Cleanup of the lead's integration worktrees and candidate branches, with a dry run](../tasks/TASK-121-cleanup-of-the-lead-s-integration-worktrees-and-candidate-br.md) | One dry-run-first command removes an integration worktree under .local/integrate/ and its branch only when merged into main or named, never with uncommitted work |
| TASK-124 | completed | medium | M024 | [Merge gate units: the gate account's kernel keyrings outlive its units](../tasks/TASK-124-merge-gate-units-the-gate-account-s-kernel-keyrings-outlive.md) | claude-gate's user and persistent keyrings are shared by every gate unit and seen by no search; filter add_key, keyctl and request_key on the units after one full run proves no step needs them |
| TASK-125 | completed | medium | M027 | [Disk alerts: a threshold that warns before a workstation fills, and tmpfs /tmp measured](../tasks/TASK-125-disk-alerts-a-threshold-that-warns-before-a-workstation-fill.md) | DiskAlmostFull fires above 85 % for 15 min: the fill of 2026-12-07 (76 %, 28 GB free) would not have alerted, and /tmp on tmpfs is never measured |
| TASK-002 | cancelled | critical | M000 | [Live read-only inventory of Proxmox hosts, guests and storage](../tasks/TASK-002-live-proxmox-inventory.md) | Verify hosts, cluster membership, VMs/LXCs, storage and capacity on every node; correct the legacy inventory. |
| TASK-005 | cancelled | high | M010 | [Migration order and bootstrap credential requirements](../tasks/TASK-005-migration-order-and-bootstrap-credentials.md) | Decide the service migration order and list every bootstrap credential and recovery prerequisite. |
| TASK-052 | cancelled | high | M018 | [doku-netbox-sdk v0.1.0: inventory, IPAM and reconciliation as a package](../tasks/TASK-052-doku-netbox-sdk-v0-1-0-inventory-ipam-and-reconciliation-as.md) | Extract the NetBox sync (plan before apply, never deletes, Proxmox observation, allocation checks) into the doku-netbox Python package with a CLI, offline tests, PR CI and a tag release. |
| TASK-055 | cancelled | high | M017 | [Plane Community Edition on k3s: deployment, data services, authentication and backups](../tasks/TASK-055-plane-community-edition-on-k3s-deployment-data-services-auth.md) | Plane CE in k3s via Argo CD: shared PostgreSQL if supported, cache, RabbitMQ and S3 placed and sized, Traefik route, CE sign-in, verified backup. |
| TASK-056 | cancelled | medium | M017 | [Plane as the program's task interface: API integration for tasks, dependencies, boards and agent assignments](../tasks/TASK-056-plane-as-the-program-s-task-interface-api-integration-for-ta.md) | A client and sync path that mirror the program backlog into Plane (work items, states, relations, assignees, labels per repository and stage), validated before Plane becomes authoritative. |
| TASK-063 | cancelled | medium | M018 | [doku-plane 0.2.0: orchestration capabilities of the Plane SDK](../tasks/TASK-063-doku-plane-0-2-0-orchestration-capabilities-of-the-plane-sdk.md) | Ready-work queries, assignment labels, comments, guarded state and priority transitions, modules and cycles, field ownership and conflict detection; reviewed release. |
| TASK-071 | cancelled | medium | M023 | [Object-storage consolidation: Plane's bundled MinIO and other S3 consumers move to Garage](../tasks/TASK-071-object-storage-consolidation-plane-s-bundled-minio-and-other.md) | Per consumer: compatibility, backup, bucket and key, migration, integrity check, configuration, functional check, rollback; old storage retired only after verification. |
| TASK-087 | cancelled | high | M017 | [Self-contained Plane work items and the documentation ownership model (Plane, Git and Forgejo, Wiki.js)](../tasks/TASK-087-self-contained-plane-work-items-and-the-documentation-owners.md) | Plane work items carry the full task content (goal, scope, acceptance, verification, evidence, decisions) with immutable source links; ADR-022 records who owns what; durable exports and Plane backup |
| TASK-089 | cancelled | medium | M018 | [doku-plane: description write policy (overwrite or unless-edited) and tables and task lists in the editor's form](../tasks/TASK-089-doku-plane-description-write-policy-overwrite-or-unless-edit.md) | SyncOptions.description = overwrite | unless-edited with the body and metadata digest rule, and Markdown tables and task lists rendered as the Plane editor stores them, so the homelab-iac adapter no longer drops the description from an operation itself. |

## Decisions

| ID | Status | Title | Component | Summary |
|----|--------|-------|-----------|---------|
| ADR-001 | accepted | [Rolling infrastructure rebuild — the old infrastructure builds the new](decisions/ADR-001-rolling-infrastructure-rebuild.md) | platform | Rebuild service by service using the running homelab to provision its replacement; no big-bang rebuild, no full hardware duplication. |
| ADR-002 | superseded | [pve-management is a standalone bootstrap, orchestration and recovery host](decisions/ADR-002-pve-management-standalone-host.md) | pve-management | The fresh Proxmox host pve-management stays outside the compute cluster and runs only management VMs (IaC toolchain, runner, later Windmill/Phase). |
| ADR-003 | accepted | [OpenTofu for new infrastructure roots; legacy Terraform roots migrate individually](decisions/ADR-003-opentofu-for-new-infrastructure.md) | infrastructure | New roots use OpenTofu with bpg/proxmox; existing Terraform roots keep Terraform until each is migrated with a verified no-change plan. |
| ADR-004 | accepted | [Phase for runtime secrets, SOPS + age for bootstrap and recovery secrets](decisions/ADR-004-secrets-phase-runtime-sops-bootstrap.md) | secrets | Phase is the confirmed Infisical replacement (deployment gated on validating its self-hosted free edition); SOPS+age protects bootstrap material so recovery never needs Phase, Forgejo or Windmill. |
| ADR-005 | accepted | [Windmill is the operations UI over a versioned service catalog](decisions/ADR-005-windmill-service-catalog.md) | orchestration | Each service declares a service.yaml catalog entry whose input schema drives a Windmill form; Windmill triggers versioned workflows and never replaces OpenTofu, Ansible or Forgejo. |
| ADR-006 | superseded | [Docker Compose first; k3s and Argo CD later, only where they add value](decisions/ADR-006-compose-first-kubernetes-later.md) | application | Applications run as Compose projects on VMs; k3s with Argo CD is a future option. Supersedes the legacy K3s/Flux-first direction. |
| ADR-007 | accepted | [Archive the legacy Codex workflow; keep live legacy IaC roots in place until migrated](decisions/ADR-007-archive-legacy-workflow-keep-live-roots.md) | repository | Old AGENTS.md, roadmap, tasks and docs moved verbatim to docs/archive/codex-2026; legacy Terraform/Ansible code that still manages live resources stays at its path. |
| ADR-008 | accepted | [Bootstrap runs from the operator workstation; CT301 stays validation-only](decisions/ADR-008-workstation-bootstrap-ct301-validation-only.md) | execution | The first OpenTofu applies on pve-management run from the workstation through approval-gated Make targets; CT301 never holds Proxmox credentials nor applies; a trusted runner comes later. |
| ADR-009 | accepted | [The management VM is the operator's GNOME admin workstation](decisions/ADR-009-management-vm-gnome-admin-workstation.md) | pve-management | mgmt-control-01 is a GNOME admin workstation (Ubuntu 26.04, 8 vCPU host type, 10 GiB, 120 GiB) with RDP remote login, the IaC toolchain, Claude Code and Codex. |
| ADR-010 | accepted | [The new Proxmox cluster is founded on pve-management and grows with reclaimed hosts](decisions/ADR-010-new-proxmox-cluster-on-pve-management.md) | proxmox | pve-management founds the new Proxmox cluster; the emptied pve-core joins first, every reclaimed host follows by the same repeatable process. Supersedes ADR-002. |
| ADR-011 | accepted | [k3s is the application platform from the start, reconciled by Argo CD and administered with Headlamp](decisions/ADR-011-k3s-first-argocd-headlamp.md) | application | New applications run on k3s (OpenTofu VMs, Ansible bootstrap, embedded etcd); Argo CD reconciles them from Forgejo; Headlamp is the Kubernetes UI; Windmill automates workflows. Supersedes ADR-006. |
| ADR-012 | accepted | [Kubernetes persistent data lives on NVMe-backed storage outside k3s; TrueNAS is the backup destination; Ceph later](decisions/ADR-012-external-nvme-storage-truenas-backups.md) | storage | PVCs come through CSI from NVMe-backed storage outside k3s on the physical hosts; TrueNAS only receives backups; Ceph (RBD, CephFS) is the future distributed layer. |
| ADR-013 | accepted | [A central PostgreSQL platform with Patroni replication serves the applications](decisions/ADR-013-central-postgresql-patroni.md) | database | Applications get their own database, role and credentials on a shared PostgreSQL platform managed by Patroni (Zalando Postgres Operator pending validation), on external NVMe-backed PVCs. |
| ADR-014 | accepted | [A dedicated Forgejo runner VM executes approved infrastructure workflows](decisions/ADR-014-dedicated-forgejo-deployment-runner.md) | execution | A runner VM created with OpenTofu and configured with Ansible runs approved OpenTofu, Ansible, k3s and Helm jobs with scoped credentials; CT301 stays validation-only. Amends ADR-008. |
| ADR-015 | accepted | [PostgreSQL runs on three Patroni VMs outside k3s](decisions/ADR-015-postgresql-runs-on-three-patroni-vms-outside-k3s.md) | database | Operator decision 2026-11-17: the shared PostgreSQL platform is three Patroni VMs outside k3s with etcd and a virtual IP, not an operator inside k3s. |
| ADR-016 | accepted | [NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](decisions/ADR-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f.md) | inventory | NetBox on k3s holds the intended inventory and address plan; Git owns what OpenTofu defines, Proxmox is only observed, NetBox is never a bootstrap dependency. |
| ADR-017 | accepted | [Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](decisions/ADR-017-authentik-is-the-single-sign-on-of-the-platform-declared-in.md) | identity | Authentik on k3s signs people in to the web interfaces; applications and groups are blueprints in Git, people live in Authentik, and each service keeps a local administrator. |
| ADR-018 | accepted | [NetBox holds the physical inventory: Git says what a device is, machines report their hardware, people place it](decisions/ADR-018-netbox-holds-the-physical-inventory-git-says-what-a-device-i.md) | netbox | Device identity comes from inventory.yaml, hardware and cabling from what hosts and the switch report, placement stays with people in NetBox; diagram plugins are installed on a volume. |
| ADR-019 | accepted | [Cilium is the pod network of the k3s cluster: native routing, kube-proxy replaced, installed by the k3s role](decisions/ADR-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing.md) | k3s | Cilium 1.20 replaces Flannel, k3s' policy controller and kube-proxy on doku-lab; the k3s role owns the chart, Argo CD only what needs a working network |
| ADR-020 | accepted | [Recovery-critical services run on their own guests outside k3s, behind an edge proxy pair](decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md) | platform | Phase, observability, Forgejo, Authentik and Vaultwarden move to one guest each on Proxmox; an edge proxy pair with a shared address fronts every name outside k3s; Traefik in k3s keeps the names of k3s applications. Narrows ADR-011. |
| ADR-021 | accepted | [Autonomous engineering program: standing authorization, approval boundaries and repository organizations](decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md) | program | The lead session runs the DokuLab program under a standing authorization with a short operator decision list; SDKs in doku-automation, platform in doku-platform; homelab-iac stays the consumer. |
| ADR-022 | superseded | [Plane owns the work state of program tasks; Git keeps their definition (proposal)](decisions/ADR-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d.md) | plane | Proposal: Plane owns the work state of program tasks under a guard; tasks/ keeps definition and evidence; work may start in Plane and be promoted; workers act only through the lead's broker. |
| ADR-023 | accepted | [Data services: PostgreSQL first on the shared cluster, Garage for S3, centralized caches and brokers, explicit exceptions](decisions/ADR-023-data-services-postgresql-first-on-the-shared-cluster-garage.md) | data-services | Applications use the shared PostgreSQL, Garage and central caches and brokers; a bundled data server needs a listed exception with reason and task; embedded engines are fine. |
| ADR-024 | accepted | [Backups go to Proxmox Backup Server on TrueNAS, encrypted by the clients from the first backup; the cluster side is a declared file applied as a controlled operation](decisions/ADR-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien.md) | backup | Unencrypted for now (amended 2026-12-26). PBS 4.2 VM on TrueNAS, datastore on backup-pool; client-side encryption with independently recoverable keys (master key on paper and in the bundle's companion) and jobs created only after a verified key-recovery drill; one identity and namespace per client with DatastoreBackup only, retention on the server; storage and jobs reconciled from services/pbs/backup-jobs.yaml by the lead over the existing SSH access (pvesm, pvesh), a read-only token plan; /pbs and the PBS recovery material in the recovery bundle; alerts from metrics and the hosts' journals, no inbound port |
| ADR-025 | proposed | [CI execution architecture: one validation label on a general-purpose runner pool, trusted publication and deployment apart](decisions/ADR-025-ci-execution-architecture-one-validation-label-on-a-general.md) | execution | Fork-reachable registrations on pool runners; ci-runner-01 trusted, publication off by default; label validation; node by memory preflight; egress rule an open decision. |
| ADR-026 | proposed | [Guests route internal names to the internal DNS servers only; the VMs outside k3s list the internal pair alone](decisions/ADR-026-guests-route-internal-names-to-the-internal-dns-servers-only.md) | platform | Proposed: the VMs outside k3s list the internal DNS pair alone on their link (networkd drop-in); Alertmanager keeps a public entry last. Both DNS guests down: they resolve nothing. |
| ADR-027 | accepted | [OpenProject Community Edition replaces Plane as the operational project-management system](decisions/ADR-027-openproject-community-edition-replaces-plane-as-the-operatio.md) | engineering-platform | Operator's decision of 2026-12-05: OpenProject 18 CE with its native MCP server becomes the one operational backlog after a verified migration and cutover; Plane is retired but kept recoverable |
| ADR-028 | proposed | [Package and image publication credentials live in Phase and are used from the workstation](decisions/ADR-028-package-and-image-publication-credentials-live-in-phase-and.md) | ci | No runner configuration and no Forgejo secret holds a package or image publication credential: CI builds and checks, the workstation uploads through a gated Make target (TASK-113). |
| ADR-029 | proposed | [Git and Forgejo hold the documentation; Wiki.js is its one portal](decisions/ADR-029-git-and-forgejo-hold-the-documentation-wiki-js-is-its-one-po.md) | engineering-platform | Git and Forgejo are authoritative for documentation, Wiki.js is its one generated portal, OpenProject holds work state; no second publication; Wiki tabs link to the portal |
| ADR-030 | proposed | [OpenProject owns the operational backlog after the cutover; Git keeps desired state, decisions and evidence](decisions/ADR-030-openproject-owns-the-operational-backlog-after-the-cutover-g.md) | engineering-platform | From the cutover (TASK-097) OpenProject owns the work packages and their planning, Git and Forgejo desired state, code, decisions and evidence; supersedes ADR-022 |
| ADR-031 | accepted | [OpenProject coordinates independent project agents; a dispatcher finds actionable work; operator decisions are read from OpenProject](decisions/ADR-031-openproject-coordinates-independent-project-agents-a-dispatc.md) | engineering-platform | Project agents start from bootstrap only and read their work in OpenProject; a deterministic dispatcher on a timer starts them and wakes the orchestrator; an operator decision counts by author id on its decision work package |
| ADR-032 | proposed | [Topology in Grafana: NetBox is the model, live metrics the state, Business Charts the view](decisions/ADR-032-topology-in-grafana-netbox-is-the-model-live-metrics-the-sta.md) | observability | Topology layers projected from NetBox and Git as bounded info series, joined with live metrics, drawn by the installed Business Charts panel; the topology exporter not adopted for now. |
| ADR-033 | proposed | [Suricata on pfSense is a passive IDS on the LAN; its EVE events go through syslog-ng over TCP to Alloy](decisions/ADR-033-suricata-on-pfsense-is-a-passive-ids-on-the-lan-its-eve-event.md) | security-operations | Native Suricata package on pfSense's LAN, IDS only, ET Open; EVE file sent by the syslog-ng package over TCP to Alloy; pfSense's syslogd rejected (1024-byte forwarding limit). |
| ADR-034 | accepted | [Field-level ownership of physical infrastructure data](decisions/ADR-034-field-level-ownership-of-physical-infrastructure-data.md) | netbox | NetBox is the authoritative inventory and IPAM of physical infrastructure; per field: owner, writer, when, on a difference, public or private (extends ADR-016 and ADR-018) |
| ADR-035 | proposed | [Connected provisioning: the official installer fetches its answer once from a single-use authorization on the controller](decisions/ADR-035-connected-provisioning-the-official-installer-fetches-its-an.md) | proxmox-install | Proposed (#1237): the official installer fetches its answer once from a CLI-opened, expiring authorization per machine and plan; no secret on the medium; offline path unchanged |
| ADR-036 | proposed | [Bare-metal provisioning uses the official Proxmox network installer](decisions/ADR-036-bare-metal-provisioning-uses-the-official-proxmox-network-in.md) | proxmox-install | A machine boots from the network, is identified read-only, and the official installer runs once with one approved plan; our code keeps identity, approval and verification; USB is the fallback |
| ADR-037 | proposed | [Physical identity and hardware inventory in NetBox](decisions/ADR-037-physical-identity-and-hardware-inventory-in-netbox.md) | netbox | Each physical device has a permanent HL tag and a readable hardware record in NetBox; identity, composition and firmware are told apart; one collector built on maintained tools feeds it |

## External references

### Cilium Hubble metrics

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-cilium-1-20-5-hubble-metrics-with-source-and-destination-con | library-reference | current | Cilium 1.20.5 (k3s_cilium_version) | [Cilium 1.20.5 Hubble metrics with source and destination context](reference/external/cilium-1-20-5-hubble-metrics-with-source-and-destination-con.md) |

### Claude Code (CLI, background sessions)

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work | cli-reference | current | Claude Code 2.1.335 (the worker account's installed version, 2026-12-13) | [Claude Code 2.1.335: cleanupPeriodDays and what bounds a worker's ~/.claude](reference/external/claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work.md) |

### Forgejo Actions (forgejo-runner), actions/upload-artifact and download-artifact forks

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-forgejo-actions-17-0-artifact-actions-and-job-logs | api-reference | current | Forgejo 17.0.1+gitea-1.22.0; fork commits 16871d9 and d8d0a99 | [Forgejo Actions 17.0: artifact actions and job logs](reference/external/forgejo-actions-17-0-artifact-actions-and-job-logs.md) |

### Forgejo Actions (workflow discovery)

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-forgejo-17-0-1-which-workflow-files-actions-reads | api-reference | current | Forgejo 17.0.1+gitea-1.22.0 | [Forgejo 17.0.1: which workflow files Actions reads](reference/external/forgejo-17-0-1-which-workflow-files-actions-reads.md) |

### Forgejo Actions REST API (api/v1)

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric | api-reference | current | Forgejo 17.0.1+gitea-1.22.0 | [Forgejo Actions 17: runs, jobs and tasks for CI metrics](reference/external/forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric.md) |

### FreeBSD syslogd, pfSense CE syslog configuration, pfSense-pkg-syslog-ng, Grafana Alloy

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package | api-reference | current | FreeBSD src main (usr.sbin/syslogd, lib/libc/gen/syslog.c) read 2026-12-12; pfSense src/etc/inc/syslog.inc master read 2026-12-12; pfSense-pkg-syslog-ng 1.16.5 (pfsense/FreeBSD-ports devel); Alloy 1.22.0 | [FreeBSD syslogd's forwarding length on pfSense, and the pfSense syslog-ng package 1.16](reference/external/freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package.md) |

### Garage (S3-compatible object store), TrueNAS community catalog app garage

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-garage-v2-admin-api | api-reference | current | Garage v2.6.0 (admin API v2); TrueNAS catalog app 1.3.0 | [Garage v2 admin API](reference/external/garage-v2-admin-api.md) |

### Garage (S3-compatible object store), its metadata database (LMDB through heed, or SQLite)

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-garage-2-6-metadata-snapshots-layout-and-restore | library-reference | current | Garage v2.6.0 (source read on the main-v2 branch; tag v2.6.0 not read) | [Garage 2.6 metadata snapshots: layout and restore](reference/external/garage-2-6-metadata-snapshots-layout-and-restore.md) |

### Garage web admin (garage-webadmin), Garage admin API v2, Traefik forwardAuth middleware, Authentik proxy outpost

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-garage-web-admin-0-2-2-behind-forward-authentication | api-reference | current | garage-webadmin v0.2.2 as pinned by Garage v2.6.0 (nix/webadmin.nix); Garage v2.6.0 (TrueNAS catalog app 1.3.0); Traefik v3.7.20; Authentik version/2026.8.5 | [Garage web admin 0.2.2 behind forward authentication](reference/external/garage-web-admin-0-2-2-behind-forward-authentication.md) |

### Grafana (native Node Graph visualization, SQL expressions)

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-grafana-13-node-graph-and-sql-expressions-for-topology | library-reference | current | documentation 'latest' read 2026-12-11; deployed Grafana 13.3.1 (not checked against it) | [Grafana 13 Node Graph and SQL expressions for topology](reference/external/grafana-13-node-graph-and-sql-expressions-for-topology.md) |

### Grafana Alloy

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-alloy-1-22-prometheus-exporter-blackbox-target-labels-and-wh | api-reference | current | 1.22.0 (package 1.22.0-1, alloy_agent_version of ansible/roles/alloy_agent) | [Alloy 1.22 prometheus.exporter.blackbox target labels and what alloy fmt checks](reference/external/alloy-1-22-prometheus-exporter-blackbox-target-labels-and-wh.md) |

### Grafana Alloy, Grafana Loki

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met | api-reference | current | Alloy 1.22.0 (package 1.22.0-1, alloy_agent_version); Loki 3.6.11 (observability role's image) | [Alloy 1.22 loki.source.syslog, stage.geoip and structured metadata into Loki 3.6](reference/external/alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met.md) |

### Grafana HTTP API (playlist.grafana.app/v1, service accounts)

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-grafana-13-3-1-playlist-resource-api-and-service-accounts | api-reference | current | Grafana 13.3.1 (source read at the tag v13.3.1) | [Grafana 13.3.1 playlist resource API and service accounts](reference/external/grafana-13-3-1-playlist-resource-api-and-service-accounts.md) |

### Grafana Loki ruler, VictoriaMetrics

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam | api-reference | current | Loki 3.6.11 (observability role's image) | [Loki 3.6 ruler: recording rules and remote write to VictoriaMetrics](reference/external/loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam.md) |

### Grafana panel plugin volkovlabs-echarts-panel (Business Charts)

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-grafana-business-charts-7-3-0-on-grafana-13-3-1 | library-reference | current | plugin 7.3.0 (commit c370b92c, Apache ECharts 5.6.0), Grafana 13.3.1 | [Grafana Business Charts 7.3.0 on Grafana 13.3.1](reference/external/grafana-business-charts-7-3-0-on-grafana-13-3-1.md) |

### Grafana panel plugins esnet-networkmap-panel and vaduga-mapgl-panel

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-grafana-network-map-panels-esnet-network-map-3-1-0-and-mapgl | library-reference | current | esnet-networkmap-panel 3.1.0 (2024-12-20); vaduga-mapgl-panel 2.13.5 (2026-12-11) | [Grafana network map panels — ESnet Network Map 3.1.0 and MapGL 2.13.5](reference/external/grafana-network-map-panels-esnet-network-map-3-1-0-and-mapgl.md) |

### Helm charts, TrueNAS apps, Phase

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-helm-charts-bundled-data-services | library-reference | current | argo-cd 10.18.1, netbox 8.3.107, plane-ce 1.9.2, windmill 4.0.324, wiki 3.5.0; TrueNAS apps forgejo 1.2.61, nextcloud 2.3.98; Phase v2.79.0 | [Helm charts and TrueNAS apps: bundled data services and external-service settings](reference/external/helm-charts-and-truenas-apps-bundled-data-services.md) |

### Homepage (gethomepage), service widgets

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-homepage-v2-8-0-service-widgets-credentials-each-needs | api-reference | current | v2.8.0 (the image pinned in services/homepage/deployment.yaml) | [Homepage v2.8.0 service widgets: credentials each needs](reference/external/homepage-v2-8-0-service-widgets-credentials-each-needs.md) |

### NetBox

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-netbox-4-7-rest-api-chart-8-3-107-and-the-netbox-netbox-coll | api-reference | current | NetBox 4.7.5, chart netbox 8.3.107, netbox.netbox 3.24.0 | [NetBox 4.7 REST API, chart 8.3.107 and the netbox.netbox collection](reference/external/netbox-4-7-rest-api-chart-8-3-107-and-the-netbox-netbox-coll.md) |

### OpenProject Community Edition (Rails), API v3

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-openproject-api-v3 | api-reference | current | OpenProject 18.0.1 (tag v18.0.1) | [OpenProject 18.0.1 API v3 and administration for the structure and the migration](reference/external/openproject-18-0-1-api-v3-and-administration.md) |

### OpenProject Community Edition (Rails, Primer forms, Turbo), API v3

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-openproject-18-admin-forms | api-reference | current | OpenProject 18.0.1 (tag v18.0.1) | [OpenProject 18.0.1 administration pages and forms the administration tool submits](reference/external/openproject-18-admin-forms.md) |

### OpenProject Community Edition (Rails, fog/CarrierWave, GoodJob), Helm chart openproject, Garage admin API v2

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar | api-reference | current | OpenProject v18.0.1, chart openproject 15.0.0 (appVersion 18.0.0), openproject-token 8.17.0, Garage v2.6.0 | [OpenProject 18.0.1 Helm chart 15.0.0 external PostgreSQL Garage MCP](reference/external/openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar.md) |

### OpenProject, Authentik, LDAP

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-openproject-18-0-1-ldap-and-authentik-2026-8-5-ldap-outpost | api-reference | current | OpenProject 18.0.1 (tag v18.0.1, commit 2add9473); Authentik 2026.8.5 (tag version/2026.8.5, commit 4ec0d19b); net-ldap 0.21.0 | [OpenProject 18.0.1 LDAP and Authentik 2026.8.5 LDAP outpost](reference/external/openproject-18-0-1-ldap-and-authentik-2026-8-5-ldap-outpost.md) |

### Plane Community Edition (Django, boto3), Helm chart plane-ce, Garage S3 API

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-plane-external-s3-garage | library-reference | archived | Plane v1.5.1 (boto3 1.34.96), chart plane-ce 1.9.2, Garage v2.6.0 | [Plane 1.5.1 on an external S3 store, and Garage v2.6.0's S3 API](reference/external/plane-1-5-1-external-s3-and-garage-s3-api.md) |

### Prowlarr

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-prowlarr-indexer-proxy-and-tag-api | api-reference | current | 3.1.0.5799 (ansible/vars/media.yml); read from the source's develop branch on 2026-12-23 | [Prowlarr indexer proxy and tag API](reference/external/prowlarr-indexer-proxy-and-tag-api.md) |

### Proxmox Backup Server

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-proxmox-backup-server-4-2-unattended-installation-proxmox-ba | cli-reference | current | PBS 4.2-1 ISO (package 4.2.15-1 current), proxmox-backup-client 4.2.15-1, proxmox-auto-install-assistant 9.2.14, pbs-exporter 0.11.0, Proxmox VE 9 (pve-manager, pve-storage, pve-guest-common at HEAD of git.proxmox.com, 2026-12-05) | [Proxmox Backup Server 4.2: unattended installation, proxmox-backup-manager and the cluster side](reference/external/proxmox-backup-server-4-2-unattended-installation-proxmox-ba.md) |

### Proxmox VE

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-proxmox-ve-9-3-automated-installation | cli-reference | current | Proxmox VE 9.3-1 ISO, proxmox-auto-install-assistant 9.2.14 (pve-no-subscription, trixie) | [Proxmox VE 9.3 automated installation](reference/external/proxmox-ve-9-3-automated-installation.md) |

### Proxmox VE storage layer (libpve-storage-perl), pvestatd, Linux NFS client

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-proxmox-ve-9-nfs-storage-with-an-unresponsive-server | api-reference | current | libpve-storage-perl 9.1.26, libpve-common-perl 9.2.16, pve-manager 9.3.1, qemu-server 9.2.26 (heads of git.proxmox.com on 2026-12-22, not the installed packages); nfs(5) of man7.org; the cluster reports Proxmox VE 9.3.1 (pveversion read live on 2026-12-13, docs/investigations/data/capacity-2026-12-13/nodes.json); the installed libpve-storage-perl was not read | [Proxmox VE 9: an NFS storage whose server stops answering (activation, status, pvestatd, the API, mount options)](reference/external/proxmox-ve-9-nfs-storage-with-an-unresponsive-server.md) |

### Proxmox VE, QEMU, OVMF, Linux amdgpu

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-proxmox-pci-usb-mapping-and-radeon-680m-passthrough | api-reference | current | Proxmox VE 8.x/9.x (resource mapping since 8.0); bpg/proxmox 0.112.0; reports on PVE 8.4, kernel 6.8, QEMU 9.2 | [Proxmox VE PCI and USB passthrough by resource mapping, and the Radeon 680M in a guest](reference/external/proxmox-pci-usb-mapping-and-radeon-680m-passthrough.md) |

### Renovate (self-hosted, platform forgejo)

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-renovate-45-14-1-the-run-report-reporttype-file-and-what-it | api-reference | current | Renovate 45.14.1 (ghcr.io/renovatebot/renovate, the CronJob's pin) | [Renovate 45.14.1: the run report (reportType file) and what it holds](reference/external/renovate-45-14-1-the-run-report-reporttype-file-and-what-it.md) |

### Scanopy (Rust server and daemon, Svelte UI)

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-scanopy-the-four-topology-views-as-the-reference-experience | library-reference | current | main at commit 0b6e79db (2026-12-11); documentation at scanopy.net/docs read 2026-12-11 | [Scanopy — the four topology views as the reference experience](reference/external/scanopy-the-four-topology-views-as-the-reference-experience.md) |

### TrueNAS SCALE JSON-RPC API

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-truenas-25-10-7-api-boot-pool-apps-pool-and-firmware-entries | api-reference | current | 25.10.7 | [TrueNAS 25.10.7 API: boot pool, apps pool and firmware entries](reference/external/truenas-25-10-7-api-boot-pool-apps-pool-and-firmware-entries.md) |

### TrueNAS SCALE middleware, zettarepl, OpenZFS

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-truenas-25-10-periodic-snapshot-and-replication-tasks | api-reference | current | TrueNAS 25.10 (API pages v25.10.5, middleware release/25.10.1 and release/25.10.7, the NAS runs 25.10.7); zettarepl release/25.10.7 (bbf25266); OpenZFS zfs-2.3.4 | [TrueNAS 25.10 periodic snapshot and replication tasks](reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks.md) |

### TrueNAS middleware JSON-RPC API (WebSocket)

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-truenas-25-10-7-virtual-machine-api | api-reference | current | TrueNAS-25.10.7 | [TrueNAS 25.10.7 virtual machine API](reference/external/truenas-25-10-7-virtual-machine-api.md) |

### Vulnerability-Lookup

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-vulnerability-lookup-7-3-0-deployment-feeders-api-and-metrics | api-reference | current | Vulnerability-Lookup 7.3.0 (tag v7.3.0, commit 6718a53ef739991d93aaaab450a5503e689fd2c1, 2026-12-11); Kvrocks 2.17.0; Valkey 9.1.3 | [Vulnerability-Lookup 7.3.0: deployment, feeders, API and metrics](reference/external/vulnerability-lookup-7-3-0-deployment-feeders-api-and-metrics.md) |

### Wiki.js

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-wiki-js-3-4-requirements-container-settings-and-migration-fr | library-reference | current | 3.4.0 | [Wiki.js 3.4: requirements, container settings and migration from 2.x](reference/external/wiki-js-3-4-requirements-container-settings-and-migration-fr.md) |
| REF-wiki-js-3-5-git-storage-navigation-and-metrics | library-reference | current | 3.5.0 | [Wiki.js 3.5: Git storage pull, navigation menus, guest access and the metrics endpoint](reference/external/wiki-js-3-5-git-storage-navigation-and-metrics.md) |

### Wiki.js front-end Markdown renderer (markdown-it 15.0.3, markdown-it-mdc 0.2.12, markdown-it-attrs 5.0.1)

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it | api-reference | current | Wiki.js 3.8.1 (frontend/package.json pins the three packages above) | [Wiki.js 3.8.1: text in braces and square brackets, markdown-it-mdc and markdown-it-attrs](reference/external/wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it.md) |

### Windmill (Community Edition), VictoriaMetrics

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-windmill-1-864-schedule-failure-handling-and-the-victoriamet | api-reference | current | Windmill 1.864.1 | [Windmill 1.864 schedule failure handling and the VictoriaMetrics import API](reference/external/windmill-1-864-schedule-failure-handling-and-the-victoriamet.md) |

### Zed remote development (SSH), Claude Code Remote Control

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-zed-remote-development-and-claude-code-remote-control | cli-reference | current | Zed documentation as published 2026-12-15 (minimum Zed v0.159; example stable 0.217.3); Claude Code documentation as published 2026-12-15 (features up to v2.1.3xx named in it) | [Zed remote development and Claude Code Remote Control: what a headless server needs](reference/external/zed-remote-development-and-claude-code-remote-control.md) |

### ansible-core

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-ansible-core-2-21-inventory-sources-that-fail-to-parse | cli-reference | current | 2.21.7 (ansible 14.4.0, requirements-controller.txt) | [ansible-core 2.21: inventory sources that fail to parse](reference/external/ansible-core-2-21-inventory-sources-that-fail-to-parse.md) |

### bpg/proxmox OpenTofu provider, Proxmox VE storage API

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-bpg-proxmox-0-112-shared-nfs-storage-and-download-file | api-reference | current | bpg/proxmox 0.112.0 (the version pinned by every root); Proxmox VE 9.2; OpenTofu 1.13.9 | [bpg/proxmox 0.112.0: NFS storage, download_file and datastores on Proxmox VE 9.2](reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file.md) |

### forgejo

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-forgejo-17-actions-workflows-of-fork-pull-requests-need-appr | api-reference | current | 17.0 | [Forgejo 17 Actions: workflows of fork pull requests need approval](reference/external/forgejo-17-actions-workflows-of-fork-pull-requests-need-appr.md) |

### forgejo-runner

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-forgejo-runner-13-0-0-configuration-capacity-timeouts-contai | cli-reference | current | 13.0.0 | [forgejo-runner 13.0.0 configuration: capacity, timeouts, container options and limits, valid volumes, cache](reference/external/forgejo-runner-13-0-0-configuration-capacity-timeouts-contai.md) |

### grafana-kiosk, Cage, Chromium, nginx, wlr-randr, wlopm, ddcutil

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-grafana-kiosk-1-0-14-cage-0-2-0-and-chromium-156-for-an-unat | library-reference | current | grafana-kiosk v1.0.14; Grafana 13.3.1 (frontend calls); Debian 13 (trixie) cage 0.2.0-2 (wlroots 0.18), chromium 156.0.8078.149-1~deb13u1, nginx 1.26.3-3+deb13u12, wlr-randr 0.4.1-1, wlopm 0.1.0-1, ddcutil 2.2.0-2 | [grafana-kiosk 1.0.14, Cage 0.2.0 and Chromium 156 for an unattended Grafana kiosk](reference/external/grafana-kiosk-1-0-14-cage-0-2-0-and-chromium-156-for-an-unat.md) |

### grafana/network-topology-exporter (Go, AGPL-3.0)

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-grafana-network-topology-exporter-1-0-0-snmp-topology-discov | library-reference | current | v1.0.0 (2026-06-18); main at commit 0929bc5654a08ef01e53b63704a9c2d75cd84975 read | [Grafana network-topology-exporter 1.0.0 — SNMP topology discovery](reference/external/grafana-network-topology-exporter-1-0-0-snmp-topology-discov.md) |

### k3s (embedded etcd), its etcd-snapshot subcommand and server options

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-k3s-v1-35-8-etcd-snapshots-to-s3-flags-credentials-on-demand | cli-reference | current | k3s v1.35.8+k3s1 (the role's pin); ETCDSnapshotFile types read on k3s-io/api main | [k3s v1.35.8 etcd snapshots to S3: flags, credentials, on-demand save, restore, ETCDSnapshotFile](reference/external/k3s-v1-35-8-etcd-snapshots-to-s3-flags-credentials-on-demand.md) |

### kubernetes-descheduler

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-kubernetes-descheduler-0-37-0-node-affinity-plugin-evictor-a | library-reference | current | v0.37.0 | [Kubernetes descheduler 0.37.0: node affinity plugin, evictor and limits](reference/external/kubernetes-descheduler-0-37-0-node-affinity-plugin-evictor-a.md) |

### pfSense CE

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-pfsense-2-9-filterlog-format-and-remote-logging | api-reference | current | 2.9.0 (the site's firewall, read 2026-12-11) | [pfSense 2.9 filterlog format and remote logging](reference/external/pfsense-2-9-filterlog-format-and-remote-logging.md) |

### pfSense-pkg-suricata (pfSense CE), Suricata

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management | api-reference | current | package source 7.0.8_13 (pfsense/FreeBSD-ports devel, read 2026-12-12); offered on the site's pfSense CE 2.9.0: 7.0.10 with suricata 8.0.7 | [pfSense-pkg-suricata 7.0: settings, blocking options, EVE output and log management](reference/external/pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management.md) |

### pfSense-pkg-suricata, pfSense-pkg-syslog-ng (pfSense CE 2.9.0)

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-pfsense-suricata-syslog-ng-package-config-fields | api-reference | current | pfSense-pkg-suricata source 7.0.8_13 (installed 7.0.10), pfSense-pkg-syslog-ng 1.16.5: pfsense/FreeBSD-ports devel a621624266b1; pkg_edit.php: pfsense/pfsense master 9363ac5b8651 | [pfSense-pkg-suricata 7.0 and pfSense-pkg-syslog-ng 1.16.5: where each setting is stored, read from the package sources](reference/external/pfsense-suricata-syslog-ng-package-config-fields.md) |

### pgBackRest (PostgreSQL backup and restore), Garage S3 API, Patroni

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro | cli-reference | current | pgBackRest 2.60.1-1.pgdg13+1 (apt.postgresql.org trixie-pgdg); PostgreSQL 18; Garage v2.6.0 | [pgBackRest 2.60: S3 repository on Garage, encryption and Patroni](reference/external/pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro.md) |

### systemd-resolved

| ID | Type | Status | Version | Title |
|----|------|--------|---------|-------|
| REF-systemd-resolved-257-server-switching-and-routing-domains | cli-reference | current | 257.13 (Debian 13 package 257.13-1~deb13u1) | [systemd-resolved 257 - server switching and routing domains](reference/external/systemd-resolved-257-server-switching-and-routing-domains.md) |

## Documents by type

### Project overview

- **DOC-project-overview** [homelab-iac — project vision and overview](project-overview.md) (current) `overview, vision, rebuild, status` — Vision, principles and ways of working of the homelab, and where the rest is written; read first.

### Architecture

- **ARCH-backup-and-recovery** [Backup and recovery: what covers each service, in which order it comes back, and what still has one copy](architecture/backup-and-recovery.md) (current) — backup `architecture, backup, recovery, pbs, garage, postgresql, pgbackrest` — Where backups go (TrueNAS backup-pool), what covers each service, and the recovery order after a disaster; unencrypted for now; one disk, no off-site copy.
- **ARCH-connected-provisioning-design** [Connected provisioning design](architecture/connected-provisioning-design.md) (draft) — proxmox-install `architecture, provisioning, proxmox, installation, authorization` — Draft with ADR-035 (#1237): reuse matrix, modes A and B on one backend, protocol, what the machine may ask, threats, failures, what is stored where and what is new
- **ARCH-data-services** [Data services: inventory and consolidation](architecture/data-services.md) (current) — data-services `architecture, data-services, postgresql, garage, valkey, redis, rabbitmq, minio` — Every database, cache, broker and object store in the homelab: version, owner, consumers, data, backup, external-service support, security boundary and the ADR-023 recommendation.
- **ARCH-dokulab-program** [DokuLab engineering program: roadmap, repositories and package registry](architecture/dokulab-program.md) (current) — program `architecture, program, sdk, packages, forgejo, renovate, plane, wiki` — Roadmap, repositories, package contracts, milestones, acceptance scenarios and the registry of actual repositories, packages, versions and consumers of the DokuLab program.
- **ARCH-kiosk-display** [Kiosk display: handing pve-lab's graphics adapter to the kiosk VM](architecture/kiosk-display.md) (current) — kiosk `architecture, kiosk, proxmox, passthrough, pve-lab` — The rack display's hand-over: the Radeon 680M's two functions given to the kiosk VM at start, alternatives, trial list, the module's passthrough inputs, the decision text
- **ARCH-platform** [Platform architecture: hosts, layers, owners, and what happens when a part is down](architecture/platform.md) (current) — platform `architecture, platform, rebuild` — The whole system on one page: hosts today and target (pve-rack, pve-k3s-01 to 03), layers and owners, outage effects, recovery order.
- **ARCH-security-operations-platform** [Security operations platform: Suricata on pfSense as a passive IDS, everything else outside](architecture/security-operations-platform.md) (active) — security-operations `architecture, security, ids, suricata, pfsense, observability, loki, alloy` — Directive AG phase 1: Suricata as a passive IDS on pfSense's LAN, EVE via syslog-ng over TCP to Alloy and Loki; interface choice, visibility limits, IPv4/IPv6, duplicates, forwarding options.
- **ARCH-topology-in-grafana** [Topology in Grafana](architecture/topology-in-grafana.md) (draft) — observability `architecture, observability, topology, grafana, netbox, network` — Four-layer topology in Grafana: sources per layer, NetBox as the model projected into VictoriaMetrics, confidence and freshness, the Business Charts view, discovery safety, work packages.
- **ARCH-windmill-forms-for-homelab-iac** [Windmill forms for homelab-iac](architecture/windmill-forms-for-homelab-iac.md) (draft) — orchestration `architecture, windmill, forms, design` — Design of the Windmill forms over the repository's versioned entry points: catalog, layout, fields, result page, boundaries, mocks, open questions (WP #359).

### Investigation result

- **INV-agent-orchestration-references-openai-symphony-openhands-v1** [Agent orchestration references: OpenAI Symphony, OpenHands V1 and ACP against our harness](investigations/agent-orchestration-references-openai-symphony-openhands-v1.md) (current) `investigation, orchestration, workers, research` — Symphony, OpenHands V1 and ACP compared with our worker launcher and dispatcher on the problems met in #643; build versus reuse; prioritized recommendations for review
- **INV-ci-cd-baseline-and-runner-topology-2026-12-04** [CI/CD baseline and runner topology (2026-12-04)](investigations/ci-cd-baseline-and-runner-topology-2026-12-04.md) (current) `investigation, ci, runners, performance` — Measured runner topology, run durations and where a Validate run spends its time, before the M024 optimisations; the numbers TASK-082 compares against.
- **INV-engineering-audit-2026-12-executive-assessment-and-remediati** [Engineering audit 2026-12: executive assessment and remediation backlog](investigations/engineering-audit-2026-12-executive-assessment-and-remediati.md) (current) `investigation, audit, sdk, ci, documentation` — What the four audit parts of 2026-12-07 establish, what the lead verified live, and the remediation order with its tasks
- **INV-engineering-audit-2026-12-part-1-repository-architecture-sdk** [Engineering audit 2026-12, part 1: repository architecture, SDK adoption and duplicate implementations](investigations/engineering-audit-2026-12-part-1-repository-architecture-sdk.md) (current) `investigation, audit, sdk, architecture, adoption` — Inventory, six-stage adoption matrix, libraries without consumers, duplicate implementations and ownership boundaries of the DokuLab packages against homelab-iac, 2026-12-07.
- **INV-engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe** [Engineering audit 2026-12, part 2: packaging, releases, CI/CD performance and supply chain](investigations/engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe.md) (current) `investigation, audit, packaging, releases, ci, performance, supply-chain` — Read-only audit of published packages, releases, CI/CD durations, workflow structure and supply chain across homelab-iac and the doku SDKs (TASK-107, findings A2).
- **INV-engineering-audit-2026-12-part-3-repository-presentation-doc** [Engineering audit 2026-12, part 3: repository presentation, documentation publication and shared conventions](investigations/engineering-audit-2026-12-part-3-repository-presentation-doc.md) (current) `investigation, audit, documentation, wiki, conventions` — READMEs, conventions, reusable tooling, documentation publication (Forgejo wiki, Wiki.js), external wiki and PR descriptions of the seven DokuLab repositories; findings A3-01 to A3-19.
- **INV-engineering-audit-2026-12-part-4-operational-workflows-proje** [Engineering audit 2026-12, part 4: operational workflows, project management and obsolete integrations](investigations/engineering-audit-2026-12-part-4-operational-workflows-proje.md) (current) `investigation, audit, workflows, openproject, plane, orchestration` — Audit part 4 (TASK-107): vertical workflow coverage, Windmill, task records as OpenProject will see them, the orchestration path, Plane and other obsolete integrations, human-facing acceptance.
- **INV-guest-definitions-of-the-live-roots-against-doku-tofu-module** [Guest definitions of the live roots against doku-tofu-modules headless-vm v1.2.0 and a container module](investigations/guest-definitions-of-the-live-roots-against-doku-tofu-module.md) (current) `investigation, opentofu, proxmox, modules, doku-tofu-modules` — Gap table of every live OpenTofu root that defines a Proxmox VM or container against headless-vm v1.2.0, the inputs the modules lack, the pilot choice and the no-change plan method (WP #350).
- **INV-hardware-inventory-collectors-and-netbox-components** [Hardware inventory: which collector, and how NetBox holds components](investigations/hardware-inventory-collectors-and-netbox-components.md) (current) `investigation, inventory, netbox, provisioning, hardware` — GLPI Agent, Proxmox's tool, Ironic and our collector compared on disposable VMs; NetBox inventory items against modules; what to keep, replace, simplify and retire (#1107).
- **INV-infrastructure-capacity-workload-placement-and-agent-compute** [Infrastructure capacity, workload placement and agent-compute-01: assessment of 2026-12-13](investigations/infrastructure-capacity-workload-placement-and-agent-compute.md) (current) `investigation, capacity, proxmox, placement` — Read-only inventory, 120 hours of utilization, three placement scenarios, the agent VM's sizing and a migration sequence for the doku-lab cluster; nothing was changed
- **INV-legacy-inventory** [Legacy homelab inventory (archived repository, operator corrections, state review)](investigations/legacy-inventory.md) (needs-review) — inventory `investigation, inventory, legacy` — Legacy hosts, guests, services and local Terraform states, with retired hosts, stale state and endpoint hazards; starting point for the M000 live inventory.
- **INV-local-ansible-roles-against-the-doku-infra-collection** [Local Ansible roles against the doku.infra collection](investigations/local-ansible-roles-against-the-doku-infra-collection.md) (current) `investigation, ansible, collection` — The 25 local roles against doku.infra: generic or one service's own, and the interface requested for the first two to move.
- **INV-new-proxmox-cluster-inventory** [New Proxmox cluster inventory](investigations/new-proxmox-cluster-inventory.md) (current) `investigation, inventory, proxmox, cluster, hardware` — Snapshot of 2026-11-16, before pve-compute joined and pve-infra left: hardware, network and capacity of the first four nodes.
- **INV-penpot-2-20-deployment-readiness** [Penpot 2.20.0 deployment readiness: chart 1.17.0, the MCP server, and fit with our data services](investigations/penpot-2-20-deployment-readiness-chart-1-17-mcp-and-data-services.md) (current) `investigation, penpot, mcp, k3s, argocd, data-services` — Penpot 2.20.0 and chart penpot-1.17.0: versions, dependencies, MCP architecture (a connected browser tab is required), chosen values for #683, one Valkey exception
- **INV-performance-audit-baseline-and-cilium-adoption-plan-2026-12** [Performance audit, baseline and Cilium adoption plan (2026-12-01)](investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12.md) (current) `investigation, audit, performance, baseline, cilium, hubble, k3s, proxmox, network, storage, postgresql` — Measured audit of hosts, Proxmox, network, storage, PostgreSQL, k3s and monitoring on 2026-12-01: findings by severity, the performance baseline to compare against, and the plan to replace Flannel with Cilium and Hubble.
- **INV-plane-to-openproject-migration-source-inventory-field-author** [Plane to OpenProject: migration source inventory, field authority and manifest (2026-12-05)](investigations/plane-to-openproject-migration-source-inventory-field-author.md) (current) `investigation` — What Plane and the Git task records hold, which is authoritative per field, what the destination must reproduce, and the verified pre-migration backup
- **INV-pre-merge-validation-of-integration-and-recovery-scripts-aga** [Pre-merge validation of integration and recovery scripts against realistic environments (lesson of #819)](investigations/pre-merge-validation-of-integration-and-recovery-scripts-aga.md) (current) `investigation, merge-gate, recovery, forgejo, truenas, disposable-vm, security` — Why #819 took eleven live runs, what each pre-merge validation option would have caught and what it costs the four boundaries; recommends a read-only survey and fixture first
- **INV-pve-core-outage-of-2026-12-07-resilience-assessment** [pve-core outage of 2026-12-07: resilience assessment](investigations/pve-core-outage-of-2026-12-07-resilience-assessment.md) (current) `investigation, resilience, incident` — What the platform did while one Proxmox node was down for 2 h 25 min: PostgreSQL failover, k3s memory exhaustion and control-plane restarts, missing alerts, NetBox sync, restore drill; verified observations apart from suspected causes.
- **INV-pve-management-bootstrap** [pve-management bootstrap — readiness and implementation plan](investigations/pve-management-bootstrap.md) (current) — pve-management `investigation, bootstrap, pve-management, plan` — Readiness, exact API privileges, SSH/TLS/state decisions, proposed VM values and the next step for provisioning mgmt-control-01 on pve-management; nothing applied.
- **INV-remote-validation-capacity-for-merge-candidates-and-its-trus** [Remote validation capacity for merge candidates and its trust model](investigations/remote-validation-capacity-for-merge-candidates-and-its-trus.md) (current) `investigation, ci, merge-gate, runners, security, performance` — Can the merge gate's heavy steps run on the Forgejo runners or a dedicated guest with evidence bound to candidate, gate and tools? Options, trust, costs; recommends a guest (TASK-118)
- **INV-single-provisioning-stick-feasibility-of-one-usb-medium-for** [Single provisioning stick: feasibility of one USB medium for discovery and the Proxmox VE installation](investigations/single-provisioning-stick-feasibility-of-one-usb-medium-for.md) (current) `investigation, proxmox, installation, provisioning, usb, secure-boot` — One GPT stick for discovery and the unmodified installer: the ISO in its initial RAM disk (--pxe, GRUB newc:), the answer from a partition, a one-time GRUB flag (#1234, #1236).
- **INV-tooling-inventory-of-scripts-repetition-and-extraction-candi** [Tooling inventory of scripts: repetition and extraction candidates (2026-12)](investigations/tooling-inventory-of-scripts-repetition-and-extraction-candi.md) (current) `investigation, tooling, scripts, openproject, refactoring` — Every file in scripts/ with its callers, tests and verdict; the mechanisms written several times, measured; the smallest extraction per group, OpenProject tooling first (work package #360).

### Known issue

- **ISSUE-bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte** [Bursts of full-size frames are lost on the way into the Intel I219 hosts](issues/bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte.md) (open) — network `issue, network, proxmox` — pve-management's Intel I219 port loses 3-7 % of back-to-back full-size frames it receives; a new cable changed nothing (2026-12-02); next step another adapter

### Guide

- **GUIDE-adding-a-service** [Adding a service: name, route, database, secret, backup](guides/adding-a-service.md) (current) `guide, service, homepage` — Where a new service's deployment goes, and the service integration contract as the checklist its change and its task must meet
- **GUIDE-agent-compute** [agent-compute-01: the headless orchestration VM, its layout, toolchain and migration from mgmt-control-01](guides/agent-compute.md) (draft) `guide, agents, orchestration, pve-compute, migration, workstation` — agent-compute-01, the headless orchestration VM on pve-compute: deployment, /srv/agents layout, toolchain inventory, access from the Mac, and the migration runbook from mgmt-control-01
- **GUIDE-agent-worker-rules** [Project agent contract: how an agent finds, claims, reports, blocks and resumes its work in OpenProject](guides/agent-worker-rules.md) (current) `guide, agents, orchestration, openproject` — The provider-neutral contract every project agent and delegated worker follows: discovery, claim, report, block, resume, recovery and security rules.
- **GUIDE-alerts** [Alerts: what fires, what to read first](guides/alerts.md) (current) `guide, observability, alerting, kubernetes, etcd` — What the alerts added after the 2026-12-07 outage mean and what to read first, the inhibitions, Kubernetes rules without kube-state-metrics, the safe delivery test, the platform's own metrics.
- **GUIDE-charcoal-titanium-the-shared-design-system-and-each-service** [Charcoal Titanium: the shared design system and each service's theme adapter](guides/charcoal-titanium-the-shared-design-system-and-each-service.md) (current) `guide, theme, design-system` — The design tokens, the preview, what each service takes from them and how, how to change, deploy and undo a theme.
- **GUIDE-ci-runners-the-pool-the-publication-process-rebuild-and-capa** [CI runners: the pool, the publication process, rebuild and capacity expansion](guides/ci-runners.md) (current) `guide, ci, runner, forgejo` — Which runner serves whom, what a job can reach, how to deploy or add a runner, run a publication, an SDK release or a new ci-base version, and verify the boundaries.
- **GUIDE-claude-rc** [Agent conversations that come back by themselves (claude-rc)](guides/claude-rc.md) (current) `guide, agents, orchestration, remote-control, systemd` — claude-rc@<project>: an agent conversation that comes back by itself after a crash or a reboot; project file, recovery, readiness, limits, alerts, hand-over from a session started by hand
- **GUIDE-disposable-vm** [Disposable VM: one command for a verified, monitored Linux VM on pve-lab, and its removal](guides/disposable-vm.md) (current) `guide, disposable-vm, opentofu, ansible, netbox` — How make disposable-vm-up|down|list|check claim a NetBox slot, plan and guard one VM, apply, configure and verify it, and remove it again; exit codes, state, guards and recovery.
- **GUIDE-engineering-orchestration** [Engineering orchestration: lead session, delegated agents, program backlog and recovery](guides/engineering-orchestration.md) (current) `guide, agents, orchestration, claude-code` — How the lead Claude Code session delegates, isolates and tracks work across repositories, how many agents run at once, what a worker may touch, and how a resumed session reconciles state.
- **GUIDE-firewall-log-pipeline** [Firewall log pipeline](guides/firewall-log-pipeline.md) (current) `guide, observability, loki, alloy, pfsense, security, geoip` — pfSense logs into Loki via the observability VM's Alloy: firewall events (contract, DB-IP Lite GeoIP, alerts, the per-minute metrics Loki records) and other programs' lines as a second stream; pfSense settings, troubleshooting, rollback.
- **GUIDE-forgejo-backup** [Forgejo backup: copies on backup-pool, the database dump and the restore exercise](guides/forgejo-backup.md) (current) `guide, forgejo, backup, truenas` — What of Forgejo is copied to backup-pool and how (three replications, a daily pg_dump), its budget and alerts, the inventory, and make forgejo-restore-exercise
- **GUIDE-garage** [Garage](guides/garage.md) (current) `guide, garage, s3, truenas, data-services` — The central S3 service on TrueNAS: administration interface behind Authentik, deployment, consumers, ZFS snapshots and replica, restore exercise, recovery, addressing style
- **GUIDE-handoff** [Current handoff and next steps](handoff.md) (current) `guide, handoff, workstation, pve-management` — Read first in a new session: what exists, where the state lives, how to work from agent-compute-01, what the operator still has to do.
- **GUIDE-home** [homelab-iac](home.md) (current) `map, home` — Entry page of the documentation: what the platform is, the cluster at a glance and the maps that answer one question each.
- **GUIDE-home-assistant-the-vm-first-sign-in-devices-backups-and-rest** [Home Assistant: the VM, first sign-in, devices, backups and restore](guides/home-assistant-the-vm-first-sign-in-devices-backups-and-rest.md) (current) `guide, home-assistant, smart-home` — Operate home-assistant-01: how it was built, the owner's steps, the Matter-first smart home (Govee bulbs by native Matter, Home Assistant the only controller), backups and restore
- **GUIDE-k3s-node-preferences-and-the-return-to-the-preferred-node** [k3s node preferences and the return to the preferred node](guides/k3s-node-preferences-and-the-return-to-the-preferred-node.md) (current) `guide, k3s, scheduling` — Where each application workload prefers to run, how to read and change a preference, how to pause the descheduler, and what the lead checks at rollout.
- **GUIDE-kiosk-vm** [Kiosk VM: migration and recovery runbook](guides/kiosk-vm.md) (current) `guide, kiosk, proxmox, passthrough, runbook` — The kiosk VM's runbook: first deployment, host requirements, mappings, the cable, cold migration, backup, recovery without the display, the console back, no HA
- **GUIDE-local-folder** [The private working folder (.local/): what goes where](guides/local-folder.md) (current) `guide, workstation, files` — The fixed layout of .local/ on the workstation: a place for each kind of file, naming, how long logs stay, what is never deleted, and the check that lists what is out of place.
- **GUIDE-map-architecture** [Architecture map](hubs/architecture-map.md) (current) `map, architecture` — How the pieces fit: the layers from the hardware to the applications, and which tool owns which concern.
- **GUIDE-map-ci-cd** [CI/CD map](hubs/ci-cd-map.md) (current) `map, ci, forgejo` — The Forgejo workflows, what starts them, which runner executes them and the checks they run.
- **GUIDE-map-decisions** [Architecture decisions](hubs/architecture-decisions.md) (current) `map, decisions` — Every decision record, its status and what it replaced.
- **GUIDE-map-dependencies** [Dependency map](hubs/dependency-map.md) (current) `map, dependencies, bootstrap` — What needs what to run, the order in which the platform starts, and the order in which it was built.
- **GUIDE-map-deployment** [Deployment map](hubs/deployment-map.md) (current) `map, deployment, opentofu, ansible, argocd` — What deploys what: the OpenTofu root of each guest, the playbook that configures it and the Argo CD application of each service.
- **GUIDE-map-history** [Development history](hubs/development-history.md) (current) `map, roadmap, history` — Milestones, the tasks under each and what is open now.
- **GUIDE-map-identity** [Identity and secrets map](hubs/identity-and-secrets-map.md) (current) `map, identity, secrets, authentik, phase` — Who signs in where and through what, and which secret-store path feeds which deployment.
- **GUIDE-map-infrastructure** [Infrastructure map](hubs/infrastructure-map.md) (current) `map, infrastructure, proxmox` — Hosts, guests and how they are wired: which machine runs what, with its size and address.
- **GUIDE-map-network** [Network and names](hubs/network-map.md) (current) `map, network, dns, ingress` — Which name answers where: the LAN's DNS answers, the shared addresses and the route behind each name.
- **GUIDE-map-operations** [Operations](hubs/operations.md) (current) `map, operations` — Day-to-day procedures: where the commands are, how to take a host down, what is known to be broken.
- **GUIDE-map-services** [Service catalog](hubs/service-catalog.md) (current) `map, services, k3s` — Every service of the platform: its site, where it runs, what signs people in and where its data lives.
- **GUIDE-media-stack** [Media services: Jellyfin, Seerr, Radarr, Sonarr, Prowlarr and FlareSolverr, one container each, parked on pve-core](guides/media-stack.md) (current) `guide, media, jellyfin, lxc` — Parked since 2026-12-30 and how to un-park; what runs where, how a request travels from Seerr to the real library, what of the NAS is writable and why, the recycling bin, and how to operate, test, back up and restore the media services.
- **GUIDE-name-resolution-on-guests** [Name resolution on guests](guides/name-resolution-on-guests.md) (current) `guide, dns, observability, reliability` — Which resolver list each guest gets, why systemd-resolved stuck on a public resolver, the internal pair as the VMs' only resolvers, the alert, the runbook and the live checklist.
- **GUIDE-network-provisioning** [Install a physical host over the network (Proxmox VE)](guides/network-provisioning.md) (current) `guide, proxmox, bare-metal, pxe` — The network boot service (TFTP and HTTP, no DHCP): deployment, publishing a Proxmox VE release, the DHCP entry of one machine, what the menu starts by itself (a new machine waits for approval), the authorized network installation (one answer released once, the approved disks to clear, the finish without anyone at the machine), what happens when a part is down, and the safe first boot of a machine with an old disk.
- **GUIDE-openproject** [OpenProject Community Edition: deployment, secrets, data services, live checklist, backup scope and rollback](guides/openproject.md) (current) `guide, openproject, k3s, argocd, postgresql, garage, authentik, ldap` — OpenProject 18.0.1 CE on k3s via Argo CD: shared PostgreSQL, Garage, Phase secrets, Authentik identity over LDAPS (ADR-017 exception), live checklist, backup, rollback (TASK-092)
- **GUIDE-openproject-cutover-runbook** [OpenProject cutover runbook](guides/openproject-cutover-runbook.md) (current) `guide, openproject, plane, cutover, orchestration` — TASK-097: the operator's ten cutover steps as lead commands with the expected last lines, stop conditions, the rollback to Plane and the proof that no write reaches Plane
- **GUIDE-openproject-migration** [Migrating the task records into OpenProject](guides/openproject-migration.md) (archived) `guide, openproject, program, migration` — scripts/openproject-migrate.py plan|apply|verify: the task records and the last Plane export into OpenProject, scratch run first, then the real run, rerun, verify, and the cutover freeze.
- **GUIDE-openproject-structure** [OpenProject structure as code](guides/openproject-structure.md) (current) `guide, openproject, program` — The DokuLab structure in OpenProject 18.0.1 CE: structure.yaml, the administration checklist, plan/apply through API v3, queries, boards, roles, live checks.
- **GUIDE-operating-system-patching** [Operating-system patching: how each class of host is patched, read and restarted](guides/operating-system-patching.md) (current) `guide, patching, operations, observability` — Per class of host: patch mechanism, owner, restarts, window, pending reboot and last patch; the read-only daily report, its metrics, alerts and dashboard, and what is not managed
- **GUIDE-operator-manual-proxmox-install** [Install Proxmox VE by hand from the official ISO](guides/operator-manual-proxmox-install.md) (current) `guide, proxmox, bare-metal, operator-procedure` — Printable, reusable operator procedure: the official Proxmox VE 9.3-1 ISO on a Ventoy stick or its own stick, the installer's answers, and two named SSH keys with their fingerprints checked. Real values are in a private sheet.
- **GUIDE-operator-media-preparation-mac** [Discovery and installation USB sticks: preparation on the Mac](guides/operator-media-preparation-mac.md) (current) `guide, proxmox, bare-metal, usb, operator-procedure` — Preparing the discovery sticks and the per-machine installer stick from a Mac: what each stick holds, the commands, what is not ready yet.
- **GUIDE-operator-procedure-p340-amt** [ThinkStation P340 Tiny with Intel AMT: operator procedure, phases A to M](guides/operator-procedure-p340-amt.md) (current) `guide, proxmox, bare-metal, amt, operator-procedure` — The operator's procedure for the three P340 Tiny with Intel AMT, phases A to M: what is verified and what is still to validate on our hardware.
- **GUIDE-operator-procedure-pve-rack** [pve-rack: first physical installation](guides/operator-procedure-pve-rack.md) (current) `guide, proxmox, bare-metal, operator-procedure` — First physical installation: pve-rack, over the network, with the operator at the machine; its old disk never starts on the network.
- **GUIDE-penpot** [Penpot: access, onboarding without mail, invitations, lost access, deployment runbook, upgrade and rollback](guides/penpot.md) (current) `guide, penpot, k3s, argocd, postgresql, garage, valkey, authentik, oidc, mcp` — Penpot 2.20.0 on k3s (chart 1.17.0): shared PostgreSQL, Garage, own Valkey, Authentik OIDC, no SMTP; runbook with the compatibility check (#683)
- **GUIDE-penpot-agent-sessions** [Penpot agent sessions: a supervised headless browser per project on agent-compute-01](guides/penpot-agent-sessions.md) (current) `guide, penpot, mcp, agent-compute, playwright, systemd` — Unattended Penpot MCP for a project's agents: a headless Chromium per project as its own account, a tab per file, verified readiness, leases, idle stop, a prototype viewer, limits, recovery
- **GUIDE-penpot-project-onboarding** [Penpot project onboarding: an independent project's identity, MCP key and Claude Code client](guides/penpot-project-onboarding.md) (current) `guide, penpot, mcp, claude-code, phase, onboarding` — How an independent project uses the shared Penpot over MCP: team, automation identity, key in its own Phase application, Claude Code entry, validation, rotation
- **GUIDE-plane** [Plane Community Edition on k3s: deployment, sign-in, backups and operation](guides/plane.md) (archived) `guide, plane, k3s, argocd` — Plane CE in k3s: deployment, sign-in, backups, and the program in Plane: projects, states, ownership, reconciliation, events, the worker broker, messages, promotion, recovery.
- **GUIDE-plane-decommissioning** [Plane decommissioning: what was removed, the recovery archive, how to restore](guides/plane-decommissioning.md) (current) `guide, plane, decommissioning, recovery, openproject` — TASK-126: Plane destroyed live on 2026-12-09; the age-encrypted final archive (where, checksum, contents), how to restore its database, what stays on purpose and the five live steps after the removal is merged
- **GUIDE-postgresql-backups** [PostgreSQL backups: pgBackRest into Garage, key custody, restore drill](guides/postgresql-backups.md) (current) `guide, postgresql, patroni, backup, pgbackrest, garage, recovery` — Native backups of doku-pg with pgBackRest into the Garage bucket doku-pg-backup: design, sizing, key custody and recovery, alerts, the restore drill and the lead's live checklist
- **GUIDE-postgresql-major-version-upgrade-how-the-shared-cluster-move** [PostgreSQL major-version upgrade: how the shared cluster moves to a new version and back](guides/postgresql-major-version-upgrade-how-the-shared-cluster-move.md) (current) `guide, postgresql, patroni, upgrade` — What make postgresql-upgrade does, what it leaves behind, how to go back, and what the move from 17 to 18 on 2026-11-27 showed.
- **GUIDE-provisioning-data-contracts** [Provisioning data contracts](guides/provisioning-data-contracts.md) (current) `guide, proxmox, installation, netbox, contracts` — The provisioning documents (observation, host intent, input, plan, envelope, installation result, first-boot report): ids, producers, consumers, schemas, compatibility policy, how to change one.
- **GUIDE-proxmox-backup-server-on-truenas-install-configure-register** [Proxmox Backup Server on TrueNAS: install, configure, register, restore test and recover](guides/proxmox-backup-server-on-truenas-install-configure-register.md) (current) `guide, pbs, backup, truenas, proxmox, recovery` — How the PBS VM on TrueNAS is built from the repository (VM file, unattended ISO, role pbs), its clients and their encryption keys, registered on doku-lab as a controlled operation, monitored, capacity-checked, restore-tested with a key-recovery drill and recovered; the lead's deployment checklist
- **GUIDE-proxmox-hosts** [Proxmox hosts: where a new guest goes](guides/proxmox-hosts.md) (current) `guide, proxmox, storage, opentofu` — Which storage a new guest uses on each node of doku-lab, the disks behind them, and the headless boot setting of pve-core
- **GUIDE-proxmox-installation-media** [Proxmox installation media on the shared storage media](guides/proxmox-installation-media.md) (current) `guide, proxmox, storage, truenas` — The NFS storage media on the NAS holds every ISO, template and import image once; registration, privileges, adding and retiring images, audit, NAS outages, the lead's checklist
- **GUIDE-proxmox-ve-automated-installation** [Proxmox VE automated installation](guides/proxmox-ve-automated-installation.md) (current) `guide, proxmox, installation, bare-metal` — From a validated deployment input to a host-specific Proxmox VE installer ISO: stages, plan digest, refusals, what the installer checks and what the tooling adds, artifact disposal.
- **GUIDE-rack-display** [Rack Display](guides/rack-display.md) (current) `guide` — The Grafana folder Rack Display: six pages for a 2560x720 kiosk, the playlist Git owns, the kiosk's read-only service account and token, what that identity can still reach, and what no series gives
- **GUIDE-rack-display-kiosk** [Rack display kiosk](guides/rack-display-kiosk.md) (current) `guide, kiosk, grafana, observability` — The rack display's kiosk: Cage and Chromium on Debian 13, a Grafana playlist through a loopback proxy holding a read-only token; recovery, display hours, health, what is unverified
- **GUIDE-security-dashboards** [Security dashboards](guides/security-dashboards.md) (current) `guide` — The Grafana folder Security: Security Operations (the event-driven live map wall) and Firewall Analytics, what they query and cost, how the live map draws and its delay, what to check after deployment
- **GUIDE-shared-building-blocks** [Shared building blocks: modules, the collection and the packages](guides/shared-building-blocks.md) (current) `guide` — What homelab-iac takes from shared repositories, where it is pinned, and how to add a guest or a role the modular way
- **GUIDE-suricata-ids-activation** [Suricata IDS on pfSense: baseline, staged activation, acceptance and rollback](guides/suricata-ids-activation.md) (draft) `guide, security, ids, suricata, pfsense, observability, acceptance` — Switching on the passive IDS of ADR-033: resource baseline and thresholds, four stages with non-disruptive validation, rollback, and the text of the operator's decision work package.
- **GUIDE-topology-views** [Topology views](guides/topology-views.md) (current) `guide, observability, topology, grafana` — The Grafana folder Topology: five views drawn from the topology model (overview, L2, L3, workloads, applications), what each shows and lacks, the encodings of kind, confidence and state, the stable layout and its limits
- **GUIDE-tracing-a-failed-request** [Tracing a failed request](guides/tracing-a-failed-request.md) (current) `guide, observability, loki, logging, traefik, authentik, probes` — How every name is checked as a person meets it (TASK-104); from a time and a name to the access line, the Authentik event and the application's log; what is redacted before Loki.
- **GUIDE-truenas-metrics-alerts-and-apps-as-files** [TrueNAS: metrics, alerts, apps and storage as files](guides/truenas-metrics-alerts-and-apps-as-files.md) (current) `guide` — How the NAS is watched, and how its apps and its datasets, zvols and NFS shares are described, compared and applied from the repository
- **GUIDE-validation-guest-the-merge-gate-s-steps-units-on-pve-compute** [Validation guest: the merge gate's steps units on pve-compute](guides/validation-guest.md) (draft) `guide, merge-gate, ci, pve-compute` — Plan, apply and configure validation-01 (VM 305), the credential-free guest where the lead runs the gate's steps units over SSH; first run, rebuild, removal and the packet filter's rules.
- **GUIDE-vulnerability-lookup** [Vulnerability-Lookup](guides/vulnerability-lookup.md) (draft) `guide, security, k3s` — Vulnerability-Lookup 7.3.0 on k3s (#543): placement, image, feeders, sizes, deployment, feed-freshness alerts, backup, CVE resolution for enrichment (unknown is never zero)
- **GUIDE-wiki** [Wiki.js documentation portal: publication, navigation, provenance, failure detection and access](guides/wiki.md) (current) `guide, wiki, ci, monitoring, forgejo` — How the documentation reaches Wiki.js, its one portal: the export, what stays on Forgejo, navigation, provenance, SDK repositories, Wiki tabs, alerts, the Charcoal Titanium theme, access and backup.

### Project reference

- **DOC-infrastructure-inventory** [Infrastructure inventory](reference/infrastructure-inventory.md) (current) `reference, netbox, inventory, hardware, network` — Devices, cabling, networks, addresses and virtual machines of the homelab, generated from NetBox: change NetBox or services/netbox/inventory.yaml, not this page.

## Implementation history

_No commit records. Generate with `harness history sync`._

## By tag

- **acceptance**: GUIDE-suricata-ids-activation
- **access**: TASK-007
- **accessibility**: M026, TASK-099, TASK-100, TASK-104, TASK-129
- **adguard**: TASK-022
- **administration**: REF-openproject-18-admin-forms
- **adoption**: INV-engineering-audit-2026-12-part-1-repository-architecture-sdk, TASK-109
- **adr**: TASK-108
- **age**: ADR-004, TASK-011
- **agent-compute**: GUIDE-penpot-agent-sessions, REF-zed-remote-development-and-claude-code-remote-control
- **agents**: ADR-021, ADR-031, GUIDE-agent-compute, GUIDE-agent-worker-rules, GUIDE-claude-rc, GUIDE-engineering-orchestration, M016, TASK-047, TASK-048
- **alerting**: GUIDE-alerts, TASK-120
- **alerts**: TASK-104
- **alloy**: ARCH-security-operations-platform, GUIDE-firewall-log-pipeline, REF-alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met, REF-alloy-1-22-prometheus-exporter-blackbox-target-labels-and-wh, REF-freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package, TASK-020, TASK-120
- **amt**: GUIDE-operator-procedure-p340-amt
- **ansible**: GUIDE-disposable-vm, GUIDE-map-deployment, INV-local-ansible-roles-against-the-doku-infra-collection, REF-ansible-core-2-21-inventory-sources-that-fail-to-parse, TASK-009, TASK-014, TASK-015, TASK-017, TASK-018
- **api**: REF-openproject-api-v3, REF-truenas-25-10-7-virtual-machine-api
- **architecture**: ARCH-backup-and-recovery, ARCH-connected-provisioning-design, ARCH-data-services, ARCH-dokulab-program, ARCH-kiosk-display, ARCH-platform, ARCH-security-operations-platform, ARCH-topology-in-grafana, ARCH-windmill-forms-for-homelab-iac, GUIDE-map-architecture, INV-engineering-audit-2026-12-part-1-repository-architecture-sdk
- **archive**: ADR-007
- **argocd**: ADR-006, ADR-011, GUIDE-map-deployment, GUIDE-openproject, GUIDE-penpot, GUIDE-plane, INV-penpot-2-20-deployment-readiness, REF-openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar, TASK-024, TASK-026, TASK-092
- **audit**: INV-engineering-audit-2026-12-executive-assessment-and-remediati, INV-engineering-audit-2026-12-part-1-repository-architecture-sdk, INV-engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe, INV-engineering-audit-2026-12-part-3-repository-presentation-doc, INV-engineering-audit-2026-12-part-4-operational-workflows-proje, INV-performance-audit-baseline-and-cilium-adoption-plan-2026-12, TASK-107
- **authentication**: ADR-017
- **authentik**: ADR-017, GUIDE-map-identity, GUIDE-openproject, GUIDE-penpot, GUIDE-tracing-a-failed-request, M014, M026, REF-garage-web-admin-0-2-2-behind-forward-authentication, REF-openproject-18-0-1-ldap-and-authentik-2026-8-5-ldap-outpost, TASK-026, TASK-027, TASK-029, TASK-045, TASK-099, TASK-101, TASK-102, TASK-103
- **authorization**: ADR-021, ADR-031, ADR-035, ADR-036, ARCH-connected-provisioning-design
- **automation**: TASK-025
- **backup**: ADR-012, ADR-024, ARCH-backup-and-recovery, GUIDE-forgejo-backup, GUIDE-postgresql-backups, GUIDE-proxmox-backup-server-on-truenas-install-configure-register, M023, REF-garage-2-6-metadata-snapshots-layout-and-restore, REF-k3s-v1-35-8-etcd-snapshots-to-s3-flags-credentials-on-demand, REF-pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro, REF-proxmox-backup-server-4-2-unattended-installation-proxmox-ba, REF-truenas-25-10-periodic-snapshot-and-replication-tasks, TASK-003, TASK-004, TASK-010, TASK-093
- **bare-metal**: GUIDE-network-provisioning, GUIDE-operator-manual-proxmox-install, GUIDE-operator-media-preparation-mac, GUIDE-operator-procedure-p340-amt, GUIDE-operator-procedure-pve-rack, GUIDE-proxmox-ve-automated-installation
- **baseline**: INV-performance-audit-baseline-and-cilium-adoption-plan-2026-12
- **bootstrap**: ADR-002, ADR-008, GUIDE-map-dependencies, INV-pve-management-bootstrap, M001
- **caddy**: TASK-022
- **capacity**: ADR-025, INV-infrastructure-capacity-workload-placement-and-agent-compute
- **ceph**: ADR-012
- **cert-manager**: TASK-022
- **chromium**: REF-grafana-kiosk-1-0-14-cage-0-2-0-and-chromium-156-for-an-unat
- **ci**: ADR-008, ADR-014, ADR-025, ADR-028, GUIDE-ci-runners-the-pool-the-publication-process-rebuild-and-capa, GUIDE-map-ci-cd, GUIDE-validation-guest-the-merge-gate-s-steps-units-on-pve-compute, GUIDE-wiki, INV-ci-cd-baseline-and-runner-topology-2026-12-04, INV-engineering-audit-2026-12-executive-assessment-and-remediati, INV-engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe, INV-remote-validation-capacity-for-merge-candidates-and-its-trus, REF-forgejo-17-0-1-which-workflow-files-actions-reads, REF-forgejo-17-actions-workflows-of-fork-pull-requests-need-appr, REF-forgejo-actions-17-0-artifact-actions-and-job-logs, REF-forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric, REF-forgejo-runner-13-0-0-configuration-capacity-timeouts-contai, TASK-014, TASK-033, TASK-090, TASK-107, TASK-112, TASK-113, TASK-118, TASK-119
- **cilium**: ADR-019, INV-performance-audit-baseline-and-cilium-adoption-plan-2026-12, REF-cilium-1-20-5-hubble-metrics-with-source-and-destination-con, TASK-041
- **claude-code**: GUIDE-engineering-orchestration, GUIDE-penpot-project-onboarding, REF-claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work, REF-zed-remote-development-and-claude-code-remote-control, TASK-047
- **cleanup**: TASK-121
- **cli**: REF-ansible-core-2-21-inventory-sources-that-fail-to-parse, REF-claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work, REF-forgejo-runner-13-0-0-configuration-capacity-timeouts-contai, REF-k3s-v1-35-8-etcd-snapshots-to-s3-flags-credentials-on-demand, REF-pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro, REF-proxmox-backup-server-4-2-unattended-installation-proxmox-ba, REF-proxmox-ve-9-3-automated-installation, REF-systemd-resolved-257-server-switching-and-routing-domains, REF-zed-remote-development-and-claude-code-remote-control
- **cluster**: ADR-010, INV-new-proxmox-cluster-inventory, TASK-013
- **collection**: INV-local-ansible-roles-against-the-doku-infra-collection
- **compose**: ADR-006
- **compute**: TASK-013
- **configuration**: TASK-094
- **contracts**: GUIDE-provisioning-data-contracts
- **conventions**: INV-engineering-audit-2026-12-part-3-repository-presentation-doc, TASK-108, TASK-110
- **corosync**: TASK-106
- **csi**: ADR-012
- **cutover**: GUIDE-openproject-cutover-runbook, TASK-097
- **dashboard**: TASK-027
- **data-services**: ADR-023, ARCH-data-services, GUIDE-garage, INV-penpot-2-20-deployment-readiness, REF-helm-charts-bundled-data-services
- **database**: ADR-013, ADR-015
- **decision**: ADR-001, ADR-002, ADR-003, ADR-004, ADR-005, ADR-006, ADR-007, ADR-008, ADR-009, ADR-010, ADR-011, ADR-012, ADR-013, ADR-014, ADR-015, ADR-016, ADR-017, ADR-020, ADR-021, ADR-023, ADR-024, ADR-025, ADR-026, ADR-032, ADR-033
- **decisions**: GUIDE-map-decisions
- **decommissioning**: GUIDE-plane-decommissioning
- **dependencies**: GUIDE-map-dependencies, TASK-003
- **deployment**: ADR-014, GUIDE-map-deployment
- **design**: ARCH-windmill-forms-for-homelab-iac
- **design-system**: GUIDE-charcoal-titanium-the-shared-design-system-and-each-service, TASK-039
- **desktop**: ADR-009
- **disposable-vm**: GUIDE-disposable-vm, INV-pre-merge-validation-of-integration-and-recovery-scripts-aga
- **dns**: ADR-026, GUIDE-map-network, GUIDE-name-resolution-on-guests, REF-systemd-resolved-257-server-switching-and-routing-domains, TASK-022, TASK-042, TASK-091, TASK-099
- **docker-compose**: TASK-036, TASK-043, TASK-045, TASK-046
- **documentation**: ADR-029, INV-engineering-audit-2026-12-executive-assessment-and-remediati, INV-engineering-audit-2026-12-part-3-repository-presentation-doc, TASK-029, TASK-035, TASK-088, TASK-107, TASK-108, TASK-111
- **doku-tofu-modules**: INV-guest-definitions-of-the-live-roots-against-doku-tofu-module
- **edge**: ADR-020, M015, REF-garage-web-admin-0-2-2-behind-forward-authentication, TASK-042, TASK-043, TASK-044, TASK-045, TASK-046
- **encryption**: ADR-024
- **etcd**: GUIDE-alerts, REF-k3s-v1-35-8-etcd-snapshots-to-s3-flags-credentials-on-demand, TASK-018, TASK-021
- **external**: REF-alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met, REF-alloy-1-22-prometheus-exporter-blackbox-target-labels-and-wh, REF-ansible-core-2-21-inventory-sources-that-fail-to-parse, REF-bpg-proxmox-0-112-shared-nfs-storage-and-download-file, REF-cilium-1-20-5-hubble-metrics-with-source-and-destination-con, REF-claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work, REF-forgejo-17-0-1-which-workflow-files-actions-reads, REF-forgejo-17-actions-workflows-of-fork-pull-requests-need-appr, REF-forgejo-actions-17-0-artifact-actions-and-job-logs, REF-forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric, REF-forgejo-runner-13-0-0-configuration-capacity-timeouts-contai, REF-freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package, REF-garage-2-6-metadata-snapshots-layout-and-restore, REF-garage-v2-admin-api, REF-garage-web-admin-0-2-2-behind-forward-authentication, REF-grafana-13-3-1-playlist-resource-api-and-service-accounts, REF-grafana-13-node-graph-and-sql-expressions-for-topology, REF-grafana-business-charts-7-3-0-on-grafana-13-3-1, REF-grafana-kiosk-1-0-14-cage-0-2-0-and-chromium-156-for-an-unat, REF-grafana-network-map-panels-esnet-network-map-3-1-0-and-mapgl, REF-grafana-network-topology-exporter-1-0-0-snmp-topology-discov, REF-helm-charts-bundled-data-services, REF-homepage-v2-8-0-service-widgets-credentials-each-needs, REF-k3s-v1-35-8-etcd-snapshots-to-s3-flags-credentials-on-demand, REF-kubernetes-descheduler-0-37-0-node-affinity-plugin-evictor-a, REF-loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam, REF-netbox-4-7-rest-api-chart-8-3-107-and-the-netbox-netbox-coll, REF-openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar, REF-openproject-18-0-1-ldap-and-authentik-2026-8-5-ldap-outpost, REF-openproject-18-admin-forms, REF-openproject-api-v3, REF-pfsense-2-9-filterlog-format-and-remote-logging, REF-pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management, REF-pfsense-suricata-syslog-ng-package-config-fields, REF-pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro, REF-plane-external-s3-garage, REF-prowlarr-indexer-proxy-and-tag-api, REF-proxmox-backup-server-4-2-unattended-installation-proxmox-ba, REF-proxmox-pci-usb-mapping-and-radeon-680m-passthrough, REF-proxmox-ve-9-3-automated-installation, REF-proxmox-ve-9-nfs-storage-with-an-unresponsive-server, REF-renovate-45-14-1-the-run-report-reporttype-file-and-what-it, REF-scanopy-the-four-topology-views-as-the-reference-experience, REF-systemd-resolved-257-server-switching-and-routing-domains, REF-truenas-25-10-7-api-boot-pool-apps-pool-and-firmware-entries, REF-truenas-25-10-7-virtual-machine-api, REF-truenas-25-10-periodic-snapshot-and-replication-tasks, REF-vulnerability-lookup-7-3-0-deployment-feeders-api-and-metrics, REF-wiki-js-3-4-requirements-container-settings-and-migration-fr, REF-wiki-js-3-5-git-storage-navigation-and-metrics, REF-wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it, REF-windmill-1-864-schedule-failure-handling-and-the-victoriamet, REF-zed-remote-development-and-claude-code-remote-control
- **files**: GUIDE-local-folder
- **flaresolverr**: REF-prowlarr-indexer-proxy-and-tag-api
- **flux**: ADR-006
- **forgejo**: ADR-014, ADR-021, ADR-029, ARCH-dokulab-program, GUIDE-ci-runners-the-pool-the-publication-process-rebuild-and-capa, GUIDE-forgejo-backup, GUIDE-map-ci-cd, GUIDE-wiki, INV-pre-merge-validation-of-integration-and-recovery-scripts-aga, REF-forgejo-17-0-1-which-workflow-files-actions-reads, REF-forgejo-17-actions-workflows-of-fork-pull-requests-need-appr, REF-forgejo-actions-17-0-artifact-actions-and-job-logs, REF-forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric, TASK-014, TASK-102, TASK-111
- **forms**: ARCH-windmill-forms-for-homelab-iac
- **forward-auth**: TASK-027
- **freebsd**: REF-freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package
- **garage**: ADR-023, ARCH-backup-and-recovery, ARCH-data-services, GUIDE-garage, GUIDE-openproject, GUIDE-penpot, GUIDE-postgresql-backups, REF-garage-2-6-metadata-snapshots-layout-and-restore, REF-garage-v2-admin-api, REF-garage-web-admin-0-2-2-behind-forward-authentication, REF-k3s-v1-35-8-etcd-snapshots-to-s3-flags-credentials-on-demand, REF-openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar, REF-pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro, REF-plane-external-s3-garage, REF-truenas-25-10-periodic-snapshot-and-replication-tasks, TASK-092, TASK-100, TASK-101
- **geoip**: GUIDE-firewall-log-pipeline
- **git**: TASK-121
- **gitops**: ADR-005, TASK-024
- **gpu**: REF-proxmox-pci-usb-mapping-and-radeon-680m-passthrough, TASK-028
- **grafana**: ADR-032, ARCH-topology-in-grafana, GUIDE-rack-display-kiosk, GUIDE-topology-views, REF-grafana-13-node-graph-and-sql-expressions-for-topology, REF-grafana-kiosk-1-0-14-cage-0-2-0-and-chromium-156-for-an-unat, REF-grafana-network-map-panels-esnet-network-map-3-1-0-and-mapgl, TASK-020, TASK-026, TASK-046
- **guide**: GUIDE-adding-a-service, GUIDE-agent-compute, GUIDE-agent-worker-rules, GUIDE-alerts, GUIDE-charcoal-titanium-the-shared-design-system-and-each-service, GUIDE-ci-runners-the-pool-the-publication-process-rebuild-and-capa, GUIDE-claude-rc, GUIDE-disposable-vm, GUIDE-engineering-orchestration, GUIDE-firewall-log-pipeline, GUIDE-forgejo-backup, GUIDE-garage, GUIDE-handoff, GUIDE-home-assistant-the-vm-first-sign-in-devices-backups-and-rest, GUIDE-k3s-node-preferences-and-the-return-to-the-preferred-node, GUIDE-kiosk-vm, GUIDE-local-folder, GUIDE-media-stack, GUIDE-name-resolution-on-guests, GUIDE-network-provisioning, GUIDE-openproject, GUIDE-openproject-cutover-runbook, GUIDE-openproject-migration, GUIDE-openproject-structure, GUIDE-operating-system-patching, GUIDE-operator-manual-proxmox-install, GUIDE-operator-media-preparation-mac, GUIDE-operator-procedure-p340-amt, GUIDE-operator-procedure-pve-rack, GUIDE-penpot, GUIDE-penpot-agent-sessions, GUIDE-penpot-project-onboarding, GUIDE-plane, GUIDE-plane-decommissioning, GUIDE-postgresql-backups, GUIDE-postgresql-major-version-upgrade-how-the-shared-cluster-move, GUIDE-provisioning-data-contracts, GUIDE-proxmox-backup-server-on-truenas-install-configure-register, GUIDE-proxmox-hosts, GUIDE-proxmox-installation-media, GUIDE-proxmox-ve-automated-installation, GUIDE-rack-display, GUIDE-rack-display-kiosk, GUIDE-security-dashboards, GUIDE-shared-building-blocks, GUIDE-suricata-ids-activation, GUIDE-topology-views, GUIDE-tracing-a-failed-request, GUIDE-truenas-metrics-alerts-and-apps-as-files, GUIDE-validation-guest-the-merge-gate-s-steps-units-on-pve-compute, GUIDE-vulnerability-lookup, GUIDE-wiki
- **handoff**: GUIDE-handoff
- **hardware**: ADR-018, ADR-037, DOC-infrastructure-inventory, INV-hardware-inventory-collectors-and-netbox-components, INV-new-proxmox-cluster-inventory, TASK-030, TASK-105
- **harness**: TASK-001
- **headlamp**: ADR-011, TASK-016
- **helm**: REF-helm-charts-bundled-data-services, REF-openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar, TASK-090
- **history**: GUIDE-map-history
- **home**: GUIDE-home
- **home-assistant**: GUIDE-home-assistant-the-vm-first-sign-in-devices-backups-and-rest, TASK-040
- **homepage**: GUIDE-adding-a-service, M026, REF-homepage-v2-8-0-service-widgets-credentials-each-needs, TASK-027, TASK-039, TASK-062, TASK-099, TASK-100, TASK-101
- **hubble**: ADR-019, INV-performance-audit-baseline-and-cilium-adoption-plan-2026-12, REF-cilium-1-20-5-hubble-metrics-with-source-and-destination-con, TASK-041, TASK-100
- **identity**: ADR-037, GUIDE-map-identity
- **ids**: ADR-033, ARCH-security-operations-platform, GUIDE-suricata-ids-activation, REF-pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management, REF-pfsense-suricata-syslog-ng-package-config-fields
- **incident**: INV-pve-core-outage-of-2026-12-07-resilience-assessment
- **infisical**: ADR-004, TASK-019
- **infrastructure**: GUIDE-map-infrastructure
- **ingress**: GUIDE-map-network, TASK-022
- **installation**: ADR-035, ADR-036, ARCH-connected-provisioning-design, GUIDE-provisioning-data-contracts, GUIDE-proxmox-ve-automated-installation, INV-single-provisioning-stick-feasibility-of-one-usb-medium-for, REF-proxmox-ve-9-3-automated-installation
- **inventory**: ADR-016, ADR-018, ADR-034, ADR-037, DOC-infrastructure-inventory, INV-hardware-inventory-collectors-and-netbox-components, INV-legacy-inventory, INV-new-proxmox-cluster-inventory, M000, M013, REF-ansible-core-2-21-inventory-sources-that-fail-to-parse, TASK-002, TASK-003, TASK-023, TASK-030, TASK-099, TASK-132
- **investigation**: INV-agent-orchestration-references-openai-symphony-openhands-v1, INV-ci-cd-baseline-and-runner-topology-2026-12-04, INV-engineering-audit-2026-12-executive-assessment-and-remediati, INV-engineering-audit-2026-12-part-1-repository-architecture-sdk, INV-engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe, INV-engineering-audit-2026-12-part-3-repository-presentation-doc, INV-engineering-audit-2026-12-part-4-operational-workflows-proje, INV-guest-definitions-of-the-live-roots-against-doku-tofu-module, INV-hardware-inventory-collectors-and-netbox-components, INV-infrastructure-capacity-workload-placement-and-agent-compute, INV-legacy-inventory, INV-local-ansible-roles-against-the-doku-infra-collection, INV-new-proxmox-cluster-inventory, INV-penpot-2-20-deployment-readiness, INV-performance-audit-baseline-and-cilium-adoption-plan-2026-12, INV-plane-to-openproject-migration-source-inventory-field-author, INV-pre-merge-validation-of-integration-and-recovery-scripts-aga, INV-pve-core-outage-of-2026-12-07-resilience-assessment, INV-pve-management-bootstrap, INV-remote-validation-capacity-for-merge-candidates-and-its-trus, INV-single-provisioning-stick-feasibility-of-one-usb-medium-for, INV-tooling-inventory-of-scripts-repetition-and-extraction-candi
- **ipam**: ADR-016, ADR-034, TASK-023
- **issue**: ISSUE-bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte
- **jellyfin**: GUIDE-media-stack, TASK-036
- **k3s**: ADR-006, ADR-011, ADR-019, ADR-020, GUIDE-k3s-node-preferences-and-the-return-to-the-preferred-node, GUIDE-map-services, GUIDE-openproject, GUIDE-penpot, GUIDE-plane, GUIDE-vulnerability-lookup, INV-penpot-2-20-deployment-readiness, INV-performance-audit-baseline-and-cilium-adoption-plan-2026-12, REF-k3s-v1-35-8-etcd-snapshots-to-s3-flags-credentials-on-demand, REF-kubernetes-descheduler-0-37-0-node-affinity-plugin-evictor-a, TASK-015, TASK-016, TASK-017, TASK-019, TASK-021, TASK-041, TASK-092, TASK-101
- **keepalived**: TASK-042
- **kiosk**: ARCH-kiosk-display, GUIDE-kiosk-vm, GUIDE-rack-display-kiosk, REF-grafana-kiosk-1-0-14-cage-0-2-0-and-chromium-156-for-an-unat
- **kubernetes**: ADR-006, ADR-011, GUIDE-alerts
- **layout**: TASK-006
- **ldap**: GUIDE-openproject, REF-openproject-18-0-1-ldap-and-authentik-2026-8-5-ldap-outpost
- **lead**: TASK-121
- **legacy**: ADR-007, INV-legacy-inventory
- **lmdb**: REF-garage-2-6-metadata-snapshots-layout-and-restore
- **logging**: GUIDE-tracing-a-failed-request, TASK-103
- **loki**: ARCH-security-operations-platform, GUIDE-firewall-log-pipeline, GUIDE-tracing-a-failed-request, REF-alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met, REF-loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam, TASK-020, TASK-046, TASK-103
- **lxc**: GUIDE-media-stack
- **m002**: TASK-013
- **maintenance**: TASK-105
- **make**: TASK-006
- **management**: ADR-002, ADR-009
- **map**: GUIDE-home, GUIDE-map-architecture, GUIDE-map-ci-cd, GUIDE-map-decisions, GUIDE-map-dependencies, GUIDE-map-deployment, GUIDE-map-history, GUIDE-map-identity, GUIDE-map-infrastructure, GUIDE-map-network, GUIDE-map-operations, GUIDE-map-services
- **maps**: TASK-035
- **markdown**: REF-wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it
- **mcp**: ADR-027, GUIDE-penpot, GUIDE-penpot-agent-sessions, GUIDE-penpot-project-onboarding, INV-penpot-2-20-deployment-readiness, REF-openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar, TASK-096
- **media**: GUIDE-media-stack, REF-prowlarr-indexer-proxy-and-tag-api, TASK-036
- **merge-gate**: GUIDE-validation-guest-the-merge-gate-s-steps-units-on-pve-compute, INV-pre-merge-validation-of-integration-and-recovery-scripts-aga, INV-remote-validation-capacity-for-merge-candidates-and-its-trus, TASK-090, TASK-118, TASK-119
- **migration**: ADR-001, GUIDE-agent-compute, GUIDE-openproject-migration, REF-wiki-js-3-4-requirements-container-settings-and-migration-fr, TASK-005, TASK-019, TASK-027, TASK-029, TASK-032, TASK-033, TASK-093, TASK-095
- **minio**: ARCH-data-services, REF-plane-external-s3-garage
- **modules**: INV-guest-definitions-of-the-live-roots-against-doku-tofu-module
- **monitoring**: GUIDE-wiki, TASK-037, TASK-104
- **netbox**: ADR-016, ADR-018, ADR-032, ADR-034, ADR-035, ADR-036, ADR-037, ARCH-topology-in-grafana, DOC-infrastructure-inventory, GUIDE-disposable-vm, GUIDE-provisioning-data-contracts, INV-hardware-inventory-collectors-and-netbox-components, M013, REF-netbox-4-7-rest-api-chart-8-3-107-and-the-netbox-netbox-coll, TASK-023, TASK-025, TASK-026, TASK-030, TASK-123
- **network**: ADR-019, ADR-032, ARCH-topology-in-grafana, DOC-infrastructure-inventory, GUIDE-map-network, INV-performance-audit-baseline-and-cilium-adoption-plan-2026-12, ISSUE-bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte, REF-grafana-network-topology-exporter-1-0-0-snmp-topology-discov, REF-scanopy-the-four-topology-views-as-the-reference-experience, TASK-031, TASK-041
- **nfs**: REF-proxmox-ve-9-nfs-storage-with-an-unresponsive-server, TASK-017
- **nvme**: ADR-012
- **observability**: ADR-026, ADR-032, ADR-033, ARCH-security-operations-platform, ARCH-topology-in-grafana, GUIDE-alerts, GUIDE-firewall-log-pipeline, GUIDE-name-resolution-on-guests, GUIDE-operating-system-patching, GUIDE-rack-display-kiosk, GUIDE-suricata-ids-activation, GUIDE-topology-views, GUIDE-tracing-a-failed-request, M026, REF-alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met, REF-alloy-1-22-prometheus-exporter-blackbox-target-labels-and-wh, REF-cilium-1-20-5-hubble-metrics-with-source-and-destination-con, REF-forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric, REF-grafana-13-node-graph-and-sql-expressions-for-topology, REF-grafana-network-map-panels-esnet-network-map-3-1-0-and-mapgl, REF-grafana-network-topology-exporter-1-0-0-snmp-topology-discov, REF-loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam, REF-pfsense-2-9-filterlog-format-and-remote-logging, REF-scanopy-the-four-topology-views-as-the-reference-experience, TASK-020, TASK-031, TASK-034, TASK-046, TASK-091, TASK-103, TASK-112, TASK-120, TASK-132
- **oidc**: GUIDE-penpot
- **onboarding**: GUIDE-penpot-project-onboarding
- **openproject**: ADR-027, ADR-030, ADR-031, GUIDE-agent-worker-rules, GUIDE-openproject, GUIDE-openproject-cutover-runbook, GUIDE-openproject-migration, GUIDE-openproject-structure, GUIDE-plane-decommissioning, INV-engineering-audit-2026-12-part-4-operational-workflows-proje, INV-tooling-inventory-of-scripts-repetition-and-extraction-candi, M025, REF-openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar, REF-openproject-18-0-1-ldap-and-authentik-2026-8-5-ldap-outpost, REF-openproject-18-admin-forms, REF-openproject-api-v3, TASK-092, TASK-093, TASK-094, TASK-095, TASK-096, TASK-097, TASK-100, TASK-114
- **opentofu**: ADR-003, GUIDE-disposable-vm, GUIDE-map-deployment, GUIDE-proxmox-hosts, INV-guest-definitions-of-the-live-roots-against-doku-tofu-module, REF-bpg-proxmox-0-112-shared-nfs-storage-and-download-file, TASK-006, TASK-008, TASK-014, TASK-015, TASK-017, TASK-018, TASK-122
- **operations**: GUIDE-map-operations, GUIDE-operating-system-patching, TASK-132
- **operator-procedure**: GUIDE-operator-manual-proxmox-install, GUIDE-operator-media-preparation-mac, GUIDE-operator-procedure-p340-amt, GUIDE-operator-procedure-pve-rack
- **orchestration**: ADR-021, ADR-027, ADR-030, ADR-031, GUIDE-agent-compute, GUIDE-agent-worker-rules, GUIDE-claude-rc, GUIDE-engineering-orchestration, GUIDE-openproject-cutover-runbook, INV-agent-orchestration-references-openai-symphony-openhands-v1, INV-engineering-audit-2026-12-part-4-operational-workflows-proje, M016, M025, TASK-047, TASK-096, TASK-097, TASK-121
- **overview**: DOC-project-overview
- **ownership**: ADR-022, ADR-030, ADR-034
- **packages**: ADR-021, ADR-028, ARCH-dokulab-program, M016
- **packaging**: INV-engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe
- **passthrough**: ARCH-kiosk-display, GUIDE-kiosk-vm, REF-proxmox-pci-usb-mapping-and-radeon-680m-passthrough
- **patching**: GUIDE-operating-system-patching, TASK-132
- **patroni**: ADR-013, ADR-015, GUIDE-postgresql-backups, GUIDE-postgresql-major-version-upgrade-how-the-shared-cluster-move, TASK-018, TASK-038
- **pbs**: ADR-024, ARCH-backup-and-recovery, GUIDE-proxmox-backup-server-on-truenas-install-configure-register, REF-proxmox-backup-server-4-2-unattended-installation-proxmox-ba, TASK-004
- **penpot**: GUIDE-penpot, GUIDE-penpot-agent-sessions, GUIDE-penpot-project-onboarding, INV-penpot-2-20-deployment-readiness
- **performance**: INV-ci-cd-baseline-and-runner-topology-2026-12-04, INV-engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe, INV-performance-audit-baseline-and-cilium-adoption-plan-2026-12, INV-remote-validation-capacity-for-merge-candidates-and-its-trus, TASK-028, TASK-112, TASK-118
- **pfsense**: ADR-033, ARCH-security-operations-platform, GUIDE-firewall-log-pipeline, GUIDE-suricata-ids-activation, REF-freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package, REF-pfsense-2-9-filterlog-format-and-remote-logging, REF-pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management, REF-pfsense-suricata-syslog-ng-package-config-fields
- **pgbackrest**: ARCH-backup-and-recovery, GUIDE-postgresql-backups, REF-pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro
- **phase**: ADR-004, ADR-035, ADR-036, GUIDE-map-identity, GUIDE-penpot-project-onboarding, REF-helm-charts-bundled-data-services, TASK-019, TASK-043
- **placement**: INV-infrastructure-capacity-workload-placement-and-agent-compute
- **plan**: INV-pve-management-bootstrap
- **plane**: ADR-022, ADR-027, ADR-030, ARCH-dokulab-program, GUIDE-openproject-cutover-runbook, GUIDE-plane, GUIDE-plane-decommissioning, INV-engineering-audit-2026-12-part-4-operational-workflows-proje, M025, REF-plane-external-s3-garage, TASK-089, TASK-093, TASK-095, TASK-097, TASK-098, TASK-100
- **planning**: M000, TASK-005
- **platform**: ARCH-platform
- **playwright**: GUIDE-penpot-agent-sessions
- **podman**: TASK-044
- **postgresql**: ADR-013, ADR-015, ADR-023, ARCH-backup-and-recovery, ARCH-data-services, GUIDE-openproject, GUIDE-penpot, GUIDE-postgresql-backups, GUIDE-postgresql-major-version-upgrade-how-the-shared-cluster-move, INV-performance-audit-baseline-and-cilium-adoption-plan-2026-12, REF-openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar, REF-pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro, TASK-018, TASK-038, TASK-092
- **probes**: GUIDE-tracing-a-failed-request, TASK-104
- **processes**: TASK-122
- **program**: ADR-022, ARCH-dokulab-program, GUIDE-openproject-migration, GUIDE-openproject-structure, M017, M018, M019, M020, M021, M022, M023, TASK-049, TASK-050, TASK-051, TASK-052, TASK-053, TASK-054, TASK-055, TASK-056, TASK-057, TASK-058, TASK-059, TASK-060, TASK-061, TASK-062, TASK-065, TASK-066, TASK-067, TASK-068, TASK-069, TASK-070, TASK-071, TASK-072, TASK-073, TASK-074, TASK-075, TASK-076, TASK-077, TASK-078, TASK-079, TASK-080, TASK-081, TASK-082, TASK-115, TASK-116, TASK-117
- **prometheus**: TASK-020
- **provisioning**: ADR-034, ADR-035, ADR-036, ADR-037, ARCH-connected-provisioning-design, INV-hardware-inventory-collectors-and-netbox-components, INV-single-provisioning-stick-feasibility-of-one-usb-medium-for
- **prowlarr**: REF-prowlarr-indexer-proxy-and-tag-api
- **proxmox**: ADR-002, ADR-010, ADR-020, ADR-024, ADR-035, ADR-036, ARCH-connected-provisioning-design, ARCH-kiosk-display, GUIDE-kiosk-vm, GUIDE-map-infrastructure, GUIDE-network-provisioning, GUIDE-operator-manual-proxmox-install, GUIDE-operator-media-preparation-mac, GUIDE-operator-procedure-p340-amt, GUIDE-operator-procedure-pve-rack, GUIDE-provisioning-data-contracts, GUIDE-proxmox-backup-server-on-truenas-install-configure-register, GUIDE-proxmox-hosts, GUIDE-proxmox-installation-media, GUIDE-proxmox-ve-automated-installation, INV-guest-definitions-of-the-live-roots-against-doku-tofu-module, INV-infrastructure-capacity-workload-placement-and-agent-compute, INV-new-proxmox-cluster-inventory, INV-performance-audit-baseline-and-cilium-adoption-plan-2026-12, INV-single-provisioning-stick-feasibility-of-one-usb-medium-for, ISSUE-bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte, M015, REF-bpg-proxmox-0-112-shared-nfs-storage-and-download-file, REF-proxmox-pci-usb-mapping-and-radeon-680m-passthrough, REF-proxmox-ve-9-3-automated-installation, REF-proxmox-ve-9-nfs-storage-with-an-unresponsive-server, TASK-002, TASK-013, TASK-021, TASK-028, TASK-105, TASK-106
- **publication**: ADR-029
- **pve-compute**: GUIDE-agent-compute, GUIDE-validation-guest-the-merge-gate-s-steps-units-on-pve-compute
- **pve-core**: ADR-010, TASK-013, TASK-106
- **pve-lab**: ARCH-kiosk-display
- **pve-management**: ADR-009, ADR-010, GUIDE-handoff, INV-pve-management-bootstrap, M001, TASK-007, TASK-008, TASK-040
- **pxe**: ADR-036, GUIDE-network-provisioning
- **rabbitmq**: ADR-023, ARCH-data-services
- **rebuild**: ARCH-platform, DOC-project-overview
- **records**: TASK-114
- **recovery**: ADR-020, ADR-024, ARCH-backup-and-recovery, GUIDE-plane-decommissioning, GUIDE-postgresql-backups, GUIDE-proxmox-backup-server-on-truenas-install-configure-register, INV-pre-merge-validation-of-integration-and-recovery-scripts-aga, M015, M023, TASK-004, TASK-012, TASK-042, TASK-043, TASK-044, TASK-045, TASK-046
- **redis**: ADR-023, ARCH-data-services
- **refactoring**: INV-tooling-inventory-of-scripts-repetition-and-extraction-candi
- **reference**: DOC-infrastructure-inventory, REF-alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met, REF-alloy-1-22-prometheus-exporter-blackbox-target-labels-and-wh, REF-ansible-core-2-21-inventory-sources-that-fail-to-parse, REF-bpg-proxmox-0-112-shared-nfs-storage-and-download-file, REF-cilium-1-20-5-hubble-metrics-with-source-and-destination-con, REF-claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work, REF-forgejo-17-0-1-which-workflow-files-actions-reads, REF-forgejo-17-actions-workflows-of-fork-pull-requests-need-appr, REF-forgejo-actions-17-0-artifact-actions-and-job-logs, REF-forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric, REF-forgejo-runner-13-0-0-configuration-capacity-timeouts-contai, REF-freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package, REF-garage-2-6-metadata-snapshots-layout-and-restore, REF-garage-v2-admin-api, REF-garage-web-admin-0-2-2-behind-forward-authentication, REF-grafana-13-3-1-playlist-resource-api-and-service-accounts, REF-grafana-13-node-graph-and-sql-expressions-for-topology, REF-grafana-business-charts-7-3-0-on-grafana-13-3-1, REF-grafana-kiosk-1-0-14-cage-0-2-0-and-chromium-156-for-an-unat, REF-grafana-network-map-panels-esnet-network-map-3-1-0-and-mapgl, REF-grafana-network-topology-exporter-1-0-0-snmp-topology-discov, REF-helm-charts-bundled-data-services, REF-homepage-v2-8-0-service-widgets-credentials-each-needs, REF-k3s-v1-35-8-etcd-snapshots-to-s3-flags-credentials-on-demand, REF-kubernetes-descheduler-0-37-0-node-affinity-plugin-evictor-a, REF-loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam, REF-netbox-4-7-rest-api-chart-8-3-107-and-the-netbox-netbox-coll, REF-openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar, REF-openproject-18-0-1-ldap-and-authentik-2026-8-5-ldap-outpost, REF-openproject-18-admin-forms, REF-openproject-api-v3, REF-pfsense-2-9-filterlog-format-and-remote-logging, REF-pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management, REF-pfsense-suricata-syslog-ng-package-config-fields, REF-pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro, REF-plane-external-s3-garage, REF-prowlarr-indexer-proxy-and-tag-api, REF-proxmox-backup-server-4-2-unattended-installation-proxmox-ba, REF-proxmox-pci-usb-mapping-and-radeon-680m-passthrough, REF-proxmox-ve-9-3-automated-installation, REF-proxmox-ve-9-nfs-storage-with-an-unresponsive-server, REF-renovate-45-14-1-the-run-report-reporttype-file-and-what-it, REF-scanopy-the-four-topology-views-as-the-reference-experience, REF-systemd-resolved-257-server-switching-and-routing-domains, REF-truenas-25-10-7-api-boot-pool-apps-pool-and-firmware-entries, REF-truenas-25-10-7-virtual-machine-api, REF-truenas-25-10-periodic-snapshot-and-replication-tasks, REF-vulnerability-lookup-7-3-0-deployment-feeders-api-and-metrics, REF-wiki-js-3-4-requirements-container-settings-and-migration-fr, REF-wiki-js-3-5-git-storage-navigation-and-metrics, REF-wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it, REF-windmill-1-864-schedule-failure-handling-and-the-victoriamet, REF-zed-remote-development-and-claude-code-remote-control
- **registry**: TASK-114
- **release**: TASK-110
- **releases**: INV-engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe
- **reliability**: ADR-026, GUIDE-name-resolution-on-guests, TASK-091, TASK-106
- **remote**: REF-zed-remote-development-and-claude-code-remote-control
- **remote-control**: GUIDE-claude-rc
- **renovate**: ARCH-dokulab-program, REF-renovate-45-14-1-the-run-report-reporttype-file-and-what-it
- **repository**: TASK-001
- **research**: INV-agent-orchestration-references-openai-symphony-openhands-v1
- **resilience**: INV-pve-core-outage-of-2026-12-07-resilience-assessment
- **restore**: REF-garage-2-6-metadata-snapshots-layout-and-restore, REF-k3s-v1-35-8-etcd-snapshots-to-s3-flags-credentials-on-demand
- **retention**: REF-claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work
- **retirement**: TASK-098
- **roadmap**: GUIDE-map-history, M002, M003, M004, M005, M006, M007, M008, M009, M010, M011, M012, M013, M014
- **runbook**: GUIDE-kiosk-vm, TASK-012
- **runner**: ADR-008, ADR-014, ADR-025, GUIDE-ci-runners-the-pool-the-publication-process-rebuild-and-capa, REF-forgejo-runner-13-0-0-configuration-capacity-timeouts-contai, TASK-009, TASK-014, TASK-033
- **runners**: INV-ci-cd-baseline-and-runner-topology-2026-12-04, INV-remote-validation-capacity-for-merge-candidates-and-its-trus
- **s3**: ADR-023, GUIDE-garage, REF-garage-v2-admin-api, REF-k3s-v1-35-8-etcd-snapshots-to-s3-flags-credentials-on-demand, REF-openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar, REF-pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro, REF-plane-external-s3-garage, TASK-101
- **scheduling**: GUIDE-k3s-node-preferences-and-the-return-to-the-preferred-node, REF-kubernetes-descheduler-0-37-0-node-affinity-plugin-evictor-a
- **scripts**: INV-tooling-inventory-of-scripts-repetition-and-extraction-candi
- **sdk**: ARCH-dokulab-program, INV-engineering-audit-2026-12-executive-assessment-and-remediati, INV-engineering-audit-2026-12-part-1-repository-architecture-sdk, M016, TASK-089, TASK-107, TASK-109
- **sdk-adoption**: TASK-123
- **secrets**: ADR-004, GUIDE-map-identity, TASK-011, TASK-019, TASK-043
- **secure-boot**: INV-single-provisioning-stick-feasibility-of-one-usb-medium-for
- **security**: ADR-008, ADR-025, ADR-028, ADR-033, ARCH-security-operations-platform, GUIDE-firewall-log-pipeline, GUIDE-suricata-ids-activation, GUIDE-vulnerability-lookup, INV-pre-merge-validation-of-integration-and-recovery-scripts-aga, INV-remote-validation-capacity-for-merge-candidates-and-its-trus, REF-alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met, REF-forgejo-17-actions-workflows-of-fork-pull-requests-need-appr, REF-freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package, REF-loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam, REF-pfsense-2-9-filterlog-format-and-remote-logging, REF-pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management, REF-pfsense-suricata-syslog-ng-package-config-fields, REF-vulnerability-lookup-7-3-0-deployment-feeders-api-and-metrics, TASK-048, TASK-096, TASK-102, TASK-113
- **service**: GUIDE-adding-a-service
- **service-catalog**: ADR-005
- **services**: GUIDE-map-services
- **smart-home**: GUIDE-home-assistant-the-vm-first-sign-in-devices-backups-and-rest, TASK-040
- **snmp**: REF-grafana-network-topology-exporter-1-0-0-snmp-topology-discov
- **sops**: ADR-004, TASK-011
- **sqlite**: REF-garage-2-6-metadata-snapshots-layout-and-restore
- **sso**: ADR-017, M014, TASK-026, TASK-045, TASK-102
- **state**: ADR-007, TASK-010
- **status**: DOC-project-overview
- **storage**: ADR-012, GUIDE-proxmox-hosts, GUIDE-proxmox-installation-media, INV-performance-audit-baseline-and-cilium-adoption-plan-2026-12, M023, REF-bpg-proxmox-0-112-shared-nfs-storage-and-download-file, REF-proxmox-ve-9-nfs-storage-with-an-unresponsive-server, TASK-017, TASK-105
- **strategy**: ADR-001
- **supply-chain**: ADR-028, INV-engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe, TASK-113, TASK-119
- **suricata**: ADR-033, ARCH-security-operations-platform, GUIDE-suricata-ids-activation, REF-pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management, REF-pfsense-suricata-syslog-ng-package-config-fields
- **syslog**: ADR-033, REF-freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package
- **syslog-ng**: REF-freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package, REF-pfsense-suricata-syslog-ng-package-config-fields
- **systemd**: GUIDE-claude-rc, GUIDE-penpot-agent-sessions
- **terraform**: ADR-003
- **tests**: TASK-122, TASK-123
- **theme**: GUIDE-charcoal-titanium-the-shared-design-system-and-each-service, TASK-039, TASK-129
- **tooling**: INV-tooling-inventory-of-scripts-repetition-and-extraction-candi
- **toolkit**: TASK-110
- **topology**: ADR-032, ARCH-topology-in-grafana, GUIDE-topology-views, REF-cilium-1-20-5-hubble-metrics-with-source-and-destination-con, REF-grafana-13-node-graph-and-sql-expressions-for-topology, REF-grafana-network-map-panels-esnet-network-map-3-1-0-and-mapgl, REF-grafana-network-topology-exporter-1-0-0-snmp-topology-discov, REF-scanopy-the-four-topology-views-as-the-reference-experience
- **traefik**: GUIDE-tracing-a-failed-request, REF-garage-web-admin-0-2-2-behind-forward-authentication, TASK-021, TASK-022, TASK-042, TASK-103
- **truenas**: ADR-012, ADR-024, GUIDE-forgejo-backup, GUIDE-garage, GUIDE-proxmox-backup-server-on-truenas-install-configure-register, GUIDE-proxmox-installation-media, INV-pre-merge-validation-of-integration-and-recovery-scripts-aga, M023, REF-garage-v2-admin-api, REF-helm-charts-bundled-data-services, REF-truenas-25-10-7-api-boot-pool-apps-pool-and-firmware-entries, REF-truenas-25-10-7-virtual-machine-api, REF-truenas-25-10-periodic-snapshot-and-replication-tasks, TASK-037, TASK-105
- **upgrade**: GUIDE-postgresql-major-version-upgrade-how-the-shared-cluster-move, TASK-038
- **usb**: GUIDE-operator-media-preparation-mac, INV-single-provisioning-stick-feasibility-of-one-usb-medium-for, REF-proxmox-pci-usb-mapping-and-radeon-680m-passthrough
- **valkey**: ADR-023, ARCH-data-services, GUIDE-penpot
- **vaultwarden**: TASK-032, TASK-044
- **victoriametrics**: REF-loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam, TASK-034, TASK-046
- **vision**: DOC-project-overview
- **vm**: REF-truenas-25-10-7-virtual-machine-api
- **vulnerability-lookup**: REF-vulnerability-lookup-7-3-0-deployment-feeders-api-and-metrics
- **wayland**: REF-grafana-kiosk-1-0-14-cage-0-2-0-and-chromium-156-for-an-unat
- **wiki**: ADR-029, ARCH-dokulab-program, GUIDE-wiki, INV-engineering-audit-2026-12-part-3-repository-presentation-doc, REF-wiki-js-3-4-requirements-container-settings-and-migration-fr, REF-wiki-js-3-5-git-storage-navigation-and-metrics, REF-wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it, TASK-029, TASK-035, TASK-088
- **wikijs**: ADR-029, REF-wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it, TASK-111, TASK-129
- **windmill**: ADR-005, ADR-011, ARCH-windmill-forms-for-homelab-iac, TASK-025, TASK-026
- **workers**: INV-agent-orchestration-references-openai-symphony-openhands-v1
- **workflow**: TASK-094
- **workflows**: INV-engineering-audit-2026-12-part-4-operational-workflows-proje
- **workstation**: ADR-009, GUIDE-agent-compute, GUIDE-handoff, GUIDE-local-folder, TASK-028, TASK-048, TASK-118, TASK-119, TASK-120, TASK-122
- **zed**: REF-zed-remote-development-and-claude-code-remote-control
- **zfs**: REF-truenas-25-10-periodic-snapshot-and-replication-tasks

## By component

- **application**: ADR-006, ADR-011
- **backup**: ADR-024, ARCH-backup-and-recovery
- **ci**: ADR-028
- **data-services**: ADR-023, ARCH-data-services
- **database**: ADR-013, ADR-015
- **engineering-platform**: ADR-027, ADR-029, ADR-030, ADR-031
- **execution**: ADR-008, ADR-014, ADR-025
- **identity**: ADR-017
- **infrastructure**: ADR-003
- **inventory**: ADR-016, INV-legacy-inventory
- **k3s**: ADR-019
- **kiosk**: ARCH-kiosk-display
- **netbox**: ADR-018, ADR-034, ADR-037
- **network**: ISSUE-bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte
- **observability**: ADR-032, ARCH-topology-in-grafana
- **orchestration**: ADR-005, ARCH-windmill-forms-for-homelab-iac
- **plane**: ADR-022
- **platform**: ADR-001, ADR-020, ADR-026, ARCH-platform
- **program**: ADR-021, ARCH-dokulab-program
- **proxmox**: ADR-010
- **proxmox-install**: ADR-035, ADR-036, ARCH-connected-provisioning-design
- **pve-management**: ADR-002, ADR-009, INV-pve-management-bootstrap
- **repository**: ADR-007
- **secrets**: ADR-004
- **security-operations**: ADR-033, ARCH-security-operations-platform
- **storage**: ADR-012

## By technology

- **Cilium Hubble metrics**: REF-cilium-1-20-5-hubble-metrics-with-source-and-destination-con
- **Claude Code (CLI, background sessions)**: REF-claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work
- **Forgejo Actions (forgejo-runner), actions/upload-artifact and download-artifact forks**: REF-forgejo-actions-17-0-artifact-actions-and-job-logs
- **Forgejo Actions (workflow discovery)**: REF-forgejo-17-0-1-which-workflow-files-actions-reads
- **Forgejo Actions REST API (api/v1)**: REF-forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric
- **FreeBSD syslogd, pfSense CE syslog configuration, pfSense-pkg-syslog-ng, Grafana Alloy**: REF-freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package
- **Garage (S3-compatible object store), TrueNAS community catalog app garage**: REF-garage-v2-admin-api
- **Garage (S3-compatible object store), its metadata database (LMDB through heed, or SQLite)**: REF-garage-2-6-metadata-snapshots-layout-and-restore
- **Garage web admin (garage-webadmin), Garage admin API v2, Traefik forwardAuth middleware, Authentik proxy outpost**: REF-garage-web-admin-0-2-2-behind-forward-authentication
- **Grafana (native Node Graph visualization, SQL expressions)**: REF-grafana-13-node-graph-and-sql-expressions-for-topology
- **Grafana Alloy**: REF-alloy-1-22-prometheus-exporter-blackbox-target-labels-and-wh
- **Grafana Alloy, Grafana Loki**: REF-alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met
- **Grafana HTTP API (playlist.grafana.app/v1, service accounts)**: REF-grafana-13-3-1-playlist-resource-api-and-service-accounts
- **Grafana Loki ruler, VictoriaMetrics**: REF-loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam
- **Grafana panel plugin volkovlabs-echarts-panel (Business Charts)**: REF-grafana-business-charts-7-3-0-on-grafana-13-3-1
- **Grafana panel plugins esnet-networkmap-panel and vaduga-mapgl-panel**: REF-grafana-network-map-panels-esnet-network-map-3-1-0-and-mapgl
- **Helm charts, TrueNAS apps, Phase**: REF-helm-charts-bundled-data-services
- **Homepage (gethomepage), service widgets**: REF-homepage-v2-8-0-service-widgets-credentials-each-needs
- **NetBox**: REF-netbox-4-7-rest-api-chart-8-3-107-and-the-netbox-netbox-coll
- **OpenProject Community Edition (Rails), API v3**: REF-openproject-api-v3
- **OpenProject Community Edition (Rails, Primer forms, Turbo), API v3**: REF-openproject-18-admin-forms
- **OpenProject Community Edition (Rails, fog/CarrierWave, GoodJob), Helm chart openproject, Garage admin API v2**: REF-openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar
- **OpenProject, Authentik, LDAP**: REF-openproject-18-0-1-ldap-and-authentik-2026-8-5-ldap-outpost
- **Plane Community Edition (Django, boto3), Helm chart plane-ce, Garage S3 API**: REF-plane-external-s3-garage
- **Prowlarr**: REF-prowlarr-indexer-proxy-and-tag-api
- **Proxmox Backup Server**: REF-proxmox-backup-server-4-2-unattended-installation-proxmox-ba
- **Proxmox VE**: REF-proxmox-ve-9-3-automated-installation
- **Proxmox VE storage layer (libpve-storage-perl), pvestatd, Linux NFS client**: REF-proxmox-ve-9-nfs-storage-with-an-unresponsive-server
- **Proxmox VE, QEMU, OVMF, Linux amdgpu**: REF-proxmox-pci-usb-mapping-and-radeon-680m-passthrough
- **Renovate (self-hosted, platform forgejo)**: REF-renovate-45-14-1-the-run-report-reporttype-file-and-what-it
- **Scanopy (Rust server and daemon, Svelte UI)**: REF-scanopy-the-four-topology-views-as-the-reference-experience
- **TrueNAS SCALE JSON-RPC API**: REF-truenas-25-10-7-api-boot-pool-apps-pool-and-firmware-entries
- **TrueNAS SCALE middleware, zettarepl, OpenZFS**: REF-truenas-25-10-periodic-snapshot-and-replication-tasks
- **TrueNAS middleware JSON-RPC API (WebSocket)**: REF-truenas-25-10-7-virtual-machine-api
- **Vulnerability-Lookup**: REF-vulnerability-lookup-7-3-0-deployment-feeders-api-and-metrics
- **Wiki.js**: REF-wiki-js-3-4-requirements-container-settings-and-migration-fr, REF-wiki-js-3-5-git-storage-navigation-and-metrics
- **Wiki.js front-end Markdown renderer (markdown-it 15.0.3, markdown-it-mdc 0.2.12, markdown-it-attrs 5.0.1)**: REF-wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it
- **Windmill (Community Edition), VictoriaMetrics**: REF-windmill-1-864-schedule-failure-handling-and-the-victoriamet
- **Zed remote development (SSH), Claude Code Remote Control**: REF-zed-remote-development-and-claude-code-remote-control
- **ansible-core**: REF-ansible-core-2-21-inventory-sources-that-fail-to-parse
- **bpg/proxmox OpenTofu provider, Proxmox VE storage API**: REF-bpg-proxmox-0-112-shared-nfs-storage-and-download-file
- **forgejo**: REF-forgejo-17-actions-workflows-of-fork-pull-requests-need-appr
- **forgejo-runner**: REF-forgejo-runner-13-0-0-configuration-capacity-timeouts-contai
- **grafana-kiosk, Cage, Chromium, nginx, wlr-randr, wlopm, ddcutil**: REF-grafana-kiosk-1-0-14-cage-0-2-0-and-chromium-156-for-an-unat
- **grafana/network-topology-exporter (Go, AGPL-3.0)**: REF-grafana-network-topology-exporter-1-0-0-snmp-topology-discov
- **k3s (embedded etcd), its etcd-snapshot subcommand and server options**: REF-k3s-v1-35-8-etcd-snapshots-to-s3-flags-credentials-on-demand
- **kubernetes-descheduler**: REF-kubernetes-descheduler-0-37-0-node-affinity-plugin-evictor-a
- **pfSense CE**: REF-pfsense-2-9-filterlog-format-and-remote-logging
- **pfSense-pkg-suricata (pfSense CE), Suricata**: REF-pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management
- **pfSense-pkg-suricata, pfSense-pkg-syslog-ng (pfSense CE 2.9.0)**: REF-pfsense-suricata-syslog-ng-package-config-fields
- **pgBackRest (PostgreSQL backup and restore), Garage S3 API, Patroni**: REF-pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro
- **systemd-resolved**: REF-systemd-resolved-257-server-switching-and-routing-domains

## Broken references

_None._
