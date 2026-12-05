---
title: 'TASK-057 — doku-tofu-modules: the headless-vm OpenTofu module as a versioned Git-tagged module'
description: Move terraform/modules/headless-vm into doku-automation/doku-tofu-modules with tests and a v1.0.0 tag; homelab-iac stacks consume it by tag with a no-change plan.
published: true
tags:
- task
- in-progress
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-057 — doku-tofu-modules: the headless-vm OpenTofu module as a versioned Git-tagged module

> **ID:** TASK-057 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [9d2ad357bb91](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/9d2ad357bb9166d2de20370bae6d851b61457b4f/tasks/TASK-057-doku-tofu-modules-the-headless-vm-opentofu-module-as-a-versi.md) · `tasks/TASK-057-doku-tofu-modules-the-headless-vm-opentofu-module-as-a-versi.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-057-doku-tofu-modules-the-headless-vm-opentofu-module-as-a-versi.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [TASK-049 — Forgejo program conventions: organization CI runners, branch protection, package and bot credentials](/tasks/task-049-forgejo-program-conventions-organization-ci-runners-branch-p)

## Goal

Provisioning building blocks are reusable modules with versions, the first step of the provisioning SDK.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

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
