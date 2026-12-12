---
id: ARCH-topology-in-grafana
title: Topology in Grafana
summary: "Four-layer topology in Grafana: sources per layer, NetBox as the model projected into VictoriaMetrics, confidence and freshness, the Business Charts view, discovery safety, work packages."
type: architecture
status: draft
importance: 3
created: 2026-12-11
updated: 2026-12-11
tags: [architecture, observability, topology, grafana, netbox, network]
component: observability
related: [ARCH-platform, ADR-016, ADR-018, ADR-019, ADR-020, ADR-032, DOC-infrastructure-inventory, REF-grafana-network-topology-exporter-1-0-0-snmp-topology-discov, REF-scanopy-the-four-topology-views-as-the-reference-experience, REF-grafana-13-node-graph-and-sql-expressions-for-topology, REF-grafana-network-map-panels-esnet-network-map-3-1-0-and-mapgl, REF-grafana-business-charts-7-3-0-on-grafana-13-3-1, REF-cilium-1-20-5-hubble-metrics-with-source-and-destination-con]
related_decisions: [ADR-016, ADR-018, ADR-032]
related_implementations: [scripts/netbox-sync.py, scripts/host-facts.py, scripts/job_metrics.py, services/observability/snmp.yml, services/observability/panels, ansible/roles/k3s/templates/cilium.yaml.j2]
---

# Topology in Grafana

Design for work package #425 (workstream A of #421): the operator's four-layer topology, Scanopy's experience inside
Grafana, from what is deployed. Decision: [ADR-032](../decisions/ADR-032-topology-in-grafana-netbox-is-the-model-live-metrics-the-sta.md).
Nothing here is deployed; the facts marked "live read" are asked from the lead (list at the end).

## Overview

**Recommendation.**

1. **Discovery: no new component now.** The physical links are already discovered, passively: the switch announces
   itself on every port (LLDP), `scripts/host-facts.py` listens on each Proxmox host's wired interfaces (35 s, no
   frame sent) and `scripts/netbox-sync.py` records each heard cable in NetBox, tagged `observed`, every 15 minutes
   (`make netbox-autosync`). Port state, speed and traffic come from the switch's existing SNMPv3 read.
2. **grafana/network-topology-exporter is not adopted while the switch answers no LLDP-MIB or bridge table over
   SNMP** (TASK-031 measured "no address table, no neighbour table"; the walks below confirm it). With the switch as
   its only SNMP target, every link would be one-sided and the exporter removes such a link every third cycle
   ([reference](../reference/external/grafana-network-topology-exporter-1-0-0-snmp-topology-discov.md)). If the walks
   show LLDP-MIB, the cheaper step is still the existing Alloy SNMP read with the LLDP columns added.
3. **Model: NetBox is the identity and relationship model** (devices, interfaces, cables, prefixes, VMs, clusters),
   with the relationships Git declares (routes, databases, buckets). A projection step in the existing autosync job
   pushes it as bounded info series to VictoriaMetrics through the existing push helper (`scripts/job_metrics.py`).
   No graph database, no new service, no new exporter.
4. **Live state is joined at query time** from series that exist: switch ports (`ifOperStatus`, `ifSpeed`,
   traffic), `up`, node_exporter, probes, `kube_pod_info`, Hubble.
5. **Every edge carries its evidence and a confidence** (confirmed, observed, declared, inferred, unknown) and a
   last-seen time; a missing refresh marks entities stale and keeps them drawn (last known good for 7 days).
6. **View: the Business Charts panel already installed and pinned** (signed, no setting weakened), ECharts `graph`
   with positions computed by the panel code from the model (no force layout, identical data gives an identical
   picture), containers drawn behind the nodes, icons, legend by confidence, zoom and pan, tooltips, filters. Native
   Node Graph stays the fallback and the drill-down.
7. **Applications**: declared edges from Git now; observed k3s edges after one bounded Hubble change (an operator
   decision). No OpenTelemetry, Tempo or Beyla: no gap shown that these do not cover.

The four layers are one graph: one set of entity ids, four filters over it, with "contains" edges joining them
(port in device, VM in host, k3s node is VM, workload on node, service runs as workload).

## Structure

### Sources per layer

Status: **now** (available), **change** (available with the named change), **no** (not available).

