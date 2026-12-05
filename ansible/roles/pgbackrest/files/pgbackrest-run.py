#!/usr/bin/python3
"""Scheduled pgBackRest runs on a member of doku-pg (TASK-070; installed by the role pgbackrest).

    pgbackrest-run backup auto|full|diff   on the primary only: a marker row, then the backup; a no-op elsewhere
    pgbackrest-run metrics                 the repository's state as node_exporter text, for Alloy's textfile collector

Runs as postgres (local socket, peer authentication). Every outcome is one line on stdout, which systemd puts in the
journal that Alloy ships to Loki: "pgbackrest-run: backup FAILED …" is what the alert PostgreSQLBackupFailed matches.
Settings come from /etc/default/pgbackrest-run (PATRONI_API, STANZA, FULL_WEEKDAY, METRICS_DIRECTORY).
"""
import datetime
import json
import os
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
            "metrics_directory": env.get("METRICS_DIRECTORY", "/var/lib/pgbackrest-metrics")}


def run(argv, check=True):
    result = subprocess.run(argv, capture_output=True, text=True)
    if check and result.returncode != 0:
        raise Failure(f"{argv[0]} {' '.join(argv[1:3])}: exit {result.returncode}: {result.stderr.strip()[-400:]}")
    return result


def psql(sql, database="postgres", runner=run):
    return runner(["psql", "-X", "-At", "-v", "ON_ERROR_STOP=1", "-d", database, "-c", sql]).stdout.strip()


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


def backup(requested, config, runner=run, opener=urllib.request.urlopen, today=None):
    if not is_primary(config["patroni_api"], opener):
        print("pgbackrest-run: not the primary; the primary takes the backup")
        return 0
    kind = backup_type(requested, today or datetime.date.today(), config["full_weekday"])
    if psql("SHOW archive_mode", runner=runner) != "on":
        raise Failure("archive_mode is not on: a backup without archived WAL cannot be restored "
                      "(postgresql_wal_archive and a restart, docs/guides/postgresql-backups.md)")
    marker, _ = write_marker(runner)
    started = time.monotonic()
    result = runner(["pgbackrest", f"--stanza={config['stanza']}", f"--type={kind}", "backup"], check=False)
    if result.returncode != 0:
        raise Failure(f"pgbackrest backup --type={kind} exited {result.returncode}: {result.stderr.strip()[-400:]}")
    print(f"pgbackrest-run: backup succeeded (type {kind}, marker {marker}, {time.monotonic() - started:.0f} s)")
    return 0


def render_metrics(info, archiver, now):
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
        archived, failed, failed_count = archiver
        metric("pgbackrest_archive_last_archived_timestamp_seconds", "gauge", "Last WAL segment archived (primary only).",
               [({}, archived or 0)])
        metric("pgbackrest_archive_last_failed_timestamp_seconds", "gauge", "Last failed WAL archive attempt (primary only).",
               [({}, failed or 0)])
        metric("pgbackrest_archive_failed_count", "counter", "Failed WAL archive attempts since the statistics reset.",
               [({}, failed_count)])
    return "\n".join(lines) + "\n"


def read_archiver(runner=run):
    """pg_stat_archiver on the primary; None on a standby (it archives nothing)."""
    if psql("SELECT pg_is_in_recovery()", runner=runner) != "f":
        return None
    row = psql("SELECT coalesce(extract(epoch FROM last_archived_time)::bigint, 0), "
               "coalesce(extract(epoch FROM last_failed_time)::bigint, 0), failed_count FROM pg_stat_archiver", runner=runner)
    archived, failed, count = (int(v) for v in row.split("|"))
    return archived, failed, count


def metrics(config, runner=run, now=None):
    result = runner(["pgbackrest", f"--stanza={config['stanza']}", "--output=json", "info"], check=False)
    try:
        info = json.loads(result.stdout) if result.returncode == 0 else None
    except ValueError:
        info = None
    try:
        archiver = read_archiver(runner)
    except Failure:
        archiver = None
    text = render_metrics(info, archiver, now if now is not None else time.time())
    directory = config["metrics_directory"]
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
    print(__doc__.strip().splitlines()[2], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
