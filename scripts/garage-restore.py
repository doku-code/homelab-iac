#!/usr/bin/env python3
"""The restore exercise of Garage (#720, make garage-restore-exercise): a replicated snapshot, never the live Garage.

  garage-restore.py guard <dataset>...           refuses every dataset but the exercise's own clones
  garage-restore.py prepare <vm-address> <out>   clones the newest replicated snapshot on backup-pool, exports the
                                                 clones to the disposable VM only, writes <out> (JSON) with what the
                                                 repository declares (services/garage/buckets.yaml); nothing live is
                                                 read unless GARAGE_RESTORE_COMPARE_LIVE=yes
  garage-restore.py check <inventory>            on the disposable VM: the restored Garage against <inventory>
  garage-restore.py cleanup                      removes the exercise's NFS shares and clones; nothing else
  garage-restore.py preflight                    refuses when an earlier run left clones or shares (before make
                                                 arms its cleanup: a refusal for leftovers removes nothing)
  garage-restore.py pick-metadata <dir> <engine> on the VM: the newest complete metadata snapshot in <dir>
  garage-restore.py hold | release               the replica's snapshots: a ZFS user hold on every one (recursive),
                                                 or every hold removed (docs/guides/garage.md, "Before a rollback")

What it touches. On TrueNAS (TRUENAS_API_KEY, store path /truenas): it creates backup-pool/garage-restore (quota
2 GiB, its comment the MARKER), clones into it the snapshot <S> of the replica's three datasets (data, meta,
metadata-snapshots: backup-pool/backups/garage/fast-pool-garage/<child>@<S>, the same <S> on all three, i.e. one
recursive snapshot, one instant) and exports each clone by NFS to <vm-address> alone, without root or user mapping
(the VM's uid 568 is the files' owner, as on the NAS; root on the VM is squashed, like any NFS client without
maproot): meta and metadata-snapshots read-only, data read and write, the writes staying in the clone. No production
export is widened and root squashing is never turned off: the exports are new, of the clones only, to one address.
It reads nothing live by default: the restore is checked against the repository's declaration and against itself, as
after the loss of fast-pool. With GARAGE_RESTORE_COMPARE_LIVE=yes it also reads the live Garage's admin API
(GARAGE_ADMIN_TOKEN, store path /garage; GetClusterStatus, GetClusterLayout, ListBuckets, ListKeys, GetBucketInfo: no
secret) for an extra comparison, reported apart. It never writes to the live Garage, to fast-pool or to the replica.
A clone pins its origin snapshot: the replication's retention cannot delete that one snapshot until the cleanup.

<S>: GARAGE_RESTORE_SNAPSHOT (a snapshot name on the replica) or the newest garage-hourly-* one present on all three
datasets. <out> also holds the time to recover PostgreSQL to (#718): <S>'s creation minus GARAGE_RESTORE_PITR_MARGIN
minutes (default 45; WAL reaches the repository in under half an hour, alerts.yml), as POSTGRESQL_RESTORE_TARGET reads it.

cleanup deletes, one by one and never recursively, the NFS shares whose comment is the MARKER and whose path is under
/mnt/backup-pool/garage-restore/, then each clone whose name is one of the three and whose origin is a snapshot of the
replica's dataset of the same name, then backup-pool/garage-restore when its comment is the MARKER (ZFS refuses it
while anything is left under it). What is absent is skipped; anything else found there is reported and left alone.

hold places a ZFS user hold (pool.snapshot.hold, tag truenas, recursive) on each snapshot of the replica that has none;
release removes every hold from each held one (pool.snapshot.release removes all tags, recursive). A held snapshot
cannot be destroyed: a forced receive that would destroy it (the replication's next run after a rollback or a
deletion of the source's newest snapshots) fails instead, and the replication's retention skips it. Nothing else is
written; only the replica's snapshots are named (REPLICA, a constant).

pick-metadata: Garage (v2.6.0) writes each metadata snapshot into a directory named by its UTC time, holding one file
named after the engine (SNAPSHOT_FILE): <time>/db.lmdb, a compacted copy of the LMDB environment (heed copy_to_path,
one file, not the live db.lmdb/ directory with data.mdb inside), or <time>/db.sqlite (VACUUM INTO) (#796; the
reference: docs/reference/external/garage-2-6-metadata-snapshots-layout-and-restore.md). A ZFS snapshot taken while
one was being written holds it incomplete. Newest first, the first whose file is whole: LMDB at least as long as its
newest meta page says ((last page + 1) x page size), SQLite at least page count x page size.

What the exercise rehearses: the path after the loss of fast-pool, from the replicated snapshot alone. A clone of
backup-pool; a Garage started from it with nothing of the live node but its copied files and throwaway secrets; its
expectations from Git (services/garage/buckets.yaml) and from the restored data itself; and with
GARAGE_RESTORE_POSTGRESQL=yes, pgBackRest choosing the backup from the restored repository (pgbackrest info against the
restored Garage, never the original repository or the primary: restore-drill-postgresql.yml with
drill_repository=restored) and restoring PostgreSQL from it. The check ends with one RECOVERY line per kind of data
(object data, object metadata, bucket configuration, access configuration, credentials and recovery material,
application assets; the PostgreSQL repository and its archived WAL are the drill's): whether what the replica holds
suffices for it, from this run's results.

check (on the VM, standard library and the scripts http_json.py and garage-selftest.py beside it): the restored node's
admin API at GARAGE_RESTORE_ADMIN_URL (default http://127.0.0.1:3903) with GARAGE_RESTORE_ADMIN_TOKEN (the exercise's
throwaway token), its S3 API at GARAGE_RESTORE_S3_URL (default http://127.0.0.1:3900). Checks: the restored node is
the one role of its own layout, with the zone and capacity the repository declares; every bucket the repository
declares is there by its alias, with the declared grants (by key name) and quota, and every declared key by its name
(what the restore holds beyond the file is listed, not failed: the buckets tool never deletes); with the live
comparison, also identity, buckets, keys and grants as live (a live one created after <S> excepted); then, with a key
created on the restored node and granted read on every bucket (it exists only in the clone; a bucket without a global
alias gets a throwaway one there, CHECK_ALIAS), up to SAMPLES objects per bucket of at most SAMPLE_BYTES each are read
whole: the size listed, and the MD5 against the ETag when the object was not uploaded in parts. A bucket that lists
objects of which none could be read fails, as does a bucket listing nothing while its restored info counts objects,
and the whole check fails without at least one object verified by MD5. One line per check; exit 0 when all pass.
"""
import datetime
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import http_json  # noqa: E402 - the scripts' HTTP client and redirect rule (scripts/http_json.py)

