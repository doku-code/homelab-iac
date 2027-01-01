---
title: Garage
description: 'The central S3 service on TrueNAS: administration interface behind Authentik, deployment, consumers, ZFS snapshots and replica, restore exercise, recovery, addressing style'
published: true
tags:
- guide
- current
- garage
- s3
- truenas
- data-services
editor: markdown
date: '2026-12-23T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# Garage

> **ID:** GUIDE-garage · **Type:** guide · **Status:** current · **Updated:** 2026-12-23 · **Source:** Homelab/homelab-iac · commit [a276b1bafc0f](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/a276b1bafc0f13c007e86dbb4f5fc06e6693113f/docs/guides/garage.md) · `docs/guides/garage.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/garage.md)
>
> **Related:** [Garage web admin 0.2.2 behind forward authentication](/docs/reference/external/garage-web-admin-0-2-2-behind-forward-authentication) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [TASK-101 — Garage for people: the native administration interface at garage.doku-lab.net and an S3 object browser at storage.doku-lab.net behind Authentik](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-101-garage-for-people-the-native-administration-interface-at-gar.md) · [TASK-068 — Garage on TrueNAS: s3.doku-lab.net, scoped buckets and keys, compatibility and negative-access tests](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-068-garage-on-truenas-s3-doku-lab-net-scoped-buckets-and-keys-co.md) · [TASK-065 — Storage foundation on backup-pool: datasets, zvols and quotas as code, capacity monitoring](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-065-storage-foundation-on-backup-pool-datasets-zvols-and-quotas.md) · [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md) · [TASK-071 — Object-storage consolidation: Plane's bundled MinIO and other S3 consumers move to Garage](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-071-object-storage-consolidation-plane-s-bundled-minio-and-other.md) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [Garage v2 admin API](/docs/reference/external/garage-v2-admin-api) · [TrueNAS 25.10 periodic snapshot and replication tasks](/docs/reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks) · [Plane 1.5.1 on an external S3 store, and Garage v2.6.0's S3 API](/docs/reference/external/plane-1-5-1-external-s3-and-garage-s3-api) · [Plane Community Edition on k3s](/docs/guides/plane) · [Data services: inventory and consolidation](/docs/architecture/data-services) · [TrueNAS: metrics, alerts, apps and storage as files](/docs/guides/truenas-metrics-alerts-and-apps-as-files) · [Adding a service](/docs/guides/adding-a-service)

Garage is DokuLab's one S3 service ([ADR-023](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage)):
the TrueNAS community catalog app (catalog 1.3.0, Garage v2.6.0) on the NAS, described in
[`services/truenas/apps/garage.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/truenas/apps/garage.yaml). Each consumer gets its own bucket
and its own key, created by code from [`services/garage/buckets.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/garage/buckets.yaml). Admin
API reference: [REF-garage-v2-admin-api](/docs/reference/external/garage-v2-admin-api).

## What runs where

| Part | Where | Notes |
|---|---|---|
| Garage, one node, replication factor 1 | TrueNAS app `garage`, 2 CPUs, 2 GiB | one copy of every object: **not resilient** |
| Disk (since 2026-12-06) | pool `fast-pool`: one NVMe disk (1 TB, pve-core's former boot disk), a single-disk stripe | **one disk, not redundant**. Moved from `backup-pool` (USB) on 2026-12-06 (the old datasets there deleted on 2026-12-07). Its copy: hourly ZFS snapshots replicated to `backup-pool` (#720, [Backup and recovery](#backup-and-recovery)) |
| Data | `/mnt/fast-pool/garage/data` (refquota 256 GiB since 2027-01-01, #1107; 120 before) | on `fast-pool` |
| Metadata (LMDB) | `/mnt/fast-pool/garage/meta` (quota 10 GiB) | fsync on; Garage's own snapshot every hour |
| Metadata snapshots | `/mnt/fast-pool/garage/metadata-snapshots` (quota 1 GiB, #720; before: the app's volume in `fast-pool/ix-apps`) | Garage keeps the last two; inside the recursive ZFS snapshot of `fast-pool/garage`, so they travel to `backup-pool` with the rest |
| Configuration file | the app's volume `config` | rewritten from the form at every start |
| S3 API | port 30188 on 192.168.0.13 only, `https://s3.doku-lab.net` through the edge pair (LAN only) | path style, region `garage` |
| Admin API | `http://192.168.0.13:30190`, bound to that address only; through a name only for the interface: `https://garage.doku-lab.net` (LAN only, behind Authentik, its paths only) | `/health`, `/metrics` (token), `scripts/garage-buckets.py` at the address; the [administration interface](#administration-interface) at the name |
| RPC, website endpoint | not published (`bind_mode: exposed`) | one node talks to no other; no anonymous website |

Secrets (Phase): `/garage` holds `GARAGE_RPC_SECRET` (64 hex characters), `GARAGE_ADMIN_TOKEN`, the master
admin token, which **never goes to a consumer**, and `GARAGE_METRICS_TOKEN`, which only `/metrics` accepts (Garage
reads it from its environment; the role `alloy_agent` writes it on the observability VM for the scrape). Each consumer's key is in its own store path as
`<PREFIX>_ACCESS_KEY_ID` and `<PREFIX>_SECRET_ACCESS_KEY` (prefix: the key's name in upper case, `-` as `_`).

### Accepted exposure on the LAN

Both published ports are bound to the NAS's LAN address 192.168.0.13 only (the form's `host_ips`); RPC and the
website endpoint are not published. What stays reachable from 192.168.0.0/24 without going through the edge pair:

- **S3 API, port 30188**: every request but an anonymous one needs a signed key; Garage serves no bucket
  anonymously (no website endpoint). Accepted: the edge pair cannot be the only path without a firewall rule on the
  NAS, and TrueNAS's app networking offers no source restriction; a client on the LAN gains nothing over
  `s3.doku-lab.net`, which is LAN-only as well.
- **Admin API, port 30190**: every endpoint needs the admin token, `/metrics` its own token; only `/health`
  answers without one (`200` or `503`, no data). Accepted: the Homepage card and the blackbox probe read it. The
  name `garage.doku-lab.net` adds a second way in, behind Authentik: through it, a person with the token reaches the
  administrative endpoints listed under "Administration interface", destructive ones included. The port itself stays
  reachable on the LAN with the token, so the edge's filter is defense in depth, not the boundary; the token is.

## Client settings

```
endpoint   https://s3.doku-lab.net
region     garage
addressing path style (force_path_style / s3ForcePathStyle / addressing_style=path)
keys       the consumer's own, from its store path
```

**Virtual-host style** (`https://<bucket>.s3.doku-lab.net`) is not enabled. It would need, together: the option
`.s3_api.root_domain` = `.s3.doku-lab.net` in `garage.additional_options`; a wildcard DNS answer for
`*.s3.doku-lab.net` (AdGuard rewrites accept wildcards, `ansible/vars/dns.yml`); a route for it on the edge pair
(`ansible/vars/edge.yml` matches exact names today; `tests/edge.py` would need a wildcard form); and a certificate
for `*.s3.doku-lab.net` (the edge's certificate covers `*.doku-lab.net` only, and a wildcard covers one label).
Enable it only for a consumer that cannot do path style.

## Administration interface

`https://garage.doku-lab.net` (#777) opens Garage's own web interface: web admin 0.2.2, built into Garage 2.6.0 and
served by the admin port under `/ui/`. It is reachable from the LAN only, behind Authentik, and open to
`homelab-admins`. The path: the LAN's DNS answers the edge pair (192.168.0.21); the edge pair's site `garage` in
[`ansible/vars/edge.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/vars/edge.yml) asks Authentik's embedded outpost (forward authentication,
[`homelab-garage.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-garage.yaml)), then forwards to
`192.168.0.13:30190`. Machines never use the name: `scripts/garage-buckets.py`, the metrics scrape and the
Homepage status line keep the admin port's own address and their tokens, so they never meet a sign-in.

**What the name serves.** Only what the interface loads and calls:

- the interface itself: `/` (Garage redirects it to `/ui/`), `/favicon.ico`, `/favicon.svg` and `/ui/…`;
- the 38 admin API endpoints `/v2/<Endpoint>` that its code calls.

Those 38 endpoints are **Garage's administrative surface, destructive and secret-returning operations included**:
deleting buckets, keys and admin tokens; creating keys and admin tokens; reading a key's information with its secret
(`GetKeyInfo` with `showSecretKey`); changing and applying the cluster layout; connecting nodes; launching repairs;
setting worker variables. With the token, a person at `garage.doku-lab.net` can do all of that.

Everything else answers 404 at the edge: `/metrics`, `/health`, `/check`, `/v1/…`, and the 10 v2 endpoints the
interface never calls (`InspectObject`, `ImportKey`, `GetBlockInfo`, `ListBlockErrors`, `PurgeBlocks`,
`RetryBlockResync`, `GetWorkerInfo`, `ListBucketsInfo`, `ListKeysInfo`, `RevertClusterLayout`). Leaving them out
narrows little: the path list keeps the machine endpoints off the name and follows the interface. It does not limit
what an administrator can do.

The API endpoints have to be routed. The build embedded in Garage fixes the interface's API address to its own
(`VITE_API_HOST=/`, `VITE_FORCE_API_HOST=TRUE` in the web admin's `.env.integrated`): it calls `/v2/…` on the same
name. With `/ui/` alone, the page would load but its sign-in could not succeed.

The list was read from the web admin's source (tag v0.2.2: every `client.GET`/`client.POST` in `src/`). It is
recorded in `tests/edge.py` (`GARAGE_WEBADMIN_CALLS`), which fails when the Garage app's catalog version changes, so
each upgrade reads the list again. The test also evaluates the rendered rule: the interface's paths match, the
others do not.

**How the interface authenticates to the admin API.** It has no accounts of its own. Its sign-in page asks for a
Garage **admin token**. It keeps the token in the browser's local storage (key `authenticated`, until *Log out*) and
sends it as `Authorization: Bearer …` with every API call. So yes: a person needs an admin token in the browser.
Authentik does not replace it: Authentik decides who may reach the page at all, and Garage still checks the token on
every call (`make sso-check SSO_APPLICATIONS=garage` proves both from the sign-in alone: without a token, Garage itself
answers the API with 403).

The token never reaches Authentik: the edge sends the outpost only the request's `Cookie` header
(`authRequestHeaders: [Cookie]`; Traefik then adds its own `X-Forwarded-*`). Without that filter, a request without
an Authentik session would carry the `Authorization` header to the outpost, which submits any Bearer token it receives
to Authentik's token introspection (its `checkAuth`, release 2026.8.5). The provider's `intercept_header_auth` does not
prevent that: it only answers 401 instead of a redirect.

**Getting the token without leaving a copy.** Today the only token is `GARAGE_ADMIN_TOKEN` in the store path
`/garage`, with every right.

1. Open the Phase Console (`https://phase.doku-lab.net`): the app's environment, path `/garage`.
2. Reveal `GARAGE_ADMIN_TOKEN` and copy it.
3. Paste it into the interface's *Admin token* field. It never goes into a URL, a terminal command (shell history), a
   file or a ticket.
4. *Log out* when done, on every browser: that empties the local storage.

**The custody risk.** The token pasted there is the master admin token: every right, no expiry. The interface keeps
it in the browser's local storage until *Log out*, readable by any script running in the page. Whoever obtains it
gets the whole admin API, from any host on the LAN, port 30190, without Authentik. That API includes reading the
consumers' S3 secret keys (`GetKeyInfo`). Ways to lose it:

- a forgotten *Log out*;
- a browser profile that is synchronized or compromised;
- a script injected into the interface (a flaw in web admin 0.2.2 or in what it loads).

Authentik does not reduce that risk. It decides who reaches the page; it does not protect a token already in a
browser.

A token for the interface only, scoped and expiring, would reduce it. That is a change to Garage's tokens, so it is
the operator's decision: the lead opens a decision work package for it. This change creates no token. Until then,
sign in only from the operator's own browser and log out after each use.

**Browsing objects: no.** For each bucket, the interface shows:

- the object count and size;
- quotas, aliases, keys and their permissions;
- the website setting;
- the cleanup of incomplete uploads.

There is no object listing, preview, upload or download. Garage's admin API has no listing endpoint either:
`InspectObject` reads the metadata of one named key, and the interface does not call it. Sources: the web admin's
pages (`src/pages/buckets`, v0.2.2) and the admin API's description (`garage-admin-v2.json`), summarized in
[REF-garage-web-admin-0-2-2-behind-forward-authentication](/docs/reference/external/garage-web-admin-0-2-2-behind-forward-authentication).
An S3 object browser (StorageUI was evaluated for TASK-101) may be added later behind Authentik with read-only keys
of its own; the operator left it out on 2026-12-16.

### Deploying it (the lead)

Nothing here was applied. In this order:

1. **Authentik**: the blueprint `homelab-garage.yaml` and the outpost's provider list:
   `scripts/secrets.py run /authentik /postgresql -- make authentik-deploy AUTHENTIK_DEPLOY_APPROVED=yes`.
   Check: Authentik's admin interface lists the application *Garage*, and the embedded outpost serves the provider
   `garage`.
2. **Edge pair**: the site `garage` and the middleware `authentik` (the routes reload without a restart):
   `scripts/secrets.py run /ingress -- make edge-configure EDGE_CONFIGURE_APPROVED=yes` (a dry run first:
   `EDGE_ANSIBLE_ARGS=--check`). Check from a LAN address, before DNS:
   - `curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' --resolve garage.doku-lab.net:443:192.168.0.21 https://garage.doku-lab.net/ui/`
     → `302` to Authentik;
   - the same for `/metrics` and `/health` → `404`.
3. **DNS**: `scripts/secrets.py run /dns -- make dns-configure-plan`, then
   `scripts/secrets.py run /dns -- make dns-configure DNS_CONFIGURE_APPROVED=yes`. Check:
   `dig +short garage.doku-lab.net @192.168.0.20` → `192.168.0.21`.
4. **Homepage**: the card follows `main` through Argo CD (application `homepage`). Check: the *Garage* card opens
   `https://garage.doku-lab.net`; its status line is unchanged.
5. **Probes**: the access probe and the DNS probe for the name arrive with
   `make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes` (store paths as its comment says). Check: the
   accessibility dashboard shows `garage.doku-lab.net` as declared (`sign-in`).
6. **Sign-in check**: `scripts/secrets.py run /authentik -- make sso-check SSO_APPLICATIONS=garage` →
   - the page answers 200 once signed in;
   - the API without a token answers 403 (Garage's own refusal);
   - `/metrics` and `/health` answer 404.
7. **The operator**: open `https://garage.doku-lab.net`, sign in at Authentik, paste the admin token (above); the
   cluster overview appears.

Rollback:

1. Remove the site `garage` from `ansible/vars/edge.yml` and its answer from `ansible/vars/dns.yml`.
2. Rerun `edge-configure` and `dns-configure`.
3. Point the card back at the guide.

The Authentik application can stay: it serves nothing without the route.

## Deployment checklist (the lead, at the workstation)

In order; each step says what it prints. Steps 1 to 3 assume TASK-065 created the datasets.

0. **Dataset owner**: Garage runs as 568:568 and the datasets were created root:root 0755. Set the owner from
   `services/truenas/storage.yaml` before the install:

   ```sh
   scripts/secrets.py run /truenas -- make truenas-storage-plan
   ```

   prints, for each of `fast-pool/garage/data` and `fast-pool/garage/meta`, `1 to change` and
   `  owner: 0:0 0755 -> 568:568 0750`, nothing else to change. A `REFUSED … holds files already` line means the
   dataset is not empty: stop. Then

   ```sh
   scripts/secrets.py run /truenas -- make truenas-storage-apply TRUENAS_STORAGE_APPROVED=yes
   ```

   prints `/mnt/fast-pool/garage/data: owner set to 568:568 0750` (and `meta`), then a plan with no change.

1. **Secrets** (once): the RPC secret, the admin token and the metrics token into `/garage`; nothing is printed but
   the store's confirmation, never a value.

   ```sh
   { printf 'GARAGE_RPC_SECRET=%s\n' "$(openssl rand -hex 32)"; printf 'GARAGE_ADMIN_TOKEN=%s\n' "$(openssl rand -base64 32)"
     printf 'GARAGE_METRICS_TOKEN=%s\n' "$(openssl rand -base64 32)"; } | scripts/secrets.py set /garage
   ```

2. **Plan the app**:

   ```sh
   scripts/secrets.py run /truenas /garage -- make truenas-plan
   ```

   prints, with the other apps unchanged:

   ```
   garage: would install (community catalog app garage 1.3.0)
   plex: no change
   qbit-vpn: no change
   forgejo: runs on TrueNAS without a file here (left alone)
   nextcloud: runs on TrueNAS without a file here (left alone)
   ```

   A line `  host path /mnt/fast-pool/garage/…: …` under `garage` means a dataset is missing (TASK-065) or not
   owned by 568:568 (step 0): stop.

3. **Install** (approval and the app's name):

   ```sh
   scripts/secrets.py run /truenas /garage -- make truenas-apply TRUENAS_APPS=garage TRUENAS_APPS_INSTALL=garage TRUENAS_APPS_APPROVED=yes
   ```

   prints the plan line again, then `garage: installed` after TrueNAS's job ends (it waits up to 30 minutes),
   then the plan after the change. Expected: `garage: no change`, exit 0. If it lists differences that are only
   how TrueNAS stores the form (an added default), adopt them with
   `scripts/secrets.py run /truenas /garage -- .venv/bin/python scripts/truenas-apps.py export garage` (it keeps
   `secrets: /garage`, writes the two secrets back to `/garage`, and drops the file's comments: restore them), review
   the diff, commit.

4. **Health**: `curl -s -o /dev/null -w '%{http_code}\n' http://192.168.0.13:30190/health` is expected to print
   `503` until the layout exists (no quorum), and `200` after step 6.

5. **Edge and DNS** (after the merge to `main`):

   ```sh
   scripts/secrets.py run /ingress -- make edge-configure EDGE_CONFIGURE_APPROVED=yes
   scripts/secrets.py run /dns -- make dns-configure DNS_CONFIGURE_APPROVED=yes
   ```

   Ansible's recap per host (`failed=0`). Then `curl -s https://s3.doku-lab.net/` is expected to print an
   S3 XML error with HTTP 403: the route reaches Garage and anonymous access is refused.

6. **Layout, buckets, keys**:

   ```sh
   scripts/secrets.py run /garage -- make garage-buckets-plan
   ```

   prints

   ```
   layout: would assign node <first 16 hex of the node id> to zone doku-lab with capacity 128.8 GB and apply layout version 1
   key garage-selftest-a: would create; its secret goes to /garage-selftest as GARAGE_SELFTEST_A_ACCESS_KEY_ID and GARAGE_SELFTEST_A_SECRET_ACCESS_KEY
   key garage-selftest-b: would create; its secret goes to /garage-selftest as GARAGE_SELFTEST_B_ACCESS_KEY_ID and GARAGE_SELFTEST_B_SECRET_ACCESS_KEY
   bucket garage-selftest-a: would create
   bucket garage-selftest-b: would create
   grant garage-selftest-a on garage-selftest-a: would allow read, write
   grant garage-selftest-b on garage-selftest-b: would allow read, write
   ```

   then

   ```sh
   scripts/secrets.py run /garage -- make garage-buckets-apply GARAGE_APPLY_APPROVED=yes
   ```

   prints the same plan, then `layout: version 1 applied`, `key garage-selftest-a: created; secret written to
   /garage-selftest` (and b), `bucket … created`, `grant … allowed read, write`, `after apply:` and
   `Garage matches services/garage/buckets.yaml`. If the store write fails, the key exists and the message names
   the repair: `scripts/secrets.py run /garage -- .venv/bin/python scripts/garage-buckets.py store-key <key>`.

7. **Self-test** through `s3.doku-lab.net`:

   ```sh
   scripts/secrets.py run /garage-selftest -- make garage-selftest
   ```

   prints 14 `PASS` lines (key B writes its own bucket; upload with Content-MD5; download matches; list;
   multipart; delete; for each key: cannot write, list or read the other bucket, each refused with `AccessDenied`,
   and sees its own bucket but not the other) and
   `14 of 14 checks passed against https://s3.doku-lab.net`, exit 0. Any `FAIL` exits 1.

8. **Monitoring and NetBox**: `scripts/secrets.py run / /monitoring /postgresql /authentik -- make
   observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes` (alert group `garage`) and
   `scripts/secrets.py run /switch /garage /access-point -- make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes` (probe and
   scrape on the observability VM); `scripts/secrets.py run /netbox -- make netbox-plan` shows the two services on
   `truenas`, then `… make netbox-apply NETBOX_APPLY_APPROVED=yes NETBOX_PLAN_DIGEST=<the digest it printed>`. The Homepage card follows `main` through Argo CD.

9. **Evidence**: record the outputs of steps 3, 6 and 7 in TASK-068.

## Adding a consumer

1. In `services/garage/buckets.yaml`: a key (`<consumer>: {store: /<consumer>}`) and its bucket(s) with a grant
   to that key only (`[read, write]`; `owner` only if the application must manage the bucket's settings).
2. `make garage-buckets-check`, commit, merge; then `garage-buckets-plan` and `garage-buckets-apply` as in step 6.
3. The application reads `<PREFIX>_ACCESS_KEY_ID`/`_SECRET_ACCESS_KEY` from its store path (written to its
   Secret by its own Make target), endpoint and region as above.
4. Its row in the [data-service inventory](/docs/architecture/data-services) names the bucket.

### Quotas

A bucket may carry a quota (`quota.max_size` in `services/garage/buckets.yaml`). `tests/garage.py` holds the sum of
all quotas to **at most two thirds** of the data dataset's refquota (256 GiB since 2027-01-01, #1107: at most 170 GiB).
Today the sum is 160: `doku-pg-backup` 40, `openproject-attachments` 20, `penpot-assets` 20, `boot-images` 80. A further quota, or a larger one, means lowering
another first, or a decision to raise the bound.

Why two thirds (the figures of the time, 120 GiB). The bound was one half when TASK-070 set it (commit `9b29c557c`). It kept room for the buckets without
a quota (Plane's uploads at the time), not for an operational or recovery reason. #683 raised it so that Penpot's
assets could get a cap instead of none. The operator approved the change on 2026-12-21 (#683), after the lead checked
(read-only, the same day):

- **120 GiB is usable capacity.** One node and replication factor 1 keep one copy per object. The layout's capacity is
  the data dataset's quota, and Garage reported 116.9 of 120.0 GiB available for data.
- **Actual use is small.** 2.94 GiB in all buckets, nearly all of it `doku-pg-backup` (1,161 objects).
- **The PostgreSQL backups fit their quota widely.** Two weeks after the first backup the repository used 7 % of its
  40 GiB; the sizing rule of the [PostgreSQL backups guide](/docs/guides/postgresql-backups) (peak under 32 GiB) holds.
- **A capped bucket protects the backups better** than an uncapped one beside them.

The third left over (40 GiB) is for buckets without a quota (today the two self-test buckets) and for headroom. The
test still rejects more than two thirds.

Removing a grant, a key or a bucket is never done by the script (it lists them as "left alone"): with the
admin token, `garage bucket deny`, `garage key delete` or `garage bucket delete` in the app's shell (TrueNAS →
Apps → garage → Shell), after the consumer has moved its data.

A browser that receives presigned URLs from an application on another name (OpenProject; Plane was the first) needs a
CORS rule on the bucket.
Garage lets only a key with `owner` on the bucket put it (`PutBucketCors`). **No runtime key is owner**: an owner key
can change the bucket's CORS, website and lifecycle settings and delete the bucket once empty, and a lifecycle rule is
a second way to delete every object. Give the bucket a separate admin key `<bucket>-admin` with `owner` alone, stored
in `/garage` and never in a workload, used only to put such settings; read-only consumers (a mirror, backups) get a
`<bucket>-read` key with `read` alone (`tests/garage.py` enforces the rule;
[reference](/docs/reference/external/plane-1-5-1-external-s3-and-garage-s3-api)).

## S3 consumers (audit, TASK-071)

Every S3 consumer or bundled object store the repository defines or documents, 2026-12-05 (search of `services/`,
`ansible/`, `terraform/`, `windmill/`, `docs/` for MinIO, S3, buckets and object-storage settings). Support of an
external endpoint is "verified" only where the reference named was read for the installed version; everything else is
marked unverified and must be checked before a move. Garage is one node on one disk (`fast-pool`, NVMe, since 2026-12-06): **not highly available and
not a backup** (neither a second copy nor 3-2-1); a consumer that moves here needs its own copy elsewhere.

| Consumer | What it stores, where today | External S3, path style, custom region | Outcome |
|---|---|---|---|
| Plane (chart plane-ce 1.9.2, Plane v1.5.1; decommissioned, TASK-126) | attachments, uploads, exports: the chart's bundled MinIO (Silo), 10 GiB on `nvme-shared` (storage-01) | **yes**: `USE_MINIO=0`, `AWS_S3_ENDPOINT_URL`, `AWS_REGION`; boto3 sends path style to a custom endpoint; the browser reaches the endpoint by presigned URL (verified: [reference](/docs/reference/external/plane-1-5-1-external-s3-and-garage-s3-api)) | **migrate now** (TASK-071): bucket `plane-uploads`, keys `plane-uploads` (read, write), `plane-uploads-read`, `plane-uploads-admin` (owner, CORS only), reversible switch, [Plane guide](/docs/guides/plane#object-storage). Plane's live attachments then sit on `fast-pool`, one NVMe disk without redundancy or backup (on `backup-pool`, the USB disk shared with PBS, until 2026-12-06; ADR-023 allows it; not a PVC, so ADR-012 holds); the bundled MinIO stays as the hourly-mirrored second copy, and its exception stays, until TASK-070's backups exist and it is retired |
| Backups of PostgreSQL and the applications (TASK-070) | nothing scheduled yet | the dump tools write files; an S3 client puts them | **migrate later**, TASK-070: a bucket and key per backup producer, plus a copy that does not live on this disk |
| Proxmox Backup Server (TASK-066) | its datastore, a zvol on `backup-pool` | not used | **never through Garage**: PBS recovery must not depend on Garage (operator's rule); no S3 datastore |
| Windmill (chart 4.0.324, in k3s) | jobs, logs and results in `doku-pg` | its object-storage settings: unverified | nothing to move: the chart's `minio.enabled: false` (`services/windmill/values.yaml`), no bundled store |
| Loki (observability VM, role `observability`) | logs, `object_store: filesystem` on the VM's data disk | Loki's S3 storage: unverified for the pinned version | stays on its filesystem: monitoring of the NAS must not depend on the NAS; no bundled object store, so no exception entry. No VictoriaLogs is deployed |
| Forgejo (TrueNAS catalog app) | repositories, LFS, attachments: `tank/forgejo_repos` and the app's datasets | Forgejo's `[storage]` MinIO type: unverified for the running version | stays local: the source of truth is not migrated early (AGENTS.md) and must not depend on Garage (ADR-020); its database is TASK-073 |
| Authentik | media (icons) on its volume | its S3 media backend: unverified | stays: authentication must not depend on Garage; negligible data |
| NetBox (chart 8.3.107) | images and attachments: none in use | django-storages S3: unverified | nothing to move; revisit if NetBox gets attachments |
| Wiki.js (chart wiki 3.5.0) | pages and assets in `doku-pg` | storage targets: unverified for 3.x | nothing to move; a backup target belongs to TASK-070/TASK-088 |
| Renovate (CronJob) | its cache, the pod's lifetime | an S3 repository cache: unverified | nothing to move (a cache) |
| Nextcloud (TrueNAS catalog app) | files on its data dataset on `tank` | S3 primary storage exists but cannot be switched for an existing installation \[unverified\] | stays; TASK-074 moves only its database |
| Vaultwarden, Home Assistant, media backups | local disks (`/var/lib/vaultwarden`, the VM, the workstation) | not assessed | stay: recovery-critical or not object stores; candidates for TASK-070's copies |
| OpenTofu state | local on the workstation | the S3 backend exists | stays: remote state is deliberately postponed ([handoff](/docs/handoff)) |
| `garage-selftest` | two test buckets | — | consumer since TASK-068 |
| k3s etcd snapshots (#723) | each server's own disk (`/var/lib/rancher/k3s/server/db/snapshots`) | **yes** (k3s v1.35.8: `etcd-s3-endpoint` as a host, `etcd-s3-bucket-lookup-type: path`, `etcd-s3-region`) | bucket `k3s-etcd-snapshots`, one read-write key for `/k3s`, no quota; **neither exists nor is declared** before the operator's decision; prepared, off ([design](/docs/architecture/backup-and-recovery#k3s-etcd-snapshots-in-garage)) |

`services/data-services-exceptions.yaml` needs no new entry: the scan finds no bundled object store (Plane's left with
Plane, TASK-126).

## Backup and recovery

Designed by #720 on the operator's decisions (#737, #738); **applied by the lead** (the order below). What holds
state: the metadata database (buckets, keys, object index, the node's identity and layout) and the data blocks, on
`fast-pool`'s one disk.

| Layer | What | Frequency, retention | Covers |
|---|---|---|---|
| ZFS snapshots on `fast-pool` | `fast-pool/garage` recursive (`data`, `meta`, `metadata-snapshots`): `garage-hourly-*`, `garage-daily-*` (`services/truenas/storage.yaml`) | every hour at :00, kept 48 h; every day at 00:30, kept 35 d | a deleted object, a bad consumer, a broken upgrade; **not** the disk |
| Replica on `backup-pool` | `backup-pool/backups/garage/fast-pool-garage`, the replication `garage-to-backup-pool` (local, incremental, after each snapshot), its guard | its own retention: 48 h, the daily snapshots 35 d | the loss of `fast-pool`'s disk: restored from it alone on 2026-12-23, objects sampled |
| Garage's metadata snapshots | `metadata-snapshots` (hourly, the last two) | inside both layers above | a database that does not open |

- **Consistency, established**: zettarepl takes `zfs snapshot -r fast-pool/garage@…`, and OpenZFS creates recursive
  snapshots "all … at the same time", atomically
  ([REF](/docs/reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks)): an object's blocks and the
  metadata that points at them are from one instant, the state a power cut leaves. LMDB is built to reopen from that
  state (copy-on-write, `metadata_fsync` on); if it does not, Garage's hourly metadata snapshot in the same ZFS
  snapshot is the fallback (below). The restore exercise shows which one serves; until it has run, this is designed,
  not proven.
- **What the replica's options protect**: read-only (`readonly` REQUIRE: a replica someone made writable stops the
  replication instead of being reset), never from scratch (a source recreated or replaced makes the replication fail
  rather than wipe the replica), no full `-R` stream, the source's snapshots held until sent, and a retention
  independent of the source's: an old snapshot deleted on `fast-pool`, or the whole dataset, lives on in the replica
  for its own 48 h or 35 d. The tool refuses any other value (`scripts/truenas-storage.py`, `UNSAFE`).
- **What no option protects, and the guard that does: a rollback or a deletion of the newest snapshots on
  `fast-pool`.** Every receive is forced (`zfs recv -F`). A forced incremental receive destroys the replica's snapshots
  newer than the base it starts from, which is the newest snapshot both sides share. Unguarded, the run after a
  recursive rollback of `fast-pool/garage` to 10:00, or after deleting 11:00 and 12:00 by hand, would destroy the
  replica's 11:00 and 12:00 too. Verified in OpenZFS's receive code and zettarepl 25.10.7, which does not check for
  this first
  ([REF](/docs/reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks#behaviour-the-tool-relies-on)).
  A ZFS user hold stops it: a held snapshot cannot be destroyed, so that receive fails and destroys nothing. The
  storage file therefore gives the replication a **guard**: a cron job on TrueNAS (as root, every 5 minutes, created
  and corrected by `make truenas-storage-apply`) that keeps the hold `homelab-iac-guard` on the newest snapshot of
  each dataset of the replica and releases it from the older ones (`scripts/truenas-storage.py guard-command` prints
  its command: 884 to 900 characters for today's replicas, within TrueNAS's limit of 1024, #797). After a rollback or such a deletion the replication **stops and reports** (`TrueNASReplicationFailed`,
  then `TrueNASReplicaStale`), and the replica keeps every copy until the operator decides ("Before a rollback").
  `TrueNASReplicaUnguarded` (critical) fires when a newest copy has gone unheld for 30 minutes, and when the replica
  does not exist or has no snapshot two hours after the replication appeared (the guard then holds nothing and ends
  without an error);
  `TrueNASReplicaSnapshotsDropped` (critical) still reports a loss after the fact. The guard runs as root because
  only root can place ZFS holds on TrueNAS (no API key is involved); it releases only its own tag and removes nothing.
  It never waits: a run still going holds the replica's lock (`flock -n -E 75`), and the next one ends at once, so
  runs never overlap or pile up; any other lock failure (a `flock` gone after an update, a lock file that cannot be
  opened) fails the run, so it cannot fall silent. Then it reads the destination pool's health (`zpool list`, expected
  to answer on a suspended pool where a hold would block: not yet seen live, the lead's check below): anything but
  ONLINE or DEGRADED ends the run at once, without an error mail every 5 minutes, since `TrueNASPoolUnhealthy` already
  reports the pool.
  What each failure does: the table "Failures" below, and the offline scenarios in `tests/truenas-storage.py`.
- **RPO** (the restore was shown on 2026-12-23): about **1 h 15** from `backup-pool` after the loss
  of `fast-pool` (the newest copy is at most one hour plus the replication's run old; `TrueNASReplicaStale` fires at
  two hours); about one hour for anything a snapshot on `fast-pool` can repair.
- **RTO** (estimated, not measured): once the disk is replaced, the copy back of what Garage holds (USB speed: minutes
  per 10 GiB), the app's reinstallation and the checks: one to two hours. The restore exercise measures the restore
  from a clone, not the copy back.
- **What it does not cover**: the NAS chassis, its power supply and its controller are one failure domain for both
  pools; nothing leaves the house (the backup matrix's *Outside `backup-pool`*). Garage has **no S3 versioning or
  object lock**: an object overwritten or deleted through S3 is gone from Garage at once and lives on only in the
  snapshots, 48 h for the hourly ones and 35 d for the daily ones; one you must keep longer is gone after that.
- **Room on `fast-pool`**: Garage's three live datasets are capped by `refquota` (256 GiB, 10 GiB, 1 GiB), which
  counts only their live data, not by a `quota`, which would count their snapshots. With a quota, the snapshots would
  turn into write errors in production Garage. Those snapshots are 35 days of deleted blocks on `data`, a full copy
  of the metadata database every hour on `metadata-snapshots` (about 83 kept), and everything the replication holds
  while it fails. They take room from `fast-pool` itself instead (`TrueNASPoolFilling`), and `GarageAlmostFull`
  watches the room under each refquota. Applying the file removes the quotas set before #720: raising a ceiling is
  never refused. The safeguard removed, and why (the operator asked for it in writing, #720): the quota of 120 GiB on
  `data` and 10 GiB on `meta`. What stayed is the same figure as refquota, so Garage's own writes are capped exactly as
  before. What is no longer capped per dataset is the room the snapshots take, bounded instead by their retention,
  by `fast-pool`'s capacity and by two alerts (`TrueNASSnapshotSpaceLarge`, `TrueNASPoolFilling`).
- **Room on `backup-pool`**: the replica's parent `backup-pool/backups/garage` holds 256 GiB (the operator's decision
  of 2027-01-01, #1107: the boot images are in the copy; 25 GiB before, #743); `TrueNASQuotaFilling` warns at 80 %. The replica holds what Garage holds (3.6 GiB in
  2026-12) plus what was written and deleted within 35 days. PostgreSQL's repository is most of that: each weekly full
  backup of size F stays pinned 35 days after it expires, about 5 x F, plus the WAL of those days. **Before the
  apply** the lead reads the repository's size (`make postgresql-backup-info`). If 5 x F and the WAL do not fit in
  about 20 GiB, the quota is raised (a decision) before the replication starts. When the quota fills, the
  receive fails (`TrueNASReplicationFailed`): raise the quota in the storage file; never shorten the retention under
  pressure without a decision. Held snapshots never expire (`TrueNASReplicaHeld` after three days; the guard's one
  newest copy per dataset is not counted).

### Failures: what reaches production Garage

A backup failure never stops Garage: no limit that counts snapshots or the replica sits on Garage's live datasets.

| Failure | Production Garage | Seen by | What to do |
|---|---|---|---|
| The replication fails (`backup-pool` full, suspended, unplugged; a bug) | unaffected; the source keeps the snapshots not yet sent (`hold_pending_snapshots`), on `fast-pool` | `TrueNASReplicationFailed`, `TrueNASReplicaStale` (2 h) | repair the destination; the next run sends the backlog |
| A receive refused once (by the guard's hold, or interrupted) left a partial receive on the replica | unaffected; nothing new reaches the replica | `TrueNASReplicationRunningLong` (RUNNING longer than two hours, twice its period: the job loops instead of failing), then `TrueNASReplicaStale` | "Before a rollback", step 5: `zfs receive -A` on the replica |
| That failure lasts days | still unaffected under its refquota; `fast-pool` fills with the held snapshots | `TrueNASSnapshotSpaceLarge` (snapshots over twice the live data and 10 GiB), `TrueNASPoolFilling` | repair the replication; if `fast-pool` nears full, the operator decides which source snapshots go (never the newest one the replica shares) |
| A rollback or a deletion of the newest snapshots on `fast-pool` | as rolled back | `TrueNASReplicationFailed` (the guard's hold stops the receive) | "Before a rollback": the operator's decision |
| The guard lapses (job disabled, failing) | unaffected | `TrueNASReplicaUnguarded` (30 min) | `make truenas-storage-plan`, then the apply |
| Snapshot retention on `fast-pool` (48 h, 35 d) | none: only expired snapshots go, and snapshots never count against the refquota | `TrueNASSnapshotTaskFailed`, `TrueNASSnapshotStale` | repair the task |
| Garage's data reaches its refquota | writes refused, Garage's own limit as with the quota before #720 | `GarageAlmostFull` (under 15 % free) | raise the refquota in the storage file |
| `backup-pool` suspended or faulted | unaffected | `TrueNASPoolUnhealthy`, then `TrueNASReplicationFailed`; the guard skips its runs without failing | repair the pool; the guard resumes by itself |
| The replica's quota fills | unaffected | `TrueNASQuotaFilling` (80 %), then `TrueNASReplicationFailed` | raise the quota (a decision) |
| A restore exercise's clone left behind | unaffected; one replica snapshot pinned | the exercise's non-zero exit | `make garage-restore-cleanup` the same day |

### Applying it (the lead)

1. The repository's size first (`make postgresql-backup-info`, "Room on `backup-pool`" above): the replica's quota must hold
   about five full backups and their WAL, or the quota is raised by a decision before the apply. The media's
   consumption too (#743 lowers its quota to 25 GiB; the tool refuses a quota below what is used).
2. `make truenas-storage-plan` (store path `/truenas`): it shows `fast-pool/garage/metadata-snapshots` and
   `backup-pool/backups/garage` to create, on `data` and `meta` the quota removed and the refquota set, the media's
   quota lowered, the eight snapshot tasks, the replication and its guard (a cron job); nothing else changes. Then
   `make truenas-storage-apply TRUENAS_STORAGE_APPROVED=yes`.
3. Garage's metadata snapshots on their dataset, hourly: `make truenas-plan TRUENAS_APPS=garage`, then the apply.
   **This restarts Garage**: every S3 client waits for it (a minute or two), PostgreSQL's WAL archiving included
   (`archive-push` retries; the asynchronous queue absorbs it; `PostgreSQLWALArchiveWaiting` may fire briefly), and
   OpenProject's and Penpot's uploads. The old metadata snapshots stay in the app's volume until TrueNAS removes it.
4. After the next hour: `TrueNASReplicaStale` and `TrueNASReplicaUnguarded` silent, the replica holding a
   `garage-hourly-*` snapshot with the guard's hold; then the guard's live check (below) and the restore exercise.

### Restore exercise

`make garage-restore-exercise` (the Makefile's comment gives every step) reads **nothing live**: neither the live
Garage nor the original pgBackRest repository nor the primary. A clone of the newest replicated snapshot on
`backup-pool` (never the live datasets, the replica itself or a live key) is mounted on a disposable VM. Garage v2.6.0
is started there from it with a throwaway RPC secret and admin token, every port on 127.0.0.1 (with another RPC
secret the live node refuses any handshake, and the copied peer list is removed). Then the check, against Git and
against itself:
- the node is its own layout's one role, with the zone and capacity of `services/garage/buckets.yaml`;
- every bucket the file declares is there by its alias, with the declared grants (by key name) and quota, and every
  declared key by its name (what the restore holds beyond the file is listed);
- up to five objects per bucket are read whole: size, and MD5 against the ETag.

With `GARAGE_RESTORE_POSTGRESQL=yes` (#718) the PostgreSQL restore drill runs next in the same VM, in restored mode.
Its repository is the restored Garage alone: Make passes no cluster inventory, and the playbook refuses any other
repository. pgBackRest chooses the backup from the restored repository (`pgbackrest-run drill-choose`) and recovers to
the snapshot's time minus 45 minutes. The restored copy must hold at least the marker row the backup names. Always,
pass or fail, the throwaway Garage, the NFS shares and the clones are removed. `GARAGE_RESTORE_COMPARE_LIVE=yes` adds
a comparison with the live Garage (store path `/garage`), reported apart and never needed for a pass.

The exports, least privilege (#720): each clone is exported to the one VM's address, by a new share of the clone
alone. No user is mapped, so the VM's root is nobody to the NAS (root squashing stays on). `meta` and
`metadata-snapshots` are read-only, and every read of a clone is made as uid 568, the files' owner. No production
export is touched or widened.

```sh
make disposable-vm-up DISPOSABLE_NAME=lab-disp-01 DISPOSABLE_SIZE=medium
# store paths /truenas and /postgresql in the environment (/garage only with GARAGE_RESTORE_COMPARE_LIVE=yes)
make garage-restore-exercise GARAGE_RESTORE_APPROVED=yes DISPOSABLE_NAME=lab-disp-01 GARAGE_RESTORE_POSTGRESQL=yes
make disposable-vm-down DISPOSABLE_NAME=lab-disp-01
```

`GARAGE_RESTORE_METADATA=snapshot` starts from Garage's newest **complete** metadata snapshot instead of the database
in the ZFS snapshot. A ZFS snapshot taken while Garage was writing one holds it cut short; the database's length is
checked against its own header, and the skipped ones are named. Run it once too: it is the fallback.

The check reads up to five objects of each bucket. A bucket without a global alias gets a throwaway alias on the
restored node only. The check fails if a bucket lists objects of which none could be read, if a bucket lists nothing
while it counts objects, or if no object at all was verified by MD5 (multipart uploads are checked by size and a
whole read only).

**What it shows**: the path after the loss of `fast-pool`, from the replica alone. It ends with one `RECOVERY` line
per kind of data, saying whether what the replica holds sufficed in this run (`NOT SHOWN` where it did not). Until a
run has passed, nothing in this guide claims recovery from the loss of `fast-pool`.

| Kind of data | In the replica | Shown by |
|---|---|---|
| Object data | the data blocks (`data`) | sampled objects read whole, MD5 against the ETag |
| Object metadata | the metadata database (`meta`; `metadata-snapshots` as fallback) | the node opens it, names itself, lists every declared bucket |
| Bucket configuration | in the metadata; declared in Git too | aliases and quotas as `services/garage/buckets.yaml` |
| Access configuration | keys (id and secret) and grants, in the metadata | declared keys and grants found; the drill's read-only key authenticates against the restore |
| Credentials and recovery material | none needed | the node runs on throwaway secrets; pgBackRest's passphrase and key come from `/postgresql` (store or recovery bundle) |
| The PostgreSQL repository | the bucket `doku-pg-backup` | step 3: a backup chosen from it and restored |
| The archived WAL needed | the same bucket | step 3: recovery reaches its target time (PostgreSQL stops with an error otherwise) |
| Application assets | `openproject-attachments`, `penpot-assets` | their objects read like the others |

A clone pins its origin snapshot on the replica. Retention cannot delete that snapshot (zettarepl logs it as cloned
and goes on), and its space stays taken for as long as the clone exists. The cleanup always removes the clones; if it
failed, run `make garage-restore-cleanup GARAGE_RESTORE_APPROVED=yes` the same day. Leftovers of an earlier run stop
a new exercise before anything is created, and that refusal removes nothing. Record on the work package: the
snapshot, each check line, the drill's result and the times.

### Before a rollback or a snapshot deletion on `fast-pool`

Either one would make the replication's next run destroy the replica's copies of the snapshots that are gone
(above). The guard stops that run instead, so nothing is lost silently. The decision stays the operator's. In order:

1. **Prefer a clone to a rollback.** A deleted or overwritten object comes back from a clone of the snapshot through a
   throwaway Garage (the exercise's way), which touches neither `fast-pool/garage` nor the replica. A rollback brings
   back every bucket at once and is the operator's decision.
2. Disable the replication `garage-to-backup-pool` (TrueNAS → Data Protection → Replication Tasks; the next
   `make truenas-storage-plan` shows it disabled, and applying the file enables it again).
3. `make garage-replica-hold GARAGE_REPLICA_APPROVED=yes` (store path `/truenas`): a hold on every snapshot of the
   replica and its children. The guard holds only the newest of each dataset; the hourly copies would otherwise
   expire after 48 h while the decision is pending.
4. Roll back or delete on `fast-pool` (the operator's decision).
5. Enable the replication again. While the replica holds snapshots newer than the source's newest, every run fails
   (`TrueNASReplicationFailed`; `TrueNASReplicaStale` after two hours) and removes nothing. Those copies are the state
   the rollback discarded. Keep them as long as they may be needed. To keep one for longer, copy it first with a
   one-time local replication into its own dataset under `backup-pool/backups/garage` (the quota counts it).
   **A refused receive can leave a partial receive behind** (seen on the scratch pair, #720): the dataset keeps a
   `receive_resume_token`, and from then on every run stays RUNNING, retrying each minute with *"contains
   partially-complete state. Allowing ZFS to catch up"* in the task's log, instead of failing. The operator sees the
   task RUNNING in Data Protection → Replication Tasks, no new copy on the replica, `TrueNASReplicaStale` after two
   hours and `TrueNASReplicationRunningLong` once a run lasts longer than twice the period of the tasks it follows
   (two hours; a first run after an outage of `backup-pool` sends the backlog and may take long, hence the margin).
   `TrueNASReplicationFailed` stays silent. Find the dataset with
   `zfs get -r -H -o name,value receive_resume_token backup-pool/backups/garage/fast-pool-garage` (a value other than
   `-`), then abort that partial receive in the TrueNAS shell, as root:
   `zfs receive -A <that dataset>`. It discards only the incomplete receive, never a received snapshot. Before
   step 6, and before running the replication again after any refused or interrupted receive, the replica must
   carry no resume token.
6. Only when the operator accepts losing them: disable the guard (TrueNAS → System → Advanced Settings → Cron Jobs,
   `homelab-iac replica guard: garage-to-backup-pool`), then `make garage-replica-release GARAGE_REPLICA_APPROVED=yes`
   (every hold goes, the guard's too: `pool.snapshot.release` removes every tag; an enabled guard would put its
   hold back within 5 minutes, hence disabling it first), then run the replication once (Run Now): it destroys the newer copies and
   continues from the rollback point (a partial receive left by an earlier refusal goes first: step 5). Then
   `make truenas-storage-plan` shows the guard disabled, and
   `make truenas-storage-apply TRUENAS_STORAGE_APPROVED=yes` enables it again.

### Live check of the guard (the lead, on a scratch pair)

What `tests/truenas-storage.py` shows offline is the guard's command and a model of the receive. That zettarepl and
ZFS behave as the model says is checked once on TrueNAS, on scratch datasets, **never on Garage's**. Record each
step's output on the work package.

1. Create `fast-pool/scratch-guard` with a child `data`, and `backup-pool/scratch-guard` (quota 1 GiB) by hand. Add a
   replication `scratch-guard` with the tool's options (push, local, recursive, naming schema
   `scratch-%Y-%m-%d_%H-%M`, read-only REQUIRE, never from scratch, custom retention 1 day, hold pending snapshots, no
   schedule) into `backup-pool/scratch-guard/fast-pool-scratch-guard`. Add a cron job `homelab-iac replica guard:
   scratch` as root, its command printed by
   `scripts/truenas-storage.py guard-command backup-pool/scratch-guard/fast-pool-scratch-guard`. The storage plan
   lists it and leaves it alone.

   **The file contents** (#765: the first run could not compare them, having no way to write files). Add two more
   root cron jobs. Keep them **enabled**, with a schedule that does not come round during the check (minute 0, hour
   0, 1 January), and run each with *Run Now* (`cronjob.run`). Leave stdout visible: the job's output is the record.
   - `homelab-iac scratch write` writes one new synthetic file each run:
     `head -c 1048576 /dev/urandom > /mnt/fast-pool/scratch-guard/data/file-$(date +%s)`
   - `homelab-iac scratch sums` prints both sides:
     `cd /mnt/fast-pool/scratch-guard/data && echo source && sha256sum file-*; cd /mnt/backup-pool/scratch-guard/fast-pool-scratch-guard/data && echo replica && sha256sum file-*`

   Run *write* before each snapshot below and *sums* after each replication run, refused ones included, and record
   both outputs on the work package. The replica is read-only and holds only what the replications sent: synthetic
   files, nothing else.
2. Two recursive snapshots by hand (`scratch-…` names), run the replication, run the cron job: on the replica, the
   newest snapshot of each dataset carries `homelab-iac-guard` (Datasets → Snapshots, or `zfs holds` in the shell).
   *sums*: the replica's files and checksums are the source's at the second snapshot.
3. A third snapshot, replicate, run the cron job: the hold moves to the third; the second's is released. *sums*: the
   replica equals the source at the third snapshot. Keep this output: the next steps compare against it.
4. Roll the source back recursively to the second snapshot, then run the replication: **it fails** (the held
   snapshot is busy), and the replica still holds the third. Run it again: the same. *sums* after each refusal: the
   replica is unchanged from step 3 (same files, same checksums), while the source has lost the third file. A
   replica that matches the rolled-back source has been overwritten: stop and record it.
5. Delete every snapshot of the source, take a new one, run: it fails (no incremental base); nothing changes on the
   replica. *sums*: again unchanged from step 3.
6. Disable the cron job, release the replica's holds, run the replication after a new snapshot that follows the
   second: it succeeds and the third is gone from the replica. This is the operator's step 6 above. *sums*: the
   replica now equals the source.
7. Remove the scratch replication, the three cron jobs and the datasets by hand.

### Recovery

- **A deleted or overwritten object, a bad consumer** (`fast-pool` intact): find the snapshot before the damage
  (TrueNAS, Datasets → Snapshots), clone it and copy the object out through a throwaway Garage (the exercise's way).
  Rolling the whole of `fast-pool/garage` back brings **every** bucket back and is the operator's decision. Before it,
  follow "Before a rollback" above, or the replica loses its newer copies.
- **Corrupted metadata** (after a power cut): stop the app; in `/mnt/fast-pool/garage/meta` move `db.lmdb` to
  `db.lmdb.bak`. A snapshot of Garage 2.6 is a directory named by its UTC time holding **one file**, `db.lmdb` (a
  compacted copy of the database), while the live `db.lmdb` is a directory with `data.mdb` inside. So, as uid 568:
  `mkdir db.lmdb`, then copy `/mnt/fast-pool/garage/metadata-snapshots/<time>/db.lmdb` to `db.lmdb/data.mdb`
  (`scripts/garage-restore.py pick-metadata /mnt/fast-pool/garage/metadata-snapshots lmdb` names the newest complete
  `<time>`). Garage's recovery page shows `cp -r snapshots/<time> db.lmdb`, which does not fit what 2.6 writes: it
  would give `db.lmdb/db.lmdb`, not the `data.mdb` Garage opens
  ([reference](/docs/reference/external/garage-2-6-metadata-snapshots-layout-and-restore)). Start the app;
  in its shell `garage repair -a --yes tables`. Objects written after that snapshot are lost (one node: nothing to
  resync from). Then `make garage-selftest`. An extra snapshot on demand, before an upgrade or a repair (with
  `GARAGE_ADMIN_TOKEN` from `/garage` in the environment; it prints a JSON object whose `error` map is empty):

  ```sh
  curl -s -X POST -H "Authorization: Bearer $GARAGE_ADMIN_TOKEN" 'http://192.168.0.13:30190/v2/CreateMetadataSnapshot?node=self'
  ```

- **Lost `fast-pool` disk** (the operator decides each step; nothing here runs by itself):
  1. **First, within 48 hours: stop the replica's retention.** Disable the replication `garage-to-backup-pool` in
     TrueNAS, then run `make garage-replica-hold GARAGE_REPLICA_APPROVED=yes`. The replica's retention keeps counting
     after the source is lost: each hourly snapshot expires 48 h after its time and each daily one after 35 days. The
     guard keeps the newest copy of each dataset whatever happens; the hold keeps the others, so that an earlier point
     stays available if the newest turns out damaged. The newest replicated snapshot is the restore point. This
     procedure is designed; the restore exercise shows its restore path, not the copy back.
  2. New disk, pool `fast-pool` recreated, then the storage file applied **without** `fast-pool/garage` and its
     children (they come back from the replica; an empty dataset there would be in the way).
  3. Copy the replica back: a one-time local replication in TrueNAS (Data Protection → Replication Tasks, or the
     API's `replication.run_onetime`) from `backup-pool/backups/garage/fast-pool-garage` to `fast-pool/garage`,
     recursive, the newest snapshot; then `readonly` off on `fast-pool/garage` (the replica's property came with it).
     *Unverified until first done*: the exact form and its duration.
  4. `make truenas-storage-plan` (no change for Garage's datasets now; the owners 568:568 come back with the data),
     reinstall the app (steps 2 to 7 of the checklist; its secrets from `/garage`, or from the recovery bundle when
     Phase is down: below). The restored node keeps its identity, layout, buckets and keys: consumers keep their keys.
  5. `make garage-selftest`; the PostgreSQL archive (`make postgresql-backup-info`): WAL pushed to the lost disk after
     the last copy is missing (`PostgreSQLWALSegmentsMissing`): take a full backup at once (`make
     postgresql-backup-now POSTGRESQL_BACKUP_NOW_APPROVED=yes POSTGRESQL_BACKUP_TYPE=full`); then enable the replication again: it continues incrementally from the restored
     snapshot, the newest one both sides share. Then `make garage-replica-release GARAGE_REPLICA_APPROVED=yes`.
- **Upgrade**: TrueNAS shows a newer catalog version; read Garage's release notes and the admin API changes, take a
  metadata snapshot (above), put the version in `garage.yaml`, `truenas-plan`, `truenas-apply`, self-test; the hourly
  ZFS snapshot from before the upgrade is the way back. No Renovate rule covers TrueNAS catalog versions (Renovate has
  no datasource for the TrueNAS catalog); `truenas-plan` and the app list in TrueNAS are where an update shows.

### Recovery credentials (proposal, #720; decision pending)

Garage's reinstallation reads `/garage` from Phase (`GARAGE_RPC_SECRET`, `GARAGE_ADMIN_TOKEN`,
`GARAGE_METRICS_TOKEN`). Phase's database is in the shared PostgreSQL, whose repository is in Garage: with `fast-pool`
lost and Phase down too, the chain is circular. **Proposal**: make `/garage` a bootstrap path of the recovery bundle
(ADR-004), beside `/postgresql`, `/phase` and `/pbs`, so that Garage can be reinstalled with nothing but the age
identity. The lead's step, the way `/pbs` became one: add `"/garage"` to `bootstrap_paths` in `doku-secrets.toml`
with the matching default in the secrets tool and its test, export the bundle again with the tool's `recovery-export`
(it reads the values from the store and writes the encrypted bundle; nothing is shown), and hand the operator the new
bundle for the copy outside the homelab. No value appears in Git, a terminal or a work package. Not done by #720 (the
brief: propose, do not change the bundle); the lead opens the decision work package. What the exercise proves on its
own: a one-node Garage restored from the replica starts and serves its data with a throwaway RPC secret and admin
token. So the stored values are not what makes the data readable. What they keep unchanged is the tooling, the
metrics scrape and the app's form after a reinstallation. Until the decision, a reinstallation without Phase uses new
values: the consumers' S3 keys live in the metadata and keep working.

## Monitoring

- Probe `garage` (`/health`) on the observability VM: `ServiceNotAnswering` after 5 minutes.
- Scrape job `garage` (admin port, bearer `GARAGE_METRICS_TOKEN` from `/etc/alloy-garage/metrics-token`); alerts in group `garage` of
  `services/observability/alerts.yml`: `GarageDown` (critical), `GarageUnhealthy`, `GarageAlmostFull` (under 15 %
  free on the data or metadata dataset), `GarageBlockErrors`. They go through the existing Alertmanager route.
- `TrueNASAppDown` (app `garage`), `TrueNASPoolUnhealthy` and `TrueNASPoolFilling` / `TrueNASPoolNearlyFull`
  (`fast-pool`) from the NAS's own exporter.
- Snapshots and replica (#720), from the same exporter: `TrueNASSnapshotStale` (a task's newest snapshot older than
  its period by a quarter plus 15 minutes; a task with no snapshot yet waits that long after it first appears, #756),
  `TrueNASSnapshotTaskFailed`, `TrueNASReplicationFailed`, `TrueNASReplicationRunningLong` (critical: a run longer
  than twice the period of the tasks it follows; check for a resume token first, the loop of a partial receive,
  "Before a rollback" step 5, else a backlog after an outage) and
  `TrueNASReplicaStale` (critical: the newest snapshot on `backup-pool` over two hours old, or none two hours after
  the replication appeared), `TrueNASReplicationMissing`
  and `TrueNASSnapshotTasksMissing` (declared in the storage file, absent on TrueNAS: both fire until it is applied),
  `TrueNASProtectionUnread` (the exporter cannot read them; its other series are still served),
  `TrueNASReplicaSnapshotsDropped` (critical: more than three fewer snapshots on the replica than in the last three
  hours, a forced receive after a rollback or a deletion; expected once after `make garage-replica-release`, when the
  expired snapshots the holds kept go at the next run), `TrueNASReplicaUnguarded` (critical: a newest copy without
  the guard's hold for 30 minutes, or a replica that does not exist or has no snapshot once the replication has been
  reported for two hours), `TrueNASReplicaHeld` (holds other than the guard's for three days: release them
  once the rollback or recovery is over), `TrueNASQuotaFilling` / `TrueNASQuotaNearlyFull` on
  `backup-pool/backups/garage`. Two limits of these rules (#756): the exporter keeps a run's RUNNING start in its
  memory, so a restart of the exporter (the rollout after a change of its script included) starts the count again and
  delays `TrueNASReplicationRunningLong` by up to its bound, while `TrueNASReplicaStale` still covers the replica's
  age; and the never-run exemption of `TrueNASSnapshotStale` counts from the task's series one bound earlier, so after
  a gap in the series it starts again. Garage's live datasets have a refquota, not a quota: `GarageAlmostFull` watches their
  room, `TrueNASSnapshotSpaceLarge` their snapshots (more than twice their live data, `truenas_dataset_live_bytes`,
  and over 10 GiB).

## Verification

- `make truenas-check`: the install path on a fake TrueNAS session (owner of the host paths against `run_as`, an
  installation run alone) and the values against the catalog's form; `make truenas-storage-check`: the owner.
- `make garage-buckets-check`: `tests/garage.py`, fake admin API and fake S3 (signatures checked).
- `.venv/bin/python tests/edge.py` (the interface's route: forward authentication, the exact path set), `tests/authentik.py`, `tests/access.py`, `tests/service-integration.py`, `tests/data-services.py`, `tests/observability.py`.
