#!/usr/bin/python3
"""Scheduled pgBackRest runs on a member of doku-pg (TASK-070; installed by the role pgbackrest).

    pgbackrest-run backup auto|full|diff   on the primary only: a marker row, then the backup; a no-op elsewhere
    pgbackrest-run metrics                 the repository's state as node_exporter text, for Alloy's textfile collector;
                                           on the primary also the WAL archive's listing (pgbackrest repo-ls, read only)
    pgbackrest-run drill-expect [TARGET]   read only: the backup the restore drill restores and the marker it must find
    pgbackrest-run drill-choose [TARGET]   read only, the repository alone (no primary): the backup to restore and the
                                           lowest marker id the restored copy must hold (#720: the restored Garage)
    pgbackrest-run expire 1|2              on the primary only: expire, keeping that many full backups (a full quota)

Runs as postgres (local socket, peer authentication). Every outcome is one line on stdout, which systemd puts in the
journal that Alloy ships to Loki: "pgbackrest-run: backup FAILED …" is what the alert PostgreSQLBackupFailed matches.
Settings come from /etc/default/pgbackrest-run (PATRONI_API, STANZA, FULL_WEEKDAY, METRICS_DIRECTORY, LOG_DIRECTORY,
ARCHIVE_PUSH_QUEUE_MAX).
"""
import datetime
import fcntl
import hashlib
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


class LockBusy(Exception):
    """An explicit backup that waited LOCK_WAIT_SECONDS for another run of this member and did not start."""


LOCK_BUSY_EXIT = 75  # EX_TEMPFAIL (sysexits.h): try again later; the backup alert ignores it


class Undecided(Exception):
    """This member could not tell whether it is the primary: its Patroni's API did not answer for PATRONI_WAIT_SECONDS.
    Not a failed backup: the primary's own run decides for itself. Same exit code as LockBusy (try again later)."""


def settings(env=os.environ):
    return {"patroni_api": env.get("PATRONI_API", "http://127.0.0.1:8008"), "stanza": env.get("STANZA", "doku-pg"),
            "full_weekday": int(env.get("FULL_WEEKDAY", "7")),
            "metrics_directory": env.get("METRICS_DIRECTORY", "/var/lib/pgbackrest-metrics"),
            "lock_file": env.get("LOCK_FILE", "/var/spool/pgbackrest/pgbackrest-run.lock"),
            "lock_wait": int(env.get("LOCK_WAIT_SECONDS", "1800")),
            # How long a run waits for its own Patroni's API: the timer's catch-up at boot (Persistent=true) starts
            # after patroni.service has started, not after its API listens.
            "patroni_wait": int(env.get("PATRONI_WAIT_SECONDS", "180")),
            "log_directory": env.get("LOG_DIRECTORY", "/var/log/pgbackrest"),
            "queue_max": size_bytes(env.get("ARCHIVE_PUSH_QUEUE_MAX", "4GiB")),
            # 1 while postgresql_wal_archive is "pgbackrest": some member must then report the archiver.
            "archiving_expected": int(env.get("ARCHIVING_EXPECTED", "0"))}


def size_bytes(text):
    """A pgBackRest size ("4GiB", "4GB", "512MB"): its units are powers of 1024 either way."""
    match = re.fullmatch(r"\s*(\d+)\s*([KMGT]?)(?:i?B)?\s*", text, re.I)
    if not match:
        raise Failure(f"size {text!r}: a number and B, KB, MB, GB or TB")
    return int(match.group(1)) * 1024 ** "_KMGT".index(match.group(2).upper() or "_")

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
    """Patroni answers 200 on /primary on the leader only, 503 (any HTTP error) elsewhere: True or False. None when the
    API does not answer at all (not started yet, Patroni stopped): this member cannot tell."""
    try:
        with opener(f"{api}/primary", timeout=10) as response:
            return response.status == 200
    except urllib.error.HTTPError:
        return False
    except (urllib.error.URLError, OSError):
        return None


