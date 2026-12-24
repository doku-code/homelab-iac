#!/usr/bin/env python3
"""The NAS's storage objects as code (TASK-065): services/truenas/storage.yaml is what TrueNAS should hold.

  plan    compare the file with TrueNAS; exit 2 when something would change, 1 when something is refused
  apply   create and update what the file describes (TRUENAS_STORAGE_APPROVED=yes), then read TrueNAS again and
          compare; exit 1 when a difference is left

Only what the file names is touched: datasets and zvols (by name) and NFS shares (by path). What TrueNAS holds
beyond the file is reported and left alone. Nothing is ever deleted. Refused, before any change: a pool that is not
in the file's `pools` or not on TrueNAS, a zvol that would shrink, a quota below what is already used, a change of
type or of a zvol's block size (both fixed at creation), a dataset whose parent does not exist, two shares of a path.
`quota: none` (or `refquota: none`) removes that ceiling: raising it, never refused (#720: a live dataset whose
snapshots must not count against its writes is capped by `refquota` instead).

Periodic snapshot tasks (by dataset and naming schema) and local replication tasks (by name) are declared the same
way (#720): created and updated, never deleted, a task not in the file reported and left alone. A replication is
always a local push of snapshots (never a full `-R` stream) that never starts from scratch, keeps its own retention on
the destination (never "same as source"), holds the source's snapshots until they are sent and requires a read-only
destination: the file cannot say otherwise (UNSAFE below). No option of TrueNAS stops a forced receive from
removing the destination's snapshots newer than its base (after a rollback or a deletion of the source's newest
snapshots), so every replication also gets its guard: a cron job on TrueNAS (cronjob.*, by its description, run as
root every 5 minutes) that keeps a ZFS user hold GUARD_TAG on the newest snapshot of each dataset of the destination
and releases that tag from the older ones (guard_command). A forced receive that would remove a held snapshot fails
(EBUSY) and removes nothing: the replication stops and reports instead. The guard is created and corrected like a
task, never deleted; one not in the file is reported and left alone. `observed` names datasets the file does not
manage (other pools, the apps' own datasets) so that a snapshot task may name them: they must exist, nothing of them is
compared, with one exception.

An observed dataset may declare `acltype` and `aclmode`, both (#982): only to make the values it inherits local, so that
its replication sends them (a replication sends a dataset's own properties, not inherited ones). The plan shows each
value with its source and plans "set locally" only when both effective values already equal the declared ones and one
of them is not local; a declared value that differs from the effective one is refused, never applied. The apply is one
pool.dataset.update of exactly those two properties on that dataset, nothing else in the call (no recursion, no ACL
entry, no setperm), then a read-back that fails unless both values are unchanged and local. TrueNAS's middleware adds
`aclinherit` to that update by itself (passthrough with nfsv4, discard with posix or off: plugins/pool_/dataset.py,
25.10.7), so the plan also shows `aclinherit`, refuses when its effective value is not the one the middleware would
write, and the read-back checks it is unchanged. The three are read by a query of their own that names them, one
dataset at a time (TrueNAS 25.10's default property set answers aclinherit null; observed live, 2026-12-24), again
right before the update (a difference since the plan refuses it). For each replication of such a dataset the plan
states, read only, whether the replica carries the declared values (received or local) or not yet. Rollback (docs/guides/truenas-metrics-alerts-and-apps-as-files.md,
"ACL type declared locally"): pool.dataset.update with acltype and aclmode INHERIT, which the middleware extends to
aclinherit.

Database dumps (#761) are declared by name: a cron job on TrueNAS each (cronjob.*, by its description, created and
corrected like a guard, never deleted; one not in the file reported and left alone) whose command is the tool's
(DUMP_TEMPLATE): pg_dump inside the one running container of a TrueNAS app's compose service, custom format, into a
filesystem this file declares, replacing <target>/<name>.dump only after a successful run. The file names the app,
the service, the target and the schedule, nothing else. The command holds no `%`: cron reads an unescaped `%` as a
newline, and what TrueNAS writes to the cron file was not read (tests/truenas-storage.py refuses one). A `.partial`
left by a crash (no shell left to remove it) is removed by the next run; until then the snapshots hold it.

A filesystem dataset with `owner: {user, group, mode}` gets that owner and mode on its mountpoint directory
(filesystem.setperm, not recursive, ACL kept: TASK-068). Refused: a path that is not the dataset's mountpoint, an
extended ACL, and a dataset that already holds files while its owner differs (changing it then would leave the files
behind: do that by hand). A dataset without `owner` is never touched.
  guard-command <target>   prints the guard's command for a replica (offline: the lead's scratch test, the guide)
  dump-command <name>      prints the command of the file's dump <name> (offline)

Environment: TRUENAS_API_KEY, TRUENAS_URL and TRUENAS_VERIFY as for services/observability/truenas-exporter.py.
"""
import os
import re
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import truenas_session  # noqa: E402 - the scripts' TrueNAS session and job wait (scripts/truenas_session.py)

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "services/truenas/storage.yaml"
GiB = 1024 ** 3

SIZES = ("volsize", "quota", "refquota", "reservation", "refreservation")
BLOCKS = ("recordsize", "volblocksize")
COMMON = ("compression", "comments")
FIELDS = {"filesystem": {"name", "type", "quota", "refquota", "reservation", "refreservation", "recordsize", "owner", *COMMON},
          "volume": {"name", "type", "volsize", "sparse", "volblocksize", *COMMON}}
NFS_FIELDS = {"path", "hosts", "networks", "maproot_user", "maproot_group", "mapall_user", "mapall_group", "ro", "enabled",
              "comment", "security"}
NFS_LISTS = ("hosts", "networks", "security")
VOLBLOCKSIZES = ("4K", "8K", "16K", "32K", "64K", "128K")  # of the API's choices, those that suit 4K-sector disks
COMPRESSION = re.compile(r"ON|OFF|LZ4|ZLE|LZJB|GZIP(-[19])?|ZSTD(-([1-9]|1[0-9]))?|ZSTD-FAST(-\d+)?")


