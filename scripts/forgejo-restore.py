#!/usr/bin/env python3
"""The restore exercise of Forgejo (#761, make forgejo-restore-exercise): backup-pool's copies, never the live Forgejo.

  forgejo-restore.py guard <dataset>...           refuses every dataset but the exercise's own
  forgejo-restore.py preflight                    refuses when an earlier run left clones or shares
  forgejo-restore.py survey                       read only: the facts prepare and the playbook depend on, as JSON with
                                                  allow-listed keys, and the refusals prepare would raise (#989)
  forgejo-restore.py prepare <vm-address> <out>   clones one night's copies on backup-pool, exports them to the
                                                  disposable VM only, writes <out> (JSON) for the playbook
  forgejo-restore.py check <inventory> <results>  on the disposable VM: the throwaway Forgejo, checked; <results>
                                                  (JSON: repository ids, head commits and counts, nothing secret)
  forgejo-restore.py results <results>            on the controller: step 2's results prove the check passed there
  forgejo-restore.py compare <results>            on the controller: the restored heads against the live Forgejo
                                                  (FORGEJO_TOKEN, read-only GET requests)
  forgejo-restore.py cleanup                      removes the exercise's NFS shares and clones; nothing else
  forgejo-restore.py app-ini <inventory> <root>   on the VM, as the files' owner: the path in the container of the
                                                  one app.ini the data holds (<root>/data is the clone's mount)
  forgejo-restore.py run-user <root>              on the VM, as the files' owner: that app.ini's RUN_USER, or
                                                  nothing when it sets none (the container's USER, #819 run 7)
  forgejo-restore.py ssh-settings <root>          on the VM, as the files' owner, before the start: that app.ini's
                                                  SSH booleans, as JSON (the doctor's authorized_keys check, run 10)

What it touches. On TrueNAS (TRUENAS_API_KEY): it creates backup-pool/forgejo-restore (quota 4 GiB, its comment the
MARKER) and clones into it one night's copies, D (FORGEJO_RESTORE_DATE, YYYY-MM-DD, or the newest night all three
hold): data and repos from the replicas' forgejo-daily-D_00-30 snapshots (services/truenas/storage.yaml, replications
forgejo-data-to-backup-pool and forgejo-repos-to-backup-pool), dump from database-dump@forgejo-dump-daily-D_00-45,
which holds the pg_dump written at 00:15 that night. The database is restored from that dump, the consistent copy;
the replica of PostgreSQL's files (crash-consistent) is the fallback and is not rehearsed here. The dump's clone is
given to uid 568 (filesystem.setperm on the clone only: the dump dataset and its snapshot stay root's 0700), so that
root squashing can stay on. Each clone takes its origin replica's acltype and aclmode, read at prepare time (a clone
inherits from the parent, POSIX, not its origin's received properties: the copy's NFSv4 ACL would not be evaluated,
#819); a value ZFS does not know is refused before anything is created. The data clone is the exception: its replica
does not carry the live dataset's ACL type (it inherits POSIX), so when the two differ the clone is given the live
dataset's (read from it, nothing else), as a restore must do by hand, and a NOTE says so (data_clone_acl, #819 run 9). Each clone is exported by NFS to <vm-address> alone,
the VM's root mapped to the files' owner (maproot: TrueNAS's account and group of uid 568, read at prepare time;
the export keeps root squashing, with anonuid and anongid 568): the container runtime resolves a nested mount's
destination (the repositories' clone inside the data clone) as root, which a squashed root, nobody, cannot traverse
(#819 run 5). Root on that VM gets on the three clones what the throwaway Forgejo gets, nothing more; group 0 stays
squashed, and no production share or dataset is touched. Data and repos read
and write (Forgejo writes as it starts; the writes stay in the clone), dump read-only. No production export is
widened. Live, it reads only the Forgejo app's container images and mount table (app.query): the same versions, the
same layout; a host path under /mnt that the copies do not hold (PostgreSQL's files excepted) is refused, except
the Forgejo container's temporary space (temporary_space: a Docker volume of the app mounted only under /tmp/), which
is not part of the copies and is given to the throwaway Forgejo empty, at the same destinations (#819). It also reads
TrueNAS's time zone (system.general.config) and the dump's modification time in its clone (filesystem.stat): a dump
not written between 00:15 and 00:45 of night D is an older night's, and is refused. A clone pins its origin snapshot
until the cleanup.

survey (#989, the investigation of #984) makes no write call. It reads, for the live datasets, the three replicas and
backup-pool (what the restore parent inherits), acltype, aclmode and aclinherit with their sources; for each dataset's
mountpoint but backup-pool, its owner, group and mode (filesystem.stat), its ACL type, whether that ACL is trivial and
how many entries it has (filesystem.getacl), and its first level counted by type, owner, group, mode and ACL, never
named (an owner directory's name is an account's); the app's containers, images and mounts (app.query) and only the
run_as values of its configuration (app.config: the rest holds passwords); TrueNAS's account of uid 568, the newest
night all three copies hold, the time zone, leftovers of an earlier run; and every refusal prepare would raise on
those reads. Everything passes through SURVEY_KEYS: an unknown key is dropped, a value of another type too, and a
string holding an IPv4 address is replaced. The lead runs it at the assignment of recovery work (make
forgejo-restore-survey) and keeps the document under .local/forgejo-restore/survey.json; prepare then compares the
live facts with it before it creates anything and prints one NOTE per difference ("NOTE survey drift: ..."): a note,
never a refusal, prepare's own checks refuse what they refuse.

cleanup deletes, one by one and never recursively, the NFS shares whose comment is the MARKER under
/mnt/backup-pool/forgejo-restore/, each clone whose origin is a snapshot of its own source, then the parent when its
comment is the MARKER. What is absent is skipped; anything else is reported and left alone.

check (on the VM as root; standard library; docker): Forgejo and PostgreSQL as the playbook started them, on an
internal Docker network (no route out: no webhook, mirror, mail or sign-in provider is reached), reached at the
container's address. Checks, one line each: the database restored from the dump, read in PostgreSQL before Forgejo is
asked anything (tables, accounts, repositories); started (healthz, waited for while the container runs: an exited
container ends the wait, and a Forgejo that does not answer is reported with the container's state, exit code and
restarts, and the tail of its log kept, redacted and bounded, beside the results: keep_start_log, #819 run 6) and its
version; Forgejo's own doctor, judged by its report (an ERROR exits 0), the titles of its checks that did not pass
named and their lines kept, redacted and bounded, beside the results (doctor_line, #819 run 8); the data root writable by
the application's user (data_root_probe, run 9); the local administrator restored (an active, local, administrator
account); a throwaway local account signs in (basic authentication against the API: the restored password hashing and
secrets work); every repository of the database answers: one with commits with its default branch's head and commit
count read from Git, an empty one from the database alone (Forgejo does not open Git for it; counted apart, #819 run 8) (the branch table
is compared and a difference is reported apart: a push between the dump at 00:15 and the snapshots at 00:30 is in
Git only); up to SAMPLES repositories cloned over HTTP and checked with git fsck, their counts equal; a sample of LFS
objects (sha256 and size), of release assets and of issue attachments downloaded (size); SSH host keys present in the
data; the database and the repositories' copy of the same night agree both ways (#819: every repository row has its
bare repository in the repositories' clone, under the lower-cased name Forgejo opens, and every bare repository there
has its row, a wiki directory counting with its repository's row; each row without its directory described by
missing_rows, its names kept beside the results only). Then one
RECOVERY line per kind of data, and one for the consistency of the dump with the file copies. Every independent check
is reported in one run (#989): a throwaway account that cannot be created or sign in skips only what needs the API (the
repositories' answers, clones, LFS, attachments), an error inside a check is that check's FAIL line, and a Forgejo that
does not start still has its database checked and, while its container runs, its files; a check that did not run is
never "restored". No name of a repository
or account is printed: repositories by id, directories without a row only counted.
"""
import base64
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
POOL = "backup-pool"
# services/truenas/storage.yaml (tests/forgejo-restore.py compares): the replicas and the dump's dataset.
SOURCES = {"data": "backup-pool/backups/forgejo/fast-pool-apps-forgejo-data",
           "repos": "backup-pool/backups/forgejo/tank-forgejo_repos",
           "dump": "backup-pool/backups/forgejo/database-dump"}
LIVE = {"data": "/mnt/fast-pool/apps/forgejo/data", "repos": "/mnt/tank/forgejo_repos"}   # what the app mounts
# The live dataset behind the data mount, read (pool.dataset.query) for its ACL type and mode only (#819 run 9).
LIVE_DATA_DATASET = "fast-pool/apps/forgejo/data"
LIVE_REPOS_DATASET = "tank/forgejo_repos"   # behind LIVE["repos"]: read by the survey only
# PostgreSQL's files: replicated, restored from the dump instead (not mapped). Any other host path under /mnt (an
# ix-volume holding configuration or custom files) is refused: the copies would not hold it.
POSTGRES_LIVE = "/mnt/fast-pool/apps/forgejo/postgres"
# The dump runs at 00:15 (storage.yaml `dumps`) and the snapshot that holds it is taken at 00:45, both in TrueNAS's
# time zone: the dump in night D's snapshot must have been written between the two, or it is an older night's.
DUMP_WINDOW = ((0, 15), (0, 45))
SCHEMAS = {"data": "forgejo-daily-{}_00-30", "repos": "forgejo-daily-{}_00-30", "dump": "forgejo-dump-daily-{}_00-45"}
PARENT = "backup-pool/forgejo-restore"
CLONES = {name: f"{PARENT}/{name}" for name in SOURCES}
MARKER = "forgejo-restore-exercise (#761): throwaway, removed by make forgejo-restore-cleanup"
PARENT_QUOTA = 4 * 1024 ** 3   # the clones' own writes only (Forgejo's start, sessions, migrations of the copy)
APPS_UID = 568
# The ACL properties a clone takes from its origin (#819, run 3): a clone inherits from PARENT (POSIX), not its origin's
# received properties, so the copy's NFSv4 ACL would not be evaluated in it. The values ZFS knows; anything else is
# refused.
ACL_PROPERTIES = {"acltype": ("nfsv4", "posix", "off"), "aclmode": ("discard", "groupmask", "passthrough", "restricted")}
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
DISPOSABLE = re.compile(r"192\.168\.0\.24[1-4]")
SAMPLES = 3
CLONE_LIMIT = 512 * 1024 ** 2   # a sampled clone's size at most (repository size, bytes)
START_SECONDS = 900             # how long the check waits for the restored Forgejo's health check
# The kept log of a Forgejo that did not start (#819 run 6): its last lines, each line cut, the whole bounded.
START_LOG_LINES, START_LOG_WIDTH, START_LOG_BYTES = 200, 300, 32 * 1024
DUMP = "forgejo.dump"

