---
id: REF-zed-remote-development-and-claude-code-remote-control
title: "Zed remote development and Claude Code Remote Control: what a headless server needs"
summary: "What Zed's SSH remote development and Claude Code's Remote Control need on a headless server (agent-compute-01, #595); official documentation read on 2026-12-15"
type: cli-reference
status: current
importance: 3
technology: Zed remote development (SSH), Claude Code Remote Control
version: "Zed documentation as published 2026-12-15 (minimum Zed v0.159; example stable 0.217.3); Claude Code documentation as published 2026-12-15 (features up to v2.1.3xx named in it)"
source: https://zed.dev/docs/remote-development ; https://code.claude.com/docs/en/remote-control ; https://code.claude.com/docs/en/env-vars
source_authority: official
verified: 2026-12-15
created: 2026-12-15
updated: 2026-12-20
tags: [reference, external, cli, zed, claude-code, remote, agent-compute]
related_tasks: []
related_milestones: []
related_implementations: [ansible/roles/agent_compute/tasks/base.yml, ansible/roles/agent_compute/defaults/main.yml, ansible/vars/agent-layout.yml]
---

<!--
CLI reference: commands, flags and output formats of an external tool the project drives.
Label statements: [verified: source], [observed: project], [inferred], [unverified].
-->

# Zed remote development and Claude Code Remote Control: what a headless server needs

## Purpose

agent-compute-01 (work package #595, [guide](../../guides/agent-compute.md)) is reached from the operator's Mac with
Zed's remote development and with Claude Code's Remote Control, besides plain SSH. This page records what each needs
on the server, so the role installs and allows exactly that. Nothing here was tried on the VM yet: the operator's
verification from the Mac is its own step (a decision work package).

## Zed remote development (SSH)

- **Model** [verified: zed.dev/docs/remote-development]: the UI, language-model calls, Tree-sitter parsing, unsaved
  changes and recent projects stay on the Mac; source code, language servers, tasks and terminals run on the server,
  over SSH. Since Zed v0.157 no traffic goes through Zed's servers. Minimum Zed version v0.159.
- **Server platforms**: Linux x86_64 or arm64 (32-bit not supported; "not every distribution has been tested"),
  macOS 12+, Windows.
- **Server binary**: by default the server downloads `zed-remote-server` from `zed.dev` itself; with
  `"upload_binary_over_ssh": true` in the connection's settings the Mac downloads it and uploads it over SSH (for a
  server with restricted internet access). It lives in `~/.zed_server` on the server, named
  `zed-remote-server-{RELEASE_CHANNEL}-{VERSION}`, and must match the Mac's Zed version exactly.
- **SSH**: the Mac's `ssh` and `~/.ssh/config` are used; one ControlMaster connection per project, multiplexed; host
  key and key-passphrase prompts appear in Zed; key authentication recommended, passwords never stored. Allowed SSH
  options include `-p -l -L -R -i -o -J -w -F`; `-t` and `-T` are refused.
- **Settings** (`ssh_connections` array): `host`, `projects` (`paths`), `port`, `username`, `args`,
  `upload_binary_over_ssh`, `nickname`, `port_forwards` (`local_port`, `remote_port`, optional `local_host`,
  `remote_host`; `-L` underneath).
- **Server-side packages**: none listed. Locally installed extensions are propagated so their language servers run
  on the server [verified]; those that need a runtime (Node, Python) find it on the server's PATH [inferred].
- **Proxy**: the server does not use the Mac's proxy settings; set proxy variables in the server's shell or `"proxy"`
  in the server's Zed settings.
- **Settings files on the server**: `~/.config/zed/settings.json` (server settings); project settings in
  `.zed/settings.json` or `.editorconfig`.
- **Limits**: `zed` cannot open files from the remote terminal; "Zed does not currently handle opening very large
  directories": open a repository, not the home directory. (An earlier reading gave a figure of 100,000 files; the
  page read again on 2026-12-15 gives no figure.)

