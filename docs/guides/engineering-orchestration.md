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
first failure, before `main` moves, and runs one integration at a time (a lock in `.local/merge-gate/`). **Nothing of
the candidate runs as the lead**: no hook, no generator, no script; its workflows and `harness.yaml` are read as data
by main's parser.

**What the gate guarantees, and what it does not.** The trusted checks (the secret scan of the candidate's history,
the workflow and trigger rules, the gate-path checks) run from main's code on data no candidate code has touched. The
candidate's own steps then run candidate code, in the order and with the bodies main's parser read from its
workflows; changed, reordered or removed steps are shown and stamped. Their results bind only as far as the
candidate's tests do: a hostile candidate can write tests that pass. The gate proves that the published steps ran and
that the trusted checks passed; it does not prove a hostile candidate harmless. Review remains required.

1. A fresh worktree under `.local/integrate/` from the current `origin/main`; `git merge --no-ff` of the ref. A
   conflict stops it and leaves the worktree for the lead. Every git command on the candidate runs with
   `core.hooksPath=/dev/null` and `core.fsmonitor=false`.
2. A candidate that touches the gate is refused unless `--accept-gate-change`; then main's gate runs first and the
   candidate's second, and both must pass. The gate is `scripts/merge-gate*`, `scripts/lead-integrate.sh`,
   `scripts/install-hooks.sh`, `.githooks/`, the Makefile's `install-hooks` target, `harness.yaml` (a change of its
   `paths` or `documents`, which decide where the harness reads and writes, is named separately), the workflows the
   gate does not run (`deploy.yml`, `harness-wiki-publish.yml`, `publish-ci-base.yml`), **an added workflow, and a
   changed `on:` or `runs-on:` in any workflow** (each named, e.g. `validate.yml(runs-on)`), a change of
   `.gitleaksignore` or `.gitleaks.toml`, and an inline `gitleaks:allow` the candidate adds (named per file and
   stamped as `gitleaks_allow=`). Everything derived from the candidate (paths, keys, step names) passes through the
   control-character filter before it reaches the terminal or the stamp. Workflow files Forgejo would read but the
   gate cannot check are refused outright, flag or not: Forgejo 17.0.1 runs every `*.yml` found **recursively** in the
   first existing of `.forgejo/workflows`, `.gitea/workflows`, `.github/workflows`
   ([reference](../reference/external/forgejo-17-0-1-which-workflow-files-actions-reads.md)), so under those prefixes
   only top-level regular (100644) files of `.forgejo/workflows` may exist (checked on the commit's `git ls-tree -r`,
   not on extracted files). While `origin/main` has
   no gate yet (the integration that introduces it), the flag is required before any file of the candidate is parsed;
   with it, the candidate's parser and gate run with a warning and the stamp records `gate=bootstrap`.
3. Main's parser derives the plan from the candidate's workflows and compares it with main's: a removed run step is
   refused without `--accept-removed-steps`; a step with another body (`CHANGED RUN STEP`) or in another order
   (`MOVED RUN STEP`), and a step only the candidate runs (`ADDED RUN STEP`), is printed with `!!!` and recorded in
   the stamp (`changed_step=`, `moved_step=`, `removed_step=`, `added_step=`). The parser reads every YAML file of
   the candidate strictly: aliases (and so alias bombs), duplicate keys, and keys YAML 1.1 reads as booleans (`true:`,
   `yes:`; only a bare `on:` is taken as `on`, never together with a quoted `"on"`) are refused, because Forgejo's
   YAML 1.2 reader would see them differently. The plan (`plan.tsv` and one script per step) is written into the code copy: main's
   `merge-gate.sh`, `merge-gate-steps.py`, `tools/agent-harness` and `.gitleaksignore`, from `origin/main`, in
   `/srv/merge-gate/code.*`, lead-owned, group `claude-gate`, **read-only** (directories 2550, files 0440; `stat` and
   `find` check every entry right before each run and refuse a link). The gate reads the plan once, before any step,
   and refuses a plan for another sha or one it can write.
