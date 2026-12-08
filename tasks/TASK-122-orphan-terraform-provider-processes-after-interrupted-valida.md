---
id: TASK-122
title: Orphan terraform-provider processes after interrupted validation and test runs
summary: 'Interrupted runs leave terraform-provider-* processes: a signal reaches only the direct child; tests and Make checks run OpenTofu in their own process group'
type: task
status: in-progress
priority: medium
milestone: M024
created: 2026-12-07
updated: 2026-12-08
tags:
- tests
- workstation
- processes
- opentofu
depends_on: []
related:
- TASK-118
- TASK-112
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence: []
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
  authorization: 'granted 2026-12-07: discovered work registered at the lead''s request under ADR-021 (routine engineering); approval boundaries unchanged: killing an orphan on the workstation is the lead''s, after reading it; the fix changes test code and Make targets only'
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

# Orphan terraform-provider processes after interrupted validation and test runs

## Goal

Interrupted validation or test runs on the workstation leave `terraform-provider-*` processes behind
(seen 2026-12-07). They hold memory and plugin sockets until someone kills them. Find what starts them and make every
test and check that runs OpenTofu or Terraform stop its whole process tree when it is interrupted, as
`tests/fixtures/scratch.py` already does for temporary files.

## Context

What the repository shows (read 2026-12-07):

- `tofu validate`, `tofu test` and `terraform validate` start the provider as a child plugin process (a mocked
  provider still loads its schema from the plugin). `init` downloads only.
- Who runs them: the gate's steps (`.forgejo/workflows/validate.yml`, in systemd units: on a stop systemd kills the
  unit's whole control group, so the gate is the least likely source); the Make checks `mgmt-check`,
  `deploy-runner-check`, `ci-runner-check`, `k3s-cluster-check` and the root checks (phase, storage, postgresql,
  observability, dns, edge, home-assistant, media, vaultwarden, authentik); the tests that call them or `tofu`
  themselves (among them `tests/disposable-vm.py`, `tests/k3s-cluster.py`, `tests/mgmt-control.py`,
  `tests/deploy-runner.py`, `tests/ci-runner.py`, `tests/storage.py`, `tests/postgresql.py`, `tests/pve-media.py`,
  `tests/tailscale-routers.py`, `tests/vm-profiles.py`, `tests/garage-backend.py`); and the workers' and the
  lead's local runs of the same, outside any unit.
- The likely mechanism: `subprocess.run(..., timeout=…)` and `timeout(1)` signal the direct child only (make, a
  shell, or tofu), and a session killed without its process group leaves the grandchild provider reparented to init.
  Only `tests/garage-backend.py`, `tests/merge-gate.py` and `tests/tempdirs.py` use process groups today
  (`start_new_session`, `killpg`).
- The temporary-directory guard: `tests/fixtures/scratch.py` (`install()`: one TMPDIR per run, removed on exit,
  failure and SIGTERM), its test `tests/tempdirs.py`, and the static check in `scripts/check-quality.py`.

Not known, to be read live by the lead (workstation, read only): the orphans' parent chain and start time
(`ps -eo pid,ppid,pgid,sid,lstart,args | grep terraform-provider`, their working and TMPDIR paths in
`/proc/<pid>/cwd` and `environ` read for paths only), which identifies the test or target that started them.

## Acceptance criteria

- [ ] the source of the orphans of 2026-12-07 is named (the test or Make target, and the interruption: a timeout, a stopped session, a reboot of the gate)
- [ ] a shared helper (beside `scripts.install()` in `tests/fixtures/`) runs a child in its own process group and, on timeout, failure, SIGTERM or exit, signals the group and waits; every test that starts OpenTofu or Terraform, directly or through make, uses it
- [ ] Make checks that run a provider are safe to interrupt (a `trap` that kills the group, or `setsid` with the wait), or are only run through the helper
- [ ] `scripts/check-quality.py` refuses a test that starts tofu, terraform or make with a timeout outside the helper
- [ ] a test like `tests/tempdirs.py` interrupts a run that has a provider alive (TERM and a timeout) and finds no process of that run left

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
