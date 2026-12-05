#!/usr/bin/env python3
"""Read-only capacity estimate for the Proxmox Backup Server datastore (TASK-066, ADR-024 "Capacity").

  make pbs-capacity            (with the automation token of store path /pve-management, read from PROXMOX_VE_ENDPOINT and PROXMOX_VE_API_TOKEN)
  make pbs-capacity PBS_CAPACITY_SSH=192.168.0.10   (the same read as root: pvesh get, nothing else)
  make pbs-capacity PBS_CAPACITY_JSON=.local/pbs/capacity.json PBS_CAPACITY_ARGS="--prune keep-daily=7,keep-weekly=2"
                               (a what-if on a saved --json measurement: nothing is read from the cluster)

--json prints the result per node and per job (guests, allocated, used, retention, snapshots, stored size per rate):
no figure per guest, only the VMIDs whose use is unknown. --from-json recomputes it with the current declaration's
jobs, the role's retention and any --prune, without reading the cluster. --prune keep-last=N,keep-daily=N,… sets a
what-if retention for every job; <job id>:keep-… for one job (repeatable).

Reads the guests from /cluster/resources (type vm) and each listed guest's configuration
(/nodes/<node>/<qemu|lxc>/<vmid>/config: VM.Audit, which the automation token holds on /vms), joins them with
services/pbs/backup-jobs.yaml and prints, per node and in total, the allocated disk and the used disk.
  - Allocated: the sum of the disks a backup includes. /cluster/resources maxdisk is a VM's boot disk only, so the
    configuration is read: every scsi/virtio/sata/ide disk, efidisk0 and tpmstate0, without CD-ROMs (media=cdrom) and
    disks marked backup=0; a container's rootfs and its mount points marked backup=1. A guest whose configuration cannot
    be read counts with maxdisk and is named.
  - Used: a container reports its root file system's use (`disk`; a mount point's use is unknown, bounded by its size).
    A VM reports none. vzdump reads every block the guest has not discarded, which is not what its file systems say
    they use: a disk without a mounted file system (raw, an LVM physical volume, ZFS, a database device) is invisible to
    the agent, and blocks freed in the guest are still read unless the disk has discard=on and the guest trims. So a
    running VM's use is taken from its guest agent (GET .../agent/get-fsinfo: the sum of `used-bytes` of its file
    systems, each device once; VM.GuestAgent.Audit, also held on /vms) only when every backed-up data disk is matched
    in the agent's report by its serial (serial=, or QEMU's default drive-<key> for SCSI; virtio-blk, IDE and SATA
    without serial= cannot be matched), its file systems cover at least 90% of it, and it has discard=on (efidisk0
    and tpmstate0 count at their size). discard=on is necessary, not sufficient: the guest must also trim. Otherwise, and for a stopped VM or one whose agent does not answer, the use is unknown and counted
    at its allocation in the upper bound, with the reason printed.
Then a first-backup estimate and the retention arithmetic against the datastore's size. Writes nothing anywhere.

Model, printed with the result so the numbers can be checked:
  - PBS stores a chunk once and skips zero blocks: a guest's first backup is at most its used space (its allocation
    where the use is unknown), before compression (--compression, default 1.0: no credit).
  - Retention is the server's prune job of each job's namespace (role pbs: pbs_prune for the client's namespace,
    pbs_namespace_prune for those below it such as doku-lab/k3s), or the --prune what-if. PBS applies the keep-* options in order, and each only
    considers backups older than those the previous options kept, in periods none of them kept (PBS documentation,
    "Prune" and its prune simulator; pbs-datastore prune.rs). So keep-last 3, daily 7, weekly 4, monthly 3 kept about
    17 snapshots of a daily job, and as many of a weekly one (keep-daily keeps seven more weekly snapshots, one per
    day it ran); keep-last 3, daily 7, weekly 3, monthly 1 keeps 14 of a daily job, the oldest about 61 days old. prune_keep() below is that selection; the kept set is simulated for each day of a year of the job's
    schedule, and the worst day counts.
  - Every kept snapshot adds the chunks that changed since the next older kept one: min(1, rate x gap in days) of the
    guest. Garbage collection runs weekly and frees only chunks unused for more than a day, so up to 8 more days of
    changes are still stored. Printed for daily change rates of 1, 2 and 5 percent; pessimistic where a guest rewrites
    the same blocks (metrics, logs, databases), optimistic where the rate is higher.
  - No verdict ("fits") is printed while any guest's use is unknown or any guest's configuration could not be read
    (its disks would be missing): only the bounds.
Guests on the cluster that the file does not list are counted apart.
"""
import argparse
import datetime
import json
import os
import re
import shlex
import subprocess
import sys
import urllib.error
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
JOBS = ROOT / "services/pbs/backup-jobs.yaml"
ROLE_DEFAULTS = ROOT / "ansible/roles/pbs/defaults/main.yml"
GIB = 1024 ** 3
RATES = (0.01, 0.02, 0.05)
GC_LAG_DAYS = 8  # weekly garbage collection, plus its 24-hour grace for chunks
QEMU_DISK = re.compile(r"(scsi|virtio|sata|ide)\d+|efidisk0|tpmstate0")
LXC_DISK = re.compile(r"rootfs|mp\d+")
UNITS = {"": 1 / GIB, "K": 1 / 1024 ** 2, "M": 1 / 1024, "G": 1.0, "T": 1024.0}
# The selection of each keep-* option, in the order PBS applies them.
SELECTORS = (("keep-last", lambda t: t.isoformat()), ("keep-hourly", lambda t: t.strftime("%Y-%m-%d %H")),
             ("keep-daily", lambda t: t.strftime("%Y-%m-%d")), ("keep-weekly", lambda t: "%d-W%02d" % t.isocalendar()[:2]),
             ("keep-monthly", lambda t: t.strftime("%Y-%m")), ("keep-yearly", lambda t: t.strftime("%Y")))


