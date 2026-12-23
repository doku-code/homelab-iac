#!/usr/bin/env python3
"""Offline tests of Garage's tooling (TASK-068): scripts/garage-buckets.py against a fake admin API v2, and
scripts/garage-selftest.py (its Signature V4 client and its checks) against a fake S3 server. Both fakes are
in-process HTTP servers on 127.0.0.1; nothing reaches Garage, the store or the network.
"""
import contextlib
import datetime
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends (TASK-112)

scratch.install(Path(__file__).stem)
TOKEN = "synthetic-admin-token"



def by_alias_grants(garage, alias):
    """The grants of the fake Garage's bucket with that alias."""
    (bucket,) = [b for b in garage.buckets.values() if b["aliases"][0] == alias]
    return bucket["grants"]

def module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


buckets_tool = module("garage_buckets", "scripts/garage-buckets.py")
selftest = module("garage_selftest", "scripts/garage-selftest.py")


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


# ---------------------------------------------------------------------------------------------- fake admin API v2

class LayoutNotReady(Exception):
    pass


class FakeGarage:
    """The part of Garage's admin API v2 the script uses, with the shapes of the v2.6.0 OpenAPI document."""

    def __init__(self):
        self.node = "a1" * 32
        self.layout = {"version": 0, "roles": [], "stagedRoleChanges": [], "parameters": {"zoneRedundancy": "maximum"}, "partitionSize": 0}
        self.buckets, self.keys, self.calls, self.updates = {}, {}, [], []

    def handle(self, method, endpoint, query, body):
        self.calls.append(endpoint)
        if endpoint == "GetClusterLayout":
            return self.layout
        if endpoint == "GetClusterStatus":
            return {"layoutVersion": self.layout["version"], "nodes": [{"id": self.node, "isUp": True, "draining": False}]}
        if endpoint == "UpdateClusterLayout":
            assert method == "POST"
            self.layout["stagedRoleChanges"] = body["roles"]
            return self.layout
        if endpoint == "ApplyClusterLayout":
            assert body["version"] == self.layout["version"] + 1, "the safety version is the next one"
            self.layout = {**self.layout, "version": body["version"], "roles": [dict(r, storedPartitions=256) for r in self.layout["stagedRoleChanges"]],
                           "stagedRoleChanges": []}
            return {"message": ["ok"], "layout": self.layout}
        if not self.layout["roles"]:
            raise LayoutNotReady(endpoint)  # every table read or write before the first layout (observed on v2.6.0)
        if endpoint == "ListBuckets":
            return [{"id": i, "created": "2026-12-04T00:00:00Z", "globalAliases": b["aliases"], "localAliases": []} for i, b in self.buckets.items()]
        if endpoint == "ListKeys":
            return [{"id": i, "name": k["name"], "expired": False} for i, k in self.keys.items()]
        if endpoint == "GetBucketInfo":
            bucket = self.buckets[query["id"]]
            return {"id": query["id"], "globalAliases": bucket["aliases"], "bytes": bucket.get("bytes", 0), "objects": 0, "keys": [
                {"accessKeyId": k, "name": self.keys[k]["name"], "permissions": p, "bucketLocalAliases": []} for k, p in bucket["grants"].items()],
                "quotas": dict(bucket.get("quotas") or {"maxSize": None, "maxObjects": None}), "corsRules": bucket.get("corsRules")}
        if endpoint == "UpdateBucket":
            # An absent field is left unchanged; quotas are replaced as a pair (v2.6.0 OpenAPI document).
            assert method == "POST" and set(body) <= {"quotas", "corsRules"}, body
            self.updates.append((query["id"], body))
            bucket = self.buckets[query["id"]]
            if "quotas" in body:
                bucket["quotas"] = {"maxSize": body["quotas"].get("maxSize"), "maxObjects": body["quotas"].get("maxObjects")}
            if "corsRules" in body:
                bucket["corsRules"] = [dict(r, ID=f"rule-{n}") for n, r in enumerate(body["corsRules"])]
            return {"id": query["id"]}
        if endpoint == "CreateKey":
            key = "GK" + uuid.uuid4().hex[:24]
            self.keys[key] = {"name": body["name"], "secret": uuid.uuid4().hex * 2}
            return {"accessKeyId": key, "name": body["name"], "secretAccessKey": self.keys[key]["secret"], "expired": False,
                    "permissions": {}, "buckets": []}
        if endpoint == "GetKeyInfo":
            key = self.keys[query["id"]]
            return {"accessKeyId": query["id"], "name": key["name"], "expired": False, "permissions": {}, "buckets": [],
                    "secretAccessKey": key["secret"] if query.get("showSecretKey") == "true" else None}
        if endpoint == "CreateBucket":
            bucket = uuid.uuid4().hex * 2
            self.buckets[bucket] = {"aliases": [body["globalAlias"]], "grants": {}}
            return {"id": bucket, "globalAliases": [body["globalAlias"]], "keys": []}
        if endpoint == "AllowBucketKey":
            grants = self.buckets[body["bucketId"]]["grants"].setdefault(body["accessKeyId"], {"read": False, "write": False, "owner": False})
            grants.update({p: True for p, v in body["permissions"].items() if v})
            return {"id": body["bucketId"]}
        raise KeyError(endpoint)


