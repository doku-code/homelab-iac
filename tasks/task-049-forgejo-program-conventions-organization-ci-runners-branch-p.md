---
title: 'TASK-049 — Forgejo program conventions: organization CI runners, branch protection, package and bot credentials'
description: CI runners for the new organizations, protected main with required checks, package publish and read credentials, the Renovate bot account.
published: true
tags:
- task
- planned
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-049 — Forgejo program conventions: organization CI runners, branch protection, package and bot credentials

> **ID:** TASK-049 · **Type:** task · **Status:** planned · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-049-forgejo-program-conventions-organization-ci-runners-branch-p.md)

## Goal

Every program repository validates pull requests and publishes releases with native Forgejo mechanisms, and consumers can install private packages, without any agent holding the operator's credentials.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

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
| | not verified | | |

## Completion summary

_Not completed._
