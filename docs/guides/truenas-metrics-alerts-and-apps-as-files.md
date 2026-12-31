---
title: 'TrueNAS: metrics, alerts, apps and storage as files'
description: How the NAS is watched, and how its apps and its datasets, zvols and NFS shares are described, compared and applied from the repository
published: true
tags:
- guide
- current
editor: markdown
date: '2026-12-30T00:00:00.000Z'
dateCreated: '2026-11-27T00:00:00.000Z'
---

# TrueNAS: metrics, alerts, apps and storage as files

> **ID:** GUIDE-truenas-metrics-alerts-and-apps-as-files · **Type:** guide · **Status:** current · **Updated:** 2026-12-30 · **Source:** Homelab/homelab-iac · commit [65691d10d74b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/65691d10d74bc8746982f43963c87bf2c132052b/docs/guides/truenas-metrics-alerts-and-apps-as-files.md) · `docs/guides/truenas-metrics-alerts-and-apps-as-files.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/truenas-metrics-alerts-and-apps-as-files.md)
>
> **Related:** [TASK-065 — Storage foundation on backup-pool: datasets, zvols and quotas as code, capacity monitoring](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-065-storage-foundation-on-backup-pool-datasets-zvols-and-quotas.md)

The NAS (TrueNAS 25.10, `192.168.0.13`) is not built from this repository, but since 2026-11-27 it is watched and
its apps are described here ([TASK-037](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-037-truenas-under-management-metrics-in-grafana-apps-as-code-hou.md)).
The apps stay on the NAS; their datasets are on `fast-pool` since 2026-12-06 (*Pools* below). Since 2026-12-04 the datasets, zvols, quotas and NFS shares that the program needs are
described here too ([TASK-065](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-065-storage-foundation-on-backup-pool-datasets-zvols-and-quotas.md));
pools, permissions and every dataset or share not in that file are still not managed from here.

## Access

- User `homelab-iac` (Full Admin) on TrueNAS; its API key is `TRUENAS_API_KEY` in the store path `/truenas`.
- The interface and the API are on HTTPS port 444 (`wss://192.168.0.13:444/api/current`). Never send the key
  over plain HTTP (port 81): TrueNAS revokes a key it saw without TLS.
- Everything here uses the JSON-RPC API over a WebSocket. The REST API (`/api/v2.0`) is deprecated.
- Homepage's NAS card reads the same metrics from VictoriaMetrics: it holds no NAS key and never calls the NAS.
- An apply that TrueNAS refuses with "Invalid compose configuration: Timed out waiting for response" changed nothing:
  the NAS validates the file with a short time limit and was too busy. Run it again when the NAS is quieter.

## Metrics, dashboard and alerts

Two sources, both read by Alloy under `job="truenas"`:

