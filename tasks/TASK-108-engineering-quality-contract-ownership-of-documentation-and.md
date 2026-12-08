---
id: TASK-108
title: "Engineering quality contract: ownership of documentation and tasks, SDK maturity lifecycle, recurring assurance"
summary: "One ADR and the project instructions state who owns what (Git, Wiki.js, OpenProject), the six maturity stages of a package, the release, README and PR standards, and the review cadence"
type: task
status: in-progress
priority: high
milestone: M027
created: 2026-12-07
updated: 2026-12-08
tags:
- conventions
- adr
- documentation
depends_on:
- TASK-107
related: []
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-07 first part: the registry of the program document carries a maturity table (implemented, reviewed, merged, published, adopted, operationally verified, duplicates retired) per capability, reconciled against Forgejo''s API, the pins and imports of this repository and that day''s runs; the facts as read are kept by the lead. Open: the decision record, the standards with their checks, the recurring assurance'
program:
  repo: homelab-iac
  stage: implementation
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: "granted 2026-12-07: the operator's directive 'Post-Migration Engineering Assurance, Shared Engineering Standards and Performance Optimization' and ADR-021 (routine engineering; read-only audit first; no destructive cleanup, no change to the operator's own agent harness upstream, approval boundaries unchanged)"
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

# Engineering quality contract: ownership of documentation and tasks, SDK maturity lifecycle, recurring assurance

## Goal

One short, enforceable statement of the engineering quality contract, in the documents that already govern the program, so that no agent invents its own conventions.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- ADR-021 (standing authorization), the program roadmap, `AGENTS.md`: extended, not duplicated
- ownership: Git and Forgejo for technical documentation, code, changelogs, releases; Wiki.js as the portal that presents what Git publishes; OpenProject for tasks after the verified cutover (TASK-097)

## Acceptance criteria

- [ ] An ADR records documentation and task ownership (Git, Wiki.js, OpenProject) and that no document has two editable copies.
- [ ] The SDK maturity lifecycle (implemented, reviewed, published, adopted, operationally verified, duplicate retired or justified) is in the program roadmap, and the registry shows each package's stage with its evidence.
- [ ] Standards for README, package metadata, release notes, pull request descriptions, CI reports, benchmarks, operational acceptance and deprecation are stated once, each with the check that enforces it or the statement that none exists yet.
- [ ] Recurring assurance: what is checked at every pull request, release and milestone, and the periodic cross-repository review (about every two weeks of active work), using scheduled deterministic checks before any agent review.
- [ ] The operator's own agent harness upstream is not modified.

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
