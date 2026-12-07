---
id: TASK-110
title: "Shared engineering toolkit: repository archetypes, document templates, release notes and pull request conventions, versioned and adopted"
summary: "The smallest versioned toolkit that initializes and checks repositories, renders templates and assembles release notes, adopted by homelab-iac and the SDK repositories"
type: task
status: planned
priority: high
milestone: M027
created: 2026-12-07
updated: 2026-12-07
tags:
- toolkit
- conventions
- release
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
- '2026-12-07 state as found: nothing existed; sdk_release_check.py lives in four copies with three contents (homelab-iac and the three Python SDK repositories); the three Python SDKs have five tags and no release page; no repository has a SECURITY.md or a pull request template. Started: repository doku-engineering seeded locally (not on Forgejo yet), worker clone and brief for the first increment (decision record, release-notes, the one release-check, repo-check with a drift baseline, templates). Topics set on the seven repositories and the missing description of homelab-iac through Forgejo''s API'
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

# Shared engineering toolkit: repository archetypes, document templates, release notes and pull request conventions, versioned and adopted

## Goal

Repository initialization, convention checks, document templates and release-note assembly are deterministic operations of one small versioned toolkit, used by the repositories, instead of work each agent redoes.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- decide from the audit whether this is a new repository (working name doku-engineering-toolkit) or an extension of an existing tooling repository; reuse the harness's templates and checks, the existing repository initialization, and mature Markdown, link and changelog tools
- archetypes: Python SDK, Ansible collection, OpenTofu modules, OCI runtime images, infrastructure composition, engineering tooling, operational workflow package, sandbox consumer

## Acceptance criteria

- [ ] The decision (new or existing repository, which existing tools are reused) is recorded with its reasons.
- [ ] Archetypes and document templates exist; a repository records the template version applied; drift is detected, an update previewed and applied without overwriting human-written content.
- [ ] Release preparation assembles the release page from structured change entries: no release whose description only points at the changelog; existing poor descriptions are corrected from verified history without touching tags or artifacts.
- [ ] Pull request templates by size and risk.
- [ ] Published versions, pinned by consumers, proposed by Renovate; adopted by homelab-iac and at least one published SDK first, then the others, each by a reviewed change.
- [ ] The toolkit passes the same maturity lifecycle as any other package.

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
