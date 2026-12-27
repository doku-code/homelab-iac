---
title: k3s node preferences and the return to the preferred node
description: Where each application workload prefers to run, how to read and change a preference, how to pause the descheduler, and what the lead checks at rollout.
published: true
tags:
- guide
- current
- k3s
- scheduling
editor: markdown
date: '2026-12-21T00:00:00.000Z'
dateCreated: '2026-12-13T00:00:00.000Z'
---

# k3s node preferences and the return to the preferred node

> **ID:** GUIDE-k3s-node-preferences-and-the-return-to-the-preferred-node · **Type:** guide · **Status:** current · **Updated:** 2026-12-21 · **Source:** Homelab/homelab-iac · commit [32377dabf147](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/32377dabf147d2173076705998476c505da62525/docs/guides/k3s-node-preferences-and-the-return-to-the-preferred-node.md) · `docs/guides/k3s-node-preferences-and-the-return-to-the-preferred-node.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/k3s-node-preferences-and-the-return-to-the-preferred-node.md)
>
> **Related:** [Kubernetes descheduler 0.37.0: node affinity plugin, evictor and limits](/docs/reference/external/kubernetes-descheduler-0-37-0-node-affinity-plugin-evictor-a) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv)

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

The one declaration is [`services/scheduling/placement.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/scheduling/placement.yaml); each
application there carries its reason (`why`). The k3s role labels each node `doku-lab.net/slot`:

