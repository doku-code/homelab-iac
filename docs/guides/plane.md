---
title: Plane Community Edition on k3s
description: 'Plane CE in k3s: deployment, sign-in, backups, and the program in Plane: projects, states, ownership, reconciliation, events, the worker broker, messages, promotion, recovery.'
published: true
tags:
- guide
- archived
- plane
- k3s
- argocd
editor: markdown
date: '2026-12-31T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# Plane Community Edition on k3s

> **ID:** GUIDE-plane · **Type:** guide · **Status:** archived · **Updated:** 2026-12-31 · **Source:** Homelab/homelab-iac · commit [689c70b419e2](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/689c70b419e22ebc9766e1e6d59ba852e4b19c48/docs/guides/plane.md) · `docs/guides/plane.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/plane.md)
>
> **Related:** [TASK-055 — Plane Community Edition on k3s: deployment, data services, authentication and backups](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-055-plane-community-edition-on-k3s-deployment-data-services-auth.md) · [TASK-056 — Plane as the program's task interface: API integration for tasks, dependencies, boards and agent assignments](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-056-plane-as-the-program-s-task-interface-api-integration-for-ta.md) · [TASK-071 — Object-storage consolidation: Plane's bundled MinIO and other S3 consumers move to Garage](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-071-object-storage-consolidation-plane-s-bundled-minio-and-other.md) · [Plane 1.5.1 on an external S3 store, and Garage v2.6.0's S3 API](/docs/reference/external/plane-1-5-1-external-s3-and-garage-s3-api) · [Garage](/docs/guides/garage) · [ADR-005: Windmill over a versioned service catalog](/docs/decisions/adr-005-windmill-service-catalog) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [Engineering orchestration](/docs/guides/engineering-orchestration) · [Project agent contract](/docs/guides/agent-worker-rules) · [DokuLab engineering program](/docs/architecture/dokulab-program)

> **Archived (TASK-126, 2026-12-08).** Plane is decommissioned: OpenProject is the one backlog
> ([ADR-030](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g)), and the repository no
> longer deploys, synchronizes or relays anything of Plane's. This page describes Plane as it ran, for reading the
> history and the final recovery archive; none of its commands exist any more, and the SDK it called (`doku-plane`,
> `doku-automation/doku-plane-sdk`) is deleted (#1238). The decommissioning, the archive and
> how to restore from it: [Plane's decommissioning](/docs/guides/plane-decommissioning).

Plane is the project and work tracker of the operator and the agents (TASK-055; the API integration is TASK-056).
It is not needed to repair anything, so it runs in k3s ([ADR-011](/docs/decisions/adr-011-k3s-first-argocd-headlamp),
[ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k)).

## What runs where

| Part | Where | Data |
|---|---|---|
| web, space, admin, live, api, worker, beat-worker | Deployments in namespace `plane`, one replica each | none |
| Database | shared PostgreSQL ([ADR-015](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s)), database and role `plane`, `sslmode=require` | everything Plane knows: back up |
| Uploads and attachments | bundled MinIO, StatefulSet, 10 GiB on `nvme-shared` ([ADR-012](/docs/decisions/adr-012-external-nvme-storage-truenas-backups)), bucket `uploads`; after the switch Garage's bucket `plane-uploads` on the NAS's `backup-pool` USB disk, with MinIO as the hourly-mirrored second copy ([Object storage](#object-storage)) | files: back up |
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
- **`/god-mode` and `/spaces` redirect to their trailing slash** (middleware `trailing-slash`,
  `services/plane/redirects.yaml`, permanent, query kept, deeper paths untouched). Both are single-page apps built
  with the base path `/god-mode/` and `/spaces/`; Plane's own proxy (`apps/proxy/Caddyfile.ce`) redirects them the
  same way, the chart's IngressRoute does not. See [Troubleshooting](#troubleshooting-blank-admin-page).
- **Open sign-up is off** (`ENABLE_SIGNUP: "0"` in the chart's ConfigMap `plane-app-vars`,
  `services/plane/patches/signup.yaml`): see [Sign-up](#sign-up-invitations-only).

Network policies (`services/plane/access.yaml`, enforced by Cilium) deny all incoming connections to the namespace's
pods except from pods of the same namespace and from Traefik (`kube-system`, `app.kubernetes.io/name: traefik`) to
web, space, admin and live on 3000, api on 8000 and MinIO on 9000. Valkey, RabbitMQ, the workers and the Jobs admit
nothing from outside the namespace. Outgoing traffic is not restricted.

`plane.doku-lab.net` answers with the cluster's ingress (`ansible/vars/dns.yml`).

### The web container's request limit

Plane's web container is Caddy serving the built front end, and its image limits each client address to 300 requests
a minute (`/etc/caddy/Caddyfile`, zone `static`). The key is the real client: Caddy trusts private proxies and Traefik
sends `X-Forwarded-For` (read in the container's access log on 2026-12-05: `client_ip` was the browser's address,
`remote_ip` the Traefik pod). One cold page load asks for about 350 files, so a first visit or a forced reload got
HTTP 429 with `Retry-After: 59` on the page and its scripts for a minute, while the API and the card's status stayed
fine. `patches/web-caddyfile.yaml` mounts the same file with one number changed (`web/Caddyfile`: `events 1500`);
`tests/plane.py` fails when anything else differs from the image's file, so a new Plane version means reading its
Caddyfile again. To see refusals: `{namespace="plane", container="plane-web"} |= "429"` in Grafana's Explore.

## Sign-in: local accounts only (exception to ADR-017)

The Community Edition has email and password, magic codes (SMTP) and Google, GitHub, GitLab and Gitea OAuth. OIDC
and SAML are paid plans, so Plane cannot use Authentik. This is a recorded **exception to
[ADR-017](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in)**: Plane has no
blueprint, is in neither `AUTHENTIK_CLIENTS` nor `AUTHENTIK_FORWARD_AUTH`, and has no forward-auth in front of it
(that would mean two sign-ins, and the rule reserves forward-auth for services without a login of their own). The
route is LAN-only instead. Revisit this if Plane adds OIDC to the Community Edition.

### Sign-up: invitations only

`ENABLE_SIGNUP` is `0`: only the first administrator (at `/god-mode/`) and addresses invited to a workspace can create
an account. Checked in Plane v1.5.1's source: the administrator's sign-up
(`plane/license/api/views/admin.py`, `InstanceAdminSignUpEndpoint`) never reads `ENABLE_SIGNUP`, and the only sign-up
check (`plane/authentication/adapter/base.py`, `__check_signup`) lets an address with a pending workspace invitation
through when it is `0`.

**The variable only seeds the database.** At each start the api runs `configure_instance`, which writes
`ENABLE_SIGNUP` from the environment into the instance configuration (table `instance_configurations`) only if the row
does not exist yet; from then on Plane reads the database (`SKIP_ENV_VAR=1` by default). The value in Git therefore
applies to a new instance (or a restore into an empty database) only. On the running instance, whose row was created
with `1` at its first start (before this setting), the switch is **"Allow anyone to sign up even without an invite"**
in `/god-mode/` → Authentication: turn it off right after the first administrator exists.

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
4. **First administrator (operator's step):** open `https://plane.doku-lab.net/god-mode/` (with the trailing slash)
   at once and sign up: the first account to sign up there becomes the instance administrator. Then, in `/god-mode/`
   → Authentication, check that "Allow anyone to sign up even without an invite" is off (it is on for an instance
   created before `ENABLE_SIGNUP: "0"`; see [Sign-up](#sign-up-invitations-only)), and create the workspace. Others
   join by invitation.
5. **Checks once after the first deployment:**
   - upload an attachment to a work item and open it again (presigned upload and download through `/uploads`), and
     check that `https://plane.doku-lab.net/uploads/` without a signature is refused (no anonymous listing);
   - the worker's memory: Celery starts as many processes as the node has CPUs (Plane sets no concurrency and the
     chart passes no extra environment). Compare `kubectl --context doku-lab -n plane top pod` for `plane-worker-wl`
     with its 1 GiB limit; if it is near, patch the worker's command in the kustomization to add `--concurrency=2`.

The chart fails to render if a Secret name is removed (`env.requireExplicitSecrets: true` and empty keys in Git),
so it can never fall back to its public example keys. `make plane-check` runs the offline test.

## Backups

Nothing is backed up automatically yet. The database's backups are designed (pgBackRest of the whole shared cluster
into Garage, [PostgreSQL backups](/docs/guides/postgresql-backups), TASK-070, not deployed); what covers the attachments, and
when: [backup and recovery](/docs/architecture/backup-and-recovery). `make
plane-export` (below, [Export and backup](#export-and-backup)) writes a readable record of the work items; it is
not a backup. What to keep:

- **Database `plane`.** It is covered by the full dump of the cluster that `make postgresql-upgrade` takes (on the
  database hosts, as `postgres`). The workstation is **not** one of the database's allowed clients
  (`patroni_clients` in `ansible/roles/patroni_postgresql`), so a `pg_dump` against `192.168.0.60` from it times out;
  a dump of `plane` alone has to run on a database host (`pg_dump -Fc plane` as `postgres`) or from an allowed
  client. Restore with `pg_restore --clean --if-exists -d …` into the empty database, Plane stopped, together with
  the `SECRET_KEY` it was taken with (below).
- **The `uploads` bucket**, through MinIO's API (not the volume: MinIO stores each object as `xl.meta` and parts,
  not as a plain file tree). In one shell `kubectl --context doku-lab -n plane port-forward svc/plane-minio 9000`, in
  another:

  The `minio/mc` image is no longer published on Docker Hub; rclone takes the S3 settings from the environment (`-e NAME`
  without a value passes it on), so the root password stays out of files and command lines:

  ```sh
  scripts/secrets.py run /plane -- sh -c 'export RCLONE_CONFIG_PLANE_TYPE=s3 RCLONE_CONFIG_PLANE_PROVIDER=Minio \
      RCLONE_CONFIG_PLANE_ENDPOINT=http://127.0.0.1:9000 RCLONE_CONFIG_PLANE_ACCESS_KEY_ID=plane \
      RCLONE_CONFIG_PLANE_SECRET_ACCESS_KEY="$PLANE_MINIO_ROOT_PASSWORD"
    docker run --rm --network host --user "$(id -u):$(id -g)" -e HOME=/tmp -e RCLONE_CONFIG_PLANE_TYPE \
      -e RCLONE_CONFIG_PLANE_PROVIDER -e RCLONE_CONFIG_PLANE_ENDPOINT -e RCLONE_CONFIG_PLANE_ACCESS_KEY_ID \
      -e RCLONE_CONFIG_PLANE_SECRET_ACCESS_KEY -v "<backup dir>:/out" docker.io/rclone/rclone:1.71 \
      copy plane:uploads /out/plane-uploads-$(date +%F)'
  ```

  Restore is the same command with source and target swapped (`copy /out/… plane:uploads`). The volume itself stays on `storage-01` under
  `/srv/k3s/plane/` (the `nvme-shared` class retains it when the claim is deleted). Once Plane is on Garage
  ([Object storage](#object-storage)) the bucket to keep is `plane-uploads` on `https://s3.doku-lab.net`, region
  `garage`: the same rclone command with `PROVIDER=Other`, `RCLONE_CONFIG_PLANE_REGION=garage` and the **read-only key**
  `plane-uploads-read` (`PLANE_UPLOADS_READ_ACCESS_KEY_ID`, `PLANE_UPLOADS_READ_SECRET_ACCESS_KEY` at `/plane`), never
  Plane's runtime key (read and write: a backup job holding it could change or overwrite what it backs up) and never
  the admin key (owner: it could change the bucket's lifecycle and delete every object). A restore into Garage writes,
  so it uses Plane's key, by hand.
- **The keys** `SECRET_KEY` and `LIVE_SERVER_SECRET_KEY` (`PLANE_SECRET_KEY`, `PLANE_LIVE_SERVER_SECRET_KEY` at
  `/plane`, part of the store's own backup). `SECRET_KEY` encrypts settings stored in the database (SMTP password,
  OAuth secrets): never rotate it, and restore a dump only together with the key it was taken with.
- Valkey and RabbitMQ hold nothing to keep.

Restore test, 2026-12-04 (TASK-055): the bucket held no object yet (Plane has no attachment); the copy out and back
into a throw-away server of the same image ran and compared empty. The database restore test is open: it needs a
dump taken on a database host or an allowed client (above).

## Object storage

**Durability, before and after the switch.** Today the attachments are one copy on the bundled MinIO's volume, NVMe
on `storage-01` outside k3s (ADR-012), with no scheduled backup (only the manual rclone copy above). After the switch
Plane's live attachments are on Garage's single node, whose data is the **single USB disk** of the NAS's
`backup-pool`: not highly available, not a backup, and the same disk that is also the backup destination and is
shared with Proxmox Backup Server. [ADR-023](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) allows an application's
objects on Garage; they are not a PVC, so ADR-012 (no live PVC on TrueNAS) is not breached. **Second copy (the lead's
decision, TASK-071 review):** the bundled MinIO stays as the second copy, refreshed every hour by the mirror below
(Garage → MinIO), until the application backups of TASK-070 exist. Accepted risk: an attachment uploaded after the
switch has one copy, on that USB disk, for up to an hour (until the next mirror run), longer while the mirror fails
(its alerts below).

### How the store is selected

Plane reads the Secret that `external_secrets.doc_store_existingSecret` in `services/plane/values.yaml` names;
`services/plane/object-store.yaml` (removed with the deployment, TASK-126) describes the two stores and which Secret
belongs to each. Compatibility (what Plane 1.5.1 and the chart read, what Garage supports):
[REF-plane-external-s3-garage](/docs/reference/external/plane-1-5-1-external-s3-and-garage-s3-api).

| | Plane on MinIO (committed on `main`) | Plane on Garage (the switch) |
|---|---|---|
| `doc_store_existingSecret` | `plane-doc-store` | `plane-garage-store` |
| What Plane reads | `USE_MINIO=1`, `http://plane-minio:9000`, bucket `uploads`, MinIO's root account | `USE_MINIO=0`, `https://s3.doku-lab.net`, `AWS_REGION=garage`, bucket `plane-uploads`, Plane's key `plane-uploads` |
| What the browser reaches | `https://plane.doku-lab.net/uploads/…` (presigned, the chart's route to MinIO) | `https://s3.doku-lab.net/plane-uploads/…` (presigned, the edge pair, LAN only) and the bucket's CORS rule |
| Bundled MinIO | serves Plane | runs, unused by Plane, the second copy (the mirror) |
| Mirror CronJob | suspended | hourly |

The bundled MinIO and its bucket Job read `plane-doc-store` in both positions (`patches/minio.yaml`,
`patches/bucket-job.yaml` pin it, since the chart would otherwise point them at the switched name). With Plane on
MinIO that renders exactly what the chart renders today, so **integrating this change needs no Secret first and
restarts nothing**: the only new objects are the suspended CronJob and its ConfigMap. `make plane-secrets` keeps
writing `plane-doc-store` as before, and writes `plane-garage-store` and `plane-objects-mirror` once their keys are in
`/plane`. The switch is one commit, `doc_store_existingSecret` and the mirror's `suspend: false`: api, worker,
beat-worker and the migrator then roll over by themselves (their pod template names the Secret), and a revert rolls
them back; no `rollout restart`. `minio.local_setup` stays `true`.

**Keys** (`services/garage/buckets.yaml`, final before the first apply: `garage-buckets.py` never revokes):

| Key | Grant on `plane-uploads` | Store path | Used by |
|---|---|---|---|
| `plane-uploads` | read, write | `/plane` | Plane (api, worker, beat-worker), the migration's writes (`copy` to Garage) |
| `plane-uploads-read` | read | `/plane` | the mirror (Secret `plane-objects-mirror`), the migration's reads, backups |
| `plane-uploads-admin` | owner | `/garage` | `make plane-objects-cors` only; never in a workload |

No runtime key is owner: an owner key can change the bucket's CORS, website and lifecycle settings and delete the
bucket once it is empty, and a lifecycle rule is a second way to delete every object. Only an owner may put the CORS
rule, so that is the admin key's single use.

### Migration tool

`scripts/plane-objects.py` (Make targets `plane-objects-*`, comments in the Makefile). Every command first prints its
direction and both endpoints, then reads.

- `plan` lists both buckets (counts, sizes) and writes nothing.
- `copy` copies what is missing or different, with its stored headers (Content-Type, Content-Disposition, user
  metadata) and two recorded ones, `x-amz-meta-sha256` and `x-amz-meta-source-etag`. What is identical is skipped, so
  an interrupted copy resumes. It compares cheaply: same size and the same plain ETag (the MD5 of a single-part
  upload, on both stores), or the destination's recorded source ETag equal to the source's (one HEAD); only otherwise
  both objects are read. `PLANE_OBJECTS_MISSING_ONLY=yes` writes only keys the destination lacks and reports the ones
  that differ without writing them (exit 3): the catch-up towards the store Plane uses. `PLANE_OBJECTS_RECHECK=yes`
  reads both sides of every same-size object: the repair when `verify` found an object damaged on the destination
  whose ETag did not change.
- `verify` reads every object on both sides in full and compares size, SHA-256 and Content-Type (never ETags), exit 1
  on any difference.
- An empty source is refused (a verify of "0 of 0" proves nothing); a missing bucket is an error.
- A `copy` into the store Plane uses is refused before any request unless it is missing-only, or
  `PLANE_OBJECTS_OVERWRITE_LIVE=yes` is given on make's command line (an exported value stops the target, as for the
  direction): step 7's command reused after the switch would otherwise overwrite live Garage objects that differ from
  MinIO's, and the same `to-minio` after a revert. **Caveat:** the tool reads the position from the working tree's
  `services/plane/values.yaml`, not from the cluster: run it from a checkout of what Argo CD has synced (after the
  switch is merged, pull before copying). The mirror's own mode is not affected.

The source is only read (the client refuses anything but GET and HEAD); nothing is deleted on either side. Reports go
to `.local/plane-objects/` (directory 0700, corrected if looser; files 0600; keys, sizes and checksums, no
credential), also for a run that stopped half-way (`"status": "aborted"`). A body cut short, an answer that is not a
listing, a timeout: a clean error, never a traceback. A redirect is never followed (it would hand the signed headers
to another host). Garage only over https; plain http only to MinIO at the Service inside the namespace
(`plane-minio`, `plane-minio.plane.svc[.cluster.local]`) or through the port-forward (`127.0.0.1`, `localhost`,
`::1`).

**Direction**: `to-garage` (the default) or `to-minio`, and only one way to choose it: on make's command line,
`make plane-objects-copy PLANE_OBJECTS_DIRECTION=to-minio …`. A `PLANE_OBJECTS_DIRECTION` in the environment stops the
target (a value left exported must never choose a direction); the tool itself takes `--direction` only.

### The mirror (the second copy)

`services/plane/mirror/cronjob.yaml`: CronJob `plane-objects-mirror` in namespace `plane`, hourly at minute 17,
`python:3.13.18-alpine` pinned by digest (Renovate's kubernetes manager tracks it), running `plane-objects.py mirror`
from a ConfigMap that kustomize generates from `services/plane/mirror/*.py` (copies of the two scripts, checked equal
by `tests/plane-objects.py`; refresh with `make plane-objects-mirror-files`). Standard library only, nothing installed
at start, no Kubernetes API token, no workstation. It reads Garage at `https://s3.doku-lab.net` with the read-only key
(Secret `plane-objects-mirror`) and writes MinIO at `http://plane-minio:9000` with its root account from
`plane-doc-store`; Plane's write key and the admin key never reach it. Each run:

1. copies to MinIO what is missing there or differs from Garage (overwriting it: MinIO is not live then), never
   deletes; objects deleted in Plane therefore **accumulate on MinIO** (accepted: a restore from MinIO brings them back
   as unreferenced files, harmless);
2. ends with a verify by the same cheap comparison, which must pass, or the run fails; a summary on stdout, no report
   file.

What a green run proves: every object Garage listed is on MinIO with the same size, and either the same plain ETag
(MD5) or a recorded source ETag equal to Garage's current one, i.e. MinIO holds a copy written from those bytes (each
PUT carries Content-MD5, so MinIO checked them on arrival). What it does not prove: that MinIO's disk still returns
those bytes now, or that Garage's do (neither side's content is read again): an object damaged at rest on MinIO with
its metadata intact passes every hour. That is the weekly verify (below). An object whose two
ETags cannot be compared (MinIO's original multipart, Garage's copy single-part) and that MinIO holds without a
recorded ETag is read on both sides in each run; Plane's own uploads are single-part presigned POSTs.

Suspended in the committed manifest: while Plane uses MinIO, Garage is empty or stale and MinIO is the live store,
which the mirror must not overwrite. The switch commit enables it. Its Jobs carry the label
`app.kubernetes.io/name=plane-objects-mirror` (`kubectl -n plane get jobs -l app.kubernetes.io/name=plane-objects-mirror`).

The scripts' ConfigMap is generated with a content hash in its name, and Argo CD does not prune here: every change of
the scripts leaves the previous `plane-objects-mirror-scripts-…` ConfigMap behind. Harmless (nothing reads it); delete
old ones by hand when convenient.

**The weekly verify** (`services/plane/mirror/verify.yaml`): CronJob `plane-objects-verify`, Sunday 03:47 UTC, the
same image, pod settings, Secrets (by `secretKeyRef`) and ConfigMap, running `plane-objects.py mirror-verify`: every
object Garage lists is read in full on both sides and compared by size, SHA-256 and Content-Type; exit 1 on any
difference. It never writes: both clients send GET and HEAD only. A green run proves that, at that time, MinIO
returned the same bytes as Garage for every object older than two hours (`PLANE_OBJECTS_VERIFY_GRACE`, 7200 s:
uploads the mirror has not copied yet are counted as recent, not compared; they are checked the week after).
`concurrencyPolicy: Forbid`; `activeDeadlineSeconds` 10800 (three hours), assuming at most both copies of a full
10 GiB bucket (MinIO's volume, the most it can hold) read at 2 MiB/s together; Plane's bucket is far smaller, and a
run that needs longer fails and alerts. A mirror run during the verify is harmless: the mirror writes on MinIO only
objects new on Garage (recent, not compared) or objects that differ (a difference either way); an object it rewrites
under the verify is reported as changed since the listing, and the next week's run decides. The verify repairs
nothing: when it reports differences, look at its log (`DIFFERENT <key>: …`), then repair by hand with
`scripts/secrets.py run /plane -- make plane-objects-copy PLANE_OBJECTS_DIRECTION=to-minio PLANE_OBJECTS_APPROVED=yes
PLANE_OBJECTS_RECHECK=yes` (MinIO is not live after the switch) and start a verify run by hand
(`kubectl … create job --from=cronjob/plane-objects-verify plane-objects-verify-manual`). Suspended in the committed
manifest and enabled by the switch commit, together with the mirror.

**Alerts** (`services/observability/alerts.yml`, group `kubernetes`), on kube-state-metrics' series (its allow-list in
`services/observability/kube-state-metrics.yaml` now also keeps `kube_cronjob_status_last_successful_time` and
`kube_cronjob_spec_suspend`; `kube_job_status_failed` was already kept): `PlaneObjectsMirrorFailed` (a mirror Job
failed; the Job is removed two hours after it finished, so one failure followed by a success clears it then),
`PlaneObjectsMirrorStale` (enabled and the last success older than two hours, held 30 minutes) and
`PlaneObjectsMirrorNeverSucceeded` (enabled, no success at all for two hours). The same for the weekly verify:
`PlaneObjectsVerifyFailed`, `PlaneObjectsVerifyStale` (enabled, last success older than eight days) and
`PlaneObjectsVerifyNeverSucceeded` (enabled, none for eight days; a vmalert restart restarts that count). Both
CronJobs exist in either position from integration on, so `PlaneObjectsMirrorUnobserved` and
`PlaneObjectsVerifyUnobserved` fire when a CronJob's series is absent for an hour (the CronJob deleted,
kube-state-metrics not scraped, its allow-list regressed): without them every other rule would be silent.

### Live steps (the lead, in this order)

Every command runs at the workstation. MinIO is reached through
`kubectl --context doku-lab -n plane port-forward svc/plane-minio 9000` in another shell (steps 5 to 12).

1. **Preconditions, before integrating this change.** `services/garage/buckets.yaml` is final (the three keys and grants
   above; nothing applied yet). No Secret has to exist first and nothing restarts (above; `tests/plane.py` checks that
   the chart's own envFrom for MinIO and its bucket Job is the one the patches pin). Two read-only checks first:
   `kubectl --context doku-lab -n plane get statefulset plane-minio-wl -o
   jsonpath='{.spec.template.spec.containers[0].envFrom}'` prints exactly
   `[{"secretRef":{"name":"plane-doc-store","optional":false}}]`; and an Argo CD diff of the candidate
   (`argocd app diff plane --revision <commit>`, or the UI's diff) shows only the two CronJobs and the ConfigMap
   `plane-objects-mirror-scripts-…` added, nothing changed. Also `kubectl --context doku-lab -n plane get secret
   plane-minio`: a Secret of that name left by an earlier attempt is recorded in TASK-071 and left alone (never
   deleted without the operator's word). Integrate; after the sync `kubectl --context doku-lab -n plane get cronjob`
   shows `plane-objects-mirror` and `plane-objects-verify` with `SUSPEND True`, and the MinIO pod's age did not change.
2. **Bucket and keys**: `scripts/secrets.py run /garage -- make garage-buckets-plan` shows only additions besides the
   existing lines: `key plane-uploads`, `key plane-uploads-read` (both to `/plane`), `key plane-uploads-admin` (to
   `/garage`), `bucket plane-uploads: would create`, and the grants `plane-uploads … would allow read, write`,
   `plane-uploads-read … would allow read`, `plane-uploads-admin … would allow owner`, nothing else. Then
   `… make garage-buckets-apply GARAGE_APPLY_APPROVED=yes` ends with `Garage matches services/garage/buckets.yaml`.
   Then `scripts/secrets.py run /plane /postgresql -- make plane-secrets PLANE_SECRETS_APPROVED=yes` (ends with
   `… plane-rabbitmq plane-garage-store plane-objects-mirror applied; Plane's object store: minio (…)`: nothing reads
   the two new Secrets yet) and `make plane-objects-secrets-check` lists both.
3. **CORS, with the admin key**: `scripts/secrets.py run /garage -- make plane-objects-cors-plan` prints
   `CORS on plane-uploads: none; would set …`; `… make plane-objects-cors PLANE_OBJECTS_CORS_APPROVED=yes` prints
   `CORS on plane-uploads: set; read back, matches …`. The preflight from Plane's origin,
   `curl -s -o /dev/null -D - -X OPTIONS -H 'Origin: https://plane.doku-lab.net' -H 'Access-Control-Request-Method: POST'
   https://s3.doku-lab.net/plane-uploads/x`, shows `access-control-allow-origin: https://plane.doku-lab.net` and
   only that origin; the same with `Origin: https://example.org` answers `HTTP 403` (a failed preflight: the browser
   refuses the request; Garage's error answer itself carries `access-control-allow-origin: *`, which grants nothing
   on a 403) \[verified live, 2026-12-05\].
4. **The mirror and its alert**: the CronJob exists, suspended (step 1). Prove the alert path once while Garage is
   still empty: `kubectl --context doku-lab -n plane create job --from=cronjob/plane-objects-mirror
   plane-objects-mirror-alert-test`; its log ends with `the source garage … is empty`, the Job fails and
   `PlaneObjectsMirrorFailed` fires within minutes (it clears when the Job is removed, two hours later, or by
   `kubectl … delete job plane-objects-mirror-alert-test`). This Job is also the only check before the switch that the
   mirror's own image (its CA bundle, not the api image's) reaches `https://s3.doku-lab.net` with the read-only key:
   **only** a log ending in `the source garage … is empty` passes. Any other failure (a certificate error, DNS,
   `SignatureDoesNotMatch` or `AccessDenied`, an image pull that waits until the deadline) fires the same alert and
   means stop. Its first real run is right after step 12.
5. **Plan**: `scripts/secrets.py run /plane -- make plane-objects-plan`: record the source's object count N and size;
   N > 0 (an empty source stops the tool); the destination empty; `copy would write N missing`.
   If the source really is empty (Plane has no attachment yet: on 2026-12-05 the bucket held 0 objects), the Make
   target stops by design; `scripts/secrets.py run /plane -- .venv/bin/python scripts/plane-objects.py plan
   --direction to-garage --allow-empty` records `0 objects` on both sides, steps 7 and 8 have nothing to do, and
   after the switch the upload of step 12 comes before the mirror's first run (it fails on an empty Garage).
6. **Maintenance note**: tell the operator (the only person uploading) not to upload or delete attachments until
   step 11; the program's automation writes work items and comments, no files \[inferred from `scripts/plane_api.py`\].
7. **Copy**: `… make plane-objects-copy PLANE_OBJECTS_APPROVED=yes` prints `minio -> garage: N copied (…), 0 already
   identical, … 0 failed; report .local/plane-objects/copy-to-garage-….json`. A failure exits 1: run it again.
8. **Verify**: `… make plane-objects-verify` prints `N of N objects identical (…), 0 different`, exit 0, with the N of
   step 5.
   **8b. Before the switch, from Plane's side:** from inside an api pod, one HTTPS request proves DNS, TLS trust, the
   route and the edge's LAN-only rule after the cluster's SNAT:

   ```sh
   kubectl --context doku-lab -n plane exec deploy/plane-api-wl -- python -c '
   import urllib.request, urllib.error
   try:
       urllib.request.urlopen("https://s3.doku-lab.net/", timeout=10)
   except urllib.error.HTTPError as error:
       print(error.code)'
   ```

   prints `403` (Garage refusing an anonymous request). A certificate error, a timeout or another code: stop. Then
   Plane's Content-Security-Policy: `curl -sI https://plane.doku-lab.net/ | grep -i content-security-policy` and
   `curl -s https://plane.doku-lab.net/ | grep -io '<meta[^>]*content-security-policy[^>]*>'`; if either exists, its
   `connect-src` and `img-src` must allow `https://s3.doku-lab.net` (or `*`/`https:`), else stop: the browser would
   block uploads and images.
9. **Switch**: `make plane-objects-secrets-check` lists `plane-doc-store`, `plane-garage-store` and
   `plane-objects-mirror` with their key names (never values) and exits 0 only when every expected key is there; then
   merge the switch commit (branch `task/task-071-plane-switch`: `doc_store_existingSecret: plane-garage-store` and
   `suspend: false` for the mirror and the weekly verify). Argo CD rolls api, worker, beat-worker (and runs the
   migrator hook); wait for `kubectl --context doku-lab -n plane rollout status deployment plane-api-wl` (and
   `plane-worker-wl`, `plane-beat-worker-wl`), and until `kubectl … get pods` shows none of their old pods (still
   reading MinIO) left, terminating ones included.
10. **Catch-up, missing only**: first `kubectl --context doku-lab -n plane get jobs -l
    app.kubernetes.io/name=plane-objects-mirror` shows no active run (wait for it to finish, or delete that Job): a
    mirror run that started while an old pod still wrote to MinIO may overwrite MinIO objects. Then
    `… make plane-objects-copy PLANE_OBJECTS_APPROVED=yes PLANE_OBJECTS_MISSING_ONLY=yes`
    copies anything uploaded to MinIO between step 7 and the rollout (normally `0 copied`) and never replaces an object
    on Garage, which is live now; exit 3 lists objects that differ: look at them before anything else.
11. **Functional check in Plane**: open a work item with an attachment from before the switch and download it (the
    browser's address is now `https://s3.doku-lab.net/plane-uploads/…?X-Amz-…`); an image in a description renders;
    upload a new attachment and open it again; `curl -s -o /dev/null -w '%{http_code}\n'
    https://s3.doku-lab.net/plane-uploads/` prints `403` (no anonymous listing). The api's log has no S3 error:
    `kubectl --context doku-lab -n plane logs deploy/plane-api-wl --since=15m | grep -i -E 'botocore|ClientError'`.
12. **Second verify**: `make plane-objects-verify` prints `0 different` and `1 only on the destination` (the new
    upload, or more). Then the mirror's first run:
    `kubectl --context doku-lab -n plane create job --from=cronjob/plane-objects-mirror plane-objects-mirror-first`;
    its log ends with `verify: N on Garage, 0 not on MinIO as on Garage, …`; the alerts stay quiet afterwards. Record
    steps 2, 3, 4, 5, 7, 8, 8b, 11 and 12 in TASK-071.

**Rollback** (any time after step 9), in this order, so that no attachment is missing while Plane changes store:

1. Maintenance note (no uploads until the end).
2. While Plane still serves from Garage: `scripts/secrets.py run /plane -- make plane-objects-copy
   PLANE_OBJECTS_DIRECTION=to-minio PLANE_OBJECTS_APPROVED=yes` (MinIO is not live: what differs there is
   overwritten; with the mirror green this copies little), then `make plane-objects-verify
   PLANE_OBJECTS_DIRECTION=to-minio`: `0 different`.
3. `kubectl --context doku-lab -n plane get jobs -l app.kubernetes.io/name=plane-objects-mirror` shows no active run
   (wait for it, or delete that Job): once Plane is back on MinIO, a running mirror could overwrite MinIO objects
   that differ from Garage. Then revert the switch commit: Argo CD rolls Plane back to `plane-doc-store` (untouched
   since step 1, so no `plane-secrets` is needed) and suspends the mirror and the verify; wait for `rollout status`
   and for the old pods to be gone, and pull the revert before step 4 (the tool reads the position from the working
   tree).
4. Catch-up, missing only: `make plane-objects-copy PLANE_OBJECTS_DIRECTION=to-minio PLANE_OBJECTS_APPROVED=yes
   PLANE_OBJECTS_MISSING_ONLY=yes` (anything uploaded between step 2 and the rollout; never replaces an object on
   MinIO, live again), then `make plane-objects-verify PLANE_OBJECTS_DIRECTION=to-minio`.

Objects deleted in Plane after the switch stay on MinIO (unreferenced, harmless). Garage's bucket and keys stay.

### Retiring the bundled MinIO (not prepared here)

Only with the operator's explicit word, recorded in TASK-071, and only when all of these hold: Plane has run on Garage
without S3 errors for an agreed period; the mirror has run green for the agreed period and the last weekly verify
is green; a backup of `plane-uploads`
outside the `backup-pool` disk exists (TASK-070) and a restore from it, made with the read-only key, was verified; a
final `make plane-objects-verify PLANE_OBJECTS_DIRECTION=to-minio` shows `0 different`; the MinIO volume is copied off
(rclone, above) and kept. The retirement is its own change: the mirror and the verify removed, `minio.local_setup: false`, the two
MinIO patches removed, the exception entry for Plane's object storage removed from
`services/data-services-exceptions.yaml`; the retained volume under `/srv/k3s/plane/` deleted by hand, last.

## Program tasks in Plane

Plane is the operational interface of the engineering program: the board people and the lead read, where planning
decisions are taken. `tasks/` stays the record: definition, evidence and completion
([ADR-022](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d), proposed).
Workers take part without any Plane credential, through the lead's broker (see "Worker operations").

### The cutover switch (TASK-097)

`writes:` in `services/plane/projects.yaml` is `enabled` until the cutover to OpenProject; the cutover commit changes
that one line to `writes: disabled` ([ADR-030](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g)).
From then `make plane-sync-plan` and `make plane-migrate-plan` print `plane-sync: <reconcile|migrate> disabled: Plane
takes no writes since the cutover to OpenProject (TASK-097, ADR-030): …; nothing read, nothing written` (exit 0, no
report written), and every writer refuses with that sentence before contacting Plane or queueing anything:
`plane-sync-apply` and `plane-migrate-apply` (exit 1, also the Windmill script, which runs `plane-sync.py` from main),
`plane-broker` and its timer, every `plane-task.py` event, `replay`, `refresh` and `promote` (exit 3; so
`agent-worker.sh start/stop --task` print their usual "Plane event … not applied" warning), `plane-views-apply` and
`plane-pages-apply` (exit 2); `make plane-board` skips its broker run. Every worker command (`plane-task.py mine`,
`backlog`, `show`, `comments`, `report …`) but `inbox` refuses too (exit 3), before the mirror is read or the spool
written: a worker's assignment is the lead's brief and its report goes to the lead
([worker rules](/docs/guides/agent-worker-rules)); `agent-worker.sh prepare` creates no `.plane/slug` and no spool directory and
checks no relay. Reads keep working: `make plane-board`,
`plane-cycle`, `plane-queue`, `plane-trusted-ids`, `plane-views-plan`, `plane-pages-plan` and `make plane-export`.
`tests/plane-sync.py` (`test_cutover_switch`) and `tests/plane-broker.py` (`test_cutover_disabled`,
`test_worker_commands`, `test_agent_worker_prepare`) prove it offline; the Plane tests pass with either committed
value (their worlds force `writes: enabled` on a copy, `tests/fixtures/plane_writes.py`), so the cutover commit and
its revert pass the merge gate. A Windmill run with `writes: disabled` on main ends with
`{"plane_reconcile": {"mode": "disabled", …}}` (a dry run) or fails (an apply).
Rollback: the same line back to `enabled` ([cutover runbook](/docs/guides/openproject-cutover-runbook#rollback)).

### Projects

One workspace, `homelab-iac`; one project for the program and **one per participating repository** of the
[registry](/docs/architecture/dokulab-program#registry). The configuration is `services/plane/projects.yaml`
(validated by `scripts/plane_projects.py` and `tests/plane-broker.py`; `tests/plane-sync.py` fails when a registry
repository has no project):

| Project | Kind | Holds |
|---|---|---|
| **HOMEL**, "Program Management" | program | program-level items (see "Routing"): objectives, milestones as modules, cross-repository dependencies, global priorities, integration and release coordination. The existing project, renamed by the reconciliation; the identifier HOMEL and every item id stay |
| **IAC** "homelab iac", **SSDK** "doku secrets sdk", **NSDK** "doku netbox sdk", **PSDK** "doku plane sdk", **TOFU** "doku tofu modules", **ANSB** "doku ansible collection", **RENO** "renovate config" (the repository's name with spaces for hyphens: Plane 1.5.1 refuses a project name holding a hyphen, a dot or other punctuation, found at the first live apply on 2026-12-05) | repository | the work of one repository: its program tasks, bugs, improvements, tests, technical debt found while working |

Each repository entry names its project and its Forgejo path (`owner/name`). **The reconciliation creates a
configured project that does not exist** (as the automation account, with the operator as project lead, the
description naming the repository, modules and saved views switched on: Plane creates a project with both off and
then refuses its modules, found at the first live apply; a project of ours on which Plane reports one off gets it
switched on, never off; the same nine states and the owned label groups are set up by the same run) and
then makes the configured `members` (operator, automation) project members as admin. What it cannot do is reported,
never a failure: Plane's API adds a project member only for a project admin (`ProjectAdminPermission`), and the
member must already be in the workspace. In a project the automation account created it is admin; in HOMEL it is a
Member, so there the report says `manual` and the lead adds the member in the UI (project settings → Members). A
project's identifier never changes.

**Only explicitly owned projects are managed.** One rule (`plane_projects.owned`), used by every reader and
writer (the reconciliation, the migration, the events, the board and cycle, the broker's policy, the saved views and
pages): a repository project is ours only when the automation account created it (`created_by`), or it is listed
under `adopt` in `projects.yaml`, and then only under its configured name. A person who **renames** a repository
project in the UI therefore makes it "not ours": the reconciliation, the migration and the events refuse it
(`conflict`) until the configured name is restored in the UI (ownership via `created_by` is not yet verified live:
see the migration checklist). Any other project with a configured identifier (a person's, a demo project) is
a `conflict` (exit 1): no rename, no members, no items; its tasks wait under `waiting_for_project`. Only the program
project (HOMEL) is renamed. SYNCTEST and any project, module, view or page not in the configuration are never read
for writing. Until a project exists (a dry run, or an apply Plane refused) its items are
listed under `waiting_for_project`; the broker leaves a missing project out of its policy with a warning.
Engineering Platform, Observability and Security and Recovery stay workstream labels. The file also lists the
**worker projects** (where a worker may file a discovery; never the program project) and the **trusted authors**, pinned by Plane user id, a lower-case UUID
(`operator`: the operator's account; `automation`: the key's own user). `make plane-trusted-ids` (read-only) prints
the key's id and the workspace members; the lead records them.
A value starting with `UNSET` is ignored, so an unconfigured role trusts nobody, and with none set no comment is an
instruction and nothing counts as an answer on the board (fails closed; every broker run warns). The SDK trusts
only the list it is given, never its key's own user implicitly (only its CLI's opt-in `--trust-me` does); the
contract test runs the release's delivery and mirror with the committed file and with every role `UNSET`.

A new repository joins in the same change that registers it: a line in `repositories` (project identifier,
Forgejo path), its identifier in `worker_projects`, and a row in the registry; the next reconciliation creates
the project ([repository conventions](/docs/architecture/dokulab-program#repository-conventions)).

Nothing is duplicated across boards: one authoritative item per task, in its routed project. A dependency between
items of different projects is written as a `blocked_by` relation (Plane's relations are workspace-scoped; the
release's fake accepts any item of the workspace) and reported under `cross_project`; relations are only added,
never removed.

| Piece | What it does |
|---|---|
| `scripts/plane-sync.py` | Derives the desired document from `tasks/` and `milestones/` (offline) and `reconcile`s Plane with it |
| `scripts/plane-board.py`, `make plane-board` | Reads the board against the worker sessions: ready work, in-flight work, drift |
| `scripts/plane-task.py` | Sends the orchestration events (assign, review, ci, integrate, blocked, release, done) |
| `scripts/agent-worker.sh … --task TASK-x` | Sends `assign` on `start` and `release` on `stop` and `remove` |
| `windmill/f/plane/reconcile.py` and its schedule | The reconciliation every 15 minutes (committed disabled) |
| `scripts/plane-task.py broker`, `make plane-broker`, the systemd user timer | The worker broker: relays requests, delivers messages, exports the mirror |
| `scripts/plane-task.py promote PROJECT-n` | Turns a Plane item into `tasks/TASK-xxx` and adopts it |
| `scripts/plane-task.py mine`, `report`, … | The worker commands (no key; delegated to `doku-plane worker`) |
| `scripts/plane-sync.py migrate`, `make plane-migrate-plan`/`-apply` | Moves the items created before the routing into their projects (see "Migration") |
| `services/plane/views.yaml`, `scripts/plane_views.py`, `plane-task.py queue`, `make plane-queue` | The ten scheduling views (see "Views") |
| `services/plane/pages.yaml`, `scripts/plane-pages.py`, `make plane-pages` | The generated pages (see "Pages") |
| `scripts/plane_web.py`, `make plane-views-*`, `make plane-pages-plan`/`-apply` | Optional: saved views and pages through the web application's API (Plane 1.5.1 only) |
| `make plane-cycle` (`plane-board.py --cycle`) | The Plane-first scheduling cycle (see "Cycle") |
| `scripts/plane_api.py` | The only module that calls the `doku-plane` SDK (0.2.0 as built) |

The live targets need `doku-plane` 0.2.0 (TASK-063); until it is pinned in `requirements-doku.txt` they stop with
"doku-plane 0.2.0 or newer is required". The offline tests use a fake SDK (`tests/fixtures/fake-doku-plane`).

### What is published

Every `tasks/TASK-*.md` whose frontmatter has a `program` block becomes one work item, identified by external
source `homelab-iac/tasks` and external id = the task id (never by title). The external source never changes after
the first apply. Tasks without a program block, or with `program: null`, are skipped. Nothing is ever deleted: a
task that loses its program block is reported as orphaned.

| Work item field | From Git |
|---|---|
| Title | `title` |
| Description | the whole task ([Work-item content](#work-item-content)), then a *Metadata* list of the program block (repo, stage, agent, branch, pr, ci, artifacts, blockers, authorization; `workspace` is a local path and is left out) and `source` (path @ commit), `content` (digest) |
| State | the state table below |
| Priority | `critical` → urgent, `high` → high, `medium` → medium, `low` → low |
| Labels | `repo:<name>` per repository of `program.repo` (last path segment, lower case), `milestone:<id>` per milestone, `workstream/<name>` from `program.workstream`, `approval:operator` while an open task's `program.authorization` starts with "needs the operator", "needs operator" or "required" |
| Modules | one per `milestones/M*.md`, named `<id> <title>`; the item joins the module of `milestone` and of every `related_milestones` entry. HOMEL has every milestone's module; a repository project the modules of its own items' milestones, same names |
| Blocked by | `depends_on`, only ids that are themselves published |

**Modules** are created and updated from the milestone files: `planned` → planned, `active` → in-progress,
`blocked` → paused, `completed` → completed, `cancelled` → cancelled; the description links to the file.
Membership is managed only inside these modules; modules people create are never touched.

**Workstreams** are the label group `workstream` with one child label per workstream a task uses:
Infrastructure, Automation SDK, Engineering Platform, Operational Workflows, Observability, Security and Recovery,
Experiments, Home Services. A task names exactly one in `program.workstream`, spelled exactly so
(`make program-board-check` rejects anything else). A task without one is not yet triaged. The reconciliation
creates the group and its children (`workstream/<name>`, parent `workstream`) in its setup step before syncing: the
SDK owns a label of a group only through its parent and never creates one outside its prefixes. A setup write Plane
refuses (states or labels) is reported under `failed` (op `setup:…`) and fails an applied run.

**`stage:` labels are retired**: the state carries the stage. Leftover `stage:` labels are reported
(`stale_labels` in the reconciliation, a note on the board) and never removed by the sync; the lead removes them.

### States

| State | Group | Git derives it when | Set in Plane by |
|---|---|---|---|
| Backlog | backlog | status planned (or in-progress at stage planned) and a dependency open or no workstream yet | people |
| Ready | unstarted | as Backlog, but every `depends_on` completed and a workstream set: assignable | people |
| Blocked / Waiting for Approval | unstarted | status blocked, or `program.blockers` non-empty with no `program.agent` | people, `blocked` event |
| Implementation | started | stage implementation | `assign` event |
| Review | started | stage review | `review` event |
| Waiting for CI | started | stage ci | `ci` event |
| Integration / Operational Verification | started | stage publication, consumer-integration or operational-verification | `integrate` event |
| Done | completed | status completed (stage done) | `done` event, only if Git backs it |
| Cancelled | cancelled | status cancelled | people |

A task is **done-backed** when its status is completed and `harness check` is clean. Contradictory pairs fail
closed: planned admits stage planned; in-progress every stage but done; blocked every stage but planned and done;
completed only done; cancelled every stage but done. An unknown status, stage, priority, workstream, repository
name or milestone, a milestone without a file, a contradictory pair or a value of the wrong type is an error line
naming the task: nothing is sent, exit 1, never a silent default.

The reconciliation ensures the states: Todo is renamed Ready and In Progress is renamed Implementation in place
(their ids, and so every item's state, are kept); the others are created.

### Work-item content

Since TASK-087 a work item is complete without the task file (ADR-022 revision 3). `scripts/plane_content.py`
renders each task into the description, in this order:

1. the summary;
2. **Source**: the task file on Forgejo **at the commit the content was rendered from** (`src/commit/<sha>/…`), the
   current version on main, and the Wiki.js page. The commit is, in this order: `--source-commit` (used as given);
   the commit in the Windmill archive's pax header (`git archive` writes it as `comment`; the archive is main's);
   the checkout's `HEAD` **only when it is on `origin/main` as the checkout knows it** (`git merge-base
   --is-ancestor HEAD origin/main`, no network: fetch before a live apply) and `tasks/`, `milestones/` and `docs/`
   are clean. Otherwise the links point at main, and the run says why (`source_commit.why` in the report and a
   line on stderr): an unpushed commit would give permalinks that answer 404;
3. **Task record**: status, priority, milestone, depends on, decisions, related documents (each linked to Forgejo
   and, where the wiki publishes it, to Wiki.js; an unknown id is named "no document with this id"), tests, the
   tests justification, the verification commands as a code block, the front-matter evidence;
4. the body: every section (goal, context, scope, acceptance criteria, design, verification, tests, evidence,
   completion summary), the H1 and the template's comments, empty sections and placeholder rows left out.

The base URLs are configuration: `content.forgejo` and `content.wiki` in `services/plane/projects.yaml` (https
only). A wiki link is an extra: the content is in Plane, and nothing fails when the wiki is down.

**What survives** (doku-plane 0.3.0 `markdown.to_html`, then Plane 1.5.1's `IssueSerializer`: lxml, then nh3 with
Plane's allow-lists; the contract test runs that pipeline):

| Markdown | In Plane |
|---|---|
| headings, paragraphs, bold, italic, inline code, http(s)/mailto links, quotes, rules | as is |
| fenced code blocks | `<pre><code>`, contents escaped; nothing inside a block or an inline code span is rewritten (a `# comment` line is code, a `<!-- -->` stays, a link stays) |
| one-level lists | as is |
| task lists `- [ ]` / `- [x]`, `1. [ ]` | rewritten to `☐` / `☑` items, numbering kept (the SDK renders no checkbox; Plane's own task list needs `data-type`/`data-checked` attributes the SDK's canonical form drops) |
| nested list items | flattened, marked `↳` |
| tables | one list item per row, `**Header**: value; …` (the SDK renders no table); <code>&#124;</code> and a pipe in inline code stay in their cell |
| a link whose text is an http(s) address other than its target | the target shown after it, in parentheses |
| raw HTML in the text | escaped: shown as text, never markup |

**Length.** A description is capped at `plane_content.MAX_DESCRIPTION_CHARS` (100 000 HTML characters, the
metadata list not counted). The largest task renders to about 20 000 (TASK-019, 2026-12-05;
`tests/plane-sync.py` prints the current maximum). Above the cap, the evidence is cut first (the record's, then a
section named Evidence), then body sections from the end, and a last line names what was cut and links the full
task. A write refused because of its description (the write carried it, and the answer is 413 or names the
description) is reported as **`description_refused`**, apart from the other failures; any other failure, a 400
for another reason included, stays `failed`. doku-plane records each failure for its item and goes on, so the
project's other items are written. The refused (item, content digest) pairs are remembered (`--refused-state`:
`.local/plane-sync/description-refused.json` locally, the script state in Windmill): a new pair exits 1 (the
alert fires); a pair already reported is `description_refused_known`, exit 0, until the content changes, so a
permanent refusal does not hide new failures behind an alert that never clears. A known refusal still blocks the
rest of that item's write: doku-plane sends one PATCH per item, so its state, labels and other fields are not
written either while the description is refused; the summary line counts it ("N description(s) refused (K
known)"), and the item stays listed in the report until the description is shortened or the limit raised.

**Idempotent, and an edit is an edit wherever it is.** The metadata list carries `source: <path> @ <commit>` and
`content: sha256:<body>/<meta>`: two digests of the canonical form doku-plane compares, `body` of everything before
the metadata list and `meta` of the metadata list without the `content` row (`scripts/plane_description.py`).
Before each project's plan (`settle_descriptions`), the description Plane holds is checked against both: a person's
text in the body, inside a metadata row, after the metadata list (where a click at the end of the description
lands), or a second `content` row is an edit. Empty paragraphs (`<p></p>`, `<p><br></p>`: no text, no element that
carries content) are ignored everywhere before comparing and digesting, because Plane's editor may add one on a save
that changes nothing; no other difference of the editor's is assumed away (see the checklist below).

- not edited, same content: the description is rendered at the commit Plane shows, so nothing is written (a new
  commit that changes no task content never rewrites 61 descriptions). That stored commit is checked against
  `origin/main` (`git merge-base --is-ancestor`): on main (exit 0), kept, even when the run's commit is older (a
  checkout behind the commit Windmill stored never rewrites back); known and not on main (exit 1), rendered at the
  run's commit when that one is on main (`source_commit.relinked`), else kept and counted (`dead_links`); any other
  answer (the commit unknown to this checkout), kept and counted (`unknown_commits`), one line per run each;
- not edited, content changed in Git: rendered at the run's commit and written;
- **edited by a person**: under `plane` ownership the **description is held**: the item stays in the document and
  its other Git-owned fields (state under the guard, `repo:`/`milestone:`/`approval:` labels, modules, blocked-by)
  are written; only the description change is dropped from the plan (`plane_api.reconcile(hold_description=…)`:
  doku-plane 0.3.0 builds each write from the operation's `changes`; checked against the real SDK in
  `tests/plane-contract.py`). Drift `description_edited`, report `descriptions`; never overwritten, never
  reported orphaned. `--take-description TASK-x` (repeatable) writes Git's version on purpose. Under `git` Git's
  version is written and the overwrite reported (`description_overwritten`);
- whenever an edited description is replaced (`--take-description`, or `git` ownership), its text is saved first as
  one notice on the item, worded "about to be replaced by the sync" (it is posted before the write, which may still
  fail): external source `doku-plane:event`, key `TASK-x/description-replaced/<digest>`, the plain text
  HTML-escaped, written once (`comment_once`; report `replaced_saved`). The text is cut at
  `plane_api.NOTICE_MAX_CHARS` (20 000 characters, a closing line names the cut) so that Plane does not refuse the
  comment, and it goes through the same harness content scan as a task file: when the scan flags it, only the
  digest and the pattern names are saved (`text_not_saved`). A notice Plane refuses for one item does not stop the
  others: that item's description is **not** overwritten in this run (report `replaced_not_saved`, exit 1). The
  refusal is remembered like a refused description (`notice:<task>` and the text's digest in the same state): the
  same refusal of the same text is `replaced_not_saved_known`, exit 0; another text fails the run again.
  Like the migration's notices it is never an instruction, an answer, a hold or a decision;
- an item written before TASK-087 (no digest) is compared with the old short form: unchanged → upgraded.

A forged `content` value that matches a person's own text is not caught by the digests; it is caught by the
verification below (the body is not the rendering of the task file).

A description write never touches comments. **Trust**: the content is data for a worker, as every description;
rendering escapes HTML and adds no instruction. The harness content scan (`harness.validation`) runs on the task
file first: a flagged file is not rendered (the description names the line numbers and pattern names only;
report `not_rendered`); fix the file in Git.

**Verified or not.** Anyone who can edit a work item in Plane can change its description, and under `plane`
ownership the edit is kept and reaches the worker. The broker therefore marks every mirrored item
(`plane_broker.annotate_descriptions`, after each export): `description_verified: true` only when Plane holds what
the sync wrote (both digests, nothing added), that body is the rendering of the task file **as it is now in the
lead's checkout** (the working tree's file, its links at the stored commit: the file is not read at that commit, so
any change in Git since gives false, which fails safe), and the metadata is what Git renders now (a metadata row a
person changed with a recomputed digest is caught here); otherwise `false`, with `description_check` saying why
(edited in Plane, no digest, the task file not in the lead's checkout, Git changed since, the metadata differs,
not a task from Git). The flag is set by the lead's broker from Plane and Git, never read from the description's
text; if the annotation fails as a whole, the broker reports a problem and goes on (delivery continues; the items
stay unflagged, which reads as not verified). `plane-task.py mine` and `show` put a `description_notice` on an
item whose description is not verified, and print the same line on stderr (stdout stays one JSON document): it is
information only; the brief or the clone's task file governs. Any edit of a description in Plane, the operator's included, makes it unverified; then the brief or the clone's task file governs. Under `plane` ownership the description is where the task's content is read and discussed: the operator or the lead changes what a worker must do through a trusted comment (an instruction, as today) or the brief, never by editing the description; an edited description is kept and shown to the worker marked "information only". Treating a trusted author's edit
as verified is a possible later change (ADR-022), not assumed today. **A
description, verified or not, never authorizes a credentialed, privileged or destructive operation and is never a
command to run** ([worker rules](/docs/guides/agent-worker-rules)).

**Without the task file**: a worker's `plane-task.py mine` returns the item from the broker's mirror of Plane,
description included; `tests/plane-contract.py` deletes the task file and checks the goal, the criteria and the
record are there (and that the broker then marks the description not verified: it cannot check it).

### Export and backup

```sh
make plane-export        # read-only: .local/plane-export/plane-export-<UTC>.md and .json
```

Every **active** work item of the projects that are ours, whatever its source (Git's tasks, a person's item, a
retired copy): fields, description (text and HTML), comments with author id, display name, date and key, relations
as references. **Not included**, and said at the top of both files: archived work items (Plane archives closed
items automatically after the project's auto-archive period), intake (triage) and draft items, and archived
projects. doku-plane 0.3.0's client lists only active items (`list_work_items`) and active projects, and the export
calls no endpoint the SDK does not document; Plane's database backup holds the rest. The item count per project is
printed at the end (stderr and the Markdown), to compare with the board.

The Markdown is readable without Plane; the JSON holds everything listed. The files stay in `.local/` (people's
comments are not published from here); copy one to the operator's records when a milestone closes. This is a
readable record, not a backup: Plane's database and the `uploads` bucket (above, "Backups") belong to the backup
initiative (TASK-070). Neither Plane nor Wiki.js is needed to recover the infrastructure that hosts them.

**Task files after the switch** (ADR-022 revision 3): kept, never deleted. Under `git` ownership they remain the
source of the description. Once Plane is authoritative, a task's file is frozen with the definition and evidence
it had: a description a person edits is held and reported, never re-rendered over, and the file is not maintained
by hand as a duplicate. Evidence Git owns (tests, commits, CI) is still recorded in Git. **"Frozen" and "not
maintained by hand" are policy: no code enforces them** (nothing stops a commit to a task file; `harness check`
and review are the only guards).

### Ownership

`PLANE_OWNERSHIP` (the Make variable, `--ownership`, the schedule's `ownership` argument) selects who owns state
and priority. **`git`** is the default until ADR-022 is accepted: every apply sets state and priority from Git, as
before. **`plane`** applies this field ownership:

| Field | Owner | Rule under `plane` |
|---|---|---|
| title | Git | overwritten from Git; a Plane edit is restored |
| description | Git (rendered task) | written while unchanged in Plane; a person's edit holds the description (the item's other fields are still written) and is reported (`description_edited`), never overwritten ([Work-item content](#work-item-content)) |
| labels `repo:*`, `milestone:*`, `approval:*`, `workstream/*` | Git | set from Git; other labels are never touched. `approval:` is a namespace because doku-plane 0.3.0 owns only prefixes ending in `:` or `/` (not one exact label): a person's other `approval:*` label on a managed item is removed |
| membership in the milestone modules | Git | added and removed only inside those modules |
| blocked-by relations | Git | added; a relation Git no longer has is reported (`stale_relation`), never removed |
| external source and id | Git | identity, never changed |
| priority | Plane | set from Git only when the item is created |
| cycle, dates, human assignees | Plane | never written |
| `agent:*` labels | orchestrator | one per active worker session, set by the events |
| state | shared, guarded | the guard below |
| comments with the event marker | orchestrator | append-only evidence of each event |
| other comments, labels, attachments | Plane | never touched |

The guard: people may set Backlog, Ready, Blocked / Waiting for Approval and Cancelled at any time; these are
planning decisions the orchestrator consumes (only Ready is assignable; Cancelled stops the work and the lead
records the cancellation in Git). The sync still moves a planning state to the one Git derives **while the current
state is the one the sync itself wrote last**: doku-plane records every state it writes under the guard as a
provenance comment (`external_id sync-state:<task>:<n>`, from the key's user) and checks the state activities, so a
state a person set since (or one the sync never wrote) is kept and reported as `people_state` drift. Items created
or last moved under `git` ownership carry no provenance: after the switch, each one's planning state counts as a
person's until the sync writes it once (an unbacked-Done revert, a state outside the table, or the lead resetting
it). Implementation, Review, Waiting for CI and Integration are set by events; a
person who sets one is reported as drift, not reverted (a person may be doing the work). **A Done that Git does
not back is reverted** to the state Git derives, with a comment: the only state the sync overwrites against a
person. Under `plane` a reconciliation refuses to run while `harness check` is not clean, since every Done would
then look unbacked; under `git` it runs.

Every state or priority write is **compare-and-set**: the writer reads the item, checks that the field still holds
the value it expects and that `updated_at` has not moved, writes, and reads back. On a mismatch nothing is written
and a `conflict` is reported with both values.

A task's `status` admits these `program.stage` values (any other pair is an error, nothing is written):

| `status` | admitted `program.stage` | why |
|---|---|---|
| planned | planned | not started, so no stage past planned |
| in-progress | every stage but done | planned = assigned, program work not started yet |
| blocked | every stage but done | blocked before work started (waiting for an approval or a decision) or after it stopped |
| completed | done | |
| cancelled | every stage but done | stopped short of delivery |

**No loops**: the events and the reconciliation never react to each other's writes. The reconciliation writes only
Git-owned fields and the Done revert, the events write only the state and `agent:` labels of one item under
compare-and-set, and nothing writes back to Git.

### Reconciliation

```sh
make plane-sync-check                        # offline: plane-sync, plane-orchestration, plane-broker (fake SDK)
make plane-contract-check                    # the adapter and broker against the pinned release and its fake Plane
make plane-sync-items                        # offline: write .local/plane-sync/preview.json, print counts
make plane-sync-plan                         # read-only: operations, drift, conflicts, stale labels (JSON)
make plane-sync-apply PLANE_SYNC_APPROVED=yes
make plane-sync-plan PLANE_OWNERSHIP=plane   # what the switch would change
```

It creates missing items and modules, restores Git-owned fields, adds missing relations and module membership,
reverts an unbacked Done under the guard, reports drift (`stale_relation`, `people_state`, `event_state`, `unbacked_done`,
`orphaned`) and conflicts. Under `PLANE_OWNERSHIP=plane` (the schedule's) it leaves what Plane owns as people set
it: planning states (unless the sync itself wrote the current one), priority after creation, and labels and modules
outside its namespaces; under `git` (the local default until the switch) it sets state and priority from Git on
every apply. Items people file in Plane (no external id of this source) are never touched. A second run has nothing to do. The result also
goes to `.local/plane-sync/report.json`. A write Plane refused (`failed`, the SDK's name) or one not made because the
item changed between the plan's read and the write (`conflicts` found while applying) fails the run with exit 1, so
the scheduled job fails (a failed Windmill job, which reaches Discord as described in Failure visibility); the
next run retries from a fresh read.

Both live targets run through `doku-secrets run /plane`: `PLANE_API_KEY` is in the process environment only, never
on a command line or in the output. `PLANE_URL` (`https://plane.doku-lab.net`), `PLANE_WORKSPACE` (`homelab-iac`),
`PLANE_PROJECT` (`HOMEL`) and `PLANE_OWNERSHIP` (`git`) change only by a command-line override, never by a value
exported in the shell, and are checked before use. Runs hold the lock `.local/plane-sync.lock`, the one lock of every local Plane writer
(`scripts/plane_lock.py`: the reconciliation, `plane-task.py` events, replay and promotion, and the broker): a
reconciliation waits `PLANE_SYNC_LOCK_WAIT` seconds (default 300) and then fails, an event then is queued, the
broker never waits (exit 5). **Windmill and the local writers are not serialised by a lock** (Windmill runs on
another host and cannot see the file): only by the SDK's compare-and-set (an item changed between a run's read and
its write is not written and is reported as a conflict), by the scheduled job's own `concurrent_limit: 1`, and by
the schedule check below. A local apply (`make plane-sync-apply`, or `scripts/plane-sync.py reconcile --apply` run
directly) runs only when Windmill's API (`GET /api/w/homelab/schedules/get/f/plane/reconcile_every_15min` with
`WINDMILL_TOKEN`; the Make target runs through `doku-secrets run /plane /windmill`) **finds the schedule, it matches**
(its path and the script `f/plane/reconcile`) **and it is disabled**, or with the explicit override
`PLANE_SYNC_LOCAL=1`, which the output names. Everything else refuses (fails closed): no token, an error, no answer,
an enabled schedule, another script, and a 404 (the schedule may live under another path or workspace). The
committed file is not consulted. The plan stays allowed; the scheduled job itself (`PLANE_SYNC_RUNNER=windmill`) is
not checked; events and the broker do not check the schedule.

The offline tests run against a fake SDK (`tests/fixtures/fake-doku-plane`); `tests/plane-contract.py` checks the
adapter (`scripts/plane_api.py`, `plane-task.py`'s transitions and `scripts/plane_broker.py`) against the pinned
doku-plane release and the SDK's own HTTP fake of Plane CE v1.5.1 on a loopback port: result names, the guard, setup,
`failed` classification, exclusive assignment, release, provenance, promotion, and the worker broker (relay, item
binding, budgets, aborted runs, delivery and trust, ack, the root check, the ledger, lock and modes).
`make plane-contract-check` (also a CI step) installs the release from `requirements-doku.txt` with
`--require-hashes` into `.local/plane-contract/venv` and reads the fake from the pinned sdist, used only when its
hash is pinned (`scripts/doku-pin.py`: the sdist is read, never built); its PyPI dependencies are hash-pinned in
`tests/requirements-plane-contract.txt`; `DOKU_PLANE_DIST=<dir>` installs doku-plane from the release files. The adapter needs doku-plane **0.3.0** or newer and imports it with `scripts/` off the path (a
module there is named like the standard library's module the SDK's broker imports).

### Scheduled reconciliation (Windmill)

`windmill/f/plane/reconcile.py` runs `plane-sync.py reconcile` every 15 minutes
(`reconcile_every_15min.schedule.yaml`: cron `0 */15 * * * *` UTC, arguments `dry_run: false`, `ownership: plane`).
Each run downloads the public repository's `main` archive (read-only), installs the hash-pinned `doku-plane` from
that archive's `requirements-doku.txt` (DokuLab index only, `--require-hashes`) and the vendored harness, and
reconciles. One run at a time (`concurrent_limit: 1`, no schedule overlap). Retries are bounded: the SDK retries
each call (at most 3 attempts on 429 and 5xx), the schedule retries a failed run twice, 120 s apart. Any error
fails the job, which Windmill lists as failed; the counts, drift and conflicts are the job's result and one
`plane_reconcile` log line.

Credentials: the workspace variable `f/plane/api_key`, written by
`scripts/secrets.py run /windmill /netbox /plane -- make windmill-bootstrap WINDMILL_BOOTSTRAP_APPROVED=yes` from
Phase path **`/plane`, key `PLANE_API_KEY`** (the key the Make targets use). `make windmill-push` publishes the
script and the schedule; the schedule's `enabled` follows its file on every push.

The schedule is **committed disabled**. To activate it after the live tests: `enabled: true` in the file, commit,
`make windmill-push`; from then on local applies refuse (the live check) unless `PLANE_SYNC_LOCAL=1`. The
schedule runs under `ownership: plane`, ADR-022's target: enable it only once the switch is decided. The reconciliation is a
Windmill job, not a service: no route, card or backup of its own; its health is the job history.

### Board

`make plane-board` (through `doku-secrets run /plane`) first runs the broker (`--no-broker` skips it; a broker run
already holding the lock is a note), then reads the program items in every configured project (an item awaiting migration where it still is;
two copies of one task are a note) and prints:

- **Ready**: the assignable items in assignment order (priority urgent > high > medium > low > none, then the
  active cycle, then the task id), without an `agent:` label and without an open dependency in Git (such an item
  is `ready_with_open_dependency` drift, never offered);
- **In flight**: items in an event state or with an `agent:` label, each agent with its session status from
  `scripts/agent-worker.sh list`;
- **Worker reports ready**: items carrying `worker:ready` (a worker's `ready-for-review`); the lead verifies and
  then sends `review`, which moves the item and clears the mark;
- **Unblocked**: Blocked items with an answer after they were blocked: a comment by a trusted author (pinned user
  id) that is a person's comment (no external source or id) or a lead `message` (external source
  `doku-plane:event`, external id `<task>/message/<hex>`), posted after the item's newest state activity into
  Blocked, or after its creation when it was created in Blocked and has no such activity. The lead's other event
  comments (`blocked`, `ci`, `integrate`, `assign`…) never count, nor relayed worker text: the SDK posts it with the
  same source and the external id `relay:<worker>:<request id>`, excluded by name; the request id is the worker's
  choice, but the SDK allows no `/` in it and adds the prefix, so it never forms a message key; read from Plane, never from the spool. Under `git` ownership (`--ownership git`;
  the default is the committed schedule's, `plane`) an item Git no longer blocks is listed too; under `plane`
  ownership Git's state does not count. The lead resumes or reassigns;
- **Drift** (exit 3): an item in Implementation without a busy session; an `agent:` label whose session is gone
  (neither busy, waiting nor idle); a busy session without an item; a Done Git does not back; a Ready item with an
  open dependency; a change of priority, cycle or planning state since the last snapshot
  (`.local/plane-sync/board.json`, replaced on every run). `plane-task.py` records its own changes in the snapshot,
  so only changes made elsewhere are reported; a Done reverted by the reconciliation also shows once;
- **Notes** (not drift): leftover `stage:` labels, events waiting in the queue.

Exit codes: 0 clean, 1 Plane or the sessions cannot be read, 3 drift. Options: `--json`, `--sessions FILE`,
`--no-snapshot`, `--no-broker`.

### Events

`scripts/plane-task.py <event> TASK-x …`, run by the lead only; `--secrets "<doku-secrets command>"` fetches the
key from `/plane` when it is not in the environment.

| Event | Expected state | Result |
|---|---|---|
| `assign --agent S [--repo R] [--branch B]` | Ready, Blocked, and no `agent:` label | Implementation, `agent:S` added, comment; an item that already carries any `agent:` label is a conflict (SDK `exclusive_label_prefix`) |
| `review --agent S` | Implementation, Waiting for CI | Review; `worker:ready` removed |
| `ci --pr REF --sha SHA` | Implementation, Review | Waiting for CI, comment |
| `integrate --evidence TEXT` | Review, Waiting for CI | Integration / Operational Verification |
| `blocked --reason TEXT [--waiting-on X] [--agent S]` | any but Done, Cancelled | Blocked / Waiting for Approval; the agent label (every `agent:` label without `--agent`) removed, the slot is free |
| `release --agent S` | any | `agent:S` (and `worker:ready`) removed. The state moves only from an event state to the planning state Git derives (Backlog, Ready or Blocked), guarded by the event state read; Done, Cancelled and a planning state stay, Done is never a target, and if the state moved meanwhile only the label goes |
| `done` | any but Cancelled | Done with an evidence comment; refused (exit 3) unless the Git task is completed and `harness check` is clean |
| `message --text TEXT` | any | a lead message on the item, delivered to its worker as an instruction (its event key `<task>/message/…` marks it; the only event that is one) |
| `replay` | | sends the queued events |

Every event is a compare-and-set transition with an **event key** (new per invocation, or `--event-key`); a queued
event keeps its key, so a replay applies it once. An event that finds the item already where it would put it is
`unchanged`. A conflict (exit 4) writes nothing, so two agents are never assigned one item. `--dry-run` checks and
writes nothing, not even the queue or `rejected.jsonl` (a dry-run replay only reports). doku-plane does not raise for Plane's errors: after its bounded retries it answers `failed` with the
HTTP status. No answer, 429 or 5xx is queued like an outage (and stays queued on replay, never rejected); any other
status (a 4xx: Plane refused the request) is a refusal (exit 3), never queued, and moved to `rejected.jsonl` when
met on replay.
Every event that is not a dry run is followed by a broker run (where the spool area exists); a broker failure never
fails the event. Exit codes: 0 applied, unchanged or queued; 1 Plane refused; 2 usage; 3 refused; 4 conflict;
5 another broker run holds the lock (broker, refresh).

`scripts/agent-worker.sh start <slug> <brief> --task TASK-x` sends `assign` (agent = slug, branch = the clone's
branch); `stop|remove <slug> --task TASK-x` sends `release`. Without `--task` nothing changes.

### Worker operations (the broker)

Plane CE has no permission finer than a project role, and API tokens are per user, so **no Plane token reaches a
worker**. Every worker runs as the one Unix account `claude-worker`. Workers read a mirror and append requests to an
outbox; the **broker** of doku-plane (`process_outbox`, `deliver_messages`, `export_mirror`), run by the lead's
account through `scripts/plane_broker.py`, is the only writer on their behalf. homelab-iac supplies the policy, the
trusted authors and the places; the validation, framing, idempotence and trust rule are the SDK's (its README,
"Workers and the broker").

| Path | Owner, mode | Content |
|---|---|---|
| `/srv/plane-relay/` | root, 0755 (the `agent_worker` role) | the relay root, outside the work area: no worker can rename or replace anything in it. `lead-uid` (root's, 0644) records the lead's uid, against which readers check the chain below |
| `/srv/plane-relay/spool/` | the lead, group agent-work, 2750 (the role) | the spool root: workers traverse it, never create, rename or replace in it. The broker refuses a root that is not the lead's or that group or others can write |
| `/srv/plane-relay/spool/<slug>/` | the lead, group agent-work, 2770 (`agent-worker.sh prepare`; the broker keeps it 2770) | `outbox.jsonl` (the worker appends requests); copies the broker publishes, 0640 in the group: `inbox.jsonl` (pending messages), `rejected.jsonl` (the latest refusals), `status.json` (outbox position, totals). Only the outbox is read. `remove` keeps it |
| `/srv/plane-relay/mirror/` | the lead, group agent-work, 2750 (the role) | `index.json` (projects, each worker's assignment key), `projects/<ID>.json` (open items with state, priority, labels, relations), `items/<KEY>.json` (each assigned item with its description), `comments/<KEY>.json` (comments on the assigned items and their related items), all from the SDK; `pending.json` (homelab-iac, from the ledger: per worker, the pending message ids with their comment ids and versions). Regenerated each run, directories 2750, files 0640 |
| `.local/plane-sync/broker/` | the lead, 0700 | the **ledger**: handled lines (a request runs once, whatever happens to the spool), relayed and rejected records, outbox positions and attempts, the delivery state; the broker's lock `broker.lock`. `.local/plane-sync/broker-policy.json` (0600) is the last policy |
| `<clone>/.plane/slug` | written by `prepare`, git-ignored | the slug the worker commands use |

Worker commands (offline, no key: `plane-task.py` removes `PLANE_API_KEY` from their environment and delegates to
`doku-plane worker --worker S --spool /srv/plane-relay/spool --mirror /srv/plane-relay/mirror`):
`mine`, `backlog [--project P]`, `show ITEM`, `comments ITEM`, `inbox`, and `report <op> …` (the SDK's `<op> …`).
The rules workers receive: [worker rules](/docs/guides/agent-worker-rules).

Requests are `doku-plane-request/1` lines (`request_id`, `worker`, `session`, `op`, `item`, `fields`); the worker CLI
stamps `item` with the assignment's key from the mirror, and every operation but `ack` needs it:

| op | Fields | Effect |
|---|---|---|
| `progress`, `evidence` | `text`; evidence: `commit`, `command`, `result` (+ `text`) | a framed comment |
| `clarify`, `review-request` | `question` / `text` (+ `reference`) | a framed comment |
| `ready-for-review` | (`text`) | comment + label `worker:ready` (the policy's transition); **the state stays** until the lead verifies and sends `review` |
| `blocker` | `reason`, `decision` | Blocked / Waiting for Approval and `worker:ready` removed (from an event state; otherwise only the comment, with the reason) |
| `create` | `project` (a worker project), `title`, `context`, `acceptance` (+ suggested `priority`) | an item in Backlog with label `proposed`, `relates_to` the assignment; the priority is only written into the description |
| `propose-dependency` | `blocked_by`, `reason` | a comment and the label `proposed-dep`; the relation is created only when the lead accepts |
| `ack` | `message_id` (from the inbox) | the message leaves the inbox; `plane-task.py report ack X` refuses (exit 3) an X the mirror's `pending.json` does not list for the worker |

The **policy** (`doku-plane-policy/1`, built each run) has one worker per slug with a session in
`agent-worker.sh list`; its assignment is the one open task whose `program.agent` is the slug, by external id in
the task's project (a slug named by two open tasks gets none: it may only `ack`). Workers may file into the
`worker_projects` of `services/plane/projects.yaml`; the mirror covers those and the program project. **Budgets per
worker and run**: 20 new lines (`run_requests`), 4 MiB read (`run_bytes`), 60 Plane requests (`run_calls`), 20
rejections (`run_rejections`); the rest waits for the next run, in order. A request is rejected, with the reason
in the ledger and the worker's `rejected.jsonl`, when it is invalid, names another worker or item, or Plane refuses
it deterministically (a 4xx on the item). Plane unavailable (no answer, 408, 429, 5xx): the line waits. A 401, 403 or
a 404 off the item (the key, the workspace, the project) **aborts** the run: nothing is rejected or recorded, the
broker exits 1, and the lines wait until the deployment is fixed. Relayed text is quoted in a fixed frame with
`doku-plane:` markers defanged, so it cannot imitate the lead's messages.

**Isolation, honestly.** All workers share one uid, so a worker can write into another worker's directory and
append requests in its name, **an `ack` included: a co-worker can acknowledge, and so remove from the inbox, a
message delivered to another worker**. Deleting or rewriting spool files can neither replay a request nor drop a
message (the ledger decides), but a forged ack can. The broker checks each request against the directory's worker,
its assignment and operations, and records worker and session: attribution and policy, **not** per-agent credential
isolation. A uid per worker would close it; until then the lead does not rely on a message having been read
because it was acknowledged, and repeats an instruction that matters in the brief or with `agent-worker.sh send`.
Identity is policy, not enforcement: under the shared uid a worker can claim another slug (it can edit `.plane/slug`
in its clone) and read that worker's instructions. **What the mirror protects, and what it does not**: it protects
the channel, against forged or replayed inbox lines, re-paired message ids and a substituted relay (the relay's
place and owner are constants in `scripts/plane_broker.py` and `agent-worker.sh`, never read from the environment).
It does **not** protect a worker against a co-worker that edits its clone, its home or its environment: they share
one uid, the clones are group-writable (`g+rwX`) and `~/.local`, `~/.bashrc` and the Claude settings are shared, so
a co-worker can change the code a worker runs, including `plane-task.py` itself. Only a uid per worker closes that.

**Deployment** (the SDK's requirements): the relay root `/srv/plane-relay` is root's (0755) and **must stay
root-owned and closed**: the SDK writes the mirror and the spool's copies by path, which no worker can race only
while every parent is closed to them. The spool root and the mirror are the lead's and closed to the workers for
writing; the worker directories are 2770 in the work group; the ledger and the lock are outside the spool, in the
lead's `.local/`. The `agent_worker` role creates all of it (and records `lead-uid`); `prepare` refuses any other
layout before it clones, and creates nothing but the worker's directory. The broker never follows a link in the
spool and refuses a worker directory on another filesystem. Nothing of the relay lives under `/srv/agent-work` (the
workers' area, 2770 without a sticky bit, where a worker could rename and replace a directory): the role **removes**
the former `/srv/agent-work/.plane-spool` and `.plane-mirror` (`state: absent`) without migrating them; outboxes left
there are not relayed. **Rollout**: before applying the role, run `make plane-broker` once with the code from before this
change (main before the merge, whose spool is still under `/srv/agent-work`) so outboxes waiting there are relayed; what a worker appends after that run is
lost with the old directory, so do it while no worker is reporting. Where the relay does not exist a broker run fails
(exit 1, "apply the agent_worker role"; counted in the status file and the pushed series; a dry run only reports),
`make plane-board` skips its broker run and events skip theirs; a relay that exists but is not as the role made it
fails the run too.

**Runs**: `make plane-board`, every event, and the systemd **user** timer of the lead's account
(`services/plane/broker/`, every two minutes, `RuntimeMaxSec=10min` as the backstop for a hung filesystem call or a
slow Plane; `make plane-broker-install` installs it, `systemctl --user disable --now plane-broker.timer` removes it
from service). Each run takes the writer lock `.local/plane-sync.lock` without waiting (exit 5 while another writer
holds it, a success for the timer), then the SDK's lock in the ledger. A dry run (`plane-task.py --dry-run broker`)
reports the policy and writes nothing. `plane-task.py refresh <slug>` is a run that fails (exit 3) when the slug has
no assignment. Before writing, and again right before the export, the broker checks the relay root (root's, not a
link, closed; `lead-uid` naming the lead) and opens the mirror root without following a link, refusing it (a
failure, exit 1) unless it is the lead's and not writable by group or others; `prepare` checks the same.

**Failure visibility and alerting.** Every failure is a non-zero exit, never a quiet "Plane unavailable": no key (the
secret store failed), a refused root, a local error (OSError), Plane refusing, an aborted run, and Plane unreachable
for 5 runs in a row (`PLANE_BROKER_UNREACHABLE_RUNS`; fewer runs only wait). Each run writes
`.local/plane-sync/broker-status.json` (0600: last run, last success, consecutive unreachable runs, last error, last
exit code, failures in a row); `make plane-board` reports `broker_stale` drift (exit 3) when no run succeeded for 15
minutes (`PLANE_BROKER_STALE_SECONDS`), whenever a status file exists. A bad value of either setting is a failure
with its name (exit 1), not a traceback. The failed user unit shows in `systemctl --user --failed` and its journal.

The **alert route** is the platform's: vmalert on `infra-observability-01` → Alertmanager → the operator's Discord
channel (`DISCORD_ALERT_WEBHOOK`, written to Alertmanager only). mgmt-control-01 runs no Alloy agent, and none is
needed: the observability VM's firewall admits the workstation and the k3s servers, so both jobs push their status
after each run to VictoriaMetrics' import API (`http://192.168.0.55:8428/api/v1/import/prometheus`, Prometheus text
format) as `homelab_job_last_run_timestamp_seconds`, `homelab_job_last_success_timestamp_seconds`,
`homelab_job_last_exit_code` and `homelab_job_consecutive_failures`:

| Job (`job` label) | Who pushes | Failures in a row kept in |
|---|---|---|
| `plane-broker` (`instance="mgmt-control-01"`) | `plane-task.py broker`, every timer or `make plane-broker` run; not a dry run, not a run that waited for the lock (exit 5); `PLANE_BROKER_METRICS_URL=off` disables it | the status file |
| `netbox-autosync` (`instance="mgmt-control-01"`) | `scripts/job-success-metric.py`, the unit's `ExecStartPost=-` after a successful run only: the last success, nothing else (Stale only) | — |
| `plane-reconcile` (`instance="windmill"`) | `f/plane/reconcile`, scheduled runs only (`WM_SCHEDULE_PATH`); manual runs push nothing | the script's Windmill state (`wmill.get_state`) |

vmalert's group `automation` (`services/observability/alerts.yml`) fires **AutomationJobFailing** when a job failed
3 runs in a row and **AutomationJobStale** when it has not succeeded for 30 minutes (including a job that stopped
running: `last_over_time` over a week keeps its last success in view). A failed push is a warning in the job's
output and never changes its outcome. Windmill's own schedule error handler (`on_failure`) is an Enterprise
Edition feature and this Windmill is the Community Edition: the script reports itself, and needs no webhook. A
retried Windmill run counts each attempt (the schedule retries twice), so one failing tick can reach 3. Limits: the
import API takes no credential, so anything that reaches it (a worker on the workstation, a pod on the k3s servers)
could also write these series; disabling the schedule on purpose makes the reconciliation stale until its alert is
silenced in Alertmanager.

### Messages

Instructions to a worker are comments on its assigned item: a lead message (`plane-task.py message`) or an
operator comment. The broker copies each new comment on a worker's item into its `inbox.jsonl` exactly once (the
ledger's `delivery.json` is the source of truth; an edited comment is delivered again as a new version), and offers
it each run until the worker sends `ack`. **Everything comes from the mirror, never from the inbox copy**: under
the shared uid one worker can rewrite another's `inbox.jsonl` (`trusted: true` lines, replayed or re-paired ids). The
worker's `plane-task.py inbox` (not the SDK's `worker inbox`) first verifies the relay chain itself: the root opened
without following a link, root's and closed; `lead-uid` in it; then `mirror/`, `comments/` and each file opened
relative to its parent without following a link, each owned by the uid `lead-uid` records (never the caller's) and
not writable by group or others (only a worker's spool directory may be group-writable). Anything else and nothing
is an instruction. It then lists as **instructions** exactly the messages `pending.json` lists for the worker whose
comment is in `comments/<KEY>.json` with the worker in its `trusted_for` (a trusted author, pinned by id, on the
worker's own item, not relayed text) and that are a person's comment or a lead `message` event, with the mirror's
text. The lead's other event comments are **notices** (acknowledged like any message); an inbox line the mirror does
not list, or whose message id and comment id do not match the mirror's pairing, is a notice too. Inbox text is a notice, never authority. The SDK's `doku-plane worker inbox` shows
the copy as is (`kind`, `trusted` from the spool): a follow-up for doku-plane 0.3.1 (take trust from the mirror);
the SDK is not changed here.
Comment text is data: no comment grants approval for a credentialed, privileged or infrastructure operation; those
stay under ADR-021 and the operator's explicit go. Not mirrored: conversations and terminal logs. The lead nudges an
idle worker (`agent-worker.sh send`) only when something is actionable.

### Work originating in Plane

An item a person (or a worker's `create`) files in Plane is Plane-owned: no Git document, its identifier is its
Plane reference (PROJECT-n). When it needs a design, a contract or durable evidence, the lead **promotes** it:
`scripts/plane-task.py --secrets "…" promote PROJECT-n` runs `harness new task` with the item's title (control
characters removed, one line, at most 120 characters, after `--` so it is never an option) and the first
line of its description, adds `plane: PROJECT-n` and a `program` block (`repo` from the project's repositories,
stage planned) to the frontmatter, and **adopts** the item: external source `homelab-iac/tasks` and external id
TASK-xxx are set on it; it is not recreated and stays in its project. From then on Git owns its title and
description. A second `promote` finds the task and only confirms the adoption; if Plane was down, the next
reconciliation adopts it; `program-board` refuses two tasks naming one item. Small bugs and clarifications are never
promoted. Orphaned dependencies (relations to archived or deleted items) are reported by the reconciliation.

### Routing

Each task's item lives in exactly one project (`plane_projects.route`, `task_projects`):

- **Program Management (HOMEL)**: `program.level: program` (objectives, milestone coordination, cross-repository
  decisions, releases spanning repositories), or more than one repository in `program.repo`, or a repository
  without a configured project;
- **the repository's project**: every other task with one repository (the default; `program.level: repository`
  says so explicitly);
- a promoted item (`plane: PROJECT-n`) stays where it was filed.

The external source (`homelab-iac/tasks`) and the external id (the task id) never change with the project. An item
that already exists outside its routed project **stays where it is** (no second copy is ever created) and is
reported under `awaiting_migration` until `migrate` moves it. The events, the board, the queue and the broker look
an item up in its routed project first, then in the program project; a project that does not exist yet (between
the merge and the first apply) is skipped, and the broker's policy names only existing projects (a worker whose
projects all are missing may file nothing, with the reason).

A **retired copy** (external source `homelab-iac/tasks:moved`) in the project where an item would be created stops
the creation: the task is reported under `retired_here` (exit 1) and only `migrate` may bring it back (it reactivates
that copy). **Finished items** (Done, Cancelled) are never moved: they stay where they were finished
(`kept_completed`), so completed work is never shown as Cancelled.

`routing: program` in `projects.yaml` routes every task to the program project (the rollback, see "Migration");
`routing: repository` is the default.

**A milestone that spans projects** is one module per project with the same name (`M019 First operational
workflow`): the program project's module holds the program-level items, each repository project's module holds that
repository's. Every item also carries the label `milestone:Mxxx`, so a workspace view filtered by that label (or
the roadmap page) shows the whole milestone across projects; the milestone's own state lives in Git
(`milestones/`).

### Migration

Plane has no supported way to move a work item between projects (the v1 serializer has `project` read-only). The
items created in HOMEL before the routing are moved by copy, then retirement:

```bash
make plane-migrate-plan                                  # read-only: moves, held, kept_completed (JSON, .local/plane-sync/migrate.json)
make plane-migrate-apply PLANE_MIGRATE_APPROVED=yes      # writes; then commit services/plane/migration.yaml
```

**Before the apply.** The apply asks Windmill **once, at its start**: the schedule `f/plane/reconcile_every_15min`
disabled or absent (404: not deployed yet) and no queued or running job of `f/plane/reconcile`
(`GET /api/w/homelab/jobs/queue/list?script_path_exact=f/plane/reconcile`). It refuses otherwise, when Windmill
cannot be asked (no token, unreachable, an answer that is not a list), and as the scheduled job itself. There is no
override: `PLANE_SYNC_LOCAL=1` does not apply, and the Make target always provides the Windmill token. A job started
by hand while the migration runs is not seen, so the schedule stays disabled and nobody runs the reconciliation in
Windmill until the apply has finished. Local writers are serialised by the writer lock `.local/plane-sync.lock`
(plane_lock), held for the whole migration.

**Checklist, in order:**

1. `make plane-sync-plan`, then create the repository projects (`make plane-sync-apply …`);
2. a **second** `make plane-sync-plan`: it must show each new project as ours (no `conflict`, no
   `waiting_for_project`). Ownership relies on the project's `created_by` being the automation account, which is
   not yet verified live; if a project shows as a conflict, stop and list it under `adopt` after checking it;
3. disable the schedule `f/plane/reconcile_every_15min` and show the Windmill queue with the token the apply will
   use (`GET /api/w/homelab/jobs/queue/list?script_path_exact=f/plane/reconcile`): an empty list, so that a
   queued manual run, which the schedule check alone does not show, is seen before the migration;
4. `make plane-migrate-plan`, read `moved`, `held` and `kept_completed`, then the apply; commit
   `services/plane/migration.yaml`; re-enable the schedule.

**Live checks before `PLANE_OWNERSHIP=plane`** (and before `description_overwritten` reports are trusted):

- **the editor round trip**: open a test item's description in Plane's editor, save without changing anything,
  then `make plane-sync-plan`: the item must not read as edited (no `description_edited` or
  `description_overwritten`). Empty paragraphs are already ignored; any other difference the editor introduces
  (list items re-wrapped, attributes) would make every opened item read as edited and must be handled first.
  Expected, not an edit: after a save that adds an empty paragraph, the next sync rewrites that description once
  without it (doku-plane compares the whole description), one write with a `restored: description` drift entry
  under the guard, then nothing;
- **a refused description**: whether a proxy's 413 reaches doku-plane as an error with a status (so that it is
  reported as `description_refused`, not `failed`).

**Held, never moved:** an item with an `agent:` label (an assignment in flight: release it first) and an item with a
lead message the broker has not delivered or a worker has not acknowledged (`--ledger`, default
`.local/plane-sync/broker`). A lead message on an item that was never assigned is never delivered (no worker reads
it), so it holds the item until `--allow-undelivered TASK-x` (after checking; send the message again on the new item
if it still matters). The migration's own comments never hold an item. Finished items stay where they are.

For each item that moves, `scripts/plane-sync.py migrate --apply`:

1. **re-enters** a retired copy when the target project holds one (the task was there before): it is reactivated,
   never a third item, and its labels and assignees are set to exactly the leaving copy's (the sync's own labels,
   plus the leaving copy's others): its old ones never come back;
2. creates the item in the target project through the normal reconciliation (Git's fields, module, labels);
3. copies what is Plane's: labels outside the sync's prefixes, assignees, and under `plane` ownership the planning
   state and priority people set; **verifies** the new item read back from Plane (title, state, priority, labels,
   assignees, modules, the description's link to the task file; exact labels and assignees on a re-entry) before
   touching the old one: a mismatch stops that item (`failed: verification: …`), the old copy untouched;
4. **appends** a move `{from, from_id, to, to_id, at, retired, relations_copied, relations_left_on_old,
   relations_pointing_to_old, comments_kept_on_old, history_notice}` to the task's list in
   **`services/plane/migration.yaml`** (format `homelab-iac-plane-migration/1`, committed): append-only, every move a
   task ever made. A task's live item is the target of its last retired move (`id_map`), also after a round trip;
5. **relations**: every relation of the old copy, in both directions (blocked by, blocking, relates to, duplicate,
   start/finish), is recreated on the new copy, the related item mapped to its live copy when it moved too. A
   relation Plane refuses stops that item: the move is recorded with `retired: false` and the relation under
   `relations_left_on_old`, the old copy stays live, and a rerun copies it; `--allow-relation-loss TASK-x` retires it
   all the same, the lost relations listed. Plane v1.5.1's public API cannot remove a relation, so the live items
   whose relations still name the old copy are listed under **`relations_pointing_to_old`** (report and mapping):
   the lead removes those relations in the UI (the new copy has its own);
6. **block evidence**: a Blocked item a trusted author had answered gets a carried answer on the new copy (external
   id `TASK-x/answer-carried`), so the board still shows it unblocked;
7. **comments stay on the old item**, which is kept, linked, and **never deleted or archived** (archiving would
   take its comments and history out of view). They are not copied as comments: the broker delivers every comment
   of an item to the worker assigned to it, and a copy by the automation account, a trusted author, would turn a
   person's or a worker's text into trusted instructions. Instead the new item gets **one history notice**
   (`TASK-x/history/<digest>`): the old item's comments quoted as plain text, HTML-escaped, each attributed by user
   id and date (and marked as relayed worker text or an event where it was one), written once. A comment added to
   the old copy between an interrupted run and its resumption changes the digest, so the resumed run posts a second
   history notice with it included; nothing is lost, the first one stays;
8. links both ways: `Moved to IAC-n` on the old item (`TASK-x/moved-to/IAC-n`) and `Moved from HOMEL-n` on the new
   one (`TASK-x/moved-from/HOMEL-n`), with the comment count. Activity history and the sequence number stay with the
   old item; a reference to `HOMEL-n` still resolves;
9. **retires** the old item: external source `homelab-iac/tasks:moved` (the sync no longer sees it), state
   Cancelled. Then `retired: true` in the mapping.

Every comment the migration writes (moved-to, moved-from, answer-carried, history) is a lead event notice: external
source `doku-plane:event` with a key that is never a `message` (`plane_api.NOTICE_KEY`). `plane_broker.is_instruction`
reads it as a notice for the assigned worker, `plane_api.is_answer` counts only the carried answer, `hold_reason`
ignores them, and the cycle's decisions skip them (`tests/plane-orchestration.py`).

Idempotent and resumable after a failure at any step: a failed create, verification or relation copy leaves the old
copy as it was; a move recorded `retired: false` is read back from `from_id` on the next run (`retirements`: recorded
now, resumes, or an old copy that is no longer readable, deleted in Plane: reported, the run goes on); a rerun with
nothing to do writes nothing. Exit 1 when anything failed or was held back by a conflict.

### Rollback

Never revert the repository below the migration: an older `plane-sync.py` does not know retired copies and would
create a second item next to each. To undo the routing, set `routing: program` in `services/plane/projects.yaml`
(every task routes to HOMEL), run `make plane-sync-plan` (the moved items appear under `awaiting_migration`), then
`make plane-migrate-plan` and `-apply`: each task's retired HOMEL copy is reactivated with the leaving copy's labels
and assignees, the repository copy retired, and the mapping gains a second move per task. The scheduled
reconciliation stays disabled until that is done.

### Views

`services/plane/views.yaml` declares ten scheduling views (active assignments, dependency-ready, unassigned
backlog, review queue, waiting for CI and publication, blocked, operator decisions and approvals, P0
infrastructure, operational verification, recently completed). One file, three uses:

- **the supported path, read-only over the public API**: `make plane-queue VIEW=<key> [PROJECT=IAC]`
  (`plane-task.py queue <view>`) evaluates the view over every project's live board, exactly, including what a
  saved view cannot express (every dependency completed, updated in the last n days); the cycle uses the same views;
- **by hand**: `make plane-views-checklist` prints each view's name, description, filters and order, to create it
  in the UI (Views → New view; workspace views for the cross-project ones);
- **optional saved views** (`make plane-views-plan`, `make plane-views-apply PLANE_VIEWS_APPROVED=yes`): see
  "Optional web session".

A label prefix (`agent:`) expands to the labels that exist when the saved view is written; a saved view does not
follow new `agent:` labels until the next apply. The queue is always exact.

### Pages

`make plane-pages` generates the pages offline and deterministically (`scripts/plane-pages.py`) into
`.local/plane-pages/<PROJECT>/<key>.md` (to paste) and `.html` (to publish), with `index.json`:

- Program Management: handbook (the operating model and how Plane is used), roadmap (with the milestone table) and
  a portal page (links to the architecture, catalog, operations, recovery and decision documents on Wiki.js and
  Forgejo). Plane pages stay light (TASK-087): planning context and links, never a copy of the knowledge base;
  sections quoted are listed in `services/plane/pages.yaml`, links made absolute to Forgejo. A page dropped from
  that file (architecture overview, repository catalog, operational capabilities and recovery guidance were, on
  2026-12-05) is reported `retired` by `make plane-pages-plan`: archive it in Plane by hand (pages are never
  deleted from here);
- each repository project: an overview with responsibilities, public interface, dependencies, conventions,
  integration status (the registry row and the open tasks routed there) and Forgejo links.

Every page says Git is authoritative, links its sources, and ends with a marker
`homelab-iac page <PROJECT>/<key>, version <hash>`. A heading that disappears from a source is an error, not an
empty page. Without the optional module, `make plane-pages` lists each page for manual paste (Pages → New page).

### Optional web session

Plane's public API (v1.5.1) has no views or pages (both answer 404). `scripts/plane_web.py` uses the web
application's API instead, signed in as the automation account:

- pinned to Plane **1.5.1** (`SUPPORTED`; read from `GET /api/instances/` before signing in): another version is
  refused, because that API is not a published contract;
- the email and password only from the environment (`PLANE_AUTOMATION_EMAIL`, `PLANE_AUTOMATION_PASSWORD`, through
  `doku-secrets run /plane`); never an argument, never written or printed; the session lives in memory for one run
  (CSRF token, sign-in form, `session-id` cookie);
- `--url` only `https://plane.doku-lab.net` (no other host, port, path or credentials in the URL: the password is
  sent there); a loopback http address only for the offline tests (`PLANE_WEB_LOOPBACK_TEST=1`);
- plan by default, `--apply` behind `PLANE_VIEWS_APPROVED=yes` / `PLANE_PAGES_APPROVED=yes`;
- a changed page is replaced only with `PLANE_PAGES_UPDATE=yes` (`--update`; otherwise `update held`), and
  `PLANE_PAGES_ONLY="HOMEL/handbook"` (`--only`) limits a run to the named pages;
- it touches only what it owns: a view owned by the automation account whose description carries
  `[homelab-iac view <key>]`, a page owned by it carrying the page marker. A person's view or page, even with the
  same name, is reported `foreign` and left alone. Pages are updated only when their version changed and are never
  deleted; `PLANE_VIEWS_REMOVE=yes` deletes only its own views;
- removable: nothing imports it; deleting it, its Make targets and its cases in `tests/plane-views.py` leaves
  the queue, the cycle, the checklist and the generated pages working.

Tested against a fake of the web API (`tests/plane-views.py`); the endpoints (views, pages, the page description
update `PATCH …/pages/<id>/description/`) are read from Plane's v1.5.1 source and **not yet verified live**. The
description update sends an empty `description_binary`, which may blank the page's collaborative document; the
first live run is therefore a plan, then a **single-page canary**: create one page
(`make plane-pages-apply PLANE_PAGES_APPROVED=yes PLANE_PAGES_ONLY=HOMEL/handbook`), check it in the UI, then one
update with `PLANE_PAGES_UPDATE=yes` on that page only, reload it in the UI (content shown, editable, not blank)
before any wider apply.

### Cycle

`make plane-cycle` (`plane-board.py --cycle`, read-only) is the lead's Plane-first scheduling pass, from what is in
Plane rather than from messages in the terminal:

- **actionable**: dependency-ready items by priority (the `dependency-ready` view);
- **slots**: active assignments against the live worker sessions, free slots (`PLANE_CYCLE_SLOTS`, default 4) and
  **suggested** assignments for them, in that order;
- **filed**: items created in Plane since the last cycle that are no task yet (promote or answer them);
- **blocked / waiting**: blocked items and the worker requests (relayed questions) not answered yet;
- **decisions**: comments by trusted authors since the last cycle (the automation account's own comments are
  never a decision);
- **changed in Plane**: state, priority, label, assignee, cycle or module changes people made directly in Plane since the last cycle,
  read from the items' activities (the automation account's own changes are left out), with `trusted` for the
  operator's.

"Since" is the previous cycle's start, stored in `.local/plane-sync/cycle.json` (taken before the boards are read,
so a change made during a read is shown again rather than lost), or `PLANE_CYCLE_SINCE=<ISO time>`.
Under `PLANE_OWNERSHIP=plane` a priority or planning state set in Plane survives the reconciliation and shows here
(`tests/plane-orchestration.py` checks both). Nothing in the cycle acts: assignments are still the lead's
`agent-worker.sh start … --task`. Comments and descriptions are data: nothing in Plane triggers a command, grants a
credential or approves an infrastructure operation, and workers keep having no key.

### What stays manual

- members Plane refuses (`manual` in the report): project settings → Members;
- saved views and pages if the optional module is not used: `make plane-views-checklist`, `make plane-pages --list`;
- renaming or deleting a project (retired items are never archived or deleted: their comments stay reachable); workspace membership of a new person;
- every decision the cycle lists.

### Outage and recovery

- **Plane unreachable**, or the secret store cannot provide the key: the event is appended to
  `.local/plane-sync/pending.jsonl` and the command succeeds with a warning; `agent-worker.sh` never fails because
  of Plane. The next event (or `make plane-task-replay`) replays the queue in order with compare-and-set; an event
  that no longer applies (a person decided meanwhile) goes to `rejected.jsonl` and is reported. Orchestration
  continues from `tasks/` (`make program-board`) and the worker sessions; the board shows the queued count.
- **Plane data lost**: the reconciliation recreates every item and module from Git with derived states.
  Priorities, cycles, comments and people's labels are lost; the backups above restore them.
- **Session recovery**: `make plane-board` and `scripts/agent-worker.sh list` reconstruct the assignments. An item
  whose `agent:` session is not busy is reported, never re-assigned automatically, so work never runs twice.
- **Back to Git ownership**: `PLANE_OWNERSHIP=git` (and `ownership: git` in the schedule) restores the previous
  behaviour at any time; nothing in Git depends on Plane.

## Troubleshooting: blank admin page

`https://plane.doku-lab.net/god-mode` without the trailing slash answers 200 from the admin app and renders an
**empty page**, with no API call; `/god-mode/` renders the "Setup your Plane Instance" form. The admin and the space
apps are built with the base path `/god-mode/` and `/spaces/` and render nothing outside it. The web app's welcome
page ("Get started") links to `/god-mode` exactly, so the first administrator saw nothing (TASK-055, 2026-12-04).
The `trailing-slash` middleware now redirects the bare path. If the page is still blank: open `/god-mode/` directly,
check that the route carries the middleware
(`kubectl --context doku-lab -n plane get ingressroute plane-ingress -o yaml`) and that
`curl -sI https://plane.doku-lab.net/god-mode` answers `301` with `Location: https://plane.doku-lab.net/god-mode/`.

## Operating notes

- The ledger shares the spool's filesystem when `.local/` and `/srv/plane-relay` are on one disk; the doku-plane
  README recommends another one.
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
