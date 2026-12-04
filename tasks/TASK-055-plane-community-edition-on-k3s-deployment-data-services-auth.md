---
id: TASK-055
title: 'Plane Community Edition on k3s: deployment, data services, authentication and backups'
summary: 'Plane CE in k3s via Argo CD: shared PostgreSQL if supported, cache, RabbitMQ and S3 placed and sized, Traefik route, CE sign-in, verified backup.'
type: task
status: in-progress
priority: high
milestone: M017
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
  repo: Homelab/homelab-iac
  stage: implementation
  agent: task-055-plane (claude-worker session f6ed41bf)
  workspace: /srv/agent-work/task-055-plane
  branch: task/task-055-plane
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - research report (plane-research) pending
  authorization: 'granted 2026-12-04: operator''s decision (Plane in k3s, not recovery-critical)'
---

# Plane Community Edition on k3s: deployment, data services, authentication and backups

## Goal

The operator and the agents have a working Plane instance that survives restarts and can be restored.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Acceptance criteria

- [ ] Chart and versions pinned; components and resources fit the cluster's memory headroom (measured before and after)
- [ ] Database on the shared PostgreSQL (role, database, TLS) or the documented reason it cannot be
- [ ] Cache, RabbitMQ and object storage placement decided and recorded with persistence
- [ ] Name and route through Traefik; supported CE sign-in; Authentik entry only if CE supports it (ADR-017 exception otherwise)
- [ ] Backup of database and object storage taken and a restore test recorded
- [ ] Offline test for the manifests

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