| Layer | Source | What it gives | Status |
|---|---|---|---|
| L2 | LLDP announced by the switch, heard on the five Proxmox hosts (`host-facts.py`), recorded in NetBox as cables tagged `observed` | host interface ↔ switch port: 6 cables (inventory of 2026-12-07) | **now** |
| L2 | NetBox cables entered by a person | pfSense `lan` ↔ port 1, access point ↔ port 3, TrueNAS `enp1s0` ↔ port 14 | **now** (declared) |
| L2 | Switch SNMPv3, `ifTable` (`services/observability/snmp.yml`) | state, speed (wraps above 4 Gb/s: 32-bit `ifSpeed`), traffic, errors of 16 ports | **now** |
| L2 | Switch LLDP-MIB `lldpRemTable`, BRIDGE-MIB / Q-BRIDGE forwarding tables | the switch's own view of its neighbours, MAC per port, VLANs | **no** as measured (TASK-031); **change** only if the walks answer: extra columns in the same read, same user |
| L2 | `ifXTable` (`ifHighSpeed`, `ifName`) | correct speed of the 10 Gb ports | **no** as measured ("no 64-bit counters"); walk to confirm |
| L2 | LLDP on TrueNAS, pfSense | their side of the cable | **no**: TrueNAS is not listened on (its cable is entered); nothing may be installed on pfSense |
| L3 | NetBox prefixes and IP addresses (`services/netbox/inventory.yaml`, the OpenTofu roots via `netbox-sync.py`) | LAN 192.168.0.0/24, the reserved ranges, pod and service networks, the tailnet; each device's and VM's address | **now** (declared) |
| L3 | pfSense node_exporter (`node_network_info`, interface state) | pfSense's interfaces and their state | **now** (observed; live read for the labels) |
| L3 | VLANs | none known; NetBox holds none | **no** (shown only if Q-BRIDGE answers; never invented) |
| L3 | Gateways, bridges | gateway of the LAN (NetBox prefix description); `vmbr0` bridges of the hosts (host facts) | **now** (declared / observed) |
| Workloads | NetBox VMs with cluster and device (from Proxmox, read-only) | which VM runs on which Proxmox host; about 32 guests | **now** (observed) |
| Workloads | `kube_pod_info` (kube-state-metrics: `node`, `namespace`, `created_by_kind`, `created_by_name`) | which workload runs on which k3s node | **now** (observed) |
| Workloads | TrueNAS apps, Docker Compose on the VMs | apps of TrueNAS; Compose stacks on the observability and edge VMs | **change**: declared from Git (`services/truenas/apps`, the roles); no live source collected |
| Applications | `ansible/vars/edge.yml` (name → backend), `ansible/vars/dns.yml` | which name reaches which backend | **now** (declared) |
| Applications | `ansible/vars/postgresql-apps.yml`, `services/garage/buckets.yaml` | which application uses the shared PostgreSQL, which uses a Garage bucket | **now** (declared) |
| Applications | Hubble `flow` with `sourceContext`/`destinationContext=workload-name\|reserved-identity` | which k3s workload talks to which (observed) | **change**: one metric's options in `cilium.yaml.j2` (operator decision, cluster-wide restart of Cilium) |
| Applications | `services/<service>/service.yaml` with declared dependencies | — | **no**: no such file exists in the repository yet (the target layout of AGENTS.md); not needed, the files above declare the same relationships |

### Identity and relationship model

**NetBox is the model** (ADR-016 and ADR-018 already make it the inventory: Git defines, machines report,
people place). The projection reads NetBox and the Git declarations and writes two info series and two numeric ones.
It never writes NetBox and never needs it to plan or apply anything.

Entity ids (stable, from names NetBox and Git already use; one namespace):

| Kind | Id | Layer |
|---|---|---|
| device | `device/<netbox device name>` (`switch`, `pfsense`, `pve-core`, `truenas`, …) | L2 |
| port | `port/<device>/<interface>` (`port/switch/15`, `port/pve-core/enp1s0np0`) | L2 |
| prefix | `prefix/<cidr>` | L3 |
| vlan | `vlan/<vid>` (only when observed) | L3 |
| vm | `vm/<netbox vm name>` | workloads |
| k3s node | the VM itself (`vm/k3s-server-01`): one entity, the k3s role is an attribute | workloads |
| namespace, workload | `ns/<namespace>`, `wl/<namespace>/<kind>/<name>` | workloads |
| service | `svc/<name>` (the name of `edge.yml`, `dns.yml`, `postgresql-apps.yml`) | applications |

Series (bounded labels only; no address, port number of traffic, or free text is a label):

```
homelab_topology_node_info{id, kind, name, layer, parent, group, evidence, confidence} 1
homelab_topology_edge_info{id, source, target, layer, kind, source_port, target_port, evidence, confidence} 1
homelab_topology_last_seen_timestamp_seconds{id} <when the evidence was last seen>
homelab_topology_snapshot_timestamp_seconds{producer="netbox-autosync"} <time of the push>
```

