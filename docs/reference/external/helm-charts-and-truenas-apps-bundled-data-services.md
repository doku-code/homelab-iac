---
id: REF-helm-charts-bundled-data-services
title: "Helm charts and TrueNAS apps: bundled data services and external-service settings"
summary: Chart values that switch on bundled databases, caches, brokers and object stores, their defaults and external settings; what the TrueNAS apps and Phase bundle.
type: library-reference
status: current
importance: 3
technology: Helm charts, TrueNAS apps, Phase
version: "argo-cd 10.18.1, netbox 8.3.107, plane-ce 1.9.2, windmill 4.0.324, wiki 3.5.0; TrueNAS apps forgejo 1.2.61, nextcloud 2.3.98; Phase v2.79.0"
source: https://github.com/makeplane/helm-charts/blob/master/charts/plane-ce/README.md
source_authority: official
verified: 2026-12-04
created: 2026-12-04
updated: 2026-12-04
tags: [reference, external, helm, truenas, phase, data-services]
related_tasks: [TASK-069, TASK-071, TASK-072, TASK-073, TASK-074]
related_milestones: [M023]
related_implementations: [tests/data-services.py, services/data-services-exceptions.yaml]
---

# Helm charts and TrueNAS apps: bundled data services and external-service settings

## Purpose

What `CHART_TOGGLES` and `CATALOG_APPS` in `tests/data-services.py` rely on, and the "external supported" column of
the [data-service inventory](../../architecture/data-services.md). Checked 2026-12-04. Downloading the pinned charts
(`helm show values`) was not possible in that session, so the sources are the ones named per row; the rendering tests
(`tests/plane.py`, `tests/netbox.py`, `tests/argocd.py`, …, run in CI with network) see the real rendered objects.

## Key APIs

### Helm charts

| Chart | Toggle (default) | External setting | Source |
| --- | --- | --- | --- |
| argo-cd (argo-helm) | `redis.enabled` (true), `redis-ha.enabled` (false) | `externalRedis.host`, `externalRedis.existingSecret` (key `redis-password`; then `username`/`password` are ignored) | argo-helm `charts/argo-cd/values.yaml`, `main` branch read 2026-12-04 (not the 10.18.1 tag) |
| plane-ce | `postgres.local_setup`, `redis.local_setup`, `rabbitmq.local_setup`, `minio.local_setup` (all true; images `valkey/valkey:7.2.x-alpine`, `rabbitmq:3.13.6-management-alpine`, `pgsty/silo`) | PostgreSQL `DATABASE_URL`; Redis `REDIS_URL` (`app_env_existingSecret`, `live_env_existingSecret`) or `env.remote_redis_url`; RabbitMQ `AMQP_URL` or `rabbitmq.external_rabbitmq_url`; S3 `doc_store_existingSecret` with `USE_MINIO`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_S3_BUCKET_NAME`, `AWS_S3_ENDPOINT_URL`, `AWS_REGION`. The README does not say which `USE_MINIO` value an external endpoint needs: TASK-071 checks it | plane-ce README (`master`); `tests/plane.py` asserts the three StatefulSets the defaults render |
| netbox | `postgresql.enabled` (true), `valkey.enabled` (true; the sub-chart pulls `bitnami/valkey:latest`) | `externalDatabase.*`; `tasksDatabase.host`, `cachingDatabase.host` with `existingSecretName`/`existingSecretKey` | comments in `services/netbox/values.yaml`, [NetBox reference](netbox-4-7-rest-api-chart-8-3-107-and-the-netbox-netbox-coll.md); `tests/netbox.py` asserts no StatefulSet |
| windmill | `postgresql.enabled` (true), `minio.enabled` (false) | `windmill.databaseUrlSecretName` | `services/windmill/values.yaml` sets both off; defaults not re-read online |
| wiki (requarks) | `postgresql.enabled` (true) | `externalDatabase.parameters.*` | `services/wiki/values.yaml`; default not re-read online |
| headlamp, cert-manager, kube-state-metrics, alloy, csi-driver-nfs | none | — | no data-service dependency |

A default that was not re-read online is the conservative choice: the test treats an absent toggle as on, so a wrong
"true" only asks for an explicit `false` in the values.

### TrueNAS catalog apps

| App | Bundled containers | Source |
| --- | --- | --- |
| nextcloud (stable train) | `nextcloud`, `postgres`, `redis`, `cron`, `imaginary`, `nginx` (optional) | `truenas/apps` `ix-dev/stable/nextcloud/app.yaml` (`master`, chart 2.3.115; the NAS runs 2.3.98) |
| forgejo (community train) | `forgejo`, `postgres` | `truenas/apps` `ix-dev/community/forgejo/app.yaml` (`master`, chart 1.2.72, Forgejo 17.0.2; the NAS runs 1.2.61) |
| plex | `plex` only (SQLite inside) | `services/truenas/apps/plex.yaml` |

The PostgreSQL versions of the two bundled servers were not read (no access to the NAS from this session).

### Phase (self-hosted)

Redis or Valkey is required ("job queues, caching and rate limiting") and may be external: `REDIS_HOST`, `REDIS_PORT`,
`REDIS_PASSWORD` (or `_FILE`), `REDIS_USER` (ACLs; the documented ACL is `on ~* -@all +@read +@write +ping +multi
+exec +discard +watch +unwatch +@scripting +@pubsub`), `REDIS_SSL`, `REDIS_SSL_CA_PATH`. Database: `DATABASE_HOST`,
`DATABASE_PORT`, `DATABASE_NAME`, `DATABASE_USER`, `DATABASE_PASSWORD`, `DATABASE_SSL`. Source:
https://docs.phase.dev/self-hosting/configuration/envars (read 2026-12-04).

## Usage in this project

`tests/data-services.py` reads the toggles of every chart deployed from this repository with these defaults
(`CHART_TOGGLES`) and the bundled services of the TrueNAS catalog apps (`CATALOG_APPS`); the
[data-service inventory](../../architecture/data-services.md) cites the external settings in its "External supported"
column; TASK-071, TASK-072, TASK-073 and TASK-074 use them for the moves.

## Gotchas

- An absent toggle means the chart's default: Argo CD's Redis runs although `services/argocd/values.yaml` never says
  `redis.enabled`.
- A TrueNAS catalog app deploys its database and cache whatever the application could use instead; only a custom app
  or another deployment avoids them.
- Plane's chart names its object store `minio` but runs Silo (`pgsty/silo`), a MinIO fork.
- Phase's Redis image in `ansible/roles/phase_console` is the moving tag `redis:alpine3.19`.

## Verification

Re-read the pinned chart's values when a chart version changes (`helm show values <chart> --repo <repo> --version
<version>`), and update `CHART_TOGGLES`; the rendering tests show what the chart actually deploys.