# --- the survey (#989) -------------------------------------------------------------------------------------------
# The datasets it reads, by role: the live ones the app mounts, the replicas the clones come from, and backup-pool,
# whose properties a dataset created under it (the restore parent) inherits. backup-pool: properties only.
SURVEY_DATASETS = {"live-data": LIVE_DATA_DATASET, "live-repos": LIVE_REPOS_DATASET, "replica-data": SOURCES["data"],
                   "replica-repos": SOURCES["repos"], "replica-dump": SOURCES["dump"], "pool": POOL}
SURVEY_PROPERTIES = ["aclinherit", "aclmode", "acltype"]
# The allow-list: a dict names the keys kept (anything else is dropped), a one-item list the shape of each item, a type
# the only kind of value kept (bool is not an int here). A string is cut to SURVEY_TEXT characters.
_PROPERTY = {"value": str, "source": str}
_ENTRY = {"type": str, "uid": int, "gid": int, "mode": str, "acl": bool, "is_mountpoint": bool}
_DATASET = {"dataset": str, "error": str,
            "properties": {name: _PROPERTY for name in SURVEY_PROPERTIES},
            "root": {**_ENTRY, "error": str},
            "acl": {"acltype": str, "trivial": bool, "entries": int, "error": str},
            "first_level": {"total": int, "groups": [{**_ENTRY, "count": int}], "error": str}}
SURVEY_KEYS = {
    "survey": int, "surveyed": str,
    "datasets": {role: _DATASET for role in SURVEY_DATASETS},
    "app": {"error": str, "layout": str,
            "containers": [{"service": str, "image": str, "state": str}],
            "mounts": [{"container": str, "type": str, "source": str, "destination": str}],
            "run_as": [{"key": str, "value": int}]},
    "account": {"uid": int, "username": str, "group": str, "gid": int, "error": str},
    "nights": {"newest": str, "error": str},
    "timezone": str, "leftovers": str, "data_clone_set_by_hand": bool,
    "refusals": [str]}
SURVEY_TEXT = 400
SURVEY_ADDRESS = re.compile(r"(?<![0-9.])[0-9]{1,3}(?:\.[0-9]{1,3}){3}(?![0-9]|\.[0-9])")   # four parts, not five
SURVEY_VOLATILE = ("surveyed", "nights")   # not compared by prepare: they change every day
SURVEY_FILE = HERE.parent / ".local/forgejo-restore/survey.json"   # where the lead keeps it (FORGEJO_RESTORE_SURVEY)


class Refused(Exception):
    pass


def die(message, code=1):
    print(f"forgejo-restore: {message}", file=sys.stderr)
    sys.exit(code)


def text(prop):
    """A dataset property's text as written. TrueNAS 25.10.7 answers `value` in upper case for some properties (the
    origin of a clone, #765); `rawvalue` and `parsed` keep the case. A plain string is taken as it is."""
    if isinstance(prop, dict):
        for key in ("rawvalue", "parsed", "value"):
            if isinstance(prop.get(key), str) and prop[key] not in ("", "-"):
                return prop[key]
        return ""
    return prop if isinstance(prop, str) else ""


def guard(names):
    """Only the exercise's own datasets: live data and the copies by name, then anything else."""
    for name in names:
        if name.startswith(("fast-pool", "tank", "backup-pool/backups")):
            raise Refused(f"{name} is live data or a copy: the exercise only clones it")
        if name not in (PARENT, *CLONES.values()):
            raise Refused(f"{name} is not one of the exercise's datasets ({PARENT} and its three clones)")


# --- controller: TrueNAS -------------------------------------------------------------------------------------------

def pick(session, wanted=None):
    """The night D whose three snapshots exist (the one asked for, or the newest): {name: snapshot name}, D."""
    found = {}
    for name, dataset in SOURCES.items():
        found[name] = {s["snapshot_name"] for s in session.call("pool.snapshot.query", [["dataset", "=", dataset]],
                                                                 {"select": ["dataset", "snapshot_name"]}) if s["dataset"] == dataset}
    nights = set.intersection(*({m.group(1) for n in found[k] if (m := re.fullmatch(SCHEMAS[k].format(r"(\d{4}-\d{2}-\d{2})"), n))}
                                for k in SOURCES))
    if wanted:
        if not DATE.fullmatch(wanted) or wanted not in nights:
            raise Refused(f"FORGEJO_RESTORE_DATE {wanted}: not a night all three copies hold ({', '.join(sorted(nights)[-5:]) or 'none'})")
        night = wanted
    elif not nights:
        raise Refused("no night with all three copies (forgejo-daily on both replicas, forgejo-dump-daily on the dump): have "
                      "the replications and the dump run (make truenas-storage-plan, TrueNASReplicaStale, TrueNASDatabaseDumpStale)?")
    else:
        night = max(nights)
    return {k: SCHEMAS[k].format(night) for k in SOURCES}, night


def preflight(session):
    present = {d["id"] for d in session.call("pool.dataset.query", [["id", "^", PARENT]], {"extra": {"flat": True, "properties": []}})}
    if present & {PARENT, *CLONES.values()}:
        raise Refused(f"{', '.join(sorted(present))} left from an earlier run: make forgejo-restore-cleanup FORGEJO_RESTORE_APPROVED=yes")
    if [s for s in session.call("sharing.nfs.query") if s["path"].startswith(f"/mnt/{PARENT}")]:
        raise Refused(f"NFS shares under /mnt/{PARENT} left from an earlier run: make forgejo-restore-cleanup FORGEJO_RESTORE_APPROVED=yes")


def layout(session):
    """The live app's images and the mounts of its Forgejo container mapped onto the clones: what the playbook runs."""
    apps = session.call("app.query", [["name", "=", "forgejo"]])
    if len(apps) != 1:
        raise Refused("no TrueNAS app forgejo: the exercise takes its images and mounts from it")
    workloads = apps[0].get("active_workloads") or {}
    images = {c.get("service_name"): c.get("image") for c in workloads.get("container_details") or []}
    if not images.get("forgejo") or not images.get("postgres"):
        raise Refused(f"the app's containers are {sorted(k for k in images if k)}: forgejo and postgres expected, running")
    for image in (images["forgejo"], images["postgres"]):
        if not re.fullmatch(r"[a-z0-9.-]+(/[a-z0-9._-]+)+:[A-Za-z0-9._-]+(@sha256:[0-9a-f]{64})?|[a-z0-9._-]+:[A-Za-z0-9._-]+(@sha256:[0-9a-f]{64})?", image):
            raise Refused(f"image {image!r}: not a name with a tag")
    temporary = temporary_space(workloads)
    mounts = []
    for volume in workloads.get("volumes") or []:
        source, destination = str(volume.get("source") or ""), str(volume.get("destination") or "")
        if source in temporary and volume.get("type") == "volume":
            continue  # the Forgejo container's temporary space (temporary_space): not restored, an empty one instead
        mapped = False
        for name, live in LIVE.items():
            if source == live or source.startswith(live + "/"):
                if not re.fullmatch(r"/[A-Za-z0-9._/-]+", destination) or ".." in destination.split("/"):
                    raise Refused(f"mount destination {destination!r}: not a plain absolute path")
                mounts.append({"clone": name, "subpath": source[len(live):].lstrip("/"), "destination": destination})
                mapped = True
        if not mapped and source.startswith("/mnt/") and not (source == POSTGRES_LIVE or source.startswith(POSTGRES_LIVE + "/")):
            raise Refused(f"the app mounts a host path the copies do not hold, at {destination!r}: neither the data, the "
                          "repositories nor PostgreSQL's files (an ix-volume?): back it up first, then map it here")
    if {m["clone"] for m in mounts} != {"data", "repos"}:
        raise Refused(f"the app mounts {sorted({m['clone'] for m in mounts})} of {sorted(LIVE)}: the exercise maps both")
    if any(m["destination"] in ("/", "/etc", "/usr", "/bin") for m in mounts):
        raise Refused("a mount over a system directory")
    return ({"forgejo": images["forgejo"], "postgres": images["postgres"]}, sorted(mounts, key=lambda m: m["destination"]),
            sorted({d for destinations in temporary.values() for d in destinations}))


def temporary_space(workloads):
    """The sources of the Forgejo container's temporary space: {source: its destinations there}. A source counts when the
    Forgejo container (container_details[].volume_mounts of the service forgejo, as TrueNAS reports it) mounts it only
    as type volume (a Docker volume of the app, not a host path) and only at plain paths under /tmp/, and the postgres
    container does not mount it. Another container of the app may mount it too: the catalog app's exited permissions
    container gives the volume to Forgejo's user under /mnt/permission/. Every entry of the app's volumes with that
    source must be one of those containers' own mounts. Nothing else is excepted: a volume elsewhere in the Forgejo
    container, a bind, a container without its mount list stay refused by layout (#819, the first run)."""
    details = workloads.get("container_details") or []
    own = {}   # (source, destination) -> the services that mount it
    for container in details:
        for mount in container.get("volume_mounts") or []:
            own.setdefault((str(mount.get("source") or ""), str(mount.get("destination") or "")), set()).add(
                (container.get("service_name"), mount.get("type")))
    forgejo = [m for c in details if c.get("service_name") == "forgejo" for m in c.get("volume_mounts") or []]
    temporary = {}
    for source in {str(m.get("source") or "") for m in forgejo if m.get("type") == "volume"}:
        if not source.startswith("/"):
            continue
        at = [(m.get("type"), str(m.get("destination") or "")) for m in forgejo if str(m.get("source") or "") == source]
        if any(kind != "volume" or not re.fullmatch(r"/tmp/[A-Za-z0-9._/-]+", d) or ".." in d.split("/") for kind, d in at):
            continue
        users = {service for (s, _), services in own.items() if s == source for service, _ in services}
        listed = [v for v in workloads.get("volumes") or [] if str(v.get("source") or "") == source]
        if "postgres" in users or any((source, str(v.get("destination") or "")) not in own for v in listed):
            continue
        temporary[source] = sorted(d for _, d in at)
    return temporary


def owner_account(session, uid=APPS_UID):
    """TrueNAS's account and group of the files' owner (uid 568, the apps account), the clones' shares' maproot (#819
    run 5). Exactly one account with that uid, its group neither gid 0 (squashed group 0 would then stay 0 and open
    the root-owned roots) nor missing; read before anything is created."""
    found = [u for u in session.call("user.query", [["uid", "=", uid]]) if u.get("uid") == uid]
    if len(found) != 1:
        raise Refused(f"{len(found)} TrueNAS accounts with uid {uid}: the clones' shares cannot map the VM's root to the files' owner")
    group = found[0].get("group") or {}
    if not found[0].get("username") or not group.get("bsdgrp_group") or group.get("bsdgrp_gid") in (None, 0):
        raise Refused(f"the TrueNAS account of uid {uid} has no name or a group that is missing or gid 0: the clones' shares "
                      "cannot map the VM's root to the files' owner")
    return found[0]["username"], group["bsdgrp_group"], group["bsdgrp_gid"]


