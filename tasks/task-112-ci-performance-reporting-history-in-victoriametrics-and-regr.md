---
title: TASK-112 — CI performance reporting, history in VictoriaMetrics and regression detection across the repositories
description: Workflows and the merge gate write a summary and a structured report with stage durations, a collector feeds the existing monitoring, regressions against a rolling baseline raise a warning
published: true
tags:
- task
- in-progress
- ci
- performance
- observability
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# TASK-112 — CI performance reporting, history in VictoriaMetrics and regression detection across the repositories

> **ID:** TASK-112 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [6a5860d21254](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/6a5860d21254f9204401f19af5cce280b3a37c7d/tasks/TASK-112-ci-performance-reporting-history-in-victoriametrics-and-regr.md) · `tasks/TASK-112-ci-performance-reporting-history-in-victoriametrics-and-regr.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-112-ci-performance-reporting-history-in-victoriametrics-and-regr.md)
>
> **Related:** [TASK-107 — Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject](/tasks/task-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt)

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
