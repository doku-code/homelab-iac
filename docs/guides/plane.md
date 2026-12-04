---
id: GUIDE-plane
title: "Plane Community Edition on k3s: deployment, sign-in, backups and operation"
summary: "How Plane CE runs in k3s (chart plane-ce, shared PostgreSQL, bundled Valkey, RabbitMQ and MinIO), its deployment, local accounts, backups, and the one-way sync of the program tasks."
type: guide
status: current
importance: 3
created: 2026-12-04
updated: 2026-12-04
tags: [guide, plane, k3s, argocd]
topics: [plane, project-management, program-sync, postgresql, minio, rabbitmq, valkey, backup, authentik]
source_paths: [services/plane, scripts/plane-sync.py, tests/plane-sync.py, services/plane/access.yaml, services/plane/redirects.yaml, services/plane/patches/signup.yaml, services/argocd/apps/plane.yaml, ansible/vars/postgresql-apps.yml, ansible/vars/dns.yml, tests/plane.py]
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

## Sign-in: local accounts only (exception to ADR-017)

The Community Edition has email and password, magic codes (SMTP) and Google, GitHub, GitLab and Gitea OAuth. OIDC
and SAML are paid plans, so Plane cannot use Authentik. This is a recorded **exception to
[ADR-017](../decisions/ADR-017-authentik-is-the-single-sign-on-of-the-platform-declared-in.md)**: Plane has no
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

Nothing is backed up automatically yet (database backups are M012). What to keep:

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
  `/srv/k3s/plane/` (the `nvme-shared` class retains it when the claim is deleted).
- **The keys** `SECRET_KEY` and `LIVE_SERVER_SECRET_KEY` (`PLANE_SECRET_KEY`, `PLANE_LIVE_SERVER_SECRET_KEY` at
  `/plane`, part of the store's own backup). `SECRET_KEY` encrypts settings stored in the database (SMTP password,
  OAuth secrets): never rotate it, and restore a dump only together with the key it was taken with.
- Valkey and RabbitMQ hold nothing to keep.

Restore test, 2026-12-04 (TASK-055): the bucket held no object yet (Plane has no attachment); the copy out and back
into a throw-away server of the same image ran and compared empty. The database restore test is open: it needs a
dump taken on a database host or an allowed client (above).

## Program tasks in Plane

The program's tasks are mirrored one way into the project **Homelab-IaC** (identifier `HOMEL`, workspace
`homelab-iac`) by `scripts/plane-sync.py` and the pinned package `doku-plane` 0.1.0 (`requirements-doku.txt`;
its README documents the items file, the flags and the exit codes). `tasks/` stays the authoritative registry
(TASK-056); Plane is a view people can also work in.

**What is published**: every `tasks/TASK-*.md` whose frontmatter has a `program` block, one work item each,
identified by external source `homelab-iac/tasks` and external id = the task id (never by title, so a renamed task
is an update). The external source is how the sync recognises its items: it never changes after the first apply
(another value would create every item again). Tasks without a program block, or with `program: null` (as on the
program board), are skipped: they predate the program and carry no repository or stage, and
since the sync never deletes, publishing them would leave items in Plane that no later decision could take back.
Adding a program block to a task publishes it on the next apply.

| Work item field | From the task |
|---|---|
| Title | `title` |
| Description | `summary`, then a link to the task file on Forgejo (`main`), then a *Metadata* list of the program block: repo, stage, agent, branch, pr, ci, artifacts, blockers, authorization (empty values left out; `workspace` is a local path and is not published) |
| State | from `status` (table below) |
| Priority | `critical` → urgent, `high` → high, `medium` → medium, `low` → low |
| Labels | `repo:<name>` for each repository of `program.repo` (the last path segment, lower case: `doku-automation/doku-plane-sdk + Homelab/homelab-iac` → `repo:doku-plane-sdk`, `repo:homelab-iac`), `stage:<program.stage>`, `milestone:<milestone>` |
| Blocked by | `depends_on`, only the ids that are themselves published |

| `status` | `program.stage` | Plane state |
|---|---|---|
| planned | any | Todo |
| in-progress | planned | Todo (in the program, its work not started) |
| in-progress | any other | In Progress |
| blocked | any | In Progress (the reason is in *blockers* and the relations) |
| completed | done | Done |
| cancelled | any but done | Cancelled |

**Contradictions fail closed.** Each status admits only these stages; any other pair is an error:

| `status` | admitted `program.stage` | why |
|---|---|---|
| planned | planned | not started, so no stage past planned |
| in-progress | every stage but done | planned = assigned, program work not started yet |
| blocked | every stage but done | blocked before work started (waiting for an approval or a decision) or after it stopped |
| completed | done | |
| cancelled | every stage but done | stopped short of delivery |

An unknown status, stage, priority, repository name or milestone, a contradictory pair, a `program` that is not a
mapping, or a value of the wrong type (a list as status, a mapping as agent…) is an error line naming the task: the
script writes nothing and exits 1, never a silent default and never a traceback. It runs the program-board check
first (`make program-board`'s rules). The output is sorted
by task number with keys in a fixed order: an unchanged `tasks/` gives the identical file.

**Ownership.** The sync owns the title, description, priority, the state (`--state-policy own`) and the labels in
its namespaces `repo:`, `stage:` and `milestone:` (`--owned-label-prefix`); every apply sets them back to what
`tasks/` says, so change them in the task file, not in Plane. Everything else in Plane is the person's: other
labels, assignees, dates, estimates, comments, links, cycles and modules. Nothing is ever deleted: a task that
loses its program block is reported as `orphaned`. Blocked-by relations are only added. Moving state ownership to
Plane (`--state-policy create-only`, people and agents move items in Plane) is a later ADR, after the live
validation.

```sh
make plane-sync-check                       # offline: mapping, determinism, doku-plane's validation, Make guards
make plane-sync-items                       # offline: write .local/plane-sync/preview.json, print counts
make plane-sync-plan                        # read-only: the operations an apply would run, as JSON
make plane-sync-apply PLANE_SYNC_APPROVED=yes
```

Both live targets run `doku-plane` through `doku-secrets run /plane`: `PLANE_API_KEY` reaches it in the
environment only, never on a command line or in the output. They take `PLANE_URL` (`https://plane.doku-lab.net`),
`PLANE_WORKSPACE` (`homelab-iac`) and `PLANE_PROJECT` (`HOMEL`) as Make variables, checked before use; only a
command-line override changes them (`make … PLANE_PROJECT=X`), never a value exported in the shell, although
doku-plane itself reads `PLANE_URL` and `PLANE_WORKSPACE`. They write `.local/plane-sync/items.json`, stop before
doku-plane when the script fails, and hold the lock `.local/plane-sync.lock` for the whole run (a second run waits
up to `PLANE_SYNC_LOCK_WAIT` seconds, default 300, then fails): Plane has no unique external id, so two concurrent
applies could create an item twice. Labels missing in the project are created (`--create-labels`); states are not.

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
