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
evidence: []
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
