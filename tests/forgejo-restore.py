#!/usr/bin/env python3
"""The restore exercise of Forgejo (#761): scripts/forgejo-restore.py, its playbook and its Make targets, offline.

prepare clones one night's copies (both replicas' forgejo-daily and the dump's forgejo-dump-daily of the same night)
into the exercise's own datasets, gives only the dump's clone to uid 568, exports them to one disposable address and
refuses leftovers, an app it cannot map and anything but a disposable address; cleanup removes only the exercise's
shares and clones (origin checked, never recursive); the check on the VM (fake docker, psql and HTTP) reports each
check and one RECOVERY line per kind of data, and writes ids, heads and counts only; the live comparison fails on a
different count and notes heads gone live; the playbook runs on an internal network with throwaway secrets and always
removes; the Make targets are approval-gated and always clean up.
"""
import base64
import datetime
import hashlib
import importlib.util
import io
import json
import random
import re
import string
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import reaper  # noqa: E402 - make ends with the test, a timeout included (TASK-122)
spec = importlib.util.spec_from_file_location("forgejo_restore", ROOT / "scripts/forgejo-restore.py")
restore = importlib.util.module_from_spec(spec)
spec.loader.exec_module(restore)
NIGHTS = ("2026-12-20", "2026-12-21")
APP = {"name": "forgejo", "state": "RUNNING", "active_workloads": {
    "container_details": [{"service_name": "forgejo", "image": "codeberg.org/forgejo/forgejo:11.0.1-rootless"},
                          {"service_name": "postgres", "image": "postgres:17.2"}],
    "volumes": [{"source": "/mnt/fast-pool/apps/forgejo/data", "destination": "/var/lib/gitea"},
                {"source": "/mnt/fast-pool/apps/forgejo/data/config", "destination": "/etc/gitea"},
                {"source": "/mnt/tank/forgejo_repos", "destination": "/var/lib/gitea/git"},
                {"source": "/mnt/fast-pool/apps/forgejo/postgres", "destination": "/var/lib/postgresql/data"},
                {"source": "/etc/localtime", "destination": "/etc/localtime"}]}}


# The live app as app.query answered on the first run (#819, 2026-12-24): its Forgejo container mounts the app's
# temporary Docker volume under /tmp/, the exited permissions container mounts it and PostgreSQL's files to set owners.
TMP_VOLUME = "/mnt/.ix-apps/docker/volumes/ix-forgejo_tmp-forgejo/_data"


def mount(source, destination, kind="bind"):
    return {"source": source, "destination": destination, "mode": "rw", "type": kind}


def live_app(forgejo=(), postgres=(), permissions=(), volumes=None):
    """The first run's app, with extra mounts of the Forgejo, postgres and permissions containers; volumes, the app's
    list of every container's mounts, follows from them unless given."""
    forgejo = [mount("/mnt/tank/forgejo_repos", "/var/lib/gitea/git/repositories"),
               mount("/mnt/fast-pool/apps/forgejo/data", "/var/lib/gitea"),
               mount(TMP_VOLUME, "/tmp/gitea", "volume"), mount(TMP_VOLUME, "/tmp/forgejo", "volume"), *forgejo]
    postgres = [mount("/mnt/fast-pool/apps/forgejo/postgres", "/var/lib/postgresql"), *postgres]
    permissions = [mount("/mnt/fast-pool/apps/forgejo/postgres", "/mnt/permission/postgres_postgres_data"),
                   mount(TMP_VOLUME, "/mnt/permission/temp", "volume"), *permissions]
    details = [{"service_name": "forgejo", "image": "codeberg.org/forgejo/forgejo:11.0.1-rootless", "volume_mounts": forgejo},
               {"service_name": "postgres", "image": "postgres:17.2", "volume_mounts": postgres},
               {"service_name": "permissions", "image": "ixsystems/container-utils:1.0.2", "state": "exited",
                "volume_mounts": permissions}]
    return {"name": "forgejo", "state": "RUNNING", "active_workloads": {
        "container_details": details,
        "volumes": volumes if volumes is not None else [dict(m) for m in (*forgejo, *postgres, *permissions)]}}


# The replicas' ACL properties as the third run read them (#819): the data replica inherits POSIX from backup-pool, the
# repositories' replica received NFSv4 with its source's local value. (acltype, aclmode, source) per replica.
ACLS = {"data": ("POSIX", "DISCARD", "INHERITED"), "repos": ("NFSV4", "PASSTHROUGH", "RECEIVED"),
        "dump": ("POSIX", "DISCARD", "INHERITED")}
# The live data dataset's (#819 run 9): NFSv4, its own value; read for the data clone, nothing else of it.
LIVE_DATA_ACL = ("NFSV4", "PASSTHROUGH", "LOCAL")


def acl_property(value, source):
    """A property as pool.dataset.query answers it: `value` upper case, `rawvalue` as ZFS writes it."""
    return {"value": value, "rawvalue": value.lower(), "parsed": value.lower(), "source": source}


APPS_ACCOUNT = {"id": 35, "uid": 568, "username": "apps", "builtin": True, "email": "planted@example.invalid",
                "sshpubkey": "ssh-ed25519 planted-acl-who-a1", "group": {"id": 41, "bsdgrp_gid": 568, "bsdgrp_group": "apps"}}


# Values planted in the fake middleware's answers that no allow-listed key carries: none may reach the survey (#989).
PLANTED = {"comment": "planted-comment-7f3a", "password": "planted-pg-password-91c2", "owner": "planted-owner-name-5d",
           "user": "planted-user-name-0e", "env": "planted-env-secret-44b", "who": "planted-acl-who-a1",
           "email": "planted@example.invalid", "address": "192.168.0.77"}
# app.config as the catalog app answers it: run_as, and secrets that must never be printed.
DEFAULT_APP_CONFIG = {"run_as": {"user": 568, "group": 568},
                      "forgejo": {"postgres_password": PLANTED["password"], "additional_envs": [{"name": "X", "value": PLANTED["env"]}],
                                  "run_as": {"user": "not-a-number"}},
                      "network": {"web_port": {"host_ips": [PLANTED["address"]]}}}
WRITES = ("pool.dataset.create", "pool.snapshot.clone", "filesystem.setperm", "sharing.nfs.create", "sharing.nfs.delete",
          "pool.dataset.delete")


def default_props(acls, live_acl):
    """The survey's view of the datasets: the replicas' and the live data's from the exercise's own fixtures, aclinherit
    added; the live repositories' NFSv4, backup-pool's POSIX."""
    props = {restore.SOURCES[name]: {"acltype": a[0:3:2], "aclmode": a[1:3]} for name, a in acls.items() if a}
    if live_acl:
        props[restore.LIVE_DATA_DATASET] = {"acltype": live_acl[0:3:2], "aclmode": live_acl[1:3]}
    props[restore.LIVE_REPOS_DATASET] = {"acltype": ("NFSV4", "LOCAL"), "aclmode": ("PASSTHROUGH", "LOCAL")}
    props[restore.POOL] = {"acltype": ("POSIX", "LOCAL"), "aclmode": ("DISCARD", "LOCAL")}
    for dataset, found in props.items():
        found["aclinherit"] = ("PASSTHROUGH", "LOCAL") if dataset.startswith(("fast-pool", "tank")) else ("RESTRICTED", "DEFAULT")
    return props


def root(mode=0o755, uid=0, gid=0, acl=False, acltype="POSIX1E", entries=((0o770, 568, 0, True, "DIRECTORY", 2),)):
    """A mountpoint as filesystem.stat, getacl and listdir answer it, with names and accounts planted in the keys the
    survey drops; entries: (mode, uid, gid, acl, type, how many)."""
    listed = []
    for n, (m, u, g, a, kind, count) in enumerate(entries):
        for i in range(count):
            listed.append({"name": f"{PLANTED['owner']}-{n}-{i}", "path": f"/x/{PLANTED['owner']}-{n}-{i}", "realpath": "/x",
                           "type": kind, "size": 3, "mode": (0o40000 if kind == "DIRECTORY" else 0o100000) | m, "acl": a,
                           "uid": u, "gid": g, "is_mountpoint": False, "is_ctldir": False, "xattrs": [PLANTED["env"]]})
    return {"stat": {"realpath": "/x", "type": "DIRECTORY", "mode": 0o40000 | mode, "uid": uid, "gid": gid, "acl": acl,
                     "is_mountpoint": True, "user": PLANTED["user"], "group": PLANTED["user"], "inode": 7},
            "acl": {"path": "/x", "acltype": acltype, "trivial": not acl, "uid": uid, "gid": gid,
                    "acl": [{"tag": "USER", "who": PLANTED["who"], "id": 568}] if acl else []},
            "entries": listed}


def default_roots():
    return {f"/mnt/{d}": root() for role, d in restore.SURVEY_DATASETS.items() if role != "pool"}


class FakeTrueNAS:
    """The calls the exercise makes, as TrueNAS 25.10 answers them; anything else fails the test."""

    def __init__(self, nights=NIGHTS, apps=None, dump_written=(0, 20), dump_day=0, dump=True, timezone="Europe/Paris",
                 acls=None, accounts=None, live_acl=LIVE_DATA_ACL, props=None, roots=None, app_config=None):
        self.snapshots = {name: {restore.SCHEMAS[name].format(n) for n in nights} | {"forgejo-hourly-2026-12-21_07-00"}
                          for name in restore.SOURCES}
        self.apps = [APP] if apps is None else apps
        self.datasets, self.shares, self.calls = {}, [], []
        # The dump file in the cloned night's snapshot: written at that hour and minute (Paris time), dump_day days off.
        self.dump_written, self.dump_day, self.night = dump_written, dump_day, None
        # dump=False: the night's copy holds no forgejo.dump (the first night after the apply, a dump that never ran).
        self.dump, self.timezone = dump, timezone
        self.acls = {**ACLS, **(acls or {})}
        self.live_acl = live_acl
        # TrueNAS's accounts as user.query answers them (25.10): the apps account, uid and gid 568 (#819 run 5).
        self.accounts = [APPS_ACCOUNT] if accounts is None else accounts
        # The survey's reads (#989): every dataset's ACL properties with aclinherit ({dataset: {property: (value,
        # source)}}), each mountpoint's stat, ACL and first level ({path: {"stat", "acl", "entries"}}), app.config.
        self.props = default_props(self.acls, self.live_acl) if props is None else props
        self.roots = default_roots() if roots is None else roots
        self.app_config = DEFAULT_APP_CONFIG if app_config is None else app_config

    def call(self, method, *params):
        self.calls.append((method, params))
        if method == "pool.snapshot.query":
            (filters,), options = params[0], params[1]
            assert filters[:2] == ["dataset", "="] and options == {"select": ["dataset", "snapshot_name"]}, params
            name = next(k for k, v in restore.SOURCES.items() if v == filters[2])
            return [{"dataset": filters[2], "snapshot_name": s} for s in sorted(self.snapshots[name])]
        if method == "app.query":
            assert params == ([["name", "=", "forgejo"]],)
            return self.apps
        if method == "pool.dataset.query" and params[0][0][:2] == ["id", "="] and \
                params[1]["extra"]["properties"] == ["aclinherit", "aclmode", "acltype"]:   # the survey's (#989)
            (flt,), options = params[0], params[1]
            assert options == {"extra": {"flat": True, "retrieve_children": False, "properties": ["aclinherit", "aclmode", "acltype"]}}
            if flt[2] not in self.props:
                return []
            return [{"id": flt[2], "comments": {"value": PLANTED["comment"], "source": "LOCAL"},
                     **{k: acl_property(v, src) for k, (v, src) in self.props[flt[2]].items()}}]
        if method == "pool.dataset.query" and params[0][0][:2] == ["id", "="]:
            (flt,), options = params[0], params[1]
            assert options == {"extra": {"flat": True, "retrieve_children": False, "properties": ["aclmode", "acltype"]}}, options
            if flt[2] == restore.LIVE_DATA_DATASET:   # the live data dataset: its ACL properties only, read only
                if self.live_acl is None:
                    return []
                acltype, aclmode, source = self.live_acl
                return [{"id": flt[2], "acltype": acl_property(acltype, source), "aclmode": acl_property(aclmode, source)}]
            name = next((k for k, v in restore.SOURCES.items() if v == flt[2]), None)
            assert name, f"only the replicas' and the live data dataset's ACL properties are read: {flt}"
            if self.acls[name] is None:
                return []
            acltype, aclmode, source = self.acls[name]
            return [{"id": flt[2], "acltype": acl_property(acltype, source), "aclmode": acl_property(aclmode, source)}]
        if method == "pool.dataset.query":
            (flt,), options = params[0], params[1]
            assert flt[:2] == ["id", "^"] and flt[2] == restore.PARENT and options["extra"]["flat"]
            return [dict(d) for name, d in self.datasets.items() if name.startswith(flt[2])]
        if method == "pool.dataset.create":
            (data,) = params
            assert data == {"name": restore.PARENT, "type": "FILESYSTEM", "quota": 4 * 1024 ** 3, "comments": restore.MARKER}, data
            # As TrueNAS 25.10.7 answers (#765): `value` upper-cased, `rawvalue` and `parsed` as written.
            self.datasets[data["name"]] = {"id": data["name"], "user_properties": {"comments": {
                "value": data["comments"].upper(), "rawvalue": data["comments"], "parsed": data["comments"]}}}
            return {}
        if method == "pool.snapshot.clone":
            (data,) = params
            source, snapshot = data["snapshot"].split("@")
            name = next(k for k, v in restore.SOURCES.items() if v == source)
            assert data["dataset_dst"] == restore.CLONES[name] and snapshot in self.snapshots[name], data
            acltype, aclmode, _ = self.acls[name]
            if name == "data" and self.live_acl and self.acls["data"][:2] != self.live_acl[:2]:
                acltype, aclmode, _ = self.live_acl   # given the live dataset's (#819 run 9)
            assert data["dataset_properties"] == {"readonly": "off", "acltype": acltype.lower(), "aclmode": aclmode.lower()}, data
            if name == "dump":
                self.night = re.search(r"\d{4}-\d{2}-\d{2}", snapshot).group(0)
            self.datasets[data["dataset_dst"]] = {"id": data["dataset_dst"], "origin": {
                "value": data["snapshot"].upper(), "rawvalue": data["snapshot"], "parsed": data["snapshot"]}}
            return True
        if method == "filesystem.setperm":
            (data,) = params
            assert data == {"path": f"/mnt/{restore.CLONES['dump']}", "uid": 568, "gid": 568, "mode": "700",
                            "options": {"recursive": True, "traverse": False, "stripacl": False}}, data
            assert restore.CLONES["dump"] in self.datasets, "the clone, after it exists"
            return 42
        if method == "system.general.config":
            assert params == ()
            return {"timezone": self.timezone, "language": "en"}
        if method == "filesystem.stat" and params[0] in self.roots:   # the survey's (#989)
            if isinstance(self.roots[params[0]], Exception):
                raise self.roots[params[0]]
            return dict(self.roots[params[0]]["stat"])
        if method == "filesystem.getacl":
            assert params[1:] == (True, False) and params[0] in self.roots, params
            return dict(self.roots[params[0]]["acl"])
        if method == "filesystem.listdir":
            assert params[1:] == ([], {}) and params[0] in self.roots, params
            return [dict(e) for e in self.roots[params[0]]["entries"]]
        if method == "app.config":
            assert params == ("forgejo",), params
            return json.loads(json.dumps(self.app_config))
        if method == "filesystem.stat":
            assert params == (f"/mnt/{restore.CLONES['dump']}/forgejo.dump",) and restore.CLONES["dump"] in self.datasets, params
            if not self.dump:  # as the session reports a middleware error
                raise RuntimeError(f"filesystem.stat: [ENOENT] Path {params[0]} not found")
            day = datetime.date.fromisoformat(self.night) + datetime.timedelta(days=self.dump_day)
            zone = datetime.timezone(datetime.timedelta(hours=1))   # Paris in December
            return {"mtime": datetime.datetime.combine(day, datetime.time(*self.dump_written), zone).timestamp(), "size": 1024}
        if method == "user.query":
            assert params == ([["uid", "=", 568]],), params
            assert restore.PARENT not in self.datasets, "the account read before anything is created"
            return [dict(a) for a in self.accounts]
        if method == "sharing.nfs.query":
            return [dict(s) for s in self.shares]
        if method == "sharing.nfs.create":
            (data,) = params
            # root mapped to the files' owner, never to root (no_root_squash) and never everyone (mapall)
            assert data["mapall_user"] is None and data["mapall_group"] is None and data["networks"] == [], data
            assert (data["maproot_user"], data["maproot_group"]) == ("apps", "apps"), data
            self.shares.append({"id": len(self.shares) + 1, **data})
            return self.shares[-1]
        if method == "sharing.nfs.delete":
            self.shares = [s for s in self.shares if s["id"] != params[0]]
            return True
        if method == "pool.dataset.delete":
            name, options = params
            assert options == {"recursive": False, "force": False}, "never recursive, never forced"
            assert not any(n.startswith(name + "/") for n in self.datasets), "ZFS refuses a dataset with children"
            del self.datasets[name]
            return True
        raise AssertionError(f"the exercise called {method}")


def quiet(call, *args, **kwargs):
    out = io.StringIO()
    with redirect_stdout(out):
        result = call(*args, **kwargs)
    return result, out.getvalue()


def refused(call, *args, expected):
    try:
        quiet(call, *args)
    except restore.Refused as error:
        assert expected in str(error), (expected, str(error))
        return
    raise AssertionError(f"accepted although {expected}")


