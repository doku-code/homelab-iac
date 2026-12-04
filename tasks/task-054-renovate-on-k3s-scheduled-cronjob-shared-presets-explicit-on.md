---
title: 'TASK-054 — Renovate on k3s: scheduled CronJob, shared presets, explicit onboarding, pull requests only'
description: Renovate as a k3s CronJob (Forbid) from homelab-iac, bot token from Phase, presets in doku-platform/renovate-config, explicit onboarding, PRs only.
published: true
tags:
- task
- in-progress
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-054 — Renovate on k3s: scheduled CronJob, shared presets, explicit onboarding, pull requests only

> **ID:** TASK-054 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-054-renovate-on-k3s-scheduled-cronjob-shared-presets-explicit-on.md)

## Goal

Every onboarded DokuLab repository receives dependency update pull requests from one centrally configured Renovate.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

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
