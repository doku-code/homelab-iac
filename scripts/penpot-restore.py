#!/usr/bin/env python3
"""The restore exercise of Penpot (#685, make penpot-restore-exercise): disposable resources only, never the live ones.

  penpot-restore.py guard <database> <namespace> <bucket>   refuses the live names and anything but the restore names
  penpot-restore.py manifests <public-uri>                  the namespace penpot-restore, YAML on stdout
  penpot-restore.py bucket-create <secret-file>             the throwaway bucket and key (Garage admin API)
  penpot-restore.py copy-job <source> <inventory> [<point>] the Job that copies the assets into it, YAML on stdout
  penpot-restore.py bucket-delete                           empties and removes them; nothing else
  penpot-restore.py check <url> <inventory> <expect>        what the API answers of the restored synthetic file

Names. The exercise writes to the database penpot_restore, the namespace penpot-restore and the bucket penpot-restore
(with the key penpot-restore) and to nothing else; penpot, penpot-assets and the namespace penpot are refused by name
(guard, and every subcommand checks what it is about to touch). It reads the live bucket's copy and the backup of the
database penpot, never the live database or bucket.

manifests: from the committed rendering of the chart (tests/fixtures/penpot/rendered.yaml, checked against the chart
by make penpot-check), the backend and the frontend as the release runs them, with:
  - every Secret reference within the namespace's four Secrets (penpot-secrets: the live secret key, supplied from the
    store at run time; penpot-database: penpot_restore; penpot-valkey and penpot-s3: throwaway values); the OIDC
    client and its settings left out, and the flags that need it (OIDC sign-in, OIDC registration) and the MCP server
    turned off: the test identity signs in with its password;
  - the assets in the bucket penpot-restore, the public address the port-forward's (http://localhost:<port>), so no
    link and no redirect leads to the live instance; the frontend's MCP and administration console addresses removed;
  - its own Valkey (services/penpot/access.yaml, same pinned image), a placeholder Service penpot-exporter (the
    frontend's nginx resolves the exporter's name when it starts; nothing answers behind it), no route, no
    ServiceAccount token, ingress closed to everything but the namespace's own pods.
The live namespace admits nothing from another namespace (services/penpot/access.yaml), the role penpot_restore reaches
only its own database (pg_hba "sameuser"), the key penpot-restore only its own bucket.

bucket-create: CreateKey penpot-restore, CreateBucket penpot-restore, grant read and write (never owner), a quota of
1 GiB on it (RESTORE_QUOTA: the live assets hold well under 1 MiB, and Garage's capacity stays inside the two-thirds
bound of tests/garage.py while the bucket exists; assets past it fail the copy step plainly); the key's id and secret go to
<secret-file> (under .local/penpot-restore/, created 0600, an env file for kubectl), never to the screen. Refuses when
a bucket or a key of that name is left from an earlier run (bucket-delete first).
copy-job <source> <inventory> [<point>]: the Job of services/penpot/restore-copy.yaml annotated doku-lab.net/assets-from:
<source>, checked; it runs in penpot-restore and writes only to target:penpot-restore with penpot-s3 (the throwaway key).
<inventory> is what the scratch playbook read from the restored database; its content_types (each S3 storage object's
Content-Type, from storage_object.metadata) are what the copy cannot keep.
  bucket  `rclone copy` (never sync, move, delete or purge) from source:penpot-assets, read with the Secret
          penpot-restore-source (the read-only key penpot-assets-read): the live bucket as it is at the exercise.
  copy    the copy on backup-pool (services/penpot/assets-backup.yaml): its NFS export mounted read-only, the copy's
          own script in restore mode (current/, then removed/ since <point>, UTC YYYY-MM-DDTHHMMSSZ, when given),
          printed with that script as a ConfigMap of penpot-restore, and the export's PersistentVolume
          penpot-restore-copy (read-only, mounted soft) with its claim. No key of the live bucket at all. The volume is
          cluster-wide: the exercise and penpot-restore-cleanup delete it by name after the namespace. The ConfigMap
          also holds content-types, "<type><TAB><object path>" per object of <inventory> (the Job's CONTENT_TYPES):
          a file keeps no Content-Type, and Penpot serves an asset with the one the bucket holds, so the script uploads
          each object with its type (application/octet-stream otherwise: the restore exercise of 2026-12-22).
          From the bucket, rclone carries each object's type over itself.

bucket-delete: the bucket whose only alias is penpot-restore, emptied with the key penpot-restore (its secret read
from the admin API, never shown), then removed, then every key named penpot-restore. What is absent is skipped.
Environment: GARAGE_ADMIN_TOKEN (store path /garage); optional GARAGE_ADMIN_URL, GARAGE_S3_URL, GARAGE_S3_REGION.

check: signs in with PENPOT_RESTORE_TEST_EMAIL and PENPOT_RESTORE_TEST_PASSWORD (the test identity) at <url> (the
port-forward to the restored frontend), finds the synthetic file by team and name (<expect>: what the lead recorded
when creating it), and checks: it is the file the restored database holds (<inventory>, written by the scratch
playbook), it opens (get-file answers, at the revision the database holds), its pages are there, and every image of
it loads through the restored backend from the restored bucket at the size the database records. Boards, layers,
components and their copies, and an edit, are checked in a browser (docs/guides/penpot.md): the API's JSON does not
carry a page's objects in a form this script can decode reliably. Prints one line per check; exit 0 when all pass.
"""
import importlib.util
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/penpot/rendered.yaml"
ACCESS = ROOT / "services/penpot/access.yaml"
BUCKETS = ROOT / "services/garage/buckets.yaml"
COPY_JOB = ROOT / "services/penpot/restore-copy.yaml"
ASSETS_BACKUP = ROOT / "services/penpot/assets-backup.yaml"
SOURCES = {"bucket": "the live bucket penpot-assets, read with the key penpot-assets-read",
           "copy": "the copy on backup-pool (services/penpot/assets-backup.yaml), its export mounted read-only"}
