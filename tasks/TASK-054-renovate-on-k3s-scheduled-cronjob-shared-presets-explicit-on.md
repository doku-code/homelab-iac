---
id: TASK-054
title: 'Renovate on k3s: scheduled CronJob, shared presets, explicit onboarding, pull requests only'
summary: Renovate as a k3s CronJob (Forbid) from homelab-iac, bot token from Phase, presets in doku-platform/renovate-config, explicit onboarding, PRs only.
type: task
status: in-progress
priority: high
milestone: M017
created: 2026-12-04
updated: 2026-12-04
tags:
- program
depends_on:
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
  repo: Homelab/homelab-iac + doku-platform/renovate-config
  stage: implementation
  agent: task-054-renovate (claude-worker session 00ea26c9)
  workspace: /srv/agent-work/task-054-renovate
  branch: task/task-054-renovate
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-04: operator''s decision (Renovate on k3s, bot identity, Phase)'
---

# Renovate on k3s: scheduled CronJob, shared presets, explicit onboarding, pull requests only

## Goal

Every onboarded DokuLab repository receives dependency update pull requests from one centrally configured Renovate.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Acceptance criteria

- [ ] `services/renovate` (CronJob, ConfigMap, ExternalSecret or equivalent from Phase, no Docker socket), Argo CD application, image pinned by digest
- [ ] `doku-platform/renovate-config`: `default.json` preset (no automerge, labels, schedule, pinDigests, lockFileMaintenance, OpenTofu registry, argocd/regex managers) and the explicit repository list
- [ ] Onboarded: homelab-iac, doku-secrets-sdk, doku-netbox-sdk, renovate-config
- [ ] One scheduled run observed; at least one real update pull request opened in Forgejo; no merge performed by Renovate
- [ ] Offline test for the manifests (`tests/renovate.py`)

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
