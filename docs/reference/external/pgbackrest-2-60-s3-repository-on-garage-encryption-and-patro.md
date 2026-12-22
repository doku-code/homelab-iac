---
title: 'pgBackRest 2.60: S3 repository on Garage, encryption and Patroni'
description: 'pgBackRest 2.60.1 (trixie-pgdg) for PostgreSQL 18 under Patroni: package, S3 calls Garage v2.6.0 serves, client-side encryption, settings and restore options'
published: true
tags:
- cli-reference
- current
- reference
- external
- cli
- pgbackrest
- postgresql
- garage
- s3
- backup
editor: markdown
date: '2026-12-21T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# pgBackRest 2.60: S3 repository on Garage, encryption and Patroni

> **ID:** REF-pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro · **Type:** cli-reference · **Status:** current · **Updated:** 2026-12-21 · **Source:** Homelab/homelab-iac · commit [7d86d46e7a4d](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/7d86d46e7a4da4e2d087f47accee570d9364f069/docs/reference/external/pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro.md) · `docs/reference/external/pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro.md)
>
> **Related:** [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md) · [M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M023-p0-storage-backup-pool-proxmox-backup-server-shared-installa.md)

## Purpose

How the role `pgbackrest` and the restore drill use pgBackRest ([guide](/docs/guides/postgresql-backups)). Sources
read 2026-12-05: pgbackrest.org `configuration.html` and `command.html` (current release), the package indexes of
`apt.postgresql.org` (`dists/trixie-pgdg/main/binary-amd64/Packages.gz`) and of Debian 13.8 (`deb.debian.org`, trixie
main), Garage's `doc/book/reference-manual/s3-compatibility.md` and `doc/api/garage-admin-v2.json` at tag `v2.6.0`.

## Package

| Source | Version | Note |
|---|---|---|
| apt.postgresql.org `trixie-pgdg` | `2.60.1-1.pgdg13+1` (also 2.60.0, 2.59.3) | depends on `postgresql-common`, `libpq5`, `libssh2-1t64`, `libzstd1`, `libsystemd0` \[verified: Packages index\] |
| Debian 13 `trixie` main | `2.55.1-1` | predates PostgreSQL 18 support (added in 2.56) \[verified: Packages index; inferred: release notes\] |

The members already have the PGDG source and its key (`ansible/roles/patroni_postgresql/tasks/packages.yml`); its pin
gives the repository priority 100, so the role installs the exact version (`pgbackrest=2.60.1-1.pgdg13+1`). \[observed: project\]

## Commands

| Command | Purpose | Notes |
|---|---|---|
| `pgbackrest --stanza=doku-pg stanza-create` | creates the repository's stanza; on a later run checks it against the cluster | needs the local socket; idempotent; refuses a stanza of another system id \[verified: command.html\] |
| `pgbackrest --stanza=doku-pg check` | forces a WAL switch and waits for the segment in the repository | proves archive_command end to end \[verified: command.html\] |
| <code>pgbackrest &#45;&#45;stanza&#61;doku&#45;pg &#45;&#45;type&#61;full&#124;diff &#45;&#45;annotation&#61;marker&#61;&#60;id&#62; backup</code> | a backup; a diff with no full in the repository becomes a full | `expire-auto` (default on) expires after a successful backup \[verified: configuration.html\]; `annotation` is a hash option of `backup` (and `annotate`), repeatable `key=value`, "always appear\[s\] in the JSON output" of `info` as `annotation: {key: value}` \[verified: source 2.60.1 `build/config.yaml`, `doc/xml/reference.xml`, `src/command/info/info.c`\] |
| `pgbackrest --stanza=doku-pg archive-push %p` | PostgreSQL's `archive_command` | with `archive-async=y` segments go through `spool-path` \[verified: configuration.html\] |
| `pgbackrest --stanza=doku-pg --output=json info` | the repository: stanzas, backups, WAL range | `text` or `json` \[verified: command.html\] |
| `pgbackrest --recurse --output=text repo-ls archive/doku-pg/<archive id>` | read only: the WAL archive's objects (`pgbackrest-run metrics`, the missing-segment figure, #722) | at most one path, relative to the repository path; text output is one name per line, `.` omitted for a path; with `--recurse` the names carry the partial path (`<timeline+log id>/<segment>[.partial]-<sha1>.zst`, `<timeline>.history`, `<segment>.<offset>.backup`); `--output=json` is one object keyed by name, starting with `"."`, each <code>&#123;&#34;type&#34;&#58; &#34;file&#124;path&#124;link&#124;special&#34;&#44; &#34;size&#34;&#44; &#34;time&#34;&#125;</code>; `--filter` takes a regular expression, `--sort` an order \[verified: source 2.60.1 `src/command/repo/ls.c`\] |
| `pgbackrest --stanza=doku-pg restore` | restore into `pg1-path` | options below \[verified: command.html\] |

Restore options the drill uses \[verified: command.html\]:

- `--set=<label>`: the backup to restore (default the newest). Without it and with `--type=time`, pgBackRest takes the
  newest backup whose stop time is before the target, searching newest to oldest, and does not skip a backup flagged
  `error` \[verified: source 2.60.1 `src/command/restore/select.c.inc`\]: the drill always passes `--set`.
- `timestamp.start`/`.stop` are whole seconds (`time_t`) \[verified: source 2.60.1 `src/command/info/info.c`\].
- `--type=immediate`: recover only until the database is consistent (the end of that backup); `--type=time
  --target="<timestamp>"`: point in time.
- `--target-action=promote`: open the database when the target is reached (with `hot_standby=on` it controls the action).
- `--archive-mode=off`: write `archive_mode=off` into the restored cluster, "useful when the cluster must be promoted to
  do some work but is not intended to become the new primary … not a good idea to push WAL from the cluster into the
  repository".

`info --output=json` is a list of stanzas; each has `name`, `status.code` (0 ok, 1 missing stanza path, 2 no valid
backups, 3 missing stanza data, 4 mixed, 5 database mismatch, 6 backup missing, 99 other), `archive[]` (per database
history: `id` such as `18-1`, `database.id`, `min`/`max`, the oldest and newest WAL segment in the repository, null when
none), and `backup[]` with `label`, `type` (`full`/`diff`/`incr`), `timestamp.start`/`timestamp.stop` (epoch seconds),
`info.size` (database bytes), `info.repository.delta` (`info.repository.size` is absent when block incremental keeps a
size map), `archive.start`/`archive.stop` (the backup's first and last WAL segment), `database.id` (the `archive[]` entry it
belongs to), `annotation` (when given) and `error`, present when known: true when a file of the backup has a page checksum
error. \[verified: source 2.60.1 `src/command/info/info.c`, `src/info/infoBackup.c`; the first real output is still the
lead's to read\]

A backup that finds page checksum errors **completes and exits 0**: pgBackRest logs a warning ("backup command
encountered N checksum warning(s)") and flags the backup `error: true`; `expire` warns or fails when such a backup becomes
the oldest one kept. \[verified: source 2.60.1 `src/command/backup/backup.c`, `src/command/expire/expire.c`\]

## Usage example

```sh
sudo -u postgres pgbackrest --stanza=doku-pg --output=json info      # the repository, read only
sudo -u postgres pgbackrest --stanza=doku-pg --set=<label> --type=immediate --target-action=promote --archive-mode=off restore
```

## Settings used (`/etc/pgbackrest/pgbackrest.conf`)

| Option | Value | Why \[source\] |
|---|---|---|
| `repo1-type`, `repo1-s3-endpoint`, `-bucket`, `-region` | `s3`, `s3.doku-lab.net`, `doku-pg-backup`, `garage` | Garage behind the edge pair \[verified: configuration.html\] |
| `repo1-s3-uri-style` | `path` | "Connect to endpoint host and prepend bucket to URIs" (default `host` needs a wildcard name Garage does not have here) \[verified: configuration.html\] |
| `repo1-storage-host` | unset; `http://192.168.0.13:30188` only while the edge pair is rebuilt (`pgbackrest_s3_storage_host`) | "Connect to a host other than the storage … endpoint"; parsed as a URL whose scheme picks plain socket (`http://`) or TLS (default `https`), its port replacing the endpoint's, the endpoint name still used for the request \[verified: source 2.60.1 `src/storage/s3/helper.c`, `src/storage/s3/storage.c`, `doc/xml/reference.xml`; Garage's acceptance of it unverified\] |
| `repo1-s3-key`, `repo1-s3-key-secret` | in `conf.d/secrets.conf` | `config-include-path` defaults to `/etc/pgbackrest/conf.d` \[verified: configuration.html\] |
| `repo1-cipher-type`, `repo1-cipher-pass` | `aes-256-cbc`, passphrase from `/postgresql` | "encryption is always performed client-side even if the repository type (e.g. S3) supports encryption" \[verified: configuration.html\] |
| `repo1-retention-full-type`, `repo1-retention-full` | `count`, `2` | WAL older than the oldest kept full is expired with it (`repo1-retention-archive` defaults to the full retention) \[verified: configuration.html\] |
| `repo1-bundle`, `repo1-block` | `y` | block incremental needs bundling first \[verified: configuration.html\] |
| `backup-standby` | `n` | `y`/`prefer` need "both the primary and standby hosts be configured", i.e. pgBackRest's SSH or TLS protocol between members: a new network path, not built \[verified: configuration.html\] |
| `process-max`, `start-fast`, `compress-type`/`-level` | `1`, `n`, `zst`/`3` | load spread on the primary \[verified: configuration.html\] |
| `archive-async`, `spool-path`, `archive-push-queue-max` | `y`, `/var/spool/pgbackrest`, `4GiB` | past the limit pgBackRest "will notify PostgreSQL that the WAL was successfully archived, then DROP IT", with "a warning … to the PostgreSQL log"; "in asynchronous mode the entire queue will be dropped", the limit checked only at the start of each async run; "PITR will not be possible past that point. A new backup will be required". The async process writes an `.ok` status file carrying the warning `dropped WAL file '<segment>' because archive queue exceeded <size>`, which `archive-push` reads as success. The text is `strNewFmt("dropped WAL file '%s' because archive queue exceeded %s", …)` with the size from `strSizeFormat` (`4GB` for 4 GiB: one decimal, dropped when zero, powers of 1024), logged with `LOG_WARN` by the async process in `<log-path>/<stanza>-archive-push-async.log` and again by `archive_command`'s process (`archiveAsyncStatus` warns on an `.ok` file with content) in `<stanza>-archive-push.log` and on its stderr (the PostgreSQL log); a line reads `<YYYY-MM-DD HH:MM:SS.mmm> P00   WARN: <text>` (`src/common/log.c` logPre). The queue is measured as the number of `.ready` files in `pg_wal/archive_status` times the first one's size, dropped when greater than the limit (`archivePushDrop`). \[verified: source 2.60.1 `doc/xml/reference.xml`, `src/command/archive/push/push.c`, `src/command/archive/common.c`, `src/config/load.c` cfgLoadLogFileName\] |

