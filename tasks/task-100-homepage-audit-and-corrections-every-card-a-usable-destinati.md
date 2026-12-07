---
title: 'TASK-100 — Homepage audit and corrections: every card a usable destination (Hubble, Garage, Plane as legacy, OpenProject) and a test that keeps it so'
description: Each card verified from the operator network and corrected; cards for machine-only services open a dashboard or a guide; a check fails for a card whose destination has no page
published: true
tags:
- task
- in-progress
- homepage
- accessibility
- hubble
- garage
- plane
- openproject
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-100 — Homepage audit and corrections: every card a usable destination (Hubble, Garage, Plane as legacy, OpenProject) and a test that keeps it so

> **ID:** TASK-100 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [2f929fe6d19b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2f929fe6d19bf0c8d5a181578d5e8cc933a4f3d3/tasks/TASK-100-homepage-audit-and-corrections-every-card-a-usable-destinati.md) · `tasks/TASK-100-homepage-audit-and-corrections-every-card-a-usable-destinati.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-100-homepage-audit-and-corrections-every-card-a-usable-destinati.md)
>
> **Related:** [M026 — Platform accessibility and authentication: every service reachable, signed in and verified as a person uses it](/milestones/m026-platform-accessibility-and-authentication-every-service-reac) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [TASK-099 — Platform service inventory and remediation matrix: every deployed service against Homepage, DNS, routes, Authentik, NetBox and monitoring](/tasks/task-099-platform-service-inventory-and-remediation-matrix-every-depl)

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
