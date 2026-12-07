---
id: TASK-115
title: "k3s capacity for the loss of one node (N-1): assessment, VM memory, requests and reserved memory"
summary: Assess the three k3s servers and their hosts, set an N-1 memory target, then apply VM memory, kubelet reserved memory, requests and priorities one member at a time.
type: task
status: in-progress
priority: high
milestone: M027
created: 2026-12-07
updated: 2026-12-07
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
