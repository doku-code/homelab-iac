---
title: 'M026 — Platform accessibility and authentication: every service reachable, signed in and verified as a person uses it'
description: Inventory, Homepage, DNS, TLS and routes, Authentik, machine credentials, request logs and synthetic checks, so that each service is usable by its human and automated consumers
published: true
tags:
- milestone
- active
- accessibility
- authentik
- homepage
- observability
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# M026 — Platform accessibility and authentication: every service reachable, signed in and verified as a person uses it

> **ID:** M026 · **Type:** milestone · **Status:** active · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [45a7a0c1d024](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/45a7a0c1d02460af0cb65c81199b2f2569269568/milestones/M026-platform-accessibility-and-authentication-every-service-reac.md) · `milestones/M026-platform-accessibility-and-authentication-every-service-reac.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M026-platform-accessibility-and-authentication-every-service-reac.md)
>
> **Related:** [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio) · [TASK-099 — Platform service inventory and remediation matrix: every deployed service against Homepage, DNS, routes, Authentik, NetBox and monitoring](/tasks/task-099-platform-service-inventory-and-remediation-matrix-every-depl) · [TASK-100 — Homepage audit and corrections: every card a usable destination (Hubble, Garage, Plane as legacy, OpenProject) and a test that keeps it so](/tasks/task-100-homepage-audit-and-corrections-every-card-a-usable-destinati) · [TASK-101 — Garage for people: the native administration interface at garage.doku-lab.net and an S3 object browser at storage.doku-lab.net behind Authentik](/tasks/task-101-garage-for-people-the-native-administration-interface-at-gar) · [TASK-102 — Authentik integration audit and remediation: applications, providers, outposts and flows against deployed services, Forgejo sign-in, documented exceptions](/tasks/task-102-authentik-integration-audit-and-remediation-applications-pro) · [TASK-103 — Request and authentication logs: access logs of Traefik and the edge pair with redaction, Authentik and outpost logs in Loki, an accessibility dashboard](/tasks/task-103-request-and-authentication-logs-access-logs-of-traefik-and-t) · [TASK-104 — Automated accessibility verification: synthetic checks of every user-facing URL (DNS, TLS, expected response or login redirect) with alerts and an overview](/tasks/task-104-automated-accessibility-verification-synthetic-checks-of-eve) · [TASK-062 — Service integration contract: Homepage, catalog and platform integration for every deployed service](/tasks/task-062-service-integration-contract-homepage-catalog-and-platform-i) · [TASK-092 — OpenProject on k3s through Argo CD: external PostgreSQL, Garage attachments, Phase, edge route and the platform integrations](/tasks/task-092-openproject-on-k3s-through-argo-cd-external-postgresql-garag) · [TASK-096 — Native OpenProject MCP for the lead and the workers: identities, permissions, the restricted worker path and durable messages](/tasks/task-096-native-openproject-mcp-for-the-lead-and-the-workers-identiti) · [TASK-098 — Plane retirement: disable its sync and broker, supersede Plane-only tasks, keep it recoverable, and the decommissioning proposal](/tasks/task-098-plane-retirement-disable-its-sync-and-broker-supersede-plane)

## Objective

The platform works as one system a person can enter, sign in to, operate and monitor: every active service is inventoried and classified, every Homepage card opens something usable, human sign-in goes through Authentik wherever the installed edition supports it and is a documented exception elsewhere, machine consumers keep their protocol-native credentials, failed requests can be traced in the logs, and synthetic checks watch each user-facing name. Reused tasks: TASK-062 (the permanent service contract and its consistency checks), TASK-092 (OpenProject's card and integration), TASK-096 (OpenProject's identities, API and MCP authentication and negative-access tests), TASK-098 (Plane's card and Authentik entry removed at cutover), TASK-066 (PBS, whose Authentik entry waits for the guest).



## Scope

In scope:

-

Out of scope:

-

## Expected deliverables

-

## Dependencies

-

## Acceptance criteria

- [ ] Every active service is inventoried and classified; every applicable Homepage card has a reachable, meaningful destination.
- [ ] Hubble's interface is usable by the operator; Garage has an appropriate destination and its S3 consumers work unchanged.
- [ ] Plane's and OpenProject's entries reflect the migration state; OpenProject is accessible after its deployment.
- [ ] Authentik's integrations are audited and corrected; Forgejo's authentication is verified; native sign-in is used where supported and each exception is documented.
- [ ] Machine-to-machine authentication still works everywhere; DNS, TLS and routing checks pass from the operator network.
- [ ] Authentication and routing logs are available without secrets; automated accessibility checks run and alert.
- [ ] Remaining issues are explicit tasks with evidence; the accessibility contract is documented and enforced for new services.
- [ ] Automated checks and the operator's own browser acceptance are reported separately.

## Verification evidence

| Criterion | Command / check | Result | Date |
|-----------|-----------------|--------|------|
| | | not verified | |

## Completion summary

_Not completed._
