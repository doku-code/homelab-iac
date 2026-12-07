---
title: TASK-090 — helm in the CI base image and the merge gate's tools, so the chart-render checks run everywhere
description: The chart-render checks of the Plane, Wiki.js and observability tests print SKIPPED or fail outside the workstation because neither the CI base image nor the gate's verified tools carry helm; add it pinned by version and checksum and make those case…
published: true
tags:
- task
- planned
- ci
- merge-gate
- helm
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-090 — helm in the CI base image and the merge gate's tools, so the chart-render checks run everywhere

> **ID:** TASK-090 · **Type:** task · **Status:** planned · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [2f929fe6d19b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2f929fe6d19bf0c8d5a181578d5e8cc933a4f3d3/tasks/TASK-090-helm-in-the-ci-base-image-and-the-merge-gate-s-tools-so-the.md) · `tasks/TASK-090-helm-in-the-ci-base-image-and-the-merge-gate-s-tools-so-the.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-090-helm-in-the-ci-base-image-and-the-merge-gate-s-tools-so-the.md)
>
> **Related:** [TASK-064 — Enforced pre-merge validation of homelab-iac merge candidates](/tasks/task-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate) · [TASK-078 — General-purpose runner pool: ci-runner-02 on pve-lab through IaC, shared label, tuned capacity on ci-runner-01](/tasks/task-078-general-purpose-runner-pool-ci-runner-02-on-pve-lab-through) · [TASK-079 — CI runtime images and caching: prebuilt, digest-pinned tools instead of per-run installation](/tasks/task-079-ci-runtime-images-and-caching-prebuilt-digest-pinned-tools-i)

## Goal

The checks that render a Helm chart run in Validate, in the merge gate and on the workstation alike, instead of only where helm happens to be installed.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Found on 2026-12-05 while integrating the first gated batch: Validate's environment in CI and in the merge gate has no helm, the workstation's has. `tests/plane.py` (rendered manifests, explicit Secrets, the chart's own MinIO `envFrom` against the patch that pins it) and `tests/wiki.py` (chart rendering) print SKIPPED there; `tests/observability.py` needs helm by design and is not part of Validate.
- The CI base image: `services/ci-images/base` (TASK-078, TASK-079). The gate's verified tools: `/opt/merge-gate-tools`, listed in `scripts/merge-gate-steps.py` and installed by the `agent_worker` role (TASK-064).
- A check that only runs on one machine hid a real failure once already (the harness installed in the workstation's environment, TASK-064 evidence).

## Acceptance criteria

- [ ] helm is in the CI base image, pinned by version and SHA-256, tracked by Renovate.
- [ ] helm is among the merge gate's verified tools, pinned the same way, and the gate's tool check covers it.
- [ ] The chart-render cases of `tests/plane.py` and `tests/wiki.py` fail instead of printing SKIPPED when helm is declared present for the environment; the skip stays only where helm is declared absent, with its SKIPPED line.
- [ ] The charts are rendered from what the repository pins (no network fetch of an unpinned chart in the steps unit); what the steps unit may reach is stated.
- [ ] The count of skipped cases in a gate run drops accordingly and is recorded in the task evidence.

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
```

## Tests

Tests added or updated for this change (paths also listed in `related_tests`):

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._