FROM = "doku-lab.net/assets-from"
COPY_EXPORT = "/mnt/backup-pool/backups/penpot-assets"
SCRIPT_DIR = "/opt/assets-copy"
COPY_VOLUME = "penpot-restore-copy"  # the PersistentVolume and its claim of the source copy (removed by the exercise)
SOFT_OPTIONS = {"ro", "soft"}  # and a timeo= and a retrans=: a backup-pool that stops answering fails the I/O
POINT = re.compile(r"\d{4}-\d\d-\d\dT\d{6}Z")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# A media type (RFC 6838 names), optionally with parameters: printable ASCII, no tab, no line break.
CONTENT_TYPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*(;[ -~]*)?")
TYPES_KEY = "content-types"  # the key of the script's ConfigMap the restore reads (CONTENT_TYPES)
FORBIDDEN_RCLONE = {"sync", "move", "moveto", "delete", "deletefile", "purge", "rmdir", "rmdirs", "cleanup"}
LIVE = {"database": "penpot", "namespace": "penpot", "bucket": "penpot-assets"}
RESTORE = {"database": "penpot_restore", "namespace": "penpot-restore", "bucket": "penpot-restore"}
KEY = "penpot-restore"
RESTORE_QUOTA = 1024 ** 3  # the throwaway bucket's quota, bytes
INSTANCE = "penpot-restore"
SECRETS = {"penpot-secrets", "penpot-database", "penpot-valkey", "penpot-s3"}
OFF_FLAGS = {"enable-login-with-oidc", "enable-oidc-registration", "enable-mcp"}
DROPPED_ENV = re.compile(r"^(PENPOT_OIDC_|PENPOT_MCP_|PENPOT_ADMIN_CONSOLE_URI$|PENPOT_SSRF_ALLOWED_HOSTS$)")
PUBLIC_URI = re.compile(r"^http://(localhost|127\.0\.0\.1):[0-9]{2,5}$")
READYZ = {"httpGet": {"path": "/readyz", "port": "http"}, "periodSeconds": 10}
SECRET_FILE = re.compile(r"^/.+/\.local/penpot-restore/[^/]+\.env$")


class Refused(Exception):
    pass


def guard(database, namespace, bucket):
    """The names the exercise writes to: the restore names, never a live one."""
    for kind, value in (("database", database), ("namespace", namespace), ("bucket", bucket)):
        if value == LIVE[kind]:
            raise Refused(f"the {kind} {value} is the live one: the exercise never writes to it")
        if value != RESTORE[kind]:
            raise Refused(f"the {kind} must be {RESTORE[kind]} (got {value!r})")


