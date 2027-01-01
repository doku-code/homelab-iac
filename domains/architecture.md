---
title: Infrastructure architecture
description: 'Domain: Layers, owners and the shape of the platform.'
published: true
tags:
- domain
editor: markdown
---

# Infrastructure architecture

> Layers, owners and the shape of the platform. Documents whose front matter names one of: `architecture`, `bootstrap`, `dependencies`, `overview`, `platform`, `strategy`, `type:architecture`, `type:overview`, `vision`. [All domains](/domains)

| Document | Type | Status | Summary |
|----------|------|--------|---------|
| [Architecture map](/docs/hubs/architecture-map) | map | current | How the pieces fit: the layers from the hardware to the applications, and which tool owns which concern. |
| [Dependency map](/docs/hubs/dependency-map) | map | current | What needs what to run, the order in which the platform starts, and the order in which it was built. |
| [Backup and recovery](/docs/architecture/backup-and-recovery) | architecture | current | Per service: data, backup mechanism, consistency, restore and its order, state, and whether a copy outside backup-pool is needed; the one-disk failure domain; follow-ups |
| [Connected provisioning design](/docs/architecture/connected-provisioning-design) | architecture | draft | Draft with ADR-035 (#1237): reuse matrix, modes A and B on one backend, protocol, what the machine may ask, threats, failures, what is stored where and what is new |
| [Data services: inventory and consolidation](/docs/architecture/data-services) | architecture | current | Every database, cache, broker and object store in the homelab: version, owner, consumers, data, backup, external-service support, security boundary and the ADR-023 recommendation. |
| [DokuLab engineering program](/docs/architecture/dokulab-program) | architecture | current | Roadmap, repositories, package contracts, milestones, acceptance scenarios and the registry of actual repositories, packages, versions and consumers of the DokuLab program. |
| [Kiosk display: handing pve-lab's graphics adapter to the kiosk VM](/docs/architecture/kiosk-display) | architecture | current | The rack display's hand-over: the Radeon 680M's two functions given to the kiosk VM at start, alternatives, trial list, the module's passthrough inputs, the decision text |
| [Security operations platform: Suricata on pfSense as a passive IDS, everything else outside](/docs/architecture/security-operations-platform) | architecture | active | Directive AG phase 1: Suricata as a passive IDS on pfSense's LAN, EVE via syslog-ng over TCP to Alloy and Loki; interface choice, visibility limits, IPv4/IPv6, duplicates, forwarding options. |
| [Target homelab platform architecture](/docs/architecture/platform) | architecture | current | Layers and owners of the rebuilt homelab: Proxmox cluster, k3s, Headlamp, external NVMe storage via CSI, PostgreSQL/Patroni, Phase, Argo CD, Windmill, runner; TrueNAS for backups. |
| [Topology in Grafana](/docs/architecture/topology-in-grafana) | architecture | draft | Four-layer topology in Grafana: sources per layer, NetBox as the model projected into VictoriaMetrics, confidence and freshness, the Business Charts view, discovery safety, work packages. |
| [Windmill forms for homelab-iac](/docs/architecture/windmill-forms-for-homelab-iac) | architecture | draft | Design of the Windmill forms over the repository's versioned entry points: catalog, layout, fields, result page, boundaries, mocks, open questions (WP #359). |
| [ADR-001: Rolling infrastructure rebuild](/docs/decisions/adr-001-rolling-infrastructure-rebuild) | decision | accepted | Rebuild service by service using the running homelab to provision its replacement; no big-bang rebuild, no full hardware duplication. |
| [ADR-002: pve-management as a standalone host](/docs/decisions/adr-002-pve-management-standalone-host) | decision | superseded | The fresh Proxmox host pve-management stays outside the compute cluster and runs only management VMs (IaC toolchain, runner, later Windmill/Phase). |
| [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) | decision | accepted | The first OpenTofu applies on pve-management run from the workstation through approval-gated Make targets; CT301 never holds Proxmox credentials nor applies; a trusted runner comes later. |
| [Engineering audit 2026-12, part 1: repository architecture, SDK adoption and duplicate implementations](/docs/investigations/engineering-audit-2026-12-part-1-repository-architecture-sdk) | investigation | current | Inventory, six-stage adoption matrix, libraries without consumers, duplicate implementations and ownership boundaries of the DokuLab packages against homelab-iac, 2026-12-07. |
| [pve-management bootstrap — readiness and implementation plan](/docs/investigations/pve-management-bootstrap) | investigation | current | Readiness, exact API privileges, SSH/TLS/state decisions, proposed VM values and the next step for provisioning mgmt-control-01 on pve-management; nothing applied. |
| [homelab-iac — project vision and overview](/docs/project-overview) | overview | current | Authoritative vision, rolling-rebuild strategy, target stack and roadmap M000-M012, current status, confirmed decisions vs pending technical choices; read first. |