def decide_primary(config, opener, sleep, clock):
    """Whether this member is the primary, asking its Patroni every 10 s for up to PATRONI_WAIT_SECONDS while the API
    does not answer; then Undecided."""
    deadline = clock() + config["patroni_wait"]
    while True:
        answer = is_primary(config["patroni_api"], opener)
        if answer is not None:
            return answer
        if clock() >= deadline:
            raise Undecided(f"Patroni's API at {config['patroni_api']} did not answer for {config['patroni_wait']} s: this "
                            "member cannot tell whether it is the primary; the primary's own run backs up")
        sleep(min(10, max(deadline - clock(), 0.01)))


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


def backup(requested, config, runner=run, opener=urllib.request.urlopen, today=None, now=None, sleep=time.sleep,
           clock=time.monotonic):
    if not decide_primary(config, opener, sleep, clock):
        print("pgbackrest-run: not the primary; the primary takes the backup", flush=True)
        return 0
    # One run at a time on this member: the timer's and a manual one would collide on pgBackRest's own lock, fail the
    # second (a FAILED line, an alert) and leave a marker row for a backup that never ran. The timer's run skips
    # quietly; an explicit full or diff (make postgresql-backup-now) waits up to LOCK_WAIT_SECONDS (30 minutes: the
    # holder may run for hours, up to the unit's TimeoutStartSec=6h, and an operator at the keyboard wants an answer),
    # then ends as LockBusy: its own line and exit code, not a failed backup, so that the make target does not look
    # successful and no backup alert fires.
    with open(config["lock_file"], "a") as lock:
        deadline = clock() + (config["lock_wait"] if requested != "auto" else 0)
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if requested == "auto":
                    print("pgbackrest-run: another backup run of this member holds the lock; this one does nothing", flush=True)
                    return 0
                if clock() >= deadline:
                    raise LockBusy(f"another backup run of this member held the lock for {config['lock_wait']} s; "
                                   f"no {requested} backup was started; run it again once that one ended") from None
                sleep(min(30, max(deadline - clock(), 0.01)))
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
                  f"({recent[-1]['label']}); this automatic run does nothing", flush=True)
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
    print(f"pgbackrest-run: backup succeeded (type {kind}, marker {marker}, {time.monotonic() - started:.0f} s)", flush=True)
    return 0


def expire(keep, config, runner=run, opener=urllib.request.urlopen, sleep=time.sleep, clock=time.monotonic):
    """A manual expire on the primary, keeping `keep` full backups (and what depends on them), for a bucket whose quota
    is full: pgBackRest's own expire runs only after a successful backup, which a full quota prevents. Deletes backups:
    only through make postgresql-backup-expire with its approval."""
    if keep not in ("1", "2"):
        raise Failure(f"keep {keep!r}: 1 or 2 full backups")
    if not decide_primary(config, opener, sleep, clock):
        print("pgbackrest-run: not the primary; the primary expires", flush=True)
        return 0
    result = runner(["pgbackrest", f"--stanza={config['stanza']}", f"--repo1-retention-full={keep}", "expire"], check=False)
    if result.returncode != 0:
        raise Failure(f"pgbackrest expire exited {result.returncode}: {result.stderr.strip()[-400:]}")
    print(f"pgbackrest-run: expire done, {keep} full backup(s) kept", flush=True)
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


def choose_backup(info, target_text):
    """(the backup the drill restores, the target or None): the newest without errors, with a target the newest that
    ended before it."""
    good = [b for b in info[0].get("backup") or [] if not b.get("error")]
    target = parse_target(target_text) if target_text else None
    if target is not None:
        good = [b for b in good if int(b["timestamp"]["stop"]) < target.timestamp()]
    if not good:
        raise Failure("the repository holds no backup without errors" + (f" that ended before {target_text}" if target else "")
                      + ": take one first (make postgresql-backup-now)")
    return max(good, key=lambda b: int(b["timestamp"]["stop"])), target


