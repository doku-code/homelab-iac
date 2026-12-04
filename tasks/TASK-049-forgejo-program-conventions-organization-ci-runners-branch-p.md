---
id: TASK-049
title: 'Forgejo program conventions: organization CI runners, branch protection, package and bot credentials'
summary: CI runners for the new organizations, protected main with required checks, package publish and read credentials, the Renovate bot account.
type: task
status: in-progress
priority: critical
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
related_implementations:
- ansible/playbooks/configure-ci-runner.yml
- Makefile
related_tests:
- tests/ci-runner.py
tests_justification: ''
verification_commands: []
evidence: []
program:
  repo: forgejo (doku-automation, doku-platform) + homelab-iac
  stage: implementation
  agent: lead
  workspace: ''
  branch: main
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - 'routine doku-code token: Forgejo refuses to mint tokens with token auth (password only); the operator creates it, then the superadmin token can be revoked'
  authorization: 'granted 2026-12-04: ADR-021 (bot account and tokens for approved services)'
  workstream: Engineering Platform
---

# Forgejo program conventions: organization CI runners, branch protection, package and bot credentials

## Goal

Every program repository validates pull requests and publishes releases with native Forgejo mechanisms, and consumers can install private packages, without any agent holding the operator's credentials.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Acceptance criteria

- [ ] Organization runner registrations for doku-automation and doku-platform in `ci_runner_connections`, configured on ci-runner-01 (`make ci-runner-configure`), a workflow run observed in each organization
- [ ] Protected `main` in every program repository: pull request required, required status checks, no force push
- [ ] Organization Actions secret for package publication (bot token, write:package) and a package read token in Phase (`/forgejo-packages`) used by homelab-iac and CI
- [ ] Bot accounts `doku-renovate` and `doku-ci` exist with the smallest scopes; tokens only in Phase; none in Git
- [ ] Conventions recorded in ARCH-dokulab-program (repository checklist)

## Verification

Commands are fixed when the work is assigned; the release and consumer checks are run by the lead.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Organization runner registrations | `POST /orgs/{doku-automation,doku-platform}/actions/runners`, UUID/token piped into Phase `/forgejo-runner/connections` (never printed); `make ci-runner-configure`: ok=37 changed=3 failed=0; both runners `idle` (online) in Forgejo | `.local/ci-runner-configure-task049.log` | 2026-12-04 |
| Protected main | branch protection `main` (no direct push, block on rejected reviews, dismiss stale approvals, block outdated branch) on doku-secrets-sdk, doku-netbox-sdk, renovate-config; required checks added once CI exists | Forgejo API | 2026-12-04 |
| Lost registrations | a quoting error lost the first two registrations' credentials before storage (nothing printed); both runner records deleted and recreated | | 2026-12-04 |
| Bot accounts | `doku-renovate` (write:repository, write:issue, read:organization, read:user, read:package; token at Phase /renovate) and `doku-ci` (write:package; /forgejo-bots PACKAGE_PUBLISH_USER/TOKEN) created through the admin API with random passwords that were never stored; tokens minted as the bots and piped into Phase, never printed. Teams `renovate` (doku-automation, doku-platform: code/pulls/issues write, packages/releases read), `publishers` (doku-automation: packages write, code read); doku-renovate write collaborator on homelab-iac. Org secrets PACKAGE_PUBLISH_USER/TOKEN on doku-automation (read only by v* release jobs). doku-plane-sdk got main and v* tag protection like the other SDKs | 18/18 positive and negative access tests passed (renovate: write on the 4 onboarded repositories, cannot push main of any, no admin API, cannot create repositories or change org settings, sees no private repository; ci: reads org packages, cannot write code, no admin, no user scope, cannot read secrets) | 2026-12-04 |
| Visibility | doku-automation and doku-platform public after the history audit (ARCH-dokulab-program, "Visibility and licensing policy") | anonymous clone 200, anonymous push 401 | 2026-12-04 |

## Completion summary

_Not completed._
