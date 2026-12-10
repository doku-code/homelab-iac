#!/usr/bin/env python3
"""scripts/http_json.py (work package #362, inventory H1, H2, R1): the scripts' one request function, one redirect rule
and one redaction.

Offline: every answer comes from an in-process urllib handler; nothing is resolved or connected.
tests/shared-clients.py stops a private copy of the rule or the redaction from reappearing in scripts/.
"""
import email.message
import http.client
import io
import json
import os
import sys
import urllib.error
import urllib.request
import urllib.response
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import http_json  # noqa: E402

TOKEN = "SENTINEL-token-0123456789"


class Fake(urllib.request.BaseHandler):
    """Answers every http and https request from `routes` (url -> (status, headers, body)); records what was sent."""
    handler_order = 100   # before urllib's own HTTP(S)Handler: nothing leaves the process

    def __init__(self, routes):
        self.routes, self.seen, self.bodies = routes, [], []

    def _answer(self, req):
        headers = {k.lower(): v for k, v in [*req.header_items()]}
        self.seen.append((req.get_method(), req.full_url, headers, req.data))
        status, extra, body = self.routes.get(req.full_url, (404, {}, b"not here"))
        message = email.message.Message()
        for key, value in extra.items():
            message[key] = value
        self.bodies.append(io.BytesIO(body))
        response = urllib.response.addinfourl(self.bodies[-1], message, req.full_url, status)
        response.msg = "Found" if 300 <= status < 400 else "OK"
        return response

    http_open = https_open = _answer


def via(routes, policy="same-origin", **kwargs):
    fake = Fake(routes)
    return fake, http_json.opener(policy, handlers=[fake], **kwargs)


def refused(call, why):
    try:
        call()
    except http_json.RedirectRefused as error:
        assert why in str(error) and TOKEN not in str(error), error
        assert isinstance(error, urllib.error.URLError) and isinstance(error, OSError), "callers catch it as URLError"
        return error
    raise AssertionError(f"not refused: {why}")


def test_redirect_rule():
    a = "https://a.example.invalid"
    moved = lambda target, code=302: (code, {"Location": target}, b"")  # noqa: E731

    # A relative target is resolved against the request's URL first: it stays on the origin and is followed.
    fake, opener = via({f"{a}/x": moved("/y?q=1"), f"{a}/y?q=1": (200, {}, b'{"ok": true}')})
    answer = http_json.request("GET", f"{a}/x", auth=f"token {TOKEN}", via=opener)
    assert answer == (200, answer.headers, b'{"ok": true}') and answer.json() == {"ok": True}
    assert [url for _, url, _, _ in fake.seen] == [f"{a}/x", f"{a}/y?q=1"]
    assert fake.seen[0][2]["authorization"] == f"token {TOKEN}"
    assert "authorization" not in fake.seen[1][2], "an auth= header is unredirected: never sent again, even on the origin"
    # Another origin: another host, another port; https to http (the same host). Refused before anything goes there,
    # with a credential and without one; the refused answer is closed.
    for target, code in (("https://b.example.invalid/y", 302), (f"{a}:8443/y", 301), ("http://a.example.invalid/y", 307),
                         ("//b.example.invalid/y", 308)):
        for auth in (f"token {TOKEN}", None):
            fake, opener = via({f"{a}/x": moved(target, code)})
            error = refused(lambda: http_json.request("GET", f"{a}/x", auth=auth, via=opener), "another origin")
            assert error.code == code and error.target in ("b.example.invalid", "a.example.invalid"), error
            assert len(fake.seen) == 1 and fake.bodies[0].closed, (target, fake.seen)
            assert "/y" not in str(error), "the target's host only, never its path or query"
    # http to https is another origin too (the scheme is part of it).
    fake, opener = via({"http://a.example.invalid/x": moved(f"{a}/x")})
    refused(lambda: http_json.request("GET", "http://a.example.invalid/x", via=opener), "another origin")
    # A port that is not a number is refused, not a traceback.
    for target in (f"{a}:http/y", f"{a}:99999/y"):
        fake, opener = via({f"{a}/x": moved(target)})
        refused(lambda: http_json.request("GET", f"{a}/x", via=opener), "not a number")
    # Only GET and HEAD are followed: a write is never sent again, not even to its own origin.
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        for code in (301, 302, 303, 307, 308):
            fake, opener = via({f"{a}/x": moved(f"{a}/y", code)})
            refused(lambda: http_json.request(method, f"{a}/x", body={}, via=opener), f"a {method} is never redirected")
            assert len(fake.seen) == 1
    fake, opener = via({f"{a}/x": moved(f"{a}/y"), f"{a}/y": (200, {}, b"")})
    assert http_json.request("HEAD", f"{a}/x", via=opener).status == 200
    # "never": the 3xx is the answer, nothing followed, whatever the target.
    for target in (f"{a}/y", "https://b.example.invalid/y"):
        fake, opener = via({f"{a}/x": moved(target)}, "never", cookies=True)
        answer = http_json.request("POST", f"{a}/x", form={"u": "v"}, via=opener)
        assert answer.status == 302 and answer.headers["Location"] == target and len(fake.seen) == 1
    # One rule per opener, replacing urllib's own (which follows any origin).
    for policy in http_json.POLICIES:
        handlers = http_json.opener(policy).handlers
        assert [h.policy for h in handlers if isinstance(h, http_json.Redirects)] == [policy]
        assert not any(type(h) is urllib.request.HTTPRedirectHandler for h in handlers)
    try:
        http_json.opener("any")
        raise AssertionError("an unknown policy is refused")
    except ValueError:
        pass
    with mock.patch.dict(os.environ, {"https_proxy": "http://proxy.example.invalid:3128"}):
        assert any(isinstance(h, urllib.request.ProxyHandler) for h in http_json.opener().handlers)
        assert not any(isinstance(h, urllib.request.ProxyHandler) for h in http_json.opener(proxies=False).handlers), \
            "proxies=False: no proxy from the environment"
    cookies = http_json.opener(cookies=True).handlers
    assert any(isinstance(h, urllib.request.HTTPCookieProcessor) for h in cookies)