# A survey document as `forgejo-restore.py survey` prints it (#989), written by hand: the first run's app (live_app), the
# replicas' ACL properties of the third run (ACLS), the live data's of the ninth (LIVE_DATA_ACL). Synthetic until the
# operator decides whether the real one may be published; the lead keeps the real one in .local/forgejo-restore/.
def _group(type_, uid, gid, mode, acl, count):
    return {"acl": acl, "count": count, "gid": gid, "is_mountpoint": False, "mode": mode, "type": type_, "uid": uid}


def _props(acltype, aclmode, aclinherit, source, inherit_source=None):
    return {"aclinherit": {"source": inherit_source or source, "value": aclinherit},
            "aclmode": {"source": source, "value": aclmode}, "acltype": {"source": source, "value": acltype}}


SURVEY_DOC = {
    "survey": 1, "surveyed": "2026-12-24",
    "datasets": {
        "live-data": {"dataset": "fast-pool/apps/forgejo/data", "properties": _props("nfsv4", "passthrough", "passthrough", "LOCAL"),
                      "root": {"type": "DIRECTORY", "uid": 0, "gid": 0, "mode": "0755", "acl": True, "is_mountpoint": True},
                      "acl": {"acltype": "NFS4", "trivial": False, "entries": 3},
                      "first_level": {"total": 4, "groups": [_group("FILE", 568, 568, "0640", True, 1),
                                                             _group("DIRECTORY", 568, 568, "0750", True, 3)]}},
        "live-repos": {"dataset": "tank/forgejo_repos", "properties": _props("nfsv4", "passthrough", "passthrough", "LOCAL"),
                       "root": {"type": "DIRECTORY", "uid": 0, "gid": 0, "mode": "0770", "acl": True, "is_mountpoint": True},
                       "acl": {"acltype": "NFS4", "trivial": False, "entries": 2},
                       "first_level": {"total": 2, "groups": [_group("DIRECTORY", 568, 0, "0770", True, 2)]}},
        "replica-data": {"dataset": "backup-pool/backups/forgejo/fast-pool-apps-forgejo-data",
                         "properties": _props("posix", "discard", "restricted", "INHERITED"),
                         "root": {"type": "DIRECTORY", "uid": 0, "gid": 0, "mode": "0755", "acl": False, "is_mountpoint": True},
                         "acl": {"acltype": "POSIX1E", "trivial": True, "entries": 0},
                         "first_level": {"total": 4, "groups": [_group("FILE", 568, 568, "0640", False, 1),
                                                                _group("DIRECTORY", 568, 568, "0750", False, 3)]}},
        "replica-repos": {"dataset": "backup-pool/backups/forgejo/tank-forgejo_repos",
                          "properties": _props("nfsv4", "passthrough", "passthrough", "RECEIVED"),
                          "root": {"type": "DIRECTORY", "uid": 0, "gid": 0, "mode": "0770", "acl": True, "is_mountpoint": True},
                          "acl": {"acltype": "NFS4", "trivial": False, "entries": 2},
                          "first_level": {"total": 2, "groups": [_group("DIRECTORY", 568, 0, "0770", True, 2)]}},
        "replica-dump": {"dataset": "backup-pool/backups/forgejo/database-dump",
                         "properties": _props("posix", "discard", "restricted", "INHERITED"),
                         "root": {"type": "DIRECTORY", "uid": 0, "gid": 0, "mode": "0700", "acl": False, "is_mountpoint": True},
                         "acl": {"acltype": "POSIX1E", "trivial": True, "entries": 0},
                         "first_level": {"total": 1, "groups": [_group("FILE", 0, 0, "0600", False, 1)]}},
        "pool": {"dataset": "backup-pool", "properties": _props("posix", "discard", "restricted", "LOCAL", "DEFAULT")}},
    "app": {"containers": [{"service": "forgejo", "image": "codeberg.org/forgejo/forgejo:11.0.1-rootless", "state": "running"},
                           {"service": "postgres", "image": "postgres:17.2", "state": "running"},
                           {"service": "permissions", "image": "ixsystems/container-utils:1.0.2", "state": "exited"}],
            "mounts": [{"container": "forgejo", "destination": "/tmp/forgejo", "source": TMP_VOLUME, "type": "volume"},
                       {"container": "forgejo", "destination": "/tmp/gitea", "source": TMP_VOLUME, "type": "volume"},
                       {"container": "forgejo", "destination": "/var/lib/gitea", "source": "/mnt/fast-pool/apps/forgejo/data", "type": "bind"},
                       {"container": "forgejo", "destination": "/var/lib/gitea/git/repositories", "source": "/mnt/tank/forgejo_repos", "type": "bind"},
                       {"container": "permissions", "destination": "/mnt/permission/postgres_postgres_data",
                        "source": "/mnt/fast-pool/apps/forgejo/postgres", "type": "bind"},
                       {"container": "permissions", "destination": "/mnt/permission/temp", "source": TMP_VOLUME, "type": "volume"},
                       {"container": "postgres", "destination": "/var/lib/postgresql", "source": "/mnt/fast-pool/apps/forgejo/postgres", "type": "bind"}],
            "layout": "as prepare maps it",
            "run_as": [{"key": "run_as.group", "value": 568}, {"key": "run_as.user", "value": 568}]},
    "account": {"uid": 568, "username": "apps", "group": "apps", "gid": 568},
    "nights": {"newest": "2026-12-21"}, "timezone": "Europe/Paris", "leftovers": "none", "data_clone_set_by_hand": True,
    "refusals": []}


def survey_fake(doc):
    """The fake middleware a survey document describes (#989): the tests replay the recorded facts. Every answer
    carries values the allow-list must drop (PLANTED): names, accounts, secrets, an address."""
    def acl_of(role):
        found = doc["datasets"][role]["properties"]
        return (found["acltype"]["value"].upper(), found["aclmode"]["value"].upper(), found["acltype"]["source"])
    props = {d["dataset"]: {k: (v["value"].upper(), v["source"]) for k, v in d["properties"].items()} for d in doc["datasets"].values()}
    roots = {}
    for role, d in doc["datasets"].items():
        if role == "pool":
            continue
        r, a = d["root"], d["acl"]
        entries = [(int(g["mode"], 8), g["uid"], g["gid"], g["acl"], g["type"], g["count"]) for g in d["first_level"]["groups"]]
        made = root(int(r["mode"], 8), r["uid"], r["gid"], r["acl"], a["acltype"], entries)
        made["acl"].update(trivial=a["trivial"], acl=[{"tag": "USER", "who": PLANTED["who"], "id": 568}] * a["entries"])
        roots[f"/mnt/{d['dataset']}"] = made
    details = [{"service_name": c["service"], "image": c["image"], "state": c["state"], "environment": {"PG": PLANTED["env"]},
                "volume_mounts": [mount(m["source"], m["destination"], m["type"]) for m in doc["app"]["mounts"]
                                  if m["container"] == c["service"]]} for c in doc["app"]["containers"]]
    app = {"name": "forgejo", "state": "RUNNING", "notes": PLANTED["comment"], "active_workloads": {
        "container_details": details, "volumes": [mount(m["source"], m["destination"], m["type"]) for m in doc["app"]["mounts"]]}}
    config = json.loads(json.dumps(DEFAULT_APP_CONFIG))
    config["run_as"] = {e["key"].split(".")[-1]: e["value"] for e in doc["app"]["run_as"]}
    account = dict(APPS_ACCOUNT, username=doc["account"]["username"],
                   group={"id": 41, "bsdgrp_gid": doc["account"]["gid"], "bsdgrp_group": doc["account"]["group"]})
    newest = doc["nights"]["newest"]
    earlier = (datetime.date.fromisoformat(newest) - datetime.timedelta(days=1)).isoformat()
    return FakeTrueNAS(nights=(earlier, newest), apps=[app], timezone=doc["timezone"], accounts=[account],
                       acls={k: acl_of(f"replica-{k}") for k in ("data", "repos", "dump")}, live_acl=acl_of("live-data"),
                       props=props, roots=roots, app_config=config)


def without_date(doc):
    return {k: v for k, v in doc.items() if k != "surveyed"}


SURVEY_READS = {"pool.dataset.query", "filesystem.stat", "filesystem.getacl", "filesystem.listdir", "app.query", "app.config",
                "user.query", "pool.snapshot.query", "system.general.config", "sharing.nfs.query"}


def test_survey():
    """#989: the survey reads, never writes, and prints only allow-listed keys. Replayed from a recorded document, it
    gives that document back."""
    fake = survey_fake(SURVEY_DOC)
    doc, out = quiet(restore.survey, fake)
    assert out == "", "the document is the output; nothing else printed by the function"
    assert without_date(doc) == without_date(SURVEY_DOC), json.dumps(doc, indent=1, sort_keys=True)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", doc["surveyed"])
    assert [m for m, _ in fake.calls if m in WRITES] == [], "zero writes"
    assert {m for m, _ in fake.calls} <= SURVEY_READS, {m for m, _ in fake.calls} - SURVEY_READS
    text = json.dumps(doc)
    for value in PLANTED.values():
        assert value not in text, (value, "outside the allow-list")
    assert "secret" not in text and "inode" not in text and "user_properties" not in text
    # the exercise's own fixtures: the survey completes with every part, zero writes
    fake = FakeTrueNAS(apps=[live_app()])
    doc, _ = quiet(restore.survey, fake)
    assert doc["refusals"] == [] and doc["app"]["layout"] == "as prepare maps it" and doc["leftovers"] == "none", doc
    assert set(doc["datasets"]) == set(restore.SURVEY_DATASETS) and "root" not in doc["datasets"]["pool"], doc["datasets"]
    assert [m for m, _ in fake.calls if m in WRITES] == []
    # `forgejo-restore.py survey`: the session's command, JSON on stdout, the session closed
    closed = []
    fake = survey_fake(SURVEY_DOC)
    fake.close = lambda: closed.append(True)
    module = type(sys)("truenas_session")
    module.connect = lambda fail: fake
    saved = sys.modules.get("truenas_session")
    sys.modules["truenas_session"] = module
    try:
        code, out = quiet(restore.main, ["survey"])
    finally:
        if saved is None:
            del sys.modules["truenas_session"]
        else:
            sys.modules["truenas_session"] = saved
    assert code == 0 and closed == [True] and without_date(json.loads(out)) == without_date(SURVEY_DOC), out
    assert [m for m, _ in fake.calls if m in WRITES] == []
    for value in PLANTED.values():
        assert value not in out


def test_survey_allow_list():
    """#989: allowed() keeps what SURVEY_KEYS names, of the kind it names; everything else is dropped."""
    keys = restore.SURVEY_KEYS
    assert restore.allowed({"survey": 1, "unknown": "x", "timezone": "UTC"}, keys) == {"survey": 1, "timezone": "UTC"}
    assert restore.allowed({"survey": True, "leftovers": 5, "refusals": ["a", 3, None]}, keys) == {"refusals": ["a"]}, "bool is not an int"
    assert restore.allowed({"account": {"uid": 568, "password": "p", "username": ["x"]}}, keys) == {"account": {"uid": 568}}
    assert restore.allowed({"datasets": {"other": {"dataset": "x"}, "pool": {"dataset": "backup-pool", "secret": 1}}}, keys) == \
        {"datasets": {"pool": {"dataset": "backup-pool"}}}
    assert restore.allowed({"timezone": "at 192.168.0.13 and 10.0.0.1"}, keys) == {"timezone": "at (an address) and (an address)"}
    assert restore.allowed({"timezone": "v1.2.3.4.5 a1.2.3.4"}, keys)["timezone"] == "v1.2.3.4.5 a(an address)", "digits only"
    assert len(restore.allowed({"leftovers": "x" * 5000}, keys)["leftovers"]) == restore.SURVEY_TEXT
    assert restore.allowed({"app": {"mounts": "not a list", "run_as": [{"key": "a", "value": "568"}]}}, keys) == {"app": {"run_as": [{"key": "a"}]}}
    assert restore.allowed("not a dict", keys) is None
    # run_as only, a number only, plain keys only, four levels at most
    config = {"run_as": {"user": 568, "group": True}, "a": {"b": {"c": {"run_as": {"user": 1}}}}, "Bad Key": {"run_as": {"user": 2}},
              "x": {"y": {"z": {"w": {"run_as": {"user": 3}}}}}, "postgres": {"user": 999, "group": 999}}
    assert restore.run_as_values(config) == [{"key": "a.b.c.run_as.user", "value": 1}, {"key": "run_as.user", "value": 568}]


def test_survey_refusals():
    """#989: every refusal prepare would raise on the survey's reads is listed, in prepare's words; a read that fails is
    kept as the kind of error; the survey goes on through all of it and still writes nothing."""
    apps = [live_app(forgejo=[mount("/mnt/.ix-apps/app_mounts/forgejo/config", "/etc/gitea-extra")])]
    fake = FakeTrueNAS(apps=apps, acls={"repos": ("WEIRD", "PASSTHROUGH", "RECEIVED")}, accounts=[])
    fake.roots[f"/mnt/{restore.LIVE_REPOS_DATASET}"] = RuntimeError("filesystem.stat: [EACCES] denied")
    doc, _ = quiet(restore.survey, fake)
    refusals = "\n".join(doc["refusals"])
    assert "layout: the app mounts a host path the copies do not hold" in refusals and doc["app"]["layout"].startswith("the app mounts"), doc
    assert "replica-repos ACL: backup-pool/backups/forgejo/tank-forgejo_repos: acltype 'weird' is none of" in refusals, refusals
    assert "account: 0 TrueNAS accounts with uid 568" in refusals and doc["account"]["error"].startswith("0 TrueNAS accounts"), doc
    assert doc["datasets"]["live-repos"]["root"] == {"error": "RuntimeError"}, doc["datasets"]["live-repos"]
    assert "acl" in doc["datasets"]["live-repos"] and "data_clone_set_by_hand" in doc
    assert [m for m, _ in fake.calls if m in WRITES] == []
    # an earlier run's clone left behind: prepare's preflight refusal, listed
    fake = FakeTrueNAS(apps=[live_app()])
    fake.datasets[restore.PARENT] = {"id": restore.PARENT}
    fake.accounts = [APPS_ACCOUNT]
    fake.call = (lambda call: lambda method, *params: [dict(a) for a in fake.accounts] if method == "user.query" else call(method, *params))(fake.call)
    doc, _ = quiet(restore.survey, fake)
    assert "leftovers: backup-pool/forgejo-restore left from an earlier run" in doc["refusals"][0] and doc["leftovers"].startswith(restore.PARENT), doc
    # no night, no app, a dataset that does not answer: listed, the rest still read
    fake = FakeTrueNAS(nights=(), apps=[], props={})
    doc, _ = quiet(restore.survey, fake)
    assert doc["nights"]["error"].startswith("no night with all three copies") and doc["app"]["error"] == "0 apps named forgejo", doc
    assert doc["datasets"]["pool"] == {"dataset": "backup-pool", "error": "0 datasets answered"}, doc["datasets"]["pool"]
    assert all(d["error"] == "0 datasets answered" and "properties" not in d for d in doc["datasets"].values()), doc["datasets"]


def test_survey_drift():
    """#989: prepare compares the live facts with the recorded survey before it creates anything and prints one NOTE per
    difference; never a refusal; the date and the newest night are not compared."""
    fake = survey_fake(SURVEY_DOC)
    result, out = quiet(restore.prepare, fake, "192.168.0.241", recorded=SURVEY_DOC)
    assert "NOTE survey: the live facts against the survey of 2026-12-24: as recorded" in out and "drift" not in out, out
    methods = [m for m, _ in fake.calls]
    assert max(i for i, m in enumerate(methods) if m in ("filesystem.listdir", "app.config")) < methods.index("pool.dataset.create")
    assert result["night"] == "2026-12-21"
    # drifted: a mode, the time zone, a replica's aclinherit source; a note each, prepare goes on
    changed = json.loads(json.dumps(SURVEY_DOC))
    changed["datasets"]["live-repos"]["root"]["mode"] = "0750"
    changed["datasets"]["live-data"]["first_level"] = {"total": 6, "groups": [_group("FILE", 568, 568, "0640", True, 1),
                                                                              _group("DIRECTORY", 568, 568, "0750", True, 5)]}
    changed["datasets"]["replica-repos"]["properties"]["aclinherit"]["source"] = "INHERITED"
    fake = survey_fake(changed)
    result, out = quiet(restore.prepare, fake, "192.168.0.241", recorded=SURVEY_DOC)
    for line in ('NOTE survey drift: datasets.live-repos.root.mode: recorded "0770", live "0750"',
                 "NOTE survey drift: datasets.live-data.first_level.total: recorded 4, live 6",
                 "NOTE survey drift: datasets.live-data.first_level.groups[1].count: recorded 3, live 5",
                 'NOTE survey drift: datasets.replica-repos.properties.aclinherit.source: recorded "RECEIVED", live "INHERITED"',
                 "NOTE survey: the live facts against the survey of 2026-12-24: 4 differences (above): the exercise was written "
                 "for the recorded ones"):
        assert line in out, (line, out)
    assert result["night"] == "2026-12-21" and restore.PARENT in fake.datasets, "a note, never a refusal"
    # a part that disappeared, and one that appeared, are differences too
    gone = json.loads(json.dumps(SURVEY_DOC))
    del gone["datasets"]["live-data"]["first_level"]["groups"][0]
    # the DIRECTORY group moved to position 0 (its count, mode and type differ there: 3), position 1 only live (7 keys)
    assert quiet(restore.survey_drift, gone, SURVEY_DOC)[0] == 10
    # the volatile keys are not compared; another date is named
    later = dict(SURVEY_DOC, surveyed="2027-01-02", nights={"newest": "2027-01-01"})
    count, out = quiet(restore.survey_drift, later, SURVEY_DOC)
    assert count == 0 and "the survey of 2027-01-02: as recorded" in out, out
    # not a survey: not compared, said so
    count, out = quiet(restore.survey_drift, {"x": 1}, SURVEY_DOC)
    assert count == 0 and "NOTE survey: the recorded document is not a survey (format 1): not compared" in out
    # many differences: the first twenty, then how many more
    many = json.loads(json.dumps(SURVEY_DOC))
    many["app"]["mounts"] = []
    count, out = quiet(restore.survey_drift, many, SURVEY_DOC)
    assert count == 28 and out.count("NOTE survey drift: app.mounts") == 20 and "NOTE survey drift: 8 more differences" in out, out
    # where prepare finds it: FORGEJO_RESTORE_SURVEY, else .local/forgejo-restore/survey.json when it exists
    import os
    saved_env, saved_file = os.environ.get("FORGEJO_RESTORE_SURVEY"), restore.SURVEY_FILE
    try:
        with tempfile.TemporaryDirectory() as work:
            os.environ.pop("FORGEJO_RESTORE_SURVEY", None)
            restore.SURVEY_FILE = Path(work) / "absent.json"
            got, out = quiet(restore.recorded_survey)
            assert got is None and "NOTE survey: none recorded" in out, out
            restore.SURVEY_FILE = Path(work) / "survey.json"
            restore.SURVEY_FILE.write_text(json.dumps(SURVEY_DOC))
            assert quiet(restore.recorded_survey)[0] == SURVEY_DOC
            os.environ["FORGEJO_RESTORE_SURVEY"] = str(Path(work) / "broken.json")
            Path(work, "broken.json").write_text("{not json")
            got, out = quiet(restore.recorded_survey)
            assert got is None and "NOTE survey: the recorded survey is not readable (JSONDecodeError)" in out, out
    finally:
        restore.SURVEY_FILE = saved_file
        if saved_env is None:
            os.environ.pop("FORGEJO_RESTORE_SURVEY", None)
        else:
            os.environ["FORGEJO_RESTORE_SURVEY"] = saved_env


