---
title: 'ADR-019 — Cilium is the pod network of the k3s cluster: native routing, kube-proxy replaced, installed by the k3s role'
description: Cilium 1.20 replaces Flannel, k3s' policy controller and kube-proxy on doku-lab; the k3s role owns the chart, Argo CD only what needs a working network
published: true
tags:
- decision
- accepted
- k3s
- cilium
- network
- hubble
editor: markdown
date: '2026-12-01T00:00:00.000Z'
dateCreated: '2026-12-01T00:00:00.000Z'
---

# ADR-019 — Cilium is the pod network of the k3s cluster: native routing, kube-proxy replaced, installed by the k3s role

> **ID:** ADR-019 · **Type:** decision · **Status:** accepted · **Updated:** 2026-12-01 · **Source:** Homelab/homelab-iac · commit [aa4b8850413e](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/aa4b8850413e0be1d502087a16fbe1e3c1edd595/docs/decisions/ADR-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing.md) · `docs/decisions/ADR-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing.md)
>
> **Related:** [Target homelab platform architecture](/docs/architecture/platform) · [Performance audit, baseline and Cilium adoption plan (2026-12-01)](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12) · [TASK-041 — Cilium replaces Flannel and kube-proxy on the k3s cluster, with Hubble](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-041-cilium-replaces-flannel-and-kube-proxy-on-the-k3s-cluster-wi.md) · [M004 — k3s bootstrap](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M004-k3s-bootstrap.md)

## Context

The cluster ran what k3s bundles: Flannel (VXLAN), its own network policy controller and kube-proxy (iptables).
The [audit of 2026-12-01](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12)
measured what the overlay costs on the 10 GbE path, found no way to see which pod talks to which, and found no
blocker for Cilium, which the operator had named as the target. All nodes share one L2 segment.

## Decision

- **Cilium 1.20** is the pod network, the policy engine and the replacement of kube-proxy. k3s starts with
  `flannel-backend: none`, `disable-network-policy` and `disable-kube-proxy`.
- **Native routing** (`autoDirectNodeRoutes`), no encapsulation, MTU 1500; `cluster-pool` IPAM on the
  unchanged `10.42.0.0/16`; eBPF masquerading towards the LAN, so PostgreSQL and NFS still see node addresses.
- **The k3s role owns the chart**: a `HelmChart` manifest with `bootstrap: true`, installed by k3s' own Helm
  controller on the host network before any pod has an address. Argo CD manages only what needs a working
  network (the route to Hubble); it never manages the chart it depends on.
- The agents reach the API through k3s' local load balancer (`127.0.0.1:6444`), not the shared address.
- **Traefik, ServiceLB and kube-vip stay.** Traefik's Service carries `internalTrafficPolicy: Local` beside
  `externalTrafficPolicy: Local`.
- **Hubble** (relay, interface, metrics) is on; flows are kept in memory only, history is the metrics.
- The pod network of a running cluster is never changed node by node: stop k3s everywhere, write the files
  (`K3S_CLUSTER_FILES_ONLY=yes`), reboot the servers.

## Alternatives considered

- **Keep Flannel** — works, but costs throughput on the fast links and shows nothing about traffic.
- **Cilium in tunnel mode** — no gain on one L2 segment; it is a one-value change if a node ever sits behind a router.
- **Keep kube-proxy first, replace it days later** (the audit's plan) — rejected by the rehearsal: without the
  replacement, ServiceLB's host ports need the standalone `portmap` plugin in `/opt/cni/bin`, which neither k3s
  (in this mode) nor Cilium installs; pods got no sandbox. One step is simpler and is the documented k3s setup.
- **Argo CD owns the chart** — a circular dependency: Argo CD needs the network it would install.
- **Rebuild the cluster** — riskier than converting it: the secret store and about thirty imperative Secrets
  live in it.
- **Cilium's load balancer and L2 announcements instead of ServiceLB and kube-vip** — L2 announcements are
  beta in 1.20, and the shared address must exist before the pod network does.

## Consequences

- Measured on the 10 GbE path, pod to pod: 5.7 → 9.0 Gbit/s single stream, 5.6 → 9.0 through a Service,
  46 → 60 Gbit/s on one node, path MTU 1450 → 1500. etcd and API latency are unaffected (they are disk-bound).
- No iptables rules of kube-proxy or of the policy controller remain; Services are debugged with
  `cilium-dbg service list` in the agent pod, flows with Hubble.
- A Service that carries the shared address as an external address and keeps the client address
  (`externalTrafficPolicy: Local`) must also set `internalTrafficPolicy: Local`, or the node holding the
  address refuses its own pods on it. Only Traefik does this today.
- A pod on another node than the holder of the shared address reaches a published name with its node's
  address, which is inside the LAN allow-lists; a pod on the holder arrives with its pod address and is
  refused on LAN-only names, as every pod was before.
- An upgrade is a new pinned version in the role and `make k3s-cluster-configure`, one minor version at a time.
- Bootstrap depends on `helm.cilium.io` and `quay.io` being reachable; a rebuilt node needs nothing else.
- Returning to Flannel: `k3s_cni: flannel`, remove `manifests/cilium.yaml` and `/etc/cni/net.d/05-cilium.conflist`,
  same stop–write–reboot procedure.
