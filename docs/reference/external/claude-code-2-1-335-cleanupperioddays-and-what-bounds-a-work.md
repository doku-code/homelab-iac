---
id: REF-claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work
title: "Claude Code 2.1.335: cleanupPeriodDays and what bounds a worker's ~/.claude"
summary: "Claude Code 2.1.335 retention: cleanupPeriodDays (default 30, min 1) sweeps transcripts, file history, tasks and similar; ~/.claude/jobs and daemon state are kept; the worker's value"
type: cli-reference
status: current
importance: 3
technology: Claude Code (CLI, background sessions)
version: Claude Code 2.1.335 (the worker account's installed version, 2026-12-13)
source: https://code.claude.com/docs/en/claude-directory
source_authority: official
verified: 2026-12-13
created: 2026-12-13
updated: 2026-12-13
tags: [reference, external, cli, claude-code, retention]
related_tasks: []
related_milestones: []
related_implementations: [.claude/worker-settings.json, ansible/roles/agent_worker/tasks/main.yml, scripts/lead-cleanup.sh]
---

<!--
CLI reference: commands, flags and output formats of an external tool the project drives.
Label statements: [verified: source], [observed: project], [inferred], [unverified].
-->

# Claude Code 2.1.335: cleanupPeriodDays and what bounds a worker's ~/.claude

## Purpose

What limits the growth of the worker account's `~/.claude` (work package #585): which Claude Code setting deletes
session data, what it does not touch, and the value the worker's deployed settings carry. The workers' clones are a
separate matter: `scripts/lead-cleanup.sh clones` ([orchestration guide](../../guides/engineering-orchestration.md#workstation-layout)).

## Commands

The settings and paths involved (no command deletes history here):

| Item | Behaviour | Label |
|---------|---------|-------|
| `cleanupPeriodDays` | Claude Code deletes the paths below once older than this many days, when it can safely determine the retention period; default 30, minimum 1, `0` is a validation error; settable in any settings file (the worker's user settings `~/.claude/settings.json` included). The same cutoff removes orphaned subagent and background-session worktrees. | [verified: claude-directory "Cleaned up automatically", settings-reference index] |
| Swept | `projects/<project>/<session>.jsonl` transcripts with their `subagents/`, `tool-results/`, `mcp-tasks/`; `file-history/<session>/`; `plans/`, `debug/`, `paste-cache/`, `session-env/`, `tasks/`, `shell-snapshots/`, `backups/` (five newest kept), `usage-data/`, legacy `todos/`, `statsig/`, `logs/`; a session's scratchpad goes with its transcript | [verified: claude-directory] |
| Not swept | `history.jsonl`, `stats-cache.json`, the auto memory `projects/<project>/memory/`; and the state files to keep: `.credentials.json`, `agent-memory/`, **`jobs/` and `daemon/`** (background session state) | [verified: claude-directory "Kept until you delete them", "State files to keep"] |
| `jobs/<id>/tmp/` | A background session's scratch directory, "removed when the session is deleted" (`claude rm <id>`, or deletion in agent view); a deleted session's transcript stays for `claude --resume` | [verified: agent-view "Where state is stored"] |
| Skipped sweep | Not in `claude -p --bare`; paused when the retention period cannot be determined (a settings file that does not parse) | [verified: claude-directory] |

## Observed on the workstation (2026-12-13)

The worker account's `~/.claude` held 5.9 GiB; of it `jobs/` 4.3 GiB (432 job directories, 429 listed sessions:
352 done, 63 stopped, 13 blocked, 1 working), `projects/` 1.5 GiB, `file-history/` 41 MiB, the rest under 30 MiB each.
The deployed worker settings set no `cleanupPeriodDays`, so the default of 30 days applied. [observed: project]

So `cleanupPeriodDays` bounds the transcripts (`projects/`), not the larger `jobs/`: a finished job's `tmp/` is
removed by `scripts/lead-cleanup.sh workers` (finished per its own state.json and the session list), or with the
session by `agent-worker.sh remove` / `claude rm`. `state.json` and `timeline.jsonl` of a job stay; nothing in this
repository deletes them, and no history is deleted by script. [inferred]

## The worker's value

`.claude/worker-settings.json` (installed by `ansible/roles/agent_worker` as the worker's user settings) sets
`"cleanupPeriodDays": 14`. Why: a worker transcript is needed while its work is reviewed and integrated and for a
model check of the session ([orchestration](../../guides/engineering-orchestration.md#models)), which happens within
days; a finished clone goes after 3 days. Fourteen days keeps a resume and a later look possible across review
rounds and a long weekend, and halves the default growth of `projects/`. The lead's own settings are not changed.
It takes effect when the role is applied again (`make agent-worker-configure`, the lead's operation). [inferred]

## Usage example

```json
{
  "cleanupPeriodDays": 14,
  "permissions": {"deny": ["..."]}
}
```

Read-only checks as the worker: `du -sh ~/.claude/*`, `claude agents --json --all`.

## Known limitations

- The documentation states no timing for the sweep beyond "once older than" the period; it was not observed running
  on the workstation. [unverified]
- `jobs/<id>/state.json` and `timeline.jsonl` grow with every session and are not bounded by any setting found.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-13 | Read code.claude.com/docs/en/claude-directory, settings-reference (index row), agent-view | Behaviour above; `jobs/` and `daemon/` listed as state to keep |
| 2026-12-13 | `du -sh ~/.claude/*` and `claude agents --json --all` as the worker, read-only | Sizes and session counts above |
