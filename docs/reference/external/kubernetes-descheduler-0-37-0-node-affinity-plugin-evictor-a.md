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
updated: 2026-12-14
tags: [reference, external, k3s, scheduling]
topics: [descheduler, node-affinity, eviction]
source_paths: [services/scheduling/descheduler.yaml, services/scheduling/descheduler-policy.yaml, services/scheduling/descheduler-gate.py, services/scheduling/descheduler-dry-run.py]
related_tasks: []
related_milestones: []
related_implementations: [services/scheduling/descheduler-dry-run.py, services/scheduling/descheduler.yaml, services/scheduling/descheduler-policy.yaml, services/scheduling/descheduler-gate.py, services/scheduling/placement.yaml]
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
- **A limit of 0 means "none allowed"**, not "unlimited" ("Dry run" below). The paused policy still sets no limit and relies on having no plugin.
- **The better node need not have room.** The weight comparison does not check that the pod fits the better node, and
  `nodeFit` checks only that it fits some other node. A pod whose preferred node is full by requests can be evicted and
  placed back where it was. Bounded here by `minPodAge` (a pod is evicted at most once per 30 minutes), the per-run
  limits, and the memory budget per slot that `tests/node-placement.py` holds.
- **The scheduler decides the replacement.** A preferred term is one scoring plugin among others (resources, image
  locality); the replacement usually lands on the higher-weight node, not always. [inferred]
- `emptyDir` counts as local storage: with the default protection, Homepage and NetBox's Valkey (emptyDir) would never
  move. This project disables `PodsWithLocalStorage` and protects `local-path` claims instead.

## Dry run

`--dry-run` does not run the plugin on the cluster's cache: it builds a second descheduler on a fake client. In
v0.37.0 that fake client is filled asynchronously, and nothing waits for it before the first cycle. [verified: source
at v0.37.0, lines below]

- `bootstrapDescheduler` (pkg/descheduler/descheduler.go 405-433) first builds the descheduler on the real client and
  informer factory. With `DryRun` it then builds `newDefaultKubeClientSandbox` and **replaces** the descheduler with
  one on `kubeClientSandbox.fakeClient()` and `fakeSharedInformerFactory()`. The profiles, the pod lister
  (`BuildGetPodsAssignedToNodeFunc`) and the node list of `runProfiles` all read the fake factory (descheduler.go
  124-130, 201-212, 265).
- The sandbox (kubeclientsandbox.go 98-202) copies pods, nodes, namespaces, priorityclasses, poddisruptionbudgets and
  persistentvolumeclaims by adding **event handlers** to the real informers. Each handler calls
  `fakeKubeClient.Tracker().Add`, which reaches the fake informers through a fake watch. The handler registrations
  are discarded (`_, err = informer.Informer().AddEventHandler(...)`, line 148), so nothing can wait for them.
- The init function (descheduler.go 440-458) starts the fake factory and waits for **its** cache sync first. That
  sync is of an empty fake client. It then starts the real factory and waits for the real informers' stores
  (`sharedInformerFactory.WaitForCacheSync`, line 453). That wait is for the real stores, not for the handlers'
  deliveries to the fake client. `podEvictor.WaitForEventHandlersSync` (line 458) waits only for the evictor's own
  handlers on the fake pod informer, registered only with the `EvictionsInBackground` gate (evictions.go 304-412).
  The first `runDeschedulerLoop` follows at once.
- Upstream's own tests confirm the gap: after `bootstrapDescheduler` in dry-run mode, `initDescheduler` polls for up
  to 5 s until every node and pod "has propagated to the indexer" (descheduler_test.go 235-262) before it runs a
  cycle. The command has no such wait.

So the first dry-run cycle can see the nodes but none, or only some, of the pods, and report `evictedPods=0`.
Observed on doku-lab on 2026-12-14 at 01:08 UTC: "Processing node" for all three nodes, then `evictedPods=0`
in 0.2 ms, with headlamp, netbox, netbox-valkey, openproject-cache and openproject-worker-default on the buffer.
[observed: project] Why this is the cause, from the per-pod logging at `--v 5`:

