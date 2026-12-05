#!/usr/bin/env python3
"""The NAS's storage objects as code (TASK-065): services/truenas/storage.yaml is what TrueNAS should hold.

  plan    compare the file with TrueNAS; exit 2 when something would change, 1 when something is refused
  apply   create and update what the file describes (TRUENAS_STORAGE_APPROVED=yes), then read TrueNAS again and
          compare; exit 1 when a difference is left

Only what the file names is touched: datasets and zvols (by name) and NFS shares (by path). What TrueNAS holds
beyond the file is reported and left alone. Nothing is ever deleted. Refused, before any change: a pool that is not
in the file's `pools` or not on TrueNAS, a zvol that would shrink, a quota below what is already used, a change of
type or of a zvol's block size (both fixed at creation), a dataset whose parent does not exist, two shares of a path.

A filesystem dataset with `owner: {user, group, mode}` gets that owner and mode on its mountpoint directory
(filesystem.setperm, not recursive, ACL kept: TASK-068). Refused: a path that is not the dataset's mountpoint, an
extended ACL, and a dataset that already holds files while its owner differs (changing it then would leave the files
behind: do that by hand). A dataset without `owner` is never touched.
Environment: TRUENAS_API_KEY, TRUENAS_URL and TRUENAS_VERIFY as for services/observability/truenas-exporter.py.
"""
import importlib.util
import os
import re
import sys
import time
from pathlib import Path

import yaml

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


class Invalid(Exception):
    pass


def die(message, code=1):
    print(f"truenas-storage: {message}", file=sys.stderr)
    sys.exit(code)


def connect():
    """The WebSocket client lives with the exporter, which must stay a single file (as in truenas-apps.py)."""
    os.environ.setdefault("TRUENAS_VERIFY", "false")  # the certificate TrueNAS was installed with
    spec = importlib.util.spec_from_file_location("truenas_exporter", ROOT / "services/observability/truenas-exporter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not os.environ.get("TRUENAS_API_KEY"):
        die("set TRUENAS_API_KEY in the environment (scripts/secrets.py run /truenas -- …)")
    return module.connect()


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
                if key in entry:
                    wanted[key] = size(entry[key])
        except Invalid as error:
            problems.append(f"{where}: {error}")
            continue
        for key in ("quota", "refquota"):
            if key in wanted and wanted[key] < GiB:
                problems.append(f"{where}: {key} is at least 1 GiB (TrueNAS's minimum)")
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
    if problems:
        raise Invalid("\n".join(problems))
    datasets.sort(key=lambda d: d["name"].count("/"))  # parents first, file order otherwise (the sort is stable)
    return {"pools": list(pools), "datasets": datasets, "nfs": shares}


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
            if value < used:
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
    live = {d["id"]: d for d in session.call("pool.dataset.query", [], {"extra": {"flat": True}})
            if d["id"].split("/")[0] in managed}
    actions, refusals, owners = [], [], []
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
    reported = []
    for name in sorted(live):
        if "/" in name and name not in names and not any(name.startswith(r + "/") for r in reported):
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
    for pool in document["pools"]:
        promised = sum(d["volsize"] if d["type"] == "volume" and not d["sparse"] else d.get("quota", 0)
                       for d in document["datasets"] if d["name"].split("/")[0] == pool)
        capacity = live_value(live[pool], "used") + live_value(live[pool], "available") if pool in live else 0
        if promised and capacity:
            print(f"{pool}: the file reserves or caps {human(promised)} of {human(capacity)} ({100 * promised / capacity:.0f} %)")
    for refusal in refusals:
        print(f"REFUSED {refusal}")
    return actions, refusals


def wait(session, job, what):
    """filesystem.setperm is a job: wait for its end (at most 10 minutes; one directory takes a moment)."""
    for _ in range(120):
        (state,) = session.call("core.get_jobs", [["id", "=", job]])
        if state["state"] in ("SUCCESS", "FAILED", "ABORTED"):
            if state["state"] != "SUCCESS":
                raise RuntimeError(f"{what}: {state['state']}: {(state.get('error') or '')[:400]}")
            return
        time.sleep(5)
    raise RuntimeError(f"{what}: still running after 10 minutes")


def cmd_plan(session, document):
    actions, refusals = plan(session, document)
    return 1 if refusals else 2 if actions else 0


def cmd_apply(session, document):
    actions, refusals = plan(session, document)
    if refusals:
        print("truenas-storage: nothing applied: resolve what is refused first", file=sys.stderr)
        return 1
    for method, target, payload in actions:
        if method == "filesystem.setperm":
            wait(session, session.call(method, payload), f"{target}: owner")
            print(f"{target}: owner set to {owner_text(payload['uid'], payload['gid'], int(payload['mode'], 8))}")
            continue
        if method.endswith(".create"):
            session.call(method, payload)
        else:
            session.call(method, target, payload)
        print(f"{target}: {method.rsplit('.', 1)[1]}d")
    print("-- read again from TrueNAS --")
    left, refusals = plan(session, document)
    if left or refusals:
        print("truenas-storage: TrueNAS still differs from the file after apply", file=sys.stderr)
        return 1
    return 0


def main(argv):
    commands = {"plan": cmd_plan, "apply": cmd_apply}
    if len(argv) != 1 or argv[0] not in commands:
        die("usage: truenas-storage.py plan | apply")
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
