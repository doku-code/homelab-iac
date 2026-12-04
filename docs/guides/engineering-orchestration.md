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
source_paths: [CLAUDE.md, .claude/settings.json, .claude/worker-settings.json, scripts/agent-worker.sh, ansible/roles/agent_worker, scripts/program-board.py, scripts/lead-integrate.sh, scripts/merge-gate.sh, scripts/merge-gate-steps.py, .githooks/pre-push]
related: [M016, TASK-047, TASK-048, TASK-064, GUIDE-handoff, ADR-021, ARCH-dokulab-program]
---

# Engineering orchestration

One **lead** Claude Code session on `mgmt-control-01` coordinates the engineering program: contracts, scheduling,
delegation, review, integration, CI and release reconciliation, consumer adoption, and the authorized live
operations. Delegated agents implement or research bounded assignments. Everything here uses native Claude Code
features (verified on CLI 2.1.335, 2026-12-04); there is no custom process manager.

`AGENTS.md` (safety, layer ownership, conventions) and `CLAUDE.md` still apply to every agent. Live infrastructure
changes keep their existing gate: the operator's go for that operation, run by the lead from the main checkout.

## Agents and when to use which

| Kind | Started with | Runs as | Use for |
|---|---|---|---|
| Lead | `claude -n lead` in `~/homelab-iac` | `ubuntu` (operator) | coordination, integration, review, merges, pushes, publication, credentialed and live operations |
| Research or review subagent | Agent tool, `run_in_background`, a `name` | the lead's process and permissions | read-only research, assessments, independent reviews |
| Implementation worker | `scripts/agent-worker.sh prepare <slug> <repo>` then `start <slug> <brief>` | `claude-worker` (TASK-048), background Claude session in `/srv/agent-work/<slug>` | all implementation |

Subagents inherit the lead's permissions and credentials: never give one an implementation that runs code from
a repository. Implementation goes to a worker.
## Limits

- **At most four actively executing delegated agents**, the lead excluded: running subagents plus busy worker
  sessions. Read-only reviews count. Idle sessions do not. Count with `ListAgents` (subagents) and `scripts/agent-worker.sh list`
  (workers).
- **Depth one**: `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH=1` (`.claude/settings.json`) for subagents; the worker
  settings deny the `Agent` and `Workflow` tools, so a worker cannot delegate.
- `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS=4` caps subagents of one session; the four-slot rule across subagents
  and worker sessions is the lead's to keep.
- Start work only when a task is ready (dependencies met, acceptance criteria written); never create work to fill
  slots.

## Workspaces

- `~/homelab-iac` on `main` is the **integration checkout**: only the lead writes there, and privileged Make
  targets run only there (it holds `.local/`, the legacy roots' local state and the OpenTofu state of
  `pve-management-control`). Two older interactive sessions may sit idle in it: they are the operator's.
- Each assignment gets a clone `/srv/agent-work/<slug>` (`prepare`: `--no-hardlinks`, no remote, branch
  `task/<TASK-ID>-<slug>` from the given base). The worker commits there; the lead runs `fetch <slug> <repo>`
  (branch `worker/<slug>` in its checkout), reviews, pushes the branch to Forgejo, opens the pull request and
  merges after checks and review. `remove <slug>` deletes the clone and the session.
- Clones of other repositories come from the lead's clone under `~/work/<org>/<repo>`.
- Never switch the branch of a checkout while a validation runs in it; never let two agents write one clone.
- Native `claude -w` worktrees remain available for the lead's own experiments (`.claude/worktrees/`, from
  local `HEAD`), not for workers: a worktree's Git directory lives in the lead's home.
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

A brief is the worker's only context. It states: the task id and goal, the repository and the files or
directories it may touch, acceptance criteria, the verification commands, what not to do (no task edits, no
network calls to homelab services, no credentials), and the report format (changed files, tests and observed
results, open points). It names the commit convention: Conventional Commits, no co-author trailer. Record
`agent`, `workspace`, `branch` and `stage` in the task before `start`.

- `start` launches `claude --bg --name <slug> --permission-mode auto` as the worker in its clone.
- `send <slug> "<message>"` continues an idle worker's session with a follow-up (a resumed background session is
  a new session under the same name).
- `logs <slug>` shows recent output; `list` lists the worker's sessions with status (busy, waiting, idle).
- `wait <slug>` returns when the worker is idle (a `waiting` permission prompt is denied on its own in an
  unattended session); run it in the background for one notification, never a polling conversation.
- A background session may commit in its own Claude worktree (branch `worktree-<slug>`); `fetch` takes the newer
  of that branch and `task/<slug>`.
