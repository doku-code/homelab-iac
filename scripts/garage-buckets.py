#!/usr/bin/env python3
"""Garage's layout, buckets and access keys from services/garage/buckets.yaml, through its admin API v2 (TASK-068).

  plan               what would change; exit 2 when something would, 0 when Garage matches the file
  apply              make it so (GARAGE_APPLY_APPROVED=yes): the node's layout on first run, then keys, buckets,
                     grants; a new key's secret goes to its store path through scripts/secrets.py set (stdin)
  store-key <key>    write an existing key's secret to its store path again (after a failed write, or a new store)

A bucket that declares `quota` or `cors` gets exactly that setting through UpdateBucket (TASK-092); a bucket that
declares neither is never updated, whatever Garage holds for it.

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
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import http_json  # noqa: E402 - the scripts' HTTP client and redirect rule (scripts/http_json.py)

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "services/garage/buckets.yaml"
SECRETS = [sys.executable, str(ROOT / "scripts/secrets.py"), "set"]
PERMISSIONS = ("read", "write", "owner")
CORS_METHODS = ("GET", "HEAD", "PUT", "POST", "DELETE")
CORS_ORIGIN = re.compile(r"https://[a-z0-9.-]+")  # one exact origin: scheme and host, no wildcard, no path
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
        try:
            answer = http_json.request("GET" if body is None else "POST", url, body=body, auth=f"Bearer {self.token}",
                                       accept=None, timeout=self.timeout, headers={"Content-Type": "application/json"})
        except urllib.error.URLError as error:
            raise GarageError(f"{endpoint}: {error.reason}") from None
        if answer.status >= 400:
            detail = answer.json(empty={}, invalid="none")
            detail = detail if isinstance(detail, dict) else {}
            raise GarageError(f"{endpoint}: HTTP {answer.status} {detail.get('code', '')}: {detail.get('message', answer.reason)}")
        return answer.json(empty={}, invalid="raise")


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
            problems.append(f"key {name}: store must be a store path such as /openproject")
    for name, bucket in buckets.items():
        if not BUCKET_NAME.fullmatch(name) or ".." in name:
            problems.append(f"bucket {name}: not a valid bucket name")
        for key, permissions in ((bucket or {}).get("grants") or {}).items():
            if key not in keys:
                problems.append(f"bucket {name}: grant to {key}, which is not in keys")
            if not permissions or set(permissions) - set(PERMISSIONS):
                problems.append(f"bucket {name}: grant to {key}: permissions are some of {', '.join(PERMISSIONS)}")
        bucket = bucket or {}
        if set(bucket) - {"grants", "quota", "cors"}:
            problems.append(f"bucket {name}: unknown settings {sorted(set(bucket) - {'grants', 'quota', 'cors'})}")
        if "quota" in bucket:
            quota = bucket["quota"] or {}
            if set(quota) - {"max_size", "max_objects"} or not quota or not all(
                    isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in quota.values()):
                problems.append(f"bucket {name}: quota is max_size (bytes) and/or max_objects, positive integers")
        for rule in bucket.get("cors", []) if "cors" in bucket else []:
            rule = rule or {}
            if set(rule) - {"origins", "methods", "headers", "expose", "max_age"}:
                problems.append(f"bucket {name}: cors rule with unknown fields {sorted(set(rule) - {'origins', 'methods', 'headers', 'expose', 'max_age'})}")
            if not rule.get("origins") or not all(CORS_ORIGIN.fullmatch(str(o)) for o in rule["origins"]):
                problems.append(f"bucket {name}: cors origins are exact https origins (https://host)")
            if not rule.get("methods") or set(rule["methods"]) - set(CORS_METHODS):
                problems.append(f"bucket {name}: cors methods are some of {', '.join(CORS_METHODS)}")
            if "max_age" in rule and not (isinstance(rule["max_age"], int) and rule["max_age"] >= 0):
                problems.append(f"bucket {name}: cors max_age is seconds")
        if "cors" in bucket and not bucket["cors"]:
            problems.append(f"bucket {name}: cors is a list of rules")
    if problems:
        die(f"{Path(path).name}: " + "; ".join(problems))
    return config


def prefix(key):
    return re.sub(r"[^A-Z0-9]+", "_", key.upper())


def secret_lines(key, access_key_id, secret):
    return f"{prefix(key)}_ACCESS_KEY_ID={access_key_id}\n{prefix(key)}_SECRET_ACCESS_KEY={secret}\n"


def store_secret(store, key, access_key_id, secret):
    """The key's identifier and secret to its store path through stdin; nothing of ours is printed. The store's own
    messages are passed on (#823: they never carry a value, doku_secrets.SecretsError), so a failure says why."""
    result = subprocess.run([*SECRETS, store], input=secret_lines(key, access_key_id, secret), text=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if result.stderr:
        sys.stderr.write(result.stderr if result.stderr.endswith("\n") else result.stderr + "\n")
    if result.returncode != 0:
        die(f"key {key}: created in Garage, but its secret was not written to {store} (scripts/secrets.py exit "
            f"{result.returncode}); fix the store, then run: scripts/garage-buckets.py store-key {key}")


def wanted_quotas(bucket):
    """The file's quota in the API's shape (both values: UpdateBucket replaces the pair)."""
    quota = bucket["quota"]
    return {"maxSize": quota.get("max_size"), "maxObjects": quota.get("max_objects")}


def cors_rule(rule):
    """A CORS rule in one comparable shape: the API's field names, sorted lists, no ID, nothing empty."""
    fields = {"AllowedOrigin": rule.get("AllowedOrigin"), "AllowedMethod": rule.get("AllowedMethod"),
              "AllowedHeader": rule.get("AllowedHeader"), "ExposeHeader": rule.get("ExposeHeader")}
    shaped = {k: sorted(v) for k, v in fields.items() if v}
    if rule.get("MaxAgeSeconds") is not None:
        shaped["MaxAgeSeconds"] = int(rule["MaxAgeSeconds"])
    return shaped


def wanted_cors(bucket):
    """The file's CORS rules in the API's shape (cors.Rule of the v2.6.0 OpenAPI document)."""
    return [cors_rule({"AllowedOrigin": r["origins"], "AllowedMethod": r["methods"], "AllowedHeader": r.get("headers"),
                       "ExposeHeader": r.get("expose"), "MaxAgeSeconds": r.get("max_age")}) for r in bucket["cors"]]


def state(admin):
    """What Garage holds: layout, nodes, buckets by alias, keys by name, grants, quotas, CORS rules and bytes per bucket."""
    layout = admin.call("GetClusterLayout")
    status = admin.call("GetClusterStatus")
    if not layout.get("roles"):
        # Without a layout Garage answers every table read with HTTP 500 "Layout not ready" (observed on v2.6.0,
        # 2026-12-05): nothing can exist yet, so there is nothing to list.
        return {"layout": layout, "nodes": status.get("nodes", []), "buckets": {}, "keys": {}, "grants": {}, "settings": {},
                "usage": {}}
    buckets = {}
    for item in admin.call("ListBuckets"):
        for alias in item.get("globalAliases", []):
            buckets[alias] = item["id"]
    keys = {}
    for item in admin.call("ListKeys"):
        keys.setdefault(item["name"], []).append(item["id"])
    grants, settings, usage = {}, {}, {}
    for alias, bucket_id in buckets.items():
        info = admin.call("GetBucketInfo", {"id": bucket_id})
        grants[alias] = {k["accessKeyId"]: {p for p in PERMISSIONS if k["permissions"].get(p)} for k in info.get("keys", [])}
        quotas = info.get("quotas") or {}
        settings[alias] = {"quotas": {"maxSize": quotas.get("maxSize"), "maxObjects": quotas.get("maxObjects")},
                           "cors": [cors_rule(r) for r in info.get("corsRules") or []]}
        # GetBucketInfo's "bytes": the objects' total size, what the size quota is measured against (v2.6.0 OpenAPI).
        usage[alias] = int(info.get("bytes") or 0)
    return {"layout": layout, "nodes": status.get("nodes", []), "buckets": buckets, "keys": keys, "grants": grants, "settings": settings,
            "usage": usage}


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
    for name, bucket in config["buckets"].items():
        have = current["settings"].get(name, {"quotas": {"maxSize": None, "maxObjects": None}, "cors": []})
        change = {}
        if "quota" in bucket and have["quotas"] != wanted_quotas(bucket):
            change["quotas"] = wanted_quotas(bucket)
            print(f"bucket {name}: would set the quota to {json.dumps(change['quotas'])} (now {json.dumps(have['quotas'])})")
        if "cors" in bucket and sorted(map(json.dumps, have["cors"])) != sorted(map(json.dumps, wanted_cors(bucket))):
            change["corsRules"] = wanted_cors(bucket)
            print(f"bucket {name}: would set the CORS rules to {json.dumps(change['corsRules'])} (now {json.dumps(have['cors'])})")
        if change:
            actions.append(("settings", name, change))
        if "quota" not in bucket and any(v is not None for v in have["quotas"].values()):
            notes.append(f"bucket {name}: has a quota {json.dumps(have['quotas'])} the file does not declare (left alone)")
        if "cors" not in bucket and have["cors"]:
            notes.append(f"bucket {name}: has CORS rules the file does not declare (left alone)")
        # Garage refuses writes beyond a size quota, so one consumer cannot fill the others' space; a full quota also
        # stops that consumer (for pgBackRest: backups and WAL pushes, and expire runs only after a successful backup,
        # TASK-070), so what the bucket holds is said when it is at the quota or close to it.
        size, used = (bucket.get("quota") or {}).get("max_size"), current.get("usage", {}).get(name)
        if size and used is not None and used >= size:
            notes.append(f"WARNING bucket {name}: holds {used / 2 ** 30:.1f} GiB, at or above its quota of {size / 2 ** 30:.1f} "
                         "GiB: every write to it fails until it shrinks or the quota grows")
        elif size and used is not None and used > 0.8 * size:
            notes.append(f"bucket {name}: holds {used / 2 ** 30:.1f} GiB, {100 * used / size:.0f} % of its quota of "
                         f"{size / 2 ** 30:.1f} GiB")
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
        elif action[0] == "settings":
            # Only the fields the file declares are sent: UpdateBucket leaves an absent field unchanged.
            _, bucket, change = action
            admin.call("UpdateBucket", {"id": buckets[bucket]}, body=change)
            print(f"bucket {bucket}: set {' and '.join('the quota' if k == 'quotas' else 'the CORS rules' for k in change)}")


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
