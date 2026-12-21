---
id: GUIDE-penpot
title: "Penpot: access, onboarding without mail, invitations, lost access, deployment runbook, upgrade and rollback"
summary: "Penpot 2.20.0 on k3s (chart 1.17.0): shared PostgreSQL, Garage, own Valkey, Authentik OIDC, no SMTP; runbook with the compatibility check (#683)"
type: guide
status: current
importance: 3
created: 2026-12-20
updated: 2026-12-21
tags: [guide, penpot, k3s, argocd, postgresql, garage, valkey, authentik, oidc, mcp]
topics: [penpot, design, k3s, argocd, postgresql, garage, s3, valkey, secrets, sign-in, oidc, invitations, mcp, upgrade]
source_paths: [services/penpot/values.yaml, services/penpot/access.yaml, services/argocd/apps/penpot.yaml, services/authentik/blueprints/homelab-penpot.yaml, scripts/penpot-oneoff.py, ansible/playbooks/penpot-compat-database.yml, services/garage/buckets.yaml, ansible/vars/postgresql-apps.yml, tests/penpot.py]
related: [ADR-011, ADR-017, ADR-021, ADR-023, GUIDE-openproject, GUIDE-garage, GUIDE-penpot-project-onboarding]
---

# Penpot

`https://penpot.doku-lab.net` runs Penpot **2.20.0**, the open-source design and prototyping platform, on k3s from the
official chart `penpot` **1.17.0** (`https://helm.penpot.app`). Argo CD installs it and keeps it in sync
([`services/argocd/apps/penpot.yaml`](../../services/argocd/apps/penpot.yaml)) with the values in
[`services/penpot/values.yaml`](../../services/penpot/values.yaml). It is shared by the operator and the agents. Its
MCP server is deployed with it; how a project's agents use it is the [project onboarding](penpot-project-onboarding.md) guide (#684). The specification is the
[readiness investigation](../investigations/penpot-2-20-deployment-readiness-chart-1-17-mcp-and-data-services.md)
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
| Valkey | Deployment `penpot-valkey` in [`access.yaml`](../../services/penpot/access.yaml) | NetBox's pin, nothing persisted, a password; an exception until a central one exists (TASK-072) |
| database | `penpot` on the shared PostgreSQL (doku-pg), over TLS | profiles, teams and the file data (`fileDataBackend: db`) |
| assets | Garage bucket `penpot-assets` | images, fonts, thumbnails; the key may read and write this bucket only |
| route | IngressRoute `penpot`, `admin-lan` | the administration LAN and the cluster's pods; not public |

Everything else in [`access.yaml`](../../services/penpot/access.yaml): the namespace and the network policies. They deny
all ingress except Traefik to the frontend, traffic within the release, Alloy to the backend's metrics port, and the
backend, exporter, MCP server and the one-off administrator pod to Valkey.

## Access

- **People** sign in with **Authentik** (button *OpenID* on the sign-in page). The Authentik application `penpot`
  admits the groups `penpot-users` and `homelab-admins`
  ([blueprint](../../services/authentik/blueprints/homelab-penpot.yaml)). Penpot itself checks no role.
- **Public registration is closed** (`disable-registration`). A profile is created only by a person's first OIDC
  sign-in (`enable-oidc-registration`) or by the lead (`make penpot-admin`).
- **The local administrator** (ADR-017) signs in with an address and a password (`enable-login-with-password`).
  The password is `PENPOT_ADMIN_PASSWORD` in the store path `/penpot`. Penpot has no instance-administrator role: this
  account is an ordinary profile that works without Authentik.
- **Agents** use the MCP server at `https://penpot.doku-lab.net/mcp/stream`. Its tool calls run inside a browser tab where
  someone chose *MCP server → Connect*. A project's agents work as that project's own automation identity, with its
  key in the project's own Phase application: [project onboarding](penpot-project-onboarding.md) (#684). Nothing here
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
[`scripts/penpot-oneoff.py`](../../scripts/penpot-oneoff.py) `admin` from the live `penpot-backend` Deployment. The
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
| `/postgresql` | `PG_APP_PENPOT_PASSWORD` | `make penpot-secrets-init` | the role `penpot` (`make postgresql-configure`) and Secret `penpot-database` |
| `/authentik` | `SSO_PENPOT_CLIENT_SECRET` | `make authentik-secrets` | the OIDC provider (`make authentik-deploy`) and Secret `penpot-oidc` |

`make penpot-secrets` writes the five Secrets from the environment only (`scripts/secrets.py run /penpot /postgresql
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
  [`ansible/playbooks/penpot-compat-database.yml`](../../ansible/playbooks/penpot-compat-database.yml) (the access of
  `make postgresql-configure`: the members' local socket) and dropped at its end, pass or fail. The role is an
  application login, so the existing rule `hostssl sameuser +app` admits it to its own database only; no `pg_hba`
  change. Its password is generated for the run and never stored. The target refuses any other database name: the
  database `penpot` is never touched, and the first sync (step 9) runs the migrations on it, empty.
- **What runs in the cluster.** The chart's backend Deployment rendered with our values, turned into a one-off by
  [`scripts/penpot-oneoff.py`](../../scripts/penpot-oneoff.py) `compat`, in the namespace `penpot-compat`, with its own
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
3. Make sure the database has a recent backup (pgBackRest, [backup and recovery](../architecture/backup-and-recovery.md)).
   Migrations run when the new backend starts, and there is no way down except a restore.
4. Merge. Argo CD syncs, the backend runs its migrations at start-up, then `make penpot-status`.

When the release notes name new PostgreSQL or Valkey requirements, run `make penpot-compat` on the branch with the new
pins before merging: it runs the new version's migrations on a fresh disposable database, never on `penpot`. It proves
the start-up on our versions, not the migration of the existing data; the backup of step 3 is the way back for that.

## Resources

Requests are low to fit the compute slot's budget (`services/scheduling/placement.yaml`, 1696 MiB for this
application). Limits are what a burst (an export, an import of a large file) may take. The exporter's figures are the
operator's decision on #724 (#736), made once NetBox and Windmill left k3s-server-02:

| Component | Requests | Limits |
|---|---|---|
| backend | 512 Mi | 2 Gi |
| exporter | 1 Gi | 2 Gi |
| frontend | 64 Mi | 256 Mi |
| MCP server | 64 Mi | 256 Mi |
| Valkey | 32 Mi | 192 Mi (maxmemory 128 MB, `noeviction`) |
| admin console | 0 replicas | — |

One replica each: an update or a node failure makes Penpot unavailable for a minute.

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

The database `penpot` is in the shared cluster's pgBackRest backup. Restore it **together with** `PENPOT_SECRET_KEY`
from `/penpot`, then `make penpot-deploy`. The assets bucket `penpot-assets` has one copy on Garage and no backup
yet; uploaded images cannot be restored (#685). Valkey holds nothing to back up. The coverage row is in
[backup and recovery](../architecture/backup-and-recovery.md).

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
- **Unattended MCP** (no person keeping a tab connected): #696. **Backup of the assets**: #685.
