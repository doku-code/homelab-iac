---
title: 'TASK-107 — Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject'
description: 'Point-in-time audit with revisions and evidence: inventory, adoption matrix, duplicates, release and README quality, CI baseline, workflow coverage, obsolete integrations, remediation backlog'
published: true
tags:
- task
- in-progress
- audit
- sdk
- ci
- documentation
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# TASK-107 — Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject

> **ID:** TASK-107 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [2a5197db3953](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2a5197db395331de5ab66847c96737ae98f29031/tasks/TASK-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt.md) · `tasks/TASK-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt.md)
>
> **Related:** [TASK-105 — Hardware maintenance of 2026-12-06: Proxmox boot disks, guest storage per node, TrueNAS fast-pool and boot disk](/tasks/task-105-hardware-maintenance-of-2026-12-06-proxmox-boot-disks-guest)

## Goal

A durable, point-in-time statement of what the engineering program has actually produced and what actually uses it, from the repositories, the registry, CI and the running platform, not from earlier reports. Read-only: nothing is cleaned up by the audit.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- [program roadmap and registry](/docs/architecture/dokulab-program): the claimed state, to be checked, not trusted
- M024 (CI performance), M025 (OpenProject), TASK-029 (Wiki.js publication): existing work the audit measures
- four read-only parts, one auditor each: (1) repository architecture, SDK adoption, duplicate implementations; (2) packaging, releases, CI/CD and runtime performance, supply chain; (3) README, documentation, Wiki.js, onboarding, conventions; (4) operational workflow coverage, OpenProject and orchestration, obsolete integrations
- evidence pack built by the lead (repository snapshots at recorded revisions, Forgejo metadata of releases, packages and workflow runs without credentials): auditors get no credential

## Acceptance criteria

- [ ] The baseline is one document set under `docs/` with the revision of every repository inspected, each finding with evidence, severity, and one of: verified finding, recommendation, open question.
- [ ] Inventory of every participating repository and published package: purpose, visibility and licence, public interface, versions and artifacts, consumers, dependencies, CI, maturity, documentation, deprecation status.
- [ ] SDK consumer-adoption matrix: per package, module, collection and runtime image the stage reached (implemented, reviewed, published, adopted, operationally verified, duplicate retired) with the runtime path that proves each stage; a dependency declaration or a test import is not adoption.
- [ ] Duplicate implementation inventory (Python, Ansible, OpenTofu, deployment tooling, Windmill, CI utilities) with whether the copies diverged.
- [ ] Package, release and repository presentation assessment from the published artifacts and the rendered Forgejo pages; installation checked in a clean environment where the lead can run it.
- [ ] CI/CD baseline from recorded runs: queue, job and workflow durations, merge-gate duration, cold and warm cache where distinguishable; what cannot be measured from history is named as missing, not estimated.
- [ ] Operational workflow coverage matrix and the OpenProject and orchestration assessment; obsolete integration inventory.
- [ ] A prioritized remediation backlog (security and recovery, adoption and duplicates, missing capabilities, onboarding, CI, conventions, documentation, cosmetic) registered as grouped tasks; the lead validated every significant finding.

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
| Four audit parts delivered by independent read-only auditors (65 findings: 13 high, 31 medium, 21 low, none critical) | documents under `docs/investigations/engineering-audit-2026-12-*` | worker branches `audit-1` to `audit-4`, evidence pack of 2026-12-07 | 2026-12-07 |
| Significant findings checked live by the lead (publication exposure, package names on pypi.org, Wiki.js state, merge-gate step times, timers) | recorded in the executive assessment | [assessment](/docs/investigations/engineering-audit-2026-12-executive-assessment-and-remediati) | 2026-12-07 |
| Remediation backlog registered | TASK-108 to TASK-114 and the existing tasks named in the assessment | milestone M027 | 2026-12-07 |

## Completion summary

_Not completed._