def admin_handler(garage):
    class Handler(BaseHTTPRequestHandler):
        def answer(self, method):
            parts = urllib.parse.urlsplit(self.path)
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                return self.reply(403, {"code": "Forbidden", "message": "Forbidden"})
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            try:
                result = garage.handle(method, parts.path.removeprefix("/v2/"), dict(urllib.parse.parse_qsl(parts.query)), body)
            except LayoutNotReady:
                return self.reply(500, {"code": "InternalError", "message": "Internal error: Layout not ready"})
            except KeyError as error:
                return self.reply(404, {"code": "NoSuchThing", "message": str(error)})
            self.reply(200, result)

        def reply(self, status, payload):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.answer("GET")

        def do_POST(self):
            self.answer("POST")

        def log_message(self, *_):
            pass
    return Handler


def call(command, args=(), env=None):
    """A command of garage-buckets.py in this process: (exit code, everything it printed)."""
    saved = dict(os.environ)
    os.environ.update(env or {})
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            command(list(args))
        code = 0
    except SystemExit as exit:
        code = exit.code
    finally:
        os.environ.clear()
        os.environ.update(saved)
    return code, out.getvalue()


def buckets():
    config = buckets_tool.load()
    # The committed file: the self-test's two keys and buckets, OpenProject's bucket with its one key, quota and CORS
    # rule (TASK-092), Penpot's bucket with its one key (#683) and PostgreSQL's backup bucket with its two keys and quota (TASK-070). Plane's bucket and its three
    # keys left the file with Plane (TASK-126); Garage keeps them until the lead deletes them by hand (left alone).
    pg_keys = {"doku-pg-backup", "doku-pg-backup-read"}
    assert set(config["keys"]) == {"garage-selftest-a", "garage-selftest-b", "openproject-attachments", "penpot-assets",
                                   "penpot-assets-read", "k3s-etcd-snapshots"} | pg_keys
    assert set(config["buckets"]) == {"garage-selftest-a", "garage-selftest-b", "openproject-attachments", "penpot-assets", "doku-pg-backup",
                                      "k3s-etcd-snapshots"}
    # k3s's etcd snapshots (#723): one key, read and write on its own bucket (the servers prune it), in /k3s beside the
    # cluster token (a bootstrap path of the recovery bundle); the role's bucket and key prefix are these.
    etcd = config["buckets"]["k3s-etcd-snapshots"]
    assert etcd == {"grants": {"k3s-etcd-snapshots": ["read", "write"]}}, "no owner key, no CORS; no quota while the quotas sit at the bound"
    k3s_defaults = yaml.safe_load((ROOT / "ansible/roles/k3s/defaults/main.yml").read_text())
    assert k3s_defaults["k3s_etcd_s3_bucket"] == "k3s-etcd-snapshots" and k3s_defaults["k3s_etcd_s3_endpoint"] == "s3.doku-lab.net"
    assert "K3S_ETCD_SNAPSHOTS_ACCESS_KEY_ID" in k3s_defaults["k3s_etcd_s3_access_key"]
    assert "K3S_ETCD_SNAPSHOTS_SECRET_ACCESS_KEY" in k3s_defaults["k3s_etcd_s3_secret_key"]
    # Penpot's assets (#683): one key of its own, read and write; no CORS rule (the browser never talks to Garage).
    penpot = config["buckets"]["penpot-assets"]
    assert penpot["grants"] == {"penpot-assets": ["read", "write"], "penpot-assets-read": ["read"]} and "cors" not in penpot, \
        "Penpot's key, and the read-only key of the restore exercise (#685)"
    assert config["keys"]["penpot-assets"] == {"store": "/penpot"} and config["keys"]["penpot-assets-read"] == {"store": "/penpot"}
    penpot_values = yaml.safe_load((ROOT / "services/penpot/values.yaml").read_text())["config"]["objectsStorage"]
    assert penpot_values["s3"]["bucket"] == "penpot-assets" and urllib.parse.urlsplit(penpot_values["s3"]["endpointURI"]).hostname == "s3.doku-lab.net"
    # PostgreSQL's backups (TASK-070): the members' key writes, the drill's key only reads; both in /postgresql, a
    # bootstrap path of the recovery bundle. The quotas together take at most two thirds of the 120 GiB (OpenProject
    # 20, Penpot 20, PostgreSQL 40: #683 raised the bound from a half), so at least 40 GiB stay for buckets without one.
    assert config["buckets"]["doku-pg-backup"]["grants"] == {"doku-pg-backup": ["read", "write"], "doku-pg-backup-read": ["read"]}
    assert config["buckets"]["doku-pg-backup"]["quota"] == {"max_size": 40 * 1024 ** 3} and "cors" not in config["buckets"]["doku-pg-backup"]
    assert sum(b.get("quota", {}).get("max_size", 0) for b in config["buckets"].values()) <= config["layout"]["capacity"] * 2 // 3
    assert config["buckets"]["penpot-assets"]["quota"] == {"max_size": 20 * 1024 ** 3}, "the lead's starting value (#683)"
    openproject = config["buckets"]["openproject-attachments"]
    assert openproject["grants"] == {"openproject-attachments": ["read", "write"]}, "one key of its own, never owner"
    assert openproject["quota"] == {"max_size": 20 * 1024 ** 3} and openproject["quota"]["max_size"] < config["layout"]["capacity"]
    assert openproject["cors"] == [{"origins": ["https://openproject.doku-lab.net"], "methods": ["GET", "HEAD"], "max_age": 3600}], \
        "GET and HEAD of presigned downloads, from OpenProject's origin only"
    values = yaml.safe_load((ROOT / "services/openproject/values.yaml").read_text())
    assert values["s3"]["bucketName"] == "openproject-attachments" and urllib.parse.urlsplit(values["s3"]["endpoint"]).hostname == "s3.doku-lab.net"
    assert "quota" not in config["buckets"]["garage-selftest-a"] and "cors" not in config["buckets"]["garage-selftest-a"], \
        "a bucket without settings is never updated"
    for name in ("garage-selftest-a", "garage-selftest-b"):
        assert config["buckets"][name]["grants"] == {name: ["read", "write"]}, f"{name}: one key, its own bucket"
    # Every key holds grants on one bucket only.
    for key in config["keys"]:
        assert sum(key in bucket["grants"] for bucket in config["buckets"].values()) == 1, f"{key}: a grant on one bucket only"
    # No key is owner, except an admin key (name ending in -admin): owner alone, kept in /garage, never in a workload's
    # store path. An owner key can change a bucket's CORS, website and lifecycle settings (a lifecycle rule can delete
    # every object) and delete the bucket once empty.
    for bucket in config["buckets"].values():
        for key, permissions in bucket["grants"].items():
            if key.endswith("-admin"):
                assert permissions == ["owner"] and config["keys"][key]["store"] == "/garage", f"{key}: owner alone, in /garage"
            else:
                assert "owner" not in permissions, f"{key}: a runtime key is never owner"
    assert config["layout"]["capacity"] == 120 * 1024 ** 3, "the data dataset's quota (TASK-065)"
    assert config["admin_url"] == "http://192.168.0.13:30190"
    assert {n: k["store"] for n, k in config["keys"].items()} == {"garage-selftest-a": "/garage-selftest", "garage-selftest-b": "/garage-selftest",
                                                                 "openproject-attachments": "/openproject", "penpot-assets": "/penpot",
                                                                 "penpot-assets-read": "/penpot",
                                                                 "doku-pg-backup": "/postgresql", "doku-pg-backup-read": "/postgresql",
                                                                 "k3s-etcd-snapshots": "/k3s"}, \
        "each key to its consumer's store path"

    # From here on a fake admin API on loopback: the committed file is checked above in the gate too.
    if os.environ.get("MERGE_GATE_NO_LOOPBACK") == "1":  # the merge gate's steps unit denies localhost (TASK-064)
        print("SKIPPED buckets against the fake admin API: no loopback in the merge gate's steps unit (CI runs it)")
        return
    garage = FakeGarage()
    server, url = serve(admin_handler(garage))
    stored = Path(tempfile.mkdtemp()) / "store.txt"
    buckets_tool.SECRETS = [sys.executable, "-c", f"import sys; open({str(stored)!r}, 'a').write(sys.argv[1] + '\\n' + sys.stdin.read())"]
    env = {"GARAGE_ADMIN_TOKEN": TOKEN, "GARAGE_ADMIN_URL": url}

    # The gates: a token before any request, the approval before any change.
    assert call(buckets_tool.cmd_plan, env={"GARAGE_ADMIN_URL": url, "GARAGE_ADMIN_TOKEN": ""})[0] == 1
    code, out = call(buckets_tool.cmd_apply, env=env)
    assert code == 1 and "GARAGE_APPLY_APPROVED=yes" in out and not garage.calls

    # First plan on an empty Garage: layout, eight keys, six buckets, their grants, the settings of the buckets that declare them; nothing changes.
    code, out = call(buckets_tool.cmd_plan, env=env)
    assert code == 2, out
    assert f"layout: would assign node {garage.node[:16]} to zone doku-lab with capacity 128.8 GB and apply layout version 1" in out
    assert out.count("would create") == 14 and out.count("would allow read, write\n") == 6, out
    assert "key k3s-etcd-snapshots: would create; its secret goes to /k3s as K3S_ETCD_SNAPSHOTS_ACCESS_KEY_ID and K3S_ETCD_SNAPSHOTS_SECRET_ACCESS_KEY" in out, out
    assert 'bucket openproject-attachments: would set the quota to {"maxSize": 21474836480, "maxObjects": null}' in out, out
    assert 'bucket openproject-attachments: would set the CORS rules to [{"AllowedOrigin": ["https://openproject.doku-lab.net"], ' \
           '"AllowedMethod": ["GET", "HEAD"], "MaxAgeSeconds": 3600}]' in out, out
    assert 'bucket doku-pg-backup: would set the quota to {"maxSize": 42949672960, "maxObjects": null}' in out, out
    assert 'bucket penpot-assets: would set the quota to {"maxSize": 21474836480, "maxObjects": null}' in out, out
    assert out.count("would set") == 4, "only the buckets that declare settings"
    assert "grant doku-pg-backup-read on doku-pg-backup: would allow read\n" in out and "owner" not in out, out
    assert "grant penpot-assets-read on penpot-assets: would allow read\n" in out, out
    assert "key doku-pg-backup: would create; its secret goes to /postgresql as DOKU_PG_BACKUP_ACCESS_KEY_ID and DOKU_PG_BACKUP_SECRET_ACCESS_KEY" in out, out
    assert not garage.keys and not garage.buckets and garage.layout["version"] == 0

    # Apply: everything created once, each secret to the store through stdin, never on the screen.
    code, out = call(buckets_tool.cmd_apply, env={**env, "GARAGE_APPLY_APPROVED": "yes"})
    assert code == 0 and "Garage matches services/garage/buckets.yaml" in out, out
    assert garage.layout["version"] == 1 and garage.layout["roles"][0]["capacity"] == 128849018880 and garage.layout["roles"][0]["zone"] == "doku-lab"
    names = {k["name"]: i for i, k in garage.keys.items()}
    assert set(names) == {"garage-selftest-a", "garage-selftest-b", "openproject-attachments", "penpot-assets", "penpot-assets-read",
                          "doku-pg-backup", "doku-pg-backup-read", "k3s-etcd-snapshots"}
    assert by_alias_grants(garage, "k3s-etcd-snapshots") == {names["k3s-etcd-snapshots"]: {"read": True, "write": True, "owner": False}}
    assert by_alias_grants(garage, "penpot-assets") == {names["penpot-assets"]: {"read": True, "write": True, "owner": False},
                                                       names["penpot-assets-read"]: {"read": True, "write": False, "owner": False}}
    by_alias = {b["aliases"][0]: b for b in garage.buckets.values()}
    for side in "ab":
        assert by_alias[f"garage-selftest-{side}"]["grants"] == {names[f"garage-selftest-{side}"]: {"read": True, "write": True, "owner": False}}
    assert by_alias["openproject-attachments"]["grants"] == {names["openproject-attachments"]: {"read": True, "write": True, "owner": False}}
    assert by_alias["openproject-attachments"]["quotas"] == {"maxSize": 21474836480, "maxObjects": None}
    assert by_alias["openproject-attachments"]["corsRules"] == [{"AllowedOrigin": ["https://openproject.doku-lab.net"],
                                                                "AllowedMethod": ["GET", "HEAD"], "MaxAgeSeconds": 3600, "ID": "rule-0"}]
    assert by_alias["doku-pg-backup"]["grants"] == {names["doku-pg-backup"]: {"read": True, "write": True, "owner": False},
                                                    names["doku-pg-backup-read"]: {"read": True, "write": False, "owner": False}}
    assert by_alias["doku-pg-backup"]["quotas"] == {"maxSize": 42949672960, "maxObjects": None} and not by_alias["doku-pg-backup"].get("corsRules")
    assert by_alias["penpot-assets"]["quotas"] == {"maxSize": 21474836480, "maxObjects": None} and not by_alias["penpot-assets"].get("corsRules")
    assert {u[0] for u in garage.updates} == {i for i, b in garage.buckets.items() if b["aliases"][0] in ("openproject-attachments", "doku-pg-backup", "penpot-assets")} \
        and len(garage.updates) == 3, "the three buckets with settings, once each"
    written = stored.read_text()
    for name, key in names.items():
        prefix = name.upper().replace("-", "_")
        assert f"{prefix}_ACCESS_KEY_ID={key}\n{prefix}_SECRET_ACCESS_KEY={garage.keys[key]['secret']}\n" in written
        assert garage.keys[key]["secret"] not in out, "a secret is never printed"
    assert written.count("/garage-selftest\n") == 2 and "/plane\n" not in written and "/garage\n" not in written
    assert written.count("/openproject\n") == 1 and written.count("/postgresql\n") == 2
    assert not {c for c in garage.calls if re.match(r"(Delete|Deny|Remove|Revert|Purge|UpdateKey$)", c)}, "never deletes or revokes"

    # Idempotent; what the file does not name is reported and left alone.
    calls = len(garage.calls)
    stranger = "GK" + "0" * 24
    garage.keys[stranger] = {"name": "someone-else", "secret": "x"}
    by_alias["garage-selftest-a"]["grants"][stranger] = {"read": True, "write": False, "owner": False}
    by_alias["garage-selftest-b"]["grants"][names["garage-selftest-b"]]["owner"] = True
    garage.buckets["f" * 64] = {"aliases": ["legacy"], "grants": {}}
    code, out = call(buckets_tool.cmd_plan, env=env)
    assert code == 0, out
    assert "bucket legacy: in Garage, not in the file (left alone)" in out and "key someone-else: in Garage, not in the file (left alone)" in out
    assert "grant someone-else on garage-selftest-a: has read beyond the file (left alone)" in out
    assert "grant garage-selftest-b on garage-selftest-b: has owner beyond the file (left alone)" in out
    assert all(c.startswith(("Get", "List")) for c in garage.calls[calls:]), "plan only reads"

    # Settings: a drift of a declared one is set back (only the drifted field is sent); undeclared ones are left alone.
    openproject_bucket = by_alias["openproject-attachments"]
    openproject_bucket["quotas"] = {"maxSize": 1, "maxObjects": None}
    plain_bucket = by_alias["garage-selftest-a"]
    plain_bucket["corsRules"] = [{"AllowedOrigin": ["https://x.doku-lab.net"], "AllowedMethod": ["GET"], "ID": "someone"}]
    plain_bucket["quotas"] = {"maxSize": 5, "maxObjects": None}
    code, out = call(buckets_tool.cmd_plan, env=env)
    assert code == 2 and "bucket openproject-attachments: would set the quota" in out and "CORS rules to" not in out, out
    assert "bucket garage-selftest-a: has CORS rules the file does not declare (left alone)" in out
    assert "bucket garage-selftest-a: has a quota" in out and "(left alone)" in out
    code, out = call(buckets_tool.cmd_apply, env={**env, "GARAGE_APPLY_APPROVED": "yes"})
    assert code == 0 and garage.updates[-1][1] == {"quotas": {"maxSize": 21474836480, "maxObjects": None}}, (out, garage.updates)
    assert plain_bucket["corsRules"][0]["ID"] == "someone" and plain_bucket["quotas"]["maxSize"] == 5, "never touched"
    openproject_bucket["corsRules"] = [dict(openproject_bucket["corsRules"][0], AllowedMethod=["GET", "HEAD", "PUT"])]
    code, out = call(buckets_tool.cmd_apply, env={**env, "GARAGE_APPLY_APPROVED": "yes"})
    assert code == 0 and set(garage.updates[-1][1]) == {"corsRules"} and openproject_bucket["corsRules"][0]["AllowedMethod"] == ["GET", "HEAD"], out
    del plain_bucket["corsRules"], plain_bucket["quotas"]

    # What a bucket holds is said beside its quota when it is at it (every write fails) or close to it (TASK-070).
    by_alias["doku-pg-backup"]["bytes"] = 45 * 2 ** 30
    code, out = call(buckets_tool.cmd_plan, env=env)
    assert code == 0 and "WARNING bucket doku-pg-backup: holds 45.0 GiB, at or above its quota of 40.0 GiB" in out, out
    by_alias["doku-pg-backup"]["bytes"] = 35 * 2 ** 30
    code, out = call(buckets_tool.cmd_plan, env=env)
    assert code == 0 and "bucket doku-pg-backup: holds 35.0 GiB, 88 % of its quota of 40.0 GiB" in out and "WARNING" not in out, out
    by_alias["doku-pg-backup"]["bytes"] = 0
    assert "holds" not in call(buckets_tool.cmd_plan, env=env)[1]

    # A layout that exists is never changed; staged changes and two keys of one name stop the script.
    garage.layout["roles"][0]["capacity"] = 10
    code, out = call(buckets_tool.cmd_plan, env=env)
    assert code == 0 and "left alone: a layout change is manual" in out
    garage.layout["stagedRoleChanges"] = [{"id": garage.node, "remove": True}]
    assert "staged layout changes" in call(buckets_tool.cmd_plan, env=env)[1]
    garage.layout["stagedRoleChanges"] = []
    garage.keys["GK" + "1" * 24] = {"name": "garage-selftest-a", "secret": "y"}
    code, out = call(buckets_tool.cmd_plan, env=env)
    assert code == 1 and "2 keys in Garage have this name" in out
    del garage.keys["GK" + "1" * 24]

    # A grant missing on an existing bucket is added, nothing else.
    del by_alias["garage-selftest-a"]["grants"][names["garage-selftest-a"]]
    code, out = call(buckets_tool.cmd_plan, env=env)
    assert code == 2 and "grant garage-selftest-a on garage-selftest-a: would allow read, write" in out and "would create" not in out

    # store-key writes an existing key's secret again, from GetKeyInfo with showSecretKey.
    stored.write_text("")
    code, out = call(buckets_tool.cmd_store_key, ["garage-selftest-b"], env=env)
    assert code == 0 and stored.read_text().endswith(f"GARAGE_SELFTEST_B_SECRET_ACCESS_KEY={garage.keys[names['garage-selftest-b']]['secret']}\n")
    assert garage.keys[names["garage-selftest-b"]]["secret"] not in out

    # A failed store write after a key was created says how to recover, without the secret.
    # The store's own message is passed on (#823), so the operator sees why, not only an exit code.
    buckets_tool.SECRETS = [sys.executable, "-c",
                            "import sys; sys.stdin.read(); print('error: the store refused the write: no access to garage', file=sys.stderr); sys.exit(3)"]
    fresh = FakeGarage()
    fresh_server, fresh_url = serve(admin_handler(fresh))
    code, out = call(buckets_tool.cmd_apply, env={**env, "GARAGE_ADMIN_URL": fresh_url, "GARAGE_APPLY_APPROVED": "yes"})
    assert code == 1 and "store-key garage-selftest-a" in out and not any(k["secret"] in out for k in fresh.keys.values()), out
    assert out.index("error: the store refused the write: no access to garage\n") < out.index("garage-buckets: key garage-selftest-a"), out
    fresh_server.shutdown()

    # The file is checked before anything is sent.
    bad = Path(tempfile.mkdtemp()) / "buckets.yaml"
    bad.write_text(yaml.safe_dump({"admin_url": url, "layout": {"zone": "z", "capacity": 1}, "keys": {"k": {"store": "garage"}},
                                   "buckets": {"B": {"grants": {"nobody": ["read", "delete"]}}}}))
    code, out = call(lambda _: buckets_tool.load(bad))
    assert code == 1 and all(text in out for text in ("store must be", "not a valid bucket name", "not in keys", "permissions are")), out
    bad.write_text(yaml.safe_dump({"admin_url": url, "layout": {"zone": "z", "capacity": 1}, "keys": {"k": {"store": "/k"}},
                                   "buckets": {"b-one": {"grants": {"k": ["read"]}, "quota": {"max_size": -1}, "website": True,
                                                         "cors": [{"origins": ["https://*.doku-lab.net", "http://x"], "methods": ["GET", "PATCH"]}]}}}))
    code, out = call(lambda _: buckets_tool.load(bad))
    assert code == 1 and all(text in out for text in ("quota is max_size", "unknown settings", "exact https origins", "cors methods are")), out

    # A wrong token is an error message, not a traceback.
    wrong = subprocess.run([sys.executable, str(ROOT / "scripts/garage-buckets.py"), "plan"], capture_output=True, text=True,
                           env={**os.environ, **env, "GARAGE_ADMIN_TOKEN": "wrong"})
    assert wrong.returncode == 1 and "GetClusterLayout: HTTP 403 Forbidden" in wrong.stderr and "Traceback" not in wrong.stderr, wrong.stderr
    server.shutdown()
    source = (ROOT / "scripts/garage-buckets.py").read_text()
    refused = subprocess.run(["make", "--no-print-directory", "garage-buckets-apply"], cwd=ROOT, capture_output=True, text=True,
                             env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "TMPDIR": os.environ["TMPDIR"]})
    assert refused.returncode != 0 and "GARAGE_APPLY_APPROVED=yes" in refused.stderr, "the Make target is gated too"
    used = set(re.findall(r'call\("([A-Za-z]+)"', source))
    assert used == {"GetClusterLayout", "GetClusterStatus", "ListBuckets", "ListKeys", "GetBucketInfo", "GetKeyInfo", "UpdateClusterLayout",
                    "ApplyClusterLayout", "CreateKey", "CreateBucket", "AllowBucketKey", "UpdateBucket"}, used


