---
title: 'TASK-108 — Engineering quality contract: ownership of documentation and tasks, SDK maturity lifecycle, recurring assurance'
description: One ADR and the project instructions state who owns what (Git, Wiki.js, OpenProject), the six maturity stages of a package, the release, README and PR standards, and the review cadence
published: true
tags:
- task
- planned
- conventions
- adr
- documentation
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# TASK-108 — Engineering quality contract: ownership of documentation and tasks, SDK maturity lifecycle, recurring assurance

> **ID:** TASK-108 · **Type:** task · **Status:** planned · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [e4417b87df33](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/e4417b87df3355704bc2fe084cf297ffe7a32c85/tasks/TASK-108-engineering-quality-contract-ownership-of-documentation-and.md) · `tasks/TASK-108-engineering-quality-contract-ownership-of-documentation-and.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-108-engineering-quality-contract-ownership-of-documentation-and.md)
>
> **Related:** [TASK-107 — Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject](/tasks/task-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt)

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
