---
id: TASK-118
title: Merge-gate execution budget on the workstation, redundant validation and remote validation capacity
summary: The gate and the workers' local runs get an enforced CPU and memory budget, the gate's stacked parallelism and repeated work are audited and removed without weakening a check, heavy validation moves to runner capacity with evidence bound to the candidate, and the gate report gains CPU time, process peak and repeated work
type: task
status: in-progress
priority: high
milestone: M024
created: 2026-12-07
updated: 2026-12-07
tags:
- ci
- performance
- merge-gate
- workstation
depends_on:
- TASK-112
related: []
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-07 21:04Z, interim budget installed live by the lead after the reboot of the workstation (operator''s directive, 12 CPUs saturated, load above 20, swap full while the gate validated b46dcbc9 beside three workers'' tests): a systemd drop-in for every merge-gate-* unit (CPUQuota 500%, CPUWeight 30, IOWeight 30, Nice 10), verified on a probe unit, and a slice dokulab-workers.slice (CPUQuota 400%, CPUWeight 50, IOWeight 50, MemoryHigh 6G) in which every worker command now runs (the worker daemon and its sessions read back in that slice). Not yet owned by the agent_worker role: the files are hand-installed, copies under .local/reviews/gate-budget/. Initial hypotheses, to be measured and adjusted.'
program:
  repo: homelab-iac
  stage: implementation
  agent: "in-process audit agent audit-gate-execution (opus, high, read-only) for the execution pattern; implementation to the worker session task-112-gate-speed (claude-opus-5-5, medium) after its current assignment"
  workspace: /srv/agent-work/task-112-gate-speed
  branch: ''
  pr: ''
  ci: none
  artifacts: []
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

# Merge-gate execution budget on the workstation, redundant validation and remote validation capacity

## Goal

On 2026-12-07 the workstation (12 logical CPUs) saturated while the merge gate validated one candidate beside three
workers' test runs: load above 20, CPU steal 11 to 12 %, all swap used; it was rebooted. The gate must stay as strict
as it is and stop being able to take the whole machine:

1. An enforced local budget: gate units and the workers' local runs are bounded in CPU, memory and scheduling
   priority by systemd (slices, drop-ins), with one bound for the gate's nested parallelism. Initial values are
   hypotheses; they are measured and adjusted. The four-agent limit of the orchestration stays independent of it.
2. The audit of this execution pattern (concurrent steps, nested pools, the gate's self-test running gates, steps
   run for both the trusted gate and the candidate's, repeated checks, evidence that could be reused, Plane-only
   steps, leftovers of an interrupted run) separates redundant work from what security and integration need;
   demonstrated redundancy is removed, no required check is skipped.
3. Heavy validation is evaluated for the existing runner pool, with the evidence authenticated and bound to the
   exact candidate, the trusted validation configuration and the tool versions; merge authorization, publication
   credentials and privileged operations stay where they are.
4. The gate report (TASK-112) also records CPU time, peak memory, peak process count, queue time, cache use and
   repeated work, machine-readable and as a summary, with history in VictoriaMetrics and Grafana.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- The gate: `scripts/merge-gate.sh`, `scripts/merge-gate-steps.py`, `scripts/lead-integrate.sh`,
  `scripts/merge-gate-report.py`, `tests/merge-gate.py`; its role: `ansible/roles/agent_worker/tasks/merge_gate.yml`.
- TASK-112 (reports, collector, regression warnings; the concurrent steps and the slow-steps work with `TEST_JOBS`).
- TASK-107 and the runner pool (M024); the publication trust of TASK-113 as the pattern for authenticated evidence.
- The operator's directive of 2026-12-07 (post-reboot recovery and merge-gate performance remediation).

## Acceptance criteria

- [ ] The budget is installed by the `agent_worker` role (no hand-made file left), with a test of the rendered units
- [ ] One bound for nested parallelism inside a gate unit, exported by the trusted gate to its steps
- [ ] Before and after figures on equivalent validation workloads: duration, CPU time, peak processes, load, pressure
- [ ] The audit's redundant work is removed or reused under stated conditions; every required check still runs
- [ ] Interrupted validation (reboot, failed step) is recovered without leftovers and without a full blind rerun
- [ ] The evaluation of remote validation on the runner pool is written, with its trust model, and decided
- [ ] The gate report carries CPU time, peak memory, peak process count and repeated work; history is in Grafana
- [ ] Operational acceptance: a gate run beside four working agents without sustained saturation of the workstation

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
