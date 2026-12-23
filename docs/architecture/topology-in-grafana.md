---
title: Topology in Grafana
description: 'Four-layer topology in Grafana: sources per layer, NetBox as the model projected into VictoriaMetrics, confidence and freshness, the Business Charts view, discovery safety, work packages.'
published: true
tags:
- architecture
- draft
- observability
- topology
- grafana
- netbox
- network
editor: markdown
date: '2026-12-23T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Topology in Grafana

> **ID:** ARCH-topology-in-grafana · **Type:** architecture · **Status:** draft · **Updated:** 2026-12-23 · **Source:** Homelab/homelab-iac · commit [4996f3d4be39](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/4996f3d4be39da0261a33d65a0b691fe9a420eef/docs/architecture/topology-in-grafana.md) · `docs/architecture/topology-in-grafana.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/architecture/topology-in-grafana.md)
>
> **Related:** [Target homelab platform architecture](/docs/architecture/platform) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f) · [ADR-018 — NetBox holds the physical inventory: Git says what a device is, machines report their hardware, people place it](/docs/decisions/adr-018-netbox-holds-the-physical-inventory-git-says-what-a-device-i) · [ADR-019 — Cilium is the pod network of the k3s cluster: native routing, kube-proxy replaced, installed by the k3s role](/docs/decisions/adr-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-032 — Topology in Grafana: NetBox is the model, live metrics the state, Business Charts the view](/docs/decisions/adr-032-topology-in-grafana-netbox-is-the-model-live-metrics-the-sta) · [Infrastructure inventory](/docs/reference/infrastructure-inventory) · [Grafana network-topology-exporter 1.0.0 — SNMP topology discovery](/docs/reference/external/grafana-network-topology-exporter-1-0-0-snmp-topology-discov) · [Scanopy — the four topology views as the reference experience](/docs/reference/external/scanopy-the-four-topology-views-as-the-reference-experience) · [Grafana 13 Node Graph and SQL expressions for topology](/docs/reference/external/grafana-13-node-graph-and-sql-expressions-for-topology) · [Grafana network map panels — ESnet Network Map 3.1.0 and MapGL 2.13.5](/docs/reference/external/grafana-network-map-panels-esnet-network-map-3-1-0-and-mapgl) · [Grafana Business Charts 7.3.0 on Grafana 13.3.1](/docs/reference/external/grafana-business-charts-7-3-0-on-grafana-13-3-1) · [Cilium 1.20.5 Hubble metrics with source and destination context](/docs/reference/external/cilium-1-20-5-hubble-metrics-with-source-and-destination-con)

Design for work package #425 (workstream A of #421): the operator's four-layer topology, Scanopy's experience inside
Grafana, from what is deployed. Decision: [ADR-032](/docs/decisions/adr-032-topology-in-grafana-netbox-is-the-model-live-metrics-the-sta).
Nothing here is deployed. The facts marked "read 2026-12-12" were read on the live platform by the lead (read-only,
work package #425; the list and its answers are at the end).

## Overview

**Recommendation.**

1. **Discovery: no new component now.** The physical links are already discovered, passively: the switch announces
   itself on every port (LLDP), `scripts/host-facts.py` listens on each Proxmox host's wired interfaces (35 s, no
   frame sent) and `scripts/netbox-sync.py` records each heard cable in NetBox, tagged `observed`, every 15 minutes
   (`make netbox-autosync`). Port state, speed and traffic come from the switch's existing SNMPv3 read.
2. **grafana/network-topology-exporter is not adopted while the switch answers no LLDP-MIB or bridge table over
   SNMP**: with the existing read user the switch serves only `system` and `ifTable`; every LLDP, bridge, VLAN and
   `ifXTable` walk returned `authorizationError` (read 2026-12-12). With the switch as
   its only SNMP target, every link would be one-sided and the exporter removes such a link every third cycle
   ([reference](/docs/reference/external/grafana-network-topology-exporter-1-0-0-snmp-topology-discov)). If the
   switch's view is ever widened, the cheaper step is still the existing Alloy SNMP read with the LLDP columns added.
3. **Model: NetBox is the identity and relationship model** (devices, interfaces, cables, prefixes, VMs, clusters),
   with the relationships Git declares (routes, databases, buckets). A projection step in the existing autosync job
   pushes it as bounded info series to VictoriaMetrics through the existing push helper (`scripts/job_metrics.py`).
   No graph database, no new service, no new exporter.
4. **Live state is joined at query time** from series that exist: switch ports (`ifOperStatus`, `ifSpeed`,
   traffic), `up`, node_exporter, probes, `kube_pod_info`, Hubble's collected metrics.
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
| L2 | Switch SNMPv3, `ifTable` (`services/observability/snmp.yml`) | state, speed (wraps above 4 Gb/s: 32-bit `ifSpeed`), traffic, errors of 16 ports | **now**. The table has 33 `ifDescr` rows (read 2026-12-12; TASK-031 saw 33 rows too); 16 are collected; what the other 17 are is not recorded |
| L2 | Switch LLDP-MIB (`lldpLocPortTable`, `lldpRemTable`, `lldpRemManAddrTable`, LLDP-V2), BRIDGE-MIB and Q-BRIDGE (forwarding and VLAN tables), LACP (`dot3adAggPortTable`) | the switch's own view of its neighbours, MAC per port, VLANs, aggregates | **no**: `authorizationError` for every table with the existing read user (read 2026-12-12). Whether the switch's interface can widen the user's view, or serves these MIBs at all, is unknown: a question for the operator to the switch, not an access taken here |
| L2 | `ifXTable` (`ifName`, `ifHighSpeed`, `ifAlias`) | correct speed of the 10 Gb ports, port names | **no**: `authorizationError` (read 2026-12-12) |
| L2 | Switch vendor tree (`1.3.6.1.4.1.55062`, from sysObjectID `1.3.6.1.4.1.55062.31`) | — | **no**: no row (read 2026-12-12) |
| L2 | LLDP on TrueNAS, pfSense | their side of the cable | **no**: TrueNAS is not listened on (its cable is entered); nothing may be installed on pfSense |
| L3 | NetBox prefixes and IP addresses (`services/netbox/inventory.yaml`, the OpenTofu roots via `netbox-sync.py`) | the LAN, pod and service networks, the tailnet (5 prefixes); each device's and VM's address (49 addresses) (read 2026-12-12) | **now** (declared) |
| L3 | pfSense node_exporter (FreeBSD) | pfSense's interface counters; `node_network_info` has no series (read 2026-12-12), so interface names and state come from its counters' labels or from NetBox | **now** (observed, partial) |
| L3 | VLANs | none: NetBox holds 0 VLANs (read 2026-12-12), Q-BRIDGE is not readable | **no** (never invented) |
| L3 | Gateways, bridges | gateway of the LAN (NetBox prefix description); `vmbr0` bridges of the hosts (host facts) | **now** (declared / observed) |
| Workloads | NetBox VMs with cluster and device (from Proxmox, read-only) | which VM runs on which Proxmox host; 35 VMs (read 2026-12-12) | **now** (observed) |
| Workloads | Proxmox exporter (`pve_*`) | — | **no**: no series (read 2026-12-12); placement comes from NetBox |
| Workloads | `kube_pod_info` (kube-state-metrics: `node`, `namespace`, `created_by_kind`, `created_by_name`) | which workload runs on which k3s node; `node` is `k3s-server-01` to `-03`, equal to the VM names; pods by owner: DaemonSet 21, ReplicaSet 30, StatefulSet 1, Job 3 (read 2026-12-12) | **now** (observed) |
| Workloads | TrueNAS apps, Docker Compose on the VMs | apps of TrueNAS; Compose stacks on the observability and edge VMs | **change**: declared from Git (`services/truenas/apps`, the roles); no live source collected |
| Applications | `ansible/vars/edge.yml` (name → backend), `ansible/vars/dns.yml` | which name reaches which backend | **now** (declared) |
| Applications | `ansible/vars/postgresql-apps.yml`, `services/garage/buckets.yaml` | which application uses the shared PostgreSQL, which uses a Garage bucket | **now** (declared) |
| Applications | Hubble `flow` with `sourceContext`/<code>destinationContext&#61;workload&#45;name&#124;reserved&#45;identity</code> | which k3s workload talks to which (observed) | **change**: the metric's options in `cilium.yaml.j2` (operator decision, cluster-wide restart of Cilium) **and** `hubble_flows_processed_total` added to the collector's allow-list (`services/observability/cluster.alloy`): today only `hubble_drop_total` (9 series), `hubble_lost_events_total` (6) and `hubble_tcp_flags_total` (12) are collected (read 2026-12-12) |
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
| service | `svc/<name>` (the name of `edge.yml`, `postgresql-apps.yml`, a Garage key's store path) | applications |
| bucket | `bucket/<name>` (`services/garage/buckets.yaml`), inside `svc/garage` | applications |

A link's id is `<kind>:<source>><target>` (`cable:port/hv-1/nic0>port/sw-a/1`); a cable's ends are ordered by id, so
the id does not depend on which end NetBox calls A.

Series (bounded labels only; no address, port number of traffic, or free text is a label):

```
homelab_topology_node_info{id, kind, name, layer, parent, group, evidence, confidence} 1
homelab_topology_edge_info{id, source, target, layer, kind, source_port, target_port, evidence, confidence} 1
homelab_topology_last_seen_timestamp_seconds{id} <when the evidence was last seen>
homelab_topology_snapshot_timestamp_seconds{producer="netbox-autosync"} <time of the push>
```

The same push also carries three series per disposable-VM slot (`homelab_disposable_*{name}`, four slots), which
are not part of the model; the disposable-VM alerts read them
([disposable VM guide](/docs/guides/disposable-vm#expiry-and-orphans)).

- `kind` of an edge: `cable` (L2), `member` (address in prefix, L3), `contains` (port in device, VM on host,
  workload on node), `route` (name to backend), `uses` (application to database or bucket), `flow` (observed
  traffic, from Hubble at query time, not pushed).
- `evidence`: `lldp-heard`, `netbox-entered`, `netbox-ipam` (membership by address), `proxmox`, `git-edge`,
  `git-postgresql`, `git-garage`; later `kube-state-metrics`, `hubble`, `switch-snmp` (joined at query time, not
  pushed).
- `confidence`:
  - **confirmed**: two independent sources agree (an LLDP-heard cable whose ports the switch reports up; a declared
    route whose backend answers its probe; later, both ends of a cable reporting). The projection never pushes it
    (#430): NetBox records a cable once, either heard or entered, so the second source is always a live series and
    `confirmed` is assigned in the view's query;
  - **observed**: one machine reported it (LLDP heard, Proxmox placement, `kube_pod_info`, Hubble);
  - **declared**: a person or Git says so (entered cable, route, database grant), nothing observed it yet;
  - **inferred**: derived by a rule (an address inside a prefix). Drawn only as membership in L3, **never as a
    link**;
  - **unknown**: an entity with no relationship evidence (a device without a cable): drawn alone, not connected.
- Ports appear only where a cable or a switch port exists; two devices on the same subnet are never connected by
  that fact.

**Size** (NetBox and kube-state-metrics read 2026-12-12). Nodes: 9 devices, 45 interfaces (of which the cabled ports
are drawn), 5 prefixes, 35 VMs, about 20 namespaces, at most 55 workloads (55 pods by owner), about 45 services: about
210. Edges about 250 (9 cables, 49 addresses as memberships, the rest containment and declarations). With `last_seen`: about 700 series, 5 % of
today's 12,929. Labels change only when the infrastructure does, so the series set is stable between pushes.

**Joins between layers** (at query time in the panel): `device` ↔ switch port by NetBox cable; Proxmox host ↔ VM
by NetBox (`vm.device`); VM ↔ k3s node by name (`kube_pod_info.node` equals the NetBox VM name, read 2026-12-12);
k3s workload ↔ service by the route's backend (an Ingress name) or the database's application name; live state by
the `instance` label of node_exporter, which is the short host name, equal to the NetBox name (20 instances, read
2026-12-12), and by the probes' target names.

### Freshness and last known good

- The projection runs at the end of each `netbox-autosync` run (15 minutes) and pushes the whole model with one
  timestamp.
- Every query uses `last_over_time(…[7d])`: a failed run, a down workstation or a down k3s (NetBox) never empties
  the picture; the last pushed model stays drawn.
- `homelab_topology_last_seen_timestamp_seconds` per entity and edge, from what each source carries (#430):

  | Evidence | Last seen |
  |---|---|
  | `lldp-heard` cable | the time of the newest hardware facts (`.local/netbox/hardware-<host>.json`, written only after a successful read) of a host at either end that still hears a neighbour on that port; a cable no host hears any more keeps NetBox's `last_updated` of the record (when the sync wrote it), so it turns stale |
  | `proxmox` VM and its place on a host | the time of the Proxmox snapshot (`.local/netbox/observed-<source>.json`, written only after a successful read) when it lists the VM; else the VM record's `last_updated` |
  | `netbox-entered`, `netbox-ipam`, `git-*` | the time of the read: a declaration holds for as long as its source says so, and is re-read every run |

  The panel draws
  an entity **stale** (grey outline, dashed edges, "last seen 3 h ago" in the tooltip) when it is older than 45
  minutes (three runs) and keeps it for 7 days, then drops it. A host that did not answer this run keeps its last
  hardware facts (as `netbox-autosync` already does: "the last ones are used").
- `homelab_topology_snapshot_timestamp_seconds` older than 1 hour: an alert `TopologyModelStale` (vmalert, same
  pattern as `AutomationJobStale`), and a banner in the dashboard.
- Live state (port down, VM stopped, probe failing) is shown from its own series and is never confused with model
  staleness: a down port is red, a stale edge is grey.

### What is built (#430)

- `scripts/topology-model.py`: three parts kept apart. **Read**: NetBox's six lists (devices, interfaces, cables,
  prefixes, IP addresses, virtual machines) with `NETBOX_READ_TOKEN` (GET only, pages of 250, each list read to its
  announced count, 30 s per request), the three declaration files, the job's own observation files. **Project**: a
  pure function of those inputs and the time. **Push**: the whole model in one request through
  `scripts/job_metrics.py` (`TOPOLOGY_METRICS_URL=off` disables it). The helper sends the text as given, so the
  script escapes label values itself (backslash, double quote, newline); ids hold `/`, `:` and `>`, which the text
  format carries unchanged.
- `make netbox-autosync` runs `topology-model.py push` after `netbox-sync.py apply`, and ignores its status: the
  inventory sync's result, and the job-success metric its unit pushes, stay what they were. The unit already runs under
  the store paths `/pve-management /netbox`, which carry the read token: no new credential, no new timer.
- **All or nothing**: a list that fails, times out or ends short of its count, an unreadable local file, or two
  entities that clean to one id publish nothing; the reason is printed, the previous model stays.
- **Address space**: a prefix or an address outside private, shared (the tailnet), loopback and link-local space is
  left out and counted by NetBox id; documentation ranges count as outside.
- **Names** become labels through a fixed character set (`[A-Za-z0-9._@+-]`, anything else `_`); every label value
  is checked against it, every enumerated label against its list, before anything is pushed.
- **Not yet in the model**: VLANs (none exist), k3s namespaces and workloads (read at query time from
  `kube_pod_info` by the workloads view), `dns.yml` names served by Traefik (their backends are k3s Ingresses, joined
  in the applications view), Hubble flows (#428).
- Dry run: `make topology-model-print` (counts by kind and confidence, what was left out), with
  `TOPOLOGY_SERIES=--series` every series. Alert `TopologyModelStale` (`services/observability/alerts.yml`, group
  `automation`).
- Tests: `tests/topology-model.py` (run by `tests/observability.py`) projects an invented site
  (`tests/fixtures/topology-netbox.json`: 5 devices, 9 interfaces, 3 cables, 3 prefixes, 7 addresses, 3 VMs, plus
  declarations): **23 entities, 22 links, 91 series**. Entities: device 5, port 7, prefix 2, VM 3, service 5, bucket
  1; by confidence declared 17, observed 2, unknown 4. Links: cable 3, contains 10, member 5, route 1, uses 3; by
  confidence declared 13, inferred 5, observed 4. The live size is the lead's first dry run.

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

### What is built (#463)

The five views of the folder **Topology** (overview, L2, L3, workloads, applications), each a Business Charts panel
running `services/observability/panels/topology.js` (written into the dashboards by `build.py`). Each view sends
the same four instant queries on the model's series, over seven days. The layout is pure and container-based, as
described above. What differs from the design: there is no layer variable (one dashboard per layer, linked to each
other); no live state is joined (state means current or stale); there are no links to NetBox or other dashboards in
the tooltips; and stale links are dotted grey while inferred ones are dotted in the link colour.

After the first rendering (round 2), each view has its own arrangement instead of tiers of boxes:
- overview: the switch above one row of cards;
- L2: the switch as a faceplate, devices above or below their ports;
- L3 and Workloads: cards packed to fill the panel;
- Applications: four ordered columns.

Containers are cards with a header strip, and a band at the top holds the layer's note and a full legend. The ECharts
`graphic` component has no path element, so the legend's icons are a second, fixed graph series.

Guide, encodings and limits: [topology views](/docs/guides/topology-views). Tests: `tests/topology-views.py`.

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
- **If the switch's view is ever widened** (by the operator, on the switch; today every such table returns
  `authorizationError`): add those columns to the existing module of `snmp.yml`, same SNMPv3 user, same 60 s,
  `max_repetitions` 25, `timeout` 4 s, `retries` 2 (its current settings): about 16 rows × a few columns, a few
  hundred varbinds a minute.
- **Operator decisions written as the minimum change**:
  - Hubble: replace `flow` by
    `flow:sourceContext=workload-name|reserved-identity;destinationContext=workload-name|reserved-identity` in
    `cilium.yaml.j2`, and add `hubble_flows_processed_total` to the allow-list of `cluster.alloy`; nothing else.
    Restarts the Cilium agents once (cluster-wide).
  - **Its cost, bounded.** The hour of flows could not be read: each agent's buffer holds 4,095 flows. In one node's
    buffer (2026-12-12, about 00:35Z): 114 distinct source and destination pairs, 26 of them workload to workload, 30
    distinct endpoints, a lower bound for one node. Estimate for three nodes and a day: a few hundred pairs, times
    the `protocol`, `type`, `subtype`, `verdict` combinations a pair shows (mostly one to three): of the order of
    1,000 series, under 10 % of today's 12,929. The bound is measured, not trusted: after the change, read
    `count(hubble_flows_processed_total)` and its growth for a day before any dashboard uses it; above 2,000 series,
    fall back to `namespace` context (one step coarser) or revert, both one-line changes.
  - No new SNMP access is taken. Whether the switch can serve its LLDP, bridge and VLAN tables to the read user is a
    question for the operator to the switch (its own interface); nothing is asked of it by this design.
  - No LLDP agent on any device is asked (the hosts listen already; TrueNAS's and pfSense's cables stay entered).
  - NetBox input: none new. NetBox holds 9 cables, 6 tagged `observed` (read 2026-12-12); what #206 still lacks is
    the hardware only the operator knows (rack, Wi-Fi, the switch's remaining ports), which improves L2 when done.

## Key flows

```
Proxmox hosts ──LLDP heard (host-facts.py)──┐
Proxmox API (GET) ──────────────────────────┤
Git: inventory.yaml, OpenTofu roots ────────┼─▶ netbox-sync.py (orchestration host timer, 15 min) ─▶ NetBox (model)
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
- The projection runs where the autosync runs: on the orchestration host (agent-compute-01; the OpenTofu states and
  the secret store session are there). While that host is off, the model ages and is marked stale; live state keeps
  updating.
