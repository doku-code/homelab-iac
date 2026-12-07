#!/usr/bin/env python3
"""Offline tests of Plane's object-storage move (TASK-071): scripts/plane-objects.py against two fake S3 stores (the
bundled MinIO and Garage, each checking Signature V4, its own region and each key's permissions), the mirror CronJob,
the settings of services/plane/object-store.yaml against Garage's bucket file, the edge, Plane's values, the alert
rules, the Make gates and the data-service exception. Nothing reaches MinIO, Garage, the store or the network.

No socket is opened: the tool runs in this process, and its HTTP requests are answered by the fakes through a urllib
handler (http.client parses each answer from bytes, so a body cut short raises IncompleteRead as on a real
connection). Every case runs in the merge gate's steps unit too.
"""
import datetime
import hashlib
import http.client
import importlib.util
import io
import json
import os
import pty
import re
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.sax.saxutils
from base64 import b64decode
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends (TASK-112)

scratch.install(Path(__file__).stem)
SCRIPT = [sys.executable, str(ROOT / "scripts/plane-objects.py")]
CONFIG = yaml.safe_load((ROOT / "services/plane/object-store.yaml").read_text())
CRONJOB = yaml.safe_load((ROOT / "services/plane/mirror/cronjob.yaml").read_text())
VERIFY = yaml.safe_load((ROOT / "services/plane/mirror/verify.yaml").read_text())
MINIO_PASSWORD = "c3" * 32  # shapes of the real values, not values
RUNTIME = ("GK" + "f6" * 12, "a7" * 32)  # plane-uploads: read, write
READ = ("GK" + "b8" * 12, "c9" * 32)  # plane-uploads-read: read
ADMIN = ("GK" + "d0" * 12, "e1" * 32)  # plane-uploads-admin: owner
SECRET_VALUES = (MINIO_PASSWORD, RUNTIME[1], READ[1], ADMIN[1])
GARAGE_URL, MINIO_URL = "https://s3.test", "http://127.0.0.1:9000"
WS = "1f0e3c2a-0000-4000-8000-000000000001"
SETTLED = "2026-01-01T00:00:00.000Z"  # the LastModified of seeded objects: long before any run
sys.dont_write_bytecode = True


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


tool = module("plane_objects", "scripts/plane-objects.py")
selftest = tool._s3  # the S3 client module the tool uses: its HANDLERS answer from the fakes


# ------------------------------------------------------------------------------------------------- the fake S3

