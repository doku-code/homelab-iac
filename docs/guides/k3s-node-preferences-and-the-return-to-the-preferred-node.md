---
id: GUIDE-k3s-node-preferences-and-the-return-to-the-preferred-node
title: k3s node preferences and the return to the preferred node
summary: Where each application workload prefers to run, how to read and change a preference, how to pause the descheduler, and what the lead checks at rollout.
type: guide
status: current
importance: 3
created: 2026-12-13
updated: 2026-12-13
tags: [guide, k3s, scheduling]
topics: [node-affinity, descheduler, placement]
source_paths: [services/scheduling/placement.yaml, services/scheduling/descheduler.yaml, services/scheduling/descheduler-policy.yaml, services/scheduling/descheduler-gate.py, ansible/roles/k3s/tasks/main.yml, tests/node-placement.py]
related: [REF-kubernetes-descheduler-0-37-0-node-affinity-plugin-evictor-a, ADR-011, ADR-021]
---

# k3s node preferences and the return to the preferred node

Kubernetes places a pod once and never moves it back. On 2026-12-12 `k3s-server-02` rebooted: its pods landed on the
two other servers and stayed there, node 3 at 84 % memory and node 2 at 19 %. Two pieces fix that (#544):

1. **A preferred node for every application workload**, declared in one file and read by the scheduler as a
   *preferred* node affinity: a workload still starts anywhere when its preferred node is down.
2. **A bounded return**: every 10 minutes the Kubernetes descheduler evicts at most two pods that run on a node
   scoring lower than another Ready node for their own preference, once the cluster has settled. The scheduler then
   places the replacement. Free memory on a node never moves anything: no utilisation-based plugin is enabled.

Upstream behaviour at the pinned version, and its gaps: [descheduler 0.37.0
reference](../reference/external/kubernetes-descheduler-0-37-0-node-affinity-plugin-evictor-a.md).

## Where each workload prefers to run

The one declaration is [`services/scheduling/placement.yaml`](../../services/scheduling/placement.yaml); each
application there carries its reason (`why`). The k3s role labels each node `doku-lab.net/slot`:

| Node | Host | Memory | Slot | Applications homed there |
|------|------|--------|------|--------------------------|
| k3s-server-02 | pve-core | 12 GB | `core` | OpenProject, Homepage, Wiki.js, Headlamp |
| k3s-server-01 | pve-compute | 8 GB, 6 cores | `compute` | Windmill, NetBox, monitoring (Alloy, kube-state-metrics, TrueNAS exporters), Renovate runs |
| k3s-server-03 | pve-lab | 8 GB | `buffer` | none: pve-lab is the buffer host, last choice |

Every workload gets the same two terms: weight 100 for its slot, weight 10 for "any node but the buffer". A node
therefore scores 110, 10 or 0. The split follows memory: OpenProject, the largest consumer, is on the 12 GB node, and
Windmill's script workers are on the 6-core node. `budget_mib` caps the memory requests homed on each main node, so
that each keeps room for the other's pods while that node is away.

Not covered: Argo CD and cert-manager (platform, doku-high: placed anywhere, never evicted), the system pods of
kube-system, and DaemonSets.

## How to read and change a preference

- Read it in `placement.yaml` (slot and reason). The affinity block itself sits in the workload's values or manifest,
  under a comment pointing back to `placement.yaml`. `tests/node-placement.py` lists where each chart takes it
  (`VALUE_PATHS`).
- To move an application, change its `slot` in `placement.yaml`, then change the `values: [<slot>]` of its affinity
  blocks to match. Run `.venv/bin/python tests/node-placement.py`: it fails on any workload whose affinity does not
  match its slot, on a home budget exceeded, and on a declared `requests_mib` that differs from the rendered manifests.
  After the merge, Argo CD rolls the pods. That rollout places the new pods by the new preference, and the descheduler
  finishes whatever the scheduler left elsewhere.
- A new application gets an entry in `placement.yaml` (or `not_applications`) and the affinity in each of its
  workloads, in the change that deploys it. The test fails on an Argo CD application that is in neither list.
- A new node gets an entry under `nodes`. A node without one gets no label and scores like "any node but the buffer".
  The label is applied by `make k3s-cluster-configure` (task "Label this node with its placement slot"). k3s's own
  `node-label` option only applies when a node registers, so the role uses kubectl.

## The return: what moves, when, and the bounds

All bounds are values in Git, held by `tests/node-placement.py`:

| Bound | Value | Where | Why |
|-------|-------|-------|-----|
| Interval | every 10 minutes | `descheduler.yaml` `schedule` | Low frequency: a pod goes home within one interval after the conditions below |
| Settling time | node Ready for 15 minutes | `descheduler.yaml` `SETTLE_SECONDS` | A node that just came back (k3s restarting, images pulling) is not trusted at once |
| Cluster calm | no node cordoned or NotReady; every pod of the acted-on namespaces Running and Ready | `descheduler-gate.py` | Nothing moves during a drain or maintenance. A service's next piece moves only after the previous eviction is back |
| Evictions per run | at most 2 | `descheduler-policy.yaml` `maxNoOfPodsToEvictTotal` | Little movement at once |
| Per namespace per run | at most 1 | `maxNoOfPodsToEvictPerNamespace` | Never two pieces of one service at once (one replica per service) |
| Minimum pod age | 30 minutes | `minPodAge` | What was just placed is not moved again: a pod is evicted at most once per 30 minutes, so it cannot flap |
| Namespaces | headlamp, homepage, monitoring, netbox, openproject, wiki, windmill | `namespaces.include` | kube-system, argocd, cert-manager, renovate and every other namespace are never touched |
| Priority | below doku-high | `priorityThreshold` | Argo CD, cert-manager and the system classes are never evicted |
| Node-local data | a pod with a `local-path` claim never moves | `podProtections` | emptyDir is allowed: in these namespaces it is scratch or a copy rebuilt at start. OpenProject's local-path tmp volumes are ephemeral volumes, recreated with the pod. A hostPath in an application workload fails the test |
| Fits elsewhere | the pod must fit another Ready node | `nodeFit: true` | No eviction into a cluster with no room |
| PodDisruptionBudgets | respected | eviction API | Evictions go through the API, never a direct delete |

In practice: after a node restart, its displaced pods return about 15 to 25 minutes after the node is Ready, two at a
time, each service one piece at a time. After a drain, they return 30 to 40 minutes after their move (their minimum
age), once the node is uncordoned. While a main node is away, its pods that landed on the buffer move to the other
main node (10 beats 0), and later back home (110 beats 10). That is the only case where a pod moves twice.

Known limit: the descheduler compares preference weights without checking that the better node has room for the
pod. If a preferred node is full by requests, a pod there can be evicted and placed back where it was. That repeats
at most once per 30 minutes per pod (minimum age), and the home budgets keep it from being the normal case. It shows
in the logs as the same pod evicted again and again.

## What moved, and the alert

- `kubectl --context doku-lab -n kube-system get jobs -l app.kubernetes.io/name=descheduler` lists the last runs.
  Then `kubectl ... logs job/<name> -c gate` shows the gate's decision ("settled" or "paused this run: <reasons>"),
  and `-c descheduler` shows `Evicted pod` with the pod, its node and the strategy.
- The same lines are in Loki, kept by the cluster's collector: `{namespace="kube-system", container=~"gate|descheduler"}`.
  Each eviction is also an Event on the pod ("pod eviction from <node> node by sigs.k8s.io/descheduler").
- `NodePreferenceReturnStale` (warning): no successful run for an hour while the CronJob is not suspended. A paused
  run still succeeds, so this fires only when the gate cannot read the cluster or the descheduler fails.

## How to pause it

- **Pause:** set `suspend: true` on the CronJob in `services/scheduling/descheduler.yaml` and merge. Argo CD applies
  it, and its selfHeal would revert a `kubectl patch`. Resume by setting it back to `false`. The preferences keep
  steering new placements either way.
- **For a maintenance window, nothing is needed:** a cordoned node pauses every run (the gate), and the settling time
  holds things after the node comes back.
- **It pauses itself** while any pod of the acted-on namespaces is not Ready (a crash loop, a failed rollout): the
  gate's line names it, and `PodNotReady` already reports it. Nothing moves until that pod is fixed.
- **Stop one pod from moving:** move its application to `return: false` in `placement.yaml` and remove its namespace
  from `namespaces.include` and `NAMESPACES` (the test keeps the three in step).

## What the lead checks at rollout

The worker applies nothing. The lead:

1. Merges, then runs `make k3s-cluster-configure` (or only its label task) so that the three nodes carry
   `doku-lab.net/slot`: `kubectl --context doku-lab get nodes -L doku-lab.net/slot`.
2. Lets Argo CD sync `scheduling` and the applications. The applications' pods roll once, because their spec gained the
   affinity. The CronJob, ServiceAccount, ClusterRole, ClusterRoleBinding and the two ConfigMaps appear in kube-system.
3. Reads the first runs. Expect "settled" with no eviction, or the evictions of pods that were already off their slot,
   at most two per run.
4. Drains one main node (`kubectl drain --ignore-daemonsets --delete-emptydir-data`). The gate logs "paused this
   run: node … is cordoned" and nothing else moves.
5. Uncordons it. After the displaced pods are 30 minutes old (and the node has been Ready for 15 minutes), each run
   moves at most two of them back, never two of one namespace. Within about an hour every displaced pod is back,
   and no other pod was evicted (`Evicted pod` lines name only displaced pods).
6. Records the observed timings and any pod that did not return on #544.
