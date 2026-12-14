---
id: REF-kubernetes-descheduler-0-37-0-node-affinity-plugin-evictor-a
title: "Kubernetes descheduler 0.37.0: node affinity plugin, evictor and limits"
summary: What descheduler v0.37.0 does with preferred node affinity, what nodeFit checks, the evictor's protections and limits, and the gaps the gate covers.
type: library-reference
status: current
importance: 3
technology: kubernetes-descheduler
version: v0.37.0
source: https://github.com/kubernetes-sigs/descheduler/tree/v0.37.0
source_authority: official
verified: 2026-12-13
created: 2026-12-13
updated: 2026-12-13
tags: [reference, external, k3s, scheduling]
topics: [descheduler, node-affinity, eviction]
source_paths: [services/scheduling/descheduler.yaml, services/scheduling/descheduler-policy.yaml, services/scheduling/descheduler-gate.py]
related_tasks: []
related_milestones: []
related_implementations: [services/scheduling/descheduler.yaml, services/scheduling/descheduler-policy.yaml, services/scheduling/descheduler-gate.py, services/scheduling/placement.yaml]
---

<!--
Library/SDK reference: the subset that matters to this project, pinned to a version.
Label statements: [verified: source], [observed: project], [inferred], [unverified].
-->

# Kubernetes descheduler 0.37.0: node affinity plugin, evictor and limits

## Purpose