class FakeS3:
    """One S3 store with one bucket: Signature V4 checked against its keys and region, each key's permissions
    (read: GET, HEAD, list; write: PUT; owner: the CORS rule), ListObjectsV2 in pages of two, objects with their stored
    headers. Every request is recorded with the key that signed it; faults on demand."""

    def __init__(self, host, bucket, region, keys):
        self.host, self.bucket, self.region, self.keys = host, bucket, region, keys  # access -> (secret, permissions)
        self.objects = {}  # key -> {"body": bytes, "headers": {...}, "etag": str, "modified": ISO 8601}
        self.cors = None
        self.requests = []  # (method, path, query, access key)
        self.fail_puts_after = None  # every PUT after this many succeeded fails (an interrupted copy)
        self.puts = 0
        self.redirect = False  # answer the next request with a 301 to another host
        self.truncated = set()  # keys whose GET announces more bytes than it sends
        self.listing_body = None  # bytes answered to a listing instead of the real one
        self.no_is_truncated = False
        self.after_listing = []  # callables run once after the next listing (an object changed or gone meanwhile)

    def put(self, key, body, content_type="application/octet-stream", etag=None, modified=SETTLED, **extra):
        self.objects[key] = {"body": body, "headers": {"content-type": content_type, **extra},
                             "etag": etag or hashlib.md5(body).hexdigest(), "modified": modified}

    def writes(self):
        return [r for r in self.requests if r[0] not in ("GET", "HEAD")]

    def body_reads(self):
        return [r for r in self.requests if r[0] == "GET" and r[2].get("list-type") != "2" and "cors" not in r[2]]

    def signer(self, method, path, query, headers, body):
        """The access key that signed the request, or None when the signature does not verify."""
        found = re.fullmatch(r"AWS4-HMAC-SHA256 Credential=([^/]+)/(\d{8})/([^/]+)/s3/aws4_request, SignedHeaders=([^,]+), "
                             r"Signature=([0-9a-f]{64})", headers.get("authorization", ""))
        if not found or found.group(1) not in self.keys or found.group(3) != self.region:
            return None
        if headers.get("x-amz-content-sha256") != hashlib.sha256(body).hexdigest():
            return None
        now = datetime.datetime.strptime(headers["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=datetime.timezone.utc)
        signed = {name: headers[name] for name in found.group(4).split(";")}
        access = found.group(1)
        expected = selftest.authorization(method, headers["host"], path, query, signed, headers["x-amz-content-sha256"],
                                          access, self.keys[access][0], self.region, now)
        return access if expected == headers["authorization"] else None

    def handle(self, method, url, headers, body):
        """(status, headers, body, announced length or None)."""
        parts = urllib.parse.urlsplit(url)
        path = urllib.parse.unquote(parts.path)
        query = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
        access = self.signer(method, path, query, headers, body)
        self.requests.append((method, path, query, access))
        if self.redirect:
            self.redirect = False
            return 301, {"Location": "https://elsewhere.test" + parts.path}, b"", None
        if not access:
            return self.error(403, "SignatureDoesNotMatch")
        permissions = self.keys[access][1]
        bucket, _, key = path.lstrip("/").partition("/")
        if bucket != self.bucket:
            return self.error(404, "NoSuchBucket")
        if "cors" in query:
            if "owner" not in permissions:
                return self.error(403, "AccessDenied")
            if method == "GET":
                return (200, {}, self.cors, None) if self.cors else self.error(404, "NoSuchCORSConfiguration")
            if method == "PUT" and b64decode(headers["content-md5"]) == hashlib.md5(body).digest():
                self.cors = body
                return 200, {}, b"", None
            return self.error(400, "InvalidRequest")
        needed = "read" if method in ("GET", "HEAD") else "write"
        if needed not in permissions:
            return self.error(403, "AccessDenied")
        if method == "GET" and not key:
            return self.listing(query)
        if method in ("GET", "HEAD"):
            found = self.objects.get(key)
            if not found:
                return self.error(404, "NoSuchKey")
            sent = {**found["headers"], "ETag": f'"{found["etag"]}"'}
            announced = len(found["body"]) + 10 if key in self.truncated else None
            return 200, sent, found["body"], announced
        if method == "PUT" and key:
            if self.fail_puts_after is not None and self.puts >= self.fail_puts_after:
                return self.error(500, "InternalError")
            if b64decode(headers.get("content-md5", "")) != hashlib.md5(body).digest():
                return self.error(400, "BadDigest")
            self.puts += 1
            kept = {k: v for k, v in headers.items() if k in tool.KEPT_HEADERS or k.startswith("x-amz-meta-")}
            self.objects[key] = {"body": body, "headers": kept, "etag": hashlib.md5(body).hexdigest(),
                                 "modified": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}
            return 200, {"ETag": f'"{self.objects[key]["etag"]}"'}, b"", None
        return self.error(400, "NotImplemented")

    def listing(self, query):
        if self.listing_body is not None:
            return 200, {"Content-Type": "application/xml"}, self.listing_body, None
        keys = sorted(self.objects)
        start = int(query.get("continuation-token", "0"))
        page = keys[start:start + 2]  # pages of two: the tool must follow continuation tokens
        more = start + 2 < len(keys)
        contents = "".join(f"<Contents><Key>{xml.sax.saxutils.escape(k)}</Key><Size>{len(self.objects[k]['body'])}</Size>"
                           f"<ETag>&quot;{self.objects[k]['etag']}&quot;</ETag>"
                           f"<LastModified>{self.objects[k]['modified']}</LastModified></Contents>" for k in page)
        token = f"<NextContinuationToken>{start + 2}</NextContinuationToken>" if more else ""
        flag = "" if self.no_is_truncated else f"<IsTruncated>{'true' if more else 'false'}</IsTruncated>"
        text = (f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Name>{self.bucket}</Name>'
                f"{flag}{token}{contents}</ListBucketResult>")
        if not more:  # the listing's last page is answered: what changes now, the tool learns only when it reads
            for change in self.after_listing:
                change()
            self.after_listing = []
        return 200, {"Content-Type": "application/xml"}, text.encode(), None

    @staticmethod
    def error(status, code):
        return status, {"Content-Type": "application/xml"}, f"<Error><Code>{code}</Code><Message>{code}</Message></Error>".encode(), None


class Socket:
    def __init__(self, raw):
        self.raw = raw

    def makefile(self, *args, **kwargs):
        return io.BytesIO(self.raw)

    def close(self):
        pass


class InProcess(urllib.request.HTTPSHandler, urllib.request.HTTPHandler):
    """urllib's http and https handler, answering from the fakes by host: no socket. Any other host is recorded and
    refused as unreachable."""

    def __init__(self, fakes):
        urllib.request.HTTPSHandler.__init__(self)
        self.fakes, self.elsewhere = fakes, []

    def http_open(self, req):
        parts = urllib.parse.urlsplit(req.full_url)
        fake = self.fakes.get(parts.netloc)
        if fake is None or req.host != parts.netloc:  # req.host: where a real connection goes (a proxy, if one is set)
            self.elsewhere.append(req.full_url)
            raise urllib.error.URLError(f"{parts.netloc}: unreachable in this test")
        method = req.get_method()
        headers = {k.lower(): v for k, v in req.header_items()}
        status, sent, data, announced = fake.handle(method, req.full_url, headers, req.data or b"")
        head = f"HTTP/1.1 {status} {http.client.responses.get(status, 'Unknown')}\r\n"
        head += "".join(f"{k}: {v}\r\n" for k, v in sent.items())
        head += f"Content-Length: {announced if announced is not None else len(data)}\r\n\r\n"
        response = http.client.HTTPResponse(Socket(head.encode() + (b"" if method == "HEAD" else data)), method=method)
        response.begin()
        response.url, response.msg = req.full_url, response.reason
        return response

    https_open = http_open


class Result:
    def __init__(self, code, out, err):
        self.returncode, self.stdout, self.stderr = code, out, err

    def __repr__(self):
        return f"exit {self.returncode}\n{self.stdout}\n{self.stderr}"


class World:
    """The two fakes, named and keyed as services/plane/object-store.yaml and services/garage/buckets.yaml say, the
    handler that connects the tool to them, and a report directory."""

    def __init__(self):
        stores = CONFIG["stores"]
        self.minio = FakeS3("127.0.0.1:9000", stores["minio"]["bucket"], stores["minio"]["region"],
                            {stores["minio"]["access_key_id"]: (MINIO_PASSWORD, {"read", "write", "owner"})})
        self.garage = FakeS3("s3.test", stores["garage"]["bucket"], stores["garage"]["region"],
                             {RUNTIME[0]: (RUNTIME[1], {"read", "write"}), READ[0]: (READ[1], {"read"}), ADMIN[0]: (ADMIN[1], {"owner"})})
        self.handler = InProcess({"127.0.0.1:9000": self.minio, "s3.test": self.garage})
        self.reports = Path(tempfile.mkdtemp(prefix="plane-objects-reports-")) / "reports"
        self.values = self.reports.parent / "values.yaml"
        self.position("minio")
        mirror, cors = CONFIG["mirror"]["key"], CONFIG["cors"]["key"]
        garage = stores["garage"]
        self.env = {"PLANE_MINIO_ROOT_PASSWORD": MINIO_PASSWORD, garage["access_key_env"]: RUNTIME[0], garage["secret_env"]: RUNTIME[1],
                    mirror["access_key_env"]: READ[0], mirror["secret_env"]: READ[1],
                    cors["access_key_env"]: ADMIN[0], cors["secret_env"]: ADMIN[1],
                    "PLANE_OBJECTS_MINIO_URL": MINIO_URL, "PLANE_OBJECTS_GARAGE_URL": GARAGE_URL,
                    "PLANE_OBJECTS_REPORT_DIR": str(self.reports), "PLANE_OBJECTS_VALUES": str(self.values)}

    def position(self, store):
        """Plane on that store, as services/plane/values.yaml would say (the tool reads the position from it)."""
        values = yaml.safe_load((ROOT / "services/plane/values.yaml").read_text())
        values["external_secrets"]["doc_store_existingSecret"] = CONFIG["stores"][store]["secret_name"]
        self.values.write_text(yaml.safe_dump(values))

    def run(self, *argv, **env):
        """The tool's main() in this process, with this environment only and the fakes behind urllib."""
        saved = dict(os.environ)
        selftest.HANDLERS[:] = [self.handler]
        out, err = io.StringIO(), io.StringIO()
        os.environ.clear()
        os.environ.update({k: v for k, v in saved.items() if not k.startswith(("PLANE_", "MINIO_", "MERGE_GATE"))})
        os.environ.update(self.env)
        for name, value in env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        try:
            with redirect_stdout(out), redirect_stderr(err):
                try:
                    code = tool.main(list(argv))
                except SystemExit as exit:
                    code = exit.code
        finally:
            os.environ.clear()
            os.environ.update(saved)
            selftest.HANDLERS[:] = []
        result = Result(code, out.getvalue(), err.getvalue())
        printed = result.stdout + result.stderr
        assert not any(v in printed for v in SECRET_VALUES), "a secret is never printed"
        return result

    def reports_written(self):
        return sorted(self.reports.glob("*.json"), key=lambda p: p.stat().st_mtime_ns) if self.reports.exists() else []

    def latest_report(self):
        report = self.reports_written()[-1]
        assert stat.S_IMODE(report.stat().st_mode) == 0o600 and stat.S_IMODE(self.reports.stat().st_mode) == 0o700
        text = report.read_text()
        assert not any(v in text for v in (*SECRET_VALUES, RUNTIME[0], READ[0], ADMIN[0])), "no credential in a report"
        return json.loads(text)


def seed(minio):
    """Objects shaped like Plane's: workspace/uuid-name keys, a name with spaces and non-ASCII, a disposition, user
    metadata, a multipart-style ETag (which no other implementation reproduces), an empty object, five pages."""
    minio.put(f"{WS}/a1b2-diagram.png", os.urandom(70_000), "image/png")
    minio.put(f"{WS}/c3d4-Weekly notes (draft) ä.pdf", os.urandom(5_000), "application/pdf",
              **{"content-disposition": 'attachment; filename="notes.pdf"'})
    minio.put(f"{WS}/e5f6-large.bin", os.urandom(600_000), etag=hashlib.md5(b"parts").hexdigest() + "-2")
    minio.put(f"{WS}/g7h8-meta.txt", b"hello", "text/plain", **{"x-amz-meta-origin": "plane"})
    minio.put(f"{WS}/i9j0-empty.txt", b"", "text/plain")
    for n in range(4):
        minio.put(f"{WS}/k{n}-cover.jpg", os.urandom(1000 + n), "image/jpeg")


def signers(fake, since=0):
    return {r[3] for r in fake.requests[since:]}


# -------------------------------------------------------------------------------------------------- unit cases

def signature_reference():
    """The signing function the fakes check with, against AWS's published Signature V4 examples for S3 (Amazon S3 API
    reference, "Signature Calculations for the Authorization Header: Transferring Payload in a Single Chunk",
    examplebucket, 2013-05-24): GET Object and PUT Object, the documented example key and signatures."""
    key_id, secret = "AKIA" + "IOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/" + "bPxRfiCYEXAMPLEKEY"
    when = datetime.datetime(2013, 5, 24, tzinfo=datetime.timezone.utc)
    host = "examplebucket.s3.amazonaws.com"
    empty = hashlib.sha256(b"").hexdigest()
    get = selftest.authorization("GET", host, "/test.txt", {}, {"host": host, "range": "bytes=0-9", "x-amz-content-sha256": empty,
                                                                "x-amz-date": "20130524T000000Z"}, empty, key_id, secret, "us-east-1", when)
    assert get == (f"AWS4-HMAC-SHA256 Credential={key_id}/20130524/us-east-1/s3/aws4_request, "
                   "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, "
                   "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"), get
    payload = hashlib.sha256(b"Welcome to Amazon S3.").hexdigest()
    assert payload == "44ce7dd67c959e0d3524ffac1771dfbba87d2b6b4b4e99e42034a8b803f8b072"
    put = selftest.authorization("PUT", host, "/test$file.text", {}, {
        "date": "Fri, 24 May 2013 00:00:00 GMT", "host": host, "x-amz-content-sha256": payload, "x-amz-date": "20130524T000000Z",
        "x-amz-storage-class": "REDUCED_REDUNDANCY"}, payload, key_id, secret, "us-east-1", when)
    assert put.endswith("Signature=98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd"), put


def read_only():
    """The source client refuses every method that could change the store, before anything is sent."""
    sent = []

    class Recorder:
        base = "http://source.invalid"

        def request(self, method, *args, **kwargs):
            sent.append(method)
            return 200, {}, b""

    source = tool.ReadOnly(Recorder())
    for method in ("PUT", "POST", "DELETE", "PATCH"):
        try:
            source.request(method, "uploads", "key")
        except PermissionError:
            continue
        raise AssertionError(f"{method} reached the source")
    source.request("GET", "uploads", "key")
    source.request("HEAD", "uploads", "key")
    assert sent == ["GET", "HEAD"]
    text = (ROOT / "scripts/plane-objects.py").read_text()
    assert set(re.findall(r'\.request\("([A-Z]+)"', text)) <= {"GET", "PUT", "HEAD"}
    assert "DELETE" not in text, "the tool never deletes"


class Canned:
    """A client whose request() answers listing pages from a list, recording the queries."""

    def __init__(self, *pages):
        self.pages, self.queries = list(pages), []

    def request(self, method, bucket="", key="", query=None, **_):
        self.queries.append(dict(query or {}))
        return 200, {}, self.pages.pop(0)


def page(keys, truncated, token=None, flag=True):
    contents = "".join(f"<Contents><Key>{k}</Key><Size>{n}</Size><ETag>&quot;e{n}&quot;</ETag></Contents>" for k, n in keys)
    marker = f"<IsTruncated>{'true' if truncated else 'false'}</IsTruncated>" if flag else ""
    more = f"<NextContinuationToken>{token}</NextContinuationToken>" if token else ""
    return f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">{marker}{more}{contents}</ListBucketResult>'.encode()


def listings():
    """listing(): every page followed by its continuation token; an answer that is not a complete listing is an error."""
    canned = Canned(page([("a", 1), ("b", 2)], True, "t1"), page([("c", 3)], True, "t2"), page([("d", 4)], False))
    found = tool.listing(canned, "uploads")
    assert {k: (v.size, v.etag) for k, v in found.items()} == {"a": (1, "e1"), "b": (2, "e2"), "c": (3, "e3"), "d": (4, "e4")}
    assert [q.get("continuation-token") for q in canned.queries] == [None, "t1", "t2"]
    for bad, message in ((page([("a", 1)], True), "without NextContinuationToken"),
                         (page([("a", 1)], False, flag=False), "IsTruncated"),
                         (b"<html><body>proxy error</body>", "not XML"),
                         (b"<Error><Code>AccessDenied</Code></Error>", "not a ListBucketResult")):
        try:
            tool.listing(Canned(bad), "uploads")
        except tool.S3Error as error:
            assert message in str(error), (message, error)
            continue
        raise AssertionError(f"accepted: {bad!r}")


def reports():
    """Reports: directory 0700 (created so, or an existing one corrected), file 0600 never replaced, no credential;
    a symbolic link instead of the directory is refused."""
    base = Path(tempfile.mkdtemp(prefix="plane-objects-unit-"))
    saved = os.environ.get("PLANE_OBJECTS_REPORT_DIR")
    try:
        for directory, prepare in ((base / "new" / "reports", None), (base / "loose", "0755"), (base / "link", "symlink")):
            os.environ["PLANE_OBJECTS_REPORT_DIR"] = str(directory)
            if prepare == "0755":
                directory.mkdir(mode=0o755)
                directory.chmod(0o755)
            elif prepare == "symlink":
                (base / "elsewhere").mkdir()
                directory.symlink_to(base / "elsewhere")
            report = {"command": "copy", "direction": "to-garage", "objects": [{"key": "k", "size": 1}]}
            try:
                path = tool.write_report(report)
            except PermissionError:
                assert prepare == "symlink" and not list((base / "elsewhere").iterdir())
                continue
            assert prepare != "symlink", "a symbolic link is refused"
            assert stat.S_IMODE(directory.stat().st_mode) == 0o700 and stat.S_IMODE(path.stat().st_mode) == 0o600
            assert json.loads(path.read_text()) == report
    finally:
        if saved is None:
            os.environ.pop("PLANE_OBJECTS_REPORT_DIR", None)
        else:
            os.environ["PLANE_OBJECTS_REPORT_DIR"] = saved


def refusals():
    """What is refused before any request: a missing credential, an unknown direction, the copy and CORS approvals,
    --missing-only outside copy, plain http to Garage or to MinIO outside the cluster and the port-forward. And the
    environment never chooses the direction."""
    world = World()
    world.minio.put("k", b"x")
    cases = [
        (("plan",), {"PLANE_UPLOADS_READ_SECRET_ACCESS_KEY": None}, "PLANE_UPLOADS_READ_SECRET_ACCESS_KEY"),
        (("plan", "--direction", "sideways"), {}, "direction is to-garage or to-minio"),
        (("copy",), {}, "PLANE_OBJECTS_APPROVED=yes"),
        (("cors",), {}, "PLANE_OBJECTS_CORS_APPROVED=yes"),
        (("cors-plan",), {"PLANE_UPLOADS_ADMIN_ACCESS_KEY_ID": None}, "PLANE_UPLOADS_ADMIN_ACCESS_KEY_ID (store path /garage"),
        (("verify", "--missing-only"), {}, "--missing-only is an option of copy"),
        (("plan", "--overwrite-live"), {}, "--overwrite-live is an option of copy"),
        (("plan",), {"PLANE_OBJECTS_GARAGE_URL": "http://s3.test"}, "https only"),
        (("plan",), {"PLANE_OBJECTS_MINIO_URL": "http://minio.example.test:9000"}, "https only, or http at"),
        (("mirror",), {"MINIO_ROOT_PASSWORD": None}, "not in the environment"),
    ]
    for argv, env, message in cases:
        result = world.run(*argv, **env)
        assert result.returncode == 1 and message in result.stderr, (argv, result)
    assert not world.minio.requests and not world.garage.requests, "nothing was asked of either store"
    # Plan prints the direction and both endpoints first; PLANE_OBJECTS_DIRECTION in the environment changes nothing.
    result = world.run("plan", PLANE_OBJECTS_DIRECTION="to-minio")
    assert result.stdout.startswith(f"plan to-garage: source minio {MINIO_URL}/uploads -> destination garage {GARAGE_URL}/plane-uploads\n"), result
    # A wrong key is a clean error (the fake refuses the signature).
    wrong = world.run("plan", PLANE_MINIO_ROOT_PASSWORD="wrong")
    assert wrong.returncode == 1 and "SignatureDoesNotMatch" in wrong.stderr


def cors_round_trip():
    """The CORS document built from object-store.yaml reads back as the rule the file states: presigned POST, GET and
    HEAD from Plane's origin only (no PUT: Plane's browser never sends one)."""
    document = tool.cors_document(CONFIG["cors"])
    assert tool.cors_rules(document) == [{"AllowedHeader": ["*"], "AllowedMethod": ["GET", "HEAD", "POST"],
                                          "AllowedOrigin": ["https://plane.doku-lab.net"], "ExposeHeader": ["ETag"],
                                          "MaxAgeSeconds": ["3600"]}]


def secret_env():
    """secret-env writes credentials to a pipe only; each Secret holds what its reader needs and nothing more."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_")}
    env.update(PLANE_MINIO_ROOT_PASSWORD=MINIO_PASSWORD, PLANE_UPLOADS_ACCESS_KEY_ID=RUNTIME[0], PLANE_UPLOADS_SECRET_ACCESS_KEY=RUNTIME[1],
               PLANE_UPLOADS_READ_ACCESS_KEY_ID=READ[0], PLANE_UPLOADS_READ_SECRET_ACCESS_KEY=READ[1],
               PLANE_UPLOADS_ADMIN_ACCESS_KEY_ID=ADMIN[0], PLANE_UPLOADS_ADMIN_SECRET_ACCESS_KEY=ADMIN[1])

    def env_file(name):
        piped = subprocess.run([*SCRIPT, "secret-env", name], capture_output=True, text=True, env=env)
        assert piped.returncode == 0, piped.stderr
        return dict(line.split("=", 1) for line in piped.stdout.splitlines())

    doc_store = env_file("plane-doc-store")
    assert doc_store["MINIO_ROOT_PASSWORD"] == MINIO_PASSWORD and doc_store["USE_MINIO"] == "1"
    garage = env_file("plane-garage-store")
    assert (garage["AWS_ACCESS_KEY_ID"], garage["AWS_SECRET_ACCESS_KEY"]) == RUNTIME and garage["USE_MINIO"] == "0"
    assert MINIO_PASSWORD not in garage.values() and ADMIN[1] not in garage.values()
    assert env_file("plane-objects-mirror") == {"PLANE_UPLOADS_READ_ACCESS_KEY_ID": READ[0], "PLANE_UPLOADS_READ_SECRET_ACCESS_KEY": READ[1]}
    primary, secondary = pty.openpty()
    try:
        terminal = subprocess.run([*SCRIPT, "secret-env", "plane-doc-store"], stdout=secondary, stderr=subprocess.PIPE, text=True, env=env)
    finally:
        os.close(secondary)
        os.close(primary)
    assert terminal.returncode == 1 and "pipe only" in terminal.stderr
    assert subprocess.run([*SCRIPT, "secret-env", "plane-minio"], capture_output=True, env=env).returncode == 1


def standard_library_only():
    """The mirror's mode runs on the pinned python image: no PyYAML, the S3 module loaded beside the script."""
    code = ("import sys; sys.modules['yaml'] = None; sys.argv = ['plane-objects.py', 'mirror']; import runpy; "
            f"runpy.run_path({str(ROOT / 'services/plane/mirror/plane-objects.py')!r}, run_name='__main__')")
    result = subprocess.run([sys.executable, "-I", "-B", "-c", code], capture_output=True, text=True,
                            env={"PATH": os.environ["PATH"], "TMPDIR": os.environ["TMPDIR"]}, cwd="/")
    assert result.returncode == 1 and "not in the environment: PLANE_OBJECTS_GARAGE_URL" in result.stderr, result.stderr


def configuration():
    """The committed settings agree with Garage's bucket file, the mirror, the edge, Plane's values, the alert rules
    and the data-service policy."""
    tool.load()  # the file passes the tool's own checks
    garage, minio = CONFIG["stores"]["garage"], CONFIG["stores"]["minio"]
    buckets = yaml.safe_load((ROOT / "services/garage/buckets.yaml").read_text())
    assert buckets["buckets"][garage["bucket"]]["grants"] == {
        "plane-uploads": ["read", "write"], "plane-uploads-read": ["read"], "plane-uploads-admin": ["owner"]}
    assert {k: buckets["keys"][k]["store"] for k in ("plane-uploads", "plane-uploads-read", "plane-uploads-admin")} == {
        "plane-uploads": "/plane", "plane-uploads-read": "/plane", "plane-uploads-admin": "/garage"}
    # The variable names garage-buckets.py writes for each key.
    for name, key in (("plane-uploads", garage), ("plane-uploads-read", CONFIG["mirror"]["key"]), ("plane-uploads-admin", CONFIG["cors"]["key"])):
        prefix = name.upper().replace("-", "_")
        assert (key["access_key_env"], key["secret_env"]) == (f"{prefix}_ACCESS_KEY_ID", f"{prefix}_SECRET_ACCESS_KEY"), name
    assert garage["endpoint"] == garage["migration_url"] == "https://s3.doku-lab.net" and garage["region"] == "garage"
    edge = {s["name"]: s for s in yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"]}
    assert edge["s3"]["backend"] == "http://192.168.0.13:30188" and edge["s3"].get("lan_only") is True, \
        "the browser reaches Garage through the edge's s3 route, LAN only like Plane's"
    values = yaml.safe_load((ROOT / "services/plane/values.yaml").read_text())
    assert CONFIG["cors"]["origins"] == [f"https://{values['ingress']['appHost']}"], "the CORS origin is Plane's own name"
    assert sorted(CONFIG["cors"]["methods"]) == ["GET", "HEAD", "POST"], "presigned POST uploads, presigned GET downloads"
    assert minio["bucket"] == values["env"]["docstore_bucket"] and minio["endpoint"] == "http://plane-minio:9000"
    assert minio["migration_url"].startswith("http://127.0.0.1:"), "MinIO is reached through a port-forward, never routed"
    assert minio["secret_name"] == "plane-doc-store" and garage["secret_name"] == "plane-garage-store"
    position = values["external_secrets"]["doc_store_existingSecret"]
    assert position in (minio["secret_name"], garage["secret_name"]), "Plane reads the Secret of one of the two stores"
    # The mirror runs exactly while Plane uses Garage, with the stores of this file.
    assert CRONJOB["spec"]["suspend"] is (position == minio["secret_name"])
    (container,) = CRONJOB["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"]
    plain = {e["name"]: e["value"] for e in container["env"] if "value" in e}
    assert plain["PLANE_OBJECTS_GARAGE_URL"] == garage["endpoint"] and plain["PLANE_OBJECTS_GARAGE_REGION"] == garage["region"]
    assert plain["PLANE_OBJECTS_GARAGE_BUCKET"] == garage["bucket"] and plain["PLANE_OBJECTS_MINIO_URL"] == minio["endpoint"]
    assert plain["PLANE_OBJECTS_MINIO_REGION"] == minio["region"] and plain["PLANE_OBJECTS_MINIO_BUCKET"] == minio["bucket"]
    assert set(tool.MIRROR_ENV) <= {e["name"] for e in container["env"]}
    assert int(plain["PLANE_OBJECTS_MAX_OBJECT"]) > int(values["env"]["doc_upload_size_limit"])
    # The weekly verify: the mirror's pod in every respect but its command, name and two settings; enabled exactly with
    # the mirror; weekly, at another minute and hour; Jobs labelled for `kubectl get jobs -l`.
    mirror_pod, verify_pod = (c["spec"]["jobTemplate"]["spec"]["template"]["spec"] for c in (CRONJOB, VERIFY))
    (verify_container,) = verify_pod["containers"]
    assert verify_container["command"] == [*container["command"][:-1], "mirror-verify"]
    assert {k: v for k, v in verify_container.items() if k not in ("name", "command", "env")} == {
        k: v for k, v in container.items() if k not in ("name", "command", "env")}
    assert {k: v for k, v in verify_pod.items() if k != "containers"} == {k: v for k, v in mirror_pod.items() if k != "containers"}
    assert [e for e in verify_container["env"] if e["name"] != "PLANE_OBJECTS_VERIFY_GRACE"] == \
        [e for e in container["env"] if e["name"] != "PLANE_OBJECTS_MAX_OBJECT"]
    assert all("value" in e or set(e["valueFrom"]) == {"secretKeyRef"} for e in verify_container["env"])
    assert VERIFY["metadata"]["name"] == "plane-objects-verify" and VERIFY["spec"]["suspend"] is CRONJOB["spec"]["suspend"]
    assert VERIFY["spec"]["concurrencyPolicy"] == "Forbid" and VERIFY["spec"]["jobTemplate"]["spec"]["backoffLimit"] == 0
    minute, hour, day, month, weekday = VERIFY["spec"]["schedule"].split()
    assert (day, month) == ("*", "*") and weekday.isdigit() and hour.isdigit(), "weekly"
    assert minute != CRONJOB["spec"]["schedule"].split()[0] and CRONJOB["spec"]["schedule"].split()[1] == "*"
    assert VERIFY["spec"]["jobTemplate"]["spec"]["activeDeadlineSeconds"] == 10800
    for cronjob in (CRONJOB, VERIFY):
        name = cronjob["metadata"]["name"]
        assert cronjob["spec"]["jobTemplate"]["metadata"]["labels"] == {"app.kubernetes.io/name": name}
        assert cronjob["spec"]["jobTemplate"]["spec"]["template"]["metadata"]["labels"] == {"app.kubernetes.io/name": name}
    kustomization = yaml.safe_load((ROOT / "services/plane/kustomization.yaml").read_text())
    assert {"mirror/cronjob.yaml", "mirror/verify.yaml"} <= set(kustomization["resources"])
    # The mirror's copies of the scripts are the scripts (kustomize reads only below services/plane).
    for name in ("plane-objects.py", "garage-selftest.py"):
        assert (ROOT / "services/plane/mirror" / name).read_bytes() == (ROOT / "scripts" / name).read_bytes(), \
            f"services/plane/mirror/{name} differs from scripts/{name}: make plane-objects-mirror-files"
    # Its alerts, on series kube-state-metrics keeps.
    alerts = {r["alert"]: r for g in yaml.safe_load((ROOT / "services/observability/alerts.yml").read_text())["groups"] for r in g["rules"]}
    assert 'job_name=~"plane-objects-mirror-.+"' in alerts["PlaneObjectsMirrorFailed"]["expr"]
    assert "kube_cronjob_status_last_successful_time" in alerts["PlaneObjectsMirrorStale"]["expr"]
    assert "absent(kube_cronjob_status_last_successful_time" in alerts["PlaneObjectsMirrorNeverSucceeded"]["expr"]
    kept = set(yaml.safe_load((ROOT / "services/observability/kube-state-metrics.yaml").read_text())["metricAllowlist"])
    assert {"kube_job_status_failed", "kube_cronjob_status_last_successful_time", "kube_cronjob_spec_suspend"} <= kept
    # The bundled store stays defined and its exception stays until it is retired by the operator's decision.
    assert values["minio"]["local_setup"] is True and values["minio"]["storageClass"] == "nvme-shared"
    exceptions = yaml.safe_load((ROOT / "services/data-services-exceptions.yaml").read_text())["exceptions"]
    (plane,) = [e for e in exceptions if (e["service"], e["component"]) == ("plane", "object-storage")]
    assert plane["task"] == "TASK-071", plane


def make_targets():
    makefile = (ROOT / "Makefile").read_text()
    bare = {"PATH": os.environ["PATH"], "HOME": "/nonexistent", "TMPDIR": os.environ["TMPDIR"]}

    def make(*args, env=None):
        return subprocess.run(["make", "--no-print-directory", *args], cwd=ROOT, capture_output=True, text=True, env={**bare, **(env or {})})

    for target, guard in (("plane-objects-copy", "PLANE_OBJECTS_APPROVED"), ("plane-objects-cors", "PLANE_OBJECTS_CORS_APPROVED")):
        refused = make(target)
        assert refused.returncode != 0 and f"{guard}=yes" in refused.stderr, (target, refused.stderr)
    # The direction: to-garage by default, to-minio only from make's command line, refused from the environment. The
    # tool prints it with both endpoints before it reads anything (here it then stops: no credential).
    default = make("plane-objects-plan")
    assert default.stdout.startswith("plan to-garage: source minio http://127.0.0.1:9000/uploads -> destination garage "
                                      "https://s3.doku-lab.net/plane-uploads"), (default.stdout, default.stderr)
    back = make("plane-objects-verify", "PLANE_OBJECTS_DIRECTION=to-minio")
    assert back.stdout.startswith("verify to-minio: source garage https://s3.doku-lab.net/plane-uploads -> destination minio"), back.stdout
    for target in ("plane-objects-plan", "plane-objects-verify", "plane-objects-copy"):
        exported = make(target, "PLANE_OBJECTS_APPROVED=yes", env={"PLANE_OBJECTS_DIRECTION": "to-minio"})
        assert exported.returncode != 0 and "set in the environment" in exported.stderr and "to-minio:" not in exported.stdout, \
            (target, exported.stdout, exported.stderr)
    dry = make("-n", "plane-objects-copy", "PLANE_OBJECTS_APPROVED=yes", "PLANE_OBJECTS_MISSING_ONLY=yes")
    assert '--direction "to-garage" --missing-only' in dry.stdout, dry.stdout
    assert "--missing-only" not in make("-n", "plane-objects-copy", "PLANE_OBJECTS_APPROVED=yes").stdout
    # Overwriting the live store: only from make's command line; from the environment the target stops.
    live = make("-n", "plane-objects-copy", "PLANE_OBJECTS_APPROVED=yes", "PLANE_OBJECTS_OVERWRITE_LIVE=yes")
    assert '--direction "to-garage" --overwrite-live' in live.stdout, live.stdout
    exported = make("plane-objects-copy", "PLANE_OBJECTS_APPROVED=yes", env={"PLANE_OBJECTS_OVERWRITE_LIVE": "yes"})
    assert exported.returncode != 0 and "PLANE_OBJECTS_OVERWRITE_LIVE is set in the environment" in exported.stderr, exported.stderr
    assert "copy " not in exported.stdout
    check = re.search(r"^plane-objects-secrets-check:\n((?:\t.*\n)+)", makefile, re.M).group(1)
    assert not re.search(r"kubectl[^|;]*\b(apply|create|delete|patch|edit)\b", check) and "jsonpath" not in check and "-o yaml" not in check
    secrets_check(make)
    assert "tests/plane-objects.py" in makefile
    workflow = (ROOT / ".forgejo/workflows/validate.yml").read_text()
    assert "run: .venv/bin/python tests/plane-objects.py" in workflow, "CI runs this test"


def secrets_check(make):
    """make plane-objects-secrets-check against a stand-in kubectl: it asks for key names (a go-template over .data,
    never a value), lists them, and fails naming each Secret or key that is missing. The expected names are exactly
    what secret-env writes."""
    makefile = (ROOT / "Makefile").read_text()
    listed = re.search(r"^PLANE_OBJECTS_SECRET_KEYS = ((?:.*\\\n)*.*)$", makefile, re.M).group(1).replace("\\\n", " ").split()
    expected = {entry.split(":")[0]: entry.split(":")[1].split(",") for entry in listed}
    world = World()
    for name in expected:
        saved = dict(os.environ)
        os.environ.update(world.env)
        os.environ["PLANE_OBJECTS_VALUES"] = str(ROOT / "services/plane/values.yaml")
        os.environ["MINIO_ROOT_USER"] = "plane"
        try:
            written = tool.secret_env(tool.load(), name)
        finally:
            os.environ.clear()
            os.environ.update(saved)
        assert expected[name] == [line.split("=", 1)[0] for line in written.splitlines()], name
    bin_dir = Path(tempfile.mkdtemp(prefix="plane-objects-kubectl-"))
    calls = bin_dir / "calls"
    stub = bin_dir / "kubectl"
    # Answers as kubectl would to the template: the names of .data's keys; plane-objects-mirror lacks one, and
    # plane-garage-store is absent when STUB_ABSENT says so.
    stub.write_text("#!/bin/sh\n"
                    f"echo \"$*\" >> {calls}\n"
                    'case "$*" in\n'
                    f'  *" plane-doc-store "*) printf "{' '.join(sorted(expected['plane-doc-store']))} " ;;\n'
                    f'  *" plane-garage-store "*) [ -n "$STUB_ABSENT" ] && {{ echo "secrets \\"plane-garage-store\\" not found" >&2; exit 1; }}; '
                    f'printf "{' '.join(sorted(expected['plane-garage-store']))} " ;;\n'
                    '  *" plane-objects-mirror "*) printf "PLANE_UPLOADS_READ_ACCESS_KEY_ID " ;;\n'
                    "esac\n")
    stub.chmod(0o755)
    path = f"{bin_dir}:{os.environ['PATH']}"
    result = make("plane-objects-secrets-check", env={"PATH": path})
    assert result.returncode != 0, result
    assert "secret/plane-objects-mirror has no key PLANE_UPLOADS_READ_SECRET_ACCESS_KEY" in result.stderr, result.stderr
    assert "has no key" not in result.stderr.replace("secret/plane-objects-mirror has no key PLANE_UPLOADS_READ_SECRET_ACCESS_KEY", "")
    assert "secret/plane-garage-store: " in result.stdout and "make plane-secrets" in result.stderr
    asked = calls.read_text().splitlines()
    assert len(asked) == 3 and all(" get secret " in a and "-o go-template={{range $name, $_ := .data}}{{$name}} {{end}}" in a for a in asked), asked
    absent = make("plane-objects-secrets-check", env={"PATH": path, "STUB_ABSENT": "1"})
    assert absent.returncode != 0 and "plane-garage-store\" not found" in absent.stderr, absent.stderr
    stub.write_text(stub.read_text().replace('printf "PLANE_UPLOADS_READ_ACCESS_KEY_ID "',
                                             'printf "PLANE_UPLOADS_READ_ACCESS_KEY_ID PLANE_UPLOADS_READ_SECRET_ACCESS_KEY "'))
    complete = make("plane-objects-secrets-check", env={"PATH": path})
    assert complete.returncode == 0 and complete.stdout.count("secret/") == 3 and not complete.stderr, complete


def live_store():
    """A copy into the store Plane uses is refused before any request (the position from values.yaml), in either
    position and direction, unless --missing-only (which leaves what differs alone) or --overwrite-live; into the
    other store it runs as before."""
    for store in ("minio", "garage"):
        for direction in ("to-garage", "to-minio"):
            world = World()
            world.position(store)
            seed(world.minio)
            world.garage.objects = {k: {**v, "headers": dict(v["headers"])} for k, v in world.minio.objects.items()}
            source, destination = (getattr(world, name) for name in tool.DIRECTIONS[direction])
            changed = f"{WS}/k0-cover.jpg"
            destination.put(changed, os.urandom(1000), "image/jpeg")  # the same key, other content: one object differs
            kept = destination.objects[changed]["body"]
            refused = world.run("copy", "--direction", direction, PLANE_OBJECTS_APPROVED="yes")
            if tool.DIRECTIONS[direction][1] == store:
                assert refused.returncode == 1 and f"{store} is the store Plane uses" in refused.stderr, (store, direction, refused)
                assert "working tree's services/plane/values.yaml" in refused.stderr
                assert not world.minio.requests and not world.garage.requests, "refused before any request"
                held = world.run("copy", "--direction", direction, "--missing-only", PLANE_OBJECTS_APPROVED="yes")
                assert held.returncode == 3 and "1 differing left alone" in held.stdout, (store, direction, held)
                assert destination.objects[changed]["body"] == kept, "the live object is not overwritten"
                assert world.latest_report()["overwrite_live"] is False
                forced = world.run("copy", "--direction", direction, "--overwrite-live", PLANE_OBJECTS_APPROVED="yes")
                assert forced.returncode == 0 and "1 copied" in forced.stdout, (store, direction, forced)
                assert world.latest_report()["overwrite_live"] is True
            else:
                assert refused.returncode == 0 and "1 copied" in refused.stdout, (store, direction, refused)
                assert world.latest_report()["overwrite_live"] is False
            assert destination.objects[changed]["body"] == source.objects[changed]["body"] or tool.DIRECTIONS[direction][1] == store
            assert not source.writes(), "the source only read"


def no_proxy():
    """A proxy in the environment changes nothing: the signed requests go to the address named (the fakes answer only
    there), plain http to the port-forward included."""
    assert not any(isinstance(h, urllib.request.ProxyHandler) for h in selftest.opener().handlers), "no proxy handler"
    world = World()
    seed(world.minio)
    proxies = {name: "http://proxy.invalid:3128" for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY")}
    result = world.run("plan", **proxies, no_proxy="", NO_PROXY="")
    assert result.returncode == 2 and "copy would write 9 missing" in result.stdout, result
    assert world.minio.requests and world.garage.requests


# ------------------------------------------------------------------------------ end to end, through the fakes

def migration():
    world = World()
    seed(world.minio)
    source_objects = {k: {**v, "headers": dict(v["headers"])} for k, v in world.minio.objects.items()}
    total = sum(len(o["body"]) for o in source_objects.values())

    # plan: counts and sizes of both sides, what a copy would do; nothing written anywhere, no report; Garage read
    # with the read-only key.
    result = world.run("plan")
    assert result.returncode == 2, result
    assert f"source      minio {MINIO_URL}/uploads: 9 objects, {tool.human(total)}" in result.stdout, result
    assert f"destination garage {GARAGE_URL}/plane-uploads: 0 objects, 0 B" in result.stdout, result
    assert "copy would write 9 missing" in result.stdout
    assert not world.minio.writes() and not world.garage.writes() and not world.reports_written(), "plan writes nothing"
    assert len([r for r in world.minio.requests if r[2].get("list-type") == "2"]) == 5, "every page of the listing"
    assert signers(world.garage) == {READ[0]}, "plan reads Garage with the read-only key"

    # copy: everything, with its stored headers and the recorded hash and source ETag; Garage written with Plane's key.
    mark = len(world.garage.requests)
    result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
    assert result.returncode == 0, result
    assert "minio -> garage: 9 copied" in result.stdout and "0 failed" in result.stdout, result
    assert signers(world.garage, mark) == {RUNTIME[0]}, "a copy to Garage uses Plane's own key (read and write)"
    for key, original in source_objects.items():
        copied = world.garage.objects[key]
        assert copied["body"] == original["body"], key
        recorded = {"x-amz-meta-sha256": hashlib.sha256(original["body"]).hexdigest(), "x-amz-meta-source-etag": original["etag"]}
        assert copied["headers"] == {**original["headers"], **recorded}, (key, copied["headers"])
    report = world.latest_report()
    assert report["status"] == "finished" and report["counts"]["copied"] == 9 and report["direction"] == "to-garage"
    assert {o["key"]: o["sha256"] for o in report["objects"]} == {k: hashlib.sha256(v["body"]).hexdigest() for k, v in source_objects.items()}

    # Idempotent and cheap: a second copy writes nothing and reads no object body (plain ETags equal; the multipart one
    # by its recorded source ETag, one HEAD).
    puts, reads = world.garage.puts, (len(world.minio.body_reads()), len(world.garage.body_reads()))
    result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
    assert result.returncode == 0 and "0 copied" in result.stdout and "9 already identical" in result.stdout, result
    assert world.garage.puts == puts and (len(world.minio.body_reads()), len(world.garage.body_reads())) == reads

    # verify: identical although the multipart ETag differs (content compared, not ETags); both sides read in full.
    result = world.run("verify")
    assert result.returncode == 0, result
    assert "9 of 9 objects identical" in result.stdout and "0 different" in result.stdout
    assert all(o["status"] == "identical" for o in world.latest_report()["objects"])

    # A truncated object, an altered one of the same size, a lost one and a wrong Content-Type all fail verify.
    keys = sorted(source_objects)
    world.garage.objects[keys[0]]["body"] = world.garage.objects[keys[0]]["body"][:-10]
    altered = bytearray(world.garage.objects[keys[1]]["body"])
    altered[0] ^= 0xFF
    world.garage.objects[keys[1]]["body"] = bytes(altered)
    del world.garage.objects[keys[2]]
    world.garage.objects[keys[3]]["headers"]["content-type"] = "application/octet-stream"
    result = world.run("verify")
    assert result.returncode == 1 and "4 different" in result.stdout, result
    statuses = {o["key"]: o["status"] for o in world.latest_report()["objects"]}
    assert statuses[keys[0]].startswith("DIFFERENT: size") and statuses[keys[1]] == "DIFFERENT: content differs (SHA-256)"
    assert statuses[keys[2]] == "DIFFERENT: missing on the destination" and "Content-Type" in statuses[keys[3]], statuses

    # --missing-only (the catch-up towards the live store): only the lost one is written; the truncated one (another
    # size) is reported and left alone (exit 3).
    result = world.run("copy", "--missing-only", PLANE_OBJECTS_APPROVED="yes")
    assert result.returncode == 3 and "1 copied" in result.stdout and "1 differing left alone" in result.stdout, result
    assert len(world.garage.objects[keys[0]]["body"]) == len(source_objects[keys[0]]["body"]) - 10, "a differing object is not replaced"
    assert [o["key"] for o in world.latest_report()["objects"] if o["status"].startswith("held")] == [keys[0]]

    # A plain copy repairs what its cheap comparison sees (the size); the altered and the retyped one kept their ETag
    # (damage on the destination, not a new upload), so they pass it, and verify still fails on them. --recheck reads
    # both sides and repairs them.
    result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
    assert result.returncode == 0 and "1 copied" in result.stdout and "8 already identical" in result.stdout, result
    assert world.run("verify").returncode == 1
    result = world.run("copy", "--recheck", PLANE_OBJECTS_APPROVED="yes")
    assert result.returncode == 0 and "2 copied" in result.stdout and "7 already identical" in result.stdout, result
    assert world.run("verify").returncode == 0

    # The source received no write and no delete, through every command above.
    assert not world.minio.writes(), world.minio.writes()
    assert world.minio.objects == source_objects, "the bundled store is unchanged"

    # The rollback's direction: Plane wrote to Garage after the switch; to-minio copies only that, Garage only read
    # (with the read-only key).
    world.garage.put(f"{WS}/z9-after-switch.png", os.urandom(3000), "image/png")
    forward = world.run("verify")
    assert forward.returncode == 0 and "1 only on the destination" in forward.stdout, "an object only on Garage is no difference"
    mark = len(world.garage.requests)
    plan = world.run("plan", "--direction", "to-minio")
    assert plan.returncode == 2 and "copy would write 1 missing" in plan.stdout, plan
    result = world.run("copy", "--direction", "to-minio", "--missing-only", PLANE_OBJECTS_APPROVED="yes")
    assert result.returncode == 0 and "garage -> minio: 1 copied" in result.stdout and "9 already identical" in result.stdout, result
    assert world.run("verify", "--direction", "to-minio").returncode == 0
    assert not [r for r in world.garage.requests[mark:] if r[0] not in ("GET", "HEAD")], "Garage only read on the way back"
    assert signers(world.garage, mark) == {READ[0]}, "Garage read with the read-only key"
    assert world.minio.objects[f"{WS}/z9-after-switch.png"]["headers"]["content-type"] == "image/png"
    assert not [r for r in world.minio.requests + world.garage.requests if r[0] == "DELETE"]


def interrupted():
    world = World()
    seed(world.minio)
    world.garage.fail_puts_after = 3  # the destination stops accepting writes after three objects
    result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
    assert result.returncode == 1 and "3 copied" in result.stdout and "6 failed" in result.stdout, result
    assert "run the copy again" in result.stderr
    assert world.latest_report()["counts"]["failed"] == 6
    assert world.run("verify").returncode == 1
    world.garage.fail_puts_after = None
    result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
    assert result.returncode == 0 and "6 copied" in result.stdout and "3 already identical" in result.stdout, result
    assert world.run("verify").returncode == 0
    assert not world.minio.writes()


def faults():
    """What a connection or a store can do wrong: each is a clean error with a report (marked aborted when the run did
    not finish), never a traceback, never a write to the source."""
    # A redirect is not followed: the signed headers never reach the other host.
    world = World()
    seed(world.minio)
    world.minio.redirect = True
    result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
    assert result.returncode == 1 and "HTTP 301" in result.stderr and "aborted" in result.stderr, result
    assert not world.handler.elsewhere, world.handler.elsewhere
    assert world.latest_report()["status"] == "aborted"

    # A body cut short (the port-forward dropping mid-object): that object fails, the others are copied, the report
    # is written; the next run copies it.
    world = World()
    seed(world.minio)
    cut = f"{WS}/a1b2-diagram.png"
    world.minio.truncated.add(cut)
    result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
    assert result.returncode == 1 and "8 copied" in result.stdout and "1 failed" in result.stdout, result
    assert "IncompleteRead" in {o["key"]: o["status"] for o in world.latest_report()["objects"]}[cut]
    world.minio.truncated.clear()
    assert world.run("copy", PLANE_OBJECTS_APPROVED="yes").returncode == 0 and world.run("verify").returncode == 0
    # ... and in verify: a difference, not a crash.
    world.garage.truncated.add(cut)
    result = world.run("verify")
    assert result.returncode == 1 and "1 different" in result.stdout, result
    world.garage.truncated.clear()

    # A listing that is not XML, and one that does not say whether it is complete: aborted, nothing written.
    for fault in ("not xml", "no flag"):
        world = World()
        seed(world.minio)
        if fault == "not xml":
            world.minio.listing_body = b"<html><body>502 Bad Gateway"
        else:
            world.minio.no_is_truncated = True
        result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
        assert result.returncode == 1 and ("not XML" if fault == "not xml" else "IsTruncated") in result.stderr, result
        assert not world.garage.writes() and world.latest_report()["status"] == "aborted"

    # An object changed on the source between the listing and its read (same size, other content; then another
    # size): failed, not copied; the next run copies the new content.
    world = World()
    seed(world.minio)
    changed, grown = f"{WS}/g7h8-meta.txt", f"{WS}/i9j0-empty.txt"
    world.minio.after_listing.append(lambda: world.minio.put(changed, b"HELLO", "text/plain"))
    world.minio.after_listing.append(lambda: world.minio.put(grown, b"now with content", "text/plain"))
    result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
    assert result.returncode == 1 and "2 failed" in result.stdout, result
    statuses = {o["key"]: o["status"] for o in world.latest_report()["objects"]}
    assert "changed since the listing" in statuses[changed] and "changed since the listing" in statuses[grown], statuses
    assert changed not in world.garage.objects and grown not in world.garage.objects
    assert world.run("copy", PLANE_OBJECTS_APPROVED="yes").returncode == 0
    assert world.garage.objects[changed]["body"] == b"HELLO"

    # Gone between the listing and the read: on the source it is nothing to copy; on the destination (its listing
    # said same size, another ETag) it is copied as missing.
    world.minio.put(f"{WS}/m1-deleted-in-plane.png", b"1" * 50, "image/png")
    world.minio.after_listing.append(lambda: world.minio.objects.pop(f"{WS}/m1-deleted-in-plane.png"))
    target = f"{WS}/a1b2-diagram.png"
    world.garage.objects[target]["etag"] = "0" * 32
    world.garage.after_listing.append(lambda: world.garage.objects.pop(target))
    result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
    assert result.returncode == 0 and "1 gone from the source" in result.stdout and "1 copied" in result.stdout, result
    statuses = {o["key"]: o["status"] for o in world.latest_report()["objects"]}
    assert statuses[target] == "copied (gone from the destination since its listing)", statuses[target]
    assert world.garage.objects[target]["body"] == world.minio.objects[target]["body"]

    # An object over the size the tool holds in memory: failed with the reason, not copied.
    world = World()
    seed(world.minio)
    limit, tool.MAX_OBJECT = tool.MAX_OBJECT, 100_000
    try:
        result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
    finally:
        tool.MAX_OBJECT = limit
    assert result.returncode == 1 and "1 failed" in result.stdout, result
    assert f"{WS}/e5f6-large.bin" not in world.garage.objects

    # An empty source is refused unless --allow-empty: "0 of 0 identical" proves nothing. A missing bucket is an error.
    world = World()
    for argv in (("plan",), ("verify",), ("copy",)):
        result = world.run(*argv, PLANE_OBJECTS_APPROVED="yes")
        assert result.returncode == 1 and "is empty" in result.stderr, (argv, result)
    allowed = world.run("verify", "--allow-empty")
    assert allowed.returncode == 0 and "0 of 0 objects identical" in allowed.stdout, allowed
    world.minio.bucket = "another"
    missing = world.run("verify", "--allow-empty")
    assert missing.returncode == 1 and "NoSuchBucket" in missing.stderr, missing


def cors():
    """CORS: planned, gated, put with the admin key on Garage only, read back; Plane's runtime key cannot put it."""
    world = World()
    plan = world.run("cors-plan")
    assert plan.returncode == 2 and "CORS on plane-uploads: none; would set" in plan.stdout, plan
    assert world.garage.cors is None
    done = world.run("cors", PLANE_OBJECTS_CORS_APPROVED="yes")
    assert done.returncode == 0 and "CORS on plane-uploads: set; read back" in done.stdout, done
    assert tool.cors_rules(world.garage.cors) == tool.cors_rules(tool.cors_document(CONFIG["cors"]))
    assert world.run("cors-plan").returncode == 0
    assert signers(world.garage) == {ADMIN[0]} and not world.minio.requests, "CORS: Garage, the admin key, nothing else"
    world.garage.cors = None
    runtime = world.run("cors", PLANE_OBJECTS_CORS_APPROVED="yes", PLANE_UPLOADS_ADMIN_ACCESS_KEY_ID=RUNTIME[0],
                        PLANE_UPLOADS_ADMIN_SECRET_ACCESS_KEY=RUNTIME[1])
    assert runtime.returncode == 1 and "AccessDenied" in runtime.stderr and world.garage.cors is None, runtime


def mirror():
    """The scheduled Garage -> MinIO mirror, after the switch: environment only, no report file; copies what is new or
    different, never deletes, finishes with a verify that must pass; a run with nothing new reads no object body."""
    world = World()
    seed(world.minio)
    assert world.run("copy", PLANE_OBJECTS_APPROVED="yes").returncode == 0  # the migration: Garage holds everything
    env = {**{e["name"]: e["value"] for e in CRONJOB["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["env"] if "value" in e},
           "PLANE_OBJECTS_GARAGE_URL": GARAGE_URL, "PLANE_OBJECTS_MINIO_URL": MINIO_URL, "MINIO_ROOT_USER": "plane",
           "MINIO_ROOT_PASSWORD": MINIO_PASSWORD, "PLANE_UPLOADS_ACCESS_KEY_ID": None, "PLANE_UPLOADS_SECRET_ACCESS_KEY": None,
           "PLANE_UPLOADS_ADMIN_ACCESS_KEY_ID": None, "PLANE_UPLOADS_ADMIN_SECRET_ACCESS_KEY": None}
    reports = len(world.reports_written())
    # Plane uploads to Garage (presigned POST: plain ETag, no recorded hash), deletes one attachment, and one object on
    # MinIO got damaged.
    world.garage.put(f"{WS}/n1-new-upload.png", os.urandom(4000), "image/png")
    deleted = f"{WS}/k0-cover.jpg"
    world.garage.objects.pop(deleted)
    damaged = f"{WS}/k1-cover.jpg"
    world.minio.objects[damaged]["body"] = b"x" * len(world.minio.objects[damaged]["body"])
    world.minio.objects[damaged]["etag"] = hashlib.md5(world.minio.objects[damaged]["body"]).hexdigest()
    mark = len(world.garage.requests)
    result = world.run("mirror", **env)
    assert result.returncode == 0, result
    assert result.stdout.startswith(f"mirror to-minio: source garage {GARAGE_URL}/plane-uploads -> destination minio {MINIO_URL}/uploads")
    assert "mirror: 2 copied" in result.stdout and "verify: 9 on Garage, 0 not on MinIO as on Garage, 1 only on MinIO (kept)" in result.stdout, result
    assert world.minio.objects[f"{WS}/n1-new-upload.png"]["body"] == world.garage.objects[f"{WS}/n1-new-upload.png"]["body"]
    assert world.minio.objects[damaged]["body"] == world.garage.objects[damaged]["body"], "what differs is overwritten"
    assert deleted in world.minio.objects, "an object deleted in Plane stays on MinIO"
    assert signers(world.garage, mark) == {READ[0]}, "Garage read with the read-only key"
    assert all(r[0] in ("GET", "HEAD") for r in world.garage.requests[mark:]), "Garage only read"
    assert len(world.reports_written()) == reports, "no report file"
    # Nothing new: listings and at most a HEAD per object, nothing written; the only bodies read are those of the one
    # object whose ETags cannot be compared (MinIO's original is multipart, Garage's copy single-part) and which carries
    # no recorded ETag on MinIO, since the mirror never rewrites what is identical. Plane's own uploads are single-part.
    reads, puts = (len(world.minio.body_reads()), len(world.garage.body_reads())), world.minio.puts
    again = world.run("mirror", **env)
    assert again.returncode == 0 and "mirror: 0 copied" in again.stdout, again
    read_now = {r[1] for r in (world.minio.body_reads()[reads[0]:] + world.garage.body_reads()[reads[1]:])}
    assert read_now <= {f"/uploads/{WS}/e5f6-large.bin", f"/plane-uploads/{WS}/e5f6-large.bin"}, read_now
    assert world.minio.puts == puts
    # A write that fails fails the run (the verify finds it missing too): the CronJob's Job fails, the alert fires.
    world.garage.put(f"{WS}/n2-another.png", os.urandom(100), "image/png")
    world.minio.fail_puts_after = world.minio.puts
    failed = world.run("mirror", **env)
    assert failed.returncode == 1 and "1 failed" in failed.stdout and "1 not on MinIO as on Garage" in failed.stdout, failed
    world.minio.fail_puts_after = None
    # Before the switch Garage is empty: the run fails (the alert test of the checklist's step 4).
    empty = World()
    result = empty.run("mirror", **env)
    assert result.returncode == 1 and "is empty" in result.stderr and not empty.minio.writes(), result
    # Only https to Garage.
    assert world.run("mirror", **{**env, "PLANE_OBJECTS_GARAGE_URL": "http://s3.test"}).returncode == 1

    # The weekly verify (verify.yaml's environment): both sides read in full, nothing written to either. Damage at
    # rest on MinIO with its metadata intact passes the mirror's cheap rule, every hour; the weekly run finds it.
    verify_env = {**env, **{e["name"]: e["value"] for e in VERIFY["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["env"]
                            if "value" in e}, "PLANE_OBJECTS_GARAGE_URL": GARAGE_URL, "PLANE_OBJECTS_MINIO_URL": MINIO_URL}
    world.garage.put(f"{WS}/n3-third.png", os.urandom(300), "image/png")
    assert world.run("mirror", **env).returncode == 0
    for fake in (world.minio, world.garage):  # all of it settled: the verify compares everything
        for found in fake.objects.values():
            found["modified"] = SETTLED
    clean = world.run("mirror-verify", **verify_env)
    assert clean.returncode == 0, clean
    assert clean.stdout.startswith(f"mirror-verify to-minio: source garage {GARAGE_URL}/plane-uploads -> destination minio {MINIO_URL}/uploads")
    assert "11 on Garage" in clean.stdout and "11 identical on MinIO (both read), 0 different" in clean.stdout, clean
    rotten = f"{WS}/k2-cover.jpg"
    body = bytearray(world.minio.objects[rotten]["body"])
    body[7] ^= 0x01
    world.minio.objects[rotten]["body"] = bytes(body)  # ETag, headers and recorded hash as they were
    assert world.run("mirror", **env).returncode == 0, "the cheap rule cannot see it"
    mark = (len(world.minio.requests), len(world.garage.requests))
    puts = world.minio.puts
    found = world.run("mirror-verify", **verify_env)
    assert found.returncode == 1 and "1 different" in found.stdout and f"DIFFERENT  {rotten}: content differs (SHA-256)" in found.stderr, found
    assert world.minio.puts == puts and not [r for r in world.minio.requests[mark[0]:] + world.garage.requests[mark[1]:] if r[0] not in ("GET", "HEAD")]
    assert f"/uploads/{rotten}" in {r[1] for r in world.minio.body_reads()[-11:]}, "MinIO's copy is read"
    assert signers(world.garage, mark[1]) == {READ[0]}
    assert len(world.reports_written()) == reports, "no report file"
    # MinIO's client refuses writes in this mode, not only the code path.
    garage_side, minio_side = None, None
    saved = dict(os.environ)
    os.environ.update({**world.env, **{k: v for k, v in verify_env.items() if v is not None}})
    try:
        with redirect_stdout(io.StringIO()):
            garage_side, minio_side = tool.mirror_sides("mirror-verify", writes=False)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    for side in (garage_side, minio_side):
        try:
            side.s3.request("PUT", side.bucket, "k", body=b"")
            raise AssertionError("a write went through")
        except PermissionError:
            pass
    # The repair stays manual: a copy to-minio with --recheck (MinIO is not live after the switch).
    world.position("garage")
    repaired = world.run("copy", "--direction", "to-minio", "--recheck", PLANE_OBJECTS_APPROVED="yes")
    assert repaired.returncode == 0 and "1 copied" in repaired.stdout, repaired
    assert world.run("mirror-verify", **verify_env).returncode == 0
    # An upload the mirror has not copied yet is within the grace: not a difference. An old object missing is one.
    world.garage.put(f"{WS}/n4-just-now.png", os.urandom(200), "image/png",
                     modified=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"))
    recent = world.run("mirror-verify", **verify_env)
    assert recent.returncode == 0 and "1 modified within 7200 s (not compared)" in recent.stdout, recent
    world.garage.put(f"{WS}/n5-old-missing.png", os.urandom(200), "image/png")
    missing = world.run("mirror-verify", **verify_env)
    assert missing.returncode == 1 and f"DIFFERENT  {WS}/n5-old-missing.png: missing on the destination" in missing.stderr, missing
    # Before the switch Garage is empty: the run fails, as the mirror's.
    assert World().run("mirror-verify", **verify_env).returncode == 1


def main():
    signature_reference()
    read_only()
    listings()
    reports()
    refusals()
    cors_round_trip()
    secret_env()
    standard_library_only()
    configuration()
    make_targets()
    migration()
    interrupted()
    faults()
    cors()
    mirror()
    live_store()
    no_proxy()
    print("PASS: plane-objects.py (no socket: urllib answered in-process by two fake S3 stores checking signatures, regions and "
          "each key's permissions) plans without writing, copies MinIO -> Garage with the stored headers (idempotent without "
          "reading bodies again, resumable, --missing-only holds what differs), verifies by size, SHA-256 and Content-Type "
          "reading both sides, copies back for a rollback, never writes to or deletes from its source, refuses redirects, "
          "plain http to Garage, empty sources and a direction from the environment, survives truncated bodies, bad "
          "listings, objects changed or gone meanwhile (reports 0600 in a 0700 directory, aborted runs too); the mirror "
          "runs on the standard library, overwrites only what differs, keeps what Plane deleted, fails on a failed write; "
          "the weekly mirror-verify reads both sides, writes nothing and finds damage the mirror cannot see; a copy into "
          "the live store needs --missing-only or --overwrite-live; no proxy is used; the Secret check reads key names only; "
          "CORS with the admin key only; signing matches AWS's published examples; settings, CronJob, alerts and Make "
          "targets agree")


if __name__ == "__main__":
    main()