4. The merge commit is pushed to `/srv/merge-gate/candidates.git` and checked in **two transient system units** as
   **`claude-gate`**: first the **trusted checks** (`MERGE_GATE_MODE=checks`: a fetch of exactly that commit into a
   fresh bare repository, no checkout, and the verified gitleaks over its whole history with main's
   `.gitleaksignore`; no file of the candidate configures the scanner and nothing of it runs; the result line is
   `CHECKS-PASS`), then the **steps** (`MERGE_GATE_MODE=steps`). Each unit:

   ```text
   sudo -n systemd-run --wait --pipe --collect --quiet --expand-environment=no --unit=merge-gate-<sha>-<label>-<mode>-...
     -p User=claude-gate -p Group=claude-gate
     -p PrivateTmp=yes -p PrivateDevices=yes -p NoNewPrivileges=yes -p RestrictSUIDSGID=yes -p RemoveIPC=yes
     -p ProtectSystem=strict -p ProtectHome=yes -p ProtectProc=invisible -p ProcSubset=pid
     -p InaccessiblePaths=-/run/dbus -p InaccessiblePaths=-/run/cups ...      (GATE_NETWORK["inaccessible"])
     checks: -p PrivateNetwork=yes -p RestrictAddressFamilies=AF_UNIX
     steps:  -p "IPAddressDeny=localhost link-local multicast 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 fc00::/7"
             -p "IPAddressAllow=127.0.0.53/32 <addresses of git.doku-lab.net>"
             -p "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK"
     -p ReadWritePaths=/srv/merge-gate/runs/run.<sha>.<label>.<mode>.<time>.<pid>
     -p KillMode=control-group -p RuntimeMaxSec=2h -p MemoryMax=8G -p TasksMax=4096 -p UMask=0077
     -p WorkingDirectory=<run> -p Environment=PATH=/usr/bin:/bin -p Environment=HOME=<run>/home ...
     -p Environment=MERGE_GATE_...=... /bin/bash --noprofile --norc <code>/merge-gate.sh <candidates.git> <sha>
     </dev/null
   ```

   The unit's environment is exactly that list; nothing of the lead's session reaches it, not even stdin. Only its
   run directory (0700, the gate's) is writable; it cannot create setuid or setgid files, `/tmp` and `/dev` are
   private, other processes are invisible, the D-Bus socket directory is inaccessible (`-`: no error where it does not
   exist), IPC objects go with it, and the whole cgroup is killed when it ends. The Docker socket is not needed:
   `docker compose config` works without the daemon. Before and after each unit, the gate is refused while a process
   of `claude-gate` runs or a file of `claude-gate` exists outside `/srv/merge-gate/runs` (`find / /tmp /var/tmp
   /dev/shm /run -xdev -user claude-gate`). **No run can read an earlier one**: each run directory is removed right
   after its unit, whatever the result (a leftover of an interrupted run is removed before the next); the output is
   kept in the lead's log `.local/merge-gate/integrate.<time>.log` (the last 200 lines of a failing step's output).
   An interrupted integration stops its unit (`sudo -n systemctl stop`) and removes its run directory. `gate/<sha>`
   refs of failed candidates are removed 14 days after the time the lead recorded them (`gate-refs.tsv`).
   **Everything the units print** is stripped of control characters (`LC_ALL=C tr -d '\000-\010\013-\037\177'`)
   before it reaches the terminal, the log or the stamp; the lead parses only the gate's own result lines
   (`CHECKS-PASS`, `PASS`, `MAPS-STALE`, `maps-patch |`) and treats the rest as data. Lines are folded at 8 KiB and
   nothing past 64 MiB (`MERGE_GATE_OUTPUT_MAX_MIB`) is kept or shown: a marker says where it was cut, and a result
   line past it does not count, so a flood fails the gate.

   **Network.** The checks unit has none (`PrivateNetwork=yes`: its own namespace, so neither the workstation's
   loopback listeners nor its abstract Unix sockets exist for it). The steps need the network (PyPI, the Terraform and
   OpenTofu registries, GitHub releases, and `git.doku-lab.net` for the DokuLab package index and the `doku.infra`
   release asset); the kernel refuses them loopback (the lead session's local tools on random ports, CUPS), the
   private and carrier-grade ranges, link-local and multicast, except the resolver stub `127.0.0.53` and the
   addresses `git.doku-lab.net` resolves to when the lead starts the unit (`GATE_NETWORK` in main's
   `merge-gate-steps.py`, resolved by `lead-integrate.sh`, never named by the candidate; a name that does not resolve
   stops the integration). **What stays reachable from the steps:** the public internet, the resolver stub, those
   Forgejo addresses, and Unix sockets: AF_UNIX cannot be dropped because `terraform validate` and `tofu validate`
   talk to their provider plugins over Unix sockets in `$TMPDIR` (go-plugin; traced on the workstation with
   `strace`, Ansible needed only AF_NETLINK). So path sockets the account may open stay reachable unless listed in
   `GATE_NETWORK["inaccessible"]` (D-Bus, CUPS, Docker, containerd, snapd, Avahi, xrdp, `/run/user`; `/tmp/.X11-unix`
   is hidden by `PrivateTmp`), and so do **abstract** Unix sockets in the host's network namespace, such as the X
   server's (`@/tmp/.X11-unix/X10` for xrdp), which only a private network namespace hides; the X server still asks for
   its authorization cookie, which the gate cannot read. Closing that too means `PrivateNetwork=yes` for the steps
   and a trusted pre-fetch phase for everything they download (Python packages, collections, providers): a larger
   change, left to the operator's decision.
5. The gate's own step after "Rebuild controller environment" runs main's `harness docs index` and the candidate's
   `make docs-maps`. Stale generated docs end it with exit 3 and a patch (`.local/merge-gate/<sha>.maps.patch`),
   generated from a repository of the gate's own (not the checkout's `.git`, whose config the steps can write) with
   `diff.external=`, `--no-ext-diff`, `--no-textconv` and no global or system config. The lead checks it with main's
   parser before `git apply`: only modifications of existing 100644 files that main's harness writes or main's
   `docs-maps.py` pages name, and new 100644 files under exactly the harness's generated names; any deletion, rename,
   copy, mode change, link (`120000`), binary or unparsable header is refused. `git apply`'s own reading must agree:
   the paths of `git apply --numstat -z` equal the checked set, and `git apply --summary` shows nothing but `create
   mode 100644` for those names (a traditional `---`/`+++` patch smuggled in after a hunk is refused here). After the
   apply, `git status --porcelain --ignored` may show nothing else. The diffstat is printed and recorded in the
   stamp; the patch is committed into the merge and the candidate gated again.
