---
title: Grafana 13.3.1 playlist resource API and service accounts
description: Playlists reconciled through the playlist.grafana.app/v1 resource API with a stable name; service account and token endpoints; what the Viewer role reaches in the open-source edition
published: true
tags:
- api-reference
- current
- reference
- external
editor: markdown
date: '2026-12-12T00:00:00.000Z'
dateCreated: '2026-12-12T00:00:00.000Z'
---

# Grafana 13.3.1 playlist resource API and service accounts

> **ID:** REF-grafana-13-3-1-playlist-resource-api-and-service-accounts · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-12 · **Source:** Homelab/homelab-iac · commit [4560db95f9d1](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/4560db95f9d18576573458b821974c53e983bc1b/docs/reference/external/grafana-13-3-1-playlist-resource-api-and-service-accounts.md) · `docs/reference/external/grafana-13-3-1-playlist-resource-api-and-service-accounts.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/grafana-13-3-1-playlist-resource-api-and-service-accounts.md)

## Purpose

The Rack Display folder (work package #467) needs a playlist with a **stable identifier** that Git reconciles, and a
read-only identity for the kiosk. Read from the source at the tag `v13.3.1` (`apps/playlist`, `pkg/api/playlist.go`,
`pkg/registry/apps/playlist`, `pkg/services/serviceaccounts`); nothing here was run against a Grafana.
Guide: [Rack Display](/docs/guides/rack-display).

## The two playlist interfaces

- **Legacy** `POST/PUT/GET/DELETE /api/playlists[/:uid]` — \[verified: source\] marked *Deprecated* in the source ("Please
  refer to the new API"); it is a wrapper over the resource API. `POST` takes no identifier: Grafana generates the uid, so
  it cannot give the playlist a stable uid.
- **Resource API** `playlist.grafana.app/v1` (also `v0alpha1`) — \[verified: source\] a Kubernetes-style API served under
  `/apis/playlist.grafana.app/v1/namespaces/<namespace>/playlists`, namespace `default` for organisation 1. The object's
  `metadata.name` **is** the playlist's uid, chosen by the client. Chosen here.

## Endpoint

`POST /apis/playlist.grafana.app/v1/namespaces/default/playlists` creates; `GET`, `PUT` and `DELETE` on
`…/playlists/<name>` read, replace and delete. `PUT` carries `metadata.resourceVersion` of the object it replaces
(optimistic concurrency; the legacy wrapper does the same: it reads the object, copies its `resourceVersion`, updates).
— \[verified: source\]

## Request

```json
{"apiVersion": "playlist.grafana.app/v1", "kind": "Playlist",
 "metadata": {"name": "rack-display"},
 "spec": {"title": "DokuLab — Rack Display", "interval": "30s",
          "items": [{"type": "dashboard_by_uid", "value": "rack-infrastructure"}]}}
```

Item types: `dashboard_by_uid`, `dashboard_by_tag`, `dashboard_by_id` (deprecated). An item may carry its own
`interval` (optional, falls back to `spec.interval`). — \[verified: source, `apps/playlist/kinds/playlist.cue`\]

## Permissions

Actions `playlists:read` (fixed role *playlists:reader*, granted to Viewer, Editor, Admin) and `playlists:write`
(*playlists:writer*, Editor and Admin). A Viewer can therefore **list and play** playlists, not change them. —
\[verified: source, `pkg/registry/apps/playlist/accesscontrol.go`\]

## Service accounts

- `GET /api/serviceaccounts/search?query=<name>` (action `serviceaccounts:read`); `POST /api/serviceaccounts` with
  `{"name", "role", "isDisabled"}` (`role` is `Viewer`, `Editor`, `Admin` or `None`); `PATCH /api/serviceaccounts/:id`;
  `GET|POST /api/serviceaccounts/:id/tokens` (`{"name", "secondsToLive"}`: 0 or absent never expires; the `key` of the
  answer is shown once); `DELETE /api/serviceaccounts/:id/tokens/:tokenId`. — \[verified: source,
  `pkg/services/serviceaccounts/api/api.go`, `models.go`\]
- A token is sent as `Authorization: Bearer <key>`; `GET /api/user` answers with the service account's own login.
  — \[inferred\]

## What the Viewer role reaches (open-source edition)

\[inferred, from the fixed roles of the source and Grafana's documented permission model; **not run**\]

- Every dashboard and folder of the organisation (folder and dashboard permissions can be narrowed per folder, but a
  service account then needs the folder permission **and** an organisation role).
- **Every data source's query action** (`datasources:query` is part of the Viewer's fixed role): per-data-source
  permissions that would restrict it are an Enterprise/Cloud feature. Under the role `None` a service account reads no
  data source, so a dashboard renders no data.
- It cannot write dashboards, playlists, data sources or users, nor create tokens.

## Known limitations

- The token cannot be read back from Grafana; a lost token is replaced by a new one (the old one deleted).
- The resource API is `v1` in 13.3.1 and `v0alpha1` is also served; the project uses `v1`. A later release may change
  it: revalidate on a Grafana upgrade.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-12 | source of `v13.3.1` read (files above) | endpoints, types and fixed roles as written; no live call |
