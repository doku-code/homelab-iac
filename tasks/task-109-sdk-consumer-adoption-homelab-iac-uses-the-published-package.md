---
title: 'TASK-109 — SDK consumer adoption: homelab-iac uses the published packages, duplicate implementations reconciled and retired'
description: Each reusable package runs as a published artifact in an operational path of its consumer; local copies are reconciled into the library and retired or justified, with a check against reappearance
published: true
tags:
- task
- in-progress
- sdk
- adoption
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# TASK-109 — SDK consumer adoption: homelab-iac uses the published packages, duplicate implementations reconciled and retired

> **ID:** TASK-109 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [87cb803c15a6](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/87cb803c15a6a8ce26ceb218e0710a1bec38f6b1/tasks/TASK-109-sdk-consumer-adoption-homelab-iac-uses-the-published-package.md) · `tasks/TASK-109-sdk-consumer-adoption-homelab-iac-uses-the-published-package.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-109-sdk-consumer-adoption-homelab-iac-uses-the-published-package.md)
>
> **Related:** [TASK-107 — Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject](/tasks/task-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt)

## Goal

The packages the program published are what homelab-iac actually runs: for each one the intended consumer uses the published immutable artifact in an operational path, and the local copy is gone or justified.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- the adoption matrix and duplicate inventory of TASK-107 decide the order
- OpenTofu state addresses and resource ownership are preserved: adopting a published module needs a plan with no replacement; adopting a collection role needs equal rendered configuration; bootstrap and recovery paths stay independently recoverable

## Acceptance criteria

- [ ] For every reusable package: the consumer's dependency pin, the runtime path that invokes it, and evidence of an operational run; or the package is recorded as awaiting a consumer, an approved experiment, premature, obsolete or to consolidate.
- [ ] Each duplicate or diverging implementation is reconciled into the authoritative library (new release where needed), the consumer updated, behaviour shown equal or better, and the copy retired; deliberately kept recovery implementations are documented and tested.
- [ ] A proportionate automated check fails when an extracted generic implementation reappears in a consumer repository.
- [ ] No consumer is invented to improve the figures.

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
