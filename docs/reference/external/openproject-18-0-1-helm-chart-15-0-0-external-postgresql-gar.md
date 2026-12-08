---
title: OpenProject 18.0.1 Helm chart 15.0.0 external PostgreSQL Garage MCP
description: 'OpenProject 18.0.1 and chart 15.0.0 under Argo CD: pins, lookup values, external PostgreSQL and extensions, S3 on Garage, editions, MCP, API v3, sizing; sourced, UNVERIFIED marked'
published: true
tags:
- api-reference
- current
- reference
- external
- openproject
- helm
- argocd
- postgresql
- garage
- s3
- mcp
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# OpenProject 18.0.1 Helm chart 15.0.0 external PostgreSQL Garage MCP

> **ID:** REF-openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [358622a7eeb0](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/358622a7eeb088c6b07b0091b52d5acc8843dc1e/docs/reference/external/openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar.md) · `docs/reference/external/openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar.md)
>
> **Related:** [OpenProject Community Edition](/docs/guides/openproject) · [Plane 1.5.1 on an external S3 store, and Garage v2.6.0's S3 API](/docs/reference/external/plane-1-5-1-external-s3-and-garage-s3-api) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage)

Labels: \[verified: source\] read in the named source (not run); \[observed: project\] seen in this repository's own
run; \[inferred\]; \[unverified\]. Research of 2026-12-05 (TASK-092): the chart tarball read in full, the OpenProject
repository at tag v18.0.1, the chart index and Docker Hub.

Short links: `OP:` = `https://github.com/opf/openproject/blob/v18.0.1/` + path; `CH:` =
`https://github.com/opf/helm-charts/blob/openproject-15.0.0/charts/openproject/` + path; `RN18` =
https://github.com/opf/openproject/releases/tag/v18.0.0.

## Purpose

What TASK-092 relied on to run OpenProject Community Edition on k3s through Argo CD with the shared PostgreSQL,
attachments on Garage and every secret from Phase. Implementation and live checklist:
[OpenProject guide](/docs/guides/openproject).

## Releases and pins

- OpenProject **18.0.1**, released 2026-12-03 (18.0.0 on 2026-12-02). 18.0.1 fixes S3 attachments being deleted with
  ClamAV scanning (Enterprise Corporate only) and two other bugs. https://github.com/opf/openproject/releases/tag/v18.0.1 — \[verified: source\]
- Image `docker.io/openproject/openproject:18.0.1-slim` =
  `sha256:8dc8ce665d08be13f30b9949aba683773941cffc3740e6edbd2da03252e3f3b3` (multi-arch index; same as `18.0-slim`,
  `18-slim`). Floating `18-rc*` tags are rebuilt nightly. https://hub.docker.com/v2/repositories/openproject/openproject/tags?name=18 —
  \[verified: source\], **re-checked 2026-12-05 (TASK-092): digest unchanged, pushed 2026-12-03T08:32Z**.
- Chart `openproject` **15.0.0** from `https://charts.openproject.org`, `appVersion: 18.0.0`, default
  `image.tag: 18.0.0-slim`, created 2026-12-02; tarball SHA-256
  `48311a41b61810af8314496b19ea52533cd5044264eefc5becc3a6f18f61ccce` (the index's digest and the downloaded file agree,
  re-checked 2026-12-05). Newest release in the index on 2026-12-05: 15.0.0. https://charts.openproject.org/index.yaml — \[verified: source\]
- Chart major changes (CH:CHANGELOG.md): 15.0.0 replaced the bundled Bitnami PostgreSQL by one PostgreSQL 18
  (`openproject/postgres`, with pgvector), external databases stay supported; 14.0.0 replaced Bitnami memcached by
  an in-chart `memcached:1.6.45-alpine` Deployment. Only dependency left: Bitnami `common`. — \[verified: source\]
- Image references: `image.sha256` makes the chart render `repository@sha256:…` **without** the tag
  (CH:templates/_helpers.tpl `openproject.image`), memcached likewise; `dbInit.image` has no digest field and renders
  `repository:tag`. The project therefore writes `tag: <tag>@sha256:<digest>` and leaves `sha256` empty. — \[verified: source\]
- Other images pinned by the project (Docker Hub, 2026-12-05): `memcached:1.6.45-alpine` =
  `sha256:084fb554292d1447bc2c68b80c2331b98834514f56c866bc21a61be3c2ee376d`; `postgres:18.7-alpine` =
  `sha256:0115267ab5a509022df9319c77be365cef335adb71556c75f60f5360ee247e71` (only `pg_isready` in the seeder's init
  container). — \[verified: source\]
