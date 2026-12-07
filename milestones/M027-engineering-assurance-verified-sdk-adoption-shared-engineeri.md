---
id: M027
title: "Engineering assurance: verified SDK adoption, shared engineering standards, documentation publication and CI performance"
summary: "Audit what the program built against what is used; then one shared toolkit, Git documentation published to Wiki.js, meaningful releases, and measured CI performance with regression detection"
type: milestone
status: active
priority: high
created: 2026-12-07
updated: 2026-12-07
tags: []
related_tasks:
- TASK-107
- TASK-108
- TASK-109
- TASK-110
- TASK-111
- TASK-112
- TASK-113
- TASK-114
related_decisions: []
related: []
depends_on: []
completion_criteria: []
---

<!--
Milestone: a meaningful development outcome, not daily activity.
Create when: a body of work produces a verifiable outcome worth tracking as a unit.
Status vocabulary: planned | active | blocked | completed | cancelled.
Rule: status becomes `completed` only after every acceptance criterion is verified
and the evidence is recorded below. An agent's claim is not evidence.
-->

# Engineering assurance: verified SDK adoption, shared engineering standards, documentation publication and CI performance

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
