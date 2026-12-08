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
related_implementations: [services/os-patching/inventory.yaml, ansible/playbooks/report-os-patching.yml, ansible/playbooks/files/os-patching-probe.py, scripts/os-patching.py, ansible/inventories/runner-migration.yml, ansible/inventories/homelab.yml, ansible/inventories/runner-bootstrap.yml, ansible/inventories/garage.yml, ansible/inventories/tfstate.yml]
related_tests: [tests/os-patching.py, tests/stage-a.py]
tests_justification: ""
verification_commands:
  - .venv/bin/python tests/os-patching.py
  - .venv/bin/python scripts/os-patching.py table --check
  - .venv/bin/ansible-playbook --syntax-check -i ansible/inventories/homelab.yml ansible/playbooks/report-os-patching.yml
evidence:
- '2026-12-08 05:36Z: review round 2: mergeable, and the report may be run against the live hosts (read-only: no become, no cache file, containers not collected). The reviewer''s new finding confirmed by the lead with a two-play sample (ansible-playbook --list-hosts): a limit without localhost skips the controller play, so no report is written; the Make comment and the guide now give the limit as <host>:localhost. Not yet run against a host'
- '2026-12-08 lead, live from main 0a67f135 (read-only, nothing pushed, no host changed): make netbox-inventory rc=0; make os-patching-report OS_PATCHING_ARGS=''--limit pve-lab:localhost'' rc=0 (report.json and metrics.prom written); make os-patching-report on every host rc=2 in 28 s: 16 hosts collected, 5 unreachable (pbs stopped; pve-core down and its guests dns-01, k3s-server-02, pg-01), 9 not collected by design (edge, vaultwarden, media, home_assistant groups). Observed: unattended-upgrades enabled on every collected Debian VM (upgraded the same day); ten VMs report reboot_required with a newer kernel installed; the four reachable Proxmox nodes have 18 or 19 upgrades pending (3 or 4 security), no automatic updates, last upgrade 11 to 12 days before; mgmt-control-01 63 pending, 0 security. Outputs .local/reviews/os-patching-report-20261208-all.out, .local/os-patching/report.json.'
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
- [ ] The lead runs the report once and records the observed state (a worker has no credentials).

## Verification

```
.venv/bin/python tests/os-patching.py
.venv/bin/python scripts/os-patching.py table --check
.venv/bin/ansible-playbook --syntax-check -i ansible/inventories/homelab.yml ansible/playbooks/report-os-patching.yml
scripts/secrets.py run /netbox -- make os-patching-report        # the lead; live, read-only
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| tests/os-patching.py | classes complete (not_collected_because); exactly-one membership; play pattern matches `collected`; stale entries; runner-migration.yml empty; guide table current; bounded metrics; playbook and probe read-only (no become, no apt cache file, ctime); version key never raises; probe and playbook run against the local machine; make target with a stand-in ansible-playbook (exit 4 keeps metrics and fails, no report means no metrics, exit 0 passes) | `.venv/bin/python tests/os-patching.py` | 11 tests passed (worker, 2026-12-08) |
| tests/stage-a.py | the legacy `proxmox` group no longer resolves a node to 192.168.0.14 | `.venv/bin/python tests/stage-a.py` | not run whole: it first needs the doku.infra collection (homelab Forgejo); the changed block run alone with ansible-inventory passed |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| tests/os-patching.py | 8 tests passed | e1a14ea6 | 2026-12-08 |
| tests/os-patching.py after review round 1 | 11 tests passed | worker branch worktree-task-132-os-patching | 2026-12-08 |
| configure-workstation-host.yml `--list-hosts` with the default inventory | hosts (0) (was pve-lab at 192.168.0.14) | ff069f75 | 2026-12-08 |
| playbook against the worker's own machine (local connection, unprivileged), normal and `--check` | host ok=2 changed=0; report.json written 0600; 9 measures plus the collection time, class from the test group | manual run in the job's scratch directory | 2026-12-08 |
| live report on the homelab | not verified: needs the lead (NetBox token, SSH) | `make os-patching-report` | |

## Completion summary

_Not completed._ Remaining: the lead's first live report, then the decisions of the guide's open list.
