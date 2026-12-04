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
  stage: publication
  agent: task-050-secrets (claude-worker session 77ae1911)
  workspace: /srv/agent-work/task-050-secrets
  branch: task/TASK-050-doku-secrets
  pr: doku-automation/doku-secrets-sdk#1 (merged fast-forward, main d161b01)
  ci: passed
  artifacts: []
  blockers:
  - 'publishing: release job needs PACKAGE_PUBLISH_USER/TOKEN of the bot doku-ci (operator: admin-scoped Forgejo access)'
  - 'consumption: the organization is private, so homelab-iac validation CI (no credentials) cannot install from its registry (operator decision: organization visibility)'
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
| Worker result | 5 commits (aae854c): package, offline tests, CI and release workflows, README/AGENTS/CHANGELOG | branch `task/TASK-050-doku-secrets` | 2026-12-04 |
| Lead verification (fresh clone, run as claude-worker) | `ruff check`, `ruff format --check` clean; `pytest`: 39 passed; `python -m build`: sdist and wheel 0.1.0 | | 2026-12-04 |
| Independent review (review-050) | 2 blocking (secret echoed in input-line errors; checkout not pinned), 3 should-fix (twine beside test tools; any v* tag publishes; plaintext import file in /tmp), 4 nits; all fixed in c4d1060..d161b01 | review report | 2026-12-04 |
| Lead re-verification (fresh clone, as claude-worker) | ruff clean; pytest 44 passed; build ok; a base64 token piped to `set` yields only "standard input line 1 is not KEY=VALUE" | | 2026-12-04 |
| CI and merge | `ci / test` success on d161b01; PR #1 merged fast-forward; protected tags `v*` (doku-code only) | Forgejo | 2026-12-04 |
| Publication and adoption | not verified | | |

## Completion summary

_Not completed._
