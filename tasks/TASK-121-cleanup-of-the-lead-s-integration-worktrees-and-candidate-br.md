---
id: TASK-121
title: Cleanup of the lead's integration worktrees and candidate branches, with a dry run
summary: One dry-run-first command removes an integration worktree under .local/integrate/ and its branch only when merged into main or named, never with uncommitted work
type: task
status: planned
priority: medium
milestone: M016
created: 2026-12-07
updated: 2026-12-07
tags:
- orchestration
- lead
- git
- cleanup
depends_on: []
related:
- TASK-047
- TASK-048
- TASK-118
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence: []
program:
  repo: homelab-iac
  stage: planned
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-07: discovered work registered at the lead''s request under ADR-021 (routine engineering); approval boundaries unchanged: removal only of what the command''s dry run listed and the lead confirmed; never a worktree with uncommitted work or a branch not merged into main unless named'
  workstream: Engineering Platform
---

<!--
Task: the operational unit that guides an agent through one implementation step.
Create when: work spans a session boundary or needs explicit verification evidence.
Status vocabulary: planned | in-progress | blocked | completed | cancelled.
Rules:
- Never mark completed without evidence (command output, test result, commit).
- If a command failed, record the failure. If nothing was verified, write "not verified".
- Keep summaries proportional: a small task needs two factual sentences, not a log.
- A feature or fix ships with its tests in the project's test framework, written in this task and listed in
  `related_tests`. If no test is possible, say why in `tests_justification`; `harness check` refuses a completed
  task that has implementation paths but neither.
-->

# Cleanup of the lead's integration worktrees and candidate branches, with a dry run

## Goal

The lead's integration leaves a worktree under `.local/integrate/` for every run that stopped (83 on
2026-12-07), and candidate branches (`cand/…`, `gate/…`, bundles' `bundle/…` refs) with them. They cost disk space
and make the lead's own listing unreadable. One command in the lead's tooling removes what is finished, safely.

## Context

What the repository shows (read 2026-12-07):

- `scripts/lead-integrate.sh` creates `.local/integrate/<ref>-<timestamp>` in the lead's checkout (`git worktree add --no-checkout
  --detach` from `origin/main`) for every integration; it removes it with `git worktree remove --force` and deletes
  `refs/heads/gate/<sha>` only after a successful fast-forward of `main`. On a merge conflict or a failed gate it
  stops with the worktree left in place (by design: the lead resolves or reads there). Review worktrees
  (`.local/integrate/review-*`) are made by hand for reviewers. Candidate branches (`cand/op3`, …) are the lead's.
- `scripts/agent-worker.sh` manages the workers' clones under `/srv/agent-work` (`prepare|start|send|logs|fetch`);
  workers keep their own worktrees under `.claude/worktrees/` in their clones (not in scope: the lead's checkout
  only).
- The orchestration guide (`docs/guides/engineering-orchestration.md`, "Integration", step 1) describes the
  integration worktree; it says nothing about removing the ones left.

Not known, to be read live by the lead (workstation, read only): how many of the 83 are merged, how many carry
uncommitted or unpushed work (`git -C <wt> status --porcelain`, `git branch --no-merged main`), their disk use, and
which candidate branches still matter.

## Acceptance criteria

- [ ] one command (`scripts/lead-integrate.sh --cleanup` or a Make target) lists every worktree under `.local/integrate/` and every candidate branch with its state: merged into `main`, named by the lead, uncommitted changes, unpushed commits, age
- [ ] the default is a dry run; removal needs an explicit flag and removes only a worktree whose HEAD is contained in `main` or that the lead names, and then its branch with `git branch -d` (never `-D` unless named)
- [ ] a worktree with uncommitted or untracked changes is never removed, named or not; the command says so and continues
- [ ] a test in a temporary repository covers: merged and removed, unmerged and kept, named and removed, dirty and kept, a locked worktree, a branch checked out elsewhere, `git worktree prune` for a directory already gone
- [ ] the orchestration guide's integration section names the command and when the lead runs it

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
```

## Tests

Tests added or updated for this change (paths also listed in `related_tests`):

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._
