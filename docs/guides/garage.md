---
id: GUIDE-garage
title: Garage
summary: "The central S3 service on TrueNAS: deployment checklist, adding a consumer, ZFS snapshots and the replica on backup-pool, restore exercise, recovery, path vs virtual-host style"
type: guide
status: current
importance: 3
created: 2026-12-04
updated: 2026-12-22
tags: [guide, garage, s3, truenas, data-services]
topics: [garage, s3, object-storage, truenas, buckets, backup]
source_paths: [services/truenas/apps/garage.yaml, services/truenas/storage.yaml, scripts/garage-restore.py, ansible/playbooks/restore-exercise-garage.yml, tests/garage-restore.py, services/truenas/schemas/garage-1.3.0.json, scripts/truenas-apps.py, services/garage/buckets.yaml, scripts/garage-buckets.py, scripts/garage-selftest.py, tests/garage.py, tests/truenas.py, ansible/vars/edge.yml, services/observability/alerts.yml, services/observability/infrastructure.alloy]
related: [TASK-068, TASK-065, TASK-070, TASK-071, ADR-023, ADR-020, ADR-004, REF-garage-v2-admin-api, REF-truenas-25-10-periodic-snapshot-and-replication-tasks, REF-plane-external-s3-garage, GUIDE-plane, ARCH-data-services, GUIDE-truenas-metrics-alerts-and-apps-as-files, GUIDE-adding-a-service]
---

# Garage

Garage is DokuLab's one S3 service ([ADR-023](../decisions/ADR-023-data-services-postgresql-first-on-the-shared-cluster-garage.md)):
the TrueNAS community catalog app (catalog 1.3.0, Garage v2.6.0) on the NAS, described in
[`services/truenas/apps/garage.yaml`](../../services/truenas/apps/garage.yaml). Each consumer gets its own bucket
and its own key, created by code from [`services/garage/buckets.yaml`](../../services/garage/buckets.yaml). Admin
API reference: [REF-garage-v2-admin-api](../reference/external/garage-v2-admin-api.md).

## What runs where