- `kind` of an edge: `cable` (L2), `member` (address in prefix, L3), `contains` (port in device, VM on host,
  workload on node), `route` (name to backend), `uses` (application to database or bucket), `flow` (observed
  traffic, from Hubble at query time, not pushed).
- `evidence`: `lldp-heard`, `netbox-entered`, `proxmox`, `kube-state-metrics`, `git-edge`, `git-postgresql`,
  `git-garage`, `hubble`, `switch-snmp`.
- `confidence`:
  - **confirmed**: two independent sources agree (an LLDP-heard cable also entered by a person; a declared route
    whose backend answers its probe; later, both ends of a cable reporting);
  - **observed**: one machine reported it (LLDP heard, Proxmox placement, `kube_pod_info`, Hubble);
  - **declared**: a person or Git says so (entered cable, route, database grant), nothing observed it yet;
  - **inferred**: derived by a rule (an address inside a prefix). Drawn only as membership in L3, **never as a
    link**;
  - **unknown**: an entity with no relationship evidence (a device without a cable): drawn alone, not connected.
- Ports appear only where a cable or a switch port exists; two devices on the same subnet are never connected by
  that fact.

**Size.** Nodes: 9 devices, about 30 ports, about 10 prefixes and ranges, about 32 VMs, about 20 namespaces, about 60
workloads (read live), about 45 services: about 210. Edges about 250. With `last_seen`: about 700 series, 5 % of
today's 12,929. Labels change only when the infrastructure does, so the series set is stable between pushes.

**Joins between layers** (at query time in the panel): `device` ↔ switch port by NetBox cable; Proxmox host ↔ VM
by NetBox (`vm.device`); VM ↔ k3s node by name (`kube_pod_info.node` equals the NetBox VM name; live read to
confirm); k3s workload ↔ service by the route's backend (an Ingress name) or the database's application name;
live state by `instance`/`host` labels of node_exporter and probes (live read of the label convention).

### Freshness and last known good

- The projection runs at the end of each `netbox-autosync` run (15 minutes) and pushes the whole model with one
  timestamp.
- Every query uses `last_over_time(…[7d])`: a failed run, a down workstation or a down k3s (NetBox) never empties
  the picture; the last pushed model stays drawn.