- No relationship is drawn without evidence; inferred ones never as links.

## Open questions

### Live reads (answered by the lead, 2026-12-12, read-only)

1. **Switch over SNMPv3**, existing read user, bulk walks from the workstation. Answered: sysObjectID
   `1.3.6.1.4.1.55062.31`, sysName `QSW-M3216R-8S8T`, sysDescr the literal `SNMPV2`; `ifTable` `ifDescr` 33 rows.
   `authorizationError` for LLDP-MIB (`1.0.8802.1.1.2.1.3.7`, `.4.1`, `.4.2`), LLDP-V2 (`1.3.111.2.802.1.1.13.1.4.1`),
   BRIDGE-MIB (`1.3.6.1.2.1.17.1.4`, `.4.3`), Q-BRIDGE (`1.3.6.1.2.1.17.7.1.2.2`, `.7.1.4.2`, `.7.1.4.3`,
   `.7.1.4.5`), ifXTable (`ifName`, `ifHighSpeed`, `ifAlias`) and `dot3adAggPortTable`; no row under
   `1.3.6.1.4.1.55062`. The agent serves `system` and `ifTable` only to this user.
2. **VictoriaMetrics**. Answered: `node_uname_info` 20 instances named by short host name; no `pve_*` series;
   `kube_pod_info` `node` = `k3s-server-01..03`, pods by owner DaemonSet 21, ReplicaSet 30, StatefulSet 1, Job 3;
   no `hubble_flows_processed_total` (not on the allow-list); no `node_network_info` for pfSense.
