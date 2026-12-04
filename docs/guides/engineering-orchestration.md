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
source_paths: [CLAUDE.md, .claude/settings.json, .claude/worker-settings.json, scripts/agent-worker.sh, ansible/roles/agent_worker, scripts/program-board.py, scripts/lead-integrate.sh, scripts/merge-gate.sh, scripts/merge-gate-steps.py, scripts/install-hooks.sh, .githooks/pre-push]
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

`scripts/lead-integrate.sh <worker-ref|branch> [--message M] [--no-push] [--accept-gate-change]
[--accept-removed-steps]`, run in `~/homelab-iac` on `main`, is the lead's only path to `main` in homelab-iac
([TASK-064](../../tasks/TASK-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate.md)). It stops at the
first failure, before `main` moves. **Nothing of the candidate runs as the lead**: no hook, no generator, no script.

1. A fresh worktree under `.local/integrate/` from the current `origin/main`; `git merge --no-ff` of the ref. A
   conflict stops it and leaves the worktree for the lead. Every git command on the candidate runs with
   `core.hooksPath=/dev/null` and `core.fsmonitor=false`.
2. A candidate that touches the gate is refused unless `--accept-gate-change`; then main's gate runs first and the
   candidate's second, and both must pass. The gate is `scripts/merge-gate*`, `scripts/lead-integrate.sh`,
   `scripts/install-hooks.sh`, `.githooks/`, the Makefile's `install-hooks` target, `harness.yaml` (a change of its
   `paths` or `documents`, which decide where the harness reads and writes, is named separately) and the workflows
   the gate does not run (`deploy.yml`, `harness-wiki-publish.yml`, `publish-ci-base.yml`).
3. The merge commit is pushed to `/srv/merge-gate/candidates.git` and gated by **main's trusted copy** of
   `scripts/merge-gate.sh`, `scripts/merge-gate-steps.py` and `tools/agent-harness`, copied from `origin/main` into
   `/srv/merge-gate/code.*` (lead-owned, group `claude-gate`, directories 2750, files 0640; `stat` and `find` check
   every entry right before the run, and refuse a link). It runs as **`claude-gate`** in a transient system unit:

   ```text
   sudo -n systemd-run --wait --pipe --collect --quiet --expand-environment=no --unit=merge-gate-<sha>-<label>-...
     -p User=claude-gate -p Group=claude-gate
     -p PrivateTmp=yes -p PrivateDevices=yes -p NoNewPrivileges=yes -p RestrictSUIDSGID=yes -p RemoveIPC=yes
     -p ProtectSystem=strict -p ProtectHome=yes -p ReadWritePaths=/srv/merge-gate/runs/run.<sha>.<label>.<time>.<pid>
     -p KillMode=control-group -p RuntimeMaxSec=2h -p MemoryMax=8G -p TasksMax=4096 -p UMask=0027
     -p WorkingDirectory=<run> -p Environment=PATH=/usr/bin:/bin -p Environment=HOME=<run>/home ...
     -p Environment=MERGE_GATE_...=... /bin/bash --noprofile --norc <code>/merge-gate.sh <candidates.git> <sha>
   ```

   The unit's environment is exactly that list; nothing of the lead's session reaches it. Only its run directory is
   writable; it cannot create setuid or setgid files, `/tmp` and `/dev` are private, IPC objects go with it, and the
   whole cgroup is killed when it ends. The Docker socket is not needed: `docker compose config` works without the
   daemon. Before and after each run, the gate is refused while a process of `claude-gate` runs or a file of
   `claude-gate` exists outside `/srv/merge-gate/runs` (`find / /tmp /var/tmp /dev/shm /run -xdev -user
   claude-gate`). The run directory is removed after a pass and kept after a failure; failed runs and `gate/<sha>`
   refs older than 14 days are removed by the next integration.
4. The gate's own step after "Rebuild controller environment" runs main's `harness docs index` and the candidate's
   `make docs-maps`. Stale generated docs end it with exit 3 and a patch (`.local/merge-gate/<sha>.maps.patch`).
   The lead checks it with main's parser before `git apply`: only modifications of existing 100644 files that main's
   harness writes or main's `docs-maps.py` pages name, and new 100644 files under exactly the harness's generated
   names; any deletion, rename, copy, mode change, link (`120000`), binary or unparsable header is refused. The
   diffstat is printed and recorded in the stamp; the patch is committed into the merge and the candidate gated again.
