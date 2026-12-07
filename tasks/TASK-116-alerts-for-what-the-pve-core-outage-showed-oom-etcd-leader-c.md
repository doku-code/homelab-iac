---
id: TASK-116
title: "Alerts for what the pve-core outage showed: OOM, etcd leader, control plane, stuck pods, N-1 capacity"
summary: Rules and collection for node NotReady, API and etcd, memory pressure and OOM kills, stuck workloads, N-1 capacity and blind in-cluster sources; delivery verified through Discord.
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
- ADR-020
- ADR-021
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-07 worker branch task/monitoring-outage-gaps (3 commits, merged into the candidate after the lead''s review round): collection added (API probes from the observability guest, OOM counter, k3s unit state, etcd leader changes, kube-state-metrics fields); rules for memory at two levels and PSI, OOM kills, API through its address and per server, k3s service restarts, node not Ready, etcd (members, quorum, fsync, leader changes), restarts with their reason, stuck Terminating pods, unavailable replicas, N-1 memory, missing metric sources, a timeline change, a job never observed; host-silent rules that keep firing for the length of an outage; inhibitions limited to five redundancy warnings, each with a never-held critical for the second failure (new KubernetesNodesLost, PostgresSingleMember); every count of healthy members fires on no data. Lead''s review corrected: an inhibition that would have hidden the second failure of that day, counts over nothing that returned no sample, and EtcdNoLeader, which reads 1 at every collected sample of the outage (EtcdQuorumAtRisk is the rule for that sequence; fixture in tests/observability.py). Not deployed; delivery not tested; the rule fixtures run on the test''s own evaluator, not on vmalert'
- '2026-12-07 deployed from main bf7a1ecf during the second pve-core outage: agents 15:55Z on 9 of 11 VMs (k3s-server-02 and pg-01 unreachable with their host) and on 4 of 5 Proxmox hosts (to run again when pve-core is back); rules and Alertmanager configuration 15:57Z from the secrets check onward (check mode first: only the rules file and alertmanager.yml change, the diff is the inhibit rules). Read back 15:58-16:00Z: critical ProxmoxHostSilent pve-core, HostSilent for three of its guests, CiliumAgentDown and warning PostgresMemberMissing active; EdgeNotRedundant, LanDnsNotRedundant and CiliumNodeUnreachable suppressed (inhibited) as designed; PBSDown still silenced. Delivery test of the guide (synthetic node_vmstat_oom_kill for instance alert-delivery-test): pushes 204, increase 1, vmalert firing and Alertmanager ''HostOomKill active'' at 16:00:57Z, series deleted 16:02Z, 0 active 30 s later; Alertmanager''s discord counter went 1 -> 4 -> 6 over the test with every failure counter at 0 (other real alerts notify in the same window, so the counter does not single out the test''s two messages; that they show in the channel is the operator''s to see). The critical sub-route was exercised by the outage''s real criticals, not by the synthetic EtcdNoLeader test (not run: a fake ''etcd has no leader'' during a real incident). Found: K3sServiceRestarted fired for k3s-server-01 without a restart (counter 2 since boot, first collected at 15:55Z; VictoriaMetrics'' increase() counts the first sample; increase_prometheus read 0 live): the two host-counter rules corrected in this candidate, to deploy. Not exercised by a real failure: the memory, OOM, etcd and API rules'
- '2026-12-07 17:26-17:27Z: the corrected rules deployed from main f73eddd7 (observability-configure from the secrets check onward: ok=26 changed=2, vmalert restarted): vmalert holds 103 rules with no evaluation error; HostOomKill and K3sServiceRestarted carry increase_prometheus'
program:
  repo: homelab-iac
  stage: implementation
  agent: 'task-109-adoption (claude-worker, claude-opus-5-5, medium)'
  workspace: /srv/agent-work/task-109-adoption
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: "granted 2026-12-07: the operator's directive 'Post-Outage Resilience, Integration and Engineering Assurance' and ADR-021 (routine engineering; destructive, security and recovery boundaries unchanged)"
  workstream: Observability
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

# Alerts for what the pve-core outage showed: OOM, etcd leader, control plane, stuck pods, N-1 capacity

## Goal



## Context

Relevant documents, prior decisions and existing implementations to reuse:

- The [outage assessment](../docs/investigations/pve-core-outage-of-2026-12-07-resilience-assessment.md): no alert fired for the k3s memory exhaustion, the OOM kills, two k3s restarts, the etcd leader loss or the API address not answering; `etcd_server_has_leader` read 1 at every sample of the window; kube-state-metrics runs in the cluster and the alerts built on it went quiet while it was rescheduled.
- Operator, 2026-12-07: evaluate monitoring for Proxmox host availability, Kubernetes node unavailability, control-plane availability, memory pressure, OOM events, unexpected pod restarts, etcd leadership, quorum and members, pending and stuck workloads, capacity under degraded conditions, failed scheduled automation, NetBox synchronisation freshness, PostgreSQL backup and WAL archive health; reuse VictoriaMetrics, Grafana and Alertmanager; detect cluster failures when in-cluster monitoring components are unavailable; verify delivery through the existing route with controlled safe tests.
- Rules live in `services/observability/alerts.yml`, tested by `tests/observability.py`; the observability guest runs outside k3s.

## Acceptance criteria

- [ ] Rules exist, each with a test of its expression, for: a Kubernetes node NotReady and fewer than three control-plane members; the API not answering (probed from outside the cluster); k3s restarting; etcd without a leader, leader changes and members missing; memory pressure early enough to act and kernel OOM kills; pods stuck Pending or Terminating and workloads with unavailable replicas; N-1 capacity.
- [ ] For each rule it is stated which would have fired on 2026-12-07 and when, replayed against the recorded series where they exist.
- [ ] A rule reports an in-cluster metrics source being away, and each Kubernetes rule says whether it still works then.
- [ ] The existing rules for the Proxmox host, scheduled automation, NetBox freshness, PostgreSQL backup and WAL archive are checked against what happened and corrected where wrong.
- [ ] One host down raises its own alert and not one per guest and per pod (grouping or inhibition, tested).
- [ ] Delivery of the new rules to the operator's channel is verified with a controlled test that touches no workload; the result is recorded.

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
