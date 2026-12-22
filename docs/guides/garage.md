---
title: Garage
description: 'The central S3 service on TrueNAS: deployment checklist, adding a consumer, metadata backup, recovery, path vs virtual-host style'
published: true
tags:
- guide
- current
- garage
- s3
- truenas
- data-services
editor: markdown
date: '2026-12-21T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# Garage

> **ID:** GUIDE-garage · **Type:** guide · **Status:** current · **Updated:** 2026-12-21 · **Source:** Homelab/homelab-iac · commit [5467caa5eaf4](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/5467caa5eaf429706067a9aec8d31546a3c39cd7/docs/guides/garage.md) · `docs/guides/garage.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/garage.md)
>
> **Related:** [TASK-068 — Garage on TrueNAS: s3.doku-lab.net, scoped buckets and keys, compatibility and negative-access tests](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-068-garage-on-truenas-s3-doku-lab-net-scoped-buckets-and-keys-co.md) · [TASK-065 — Storage foundation on backup-pool: datasets, zvols and quotas as code, capacity monitoring](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-065-storage-foundation-on-backup-pool-datasets-zvols-and-quotas.md) · [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md) · [TASK-071 — Object-storage consolidation: Plane's bundled MinIO and other S3 consumers move to Garage](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-071-object-storage-consolidation-plane-s-bundled-minio-and-other.md) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [Garage v2 admin API](/docs/reference/external/garage-v2-admin-api) · [Plane 1.5.1 on an external S3 store, and Garage v2.6.0's S3 API](/docs/reference/external/plane-1-5-1-external-s3-and-garage-s3-api) · [Plane Community Edition on k3s](/docs/guides/plane) · [Data services: inventory and consolidation](/docs/architecture/data-services) · [TrueNAS: metrics, alerts, apps and storage as files](/docs/guides/truenas-metrics-alerts-and-apps-as-files) · [Adding a service](/docs/guides/adding-a-service)

Garage is DokuLab's one S3 service ([ADR-023](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage)):
the TrueNAS community catalog app (catalog 1.3.0, Garage v2.6.0) on the NAS, described in
[`services/truenas/apps/garage.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/truenas/apps/garage.yaml). Each consumer gets its own bucket
and its own key, created by code from [`services/garage/buckets.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/garage/buckets.yaml). Admin
API reference: [REF-garage-v2-admin-api](/docs/reference/external/garage-v2-admin-api).

## What runs where

| Part | Where | Notes |
|---|---|---|
| Garage, one node, replication factor 1 | TrueNAS app `garage`, 2 CPUs, 2 GiB | one copy of every object: **not resilient** |
| Disk (since 2026-12-06) | pool `fast-pool`: one NVMe disk (1 TB, pve-core's former boot disk), a single-disk stripe | **one disk, not redundant; nothing on it is backed up today**. Moved from `backup-pool` (USB) on 2026-12-06; the old datasets `backup-pool/garage*` were deleted by the operator on 2026-12-07: **no copy of Garage exists on `backup-pool`**, and its data has no backup (decision pending, #737, #738) |
| Data | `/mnt/fast-pool/garage/data` (dataset quota 120 GiB, TASK-065) | on `fast-pool` |
| Metadata (LMDB) | `/mnt/fast-pool/garage/meta` (quota 10 GiB) | fsync on; a snapshot every 6 hours |
| Metadata snapshots | the app's volume `metadata_snapshots` in TrueNAS's apps dataset `fast-pool/ix-apps` | **the same disk as the metadata** since 2026-12-06 (they were on another disk before): they cover a corrupt database, not a lost disk; Garage keeps the last two |
| Configuration file | the app's volume `config` | rewritten from the form at every start |
| S3 API | port 30188 on 192.168.0.13 only, `https://s3.doku-lab.net` through the edge pair (LAN only) | path style, region `garage` |
| Admin API | `http://192.168.0.13:30190`, bound to that address only, **not routed** | `/health`, `/metrics` (token), `scripts/garage-buckets.py` |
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
  answers without one (`200` or `503`, no data). Accepted: the Homepage card and the blackbox probe read it.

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
   `scripts/secrets.py run /switch /garage -- make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes` (probe and
   scrape on the observability VM); `scripts/secrets.py run /netbox -- make netbox-plan` shows the two services on
   `truenas`, then `… make netbox-apply NETBOX_APPLY_APPROVED=yes`. The Homepage card follows `main` through Argo CD.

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
all quotas to **at most two thirds** of the layout's capacity (120 GiB: at most 80 GiB). Today the sum is exactly 80:
`doku-pg-backup` 40, `openproject-attachments` 20, `penpot-assets` 20. A further quota, or a larger one, means lowering
another first, or a decision to raise the bound.

Why two thirds. The bound was one half when TASK-070 set it (commit `9b29c557c`). It kept room for the buckets without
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
| Nextcloud (TrueNAS catalog app) | files on `tank/nextcloud/data` | S3 primary storage exists but cannot be switched for an existing installation \[unverified\] | stays; TASK-074 moves only its database |
| Vaultwarden, Home Assistant, media backups | local disks (`/var/lib/vaultwarden`, the VM, the workstation) | not assessed | stay: recovery-critical or not object stores; candidates for TASK-070's copies |
| OpenTofu state | local on the workstation | the S3 backend exists | stays: remote state is deliberately postponed ([handoff](/docs/handoff)) |
| `garage-selftest` | two test buckets | — | consumer since TASK-068 |

`services/data-services-exceptions.yaml` needs no new entry: the scan finds no bundled object store (Plane's left with
Plane, TASK-126).

## Backup and recovery

- **What holds state**: the metadata database (buckets, keys, object index) and the data blocks. The data is a
  single copy on `fast-pool`'s one disk, **backed up by nothing today**: no copy on `backup-pool` (the old datasets
  there were deleted on 2026-12-07); its backup lands on `backup-pool` ([pools](/docs/architecture/data-services#truenas-storage))
  once the operator decides it (#737, #738). Only a consumer's own copy exists twice (Penpot's assets, #685).
- **Metadata snapshots**: every 6 hours into the `metadata_snapshots` volume (Garage keeps two), on the same disk
  as the metadata: a snapshot there is not a backup. An extra one on
  demand, before an upgrade or a repair:

  ```sh
  curl -s -X POST -H "Authorization: Bearer $GARAGE_ADMIN_TOKEN" 'http://192.168.0.13:30190/v2/CreateMetadataSnapshot?node=self'
  ```

  (under `scripts/secrets.py run /garage -- sh -c '…'`; prints a JSON object whose `error` map is empty).
  ZFS snapshots of `fast-pool/garage/meta` are a second layer (same disk again); LMDB may be mid-write in one, so prefer Garage's.
- **Corrupted metadata** (after a power cut): stop the app; in `/mnt/fast-pool/garage/meta` move `db.lmdb` to
  `db.lmdb.bak`; copy the newest snapshot directory from the snapshots volume to `db.lmdb`; start the app; in its
  shell `garage repair -a --yes tables`. Objects written after the snapshot are lost (one node: nothing to
  resync from). Then `make garage-selftest`.
- **Lost `fast-pool` disk**: the data, the metadata and its snapshots are gone together. Recreate the datasets (TASK-065), reinstall (steps 2 to 7), restore from
  TASK-070's copies; consumers keep their names but get new keys (`garage-buckets-apply` writes them).
- **Upgrade**: TrueNAS shows a newer catalog version; read Garage's release notes and the admin API changes, take a
  snapshot, put the version in `garage.yaml`, `truenas-plan`, `truenas-apply`, self-test. No Renovate rule covers
  TrueNAS catalog versions (Renovate has no datasource for the TrueNAS catalog); `truenas-plan` and the app list
  in TrueNAS are where an update shows.

## Monitoring

- Probe `garage` (`/health`) on the observability VM: `ServiceNotAnswering` after 5 minutes.
- Scrape job `garage` (admin port, bearer `GARAGE_METRICS_TOKEN` from `/etc/alloy-garage/metrics-token`); alerts in group `garage` of
  `services/observability/alerts.yml`: `GarageDown` (critical), `GarageUnhealthy`, `GarageAlmostFull` (under 15 %
  free on the data or metadata dataset), `GarageBlockErrors`. They go through the existing Alertmanager route.
- `TrueNASAppDown` (app `garage`), `TrueNASPoolUnhealthy` and `TrueNASPoolFilling` / `TrueNASPoolNearlyFull`
  (`fast-pool`) from the NAS's own exporter.

## Verification

- `make truenas-check`: the install path on a fake TrueNAS session (owner of the host paths against `run_as`, an
  installation run alone) and the values against the catalog's form; `make truenas-storage-check`: the owner.
- `make garage-buckets-check`: `tests/garage.py`, fake admin API and fake S3 (signatures checked).
- `.venv/bin/python tests/edge.py`, `tests/service-integration.py`, `tests/data-services.py`, `tests/observability.py`.
