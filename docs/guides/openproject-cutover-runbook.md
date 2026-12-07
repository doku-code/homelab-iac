---
id: GUIDE-openproject-cutover-runbook
title: OpenProject cutover runbook
summary: "TASK-097: the operator's ten cutover steps as lead commands with the expected last lines, stop conditions, the rollback to Plane and the proof that no write reaches Plane"
type: guide
status: current
importance: 4
created: 2026-12-07
updated: 2026-12-07
tags: [guide, openproject, plane, cutover, orchestration]
topics: [cutover, rollback, openproject-export, plane-sync, freeze]
source_paths: [services/plane/projects.yaml, scripts/openproject-export.py, scripts/plane-sync.py, scripts/plane-task.py, scripts/openproject_cycle.py, scripts/openproject-migrate.py]
related: [ADR-030, ADR-027, ADR-022, TASK-097, GUIDE-openproject-migration, GUIDE-plane, GUIDE-engineering-orchestration]
---

# OpenProject cutover runbook

The lead's procedure for [TASK-097](../../tasks/TASK-097-cutover-to-openproject-as-the-one-operational-backlog-lead-s.md):
the operator's cutover order (TASK-097, Context) as commands, the rollback (acceptance criterion 2) and the proof that
no write reaches Plane (criterion 4). The decision is
[ADR-030](../decisions/ADR-030-openproject-owns-the-operational-backlog-after-the-cutover-g.md). Every command runs on the
workstation in the lead's main checkout; nothing here is run by a worker. "Last line" is the last line the command
prints (stderr included); `<…>` is a value to read, not to type.

## The branch and when its parts merge

`task/task-097-cutover` holds, in this order: ADR-030; the Plane write switch (OFF: `writes: enabled`); `make
openproject-export`; this runbook; the options for `tasks/` and `harness status`; the demonstration checklist. These
change nothing before the cutover and merge as usual. The last commits, each with the scope `cutover` in its first line
(`docs(cutover): …`), describe the state after the cutover (AGENTS.md, the orchestration guide, the program document, the
handoff) and merge **only at step 6**. Step 8 is one more commit of one line.

## Before the freeze

