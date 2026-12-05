---
title: M010 — Rolling application migration
description: Applications move one at a time to k3s with their data, secrets and databases, are validated, cut over, and the old workloads retired; freed hosts join the cluster.
published: true
tags:
- milestone
- active
- roadmap
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-11-12T00:00:00.000Z'
---

# M010 — Rolling application migration

> **ID:** M010 · **Type:** milestone · **Status:** active · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [9d2ad357bb91](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/9d2ad357bb9166d2de20370bae6d851b61457b4f/milestones/M010-rolling-application-migration.md) · `milestones/M010-rolling-application-migration.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M010-rolling-application-migration.md)
>
> **Related:** [Target homelab platform architecture](/docs/architecture/platform) · [homelab-iac — project vision and overview](/docs/project-overview) · [ADR-001: Rolling infrastructure rebuild](/docs/decisions/adr-001-rolling-infrastructure-rebuild) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [TASK-003 — Service dependency, network/DNS and data/backup map](/tasks/task-003-service-dependency-and-data-map) · [TASK-005 — Migration order and bootstrap credential requirements](/tasks/task-005-migration-order-and-bootstrap-credentials) · [TASK-020 — Lean observability: Prometheus, Loki, Grafana and Alloy](/tasks/task-020-lean-observability-prometheus-loki-grafana-and-alloy) · [TASK-022 — Edge migration: certificates, Caddy sites on Traefik, AdGuard as code](/tasks/task-022-edge-migration-certificates-caddy-sites-on-traefik-adguard-a) · [TASK-027 — Homepage on k3s behind Authentik, rearranged for the doku-lab cluster, with a new widget data API](/tasks/task-027-homepage-on-k3s-behind-authentik-rearranged-for-the-doku-lab) · [TASK-029 — Wiki.js 3 on k3s showing this repository's documentation](/tasks/task-029-wiki-js-3-on-k3s-showing-this-repository-s-documentation) · [TASK-031 — Switch port counters over SNMP in Prometheus and Grafana](/tasks/task-031-switch-port-counters-over-snmp-in-prometheus-and-grafana) · [TASK-032 — Vaultwarden on k3s with its vault in the shared PostgreSQL](/tasks/task-032-vaultwarden-on-k3s-with-its-vault-in-the-shared-postgresql) · [TASK-033 — Clean CI runner ci-runner-01 on the new cluster, replacing CT301](/tasks/task-033-clean-ci-runner-ci-runner-01-on-the-new-cluster-replacing-ct) · [TASK-034 — VictoriaMetrics replaces Prometheus; vmalert evaluates the rules](/tasks/task-034-victoriametrics-replaces-prometheus-vmalert-evaluates-the-ru) · [TASK-035 — Documentation maps: hub pages generated from the repository and a wiki with a curated sidebar](/tasks/task-035-documentation-maps-hub-pages-generated-from-the-repository-a) · [TASK-036 — Media stack on pve-infra: Jellyfin, Seerr, Radarr, Sonarr, Prowlarr and qBittorrent on a Compose VM](/tasks/task-036-media-stack-on-pve-infra-jellyfin-seerr-radarr-sonarr-prowla) · [TASK-037 — TrueNAS under management: metrics in Grafana, apps as code, housekeeping](/tasks/task-037-truenas-under-management-metrics-in-grafana-apps-as-code-hou) · [TASK-039 — Charcoal Titanium: one design system for the services' interfaces](/tasks/task-039-charcoal-titanium-one-design-system-for-the-services-interfa) · [TASK-040 — Home Assistant OS on pve-management: a dedicated VM for home automation](/tasks/task-040-home-assistant-os-on-pve-management-a-dedicated-vm-for-home) · [M009 — Argo CD and Windmill](/milestones/m009-argocd-windmill)

## Objective

Migrate the legacy services and reclaim their hardware.

**Completion criterion:** Applications move one at a time to k3s with their data, secrets and databases, are validated, cut over, and the old workloads retired; freed hosts join the cluster.

## Scope

In scope:

- Per workload: deployment definition, Kubernetes resources, NVMe-backed PVCs, data migration, database and secrets, validation, cutover, retirement
- Observability (Prometheus, Loki, Grafana) deployed when the first migrated applications need it
- Reclaimed hosts: reinstall, join, add k3s and storage capacity

Out of scope:

- Destroying an original before its replacement works

## Expected deliverables

- Per-service migration records

## Dependencies

- M009

## Acceptance criteria

- [x] At least one legacy service migrated and its old workload retired
- [ ] A reclaimed host joined through the M002 procedure

## Verification evidence

| Criterion | Command / check | Result | Date |
|-----------|-----------------|--------|------|
| Legacy service migrated, old workload retired | [TASK-027](/tasks/task-027-homepage-on-k3s-behind-authentik-rearranged-for-the-doku-lab), [TASK-029](/tasks/task-029-wiki-js-3-on-k3s-showing-this-repository-s-documentation) | Homepage and the wiki run on k3s under Argo CD behind Authentik; CT201 and CT202 are stopped (kept, not deleted). The applications hosted on TrueNAS are outside this milestone by the operator's decision of 2026-11-20 | 2026-11-20 |
| Reclaimed host joined | | not started: the old host still runs the legacy Caddy, Vaultwarden, the Tailscale routers and the migration runner | |

## Completion summary

_Not completed._