| Part | Where | Notes |
|---|---|---|
| Garage, one node, replication factor 1 | TrueNAS app `garage`, 2 CPUs, 2 GiB | one copy of every object: **not resilient** |
| Disk (since 2026-12-06) | pool `fast-pool`: one NVMe disk (1 TB, pve-core's former boot disk), a single-disk stripe | **one disk, not redundant**. Moved from `backup-pool` (USB) on 2026-12-06 (the old datasets there deleted on 2026-12-07). Its copy: hourly ZFS snapshots replicated to `backup-pool` (#720, [Backup and recovery](#backup-and-recovery)); **until the lead applies them, no copy exists** |
| Data | `/mnt/fast-pool/garage/data` (dataset quota 120 GiB, TASK-065) | on `fast-pool` |
| Metadata (LMDB) | `/mnt/fast-pool/garage/meta` (quota 10 GiB) | fsync on; Garage's own snapshot every hour |
| Metadata snapshots | `/mnt/fast-pool/garage/metadata-snapshots` (quota 1 GiB, #720; before: the app's volume in `fast-pool/ix-apps`) | Garage keeps the last two; inside the recursive ZFS snapshot of `fast-pool/garage`, so they travel to `backup-pool` with the rest |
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
4. Its row in the [data-service inventory](../architecture/data-services.md) names the bucket.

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
  40 GiB; the sizing rule of the [PostgreSQL backups guide](postgresql-backups.md) (peak under 32 GiB) holds.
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
[reference](../reference/external/plane-1-5-1-external-s3-and-garage-s3-api.md)).

## S3 consumers (audit, TASK-071)

Every S3 consumer or bundled object store the repository defines or documents, 2026-12-05 (search of `services/`,
`ansible/`, `terraform/`, `windmill/`, `docs/` for MinIO, S3, buckets and object-storage settings). Support of an
external endpoint is "verified" only where the reference named was read for the installed version; everything else is
marked unverified and must be checked before a move. Garage is one node on one disk (`fast-pool`, NVMe, since 2026-12-06): **not highly available and
not a backup** (neither a second copy nor 3-2-1); a consumer that moves here needs its own copy elsewhere.

| Consumer | What it stores, where today | External S3, path style, custom region | Outcome |
|---|---|---|---|
| Plane (chart plane-ce 1.9.2, Plane v1.5.1; decommissioned, TASK-126) | attachments, uploads, exports: the chart's bundled MinIO (Silo), 10 GiB on `nvme-shared` (storage-01) | **yes**: `USE_MINIO=0`, `AWS_S3_ENDPOINT_URL`, `AWS_REGION`; boto3 sends path style to a custom endpoint; the browser reaches the endpoint by presigned URL (verified: [reference](../reference/external/plane-1-5-1-external-s3-and-garage-s3-api.md)) | **migrate now** (TASK-071): bucket `plane-uploads`, keys `plane-uploads` (read, write), `plane-uploads-read`, `plane-uploads-admin` (owner, CORS only), reversible switch, [Plane guide](plane.md#object-storage). Plane's live attachments then sit on `fast-pool`, one NVMe disk without redundancy or backup (on `backup-pool`, the USB disk shared with PBS, until 2026-12-06; ADR-023 allows it; not a PVC, so ADR-012 holds); the bundled MinIO stays as the hourly-mirrored second copy, and its exception stays, until TASK-070's backups exist and it is retired |
| Backups of PostgreSQL and the applications (TASK-070) | nothing scheduled yet | the dump tools write files; an S3 client puts them | **migrate later**, TASK-070: a bucket and key per backup producer, plus a copy that does not live on this disk |
| Proxmox Backup Server (TASK-066) | its datastore, a zvol on `backup-pool` | not used | **never through Garage**: PBS recovery must not depend on Garage (operator's rule); no S3 datastore |
| Windmill (chart 4.0.324, in k3s) | jobs, logs and results in `doku-pg` | its object-storage settings: unverified | nothing to move: the chart's `minio.enabled: false` (`services/windmill/values.yaml`), no bundled store |
| Loki (observability VM, role `observability`) | logs, `object_store: filesystem` on the VM's data disk | Loki's S3 storage: unverified for the pinned version | stays on its filesystem: monitoring of the NAS must not depend on the NAS; no bundled object store, so no exception entry. No VictoriaLogs is deployed |
| Forgejo (TrueNAS catalog app) | repositories, LFS, attachments: `tank/forgejo_repos` and the app's datasets | Forgejo's `[storage]` MinIO type: unverified for the running version | stays local: the source of truth is not migrated early (AGENTS.md) and must not depend on Garage (ADR-020); its database is TASK-073 |
| Authentik | media (icons) on its volume | its S3 media backend: unverified | stays: authentication must not depend on Garage; negligible data |
| NetBox (chart 8.3.107) | images and attachments: none in use | django-storages S3: unverified | nothing to move; revisit if NetBox gets attachments |
| Wiki.js (chart wiki 3.5.0) | pages and assets in `doku-pg` | storage targets: unverified for 3.x | nothing to move; a backup target belongs to TASK-070/TASK-088 |
| Renovate (CronJob) | its cache, the pod's lifetime | an S3 repository cache: unverified | nothing to move (a cache) |
| Nextcloud (TrueNAS catalog app) | files on `tank/nextcloud/data` | S3 primary storage exists but cannot be switched for an existing installation [unverified] | stays; TASK-074 moves only its database |
| Vaultwarden, Home Assistant, media backups | local disks (`/var/lib/vaultwarden`, the VM, the workstation) | not assessed | stay: recovery-critical or not object stores; candidates for TASK-070's copies |
| OpenTofu state | local on the workstation | the S3 backend exists | stays: remote state is deliberately postponed ([handoff](../handoff.md)) |
| `garage-selftest` | two test buckets | — | consumer since TASK-068 |

`services/data-services-exceptions.yaml` needs no new entry: the scan finds no bundled object store (Plane's left with
Plane, TASK-126).

## Backup and recovery

Designed by #720 on the operator's decisions (#737, #738); **applied by the lead** (the order below). What holds
state: the metadata database (buckets, keys, object index, the node's identity and layout) and the data blocks, on
`fast-pool`'s one disk.

| Layer | What | Frequency, retention | Covers |
|---|---|---|---|
| ZFS snapshots on `fast-pool` | `fast-pool/garage` recursive (`data`, `meta`, `metadata-snapshots`): `garage-hourly-*`, `garage-daily-*` (`services/truenas/storage.yaml`) | every hour at :00, kept 48 h; every day at 00:30, kept 35 d | a deleted object, a bad consumer, a broken upgrade; **not** the disk |
| Replica on `backup-pool` | `backup-pool/backups/garage/fast-pool-garage`, the replication `garage-to-backup-pool` (local, incremental, after each snapshot) | its own retention: 48 h, the daily snapshots 35 d | the loss of `fast-pool`'s disk |
| Garage's metadata snapshots | `metadata-snapshots` (hourly, the last two) | inside both layers above | a database that does not open |

- **Consistency, established**: zettarepl takes `zfs snapshot -r fast-pool/garage@…`, and OpenZFS creates recursive
  snapshots "all … at the same time", atomically
  ([REF](../reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks.md)): an object's blocks and the
  metadata that points at them are from one instant, the state a power cut leaves. LMDB is built to reopen from that
  state (copy-on-write, `metadata_fsync` on); if it does not, Garage's hourly metadata snapshot in the same ZFS
  snapshot is the fallback (below). The restore exercise shows which one serves; until it has run, this is designed,
  not proven.
- **What the replica's options protect**: read-only (`readonly` REQUIRE: a replica someone made writable stops the
  replication instead of being reset), never from scratch (a source recreated or replaced makes the replication fail
  rather than wipe the replica), no full `-R` stream, the source's snapshots held until sent, and a retention
  independent of the source's: an old snapshot deleted on `fast-pool`, or the whole dataset, lives on in the replica
  for its own 48 h or 35 d. The tool refuses any other value (`scripts/truenas-storage.py`, `UNSAFE`).
- **What they do not protect: a rollback or a deletion of the newest snapshots on `fast-pool`.** Every receive is
  forced (`zfs recv -F`). A forced incremental receive destroys the replica's snapshots newer than the base it starts
  from, which is the newest snapshot both sides share. So the run after a recursive rollback of `fast-pool/garage` to
  10:00, or after deleting 11:00 and 12:00 by hand, destroys the replica's 11:00 and 12:00 too. Verified in OpenZFS's
  receive code and zettarepl 25.10.7, which does not check for this first
  ([REF](../reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks.md#behaviour-the-tool-relies-on)).
  The protection is a ZFS user hold. A held snapshot cannot be destroyed: that receive then fails
  (`TrueNASReplicationFailed`) instead of destroying anything, and retention skips the held snapshot. TrueNAS places
  no hold by itself, so the procedure below ("Before a rollback") is required. A standing hold, for example a
  scheduled job holding the newest daily snapshot, would need a job with a TrueNAS write key: a decision for the lead,
  not part of #720. `TrueNASReplicaSnapshotsDropped` (critical) reports a loss after the fact.
- **RPO**: about **1 h 15** from `backup-pool` after the loss of `fast-pool` (the newest copy is at most one hour plus
  the replication's run old; `TrueNASReplicaStale` fires at two hours); about one hour for anything a snapshot on
  `fast-pool` can repair.
- **RTO** (estimated, not measured): once the disk is replaced, the copy back of what Garage holds (USB speed: minutes
  per 10 GiB), the app's reinstallation and the checks: one to two hours. The restore exercise measures the restore
  from a clone, not the copy back.
- **What it does not cover**: the NAS chassis, its power supply and its controller are one failure domain for both
  pools; nothing leaves the house (the backup matrix's *Outside `backup-pool`*). Garage has **no S3 versioning or
  object lock**: an object overwritten or deleted through S3 is gone from Garage at once and lives on only in the
  snapshots, 48 h for the hourly ones and 35 d for the daily ones; one you must keep longer is gone after that.
- **Room on `fast-pool`**: Garage's three live datasets are capped by `refquota` (120 GiB, 10 GiB, 1 GiB), which
  counts only their live data, not by a `quota`, which would count their snapshots. With a quota, the snapshots would
  turn into write errors in production Garage. Those snapshots are 35 days of deleted blocks on `data`, a full copy
  of the metadata database every hour on `metadata-snapshots` (about 83 kept), and everything the replication holds
  while it fails. They take room from `fast-pool` itself instead (`TrueNASPoolFilling`), and `GarageAlmostFull`
  watches the room under each refquota. Applying the file removes the quotas set before #720: raising a ceiling is
  never refused.
- **Room on `backup-pool`**: the replica's parent `backup-pool/backups/garage` holds 20 GiB, provisional until the
  capacity budget (#733); `TrueNASQuotaFilling` warns at 80 %. The replica holds what Garage holds (3.6 GiB in
  2026-12) plus what was written and deleted within 35 days. PostgreSQL's repository is most of that: each weekly full
  backup of size F stays pinned 35 days after it expires, about 5 x F, plus the WAL of those days. **Before the
  apply** the lead reads the repository's size (`make postgresql-backup-info`). If 5 x F and the WAL do not fit in
  about 15 GiB, the quota is raised (a decision under #733) before the replication starts. When the quota fills, the
  receive fails (`TrueNASReplicationFailed`): raise the quota in the storage file; never shorten the retention under
  pressure without a decision. Held snapshots never expire (`TrueNASReplicaHeld` after three days).

### Applying it (the lead)

1. The repository's size first (`make postgresql-backup-info`, "Room on `backup-pool`" above): the 20 GiB must hold
   about five full backups and their WAL, or the quota is raised by a decision before the apply.
2. `make truenas-storage-plan` (store path `/truenas`): it shows `fast-pool/garage/metadata-snapshots` and
   `backup-pool/backups/garage` to create, on `data` and `meta` the quota removed and the refquota set, the eight
   snapshot tasks and the replication; nothing else changes. Then
   `make truenas-storage-apply TRUENAS_STORAGE_APPROVED=yes`.
3. Garage's metadata snapshots on their dataset, hourly: `make truenas-plan TRUENAS_APPS=garage`, then the apply.
   **This restarts Garage**: every S3 client waits for it (a minute or two), PostgreSQL's WAL archiving included
   (`archive-push` retries; the asynchronous queue absorbs it; `PostgreSQLWALArchiveWaiting` may fire briefly), and
   OpenProject's and Penpot's uploads. The old metadata snapshots stay in the app's volume until TrueNAS removes it.
4. After the next hour: `TrueNASReplicaStale` silent, the replica holding a `garage-hourly-*` snapshot; then the
   restore exercise.

### Restore exercise

`make garage-restore-exercise` (the Makefile's comment gives every step): a clone of the newest replicated snapshot
on `backup-pool`, never the live datasets, the replica itself or a live key, mounted on a disposable VM; Garage
v2.6.0 started there from it with a throwaway RPC secret and admin token, every port on 127.0.0.1 (with another RPC
secret the live node refuses any handshake, and the copied peer list is removed); then the check: node id and layout
as live, every bucket, key and grant as live (a live one created after the snapshot excepted), up to five objects per
bucket read whole, size and MD5 against the ETag. With `GARAGE_RESTORE_POSTGRESQL=yes` (#718) the PostgreSQL restore
drill runs next in the same VM against the restored Garage, with the read-only key's restored copy, recovered to the
snapshot's time minus 45 minutes: PostgreSQL as after the loss of `fast-pool`. Always, pass or fail, the throwaway
Garage, the NFS shares and the clones are removed.

```sh
make disposable-vm-up DISPOSABLE_NAME=lab-disp-01 DISPOSABLE_SIZE=medium
# store paths /truenas, /garage and /postgresql in the environment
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

**What it rehearses, and what it does not**: it rehearses the path from the replica alone: a clone of `backup-pool`,
a Garage started from nothing but the copied files, and pgBackRest restoring PostgreSQL from that Garage. That is the
path after the loss of `fast-pool`. Its expectations come from live systems, because they are what proves the copy
right: the live Garage's buckets, keys and grants, and for the drill, the backup to restore and its marker row, read
on the production primary from the live repository (`drill-expect`). After a real loss neither exists. The backup is
then chosen from the restored repository (`pgbackrest info` against the restored Garage) and nothing is compared.

A clone pins its origin snapshot on the replica. Retention cannot delete that snapshot (zettarepl logs it as cloned
and goes on), and its space stays taken for as long as the clone exists. The cleanup always removes the clones; if it
failed, run `make garage-restore-cleanup GARAGE_RESTORE_APPROVED=yes` the same day. Leftovers of an earlier run stop
a new exercise before anything is created, and that refusal removes nothing. Record on the work package: the
snapshot, each check line, the drill's result and the times.

### Before a rollback or a snapshot deletion on `fast-pool`

Either one makes the replication's next run destroy the replica's copies of the snapshots that are gone (above). In
order:

1. **Prefer a clone to a rollback.** A deleted or overwritten object comes back from a clone of the snapshot through a
   throwaway Garage (the exercise's way), which touches neither `fast-pool/garage` nor the replica. A rollback brings
   back every bucket at once and is the operator's decision.
2. Disable the replication `garage-to-backup-pool` (TrueNAS → Data Protection → Replication Tasks; the next
   `make truenas-storage-plan` shows it disabled, and applying the file enables it again).
3. `make garage-replica-hold GARAGE_REPLICA_APPROVED=yes` (store path `/truenas`): a hold on every snapshot of the
   replica and its children.
4. Roll back or delete on `fast-pool` (the operator's decision).
5. Enable the replication again. While the replica holds snapshots newer than the source's newest, every run fails
   (`TrueNASReplicationFailed`; `TrueNASReplicaStale` after two hours). Those copies are the state the rollback
   discarded. Keep them as long as they may be needed. To keep one for longer, copy it first with a one-time local
   replication into its own dataset under `backup-pool/backups/garage` (the quota counts it). Then
   `make garage-replica-release GARAGE_REPLICA_APPROVED=yes`: the next run destroys them and continues from the
   rollback point.

### Recovery

- **A deleted or overwritten object, a bad consumer** (`fast-pool` intact): find the snapshot before the damage
  (TrueNAS, Datasets → Snapshots), clone it and copy the object out through a throwaway Garage (the exercise's way).
  Rolling the whole of `fast-pool/garage` back brings **every** bucket back and is the operator's decision. Before it,
  follow "Before a rollback" above, or the replica loses its newer copies.
- **Corrupted metadata** (after a power cut): stop the app; in `/mnt/fast-pool/garage/meta` move `db.lmdb` to
  `db.lmdb.bak`; copy the newest complete directory of `/mnt/fast-pool/garage/metadata-snapshots` to `db.lmdb`
  (`scripts/garage-restore.py pick-metadata <that directory> lmdb` names it, run as uid 568); start the app;
  in its shell `garage repair -a --yes tables`. Objects written after that snapshot are lost (one node: nothing to
  resync from). Then `make garage-selftest`. An extra snapshot on demand, before an upgrade or a repair (with
  `GARAGE_ADMIN_TOKEN` from `/garage` in the environment; it prints a JSON object whose `error` map is empty):

  ```sh
  curl -s -X POST -H "Authorization: Bearer $GARAGE_ADMIN_TOKEN" 'http://192.168.0.13:30190/v2/CreateMetadataSnapshot?node=self'
  ```

- **Lost `fast-pool` disk** (the operator decides each step; nothing here runs by itself):
  1. **First, within 48 hours: stop the replica's retention.** Disable the replication `garage-to-backup-pool` in
     TrueNAS, then run `make garage-replica-hold GARAGE_REPLICA_APPROVED=yes`. The replica's retention keeps counting
     after the source is lost: each hourly snapshot expires 48 h after its time and each daily one after 35 days. If
     nobody acts for two days, the newest point left is the last daily snapshot, up to a day older than the newest
     hourly one. The newest replicated snapshot is the restore point.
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
  its period by a quarter plus 15 minutes), `TrueNASSnapshotTaskFailed`, `TrueNASReplicationFailed` and
  `TrueNASReplicaStale` (critical: the newest snapshot on `backup-pool` over two hours old), `TrueNASReplicationMissing`
  and `TrueNASSnapshotTasksMissing` (declared in the storage file, absent on TrueNAS: both fire until it is applied),
  `TrueNASProtectionUnread` (the exporter cannot read them; its other series are still served),
  `TrueNASReplicaSnapshotsDropped` (critical: more than three fewer snapshots on the replica than in the last three
  hours, a forced receive after a rollback or a deletion), `TrueNASReplicaHeld` (snapshots held for three days: release
  them once the rollback or recovery is over), `TrueNASQuotaFilling` / `TrueNASQuotaNearlyFull` on
  `backup-pool/backups/garage`. Garage's live datasets have a refquota, not a quota: `GarageAlmostFull` watches them.

## Verification

- `make truenas-check`: the install path on a fake TrueNAS session (owner of the host paths against `run_as`, an
  installation run alone) and the values against the catalog's form; `make truenas-storage-check`: the owner.
- `make garage-buckets-check`: `tests/garage.py`, fake admin API and fake S3 (signatures checked).
- `.venv/bin/python tests/edge.py`, `tests/service-integration.py`, `tests/data-services.py`, `tests/observability.py`.
