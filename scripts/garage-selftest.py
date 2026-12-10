#!/usr/bin/env python3
"""S3 self-test of Garage through its public name (TASK-068), with the two scoped keys of services/garage/buckets.yaml.

  scripts/secrets.py run /garage-selftest -- .venv/bin/python scripts/garage-selftest.py

With key A on bucket A: upload, download with checksum comparison, list, a multipart upload (two parts) whose
download matches, delete. Then the refusals: key A cannot write, read or list bucket B, and sees only its own in its
bucket list (and the same for key B on bucket A). Each check prints PASS or FAIL; exit 0 only when all pass. Objects
live under a prefix unique to the run and are deleted at the end, also after a failure.

The S3 client is a small Signature V4 implementation on the standard library (path-style addressing, payload
signed with its SHA-256): boto3 is not among the repository's requirements, and the test needs nine requests.
A redirect is never followed (it would hand the signed headers to another host): a 3xx answer is an error. No proxy
from the environment is used either.
Environment: GARAGE_SELFTEST_A_ACCESS_KEY_ID, GARAGE_SELFTEST_A_SECRET_ACCESS_KEY, the same for B (store path
/garage-selftest); optional GARAGE_S3_URL (default https://s3.doku-lab.net), GARAGE_S3_REGION (default garage).
"""
import base64
import datetime
import hashlib
import hmac
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import http_json  # noqa: E402 - the scripts' redirect rule (scripts/http_json.py)

DEFAULT_URL = "https://s3.doku-lab.net"
DEFAULT_REGION = "garage"
BUCKETS = {"a": "garage-selftest-a", "b": "garage-selftest-b"}
PART = 5 * 1024 * 1024  # S3's smallest part but the last
UNRESERVED = "-_.~"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def sign(key, message):
    return hmac.new(key, message.encode(), hashlib.sha256).digest()


def quote(value, safe=UNRESERVED):
    return urllib.parse.quote(value, safe=safe)


def authorization(method, host, path, query, headers, payload_hash, access_key, secret_key, region, now):
    """The Authorization header of AWS Signature Version 4 for S3; headers must hold every header to sign
    (host, x-amz-date, x-amz-content-sha256 and any other), lower-case names."""
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    day = amz_date[:8]
    canonical_query = "&".join(f"{quote(k)}={quote(v)}" for k, v in sorted(query.items()))
    names = sorted(headers)
    canonical_headers = "".join(f"{n}:{' '.join(str(headers[n]).split())}\n" for n in names)
    signed = ";".join(names)
    canonical = "\n".join([method, quote(path, safe=UNRESERVED + "/"), canonical_query, canonical_headers, signed, payload_hash])
    scope = f"{day}/{region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, sha256(canonical.encode())])
    key = sign(sign(sign(sign(("AWS4" + secret_key).encode(), day), region), "s3"), "aws4_request")
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    return f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed}, Signature={signature}"


# Extra urllib handlers for every client (the tests answer from an in-process fake through one; empty otherwise).
HANDLERS = []


def opener():
    # Redirects "never" (scripts/http_json.py): a 3xx is an answer, never followed: urllib would resend the signed
    # headers (Authorization, x-amz-date, x-amz-content-sha256) to whatever host the Location names, a signature
    # replayable there for about 15 minutes. proxies=False: no proxy from the environment (http_proxy and the like):
    # the signed requests, plain http to the port-forward included, go to the address named and nowhere else.
    return http_json.opener("never", proxies=False, handlers=HANDLERS)


class S3Error(Exception):
    def __init__(self, status, code, message):
        super().__init__(f"HTTP {status} {code}: {message}")
        self.status, self.code = status, code