POOL = "backup-pool"
REPLICA = "backup-pool/backups/garage/fast-pool-garage"   # services/truenas/storage.yaml, replication garage-to-backup-pool
CHILDREN = ("data", "meta", "metadata-snapshots")
PARENT = "backup-pool/garage-restore"
CLONES = {child: f"{PARENT}/{child}" for child in CHILDREN}
MARKER = "garage-restore-exercise (#720): throwaway, removed by make garage-restore-cleanup"
PARENT_QUOTA = 2 * 1024 ** 3   # the clones' own writes only; backup-pool's promises stay under its 75 % (tests/truenas-storage.py)
SNAPSHOT = re.compile(r"garage-hourly-\d{4}-\d{2}-\d{2}_\d{2}-\d{2}")
SAMPLES = 5
SAMPLE_BYTES = 64 * 1024 ** 2
CHECK_KEY = "garage-restore-check"
CHECK_ALIAS = "garage-restore-check-{}"   # a bucket's id prefix; only on the restored node


class Refused(Exception):
    pass


def die(message, code=1):
    print(f"garage-restore: {message}", file=sys.stderr)
    sys.exit(code)


def text(prop):
    """A dataset property's text as written. TrueNAS 25.10.7 answers `value` in upper case for some properties (a
    clone's origin: BACKUP-POOL/...@GARAGE-HOURLY-..., #765); `rawvalue` and `parsed` keep the case. A plain string is
    taken as it is."""
    if isinstance(prop, dict):
        for key in ("rawvalue", "parsed", "value"):
            if isinstance(prop.get(key), str) and prop[key] not in ("", "-"):
                return prop[key]
        return ""
    return prop if isinstance(prop, str) else ""


def guard(names):
    """Only the exercise's own datasets; the live ones and the replica by name, then anything else."""
    for name in names:
        if name.startswith(("fast-pool", REPLICA)) or name == "backup-pool/backups/garage":
            raise Refused(f"{name} is live data or the replica: the exercise only clones it")
        if name not in (PARENT, *CLONES.values()):
            raise Refused(f"{name} is not one of the exercise's datasets ({PARENT} and its three clones)")


def admin(url, token, endpoint, query=None, body=None):
    """Garage's admin API v2."""
    target = f"{url.rstrip('/')}/v2/{endpoint}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
    try:
        answer = http_json.request("GET" if body is None else "POST", target, body=body, auth=f"Bearer {token}", accept=None,
                                   timeout=30, headers={"Content-Type": "application/json"})
    except urllib.error.URLError as error:
        raise Refused(f"{endpoint}: {error.reason}") from None
    if answer.status >= 400:
        raise Refused(f"{endpoint}: HTTP {answer.status}")
    return answer.json(empty={}, invalid="raise")


