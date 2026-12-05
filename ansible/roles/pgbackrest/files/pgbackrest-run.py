#!/usr/bin/python3
"""Scheduled pgBackRest runs on a member of doku-pg (TASK-070; installed by the role pgbackrest).

    pgbackrest-run backup auto|full|diff   on the primary only: a marker row, then the backup; a no-op elsewhere
    pgbackrest-run metrics                 the repository's state as node_exporter text, for Alloy's textfile collector
    pgbackrest-run drill-expect [TARGET]   read only: the backup the restore drill restores and the marker it must find
    pgbackrest-run expire 1|2              on the primary only: expire, keeping that many full backups (a full quota)

Runs as postgres (local socket, peer authentication). Every outcome is one line on stdout, which systemd puts in the
journal that Alloy ships to Loki: "pgbackrest-run: backup FAILED …" is what the alert PostgreSQLBackupFailed matches.
Settings come from /etc/default/pgbackrest-run (PATRONI_API, STANZA, FULL_WEEKDAY, METRICS_DIRECTORY).
"""
import datetime
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

MARKER_DATABASE = "backup_marker"
MARKER_TABLE = ("CREATE TABLE IF NOT EXISTS marker (id bigserial PRIMARY KEY, taken_at timestamptz NOT NULL DEFAULT now(), "
                "nonce text NOT NULL)")
TYPES = ("full", "diff", "incr")


class Failure(Exception):
    pass


def settings(env=os.environ):
    return {"patroni_api": env.get("PATRONI_API", "http://127.0.0.1:8008"), "stanza": env.get("STANZA", "doku-pg"),
            "full_weekday": int(env.get("FULL_WEEKDAY", "7")),
            "metrics_directory": env.get("METRICS_DIRECTORY", "/var/lib/pgbackrest-metrics"),
            "lock_file": env.get("LOCK_FILE", "/var/spool/pgbackrest/pgbackrest-run.lock")}

RECENT = 12 * 3600  # an automatic run skips a backup of a kind that finished less than this ago


def run(argv, check=True):
    result = subprocess.run(argv, capture_output=True, text=True)
    if check and result.returncode != 0:
        raise Failure(f"{argv[0]} {' '.join(argv[1:3])}: exit {result.returncode}: {result.stderr.strip()[-400:]}")
    return result


def psql(sql, database="postgres", runner=run):
    return runner(["psql", "-X", "-At", "-v", "ON_ERROR_STOP=1", "-d", database, "-c", sql]).stdout.strip()


def psql_read(sql, database="postgres", runner=run):
    """A query in a read-only session: two commands of one psql, the first makes every transaction read only."""
    return runner(["psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-d", database,
                   "-c", "SET default_transaction_read_only = on", "-c", sql]).stdout.strip()


def is_primary(api, opener=urllib.request.urlopen):
    """Patroni answers 200 on /primary on the leader only; anything else (503, no answer) is not the leader."""
    try:
        with opener(f"{api}/primary", timeout=10) as response:
            return response.status == 200
    except urllib.error.HTTPError:
        return False
    except (urllib.error.URLError, OSError) as error:
        raise Failure(f"Patroni's API at {api} did not answer: {error}") from None


def backup_type(requested, today, full_weekday):
    if requested in ("full", "diff"):
        return requested
    if requested != "auto":
        raise Failure(f"unknown backup type {requested!r} (auto, full or diff)")
    # pgBackRest itself turns a differential into a full when the repository holds none.
    return "full" if today.isoweekday() == full_weekday else "diff"


def write_marker(runner=run):
    """One row in the database backup_marker, which no application can open; the restore drill finds it again."""
    if psql(f"SELECT 1 FROM pg_database WHERE datname = '{MARKER_DATABASE}'", runner=runner) != "1":
        psql(f"CREATE DATABASE {MARKER_DATABASE}", runner=runner)
        psql(f"REVOKE ALL ON DATABASE {MARKER_DATABASE} FROM PUBLIC", runner=runner)
    psql(MARKER_TABLE, MARKER_DATABASE, runner=runner)
    nonce = os.urandom(16).hex()
    marker = psql(f"INSERT INTO marker (nonce) VALUES ('{nonce}') RETURNING id", MARKER_DATABASE, runner=runner)
    return int(marker.splitlines()[0]), nonce