def retention(path=ROLE_DEFAULTS):
    """The client namespace's retention (role pbs, pbs_prune)."""
    return keeps(yaml.safe_load(Path(path).read_text())["pbs_prune"])


def prune_keep(times, keep):
    """The snapshots PBS keeps of `times` (pbs-datastore prune.rs, mark_selections): per option in order, periods that
    already hold a kept snapshot are skipped, the newest snapshot of each new period is kept, up to the option's count."""
    times = sorted(times, reverse=True)
    marks = {}
    for option, select in SELECTORS:
        count = keep.get(option, 0)
        if not count:
            continue
        already = {select(t) for t in times if marks.get(t) == "keep"}
        included = set()
        for t in times:
            if t in marks or select(t) in already:
                continue
            if select(t) not in included:
                if len(included) >= count:
                    break
                included.add(select(t))
                marks[t] = "keep"
            else:
                marks[t] = "remove"
    return sorted((t for t, mark in marks.items() if mark == "keep"), reverse=True)


def schedule_kind(schedule):
    return "weekly" if schedule.split()[0].lower() in ("mon", "tue", "wed", "thu", "fri", "sat", "sun") else "daily"


def kept_gaps(kind, keep, start=datetime.date(2027, 1, 1), days=365):
    """For each day of a year of the schedule (after a year of history): the gaps in days between the kept snapshots."""
    history = [start - datetime.timedelta(days=d) for d in range(400)]
    runs = sorted((datetime.datetime.combine(d, datetime.time(2, 30)) for d in history + [start + datetime.timedelta(days=d) for d in range(days)]
                   if kind == "daily" or d.weekday() == 6))
    result = []
    for day in range(days):
        now = datetime.datetime.combine(start + datetime.timedelta(days=day), datetime.time(23, 0))
        kept = prune_keep([t for t in runs if t <= now], keep)
        result.append([(newer - older).total_seconds() / 86400 for newer, older in zip(kept, kept[1:])])
    return result


