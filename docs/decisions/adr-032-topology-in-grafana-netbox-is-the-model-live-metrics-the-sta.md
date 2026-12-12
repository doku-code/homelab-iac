---
title: 'ADR-032 — Topology in Grafana: NetBox is the model, live metrics the state, Business Charts the view'
description: Topology layers projected from NetBox and Git as bounded info series, joined with live metrics, drawn by the installed Business Charts panel; the topology exporter not adopted for now.
published: true
tags:
- decision
- proposed
- observability
- topology
- grafana
- netbox
- network
editor: markdown
date: '2026-12-12T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# ADR-032 — Topology in Grafana: NetBox is the model, live metrics the state, Business Charts the view

> **ID:** ADR-032 · **Type:** decision · **Status:** proposed · **Updated:** 2026-12-12 · **Source:** Homelab/homelab-iac · commit [5b236d3876a6](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/5b236d3876a6751116abdbce8f4d341f26134e5e/docs/decisions/ADR-032-topology-in-grafana-netbox-is-the-model-live-metrics-the-sta.md) · `docs/decisions/ADR-032-topology-in-grafana-netbox-is-the-model-live-metrics-the-sta.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-032-topology-in-grafana-netbox-is-the-model-live-metrics-the-sta.md)
>
> **Related:** [Topology in Grafana](/docs/architecture/topology-in-grafana) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f) · [ADR-018 — NetBox holds the physical inventory: Git says what a device is, machines report their hardware, people place it](/docs/decisions/adr-018-netbox-holds-the-physical-inventory-git-says-what-a-device-i) · [ADR-019 — Cilium is the pod network of the k3s cluster: native routing, kube-proxy replaced, installed by the k3s role](/docs/decisions/adr-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [Grafana network-topology-exporter 1.0.0 — SNMP topology discovery](/docs/reference/external/grafana-network-topology-exporter-1-0-0-snmp-topology-discov) · [Grafana Business Charts 7.3.0 on Grafana 13.3.1](/docs/reference/external/grafana-business-charts-7-3-0-on-grafana-13-3-1)

## Context

The operator asked (directive of 2026-12-11, work packages #421, #422, #425) for Scanopy's four topology views
(physical, logical, workloads, applications) inside Grafana, maintained automatically, with no invented
relationship, no custom plugin or backend unless existing options are shown insufficient, no weakened security, and
grafana/network-topology-exporter evaluated first.

What exists: one managed switch that answers SNMPv3 only for its system group and interface table (read 2026-12-12:
every LLDP, bridge, VLAN and `ifXTable` walk returns `authorizationError` to the existing read user) but announces itself by LLDP on every port; a read-only listener
(`scripts/host-facts.py`) that records what each Proxmox host hears into NetBox as `observed` cables every 15
minutes; NetBox as inventory (ADR-016, ADR-018) with devices, VMs, prefixes and cables; Git declaring routes,
databases and buckets; VictoriaMetrics with the live state; Grafana 13.3.1 with one signed panel plugin, Business
Charts. Design and evidence: [Topology in Grafana](/docs/architecture/topology-in-grafana).

## Decision

- **Model**: NetBox (with the relationships Git declares) is the identity and relationship model. A projection step
  at the end of the existing `netbox-autosync` job pushes it to VictoriaMetrics as `homelab_topology_node_info`,
  `homelab_topology_edge_info` (bounded labels, an evidence and a confidence per edge: confirmed, observed, declared,
  inferred, unknown), per-entity last-seen times and a snapshot time, through `scripts/job_metrics.py`.
- **State**: live state is joined at query time from series already collected; the model is read with a 7-day
  `last_over_time`, so a failed refresh marks entities stale instead of removing them.
- **View**: the installed Business Charts panel draws the four views from that data with positions computed by its
  code (no force layout), containers, icons, a confidence legend, zoom, pan and escaped tooltips; native Node Graph is
  the fallback and the drill-down.
- **Discovery**: nothing new. grafana/network-topology-exporter is not adopted while the switch answers no LLDP-MIB
  or bridge table to its read user (none of them does, read 2026-12-12); if the switch's view is ever widened, the
  existing SNMP read gains those columns instead.
- Inferred relationships (same subnet) are never drawn as links; applications get observed k3s edges only after the
  bounded Hubble change (context options plus one allow-list line, its series count read for a day before use) is
  approved.

## Alternatives considered

- **grafana/network-topology-exporter** — sees only what SNMP agents report: here one switch, which answered no
  neighbour table. One-sided links are removed every third cycle by design (`AgeUnconfirmed`), a failed walk
  publishes an empty graph for that cycle, its dashboard needs SQL expressions, and it adds an AGPL-3.0 process for
  a source NetBox already holds.
- **Scanopy itself** — a second inventory with its own database and active scanning of subnets; the operator asked
  for Grafana, not an embedded product.
- **A graph database or a topology microservice** — excluded by the directive; about 210 nodes and 250 edges fit in
  about 700 series.
- **Native Node Graph as the main view** — no containers or legend, which three of the four views need; kept for
  drill-down.
- **ESnet Network Map, MapGL** — a hand-kept topology in options, or a geographic map; a second plugin for less.
- **Grafana Infinity reading NetBox's API at view time** — a new plugin and a NetBox token in Grafana, and the views
  would go blank whenever NetBox (in k3s) is down.

## Consequences

- No new service, plugin, exporter or access; the model costs about 700 series.
- The model refreshes where the autosync runs, on the operator's workstation: while it is off the model ages and is
  marked stale (alert `TopologyModelStale` after an hour); live state keeps updating.
- L2 shows the cables the hosts hear and the ones a person entered; the switch's own neighbour view, VLANs and the
  10 Gb speeds wait until the switch serves those tables to the read user (the operator's question to the switch).
- The panel code is trusted code under review, as for the Security Operations map.
- Implementation follows the work packages listed in the design; the status becomes accepted with the operator's
  decision on #425.
