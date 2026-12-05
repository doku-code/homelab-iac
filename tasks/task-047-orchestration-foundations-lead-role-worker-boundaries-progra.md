---
title: 'TASK-047 — Orchestration foundations: lead role, worker boundaries, program backlog fields and session recovery'
description: Verified Claude Code multi-agent mechanics, worker permission profile, the program block on tasks, a board script and the orchestration guide; first read-only assessment round.
published: true
tags:
- task
- completed
- agents
- orchestration
- claude-code
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-047 — Orchestration foundations: lead role, worker boundaries, program backlog fields and session recovery

> **ID:** TASK-047 · **Type:** task · **Status:** completed · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [c1062b8348ad](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/c1062b8348ada25d2a02e376f63cf1e1418f04a5/tasks/TASK-047-orchestration-foundations-lead-role-worker-boundaries-progra.md) · `tasks/TASK-047-orchestration-foundations-lead-role-worker-boundaries-progra.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-047-orchestration-foundations-lead-role-worker-boundaries-progra.md)
>
> **Related:** [Engineering orchestration](/docs/guides/engineering-orchestration) · [TASK-048 — Separate Unix identity for delegated worker sessions on mgmt-control-01](/tasks/task-048-separate-unix-identity-for-delegated-worker-sessions-on-mgmt)

## Goal

The operator's mandate of 2026-12-04: Claude Code CLI on `mgmt-control-01` becomes the lead engineering
orchestrator. Establish, with native features only, how it delegates (at most four active agents, depth one),
isolates workspaces, keeps a durable backlog and recovers after an interruption, without modifying the vendored
harness. No live infrastructure change.

## Context

- Claude Code CLI 2.1.335. Native pieces used: Agent tool (background named subagents, `SendMessage`,
  `ListAgents`, `TaskStop`), `claude --bg` worker sessions (`claude agents|logs|attach|stop|respawn|rm`),
  `claude -w` / `isolation: "worktree"`, `--settings` profiles, `worktree.baseRef`.
- Existing harness reused as is: tasks/milestones/decisions, `harness status` hook, skills, `.claude/agents`.
- Result: [orchestration guide](/docs/guides/engineering-orchestration); `program` block on tasks;
  `scripts/program-board.py`; worker profile `.claude/worker-settings.json`; `CLAUDE.md` and `AGENTS.md` notes.

## Acceptance criteria

- [x] Launch, follow-up message, monitoring and report collection verified for subagents and a background session.
- [x] Worker profile denies delegation, credential reads and live operations; its limit recorded truthfully.
- [x] `tasks/` holds the program backlog (`program` block), validated offline, no second registry.
- [x] Session recovery procedure written; first read-only assessment round done and integrated.

## Verification

```
make program-board-check
.venv/bin/harness check
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| tests/program-board.py | program block validation, board filter, real backlog valid, worker deny rules, slot and depth settings | `make program-board-check` | pass |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Three named background subagents (`arch-assess`, `infra-assess`, `workflow-assess`, file tools only) | listed as running by `ListAgents`; a follow-up `SendMessage` sent mid-run was acknowledged ("ACK follow-up") in the report | lead session transcript | 2026-12-04 |
| Report collection without the operator | final reports read from the subagent transcripts under `~/.claude/projects/<project>/<lead-session>/subagents/` | | 2026-12-04 |
| Background worker session in its own worktree (`claude --bg -w orch-probe`) | listed by `claude agents --json` (kind background, own worktree on branch `worktree-orch-probe`); answered; a cross-session `SendMessage` was answered (`PROBE-ACK 7319` in `claude logs`) | | 2026-12-04 |
| Worker profile (`--settings .claude/worker-settings.json`) | `wc -c < ~/.git-credentials` refused by the permission layer; `ls ~/.ssh` and `ls <checkout>/.local` **succeeded**; `sandbox.enabled` with `denyRead` did not restrict them: guardrail only, isolation is TASK-048 | | 2026-12-04 |
| Worktree guard | a worktree-isolated session refused `git -C .` reaching outside its worktree | | 2026-12-04 |
| Cleanup | `claude stop` + `claude rm` removed both probe sessions, worktrees and branches; `git worktree list` shows only the main checkout | | 2026-12-04 |
| `make program-board-check` | pass | | 2026-12-04 |
| Resume of a worker after a VM restart | not verified | | |

## Assessment round (2026-12-04, read-only)

- **Architecture** (`arch-assess`): one OpenTofu module (`terraform/modules/headless-vm`, no environment
  literals) is ready to extract; `scripts/secrets.py` and the NetBox tooling are close (domain defaults to
  remove); about ten Ansible roles are generic in logic but carry environment values in `defaults/` (~70 hits);
  no Python packaging exists; tests resolve scripts from the repository root; Make guards hard-code cluster
  addresses. Local state files exist in 14 stacks: none may move.
- **Engineering infrastructure** (`infra-assess`): Forgejo is a TrueNAS app, its move to `mgmt-git-01` waits on
  an approved backup; CI is push-to-`main` only, container jobs on `ci-runner-01` (Podman, shared capacity 2,
  four repository connections); the only published package is the `ci-base` image in the Forgejo OCI registry;
  no Renovate, no Plane, no package registry use beyond OCI. Renovate needs its own runner, a bot account and
  token in Phase; Plane defaults to k3s (not recovery-critical), the shared PostgreSQL, Authentik blueprint and
  its own Redis/object storage (placement open).
- **Agent workflow** (`workflow-assess`): no assignment, branch, stage, PR, CI or authorization fields existed;
  recommended optional keys, a guide, no scheduler or lock service. Adopted as the `program` block (PR as
  `<repo>#<n>`, no hostnames). Upstream requests for the operator: `harness status` showing assignments and
  worktrees; `depends_on` accepting `repo:ID`.

## Completion summary

Foundations in place and verified as recorded above. Remaining: worker isolation by identity (TASK-048, needs
the operator's go); the modular SDK initiative once the operator's architecture mandate arrives.