5. Only on PASS (a line naming that sha, tree and base, with `tools=verified`): the stamp `.local/merge-gate/<sha>.ok`
   (sha, tree, the gates' summary lines, gate changes, changed CI steps, the generated-docs diffstat), a fast-forward
   of `main`, and `git push origin main` (with `--no-push` the push is left to the lead; the stamp still covers it).
   While `origin/main` has no gate yet (the integration that introduces it), the candidate's gate and parser run
   with a warning and the stamp records `gate=bootstrap`.

**The gate** (`scripts/merge-gate.sh <git-dir> <ref>`) checks out the exact commit with its full history in a fresh
directory, prints its sha and tree, verifies its tools, and runs **every** `run:` step of `validate.yml` and then of
`harness-docs-validate.yml`, in order, as the parser beside it derives them from the candidate's YAML, plus the
generated-docs step. It also plans the base (`origin/main`) with the same parser: a run step the candidate removes is
printed as `REMOVED RUN STEP` and refused without `--accept-removed-steps`; a step with the same name and another
body is printed as `CHANGED RUN STEP` and recorded in the stamp (steps of the same name are compared in order). It
refuses step conditions, expressions, unknown actions, workflow `defaults:`, a plan in which nothing ran, and
`ran + skipped != total` (the counts are workflow steps; the gate's own step is not among them). Every other workflow
is listed in `NOT_GATED` with the triggers it may have (`workflow_dispatch` only; the wiki publication's exact `on:`
by sha256); an unlisted workflow that runs on `push` (branch globs and negations included), `workflow_run` or
`schedule` is refused. The only steps it does not run set up the CI machine; each is listed in `SKIPS` keyed on its
name and the sha256 of its text (`run`/`uses`, `env`, `with`), so an edited install step is refused until the
trusted table is reviewed. `python3` is the distribution's, as in CI; the controller step gets the pinned 3.14 by
name. A failing step ends the gate:

```text
merge-gate: FAIL step 5/8 validate.yml: breaks on purpose (exit 3, 0s)
merge-gate: --- last 40 lines of its output ---
  | context-line
  | boom-on-stderr
merge-gate: --- end of output; full log: <work>/logs/005.log ---
merge-gate: candidate <sha> tree <tree> NOT validated; work directory kept: <work>
```

**The gate's environment** (`ansible/roles/agent_worker`, `tasks/merge_gate.yml`): the system account `claude-gate`
(own group only, not in `agent-work`, no sudo, password locked, no login shell, no cron or at job); its home
`/var/lib/claude-gate` is root-owned and read-only to it. The lead starts the unit with its own operator sudo right;
the role grants no sudo right and proves, with the same unit properties, that the lead can start one as
`claude-gate`. Tools come from `/opt/merge-gate-tools` (root-owned), downloaded with the CI pins (gitleaks 8.30.1,
Compose 2.39.4 standalone, terraform 1.16.1, tofu 1.13.9, kubectl 1.35.8, Python 3.14.0) and reinstalled when a pin
changes (a version marker per tool); before any step the gate checks every archive against its sha256 and every
installed file against the archive's content (`TOOLS` in the parser; `tests/merge-gate.py` keeps it, the role and
`validate.yml` in step). `/srv/agent-work` is 3770 (sticky): a worker cannot rename or replace what the lead owns
there. The bare repository for verifying a worker's result moves from `/srv/agent-work/.lead.git` to
`/srv/agent-review/` (lead-owned, group `agent-work`, 2750): workers read it, only the lead writes it.

Apply the role on the workstation, check mode first, then for real, then probe:

```bash
make agent-worker-configure AGENT_WORKER_CONFIGURE_APPROVED=yes AGENT_WORKER_ARGS=--check   # diff only
make agent-worker-configure AGENT_WORKER_CONFIGURE_APPROVED=yes
make agent-worker-probe
id claude-gate                                                 # one group, claude-gate
git init -q --bare --shared=0640 /srv/agent-review/lead.git   # then re-point worker verification there
```

Check mode runs through on a machine without any of it: it reports the account, directories and downloads, prints
"would install" per tool, and skips what needs the group, the downloads or the account (adding the lead to the
group, unpacking, the group and sudo assertions, the unit proof). Log in again afterwards: `lead-integrate.sh`
refuses to run until the lead's session is in group `claude-gate`. A leftover `/var/lib/claude-gate/runs` from the
previous design is owned by `claude-gate` and makes the gate refuse; remove it.

**The hook.** `make install-hooks` installs a 0755 copy of `origin/main:.githooks/pre-push` into the checkout's
hooks directory (re-run it after a reviewed change of the hook reaches `origin/main`); it coexists with
`harness hooks install`. It refuses a push that updates or deletes `refs/heads/main` unless the pushed sha has a
stamp whose `tree=` equals the commit's tree, also from a worktree. `MERGE_GATE_BYPASS='<reason>' git push ...`
overrides it for an emergency only: the push is printed as bypassed and logged with the reason in
`.local/merge-gate/bypass.log`; record the reason in the task and gate that commit afterwards. The hook is
**advisory**: `git push --no-verify` or a force push from any other clone skips it. The backstop is Forgejo branch
protection on `main`.

**Worker clones.** A clone's `.git/config` is the worker's to write, and `safe.directory` lets the lead's git read
it. `scripts/agent-worker.sh` runs every git command of the lead's in a clone with `core.fsmonitor=false`,
`core.hooksPath=/dev/null` and `protocol.file.allow=always`; `fetch` refuses, and `agent-worker.sh configs` and the
probe report, a clone whose config sets an option that runs a program (`core.fsmonitor`, `core.hooksPath`,
`core.sshCommand`, `core.pager`, `core.editor`, `core.askPass`, `uploadpack.*`, `include.*`, `includeIf.*`,
`filter.*`, `diff.*.command`, `credential.*` and the like).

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