class S3:
    """Path-style S3 requests signed with one key."""

    def __init__(self, url, region, access_key, secret_key, timeout=120):
        parts = urllib.parse.urlsplit(url)
        self.base, self.host = f"{parts.scheme}://{parts.netloc}", parts.netloc
        self.region, self.access_key, self.secret_key, self.timeout = region, access_key, secret_key, timeout

    def request(self, method, bucket="", key="", query=None, body=b"", headers=None):
        query = query or {}
        path = "/" + "/".join(part for part in (bucket, key) if part) if bucket else "/"
        now = datetime.datetime.now(datetime.timezone.utc)
        payload_hash = sha256(body)
        signed = {"host": self.host, "x-amz-date": now.strftime("%Y%m%dT%H%M%SZ"), "x-amz-content-sha256": payload_hash}
        signed.update({k.lower(): v for k, v in (headers or {}).items()})
        signed["authorization"] = authorization(method, self.host, path, query, {k: v for k, v in signed.items()},
                                                payload_hash, self.access_key, self.secret_key, self.region, now)
        url = self.base + quote(path, safe=UNRESERVED + "/") + ("?" + "&".join(f"{quote(k)}={quote(v)}" for k, v in sorted(query.items())) if query else "")
        sent = {k: v for k, v in signed.items() if k != "host"}
        request = urllib.request.Request(url, data=body if method in ("PUT", "POST") else None, method=method, headers=sent)
        try:
            with opener().open(request, timeout=self.timeout) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as error:
            text = error.read()
            code, message = "", error.reason
            try:
                root = ElementTree.fromstring(text)
                code, message = root.findtext("Code") or "", root.findtext("Message") or message
            except ElementTree.ParseError:
                pass
            raise S3Error(error.code, code, message) from None

    def put(self, bucket, key, body):
        md5 = base64.b64encode(hashlib.md5(body).digest()).decode()
        return self.request("PUT", bucket, key, body=body, headers={"content-md5": md5, "content-type": "application/octet-stream"})[1]

    def get(self, bucket, key):
        return self.request("GET", bucket, key)[2]

    def delete(self, bucket, key):
        return self.request("DELETE", bucket, key)[0]

    def list(self, bucket, prefix):
        root = ElementTree.fromstring(self.request("GET", bucket, query={"list-type": "2", "prefix": prefix})[2])
        return sorted(element.text for element in root.iter() if element.tag.endswith("}Key") or element.tag == "Key")

    def buckets(self):
        root = ElementTree.fromstring(self.request("GET")[2])
        return sorted(element.text for element in root.iter() if element.tag.endswith("}Name") or element.tag == "Name")

    def multipart(self, bucket, key, parts):
        root = ElementTree.fromstring(self.request("POST", bucket, key, query={"uploads": ""})[2])
        upload = next(element.text for element in root.iter() if element.tag.endswith("UploadId"))
        try:
            etags = []
            for number, part in enumerate(parts, 1):
                headers = self.request("PUT", bucket, key, query={"partNumber": str(number), "uploadId": upload}, body=part)[1]
                etags.append({k.lower(): v for k, v in headers.items()}["etag"])
            listing = "".join(f"<Part><PartNumber>{n}</PartNumber><ETag>{e}</ETag></Part>" for n, e in enumerate(etags, 1))
            body = f"<CompleteMultipartUpload>{listing}</CompleteMultipartUpload>".encode()
            self.request("POST", bucket, key, query={"uploadId": upload}, body=body)
        except Exception:
            try:
                self.request("DELETE", bucket, key, query={"uploadId": upload})
            except S3Error:
                pass
            raise
        return etags


def refused(call):
    """(ok, what happened): ok only when Garage refuses the request for lack of permission, HTTP 403 with the S3
    error code AccessDenied. Anything else is not that proof: a success or a 404 (the request got past the permission
    check), SignatureDoesNotMatch or InvalidAccessKeyId (the key itself is wrong), a proxy's 403 without an S3
    error, a connection error."""
    try:
        call()
    except S3Error as error:
        return error.status == 403 and error.code == "AccessDenied", f"HTTP {error.status} {error.code or 'without an S3 error code'}"
    except (urllib.error.URLError, OSError) as error:
        return False, f"no answer: {error}"
    return False, "accepted"


