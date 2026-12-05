---
title: External references
description: 'External references: index of docs/reference/external/ in the homelab-iac repository'
published: true
tags:
- index
editor: markdown
---

# External references

> Generated from the repository: [docs/reference/external/](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/)

## Documents

| Document | Status | Summary |
|----------|--------|---------|
| [External technical references](/docs/reference/external/readme) |  |  |
| [Forgejo 17.0.1: which workflow files Actions reads](/docs/reference/external/forgejo-17-0-1-which-workflow-files-actions-reads) | current | Forgejo runs every *.yml/*.yaml found recursively in the first existing of .forgejo/workflows, .gitea/workflows, .github/workflows; IsWorkflow matches by plain path prefix |
| [Forgejo Actions 17.0: artifact actions and job logs](/docs/reference/external/forgejo-actions-17-0-artifact-actions-and-job-logs) | current | On Forgejo 17.0.1 upstream upload/download-artifact v4 stop with GHESNotSupportedError; pin the Forgejo fork's GHES-check-disabled commits; job logs come from the jobs API by job id |
| [Garage v2 admin API](/docs/reference/external/garage-v2-admin-api) | current | Garage v2.6.0 admin API v2 endpoints, auth, layout, buckets, keys, metrics and health as TASK-068 uses them; the TrueNAS catalog app's configuration |
| [Helm charts and TrueNAS apps: bundled data services and external-service settings](/docs/reference/external/helm-charts-and-truenas-apps-bundled-data-services) | current | Chart values that switch on bundled databases, caches, brokers and object stores, their defaults and external settings; what the TrueNAS apps and Phase bundle. |
| [NetBox 4.7 REST API, chart 8.3.107 and the netbox.netbox collection](/docs/reference/external/netbox-4-7-rest-api-chart-8-3-107-and-the-netbox-netbox-coll) | current | What the NetBox deployment and reconciliation rely on: chart values, superuser and v2 tokens, filters used by the sync, nb_inventory behaviour. |
| [Wiki.js 3.4: requirements, container settings and migration from 2.x](/docs/reference/external/wiki-js-3-4-requirements-container-settings-and-migration-fr) | current | Wiki.js 3 needs PostgreSQL 17 or 18 with ltree and pg_trgm; a 2.x wiki is not upgraded in place but exported as a package from its administration area and imported into a new 3.x instance. |
| [Windmill 1.864 schedule failure handling and the VictoriaMetrics import API](/docs/reference/external/windmill-1-864-schedule-failure-handling-and-the-victoriamet) | current | Windmill CE has no schedule error handler (Enterprise only); wmill script state; VictoriaMetrics /api/v1/import/prometheus for pushed job status. |