What this means for agent-compute-01 [inferred]: SSH by key with TCP forwarding allowed (sshd's default), outbound
HTTPS to `zed.dev` from the lead's account (or `upload_binary_over_ssh` on the Mac), `~/.zed_server` writable by the
lead, Node and Python on the PATH of a non-interactive SSH session (the role puts the mise shims there), and projects
opened per repository under `~/repos`.

## Claude Code Remote Control

- **What it is** [verified: code.claude.com/docs/en/remote-control]: a Claude Code session keeps running on the
  machine (files, tools, MCP servers stay there); claude.ai/code or the Claude mobile app is a window into it.
- **Start**: `claude remote-control` (alias `claude rc`) runs a server in the terminal that waits for connections and
  prints a URL (space shows a QR code); `claude --remote-control` (`--rc`) starts an interactive session with Remote
  Control on; `/remote-control` turns it on inside a running session. Server flags include `--name`,
  `--remote-control-session-name-prefix` (default: the host name), `--spawn same-dir|worktree|session`, `--capacity`
  (default 32), `--permission-mode`, `--settings <file>`, `-c/--continue`, `--session-id`.
- **Requirements**: a claude.ai subscription sign-in (Pro, Max, Ultra, Team, Enterprise); API keys are not supported,
  nor `ANTHROPIC_API_KEY`/`ANTHROPIC_AUTH_TOKEN`/`apiKeyHelper` taking precedence, nor a long-lived
  `claude setup-token` / `CLAUDE_CODE_OAUTH_TOKEN` ("requires a full-scope login token"). Not with Bedrock, Vertex,
  Foundry, an `ANTHROPIC_BASE_URL` other than `api.anthropic.com` or a gateway. `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`
  or `CLAUDE_CODE_DISABLE_FEATURE_FLAGS` make it unavailable. Sign in with `claude` then `/login`, or
  `claude auth login`.
- **Workspace trust**: in a directory not trusted yet, `claude remote-control` asks `Trust <directory>? [y/N]`; without
  a terminal on stdin/stdout it exits with "Workspace not trusted". Trust is not saved for the home directory.
- **Network**: outbound HTTPS only; no inbound port is opened. The server registers with the Anthropic API and polls;
  traffic goes through the Anthropic API over TLS. While connected, the transcript is stored on Anthropic's servers.
- **Process lifetime**: the session is a local process; closing the terminal or stopping `claude` takes it offline.
  Resume within about four hours of stopping with `claude remote-control --continue` or `--session-id <id>`. In server
  mode a 403 from the network path makes the server give up after about 10 minutes and exit.
- **Limits**: outside server mode one remote session per interactive process; forwarded permission prompts stay open
  until answered.
- **Trusted Devices** (optional, off by default): requires a verified device to view or steer sessions.

What this means for agent-compute-01 [inferred]: each account that serves Remote Control signs in with the operator's
claude.ai account at the keyboard (over SSH, `claude auth login`); nothing in the environment may set an API key, a
base URL or the nonessential-traffic switch; a server meant to outlive the SSH connection runs inside `tmux` (the role
installs it); the directory is trusted once interactively.

## Claude Code temporary directory

- `CLAUDE_CODE_TMPDIR` [verified: code.claude.com/docs/en/env-vars]: "Override the temp directory used for internal
  temp files. Claude Code appends `/claude-{uid}/` to this path on Unix." Default on Linux: `os.tmpdir()`.
- `CLAUDE_CONFIG_DIR`: the configuration directory (default `~/.claude`): settings, session history, plugins.
- `DISABLE_AUTOUPDATER=1` disables background updates (`claude update` still works).

The layout sets `CLAUDE_CODE_TMPDIR=/srv/agents/scratch/<account>` for each account, so a session's scratch lives at
`/srv/agents/scratch/<account>/claude-<uid>/…` on the VM's disk, not on a `/tmp` tmpfs; the role creates `<account>`
itself, 0700. The directory must be the account's own: besides `claude-<uid>/`, the shell tool writes a file
`claude-<4 hex>-cwd` straight into `CLAUDE_CODE_TMPDIR` [observed 2026-12-20, Claude Code 2.1.347: in a root-owned
shared parent every command ended with "Permission denied" and exit 1].

Session history is filed by directory: `~/.claude/projects/<key>/` with the key the start directory's path, `/` and
`.` written as `-` [observed: project, on mgmt-control-01 and in this worker's own sessions]; `claude --resume` lists
only the current directory's key. Moving a checkout therefore needs its project directory re-keyed (the
[guide's runbook](../../guides/agent-compute.md#session-history)).

## Commands

| Command | What it does |
|---|---|
| `claude auth login` | sign in with a claude.ai account (the option Remote Control needs), usable over SSH |
| `claude remote-control` / `claude rc` | server mode: waits for connections from claude.ai/code or the app, prints the URL |
| `claude --remote-control` / `claude --rc` | an interactive session with Remote Control on |
| `/remote-control` | turn it on, or show its status, inside a running session |
| `claude remote-control --continue` / `--session-id <id>` | bring back a server's session within about four hours |
| Zed: *Open Remote Project* (`ssh_connections` in `settings.json`) | connect over SSH; the server binary goes to `~/.zed_server` |

## Usage example

From the Mac, with an `~/.ssh/config` entry `agent-compute` (`HostName 192.168.0.30`, `User ubuntu`):

```bash
ssh agent-compute
tmux new -A -s rc
cd ~/repos/homelab-iac && claude remote-control --name "homelab-iac"
```

then open the printed URL on claude.ai/code. In Zed, add the host and the project path `/home/ubuntu/repos/homelab-iac`
(not `~`).

## Known limitations

- Zed: `zed` cannot open files from the remote terminal; very large directories are handled badly; the server
  binary must match the Mac's Zed version exactly.
- Remote Control: no API key, long-lived token, gateway or base URL; the process must keep running (tmux); in
  server mode a persistent 403 ends the server after about 10 minutes; the transcript is stored on Anthropic's servers
  while connected.
- Neither was tried on agent-compute-01 yet: the operator's verification from the Mac is pending.

## Cited lines

The statements the lead's review on #595 could not verify, with the documentation's own words (read again on
2026-12-15). Line numbers are those of the page as fetched; they move with the page.

| Statement | Source and line |
|---|---|
| The server binary lives in `~/.zed_server` | zed.dev/docs/remote-development: "Zed will check to see if the remote server binary is present in `~/.zed_server` on the remote." |
| It is downloaded from zed.dev, or uploaded from the Mac | same page: "If it is not there or the version mismatches, Zed will try to download the latest version" … "it will download from `https://zed.dev` directly"; `upload_binary_over_ssh`: "When this is true, it'll be downloaded to your laptop and uploaded over SSH." |
| Very large directories | same page: "Zed does not currently handle opening very large directories" (no file count given) |
| One ControlMaster per project | same page: "We create one SSH control master per project, and then use that to multiplex SSH connections for the Zed protocol itself, any terminals you open and tasks you run." |
| Server platforms | same page: "The following platforms should work, though note that we have not exhaustively tested every Linux distribution": macOS 12+, Linux x86_64 or arm64, Windows |
| The commands | code.claude.com/docs/en/remote-control, lines 50–60: three CLI modes and `/remote-control`; "`claude rc` is an alias for this command." |
| The login it needs | same page, line 36: "API keys are not supported."; line 38: "run `claude` and use `/login` to sign in through claude.ai"; lines 465–467: a `claude setup-token` / `CLAUDE_CODE_OAUTH_TOKEN` token "can't establish Remote Control sessions"; lines 40–41: not on Bedrock, Agent Platform, Foundry, or an `ANTHROPIC_BASE_URL` other than `api.anthropic.com` |
| The variables that turn it off | same page, line 44: "If you set `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` or `CLAUDE_CODE_DISABLE_FEATURE_FLAGS`, Remote Control is unavailable."; line 489 adds `DISABLE_GROWTHBOOK` |
| Network | same page, line 270: "makes outbound HTTPS requests only and never opens inbound ports on your machine" |
| Workspace trust | same page, line 46: asks `Trust <directory>? [y/N]`; "Answering `y` saves the choice, except in your home directory." |
| Resume | same page, lines 247–250: `--continue`, `--session-id <id>`; "These commands work for about four hours after the server stopped." |
| Server mode on 403 | same page, line 398: "Claude Code gives up after roughly 10 minutes and the `claude remote-control` process exits." |
| `claude` and `codex` through mise | mise.jdx.dev/registry: `claude` → `aqua:anthropics/claude-code`, `http:claude`; `codex` → `aqua:openai/codex`, `npm:@openai/codex` |

Still unverified: that a re-keyed session resumes from the new path (the guide's runbook, "Session history", step 4).

## Verification

Read from the three official pages named in `source` on 2026-12-15 (WebFetch), and the Zed and Remote Control pages
again for the cited lines above; not exercised on a host. Both features
change quickly: read the pages again before the operator's verification, and when a behaviour differs from this
page, correct it here with the date.
