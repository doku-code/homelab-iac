---
id: TASK-132
title: "Operating-system patch management: inventory of how guests, Proxmox, PBS and TrueNAS are updated, with maintenance windows"
summary: "Renovate does not patch operating systems: record the mechanism, last patch date and reboot need per class of host from Ansible and native tools, and show it beside the software lifecycle without artificial Renovate declarations"
type: task
status: in-progress
priority: medium
milestone: M027
created: 2026-12-08
updated: 2026-12-08
tags: [patching, operations, observability, inventory]
depends_on: []
related: [GUIDE-operating-system-patching, TASK-131, TASK-130]
related_decisions: []
related_implementations: [Makefile, services/os-patching/inventory.yaml, services/os-patching/os-patching-report.service, services/os-patching/os-patching-report.timer, services/observability/alerts.yml, services/observability/dashboards/os-patching.json, scripts/grafana-dashboards.py, ansible/playbooks/report-os-patching.yml, ansible/playbooks/files/os-patching-probe.py, scripts/os-patching.py, ansible/inventories/runner-migration.yml, ansible/inventories/homelab.yml, ansible/inventories/runner-bootstrap.yml, ansible/inventories/garage.yml, ansible/inventories/tfstate.yml]
related_tests: [tests/os-patching.py, tests/observability.py, tests/stage-a.py]
tests_justification: ""
verification_commands:
  - .venv/bin/python tests/os-patching.py
  - .venv/bin/python scripts/os-patching.py table --check
  - .venv/bin/ansible-playbook --syntax-check -i ansible/inventories/homelab.yml ansible/playbooks/report-os-patching.yml
  - .venv/bin/python tests/observability.py
  - .venv/bin/python scripts/grafana-dashboards.py --check
evidence:
- '2026-12-08 05:36Z: review round 2: mergeable, and the report may be run against the live hosts (read-only: no become, no cache file, containers not collected). The reviewer''s new finding confirmed by the lead with a two-play sample (ansible-playbook --list-hosts): a limit without localhost skips the controller play, so no report is written; the Make comment and the guide now give the limit as <host>:localhost. Not yet run against a host'
- '2026-12-08 lead, live from main 0a67f135 (read-only, nothing pushed, no host changed): make netbox-inventory rc=0; make os-patching-report OS_PATCHING_ARGS=''--limit pve-lab:localhost'' rc=0 (report.json and metrics.prom written); make os-patching-report on every host rc=2 in 28 s: 16 hosts collected, 5 unreachable (pbs stopped; pve-core down and its guests dns-01, k3s-server-02, pg-01), 9 not collected by design (edge, vaultwarden, media, home_assistant groups). Observed: unattended-upgrades enabled on every collected Debian VM (upgraded the same day); ten VMs report reboot_required with a newer kernel installed; the four reachable Proxmox nodes have 18 or 19 upgrades pending (3 or 4 security), no automatic updates, last upgrade 11 to 12 days before; mgmt-control-01 63 pending, 0 security. Outputs .local/reviews/os-patching-report-20261208-all.out, .local/os-patching/report.json.'
- '2026-12-08 lead: the daily report timer, its alerts and dashboard page (task/task-132-report-timer, two rounds, tip 63d855f9) reviewed twice at high effort (.local/reviews/132-report-timer-review.md, -review-r2.md): round 1 found two majors (a run that collected nothing or lost the NetBox inventory succeeded and advanced the freshness; one-day alert windows flapped with the timer delay), round 2 found both fixed, mergeable, safe to install then deploy the rules in the guide order. The lead added the round-2 minor (the unit also clears the Ansible configuration file and become variables; the guide names what the floor and the windows do not cover) and resolved the merge with the version dashboard (the host table helper renamed to merged; one evaluator branch per range function). Not yet done: the timer installed, the first run observed, the rules and the dashboard deployed.'
- '2026-12-08 lead: the daily report timer is installed on the workstation (make os-patching-report-install at 11:37Z, next run 2026-12-09 09:14Z) and its first run was started by hand 11:37:48Z to 11:38:08Z: Result=success, ansible exit 4 counted as a partial report, no inventory parse failure, report.json and metrics.prom mode 0600, 16 hosts collected, 5 not collected and expected (the node that is down, its three guests and the backup server), 9 by design; 207 series in VictoriaMetrics. Rules, route and dashboard deployed with the restricted observability-configure at 11:40Z (check first): 126 rules, group os-patching 4 rules inactive, none unhealthy; the dashboard file is on the VM and its address answers the sign-in redirect. Found at install: the rendered unit was written 0664 (the callers umask): corrected by hand and fixed in the recipe (install -m 0644 from the pipe, test assertion). NOT verified: the board in a browser; the first scheduled run.'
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
  authorization: 'granted 2026-12-08: the directive N of the operator (engineering integration, platform polish and software lifecycle), saved under .local/reviews/directives; approval boundaries unchanged except the decommissioning of Plane within its stated prerequisites'
  workstream: Infrastructure