3. **Hubble pairs**. Partly answered: the buffer (4,095 flows per agent) is shorter than an hour; one node: 114
   pairs, 26 workload to workload, 30 endpoints. Bounded by measurement after the change (Discovery safety).
4. **NetBox**. Answered: cables 9 (6 `observed`), devices 9, interfaces 45, VMs 35, prefixes 5, VLANs 0, IP
   addresses 49. The inventory of 2026-12-07 is current.
5. **Grafana feature toggles** (`sqlExpressions`). **Open**: needs the read-only Grafana identity (operator's
   decision work package #427). Only the Node Graph fallback depends on it.

### Decisions that are the operator's

1. Accept ADR-032: NetBox-projected model, Business Charts view, exporter not adopted now.
2. The Hubble change above (cluster-wide restart of Cilium, plus the allow-list line), with its measured bound.
3. The model refresh lives on the orchestration host's timer (stale while it is off); acceptable, or move the projection
   later with the autosync.
4. Optional: whether to look in the switch's own interface for a way to let the read user see LLDP-MIB and
   Q-BRIDGE (the switch's question, not a new access). Nothing here depends on it.

### Proposed implementation work packages, in order

1. **Topology projection** (built: work package 430, see "What is built"): `scripts/topology-model.py` (or a `topology` step of `netbox-sync.py`) reads NetBox and
   the Git declarations, writes the four series, pushes them through `job_metrics`; called at the end of
   `netbox-autosync`; offline test with a NetBox fixture (ids, bounded labels, confidence rules, no inferred link);
   alert `TopologyModelStale`. No dashboard yet.
2. **L2 and L3 views**: `services/observability/panels/topology.js` (Business Charts code), built into a dashboard in
   folder Network by `build.py`, node test of the layout (same input, same positions; a new VM moves nothing else;
   stale and live-state styling), rendered check.
3. **Workloads view**: VMs on hosts from the model, k3s workloads from `kube_pod_info` joined by node name.
4. **Applications view, declared**: routes, databases, buckets.
5. **Applications view, observed** (after decision 2): the Hubble change and the allow-list line, a day's
   cardinality read before use, then its edges, marked observed; `confirmed` where a declared edge is also seen.
6. **Switch tables** (only if the operator widens the switch's view, decision 4): LLDP or Q-BRIDGE columns in
   `snmp.yml`, `confirmed` cables, VLANs in L3.
7. **Operator review** of the rendered dashboard (screenshots at 1920 and 1280 wide) and the final report on #421.
