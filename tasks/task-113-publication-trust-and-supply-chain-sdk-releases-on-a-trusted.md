---
title: 'TASK-113 — Publication trust and supply chain: SDK releases on a trusted runner, CI image rebuilt and pinned by digest, safe install instructions, wiki readers not administrators'
description: 'Audit 2026-12 security findings: publishing credentials leave the shared validation runner, the CI image is rebuilt by its workflow and pinned by digest, READMEs stop inviting dependency confusion'
published: true
tags:
- task
- in-progress
- security
- ci
- supply-chain
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# TASK-113 — Publication trust and supply chain: SDK releases on a trusted runner, CI image rebuilt and pinned by digest, safe install instructions, wiki readers not administrators

> **ID:** TASK-113 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [87cb803c15a6](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/87cb803c15a6a8ce26ceb218e0710a1bec38f6b1/tasks/TASK-113-publication-trust-and-supply-chain-sdk-releases-on-a-trusted.md) · `tasks/TASK-113-publication-trust-and-supply-chain-sdk-releases-on-a-trusted.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-113-publication-trust-and-supply-chain-sdk-releases-on-a-trusted.md)
>
> **Related:** [TASK-107 — Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject](/tasks/task-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt)

## Goal

Close the trust gaps the audit of 2026-12-07 verified, in the order of their risk. None is being exploited: Forgejo self-registration is disabled and the repositories have no forks (checked 2026-12-07).

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- [audit part 2](/docs/investigations/engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe) A2-01, A2-03, A2-05, A2-10, A2-11; [part 3](/docs/investigations/engineering-audit-2026-12-part-3-repository-presentation-doc) A3-05; [part 1](/docs/investigations/engineering-audit-2026-12-part-1-repository-architecture-sdk) A1-06
- ADR-008, ADR-014, ADR-025: validation runners hold no publication credential; the runner playbook says so and the three Python SDK release workflows contradict it

## Acceptance criteria

- [ ] The three Python SDKs publish from a job that fork pull requests cannot reach (a trusted label), which receives the already built and checked artifact and installs only hash-pinned upload tooling; the validation label never sees `PACKAGE_PUBLISH_*`. Shown by a release of each SDK through the new path.
- [ ] `ci-base` is published by its workflow under a new version from a base pinned by digest, every runner label references it by digest, the old tag is never reused; gitleaks and other downloads in the image are checksum-verified.
- [ ] No README tells a consumer to add pypi.org as an extra index for the doku packages; the install instructions are the hash-pinned form homelab-iac uses, and they are run in CI against the registry. The operator decides whether to reserve the three names on pypi.org.
- [ ] Wiki.js enrols single sign-on users in a read-only group; administration stays with the local administrator.
- [ ] `requirements-controller.txt` is hash-locked; workflow tool pins and published module references are tracked by Renovate or pinned by commit.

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