def inventory(url, token):
    """Identity, layout, buckets, keys and grants of a Garage: ids, names, aliases, permissions and dates; no secret."""
    status = admin(url, token, "GetClusterStatus")
    layout = admin(url, token, "GetClusterLayout")
    buckets = {}
    for item in admin(url, token, "ListBuckets"):
        info = admin(url, token, "GetBucketInfo", {"id": item["id"]})
        buckets[item["id"]] = {
            "aliases": sorted(item.get("globalAliases") or []), "created": item.get("created"),
            "quotas": info.get("quotas") or {}, "objects": info.get("objects"), "bytes": info.get("bytes"),
            "grants": {k["accessKeyId"]: sorted(p for p, on in (k.get("permissions") or {}).items() if on)
                       for k in info.get("keys") or []}}
    keys = {k["id"]: {"name": k.get("name"), "created": k.get("created")} for k in admin(url, token, "ListKeys")}
    return {"nodes": sorted(n["id"] for n in status.get("nodes") or []), "layout_version": layout.get("version"),
            "roles": sorted((r["id"], r.get("zone"), r.get("capacity")) for r in layout.get("roles") or []),
            "buckets": buckets, "keys": keys}


def declared(config):
    """What the repository declares of Garage (services/garage/buckets.yaml): the reference after the loss of fast-pool,
    when no live Garage exists to compare with."""
    def quotas(bucket):
        quota = bucket.get("quota") or {}
        return {"maxSize": quota.get("max_size"), "maxObjects": quota.get("max_objects")} if quota else None
    return {"layout": {"zone": config["layout"]["zone"], "capacity": config["layout"]["capacity"]},
            "keys": sorted(config.get("keys") or {}),
            "buckets": {name: {"grants": {key: sorted(perms) for key, perms in ((b or {}).get("grants") or {}).items()},
                               "quotas": quotas(b or {})} for name, b in (config.get("buckets") or {}).items()}}


def when(value):
    """Unix seconds of a TrueNAS creation property (rawvalue: epoch seconds) or an ISO date (Garage)."""
    if isinstance(value, dict):
        value = value.get("rawvalue") if value.get("rawvalue") not in (None, "-") else value.get("parsed")
        if isinstance(value, dict) and "$date" in value:
            return value["$date"] / 1000
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and re.fullmatch(r"\d+", value):
        return float(value)
    if isinstance(value, str) and value:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    return None


def pick(session, wanted=None):
    """(snapshot name, creation) present on the three replicated datasets: the one asked for or the newest hourly. One
    query per dataset with an `=` filter (#793): with extra.properties, `in` makes the middleware list every snapshot
    of the NAS and filter afterwards (docs/reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks.md)."""
    found = []
    for dataset in (f"{REPLICA}/{c}" for c in CHILDREN):
        found += [s for s in session.call("pool.snapshot.query", [["dataset", "=", dataset]],
                                          {"select": ["dataset", "snapshot_name", "properties"], "extra": {"properties": ["creation"]}})
                  if s["dataset"] == dataset]
    names = {}
    for snapshot in found:
        names.setdefault(snapshot["snapshot_name"], {})[snapshot["dataset"].rsplit("/", 1)[1]] = when(
            (snapshot.get("properties") or {}).get("creation"))
    complete = {n: c for n, c in names.items() if set(c) == set(CHILDREN)}
    if wanted:
        if wanted not in complete:
            raise Refused(f"GARAGE_RESTORE_SNAPSHOT {wanted}: not on all three of {REPLICA}/{{{','.join(CHILDREN)}}}")
        name = wanted
    else:
        hourly = [n for n in complete if SNAPSHOT.fullmatch(n)]
        if not hourly:
            raise Refused(f"no garage-hourly snapshot on all three of {REPLICA}/{{{','.join(CHILDREN)}}}: has the "
                          "replication run (make truenas-storage-plan, the alert TrueNASReplicaStale)?")
        name = max(hourly, key=lambda n: max(complete[n].values()))
    stamps = set(complete[name].values())
    if len(stamps) != 1 or None in stamps:
        raise Refused(f"{name}: the three datasets' snapshots were not taken at one instant ({sorted(map(str, stamps))})")
    return name, stamps.pop()