def retention_factors(keep, rates=RATES):
    """Per schedule kind: stored size over first-backup size on the worst day, per rate; snapshots kept; oldest age."""
    factors = {}
    for kind in ("daily", "weekly"):
        gaps = kept_gaps(kind, keep)
        factors[kind] = {"snapshots": max(len(g) + 1 for g in gaps), "oldest_days": round(max(sum(g) for g in gaps)),
                         **{rate: max(1 + sum(min(1.0, rate * gap) for gap in g) + min(1.0, rate * GC_LAG_DAYS) for g in gaps)
                            for rate in rates}}
    return factors


def size_gib(value):
    found = re.search(r"(?:^|,)size=(\d+(?:\.\d+)?)([KMGT]?)(?:,|$)", value)
    return float(found.group(1)) * UNITS[found.group(2)] if found else 0.0


def disks(kind, config):
    """(included disks [(key, GiB)], excluded disks [(key, GiB, why)]) of a guest's configuration."""
    included, excluded = [], []
    for key, value in sorted(config.items()):
        value = str(value)
        options = value.split(",")
        if kind == "qemu" and QEMU_DISK.fullmatch(key):
            if "media=cdrom" in options or options[0] in ("none", "cdrom"):
                continue
            if any(o in ("backup=0", "backup=no", "backup=false", "backup=off") for o in options):
                excluded.append((key, size_gib(value), "backup=0"))
            else:
                included.append((key, size_gib(value)))
        elif kind == "lxc" and LXC_DISK.fullmatch(key):
            if key == "rootfs" or any(o in ("backup=1", "backup=yes", "backup=true", "backup=on") for o in options):
                included.append((key, size_gib(value)))
            else:
                excluded.append((key, size_gib(value), "mount point without backup=1"))
    return included, excluded


SKIPPED_FS = ("squashfs", "iso9660", "tmpfs")
# The share of a disk its file systems must cover for the agent's use to stand for the disk (ext4 and xfs keep a few
# percent for metadata; a partition without a file system, an LVM physical volume with free extents, or a raw device
# leaves more uncovered).
COVERED = 0.9


def expected_serial(key, value):
    """How a guest names a VM disk in get-fsinfo's `serial`: the disk's serial= option when set; for SCSI without one,
    QEMU's default, which ends in drive-<key> (udev: 0QEMU_QEMU_HARDDISK_drive-scsi1). None when it cannot be told:
    virtio-blk without serial= has none, and IDE/SATA default to QEMU's QM000NN, which does not name the disk."""
    for option in str(value).split(",")[1:]:
        name, _, setting = option.partition("=")
        if name == "serial" and setting:
            return setting
    return f"drive-{key}" if key.startswith("scsi") else None


def serial_matches(reported, wanted):
    reported = str(reported or "")
    return reported == wanted or reported.endswith("_" + wanted) or reported.endswith("-" + wanted)


def agent_disk_cover(answer):
    """[(serial, file system GiB)] of get-fsinfo's answer: each file system's total size, once per disk it is on."""
    result = answer.get("result") if isinstance(answer, dict) else None
    found, seen = [], set()
    for fs in result if isinstance(result, list) else []:
        if not isinstance(fs, dict) or fs.get("type") in SKIPPED_FS:
            continue
        name = fs.get("name") or fs.get("mountpoint")
        for disk in fs.get("disk") or []:
            if not isinstance(disk, dict) or not disk.get("serial") or (name, disk["serial"]) in seen:
                continue
            seen.add((name, disk["serial"]))
            found.append((disk["serial"], int(fs.get("total-bytes") or 0) / GIB))
    return found


