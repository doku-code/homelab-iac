---
id: TASK-115
title: "k3s capacity for the loss of one node (N-1): assessment, VM memory, requests and reserved memory"
summary: Assess the three k3s servers and their hosts, set an N-1 memory target, then apply VM memory, kubelet reserved memory, requests and priorities one member at a time.
type: task
status: in-progress
priority: high
milestone: M027
created: 2026-12-07
updated: 2026-12-08
tags:
- program
depends_on: []
related:
- INV-pve-core-outage-of-2026-12-07-resilience-assessment
related_decisions:
- ADR-011
- ADR-020
- ADR-021
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-07 read-only assessment of all three servers (lead''s in-process agent; report kept by the lead): before, loss of server-01 or server-02 left 13.55 GiB against a need of about 15.3 GiB (12.3 GiB in use by the movable workload plus a 1.65 GiB base per node, plus 1.5 GiB margin per survivor), observed as the stall of 12-07; kubelet without memory reservation or memory eviction threshold (configz: evictionHard only for disks), no priority classes, no PodDisruptionBudget, requests below use for openproject-web and alloy, six workloads without a memory request; pve-compute''s running guests already inside its 3 GiB reserve (no growth of server-01 possible); pve-core 14.3 GiB and pve-lab 2.2 GiB of policy headroom'
- '2026-12-07 14:12-14:19Z memory applied under the operator''s authorization of that day, one member at a time through terraform/stacks/k3s (allocation file changed for one VM, saved plan ''0 to add, 1 to change, 0 to destroy'' with only memory.dedicated, applied with its sha256; reboot_after_update is false, so the lead restarted each VM himself): preconditions read first (three nodes Ready, /readyz ok on each server, etcd_server_has_leader 1 on three members, no active Proxmox task and no storage operation on pve-core or pve-lab, 21.6 and 9.5 GiB free on the hosts, on-demand etcd snapshot pre-memory-20261207 on server-01, copy of the allocation file kept by the lead as the rollback). server-02 (VM 311, pve-core) 8192 -> 12288 MiB: cordon, clean shutdown and start 14:13:21-14:13:27Z, node reports 12255072Ki, its eight pods Ready 14:14:09Z, three /readyz ok, uncordon. server-03 (VM 312, pve-lab) 6144 -> 8192 MiB: cordon and drain 14:14:47-14:15:23Z (workloads moved to server-02), shutdown and start 14:15:32-14:15:40Z, node reports 8138576Ki and its API ready 14:16:00Z, pods Ready 14:16:26Z, uncordon. openproject-web then rescheduled from server-01 to server-03 (pod deleted, rollout complete 14:18:34Z, health check 200). After: plan ''No changes'', NetBox allocation check agrees, memory in use 53 % / 53 % / 36 %, no pod outside Running or Completed, no new alert firing; any two servers now hold at least 16 GiB. Not yet done: memory reservation and eviction thresholds, priorities, requests (worker branch task/task-115-k3s-reserved), the rolling restart that deploys them, and a proof by a real or simulated node loss'
- '2026-12-07 second pve-core outage (from 15:18Z, k3s-server-02 lost, the 12 GiB server): the API answered at every 30 s read, the pods of the lost node were rescheduled at 15:24Z, available memory settled near 2.0 and 2.4 GiB (1.7 GiB on k3s-server-03 at 16:00Z), no pod Pending, 25 pods of the lost node Terminating and left alone: the N-1 case with the largest server lost held for at least 40 minutes after the memory correction of 14:13Z (no heavy scheduled job in the window; reservation and eviction not deployed). Reservation branch: independent review round 2 (10 findings of round 1 closed but one): prefix A (priority classes, doku-medium the default) merge, prefix B (manifests step, service classes and requests) merge, prefix C (kubelet arguments, rolling playbook) after one fix (a degraded run must refuse a target whose own etcd is healthy). Only A is merged (the classes and their Argo CD application, which nothing applies until make scheduling-deploy). B is held by the lead: the applications sync by themselves, so on main its class names would reach pods before the classes exist, and its larger requests would roll workloads on two servers with about 2 GiB available each; B lands after the classes are deployed, with the OpenProject fixture rendered (web request 1536Mi -> 2304Mi), once three servers are healthy. The classes are not deployed either while the cluster is degraded: with a default class of 10000 a new pod could preempt the running pods that still have priority 0, where today it only stays Pending'
- '2026-12-07 17:07Z: review round 3 of the fixes (f1adea81, fc361c55, 14498d1e): the kubelet-argument prefix can merge; the workload prefix can merge once the manifests check (fc361c55) is inside it: both land together from lead/k3s-bc, after the classes are deployed with three healthy servers. The reviewer''s caution, now in the guide''s checklist on that branch: with the classes'' application on main, make argocd-deploy creates the classes when they are missing: not to be run while the cluster is on two servers'
- '2026-12-07 17:25-17:32Z, an outage the lead''s own merge caused: f73eddd7 changed Homepage''s config-digest annotation; Homepage is a Recreate Deployment, so it stopped its running pod and then waited for the old pod that stays Terminating on the lost node: no Homepage pod for seven minutes. No force delete (operator''s directive). Mitigation: automated sync removed from the homepage application only (kubectl patch) and the digest annotation set back by hand: a pod runs on k3s-server-03, the name answers. To undo once the node is back and the pod is gone: kubectl apply -f services/argocd/apps/homepage.yaml. What it shows: with a node lost, any pod-template change of a Recreate Deployment or StatefulSet that had a pod there stops the service until the node answers; the lead''s rule until three servers are Ready: no candidate that changes such a template. Open (discovered work): which single-replica workloads without a ReadWriteOnce volume can be RollingUpdate (Homepage is stateless), and a deterministic check before integration'
- '2026-12-07 18:25Z, read live on two servers: k3s-server-03 81 % memory (6,497 MiB; openproject-web 2,298 MiB against a request of 1,536), k3s-server-01 74 %, no MemoryPressure condition. The Renovate CronJob is suspended in Git until the three servers are Ready (precaution: the 13:17Z run on a tight server preceded the first stall; the 17:17Z run completed in 55 s); to undo with the kubelet rollout''s checklist: remove ''suspend: true'' from services/renovate/cronjob.yaml'
- '2026-12-07 21:17Z: pve-core is back (host up since about 20:58Z, cluster quorum 5 of 5, its five guests running); k3s-server-02 Ready again since 20:59Z, three servers Ready, 62 pods Running and none stuck, etcd readiness ok; PostgreSQL: pg-03 leader, pg-01 and pg-02 streaming standbys with no lag; pg-01 got the backup configuration it had missed and the three hosts their monitoring agent configuration (lead, 21:10-21:13Z). Homepage''s automated sync was restored at 21:09Z (Synced, Healthy). The Renovate CronJob''s suspension is removed with this change (three servers Ready, as its comment required). Still held, one at a time: the Kubernetes pins, the scheduling deployment and the kubelet rollout.'
- '2026-12-08 04:07Z to 04:17Z (lead): the Homepage had no pod for about ten minutes, the second time for the same reason. Main 0b828fa1 (pushed 04:02:42Z) changed the Homepage''s config-digest; pve-core froze at 04:02:46Z; Argo CD synced, the Recreate Deployment scaled its replica set to 0 at 04:07:34Z and then waited on the old pod stuck Terminating on the lost node k3s-server-02 (no replica set for the new template was ever created). Mitigation at 04:17:16Z, as on 2026-12-07 and without force-deleting the pod: automated sync removed from the Argo CD application homepage only, the Deployment''s digest annotation set back to its last replica set''s value (c2357a71d522e289): a pod started on k3s-server-03, 2/2 Running at 04:17:21Z, the page answers inside the pod and the name answers 302 to the sign-in. To undo: kubectl apply -f services/argocd/apps/homepage.yaml once the Deployment below is on main. Fix in this change: the Deployment uses RollingUpdate with maxSurge 1 and maxUnavailable 0 (its only volumes are an emptyDir, two ConfigMaps and an optional Secret; the test''s old reason, ''the image volume is mounted once'', named a volume that no longer exists), and tests/homepage-k3s.py asserts the strategy and that no volume claim is mounted. Other live Recreate Deployments, not changed here: monitoring/truenas-graphite (one listener for TrueNAS''s Graphite push), netbox/netbox-valkey, kube-system/csi-nfs-controller, and OpenProject''s cache, cron, web and worker (chart values); each was rescheduled by the node controller in this outage because no rollout was in progress, and each would wait the same way if a rollout began while its node is lost.'
- '2026-12-08 05:13Z: with the RollingUpdate strategy on main (b7767686) the Argo CD application got its automated sync back (kubectl apply of services/argocd/apps/homepage.yaml); the rollout started the new pod on k3s-server-03 before the old one went, Synced and Healthy within seconds, the page answers 302 to its sign-in; pve-core still away at that time'
program:
  repo: homelab-iac
  stage: implementation
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: "granted 2026-12-07 (operator, same directive): 'I authorize appropriate K3s VM memory increases and controlled rolling restarts when justified by the assessment and available physical host capacity': one member at a time, etcd quorum and host headroom verified first, a rollback prepared, no interference with the storage migration"
  workstream: Infrastructure