def preflight(session):
    """Refused when an earlier run left datasets or shares: make runs it before it arms the cleanup, so that this
    refusal removes nothing (the leftovers may be another run's, still in use)."""
    present = {d["id"] for d in session.call("pool.dataset.query", [["id", "^", PARENT]], {"extra": {"flat": True, "properties": []}})}
    if present & {PARENT, *CLONES.values()}:
        raise Refused(f"{', '.join(sorted(present))} left from an earlier run: make garage-restore-cleanup GARAGE_RESTORE_APPROVED=yes")
    shares = [s for s in session.call("sharing.nfs.query") if s["path"].startswith(f"/mnt/{PARENT}")]
    if shares:
        raise Refused(f"NFS shares under /mnt/{PARENT} left from an earlier run: make garage-restore-cleanup GARAGE_RESTORE_APPROVED=yes")


def prepare(session, address, expected, wanted=None, margin_minutes=45, live=None):
    """Clones and shares; returns what the playbook and the check need: `expected` (declared()), `live` only with the
    optional comparison."""
    if not re.fullmatch(r"192\.168\.0\.24[1-4]", address):
        raise Refused(f"{address}: the clones are exported to a disposable VM (lab-disp-01..04, 192.168.0.241-244) only")
    preflight(session)
    name, created = pick(session, wanted)
    guard([PARENT, *CLONES.values()])
    session.call("pool.dataset.create", {"name": PARENT, "type": "FILESYSTEM", "quota": PARENT_QUOTA, "comments": MARKER})
    print(f"{PARENT}: created (quota 2 GiB)")
    for child, clone in CLONES.items():
        session.call("pool.snapshot.clone", {"snapshot": f"{REPLICA}/{child}@{name}", "dataset_dst": clone,
                                             "dataset_properties": {"readonly": "off"}})
        print(f"{clone}: cloned from {REPLICA}/{child}@{name}")
    for child, clone in CLONES.items():
        session.call("sharing.nfs.create", {"path": f"/mnt/{clone}", "hosts": [address], "networks": [], "ro": child != "data",
                                            "maproot_user": None, "maproot_group": None, "mapall_user": None,
                                            "mapall_group": None, "comment": MARKER, "enabled": True})
        print(f"/mnt/{clone}: exported to {address} only ({'read and write' if child == 'data' else 'read-only'})")
    target = datetime.datetime.fromtimestamp(created - margin_minutes * 60, datetime.timezone.utc)
    return {"snapshot": name, "snapshot_created": created, "paths": {c: f"/mnt/{v}" for c, v in CLONES.items()},
            "nas": "192.168.0.13", "pitr_target": target.strftime("%Y-%m-%d %H:%M:%S+00"), "declared": expected,
            "live": live}


def cleanup(session):
    """The exercise's shares, clones and parent, one by one; anything else is left alone. Returns 0 or 1."""
    leftover = 0
    for share in session.call("sharing.nfs.query"):
        if share["path"].startswith(f"/mnt/{PARENT}/") or share["path"] == f"/mnt/{PARENT}":
            if share.get("comment") != MARKER:
                print(f"nfs {share['path']}: not the exercise's (comment differs): left alone")
                leftover = 1
                continue
            session.call("sharing.nfs.delete", share["id"])
            print(f"nfs {share['path']}: removed")
    datasets = {d["id"]: d for d in session.call("pool.dataset.query", [["id", "^", PARENT]],
                                                  {"extra": {"flat": True, "properties": ["origin", "comments"]}})}
    for child, clone in CLONES.items():
        if clone not in datasets:
            continue
        origin = text(datasets[clone].get("origin"))
        if not origin.startswith(f"{REPLICA}/{child}@"):
            print(f"{clone}: its origin is {origin or 'none'}, not a snapshot of {REPLICA}/{child}: left alone")
            leftover = 1
            continue
        guard([clone])
        session.call("pool.dataset.delete", clone, {"recursive": False, "force": False})
        print(f"{clone}: removed (a clone of {origin}; the snapshot itself stays)")
    others = sorted(d for d in datasets if d.startswith(PARENT + "/") and d not in CLONES.values())
    for name in others:
        print(f"{name}: not one of the exercise's clones: left alone")
        leftover = 1
    if PARENT in datasets:
        entry = datasets[PARENT]
        comment = text(entry.get("comments") or (entry.get("user_properties") or {}).get("comments"))   # 25.10.7: the latter
        if comment != MARKER or others or leftover:
            print(f"{PARENT}: kept ({'not the exercise' if comment != MARKER else 'something is left under it'})")
            return 1
        guard([PARENT])
        session.call("pool.dataset.delete", PARENT, {"recursive": False, "force": False})
        print(f"{PARENT}: removed")
    return leftover


# The tag pool.snapshot.hold places (TrueNAS 25.10; the reference doc). The guard's own tag (homelab-iac-guard, on the
# newest copy) is not this one: a snapshot held only by the guard still gets this hold.
HOLD_TAG = "truenas"