def load(path):
    return [d for d in yaml.safe_load_all(Path(path).read_text()) if d]


def rendered(name):
    found = [d for d in load(FIXTURE) if d.get("kind") == "Deployment" and d.get("metadata", {}).get("name") == name]
    if len(found) != 1:
        raise Refused(f"{FIXTURE}: no single Deployment {name}")
    return found[0]


def secret_of(item):
    return ((item.get("valueFrom") or {}).get("secretKeyRef") or {}).get("name")


def set_env(container, name, value):
    env = container.setdefault("env", [])
    for item in env:
        if item["name"] == name:
            item.clear()
            item.update({"name": name, "value": value})
            return
    env.append({"name": name, "value": value})


def restore_container(container, public_uri):
    container["env"] = [e for e in container.get("env") or [] if not DROPPED_ENV.match(e["name"])
                        and secret_of(e) in SECRETS | {None}]
    for item in container["env"]:
        if item["name"] == "PENPOT_FLAGS":
            item["value"] = " ".join(f for f in item["value"].split() if f not in OFF_FLAGS)
    set_env(container, "PENPOT_PUBLIC_URI", public_uri)
    container.pop("envFrom", None)


def workload(source, name, public_uri):
    spec = source["spec"]["template"]["spec"]
    (container,) = spec["containers"]
    restore_container(container, public_uri)
    spec["automountServiceAccountToken"] = False
    for key in ("serviceAccountName", "serviceAccount", "nodeName"):
        spec.pop(key, None)
    labels = {"app.kubernetes.io/instance": INSTANCE, "app.kubernetes.io/name": name}
    return {"apiVersion": "apps/v1", "kind": "Deployment",
            "metadata": {"name": name, "namespace": RESTORE["namespace"], "labels": labels},
            "spec": {"replicas": 1, "strategy": {"type": "Recreate"}, "selector": {"matchLabels": labels},
                     "template": {"metadata": {"labels": labels}, "spec": spec}}}, container


def service(name, port, target, selector=True):
    spec = {"ports": [{"name": "http", "port": port, "targetPort": target, "protocol": "TCP"}]}
    if selector:
        spec["selector"] = {"app.kubernetes.io/instance": INSTANCE, "app.kubernetes.io/name": name}
    return {"apiVersion": "v1", "kind": "Service",
            "metadata": {"name": name, "namespace": RESTORE["namespace"], "labels": {"app.kubernetes.io/instance": INSTANCE}},
            "spec": spec}


def manifests(public_uri):
    if not PUBLIC_URI.match(public_uri):
        raise Refused(f"the public address is the port-forward's, http://localhost:<port> (got {public_uri!r})")
    namespace = RESTORE["namespace"]
    backend, back = workload(rendered("penpot-backend"), "penpot-backend", public_uri)
    set_env(back, "PENPOT_OBJECTS_STORAGE_S3_BUCKET", RESTORE["bucket"])
    back["readinessProbe"] = READYZ
    frontend, _ = workload(rendered("penpot-frontend"), "penpot-frontend", public_uri)
    valkey = [d for d in load(ACCESS) if d["metadata"]["name"] == "penpot-valkey" and d["kind"] in ("Deployment", "Service")]
    if len(valkey) != 2:
        raise Refused(f"{ACCESS}: the Valkey Deployment and Service are missing")
    for item in valkey:
        item["metadata"]["namespace"] = namespace
    instance = {"app.kubernetes.io/instance": INSTANCE}
    policies = [
        {"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy",
         "metadata": {"name": "default-deny-ingress", "namespace": namespace},
         "spec": {"podSelector": {}, "policyTypes": ["Ingress"]}},
        {"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy",
         "metadata": {"name": "namespace-internal", "namespace": namespace},
         "spec": {"podSelector": {}, "policyTypes": ["Ingress"], "ingress": [{"from": [{"podSelector": {}}]}]}},
    ]
    docs = [{"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": namespace, "labels": instance}},
            *policies, *valkey, backend, service("penpot-backend", 6060, 6060), frontend,
            service("penpot-frontend", 8080, 8080), service("penpot-exporter", 6061, 6061, selector=False)]
    verify(docs)
    return docs


