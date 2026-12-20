---
title: Penpot 2.20.0 deployment readiness
description: 'Penpot 2.20.0 and chart penpot-1.17.0: versions, dependencies, MCP architecture (a connected browser tab is required), chosen values for #683, one Valkey exception'
published: true
tags:
- investigation
- current
- penpot
- mcp
- k3s
- argocd
- data-services
editor: markdown
date: '2026-12-20T00:00:00.000Z'
dateCreated: '2026-12-20T00:00:00.000Z'
---

# Penpot 2.20.0 deployment readiness

> **ID:** INV-penpot-2-20-deployment-readiness · **Type:** investigation · **Status:** current · **Updated:** 2026-12-20 · **Source:** Homelab/homelab-iac · commit [7c13cc9534ef](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/7c13cc9534ef9b340b3176c5029d4fe166bc1c83/docs/investigations/penpot-2-20-deployment-readiness-chart-1-17-mcp-and-data-services.md) · `docs/investigations/penpot-2-20-deployment-readiness-chart-1-17-mcp-and-data-services.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/penpot-2-20-deployment-readiness-chart-1-17-mcp-and-data-services.md)
>
> **Related:** [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [Adding a service](/docs/guides/adding-a-service) · [Data services: inventory and consolidation](/docs/architecture/data-services) · [Backup and recovery](/docs/architecture/backup-and-recovery) · [agent-compute-01: the headless orchestration VM](/docs/guides/agent-compute)

This is work package #682 (parent #681). It is an assessment only: nothing was deployed or applied. This document
specifies versions and values for the deployment work package (#683) and the facts the MCP work package (#684) starts
from. Each fact is marked one of three ways:

- **Verified**: read in the released source or in the artifact named next to it.
- **Documented**: stated by upstream's documentation, not checked against code.
- **Assumption**: still to be confirmed during deployment.

## Question

Can Penpot and its official MCP server run here on our conventions (Argo CD, shared PostgreSQL, Garage, Phase,
Authentik), with which versions and values, and do agents need an open browser session to use MCP?

## Method

The released artifacts were read directly, not summaries: the chart archive of the repository index, the source tree at
the tag `2.20.0` (documentation, frontend proxy configuration, backend sources, migrations) and the registry's image
metadata. Facts were compared with this repository's conventions (files in `source_paths`).

### Sources (read on 2026-12-20)

| What | Version | Where |
| --- | --- | --- |
| Penpot | **2.20.0** (latest stable, 2026-12-09) | GitHub releases `penpot/penpot`, tag `2.20.0` |
| Helm chart | **penpot-1.17.0** (2026-12-10), `appVersion: 2.20.0` | `https://helm.penpot.app/index.yaml`. Archive `penpot-1.17.0.tgz`, sha256 `901b6d19…37a6b0d`, which matches the index digest |
| MCP server | ships with Penpot 2.20.0: image `penpotapp/mcp:2.20.0`, source `mcp/` in `penpot/penpot` at `2.20.0` | The old `penpot/penpot-mcp` repository is **archived** (last push 2026-03-19). It is not authoritative |
| Configuration guide | tag `2.20.0` | `docs/technical-guide/configuration.md` (sections Valkey, Database, Storage, MCP, MCP sign-in, Secret key, Registration, OIDC) |
| MCP help page | tag `2.20.0` | `docs/mcp/index.md` (published as help.penpot.app/mcp/) and `mcp/README.md` |
| Frontend proxy | tag `2.20.0` | `docker/images/files/nginx.conf.template`, `nginx-mcp-locations.conf.template`, `nginx-entrypoint.sh` |
| Backend S3 client | tag `2.20.0` | `backend/src/app/storage/s3.clj` |
| Release notes | tag `2.20.0` | `CHANGES.md` |

Image digests of the `2.20.0` tags (Docker Hub, amd64 and arm64):