6. Only on CHECKS-PASS and PASS (lines naming that sha and tree; PASS also the base and `plan=lead`; both with
   `tools=verified`): the stamp `.local/merge-gate/<sha>.ok` (sha, tree, both summary lines, gate changes, changed,
   moved and removed CI steps, the generated-docs diffstat), a fast-forward of `main`, and `git push origin main`
   (with `--no-push` the push is left to the lead; the stamp still covers it).

**The gate** (`scripts/merge-gate.sh <git-dir> <ref>`) checks out the exact commit with its full history in a fresh
directory, prints its sha and tree, verifies its tools, and runs **every** `run:` step of `validate.yml` and then of
`harness-docs-validate.yml`, in order, plus the generated-docs step. Run by hand (`scripts/merge-gate.sh . HEAD`,
`MERGE_GATE_MODE=local`) it derives the plan with the parser beside it (`plan=own`) and, with `MERGE_GATE_BASE`,
compares it with the base's. The parser refuses step conditions, expressions, unknown actions, workflow `defaults:`,
a plan in which nothing ran, and `ran + skipped != total` (the counts are workflow steps; the gate's own step is not
among them). Every other workflow is listed in `NOT_GATED` with the triggers it may have (`workflow_dispatch` only;
the wiki publication's exact `on:` by sha256); **an unlisted workflow may only have `workflow_dispatch`**: `push`,
`schedule`, `workflow_run`, `create`, `release`, `issue_comment`, `pull_request_target` or any other trigger is
refused. The only steps it does not run set up the CI machine; each is listed in `SKIPS` keyed on its name and the
sha256 of its text (`run`/`uses`, `env`, `with`), so an edited install step is refused until the trusted table is
reviewed. `python3` is the distribution's, as in CI; the controller step gets the pinned 3.14 by name. A failing step
ends the gate:

```text
merge-gate: FAIL step 5/8 validate.yml: breaks on purpose (exit 3, 0s)
merge-gate: --- last 40 lines of its output ---
  | context-line
  | boom-on-stderr
merge-gate: --- end of output; full log: <work>/logs/005.log ---
merge-gate: candidate <sha> tree <tree> NOT validated; work directory kept: <work>
```

**The gate's environment** (`ansible/roles/agent_worker`, `tasks/merge_gate.yml`): the system account `claude-gate`
(own group only, not in `agent-work`, no sudo, password locked, no login shell, no cron or at job; where
`/etc/at.allow` exists, at ignores `at.deny` and allows only the users listed there, and `claude-gate` is never
listed); its home `/var/lib/claude-gate` is root-owned and read-only to it. The lead starts the units with its own
operator sudo right; the role grants no sudo right and proves, with the same unit properties (including its own
0700 run directory as `ReadWritePaths` and `WorkingDirectory`, removed afterwards), that the lead can start one as
`claude-gate`. Tools come from `/opt/merge-gate-tools` (root-owned), downloaded with the CI pins (gitleaks 8.30.1,
Compose 2.39.4 standalone, terraform 1.16.1, tofu 1.13.9, kubectl 1.35.8, Python 3.14.0) and reinstalled when a pin
changes (a version marker per tool); before anything else each unit checks every archive against its sha256 and
every installed file against the archive's content (`TOOLS` in the parser; `tests/merge-gate.py` keeps it, the role
and `validate.yml` in step). Main's harness must import under the gate's `/usr/bin/python3` (with PyYAML): the lead
imports every `harness.*` module before gating (verified on the workstation's python3 for the current harness: 29
modules). The role proves the network rules where they apply: a unit with the steps' properties must get EPERM
(the cgroup filter), not merely no answer, for loopback and the private ranges, and no AF_PACKET socket. The gate's
own git uses no system or global config and names `safe.directory` for exactly
`candidates.git` (git 2.53 lets another account fetch from a repository it does not own, but refuses commands run
inside one: "dubious ownership"; the exact path on the command line allows both, nothing else). `/srv/agent-work` is 3770
(sticky): a worker cannot rename or replace what the lead owns there. The bare repository for verifying a worker's
result moves from `/srv/agent-work/.lead.git` to `/srv/agent-review/` (lead-owned, group `agent-work`, 2750): workers
read it, only the lead writes it.

