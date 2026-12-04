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
related_implementations:
- services/renovate/cronjob.yaml
- services/renovate/config.js
- services/renovate/kustomization.yaml
- services/argocd/apps/renovate.yaml
- renovate.json
- Makefile
related_tests:
- tests/renovate.py
- tests/argocd.py
tests_justification: ''
verification_commands:
- .venv/bin/python tests/renovate.py
- .venv/bin/python tests/argocd.py
- make docs-maps && make wiki-check
evidence: []
program:
  repo: Homelab/homelab-iac + doku-platform/renovate-config
  stage: review
  agent: task-054-renovate (claude-worker session 00ea26c9)
  workspace: /srv/agent-work/task-054-renovate
  branch: task/task-054-renovate
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - 'bot account doku-renovate and its token at store path /renovate: operator (admin-scoped Forgejo access)'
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
| `tests/renovate.py` | CronJob (Forbid, no retry, no automount, digest pin, token only from the Secret), `config.js` (repositories, onboarding, host rules, no secret), Argo CD application, Make guards, `renovate.json` (OpenTofu/legacy roots from the lock files, annotated Ansible pins), no automerge | `make renovate-check` | pass (2026-12-04, worker clone) |
| `tests/argocd.py` | the new application and its namespace in the `platform` project | `make argocd-check` | pass (2026-12-04, worker clone) |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Image digest of `ghcr.io/renovatebot/renovate:45.14.1` | `sha256:31c4c39e…7a7` (OCI index, amd64 and arm64), image user 12021 | ghcr.io manifest, body hashed locally | 2026-12-04 |
| `renovate-config-validator --strict` (45.14.1) | pass: `services/renovate/config.js` (global, synthetic token), `renovate.json` (`--no-global`) | worker run | 2026-12-04 |
| Regex manager on the annotated Ansible pins (Renovate 45.14.1 code) | 6 dependencies extracted: k3s (2 files), OpenTofu, Traefik, cloudflared, Authentik | worker run | 2026-12-04 |
| Offline tests | `tests/renovate.py`, `tests/argocd.py`, role tests (k3s-cluster, edge, authentik, deploy-runner) pass | worker run | 2026-12-04 |
| Scheduled run, real pull request, no merge | not verified (needs the bot token and the cluster; lead) | | |

## Completion summary

_Not completed._
