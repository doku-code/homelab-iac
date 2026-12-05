---
title: TASK-048 — Separate Unix identity for delegated worker sessions on mgmt-control-01
description: Worker sessions run as a user without the operator's SSH keys, kubeconfig, Phase/Infisical login, Forgejo credentials or .local; managed by the mgmt_control role.
published: true
tags:
- task
- in-progress
- agents
- security
- workstation
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-048 — Separate Unix identity for delegated worker sessions on mgmt-control-01

> **ID:** TASK-048 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [63e240672d8d](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/63e240672d8d2c7492ef4472dd56da3304288518/tasks/TASK-048-separate-unix-identity-for-delegated-worker-sessions-on-mgmt.md) · `tasks/TASK-048-separate-unix-identity-for-delegated-worker-sessions-on-mgmt.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-048-separate-unix-identity-for-delegated-worker-sessions-on-mgmt.md)
>
> **Related:** [Engineering orchestration](/docs/guides/engineering-orchestration) · [ADR-009: Management VM as a GNOME admin workstation](/docs/decisions/adr-009-management-vm-gnome-admin-workstation) · [TASK-047 — Orchestration foundations: lead role, worker boundaries, program backlog fields and session recovery](/tasks/task-047-orchestration-foundations-lead-role-worker-boundaries-progra)

## Goal

A delegated worker session cannot read the operator's credentials even through a command its permission rules
do not match. Today workers run as `ubuntu`; the worker profile (`.claude/worker-settings.json`) is a guardrail,
not isolation ([orchestration guide](/docs/guides/engineering-orchestration), "Security boundaries").

## Context

- Probe 2026-12-04 (TASK-047): with the worker profile, reading `~/.git-credentials` was refused, but listing
  `~/.ssh` and the main checkout's `.local/` succeeded; the `sandbox` setting did not restrict those reads.
- The workstation is configured by `ansible/playbooks/configure-mgmt-control.yml` (role `admin_workstation`,
  ADR-009).
- Open design points: how the worker user gets Claude Code authentication without the operator's credential
  files; where worker worktrees live (a directory the worker owns, shared group for the lead to review and
  integrate); whether workers may read the main checkout at all.

## Acceptance criteria

- [x] A worker user exists, managed by Ansible, without access to `~ubuntu/.ssh`, `.kube`, `.phase`,
      `.infisical`, `.git-credentials`, `.terraform.d` or `~/homelab-iac/.local`.
- [ ] The lead starts a worker as that user in a clone it owns, messages it and reads its result (needs the
      worker's Claude Code login).
- [x] A probe as the worker user fails to read each credential path (`make agent-worker-probe`).
- [x] The guide's launch command and boundary section describe the new identity.

## Design

- Account `claude-worker` (password locked, login only through the lead's `sudo -u`), groups exactly
  `claude-worker` and `agent-work`; the play fails if it is ever in sudo, adm, docker, lxd, libvirt, kvm, disk,
  shadow or systemd-journal, or has a sudo right. Home 0700.
- Work area `/srv/agent-work` (root:agent-work, 2770): the lead clones the source with `--no-hardlinks`, removes
  `origin`, and the worker commits on `task/<slug>`; the lead fetches the branch, reviews, pushes and merges.
  The worker never has a remote, a token or the lead's checkout.
- The worker's own toolchain via mise (no Phase or Infisical CLI); its Claude Code user settings are the
  repository's worker profile (second layer).
- `scripts/agent-worker.sh` (prepare, start, send, list, logs, fetch, stop, remove, probe) is the lead's only
  interface; it uses `sudo -H bash -lc` (argv-safe) to act as the worker.

## Verification

```
make mgmt-check
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| tests/agent-worker.py | role (groups, modes, asserts, no sudo), playbooks, helper (sudo form, probe paths), Make gate | `make agent-worker-check` | pass |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| `make agent-worker-configure AGENT_WORKER_CONFIGURE_APPROVED=yes` | ok=19 changed=12 failed=0 (`.local/agent-worker-configure-1.log`) | | 2026-12-04 |
| `make agent-worker-probe` | 18 accesses refused: lead's home, `.ssh/id_ed25519`, `.git-credentials`, `.kube/config`, `.phase`, `.infisical`, `.terraform.d`, `.claude/.credentials.json`, `.local`, OpenTofu state, `/run/user/1000`, the lead's process environment, Docker socket, `sudo -n`, `/root`, `/etc/shadow`, privileged groups, SSH to a node; work area writable (`.local/agent-worker-probe-1.log`) | | 2026-12-04 |
| Round trip | lead `prepare` from the main checkout, worker commit on `task/probe-clone` (no remote, no `.local`), lead `fetch` saw the commit, `remove` cleaned up | | 2026-12-04 |
| Worker Claude session | not verified: `Not logged in` | | 2026-12-04 |

## Completion summary

_Not completed._ Remaining: the worker's Claude Code login (operator), then one real worker session.
