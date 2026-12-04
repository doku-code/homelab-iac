---
title: 'TASK-057 — doku-tofu-modules: the headless-vm OpenTofu module as a versioned Git-tagged module'
description: Move terraform/modules/headless-vm into doku-automation/doku-tofu-modules with tests and a v1.0.0 tag; homelab-iac stacks consume it by tag with a no-change plan.
published: true
tags:
- task
- planned
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-057 — doku-tofu-modules: the headless-vm OpenTofu module as a versioned Git-tagged module

> **ID:** TASK-057 · **Type:** task · **Status:** planned · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-057-doku-tofu-modules-the-headless-vm-opentofu-module-as-a-versi.md)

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
| | not verified | | |

## Completion summary

_Not completed._
