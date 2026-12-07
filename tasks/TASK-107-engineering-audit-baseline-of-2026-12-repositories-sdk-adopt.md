---
id: TASK-107
title: "Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject"
summary: "Point-in-time audit with revisions and evidence: inventory, adoption matrix, duplicates, release and README quality, CI baseline, workflow coverage, obsolete integrations, remediation backlog"
type: task
status: completed
priority: high
milestone: M027
created: 2026-12-07
updated: 2026-12-07
tags:
- audit
- sdk
- ci
- documentation
depends_on:
- TASK-105
related: []
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence: []
program:
  repo: homelab-iac
  stage: done
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: "granted 2026-12-07: the operator's directive 'Post-Migration Engineering Assurance, Shared Engineering Standards and Performance Optimization' and ADR-021 (routine engineering; read-only audit first; no destructive cleanup, no change to the operator's own agent harness upstream, approval boundaries unchanged)"
  workstream: Engineering Platform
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

# Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject

## Goal

A durable, point-in-time statement of what the engineering program has actually produced and what actually uses it, from the repositories, the registry, CI and the running platform, not from earlier reports. Read-only: nothing is cleaned up by the audit.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- [program roadmap and registry](../docs/architecture/dokulab-program.md): the claimed state, to be checked, not trusted
- M024 (CI performance), M025 (OpenProject), TASK-029 (Wiki.js publication): existing work the audit measures
- four read-only parts, one auditor each: (1) repository architecture, SDK adoption, duplicate implementations; (2) packaging, releases, CI/CD and runtime performance, supply chain; (3) README, documentation, Wiki.js, onboarding, conventions; (4) operational workflow coverage, OpenProject and orchestration, obsolete integrations
- evidence pack built by the lead (repository snapshots at recorded revisions, Forgejo metadata of releases, packages and workflow runs without credentials): auditors get no credential

## Acceptance criteria

- [x] The baseline is one document set under `docs/` with the revision of every repository inspected, each finding with evidence, severity, and one of: verified finding, recommendation, open question.
- [x] Inventory of every participating repository and published package: purpose, visibility and licence, public interface, versions and artifacts, consumers, dependencies, CI, maturity, documentation, deprecation status.
- [x] SDK consumer-adoption matrix: per package, module, collection and runtime image the stage reached (implemented, reviewed, published, adopted, operationally verified, duplicate retired) with the runtime path that proves each stage; a dependency declaration or a test import is not adoption.
- [x] Duplicate implementation inventory (Python, Ansible, OpenTofu, deployment tooling, Windmill, CI utilities) with whether the copies diverged.
- [ ] Package, release and repository presentation assessment from the published artifacts and the rendered Forgejo pages; installation checked in a clean environment where the lead can run it. — partly: presentation assessed from the published artifacts, the repository objects and README files read through Forgejo (part 3 §1 and Method) and installation in a clean venv (part 2 §1); the rendered Forgejo pages were not looked at in a browser
- [x] CI/CD baseline from recorded runs: queue, job and workflow durations, merge-gate duration, cold and warm cache where distinguishable; what cannot be measured from history is named as missing, not estimated.
- [x] Operational workflow coverage matrix and the OpenProject and orchestration assessment; obsolete integration inventory.
- [x] A prioritized remediation backlog (security and recovery, adoption and duplicates, missing capabilities, onboarding, CI, conventions, documentation, cosmetic) registered as grouped tasks; the lead validated every significant finding.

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
| Significant findings checked live by the lead (publication exposure, package names on pypi.org, Wiki.js state, merge-gate step times, timers) | recorded in the executive assessment | [assessment](../docs/investigations/engineering-audit-2026-12-executive-assessment-and-remediati.md) | 2026-12-07 |
| Remediation backlog registered | TASK-108 to TASK-114 and the existing tasks named in the assessment | milestone M027 | 2026-12-07 |
| Records pass (TASK-114) | Completed: the four parts and the executive assessment under docs/investigations/engineering-audit-2026-12-*: revisions inspected and findings with severity and class (part 1 §2 and §8, part 3 Method), inventory (part 1 §3), adoption matrix (part 1 §4), duplicates (part 1 §6), CI/CD baseline (part 2 §3), workflow coverage, OpenProject and obsolete integrations (part 4 §3, §5, §6), remediation backlog (assessment) registered as TASK-108 to TASK-114 (row above); criterion 5 partly, reason on its line | docs/investigations/engineering-audit-2026-12-* | 2026-12-07 |

## Completion summary

Completed 2026-12-07 (records pass, TASK-114).