CRON_KEYS = ("minute", "hour", "dom", "month", "dow")
CRON_DEFAULTS = {"minute": "00", "hour": "*", "dom": "*", "month": "*", "dow": "*", "begin": "00:00", "end": "23:59"}
UNITS = {"h": "HOUR", "d": "DAY", "w": "WEEK", "m": "MONTH", "y": "YEAR"}
TASK_FIELDS = {"dataset", "recursive", "naming_schema", "schedule", "lifetime", "enabled"}
REPLICATION_FIELDS = {"name", "source", "target", "recursive", "snapshot_tasks", "lifetime", "lifetimes", "enabled"}
# What a replication always is, and why the file may not say otherwise (TrueNAS 25.10 replication.create; zettarepl's
# behaviour in docs/reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks.md).
UNSAFE = {
    "direction": ("PUSH", "a push from this NAS; a pull needs a remote and cannot hold the source's snapshots"),
    "transport": ("LOCAL", "within this NAS; SSH needs a credential this file does not hold"),
    "replicate": (False, "a full `-R` stream received with -F removes destination snapshots the source no longer has"),
    "allow_from_scratch": (False, "on a diverged or unrelated destination it wipes every destination snapshot"),
    "retention_policy": ("CUSTOM", "SOURCE deletes destination snapshots the source deleted; NONE fills the quota"),
    "readonly": ("REQUIRE", "a writable destination is rolled back by the next receive (-F); REQUIRE refuses instead"),
    "hold_pending_snapshots": (True, "without it the source's retention can delete a snapshot not yet sent"),
    "exclude": ([], "an exclusion replaces `zfs snapshot -r` by a channel program: one instant is no longer established"),
}
# The guard (above): its tag is also what the exporter looks for (services/observability/truenas-exporter.py).
GUARD_TAG = "homelab-iac-guard"
GUARD_PREFIX = "homelab-iac replica guard: "
GUARD_SCHEDULE = {"minute": "*/5", "hour": "*", "dom": "*", "month": "*", "dow": "*"}
GUARD_FIELDS = ("user", "command", "schedule", "stdout", "stderr", "enabled")
ZFS = "/usr/sbin/zfs"
ZPOOL = "/usr/sbin/zpool"
FLOCK = "/usr/bin/flock"
# One lock per replica (its target, / as _): a run still going when the next starts makes the next one end at once.
# The command derives the path from its target (@NAME@ below), so the target is written in it once.
GUARD_LOCK = "/run/homelab-iac-guard-@NAME@.lock"
# Database dumps (#761, above). The description names the target, so the exporter finds the file without this one
# (services/observability/truenas-exporter.py: DUMP_PREFIX, "<name> -> <target>").
DUMP_FIELDS = {"name", "app", "service", "target", "schedule", "enabled"}
DUMP_PREFIX = "homelab-iac database dump: "
DUMP_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
DUMP_SERVICE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,62}")
DUMP_FIELDS_COMPARED = ("user", "command", "schedule", "stdout", "stderr", "enabled")
DOCKER = "/usr/bin/docker"
DUMP_LOCK = "/run/homelab-iac-dump-@NAME@.lock"
# An observed dataset's declarable ACL properties (#982) and their values as pool.dataset.update takes them; the
# combinations TrueNAS's middleware refuses are refused here too; ACLINHERIT_SET is what it adds with each acltype.
OBSERVED_ACL = {"acltype": ("NFSV4", "POSIX", "OFF"), "aclmode": ("PASSTHROUGH", "RESTRICTED", "DISCARD")}
ACLINHERIT_SET = {"NFSV4": "PASSTHROUGH", "POSIX": "DISCARD", "OFF": "DISCARD"}
ACL_PROPERTIES = (*OBSERVED_ACL, "aclinherit")
DATASET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*(/[A-Za-z0-9][A-Za-z0-9_.:-]*)+")
# TrueNAS refuses a cron command longer than this (cronjob.create/update: "data.command: String should have at most
# 1024 characters", #797). load() refuses a file whose guard or dump command would exceed it, before any connection,
# so an apply never stops half way on it. The templates below are written tight for that reason: every name is set
# once in a shell variable (T target, P pool, N dump name, a "ix-<app> <service>"), the names the tool checked
# (DATASET_NAME, DUMP_NAME, DUMP_SERVICE: no whitespace, quote or glob character) are left unquoted, and there is no
# `%` (cron reads an unescaped one as a newline). With today's text a guard leaves 183 characters for its target, a
# dump 116 for its name, app, service and target together (tests/truenas-storage.py measures both).
COMMAND_MAX = 1024
# One line (TrueNAS removes newlines and runs `sudo -H -u root sh -c '<command> > /dev/null'`). First, without
# waiting: the replica's lock (flock -n -E 75; held by a run still going, flock exits 75 and this run ends at once,
# exit 0: runs never pile up or overlap; any other failure, a lock file that cannot be opened or a flock that is gone
# after an update, exits non-zero with a line on stderr, so TrueNAS marks the job failed and mails it), then the destination
# pool's health (zpool list, expected to answer on a suspended pool, not yet seen live, where zfs hold and
# release would block): anything but ONLINE or DEGRADED ends the run at once, exit 0, a line on stdout (hidden), since
# the pool's own state is alerted (TrueNASPoolUnhealthy) and a mail every 5 minutes would say nothing more. Then per
# dataset of the replica, its snapshots oldest first (createtxg); the newest gets the tag unless it has it, then every
# older one that has it is released. Hold before release: a moment with two held, never one with none. The replica's
# datasets are listed first, apart (#793: inside the pipeline a failing listing was hidden by the loop's status, exit 0):
# a replica not received yet ("dataset does not exist") is skipped silently; any other zfs or zpool failure ends the run
# non-zero (TrueNAS marks the job failed and mails its stderr).
GUARD_TEMPLATE = (
    "T=@TARGET@;exec 9>@LOCK@||exit 1;@FLOCK@ -n -E 75 9;r=$?;"
    "[ $r = 75 ]&&exit 0;[ $r = 0 ]||{ echo \"guard: flock exited $r\">&2;exit 1;};"
    "P=@POOL@;h=$(@ZPOOL@ list -H -o health $P)||exit 1;"
    "case $h in ONLINE|DEGRADED);;*)echo \"guard skipped: $P is $h\";exit 0;;esac;"
    "z=@ZFS@;t=@TAG@;l=$($z list -H -o name -t filesystem -r $T 2>&1)||{ case $l in "
    "*'dataset does not exist'*)exit 0;;esac;echo \"guard: zfs list of $T failed: $l\">&2;exit 1;};"
    "echo \"$l\"|while read -r f;do "
    "s=$($z list -H -o name -t snapshot -s createtxg -d 1 \"$f\")||exit 1;[ -n \"$s\" ]||continue;"
    "n=$(echo \"$s\"|tail -n 1);"
    "$z holds -H \"$n\"|cut -f 2|grep -qxF $t||$z hold $t \"$n\"||exit 1;"
    "$z holds -H $s|awk -F '\\t' -v t=$t -v n=\"$n\" '$2==t&&$1!=n{print $1}'|"
    "while read -r h;do $z release $t \"$h\"||exit 1;done||exit 1;done")


# One line, as the guard's (TrueNAS runs it with sh as root, stdout discarded). First the dump's lock (busy: this run
# ends at once, exit 0; any other flock failure: stderr, exit 1), then the target pool's health (anything but ONLINE or
# DEGRADED: skipped, exit 0, the pool's own alert says it), then the target: mounted, at /mnt/<target>, or refused (a
# zfs that cannot answer is refused the same way). Then exactly one running container of the compose service (TrueNAS
# names an app's project ix-<app>), or refused. pg_dump runs in it as the container's POSTGRES_USER on its local socket
# (no password crosses the command line), custom format, into <name>.dump.partial (mode 0600); only a successful run
# that wrote something replaces <name>.dump, so a failure leaves the previous dump in place and says so on stderr
# (TrueNAS mails it).
DUMP_TEMPLATE = (
    "N=@NAME@;exec 9>@LOCK@||exit 1;@FLOCK@ -n -E 75 9;r=$?;"
    "[ $r = 75 ]&&exit 0;[ $r = 0 ]||{ echo \"dump: flock exited $r\">&2;exit 1;};"
    "P=@POOL@;h=$(@ZPOOL@ list -H -o health $P)||exit 1;"
    "case $h in ONLINE|DEGRADED);;*)echo \"dump skipped: $P is $h\";exit 0;;esac;"
    "T=@TARGET@;d=/mnt/$T;[ \"$(@ZFS@ get -H -o value mounted,mountpoint $T|tr '\\n' ' ')\" = \"yes $d \" ]||"
    "{ echo \"dump: $T is not mounted at $d\">&2;exit 1;};"
    "f=$d/$N.dump;p=$f.partial;rm -f $p;D=@DOCKER@;a=\"ix-@APP@ @SERVICE@\";set -- $a;"
    "c=$($D ps -q -f label=com.docker.compose.project=$1 -f label=com.docker.compose.service=$2)||exit 1;"
    "set -- $c;[ $# = 1 ]||{ echo \"dump: not exactly one running container of $a\">&2;exit 1;};umask 077;"
    "if $D exec $c sh -c 'exec pg_dump -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\" -Fc'>$p&&[ -s $p ];"
    "then mv -f $p $f;else rm -f $p;echo \"dump: pg_dump in $a failed; the previous dump is kept\">&2;exit 1;fi")


class Invalid(Exception):
    pass


def die(message, code=1):
    print(f"truenas-storage: {message}", file=sys.stderr)
    sys.exit(code)


def connect():
    """The exporter's WebSocket session (scripts/truenas_session.py); without TRUENAS_API_KEY: die."""
    return truenas_session.connect(die)


def size(value):
    """Bytes from 536870912000, "500GiB", "64K" or "1M" (units are binary)."""
    if isinstance(value, bool):
        raise Invalid(f"not a size: {value!r}")
    if isinstance(value, int):
        return value
    match = re.fullmatch(r"\s*(\d+)\s*([KMGT]?)(I?B)?\s*", str(value), re.I)
    if not match:
        raise Invalid(f"not a size: {value!r}")
    return int(match.group(1)) * 1024 ** " KMGT".index(match.group(2).upper() or " ")