def vm_use(answer, found, included):
    """(known GiB, None) when the agent's answer accounts for what vzdump reads, else (0, the reason it does not).
    Every backed-up data disk must be matched by its serial in the agent's report (counting disks proves nothing: the
    agent lists partitions, and a mounted disk marked backup=0 could stand in for a raw one), its file systems must
    cover most of it, and it must have discard=on."""
    used = agent_used(answer)
    if used is None:
        return 0.0, "no agent answer"
    cover = agent_disk_cover(answer)
    for key, size in included:
        if not QEMU_DISK.fullmatch(key) or key in ("efidisk0", "tpmstate0"):
            continue
        wanted = expected_serial(key, found.get(key, ""))
        if wanted is None:
            return 0.0, f"{key} has no serial the agent can be matched by (set serial= on it)"
        matched = [gib for serial, gib in cover if serial_matches(serial, wanted)]
        if not matched:
            return 0.0, f"the agent reports no file system on {key} (serial {wanted}): raw, an LVM PV or unmounted?"
        if size and sum(matched) < COVERED * size:
            return 0.0, f"the file systems on {key} cover {sum(matched):.0f} of {size:.0f} GiB"
        if "discard=on" not in str(found.get(key, "")).split(","):
            return 0.0, f"no discard=on on {key} (freed blocks are still backed up)"
    fixed = sum(size for key, size in included if key in ("efidisk0", "tpmstate0"))
    return used + fixed, None


def agent_used(answer):
    """GiB used by a VM's file systems from get-fsinfo's answer ({"result": [...]}); None when it says nothing."""
    result = answer.get("result") if isinstance(answer, dict) else None
    if not isinstance(result, list):
        return None
    seen, used = set(), 0
    for fs in result:
        if not isinstance(fs, dict) or "used-bytes" not in fs or fs.get("type") in SKIPPED_FS:
            continue
        device = fs.get("name") or fs.get("mountpoint")
        if device in seen:  # one device mounted twice (bind mounts, btrfs subvolumes) counts once
            continue
        seen.add(device)
        used += int(fs["used-bytes"])
    return used / GIB if seen else None


def keeps(options):
    """The keep-* options of a prune setting, in PBS's order, as integers; zero or absent options left out."""
    return {option: int(options[option]) for option, _ in SELECTORS if options.get(option)}


def job_retentions(document, path=ROLE_DEFAULTS):
    """Each job's retention: the server's prune job of the namespace the job's storage writes to (role pbs: pbs_prune
    for the client's namespace, pbs_namespace_prune for the namespaces below it)."""
    defaults = yaml.safe_load(Path(path).read_text())
    below = {entry["namespace"]: keeps(entry["prune"]) for entry in defaults.get("pbs_namespace_prune") or []}
    namespaces = {s["id"]: s["namespace"] for s in document.get("storages") or []}
    found = {}
    for job in document["jobs"]:
        sid = job.get("storage", document["storage"]["id"])
        if sid == document["storage"]["id"]:
            found[job["id"]] = keeps(defaults["pbs_prune"])
        elif namespaces.get(sid) in below:
            found[job["id"]] = below[namespaces[sid]]
        else:
            raise SystemExit(f"pbs-capacity: job {job['id']}: no prune job in the role for the namespace of storage {sid}")
    return found


def parse_prune(values, jobs):
    """--prune keep-last=N,keep-daily=N,… for every job, or <job id>:keep-… for one; later values win."""
    names = {option for option, _ in SELECTORS}
    all_jobs, per_job = None, {}
    for value in values or []:
        job, sep, spec = value.rpartition(":") if ":" in value else ("", "", value)
        if sep and job not in jobs:
            raise SystemExit(f"pbs-capacity: --prune {value}: no job {job!r} in the declaration ({', '.join(jobs)})")
        keep = {}
        for item in spec.split(","):
            option, eq, number = item.strip().partition("=")
            if option not in names or not eq or not number.isdigit():
                raise SystemExit(f"pbs-capacity: --prune {value}: {item!r} is not keep-<last|hourly|daily|weekly|monthly|yearly>=N")
            keep[option] = int(number)
        keep = keeps(keep)
        if not keep:
            raise SystemExit(f"pbs-capacity: --prune {value}: keeps nothing")
        if sep:
            per_job[job] = keep
        else:
            all_jobs = keep
    return all_jobs, per_job


