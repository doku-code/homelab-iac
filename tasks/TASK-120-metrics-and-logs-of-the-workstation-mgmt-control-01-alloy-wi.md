---
id: TASK-120
title: 'Metrics and logs of the workstation mgmt-control-01: Alloy without an operator''s desktop content'
summary: The workstation is the only managed host without Alloy, so the 2026-12-07 saturation was invisible; host metrics and system logs only, and a CPU and swap alert
type: task
status: completed
priority: high
milestone: M024
created: 2026-12-07
updated: 2026-12-08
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
related_implementations:
- ansible/roles/alloy_agent/defaults/main.yml
- ansible/roles/alloy_agent/templates/config.alloy.j2
- ansible/playbooks/configure-observability-agents.yml
- services/observability/alerts.yml
- ansible/roles/observability/templates/alertmanager.yml.j2
- scripts/grafana-dashboards.py
- services/homepage/config/services.yaml
related_tests:
- tests/workstation-agent.py
- tests/observability.py
- tests/homepage.py
- tests/service-integration.py
tests_justification: ''
verification_commands:
- .venv/bin/python tests/workstation-agent.py
- .venv/bin/python tests/observability.py
- .venv/bin/ansible-playbook --syntax-check -i ansible/inventories/homelab.yml ansible/playbooks/configure-observability-agents.yml
evidence:
- 'offline: tests/workstation-agent.py and tests/observability.py pass (2026-12-07); live deployment not run (lead)'
- '2026-12-07/08: worker/task-120-workstation-agent f755e034 after the privacy review (opus, .local/reviews/120-workstation-agent-review.md): BLOCKER found and fixed: lines user space writes to /dev/kmsg arrive with the kernel transport (lead''s count on the workstation: 1631 systemd entries in 30 days, 580 ''Started … - <description>''): kept only with facility 0 and identifier kernel; Alloy''s own lines at warn|error only, level pinned; FUSE and /home, /media, /srv/agent-work mounts excluded; alloy in systemd-journal only; no history on first start (max_age 1m). tests/workstation-agent.py PASS (the other 8 hosts byte-identical), also under the gate units'' /proc view. NOT applied live: make observability-workstation and the reviewer''s first reads (docs/guides/alerts.md) are pending.'
- '2026-12-08 02:29Z (lead), LIVE: make observability-workstation rc=0 (ok=13 changed=10: pinned Alloy installed, held, account alloy in systemd-journal only, service active). The reviewer''s first reads at 02:31Z: shipped units = init.scope at level info only (31 lines, all in the rebuilt form); 0 hits for systemd lines arriving as kernel lines, for command-line or raw-JSON shapes, for the redaction marker and for Alloy debug lines; Loki 31 lines against 8993 journal lines on the host in the hour (the agent was two and a half minutes old); 130 metric names, none of node_processes_ or namedprocess_; mounts / (ext4) and /tmp (tmpfs) only; no warning in Alloy''s own journal. The 12-hour read of the shipped units is still to repeat.'
program:
  repo: homelab-iac
  stage: done
  agent: worker claude-opus-5-5 medium
  workspace: /srv/agent-work/task-070-backups/.claude/worktrees/task-120
  branch: task/task-120-workstation-agent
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

- [x] the workstation runs the Alloy agent through the role (a group or host variables in the existing playbooks, not a hand install), its metrics and system logs visible in Grafana with the same labels as the other hosts: the play `hosts: mgmt_control` and `make observability-workstation` exist; visible in Grafana not verified (the lead's live run)
- [x] the journal source excludes user sessions and drops lines that carry command lines (sudo `COMMAND=`, the gate's and workers' unit command lines), with a test of the rendered configuration listing what is collected and what is not
- [x] no process command lines are collected (the process exporter off or limited to names), stated in the role's defaults and tested
- [x] a CPU pressure or saturation alert (PSI cpu `some` or load per CPU, sustained) and a swap-use alert exist, tested with VictoriaMetrics' rules test or the repository's alert tests, with the thresholds' reasons; replayed against the figures of 2026-12-07 if any survive, or stated as unverified: no PSI figure survived (the host sent nothing); the replay models them from TASK-118's record and says so
- [x] the Homepage card and the guide name the workstation's dashboard row

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
.venv/bin/python tests/workstation-agent.py
.venv/bin/python tests/observability.py
.venv/bin/python tests/homepage.py
.venv/bin/python tests/service-integration.py
.venv/bin/ansible-playbook --syntax-check -i ansible/inventories/homelab.yml ansible/playbooks/configure-observability-agents.yml
```

Live, by the lead on the workstation (then the reads in [alerts guide](../docs/guides/alerts.md), section "The
workstation's agent"):

```
make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes
make observability-workstation OBSERVABILITY_WORKSTATION_APPROVED=yes
```

## Tests

Tests added or updated for this change (paths also listed in `related_tests`):

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| tests/workstation-agent.py | other hosts' configuration byte-identical to 245e6377a; the journal allow-list on 35 entries (user space through `/dev/kmsg` included); the rendered `loki.process` stages run on 15 entries with the line each ships; Alloy's level pinned; FUSE and account-chosen mount paths excluded; the alloy account without `adm`; no history at the first start; no process collection; direct write path; play and Make target | `.venv/bin/python tests/workstation-agent.py` | PASS; ten mutations of the role each caught; each review fix's test fails without it |
| tests/observability.py (`workstation_rules`, PromQL `rate`) | CPU pressure and swap rules fire on the modelled 2026-12-07, stay silent on a budgeted day and without swap; disk rule silent at 76 %, firing at 90 %; inhibitions; guide rows | `.venv/bin/python tests/observability.py` | PASS |
| tests/homepage.py, tests/service-integration.py | the Workstation card with its status line | as named | PASS |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| offline tests above | PASS | branch task/task-120-workstation-agent | 2026-12-07 |
| review 120 (privacy): blocker (kernel transport through `/dev/kmsg`) and findings 2, 3, 7, 8 fixed, the first start without history; findings 4, 6 stated in the guide; 5 a note in the defaults | PASS offline, one commit and one failing-without-it test each | the lead's review brief; alerts guide, "The workstation's agent" | 2026-12-07 |
| agent on the workstation, its lines in Loki, the dashboard row, the alerts loaded | not verified (live, the lead) | alerts guide, "The workstation's agent" | |
| Alloy reads only the system journal files; systemd's field names | not verified (live) | alerts guide, "Not verified until read live" | |
| root PSI includes the gate unit's throttling | not verified (read during the next gate) | | |

Not available without a new component: per-unit CPU and memory of `dokulab-workers.slice` and `merge-gate-*` (the
node exporter reads the host; Alloy's built-in `prometheus.exporter.cadvisor` would give them, not added). Disk:
`DiskAlmostFull` is over 85 % for 15 minutes, so the workstation's root at 76 % does not fire and 90 % does; tmpfs
mounts (`/tmp`) are excluded by the filesystem collector and never alert.

## Completion summary

The workstation mgmt-control-01 runs the pinned Alloy agent through the role alloy_agent (make observability-workstation, applied 2026-12-08): host metrics without process metrics, the journal by allow-list with systemd's lines rebuilt from structured fields, nothing from the gate's or the workers' units. The privacy reviewer's first reads were run on the live data and found nothing outside the allow-list; the 12-hour read is repeated as routine.
