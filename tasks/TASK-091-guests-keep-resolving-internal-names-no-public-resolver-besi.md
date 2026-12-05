---
id: TASK-091
title: 'Guests keep resolving internal names: no public resolver beside the internal pair, and an alert when a guest cannot resolve one'
summary: systemd-resolved on a guest moved to the public fallback resolver in its list and stayed there, so internal names failed and eight services were reported down for two hours; remove the trap from the roots and make the condition visible.
type: task
status: planned
priority: high
milestone: M015
created: 2026-12-05
updated: 2026-12-05
tags:
- dns
- observability
- reliability
depends_on: []
related:
- ADR-020
- TASK-088
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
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
  authorization: 'granted 2026-12-04: ADR-021 standing authorization; no change of DNS records, of the DNS guests or of pfSense under this task without the operator''s go'
  workstream: Infrastructure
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

# Guests keep resolving internal names: no public resolver beside the internal pair, and an alert when a guest cannot resolve one

## Goal

A guest outside k3s keeps resolving the homelab's internal names after a transient failure of one internal DNS server, and a guest that cannot resolve them is reported as that, not as eight services down.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Found on 2026-12-05: from 12:21 UTC to 14:15 UTC `ServiceNotAnswering` fired for authentik, forgejo, grafana, netbox, nextcloud, phase, vaultwarden and wiki. All were up. Every one of these probes runs on `infra-observability-01`, whose systemd-resolved had moved its current server to the third entry of its list, a public resolver, and stays there while that resolver answers: an internal name then does not resolve, or resolves to its public address. Repaired by restarting systemd-resolved on that guest. What made the first internal server miss a query was not established.
- The same list (the internal pair, then a public resolver) is the default of the observability, edge, phase, authentik and vaultwarden roots and of the disposable-VM root; the media and home-assistant roots name another server and the same public resolver. The public entry was meant to keep a guest's outbound access when both DNS guests are down.
- The DNS pair is two guests behind a shared address (ADR-020); `tests/edge.py` checks names and routes together.
- Changing an initialization block of an existing guest can force its replacement: plan every root and prefer a change that Ansible applies (a resolved drop-in) over one that recreates a guest.

## Acceptance criteria

- [ ] A decision recorded (ADR or the platform architecture): what a guest's resolver list is, and what it does when the internal pair is unreachable.
- [ ] No guest's resolver can settle on a public server while an internal one answers: the roots' defaults and the running guests are changed without recreating a guest (plans show no replacement).
- [ ] An alert that names the guest when it cannot resolve an internal name, distinct from `ServiceNotAnswering`, with a test in `tests/observability.py`.
- [ ] The probes on the observability guest do not depend on a single resolver choice in a way that reports every edge-routed service down at once; if they must, the runbook says how to tell the cases apart.
- [ ] Verified live on one guest by making the first internal server unreachable for that guest only (no change on the DNS guests, pfSense or the shared address): the guest keeps resolving internal names and returns to normal afterwards.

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
