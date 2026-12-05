#!/usr/bin/env python3
"""Plane's attachments and uploads between the bundled MinIO and Garage (TASK-071), and the settings Plane reads.

  plan                     both buckets listed: counts and total size on each side, what a copy would do; nothing is
                           written anywhere (exit 2 when a copy has something to do, 0 when not)
  copy                     every source object missing on the destination, or different there, is copied with its
                           Content-Type, Content-Disposition and other stored headers (PLANE_OBJECTS_APPROVED=yes);
                           an object already there with the same size and the same SHA-256 is skipped, so a run that
                           stopped half-way is resumed by running it again
  verify                   every source object must be on the destination with the same size, SHA-256 (both sides
                           read, not the ETag: multipart ETags differ between implementations) and Content-Type;
                           exit 1 on any difference; objects only on the destination are listed, not a failure
  cors-plan, cors          the CORS rule of services/plane/object-store.yaml on the Garage bucket, compared or put
                           (PLANE_OBJECTS_CORS_APPROVED=yes) with Plane's own key (owner of its bucket only)
  secret-env <secret>      the env-file of the Secret plane-doc-store (for the store the file selects) or plane-minio,
                           for `make plane-secrets`; refuses to write to a terminal
  store                    which store the file selects (printed by `make plane-secrets`)

The direction (PLANE_OBJECTS_DIRECTION or --direction): to-garage (MinIO -> Garage, the migration) or to-minio
(Garage -> MinIO, the rollback's copy of what Plane wrote to Garage since the switch). The source is only read:
every request to it goes through a client that refuses anything but GET and HEAD. Nothing is ever deleted on either
side. copy and verify write a report under .local/plane-objects/ (mode 0600): keys, sizes, checksums, never a
credential. Credentials come from the environment only (scripts/secrets.py run /plane -- ...): MinIO's root password
PLANE_MINIO_ROOT_PASSWORD, Plane's Garage key PLANE_UPLOADS_ACCESS_KEY_ID and PLANE_UPLOADS_SECRET_ACCESS_KEY.
PLANE_OBJECTS_MINIO_URL and PLANE_OBJECTS_GARAGE_URL override the addresses the migration uses (default: the
port-forward to MinIO on 127.0.0.1:9000 and https://s3.doku-lab.net).

The S3 client is scripts/garage-selftest.py's (Signature V4 on the standard library, path style): no new dependency.
"""
import argparse
import base64
import datetime
import hashlib
import importlib.util
import json
import os
import sys
import urllib.error
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "services/plane/object-store.yaml"
VALUES = ROOT / "services/plane/values.yaml"
REPORTS = ROOT / ".local/plane-objects"
DIRECTIONS = {"to-garage": ("minio", "garage"), "to-minio": ("garage", "minio")}
# Stored with an object and returned on GET: what Plane's downloads depend on, copied as they are.
KEPT_HEADERS = ("content-type", "content-disposition", "content-encoding", "cache-control", "content-language", "expires")
MAX_OBJECT = 1024 ** 3  # held in memory for one PUT; Plane's own limit is FILE_SIZE_LIMIT (20 MiB here)
CORS_XMLNS = "http://s3.amazonaws.com/doc/2006-03-01/"