def test_independent_checks():
    """#989: one run reports every independent check. A failed sign-in (or an account that cannot be created) skips only
    what needs the API; the database's and the files' checks still run. An error inside a check is its own FAIL line.
    A Forgejo that does not answer while its container runs still shows the files' checks. Acceptance is unchanged:
    each such run fails, and a check skipped is "NOT shown", never "restored", nor is a kind that names it."""
    # two independent failures (three here) in one run: no sign-in, a row without its directory, no host key
    vm = FakeVM()
    vm.created = "New user 'x' has been successfully created!\n"
    vm.repos = "/var/lib/gitea/git/repositories/secret-owner/private-repo.git\n"
    vm.keys = ""
    code, out, results = checked(vm)
    assert code == 1, out
    for line in ("FAIL the throwaway account created, but its generated password was not found in Forgejo's output: no local "
                 "account signs in",
                 "FAIL database and repositories on disk agree: 2 rows, 1 repositories and 0 wikis on disk; rows without their repository: #12",
                 "FAIL SSH host keys in the restored data: 0", "PASS the local administrator restored",
                 "PASS the data root /var/lib/gitea writable", "RECOVERY accounts and sign-in: FAILED",
                 "RECOVERY repositories (Git): NOT shown", "RECOVERY SSH host keys: FAILED", "RECOVERY LFS objects: NOT shown"):
        assert line in out, (line, out)
    assert not any("clone" in c for c in vm.commands) and results["repositories"] == [], "nothing that needs the API"
    # the account cannot be created at all (it used to end the run with an exception, no results): FAIL, the rest runs
    vm = FakeVM()
    vm.create_code = 1
    code, out, results = checked(vm)
    assert code == 1 and "FAIL the throwaway account not created (exit 1): no local account signs in" in out, out
    assert "PASS database and repositories on disk agree" in out and "PASS SSH host keys in the restored data: 2" in out, out
    assert results["recovery"]["accounts and sign-in"] == "FAILED", results
    # the database and the files agree, but the LFS and attachment samples never ran: that kind is not "restored"
    assert results["recovery"]["database and files of the night (repositories both ways; LFS objects and attachments: the sampled ones)"] == "NOT shown (not every check of this kind ran)", results
    assert results["recovery"]["LFS objects"] == "NOT shown" and results["recovery"]["SSH host keys"] == "restored", results
    # an error inside a check (PostgreSQL fails the administrator query; an LFS download reset): its own FAIL, the next
    # checks still run, the results written
    vm = FakeVM()
    vm.admin_error, vm.lfs_error = True, True
    code, out, results = checked(vm)
    assert code == 1 and "FAIL the local administrator restored: not completed (RuntimeError)" in out, out
    assert "FAIL LFS: not completed (ConnectionResetError)" in out and "PASS release assets: 1 downloaded" in out, out
    assert "PASS a local account signs in" in out and "PASS SSH host keys in the restored data: 2" in out, out
    assert results["recovery"]["LFS objects"] == "FAILED" and results["recovery"]["accounts and sign-in"] == "FAILED", results
    assert len(results["repositories"]) == 2, "the repositories still read"
    # the repository rows unreadable: both lines that need them say so, the rest runs
    vm = FakeVM()
    saved_sql = vm.sql
    vm.sql = lambda container, query: (_ for _ in ()).throw(RuntimeError("psql")) if "FROM repository r" in query else saved_sql(container, query)
    code, out, results = checked(vm)
    assert code == 1 and "FAIL every repository of the database answered: the repository rows are not readable (RuntimeError)" in out, out
    assert "FAIL database and repositories on disk: not compared (the repository rows are not readable)" in out, out
    assert "PASS SSH host keys in the restored data: 2" in out and "RECOVERY repositories (Git): FAILED" in out, out
    # the samples need the API, not the rows: they still run; the night's kind fails on the comparison not made
    assert "PASS release assets: 1 downloaded" in out and results["recovery"]["LFS objects"] == "restored", out
    assert results["recovery"]["database and files of the night (repositories both ways; LFS objects and attachments: the sampled ones)"] == "FAILED", results
    # a check that exceeds its timeout: its own FAIL line, the run goes on to the results
    vm = FakeVM()
    vm.keys_timeout = True
    code, out, results = checked(vm)
    assert code == 1 and "FAIL SSH host keys in the restored data: not completed (TimeoutExpired)" in out, out
    assert results["recovery"]["SSH host keys"] == "FAILED" and results["recovery"]["LFS objects"] == "restored", results
    # Forgejo never answers while its container runs: what the files show is still reported; RECOVERY stays NOT shown
    saved_seconds = restore.START_SECONDS
    restore.START_SECONDS = 0
    try:
        vm = FakeVM()
        vm.state = "running 0 3"
        vm.keys = ""
        code, out, results = checked(vm, env=ENV_FILE, logs={})
    finally:
        restore.START_SECONDS = saved_seconds
    assert code == 1 and "FAIL started: healthz None" in out, out
    for line in ("PASS the local administrator restored", "PASS the data root /var/lib/gitea writable",
                 "PASS database and repositories on disk agree", "FAIL SSH host keys in the restored data: 0",
                 "RECOVERY SSH host keys: NOT shown (Forgejo did not start)"):
        assert line in out, (line, out)
    assert all(state.startswith(("NOT shown", "restored in PostgreSQL")) for state in results["recovery"].values()), results
    assert not any(c[3:7] == ["forgejo", "admin", "user", "create"] for c in vm.commands), "no account in a Forgejo that does not answer"


def test_storage_file():
    """The sources, the snapshot names and the dump's time are the storage file's: the dump (00:15) precedes the
    replicas' daily snapshots (00:30) of its night, and its own snapshot (00:45) follows it."""
    storage = yaml.safe_load((ROOT / "services/truenas/storage.yaml").read_text())
    targets = {r["name"]: r["target"] for r in storage["replications"]}
    assert restore.SOURCES["data"] == targets["forgejo-data-to-backup-pool"]
    assert restore.SOURCES["repos"] == targets["forgejo-repos-to-backup-pool"]
    sources = {r["name"]: r["source"] for r in storage["replications"]}
    assert "/mnt/" + sources["forgejo-data-to-backup-pool"] == restore.LIVE["data"]
    assert "/mnt/" + sources["forgejo-repos-to-backup-pool"] == restore.LIVE["repos"]
    (dump,) = storage["dumps"]
    assert restore.SOURCES["dump"] == dump["target"] and dump["schedule"] == {"minute": "15", "hour": "0"}
    tasks = {(t["dataset"], t["naming_schema"]): t["schedule"] for t in storage["snapshot_tasks"]}
    for source in (sources["forgejo-data-to-backup-pool"], sources["forgejo-repos-to-backup-pool"]):
        assert tasks[(source, "forgejo-daily-%Y-%m-%d_%H-%M")] == {"minute": "30", "hour": "0"}
    assert tasks[(dump["target"], "forgejo-dump-daily-%Y-%m-%d_%H-%M")] == {"minute": "45", "hour": "0"}
    assert restore.SCHEMAS == {"data": "forgejo-daily-{}_00-30", "repos": "forgejo-daily-{}_00-30", "dump": "forgejo-dump-daily-{}_00-45"}


def test_guard():
    for name in ("fast-pool/apps/forgejo/data", "tank/forgejo_repos", restore.SOURCES["data"], restore.SOURCES["dump"],
                 "backup-pool/backups/forgejo", "backup-pool/media", "backup-pool/forgejo-restore/other", "backup-pool/garage-restore"):
        refused(restore.guard, [name], expected="")
    restore.guard([restore.PARENT, *restore.CLONES.values()])


def test_prepare_and_cleanup():
    nas = FakeTrueNAS()
    waited = []
    result, out = quiet(restore.prepare, nas, "192.168.0.243", None, lambda s, job, what, minutes: waited.append((job, minutes)))
    assert result["night"] == "2026-12-21" and result["snapshots"] == {
        "data": "forgejo-daily-2026-12-21_00-30", "repos": "forgejo-daily-2026-12-21_00-30", "dump": "forgejo-dump-daily-2026-12-21_00-45"}
    assert waited == [(42, 5)], "the owner's job is waited for"
    assert result["images"] == {"forgejo": "codeberg.org/forgejo/forgejo:11.0.1-rootless", "postgres": "postgres:17.2"}
    assert result["mounts"] == [{"clone": "data", "subpath": "config", "destination": "/etc/gitea"},
                                {"clone": "data", "subpath": "", "destination": "/var/lib/gitea"},
                                {"clone": "repos", "subpath": "", "destination": "/var/lib/gitea/git"}], "PostgreSQL's files and the host's are not mapped"
    assert [(s["path"], s["hosts"], s["ro"], s["comment"]) for s in nas.shares] == [
        ("/mnt/backup-pool/forgejo-restore/data", ["192.168.0.243"], False, restore.MARKER),
        ("/mnt/backup-pool/forgejo-restore/repos", ["192.168.0.243"], False, restore.MARKER),
        ("/mnt/backup-pool/forgejo-restore/dump", ["192.168.0.243"], True, restore.MARKER)]
    methods = [c[0] for c in nas.calls]
    assert methods.index("filesystem.setperm") > max(i for i, m in enumerate(methods) if m == "pool.snapshot.clone")
    assert methods.index("filesystem.setperm") < methods.index("sharing.nfs.create"), "the owner set before the dump is exported"
    assert not [m for m in methods if m.endswith(".delete") or "update" in m], "prepare deletes and changes nothing"
    # A second run before the cleanup: refused, nothing created.
    mark = len(nas.calls)
    refused(restore.prepare, nas, "192.168.0.243", expected="left from an earlier run")
    assert not [c for c in nas.calls[mark:] if c[0].endswith((".create", ".clone"))]
    # Only a disposable address; only a night all three hold; the night asked for.
    for address in ("192.168.0.13", "192.168.0.240", "192.168.0.0/24", "192.168.0.2411"):
        refused(restore.prepare, FakeTrueNAS(), address, expected="disposable VM")
    partial = FakeTrueNAS()
    partial.snapshots["dump"].discard("forgejo-dump-daily-2026-12-21_00-45")
    assert quiet(restore.pick, partial)[0][1] == "2026-12-20", "the newest night with all three"
    assert quiet(restore.pick, FakeTrueNAS(), "2026-12-20")[0][1] == "2026-12-20"
    refused(restore.pick, FakeTrueNAS(), "2026-12-19", expected="not a night all three copies hold")
    refused(restore.pick, FakeTrueNAS(), "2026-12-2", expected="not a night")
    refused(restore.pick, FakeTrueNAS(nights=()), expected="no night with all three copies")
    # The app as the exercise needs it, or refused before anything is created.
    no_postgres = json.loads(json.dumps(APP))
    no_postgres["active_workloads"]["container_details"].pop()
    unmapped = json.loads(json.dumps(APP))
    unmapped["active_workloads"]["volumes"] = [v for v in unmapped["active_workloads"]["volumes"] if "forgejo_repos" not in v["source"]]
    odd = json.loads(json.dumps(APP))
    odd["active_workloads"]["volumes"][0]["destination"] = "/var/lib/../etc"
    over = json.loads(json.dumps(APP))
    over["active_workloads"]["volumes"][1]["destination"] = "/etc"
    untagged = json.loads(json.dumps(APP))
    untagged["active_workloads"]["container_details"][1]["image"] = "postgres; true"
    ix_volume = json.loads(json.dumps(APP))
    ix_volume["active_workloads"]["volumes"].append({"source": "/mnt/.ix-apps/app_mounts/forgejo/custom", "destination": "/var/lib/gitea/custom"})
    for apps, expected in (([], "no TrueNAS app forgejo"), ([no_postgres], "forgejo and postgres expected"),
                           ([unmapped], "the exercise maps both"), ([odd], "not a plain absolute path"),
                           ([over], "over a system directory"), ([untagged], "not a name with a tag"),
                           ([ix_volume], "a host path the copies do not hold")):
        bare = FakeTrueNAS(apps=apps)
        refused(restore.prepare, bare, "192.168.0.241", expected=expected)
        assert not [c for c in bare.calls if c[0].endswith((".create", ".clone", ".setperm"))], expected

    # The dump in the night's copy written outside 00:15-00:45 of that night (it ran too long, or failed and an older
    # night's file stayed): refused before any export, the clones left for the cleanup.
    for written, day in (((0, 50), 0), ((0, 20), -1), ((0, 10), 0), ((23, 59), -1)):
        stale = FakeTrueNAS(dump_written=written, dump_day=day)
        refused(restore.prepare, stale, "192.168.0.242", expected="not between 00:15 and 00:45 that night")
        assert not stale.shares and not [c for c in stale.calls if c[0] == "filesystem.setperm"], (written, day)
        assert quiet(restore.cleanup, stale)[0] == 0 and not stale.datasets
    assert quiet(restore.prepare, FakeTrueNAS(dump_written=(0, 44)), "192.168.0.242")[0]["night"] == "2026-12-21"
    # No dump in the night's copy, or a time zone TrueNAS does not name (#791): refused, not a traceback; the cleanup
    # still removes the clones.
    for nas, expected in ((FakeTrueNAS(dump=False), "copy holds no forgejo.dump ("),
                          (FakeTrueNAS(timezone=""), "TrueNAS names no usable time zone (''"),
                          (FakeTrueNAS(timezone=None), "TrueNAS names no usable time zone (''"),
                          (FakeTrueNAS(timezone="Nowhere/City"), "TrueNAS names no usable time zone ('Nowhere/City'")):
        refused(restore.prepare, nas, "192.168.0.242", expected=expected)
        assert not nas.shares and not [c for c in nas.calls if c[0] == "filesystem.setperm"], expected
        assert quiet(restore.cleanup, nas)[0] == 0 and not nas.datasets, expected
    nas = FakeTrueNAS(dump=False)
    refused(restore.prepare, nas, "192.168.0.242", expected="[ENOENT]")
    refused(restore.prepare, FakeTrueNAS(dump=False), "192.168.0.242", expected="pick another night with FORGEJO_RESTORE_DATE")

    # cleanup: the shares, the clones, the parent; the origin snapshots stay untouched.
    code, out = quiet(restore.cleanup, nas)
    assert code == 0 and not nas.shares and not nas.datasets, out
    assert [c[1][0] for c in nas.calls if c[0] == "pool.dataset.delete"] == [*restore.CLONES.values(), restore.PARENT]
    assert "the snapshot itself stays" in out and quiet(restore.cleanup, nas)[0] == 0
    # Something that is not the exercise's: left alone, and the parent kept.
    nas = FakeTrueNAS()
    quiet(restore.prepare, nas, "192.168.0.241")
    nas.datasets[restore.CLONES["repos"]]["origin"] = {"value": "TANK/FORGEJO_REPOS@X", "rawvalue": "tank/forgejo_repos@x", "parsed": "tank/forgejo_repos@x"}
    nas.datasets[f"{restore.PARENT}/someone"] = {"id": f"{restore.PARENT}/someone"}
    nas.shares.append({"id": 99, "path": f"/mnt/{restore.PARENT}/someone", "comment": "not ours"})
    code, out = quiet(restore.cleanup, nas)
    assert code == 1 and restore.CLONES["repos"] in nas.datasets and restore.PARENT in nas.datasets, out
    assert f"{restore.PARENT}/someone" in nas.datasets and [s["id"] for s in nas.shares] == [99], out
    assert restore.CLONES["data"] not in nas.datasets and restore.CLONES["dump"] not in nas.datasets, "the exercise's own still go"
    nas = FakeTrueNAS()
    nas.datasets[restore.PARENT] = {"id": restore.PARENT, "user_properties": {"comments": {"value": "someone else's"}}}
    code, out = quiet(restore.cleanup, nas)
    assert code == 1 and restore.PARENT in nas.datasets and "kept (not the exercise)" in out, out
    refused(restore.preflight, nas, expected="left from an earlier run")
    assert quiet(restore.preflight, FakeTrueNAS())[0] is None