| Node | Host | Memory | Slot | Applications homed there |
|------|------|--------|------|--------------------------|
| k3s-server-02 | pve-core | 12 GB | `core` | OpenProject, Homepage, Wiki.js, Headlamp, vulnerability-lookup |
| k3s-server-01 | pve-management | 8 GB, 6 cores | `buffer` (normally `compute`) | NetBox, relieved ([Relief](#relief)) while `pve-management`'s port is faulty (below); normally Windmill, NetBox, monitoring (Alloy, kube-state-metrics, TrueNAS exporters), Renovate runs |
| k3s-server-03 | pve-lab | 8 GB | `buffer` | Windmill and monitoring, relieved ([Relief](#relief)) while `compute` is vacant (1296 of 2048 MiB of relief budget); otherwise none: pve-lab is the buffer host, last choice |

**Temporary: the `compute` slot is vacant** (WP #594). `k3s-server-01` moved from `pve-compute` to `pve-management`
on 2026-12-15, whose network port loses inbound frames ([known
issue](../issues/bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte.md)). Its slot in `placement.yaml` is
`buffer`, so the applications homed on `compute` find no node scoring 110 and take the 10 of `k3s-server-02`; the
descheduler returns what runs on `k3s-server-01` there. The workloads' affinity blocks are unchanged. `k3s-server-02`
then carried both homes, the case the budgets were sized for (the other main node away), until it had no room left:
since #736 NetBox and Windmill are relieved to the two buffer nodes ([Relief](#relief)), and since #1041 (12 %
memory available) monitoring to `k3s-server-03` too: `k3s-server-02` holds 5008 + 2208 MiB of requests on 12 GB
(5008 + 2480 before). OpenProject stays there: its 2400 MiB exceed every relief budget. An application of the `core`
slot cannot be relieved while `k3s-server-02` is labelled `core`: that node scores 110 for it, a relief node 100 (the
most one term may weigh). Renovate's run cannot land beside OpenProject's web pod
and goes to a buffer. To end it: set `slot: compute` back on that line, merge, then run `make k3s-cluster-configure` so the role
relabels the node.

Every workload gets the same two terms: weight 100 for its slot, weight 10 for "any node but the buffer". A node
therefore scores 110, 10 or 0. The split follows memory: OpenProject, the largest consumer, is on the 12 GB node, and
Windmill's script workers are on the 6-core node. `budget_mib` caps the memory requests homed on each main node, so
that each keeps room for the other's pods while that node is away. The budget does not count what has no preference:
the system pods of kube-system, Argo CD, cert-manager, and Renovate's run (1536 MiB for up to an hour every four
hours, preferring compute). Those take from that room on whichever main node they land.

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

## Relief

A relief is a temporary, declared exception: one application runs on a buffer node instead of its slot, because its
slot's node cannot take it (#736, the operator's decision on #724, while `compute` is vacant). It is declared on the
application in `placement.yaml`:

```yaml
relief: {node: k3s-server-03, until: "...", reason: "..."}
return: false
```

The rule, held by `tests/node-placement.py`:

- **One more preferred term, first**: weight 100 on `kubernetes.io/hostname In [<node>]`, in every affinity block of
  the application. Its two usual terms are kept. Nothing is required, so when the relief node is away the
  application falls back to a main node as before. 100 is the most one preferred term may weigh (the API refuses
  more). The relief node therefore scores 100, the core node 10 and the other buffer 0. The test requires the relief
  node to score the most of all nodes as `placement.yaml` labels them; if `compute` came back while a relief to
  another node still stood, the test would fail.
- **Only on a buffer node with a relief budget** (`relief_budget_mib`, 2048 MiB of requests on each buffer node). The
  relieved application's `requests_mib` count there, not on its slot's budget.
- **Out of the return** (`return: false`): its namespace leaves the descheduler's policy and the gate's list. A pod
  the scheduler placed on a main node while the relief node was away stays there; the next rollout or restart takes it
  back to the relief node.
- **Stated**: `until` (the condition that ends it) and `reason`.

To remove a relief: delete its `relief` and `return: false` in `placement.yaml`, delete the hostname term from its
values, and run the test. The test fails if the slot's budget no longer holds the application (it counts there again).
After the merge, Argo CD rolls the pods to the slot's node, and the descheduler returns it again from then on.

## The return: what moves, when, and the bounds

All bounds are values in Git, held by `tests/node-placement.py`:

| Bound | Value | Where | Why |
|-------|-------|-------|-----|
| Interval | every 10 minutes | `descheduler.yaml` `schedule` | Low frequency: a pod goes home within one interval after the conditions below |
| Settling time | node Ready for 15 minutes | `descheduler.yaml` `SETTLE_SECONDS` | A node that just came back (k3s restarting, images pulling) is not trusted at once |
| Cluster calm | no node cordoned or NotReady; every pod of the acted-on namespaces Running and Ready | `descheduler-gate.py` | Nothing moves during a drain or maintenance. A service's next piece moves only after the previous eviction is back |
| Node health | no NoSchedule or NoExecute taint, no `*Pressure` condition on any node | `descheduler-gate.py` | The descheduler ignores both when it weighs a home: a pod would be evicted toward a node that refuses it, and placed back where it was, at every run |
| Evictions per run | at most 2 | `descheduler-policy.yaml` `maxNoOfPodsToEvictTotal` | Little movement at once |
| Per namespace per run | at most 1 | `maxNoOfPodsToEvictPerNamespace` | Never two pieces of one service at once (one replica per service) |
| Minimum pod age | 30 minutes | `minPodAge` | What was just placed is not moved again: a pod is evicted at most once per 30 minutes, so it cannot flap |
| Namespaces | headlamp, homepage, openproject, penpot, wiki | `namespaces.include` | kube-system, argocd, cert-manager, renovate, vulnerability-lookup and every other namespace are never touched; netbox, windmill and monitoring are out while they are relieved ([Relief](#relief)) |
| Priority | below doku-high | `priorityThreshold` | Argo CD, cert-manager and the system classes are never evicted |
| Node-local data | a pod with a `local-path` claim never moves | `podProtections` | emptyDir is allowed: in these namespaces it is scratch or a copy rebuilt at start. OpenProject's local-path tmp volumes are ephemeral volumes, recreated with the pod. A hostPath in an application workload fails the test |
| Fits elsewhere | the pod must fit another Ready node | `nodeFit: true` | No eviction into a cluster with no room |
| PodDisruptionBudgets | respected | eviction API | Evictions go through the API, never a direct delete |

In practice: after a node restart, its displaced pods return about 15 to 25 minutes after the node is Ready, two at a
time, each service one piece at a time. After a drain, they return 30 to 40 minutes after their move (their minimum
age), once the node is uncordoned. While a main node is away, its pods that landed on the buffer move to the other
main node (10 beats 0), and later back home (110 beats 10). That is the only case where a pod moves twice.

Every node counts in the gate, the buffer included: while node 3 is NotReady, nothing returns between the two main
nodes either, and each paused run still counts as a success (the gate's line says why it paused). This is deliberate:
a cluster with a node away is not settled, and the pods it displaced are about to land somewhere.

There is no time window (moves at night only, say). The moves are already rare and bounded, and the operator asked
for a return as soon as the preferred node is available. Making a move safe at any hour would take a
PodDisruptionBudget, and a budget on a single replica blocks every eviction, drains included.

Known limit: the descheduler compares preference weights without checking that the better node has room for the
pod. If a preferred node is full by requests, a pod there can be evicted and placed back where it was. That repeats
at most once per 30 minutes per pod (minimum age), and the home budgets keep it from being the normal case. Three
evictions of one workload within six hours fire `NodePreferenceEvictionsRepeated` (below); two are the legitimate
maximum per outage.

## What moved, and the alert

- `kubectl --context doku-lab -n kube-system get jobs -l app.kubernetes.io/name=descheduler` lists the last runs.
  Then `kubectl ... logs job/<name> -c gate` shows the gate's decision ("settled" or "paused this run: <reasons>"),
  and `-c descheduler` shows `Evicted pod` with the pod, its node and the strategy.
- The same lines are in Loki, kept by the cluster's collector: `{namespace="kube-system", container=~"gate|descheduler"}`.
  Each eviction is also an Event on the pod ("pod eviction from <node> node by sigs.k8s.io/descheduler").
- `NodePreferenceReturnStale` (warning): no successful run for an hour while the CronJob is not suspended, or none
  ever, an hour after the CronJob was created. A paused run still succeeds, so this fires only when the gate cannot
  read the cluster or the descheduler fails.
- `NodePreferenceEvictionsRepeated` (warning, Loki's ruler, `services/observability/log-alerts.yml`): one workload
  evicted three times in six hours. Its preferred node is probably full by requests (`kubectl describe node`), or
  something else keeps the scheduler from placing it there.

## How to pause it

- **Pause:** set `suspend: true` on the CronJob in `services/scheduling/descheduler.yaml` and merge. Argo CD applies
  it, and its selfHeal would revert a `kubectl patch`. Resume by setting it back to `false`. The preferences keep
  steering new placements either way. It was turned on on 2026-12-14, after the rollout checks below.
- **For a maintenance window, nothing is needed:** a cordoned or tainted node pauses every run (the gate), and the
  settling time holds things after the node comes back.
- **It pauses itself** while any pod of the acted-on namespaces is not Ready (a crash loop, a failed rollout): the
  gate's line names it, and `PodNotReady` already reports it. Nothing moves until that pod is fixed.
- **Stop one pod from moving:** move its application to `return: false` in `placement.yaml` and remove its namespace
  from `namespaces.include` and `NAMESPACES` (the test keeps the three in step).

## What the lead checks at rollout

The worker applies nothing. Merging is the rollout: Argo CD syncs main automatically. **The merge itself restarts every
application pod once**, because each pod template gains the affinity. The scheduler then places each new pod by its
preference, so most land at home at once. The descheduler shipped suspended and was turned on on 2026-12-14 after these checks.

1. Merges at a quiet moment and lets Argo CD sync `scheduling` and the applications. Every application pod rolls once,
   one replica each, so each service is briefly unavailable. The CronJob (suspended), ServiceAccount, ClusterRole,
   ClusterRoleBinding and the two ConfigMaps appear in kube-system.
2. Runs `make k3s-cluster-configure` (or only its label task) so that the three nodes carry `doku-lab.net/slot`:
   `kubectl --context doku-lab get nodes -L doku-lab.net/slot`. Before the labels exist, every node scores 10 and
   the preferences change nothing.
3. Previews what a run would evict, with nothing evicted. `services/scheduling/descheduler-dry-run.py` prints a Job
   built from the CronJob: the same service account, gate, policies and image, with the descheduler container named
   `descheduler-preview` so its lines never count towards `NodePreferenceEvictionsRepeated`. Run the dry run first:

   ```sh
   python3 -I services/scheduling/descheduler-dry-run.py | kubectl --context doku-lab create -f -
   sleep 90
   kubectl --context doku-lab -n kube-system logs -l doku-lab.net/descheduler-preview=dry-run -c gate
   kubectl --context doku-lab -n kube-system logs -l doku-lab.net/descheduler-preview=dry-run -c descheduler-preview --tail=-1
   kubectl --context doku-lab -n kube-system delete job -l doku-lab.net/descheduler-preview=dry-run
   ```

   It runs `--dry-run` every 20 seconds until it is deleted (or killed at 300 s). **Read the second cycle and the
   ones after it, never the first.** In v0.37.0 a dry run talks to a fake client that is filled asynchronously from
   the real informers, and nothing waits for that copy before the first cycle. So the first cycle can see no pod and
   report `evictedPods=0` while pods sit off their slot (observed on 2026-12-14; reference, "Dry run"). A dry-run
   candidate shows as `"Evicted pod in dry run mode"` with its pod and node, at most two per cycle, one per namespace.
   If the later cycles also show none while `kubectl get pods -o wide` shows application pods on the buffer, run the
   probe:

   ```sh
   python3 -I services/scheduling/descheduler-dry-run.py --probe | kubectl --context doku-lab create -f -
   kubectl --context doku-lab -n kube-system wait --for=condition=complete job -l doku-lab.net/descheduler-preview=probe --timeout=300s
   kubectl --context doku-lab -n kube-system logs -l doku-lab.net/descheduler-preview=probe -c probe-limit
   kubectl --context doku-lab -n kube-system logs -l doku-lab.net/descheduler-preview=probe -c descheduler-preview --tail=-1
   ```

   The probe is one real run on the real cache, as the CronJob runs, but an init container first sets
   `maxNoOfPodsToEvictPerNamespace` to 0 in the policy the gate wrote. Upstream refuses an eviction over a limit
   before it calls the eviction API, so every candidate appears as `"Evicting pod"` followed by `"Error evicting
   pod" … namespace eviction limit exceeded`, and none is evicted. If the policy does not have exactly the expected
   limit line, the init container fails and the descheduler never starts. A candidate list that names the pods off
   their slot means the policy is right. An empty list means no pod passed a filter: read `--v 4` (add `--v`, `"4"`
   to the printed args) for each pod's `Pod fails the following checks` line.
4. Starts one real run by hand and reads it: `kubectl --context doku-lab -n kube-system create job descheduler-first
   --from=cronjob/descheduler`, then the logs of `-c gate` and `-c descheduler`. Expect "settled" and at most two
   `Evicted pod` lines, for pods the preview named. To read the gate alone, cordon a node first: the run must
   then say "paused this run" and evict nothing.
5. Turns it on in a commit: `suspend: false` in `services/scheduling/descheduler.yaml` (and in the assertion of
   `tests/node-placement.py`), with what steps 3 and 4 showed recorded on the work package.
6. Drains one main node (`kubectl drain --ignore-daemonsets --delete-emptydir-data`). The gate logs "paused this
   run: node … is cordoned" and nothing else moves.
7. Uncordons it. After the displaced pods are 30 minutes old (and the node has been Ready for 15 minutes), each run
   moves at most two of them back, never two of one namespace. Within about an hour every displaced pod is back,
   and no other pod was evicted (`Evicted pod` lines name only displaced pods).
8. Records the observed timings and any pod that did not return on #544.