def verify(docs):
    """Nothing in the output may point at a live resource: the last line of defence of manifests."""
    for doc in docs:
        namespace = doc["metadata"].get("namespace", doc["metadata"]["name"] if doc["kind"] == "Namespace" else None)
        if namespace != RESTORE["namespace"]:
            raise Refused(f"{doc['kind']} {doc['metadata']['name']}: namespace {namespace}, not {RESTORE['namespace']}")
        for container in (doc.get("spec", {}).get("template", {}).get("spec", {}).get("containers") or []):
            for item in container.get("env") or []:
                if secret_of(item) not in SECRETS | {None}:
                    raise Refused(f"{item['name']} reads the Secret {secret_of(item)}")
                value = str(item.get("value", ""))
                if item["name"] == "PENPOT_OBJECTS_STORAGE_S3_BUCKET" and value != RESTORE["bucket"]:
                    raise Refused(f"the assets bucket is {value}, not {RESTORE['bucket']}")
                if "penpot.doku-lab.net" in value or ".penpot.svc" in value or value == LIVE["bucket"]:
                    raise Refused(f"{item['name']} points at the live instance ({value})")


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def admin():
    token = os.environ.get("GARAGE_ADMIN_TOKEN")
    if not token:
        raise Refused("set GARAGE_ADMIN_TOKEN in the environment (store path /garage)")
    garage = module("garage_buckets", "scripts/garage-buckets.py")
    config = yaml.safe_load(BUCKETS.read_text())
    return garage, garage.Admin(os.environ.get("GARAGE_ADMIN_URL") or config["admin_url"], token), config


def restore_bucket(api):
    """The throwaway bucket's id, or None; refused when the alias leads anywhere but a bucket named only so."""
    found = [b for b in api.call("ListBuckets") if RESTORE["bucket"] in (b.get("globalAliases") or [])]
    if not found:
        return None
    (bucket,) = found
    if bucket["globalAliases"] != [RESTORE["bucket"]]:
        raise Refused(f"the bucket {RESTORE['bucket']} also answers to {bucket['globalAliases']}: left alone")
    live = [b for b in api.call("ListBuckets") if LIVE["bucket"] in (b.get("globalAliases") or [])]
    if live and live[0]["id"] == bucket["id"]:
        raise Refused(f"{RESTORE['bucket']} is the live bucket: left alone")
    return bucket["id"]


def restore_keys(api):
    return [k["id"] for k in api.call("ListKeys") if k.get("name") == KEY]


