---
title: Architecture
description: 'Architecture: index of docs/architecture/ in the homelab-iac repository'
published: true
tags:
- index
editor: markdown
---

# Architecture

> Generated from the repository: [docs/architecture/](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/architecture/)

## Documents

| Document | Status | Summary |
|----------|--------|---------|
| [Backup and recovery](/docs/architecture/backup-and-recovery) | current | Where backups go (TrueNAS backup-pool), what covers each service, and the recovery order after a disaster; unencrypted for now; one disk, no off-site copy. |
| [Connected provisioning design](/docs/architecture/connected-provisioning-design) | draft | Draft with ADR-035 (#1237): reuse matrix, modes A and B on one backend, protocol, what the machine may ask, threats, failures, what is stored where and what is new |
| [Data services: inventory and consolidation](/docs/architecture/data-services) | current | Every database, cache, broker and object store in the homelab: version, owner, consumers, data, backup, external-service support, security boundary and the ADR-023 recommendation. |
| [DokuLab engineering program](/docs/architecture/dokulab-program) | current | Roadmap, repositories, package contracts, milestones, acceptance scenarios and the registry of actual repositories, packages, versions and consumers of the DokuLab program. |
| [Kiosk display: handing pve-lab's graphics adapter to the kiosk VM](/docs/architecture/kiosk-display) | current | The rack display's hand-over: the Radeon 680M's two functions given to the kiosk VM at start, alternatives, trial list, the module's passthrough inputs, the decision text |
| [Platform architecture](/docs/architecture/platform) | current | The whole system on one page: hosts today and target (pve-rack, pve-k3s-01 to 03), layers and owners, outage effects, recovery order. |
| [Security operations platform: Suricata on pfSense as a passive IDS, everything else outside](/docs/architecture/security-operations-platform) | active | Directive AG phase 1: Suricata as a passive IDS on pfSense's LAN, EVE via syslog-ng over TCP to Alloy and Loki; interface choice, visibility limits, IPv4/IPv6, duplicates, forwarding options. |
| [Topology in Grafana](/docs/architecture/topology-in-grafana) | draft | Four-layer topology in Grafana: sources per layer, NetBox as the model projected into VictoriaMetrics, confidence and freshness, the Business Charts view, discovery safety, work packages. |
| [Windmill forms for homelab-iac](/docs/architecture/windmill-forms-for-homelab-iac) | draft | Design of the Windmill forms over the repository's versioned entry points: catalog, layout, fields, result page, boundaries, mocks, open questions (WP #359). |