def test_temporary_space():
    """#819, the first run: the app's temporary Docker volume, mounted by the Forgejo container only under /tmp/, is not
    restored and is given to the throwaway Forgejo empty; every other unmapped mount under /mnt stays refused."""
    result = quiet(restore.prepare, FakeTrueNAS(apps=[live_app()]), "192.168.0.242")[0]
    assert result["mounts"] == [{"clone": "data", "subpath": "", "destination": "/var/lib/gitea"},
                                {"clone": "repos", "subpath": "", "destination": "/var/lib/gitea/git/repositories"}], result["mounts"]
    assert result["temporary"] == ["/tmp/forgejo", "/tmp/gitea"], result["temporary"]
    assert quiet(restore.prepare, FakeTrueNAS(), "192.168.0.242")[0]["temporary"] == [], "no mount list: no exception"
    without_list = live_app()
    for container in without_list["active_workloads"]["container_details"]:
        del container["volume_mounts"]
    as_bind = live_app()
    for entry in as_bind["active_workloads"]["volumes"]:
        if entry["source"] == TMP_VOLUME:
            entry["type"] = "bind"
    bind_in_forgejo = live_app(forgejo=[mount(TMP_VOLUME, "/tmp/other")])
    next(v for v in bind_in_forgejo["active_workloads"]["volumes"] if v["destination"] == "/tmp/other")["type"] = "volume"
    for app, why in ((live_app(forgejo=[mount("/mnt/.ix-apps/docker/volumes/ix-forgejo_custom/_data", "/var/lib/gitea/custom", "volume")]),
                      "a volume holding configuration"),
                     (live_app(forgejo=[mount(TMP_VOLUME, "/var/lib/gitea/custom", "volume")]), "the temporary volume also outside /tmp/"),
                     (live_app(forgejo=[mount("/mnt/fast-pool/apps/forgejo/tmp", "/tmp/x")]), "a bind under /tmp from an unmapped path"),
                     (live_app(forgejo=[mount("/mnt/.ix-apps/docker/volumes/ix-forgejo_x/_data", "/tmp/../etc/x", "volume")]),
                      "a volume at a path that leaves /tmp/"),
                     (live_app(forgejo=[mount("/mnt/.ix-apps/docker/volumes/ix-forgejo_x/_data", "/tmp", "volume")]), "/tmp itself"),
                     (live_app(postgres=[mount(TMP_VOLUME, "/tmp/pg", "volume")]), "PostgreSQL mounts it too"),
                     (live_app(volumes=[*live_app()["active_workloads"]["volumes"], mount(TMP_VOLUME, "/srv/elsewhere", "volume")]),
                      "an entry of the app's list no container owns"),
                     (as_bind, "the app's list calls it a bind"),
                     (bind_in_forgejo, "the Forgejo container also binds it, at /tmp/ too"),
                     (without_list, "no container lists its mounts")):
        nas = FakeTrueNAS(apps=[app])
        refused(restore.prepare, nas, "192.168.0.242", expected="a host path the copies do not hold")
        assert not [c for c in nas.calls if c[0].endswith((".create", ".clone", ".setperm"))], why


def test_clone_acl():
    """#819, run 3: a clone inherits from the exercise's parent (POSIX), not its origin's received properties, so the
    copy's NFSv4 ACL was not evaluated and uid 568 could not enter the repositories' clone. Each clone now takes its
    origin's acltype and aclmode, read at prepare time; an unknown or unreadable value is refused before anything is
    created."""
    nas = FakeTrueNAS(apps=[live_app()])
    inventory, out = quiet(restore.prepare, nas, "192.168.0.242")
    clones = {c[1][0]["dataset_dst"]: c[1][0]["dataset_properties"] for c in nas.calls if c[0] == "pool.snapshot.clone"}
    # #819 run 9: the data replica inherits POSIX, the live dataset is NFSv4: the data clone is given the live
    # dataset's, as a restore must do by hand; the repositories' and the dump's clones keep their origin's.
    assert clones == {restore.CLONES["data"]: {"readonly": "off", "acltype": "nfsv4", "aclmode": "passthrough"},
                      restore.CLONES["repos"]: {"readonly": "off", "acltype": "nfsv4", "aclmode": "passthrough"},
                      restore.CLONES["dump"]: {"readonly": "off", "acltype": "posix", "aclmode": "discard"}}, clones
    assert f"{restore.CLONES['repos']}: cloned from" in out and "(acltype nfsv4, aclmode passthrough, as its origin)" in out
    assert f"{restore.CLONES['data']}: cloned from" in out and "(acltype nfsv4, aclmode passthrough, as the live dataset, set by hand)" in out
    assert ("NOTE data: the replica carries acltype posix, aclmode discard; the live dataset nfsv4, passthrough: the clone is "
            "given the live dataset's, as a real restore must set them by hand (the replica does not carry the ACL type)") in out, out
    assert inventory["data_acl"] == {"replica": {"acltype": "posix", "aclmode": "discard"}, "live": {"acltype": "nfsv4", "aclmode": "passthrough"},
                                     "clone": {"acltype": "nfsv4", "aclmode": "passthrough"}, "set_by_hand": True}
    # The live dataset is only read: its ACL properties, no other call names it.
    live = [c for c in nas.calls if restore.LIVE_DATA_DATASET in repr(c)]
    assert len(live) == 1 and live[0][0] == "pool.dataset.query", live
    # A replica that carries the live dataset's values: taken as they are, nothing set by hand, the NOTE says so.
    other = FakeTrueNAS(acls={"data": ("NFSV4", "RESTRICTED", "RECEIVED")}, live_acl=("NFSV4", "RESTRICTED", "LOCAL"))
    inventory, out = quiet(restore.prepare, other, "192.168.0.242")
    assert next(c[1][0]["dataset_properties"] for c in other.calls if c[0] == "pool.snapshot.clone"
                and c[1][0]["dataset_dst"] == restore.CLONES["data"]) == {"readonly": "off", "acltype": "nfsv4", "aclmode": "restricted"}
    assert "NOTE data: the replica carries acltype nfsv4, aclmode restricted; the live dataset nfsv4, restricted: the same, the " \
        "clone takes them" in out and inventory["data_acl"]["set_by_hand"] is False and "as its origin)" in out
    # Only the mode differs: still the live dataset's, by hand.
    mode = FakeTrueNAS(acls={"data": ("NFSV4", "DISCARD", "INHERITED")})
    inventory, out = quiet(restore.prepare, mode, "192.168.0.242")
    assert inventory["data_acl"]["clone"] == {"acltype": "nfsv4", "aclmode": "passthrough"} and inventory["data_acl"]["set_by_hand"] is True
    assert "the clone is given the live dataset's, as a real restore must set them by hand" in out, out
    for acls, live, expected in (({"repos": ("SMB", "PASSTHROUGH", "LOCAL")}, LIVE_DATA_ACL, "acltype 'smb' is none of nfsv4, posix, off"),
                                 ({"repos": ("NFSV4", "INHERIT", "LOCAL")}, LIVE_DATA_ACL, "aclmode 'inherit' is none of discard, groupmask"),
                                 ({"data": ("-", "DISCARD", "NONE")}, LIVE_DATA_ACL, "acltype 'unreadable'"),
                                 ({"dump": None}, LIVE_DATA_ACL, "not found, its ACL type cannot be read"),
                                 ({}, None, f"{restore.LIVE_DATA_DATASET}: not found, its ACL type cannot be read"),
                                 ({}, ("SMB", "PASSTHROUGH", "LOCAL"), f"{restore.LIVE_DATA_DATASET}: acltype 'smb'")):
        bad = FakeTrueNAS(acls=acls, live_acl=live)
        refused(restore.prepare, bad, "192.168.0.242", expected=expected)
        assert not [c for c in bad.calls if c[0].endswith((".create", ".clone", ".setperm"))], acls


def test_text():
    """#765: the case as written, whatever `value` says; a clone of anything else is still refused (above)."""
    real = "backup-pool/backups/forgejo/tank-forgejo_repos@forgejo-daily-2026-12-21_00-30"
    assert restore.text({"value": real.upper(), "rawvalue": real, "parsed": real}) == real
    assert restore.text({"value": real.upper(), "parsed": real}) == real
    assert restore.text({"value": real}) == real and restore.text(real) == real
    assert restore.text({"value": "-", "rawvalue": "-"}) == "" and restore.text(None) == "" and restore.text({}) == ""


def test_compare():
    results = {"repositories": [{"id": 1, "head": "a" * 40, "count": 10}, {"id": 2, "head": "b" * 40, "count": 5},
                                {"id": 3, "head": None, "count": None}, {"id": 4, "head": "c" * 40, "count": 2}]}

    def live(counts, gone=()):
        def get(path, query=None):
            if path.startswith("/repositories/"):
                rid = int(path.rsplit("/", 1)[1])
                return (404, None, {}) if rid in gone else (200, {"owner": {"login": f"o{rid}"}, "name": f"r {rid}"}, {})
            match = re.fullmatch(r"/repos/o(\d+)/r%20\d+/(git/commits/[0-9a-f]{40}|commits)", path)
            assert match, path
            if match.group(2) == "commits":
                assert query["sha"] and query["limit"] == 1
                return 200, [{}], {"x-total-count": str(counts[int(match.group(1))])}
            return 200, {}, {}
        return get
    code, out = quiet(restore.compare, results, live({1: 10, 2: 5, 4: 2}))
    assert code == 0 and "PASS live comparison: 3 restored heads present live, 3 with the same commit count" in out, out
    code, out = quiet(restore.compare, results, live({1: 10, 2: 6, 4: 2}))
    assert code == 1 and "FAIL" in out and "#2 (restored 5, live 6)" in out, out
    code, out = quiet(restore.compare, results, live({1: 10, 2: 5}, gone={4}))
    assert code == 0 and "NOTE live comparison: 1 restored heads not live" in out and "#4 (repository HTTP 404)" in out, out
    code, out = quiet(restore.compare, results, live({}, gone={1, 2, 4}))
    assert code == 1, "nothing compared is no pass"
    assert "o1" not in out and "r 1" not in out, "repositories by id only"


# What prepare writes for the playbook and the check (the mounts as prepare maps APP's).
# Forgejo's doctor as it reports (services/doctor RunChecks, v17.0.1): a title line, its steps, OK/ERROR/FAIL, the end.
DOCTOR_OK = ("\n[1] Check paths and basic configuration\n - [I] Configuration File Path:    \"/var/lib/gitea/custom/conf/app.ini\"\nOK\n"
             "\n[2] Check Database Version\nOK\n\n[3] Check if OpenSSH authorized_keys file is up-to-date\nOK\n\nAll done (checks: 3).\n")
# Night 2026-12-21 in UTC for the fixture: the dump started at 00:15, the snapshots at 00:30.
NIGHT_TIMES = {"dump_start": 1797812100, "dump_written": 1797812700, "snapshots": 1797813000}
INVENTORY = {"night": "2026-12-21", "times": NIGHT_TIMES, "images": {"forgejo": "codeberg.org/forgejo/forgejo:11.0.1-rootless"},
             "mounts": [{"clone": "data", "subpath": "config", "destination": "/etc/gitea"},
                        {"clone": "data", "subpath": "", "destination": "/var/lib/gitea"},
                        {"clone": "repos", "subpath": "", "destination": "/var/lib/gitea/git"}]}


class FakeVM:
    """docker, psql and the restored Forgejo's HTTP answers as the check sees them on the VM."""

    def __init__(self):
        self.lfs = b"lfs object bytes"
        self.lfs_oid = hashlib.sha256(self.lfs).hexdigest()
        self.commands = []
        self.envs = []
        # Forgejo's output for --random-password (cmd/admin_user_create.go: "generated random password is '%s'")
        self.created = "generated random password is 'Gen3rated-Pw'\nNew user 'x' has been successfully created!\n"
        self.lfs_body = self.lfs
        self.doctor, self.doctor_out, self.doctor_err = 0, DOCTOR_OK, ""
        self.redirects = {"repo": [], "user": []}
        self.probe = 0   # the data root probe's exit code (#819 run 9)
        # The row without its directory as missing_rows reads it: status, empty, created and updated (run 9).
        self.missing_row = {"status": "0", "empty": "t", "created": NIGHT_TIMES["dump_start"] - 86400,
                            "updated": NIGHT_TIMES["dump_start"] - 3600}
        self.keys = "/var/lib/gitea/ssh/gitea.rsa\n/var/lib/gitea/ssh/gitea.ed25519\n/var/lib/gitea/custom/notes.rsa\n"
        # The repositories' clone as find lists it: both rows' repositories (lower-cased, under a repository root in the
        # mount) and the first one's wiki.
        self.repos = ("/var/lib/gitea/git/repositories/secret-owner/private-repo.git\n"
                      "/var/lib/gitea/git/repositories/secret-owner/private-repo.wiki.git\n"
                      "/var/lib/gitea/git/repositories/dev/empty-one.git\n")
        self.repos_code = 0
        # The container as docker inspect reports it, and its log (#819 run 6).
        self.state, self.stdout_log, self.stderr_log = "running 0 0", "", ""
        self.counts = [["42", "3", "2"]]
        # #989: the throwaway account's creation exit code; a PostgreSQL error on the administrator query; an LFS
        # download that fails at the socket. Each used to end the run.
        self.create_code, self.admin_error, self.lfs_error = 0, False, False
        self.keys_timeout = False   # the host key search exceeds its timeout (#989)

    def run(self, argv, input_=None, check=True, timeout=600, env=None):
        self.commands.append(argv)
        self.envs.append(env)
        out, code, err = "", 0, ""
        if argv[:2] == ["docker", "inspect"] and argv[3].startswith("{{.State"):
            out = self.state + "\n" if self.state else ""
            code = 0 if self.state else 1
        elif argv[:2] == ["docker", "inspect"]:
            out = "172.30.0.3\n" if not self.state.startswith(("exited", "dead")) else "\n"
        elif argv[:2] == ["docker", "logs"]:
            assert argv == ["docker", "logs", "--tail", "200", "forgejo-restore"], argv
            out, err = self.stdout_log, self.stderr_log
        elif argv[:4] == ["docker", "exec", "forgejo-restore", "forgejo"] and argv[4] == "doctor":
            assert argv == ["docker", "exec", "forgejo-restore", "forgejo", "doctor", "check"], argv
            code, out, err = self.doctor, self.doctor_out, self.doctor_err
        elif argv[:5] == ["docker", "exec", "forgejo-restore", "sh", "-c"]:
            assert argv[5] == 'p=$(mktemp -p "$1" .forgejo-restore-probe.XXXXXX) && rm -f -- "$p"' and argv[6:] == ["sh", "/var/lib/gitea"], argv
            code = self.probe
        elif argv[3:7] == ["forgejo", "admin", "user", "create"]:
            out, code = self.created, self.create_code
        elif argv[:2] == ["git", "-C"] and argv[3] == "rev-list":
            out = "7\n"
        elif argv[:4] == ["docker", "exec", "forgejo-restore", "find"] and "*.git" in argv:
            assert argv == restore.repository_search("forgejo-restore", INVENTORY), argv
            out, code = self.repos, self.repos_code
        elif argv[:4] == ["docker", "exec", "forgejo-restore", "find"]:
            assert argv == restore.host_key_search("forgejo-restore", INVENTORY), argv
            if self.keys_timeout:
                raise subprocess.TimeoutExpired(argv, timeout)
            out = self.keys
        result = type("R", (), {"returncode": code, "stdout": out, "stderr": err})()
        if check and code:
            raise RuntimeError(argv)
        return result

    def sql(self, container, query):
        assert container == "forgejo-restore-db"
        if "information_schema.tables" in query:
            if self.counts is None:
                raise RuntimeError("psql: exit 2")
            return self.counts
        if "is_admin" in query:
            if self.admin_error:
                raise RuntimeError("psql: exit 2")
            return [["1"]]
        if "WHERE r.id IN (12)" in query:   # missing_rows: the row without its directory (owner and name lower-cased)
            assert "r.is_fork" in query and "r.status" in query and "r.created_unix" in query
            row = self.missing_row
            return [["12", "5", "dev", "empty-one", row["empty"], "f", "f", "f", row["status"], str(row["created"]),
                     str(row["updated"]), "0"]]
        if "FROM repo_redirect WHERE redirect_repo_id = 12" in query:
            return [[n] for n in self.redirects["repo"]]
        if "FROM user_redirect WHERE redirect_user_id = 5" in query:
            return [[n] for n in self.redirects["user"]]
        if "FROM repository r" in query:
            return [["11", "secret-owner", "private-repo", "main", "f", "f", "2048", "d" * 40],
                    ["12", "dev", "empty-one", "main", "t", "f", "0", ""]]
        if "lfs_meta_object" in query:
            return [[self.lfs_oid, str(len(self.lfs)), "secret-owner", "private-repo"]]
        if "release_id" in query:
            return [["uuid-release-1", "5"]]
        if "issue_id" in query:
            return []
        raise AssertionError(query)

    def request(self, restored, path, query=None, accept="application/json", raw=False):
        if path == "/api/healthz":
            assert self.state.startswith("running"), "asked only while the container runs"
            return (200, {}, {}) if self.state == "running 0 0" else (None, None, {})
        if path == "/api/v1/version":
            return 200, {"version": "11.0.1"}, {}
        assert restored.user and restored.user.startswith("restore-check-") and restored.password, "authenticated from here on"
        if path == "/api/v1/user":
            return 200, {"login": restored.user}, {}
        if path == "/api/v1/repos/secret-owner/private-repo/commits":
            assert query["sha"] == "main"
            return 200, [{"sha": "e" * 40}], {"x-total-count": "7"}
        if path == "/api/v1/repos/dev/empty-one":
            return 200, {}, {}
        if path == f"/secret-owner/private-repo.git/info/lfs/objects/{self.lfs_oid}":
            if self.lfs_error:
                raise ConnectionResetError("reset by peer")
            return 200, self.lfs_body, {}
        if path == "/attachments/uuid-release-1":
            return 200, b"12345", {}
        raise AssertionError(path)


