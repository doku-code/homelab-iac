#!/usr/bin/env python3
"""Offline tests of Plane's object-storage move (TASK-071): scripts/plane-objects.py against two fake S3 servers (the
bundled MinIO and Garage, each checking Signature V4 and its own region), the settings of
services/plane/object-store.yaml against Garage's bucket file, the edge and Plane's values, the Make gates and the
data-service exception. Nothing reaches MinIO, Garage, the store or the network.

The cases with the fake servers listen on 127.0.0.1 and skip themselves in the merge gate's steps unit
(MERGE_GATE_NO_LOOPBACK=1); CI runs them.
"""
import datetime
import hashlib
import importlib.util
import json
import os
import pty
import re
import stat
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import xml.sax.saxutils
from base64 import b64decode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = [sys.executable, str(ROOT / "scripts/plane-objects.py")]
CONFIG = yaml.safe_load((ROOT / "services/plane/object-store.yaml").read_text())
MINIO_PASSWORD = "c3" * 32  # shapes of the real values, not values
GARAGE_ID, GARAGE_SECRET = "GK" + "f6" * 12, "a7" * 32
sys.dont_write_bytecode = True


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


tool = module("plane_objects", "scripts/plane-objects.py")
selftest = module("garage_selftest", "scripts/garage-selftest.py")


SKIPPED = []


def loopback_skipped(case):
    if os.environ.get("MERGE_GATE_NO_LOOPBACK") == "1":  # the merge gate's steps unit denies localhost (TASK-064)
        print(f"SKIPPED {case}: no loopback in the merge gate's steps unit (CI runs it)")
        SKIPPED.append(case)
        return True
    return False


# ------------------------------------------------------------------------------------------------- the fake S3

