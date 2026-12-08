---
id: TASK-048
title: Separate Unix identity for delegated worker sessions on mgmt-control-01
summary: Worker sessions run as a user without the operator's SSH keys, kubeconfig, Phase/Infisical login, Forgejo credentials or .local; managed by the mgmt_control role.
type: task
status: completed
priority: high
milestone: M016
created: 2026-12-04
updated: 2026-12-08
tags:
- agents
- security
- workstation
depends_on:
- TASK-047
related:
- GUIDE-engineering-orchestration
- ADR-009
related_decisions: []
related_implementations:
- ansible/roles/agent_worker/tasks/main.yml
- ansible/roles/agent_worker/defaults/main.yml
- ansible/playbooks/configure-agent-worker.yml
- ansible/playbooks/configure-mgmt-control.yml
- scripts/agent-worker.sh
- Makefile
related_tests:
- tests/agent-worker.py
tests_justification: ''
verification_commands:
- make agent-worker-check
- make agent-worker-probe
- make mgmt-check
evidence:
- make agent-worker-configure 2026-12-04 ok=19 changed=12 failed=0
- make agent-worker-probe 2026-12-04 0 failures
- '2026-12-07: Records pass (TASK-114): criterion 2: Workers run as claude-worker since: TASK-050 ''Worker result | 5 commits (aae854c)'' and ''Lead verification (fresh clone, run as claude-worker)'' (2026-12-04); TASK-064 program.agent ''task-064-merge-gate (claude-worker, claude-opus-5-5, medium)''; TASK-109 ''2026-12-07 delivered by a worker (claude-opus-5-5, medium) and reviewed (opus, high; minors fixed)''. The ''Not logged in'' row is superseded; the login blocker removed (TASK-050, TASK-064, TASK-109)'
- '2026-12-08: agent-worker.sh send was refused once as ''Workspace not trusted'' for a clone started twenty minutes earlier; the helper now records the workspace trust before every start and every send (one function), tests/agent-worker.py runs the snippet on a sample account file (other entries and mode 0600 kept)'
program:
  repo: homelab-iac
  stage: done
  agent: lead
  workspace: ''
  branch: main
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-04: operator (TASK-048 approved)'
  workstream: Engineering Platform
---

# Separate Unix identity for delegated worker sessions on mgmt-control-01

## Goal

A delegated worker session cannot read the operator's credentials even through a command its permission rules
do not match. Today workers run as `ubuntu`; the worker profile (`.claude/worker-settings.json`) is a guardrail,
not isolation ([orchestration guide](../docs/guides/engineering-orchestration.md), "Security boundaries").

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
- [x] The lead starts a worker as that user in a clone it owns, messages it and reads its result (needs the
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

Completed 2026-12-07 (records pass, TASK-114). Earlier note: Remaining: the worker's Claude Code login (operator), then one real worker session.