Apply the role on the workstation, check mode first, then for real, then probe:

```bash
make agent-worker-configure AGENT_WORKER_CONFIGURE_APPROVED=yes AGENT_WORKER_ARGS=--check   # diff only
make agent-worker-configure AGENT_WORKER_CONFIGURE_APPROVED=yes
make agent-worker-probe
id claude-gate                                                 # one group, claude-gate
git init -q --bare --shared=0640 /srv/agent-review/lead.git   # then re-point worker verification there
```

Check mode runs through on a machine without any of it: it reports the account, directories and downloads, prints
"would install" per tool, and skips what needs the group, the downloads or the account (the gate's home and tree,
adding the lead to the group, unpacking, the group and sudo assertions, the unit proof), also where
`/srv/merge-gate` already exists without the group. Log in again afterwards: `lead-integrate.sh` refuses to run
until the lead's session is in group `claude-gate`. The role removes the previous design's
`/var/lib/claude-gate/runs`.

**The hook.** `make install-hooks` installs a 0755 copy of `origin/main:.githooks/pre-push` into the checkout's
hooks directory (re-run it after a reviewed change of the hook reaches `origin/main`); it coexists with
`harness hooks install`. It refuses a push that updates or deletes `refs/heads/main` unless the pushed sha has a
stamp whose `tree=` equals the commit's tree, also from a worktree. `MERGE_GATE_BYPASS='<reason>' git push ...`
overrides it for an emergency only: the push is printed as bypassed and logged with the reason in
`.local/merge-gate/bypass.log`; record the reason in the task and gate that commit afterwards. The hook is
**advisory**: `git push --no-verify` or a force push from any other clone skips it. The backstop is Forgejo branch
protection on `main`.

**Worker clones.** A clone's `.git/config` is the worker's to write, so **the lead's git never reads a clone** once
the worker can write it, and the lead's git does not trust them: no `safe.directory` for the work area in
`/etc/gitconfig` (the role removes the earlier one); `claude-worker` trusts the clones in its own `~/.gitconfig`, and
the gate names only `candidates.git` on its command lines. **Running git interactively as the lead inside a worker
clone is unsafe** (its config, hooks and attributes can run programs as the lead); `agent-worker.sh` never does, and
neither should the lead: review through `agent-worker.sh fetch` and the lead's own repository.
`agent-worker.sh prepare` creates the clone directory with `mkdir -m 0700` (atomic: an entry or a symbolic link a
worker put there first is refused, never cloned into), clones under `umask 077` and finishes every lead-side git
call before it shares the clone with the group. `agent-worker.sh fetch` has the worker bundle its branch (`sudo -u
claude-worker git -c core.fsmonitor=false bundle create - <branch> --not <lead HEAD>`, stdout only; the whole branch
when the clone does not know that base) into a file of the lead's; the lead refuses anything that is not a valid
bundle (`# v2`/`# v3 git bundle` header, `git bundle verify`), refuses a bundle larger than 512 MiB
(`AGENT_WORKER_BUNDLE_MAX_MIB`; the worker's stream is cut there) and fetches from that file with
`transfer.fsckObjects=true` (a malformed object is refused). `agent-worker.sh configs`
(also part of the probe) reports a clone whose config sets an option that runs a program (`core.fsmonitor`,
`core.hooksPath`, `core.sshCommand`, `core.pager`, `core.editor`, `core.askPass`, `uploadpack.*`, `include.*`,
`includeIf.*`, `filter.*`, `diff.*.command`, `credential.*` and the like), a config that does not parse, and a `.git`
that is a file or a link.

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
