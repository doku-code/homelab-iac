---
id: TASK-057
title: 'doku-tofu-modules: the headless-vm OpenTofu module as a versioned Git-tagged module'
summary: Move terraform/modules/headless-vm into doku-automation/doku-tofu-modules with tests and a v1.0.0 tag; homelab-iac stacks consume it by tag with a no-change plan.
type: task
status: in-progress
priority: medium
milestone: M018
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
  repo: doku-automation/doku-tofu-modules
  stage: consumer-integration
  agent: task-057-tofu (claude-worker)
  workspace: /srv/agent-work/task-057-tofu
  branch: task/task-057-tofu
  pr: doku-automation/doku-tofu-modules#1 (merged fast-forward, main a13b0a5)
  ci: passed
  artifacts:
  - git tag v1.0.0 (modules/headless-vm, modules/headless-vm-disposable)
  blockers: []
  authorization: none
  workstream: Automation SDK
---

# doku-tofu-modules: the headless-vm OpenTofu module as a versioned Git-tagged module

## Goal

Provisioning building blocks are reusable modules with versions, the first step of the provisioning SDK.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Acceptance criteria

- [ ] Module with `tofu test` (mocked provider), examples, README, CHANGELOG; PR CI runs fmt/validate/test
- [ ] Tag v1.0.0; the deploy-runner root uses `git::…?ref=v1.0.0` and its plan shows no changes (state addresses preserved)
- [ ] Consumer authentication to the private repository documented and working in CI

## Verification

Commands are fixed when the work is assigned; the release and consumer checks are run by the lead.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Module moved unchanged | lead diff: resource body, variables and output identical to terraform/modules/headless-vm (split into versions.tf/outputs.tf); disposable variant differs only by prevent_destroy | doku-tofu-modules a13b0a5 | 2026-12-04 |
| Independent review (review-057) | 2 blocking (checkout unpinned, release not limited to main), 4 should-fix (tag name interpolated into shell, consumer authentication, drift check ignoring .tofu/.tf.json, exact provider pin), 4 nits; fixed in a71bef0..a13b0a5 except consumer authentication (operator decision) and the provider range (planned for 2.0.0) | review report | 2026-12-04 |
| Lead verification and release | scripts/ci-checks.sh PASS as claude-worker (fmt, validate, tofu test incl. a destroy that fails if prevent_destroy returns); `ci / checks` success; merged fast-forward; protected tags; v1.0.0 tagged | Forgejo | 2026-12-04 |
| v1.1.0 | optional `description` input in headless-vm and headless-vm-disposable (default null: a v1.0.0 consumer plans unchanged; at most 8192 UTF-8 bytes); independent review no blocker; doku-tofu-modules#2 merged fast-forward, tag v1.1.0 on 5b913eb, release job green | ci-checks: headless-vm 9 passed, headless-vm-disposable 11 passed, drift PASS (as claude-worker in a fresh clone) | 2026-12-04 |

## Completion summary

_Not completed._
