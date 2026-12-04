---
title: 'TASK-051 — homelab-iac adopts doku-secrets: scripts/secrets.py becomes a thin consumer of the pinned package'
description: homelab-iac installs doku-secrets at an exact version from the private registry and keeps its command line and Make targets working unchanged.
published: true
tags:
- task
- planned
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-051 — homelab-iac adopts doku-secrets: scripts/secrets.py becomes a thin consumer of the pinned package

> **ID:** TASK-051 · **Type:** task · **Status:** planned · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-051-homelab-iac-adopts-doku-secrets-scripts-secrets-py-becomes-a.md)

## Goal

The authoritative consumer uses the published package without changing any operator command.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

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
