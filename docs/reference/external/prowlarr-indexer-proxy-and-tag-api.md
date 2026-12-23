---
title: Prowlarr indexer proxy and tag API
description: 'Prowlarr v1 API for indexer proxies (FlareSolverr) and tags as media-connect uses them: schema, create, update, test, fields and defaults'
published: true
tags:
- api-reference
- current
- reference
- external
- media
- prowlarr
- flaresolverr
editor: markdown
date: '2026-12-23T00:00:00.000Z'
dateCreated: '2026-12-23T00:00:00.000Z'
---

# Prowlarr indexer proxy and tag API

> **ID:** REF-prowlarr-indexer-proxy-and-tag-api · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-23 · **Source:** Homelab/homelab-iac · commit [4c257bcc1260](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/4c257bcc1260a230a133bc6906ce1fdce48de5c2/docs/reference/external/prowlarr-indexer-proxy-and-tag-api.md) · `docs/reference/external/prowlarr-indexer-proxy-and-tag-api.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/prowlarr-indexer-proxy-and-tag-api.md)

## Purpose

`scripts/media-connect.py` (#800) declares FlareSolverr as Prowlarr's indexer proxy and ensures the tag that routes
an indexer through it ([media stack guide](/docs/guides/media-stack#in-prowlarr)). These are the endpoints, fields
and save rules it relies on. Base URL: `http://<prowlarr>:9696/prowlarr/api/v1`, header `X-Api-Key`.

## Endpoint or function

Indexer proxies share the provider controller of the Servarr family (`Prowlarr.Api.V1/ProviderControllerBase.cs`;
`IndexerProxies/IndexerProxyController.cs` names the resource `indexerProxy`) \[verified: source\]:

| Call | What it does |
|---|---|
| `GET /indexerProxy` | every proxy: `id`, `name`, `implementation`, `configContract`, `fields`, `tags` |
| `GET /indexerProxy/schema` | one template per implementation, every field at its default |
| `POST /indexerProxy[?forceSave=true]` | creates; when the definition is enabled it is **tested first** (`forceSave` only turns warnings into non-failures) |
| `PUT /indexerProxy/{id}[?forceSave=true]` | updates; tested first unless disabled or `forceSave=true` |
| `DELETE /indexerProxy/{id}` | removes (never used by the script) |
| `POST /indexerProxy/test` | tests a resource without saving (the lead's check after an apply) |
| `PUT /indexerProxy/bulk`, `DELETE /indexerProxy/bulk` | disabled for indexer proxies (`NotImplementedException`) |
| `GET /tag`, `POST /tag` `{"label": …}` | the tags: `id`, `label` |

## Parameters

FlareSolverr's settings (`IndexerProxies/FlareSolverr/FlareSolverrSettings.cs`) \[verified: source\]:

| Field (`fields[].name`) | Type | Default | Rule |
|---|---|---|---|
| `host` | string | `http://localhost:8191/` | not empty |
| `requestTimeout` | int, seconds, advanced | `60` | 1 to 180; sent to FlareSolverr as `maxTimeout` |

`implementation` and `configContract`: `FlareSolverr`, `FlareSolverrSettings`. Prowlarr routes an indexer's requests
through a proxy when the indexer and the proxy share a tag \[verified: source, the guide's manual steps\].

## Request

The script takes the FlareSolverr template from `GET /indexerProxy/schema`, sets `host`, `name` and `tags`, and
posts it; every other field keeps Prowlarr's default. A correction is a `PUT` of the proxy as read, with only
`host` and `tags` changed.

## Response

`POST /tag` returns the tag with its `id`; `POST /indexerProxy` returns the saved resource. A failed test before saving
answers 400 with the validation failures (the script then stops with the status and a redacted body) \[inferred: the
provider controller's validation path\].

## Usage example

`make media-connect MEDIA_CONNECT_PLAN=yes` prints, on a Prowlarr without them:

```text
plan: prowlarr: tag flaresolverr
plan: prowlarr: indexer proxy FlareSolverr (http://flaresolverr:8191/, tag flaresolverr)
plan: 2 change(s) in Prowlarr's tag and indexer proxy; nothing written
```

## Known limitations

- Read from the source's `develop` branch, not from the pinned release's tag; the provider controller has kept this
  shape across the Servarr family. Revalidate if a Prowlarr upgrade changes the schema's field names.
- The script tells its proxy by implementation (`FlareSolverr`); two such proxies are refused, not merged.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-23 | read the Prowlarr source (FlareSolverrSettings, ProviderControllerBase, IndexerProxyController) | fields, defaults and save rules as above |
| 2026-12-23 | `tests/media.py` against a stand-in API | create, unchanged rerun, correction, refusal, plan; not verified against a live Prowlarr |
