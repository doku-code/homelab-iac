---
title: Topology views
description: 'The Grafana folder Topology: five views drawn from the topology model (overview, L2, L3, workloads, applications), what each shows and lacks, the encodings of kind, confidence and state, the stable layout and its limits'
published: true
tags:
- guide
- current
- observability
- topology
- grafana
editor: markdown
date: '2026-12-12T00:00:00.000Z'
dateCreated: '2026-12-12T00:00:00.000Z'
---

# Topology views

> **ID:** GUIDE-topology-views · **Type:** guide · **Status:** current · **Updated:** 2026-12-12 · **Source:** Homelab/homelab-iac · commit [839f883de4e9](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/839f883de4e98bd118767a6b38754478f31895d0/docs/guides/topology-views.md) · `docs/guides/topology-views.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/topology-views.md)
>
> **Related:** [Topology in Grafana](/docs/architecture/topology-in-grafana) · [ADR-032 — Topology in Grafana: NetBox is the model, live metrics the state, Business Charts the view](/docs/decisions/adr-032-topology-in-grafana-netbox-is-the-model-live-metrics-the-sta) · [Security dashboards](/docs/guides/security-dashboards)

The Grafana folder **Topology** draws the topology model ([design](/docs/architecture/topology-in-grafana), pushed by
`scripts/topology-model.py` at the end of the inventory job every 15 minutes) as five dashboards. Each one is a single
Business Charts panel running `services/observability/panels/topology.js`, with a one-line note above it saying what
its layer lacks. The dashboards link to each other. They have no Homepage card.

| Dashboard (uid) | Shows | Lacks (the line on the page) |
|---|---|---|
| Infrastructure Overview (`topology-overview`) | devices by tier (router, switch, the rest), Proxmox hosts as boxes holding their guests, cables collapsed to one line per pair of devices | detail: the four views give it |
| Physical Network — L2 (`topology-l2`) | each device as a box holding its ports; cables from port to port | VLANs (none recorded); the switch answers neither LLDP nor its bridge tables, so links are NetBox's cables, those the hosts hear marked observed |
| Logical Network — L3 (`topology-l3`) | each prefix as a box holding the devices and guests with an address in it (an entity in two prefixes appears in both); a box for those in no prefix | gateways, routes between prefixes, VLANs; membership is inferred from NetBox's addresses |
| Workloads and Virtualization (`topology-workloads`) | each Proxmox host holding its guests; a box for guests with no host recorded | k3s namespaces and workloads (not in the model yet) |
| Application Dependencies (`topology-applications`) | services that are routed or use something (left), the guests the edge routes to (middle), PostgreSQL and Garage holding its buckets (right); route and uses links | observed traffic: everything here is declared in Git; Hubble flows wait for #428 |

## Queries

The four panels send the same four instant queries to VictoriaMetrics, on the model's series only:
`tlast_over_time(homelab_topology_node_info[7d])` and `…edge_info…`, each kept only where it equals the newest for its `id` (`== on (id) group_left max by (id) (…)`: an entity whose labels changed, a guest moved to another host, would otherwise appear twice for up to seven days, and ECharts refuses a graph with two nodes of one id),
`last_over_time(homelab_topology_last_seen_timestamp_seconds[7d])` and
`last_over_time(homelab_topology_snapshot_timestamp_seconds[7d])`. The seven-day window means a failed run empties
nothing. When an entity's label set changed within those seven days, the set pushed last is drawn, once. No live state
from another exporter is joined in this round: "state" means current or stale.

## Encodings

- **Kind**: one colour and one icon (`path://`, one set) per kind: device by role (router, switch, server, NAS,
  access point), port, guest, prefix, service (PostgreSQL as a database), bucket. Labels are the names, truncated
  to their cell; the full name is in the tooltip.
- **Confidence** (the legend filters on it): confirmed has a thick border and thick lines; observed is filled with
  solid lines; declared is slightly faded with dashed lines; inferred is fainter with dotted lines; unknown (no
  relationship evidence, for example a route nobody resolves) is hollow with a dashed outline.
- **State**: an entity or link whose evidence is older than 45 minutes is grey, and its links are dotted. The legend
  calls this "stale". When the model itself is older than one hour, or missing, a red banner says so in the top
  right; the alert `TopologyModelStale` fires at the same threshold.
- **Unconnected**: an entity without a link stands alone; nothing is invented to connect it.
- **Tooltip** (the code's own formatter, every value escaped): name, kind and role, id, evidence, confidence, state,
  last seen; for a link its two ends and its ports; for a box, how many it holds.
- **Interaction**: a click keeps a node's neighbours highlighted until the next click on the background. The wheel
  zooms between 1× and 5× and dragging pans; a refresh keeps both.

## Layout

Positions are a pure function of the set of ids, the view's configuration (`VIEWS` in `topology.js`: tiers,
containers, columns) and the panel's size. There is no force layout. Tiers go left to right, and inside a tier the boxes
are sorted by id and stack in columns. The column height is chosen so that the drawing is largest in the panel, capped at 1.4×.
Inside a box, entities sit in a grid sorted by id, and a box always keeps one free cell. One more entity therefore moves
only the entities of its own box. **Limit**: when that entity takes the box's last free cell, the box grows by one row,
and the boxes after it may move. A new box, or a new entity outside any box, can also rearrange its tier. Names are
11 px text at every scale.

## Changing a view

Edit `topology.js` (never the dashboards' `getOption`), then run `services/observability/panels/build.py`. It writes
each Topology dashboard's panel code as `const VIEW = '<view>';` followed by the file. Then run
`.venv/bin/python tests/topology-views.py`, which needs `node`. That test projects an invented site with the live counts
(116 entities, 154 links) through the real projection, then runs the code under Node at five panel sizes. It checks
that every box and entity is inside the panel, that nothing overlaps, that names fit, that positions do not depend on
the order of the series, the added-guest rule, stale, unknown, the banner and escaping. What the pages look like is
checked by rendering them in Grafana.