# ------------------------------------------------------------------------------------------------- fake S3 server

class FakeS3:
    """An in-memory S3 that checks each request's Signature V4 and the key's grants, like Garage."""

    def __init__(self, keys, grants):
        self.keys, self.grants = keys, grants  # access key -> secret; access key -> set of buckets
        self.objects, self.uploads = {}, {}
        self.denial = "AccessDenied"  # the S3 error code of a refusal; None: a bare 403 as a proxy would give
        self.listed = {}  # access key -> buckets ListBuckets shows instead of its grants

    def authorize(self, handler, method, path, query, body):
        header = handler.headers.get("Authorization", "")
        found = re.fullmatch(r"AWS4-HMAC-SHA256 Credential=([^/]+)/(\d{8})/([^/]+)/s3/aws4_request, SignedHeaders=([^,]+), Signature=([0-9a-f]{64})", header)
        if not found:
            return None
        access, _, region, signed, _ = found.groups()
        if access not in self.keys or handler.headers["x-amz-content-sha256"] != hashlib.sha256(body).hexdigest():
            return None
        now = datetime.datetime.strptime(handler.headers["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=datetime.timezone.utc)
        headers = {name: handler.headers[name] for name in signed.split(";")}
        expected = selftest.authorization(method, handler.headers["host"], urllib.parse.unquote(path), query, headers,
                                          handler.headers["x-amz-content-sha256"], access, self.keys[access], region, now)
        return access if expected == header else None


def s3_handler(s3):
    class Handler(BaseHTTPRequestHandler):
        def answer(self, method):
            parts = urllib.parse.urlsplit(self.path)
            query = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            access = s3.authorize(self, method, parts.path, query, body)
            if not access:
                return self.error(403, "SignatureDoesNotMatch")
            path = urllib.parse.unquote(parts.path).lstrip("/")
            bucket, _, key = path.partition("/")
            if not bucket:
                names = "".join(f"<Bucket><Name>{b}</Name></Bucket>" for b in sorted(s3.listed.get(access, s3.grants[access])))
                return self.reply(200, f"<ListAllMyBucketsResult><Buckets>{names}</Buckets></ListAllMyBucketsResult>".encode())
            if bucket not in s3.grants[access]:
                return self.error(403, s3.denial) if s3.denial else self.reply(403, b"Forbidden")
            store = s3.objects.setdefault(bucket, {})
            if method == "PUT" and "uploadId" in query:
                s3.uploads[query["uploadId"]][int(query["partNumber"])] = body
                return self.reply(200, b"", {"ETag": f'"{hashlib.md5(body).hexdigest()}"'})
            if method == "PUT":
                if "content-md5" in self.headers and __import__("base64").b64decode(self.headers["content-md5"]) != hashlib.md5(body).digest():
                    return self.error(400, "BadDigest")
                store[key] = body
                return self.reply(200, b"", {"ETag": f'"{hashlib.md5(body).hexdigest()}"'})
            if method == "POST" and "uploads" in query:
                upload = uuid.uuid4().hex
                s3.uploads[upload] = {}
                return self.reply(200, f"<InitiateMultipartUploadResult><UploadId>{upload}</UploadId></InitiateMultipartUploadResult>".encode())
            if method == "POST" and "uploadId" in query:
                parts_sent = s3.uploads.pop(query["uploadId"])
                store[key] = b"".join(parts_sent[n] for n in sorted(parts_sent))
                return self.reply(200, b"<CompleteMultipartUploadResult/>")
            if method == "GET" and not key:
                listed = "".join(f"<Contents><Key>{k}</Key></Contents>" for k in sorted(store) if k.startswith(query.get("prefix", "")))
                return self.reply(200, f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">{listed}</ListBucketResult>'.encode())
            if method == "GET":
                return self.reply(200, store[key]) if key in store else self.error(404, "NoSuchKey")
            if method == "DELETE" and "uploadId" in query:
                s3.uploads.pop(query["uploadId"], None)
                return self.reply(204, b"")
            if method == "DELETE":
                store.pop(key, None)
                return self.reply(204, b"")
            return self.error(400, "NotImplemented")

        def error(self, status, code):
            self.reply(status, f"<Error><Code>{code}</Code><Message>{code}</Message></Error>".encode())

        def reply(self, status, data, headers=None):
            self.send_response(status)
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.answer("GET")

        def do_PUT(self):
            self.answer("PUT")

        def do_POST(self):
            self.answer("POST")

        def do_DELETE(self):
            self.answer("DELETE")

        def log_message(self, *_):
            pass
    return Handler


def signature():
    """AWS's published example for Signature V4 on S3 ("GET Object", examplebucket, 2013-05-24). Its documentation
    key is assembled here so that the repository's secret scanner keeps flagging real-looking keys."""
    example_key = "AKIA" + "IOSFODNN7EXAMPLE"
    headers = {"host": "examplebucket.s3.amazonaws.com", "range": "bytes=0-9", "x-amz-date": "20130524T000000Z",
               "x-amz-content-sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"}
    header = selftest.authorization("GET", "examplebucket.s3.amazonaws.com", "/test.txt", {}, headers, headers["x-amz-content-sha256"],
                                    example_key, "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "us-east-1",
                                    datetime.datetime(2013, 5, 24, tzinfo=datetime.timezone.utc))
    assert header == (f"AWS4-HMAC-SHA256 Credential={example_key}/20130524/us-east-1/s3/aws4_request, "
                      "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, "
                      "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"), header


def selftests():
    keys = {"GKa": "secret-a", "GKb": "secret-b"}
    env = {"GARAGE_SELFTEST_A_ACCESS_KEY_ID": "GKa", "GARAGE_SELFTEST_A_SECRET_ACCESS_KEY": "secret-a",
           "GARAGE_SELFTEST_B_ACCESS_KEY_ID": "GKb", "GARAGE_SELFTEST_B_SECRET_ACCESS_KEY": "secret-b", "GARAGE_S3_REGION": "garage"}
    script = [sys.executable, str(ROOT / "scripts/garage-selftest.py")]
    base = {k: v for k, v in os.environ.items() if not k.startswith("GARAGE_")}

    missing = subprocess.run(script, capture_output=True, text=True, env=base)
    assert missing.returncode == 2 and "store path /garage-selftest" in missing.stderr
    assert selftest.refused(lambda: (_ for _ in ()).throw(ConnectionRefusedError("refused")))[0] is False
    assert selftest.BUCKETS == {"a": "garage-selftest-a", "b": "garage-selftest-b"}
    assert set(selftest.BUCKETS.values()) <= set(yaml.safe_load((ROOT / "services/garage/buckets.yaml").read_text())["buckets"])

    # From here on a fake S3 on loopback.
    if os.environ.get("MERGE_GATE_NO_LOOPBACK") == "1":  # the merge gate's steps unit denies localhost (TASK-064)
        print("SKIPPED selftests against the fake S3: no loopback in the merge gate's steps unit (CI runs it)")
        return
    # Scoped keys: every check passes, and nothing is left in the buckets.
    s3 = FakeS3(keys, {"GKa": {"garage-selftest-a"}, "GKb": {"garage-selftest-b"}})
    server, url = serve(s3_handler(s3))
    result = subprocess.run(script, capture_output=True, text=True, env={**base, **env, "GARAGE_S3_URL": url}, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("PASS") == 14 and "FAIL" not in result.stdout and "14 of 14 checks passed" in result.stdout, result.stdout
    assert not any(s3.objects.values()) and not s3.uploads, "the run cleans up after itself"
    assert "secret-a" not in result.stdout + result.stderr

    # A key that reaches the other consumer's bucket fails the run.
    s3.grants["GKa"].add("garage-selftest-b")
    result = subprocess.run(script, capture_output=True, text=True, env={**base, **env, "GARAGE_S3_URL": url}, timeout=120)
    assert result.returncode == 1 and "FAIL  key A cannot write bucket B (accepted)" in result.stdout and "FAIL  key A sees its own bucket and not bucket B" in result.stdout, result.stdout
    assert not any(s3.objects.values()), "even the object a leaking key wrote is deleted"
    s3.grants["GKa"].discard("garage-selftest-b")

    # Only AccessDenied proves the permission check: another 403 (a bad signature, a proxy's page) does not.
    for denial, shown in (("SignatureDoesNotMatch", "HTTP 403 SignatureDoesNotMatch"), ("InvalidAccessKeyId", "HTTP 403 InvalidAccessKeyId"),
                          (None, "HTTP 403 without an S3 error code")):
        s3.denial = denial
        result = subprocess.run(script, capture_output=True, text=True, env={**base, **env, "GARAGE_S3_URL": url}, timeout=120)
        assert result.returncode == 1 and f"FAIL  key A cannot write bucket B ({shown})" in result.stdout, result.stdout
        assert result.stdout.count("FAIL  key") == 6, result.stdout
    s3.denial = "AccessDenied"
    # A key that does not see its own bucket fails the listing check.
    s3.listed["GKb"] = set()
    result = subprocess.run(script, capture_output=True, text=True, env={**base, **env, "GARAGE_S3_URL": url}, timeout=120)
    assert result.returncode == 1 and "FAIL  key B sees its own bucket and not bucket A (ListBuckets: nothing)" in result.stdout, result.stdout
    s3.listed.clear()
    # A connection error during a refusal check is a failure of that check, not a pass.

    # A wrong secret is refused by the server's signature check: the run fails, without a traceback, and cleans nothing it did not create.
    result = subprocess.run(script, capture_output=True, text=True, env={**base, **env, "GARAGE_SELFTEST_A_SECRET_ACCESS_KEY": "wrong", "GARAGE_S3_URL": url}, timeout=120)
    assert result.returncode == 1 and "FAIL  S3 requests (HTTP 403 SignatureDoesNotMatch" in result.stdout and "Traceback" not in result.stderr, result.stdout + result.stderr
    server.shutdown()


def main():
    signature()
    buckets()
    selftests()
    print("PASS: garage-buckets.py plans and applies layout, keys, buckets, grants and declared bucket settings (quota, CORS) on a fake admin API v2 (never deletes or "
          "revokes, secrets to the store only, idempotent); garage-selftest.py signs as AWS's reference and passes all 14 checks "
          "on a fake S3, failing when a key reaches the other bucket")


if __name__ == "__main__":
    main()