- Renovate's helm-values manager updating a `tag@digest` value as one: \[unverified\] (the lead checks the first
  pull request Renovate opens for these files).

## Community versus Enterprise

- Plan-to-feature mapping: gem `openproject-token` 8.17.0, `lib/open_project/token/plans.rb`. PROFESSIONAL contains
  **`sso_auth_providers`** (OpenID Connect and SAML); BASIC contains team planner, placeholder users, custom actions;
  PREMIUM contains `portfolio_management`; CORPORATE contains virus scanning and SCIM. Anything not listed is
  Community. — \[verified: source\]
- OP:docs/system-admin-guide/authentication/openid-providers/README.md: "OpenID Connect providers is an Enterprise
  add-on". The code gates only the admin UI; an environment-seeded provider has no check
  (OP:modules/openid_connect/app/seeders/env_data/openid_connect/provider_seeder.rb). **Not used**: against the
  documented licensing, by the operator's decision. — \[verified: source\]
- **MCP server: Community** (RN18: "the MCP Server is now available in the Community edition"; no EE check in
  OP:lib/api/mcp.rb). Action boards: Community since 17.3.0. Webhooks, workflows, types, custom fields (except
  hierarchy/weighted/calculated), Gantt, subprojects: Community. Whether creating portfolios/programs is gated:
  \[unverified\]. — \[verified: source\]

## Chart 15.0.0 values the project uses (CH:values.yaml)

| Value | Default | Effect |
|---|---|---|
| `replicaCount` | 2 | web Deployment, strategy Recreate |
| `workers.default.{replicaCount,maxThreads}` | 1, 20 | GoodJob worker Deployment `<fullname>-worker-default` |
| `cron.enabled` | false | only polls IMAP for incoming mail |
| `hocuspocus.enabled` + `openproject.realtime_collaboration.enabled` | true, true | both off, or the websocket URL is still announced |
| `memcached.bundled` | true | Rails cache (`openproject.cache.store: memcache`), 64 MiB |
| `postgresql.bundled`, `.connection.{host,port}`, `.auth.{username,database,existingSecret,secretKeys.userPasswordKey}`, `.options.sslmode` | true | external database; password injected as `OPENPROJECT_DB_PASSWORD` and `PGPASSWORD`, `DATABASE_URL` without password |
| `s3.*` (`enabled`, `auth.existingSecret`, `region`, `bucketName`, `endpoint`, `host`, `port`, `pathStyle`, `enableSignatureV4Streaming`, `directUploads`) | off | fog settings in Secret `<fullname>-s3`; an existing Secret must hold exactly `OPENPROJECT_FOG_CREDENTIALS_AWS__ACCESS__KEY__ID` and `…AWS__SECRET__ACCESS__KEY` |
| `persistence.enabled` | true | the RWX claim is not created when `s3.enabled` |
| `openproject.secretKeyBase.existingSecret` / `secretKey` | `""` / `secret-key-base` | else a generated Secret guarded by `lookup` |
| `openproject.extraEnvVarsSecret` | `""` | the last `envFrom` source of every OpenProject container (CH:templates/_helpers.tpl `openproject.envFrom`) |
| `openproject.admin_user.{password,password_reset,name,mail,secret}` | `admin`, `"true"`, …, `""` | `OPENPROJECT_SEED_ADMIN_USER_*` in `<fullname>-core`; `secret` read with `lookup` |
| `environment` | `{}` | Secret `<fullname>-environment` (envFrom) |
| `openproject.useTmpVolumes`, `tmpVolumesStorage`, `tmpVolumesStorageClassName` | follows `readOnlyRootFilesystem`, 5Gi, — | `/tmp` and `/app/tmp` as generic ephemeral volumes plus an init container that makes `/tmp/ruby` 1777 (`TMPDIR`) |
| `seederJob.annotations` | `{}` | on the Job and its pod |
| `ingress.enabled` | true | the project routes with a Traefik IngressRoute instead |