def _selftest():
    spec = importlib.util.spec_from_file_location("garage_selftest", ROOT / "scripts/garage-selftest.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


_s3 = _selftest()
S3, S3Error = _s3.S3, _s3.S3Error


def die(message, code=1):
    print(f"plane-objects: {message}", file=sys.stderr)
    sys.exit(code)


# --------------------------------------------------------------------------------------------------- configuration

def load(path=None):
    """services/plane/object-store.yaml, checked (PLANE_OBJECTS_CONFIG names another file: the tests' other position)."""
    path = Path(path or os.environ.get("PLANE_OBJECTS_CONFIG") or CONFIG)
    config = yaml.safe_load(path.read_text())
    problems = []
    stores = config.get("stores") or {}
    if set(stores) != {"minio", "garage"}:
        problems.append("stores are minio and garage")
    if config.get("store") not in stores:
        problems.append(f"store is one of {', '.join(sorted(stores))}")
    for name, store in stores.items():
        for field in ("endpoint", "migration_url", "region", "bucket", "secret_env"):
            if not str((store or {}).get(field) or "").strip():
                problems.append(f"stores.{name}.{field} is missing")
        if bool((store or {}).get("access_key_id")) == bool((store or {}).get("access_key_env")):
            problems.append(f"stores.{name}: access_key_id (not secret) or access_key_env (a variable), one of them")
    cors = config.get("cors") or {}
    if not cors.get("origins") or not cors.get("methods") or not isinstance(cors.get("max_age"), int):
        problems.append("cors needs origins, methods and max_age")
    if problems:
        die(f"{path.name}: " + "; ".join(problems))
    return config


def credentials(store):
    access = store.get("access_key_id") or os.environ.get(store["access_key_env"], "")
    secret = os.environ.get(store["secret_env"], "")
    missing = [n for n, v in ((store.get("access_key_env"), access), (store["secret_env"], secret)) if n and not v]
    if missing:
        die(f"not in the environment: {', '.join(missing)} (store path /plane: scripts/secrets.py run /plane -- ...)")
    return access, secret


def client(config, name):
    store = config["stores"][name]
    access, secret = credentials(store)
    url = os.environ.get(f"PLANE_OBJECTS_{name.upper()}_URL") or store["migration_url"]
    return S3(url, store["region"], access, secret)


class ReadOnly:
    """The source side: GET and HEAD only, so the tool cannot write to or delete from the store it copies from."""

    def __init__(self, s3):
        self._s3 = s3
        self.base = s3.base

    def request(self, method, *args, **kwargs):
        if method not in ("GET", "HEAD"):
            raise PermissionError(f"refused: {method} on the source store")
        return self._s3.request(method, *args, **kwargs)


def sides(config, direction):
    """(source name, read-only source, destination name, destination), from the direction."""
    if direction not in DIRECTIONS:
        die(f"direction is {' or '.join(DIRECTIONS)}, not {direction!r}")
    source, destination = DIRECTIONS[direction]
    return source, ReadOnly(client(config, source)), destination, client(config, destination)


# ------------------------------------------------------------------------------------------------------ S3 helpers

def local(tag):
    return tag.rsplit("}", 1)[-1]


def listing(s3, bucket):
    """Every object of the bucket: key -> size (ListObjectsV2, all pages)."""
    objects, continuation = {}, None
    while True:
        query = {"list-type": "2", "max-keys": "1000", **({"continuation-token": continuation} if continuation else {})}
        root = ElementTree.fromstring(s3.request("GET", bucket, query=query)[2])
        truncated, continuation = False, None
        for element in root:
            if local(element.tag) == "Contents":
                fields = {local(child.tag): child.text or "" for child in element}
                objects[fields["Key"]] = int(fields["Size"])
            elif local(element.tag) == "IsTruncated":
                truncated = (element.text or "").strip() == "true"
            elif local(element.tag) == "NextContinuationToken":
                continuation = element.text
        if not truncated:
            return objects
        if not continuation:
            raise S3Error(200, "Listing", "a truncated listing without NextContinuationToken")


def fetch(s3, bucket, key):
    """(body, the stored headers kept on a copy, x-amz-meta-* included)."""
    _, headers, body = s3.request("GET", bucket, key)
    headers = {k.lower(): v for k, v in headers.items()}
    kept = {k: v for k, v in headers.items() if k in KEPT_HEADERS or k.startswith("x-amz-meta-")}
    return body, kept


def store_object(s3, bucket, key, body, headers):
    md5 = base64.b64encode(hashlib.md5(body).digest()).decode()
    s3.request("PUT", bucket, key, body=body, headers={**headers, "content-md5": md5})


def sha256(body):
    return hashlib.sha256(body).hexdigest()


def human(size):
    if size < 1024:
        return f"{size} B"
    for unit in ("KiB", "MiB", "GiB"):
        size /= 1024
        if size < 1024 or unit == "GiB":
            return f"{size:.1f} {unit}"


def write_report(report):
    """A JSON report under .local/plane-objects/ (PLANE_OBJECTS_REPORT_DIR overrides it), mode 0600, never replaced."""
    directory = Path(os.environ.get("PLANE_OBJECTS_REPORT_DIR") or REPORTS)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = directory / f"{report['command']}-{report['direction']}-{stamp}.json"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.fchmod(descriptor, 0o600)
    with os.fdopen(descriptor, "w") as out:
        json.dump(report, out, indent=1, sort_keys=True)
        out.write("\n")
    return path


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def describe(config, source, destination, direction, command):
    stores = config["stores"]
    return {"command": command, "direction": direction, "started": now(),
            "source": {"store": source, "bucket": stores[source]["bucket"]},
            "destination": {"store": destination, "bucket": stores[destination]["bucket"]}}


# -------------------------------------------------------------------------------------------------------- commands

def cmd_plan(config, direction):
    source, src, destination, dst = sides(config, direction)
    sb, db = config["stores"][source]["bucket"], config["stores"][destination]["bucket"]
    have, there = listing(src, sb), listing(dst, db)
    missing = [k for k in have if k not in there]
    differs = [k for k in have if k in there and there[k] != have[k]]
    same = [k for k in have if k in there and there[k] == have[k]]
    extra = [k for k in there if k not in have]
    print(f"source      {source} {src.base}/{sb}: {len(have)} objects, {human(sum(have.values()))}")
    print(f"destination {destination} {dst.base}/{db}: {len(there)} objects, {human(sum(there.values()))}")
    print(f"copy would write {len(missing)} missing ({human(sum(have[k] for k in missing))}) and {len(differs)} of another size; "
          f"{len(same)} of the same size are compared by content (SHA-256) and skipped when identical")
    if extra:
        print(f"{len(extra)} only on the destination ({human(sum(there[k] for k in extra))}): left alone")
    too_large = [k for k in have if have[k] > MAX_OBJECT]
    if too_large:
        print(f"{len(too_large)} larger than {human(MAX_OBJECT)}: this tool does not copy them")
    return 2 if missing or differs else 0


def cmd_copy(config, direction):
    if os.environ.get("PLANE_OBJECTS_APPROVED") != "yes":
        die("read 'make plane-objects-plan' first, then approve the copy with PLANE_OBJECTS_APPROVED=yes")
    source, src, destination, dst = sides(config, direction)
    sb, db = config["stores"][source]["bucket"], config["stores"][destination]["bucket"]
    report = describe(config, source, destination, direction, "copy")
    have, there = listing(src, sb), listing(dst, db)
    entries, copied, skipped, failed, written = [], 0, 0, 0, 0
    for key in sorted(have):
        entry = {"key": key, "size": have[key]}
        entries.append(entry)
        try:
            if have[key] > MAX_OBJECT:
                raise ValueError(f"larger than {human(MAX_OBJECT)}")
            body, headers = fetch(src, sb, key)
            if len(body) != have[key]:
                raise ValueError(f"{len(body)} bytes read, {have[key]} listed: changed while copying")
            entry["sha256"] = sha256(body)
            if there.get(key) == have[key]:
                theirs, their_headers = fetch(dst, db, key)
                if sha256(theirs) == entry["sha256"] and their_headers.get("content-type") == headers.get("content-type"):
                    entry["status"] = "skipped: identical on the destination"
                    skipped += 1
                    continue
            store_object(dst, db, key, body, headers)
            entry["status"] = "copied"
            copied += 1
            written += len(body)
        except (S3Error, urllib.error.URLError, OSError, ValueError) as error:
            entry["status"] = f"failed: {error}"
            failed += 1
            print(f"FAILED  {key}: {error}", file=sys.stderr)
    report.update(objects=entries, copied=copied, skipped=skipped, failed=failed, bytes_written=written, finished=now())
    path = write_report(report)
    print(f"{source} -> {destination}: {copied} copied ({human(written)}), {skipped} already identical, {failed} failed; report {path}")
    if failed:
        print("run the copy again: it resumes, skipping what is already identical", file=sys.stderr)
    return 1 if failed else 0


def cmd_verify(config, direction):
    source, src, destination, dst = sides(config, direction)
    sb, db = config["stores"][source]["bucket"], config["stores"][destination]["bucket"]
    report = describe(config, source, destination, direction, "verify")
    have, there = listing(src, sb), listing(dst, db)
    entries, differences = [], 0
    for key in sorted(have):
        entry = {"key": key, "size": have[key]}
        entries.append(entry)
        try:
            if key not in there:
                raise ValueError("missing on the destination")
            if there[key] != have[key]:
                raise ValueError(f"size {there[key]} on the destination, {have[key]} on the source")
            body, headers = fetch(src, sb, key)
            theirs, their_headers = fetch(dst, db, key)
            entry.update(sha256=sha256(body), destination_sha256=sha256(theirs))
            if len(body) != have[key] or len(theirs) != there[key]:
                raise ValueError(f"read {len(body)} and {len(theirs)} bytes, listed {have[key]}")
            if entry["sha256"] != entry["destination_sha256"]:
                raise ValueError("content differs (SHA-256)")
            if headers.get("content-type") != their_headers.get("content-type"):
                raise ValueError(f"Content-Type {their_headers.get('content-type')!r} on the destination, "
                                 f"{headers.get('content-type')!r} on the source")
            entry["status"] = "identical"
        except (S3Error, urllib.error.URLError, OSError, ValueError) as error:
            entry["status"] = f"DIFFERENT: {error}"
            differences += 1
            print(f"DIFFERENT  {key}: {error}", file=sys.stderr)
    extra = sorted(k for k in there if k not in have)
    report.update(objects=entries, only_on_destination=[{"key": k, "size": there[k]} for k in extra],
                  differences=differences, finished=now())
    path = write_report(report)
    print(f"{source} -> {destination}: {len(have) - differences} of {len(have)} objects identical ({human(sum(have.values()))}), "
          f"{differences} different; {len(extra)} only on the destination; report {path}")
    return 1 if differences else 0


def cors_document(cors):
    rule = "".join([*(f"<AllowedOrigin>{o}</AllowedOrigin>" for o in cors["origins"]),
                    *(f"<AllowedMethod>{m}</AllowedMethod>" for m in cors["methods"]),
                    *(f"<AllowedHeader>{h}</AllowedHeader>" for h in cors.get("headers") or []),
                    *(f"<ExposeHeader>{h}</ExposeHeader>" for h in cors.get("expose") or []),
                    f"<MaxAgeSeconds>{cors['max_age']}</MaxAgeSeconds>"])
    return f'<CORSConfiguration xmlns="{CORS_XMLNS}"><CORSRule>{rule}</CORSRule></CORSConfiguration>'.encode()


def cors_rules(document):
    """The rules of a CORS document, independent of order and of rule ids, for comparison."""
    rules = []
    for rule in ElementTree.fromstring(document):
        if local(rule.tag) != "CORSRule":
            continue
        fields = {}
        for child in rule:
            fields.setdefault(local(child.tag), []).append((child.text or "").strip())
        rules.append({k: sorted(v) for k, v in fields.items() if k != "ID"})
    return sorted(rules, key=json.dumps)


def current_cors(garage, bucket):
    try:
        return cors_rules(garage.request("GET", bucket, query={"cors": ""})[2])
    except S3Error as error:
        if error.status == 404:  # NoSuchCORSConfiguration
            return []
        raise


def cmd_cors(config, apply):
    if apply and os.environ.get("PLANE_OBJECTS_CORS_APPROVED") != "yes":
        die("read 'make plane-objects-cors-plan' first, then approve with PLANE_OBJECTS_CORS_APPROVED=yes")
    garage, bucket = client(config, "garage"), config["stores"]["garage"]["bucket"]
    wanted = cors_document(config["cors"])
    have = current_cors(garage, bucket)
    if have == cors_rules(wanted):
        print(f"CORS on {bucket}: matches services/plane/object-store.yaml")
        return 0
    print(f"CORS on {bucket}: {json.dumps(have) if have else 'none'}; would set {json.dumps(cors_rules(wanted))}")
    if not apply:
        return 2
    md5 = base64.b64encode(hashlib.md5(wanted).digest()).decode()
    garage.request("PUT", bucket, query={"cors": ""}, body=wanted, headers={"content-md5": md5, "content-type": "application/xml"})
    if current_cors(garage, bucket) != cors_rules(wanted):
        die(f"CORS on {bucket}: put, but reading it back differs")
    print(f"CORS on {bucket}: set; matches services/plane/object-store.yaml")
    return 0


def secret_env(config, name):
    """The env-file lines of one of Plane's two object-storage Secrets."""
    size = str(yaml.safe_load(VALUES.read_text())["env"]["doc_upload_size_limit"])
    minio = config["stores"]["minio"]
    minio_access, minio_secret = credentials(minio)
    if name == "plane-minio":  # the bundled MinIO and its bucket Job, whichever store Plane uses
        lines = {"MINIO_ROOT_USER": minio_access, "MINIO_ROOT_PASSWORD": minio_secret, "AWS_ACCESS_KEY_ID": minio_access,
                 "AWS_SECRET_ACCESS_KEY": minio_secret, "AWS_S3_BUCKET_NAME": minio["bucket"], "AWS_S3_ENDPOINT_URL": minio["endpoint"]}
    elif name == "plane-doc-store" and config["store"] == "minio":  # exactly as before TASK-071
        lines = {"FILE_SIZE_LIMIT": size, "AWS_S3_BUCKET_NAME": minio["bucket"], "USE_MINIO": "1", "MINIO_ROOT_USER": minio_access,
                 "MINIO_ROOT_PASSWORD": minio_secret, "AWS_ACCESS_KEY_ID": minio_access, "AWS_SECRET_ACCESS_KEY": minio_secret,
                 "AWS_S3_ENDPOINT_URL": minio["endpoint"]}
    elif name == "plane-doc-store":
        # Plane 1.5.1 with USE_MINIO=0 signs for AWS_S3_ENDPOINT_URL with AWS_REGION (plane/settings/storage.py): the
        # region must be Garage's. No MinIO credential reaches Plane in this position.
        garage = config["stores"]["garage"]
        access, secret = credentials(garage)
        lines = {"FILE_SIZE_LIMIT": size, "AWS_S3_BUCKET_NAME": garage["bucket"], "USE_MINIO": "0", "AWS_ACCESS_KEY_ID": access,
                 "AWS_SECRET_ACCESS_KEY": secret, "AWS_S3_ENDPOINT_URL": garage["endpoint"], "AWS_REGION": garage["region"]}
    else:
        die("secret-env takes plane-doc-store or plane-minio")
    if any("\n" in v or "\r" in v for v in lines.values()):
        die(f"{name}: a value holds a line break")
    return "".join(f"{k}={v}\n" for k, v in lines.items())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["plan", "copy", "verify", "cors-plan", "cors", "secret-env", "store"])
    parser.add_argument("secret", nargs="?")
    parser.add_argument("--direction", default=os.environ.get("PLANE_OBJECTS_DIRECTION") or "to-garage")
    args = parser.parse_args(argv)
    config = load()
    if args.command == "store":  # which store plane-doc-store points Plane at, and where
        store = config["stores"][config["store"]]
        print(f"{config['store']} ({store['endpoint']}, bucket {store['bucket']})")
        return 0
    if args.command == "secret-env":
        if sys.stdout.isatty():
            die("secret-env prints credentials: it writes to a pipe only (make plane-secrets)")
        sys.stdout.write(secret_env(config, args.secret))
        return 0
    try:
        if args.command in ("cors-plan", "cors"):
            return cmd_cors(config, args.command == "cors")
        return {"plan": cmd_plan, "copy": cmd_copy, "verify": cmd_verify}[args.command](config, args.direction)
    except (S3Error, urllib.error.URLError, OSError) as error:
        die(f"{args.command}: {error}")


if __name__ == "__main__":
    sys.exit(main())
