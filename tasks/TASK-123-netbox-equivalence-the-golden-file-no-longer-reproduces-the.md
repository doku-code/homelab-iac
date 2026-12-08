---
id: TASK-123
title: 'netbox-equivalence: the golden file no longer reproduces, the test runs nowhere'
summary: 'The golden file is not reproduced (the old script reads today''s inventory) and the test runs nowhere; bind it to its inputs, run it in Validate, use it for TASK-117'
type: task
status: in-progress
priority: high
milestone: M027
created: 2026-12-07
updated: 2026-12-08
tags:
- netbox
- tests
- sdk-adoption
depends_on: []
related:
- TASK-117
- TASK-053
- TASK-110
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-08: worker/task-123-netbox-equivalence 5208133e: the equivalence test reads the inventory its golden file was written from (50beb8a839, vendored under tests/fixtures/netbox/inventory-50beb8a, SHA-256 and git show checked); golden.json reproduced without --write, 55 results: 14 identical, 41 differ exactly as differences.json lists; mutants (vendored inventory, vendored script) fail; a new Validate step and the offline-tests list. The record named d846c79''s inventory: that one does not reproduce the golden results. For TASK-117: against doku-netbox 0.3.0 run from the SDK source, two purely additive differences in discover/* (branch task/task-117-netbox-030-consumer-r2, not merged; needs the published 0.3.0).'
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
  authorization: 'granted 2026-12-07: discovered work registered at the lead''s request under ADR-021 (routine engineering); approval boundaries unchanged: offline test changes only; nothing against NetBox or Proxmox'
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

# netbox-equivalence: the golden file no longer reproduces, the test runs nowhere

## Goal

`tests/netbox-equivalence.py` (TASK-053) proves that `scripts/netbox-sync.py` on doku-netbox gives what the
script gave before it delegated to the package, with every accepted difference listed. It no longer reaches that
comparison: it fails first because the golden file is not reproduced. It is in no Validate step and no Make target, so
nothing noticed. TASK-117's adoption of doku-netbox 0.3.0 needs this test working to show which differences the new
release adds.

## Context

What the repository shows (read and run offline on 2026-12-07, base `lead-base` of `.op3-base7.bundle`):

- The test's output: `AssertionError: the golden results are not what the script before TASK-053 gives:
  cables/apply-heard-and-stated, cables/state, command/apply, command/plan, command/state, makers/apply,
  production/apply-empty, production/plan-empty, production/state, two/apply-after-edits, two/apply-empty, two/plan-a…`
  (the list is cut by the message). This is the check that the vendored script before TASK-053
  (`tests/fixtures/netbox/netbox-sync-d846c79.py`, SHA-256 checked) still writes `tests/fixtures/netbox/golden.json`;
  the comparison with today's script and the SDK (`differences.json`) is never reached.
- Why: `load()` in the test points the vendored script at this repository's `services/netbox/inventory.yaml`
  (`module.SEED = ROOT / "services/netbox/inventory.yaml"`), so the golden results depend on the current inventory.
  `golden.json` was last written at 50beb8a83 (2026-12-04 18:17Z); the inventory changed eleven times since, from
  4d1b77b0f (2026-12-04 22:35Z, s3.doku-lab.net) to ff602f637 (2026-12-07 02:30Z, the TrueNAS description).
- Not run anywhere: `.forgejo/workflows/validate.yml` and the Makefile do not name it; the offline-tests list of the
  verification commands does not include it.
- TASK-117's consumer branch (`task/task-117-netbox-030-consumer`, unmerged, waiting for the published 0.3.0) carries
  "a golden file" change of its own: the two must agree.

Not known (offline questions for the implementer, nothing live): which inventory commit first broke the golden
results (bisect over those eleven commits with the test), and whether the differences against the SDK are still only
the ones `differences.json` lists once the golden is bound to its inputs.

## Acceptance criteria

- [ ] the test is bound to its inputs: the vendored script reads the inventory of d846c79 (vendored beside it, SHA-256 checked like the script) or a fixture inventory, never the live file, so an inventory edit cannot break it
- [ ] the golden file is reproduced from the vendored script again (`--write` only if the inputs changed, with the reason in the commit), and the comparison with today's script passes with `differences.json` unchanged or with each new difference reviewed and accepted
- [ ] the test runs in Validate (or the offline-tests list of the verification commands) so a future break fails CI
- [ ] TASK-117's acceptance names this test: the 0.3.0 pin passes it with the differences of 0.3.0 reviewed and listed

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