- `homelab_topology_last_seen_timestamp_seconds` per entity and edge: for observed evidence the time the machine last
  reported it (the host-facts file of that host, Proxmox's listing, the push time for declarations). The panel draws
  an entity **stale** (grey outline, dashed edges, "last seen 3 h ago" in the tooltip) when it is older than 45
  minutes (three runs) and keeps it for 7 days, then drops it. A host that did not answer this run keeps its last
  hardware facts (as `netbox-autosync` already does: "the last ones are used").
- `homelab_topology_snapshot_timestamp_seconds` older than 1 hour: an alert `TopologyModelStale` (vmalert, same
  pattern as `AutomationJobStale`), and a banner in the dashboard.
- Live state (port down, VM stopped, probe failing) is shown from its own series and is never confused with model
  staleness: a down port is red, a stale edge is grey.

### Visualization

| Option | Data | Stable layout | Groups | Icons | Interaction | Signature, cost | Verdict |
|---|---|---|---|---|---|---|---|
| **Business Charts 7.3.0** (installed, pinned) | any query; the panel code builds nodes and edges | `layout: 'none'`, positions from the code: identical data, identical picture | containers drawn as shapes behind nodes | SVG `path://` symbols, one set | `roam` zoom and pan, `emphasis.focus: 'adjacency'`, legend filters by category, own escaped tooltips, data links | signed (`community`, by Grafana), already reviewed (reference); code is trusted code in Git | **recommended** |
| Native Node Graph | nodes and edges frames; field names in the series labels | `fixedX`/`fixedY` for every node, else layered or force | none | fixed set by name | zoom, pan, context menu, data links; no legend; 200 visible nodes | built in | fallback and drill-down (one layer, one device's neighbourhood) |
| Exporter's dashboard | `network_topology_*` through a SQL expression | layered/force | none | arcs per protocol | as Node Graph | needs SQL expressions (Prometheus partial support) and the exporter | not applicable (exporter not adopted) |
| ESnet Network Map 3.1.0 | topology JSON in the panel options | hand-placed | no | no | traffic on edges | community, last release 2024-12, Grafana ≥ 9 | no: a hand-kept diagram |
| MapGL 2.13.5 | queries; geographic or "Node Graph ortho" | geographic | not documented | not documented | map | community, GPL-3.0 | no: geographic, a second plugin |

**Why Business Charts**: it is the only option that gives containers (subnets, hosts holding VMs: three of the four
views need them), a legend and a stable layout without a new plugin; it is already installed, pinned, signed and
reviewed for this Grafana, and its code is kept, built and tested in Git (`services/observability/panels/`). The
review terms of its reference apply unchanged (no outside text in an item's `name`, own escaped tooltip formatter,
code reviewed like code).

**Visual design.** Dark charcoal background (the panel's `transparent` over Grafana's dark theme), one accent per
layer, the same icon set across layers (router, switch, hypervisor, NAS, VM, k3s node, workload, database, bucket,
name). Layout by tiers, left to right: internet and pfSense, switch, Proxmox hosts and TrueNAS, VMs, k3s nodes and
workloads, services. Positions are computed from the sorted entity ids inside each container, so a new VM takes its
sorted place in its host and nothing else moves; the refresh updates colours and labels only (`setOption` with
`notMerge: false`), never positions, unless the model itself changed. Edge style by confidence: solid (confirmed),
solid thin (observed), dashed (declared), dotted grey (stale); colour by live state (port up, down, unknown) and,
in L2, by speed band as Scanopy does. Filters: layer (dashboard variable), confidence (legend), staleness, host.
Tooltips: id, evidence, confidence, last seen, live state, links to the existing dashboards (Switch, the host's,
the VM's) and to the NetBox object.

### Discovery safety

- **No new scan.** No subnet is scanned, no port probed, nothing is installed on pfSense, no firewall or routing
  change. The only discovery traffic is what runs today:
  - LLDP listening on the Proxmox hosts: passive, 35 s per host per 15-minute run (`host-facts.py` over root SSH,
    as today);
  - Proxmox API reads (GET) and NetBox API reads and writes of `netbox-autosync`, as today;
  - the switch's SNMPv3 read every 60 s (10 columns of 16 rows plus `sysUpTime`), as today.
- **Scope**: the inventory's devices and the cluster's guests only; the projection reads NetBox and files in Git.
- **The projection** runs inside the existing 15-minute job: no new interval, concurrency 1, its NetBox reads
  bounded by the job's existing timeout; it pushes about 700 samples (well under 100 kB) per run.
- **If the switch answers LLDP-MIB or Q-BRIDGE** (the walks below): add those columns to the existing module of
  `snmp.yml`, same SNMPv3 user, same 60 s, `max_repetitions` 25, `timeout` 4 s, `retries` 2 (its current settings):
  about 16 rows × a few columns, a few hundred varbinds a minute. No new access.
- **Operator decisions written as the minimum change**:
  - Hubble: replace `flow` by
    `flow:sourceContext=workload-name|reserved-identity;destinationContext=workload-name|reserved-identity` in
    `cilium.yaml.j2`, nothing else; restarts the Cilium agents once (cluster-wide).
  - No new SNMP access is asked. No LLDP agent on any device is asked (the hosts listen already; TrueNAS's and
    pfSense's cables stay entered).
  - NetBox input: none new; #206/#339 (cables and ports entered by the operator) improve L2 when done.

## Key flows

```
Proxmox hosts ──LLDP heard (host-facts.py)──┐
Proxmox API (GET) ──────────────────────────┤
Git: inventory.yaml, OpenTofu roots ────────┼─▶ netbox-sync.py (workstation timer, 15 min) ─▶ NetBox (model)
                                            │                                                   │
Git: edge.yml, dns.yml, postgresql-apps.yml, buckets.yaml ──────────────▶ topology projection ◀──┘
                                                                              │ job_metrics.push (import API)
                                                                              ▼
switch SNMPv3, node_exporter, probes, kube-state-metrics, Hubble ──▶ VictoriaMetrics ◀── homelab_topology_*
                                                                              │
                                                                 Grafana: Business Charts panel (4 views)
```

## Constraints

- No custom Grafana plugin, no Grafana setting weakened, no new panel plugin.
- No graph database, no new microservice, no new exporter process.
- NetBox is never a dependency of a plan or apply (ADR-016): only the projection reads it, and the dashboard works
  from the last pushed model when NetBox is down.
- The projection runs where the autosync runs: on the operator's workstation (the OpenTofu states and the secret
  store session are there). While the workstation is off, the model ages and is marked stale; live state keeps
  updating.
- No relationship is drawn without evidence; inferred ones never as links.

## Open questions

### Live reads for the lead (read-only)

1. **Switch, what it answers** (SNMPv3 with the `/switch` sign-in, from the observability VM or the workstation;
   `snmpbulkwalk -v3 -l authPriv … -t 4 -r 1 -Cr10 192.168.0.3 <oid>`), one per line, the answer or the error:
   - `1.3.6.1.2.1.1.2.0` (sysObjectID), `1.3.6.1.2.1.1.5.0` (sysName);
   - LLDP-MIB: `1.0.8802.1.1.2.1.3.7` (lldpLocPortTable), `1.0.8802.1.1.2.1.4.1` (lldpRemTable),
     `1.0.8802.1.1.2.1.4.2` (lldpRemManAddrTable); LLDP-V2-MIB `1.3.111.2.802.1.1.13.1.4.1`;
   - BRIDGE-MIB: `1.3.6.1.2.1.17.1.4` (dot1dBasePortTable), `1.3.6.1.2.1.17.4.3` (dot1dTpFdbTable);
   - Q-BRIDGE-MIB: `1.3.6.1.2.1.17.7.1.2.2` (dot1qTpFdbTable), `1.3.6.1.2.1.17.7.1.4.2` (dot1qVlanCurrentTable),
     `1.3.6.1.2.1.17.7.1.4.3` (dot1qVlanStaticTable), `1.3.6.1.2.1.17.7.1.4.5` (dot1qPortVlanTable);
   - IF-MIB ifXTable: `1.3.6.1.2.1.31.1.1.1.1` (ifName), `1.3.6.1.2.1.31.1.1.1.15` (ifHighSpeed);
   - the vendor tree under the enterprise number in sysObjectID (`1.3.6.1.4.1.<n>`), first 50 lines.
2. **VictoriaMetrics** (Grafana Explore or the query API):
   `count by (instance) (node_uname_info)` and `count by (__name__) ({__name__=~"pve_.*"})` (is a Proxmox exporter
   still collected); `group by (node) (kube_pod_info)`; `count by (created_by_kind) (kube_pod_info)`;
   `count(hubble_flows_processed_total)`; `group by (device, operstate) (node_network_info{instance=~".*pfsense.*"})`.
3. **Hubble pairs** (k3s, read-only): `kubectl -n kube-system exec ds/cilium -- hubble observe --since 1h
   --last 20000 -o jsonpb | jq -r '[.flow.source.workloads[0].name // .flow.source.identity,
   .flow.destination.workloads[0].name // .flow.destination.identity] | @tsv' | sort -u | wc -l` (the number of
   workload pairs, the base of the Hubble series estimate).
4. **NetBox**: `GET /api/dcim/cables/?limit=0` (count) and `GET /api/dcim/cables/?tag=observed&limit=0`;
   `GET /api/virtualization/virtual-machines/?limit=0` (count). The brief says cables are not there yet (#206);
   the generated inventory of 2026-12-07 lists nine: which is current?
5. **Grafana**: `GET /api/frontend/settings` → `featureToggles` (is `sqlExpressions` on in 13.3.1; only matters for
   the Node Graph fallback).

### Decisions that are the operator's

1. Accept ADR-032: NetBox-projected model, Business Charts view, exporter not adopted now.
2. The Hubble change above (cluster-wide restart of Cilium): yes or no, after live read 3.
3. The model refresh lives on the workstation timer (stale while it is off); acceptable, or move the projection
   later with the autosync.
4. If the switch answers LLDP-MIB or Q-BRIDGE: extend the existing read (no new access) — a lead decision, listed
   for completeness.

### Proposed implementation work packages, in order

1. **Live reads** (lead, above): fixes the source table's open cells.
2. **Topology projection**: `scripts/topology-model.py` (or a `topology` step of `netbox-sync.py`) reads NetBox and
   the Git declarations, writes the four series, pushes them through `job_metrics`; called at the end of
   `netbox-autosync`; offline test with a NetBox fixture (ids, bounded labels, confidence rules, no inferred link);
   alert `TopologyModelStale`. No dashboard yet.
3. **L2 and L3 views**: `services/observability/panels/topology.js` (Business Charts code), built into a dashboard in
   folder Network by `build.py`, node test of the layout (same input, same positions; a new VM moves nothing else;
   stale and live-state styling), rendered check.
4. **Workloads view**: VMs on hosts from the model, k3s workloads from `kube_pod_info` joined by node name.
5. **Applications view, declared**: routes, databases, buckets.
6. **Applications view, observed** (after decision 2): the Hubble change and its edges, marked observed;
   `confirmed` where a declared edge is also seen.
7. **Switch tables** (only if the walks answer): LLDP or Q-BRIDGE columns in `snmp.yml`, `confirmed` cables, VLANs in
   L3.
8. **Operator review** of the rendered dashboard (screenshots at 1920 and 1280 wide) and the final report on #421.