def retentions_for(document, prune=None, path=ROLE_DEFAULTS):
    """The role's retention per job, with the what-if of --prune applied (every job, then per job)."""
    found = job_retentions(document, path)
    all_jobs, per_job = parse_prune(prune, list(found))
    return {job: per_job.get(job) or all_jobs or keep for job, keep in found.items()}


def measure(resources, document, fsinfo=None, config=None):
    """What the cluster says: per node and per job, the guests, the disks a backup includes and their known use."""
    declared = {g["vmid"]: (job, g) for job in document["jobs"] for g in job["guests"]}
    excluded = {g["vmid"] for g in document.get("excluded", [])}
    nodes, jobs, unlisted, boot_only, unknown, left_out, why_unknown = {}, {}, [], [], [], [], {}
    empty = lambda: {"guests": 0, "allocated": 0.0, "used_known": 0.0, "used_unknown_allocated": 0.0}
    totals = empty()
    for job in document["jobs"]:
        # The job's guests as declared when measured (public, as in backup-jobs.yaml): --from-json recomputes only
        # while the declaration still lists the same jobs with the same guests.
        jobs[job["id"]] = dict(empty(), schedule=job["schedule"], kind=schedule_kind(job["schedule"]),
                               vmids=sorted(g["vmid"] for g in job["guests"]))
    for guest in resources:
        if guest.get("template") or guest.get("type") not in ("qemu", "lxc"):
            continue
        vmid, kind = guest["vmid"], guest["type"]
        if vmid not in declared:
            if vmid not in excluded:
                unlisted.append({"vmid": vmid, "name": guest.get("name"), "node": guest.get("node"),
                                 "allocated_gib": round(guest.get("maxdisk", 0) / GIB, 1)})
            continue
        job, _ = declared[vmid]
        found = config(guest["node"], kind, vmid) if config else None
        if isinstance(found, dict):
            included, dropped = disks(kind, found)
            allocated = sum(size for _, size in included)
            left_out += [{"vmid": vmid, "name": guest.get("name"), "disk": key, "gib": round(size, 1), "why": why} for key, size, why in dropped]
            mount_points = sum(size for key, size in included if key.startswith("mp"))
        else:
            allocated, mount_points, included = guest.get("maxdisk", 0) / GIB, 0.0, []
            boot_only.append(vmid)
        if kind == "lxc":
            known = guest.get("disk", 0) / GIB
            unknown_part = mount_points + (0.0 if known > 0 else allocated - mount_points)
        else:
            if guest.get("status") != "running" or not fsinfo:
                known, reason = 0.0, "not running"
            elif not isinstance(found, dict):
                known, reason = 0.0, "configuration not readable"
            else:
                known, reason = vm_use(fsinfo(guest["node"], vmid), found, included)
            known = min(known, allocated) if allocated else known
            unknown_part = 0.0 if known > 0 else allocated
            if reason:
                why_unknown[vmid] = reason
        if unknown_part > 0:
            unknown.append(vmid)
        for target in (nodes.setdefault(guest["node"], empty()), totals, jobs[job["id"]]):
            target["guests"] += 1
            target["allocated"] += allocated
            target["used_known"] += known
            target["used_unknown_allocated"] += unknown_part
    rounded = lambda d: {k: round(v, 1) if isinstance(v, float) else v for k, v in d.items()}
    return {
        "nodes": {name: rounded(row) for name, row in sorted(nodes.items())},
        "jobs": {name: rounded(row) for name, row in jobs.items()},
        "total": rounded(totals),
        "use_unknown": sorted(unknown),
        "why_unknown": {vmid: why_unknown[vmid] for vmid in sorted(why_unknown)},
        "allocation_from_maxdisk_only": sorted(boot_only),
        "disks_left_out": left_out,
        "unlisted_guests": unlisted,
    }


MEASURED = ("nodes", "jobs", "total", "use_unknown", "why_unknown", "allocation_from_maxdisk_only", "disks_left_out", "unlisted_guests")