def block(count):
    """A block size as TrueNAS writes it: 16K, 1M."""
    for unit, power in (("M", 2), ("K", 1)):
        if count and count % 1024 ** power == 0:
            return f"{count // 1024 ** power}{unit}"
    return str(count)


def human(count):
    return f"{count / GiB:.1f} GiB" if count >= GiB else block(count) if count else "none"


def shown(key, value):
    return human(value) if key in SIZES or key in BLOCKS else value


def load(path=FILE):
    """The file, checked, with sizes in bytes and parents before children; raises Invalid listing every problem."""
    document = yaml.safe_load(Path(path).read_text()) or {}
    problems = []
    pools = document.get("pools") or []
    if not pools or not all(isinstance(p, str) and p and "/" not in p for p in pools):
        problems.append("pools: a list of pool names")
    datasets, names = [], set()
    for entry in document.get("datasets") or []:
        name, kind = str(entry.get("name") or ""), entry.get("type")
        where = name or "a dataset without a name"
        if kind not in FIELDS:
            problems.append(f"{where}: type is filesystem or volume")
            continue
        if "/" not in name or name.split("/")[0] not in pools:
            problems.append(f"{where}: not under one of the pools {pools}")
        if name in names:
            problems.append(f"{where}: listed twice")
        names.add(name)
        unknown = set(entry) - FIELDS[kind]
        if unknown:
            problems.append(f"{where}: not a field of a {kind}: {', '.join(sorted(unknown))}")
        wanted = {"name": name, "type": kind}
        try:
            for key in SIZES + BLOCKS:
                if key in ("quota", "refquota") and entry.get(key) == "none":
                    wanted[key] = 0   # no ceiling (TrueNAS takes 0)
                elif key in entry:
                    wanted[key] = size(entry[key])
        except Invalid as error:
            problems.append(f"{where}: {error}")
            continue
        for key in ("quota", "refquota"):
            if key in wanted and 0 < wanted[key] < GiB or entry.get(key) in (0, "0"):
                problems.append(f"{where}: {key} is at least 1 GiB (TrueNAS's minimum), or none")
        record = wanted.get("recordsize")
        if record is not None and (record & (record - 1) or not 512 <= record <= 16 * 1024 ** 2):
            problems.append(f"{where}: recordsize is a power of two from 512 to 16M")
        if kind == "volume":
            if "volsize" not in wanted or not isinstance(entry.get("sparse"), bool) or "volblocksize" not in wanted:
                problems.append(f"{where}: a volume states volsize, sparse (true or false) and volblocksize")
            elif block(wanted["volblocksize"]) not in VOLBLOCKSIZES:
                problems.append(f"{where}: volblocksize is one of {', '.join(VOLBLOCKSIZES)}")
            elif wanted["volsize"] % wanted["volblocksize"]:
                problems.append(f"{where}: volsize is a multiple of volblocksize")
            else:
                wanted["sparse"] = entry["sparse"]
        if "compression" in entry:
            wanted["compression"] = str(entry["compression"]).upper()
            if not COMPRESSION.fullmatch(wanted["compression"]):
                problems.append(f"{where}: compression {entry['compression']!r} is not one TrueNAS knows")
        if "comments" in entry:
            wanted["comments"] = str(entry["comments"])
        if "owner" in entry:
            owner = entry["owner"] if isinstance(entry["owner"], dict) else {}
            ids_ok = all(isinstance(owner.get(k), int) and not isinstance(owner.get(k), bool) and 0 <= owner[k] <= 2147483647
                         for k in ("user", "group"))
            mode = str(owner.get("mode", ""))
            if set(owner) != {"user", "group", "mode"} or not ids_ok or not re.fullmatch(r"0?[0-7]{3}", mode):
                problems.append(f"{where}: owner is {{user: <uid>, group: <gid>, mode: \"0750\"}} (numeric ids, octal mode)")
            else:
                wanted["owner"] = {"user": owner["user"], "group": owner["group"], "mode": int(mode, 8)}
        datasets.append(wanted)
    filesystems = {d["name"] for d in datasets if d["type"] == "filesystem"}
    shares, paths = [], set()
    for entry in document.get("nfs") or []:
        path = str(entry.get("path") or "")
        where = path or "an NFS share without a path"
        unknown = set(entry) - NFS_FIELDS
        if unknown:
            problems.append(f"{where}: not a field of an NFS share: {', '.join(sorted(unknown))}")
        if not path.startswith("/mnt/") or path[5:] not in filesystems:
            problems.append(f"{where}: an NFS share exports /mnt/<a filesystem of this file>")
        if path in paths:
            problems.append(f"{where}: listed twice")
        paths.add(path)
        if any(entry.get(k) for k in ("maproot_user", "maproot_group")) and any(entry.get(k) for k in ("mapall_user", "mapall_group")):
            problems.append(f"{where}: maproot or mapall, not both")
        if not entry.get("hosts") and not entry.get("networks"):
            problems.append(f"{where}: name the hosts or networks allowed; empty lists let everyone in")
        shares.append({key: sorted(str(v) for v in value) if key in NFS_LISTS else value for key, value in entry.items()})
    observed, acl = [], {}
    for item in document.get("observed") or []:
        name = str(item.get("name") or "") if isinstance(item, dict) else str(item)
        if name in observed:
            problems.append(f"observed {name}: listed twice")
        observed.append(name)
        if isinstance(item, dict) and name.split("/")[0] not in pools:
            problems.append(f"observed {name or '(no name)'}: acltype and aclmode are declared only on a dataset of the "
                            f"file's pools ({', '.join(map(str, pools))})")
        elif isinstance(item, dict):
            declared = {key: str(item.get(key) or "").upper() for key in OBSERVED_ACL}
            if set(item) != {"name", *OBSERVED_ACL}:
                problems.append(f"observed {name or '(no name)'}: an entry with more than its name is "
                                "{name, acltype, aclmode}, both properties and nothing else")
            elif any(declared[key] not in values for key, values in OBSERVED_ACL.items()):
                problems.append(f"observed {name}: acltype is one of {', '.join(OBSERVED_ACL['acltype'])}, aclmode one of "
                                f"{', '.join(OBSERVED_ACL['aclmode'])}")
            elif (declared["acltype"] == "NFSV4") == (declared["aclmode"] == "DISCARD"):
                problems.append(f"observed {name}: acltype {declared['acltype']} with aclmode {declared['aclmode']}: TrueNAS "
                                "takes DISCARD with POSIX or OFF only, and never with NFSV4")
            else:
                acl[name] = declared
    for name in observed:
        if "/" not in name or name in names:
            problems.append(f"observed {name}: a dataset path that this file does not declare")
    tasks, replications = load_tasks(document, names | set(observed), names, pools, problems)
    dumps = load_dumps(document, datasets, replications, problems)
    if not problems:
        problems += command_lengths(replications, dumps)
    if problems:
        raise Invalid("\n".join(problems))
    datasets.sort(key=lambda d: d["name"].count("/"))  # parents first, file order otherwise (the sort is stable)
    return {"pools": list(pools), "datasets": datasets, "nfs": shares, "observed": observed, "acl": acl,
            "snapshot_tasks": tasks, "replications": replications, "dumps": dumps}


def command_lengths(replications, dumps):
    """The cron commands the file would make TrueNAS hold, each against COMMAND_MAX: one problem per command too long,
    naming its job and its length (#797: refused here, before any write, instead of by cronjob.create half way)."""
    problems = []
    for job in [guard_job(r) for r in replications] + [dump_job(d) for d in dumps]:
        if len(job["command"]) > COMMAND_MAX:
            problems.append(f"cron job '{job['description']}': its command is {len(job['command'])} characters, TrueNAS "
                            f"takes at most {COMMAND_MAX} (shorten the names it holds)")
    return problems


