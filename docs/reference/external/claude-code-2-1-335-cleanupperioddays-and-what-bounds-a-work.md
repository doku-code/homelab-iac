---
title: 'Claude Code 2.1.335: cleanupPeriodDays and what bounds a worker''s ~/.claude'
description: 'Claude Code 2.1.335 retention: cleanupPeriodDays (default 30, min 1) sweeps transcripts, file history, tasks and similar; ~/.claude/jobs and daemon state are kept; the session list''s fields'
published: true
tags:
- cli-reference
- current
- reference
- external
- cli
- claude-code
- retention
editor: markdown
date: '2026-12-13T00:00:00.000Z'
dateCreated: '2026-12-13T00:00:00.000Z'
---

# Claude Code 2.1.335: cleanupPeriodDays and what bounds a worker's ~/.claude

> **ID:** REF-claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work · **Type:** cli-reference · **Status:** current · **Updated:** 2026-12-13 · **Source:** Homelab/homelab-iac · commit [6ca83f61a3de](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/6ca83f61a3deb4f2cadc15875e4b09813cad05d2/docs/reference/external/claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work.md) · `docs/reference/external/claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work.md)

## Purpose

What limits the growth of the worker account's `~/.claude` (work package #585): which Claude Code setting deletes
session data and what it does not touch; and the fields of `claude agents --json --all` that
`scripts/lead-cleanup.sh` relies on. The workers' clones are a separate matter: `scripts/lead-cleanup.sh clones`
([orchestration guide](/docs/guides/engineering-orchestration#workstation-layout)).

## Commands

The settings and paths involved (no command deletes history here):

| Item | Behaviour | Label |
|---------|---------|-------|
| `cleanupPeriodDays` | Claude Code deletes the paths below once older than this many days, when it can safely determine the retention period; default 30, minimum 1, `0` is a validation error; settable in any settings file (the worker's user settings `~/.claude/settings.json` included). The same cutoff removes orphaned subagent and background-session worktrees. | \[verified: claude-directory "Cleaned up automatically", settings-reference index\] |
| Swept | `projects/<project>/<session>.jsonl` transcripts with their `subagents/`, `tool-results/`, `mcp-tasks/`; `file-history/<session>/`; `plans/`, `debug/`, `paste-cache/`, `session-env/`, `tasks/`, `shell-snapshots/`, `backups/` (five newest kept), `usage-data/`, legacy `todos/`, `statsig/`, `logs/`; a session's scratchpad goes with its transcript | \[verified: claude-directory\] |
| Not swept | `history.jsonl`, `stats-cache.json`, the auto memory `projects/<project>/memory/`; and the state files to keep: `.credentials.json`, `agent-memory/`, **`jobs/` and `daemon/`** (background session state) | \[verified: claude-directory "Kept until you delete them", "State files to keep"\] |
| `jobs/<id>/tmp/` | A background session's scratch directory, "removed when the session is deleted" (`claude rm <id>`, or deletion in agent view); a deleted session's transcript stays for `claude --resume` | \[verified: agent-view "Where state is stored"\] |
| Skipped sweep | Not in `claude -p --bare`; paused when the retention period cannot be determined (a settings file that does not parse) | \[verified: claude-directory\] |

### `claude agents --json --all`

A JSON list, one object per background session of the account. Fields seen on 2026-12-13 as the worker (434 rows,
all `kind: background`): every row has `cwd`, `id` (the first 8 characters of `sessionId`), `kind`, `sessionId`,
`startedAt` (epoch milliseconds) and `state`; all but one have `name`; rows of a session with a process add `pid` and
`status`. States seen: `done`, `stopped`, `blocked`, `working`; statuses: `idle`, `busy`. No end time is listed: a
job's own `jobs/<id>/state.json` holds `lastTerminalAt` and `updatedAt` (ISO 8601, UTC). \[observed: project\]

`lead-cleanup.sh` maps a session to a clone by `cwd` (below the work area) or `name` (a slug); an unfinished session
that maps to none refuses the whole clones part, so a missing or changed `cwd` field fails closed. \[observed: project\]

## Usage example

```sh
claude agents --json --all            # as the worker: the list above (read-only)
du -sh ~/.claude/*                    # as the worker: what takes the space (read-only)
```

## Observed on the workstation (2026-12-13)

The worker account's `~/.claude` held 5.9 GiB; of it `jobs/` 4.3 GiB (432 job directories), `projects/` 1.5 GiB,
`file-history/` 41 MiB, the rest under 30 MiB each. \[observed: project\]

## The worker's configuration

Nothing is configured: `.claude/worker-settings.json` sets no `cleanupPeriodDays`, so Claude Code's default of 30
days applies to the transcripts and file history. That setting does not bound `jobs/`, the part that grows: a
finished job's `tmp/` is removed by `scripts/lead-cleanup.sh workers` or with the session by `agent-worker.sh remove`
/ `claude rm`; `state.json` and `timeline.jsonl` of a job stay. A shorter retention would lose session history and
needs the operator's decision (#585 review); nothing in this repository deletes history. \[inferred\]

## Known limitations

- The documentation states no timing for the sweep beyond "once older than" the period; it was not observed running
  on the workstation. \[unverified\]
- `jobs/<id>/state.json` and `timeline.jsonl` grow with every session and are not bounded by any setting found.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-13 | Read code.claude.com/docs/en/claude-directory, settings-reference (index row), agent-view | Behaviour above; `jobs/` and `daemon/` listed as state to keep |
| 2026-12-13 | `du -sh ~/.claude/*` and `claude agents --json --all` as the worker, read-only | Sizes, fields and states above |