def declaration_differs(measured, document):
    """How a saved measurement's jobs and guests differ from the declaration's, in both directions; empty if not."""
    saved = {name: row.get("vmids") for name, row in measured["jobs"].items()}
    now = {job["id"]: sorted(g["vmid"] for g in job["guests"]) for job in document["jobs"]}
    differences = [f"job {name} is not in the measurement" for name in now if name not in saved]
    differences += [f"job {name} of the measurement is not in the declaration" for name in saved if name not in now]
    for name in saved.keys() & now.keys():
        if saved[name] is None:
            differences.append(f"job {name} has no guest list in the measurement")
        elif saved[name] != now[name]:
            added, removed = sorted(set(now[name]) - set(saved[name])), sorted(set(saved[name]) - set(now[name]))
            differences.append(f"job {name}: guests " + ", ".join(
                part for part in (f"added {added}" if added else "", f"removed {removed}" if removed else "") if part))
    return sorted(differences)


def compute(measured, datastore_gib, compression=1.0, retentions=None):
    """The datastore arithmetic on a measurement: each job's first backup and its stored size on the worst day of its
    retention, per rate; the totals. `retentions` maps a job to its keep-* options."""
    cache, jobs = {}, {}
    retained = {rate: {"low": 0.0, "high": 0.0} for rate in RATES}
    for name, row in measured["jobs"].items():
        if name not in retentions:
            raise SystemExit(f"pbs-capacity: job {name} of the measurement is not in the declaration: measure again")
        keep = retentions[name]
        key = tuple(sorted(keep.items()))
        if key not in cache:
            cache[key] = retention_factors(keep)
        factors = cache[key][row["kind"]]
        stored = {}
        for rate in RATES:
            low = row["used_known"] * factors[rate] / compression
            high = (row["used_known"] + row["used_unknown_allocated"]) * factors[rate] / compression
            stored[f"{int(rate * 100)}%/day"] = {"low": round(low, 1), "high": round(high, 1)}
            retained[rate]["low"] += low
            retained[rate]["high"] += high
        jobs[name] = dict(row, retention=keep, snapshots=factors["snapshots"], oldest_days=factors["oldest_days"],
                          factors={f"{int(r * 100)}%/day": round(factors[r], 2) for r in RATES}, stored_gib=stored)
    totals = measured["total"]
    return dict(
        {key: measured[key] for key in MEASURED},
        jobs=jobs,
        datastore_gib=datastore_gib,
        compression=compression,
        first_backup_gib={"low": round(totals["used_known"] / compression, 1),
                          "high": round((totals["used_known"] + totals["used_unknown_allocated"]) / compression, 1)},
        with_retention_gib={f"{int(rate * 100)}%/day": {k: round(v, 1) for k, v in r.items()} for rate, r in retained.items()},
    )


def estimate(resources, document, datastore_gib, compression=1.0, fsinfo=None, config=None, keep=None, prune=None):
    """measure() then compute(); `keep` applies one retention to every job (as --prune without a job), `prune` the
    --prune values."""
    retentions = retentions_for(document, prune)
    if keep:
        retentions = {job: keep for job in retentions}
    return compute(measure(resources, document, fsinfo, config), datastore_gib, compression, retentions)