def lifetime(value):
    """(lifetime_value, lifetime_unit) from "48h", "35d", "2w", "6m" or "1y"; Invalid otherwise."""
    match = re.fullmatch(r"\s*([1-9]\d*)\s*([hdwmy])\s*", str(value))
    if not match:
        raise Invalid(f"a lifetime is a number and h, d, w, m or y: {value!r}")
    return int(match.group(1)), UNITS[match.group(2)]


def cron_field(value):
    """A cron field as TrueNAS compares it: "0" and "00" are the same minute."""
    text = str(value).strip()
    return str(int(text)) if text.isdigit() else text


def cron(schedule, defaults=CRON_DEFAULTS, keys=CRON_KEYS + ("begin", "end")):
    """A schedule with TrueNAS's defaults filled in, numbers normalized; Invalid for unknown keys."""
    schedule = schedule or {}
    if not isinstance(schedule, dict) or set(schedule) - set(keys):
        raise Invalid(f"a schedule has the keys {', '.join(keys)}: {schedule!r}")
    full = {key: str(schedule.get(key, defaults.get(key, "*"))) for key in keys}
    return {key: cron_field(value) if key in CRON_KEYS else value for key, value in full.items()}


def guard_command(target):
    """The guard's command for the replica `target` (GUARD_TEMPLATE)."""
    if not DATASET_NAME.fullmatch(str(target)):
        raise Invalid(f"{target!r}: not a dataset name the guard can name in a shell command")
    lock = GUARD_LOCK.replace("@NAME@", "$(echo $T|tr / _)")   # the same path as target.replace("/", "_")
    return (GUARD_TEMPLATE.replace("@LOCK@", lock).replace("@FLOCK@", FLOCK).replace("@ZPOOL@", ZPOOL)
            .replace("@POOL@", target.split("/")[0]).replace("@ZFS@", ZFS).replace("@TAG@", GUARD_TAG)
            .replace("@TARGET@", target))


def guard_job(rep):
    """cronjob.create's argument for a replication's guard. Enabled whatever the replication's state: a hold on its
    newest copy costs nothing while the replication is off. stdout hidden (it prints nothing), stderr mailed."""
    return {"description": GUARD_PREFIX + rep["name"], "user": "root", "command": guard_command(rep["target"]),
            "schedule": dict(GUARD_SCHEDULE), "stdout": True, "stderr": False, "enabled": True}


def dump_command(dump):
    """The command of a dump (DUMP_TEMPLATE); every name it holds checked again, as it is put in a shell command."""
    if not (DUMP_NAME.fullmatch(dump["name"]) and DUMP_NAME.fullmatch(dump["app"]) and DUMP_SERVICE.fullmatch(dump["service"])
            and DATASET_NAME.fullmatch(dump["target"])):
        raise Invalid(f"dump {dump['name']!r}: a name, app, service or target the command cannot hold")
    return (DUMP_TEMPLATE.replace("@LOCK@", DUMP_LOCK.replace("@NAME@", "$N")).replace("@FLOCK@", FLOCK)
            .replace("@ZPOOL@", ZPOOL).replace("@POOL@", dump["target"].split("/")[0]).replace("@ZFS@", ZFS)
            .replace("@DOCKER@", DOCKER).replace("@APP@", dump["app"]).replace("@SERVICE@", dump["service"])
            .replace("@TARGET@", dump["target"]).replace("@NAME@", dump["name"]))


def dump_job(dump):
    """cronjob.create's argument for a dump: as root, stdout hidden (only a skip prints), stderr mailed."""
    return {"description": f"{DUMP_PREFIX}{dump['name']} -> {dump['target']}", "user": "root", "command": dump_command(dump),
            "schedule": dict(dump["schedule"]), "stdout": True, "stderr": False, "enabled": dump["enabled"]}


def load_dumps(document, datasets, replications, problems):
    """The file's database dumps, checked; problems are appended."""
    dumps, names = [], set()
    filesystems = {d["name"] for d in datasets if d["type"] == "filesystem"}
    received = [r["target"] for r in replications]
    for entry in document.get("dumps") or []:
        entry = entry if isinstance(entry, dict) else {}
        name = str(entry.get("name") or "")
        where = f"dump {name or '(no name)'}"
        for key in sorted(set(entry) - DUMP_FIELDS):
            problems.append(f"{where}: not a field of a dump: {key}")
        if not DUMP_NAME.fullmatch(name) or name in names:
            problems.append(f"{where}: a name of lower-case letters, digits and -, once")
        names.add(name)
        app, service, target = str(entry.get("app") or ""), str(entry.get("service") or ""), str(entry.get("target") or "")
        if not DUMP_NAME.fullmatch(app):
            problems.append(f"{where}: app is the TrueNAS app's name (lower-case letters, digits and -)")
        if not DUMP_SERVICE.fullmatch(service):
            problems.append(f"{where}: service is the compose service of the app's PostgreSQL")
        if target not in filesystems or not DATASET_NAME.fullmatch(target):
            problems.append(f"{where}: target {target or '(none)'} is a filesystem this file declares")
        elif any(target == r or target.startswith(r + "/") or r.startswith(target + "/") for r in received):
            problems.append(f"{where}: target {target} is or holds a replica: a receive would roll its files back")
        if not isinstance(entry.get("enabled", True), bool):
            problems.append(f"{where}: enabled is true or false")
        try:
            schedule = cron(entry.get("schedule"), {}, CRON_KEYS)
        except Invalid as error:
            problems.append(f"{where}: {error}")
            continue
        if "schedule" not in entry or any(not re.fullmatch(r"[0-9]{1,2}", schedule[k]) for k in ("minute", "hour")):
            problems.append(f"{where}: schedule gives a fixed minute and hour (one dump a day at most, its age alerted)")
        dumps.append({"name": name, "app": app, "service": service, "target": target, "schedule": schedule,
                      "enabled": entry.get("enabled", True) is not False})
    return dumps


def describe_schedule(schedule):
    return " ".join(schedule[k] for k in CRON_KEYS)


