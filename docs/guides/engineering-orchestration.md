---
id: GUIDE-engineering-orchestration
title: "Engineering orchestration: lead session, delegated agents, program backlog and recovery"
summary: "How the lead Claude Code session delegates, isolates and tracks work across repositories, how many agents run at once, what a worker may touch, and how a resumed session reconciles state."
type: guide
status: current
importance: 4
created: 2026-12-04
updated: 2026-12-04
last_verified: 2026-12-04
tags: [guide, agents, orchestration, claude-code]
topics: [orchestration, delegation, subagents, background-sessions, worktrees, backlog, session-recovery]
source_paths: [CLAUDE.md, .claude/settings.json, .claude/worker-settings.json, .claude/agents, scripts/program-board.py, tests/program-board.py]
related: [M016, TASK-047, TASK-048, GUIDE-handoff]
---

# Engineering orchestration

One **lead** Claude Code session on `mgmt-control-01` coordinates the engineering program: contracts, scheduling,
delegation, review, integration, CI and release reconciliation, consumer adoption, and the authorized live
operations. Delegated agents implement or research bounded assignments. Everything here uses native Claude Code
features (verified on CLI 2.1.335, 2026-12-04); there is no custom process manager.

`AGENTS.md` (safety, layer ownership, conventions) and `CLAUDE.md` still apply to every agent. Live infrastructure
changes keep their existing gate: the operator's go for that operation, run by the lead from the main checkout.

## Agents and when to use which

| Kind | Started with | Lives in | Permissions | Use for |
|---|---|---|---|---|
| Lead | `claude -n lead` in `~/homelab-iac` | interactive session | the operator's session settings | coordination, integration, review, commits, pushes, live operations |
| Research or review subagent | Agent tool, `run_in_background`, a `name`, type `harness-context-retriever` / `harness-code-reviewer` | the lead's process | file tools only | read-only assessments, independent reviews |
| Worker session | `claude --bg -w <slug> --name <slug> --permission-mode auto --settings .claude/worker-settings.json "<brief>"` | its own detached process and git worktree | worker profile (below) | implementation that takes time or must outlive the lead session |
| Short implementer | Agent tool, type `harness-implementer`, `isolation: "worktree"` | the lead's process, own worktree | **the lead's** permissions | small, disjoint file sets the lead watches to completion |

Prefer a worker session for any implementation: it has the restricted profile, survives a lead restart and can be
attached to (`claude attach <id>`). A subagent inherits the lead's permissions, so give it only read-only work or
a short, fully specified edit.

## Limits

- **At most four actively executing delegated agents**, the lead excluded: running subagents plus busy worker
  sessions. Read-only reviews count. Idle sessions do not. Count with `ListAgents` (teammates and peer sessions,
  with busy/idle) or `claude agents --json`.
- **Depth one**: `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH=1` (`.claude/settings.json`) for subagents; the worker
  profile denies the `Agent` and `Workflow` tools, so a worker cannot delegate.
- `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS=4` caps subagents of one session; the four-slot rule across subagents
  and worker sessions is the lead's to keep.
- Start work only when a task is ready (dependencies met, acceptance criteria written); never create work to fill
  slots.

## Workspaces

- `~/homelab-iac` on `main` is the **integration checkout**: only the lead writes there, and privileged Make
  targets run only there (it holds the git-ignored `.local/`, state beside the legacy roots and the OpenTofu
  state of `pve-management-control`). Two older interactive sessions may sit idle in it: they are the
  operator's; never hand them work.
- Every delegated assignment gets its own worktree under `.claude/worktrees/<slug>` (git-ignored) on branch
  `task/<TASK-ID>-<slug>`, created by `claude -w` or `isolation: "worktree"`. Worktrees start from the local
  `HEAD` (`worktree.baseRef: head`), so unpushed commits on `main` are included. A worktree has no `.local/`.
  Claude Code refuses git commands in a worktree session that could reach outside it (observed).
- Other repositories: one clone per repository under `~/work/<repo>` as its integration checkout, worktrees
  under its own `.claude/worktrees/`. A worker gets the repository it owns, not the whole home directory.
- Never switch the branch of a checkout while a validation runs in it; never let two agents write one checkout.
- After integration: `claude rm <id>` removes a finished worker session and its worktree; delete merged
  `task/` branches.

## Program backlog

`tasks/` remains the **only** registry (the harness's task documents: id, status, priority, milestone,
`depends_on`, acceptance criteria, `verification_commands`, `related_tests`, evidence). Delegated or
multi-repository work adds an optional `program` block to the task's frontmatter:

```yaml
program:
  repo: homelab-iac            # owning repository
  stage: implementation        # planned | implementation | review | ci | publication |
                               # consumer-integration | operational-verification | done
  agent: sdk-tofu              # worker or subagent name, "lead", or empty
  workspace: .claude/worktrees/task-048-sdk-tofu
  branch: task/TASK-048-sdk-tofu
  pr: ""                       # "<repo>#<number>" once opened (no URLs: documents carry no hostnames)
  ci: none                     # none | pending | passed | failed, optionally followed by the run number
  artifacts: []                # packages, images, releases the task must publish
  blockers: []                 # one line each
  authorization: none          # none | "required: <operation>" | "granted <date>: <operator's words>"
```