## Garage v2.6.0 against what pgBackRest calls

pgBackRest's S3 driver lists with ListObjectsV2, writes with PutObject and multipart uploads, reads with GetObject and
HeadObject, removes with DeleteObject/DeleteObjects. \[inferred: the calls an S3 repository needs; pgBackRest's source
not read\] Garage implements every one of them (ListObjectsV2, PutObject, GetObject, HeadObject, DeleteObject,
DeleteObjects, CreateMultipartUpload, UploadPart, CompleteMultipartUpload, AbortMultipartUpload,
ListMultipartUploads). It has no bucket versioning and no object lock. \[verified: s3-compatibility.md v2.6.0\]

Garage's quota check (`check_quotas`, called by PutObject and CompleteMultipartUpload) refuses a write only when it
adds objects or bytes past the quota; deletions and writes that do not grow the bucket pass. `GetBucketInfo` reports the
bucket's `bytes` and `objects`; `/metrics` has no series per bucket. \[verified: Garage v2.6.0 source `src/api/s3/put.rs`,
`doc/api/garage-admin-v2.json`, the metrics registered under `src/`\]

Bucket quotas (`scripts/garage-buckets.py`): `POST /v2/UpdateBucket?id=<id>` with `{"quotas": {"maxSize", "maxObjects"}}`;
"new values of maxSize and maxObjects must both be specified, or set to null … An absent value will be considered the
same as a null"; `GetBucketInfo` returns `quotas`. \[verified: garage-admin-v2.json v2.6.0\]

