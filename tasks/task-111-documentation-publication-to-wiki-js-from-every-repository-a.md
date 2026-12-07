---
title: TASK-111 — Documentation publication to Wiki.js from every repository and the Forgejo external wiki links
description: One-way publication of Git documentation into owned Wiki.js namespaces with provenance, dry run and freshness checks, navigation by topic, and each repository's Wiki tab pointing at its section
published: true
tags:
- task
- planned
- wikijs
- forgejo
- documentation
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# TASK-111 — Documentation publication to Wiki.js from every repository and the Forgejo external wiki links

> **ID:** TASK-111 · **Type:** task · **Status:** planned · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [e4417b87df33](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/e4417b87df3355704bc2fe084cf297ffe7a32c85/tasks/TASK-111-documentation-publication-to-wiki-js-from-every-repository-a.md) · `tasks/TASK-111-documentation-publication-to-wiki-js-from-every-repository-a.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-111-documentation-publication-to-wiki-js-from-every-repository-a.md)
>
> **Related:** [TASK-107 — Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject](/tasks/task-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt) · [TASK-108 — Engineering quality contract: ownership of documentation and tasks, SDK maturity lifecycle, recurring assurance](/tasks/task-108-engineering-quality-contract-ownership-of-documentation-and)

## Goal

Wiki.js is where a person reads DokuLab's documentation, every page of it published from Git with its source and revision, and each repository's Wiki tab leads to its section.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- TASK-029 and the existing `harness-wiki-publish` workflow publish homelab-iac's documents to the Forgejo wiki today; Wiki.js is deployed: inspect its version and what its storage and API support before designing
- the Forgejo external wiki URL is a link only; publication credentials are scoped, in Phase, used by trusted workflows after merge; a public repository's users must not need a private service

## Acceptance criteria

- [ ] Publication adapter (the smallest that works with the installed Wiki.js): owned namespaces per repository, dry run and preview, idempotent, renames and removals handled, provenance (repository, commit, verification date as recorded, never invented), freshness check, failures visible and retried, ordinary builds not blocked.
- [ ] Navigation by topic (infrastructure, Proxmox, network and DNS, storage, Kubernetes and GitOps, data services, applications, SDKs, procedures, security, backup and recovery, engineering, CI, troubleshooting); planned and deployed states distinguishable; task registries and generated bulk not published.
- [ ] Every participating repository's Wiki tab is its external wiki link, set through the Forgejo API; useful built-in wiki content reconciled first; private documentation not exposed through public links, public packages keep public documentation.
- [ ] Recovery does not depend on Wiki.js: the documents remain readable from Git.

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