- `stage` separates the phases: a merged pull request is not `done` while publication, consumer integration
  or operational verification remain. `status: completed` requires `stage: done` and recorded evidence.
- One task per stage that another agent owns (an implementation task and its consumer-integration task in the
  consumer repository), linked with `depends_on`.
- A task for another repository lives here with `program.repo` set until that repository has its own harness
  backlog; then it moves, and this task links to it. `depends_on` takes only IDs of this repository (`harness
  check` rejects others): write a dependency on another repository's task as a `blockers` line,
  `<repo>:<TASK-ID> <what is awaited>`.
- `make program-board` lists open tasks with a `program` block; `make program-board-check` validates the blocks
  (`tests/program-board.py`, part of the offline tests).
- Checkpoints: the assigned agent reports progress to the lead; **the lead** writes the checkpoint into the task
  body (what is done, what is next, branch head commit). Workers do not edit tasks.
- Plane Community Edition becomes the operational interface once deployed and integrated; until a decision
  says otherwise, `tasks/` stays authoritative and Plane mirrors it. No Forgejo Kanban synchronization.

## Assigning work

A brief is the worker's only context. It states: the task id and the task file to read, objective, the files or
directories it may touch, acceptance criteria, the verification command, what not to do (no commits outside its
branch, no push, no task edits, no live operations), and the report format (changed files, tests and observed
results, open points). Record `agent`, `workspace`, `branch` and `stage` in the task before starting it.

Follow-ups go through `SendMessage` (subagent by name; worker by its session name). A message to a busy subagent
waits until its current turn ends. To hear when a worker finishes, send with `notify_when_idle: true` rather than
polling. `claude logs <id>` shows a worker's recent output; `TaskStop` stops a subagent, `claude stop <id>` a
worker.

## Session recovery

At the start of a resumed lead session (after compaction, a usage limit, a terminal or VM restart):

1. Read `harness status` (injected), `docs/handoff.md` and this guide; run `make program-board`.
2. List what is actually running: `ListAgents` and `claude agents --json --all`. Subagents of a previous lead
   process are gone; worker sessions survive a lead restart but not a VM restart.
3. For each open task with an `agent`: compare the record with reality. A live worker: message it for a status
   line. A finished or dead one: read `claude logs <id>` (or its transcript under `~/.claude/projects`) and the
   branch in its worktree (`git -C .claude/worktrees/<slug> log main..HEAD`, `git status`). Resume a stopped
   worker with `claude --bg --resume <session-id>` or `claude respawn <id>`; if it cannot be restored, start a new
   worker on the same worktree and branch from the task's brief and last checkpoint.
4. Verify every claimed result yourself: commits on the branch, CI run state in Forgejo, published packages,
   deployments (read-only checks). Nothing initiated before the interruption counts as done until observed.
5. Update the tasks' `program` blocks and checkpoints, then schedule ready work within the four slots.

## Security boundaries

- **Worker profile** (`.claude/worker-settings.json`, loaded with `--settings`, deny rules beat any allow
  rule): no `Agent`/`Workflow`; no reads of `~/.ssh`, `~/.kube`, `~/.phase`, `~/.infisical`, `~/.terraform.d`,
  `~/.git-credentials` or the main checkout's `.local/`; no `ssh`, `scp`, `kubectl`, `helm`, `infisical`, `phase`,
  `scripts/secrets.py`, `git push`, `tofu`/`terraform apply|destroy`, or `make *-plan|apply|configure|deploy|approve`.
  Verified 2026-12-04: a worker asked to read `~/.git-credentials` was refused by the permission layer.
- **This is a guardrail, not isolation.** Workers run as the `ubuntu` user. The same probe could still list
  `~/.ssh` and `.local/` through a command the rules did not match, and Claude Code's `sandbox` setting did not
  restrict those reads in this configuration. Real separation needs a dedicated Unix user for workers without
  the operator's keys, kubeconfig, Phase/Infisical login or Forgejo credentials: TASK-048, a change to
  `ansible/playbooks/configure-mgmt-control.yml` that needs the operator's go. Until then, give workers code-only assignments and keep every credentialed step with
  the lead.
- Secrets reach a process only through `scripts/secrets.py run <path> --` in the lead's session. Never put a
  secret, token or private value into a brief, a message, a report or a task.
- Never use `--dangerously-skip-permissions` or `bypassPermissions`. Workers use `--permission-mode auto`, the
  same class as the lead, so cross-session messages are not held for approval.
- No browser automation where an API or CLI exists. Nothing from the operator's employer (code, credentials,
  customer data, corporate configuration) enters DokuLab repositories.

## Harness compatibility

The vendored harness (`tools/agent-harness`) is the operator's project and is not modified here. Its CLI,
skills (`/task-execution`, `/context-retrieval`, …), `.claude/agents` definitions, the `SessionStart` hook and
`harness check` are used as they are; the `program` block is extra frontmatter that the harness tolerates.
Changes that belong upstream (a `program` schema in `harness check`, `harness status` showing assignments) are
proposals for the operator, not edits here.
