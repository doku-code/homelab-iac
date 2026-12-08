---
id: TASK-126
title: "Plane retirement: card removed, then the full decommissioning and the SDK's archival after the verified cutover"
summary: "The operator retires Plane (2026-12-08): Homepage card removed at once; after TASK-097 an inventory of what Plane alone owns, a verified encrypted recovery archive, removal through IaC and GitOps, and doku-plane-sdk archived"
type: task
status: in-progress
priority: high
milestone: M025
created: 2026-12-08
updated: 2026-12-08
tags: []
depends_on: []
related:
- TASK-097
- TASK-071
- TASK-062
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-08 01:02Z (lead): the Plane card, its status source (metrics/sources.json) and its entry in custom.js are removed from the Homepage configuration; plane.doku-lab.net is exempt by name in tests/service-integration.py with the reason and this task; the OpenProject card no longer says ''being deployed''. tests/service-integration.py: PASS, 35 routed names, 39 cards, 8 exemptions; tests/homepage.py: PASS. Not yet live: lands with the next candidate, then Argo CD. The decommissioning itself waits for TASK-097''s verified cutover and the directive''s nine prerequisites.'
- '2026-12-08 02:23Z (lead), LIVE: Argo CD synced the Homepage at 196e734a but the pod kept the old cards: the card commit had not moved config-digest in services/homepage/deployment.yaml, and tests/homepage-k3s.py, which asserts it, is not run by validate.yml (nor are argocd, headlamp, ingress, media-audit, mgmt-control, phase-vm, program-board, recovery-kit, tailscale-auth, workstation-headless; garage-backend is a live evaluation against a guest that no longer exists). kubectl rollout restart deploy/homepage at 02:23:44Z: the running services.yaml has no Plane card and holds the OpenProject card; the page answers. Digest corrected in 104a9c22.'
- '2026-12-08 18:48Z CHECKPOINT at the cutover freeze (runbook step 2; session task-126-plane-decommission idle). Done, not merged, not reviewed in this round: round 4 on task/task-126-plane-decommission-r4, head 630fbf5e, 23 commits on base cand/op18 406c6632 (ten integration parts: groundwork with the archive tool, cuts a, b, d1, d, c, the merge of the at-cutover branch, e1, e2, the record). The worker reports all eleven points of the round-3 review fixed and every part tested on its own, the failures being those of its clone (collections and two packages absent); tests/secrets.py was not run by the worker and is for the lead to run at cut b and at the tip. Nothing live was run. Next: the round-4 review by the same reviewer (review-126-plane-decommission, opus high); then the series is built again on the main after the cutover (its base is three candidates old, and its last commit edits this record, which is history after the cutover: that commit is dropped and its content goes on the work package); integration part by part with the flags the report lists; the live decommissioning D1 to D14 only after the prerequisites of the operator authorization (directive N section 10) are verified and the exact resource list is checked against shared ownership.'
program:
  repo: homelab-iac
  stage: planned
  agent: task-126-plane-decommission
  workspace: /srv/agent-work/task-126-plane-decommission
  branch: task/task-126-plane-decommission-r4
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-08: the directive N of the operator (engineering integration, platform polish and software lifecycle), saved under .local/reviews/directives; approval boundaries unchanged except the decommissioning of Plane within its stated prerequisites'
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

# Plane retirement: card removed, then the full decommissioning and the SDK's archival after the verified cutover

## Goal



## Context

Relevant documents, prior decisions and existing implementations to reuse:

-

## Acceptance criteria

- [ ]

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