def checked(vm, env=None, logs=None, inventory=None):
    """The check against the fake VM. `env`: the environment file's text (None: no file given); `logs`: a dict that
    receives the kept start log's text and mode, if one was written, and under "doctor" and "rows" the kept doctor's
    output and rows (#819 run 8). `inventory`: another inventory than INVENTORY (run 9: the data clone's ACL)."""
    saved = (restore.run, restore.sql, restore.Restored.request)
    restore.run, restore.sql = vm.run, vm.sql
    restore.Restored.request = lambda self, *a, **k: vm.request(self, *a, **k)
    inventory = inventory or INVENTORY
    try:
        with tempfile.TemporaryDirectory() as work:
            env_file = None
            if env is not None:
                env_file = f"{work}/forgejo.env"
                Path(env_file).write_text(env)
            code, out = quiet(restore.check, inventory, f"{work}/results.json", env_file=env_file)
            kept = Path(work) / "forgejo-start.log"
            if logs is not None and kept.exists():
                logs.update(text=kept.read_text(), mode=kept.stat().st_mode & 0o777)
            for key, name in (("doctor", "forgejo-doctor.log"), ("rows", "forgejo-rows.json")):
                if logs is not None and (Path(work) / name).exists():
                    logs[key] = {"text": (Path(work) / name).read_text(), "mode": (Path(work) / name).stat().st_mode & 0o777}
            return code, out, json.loads(Path(f"{work}/results.json").read_text())
    finally:
        restore.run, restore.sql, restore.Restored.request = saved