class FakeS3:
    """One S3 server with one bucket: Signature V4 checked against its one key and region, ListObjectsV2 in pages of
    two, objects with their stored headers, CORS. Every request is recorded; faults on demand."""

    def __init__(self, bucket, region, access, secret):
        self.bucket, self.region, self.access, self.secret = bucket, region, access, secret
        self.objects = {}  # key -> {"body": bytes, "headers": {...}, "etag": str}
        self.cors = None
        self.requests = []  # (method, path, query)
        self.fail_puts_after = None  # fail every PUT after this many succeeded (an interrupted copy)
        self.puts = 0
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.handler())
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def put(self, key, body, content_type="application/octet-stream", etag=None, **extra):
        self.objects[key] = {"body": body, "headers": {"content-type": content_type, **extra},
                             "etag": etag or hashlib.md5(body).hexdigest()}

    def writes(self):
        return [r for r in self.requests if r[0] not in ("GET", "HEAD")]

    def signed(self, handler, method, path, query, body):
        found = re.fullmatch(r"AWS4-HMAC-SHA256 Credential=([^/]+)/(\d{8})/([^/]+)/s3/aws4_request, SignedHeaders=([^,]+), "
                             r"Signature=([0-9a-f]{64})", handler.headers.get("Authorization", ""))
        if not found or found.group(1) != self.access or found.group(3) != self.region:
            return False
        if handler.headers["x-amz-content-sha256"] != hashlib.sha256(body).hexdigest():
            return False
        now = datetime.datetime.strptime(handler.headers["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=datetime.timezone.utc)
        headers = {name: handler.headers[name] for name in found.group(4).split(";")}
        expected = selftest.authorization(method, handler.headers["host"], urllib.parse.unquote(path), query, headers,
                                          handler.headers["x-amz-content-sha256"], self.access, self.secret, self.region, now)
        return expected == handler.headers["Authorization"]

    def handler(self):
        s3 = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self, method):
                parts = urllib.parse.urlsplit(self.path)
                query = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                s3.requests.append((method, urllib.parse.unquote(parts.path), query))
                if not s3.signed(self, method, parts.path, query, body):
                    return self.error(403, "SignatureDoesNotMatch")
                bucket, _, key = urllib.parse.unquote(parts.path).lstrip("/").partition("/")
                if bucket != s3.bucket:
                    return self.error(403, "AccessDenied")
                if "cors" in query:
                    if method == "GET":
                        return self.reply(200, s3.cors) if s3.cors else self.error(404, "NoSuchCORSConfiguration")
                    if method == "PUT" and b64decode(self.headers["content-md5"]) == hashlib.md5(body).digest():
                        s3.cors = body
                        return self.reply(200, b"")
                    return self.error(400, "InvalidRequest")
                if method == "GET" and not key:
                    return self.listing(query)
                if method == "GET":
                    found = s3.objects.get(key)
                    if not found:
                        return self.error(404, "NoSuchKey")
                    return self.reply(200, found["body"], {**found["headers"], "ETag": f'"{found["etag"]}"'})
                if method == "PUT" and key:
                    if s3.fail_puts_after is not None and s3.puts >= s3.fail_puts_after:
                        return self.error(500, "InternalError")
                    if b64decode(self.headers.get("content-md5", "")) != hashlib.md5(body).digest():
                        return self.error(400, "BadDigest")
                    s3.puts += 1
                    kept = {k.lower(): v for k, v in self.headers.items()
                            if k.lower() in tool.KEPT_HEADERS or k.lower().startswith("x-amz-meta-")}
                    s3.objects[key] = {"body": body, "headers": kept, "etag": hashlib.md5(body).hexdigest()}
                    return self.reply(200, b"", {"ETag": f'"{hashlib.md5(body).hexdigest()}"'})
                return self.error(400, "NotImplemented")

            def listing(self, query):
                keys = sorted(s3.objects)
                start = int(query.get("continuation-token", "0"))
                page = keys[start:start + 2]  # pages of two: the tool must follow continuation tokens
                more = start + 2 < len(keys)
                contents = "".join(f"<Contents><Key>{xml.sax.saxutils.escape(k)}</Key><Size>{len(s3.objects[k]['body'])}</Size>"
                                   f"<ETag>&quot;{s3.objects[k]['etag']}&quot;</ETag></Contents>" for k in page)
                token = f"<NextContinuationToken>{start + 2}</NextContinuationToken>" if more else ""
                text = (f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Name>{s3.bucket}</Name>'
                        f"<IsTruncated>{'true' if more else 'false'}</IsTruncated>{token}{contents}</ListBucketResult>")
                self.reply(200, text.encode(), {"Content-Type": "application/xml"})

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

            def do_HEAD(self):
                self.answer("HEAD")

            def do_PUT(self):
                self.answer("PUT")

            def do_POST(self):
                self.answer("POST")

            def do_DELETE(self):
                self.answer("DELETE")

            def log_message(self, *_):
                pass
        return Handler


class World:
    """The two fakes, named and keyed as services/plane/object-store.yaml says, and a report directory."""

    def __init__(self):
        stores = CONFIG["stores"]
        self.minio = FakeS3(stores["minio"]["bucket"], stores["minio"]["region"], stores["minio"]["access_key_id"], MINIO_PASSWORD)
        self.garage = FakeS3(stores["garage"]["bucket"], stores["garage"]["region"], GARAGE_ID, GARAGE_SECRET)
        self.reports = Path(tempfile.mkdtemp(prefix="plane-objects-reports-")) / "reports"
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith(("PLANE_", "MERGE_GATE"))},
                    "PLANE_MINIO_ROOT_PASSWORD": MINIO_PASSWORD, "PLANE_UPLOADS_ACCESS_KEY_ID": GARAGE_ID,
                    "PLANE_UPLOADS_SECRET_ACCESS_KEY": GARAGE_SECRET, "PLANE_OBJECTS_MINIO_URL": self.minio.url,
                    "PLANE_OBJECTS_GARAGE_URL": self.garage.url, "PLANE_OBJECTS_REPORT_DIR": str(self.reports)}

    def run(self, *args, **env):
        result = subprocess.run([*SCRIPT, *args], capture_output=True, text=True, env={**self.env, **env}, timeout=120)
        printed = result.stdout + result.stderr
        assert MINIO_PASSWORD not in printed and GARAGE_SECRET not in printed, "a secret is never printed"
        assert "Traceback" not in printed, printed
        return result

    def latest_report(self):
        reports = sorted(self.reports.glob("*.json"), key=lambda p: p.stat().st_mtime_ns)
        report = reports[-1]
        assert stat.S_IMODE(report.stat().st_mode) == 0o600 and stat.S_IMODE(self.reports.stat().st_mode) == 0o700
        text = report.read_text()
        assert MINIO_PASSWORD not in text and GARAGE_SECRET not in text and GARAGE_ID not in text, "no credential in a report"
        return json.loads(text)

    def close(self):
        self.minio.close()
        self.garage.close()


