---
title: Grafana network map panels — ESnet Network Map 3.1.0 and MapGL 2.13.5
description: 'Two community map panels evaluated for the topology views: ESnet (topology JSON in options, last release 2024-12) and MapGL (geographic, GPL-3.0); neither installed or chosen.'
published: true
tags:
- library-reference
- current
- reference
- external
- grafana
- observability
- topology
editor: markdown
date: '2026-12-11T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Grafana network map panels — ESnet Network Map 3.1.0 and MapGL 2.13.5

> **ID:** REF-grafana-network-map-panels-esnet-network-map-3-1-0-and-mapgl · **Type:** library-reference · **Status:** current · **Updated:** 2026-12-11 · **Source:** Homelab/homelab-iac · commit [419cf055126d](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/419cf055126dad44ecd77d435ee59737588351a8/docs/reference/external/grafana-network-map-panels-esnet-network-map-3-1-0-and-mapgl.md) · `docs/reference/external/grafana-network-map-panels-esnet-network-map-3-1-0-and-mapgl.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/grafana-network-map-panels-esnet-network-map-3-1-0-and-mapgl.md)

## Purpose

Two panel plugins named by work package #425 as visualization candidates for the topology views
([design](/docs/architecture/topology-in-grafana)). Read from the grafana.com catalog API and the repositories'
pages; neither was installed, built or rendered.

## Usage in this project

None. Not chosen: each would be a second panel plugin next to Business Charts without drawing anything the views need
that Business Charts cannot (see Gotchas).

## Key APIs

| | ESnet Network Map | MapGL |
|---|---|---|
| Catalog id, version | `esnet-networkmap-panel` 3.1.0, updated 2024-12-20 \[verified: grafana.com API\] | `vaduga-mapgl-panel` 2.13.5, updated 2026-12-11 \[verified: grafana.com API\] |
| Signature | `community`, org `esnet` \[verified: grafana.com API\] | `community`, org `vaduga` \[verified: grafana.com API\] |
| Grafana dependency | `>=9.0.0` \[verified: grafana.com API\] | `>=11.6.0` \[verified: grafana.com API\] |
| Licence | not read | GPL-3.0 \[verified: repository page\] |
| What it draws | "traffic information on the network topology, showing bi-directional traffic flow between nodes" \[verified: README\] | a network map on a geographic basemap by longitude and latitude, or a "Node Graph ortho" layout "for automatic layout" \[verified: `catalog-docs/index.md`\] |
| Topology input | JSON pasted into the panel options ("Layer 1 Map Data (JSON)") or fetched from a URL; traffic values from a query, mapped to `src`, `dst`, `in_bits`, `out_bits` \[verified: README\] | nodes, links and routes from queries ("Data formats" page not read) \[unverified\] |
| Base map | optional tilesets (USGS imagery, Toner boundaries); where they are hosted is not stated \[verified: README\] | geographic basemap; tile host not stated \[unverified\] |

## Gotchas

- ESnet keeps the topology in the panel's options, not in data: it would be a hand-maintained diagram, the opposite
  of "automatically maintained". Its last release is two years old and declares Grafana 9 as the minimum.
- Both are oriented to geography (wide-area networks); this site is one room. A geographic basemap usually loads
  tiles from an outside host, which the dashboards here avoid.
- Neither documents containers or nesting (subnets, hosts holding VMs), which three of the four views need.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-11 | `GET https://grafana.com/api/plugins/<id>` for both | Versions, dates, signature, dependency as above |
| 2026-12-11 | Read the repository pages (ESnet README; MapGL README and `catalog-docs/index.md`) | As above; MapGL's data-format page not read |
