---
title: Grafana network-topology-exporter 1.0.0 — SNMP topology discovery
description: 'Evaluated from source at 0929bc56: LLDP/CDP/FDB/routing walks over SNMP, edge_info metrics, snapshot, one-sided links dropped every third cycle; not adopted here (switch has no LLDP-MIB as measured).'
published: true
tags:
- library-reference
- current
- reference
- external
- observability
- network
- topology
- snmp
editor: markdown
date: '2026-12-12T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Grafana network-topology-exporter 1.0.0 — SNMP topology discovery

> **ID:** REF-grafana-network-topology-exporter-1-0-0-snmp-topology-discov · **Type:** library-reference · **Status:** current · **Updated:** 2026-12-12 · **Source:** Homelab/homelab-iac · commit [5b236d3876a6](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/5b236d3876a6751116abdbce8f4d341f26134e5e/docs/reference/external/grafana-network-topology-exporter-1-0-0-snmp-topology-discov.md) · `docs/reference/external/grafana-network-topology-exporter-1-0-0-snmp-topology-discov.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/grafana-network-topology-exporter-1-0-0-snmp-topology-discov.md)

## Purpose

The operator named this exporter as the primary candidate for automatic network discovery (work package #425, design:
[topology in Grafana](/docs/architecture/topology-in-grafana), [ADR-032](/docs/decisions/adr-032-topology-in-grafana-netbox-is-the-model-live-metrics-the-sta)).
This page records what it does, read from its source and documentation, and why it is not adopted for this site now.

## Usage in this project

**Not deployed.** Not adopted while the switch answers no neighbour or forwarding table over SNMP (measured in
TASK-031; confirmed 2026-12-12: every LLDP-MIB, BRIDGE-MIB, Q-BRIDGE and ifXTable walk returns `authorizationError`
to the existing read user). Re-evaluate if the switch ever serves those tables.

## Key APIs

What it is \[verified: README, CHANGELOG, LICENSE\]:

- A standalone Go exporter that "discovers network topology over SNMP — walking LLDP, CDP, BGP, OSPF, FDB, IS-IS, and
  MPLS-TE tables". v1.0.0 on 2026-06-18, "initial release under the Grafana organization"; config schema, metric
  names, flags, snapshot format and federation API are declared semver-stable from 1.0.0. No release after 1.0.0 in
  `CHANGELOG.md` (`[Unreleased]` empty).
- Licence **AGPL-3.0**. Images on GHCR (multi-arch, cosign keyless signed), offline tarball, Helm chart, Kustomize.
- No panel of its own. Its test-harness dashboard draws the graph with Grafana's native **Node Graph** and builds the
  node frame with a **SQL expression**; the README of `dashboards/test-harness/` says that without SQL expressions
  "that panel renders no data" and "there is currently no transform-only fallback".

Discovery modules (README, `internal/discovery/*`) \[verified: source\]:

| Module | MIB walked | Precedence rank (lower wins) | Note |
|---|---|---|---|
| LLDP | LLDP-MIB `1.0.8802.1.1.2` (`lldpLocPortTable`, `lldpRemTable`) | 2 | "preferred source when available" |
| CDP | CISCO-CDP-MIB | 3 | Cisco only |
| FDB | BRIDGE-MIB `dot1dTpFdbTable`, `dot1dBasePortTable`; Q-BRIDGE `dot1qTpFdbTable`, `dot1qVlanCurrentTable` | 4 | a MAC learned alone on a port; resolved to a device through ARP (`modules.arp`) or LLDP chassis MAC, else dropped |
| IS-IS, OSPF, BGP, MPLS-TE | routing MIBs | 5–8 | not applicable here (no routing protocol runs) |

Every target must also answer the system group (`sysDescr`, `sysName`, `sysUpTime`, `sysObjectID`).

Output \[verified: `docs/metrics.md`, `internal/metrics`\]:

| Series | Labels |
|---|---|
| `network_topology_device_info` = 1 | `device_id`, `vendor`, `model`, `os_version`, `site` |
| `network_topology_edge_info` = 1 | `src_device`, `src_port`, `dst_device`, `dst_port`, `discovery_proto`, `link_kind` (`ethernet`, `ip`, `mpls-te`, `logical`), `direction` (`bidirectional`, `unidirectional`) |
| `network_topology_graph_stale` | 1 while the startup snapshot is served |
| about 50 operational series | cycle duration, walks by outcome, walker outcome (`mib_unimplemented`, `no_neighbours`, …) |

Confidence (`high`, `medium`, `low`) and adjacency exist in the model but are **deliberately not labels** of
`edge_info` (comment on `discovery.Edge`); they appear only in OTLP attributes and the YANG output. "No metric uses a
raw IP address or free-form text as a label value."

Configuration that bounds it (`config/example.yaml`, `internal/config`) \[verified: source\]: `discovery.interval`
(default 60 s), `timeout_per_device` (10 s), `parallelism` (32), `cycle_budget_fraction` (0.8),
`per_target_pdu_rate_per_second` (0 = unlimited), `scope.cidr_allow_list` ("hard allow-list … never polled" outside),
`target_overrides` (modules per CIDR), `targets` (explicit list), per-module enable flags, SNMPv2c/v3 credential
profiles with environment indirection.

## Gotchas

- **A link seen from one end only is removed every third cycle while it is still seen.** `graph.AgeUnconfirmed`
  (`internal/graph/graph.go`) increments the counter of a unidirectional edge on every cycle it is observed and
  expires it at `unconfirmed_link_ttl_cycles` (default 3, minimum 1); `RunCycle` (`internal/app/cycle.go`) drops it
  from that cycle's graph and the counter starts again. A link becomes bidirectional only when both endpoint devices
  are polled and report it (`Reconcile`: `len(g.sides) >= 2`). Here only the switch could be polled (the Proxmox
  hosts, TrueNAS and pfSense run no SNMP agent), so every edge would be unidirectional and would vanish one cycle in
  four unless the TTL is raised to a large number. \[verified: source; inferred: the effect on this site\]
- **No carry-over for a failed device.** Each cycle's graph is built from that cycle's successful walks
  (`RunCycle`); a timed-out walk of the only switch publishes an empty edge set for that cycle (only an oversized
  graph keeps the previous one, `publish` in `internal/app/loop.go`). The snapshot protects restarts, not failed
  cycles. Last-known-good has to be done at query time (`last_over_time`). \[verified: source\]
- **The SQL-expression dashboard is not needed to use the metrics**; any panel can read `edge_info`, but the shipped
  Node Graph dashboard needs SQL expressions (see the Node Graph reference).
- Out-of-scope LLDP neighbours are counted and logged, never polled.
- Resource figures are for the `/metrics` render only (`docs/operator/scale.md`: 5,000 edges, 97 ms, 1.9 MB on a
  2-core laptop CPU); no memory or CPU figure for the process at a few devices is published \[unverified for this size:
  expected small\].

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-11 | Shallow clone of `main` (commit `0929bc56`, 2026-06-18); read `README.md`, `CHANGELOG.md`, `ROADMAP.md`, `LICENSE`, `config/example.yaml`, `docs/metrics.md`, `docs/supported-platforms.md`, `docs/operator/scale.md`, `dashboards/test-harness/README.md`, `internal/discovery/discovery.go`, `internal/graph/graph.go`, `internal/app/cycle.go`, `internal/app/loop.go`, `internal/config/{types,defaults,validate}.go` | As above. Nothing built or run. |
| 2026-12-11 | `services/observability/snmp.yml` and TASK-031 | The switch answers only the system group and `ifTable`: "no address table, no neighbour table" (measured 2026-11-22; the exact OIDs tried are not recorded) |
| 2026-12-12 | Read-only SNMPv3 bulk walks by the lead with the existing read user (OIDs in the design document) | sysObjectID `1.3.6.1.4.1.55062.31`; `system` and `ifTable` answer; LLDP-MIB, LLDP-V2, BRIDGE-MIB, Q-BRIDGE, ifXTable, `dot3adAggPortTable`: `authorizationError`; vendor tree: no row. The exporter's LLDP and FDB modules would find nothing on this switch |