| Where a pod of an included namespace stops | What it logs |
|---|---|
| any evictor check (bare pod, priority, `minPodAge`, PVC class, terminating) | `Pod fails the following checks` at V(4) (defaultevictor.go 497) |
| `nodeFit` / `PodFitsAnyNode` | `Pod fits on node` or `Pod does not fit on node` at V(4) (node.go 197, 201) |
| every filter passed | `Evicting pod` at V(1) (node_affinity.go 143) |
| `namespaces.include` | nothing (pods.go 106): applies only to the other namespaces |

No per-pod line at all means the lister returned no running pod of the seven namespaces on any node. That rules out
`nodeFit`, the weight comparison, `podProtections`, `priorityThreshold` and `minPodAge`: each of these would have
logged the pod. The other candidates:

- `namespaces.include` sits under the plugin's args, which matches `RemovePodsViolatingNodeAffinityArgs.Namespaces`
  (types.go). The filter is set membership on `pod.Namespace`.
- RBAC: with `--dry-run` the real factory still lists and watches all six resources above. A forbidden list makes
  the reflector retry, so `WaitForCacheSync` would never return and the job would hit `activeDeadlineSeconds`. The
  job completed, so the ClusterRole is enough.
- The weight comparison: two matching terms add up (`utils.GetNodeWeightGivenPodPreferredAffinity`, predicates.go
  267-287). Home scores 110, the other main node 10, the buffer 0, and 110 > 0 evicts.
  `tests/node-placement.py` (`test_policy_decides_the_observed_pods`) evaluates the policy this way on the observed
  pods.

The scheduled run, without `--dry-run`, reads the real factory after `WaitForCacheSync`, so this gap does not apply to
it. [inferred from the same lines] A dry run is therefore read from its second cycle on (`--descheduling-interval`),
and a preview on the real cache uses a policy limit of 0 instead (below). Both are built by
`services/scheduling/descheduler-dry-run.py`.

- **A limit of 0 refuses before the API.** `EvictPod` checks the total, per-node and per-namespace limits before
  `evictPod` calls the eviction subresource (evictions.go 503-570). A refusal is an `EvictionNamespaceLimitError`, and
  the plugin logs it as `eviction failed` and goes on to the next pod (node_affinity.go 143-156). So
  `maxNoOfPodsToEvictPerNamespace: 0` names every candidate (`Evicting pod`) and evicts none. A total limit of 0 would
  stop the plugin at the first candidate (`EvictionTotalLimitError`: `return nil`). No validation rejects 0.
  [verified: evictions.go, node_affinity.go, policyconfig.go]
- `--dry-run` logs `"Evicted pod in dry run mode"` (evictions.go 600-602). That line contains "Evicted pod", so the
  preview's container is not named `descheduler`, and `NodePreferenceEvictionsRepeated` does not count it.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-13 | Read README, node_affinity.go, node.go, pod.go, defaultevictor/types.go, policyconfig.go, evictions.go, rbac.yaml and cronjob.yaml at tag v0.37.0; release list on GitHub | Statements above marked verified |
| 2026-12-13 | Registry HEAD of the v0.37.0 manifest list | digest above |
| 2026-12-14 | Read descheduler.go, kubeclientsandbox.go, evictions.go, defaultevictor.go, constraints.go, node.go, predicates.go, pods.go, node_affinity.go, descheduler_test.go and cmd/descheduler/app at tag v0.37.0; `git log v0.37.0..master` on those paths is empty | "Dry run" above |
| 2026-12-14 | Dry-run job on doku-lab (the lead) | `evictedPods=0`, no per-pod line at `--v 5` [observed] |
| — | Dry run read from its second cycle, or the probe | not verified (the lead's rollout, guide step 3) |
