---
id: TASK-111
title: Documentation publication to Wiki.js from every repository and the Forgejo external wiki links
summary: "One-way publication of Git documentation into owned Wiki.js namespaces with provenance, dry run and freshness checks, navigation by topic, and each repository's Wiki tab pointing at its section"
type: task
status: in-progress
priority: high
milestone: M027
created: 2026-12-07
updated: 2026-12-07
tags:
- wikijs
- forgejo
- documentation
depends_on:
- TASK-107
- TASK-108
related: []
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-07 delivered by the worker and reviewed twice (opus, high effort; findings .local/reviews/111-wiki-r2-findings.md): round 1 eleven items, all fixed; round 2 verdict merge, two minors and three nits, fixed (worker head a655fa4c). Offline: the 70 test scripts pass on the candidate that merges it. Not run live yet: windmill-push with the freshness check, wiki-status, the one-time plane-sync apply that restores the descriptions, the external-wiki plan and apply on the repositories (an administrator token of Forgejo is needed), the rollback on one repository. ADR-029 is proposed, the operator''s acceptance is open.'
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

# Documentation publication to Wiki.js from every repository and the Forgejo external wiki links

## Goal

Wiki.js is where a person reads DokuLab's documentation, every page of it published from Git with its source and revision, and each repository's Wiki tab leads to its section.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- TASK-029 and the existing `harness-wiki-publish` workflow publish homelab-iac's documents to the Forgejo wiki today; Wiki.js is deployed: inspect its version and what its storage and API support before designing
- the Forgejo external wiki URL is a link only; publication credentials are scoped, in Phase, used by trusted workflows after merge; a public repository's users must not need a private service

## Acceptance criteria

- [ ] Publication adapter (the smallest that works with the installed Wiki.js): owned namespaces per repository, dry run and preview, idempotent, renames and removals handled, provenance (repository, commit, verification date as recorded, never invented), freshness check, failures visible and retried, ordinary builds not blocked.
- [ ] Navigation by topic (infrastructure, Proxmox, network and DNS, storage, Kubernetes and GitOps, data services, applications, SDKs, procedures, security, backup and recovery, engineering, CI, troubleshooting); planned and deployed states distinguishable; task registries and generated bulk not published.
- [ ] Every participating repository's Wiki tab is its external wiki link, set through the Forgejo API; useful built-in wiki content reconciled first; private documentation not exposed through public links, public packages keep public documentation.
- [ ] Recovery does not depend on Wiki.js: the documents remain readable from Git.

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
