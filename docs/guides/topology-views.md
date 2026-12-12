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

> **ID:** GUIDE-topology-views · **Type:** guide · **Status:** current · **Updated:** 2026-12-12 · **Source:** Homelab/homelab-iac · commit [abd21d748dc0](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/abd21d748dc00cf56c792521bd4a106c6b073f00/docs/guides/topology-views.md) · `docs/guides/topology-views.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/topology-views.md)
>
> **Related:** [Topology in Grafana](/docs/architecture/topology-in-grafana) · [ADR-032 — Topology in Grafana: NetBox is the model, live metrics the state, Business Charts the view](/docs/decisions/adr-032-topology-in-grafana-netbox-is-the-model-live-metrics-the-sta) · [Security dashboards](/docs/guides/security-dashboards)

The Grafana folder **Topology** draws the topology model as five dashboards. The model is described in the
[design](/docs/architecture/topology-in-grafana); `scripts/topology-model.py` pushes it at the end of the inventory job,
every 15 minutes. Each dashboard is one Business Charts panel, 18 rows high so that it fits a 720 px wall screen,
running `services/observability/panels/topology.js`. The dashboards link to each other and have no Homepage card.

A band at the top of each panel holds three things:
- the banner, when the model is old;
- one line saying what the layer lacks;
- the legend: the kinds with their icons, the link styles, unknown and stale.

Nothing else is drawn in that band.

| Dashboard (uid) | Shows | Lacks (the line in the band) |
|---|---|---|
| Infrastructure Overview (`topology-overview`) | the switch on top; under it one row of cards: the router, each Proxmox host holding its guests, the other devices. Every cable leaves the switch's bottom edge and ends on a card's top edge; the cables between two devices are one line | detail: the four views give it |
| Physical Network — L2 (`topology-l2`) | the switch as a faceplate (its ports in numeric order, then `mgmt`, `vlan1`), each device a card above or below its own ports, holding its ports; a cable is a line from port to port. A port with a cable is filled (grey when the cable is stale, dashed outline when declared), a free port hollow. Devices with no cable to the switch go in a card apart | VLANs (none recorded); the switch answers neither LLDP nor its bridge tables, so links are NetBox's cables, those the hosts hear marked observed; port state is not joined |
| Logical Network — L3 (`topology-l3`) | each prefix a card holding the devices and guests with an address in it, by kind (router, switch, other devices, hosts, guests), then by name. An entity in two prefixes appears in both. An empty prefix is a compact card saying "no member recorded". What has no address goes in a card apart | gateways, routes between prefixes, VLANs; membership is inferred from NetBox's addresses |
| Workloads and Virtualization (`topology-workloads`) | each Proxmox host a card holding its guests; a card for guests with no host recorded | k3s namespaces and workloads (not in the model yet) |
| Application Dependencies (`topology-applications`) | four columns, left to right: the routed names, the guests they route to, the applications without a route (database and bucket users), the data services (PostgreSQL, Garage holding its buckets). Each column is ordered to reduce crossings (barycentre, three passes, ties by name). A service with no declared link goes in a card apart ("No declared dependency"). Lines are light and slightly curved; hovering or clicking a node highlights its neighbours and dims the rest | observed traffic: everything here is declared in Git; Hubble flows wait for #428 |

## Queries

The panels send the same four instant queries to VictoriaMetrics, on the model's series only:
- `tlast_over_time(homelab_topology_node_info[7d]) == on (id) group_left max by (id) (tlast_over_time(homelab_topology_node_info[7d]))`
- the same for `homelab_topology_edge_info`
- `last_over_time(homelab_topology_last_seen_timestamp_seconds[7d])`
- `last_over_time(homelab_topology_snapshot_timestamp_seconds[7d])`

The seven-day window means a failed run empties nothing. The first two keep, per `id`, only the series pushed last: an
entity whose labels changed (a guest moved to another host) would otherwise appear twice for up to seven days. A guest
that moved is drawn only in the host its newest label set names (`parent`), although its old host's containment is still
in the window. As a last guard, the panel keeps the first of any repeated id and drops any link whose end is not drawn,
because ECharts' graph draws nothing when either happens. No live state from another exporter is joined: "state" means
current or stale.

## Encodings

- **Cards**: a rectangle with a 6 px radius, a header strip with the kind's icon, the name and the count, a quiet
  fill and a neutral outline. A stale card's outline is dashed grey. A card that is not an entity, such as "No host
  recorded", is outlined dashed.
- **Kind**: one colour and one icon (`path://`, one set) per kind: a device by its role (router, switch, host, NAS,
  access point), guest, prefix, service (PostgreSQL as a database), bucket. The legend shows each with its name.
