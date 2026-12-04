---
title: TASK-048 — Separate Unix identity for delegated worker sessions on mgmt-control-01
description: Worker sessions run as a user without the operator's SSH keys, kubeconfig, Phase/Infisical login, Forgejo credentials or .local; managed by the mgmt_control role.
published: true
tags:
- task
- planned
- agents
- security
- workstation
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-048 — Separate Unix identity for delegated worker sessions on mgmt-control-01

> **ID:** TASK-048 · **Type:** task · **Status:** planned · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-048-separate-unix-identity-for-delegated-worker-sessions-on-mgmt.md)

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

- [ ] A worker user exists, managed by Ansible, without access to `~ubuntu/.ssh`, `.kube`, `.phase`,
      `.infisical`, `.git-credentials`, `.terraform.d` or `~/homelab-iac/.local`.
- [ ] The lead starts a worker as that user in a worktree it owns, messages it and reads its result.
- [ ] A probe as the worker user fails to read each credential path (exit codes recorded).
- [ ] The guide's launch command and boundary section describe the new identity.

## Verification

```
make mgmt-check
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | the playbook's worker-user tasks (to be added with the change) | `make mgmt-check` | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._ Needs the operator's go before `make mgmt-configure`.