def origin_acl(session, dataset):
    """A dataset's acltype and aclmode, as ZFS writes them (lower case), read at prepare time: the origin replica's,
    so that the clone behaves as the copy would after a restore, and the live data dataset's (data_clone_acl). A value
    outside ACL_PROPERTIES is refused."""
    found = session.call("pool.dataset.query", [["id", "=", dataset]],
                         {"extra": {"flat": True, "retrieve_children": False, "properties": sorted(ACL_PROPERTIES)}})
    if len(found) != 1:
        raise Refused(f"{dataset}: not found, its ACL type cannot be read")
    acl = {}
    for name, known in ACL_PROPERTIES.items():
        value = text(found[0].get(name)).lower()
        if value not in known:
            raise Refused(f"{dataset}: {name} {value or 'unreadable'!r} is none of {', '.join(known)}: the clone would not "
                          "evaluate its ACL as the copy does")
        acl[name] = value
    return acl


def allowed(value, keys):
    """value reduced to SURVEY_KEYS' shape `keys`: unknown keys and values of another kind dropped (None), strings cut
    and an IPv4 address in one replaced: nothing the allow-list does not name reaches the output."""
    if isinstance(keys, dict):
        if not isinstance(value, dict):
            return None
        kept = {k: allowed(value[k], keys[k]) for k in keys if k in value}
        return {k: v for k, v in kept.items() if v is not None}
    if isinstance(keys, list):
        return [v for v in (allowed(item, keys[0]) for item in value) if v is not None] if isinstance(value, list) else None
    if keys is int:
        return value if isinstance(value, int) and not isinstance(value, bool) else None
    if keys is str:
        return SURVEY_ADDRESS.sub("(an address)", value)[:SURVEY_TEXT] if isinstance(value, str) else None
    return value if isinstance(value, keys) else None


def _failure(error):
    """What the survey keeps of a failed read: the kind of error and, for a refusal, its text (prepare's own words)."""
    return str(error) if isinstance(error, Refused) else type(error).__name__


def _entry(item):
    return {"type": item.get("type"), "uid": item.get("uid"), "gid": item.get("gid"),
            "mode": f"{item['mode'] & 0o7777:04o}" if isinstance(item.get("mode"), int) else None,
            "acl": item.get("acl"), "is_mountpoint": item.get("is_mountpoint")}


def survey_dataset(session, role, name):
    """One dataset's part of the survey: its ACL properties with their sources and, but for backup-pool, its
    mountpoint's owner, mode and ACL and its first level counted (never named)."""
    facts = {"dataset": name}
    try:
        found = [d for d in session.call("pool.dataset.query", [["id", "=", name]],
                                         {"extra": {"flat": True, "retrieve_children": False, "properties": SURVEY_PROPERTIES}})
                 if d.get("id") == name]
        if len(found) != 1:
            facts["error"] = f"{len(found)} datasets answered"
        else:
            facts["properties"] = {p: {"value": text(found[0].get(p)).lower(), "source": str((found[0].get(p) or {}).get("source") or "")}
                                   for p in SURVEY_PROPERTIES if isinstance(found[0].get(p), dict)}
    except Exception as error:   # a read that fails is a fact of the survey, never its end
        facts["error"] = _failure(error)
    if role == "pool":
        return facts
    path = f"/mnt/{name}"
    try:
        facts["root"] = _entry(session.call("filesystem.stat", path))
    except Exception as error:
        facts["root"] = {"error": _failure(error)}
    try:
        acl = session.call("filesystem.getacl", path, True, False)
        facts["acl"] = {"acltype": acl.get("acltype"), "trivial": acl.get("trivial"), "entries": len(acl.get("acl") or [])}
    except Exception as error:
        facts["acl"] = {"error": _failure(error)}
    try:
        groups = {}
        entries = session.call("filesystem.listdir", path, [], {})
        for item in entries:
            key = json.dumps(_entry(item), sort_keys=True)
            groups[key] = groups.get(key, 0) + 1
        facts["first_level"] = {"total": len(entries),
                                "groups": [{**json.loads(k), "count": n} for k, n in sorted(groups.items())]}
    except Exception as error:
        facts["first_level"] = {"error": _failure(error)}
    return facts


def run_as_values(config, path=()):
    """The run_as user and group of the app's configuration (app.config), [{key, value}], nothing else of it: the
    configuration holds the database's password. A key that is not a plain name is not followed."""
    found = []
    if isinstance(config, dict):
        for key, value in sorted(config.items(), key=lambda kv: str(kv[0])):
            if not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,40}", key):
                continue
            if path[-1:] == ("run_as",) and key in ("user", "group") and isinstance(value, int) and not isinstance(value, bool):
                found.append({"key": ".".join((*path, key)), "value": value})
            elif len(path) < 4:
                found += run_as_values(value, (*path, key))
    return found


