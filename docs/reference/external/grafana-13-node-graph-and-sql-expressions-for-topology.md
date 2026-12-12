---
title: Grafana 13 Node Graph and SQL expressions for topology
description: 'Native Node Graph: nodes and edges frames, fixedX/fixedY, layered/force/grid, 200 visible nodes, no groups; SQL expressions on by default, Prometheus partial support.'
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
date: '2026-12-12T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Grafana 13 Node Graph and SQL expressions for topology

> **ID:** REF-grafana-13-node-graph-and-sql-expressions-for-topology · **Type:** library-reference · **Status:** current · **Updated:** 2026-12-12 · **Source:** Homelab/homelab-iac · commit [5b236d3876a6](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/5b236d3876a6751116abdbce8f4d341f26134e5e/docs/reference/external/grafana-13-node-graph-and-sql-expressions-for-topology.md) · `docs/reference/external/grafana-13-node-graph-and-sql-expressions-for-topology.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/grafana-13-node-graph-and-sql-expressions-for-topology.md)

## Purpose

The native visualization candidate for the topology views (work package #425,
[design](/docs/architecture/topology-in-grafana)), and the SQL expressions the network-topology-exporter's
dashboard depends on.

## Usage in this project

Not used yet. The design keeps Node Graph as the native fallback and for a drill-down; the main views use the
already installed Business Charts panel ([reference](/docs/reference/external/grafana-business-charts-7-3-0-on-grafana-13-3-1)).

## Key APIs

Node Graph ([documentation](https://grafana.com/docs/grafana/latest/panels-visualizations/visualizations/node-graph/))
\[verified: documentation\]:

| Frame | Required | Optional |
|---|---|---|
| nodes | `id` | `title`, `subtitle`, `mainstat`, `secondarystat`, `arc__*` (ring sections, summing to 1), `color`, `icon`, `nodeRadius`, `highlighted`, `detail__*` (context menu), `fixedX`, `fixedY` |
| edges | `id`, `source`, `target` | `mainstat`, `secondarystat`, `detail__*`, `thickness`, `color`, `strokeDasharray`, `highlighted` (deprecated since 10.5) |

- Layouts: **layered** (default, "ordered"), **force**, **grid** (nodes without edges). Fixed positions through
  `fixedX`/`fixedY`: "If you use `fixedX`, all nodes must provide a value."
- Zoom (buttons, Ctrl/Cmd + wheel; cooperative or greedy mode) and pan by dragging the background.
- Click a node or edge: a context menu with the `detail__*` fields and the configured data links. "Actions are not
  supported for this visualization."
- At most **200 visible nodes** by default, a warning and hidden nodes above; layered layout slow above 500.
- **No grouping or containers** and no general legend are described; icons are a fixed set chosen by name.

SQL expressions ([documentation](https://grafana.com/docs/grafana/latest/panels-visualizations/query-transform-data/sql-expressions/))
\[verified: documentation\]:

- "Grafana enables SQL expressions by default." Prometheus is listed under **partial** support, Loki under full.
- Prometheus results: instant queries arrive in the numeric long format, "Label keys become column names", the value
  in `__value__`.
- One SQL expression per panel; expressions cannot read other expressions; each needs a time range; changing column
  sets or empty results can fail the query ("the engine needs a stable schema").
- Limits in `[expressions]`: 100,000 input cells, 100,000 output cells, 10,000 characters, 10 s.

## Gotchas

- An empty result (for example a topology series that has not arrived yet) can fail a SQL expression: guard with a
  stable column set.
- Whether 13.3.1 behaves exactly as the "latest" pages say was not checked: the version of the pages is not stated.
  Grafana's feature toggles are not read yet (they need the read-only Grafana identity, operator decision #427);
  read them before relying on SQL expressions \[unverified\].
- Without SQL expressions a node frame can still come from an instant Prometheus query in table format whose labels
  are already named `id`, `title`, … (the series are designed that way in the topology model), with Grafana's
  "Organize fields" transformation \[inferred: not rendered\].

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-11 | Read the Node Graph and SQL expressions pages (latest) | As above |
| 2026-12-11 | Read `dashboards/test-harness/README.md` of grafana/network-topology-exporter | Its Node Graph needs SQL expressions, no transform-only fallback |