def render(result):
    size = result["datastore_gib"]
    out = [f"{'node':<14}{'guests':>7}{'allocated GiB':>15}{'used GiB (known)':>18}{'use unknown (alloc.) GiB':>27}"]
    for name, row in list(result["nodes"].items()) + [("total", result["total"])]:
        out.append(f"{name:<14}{row['guests']:>7}{row['allocated']:>15.1f}{row['used_known']:>18.1f}{row['used_unknown_allocated']:>27.1f}")
    out += ["", "per job (stored GiB on the worst day, upper bound):"]
    for name, job in result["jobs"].items():
        keep = ", ".join(f"{k} {v}" for k, v in job["retention"].items())
        stored = ", ".join(f"{s['high']:.1f} at {rate}" for rate, s in job["stored_gib"].items())
        out.append(f"  {name} ({job['kind']}, {keep}): {job['guests']} guests, {job['used_known']:.1f} GiB used"
                   + (f" (+{job['used_unknown_allocated']:.1f} unknown, at allocation)" if job["used_unknown_allocated"] else "")
                   + f"; up to {job['snapshots']} snapshots, the oldest {job['oldest_days']} days; stored {stored}")
    first = result["first_backup_gib"]
    out += ["", f"first backup: {first['low']:.1f} GiB (known use only) to {first['high']:.1f} GiB (unknown use counted at "
                f"its allocation) of a {size:g} GiB datastore ({100 * first['high'] / size:.0f}% at most)"]
    decided = not result["use_unknown"] and not result["allocation_from_maxdisk_only"]
    for rate, r in result["with_retention_gib"].items():
        if decided:
            verdict = ("fits under the 80% alert" if r["high"] <= 0.8 * size else
                       "fits, above the 80% alert" if r["high"] <= size else "does NOT fit")
        else:
            verdict = "no verdict: the use or the disks of some guests are unknown"
        out.append(f"with retention, {rate} changed: {r['low']:.1f} to {r['high']:.1f} GiB ({100 * r['high'] / size:.0f}% at most): {verdict}")
    for vmid, reason in result["why_unknown"].items():
        out.append(f"  VM {vmid}: use unknown, {reason}")
    if not decided:
        out.append(f"use unknown: {', '.join(map(str, result['use_unknown'])) or 'none'}; configuration not readable: "
                   f"{', '.join(map(str, result['allocation_from_maxdisk_only'])) or 'none'}; "
                   "the upper bound counts them at their allocation (each reason above says what would make it known)")
    out += ["", "assumptions:",
            "  retention: each job's namespace's prune job on the server (role pbs: pbs_prune, pbs_namespace_prune) or the "
            "--prune what-if; the options applied in order, each only on backups older than the previous ones kept (PBS prune)",
            *[f"  {name}: stored over first backup on the worst day: " + ", ".join(f"{v} at {r}" for r, v in job["factors"].items())
              for name, job in result["jobs"].items()],
            f"  every kept snapshot adds min(1, rate x days since the next older one) of the guest; {GC_LAG_DAYS} more days "
            "of changes until the weekly garbage collection frees them",
            f"  first backup at most the used space (zero blocks skipped), compression credit x{result['compression']:g}; "
            "no credit for deduplication across guests",
            "  allocation: the disks a backup includes, read from each guest's configuration (no CD-ROM, no backup=0; "
            "a container's mount points only with backup=1)"]
    if result["allocation_from_maxdisk_only"]:
        out.append(f"  configuration not readable, boot disk only (maxdisk): {', '.join(map(str, result['allocation_from_maxdisk_only']))}")
    if result["disks_left_out"]:
        out.append("  disks a backup leaves out: " + ", ".join(f"{d['vmid']} {d['disk']} {d['gib']} GiB ({d['why']})" for d in result["disks_left_out"]))
    if result["unlisted_guests"]:
        out += ["", "guests on the cluster not in services/pbs/backup-jobs.yaml (neither in a job nor excluded):"]
        out += [f"  {g['vmid']} {g['name']} on {g['node']}, {g['allocated_gib']} GiB allocated" for g in result["unlisted_guests"]]
    return "\n".join(out)


