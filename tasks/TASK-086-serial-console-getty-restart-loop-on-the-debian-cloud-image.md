---
id: TASK-086
title: Serial console getty restart loop on the Debian cloud-image VMs
summary: "serial-getty@ttyS0 restarts every 10 s on VMs without a serial device (kernel console=ttyS0): give the VMs a serial device through the module or mask the unit in the baseline role, fleet-wide"
type: task
status: planned
priority: low
milestone: M019
created: 2026-12-05
updated: 2026-12-05
tags: []
depends_on: []
related: []
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-05 observed read-only on dns-01, dns-02 and ci-runner-01: NRestarts above 62000 each, agetty reports "could not get terminal name: -22" every 10 s; kernel command line carries console=ttyS0,115200 and the VMs have no serial device'
program:
  repo: doku-tofu-modules
  stage: planned
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-04: ADR-021 standing authorization'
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

# Serial console getty restart loop on the Debian cloud-image VMs

## Goal

Stop the restart loop of `serial-getty@ttyS0` on every VM built from the Debian cloud image (found while reconstructing
the DNS change of TASK-085). Each VM logs two lines every 10 seconds, which is noise in Loki and hides real messages.

Options to compare, smallest first:

- an optional serial device in `headless-vm` of doku-tofu-modules (default off, so existing roots plan unchanged); a
  root that sets it gets a working `qm terminal` console as well. An existing VM takes the device at its next stop and
  start, never by a forced reboot of a critical guest;
- masking the unit in the baseline role of the Ansible collection when the VM has no serial device.

Acceptance: `NRestarts` no longer grows on a new disposable VM and, after their next planned restart or role run, on
the DNS VMs; no reboot of DNS, Forgejo or the PostgreSQL nodes is made for this alone.


## Context

Relevant documents, prior decisions and existing implementations to reuse:

-

## Acceptance criteria

- [ ]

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
