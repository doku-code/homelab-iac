---
title: 'M027 — Engineering assurance: verified SDK adoption, shared engineering standards, documentation publication and CI performance'
description: Audit what the program built against what is used; then one shared toolkit, Git documentation published to Wiki.js, meaningful releases, and measured CI performance with regression detection
published: true
tags:
- milestone
- active
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# M027 — Engineering assurance: verified SDK adoption, shared engineering standards, documentation publication and CI performance

> **ID:** M027 · **Type:** milestone · **Status:** active · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [2a5197db3953](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2a5197db395331de5ab66847c96737ae98f29031/milestones/M027-engineering-assurance-verified-sdk-adoption-shared-engineeri.md) · `milestones/M027-engineering-assurance-verified-sdk-adoption-shared-engineeri.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M027-engineering-assurance-verified-sdk-adoption-shared-engineeri.md)
>
> **Related:** [TASK-107 — Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject](/tasks/task-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt) · [TASK-108 — Engineering quality contract: ownership of documentation and tasks, SDK maturity lifecycle, recurring assurance](/tasks/task-108-engineering-quality-contract-ownership-of-documentation-and) · [TASK-109 — SDK consumer adoption: homelab-iac uses the published packages, duplicate implementations reconciled and retired](/tasks/task-109-sdk-consumer-adoption-homelab-iac-uses-the-published-package) · [TASK-110 — Shared engineering toolkit: repository archetypes, document templates, release notes and pull request conventions, versioned and adopted](/tasks/task-110-shared-engineering-toolkit-repository-archetypes-document-te) · [TASK-111 — Documentation publication to Wiki.js from every repository and the Forgejo external wiki links](/tasks/task-111-documentation-publication-to-wiki-js-from-every-repository-a) · [TASK-112 — CI performance reporting, history in VictoriaMetrics and regression detection across the repositories](/tasks/task-112-ci-performance-reporting-history-in-victoriametrics-and-regr) · [TASK-113 — Publication trust and supply chain: SDK releases on a trusted runner, CI image rebuilt and pinned by digest, safe install instructions, wiki readers not administrators](/tasks/task-113-publication-trust-and-supply-chain-sdk-releases-on-a-trusted) · [TASK-114 — Records pass before the OpenProject migration: registry, superseded work, statuses against evidence, dependencies](/tasks/task-114-records-pass-before-the-openproject-migration-registry-super)

## Objective

Better engineering rather than more output: verify that what the program built (SDKs, modules, collection, runtime images, tooling, documentation, CI) is coherent, adopted by its intended consumers, operationally proven, readable and efficient; consolidate before extending. Operator's directive of 2026-12-07, after the hardware maintenance of 2026-12-06 (TASK-105).

## Scope

In scope:

- A point-in-time audit with evidence, then remediation in the order: security and recovery, adoption and duplicates, missing capabilities, onboarding, CI, conventions, documentation, cosmetic.
- One engineering quality contract, one shared versioned toolkit with real consumers, Git-authored documentation published one way to Wiki.js, the Forgejo external wiki links, meaningful release pages, CI performance reporting with history and regression detection.

Out of scope:

- New libraries or abstractions without a consumer; another audit framework, CI platform or monitoring stack; any change to the operator's own agent harness upstream; destructive cleanup during the audit; wiping or repurposing storage.

## Expected deliverables

- TASK-107 audit baseline; TASK-108 quality contract; TASK-109 consumer adoption; TASK-110 toolkit; TASK-111 documentation publication; TASK-112 CI performance.

## Dependencies

- TASK-105 (hardware maintenance accepted) before anything intrusive; M024 (CI performance) and M025 (OpenProject) continue and are measured by the audit; the retirement of Plane-specific integrations waits for the verified cutover (TASK-097, TASK-098).

## Acceptance criteria

- [ ] Accurate repository and dependency inventory; every reusable package at a stated maturity stage with evidence, or explicitly justified as experimental or unused.
- [ ] Duplicate implementations reconciled; published packages install independently; repositories have a usable README; releases carry meaningful notes.
- [ ] Shared versioned templates and tooling adopted by homelab-iac and the SDK repositories.
- [ ] Wiki.js publication from Git with provenance works unattended; each repository's Wiki tab leads to its section.
- [ ] OpenProject work packages are self-contained and drive the scheduling (with M025).
- [ ] CI reports, history and regression detection in place; measured improvement where optimization was done.
- [ ] A recurring assurance process runs; nothing is claimed operational that exists only in documents, tests or unpublished code.

## Verification evidence

| Criterion | Command / check | Result | Date |
|-----------|-----------------|--------|------|
| | | not verified | |

## Completion summary

_Not completed._
