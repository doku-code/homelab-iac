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
topics: [penpot, design, k3s, argocd, postgresql, garage, s3, valkey, secrets, sign-in, oidc, invitations, mcp, upgrade, backup, restore-exercise]
source_paths: [services/penpot/values.yaml, services/penpot/access.yaml, services/argocd/apps/penpot.yaml, services/authentik/blueprints/homelab-penpot.yaml, scripts/penpot-oneoff.py, scripts/penpot-restore.py, services/penpot/restore-copy.yaml, ansible/playbooks/penpot-scratch-database.yml, ansible/playbooks/restore-drill-postgresql.yml, services/garage/buckets.yaml, ansible/vars/postgresql-apps.yml, tests/penpot.py]
related: [ADR-011, ADR-017, ADR-021, ADR-023, GUIDE-openproject, GUIDE-garage, GUIDE-postgresql-backups]
---

# Penpot

`https://penpot.doku-lab.net` runs Penpot **2.20.0**, the open-source design and prototyping platform, on k3s from the
official chart `penpot` **1.17.0** (`https://helm.penpot.app`). Argo CD installs it and keeps it in sync
([`services/argocd/apps/penpot.yaml`](../../services/argocd/apps/penpot.yaml)) with the values in
[`services/penpot/values.yaml`](../../services/penpot/values.yaml). It is shared by the operator and the agents. Its
MCP server is deployed with it; validating that agents can use it is #684. The specification is the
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
  a person chose *MCP → Connect*. How agents work with it, and with which identity, is #684; nothing here grants an
  agent a credential.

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
  [`ansible/playbooks/penpot-scratch-database.yml`](../../ansible/playbooks/penpot-scratch-database.yml) (the access of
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

Requests are low to fit the compute slot's budget (`services/scheduling/placement.yaml`, 928 MiB for this application).
Limits are what a burst (an export, an import of a large file) may take:

| Component | Requests | Limits |
|---|---|---|
| backend | 512 Mi | 2 Gi |
| exporter | 256 Mi | 1 Gi |
| frontend | 64 Mi | 256 Mi |
| MCP server | 64 Mi | 256 Mi |
| Valkey | 32 Mi | 192 Mi (maxmemory 128 MB, `noeviction`) |
| admin console | 0 replicas | — |

One replica each: an update or a node failure makes Penpot unavailable for a minute.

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

### What is copied, where, how often

| Data | Mechanism | Schedule | Retention | Where the bytes are | Recovery point |
|---|---|---|---|---|---|
| Database `penpot` (profiles, teams, projects, the file data: `fileDataBackend: db`) | the shared cluster's pgBackRest ([PostgreSQL backups](postgresql-backups.md)) | full on Sunday, differential the other days at 04:15; WAL continuously, at least every 15 minutes while anything is written | two full backups and everything between: any point of the last 7 to 14 days | Garage bucket `doku-pg-backup`, encrypted, on the NAS's single NVMe disk (`fast-pool`) | 15 minutes |
| Assets, Garage `penpot-assets` (uploaded images, fonts, thumbnails) | **none yet**: a scheduled copy to an `nvme-shared` volume on pve-compute (option B of #685) awaits the operator's decision | — | — | only the live bucket, on the NAS's `fast-pool` | none: lost with the bucket or its disk |
| Secrets (`PENPOT_SECRET_KEY` above all, the Valkey and administrator passwords, the Garage keys) | Phase `/penpot`; Phase's own database is in the pgBackRest backup | with every change | Phase's | Phase, and its database in `doku-pg-backup` | — |
| Valkey, the pods' `emptyDir` volumes | nothing to copy: coordination and caches only | — | — | — | — |

The coverage row and the list of data without a second copy are in
[backup and recovery](../architecture/backup-and-recovery.md).

### Shared failure domains

- **The NAS's NVMe disk** (`fast-pool`) holds the live assets **and** the PostgreSQL repository. Losing it loses the
  assets for good (no copy) and every database backup; the live database on doku-pg survives it.
- **The whole NAS**: the same, plus Garage itself. Nothing of Penpot is outside the one site.
- **Phase**: the secret key is needed for a restore; Phase is recovered from the same PostgreSQL backup (and its
  bootstrap paths from the recovery bundle, ADR-004).

### Database and assets: which pairs fit together

Penpot 2.20.0 never rewrites an object in the bucket under its id: `put-object!` (`app/storage.clj`) always creates a new
one, and deduplication reuses only a live object. Objects leave the bucket only through a chain of daily jobs (all at
00:00, `main.clj`): `file-gc` marks unused file media (`tasks/file_gc.clj`, files unmodified for 2 days), `objects-gc`
removes those rows and touches the storage object (`tasks/objects_gc.clj`), `storage-gc-touched` marks it deleted once
no reference remains and it was touched at least 2 hours earlier (`storage/gc_touched.clj`), `storage-gc-deleted`
deletes the bytes (`storage/gc_deleted.clj`). Files, projects, teams and fonts are first soft-deleted for 7 days
(`deletion-delay`). So an object can leave the bucket a little over 2 hours after the database stopped referring to it.

**The rule:** a database restored to the point T fits an assets copy taken at C when C is later than T and the copy
still holds every object removed from the bucket between T and C. What breaks it: a recovery point later than the last
copy (newer images are missing), removed objects pruned before the recovery point, a copy that deletes what the bucket
deleted, and the flag `tiered-file-data-storage` (off here: with it the file data itself would move into the bucket).

### Monitoring

- **Database**: the PostgreSQL backup alerts (stale or failing backups and WAL archiving,
  [PostgreSQL backups](postgresql-backups.md)).
- **Assets**: nothing to watch until a copy exists; option B would add an alert when the last copy is older than three
  hours.

### Recovery procedure

The restore exercise below is this procedure on throwaway names; it is the rehearsal and its numbers are the
expectations. On the live names every step is an operator-approved operation (it replaces the database `penpot`).

1. **Secrets**: `/penpot` must hold the `PENPOT_SECRET_KEY` of the backup's time (it signs sessions and tokens); recover
   Phase first if it is gone.
2. **Database**: restore the cluster's backup into a disposable VM and dump `penpot` from it
   (`make postgresql-restore-drill … POSTGRESQL_RESTORE_DUMP_DATABASE=penpot POSTGRESQL_RESTORE_DUMP_DEST=<.local path>`,
   with `POSTGRESQL_RESTORE_TARGET` for a point in time). With the operator's approval: stop Penpot (Argo CD
   application suspended, the backend scaled to 0), recreate the database `penpot` empty, load the dump with
   `pg_restore --no-owner --role=penpot`, start Penpot again. A lost cluster is recovered as a whole instead
   ([PostgreSQL backups](postgresql-backups.md)).
3. **Assets**: today there is nothing to restore from: images whose objects are gone show as broken. Once a copy exists,
   copy it back into `penpot-assets` (recreated by `make garage-buckets-apply` if needed) with Penpot's own key,
   following the rule above for the recovery point.
4. **Check** the files as the exercise does (API and browser).

### The restore exercise

`make penpot-restore-exercise` (the Makefile's comment lists every step): the database from pgBackRest through the
restore drill into the throwaway database `penpot_restore`, the assets copied from the live bucket with the read-only
key `penpot-assets-read` into the throwaway bucket `penpot-restore` (the Job of
[`services/penpot/restore-copy.yaml`](../../services/penpot/restore-copy.yaml); the source becomes option B's copy once it
exists), a throwaway Penpot in the namespace `penpot-restore` pointed at both with the live secret key, reached through a
port-forward only. It never writes to the database `penpot`, the bucket `penpot-assets` or the namespace `penpot`
([`scripts/penpot-restore.py`](../../scripts/penpot-restore.py) refuses those names; `tests/penpot.py` tests every
refusal), and it removes everything at the end, pass or fail (`make penpot-restore-cleanup` when that removal itself
failed).

**Before the run** (the lead):

1. With the test identity, in a dedicated test team (never an existing team or file), a synthetic file: two pages, a
   board with a few layers, two uploaded images, a component with two copies. Note its counts.
2. Wait until a backup holds it: the next differential (04:15), or WAL archiving (at most 15 minutes) with
   `PENPOT_RESTORE_TARGET` set to a time after the file was saved.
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
| Its images load from the restored bucket, at the recorded size | API (`/assets/by-file-media-id/<id>` through the restored frontend), the script |
| Its boards and layers are there | browser: the layers panel matches the counts noted |
| A component and its copies keep their relation | browser: the component in the assets panel; selecting a copy shows its main component |
| The file is editable | browser: rename a layer, reload, the new name stays |

The API's JSON does not carry a page's objects in a form a script decodes reliably, hence the browser for the last three
(Playwright on the workstation, at `http://localhost:9001` while `PENPOT_RESTORE_HOLD=yes` waits).

**Measured** (the target prints each step's time and the total; recorded on #685):

| Step | Time |
|---|---|
| Database restored from pgBackRest and dumped | not measured yet |
| Dump loaded into `penpot_restore` | not measured yet |
| Assets copied into `penpot-restore` | not measured yet |
| Restored Penpot ready | not measured yet |
| API checks | not measured yet |
| Total, cleanup included | not measured yet |

**Expectations**: recovery point 15 minutes for the database, none for the assets until a copy exists; recovery time
about the exercise's total plus the approvals and the stop and start of the live Penpot.

### Remaining limits

- **No copy of the assets** until the operator decides on option B; the exercise's assets source is the live bucket, so
  it proves the restore path, not a backup of the assets.
- The exercise restores only the objects still in the live bucket: anything removed since the recovery point is missing
  (the rule above).
- Everything is on one site; the assets and the database backups share the NAS's NVMe disk.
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
- **MCP validation**: #684. **A copy of the assets** (option B of #685): the operator's decision.
