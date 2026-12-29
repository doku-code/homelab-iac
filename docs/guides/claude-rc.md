---
title: Agent conversations that come back by themselves
description: 'claude-rc@<project>: an agent conversation that comes back by itself after a crash or a reboot; project file, recovery, readiness, limits, alerts, hand-over from a session started by hand'
published: true
tags:
- guide
- current
- agents
- orchestration
- remote-control
- systemd
editor: markdown
date: '2026-12-29T00:00:00.000Z'
dateCreated: '2026-12-21T00:00:00.000Z'
---

# Agent conversations that come back by themselves

> **ID:** GUIDE-claude-rc · **Type:** guide · **Status:** current · **Updated:** 2026-12-29 · **Source:** Homelab/homelab-iac · commit [db269d67fad7](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/db269d67fad788244a9171edb7199c1464ca4a63/docs/guides/claude-rc.md) · `docs/guides/claude-rc.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/claude-rc.md)
>
> **Related:** [agent-compute-01: the headless orchestration VM](/docs/guides/agent-compute) · [Engineering orchestration](/docs/guides/engineering-orchestration) · [Alerts: what fires, what to read first](/docs/guides/alerts) · [Zed remote development and Claude Code Remote Control: what a headless server needs](/docs/reference/external/zed-remote-development-and-claude-code-remote-control)

`claude-rc@<project>` is a systemd user unit that keeps one Claude Code conversation of one checkout reachable by Remote
Control (#697, #1065). It replaces the tmux starter `lead-session` (#642). No terminal is needed.

## Daily use

| To | Command (as the account that owns the checkout) |
|---|---|
| See every conversation and whether it is usable | `make claude-rc-status`, or `.venv/bin/python scripts/claude_rc.py check` |
| Read what happened | `journalctl --user -u claude-rc@<project>`; for one started by hand, its last screen: `~/.config/claude-rc/state/<project>.last-screen` |
| Restart one (its running command is ended) | `systemctl --user restart claude-rc@<project>` |
| Stop one until told otherwise | `systemctl --user disable --now claude-rc@<project>` |
| Take one over in a terminal | stop the unit, then `claude --resume` in the checkout; when that ends, start the unit |
| Say that the conversation now running is the project's | `.venv/bin/python scripts/claude_rc.py adopt <project>` |

Running, signed in and connected are three different things. `check` says each, every minute; a service that is
"active" proves only the first.

## Add a project

1. Run `claude` once in the checkout and accept the trust question.
2. Copy `services/claude-rc/example.env.example` to `~/.config/claude-rc/<project>.env` (mode 0600) and adjust it. The
   file explains its keys. The checkout must belong to the account and be writable by no other.
3. `make claude-rc-install PROJECT=<project> CLAUDE_RC_APPROVED=yes`, from the main checkout. It installs, starts nothing.
4. `systemctl --user enable --now claude-rc@<project>` (it starts the minute check too).

A project hosted here that is not part of this program keeps its file on the machine, never in this repository.

## What a start does

1. It waits while a conversation already runs in the checkout, however it was started (a terminal, tmux, a server), while
   Claude's service does not answer, and while the account is signed out. Two never run at once. When a conversation
   started by hand ends, the unit brings it back within half a minute.
2. It brings back the recorded conversation: one that a Remote Control server held with `claude remote-control
   --session-id …`; one started by hand, which a server cannot take, with `claude --resume … --remote-control …` in a
   terminal of its own. The link stays the same.
3. After two starts within ten minutes that never got connected it tries the other way, twice, then starts a new conversation,
   so that somebody answers. The old one is kept (below) and `RemoteControlConversationLost` fires.

No prompt is sent and no command is repeated: a command that ran during a crash is not run again. Tell the agent to
check its last step. The record is made by `check`, from Claude Code's own files, in `~/.config/claude-rc/state/`.

### A lost conversation

Its id is under `lost` in `~/.config/claude-rc/state/<project>.json`; its text is in `~/.claude/projects/`. Stop the unit,
run `claude --resume` in the checkout, choose it, type `/remote-control`, then `claude_rc.py adopt <project>` in another
terminal. Leave that terminal and the unit takes over.

## Memory

On 2026-12-29 at 08:52 the machine ran out of memory while test runners started one worker for each of its 16 CPUs. The
kernel ended the account's systemd manager, and every session with it; nothing started it again until the next login.
systemd marks that manager as a better victim (`oom_score_adj` 100) than the programs that use the memory (0). Now:

- `RC_MEMORY_MAX` ends the greedy command, not the conversation (`OOMPolicy=continue`); `RC_CPUS` lowers the number of test
  workers. When Claude itself is the largest process it is the one ended, and the unit brings the conversation back; all conversations together keep below 80 % of the memory (`claude-rc.slice`).
- The account's manager is the last to be ended, and is started again (`agent_compute`, `tasks/sessions.yml`). This is in
  force from the first reboot after it was installed.

Never set a limit below what a unit uses at that moment: the kernel ends one of its processes at once.

## When something is wrong

| Alert | Meaning | First step |
|---|---|---|
| `RemoteControlNotReady` | for 10 minutes: no process, signed out, or not connected (`check` says which) | signed out: `claude auth login` as that account; otherwise the journal, then a restart |
| `RemoteControlCheckSilent` | nothing checked for 20 minutes: the account's services or the machine are down | `systemctl status user@1000`, `loginctl show-user ubuntu -p Linger` |
| `RemoteControlServerFailed` | five failed starts in ten minutes: systemd gave up | the journal, then `systemctl --user reset-failed claude-rc@<project>` and start |
| `RemoteControlConversationLost` | a new conversation was started | "A lost conversation" above |

Restarts wait 10, 20, 40, 80, then 160 seconds. A network cut needs none: Claude Code reconnects.

## Boundaries

- A unit has every right of its account (keys, secret store, sudo). It serves only checkouts that account owns; the
  files Claude Code leaves are read as data, and only values of the expected shape reach a command.
- Only the claude.ai sign-in is used: every `ANTHROPIC_*` variable and cloud-provider switch is removed.
- A stop ends every process of the conversation: SIGTERM, ten minutes for what must finish (OpenTofu writing its
  state), then SIGKILL.
- Metrics carry the project's name, never text of a conversation.

## Rollback

`systemctl --user disable --now claude-rc@<project>`, then `claude --resume` in a terminal or tmux. The former starter is
still there (`make lead-session-install`), but it cannot bring back a conversation older than four hours.
