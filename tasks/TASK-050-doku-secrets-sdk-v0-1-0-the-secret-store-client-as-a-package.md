---
id: TASK-050
title: 'doku-secrets-sdk v0.1.0: the secret-store client as a package'
summary: scripts/secrets.py becomes the doku-secrets Python package with a CLI, offline tests, PR CI and a tag release to the doku-automation PyPI registry.
type: task
status: in-progress
priority: high
milestone: M018
created: 2026-12-04
updated: 2026-12-04
tags:
- program
depends_on: []
related:
- ARCH-dokulab-program
- ADR-021
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence: []
program:
  repo: doku-automation/doku-secrets-sdk
  stage: implementation
  agent: task-050-secrets (claude-worker session 77ae1911)
  workspace: /srv/agent-work/task-050-secrets
  branch: task/task-050-secrets
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: none
---

# doku-secrets-sdk v0.1.0: the secret-store client as a package

## Goal

The secret-store client that every DokuLab automation uses is an independently versioned package, with no homelab-specific defaults.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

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