The return of a pod to its preferred node after that node comes back (#544). Kubernetes itself never moves a running
pod; the descheduler evicts pods that a policy says are misplaced, and the scheduler places their replacements.
Release v0.37.0 (2026-10-04), image `registry.k8s.io/descheduler/descheduler:v0.37.0` (manifest list digest
`sha256:88deef34ff5c85cb69676d7073dd641bd5c35b156bc1ef4a35ca8fbf9644da98`, read from the registry on 2026-12-13).

## Usage in this project

A CronJob in kube-system every 10 minutes (`services/scheduling/descheduler.yaml`), one profile with one plugin,
`RemovePodsViolatingNodeAffinity` for `preferredDuringSchedulingIgnoredDuringExecution` only
(`descheduler-policy.yaml`). A gate init container (`descheduler-gate.py`) hands the descheduler either that policy or
a policy without a plugin (`descheduler-paused.yaml`). The preferences themselves: `services/scheduling/placement.yaml`.
Guide: [node preferences](../../guides/k3s-node-preferences-and-the-return-to-the-preferred-node.md).

## Key APIs

| API | Notes |
|-----|-------|
| `RemovePodsViolatingNodeAffinity`, `nodeAffinityType` | Values `requiredDuringSchedulingIgnoredDuringExecution` and `preferredDuringSchedulingIgnoredDuringExecution`; an unknown value is logged and skipped at run time, not rejected. Preferred: a pod is a candidate when it has a preferred term, passes the evictor's filter, fits *any* Ready node (the current one included), and the best preferred weight over the Ready nodes is greater than its current node's. [verified: pkg/framework/plugins/removepodsviolatingnodeaffinity/node_affinity.go] |
| best weight | `GetBestNodeWeightGivenPodPreferredAffinity` sums the matching terms' weights per node over every Ready node passed in, without a fit check. [verified: pkg/descheduler/node/node.go] |
| Ready nodes | Only nodes whose Ready condition is True; a cordoned (unschedulable) node is still listed (its check is commented out). [verified: node.go `IsReady`, `ReadyNodes`] |
| `DefaultEvictor.nodeFit` | Default false. When true, the filter requires the pod to fit some *other* node: node selector and required affinity, taints, unschedulable, inter-pod anti-affinity, resource requests. Not "fits the better node". [verified: node.go `NodeFit`, `PodFitsAnyOtherNode`] |
| `minPodAge` | `metav1.Duration` (e.g. `30m`), default 0: younger pods are not evicted. [verified: defaultevictor/types.go] |
| `priorityThreshold` | `value` or `name`; pods with a priority at or above it are not evicted. [verified: README] |
| `podProtections.defaultDisabled` | `PodsWithLocalStorage`, `DaemonSetPods`, `SystemCriticalPods`, `FailedBarePods` (protected by default). Local storage means a `hostPath` or `emptyDir` volume; generic ephemeral volumes are not counted. [verified: README, pkg/utils/pod.go] |
| `podProtections.extraEnabled` | `PodsWithPVC`, `PodsWithoutPDB`, `PodsWithResourceClaims`. `config.PodsWithPVC.protectedStorageClasses: [{name: …}]` narrows `PodsWithPVC` to claims of those classes. Only `persistentVolumeClaim` volumes count. The old booleans (`evictLocalStoragePods`, `ignorePvcPods`, …) are deprecated. [verified: README, types.go] |
| `namespaces.include` / `exclude` | Per plugin. [verified: README] |
| `maxNoOfPodsToEvictTotal`, `…PerNamespace`, `…PerNode` | Policy level, summed over the plugins, per run; unset means unlimited. Reaching one logs `Error evicting pod` at error level. [verified: README, pkg/descheduler/evictions/evictions.go] |
| eviction | Through the eviction subresource, so PodDisruptionBudgets hold. `Evicted pod` logged at V(1) with pod, reason, strategy, node, profile; a Normal Event "pod eviction from <node> node by sigs.k8s.io/descheduler". [verified: evictions.go] |
| never evicted | Static or mirror pods, bare pods, DaemonSet pods, system-critical pods, local-storage pods, pods being deleted (unless the protections are changed). The annotation `descheduler.alpha.kubernetes.io/evict` bypasses the evictor's checks: not used here. [verified: README] |
| validation | A profile without a deschedule or balance plugin passes validation; `DefaultEvictor` is added to filter and preEvictionFilter when not listed. [verified: pkg/descheduler/policyconfig.go] |
| RBAC | Upstream's ClusterRole: events (events.k8s.io), nodes, namespaces, pods, persistentvolumeclaims, pods/eviction, priorityclasses, poddisruptionbudgets, leases, metrics.k8s.io, plus a Role on Secrets. [verified: kubernetes/base/rbac.yaml] |
| metrics | `pods_evicted_total`, `loop_duration_seconds`, `strategy_duration_seconds` on :10258; a CronJob's pod lives seconds, so nothing scrapes them here. [verified: README] |

## Gotchas

- **No settling time.** Nothing in the descheduler waits for a node to have been Ready for some time: the gate does
  (`SETTLE_SECONDS`). [inferred from the sources above]
- **A cordoned node still counts as the better home**, so during a drain the plugin would evict the pods that prefer
  it again and again. The same holds for a node with a NoSchedule or NoExecute taint, or under memory, disk or PID
  pressure: the weight comparison reads labels only. The gate pauses every run in any of these cases, and while a
  node is not Ready. [inferred from node_affinity.go and node.go]
- **A limit of 0 is not documented as "none"**: the paused policy sets no limit and relies on having no plugin.
- **The better node need not have room.** The weight comparison does not check that the pod fits the better node, and
  `nodeFit` checks only that it fits some other node. A pod whose preferred node is full by requests can be evicted and
  placed back where it was. Bounded here by `minPodAge` (a pod is evicted at most once per 30 minutes), the per-run
  limits, and the memory budget per slot that `tests/node-placement.py` holds.
- **The scheduler decides the replacement.** A preferred term is one scoring plugin among others (resources, image
  locality); the replacement usually lands on the higher-weight node, not always. [inferred]
- `emptyDir` counts as local storage: with the default protection, Homepage and NetBox's Valkey (emptyDir) would never
  move. This project disables `PodsWithLocalStorage` and protects `local-path` claims instead.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-13 | Read README, node_affinity.go, node.go, pod.go, defaultevictor/types.go, policyconfig.go, evictions.go, rbac.yaml and cronjob.yaml at tag v0.37.0; release list on GitHub | Statements above marked verified |
| 2026-12-13 | Registry HEAD of the v0.37.0 manifest list | digest above |
| — | Live run on doku-lab | not verified (the lead's rollout) |