---

# Operating-system patch management: inventory of how guests, Proxmox, PBS and TrueNAS are updated, with maintenance windows

## Goal

Record per class of host how the operating system is patched today (mechanism, owner, restarts, window, how a pending
reboot and the last patch are read, what is not managed), without artificial Renovate declarations; give the lead a
read-only report with bounded metrics, propose low-volume alerts, and list what is unmanaged with the smallest
correction each (operator's directive of 2026-12-08, section 24).

## Context

- `services/netbox/inventory.yaml` (devices, guests, iac_roots) and `ansible/inventories/*` are the host lists reused;
  no second host list.
- No role configures unattended-upgrades; `doku.infra.headless_baseline` only refreshes the apt cache and installs a
  few packages (its last in-repository version before extraction, and a read-only copy of the collection).
- Metrics go through `scripts/job_metrics.py` (VictoriaMetrics' import API, the workstation jobs' mechanism): a
  textfile on every host would be a change on every host. `services/observability/alerts.yml` has no off switch, so
  the alerts are proposed in the [guide](../docs/guides/operating-system-patching.md).

## Acceptance criteria

- [x] `services/os-patching/inventory.yaml`: 14 classes, each with its mechanism (or "none, manual"), what sets it,
      owner, restarts, window and proposal, how to read a pending reboot and the last patch, what is not managed;
      stale inventory entries listed.
- [x] Guide `docs/guides/operating-system-patching.md` with the generated table (`scripts/os-patching.py table`).
- [x] Test: every inventory host and group, NetBox device, VM and guest range, and played group is in exactly one
      class (or stale, or a subgroup); every class names its mechanism.
- [x] Read-only playbook `ansible/playbooks/report-os-patching.yml` with its probe, safe in `--check`; JSON under
      `.local/os-patching/`; metrics with the labels job, instance and class only; `make os-patching-report`.
- [x] Proposed alerts, one per class: security upgrades pending for 7 days, reboot pending for 14 days, report stale.
- [x] Open list with the smallest correction each; only corrections that change no host implemented
      (`runner-migration.yml` emptied: its 192.168.0.31 is mgmt-vault-01 now).
- [x] Review round 1 (lead's brief of 2026-12-08): the Make target keeps the metrics of the hosts that answered and
      fails with Ansible's code; no become and no apt cache write; the containers and Tailscale routers
      `collected: false` with the reason; the kernel's ctime; the stale inventories homelab.yml (`pve-lab` .14),
      runner-bootstrap.yml, garage.yml and tfstate.yml emptied, one commit each.
- [x] The lead runs the report once and records the observed state (a worker has no credentials): done by the lead
      on 2026-12-08, recorded under Evidence as the lead's.
- [x] Round 3 (lead's brief of 2026-12-08): a daily user timer on the workstation (`os-patching-report.timer`,
      installed by `make os-patching-report-install OS_PATCHING_TIMER_APPROVED=yes`) with the exit-code rule
      `OS_PATCHING_PARTIAL_OK=yes` and its own freshness series; four warnings (report stale 36 h, host not collected
      3 days, security pending a week apart without automatic updates, reboot pending 14 days per class) repeated
      once a day; the Grafana dashboard `os-patching`; no Homepage card.
- [x] Timer round 2 (review of 1535d36d): an unparsable inventory source is fatal
      (`ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED`, recorded in REF-ansible-core-2-21-inventory-sources-that-fail-to-parse);
      no host collected, or none of a NetBox-supplied class while netbox.yml is a source, fails the unit and writes no
      freshness; rules read the last sample of 60 hours (one missed day plus the timer's delay), the week-old value the
      same window 7 days earlier; the not-collected rule needs a missing report 2 days old; the dashboard shows values
      only for hosts collected at their last report; the unit's command is exact (`OS_PATCHING_ARGS=`, `UnsetEnvironment`);
      the guide's deployment order.
- [ ] The lead installs the timer, starts it once and checks the journal and the collected count, then deploys the
      rules and the dashboard; the first pushed report is read in Grafana.

## Verification

```
.venv/bin/python tests/os-patching.py
.venv/bin/python scripts/os-patching.py table --check
.venv/bin/ansible-playbook --syntax-check -i ansible/inventories/homelab.yml ansible/playbooks/report-os-patching.yml
scripts/secrets.py run /netbox -- make os-patching-report        # the lead; live, read-only
make os-patching-report-install OS_PATCHING_TIMER_APPROVED=yes   # the lead; the workstation's user timer
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| tests/os-patching.py | classes complete (not_collected_because); exactly-one membership; play pattern matches `collected`; stale entries; runner-migration.yml empty; guide table current; bounded metrics; playbook and probe read-only (no become, no apt cache file, ctime); version key never raises; probe and playbook run against the local machine; make target with a stand-in ansible-playbook (exit 4 keeps metrics and fails, no report means no metrics, exit 0 passes; with OS_PATCHING_PARTIAL_OK: 2 or 4 with a report succeed, no report, a failed push or exit 1/3/5/99/250 fail); the timer and service units; the floor (no host, no NetBox host) and the unparsable source (stand-in and the real ansible-playbook); the static classes; the unit's exact command and systemd-analyze verify; the four alerts every 5 minutes over 16 days with the timer's delay and a missed day (day 1/3/8/15: 0/5/9/12 alerts, none flaps; the round-1 rules flapped 70 times); manual runs; the dashboard's host table on a host that stopped answering and a rebooted host | `.venv/bin/python tests/os-patching.py` | 15 tests passed (worker, timer round 2, 2026-12-08) |
| tests/observability.py | the os-patching rules and dashboard ask only for series scripts/os-patching.py writes, with its labels; daily repeat on the default receiver; "not collected" is a value mapping, empty cells otherwise | `.venv/bin/python tests/observability.py` | passed (worker, 2026-12-08) |
| tests/stage-a.py | the legacy `proxmox` group no longer resolves a node to 192.168.0.14 | `.venv/bin/python tests/stage-a.py` | not run whole: it first needs the doku.infra collection (homelab Forgejo); the changed block run alone with ansible-inventory passed |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| tests/os-patching.py | 8 tests passed | e1a14ea6 | 2026-12-08 |
| tests/os-patching.py after review round 1 | 11 tests passed | worker branch worktree-task-132-os-patching | 2026-12-08 |
| configure-workstation-host.yml `--list-hosts` with the default inventory | hosts (0) (was pve-lab at 192.168.0.14) | ff069f75 | 2026-12-08 |
| playbook against the worker's own machine (local connection, unprivileged), normal and `--check` | host ok=2 changed=0; report.json written 0600; 9 measures plus the collection time, class from the test group | manual run in the job's scratch directory | 2026-12-08 |
| live report on the homelab, one host (the lead's observation) | exit 0; report.json and metrics.prom written | `make os-patching-report OS_PATCHING_ARGS='--limit pve-lab:localhost'` (the lead) | 2026-12-08 |
| live report on the homelab, all hosts, no push (the lead's observation) | exit 2 in 28 s; 16 hosts collected; unreachable: pbs (stopped), pve-core (down since 04:02Z, hardware) and its guests dns-01, k3s-server-02, pg-01; nine hosts not collected by design (home_assistant, edge, vaultwarden, media); every collected Debian VM with unattended-upgrades enabled and upgraded that day; ten VMs reboot_required with a running kernel older than the newest installed; the four reachable Proxmox nodes 18-19 pending (3-4 security), no unattended-upgrades, last upgrade 11-12 days before; mgmt-control-01 (Ubuntu 26.04) 63 pending, 0 security | `make os-patching-report` (the lead) | 2026-12-08 |
| timer round 2 offline checks | see the worker's report for timer round 2: tests/os-patching.py 15 passed, tests/observability.py passed, merge gate after the last commit | branch task/task-132-report-timer | 2026-12-08 |
| round 3 offline checks | see the worker's report for round 3: tests/os-patching.py 13 passed, tests/observability.py passed, grafana-dashboards --check clean | branch task/task-132-report-timer | 2026-12-08 |
| timer installed, alerts and dashboard deployed | not verified: the lead's (`make os-patching-report-install`, `make observability-configure`) | | |

## Completion summary

_Not completed._ Remaining: the lead installs the timer and deploys the rules and dashboard, then the decisions of
the guide's open list (item 1: a role that makes automatic updates Git's, proposed).