def proxmox_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("pbs_proxmox", ROOT / "scripts/pbs-proxmox.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ApiSource:
    def __init__(self):
        self.module = proxmox_module()
        endpoint, token = os.environ.get("PROXMOX_VE_ENDPOINT"), os.environ.get("PROXMOX_VE_API_TOKEN")
        if not endpoint or not token:
            raise SystemExit("pbs-capacity: set PROXMOX_VE_ENDPOINT and PROXMOX_VE_API_TOKEN (store path /pve-management), or use --ssh")
        self.api = self.module.Api(endpoint, token, os.environ.get("PVE_CA_FILE") or None)

    def resources(self):
        try:
            return self.api.get("/cluster/resources", type="vm")
        except self.module.Failure as error:
            raise RuntimeError(str(error)) from None

    def config(self, node, kind, vmid):
        try:
            return self.api.get(f"/nodes/{node}/{kind}/{vmid}/config")
        except (self.module.Failure, OSError, ValueError):
            return None

    def fsinfo(self, node, vmid):
        try:
            return self.api.get(f"/nodes/{node}/qemu/{vmid}/agent/get-fsinfo")
        except (self.module.Failure, OSError, ValueError):
            return None


class SshSource:
    def __init__(self, host):
        self.host = host

    def get(self, path, *args):
        command = ["pvesh", "get", path, *args, "--output-format", "json"]
        result = subprocess.run(["ssh", "-o", "BatchMode=yes", f"root@{self.host}", shlex.join(command)], capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"{self.host}: {result.stderr.strip()[:300]}")
        return json.loads(result.stdout)

    def resources(self):
        return self.get("/cluster/resources", "--type", "vm")

    def config(self, node, kind, vmid):
        try:
            return self.get(f"/nodes/{node}/{kind}/{vmid}/config")
        except (RuntimeError, ValueError):
            return None

    def fsinfo(self, node, vmid):
        try:
            return self.get(f"/nodes/{node}/qemu/{vmid}/agent/get-fsinfo")
        except (RuntimeError, ValueError):
            return None


def main(argv=None, source=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ssh", help="read with pvesh as root on this node instead of the API token")
    parser.add_argument("--datastore-gib", type=float, default=500, help="the datastore's size (services/truenas/storage.yaml volsize)")
    parser.add_argument("--compression", type=float, default=1.0, help="credit for compression (1.0: none)")
    parser.add_argument("--json", action="store_true", help="the result as JSON: per node and per job (with each job's "
                                                                 "VMIDs), and per guest only the VMIDs whose use is unknown, "
                                                                 "the disks left out and the undeclared guests with their "
                                                                 "sizes (keep it in .local/)")
    parser.add_argument("--file", type=Path, default=JOBS)
    parser.add_argument("--prune", action="append", metavar="[JOB:]keep-last=N,keep-daily=N,…",
                        help="what-if retention for every job, or for the job named (repeatable); default: the role's")
    parser.add_argument("--from-json", type=Path, help="recompute from a saved --json result, without reading the cluster")
    args = parser.parse_args(argv)
    document = yaml.safe_load(args.file.read_text())
    retentions = retentions_for(document, args.prune)
    if args.from_json and args.ssh:
        print("pbs-capacity: --from-json reads no cluster; --ssh with it is refused (drop one)", file=sys.stderr)
        return 2
    if args.from_json:
        try:
            saved = json.loads(args.from_json.read_text())
        except (OSError, ValueError) as error:
            print(f"pbs-capacity: {args.from_json} could not be read: {error}", file=sys.stderr)
            return 1
        if not isinstance(saved, dict) or not all(key in saved for key in MEASURED):
            print(f"pbs-capacity: {args.from_json} is not a --json result with per-job figures (measured by an older "
                  "version?): measure again", file=sys.stderr)
            return 1
        differences = declaration_differs(saved, document)
        if differences:
            print(f"pbs-capacity: {args.from_json} was measured for other jobs or guests than {args.file.name} declares "
                  f"({'; '.join(differences)}): measure again", file=sys.stderr)
            return 1
        result = compute(saved, args.datastore_gib, args.compression, retentions)
        print(json.dumps(result, indent=2) if args.json else render(result))
        return 0
    try:
        source = source or (SshSource(args.ssh) if args.ssh else ApiSource())
        resources = source.resources()
    except (urllib.error.URLError, OSError, ValueError, RuntimeError) as error:
        print(f"pbs-capacity: the guests could not be read: {getattr(error, 'reason', error)}", file=sys.stderr)
        return 1
    result = compute(measure(resources, document, source.fsinfo, getattr(source, "config", None)), args.datastore_gib,
                     args.compression, retentions)
    print(json.dumps(result, indent=2) if args.json else render(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
