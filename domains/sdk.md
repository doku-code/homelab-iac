---
title: SDK catalog and interfaces
description: 'Domain: The DokuLab repositories and packages, and the external interfaces used.'
published: true
tags:
- domain
editor: markdown
---

# SDK catalog and interfaces

> The DokuLab repositories and packages, and the external interfaces used. Documents whose front matter names one of: `packages`, `sdk`, `type:api-reference`, `type:cli-reference`, `type:library-reference`. [All domains](/domains)

| Document | Type | Status | Summary |
|----------|------|--------|---------|
| [bpg/proxmox 0.112.0: NFS storage, download_file and datastores](/docs/reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file) | api-reference | current | proxmox_storage_nfs, proxmox_download_file and proxmox_datastores in provider 0.112.0, their replacement and checksum behaviour, mock limits, and the Proxmox privileges they need |
| [Forgejo 17 Actions: workflows of fork pull requests need approval](/docs/reference/external/forgejo-17-actions-workflows-of-fork-pull-requests-need-appr) | api-reference | current | Which pull requests need approval before their workflows run in Forgejo 17, who approves, trust and its expiry, pull_request_target; the API that lists jobs waiting for a label. |
| [Forgejo 17.0.1: which workflow files Actions reads](/docs/reference/external/forgejo-17-0-1-which-workflow-files-actions-reads) | api-reference | current | Forgejo runs every *.yml/*.yaml found recursively in the first existing of .forgejo/workflows, .gitea/workflows, .github/workflows; IsWorkflow matches by plain path prefix |
| [Forgejo Actions 17.0: artifact actions and job logs](/docs/reference/external/forgejo-actions-17-0-artifact-actions-and-job-logs) | api-reference | current | On Forgejo 17.0.1 upstream upload/download-artifact v4 stop with GHESNotSupportedError; pin the Forgejo fork's GHES-check-disabled commits; job logs come from the jobs API by job id |
| [Garage v2 admin API](/docs/reference/external/garage-v2-admin-api) | api-reference | current | Garage v2.6.0 admin API v2 endpoints, auth, layout, buckets, keys, metrics and health as TASK-068 uses them; the TrueNAS catalog app's configuration |
| [NetBox 4.7 REST API, chart 8.3.107 and the netbox.netbox collection](/docs/reference/external/netbox-4-7-rest-api-chart-8-3-107-and-the-netbox-netbox-coll) | api-reference | current | What the NetBox deployment and reconciliation rely on: chart values, superuser and v2 tokens, filters used by the sync, nb_inventory behaviour. |
| [TrueNAS 25.10.7 API: boot pool, apps pool and firmware entries](/docs/reference/external/truenas-25-10-7-api-boot-pool-apps-pool-and-firmware-entries) | api-reference | current | Observed behaviour of boot.attach, boot.detach, boot.get_state, app.update, docker.update and filesystem.get on TrueNAS 25.10.7 (2026-12-06/07) |
| [Windmill 1.864 schedule failure handling and the VictoriaMetrics import API](/docs/reference/external/windmill-1-864-schedule-failure-handling-and-the-victoriamet) | api-reference | current | Windmill CE has no schedule error handler (Enterprise only); wmill script state; VictoriaMetrics /api/v1/import/prometheus for pushed job status. |
| [DokuLab engineering program](/docs/architecture/dokulab-program) | architecture | current | Roadmap, repositories, package contracts, milestones, acceptance scenarios and the registry of actual repositories, packages, versions and consumers of the DokuLab program. |
| [forgejo-runner 13.0.0 configuration: capacity, timeouts, container options and limits, valid volumes, cache](/docs/reference/external/forgejo-runner-13-0-0-configuration-capacity-timeouts-contai) | cli-reference | current | What config.yml of forgejo-runner 13.0.0 offers for capacity, job and shutdown timeouts, container resource limits, valid_volumes, docker_host and the cache server, verified in the v13.0.0 source. |
| [Proxmox Backup Server 4.2: unattended installation, proxmox-backup-manager and the cluster side](/docs/reference/external/proxmox-backup-server-4-2-unattended-installation-proxmox-ba) | cli-reference | current | PBS 4.2-1 ISO, proxmox-auto-install-assistant 9.2.14 answer file and prepare-iso, proxmox-backup-manager datastore/job/token/ACL/OpenID commands, proxmox-backup-client 4.2.15 key commands and client-… |
| [systemd-resolved 257 - server switching and routing domains](/docs/reference/external/systemd-resolved-257-server-switching-and-routing-domains) | cli-reference | current | How systemd-resolved 257 (Debian 13) picks and switches DNS servers and routes a name to scopes: from the v257.13 man pages and source. |
| [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) | decision | accepted | The lead session runs the DokuLab program under a standing authorization with a short operator decision list; SDKs in doku-automation, platform in doku-platform; homelab-iac stays the consumer. |
| [Wiki.js documentation portal](/docs/guides/wiki) | guide | current | How the DokuLab documentation reaches Wiki.js from Git: the export, the portal and domain pages, provenance, removed pages, the SDK repositories, the alerts, who can read it and what to back up. |
| [Helm charts and TrueNAS apps: bundled data services and external-service settings](/docs/reference/external/helm-charts-and-truenas-apps-bundled-data-services) | library-reference | current | Chart values that switch on bundled databases, caches, brokers and object stores, their defaults and external settings; what the TrueNAS apps and Phase bundle. |
| [Plane 1.5.1 on an external S3 store, and Garage v2.6.0's S3 API](/docs/reference/external/plane-1-5-1-external-s3-and-garage-s3-api) | library-reference | current | Which values and variables of plane-ce 1.9.2 and Plane 1.5.1 select an external S3 store, how uploads and downloads reach the browser, and what Garage v2.6.0 supports of what Plane uses |
| [Wiki.js 3.4: requirements, container settings and migration from 2.x](/docs/reference/external/wiki-js-3-4-requirements-container-settings-and-migration-fr) | library-reference | current | Wiki.js 3 needs PostgreSQL 17 or 18 with ltree and pg_trgm; a 2.x wiki is not upgraded in place but exported as a package from its administration area and imported into a new 3.x instance. |
| [Wiki.js 3.5: Git storage pull, navigation menus, guest access and the metrics endpoint](/docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics) | library-reference | current | Wiki.js 3.5.0 from its source: a pull applies the diff since the last agreed commit (deletes, moves), dotfiles ignored, menus in the database, guests denied, metrics endpoint. |
| [doku-ansible-collection](/repositories/doku-ansible-collection) | repository | v0.1.0 | doku-automation/doku-ansible-collection, release v0.1.0 |
| [doku-netbox-sdk](/repositories/doku-netbox-sdk) | repository | v0.2.1 | doku-automation/doku-netbox-sdk, release v0.2.1 |
| [doku-tofu-modules](/repositories/doku-tofu-modules) | repository | v1.0.0 | doku-automation/doku-tofu-modules, release v1.0.0 |
| [renovate-config](/repositories/renovate-config) | repository | v1.0.0 | doku-platform/renovate-config, release v1.0.0 |
