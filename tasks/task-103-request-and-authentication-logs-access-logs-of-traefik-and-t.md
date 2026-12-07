---
title: 'TASK-103 — Request and authentication logs: access logs of Traefik and the edge pair with redaction, Authentik and outpost logs in Loki, an accessibility dashboard'
description: 'A failed click can be traced from the edge to the application in Grafana: status, upstream, redirect and authentication errors, with no token, cookie or secret collected'
published: true
tags:
- task
- in-progress
- logging
- loki
- traefik
- authentik
- observability
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-103 — Request and authentication logs: access logs of Traefik and the edge pair with redaction, Authentik and outpost logs in Loki, an accessibility dashboard

> **ID:** TASK-103 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [bf56f79a8515](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/bf56f79a8515f99a1bfbba0f330dcfcbc6845722/tasks/TASK-103-request-and-authentication-logs-access-logs-of-traefik-and-t.md) · `tasks/TASK-103-request-and-authentication-logs-access-logs-of-traefik-and-t.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-103-request-and-authentication-logs-access-logs-of-traefik-and-t.md)
>
> **Related:** [M026 — Platform accessibility and authentication: every service reachable, signed in and verified as a person uses it](/milestones/m026-platform-accessibility-and-authentication-every-service-reac) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k)

## Goal

A failed click can be diagnosed in Grafana without searching unrelated logs: Traefik and the edge proxies write access logs, Authentik, its outpost, Forgejo, OpenProject and the relevant backends ship theirs to Loki through the existing Alloy agents, with service, time, status, upstream and error category kept and no token, cookie, Authorization header, client secret, password or callback query string collected; a dashboard shows accessibility and authentication health.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's directive of 2026-12-05: several services are healthy internally but not usable from a person's browser (the Hubble and Garage cards do not respond, the Plane card is still shown as an active application, authentication is inconsistent). A healthy pod, a readiness probe, a metrics scrape or an internal API call is not evidence of accessibility: the evidence is the request path a person or a machine consumer really takes (device, DNS, TLS, edge proxy, authentication middleware, ingress, application).
- Found on 2026-12-05: Traefik on k3s writes no access log, so the operator's failed Hubble click left no trace anywhere between the browser and the application. The existing stack is Alloy, Loki, VictoriaMetrics and Grafana on infra-observability-01 (TASK-046); no new logging platform.
- Redaction is done where the log is written or in Alloy before it leaves the host: header and cookie fields dropped, query strings of authentication callbacks and presigned URLs removed, and a test proves a sample line with secrets comes out clean. Access to these logs follows Grafana's existing roles.
- Turning on Traefik's access log changes the k3s ingress configuration (cluster-wide but additive and reversible): rolled out with a check of the three Traefik pods and of log volume against Loki's retention and the hosts' disks.

## Acceptance criteria

- [ ] Access logs of Traefik and of both edge proxies reach Loki with host, path without query, status, duration, upstream and source address; a request can be followed from the edge to the application by time and name.
- [ ] Authentik server and outpost logs, and the authentication components of Forgejo and OpenProject, reach Loki with their error categories (failed sign-in, callback error, invalid redirect URI, policy denial).
- [ ] A sample of each stream containing an Authorization header, a cookie, a client secret and a callback query string is shown to arrive without them (test in Validate for the pipeline rules).
- [ ] A Grafana dashboard shows per service: 401 and 403, 502 and 503, redirects to the sign-in, sign-in failures and upstream connection or TLS errors; the log volume added is measured and fits retention.
- [ ] The guide says how to trace one failed request.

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