def load_tasks(document, readable, declared, pools, problems):
    """The snapshot tasks and replications of the file, checked; problems are appended."""
    tasks, keys = [], set()
    for entry in document.get("snapshot_tasks") or []:
        entry = entry if isinstance(entry, dict) else {}
        dataset, schema = str(entry.get("dataset") or ""), str(entry.get("naming_schema") or "")
        where = f"snapshot task {dataset} {schema}".strip()
        for key in set(entry) - TASK_FIELDS:
            if key in UNSAFE and entry[key] != UNSAFE[key][0]:
                problems.append(f"{where}: {key} {entry[key]!r} refused: {UNSAFE[key][1]}")
            elif key not in UNSAFE:
                problems.append(f"{where}: not a field of a snapshot task: {key}")
        if dataset not in readable:
            problems.append(f"{where}: {dataset or 'its dataset'} is neither declared nor under `observed`")
        if not all(code in schema for code in ("%Y", "%m", "%d", "%H", "%M")) or "/" in schema or "@" in schema:
            problems.append(f"{where}: naming_schema holds %Y, %m, %d, %H and %M (a snapshot name, no / or @)")
        if (dataset, schema) in keys:
            problems.append(f"{where}: listed twice")
        keys.add((dataset, schema))
        if not isinstance(entry.get("recursive"), bool):
            problems.append(f"{where}: recursive is true or false")
        try:
            value, unit = lifetime(entry.get("lifetime"))
            schedule = cron(entry.get("schedule"))
        except Invalid as error:
            problems.append(f"{where}: {error}")
            continue
        tasks.append({"dataset": dataset, "naming_schema": schema, "recursive": entry.get("recursive") is True,
                      "exclude": [], "lifetime_value": value, "lifetime_unit": unit, "schedule": schedule,
                      "allow_empty": True, "enabled": entry.get("enabled", True) is not False})
    replications, names = [], set()
    by_schema = {}
    for task in tasks:
        by_schema.setdefault(task["naming_schema"], []).append(task)
    for entry in document.get("replications") or []:
        entry = entry if isinstance(entry, dict) else {}
        name = str(entry.get("name") or "")
        where = f"replication {name or '(no name)'}"
        for key in set(entry) - REPLICATION_FIELDS:
            if key in UNSAFE and entry[key] != UNSAFE[key][0]:
                problems.append(f"{where}: {key} {entry[key]!r} refused: {UNSAFE[key][1]}")
            elif key not in UNSAFE:
                problems.append(f"{where}: not a field of a replication: {key}")
        if not name or name in names:
            problems.append(f"{where}: a name, once")
        names.add(name)
        source, target = str(entry.get("source") or ""), str(entry.get("target") or "")
        if source not in readable:
            problems.append(f"{where}: source {source or '(none)'} is neither declared nor under `observed`")
        parent = target.rsplit("/", 1)[0] if "/" in target else ""
        if target in declared or parent not in declared or target.split("/")[0] not in pools:
            problems.append(f"{where}: target {target or '(none)'} is a new child of a dataset this file declares "
                            "(the receive creates it; the parent holds its quota)")
        if target and not DATASET_NAME.fullmatch(target):
            problems.append(f"{where}: target {target!r} is not a plain dataset name (its guard names it in a shell command)")
        if source.split("/")[0] == target.split("/")[0]:
            problems.append(f"{where}: target on the source's own pool: a replica on the same disk is no backup")
        if target == source or target.startswith(source + "/") or source.startswith(target + "/"):
            problems.append(f"{where}: source and target overlap")
        if not isinstance(entry.get("recursive"), bool):
            problems.append(f"{where}: recursive is true or false")
        bound = []
        for schema in entry.get("snapshot_tasks") or []:
            found = [t for t in by_schema.get(str(schema), []) if t["dataset"] == source]
            if not found:
                problems.append(f"{where}: no snapshot task of {source} with naming_schema {schema}")
            else:
                bound.append((source, str(schema)))
                if found[0]["recursive"] != entry.get("recursive"):
                    problems.append(f"{where}: recursive differs from its snapshot task {schema}")
        if not bound:
            problems.append(f"{where}: snapshot_tasks names the snapshot tasks it sends (by naming_schema)")
        try:
            value, unit = lifetime(entry.get("lifetime"))
            extra = []
            for item in entry.get("lifetimes") or []:
                item = item if isinstance(item, dict) else {}
                if set(item) != {"schedule", "lifetime"}:
                    raise Invalid(f"a lifetimes entry is {{schedule, lifetime}}: {item!r}")
                item_value, item_unit = lifetime(item["lifetime"])
                extra.append({"schedule": cron(item["schedule"], {}, CRON_KEYS), "lifetime_value": item_value,
                              "lifetime_unit": item_unit})
        except Invalid as error:
            problems.append(f"{where}: {error}")
            continue
        replications.append({"name": name, "source": source, "target": target, "recursive": entry.get("recursive") is True,
                             "snapshot_tasks": bound, "lifetime_value": value, "lifetime_unit": unit, "lifetimes": extra,
                             "enabled": entry.get("enabled", True) is not False})
    return tasks, replications


def live_value(dataset, key):
    """A property of pool.dataset.query as the file writes it: bytes for sizes and blocks, upper case for compression."""
    prop = dataset.get(key)
    if prop is None and key == "comments":
        # TrueNAS 25.10.7 returns the comment only under user_properties (observed live, 2026-12-04).
        prop = (dataset.get("user_properties") or {}).get("comments")
    if not isinstance(prop, dict):
        return prop
    if key in SIZES or key in ("used", "usedbydataset", "available"):
        value = prop.get("parsed")
        if value is None:
            value = prop.get("rawvalue")
        try:
            return int(value or 0)  # "none" is no quota or reservation
        except (TypeError, ValueError):
            return 0
    if key in BLOCKS:
        raw = prop.get("rawvalue")
        return int(raw) if raw and str(raw).isdigit() else size(prop.get("value") or prop.get("parsed"))
    if key == "compression":
        return str(prop.get("value") or prop.get("rawvalue") or "").upper()
    if key == "comments":
        # The comment as written: `value` may come upper-cased (a clone's origin does, #765); rawvalue and parsed keep it.
        for field in ("rawvalue", "parsed", "value"):
            if isinstance(prop.get(field), str) and prop[field] not in ("", "-"):
                return prop[field]
        return ""
    return prop["value"] if prop.get("value") is not None else prop.get("parsed") or ""


def sparse(dataset):
    """A zvol is sparse when nothing reserves its size (ZFS reserves volsize plus metadata for a thick one)."""
    return live_value(dataset, "refreservation") < live_value(dataset, "volsize")


def create_payload(wanted):
    """pool.dataset.create's PoolDatasetCreateFilesystem or PoolDatasetCreateVolume."""
    payload = {"name": wanted["name"], "type": wanted["type"].upper()}
    for key, value in wanted.items():
        if key in SIZES or key in COMMON or key == "sparse":
            payload[key] = value
        elif key in BLOCKS:
            payload[key] = block(value)
    return payload


def compare_dataset(wanted, live):
    """(changes as (key, live, wanted) for display, pool.dataset.update payload, refusals)."""
    name, changes, payload, refusals = wanted["name"], [], {}, []
    if live.get("type") != wanted["type"].upper():
        return [], {}, [f"{name}: is a {str(live.get('type')).lower()} on TrueNAS, the file says {wanted['type']}; the type is fixed at creation"]
    for key, value in wanted.items():
        if key in ("name", "type", "owner"):
            continue
        if key == "sparse":
            current = sparse(live)
            if current != value:
                changes.append(("sparse", current, value))
                payload["refreservation"] = 0 if value else wanted["volsize"]
            continue
        current = live_value(live, key)
        if current == value:
            continue
        changes.append((key, shown(key, current), shown(key, value)))
        if key == "volsize" and value < current:
            refusals.append(f"{name}: volsize {human(current)} -> {human(value)} would shrink the zvol and cut its data")
        elif key == "volblocksize":
            refusals.append(f"{name}: volblocksize {human(current)} -> {human(value)}: fixed at creation")
        elif key in ("quota", "refquota"):
            used = live_value(live, "used" if key == "quota" else "usedbydataset")
            if value and value < used:   # 0: the ceiling removed
                refusals.append(f"{name}: {key} {human(value)} would be below the {human(used)} already used")
        payload[key] = block(value) if key in BLOCKS else value
    return changes, payload, refusals


def owner_text(uid, gid, mode):
    return f"{uid}:{gid} {mode:04o}"


def setperm_payload(path, owner):
    """filesystem.setperm's FilesystemSetpermArgs: owner and mode of the directory itself, nothing below it."""
    return {"path": path, "uid": owner["user"], "gid": owner["group"], "mode": f"{owner['mode']:03o}",
            "options": {"recursive": False, "traverse": False, "stripacl": False}}


def plan_owner(session, wanted, exists):
    """(action or None, refusals) for a dataset's owner; prints the difference."""
    name, owner = wanted["name"], wanted["owner"]
    path = f"/mnt/{name}"
    target = owner_text(owner["user"], owner["group"], owner["mode"])
    if not exists:
        print(f"  owner: set to {target} after creation")
        return ("filesystem.setperm", path, setperm_payload(path, owner)), []
    state = session.call("filesystem.stat", path)
    current = (state["uid"], state["gid"], state["mode"] & 0o7777)
    if current == (owner["user"], owner["group"], owner["mode"]):
        return None, []
    print(f"  owner: {owner_text(*current)} -> {target}")
    if state.get("type") != "DIRECTORY" or not state.get("is_mountpoint"):
        return None, [f"{name}: {path} is not the dataset's mounted directory; its owner is not set from here"]
    if state.get("acl"):
        return None, [f"{name}: {path} carries an extended ACL; setting a mode would need it stripped, done by hand"]
    if session.call("filesystem.listdir", path, [], {"select": ["name"], "limit": 1}):
        return None, [f"{name}: holds files already and its owner is {owner_text(*current)}; change it by hand (recursively) if intended"]
    return ("filesystem.setperm", path, setperm_payload(path, owner)), []


COMPARED_TASK = ("recursive", "exclude", "lifetime_value", "lifetime_unit", "schedule", "allow_empty", "enabled")