## Patroni

- `archive_mode` is a postmaster setting: changed in Patroni's cluster-wide settings it marks every member "pending
  restart"; nothing restarts by itself. `archive_command` and `archive_timeout` take effect on reload. \[verified:
  PostgreSQL 18 documentation, server configuration "WAL / Archiving"; inferred: Patroni's pending-restart flag\]
- `patronictl -c /etc/patroni/config.yml restart <scope> <member> --pending --force` restarts one member: `--pending`
  keeps only members whose `pending_restart` is set, `--force` skips the confirmation; a restart cannot be scheduled
  while the cluster is paused. patronictl calls the member's REST API (`POST /restart`) with basic authentication from
  `ctl.authentication` or, failing that, `restapi.authentication` of the configuration file it is given. \[verified:
  Patroni 4.0.7 source, `patroni/ctl.py` restart, `patroni/request.py`; Debian 13 ships 4.0.7-3~deb13u1\]
- `GET /cluster` needs no authentication (only the unsafe methods call `check_access`). Its JSON: `members[]` with
  `name`, `role` (`leader`, `standby_leader`, `sync_standby`, `quorum_standby`, `replica`), `state` (for a non-leader its
  replication state, `streaming`, when known, else the member's state: `running`, `stopped`, `starting`, …), `api_url`,
  `host`, `port`, `timeline`, `pending_restart` (and `pending_restart_reason`) when set, `lag` (bytes, or `unknown`) for
  non-leaders; `pause: true` in maintenance mode; `scheduled_switchover` when one is scheduled. There is **no** `scope`
  field. \[verified: Patroni 4.0.7 source, `patroni/utils.py` `cluster_as_json`, `patroni/api.py`\]
- With `archive_mode=on` only the primary archives (a standby with `on`, not `always`, does not); after a failover the new
  primary archives with the same stanza. \[verified: PostgreSQL documentation, continuous archiving\]

### Controlled switchover (Patroni 4.0.7)

- `patronictl -c /etc/patroni/config.yml switchover <scope> --leader <leader> --candidate <standby> --force`: with
  `--force` every prompt is answered (leader and candidate from the options) and, without `--scheduled`, the switchover
  is immediate. patronictl POSTs `/switchover` to the leader's API, which answers after polling the DCS for up to
  `2 × max(10, loop_wait)` seconds: 200 'Successfully switched over to "<name>"' (or '… instead of …'), 412 when not
  possible, 503 when it failed or its status is unknown. Any status but 200/202 prints "Switchover failed, details:
  <status>, <reason>" and returns normally (exit 0); an exception falls back to writing the failover key into the DCS.
  \[verified: source 4.0.7 `patroni/ctl.py` `_do_failover_or_switchover`, `patroni/api.py` `do_POST_failover`,
  `poll_failover_result`\]
- The leader's API refuses (412) a candidate that is not a member, is tagged `nofailover`, is not running, lags past
  `maximum_lag_on_failover` or is on an older timeline (`failover_limitation`, `is_failover_possible`). With
  `synchronous_mode: quorum` (`is_quorum_commit_mode`) the "candidate name does not match with sync_standby" check is
  skipped, and the HA loop ignores the quorum requirement when a candidate is named ("when failover candidate is set,
  we can ignore quorum requirements"). \[verified: source 4.0.7 `patroni/api.py`, `patroni/ha.py`\]
- `/cluster` (`cluster_as_json`) carries `pending_restart`, `tags` and `timeline` only when the member's data has them,
  and `lag` only for members other than the leader ("unknown" without an LSN). \[verified: source 4.0.7
  `patroni/utils.py`\]
- `/cluster` is built from the members' keys, which each member rewrites with `touch_member` at the end of every HA
  cycle (`_run_cycle`'s `finally`), one cycle per `loop_wait` (10 s here; `patroni/__main__.py`
  `schedule_next_run`). A replica's `state` is its `replication_state` when it has one, else its PostgreSQL state:
  `replication_state` is "streaming" only once `pg_stat_wal_receiver` says so, "in archive recovery" when a
  `restore_command` is set (none here), otherwise absent. So a restarted standby reads "running" (or "starting") until
  the first cycle after its WAL receiver streams, and its `lag` (the leader's last published LSN minus the member's
  `xlog_location`) compares two keys up to a cycle old. The health endpoints (`/replica`, `/primary`) answer from the
  local PostgreSQL at once. A standby's `timeline` comes from the WAL receiver or a cached value and may be absent.
  \[verified: source 4.0.7 `patroni/ha.py` `touch_member`, `patroni/postgresql/__init__.py`
  `replication_state_from_parameters`, `patroni/api.py`\]

## Alloy's textfile collector (the metrics' path)

`prometheus.exporter.unix` in Alloy **1.22.0** (`alloy_agent_version` 1.22.0-1): the collector named `textfile` in
`set_collectors` and a block `textfile { directory = "<dir>" }`, its only attribute `directory` (string), reading the
`*.prom` files of that directory in the text exposition format. \[verified: Alloy v1.22.0 source
`internal/component/prometheus/exporter/unix/config.go` (`TextfileConfig`, `alloy:"textfile,block,optional"`,
`Directory alloy:"directory,attr,optional"`) and `docs/sources/reference/components/prometheus/prometheus.exporter.unix.md`\]
The first live rollout still goes to one member first (the guide's step 6).

## Log rotation (package)

The apt.postgresql.org package `pgbackrest_2.60.1-1.pgdg13+1_amd64.deb` (SHA-256 `0d4c7a59…c6b04e`, read with
`dpkg-deb -x`) ships `/etc/logrotate.d/pgbackrest` as a conffile: `/var/log/pgbackrest/*.log { weekly; rotate 10;
delaycompress; compress; notifempty; missingok; su root root; copytruncate }`. The log keeps its inode; the previous
week is `<log>.1` (plain), older ones `.2.gz` onward. Its postinst creates `/var/log/pgbackrest`. \[verified: package
contents, 2026-12-05\]

## Known limitations

- Garage has no object lock: the members' key can delete (pgBackRest expires its own backups). A compromised member can
  remove the repository; PBS's image of the members and a later second copy are the defences.
- `repo1-cipher-pass` cannot be changed for an existing repository: a new passphrase means a new repository (stanza in
  a new path) and a new full backup. \[inferred: the passphrase encrypts the repository's info files\]
- A restore needs the pgBackRest version that wrote the repository or a newer one. \[inferred\]
- With `archive_mode=on` a promoted standby does not archive WAL it received by streaming, only what it writes after
  promotion: an unplanned failover can leave the old primary's last unarchived segments out of the repository.
  \[verified: PostgreSQL 18 documentation, warm-standby.html section 26.2.9\]
- `archive_mode=always` is refused unless `archive-mode-check=n`; the option's text says it is "critical to ensure that
  only one archiver is writing to the repository". \[verified: pgBackRest 2.60.1 `doc/xml/reference.xml`,
  `archive-mode-check`\]
- Options marked `secure` (`repo-cipher-pass`, `repo-s3-key`, `repo-s3-key-secret` and `repo-s3-token` by inheritance)
  are written as `--option=<redacted>` in the command-begin log line. \[verified: pgBackRest 2.60.1
  `src/command/command.c` cmdOption, `build/config.yaml`\] Whether an error message can carry a value is not shown there.
  \[unverified\]
- `verify` "determines if the backups and archives in a repository are valid", optionally for one `--set`.
  \[verified: pgBackRest 2.60.1 `doc/xml/reference.xml`, command `verify`\] Not scheduled here (design notes).

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-05 | package indexes of apt.postgresql.org trixie-pgdg and Debian trixie read | 2.60.1-1.pgdg13+1 and 2.55.1-1 |
| 2026-12-05 | configuration.html, command.html, Garage s3-compatibility.md and admin OpenAPI at v2.6.0 read | options and endpoints as above |
| — | first live run (lead's checklist) | not verified: `stanza-create` and `check` output, the `info` JSON fields |
