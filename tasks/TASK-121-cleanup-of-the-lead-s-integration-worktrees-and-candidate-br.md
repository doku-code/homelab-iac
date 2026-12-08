---
id: TASK-121
title: Cleanup of the lead's integration worktrees and candidate branches, with a dry run
summary: One dry-run-first command removes an integration worktree under .local/integrate/ and its branch only when merged into main or named, never with uncommitted work
type: task
status: completed
priority: medium
milestone: M016
created: 2026-12-07
updated: 2026-12-08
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
related_implementations:
- scripts/lead-cleanup.sh
- Makefile
- docs/guides/engineering-orchestration.md
related_tests:
- tests/lead-cleanup.py
tests_justification: ''
verification_commands:
- .venv/bin/python tests/lead-cleanup.py
- bash -n scripts/lead-cleanup.sh
- make lead-cleanup
evidence:
- '2026-12-07 22:50Z-23:04Z: independent security review of the first delivery (ship after two majors: the gate check did not fail closed; the job-directory liveness rested on an unverified mapping) with the lead''s facts read on the workstation (jobs/<8 hex> is the first 8 characters of state.json''s sessionId; one ext4 filesystem); all ten findings fixed in eleven commits ending 245e6377, each with a test that fails without it; the lead read the lock handling and the Make quoting. NOT run live yet: the dry run of both parts (the script refuses while a gate holds the lock).'
- '2026-12-07 23:40Z-23:48Z: the first gated run with this test (candidate f5974a32) FAILED at step 46 after 420 s, main unchanged: the test''s HeldLock helper read /proc/locks, which the gate''s units do not have (ProcSubset=pid). Fixed in the test (it waits until a non-blocking lock of its own is refused); tests/lead-cleanup.py PASS outside the sandbox and in a transient unit of the lead''s account with ProcSubset=pid, ProtectProc=invisible, PrivatePIDs and PrivateTmp. The script itself does not read /proc/locks.'
- '2026-12-08 00:54Z (lead), LIVE: both dry runs read (.local/reviews/lead-cleanup-dry-1.out, -workers-1.out), then ''make lead-cleanup-apply LEAD_CLEANUP_APPROVED=yes'': removed 118 items (8 merged worktrees, 110 merged branches by ''branch -d''), 107 MB, rc 0, no refusal; the candidate''s worktree and the unmerged or dirty review trees were kept with their reasons. Workers'' part with ''--keep task-061b-netbox'': removed 32 items, 23 MB, the kept clone''s environment listed as kept. A dry run afterwards: 0 items. Free space unchanged at 54 GB (the items were small): the command is the routine, not the recovery of space.'
program:
  repo: homelab-iac
  stage: done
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

- [x] one command (`scripts/lead-integrate.sh --cleanup` or a Make target) lists every worktree under `.local/integrate/` and every candidate branch with its state: merged into `main`, named by the lead, uncommitted changes, unpushed commits, age
- [x] the default is a dry run; removal needs an explicit flag and removes only a worktree whose HEAD is contained in `main` or that the lead names, and then its branch with `git branch -d` (never `-D` unless named)
- [x] a worktree with uncommitted or untracked changes is never removed, named or not; the command says so and continues
- [x] a test in a temporary repository covers: merged and removed, unmerged and kept, named and removed, dirty and kept, a locked worktree, a branch checked out elsewhere, `git worktree prune` for a directory already gone
- [x] the orchestration guide's integration section names the command and when the lead runs it

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
.venv/bin/python tests/lead-cleanup.py
bash -n scripts/lead-cleanup.sh && shellcheck scripts/lead-cleanup.sh
make lead-cleanup                                   # live, the lead: dry run of part 1
make lead-cleanup LEAD_CLEANUP_ARGS=workers         # live, the lead: dry run of part 2 (sudo as claude-worker)
```

## Tests

Tests added or updated for this change (paths also listed in `related_tests`):

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| `tests/lead-cleanup.py` | part 1: merged and removed, unmerged and kept, named and removed, dirty and kept (named: refused, exit 1), locked, a branch checked out elsewhere, a directory already gone pruned, an unreadable HEAD kept (`merged=unknown`), a `.venv` link removed with its target kept, a name with a leading dash and a newline, a named unmerged branch refused, a name not found; the gate: either integration lock held, an active unit, neither readable: refused, nothing removed; part 2: caches removed, a live session or `--keep` kept, shapes outside the expressions (a deeper `.venv`, a leading dash, a newline, a `tofu-check` link) reported and kept, `.git` and dot directories of the area not looked at, jobs' `tmp` only (state files stay), `.verify.*` by age, a `.venv` link into a live clone removed without its target, an unreadable or malformed session list refused, a row without a state counted live, every sudo call `-n -u claude-worker -- find|du|rm`; dry runs change no file and no ref (listing compared); usage and a worktree as the current directory refused | `.venv/bin/python tests/lead-cleanup.py` | PASS |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| offline test | `PASS` (10 functions, after review 121) | `tests/lead-cleanup.py` | 2026-12-07 |
| mutation check | 18 of 18 caught (each guard broken in turn: unreadable commit as merged, `.venv` link exception, dirty, locked, held lock, active unit, nothing readable, live session, `--keep`, link followed, loose shape, session list failure, a row without state, young `.verify`, live job, branch held elsewhere, named unmerged branch, dry run applying) | worker's scratch run, not committed | 2026-12-07 |
| `bash -n`, `shellcheck` | no output, rc 0 | `scripts/lead-cleanup.sh` | 2026-12-07 |
| `tests/tempdirs.py` | `PASS: tests leave nothing in TMPDIR …` | — | 2026-12-07 |
| `make -n lead-cleanup LEAD_CLEANUP_ARGS='workers --keep a'` | `scripts/lead-cleanup.sh workers --keep a` | Makefile | 2026-12-07 |
| review 121 (security), round 1 | two majors, five minors, three nits; all ten fixed in one commit each, every one with a test that fails on the commit before it (observed: the test run against the previous script fails, then passes): 1 the integration lock held for the whole run (`flock`, the gate root's absence no longer counts as checked), 2 a job's `tmp` only with its own finished `state.json` naming the same session and the list agreeing, the jobs part refused when a live background session has no job directory, 3 no `git worktree prune`, 4 `LEAD_CLEANUP_ARGS` single-quoted into the recipe and only word-split, 5 `neutralize` copied from `lead-integrate.sh` and compared by the test, 6 a directory a kept link resolves to stays, 7 tests for ignored entries and outside-prefix branches (prune scope and the fail-open case in 3 and 1), 8 `--keep` with a newline refused, 9 `refname:lstrip=2`, 10 the worker's processes from `/` | `/srv/agent-work/.121-lead-cleanup-review.md` (not in the repository); branch `task/task-121-lead-cleanup` | 2026-12-07 |
| live dry run (both parts) | not verified: the worker has no sudo and does not run against the lead's checkout; the lead runs `make lead-cleanup` and `make lead-cleanup LEAD_CLEANUP_ARGS=workers` | — | — |

## Completion summary

_Not completed:_ implemented and tested offline (the branch `task/task-121-lead-cleanup`); the remaining step is the
lead's live dry run of both parts, then an apply. Two observations for it: lead-integrate.sh takes its lock in
`.local/merge-gate/.integrate.lock` of the checkout, so the command checks that one and the gate root's
(`/srv/merge-gate/.integrate.lock`, flocked read-only when it exists); since review 121 the checkout's lock is held
for the whole run. A failed `merge-gate-*` unit is only a NOTE; an active, activating or deactivating one refuses.
