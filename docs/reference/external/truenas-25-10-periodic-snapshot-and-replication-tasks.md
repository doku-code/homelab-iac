---
id: REF-truenas-25-10-periodic-snapshot-and-replication-tasks
title: TrueNAS 25.10 periodic snapshot and replication tasks
summary: pool.snapshottask and replication API of TrueNAS 25.10, zettarepl's receive, divergence and retention behaviour, and the options that keep a local replica safe
type: api-reference
status: current
importance: 3
technology: TrueNAS SCALE middleware, zettarepl, OpenZFS
version: "TrueNAS 25.10 (API pages v25.10.5, middleware release/25.10.1, the NAS runs 25.10.7); zettarepl master as of 2026-12-21"
source: https://api.truenas.com/v25.10/api_methods_replication.create.html
source_authority: official
verified: 2026-12-21
created: 2026-12-21
updated: 2026-12-21
tags: [reference, external, truenas, zfs, backup, garage]
related_tasks: []
related_milestones: [M023]
related_implementations: [scripts/truenas-storage.py, services/truenas/storage.yaml, services/observability/truenas-exporter.py, tests/truenas-storage.py]
---

# TrueNAS 25.10 periodic snapshot and replication tasks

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
| `replication.query` | read | match by name; `periodic_snapshot_tasks` comes back as expanded task objects, `state` and `job` are added by the middleware's `extend` [verified: middleware replication.py] |
| `replication.create(data)` / `.update(id, data)` | write | the file's replications; never `.delete` |
| `pool.snapshot.query` | read (SNAPSHOT_READ) | fields `id`, `name`, `snapshot_name`, `dataset`, `createtxg`, `properties`; `extra.properties` lists the ZFS properties to read (the exporter asks for `creation` and reads its `rawvalue`, epoch seconds: *unverified* against the NAS, so the exporter isolates this part, `truenas_protection_collect_success`); `extra.retention` adds `retention {datetime, source}` |
| `replication.run(id, really_run)` | write (job) | not used by the tool: the replication runs after its snapshot tasks |

## pool.snapshottask.create

[verified: api_methods_pool.snapshottask.create.html, v25.10.5]

| Field | Default | Written by the tool |
|-------|---------|---------------------|
| `dataset` | required | from the file |
| `recursive` | false | from the file |
| `lifetime_value`, `lifetime_unit` (HOUR, DAY, WEEK, MONTH, YEAR) | 2, WEEK | from `lifetime: 48h`, `35d`, ... |
| `enabled` | true | from the file (default true) |
| `exclude` | [] | always [] (refused in the file) |
| `naming_schema` | `auto-%Y-%m-%d_%H-%M` | from the file; must hold %Y %m %d %H %M, no `/` or `@` |
| `allow_empty` | true | true |
| `schedule {minute, hour, dom, month, dow, begin, end}` | `00 * * * *`, 00:00-23:59 | minute to dow from the file, the TrueNAS defaults otherwise |

The task deletes its own snapshots past their lifetime (by the time parsed from the name), nothing else.

## replication.create

[verified: api_methods_replication.create.html, v25.10.5; middleware replication.py release/25.10.1]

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
| `allow_from_scratch` | **false** | see "Divergence" |
| `readonly` (SET, REQUIRE, IGNORE; default SET) | **REQUIRE** | SET and REQUIRE both set `readonly=on`; REQUIRE refuses a run into an existing target without it instead of resetting it |
| `hold_pending_snapshots` | **true** | the source keeps snapshots not yet sent, past their lifetime (PULL cannot hold) |
| `retention_policy` (SOURCE, CUSTOM, NONE; required) | **CUSTOM** | SOURCE deletes destination snapshots the source deleted; NONE never deletes, the quota fills |
| `lifetime_value`, `lifetime_unit` | from the file | required with CUSTOM ("This field is required for custom retention policy") |
| `lifetimes [{schedule, lifetime_value, lifetime_unit}]` | from the file | only allowed with CUSTOM |
| `exclude` | **[]** | an excluded child is missing from the copy |
| `encryption` | false | the source is not encrypted; the destination stays as sent |
| `name_regex`, `also_include_naming_schema`, `restrict_schedule`, `only_matching_schedule` | not sent | the bound tasks select the snapshots |
| `large_block`, `compressed`, `embed`, `retries`, `logging_level` | not sent (defaults true, true, false, 5, null) | |

## Behaviour the tool relies on

[verified: zettarepl replication/run.py, retention_policy.py, snapshot/create.py, transport/zfscli; OpenZFS zfs-snapshot(8)]

- **Atomic recursive snapshot**: without `exclude`, zettarepl runs `zfs snapshot -r dataset@name`. OpenZFS:
  "Snapshots are created atomically" and "Recursive snapshots created through the -r option are all created at the
  same time". With exclude rules it snapshots through a channel program (`zfs program`) instead; the tool refuses
  `exclude` so the guarantee holds.
- **Receive**: always `zfs recv -s -F` (resumable, rolls the destination back to its newest snapshot before the
  incremental). The destination's own changes are therefore lost at each run, hence read-only.
- **Divergence** (destination snapshots whose GUIDs do not match the source's): with `allow_from_scratch` false the
  run fails with "Replication cannot continue..." and nothing is deleted; with true zettarepl deletes the diverged
  destination snapshots, or the whole target (`zfs destroy -r`) and sends from scratch. A snapshot missing on one side
  counts as matching (`snapshot_guids_match`). Without common snapshots and with from-scratch off, the target must
  hold no data (`ensure_has_no_data`).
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
- The replica shares the NAS chassis, its power supply and its controller with the source: another pool, not another
  failure domain.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-21 | read the API pages (v25.10.5), middleware release/25.10.1 and zettarepl master sources, OpenZFS zfs-snapshot(8) | fields, validation and behaviour above; the NAS runs 25.10.7 |
| 2026-12-21 | `tests/truenas-storage.py` against a fake answering as above | payloads, corrections and refusals as described; no live call yet |

Sources: [pool.snapshottask.create](https://api.truenas.com/v25.10/api_methods_pool.snapshottask.create.html),
[replication.create](https://api.truenas.com/v25.10/api_methods_replication.create.html),
[replication.query](https://api.truenas.com/v25.10/api_methods_replication.query.html),
[pool.snapshot.query](https://api.truenas.com/v25.10/api_methods_pool.snapshot.query.html),
[middleware replication.py](https://github.com/truenas/middleware/blob/release/25.10.1/src/middlewared/middlewared/plugins/replication.py),
[zettarepl](https://github.com/truenas/zettarepl/tree/master/zettarepl),
[zfs-snapshot(8)](https://openzfs.github.io/openzfs-docs/man/master/8/zfs-snapshot.8.html).
