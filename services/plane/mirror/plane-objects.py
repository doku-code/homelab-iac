#!/usr/bin/env python3
"""Plane's attachments and uploads between the bundled MinIO and Garage (TASK-071), and the settings Plane reads.

  plan                     both buckets listed: counts and total size on each side, what a copy would do; nothing is
                           written anywhere (exit 2 when a copy has something to do, 0 when not)
  copy                     every source object missing on the destination, or different there, is copied with its
                           Content-Type, Content-Disposition and other stored headers (PLANE_OBJECTS_APPROVED=yes);
                           what is already identical is skipped, so a run that stopped half-way is resumed by running
                           it again. --missing-only copies only keys absent on the destination and reports the ones that
                           differ without writing them (exit 3): the catch-up towards the store Plane uses.
                           --recheck reads both sides of every object of the same size instead of trusting equal
                           ETags: the repair after a verify found an object damaged on the destination.
                           A copy whose destination is the store Plane uses (the position read from the working
                           tree's services/plane/values.yaml) is refused unless --missing-only, or --overwrite-live
  verify                   every source object must be on the destination with the same size, SHA-256 (both sides
                           read in full, not the ETag: multipart ETags differ between implementations) and
                           Content-Type; exit 1 on any difference; objects only on the destination are listed, not a
                           failure
  mirror                   the scheduled second copy (services/plane/mirror): Garage -> MinIO, overwriting on MinIO what
                           differs, never deleting, then a verify by the cheap comparison below; settings from the
                           environment only, standard library only, a summary on stdout and no report file
  mirror-verify            the weekly check of that copy (services/plane/mirror): Garage -> MinIO verified in full (both
                           sides read, as verify), never a write to either; objects modified on Garage within
                           PLANE_OBJECTS_VERIFY_GRACE seconds (default 7200) are the mirror's next run, not a difference
  cors-plan, cors          the CORS rule of services/plane/object-store.yaml on the Garage bucket, compared or put
                           (PLANE_OBJECTS_CORS_APPROVED=yes) with the bucket's admin key (owner, nothing else; /garage)
  secret-env <secret>      the env-file of plane-doc-store (the bundled MinIO, as before TASK-071), plane-garage-store
                           (Plane on Garage) or plane-objects-mirror (the mirror's read-only key), for `make
                           plane-secrets`; refuses to write to a terminal
  store                    which store Plane uses: the Secret services/plane/values.yaml names (doc_store_existingSecret)

The direction is --direction, nothing else (no environment variable): to-garage (MinIO -> Garage, the migration, the
default) or to-minio (Garage -> MinIO, the rollback). Each command prints the direction and both endpoints before it
reads anything. The source is only read: every request to it goes through a client that refuses anything but GET and
HEAD. Nothing is ever deleted on either side. --allow-empty is needed to plan, copy or verify from an empty source (a
verify of "0 of 0" proves nothing).

Comparison without reading both copies (copy, mirror and the mirror's verify): same size and the same plain ETag (the
MD5 of a single-part upload on both MinIO and Garage), or the destination's x-amz-meta-source-etag (recorded at copy
time with x-amz-meta-sha256) equal to the source's ETag; otherwise both are read and compared by SHA-256 and
Content-Type. `verify` always reads both sides in full.

Addresses: Garage only over https. http only for MinIO inside the cluster (plane-minio, plane-minio.plane.svc[.cluster.
local]) or through the port-forward (127.0.0.1, localhost, ::1). A redirect is never followed (scripts/garage-selftest.py).
copy and verify write a report under .local/plane-objects/ (directory 0700, file 0600; also when the run is aborted):
keys, sizes, checksums, never a credential. Credentials come from the environment only: MinIO's root password
PLANE_MINIO_ROOT_PASSWORD (/plane); on Garage, the read-only key PLANE_UPLOADS_READ_* (/plane) to read, Plane's own key
PLANE_UPLOADS_* (/plane) only to write (copy to-garage), the admin key PLANE_UPLOADS_ADMIN_* (/garage) only for CORS.
PLANE_OBJECTS_MINIO_URL and PLANE_OBJECTS_GARAGE_URL override the addresses (default: the port-forward to MinIO on
127.0.0.1:9000 and https://s3.doku-lab.net).

The S3 client is scripts/garage-selftest.py's, loaded from this file's own directory (Signature V4 on the standard
library, path style): no new dependency. PyYAML is imported only by the commands that read the repository's files.
"""
import argparse
import base64
import datetime
import hashlib
import http.client
import importlib.util
import json
import os
import stat
import sys
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ElementTree
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(os.path.abspath(__file__)).parent  # not resolved: in the mirror's pod both files sit in one ConfigMap mount
CONFIG = ROOT / "services/plane/object-store.yaml"
VALUES = ROOT / "services/plane/values.yaml"
REPORTS = ROOT / ".local/plane-objects"
DIRECTIONS = {"to-garage": ("minio", "garage"), "to-minio": ("garage", "minio")}
# Stored with an object and returned on GET: what Plane's downloads depend on, copied as they are.
KEPT_HEADERS = ("content-type", "content-disposition", "content-encoding", "cache-control", "content-language", "expires")
RECORDED = ("x-amz-meta-sha256", "x-amz-meta-source-etag")  # written by this tool with every copy
MAX_OBJECT = 1024 ** 3  # held in memory for one PUT; Plane's own limit is FILE_SIZE_LIMIT (20 MiB here)
CORS_XMLNS = "http://s3.amazonaws.com/doc/2006-03-01/"
# http is allowed for MinIO only, at these hosts: the Service inside the namespace and the port-forward.
MINIO_HTTP_HOSTS = {"plane-minio", "plane-minio.plane.svc", "plane-minio.plane.svc.cluster.local", "127.0.0.1", "localhost", "::1"}
MIRROR_ENV = ("PLANE_OBJECTS_GARAGE_URL", "PLANE_OBJECTS_GARAGE_REGION", "PLANE_OBJECTS_GARAGE_BUCKET",
              "PLANE_UPLOADS_READ_ACCESS_KEY_ID", "PLANE_UPLOADS_READ_SECRET_ACCESS_KEY", "PLANE_OBJECTS_MINIO_URL",
              "PLANE_OBJECTS_MINIO_REGION", "PLANE_OBJECTS_MINIO_BUCKET", "MINIO_ROOT_USER", "MINIO_ROOT_PASSWORD")