def survey(session):
    """The survey document (#989): read only, then reduced to SURVEY_KEYS."""
    doc = {"survey": 1, "surveyed": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"), "refusals": []}

    def attempt(what, read):
        try:
            return read()
        except Refused as error:
            doc["refusals"].append(f"{what}: {error}")
            return error
        except Exception as error:
            doc["refusals"].append(f"{what}: {type(error).__name__}")
            return error
    doc["datasets"] = {role: survey_dataset(session, role, name) for role, name in SURVEY_DATASETS.items()}
    app = {}
    apps = attempt("app.query", lambda: session.call("app.query", [["name", "=", "forgejo"]]))
    if isinstance(apps, list) and len(apps) == 1:
        details = (apps[0].get("active_workloads") or {}).get("container_details") or []
        app["containers"] = [{"service": c.get("service_name"), "image": c.get("image"), "state": c.get("state")} for c in details]
        app["mounts"] = sorted(({"container": c.get("service_name"), "type": m.get("type"), "source": m.get("source"),
                                 "destination": m.get("destination")} for c in details for m in c.get("volume_mounts") or []),
                               key=lambda m: json.dumps(m, sort_keys=True, default=str))
    elif isinstance(apps, list):
        app["error"] = f"{len(apps)} apps named forgejo"
    laid = attempt("layout", lambda: layout(session))
    app["layout"] = "as prepare maps it" if isinstance(laid, tuple) else _failure(laid)
    config = attempt("app.config", lambda: session.call("app.config", "forgejo"))
    if not isinstance(config, Exception):
        app["run_as"] = run_as_values(config)
    doc["app"] = app
    account = attempt("account", lambda: owner_account(session))
    doc["account"] = ({"uid": APPS_UID, "username": account[0], "group": account[1], "gid": account[2]}
                      if isinstance(account, tuple) else {"error": _failure(account)})
    nights = attempt("nights", lambda: pick(session))
    doc["nights"] = {"newest": nights[1]} if isinstance(nights, tuple) else {"error": _failure(nights)}
    general = attempt("time zone", lambda: session.call("system.general.config"))
    if isinstance(general, dict):
        doc["timezone"] = general.get("timezone")
    left = attempt("leftovers", lambda: preflight(session))
    doc["leftovers"] = "none" if left is None else _failure(left)
    acls = {}
    for role in ("replica-data", "replica-repos", "replica-dump", "live-data"):
        read = attempt(f"{role} ACL", lambda name=SURVEY_DATASETS[role]: origin_acl(session, name))
        if isinstance(read, dict):
            acls[role] = read
    if "replica-data" in acls and "live-data" in acls:
        doc["data_clone_set_by_hand"] = acls["replica-data"] != acls["live-data"]
    return allowed(doc, SURVEY_KEYS)


def flattened(value, path=""):
    """{dotted path: leaf} of a survey document, lists by position."""
    if isinstance(value, dict):
        return {k: v for key, item in value.items() for k, v in flattened(item, f"{path}.{key}" if path else key).items()}
    if isinstance(value, list):
        return {k: v for i, item in enumerate(value) for k, v in flattened(item, f"{path}[{i}]").items()}
    return {path: value}


def survey_drift(recorded, live, limit=20):
    """prepare's comparison of the live facts with the recorded survey (#989): one NOTE per difference, at most
    `limit`, then how many more; the volatile keys (the date, the newest night) left out. A note, never a refusal.
    Returns the number of differences."""
    if not isinstance(recorded, dict) or recorded.get("survey") != 1:
        print("NOTE survey: the recorded document is not a survey (format 1): not compared")
        return 0
    old, new = (flattened({k: v for k, v in allowed(d, SURVEY_KEYS).items() if k not in SURVEY_VOLATILE})
                for d in (recorded, live))
    changed = sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
    for key in changed[:limit]:
        print(f"NOTE survey drift: {key}: recorded {json.dumps(old.get(key))}, live {json.dumps(new.get(key))}")
    if len(changed) > limit:
        print(f"NOTE survey drift: {len(changed) - limit} more differences (make forgejo-restore-survey shows them all)")
    print(f"NOTE survey: the live facts against the survey of {recorded.get('surveyed') or 'an unknown day'}: "
          + (f"{len(changed)} differences (above): the exercise was written for the recorded ones" if changed else "as recorded"))
    return len(changed)


def prepare(session, address, wanted=None, wait=None, recorded=None):
    if not DISPOSABLE.fullmatch(address):
        raise Refused(f"{address}: the clones are exported to a disposable VM (lab-disp-01..04, 192.168.0.241-244) only")
    preflight(session)
    images, mounts, temporary = layout(session)
    snapshots, night = pick(session, wanted)
    guard([PARENT, *CLONES.values()])
    acls = {name: origin_acl(session, SOURCES[name]) for name in CLONES}
    data_acl = data_clone_acl(acls["data"], origin_acl(session, LIVE_DATA_DATASET))
    acls["data"] = data_acl["clone"]
    account, group, gid = owner_account(session)
    if recorded is not None:   # the lead's survey (#989): compared before anything is created, a note only
        survey_drift(recorded, survey(session))
    session.call("pool.dataset.create", {"name": PARENT, "type": "FILESYSTEM", "quota": PARENT_QUOTA, "comments": MARKER})
    print(f"{PARENT}: created (quota 4 GiB)")
    for name, clone in CLONES.items():
        session.call("pool.snapshot.clone", {"snapshot": f"{SOURCES[name]}@{snapshots[name]}", "dataset_dst": clone,
                                             "dataset_properties": {"readonly": "off", **acls[name]}})
        by_hand = name == "data" and data_acl["set_by_hand"]
        print(f"{clone}: cloned from {SOURCES[name]}@{snapshots[name]} (acltype {acls[name]['acltype']}, aclmode "
              f"{acls[name]['aclmode']}, {'as the live dataset, set by hand' if by_hand else 'as its origin'})")
    times = dump_of_the_night(session, night)
    guard([CLONES["dump"]])
    job = session.call("filesystem.setperm", {"path": f"/mnt/{CLONES['dump']}", "uid": APPS_UID, "gid": APPS_UID, "mode": "700",
                                              "options": {"recursive": True, "traverse": False, "stripacl": False}})
    (wait or (lambda s, j, what, minutes: None))(session, job, f"the owner of /mnt/{CLONES['dump']}", 5)
    print(f"/mnt/{CLONES['dump']}: given to uid {APPS_UID} (the clone only)")
    for name, clone in CLONES.items():
        session.call("sharing.nfs.create", {"path": f"/mnt/{clone}", "hosts": [address], "networks": [], "ro": name == "dump",
                                            "maproot_user": account, "maproot_group": group, "mapall_user": None,
                                            "mapall_group": None, "comment": MARKER, "enabled": True})
        print(f"/mnt/{clone}: exported to {address} only ({'read-only' if name == 'dump' else 'read and write'}; its root "
              f"mapped to uid {APPS_UID}, gid {gid}, the files' owner, as the nested mount needs)")
    # run_as: the user the throwaway Forgejo, pg_restore and the owner's reads run as on the VM: the files' owner and
    # its account's group, as the live app runs (568:568, #819 run 7), not the files' group 0, which the shares squash.
    return {"night": night, "snapshots": snapshots, "paths": {k: f"/mnt/{v}" for k, v in CLONES.items()}, "nas": "192.168.0.13",
            "images": images, "mounts": mounts, "temporary": temporary, "dump_owner": APPS_UID,
            "run_as": {"uid": APPS_UID, "gid": gid}, "times": times, "data_acl": data_acl}


def data_clone_acl(replica, live):
    """The data clone's ACL type and mode (#819 run 9). A replica does not carry its source's acltype and aclmode: it
    inherits backup-pool's (POSIX), so the copy's NFSv4 entries are not evaluated in it and the application cannot write
    its data root. When the replica's differ from the live dataset's, the clone is given the live dataset's, as a real
    restore must set them by hand; the run then shows whether the copy's ACL entries survived (the data root writable)
    or not. The repositories' and the dump's clones keep their origin's. One NOTE line every run."""
    by_hand = replica != live
    print(f"NOTE data: the replica carries acltype {replica['acltype']}, aclmode {replica['aclmode']}; the live dataset "
          f"{live['acltype']}, {live['aclmode']}: " + (
              "the clone is given the live dataset's, as a real restore must set them by hand (the replica does not carry "
              "the ACL type)" if by_hand else "the same, the clone takes them"))
    return {"replica": replica, "live": live, "clone": dict(live), "set_by_hand": by_hand}


def dump_of_the_night(session, night):
    """The dump in night D's clone was written that night, between the dump's start and the snapshot (DUMP_WINDOW, in
    TrueNAS's time zone). A dump that ran past the snapshot, or failed, leaves an older night's file there: restoring it
    with D's repositories pairs a database with Git data of another day. No dump in the copy (the first night after the
    apply, a dump that never succeeded) and a time zone TrueNAS does not name are refused the same way (#791)."""
    import zoneinfo
    name = str(session.call("system.general.config").get("timezone") or "")
    try:
        zone = zoneinfo.ZoneInfo(name)
    except (ValueError, zoneinfo.ZoneInfoNotFoundError):
        raise Refused(f"TrueNAS names no usable time zone ({name!r}): the night of the dump cannot be checked; set it in "
                      "TrueNAS (System, General settings, Localization), then run the exercise again") from None
    path = f"/mnt/{CLONES['dump']}/{DUMP}"
    try:
        written = float(session.call("filesystem.stat", path).get("mtime") or 0)
    except RuntimeError as error:
        raise Refused(f"the night {night}'s copy holds no {DUMP} ({error}; the first night after the dump's apply, or a "
                      "dump that never succeeded): pick another night with FORGEJO_RESTORE_DATE, and see "
                      "TrueNASDatabaseDumpStale") from None
    day = datetime.date.fromisoformat(night)
    start, end = (datetime.datetime.combine(day, datetime.time(h, m), zone).timestamp() for h, m in DUMP_WINDOW)
    when = datetime.datetime.fromtimestamp(written, zone).strftime("%Y-%m-%d %H:%M %Z")
    if not start <= written <= end:
        raise Refused(f"the dump in the night {night}'s copy was written {when}, not between 00:15 and 00:45 that night (a "
                      "dump longer than 30 minutes, or a failed one, leaves an older night's file): pick another night with "
                      "FORGEJO_RESTORE_DATE, and see TrueNASDatabaseDumpStale")
    print(f"{path}: written {when}, that night's dump")
    snapshots = datetime.datetime.combine(day, datetime.time(0, 30), zone).timestamp()
    return {"dump_start": int(start), "dump_written": int(written), "snapshots": int(snapshots)}


def cleanup(session):
    leftover = 0
    for share in session.call("sharing.nfs.query"):
        if share["path"] == f"/mnt/{PARENT}" or share["path"].startswith(f"/mnt/{PARENT}/"):
            if share.get("comment") != MARKER:
                print(f"nfs {share['path']}: not the exercise's (comment differs): left alone")
                leftover = 1
                continue
            session.call("sharing.nfs.delete", share["id"])
            print(f"nfs {share['path']}: removed")
    datasets = {d["id"]: d for d in session.call("pool.dataset.query", [["id", "^", PARENT]],
                                                  {"extra": {"flat": True, "properties": ["origin", "comments"]}})}
    for name, clone in CLONES.items():
        if clone not in datasets:
            continue
        origin = text(datasets[clone].get("origin"))
        if not origin.startswith(f"{SOURCES[name]}@"):
            print(f"{clone}: its origin is {origin or 'none'}, not a snapshot of {SOURCES[name]}: left alone")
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
        comment = text(entry.get("comments") or (entry.get("user_properties") or {}).get("comments"))
        if comment != MARKER or others or leftover:
            print(f"{PARENT}: kept ({'not the exercise' if comment != MARKER else 'something is left under it'})")
            return 1
        guard([PARENT])
        session.call("pool.dataset.delete", PARENT, {"recursive": False, "force": False})
        print(f"{PARENT}: removed")
    return leftover


# --- controller: the live comparison --------------------------------------------------------------------------------

def live_get(url, token, path, query=None):
    """(status, JSON or None, headers) of one GET to the live Forgejo; the token unredirected, never printed."""
    sys.path.insert(0, str(HERE))
    import http_json
    full = f"{url}/api/v1{path}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
    answer = http_json.request("GET", full, auth=f"token {token}", via=http_json.opener("same-origin"), timeout=60,
                               headers={"User-Agent": "homelab-iac forgejo-restore"})
    headers = {k.lower(): v for k, v in (answer.headers or {}).items()}
    return answer.status, (answer.json(invalid="raise") if answer.status < 400 else None), headers


def compare(results, get):
    """Each restored default-branch head against the live repository of the same id: present, and the same count of
    commits up to it. Absent live (deleted, or force-pushed since the night) is reported apart; a different count of a
    present head fails. Returns 0 or 1."""
    present = equal = 0
    absent, differ = [], []
    for repo in results["repositories"]:
        if not repo.get("head"):
            continue
        status, live, _ = get(f"/repositories/{int(repo['id'])}")
        if status != 200:
            absent.append(f"#{repo['id']} (repository HTTP {status})")
            continue
        owner, name = urllib.parse.quote(live["owner"]["login"], safe=""), urllib.parse.quote(live["name"], safe="")
        status, _, _ = get(f"/repos/{owner}/{name}/git/commits/{repo['head']}", {"stat": "false", "verification": "false", "files": "false"})
        if status != 200:
            absent.append(f"#{repo['id']} (head HTTP {status})")
            continue
        present += 1
        status, _, headers = get(f"/repos/{owner}/{name}/commits", {"sha": repo["head"], "limit": 1, "stat": "false",
                                                                    "verification": "false", "files": "false"})
        count = headers.get("x-total-count")
        if status == 200 and str(count) == str(repo["count"]):
            equal += 1
        else:
            differ.append(f"#{repo['id']} (restored {repo['count']}, live {count if status == 200 else f'HTTP {status}'})")
    print(f"{'PASS' if not differ else 'FAIL'} live comparison: {present} restored heads present live, {equal} with the "
          f"same commit count{'; different: ' + ', '.join(differ) if differ else ''}")
    if absent:
        print(f"NOTE live comparison: {len(absent)} restored heads not live (deleted or force-pushed since the night): "
              + ", ".join(absent[:20]))
    return 1 if differ or not present else 0


# --- the VM: the check -----------------------------------------------------------------------------------------------

def run(argv, input_=None, check=True, timeout=600, env=None):
    """`env` is added to this process's environment (a value that must not appear on a command line, #823)."""
    result = subprocess.run(argv, input=input_, capture_output=True, text=True, timeout=timeout,
                            env=None if env is None else {**os.environ, **env})
    if check and result.returncode != 0:
        raise RuntimeError(f"{argv[0]} {argv[1] if len(argv) > 1 else ''}: exit {result.returncode}: {result.stderr.strip()[-400:]}")
    return result


class Restored:
    """The throwaway Forgejo at its container address, with basic authentication as the throwaway account."""

    def __init__(self, url, user=None, password=None):
        self.url, self.user, self.password = url.rstrip("/"), user, password

    def request(self, path, query=None, accept="application/json", raw=False):
        req = urllib.request.Request(self.url + path + (f"?{urllib.parse.urlencode(query)}" if query else ""),
                                     headers={"Accept": accept})
        if self.user:
            token = base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
            req.add_unredirected_header("Authorization", f"Basic {token}")
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=120) as answer:
                body = answer.read()
                return answer.status, (body if raw else json.loads(body or b"null")), {k.lower(): v for k, v in answer.headers.items()}
        except urllib.error.HTTPError as error:
            return error.code, None, {}


def sql(container, query):
    """Rows of one query in the restored database (psql in its container, unaligned, tab-separated)."""
    out = run(["docker", "exec", container, "psql", "-U", "forgejo", "-d", "forgejo", "-At", "-F", "\t", "-v", "ON_ERROR_STOP=1",
               "-c", query]).stdout
    return [line.split("\t") for line in out.splitlines() if line]


def container_state(app):
    """(status, exit code, restarts) of a container as Docker reports them; ("missing", None, None) once it is gone."""
    done = run(["docker", "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}} {{.RestartCount}}", app], check=False)
    parts = done.stdout.split()
    if done.returncode != 0 or len(parts) != 3 or not all(p.lstrip("-").isdigit() for p in parts[1:]):
        return "missing", None, None
    return parts[0], int(parts[1]), int(parts[2])


