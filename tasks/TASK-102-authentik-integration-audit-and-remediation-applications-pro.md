---
id: TASK-102
title: 'Authentik integration audit and remediation: applications, providers, outposts and flows against deployed services, Forgejo sign-in, documented exceptions'
summary: Authentik's inventory reconciled with reality, Forgejo's authentication verified without breaking Git, API, registry, runners or Renovate, and every exception stated with its reason
type: task
status: in-progress
priority: high
milestone: M026
created: 2026-12-05
updated: 2026-12-05
tags:
- authentik
- sso
- forgejo
- security
depends_on:
- TASK-099
related:
- M026
related_decisions:
- ADR-017
- ADR-020
related_implementations:
- services/authentik/blueprints/homelab-proxmox.yaml
related_tests:
- tests/authentik.py
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-05 the Proxmox client allows pve-compute.doku-lab.net and 192.168.0.14:8006 (blueprint and tests/authentik.py, cand/b6): the realm is cluster-wide and the fifth node''s addresses were missing since it joined on 2026-11-24. Not yet applied to Authentik; a sign-in from that node is not verified by a person.'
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

# Authentik integration audit and remediation: applications, providers, outposts and flows against deployed services, Forgejo sign-in, documented exceptions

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
