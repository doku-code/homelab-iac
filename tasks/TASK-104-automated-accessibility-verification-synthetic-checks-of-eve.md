---
id: TASK-104
title: 'Automated accessibility verification: synthetic checks of every user-facing URL (DNS, TLS, expected response or login redirect) with alerts and an overview'
summary: Probes that tell an expected login redirect from a failure, certificate expiry, redirect loops and latency per service, alerts without noise, and one overview of the platform
type: task
status: planned
priority: high
milestone: M026
created: 2026-12-05
updated: 2026-12-05
tags:
- monitoring
- probes
- accessibility
- alerts
depends_on:
- TASK-099
related:
- M026
related_decisions:
- ADR-017
- ADR-020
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
  authorization: 'granted 2026-12-05: the operator''s directive ''Platform Accessibility, Authentication and Homepage Remediation'' and ADR-021 (routine changes, non-destructive accessibility tests, Homepage corrections, documentation); significant security changes, broad permission expansion, critical networking changes, destructive operations and irreversible migrations keep their approval; DNS changes only after a genuine read-only plan'
  workstream: Observability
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

# Automated accessibility verification: synthetic checks of every user-facing URL (DNS, TLS, expected response or login redirect) with alerts and an overview

## Goal

Synthetic checks from the operator network verify each user-facing URL as a person meets it: DNS answer, HTTPS, certificate validity and days to expiry, the expected response (a page, or the expected redirect to the sign-in and nothing else), no redirect loop, latency, and the application's own health where it has one; alerts are actionable and an overview shows the whole platform; a consistency test ties the catalog, Homepage, DNS and the declared integrations together.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's directive of 2026-12-05: several services are healthy internally but not usable from a person's browser (the Hubble and Garage cards do not respond, the Plane card is still shown as an active application, authentication is inconsistent). A healthy pod, a readiness probe, a metrics scrape or an internal API call is not evidence of accessibility: the evidence is the request path a person or a machine consumer really takes (device, DNS, TLS, edge proxy, authentication middleware, ingress, application).
- Human sign-in and machine authentication are separate: no interactive redirect is put in front of an endpoint a machine uses (OpenProject MCP and API, Forgejo Git, Actions, package and OCI registries, Renovate, Garage S3, Windmill, NetBox and Argo CD APIs, metrics scrapes, webhooks, PostgreSQL backups, Proxmox APIs, SDK consumers, backup tools). Credentials are scoped, in Phase, never given to workers.
- Extend the existing probes (`services/observability`, the `ServiceNotAnswering` alert, `metrics/sources.json` for the Homepage indicators) instead of adding a framework. An expected login redirect is a success for a protected name and a failure for a machine endpoint; each name declares which it is.
- No probe submits a password or generates failed sign-ins; the operator's password is never in monitoring configuration. A signed-in synthetic check uses a scoped test identity only where it is justified, with its credential in Phase (`scripts/sso-check.py` is the existing signed-in check, run on demand).
- The permanent contract (TASK-062): a service is not complete until its human and machine consumers are shown to use it; `tests/service-integration.py` already fails for a routed name without a card.

## Acceptance criteria

- [ ] Every user-facing name has a probe with its declared expectation (page, sign-in redirect, protocol refusal); a name without one fails a test in Validate.
- [ ] Alerts: unexpected status, unexpected redirect target or loop, certificate expiring, DNS answer changed, slow response; grouped so that an outage of the edge or of Authentik raises one alert, not one per service.
- [ ] An accessibility overview (Grafana, linked from Homepage) shows each service's state as a person would meet it.
- [ ] A consistency test in Validate compares the service catalog, Homepage cards, DNS answers, routes and Authentik lists; `docs/guides/adding-a-service.md` and the contract in AGENTS.md name the accessibility evidence required of a new service.
- [ ] The checks were seen to fail on a deliberately wrong expectation (in a test, not against a live service) and to stay quiet on an expected sign-in redirect.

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