def drill_choose(config, target_text="", runner=run):
    """What the restore drill must find when the repository is all there is (#720: the restored Garage, as after the
    loss of fast-pool): no primary, no marker read. The backup is drill_expect's choice. The marker: the restored copy
    must hold at least the row whose id the backup carries as its annotation (written just before the backup began);
    0 for a backup without one (any marker row then). Whether the archived WAL reaches the target is shown by the
    recovery itself: PostgreSQL stops with a FATAL error when recovery ends before its target."""
    info, result = read_info(config, runner)
    if not info:
        raise Failure(f"pgbackrest info failed (exit {result.returncode}): {result.stderr.strip()[-300:]}")
    chosen, _ = choose_backup(info, target_text)
    annotated = str((chosen.get("annotation") or {}).get("marker", ""))
    return {"label": chosen["label"], "type": chosen["type"], "stop": int(chosen["timestamp"]["stop"]),
            "database_bytes": int((chosen.get("info") or {}).get("size", 0)), "marker": "",
            "marker_min_id": int(annotated) if annotated.isdigit() else 0,
            "marker_source": "the restored repository's annotation" if annotated.isdigit() else "any row (no annotation)",
            "target": target_text}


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
    chosen, target = choose_backup(info, target_text)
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


def render_metrics(info, archiver, now, gap=None, expected=None, missing=None):
    """node_exporter text from `pgbackrest info --output=json` (a list of stanzas) and pg_stat_archiver; `missing`: what
    list_archive returned ({"timelines": …}, {"failed": True}, or None when nothing was listed: a standby, no backup
    with a start segment yet, the repository unreadable)."""
    lines = []

    def metric(name, kind, help_text, samples):
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} {kind}")
        for labels, value in samples:
            label_text = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
            lines.append(f"{name}{{{label_text}}} {value}" if label_text else f"{name} {value}")

    metric("pgbackrest_metrics_timestamp_seconds", "gauge", "When this file was written.", [({}, int(now))])
    metric("pgbackrest_info_success", "gauge", "1 if pgbackrest info read the repository.", [({}, 1 if info is not None else 0)])
    if expected is not None:
        metric("pgbackrest_wal_archiving_expected", "gauge",
               "1 while WAL archiving is configured (postgresql_wal_archive pgbackrest): the primary must report its archiver.",
               [({}, int(expected))])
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
    if archiver is not None and archiver.get("ready_bytes") is not None:
        metric("pgbackrest_archive_ready_bytes", "gauge",
               "WAL waiting to be archived (.ready files times the segment size; pgBackRest drops past the limit below).",
               [({}, archiver["ready_bytes"])])
        metric("pgbackrest_archive_ready_segments", "gauge", "WAL segments waiting to be archived (.ready files).",
               [({}, archiver["ready_bytes"] // archiver["segment_size"])])
        metric("pgbackrest_archive_push_queue_max_bytes", "gauge", "pgBackRest's archive-push-queue-max.",
               [({}, archiver["queue_max"])])
    if missing is not None:
        metric("pgbackrest_archive_listing_success", "gauge",
               "1 if the repository's WAL archive was listed (pgbackrest repo-ls; primary only).", [({}, 0 if missing.get("failed") else 1)])
        metric("pgbackrest_archive_missing_segments", "gauge",
               "WAL segments missing from the repository on each timeline, from the oldest backup's start to the newest segment held.",
               [({"timeline": timeline}, count) for timeline, count in sorted((missing.get("timelines") or {}).items())])
    if gap is not None:
        metric("pgbackrest_archive_gap_timestamp_seconds", "gauge",
               "When dropped WAL was first detected on this member; written until a backup started after the last drop completes.",
               [({}, int(gap["detected"]))])
        metric("pgbackrest_archive_dropped_segments", "gauge", "Segments pgBackRest's log reported dropped in this gap.",
               [({}, int(gap.get("dropped", 0)))])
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


# A segment in the repository's archive as `pgbackrest repo-ls --recurse` lists it below archive/<stanza>/<archive id>:
# <timeline and log id>/<segment>[.partial]-<SHA-1>[.<compression>]. A .partial is the old timeline's last segment,
# archived by the member promoted at a switch: it bounds the timeline, it is no segment of it. Backup labels
# (<segment>.<offset>.backup) and history files (<timeline>.history) are neither.
LISTED_SEGMENT = re.compile(r"[0-9A-F]{16}/([0-9A-F]{24})(\.partial)?-[0-9a-f]{40}(\.[a-z0-9]+)?")


def oldest_backup_start(info):
    """The current archive's id (archive/<stanza>/<id>) and the WAL segment the oldest good backup of its database
    starts at: recovery needs every segment from there on. None when there is no such backup."""
    archives = [a for stanza in info or [] for a in stanza.get("archive") or [] if a.get("id")]
    if not archives:
        return None
    current = max(archives, key=lambda a: ((a.get("database") or {}).get("id", 0), a.get("max") or ""))
    database = (current.get("database") or {}).get("id")
    starts = [(b["timestamp"]["start"], b["archive"]["start"]) for stanza in info for b in stanza.get("backup") or []
              if not b.get("error") and (b.get("archive") or {}).get("start") and SEGMENT.fullmatch(b["archive"]["start"])
              and (database is None or (b.get("database") or {}).get("id", database) == database)]
    return (current["id"], min(starts)[1]) if starts else None


def missing_segments(names, start, segment_size):
    """Per timeline (8 hex digits), the segments the listing lacks in that timeline's span. The span ends at its newest
    segment, or before its .partial (every segment before the switch was complete). It begins: on the oldest backup's
    timeline, at the backup's start segment; on a later one, at its first listed segment or, when lower, where the
    previous timeline ended (its .partial included): a promotion starts the new timeline in the segment the old one
    ended in, so a hole at the new timeline's start is seen, and a branch from an older point (a restore) starts below
    and counts nothing. Earlier timelines and older segments are left out (expire removes them)."""
    first_timeline, first = int(start[:8], 16), segment_number(start, segment_size)
    full, partial = {}, {}
    for name in names:
        match = LISTED_SEGMENT.fullmatch(name.strip())
        if not match:
            continue
        segment = match.group(1)
        timeline, number = int(segment[:8], 16), segment_number(segment, segment_size)
        if timeline < first_timeline:
            continue
        if match.group(2):
            partial[timeline] = max(partial.get(timeline, number), number)
        else:
            full.setdefault(timeline, set()).add(number)
    result, previous = {}, None
    for timeline in sorted(set(full) | set(partial)):
        numbers = full.get(timeline, set())
        ends = [n for n in (max(numbers, default=None), partial.get(timeline)) if n is not None]
        high = max(max(numbers, default=-1), partial.get(timeline, 0) - 1)
        if timeline == first_timeline:
            low = first
        else:
            low = min(numbers) if numbers else high + 1
            if previous is not None:
                low = min(low, previous)
        span = [n for n in numbers if low <= n <= high]
        if timeline == first_timeline or numbers:
            result[f"{timeline:08X}"] = max(high - low + 1 - len(span), 0)
        previous = max(ends)
    if f"{first_timeline:08X}" not in result:
        result[f"{first_timeline:08X}"] = 1  # nothing of the oldest backup's timeline: its start segment, at least
    return result


def list_archive(config, info, archiver, runner=run):
    """The missing-segment figure on the primary (where segment_size is known): read only, `pgbackrest repo-ls` of the
    current archive id. None when there is nothing to list against (no backup yet, the repository unreadable); a failed
    listing is {"failed": True}."""
    if archiver is None or info is None:
        return None
    found = oldest_backup_start(info)
    if found is None:
        return None
    archive_id, start = found
    result = runner(["pgbackrest", "--recurse", "--output=text", "repo-ls", f"archive/{config['stanza']}/{archive_id}"], check=False)
    if result.returncode != 0:
        print(f"pgbackrest-run: the repository's WAL archive could not be listed (exit {result.returncode}): "
              f"{result.stderr.strip()[-300:]}")
        return {"failed": True}
    return {"timelines": missing_segments(result.stdout.splitlines(), start, archiver["segment_size"])}


def update_gap(path, info, archiver, now, dropped=(), previous=None):
    """Dropped WAL, recorded on this member until a backup that started after the last drop completes: point-in-time
    recovery across it is impossible until then. Three signs, each enough:
      - pgBackRest's own drop warning in its archive-push log (`dropped`), the case of a Garage outage: pushes fail,
        info fails, the queue is dropped, and the repository catches up within seconds once Garage is back;
      - PostgreSQL's last archived segment advanced while `pgbackrest info` could not read the repository, and a push
        failed since the last run (`previous`: last_wal, failed_count and failed of the last run). A real drop always
        follows failing pushes; an advance without a new failure is pushes that worked while info alone did not
        (Garage restarting, the edge pair reloading, a slow answer while PBS loads the same disk);
      - the repository's newest segment behind PostgreSQL's last archived one (segments_behind).
    Kept in a small file next to the metrics."""
    try:
        with open(path) as handle:
            gap = json.load(handle)
    except (OSError, ValueError):
        gap = None
    behind = segments_behind(info, archiver)
    reasons = []
    if dropped:
        reasons.append("dropped")
    if info is None and archiver is not None and previous and "failed_count" in previous:
        size = archiver.get("segment_size")
        before, after = segment_number(previous.get("last_wal"), size), segment_number(archiver.get("last_wal"), size)
        # failed_count alone misses a statistics reset; last_failed_time alone misses failures within one second.
        failed_since = (archiver["failed_count"] > previous["failed_count"]
                        or (archiver.get("failed") or 0) > (previous.get("failed") or 0))
        if before is not None and after is not None and after > before and failed_since:
            reasons.append("advanced-unreadable")
    if behind:
        reasons.append("behind")
    if reasons:
        segment = dropped[0] if dropped else (archiver or {}).get("last_wal", "")
        gap = gap or {"detected": int(now), "segment": segment, "dropped": 0, "reasons": []}
        gap["last"] = int(now)
        # Distinct segments, bounded: pgBackRest drops in order and a WAL name sorts by timeline and position, so a
        # name up to the last one recorded was counted already (the other log, a run boundary between the two, two
        # overlapping runs).
        fresh = sorted(name for name in set(dropped) if name > gap.get("last_segment", ""))
        if fresh:
            gap["first_segment"] = min(gap.get("first_segment") or fresh[0], fresh[0])
            gap["last_segment"] = fresh[-1]
        gap["dropped"] = gap.get("dropped", 0) + len(fresh)
        gap["reasons"] = sorted(set(gap.get("reasons", [])) | set(reasons))
    elif gap is not None and info is not None:
        backups = [b for stanza in info for b in stanza.get("backup") or [] if not b.get("error")]
        if any(int(b["timestamp"]["start"]) > gap.get("last", gap["detected"]) for b in backups):
            gap = None
    if gap is None:
        if os.path.exists(path):
            os.remove(path)
    else:
        write_json(path, gap)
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
               "(SELECT setting FROM pg_settings WHERE name = 'wal_segment_size'), current_setting('data_directory') "
               "FROM pg_stat_archiver", runner=runner)
    archived, failed, count, last_wal, segment_size, data_directory = row.split("|")
    return {"archived": int(archived), "failed": int(failed), "failed_count": int(count), "last_wal": last_wal,
            "segment_size": int(segment_size), "data_directory": data_directory}


def ready_bytes(archiver, listdir=os.listdir):
    """The archive queue as pgBackRest measures it before dropping: the .ready files in pg_wal/archive_status times
    the segment size (push.c archivePushDrop). None when the directory cannot be read."""
    try:
        names = listdir(os.path.join(archiver["data_directory"], "pg_wal", "archive_status"))
    except OSError:
        return None
    return sum(1 for name in names if name.endswith(".ready")) * archiver["segment_size"]


# pgBackRest 2.60.1, src/command/archive/push/push.c archivePushDropWarning, logged with LOG_WARN by the asynchronous
# process (<stanza>-archive-push-async.log) and again by archive_command's process from the .ok file
# (<stanza>-archive-push.log): "<date> <time>.<ms> P00   WARN: dropped WAL file '<segment>' because archive queue
# exceeded <size>".
DROP_LINE = re.compile(r" WARN: dropped WAL file '([0-9A-F]{24})' because archive queue exceeded ")


def read_from(path, offset):
    """Complete lines of a file from a byte offset, and the offset after the last complete line."""
    with open(path, "rb") as handle:
        handle.seek(offset)
        data = handle.read()
    end = data.rfind(b"\n") + 1
    return data[:end].decode("utf-8", "replace").splitlines(), offset + end


def last_line_at(path, offset):
    """The last complete line that ends at offset (at most 4 KiB of it), as (length, digest); (0, "") at offset 0.
    It is what tells the same log from one truncated and written again past the old offset: pgBackRest starts every
    process's section of a log with the same banner (src/common/log.c LOG_BANNER, "-------------------PROCESS
    START-------------------"), so a first line tells nothing, while a line that ends at the offset carries a
    millisecond timestamp."""
    if offset <= 0:
        return 0, ""
    with open(path, "rb") as handle:
        handle.seek(max(0, offset - 4097))
        data = handle.read(offset - max(0, offset - 4097))
    line = data[data.rfind(b"\n", 0, len(data) - 1) + 1:]
    return len(line), hashlib.sha256(line).hexdigest()


def holds_at(path, size, seen):
    """Whether the file still holds, just before the stored offset, the line the last run read last."""
    if size < seen["offset"]:
        return False
    if "tail" not in seen:  # a position written before the fingerprint: the size alone decides
        return True
    length = seen["tail_length"]
    if not length:
        return True
    with open(path, "rb") as handle:
        handle.seek(seen["offset"] - length)
        return hashlib.sha256(handle.read(length)).hexdigest() == seen["tail"]


def new_log_lines(path, positions):
    """The lines a log gained since the last run, each once. pgbackrest's own logrotate file (Debian package
    2.60.1-1.pgdg13+1, /etc/logrotate.d/pgbackrest) rotates weekly with copytruncate and delaycompress: the content
    is copied to <log>.1 and the log truncated in place (same inode). So a log is the same one only with the same inode
    and, just before the old offset, the same last line read (its length and digest); otherwise its unread tail is read
    from <log>.1 (when that holds the same line there) and the log itself from its start. A missing log keeps its
    position; a log seen for the first time is read from the end of its last complete line (what happened before the
    metrics existed is not counted). Never from the middle of a line. copytruncate itself can lose what is written
    between its copy and its truncation (logrotate(8))."""
    key = os.path.basename(path)
    try:
        current = os.stat(path)
    except FileNotFoundError:
        return []

    def remember(end):
        length, digest = last_line_at(path, end)
        positions[key] = {"inode": current.st_ino, "offset": end, "tail_length": length, "tail": digest}

    seen = positions.get(key)
    if seen is None:
        remember(read_from(path, 0)[1])
        return []
    lines = []
    if current.st_ino == seen["inode"] and holds_at(path, current.st_size, seen):
        start = seen["offset"]
    else:
        start = 0
        rotated = path + ".1"
        try:
            if holds_at(rotated, os.stat(rotated).st_size, seen):
                lines += read_from(rotated, seen["offset"])[0]
        except FileNotFoundError:
            pass
    found, end = read_from(path, start)
    remember(end)
    return lines + found


def dropped_wal(log_directory, stanza, position_path):
    """Segments pgBackRest dropped since the last run, from its archive-push logs on this member (both carry the same
    warning: counted once), and a function that saves how far the logs were read. The positions are kept in a small
    file next to the metrics; the caller saves them only once the gap file records the drops (#793): saved first, a
    failed gap write would lose the report, the next run starting past the drop lines."""
    try:
        with open(position_path) as handle:
            positions = json.load(handle)
    except (OSError, ValueError):
        positions = {}
    names = set()
    for log in (f"{stanza}-archive-push-async.log", f"{stanza}-archive-push.log"):
        for line in new_log_lines(os.path.join(log_directory, log), positions):
            if match := DROP_LINE.search(line):
                names.add(match.group(1))
    return sorted(names), lambda: write_json(position_path, positions)


def write_json(path, value):
    with tempfile.NamedTemporaryFile("w", dir=os.path.dirname(path) or ".", prefix=".state-", delete=False) as handle:
        json.dump(value, handle)
    os.replace(handle.name, path)


def metrics(config, runner=run, now=None):
    """One metrics run at a time on this member (the timer's, and the one after each backup): two at once would read
    the same log lines and archiver state and write the gap and position files over each other. The lock is taken
    without waiting; a second run exits quietly, the next timer run writes fresh metrics."""
    with open(os.path.join(config["metrics_directory"], ".metrics.lock"), "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        return locked_metrics(config, runner, now)


def locked_metrics(config, runner=run, now=None):
    # PostgreSQL's view first, the repository second: a segment PostgreSQL counts as archived is then in the
    # repository unless pgBackRest dropped it (segments_behind).
    try:
        archiver, archiver_read = read_archiver(runner), True
    except Failure:
        archiver, archiver_read = None, False
    info, result = read_info(config, runner)
    now = now if now is not None else time.time()
    directory = config["metrics_directory"]
    if archiver is not None:
        archiver["ready_bytes"], archiver["queue_max"] = ready_bytes(archiver), config["queue_max"]
    # The drop warnings are read on every member: a demoted primary's log still holds the drops of its last hours.
    try:
        dropped, save_positions = dropped_wal(config["log_directory"], config["stanza"], os.path.join(directory, "archive-push-log.json"))
    except OSError as error:
        print(f"pgbackrest-run: the archive-push logs could not be read: {error}")
        dropped, save_positions = [], (lambda: None)
    state_path = os.path.join(directory, "archiver.json")
    try:
        with open(state_path) as handle:
            previous = json.load(handle)
    except (OSError, ValueError):
        previous = None
    gap = update_gap(os.path.join(directory, "wal-gap.json"), info, archiver, now, dropped, previous)
    save_positions()  # after the gap file: a failed write above leaves the drop lines to the next run
    if archiver is not None:
        write_json(state_path, {"last_wal": archiver["last_wal"], "failed_count": archiver["failed_count"],
                                "failed": archiver["failed"]})
    elif archiver_read:
        # A standby now (or archiving no longer in effect): the last values belong to its time as primary. Kept, they
        # would be compared days later, when it is promoted again, against a new archiver (a false gap). Also removed on
        # the real primary when a metrics run falls in the window where Patroni restarts it: Patroni starts PostgreSQL
        # read-only, then promotes, so pg_is_in_recovery() reads true for a moment (crash recovery refuses connections
        # instead: psql fails, Failure, the file is kept). The cost is one run without a previous state, which skips the
        # "advanced over failing pushes" sign once; pgBackRest's drop line in its log and the segments behind still
        # report a drop, so a missed PostgreSQLWALDropped needs all three to miss together. Accepted.
        try:
            os.remove(state_path)
        except FileNotFoundError:
            pass
    if dropped:
        print(f"pgbackrest-run: pgBackRest dropped {len(dropped)} WAL segment(s), {dropped[0]} to {dropped[-1]}: "
              "no point-in-time recovery across them until the next backup")
    missing = list_archive(config, info, archiver, runner)
    text = render_metrics(info, archiver, now, gap, config.get("archiving_expected"), missing)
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
        except LockBusy as error:
            print(f"pgbackrest-run: backup NOT STARTED: {error}", flush=True)
            code = LOCK_BUSY_EXIT
        except Undecided as error:
            print(f"pgbackrest-run: backup NOT DECIDED: {error}", flush=True)
            code = LOCK_BUSY_EXIT
        except Failure as error:
            print(f"pgbackrest-run: backup FAILED: {error}", flush=True)
            code = 1
        except Exception as error:  # an unexpected error still produces the line the alert matches
            print(f"pgbackrest-run: backup FAILED: {type(error).__name__}: {error}", flush=True)
            code = 1
        # The backup's own result is the exit code: a metrics run that breaks afterwards is not a failed backup
        # (#793). It says so in its own line; a file no longer rewritten is PostgreSQLBackupUnobserved's case.
        try:
            metrics(config, runner=run)
        except Exception as error:  # noqa: BLE001 - reported, the backup's code kept
            print(f"pgbackrest-run: metrics FAILED after the backup: {type(error).__name__}: {error}", flush=True)
        return code
    if argv == ["metrics"]:
        return metrics(config, runner=run)
    if len(argv) == 2 and argv[0] == "expire":
        try:
            return expire(argv[1], config, runner=run)
        except Undecided as error:
            print(f"pgbackrest-run: expire NOT DECIDED: {error}", flush=True)
            return LOCK_BUSY_EXIT
        except Failure as error:
            print(f"pgbackrest-run: expire FAILED: {error}", flush=True)
            return 1
    if argv[:1] in (["drill-expect"], ["drill-choose"]) and len(argv) <= 2:
        read = drill_expect if argv[0] == "drill-expect" else drill_choose
        try:
            print(json.dumps(read(config, argv[1] if len(argv) == 2 else "", runner=run)))
        except Failure as error:
            print(f"pgbackrest-run: {argv[0]} FAILED: {error}", file=sys.stderr)
            return 1
        return 0
    print(__doc__.strip().splitlines()[2], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