def replica_snapshots(session):
    """{snapshot name: its hold tags} of the replica's top dataset (a recursive hold or release covers its children)."""
    found = session.call("pool.snapshot.query", [["dataset", "=", REPLICA]],
                         {"select": ["dataset", "snapshot_name", "holds"], "extra": {"holds": True}})
    return {s["snapshot_name"]: set(s.get("holds") or {}) for s in found if s.get("dataset") == REPLICA}


def hold(session):
    """A ZFS user hold (tag truenas) on every snapshot of the replica (and its children) that lacks it, whatever other
    tag it has (the guard's). Returns 0."""
    snapshots = replica_snapshots(session)
    if not snapshots:
        raise Refused(f"{REPLICA} holds no snapshot: nothing to protect (has the replication ever run?)")
    for name in sorted(n for n, tags in snapshots.items() if HOLD_TAG not in tags):
        session.call("pool.snapshot.hold", f"{REPLICA}@{name}", {"recursive": True})
        print(f"{REPLICA}@{name}: held (and its children's)")
    print(f"{REPLICA}: {len(snapshots)} snapshots held; they no longer expire and a forced receive cannot destroy them: "
          "the replication fails instead (TrueNASReplicationFailed). make garage-replica-release when it is over.")
    return 0


def release(session):
    """Every hold removed from every held snapshot of the replica (and its children): pool.snapshot.release drops every
    tag, the guard's included; the guard holds the newest copy again at its next run (within 5 minutes). Returns 0."""
    snapshots = replica_snapshots(session)
    for name in sorted(n for n, tags in snapshots.items() if tags):
        session.call("pool.snapshot.release", f"{REPLICA}@{name}", {"recursive": True})
        print(f"{REPLICA}@{name}: released (and its children's), every tag")
    print(f"{REPLICA}: no snapshot held; retention applies again (an expired one goes at the replication's next run). "
          "The guard's hold on the newest copy went too: the guard puts it back within 5 minutes, unless it is disabled "
          "(the guide's procedure before a rollback).")
    return 0


def lmdb_meta(head, offset):
    """(txnid, last page, page size) of the 64-bit LMDB meta page at `offset`, or None. Page header 16 bytes, then
    MDB_meta: magic, version, address, mapsize (24 bytes), dbs[2] of 48 bytes (the free DB's md_pad holds the page
    size), last_pg, txnid."""
    import struct
    if len(head) < offset + 152 or struct.unpack_from("<I", head, offset + 16)[0] != 0xBEEFC0DE:
        return None
    psize = struct.unpack_from("<I", head, offset + 40)[0]
    last_pg, txnid = struct.unpack_from("<QQ", head, offset + 136)
    return (txnid, last_pg, psize) if psize >= 512 and not psize & (psize - 1) else None


# The file of a metadata snapshot in its time-named directory, per engine (Garage's Engine::db_path; #796).
SNAPSHOT_FILE = {"lmdb": "db.lmdb", "sqlite": "db.sqlite"}


def lmdb_complete(path):
    """True when the LMDB file at `path` (a snapshot's db.lmdb) is at least as long as its newest meta page says
    ((last page + 1) x page size). Both copy modes of LMDB write the two meta pages first, so a copy cut short is
    shorter than its metas promise."""
    data = Path(path)
    if not data.is_file():
        return False
    with data.open("rb") as handle:
        head = handle.read(2 * 65536)
    first = lmdb_meta(head, 0)
    if first is None:
        return False
    metas = [first] + [m for m in [lmdb_meta(head, first[2])] if m and m[2] == first[2]]
    txnid, last_pg, psize = max(metas)
    return data.stat().st_size >= (last_pg + 1) * psize


def sqlite_complete(path):
    """True when the file is at least page count x page size long (the header's fields at 16 and 28)."""
    import struct
    if not Path(path).is_file():
        return False
    try:
        head = Path(path).read_bytes()[:100]
    except OSError:
        return False
    if len(head) < 100 or not head.startswith(b"SQLite format 3\0"):
        return False
    size, = struct.unpack_from(">H", head, 16)
    pages, = struct.unpack_from(">I", head, 28)
    size = 65536 if size == 1 else size
    return pages > 0 and Path(path).stat().st_size >= pages * size


