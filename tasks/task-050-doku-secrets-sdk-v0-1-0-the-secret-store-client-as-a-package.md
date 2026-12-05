---
title: 'TASK-050 — doku-secrets-sdk v0.1.0: the secret-store client as a package'
description: scripts/secrets.py becomes the doku-secrets Python package with a CLI, offline tests, PR CI and a tag release to the doku-automation PyPI registry.
published: true
tags:
- task
- completed
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-050 — doku-secrets-sdk v0.1.0: the secret-store client as a package

> **ID:** TASK-050 · **Type:** task · **Status:** completed · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [9d2ad357bb91](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/9d2ad357bb9166d2de20370bae6d851b61457b4f/tasks/TASK-050-doku-secrets-sdk-v0-1-0-the-secret-store-client-as-a-package.md) · `tasks/TASK-050-doku-secrets-sdk-v0-1-0-the-secret-store-client-as-a-package.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-050-doku-secrets-sdk-v0-1-0-the-secret-store-client-as-a-package.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv)

## Goal

The secret-store client that every DokuLab automation uses is an independently versioned package, with no homelab-specific defaults.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

## Acceptance criteria

- [ ] Package `doku-secrets` (import `doku_secrets`, console script `doku-secrets`) reproduces the behaviour of `scripts/secrets.py` for the phase and recovery stores: explicit store selection, no default, no fallback
- [ ] Environment values (Phase host, app, environment, bootstrap paths, recovery bundle path) are configuration, not code defaults
- [ ] Infisical support dropped (Phase replaced it; homelab-iac keeps its own until TASK adoption)
- [ ] Offline tests with fake `phase`/`age` binaries cover run, set, verify, recovery export and refusal paths; secrets never reach argv or logs
- [ ] README (install from the Forgejo PyPI registry, usage, configuration), AGENTS.md, CHANGELOG, pyproject with hatchling or setuptools, SemVer
- [ ] `.forgejo/workflows`: PR validation (lint, tests, build) and a `v*` tag release that publishes wheel and sdist
- [ ] v0.1.0 published and installed with pip from the registry in a clean venv (lead verifies)

## Verification

Commands are fixed when the work is assigned; the release and consumer checks are run by the lead.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Worker result | 5 commits (aae854c): package, offline tests, CI and release workflows, README/AGENTS/CHANGELOG | branch `task/TASK-050-doku-secrets` | 2026-12-04 |
| Lead verification (fresh clone, run as claude-worker) | `ruff check`, `ruff format --check` clean; `pytest`: 39 passed; `python -m build`: sdist and wheel 0.1.0 | | 2026-12-04 |
| Independent review (review-050) | 2 blocking (secret echoed in input-line errors; checkout not pinned), 3 should-fix (twine beside test tools; any v* tag publishes; plaintext import file in /tmp), 4 nits; all fixed in c4d1060..d161b01 | review report | 2026-12-04 |
| Lead re-verification (fresh clone, as claude-worker) | ruff clean; pytest 44 passed; build ok; a base64 token piped to `set` yields only "standard input line 1 is not KEY=VALUE" | | 2026-12-04 |
| CI and merge | `ci / test` success on d161b01; PR #1 merged fast-forward; protected tags `v*` (doku-code only) | Forgejo | 2026-12-04 |
| Publication and adoption | 0.1.0 published to the doku-automation registry (wheel and sdist hashes pinned in requirements-doku.txt); consumed by scripts/secrets.py (TASK-051) | requirements-doku.txt | 2026-12-04 |
| Publication | tag v0.1.0 on d161b01 (main, CI green); release job published by doku-ci through the org secrets; wheel and sdist in the registry | anonymous install as claude-worker in a clean venv from the Forgejo index only: `doku-secrets --version` 0.1.0, import ok; downloaded wheel digest equals the index digest | 2026-12-04 |
| Renovate | first dependency pull request doku-secrets-sdk#3 (doku-renovate: pin test tools build, pytest, ruff), CI green, reviewed and merged fast-forward (main 2895b91) | merged | 2026-12-04 |
| Completion | published 0.1.0, consumed by homelab-iac through requirements-doku.txt (hash-pinned) and scripts/secrets.py; TASK-051 completed with a live autosync cycle | TASK-051 | 2026-12-04 |

## Completion summary

doku-secrets 0.1.0 is published to the doku-automation registry and consumed by homelab-iac: `scripts/secrets.py` delegates Phase and the recovery bundle to it, installed hash-pinned (TASK-051, completed). Triaged for Plane on 2026-12-04.