| Image | Digest |
| --- | --- |
| `penpotapp/frontend:2.20.0` | `sha256:5b4669098f62e3d4dffc1fb692322bb3a2e9ba2c9c8f314ae093e45841e2306e` |
| `penpotapp/backend:2.20.0` | `sha256:0a851b670861bc58386c352bfa3b951af3b55842510951cb44a2c8019f7e5291` |
| `penpotapp/exporter:2.20.0` | `sha256:0f9594701fbdf085a1c143baf3660ff0c17db864201b4c2a7657651a29a5fe75` |
| `penpotapp/mcp:2.20.0` | `sha256:b47fb79fb8db9c2a15a4be6325a758f9d0c0ea6683967c73229266ba37b75f55` |
| `penpotapp/admin-console:2.20.0` | `sha256:a63f5abc131274612235360ae94e062cda3f7c9dd2a05c097ebd9cbe18779e39` |

## Findings

### Components and dependencies (chart 1.17.0, verified in its templates)

- **Five Deployments.**
  - `frontend` is nginx. It serves the application and proxies `/api`, `/assets`, `/ws/notifications`, `/mcp/stream`,
    `/mcp/ws` and `/admin-console`.
  - `backend` is the JVM, port 6060.
  - `exporter` is headless Chromium for exports. It reaches the frontend by its in-cluster service, not the public name.
  - `mcp` listens on 4401 (Streamable HTTP) and 4402 (plugin WebSocket). It is rendered only when `config.flags`
    contains `enable-mcp`.
  - `admin-console` is always rendered (no switch in the chart).

  Each component has optional PDB, HPA and VPA. Also included: an `Ingress`, a Gateway API `HTTPRoute` and an
  OpenShift `Route`, all off by default.
