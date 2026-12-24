---
title: OpenProject Community Edition
description: 'OpenProject 18.0.1 CE on k3s via Argo CD: shared PostgreSQL, Garage, Phase secrets, Authentik identity over LDAPS (ADR-017 exception), live checklist, backup, rollback (TASK-092)'
published: true
tags:
- guide
- current
- openproject
- k3s
- argocd
- postgresql
- garage
- authentik
- ldap
editor: markdown
date: '2026-12-24T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# OpenProject Community Edition

> **ID:** GUIDE-openproject · **Type:** guide · **Status:** current · **Updated:** 2026-12-24 · **Source:** Homelab/homelab-iac · commit [6d2db5676386](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/6d2db567638629727752df1b9ba49ea97ded1141/docs/guides/openproject.md) · `docs/guides/openproject.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/openproject.md)
>
> **Related:** [TASK-072 — Central Valkey for k3s applications: NetBox and Plane leave their own instances](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-072-central-valkey-for-k3s-applications-netbox-and-plane-leave-t.md) · [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [OpenProject 18.0.1 Helm chart 15.0.0 external PostgreSQL Garage MCP](/docs/reference/external/openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar) · [OpenProject 18.0.1 LDAP and Authentik 2026.8.5 LDAP outpost](/docs/reference/external/openproject-18-0-1-ldap-and-authentik-2026-8-5-ldap-outpost) · [Garage](/docs/guides/garage) · [Plane Community Edition on k3s](/docs/guides/plane)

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

## Sign-in: the Authentik identity over LDAP (exception to ADR-017)

OpenID Connect and SAML are Enterprise features of OpenProject (plan Professional, `sso_auth_providers`). The code
would accept a provider seeded through the environment without a token, but that is against the documented licensing:
**not used, by the operator's decision.** LDAP sign-in is part of Community Edition (only the LDAP *group
synchronisation* is Enterprise, and none is configured), so since the operator's decision of 2026-12-09 ("option 2")
people sign in **with their Authentik username and password, over LDAPS**. This is a recorded **exception to
[ADR-017](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in)**: OpenProject is in
neither `AUTHENTIK_CLIENTS` nor `AUTHENTIK_FORWARD_AUTH` and has no forward authentication or OpenID Connect in front
of it (it has a login of its own, and its API and `/mcp` are called with tokens); the route stays LAN-only.
`tests/authentik.py` (`LDAP_SIGN_IN`) and `tests/openproject.py` (`ldap_connection`) check both sides. Facts, sources and
what is unverified: [LDAP reference](/docs/reference/external/openproject-18-0-1-ldap-and-authentik-2026-8-5-ldap-outpost).

**How it works.** Not a redirect: the person types the Authentik username and password into OpenProject's own form.
OpenProject binds as the service account `openproject-ldap-bind`, searches `ou=users,dc=ldap,dc=doku-lab,dc=net` for
`cn=<login>` among the members of `openproject-users`, then binds as that person with the typed password. Authentik's
LDAP outpost answers both binds by running the provider's own flow `openproject-ldap-bind` (username, password, then
the account's TOTP or static code if it has one: typed after the password and a semicolon, `password;123456`); the
browser sign-in flows are not touched. That flow requires an outpost (`authentication: require_outpost`): opened in a
browser at `/if/flow/openproject-ldap-bind/` it is refused, so it can never hand out a browser session with a password
alone to an account whose second factor is a passkey. The first successful sign-in creates the OpenProject account
(on-the-fly registration); every sign-in updates its names, address and administrator flag from Authentik, and so does
OpenProject's nightly LDAP synchronisation (see [Deprovisioning](#deprovisioning-a-person)).

| Part | Where |
|---|---|
| Provider, flow, groups, bind account, outpost, its token, key pair | [`services/authentik/blueprints/homelab-openproject.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-openproject.yaml) |
| LDAP outpost (container `ldap`, image `ghcr.io/goauthentik/ldap` of the server's release) | identity VM, Compose project of `ansible/roles/authentik`, LDAPS on `192.168.0.54:6636` (plain LDAP not published) |
| LDAPS key pair | made on the VM by the role (`/opt/authentik/ldap-tls`, P-256, ten years, names `IP:192.168.0.54`); applying the blueprint copies the key into Authentik's database (the outpost fetches it from the API), so it is also in that database's backups; the certificate is copied to `.local/authentik/openproject-ldap.crt` |
| Firewall | the VM's forward chain admits LDAPS from the k3s nodes only (`192.168.0.40/29`, `192.168.0.48/31`; pods leave their node with its address) |
| OpenProject's connection `authentik` | `OPENPROJECT_SEED_LDAP_AUTHENTIK_*` in `services/openproject/values.yaml`, written by the seeder at every sync, read-only in the interface; bind password and certificate in the Secret `openproject-seed-admin` |

- **Who may sign in**: members of the Authentik group `openproject-users`, and nobody else (the application's policy
  refuses the bind; OpenProject's filter does not find the account). Git owns the group, Authentik owns who is in it:
  the lead adds the operator's account once (step 6 of the live order). The bind account is in its own group, which the filter
  never matches.
- **Administrator**: `ak-superuser` is mapped to OpenProject's administrator flag: an Authentik superuser is an
  OpenProject administrator, anyone else is not, re-evaluated at every sign-in and by the nightly synchronisation (a
  flag set by hand on an LDAP account is reset then). This is what the operator wants (2026-12-09). An Authentik
  superuser already controls every identity; but see the residual risk of a user attribute of the same name below.
- **Names**: Authentik's directory has no given name: `displayName` (first name) and `sn` (last name) both hold the full
  name, so OpenProject shows it twice, unless the person's Authentik account carries the attributes `displayName` and
  `sn` itself (they take the place of the defaults).
- **TLS**: LDAPS (`simple_tls`), certificate verified (`TLS__VERIFY=true`): the chain against the outpost's own
  certificate, and the address it names.
- **Stay as they were**: the local `admin` and password sign-in of local accounts (Authentik down means LDAP accounts
  cannot sign in; `admin` still can); the service accounts (lead, worker, reader, migration) stay local with their API
  tokens; self-registration stays off. An LDAP account's API tokens work like a local one's.
- **No probe binds**: the outpost's health check is the image's own (`/ldap healthcheck`, local); no monitoring
  binds with anyone's credentials.
- **Logs**: the outpost logs **every bind request at its default level (info)** with the bind DN, the client address
  and a request identifier (`Bind request`, then `User has access` or `Invalid credentials`;
  `internal/outpost/ldap/bind/request.go` at 2026.8.5), never the password. So the container's log names who signed in
  to OpenProject, and when. OpenProject logs the search filter and DN only at debug level (its level is info).
- **A local account with the same login** blocks LDAP sign-in for that login (on-the-fly registration never takes
  over an existing login), and an address already used by another account makes the creation fail.

### Deprovisioning a person

OpenProject 18.0.1 runs `Ldap::SynchronizationJob` every night at 23:30 (`config/initializers/cronjobs.rb`): for each
account of the connection it repeats the search with the connection's filter. An account it **finds** gets its names,
address and administrator flag from Authentik again, so a person **demoted** in Authentik (no longer superuser) loses
the administrator flag at their next sign-in or that night, whichever comes first. An account it **does not find**
(removed from `openproject-users`, or deleted in Authentik) is locked only when `OPENPROJECT_LDAP__USERS__SYNC__STATUS`
is true, and it is not (the default, `ldap_users_sync_status: false`: the job only logs "Ignoring"); so removal from the
group stops new sign-ins (the bind is refused) but leaves the account, its administrator flag and its **API tokens**
working. When a person is removed, the lead therefore, signed in as `admin`, **locks** the account (*Administration →
Users → the account → Lock permanently*): a locked account cannot sign in, and its API tokens are refused ("The user
account is locked", `lib_static/open_project/authentication/strategies/warden/user_api_token.rb`); delete its tokens
too if the account is ever unlocked. Setting `OPENPROJECT_LDAP__USERS__SYNC__STATUS=true` would lock such accounts
each night, but would also re-activate every account the search still finds, overriding a lock set by hand: not done
without a decision. For a demotion that must take effect at once, remove the administrator
flag by hand as well (the synchronisation keeps it removed).

### Residual risks (accepted, not engineered away)

- **Password guessing from the cluster**: any pod of the cluster can reach the outpost (the firewall sees the node's
  address, not the pod's) and test a username and password against Authentik by binding. Each bind is a new flow
  run, so the password stage's limit of five failures per run does not slow this down, and nothing else limits the
  rate; every bind is logged with its client address (a node, not the pod).
- **The bind password is a directory reader**: whoever reads `openproject-seed-admin` in the `openproject` namespace (or
  `/authentik` in the store) can bind as `openproject-ldap-bind` and list every Authentik user, group and membership the
  outpost serves (names, usernames, addresses).
- **`ak-superuser` can be set as a user attribute**: the outpost lets a user's own attributes win over its defaults
  (`internal/outpost/ldap/entries.go`), so anyone allowed to edit user attributes in Authentik can give an account
  the attribute `ak-superuser: TRUE` and so make it an OpenProject administrator without making it an Authentik
  superuser. Only Authentik administrators may edit attributes today.

- Self-registration is **off** (`OPENPROJECT_SELF__REGISTRATION=0`, forced: read-only in the UI); login is required.
  People get accounts from the administrator, or at their first LDAP sign-in.
- The administrator `admin` is seeded once, with the password from Phase `/openproject`
  (`OPENPROJECT_ADMIN_PASSWORD`, generated by `make openproject-secrets-init`, never printed), no forced reset, and the
  placeholder address `openproject-admin@doku-lab.invalid` (not a person). It is the local administrator every service
  keeps.
- **No mail is sent**: no SMTP server is configured, so there are no invitations, no lost-password mails and no mail
  notifications (in-app notifications only). Every local account is created with a password by an administrator.
- The operator signs in with their Authentik identity (above) and is an administrator through `ak-superuser`. The
  earlier plan of a local, non-administrator account `operator` (TASK-097) was never applied and is withdrawn by the
  operator (2026-12-09); the lead removes it from `structure.yaml` separately. `admin` stays the break-glass path.
  Agents get their own non-administrator local users from `structure.yaml`, with only the projects they need.
- API tokens (also for `/mcp`) are created by each user under *My account → Access tokens*: OpenProject has no
  non-interactive way to create one. Store them in Phase under `/openproject`, never in Git.

## Secrets

| Name in Phase | Path | Made by | Kubernetes Secret / key |
|---|---|---|---|
| `OPENPROJECT_SECRET_KEY_BASE` | `/openproject` | `make openproject-secrets-init` | `openproject-secret-key-base` / `secret-key-base` |
| `OPENPROJECT_ADMIN_PASSWORD` | `/openproject` | `make openproject-secrets-init` (`--mixed`: OpenProject's default password rules want upper, lower, digit and special) | `openproject-seed-admin` / `OPENPROJECT_SEED_ADMIN_USER_PASSWORD` |
| `LDAP_OPENPROJECT_BIND_PASSWORD` | `/authentik` | `make authentik-secrets` (Authentik's blueprint sets it as the bind account's password) | `openproject-seed-admin` / `OPENPROJECT_SEED_LDAP_AUTHENTIK_BINDPASSWORD` |
| — (public certificate, not in Phase) | `.local/authentik/openproject-ldap.crt` | `make authentik-deploy` (copied from the identity VM) | `openproject-seed-admin` / `OPENPROJECT_SEED_LDAP_AUTHENTIK_TLS__CERTIFICATE` |
| `PG_APP_OPENPROJECT_PASSWORD` | `/postgresql` | `make openproject-secrets-init` | `openproject-database` / `password` |
| `OPENPROJECT_ATTACHMENTS_ACCESS_KEY_ID`, `…_SECRET_ACCESS_KEY` | `/openproject` | `make garage-buckets-apply` (Garage creates the key) | `openproject-s3-credentials` / `OPENPROJECT_FOG_CREDENTIALS_AWS__ACCESS__KEY__ID`, `…SECRET__ACCESS__KEY` |

`make openproject-secrets` writes the four Secrets from the environment: values only through a file descriptor,
never on a command line or in the output; it prints the names. The chart's `lookup`-based values (generated secret
key base, admin password secret) are not used: Argo CD renders offline, where they would change at every render.
**`PG_APP_OPENPROJECT_PASSWORD` must be in `/postgresql` before the next `make postgresql-configure`**, since that
target creates every role of `ansible/vars/postgresql-apps.yml`. Since the LDAP sign-in, `make openproject-secrets` and
`make openproject-deploy` also need `/authentik` loaded (`scripts/secrets.py run /openproject /postgresql /authentik -- …`)
and the certificate copy that `make authentik-deploy` leaves in `.local/authentik/`; each refuses, naming what is
missing, before writing anything.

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
7. `scripts/secrets.py run /openproject /postgresql /authentik -- make openproject-deploy OPENPROJECT_DEPLOY_APPROVED=yes` —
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

## LDAP sign-in: live order and rollback

Applied by the lead from the main checkout, in this order; each step has its check. Nothing here changes a sign-in
flow people use in the browser, the local `admin`, or the service accounts.

**Why the order matters.** Argo CD syncs `values.yaml` from `main` by itself, and the seeder writes the connection
from whatever `OPENPROJECT_SEED_LDAP_AUTHENTIK_*` variables the seeder Job has. `EnvData::LdapSeeder` at v18.0.1
(`app/seeders/env_data/ldap_seeder.rb`) runs whenever any such variable is set (`applicable?`, line 61), copies every
value as given, a missing one as empty (lines 96–116: `account_password = options["bindpassword"]`,
`tls_certificate_string = options["tls_certificate"].presence`), and saves; the model requires only host, port and
login attribute (`app/models/ldap_auth_source.rb`, line 57). So:

- **merge first, Secret later** (the order to avoid): the seeder creates `authentik` without bind password and
  certificate. It fails closed (verification against the system's authorities refuses the outpost's own certificate,
  and before step 3 no outpost listens), local sign-in is unaffected, and the next sync after step 5 corrects it; but
  the connection exists before its parts do. Step 1 prevents this.
- **Secret first, merge later** (never): `openproject-seed-admin` would then hold only the bind password and the
  certificate, any sync of the old revision (a self-heal, a retry) would seed a connection without host and port, and
  `save!` would fail the seeder and with it the sync. `make openproject-deploy` therefore writes the Secret and syncs
  in one step, after the merge.

1. **Hold OpenProject's sync, before the merge.** The Application is applied from the workstation, not by another
   application, so pausing it holds:
   `kubectl --context doku-lab -n argocd patch application openproject --type json -p '[{"op":"remove","path":"/spec/syncPolicy/automated"}]'`.
   Check: `kubectl --context doku-lab -n argocd get application openproject -o jsonpath='{.spec.syncPolicy.automated}'`
   prints nothing. Until step 5 the application stays on its last revision (it shows `OutOfSync` after the merge;
   self-heal is paused too). Then merge. If steps 2 to 4 are abandoned, end the hold with
   `kubectl --context doku-lab apply -f services/argocd/apps/openproject.yaml`: the new revision then syncs into the
   fail-closed state described above, and other OpenProject changes on `main` are deployed again.
2. **Authentik's secrets, first of the Authentik steps.** `make authentik-deploy` now refuses every Authentik deploy
   until both LDAP secrets exist, so this comes before any other Authentik change:
   `scripts/secrets.py run /postgresql /authentik -- make authentik-secrets AUTHENTIK_SECRETS_APPROVED=yes` generates
   `LDAP_OPENPROJECT_BIND_PASSWORD` and `LDAP_OUTPOST_TOKEN` at `/authentik` (nothing existing is replaced). Check,
   printing no value:
   `scripts/secrets.py run /authentik -- sh -c 'test -n "$LDAP_OPENPROJECT_BIND_PASSWORD" && test -n "$LDAP_OUTPOST_TOKEN"' && echo both set`.
3. **Authentik.** `scripts/secrets.py run /authentik /postgresql -- make authentik-deploy AUTHENTIK_DEPLOY_APPROVED=yes`
   (`AUTHENTIK_ANSIBLE_ARGS=--check` first shows the firewall, Compose and template diffs; the two environment files
   are not shown; on a VM without the key pair the check reports its generation and skips the two tasks that need it).
   It writes the firewall with the LDAPS rule, generates the key pair, starts the `ldap` container and waits until
   every blueprint, `Homelab - OpenProject` included, is applied. Checks: `make authentik-status` (with `/authentik`)
   shows the blueprint applied and the application `openproject` open to `openproject-users` and
   `openproject-ldap-bind`; on the VM `docker compose -f /opt/authentik/compose.yml ps ldap` is healthy and
   `docker compose … logs ldap` shows the provider loaded and no `403`; from a k3s node
   `openssl s_client -connect 192.168.0.54:6636 -CAfile <copied certificate> </dev/null` ends with
   `Verify return code: 0 (ok)`, and from the workstation the same connection is refused (firewall). The copy is at
   `.local/authentik/openproject-ldap.crt`. The bind flow refuses a browser: `https://<sign-in host>/if/flow/openproject-ldap-bind/`
   shows no password form.
4. **The bind works** (no person's credentials): from a k3s node, `ldapsearch -H ldaps://192.168.0.54:6636 -D
   cn=openproject-ldap-bind,ou=users,dc=ldap,dc=doku-lab,dc=net -W -b ou=users,dc=ldap,dc=doku-lab,dc=net
   '(memberOf=cn=openproject-users,ou=groups,dc=ldap,dc=doku-lab,dc=net)' cn` with `LDAPTLS_CACERT` set to the
   certificate and the bind password typed at the prompt (read it in the store's web interface, never through an agent
   session). Before step 6 it lists nobody.
5. **OpenProject.** `scripts/secrets.py run /openproject /postgresql /authentik -- make openproject-deploy OPENPROJECT_DEPLOY_APPROVED=yes`:
   writes `openproject-seed-admin` with the bind password and the certificate, applies the Application from Git (which
   restores its automated sync, ending step 1's hold) and waits for Synced/Healthy; the seeder creates the connection
   `authentik`. Then `kubectl --context doku-lab -n openproject rollout restart deployment/openproject-web
   deployment/openproject-worker-default`: a changed Secret is read at a pod's start. Checks:
   `kubectl --context doku-lab -n argocd get application openproject -o jsonpath='{.spec.syncPolicy.automated}'` is
   not empty again; the seeder's log (`kubectl … logs job/openproject-seeder-1`) has `Creating new LDAP connection
   authentik from ENV` (later syncs: `Updating existing`); signed in as `admin`, *Administration → Authentication →
   LDAP connections* lists `authentik` (read-only) and its *Test* button reports success (a bind as the service
   account only).
6. **Membership.** In Authentik's administration, add the operator's account to the group `openproject-users`
   (people are Authentik's, ADR-017). The operator is an OpenProject administrator through `ak-superuser`, as decided
   (2026-12-09): their Authentik account must be a superuser.
7. **The operator's single step**: sign in at `https://openproject.doku-lab.net` with the Authentik username and
   password (and `;` plus the current code if the Authentik account has a TOTP device). Check: *Administration →
   Users* shows the account with the authentication source `authentik` and the administrator flag set.

**Rollback**, in the reverse order:

- **OpenProject.** OpenProject refuses to delete a connection that any account still uses
  (`LdapAuthSourcesController#destroy`, v18.0.1: deletes only `if @ldap_auth_source.users.empty?`, otherwise "won't
  delete"), and the seeder writes it again at every sync while its variables exist. So, in this order: (1) as in the live order: hold the
  Application's sync (step 1's command), merge the revert of `values.yaml` and of the `Makefile`'s LDAP lines, then run
  the reverted `make openproject-deploy`, which writes `openproject-seed-admin` without the two LDAP keys before it
  syncs and restores the automated sync (never sync the reverted values while the Secret still holds the two keys: the
  seeder would update the connection without host and port and fail, the "never" case above); the seeder then no
  longer writes the connection, and deletes nothing; (2) signed in as `admin`, for each account under *Administration → Users* whose
  authentication source is `authentik`: lock it at once (it can no longer sign in, and its API tokens are refused),
  then either delete it (its work stays, attributed to a deleted user; deletion is a background job) or move it to a
  local password in its user form (the field's place in 18.0.1's form not verified); (3) only when no account uses it,
  delete `authentik` under *LDAP connections*. Local accounts and `admin` are unaffected throughout.
- **Authentik.** Removing the blueprint file stops it being applied but deletes nothing (blueprints never delete):
  stop the outpost with `docker compose -f /opt/authentik/compose.yml stop ldap`, and as `akadmin` delete the
  application, provider, outpost (its service account and token go with it), flow and stages, the two groups, the
  bind account and the certificate-key pair `openproject-ldap`. Then `make authentik-deploy` from the commit before
  this change (the firewall without the LDAPS rule, the Compose project without `ldap`), and on the VM remove what that
  role no longer manages: `/opt/authentik/ldap.env` (holds the outpost token) and the key pair
  `/opt/authentik/ldap-tls/` (`sudo rm -r`). The values at `/authentik` can then be deleted in the store. The key's
  copy in Authentik's database backups stays until those backups expire; it secures nothing once the outpost is gone.
- **A compromised bind password or token**: replace the value at `/authentik` (`scripts/secrets.py set /authentik`), then
  steps 3 and 5 again. A new key pair: delete `/opt/authentik/ldap-tls/tls.*` on the VM, then steps 3 and 5.
