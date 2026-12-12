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
| [Backup and recovery](/docs/architecture/backup-and-recovery) | current | Per service: data, backup mechanism, consistency, restore and its order, state, and whether a copy outside backup-pool is needed; the one-disk failure domain; follow-ups |
| [Data services: inventory and consolidation](/docs/architecture/data-services) | current | Every database, cache, broker and object store in the homelab: version, owner, consumers, data, backup, external-service support, security boundary and the ADR-023 recommendation. |
| [DokuLab engineering program](/docs/architecture/dokulab-program) | current | Roadmap, repositories, package contracts, milestones, acceptance scenarios and the registry of actual repositories, packages, versions and consumers of the DokuLab program. |
| [Kiosk display: handing pve-lab's graphics adapter to the kiosk VM](/docs/architecture/kiosk-display) | current | Design of the rack display's hand-over: the Radeon 680M given whole to the kiosk VM at its start, alternatives evaluated, what only a trial shows, the module gap, the operator's decision text |
| [Target homelab platform architecture](/docs/architecture/platform) | current | Layers and owners of the rebuilt homelab: Proxmox cluster, k3s, Headlamp, external NVMe storage via CSI, PostgreSQL/Patroni, Phase, Argo CD, Windmill, runner; TrueNAS for backups. |
| [Topology in Grafana](/docs/architecture/topology-in-grafana) | draft | Four-layer topology in Grafana: sources per layer, NetBox as the model projected into VictoriaMetrics, confidence and freshness, the Business Charts view, discovery safety, work packages. |
| [Windmill forms for homelab-iac](/docs/architecture/windmill-forms-for-homelab-iac) | draft | Design of the Windmill forms over the repository's versioned entry points: catalog, layout, fields, result page, boundaries, mocks, open questions (WP #359). |
