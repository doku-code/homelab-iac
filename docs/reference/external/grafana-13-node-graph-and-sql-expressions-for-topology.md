---
id: REF-grafana-13-node-graph-and-sql-expressions-for-topology
title: Grafana 13 Node Graph and SQL expressions for topology
summary: "Native Node Graph: nodes and edges frames, fixedX/fixedY, layered/force/grid, 200 visible nodes, no groups; SQL expressions on by default, Prometheus partial support."
type: library-reference
status: current
importance: 3
technology: Grafana (native Node Graph visualization, SQL expressions)
version: "documentation 'latest' read 2026-12-11; deployed Grafana 13.3.1 (not checked against it)"
source: https://grafana.com/docs/grafana/latest/panels-visualizations/visualizations/node-graph/
source_authority: official
verified: 2026-12-11
created: 2026-12-11
updated: 2026-12-12
tags: [reference, external, grafana, observability, topology]
related_tasks: []
related_milestones: []
related_implementations: []
---

<!--
Library/SDK reference: the subset that matters to this project, pinned to a version.
Label statements: [verified: source], [observed: project], [inferred], [unverified].
-->

# Grafana 13 Node Graph and SQL expressions for topology

## Purpose

The native visualization candidate for the topology views (work package #425,
[design](../../architecture/topology-in-grafana.md)), and the SQL expressions the network-topology-exporter's
dashboard depends on.

## Usage in this project

Not used yet. The design keeps Node Graph as the native fallback and for a drill-down; the main views use the
already installed Business Charts panel ([reference](grafana-business-charts-7-3-0-on-grafana-13-3-1.md)).

## Key APIs

Node Graph ([documentation](https://grafana.com/docs/grafana/latest/panels-visualizations/visualizations/node-graph/))
[verified: documentation]:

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
[verified: documentation]:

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
  read them before relying on SQL expressions [unverified].
- Without SQL expressions a node frame can still come from an instant Prometheus query in table format whose labels
  are already named `id`, `title`, … (the series are designed that way in the topology model), with Grafana's
  "Organize fields" transformation [inferred: not rendered].

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-11 | Read the Node Graph and SQL expressions pages (latest) | As above |
| 2026-12-11 | Read `dashboards/test-harness/README.md` of grafana/network-topology-exporter | Its Node Graph needs SQL expressions, no transform-only fallback |
