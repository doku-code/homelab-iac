---
title: Kubernetes and GitOps
description: 'Domain: The k3s cluster and what Argo CD keeps in it.'
published: true
tags:
- domain
editor: markdown
---

# Kubernetes and GitOps

> The k3s cluster and what Argo CD keeps in it. Documents whose front matter names one of: `argocd`, `etcd`, `flux`, `gitops`, `headlamp`, `helm`, `k3s`, `kubernetes`. [All domains](/domains)

| Document | Type | Status | Summary |
|----------|------|--------|---------|
| [Deployment map](/docs/hubs/deployment-map) | map | current | What deploys what: the OpenTofu root of each guest, the playbook that configures it and the Argo CD application of each service. |
| [Service catalog](/docs/hubs/service-catalog) | map | current | Every service of the platform: its site, where it runs, what signs people in and where its data lives. |
| [OpenProject 18.0.1 Helm chart 15.0.0 external PostgreSQL Garage MCP](/docs/reference/external/openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar) | api-reference | current | OpenProject 18.0.1 and chart 15.0.0 under Argo CD: pins, lookup values, external PostgreSQL and extensions, S3 on Garage, editions, MCP, API v3, sizing; sourced, UNVERIFIED marked |
| [Target homelab platform architecture](/docs/architecture/platform) | architecture | current | Layers and owners of the rebuilt homelab: Proxmox cluster, k3s, Headlamp, external NVMe storage via CSI, PostgreSQL/Patroni, Phase, Argo CD, Windmill, runner; TrueNAS for backups. |
| [ADR-005: Windmill over a versioned service catalog](/docs/decisions/adr-005-windmill-service-catalog) | decision | accepted | Each service declares a service.yaml catalog entry whose input schema drives a Windmill form; Windmill triggers versioned workflows and never replaces OpenTofu, Ansible or Forgejo. |
| [ADR-006: Compose first, Kubernetes later](/docs/decisions/adr-006-compose-first-kubernetes-later) | decision | superseded | Applications run as Compose projects on VMs; k3s with Argo CD is a future option. Supersedes the legacy K3s/Flux-first direction. |
| [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) | decision | accepted | New applications run on k3s (OpenTofu VMs, Ansible bootstrap, embedded etcd); Argo CD reconciles them from Forgejo; Headlamp is the Kubernetes UI; Windmill automates workflows. Supersedes ADR-006. |
| [ADR-014: Dedicated Forgejo deployment runner](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner) | decision | accepted | A runner VM created with OpenTofu and configured with Ansible runs approved OpenTofu, Ansible, k3s and Helm jobs with scoped credentials; CT301 stays validation-only. Amends ADR-008. |
| [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) | decision | accepted | Operator decision 2026-11-17: the shared PostgreSQL platform is three Patroni VMs outside k3s with etcd and a virtual IP, not an operator inside k3s. |
| [ADR-019 — Cilium is the pod network of the k3s cluster: native routing, kube-proxy replaced, installed by the k3s role](/docs/decisions/adr-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing) | decision | accepted | Cilium 1.20 replaces Flannel, k3s' policy controller and kube-proxy on doku-lab; the k3s role owns the chart, Argo CD only what needs a working network |
| [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) | decision | accepted | Phase, observability, Forgejo, Authentik and Vaultwarden move to one guest each on Proxmox; an edge proxy pair with a shared address fronts every name outside k3s; Traefik in k3s keeps the names of k… |
| [Alerts: what fires, what to read first](/docs/guides/alerts) | guide | current | What the alerts added after the 2026-12-07 outage mean and what to read first, the inhibitions, Kubernetes rules without kube-state-metrics, the safe delivery test, the platform's own metrics. |
| [Charcoal Titanium](/docs/guides/charcoal-titanium-the-shared-design-system-and-each-service) | guide | current | The design tokens, the preview, what each service takes from them and how, how to change, deploy and undo a theme. |
| [k3s node preferences and the return to the preferred node](/docs/guides/k3s-node-preferences-and-the-return-to-the-preferred-node) | guide | current | Where each application workload prefers to run, how to read and change a preference, how to pause the descheduler, and what the lead checks at rollout. |
| [OpenProject Community Edition](/docs/guides/openproject) | guide | current | OpenProject 18.0.1 CE on k3s via Argo CD: shared PostgreSQL, Garage, Phase secrets, Authentik identity over LDAPS (ADR-017 exception), live checklist, backup, rollback (TASK-092) |
| [Penpot](/docs/guides/penpot) | guide | current | Penpot 2.20.0 on k3s (chart 1.17.0): shared PostgreSQL, Garage, own Valkey, Authentik OIDC, no SMTP; runbook with the compatibility check (#683) |
| [Plane Community Edition on k3s](/docs/guides/plane) | guide | archived | Plane CE in k3s: deployment, sign-in, backups, and the program in Plane: projects, states, ownership, reconciliation, events, the worker broker, messages, promotion, recovery. |
| [PostgreSQL major-version upgrade](/docs/guides/postgresql-major-version-upgrade-how-the-shared-cluster-move) | guide | current | What make postgresql-upgrade does, what it leaves behind, how to go back, and what the move from 17 to 18 on 2026-11-27 showed. |
| [Vulnerability-Lookup](/docs/guides/vulnerability-lookup) | guide | draft | Vulnerability-Lookup 7.3.0 on k3s (#543): placement, image, feeders, sizes, deployment, feed-freshness alerts, backup, CVE resolution for enrichment (unknown is never zero) |
| [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) | investigation | current | Authoritative read-only audit of the new doku-lab cluster (pve-management, pve-core, pve-infra, new pve-lab .16): membership, hardware, NVMe, network, guests, capacity, placement. |
| [Penpot 2.20.0 deployment readiness](/docs/investigations/penpot-2-20-deployment-readiness-chart-1-17-mcp-and-data-services) | investigation | current | Penpot 2.20.0 and chart penpot-1.17.0: versions, dependencies, MCP architecture (a connected browser tab is required), chosen values for #683, one Valkey exception |
| [Performance audit, baseline and Cilium adoption plan (2026-12-01)](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12) | investigation | current | Measured audit of hosts, Proxmox, network, storage, PostgreSQL, k3s and monitoring on 2026-12-01: findings by severity, the performance baseline to compare against, and the plan to replace Flannel wi… |
| [Helm charts and TrueNAS apps: bundled data services and external-service settings](/docs/reference/external/helm-charts-and-truenas-apps-bundled-data-services) | library-reference | current | Chart values that switch on bundled databases, caches, brokers and object stores, their defaults and external settings; what the TrueNAS apps and Phase bundle. |
| [Kubernetes descheduler 0.37.0: node affinity plugin, evictor and limits](/docs/reference/external/kubernetes-descheduler-0-37-0-node-affinity-plugin-evictor-a) | library-reference | current | What descheduler v0.37.0 does with preferred node affinity, what nodeFit checks, the evictor's protections and limits, and the gaps the gate covers. |
| [Wiki.js 3.5: Git storage pull, navigation menus, guest access and the metrics endpoint](/docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics) | library-reference | current | Wiki.js 3.5.0 from its source: what a pull applies, ignored dotfiles, menus, guests denied, metrics, and how the page list, one page, its source and its stored render are read. |
| [homelab-iac — project vision and overview](/docs/project-overview) | overview | current | Authoritative vision, rolling-rebuild strategy, target stack and roadmap M000-M012, current status, confirmed decisions vs pending technical choices; read first. |
