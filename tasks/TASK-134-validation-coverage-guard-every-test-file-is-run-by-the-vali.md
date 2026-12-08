---
id: TASK-134
title: "Validation coverage guard: every test file is run by the validation or listed as an exception"
summary: Twelve test files ran in no workflow; a guard test fails when a test file is neither run by validate.yml nor excused with a reason. Review round 1 refused the first branch; a fix round is assigned.
type: task
status: in-progress
priority: medium
milestone: M024
created: 2026-12-08
updated: 2026-12-08
tags: []
depends_on: []
related: []
related_decisions: []
related_implementations:
- tests/test-coverage.py
- tests/fixtures/make_refusal.py
- .forgejo/workflows/validate.yml
- services/ci-images/base/Dockerfile
related_tests:
- tests/test-coverage.py
- tests/argocd.py
- tests/headlamp.py
- tests/ingress.py
- tests/plane.py
- tests/tailscale-auth.py
- tests/workstation-headless.py
- tests/program-board.py
- tests/ci-runner.py
tests_justification: ""
verification_commands:
- .venv/bin/python tests/test-coverage.py
- .venv/bin/python tests/ci-runner.py
- .venv/bin/python tests/merge-gate.py
evidence:
- '2026-12-08: first branch (worker/task-126-gate-test-coverage 2cd12c72; its commits name TASK-126, which is the Plane retirement) reviewed: not mergeable (behind main: a stale exception for netbox-equivalence; the guard is textual; helm absent in the gate; make guards read the caller''s environment). Fix round assigned under this id; review saved by the lead'
- '2026-12-08 lead: five rounds on task/task-134-gate-test-coverage (tip ae1a1da0), reviewed after rounds 3, 4 and 5 (.local/reviews/134-gate-test-coverage-review-r3.md, -r4.md, -r5.md). Round 3''s major (the approving run of the refusal check inherited the caller''s environment: only make''s argv-over-MAKEFLAGS precedence kept a local run from really deploying) closed in round 4 with no finding; round 5 closed the image download rule''s bypasses and the guard''s group and exit forms. Verdict round 5: mergeable. Left open, listed in the guard''s docstring or here: a comment or blank line inside a continued RUN leaves the next line uninspected; a validated URL is allowed on every line; an elif leaves the guard''s depth unbalanced (fails closed). Worker''s observed results: guard pass (79 run, 1 listed), tests/merge-gate.py pass, GNU Make 4.4.1 precedence experiment quoted in its round-4 report.'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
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

# Validation coverage guard: every test file is run by the validation or listed as an exception

## Goal

Every test file is run by the validation that gates main, directly or through a Make target, or is listed with the
reason it cannot run there and where it does run; a guard fails on a test nothing runs.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

-

## Acceptance criteria

- [x] `tests/test-coverage.py` fails on a test file no step or recipe runs, on a stale or dead exception, and on a run
  whose failure would be lost (its self-check cases); the real workflows: 79 files run, 1 listed (`chart_render.py`).
- [x] The seven tests that ran nowhere are steps of `validate.yml`.
- [x] The approval-refusal check of `tests/argocd.py` and `tests/plane.py` runs make in an environment built from
  scratch with stub tools (`tests/fixtures/make_refusal.py`).
- [x] helm (pinned, checksum checked) and age are in the CI job image's Dockerfile; the image's download rule is
  tested with refused copies.
- [ ] The image is published by the trusted workflow, the runners use its digest, and `CHART_RENDER_REQUIRED=1` is
  set in `validate.yml` (the runners then need egress to the chart repositories). Until then the chart renders run
  only where a person has helm.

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
