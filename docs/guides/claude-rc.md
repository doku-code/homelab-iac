---
title: Remote Control servers under systemd
description: 'claude-rc@<project>: a Remote Control server under systemd; project file, one lead per directory, restart, failure alert, validation runbook, transition from tmux'
published: true
tags:
- guide
- draft
- agents
- orchestration
- remote-control
- systemd
editor: markdown
date: '2026-12-23T00:00:00.000Z'
dateCreated: '2026-12-21T00:00:00.000Z'
---

# Remote Control servers under systemd

> **ID:** GUIDE-claude-rc · **Type:** guide · **Status:** draft · **Updated:** 2026-12-23 · **Source:** Homelab/homelab-iac · commit [f9a31ecc16e9](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f9a31ecc16e9740fec898c49e8c8e70786a558e1/docs/guides/claude-rc.md) · `docs/guides/claude-rc.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/claude-rc.md)
>
> **Related:** [agent-compute-01: the headless orchestration VM](/docs/guides/agent-compute) · [Engineering orchestration](/docs/guides/engineering-orchestration) · [Alerts: what fires, what to read first](/docs/guides/alerts) · [Zed remote development and Claude Code Remote Control: what a headless server needs](/docs/reference/external/zed-remote-development-and-claude-code-remote-control)

Work package #697, from the experiment and proposal on #691, which the operator approved on 2026-12-20. A Claude Code
Remote Control server (`claude remote-control`) runs as an instance of one template user unit, `claude-rc@<project>`,
supervised by systemd itself: no tmux, an automatic restart with backoff, and the journal as its log.

**State (2026-12-23):** the unit, its checks and the install target are in the repository and pass their offline
tests (`make claude-rc-check`). The review of 2026-12-22 is addressed: a waiting start, one project per directory,
only the account's own directories, at most 4 conversations, and install from the main checkout only. Nothing is installed, enabled or started. The lead still runs on the tmux path
([the orchestrator's session](/docs/guides/agent-compute#the-orchestrators-session-after-a-reboot-642)). The
[validation](#validation-runbook-for-the-lead) has not been run, and every behaviour below marked "to observe" is
not verified.

## What is where

| Piece | Path |
|---|---|
| Template unit | `services/claude-rc/claude-rc@.service` → `~/.config/systemd/user/` |
| Failure unit (started by `OnFailure=` only) | `services/claude-rc/claude-rc-failed@.service` → `~/.config/systemd/user/` |
| The lead's project file | `services/claude-rc/homelab.env` → `~/.config/claude-rc/homelab.env` (the checkout written in) |
| Another instance of the same account (the validation one) | `services/claude-rc/example.env.example`, copied by hand to `~/.config/claude-rc/<project>.env` |
| Launcher and checks | `scripts/claude_rc.py` (`run`, `status`, `report`, `install-check`, `lead-session-check`) |
| Tests | `tests/claude-rc.py`; the tmux side in `tests/lead-session.py`; the alert in `tests/observability.py` |

A project file has one `KEY=value` per line. It has no quoting and holds no secret; keep it at mode 0600, which is
how the install writes it.

| Key | Values |
|---|---|
| `RC_DIRECTORY` | the project's checkout: an absolute path to an existing directory that the installing account owns (resolved, links followed) |
| `RC_SPAWN` | `same-dir`, `worktree` (each new conversation gets its own git worktree), `session` (one conversation, then the server exits) |
| `RC_CAPACITY` | 1 to 4 conversations at once (the program's limit of executing agents); not passed in session mode |
| `RC_PERMISSION_MODE` | `acceptEdits`, `auto`, `default`, `dontAsk`, `plan`. `bypassPermissions` is refused on a server nobody watches |
| `RC_NAME` | the conversation's name in the app: letters, digits, spaces and `._()-`, at most 64 characters |

An unknown, repeated or missing key is refused, and so is a malformed value. The install refuses a second file that
names the same directory. At start, a second server for that directory waits on the first one's lock.

### Which account a unit belongs to

An instance is a user unit of the account that ran `make claude-rc-install`. Its server, and every conversation it
spawns, run with **all of that account's privileges**: its keys, its secret store session, its sudo rights, and the
OpenTofu state on the host. For the lead, that account is the workstation's operator account (`ubuntu`), which runs
the infrastructure applies. Therefore:

- A project file may name only a directory that the account owns. An `RC_DIRECTORY` with another owner is refused,
  so a file cannot point the lead's privileges at a worker's clone or at another account's checkout.
- That directory must not be writable by another account either: world-writable is refused, and so is
  group-writable unless the group is the owner's private one with no other member (Ubuntu's umask 002 makes a
  checkout group-writable that way). Otherwise another account could place hooks or a `CLAUDE.md` there, and the
  server would act on them with these privileges. The worker area's clones (group `agent-work`) are refused this way.
- This repository installs two instances: the lead (`homelab`) and the validation instance. Both are in the
  operator account's own checkout and worktree. The operator account's units do not serve a project of another
  account; that account would install its own unit, from its own checkout, with its own file.

## How it works

- **The command.** `scripts/claude_rc.py run <project>` reads the file, checks it, and then replaces itself with
  `claude remote-control --spawn S [--capacity N] --permission-mode M --name NAME` in the directory. It runs through
  a login shell (`bash -lc`), so the shared tools are on PATH and `~/.profile` sets `CLAUDE_CODE_TMPDIR`
  ([why](/docs/guides/agent-compute#the-orchestrators-session-after-a-reboot-642)).
- **Sign-in.** Only the account's claude.ai login is used. The unit unsets the common `ANTHROPIC_*` variables, and
  the launcher removes every `ANTHROPIC_*` variable and the cloud-provider switches (`CLAUDE_CODE_USE_BEDROCK`,
  `_VERTEX`, `_FOUNDRY`) after the login shell, so a profile cannot add them back.
- **Model.** `claude remote-control` has no model option. The sessions take the account's configured model (to
  observe in validation, step 6).
- **One lead per directory.** These rules keep two leads from running in the same directory:
  - **The tmux path.** `run` refuses (exit 3, not retried) when the tmux session `lead` runs in the directory, or
    when that session's directory cannot be read. The operator chose that path, and retrying changes nothing.
  - **A running session.** A session of the account may have a live process in the directory: the dispatcher's
    background lead, a conversation still ending, or a terminal session. Then `run` waits:
    - It checks every 30 s, for up to 30 minutes, and starts as soon as the directory is free.
    - After 30 minutes it exits 4, which systemd retries with its backoff.
    - At that exit it also pushes the failure metric. Attempts 30 minutes apart never reach the start limit, so
      without this push a lead kept out for good would raise no alert.
  - **What counts as a session.** The check uses the dispatcher's reading:
    - any kind of session counts, and paths are compared resolved;
    - a row without a directory counts, and so does a pid that cannot be read;
    - a row without a pid does not count, whatever its state: only a session with a process carries a pid. So the
      rows left by a crash or a reboot, the previous server's included, do not count.
  - **Two servers.** Before the exec, `run` takes the directory's lock (`scripts/local_state.py`'s lock, under
    `~/.config/claude-rc/locks/`), made inheritable. The server keeps it, so a second instance naming the same
    directory waits, as above. The lock ends with the server and its children.
  - **Other direction.** `scripts/lead-session.py` (the tmux path) starts nothing while an instance whose file
    names its checkout is active, starting or waiting to restart. When there is no project file at all (today's
    state), it asks systemctl nothing and starts the lead as before #697.
  - **The dispatcher's wake.** While an instance serves the checkout, the dispatcher neither starts nor resumes a
    background lead. "Serves" means active, starting or waiting to restart; a systemctl that cannot be asked counts
    too. The events wait for the Remote Control conversation's own `make openproject-wait`, as they do for an
    interactive lead. The dispatcher's line gives the reason: the unit that serves, or why systemctl could not be
    asked.
  - **Install.**
    - `make claude-rc-install` runs only from the main checkout: not from a worktree, and not from a copy outside
      git, because the units point at the checkout they are installed from.
    - It is refused while `lead-session.service` is enabled for the same directory, and while another project's
      file names that directory.
    - `make lead-session-install` is refused while an instance for its checkout is enabled.
  - **Boot.** The unit is ordered `After=lead-session.service` (ordering only), so when both are queued at boot the
    tmux starter finishes first and the instance's check sees it.
- **Sessions that cannot be read.** The launcher exits 1, and systemd retries.
- **Restart.** `Restart=on-failure` waits 10 s, 20 s, 40 s and 80 s, then 160 s (`RestartSteps=4`,
  `RestartMaxDelaySec=160`). After five starts within ten minutes the unit stays failed (start-limit-hit).
  `RestartMode=direct` keeps the unit out of the failed state between attempts, so the failure handler runs once,
  when systemd gives up.
  - Not retried: exit 2 (an invalid file, or `claude` not on the login PATH) and exit 3 (the tmux path holds the
    directory).
  - Retried: exit 4 (still busy after the wait) and exit 1 (the sessions could not be read).
  - A clean stop (`systemctl --user stop`) is not a failure.
- **Stop.** `KillMode=control-group`: the server and every session it spawned end together, their tool commands
  included.
  - A stop sends SIGTERM to all of them, then SIGKILL after `TimeoutStopSec=10min`. A command that ends cleanly on
    SIGTERM has that time: OpenTofu releasing its lock and writing its state, Ansible ending its task.
  - **A crash gives no such time.** When the server is killed (OOM, `kill -9`), the unit's processes are killed
    too, and a command in flight stops wherever it was. For the lead, this includes infrastructure applies whose
    state exists only on this host: a crash mid-apply can leave a held state lock, and resources the state does not
    record.
  - After any unexpected restart, check for that by hand: read `journalctl --user -u claude-rc@homelab`, then
    `tofu force-unlock` if needed, and run a plan.
  - The tmux path is exposed in the same way to a crash of its session.
- **Trust.** A directory never opened with `claude` is refused by Claude Code ("Workspace not trusted"), and the unit
  then fails after its restarts. Run `claude` there once by hand first. A worktree of a trusted repository was
  accepted in #691.

### Failure report

The alerting that already exists does not see user units. The node exporter's systemd collector reads the system
manager only, and the orchestration host's journal pipeline (Alloy) drops entries of user units
(`ansible/roles/alloy_agent/defaults/main.yml`). This unit therefore uses the job-metrics push that the host's
timers already use (`scripts/job_metrics.py`, VictoriaMetrics, vmalert's group `automation`, Alertmanager):

- `claude-rc-failed@<project>` (from `OnFailure=`) pushes `homelab_remote_control_failed{project, instance}` = 1.
  `instance` is the host's short name.
- Each start that passes the checks pushes 0 before the exec. A failed push never stops a start.
  `JOB_METRICS_URL=off` disables both.
- **RemoteControlServerFailed** fires one minute after a 1. It stays until the next successful start, for at most
  seven days: after seven days the 1 is no longer seen, and the alert resolves even though the server may still be
  down. When it resolves without a start, look at `make claude-rc-status`.
- A refused start (exit 2 or 3) is reported too, and so is a start that gave up after its wait: in both cases the
  project has no server of its own.
- A failed push (VictoriaMetrics unreachable) makes `claude-rc-failed@` exit 1. It is then retried every minute,
  with no start limit, until the push lands. Each attempt first checks that the server is still failed
  (`ExecCondition=` with `systemctl --user is-failed`). Once the server runs again, the retries end without pushing,
  so a late 1 never follows the server's recovery.

### Interrupted execution

The unit never sends anything to a conversation. The command has no prompt, no `--continue`, no `--session-id` and no
`--print` (the test checks this). Reconnecting is Claude Code's own doing: in #691 the same conversation came back
after a `kill -9` without `--continue`. What a reconnected conversation does with a turn that was cut off mid tool
call is **not verified**. The lead's validation records it in step 3, and this section is to be completed from that
record.

## Install and operate

- **Install** (writes only the account's own files; installed, not enabled, not started):
  `make claude-rc-install PROJECT=<project> CLAUDE_RC_APPROVED=yes`. For `homelab` the file comes from the repository
  with the checkout written in. For any other project, copy `services/claude-rc/example.env.example` to
  `~/.config/claude-rc/<project>.env` and adjust it first; the install then checks it and leaves it as it is.
- **Status** (read-only): `make claude-rc-status [PROJECT=<project>]` shows, for each project, its settings, the
  unit's state and restart count, and whether a start would run or be refused.
- **Start, at boot, stop** (the operator's steps):
  - start now and at boot: `systemctl --user enable --now claude-rc@<project>`;
  - stop and remove from boot: `systemctl --user disable --now claude-rc@<project>`;
  - log: `journalctl --user -u claude-rc@<project>`;
  - after it stayed failed: `systemctl --user reset-failed claude-rc@<project>`, then `start`.
- **Where to install from:** the main checkout (`~/repos/homelab-iac`). The install refuses to run from a worktree.
- **Remove**: `systemctl --user disable --now claude-rc@<project>`, then delete `~/.config/claude-rc/<project>.env`.
  Then run `.venv/bin/python scripts/claude_rc.py report <project> cleared`, so no failure stays on the board.
  Remove the two unit files only when no project is left.

## Validation runbook for the lead

All steps run on one disposable instance, `rc-validation`, in a worktree of this repository. The lead's own tmux
session and other projects' sessions are not touched. Record each result (what was seen, date) on the work package,
and copy what the transition depends on into this guide.

0. **Set up.** Create the worktree with `git -C ~/repos/homelab-iac worktree add --detach
   ~/repos/homelab-iac-rc-validation main`. Then write `~/.config/claude-rc/rc-validation.env` with
   `RC_DIRECTORY` set to that worktree, `RC_SPAWN=same-dir`, `RC_CAPACITY=1`, `RC_PERMISSION_MODE=auto` and
   `RC_NAME=RC validation`. Run `make claude-rc-install PROJECT=rc-validation CLAUDE_RC_APPROVED=yes` from the
   checkout, and expect `make claude-rc-status PROJECT=rc-validation` to say "a start would run".
1. **Template expansion.** Run `systemctl --user start claude-rc@rc-validation`. Expected:
   - the journal shows the launcher's "starting in <worktree>" line, then "Serving … Connected";
   - `systemctl --user show -p MainPID,ActiveState claude-rc@rc-validation` gives `active`;
   - the server's `/proc/<pid>/environ` has no `ANTHROPIC_` entry;
   - the conversation "RC validation" appears in the app.
2. **Backoff, burst limit, failure report.** Point the file at a new, untrusted directory (`mktemp -d`) and restart
   the unit. Expected:
   - restarts about 10, 20, 40 and 80 s apart (`journalctl --user -u claude-rc@rc-validation -o short-precise`);
   - after the fifth start, `failed` with result `start-limit-hit` in `systemctl --user --failed`;
   - one run of `claude-rc-failed@rc-validation`;
   - RemoteControlServerFailed for `rc-validation` within a few minutes.

   Also record how systemd handles the limit, which the offline review could not see:
   - `systemctl --user show -p Result,NRestarts,ActiveState claude-rc@rc-validation`: expected `start-limit-hit`,
     4 and `failed`;
   - `claude-rc-failed@rc-validation` ran once (`journalctl --user -u claude-rc-failed@rc-validation`);
   - a `systemctl --user start` before `reset-failed` is refused.

   Restore the file, then run `reset-failed` and `start`. Expected: the alert resolves.

   **Failure report retried** (do this before restoring the file above, while the server is still failed: the
   failure unit runs only then).
   1. Write a drop-in for `claude-rc-failed@rc-validation.service` containing `[Service]` and
      `Environment=JOB_METRICS_URL=http://127.0.0.1:9/api/v1/import/prometheus`.
   2. Reload, then run `systemctl --user start claude-rc-failed@rc-validation`. Expected: runs one minute apart in
      its journal.
   3. While it still retries, restore the project file and run `reset-failed` and `start` for the server. Expected:
      the failure unit's next run ends at its condition (`ExecCondition`, "condition failed" in its journal) without
      pushing, and it stops retrying.
   4. Remove the drop-in and reload.
   5. Run `scripts/claude_rc.py report rc-validation cleared`.

   **Waiting for a session.**
   1. Start a background session in the worktree (`claude --bg` there, with a long prompt), then start the unit.
      Expected: one "waiting" line in the journal, the unit `active`, and the server starting within 30 s of the
      session's end. If the session runs past 30 minutes: exit 4, then a restart.
   2. While the server runs, start an instance whose project file names the same worktree. Expected: it waits on the
      lock.
