"""State of the NAS for the monitoring stack (TASK-037): what TrueNAS does not push in its Graphite stream.

Asks TrueNAS's own API (JSON-RPC over a WebSocket, the one that replaces the deprecated REST API) for the pools,
the datasets, the disks and their temperatures, the apps, the alerts, the periodic snapshot tasks and the replications
(#720: the newest snapshot of each task, each replication's state, last success and the newest snapshot on its
destination), and serves them as metrics on :9110/metrics.
Read-only: it only calls query methods. Standard library only, so it runs from a ConfigMap on a stock image.

Environment: TRUENAS_URL (wss://host:port/api/current), TRUENAS_API_KEY, TRUENAS_VERIFY=false for the
self-signed certificate TrueNAS ships with.
"""
import base64
import datetime
import json
import os
import re
import socket
import ssl
import struct
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

URL = os.environ.get("TRUENAS_URL", "wss://192.168.0.13:444/api/current")
VERIFY = os.environ.get("TRUENAS_VERIFY", "true").lower() != "false"
CACHE_SECONDS = 30


class Session:
    """One WebSocket connection: just enough of RFC 6455 for request and answer in text frames."""

    def __init__(self, url, verify=True, timeout=30):
        parts = urllib.parse.urlsplit(url)
        raw = socket.create_connection((parts.hostname, parts.port or 443), timeout=timeout)
        context = ssl.create_default_context()
        if not verify:
            context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        self.sock = context.wrap_socket(raw, server_hostname=parts.hostname)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {parts.path or '/'} HTTP/1.1\r\nHost: {parts.hostname}:{parts.port or 443}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        self.buffer = b""
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("closed during the handshake")
            head += chunk
        head, self.buffer = head.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError("no WebSocket here: " + head.split(b"\r\n", 1)[0].decode("latin-1"))
        self.number = 0

    def _read(self, count):
        while len(self.buffer) < count:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("closed")
            self.buffer += chunk
        data, self.buffer = self.buffer[:count], self.buffer[count:]
        return data

    def _send(self, opcode, payload):
        mask = os.urandom(4)
        size = len(payload)
        head = bytes([0x80 | opcode]) + (bytes([0x80 | size]) if size < 126 else
                                         bytes([0x80 | 126]) + struct.pack(">H", size) if size < 65536 else
                                         bytes([0x80 | 127]) + struct.pack(">Q", size))
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def _receive(self):
        message = b""
        while True:
            first, second = self._read(2)
            opcode, size = first & 0x0F, second & 0x7F
            if size == 126:
                (size,) = struct.unpack(">H", self._read(2))
            elif size == 127:
                (size,) = struct.unpack(">Q", self._read(8))
            payload = self._read(size)
            if opcode == 0x9:
                self._send(0xA, payload)
            elif opcode == 0x8:
                raise ConnectionError("closed by TrueNAS")
            elif opcode in (0x0, 0x1, 0x2):
                message += payload
                if first & 0x80:
                    return message.decode()

    def call(self, method, *params):
        self.number += 1
        self._send(0x1, json.dumps({"jsonrpc": "2.0", "id": self.number, "method": method, "params": list(params)}).encode())
        while True:
            answer = json.loads(self._receive())
            if answer.get("id") != self.number:
                continue  # a notification
            if "error" in answer:
                error = answer["error"]
                raise RuntimeError(f"{method}: {(error.get('data') or {}).get('reason') or error.get('message')}")
            return answer["result"]

    def close(self):
        try:
            self._send(0x8, b"")
            self.sock.close()
        except OSError:
            pass


def connect():
    session = Session(URL, VERIFY)
    if not session.call("auth.login_with_api_key", os.environ["TRUENAS_API_KEY"]):
        session.close()
        raise RuntimeError("TrueNAS refused the API key")
    return session


def label(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def when(value):
    """Unix seconds from what TrueNAS returns for a time: {"$date": ms}, epoch seconds (a ZFS rawvalue), ISO text."""
    if isinstance(value, dict):
        if "$date" in value:
            return value["$date"] / 1000
        return when(value.get("rawvalue") if value.get("rawvalue") not in (None, "-") else value.get("parsed"))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str) and value:
        if re.fullmatch(r"\d+(\.\d+)?", value):
            return float(value)
        try:
            return datetime.datetime.fromisoformat(value).timestamp()
        except ValueError:
            return None
    return None


