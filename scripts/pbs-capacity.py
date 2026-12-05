#!/usr/bin/env python3
"""Read-only capacity estimate for the Proxmox Backup Server datastore (TASK-066, ADR-024 "Capacity").

  make pbs-capacity            (as the automation identity: PROXMOX_VE_ENDPOINT and PROXMOX_VE_API_TOKEN from the store path /pve-management)
  make pbs-capacity PBS_CAPACITY_SSH=192.168.0.10   (the same read as root: pvesh get, nothing else)

Reads the guests from /cluster/resources (type vm: VM.Audit on each guest, which the automation token holds on /vms),
joins them with services/pbs/backup-jobs.yaml and prints, per node and in total: allocated disk (maxdisk) and used disk.
A container reports its use (`disk`); a VM reports 0, so its use is read from its guest agent
(GET /nodes/<node>/qemu/<vmid>/agent/get-fsinfo: the sum of `used-bytes` of its file systems, each device once; needs
VM.GuestAgent.Audit, which the token also holds on /vms); a VM that is stopped or whose agent does not answer has an
unknown use, bounded by its allocation. Then a first-backup estimate and the retention arithmetic against the
datastore's size.

Model, stated so the numbers can be checked: PBS stores a chunk once (deduplication across snapshots and guests) and
skips zero blocks, so a guest's first backup is at most its used space (allocated space for a VM whose use is unknown),
before compression (--compression, default 1.0: no credit taken). Every later snapshot adds the chunks that changed
since the previous kept snapshot. With the server's retention (keep-daily 7, keep-weekly 4, keep-monthly 3) the kept
snapshots of a daily job are 6 one-day gaps, 3 one-week gaps and 2 one-month gaps (30 days) apart, of a weekly job 3
one-week and 2 one-month gaps; each gap adds min(1, daily change rate x gap days) of the guest's data. The total is
printed for daily change rates of 1, 2 and 5 percent; garbage collection frees chunks a day after the prune at the
earliest, so one extra day of change is added. Guests on the cluster that the file does not list are counted apart.
Writes nothing anywhere.
"""
import argparse
import json
import os
import shlex
import subprocess
import sys
import urllib.error
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
JOBS = ROOT / "services/pbs/backup-jobs.yaml"
GIB = 1024 ** 3
RATES = (0.01, 0.02, 0.05)
# Kept-snapshot gaps in days under the server's retention (role pbs: pbs_prune), per job schedule.
GAPS = {"daily": [1] * 6 + [7] * 3 + [30] * 2, "weekly": [7] * 3 + [30] * 2}


def schedule_kind(schedule):
    return "weekly" if schedule.split()[0].lower() in ("mon", "tue", "wed", "thu", "fri", "sat", "sun") else "daily"


def retention_factor(kind, rate):
    """Stored size over first-backup size for one guest: 1 + the changes kept, + one day before garbage collection."""
    return 1 + sum(min(1.0, rate * gap) for gap in GAPS[kind]) + min(1.0, rate)


def agent_used(answer):
    """GiB used by a VM's file systems from get-fsinfo's answer ({"result": [...]}); None when it says nothing."""
    result = answer.get("result") if isinstance(answer, dict) else None
    if not isinstance(result, list):
        return None
    seen, used = set(), 0
    for fs in result:
        if not isinstance(fs, dict) or "used-bytes" not in fs or fs.get("type") in ("squashfs", "iso9660", "tmpfs"):
            continue
        device = fs.get("name") or fs.get("mountpoint")
        if device in seen:  # one device mounted twice (bind mounts, btrfs subvolumes) counts once
            continue
        seen.add(device)
        used += int(fs["used-bytes"])
    return used / GIB if seen else None