def test_check():
    vm = FakeVM()
    code, out, results = checked(vm)
    assert code == 0, out
    for line in ("PASS started: healthz 200 (night 2026-12-21)",
                 "PASS forgejo doctor check (the default checks) on the restored database and data: 3 checks OK",
                 "PASS the local administrator restored", "PASS a local account signs in",
                 "PASS every repository of the database answered: 2 rows, 1 with commits read from Git (head and count), 1 empty "
                 "answered from the database alone",
                 "PASS 1 repositories cloned over HTTP, git fsck clean, commit counts equal",
                 "PASS LFS: 1 objects downloaded, sha256 and size equal", "PASS release assets: 1 downloaded, sizes equal",
                 "PASS issue attachments: none in the database", "PASS SSH host keys in the restored data: 2",
                 "NOTE 1 branch table entries behind Git", "RECOVERY repositories (Git): restored", "RECOVERY database (dump): restored",
                 "RECOVERY LFS objects: restored", "RECOVERY SSH host keys: restored",
                 "PASS database and repositories on disk agree: 2 rows, 2 repositories and 1 wikis on disk",
                 "RECOVERY database and files of the night (repositories both ways; LFS objects and attachments: the sampled ones): restored"):
        assert line in out, (line, out)
    assert results == {"repositories": [{"id": 11, "head": "e" * 40, "count": 7}, {"id": 12, "head": None, "count": None}],
                       "recovery": {kind: "restored" for kind in results["recovery"]}} and len(results["recovery"]) == 9, results
    with tempfile.TemporaryDirectory() as work:
        assert quiet(restore.results_ok, write_json(results, work))[1].strip() == \
            "forgejo-restore: step 2's results: 2 repositories, 9 RECOVERY lines restored"
    for secret in ("secret-owner", "private-repo", "empty-one"):
        assert secret not in out and secret not in json.dumps(results), f"{secret} disclosed"
    create = next(c for c in vm.commands if c[3:6] == ["forgejo", "admin", "user"])
    assert "--admin" in create and create[create.index("--email") + 1].endswith("@restore.invalid"), "a throwaway account"
    # #823: no credential on a command line. Forgejo generates the password and prints it; the script reads it back
    # (the account signs in with it) and prints it nowhere; the clone's Basic header goes through git's environment.
    assert "--random-password" in create and "--password" not in create, create
    assert create[create.index("--random-password-length") + 1] == "32", "above Forgejo's default 12 (#823 review)"
    assert "Gen3rated-Pw" not in json.dumps(results), "the generated password is not in the results file"
    basic = "Authorization: Basic " + base64.b64encode(f"{create[create.index('--username') + 1]}:Gen3rated-Pw".encode()).decode()
    assert not any("Gen3rated-Pw" in a or basic.split()[-1] in a for c in vm.commands for a in c), "a credential in an argv"
    assert "Gen3rated-Pw" not in out and basic.split()[-1] not in out
    index = next(i for i, c in enumerate(vm.commands) if "clone" in c)
    clone = vm.commands[index]
    assert clone[:2] == ["git", "clone"] and "-c" not in clone and "@" not in clone[-2].split("//", 1)[1].split("/")[0], \
        "the password is a header, not in the URL"
    # #819, the dump against the repositories' copy: a row whose repository is missing (by id), a repository without a
    # row (counted, never named), an orphan wiki, a listing that fails; each FAIL, exit 1, the RECOVERY line FAILED.
    for repos, code, expected in (
            ("/var/lib/gitea/git/repositories/secret-owner/private-repo.git\n", 0,
             "FAIL database and repositories on disk agree: 2 rows, 1 repositories and 0 wikis on disk; rows without their repository: #12"),
            (vm.repos + "/var/lib/gitea/git/repositories/someone/other-secret.git\n", 0,
             "on disk without a row (created after the dump at 00:15?)"),
            (vm.repos + "/var/lib/gitea/git/repositories/someone/lost.wiki.git\n", 0, "1 repositories on disk without a row"),
            # review M3: Forgejo opens only the lower-cased name: a directory under another case is not the row's
            (vm.repos.replace("dev/empty-one.git", "Dev/Empty-One.git"), 0,
             "rows without their repository: #12; 1 repositories on disk without a row"),
            ("", 1, "FAIL database and repositories on disk: the repositories' clone could not be listed (exit 1)")):
        broken = FakeVM()
        broken.repos, broken.repos_code = repos, code
        got, out, _ = checked(broken)
        assert expected in out, (expected, out)
        if expected.startswith("PASS"):
            assert got == 0, out
            continue
        assert got == 1 and "RECOVERY database and files of the night (repositories both ways; LFS objects and attachments: the sampled ones): FAILED" in out, out
        assert "other-secret" not in out and "someone" not in out and "lost" not in out, "a directory without a row is counted, not named"
        assert "RECOVERY repositories (Git): restored" in out, "the consistency has its own line"
    argv = restore.repository_search("forgejo-restore", INVENTORY)
    assert argv == ["docker", "exec", "forgejo-restore", "find", "/var/lib/gitea/git", "-mindepth", "2", "-maxdepth", "4",
                    "-type", "d", "-name", "*.git", "-prune", "-print"], "<root>/<owner>/<name>.git, the root the mount or in it; read only"
    refused(restore.repository_search, "x", {"mounts": INVENTORY["mounts"][:2]}, expected="no mount of the repositories' clone")
    assert vm.envs[index] == {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader", "GIT_CONFIG_VALUE_0": basic}, vm.envs[index]
    # the real run(): `env` is added to this process's environment, PATH kept (#823 review)
    real = restore.run([sys.executable, "-c", "import os; print(bool(os.environ.get('PATH')), os.environ['RESTORE_TEST'])"],
                       env={"RESTORE_TEST": "added"})
    assert real.stdout.split() == ["True", "added"], real.stdout
    # Forgejo's output without the line: FAIL, exit 1, nothing signed in with a guessed password
    vm = FakeVM()
    vm.created = "New user 'x' has been successfully created!\n"
    code, out, _ = checked(vm)
    assert code == 1 and "FAIL the throwaway account created, but its generated password was not found" in out, out
    assert not any("clone" in c for c in vm.commands), vm.commands
    # A corrupted LFS object and a failing doctor: FAIL lines, exit 1, the RECOVERY line says so.
    vm = FakeVM()
    vm.lfs_body = b"tampered"
    vm.doctor, vm.doctor_out = 1, "\n[1] Check paths and basic configuration\n - [E] Log Root Path missing\nFAIL\n"
    code, out, _ = checked(vm)
    assert code == 1 and "FAIL LFS" in out and "FAIL forgejo doctor" in out and "RECOVERY LFS objects: FAILED" in out, out
    assert "RECOVERY database (dump): FAILED" in out
    # No host key in the restored data: FAIL, whatever the image ships elsewhere (the search never leaves the mounts).
    vm = FakeVM()
    vm.keys = ""
    code, out, _ = checked(vm)
    assert code == 1 and "FAIL SSH host keys in the restored data: 0" in out and "RECOVERY SSH host keys: FAILED" in out, out
    # The search: the data clone's mounts (NFS, so no -xdev), the repositories pruned, never / or the image's paths.
    # /etc/gitea is the data clone's config, already under /var/lib/gitea: searched once, each key counted once (#791).
    argv = restore.host_key_search("forgejo-restore", INVENTORY)
    assert "-xdev" not in argv and argv[:5] == ["docker", "exec", "forgejo-restore", "find", "/var/lib/gitea"], argv
    assert "/etc/gitea" not in argv, argv
    assert argv[5:10] == ["(", "-path", "/var/lib/gitea/git", ")", "-prune"] and "/" not in argv, argv
    assert restore.host_key_search("x", {"mounts": INVENTORY["mounts"][:2]})[4:6] == ["/var/lib/gitea", "-type"], "no repositories: no prune"
    # Without the root, the config mount is searched; two parts that do not overlap are both searched; the same part at
    # two destinations, once.
    config_only = {"mounts": [INVENTORY["mounts"][0], INVENTORY["mounts"][2]]}
    assert restore.host_key_search("x", config_only)[4] == "/etc/gitea"
    apart = {"mounts": [{"clone": "data", "subpath": "config", "destination": "/etc/gitea"},
                        {"clone": "data", "subpath": "custom", "destination": "/srv/custom"},
                        {"clone": "data", "subpath": "config/ssh", "destination": "/etc/gitea-ssh"}]}
    assert restore.host_key_search("x", apart)[4:7] == ["/etc/gitea", "/srv/custom", "-type"]
    twice = {"mounts": [{"clone": "data", "subpath": "", "destination": "/data"},
                        {"clone": "data", "subpath": "", "destination": "/var/lib/gitea"}]}
    assert restore.host_key_search("x", twice)[4:6] == ["/data", "-type"]
    # A prefix of a name is not a parent: "conf" does not hold "config".
    assert restore.host_key_search("x", {"mounts": [{"clone": "data", "subpath": "conf", "destination": "/a"},
                                                     {"clone": "data", "subpath": "config", "destination": "/b"}]})[4:6] == ["/a", "/b"]
    refused(restore.host_key_search, "x", {"mounts": INVENTORY["mounts"][2:]}, expected="no mount of the data clone")


def test_doctor_and_rows():
    """#819 run 8: the doctor's outcome read from its report (an ERROR exits 0), the titles of the checks that did not
    pass named, their own lines kept redacted and bounded beside the results, never printed; the repositories line no
    longer claims Git for an empty row; a row without its directory described locally (owner and name never printed)."""
    errored = DOCTOR_OK.replace("[3] Check if OpenSSH authorized_keys file is up-to-date\nOK",
                                "[3] Check if OpenSSH authorized_keys file is up-to-date\n - [E] key file at /var/lib/gitea/git/.ssh "
                                f"differs; database password {ENV_PASSWORD}\nERROR")
    vm = FakeVM()
    vm.doctor_out = errored.replace("[3] Check if OpenSSH", "\x1b[1m[3] Check if OpenSSH").replace("up-to-date\n", "up-to-date\x1b[0m\n")
    vm.doctor_err = "a warning on standard error\n"
    logs = {}
    code, out, _ = checked(vm, env=ENV_FILE, logs=logs)
    assert code == 1 and "FAIL forgejo doctor check (the default checks) on the restored database and data: Check if OpenSSH " \
        "authorized_keys file is up-to-date: ERROR\n" in out, out
    assert "RECOVERY database (dump): FAILED" in out and "differs" not in out and ENV_PASSWORD not in out, out
    kept = logs["doctor"]
    assert kept["mode"] == 0o600 and "NOTE the doctor's output: " in out and "redacted, kept in forgejo-doctor.log" in out, out
    assert "key file at /var/lib/gitea/git/.ssh differs" in kept["text"] and ENV_PASSWORD not in kept["text"], kept
    assert "Check Database Version" not in kept["text"] and "a warning on standard error" in kept["text"], "only what did not pass"
    # An aborting check: FAIL, the rest skipped, the exit code.
    vm = FakeVM()
    vm.doctor, vm.doctor_out = 1, "\n[1] Check paths and basic configuration\n - [E] Log Root Path \"/var/lib/gitea/log\" missing\nFAIL\n"
    code, out, _ = checked(vm, env=ENV_FILE)
    assert "FAIL forgejo doctor check (the default checks) on the restored database and data: Check paths and basic " \
        "configuration: FAIL; stopped before the end (exit 1)" in out, out
    # A report that ends early with exit 0, one without any check, and no environment file to redact with.
    for report_text, expected in ((DOCTOR_OK.split("\nAll done")[0], ": stopped before the end"),
                                  ("", ": no check reported; stopped before the end"),
                                  ("\nAll done (checks: 0).\n", ": no check reported\n")):
        vm = FakeVM()
        vm.doctor_out = report_text
        logs = {}
        code, out, _ = checked(vm, logs=logs)
        assert code == 1 and f"on the restored database and data{expected}" in out, out
        assert "the doctor's output is not kept" in out and "doctor" not in logs
    assert restore.doctor_outcome(errored)[:2] == ([("Check paths and basic configuration", "OK"), ("Check Database Version", "OK"),
                                                     ("Check if OpenSSH authorized_keys file is up-to-date", "ERROR")], True)
    # A row without its directory: the consistency line names its id; a NOTE gives flags, status and times against the
    # night, and whether the directory is absent or elsewhere, never the owner or name; the details are kept locally.
    vm = FakeVM()
    vm.repos = "/var/lib/gitea/git/repositories/secret-owner/private-repo.git\n"
    logs = {}
    code, out, _ = checked(vm, logs=logs)
    assert code == 1 and "rows without their repository: #12" in out, out
    assert ("NOTE row #12: empty; status ready; created 2026-12-20 00:15:00 UTC, updated 2026-12-20 23:15:00 UTC (created before "
            "the dump; dump started 2026-12-21 00:15:00 UTC, snapshots 2026-12-21 00:30:00 UTC); directory absent") in out, out
    assert "empty-one" not in out and "dev/" not in out, "no repository or owner name printed"
    rows = json.loads(logs["rows"]["text"])
    assert logs["rows"]["mode"] == 0o600 and rows["rows"][0]["owner"] == "dev" and rows["rows"][0]["name"] == "empty-one"
    assert rows["rows"][0]["directory"].startswith("absent") and rows["times"]["dump_start"] == "2026-12-21 00:15:00 UTC"
    assert rows["rows"][0]["flags"] == ["empty"] and rows["rows"][0]["status"] == "ready"
    assert rows["rows"][0]["created"] == "2026-12-20 00:15:00 UTC" and rows["rows"][0]["updated"] == "2026-12-20 23:15:00 UTC"
    # Elsewhere: in another case (Forgejo cannot open it), or under a former owner name (user_redirect).
    vm = FakeVM()
    vm.repos = ("/var/lib/gitea/git/repositories/secret-owner/private-repo.git\n"
                "/var/lib/gitea/git/repositories/Dev/Empty-One.git\n")
    logs = {}
    code, out, _ = checked(vm, logs=logs)
    assert "directory elsewhere" in out and "1 repositories on disk without a row" in out, out
    assert json.loads(logs["rows"]["text"])["rows"][0]["directory"] == "elsewhere: Dev/Empty-One.git"
    vm.repos = ("/var/lib/gitea/git/repositories/secret-owner/private-repo.git\n"
                "/var/lib/gitea/git/repositories/Someone/Empty-One.git\n")   # the same name under another owner, another case
    logs = {}
    checked(vm, logs=logs)
    assert json.loads(logs["rows"]["text"])["rows"][0]["directory"] == "elsewhere: Someone/Empty-One.git"
    vm = FakeVM()
    vm.redirects = {"repo": ["old-name"], "user": ["olddev"]}
    vm.repos = ("/var/lib/gitea/git/repositories/secret-owner/private-repo.git\n"
                "/var/lib/gitea/git/repositories/olddev/old-name.git\n")
    logs = {}
    code, out, _ = checked(vm, logs=logs)
    assert "directory elsewhere, 1 former names, 1 former owner names" in out and "olddev" not in out, out
    kept = json.loads(logs["rows"]["text"])["rows"][0]
    assert kept["directory"] == "elsewhere: olddev/old-name.git" and kept["old_names"] == ["old-name"] and kept["old_owner_names"] == ["olddev"]
    # prepare records the night's times for it: the dump's start, its file's time, the snapshots (00:30, TrueNAS's zone).
    times = quiet(restore.prepare, FakeTrueNAS(), "192.168.0.241")[0]["times"]
    assert times["snapshots"] - times["dump_start"] == 900 and times["dump_start"] <= times["dump_written"] <= times["dump_start"] + 1800


BY_HAND = {**INVENTORY, "data_acl": {"replica": {"acltype": "posix", "aclmode": "discard"},
                                      "live": {"acltype": "nfsv4", "aclmode": "passthrough"},
                                      "clone": {"acltype": "nfsv4", "aclmode": "passthrough"}, "set_by_hand": True}}


def test_data_root_and_migration():
    """#819 run 9: the data root writable by the application's user, its RECOVERY line "restored" only when the
    replica carries the live ACL type itself; a migration the live instance never completed is a NOTE about the live
    instance, not a row the copy lost."""
    root = "the data root /var/lib/gitea writable by the application's user (an entry created and removed directly under it)"
    # The replica carries the type, the data root is writable: restored.
    code, out, results = checked(FakeVM())
    assert code == 0 and f"PASS {root}" in out and results["recovery"]["permissions of the data root"] == "restored", out
    # Given by hand, writable: the line says so and step 2 does not pass, whatever else passed.
    code, out, results = checked(FakeVM(), inventory=BY_HAND)
    state = "as live only after setting the ACL type by hand (the replica does not carry it)"
    assert code == 0 and f"RECOVERY permissions of the data root: {state}" in out, out
    with tempfile.TemporaryDirectory() as work:
        refused(restore.results_ok, write_json(results, work), expected="not restored: permissions of the data root")
    # Not writable even by hand: lost; not writable without anything set by hand: FAILED; both fail the check.
    for inventory, expected in ((BY_HAND, "lost: not writable even with the live dataset's ACL type (the copy's ACL entries "
                                          "are missing or not honoured)"), (INVENTORY, "FAILED")):
        vm = FakeVM()
        vm.probe = 1
        code, out, results = checked(vm, inventory=inventory)
        assert code == 1 and f"FAIL {root[:-1]}; exit 1)" in out and results["recovery"]["permissions of the data root"] == expected, out
    # No mount of the data clone's root: FAIL, nothing probed.
    vm, reported = FakeVM(), []
    saved, restore.run = restore.run, vm.run
    try:
        restore.data_root_probe("forgejo-restore", {"mounts": [m for m in INVENTORY["mounts"] if (m["clone"], m["subpath"]) != ("data", "")]},
                                lambda ok, text: reported.append((ok, text)))
    finally:
        restore.run = saved
    assert reported == [(False, "the data root writable by the application's user: no mount of the data clone's root")], reported
    assert not vm.commands, vm.commands
    # A Forgejo that did not start: NOT shown, by hand or not.
    vm = FakeVM()
    vm.state = "exited 1 0"
    _, out, results = checked(vm, env=ENV_FILE, inventory=BY_HAND)
    assert results["recovery"]["permissions of the data root"] == "NOT shown (Forgejo did not start)", out

    # Row #12 without its directory: "being migrated", empty, created and updated before the dump, absent: a NOTE about
    # the live instance; the consistency line passes and names it apart.
    vm = FakeVM()
    vm.repos = "/var/lib/gitea/git/repositories/secret-owner/private-repo.git\n"
    vm.missing_row["status"] = "1"
    logs = {}
    code, out, _ = checked(vm, logs=logs)
    assert code == 0 and ("PASS database and repositories on disk agree: 2 rows, 1 repositories and 0 wikis on disk; 1 unfinished "
                          "migrations of the live instance without a directory, not counted against the copy (#12)") in out, out
    assert "NOTE row #12: empty; status being migrated;" in out and "a migration that never completed on the live instance" in out
    assert json.loads(logs["rows"]["text"])["rows"][0]["unfinished_migration"] is True
    # Each condition alone keeps the row a FAIL: another status, not empty, created or updated at or after the dump's
    # start, a directory elsewhere, no night's times.
    start = NIGHT_TIMES["dump_start"]
    for change, inventory in (({"status": "0"}, None), ({"status": "2"}, None), ({"status": "3"}, None),
                              ({"status": "1", "empty": "f"}, None), ({"status": "1", "created": start}, None),
                              ({"status": "1", "updated": start}, None),
                              ({"status": "1"}, {k: v for k, v in INVENTORY.items() if k != "times"})):
        vm = FakeVM()
        vm.repos = "/var/lib/gitea/git/repositories/secret-owner/private-repo.git\n"
        vm.missing_row.update(change)
        code, out, _ = checked(vm, inventory=inventory)
        assert code == 1 and "FAIL database and repositories on disk agree" in out and "rows without their repository: #12" in out, (change, out)
        assert "unfinished migrations" not in out and "never completed" not in out, change
    vm = FakeVM()
    vm.repos = ("/var/lib/gitea/git/repositories/secret-owner/private-repo.git\n"
                "/var/lib/gitea/git/repositories/Dev/Empty-One.git\n")
    vm.missing_row["status"] = "1"
    code, out, _ = checked(vm)
    assert code == 1 and "rows without their repository: #12" in out and "never completed" not in out, out
    assert [restore.unfinished_migration("1", "t", start - 1, start - 1, "absent", NIGHT_TIMES),
            restore.unfinished_migration("1", "t", start - 1, start - 1, "elsewhere: x", NIGHT_TIMES),
            restore.unfinished_migration("1", "t", start - 1, start - 1, "absent", {})] == [True, False, False]


# The doctor's report with the authorized_keys check at ERROR, as run 10 saw it (services/doctor/authorizedkeys.go).
KEYS_MISSING = DOCTOR_OK.replace(
    "[3] Check if OpenSSH authorized_keys file is up-to-date\nOK",
    "[3] Check if OpenSSH authorized_keys file is up-to-date\n - [C] authorized_keys file is missing\n - [C] authorized_keys file "
    "\"/var/lib/gitea/git/.ssh/authorized_keys\" contains validity errors.\nERROR")
BUILT_IN = {"DISABLE_SSH": None, "START_SSH_SERVER": True, "SSH_CREATE_AUTHORIZED_KEYS_FILE": None}


def test_authorized_keys_not_applicable():
    """#819 run 10: the live instance runs Forgejo's built-in SSH server, which keeps no authorized_keys file; the
    throwaway disables SSH, so its doctor asks for that file. Not counted when, and only when, the restored app.ini
    (read before the start) runs the built-in server and the finding is the missing file; a NOTE says why."""
    def run_check(doctor_out, ssh, doctor=0):
        vm = FakeVM()
        vm.doctor_out, vm.doctor = doctor_out, doctor
        logs = {}
        saved = restore.restored_ssh
        restore.restored_ssh = lambda results_path: saved(results_path) if ssh == "file" else ssh
        try:
            return (*checked(vm, env=ENV_FILE, logs=logs), logs)
        finally:
            restore.restored_ssh = saved

    code, out, results, logs = run_check(KEYS_MISSING, BUILT_IN)
    assert code == 0 and ("PASS forgejo doctor check (the default checks) on the restored database and data: 2 checks OK, 1 not "
                          "applicable to the copy (Check if OpenSSH authorized_keys file is up-to-date)") in out, out
    assert ("NOTE forgejo doctor: Check if OpenSSH authorized_keys file is up-to-date: ERROR (authorized_keys file is missing), not "
            "counted against the copy: the restored app.ini starts Forgejo's built-in SSH server (START_SSH_SERVER true, "
            "DISABLE_SSH not set), which never writes that file") in out, out
    assert results["recovery"]["database (dump)"] == "restored" and "authorized_keys file is missing" in logs["doctor"]["text"]
    _, out, _, _ = run_check(KEYS_MISSING, {**BUILT_IN, "DISABLE_SSH": False})
    assert "(START_SSH_SERVER true, DISABLE_SSH false)" in out, out
    # The same check fails under any other configuration: SSH disabled live, OpenSSH (no built-in server), the key
    # absent or not a boolean, no settings read; and under another finding than the missing file.
    for ssh in ({**BUILT_IN, "DISABLE_SSH": True}, {**BUILT_IN, "START_SSH_SERVER": False}, {**BUILT_IN, "START_SSH_SERVER": None},
                {**BUILT_IN, "START_SSH_SERVER": "unreadable"}, {**BUILT_IN, "DISABLE_SSH": "unreadable"}, None):
        code, out, results, _ = run_check(KEYS_MISSING, ssh)
        assert code == 1 and "FAIL forgejo doctor check (the default checks) on the restored database and data: Check if OpenSSH " \
            "authorized_keys file is up-to-date: ERROR" in out and "not counted" not in out, (ssh, out)
        assert results["recovery"]["database (dump)"] == "FAILED", ssh
    unexpected = KEYS_MISSING.replace("authorized_keys file is missing", "unexpected key in authorized_keys")
    code, out, _, _ = run_check(unexpected, BUILT_IN)
    assert code == 1 and "not counted" not in out, out
    # Only that check: another one failing still fails, the exempted one named in the NOTE, not in the FAIL line.
    both = KEYS_MISSING.replace("[2] Check Database Version\nOK", "[2] Check Database Version\n - [E] too old\nERROR")
    code, out, _, _ = run_check(both, BUILT_IN)
    assert code == 1 and "FAIL forgejo doctor check (the default checks) on the restored database and data: Check Database Version: ERROR\n" in out, out
    assert "NOTE forgejo doctor: Check if OpenSSH authorized_keys file is up-to-date" in out
    # At FAIL (an aborting check) it is not this case either.
    code, out, _, _ = run_check(KEYS_MISSING.replace("validity errors.\nERROR", "validity errors.\nFAIL"), BUILT_IN, doctor=1)
    assert code == 1 and "not counted" not in out, out

    # restored_ssh: the file beside the results, as ssh_settings writes it; anything else is no settings.
    with tempfile.TemporaryDirectory() as work:
        results_path = Path(work) / "results.json"
        assert restore.restored_ssh(results_path) is None
        for content, expected in ((json.dumps(BUILT_IN), BUILT_IN), ("not json", None), (json.dumps({"START_SSH_SERVER": True}), None),
                                  (json.dumps({**BUILT_IN, "START_SSH_SERVER": "yes"}), None), ("[]", None)):
            (Path(work) / "restored-ssh.json").write_text(content)
            assert restore.restored_ssh(results_path) == expected, content

    # ssh_settings: [server] only, the last line wins, quotes stripped, Go's booleans, null when absent.
    with tempfile.TemporaryDirectory() as root:
        ini = Path(root) / "data/config/app.ini"
        ini.parent.mkdir(parents=True)
        ini.write_text("START_SSH_SERVER = false\n[server]\nSTART_SSH_SERVER = false\nSTART_SSH_SERVER = \"true\"\nDISABLE_SSH=0\n"
                       "; SSH_CREATE_AUTHORIZED_KEYS_FILE = false\n[ssh]\nDISABLE_SSH = true\n")
        assert restore.ssh_settings(root) == {"DISABLE_SSH": False, "START_SSH_SERVER": True, "SSH_CREATE_AUTHORIZED_KEYS_FILE": None}
        ini.write_text("[server]\nSTART_SSH_SERVER = yes\nSSH_CREATE_AUTHORIZED_KEYS_FILE = F\n")
        assert restore.ssh_settings(root) == {"DISABLE_SSH": None, "START_SSH_SERVER": "unreadable", "SSH_CREATE_AUTHORIZED_KEYS_FILE": False}
        code, out = quiet(restore.main, ["ssh-settings", root])
        assert code == 0 and json.loads(out) == {"DISABLE_SSH": None, "SSH_CREATE_AUTHORIZED_KEYS_FILE": False, "START_SSH_SERVER": "unreadable"}
    # The playbook reads them before Forgejo starts (its start rewrites the clone's app.ini) and keeps them beside the
    # check's inventory, where restored_ssh looks.
    block = yaml.safe_load((ROOT / "ansible/playbooks/restore-exercise-forgejo.yml").read_text())[0]["tasks"][0]["block"]
    names = [t["name"] for t in block]
    read = names.index("Read the SSH settings of the restored app.ini before the start, as the files' owner")
    keep = names.index("Keep them beside the check's inventory")
    start = names.index(next(n for n in names if n.startswith("Start Forgejo")))
    assert read < keep < start and block[read]["ansible.builtin.command"]["argv"][-2:] == ["ssh-settings", "{{ forgejo_restore_root }}/nfs"]
    assert block[keep]["ansible.builtin.copy"]["dest"] == "{{ forgejo_restore_root }}/check/restored-ssh.json"
    assert block[keep]["ansible.builtin.copy"]["content"] == "{{ forgejo_restore_ssh_settings.stdout | from_json | to_json }}\n"


def test_app_ini():
    inventory = {"mounts": [{"clone": "data", "subpath": "config", "destination": "/etc/gitea"},
                            {"clone": "data", "subpath": "", "destination": "/var/lib/gitea"}]}
    with tempfile.TemporaryDirectory() as work:
        (Path(work) / "data/config").mkdir(parents=True)
        (Path(work) / "data/config/app.ini").write_text("[server]\n")
        assert restore.app_ini(inventory, work) == "/etc/gitea/app.ini", "the longest mount wins"
        (Path(work) / "data/custom/conf").mkdir(parents=True)
        (Path(work) / "data/custom/conf/app.ini").write_text("[server]\n")
        refused(restore.app_ini, inventory, work, expected="2 app.ini files")
        (Path(work) / "data/config/app.ini").unlink()
        assert restore.app_ini(inventory, work) == "/var/lib/gitea/custom/conf/app.ini"
        refused(restore.app_ini, {"mounts": [{"clone": "data", "subpath": "config", "destination": "/etc/gitea"}]}, work,
                expected="in no mount")


def test_run_user():
    """#819 run 7: RUN_USER of the restored app.ini, read from its default section (before the first header or under
    [DEFAULT], the last one winning, quotes removed), "" when it sets none; a value that is no account name refused. The
    container's USER carries it; the log keeps it readable."""
    with tempfile.TemporaryDirectory() as work:
        ini = Path(work) / "data/custom/conf/app.ini"
        ini.parent.mkdir(parents=True)
        for text, expected in (("APP_NAME = Forgejo\nRUN_USER = git\nRUN_MODE = prod\n[server]\nRUN_USER = other\n", "git"),
                               ('RUN_USER = "git"\n', "git"), ("RUN_USER=`forgejo`\n", "forgejo"),
                               ("RUN_USER = git\nRUN_USER = forgejo\n", "forgejo"),
                               ("[DEFAULT]\nRUN_USER = git\n[database]\nUSER = forgejo\n", "git"),
                               ("; RUN_USER = old\n# RUN_USER = older\n[server]\nRUN_USER = git\n", ""),
                               ("[server]\nHTTP_PORT = 3000\n", "")):
            ini.write_text(text)
            assert restore.run_user(work) == expected, (text, restore.run_user(work))
        for bad in ("RUN_USER = git\\nX=1\n", "RUN_USER = root user\n", "RUN_USER = $(id)\n", "RUN_USER = Git\n"):
            ini.write_text(bad)
            refused(restore.run_user, work, expected="RUN_USER of the restored app.ini is not an account name")
        ini.write_text("RUN_USER = git\n")
        out = io.StringIO()
        with redirect_stdout(out):
            assert restore.main(["run-user", work]) == 0
        assert out.getvalue() == "git\n"
        (Path(work) / "data/app.ini").write_text("RUN_USER = git\n")
        refused(restore.run_user, work, expected="2 app.ini files")
    # The kept log keeps USER's value readable (git is in every path of /var/lib/gitea); the other values still go.
    with tempfile.TemporaryDirectory() as work:
        env = Path(work) / "forgejo.env"
        env.write_text(ENV_FILE + "USER=git\n")
        values = restore.env_values(env)
        assert "git" not in values and ENV_PASSWORD in values and "forgejo-restore-db:5432" in values
        assert "/var/lib/gitea/custom/conf/app.ini" in values and "console" in values


def test_playbook_and_make():
    text = (ROOT / "ansible/playbooks/restore-exercise-forgejo.yml").read_text()
    plays = yaml.safe_load(text)
    block = plays[0]["tasks"][0]["block"]
    by_name = {task["name"]: task for task in block}
    assert "rescue" in plays[0]["tasks"][0] and "always" in plays[0]["tasks"][0]
    assert "inventory_hostname is match('^lab-disp-0[1-4]$')" in text and "is search('-rootless')" in text
    network = next(t for n, t in by_name.items() if n.startswith("Create the internal network"))["ansible.builtin.shell"]
    assert "docker network create --internal" in network and ".Internal" in network, "no route out of the VM"
    assert not re.search(r"--publish|'-p'|\b-p\b", text), "nothing published on a port"
    overrides = plays[0]["vars"]["forgejo_restore_overrides"]
    for key, value in (("FORGEJO__database__HOST", "forgejo-restore-db:5432"), ("FORGEJO__mailer__ENABLED", "false"),
                       ("FORGEJO__cron__ENABLED", "false"), ("FORGEJO__mirror__ENABLED", "false"), ("FORGEJO__actions__ENABLED", "false"),
                       ("FORGEJO__cache__ADAPTER", "memory"), ("FORGEJO__session__PROVIDER", "memory"), ("FORGEJO__queue__TYPE", "channel"),
                       ("FORGEJO__storage__STORAGE_TYPE", "local"), ("FORGEJO__lfs__STORAGE_TYPE", "local"),
                       ("FORGEJO__attachment__STORAGE_TYPE", "local"), ("FORGEJO__server__DISABLE_SSH", "true")):
        assert overrides[key] == value, key
    env = next(t for n, t in by_name.items() if n == "Write Forgejo's environment")
    assert env["ansible.builtin.copy"]["mode"] == "0600" and env.get("no_log") is True
    assert "FORGEJO__database__PASSWD={{ forgejo_restore_db_password }}" in env["ansible.builtin.copy"]["content"]
    for name, task in by_name.items():
        if "forgejo_restore_db_password" in json.dumps(task):
            assert task.get("no_log") is True, f"{name}: the throwaway password is never logged"
    start = next(t for n, t in by_name.items() if n.startswith("Start Forgejo"))["ansible.builtin.command"]["argv"]
    assert "'--env-file'" in start and "'--user', forgejo_restore_run_as" in start and "PASSWD" not in start
    restore_task = next(t for n, t in by_name.items() if n.startswith("Restore the dump"))["ansible.builtin.command"]["argv"]
    # #819 run 7: Forgejo and pg_restore run as the live app runs (run_as, 568:568), never in the files' group 0.
    assert restore_task[restore_task.index("--user") + 1] == "{{ forgejo_restore_run_as }}"
    assert plays[0]["vars"]["forgejo_restore_run_as"] == \
        "{{ forgejo_restore_expected.run_as.uid | int }}:{{ forgejo_restore_expected.run_as.gid | int }}"
    assert "forgejo_restore_expected.run_as.uid == forgejo_restore_expected.dump_owner and forgejo_restore_expected.run_as.gid > 0" in text
    assert quiet(restore.prepare, FakeTrueNAS(), "192.168.0.241")[0]["run_as"] == {"uid": 568, "gid": 568}
    # USER from the restored app.ini's RUN_USER, only when it sets one, read as the files' owner before the file is written.
    content = env["ansible.builtin.copy"]["content"]
    assert "{% if forgejo_restore_run_user.stdout %}\nUSER={{ forgejo_restore_run_user.stdout }}\n{% endif %}\n" in content
    run_user = by_name["Read RUN_USER of the restored app.ini, as the files' owner (empty when it sets none)"]["ansible.builtin.command"]
    assert run_user["argv"][:3] == ["setpriv", "--reuid={{ forgejo_restore_expected.run_as.uid | int }}",
                                    "--regid={{ forgejo_restore_expected.run_as.gid | int }}"] and run_user["argv"][-2:] == [
        "run-user", "{{ forgejo_restore_root }}/nfs"]
    names = list(by_name)
    assert names.index("Read RUN_USER of the restored app.ini, as the files' owner (empty when it sets none)") < names.index(
        "Write Forgejo's environment"), "read before the environment file is written"
    assert "RUN_USER" not in json.dumps(plays[0]["vars"]["forgejo_restore_overrides"]), "the restored app.ini's RUN_USER is not overridden"
    assert "--no-owner --no-acl --exit-on-error" in restore_task[-1] and "pg_restore --list" in restore_task[-1]
    assert "{{ forgejo_restore_root }}/nfs/dump:/dump:ro" in restore_task
    mount = next(t for n, t in by_name.items() if n.startswith("Mount the clones"))["ansible.builtin.command"]["argv"]
    assert "{{ 'ro' if item == 'dump' else 'rw' }},soft,timeo=600,retrans=2,nfsvers=4.1" in mount
    owner = next(t for n, t in by_name.items() if n.startswith("Read the files' owner"))["ansible.builtin.shell"]
    assert "0:*)" in owner and "-mindepth 1 -maxdepth 1" in owner, "never as root; the files below the roots (test_files_owner)"
    assert 'test "${data%%:*}" = "{{ forgejo_restore_expected.dump_owner | int }}"' in owner, "pg_restore runs as the dump clone's owner"
    assert quiet(restore.prepare, FakeTrueNAS(), "192.168.0.241")[0]["dump_owner"] == restore.APPS_UID == 568
    # the live temporary space: an empty tmpfs at each destination, only under /tmp/ (#819)
    temporary = next(t for n, t in by_name.items() if n.startswith("Give Forgejo an empty temporary space"))
    assert temporary["loop"] == "{{ forgejo_restore_expected.temporary | default([]) }}"
    assert "'--mount=type=tmpfs,destination=' ~ item ~ ',tmpfs-mode=1777'" in temporary["ansible.builtin.set_fact"]["forgejo_restore_volumes"]
    names = list(by_name)
    assert names.index("Map the app's mounts onto the clones") < names.index(temporary["name"]) < names.index(
        next(n for n in names if n.startswith("Start Forgejo")))
    assert "forgejo_restore_expected.temporary | default([]) | reject('match', '^/tmp/[A-Za-z0-9._/-]+$') | list | length == 0" in text
    removal = yaml.safe_load((ROOT / "ansible/playbooks/tasks/forgejo-restore-remove.yml").read_text())
    names = [t["name"] for t in removal]
    assert names.index("Remove the containers, their volumes and the network") < names.index("Unmount the clones") < names.index(
        "Remove the check's files"), "never delete through a mounted clone"
    assert "forgejo_restore_root == '/var/lib/forgejo-restore'" in removal[0]["ansible.builtin.assert"]["that"]
    assert "docker rm --force --volumes forgejo-restore forgejo-restore-db" in removal[1]["ansible.builtin.shell"]

    makefile = (ROOT / "Makefile").read_text()
    recipe = makefile.split("\nforgejo-restore-exercise:", 1)[1].split("\n\n", 1)[0]
    first, compare, second = recipe.strip().splitlines()[:3]
    assert first.strip() == "$(if $(FORGEJO_RESTORE_NIGHT_BAD),$(error FORGEJO_RESTORE_DATE is a night, YYYY-MM-DD))", first
    assert compare.strip().startswith("$(if $(FORGEJO_RESTORE_COMPARE_BAD),$(error FORGEJO_RESTORE_COMPARE is yes"), compare
    assert second.strip().startswith('@test "$(FORGEJO_RESTORE_APPROVED)" = yes'), "approval first, after Make's own checks"
    assert "unexport FORGEJO_RESTORE_DATE FORGEJO_RESTORE_COMPARE" in makefile and "$(FORGEJO_RESTORE_COMPARE)" not in recipe
    assert "unexport FORGEJO_RESTORE_DATE" in makefile and "FORGEJO_RESTORE_DATE='$(FORGEJO_RESTORE_NIGHT)'" in recipe
    assert "$(FORGEJO_RESTORE_DATE)" not in recipe, "never expanded: read with $(value) only"
    # Make refuses a value that is not a night before any line runs (dry run: nothing executed either way).
    for bad in ("x; echo injected", "$(info EXPANDED)", "dddd-dd-dd", "2026-12-21 x", "2026-12-2'1", "2026-1-211"):
        result = reaper.run(["make", "-n", "-s", "-C", str(ROOT), "forgejo-restore-exercise", f"FORGEJO_RESTORE_DATE={bad}"],
                            capture_output=True, text=True, timeout=120)
        assert result.returncode == 2 and "FORGEJO_RESTORE_DATE is a night" in result.stderr, (bad, result.stderr)
        assert "EXPANDED" not in result.stdout + result.stderr and "injected" not in result.stdout, bad
    assert "lab-disp-0[1-4]" in recipe and "TRUENAS_API_KEY $(if $(filter no,$(FORGEJO_RESTORE_COMPARE_VALUE)),,FORGEJO_TOKEN)" in recipe
    assert recipe.index("$(FORGEJO_RESTORE) preflight") < recipe.index("trap cleanup EXIT") < recipe.index("prepare"), \
        "leftovers refused before the cleanup is armed, the cleanup armed before anything is created"
    assert "forgejo_restore_stop=true" in recipe and "$(FORGEJO_RESTORE) cleanup" in recipe and '$(FORGEJO_RESTORE) compare "$$res"' in recipe
    cleanup = makefile.split("\nforgejo-restore-cleanup:", 1)[1].split("\n\n", 1)[0]
    assert cleanup.lstrip().startswith('@test "$(FORGEJO_RESTORE_APPROVED)" = yes')
    assert "run: make forgejo-backup-check" in (ROOT / ".forgejo/workflows/validate.yml").read_text()
    source = (ROOT / "scripts/forgejo-restore.py").read_text()
    assert set(re.findall(r'session\.call\("([a-z_.]+)"', source)) == {
        "pool.snapshot.query", "app.query", "pool.dataset.query", "pool.dataset.create", "pool.snapshot.clone", "filesystem.setperm",
        "sharing.nfs.query", "sharing.nfs.create", "sharing.nfs.delete", "pool.dataset.delete", "system.general.config",
        "filesystem.stat", "user.query", "filesystem.getacl", "filesystem.listdir", "app.config"}, "no other TrueNAS call"
    # the survey's own code (#989) names no write method; what it calls of prepare's (layout, pick, preflight,
    # owner_account, origin_acl) only reads (test_survey: zero writes on the fake)
    for name in ("survey", "survey_dataset", "run_as_values", "allowed"):
        body = source.split(f"\ndef {name}(", 1)[1].split("\ndef ", 1)[0]
        assert not re.search(r"\.(create|clone|setperm|delete|update)\b", body), name
    # the three reads the survey added are the survey's alone: prepare, cleanup and the rest call what they called
    others = re.sub(r"\ndef (survey|survey_dataset)\(.*?(?=\ndef )", "", source, flags=re.S)
    assert not re.search(r'session\.call\("(filesystem\.getacl|filesystem\.listdir|app\.config)"', others), "the survey's reads only"
    survey_target = makefile.split("\nforgejo-restore-survey:", 1)[1].split("\n\n", 1)[0]
    assert survey_target.strip() == "@$(FORGEJO_RESTORE) survey" and "forgejo-restore-survey" in makefile.split(".PHONY: forgejo-inventory", 1)[1].split("\n", 1)[0]
    assert '"recursive": False, "force": False' in source and "pool.snapshot.delete" not in source
    live = source.split("def live_get(", 1)[1].split("\ndef ", 1)[0]
    assert 'request("GET"' in live and not re.search(r'"(POST|PUT|PATCH|DELETE)"', source), "the live Forgejo is only read"


def write_json(data, directory):
    path = Path(directory) / f"results-{len(list(Path(directory).iterdir()))}.json"
    path.write_text(data if isinstance(data, str) else json.dumps(data))
    return str(path)


# The stand-ins of the owner step: find prints the owners of a clone's entries (FAKE_DATA, FAKE_REPOS, one uid:gid a
# line); the repositories' clone lists only for its files' owner (setpriv sets FAKE_AS, as the NAS lets in uid 568
# through the copy's ACL and squashes root), never for root, and for nobody with FAKE_DENIED; stat shows the root.
OWNER_STUBS = {
    "find": """#!/usr/bin/env bash
case "$1" in
  */nfs/data) [ -n "${FAKE_DATA_DENIED:-}" ] && { echo "find: '$1': Permission denied" >&2; exit 1; }; printf '%s' "$FAKE_DATA" ;;
  */nfs/repos) if [ -z "${FAKE_AS:-}" ] || [ -n "${FAKE_DENIED:-}" ]; then echo "find: '$1': Permission denied" >&2; exit 1; fi
               printf '%s' "$FAKE_REPOS"
               # GNU find returns to its initial working directory at the end: as the files' owner only / is open
               # (#819 run 4: the connecting account's home was not), so it lists, then fails.
               case "$(pwd -P)" in /) ;; *) echo "find: Failed to restore initial working directory: $(pwd -P): Permission denied" >&2; exit 1;; esac ;;
  *) exit 2 ;;
esac
[ "$*" = "$1 -mindepth 1 -maxdepth 1 -printf %U:%G\\n" ] || { echo "find: unexpected $*" >&2; exit 2; }
""",
    "setpriv": """#!/usr/bin/env bash
uid= gid=
while [ "$1" != -- ]; do case "$1" in --reuid=*) uid=${1#*=};; --regid=*) gid=${1#*=};; esac; shift; done
shift
FAKE_AS="$uid:$gid" exec "$@"
""",
    "stat": "#!/usr/bin/env bash\necho '0:0, mode 770'\n",
}


def test_share_maproot():
    """#819 run 5: the container runtime resolves the repositories' mount inside the data clone as root; the clones'
    shares map the VM's root to TrueNAS's account of the files' owner (uid and gid 568), read before anything is
    created; never root, gid 0 or several accounts."""
    nas = FakeTrueNAS()
    _, out = quiet(restore.prepare, nas, "192.168.0.243", None, lambda *a: None)
    assert [(s["maproot_user"], s["maproot_group"]) for s in nas.shares] == [("apps", "apps")] * 3
    assert out.count("mapped to uid 568, gid 568, the files' owner") == 3, out
    methods = [c[0] for c in nas.calls]
    assert methods.index("user.query") < methods.index("pool.dataset.create")
    other = {**APPS_ACCOUNT, "group": {"id": 1, "bsdgrp_gid": 0, "bsdgrp_group": "wheel"}}
    for accounts, expected in (([], "0 TrueNAS accounts with uid 568"),
                               ([APPS_ACCOUNT, {**APPS_ACCOUNT, "id": 36, "username": "apps2"}], "2 TrueNAS accounts with uid 568"),
                               ([{**APPS_ACCOUNT, "uid": 1000}], "0 TrueNAS accounts with uid 568"),
                               ([other], "a group that is missing or gid 0"),
                               ([{**APPS_ACCOUNT, "group": None}], "a group that is missing or gid 0"),
                               ([{**APPS_ACCOUNT, "username": ""}], "has no name")):
        nas = FakeTrueNAS(accounts=accounts)
        refused(restore.prepare, nas, "192.168.0.243", expected=expected)
        assert not [c for c in nas.calls if c[0].endswith((".create", ".clone"))], accounts


def test_files_owner():
    """#819 run 2: the owner step reads the entries below both clones' roots (root's on the live datasets too), all
    alike, not root's, the dump clone's; the repositories' clone as the files' owner, with a clear refusal when it
    cannot enter. Run as the playbook's shell, with the second run's layout (uid 568, group 0) as the fixture."""
    plays = yaml.safe_load((ROOT / "ansible/playbooks/restore-exercise-forgejo.yml").read_text())
    task = next(t for t in plays[0]["tasks"][0]["block"] if t["name"].startswith("Read the files' owner"))
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        script = task["ansible.builtin.shell"].replace("{{ forgejo_restore_root }}", str(tmp / "root")).replace(
            "{{ forgejo_restore_expected.dump_owner | int }}", "568").replace("{{ forgejo_restore_expected.run_as.gid | int }}", "568")
        assert "{{" not in script, script
        (tmp / "bin").mkdir()
        for name, text in OWNER_STUBS.items():
            (tmp / "bin" / name).write_text(text)
            (tmp / "bin" / name).chmod(0o755)
        live = "568:0\n"

        def run(cwd=task["args"]["chdir"], **env):
            return subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, timeout=30, cwd=cwd,
                                  env={"PATH": f"{tmp / 'bin'}:/usr/bin:/bin", "FAKE_DATA": live, "FAKE_REPOS": live, **env})

        done = run()
        assert done.returncode == 0 and done.stdout == "568:0\n", done
        assert "--regid=\"568\"" in script and '--regid="${data##*:}"' not in script, "listed as run_as (568:568), not group 0"
        # #819 run 4: from a working directory the owner cannot enter, find's own failure reads as a refusal.
        done = run(cwd=tmp)
        assert done.returncode == 1 and "Failed to restore initial working directory" in done.stderr, done
        for env, message in (({"FAKE_DATA": "0:0\n"}, "the copies belong to root (0:0)"),
                             ({"FAKE_DATA": "0:568\n", "FAKE_REPOS": "0:568\n"}, "the copies belong to root (0:568)"),
                             ({"FAKE_DATA": "568:0\n0:0\n"}, "belong to several owners: 0:0 568:0"),
                             ({"FAKE_DATA": ""}, "the data clone holds nothing"),
                             ({"FAKE_DATA_DENIED": "1"}, "the data clone's entries could not be listed"),
                             ({"FAKE_DATA": "1000:0\n", "FAKE_REPOS": "1000:0\n"}, "the dump's clone to uid 568"),
                             ({"FAKE_REPOS": "568:568\n"}, "the repositories' files belong to 568:568, the data clone's to 568:0"),
                             ({"FAKE_REPOS": "568:0\n0:0\n"}, "the repositories' files belong to 0:0 568:0"),
                             ({"FAKE_REPOS": ""}, "the repositories' clone holds nothing"),
                             ({"FAKE_DENIED": "1"}, "the files' owner (568:568) cannot enter the repositories' clone (its root: 0:0, mode 770)")):
            done = run(**env)
            assert done.returncode == 1 and message in done.stderr and not done.stdout, (env, done)
    # Every task that runs a command as the files' owner starts in / (the step above and app.ini's search, #819 run 4).
    as_owner = [t for t in plays[0]["tasks"][0]["block"] if "setpriv" in json.dumps(
        {k: v for k, v in t.items() if k in ("ansible.builtin.shell", "ansible.builtin.command")})]
    assert [t["name"].split(" (")[0] for t in as_owner] == ["Read the files' owner", "Find app.ini in the data copy, as the files' owner",
                                                           "Read RUN_USER of the restored app.ini, as the files' owner",
                                                           "Read the SSH settings of the restored app.ini before the start, as the files' owner"], as_owner
    for t in as_owner:
        chdir = t.get("args", {}).get("chdir") if "ansible.builtin.shell" in t else t["ansible.builtin.command"].get("chdir")
        assert chdir == "/", t["name"]


