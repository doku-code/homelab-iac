---
id: TASK-095
title: 'Migration tooling: task records, relations, comments and attachments into OpenProject with a durable identity mapping'
summary: Idempotent, resumable, dry-run-first migration of the 64 program tasks and the historical records into self-contained work packages with stable TASK identifiers, verified against the manifest
type: task
status: in-progress
priority: high
milestone: M025
created: 2026-12-05
updated: 2026-12-07
tags:
- openproject
- plane
- migration
depends_on:
- TASK-092
- TASK-093
- TASK-094
related:
- M025
- ADR-022
related_decisions:
- ADR-027
- ADR-022
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-05 delivered (ebf910a30): plan, apply, verify for the 91 task records; lead''s decisions: all 88 dependencies kept, no attachments in Plane, no project for renovate-config. Operator''s requirement of 2026-12-05: Git may supply the reconciled definitions, but Plane-originated discussions, operator decisions and historical evidence are not silently overwritten: the blanket acceptance of conflicts is under review (a committed decision per conflict and the losing value kept as a note are the lead''s proposal to the reviewer).'
- '2026-12-05 review decisions: the blanket acceptance of conflicts is removed for a committed decisions file (every Plane-originated difference or Plane-only object blocks until decided; the losing value kept as a note); the comparison widened to descriptions, labels, assignees and every relation kind; the export and a bound manifest mandatory for apply and verify; no retry of a POST except on 429 with a look-up before re-posting; escaping of all imported text; verify against the export''s counts. With the worker.'
- '2026-12-07: records pass (TASK-114): stage review → operational-verification: review rounds 2 to 4 and the round 5 follow-up are on main (git log scripts/openproject-migrate.py; 8921030a8a); what remains is the scratch run, then the real run after TASK-114'
- '2026-12-07 17:19-17:25Z, scratch run, first pass (lead, live, OpenProject 18.0.1): scratch hierarchy created (structure apply with the scratch prefix: 93 created, plan afterwards ''nothing to do''). Step 1b, the text check as the lead on scratch work package 44: exit 2, 42 of 42 adversarial entries FAIL. Read entry by entry (the lead saved what OpenProject rendered for all 48 entries): (A) every FAIL carries OpenProject''s own decoration of plain elements (op-uc-* classes, figure/div around tables, heading ids and permalinks, highlighter spans), which the check did not know; (B) FIVE REAL DISAGREEMENTS remain once A is allowed: r5-11 (an explicit autolink ending in -#12 renders a work package link), r4-2, r5-1, r5-2 (links gfm() meant to be text), a-3 (OpenProject autolinks bare URL text gfm() escaped). No real plan until gfm(), rule A and the check are corrected: delegated (brief .local/reviews/095-text-check-live-brief.md). Steps 2 to 5 without the Plane export (the export of 15:36Z is stale against Git while Plane is degraded: 142 undecided lines with it): plan 117 records, 108 relations, 0 undecided; apply with --limit 5: five created, checkpoint, exit 3; apply: 112 created, 108 relations, 8 versions closed, ''117 in OpenProject'' in 74 s; apply again: 0 created. Step 6 verify NOT DONE: main moved (the integration of 17:24Z) between apply and verify and verify refused (''the inputs differ from the plan''s manifest'', seven task records): to rerun after a new plan; whether that refusal agrees with the guide''s sentence that later commits change nothing is to be read. Open: the run with the final Plane export (after Plane recovers and the sync is rerun), the browser read (step 7), deletion of the scratch hierarchy (administrator)'
- '2026-12-07 17:34-17:36Z, scratch run continued: after a new plan at the moved main, verify reports 468 differences over 117 records. 351 of them are the expected consequence of planning again at another commit (records are frozen at the first plan: source reference, source link, description). The fourth is a DEFECT found only live: ''version None'' on every work package. OpenProject 18.0.1 has no single version on a work package: the schema holds targetVersions (a list) and observedInVersions; the form accepts _links.targetVersions and silently ignores _links.version with no validation error (read-only probes as the lead, log .local/reviews/openproject-migrate/version-field-probe.log), so apply wrote no milestone and printed no error, and the fake accepted the old name. Delegated (brief .local/reviews/095-target-versions-brief.md): targetVersions everywhere, a fake that cannot hide an unknown link again, apply comparing what the server kept with what it sent. A clean ''verify: equal'' needs a fresh scratch run after both fixes'
- '2026-12-07 18:13Z, the text check rerun live with the worker''s corrected escaping (branch not merged yet; run from a review tree as the lead account, scratch work package 162): 60 entries, 54 adversarial or Plane-text, 0 rendered more than plain Markdown, exit 0. The three assumptions the worker could not verify offline hold on 18.0.1: an escaped '']( '' stays text, a WORD JOINER after the scheme stops OpenProject''s own autolinking (bare URL, www.), and no URL whose text holds a link form is kept (the ''-#12'' case renders as text). Dump kept at .local/reviews/openproject-migrate/text-check-rendered-2.json; the dump''s version field reads ''unknown'' for the lead account (to look at in review). Independent review of the branch pending'
- '2026-12-07 18:31Z, target versions corrected after review (verdict: merge after one blocker and the structure guide; fixes f42fceb6, fb2234ca) and rerun live on the scratch hierarchy from that branch: plan 0 undecided; apply: no creation, 8 versions reopened and closed again, a target version written on all 117 work packages, ''applied: 0 work package(s) created; 117 in OpenProject''; a second apply prints only that line; verify: 351 differences, exactly three per record (source reference, source link, description), all bound to the commit the scratch records were created from (4fbc0d62), none on a version: ''verify: equal'' still needs one fresh scratch run with main not moving between plan and verify. Structure plan on the scratch hierarchy with the column targetVersions: nothing to do, the 20 queries ok. Logs: .local/reviews/openproject-migrate/scratch-*-tv*.log. 18:26Z, the text check''s independent review (two blockers and a major in gfm() and neutral(), found by reading) CONFIRMED LIVE with the reviewer''s inputs: a kept relative destination (''[x](#12 "a\\")'', a table cell split at a pipe) and a form after an underscore (''_#12_'') rendered work package links; ''a@-x.example'' rendered a mailto link, through neutral() too. Also observed: forms, macros and mentions inside code spans and fences stay plain (rule A''s premise), a kept bare URL with ''#12'' links as one URL, plane-01 to plane-14 through neutral() render plain. The text check branch is NOT merged; fixes briefed to a worker. The worker-role correction (TASK-094) is delivered and in review'
- '2026-12-07 (text check, reviewed twice and rerun live): the text-check branch (257adf09) is merged. Review round 1 found two blockers and a major in the escaping (a kept relative destination, a form after an underscore, an address after @), each confirmed live by a probe before the fix; round 2''s verdict was merge with minors (r12 before a non-letter, a title''s backslashes, a www. destination), taken. Live runs on OpenProject 18.0.1 as the lead''s account on the scratch hierarchy: 18:50Z 83 entries, 77 adversarial, 0 rendered more than plain Markdown (scratch work package 164); 18:56Z probe, one FAIL (a www. destination kept as text autolinks), fixed; 19:07Z on the final head 87 entries, 81 adversarial, plane or quoted, 0 rendered more than plain Markdown (scratch work package 166). Logs: .local/reviews/openproject-migrate/scratch-text-check-{2,4,6}.log and the probes. Not verified live: the r<number> revision form (needs a project with a repository). The scratch work packages 162 to 166 are left for the administrator to delete.'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: passed
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-05: the operator''s directive ''Autonomous Engineering Continuation and OpenProject Migration'' and ADR-021; Community Edition only (no purchase, trial or Enterprise feature); no deletion of Plane''s database, object storage, volumes or repositories without the operator''s explicit approval'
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

