---
id: GUIDE-plane
title: "Plane Community Edition on k3s: deployment, sign-in, backups and operation"
summary: "How Plane CE runs in k3s (chart plane-ce through kustomize, shared PostgreSQL, bundled Valkey, RabbitMQ and MinIO), how it is deployed, why it has local accounts only, and what to back up."
type: guide
status: current
importance: 3
created: 2026-12-04
updated: 2026-12-04
tags: [guide, plane, k3s, argocd]
topics: [plane, project-management, postgresql, minio, rabbitmq, valkey, backup, authentik]
source_paths: [services/plane, services/plane/access.yaml, services/argocd/apps/plane.yaml, ansible/vars/postgresql-apps.yml, ansible/vars/dns.yml, tests/plane.py]
related: [TASK-055, TASK-056, ADR-011, ADR-012, ADR-015, ADR-017, ADR-021]
---

# Plane Community Edition on k3s

Plane is the project and work tracker of the operator and the agents (TASK-055; the API integration is TASK-056).
It is not needed to repair anything, so it runs in k3s ([ADR-011](../decisions/ADR-011-k3s-first-argocd-headlamp.md),
[ADR-020](../decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md)).

## What runs where

| Part | Where | Data |
|---|---|---|
| web, space, admin, live, api, worker, beat-worker | Deployments in namespace `plane`, one replica each | none |
| Database | shared PostgreSQL ([ADR-015](../decisions/ADR-015-postgresql-runs-on-three-patroni-vms-outside-k3s.md)), database and role `plane`, `sslmode=require` | everything Plane knows: back up |
| Uploads and attachments | bundled MinIO, StatefulSet, 10 GiB on `nvme-shared` ([ADR-012](../decisions/ADR-012-external-nvme-storage-truenas-backups.md)), bucket `uploads` | files: back up |
| Cache and sessions | bundled Valkey, 256 MiB on `local-path` | transient |
| Job queue (Celery broker; Plane has no Redis broker) | bundled RabbitMQ, 512 MiB on `local-path` | transient |

Pins: chart `plane-ce` 1.9.2 from `https://helm.plane.so` (also `PLANE_CHART_VERSION` in the Makefile) and
`planeVersion: v1.5.1`. Memory requests total 1.6 GiB (1.2 GiB for the application), each container has limits;
`tests/plane.py` holds both.

## How Argo CD renders it

`services/argocd/apps/plane.yaml` has one source, `services/plane`. Its `kustomization.yaml` renders the chart
(`helmCharts`, Argo CD runs kustomize with `--enable-helm`) and applies patches the chart has no values for:

- **The migrator and bucket Jobs are Argo CD `Sync` hooks with `BeforeHookCreation`.** The chart names them after the
  Helm revision, which is always 1 under Argo CD, so an upgrade would change the pod template of an existing Job,
  which Kubernetes refuses. As hooks they are deleted and created again at every sync. `Sync` rather than
  `PreSync`, because the Jobs read the chart's ConfigMaps, which exist only once the sync phase has applied them.
  The annotations go on the Jobs alone: the chart's own `api.annotations` would also mark the api Deployment.
  Both are bounded (`activeDeadlineSeconds: 900`, `backoffLimit` 3 and 2), so a stuck hook fails the sync instead
  of holding it.
- **The bucket Job's script is replaced.** The chart's ends with `exit 0` whatever happened and grants anonymous
  download (anyone who reaches `/uploads` could list and read every attachment). Ours waits for MinIO (60 × 5 s),
  runs `mc mb --ignore-existing`, sets `mc anonymous set none` and fails on any error. Plane hands out files through
  presigned URLs only.
- Resources of Valkey, RabbitMQ, MinIO and the two Jobs.
- The route: the chart's IngressRoute on `websecure` gets `tls: {}` (the wildcard certificate of the default TLS
  store) and the LAN-only middleware `admin-lan` (`services/plane/access.yaml`) on every path. `ssl.externalTermination`
  makes Plane write `https://plane.doku-lab.net` addresses. MinIO is served under `/uploads` on the same name; the
  MinIO and RabbitMQ consoles have no route.

Network policies (`services/plane/access.yaml`, enforced by Cilium) deny all incoming connections to the namespace's
pods except from pods of the same namespace and from Traefik (`kube-system`, `app.kubernetes.io/name: traefik`) to
web, space, admin and live on 3000, api on 8000 and MinIO on 9000. Valkey, RabbitMQ, the workers and the Jobs admit
nothing from outside the namespace. Outgoing traffic is not restricted.

`plane.doku-lab.net` answers with the cluster's ingress (`ansible/vars/dns.yml`).

## Sign-in: local accounts only (exception to ADR-017)

The Community Edition has email and password, magic codes (SMTP) and Google, GitHub, GitLab and Gitea OAuth. OIDC
and SAML are paid plans, so Plane cannot use Authentik. This is a recorded **exception to
[ADR-017](../decisions/ADR-017-authentik-is-the-single-sign-on-of-the-platform-declared-in.md)**: Plane has no
blueprint, is in neither `AUTHENTIK_CLIENTS` nor `AUTHENTIK_FORWARD_AUTH`, and has no forward-auth in front of it
(that would mean two sign-ins, and the rule reserves forward-auth for services without a login of their own). The
route is LAN-only instead. Revisit this if Plane adds OIDC to the Community Edition.

## Deployment