def backup(requested, config, runner=run, opener=urllib.request.urlopen, today=None, now=None):
    if not is_primary(config["patroni_api"], opener):
        print("pgbackrest-run: not the primary; the primary takes the backup")
        return 0
    # One run at a time on this member: the timer's and a manual one would collide on pgBackRest's own lock, fail the
    # second (a FAILED line, an alert) and leave a marker row for a backup that never ran.
    with open(config["lock_file"], "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("pgbackrest-run: another backup run of this member holds the lock; this one does nothing")
            return 0
        return locked_backup(requested, config, runner, today, now)


def locked_backup(requested, config, runner, today, now):
    kind = backup_type(requested, today or datetime.date.today(), config["full_weekday"])
    if psql("SHOW archive_mode", runner=runner) != "on":
        raise Failure("archive_mode is not on: a backup without archived WAL cannot be restored "
                      "(postgresql_wal_archive and a restart, docs/guides/postgresql-backups.md)")
    if requested == "auto":
        # Persistent=true: a member that becomes primary later in the day catches up the morning's run the old primary
        # already took. The timer's run skips a backup of the same kind that finished less than twelve hours ago.
        info, _ = read_info(config, runner)
        current = now if now is not None else time.time()
        recent = [b for stanza in info or [] for b in stanza.get("backup") or []
                  if b.get("type") == kind and not b.get("error") and current - int(b["timestamp"]["stop"]) < RECENT]
        if recent:
            print(f"pgbackrest-run: a {kind} backup finished {(current - int(recent[-1]['timestamp']['stop'])) / 3600:.1f} h ago "
                  f"({recent[-1]['label']}); this automatic run does nothing")
            return 0
    marker, _ = write_marker(runner)
    started = time.monotonic()
    # The marker's id travels with the backup (pgbackrest info shows it): the drill finds the row by id, not by time.
    result = runner(["pgbackrest", f"--stanza={config['stanza']}", f"--type={kind}", f"--annotation=marker={marker}", "backup"],
                    check=False)
    if result.returncode != 0:
        raise Failure(f"pgbackrest backup --type={kind} exited {result.returncode}: {result.stderr.strip()[-400:]}")
    # pgBackRest completes a backup that found invalid page checksums and exits 0, flagging it error: true. That is
    # damaged data on the primary, not a successful backup.
    info, _ = read_info(config, runner)
    backups = [b for stanza in info or [] for b in stanza.get("backup") or []]
    newest = max(backups, key=lambda b: int(b["timestamp"]["stop"])) if backups else None
    if newest is not None and newest.get("error"):
        raise Failure(f"backup {newest['label']} completed with invalid page checksums in the database "
                      "(pgbackrest info --set=<label> lists the files): the data on the primary is damaged")
    print(f"pgbackrest-run: backup succeeded (type {kind}, marker {marker}, {time.monotonic() - started:.0f} s)")
    return 0


def expire(keep, config, runner=run, opener=urllib.request.urlopen):
    """A manual expire on the primary, keeping `keep` full backups (and what depends on them), for a bucket whose quota
    is full: pgBackRest's own expire runs only after a successful backup, which a full quota prevents. Deletes backups:
    only through make postgresql-backup-expire with its approval."""
    if keep not in ("1", "2"):
        raise Failure(f"keep {keep!r}: 1 or 2 full backups")
    if not is_primary(config["patroni_api"], opener):
        print("pgbackrest-run: not the primary; the primary expires")
        return 0
    result = runner(["pgbackrest", f"--stanza={config['stanza']}", f"--repo1-retention-full={keep}", "expire"], check=False)
    if result.returncode != 0:
        raise Failure(f"pgbackrest expire exited {result.returncode}: {result.stderr.strip()[-400:]}")
    print(f"pgbackrest-run: expire done, {keep} full backup(s) kept")
    return 0


def read_info(config, runner=run):
    result = runner(["pgbackrest", f"--stanza={config['stanza']}", "--output=json", "info"], check=False)
    try:
        return (json.loads(result.stdout) if result.returncode == 0 else None), result
    except ValueError:
        return None, result


TARGET = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}[+-]\d{2}")


def parse_target(text):
    """The drill's point in time as make postgresql-restore-drill accepts it: 2026-12-06 10:00:00+00."""
    if not TARGET.fullmatch(text):
        raise Failure(f"target {text!r} is not a time like 2026-12-06 10:00:00+00")
    return datetime.datetime.strptime(text + "00", "%Y-%m-%d %H:%M:%S%z")