def seed(minio):
    """Objects shaped like Plane's: workspace/uuid-name keys, a name with spaces and non-ASCII, a disposition, user
    metadata, a multipart-style ETag (which no other implementation reproduces), an empty object, five pages."""
    ws = "1f0e3c2a-0000-4000-8000-000000000001"
    minio.put(f"{ws}/a1b2-diagram.png", os.urandom(70_000), "image/png")
    minio.put(f"{ws}/c3d4-Weekly notes (draft) ä.pdf", os.urandom(5_000), "application/pdf",
              **{"content-disposition": 'attachment; filename="notes.pdf"'})
    minio.put(f"{ws}/e5f6-large.bin", os.urandom(6 * 1024 * 1024), etag=hashlib.md5(b"parts").hexdigest() + "-2")
    minio.put(f"{ws}/g7h8-meta.txt", b"hello", "text/plain", **{"x-amz-meta-origin": "plane"})
    minio.put(f"{ws}/i9j0-empty.txt", b"", "text/plain")
    for n in range(4):
        minio.put(f"{ws}/k{n}-cover.jpg", os.urandom(1000 + n), "image/jpeg")


# --------------------------------------------------------------------------------------------------- the cases

def migration():
    if loopback_skipped("migration"):
        return
    world = World()
    try:
        seed(world.minio)
        source_objects = {k: dict(v) for k, v in world.minio.objects.items()}

        # plan: counts and sizes of both sides, what a copy would do; nothing written anywhere, no report.
        result = world.run("plan")
        assert result.returncode == 2, result.stdout + result.stderr
        total = sum(len(o["body"]) for o in source_objects.values())
        assert f"source      minio {world.minio.url}/uploads: 9 objects, {tool.human(total)}" in result.stdout, result.stdout
        assert f"destination garage {world.garage.url}/plane-uploads: 0 objects, 0 B" in result.stdout, result.stdout
        assert "copy would write 9 missing" in result.stdout
        assert not world.minio.writes() and not world.garage.writes() and not world.reports.exists(), "plan writes nothing"
        listed = [r for r in world.minio.requests if r[2].get("list-type") == "2"]
        assert len(listed) == 5, "every page of the listing (pages of two)"

        # copy needs its approval; without it nothing is asked of either store.
        before = len(world.minio.requests) + len(world.garage.requests)
        refused = world.run("copy")
        assert refused.returncode == 1 and "PLANE_OBJECTS_APPROVED=yes" in refused.stderr
        assert len(world.minio.requests) + len(world.garage.requests) == before

        # copy: everything, with its stored headers; the source only read.
        result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "minio -> garage: 9 copied" in result.stdout and "0 failed" in result.stdout, result.stdout
        for key, original in source_objects.items():
            copied = world.garage.objects[key]
            assert copied["body"] == original["body"], key
            assert copied["headers"] == original["headers"], (key, copied["headers"], original["headers"])
        report = world.latest_report()
        assert report["copied"] == 9 and report["direction"] == "to-garage" and report["source"] == {"store": "minio", "bucket": "uploads"}
        assert {o["key"]: o["sha256"] for o in report["objects"]} == {k: hashlib.sha256(v["body"]).hexdigest() for k, v in source_objects.items()}

        # Idempotent: a second copy reads both sides and writes nothing.
        puts = world.garage.puts
        result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
        assert result.returncode == 0 and "0 copied" in result.stdout and "9 already identical" in result.stdout, result.stdout
        assert world.garage.puts == puts

        # verify: identical although the multipart ETag differs (content compared, not ETags).
        assert world.minio.objects[next(k for k in source_objects if "large" in k)]["etag"].endswith("-2")
        result = world.run("verify")
        assert result.returncode == 0, result.stdout + result.stderr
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
        assert result.returncode == 1, result.stdout
        assert "4 different" in result.stdout, result.stdout
        statuses = {o["key"]: o["status"] for o in world.latest_report()["objects"]}
        assert statuses[keys[0]].startswith("DIFFERENT: size") and statuses[keys[1]] == "DIFFERENT: content differs (SHA-256)"
        assert statuses[keys[2]] == "DIFFERENT: missing on the destination" and "Content-Type" in statuses[keys[3]], statuses

        # copy repairs exactly those four.
        result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
        assert result.returncode == 0 and "4 copied" in result.stdout and "5 already identical" in result.stdout, result.stdout
        assert world.run("verify").returncode == 0

        # The source received no write and no delete, through every command above.
        assert not world.minio.writes(), world.minio.writes()
        assert world.minio.objects == source_objects, "the bundled store is unchanged"

        # The rollback's direction: Plane wrote to Garage after the switch; to-minio copies only that, Garage only read.
        world.garage.put("1f0e3c2a-0000-4000-8000-000000000001/z9-after-switch.png", os.urandom(3000), "image/png")
        forward = world.run("verify")
        assert forward.returncode == 0 and "1 only on the destination" in forward.stdout, "an object only on Garage is no difference"
        garage_requests = len(world.garage.requests)
        plan = world.run("plan", "--direction", "to-minio")
        assert plan.returncode == 2 and "copy would write 1 missing" in plan.stdout, plan.stdout
        result = world.run("copy", "--direction", "to-minio", PLANE_OBJECTS_APPROVED="yes")
        assert result.returncode == 0 and "garage -> minio: 1 copied" in result.stdout and "9 already identical" in result.stdout, result.stdout
        assert world.run("verify", PLANE_OBJECTS_DIRECTION="to-minio").returncode == 0
        assert not [r for r in world.garage.requests[garage_requests:] if r[0] not in ("GET", "HEAD")], "Garage only read on the way back"
        assert world.minio.objects["1f0e3c2a-0000-4000-8000-000000000001/z9-after-switch.png"]["headers"]["content-type"] == "image/png"
        assert not [r for r in world.minio.requests if r[0] == "DELETE"] and not [r for r in world.garage.requests if r[0] == "DELETE"]
    finally:
        world.close()


