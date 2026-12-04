---
title: 'TASK-050 — doku-secrets-sdk v0.1.0: the secret-store client as a package'
description: scripts/secrets.py becomes the doku-secrets Python package with a CLI, offline tests, PR CI and a tag release to the doku-automation PyPI registry.
published: true
tags:
- task
- in-progress
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-050 — doku-secrets-sdk v0.1.0: the secret-store client as a package

> **ID:** TASK-050 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-050-doku-secrets-sdk-v0-1-0-the-secret-store-client-as-a-package.md)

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
| | not verified | | |

## Completion summary

_Not completed._
