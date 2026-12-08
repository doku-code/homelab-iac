---
title: 'Homepage v2.8.0 service widgets: credentials each needs'
description: Which native Homepage widgets exist for the dashboard's services and what credential each needs; why none was added in TASK-133
published: true
tags:
- api-reference
- current
- reference
- external
- homepage
editor: markdown
date: '2026-12-08T00:00:00.000Z'
dateCreated: '2026-12-08T00:00:00.000Z'
---

# Homepage v2.8.0 service widgets: credentials each needs

> **ID:** REF-homepage-v2-8-0-service-widgets-credentials-each-needs · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-08 · **Source:** Homelab/homelab-iac · commit [c718399ce5a7](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/c718399ce5a7de2cfc93f4556ebb7b0c7482dc27/docs/reference/external/homepage-v2-8-0-service-widgets-credentials-each-needs.md) · `docs/reference/external/homepage-v2-8-0-service-widgets-credentials-each-needs.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/homepage-v2-8-0-service-widgets-credentials-each-needs.md)
>
> **Related:** [TASK-133 — Homepage reconciled with the service inventory: no retired service, no installation placeholder, native widgets where they exist](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-133-homepage-reconciled-with-the-service-inventory-no-retired-se.md) · [TASK-127 — Proxmox Backup Server on the dashboard: the native widget with a read-only identity, and backup monitoring with alerts](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-127-proxmox-backup-server-on-the-dashboard-the-native-widget-wit.md) · [M026 — Platform accessibility and authentication: every service reachable, signed in and verified as a person uses it](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M026-platform-accessibility-and-authentication-every-service-reac.md)

## Purpose

The dashboard's live values come from its own sidecar (`services/homepage/metrics/server.py`), which holds a
PVEAuditor token (read-only) and, outside that, the qBittorrent login (full control), the Plex token and a Jellyfin
key (server-wide): only the Proxmox token is read-only. A native widget runs in
the Homepage container and needs its credential there. This page records, per service on the dashboard, whether a
native widget exists in v2.8.0 and what it needs, so that a widget is added only where its credential is not an
administrator's. Read from the documentation tree of the tag v2.8.0 and, for Grafana, the widget's source.

## Widgets of the dashboard's services

| Service | Native widget | Credential the widget needs (rows marked \[unverified\] were not re-read) | Appropriate without a privileged credential? |
|---|---|---|---|
| AdGuard Home | `adguard` | web interface username and password | No: AdGuard Home has no read-only user |
| Argo CD | `argocd` | API token; the docs recommend a local account with the `apiKey` capability and `role:readonly` | Yes, with a new read-only account (lead creates it) |
| Authentik | `authentik` | API token of a user with "Can view User" and "Can view Event" (global) | No: user and event data of the identity provider |
| Forgejo (`gitea`) | `gitea` | API token with notification, repository and issue read permissions | Yes, a scoped read-only token of a bot account (lead creates it) |
| Grafana | `grafana` | username and password; calls `/api/admin/stats` | No: the statistics endpoint needs a server administrator |
| Home Assistant | `homeassistant` | long-lived access token of a user | No: a token acts as its user on the whole API |
| Jellyfin | `jellyfin` | API key (server-wide, administrator) \[unverified\] | No; the sidecar already shows the sessions |
| Nextcloud | `nextcloud` | username and password, or the `NC-Token` (serverinfo token set by the administrator) | Yes with the `NC-Token` only (read-only server information) |
| pfSense | `pfsense` | the pfSense REST API package and a login \[unverified\] | No: it means installing a package on the router |
| Proxmox VE | `proxmox` | API token \[unverified\] | The sidecar's PVEAuditor token would do; the node cards already show more |
| Proxmox Backup Server | `proxmoxbackupserver` | API token \[unverified\] | TASK-127 |
| qBittorrent | `qbittorrent` | web login (full control) \[unverified\] | No; the sidecar already shows the transfer graph |
| Radarr, Sonarr, Prowlarr, Seerr | `radarr`, `sonarr`, `prowlarr`, `seerr` | the application's API key (administrator) \[unverified\] | No |
| TrueNAS | `truenas` | API key \[unverified\] | No: the dashboard reads the NAS from the monitoring stack, never its API |
| Any PromQL value | `prometheusmetric` | none (a URL and queries) | Yes; it would read VictoriaMetrics like the sidecar does |
| Garage, Headlamp, Hubble, NetBox, OpenProject, Phase, Renovate, Vaultwarden, Windmill, Wiki.js, PostgreSQL, k3s | none | | |

k3s: Homepage's Kubernetes integration needs a service account token with cluster read access; the dashboard
runs without one on purpose (`config/kubernetes.yaml` is `mode: disabled`, `automountServiceAccountToken: false`).

## Known limitations

- A widget whose credential is missing shows an API error on the card instead of hiding: the Homepage container has
  no optional secret plumbing for widgets yet (TASK-127 adds it for the PBS card).
- `prometheusmetric` adds a block of up to four values under the card, which turns a short card into a tall one; the
  layout pairs short and tall cards (`custom.js` `TALL_CARDS`), so it changes the page.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-08 | read the v2.8.0 documentation (widget list, adguard-home, argocd, authentik, gitea, grafana, homeassistant, nextcloud, prometheusmetric) and the grafana widget's source | as in the table; the other rows from the widget list, not re-read one by one |