def interrupted():
    if loopback_skipped("interrupted"):
        return
    world = World()
    try:
        seed(world.minio)
        world.garage.fail_puts_after = 3  # the destination stops accepting writes after three objects
        result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
        assert result.returncode == 1 and "3 copied" in result.stdout and "6 failed" in result.stdout, result.stdout + result.stderr
        assert "run the copy again" in result.stderr
        assert world.latest_report()["failed"] == 6
        assert world.run("verify").returncode == 1
        # Resumed: the three already there are skipped, the rest copied.
        world.garage.fail_puts_after = None
        result = world.run("copy", PLANE_OBJECTS_APPROVED="yes")
        assert result.returncode == 0 and "6 copied" in result.stdout and "3 already identical" in result.stdout, result.stdout
        assert world.run("verify").returncode == 0
        assert not world.minio.writes()
    finally:
        world.close()


def credentials_and_cors():
    if loopback_skipped("credentials_and_cors"):
        return
    world = World()
    try:
        # Without a credential: an error naming the variable, no request.
        missing = world.run("plan", PLANE_UPLOADS_SECRET_ACCESS_KEY="")
        assert missing.returncode == 1 and "PLANE_UPLOADS_SECRET_ACCESS_KEY" in missing.stderr and "/plane" in missing.stderr
        assert not world.minio.requests and not world.garage.requests
        # A wrong key is a clean error (the fake refuses the signature), not a traceback.
        wrong = world.run("plan", PLANE_MINIO_ROOT_PASSWORD="wrong")
        assert wrong.returncode == 1 and "SignatureDoesNotMatch" in wrong.stderr
        assert world.run("plan", "--direction", "sideways").returncode == 1

        # CORS: planned, gated, put with Plane's own key on Garage only, read back; then nothing to do.
        world.minio.requests.clear()
        plan = world.run("cors-plan")
        assert plan.returncode == 2 and "CORS on plane-uploads: none; would set" in plan.stdout, plan.stdout
        assert world.garage.cors is None
        refused = world.run("cors")
        assert refused.returncode == 1 and "PLANE_OBJECTS_CORS_APPROVED=yes" in refused.stderr and world.garage.cors is None
        done = world.run("cors", PLANE_OBJECTS_CORS_APPROVED="yes")
        assert done.returncode == 0 and "CORS on plane-uploads: set" in done.stdout, done.stdout + done.stderr
        assert tool.cors_rules(world.garage.cors) == [{
            "AllowedHeader": ["*"], "AllowedMethod": ["GET", "HEAD", "POST", "PUT"], "AllowedOrigin": ["https://plane.doku-lab.net"],
            "ExposeHeader": ["ETag"], "MaxAgeSeconds": ["3600"]}]
        assert world.run("cors-plan").returncode == 0
        assert not world.minio.requests, "CORS concerns Garage only"
    finally:
        world.close()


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
    assert set(re.findall(r'\.request\("([A-Z]+)"', (ROOT / "scripts/plane-objects.py").read_text())) <= {"GET", "PUT", "HEAD"}
    assert "DELETE" not in (ROOT / "scripts/plane-objects.py").read_text(), "the tool never deletes"