ARCHIVE_MARGIN = 120  # seconds between a segment's last write and its arrival in the repository, generously


def require_archived(info, target, runner=run):
    """Refuse a point-in-time target the repository cannot reach yet, before anything is restored. WAL written at the
    target sits in a segment that closes at the latest archive_timeout after it opened (while anything is written), and
    reaches the repository moments later: until then recovery would end before the target with a FATAL error. Read on
    the primary in a read-only session; the drill never forces a WAL switch."""
    row = psql_read("SELECT coalesce(extract(epoch FROM last_archived_time)::bigint, 0), coalesce(last_archived_wal, ''), "
                    "(SELECT setting FROM pg_settings WHERE name = 'archive_timeout'), "
                    "(SELECT setting FROM pg_settings WHERE name = 'wal_segment_size') FROM pg_stat_archiver", runner=runner)
    archived, last_wal, timeout, segment_size = row.split("|")
    archived, timeout = int(archived), int(timeout)
    wait = datetime.datetime.fromtimestamp(target.timestamp() + timeout + ARCHIVE_MARGIN, datetime.timezone.utc)
    behind = segments_behind(info, {"last_wal": last_wal, "segment_size": int(segment_size)})
    if behind:
        raise Failure(f"the repository lacks {behind} WAL segment(s) the primary counts as archived (dropped WAL): no "
                      "point in time after the gap can be reached; take a backup and drill without a target")
    if target.timestamp() > archived - ARCHIVE_MARGIN:
        raise Failure("the segment holding the target is not archived yet: wait until "
                      f"{wait:%Y-%m-%d %H:%M} UTC, then run the drill again")


def drill_expect(config, target_text="", runner=run):
    """What the restore drill must find, read on the primary without writing anything.

    The backup: the newest one without errors; with a target, the newest that ended before it (the set pgBackRest
    itself would choose, except that it does not skip a backup with errors; the drill passes it with --set). The marker:
    the row whose id the backup carries as its annotation; for a backup without one, the newest row written before the
    second after the backup's start (pgBackRest's start time has whole seconds, the row is written milliseconds before);
    with a target, the newest row written up to the target."""
    info, result = read_info(config, runner)
    if not info:
        raise Failure(f"pgbackrest info failed (exit {result.returncode}): {result.stderr.strip()[-300:]}")
    good = [b for b in info[0].get("backup") or [] if not b.get("error")]
    target = parse_target(target_text) if target_text else None
    if target is not None:
        good = [b for b in good if int(b["timestamp"]["stop"]) < target.timestamp()]
    if not good:
        raise Failure("the repository holds no backup without errors" + (f" that ended before {target_text}" if target else "")
                      + ": take one first (make postgresql-backup-now)")
    chosen = max(good, key=lambda b: int(b["timestamp"]["stop"]))
    if target is not None:
        require_archived(info, target, runner)
    annotated = str((chosen.get("annotation") or {}).get("marker", ""))
    if target is not None:
        where, source = f"taken_at <= to_timestamp({int(target.timestamp())})", "target"
    elif annotated.isdigit():
        where, source = f"id = {int(annotated)}", "annotation"
    else:
        where, source = f"taken_at < to_timestamp({int(chosen['timestamp']['start']) + 1})", "start time"
    marker = psql_read(f"SELECT id || ':' || nonce FROM marker WHERE {where} ORDER BY id DESC LIMIT 1", MARKER_DATABASE,
                       runner=runner)
    if not re.fullmatch(r"\d+:[0-9a-f]+", marker):
        raise Failure(f"no marker row for backup {chosen['label']} (by {source}): it was not taken by pgbackrest-run")
    return {"label": chosen["label"], "type": chosen["type"], "stop": int(chosen["timestamp"]["stop"]),
            "database_bytes": int((chosen.get("info") or {}).get("size", 0)), "marker": marker, "marker_source": source,
            "target": target_text}


