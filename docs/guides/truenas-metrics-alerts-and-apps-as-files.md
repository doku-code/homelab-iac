---
id: GUIDE-truenas-metrics-alerts-and-apps-as-files
title: "TrueNAS: metrics, alerts, apps and storage as files"
summary: How the NAS is watched, and how its apps and its datasets, zvols and NFS shares are described, compared and applied from the repository
type: guide
status: current
importance: 3
created: 2026-11-27
updated: 2026-12-06
tags: [guide]
related: [TASK-065]
---

# TrueNAS: metrics, alerts, apps and storage as files

The NAS (TrueNAS 25.10, `192.168.0.13`) is not built from this repository, but since 2026-11-27 it is watched and
its apps are described here ([TASK-037](../../tasks/TASK-037-truenas-under-management-metrics-in-grafana-apps-as-code-hou.md)).
The apps stay on the NAS; their datasets are on `fast-pool` since 2026-12-06 (*Pools* below). Since 2026-12-04 the datasets, zvols, quotas and NFS shares that the program needs are
described here too ([TASK-065](../../tasks/TASK-065-storage-foundation-on-backup-pool-datasets-zvols-and-quotas.md));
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
| API exporter | pools, datasets (used, available, quota), disk temperatures, apps, alerts | `services/observability/truenas-exporter.py`, read-only calls, key in the Secret `truenas-api` |

- Dashboard: Grafana → **TrueNAS** (`services/observability/dashboards/truenas.json`).
- Alerts (`services/observability/alerts.yml`, group `truenas`, through Alertmanager to Discord): NAS silent, no
  metrics pushed, pool not healthy, disk over 50 °C, app not running, new critical alert in TrueNAS, and capacity:
  - per pool at 80 % (warning) and 90 % (critical), measured on the pool's root dataset as used / (used + available),
    so reservations count: the PBS zvol takes its 500 GiB of backup-pool the day it is created, written or not
    (the raw "space written" of the pool would not show it);
  - per dataset with a quota at 80 % and 90 % of the quota. The exporter publishes `truenas_dataset_used_bytes` and
    `truenas_dataset_quota_bytes` for every dataset that has a quota, whatever its depth.
  - The filesystem inside a zvol is invisible to ZFS: the PBS datastore's own fill is watched by PBS
    ([TASK-066](../../tasks/TASK-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten.md)), not here.
- `pve-pool` is left out of the pool alerts: its disk died in November 2026.
- After a restart of the Graphite exporter, TrueNAS takes a few minutes to reconnect.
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
- Described today: `qbit-vpn` (images pinned by digest), `plex` and `garage` ([Garage guide](garage.md)).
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
- `apply` creates parents before children and datasets before shares, then reads TrueNAS again and compares; it
  exits 1 if a difference is left. A second run changes nothing.
- Never done, whatever the file says: delete a dataset, zvol or share (one taken out of the file is only reported);
  shrink a zvol; set a quota or refquota below what is already used; change a dataset's type or a zvol's block size
  (both fixed at creation); touch a pool not listed under `pools`, a pool TrueNAS does not have, or a dataset whose
  parent exists nowhere. Any refusal stops the whole apply before the first change.
- Growing a zvol or a quota, or raising a reservation, is an edit of the file and an apply.

### Pools (2026-12-06)

| Pool | Disk | Holds | Resilience |
|---|---|---|---|
| `tank` | 2 x 8 TB, mirror | Forgejo's repositories, Nextcloud's files, Plex's media | a mirror |
| `fast-pool` | one NVMe disk, 1 TB (pve-core's former boot disk), single-disk stripe, 928 GiB | Garage, the PBS system disk, the apps' datasets (`fast-pool/apps/{forgejo,plex,nextcloud,qbit-vpn}`, Forgejo's and Nextcloud's bundled PostgreSQL included), Docker's apps volumes (`fast-pool/ix-apps`, Garage's configuration and metadata snapshots among them), the system dataset | **none**: one disk; a snapshot on it is on the same disk and is not a backup; nothing on it is backed up today |
| `fastpool` | USB SSD, 1 TB | `fastpool/downloads` (SMB share, qBittorrent; NFS to the media stack) until that disk dies (operator) | none |
| `backup-pool` | USB disk, 1 TB | PBS's datastore, the installation media | none (below) |
| `apps-pool` | SATA SSD, 180 GB | emptied on 2026-12-06; the sources of the move are kept until the operator's go | — |
| `boot-pool` | eUSB module | TrueNAS itself | none |

**Planned, not done** (needs the operator's go): `apps-pool` is retired and its SSD joins `boot-pool` as a mirror of
the eUSB module; the eUSB module is detached once TrueNAS has booted from the SSD alone. `storage.yaml` does not name
`apps-pool`, so its plan stays clean before and after. `boot-pool` is, as far as the API documentation goes, not
in `pool.query`'s answer, so not in the exporter's pool metrics (to verify live): a degraded boot mirror would show only
through TrueNAS's own alert list (`TrueNASNewCriticalAlert`).

### Layout (operator, 2026-12-04; moved 2026-12-06)

| Object | Kind | Size | Notes |
|---|---|---|---|
| `backup-pool/pbs-datastore` | zvol, reserved | 500 GiB | volblocksize 64K (PBS writes chunk files of up to 4 MiB into its own filesystem) |
| `backup-pool/media` | dataset | quota 100 GiB | recordsize 1M; NFS to the five Proxmox hosts .10, .11, .12, .14, .16, root kept as root; the Proxmox storage `media` ([installation media guide](proxmox-installation-media.md)) |
| `fast-pool/garage/data` | dataset | quota 120 GiB | recordsize 1M (Garage's 1 MiB blocks); on `backup-pool` until 2026-12-06 |
| `fast-pool/garage/meta` | dataset | quota 10 GiB | recordsize 16K (metadata database); on `backup-pool` until 2026-12-06 |
| `fast-pool/vms/pbs-os` | zvol, reserved | 32 GiB | PBS system disk; on `apps-pool` until 2026-12-06 |

backup-pool (899 GiB usable) has 600 GiB reserved or capped, about 300 GiB (33 %) free once the kept copy
`backup-pool/garage` is removed. fast-pool (928 GiB) has 162 GiB capped or reserved by the file; the apps' datasets have
no quota. The moves of 2026-12-06 were a snapshot and a one-time local replication with the properties kept, then
`app.update` of the host paths; the sources (`backup-pool/garage*`, everything on `apps-pool`) are not in the file and
stay as they are until the operator approves their removal (by hand: the tool never deletes).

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