# Keys of the environment file whose value is no secret and appears all over Forgejo's log: USER is the restored
# app.ini's RUN_USER (an account name such as git, inside every path of /var/lib/gitea), kept readable.
PUBLIC_ENV = ("USER",)


def env_values(env_file):
    """The values of the throwaway Forgejo's environment file (its overrides and the throwaway database password), to
    be removed from a kept log: every value of 3 characters or more but true and false, PUBLIC_ENV's excepted."""
    values = set()
    for line in Path(env_file).read_text().splitlines():
        if "=" in line and line.split("=", 1)[0].strip() not in PUBLIC_ENV:
            value = line.split("=", 1)[1].strip()
            if len(value) >= 3 and value.lower() not in ("true", "false"):
                values.add(value)
    return values


def redacted(text, secrets):
    """A container log made fit to keep on the workstation (#819 run 6): colour codes and control characters out;
    the environment file's values, credentials in URLs, Basic/Bearer/token values, the value of any key that names a
    password, secret, token, JWT, credential or key, and every opaque run of 32 or more letters and digits replaced;
    then the last START_LOG_LINES lines, each cut at START_LOG_WIDTH characters, at most START_LOG_BYTES in all.
    Redaction comes before the cut, so a cut never leaves part of a value."""
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)
    text = "".join(c if c in "\n\t" or c.isprintable() else "?" for c in text)
    for value in sorted(secrets, key=len, reverse=True):
        text = text.replace(value, "[env value]")
    text = re.sub(r"://[^\s/@]+@", "://[redacted]@", text)
    text = re.sub(r"(?i)\b((?:basic|bearer|token)\s+)[A-Za-z0-9+/=._~-]{8,}", r"\1[redacted]", text)
    text = re.sub(r"(?i)\b([A-Za-z0-9_.-]*(?:passw(?:or)?d|secret|token|jwt|credential|key)[A-Za-z0-9_.-]*\s*[=:]\s*)[^\s,;]+",
                  r"\1[redacted]", text)
    text = re.sub(r"[A-Za-z0-9+_=-]{32,}", "[redacted]", text)
    lines = [line if len(line) <= START_LOG_WIDTH else line[:START_LOG_WIDTH] + " [cut]"
             for line in text.splitlines()][-START_LOG_LINES:]
    while lines and len("\n".join(lines).encode()) > START_LOG_BYTES:
        lines.pop(0)
    return "\n".join(lines) + "\n"


def keep_start_log(app, out, env_file):
    """The tail of a Forgejo that did not start, redacted, written to `out` (mode 0600, beside the results; the
    playbook fetches it to the workstation's .local/forgejo-restore/ only). Nothing of the log is printed. Without a
    readable environment file nothing is kept: its values could not be removed."""
    try:
        secrets = env_values(env_file) if env_file else None
    except OSError:
        secrets = None
    if secrets is None:
        print("NOTE the container's log is not kept: the environment file to redact it was not readable")
        return
    logs = run(["docker", "logs", "--tail", str(START_LOG_LINES), app], check=False, timeout=60)
    text = (f"--- the container's standard output (its last {START_LOG_LINES} lines) ---\n{logs.stdout}"
            f"--- its standard error ---\n{logs.stderr}")
    keep_private(out, redacted(text, secrets), "the container's log", True)


def keep_private(out, text, what, was_redacted=False):
    """`text` written to `out` (mode 0600, beside the results; the playbook fetches it to the workstation's
    .local/forgejo-restore/ only). Only its name and size are printed."""
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(text)
    print(f"NOTE {what}: {text.count(chr(10))} lines{', redacted' if was_redacted else ''}, kept in {Path(out).name} "
          "(fetched to the workstation's .local/forgejo-restore/; never printed)")


DOCTOR_TITLE = re.compile(r"\[(\d+)\] (.+)")


def doctor_outcome(output):
    """`forgejo doctor check`'s own report (services/doctor RunChecks, v17.0.1): "[n] <title>", its steps (" - [E] ..."),
    then OK, ERROR (the check failed, the next ones run) or FAIL (an aborting check failed: the rest is skipped), and
    "All done (checks: N)." at the end. Returns ([(title, OK|ERROR|FAIL|none)], whether it ran to the end, {title: its
    lines}). Only a FAIL changes the exit code, so the outcome is read from the report, not from the exit code alone."""
    output = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", output)
    results, sections, title = [], {}, None
    for line in output.splitlines():
        found = DOCTOR_TITLE.fullmatch(line.strip())
        if found:
            title = found.group(2).strip()
            results.append([title, "none"])
            sections[title] = [line]
            continue
        if title is not None:
            sections[title].append(line)
            if line.strip() in ("OK", "ERROR", "FAIL"):
                results[-1][1] = line.strip()
    finished = bool(re.search(r"^All done \(checks: \d+\)\.$", output, re.M))
    return [tuple(r) for r in results], finished, sections


AUTHORIZED_KEYS_CHECK = "Check if OpenSSH authorized_keys file is up-to-date"   # services/doctor/authorizedkeys.go


def live_keeps_no_authorized_keys(ssh):
    """Whether the restored configuration has the live instance keep no authorized_keys file, by design (#819 run 10):
    its [server] starts Forgejo's built-in SSH server (START_SSH_SERVER true) and does not disable SSH (DISABLE_SSH
    false or absent; DISABLE_SSH turns the built-in server off, modules/setting/ssh.go). With the built-in server
    Forgejo never writes or rewrites the file (models/asymkey: appendAuthorizedKeysToFile and RewriteAllPublicKeys
    return at once), and the doctor skips the check. The throwaway runs with SSH disabled, so its doctor asks for a
    file the live instance never has. A value that is absent where it decides (START_SSH_SERVER) or not a boolean, or
    no settings at all, is not this case."""
    return isinstance(ssh, dict) and ssh.get("START_SSH_SERVER") is True and ssh.get("DISABLE_SSH") in (False, None)


def doctor_line(done, ssh=None):
    """The doctor's line: the titles of the checks that did not pass (Forgejo's own titles, nothing of the data), and
    whether it ran to the end. One check under one condition is not counted (#819 run 10): AUTHORIZED_KEYS_CHECK, at
    ERROR with "authorized_keys file is missing", when the restored configuration runs the built-in SSH server
    (live_keeps_no_authorized_keys): a NOTE says so. Any other check that does not pass, and this one under any other
    configuration or finding, fails. Returns (ok, text, the lines of the checks that did not pass, NOTE lines)."""
    outcome, finished, sections = doctor_outcome(done.stdout)
    exempt = [(title, state) for title, state in outcome if title == AUTHORIZED_KEYS_CHECK and state == "ERROR"
              and live_keeps_no_authorized_keys(ssh) and any("authorized_keys file is missing" in line for line in sections[title])]
    bad = [(title, state) for title, state in outcome if state != "OK" and (title, state) not in exempt]
    ok = bool(done.returncode == 0 and finished and outcome and not bad)
    text = "forgejo doctor check (the default checks) on the restored database and data"
    kept = [line for title, _ in bad + exempt for line in sections[title]]
    notes = [f"NOTE forgejo doctor: {AUTHORIZED_KEYS_CHECK}: ERROR (authorized_keys file is missing), not counted against "
             "the copy: the restored app.ini starts Forgejo's built-in SSH server (START_SSH_SERVER true, DISABLE_SSH "
             f"{'false' if ssh.get('DISABLE_SSH') is False else 'not set'}), which never writes that file, so the live instance "
             "has none by design; the exercise disables SSH, which turns the built-in server off and makes the doctor ask "
             "for it"] if exempt else []
    if ok:
        return True, f"{text}: {len(outcome) - len(exempt)} checks OK" + (
            f", 1 not applicable to the copy ({AUTHORIZED_KEYS_CHECK})" if exempt else ""), kept, notes
    named = "; ".join(f"{''.join(c for c in title if c.isprintable())[:80]}: {state}" for title, state in bad[:10])
    parts = [named or ("" if outcome else "no check reported"), "" if finished else "stopped before the end"]
    text += (": " + "; ".join(p for p in parts if p) if any(parts) else "") + (f" (exit {done.returncode})" if done.returncode else "")
    return False, text, kept, notes