def planted(name, length=20):
    """A synthetic value for the redaction tests, made at run time from a fixed seed: the file holds no literal that
    the secret scan of the history could take for a key (#819 round 8; a test never needs a scan exception)."""
    rng = random.Random(f"forgejo-restore {name}")
    return "".join(rng.choice(string.ascii_letters + string.digits) for _ in range(length))


ENV_PASSWORD = planted("environment")
ENV_FILE = "\n".join([
    "GITEA_APP_INI=/var/lib/gitea/custom/conf/app.ini",
    "FORGEJO__database__" + "PASSWD=" + ENV_PASSWORD,
    "FORGEJO__database__HOST=forgejo-restore-db:5432",
    "FORGEJO__server__DISABLE_SSH=true",
    "FORGEJO__log__MODE=console",
]) + "\n"


def test_start_failure():
    """#819 run 6: a Forgejo that never answers its health check explains itself: the container's state (exit code,
    restarts), the wait ended as soon as it has exited, the tail of its log kept beside the results, redacted and
    bounded, never printed; the RECOVERY lines say what was observed: the dump restored in PostgreSQL, the rest NOT
    shown."""
    # Every planted value is made here (planted): each shorter than the opaque-run rule, so only its own rule removes it.
    in_url, keyed, bearer, colon_keyed = (planted(name) for name in ("url", "keyed", "bearer", "colon"))
    jwt_head = base64.urlsafe_b64encode(json.dumps({"alg": "HS256"}).encode()).decode().rstrip("=")
    jwt = jwt_head + "." + planted("jwt body", 40)
    opaque = planted("opaque", 40)
    secret_lines = [
        "\x1b[32m2026/12/24 cmd/web.go:242 Starting Forgejo on PID: 7\x1b[0m",
        "connecting to forgejo-restore-db:5432 as forgejo with " + ENV_PASSWORD,
        "dial postgres://forgejo:" + in_url + "@pg.example:5432/forgejo failed",
        "SECRET_KEY = " + keyed,
        "Authorization: Bearer " + bearer,
        "INTERNAL_TOKEN=" + jwt,
        "an opaque run " + opaque + " in a line",
        "PASS" + "WD: " + colon_keyed,
        "a long line " + "y " * 400,
    ]
    filler = [f"routine line {n}" for n in range(300)]
    leaks = (ENV_PASSWORD, in_url, keyed, bearer, jwt_head, jwt.split(".")[1], opaque, colon_keyed, "forgejo-restore-db:5432", "\x1b")
    assert len(set(leaks)) == len(leaks) and all(len(v) < 32 for v in (ENV_PASSWORD, in_url, keyed, bearer, jwt_head, colon_keyed))
    saved_time, saved_seconds = restore.time, restore.START_SECONDS

    class NoSleep:
        time = staticmethod(saved_time.time)

        @staticmethod
        def sleep(seconds):
            raise AssertionError("an exited container ends the wait at once")
    restore.time = NoSleep
    try:
        vm = FakeVM()
        vm.state = "exited 1 0"
        vm.stdout_log = "\n".join(filler + secret_lines) + "\n"
        vm.stderr_log = "panic: could not ping database\n"
        logs = {}
        code, out, results = checked(vm, env=ENV_FILE, logs=logs)
    finally:
        restore.time = saved_time
    assert code == 1, out
    assert "FAIL started: healthz None (night 2026-12-21); the container exited, exit code 1, 0 restarts" in out, out
    assert "PASS database restored from the dump into PostgreSQL: 42 tables, 3 accounts, 2 repositories" in out, out
    assert "RECOVERY database (dump): restored in PostgreSQL; NOT shown that Forgejo reads it (Forgejo did not start)" in out, out
    assert "RECOVERY repositories (Git): NOT shown (Forgejo did not start)" in out and "FAILED" not in out, out
    assert results["recovery"]["LFS objects"] == "NOT shown (Forgejo did not start)" and results["repositories"] == []
    assert not any(c[:2] == ["docker", "exec"] for c in vm.commands), "nothing asked of a Forgejo that is not there"
    # the kept log: beside the results, 0600, the tail only, redacted, bounded; nothing of it printed
    text = logs["text"]
    assert logs["mode"] == 0o600 and "NOTE the container's log:" in out and "routine line 299" not in out, out
    assert "routine line 299" in text and "routine line 0\n" not in text and "panic: could not ping database" in text
    assert "Starting Forgejo on PID: 7" in text and "--- its standard error ---" in text and "[32m" not in text and "[0m" not in text
    for leak in leaks:
        assert leak not in text, (leak, text)
    assert "postgres://[redacted]@pg.example" in text and "SECRET_KEY = [redacted]" in text and "PASSWD: [redacted]" in text
    assert "[env value]" in text and "Bearer [redacted]" in text
    assert len(text.splitlines()) <= restore.START_LOG_LINES and len(text.encode()) <= restore.START_LOG_BYTES
    assert all(len(line) <= restore.START_LOG_WIDTH + len(" [cut]") for line in text.splitlines())
    assert any(line.endswith(" [cut]") for line in text.splitlines())
    # bounded in bytes too: wide lines keep only what fits
    assert len(restore.redacted("\n".join("w " * 149 for _ in range(200)), set()).encode()) <= restore.START_LOG_BYTES
    # A container that runs and never answers: the whole bound waited (here none), its state named, the log kept.
    restore.START_SECONDS = 0
    try:
        vm = FakeVM()
        vm.state = "running 0 3"
        vm.stdout_log = "still starting\n"
        logs = {}
        code, out, _ = checked(vm, env=ENV_FILE, logs=logs)
        assert code == 1 and "FAIL started: healthz None (night 2026-12-21); the container running, 3 restarts" in out, out
        assert logs["text"].count("still starting") == 1
        # Without a readable environment file nothing is kept: its values could not be removed.
        vm = FakeVM()
        vm.state = "exited 2 0"
        logs = {}
        code, out, _ = checked(vm, env=None, logs=logs)
        assert code == 1 and "the container's log is not kept" in out and not logs, out
        assert not any(c[:2] == ["docker", "logs"] for c in vm.commands)
        # A container already removed; a database PostgreSQL cannot answer for: FAIL, the dump's line FAILED.
        vm = FakeVM()
        vm.state = ""
        vm.counts = None
        code, out, _ = checked(vm, env=ENV_FILE, logs={})
        assert "the container missing" in out and "FAIL database restored from the dump into PostgreSQL: not readable" in out, out
        assert "RECOVERY database (dump): FAILED" in out, out
    finally:
        restore.START_SECONDS = saved_seconds
    # Forgejo started on a database without accounts: the dump's line FAILS on its own, Forgejo's lines still run.
    vm = FakeVM()
    vm.counts = [["42", "0", "0"]]
    code, out, _ = checked(vm)
    assert code == 1 and "FAIL database restored from the dump into PostgreSQL: 42 tables, 0 accounts" in out, out
    assert "RECOVERY database (dump): FAILED" in out and "PASS started" in out, out
    # The playbook gives the check the environment file and fetches the kept log beside the results, never failing
    # when there is none.
    block = yaml.safe_load((ROOT / "ansible/playbooks/restore-exercise-forgejo.yml").read_text())[0]["tasks"][0]["block"]
    run_check = next(t for t in block if t["name"] == "Check the restored Forgejo")["ansible.builtin.command"]["argv"]
    assert run_check[-1] == "{{ forgejo_restore_root }}/forgejo.env" and len(run_check) == 6, run_check
    task = next(t for t in block if t["name"].startswith("Fetch what the check kept of a failure"))
    fetch = task["ansible.builtin.fetch"]
    assert fetch["src"] == "{{ forgejo_restore_root }}/check/{{ item.name }}.{{ item.ext }}" and fetch["fail_on_missing"] is False
    assert fetch["flat"] is True and ("forgejo_restore_results | regex_replace('/results-([0-9TZ]+)\\.json$', '/' ~ item.name ~ "
                                      "'-\\1.' ~ item.ext)") in fetch["dest"]
    # #819 run 8: the doctor's kept output and the rows without their repository too, each beside the results.
    assert task["loop"] == [{"name": "forgejo-start", "ext": "log"}, {"name": "forgejo-doctor", "ext": "log"},
                            {"name": "forgejo-rows", "ext": "json"}]
    names = [t["name"] for t in block]
    assert names.index("Check the restored Forgejo") < names.index(task["name"]) < names.index("Require every check to pass"), \
        "fetched before the failure stops the block"
    # The workstation keeps a failed run's results (0600) and removes them after a pass; the inventory always goes.
    recipe = (ROOT / "Makefile").read_text().split("\nforgejo-restore-exercise:", 1)[1].split("\n\n", 1)[0]
    assert 'rm -f "$$inv"; if [ "$$rc" = 0 ]; then rm -f "$$res"; elif [ -f "$$res" ]; then chmod 0600 "$$res";' in recipe
    assert 'rm -f "$$inv" "$$res"' not in recipe