def run(clients, report, created):
    """The checks on two clients {'a': S3, 'b': S3}; report(name, ok, detail). Every object it writes is kept in
    created as (client, bucket, key), so that it is deleted even when a request fails half-way."""
    a, b = clients["a"], clients["b"]
    prefix = f"selftest-{int(time.time())}-{os.getpid()}/"
    small = os.urandom(64 * 1024)
    large = [os.urandom(PART), os.urandom(1024 * 1024)]

    # An object in bucket B, so that key A's read of bucket B asks for something that exists.
    b.put(BUCKETS["b"], prefix + "marker.bin", b"marker")
    created.append(("b", BUCKETS["b"], prefix + "marker.bin"))
    report("key B writes its own bucket", b.list(BUCKETS["b"], prefix) == [prefix + "marker.bin"], prefix)

    headers = {k.lower(): v for k, v in a.put(BUCKETS["a"], prefix + "small.bin", small).items()}
    created.append(("a", BUCKETS["a"], prefix + "small.bin"))
    report("upload with Content-MD5", headers.get("etag", "").strip('"') == hashlib.md5(small).hexdigest(), "ETag is the MD5 of the body")
    report("download matches (SHA-256)", sha256(a.get(BUCKETS["a"], prefix + "small.bin")) == sha256(small), f"{len(small)} bytes")
    report("list shows the object", a.list(BUCKETS["a"], prefix) == [prefix + "small.bin"], prefix)

    a.multipart(BUCKETS["a"], prefix + "large.bin", large)
    created.append(("a", BUCKETS["a"], prefix + "large.bin"))
    whole = b"".join(large)
    report("multipart upload, download matches (SHA-256)", sha256(a.get(BUCKETS["a"], prefix + "large.bin")) == sha256(whole),
           f"2 parts, {len(whole)} bytes")

    report("delete", a.delete(BUCKETS["a"], prefix + "small.bin") == 204 and a.list(BUCKETS["a"], prefix) == [prefix + "large.bin"],
           "the object is gone from the listing")
    created.remove(("a", BUCKETS["a"], prefix + "small.bin"))

    existing = {"a": prefix + "large.bin", "b": prefix + "marker.bin"}
    for one, other in (("a", "b"), ("b", "a")):
        client, bucket = clients[one], BUCKETS[other]
        created.append((one, bucket, prefix + "intruder.bin"))  # only there if the refusal fails
        report(f"key {one.upper()} cannot write bucket {other.upper()}", *refused(lambda: client.put(bucket, prefix + "intruder.bin", b"x")))
        report(f"key {one.upper()} cannot list bucket {other.upper()}", *refused(lambda: client.list(bucket, "")))
        report(f"key {one.upper()} cannot read bucket {other.upper()}", *refused(lambda: client.get(bucket, existing[other])))
        listed = client.buckets()
        report(f"key {one.upper()} sees its own bucket and not bucket {other.upper()}", BUCKETS[one] in listed and bucket not in listed,
               f"ListBuckets: {', '.join(listed) or 'nothing'}")


def main():
    names = [f"GARAGE_SELFTEST_{side}_{part}" for side in "AB" for part in ("ACCESS_KEY_ID", "SECRET_ACCESS_KEY")]
    missing = [name for name in names if not os.environ.get(name)]
    if missing:
        print(f"garage-selftest: not in the environment: {', '.join(missing)} (store path /garage-selftest)", file=sys.stderr)
        sys.exit(2)
    url, region = os.environ.get("GARAGE_S3_URL", DEFAULT_URL), os.environ.get("GARAGE_S3_REGION", DEFAULT_REGION)
    clients = {side.lower(): S3(url, region, os.environ[f"GARAGE_SELFTEST_{side}_ACCESS_KEY_ID"], os.environ[f"GARAGE_SELFTEST_{side}_SECRET_ACCESS_KEY"])
               for side in "AB"}
    results = []

    def report(name, ok, detail):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {name} ({detail})")

    created = []
    try:
        run(clients, report, created)
    except (S3Error, urllib.error.URLError, OSError) as error:
        report("S3 requests", False, str(error))
    finally:
        for side, bucket, key in created:
            try:
                clients[side].delete(bucket, key)
            except S3Error as error:
                if error.status != 403:  # a refused intruder object was never written
                    print(f"cleanup: {bucket}/{key} not deleted ({error})", file=sys.stderr)
            except (urllib.error.URLError, OSError) as error:
                print(f"cleanup: {bucket}/{key} not deleted ({error})", file=sys.stderr)
    print(f"{sum(results)} of {len(results)} checks passed against {url}")
    sys.exit(0 if results and all(results) else 1)


if __name__ == "__main__":
    main()
