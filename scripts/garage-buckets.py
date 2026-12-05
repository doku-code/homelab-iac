#!/usr/bin/env python3
"""Garage's layout, buckets and access keys from services/garage/buckets.yaml, through its admin API v2 (TASK-068).

  plan               what would change; exit 2 when something would, 0 when Garage matches the file
  apply              make it so (GARAGE_APPLY_APPROVED=yes): the node's layout on first run, then keys, buckets,
                     grants and bucket quotas; a new key's secret goes to its store path through scripts/secrets.py
                     set (stdin)
  store-key <key>    write an existing key's secret to its store path again (after a failed write, or a new store)

Never deletes a bucket or a key, never revokes a permission, never changes a layout that exists: those are listed
as "left alone" and done by hand (docs/guides/garage.md). Secrets are never printed.
Environment: GARAGE_ADMIN_TOKEN (store path /garage), GARAGE_ADMIN_URL (optional, overrides the file's admin_url).
API reference: docs/reference/external/garage-v2-admin-api.md (Garage v2.6.0).
"""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "services/garage/buckets.yaml"
SECRETS = [sys.executable, str(ROOT / "scripts/secrets.py"), "set"]
PERMISSIONS = ("read", "write", "owner")
BUCKET_NAME = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")  # S3 bucket naming rules, as Garage checks them
KEY_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
STORE_PATH = re.compile(r"/[a-z0-9-]+")


class GarageError(RuntimeError):
    pass


def die(message, code=1):
    print(f"garage-buckets: {message}", file=sys.stderr)
    sys.exit(code)


class Admin:
    """Garage's admin API v2: GET /v2/<Endpoint>?query, or POST with a JSON body; bearer token."""

    def __init__(self, url, token, timeout=30):
        self.url, self.token, self.timeout = url.rstrip("/"), token, timeout

    def call(self, endpoint, query=None, body=None):
        url = f"{self.url}/v2/{endpoint}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(url, data=data, method="GET" if body is None else "POST",
                                         headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                text = response.read()
        except urllib.error.HTTPError as error:
            try:
                detail = json.loads(error.read() or b"{}")
            except ValueError:
                detail = {}
            raise GarageError(f"{endpoint}: HTTP {error.code} {detail.get('code', '')}: {detail.get('message', error.reason)}") from None
        except urllib.error.URLError as error:
            raise GarageError(f"{endpoint}: {error.reason}") from None
        return json.loads(text) if text.strip() else {}


def load(path=CONFIG):
    """The file, checked: names, store paths, permissions, grants to known keys."""
    config = yaml.safe_load(Path(path).read_text())
    problems = []
    if set(config) - {"admin_url", "layout", "keys", "buckets"}:
        problems.append(f"unknown sections {sorted(set(config) - {'admin_url', 'layout', 'keys', 'buckets'})}")
    layout = config.get("layout") or {}
    if not isinstance(layout.get("capacity"), int) or layout["capacity"] <= 0 or not str(layout.get("zone") or "").strip():
        problems.append("layout needs a zone and a capacity in bytes")
    keys, buckets = config.get("keys") or {}, config.get("buckets") or {}
    for name, key in keys.items():
        if not KEY_NAME.fullmatch(name):
            problems.append(f"key {name}: lower-case letters, digits and '-' only")
        if not STORE_PATH.fullmatch(str((key or {}).get("store"))):
            problems.append(f"key {name}: store must be a store path such as /plane")
    for name, bucket in buckets.items():
        if not BUCKET_NAME.fullmatch(name) or ".." in name:
            problems.append(f"bucket {name}: not a valid bucket name")
        if set(bucket or {}) - {"grants", "quota"}:
            problems.append(f"bucket {name}: unknown settings {sorted(set(bucket) - {'grants', 'quota'})}")
        quota = (bucket or {}).get("quota")
        if quota is not None and (set(quota) != {"max_size"} or not isinstance(quota["max_size"], int)
                                  or isinstance(quota["max_size"], bool) or quota["max_size"] <= 0):
            problems.append(f"bucket {name}: quota is {{max_size: <bytes>}}, a positive whole number")
        for key, permissions in ((bucket or {}).get("grants") or {}).items():
            if key not in keys:
                problems.append(f"bucket {name}: grant to {key}, which is not in keys")
            if not permissions or set(permissions) - set(PERMISSIONS):
                problems.append(f"bucket {name}: grant to {key}: permissions are some of {', '.join(PERMISSIONS)}")
    if problems:
        die(f"{Path(path).name}: " + "; ".join(problems))
    return config