- The scratch hierarchy is removed ([migration guide](openproject-migration.md#the-scratch-run-first), step 8): the
  saved queries are global, and the cycle would list scratch work packages. Proof:
  `make openproject-export OPENPROJECT_PREFIX=scratch-`, last line
  `openproject-export: refused: not visible to dokulab-lead: project(s) scratch-dokulab-program, …; nothing written`.
- The migration's preconditions hold ([the real run](openproject-migration.md#the-real-run), step 1): notifications off
  for `dokulab-migration`, the decisions file ready, the freeze announced to the operator.
- The lead's notification settings are applied (`make openproject-notifications-apply …`, the
  [orchestration guide](engineering-orchestration.md#the-cycle-on-openproject)).

## The ten steps

Each step: the commands, the expected last line, what the lead reads before going on, and when to stop. **Stop**
means: do not take the next step, record what was seen in TASK-097, and decide between fixing and retrying the same
step or the rollback below. Until step 6 the rollback is only "end the freeze": nothing has moved.

### 1. Freeze task-state writes

From here to step 9 nobody writes Plane or OpenProject by hand, the lead starts no assignment and stops no session
with `--task` (each sends a Plane event), and task records change only through the lead's commits.

```sh
grep -n '^enabled:' windmill/f/plane/reconcile_every_15min.schedule.yaml   # last line: 8:enabled: false
systemctl --user is-enabled plane-broker.timer                             # last line: anything but "enabled"
```

Read: the schedule is disabled in Windmill too (its interface: `f/plane/reconcile_every_15min`, off). If the timer is
`enabled`: `systemctl --user disable --now plane-broker.timer` ([Plane guide](plane.md#worker-operations-the-broker)).
Stop if the schedule is on and cannot be turned off.

### 2. Checkpoint assignments and sessions

```sh
scripts/agent-worker.sh list            # the sessions as JSON
scripts/agent-worker.sh wait <slug>     # per session; last line: <slug>: idle
```

For each session holding a task: the lead writes the checkpoint into the task body (what is done, what is next, the
branch head), as at any checkpoint. A task whose session continues after the cutover gets `program.stage: planned`
(its `status` stays `in-progress`, `program.agent` stays the slug): the migration then creates its work package as
Ready, and step 7 assigns it again with `make openproject-assign`, which only takes a Ready work package. Write the
list `<TASK> <slug> <branch>` into TASK-097's evidence. Stop if a session cannot be brought to idle.

### 3. Capture final source changes

```sh
git status --short tasks/ milestones/          # last line: none (empty output)
.venv/bin/harness check                        # last line: harness check: 0 error(s), <n> warning(s)
make plane-sync-plan                           # the pending operations (106 on 2026-12-07 23:15Z, more with step 2)
make plane-sync-apply PLANE_SYNC_APPROVED=yes  # last line: plane-sync: apply (git): <n> operation(s), 0 drift, 0 conflict(s), 0 failed, …
make plane-sync-plan                           # last line: plane-sync: dry-run (git): 0 operation(s), 0 drift, 0 conflict(s), 0 failed, …, 0 stale label(s), …
make plane-export                              # last line: plane-export: <project>: <n> item(s)
sha256sum .local/plane-export/plane-export-<UTC>.json
```

Read the plan before the apply: only the expected operations (descriptions without wiki links since TASK-111, the
stage changes of step 2, the commits since the last apply). This is Plane's last write. The export is **the final
export**: record its file name and SHA-256 in TASK-097; the migration and the rollback compare with it. Stop on a
conflict, a failure or a non-empty second plan.

### 4. Final migration reconciliation

[The real run](openproject-migration.md#the-real-run), steps 2 to 6, with the final export:

```sh
make openproject-migrate-plan                                   # last line: plan: manifest … sha256 <…>; 0 undecided, 0 problem(s)
make openproject-migrate-apply OPENPROJECT_MIGRATE_APPROVED=yes # last line: applied: <N> work package(s) created; <N> in OpenProject
make openproject-migrate-apply OPENPROJECT_MIGRATE_APPROVED=yes # last line: applied: 0 work package(s) created; <N> in OpenProject
make openproject-migrate-verify                                 # last line: verify: equal
```

N is the plan's record count (`ls tasks/*.md | wc -l`). Read every `DIFF` and every decision line before the apply;
commit the decisions, `mapping.yaml` and the manifest. Stop on `refused:`, an `error:` line, exit 2 of verify.

### 5. Verify the destination

```sh
make openproject-export      # last line: openproject-export: <N> work package(s) in 10 project(s), <v> version(s), …; <r> request(s) = …
make openproject-ready       # last line: ready: <r> ready, <b> blocked, <u> undecided; <q> request(s) = …
```

Read: the export's N equals step 4's; `make openproject-ready` exits 0 and its ready work packages are the
dependency-ready tasks of `make program-board` (same identifiers); three work packages in the browser as the
[scratch run's step 7](openproject-migration.md#the-scratch-run-first) (a table and task list, a Plane comment, a
closed milestone). Keep this export with the final Plane export: together they are the state at the cutover. Stop on
an `undecided` line, a count that differs, or a `not read:` line.

### 6. Switch the orchestration provider

Integrate the `docs(cutover)` commits of `task/task-097-cutover` (ADR-030's state: AGENTS.md, the orchestration guide, the
program document, the handoff), with CLAUDE.md's project notes changed in the same integration:

```sh
scripts/lead-integrate.sh <ref of the cutover commits>   # the merge gate's line: merge-gate: PASS sha=<…> …
```

From the merge the lead schedules from OpenProject (`make openproject-cycle`); `tasks/` is history. Record the merge
commit and its time as **T**, the cutover time the rollback uses. Stop if the gate fails.

### 7. Update the active assignment mappings

For each line `<TASK> <slug> <branch>` of step 2, its work package number from `services/openproject/mapping.yaml`:

```sh
make openproject-assign WP=<n> SESSION=<slug> BRANCH=<branch>   # last line: assigned #<n> to the worker account #<id>: Implementation; dokulab-cycle: assign session=<slug> …
```

Then `scripts/agent-worker.sh send <slug> …` tells the worker that its work package is `#<n>` and how it reports (over
MCP as the worker account if the lead has given worker sessions its token, TASK-096; else in its session, the lead
posting it). A refusal `#<n> is not ready (…)` (an open blocker): leave the session stopped at its checkpoint and the
work package as it is; it is scheduled like any other. Stop on any other refusal.

### 8. Disable Plane's write synchronization and broker

One commit of one line, `services/plane/projects.yaml`: `writes: enabled` becomes `writes: disabled`, message
`feat(cutover): Plane takes no writes (TASK-097)`. After its integration:

```sh
make plane-sync-plan    # last line: plane-sync: reconcile disabled: Plane takes no writes since the cutover to OpenProject (TASK-097, ADR-030): services/plane/projects.yaml says writes: disabled; nothing read, nothing written
make plane-broker       # last line: {"plane_task": true, "after": null, "before": null, "detail": "Plane takes no writes since the cutover …", "exit": 3, "status": "refused"}
```

What each Plane target does then: [Plane guide](plane.md#the-cutover-switch-task-097). Stop if the plan prints
anything else.

### 9. Resume scheduling

```sh
make openproject-cycle   # last line: cycle: <a> active, <n> unread on <r> resource(s), <m> missed, 0 problem(s); …
```

`<a>` equals the assignments of step 7. Every later loop iteration starts with this command
([orchestration guide](engineering-orchestration.md#the-cycle-on-openproject)). Stop on a `problem:` line until it is
understood.

### 10. Verify that new writes land only in OpenProject

After the first writes of the new regime (the assignments of step 7, a worker's first comment):

```sh
make openproject-export      # the step 7 lines and the worker's comment are in it
make plane-export
.venv/bin/python -c 'import json,sys; a,b=(json.load(open(p))["items"] for p in sys.argv[1:]); print(f"plane unchanged: {len(a)} item(s)" if a==b else "PLANE CHANGED")' <final Plane export of step 3> <the new one>
# last line: plane unchanged: <n> item(s)
```

This, with the disabled plan of step 8, is criterion 4. Record both export file names in TASK-097. `PLANE CHANGED`:
stop, find the writer (the Windmill job log, the broker's journal `journalctl --user -u plane-broker`), roll back if
needed.

## No write reaches Plane: what proves it

- **The switch**: with `writes: disabled` every Plane writer refuses before contacting Plane or queueing anything
  (`plane-sync` apply and migrate, also the Windmill script, which runs `plane-sync.py` from main; the broker and its
  timer; every `plane-task.py` event, replay, refresh and promote; `plane_web.py` views and pages), and the plans
  print the disabled line. Offline proof: `tests/plane-sync.py` (`test_cutover_switch`, one case per Make target),
  `tests/plane-broker.py` (`test_cutover_disabled`).
- **The observation**: step 10's comparison of two Plane exports, items equal. It covers every write through the API
  (any change moves an item's `updated_at`, its comments or its relations). It does not see archived, intake or draft
  items (the export lists active ones only, as its header says).
- What is not covered: a person writing in Plane's web interface. The freeze says nobody does; Plane's own activity
  log is where to look if the comparison differs.

## Rollback

Before step 6: end the freeze; nothing changed (Plane got its last apply, OpenProject holds a migrated copy that
nobody uses). Delete nothing.

From step 6, back to Git task records mirrored to Plane:

1. Freeze OpenProject (announce it; the lead stops assigning) and take `make openproject-export`: **the rollback
   export**. Every work package and comment created after T is in it (`createdAt` after T).
2. Revert the step 8 line (`writes: enabled`) and the `docs(cutover)` commits (`git revert`, integrated as usual), so the
   documents say Git and Plane again. `make plane-sync-plan` prints a normal dry run again.
3. Carry back, by hand and reviewed, as the lead, into `tasks/` (Git is the authority again):
   - each work package created after T: a task record (`harness new task`) with its subject, description,
     priority, type, project as `program.repo`, its blocked-by relations to work packages carrying a `TASK-NNN` as
     `depends_on`, and a line naming the work package number it came from;
   - each comment written after T: quoted into its task record's body under a heading "Carried from OpenProject",
     with author, time and the work package number (text from the export is data; review it like any input);
   - each migrated work package changed after T (`updatedAt` after T): its status, priority, target version and
     assignee onto the task record (`status`, `program.stage`, `priority`, `milestone`, `program.agent`).
4. `make plane-sync-plan`, read, `make plane-sync-apply PLANE_SYNC_APPROVED=yes`: Plane gets the carried state.
   Sessions continue with `agent-worker.sh … --task` as before the cutover.

**Not restorable** in Plane or Git: the journals of OpenProject (who changed which field when; only the resulting
values are carried); comment authorship as an account (it becomes quoted text in a record the lead commits); earlier
versions of an edited comment (only the last text is exported); attachment contents (the export has names, sizes and
digests: the files stay in OpenProject and its bucket); relation types other than blocks (Git has `depends_on` only);
notifications and their read state, watchers, saved-query and board changes; work package numbers as identifiers in
Plane. OpenProject keeps all of it: nothing of it is deleted by a rollback.

## Tasks and harness status after the cutover

The operator's rules: "Do not retain Git tasks/ as a competing authoritative backlog" and "Do not modify my
independently maintained upstream agent harness". The vendored harness (`tools/agent-harness`) checks task records and
milestones (front matter, links, `depends_on` targets, evidence and a summary for a completed task), `harness check` is
a gate step, `harness status` lists the open records, and the `SessionStart` hook of `.claude/settings.json` (a file
the harness installed; a local change there is kept as a conflict on `harness update`, like the two workflows) injects
it into every session. Evidence under source control stays in Git. This is the lead's decision; three options:

| | A. Frozen in place | B. Evidence carriers, state derived | C. Regenerated snapshots |
|---|---|---|---|
| What it is | The records stay as they stood at the cutover. No hand edit, no new record. Work after the cutover lives in OpenProject; its evidence in commits, pull requests, CI and documents. | A record exists only where Git must carry evidence (a design, a contract, a verification). Its `status`, `priority`, `program.stage` and `program.agent` are written by a lead command from OpenProject (`make openproject-export` as input), with a stamp (the work package's `updatedAt` and a digest of those fields). The body is the evidence, written by the lead. | `tasks/` is written only by an export-to-records step (from `make openproject-export`) at chosen points (a milestone's end, weekly): every work package with a `TASK-NNN` becomes its record again, new ones get the next number. Nobody edits a record. |
| What breaks | `harness status` lists the records open at the cutover as open, for good: stale. `make program-board` too. The harness's task policy ("reuse the matching task … `harness new task`") no longer applies. | A second copy of the state, lagging by up to one run: an agent may read it as the backlog. A completed work package without an evidence table cannot be rendered `completed` (`TASK-NO-SUMMARY`, `TASK-NO-EVIDENCE`): the command must refuse or leave the old status. New code: the derivation command and its check. | The largest new code (a renderer back from OpenProject: description to body, comments to evidence rows) and the same evidence rule as B for every record. History in Git becomes a diff of generated files. Between two runs the records are stale as in A. |
| What the gate needs | Nothing new: frozen records keep passing `harness check`. Optional: a check that no commit after the cutover changes `tasks/` (a list of allowed paths in the merge gate). | A check that fails when `status`, `priority`, `program.stage` or `program.agent` differs from its stamp (a hand edit), offline in Validate; `harness check` as today. | A check that every record carries the generator's digest and matches it; `harness check` as today. |
| An agent at session start | Reads the handoff, then the backlog from OpenProject (the lead: `make openproject-cycle`; a worker: its work package over MCP). The hook's text says the records are history (one line added to the hook's output or the handoff first). | As A; `harness status` is a hint that may lag; the work package governs. | As A; `harness status` is right as of the last run. |

**Recommendation: A.** It is the only option that adds no second representation of the state, so nothing can compete
with OpenProject, and it needs no new code or check; the gate stays as it is. Its cost, a stale task list in
`harness status`, is answered by saying it once where every session starts (the hook's output or the handoff's first
lines) and by the documents of the cutover. B is the step to take if a Git-side record of new work becomes necessary;
C only if the operator wants Git to hold a full readable copy of the backlog, which `make openproject-export` already
gives outside Git.

What all three share, and the only part implemented on this branch (in the `docs(cutover)` commits: AGENTS.md outside the
managed block, the orchestration guide, the program document, the handoff): from the cutover the records in `tasks/`
and `milestones/` are history; nobody edits them by hand as a backlog or creates one by hand; where the harness's
conventions say "task", the work package in OpenProject is meant; `harness status` shows the records as they stood at
the cutover. Nothing of A's hook line, B's command or C's generator is written.

## The demonstration checklist (acceptance criterion 3)

After step 10, on real work, with two worker sessions A and B. The lead fills in the last two columns as each step
happens and copies the table into TASK-097's evidence. The steps are the clauses of TASK-097's criterion, in its
order and words; the repository holds no other list. The record calls it the fifteen-step scenario of the directive,
but its sentence names thirteen clauses (the "and" and "or" pairs counted apart): the directive's own step list is not
in the repository, so the two missing steps are the lead's to add from it, not this table's to invent.

Before it: the operator's personal account exists (structure guide, the operator's steps); steps 11 and 12 need it.

| # | The record's clause | What is recorded | Where | When (UTC) | Result, ids |
|---|---|---|---|---|---|
| 1 | a work package created in OpenProject | its number, author, `createdAt`, project, priority | `make openproject-export` (its entry); the WP in OpenProject | | |
| 2 | discovered by the lead | the `make openproject-cycle` lines that show it (ready work or the notification `workPackageCreated` with its actor) | the cycle's output, saved under `.local/reviews/`; TASK-097 evidence | | |
| 3 | assigned by priority and dependency | the ready table's order and its `blocked` lines; the `assigned #<n> …` line with the session | `make openproject-ready`, `make openproject-assign`; the assign line as an activity of the WP | | |
| 4 | worker A reports | A's comment: activity id, author (the worker account), time | the WP's activities (MCP), the cycle's unread notifications | | |
| 5 | (worker A) registers a real prerequisite | the prerequisite's WP number and the `blocks` relation's id, and who wrote each (the worker's relation POST is refused by its role, permission row 29: then the lead writes it from A's comment) | OpenProject; `make openproject-export` (relations); `make openproject-ready` shows A's WP blocked | | |
| 6 | worker B implements it | B's assignment line, branch, commits | `make openproject-assign`; Git (branch, commit SHAs) | | |
| 7 | review evidence in OpenProject | the review's comment on B's WP: the review file or pull request, the verdict | the WP's activities; the pull request | | |
| 8 | CI evidence in OpenProject | the CI run and its commit in a comment; the status Waiting for CI and after | the WP's activities; Forgejo's run | | |
| 9 | A resumes | the prerequisite closed, A's WP no longer blocked, A's next report | `make openproject-ready` / `make openproject-cycle`; A's comment | | |
| 10 | completion only after operational verification | the status Integration / Operational Verification, the verification's comment, then Done, with times | the WP's activities; `make openproject-export` | | |
| 11 | an operator-created task recognized without a terminal instruction | the operator's WP (author: the operator's account) and the first cycle that lists it, with no message from the operator to the lead's terminal in between | `make openproject-cycle` (actor classified as the operator); the lead's session transcript | | |
| 12 | (or) a priority change recognized without a terminal instruction | the operator's priority change and the cycle line that shows it; the ready order after it | `make openproject-cycle`, `make openproject-ready` | | |
| 13 | session recovery without duplicate execution | the interrupted session (a worker session stopped, or the lead resumed), the cycle's reconciliation after it, the refusal of a second assign (`#<n> carries the lead's assignment line for session …`), one branch and one set of commits for the WP | `make openproject-cycle`, `make openproject-assign`; `scripts/agent-worker.sh list`; Git | | |