def bucket_create(secret_file):
    if not SECRET_FILE.match(secret_file):
        raise Refused(f"the key goes to a .env file under .local/penpot-restore/ (got {secret_file!r})")
    _, api, config = admin()
    if restore_bucket(api) or restore_keys(api):
        raise Refused(f"a bucket or a key {RESTORE['bucket']} is left from an earlier run: make penpot-restore-cleanup first")
    created = api.call("CreateKey", body={"name": KEY})
    descriptor = os.open(secret_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(f"access-key-id={created['accessKeyId']}\nsecret-access-key={created['secretAccessKey']}\n")
    bucket = api.call("CreateBucket", body={"globalAlias": RESTORE["bucket"]})["id"]
    api.call("AllowBucketKey", body={"bucketId": bucket, "accessKeyId": created["accessKeyId"],
                                     "permissions": {"read": True, "write": True}})
    api.call("UpdateBucket", {"id": bucket}, body={"quotas": {"maxSize": RESTORE_QUOTA, "maxObjects": None}})
    print(f"bucket {RESTORE['bucket']} and key {KEY} created (read and write, quota 1 GiB); the key is in {secret_file}")


def object_path(object_id):
    """Where Penpot keeps a storage object in its bucket (2.20.0 app.storage.impl/id->path, no prefix configured):
    the id's hex, its first two pairs as directories."""
    if not UUID.fullmatch(object_id):
        raise Refused(f"a storage object id is a UUID (got {object_id!r})")
    digits = object_id.replace("-", "")
    return f"{digits[:2]}/{digits[2:4]}/{digits[4:]}"


def content_types_file(content_types):
    """The restore's CONTENT_TYPES: "<type><TAB><path>" per object, from the inventory's content_types."""
    if not isinstance(content_types, dict) or not content_types:
        raise Refused("the inventory gives no storage object's type (content_types): the restored assets would all be "
                      "served as application/octet-stream")
    lines = []
    for object_id, kind in sorted(content_types.items()):
        if not isinstance(kind, str) or not CONTENT_TYPE.fullmatch(kind):
            raise Refused(f"storage object {object_id}: {kind!r} is not a content type")
        lines.append(f"{kind}\t{object_path(object_id)}")
    return "\n".join(lines) + "\n"


def copy_job(source, point="", content_types=None):
    """The assets step: the Job template of <source>, checked against what the exercise may do; for the copy, with the
    copy's script and the objects' types (content_types: id -> type, from the restored database) as a ConfigMap of the
    throwaway namespace and the recovery point (optional) as its last argument."""
    if source not in SOURCES:
        raise Refused(f"the assets source is one of {sorted(SOURCES)} (got {source!r})")
    if point and (source != "copy" or not POINT.fullmatch(point)):
        raise Refused(f"a recovery point is for the source copy only, as UTC YYYY-MM-DDTHHMMSSZ (got {point!r})")
    docs = load(COPY_JOB)
    if not docs or any(d.get("kind") not in ("Job", "PersistentVolume", "PersistentVolumeClaim") for d in docs):
        raise Refused(f"{COPY_JOB}: Jobs and the copy's volume and claim only")
    mine = [d for d in docs if (d["metadata"].get("annotations") or {}).get(FROM) == source]
    chosen = [d for d in mine if d["kind"] == "Job"]
    if len(chosen) != 1:
        raise Refused(f"{COPY_JOB}: no single Job annotated {FROM}: {source}")
    job = chosen[0]
    storage = [d for d in mine if d["kind"] != "Job"]
    if source == "bucket" and storage:
        raise Refused("the copy from the bucket mounts nothing")
    if job["metadata"].get("namespace") != RESTORE["namespace"] or job["metadata"].get("name") != "penpot-restore-copy":
        raise Refused(f"the copy Job is penpot-restore-copy in {RESTORE['namespace']} only")
    pod = job["spec"]["template"]["spec"]
    (container,) = pod["containers"]
    args = [str(a) for a in container.get("args") or []]
    refs = {e["name"]: secret_of(e) for e in container.get("env") or [] if secret_of(e)}
    if pod.get("automountServiceAccountToken") is not False:
        raise Refused("the copy Job gets no ServiceAccount token")
    if any(not name.startswith("RCLONE_CONFIG_TARGET_") and not name.startswith("RCLONE_CONFIG_SOURCE_") for name in refs):
        raise Refused(f"the copy Job reads the keys of its remotes and nothing else (got {sorted(refs)})")
    if any(name.startswith("RCLONE_CONFIG_TARGET_") and secret != "penpot-s3" for name, secret in refs.items()):
        raise Refused("the target is written with penpot-s3, the throwaway key, only")
    if source == "bucket":
        if container.get("command") or not args or args[0] != "copy" or FORBIDDEN_RCLONE & set(args):
            raise Refused(f"the copy Job runs rclone copy and nothing that deletes (args {args})")
        remotes = [a for a in args if ":" in a and not a.startswith("-")]
        if remotes != [f"source:{LIVE['bucket']}", f"target:{RESTORE['bucket']}"]:
            raise Refused(f"the copy goes from source:{LIVE['bucket']} to target:{RESTORE['bucket']} only (got {remotes})")
        for name, secret in refs.items():
            if name.startswith("RCLONE_CONFIG_SOURCE_") and secret != "penpot-restore-source":
                raise Refused(f"{name} reads the Secret {secret}: the source key is penpot-restore-source")
        if sorted(refs.values()) != sorted(["penpot-restore-source"] * 2 + ["penpot-s3"] * 2):
            raise Refused("the copy Job needs both keys of both remotes, and nothing else")
        return [job]
    # source == "copy": the export mounted read-only, the copy's script in restore mode, the target key only.
    if container.get("command") != ["/bin/sh", f"{SCRIPT_DIR}/assets-copy.sh"] or args != ["restore", f"target:{RESTORE['bucket']}"]:
        raise Refused(f"the copy Job runs assets-copy.sh restore target:{RESTORE['bucket']} (got {container.get('command')} {args})")
    if sorted(refs.values()) != ["penpot-s3", "penpot-s3"]:
        raise Refused("the restore from the copy needs the throwaway key and no other")
    if any("nfs" in v for v in pod.get("volumes") or []):
        raise Refused("the copy Job mounts the export through its read-only claim, never inline")
    volume, claim = copy_storage(storage)
    exports = [v for v in pod.get("volumes") or [] if "persistentVolumeClaim" in v]
    if len(exports) != 1 or exports[0]["persistentVolumeClaim"] != {"claimName": claim["metadata"]["name"], "readOnly": True}:
        raise Refused(f"the copy Job mounts the claim {COPY_VOLUME} read-only, and no other claim")
    mounts = [m for m in container.get("volumeMounts") or [] if m["name"] == exports[0]["name"]]
    if not mounts or any(m.get("readOnly") is not True for m in mounts):
        raise Refused("the copy is mounted read-only in the container too")
    config = [d for d in load(ASSETS_BACKUP) if d.get("kind") == "ConfigMap"]
    if len(config) != 1 or set(config[0].get("data") or {}) != {"assets-copy.sh"}:
        raise Refused(f"{ASSETS_BACKUP}: one ConfigMap with assets-copy.sh")
    script = {"apiVersion": "v1", "kind": "ConfigMap",
              "metadata": {"name": config[0]["metadata"]["name"], "namespace": RESTORE["namespace"],
                           "labels": {"app.kubernetes.io/instance": INSTANCE}},
              "data": dict(config[0]["data"])}
    if not any(v.get("configMap", {}).get("name") == script["metadata"]["name"] for v in pod.get("volumes") or []):
        raise Refused(f"the copy Job mounts the ConfigMap {script['metadata']['name']}")
    if not any(e == {"name": "CONTENT_TYPES", "value": f"{SCRIPT_DIR}/{TYPES_KEY}"} for e in container.get("env") or []):
        raise Refused(f"the copy Job reads the objects' types from {SCRIPT_DIR}/{TYPES_KEY} (CONTENT_TYPES)")
    script["data"][TYPES_KEY] = content_types_file(content_types)
    if point:
        container["args"] = args + [point]
    return [script, volume, claim, job]


def copy_storage(docs):
    """The source copy's PersistentVolume and claim: the export of the copy, read-only and soft, bound to each other in
    the throwaway namespace only."""
    volumes = [d for d in docs if d["kind"] == "PersistentVolume"]
    claims = [d for d in docs if d["kind"] == "PersistentVolumeClaim"]
    if len(volumes) != 1 or len(claims) != 1:
        raise Refused(f"the copy from backup-pool needs one PersistentVolume and one claim {COPY_VOLUME}")
    (volume,), (claim,) = volumes, claims
    spec, wanted = volume["spec"], {"namespace": RESTORE["namespace"], "name": COPY_VOLUME}
    if volume["metadata"].get("name") != COPY_VOLUME or (volume["metadata"].get("labels") or {}).get("app.kubernetes.io/instance") != INSTANCE:
        raise Refused(f"the copy's volume is {COPY_VOLUME}, labelled {INSTANCE} (the exercise deletes it by that name)")
    if spec.get("nfs", {}).get("path") != COPY_EXPORT or spec["nfs"].get("readOnly") is not True or set(spec) - {
            "capacity", "accessModes", "persistentVolumeReclaimPolicy", "storageClassName", "claimRef", "mountOptions", "nfs"}:
        raise Refused(f"the copy's volume is the export {COPY_EXPORT}, read-only, and nothing else")
    options = set(spec.get("mountOptions") or [])
    if not SOFT_OPTIONS <= options or not any(o.startswith("timeo=") for o in options) or not any(o.startswith("retrans=") for o in options) \
            or "hard" in options or "rw" in options:
        raise Refused(f"the copy's volume is mounted ro and soft, with timeo= and retrans= (got {sorted(options)})")
    if spec.get("accessModes") != ["ReadOnlyMany"] or spec.get("persistentVolumeReclaimPolicy") != "Retain" or spec.get("storageClassName") != "":
        raise Refused("the copy's volume is ReadOnlyMany, Retain (nothing on the NAS is ever deleted), without a storage class")
    if {k: v for k, v in (spec.get("claimRef") or {}).items() if k in ("namespace", "name")} != wanted:
        raise Refused(f"the copy's volume is reserved to the claim {COPY_VOLUME} of {RESTORE['namespace']}")
    if claim["metadata"].get("name") != COPY_VOLUME or claim["metadata"].get("namespace") != RESTORE["namespace"] \
            or claim["spec"].get("volumeName") != COPY_VOLUME or claim["spec"].get("accessModes") != ["ReadOnlyMany"] \
            or claim["spec"].get("storageClassName") != "":
        raise Refused(f"the claim is {COPY_VOLUME} in {RESTORE['namespace']}, read-only, on that volume only")
    return volume, claim


def list_keys(s3, bucket):
    from xml.etree import ElementTree
    keys, token = [], None
    while True:
        query = {"list-type": "2", **({"continuation-token": token} if token else {})}
        root = ElementTree.fromstring(s3.request("GET", bucket, query=query)[2])
        keys += [e.text for e in root.iter() if e.tag.rsplit("}", 1)[-1] == "Key"]
        token = next((e.text for e in root.iter() if e.tag.rsplit("}", 1)[-1] == "NextContinuationToken"), None)
        if not token:
            return keys


def bucket_delete():
    _, api, _ = admin()
    bucket, keys = restore_bucket(api), restore_keys(api)
    if bucket:
        if not keys:
            raise Refused(f"the bucket {RESTORE['bucket']} exists without its key: empty and remove it by hand (docs/guides/penpot.md)")
        info = api.call("GetKeyInfo", {"id": keys[0], "showSecretKey": "true"})
        selftest = module("garage_selftest", "scripts/garage-selftest.py")
        s3 = selftest.S3(os.environ.get("GARAGE_S3_URL") or selftest.DEFAULT_URL,
                         os.environ.get("GARAGE_S3_REGION") or selftest.DEFAULT_REGION,
                         info["accessKeyId"], info["secretAccessKey"])
        objects = list_keys(s3, RESTORE["bucket"])
        for key in objects:
            s3.delete(RESTORE["bucket"], key)
        api.call("DeleteBucket", {"id": bucket}, body={})
        print(f"bucket {RESTORE['bucket']}: {len(objects)} objects deleted, bucket removed")
    for key in keys:
        api.call("DeleteKey", {"id": key}, body={})
    print(f"keys named {KEY} removed: {len(keys)}")


class Api:
    """The restored frontend through the port-forward: JSON RPC with the session cookie, no proxy, no redirect."""

    def __init__(self, url):
        self.url, self.cookie, self.last = url.rstrip("/"), None, {}
        http_json = module("http_json", "scripts/http_json.py")
        self.opener = http_json.opener("never", proxies=False)

    def open(self, request, timeout=120):
        try:
            with self.opener.open(request, timeout=timeout) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()

    def rpc(self, method, params, body=None, content_type="application/json", client="penpot-restore-check"):
        """One RPC call; the answer as JSON. `body` with its `content_type` replaces the JSON of `params` (the
        persistence check sends update-file as transit, whose keywords and tagged values JSON cannot carry). `last`
        keeps the call's method, HTTP status, request size, duration and, on an error, Penpot's error type and code
        (never its message or any content). Success is 200, or 204: Penpot's answer, without a body, for a method that
        returns nothing (delete-team among them)."""
        data = body if body is not None else json.dumps(params).encode()
        headers = {"Content-Type": content_type, "Accept": "application/json", "x-client": client}
        if self.cookie:
            headers["Cookie"] = self.cookie
        request = urllib.request.Request(f"{self.url}/api/main/methods/{method}", data=data, method="POST", headers=headers)
        started = time.monotonic()
        status, headers, answer = self.open(request)
        self.last = {"method": method, "status": status, "bytes": len(data), "seconds": time.monotonic() - started, "error": ""}
        for header in headers.get_all("Set-Cookie") or []:
            if header.startswith("auth-token="):
                self.cookie = header.split(";", 1)[0]
        if status not in (200, 204):
            try:
                error = json.loads(answer)
                self.last["error"] = "/".join(str(error.get(k, "")) for k in ("type", "code"))
            except (ValueError, AttributeError):
                pass
            raise Refused(f"{method}: HTTP {status}" + (f" ({self.last['error']})" if self.last["error"] else ""))
        return json.loads(answer) if answer else None

    def asset(self, media_id):
        request = urllib.request.Request(f"{self.url}/assets/by-file-media-id/{media_id}", headers={"Cookie": self.cookie or ""})
        status, headers, body = self.open(request)
        return status, headers.get("Content-Type", ""), len(body)


def check(url, inventory_path, expect_path):
    if not PUBLIC_URI.match(url.rstrip("/")):
        raise Refused(f"the check runs against the port-forward, http://localhost:<port> (got {url!r})")
    email, password = os.environ.get("PENPOT_RESTORE_TEST_EMAIL"), os.environ.get("PENPOT_RESTORE_TEST_PASSWORD")
    if not email or not password:
        raise Refused("set PENPOT_RESTORE_TEST_EMAIL and PENPOT_RESTORE_TEST_PASSWORD (the test identity)")
    inventory, expect = json.loads(Path(inventory_path).read_text()), json.loads(Path(expect_path).read_text())
    results = []

    def record(name, ok, detail):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")

    started = time.monotonic()
    record("database", inventory["files"] == 1 and inventory["file"] and inventory["file"]["team"] == expect["team"],
           f"{inventory['files']} file named as the synthetic one, in team {(inventory['file'] or {}).get('team')}")
    if not results[-1]:
        return 1
    api = Api(url)
    api.rpc("login-with-password", {"email": email, "password": password})
    record("sign-in", bool(api.cookie), "the test identity signed in with its password")
    teams = [t for t in api.rpc("get-teams", {}) if t.get("name") == expect["team"]]
    record("team", len(teams) == 1, f"{len(teams)} team named {expect['team']!r}")
    if not results[-1]:
        return 1
    files = [f for p in api.rpc("get-projects", {"teamId": teams[0]["id"]})
             for f in api.rpc("get-project-files", {"projectId": p["id"]}) if f.get("name") == expect["file"]]
    record("file", len(files) == 1 and files[0]["id"] == inventory["file"]["id"],
           f"{len(files)} file named {expect['file']!r}, the one the restored database holds")
    if not results[-1]:
        return 1
    opened = time.monotonic()
    file = api.rpc("get-file", {"id": files[0]["id"]})
    record("opens", file.get("revn") == inventory["file"]["revn"],
           f"get-file answered in {time.monotonic() - opened:.1f} s, revision {file.get('revn')} (database: {inventory['file']['revn']})")
    pages = (file.get("data") or {}).get("pages") or []
    record("pages", len(pages) == expect["pages"], f"{len(pages)} pages, {expect['pages']} expected")
    media = inventory["media"]
    record("images listed", len(media) == expect["images"] and all(m["backend"] == "s3" for m in media),
           f"{len(media)} images on the file, {expect['images']} expected, every one on the s3 backend")
    for item in media:
        status, kind, size = api.asset(item["id"])
        record(f"image {item['name']}", status == 200 and size == item["size"] and kind.startswith("image/"),
               f"HTTP {status}, {size} bytes ({item['size']} recorded), {kind or 'no type'}")
    print(f"checks: {results.count(True)} passed, {results.count(False)} failed, {time.monotonic() - started:.1f} s")
    return 0 if all(results) else 1


def main(argv):
    try:
        if argv[:1] == ["guard"] and len(argv) == 4:
            guard(*argv[1:])
            return 0
        if argv[:1] == ["manifests"] and len(argv) == 2:
            sys.stdout.write(yaml.safe_dump_all(manifests(argv[1]), sort_keys=False))
            return 0
        if argv[:1] == ["bucket-create"] and len(argv) == 2:
            bucket_create(argv[1])
            return 0
        if argv[:1] == ["copy-job"] and len(argv) in (3, 4):
            inventory = json.loads(Path(argv[2]).read_text())
            point = argv[3] if len(argv) == 4 else ""
            sys.stdout.write(yaml.safe_dump_all(copy_job(argv[1], point, inventory.get("content_types")), sort_keys=False))
            return 0
        if argv == ["bucket-delete"]:
            bucket_delete()
            return 0
        if argv[:1] == ["check"] and len(argv) == 4:
            return check(*argv[1:])
    except (Refused, OSError, KeyError, ValueError, yaml.YAMLError) as error:
        print(f"penpot-restore: {error}", file=sys.stderr)
        return 1
    except Exception as error:  # the Garage client's and the S3 client's own errors
        print(f"penpot-restore: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(__doc__.split("\n\n")[1], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