def schema_pattern(schema):
    """The snapshot names a naming schema produces (strftime codes as digits)."""
    out, codes = "", {"Y": r"\d{4}", "m": r"\d{2}", "d": r"\d{2}", "H": r"\d{2}", "M": r"\d{2}", "S": r"\d{2}", "z": r"[+-]\d{4}"}
    for part in re.split(r"(%.)", schema):
        out += codes.get(part[1:], ".+") if part.startswith("%") else re.escape(part)
    return re.compile(out)


def period(schedule):
    """Seconds between two runs of a cron schedule when it is every hour or every day at one time; 0 otherwise."""
    single = lambda field: re.fullmatch(r"\d+", str(schedule.get(field, "")))
    if not single("minute") or any(str(schedule.get(f, "*")) != "*" for f in ("dom", "month", "dow")):
        return 0
    hour = str(schedule.get("hour", "*"))
    return 3600 if hour == "*" else 86400 if single("hour") else 0


class Replicated:
    """The last success seen per replication (TrueNAS's state shows only the last run), and since when the exporter has
    seen each one RUNNING without a break (#756: a receive that cannot complete loops in RUNNING)."""
    last = {}
    running = {}


clock = time.time   # the scrape's time; tests replace it


def replication_period(replication, tasks):
    """Seconds between two runs of a replication: its own schedule's period, or the shortest period of the snapshot
    tasks it runs after (replication.query expands them into task objects; ids are looked up); 0 when neither is
    hourly or daily."""
    if replication.get("schedule"):
        return period(replication["schedule"])
    by_id = {t.get("id"): t for t in tasks}
    linked = [t if isinstance(t, dict) else by_id.get(t) or {} for t in replication.get("periodic_snapshot_tasks") or []]
    periods = [p for p in (period(t.get("schedule") or by_id.get(t.get("id"), {}).get("schedule") or {}) for t in linked) if p]
    return min(periods, default=0)


GUARD_TAG = "homelab-iac-guard"   # scripts/truenas-storage.py: the replica guard's ZFS hold (tests compare the two)


DUMP_PREFIX = "homelab-iac database dump: "   # scripts/truenas-storage.py: a dump's cron job, "<name> -> <target>"


def dumps(session, metric):
    """The database dumps (#761), found by their cron jobs (scripts/truenas-storage.py writes the description "<name> ->
    <target>"): the job's state and the time and size of <target>/<name>.dump, 0 when it is not there. Query calls only:
    cronjob.query, filesystem.listdir of the target's directory (filtered on the file's name) and filesystem.stat."""
    samples = {"enabled": [], "written": [], "bytes": []}
    for job in session.call("cronjob.query"):
        description = str(job.get("description") or "")
        name, _, target = description[len(DUMP_PREFIX):].partition(" -> ")
        if not description.startswith(DUMP_PREFIX) or not name or not target:
            continue
        where, path = {"name": name, "target": target}, f"/mnt/{target}/{name}.dump"
        found = session.call("filesystem.listdir", f"/mnt/{target}", [["name", "=", f"{name}.dump"]])
        stat = session.call("filesystem.stat", path) if found else {}
        samples["enabled"].append((where, bool(job.get("enabled"))))
        samples["written"].append((where, float(stat.get("mtime") or 0)))
        samples["bytes"].append((where, float(stat.get("size") or 0)))
    metric("truenas_database_dump_enabled", "1 when the database dump's cron job is enabled.", samples["enabled"])
    metric("truenas_database_dump_last_write_timestamp_seconds", "When the dump file was last replaced (0: no file).",
           samples["written"])
    metric("truenas_database_dump_bytes", "Size of the dump file (0: no file).", samples["bytes"])