- **Confidence of a link**: confirmed is thick and solid; observed is solid; declared is dashed; inferred is dotted.
- **Confidence of an entity**: declared is slightly faded; inferred is fainter; unknown (no relationship evidence,
  such as a route nobody resolves) is hollow with a dashed outline.
- **State**: an entity or link whose evidence is older than 45 minutes is grey, and its links are dotted. Its label
  says since when (for example `name · 2 h ago`). When the model itself is older than one hour, or missing, a red banner
  opens the band; the alert `TopologyModelStale` fires at the same threshold.
- **Text**: 12 px at least, 13 px from about 1800 px wide, 14 px on a wall screen. A cell is never lower than its text.
  Names are truncated to their cell; the full name is in the tooltip.
- **Tooltip** (the code's own formatter, every value escaped): name, kind and role, id, evidence, confidence, state,
  last seen; for a port, its cable; for a link, its two ends and ports (every cable of a collapsed pair in the
  overview); for a card, how many it holds.
- **Interaction**: hovering a node highlights its neighbours; a click keeps them highlighted until the next click on
  the background. The wheel zooms between 1× and 5× and dragging pans. A refresh keeps both.

## Layout

Positions are a pure function of three things:
- the set of ids;
- the view's configuration (`VIEWS` in `topology.js`);
- the panel's size.

There is no force layout. Inside a card, entities sit in a grid in their view's order, and a card always keeps one free
cell. The scale is the largest at which the arrangement fits the panel, between 0.6 and 1.3. For Applications, the scale
with the fewest sub-columns wins first. Spare width goes to the gaps the links cross and, in Applications, partly to the
columns.

**Limits:**
- One more entity moves only its own card's entities while that card has a free cell. When it takes the last free cell,
  the card grows by a row, and the cards after it may move.
- A new card, or a new entity outside any card, can rearrange its view.
- The L2 faceplate is drawn for the first switch with ports; another switch is an ordinary device card. Two rows of
  ports are used when one row does not fit; a device cabled to both rows then has one cable crossing the faceplate.
- In the overview, a cable between two devices of the lower row (neither of them the switch) is drawn as an arc.
- In Applications, a routed name that also uses a data service has a line across the guests' column.

## Changing a view

Edit `topology.js` (never the dashboards' `getOption`), then run `services/observability/panels/build.py`. It writes
each Topology dashboard's panel code as `const VIEW = '<view>';` followed by the file.

Then run `.venv/bin/python tests/topology-views.py`, which needs `node`. That test projects an invented site with the
live counts (116 entities, 154 links) through the real projection, then runs the code under Node at five panel sizes.
It checks that:
- every card and entity is inside the panel and below the band, and nothing overlaps;
- text is 12 px or more and names fit their cells;
- cards keep a small radius;
- links end on a node or on a card's top or bottom edge, cross no other card, and in the overview and L2 run over no
  other node;
- switch ports are in numeric order, L3 members are in kind order, and Applications has fewer crossings than
  alphabetical order;
- the band uses only the graphic elements ECharts has;
- positions do not depend on the order of the series;
- the added-guest rule holds, along with stale, unknown, the banner and escaping;
- every series is as ECharts' graph needs it (unique ids, every link between drawn nodes, nothing undefined), also
  with the seven days' leftovers (a moved guest, a link to an entity no longer pushed). With `TOPOLOGY_ECHARTS` set
  to a local copy of ECharts 5.6 (never committed, not in CI), the test also calls `setOption` on every view.

What the pages look like is checked by rendering them in Grafana.
