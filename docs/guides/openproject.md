---
title: OpenProject Community Edition
description: 'OpenProject 18.0.1 CE on k3s via Argo CD: shared PostgreSQL, Garage attachments, Phase secrets, local accounts only (ADR-017 exception), live checklist, backup scope, rollback (TASK-092)'
published: true
tags:
- guide
- current
- openproject
- k3s
- argocd
- postgresql
- garage
editor: markdown
date: '2026-12-08T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# OpenProject Community Edition

> **ID:** GUIDE-openproject · **Type:** guide · **Status:** current · **Updated:** 2026-12-08 · **Source:** Homelab/homelab-iac · commit [54b4cc0e971c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/54b4cc0e971cc01b42abde1f04c1f748189d82c7/docs/guides/openproject.md) · `docs/guides/openproject.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/openproject.md)
>
> **Related:** [TASK-072 — Central Valkey for k3s applications: NetBox and Plane leave their own instances](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-072-central-valkey-for-k3s-applications-netbox-and-plane-leave-t.md) · [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [OpenProject 18.0.1 Helm chart 15.0.0 external PostgreSQL Garage MCP](/docs/reference/external/openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar) · [Garage](/docs/guides/garage) · [Plane Community Edition on k3s](/docs/guides/plane)

`https://openproject.doku-lab.net` runs OpenProject **18.0.1** Community Edition on k3s from the official chart
`openproject` **15.0.0**, installed and kept in sync by Argo CD
([`services/argocd/apps/openproject.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/openproject.yaml)) with the values in
[`services/openproject/values.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/openproject/values.yaml); every choice is explained in that file's
comments. Facts about the product and the chart, with their sources and what is unverified:
[OpenProject reference](/docs/reference/external/openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar).
OpenProject is the one backlog since the cutover (ADR-030); Plane is decommissioned ([TASK-126](/docs/guides/plane-decommissioning)).

## What runs where

| Part | Where | Notes |
|---|---|---|
| web (Puma) | Deployment `openproject-web`, 1 replica | Service `openproject:8080`, probes on `/health_checks/default` |
| background jobs (GoodJob) | Deployment `openproject-worker-default`, 1 replica, 4 threads | in-app notifications, exports, cleanup (no mail: no SMTP is configured) |
| seeder | Job `openproject-seeder-1`, Argo CD **Sync** hook, recreated at each sync | migrations and seed; waits for the database (`dbInit`, `pg_isready`) |
| cache | Deployment `openproject-cache` (the chart's, 64 MiB) | the one bundled data service, listed exception (`services/data-services-exceptions.yaml`, TASK-072) |
| database | the shared PostgreSQL 18 (`192.168.0.60:5432`, database and role `openproject`, TLS) | [ADR-015](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) |
| attachments | Garage bucket `openproject-attachments`, key `openproject-attachments` | `https://s3.doku-lab.net`, path style, region `garage` |
| route | Traefik IngressRoute (`services/openproject/access.yaml`), LAN and pods only | wildcard certificate of Traefik's default store; DNS answer `192.168.0.45` |

The chart always renders a cron Deployment (`openproject-cron`); with `cron.enabled: false` it has no replica, and it
references a Secret `openproject-cron-environment` that the chart renders only when cron is on: harmless while it has no
replica.

Turned off: the chart's database, RustFS and attachment volume, its Ingress, hocuspocus (real-time collaboration),
the IMAP cron, the chart's backup job, the metrics endpoint, the OIDC provider. `/tmp` and `/app/tmp` are generic
ephemeral volumes on `local-path` (1 Gi each), released with the pod.

Network policies (`services/openproject/access.yaml`, enforced by Cilium) deny all incoming connections to the
namespace's pods except Traefik (`kube-system`, `app.kubernetes.io/name: traefik`) to web on 8080, and web, the
worker and the seeder to the cache on 11211: memcached has no authentication and web and worker deserialize what it
returns. The kubelet's probes come from the node, which Cilium admits without a policy. Outgoing traffic is not
restricted. The chart's own `networkPolicy` is off (it admits every pod of the release to the cache).

No pod mounts a service-account token: the chart has no value for that, so its account is off
(`serviceAccount.create: false`) and `services/openproject/access.yaml` defines the account `openproject` the pods run
as, with `automountServiceAccountToken: false`. OpenProject never calls the Kubernetes API and nothing is bound to the
account.

## Sign-in: local accounts only (exception to ADR-017)

OpenID Connect and SAML are Enterprise features of OpenProject (plan Professional, `sso_auth_providers`). The code
would accept a provider seeded through the environment without a token, but that is against the documented licensing:
**not used, by the operator's decision.** This is a recorded **exception to
[ADR-017](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in)**, as for Plane:
OpenProject has no blueprint, is in neither `AUTHENTIK_CLIENTS` nor `AUTHENTIK_FORWARD_AUTH`, and has no forward
authentication in front of it (it has a login of its own, and its API and `/mcp` are called with tokens). The route
is LAN-only instead. `tests/authentik.py` (`NO_SSO`) checks all of it. Revisit if the licence changes.

- Self-registration is **off** (`OPENPROJECT_SELF__REGISTRATION=0`, forced: read-only in the UI); login is required.
  People get accounts from the administrator.
- The administrator `admin` is seeded once, with the password from Phase `/openproject`
  (`OPENPROJECT_ADMIN_PASSWORD`, generated by `make openproject-secrets-init`, never printed), no forced reset, and the
  placeholder address `openproject-admin@doku-lab.invalid` (not a person). It is the local administrator every service
  keeps.
- **No mail is sent**: no SMTP server is configured, so there are no invitations, no lost-password mails and no mail
  notifications (in-app notifications only). Every account is created with a password by an administrator.
- The operator's personal account is code (TASK-097): `openproject-structure apply` creates it invited, **not an
  administrator**, with the role DokuLab Operator in DokuLab's projects; its address comes from the secret store, never
  from Git. The operator sets its password once, signed in as `admin`, and chooses their own at the first sign-in:
  [The operator's account](/docs/guides/openproject-structure#the-operators-account). `admin` stays the administrative path.
  Agents get their own non-administrator users from `structure.yaml`, with only the projects they need.
- API tokens (also for `/mcp`) are created by each user under *My account → Access tokens*: OpenProject has no
  non-interactive way to create one. Store them in Phase under `/openproject`, never in Git.

## Secrets

| Name in Phase | Path | Made by | Kubernetes Secret / key |
|---|---|---|---|
| `OPENPROJECT_SECRET_KEY_BASE` | `/openproject` | `make openproject-secrets-init` | `openproject-secret-key-base` / `secret-key-base` |
| `OPENPROJECT_ADMIN_PASSWORD` | `/openproject` | `make openproject-secrets-init` (`--mixed`: OpenProject's default password rules want upper, lower, digit and special) | `openproject-seed-admin` / `OPENPROJECT_SEED_ADMIN_USER_PASSWORD` |
| `PG_APP_OPENPROJECT_PASSWORD` | `/postgresql` | `make openproject-secrets-init` | `openproject-database` / `password` |
| `OPENPROJECT_ATTACHMENTS_ACCESS_KEY_ID`, `…_SECRET_ACCESS_KEY` | `/openproject` | `make garage-buckets-apply` (Garage creates the key) | `openproject-s3-credentials` / `OPENPROJECT_FOG_CREDENTIALS_AWS__ACCESS__KEY__ID`, `…SECRET__ACCESS__KEY` |

`make openproject-secrets` writes the four Secrets from the environment: values only through a file descriptor,
never on a command line or in the output; it prints the names. The chart's `lookup`-based values (generated secret
key base, admin password secret) are not used: Argo CD renders offline, where they would change at every render.
**`PG_APP_OPENPROJECT_PASSWORD` must be in `/postgresql` before the next `make postgresql-configure`**, since that
target creates every role of `ansible/vars/postgresql-apps.yml`.

## Deployment

The lead runs these on the workstation, in this order (each target refuses without its approval variable):

1. `make openproject-check` — offline checks (`tests/openproject.py`). They include the committed rendering
   `tests/fixtures/openproject/rendered.yaml`, whose header names the chart version, the image pins and the SHA-256 of
   `values.yaml`: after a change of either, `make openproject-render` (helm and the chart download, no cluster) writes it
   again, to be committed with the change. Where helm is installed the check also renders live and requires the same
   result. The fixture leaves out the values of the chart's own Secrets (key names kept), so those values are checked
   only on a live rendering.
2. `make openproject-secrets-init OPENPROJECT_SECRETS_INIT_APPROVED=yes` — the three generated values.
3. First, on the leader as `postgres`: `psql -Atc "select name from pg_available_extensions where name in
   ('pg_trgm','btree_gist','unaccent')"` must print three rows (fewer: the contrib modules are missing on the members,
   stop). Then `scripts/secrets.py run /postgresql -- make postgresql-configure POSTGRESQL_CONFIGURE_APPROVED=yes` — role and
   database `openproject` (never a superuser, database closed to other roles), and the extensions `pg_trgm`,
   `btree_gist`, `unaccent` created by the superuser `WITH SCHEMA pg_catalog` (the migrations create them that way and
   the application role may not). No change of PostgreSQL's version, parameters or packages: the three are contrib
   modules of the installed `postgresql-18` package. pgvector is **not** installed; `OPENPROJECT_SKIP_OPTIONAL_MIGRATIONS=true`
   skips its optional migrations (the LLM module's work package embeddings are given up).
4. `make garage-buckets-plan`, then `make garage-buckets-apply GARAGE_APPLY_APPROVED=yes` (with its usual
   environment, [Garage guide](/docs/guides/garage)) — bucket, key with read and write on it only, the 20 GiB quota and the
   CORS rule.
5. `scripts/secrets.py run /dns -- make dns-configure-plan` (read only: Ansible's check mode on both resolvers), then
   `scripts/secrets.py run /dns -- make dns-configure DNS_CONFIGURE_APPROVED=yes` — the answer
   `openproject.doku-lab.net → 192.168.0.45`, one resolver at a time. Not `dns-plan`/`dns-apply`: those are the
   OpenTofu root of the two DNS guests. The check mode hides the configuration's diff (it holds the administrator's
   hash), so compare the answers instead: before the run only this name differs between `ansible/vars/dns.yml` and
   what `dig @192.168.0.70` and `@192.168.0.71` answer; after it none does.
6. `make argocd-access ARGOCD_ACCESS_APPROVED=yes` — applies only `services/argocd/access.yaml`, where the project
   `platform` now allows the chart repository `https://charts.openproject.org` and the namespace `openproject`. Nothing
   else applies that file except `make argocd-deploy`, which also upgrades Argo CD. Without it the project refuses the
   application. **Run it from the main checkout after the merge**: the file holds both projects' whole lists, and an
   older copy would drop a repository or namespace another service added since (`kubectl --context doku-lab diff -f
   services/argocd/access.yaml` shows what would change). Check: `kubectl --context doku-lab -n argocd get appproject platform -o jsonpath='{.spec.sourceRepos}'`
   lists the repository.
7. `scripts/secrets.py run /openproject /postgresql -- make openproject-deploy OPENPROJECT_DEPLOY_APPROVED=yes` —
   refuses with one line, before writing anything, while the project does not allow the repository and the namespace;
   then the Secrets, the Argo CD application, and waits for Synced/Healthy. The first sync runs every migration and the
   seed: expect several minutes.
8. Homepage and monitoring pick up the integrations on their next deployment, each target with its usual environment:
   the card and its status line with `make homepage-deploy HOMEPAGE_DEPLOY_APPROVED=yes`; the probe (Alloy on the
   observability VM, `infrastructure.alloy`) with `make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes`; the two
   alerts (vmalert's rules, `alerts.yml`, copied by the observability role) with
   `make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes`.

**Quota (20 GiB).** Garage's data has 120 GiB on one USB-backed pool shared with every other bucket; a sixth keeps a
runaway upload from filling it, and is far above what a homelab's project attachments reach (attachment limit
5 MiB each). Raise it in `services/garage/buckets.yaml` when the usage approaches it.

**CORS.** Only `GET` and `HEAD` from `https://openproject.doku-lab.net`: downloads are presigned URLs the browser
opens at `s3.doku-lab.net`; uploads go through the application (`s3.directUploads: false`), so no browser `PUT`/`POST`
is allowed. Set through Garage's admin API (`UpdateBucket corsRules`), without an owner key.

## Live checklist

Run after the deployment; record the observed output in TASK-092. Steps 1 to 5, 9 and 10 were observed as written on
2026-12-07 (first deployment); the others are still expectations.

| # | Step | Command or action | Expected |
|---|---|---|---|
| 1 | Secrets in the store | <code>scripts&#47;secrets&#46;py run &#47;openproject &#45;&#45; sh &#45;c &#39;env &#124; cut &#45;d&#61; &#45;f1 &#124; grep &#94;OPENPROJECT&#95;&#39;</code> and the same for `/postgresql` with `^PG_APP_OPENPROJECT` (key names only, never a value) | `/openproject`: `OPENPROJECT_SECRET_KEY_BASE`, `OPENPROJECT_ADMIN_PASSWORD`, `OPENPROJECT_ATTACHMENTS_ACCESS_KEY_ID`, `OPENPROJECT_ATTACHMENTS_SECRET_ACCESS_KEY`; `/postgresql`: `PG_APP_OPENPROJECT_PASSWORD` |
| 2 | Secrets in the cluster | `kubectl --context doku-lab -n openproject get secrets` | `openproject-secret-key-base`, `openproject-database`, `openproject-s3-credentials`, `openproject-seed-admin`, then the chart's `openproject-core`, `-s3`… after the sync (no value displayed) |
| 3 | Database and extensions | on the leader as `postgres`: `psql -d openproject -Atc "select extname, extnamespace::regnamespace from pg_extension order by 1"` and `psql -Atc "select rolsuper from pg_roles where rolname='openproject'"` | <code>btree&#95;gist&#124;pg&#95;catalog</code>, <code>pg&#95;trgm&#124;pg&#95;catalog</code>, <code>plpgsql&#124;pg&#95;catalog</code>, <code>unaccent&#124;pg&#95;catalog</code>; `f` |
| 4 | Bucket, quota, CORS | `make garage-buckets-plan` after the apply | `Garage matches services/garage/buckets.yaml` (exit 0); the plan before the apply listed `would set the quota` and `would set the CORS rules` |
| 5 | First sync | `make openproject-status` | `application openproject: Synced Healthy`; web and worker `1/1`; seeder Job `Complete` (or already replaced); `health check: HTTP 200` |
| 6 | Demo data replaced | **first** create the first real project (`make openproject-structure-apply` creates them all, [structure guide](/docs/guides/openproject-structure#live-checklist-the-lead)), **then** delete the seeded demonstration projects: `make openproject-admin-demo-plan`, then `make openproject-admin-demo-apply OPENPROJECT_DEMO_REMOVAL_APPROVED=yes`. They delete `demo-project` and `your-scrum-project` by exact identifier, only once every DokuLab project exists, and list any other project as kept (by hand, the fallback: *Administration → Projects*). The seeder runs at every sync and seeds the demonstration projects whenever no project exists: deleted in the other order, the next sync (any change, a self-heal, a retry) brings them back | only the projects created on purpose remain, also after the next sync; deletion is a background job (a minute) |
| 7 | Sign-in | `admin` with the password from Phase; then the operator's own account | dashboard, no password change asked; the sign-in page has no "Create a new account" and no SSO button |
| 8 | Attachment up and down | attach a small file to a work package, then download it | upload succeeds; the download URL starts with `https://s3.doku-lab.net/openproject-attachments/uploads/` and the file opens; `make garage-buckets-plan` still clean |
| 9 | Refused access to another bucket | with the attachments key (`scripts/secrets.py run /openproject -- …` an S3 client listing `plane-uploads` or `garage-selftest`) | `AccessDenied` (403) |
| 10 | `/mcp` without a token | part of `make openproject-status` | `/mcp without a token: HTTP 401` |
| 11 | Resource use after the rollout | `make openproject-status` (`top pods`), a day later | web under 1.5 GiB, worker under 768 MiB at rest; otherwise adjust the requests in `values.yaml` |
| 12 | Monitoring | Grafana *Service health*; Homepage | probe `openproject` up; the card's status line green |

Not checked offline and therefore part of this list: Argo CD's ordering of the seeder hook and the Deployments, and
its retry of a failed sync; Garage v2.6.0 honouring `corsRules`; Renovate's handling of a `tag@digest` value in
`values.yaml` (its first pull request for these files); that the dashboard icon `openproject.png` exists; the three
extensions on the members (deployment step 3) and as created by the role; the administrator's password from
`openproject-seed-admin` winning over the chart's inline default (step 7); Cilium admitting the kubelet's probes under
the default-deny policy (step 5: web and worker `1/1`).

## Integrations

- **Homepage**: card *OpenProject* in *Services*, status line from `/health_checks/default`
  (`services/homepage/metrics/sources.json`).
- **Monitoring**: blackbox probe `openproject` (`services/observability/infrastructure.alloy`); alerts
  `OpenProjectWorkerUnavailable` (no background worker for 15 min: notifications, exports and other jobs wait) and
  `OpenProjectSeederFailed` (a failed migration Job) in `services/observability/alerts.yml`. A down web shows as the
  probe failing.
- **NetBox**: nothing to register. Applications in k3s are not NetBox objects; the address the name answers
  (`192.168.0.45`, the cluster's ingress) is recorded already.
- **Renovate**: the chart version in the Argo CD application (argocd manager) and the three images `tag@digest` in
  `values.yaml` (helm-values manager) are proposed like every other; review the chart's changelog on a major.

## Resources

The cluster has about 11 GiB of memory free across three servers. Requests are what OpenProject needs at rest for a
handful of users, limits what a burst (an export, a migration) may take:

| Component | Requests | Limits | Why |
|---|---|---|---|
| web | 250m, 1536 Mi | 2 CPU, 3 Gi | one pod with the chart's Puma defaults; the documentation's 4 GiB figure is for 200 users and two pods |
| worker | 100m, 768 Mi | 1 CPU, 2 Gi | 4 threads (default 20) |
| memcached | 10m, 96 Mi | 128 Mi | 64 MiB cache |
| seeder, init | 100m/50m, 512 Mi | 1 Gi | chart defaults for memory |
| dbInit | 10m, 32 Mi | 64 Mi | only `pg_isready` |

One web replica: an update or a node failure makes OpenProject unavailable for a minute (strategy Recreate).

## Backup

Scope only; the mechanism is TASK-070's, nothing is scheduled yet:

- the PostgreSQL database `openproject` (everything but files);
- the Garage bucket `openproject-attachments` (the files; one copy on one USB disk today, no redundancy);
- the secrets in Phase `/openproject` and `PG_APP_OPENPROJECT_PASSWORD` in `/postgresql`. **The secret key base** must be
  restored with the database: it signs sessions and encrypts stored tokens;
- the identity mapping: OpenProject's users, groups and memberships live in its database (no external directory), so
  restoring the database restores them; the people's API tokens are in the database and in their own Phase entries.

Memcached and the temporary volumes hold nothing to back up.

## Recovering from a failed seeder

The seeder Job (`openproject-seeder-1`) runs the migrations and the seed at **every** sync, as an Argo CD Sync hook
recreated each time (`BeforeHookCreation`). Its pod is retried by Kubernetes (default `backoffLimit` 6); when the Job
fails, the sync fails. Automated sync never retries the same revision by itself, so the application has
`syncPolicy.retry` (3 attempts, backoff 30 s doubling up to 5 min).

While migrations run, the web and worker pods of the new revision wait in their `wait-for-db` init container, which
waits for the database **and** for pending migrations (`docker/prod/wait_for_db.rb` at v18.0.1:
`OpenProject::Database.check_all_pending_migrations!` every 4 s, up to `WAIT_FOR_DB_TIMEOUT_SECONDS`, default 120 s);
after the timeout the init container fails and Kubernetes restarts it with backoff until the migrations are done. With
`replicaCount: 1` and the Recreate strategy the old web pod is already gone: OpenProject is unavailable during the
migration.

After the retries are spent (alert `OpenProjectSeederFailed`, or `make openproject-status` showing the application
`OutOfSync`/`Degraded`):

1. Read why: `kubectl --context doku-lab -n openproject logs job/openproject-seeder-1 --all-containers` and
   `kubectl --context doku-lab -n argocd get application openproject -o jsonpath='{.status.operationState.message}'`.
   Typical causes: the database unreachable or the role's password not matching (`openproject-database`), a missing
   extension (deployment step 3), a migration error of the new release.
2. Fix the cause (a Secret, the database, or revert the commit that moved the pin: see [Rollback](#rollback)).
3. Sync again: *Sync* in Argo CD's interface (`https://argocd.doku-lab.net`, application `openproject`), or
   `kubectl --context doku-lab -n argocd patch application openproject --type merge -p
   '{"operation":{"initiatedBy":{"username":"lead"},"sync":{}}}'` (no revision: the application has several sources
   and syncs to the revisions of its specification; unverified until first used). The hook Job is recreated. Then
   `kubectl --context doku-lab -n argocd get application openproject -o jsonpath='{.status.operationState.phase}'`
   must go from `Running` to `Succeeded`.

The alert clears by itself when Kubernetes deletes the failed Job, a day after it finished
(`ttlSecondsAfterFinished: 86400`), **whether or not anything was fixed**: check the application's state, not the
alert.

## Rollback

- **Before data matters**: delete the Argo CD application (`kubectl --context doku-lab -n argocd delete application
  openproject`; the application has no finalizer, so the workloads stay: then `kubectl --context doku-lab delete
  namespace openproject`), remove the DNS answer, and leave the database, the bucket and the secrets (they cost nothing;
  dropping them is a separate, approved operation).
- **A failed upgrade** (chart or image): revert the commit that moved the pin; Argo CD syncs back. A migration that
  already ran cannot be reverted by an older image: restore the database from before the upgrade (take a dump first;
  TASK-070 until then means `pg_dump` by hand).
- Since the cutover a rollback of OpenProject has no Plane to fall back to (decommissioned, TASK-126): restore
  OpenProject's database and attachments instead ([backup](#backup)).
