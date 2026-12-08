---
id: TASK-125
title: "Disk alerts: a threshold that warns before a workstation fills, and tmpfs /tmp measured"
summary: "DiskAlmostFull fires above 85 % for 15 min: the fill of 2026-12-07 (76 %, 28 GB free) would not have alerted, and /tmp on tmpfs is never measured"
type: task
status: completed
priority: medium
milestone: M027
created: 2026-12-07
updated: 2026-12-08
tags: []
depends_on: []
related:
- TASK-120
- TASK-121
- TASK-116
related_decisions: []
related_implementations: [services/observability/alerts.yml, ansible/roles/alloy_agent/templates/config.alloy.j2, docs/guides/alerts.md]
related_tests: [tests/observability.py, tests/workstation-agent.py, tests/pve-media.py]
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-08: worker/task-125-disk-alerts 9974b8eb: DiskFillingUp (over 75 %, or over 60 % and full within 4 days by predict_linear over 1d; for 1h), chosen from 30 days of 39 filesystems read from VictoriaMetrics (36 never above 50 %, none reached 85 %); DiskAlmostFull unchanged; the workstation''s tmpfs /tmp measured (no other tmpfs) with TmpfsFilling; the runbook text names make lead-cleanup on mgmt-control-01. Replay in tests/observability.py (disk_rules): a 3-day fill from 53 % warns at 69.3 %, a 6-day fill at 75.0 %, the flat k3s roots and pve-compute''s emptied disk stay silent; tests/workstation-agent.py test_workstation_tmpfs. Both PASS, also under the gate units'' /proc view. NOT applied live.'
- '2026-12-08 02:25Z (lead), LIVE: observability-configure in its role-only form rc=0 (changed=5: dashboards, vmalert and Alertmanager restarted); vmalert holds 114 rules with DiskAlmostFull and DiskFillingUp; firing before and after: MemoryAvailableLow (k3s-server-03, pve-management), PBSDown, TrueNASPoolFilling; no disk alert fires.'
program:
  repo: homelab-iac
  stage: done
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-07: discovered work registered by the lead under ADR-021 (routine engineering); approval boundaries unchanged'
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

# Disk alerts: a threshold that warns before a workstation fills, and tmpfs /tmp measured

## Goal

A filling disk warns while there is still room to act, on the workstation as on every host, and a tmpfs `/tmp` is measured.

## Context

Found on 2026-12-07 (TASK-120's read of the alert rules, the lead's cleanup of the same day):

- The workstation's root filesystem reached 76 % (28 GB free of 118 GB) and the operator had to ask for a cleanup;
  the host sent no metrics then (TASK-120 adds its agent).
- `services/observability/alerts.yml`: `DiskAlmostFull` fires above 85 % for 15 minutes, so 76 % would not have
  alerted even with metrics; `/tmp` on tmpfs is never measured, so it can never alert (the workstation's `/tmp` is a
  7.6 GB tmpfs, where the sessions' scratch directories live).
- What filled the disk was regenerable: Python environments and provider caches of retired worker clones (18.6 GB),
  finished sessions' temporary directories (5.6 GB). TASK-121's command removes them; nothing runs it on a schedule.
- Not known: the other hosts' usual fill levels, which decide whether a lower warning threshold is noise there (read
  `node_filesystem_avail_bytes` over 30 days before choosing).

## Acceptance criteria

- [x] a warning that leaves time to act (a lower threshold, or a time-to-full prediction over days), chosen from the hosts' measured fill levels, with the reason; the critical alert unchanged or justified
- [x] tmpfs mounts that sessions write to (`/tmp` on the workstation) are measured and alert, or the reason they are not
- [x] the alert's runbook line names `make lead-cleanup` for the workstation
- [x] the rules' test replays the workstation's figures of 2026-12-07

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

DiskFillingUp warns days before a disk fills, DiskAlmostFull keeps the hard threshold, TmpfsFilling measures /tmp on the workstation; the runbook lines name make lead-cleanup; the rules' test replays the workstation's fill of 2026-12-07. Deployed to vmalert on 2026-12-08 (114 rules), no disk alert firing.
