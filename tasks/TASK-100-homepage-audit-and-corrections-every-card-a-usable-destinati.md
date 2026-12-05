---
id: TASK-100
title: 'Homepage audit and corrections: every card a usable destination (Hubble, Garage, Plane as legacy, OpenProject) and a test that keeps it so'
summary: Each card verified from the operator network and corrected; cards for machine-only services open a dashboard or a guide; a check fails for a card whose destination has no page
type: task
status: in-progress
priority: high
milestone: M026
created: 2026-12-05
updated: 2026-12-05
tags:
- homepage
- accessibility
- hubble
- garage
- plane
- openproject
depends_on:
- TASK-099
related:
- M026
related_decisions:
- ADR-017
- ADR-020
related_implementations:
- services/plane/patches/web-caddyfile.yaml
- services/plane/web/Caddyfile
- services/homepage/config/services.yaml
related_tests:
- tests/plane.py
- tests/homepage.py
- tests/service-integration.py
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-05 cards corrected (cand/b6): Garage opens its guide until TASK-101 is live, PostgreSQL its dashboard, Plane marked legacy, PBS being installed; s3.doku-lab.net exempted as a machine endpoint with the reason.'
- '2026-12-05 Plane HTTP 429: verified before changing anything that the web container''s limit keys on the real client (Caddyfile: trusted_proxies private_ranges, key {client_ip}; its access log: client_ip = the browser''s address, remote_ip = the Traefik pod, X-Forwarded-For present in every line; 50 refusals in two days, all for one client). The cause is the number: 300 requests a minute against about 350 files for one cold load. Correction: the image''s Caddyfile mounted with events 1500 and nothing else changed (services/plane/patches/web-caddyfile.yaml, tests/plane.py pins the file to the image''s by checksum). Not yet deployed.'
program:
  repo: homelab-iac
  stage: implementation
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-05: the operator''s directive ''Platform Accessibility, Authentication and Homepage Remediation'' and ADR-021 (routine changes, non-destructive accessibility tests, Homepage corrections, documentation); significant security changes, broad permission expansion, critical networking changes, destructive operations and irreversible migrations keep their approval; DNS changes only after a genuine read-only plan'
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

# Homepage audit and corrections: every card a usable destination (Hubble, Garage, Plane as legacy, OpenProject) and a test that keeps it so

## Goal

Every Homepage card opens something a person can use: a working interface, or for a service without one a Grafana dashboard, a supported administration interface or its operational guide; stale, duplicated and misleading cards are corrected, Plane is marked legacy until its cutover and removed after it, OpenProject appears when it is really available, and a check keeps a card from pointing at an endpoint with no page.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's directive of 2026-12-05: several services are healthy internally but not usable from a person's browser (the Hubble and Garage cards do not respond, the Plane card is still shown as an active application, authentication is inconsistent). A healthy pod, a readiness probe, a metrics scrape or an internal API call is not evidence of accessibility: the evidence is the request path a person or a machine consumer really takes (device, DNS, TLS, edge proxy, authentication middleware, ingress, application).
- Homepage is the operator's entry point; the Charcoal Titanium conventions and the existing groups are kept (`services/homepage/config`, TASK-039, TASK-027). Homepage, Grafana, metrics and NetBox changes are pushed without asking.
- Garage: the card opens `https://s3.doku-lab.net`, the S3 API. Until TASK-101 delivers the administration interface and the object browser, the card opens Garage's dashboard or guide; afterwards there are two cards (administration, object browsing).
- Hubble: the path works from the workstation's network for Authentik's administrator; what failed for the operator is not recorded anywhere (no access log). The card stays, the operator's own click is the acceptance step, and the route's source range is compared with where the operator's devices come from (TASK-099).
- Plane: kept for migration verification and rollback, marked as legacy on its card; removed with its Authentik and catalog entries at cutover (TASK-097, TASK-098). OpenProject's card belongs to TASK-092 and is added only when the deployment and its acceptance tests pass.
- No privileged administrative API is exposed to make a card clickable; `tests/service-integration.py` and `tests/homepage.py` are the existing checks to extend.

## Acceptance criteria

- [ ] Each card was requested from the operator network: DNS, TLS, route, the expected page or login redirect; the result per card is recorded.
- [ ] No card opens an API or machine endpoint; a test in Validate fails for a card whose destination is declared a machine endpoint, and for a card of a service the catalog marks retired.
- [ ] The Garage, Hubble and Plane cards are corrected as described; icon, description and group fit; each status indicator measures what the card opens or says what else it measures.
- [ ] Deployed user-facing services without a card and cards without a deployed service are zero, or listed with the task that resolves each.
- [ ] The operator confirms the Hubble and Garage cards from their own browser (not claimed before it happened).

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