# Migration tooling: task records, relations, comments and attachments into OpenProject with a durable identity mapping

## Goal

Every program task and historical record becomes one self-contained work package in the right project, with its relations, comments and attachments, through a tool that can be run again without creating a duplicate and that keeps a durable mapping from each TASK identifier to its source and destination.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's decision of 2026-12-05: OpenProject Community Edition replaces Plane (reasons: native MCP for agents, REST API v3, project hierarchy, work package relations, saved queries and boards). A migration of the project-management backend, not a restart of the program: every task identifier, milestone, dependency, decision and piece of evidence is kept. The other workstreams (M023, M024) keep their capacity.
- The content renderer already exists: `scripts/plane_content.py` and `scripts/plane_description.py` turn a task record into a self-contained description (goal, context, scope, acceptance criteria, verification, tests, evidence, completion summary, links pinned to a commit). Reuse it with an OpenProject output (Markdown is native there) rather than writing another.
- Order: projects, then work packages, then relations and parents, then comments and attachments. Supported API v3 only; no write to either database. A comment whose author or time cannot be set is imported as a quoted historical note naming the original author, time and source; nobody is impersonated.
- States come from the evidence (`program.stage`, status), not a blanket Backlog. Demonstration and onboarding content of Plane is not migrated.
- The mapping (TASK identifier, Plane project and item, OpenProject project and work package, source document and commit, status, evidence) is a file kept with the export under `.local/` and its non-sensitive form in Git.

## Acceptance criteria

- [ ] Dry run, explicit mappings, pagination, bounded retries, a resumable checkpoint, duplicate and conflict detection, and attachment checksums are implemented and tested offline with a fake API (interrupted run resumed; second run creates nothing).
- [ ] A run against a controlled destination (a scratch project hierarchy on the instance) and then the real one; a repeated run reports zero operations.
- [ ] Verification report against the manifest: counts by project and state, identifiers, priorities, milestones, relations, comments, attachments, acceptance criteria present in the description, PR, CI and release references, assignments, blockers and approvals; every unsupported mapping listed with its fallback.
- [ ] A work package read alone tells a worker what to do without the Markdown file (checked on three items by a reader that has no repository).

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