def secret_env():
    """secret-env writes credentials to a pipe only, and fails without the key it needs."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_")}
    env.update(PLANE_MINIO_ROOT_PASSWORD=MINIO_PASSWORD)
    piped = subprocess.run([*SCRIPT, "secret-env", "plane-minio"], capture_output=True, text=True, env=env)
    assert piped.returncode == 0 and f"MINIO_ROOT_PASSWORD={MINIO_PASSWORD}\n" in piped.stdout
    primary, secondary = pty.openpty()
    try:
        terminal = subprocess.run([*SCRIPT, "secret-env", "plane-minio"], stdout=secondary, stderr=subprocess.PIPE, text=True, env=env)
    finally:
        os.close(secondary)
        os.close(primary)
    assert terminal.returncode == 1 and "pipe only" in terminal.stderr
    unknown = subprocess.run([*SCRIPT, "secret-env", "plane-other"], capture_output=True, text=True, env=env)
    assert unknown.returncode == 1


def configuration():
    """The committed settings agree with Garage's bucket file, the edge, Plane's values and the data-service policy."""
    # Either position may be committed (the switch is its own one-line change, the guide's checklist); in both the
    # bundled store stays defined below.
    assert CONFIG["store"] in ("minio", "garage")
    tool.load()  # the file passes the tool's own checks
    garage, minio = CONFIG["stores"]["garage"], CONFIG["stores"]["minio"]
    buckets = yaml.safe_load((ROOT / "services/garage/buckets.yaml").read_text())
    assert buckets["buckets"][garage["bucket"]]["grants"] == {"plane-uploads": ["read", "write", "owner"]}
    assert buckets["keys"]["plane-uploads"] == {"store": "/plane"}, "Plane's own key, in Plane's store path"
    assert (garage["access_key_env"], garage["secret_env"]) == ("PLANE_UPLOADS_ACCESS_KEY_ID", "PLANE_UPLOADS_SECRET_ACCESS_KEY"), \
        "the names garage-buckets.py writes for the key plane-uploads"
    assert garage["endpoint"] == garage["migration_url"] == "https://s3.doku-lab.net" and garage["region"] == "garage"
    edge = {s["name"]: s for s in yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"]}
    assert edge["s3"]["backend"] == "http://192.168.0.13:30188" and edge["s3"].get("lan_only") is True, \
        "the browser reaches Garage through the edge's s3 route, LAN only like Plane's"
    values = yaml.safe_load((ROOT / "services/plane/values.yaml").read_text())
    assert CONFIG["cors"]["origins"] == [f"https://{values['ingress']['appHost']}"], "the CORS origin is Plane's own name"
    assert {"POST", "GET"} <= set(CONFIG["cors"]["methods"]), "presigned POST uploads and presigned GET downloads"
    assert minio["bucket"] == values["env"]["docstore_bucket"] and minio["endpoint"] == "http://plane-minio:9000"
    assert minio["migration_url"].startswith("http://127.0.0.1:"), "MinIO is reached through a port-forward, never routed"
    # The bundled store stays defined and its exception stays until it is retired by the operator's decision.
    assert values["minio"]["local_setup"] is True and values["minio"]["storageClass"] == "nvme-shared"
    exceptions = yaml.safe_load((ROOT / "services/data-services-exceptions.yaml").read_text())["exceptions"]
    (plane,) = [e for e in exceptions if (e["service"], e["component"]) == ("plane", "object-storage")]
    assert plane["task"] == "TASK-071", plane


def make_targets():
    makefile = (ROOT / "Makefile").read_text()
    assert re.search(r"^PLANE_OBJECTS_DIRECTION := to-garage$", makefile, re.M)
    for target, guard in (("plane-objects-copy", "PLANE_OBJECTS_APPROVED"), ("plane-objects-cors", "PLANE_OBJECTS_CORS_APPROVED")):
        refused = subprocess.run(["make", "--no-print-directory", target], cwd=ROOT, capture_output=True, text=True,
                                 env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"})
        assert refused.returncode != 0 and f"{guard}=yes" in refused.stderr, (target, refused.stderr)
    assert "tests/plane-objects.py" in makefile
    workflow = (ROOT / ".forgejo/workflows/validate.yml").read_text()
    assert "run: .venv/bin/python tests/plane-objects.py" in workflow, "CI runs this test"


def main():
    read_only()
    secret_env()
    configuration()
    make_targets()
    migration()
    interrupted()
    credentials_and_cors()
    if SKIPPED:
        print(f"PASS: settings, read-only source client, secret-env and Make gates; skipped here: {', '.join(SKIPPED)}")
        return
    print("PASS: plane-objects.py plans without writing, copies MinIO -> Garage with the stored headers (idempotent, resumable "
          "after an interrupted copy), verifies by size, SHA-256 and Content-Type reading both sides (truncated, altered, lost and "
          "retyped objects fail), copies back Garage -> MinIO for a rollback, never writes to or deletes from its source, writes "
          "0600 reports without credentials, puts the CORS rule with Plane's own key; the settings agree with Garage's buckets, "
          "the edge, Plane's values and the data-service exception")


if __name__ == "__main__":
    main()