def test_request():
    a = "https://a.example.invalid"
    fake, opener = via({f"{a}/j": (201, {"X-A": "1"}, b'{"id": 7}'), f"{a}/e": (422, {}, b'{"message": "bad"}'),
                        f"{a}/t": (200, {}, b"Ok."), f"{a}/n": (204, {}, b""), f"{a}/big": (200, {}, b"x" * 100)})
    answer = http_json.request("POST", f"{a}/j", body={"k": "é"}, via=opener)
    method, url, headers, data = fake.seen[-1]
    assert (method, json.loads(data)) == ("POST", {"k": "é"}) and headers["content-type"] == "application/json"
    assert headers["accept"] == "application/json" and answer.json() == {"id": 7} and answer.headers["X-A"] == "1"
    # An error status is an answer: the caller keeps its own message and exit code.
    answer = http_json.request("GET", f"{a}/e", via=opener)
    assert (answer.status, answer.json(), answer.reason) == (422, {"message": "bad"}, http.client.responses[422])
    try:
        answer.ok(f"{a}/e?token=x")
        raise AssertionError("ok() raises for an error status")
    except urllib.error.HTTPError as error:
        assert error.code == 422 and "token" not in error.filename
    assert http_json.request("GET", f"{a}/j", via=opener).ok(f"{a}/j").status == 201
    # Forms, a caller's own Accept and Content-Type, no Accept at all.
    http_json.request("POST", f"{a}/t", form={"username": "u", "password": "p&q"}, via=opener)
    assert fake.seen[-1][3] == b"username=u&password=p%26q"
    assert fake.seen[-1][2]["content-type"] == "application/x-www-form-urlencoded"
    http_json.request("GET", f"{a}/t", headers={"accept": "text/html"}, via=opener)
    assert fake.seen[-1][2]["accept"] == "text/html"
    http_json.request("GET", f"{a}/t", accept=None, via=opener)
    assert "accept" not in fake.seen[-1][2]
    # Bodies: JSON, empty, not JSON.
    assert http_json.request("GET", f"{a}/n", via=opener).json(empty={}) == {}
    text = http_json.request("GET", f"{a}/t", via=opener)
    assert text.json() == "Ok." and text.json(invalid="none") is None
    try:
        text.json(invalid="raise")
        raise AssertionError("invalid='raise' raises")
    except ValueError:
        pass
    assert len(http_json.request("GET", f"{a}/big", via=opener, max_bytes=11).body) == 11, "bounded"


def test_redact():
    secret = 'pa"ss\\wörd'
    text = f'{{"password": {json.dumps(secret)}, "ascii": {json.dumps(secret, ensure_ascii=True)}, "raw": "{secret}"}}'
    redacted = http_json.redact(text, [secret, None, ""])
    assert secret not in redacted and json.dumps(secret)[1:-1] not in redacted, redacted
    assert json.dumps(secret, ensure_ascii=False)[1:-1] not in redacted and redacted.count("***") == 3, redacted
    assert http_json.redact("a token and a token-long", ["token", "token-long"], mark="[redacted]") == \
        "a [redacted] and a [redacted]", "the longer form first"
    assert http_json.redact(None, [TOKEN]) == "None" and http_json.redact("x", []) == "x"


def main():
    test_redirect_rule()
    test_request()
    test_redact()
    print("PASS: http-json (the redirect rule: a relative target followed on its origin, another host, port or scheme "
          "and https to http refused with or without a credential, writes never followed, 'never' answers the 3xx; "
          "requests, error statuses as answers, bounded bodies; redaction in every JSON form)")


if __name__ == "__main__":
    main()