def render_metrics(info, archiver, now, gap=None):
    """node_exporter text from `pgbackrest info --output=json` (a list of stanzas) and pg_stat_archiver."""
    lines = []

    def metric(name, kind, help_text, samples):
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} {kind}")
        for labels, value in samples:
            label_text = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
            lines.append(f"{name}{{{label_text}}} {value}" if label_text else f"{name} {value}")

    metric("pgbackrest_metrics_timestamp_seconds", "gauge", "When this file was written.", [({}, int(now))])
    metric("pgbackrest_info_success", "gauge", "1 if pgbackrest info read the repository.", [({}, 1 if info is not None else 0)])
    for stanza in info or []:
        labels = {"stanza": stanza.get("name", "")}
        metric("pgbackrest_stanza_status_code", "gauge", "pgBackRest's stanza status code (0 is ok).",
               [(labels, int((stanza.get("status") or {}).get("code", 99)))])
        good = [b for b in stanza.get("backup") or [] if not b.get("error")]
        metric("pgbackrest_backup_count", "gauge", "Backups in the repository.", [(labels, len(good))])
        damaged = [b for b in stanza.get("backup") or [] if b.get("error")]
        metric("pgbackrest_backup_error_count", "gauge",
               "Backups in the repository that found invalid page checksums (not counted above).", [(labels, len(damaged))])
        last = {}
        for item in good:
            if item.get("type") in TYPES:
                stop = int(item["timestamp"]["stop"])
                if stop >= last.get(item["type"], {}).get("stop", -1):
                    last[item["type"]] = {"stop": stop, "info": item.get("info") or {}}
        metric("pgbackrest_backup_last_completed_timestamp_seconds", "gauge", "End of the newest backup of each type.",
               [({**labels, "type": kind}, value["stop"]) for kind, value in sorted(last.items())])
        metric("pgbackrest_backup_last_database_bytes", "gauge", "Size of the database in the newest backup of each type.",
               [({**labels, "type": kind}, int(value["info"].get("size", 0))) for kind, value in sorted(last.items())])
        metric("pgbackrest_backup_last_repository_bytes", "gauge", "Bytes the newest backup of each type added to the repository.",
               [({**labels, "type": kind}, int((value["info"].get("repository") or {}).get("delta", 0)))
                for kind, value in sorted(last.items())])
    if archiver is not None:
        metric("pgbackrest_archive_last_archived_timestamp_seconds", "gauge", "Last WAL segment archived (primary only).",
               [({}, archiver["archived"] or 0)])
        metric("pgbackrest_archive_last_failed_timestamp_seconds", "gauge", "Last failed WAL archive attempt (primary only).",
               [({}, archiver["failed"] or 0)])
        metric("pgbackrest_archive_failed_count", "counter", "Failed WAL archive attempts since the statistics reset.",
               [({}, archiver["failed_count"])])
        behind = segments_behind(info, archiver)
        if behind is not None:
            metric("pgbackrest_archive_repository_behind_segments", "gauge",
                   "Segments PostgreSQL counts as archived that the repository does not hold (dropped WAL; primary only).",
                   [({}, behind)])
    if gap is not None:
        metric("pgbackrest_archive_gap_timestamp_seconds", "gauge",
               "When dropped WAL was detected; written until a backup started after it completes (primary only).",
               [({}, int(gap["detected"]))])
    return "\n".join(lines) + "\n"


SEGMENT = re.compile(r"[0-9A-F]{24}")


