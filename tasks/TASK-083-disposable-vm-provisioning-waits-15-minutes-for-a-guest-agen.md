---
id: TASK-083
title: 'Disposable VM: provisioning waits 15 minutes for a guest agent that Ansible installs later'
summary: OpenTofu waits the provider's full agent timeout because the image has no qemu-guest-agent; make the wait configurable in the published module (or ship the agent in the image) so a small VM is ready in minutes.
type: task
status: in-progress
priority: medium
milestone: M019
created: 2026-12-05
updated: 2026-12-07
tags: []
depends_on:
- TASK-058
related: []
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-05 worker delivered agent_timeout (default null: the mocked default plan is byte-identical to v1.1.0), provider behaviour recorded from the bpg/proxmox 0.112.0 source; PR doku-tofu-modules#3, CI success at a3c4dcc; consumer change prepared on cand/083 (module v1.2.0, agent_timeout 30s, cloud-init awaited before Ansible, tests for the gate); awaiting an independent review, the tag and a measured run'
- 'baseline: up 16 min 44 s and 17 min 32 s, of which tofu apply 15 min 7 s and 15 min 47 s'
- 2026-12-05 merged to main through the merge gate; module release v1.2.0 published earlier; end-to-end time after the change not measured yet
- '2026-12-05 two live runs from main 2918df187e03 with module v1.2.0 and the image on the shared media storage: tofu apply 39 s (baseline 15 min 7 s: it no longer waits for a guest agent that Ansible installs), host key pinned 12 s later; both runs were then refused at the new ordering gate after 14 s and 21 s although cloud-init had finished: cloud-init 25.1.4 with --wait writes one dot per poll and the status on the same line (.....status: done; read in its cmd/status.py on the guest), which the check did not accept. Teardown clean both times (all six checks true; the second VM kept for the diagnosis and removed with disposable-vm-down). Fixed here: leading dots dropped, cloud-init status printed on refusal, test cases with dots. End-to-end time not measured yet'
- '2026-12-07: records pass (TASK-114): the first measured up is recorded in TASK-058 (2026-12-07, from main 5157a574): make disposable-vm-up exit 0 in 200 s against the 16 min 44 s baseline; disposable-vm-down still to be run and timed. Worker fields cleared (stopped, merged)'
program:
  repo: doku-tofu-modules
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: doku-tofu-modules#3
  ci: passed
  artifacts: []
  blockers:
  - 'live after this fix is on main: one measured up and down against the baseline (16 min 44 s up, 17 min 32 s with teardown)'
  authorization: 'granted 2026-12-04: ADR-021 standing authorization (module release, reversible)'
  workstream: Automation SDK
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

# Disposable VM: provisioning waits 15 minutes for a guest agent that Ansible installs later

## Goal

Observed on 2026-12-04 (TASK-058, runs 1 and 2): `tofu apply` of the disposable root took 15 minutes each time. The
released module `headless-vm-disposable` (doku-tofu-modules v1.1.0) sets `agent { enabled = true }` with the provider's
default timeout; the Debian image has no `qemu-guest-agent` (Ansible installs it after OpenTofu returns), so the
provider waits the whole timeout, then goes on. cloud-init itself is done after about 3 minutes.

Options to compare: an `agent_timeout` input in the module (default unchanged, the disposable root sets a short
one), the agent installed by cloud-init, or an image that ships it.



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
