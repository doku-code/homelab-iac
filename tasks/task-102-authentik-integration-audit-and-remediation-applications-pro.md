---
title: 'TASK-102 — Authentik integration audit and remediation: applications, providers, outposts and flows against deployed services, Forgejo sign-in, documented exceptions'
description: Authentik's inventory reconciled with reality, Forgejo's authentication verified without breaking Git, API, registry, runners or Renovate, and every exception stated with its reason
published: true
tags:
- task
- in-progress
- authentik
- sso
- forgejo
- security
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-102 — Authentik integration audit and remediation: applications, providers, outposts and flows against deployed services, Forgejo sign-in, documented exceptions

> **ID:** TASK-102 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [2f929fe6d19b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2f929fe6d19bf0c8d5a181578d5e8cc933a4f3d3/tasks/TASK-102-authentik-integration-audit-and-remediation-applications-pro.md) · `tasks/TASK-102-authentik-integration-audit-and-remediation-applications-pro.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-102-authentik-integration-audit-and-remediation-applications-pro.md)
>
> **Related:** [M026 — Platform accessibility and authentication: every service reachable, signed in and verified as a person uses it](/milestones/m026-platform-accessibility-and-authentication-every-service-reac) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [TASK-099 — Platform service inventory and remediation matrix: every deployed service against Homepage, DNS, routes, Authentik, NetBox and monitoring](/tasks/task-099-platform-service-inventory-and-remediation-matrix-every-depl)

## Goal

Authentik's applications, providers, outposts, flows, policies, groups, launch URLs, redirect URIs and client settings are reconciled with the services that are really deployed; each user-facing service signs people in natively through Authentik where its edition supports it, through forward authentication where that works, or with documented local accounts otherwise; Forgejo's authentication is verified end to end without disturbing Git, API, registry, runners or Renovate.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's directive of 2026-12-05: several services are healthy internally but not usable from a person's browser (the Hubble and Garage cards do not respond, the Plane card is still shown as an active application, authentication is inconsistent). A healthy pod, a readiness probe, a metrics scrape or an internal API call is not evidence of accessibility: the evidence is the request path a person or a machine consumer really takes (device, DNS, TLS, edge proxy, authentication middleware, ingress, application).
- Human sign-in and machine authentication are separate: no interactive redirect is put in front of an endpoint a machine uses (OpenProject MCP and API, Forgejo Git, Actions, package and OCI registries, Renovate, Garage S3, Windmill, NetBox and Argo CD APIs, metrics scrapes, webhooks, PostgreSQL backups, Proxmox APIs, SDK consumers, backup tools). Credentials are scoped, in Phase, never given to workers.
- Git owns applications, clients and groups (`services/authentik/blueprints`), Authentik owns people (ADR-017). Read on 2026-12-05: applications argocd, grafana, headlamp, netbox, proxmox, pbs, wiki, windmill (OpenID Connect) and homepage, hubble, media (proxy provider on the embedded outpost, healthy); pbs's launch URL leads to a guest that does not exist yet.
- Preference: native integration, then forward authentication (checked for WebSockets and streams, API requests, cookies, redirects, CSRF, forwarded headers, trusted proxies, direct backend access), then supported local accounts with the reason recorded (`tests/authentik.py` exception table). Forward authentication is not called single sign-on where the application still asks for its own login. No paid feature, trial or licence workaround (OpenProject: local accounts, ADR-027; its MCP and API identities are TASK-096).
- Forgejo: inspect the actual trust direction first (which side is the identity provider for whom), then issuer discovery, client, redirect URI, TLS trust, identity and group mapping, association with the existing accounts (no duplicates), no automatic administrator assignment; existing accounts, repository ownership and bot identities are kept. Changing Forgejo's authentication source or Authentik's flows is an authentication change: planned, reviewed and presented to the operator before it is applied.
- Recovery: every critical service keeps a local administrator; Authentik's own recovery never depends on signing in through Authentik.
- An obsolete Authentik entry is removed only when no consumer and no rollback needs it (Plane's at its cutover, TASK-098).

## Acceptance criteria

- [ ] A table of every user-facing service with its mechanism (native, forward authentication, local), the evidence of a real sign-in for each (`scripts/sso-check.py` extended to the services it does not cover where a scoped test identity is justified), and the documented reason for each exception.
- [ ] Authentik's applications equal the deployed user-facing services that support it; no launch URL leads to a missing service; redirect URIs and issuers match what the applications use.
- [ ] Forgejo: browser sign-in, logout and session behaviour, Git over HTTPS and SSH, API tokens, the package and OCI registries, runner registration and Renovate verified after any change, with the identity mapping shown not to create duplicate accounts.
- [ ] Each machine endpoint answers an unauthenticated request with its protocol's own refusal, never with a login redirect; the check is automated (TASK-104).
- [ ] The operator's interactive sign-ins that automation cannot perform are listed as the remaining acceptance step.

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