def _selftest():
    spec = importlib.util.spec_from_file_location("garage_selftest", HERE / "garage-selftest.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


_s3 = _selftest()
S3, S3Error = _s3.S3, _s3.S3Error
# Everything one object, a listing or a connection can raise: S3 errors, the network (URLError and timeouts are
# OSError), a body cut short (http.client.IncompleteRead), an answer that is not XML, and this tool's own checks.
ERRORS = (S3Error, OSError, http.client.HTTPException, ElementTree.ParseError, ValueError)


class Vanished(Exception):
    """The source no longer has an object it listed (deleted in Plane meanwhile): nothing to copy."""


def die(message, code=1):
    print(f"plane-objects: {message}", file=sys.stderr)
    sys.exit(code)


def _yaml():
    import yaml  # only for the repository's files; the mirror runs without it
    return yaml


# --------------------------------------------------------------------------------------------------- configuration

def load(path=None):
    """services/plane/object-store.yaml, checked (PLANE_OBJECTS_CONFIG names another file)."""
    path = Path(path or os.environ.get("PLANE_OBJECTS_CONFIG") or CONFIG)
    config = _yaml().safe_load(path.read_text())
    problems = []
    stores = config.get("stores") or {}
    if set(stores) != {"minio", "garage"}:
        problems.append("stores are minio and garage")
    for name, store in stores.items():
        for field in ("endpoint", "migration_url", "region", "bucket", "secret_env", "secret_name"):
            if not str((store or {}).get(field) or "").strip():
                problems.append(f"stores.{name}.{field} is missing")
        if bool((store or {}).get("access_key_id")) == bool((store or {}).get("access_key_env")):
            problems.append(f"stores.{name}: access_key_id (not secret) or access_key_env (a variable), one of them")
    for section in ("cors", "mirror"):
        key = (config.get(section) or {}).get("key") or {}
        if not key.get("access_key_env") or not key.get("secret_env"):
            problems.append(f"{section}.key needs access_key_env and secret_env")
    cors = config.get("cors") or {}
    if not cors.get("origins") or not cors.get("methods") or not isinstance(cors.get("max_age"), int):
        problems.append("cors needs origins, methods and max_age")
    if not (config.get("mirror") or {}).get("secret_name"):
        problems.append("mirror.secret_name is missing")
    if problems:
        die(f"{path.name}: " + "; ".join(problems))
    return config


def values():
    return _yaml().safe_load(Path(os.environ.get("PLANE_OBJECTS_VALUES") or VALUES).read_text())


def position(config):
    """The store Plane uses: the one whose Secret services/plane/values.yaml names as doc_store_existingSecret."""
    secret = values()["external_secrets"]["doc_store_existingSecret"]
    found = [name for name, store in config["stores"].items() if store["secret_name"] == secret]
    if len(found) != 1:
        die(f"doc_store_existingSecret is {secret!r}: not the secret of one store of object-store.yaml")
    return found[0]


def credentials(key, where="/plane"):
    access = key.get("access_key_id") or os.environ.get(key["access_key_env"], "")
    secret = os.environ.get(key["secret_env"], "")
    missing = [n for n, v in ((key.get("access_key_env"), access), (key["secret_env"], secret)) if n and not v]
    if missing:
        die(f"not in the environment: {', '.join(missing)} (store path {where}: scripts/secrets.py run {where} -- ...)")
    return access, secret


def checked_url(name, url):
    """Garage only over https; MinIO over http only inside the cluster or through the port-forward."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "https" and parts.hostname:
        return url
    if parts.scheme == "http" and name == "minio" and parts.hostname in MINIO_HTTP_HOSTS:
        return url
    die(f"{name}: {url} refused: https only" + (f", or http at {', '.join(sorted(MINIO_HTTP_HOSTS))}" if name == "minio" else ""))


def address(config, name):
    return checked_url(name, os.environ.get(f"PLANE_OBJECTS_{name.upper()}_URL") or config["stores"][name]["migration_url"])


class ReadOnly:
    """The source side: GET and HEAD only, so the tool cannot write to or delete from the store it copies from."""

    def __init__(self, s3):
        self._s3 = s3
        self.base = s3.base

    def request(self, method, *args, **kwargs):
        if method not in ("GET", "HEAD"):
            raise PermissionError(f"refused: {method} on the source store")
        return self._s3.request(method, *args, **kwargs)


class Side:
    """One store as one command uses it: name, address, bucket and the client (read-only for a source)."""

    def __init__(self, name, url, region, bucket, access, secret, source):
        self.name, self.url, self.bucket = name, url, bucket
        client = S3(url, region, access, secret)
        self.s3 = ReadOnly(client) if source else client

    def __str__(self):
        return f"{self.name} {self.url}/{self.bucket}"


def sides(config, direction, command, writes=False):
    """(source, destination), after printing the direction and both endpoints, before any request. On Garage the
    read-only key reads; Plane's own key is used only when a copy writes to Garage."""
    if direction not in DIRECTIONS:
        die(f"direction is {' or '.join(DIRECTIONS)}, not {direction!r}")
    names = DIRECTIONS[direction]
    urls = {name: address(config, name) for name in names}
    stores = config["stores"]
    print(f"{command} {direction}: source {names[0]} {urls[names[0]]}/{stores[names[0]]['bucket']} -> "
          f"destination {names[1]} {urls[names[1]]}/{stores[names[1]]['bucket']}", flush=True)
    made = []
    for name, is_source in zip(names, (True, False)):
        store = stores[name]
        if name == "garage" and (is_source or not writes):
            access, secret = credentials(config["mirror"]["key"])
        else:
            access, secret = credentials(store)
        made.append(Side(name, urls[name], store["region"], store["bucket"], access, secret, is_source))
    return made


# ------------------------------------------------------------------------------------------------------ S3 helpers

def local(tag):
    return tag.rsplit("}", 1)[-1]


class Listed:
    __slots__ = ("size", "etag", "modified")

    def __init__(self, size, etag, modified=None):
        self.size, self.etag, self.modified = size, etag, modified


def timestamp(value):
    """A listing's LastModified (ISO 8601, UTC) as an aware datetime; None when absent or not a time."""
    try:
        return datetime.datetime.fromisoformat((value or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def unquote_etag(value):
    return (value or "").strip().strip('"')


def listing(s3, bucket):
    """Every object of the bucket: key -> Listed(size, ETag) (ListObjectsV2, all pages). An answer that is not a
    listing, or one that does not say whether it is complete, is an error, never an empty or partial bucket."""
    objects, continuation = {}, None
    while True:
        query = {"list-type": "2", "max-keys": "1000", **({"continuation-token": continuation} if continuation else {})}
        try:
            root = ElementTree.fromstring(s3.request("GET", bucket, query=query)[2])
        except ElementTree.ParseError as error:
            raise S3Error(200, "Listing", f"the listing of {bucket} is not XML ({error})") from None
        if local(root.tag) != "ListBucketResult":
            raise S3Error(200, "Listing", f"the listing of {bucket} is a {local(root.tag)}, not a ListBucketResult")
        truncated, continuation = None, None
        for element in root:
            if local(element.tag) == "Contents":
                fields = {local(child.tag): child.text or "" for child in element}
                objects[fields["Key"]] = Listed(int(fields["Size"]), unquote_etag(fields.get("ETag")), timestamp(fields.get("LastModified")))
            elif local(element.tag) == "IsTruncated":
                truncated = (element.text or "").strip()
            elif local(element.tag) == "NextContinuationToken":
                continuation = element.text
        if truncated not in ("true", "false"):
            raise S3Error(200, "Listing", f"the listing of {bucket} does not say whether it is complete (IsTruncated)")
        if truncated == "false":
            return objects
        if not continuation:
            raise S3Error(200, "Listing", "a truncated listing without NextContinuationToken")


def lower(headers):
    return {k.lower(): v for k, v in headers.items()}


def fetch(s3, bucket, key, listed=None, source=False):
    """(body, the stored headers kept on a copy, x-amz-meta-* included). With the listing's entry: the object must
    still be the one listed (size and ETag), else it changed meanwhile. A source object gone is Vanished."""
    try:
        _, headers, body = s3.request("GET", bucket, key)
    except S3Error as error:
        if source and error.status == 404:
            raise Vanished(key) from None
        raise
    headers = lower(headers)
    if listed is not None:
        etag = unquote_etag(headers.get("etag"))
        if len(body) != listed.size or (etag and listed.etag and etag != listed.etag):
            raise ValueError(f"{len(body)} bytes read, {listed.size} listed (ETag {etag or '-'}, listed {listed.etag or '-'}): "
                             "changed since the listing; run again")
    kept = {k: v for k, v in headers.items() if (k in KEPT_HEADERS or k.startswith("x-amz-meta-")) and k not in RECORDED}
    return body, kept


def sha256(body):
    return hashlib.sha256(body).hexdigest()


def store_object(s3, bucket, key, body, headers, source_etag):
    md5 = base64.b64encode(hashlib.md5(body).digest()).decode()
    recorded = {"x-amz-meta-sha256": sha256(body), "x-amz-meta-source-etag": source_etag or "-"}
    s3.request("PUT", bucket, key, body=body, headers={**headers, **recorded, "content-md5": md5})


def plain(etag):
    return bool(etag) and "-" not in etag


def compare(src, dst, key, have, there, recheck=False):
    """('same' | 'differs' | 'missing', how, (body, headers) of the source when it was read).
    Cheap first: size, then equal plain ETags, then the destination's recorded source ETag (one HEAD); only then both
    objects are read and compared by SHA-256 and Content-Type. recheck skips the two cheap steps: an object damaged
    on the destination keeps its ETag, so only reading it shows the damage (what verify does)."""
    if key not in there:
        return "missing", "absent from the destination listing", None
    if have.size != there[key].size:
        return "differs", f"size {there[key].size} on the destination, {have.size} on the source", None
    if not recheck and plain(have.etag) and have.etag == there[key].etag:
        return "same", "same size and ETag", None
    try:
        recorded = None if recheck else lower(dst.s3.request("HEAD", dst.bucket, key)[1]).get("x-amz-meta-source-etag")
        if recorded and recorded == have.etag:
            return "same", "recorded source ETag", None
        theirs, their_headers = fetch(dst.s3, dst.bucket, key)
    except S3Error as error:
        if error.status == 404:
            return "missing", "gone from the destination since its listing", None
        raise
    body, headers = fetch(src.s3, src.bucket, key, have, source=True)
    if sha256(body) == sha256(theirs) and headers.get("content-type") == their_headers.get("content-type"):
        return "same", "both read: same SHA-256 and Content-Type", (body, headers)
    return "differs", "both read: content or Content-Type differs", (body, headers)


def human(size):
    if size < 1024:
        return f"{size} B"
    for unit in ("KiB", "MiB", "GiB"):
        size /= 1024
        if size < 1024 or unit == "GiB":
            return f"{size:.1f} {unit}"


def report_directory():
    """.local/plane-objects/ (PLANE_OBJECTS_REPORT_DIR overrides it), 0700: created so, or an existing one of this
    user corrected to it; a symbolic link or another user's directory is refused."""
    directory = Path(os.environ.get("PLANE_OBJECTS_REPORT_DIR") or REPORTS)
    directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError:
        pass
    info = os.lstat(directory)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise PermissionError(f"{directory}: not a directory of this user; reports are not written there")
    if stat.S_IMODE(info.st_mode) != 0o700:
        os.chmod(directory, 0o700)
    return directory


def write_report(report):
    """A JSON report, mode 0600, never replaced."""
    directory = report_directory()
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


def describe(src, dst, direction, command):
    return {"command": command, "direction": direction, "started": now(), "status": "aborted",
            "source": {"store": src.name, "bucket": src.bucket}, "destination": {"store": dst.name, "bucket": dst.bucket}}


def source_listing(src, allow_empty):
    have = listing(src.s3, src.bucket)
    if not have and not allow_empty:
        raise ValueError(f"the source {src} is empty: nothing to compare (--allow-empty if that is expected)")
    return have


# -------------------------------------------------------------------------------------------------------- commands

def cmd_plan(config, direction, allow_empty=False, **_):
    src, dst = sides(config, direction, "plan")
    have = source_listing(src, allow_empty)
    there = listing(dst.s3, dst.bucket)
    sizes = {k: v.size for k, v in have.items()}
    missing = [k for k in have if k not in there]
    differs = [k for k in have if k in there and there[k].size != have[k].size]
    same = [k for k in have if k in there and there[k].size == have[k].size]
    extra = [k for k in there if k not in have]
    print(f"source      {src}: {len(have)} objects, {human(sum(sizes.values()))}")
    print(f"destination {dst}: {len(there)} objects, {human(sum(v.size for v in there.values()))}")
    print(f"copy would write {len(missing)} missing ({human(sum(sizes[k] for k in missing))}) and {len(differs)} of another size; "
          f"{len(same)} of the same size are compared (ETag, recorded source ETag, else SHA-256) and skipped when identical")
    if extra:
        print(f"{len(extra)} only on the destination ({human(sum(there[k].size for k in extra))}): left alone")
    too_large = [k for k in have if have[k].size > MAX_OBJECT]
    if too_large:
        print(f"{len(too_large)} larger than {human(MAX_OBJECT)}: this tool does not copy them")
    return 2 if missing or differs else 0


def copy_objects(src, dst, report, missing_only=False, allow_empty=False, max_object=None, recheck=False):
    """The copy proper; fills report as it goes (report["status"] stays "aborted" unless the loop finishes)."""
    max_object = max_object or MAX_OBJECT
    have = source_listing(src, allow_empty)
    there = listing(dst.s3, dst.bucket)
    entries = report["objects"] = []
    counts = report["counts"] = {"copied": 0, "skipped": 0, "held": 0, "vanished": 0, "failed": 0}
    report["bytes_written"] = 0
    for key in sorted(have):
        entry = {"key": key, "size": have[key].size}
        entries.append(entry)
        try:
            if have[key].size > max_object:
                raise ValueError(f"larger than {human(max_object)}: not copied by this tool")
            state, how, read = compare(src, dst, key, have[key], there, recheck)
            if state == "same":
                entry["status"] = f"skipped: identical ({how})"
                counts["skipped"] += 1
                continue
            if state == "differs" and missing_only:
                entry["status"] = f"held: differs ({how}), not written (--missing-only)"
                counts["held"] += 1
                print(f"HELD    {key}: differs ({how}); left as it is on the destination", file=sys.stderr)
                continue
            body, headers = read or fetch(src.s3, src.bucket, key, have[key], source=True)
            entry["sha256"] = sha256(body)
            store_object(dst.s3, dst.bucket, key, body, headers, have[key].etag)
            entry["status"] = f"copied ({how})"
            counts["copied"] += 1
            report["bytes_written"] += len(body)
        except Vanished:
            entry["status"] = "vanished: deleted on the source since the listing"
            counts["vanished"] += 1
        except ERRORS as error:
            entry["status"] = f"failed: {error}"
            counts["failed"] += 1
            print(f"FAILED  {key}: {error}", file=sys.stderr)
    report["status"] = "finished"
    return counts


def verify_objects(src, dst, report, allow_empty=False, full=True, settled_before=None):
    """Every source object on the destination: in full (both read: size, SHA-256, Content-Type) or by the cheap
    comparison of a copy (the mirror). With settled_before, a source object listed as modified after it is not
    compared (counted as recent). Fills report; returns the number of differences."""
    have = source_listing(src, allow_empty)
    there = listing(dst.s3, dst.bucket)
    entries = report["objects"] = []
    report["differences"] = report["vanished"] = report["recent"] = 0
    for key in sorted(have):
        entry = {"key": key, "size": have[key].size}
        entries.append(entry)
        modified = have[key].modified
        if settled_before is not None and modified is not None and modified > settled_before:
            entry["status"] = "recent: modified on the source after the mirror's last run, not compared"
            report["recent"] += 1
            continue
        try:
            if key not in there:
                raise ValueError("missing on the destination")
            if there[key].size != have[key].size:
                raise ValueError(f"size {there[key].size} on the destination, {have[key].size} on the source")
            if full:
                body, headers = fetch(src.s3, src.bucket, key, have[key], source=True)
                theirs, their_headers = fetch(dst.s3, dst.bucket, key, there[key])
                entry.update(sha256=sha256(body), destination_sha256=sha256(theirs))
                if entry["sha256"] != entry["destination_sha256"]:
                    raise ValueError("content differs (SHA-256)")
                if headers.get("content-type") != their_headers.get("content-type"):
                    raise ValueError(f"Content-Type {their_headers.get('content-type')!r} on the destination, "
                                     f"{headers.get('content-type')!r} on the source")
                entry["status"] = "identical"
            else:
                state, how, _ = compare(src, dst, key, have[key], there)
                if state != "same":
                    raise ValueError(f"{state} ({how})")
                entry["status"] = f"identical ({how})"
        except Vanished:
            entry["status"] = "vanished: deleted on the source since the listing"
            report["vanished"] += 1
        except ERRORS as error:
            entry["status"] = f"DIFFERENT: {error}"
            report["differences"] += 1
            print(f"DIFFERENT  {key}: {error}", file=sys.stderr)
    report["only_on_destination"] = [{"key": k, "size": there[k].size} for k in sorted(k for k in there if k not in have)]
    report["source_count"], report["source_bytes"] = len(have), sum(v.size for v in have.values())
    report["status"] = "finished"
    return report["differences"]


def reported(run, report):
    """Run, then write the report whatever happened: "aborted" when the run did not finish."""
    try:
        return run()
    finally:
        report["finished"] = now()
        path = write_report(report)
        report["path"] = str(path)
        if report["status"] != "finished":
            print(f"aborted; report {path}", file=sys.stderr)


def cmd_copy(config, direction, missing_only=False, allow_empty=False, recheck=False, overwrite_live=False, **_):
    if os.environ.get("PLANE_OBJECTS_APPROVED") != "yes":
        die("read 'make plane-objects-plan' first, then approve the copy with PLANE_OBJECTS_APPROVED=yes")
    live = position(config)
    if direction in DIRECTIONS and DIRECTIONS[direction][1] == live and not (missing_only or overwrite_live):
        die(f"{live} is the store Plane uses (doc_store_existingSecret in the working tree's services/plane/values.yaml): "
            f"a copy into it would overwrite live objects that differ; --missing-only, or --overwrite-live "
            f"(make: PLANE_OBJECTS_OVERWRITE_LIVE=yes on the command line) if that is meant")
    src, dst = sides(config, direction, "copy", writes=True)
    report = describe(src, dst, direction, "copy")
    report["missing_only"], report["recheck"], report["overwrite_live"] = missing_only, recheck, overwrite_live and live == dst.name
    counts = reported(lambda: copy_objects(src, dst, report, missing_only, allow_empty, recheck=recheck), report)
    print(f"{src.name} -> {dst.name}: {counts['copied']} copied ({human(report['bytes_written'])}), {counts['skipped']} already identical, "
          f"{counts['held']} differing left alone, {counts['vanished']} gone from the source, {counts['failed']} failed; "
          f"report {report['path']}")
    if counts["failed"]:
        print("run the copy again: it resumes, skipping what is already identical", file=sys.stderr)
        return 1
    if counts["held"]:
        print(f"{counts['held']} differ on the destination and were not written (--missing-only): look at them in the report",
              file=sys.stderr)
        return 3
    return 0


def cmd_verify(config, direction, allow_empty=False, **_):
    src, dst = sides(config, direction, "verify")
    report = describe(src, dst, direction, "verify")
    differences = reported(lambda: verify_objects(src, dst, report, allow_empty), report)
    count = report["source_count"]
    print(f"{src.name} -> {dst.name}: {count - differences - report['vanished']} of {count} objects identical "
          f"({human(report['source_bytes'])}), {differences} different, {report['vanished']} gone from the source; "
          f"{len(report['only_on_destination'])} only on the destination; report {report['path']}")
    return 1 if differences else 0


def mirror_sides(command, writes):
    """(Garage, MinIO) of the scheduled jobs, from the environment only, after printing both endpoints. Garage is
    always read-only; MinIO too unless the command writes (the mirror)."""
    missing = [name for name in MIRROR_ENV if not os.environ.get(name)]
    if missing:
        die(f"not in the environment: {', '.join(missing)}")
    env = os.environ
    garage_url, minio_url = checked_url("garage", env["PLANE_OBJECTS_GARAGE_URL"]), checked_url("minio", env["PLANE_OBJECTS_MINIO_URL"])
    print(f"{command} to-minio: source garage {garage_url}/{env['PLANE_OBJECTS_GARAGE_BUCKET']} -> "
          f"destination minio {minio_url}/{env['PLANE_OBJECTS_MINIO_BUCKET']}", flush=True)
    garage = Side("garage", garage_url, env["PLANE_OBJECTS_GARAGE_REGION"], env["PLANE_OBJECTS_GARAGE_BUCKET"],
                  env["PLANE_UPLOADS_READ_ACCESS_KEY_ID"], env["PLANE_UPLOADS_READ_SECRET_ACCESS_KEY"], source=True)
    minio = Side("minio", minio_url, env["PLANE_OBJECTS_MINIO_REGION"], env["PLANE_OBJECTS_MINIO_BUCKET"],
                 env["MINIO_ROOT_USER"], env["MINIO_ROOT_PASSWORD"], source=not writes)
    return garage, minio


def cmd_mirror():
    """The scheduled Garage -> MinIO copy: environment only, no report file, a verify at the end that must pass."""
    garage, minio = mirror_sides("mirror", writes=True)
    env = os.environ
    max_object = int(env.get("PLANE_OBJECTS_MAX_OBJECT") or MAX_OBJECT)
    copied, checked = {"status": "aborted"}, {"status": "aborted"}
    counts = copy_objects(garage, minio, copied, max_object=max_object)
    differences = verify_objects(garage, minio, checked, full=False)
    print(f"mirror: {counts['copied']} copied ({human(copied['bytes_written'])}), {counts['skipped']} already identical, "
          f"{counts['vanished']} gone from Garage, {counts['failed']} failed; verify: {checked['source_count']} on Garage, "
          f"{differences} not on MinIO as on Garage, {len(checked['only_on_destination'])} only on MinIO (kept)")
    return 1 if counts["failed"] or differences else 0


def cmd_mirror_verify():
    """The weekly full check of the mirror's copy: both sides read, nothing written (both clients GET and HEAD only).
    Objects modified on Garage within the grace are left to the mirror's next run. Exit 1 on any difference."""
    garage, minio = mirror_sides("mirror-verify", writes=False)
    grace = int(os.environ.get("PLANE_OBJECTS_VERIFY_GRACE") or 7200)
    settled_before = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=grace)
    checked = {"status": "aborted"}
    differences = verify_objects(garage, minio, checked, full=True, settled_before=settled_before)
    count = checked["source_count"]
    print(f"mirror-verify: {count} on Garage ({human(checked['source_bytes'])}), "
          f"{count - differences - checked['vanished'] - checked['recent']} identical on MinIO (both read), "
          f"{differences} different, {checked['recent']} modified within {grace} s (not compared), "
          f"{checked['vanished']} gone from Garage meanwhile, {len(checked['only_on_destination'])} only on MinIO (kept)")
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
    store = config["stores"]["garage"]
    url, bucket = address(config, "garage"), store["bucket"]
    print(f"cors: garage {url}/{bucket} with the bucket's admin key", flush=True)
    access, secret = credentials(config["cors"]["key"], "/garage")
    garage = S3(url, store["region"], access, secret)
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
    print(f"CORS on {bucket}: set; read back, matches services/plane/object-store.yaml")
    return 0


def secret_env(config, name):
    """The env-file lines of one of the Secrets about Plane's object storage."""
    minio, garage = config["stores"]["minio"], config["stores"]["garage"]
    size = str(values()["env"]["doc_upload_size_limit"])
    if name == minio["secret_name"]:  # plane-doc-store: the bundled MinIO, read by MinIO, its bucket Job and (on MinIO) Plane
        access, secret = credentials(minio)
        lines = {"FILE_SIZE_LIMIT": size, "AWS_S3_BUCKET_NAME": minio["bucket"], "USE_MINIO": "1", "MINIO_ROOT_USER": access,
                 "MINIO_ROOT_PASSWORD": secret, "AWS_ACCESS_KEY_ID": access, "AWS_SECRET_ACCESS_KEY": secret,
                 "AWS_S3_ENDPOINT_URL": minio["endpoint"]}  # exactly as before TASK-071
    elif name == garage["secret_name"]:
        # Plane 1.5.1 with USE_MINIO=0 signs for AWS_S3_ENDPOINT_URL with AWS_REGION (plane/settings/storage.py): the
        # region must be Garage's. Plane's own key (read and write on its bucket); no MinIO credential.
        access, secret = credentials(garage)
        lines = {"FILE_SIZE_LIMIT": size, "AWS_S3_BUCKET_NAME": garage["bucket"], "USE_MINIO": "0", "AWS_ACCESS_KEY_ID": access,
                 "AWS_SECRET_ACCESS_KEY": secret, "AWS_S3_ENDPOINT_URL": garage["endpoint"], "AWS_REGION": garage["region"]}
    elif name == config["mirror"]["secret_name"]:  # the mirror's read-only key on Garage, nothing else
        key = config["mirror"]["key"]
        access, secret = credentials(key)
        lines = {key["access_key_env"]: access, key["secret_env"]: secret}
    else:
        die(f"secret-env takes {minio['secret_name']}, {garage['secret_name']} or {config['mirror']['secret_name']}")
    if any("\n" in v or "\r" in v for v in lines.values()):
        die(f"{name}: a value holds a line break")
    return "".join(f"{k}={v}\n" for k, v in lines.items())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["plan", "copy", "verify", "mirror", "mirror-verify", "cors-plan", "cors", "secret-env",
                                            "store"])
    parser.add_argument("secret", nargs="?")
    parser.add_argument("--direction", default="to-garage")
    parser.add_argument("--missing-only", action="store_true", help="copy: only keys absent on the destination")
    parser.add_argument("--recheck", action="store_true", help="copy: read both sides of every object of the same size")
    parser.add_argument("--overwrite-live", action="store_true", help="copy: allowed to overwrite objects of the store Plane uses")
    parser.add_argument("--allow-empty", action="store_true", help="plan, copy, verify: an empty source is not an error")
    args = parser.parse_args(argv)
    for option, given in (("--missing-only", args.missing_only), ("--recheck", args.recheck), ("--overwrite-live", args.overwrite_live)):
        if given and args.command != "copy":
            die(f"{option} is an option of copy")
    try:
        if args.command == "mirror":
            return cmd_mirror()
        if args.command == "mirror-verify":
            return cmd_mirror_verify()
        config = load()
        if args.command == "store":
            name = position(config)
            store = config["stores"][name]
            print(f"{name} ({store['endpoint']}, bucket {store['bucket']}; Secret {store['secret_name']})")
            return 0
        if args.command == "secret-env":
            if sys.stdout.isatty():
                die("secret-env prints credentials: it writes to a pipe only (make plane-secrets)")
            sys.stdout.write(secret_env(config, args.secret))
            return 0
        if args.command in ("cors-plan", "cors"):
            return cmd_cors(config, args.command == "cors")
        command = {"plan": cmd_plan, "copy": cmd_copy, "verify": cmd_verify}[args.command]
        return command(config, args.direction, missing_only=args.missing_only, allow_empty=args.allow_empty, recheck=args.recheck,
                       overwrite_live=args.overwrite_live)
    except ERRORS as error:
        die(f"{args.command}: {error}")


if __name__ == "__main__":
    sys.exit(main())