def test_results():
    """#819 review M2: step 2 counts only when the results fetched from the VM name the restored repositories and
    carry every RECOVERY line restored; a missing, empty, stale or failed results file is refused."""
    good = {"repositories": [{"id": 1, "head": "a" * 40, "count": 3}],
            "recovery": {f"kind {n}": "restored" for n in range(9)}}
    work = tempfile.TemporaryDirectory()
    with work:
        results_cases(good, work.name)


def results_cases(good, work):
    assert quiet(restore.results_ok, write_json(good, work))[0] is None
    for data, expected in (
            ("", "step 2 left no readable results (JSONDecodeError)"),
            ("[]", "step 2's results name no restored repository"),
            ({**good, "repositories": []}, "step 2's results name no restored repository"),
            ({**good, "repositories": [{"id": 1}]}, "step 2's results name no restored repository"),
            ({"repositories": good["repositories"]}, "step 2's results carry 0 RECOVERY lines, 9 expected"),
            ({**good, "recovery": {"a": "restored"}}, "step 2's results carry 1 RECOVERY lines, 9 expected"),
            ({**good, "recovery": {**good["recovery"], "kind 3": "NOT shown"}}, "step 2's results: not restored: kind 3")):
        refused(restore.results_ok, write_json(data, work), expected=expected)
    refused(restore.results_ok, "/nonexistent/results.json", expected="step 2 left no readable results (FileNotFoundError)")


def test_without_comparison():
    """#819: FORGEJO_RESTORE_COMPARE=no runs steps 1 and 2 and the removal without FORGEJO_TOKEN; its last line is
    "PASS without comparison ... not a full pass", never PASS alone; both passes exit 0, a failure 2 (make). Without the
    variable the token is still required. The recipe runs for real in a copy of the Makefile, the script and
    ansible-playbook replaced by stand-ins that log their calls."""
    with tempfile.TemporaryDirectory() as directory:
        box = Path(directory)
        for name in ("Makefile", "services/windmill/targets.mk", "services/openproject/values.yaml"):
            (box / name).parent.mkdir(parents=True, exist_ok=True)
            (box / name).write_text((ROOT / name).read_text())
        (box / ".local/disposable/lab-disp-02").mkdir(parents=True)
        (box / ".local/disposable/lab-disp-02/inventory.json").write_text("{}")
        log = box / "calls.log"
        good = json.dumps({"repositories": [{"id": 1, "head": "a" * 40, "count": 3}],
                           "recovery": {f"kind {n}": "restored" for n in range(9)}})
        for name, word in (("restore", "restore"), ("ansible", "ansible")):
            stand_in = box / name
            stand_in.write_text(f'#!/bin/bash\necho "{word} $*" >> "{log}"\n'
                                f'case "$*" in *"$FAKE_FAIL"*) exit 1;; esac\n'
                                '[ "$1" = prepare ] && echo "{}" > "$3"\n'   # prepare writes its inventory
                                # the real check of step 2's results (#819 review M2)
                                f'[ "$1" = results ] && exec "{sys.executable}" "{ROOT / "scripts/forgejo-restore.py"}" "$@"\n'
                                # the play fetches its results file, as FAKE_RESULTS says ("-": none)
                                'for a in "$@"; do case "$a" in forgejo_restore_results=*) '
                                '[ "$FAKE_RESULTS" = - ] || printf %s "$FAKE_RESULTS" > "${a#*=}";; esac; done\nexit 0\n')
            stand_in.chmod(0o755)

        def make(*variables, token=False, fail="", dry=False, results=good):
            log.write_text("")
            env = {k: v for k, v in __import__("os").environ.items() if k not in ("FORGEJO_TOKEN", "FORGEJO_RESTORE_COMPARE", "MAKEFLAGS")}
            env.update(TRUENAS_API_KEY="placeholder", FAKE_FAIL=fail or "never-matches", FAKE_RESULTS=results, **({"FORGEJO_TOKEN": "placeholder"} if token else {}))
            result = reaper.run(["make", "-s", *(["-n"] if dry else []), "-C", str(box), "forgejo-restore-exercise",
                                 "FORGEJO_RESTORE_APPROVED=yes", "DISPOSABLE_NAME=lab-disp-02", f"FORGEJO_RESTORE={box / 'restore'}",
                                 f"ANSIBLE={box / 'ansible'}", *variables], capture_output=True, text=True, timeout=120, env=env)
            return result.returncode, result.stdout.splitlines(), result.stderr, log.read_text().splitlines()

        def passes(lines):
            return [line for line in lines if re.match(r"forgejo-restore: PASS\b", line)]

        # Without the token: the three steps' first two, the removal, the honest last line, exit 0.
        code, out, err, calls = make("FORGEJO_RESTORE_COMPARE=no")
        assert code == 0, (out, err)
        assert out[-1].startswith("forgejo-restore: PASS without comparison: ") and "not a full pass" in out[-1], out
        assert passes(out) == [out[-1]], "one outcome line, the last"
        assert "forgejo-restore: 3/3 NOT RUN: the restored heads were not compared with the live Forgejo (FORGEJO_RESTORE_COMPARE=no)" in out
        assert [c.split()[1] for c in calls if c.startswith("restore")] == ["preflight", "prepare", "results", "cleanup"], calls
        assert "forgejo-restore: step 2's results: 1 repositories, 9 RECOVERY lines restored" in out, out
        assert len([c for c in calls if c.startswith("ansible")]) == 2 and calls[-2].endswith("-e forgejo_restore_stop=true"), calls
        # The default still needs the token and refuses before anything runs.
        code, out, err, calls = make()
        assert code == 2 and "Set FORGEJO_TOKEN" in err and "FORGEJO_RESTORE_COMPARE=no runs without FORGEJO_TOKEN" in err and not calls, err
        code, out, err, calls = make("FORGEJO_RESTORE_COMPARE=yes")
        assert code == 2 and "Set FORGEJO_TOKEN" in err and not calls, err
        # With it: the comparison runs and the last line is the full pass.
        code, out, err, calls = make(token=True)
        assert code == 0 and out[-1].startswith("forgejo-restore: PASS (record") and passes(out) == [out[-1]], (out, err)
        assert [c.split()[1] for c in calls if c.startswith("restore")] == ["preflight", "prepare", "results", "compare", "cleanup"], calls
        # review M2: a play that exits 0 without a results file (no host in the inventory), an empty one, or one with a
        # RECOVERY line not restored: exit 2, no PASS line, the removal still runs
        for results, why in (("-", "step 2 left no readable results"), ("", "step 2 left no readable results"),
                             (good.replace('"kind 5": "restored"', '"kind 5": "FAILED"'), "not restored: kind 5")):
            for variables, token in ((("FORGEJO_RESTORE_COMPARE=no",), False), ((), True)):
                code, out, err, calls = make(*variables, token=token, results=results)
                assert code == 2 and not passes(out) and why in err and "3/3" not in "\n".join(out), (results, out, err)
                assert calls[-1] == "restore cleanup", calls
        assert "without comparison" not in "\n".join(out)
        # A failure, in step 2 or in the removal after a passing run: exit 2, no PASS line at all.
        code, out, err, calls = make("FORGEJO_RESTORE_COMPARE=no", fail="forgejo_restore_results=")
        assert code == 2 and not passes(out) and "3/3" not in "\n".join(out), (out, err)
        assert any(c == "restore cleanup" for c in calls), "the removal runs after a failure"
        code, out, err, calls = make("FORGEJO_RESTORE_COMPARE=no", fail="cleanup")
        assert code == 2 and not passes(out) and "make forgejo-restore-cleanup" in err, (out, err)
        code, out, err, calls = make(token=True, fail="compare")
        assert code == 2 and not passes(out), (out, err)
        # Anything but yes or no is refused by Make before any line runs, and never expanded.
        # review M1: surrounding blanks are stripped once, so the token check and the branch read the same value
        code, out, err, calls = make("FORGEJO_RESTORE_COMPARE=no ")
        assert code == 0 and out[-1].startswith("forgejo-restore: PASS without comparison: ") and "Set FORGEJO_TOKEN" not in err, (out, err)
        assert not [c for c in calls if " compare " in f" {c} "], calls
        code, out, err, calls = make("FORGEJO_RESTORE_COMPARE= yes ")
        assert code == 2 and "Set FORGEJO_TOKEN" in err and not calls, err
        for bad in ("maybe", "", "yes no", "no;echo injected", "$(info EXPANDED)", "NO"):
            code, out, err, calls = make(f"FORGEJO_RESTORE_COMPARE={bad}", dry=True)
            assert code == 2 and "FORGEJO_RESTORE_COMPARE is yes" in err and not calls, (bad, err)
            assert "EXPANDED" not in "\n".join(out) + err and "injected" not in "\n".join(out), bad


def main():
    test_storage_file()
    test_guard()
    test_prepare_and_cleanup()
    test_temporary_space()
    test_clone_acl()
    test_share_maproot()
    test_text()
    test_compare()
    test_check()
    test_start_failure()
    test_results()
    test_files_owner()
    test_doctor_and_rows()
    test_data_root_and_migration()
    test_authorized_keys_not_applicable()
    test_app_ini()
    test_run_user()
    test_playbook_and_make()
    test_without_comparison()
    test_survey()
    test_survey_allow_list()
    test_survey_refusals()
    test_survey_drift()
    test_independent_checks()
    print("PASS: Forgejo's restore exercise (#761): one night's copies cloned (the dump's clone alone given to uid 568), "
          "exported to one disposable address, leftovers and an unmappable app refused; cleanup removes only the "
          "exercise's shares and clones, never recursively; the check's lines and RECOVERY lines, ids, heads and counts "
          "only; the live comparison read-only; an internal network, throwaway secrets, always removed; the Make targets "
          "approval-gated and always cleaning up; the dump and the repositories' copy compared both ways, and without the "
          "comparison token only with FORGEJO_RESTORE_COMPARE=no, never a full pass; the app's temporary volume under /tmp/ "
          "given empty, nothing else unmapped accepted (#819); the survey read only, allow-listed, replayed, its drift a "
          "note in prepare; every independent check reported in one run (#989)")


if __name__ == "__main__":
    main()
