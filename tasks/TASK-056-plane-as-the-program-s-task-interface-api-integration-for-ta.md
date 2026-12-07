---
id: TASK-056
title: 'Plane as the program''s task interface: API integration for tasks, dependencies, boards and agent assignments'
summary: A client and sync path that mirror the program backlog into Plane (work items, states, relations, assignees, labels per repository and stage), validated before Plane becomes authoritative.
type: task
status: cancelled
superseded_by: [TASK-097]
priority: medium
milestone: M017
created: 2026-12-04
updated: 2026-12-07
tags:
- program
depends_on:
- TASK-055
- TASK-063
related:
- ARCH-dokulab-program
- ADR-021
related_decisions:
- ADR-022
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-04 dokulab-automation enrolled (workspace Admin, project member); Phase /plane PLANE_API_KEY is now the automation key, the operator key is kept apart; reconciliation applied with the new state model: 9 states, 25 milestone modules, 55 items'
- '2026-12-05 the operator set dokulab-automation to Admin on Program Management; read back through the public API with the automation key: member_role 20 on HOMEL'
- 2026-12-05 round d review fixes imported (head cdc98f79), cand/056d verified in the sandbox (gitleaks-ok); re-review by review-056d running
- 2026-12-05 round e (TASK-087) merged to main through the merge gate; the migration and web cases run in the gate without a socket
- '2026-12-05 live from main 2918df187e03: plane-sync-apply created the seven repository projects (ANSB, IAC, NSDK, PSDK, RENO, SSDK, TOFU; names as Plane 1.5.1 accepts) and applied 69 of 73 operations; 4 failed because Plane creates a project with modules off (400 Modules are not enabled for this project: two modules in IAC, two add_to_module); fixed in the adapter (projects created with modules and saved views on, an owned project with one off gets it switched on; fake and test)'
- '2026-12-05: no further Plane-only work (Pages, Views, the repository-project migration of 47 items, the broker timer): the operator replaces Plane with OpenProject (M025). The adapter change that enables modules and views on our projects is merged as code and not applied. What exists stays as history and as the source for TASK-094 and TASK-096.'
- '2026-12-07: superseded by TASK-097 (records pass, TASK-114). Delivered and kept while Plane runs: the automation identity, the state model, the reconciliation and the repository projects as recorded above. Stops here: the remaining Plane steps (the two IAC modules, the repository-project migration of 47 items, the Windmill queue check, the broker timer, the live demonstration), per this record''s 2026-12-05 line ''no further Plane-only work''; the task interface of the program moves to OpenProject with the cutover (TASK-097), where ADR-022 is superseded (TASK-114 criterion 5).'
program:
  repo: doku-automation/doku-plane-sdk + Homelab/homelab-iac
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - 'live after this fix is on main: apply (the two IAC modules), repository project migration plan and apply (47 items), Windmill queue visibility check, broker timer, the eight-step live demonstration; Plane is not declared adopted before the demonstration'
  authorization: 'granted 2026-12-04: ADR-021 (new SDK repository in doku-automation)'
  workstream: Engineering Platform
---

# Plane as the program's task interface: API integration for tasks, dependencies, boards and agent assignments

## Goal

Agents and the operator manage the program in Plane through its API, with one authoritative registry at any time.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Acceptance criteria