| Source | What | Where |
|---|---|---|
| Graphite stream | processor, load, memory, ZFS cache, disk and network activity, every 15 s | TrueNAS pushes to `192.168.0.45:9109` (Reporting → Exporters); `services/observability/truenas.yaml`, names in `truenas-mapping.yml` |
| API exporter | pools, datasets (used, available, quota), disk temperatures, apps, alerts; per snapshot task its newest snapshot, per replication its state, last success, how long it has been RUNNING, its period and the newest snapshot on its destination (#720, #756); per database dump its job's state, the file's time and size (#761) | `services/observability/truenas-exporter.py`, read-only calls, key in the Secret `truenas-api` |

- Dashboard: Grafana → Infrastructure → **TrueNAS** (`services/observability/dashboards/Infrastructure/truenas.json`).
- Alerts (`services/observability/alerts.yml`, group `truenas`, through Alertmanager to Discord): NAS silent, no
  metrics pushed, pool not healthy, disk over 50 °C, app not running, new critical alert in TrueNAS, snapshots and
  replications (#720: a stale snapshot, a failed task, a failed, stale or endlessly running replication, a declared one missing;
  [Garage guide](/docs/guides/garage#monitoring)), database dumps (#761: stale, missing, unread; [Forgejo backup](/docs/guides/forgejo-backup#budget-and-alerts)),
  and capacity:
  - per pool at 80 % (warning) and 90 % (critical), measured on the pool's root dataset as used / (used + available),
    so reservations count: the PBS zvol takes its 500 GiB of backup-pool the day it is created, written or not
    (the raw "space written" of the pool would not show it);
  - per dataset with a quota at 80 % and 90 % of the quota. The exporter publishes `truenas_dataset_used_bytes` and
    `truenas_dataset_quota_bytes` for every dataset that has a quota, whatever its depth.
  - The filesystem inside a zvol is invisible to ZFS: the PBS datastore's own fill is watched by PBS
    ([TASK-066](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten.md)), not here.
- `pve-pool` is left out of the pool alerts: its disk died in November 2026.
- After a restart of the Graphite exporter, TrueNAS takes a few minutes to reconnect.
- The API exporter's script reaches its pod through the ConfigMap `truenas-exporter`, whose name stays the same: the
  Deployment carries the script's SHA-256 as the annotation `doku-lab.net/truenas-exporter-sha256`, so a changed
  script rolls the pod when Argo CD syncs (#756). `tests/observability.py` fails until the annotation matches
  (`sha256sum services/observability/truenas-exporter.py`).
- Deploy: `make observability-deploy` (writes the Secret, needs the store path `/truenas` too).

## Apps as files

`services/truenas/apps/<name>.yaml` is what TrueNAS should run: a Compose project for a custom app, or the catalog
version and form values for a catalog app. Secrets are `${NAME}` placeholders filled from the store path `/truenas`,
or from the path a file names in `secrets` (`garage`: `/garage`; add it to `run`).

```
scripts/secrets.py run /truenas -- make truenas-plan
scripts/secrets.py run /truenas -- make truenas-apply TRUENAS_APPS_APPROVED=yes
scripts/secrets.py run /truenas -- .venv/bin/python scripts/truenas-apps.py export <app>
```

- `plan` lists what differs, by path, without showing secret values. `apply` redeploys an app that changes.
- `TRUENAS_APPS="qbit-vpn"` limits either to the named apps.
- `export` adopts an app as it runs now (and keeps the file's `secrets` path). An app without a file is reported
  and left alone; deleting an app is never done from here.
- Installing (TASK-068): an app with a file that is not installed shows as `would install`, with a line per host
  path TrueNAS does not report as a directory. `apply` installs it only when `TRUENAS_APPS_INSTALL` names it too
  (`make truenas-apply TRUENAS_APPS=garage TRUENAS_APPS_INSTALL=garage TRUENAS_APPS_APPROVED=yes`), and refuses
  while a host path is missing. A catalog app's values are checked offline against its form schema
  (`services/truenas/schemas/<app>-<version>.json`, from `catalog.get_app_details`).
- Described today: `qbit-vpn` (images pinned by digest), `plex` and `garage` ([Garage guide](/docs/guides/garage)).
  `forgejo` is deliberately not described; `nextcloud` is not yet.
- Updating an image: put the new digest or catalog version in the file, plan, apply.

## Storage as files

`services/truenas/storage.yaml` is what TrueNAS should hold: datasets and zvols (type, size, sparse or reserved,
quotas and reservations, compression, record or block size, comments) and NFS shares (path, hosts or networks,
maproot or mapall, read-write, enabled).

```
scripts/secrets.py run /truenas -- make truenas-storage-plan
scripts/secrets.py run /truenas -- make truenas-storage-apply TRUENAS_STORAGE_APPROVED=yes
```

- `plan` prints each object as `create`, `no change` or the properties that differ, then what TrueNAS holds that the
  file does not name (left alone), then what the file reserves or caps per pool. It exits 0 when nothing would change,
  2 when something would, 1 when something is refused.
- `apply` creates parents before children, datasets before shares, snapshot tasks, then each replication's guard
  before any replication, then the dumps. It reads TrueNAS again at the end and compares, and exits 1 if a difference
  is left. A second run changes nothing.
- An error TrueNAS returns stops the apply where it is: the writes before it stay, nothing is rolled back. The next
  apply plans again from what TrueNAS holds, so it does only what is left. Because the guards come first, an apply
  that stops there leaves no replication running unguarded (#797). Checks that only TrueNAS makes (its own
  validation of a field) can still stop an apply this way.
- Never done, whatever the file says: delete a dataset, zvol or share (one taken out of the file is only reported);
  shrink a zvol; set a quota or refquota below what is already used; change a dataset's type or a zvol's block size
  (both fixed at creation); touch a pool not listed under `pools`, a pool TrueNAS does not have, or a dataset whose
  parent exists nowhere. Any refusal stops the whole apply before the first change.
- Growing a zvol or a quota, or raising a reservation, is an edit of the file and an apply. `quota: none` removes a
  quota (raising the ceiling, never refused): Garage's live datasets are capped by `refquota`, which does not count
  their snapshots, so that snapshots never turn into write errors (#720).
- Each replication also gets its **guard**, a cron job on TrueNAS (`homelab-iac replica guard: <name>`, root, every
  5 minutes): it holds the newest snapshot of each dataset of the destination (ZFS tag `homelab-iac-guard`) so that
  a forced receive after a rollback on the source fails instead of removing copies. Created and corrected like a
  task, never deleted; another cron job is never read ([Garage guide](/docs/guides/garage#backup-and-recovery)).
- **TrueNAS takes a cron command of at most 1024 characters** (#797: the apply of 2026-12-23 stopped at the first
  guard on it). The file is refused before any connection when a guard's or a dump's command would be longer: the
  message names the cron job and the length. With today's commands, a guard has room for a replica target of 183
  characters (the longest today has 58) and a dump for 116 characters of name, app, service and target together
  (Forgejo's take 63). `scripts/truenas-storage.py guard-command <target>` and `dump-command <name>` print them.

### ACL type declared locally

An entry of `observed` may declare `acltype` and `aclmode`, both (#982, the operator's decision on #980). It exists for
one purpose: a replication sends a dataset's own properties, not the ones it inherits. Forgejo's two app datasets
(`fast-pool/apps/forgejo/data` and `/postgres`) inherit NFSV4/PASSTHROUGH from `fast-pool/apps/forgejo`, so their
replicas on `backup-pool` were POSIX/DISCARD, and a restore from the copy needed the ACL type set by hand
([Forgejo backup](/docs/guides/forgejo-backup)). Declaring the values makes them local, and the next replication carries them.

- **Plan.** Each declared dataset is shown with the effective value and source of `acltype`, `aclmode` and
  `aclinherit`, read by a query that names the three, one dataset at a time (TrueNAS 25.10's default property set
  answers `aclinherit` null; the first live plan was refused for that, 2026-12-24). "Set locally, values unchanged" is planned only when both declared values equal the effective ones and
  one of them is not local; "no change" once both are local. Refused, and nothing is applied:
  - a declared value that differs from the effective one (the declaration never changes a value);
  - a value or source that cannot be read;
  - an `aclinherit` that differs from what TrueNAS adds to the update (next point).
- **Apply.** The three properties read again right before the update; any difference in a value or a source since the
  plan refuses it (nothing set; plan again). Then one `pool.dataset.update` of that dataset with exactly
  `{"acltype": ..., "aclmode": ...}`: no recursion, no child, no ACL entry, no `filesystem.setacl`, `setperm` or
  `chown`. TrueNAS's middleware adds `aclinherit` to the same ZFS update by itself: passthrough with NFSV4, discard with POSIX or OFF (`plugins/pool_/dataset.py`, 25.10.7). Its
  value is unchanged when the plan passed, but its source becomes local too, and replicas will receive it.
  The apply then reads the dataset back. It fails, listing what it found, unless `acltype` and `aclmode` have the
  same values as before with source LOCAL and `aclinherit` has the same value.
- **Replicas.** For each replication of a declared dataset the plan prints, read only, the replica's `acltype` and
  `aclmode` with their source, and whether it "carries them" (the declared values, received or local) or not yet
  (before the first receive after the apply). It changes nothing and refuses nothing.
- **Rollback**, not run by any tool. On TrueNAS, as root (shell or `midclt`), per dataset:

  ```
  midclt call pool.dataset.update fast-pool/apps/forgejo/data '{"acltype": "INHERIT", "aclmode": "INHERIT"}'
  midclt call pool.dataset.query '[ ["id", "=", "fast-pool/apps/forgejo/data"] ]' \
    '{"extra": {"flat": true, "retrieve_children": false, "properties": ["acltype", "aclmode", "aclinherit"]}}'
  ```

  The middleware turns an inherited `acltype` into an inherit of `aclmode` and `aclinherit` as well. The read-back
  must show NFSV4, PASSTHROUGH and PASSTHROUGH, each with source INHERITED (from `fast-pool/apps/forgejo`): the same
  effective values. This is the rollback of today's state, where the plan showed all three inherited.
  A property the plan showed LOCAL before the apply goes back to its value, not to INHERIT: after the call above, a
  second `pool.dataset.update` with only that property and its earlier value (`{"aclmode": "PASSTHROUGH"}`, or
  `{"aclinherit": "PASSTHROUGH"}`). When `acltype` itself was local before, it is left out of the first call: send
  `{"aclmode": "INHERIT"}` alone, if `aclmode` was the inherited one. The read-back must then show each property with the
  source the plan showed. Replicas keep what they received: the rollback changes the live dataset only, and a replica
  keeps the values it received (source RECEIVED). Then take the declaration out of `storage.yaml`, or the next plan
  proposes it again.
- What it does not do: `aclinherit` as a declaration of its own (a follow-up recorded on #980), any other dataset, any
  ACL entry, the replication tasks.

### Pools

What each pool is for, its disk and what it holds today: the five-pool table in
[data services](/docs/architecture/data-services#truenas-storage) (the operator's decision of 2026-12-21), the one
authoritative table. `services/truenas/storage.yaml` names three of them under `pools` (`app-pool`, `backup-pool`,
`fast-pool`): those are read and must exist; `boot-pool`, `tank` and `fastpool` (a USB SSD holding `fastpool/downloads`
until that disk dies) are never read. `app-pool` (created on 2026-12-21 by a guarded one-off outside the file; LZ4, sync
standard, no deduplication, autotrim off) holds the PBS system disk since 2026-12-22 (#731); each move there is its own
decision.

`apps-pool` (on the 180 GB SATA SSD that is now `boot-pool`) was destroyed on 2026-12-06 with the operator's go, the kept copies of the app data
with it. The SSD then joined `boot-pool` as a mirror of the eUSB module for twenty minutes (resilver without error, one
boot through the SSD's EFI entry), and the operator detached the eUSB module instead of keeping the mirror: TrueNAS
25.10.7 booted twice from the SSD, the second time as the only member. The eUSB module is still in the NAS, in no pool,
not erased: unused until the case is next opened.

`boot-pool` is not in `pool.query`'s answer (confirmed live: `boot.get_state` is its own call), so the exporter's pool
metrics and `TrueNASPoolUnhealthy` do not cover it: the boot disk's health shows only through TrueNAS's own alerts
(`TrueNASNewCriticalAlert`).

#### Boot disk recovery

The boot pool has one disk. When it fails, TrueNAS is reinstalled; the pools on the other disks are untouched and come
back with the configuration:

1. Install the **same TrueNAS version** (25.10.7 as of 2026-12-07; System → Update shows it) on the replacement disk
   from the official ISO. A newer version can read an older configuration, an older one cannot.
2. Sign in on the console's address, then System → General Settings → Manage Configuration → **Upload File**: the
   configuration export (`.tar`) **with its secret seed** (the export option "Export Password Secret Seed"). Without
   the seed, every stored password, API key and cloud credential is unreadable and must be entered again
   (`TRUENAS_API_KEY` in `/truenas` among them). The lead keeps exports from before and after the change of
   2026-12-07 in the workstation's private directory, never in Git; take a new one after any change of the NAS's
   configuration (Manage Configuration → Download File, with the seed).
3. TrueNAS reboots with the configuration: the pools are imported, the apps and the PBS VM come back as configured.
   Then `make truenas-storage-plan`, `make truenas-plan` and `make truenas-vms-plan` must show no change, and the
   firmware's first boot entry must point at the new disk (System → Boot shows the boot pool's disk).

### Layout (operator, 2026-12-04; moved 2026-12-06)

| Object | Kind | Size | Notes |
|---|---|---|---|
| `backup-pool/pbs-datastore` | zvol, reserved | 500 GiB | volblocksize 64K (PBS writes chunk files of up to 4 MiB into its own filesystem) |
| `backup-pool/media` | dataset | quota 25 GiB (#743; 100 GiB before) | recordsize 1M; NFS to the four Proxmox hosts .10, .11, .14, .16 (.12 left with `pve-infra`, #1115), root kept as root; the Proxmox storage `media` ([installation media guide](/docs/guides/proxmox-installation-media)) |
| `backup-pool/backups` | dataset | none | parent of the durable backup copies ([storage policy](/docs/architecture/backup-and-recovery)); each child carries its own quota |
| `backup-pool/backups/garage` | dataset | quota 25 GiB | parent of Garage's replica `fast-pool-garage` (written by the replication `garage-to-backup-pool`, read-only, its newest copies held by the replication's guard; [Garage guide](/docs/guides/garage#backup-and-recovery)); #743 |
| `backup-pool/backups/forgejo` | dataset | quota 95 GiB (#792; 80 before, #743) | parent of Forgejo's three replicas and of `database-dump` (root 0700, the daily `pg_dump`, no share); declared by #761, not applied yet ([Forgejo backup](/docs/guides/forgejo-backup)) |
| `backup-pool/backups/penpot-assets` | dataset | quota 10 GiB (#792; 25 by #743, 50 before) | owner 65534:65534 0700; NFS to the three k3s nodes .40, .41, .42, every user squashed to `nobody`; Penpot's assets copy ([Penpot guide](/docs/guides/penpot)) |
| `fast-pool/garage/data` | dataset | refquota 120 GiB | recordsize 1M (Garage's 1 MiB blocks); on `backup-pool` until 2026-12-06 |
| `fast-pool/garage/meta` | dataset | refquota 10 GiB | recordsize 16K (metadata database); on `backup-pool` until 2026-12-06 |
| `fast-pool/garage/metadata-snapshots` | dataset | refquota 1 GiB | Garage's own hourly metadata snapshots (two kept), inside the recursive ZFS snapshot of `fast-pool/garage` (#720) |
| `fast-pool/vms/pbs-os` | zvol, reserved | 32 GiB | **rollback material** (#731): the PBS system disk from 2026-12-06 (before, on `apps-pool`, destroyed since) until 2026-12-22, detached, kept until 2027-01-05 at least; released only by its own follow-up with the operator's word |
| `app-pool/vms/pbs-os` | zvol, reserved | 32 GiB | PBS system disk since 2026-12-22 (#731): a local replication of the fast-pool zvol, serial unchanged, adopted by the file; app-pool has 32 GiB of 360 reserved (9 %) |

backup-pool (899 GiB usable) has 575 GiB reserved or capped by the file (64.0 %, the operator's modified option A on #743), plus the restore exercise's parent `backup-pool/garage-restore` (2 GiB quota, only while `make garage-restore-exercise` runs): 577 GiB (64.2 %), about 322 GiB not promised. The test's bound is 75 % of the usable capacity promised (the operator's decision of
2026-12-21, #726; two thirds before the backup copies; not raised further without another decision). The figures, kept
apart: the disk is 1 TB (931 GiB); usable ZFS capacity 899 GiB; reservations 502 GiB (PBS's zvol, untouched); quotas
75 GiB (media 25, Penpot's copy 25, Garage's replica 25: #743); promised 579 GiB on the pool with PBS's zvol metadata and the exercise's parent (64.4 %), a margin of 95 GiB to the ceiling (674 GiB); actually
written 3 GiB before the replica; unpromised 320 GiB. With Forgejo's copy declared (#761: 80 GiB, and its exercise's parent 4 GiB while it runs) the file promises 655 GiB
once applied (661 GiB during both exercises, 73.5 %). The 575 GiB were a step, not the final budget: the operator's
target of 2026-12-22 (#757, [storage policy](/docs/architecture/backup-and-recovery#storage-policy)) adds Forgejo's copy
(80 GiB) and the configuration copy (8 GiB) with their implementations, 88 GiB of that margin (664.96 GiB, 667 GiB while
the exercise runs, 74.2 %); any further copy needs its own sizing decision. On 2026-12-26 (#792) 15 GiB moved from Penpot's copy (now 10) to Forgejo's (now 95); the sums are unchanged. The media's 25 GiB stay (a declared
exception, #757). Promised is not
used: a quota is a ceiling. fast-pool (928 GiB) has 163 GiB capped or reserved by the file; the apps' datasets have
no quota; 32 GiB of them is the PBS system disk's rollback copy, given back when it is released. The moves of 2026-12-06 were a snapshot and a one-time local replication with the properties kept, then
`app.update` of the host paths. The old copy `backup-pool/garage*` (640 KiB) was deleted by the operator on
2026-12-07 (by hand: the tool never deletes). Garage's copy on `backup-pool` and Forgejo's snapshots are declared by
#720 (snapshot tasks and a replication in the same file, [Garage guide](/docs/guides/garage#backup-and-recovery)); until the
lead applies them neither exists. `apps-pool`, with the other sources, is gone. The personal data on `tank` (the SMB
share and Nextcloud, listed under `observed`) has a daily snapshot task each since #1116 (`personal-daily-*` at 01:30,
kept 30 days, `tank/nextcloud` recursive): on the same disks, so a file deleted or overwritten by mistake is read back
from `.zfs/snapshot`, but a lost pool loses them too; nothing is copied elsewhere by it.

### Failure domain: one USB disk

backup-pool is a single 1 TB USB disk (Seagate Backup Plus Slim), confirmed by the operator as a **temporary**
location until a real backup disk is added. It is explicitly not resilient, and it already failed once: SUSPENDED
after an I/O fault on 2026-12-06 16:07Z, cleared by the operator (`zpool clear`), scrub clean. The operator: it may
fail again; backups are not a priority until real disks arrive.

- one disk, no mirror: a failed disk, cable or USB controller loses the whole pool, with the PBS datastore and the
  installation media at once;
- Garage left it for `fast-pool` on 2026-12-06: a Garage object and a PBS backup are on different disks now, but
  neither disk is redundant and nothing copies one to the other;
- ZFS detects corruption on it (checksums, scrubs) but cannot repair data with a single copy.

What lives here is a first copy of data that lives elsewhere (Proxmox guests, application data), never the only one.

### Expansion path: a real backup disk

Add the disk (or a mirror) as a new pool on TrueNAS, then either:

1. **Replicate the datasets** (preferred, keeps the USB disk as a second copy): a TrueNAS replication task
   (`zfs send | zfs receive`) of `backup-pool/pbs-datastore` and `backup-pool/media` recursively to the new pool
   (the way Garage moved to `fast-pool` on 2026-12-06); stop PBS for the final incremental, point it at the new pool,
   add the new datasets to `storage.yaml`, and keep or retire the USB copy; or
2. **Move the pool**: attach the new disk to the existing vdev as a mirror (`zpool attach`), let it resilver, then
   detach the USB disk. The pool keeps its name, so nothing else changes; it needs a disk at least as large.

Either way capacity alerts and `storage.yaml` follow the new pool; a second, off-site location remains out of scope
of M023.

## Verification

`make truenas-check`, `make truenas-storage-check` and `make observability-check` (offline).
