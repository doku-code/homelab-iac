---
id: TASK-113
title: "Publication trust and supply chain: SDK releases on a trusted runner, CI image rebuilt and pinned by digest, safe install instructions, wiki readers not administrators"
summary: "Audit 2026-12 security findings: publishing credentials leave the shared validation runner, the CI image is rebuilt by its workflow and pinned by digest, READMEs stop inviting dependency confusion"
type: task
status: planned
priority: critical
milestone: M027
created: 2026-12-07
updated: 2026-12-07
tags:
- security
- ci
- supply-chain
depends_on:
- TASK-107
related: []
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence: []
program:
  repo: homelab-iac
  stage: planned
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: "granted 2026-12-07: the operator's directive 'Post-Migration Engineering Assurance, Shared Engineering Standards and Performance Optimization' and ADR-021 (routine engineering; no destructive cleanup; approval boundaries unchanged)"
  workstream: Security and Recovery
---

<!--
Task: the operational unit that guides an agent through one implementation step.
Create when: work spans a session boundary or needs explicit verification evidence.
Status vocabulary: planned | in-progress | blocked | completed | cancelled.
Rules:
- Never mark completed without evidence (command output, test result, commit).
- If a command failed, record the failure. If nothing was verified, write "not verified".
- Keep summaries proportional: a small task needs two factual sentences, not a log.
- A feature or fix ships with its tests in the project's test framework, written in this task and listed in
  `related_tests`. If no test is possible, say why in `tests_justification`; `harness check` refuses a completed
  task that has implementation paths but neither.
-->

# Publication trust and supply chain: SDK releases on a trusted runner, CI image rebuilt and pinned by digest, safe install instructions, wiki readers not administrators

## Goal

Close the trust gaps the audit of 2026-12-07 verified, in the order of their risk. None is being exploited: Forgejo self-registration is disabled and the repositories have no forks (checked 2026-12-07).

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- [audit part 2](../docs/investigations/engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe.md) A2-01, A2-03, A2-05, A2-10, A2-11; [part 3](../docs/investigations/engineering-audit-2026-12-part-3-repository-presentation-doc.md) A3-05; [part 1](../docs/investigations/engineering-audit-2026-12-part-1-repository-architecture-sdk.md) A1-06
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
