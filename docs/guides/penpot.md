---
title: Penpot
description: 'Penpot 2.20.0 on k3s (chart 1.17.0): shared PostgreSQL, Garage, own Valkey, Authentik OIDC, no SMTP; runbook with the compatibility check (#683)'
published: true
tags:
- guide
- current
- penpot
- k3s
- argocd
- postgresql
- garage
- valkey
- authentik
- oidc
- mcp
editor: markdown
date: '2026-12-22T00:00:00.000Z'
dateCreated: '2026-12-20T00:00:00.000Z'
---

# Penpot

> **ID:** GUIDE-penpot · **Type:** guide · **Status:** current · **Updated:** 2026-12-22 · **Source:** Homelab/homelab-iac · commit [8e7b2afe3660](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/8e7b2afe3660cb6b05bdb3c39777fc532f9a837d/docs/guides/penpot.md) · `docs/guides/penpot.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/penpot.md)
>
> **Related:** [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [OpenProject Community Edition](/docs/guides/openproject) · [Garage](/docs/guides/garage) · [PostgreSQL backups](/docs/guides/postgresql-backups) · [Penpot project onboarding](/docs/guides/penpot-project-onboarding)

`https://penpot.doku-lab.net` runs Penpot **2.20.0**, the open-source design and prototyping platform, on k3s from the
official chart `penpot` **1.17.0** (`https://helm.penpot.app`). Argo CD installs it and keeps it in sync
([`services/argocd/apps/penpot.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/penpot.yaml)) with the values in
[`services/penpot/values.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/penpot/values.yaml). It is shared by the operator and the agents. Its
MCP server is deployed with it; how a project's agents use it is the [project onboarding](/docs/guides/penpot-project-onboarding) guide (#684). The specification is the
[readiness investigation](/docs/investigations/penpot-2-20-deployment-readiness-chart-1-17-mcp-and-data-services)
("Chosen architecture"); the defaults are the operator's decision #695. Deviations are listed
[at the end](#deviations-from-the-investigation).

## What runs where

| Part | Where | Notes |
|---|---|---|
| frontend (nginx) | Deployment `penpot-frontend`, Service `penpot`:8080 | the only route target; proxies `/api`, `/assets`, `/readyz`, `/ws/notifications`, `/mcp/stream` and `/mcp/ws` |
| backend | Deployment `penpot-backend`, Service `penpot-backend`:6060 | API, migrations at start-up, `/metrics` (inside the cluster only) |
| exporter | Deployment `penpot-exporter` | PDF and image exports (headless browser) |
| MCP server | Deployment `penpot-mcp` (4401 HTTP, 4402 WebSocket) | remote mode; OAuth sign-in through `/api/mcp/oauth` |
| admin console | Deployment `penpot-admin-console`, **0 replicas** | turned off (`disable-admin-console`, #695): its access model is not documented |
| Valkey | Deployment `penpot-valkey` in [`access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/penpot/access.yaml) | NetBox's pin, nothing persisted, a password; an exception until a central one exists (TASK-072) |
| database | `penpot` on the shared PostgreSQL (doku-pg), over TLS | profiles, teams and the file data (`fileDataBackend: db`) |
| assets | Garage bucket `penpot-assets` | images, fonts, thumbnails; the key may read and write this bucket only |
| route | IngressRoute `penpot`, `admin-lan` | the administration LAN and the cluster's pods; not public |

Everything else in [`access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/penpot/access.yaml): the namespace and the network policies. They deny
all ingress except Traefik to the frontend, traffic within the release, Alloy to the backend's metrics port, and the
backend, exporter, MCP server and the one-off administrator pod to Valkey.

## Access

- **People** sign in with **Authentik** (button *OpenID* on the sign-in page). The Authentik application `penpot`
  admits the groups `penpot-users` and `homelab-admins`
  ([blueprint](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-penpot.yaml)). Penpot itself checks no role.
- **Public registration is closed** (`disable-registration`). A profile is created only by a person's first OIDC
  sign-in (`enable-oidc-registration`) or by the lead (`make penpot-admin`).
- **The local administrator** (ADR-017) signs in with an address and a password (`enable-login-with-password`).
  The password is `PENPOT_ADMIN_PASSWORD` in the store path `/penpot`. Penpot has no instance-administrator role: this
  account is an ordinary profile that works without Authentik.
- **Agents** use the MCP server at `https://penpot.doku-lab.net/mcp/stream`. Its tool calls run inside a browser tab where
  someone chose *MCP server → Connect*. A project's agents work as that project's own automation identity, with its
  key in the project's own Phase application: [project onboarding](/docs/guides/penpot-project-onboarding) (#684). Nothing here
  grants an agent a credential.

## Onboarding without mail

No SMTP relay exists (`config.smtp.enabled: false`, #695). Where Penpot would send a mail, the backend writes it to its
log instead, and nobody receives it. Everything below works without mail.

### A new person

1. The operator adds the person to the group `penpot-users` in Authentik (people are Authentik's, ADR-017).
2. The person opens `https://penpot.doku-lab.net` and chooses *OpenID*. Authentik signs them in. On the first sign-in
   Penpot creates their profile from the claims `email` and `name` and opens their own default team. No confirmation
   mail is needed (`disable-email-verification`).
3. To join a shared team, a member of that team with the owner's or an administrator's role invites the person's
   **address** (*Team settings → Invitations → Invite people*). Because the profile already exists and verification is
   off, Penpot adds the person to the team directly, with no mail. **Order matters**: the first sign-in comes
   first; an invitation to an address with no profile yet waits for a mail that never arrives.

### Invitations

| Invite | Works without mail? |
|---|---|
| an address that already has a profile (signed in once) | yes: added to the team at once |
| an address with no profile | no: the invitation link is written to the backend's log only. Ask the person to sign in once first, then invite again |
| a share link to a prototype (*Share → Get link*) | yes: the link is copied, nothing is sent; the viewer still needs the route (LAN only) and the permissions the link was given |

### What does not work without mail

- Invitations to addresses without a profile (above).
- *Forgot password* for password accounts: the reset link is written to the log. The way back for the local
  administrator is `make penpot-admin PENPOT_ADMIN_ACTION=reset` (below). OIDC accounts have no Penpot password.
- Changing a profile's address, where Penpot asks for a confirmation mail (not checked live).
- Mail notifications (comments, mentions). Penpot's in-app notifications still work.
- The MCP server's `submit_feedback` tool. It exists only with `PENPOT_MCP_BACKEND_URI` set, and that is not set.

When an SMTP relay exists, set `config.smtp` (host, port, a Secret for the credentials) and take
`disable-email-verification` out of the flags in the same change.

## Lost access

| Who | What happened | Way back |
|---|---|---|
| a person (OIDC) | forgot the Authentik password, lost the second factor | Authentik's own recovery: the operator resets the password or the authenticator in Authentik's admin interface. Penpot holds no password for them |
| a person (OIDC) | removed from `penpot-users` by mistake | add them to the group again; their profile, teams and files are unchanged |
| a person (OIDC) | Authentik is down | they wait; the local administrator still signs in with the password |
| the local administrator | forgot or lost the password | `scripts/secrets.py run /penpot -- make penpot-admin PENPOT_ADMIN_APPROVED=yes PENPOT_ADMIN_ACTION=reset PENPOT_ADMIN_EMAIL=<address>` sets the password again to the value in `/penpot`. To use another password, change `PENPOT_ADMIN_PASSWORD` in the store first |

`make penpot-admin` starts a one-off pod with the backend's own environment and the REPL that `manage.py` needs
(`enable-prepl-server`, bound to `localhost:6063` by `PENPOT_PREPL_HOST` inside that pod only; the pod is labelled
outside the release, so no other pod of it reaches the pod and it reaches only Valkey among them), runs `manage.py
create-profile` or `update-profile` with the password on its standard input, and removes the pod, also on a failure.
The running backend never gets the REPL. The pod is built by
[`scripts/penpot-oneoff.py`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/scripts/penpot-oneoff.py) `admin` from the live `penpot-backend` Deployment. The
target prints no address.

### The administrator's address

Penpot matches an OpenID sign-in to an existing profile **by its e-mail address** (`app.auth.oidc` in 2.20.0, the
callback handler). It looks the profile up by the `email` claim and signs an existing, unblocked profile in when one
of these holds: the profile was created by this provider, it already carries the provider's properties, or the
claims say `email_verified: true`. Otherwise the sign-in is refused (`auth-provider-not-allowed`).

**What our Authentik sends.** The blueprint maps the scope `email` to Authentik's managed mapping
`goauthentik.io/providers/oauth2/scope-email`, unchanged. That mapping is expected to send `email_verified: true` for
every account, whether or not anyone checked the address. **Not verified from this repository**: the lead reads the
live value before step 10, for example from the claims `make sso-check SSO_APPLICATIONS=penpot` obtains. If it is
`true`, an Authentik account holding the local administrator's address would sign in **as the administrator**.

Therefore give the administrator an address that no Authentik account holds, now or later. The address is not a
secret, and it is written neither to the repository nor to OpenProject.

## Secrets

| Store path | Name | Created by | Used as |
|---|---|---|---|
| `/penpot` | `PENPOT_SECRET_KEY` | `make penpot-secrets-init` (512 bits: 128 hexadecimal characters) | Secret `penpot-secrets` key `secret-key`: signs sessions and tokens; restore it with the database |
| `/penpot` | `PENPOT_VALKEY_PASSWORD` | `make penpot-secrets-init` | Secret `penpot-valkey` (`password`, and inside `uri`) |
| `/penpot` | `PENPOT_ADMIN_PASSWORD` | `make penpot-secrets-init` (mixed characters) | the local administrator, `make penpot-admin` only; never in the cluster |
| `/penpot` | `PENPOT_ASSETS_ACCESS_KEY_ID`, `PENPOT_ASSETS_SECRET_ACCESS_KEY` | `make garage-buckets-apply` | Secret `penpot-s3` |
| `/penpot` | `PENPOT_ASSETS_READ_ACCESS_KEY_ID`, `PENPOT_ASSETS_READ_SECRET_ACCESS_KEY` | `make garage-buckets-apply` (key `penpot-assets-read`, grant `read` only) | Secret `penpot-assets-read`: the assets copy and its check ([backup](#backup-and-recovery)); the exercise's `bucket` source |
| `/postgresql` | `PG_APP_PENPOT_PASSWORD` | `make penpot-secrets-init` | the role `penpot` (`make postgresql-configure`) and Secret `penpot-database` |
| `/authentik` | `SSO_PENPOT_CLIENT_SECRET` | `make authentik-secrets` | the OIDC provider (`make authentik-deploy`) and Secret `penpot-oidc` |

`make penpot-secrets` writes the six Secrets from the environment only (`scripts/secrets.py run /penpot /postgresql
/authentik -- …`). No value appears on a command line or in the output, and only the names are printed.
`tests/penpot.py` proves this against a stand-in kubectl. The chart's own default secret key is public; the values
never contain it.

## Deployment runbook

Step 1 belongs to the change itself, before the merge. The lead runs the others on the workstation from the main
checkout after the merge, in this order. Each mutating target refuses without its approval variable. Record the
observed output of each step on #683; no output names a person's address. **No first sync (step 9) before step 8
passed and its result is recorded** (the operator's condition, #695).

| # | Step | Command | Expected |
|---|---|---|---|
| 1 | Offline checks and the rendering, **before the merge** | the rendering `tests/fixtures/penpot/rendered.yaml` is committed with the change (`make penpot-render`: helm and the chart download, no cluster; again after any change of the values or the chart pin); `make penpot-check` on the candidate | `PASS: Penpot pinned (chart 1.17.0, five images of 2.20.0 by digest), …`; where helm is installed no `SKIPPED` line, since it also renders live and requires the committed result. The check confirms five Deployments, the MCP locations in the frontend, no PVC and no credential in the rendering, and runs `scripts/penpot-oneoff.py` on the rendered backend |
| 2 | Generated secrets | `make penpot-secrets-init PENPOT_SECRETS_INIT_APPROVED=yes` | `PG_APP_PENPOT_PASSWORD`, `PENPOT_SECRET_KEY`, `PENPOT_VALKEY_PASSWORD` and `PENPOT_ADMIN_PASSWORD` reported as created (or already present); no value printed |
| 3 | Database and role | `scripts/secrets.py run /postgresql -- make postgresql-configure POSTGRESQL_CONFIGURE_APPROVED=yes` | Ansible's recap with `failed=0`; the role `penpot` (not a superuser) and the database `penpot` created on the first run, `ok` on later ones. No extension |
| 4 | Garage key and bucket | `scripts/secrets.py run /garage -- make garage-buckets-plan`, then `… make garage-buckets-apply GARAGE_APPLY_APPROVED=yes`, then the plan again | the plan lists `key penpot-assets: would create; its secret goes to /penpot as PENPOT_ASSETS_ACCESS_KEY_ID and PENPOT_ASSETS_SECRET_ACCESS_KEY` and the bucket `penpot-assets` with `read, write` for that key; `bucket penpot-assets: would set the quota to {"maxSize": 21474836480, "maxObjects": null}` (20 GiB, a starting value); after the apply the plan prints `Garage matches services/garage/buckets.yaml` (exit 0) |
| 5 | Authentik | `make authentik-secrets AUTHENTIK_SECRETS_APPROVED=yes`, then `scripts/secrets.py run /authentik /postgresql -- make authentik-deploy AUTHENTIK_DEPLOY_APPROVED=yes` | `SSO_PENPOT_CLIENT_SECRET` created in `/authentik`; the deploy ends with every blueprint applied, `Homelab - Penpot` among them; the application `penpot` and the group `penpot-users` exist |
| 6 | DNS | `scripts/secrets.py run /dns -- make dns-configure-plan`, then `scripts/secrets.py run /dns -- make dns-configure DNS_CONFIGURE_APPROVED=yes` | before: only `penpot.doku-lab.net` differs between `ansible/vars/dns.yml` and what `dig @192.168.0.70` / `@192.168.0.71` answer; after: `dig +short penpot.doku-lab.net @192.168.0.70` prints `192.168.0.45`, the same at `.71` |
| 7 | Argo CD project | `make argocd-access ARGOCD_ACCESS_APPROVED=yes` | `appproject.argoproj.io/platform configured`; `kubectl --context doku-lab -n argocd get appproject platform -o jsonpath='{.spec.sourceRepos}'` lists `https://helm.penpot.app`. From the main checkout only: the file holds every project's whole list |
| 8 | **Compatibility check** (PostgreSQL 18, Valkey 9.1), disposable | `make penpot-compat PENPOT_COMPAT_APPROVED=yes` (no store path: every value is generated for the run) | Ansible's recap of the creation with `failed=0`; `secrets penpot-secrets penpot-database penpot-valkey applied in penpot-compat (throwaway values)`; both rollouts succeed (the backend within 10 minutes: it runs every migration); `valkey_version:9.1.3`; `connected_clients:` at least 2; the backend's log lines about migrations with no `error`; `penpot-compat: PASS, …`; then `the backend's log is in .local/penpot-compat/…` and `namespace penpot-compat removed, database and role penpot_compat dropped`. See [below](#the-compatibility-check) |
| 9 | First sync | `scripts/secrets.py run /penpot /postgresql /authentik -- make penpot-deploy PENPOT_DEPLOY_APPROVED=yes`, then `make penpot-status` | the preflight line, `secrets … applied in penpot`, the application created, then Argo CD's wait reports `Synced Healthy`. `penpot-status`: `application penpot: Synced Healthy`; backend, frontend, exporter, mcp and valkey `1/1`, admin console `0/0`; `sign-in page: HTTP 200`; `backend readiness (/readyz through the route): HTTP 200` |
| 10 | Local administrator | `scripts/secrets.py run /penpot -- make penpot-admin PENPOT_ADMIN_APPROVED=yes PENPOT_ADMIN_EMAIL=<address>`, with an address **no Authentik account holds** ([why](#the-administrators-address)) | `pod/penpot-admin-once created`, `pod/penpot-admin-once condition met`, then `penpot-admin: create done for the local administrator; the one-off pod is removed` (the address is not printed). Signing in with that address and the password from `/penpot` opens the dashboard |
| 11 | A person's first OIDC sign-in | the operator, in a browser: *OpenID* on the sign-in page, with an account in `penpot-users`; then `scripts/secrets.py run /authentik -- make sso-check SSO_APPLICATIONS=penpot` | the browser lands on the dashboard with a new profile; `sso-check` prints the profile's address for `penpot`. A team invitation of that address from the administrator's team adds them at once ([onboarding](#a-new-person)) |
| 12 | Assets survive a restart | upload an image to a file, `kubectl --context doku-lab -n penpot rollout restart deployment/penpot-backend`, reload the file | the image is still there; `make garage-buckets-plan` still clean |
| 13 | Dashboard card | Argo CD syncs the application `homepage` from main (card, status line) | card *Penpot* in *Services*, status line green (`/readyz`) |
| 14 | Monitoring | `scripts/secrets.py run /switch /garage -- make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes` (the probes, `infrastructure.alloy`); `scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes` (the rule `PenpotMetricsMissing`); the scrape (`cluster.alloy`) arrives with the application `monitoring` from main | Grafana: `probe_success` for `penpot` and its `/readyz` is 1; `up{job="penpot"}` is 1; accessibility dashboard shows the name as declared |
| 15 | Resource use | `make penpot-status` (`top pods`), a day later | below the limits; adjust the requests in `values.yaml` and `requests_mib` in `services/scheduling/placement.yaml` together if not ([resources](#resources)) |

### The compatibility check

The operator's condition before the first sync (#695): Penpot 2.20.0's migrations and start-up must be validated
against the shared PostgreSQL 18 and against Valkey 9.1 (upstream tests 8.1) on disposable resources.

- **The database.** A role and a database `penpot_compat`, created on the primary for the check by
  [`ansible/playbooks/penpot-scratch-database.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/penpot-scratch-database.yml) (the access of
  `make postgresql-configure`: the members' local socket) and dropped at its end, pass or fail. The role is an
  application login, so the existing rule `hostssl sameuser +app` admits it to its own database only; no `pg_hba`
  change. Its password is generated for the run and never stored. The target refuses any other database name: the
  database `penpot` is never touched, and the first sync (step 9) runs the migrations on it, empty.
- **What runs in the cluster.** The chart's backend Deployment rendered with our values, turned into a one-off by
  [`scripts/penpot-oneoff.py`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/scripts/penpot-oneoff.py) `compat`, in the namespace `penpot-compat`, with its own
  copy of the Valkey from `access.yaml`. It reads three Secrets with throwaway values (secret key, database, Valkey);
  no Garage key and no OIDC client reach that namespace. Assets go to local storage, there is no service account, and
  the pod is ready when `/readyz` answers.
- **At the end, pass or fail**: the backend's log is saved to `.local/penpot-compat/backend-<time>.log`, the namespace
  is removed (no restart loop stays against the shared PostgreSQL), then the database and the role are dropped. If the
  drop itself fails (the members unreachable at that moment), the target says so and exits 1:
  `make penpot-compat-drop PENPOT_COMPAT_APPROVED=yes` drops them later.
- **On a FAIL**: read the saved log, record the failure on #683, and do not run step 9.

## Upgrade

Renovate proposes the chart (in `services/argocd/apps/penpot.yaml`, with the Makefile pin in the same branch) and the
five images as **one** pull request (group *Penpot images*, `renovate.json`). Backend, frontend, exporter, MCP server
and admin console are one release, and the MCP plugin warns on a version mismatch. Before merging:

1. Read the release notes of every version in between (`CHANGES.md` upstream) for migrations, flags that changed and
   removed settings. Check the chart's `values.yaml` diff for renamed keys.
2. `make penpot-render`, then `make penpot-check`, and commit the new fixture with the change. A changed rendering
   shows exactly what moves.
3. Make sure the database has a recent backup (pgBackRest, [backup and recovery](/docs/architecture/backup-and-recovery)).
   Migrations run when the new backend starts, and there is no way down except a restore.
4. Merge. Argo CD syncs, the backend runs its migrations at start-up, then `make penpot-status`.

When the release notes name new PostgreSQL or Valkey requirements, run `make penpot-compat` on the branch with the new
pins before merging: it runs the new version's migrations on a fresh disposable database, never on `penpot`. It proves
the start-up on our versions, not the migration of the existing data; the backup of step 3 is the way back for that.

## Resources

Requests are low to fit the compute slot's budget (`services/scheduling/placement.yaml`, 2208 MiB for this
application). Limits are what a burst (an export, an import of a large file) may take. The exporter's figures are the
operator's decision on #724 (#736), made once NetBox and Windmill left k3s-server-02:

| Component | Requests | Limits |
|---|---|---|
| backend | 1 Gi | 3 Gi (heap `-Xms512m -Xmx1792m`) |
| exporter | 1 Gi | 2 Gi |
| frontend | 64 Mi | 256 Mi |
| MCP server | 64 Mi | 256 Mi |
| Valkey | 32 Mi | 192 Mi (maxmemory 128 MB, `noeviction`) |
| admin console | 0 replicas | — |

One replica each: an update or a node failure makes Penpot unavailable for a minute.

### Backend heap

The backend's heap is set explicitly through `JVM_OPTS` (`backend.extraEnvs`; the image's `run.sh` appends it to the
`java` command). Without it the JVM takes a quarter of the container limit: 512 MiB at 2 GiB. A save decodes the file,
applies the changes, validates and re-encodes the whole file in memory, so large saves on a large file then failed with
`java.lang.OutOfMemoryError: Java heap space`, which the client sees as HTTP 500 on `update-file`, a read-only editor
and lost pending changes (#754, 2026-12-22). The container was never short of memory: this is not a kernel OOM kill.

- Check the effective heap in the running process, not in the values:
  `kubectl -n penpot exec deploy/penpot-backend -- jcmd 1 GC.heap_info` and `jcmd 1 VM.flags` (`MaxHeapSize`).
- The limit is the heap plus what the JVM uses outside it (about 0.7 GiB observed) plus a margin; `tests/penpot.py`
  refuses a limit with less than 768 MiB above `-Xmx`. Raise both together.
- Never add a heap dump on OutOfMemoryError: a dump holds design content.

### Exporter settings

Read these before raising the exporter's memory again: they decide how much of it an export can use. Every one is an
environment variable of the exporter (Penpot 2.20.0, `exporter/src/app/config.cljs`), settable through the chart's
`exporter.extraEnvs` (chart 1.17.0). None is set here: the values below are the defaults, as the exporter's log
shows them at start (`headless wasm export available, workers=2, image-cache-size=134217728`, the browser pool's and
the render worker pool's options).

| Variable | Default | What it bounds |
|---|---|---|
| `PENPOT_BROWSER_POOL_MAX` | 5 | Headless Chromium instances at once, the largest consumer of memory |
| `PENPOT_BROWSER_POOL_MIN` | 0 | Instances kept when idle. An idle instance is closed after 10 s (fixed in the code) |
| `PENPOT_WASM_WORKER_POOL_MAX` | 2 | Render workers (threads, each with its own render-wasm module), raised to 1 if lower |
| `PENPOT_WASM_WORKER_POOL_MIN` | 1 | Render workers kept. An idle one is closed after 300 s (fixed in the code) |
| `PENPOT_WASM_WORKER_IDLE_TIMEOUT` | 300 (seconds) | How long a render may report nothing before its worker is presumed wedged and terminated. This is the watchdog, not the pool's idle time |
| `PENPOT_WASM_WORKER_IMAGE_CACHE_SIZE` | 134217728 (128 MiB) | Image store of each render worker, trimmed to this between requests |
| `PENPOT_EXPORTER_MAX_CONCURRENT_JOBS` | 4 | Export jobs running at once |
| `PENPOT_EXPORTER_MAX_JOBS_PER_PROFILE` | 2 | Export jobs running at once for one person |
| `PENPOT_EXPORTER_QUEUE_MAX` | 64 | Jobs waiting. Beyond this, new jobs are refused |
| `PENPOT_EXPORTER_JOB_TTL` | 3600 (seconds) | How long a job's record is kept |

At worst, memory grows with the browser instances and render workers in use at once, plus each worker's image store.
Lowering `PENPOT_BROWSER_POOL_MAX` or `PENPOT_EXPORTER_MAX_CONCURRENT_JOBS` bounds it without more memory, at the cost
of exports waiting in the queue.

### Memory: heap or container

The backend is one JVM in one container, and its memory can run out in two places (#754, #758):

| | The JVM's heap is full | The container reaches its memory limit |
|---|---|---|
| Bound | the heap's maximum (`-Xmx`, inside the container) | the container's limit (cgroup `memory.max`) |
| What happens | `java.lang.OutOfMemoryError`; requests fail with HTTP 500, saves (`update-file`) first; the container keeps running | the kernel kills the JVM; the container restarts (last state `OOMKilled`) |
| Seen by | `PenpotHeapAfterGCHigh` (the heap's floor over 15 minutes, what the collections cannot free, above 85 % of its maximum), `PenpotBackendOutOfMemory` (the log line), `PenpotBackendUnexpectedError`, `PenpotSaveFailed` | `PenpotBackendNearMemoryLimit` (working set above 90 % of the limit), then the generic `PodContainerRestarted` (reason `OOMKilled`) and `ContainerOomKilled` |
| Remedy | a larger heap within the limit, or the cause of the growth ([backend heap](#backend-heap)) | a larger limit, or a smaller heap: the limit holds the heap plus what the JVM uses outside it ([backend heap](#backend-heap)) |

Both show on Grafana's Kubernetes board, row "Penpot backend": the heap (used, committed, maximum, after each pool's
last collection), non-heap use, the container's working set against its limit, the share of time spent collecting,
update-file's average time and the saves, changes and handler errors per minute. The series come from the backend's
own `/metrics` (`simpleclient_hotspot` 0.16.0, registered by Penpot 2.20.0). Penpot records no HTTP status per RPC
method, so a failed save is found in the logs: read them in Loki through Grafana's Explore, with the selector each
alert's summary gives, not in the pods' raw logs while #742 is open (the Valkey credential appears there; Loki's copy
is redacted). `PenpotBackendUnexpectedError` counts the backend's
`app.http.errors` lines with `hint="unexpected error"` (any request answered 500: the line does not name the method,
so a save from the editor shows only this way). `PenpotSaveFailed` counts the MCP server's "Changes could not be
saved" (an agent's save). `PenpotBackendOutOfMemory` counts `OutOfMemoryError`, which the backend logs on the lines
after its error report. These patterns were checked against the line shapes #754's diagnosis read in Loki (logger,
hint, exception and the MCP server's message with `update-file` and `:status 500`), not against complete copied
lines. `PenpotBackendCPUThrottled` reports the processor limit holding the backend back (over a quarter of the 100 ms
periods for 15 minutes), which slows saves and collections.

### Persistence check

`scripts/secrets.py run /penpot -- make penpot-persistence-check PENPOT_PERSISTENCE_APPROVED=yes`
(`scripts/penpot-persistence-check.py`). It signs in as the test identity with `PENPOT_MCP_TEST_EMAIL` and
`PENPOT_MCP_TEST_PASSWORD`, the names under `/penpot`. The restore exercise's `PENPOT_RESTORE_TEST_EMAIL` and
`PENPOT_RESTORE_TEST_PASSWORD` are taken when that pair is unset, one pair whole, and neither value is printed. The check is
a bounded, repeatable run of saves on the live instance, to tell whether the backend persists the editor's work and
what that costs its heap. `scripts/penpot-persistence-forward.sh` opens the port-forward to the backend's Service
on a local port that kubectl chooses and holds on 127.0.0.1, and starts the check only once kubectl has reported that
port, the forward is alive and the backend's `/readyz` answers 2xx through it. No port is fixed in advance that
another process on the workstation could already hold and receive the test identity's password; a forward that dies
stops the target with kubectl's own output. The check signs in as the test identity, creates a team
`persistence-check <UTC time>` with one file, and touches nothing else (every id it uses is one it created and
recorded in `.local/penpot-persistence/state.json`; a team of that name left from an earlier run stops it).

| Step | Saves | Changes |
|---|---|---|
| small saves, one shape each | 20 | 20 |
| one large batch: a board with 400 shapes | 1 | 401 |
| 10 components (main board and a shape), then 30 instances | 2 | 90 |
| 10 boards with 5 shapes, a flex layout on each, then its direction changed | 3 | 80 |
| 5 boards of 40 shapes in one save | 1 | 205 |
| the same, one board per save | 5 | 205 |
| a board growing by 100 shapes per save | 5 | 501 |
| reopen: get-file at the last revision, get-page with every shape | | |

Bounds, fixed in the script and its test: 2000 changes, 16 MiB sent in all and 2 MiB per save, 2000 shapes in the
file, 15 minutes for the whole run (samples and reopen included, the deletion excepted; one call may overrun by its
own timeout), one second between saves, one save at a time. The first answer other than 200 (or 204, a success without
a body), or no answer, stops it, with the HTTP status and Penpot's error type and code; that failure is printed even
when the sample after it fails.
Revisions (Penpot 2.20.0, `files_update.clj`): `update-file` answers with the revision the save was based on and
stores the file at the next one, so each save is sent at the file's current revision and a new file is at revision n
after n saves. A save answered with another base revision (another writer, or a repair, which adds two), a change
rejected, or a reopen at any other revision fails the run.
Before the first step and after each one it reads, from the backend
pod, the heap used and committed, the heap after a requested collection (`jcmd` `GC.heap_info`, `GC.run`, `VM.flags`
only; never a heap dump), the collectors' count and time (the backend's `/metrics`), the container's working set and
the node's available memory. The table holds counts, sizes and durations; no shape name, content or credential. At
the end it deletes its team, which deletes the team's project and file with it; it never deletes a file on its own.
Penpot deletes softly: the team, its file and the test shapes stay in the database, marked deleted, until Penpot's own
garbage collection removes them. If the deletion fails, the state file keeps the team and
`make penpot-persistence-cleanup PENPOT_PERSISTENCE_APPROVED=yes` deletes it. It deletes only teams the state file
records that the test identity still has under the check's name; one already gone counts as done, and one under
another name is left alone and reported. Each requested collection pauses the backend briefly (eight in a run): run it at a
quiet time. Not verified until the lead's first run: that 2.20.0 accepts the transit the check builds (its offline
test decodes it against the schema's required attributes), the backend image's `jcmd` (the module `jdk.jcmd` is in
its runtime) and the format of `GC.heap_info` for the collector in use.

## Integrations

- **Homepage**: card *Penpot* in *Services*, status line from `/readyz` (`services/homepage/metrics/sources.json`).
- **Accessibility**: `penpot.doku-lab.net` in `ansible/vars/dns.yml` with `access: page` and the machine path
  `/readyz`. Its probes are generated into `services/observability/infrastructure.alloy`.
- **Monitoring**: the backend's own `/metrics`, scraped inside the cluster with a short keep-list
  (`services/observability/cluster.alloy`). The alert `PenpotMetricsMissing` covers the loss of that scrape. A component
  without a replica fires `WorkloadReplicasUnavailable`; the page and `/readyz` not answering fires
  `AccessNotAsDeclared`.
- **NetBox**: nothing to register. Applications in k3s are not NetBox objects, and the address the name answers
  (`192.168.0.45`, the cluster's ingress) is already recorded.
- **Renovate**: the chart pin and the five images (group *Penpot images*); the Valkey moves with NetBox's.

## Backup and recovery

The storage policy ([backup and recovery](/docs/architecture/backup-and-recovery#storage-policy)) applies: durable
copies land on TrueNAS, `backup-pool` mandatory, never on a Proxmox compute node.

### What is copied, where, how often

| Data | Mechanism | Schedule | Retention | Where the bytes are | Recovery point |
|---|---|---|---|---|---|
| Database `penpot` (profiles, teams, projects, the file data: `fileDataBackend: db`) | the shared cluster's pgBackRest ([PostgreSQL backups](/docs/guides/postgresql-backups)) | full on Sunday, differential the other days at 04:15; WAL continuously, at least every 15 minutes while anything is written | two full backups and everything between (`pgbackrest_retention_full: 2`): any point of the last 7 to 14 days | Garage bucket `doku-pg-backup`, encrypted, on the NAS's single NVMe disk (`fast-pool`) | 15 minutes |
| Assets, Garage `penpot-assets` (uploaded images, fonts, thumbnails) | CronJob `penpot-assets-copy` ([`services/penpot/assets-backup.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/penpot/assets-backup.yaml)): `rclone sync` with the read-only key `penpot-assets-read` into `current/`, every object it removes or replaces moved to `removed/<UTC time>/` | hourly at :20 (UTC); the check `penpot-assets-verify` daily at 04:40 | `current/` mirrors the bucket; `removed/` 35 days (below) | dataset `backup-pool/backups/penpot-assets` (quota 25 GiB, #743) on the NAS's single USB disk, over NFS (the three k3s nodes only, every user squashed to `nobody`), mounted soft through the PersistentVolume `penpot-assets-copy` | 1 hour |
| Secrets (`PENPOT_SECRET_KEY` above all, the Valkey and administrator passwords, the Garage keys) | Phase `/penpot`; Phase's own database is in the pgBackRest backup | with every change | Phase's | Phase, and its database in `doku-pg-backup` | — |
| Valkey, the pods' `emptyDir` volumes | nothing to copy: coordination and caches only | — | — | — | — |

**Why 35 days for `removed/`**: pgBackRest expires the oldest full backup only after a new full succeeds. With
`pgbackrest_retention_full: 2` and a full every Sunday, the oldest recovery point is about 14 days old when every full
succeeds, about 21 days after one failed full, 28 after two; 35 days covers three failed fulls in a row (the backup
alerts fire long before). Past that, a database recovery point can be older than the oldest `removed/<time>/`, and the
pair no longer fits (the rule below).

**Capacity** (the operator's modified option A on #743: 25 GiB, 50 before): the quota holds the bucket once at its own
quota of 20 GiB (`current/`) plus 5 GiB of objects removed or replaced within 35 days (`removed/`). It does **not**
hold the full 35 days of removals of a full bucket: a bucket of 20 GiB rewritten once would need 40 GiB. Penpot
rewrites nothing and the source held 29 objects, under 1 MiB, on 2026-12-21, so the margin is wide today. Past the
quota the copy's writes fail and the run fails (`PenpotAssetsCopyStale` after three hours); the bucket and Penpot are
not affected, and the next run prunes `removed/` past its 35 days before it syncs, so the copy resumes once room is
back. What warns first: `TrueNASQuotaFilling` at 80 % (20 GiB, the bucket full once), and `PenpotAssetsRemovedLarge`
when `removed/` holds more bytes than the bucket and more than 1 GiB (each run sends both sizes; the floor keeps
a small bucket quiet, where deleting one project would otherwise make `removed/` the larger for 35 days). Then: find why so much was removed
(`PenpotAssetsRemovalsHigh`, the Job's log), and if the removed objects must be kept, raise the quota in
`services/truenas/storage.yaml` (a decision under the ceiling of #726). The bucket's quota stays 20 GiB and `removed/`
keeps 35 days. Before the apply that lowers the quota, the lead reads the dataset's consumption (`used`, which counts
`removed/` and any snapshot): `make truenas-storage-plan` refuses a quota below it and then writes nothing. The marker
stays valid: only its first writing compares the size with the quota.

**Nothing live depends on the copy** ([placement policy](/docs/architecture/data-services#placement-policy)): checked
on the cluster on 2026-12-22 by the lead, only the pods of `penpot-assets-copy` and `penpot-assets-verify` mount the
claim `penpot-assets-copy` (and, once each, the marker Job and the restore exercise's own read-only volume); the
backend, frontend, exporter, MCP and Valkey mount nothing from it. The PersistentVolume declares the `soft` mount
option ([`services/storage/backup-copies.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/storage/backup-copies.yaml)); the options in effect on
a node were not read.
Penpot's production assets are in Garage on `fast-pool`. An outage of `backup-pool` fails the copy and its check
(`PenpotAssetsCopyStale`, `PenpotAssetsVerifyStale`), never Penpot. `tests/backup-coverage.py` keeps it so: a
workload that mounts `backup-pool` without being a listed backup or recovery job fails it.

The coverage row and the list of data without a copy outside `backup-pool` are in
[backup and recovery](/docs/architecture/backup-and-recovery).

### Putting the copy in place

The lead, after the merge, in this order (each target refuses without its approval):

1. `scripts/secrets.py run /truenas -- make truenas-storage-plan` lists `backup-pool/backups` and
   `backup-pool/backups/penpot-assets` (quota 25 GiB, owner 65534:65534 0700) and the NFS share for the three k3s nodes
   (192.168.0.40, .41, .42) to create; then `… make truenas-storage-apply TRUENAS_STORAGE_APPROVED=yes` and the plan
   again (clean).
2. `scripts/secrets.py run /garage -- make garage-buckets-plan` lists `key penpot-assets-read: would create` and its
   `read` grant on `penpot-assets`; `… make garage-buckets-apply GARAGE_APPLY_APPROVED=yes` writes the key to `/penpot`.
3. `scripts/secrets.py run /penpot /postgresql /authentik -- make penpot-secrets PENPOT_SECRETS_APPROVED=yes`: the last
   line now names `penpot-assets-read`.
4. Argo CD syncs the application `storage` (the PersistentVolume `penpot-assets-copy` of
   [`services/storage/backup-copies.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/storage/backup-copies.yaml): cluster-wide, so not in Penpot's
   project) and the application `penpot` from main (it includes `assets-backup.yaml`, with the claim that binds it:
   `kubectl --context doku-lab -n penpot get pvc penpot-assets-copy` shows `Bound`); `make observability-configure`
   (its usual store paths) loads the new rules.
5. **The marker**, at once (until it exists every copy run is refused and fails):
   `make penpot-assets-copy-init PENPOT_ASSETS_COPY_INIT_APPROVED=yes`. A one-off Job
   ([`assets-copy-init.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/penpot/assets-copy-init.yaml)) mounts the claim and writes the empty file
   `.penpot-assets-copy` only when the mounted filesystem's size is the dataset's quota (25 GiB within 1 %: the child
   dataset is what is mounted, not the parent's directory, which reports the pool's terabytes) and the directory is
   empty; the last line says `the marker is in place`. The script refuses every mode (copy, verify, restore) in a
   directory without it: an empty mount point or another dataset is never written to, nor read as the copy. After a
   dataset is recreated, run the target again; never write the marker by hand elsewhere.
6. After the next :20, `kubectl --context doku-lab -n penpot logs job/<the penpot-assets-copy job>`: `source N objects,
   copy 0`, then `done: 0 objects removed or replaced …`, and no `WARNING: the run's figures could not be sent` line.
   That the push from the namespace `penpot` reaches the metrics store: the series
   `homelab_penpot_assets_copy_source_objects{job="penpot-assets-copy"}` has a sample in VictoriaMetrics (Grafana's
   Explore, or `curl -s 'http://192.168.0.55:8428/api/v1/query?query=homelab_penpot_assets_copy_source_objects'` from the
   workstation) with the run's object count; if not, the Job's log names the failure and
   `PenpotAssetsCopyFiguresMissing` fires four hours later. The next day, the verify job's last line: `every object
   older than 90m is in the copy …`.

### Requirements, one by one

| Requirement | How the design answers it |
|---|---|
| A deleted object | the next run moves it from `current/` to `removed/<time>/`; kept 35 days, pruned at the start of a run that passed the guards (never by a refused one) |
| An overwritten object | Penpot never rewrites an object under its id (below); if one changed anyway, its size or modification time differs and the old version moves to `removed/<time>/` like a deletion |
| An interrupted transfer | rclone writes to `<name>.<random>.partial` and renames it when complete; the next run removes leftover `.partial` files first and copies the object again. rclone removes nothing in a run that met an error |
| An object created and deleted between two runs | **not copied**: it lived less than an hour and is lost with the bucket. The recovery point of the assets is one hour |
| Integrity | `penpot-assets-verify` daily: `rclone check --one-way` compares size and MD5 (the bucket's ETag) of every object older than 90 minutes with `current/`; a difference fails its Job (`PenpotAssetsVerifyFailed`). An object uploaded in parts has no MD5 ETag and is compared by size only (not verified against Garage yet) |
| Consistency with a PostgreSQL recovery point | the rule below; the 35 days of `removed/` cover pgBackRest's window (`pgbackrest_retention_full: 2`, a weekly full: 14 days, longer while fulls fail; above) |
| Destination full | each run prunes expired `removed/` first, then syncs; rclone's writes fail, the Job fails, `PenpotAssetsCopyStale` after three hours; `TrueNASQuotaFilling` (80 %) and `TrueNASQuotaNearlyFull` (90 %) fire before, from the exporter's `truenas_dataset_*` of the dataset |
| Source unavailable | the listing fails: the script refuses before `rclone sync` runs (exit 3), nothing is touched, `PenpotAssetsCopyStale` follows |
| Source unexpectedly empty or shrunken | refused before anything is written: a source that lists nothing while the copy holds objects, or (from 20 objects in the copy) more than 20 % fewer objects than the copy; `--max-delete` (a fifth of the copy, at least 20) bounds a run's removals again, the run failing at the bound; and a removal is a move into `removed/`, kept 35 days. The guard compares one run with the copy, so a source shrinking a little at every run passes each time: each run sends how many objects it moved to `removed/`, and `PenpotAssetsRemovalsHigh` fires on 20 or more in a day that are also more than a tenth of the copy. Below 20 objects in the copy no bound applies (a small copy can shrink to anything but empty). `tests/penpot.py` runs the script against a stand-in rclone, under dash and busybox, the shrink below 20 and the `--max-delete` stop included |
| Destination unavailable | the volume does not mount, the pod does not start, the Job fails at its deadline (40 minutes): `PenpotAssetsCopyStale`. The NAS stops answering while mounted: the mount is **soft** (`timeo=100,retrans=3`, the PersistentVolume's `mountOptions`), so an NFS operation fails with an I/O error after a minute or two of tries instead of blocking (over TCP each retry waits longer: 10, 20, 30 s and so on); rclone fails, the pod ends at its deadline instead of staying `Terminating` beside the next hour's Job. Mounted but not writable, absent, or without the marker: the script refuses. `TrueNASPoolUnhealthy` covers `backup-pool` itself |
| Space for the restore exercise's database | `penpot-scratch-database.yml` loads the dump on the live cluster only after every member has more free space on its data disk (`patroni_data_mount`) than 10 times the dump plus 2 GiB (the primary: 11 times, for the dump's copy), checked once over every member's figure: a member that did not answer or lacks the room refuses the load for all (the play stops at the first failure, `any_errors_fatal`), since every replica receives the database by streaming; then the primary again after the copy, before `pg_restore` |

### Shared failure domains

- **The NAS's NVMe disk** (`fast-pool`) holds the live assets **and** the PostgreSQL repository. Losing it loses every
  database backup and the live bucket; the assets survive on `backup-pool`, the live database on doku-pg.
- **The NAS's USB disk** (`backup-pool`) holds the assets copy (and PBS's datastore). It dropped off the bus twice
  during rack work (2026-12-19/20). Losing it loses the copy, not the live assets.
- **The whole NAS** (both pools are in one chassis): the live assets, their copy and the database backups together.
  **Nothing of Penpot leaves the site**; there is no off-site copy.
- **Phase**: the secret key is needed for a restore; Phase is recovered from the same PostgreSQL backup (and its
  bootstrap paths from the recovery bundle, ADR-004).
- **k3s**: the copy runs there. While k3s is down no copy is made, and Penpot itself is down, so no assets arrive.

### Database and assets: which pairs fit together

Penpot 2.20.0 never rewrites an object in the bucket under its id: `put-object!` (`app/storage.clj`) always creates a new
one, and deduplication reuses only a live object. Objects leave the bucket only through a chain of daily jobs (all at
00:00, `main.clj`): `file-gc` marks unused file media (`tasks/file_gc.clj`, files unmodified for 2 days), `objects-gc`
removes those rows and touches the storage object (`tasks/objects_gc.clj`), `storage-gc-touched` marks it deleted once
no reference remains and it was touched at least 2 hours earlier (`storage/gc_touched.clj`), `storage-gc-deleted`
deletes the bytes (`storage/gc_deleted.clj`). Files, projects, teams and fonts are first soft-deleted for 7 days
(`deletion-delay`). So an object can leave the bucket a little over 2 hours after the database stopped referring to it.

**The rule:** a database restored to the point T fits an assets copy taken at C when C is later than T and the copy
still holds every object removed from the bucket between T and C. With this copy: `current/` plus every
`removed/<time>/` from T onwards (the restore mode does exactly that, newest first, so the version T saw is written
last). What breaks it: a recovery point later than the last successful copy (newer images are missing), removed objects
pruned before the recovery point (older than 35 days), a copy that deletes what the bucket deleted, and the flag
`tiered-file-data-storage` (off here: with it the file data itself would move into the bucket).

### Monitoring

- **Database**: the PostgreSQL backup alerts (stale or failing backups and WAL archiving,
  [PostgreSQL backups](/docs/guides/postgresql-backups)).
- **Assets copy** (`services/observability/alerts.yml`, group `penpot`, from kube-state-metrics):
  `PenpotAssetsCopyStale` (no successful copy for 3 hours: three schedules), `PenpotAssetsVerifyStale` (no successful
  check for 26 hours), `PenpotAssetsVerifyFailed` (a failed check, while its Job is kept: delete it once understood),
  `PenpotAssetsCopySuspended` (a CronJob suspended for a day), `PenpotAssetsCopyUnobserved` (no series of either
  CronJob once Penpot runs), `PenpotAssetsRemovalsHigh` (from the figures each copy run past its guards sends to
  VictoriaMetrics' import API, also a run that failed or stopped at `--max-delete`: at least 20 objects moved to
  `removed/` in a day, and more than a tenth of the copy; a send that fails is a warning in the Job's log, never a
  failed copy), `PenpotAssetsCopyFiguresMissing` (no figure for 3 hours plus 1 once Penpot runs: the push fails, or no
  run passes its guards; meanwhile `PenpotAssetsRemovalsHigh` cannot fire), `PenpotAssetsRemovedLarge` (`removed/`
  holds more bytes than the bucket, and more than 1 GiB, for an hour: the 25 GiB quota is the bucket once plus 5 GiB, #743). The dataset's
  fill: `TrueNASQuotaFilling` (80 %) and `TrueNASQuotaNearlyFull` (90 %); the pool's health:
  `TrueNASPoolUnhealthy`.

### Recovery procedure

The restore exercise below is this procedure on throwaway names; it is the rehearsal and its numbers are the
expectations. On the live names every step is an operator-approved operation (it replaces the database `penpot` and
writes to the bucket `penpot-assets`).

1. **Secrets**: `/penpot` must hold the `PENPOT_SECRET_KEY` of the backup's time (it signs sessions and tokens); recover
   Phase first if it is gone.
2. **Database**: restore the cluster's backup into a disposable VM and dump `penpot` from it
   (`make postgresql-restore-drill … POSTGRESQL_RESTORE_DUMP_DATABASE=penpot POSTGRESQL_RESTORE_DUMP_DEST=<.local path>`,
   with `POSTGRESQL_RESTORE_TARGET` for a point in time). With the operator's approval: stop Penpot (Argo CD
   application suspended, the backend scaled to 0), recreate the database `penpot` empty, load the dump with
   `pg_restore --no-owner --role=penpot`, start Penpot again. A lost cluster is recovered as a whole instead
   ([PostgreSQL backups](/docs/guides/postgresql-backups)).
3. **Assets**, with Penpot stopped: suspend the CronJob `penpot-assets-copy` first (it would otherwise mirror a
   rebuilt, partly filled bucket over `current/`; its guard refuses an empty source, not a partly filled one). Recreate
   the bucket if needed (`make garage-buckets-apply`). The copy's script restores in its restore mode, but refuses
   `penpot-assets` as a target by design: the live restore is a one-off Job made from the copy template of
   `services/penpot/restore-copy.yaml` with the namespace, target bucket and Secret changed to Penpot's own, reviewed and
   approved as its own operation. Its last argument is the database's recovery point T (UTC `YYYY-MM-DDTHHMMSSZ`);
   without one, `current/` alone comes back (right with the newest database). Resume the CronJob once Penpot runs.
   **The objects' types come from the restored database, not from the copy.** A file on the copy keeps an object's
   bytes but not its `Content-Type`, and Penpot serves each asset with the type the bucket holds (2.20.0 sets it at
   upload from `storage_object.metadata`, and sets no other object metadata: cache headers come from the backend's
   answer, the bucket name stays in the database). The restore mode therefore refuses to run without `CONTENT_TYPES`,
   a file of `<type><TAB><object path>` lines. Read them from the restored `penpot` with the `content_types` query of
   [`ansible/playbooks/penpot-scratch-database.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/penpot-scratch-database.yml) (it reads both of
   Penpot's metadata encodings). `scripts/penpot-restore.py copy-job copy <inventory>` turns them into the file, as the
   `content-types` entry of the script's ConfigMap. Each object is uploaded with its type; one the database does not
   type keeps rclone's guess (`application/octet-stream`), and the Job's log counts both.
4. **Check** the files as the exercise does (API and browser).

### The restore exercise

`make penpot-restore-exercise` (the Makefile's comment lists every step): the database from pgBackRest through the
restore drill into the throwaway database `penpot_restore`; the assets into the throwaway bucket `penpot-restore` from
`PENPOT_RESTORE_ASSETS_FROM`:

- `copy` (the default): the copy on `backup-pool`, its NFS export mounted **read-only** and soft through the
  PersistentVolume `penpot-restore-copy` and its claim (the exercise deletes the volume after the namespace; deleting
  it removes nothing on the NAS), the copy's own script in restore mode (the copy template of [`services/penpot/restore-copy.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/penpot/restore-copy.yaml); no key of
  the live bucket at all). `PENPOT_RESTORE_ASSETS_POINT=<UTC YYYY-MM-DDTHHMMSSZ>` adds what was removed since then;
- `bucket`: a read-only copy of the live bucket taken now with `penpot-assets-read`, for a run before the first copy
  exists. It proves the restore path, not the backup.

Then a throwaway Penpot in the namespace `penpot-restore` pointed at both with the live secret key, reached through a
port-forward only. It never writes to the database `penpot`, the bucket `penpot-assets`, the namespace `penpot` or the
copy ([`scripts/penpot-restore.py`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/scripts/penpot-restore.py) refuses those names and a writable export;
`tests/penpot.py` tests every refusal), and it removes everything at the end, pass or fail
(`make penpot-restore-cleanup` when that removal itself failed). A volume `penpot-restore-copy` left by an earlier run
is refused before anything starts, with that command: it keeps its old claim, and the new claim would wait in
`Pending` until the copy step's 30 minutes ran out.

**Before the run** (the lead):

1. With the test identity, in a dedicated test team (never an existing team or file), a synthetic file: two pages, a
   board with a few layers, two uploaded images, a component with two copies. Note its counts.
2. Wait until the backups hold it: the next differential (04:15), or WAL archiving (at most 15 minutes) with
   `PENPOT_RESTORE_TARGET` set to a time after the file was saved; and the next assets copy (:20) after the images were
   uploaded.
3. Write `.local/penpot-restore/expect.json`:
   `{"team": "<test team>", "file": "<synthetic file>", "pages": 2, "images": 2}` (the script checks those; boards,
   layers and copies are checked in the browser).
4. `make disposable-vm-up` (the drill's VM).

**The run**:

```
PENPOT_RESTORE_TEST_EMAIL=… PENPOT_RESTORE_TEST_PASSWORD=… \
scripts/secrets.py run /postgresql /penpot /garage -- make penpot-restore-exercise PENPOT_RESTORE_APPROVED=yes \
  DISPOSABLE_NAME=lab-disp-0N PENPOT_RESTORE_HOLD=yes
```

then `make disposable-vm-down`.

**What is checked, and how:**

| Check | How |
|---|---|
| The backup holds the file: the restored database has one file of that name, in the test team | the scratch playbook's inventory (SQL, read only) |
| The file opens, at the revision the database holds | API (`get-file`), the script |
| Its pages are there | API (`data.pages`), the script |
| Its images load from the restored bucket, at the recorded size, with an image type | API (`/assets/by-file-media-id/<id>` through the restored frontend), the script; the types come from the restored database (Recovery procedure, step 3) |
| Its boards and layers are there | browser: the layers panel matches the counts noted |
| A component and its copies keep their relation | browser: the component in the assets panel; selecting a copy shows its main component |
| The file is editable | browser: rename a layer, reload, the new name stays |

The API's JSON does not carry a page's objects in a form a script decodes reliably, hence the browser for the last three
(Playwright on the workstation, at `http://localhost:9001` while `PENPOT_RESTORE_HOLD=yes` waits).

**Measured** (the target prints each step's time and the total; recorded on #685):

| Step | Time (the lead's run of 2026-12-22, point in time 2026-12-21 23:45Z, 183 objects) |
|---|---|
| Database restored from pgBackRest and dumped | 310 s |
| Dump loaded into `penpot_restore` | 9 s |
| Assets restored into `penpot-restore` (source: copy) | 23 s, before the objects' types (one upload per type now) |
| Restored Penpot ready | 21 s |
| API checks | not reported separately |
| Total, cleanup included | 389 s |

That run found the images served as `application/octet-stream`: the restore did not set the objects' types yet (fixed:
step 3 of the recovery procedure). The browser checks wait for a run that passes.

**Expectations**: recovery point 15 minutes for the database, one hour for the assets (the last successful copy);
recovery time about the exercise's total plus the approvals and the stop and start of the live Penpot.

### Remaining limits

- One site, one NAS: the live assets, their copy and the database backups are in one chassis; `backup-pool` is a single
  USB disk. No off-site copy is designed.
- Assets uploaded and removed within the same hour are not copied.
- Whoever controls the cluster can delete the copy: the export admits the three nodes' addresses, and a pod leaves
  with its node's address, so **any pod of the cluster** that mounts the export (an inline `nfs` volume needs no
  PersistentVolume) writes to it as `nobody`, the copy's owner. Nothing is immutable: no ZFS snapshot task holds the
  dataset.
- The live restore of the assets (procedure step 3) has no target of its own; the exercise proves it on throwaway names.
- The browser checks are done by hand (Playwright), not by the target.

## Rollback

Before the first real use: delete the Argo CD application (`kubectl --context doku-lab -n argocd delete application
penpot`). With `prune: false`, the application's resources are not removed by Argo CD; delete the namespace `penpot`
afterwards. The database, the bucket, the Authentik application and the DNS answer stay until removed on purpose in
their own files. After real use, roll back a version only by restoring the database from before the upgrade (above).

## Deviations from the investigation

- **Requests** are lower than the investigation's starting points, to fit the compute slot's free budget. Measure at
  step 15.
- **No frontend probe.** The chart has no probe value for the frontend; the route's probe and `/readyz` stand in.
- **Machine path `/readyz`**, not `/api/`. `/readyz` answers without a session and checks the backend and its database
  through the frontend; a path under `/api/` that answers without a session was not established offline.
- **Garage quota 20 GiB**, a starting value (the lead's decision in review). With it the quotas take 80 of Garage's
  120 GiB; `tests/garage.py` now allows two thirds instead of half.
- **The OIDC client secret** is in `/authentik` with the other clients' (`make authentik-secrets` creates it,
  `make authentik-deploy` reads it there), not in `/penpot`.
- **The REPL for the local administrator** runs in a one-off pod instead of turning the flag on and off on the
  Deployment. The running backend never has it, and Argo CD sees no drift.
- **Pod hardening is the chart's own.** Every component runs as a non-root user (1001), with no privilege escalation
  and all capabilities dropped. Three things are not tightened:
  - **No `seccompProfile`.** The kubelet's default (`Unconfined`) applies. The chart passes `podSecurityContext`
    through as written, so `seccompProfile: {type: RuntimeDefault}` can be added for each component in `values.yaml`.
    That changes the rendering, so it is left for a change that renders again (`make penpot-render`).
  - **A writable root filesystem** (`readOnlyRootFilesystem: false`, the chart's default). The images were not tried
    read-only. The frontend's nginx and the exporter's browser usually write temporary files, so tightening this
    needs a test of each component with `emptyDir` volumes for those paths.
  - **The service-account token is mounted.** The chart's ServiceAccount `penpot` has no RBAC binding and the chart
    offers no value for `automountServiceAccountToken`, so the token grants only what an unbound account may do.

## Open items

- **Garage quota** of `penpot-assets`: 20 GiB to start with; raise it in `services/garage/buckets.yaml` when the
  usage approaches it.
- **Requests** measured after a day of use (step 15).
- **Not verified offline**:
  - the chart's `helm test` Pod `penpot-test-connection` (hook `test`, image `curlimages/curl:8.11.1` not pinned by
    digest; the chart has no switch for it): Argo CD is expected to leave a test hook out of the sync;
  - `manage.py` reading the password from standard input when no terminal is attached;
  - the key `redirect-uri` in `POST /api/auth/oidc` and `get-profile` in `scripts/sso-check.py`;
  - Cilium admitting the kubelet's probes under the default-deny policy;
  - the dashboard icon `penpot.png`.
- **Unattended MCP** (no person keeping a tab connected): #696. **The assets copy** (#685): its first live runs (the NFS mount from the k3s nodes, NFS
  version and the `nobody` mapping on TrueNAS, the MD5 comparison against Garage's ETags) and the restore exercise's
  measured times.