def estimate(resources, document, datastore_gib, compression=1.0, fsinfo=None):
    declared = {g["vmid"]: (job, g) for job in document["jobs"] for g in job["guests"]}
    excluded = {g["vmid"] for g in document.get("excluded", [])}
    nodes, unlisted = {}, []
    totals = {"guests": 0, "allocated": 0.0, "used_known": 0.0, "used_unknown_allocated": 0.0}
    retained = {rate: {"low": 0.0, "high": 0.0} for rate in RATES}
    for guest in resources:
        if guest.get("template") or guest.get("type") not in ("qemu", "lxc"):
            continue
        vmid = guest["vmid"]
        if vmid not in declared:
            if vmid not in excluded:
                unlisted.append({"vmid": vmid, "name": guest.get("name"), "node": guest.get("node"),
                                 "allocated_gib": round(guest.get("maxdisk", 0) / GIB, 1)})
            continue
        job, _ = declared[vmid]
        allocated = guest.get("maxdisk", 0) / GIB
        used = guest.get("disk", 0) / GIB
        if used <= 0 and guest["type"] == "qemu" and guest.get("status") == "running" and fsinfo:
            used = fsinfo(guest["node"], vmid) or 0.0
        known = used > 0
        row = nodes.setdefault(guest["node"], {"guests": 0, "allocated": 0.0, "used_known": 0.0, "used_unknown_allocated": 0.0})
        for target in (row, totals):
            target["guests"] += 1
            target["allocated"] += allocated
            target["used_known" if known else "used_unknown_allocated"] += used if known else allocated
        low, high = (used, used) if known else (0.0, allocated)
        kind = schedule_kind(job["schedule"])
        for rate in RATES:
            factor = retention_factor(kind, rate) / compression
            retained[rate]["low"] += low * factor
            retained[rate]["high"] += high * factor
    first_low = totals["used_known"] / compression
    first_high = (totals["used_known"] + totals["used_unknown_allocated"]) / compression
    rounded = lambda d: {k: round(v, 1) if isinstance(v, float) else v for k, v in d.items()}
    return {
        "datastore_gib": datastore_gib,
        "nodes": {name: rounded(row) for name, row in sorted(nodes.items())},
        "total": rounded(totals),
        "first_backup_gib": {"low": round(first_low, 1), "high": round(first_high, 1)},
        "with_retention_gib": {f"{int(rate * 100)}%/day": {k: round(v, 1) for k, v in r.items()} for rate, r in retained.items()},
        "unlisted_guests": unlisted,
    }


def render(result):
    out = [f"{'node':<14}{'guests':>7}{'allocated GiB':>15}{'used GiB (known)':>18}{'VMs, use unknown (alloc.) GiB':>32}"]
    for name, row in list(result["nodes"].items()) + [("total", result["total"])]:
        out.append(f"{name:<14}{row['guests']:>7}{row['allocated']:>15.1f}{row['used_known']:>18.1f}{row['used_unknown_allocated']:>32.1f}")
    size = result["datastore_gib"]
    first = result["first_backup_gib"]
    out.append("")
    out.append(f"first backup: {first['low']:.1f} GiB (known use only) to {first['high']:.1f} GiB (VMs counted at their "
               f"allocation) of a {size} GiB datastore ({100 * first['high'] / size:.0f}% at most)")
    for rate, r in result["with_retention_gib"].items():
        verdict = "fits under the 80% alert" if r["high"] <= 0.8 * size else ("fits, above the 80% alert" if r["high"] <= size else "does NOT fit")
        out.append(f"with retention, {rate} changed: {r['low']:.1f} to {r['high']:.1f} GiB ({100 * r['high'] / size:.0f}% at most): {verdict}")
    if result["unlisted_guests"]:
        out.append("")
        out.append("guests on the cluster not in services/pbs/backup-jobs.yaml (neither in a job nor excluded):")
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

    def fsinfo(self, node, vmid):
        try:
            return agent_used(self.api.get(f"/nodes/{node}/qemu/{vmid}/agent/get-fsinfo"))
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

    def fsinfo(self, node, vmid):
        try:
            return agent_used(self.get(f"/nodes/{node}/qemu/{vmid}/agent/get-fsinfo"))
        except (RuntimeError, ValueError):
            return None


def main(argv=None, source=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ssh", help="read with pvesh as root on this node instead of the API token")
    parser.add_argument("--datastore-gib", type=float, default=500, help="the datastore's size (services/truenas/storage.yaml volsize)")
    parser.add_argument("--compression", type=float, default=1.0, help="credit for compression (1.0: none)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--file", type=Path, default=JOBS)
    args = parser.parse_args(argv)
    try:
        source = source or (SshSource(args.ssh) if args.ssh else ApiSource())
        resources = source.resources()
    except (urllib.error.URLError, OSError, ValueError, RuntimeError) as error:
        print(f"pbs-capacity: the guests could not be read: {getattr(error, 'reason', error)}", file=sys.stderr)
        return 1
    result = estimate(resources, yaml.safe_load(args.file.read_text()), args.datastore_gib, args.compression, source.fsinfo)
    print(json.dumps(result, indent=2) if args.json else render(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
