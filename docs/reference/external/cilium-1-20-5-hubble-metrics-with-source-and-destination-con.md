---
title: Cilium 1.20.5 Hubble metrics with source and destination context
description: 'Hubble metric context options (sourceContext, destinationContext: workload-name, reserved-identity, …) that would give k3s workload-to-workload edges; the bounded change and its cardinality.'
published: true
tags:
- library-reference
- current
- reference
- external
- cilium
- hubble
- observability
- topology
editor: markdown
date: '2026-12-12T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Cilium 1.20.5 Hubble metrics with source and destination context

> **ID:** REF-cilium-1-20-5-hubble-metrics-with-source-and-destination-con · **Type:** library-reference · **Status:** current · **Updated:** 2026-12-12 · **Source:** Homelab/homelab-iac · commit [5b236d3876a6](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/5b236d3876a6751116abdbce8f4d341f26134e5e/docs/reference/external/cilium-1-20-5-hubble-metrics-with-source-and-destination-con.md) · `docs/reference/external/cilium-1-20-5-hubble-metrics-with-source-and-destination-con.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/cilium-1-20-5-hubble-metrics-with-source-and-destination-con.md)

## Purpose

The observed source of the application layer's edges inside k3s ([design](/docs/architecture/topology-in-grafana),
work package #425): which change to the Hubble metrics would name the workloads at both ends of a flow, and at what
cost.

## Usage in this project

Today (`ansible/roles/k3s/templates/cilium.yaml.j2`): `hubble.metrics.enabled: [dns, drop, tcp, flow,
port-distribution, icmp]`, **without context options**, so no metric names a source or destination workload
\[observed: project\].

## Key APIs

Context options, for every Hubble metric ([metrics page](https://docs.cilium.io/en/stable/observability/metrics/),
which documents 1.20.5) \[verified: documentation\]:

- `sourceContext`, `destinationContext`: the `source` and `destination` labels; `sourceEgressContext`,
  `destinationIngressContext` take precedence for one direction; `labelsContext`: a list of extra labels.
- Values: `identity`, `namespace`, `pod`, `pod-name`, `dns`, `ip`, `reserved-identity`, `workload`,
  `workload-name`, `app`. Several values joined with `|` are read as fall-backs, the first that applies
  \[unverified: not in the part of the page read; confirm before the change\].
- `flow` metric: `hubble_flows_processed_total` with `protocol`, `type`, `subtype`, `verdict`.
- "To limit metrics cardinality hubble will remove data series bound to specific pod after one minute from pod
  deletion."

The bounded change the design proposes (one metric, workload granularity, never pod or IP):

```yaml
metrics:
  enabled:
    - dns
    - drop
    - tcp
    - "flow:sourceContext=workload-name|reserved-identity;destinationContext=workload-name|reserved-identity"
    - port-distribution
    - icmp
```

`workload-name` stays stable across pod restarts; `reserved-identity` names `world`, `host`, `remote-node`,
`kube-apiserver` for peers outside the cluster's workloads.

## Gotchas

- Hubble sees only traffic of the k3s nodes' Cilium datapath: pod to pod, pod to world, and host traffic of the
  nodes. It sees nothing between two VMs outside k3s.
- Series grow with the number of workload pairs that talk, times protocol, type, subtype and verdict. The pair
  count could not be read for an hour (each agent's flow buffer holds 4,095 flows); one node's buffer showed 114
  pairs, 26 workload to workload (2026-12-12). The bound is the metric's own series count, read for a day after the
  change and before use. `pod`, `pod-name` or `ip` contexts must not be used.
- **Enabled is not collected**: the collector's allow-list (`services/observability/cluster.alloy`) keeps only
  `hubble_(drop_total|tcp_flags_total|dns_.+|lost_events_total)`; `hubble_flows_processed_total` has no series in
  VictoriaMetrics (2026-12-12). The change needs that line as well.
- Changing `hubble.metrics` restarts the Cilium agents (a rollout of a DaemonSet that is the cluster's network):
  a cluster-wide change, which needs the operator's approval (AGENTS.md, Safety).

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-11 | Read the Cilium metrics page (states 1.20.5 in its install commands) | Context options and values as above |
| 2026-12-11 | Read `cilium.yaml.j2` and `k3s_cilium_version` in this repository | Metrics enabled without context; version 1.20.5 |