- **No bundled data services.** The chart has no sub-charts. `install-validation.yaml` fails any render that sets
  `global.postgresqlEnabled`, `global.valkeyEnabled` or `global.redisEnabled` ("Penpot no longer supports Bitnami
  charts"). Upstream's Kubernetes getting-started page still shows those switches, so it is out of date for this chart
  (verified: the page at tag `2.20.0` against the template).
- **PostgreSQL**, required.
  - Upstream recommends version 15 or later (documented). The reference compose file uses `postgres:15`.
  - The migrations need no extension. Their only UUID default is `gen_random_uuid()`, which has been in core since
    PostgreSQL 13. None of the 178 migration files runs a privileged statement (verified: no `CREATE EXTENSION`,
    `CREATE ROLE`, `OWNER TO` or `ALTER SYSTEM`).
- **Valkey or Redis**, required. It carries WebSocket notification coordination (documented) and the MCP server's
  multi-instance task routing (`PENPOT_MCP_REDIS_URI`, verified in `mcp-deployment.yml`). The data is transient:
  upstream says it needs no replication. The reference compose file uses `valkey/valkey:8.1`.
- **Object storage** is `fs` (a PVC, the chart default, 20 Gi) or `s3`.
- **Secret key.** The backend refuses to start without a stable `PENPOT_SECRET_KEY` (documented). Exporter and
  admin console receive the same master key from the chart (verified). The chart's default `apiSecretKey` is a public
  value, so the deployment must use `config.existingSecret`.

### Can it use our shared services?

| Need | Ours | Supported? | How (verified in the chart unless noted) |
| --- | --- | --- | --- |
| PostgreSQL | shared `doku-pg` (PostgreSQL 18, `hostssl` only, `max_connections` 200) | **yes** | `config.postgresql.existingSecret` with `postgresqlUriKey`, `usernameKey` and `passwordKey`. TLS needs the URI key: without it, the chart builds `postgresql://host:port/db` and leaves no place for `?sslmode=require`. Query parameters in the URI reach the driver (documented: "a parameter … in `PENPOT_DATABASE_URI` … takes precedence"). **Assumption:** PostgreSQL 18 works, since upstream tests 15 |
| S3 store | Garage at `https://s3.doku-lab.net`, path style, region `garage` | **yes** | `storageBackend: s3` with an endpoint. When an endpoint is set, the backend's client and presigner both switch to path style (verified in `s3.clj`: `pathStyleAccessEnabled` under `(some? endpoint)`). **No CORS rule and no CSP entry are needed.** `/assets` goes to the backend, which answers with a redirect to a presigned URL. The frontend's nginx follows that redirect itself (`@handle_redirect`, `proxy_pass $redirect_uri`), so the browser never talks to Garage (verified in `nginx.conf.template`). **Assumption:** the region `garage` is accepted (the backend passes it to `Region/of`) |
| Cache / queue | none central (TASK-072 is planned, not built) | **external Valkey supported**, but there is nothing to point it at | `config.redis.existingSecret` with `redisUriKey` (`redis://:password@host:6379/0`). Used by backend, exporter and MCP |
| Mail | **no SMTP exists** in this homelab (the OpenProject guide says so) | optional | `config.smtp`. Without it, the backend prints mails to its log. With `disable-email-verification`, inviting an address that already has a profile adds that person directly with no mail (documented) |
| Single sign-on | Authentik OIDC (ADR-017) | **yes** | `config.providers.oidc` plus the flags `enable-login-with-oidc` and `enable-oidc-registration`. Client id and secret go in `providers.existingSecret` (`oidcClientIDKey`, `oidcClientSecretKey`). Role checking is off when `rolesAttribute` is empty |
| Route | Traefik `IngressRoute` with the wildcard certificate and middleware `admin-lan` (as OpenProject) | **yes** | One route to the frontend service. The chart's Ingress stays off. WebSocket paths (`/ws/notifications`, `/mcp/ws`) go through the same route |
| Secrets | Phase, written to Secrets by an approved Make target | **yes** | Every credential above can come from an existing Secret. `config.apiSecretKey` does too (`config.existingSecret`, `secretKeys.apiSecretKey`) |

### How the MCP server works

**Does an active browser session with the plugin have to stay open for agents to operate? Yes.** Upstream documents
it and the code confirms it:

- **Every tool call runs in the browser.** The MCP server takes the AI client's tool calls on `/mcp/stream`. It runs
  them by sending code to the **MCP plugin running inside a Penpot browser tab**, connected over WebSocket on `/mcp/ws`.
  The plugin executes the code through the Penpot Plugin API (`mcp/README.md`, "Architecture"). Without a connected
  tab, no tool can act: the 2.20.0 notes fix a case reporting "No Penpot sessions are connected".
- **Remote and local modes alike.** In remote mode, which is ours, the plugin is integrated: **MCP → Connect** in the
  dashboard or file toolbar. Nothing is installed (documented).
- **What breaks the connection.** "Do not close the plugin's UI … keep the Penpot tab active". A frozen or unloaded tab
  makes the server reject tasks until the tab wakes up or reconnects (documented, "Keep the Penpot tab active").
- **Sessions.** Each connected tab is one MCP session, identified by an ID derived from the user's Penpot session.
  With several connected tabs, the agent has to be given one ID (documented, "Working with multiple files").

What this means here:

- **Supported workflow (documented).** A person signs in to Penpot in a browser, opens a file and chooses
  **MCP → Connect**. The agent then works on that file through the MCP server.
- **Unattended operation is not described by upstream.** It would need a browser that stays signed in as the agent
  account with a connected tab.
  - The Playwright browser on agent-compute-01 does not fit as it is: it lives in memory, belongs to one Claude Code
    session, and closes after 10 minutes without a call (GUIDE-agent-compute, "Browser").
  - A session could sign itself in and connect within its own lifetime, but only by holding the agent account's
    password. That is a credential, which the agent contract gives to no worker.
  - Penpot sessions also expire: 168 h idle and 720 h absolute by default (documented, "Session expiration").
  - **Assumption, for #684 to test and present to the operator:** a lead-held session with the Playwright browser can
    connect a tab and drive MCP in the same session.

Further MCP facts:

| Topic | Fact | Basis |
| --- | --- | --- |
| Distribution | The chart's `mcp` Deployment, image `penpotapp/mcp:2.20.0`, with the same tag as Penpot. The plugin warns on a major.minor mismatch | verified (values, README "Versioning") |
| Mode | The image runs multi-user mode by default, which implies remote mode: no file-system tools, `import_image` from local paths unavailable, `export_shape` limited. The chart sets `PENPOT_MCP_REMOTE_MODE=true` | documented (configuration "MCP sign-in"), verified (template) |
| Endpoints | `https://<name>/mcp/stream` (Streamable HTTP; legacy SSE removed) and `/mcp/ws` (plugin). The frontend writes both locations only when `PENPOT_FLAGS` contains `enable-mcp` | verified (`nginx-entrypoint.sh`, locations template) |
| Authentication | Two ways. (1) A per-user **MCP key**: personal, one per user, shown once, with an expiry, sent as `?userToken=` in the URL. (2) **OAuth sign-in**: the client opens Penpot, the user allows access, and Penpot hands the client that same key. OAuth is off until `PENPOT_MCP_AUTH_URI=https://<name>/api/mcp/oauth` is set on the MCP container (in the chart: `mcp.extraEnvs`). MCP keys are no longer accepted as API access tokens (fixed before 2.20) | documented (help page, configuration "MCP sign-in"), CHANGES |
| Claude Code | `claude mcp add --transport http penpot https://<name>/mcp/stream`, then `/mcp` → **Authenticate**, or the URL with `userToken` | documented. **Assumption:** the OAuth redirect works from a headless host. If it does not, the key in the URL is the fallback, and that key is a credential |
| Host and Origin check | `PENPOT_MCP_ALLOWED_HOSTS`. In multi-user mode the default allows any host name. The 2.20.0 security fix GHSA-q3q6-8jff-p9px concerns the local single-user server | documented (README) |
| Concurrency | Several tabs and files per user. Plugin communication goes through a concurrency limiter. `PENPOT_MCP_TOOL_TIMEOUT_S` defaults to 120 s | documented (README, CHANGES) |
| Scaling | One replica is enough. Several replicas route tasks through Valkey | documented |
| Feedback tool | `submit_feedback` exists only with `PENPOT_MCP_BACKEND_URI` set, and it sends mail. Leave it off: there is no SMTP | documented |
| WebSocket and route | Both MCP paths are proxied by the frontend's nginx to the MCP service. Traefik passes WebSocket upgrades on the same route, so no route of its own is needed | verified (template). **Assumption:** idle WebSocket timeouts in Traefik do not drop the plugin (it sends heartbeats) |

## Inferences

### Chosen architecture (the specification for #683)

**Placement.** In k3s through Argo CD (ADR-011), namespace `penpot`. Not outside k3s: no cluster repair or outage
depends on Penpot (ADR-020). Application `services/argocd/apps/penpot.yaml` with these sources:

- the chart: repository `https://helm.penpot.app`, chart `penpot`, `targetRevision: 1.17.0`;
- the values: `services/penpot/values.yaml`;
- the manifests: `services/penpot/access.yaml` (namespace, middleware, IngressRoute, Valkey, NetworkPolicies);
- sync automated, `prune: false`, `selfHeal: true`, as OpenProject.

**Values** (keys of chart 1.17.0):

| Key | Value | Why |
| --- | --- | --- |
| image tags (`backend`, `frontend`, `exporter`, `mcp`, `adminConsole`) | `2.20.0@sha256:…` from the table above | Pinned by digest like our other charts. The chart composes `<repository>:<tag>`, so the tag carries the digest. **Assumption:** Renovate's helm-values manager updates both, as for OpenProject |
| `config.publicUri` | `https://penpot.doku-lab.net` | The name #683 asks for. HTTPS keeps secure session cookies |
| `config.flags` | `disable-registration enable-login-with-password enable-login-with-oidc enable-oidc-registration disable-email-verification enable-mcp disable-admin-console` | See "Registration and sign-in" and "Admin console" below |
| `config.telemetryEnabled` | `false` | Nothing leaves the homelab without a reason |
| `config.existingSecret` / `secretKeys.apiSecretKey` | Secret `penpot-secrets`, key `secret-key` | The chart default is public |
| `config.postgresql` | `existingSecret: penpot-database` with `postgresqlUriKey: uri` (`postgresql://192.168.0.60:5432/penpot?sslmode=require`), `usernameKey`, `passwordKey` | `hostssl` only. The URI key is the only way to pass `sslmode` |
| `config.extraEnvs` | `PENPOT_DATABASE_MAX_POOL_SIZE=10` (backend; default 60) | The shared cluster has 200 connections for every application |
| `config.extraEnvs` | `PENPOT_SSRF_ALLOWED_HOSTS=auth.doku-lab.net` | Without it, **OIDC sign-in fails**. The backend's SSRF check refuses site-local addresses (`app.util.ssrf`, `isSiteLocalAddress`), and the generic OIDC provider never skips the check (`app.auth.oidc`). Authentik answers at a 192.168.0.x address. The variable is the documented exception list (configuration, "OpenID Connect"; verified in source) |
| `config.redis` | `existingSecret: penpot-valkey`, `redisUriKey: uri` pointing at the namespace's own Valkey | See "Exception" below |
| `config.objectsStorage` | `storageBackend: s3`. `s3.region: garage`, `s3.bucket: penpot-assets`, `s3.endpointURI: https://s3.doku-lab.net`. Keys from `existingSecret: penpot-s3` (`accessKeyIDKey`, `secretAccessKey`) | Garage (ADR-023). Path style is automatic |
| `persistence.assets.enabled` | `false` | No PVC: assets live on Garage |
| `config.fileDataBackend` | `db` | The chart still defaults to `legacy-db`, which 2.20.0 made a read-only alias. File data then lives in the database, which pgBackRest covers |
| `config.providers.oidc` | `enabled: true`, `baseURI: https://auth.doku-lab.net/application/o/penpot/`, `roles: ""`, `rolesAttribute: ""`, `scopes: "openid profile email"`. Client from `providers.existingSecret: penpot-oidc` | ADR-017. Who may sign in is decided by Authentik's policy binding, not by Penpot roles |
| `config.smtp.enabled` | `false` until an SMTP relay exists (open question 1) | Nothing to send through |
| `config.csp` | `cspMode: report-only` (chart default) | Enforcing breaks the plugin runtime unless `'unsafe-eval'` is added. Revisit once the MCP plugin is proven |
| `mcp.extraEnvs` | `PENPOT_MCP_AUTH_URI=https://penpot.doku-lab.net/api/mcp/oauth` | OAuth sign-in for Claude Code. Without it only key-in-URL works |
| resources | requests and limits for every component, sized after a first measurement. Starting points: backend 1 Gi request / 2 Gi limit, exporter 512 Mi / 1 Gi, frontend 128 Mi / 256 Mi, mcp 128 Mi / 256 Mi | The chart sets none. **Assumption:** to be measured in #683 |
| probes | the chart's backend `startupProbe` on `/readyz` (5 min). Add a readiness probe on the frontend | Health on the Homepage card through the route |
| `ingress.enabled`, `gateway.enabled` | `false` | The route is our IngressRoute |

**Registration and sign-in.**

- **Who may sign in.** Public registration is closed (`disable-registration`). People sign in with Authentik. Their
  first OIDC sign-in creates the profile (`enable-oidc-registration`). The Authentik application admits only a group,
  for example `penpot-users` (the blueprint decides).
- **Joining teams.** Without SMTP, a team owner adds an existing profile by inviting its address. With
  `disable-email-verification`, that adds the person directly.
- **Local administrator (ADR-017).** A password account created once with `manage.py create-profile` in the backend
  container. That needs `enable-prepl-server` (documented). The prepl server listens on `localhost:6063` by default
  (verified in `app.main`, `PENPOT_PREPL_HOST` and `_PORT` unset), so only a process in the backend pod reaches it.
  It is still a code-execution endpoint: turn the flag on for the creation only, then off again.
- **Password login stays enabled** for that account. Penpot has no instance-administrator role in the application
  itself.

**Admin console.**

- **What it is.** Enabled by default since 2.19 (the `penpotapp/admin-console` image). It shares the database and
  master key. The frontend proxies `/admin-console` to it unless `disable-admin-console` is set.
- **What is unknown.** Its access model is not documented in the 2.20.0 guide: who may sign in, and how.
- **Decision.** Until that is known, set `disable-admin-console` (upstream: "Penpot keeps working as usual") and
  `adminConsole.replicaCount: 0`. The chart cannot drop the Deployment, and a Deployment without pods holds no
  database connection. Open question 3.

**Exception: Valkey.** There is no central Valkey (TASK-072 is planned) and Penpot cannot run without one. The plan:

- A pinned `docker.io/valkey/valkey:9.1.3-alpine` Deployment in `services/penpot/access.yaml`, the same pin and
  pattern as NetBox's: no volume, `--save ""`, no AOF, a password, `noeviction`, about 128 MB.
- A NetworkPolicy admitting backend, exporter and mcp only.
- An entry in `services/data-services-exceptions.yaml` (`service: penpot`, `component: redis`, `task: TASK-072`) and
  its row in the data-service inventory.
- **Assumption:** Valkey 9.1 works where upstream tests 8.1.

**Data services, credentials and names** (all to be created by the lead; the worker holds none):

| Item | Value |
| --- | --- |
| PostgreSQL | `- name: penpot` in `ansible/vars/postgresql-apps.yml`, no extensions. Password `PG_APP_PENPOT_PASSWORD` in `/postgresql` |
| Garage | key `penpot-assets: {store: /penpot}`. Bucket `penpot-assets` with grant `[read, write]` and a quota (20 GiB, as OpenProject). **No CORS rule** (see above) |
| Phase `/penpot` | secret key (512 bits), Valkey password, Garage key pair (`PENPOT_ASSETS_ACCESS_KEY_ID`, `_SECRET_ACCESS_KEY`), OIDC client secret, local administrator password |
| Make | `penpot-secrets` (approval-gated) writes `penpot-secrets`, `penpot-database`, `penpot-valkey`, `penpot-s3` and `penpot-oidc` before the first sync |
| DNS / route | `penpot.doku-lab.net` → the k3s ingress address in `ansible/vars/dns.yml`, `access: page`, machine path `/api/` (and `/mcp/stream` once #684 lands). IngressRoute with `admin-lan`. LAN only, not public |
| Authentik | blueprint `homelab-penpot.yaml` (OIDC provider `penpot`, strict redirect `https://penpot.doku-lab.net/api/auth/oidc/callback`, verified in `app.auth.oidc` `build-redirect-uri`). The name goes in `AUTHENTIK_CLIENTS` and `tests/authentik.py` |
| Data-service test | chart `penpot` with no data-service toggles in `CHART_TOGGLES` (an empty list) |
| Homepage | card with health (route check), group as the operator prefers |
| NetBox | service registration (ADR-016) |

**Monitoring.**

- The backend exposes Prometheus metrics on `/metrics`, port 6060 (verified in `metrics.clj`). The frontend's nginx
  does not proxy that path, so scrape the backend service inside the cluster.
- A blackbox probe on the route is for the Homepage card and the accessibility dashboard.
- Alert when the route or the backend's readiness fails.

**Backup (#685).**

- The database `penpot` is covered by the cluster's pgBackRest.
- The bucket `penpot-assets` is in the same position as OpenProject's attachments: one copy on Garage, with no backup
  mechanism yet.
- The secret key must be restored with the database (it signs sessions and tokens).
- Valkey holds nothing to back up.

### Fit with the service integration contract

Every item of the [checklist](/docs/guides/adding-a-service) has a place:

- card, DNS, TLS and route, access declaration, Authentik, credentials in Phase, data services with one listed
  exception, NetBox, monitoring, backup row, guide, Renovate.

Nothing in Penpot needs a privileged identity, a cluster-wide object, a firewall change or public exposure.

## Open questions

For the operator:

1. **SMTP.** No relay exists. Without mail there are no password resets, no invitations to new addresses, and no MCP
   feedback. Accept no mail (the recommended start: onboarding by first OIDC sign-in, then a direct invitation), or
   provide a relay?
2. **Who may use Penpot.** Which Authentik group opens the application? A new `penpot-users`, or `homelab-admins`?
3. **Admin console.** Keep it disabled until its access model is verified (recommended), or verify it during #683 and
   enable it?
4. **MCP for agents.** A connected browser tab is required (see above). The proposals for #684:
   - (a) supervised use first: the operator or the lead connects a tab and the agent works on that file;
   - (b) an experiment with a lead-held Playwright session that signs in as a dedicated non-administrative account,
     presented to the operator before anything permanent.

   The dedicated account's password and MCP key are credentials. Per the agent contract they reach no worker session.
   Approve this direction?
5. **Public assets of upstream.** Penpot's frontend proxies libraries and templates from GitHub, and Google Fonts.
   Keep that (default), or switch to `enable-air-gapped-conf`, which removes the libraries and templates dashboard
   and Google Fonts?

## Not verified

- The chart was not rendered here: `helm` is not run by a worker. #683 renders it with the chosen values and checks
  the five Deployments, the MCP locations and the absence of a PVC.
- Every line above marked **Assumption**.
- Live behaviour of MCP, OIDC and Garage against our instances (#683, #684, #686).