def task_key(task):
    return task["dataset"], task["naming_schema"]


def task_payload(task):
    """pool.snapshottask.create's argument."""
    return {"dataset": task["dataset"], "naming_schema": task["naming_schema"],
            **{key: task[key] for key in COMPARED_TASK}}


def live_task(entry):
    """A pool.snapshottask.query entry as the file writes a task."""
    out = {key: entry.get(key) for key in COMPARED_TASK}
    out["exclude"] = list(entry.get("exclude") or [])
    schedule = {k: v for k, v in (entry.get("schedule") or {}).items() if k in CRON_DEFAULTS}
    out["schedule"] = cron(schedule)
    return out


def describe_task(task):
    return (f"{'recursive, ' if task['recursive'] else ''}schedule {describe_schedule(task['schedule'])}, "
            f"kept {task['lifetime_value']} {task['lifetime_unit']}{'' if task['enabled'] else ', disabled'}")


def replication_payload(rep):
    """replication.create's argument without the snapshot task ids (resolved when applied)."""
    payload = {"name": rep["name"], "source_datasets": [rep["source"]], "target_dataset": rep["target"],
               "recursive": rep["recursive"], "auto": True, "schedule": None, "properties": True, "encryption": False,
               "lifetime_value": rep["lifetime_value"], "lifetime_unit": rep["lifetime_unit"],
               "lifetimes": rep["lifetimes"], "enabled": rep["enabled"]}
    payload.update({key: value for key, (value, _) in UNSAFE.items()})
    return payload


def live_lifetimes(entries):
    return [{"schedule": cron({k: v for k, v in (e.get("schedule") or {}).items() if k in CRON_KEYS}, {}, CRON_KEYS),
             "lifetime_value": e.get("lifetime_value"), "lifetime_unit": e.get("lifetime_unit")} for e in entries or []]


def compare_replication(rep, live, live_ids):
    """(changes as (key, live, wanted), update payload without task ids, refusals, ids differ)."""
    name, wanted = rep["name"], replication_payload(rep)
    refusals = []
    if live.get("source_datasets") != wanted["source_datasets"] or live.get("target_dataset") != wanted["target_dataset"]:
        refusals.append(f"replication {name}: source or target differ on TrueNAS ({live.get('source_datasets')} -> "
                        f"{live.get('target_dataset')}); they are never changed in place (a new replication, a new name)")
        return [], {}, refusals, False
    changes, payload = [], {}
    for key, value in wanted.items():
        if key in ("name", "source_datasets", "target_dataset"):
            continue
        current = live_lifetimes(live.get(key)) if key == "lifetimes" else live.get(key)
        if key in ("exclude",):
            current = list(current or [])
        if current != value:
            note = f" (unsafe: {UNSAFE[key][1]})" if key in UNSAFE else ""
            changes.append((key, current, f"{value}{note}"))
            payload[key] = value
    ids = sorted(task.get("id") if isinstance(task, dict) else task for task in live.get("periodic_snapshot_tasks") or [])
    differ = None in live_ids or ids != sorted(live_ids)
    if differ:
        changes.append(("periodic_snapshot_tasks", ids, f"the tasks {', '.join(s for _, s in rep['snapshot_tasks'])}"))
    return changes, payload, refusals, differ


def plan_tasks(session, document, live):
    """Snapshot tasks and replications: (actions, refusals); prints the differences."""
    actions, refusals = [], []
    by_key = {}
    for entry in session.call("pool.snapshottask.query"):
        by_key.setdefault(task_key(entry), []).append(entry)
    ids = {}
    for task in document["snapshot_tasks"]:
        key, where = task_key(task), f"snapshot task {task['dataset']} {task['naming_schema']}"
        found = by_key.get(key, [])
        if len(found) > 1:
            refusals.append(f"{where}: {len(found)} tasks on TrueNAS have this dataset and naming schema; keep one")
            continue
        if not found:
            print(f"{where}: create, {describe_task(task)}")
            actions.append(("pool.snapshottask.create", key, task_payload(task)))
            ids[key] = None
            continue
        (entry,) = found
        ids[key] = entry["id"]
        current = live_task(entry)
        changes = {k: v for k, v in task_payload(task).items() if k in COMPARED_TASK and current.get(k) != v}
        print(f"{where}: " + (f"{len(changes)} to change" if changes else "no change"))
        for k, v in changes.items():
            print(f"  {k}: {current.get(k)} -> {v}")
        if changes:
            actions.append(("pool.snapshottask.update", entry["id"], changes))
    for key in sorted(set(by_key) - set(ids)):
        for entry in by_key[key]:
            print(f"snapshot task {key[0]} {key[1]} (id {entry['id']}): on TrueNAS, not in the file (left alone)")
    by_name = {}
    for entry in session.call("replication.query"):
        by_name.setdefault(entry.get("name"), []).append(entry)
    # The replications' writes are queued apart and run after their guards' (#797): an apply that stops at a guard
    # (TrueNAS refused its command) must not leave a replication running unguarded. A guard before its replica exists
    # does nothing and succeeds (the replica not received yet: skipped).
    replication_actions = []
    for rep in document["replications"]:
        where, found = f"replication {rep['name']}", by_name.get(rep["name"], [])
        wanted_ids = [ids.get(key) for key in rep["snapshot_tasks"]]
        if len(found) > 1:
            refusals.append(f"{where}: {len(found)} replications on TrueNAS have this name; keep one")
            continue
        if not found:
            if rep["target"] in live:
                refusals.append(f"{where}: its target {rep['target']} exists already; a replication starts only into a "
                                "target it creates (never over an unrelated dataset)")
                continue
            print(f"{where}: create, {rep['source']} -> {rep['target']}{' recursive' if rep['recursive'] else ''}, after "
                  f"{', '.join(s for _, s in rep['snapshot_tasks'])}, destination keeps {rep['lifetime_value']} "
                  f"{rep['lifetime_unit']}" + "".join(f", {describe_schedule(l['schedule'])}: {l['lifetime_value']} "
                                                      f"{l['lifetime_unit']}" for l in rep["lifetimes"])
                  + ", read-only, never from scratch, source snapshots held until sent")
            replication_actions.append(("replication.create", rep["name"], replication_payload(rep), rep["snapshot_tasks"]))
            continue
        (entry,) = found
        changes, payload, refused, differ = compare_replication(rep, entry, wanted_ids)
        refusals += refused
        if refused:
            continue
        print(f"{where}: " + (f"{len(changes)} to change" if changes else "no change"))
        for k, old, new in changes:
            print(f"  {k}: {old} -> {new}")
        if changes:
            replication_actions.append(("replication.update", entry["id"], payload, rep["snapshot_tasks"] if differ else None))
    for name in sorted(set(by_name) - {r["name"] for r in document["replications"]}):
        for entry in by_name[name]:
            print(f"replication {name} (id {entry['id']}): on TrueNAS, not in the file (left alone)")
    crons = session.call("cronjob.query")
    guards = [(guard_job(rep), f"guard of replication {rep['name']}",
               f"a cron job as root every 5 minutes: a ZFS hold {GUARD_TAG} on the newest snapshot of each dataset of "
               f"{rep['target']}, released from the older ones") for rep in document["replications"]]
    plan_crons(crons, GUARD_PREFIX, guards, GUARD_FIELDS, actions, refusals)
    actions += replication_actions
    dumps = [(dump_job(dump), f"dump {dump['name']}",
              f"a cron job as root at {describe_schedule(dump['schedule'])}: pg_dump in the container of ix-{dump['app']} "
              f"{dump['service']} into /mnt/{dump['target']}/{dump['name']}.dump" + ("" if dump["enabled"] else ", disabled"))
             for dump in document["dumps"]]
    plan_crons(crons, DUMP_PREFIX, dumps, DUMP_FIELDS_COMPARED, actions, refusals)
    return actions, refusals


