---
title: TrueNAS 25.10 periodic snapshot and replication tasks
description: TrueNAS 25.10 snapshot task, replication and cron job API; zettarepl's receive and retention; the options and the guard that keep a local replica safe
published: true
tags:
- api-reference
- current
- reference
- external
- truenas
- zfs
- backup
- garage
editor: markdown
date: '2026-12-22T00:00:00.000Z'
dateCreated: '2026-12-21T00:00:00.000Z'
---

# TrueNAS 25.10 periodic snapshot and replication tasks

> **ID:** REF-truenas-25-10-periodic-snapshot-and-replication-tasks · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-22 · **Source:** Homelab/homelab-iac · commit [a2d2d898525d](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/a2d2d898525da55fb0e6f3f7df10d0e13688878c/docs/reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks.md) · `docs/reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks.md)
>
> **Related:** [M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M023-p0-storage-backup-pool-proxmox-backup-server-shared-installa.md)

## Purpose

What `scripts/truenas-storage.py` writes for `snapshot_tasks` and `replications` in `services/truenas/storage.yaml`
(#720: Garage's snapshots and their copy on backup-pool, Forgejo's snapshots), what the TrueNAS exporter reads back,
and why the tool fixes some replication options instead of letting the file choose them (`UNSAFE`). Read from the
API reference, the middleware and zettarepl sources and the OpenZFS manual on 2026-12-21; not yet observed against
the NAS (the lead's plan is the first live call).

## Calls

| Call | Role | Use here |
|------|------|----------|
| `pool.snapshottask.query` | read | match the file's tasks by (dataset, naming schema); the exporter reads the newest snapshot per task through `pool.snapshot.query` |
| `pool.snapshottask.create(data)` / `.update(id, data)` | write | the file's tasks; never `.delete` |
| `replication.query` | read | match by name; `periodic_snapshot_tasks` comes back as expanded task objects, `state` and `job` are added by the middleware's `extend` \[verified: middleware replication.py\] |
| `replication.create(data)` / `.update(id, data)` | write | the file's replications; never `.delete` |
| `pool.snapshot.query` | read (SNAPSHOT_READ) | fields `id`, `name`, `snapshot_name`, `dataset`, `createtxg`, `properties`; `extra.properties` lists the ZFS properties to read (the exporter asks for `creation` and reads its `rawvalue`, epoch seconds: *unverified* against the NAS, so the exporter isolates this part, `truenas_protection_collect_success`); `extra.retention` adds `retention {datetime, source}` |
| `replication.run(id, really_run)` | write (job) | not used by the tool: the replication runs after its snapshot tasks |
| `pool.snapshot.hold(id, {recursive})` / `pool.snapshot.release(id, {recursive})` | write (SNAPSHOT_WRITE) | `make garage-replica-hold` / `garage-replica-release` (<code>scripts&#47;garage&#45;restore&#46;py hold&#124;release</code>): a ZFS user hold with the tag `truenas`; `release` removes **every** tag on the snapshot; `recursive` holds or releases the snapshot of the same name on each child \[verified: middleware release/25.10.7 pool_/snapshot.py, zfs_/snapshot_actions.py\] |
| `pool.snapshot.query` with `extra.holds` | read | adds `holds {tag: …}` to a held snapshot (`{truenas: …}` for the API's own hold, `{homelab-iac-guard: …}` for the guard's); the exporter counts the replica's snapshots held by any tag but the guard's, and whether each dataset's newest carries the guard's |
| `pool.snapshot.query` filter `["dataset", "=", "<dataset>"]` | read | the only filter that narrows the listing: with `extra.holds` or `extra.properties`, `in` or `^` (`filter_list`'s startswith) make the middleware list every snapshot of the NAS and filter afterwards. The exporter therefore makes one `=` call per dataset it watches, the replica's children taken from the scrape's `pool.dataset.query` (review 1990 of #720) \[verified: release/25.10.7 zfs_/snapshot.py, utils/filter_list.py\] |
| `cronjob.query` / `cronjob.create(data)` / `cronjob.update(id, data)` | read / write (SYSTEM_CRON_WRITE) | the replication's guard, matched by its `description` (`homelab-iac replica guard: <name>`); never `.delete`. Fields: `enabled`, `stderr` (true: ignore it), `stdout` (true: ignore it), `schedule {minute, hour, dom, month, dow}`, `command`, `description`, `user`. Run by `midclt call cronjob.run <id>` from cron, as `sudo -H -u <user> sh -c '<command>'` with `PATH` set; newlines in the command are removed; what reaches the job's output (here stderr only) is mailed to the user and a non-zero exit fails the job \[verified: release/25.10.7 api/v25_10_0/cronjob.py, plugins/cron.py, etc_files/cron.d/middlewared.mako\] |

## pool.snapshottask.create

\[verified: api_methods_pool.snapshottask.create.html, v25.10.5\]

| Field | Default | Written by the tool |
|-------|---------|---------------------|
| `dataset` | required | from the file |
| `recursive` | false | from the file |
| `lifetime_value`, `lifetime_unit` (HOUR, DAY, WEEK, MONTH, YEAR) | 2, WEEK | from `lifetime: 48h`, `35d`, ... |
| `enabled` | true | from the file (default true) |
| `exclude` | \[\] | always \[\] (refused in the file) |
| `naming_schema` | `auto-%Y-%m-%d_%H-%M` | from the file; must hold %Y %m %d %H %M, no `/` or `@` |
| `allow_empty` | true | true |
| `schedule {minute, hour, dom, month, dow, begin, end}` | `00 * * * *`, 00:00-23:59 | minute to dow from the file, the TrueNAS defaults otherwise |

The task deletes its own snapshots past their lifetime (by the time parsed from the name), nothing else.

## replication.create

\[verified: api_methods_replication.create.html, v25.10.5; middleware replication.py release/25.10.1\]

The fields the tool sends, and the value it fixes where the file has no say:

| Field | Value | Why |
|-------|-------|-----|
| `direction` | PUSH | the NAS sends its own snapshots |
| `transport` | LOCAL | same NAS, another pool; LOCAL refuses `ssh_credentials`, `compression` and `speed_limit` |
| `source_datasets`, `target_dataset`, `recursive` | from the file | the target is created by the first receive |
| `periodic_snapshot_tasks` | ids of the file's tasks | PUSH needs bound tasks or `also_include_naming_schema` |
| `auto`, `schedule` | true, null | runs after each bound task; a schedule is only allowed with `auto` |
| `properties` | true | dataset properties sent with each stream |
| `replicate` | **false** | true sends `zfs send -R` (full replication stream); with `recv -F` the destination loses snapshots the source no longer has |
| `allow_from_scratch` | **false** | true runs `zfs destroy -r` on the target when no common snapshot is found ("A source recreated or replaced") |
| `readonly` (SET, REQUIRE, IGNORE; default SET) | **REQUIRE** | SET and REQUIRE both set `readonly=on`; REQUIRE refuses a run into an existing target without it instead of resetting it |
| `hold_pending_snapshots` | **true** | the source keeps snapshots not yet sent, past their lifetime (PULL cannot hold) |
| `retention_policy` (SOURCE, CUSTOM, NONE; required) | **CUSTOM** | SOURCE deletes destination snapshots the source deleted; NONE never deletes, the quota fills |
| `lifetime_value`, `lifetime_unit` | from the file | required with CUSTOM ("This field is required for custom retention policy") |
| `lifetimes [{schedule, lifetime_value, lifetime_unit}]` | from the file | only allowed with CUSTOM |
| `exclude` | **\[\]** | an excluded child is missing from the copy |
| `encryption` | false | the source is not encrypted; the destination stays as sent |
| `name_regex`, `also_include_naming_schema`, `restrict_schedule`, `only_matching_schedule` | not sent | the bound tasks select the snapshots |
| `large_block`, `compressed`, `embed`, `retries`, `logging_level` | not sent (defaults true, true, false, 5, null) | |

## Behaviour the tool relies on

\[verified: zettarepl release/25.10.7 replication/run.py, replication/snapshots_to_send.py, snapshot/destroy.py, snapshot/create.py, transport/zfscli; OpenZFS zfs-2.3.4 module/zfs/dmu_recv.c, dsl_destroy.c; zfs-snapshot(8)\]

- **Atomic recursive snapshot**: without `exclude`, zettarepl runs `zfs snapshot -r dataset@name`. OpenZFS:
  "Snapshots are created atomically" and "Recursive snapshots created through the -r option are all created at the
  same time". With exclude rules it snapshots through a channel program (`zfs program`) instead; the tool refuses
  `exclude` so the guarantee holds.
- **Incremental base**: the newest snapshot whose name is on both sides (`get_parsed_incremental_base`, by the time
  parsed from the name); every source snapshot newer than it is sent, `zfs send -i <base> <snapshot>` one by one.
- **Receive**: always `zfs recv -s -F` (resumable, forced). **A forced incremental receive destroys every destination
  snapshot newer than the stream's base** (OpenZFS `dmu_recv_end_check` / `dmu_recv_end_sync`: "Destroy any snapshots
  of drc_tofs (origin_head) after the origin"), and the destination's own changes since the base. In normal running
  the base is the destination's newest snapshot and nothing is lost. But when the source's newest snapshots are gone,
  **the next run destroys their copies on the destination**. This happens after `zfs rollback -r` on the source (it
  destroys the later snapshots there), after deleting them by hand, or when a snapshot task is recreated. Example:
  rolling `fast-pool/garage` back to `@…_10-00` at 12:30 removes 11:00 and 12:00 on the source. The 13:00 run sends
  `-i 10-00 13-00`, and the receive destroys the replica's 11:00 and 12:00. zettarepl 25.10.7 does not check for
  this first: it neither compares GUIDs nor looks for destination snapshots newer than the base. Its "diverged
  snapshots" handling (`check_incremental_base_guid`) exists in zettarepl master only, not in 25.10.
- **What stops it**: the forced receive first checks each snapshot it would destroy (`dsl_destroy_snapshot_check_impl`)
  and fails the whole receive with EBUSY when one has a **user hold** (`ds_userrefs > 0`), or EEXIST when one has a
  clone. A held snapshot, or one later than it, therefore makes the run fail (`TrueNASReplicationFailed`) instead of
  destroying anything. zettarepl's retention skips a held snapshot (`destroy_snapshots`: "it's being held", reason
  `held`) and goes on with the others, so a hold also stops expiry without breaking the replication. TrueNAS has no
  option that places holds on a replica by itself: `pool.snapshot.hold` is a single call per snapshot.
- **The guard** (`scripts/truenas-storage.py`, one cron job per declared replication, root, every 5 minutes): per
  dataset of the replica, `zfs hold homelab-iac-guard` on the newest snapshot (by `createtxg`) unless it has it, then
  `zfs release homelab-iac-guard` on every older one that has it. Since every snapshot a forced receive would destroy
  is newer than its base, and the replica's newest is among them whenever there are any, holding the newest of each
  dataset is enough to make that receive fail. A normal run destroys nothing (no destination snapshot is newer than its
  base), so the guard never stops it; zettarepl's retention never meets the newest. After the loss of the source the
  newest copy of each dataset is kept past its lifetime. `pool.snapshot.release` (the API) removes every tag, the
  guard's included: the guard places it again at its next run, unless it is disabled first (the Garage guide's step
  for an accepted loss). Only root can hold (no API key is involved). Each run first takes the replica's lock without
  waiting (`flock -n -E 75` on a file under `/run`: busy, flock exits 75 and the run ends, exit 0; any other failure,
  a missing `flock` or a lock file that cannot be opened, exits non-zero with a line on stderr, review 1997) and reads the
  destination pool's health (`zpool list -H -o health`): anything but ONLINE or DEGRADED ends the run, exit 0, before
  any `zfs` call, since a hold or release on a suspended pool blocks and the 5-minute runs would pile up (review 1990
  of #720). *Unverified*: that `zpool list` answers on a suspended pool, that `/usr/bin/flock` exists on 25.10.7 and
  that `/run` is writable by the root cron job (the lead's live check).
- **Snapshots taken on the destination** (a snapshot task on the replica, a manual snapshot) are newer than the base
  at the next run, so the forced receive destroys them every time. Never protect the replica that way.
- **A source recreated or replaced** (same names, other GUIDs): `zfs send -i` from a base the destination does not
  hold by GUID fails in the receive (ENODEV); nothing is destroyed. Without any common name and with
  `allow_from_scratch` false the run stops (`NoIncrementalBaseReplicationError`); a target that does not exist yet
  must hold no data (`ensure_has_no_data`). With `allow_from_scratch` true zettarepl runs `zfs destroy -r` on the
  target and sends everything again: the reason the tool refuses it.
- **Retention on the destination**: CUSTOM deletes a destination snapshot when its time (parsed from its name) is
  older than now minus the lifetime of the first `lifetimes` entry whose schedule matches that time (entries tried by
  lifetime, longest first), else the default `lifetime_value/unit`. It does not look at the source, so a snapshot
  deleted there (or the whole source dataset) lives on here for its own lifetime.
- **State**: `replication.query` returns `state {state, datetime, warnings|error|reason, last_snapshot}` with
  states RUNNING, FINISHED, ERROR, WAITING, HOLD and PENDING before the first run.

## Known limitations

- A changed `source_datasets` or `target_dataset` is not corrected by the tool (it would start into another dataset):
  refused; a new replication under a new name is the way.
- `lifetimes` match by the snapshot's parsed time, not by which task took it: the daily task's minute and hour must be
  ones the hourly task never uses (here 00:30 against :00).
- The guard's protection lapses for up to 5 minutes after each receive (the new newest is held at the next run) and
  whenever the cron job is disabled or failing (`TrueNASReplicaUnguarded` after 30 minutes). It holds the newest copy
  only: the older ones still expire by retention while a decision is pending (the Garage guide's `make
  garage-replica-hold` keeps them).
- A refused or interrupted receive can leave a partial receive (`receive_resume_token`) on the replica; zettarepl then
  keeps the job RUNNING and retries every minute ("contains partially-complete state. Allowing ZFS to catch up")
  instead of ending in ERROR. Seen on the scratch pair (#720); `zfs receive -A <dataset>` clears it (Garage guide,
  "Before a rollback" step 5; `TrueNASReplicationRunningLong`, #756).
- The replica shares the NAS chassis, its power supply and its controller with the source: another pool, not another
  failure domain.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-21 | read the API pages (v25.10.5), middleware release/25.10.1 and zettarepl master sources, OpenZFS zfs-snapshot(8) | fields, validation and behaviour above; the NAS runs 25.10.7 |
| 2026-12-22 | read zettarepl release/25.10.7 (the NAS's version), middleware release/25.10.7 and OpenZFS zfs-2.3.4 `dmu_recv.c` / `dsl_destroy.c` (#720 review) | forced receive destroys destination snapshots newer than the base; holds and clones make it fail; retention skips held snapshots; no GUID check in 25.10.7 |
| 2026-12-21 | `tests/truenas-storage.py` against a fake answering as above | payloads, corrections and refusals as described; no live call yet |
| 2026-12-22 | read middleware release/25.10.7 `cronjob` API and plugin, the cron.d template, `pool.snapshot.query` and `filter_list`; `tests/truenas-storage.py` runs the guard's command with sh against a fake `zfs` through the failure scenarios | cron job fields and execution as above; the guard's hold and release as described; not yet run on TrueNAS (the Garage guide's live check on a scratch pair) |

Sources: [pool.snapshottask.create](https://api.truenas.com/v25.10/api_methods_pool.snapshottask.create.html),
[replication.create](https://api.truenas.com/v25.10/api_methods_replication.create.html),
[replication.query](https://api.truenas.com/v25.10/api_methods_replication.query.html),
[pool.snapshot.query](https://api.truenas.com/v25.10/api_methods_pool.snapshot.query.html),
[middleware replication.py](https://github.com/truenas/middleware/blob/release/25.10.1/src/middlewared/middlewared/plugins/replication.py),
[zettarepl release/25.10.7](https://github.com/truenas/zettarepl/tree/release/25.10.7/zettarepl),
[middleware pool_/snapshot.py 25.10.7](https://github.com/truenas/middleware/blob/release/25.10.7/src/middlewared/middlewared/plugins/pool_/snapshot.py),
[OpenZFS dmu_recv.c](https://github.com/openzfs/zfs/blob/zfs-2.3.4/module/zfs/dmu_recv.c),
[OpenZFS dsl_destroy.c](https://github.com/openzfs/zfs/blob/zfs-2.3.4/module/zfs/dsl_destroy.c),
[zfs-snapshot(8)](https://openzfs.github.io/openzfs-docs/man/master/8/zfs-snapshot.8.html),
[middleware cron.py 25.10.7](https://github.com/truenas/middleware/blob/release/25.10.7/src/middlewared/middlewared/plugins/cron.py),
[cronjob API 25.10](https://github.com/truenas/middleware/blob/release/25.10.7/src/middlewared/middlewared/api/v25_10_0/cronjob.py),
[zfs_/snapshot.py 25.10.7](https://github.com/truenas/middleware/blob/release/25.10.7/src/middlewared/middlewared/plugins/zfs_/snapshot.py).
