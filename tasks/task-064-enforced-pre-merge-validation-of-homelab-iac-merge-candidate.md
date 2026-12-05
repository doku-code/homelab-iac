---
title: TASK-064 — Enforced pre-merge validation of homelab-iac merge candidates
description: One lead integration command runs the complete Validate suite on the exact merge candidate and refuses to merge or push on any failure; a pre-push hook enforces it for main.
published: true
tags:
- task
- in-progress
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-064 — Enforced pre-merge validation of homelab-iac merge candidates

> **ID:** TASK-064 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [32c6b61ff1ca](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/32c6b61ff1ca8d7e6a4cd77e55ae94cecca3daf7/tasks/TASK-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate.md) · `tasks/TASK-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate.md)
>
> **Related:** [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv)

## Goal

A homelab-iac merge candidate reaches `main` only after the complete validation suite has passed on that exact commit, run as the unprivileged worker account; any failure stops the chain before a merge or push.


## Context

Relevant documents, prior decisions and existing implementations to reuse:

-

## Acceptance criteria

- [ ] `scripts/merge-gate.sh` runs every applicable step of the workflows that run on a push to `main`, parsed from them, with a tested skip-list
- [ ] `scripts/lead-integrate.sh` is the one integration path: merge, indexes, gate as claude-worker, stamp, fast-forward and push only on success
- [ ] A pre-push hook refuses an unstamped push to `main`; the emergency bypass is logged
- [ ] `make` with no target no longer recreates the venv
- [ ] Tests offline in CI; the orchestration guide describes the path; the lead uses it for every integration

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
