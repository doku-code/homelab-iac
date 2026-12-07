---
title: 'TASK-099 — Platform service inventory and remediation matrix: every deployed service against Homepage, DNS, routes, Authentik, NetBox and monitoring'
description: A live, classified inventory of every service and a remediation matrix of what a person or a machine consumer cannot use, with evidence per finding
published: true
tags:
- task
- in-progress
- accessibility
- inventory
- homepage
- authentik
- dns
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-099 — Platform service inventory and remediation matrix: every deployed service against Homepage, DNS, routes, Authentik, NetBox and monitoring

> **ID:** TASK-099 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [6b65e1ae2b2b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/6b65e1ae2b2b49184ddf2f4c673c469852ca349a/tasks/TASK-099-platform-service-inventory-and-remediation-matrix-every-depl.md) · `tasks/TASK-099-platform-service-inventory-and-remediation-matrix-every-depl.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-099-platform-service-inventory-and-remediation-matrix-every-depl.md)
>
> **Related:** [M026 — Platform accessibility and authentication: every service reachable, signed in and verified as a person uses it](/milestones/m026-platform-accessibility-and-authentication-every-service-reac) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k)

## Goal

A live inventory of every deployed service (k3s, Proxmox VMs and containers, TrueNAS apps, remaining Compose deployments, external and engineering services), classified as active, planned, deprecated, migrating or retired, reconciled against Homepage, Authentik, DNS, the edge pair, Traefik, NetBox, Argo CD, Phase references, monitoring, the catalog and the wiki, with a remediation matrix of every point where a consumer cannot use a service.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's directive of 2026-12-05: several services are healthy internally but not usable from a person's browser (the Hubble and Garage cards do not respond, the Plane card is still shown as an active application, authentication is inconsistent). A healthy pod, a readiness probe, a metrics scrape or an internal API call is not evidence of accessibility: the evidence is the request path a person or a machine consumer really takes (device, DNS, TLS, edge proxy, authentication middleware, ingress, application).
- Read on 2026-12-05 from the workstation (192.168.0.39, operator LAN): names resolve only on the internal resolver, by design; the sign-in check `scripts/sso-check.py` passes for argocd, grafana, netbox, windmill, homepage, proxmox, wiki, headlamp, media and hubble and fails for pbs (HTTP 502: the guest does not exist yet, TASK-066). Plane, Forgejo, Phase, Jellyfin, Seerr, Garage and OpenProject are not covered by it.
- Hubble: unauthenticated request redirected to Authentik, signed in HTTP 200, a signed-in call to its streaming API reaches the backend; the operator's own account last used it on 2026-12-04; no later attempt is visible anywhere because Traefik writes no access log (TASK-103). Its route admits 192.168.0.0/24 only.
- Garage's card opens the S3 API (HTTP 403 XML without a signature): a machine endpoint with no page (TASK-100, TASK-101). Plane answers at its root and is being replaced (M025).
- Sources: `services/homepage/config`, `ansible/vars/dns.yml`, `ansible/vars/edge.yml`, the Traefik routes of each `services/*/access.yaml`, `services/authentik/blueprints`, `tests/authentik.py` (clients, forward authentication, exceptions), `services/observability`, `tests/service-integration.py`, the OpenTofu roots under `stacks/`. Obsolete configuration and old documents are not proof of deployment.
- Discovery is read-only and separate from correction; each correction is a task of this milestone or an existing one.

## Acceptance criteria

- [ ] The inventory lists for each service: where it runs, deployed version, user-facing URL, internal endpoint, expected reach, human authentication, Authentik status, machine consumers and their authentication, Homepage card, DNS and TLS state, monitoring, NetBox, documentation, owner and recovery requirement, class.
- [ ] Each name behind the edge pair is requested at both edge nodes and the answers compared.
- [ ] The remediation matrix names for each finding what a person experiences, where in the path it breaks, the evidence, the smallest correction and the task that carries it; nothing remains without a task.
- [ ] The inventory is published as a document of the repository (and so in Wiki.js) without addresses or names the publication rules exclude, and the catalog is corrected where it disagreed with reality.
- [ ] What only a person in a browser can verify is listed as the operator's acceptance step, separate from the automated checks.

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
