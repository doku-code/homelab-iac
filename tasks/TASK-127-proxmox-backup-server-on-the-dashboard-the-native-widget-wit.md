---
id: TASK-127
title: "Proxmox Backup Server on the dashboard: the native widget with a read-only identity, and backup monitoring with alerts"
summary: "The PBS card still says 'being installed' and shows nothing: state of TASK-066 read live, Homepage's proxmoxbackupserver widget with an audit-only token from Phase, freshness and failure alerts from PBS's own API and exporters"
type: task
status: blocked
priority: high
milestone: M023
created: 2026-12-08
updated: 2026-12-08
tags: []
depends_on: []
related:
- TASK-066
- TASK-125
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-08 05:15Z: round 4 merged in the candidate (review: mergeable, one nit kept as an open item: no follow-up message when a good token came with an extra key). Observability VM configured from main b7767686 (restricted start, rc=0, changed=3): 116 rules loaded, the nine PBS rules among them; the backup dashboard copied. The card itself still waits for the server''s installation (step 6 is the operator''s) and its token (make homepage-pbs-token)'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - 'operator: the PBS installation (TASK-066 step 6), then make homepage-pbs-token'
  authorization: 'granted 2026-12-08: the directive N of the operator (engineering integration, platform polish and software lifecycle), saved under .local/reviews/directives; approval boundaries unchanged except the decommissioning of Plane within its stated prerequisites'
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

# Proxmox Backup Server on the dashboard: the native widget with a read-only identity, and backup monitoring with alerts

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