- [ ] Package `doku-plane` with typed operations for work items, states, relations (blocked by), labels, assignees and comments; offline tests (0.1.0: work items, states, relations, labels; assignees and comments not yet)
- [x] One-way sync from `tasks/` program blocks to a Plane project, idempotent, dry-run first
- [x] A proposal ADR for the ownership switch (what Plane owns, what Git keeps) with the validation evidence (ADR-022, proposed)
- [ ] Workspace clean and organized: demo items, modules and cycles removed after verification; SYNCTEST archived; project renamed DokuLab Engineering; milestones as modules; workstream labels (operator's directive, 2026-12-04)
- [ ] The actionable backlog is in Plane: every task triaged; actionable ones carry a program block
- [ ] Engineering states (Backlog, Ready, Implementation, Review, Waiting for CI, Blocked / Waiting for Approval, Integration / Operational Verification, Done, Cancelled), reconciled with the real work
- [ ] Read path (`make plane-board`) and event write path (`scripts/plane-task.py`, `agent-worker.sh --task`) used by the lead at start, recovery and every transition
- [ ] Scheduled reconciliation in Windmill: dry-run, idempotent, one run at a time, bounded retries, failure visible
- [ ] End to end: a real worker's assignment moves its item; review, CI and integration evidence appear; Done only after validation; a human priority or cycle change is picked up; a repeated reconciliation changes nothing; recovery rebuilds assignments without running anything twice; the schedule runs unattended
- [ ] Worker task interface without Plane credentials: `plane-task.py mine` reads the assigned item from the clone, `report` writes to a per-worker spool, and the lead validates and relays to Plane; workers cannot set Done, priority or another item (operator's clarification, 2026-12-04)
- [ ] Intake: every substantial new request becomes a task with a program block and dependencies, published to Plane and scheduled like the rest
- [ ] ADR-022 accepted with field-level ownership, after the reconciliation and recovery tests
- [ ] Collaborative model (operator's directive 2, 2026-12-04): Program Management project (HOMEL kept, renamed) plus repository projects where the work justifies them, without empty projects; relations across projects instead of duplicates
- [ ] Restricted broker on the lead's account: workers read a mirror (assignment, backlog, comments, references) and write requests (progress, evidence, blocker, clarify, review request, ready for review, ack, create, propose dependency) enforced against assignment, project and operation policy; no Plane token reaches a worker; the shared-uid limit is documented honestly
- [ ] Durable messages: comments on assigned items delivered once through cursors and acknowledged; only members' comments on the worker's own item are instructions; no comment bypasses an approval boundary
- [ ] Plane-originated work: a discovered item gets a Plane id; `promote` creates a TASK document and adopts the item without duplicating it
- [ ] Acceptance scenario with two workers and a real dependency across repositories: A discovers and registers it; the lead triages and assigns it to B; B reports; review, CI and release run; A receives the resolution and resumes; everything is visible in Plane; recovery rebuilds the state without duplicate work; synthetic content archived after the evidence

## Verification

Commands are fixed when the work is assigned; the release and consumer checks are run by the lead.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| doku-plane 0.1.0 (part 1) | 6 commits on task/task-056-plane: stdlib client (work-items, states, labels, relations, comments, cycles, modules; cursor paging; 429/5xx retry, never re-POST), generic sync by external_source+external_id, plan/apply CLI, docs/plane-api.md (verified against v1.5.1 source and developers.plane.so) | verified as claude-worker in a fresh clone: 60 passed, ruff clean, sdist+wheel built, gitleaks clean; independent review running | 2026-12-04 |
| Release | doku-plane-sdk#1 (155 tests; review in three rounds, every finding closed, ship) verified as claude-worker, merged fast-forward; tag v0.1.0 on 7002047; release job published by doku-ci: wheel sha256 c5b5ad71e7dae170db3191cdda6e2e6766366f8c7e350134f523860a8c0d8f88, sdist aeb79bbeae015e4bf757acc690af924f13be97a23c8e07682fc55d72e6bc1128 | installed from the Forgejo index with --require-hashes --only-binary, `doku-plane --version` 0.1.0 | 2026-12-04 |
| Live double-apply | plane.doku-lab.net, workspace homelab-iac, throw-away project SYNCTEST, external source `verify`, the SDK's examples/items.json: plan 8 operations, apply 8 applied 0 failed, **second apply 0 operations (unchanged 2)**, plan after it empty; the blocked-by relation stored; a description edited through the API → plan shows exactly one update of `description`, apply, plan empty again; a third item with three links (one with a code span), code and bold: stored as `<a>`, `<code>`, `<strong>`, no NUL, second apply 0 operations | live API; the web UI view of SYNCTEST is the operator's | 2026-12-04 |
| Part 2: adapter | scripts/plane-sync.py turns the program blocks into the items file (status/stage table, fail-closed contradictions, priorities, repo:/stage:/milestone: labels, blocked_by from depends_on), Make targets plane-sync-plan and plane-sync-apply (PLANE_SYNC_APPROVED=yes, flock, fixed targets with :=, external source homelab-iac/tasks), tests/plane-sync.py in CI; review (review-056b) 2 should-fix + 6 nits fixed; a '/' in the external source probed on SYNCTEST (stored unchanged, second apply 0); verified as claude-worker, main 2378b9b, CI green | 2378b9b | 2026-12-04 |
| Live: HOMEL | plan 47 operations, 0 problems; apply: 16 work items, 21 labels, 10 relation sets created, 0 failed; second apply: **0 operations (16 unchanged)**; plan after it empty, so the real task descriptions round-trip through Plane's sanitiser | make plane-sync-plan / plane-sync-apply | 2026-12-04 |

## Open items

- **Alerting: implemented, not deployed** (review of a202321, item 4). The route is the platform's (vmalert →
  Alertmanager → Discord). The broker and the scheduled reconciliation push their status to VictoriaMetrics' import
  API after each run (`homelab_job_*`), and vmalert's group `automation` (`services/observability/alerts.yml`)
  alerts on 3 failures in a row or 30 minutes without a success (docs/guides/plane.md "Failure visibility and
  alerting"). Missing: applying the rules (`make observability-configure`), publishing the script
  (`make windmill-push`), installing the broker unit, and one live proof that an induced failure reaches Discord.
  The NetBox autosync timer still has no alert.

## Completion summary

_Not completed._