def pick_metadata(directory, engine):
    """(name, skipped): the newest complete metadata snapshot of Garage in `directory` (its <time>/<SNAPSHOT_FILE>),
    and the incomplete newer ones."""
    names = sorted((n for n in os.listdir(directory) if re.match(r"\d{4}-\d{2}-\d{2}T", n)), reverse=True)
    skipped = []
    for name in names:
        path = Path(directory, name, SNAPSHOT_FILE[engine])
        if lmdb_complete(path) if engine == "lmdb" else sqlite_complete(path):
            return name, skipped
        skipped.append(name)
    raise Refused(f"no complete metadata snapshot in {directory} ({len(names)} found, all incomplete)")


def against_declared(restored, expected):
    """(name, ok, detail) of the restored node against the repository's declaration: identity and layout, declared
    buckets (alias, grants by key name, quota) and keys (name); what the restore holds beyond it is listed, not failed."""
    nodes, roles = restored["nodes"], [list(r) for r in restored["roles"]]
    layout = expected["layout"]
    results = [("node identity", len(nodes) == 1 and len(roles) == 1 and roles[0][0] == nodes[0],
                f"{len(nodes)} node(s), {len(roles)} role(s) in the restored layout: "
                + ("the node is its own layout's one role" if len(roles) == 1 and nodes and roles[0][0] == nodes[0]
                   else "not the node's own layout")),
               ("layout", len(roles) == 1 and roles[0][1:] == [layout["zone"], layout["capacity"]],
                f"version {restored['layout_version']}, zone and capacity "
                + ("as services/garage/buckets.yaml" if len(roles) == 1 and roles[0][1:] == [layout["zone"], layout["capacity"]]
                   else f"{roles[0][1:] if roles else None}, declared {[layout['zone'], layout['capacity']]}"))]
    names = {ident: key.get("name") for ident, key in restored["keys"].items()}
    for key in expected["keys"]:
        results.append((f"key {key}", key in names.values(), "restored (id and secret in the metadata)" if key in names.values()
                        else "declared, missing from the restore"))
    for ident, name in sorted(names.items(), key=lambda item: str(item[1])):
        if name not in expected["keys"]:
            results.append((f"key {name}", True, "in the restore, not in services/garage/buckets.yaml (listed only)"))
    by_alias = {alias: bucket for bucket in restored["buckets"].values() for alias in bucket["aliases"]}
    for name, want in sorted(expected["buckets"].items()):
        bucket = by_alias.get(name)
        if bucket is None:
            results.append((f"bucket {name}", False, "declared, missing from the restore"))
            continue
        grants = {names.get(ident, ident): sorted(perms) for ident, perms in bucket["grants"].items() if perms}
        quotas = {"maxSize": (bucket.get("quotas") or {}).get("maxSize"), "maxObjects": (bucket.get("quotas") or {}).get("maxObjects")}
        differ = (["grants"] if grants != want["grants"] else []) + (["quota"] if want["quotas"] and quotas != want["quotas"] else [])
        results.append((f"bucket {name}", not differ, f"differs from the file: {', '.join(differ)}" if differ
                        else "alias, grants" + (" and quota" if want["quotas"] else "") + " as services/garage/buckets.yaml"))
    for ident, bucket in sorted(restored["buckets"].items()):
        if not set(bucket["aliases"]) & set(expected["buckets"]):
            results.append((f"bucket {bucket['aliases'] or ident[:12]}", True, "in the restore, not in the file (listed only)"))
    return results


def statement(results, expected):
    """One RECOVERY line per kind of data (comment 1968 of #720): does what the replica holds suffice for it, by this
    run's results. (name, ok, detail); ok False only where the run showed it does not; the rows this check cannot
    show say where it is shown instead."""
    def ok(prefixes):
        found = [r for r in results if r[0].startswith(prefixes)]
        return bool(found) and all(r[1] for r in found)
    declared_buckets = tuple(f"bucket {name}" for name in expected["buckets"])
    assets = tuple(f"objects of {name}" for name in ("openproject-attachments", "penpot-assets"))
    md5 = [r for r in results if r[0] == "objects verified by MD5"]
    rows = [("object data", ok(("object ", "objects of")) and bool(md5) and md5[0][1],
             "sampled objects read whole from the restored data (size, MD5 against the ETag)"),
            ("object metadata", ok(("node identity", "layout")) and ok(declared_buckets),
             "the restored metadata database opens, names its node and lists every declared bucket"),
            ("bucket configuration", ok(declared_buckets), "aliases and quotas restored as declared (Git keeps the file too)"),
            ("access configuration", ok(declared_buckets) and ok(tuple(f"key {k}" for k in expected["keys"])),
             "keys (id and secret) and grants restored: consumers keep their credentials"),
            ("credentials and recovery material", None,
             "not needed from the replica: the node ran with a throwaway RPC secret and admin token; the values in the "
             "store keep tooling and scrape unchanged after a reinstallation; pgBackRest's passphrase and key come from "
             "/postgresql (store or recovery bundle), never from Garage"),
            ("application assets", ok(assets), "OpenProject's attachments and Penpot's assets read from the restore"),
            ("the PostgreSQL repository and its archived WAL", None,
             "shown by step 3 (GARAGE_RESTORE_POSTGRESQL=yes): a backup chosen from the restored repository and recovered "
             "to a point in time, which needs its archived WAL up to that time; without step 3, not shown")]
    prefix = {True: "suffices: ", False: "NOT SHOWN: ", None: "not this check: "}
    return [(f"RECOVERY {name}", good is not False, prefix[good] + why) for name, good, why in rows]


