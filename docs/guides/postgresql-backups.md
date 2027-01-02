---
title: PostgreSQL backups
description: 'Native backups of doku-pg with pgBackRest into the Garage bucket doku-pg-backup: design, sizing, key custody and recovery, alerts, the restore drill and the lead''s live checklist'
published: true
tags:
- guide
- current
- postgresql
- patroni
- backup
- pgbackrest
- garage
- recovery
editor: markdown
date: '2026-12-29T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# PostgreSQL backups

> **ID:** GUIDE-postgresql-backups · **Type:** guide · **Status:** current · **Updated:** 2026-12-29 · **Source:** Homelab/homelab-iac · commit [5c329bfe1e3c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/5c329bfe1e3c8ffe0bccbbdf2552404cf4feb861/docs/guides/postgresql-backups.md) · `docs/guides/postgresql-backups.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/postgresql-backups.md)
>
> **Related:** [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md) · [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [ADR-024: Proxmox Backup Server on TrueNAS, client-side encryption, the cluster side as a controlled operation](/docs/decisions/adr-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [Backup and recovery](/docs/architecture/backup-and-recovery) · [Garage](/docs/guides/garage) · [pgBackRest 2.60: S3 repository on Garage, encryption and Patroni](/docs/reference/external/pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro)

The shared cluster `doku-pg` (pg-01..03, Patroni, [ADR-015](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s))
holds the databases of Phase, Authentik, Vaultwarden, NetBox, Windmill, Grafana, OpenProject, the wiki and the media tools.
This page is how they are backed up natively (application-consistent, point in time), where the key lives, how a
restore is proven, and the steps the lead runs. Where it sits among the other backups: [backup and recovery](/docs/architecture/backup-and-recovery).
Tool reference: [pgBackRest 2.60 on Garage](/docs/reference/external/pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro).

## Design

| Question | Answer |
|---|---|
| Tool | **pgBackRest 2.60.1** (`2.60.1-1.pgdg13+1`, the PostgreSQL project's `trixie-pgdg` repository the members already use; Debian 13's own 2.55.1 predates PostgreSQL 18 support) |
| Where it runs | on every member (role `pgbackrest`, `make postgresql-backup-configure`); the daily timer acts only on the member that is primary when it fires, so it works the same after a failover |
| Repository | Garage bucket `doku-pg-backup`, path `/doku-pg`, through `https://s3.doku-lab.net` (the edge pair; the name pinned in `/etc/hosts`, no DNS needed) |
| What is copied | the whole cluster as files (every database, roles, settings) and every WAL segment: physical, application-consistent (the backup is made consistent by its WAL) |
| Schedule | full on Sunday, differential the other days, 04:15 (after PBS's 01:30 and 03:00 jobs); WAL continuously, at least every 15 minutes while anything is written (`archive_timeout`). One run at a time per member (a lock in `pgbackrest-run`: the timer's run behind it says so and does nothing; an explicit `make postgresql-backup-now` waits up to 30 minutes, `LOCK_WAIT_SECONDS` in `/etc/default/pgbackrest-run`, then ends with `pgbackrest-run: backup NOT STARTED: …` and exit 75: no backup alert, the target fails and shows the unit's last lines; 30 minutes rather than the holder's possible six hours, the unit's `TimeoutStartSec=6h`, so that the operator gets an answer and runs it again later); the timer's catch-up (`Persistent=true`) on a member that became primary later skips a backup of the same kind finished less than 12 hours ago |
| Retention | two full backups and everything between them: restore to any point of the last 7 to 14 days |
| Encryption | AES-256-CBC by pgBackRest on the member, before anything leaves it; Garage holds ciphertext only |
| Load | one process, zstd level 3, no forced checkpoint, `Nice=10`, idle I/O class; on the primary (see *Why on the primary*) |

**Why pgBackRest rather than a scheduled `pg_dump`.** A dump is one consistent copy per database per run: what was
written since the last one is lost, a 24-hour gap at a daily schedule, and a restore replays SQL (slow, and roles and
settings come from a separate `pg_dumpall --globals-only`). pgBackRest gives point-in-time recovery from continuous WAL
archiving (loss bounded to 15 minutes here), differential backups (a week of daily copies costs about one full),
client-side encryption, retention that expires backup and WAL together, verification of every file's checksum, and
an S3 repository natively. WAL-G offers much of the same; pgBackRest is the one Patroni's documentation pairs with,
packaged by the PostgreSQL project for this Debian release, with restore options (`--archive-mode=off`) the drill needs.

**Why on the primary, not a standby.** `backup-standby` needs pgBackRest on one host to drive the others over its own
SSH or TLS protocol: a new network path between the members, keys or certificates, and firewall rules. The load it
would save is small here (a few GiB, at night, one process at idle priority). A follow-up can add it if the backups
ever weigh on the primary.

**What changes on the members, said explicitly:**

- **No change** to `pg_hba`, replication, users, the members' firewall (it filters input only; pgBackRest connects out to
  `192.168.0.21:443`) or the workstation's access. No root SSH: every target uses the access of `make
  postgresql-configure` (the OpenTofu inventory of `terraform/stacks/postgresql`, SSH as the members' administrator,
  key-only, sudo).
- **Cluster-wide settings** (Patroni, `ansible/vars/postgresql-backup.yml` switch `postgresql_wal_archive`):
  `archive_mode=on`, `archive_command=pgbackrest --stanza=doku-pg archive-push %p`, `archive_timeout=900`.
- **A restart of every member**, once, for `archive_mode` (a postmaster setting): `make postgresql-restart-pending`,
  standbys first, the primary last and in place. Every application loses its connections for the seconds PostgreSQL
  takes to stop and start. This is the operator's approval (a restart of the shared database), not covered by the
  backup authorization.
- **One small database**, `backup_marker`, created by the first scheduled backup, closed to every role but the
  superuser (`REVOKE ALL … FROM PUBLIC`; `pg_hba` admits each application to its own database only). Each backup writes
  one row (a random nonce) just before it starts; the drill finds that row in the restored copy.

## Sizing

Garage's data quota is 120 GiB, shared by every bucket. `doku-pg-backup` gets a **40 GiB** quota (Garage refuses
writes beyond it, so a runaway repository cannot take Plane's space). With

- `D` the databases' total size, `c` the compressed fraction (zstd level 3 on PostgreSQL pages: about 0.25 to 0.4),
- `d` the fraction of `D` changed per day (a differential holds all changes since the full),
- `W` the WAL written per day, `w` its compressed fraction (segments ended early by `archive_timeout` are mostly
  zeros and compress to almost nothing),

the repository at its largest (the third full written, before the oldest is expired) is about

```
peak = 3·c·D  +  2·(1+2+…+6)·d·c·D  +  15·w·W  =  3cD + 42dcD + 15wW
```

and must stay under 80 % of the quota (32 GiB), with the bucket's own alert margin. Example: `D` = 5 GiB, `c` = 0.35,
`d` = 2 %, `W` = 2 GiB/day, `w` = 0.25 → 5.3 + 1.5 + 7.5 = **14.3 GiB**. The real numbers come from the cluster
(read-only, no secret):

```sh
make postgresql-backup-size
#   prints per member: <database_bytes>|<wal_bytes since reset>|<seconds since reset>; W = wal_bytes / seconds · 86400
```

and after the first week from `make postgresql-backup-info` (each backup's repository size, the WAL range) or the
metrics `pgbackrest_backup_last_repository_bytes`. If `peak` exceeds 32 GiB: first `pgbackrest_retention_full: 1`
(6 to 7 days of recovery, a third less), then a larger quota in `services/garage/buckets.yaml` at the expense of the
other consumers (record the arithmetic in TASK-070). The quotas together may take at most two thirds of Garage's
120 GiB, and since #683 they take exactly that, so a larger quota here means a smaller one elsewhere
([Garage guide, Quotas](/docs/guides/garage#quotas)).

## Key custody and recovery

What a restore needs: the passphrase `PG_BACKUP_CIPHER_PASS`, the read-only key `doku-pg-backup-read`, Garage, and
this repository. Where each lives:

| Item | Where | Depends on |
|---|---|---|
| Passphrase and the members' write key, in use | each member, `/etc/pgbackrest/conf.d/secrets.conf` (0640 root:postgres) | the cluster |
| Store copy | Phase `/postgresql` (`PG_BACKUP_CIPHER_PASS`, `DOKU_PG_BACKUP_*`, `DOKU_PG_BACKUP_READ_*`) | Phase, **whose own database is in these backups**: never the only copy |
| Bundle copy | the recovery bundle: `/postgresql` is a bootstrap path (`doku-secrets.toml`), age-encrypted; today on the workstation (VM 300) only, a copy outside the homelab is the open blocker below | the age identity only; while it is on the workstation alone, also that VM (and PBS, which backs it up) |
| Paper copy of the passphrase (recommended) | printed once by the operator from the bundle, kept apart from the age identity | nothing here |
| Image copies | PBS's backups of pg-01..03 hold `secrets.conf` (encrypted with PBS's own key, ADR-024) | PBS and its key |

So recovering the key needs neither Phase, nor PBS, nor Garage, nor the cluster: the bundle (or the paper) does,
as [ADR-024](/docs/decisions/adr-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien) set out for PBS and
[ADR-004](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) for bootstrap secrets. The passphrase cannot be
changed for an existing repository: a lost passphrase loses every backup, and a new one means a new repository and a
new full backup.

**Blocker until it is done** (the handoff's open item): the operator has not yet opened the recovery bundle once and
kept a copy outside the homelab. Until then the bundle on the workstation (VM 300, itself in PBS) is the only
independent copy, and the drill's key-recovery run (checklist step 13) cannot be called independent. The backups are
still worth taking meanwhile (they need the bundle or Phase, not the cluster), but TASK-070's third criterion stays
open.

**How recovery is verified.** The restore drill is run a second time with the recovery bundle as the active store
(`.local/secret-store` = `recovery`, the handoff's procedure): it restores only if the bundle's passphrase and read key
are the right ones. Repeat it after every bundle export and at least quarterly.

## Monitoring

`pgbackrest-run metrics` (timer every 10 minutes, on every member) writes `/var/lib/pgbackrest-metrics/pgbackrest.prom`;
Alloy's textfile collector on the members (`alloy_agent_textfile_directory`, `make observability-agents`) sends it with
the host's series (`job="integrations/unix"` live; the rules select by name). Rules in
`services/observability/alerts.yml`, group `postgresql-backups`, all over the newest value of the three members (a
failover changes nothing):

| Alert | Fires when |
|---|---|
| `PostgreSQLBackupTooOld` | the newest backup ended more than 36 hours ago, for an hour (37 h after the last one) |
| `PostgreSQLFullBackupTooOld` | the newest full backup ended more than 8 days ago, for an hour (the Sunday full missed; #722) |
| `PostgreSQLDifferentialBackupTooOld` | the newest differential ended more than 2 days ago, for an hour (two daily runs missed; #722) |
| `PostgreSQLBackupNeverCompleted` | the repository is readable and has held no backup for 36 hours |
| `PostgreSQLBackupChecksumErrors` (critical) | a backup in the repository found invalid page checksums: pgBackRest completes such a backup with exit 0, the run reports it as FAILED (damaged data on the primary) |
| `PostgreSQLBackupRepositoryUnreadable` | no member can read the repository for 30 minutes (Garage, key, passphrase) |
| `PostgreSQLWALArchiveFailing` (critical) | the primary's last archive attempt failed, for 15 minutes |
| `PostgreSQLWALArchiveStale` | nothing archived for 45 minutes (three `archive_timeout` periods), for 15 minutes |
| `PostgreSQLWALDropped` (critical) | pgBackRest logged a drop, the archived segment advanced while the repository was unreadable, or the repository lags behind what PostgreSQL counts as archived; held until a backup that started after the last drop (see below) |
| `PostgreSQLWALArchiveQueueFilling` | WAL waiting to be archived reached 75 % of `archive-push-queue-max` (3 GiB of 4): act before pgBackRest drops it |
| `PostgreSQLWALArchiveWaiting` | 4 segments or more wait on the primary (`.ready` files, `pgbackrest_archive_ready_segments`) for 10 minutes: a push that stalls, long before the queue fills |
| `PostgreSQLWALSegmentsMissing` (critical) | the repository's own listing lacks segments on a timeline, between the oldest backup's start and the newest segment held ("Missing segments" below) |
| `PostgreSQLWALArchiveUnlisted` | the primary could not list the repository's WAL archive for an hour: `PostgreSQLWALSegmentsMissing` cannot fire |
| `PostgreSQLWALArchiveRetrying` | any failed archive attempt in six hours, even one that later succeeded |
| `PostgreSQLWALArchiveUnreported` (critical) | WAL archiving configured (every member exports `pgbackrest_wal_archiving_expected 1`) and no member reports the archiver for 30 minutes: the primary's metrics or Alloy are broken, or it runs without archiving (promoted with `archive_mode` still pending a restart). A switchover moves the series within one metrics run. It also fires when `postgresql_wal_archive` is "pgbackrest" and the rolling restart that turns `archive_mode` on is left for more than 30 minutes, and when archiving is switched to "retiring" by `make postgresql-configure` alone: the expectation comes from the backup role, so run `make postgresql-backup-configure` too ("Before the drop") |
| `PostgreSQLBackupUnobserved` | members that reported in the last seven days stopped for an hour, or the file is no longer rewritten (timer, Alloy, the textfile collector); silent before the first report |

A failed run is a log alert (`services/observability/log-alerts.yml`, Loki's ruler): `PostgreSQLBackupFailed` on
`pgbackrest-run: backup FAILED: <reason>` (printed for every failure, an unexpected error too) or systemd's
`pgbackrest-backup@….service: Failed with result '<timeout, signal, …>'` or `Main process exited, code=exited,
status=<n>/…` (a run killed or ended before it printed), except status 75: an explicit run that found another holding
the lock (`backup NOT STARTED`) is not a failed backup. Nor is a metrics run that breaks after a backup (#793): the
run keeps the backup's exit code and prints `pgbackrest-run: metrics FAILED after the backup: <error>`; metrics no longer
rewritten are `PostgreSQLBackupUnobserved`. Detail: `journalctl -u
'pgbackrest-backup@*'` and `/var/log/pgbackrest/` on the primary.

**Which member backs up.** The same timer runs on every member; each run asks its own Patroni (`/primary`) whether
it is the primary. When the API does not answer (the timer's catch-up at boot, `Persistent=true`, starts once
`patroni.service` has started, not once its API listens; Patroni stopped for maintenance), the run asks again every
10 s for `PATRONI_WAIT_SECONDS` (180 s), then ends undecided: never a guess, never a failed backup.

| Case | The run | Line, exit | Exported | Alert |
|---|---|---|---|---|
| API answers: this member is the primary | checks archiving, writes the marker, backs up | `backup succeeded`, 0; or `backup FAILED: <reason>`, 1 | the metrics after the run (the newest backup) | `PostgreSQLBackupFailed` on a failure; `PostgreSQLBackupTooOld` after 37 h without a backup (36 h, held 1 h) |
| API answers: a replica (503) | nothing | `not the primary`, 0 | its metrics as usual | none |
| API silent for 180 s, the member is in fact the primary (Patroni hung or stopped, PostgreSQL still running) | nothing | `backup NOT DECIDED: …`, 75 (excluded from the backup alert, like `NOT STARTED`) | its metrics as usual; its Patroni series (`patroni_*`, scraped from the same API) are gone | `PostgresMemberMissing` (10 min) for Patroni. Usually Patroni fails over (its leader key expires) and the new primary backs up; only when no failover happens (a paused cluster, no eligible replica) `PostgresNoPrimary` (critical, 2 min) and `PostgreSQLBackupTooOld` after 37 h |
| API silent for 180 s, the member is a replica | nothing; the primary's own run backs up | `backup NOT DECIDED: …`, 75 | its metrics as usual; its Patroni series gone | `PostgresMemberMissing` (10 min) for Patroni; no backup alert |
| API answers, the cluster has no leader | nothing on any member (every `/primary` answers 503) | `not the primary`, 0 | metrics as usual | `PostgresNoPrimary` (critical, 2 min); `PostgreSQLBackupTooOld` after 37 h |

A member that knows it is the primary and cannot back up always alerts (`backup FAILED`); a member that cannot know
leaves the alert to Patroni's own series and to the age of the newest backup. `make postgresql-backup-now` and
`make postgresql-backup-expire` act on the primary named by the members themselves ("With a member down") and run only
there. `make postgresql-backup-expire` fails on a non-zero exit and on `not the primary` (a switchover between the two
questions: nothing was expired). `make postgresql-backup-now` takes the journal's position before it starts the unit
and shows the unit's lines after it (waiting up to 10 s for journald to receive the last one); it succeeds only when
they hold `pgbackrest-run: backup succeeded`, and otherwise fails with the reason: `not the primary` (nothing was
backed up), `NOT DECIDED`, the unit failed, or no such line (read `journalctl -u pgbackrest-backup@<type>.service`
there). A second `make postgresql-backup-now` while a backup of that type still runs is refused.

### Dropped WAL

The archive queue is bounded on purpose (`archive-push-queue-max` 4 GiB): the shared cluster's disk and its commits come
before the point-in-time chain. Past the bound pgBackRest **tells PostgreSQL the WAL was archived and drops it**, the
whole queue at once in asynchronous mode, with only a warning in the PostgreSQL log, which Alloy does not ship
([reference](/docs/reference/external/pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro)). PostgreSQL's
archiver then looks healthy and `PostgreSQLWALArchiveFailing` resolves exactly when the chain breaks. The usual cause is
Garage unreachable: pushes fail, `pgbackrest info` fails too, the queue is dropped, and once Garage is back the repository
catches up within seconds. So the metrics script (every member, every few minutes) watches on the member, not through
the repository:

1. **pgBackRest's own warning.** It reads what `/var/log/pgbackrest/doku-pg-archive-push-async.log` and
   `doku-pg-archive-push.log` gained since its last run for `dropped WAL file '<segment>' because archive queue exceeded
   <size>` (the text of pgBackRest 2.60.1's source; both logs carry it, a segment counts once). Its read position is in
   `archive-push-log.json` beside the metrics, with the log's inode and the length and digest of the last line read
   (not the first line: pgBackRest starts each process's section of a log with the same `PROCESS START` banner), so a
   line is counted once. The package's own `/etc/logrotate.d/pgbackrest` (2.60.1-1.pgdg13+1) rotates `/var/log/pgbackrest/*.log`
   weekly with `copytruncate` and `delaycompress`: the content is copied to `<log>.1` (uncompressed until the next
   rotation) and the log truncated in place. The script then reads the unread tail from `<log>.1` and the log from its
   start, even when it grew past the old offset before the run. A log missing for a while keeps its position; a log seen
   for the first time is read from the end of its last complete line. Lost: what pgBackRest writes between logrotate's
   copy and its truncation (logrotate's own caveat), and a tail rotated twice between two runs (weekly against minutes).
2. **An advance after failing pushes it cannot check.** `pg_stat_archiver.last_archived_wal` moved since the last run
   while `info` could not read the repository **and** a push failed meanwhile (`failed_count` grew or
   `last_failed_time` is newer; `archiver.json` keeps the last run's values): a drop always follows failing pushes.
   An advance without a new failure is pushes that worked while `info` alone did not (Garage restarting, the edge pair
   reloading, a slow answer while PBS loads the same disk): nothing is recorded. It cannot see a drop when the last
   failure came before one metrics run and the drop just after it (no new failure in the next run): the log sign
   covers that case. It can fire falsely when a push fails, `info` is unreadable and the archived segment advances
   in the same run without any drop: one push retried and then accepted while Garage answers slowly.
3. **The repository behind.** `pg_stat_archiver.last_archived_wal` (read first) ahead of `info`'s `archive[].max`
   (read second), for the case where `info` works.

Any of them records the gap in `wal-gap.json` beside the metrics, with the number of segments the log named; the
member keeps `pgbackrest_archive_gap_timestamp_seconds` and `pgbackrest_archive_dropped_segments` until a backup that
started after the last drop completes.

**Before the drop.** `pgbackrest_archive_ready_bytes` is the queue as pgBackRest measures it (the `.ready` files in
`pg_wal/archive_status` times the segment size); `PostgreSQLWALArchiveQueueFilling` warns at 75 % of
`archive-push-queue-max`. Then: repair what stops the pushes (Garage's reachability: the edge pair, Garage itself, the
key, the quota; `/var/log/pgbackrest/doku-pg-archive-push-async.log` says which). If it will last longer than the
remaining quarter of the queue (at the cluster's WAL rate, `pgbackrest_archive_ready_bytes`' slope in Grafana), switch
archiving to `"retiring"` (`/bin/true`, no restart: [rollback](#rollback)) so that nothing more queues and the drop never
happens; the point-in-time chain then has a gap that the next full backup after `"pgbackrest"` returns closes. Run
`make postgresql-backup-configure` right after `make postgresql-configure`, as the rollback does: until it runs, the
members still say archiving is expected (`ARCHIVING_EXPECTED=1`, written by the backup role), nothing reports the
archiver, and `PostgreSQLWALArchiveUnreported` fires, critical, 30 minutes later. Back to `"pgbackrest"`: the same two
targets.

When `PostgreSQLWALDropped` fires: repair the cause (Garage, the edge pair, the key, the quota: `PostgreSQLWALArchiveRetrying`
and `/var/log/pgbackrest/doku-pg-archive-push-async.log` on the primary say which), then **take a full backup at once**
(`make postgresql-backup-now POSTGRESQL_BACKUP_NOW_APPROVED=yes POSTGRESQL_BACKUP_TYPE=full`). Until it completes,
recovery is possible to the end of an existing backup, not to a point between them past the gap. The record is on the
member that was primary when it was seen, and stays there after a failover: every member reads its own logs and clears
its record only after such a backup.

### Missing segments

The metrics run on the primary also lists the repository's WAL archive (`pgbackrest repo-ls --recurse` of
`archive/doku-pg/<current archive id>`: read only, nothing expired or deleted) and exports, per timeline, the segments
missing from the span recovery needs (`pgbackrest_archive_missing_segments{timeline}`; #722). The span starts at the
oldest good backup's start segment on its timeline; a later timeline starts at its first segment or where the previous
one ended (its `.partial`), whichever is lower, so a hole at a promotion is seen and a branch from an older point is
not one; each ends at its newest segment, or before its `.partial`. Older timelines and segments are left out (expire
removes them). It proves that the segments are there, not what they hold; the restore drill reads them. On the Backups
dashboard: failed archive pushes per hour (`increase(pgbackrest_archive_failed_count[1h])`, not pg_stat_archiver's
cumulative count), segments waiting, segments missing.

When `PostgreSQLWALSegmentsMissing` fires: the hole is what `PostgreSQLWALDropped` would show had it been seen at the
time (the same repair: the cause, then a full backup at once); `pgbackrest repo-ls --recurse archive/doku-pg/<id>`
on a member names the segments around it.

### A full bucket

Garage refuses a write that would take the bucket past its size quota ("Bucket size quota is reached"); deletions and
writes that do not grow the bucket pass (Garage v2.6.0, `src/api/s3/put.rs` `check_quotas`). A full `doku-pg-backup`
stops both the backups and the WAL pushes (`PostgreSQLWALArchiveFailing`, then `PostgreSQLBackupFailed`), and nothing
frees space by itself: pgBackRest expires only after a successful backup. `make garage-buckets-plan` says what the
bucket holds once that is above 80 % of its quota, and warns when it is at or above it.

No alert watches the quota: Garage's `/metrics` (v2.6.0) has no series per bucket; the bucket's size is only in the
admin API (`GetBucketInfo` `bytes`), which nothing scrapes. That is the missing piece (a scrape of the admin API, or a
textfile series from the members with the quota as a setting); until then the plan's warning and `make
postgresql-backup-info` are where to look.

To recover, in order:

1. **Raise the quota** if Garage has room (`GarageAlmostFull` quiet): `quota.max_size` in `services/garage/buckets.yaml`,
   reviewed, then `make garage-buckets-plan` and `make garage-buckets-apply GARAGE_APPLY_APPROVED=yes`. Archiving resumes
   on its own; take a full backup if WAL was dropped meanwhile ("Dropped WAL").
2. Otherwise **expire by hand**, which deletes backups. Read `make postgresql-backup-info` first (which full backups
   exist, which one the keep count leaves), then `make postgresql-backup-expire POSTGRESQL_BACKUP_EXPIRE_APPROVED=yes
   POSTGRESQL_BACKUP_EXPIRE_KEEP=1` keeps the newest full backup with its differentials and WAL and removes the older
   one (it runs on the primary only). pgBackRest then rewrites its `backup.info`, smaller
   than before, which the quota lets through (inferred from both sources, *not observed*).

## Restore drill

`make postgresql-restore-drill` restores the newest backup into **one disposable VM of the existing workflow**
([disposable VM](/docs/guides/disposable-vm), lab-disp-01..04 on pve-lab; size `medium` for 16 GB of disk), never into the
cluster:

1. On the primary, read only (`pgbackrest-run drill-expect`): `pgbackrest info` (the newest backup without errors) and,
   in a read-only session, the marker row written just before that backup began. The scheduled run passes the row's id
   to pgBackRest as the backup's annotation (`--annotation=marker=<id>`, shown by `info --output=json`), so the drill
   finds the row by id; for a backup without one (taken by hand), the newest row written before the second after the
   backup's start (pgBackRest's start time has whole seconds, the row is written milliseconds before it).
   Every member is asked who the primary is, and a member that does not answer is passed over: the drill runs with a
   member down (it must: a restore is needed when something is broken). It stops, before anything is restored, when
   the members that answer do not name one primary or the primary itself does not answer.
2. On the VM: PostgreSQL 18 and pgBackRest of the members' versions, the repository with the **read-only key**
   (`doku-pg-backup-read`: the drill cannot write to or remove anything from the bucket), `restore --type=immediate
   --archive-mode=off` at the members' data path, started on a local socket only (no TCP listener, archiving off).
3. Proof: the restored marker row equals the primary's (id and nonce), and `pg_dump -f /dev/null` of every database
   exits 0: it reads every table to its end and the whole catalog, so a damaged heap page or a missing file fails the
   drill. Indexes are not read (pg_dump writes only their definitions); an index-only corruption passes. The result
   line is `restore drill passed: backup <label> (<type>), marker <id:nonce>, <n>
   databases read`.
   The drill's Ansible gets only the read key and the passphrase: `scripts/secrets.py run /postgresql` exports the whole
   path, and `make postgresql-restore-drill` unsets every other variable (superuser and replication passwords, the write
   key, the applications' passwords) before it starts.
4. Always, pass or fail: PostgreSQL stopped, the data directory, the passphrase and the key removed from the VM;
   `make disposable-vm-down` removes the VM.

**Point in time**: `POSTGRESQL_RESTORE_TARGET="2026-12-06 10:00:00+00"` restores to that time (`--type=time`) from
the newest backup without errors that ended before it, named with `--set` (pgBackRest alone would take the newest that
ended before the target even with checksum errors), and expects the newest marker written up to it: it proves WAL replay
as well. Before restoring, it checks on the primary (read only) that the repository holds the WAL up to the target: the
primary's last archived segment arrived at least two minutes after the target, and the repository is not behind it
(dropped WAL). Otherwise it refuses with the time to wait for (the target plus `archive_timeout` plus two minutes),
because a recovery that ends before its target stops with a FATAL error (PostgreSQL 18, "Archive Recovery"). Recovery to
a time also needs a commit after the target in the archived WAL; the applications on the cluster provide them, and a
target in a period with no write at all would still fail during the restore. Cost: nothing beyond the WAL archive the
backups already need, so it is in.

Not built here (follow-ups in the [matrix's document](/docs/architecture/backup-and-recovery#follow-up-tasks)): restoring
the whole cluster in place (Patroni's custom bootstrap from pgBackRest), and restoring one database into production
(restore to a disposable VM, `pg_dump` the database there, `pg_restore` into the cluster).

## After a major-version upgrade

`make postgresql-upgrade` makes a new database system with a new data path. pgBackRest follows only when its
configuration does, and the repository's stanza only after `stanza-upgrade`; until both, every WAL push fails. In order:

1. **In the upgrade's change** (before `make postgresql-upgrade`): `pgbackrest_pg_path` in the role's defaults moves to
   the new version's path with `patroni_postgresql_version` (`tests/postgresql-backup.py` fails while they disagree), and
   the pgBackRest version supports the new major version.
2. **After the upgrade**: `make postgresql-backup-configure` (approved as usual) writes the new `pg1-path` on every
   member. Its stanza step then stops on the primary with "The repository's stanza doku-pg does not match this
   database …": the expected message, not a fault (pgBackRest 2.60.1 says "backup and archive info files exist but do
   not match the database").
3. The stanza upgrade, on the primary only:
   `.venv/bin/ansible pg-0N -i .local/inventory/postgresql-inventory.json -b --become-user postgres -m ansible.builtin.command -a "pgbackrest --stanza=doku-pg stanza-upgrade"`.
4. `make postgresql-backup-configure` again: the stanza step passes and `check` proves archiving.
5. A full backup at once: `make postgresql-backup-now POSTGRESQL_BACKUP_NOW_APPROVED=yes POSTGRESQL_BACKUP_TYPE=full`.
   The backups of the old version stay restorable with the old major version only.

Between the upgrade and step 3 `PostgreSQLWALArchiveFailing` fires and the WAL waits **in `pg_wal`** (PostgreSQL keeps
every segment whose archive command failed; the spool holds only pgBackRest's status files). The 4 GiB queue bound still
applies then: in 2.60.1 the drop is decided before the archive-info check, in the synchronous and asynchronous paths
alike (source, `src/command/archive/push/push.c`), so a long delay ends in dropped WAL ("Dropped WAL" above). That
order is read in the source, *not observed*.

## A rebuilt or new member

With archiving on, the Patroni role refuses a member without pgBackRest's files, and refuses archiving into a repository
whose stanza is missing (read only, `pgbackrest info`; an unreadable repository does not block it). For a member
rebuilt from scratch, in order, each limited to that member (`POSTGRESQL_CONFIGURE_ARGS` /
`POSTGRESQL_BACKUP_CONFIGURE_ARGS` with `--limit pg-0N`):

1. `make postgresql-configure`: the disk, the packages and the PostgreSQL project's repository, etcd; it stops at
   "Refuse WAL archiving before pgBackRest is configured on this member". Expected.
2. `make postgresql-backup-configure`: pgBackRest, its configuration and units. Patroni does not run on the member yet,
   so the role says "No member of this run has a running Patroni …" and skips the stanza, which the cluster's primary
   already holds.
3. `make postgresql-configure` again: Patroni starts, the member clones from the primary.

A whole new cluster takes step 2 once more after step 3, so that the primary creates the stanza.

## With a member down

A member that cannot be reached (its node down) or whose Patroni is stopped changes nothing about where backups go:
the scheduled run decides on each member for itself (Monitoring, "Which member backs up"), and every target that has
to find the primary asks each member that answers who it is and takes the one they all name, which must answer itself
(`ansible/roles/pgbackrest/tasks/primary.yml`; the restore drill uses the same rule). Never the first member of the
inventory. An answer is Patroni's `/cluster` with status 200 (an error response is no answer, whatever it carries), and
it must name exactly one leader: one member that answers with no leader or with two (a failover in progress) refuses
the target. One answering member is enough only when it is the leader itself: a lone replica naming a leader that does
not answer refuses the drill, `postgresql-backup-now` and `-expire`. `make postgresql-backup-configure` (the role)
asks the same of the answers but not that the leader answers itself: a lone replica of the run naming the leader is
enough, and the stanza step then runs on that leader if it is in the run, or is skipped with a message when it is not.

- `make postgresql-backup-now`, `-expire`, `-size`, `-info`: the members that answer do the work (the primary for a
  backup or an expire, each member for a read), and one line at the end names the member that could not be reached
  (`Could not reach pg-0N: passed over; the other members answered.`), exit 0. No member answering: `No member of
  doku-pg answered`, exit non-zero. Members that name different primaries, or a primary that does not answer: nothing
  is started, exit non-zero (read `make postgresql-status`).
- `make postgresql-status`: lists the cluster from the first member that answers and names each member it cannot reach
  (`pg-0N: unreachable`); none answering: `no member answered patronictl list`, exit non-zero.
- `make postgresql-restore-drill`: as above; the drill passes with a member down or with its Patroni stopped.
- `make postgresql-backup-configure` **refuses** a run with a member it cannot reach, on purpose: a configuration change
  that reaches two members leaves the third with the older one. To apply one while a member is down, name the others:
  `scripts/secrets.py run /postgresql -- make postgresql-backup-configure POSTGRESQL_BACKUP_CONFIGURE_APPROVED=yes
  POSTGRESQL_BACKUP_CONFIGURE_ARGS="--limit pg-02,pg-03"` (the members that are up). The stanza is created or checked
  on the primary those members name; when the primary is not among them, the run says so and skips it. When the member
  is back, run the target once without `--limit`: it gets the configuration, units and timers of the others, and the
  stanza is checked again.
- `make postgresql-configure`, `make postgresql-restart-pending` and `make postgresql-upgrade` also refuse a degraded
  cluster, by design: their health checks require every member (a restart or an upgrade with a member missing has no
  standby to fall back on).

## Limits

- **What protects the databases, and against what** (reviewed on 2026-12-29, #718: no second pgBackRest repository on
  the NAS; the operator's decision, because the replica below already gives that copy):

  | Mechanism | Where | Survives | Does not survive | Needs, to recover |
  |---|---|---|---|---|
  | Three PostgreSQL members | NVMe of pve-core, pve-compute, pve-lab | one member or host | a deletion or corruption, replicated at once | nothing |
  | pgBackRest repository, full and differential backups with continuous WAL | Garage on `fast-pool` (NAS, NVMe) | the cluster; a point in time since the oldest backup kept, normally 15 minutes lost at most; gaps after an unplanned failover or dropped WAL (below) | `fast-pool`; a member's key that deletes | Garage, the passphrase, the read key |
  | Garage's replica (#720) | `backup-pool` (NAS, another disk) | `fast-pool`; a deletion in Garage (48 hourly, 35 daily snapshots) | the NAS; up to about 1 h 15 of the newest WAL | the NAS, Garage rebuilt from the replica, the same passphrase and key |
  | PBS images of the three members | `backup-pool` | a member's disk | the NAS; not consistent across members, a day old at most | PBS |

  Shown: on 2026-12-23 (00:07Z) the databases came back from **the replica alone** in a disposable VM: backup chosen
  from the restored repository, WAL replayed to 2026-12-22 23:15:01Z, the marker row matched, 19 databases read.
  Not shown: the same with Phase unavailable, the credentials then coming from the recovery bundle (#750), and every
  object compared rather than a sample. **Not covered by any of them: the loss of the house or of the NAS together with
  the members.** An independent copy outside the house is the next improvement (#750, #721).
- **After the loss of `fast-pool`** (the cluster itself keeps running: it is not on the NAS): archiving waits while
  Garage is away (below, *Garage down*); restored from the replica, the repository lacks what was pushed after its
  newest snapshot, so the WAL chain has a hole (`PostgreSQLWALSegmentsMissing`) and a point-in-time restore reaches
  back only to the replica's snapshot. Take a full backup as soon as Garage is back (`make postgresql-backup-now
  POSTGRESQL_BACKUP_NOW_APPROVED=yes POSTGRESQL_BACKUP_TYPE=full`). The restore from the replica
  worked on 2026-12-23; to repeat it: `make garage-restore-exercise GARAGE_RESTORE_POSTGRESQL=yes` runs this drill
  against a restored Garage, recovered to the snapshot's time minus 45 minutes (#718), in restored mode
  (`POSTGRESQL_RESTORE_GARAGE=restored`): no cluster inventory, so neither the primary nor the original repository is
  read; the backup is chosen from the restored repository (`pgbackrest-run drill-choose`, the same choice as
  `drill-expect`), and the restored copy must hold at least the marker row the backup's annotation names (its nonce
  needs the primary). The recovery reaching its target shows the archived WAL is there.
- **The members' key can delete.** Garage has no object lock and pgBackRest expires its own backups, so the write key
  has delete rights: a compromised member can remove the repository. The replica's own snapshots on
  `backup-pool` (48 hourly, 35 daily, out of that key's reach) and PBS's images of the members are the defences.
- **Garage down** stops backups and WAL archiving; PostgreSQL keeps running. WAL waits in `pg_wal` up to 4 GiB, then
  is dropped (the point-in-time chain has a gap until the next backup); `PostgreSQLWALArchiveFailing` fires within
  15 minutes, `PostgreSQLWALArchiveQueueFilling` at 3 GiB, `PostgreSQLWALDropped` at the first metrics run after the
  drop, from pgBackRest's warning in its log ("Dropped WAL" above).
- **An unplanned failover leaves a gap.** Only the primary archives (`archive_mode=on`). A standby promoted by Patroni
  archives what it writes from then on, never the WAL it received by streaming (PostgreSQL 18, section 26.2.9: it "will
  not archive any WAL or timeline history files that it did not generate itself"). Segments the old primary had not
  archived when it went down (normally the current one, up to 15 minutes; more if Garage was slow) are missing from the
  repository. A point-in-time restore into that window fails ("recovery ended before the target"); one before it or after
  the next backup works. No alert sees it: the archive is not behind, it has a hole in the old timeline. After an
  unplanned failover, take a backup at once: `make postgresql-backup-now POSTGRESQL_BACKUP_NOW_APPROVED=yes
  POSTGRESQL_BACKUP_TYPE=diff`. A switchover (`patronictl switchover`) has no gap: the old primary archives its last
  segment before it stops. `archive_mode=always` would close it and is a considered follow-up only
  ([design notes](/docs/architecture/backup-and-recovery#design-notes-for-the-rest-of-task-070)).

## Live checklist (the lead)

Offline first, every time: `make postgresql-backup-check postgresql-check garage-buckets-check`. Steps 9 and 13 need
the operator (marked); everything else is the backup authorization of TASK-070.

**Unverified until read live.** Each item was read in the source of the version installed, never observed here; the
first live run confirms it or corrects this guide and the reference:

| Item | What the source says | Where it is read live |
|---|---|---|
| Patroni's `/cluster` fields | 4.0.7: `members[]` with `name`, `role`, `state`, `lag` (not on the leader), and only when set `pending_restart`, `tags`, `timeline`; `pause`; no `scope` (the playbook uses `patroni_scope`) | step 9's check play |
| `patronictl switchover … --leader --candidate --force` | immediate, no prompt; a refusal prints "Switchover failed, details: 412, …" and exits 0; in quorum mode a named candidate need not be a quorum standby | step 9, the switchover's output |
| `stanza-create`'s text, and `archive_mode` | "already exists on repo1 and is valid" on a rerun; `archive_mode` not checked by `stanza-create` | step 5, and any later `make postgresql-backup-configure` |
| The queue-max drop | past 4 GiB: WAL reported archived to PostgreSQL and dropped, an `.ok` file, the warning `… P00   WARN: dropped WAL file '<segment>' because archive queue exceeded 4GB` in both archive-push logs and the PostgreSQL log | only if Garage is down that long ("Dropped WAL"); meanwhile that `/etc/logrotate.d/pgbackrest` on a member is the package's (`weekly`, `copytruncate`, `delaycompress`; a conffile, so a local edit would show in `dpkg --verify pgbackrest`) |
| The set a point-in-time restore selects | the newest backup stopped before the target, an `error` one included (so the drill passes `--set`) | step 12 |
| `annotation` in `info` | an object of strings, `{"marker": "42"}`, present only on a backup that has one (the script reads `.get("annotation")`) | step 11 |
| `archive[].max` in `info` | a 24-character segment name, `"000000010000000A000000F0"`, or `null` while nothing is archived for that database (the script skips null) | step 10, then 11 |
| Secure options redacted | `repo1-cipher-pass` and the S3 keys appear as `<redacted>` in the command-begin log line; error messages not checked | the output of steps 5 and 11 |
| systemd's lines for exit 75 | `pgbackrest-backup@full.service: Main process exited, code=exited, status=75/TEMPFAIL`, then `Failed with result 'exit-code'` (the alert excludes `status=75/` and ignores result `exit-code`) | `journalctl -u 'pgbackrest-backup@*' -o cat` after the first `backup NOT STARTED`, or any failed run's `status=` line |
| Alloy 1.22's textfile block | `prometheus.exporter.unix` with `set_collectors` including `textfile` and `textfile { directory = … }` | step 6, on one member first |

```sh
# 1. Sizing (read only). Record D, W and the formula's result in TASK-070; adjust the quota first if peak > 32 GiB.
make postgresql-backup-size
#    "Show what this member read" once per member that answers: "<database_bytes>|<wal_bytes>|<seconds>"

# 2. The bucket, its two keys and its quota.
scripts/secrets.py run /garage -- make garage-buckets-plan
#    prints: "key doku-pg-backup: would create; its secret goes to /postgresql as DOKU_PG_BACKUP_ACCESS_KEY_ID …",
#    the same for doku-pg-backup-read, "bucket doku-pg-backup: would create", two grants,
#    'bucket doku-pg-backup: would set the quota to {"maxSize": 42949672960, "maxObjects": null}
#    (now {"maxSize": null, "maxObjects": null})'; nothing else for this bucket
scripts/secrets.py run /garage -- make garage-buckets-apply GARAGE_APPLY_APPROVED=yes
#    prints the same as done, then "after apply:" and "Garage matches services/garage/buckets.yaml"

# 3. The passphrase (made once, never printed).
make postgresql-backup-secrets POSTGRESQL_BACKUP_SECRETS_APPROVED=yes

# 4. The bundle with the new values of /postgresql (OPERATOR: then the copy outside the homelab, which lifts the blocker,
#    and the paper copy of the passphrase if wanted).
scripts/secrets.py recovery-export

# The first rollout goes one member at a time where a mistake would reach every member at once: one member first
# (any member that is up; which one does not matter, the order does), then the others.
first=pg-01   # or pg-02, pg-03: one that make postgresql-status lists
# 5. First the package, simulated on that member (read only; apt-get -s takes no lock):
.venv/bin/ansible "$first" -i .local/inventory/postgresql-inventory.json -b -m ansible.builtin.command -a "apt-get -s install --no-install-recommends pgbackrest=2.60.1-1.pgdg13+1"
#    "Inst pgbackrest (2.60.1-1.pgdg13+1 …)" and perhaps new libraries; STOP if any line is "Inst <name> [" (an
#    upgrade: the bracket holds the installed version) or "Remv <name>" for postgresql-*, libpq*, patroni, etcd-server,
#    etcd-client, vip-manager2, python3-psycopg2 or python3-etcd. The role refuses that case by itself too ("Refuse an
#    installation that would upgrade or remove the PostgreSQL and Patroni stack"), and output with neither "Inst
#    pgbackrest" nor "pgbackrest is already the newest version" ("Refuse a simulation it does not understand").
#    STOP POINT: read the simulation's output and then the check-mode run's output below before anything else.
#    Then pgBackRest on the members, check mode first: package, files, units "changed"; stanza-create skipped; no failure.
scripts/secrets.py run /postgresql -- make postgresql-backup-configure POSTGRESQL_BACKUP_CONFIGURE_APPROVED=yes POSTGRESQL_BACKUP_CONFIGURE_ARGS=--check
scripts/secrets.py run /postgresql -- make postgresql-backup-configure POSTGRESQL_BACKUP_CONFIGURE_APPROVED=yes
#    recap failed=0 on pg-01..03; "Create or check the stanza" changed on the primary only
make postgresql-backup-info
#    each member: "stanza: doku-pg", "status: error (no valid backups)" — expected before the first backup

# 6. Metrics and alerts: the textfile collector on one member first, then the other two, then the rules. A wrong block
#    makes Alloy refuse its whole configuration (alloy fmt checks syntax only): one member at a time.
scripts/secrets.py run /switch /garage /access-point -- make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes OBS_ANSIBLE_ARGS="--limit postgresql --check"
scripts/secrets.py run /switch /garage /access-point -- make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes OBS_ANSIBLE_ARGS="--limit $first"
.venv/bin/ansible "$first" -i .local/inventory/postgresql-inventory.json -b -m ansible.builtin.command -a "systemctl is-active alloy"
#    STOP POINT: "active"; then, within two scrape intervals, in Grafana (Explore, VictoriaMetrics):
#    pgbackrest_metrics_timestamp_seconds{instance="<that member>"} exists. Only then the other two (the ! in single
#    quotes: an interactive shell would expand it):
scripts/secrets.py run /switch /garage /access-point -- make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes OBS_ANSIBLE_ARGS="--limit 'postgresql:!'$first"
#    if Alloy is not active on that member: journalctl -u alloy -n 50 there, fix alloy_agent's template, nothing else changes
scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes
#    in Grafana (Explore, VictoriaMetrics): pgbackrest_info_success{instance=~"pg-0."} is 1 on three members

# 7. The switch: commit postgresql_wal_archive: "pgbackrest" in ansible/vars/postgresql-backup.yml (the Patroni role
#    refuses it on a member without step 5). Check mode, then the settings (a reload; nothing restarts):
scripts/secrets.py run /postgresql -- make postgresql-configure POSTGRESQL_CONFIGURE_APPROVED=yes POSTGRESQL_CONFIGURE_ARGS=--check
scripts/secrets.py run /postgresql -- make postgresql-configure POSTGRESQL_CONFIGURE_APPROVED=yes
#    STOP POINT after the check mode: the diff of /etc/patroni/dcs.yml holds exactly the three keys archive_command,
#    archive_mode "on", archive_timeout 900, and nothing restarts (no "Restart" task changed). Then the real run: the
#    same diff; "Apply the cluster-wide Patroni settings" changed once
make postgresql-status
#    STOP POINT: the three members with "Pending restart: *", the same leader and timeline as before, none restarted

# 8. Nothing archives yet (archive_mode is still off): no alert expected besides PostgreSQLBackupNeverCompleted later.

# 9. OPERATOR'S APPROVAL (given: "supported rolling restart and controlled switchover procedures"): the standbys
#    restarted one at a time, then a controlled switchover. Applications connected to the primary lose their
#    connections once, at the switchover (seconds: they reconnect to the new primary); a standby's restart drops only
#    that standby's connections. Never all members at once.
make postgresql-status                       # STOP POINT: before; note the leader and the timeline
make postgresql-restart-pending POSTGRESQL_RESTART_APPROVED=yes
#    "Refuse unless the cluster is healthy" ok first (not paused, one running leader, every member streaming with a
#    known lag; otherwise nothing restarts and the message names the member); the same check at the start of every
#    member's turn ("Refuse this member's turn unless the cluster is healthy"); each standby restarted, then "Wait
#    until /cluster shows this member streaming again" retries for tens of seconds (Patroni publishes a member's state
#    once per 10-s loop: a restarted standby reads "running" first) and is ok, up to five minutes; "Read the cluster
#    again" may retry up to a minute for a candidate at lag 0 (lag in /cluster is up to a loop old); "Refuse the
#    primary's turn unless every standby streams again" ok (also every standby within 1 MiB of lag,
#    maximum_lag_on_failover, and a candidate at lag 0); "Switch over to the restarted standby"
#    changed on the old primary (patronictl: 'Successfully switched over to "pg-0N"'); "Wait until the candidate leads
#    and the old primary streams from it" ok; "Require one leader, every other member streaming, nothing pending, and
#    the expected timeline" ok.
#    If the switchover is refused or does not complete, the play stops with "did not complete (…)" and the cluster as
#    it is: read `patronictl -c /etc/patroni/config.yml list` and `journalctl -u patroni` on both members; nothing was
#    restarted in place. Run the step again once the cluster is healthy (members already restarted are skipped).
#    If the old primary leads again before its own restart (a failback), the play stops with "leads again" and
#    restarts nothing in place.
#    POSTGRESQL_PRIMARY_IN_PLACE=yes restarts the primary in place instead: the lesser path (a longer interruption, the
#    same leader), only on the operator's word.
make postgresql-status                       # STOP POINT: after; another leader, the timeline one higher, no pending
#                                              restart, every replica streaming within 1 MiB of lag, 0 after a minute
#    STOP POINT right after the switchover, on the new primary: the first real push.
.venv/bin/ansible <new primary> -i .local/inventory/postgresql-inventory.json -b --become-user postgres -m ansible.builtin.command \
  -a "psql -X -At -c 'SELECT last_archived_wal, last_failed_wal, failed_count FROM pg_stat_archiver'"
.venv/bin/ansible <new primary> -i .local/inventory/postgresql-inventory.json -b -m ansible.builtin.command \
  -a "tail -n 20 /var/log/pgbackrest/doku-pg-archive-push-async.log"
#    a segment archived, failed_count 0, "pushed WAL file" lines; if pushes fail and keep failing, go to "retiring"
#    (Rollback) before the queue fills.

# 10. Archiving end to end and the daily timer.
scripts/secrets.py run /postgresql -- make postgresql-backup-configure POSTGRESQL_BACKUP_CONFIGURE_APPROVED=yes
#    "Check archiving end to end" ok on the primary; "Schedule the daily backup" changed

# 11. The first full backup (minutes; the primary's load stays at idle priority).
make postgresql-backup-now POSTGRESQL_BACKUP_NOW_APPROVED=yes
#    the primary's lines, shown by the target: "pgbackrest-run: backup succeeded (type full, marker 1, <n> s)"; it runs
#    on the primary only
make postgresql-backup-info
#    "status: ok", one full backup, its database and repository sizes, a WAL range: record them in TASK-070
#    STOP POINT: the fields the metrics and the drill parse, in the JSON form, on the primary:
.venv/bin/ansible <primary> -i .local/inventory/postgresql-inventory.json -b --become-user postgres -m ansible.builtin.command \
  -a "pgbackrest --stanza=doku-pg --output=json info"
#    status.code 0; archive[].database.id and min/max (segment names); backup[].label, type, timestamp.start/stop
#    (epoch seconds), info.size, info.repository.delta, annotation.marker, error absent or false. A field that differs
#    from the "unverified until read live" table: stop, and correct the script and this guide first.

# 12. The restore drill into a disposable VM, then the point-in-time variant.
make disposable-vm-up DISPOSABLE_VM_APPROVED=yes DISPOSABLE_OWNER=lead DISPOSABLE_SIZE=medium DISPOSABLE_TTL=24h
#    JSON with "name": "lab-disp-0N", "status": "ok"
scripts/secrets.py run /postgresql -- make postgresql-restore-drill POSTGRESQL_RESTORE_DRILL_APPROVED=yes DISPOSABLE_NAME=lab-disp-0N
#    "restore drill passed: backup <label> (full), marker 1:<nonce>, <n> databases read"; the clean-up tasks ok
make postgresql-backup-now POSTGRESQL_BACKUP_NOW_APPROVED=yes POSTGRESQL_BACKUP_TYPE=diff   # marker 2
#    wait two minutes, note the time T (UTC). WAL written at T reaches the repository only when its segment closes
#    (archive_timeout: at most 15 minutes later): wait until T + 17 minutes. Earlier, the drill refuses before restoring
#    anything ("the segment holding the target is not archived yet: wait until HH:MM UTC"); wait and run it again.
#    Never force a WAL switch for the drill. Then:
scripts/secrets.py run /postgresql -- make postgresql-restore-drill POSTGRESQL_RESTORE_DRILL_APPROVED=yes DISPOSABLE_NAME=lab-disp-0N POSTGRESQL_RESTORE_TARGET="<T>+00"
#    "restore drill passed: …, marker 2:<nonce>, …" (the newest marker before T, reached by WAL replay)

# 13. OPERATOR (the bundle's copy outside the homelab exists): the key-recovery run, with the bundle as the store.
#     .local/secret-store = recovery (the handoff's procedure), SECRET_STORE unset; then
scripts/secrets.py run /postgresql -- make postgresql-restore-drill POSTGRESQL_RESTORE_DRILL_APPROVED=yes DISPOSABLE_NAME=lab-disp-0N
#    the same "restore drill passed" line: the bundle's passphrase and read key restore. Select phase again.
make disposable-vm-down DISPOSABLE_VM_APPROVED=yes DISPOSABLE_NAME=lab-disp-0N

# 14. Alerts reach Discord: a failed run on purpose (an unknown type fails on the primary, after nothing was written).
.venv/bin/ansible postgresql -i .local/inventory/postgresql-inventory.json -b -m ansible.builtin.command -a "systemctl start pgbackrest-backup@induced.service"
#    the primary: non-zero exit and "pgbackrest-run: backup FAILED: unknown backup type 'induced'";
#    PostgreSQLBackupFailed (instance pg-0N) in Discord within ~15 minutes, resolved after
```

Record each step's output in TASK-070 (evidence), with the sizes of step 11 and the drill lines of steps 12 and 13.

## Rollback

- **Before step 9** (archiving not in effect): `make postgresql-backup-configure` with the switch "off" leaves the
  backup timer stopped; the members keep pgBackRest installed, which costs nothing. Nothing of PostgreSQL changed.
- **After step 9**: commit `postgresql_wal_archive: "retiring"`, `make postgresql-configure` (archive_command becomes
  `/bin/true` at once: no WAL piles up), `make postgresql-backup-configure` (the timer stops), then, with the operator's
  approval, `make postgresql-restart-pending` (archive_mode off: the same rolling restart and switchover, leadership
  moves once more and applications reconnect once); then commit `"off"` and `make postgresql-configure` once more.
  Never straight from "pgbackrest" to "off": the Patroni role accepts "off" only on members whose live
  `archive_mode` reads off (a member whose PostgreSQL does not answer refuses too; one being built, without a database,
  does not), since archive_command would be empty and the primary would keep every segment, unbounded. The cluster-wide
  settings are written only by a run that reaches the leader, and "off" only by one that reaches every member, each
  reading off: otherwise (`--limit`, a member that failed) the role says what it lacked and leaves them as they were.
  Which member leads does not matter to the applications (they follow the leader); `patronictl switchover` back to the
  former leader is an ordinary switchover if wanted.
- **A switchover that stopped half way** (the play's "did not complete"): Patroni either completed it after the play
  gave up or kept the old leader; `make postgresql-status` says which. Neither needs a rollback; run step 9 again.
- **Garage**: the bucket and keys stay (`garage-buckets.py` never deletes); removing them is a manual step in the
  [Garage guide](/docs/guides/garage).
- **The marker database** stays (a few kB); `DROP DATABASE backup_marker` by hand if the backups are retired for good.