1. Values in the store, generated if missing (never replaced, never printed). **This comes first:** the role's check
   in `make postgresql-configure` requires the password of every application listed in
   `ansible/vars/postgresql-apps.yml`, so once `plane` is on `main` that run fails until `PG_APP_PLANE_PASSWORD` exists.
   `make plane-secrets-init PLANE_SECRETS_INIT_APPROVED=yes` (`PG_APP_PLANE_PASSWORD` at `/postgresql`;
   `PLANE_SECRET_KEY`, `PLANE_LIVE_SERVER_SECRET_KEY`, `PLANE_MINIO_ROOT_PASSWORD`, `PLANE_RABBITMQ_PASSWORD` at `/plane`).
2. Database and role: `scripts/secrets.py run /postgresql -- make postgresql-configure POSTGRESQL_CONFIGURE_APPROVED=yes`.
3. Secrets and the application:
   `scripts/secrets.py run /plane /postgresql -- make plane-deploy PLANE_DEPLOY_APPROVED=yes`. It runs
   `make plane-secrets` (the five Secrets named in `services/plane/values.yaml`, `external_secrets`; the database URL
   is assembled there with `sslmode=require`), applies the application and waits until it is synced and healthy.
   `make plane-secrets` alone rewrites the Secrets; restart the Deployments afterwards to load them.
4. **First administrator (operator's step):** open `https://plane.doku-lab.net/god-mode/` at once and sign up: the
   first account to sign up there becomes the instance administrator. Then create the workspace and turn off open
   sign-up in the instance settings.
5. **Checks once after the first deployment:**
   - upload an attachment to a work item and open it again (presigned upload and download through `/uploads`), and
     check that `https://plane.doku-lab.net/uploads/` without a signature is refused (no anonymous listing);
   - the worker's memory: Celery starts as many processes as the node has CPUs (Plane sets no concurrency and the
     chart passes no extra environment). Compare `kubectl --context doku-lab -n plane top pod` for `plane-worker-wl`
     with its 1 GiB limit; if it is near, patch the worker's command in the kustomization to add `--concurrency=2`.

The chart fails to render if a Secret name is removed (`env.requireExplicitSecrets: true` and empty keys in Git),
so it can never fall back to its public example keys. `make plane-check` runs the offline test.

## Backups

Nothing is backed up automatically yet (database backups are M012). What to keep:

- **Database `plane`.** It is covered by the full dump of the cluster that `make postgresql-upgrade` takes. On its own:
  `scripts/secrets.py run /postgresql -- sh -c 'PGPASSWORD="$PG_APP_PLANE_PASSWORD" pg_dump -Fc -d "postgresql://plane@192.168.0.60:5432/plane?sslmode=require" -f .local/postgresql-backups/plane-$(date +%F).dump'`,
  then copy the file to TrueNAS. Restore with `pg_restore --clean --if-exists -d …` into the empty database, Plane stopped.
- **The `uploads` bucket**, through MinIO's API (not the volume: MinIO stores each object as `xl.meta` and parts,
  not as a plain file tree). In one shell `kubectl --context doku-lab -n plane port-forward svc/plane-minio 9000`, in
  another:

  ```sh
  scripts/secrets.py run /plane -- sh -c 'mc alias set plane http://localhost:9000 plane "$PLANE_MINIO_ROOT_PASSWORD"'
  mc mirror plane/uploads <backup dir>/plane-uploads-$(date +%F)
  mc alias remove plane   # the alias keeps the root password in ~/.mc/config.json
  ```

  Restore with `mc mirror <backup dir>/… plane/uploads` (not verified). The volume itself stays on `storage-01` under
  `/srv/k3s/plane/` (the `nvme-shared` class retains it when the claim is deleted).
- **The keys** `SECRET_KEY` and `LIVE_SERVER_SECRET_KEY` (`PLANE_SECRET_KEY`, `PLANE_LIVE_SERVER_SECRET_KEY` at
  `/plane`, part of the store's own backup). `SECRET_KEY` encrypts settings stored in the database (SMTP password,
  OAuth secrets): never rotate it, and restore a dump only together with the key it was taken with.
- Valkey and RabbitMQ hold nothing to keep.

Neither restore (database nor bucket) is verified yet; the restore test is still to be recorded (TASK-055).

## Operating notes

- Upgrades: change `planeVersion` and the chart version together (kustomization and Makefile); the sync runs the
  migrator hook again.
- The shared cluster runs PostgreSQL 18; Plane documents PostgreSQL 15 and has not been seen tested on 18 (its
  Django 5.2 needs 14 or newer). Watch the migrator Job's log on the first sync.
- Valkey has no password (the chart has no option for one); the network policies admit only the namespace's own pods.
- Valkey and RabbitMQ keep their volumes on `local-path`, on the node where they first started: if that node is lost
  or drained for good, their pods stay Pending. Their data is transient, so delete the claim and the pod and let the
  StatefulSet create both again on another node, e.g.
  `kubectl --context doku-lab -n plane delete pvc pvc-plane-redis-vol-plane-redis-wl-0 && kubectl --context doku-lab -n plane delete pod plane-redis-wl-0`
  (RabbitMQ: `pvc-plane-rabbitmq-vol-plane-rabbitmq-wl-0`, `plane-rabbitmq-wl-0`). Queued jobs are lost, nothing else.
- Images are pulled with `IfNotPresent` (tags are pinned), so a restart does not depend on `artifacts.plane.so`.
