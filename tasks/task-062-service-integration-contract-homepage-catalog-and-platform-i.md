---
title: 'TASK-062 — Service integration contract: Homepage, catalog and platform integration for every deployed service'
description: Every deployed service gets its Homepage entry, DNS, TLS, auth, Phase, NetBox, monitoring, backup and documentation integrations, checked by a test; Plane and Renovate first
published: true
tags:
- task
- in-progress
- program
- homepage
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-062 — Service integration contract: Homepage, catalog and platform integration for every deployed service

> **ID:** TASK-062 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [63e240672d8d](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/63e240672d8d2c7492ef4472dd56da3304288518/tasks/TASK-062-service-integration-contract-homepage-catalog-and-platform-i.md) · `tasks/TASK-062-service-integration-contract-homepage-catalog-and-platform-i.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-062-service-integration-contract-homepage-catalog-and-platform-i.md)
>
> **Related:** [TASK-055 — Plane Community Edition on k3s: deployment, data services, authentication and backups](/tasks/task-055-plane-community-edition-on-k3s-deployment-data-services-auth) · [TASK-054 — Renovate on k3s: scheduled CronJob, shared presets, explicit onboarding, pull requests only](/tasks/task-054-renovate-on-k3s-scheduled-cronjob-shared-presets-explicit-on) · [TASK-039 — Charcoal Titanium: one design system for the services' interfaces](/tasks/task-039-charcoal-titanium-one-design-system-for-the-services-interfa) · [DokuLab engineering program](/docs/architecture/dokulab-program)

## Goal

A deployed service is not operationally complete until it is integrated into the platform. The integrations it
needs are the Homepage directory entry, DNS, TLS and edge routing, authentication, Phase credentials, NetBox,
monitoring, backup and documentation. Plane and Renovate are fixed first.

## Context

- The operator noticed on 2026-12-04 that Plane (TASK-055) and Renovate (TASK-054) are missing from Homepage.
- Homepage is the central service directory (`services/homepage/config/services.yaml`, Charcoal Titanium design
  system TASK-039). A headless service gets an operational entry linked to an existing interface, never an
  invented dashboard.

## Acceptance criteria

- [ ] Homepage entries for Plane (application, health indicator) and Renovate (headless: link to its Forgejo
      activity or documentation, CronJob health), in the existing groups and style
- [ ] The service integration contract is recorded in the project instructions (`AGENTS.md`), in the service
      deployment documentation, and as an acceptance-criteria checklist for new service tasks
- [ ] An offline test checks catalog/Homepage consistency: every routed host (IngressRoute or edge route) has a
      Homepage entry or an explicit, justified exemption
- [ ] Audit of recently deployed services; any missing integration becomes a corrective item

## Verification

`.venv/bin/python tests/homepage.py`, the new consistency test, `make docs-maps-check`, `.venv/bin/harness check`;
live: Homepage shows the entries after the Argo CD sync (checked by the lead).

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Homepage and contract | 17ffad4, 6486886, dbf7e86, review fixes 5343e13, f209f92, d1e0099: cards for Plane (health on /api/instances/), Renovate (bot's Forgejo page, last CronJob run, late after one missed run), Hubble; AGENTS.md contract; GUIDE-adding-a-service; tests/service-integration.py | review-062: ship after 2 should-fix, re-review ship; verified as claude-worker (homepage, homepage-k3s, service-integration, theme, edge, renovate, plane; check-quality; harness check 0 errors; docs maps; gitleaks) | 2026-12-04 |

## Completion summary

_Not completed._