---

<!--
Task: the operational unit that guides an agent through one implementation step.
Create when: work spans a session boundary or needs explicit verification evidence.
Status vocabulary: planned | in-progress | blocked | completed | cancelled.
Rules:
- Never mark completed without evidence (command output, test result, commit).
- If a command failed, record the failure. If nothing was verified, write "not verified".
- Keep summaries proportional: a small task needs two factual sentences, not a log.
- A feature or fix ships with its tests in the project's test framework, written in this task and listed in
  `related_tests`. If no test is possible, say why in `tests_justification`; `harness check` refuses a completed
  task that has implementation paths but neither.
-->

# k3s capacity for the loss of one node (N-1): assessment, VM memory, requests and reserved memory

## Goal



## Context

Relevant documents, prior decisions and existing implementations to reuse:

- The [outage assessment](../docs/investigations/pve-core-outage-of-2026-12-07-resilience-assessment.md): with one server gone, `k3s-server-03` (6,144 MB, no swap) ran out of memory after two hours, etcd lost its leader and k3s restarted on both remaining servers; PostgreSQL's consensus store on the same host slowed down at the same time.
- Operator, 2026-12-07: assess all three servers rather than only raising one VM's memory; inspect host capacity, VM allocations, requests and limits, placement, memory pressure and OOM events, priorities, eviction, topology spread, control-plane resources, etcd stability and critical dependencies; establish an N-1 target; do not overcommit hosts or cause simultaneous control-plane outages; record configuration and evidence through IaC.
- The VMs are defined in the k3s OpenTofu root and the servers by `ansible/roles/k3s`; applications by Argo CD under `services/`.

## Acceptance criteria

- [ ] The assessment is recorded (hosts, VMs, requests and limits, placement, eviction settings, the outage in numbers), with verified statements apart from inferred ones.
- [ ] An N-1 memory target is stated with its margin, and for each single-server loss the arithmetic shows the remaining two carry the workloads and the control plane.
- [ ] Memory is reserved for the system and the control plane and eviction thresholds are set, so that the kubelet evicts before the kernel's OOM killer acts; the workloads that matter carry memory requests, and priorities say what is evicted first.
- [ ] VM memory changes, where the assessment justifies them and the host has the headroom, are applied through the OpenTofu root one member at a time, with etcd quorum and full recovery verified between members and a written rollback.
- [ ] A controlled test (one server cordoned and drained, or stopped, at a quiet moment) shows the cluster stays within the target; the result is recorded.
- [ ] Whether `pg-02` and a k3s server may share the holding node's single disk is answered and, if not, changed with the operator's go.

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
```

## Tests

Tests added or updated for this change (paths also listed in `related_tests`):

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._