- Kubernetes: when a key is in several `envFrom` sources the last one wins, so `extraEnvVarsSecret`'s
  `OPENPROJECT_SEED_ADMIN_USER_PASSWORD` overrides the core Secret's inline `admin`. — \[verified: source\] (Kubernetes API
  documentation of `envFrom`), live effect \[unverified\] (guide's sign-in step).
- Security defaults: uid/gid 1000, no privilege escalation, all capabilities dropped, RuntimeDefault seccomp,
  read-only root filesystem; PSS `restricted` compatible per CH:README.md. Service `<fullname>` port 8080. Probes on
  `/health_checks/default`. — \[verified: source\]

## Argo CD

- `lookup` is used for the secret key base, the hocuspocus secret, the admin password secret, the OIDC secret, the
  IMAP secret, the bundled database and the backup key (CH:templates/secret_*.yaml). Argo CD renders offline:
  generated values change at every render, lookup-based ones fall back to the inline values. CH:README.md: "For
  GitOps, provision a Secret … before the first sync." — \[verified: source\]
- Seeder Job `<fullname>-seeder-{{ .Release.Revision }}` with `ttlSecondsAfterFinished: 86400`; the revision is
  constant under `helm template`, so the Job name never changes. Maintainers' workaround: Argo CD hook annotations
  (https://github.com/opf/helm-charts/issues/30, PreSync + HookSucceeded). — \[verified: source\]
- The project uses **Sync** + **BeforeHookCreation** instead (as Plane's migrator, TASK-055): the seeder reads the
  chart's own Secrets (`-core`, `-s3`, `-memcached`, `-environment`) through `envFrom`, and those are applied only in
  the Sync phase, so a PreSync hook would wait for them on the first install. — \[inferred\] from the templates and
  Argo CD's phase order; first install \[unverified\] (open chart issue #201 about web's wait on a fresh database).
- The web, worker and cron pods' init container `wait-for-db` runs `docker/prod/wait_for_db.rb`: every 4 s
  `OpenProject::Database.check_all_pending_migrations!`, i.e. it waits for the database **and** for no pending
  migration, within `Timeout::timeout(WAIT_FOR_DB_TIMEOUT_SECONDS || 120)`; on timeout the container fails (Kubernetes
  restarts it). https://github.com/opf/openproject/blob/v18.0.1/docker/prod/wait_for_db.rb — \[verified: source\], read
  2026-12-05. Argo CD's ordering of the hook and the Deployments at an upgrade, and the retry: \[unverified\].

## PostgreSQL

- Supported: 16 or newer; new managed installations default to 18. Required extensions `pg_trgm`, `btree_gist`,
  `unaccent`: OP:db/migrate/extensions/*.rb run `CREATE EXTENSION IF NOT EXISTS <ext> WITH SCHEMA pg_catalog` and abort
  when it fails. Custom ICU collation (`und-u-kn-true`, renamed `natural_sort_order`) needs a UTF8 database on a server
  built with ICU. OP:docs/installation-and-operations/system-requirements/README.md — \[verified: source\]
- Whether a non-superuser owner may create those extensions in `pg_catalog`: \[unverified\]; the project has the
  superuser create them beforehand (role `patroni_postgresql`, `extensions` of `ansible/vars/postgresql-apps.yml`),
  and the migrations' `IF NOT EXISTS` then finds them. Since PostgreSQL 10 the contrib modules ship in the
  `postgresql-NN` package Debian and PGDG build. — \[inferred\]; live check in the guide.
- pgvector is optional (OP:modules/llm/lib/open_project/llm/pgvector.rb): its migrations
  (`modules/llm/db/migrate_optional/pgvector`, work package embeddings of the LLM module) run only when the extension
  can be created; `OPENPROJECT_SKIP_OPTIONAL_MIGRATIONS=true` (compared to the string `"true"`) never includes them.
  Which user-facing feature needs it: \[unverified\]. — \[verified: source\], re-read 2026-12-05.

## Attachments on S3 (fog)

- `OPENPROJECT_ATTACHMENTS__STORAGE=fog` and the `OPENPROJECT_FOG_*` variables; objects under `uploads/`.
  Downloads are presigned URLs at the S3 endpoint, opened by the browser (expiry
  `OPENPROJECT_FOG__DOWNLOAD__URL__EXPIRES__IN`, 21600 s). — \[verified: source\]
- Direct uploads (browser POST policy) default on; `s3.directUploads: false` turns them off. With `endpoint` set and
  `host` empty the code treats the store as AWS S3 (CSP gets `<bucket>.s3.amazonaws.com`); setting `s3.host` and
  `OPENPROJECT_REMOTE__STORAGE__DOWNLOAD__HOST` / `…UPLOAD__HOST` (not writable in the UI, "has to be added to the
  CSP", OP:config/constants/settings/definition.rb) avoids that. Whether a download redirect needs the CSP entry:
  \[unverified\]. — \[verified: source\]
- Garage: path style, V4 streaming signatures off (the chart's RustFS branch does the same), presigned GET, CORS for
  GET/HEAD from the application's origin: \[unverified\] against Garage live (guide's upload/download step).
- Garage admin API v2.6.0 (https://garagehq.deuxfleurs.fr/api/garage-admin-v2.json, read 2026-12-05):
  `POST /v2/UpdateBucket?id=` accepts `quotas` (`maxSize`, `maxObjects`, both replaced together) and `corsRules`
  (`AllowedOrigin`, `AllowedMethod`, `AllowedHeader`, `ExposeHeader`, `MaxAgeSeconds`); an absent field is unchanged;
  `GetBucketInfo` returns both. That the running v2.6.0 honours `corsRules` (the published document may describe a
  later build): \[unverified\]; `garage-buckets.py apply` re-plans after the change and exits 1 if the setting did not
  stick. — \[verified: source\]

## Settings and seeding

- Every setting can be forced as `OPENPROJECT_<SETTING>` (`__` for `_`); a forced setting is read-only in the UI. —
  \[verified: source\]
- `self_registration`: integer, default 2; `Setting::SelfRegistration::VALUES = {disabled: 0, activation_by_email: 1,
  manual_activation: 2, automatic_activation: 3}` (OP:app/models/setting/self_registration.rb). `login_required`
  default true; `lost_password` default true; `attachment_max_size` default 5120 KiB. — \[verified: source\], 2026-12-05
- **Password rules**: `password_active_rules` default `lowercase uppercase numeric special`, and the minimum number of
  rules to meet is the number of active rules (OP:lib/open_project/passwords.rb `min_adhered_rules`), length ≥ 10.
  A hexadecimal password does not conform; the project generates the administrator's with
  `ensure-secrets.py --mixed`. Whether the seeder checks the seeded value against these rules is \[unverified\]. — \[verified: source\], 2026-12-05
- Admin seeding (`OPENPROJECT_SEED_ADMIN_USER_PASSWORD`, `_PASSWORD_RESET`, `_NAME`, `_MAIL`, `_LOCKED`) applies to the
  first setup only; login `admin`. Demo projects are seeded when `Project.count.zero?`, no switch found. MCP
  configuration and a disabled mobile OAuth app are seeded. — \[verified: source\]
- No documented non-interactive way to create a user's API token (no rake task, no API endpoint). — \[verified: source\]

## MCP server and API v3

- `/mcp` (`mount API::Mcp => "/mcp"`): one `POST /` handler answering JSON-RPC with a JSON body (no SSE, no GET).
  Enabled by default (seeded); disabled → 404. Authentication as the API: personal API token as `Bearer` or basic
  `apikey:<token>`, OAuth (Doorkeeper, `mcp` scope, PKCE, no dynamic client registration), OIDC JWT, session.
  Actions use the authenticated user's permissions. 25 tools (work packages, comments, relations, time entries,
  searches); no tool to create projects, versions, boards or queries. Answer without a token (401 expected):
  \[unverified\]. Claude Code with `--transport http` and a bearer header: \[unverified\]. — \[verified: source\]
- API v3: projects (POST, parent link, copy), work packages (POST/PATCH with `lockVersion`), relations, comments
  (activities), attachments (multipart), queries (POST, `public` with `manage_public_queries`), versions, memberships,
  users, groups, labels. Custom fields, types, statuses, roles, workflows: read only. Boards through `/api/v3/grids`:
  implemented, undocumented \[unverified\]. `OPENPROJECT_APIV3__WRITE__READONLY__ATTRIBUTES` allows `createdAt` and
  author on creation of work packages and projects only. Webhooks: admin UI only, `X-OP-Signature` HMAC-SHA1. — \[verified: source\]

## Sizing

- Documentation (system requirements): up to 200 users on 4 GiB for the application with two web workers × 4
  threads and one background worker; "even just for 5 users we do recommend 2 web workers". Chart defaults: web
  250m/512Mi → 4/4Gi (×2), worker 250m/512Mi → 4/4Gi, seeder 512Mi → 1Gi, init 512Mi → 1Gi, tmp claims 5Gi each. — \[verified: source\]
- The project's figures and their reasoning: [guide, "Resources"](/docs/guides/openproject#resources).

## Known limitations

- Single sign-on needs a paid plan; local accounts only.
- Demo data cannot be skipped; removed through the API after the first start.
- Garage is one node on one USB-backed pool: the attachments have no redundancy there.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-05 | chart tarball read in full, OpenProject source at v18.0.1, chart index, Docker Hub (lead's research) | facts above, with the UNVERIFIED marks |
| 2026-12-05 | re-check of index.yaml, Docker Hub digests, chart tarball SHA-256; `self_registration.rb`, `pgvector.rb`, `definition.rb`, `passwords.rb` at v18.0.1; Garage admin API document (TASK-092 worker) | pins unchanged; registration 0 = disabled; password rules found |
| — | live deployment | not verified (guide's live checklist) |