def protection(session, metric, datasets):
    """Snapshot tasks and replications (#720), from query calls only. `datasets`: every dataset's name (the scrape's
    pool.dataset.query), where the replicas' children (data, meta, ...) are found: the guard holds each one's newest.
    One pool.snapshot.query per dataset with an `=` filter on it (review 1990): TrueNAS hands that one to zfs as the
    dataset to list, where `in` or `^` lists every snapshot of the NAS and filters afterwards. Only datasets that exist
    are asked for (#756): a replica not received yet, or gone, has no snapshot and is unguarded, without depending on
    how pool.snapshot.query answers for a dataset that does not exist."""
    now = clock()
    tasks = session.call("pool.snapshottask.query")
    replications = session.call("replication.query")
    existing = set(datasets)
    targets = sorted({r["target_dataset"] for r in replications if r.get("target_dataset")})
    children = {d for d in datasets for target in targets if d.startswith(f"{target}/")}
    wanted = sorted(d for d in {t["dataset"] for t in tasks} | set(targets) | children if d in existing)
    options = {"select": ["dataset", "snapshot_name", "properties", "holds"], "extra": {"properties": ["creation"], "holds": True}}
    snapshots = []
    for dataset in wanted:
        snapshots += [s for s in session.call("pool.snapshot.query", [["dataset", "=", dataset]], options) if s["dataset"] == dataset]
    created, counted, held, newest_tags = {}, {}, {}, {}
    for snapshot in snapshots:
        dataset, tags = snapshot["dataset"], set(snapshot.get("holds") or {})
        counted[dataset] = counted.get(dataset, 0) + 1
        held[dataset] = held.get(dataset, 0) + bool(tags - {GUARD_TAG})
        stamp = when((snapshot.get("properties") or {}).get("creation"))
        if stamp is not None:
            created.setdefault(dataset, []).append((snapshot["snapshot_name"], stamp))
            if stamp >= newest_tags.get(dataset, (-1, set()))[0]:
                newest_tags[dataset] = (stamp, tags)

    def guarded(target):
        """1 when the newest snapshot of the replica and of each child carries the guard's hold; 0 otherwise, a
        replica that does not exist or has no snapshot included (#756: the guard then holds nothing and exits 0)."""
        tree = [d for d in newest_tags if d == target or d.startswith(f"{target}/")]
        return bool(tree) and all(GUARD_TAG in newest_tags[d][1] for d in tree)

    def newest(dataset, pattern=None):
        stamps = [s for name, s in created.get(dataset, []) if pattern is None or pattern.fullmatch(name)]
        return max(stamps, default=0)

    keyed = [({"dataset": t["dataset"], "naming_schema": t["naming_schema"]}, t) for t in tasks]
    metric("truenas_snapshot_task_enabled", "1 when the periodic snapshot task is enabled.", [(k, bool(t.get("enabled"))) for k, t in keyed])
    metric("truenas_snapshot_task_period_seconds", "Seconds between two runs (hourly or daily schedules; 0 for others).",
           [(k, period(t.get("schedule") or {})) for k, t in keyed])
    metric("truenas_snapshot_task_last_snapshot_timestamp_seconds", "Creation time of the task's newest snapshot (0: none).",
           [(k, newest(t["dataset"], schema_pattern(t["naming_schema"]))) for k, t in keyed])
    metric("truenas_snapshot_task_failed", "1 when the task's last run ended in ERROR.",
           [(k, (t.get("state") or {}).get("state") == "ERROR") for k, t in keyed])
    states = ("PENDING", "RUNNING", "WAITING", "HOLD", "FINISHED", "ERROR")
    samples = {"state": [], "failed": [], "success": [], "destination": [], "enabled": [], "count": [], "held": [], "guarded": [],
               "running": [], "period": []}
    for r in replications:
        state = r.get("state") or {}
        name = r["name"]
        if state.get("state") == "FINISHED" and when(state.get("datetime")) is not None:
            Replicated.last[name] = max(Replicated.last.get(name, 0), when(state["datetime"]))
        samples["state"] += [({"name": name, "state": s}, state.get("state") == s) for s in states]
        samples["failed"].append(({"name": name}, state.get("state") == "ERROR"))
        samples["enabled"].append(({"name": name}, bool(r.get("enabled"))))
        if state.get("state") == "RUNNING":
            # The earliest start known while it stays RUNNING: a loop may refresh the state's time at every retry.
            started = min(s for s in (Replicated.running.get(name, now), when(state.get("datetime"))) if s is not None)
            Replicated.running[name] = started
            samples["running"].append(({"name": name}, max(0.0, now - started)))
        else:
            Replicated.running.pop(name, None)
            samples["running"].append(({"name": name}, 0))
        samples["period"].append(({"name": name}, replication_period(r, tasks)))
        if name in Replicated.last:
            samples["success"].append(({"name": name}, Replicated.last[name]))
        where = {"name": name, "target": r.get("target_dataset") or ""}
        samples["destination"].append((where, newest(r.get("target_dataset"))))
        samples["count"].append((where, counted.get(r.get("target_dataset"), 0)))
        samples["held"].append((where, held.get(r.get("target_dataset"), 0)))
        if r.get("target_dataset"):
            samples["guarded"].append((where, guarded(r["target_dataset"])))
    metric("truenas_replication_enabled", "1 when the replication is enabled.", samples["enabled"])
    metric("truenas_replication_state", "State of the replication's last run, as a label.", samples["state"])
    metric("truenas_replication_failed", "1 when the replication's last run ended in ERROR.", samples["failed"])
    metric("truenas_replication_running_seconds",
           "Seconds the replication has been RUNNING without a break (0 otherwise): from the earliest of the state's "
           "times and the moment the exporter first saw it running.", samples["running"])
    metric("truenas_replication_period_seconds",
           "Seconds between two runs: its own schedule's, or the shortest of the snapshot tasks it follows (0: "
           "neither hourly nor daily).", samples["period"])
    metric("truenas_replication_last_success_timestamp_seconds", "End of the last run seen FINISHED since the exporter started.",
           samples["success"])
    metric("truenas_replication_destination_last_snapshot_timestamp_seconds",
           "Creation time of the newest snapshot on the destination's top dataset (a received snapshot keeps the "
           "source's creation time): the copy's age (0: none).", samples["destination"])
    metric("truenas_replication_destination_snapshots",
           "Snapshots on the destination's top dataset: a sudden drop is a forced receive after a rollback or a "
           "deletion on the source, or a deletion on the replica.", samples["count"])
    metric("truenas_replication_destination_held_snapshots",
           "Snapshots on the destination's top dataset with a ZFS user hold other than the guard's (make "
           "garage-replica-hold): kept past their retention until released.", samples["held"])
    metric("truenas_replication_destination_guarded",
           f"1 when the newest snapshot of each dataset of the destination carries the guard's hold ({GUARD_TAG}): a "
           "forced receive that would destroy it fails instead (0 when the destination does not exist or has no "
           "snapshot).", samples["guarded"])