def plan_crons(crons, prefix, wanted_jobs, compared, actions, refusals):
    """The cron jobs whose description starts with `prefix`: each wanted one created or corrected, by its description;
    one on TrueNAS that the file does not want is reported and left alone."""
    present = {}
    for entry in crons:
        if str(entry.get("description") or "").startswith(prefix):
            present.setdefault(entry["description"], []).append(entry)
    for wanted, where, described in wanted_jobs:
        found = present.get(wanted["description"], [])
        if len(found) > 1:
            refusals.append(f"{where}: {len(found)} cron jobs on TrueNAS have its description; keep one")
            continue
        if not found:
            print(f"{where}: create, {described}")
            actions.append(("cronjob.create", wanted["description"], wanted))
            continue
        (entry,) = found
        current = {**entry, "schedule": {k: v for k, v in (entry.get("schedule") or {}).items() if k in CRON_KEYS}}
        changes = {k: wanted[k] for k in compared if current.get(k) != wanted[k]}
        print(f"{where}: " + (f"{len(changes)} to change" if changes else "no change"))
        for k, v in changes.items():
            print(f"  {k}: {current.get(k)!r} -> {v!r}")
        if changes:
            actions.append(("cronjob.update", entry["id"], changes))
    for description in sorted(set(present) - {wanted["description"] for wanted, _, _ in wanted_jobs}):
        for entry in present[description]:
            print(f"cron job {description!r} (id {entry['id']}): on TrueNAS, not in the file (left alone)")


def plan(session, document):
    """Prints the differences; returns (actions in the order to run them, refusals)."""
    pools = {pool["name"] for pool in session.call("pool.query")}
    missing = [pool for pool in document["pools"] if pool not in pools]
    if missing:
        refusals = [f"{pool}: no such pool on TrueNAS (it has {', '.join(sorted(pools))})" for pool in missing]
        for refusal in refusals:
            print(f"REFUSED {refusal}")
        return [], refusals
    managed = set(document["pools"])
    everything = session.call("pool.dataset.query", [], {"extra": {"flat": True}})
    live = {d["id"]: d for d in everything if d["id"].split("/")[0] in managed}
    actions, refusals, owners = [], [], []
    present = {d["id"] for d in everything}
    for name in document.get("observed", []):
        if name not in present:
            refusals.append(f"observed {name}: no such dataset on TrueNAS")
    names = {d["name"] for d in document["datasets"]}
    for wanted in document["datasets"]:
        name = wanted["name"]
        if name not in live:
            parent = name.rsplit("/", 1)[0]
            if parent not in live and parent not in names:
                refusals.append(f"{name}: its parent {parent} is neither on TrueNAS nor in the file")
            details = "".join(f", {k} {shown(k, v)}" for k, v in wanted.items() if k not in ("name", "type", "comments", "owner"))
            print(f"{name}: create {wanted['type']}{details}")
            actions.append(("pool.dataset.create", name, create_payload(wanted)))
            if "owner" in wanted:
                owners.append(plan_owner(session, wanted, exists=False)[0])
            continue
        changes, payload, refused = compare_dataset(wanted, live[name])
        refusals += refused
        owner_action, owner_refused = plan_owner(session, wanted, exists=True) if "owner" in wanted and not refused else (None, [])
        refusals += owner_refused
        count = len(changes) + bool(owner_action or owner_refused)
        print(f"{name}: " + (f"{count} to change" if count else "no change"))
        for key, old, new in changes:
            print(f"  {key}: {old} -> {new}")
        if payload and not refused:
            actions.append(("pool.dataset.update", name, payload))
        if owner_action:
            owners.append(owner_action)
    actions += owners  # after every dataset exists
    for name, declared in document.get("acl", {}).items():
        if name in present:
            action, refused = plan_acl(name, declared, acl_read(session, name))
            refusals += refused
            actions += [action] if action else []
    for rep in document.get("replications", []):
        if rep["source"] in document.get("acl", {}):
            target = acl_read(session, rep["target"]) if rep["target"] in present else None
            print(replica_acl(rep, document["acl"][rep["source"]], target, rep["target"] in present))
    reported = []
    for rep in document.get("replications", []):
        if rep["target"] in live:
            reported.append(rep["target"])
            below = sum(other.startswith(rep["target"] + "/") for other in live)
            print(f"{rep['target']}: written by replication {rep['name']} (left alone{f', with {below} below it' if below else ''})")
    for name in sorted(live):
        if "/" in name and name not in names and name not in reported and not any(name.startswith(r + "/") for r in reported):
            reported.append(name)
            below = sum(other.startswith(name + "/") for other in live)
            print(f"{name}: on TrueNAS, not in the file (left alone{f', with {below} below it' if below else ''})")
    shares = {}
    for share in session.call("sharing.nfs.query"):
        shares.setdefault(share["path"], []).append(share)
    for wanted in document["nfs"]:
        path, found = wanted["path"], shares.get(wanted["path"], [])
        if len(found) > 1:
            refusals.append(f"nfs {path}: {len(found)} shares export it on TrueNAS; keep one before applying")
            continue
        if not found:
            print(f"nfs {path}: create, " + ", ".join(f"{k} {v}" for k, v in wanted.items() if k != "path"))
            actions.append(("sharing.nfs.create", path, dict(wanted)))
            continue
        (share,) = found
        changes = {key: value for key, value in wanted.items()
                   if (sorted(share.get(key) or []) if key in NFS_LISTS else share.get(key)) != value}
        print(f"nfs {path}: " + (f"{len(changes)} to change" if changes else "no change"))
        for key, value in changes.items():
            print(f"  {key}: {share.get(key)} -> {value}")
        if changes:
            actions.append(("sharing.nfs.update", share["id"], changes))
    for path in sorted(set(shares) - {s["path"] for s in document["nfs"]}):
        print(f"nfs {path}: on TrueNAS, not in the file (left alone)")
    if document.get("snapshot_tasks") or document.get("replications"):
        task_actions, task_refusals = plan_tasks(session, document, live)
        actions += task_actions
        refusals += task_refusals
    for pool in document["pools"]:
        promised = sum(d["volsize"] if d["type"] == "volume" and not d["sparse"] else d.get("quota") or d.get("refquota", 0)
                       for d in document["datasets"] if d["name"].split("/")[0] == pool)
        capacity = live_value(live[pool], "used") + live_value(live[pool], "available") if pool in live else 0
        if promised and capacity:
            print(f"{pool}: the file reserves or caps {human(promised)} of {human(capacity)} ({100 * promised / capacity:.0f} %)")
    for refusal in refusals:
        print(f"REFUSED {refusal}")
    return actions, refusals


def acl_read(session, name):
    """One dataset's acltype, aclmode and aclinherit, asked for by name (#982, as forgejo-restore.py's origin_acl):
    TrueNAS 25.10's default property set, which the plan's own query reads, answers aclinherit null, and `properties`
    limits an answer to the properties it names, so this query is separate and the plan's stays as it was. None unless
    exactly that dataset answers."""
    found = session.call("pool.dataset.query", [["id", "=", name]],
                         {"extra": {"flat": True, "retrieve_children": False, "properties": list(ACL_PROPERTIES)}})
    return found[0] if len(found) == 1 and isinstance(found[0], dict) and found[0].get("id") == name else None


def acl_states(entry):
    """The three properties' acl_state; all unread when the dataset did not answer."""
    return {key: acl_state(entry or {}, key) for key in ACL_PROPERTIES}


def acl_state(entry, key):
    """(effective value upper case, source upper case, source_info) of one property of pool.dataset.query; "" unread."""
    prop = entry.get(key)
    if not isinstance(prop, dict):
        return "", "", None
    value = next((prop[f] for f in ("value", "parsed", "rawvalue") if isinstance(prop.get(f), str) and prop[f]), "")
    return value.upper(), str(prop.get("source") or "").upper(), prop.get("source_info")


def acl_text(key, state):
    value, source, info = state
    origin = f" from {info}" if source == "INHERITED" and isinstance(info, str) and info else ""
    return f"{key} {value or 'unreadable'} ({source or 'source unreadable'}{origin})"


