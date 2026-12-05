---
title: TASK-041 — Cilium replaces Flannel and kube-proxy on the k3s cluster, with Hubble
description: In-place conversion of the three k3s servers to Cilium 1.20.5 after a rehearsal; Hubble for flow visibility
published: true
tags:
- task
- in-progress
- k3s
- cilium
- hubble
- network
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-01T00:00:00.000Z'
---

# TASK-041 — Cilium replaces Flannel and kube-proxy on the k3s cluster, with Hubble

> **ID:** TASK-041 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [9f23fdf0862a](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/9f23fdf0862a380fd5bd2e94ada5d9f3a0343f5e/tasks/TASK-041-cilium-replaces-flannel-and-kube-proxy-on-the-k3s-cluster-wi.md) · `tasks/TASK-041-cilium-replaces-flannel-and-kube-proxy-on-the-k3s-cluster-wi.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-041-cilium-replaces-flannel-and-kube-proxy-on-the-k3s-cluster-wi.md)
>
> **Related:** [Performance audit, baseline and Cilium adoption plan (2026-12-01)](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12) · [ADR-019 — Cilium is the pod network of the k3s cluster: native routing, kube-proxy replaced, installed by the k3s role](/docs/decisions/adr-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in)

## Goal

The three k3s servers run Cilium 1.20.5 (native routing, kube-proxy replaced, Hubble) instead of Flannel, k3s'
policy controller and kube-proxy, converted in place in one window after a rehearsal, with the role as the only
description of the result ([ADR-019](/docs/decisions/adr-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing)).

## Context

- Plan and compatibility: [audit of 2026-12-01, part D](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12).
- Operator's word, 2026-12-01: "You can apply Cilium".
- Role `ansible/roles/k3s`: `k3s_cni` (`cilium` by default, `flannel` selectable), chart pinned by
  `k3s_cilium_version`, `k3s_files_only` behind `make k3s-cluster-configure K3S_CLUSTER_FILES_ONLY=yes`.

## Procedure (also the way back, and the way to change the pod network again)

1. Inside one `scripts/secrets.py run /k3s -- …` (the secret store goes down with the cluster):
   `k3s etcd-snapshot save` on the first server, then `systemctl stop k3s` on the three servers.
2. `qm snapshot <vmid> pre_cilium` for VMs 310 to 312 (k3s stopped: the datastore is closed on every member).
3. `make k3s-cluster-configure K3S_CLUSTER_CONFIGURE_APPROVED=yes K3S_CLUSTER_FILES_ONLY=yes`: writes
   `config.yaml`, `manifests/cilium.yaml` and `manifests/traefik-config.yaml`, starts nothing.
4. `qm reboot` of the three VMs. k3s installs the chart on the host network; pods come back with new addresses.
5. A normal `make k3s-cluster-configure` afterwards must change nothing.
6. Rollback while the snapshots exist: `qm stop`, `qm rollback <vmid> pre_cilium`, `qm start` for the three
   VMs (rehearsed: API back in 39 s), and `k3s_cni: flannel` in the role.

## Acceptance criteria

- [x] Rehearsed on throwaway VMs: conversion from Flannel, rollback, second conversion, normal run without change.
- [x] Three servers on Cilium, kube-proxy and Flannel gone, every pod Running, 11 Argo CD applications healthy.
- [x] Published names answer with the client address kept; pods and hosts on every node reach them through
      the shared address, also after the address moved to another server.
- [x] Pods reach PostgreSQL with their node's address; the existing network policies are enforced.
- [x] Pod-to-pod throughput measured before and after.
- [x] Hubble's interface published at `hubble.doku-lab.net` behind Authentik, LAN only.
- [x] Cilium and Hubble metrics in VictoriaMetrics with four alerts.
- [x] VM snapshots `pre_cilium` deleted (operator's word, 2026-12-01).
- [ ] Grafana dashboard for the pod network; DNS visibility policy; first restricting policies.

## Verification

```
make k3s-cluster-check && make authentik-check && make observability-check && make argocd-check && make dns-check
kubectl -n kube-system exec ds/cilium -c cilium-agent -- cilium-dbg status
scripts/secrets.py run /k3s -- make k3s-cluster-configure K3S_CLUSTER_CONFIGURE_APPROVED=yes   # changed=0
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| `tests/k3s-cluster.py` | Flannel, policy controller and kube-proxy off together; chart pinned and bootstrapped; ranges equal in both files; Traefik's two policies; files-only switch in role and Makefile | `make k3s-cluster-check` | PASS 2026-12-01 |
| `tests/authentik.py` | Hubble's blueprint, the outpost list, the route with both middlewares, a sign-in check | `make authentik-check` | PASS 2026-12-01 |
| `tests/observability.py` | Cilium scrape with a keep-list without histograms, four alerts | `make observability-check` | PASS 2026-12-01 |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Rehearsal, first attempt (kube-proxy kept) | failed: `failed to find plugin "portmap" in path [/opt/cni/bin]`, no pod sandbox; rolled back by snapshot, API back in 39 s | two VMs on `pve-lab`, destroyed afterwards | 2026-12-01 |
| Rehearsal, one step | every check passed; found and fixed the refusal on the holder of the shared address (`internalTrafficPolicy: Local`); a normal playbook run changed nothing | same | 2026-12-01 |
| Production conversion | k3s stopped → all pods Running in 4 min 16 s; `cilium-dbg status`: 1.20.5, KubeProxyReplacement True, routing Native, masquerading BPF, controllers 113/113 healthy | `.local/audit/cilium/` on the workstation | 2026-12-01 |
| Published names | 27 of 29 answer; `dropper` and `pbs` time out because their backends (`.90`, `.15`) are powered off, as before | curl from the workstation | 2026-12-01 |
| Through the shared address from inside | hosts and pods on the three nodes: HTTP 200 on the sign-in endpoint; again after the address moved (60 requests during the move, none failed) | lease `plndr-cp-lock` handed to `k3s-server-03` | 2026-12-01 |
| Convergence | `make k3s-cluster-configure`: `changed=0` on the three servers | | 2026-12-01 |
| Monitoring | no scrape target down, no alert firing | VictoriaMetrics | 2026-12-01 |
| Throughput | 5.71 → 8.96 Gbit/s pod to pod, 46.1 → 60.0 on one node, MTU 1450 → 1500 | table in the audit report | 2026-12-01 |
| Hubble published | pushed; `make authentik-deploy`: application `hubble` (Proxy Provider, open to `homelab-admins`); `make dns-configure`: `changed=5` on both resolvers; the `ingress` Application object applied by hand (`kubectl apply -f services/argocd/apps/ingress.yaml`, the diff showed the Hubble source only); `scripts/sso-check.py hubble`: HTTP 302 without a session, page HTTP 200 signed in | `aa4b885` | 2026-12-01 |
| Cilium metrics and alerts | seven targets up (agent and Hubble on three nodes, operator), 334 series under 25 names, about 196 flows/s; the four `Cilium*` rules loaded and healthy, none firing | VictoriaMetrics, vmalert | 2026-12-01 |
| etcd WAL fsync, later the same day | mean 2.3 / 2.1 / 5.3 ms on servers 01 / 02 / 03, snapshots still in place: server 03 is back at its level from before the conversion (5.8 ms) | VictoriaMetrics, 15-minute rate | 2026-12-01 |
| Snapshots deleted | `qm delsnapshot <vmid> pre_cilium` on VMs 310, 311 and 312, three nodes Ready; mean etcd WAL fsync afterwards 2.5 / 2.0 / 4.1 ms on servers 01 / 02 / 03 (5.8 ms on server 03 before the conversion) | Proxmox, VictoriaMetrics | 2026-12-01 |
| Cilium CLI (`cilium connectivity test`) | not run: downloading the binary was not permitted in this session; the rehearsal's own checks stood in | | 2026-12-01 |

## Completion summary

Remaining: Grafana dashboard for the pod network, DNS visibility policy and first restricting policies as
follow-up work. There is no snapshot to roll back to any more: the way back is the role with `k3s_cni: flannel`
and the procedure above.