- Verify a worker's result as the worker (`sudo -n -u claude-worker`, fresh clone and environment), never by
  running its code in the lead's session. homelab-iac changes reach `main` only through
  [Integrating a change](#integrating-a-change).

## Integrating a change

`scripts/lead-integrate.sh <worker-ref|branch> [--message M] [--no-push]`, run in `~/homelab-iac` on `main`, is the
lead's only path to `main` in homelab-iac
([TASK-064](../../tasks/TASK-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate.md)). It stops at the first failure, before `main` moves:

1. A fresh worktree under `.local/integrate/` from the current `origin/main`; `git merge --no-ff` of the ref. A
   conflict stops it and leaves the worktree for the lead to resolve (then run it again on the resolved branch).
2. `harness docs index` and `make docs-maps` in the worktree; what they regenerate is folded into the merge commit.
3. The merge commit is published to the group-readable bare repository `/srv/agent-work/.lead.git`
   (`gate/<sha>`) and gated there as `claude-worker` (`sudo -n -u claude-worker`), output in
   `.local/merge-gate/<sha>.log`. The gate code is the **trusted copy from `origin/main`**
   (`scripts/merge-gate.sh` and `scripts/merge-gate-steps.py`, copied into a temporary directory under
   `/srv/agent-work`): a candidate is never validated only by its own gate. The steps still come from the
   candidate's own workflow YAML, because the tests change with the candidate. When the candidate changes
   `scripts/merge-gate*`, `.githooks/` or `scripts/lead-integrate.sh`, the output says THE GATE ITSELF CHANGED,
   main's gate runs first and the candidate's second, and both must pass. Bootstrap only: while `origin/main` has
   no gate (the integration that introduces it), the candidate's gate runs with a warning and the stamp records
   `gate=bootstrap`.
4. Only on PASS: the stamp `.local/merge-gate/<sha>.ok` (sha, tree, the gates' summary lines), a fast-forward of
   `main`, and `git push origin main` (with `--no-push`, the push is left to the lead; the stamp still covers it).

The gate (`scripts/merge-gate.sh <git-dir> <ref>`) checks out the exact commit with its full history in a fresh
directory, prints its sha and tree, and runs **every** `run:` step of `validate.yml` and then of
`harness-docs-validate.yml`, in order, as `scripts/merge-gate-steps.py` derives them from the YAML: the gate cannot
drift from CI, and a test that another change broke fails here, not on `main`. The only steps it does not run set up
the CI machine (checkout, tool installation); each is listed in `SKIPS` with its reason and the tools that must be
on `PATH` instead (gitleaks from `/srv/agent-work/.gitleaks`, Compose v2, terraform, tofu, kubectl, Python 3.14 as
`MERGE_GATE_CONTROLLER_PYTHON`). A step condition, an expression or an unknown action is an error, never a silent
skip; `tests/merge-gate.py` checks the table against the real workflows. A failing step ends the gate:

```text
merge-gate: FAIL step 4/8 validate.yml: breaks on purpose (exit 3, 0s)
merge-gate: --- last 40 lines of its output ---
  | context-line
  | boom-on-stderr
merge-gate: --- end of output; full log: <work>/logs/004.log ---
merge-gate: candidate <sha> tree <tree> NOT validated; work directory kept: <work>
```

`make install-hooks` links `.githooks/pre-push` into the checkout's hooks directory (the lead installs it; it
coexists with `harness hooks install`). It refuses a push that updates `refs/heads/main` unless the pushed sha has
a stamp whose `tree=` equals the commit's tree. `MERGE_GATE_BYPASS='<reason>' git push ...` overrides it for an
emergency only: the push is printed as bypassed and logged with the reason in `.local/merge-gate/bypass.log`;
record the reason in the task and run the gate on that commit afterwards.
## Session recovery

At the start of a resumed lead session (after compaction, a usage limit, a terminal or VM restart):

1. Read `harness status` (injected), `docs/handoff.md` and this guide; run `make program-board`.
2. List what is actually running: `ListAgents` and `scripts/agent-worker.sh list`. Subagents of a previous lead
   process are gone; worker sessions survive a lead restart but not a VM restart; their clones survive both.
3. For each open task with an `agent`: compare the record with reality. A live worker: message it for a status
   line (`send`). A finished or dead one: read `logs <slug>` and its clone (`fetch <slug>`, then
   `git log HEAD..worker/<slug>`). Resume a stopped worker with `send` (resumes its session); if it cannot be
   restored, `start` a new session in the same clone from the task's brief and last checkpoint.
4. Verify every claimed result yourself: commits on the branch, CI run state in Forgejo, published packages,
   deployments (read-only checks). Nothing initiated before the interruption counts as done until observed.
5. Update the tasks' `program` blocks and checkpoints, then schedule ready work within the four slots.

## Security boundaries

- **Worker identity** (TASK-048, verified by `make agent-worker-probe`): `claude-worker` cannot read the lead's
  home (SSH keys, kubeconfig, Phase and Infisical logins, Forgejo credentials, Claude credentials), `.local/`,
  OpenTofu state, the lead's processes or runtime directory, the Docker socket, `/root` or `/etc/shadow`; it has
  no sudo right and no privileged group; its clones have no remote. The Claude permission profile
  (`.claude/worker-settings.json`, installed as the worker's user settings) is a second layer only.
- The lead holds every credential and injects secrets only through `scripts/secrets.py run <path> --` in its own
  session. Never put a secret, token or private value into a brief, a message, a report, a task or a commit.
- Never use `--dangerously-skip-permissions` or `bypassPermissions`.
- No browser automation where an API or CLI exists. Nothing from the operator's employer (code, credentials,
  customer data, configuration, its organizations on Forgejo) is read or copied: DokuLab is independent.
## Harness compatibility

The vendored harness (`tools/agent-harness`) is the operator's project and is not modified here. Its CLI,
skills (`/task-execution`, `/context-retrieval`, …), `.claude/agents` definitions, the `SessionStart` hook and
`harness check` are used as they are; the `program` block is extra frontmatter that the harness tolerates.
Changes that belong upstream (a `program` schema in `harness check`, `harness status` showing assignments) are
proposals for the operator, not edits here.
