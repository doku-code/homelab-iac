---
id: TASK-120
title: 'Metrics and logs of the workstation mgmt-control-01: Alloy without an operator''s desktop content'
summary: The workstation is the only managed host without Alloy, so the 2026-12-07 saturation was invisible; host metrics and system logs only, and a CPU and swap alert
type: task
status: planned
priority: high
milestone: M024
created: 2026-12-07
updated: 2026-12-07
tags:
- observability
- workstation
- alloy
- alerting
depends_on: []
related:
- TASK-118
- TASK-116
- TASK-020
- TASK-048
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence: []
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
  authorization: 'granted 2026-12-07: discovered work registered at the lead''s request under ADR-021 (routine engineering); approval boundaries unchanged: installing the agent on the operator''s workstation and any new alert are changes the lead runs from the workstation through the existing Make targets; nothing reads a user session'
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

# Metrics and logs of the workstation mgmt-control-01: Alloy without an operator's desktop content

## Goal

Every managed host runs the Alloy agent except the workstation `mgmt-control-01`, where the lead, the
workers and the merge gate run. Its saturation of 2026-12-07 (12 CPUs, load above 20, swap full, a reboot) left no
trace in Grafana. The workstation's host metrics and its system units' logs reach VictoriaMetrics and Loki like every
other host, without collecting what belongs to the operator's desktop, and an alert fires on the next saturation.

## Context

What the repository shows (read 2026-12-07):

- The role `ansible/roles/alloy_agent` (`templates/config.alloy.j2`: host metrics through the node exporter
  component, the whole systemd journal through `loki.source.journal` with relabelling by unit, priority and
  container) is applied by `ansible/playbooks/configure-observability-agents.yml` to
  `k3s_cluster:postgresql:storage:deploy_runner:phase:authentik:observability` and to `proxmox_hosts`
  (`make observability-agents`, `make observability-hosts`). The workstation is in no group of that playbook; it is
  configured by `ansible/playbooks/configure-mgmt-control.yml` (`hosts: mgmt_control`) and
  `configure-agent-worker.yml`.
- Alerts (`services/observability/alerts.yml`): `HostSilent`, `MemoryAvailableLow`/`Critical`,
  `MemoryStalling` and `MemoryThrashing` (PSI memory), `HostOomKill`, disk alerts. There is no alert on CPU
  saturation or CPU pressure (`node_pressure_cpu_waiting_seconds_total`) or on swap use, so even with metrics the
  CPU-only part of 2026-12-07 would not have alerted; `MemoryThrashing` would have, once swap filled.
- TASK-118 installed a CPU budget for the gate and the workers (systemd slices) and records per-unit CPU in the gate
  report; it does not ship host metrics.
- What must not be collected from an operator's desktop: the user's session journal (`--user` units, desktop
  applications, the terminal's messages), process command lines (some carry credentials as arguments, as a child of
  `secrets.py run` or `curl -u` can), shell history, the lead's and workers' transcripts and `.local/`. The role's journal source
  reads the system journal; whether that journal holds user-session entries on this Ubuntu desktop (journald's
  default merges user units into per-user files) must be checked.

Not known, to be read live by the lead (workstation, read only):

- the workstation's journal layout (`journalctl --header` per file, whether `/var/log/journal` holds the user's
  entries) and which system units log command lines (sudo's `COMMAND=` lines, cron, the gate's units);
- whether the workstation can reach the observability VM's write endpoints (its firewall and the edge), and its
  address for the node exporter's allow-list;
- the CPU, load and pressure figures of a normal day beside the gate, to set thresholds (TASK-118's measurements).

## Acceptance criteria

- [ ] the workstation runs the Alloy agent through the role (a group or host variables in the existing playbooks, not a hand install), its metrics and system logs visible in Grafana with the same labels as the other hosts
- [ ] the journal source excludes user sessions and drops lines that carry command lines (sudo `COMMAND=`, the gate's and workers' unit command lines), with a test of the rendered configuration listing what is collected and what is not
- [ ] no process command lines are collected (the process exporter off or limited to names), stated in the role's defaults and tested
- [ ] a CPU pressure or saturation alert (PSI cpu `some` or load per CPU, sustained) and a swap-use alert exist, tested with VictoriaMetrics' rules test or the repository's alert tests, with the thresholds' reasons; replayed against the figures of 2026-12-07 if any survive, or stated as unverified
- [ ] the Homepage card and the guide name the workstation's dashboard row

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
