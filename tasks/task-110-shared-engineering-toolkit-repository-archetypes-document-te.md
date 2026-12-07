---
title: 'TASK-110 — Shared engineering toolkit: repository archetypes, document templates, release notes and pull request conventions, versioned and adopted'
description: The smallest versioned toolkit that initializes and checks repositories, renders templates and assembles release notes, adopted by homelab-iac and the SDK repositories
published: true
tags:
- task
- planned
- toolkit
- conventions
- release
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# TASK-110 — Shared engineering toolkit: repository archetypes, document templates, release notes and pull request conventions, versioned and adopted

> **ID:** TASK-110 · **Type:** task · **Status:** planned · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [e4417b87df33](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/e4417b87df3355704bc2fe084cf297ffe7a32c85/tasks/TASK-110-shared-engineering-toolkit-repository-archetypes-document-te.md) · `tasks/TASK-110-shared-engineering-toolkit-repository-archetypes-document-te.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-110-shared-engineering-toolkit-repository-archetypes-document-te.md)
>
> **Related:** [TASK-107 — Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject](/tasks/task-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt) · [TASK-108 — Engineering quality contract: ownership of documentation and tasks, SDK maturity lifecycle, recurring assurance](/tasks/task-108-engineering-quality-contract-ownership-of-documentation-and)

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