3. **Session list, stop and crash mid tool call.** First, while the server runs, record `claude agents --json --all`:
   which row is the server's conversation, its `kind` (whether it is listed as `interactive`), its `state`, and
   whether it has a `pid`. Then, in the conversation, ask for one command:
   `echo start $(date +%s) >> rc-marker.log; sleep 120; echo end >> rc-marker.log` in the worktree.
   - While it sleeps, run `systemctl --user kill -s KILL claude-rc@rc-validation` (a crash). Expected: a restart after
     10 s, and `rc-marker.log` keeps one `start` line and no `end`.
   - Within those 10 s, record `claude agents --json --all` again: is the server's row still listed, and with which
     `state` and `pid`? The start check counts only rows with a live process. If the row keeps a pid that another
     process now has, the start waits; that has to be known before the transition.
   - Record what the reconnected conversation shows for the cut-off turn: whether it says the tool was interrupted,
     whether it continues on its own, and whether anything is re-sent.
   - Wait five minutes without typing. Expected: still one `start` line.
   - Repeat with `systemctl --user stop` (a clean stop, no restart), then `start`.
   - Write the answer into [Interrupted execution](#interrupted-execution).
4. **`--spawn worktree` and capacity above one.** Set `RC_SPAWN=worktree` and `RC_CAPACITY=2`, restart, and open two
   conversations. Restart again and record which conversations reconnect, and in which directory.
5. **Reconnection after more than four hours.** Stop the unit for at least four hours, then start it. Record whether
   the same conversation comes back without `--continue`. If Claude Code updates itself meanwhile, record that too.
6. **Permission mode and model after reconnect.** In the reconnected conversation (`/status`), record the permission
   mode (expected: `auto`, from the file) and the model.
7. **Network interruption confined to the instance.** First write a drop-in,
   `~/.config/systemd/user/claude-rc@rc-validation.service.d/deny.conf`, containing `[Service]` and
   `IPAddressDeny=any`. Then run `daemon-reload` and restart, wait two minutes, remove the drop-in, reload and
   restart. A user manager may not be able to attach the filter: check the journal for systemd saying the IP
   firewall is not in effect.
   - **If the filter is not in effect:** freeze only this instance instead. Run `systemctl --user kill -s STOP
     claude-rc@rc-validation`, wait two minutes, then send `-s CONT`. Record which method was used.
   - **Record:** whether the server reconnects by itself or exits (and is then restarted), and what the app showed.
8. **Cold boot.** Pending: it needs a reboot of agent-compute-01 at a time the operator chooses (as for #642).
9. **Clean up.**
   - Run `systemctl --user stop claude-rc@rc-validation` and `systemctl --user reset-failed`.
   - Delete the project file and run `scripts/claude_rc.py report rc-validation cleared`.
   - Run `git -C ~/repos/homelab-iac worktree remove ~/repos/homelab-iac-rc-validation`.

## Transition of the lead and rollback (for the operator's review)

Only after the validation and the operator's go. The lead cannot switch itself while it answers: the operator
triggers the switch and watches it from the app, at a moment when no turn is running.

1. **Tmux path off at boot:** `systemctl --user disable lead-session.service`. The running lead is not affected.
   This step comes first because the install is refused while the tmux path is enabled.
2. **Install:** `make claude-rc-install PROJECT=homelab CLAUDE_RC_APPROVED=yes` from `~/repos/homelab-iac`. While the
   tmux lead runs, `make claude-rc-status PROJECT=homelab` says "a start would be refused". That is expected.
3. **Switch:** note the conversation, run `tmux kill-session -t lead`, then
   `systemctl --user enable --now claude-rc@homelab`. Expected: the "Homelab - Orchestrator" conversation reconnects
   within seconds (step 5 of the validation says whether it is the same conversation).
4. **Verify:**
   - the conversation and its history are present;
   - the permission mode is `auto`, and the model is the configured one;
   - memory is present, and `phase` is on PATH;
   - there is one lead in the checkout (`claude agents --json`);
   - the unit is `enabled` and `active`, and RemoteControlServerFailed is quiet.
5. **Later:** after a few days without a failure, remove `lead-session.service`, `scripts/lead-session.py` and their
   tests in a follow-up change.

**Rollback** (until step 5):

1. Run `systemctl --user disable --now claude-rc@homelab`. This also ends its sessions. Then run
   `.venv/bin/python scripts/claude_rc.py report homelab cleared`, so a failure reported before the rollback does not
   stay on the board.
2. Run `systemctl --user start lead-session.service`, and `enable` it again for boot. Its own check passes once the
   instance is inactive. It tries `--continue` first, which reattaches within about four hours.

If no conversation reconnects, the tmux path starts a new one, as it does today.

## Limits

- A trust step by hand for each new directory.
- No model option on the server.
- The interval between restarts may stay long after several crashes over days, since it comes from systemd's restart
  count (to observe).
- A crash ends commands in flight, infrastructure applies included; a stop gives them ten minutes
  ([How it works](#how-it-works), "Stop").
- A failure report lasts seven days at most (the metric's staleness); then the alert resolves on its own.
- A session row whose pid was reused by another process keeps the start waiting (to observe in step 3).
- Units serve only the installing account's own directories.
- The filter in step 7 may not apply in a user unit.
- No cold boot tested yet.
- Workers stay `--bg` sessions started by the launcher. Another project's server is that project's to install, with
  its own file; this repository installs only what `PROJECT=` names.
