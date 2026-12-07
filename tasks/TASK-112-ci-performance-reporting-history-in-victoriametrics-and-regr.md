---
id: TASK-112
title: CI performance reporting, history in VictoriaMetrics and regression detection across the repositories
summary: "Workflows and the merge gate write a summary and a structured report with stage durations, a collector feeds the existing monitoring, regressions against a rolling baseline raise a warning"
type: task
status: in-progress
priority: high
milestone: M027
created: 2026-12-07
updated: 2026-12-07
tags:
- ci
- performance
- observability
depends_on:
- TASK-107
related: []
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-07 delivered by a worker (claude-opus-5-5, medium), reviewed twice (opus, high): main''s parser marks the steps that may run concurrently (56 of the Validate steps), the gate runs them with MERGE_GATE_JOBS (default 4, MemoryHigh 6G under the 8G limit), stops and reports cleanly on a failure or a signal, and writes a run report (JSON and Markdown, memory peak, throttling counters, skipped cases) with one metric push through scripts/job_metrics.py. Round 1: one major (memory) and nine smaller items; round 2: merge as is, two minors and three nits done as well. On the candidate after 4c7c79a6; the first concurrent run is the integration after its own.'
program:
  repo: homelab-iac
  stage: planned
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: "granted 2026-12-07: the operator's directive 'Post-Migration Engineering Assurance, Shared Engineering Standards and Performance Optimization' and ADR-021 (routine engineering; read-only audit first; no destructive cleanup, no change to the operator's own agent harness upstream, approval boundaries unchanged)"
  workstream: Engineering Platform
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

# CI performance reporting, history in VictoriaMetrics and regression detection across the repositories

## Goal

CI and merge-gate time is measured, reported with every run and watched over time, so that a slowdown is noticed when it starts.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- extends M024 (runner pool, runtime images, caching): no other CI platform, no other monitoring stack
- queue time, job time, workflow time, merge-gate time, publication time and automation run time are different measurements and stay separate
- check `FORGEJO_STEP_SUMMARY` and artifact support on the deployed Forgejo and runner versions before relying on them

## Acceptance criteria

- [ ] Shared, versioned reporting used by the repositories: a Markdown summary and a structured report per substantial workflow and per merge-gate run (stage durations, tests, cache, comparison with a compatible baseline), which never changes the validation's exit status and adds little time.
- [ ] A trusted read-only collector puts queue, job, workflow and gate durations, failure rates and runner saturation into VictoriaMetrics with bounded labels (no commit, run or branch labels), with a Grafana view.
- [ ] Regression detection against a rolling baseline of comparable successful runs, relative and absolute thresholds, warnings first; a persistent regression becomes one deduplicated work package.
- [ ] Representative benchmarks for the reusable automation where meaningful (offline on pull requests, integration on a schedule, live only when authorized).
- [ ] Demonstrated workflow inefficiencies removed (repeated installs, duplicate validation of the same immutable candidate, serial independent checks) without removing a required check; before and after measured on real runs.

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