def segment_number(name, segment_size):
    """A WAL segment's position, without its timeline: log id times segments per log id, plus the segment."""
    if not name or not SEGMENT.fullmatch(name) or not segment_size:
        return None
    return int(name[8:16], 16) * (0x100000000 // segment_size) + int(name[16:24], 16)


def repository_newest_segment(info):
    """The newest WAL segment in the repository for the current database (the archive entry of the highest id)."""
    archives = [a for stanza in info or [] for a in stanza.get("archive") or [] if a.get("max")]
    if not archives:
        return None
    return max(archives, key=lambda a: ((a.get("database") or {}).get("id", 0), a["max"]))["max"]


def segments_behind(info, archiver):
    """How far the repository's newest segment lags behind the one PostgreSQL last counted as archived. pg_stat_archiver
    is read before pgbackrest info, and archive-push reports success only once the segment is in the repository, so
    a positive value means pgBackRest reported segments as archived without pushing them: archive-push-queue-max was
    exceeded and the queue dropped. None when either side is unknown."""
    if info is None or archiver is None:
        return None
    pushed = segment_number(archiver.get("last_wal"), archiver.get("segment_size"))
    held = segment_number(repository_newest_segment(info), archiver.get("segment_size"))
    if pushed is None or held is None:
        return None
    return max(pushed - held, 0)


def update_gap(path, info, archiver, now):
    """The gap stays known after the queue drains and the repository catches up again: point-in-time recovery across
    it is impossible until a backup that started after it completes. Kept in a small file next to the metrics."""
    gap = None
    try:
        with open(path) as handle:
            gap = json.load(handle)
    except (OSError, ValueError):
        gap = None
    behind = segments_behind(info, archiver)
    if behind and gap is None:
        gap = {"detected": int(now), "segment": archiver.get("last_wal")}
    if gap is not None and info is not None:
        backups = [b for stanza in info for b in stanza.get("backup") or [] if not b.get("error")]
        if not behind and any(int(b["timestamp"]["start"]) > gap["detected"] for b in backups):
            gap = None
    if gap is None:
        if os.path.exists(path):
            os.remove(path)
    else:
        with open(path, "w") as handle:
            json.dump(gap, handle)
    return gap


def read_archiver(runner=run):
    """pg_stat_archiver on the primary; None on a standby (it archives nothing)."""
    if psql("SELECT pg_is_in_recovery()", runner=runner) != "f":
        return None
    # Archiver series only while archiving is really in effect: archive_mode on (it changes only with a restart) and an
    # archive_command that archives. Before the restart, in "retiring" (/bin/true) and after a rollback to "off" there
    # is nothing to be stale about.
    if psql("SHOW archive_mode", runner=runner) != "on" or psql("SHOW archive_command", runner=runner).strip() in (
            "", "/bin/true", "(disabled)"):
        return None
    row = psql("SELECT coalesce(extract(epoch FROM last_archived_time)::bigint, 0), "
               "coalesce(extract(epoch FROM last_failed_time)::bigint, 0), failed_count, coalesce(last_archived_wal, ''), "
               "(SELECT setting FROM pg_settings WHERE name = 'wal_segment_size') FROM pg_stat_archiver", runner=runner)
    archived, failed, count, last_wal, segment_size = row.split("|")
    return {"archived": int(archived), "failed": int(failed), "failed_count": int(count), "last_wal": last_wal,
            "segment_size": int(segment_size)}


def metrics(config, runner=run, now=None):
    # PostgreSQL's view first, the repository second: a segment PostgreSQL counts as archived is then in the
    # repository unless pgBackRest dropped it (segments_behind).
    try:
        archiver = read_archiver(runner)
    except Failure:
        archiver = None
    info, result = read_info(config, runner)
    now = now if now is not None else time.time()
    directory = config["metrics_directory"]
    gap = update_gap(os.path.join(directory, "wal-gap.json"), info, archiver, now) if archiver is not None else None
    text = render_metrics(info, archiver, now, gap)
    with tempfile.NamedTemporaryFile("w", dir=directory, prefix=".pgbackrest-", suffix=".tmp", delete=False) as handle:
        handle.write(text)
    os.chmod(handle.name, 0o644)
    os.replace(handle.name, os.path.join(directory, "pgbackrest.prom"))
    if info is None:
        print(f"pgbackrest-run: metrics written; pgbackrest info FAILED (exit {result.returncode}): {result.stderr.strip()[-300:]}")
        return 1
    return 0


def main(argv):
    config = settings()
    if len(argv) == 2 and argv[0] == "backup":
        try:
            code = backup(argv[1], config, runner=run)
        except Failure as error:
            print(f"pgbackrest-run: backup FAILED: {error}", flush=True)
            code = 1
        except Exception as error:  # an unexpected error still produces the line the alert matches
            print(f"pgbackrest-run: backup FAILED: {type(error).__name__}: {error}", flush=True)
            code = 1
        metrics(config, runner=run)
        return code
    if argv == ["metrics"]:
        return metrics(config, runner=run)
    if len(argv) == 2 and argv[0] == "expire":
        try:
            return expire(argv[1], config, runner=run)
        except Failure as error:
            print(f"pgbackrest-run: expire FAILED: {error}", flush=True)
            return 1
    if argv[:1] == ["drill-expect"] and len(argv) <= 2:
        try:
            print(json.dumps(drill_expect(config, argv[1] if len(argv) == 2 else "", runner=run)))
        except Failure as error:
            print(f"pgbackrest-run: drill-expect FAILED: {error}", file=sys.stderr)
            return 1
        return 0
    print(__doc__.strip().splitlines()[2], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
