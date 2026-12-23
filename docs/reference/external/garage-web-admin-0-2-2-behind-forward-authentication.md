---
title: Garage web admin 0.2.2 behind forward authentication
description: What Garage 2.6.0's built-in web interface loads and calls, how it authenticates, and what Traefik 3.7 forwardAuth and Authentik 2026.8.5's outpost do with its Authorization header
published: true
tags:
- api-reference
- current
- reference
- external
- garage
- authentik
- traefik
- edge
editor: markdown
date: '2026-12-22T00:00:00.000Z'
dateCreated: '2026-12-22T00:00:00.000Z'
---

# Garage web admin 0.2.2 behind forward authentication

> **ID:** REF-garage-web-admin-0-2-2-behind-forward-authentication · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-22 · **Source:** Homelab/homelab-iac · commit [c79f0c009d6d](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/c79f0c009d6db21a5c0ed3c087193f8da5ed968e/docs/reference/external/garage-web-admin-0-2-2-behind-forward-authentication.md) · `docs/reference/external/garage-web-admin-0-2-2-behind-forward-authentication.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/garage-web-admin-0-2-2-behind-forward-authentication.md)
>
> **Related:** [Garage](/docs/guides/garage) · [Garage v2 admin API](/docs/reference/external/garage-v2-admin-api) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k)

## Purpose

`https://garage.doku-lab.net` puts Garage's own web interface behind Authentik on the edge pair (#777,
[Garage guide](/docs/guides/garage#administration-interface)). This records what the interface needs from the
admin port, how it authenticates, and what the two components in front of it do with the admin token it sends.
Everything here was read in the source on 2026-12-22. Nothing was observed live.

## Endpoint or function

The interface (Garage v2.6.0, `src/api/admin/webadmin.rs`, cargo feature `webadmin`) is served by the admin port:

- `is_webadmin_path`: `/`, `/favicon.ico`, `/favicon.svg` and every path under `/ui/` \[verified: source\].
- `/` answers `302` to `/ui/` \[verified: source\].
- Under `/ui/`, a known file is served as itself and any other path gets `index.html` (the single-page application's
  routes) \[verified: source\].
- No token is needed for these paths. Every other path goes to the admin API's router.

The pinned interface is garage-webadmin v0.2.2 (Garage's `nix/webadmin.nix`, `rev = "v0.2.2"`), built with
`npm run build:integrated` = `vite build --base=/ui/ --mode integrated` \[verified: source\].
`.env.integrated` sets `VITE_API_HOST=/` and `VITE_FORCE_API_HOST=TRUE` \[verified: source\]. So the API origin is the
page's own, and the sign-in form offers no other origin (`isOriginForced`) \[verified: source\].

API calls: `src/` calls 38 of the 51 paths of `garage-admin-v2.json` \[verified: source\], 14 with GET and 24 with
POST, all literal `client.GET("/v2/…")` / `client.POST("/v2/…")` (openapi-fetch); no other call form exists in `src/`.
The list is `GARAGE_WEBADMIN_CALLS` in `tests/edge.py`. Never called:

- `/check`, `/health`, `/metrics`;
- `GetBlockInfo`, `GetWorkerInfo`, `ImportKey`, `InspectObject`, `ListBlockErrors`, `ListBucketsInfo`,
  `ListKeysInfo`, `PurgeBlocks`, `RetryBlockResync`, `RevertClusterLayout`.

## Parameters

| Name | Type | Required | Description |
|------|------|----------|-------------|
| admin token | string | yes | typed into the sign-in form; checked with `GetCurrentAdminTokenInfo`, `GetNodeInfo?node=self`, `GetClusterStatus` (`fetchAuthenticated`) \[verified: source\] |
| `authRequestHeaders` (Traefik) | list | no | the request headers copied to the auth server; empty: all of them \[verified: source\] |
| `trustForwardHeader` (Traefik) | bool | no | unset: the legacy header writer (with a warning); `false`: incoming `X-Forwarded-*` dropped \[verified: source\] |
| `intercept_header_auth` (Authentik proxy provider) | bool | no | default true \[verified: source\]; see the limitations |

## Request

What the interface sends after its sign-in \[verified: source, `src/utils/create-api-client.ts`\]:

```http
GET /v2/ListBuckets HTTP/1.1
Host: garage.doku-lab.net
Authorization: Bearer <admin token>
Cookie: <Authentik session cookie of the name>
```

The token stays in the browser's `localStorage` under `authenticated`, until the interface's *Log out*
\[verified: source, `src/store.ts`\].

What Traefik v3.7.20's forwardAuth sends to Authentik with `trustForwardHeader: false` and
`authRequestHeaders: [Cookie]` (`writeHeader` in `forward.go`) \[verified: source\]:

1. It copies the request's headers and drops the hop-by-hop ones and every incoming `X-Forwarded-*`.
2. It keeps only `Cookie` (`filterForwardRequestHeaders`).
3. It then sets its own values: `X-Forwarded-For`, `-Method`, `-Proto` (`https` from the TLS connection),
   `-Port`, `-Host` and `-Uri`.

`Authorization` does not reach Authentik.

## Response

The outpost in forward mode (`mode_forward.go`, `checkAuth` in `auth.go`) \[verified: source\]:

1. The session cookie is checked first.
2. Without a session, it checks the claims cache.
3. Then any `Authorization: Bearer` value is POSTed to Authentik's token introspection endpoint
   (`attemptBearerAuth`).
4. Then HTTP Basic.

So without the `Cookie`-only filter, an API call made without an Authentik session would submit Garage's admin token
to Authentik.

Garage answers an admin API call without a valid token with `403` (`Error::forbidden` in
`src/api/admin/api_server.rs`, mapped to `StatusCode::FORBIDDEN` in `src/api/common/common_error.rs`); the Garage
check in `scripts/sso-check.py` expects exactly that \[verified: source\].

## Usage example

The site in `ansible/vars/edge.yml` (abridged):

```yaml
- name: garage
  backend: "http://192.168.0.13:30190"
  lan_only: true
  hsts: true
  authentik: true
  allow: [/, /favicon.ico, /favicon.svg, "/ui/*", /v2/GetClusterStatus, ...]   # the 38 calls
```

The middleware the edge proxy role renders from it:

```yaml
authentik:
  forwardAuth:
    address: http://192.168.0.54:9000/outpost.goauthentik.io/auth/traefik
    trustForwardHeader: false
    authRequestHeaders: [Cookie]
```

## Known limitations

- **No object browsing.** The interface shows a bucket's object count and size, quotas, aliases, keys, website
  setting and incomplete-upload cleanup (`src/pages/buckets`); it has no object listing, preview, upload or download.
  The admin API has no listing endpoint; `InspectObject` reads one named key's metadata and the interface does not
  call it \[verified: source\].
- **`intercept_header_auth` does not keep the outpost from using the header.** In 2026.8.5 it is read only in
  `redirectToStart` (`oauth.go`): with it set and an `Authorization` header present, an unauthenticated request gets
  `401` instead of the redirect. `checkAuth` introspects a Bearer token whatever its value \[verified: source\].
- The interface's API list changes with its release: read it again when Garage (its catalog app) is upgraded.
  `tests/edge.py` fails on a new catalog version for that reason.
- `trustForwardHeader` unset makes Traefik log a warning and use its legacy header writer; set it explicitly
  \[verified: source\].

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-22 | read the source archives named in `source` | the behaviour above; not yet verified against a live call (the guide's deployment step 6, `make sso-check SSO_APPLICATIONS=garage`, is the live check) |
