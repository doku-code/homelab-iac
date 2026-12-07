---
id: TASK-087
title: Self-contained Plane work items and the documentation ownership model (Plane, Git and Forgejo, Wiki.js)
summary: Plane work items carry the full task content (goal, scope, acceptance, verification, evidence, decisions) with immutable source links; ADR-022 records who owns what; durable exports and Plane backup
type: task
status: cancelled
superseded_by: [TASK-095]
priority: high
milestone: M017
created: 2026-12-05
updated: 2026-12-07
tags: []
depends_on:
- TASK-056
related: []
related_decisions:
- ADR-022
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-05 round e parts 1 and 2 merged to main through the merge gate after three review rounds (review-056d: merge now while ownership stays git): self-contained descriptions with digests and held edits, ADR-022 revision 3, exports; findings and reports in .local/reviews/056e-*'
- '2026-12-05 live: first apply wrote 61 self-contained descriptions; the second plan right after shows 0 description writes, 0 drift, 64 unchanged (the render is stable against what Plane stores); TASK-089, TASK-090 and TASK-091 created in Plane by the same run'
- '2026-12-05 (read-only through the API, not the web interface): TASK-066, TASK-071 and TASK-087 as Plane stores them: 7.3 to 7.6 kB each, headings Task record, Evidence, Goal, Context or Scope, Acceptance criteria, Completion summary, Metadata; lists and inline code kept; links to the Forgejo repository (3 to 11 of them pinned to a full commit) and to the wiki; no raw Markdown left outside code. Acceptance criteria are plain list items, not Plane task-list items, and there is no table (TASK-089). The Verification and Tests sections are absent where the task record''s are empty.'
- '2026-12-07: superseded by TASK-095 (records pass, TASK-114). Delivered and kept: self-contained descriptions with digests and held edits, ADR-022 revision 3 and the exports, merged and applied live (2026-12-05 lines above). Stops here: the Plane-only steps (Windmill dry run, the UI check of three items, the editor no-op save, the ownership switch); a self-contained work package is TASK-095''s criterion, the ownership model passes to TASK-097, where ADR-022 is superseded.'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - 'live: one Windmill dry run of f/plane/reconcile with zero description writes, three items checked in the UI, plane-export, editor no-op-save check before any ownership switch'
  - 'decision taken by the lead, the operator may overrule: an assignment changes through a trusted comment or the brief, never by editing the description (trusted-author edits need a confirmed Plane 1.5.1 behaviour first)'
  authorization: 'granted 2026-12-04: ADR-021 standing authorization; operator directive of 2026-12-05'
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

# Self-contained Plane work items and the documentation ownership model (Plane, Git and Forgejo, Wiki.js)

## Goal

An implementation agent retrieves its assignment from Plane and understands what it must accomplish even if the
Markdown task file was renamed, moved or removed (operator, 2026-12-05). Today a work item's description is a short
summary, metadata and a link to the task file.

Ownership model to record in ADR-022 and the related contracts:

- **Plane** owns operational engineering management after the validated ownership transition: objectives and scope,
  acceptance criteria, priorities and assignments, backlogs and milestones, dependencies and blockers, discussions,
  progress, review and verification status, completion summaries, newly discovered work.
- **Git** stays authoritative for source, infrastructure configuration, technical documentation, decisions,
  contracts, SDK specifications, runbooks, the knowledge graph, tests and implementation evidence; **Forgejo** for
  pull requests, CI, releases and published artifacts.
- **Wiki.js** is the reader's portal, published from Git (TASK-088); never a second source.

## Scope

- The reconciliation renders the task's meaningful content into the work item's description: goal and context,
  scope and constraints, acceptance criteria (as a checklist), implementation requirements, verification procedures,
  tests, completion evidence and summary, related decisions and dependencies; headings, checklists, tables and code
  blocks kept where Plane's editor supports them (verify on Plane 1.5.1 what survives; no invented API).
- Links to the Markdown record are kept for traceability, with the commit the content was rendered from; Forgejo
  references to source documents, commits, pull requests, CI and releases stay; Wiki.js links are added where they
  help a person (architecture, guide, decision, recovery procedure) and are never the only way to the content.
- Task content is untrusted data for a worker as before: rendering must not turn task text into trusted instructions
  or commands, and a description never carries a secret (the harness content scan applies before rendering).
- Idempotent: an unchanged task produces no write; a person's edit of a description in Plane is detected and
  reported under the ownership mode in force, never silently overwritten once Plane is authoritative.
- Plane Pages stay light: project overview, current planning context, links to the portal; no copy of the knowledge
  base. Views unchanged.
- Durable exports of the work items (a versioned export a person can read without Plane) and Plane's database and
  uploads in the backup initiative (TASK-070); neither Plane nor Wiki.js becomes a dependency for recovering the
  infrastructure that hosts them.
- Markdown task files are preserved during the transition; nothing historical is deleted. Once Plane is
  authoritative, the files are no longer maintained by hand as a duplicate: state how they are frozen or generated.

## Acceptance criteria

- [ ] A worker's `plane-task.py mine` returns an assignment that is complete without the repository's task file
- [ ] Descriptions render headings, checklists, tables and code blocks as far as Plane 1.5.1 supports, checked in
      the UI on three real tasks (one planned, one in progress, one completed with evidence)
- [ ] Source link with the commit, Forgejo references and useful Wiki.js links present; no secret in any description
- [ ] No loop, no stale overwrite, no duplicate item, no lost operator or worker comment (tests for each)
- [ ] ADR-022 and the orchestration guide state the ownership model; export and backup mechanisms documented and
      exercised once


## Context

Relevant documents, prior decisions and existing implementations to reuse:

-

## Acceptance criteria

- [ ]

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