def plan_acl(name, declared, entry):
    """An observed dataset's declared acltype and aclmode (#982): (the action or None, refusals), printed."""
    state = acl_states(entry)
    shown_state = ", ".join(acl_text(key, state[key]) for key in state)
    refusals = []
    for key in OBSERVED_ACL:
        value, source, _ = state[key]
        if not value or not source:
            refusals.append(f"{name}: {key} or its source unreadable on TrueNAS: nothing is set")
        elif value != declared[key]:
            refusals.append(f"{name}: {key} is {value} on TrueNAS, the file declares {declared[key]}: a declaration only makes "
                            "an inherited value local, it never changes one")
    needed = ACLINHERIT_SET[declared["acltype"]]
    if not refusals and state["aclinherit"][0] != needed:
        refusals.append(f"{name}: aclinherit is {state['aclinherit'][0] or 'unreadable'}: TrueNAS's middleware adds aclinherit "
                        f"{needed} to an update of acltype {declared['acltype']}, which would change it")
    if refusals:
        print(f"{name}: ACL declaration refused ({shown_state})")
        return None, refusals
    if all(state[key][1] == "LOCAL" for key in OBSERVED_ACL):
        print(f"{name}: acltype {declared['acltype']}, aclmode {declared['aclmode']}, set locally: no change")
        return None, []
    print(f"{name}: set locally, values unchanged: {acl_text('acltype', state['acltype'])}, {acl_text('aclmode', state['aclmode'])}")
    print(f"  {acl_text('aclinherit', state['aclinherit'])}: set locally too, same value (TrueNAS adds it to the update)")
    before = {key: state[key][0] for key in state}
    marker = {"acl_before": before, "acl_seen": state}
    return ("pool.dataset.update", name, {key: declared[key] for key in OBSERVED_ACL}, marker), []


def recheck_acl(session, name, marker):
    """Right before an ACL declaration's update (review of #982): the three properties read again, values and sources;
    any difference from what the plan read refuses the update (RuntimeError, nothing set)."""
    now = acl_states(acl_read(session, name))
    if now != marker["acl_seen"]:
        raise RuntimeError(f"{name}: the ACL properties changed since the plan read them (now "
                           + ", ".join(acl_text(key, now[key]) for key in now) + "; planned on "
                           + ", ".join(acl_text(key, marker["acl_seen"][key]) for key in now)
                           + "): nothing set, plan again")


def check_acl(session, name, marker):
    """The read-back after an ACL declaration's update: acltype and aclmode unchanged and local, aclinherit unchanged."""
    state = acl_states(acl_read(session, name))
    wrong = [acl_text(key, state[key]) for key, before in marker["acl_before"].items()
             if state[key][0] != before or (key in OBSERVED_ACL and state[key][1] != "LOCAL")]
    if wrong:
        raise RuntimeError(f"{name}: read back after the update: {', '.join(wrong)}; expected "
                           + ", ".join(f"{k} {v}" + (" (LOCAL)" if k in OBSERVED_ACL else "") for k, v in marker["acl_before"].items())
                           + " (rollback: docs/guides/truenas-metrics-alerts-and-apps-as-files.md, \"ACL type declared locally\")")
    print(f"{name}: acltype {state['acltype'][0]}, aclmode {state['aclmode'][0]} set locally (read back: values unchanged, "
          f"source LOCAL; aclinherit {state['aclinherit'][0]})")


def replica_acl(rep, declared, entry, present=True):
    """Read only (#982): whether a replica of a dataset that declares acltype and aclmode carries them."""
    target = rep["target"]
    if not present:
        return f"{target}: replica of {rep['source']}, not there yet: whether it carries acltype and aclmode is not known"
    state = acl_states(entry)
    carries = all(state[k][0] == declared[k] and state[k][1] in ("RECEIVED", "LOCAL") for k in OBSERVED_ACL)
    return (f"{target}: replica of {rep['source']}: {acl_text('acltype', state['acltype'])}, {acl_text('aclmode', state['aclmode'])}: "
            + ("carries them" if carries else "does not carry them (a receive after the source holds them locally brings them)"))


def wait(session, job, what):
    """filesystem.setperm is a job: wait for its end (at most 10 minutes; one directory takes a moment); RuntimeError."""
    truenas_session.wait(session, job, what, 10)


def cmd_plan(session, document):
    actions, refusals = plan(session, document)
    return 1 if refusals else 2 if actions else 0


def cmd_apply(session, document):
    actions, refusals = plan(session, document)
    if refusals:
        print("truenas-storage: nothing applied: resolve what is refused first", file=sys.stderr)
        return 1
    done = 0
    for action in actions:
        try:
            apply_action(session, action)
        except RuntimeError as error:
            # #824: TrueNAS refused an action (or its job failed): what was applied, what failed, then what TrueNAS
            # holds now, instead of a traceback over a partly applied pool
            method, target = action[:2]
            shown_target = " ".join(target) if isinstance(target, tuple) else target
            print(f"truenas-storage: {method} {shown_target} failed: {error}; {done} of {len(actions)} action(s) "
                  "applied before it (listed above), the rest not tried", file=sys.stderr)
            read_again(session, document)
            return 1
        done += 1
    return 1 if read_again(session, document) else 0


def apply_action(session, action):
    method, target, payload = action[:3]
    acl_marker = action[3] if len(action) > 3 and isinstance(action[3], dict) and "acl_before" in action[3] else None
    if acl_marker:
        recheck_acl(session, target, acl_marker)
    if method.startswith("replication.") and (action[3] is not None):
        # The snapshot tasks exist by now (created above when new): their ids, read again.
        by_key = {task_key(t): t["id"] for t in session.call("pool.snapshottask.query")}
        payload = {**payload, "periodic_snapshot_tasks": [by_key[key] for key in action[3]]}
    if method == "filesystem.setperm":
        wait(session, session.call(method, payload), f"{target}: owner")
        print(f"{target}: owner set to {owner_text(payload['uid'], payload['gid'], int(payload['mode'], 8))}")
        return
    if method.endswith(".create"):
        session.call(method, payload)
    else:
        session.call(method, target, payload)
    if acl_marker:
        check_acl(session, target, acl_marker)
        return
    what = ("snapshot task" if "snapshottask" in method else "replication" if method.startswith("replication")
            else "guard cron job" if method.startswith("cronjob") else "")
    shown_target = " ".join(target) if isinstance(target, tuple) else target
    print(f"{what + ' ' if what else ''}{shown_target}: {method.rsplit('.', 1)[1]}d")


def read_again(session, document) -> bool:
    """The plan once more, from TrueNAS (printed): True when TrueNAS still differs from the file or cannot be read."""
    print("-- read again from TrueNAS --")
    try:
        left, refusals = plan(session, document)
    except RuntimeError as error:
        print(f"truenas-storage: TrueNAS could not be read again ({error}): run the plan", file=sys.stderr)
        return True
    if left or refusals:
        print("truenas-storage: TrueNAS still differs from the file after apply", file=sys.stderr)
        return True
    return False


def main(argv):
    commands = {"plan": cmd_plan, "apply": cmd_apply}
    if len(argv) == 2 and argv[0] == "guard-command":
        try:
            print(guard_command(argv[1]))
        except Invalid as error:
            die(str(error))
        return 0
    if len(argv) == 2 and argv[0] == "dump-command":
        try:
            (dump,) = [d for d in load()["dumps"] if d["name"] == argv[1]] or [None]
            if dump is None:
                die(f"no dump {argv[1]!r} in {FILE.relative_to(ROOT)}")
            print(dump_command(dump))
        except Invalid as error:
            die(str(error))
        return 0
    if len(argv) != 1 or argv[0] not in commands:
        die("usage: truenas-storage.py plan | apply | guard-command <target> | dump-command <name>")
    if argv[0] == "apply" and os.environ.get("TRUENAS_STORAGE_APPROVED") != "yes":
        die("read the plan first, then approve with TRUENAS_STORAGE_APPROVED=yes")
    try:
        document = load()
    except Invalid as error:
        die(f"{FILE.relative_to(ROOT)}:\n{error}")
    session = connect()
    try:
        return commands[argv[0]](session, document)
    finally:
        session.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