def compare(restored, live, snapshot_created):
    """(name, ok, detail) per check of identity, layout, buckets, keys and grants."""
    results = [("node identity", restored["nodes"] == live["nodes"], f"{len(restored['nodes'])} node(s)"),
               ("layout", restored["roles"] == live["roles"], f"version {restored['layout_version']} (live {live['layout_version']})")]

    def after_snapshot(item):
        stamp = when(item.get("created"))
        return stamp is not None and stamp > snapshot_created

    for kind in ("buckets", "keys"):
        mine, theirs = restored[kind], live[kind]
        for ident in sorted(set(theirs) - set(mine)):
            label = theirs[ident].get("aliases") or theirs[ident].get("name")
            results.append((f"{kind[:-1]} {label}", after_snapshot(theirs[ident]),
                            "live only, created after the snapshot" if after_snapshot(theirs[ident]) else "live only, older than the snapshot: missing from the restore"))
        for ident in sorted(set(mine) - set(theirs)):
            label = mine[ident].get("aliases") or mine[ident].get("name")
            results.append((f"{kind[:-1]} {label}", False, "in the restore only (deleted live since? say so in the record)"))
        for ident in sorted(set(mine) & set(theirs)):
            a, b = mine[ident], theirs[ident]
            label = a.get("aliases") or a.get("name")
            fields = ("aliases", "quotas", "grants") if kind == "buckets" else ("name",)
            differ = [f for f in fields if a.get(f) != b.get(f)]
            results.append((f"{kind[:-1]} {label}", not differ, f"differs: {', '.join(differ)}" if differ else "as live"))
    return results