def restored_ssh(results_path):
    """The SSH settings the playbook read from the restored app.ini before the start (ssh-settings), kept beside the
    check's inventory; None when absent or not as ssh_settings writes them (then nothing is exempted)."""
    try:
        data = json.loads(Path(results_path).with_name("restored-ssh.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or set(data) != set(SSH_KEYS) or any(v not in (True, False, None, "unreadable") for v in data.values()):
        return None
    return data


def check(inventory, results_path, names=("forgejo-restore", "forgejo-restore-db"), env_file=None):
    app, db = names
    lines, failed = [], []

    def report(ok, text):
        lines.append(f"{'PASS' if ok else 'FAIL'} {text}")
        print(lines[-1], flush=True)
        if not ok:
            failed.append(text)
    # The dump's restore is a fact of its own, read in PostgreSQL before Forgejo is asked anything (#819 run 6).
    try:
        tables, accounts, repos = (int(v) for v in sql(db, "SELECT (SELECT count(*) FROM information_schema.tables WHERE "
                                                           "table_schema = 'public'), (SELECT count(*) FROM \"user\" WHERE "
                                                           "type = 0), (SELECT count(*) FROM repository)")[0])
        report(tables > 0 and accounts > 0, f"database restored from the dump into PostgreSQL: {tables} tables, {accounts} "
               f"accounts, {repos} repositories (read with psql, before Forgejo)")
    except (RuntimeError, ValueError, IndexError) as error:
        report(False, f"database restored from the dump into PostgreSQL: not readable ({type(error).__name__})")
    # The health check, as long as the container runs: an exited container ends the wait at once.
    deadline, status, address = time.time() + START_SECONDS, None, ""
    while time.time() < deadline:
        if container_state(app)[0] in ("exited", "dead", "missing"):
            break
        address = address or run(["docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                                  app], check=False).stdout.strip()
        if address:
            try:
                status, _, _ = Restored(f"http://{address}:3000").request("/api/healthz")
            except OSError:
                status = None
            if status == 200:
                break
        time.sleep(10)
    def step(label, action):
        """An independent check (#989): an error in it is its own FAIL line under its label, never the end of the run, so
        a failed check no longer hides those that do not depend on it."""
        try:
            action()
        except (RuntimeError, ValueError, IndexError, KeyError, TypeError, OSError, subprocess.SubprocessError, Refused) as error:
            report(False, f"{label}: not completed ({type(error).__name__})")

    def administrator():   # the database alone
        admins = sql(db, 'SELECT count(*) FROM "user" WHERE is_admin AND is_active AND type = 0 AND login_type IN (0, 1)')
        report(int(admins[0][0]) >= 1, f"the local administrator restored ({admins[0][0]} active local administrator accounts)")

    def repository_rows():   # the database alone; None (and a FAIL) when PostgreSQL does not answer
        try:
            rows = sql(db, "SELECT r.id, u.name, r.name, r.default_branch, r.is_empty, r.is_mirror, r.size, coalesce(b.commit_id, '') "
                           "FROM repository r JOIN \"user\" u ON u.id = r.owner_id LEFT JOIN branch b ON b.repo_id = r.id AND "
                           "b.name = r.default_branch AND NOT b.is_deleted ORDER BY r.id")
            return rows
        except (RuntimeError, ValueError, IndexError) as error:
            report(False, f"every repository of the database answered: the repository rows are not readable ({type(error).__name__})")
            return None

    def on_disk(rows):   # the database and the repositories' clone (docker exec find): Forgejo need not answer
        if rows is None:
            report(False, "database and repositories on disk: not compared (the repository rows are not readable)")
        else:
            step("database and repositories on disk", lambda: consistency(
                app, inventory, rows, report, db, Path(results_path).with_name("forgejo-rows.json")))

    def host_keys():   # the data clone (docker exec find): Forgejo need not answer
        found = run(host_key_search(app, inventory), check=False).stdout.splitlines()
        keys = [p for p in found if "/ssh/" in p or os.path.basename(p).startswith("ssh_host_")]
        report(bool(keys), f"SSH host keys in the restored data: {len(keys)}")

    if status != 200:
        state, code, restarts = container_state(app)
        report(False, f"started: healthz {status} (night {inventory['night']}); the container {state}"
               + (f", exit code {code}" if state in ("exited", "dead") else "")
               + (f", {restarts} restarts" if restarts is not None else ""))
        keep_start_log(app, Path(results_path).with_name("forgejo-start.log"), env_file)
        # What does not need Forgejo to answer still runs (#989): the database alone always, and while the container
        # still runs (docker exec answers), what the restored files show. RECOVERY stays "NOT shown" for all of it.
        step("the local administrator restored", administrator)
        if container_state(app)[0] == "running":
            step("the data root writable by the application's user", lambda: data_root_probe(app, inventory, report))
            on_disk(repository_rows())
            step("SSH host keys in the restored data", host_keys)
        return finish(lines, failed, results_path, [], started=False, data_acl=inventory.get("data_acl"))
    report(True, f"started: healthz {status} (night {inventory['night']})")
    anonymous = Restored(f"http://{address}:3000")
    try:
        _, version, _ = anonymous.request("/api/v1/version")
    except OSError as error:
        version = {"version": f"not read ({type(error).__name__})"}
    print(f"NOTE version {(version or {}).get('version')} (image {inventory['images']['forgejo']})")
    doctor = run(["docker", "exec", app, "forgejo", "doctor", "check"], check=False, timeout=1800)
    doctor_ok, doctor_text, doctor_kept, doctor_notes = doctor_line(doctor, restored_ssh(results_path))
    report(doctor_ok, doctor_text)
    for note in doctor_notes:
        print(note)
    if doctor_kept or not doctor_ok:   # what did not pass, redacted and bounded (#819 run 8), the exempted check's too
        try:
            secrets = env_values(env_file) if env_file else None
        except OSError:
            secrets = None
        if secrets is None:
            print("NOTE the doctor's output is not kept: the environment file to redact it was not readable")
        else:
            keep_private(Path(results_path).with_name("forgejo-doctor.log"), redacted(
                "--- the checks that did not pass ---\n" + "\n".join(doctor_kept)
                + f"\n--- its standard error ---\n{doctor.stderr}", secrets), "the doctor's output", True)
    step("the data root writable by the application's user", lambda: data_root_probe(app, inventory, report))
    step("the local administrator restored", administrator)
    rows = repository_rows()
    repositories = []
    api = signed_in(app, anonymous, report)
    if api is not None and rows is not None:   # what needs the API and the repository rows: each repository, clones
        step("every repository of the database answered", lambda: repositories.extend(answered(api, rows, report)))
        step("repositories cloned over HTTP", lambda: cloned(api, repositories, report))
    if api is not None:   # what needs the API only: the LFS and attachment samples (their own queries)
        step("LFS", lambda: lfs_sample(api, db, report))
        for label, where in (("release assets", "release_id <> 0"), ("issue attachments", "issue_id <> 0")):
            step(label, lambda label=label, where=where: attachments(api, db, label, where, report))
    on_disk(rows)
    step("SSH host keys in the restored data", host_keys)
    return finish(lines, failed, results_path, repositories, data_acl=inventory.get("data_acl"))


def signed_in(app, anonymous, report):
    """A throwaway local account (Forgejo's own --random-password, read back from its output: never on a command line,
    #823, never printed), signed in with basic authentication: the API as that account, or None (and a FAIL that names
    the sign-in: no local account signs in) when it cannot be created or cannot sign in."""
    # os.urandom, not the secrets module: scripts/ holds a secrets.py of its own (the store's client).
    # 32 characters, not the default 12, so a restored MIN_PASSWORD_LENGTH above 12 does not fail the exercise; flag and
    # output line as in Forgejo's cmd/admin_user_create.go (branch v17.0/forgejo, the release deployed):
    # `random-password-length` (default 12), "generated random password is '%s'".
    user = f"restore-check-{os.urandom(4).hex()}"
    created = run(["docker", "exec", app, "forgejo", "admin", "user", "create", "--username", user, "--email",
                   f"{user}@restore.invalid", "--random-password", "--random-password-length", "32", "--admin",
                   "--must-change-password=false"], check=False)
    if created.returncode != 0:
        report(False, f"the throwaway account not created (exit {created.returncode}): no local account signs in")
        return None
    generated = re.findall(r"^generated random password is '(.+)'$", created.stdout, re.M)
    if len(generated) != 1:
        report(False, "the throwaway account created, but its generated password was not found in Forgejo's output: no "
                      "local account signs in")
        return None
    api = Restored(anonymous.url, user, generated[0])
    try:
        status, me, _ = api.request("/api/v1/user")
    except OSError as error:
        status, me = f"not answered ({type(error).__name__})", None
    report(status == 200 and (me or {}).get("login") == user, f"a local account signs in (basic authentication, HTTP {status})")
    return api if status == 200 else None


def answered(api, rows, report):
    """Every repository row answered through the API: one with commits by its default branch's head and count, read
    from Git; an empty one from the database alone. The entries for the results."""
    repositories, broken, behind = [], [], 0
    for rid, owner, name, branch, empty, mirror, size, recorded in rows:
        entry = {"id": int(rid), "mirror": mirror == "t", "size": int(size or 0), "head": None, "count": None}
        repositories.append(entry)
        path = f"/api/v1/repos/{urllib.parse.quote(owner, safe='')}/{urllib.parse.quote(name, safe='')}"
        if empty == "t":
            status, _, _ = api.request(path)
            if status != 200:
                broken.append(f"#{rid} (HTTP {status})")
            continue
        status, commits, headers = api.request(f"{path}/commits", {"sha": branch, "limit": 1, "stat": "false",
                                                                  "verification": "false", "files": "false"})
        if status != 200 or not commits:
            broken.append(f"#{rid} (HTTP {status})")
            continue
        entry.update(head=commits[0]["sha"], count=int(headers.get("x-total-count") or 0), path=path, owner=owner, name=name)
        behind += bool(recorded) and recorded != entry["head"]
    # An empty repository (is_empty) has no commit to read: Forgejo answers its row from the database alone, without
    # opening Git, so it is counted apart; whether its directory exists is the consistency line's (#819 run 8).
    empty = sum(1 for row in rows if row[4] == "t")
    report(not broken and repositories, f"every repository of the database answered: {len(repositories)} rows, "
           f"{sum(1 for r in repositories if r['head'])} with commits read from Git (head and count), {empty} empty answered "
           f"from the database alone{'; unreadable: ' + ', '.join(broken[:20]) if broken else ''}")
    print(f"NOTE {behind} branch table entries behind Git (pushed between the dump at 00:15 and the snapshots at 00:30)")
    return repositories


def cloned(api, repositories, report):
    """Up to SAMPLES repositories cloned over HTTP (the header through git's environment, #823), git fsck clean, their
    commit counts equal."""
    sampled = sorted((r for r in repositories if r["head"] and not r["mirror"] and r["size"] <= CLONE_LIMIT),
                     key=lambda r: -r["size"])[:SAMPLES]
    clone_failures = []
    for repo in sampled:
        with tempfile.TemporaryDirectory(prefix="forgejo-restore-") as work:
            header = "Authorization: Basic " + base64.b64encode(f"{api.user}:{api.password}".encode()).decode()
            url = f"{api.url}/{urllib.parse.quote(repo['owner'], safe='')}/{urllib.parse.quote(repo['name'], safe='')}.git"
            # the header through git's environment configuration, not `-c` on the command line (#823)
            done = run(["git", "clone", "--quiet", "--mirror", url, f"{work}/r.git"], check=False, timeout=1800,
                       env={"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader", "GIT_CONFIG_VALUE_0": header})
            fsck = run(["git", "-C", f"{work}/r.git", "fsck", "--no-dangling", "--no-progress"], check=False, timeout=1800) if done.returncode == 0 else done
            count = run(["git", "-C", f"{work}/r.git", "rev-list", "--count", repo["head"]], check=False) if fsck.returncode == 0 else fsck
            if count.returncode != 0 or int(count.stdout.strip() or -1) != repo["count"]:
                clone_failures.append(f"#{repo['id']}")
    report(sampled and not clone_failures, f"{len(sampled)} repositories cloned over HTTP, git fsck clean, commit counts equal"
           f"{'; failed: ' + ', '.join(clone_failures) if clone_failures else ''}")


def lfs_sample(api, db, report):
    """A sample of LFS objects downloaded: sha256 and size equal."""
    lfs = sql(db, "SELECT m.oid, m.size, u.name, r.name FROM lfs_meta_object m JOIN repository r ON r.id = m.repository_id "
                  "JOIN \"user\" u ON u.id = r.owner_id ORDER BY m.size LIMIT 3")
    bad = []
    for oid, size, owner, name in lfs:
        status, body, _ = api.request(f"/{urllib.parse.quote(owner, safe='')}/{urllib.parse.quote(name, safe='')}.git/info/lfs/objects/{oid}",
                                      accept="application/octet-stream", raw=True)
        if status != 200 or len(body) != int(size) or hashlib.sha256(body).hexdigest() != oid:
            bad.append(oid[:12])
    report(not bad, f"LFS: {len(lfs)} objects downloaded, sha256 and size equal" if lfs else "LFS: none in the database")


def attachments(api, db, label, where, report):
    """A sample of release assets or issue attachments downloaded: sizes equal."""
    found = sql(db, f"SELECT uuid, size FROM attachment WHERE {where} ORDER BY size LIMIT 2")
    bad = []
    for uuid, size in found:
        status, body, _ = api.request(f"/attachments/{uuid}", accept="application/octet-stream", raw=True)
        if status != 200 or len(body) != int(size):
            bad.append(uuid[:8])
    report(not bad, f"{label}: {len(found)} downloaded, sizes equal" if found else f"{label}: none in the database")


def repository_search(app, inventory):
    """The find in the container over the repositories' clone (its destinations): every bare repository directory
    (`*.git`, not descended into), at the depth of <root>/<owner>/<name>.git whether the repository root is the mount
    or a directory in it."""
    repos = sorted({m["destination"] for m in inventory["mounts"] if m["clone"] == "repos"})
    if not repos:
        raise Refused("no mount of the repositories' clone: nowhere to compare the database with")
    return ["docker", "exec", app, "find", *repos, "-mindepth", "2", "-maxdepth", "4", "-type", "d", "-name", "*.git",
            "-prune", "-print"]


def consistency(app, inventory, rows, report, db=None, rows_out=None):
    """The dump against the repositories' copy of the same night, both ways (#819). Forgejo keeps a repository at
    <root>/<owner>/<name>.git and its wiki at <name>.wiki.git, both lower-cased: the directory names are compared as
    they are, so `Alice/Repo.git` is not the row alice/repo (Forgejo cannot open it). A row without its directory is a
    repository the restored database points at and the copy lacks; a directory without a row is one the copy holds and
    the database does not know (also a repository created between the dump at 00:15 and the snapshots at 00:30, which
    the line names as a possible cause). Each row without its directory is described by missing_rows (#819 run 8); one
    that is an unfinished migration of the live instance (unfinished_migration, run 9) is a NOTE about the live
    instance and does not fail the line: every other row without its directory does."""
    listed = run(repository_search(app, inventory), check=False)
    if listed.returncode != 0:
        report(False, f"database and repositories on disk: the repositories' clone could not be listed (exit {listed.returncode})")
        return
    paths = [path.rstrip("/") for path in listed.stdout.splitlines() if path.strip()]
    on_disk = {"/".join(path.split("/")[-2:]) for path in paths}
    expected = {f"{owner.lower()}/{name.lower()}.git": int(rid) for rid, owner, name, *_ in rows}
    missing = sorted(rid for key, rid in expected.items() if key not in on_disk)
    wikis = {key for key in on_disk - set(expected) if key.endswith(".wiki.git") and key[:-len(".wiki.git")] + ".git" in expected}
    unknown = on_disk - set(expected) - wikis
    described = missing_rows(db, inventory, missing[:20], on_disk, rows_out) if missing and db and rows_out else {}
    live = sorted(rid for rid in missing if described.get(rid, {}).get("unfinished_migration"))
    counted = [rid for rid in missing if rid not in live]
    report(not counted and not unknown,
           f"database and repositories on disk agree: {len(expected)} rows, {len(on_disk) - len(wikis)} repositories and "
           f"{len(wikis)} wikis on disk" + (f"; rows without their repository: {', '.join(f'#{r}' for r in counted[:20])}" if counted else "")
           + (f"; {len(live)} unfinished migrations of the live instance without a directory, not counted against the copy "
              f"({', '.join(f'#{r}' for r in live)})" if live else "")
           + (f"; {len(unknown)} repositories on disk without a row (created after the dump at 00:15?)" if unknown else ""))


REPO_STATUS = {"0": "ready", "1": "being migrated", "2": "pending transfer", "3": "broken"}   # models/repo RepositoryStatus


def utc(epoch):
    return datetime.datetime.fromtimestamp(int(epoch or 0), datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def missing_rows(db, inventory, ids, on_disk, out):
    """What judges a row without its directory (#819 run 8), kept beside the results (mode 0600, fetched to the
    workstation only: repository and owner names may be private, so they are never printed): the owner and name, empty,
    mirror, fork, archived, its status, created and updated against the night's dump and snapshots, the names it and
    its owner had before (repo_redirect, user_redirect), and where on disk a directory of that name lies, in any case
    or under an old name. Printed: the row id with its flags and times and the kind of finding, no name. Returns
    {id: what was kept}."""
    times = inventory.get("times") or {}
    found = sql(db, "SELECT r.id, r.owner_id, u.lower_name, r.lower_name, r.is_empty, r.is_mirror, r.is_fork, r.is_archived, "
                    "r.status, r.created_unix, r.updated_unix, r.size FROM repository r JOIN \"user\" u ON u.id = r.owner_id "
                    f"WHERE r.id IN ({', '.join(str(int(i)) for i in ids)}) ORDER BY r.id")
    kept = {"night": inventory.get("night"), "times": {k: utc(v) for k, v in times.items()}, "rows": []}
    for rid, owner_id, owner, name, empty, mirror, fork, archived, status, created, updated, size in found:
        old_names = [r[0] for r in sql(db, f"SELECT lower_name FROM repo_redirect WHERE redirect_repo_id = {int(rid)} ORDER BY lower_name")]
        old_owners = [r[0] for r in sql(db, f"SELECT lower_name FROM user_redirect WHERE redirect_user_id = {int(owner_id)} ORDER BY lower_name")]
        same_name = sorted(k for k in on_disk if k.split("/")[1].lower() == f"{name}.git")
        under_old = sorted(k for k in on_disk if k.split("/")[0].lower() in [owner, *old_owners]
                           and k.split("/")[1].lower() in [f"{n}.git" for n in [name, *old_names]])
        where = ("absent: no directory of that name, in any case, under any owner" if not same_name and not under_old else
                 "elsewhere: " + ", ".join(sorted(set(same_name) | set(under_old))))
        flags = [label for label, value in (("empty", empty), ("mirror", mirror), ("fork", fork), ("archived", archived))
                 if value == "t"]
        relation = ""
        if times.get("dump_start"):
            relation = ("created after the dump started" if int(created) >= int(times["dump_start"]) else
                        "created before the dump") + (", updated after the dump started" if int(updated) >= int(times["dump_start"]) else "")
        live = unfinished_migration(status, empty, created, updated, where, times)
        kept["rows"].append({"id": int(rid), "owner": owner, "name": name, "flags": flags, "status": REPO_STATUS.get(status, status),
                             "size": int(size or 0), "created": utc(created), "updated": utc(updated), "relation": relation,
                             "old_names": old_names, "old_owner_names": old_owners, "directory": where,
                             "unfinished_migration": live})
        print(f"NOTE row #{int(rid)}: {', '.join(flags) or 'not empty, not a mirror, not a fork'}; status "
              f"{REPO_STATUS.get(status, status)}; created {utc(created)}, updated {utc(updated)}"
              + (f" ({relation}; dump started {utc(times['dump_start'])}, snapshots {utc(times['snapshots'])})" if relation else "")
              + f"; directory {where.split(':')[0]}"
              + (f", {len(old_names)} former names" if old_names else "") + (f", {len(old_owners)} former owner names" if old_owners else "")
              + ("; a migration that never completed on the live instance: a finding about the live instance, not about "
                 "the copy" if live else ""))
    keep_private(out, json.dumps(kept, indent=1) + "\n", "the rows without their repository (owner, name, times)")
    return {row["id"]: row for row in kept["rows"]}


def unfinished_migration(status, empty, created, updated, where, times):
    """A row the live instance left behind, not one the copy lost (#819 run 9): status "being migrated", empty, created
    and last updated before the night's dump started, and no directory of its name anywhere in the copy. Forgejo writes
    the row before it clones the repository, and keeps it when the migration fails so that its error can be read
    (services/task/migrate.go): such a row has never had a directory, live or in the copy. Only this status: "broken"
    can be set by a running Forgejo itself (MarkAsBrokenEmpty), so in the restored copy it may be the exercise's own
    doing, and a repository "pending transfer" keeps its directory under its current owner; "ready" is a repository.
    Without the night's times (an inventory of an older prepare) nothing is accepted."""
    start = times.get("dump_start")
    return bool(status == "1" and empty == "t" and start and int(created) < int(start) and int(updated) < int(start)
                and where.startswith("absent"))


def host_key_search(app, inventory):
    """The find in the container over the restored data's own mounts (the data clone's destinations; the repositories'
    pruned): NFS mounts of the clones, so no -xdev, and nothing the image itself ships is searched. A destination whose
    part of the clone another searched destination already holds (config, inside the data root) is left out, or each
    key there would be counted twice (#791)."""
    kept = []
    for mount in sorted((m for m in inventory["mounts"] if m["clone"] == "data"),
                        key=lambda m: (len(m["subpath"]), m["destination"])):
        if not any(not k["subpath"] or mount["subpath"] == k["subpath"] or mount["subpath"].startswith(k["subpath"] + "/")
                   for k in kept):
            kept.append(mount)
    data = sorted(m["destination"] for m in kept)
    repos = sorted({m["destination"] for m in inventory["mounts"] if m["clone"] == "repos"})
    if not data:
        raise Refused("no mount of the data clone: nowhere to look for the SSH host keys")
    prune = [a for r in repos for a in ("-o", "-path", r)][1:]
    return (["docker", "exec", app, "find", *data] + (["(", *prune, ")", "-prune", "-o"] if prune else [])
            + ["-type", "f", "(", "-name", "ssh_host_*_key", "-o", "-name", "*.rsa", "-o", "-name", "*.ed25519", "-o",
               "-name", "*.ecdsa", ")", "-size", "+0", "-print"])


def data_root_probe(app, inventory, report):
    """The data root writable by the application's user (#819 run 9): an entry created directly under the data clone's
    root, inside the container (its user, the restored RUN_USER's), then removed. On the live dataset the NFSv4 ACL
    grants this; restored without its ACL type, or without the entries, the data root is root's 0755 and Forgejo's
    doctor refuses it."""
    root = next((m["destination"] for m in inventory["mounts"] if m["clone"] == "data" and not m["subpath"].strip("/")), None)
    if root is None:
        report(False, "the data root writable by the application's user: no mount of the data clone's root")
        return
    probe = run(["docker", "exec", app, "sh", "-c", 'p=$(mktemp -p "$1" .forgejo-restore-probe.XXXXXX) && rm -f -- "$p"',
                 "sh", root], check=False, timeout=60)
    report(probe.returncode == 0, f"the data root {root} writable by the application's user (an entry created and removed "
           f"directly under it{'' if probe.returncode == 0 else f'; exit {probe.returncode}'})")


def finish(lines, failed, results_path, repositories, started=True, data_acl=None):
    """One RECOVERY line per kind, as observed. A Forgejo that did not start shows nothing that depends on it ("NOT
    shown"); the dump's restore into PostgreSQL stays its own fact (#819 run 6). The data root's permissions are
    "restored" only when the replica itself carries the live ACL type: given by hand, the line says so and the full
    pass fails, so the gap stays visible (#819 run 9). In a started run a kind is "restored" only when every check it
    names has its line: a check that did not run (the samples, when no account signs in) leaves it "NOT shown", never
    "restored" on the others' lines (#989)."""
    kinds = (("repositories (Git)", "every repository of the database", "cloned over HTTP"),
             ("database (dump)", "database restored from the dump", "doctor"),
             ("accounts and sign-in", "local administrator", "signs in"),
             ("LFS objects", "LFS:",), ("release assets", "release assets"), ("issue attachments", "issue attachments"),
             ("SSH host keys", "SSH host keys"),
             ("permissions of the data root", "the data root "),
             ("database and files of the night (repositories both ways; LFS objects and attachments: the sampled ones)",
              "repositories on disk", "LFS:", "release assets", "issue attachments"))
    recovery = {}
    for kind, *needles in kinds:
        relevant = [l for l in lines if any(n in l for n in needles)]
        state = "restored" if relevant and all(l.startswith("PASS") for l in relevant) else "NOT shown" if not relevant else "FAILED"
        if started and state == "restored" and not all(any(n in l for l in relevant) for n in needles):
            state = "NOT shown (not every check of this kind ran)"
        if not started:
            state = ("restored in PostgreSQL; NOT shown that Forgejo reads it (Forgejo did not start)"
                     if kind == "database (dump)" and state == "restored" else
                     state if kind == "database (dump)" else "NOT shown (Forgejo did not start)")
        elif kind == "permissions of the data root" and (data_acl or {}).get("set_by_hand") and state != "NOT shown":
            state = ("as live only after setting the ACL type by hand (the replica does not carry it)" if state == "restored"
                     else "lost: not writable even with the live dataset's ACL type (the copy's ACL entries are missing or "
                          "not honoured)")
        print(f"RECOVERY {kind}: {state}")
        recovery[kind] = state
    Path(results_path).write_text(json.dumps({"repositories": [{k: r[k] for k in ("id", "head", "count")} for r in repositories],
                                              "recovery": recovery}) + "\n")
    return 1 if failed else 0


RECOVERY_KINDS = 9   # the RECOVERY lines finish() writes


def results_ok(path):
    """On the controller, after step 2 (#819 review M2): the results fetched from the VM prove the check ran there
    and passed: readable, at least one repository with its id, head and count, and every RECOVERY line "restored".
    An inventory without the VM, a skipped play or a stale file never reaches a pass."""
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError) as error:
        raise Refused(f"step 2 left no readable results ({type(error).__name__}): the check did not run on the VM") from None
    repos = data.get("repositories") if isinstance(data, dict) else None
    recovery = data.get("recovery") if isinstance(data, dict) else None
    if not isinstance(repos, list) or not repos or not all(
            isinstance(r, dict) and {"id", "head", "count"} <= set(r) for r in repos):
        raise Refused("step 2's results name no restored repository: the check did not run on the VM")
    if not isinstance(recovery, dict) or len(recovery) != RECOVERY_KINDS:
        raise Refused(f"step 2's results carry {len(recovery) if isinstance(recovery, dict) else 0} RECOVERY lines, "
                      f"{RECOVERY_KINDS} expected")
    bad = sorted(kind for kind, state in recovery.items() if state != "restored")
    if bad:
        raise Refused(f"step 2's results: not restored: {', '.join(bad)}")
    print(f"forgejo-restore: step 2's results: {len(repos)} repositories, {len(recovery)} RECOVERY lines restored")


def app_ini_file(root):
    """The one app.ini under the mounted data clone (<root>/data), at most five levels down."""
    data = Path(root) / "data"
    found = [p for p in data.rglob("app.ini") if p.is_file() and len(p.relative_to(data).parts) <= 5]
    if len(found) != 1:
        raise Refused(f"{len(found)} app.ini files in the data copy: exactly one expected")
    return found[0]


def app_ini(inventory, root):
    """The container path of the one app.ini under the mounted data clone, through the app's mount table."""
    data = Path(root) / "data"
    relative = app_ini_file(root).relative_to(data).as_posix()
    for mount in sorted(inventory["mounts"], key=lambda m: -len(m["subpath"])):
        if mount["clone"] == "data" and (not mount["subpath"] or relative.startswith(mount["subpath"] + "/")):
            return f"{mount['destination']}/{relative[len(mount['subpath']):].lstrip('/')}"
    raise Refused(f"app.ini at {relative} of the data copy is in no mount of the app's container")


RUN_USER_NAME = re.compile(r"[a-z_][a-z0-9_.-]{0,31}")


def run_user(root):
    """RUN_USER of the restored app.ini (its default section: the lines before the first section header, or under
    [DEFAULT]; the last one wins, as go-ini reads it), or "" when it sets none (#819 run 7).

    Forgejo refuses to start when RUN_USER differs from the current user's name (mustCurrentRunUserMatch), which it
    takes from the passwd entry of its uid, else from $USER, else $USERNAME (modules/user). The live app passes because
    the built-in SSH server skips that check (the rootless image's app.ini has START_SSH_SERVER = true); the throwaway
    one runs with SSH disabled, so the check runs, and uid 568 has no passwd entry in the image. The container gets
    USER set to this name, the image's own convention (docker-setup.sh: RUN_USER=${USER:-git}); the app.ini is not
    changed. Without RUN_USER the check compares the current name with itself and passes: nothing is set."""
    name, section = "", ""
    for line in app_ini_file(root).read_text(errors="replace").splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1].strip()
            continue
        if section not in ("", "DEFAULT") or "=" not in stripped:  # a comment's key keeps its "#" or ";": never RUN_USER
            continue
        key, value = (part.strip() for part in stripped.split("=", 1))
        if key == "RUN_USER":
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"`'":
                value = value[1:-1].strip()
            name = value
    if name and not RUN_USER_NAME.fullmatch(name):
        raise Refused(f"RUN_USER of the restored app.ini is not an account name ({len(name)} characters): the container's "
                      "USER is not set from it")
    return name


SSH_KEYS = ("DISABLE_SSH", "START_SSH_SERVER", "SSH_CREATE_AUTHORIZED_KEYS_FILE")   # [server], modules/setting/ssh.go
GO_BOOLEANS = {**dict.fromkeys(("1", "t", "T", "TRUE", "true", "True"), True),
               **dict.fromkeys(("0", "f", "F", "FALSE", "false", "False"), False)}   # strconv.ParseBool


def ssh_settings(root):
    """The SSH booleans of the restored app.ini's [server] section (SSH_KEYS; the last line wins, quotes stripped, as
    go-ini reads it): true or false, null when absent, "unreadable" for any other value (#819 run 10). Read on the VM
    before the throwaway starts: its start writes the exercise's overrides (DISABLE_SSH true, START_SSH_SERVER false)
    into the clone's app.ini (the image's environment-to-ini), and the live values would be gone. Names and booleans
    only."""
    found, section = {}, ""
    for line in app_ini_file(root).read_text(errors="replace").splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1].strip()
            continue
        if section != "server" or "=" not in stripped:
            continue
        key, value = (part.strip() for part in stripped.split("=", 1))
        if key in SSH_KEYS:
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"`'":
                value = value[1:-1].strip()
            found[key] = value
    return {key: (GO_BOOLEANS.get(found[key], "unreadable") if key in found else None) for key in SSH_KEYS}


def recorded_survey():
    """The lead's survey for prepare's comparison (#989): FORGEJO_RESTORE_SURVEY, or SURVEY_FILE when it exists; None
    (and a NOTE) when there is none; an unreadable one is a NOTE too, never a refusal."""
    path = os.environ.get("FORGEJO_RESTORE_SURVEY") or (str(SURVEY_FILE) if SURVEY_FILE.exists() else "")
    if not path:
        print("NOTE survey: none recorded (make forgejo-restore-survey, kept as .local/forgejo-restore/survey.json): the "
              "live facts are not compared")
        return None
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError) as error:
        print(f"NOTE survey: the recorded survey is not readable ({type(error).__name__}): the live facts are not compared")
        return None


def main(argv):
    try:
        if argv[:1] == ["app-ini"] and len(argv) == 3:
            print(app_ini(json.loads(Path(argv[1]).read_text()), argv[2]))
            return 0
        if argv[:1] == ["run-user"] and len(argv) == 2:
            print(run_user(argv[1]))
            return 0
        if argv[:1] == ["ssh-settings"] and len(argv) == 2:
            print(json.dumps(ssh_settings(argv[1]), sort_keys=True))
            return 0
        if argv[:1] == ["guard"] and len(argv) > 1:
            guard(argv[1:])
            return 0
        if argv[:1] == ["results"] and len(argv) == 2:
            results_ok(argv[1])
            return 0
        if argv[:1] == ["check"] and len(argv) in (3, 4):
            return check(json.loads(Path(argv[1]).read_text()), argv[2], env_file=argv[3] if len(argv) == 4 else None)
        if argv[:1] == ["compare"] and len(argv) == 2:
            import yaml
            token = os.environ.get("FORGEJO_TOKEN") or die("set FORGEJO_TOKEN (read-only: read:repository, as for make forgejo-inventory)")
            url = str(yaml.safe_load((HERE.parent / "services/forgejo/external-wiki.yaml").read_text())["forgejo"]).rstrip("/")
            if not re.fullmatch(r"https://[a-z0-9.-]+", url):
                die("services/forgejo/external-wiki.yaml: forgejo is not an https origin")
            return compare(json.loads(Path(argv[1]).read_text()), lambda path, query=None: live_get(url, token, path, query))
        if argv[:1] in (["prepare"], ["cleanup"], ["preflight"], ["survey"]) and len(argv) in (1, 3):
            import truenas_session   # the controller only
            session = truenas_session.connect(die)
            try:
                if argv == ["cleanup"]:
                    return cleanup(session)
                if argv == ["preflight"]:
                    preflight(session)
                    return 0
                if argv == ["survey"]:
                    print(json.dumps(survey(session), indent=1, sort_keys=True))
                    return 0
                if argv[0] == "prepare" and len(argv) == 3:
                    result = prepare(session, argv[1], os.environ.get("FORGEJO_RESTORE_DATE") or None,
                                     lambda s, job, what, minutes: truenas_session.wait(s, job, what, minutes, die),
                                     recorded_survey())
                    out = Path(argv[2])
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_text(json.dumps(result, indent=1) + "\n")
                    print(f"{out}: night {result['night']}, images {result['images']['forgejo']}, {result['images']['postgres']}")
                    return 0
            finally:
                session.close()
    except Refused as error:
        die(str(error))
    die("usage: forgejo-restore.py guard <dataset>... | preflight | survey | prepare <vm-address> <out> | check <inventory> <results> [<env-file>]"
        " | results <results> | compare <results> | cleanup | app-ini <inventory> <root> | run-user <root> | ssh-settings <root>", 2)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
