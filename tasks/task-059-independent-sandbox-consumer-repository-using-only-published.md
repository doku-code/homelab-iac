---
title: TASK-059 — Independent sandbox consumer repository using only published artifacts
description: doku-platform/dokulab-sandbox provisions and configures disposable resources with pinned SDK packages and module tags, without importing homelab-iac.
published: true
tags:
- task
- planned
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-059 — Independent sandbox consumer repository using only published artifacts

> **ID:** TASK-059 · **Type:** task · **Status:** planned · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-059-independent-sandbox-consumer-repository-using-only-published.md)

## Goal

Prove the SDKs are usable outside homelab-iac.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

## Acceptance criteria

- [ ] Repository with its own CI installing only published packages and tags
- [ ] One disposable VM cycle from the sandbox repository
- [ ] No path or file of homelab-iac referenced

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
