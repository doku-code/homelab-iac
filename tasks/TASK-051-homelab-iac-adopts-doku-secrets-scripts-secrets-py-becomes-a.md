---
id: TASK-051
title: 'homelab-iac adopts doku-secrets: scripts/secrets.py becomes a thin consumer of the pinned package'
summary: homelab-iac installs doku-secrets at an exact version from the private registry and keeps its command line and Make targets working unchanged.
type: task
status: planned
priority: high
milestone: M021
created: 2026-12-04
updated: 2026-12-04
tags:
- program
depends_on:
- TASK-050
- TASK-049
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
  repo: Homelab/homelab-iac
  stage: planned
  agent: ''
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: none
---

# homelab-iac adopts doku-secrets: scripts/secrets.py becomes a thin consumer of the pinned package

## Goal

The authoritative consumer uses the published package without changing any operator command.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Acceptance criteria

- [ ] `requirements-controller.txt` pins `doku-secrets==X.Y.Z` with the registry as an extra index; credentials from Phase, never in Git
- [ ] `scripts/secrets.py` delegates to the package and keeps the homelab configuration (paths, host) as data
- [ ] `tests/secrets.py` and every Make target using it pass; one real read-only `secrets.py run` observed
- [ ] Validate CI on main passes with the package installed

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