def prefix(key):
    return re.sub(r"[^A-Z0-9]+", "_", key.upper())


def secret_lines(key, access_key_id, secret):
    return f"{prefix(key)}_ACCESS_KEY_ID={access_key_id}\n{prefix(key)}_SECRET_ACCESS_KEY={secret}\n"


def store_secret(store, key, access_key_id, secret):
    """The key's identifier and secret to its store path through stdin; nothing is printed."""
    result = subprocess.run([*SECRETS, store], input=secret_lines(key, access_key_id, secret), text=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if result.returncode != 0:
        die(f"key {key}: created in Garage, but its secret was not written to {store} (scripts/secrets.py exit "
            f"{result.returncode}); fix the store, then run: scripts/garage-buckets.py store-key {key}")


def state(admin):
    """What Garage holds: layout, nodes, buckets by alias, keys by name, grants per bucket."""
    layout = admin.call("GetClusterLayout")
    status = admin.call("GetClusterStatus")
    if not layout.get("roles"):
        # Without a layout Garage answers every table read with HTTP 500 "Layout not ready" (observed on v2.6.0,
        # 2026-12-05): nothing can exist yet, so there is nothing to list.
        return {"layout": layout, "nodes": status.get("nodes", []), "buckets": {}, "keys": {}, "grants": {}, "quotas": {},
                "usage": {}}
    buckets = {}
    for item in admin.call("ListBuckets"):
        for alias in item.get("globalAliases", []):
            buckets[alias] = item["id"]
    keys = {}
    for item in admin.call("ListKeys"):
        keys.setdefault(item["name"], []).append(item["id"])
    grants, quotas, usage = {}, {}, {}
    for alias, bucket_id in buckets.items():
        info = admin.call("GetBucketInfo", {"id": bucket_id})
        grants[alias] = {k["accessKeyId"]: {p for p in PERMISSIONS if k["permissions"].get(p)} for k in info.get("keys", [])}
        quotas[alias] = info.get("quotas") or {}
        # GetBucketInfo's "bytes": the objects' total size, what the size quota is measured against (v2.6.0 OpenAPI).
        usage[alias] = int(info.get("bytes") or 0)
    return {"layout": layout, "nodes": status.get("nodes", []), "buckets": buckets, "keys": keys, "grants": grants,
            "quotas": quotas, "usage": usage}


def plan(config, current):
    """Prints the plan; returns the actions, in the order apply runs them."""
    actions, notes = [], []
    layout, wanted = current["layout"], config["layout"]
    if layout.get("stagedRoleChanges"):
        die("Garage has staged layout changes nobody applied; review them (garage layout show) before running this")
    if not layout.get("roles"):
        nodes = current["nodes"]
        if len(nodes) != 1:
            die(f"no layout yet and {len(nodes)} nodes known: this file describes a single node")
        node = nodes[0]["id"]
        actions.append(("layout", node, wanted["zone"], wanted["capacity"], layout.get("version", 0) + 1))
        print(f"layout: would assign node {node[:16]} to zone {wanted['zone']} with capacity {wanted['capacity'] / 1e9:.1f} GB "
              f"and apply layout version {layout.get('version', 0) + 1}")
    else:
        for role in layout["roles"]:
            if (role.get("zone"), role.get("capacity")) != (wanted["zone"], wanted["capacity"]):
                notes.append(f"layout: node {role['id'][:16]} has zone {role.get('zone')} and capacity {role.get('capacity')}, "
                             f"the file says {wanted['zone']} and {wanted['capacity']} (left alone: a layout change is manual)")
    for name, ids in sorted(current["keys"].items()):
        if len(ids) > 1 and name in config["keys"]:
            die(f"key {name}: {len(ids)} keys in Garage have this name; keep one (by hand) before running this")
    for name, key in config["keys"].items():
        if name not in current["keys"]:
            actions.append(("key", name, key["store"]))
            print(f"key {name}: would create; its secret goes to {key['store']} as {prefix(name)}_ACCESS_KEY_ID and {prefix(name)}_SECRET_ACCESS_KEY")
    for name in config["buckets"]:
        if name not in current["buckets"]:
            actions.append(("bucket", name))
            print(f"bucket {name}: would create")
    key_names = {ids[0]: name for name, ids in current["keys"].items()}
    for name, bucket in config["buckets"].items():
        have = current["grants"].get(name, {})
        for key, permissions in bucket.get("grants", {}).items():
            key_id = (current["keys"].get(key) or [None])[0]
            missing = set(permissions) - have.get(key_id, set())
            if missing:
                ordered = [p for p in PERMISSIONS if p in missing]
                actions.append(("grant", name, key, ordered))
                print(f"grant {key} on {name}: would allow {', '.join(ordered)}")
        for key_id, permissions in sorted(have.items()):
            key = key_names.get(key_id, key_id)
            extra = permissions - set(bucket.get("grants", {}).get(key, []))
            if extra:
                notes.append(f"grant {key} on {name}: has {', '.join(p for p in PERMISSIONS if p in extra)} beyond the file (left alone)")
    # Quotas: set where the file gives one and Garage holds another (or none); a quota the file does not give is left
    # alone. Garage refuses writes beyond it, so a consumer that runs away cannot fill the others' space; a full quota
    # also stops that consumer (for pgBackRest: backups and WAL pushes, and expire runs only after a successful
    # backup), so the plan shows what each bucket holds and warns when a quota is below it or close to it.
    for name, bucket in config["buckets"].items():
        wanted = (bucket.get("quota") or {}).get("max_size")
        have = current["quotas"].get(name, {})
        used = current.get("usage", {}).get(name)
        held = f"; holds {used / 2 ** 30:.1f} GiB" if used is not None else ""
        if wanted is not None and have.get("maxSize") != wanted:
            actions.append(("quota", name, wanted))
            was = f"{have['maxSize'] / 2 ** 30:.1f} GiB" if have.get("maxSize") else "none"
            print(f"bucket {name}: would set its size quota to {wanted / 2 ** 30:.1f} GiB ({wanted} bytes; now {was}{held})")
        if wanted is not None and used is not None and used >= wanted:
            notes.append(f"WARNING bucket {name}: holds {used / 2 ** 30:.1f} GiB, at or above its quota of {wanted / 2 ** 30:.1f} "
                         "GiB: every write to it fails until it shrinks or the quota grows")
        elif wanted is not None and used is not None and used > 0.8 * wanted:
            notes.append(f"bucket {name}: holds {used / 2 ** 30:.1f} GiB, {100 * used / wanted:.0f} % of its quota of "
                         f"{wanted / 2 ** 30:.1f} GiB")
        if wanted is None and have.get("maxSize"):
            notes.append(f"bucket {name}: has a size quota of {have['maxSize']} bytes the file does not give (left alone)")
    for name in sorted(set(current["buckets"]) - set(config["buckets"])):
        notes.append(f"bucket {name}: in Garage, not in the file (left alone)")
    for name in sorted(set(current["keys"]) - set(config["keys"])):
        notes.append(f"key {name}: in Garage, not in the file (left alone)")
    for note in notes:
        print(note)
    if not actions:
        print("Garage matches services/garage/buckets.yaml")
    return actions


def execute(admin, config, actions):
    """Runs the actions; names are resolved to identifiers as they are created."""
    current = state(admin)
    buckets = dict(current["buckets"])
    keys = {name: ids[0] for name, ids in current["keys"].items()}
    for action in actions:
        if action[0] == "layout":
            _, node, zone, capacity, version = action
            admin.call("UpdateClusterLayout", body={"roles": [{"id": node, "zone": zone, "capacity": capacity, "tags": []}]})
            admin.call("ApplyClusterLayout", body={"version": version})
            print(f"layout: version {version} applied")
        elif action[0] == "key":
            _, name, store = action
            created = admin.call("CreateKey", body={"name": name})
            keys[name] = created["accessKeyId"]
            store_secret(store, name, created["accessKeyId"], created["secretAccessKey"])
            print(f"key {name}: created; secret written to {store}")
        elif action[0] == "bucket":
            _, name = action
            buckets[name] = admin.call("CreateBucket", body={"globalAlias": name})["id"]
            print(f"bucket {name}: created")
        elif action[0] == "grant":
            _, bucket, key, permissions = action
            admin.call("AllowBucketKey", body={"bucketId": buckets[bucket], "accessKeyId": keys[key],
                                                "permissions": {p: True for p in permissions}})
            print(f"grant {key} on {bucket}: allowed {', '.join(permissions)}")
        elif action[0] == "quota":
            _, bucket, max_size = action
            # Both values must be sent (an absent one means none): an object-count quota set by hand is kept.
            objects = (current["quotas"].get(bucket) or {}).get("maxObjects")
            admin.call("UpdateBucket", {"id": buckets[bucket]}, {"quotas": {"maxSize": max_size, "maxObjects": objects}})
            print(f"bucket {bucket}: size quota set to {max_size} bytes")


def connect(config):
    token = os.environ.get("GARAGE_ADMIN_TOKEN")
    if not token:
        die("set GARAGE_ADMIN_TOKEN in the environment (scripts/secrets.py run /garage -- …)")
    return Admin(os.environ.get("GARAGE_ADMIN_URL") or config["admin_url"], token)


def cmd_plan(args):
    config = load()
    actions = plan(config, state(connect(config)))
    sys.exit(2 if actions else 0)


def cmd_apply(args):
    if os.environ.get("GARAGE_APPLY_APPROVED") != "yes":
        die("read the plan first, then approve with GARAGE_APPLY_APPROVED=yes")
    config = load()
    admin = connect(config)
    actions = plan(config, state(admin))
    execute(admin, config, actions)
    print("after apply:")
    left = plan(config, state(admin))
    sys.exit(1 if left else 0)


def cmd_store_key(args):
    if len(args) != 1:
        die("usage: garage-buckets.py store-key <key>")
    config = load()
    (name,) = args
    if name not in config["keys"]:
        die(f"key {name}: not in services/garage/buckets.yaml")
    admin = connect(config)
    ids = [item["id"] for item in admin.call("ListKeys") if item["name"] == name]
    if len(ids) != 1:
        die(f"key {name}: {len(ids)} keys in Garage have this name")
    info = admin.call("GetKeyInfo", {"id": ids[0], "showSecretKey": "true"})
    store_secret(config["keys"][name]["store"], name, info["accessKeyId"], info["secretAccessKey"])
    print(f"key {name}: secret written to {config['keys'][name]['store']}")


if __name__ == "__main__":
    commands = {"plan": cmd_plan, "apply": cmd_apply, "store-key": cmd_store_key}
    if len(sys.argv) < 2 or sys.argv[1] not in commands:
        die("usage: garage-buckets.py plan | apply | store-key <key>")
    try:
        commands[sys.argv[1]](sys.argv[2:])
    except GarageError as error:
        die(str(error))
