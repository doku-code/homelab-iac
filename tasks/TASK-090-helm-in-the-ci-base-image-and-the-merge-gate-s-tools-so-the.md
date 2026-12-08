---
id: TASK-090
title: helm in the CI base image and the merge gate's tools, so the chart-render checks run everywhere
summary: The chart-render checks of the Plane, Wiki.js and observability tests print SKIPPED or fail outside the workstation because neither the CI base image nor the gate's verified tools carry helm; add it pinned by version and checksum and make those cases required.
type: task
status: in-progress
priority: medium
milestone: M024
created: 2026-12-05
updated: 2026-12-08
tags:
- ci
- merge-gate
- helm
depends_on: []
related:
- TASK-064
- TASK-078
- TASK-079
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-05 scope widened by the operator: equivalent pinned validation toolchains for the merge gate and Forgejo''s Validate wherever practical (first divergence seen: uutils versus GNU coreutils, TASK-064), and an evaluation of running the gate''s resource-heavy steps on dedicated isolated capacity (the workstation has 9.4 GiB and a gate run with four workers leaves about 1.3 GiB, delaying live operations), keeping the trusted gate, the reviews and credential isolation.'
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
  authorization: 'granted 2026-12-04: ADR-021 standing authorization'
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

# helm in the CI base image and the merge gate's tools, so the chart-render checks run everywhere

## Goal

The checks that render a Helm chart run in Validate, in the merge gate and on the workstation alike, instead of only where helm happens to be installed.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Found on 2026-12-05 while integrating the first gated batch: Validate's environment in CI and in the merge gate has no helm, the workstation's has. `tests/plane.py` (rendered manifests, explicit Secrets, the chart's own MinIO `envFrom` against the patch that pins it) and `tests/wiki.py` (chart rendering) print SKIPPED there; `tests/observability.py` needs helm by design and is not part of Validate.
- The CI base image: `services/ci-images/base` (TASK-078, TASK-079). The gate's verified tools: `/opt/merge-gate-tools`, listed in `scripts/merge-gate-steps.py` and installed by the `agent_worker` role (TASK-064).
- A check that only runs on one machine hid a real failure once already (the harness installed in the workstation's environment, TASK-064 evidence).

## Acceptance criteria

- [ ] helm is in the CI base image, pinned by version and SHA-256, tracked by Renovate.
- [ ] helm is among the merge gate's verified tools, pinned the same way, and the gate's tool check covers it.
- [ ] The chart-render cases of `tests/plane.py` and `tests/wiki.py` fail instead of printing SKIPPED when helm is declared present for the environment; the skip stays only where helm is declared absent, with its SKIPPED line.
- [ ] The charts are rendered from what the repository pins (no network fetch of an unpinned chart in the steps unit); what the steps unit may reach is stated.
- [ ] The count of skipped cases in a gate run drops accordingly and is recorded in the task evidence.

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