def collect():
    lines = []

    def metric(name, text, samples):
        lines.append(f"# HELP {name} {text}")
        lines.append(f"# TYPE {name} gauge")
        for labels, value in samples:
            inside = ",".join(f'{key}="{label(item)}"' for key, item in labels.items())
            lines.append(f"{name}{{{inside}}} {float(value)}" if inside else f"{name} {float(value)}")

    def staged(part, *arguments):
        """Runs part(session, metric, ...) with its series held back: they are served only when it finishes (#793). A
        failure partway would otherwise serve the snapshot tasks' series without the replications', and the replica
        alerts would evaluate on half a picture."""
        held = []
        part(session, lambda *series: held.append(series), *arguments)
        for series in held:
            metric(*series)

    session = connect()
    try:
        info = session.call("system.info")
        metric("truenas_info", "Version of TrueNAS.", [({"version": info["version"]}, 1)])
        pools = session.call("pool.query")
        metric("truenas_pool_healthy", "1 when ZFS reports the pool healthy.", [({"pool": p["name"]}, p["healthy"]) for p in pools])
        metric("truenas_pool_status", "Status of the pool, as a label.", [({"pool": p["name"], "status": p["status"]}, 1) for p in pools])
        sized = [p for p in pools if p.get("size")]
        metric("truenas_pool_size_bytes", "Raw size of the pool.", [({"pool": p["name"]}, p["size"]) for p in sized])
        metric("truenas_pool_allocated_bytes", "Space written in the pool.", [({"pool": p["name"]}, p["allocated"]) for p in sized])
        metric("truenas_pool_free_bytes", "Space left in the pool.", [({"pool": p["name"]}, p["free"]) for p in sized])
        everything = session.call("pool.dataset.query", [], {"extra": {"flat": True, "properties": [
            "used", "available", "quota", "refquota", "usedbysnapshots", "usedbydataset"]}})
        quotas = {d["id"]: quota for d in everything if (quota := (d.get("quota") or {}).get("parsed"))}
        refquotas = {d["id"]: value for d in everything if (value := (d.get("refquota") or {}).get("parsed"))}
        datasets = [d for d in everything if (d["id"].count("/") <= 1 or d["id"] in quotas) and d.get("used")]
        metric("truenas_dataset_used_bytes", "Space used by the dataset and what is under it, reservations included "
               "(pools, their first level and every dataset with a quota).",
               [({"dataset": d["id"]}, d["used"]["parsed"]) for d in datasets])
        metric("truenas_dataset_available_bytes", "Space the dataset can still take.",
               [({"dataset": d["id"]}, d["available"]["parsed"]) for d in datasets])
        metric("truenas_dataset_quota_bytes", "Quota of the dataset (only datasets that have one).",
               [({"dataset": name}, quota) for name, quota in sorted(quotas.items())])
        metric("truenas_dataset_refquota_bytes", "Refquota of the dataset: its own data, snapshots not counted (only "
               "datasets that have one: Garage's live datasets, #720).", [({"dataset": n}, v) for n, v in sorted(refquotas.items())])
        metric("truenas_dataset_snapshots_used_bytes", "Space only the dataset's snapshots hold (usedbysnapshots), for "
               "the datasets with a refquota: what their snapshots take from the pool.",
               [({"dataset": d["id"]}, (d.get("usedbysnapshots") or {}).get("parsed") or 0) for d in everything if d["id"] in refquotas])
        metric("truenas_dataset_live_bytes", "Space the dataset's own live data takes (usedbydataset: what its refquota "
               "counts), for the datasets with a refquota: what their snapshots are compared with.",
               [({"dataset": d["id"]}, (d.get("usedbydataset") or {}).get("parsed") or 0) for d in everything if d["id"] in refquotas])
        disks = session.call("disk.query", [], {"extra": {"pools": True}})
        metric("truenas_disk_info", "Which device name and pool a disk identifier (WWN) of the Graphite metrics is.",
               [({"disk": d["name"], "disk_id": d.get("lunid") or "", "pool": d.get("pool") or ""}, 1) for d in disks])
        temperatures = session.call("disk.temperatures", [], False)
        metric("truenas_disk_temperature_celsius", "Temperature the disk reports.",
               [({"disk": name}, value) for name, value in sorted(temperatures.items()) if value is not None])
        apps = session.call("app.query")
        metric("truenas_app_running", "1 when the app is in the state RUNNING.", [({"app": a["name"]}, a["state"] == "RUNNING") for a in apps])
        metric("truenas_app_upgrade_available", "1 when the catalog has a newer version of the app.",
               [({"app": a["name"]}, bool(a.get("upgrade_available"))) for a in apps])
        # Isolated (#720): a call TrueNAS answers differently than documented costs these series only, never the rest.
        try:
            staged(protection, [d["id"] for d in everything])
            protected = 1
        except Exception as error:  # noqa: BLE001 - reported in a metric and the log, the other series still served
            print(f"snapshot and replication state failed: {type(error).__name__}: {error}", flush=True)
            protected = 0
        metric("truenas_protection_collect_success", "1 when the snapshot tasks and replications were read.", [({}, protected)])
        try:  # isolated the same way (#761): the dumps' files are read apart from the replications
            staged(dumps)
            dumped = 1
        except Exception as error:  # noqa: BLE001 - reported in a metric and the log, the other series still served
            print(f"database dumps failed: {type(error).__name__}: {error}", flush=True)
            dumped = 0
        metric("truenas_database_dump_collect_success", "1 when the database dumps' jobs and files were read.", [({}, dumped)])
        alerts = [a for a in session.call("alert.list") if not a.get("dismissed")]
        metric("truenas_alerts", "Alerts TrueNAS shows that nobody dismissed, by level.",
               [({"level": level}, sum(a["level"] == level for a in alerts)) for level in ("INFO", "NOTICE", "WARNING", "ERROR", "CRITICAL", "ALERT", "EMERGENCY")])
    finally:
        session.close()
    return lines


class State:
    lock, at, lines = threading.Lock(), 0.0, []


def metrics():
    with State.lock:
        if time.time() - State.at > CACHE_SECONDS:
            try:
                State.lines = collect() + ["# TYPE truenas_exporter_up gauge", "truenas_exporter_up 1"]
            except Exception as error:  # the NAS is away or refuses: say so in a metric and in the log, never crash
                print(f"collect failed: {type(error).__name__}: {error}", flush=True)
                State.lines = ["# TYPE truenas_exporter_up gauge", "truenas_exporter_up 0"]
            State.at = time.time()
        return "\n".join(State.lines) + "\n"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = (metrics() if self.path == "/metrics" else "ok\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("", 9110), Handler).serve_forever()