def sample(s3, bucket, limit=SAMPLES, largest=SAMPLE_BYTES):
    """(key, ok, detail) for up to `limit` objects of at most `largest` bytes, spread over the first listing page."""
    import xml.etree.ElementTree as ElementTree
    root = ElementTree.fromstring(s3.request("GET", bucket, query={"list-type": "2", "max-keys": "1000"})[2])
    objects = []
    for item in root.iter():
        if item.tag.endswith("Contents"):
            fields = {child.tag.rsplit("}", 1)[-1]: child.text for child in item}
            objects.append((fields["Key"], int(fields["Size"]), (fields.get("ETag") or "").strip('"')))
    small = [o for o in objects if o[1] <= largest]
    chosen = small[:: max(1, len(small) // limit)][:limit]
    results = []
    for key, size, etag in chosen:
        body = s3.request("GET", bucket, key)[2]
        ok = len(body) == size
        detail = f"{size} bytes"
        md5 = "-" not in etag and bool(etag)
        if md5:
            ok = ok and hashlib.md5(body).hexdigest() == etag
            detail += ", MD5 = ETag" if ok else ", MD5 differs from the ETag"
        else:
            detail += ", uploaded in parts (size and a whole read: Garage checks each block's hash)"
        results.append((key, ok, detail, md5 and ok))
    return results, len(objects), len(objects) - len(small)


def read_buckets(call, s3, key_id, buckets):
    """(name, ok, detail) per sampled object and per bucket of the restored node, then the MD5 total. `call(endpoint,
    body=...)` is the restored node's admin API, `s3` its S3 API with the check's key `key_id`."""
    results = []
    verified = 0
    for bucket_id, bucket in sorted(buckets.items()):
        alias = bucket["aliases"][0] if bucket["aliases"] else CHECK_ALIAS.format(bucket_id[:12])
        if not bucket["aliases"]:
            # Only the restored node gets it (a throwaway): the bucket is then readable by name like the others.
            call("AddBucketAlias", body={"bucketId": bucket_id, "globalAlias": alias})
        call("AllowBucketKey", body={"bucketId": bucket_id, "accessKeyId": key_id,
                                     "permissions": {"read": True, "write": False, "owner": False}})
        try:
            objects, total, large = sample(s3, alias)
        except Exception as error:   # noqa: BLE001 - one bucket's failure is a result, not the end of the check
            results.append((f"objects of {alias}", False, f"{type(error).__name__}: {error}"))
            continue
        results += [(f"object {alias}/{key}", ok, detail) for key, ok, detail, _ in objects]
        verified += sum(1 for *_, md5 in objects if md5)
        counted = bucket.get("objects") or 0
        if total and not objects:
            ok, why = False, f"lists {total} objects and none could be read ({large} over 64 MiB)"
        elif not total and counted:
            ok, why = False, f"lists nothing while the restored bucket counts {counted} objects"
        else:
            ok, why = True, (f"{len(objects)} read of {total} listed{f', {large} over 64 MiB not read' if large else ''}"
                             if total else "empty, as the restored bucket counts")
        results.append((f"objects of {alias}", ok, why))
    results.append(("objects verified by MD5", verified > 0,
                    f"{verified}" if verified else "none: no object of the restore was compared with its checksum"))
    return results


def check(expected):
    url = os.environ.get("GARAGE_RESTORE_ADMIN_URL", "http://127.0.0.1:3903")
    token = os.environ["GARAGE_RESTORE_ADMIN_TOKEN"]
    restored = inventory(url, token)
    results = against_declared(restored, expected["declared"])
    if expected.get("live"):   # GARAGE_RESTORE_COMPARE_LIVE=yes: an extra comparison, never needed for a pass
        results += [(f"live: {name}", ok, detail) for name, ok, detail in compare(restored, expected["live"], expected["snapshot_created"])]
    import importlib.util
    spec = importlib.util.spec_from_file_location("garage_selftest", HERE / "garage-selftest.py")
    selftest = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(selftest)
    created = admin(url, token, "CreateKey", body={"name": CHECK_KEY})
    s3 = selftest.S3(os.environ.get("GARAGE_RESTORE_S3_URL", "http://127.0.0.1:3900"), "garage", created["accessKeyId"],
                     created["secretAccessKey"])
    results += read_buckets(lambda *a, **k: admin(url, token, *a, **k), s3, created["accessKeyId"], restored["buckets"])
    results += statement(results, expected["declared"])
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")
    return 0 if results and all(ok for _, ok, _ in results) else 1


def main(argv):
    try:
        if argv[:1] == ["guard"] and len(argv) > 1:
            guard(argv[1:])
            return 0
        if argv[:1] == ["check"] and len(argv) == 2:
            return check(json.loads(Path(argv[1]).read_text()))
        if argv[:1] == ["pick-metadata"] and len(argv) == 3 and argv[2] in ("lmdb", "sqlite"):
            name, skipped = pick_metadata(argv[1], argv[2])
            for other in skipped:
                print(f"garage-restore: metadata snapshot {other} is incomplete: skipped", file=sys.stderr)
            print(name)
            return 0
        if argv[:1] in (["prepare"], ["cleanup"], ["preflight"], ["hold"], ["release"]) and len(argv) in (1, 3):
            import truenas_session   # the controller only: the check on the VM needs neither TrueNAS nor PyYAML
            session = truenas_session.connect(die)
            try:
                if argv[0] == "cleanup" and len(argv) == 1:
                    return cleanup(session)
                if argv[0] == "preflight" and len(argv) == 1:
                    preflight(session)
                    return 0
                if argv[0] in ("hold", "release") and len(argv) == 1:
                    return hold(session) if argv[0] == "hold" else release(session)
                if argv[0] == "prepare" and len(argv) == 3:
                    import yaml
                    config = yaml.safe_load((HERE.parent / "services/garage/buckets.yaml").read_text())
                    live = None
                    if os.environ.get("GARAGE_RESTORE_COMPARE_LIVE") == "yes":
                        token = os.environ.get("GARAGE_ADMIN_TOKEN") or die("set GARAGE_ADMIN_TOKEN (store path /garage)")
                        live = inventory(os.environ.get("GARAGE_ADMIN_URL") or config["admin_url"], token)
                    out = Path(argv[2])
                    result = prepare(session, argv[1], declared(config), os.environ.get("GARAGE_RESTORE_SNAPSHOT") or None,
                                     int(os.environ.get("GARAGE_RESTORE_PITR_MARGIN") or 45), live)
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_text(json.dumps(result, indent=1) + "\n")
                    print(f"{out}: snapshot {result['snapshot']}, PostgreSQL target {result['pitr_target']}")
                    return 0
            finally:
                session.close()
    except Refused as error:
        die(str(error))
    die("usage: garage-restore.py guard <dataset>... | preflight | prepare <vm-address> <out> | check <inventory> | cleanup"
        " | pick-metadata <dir> lmdb|sqlite | hold | release", 2)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
