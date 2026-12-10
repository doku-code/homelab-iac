"""HTTP for this repository's scripts: one request function, one redirect rule, one redaction (#362, inventory H1, H2, R1).

- `request(method, url, ...)` sends one request (a JSON body, a form, or bytes) through an opener and returns an
  `Answer` (status, headers, body) for every HTTP status: an error status is an answer, not an exception, so each
  caller keeps its own refusal text and exit code. A connection failure, a timeout or a refused redirect raises (an
  `OSError`; `RedirectRefused` is a `urllib.error.URLError`).
- The redirect rule, the one place that decides it (`opener(redirects=...)`):
  - "never": a 3xx is the answer; nothing is followed (a signed or cookie-bearing request goes nowhere else);
  - "same-origin": only a GET or HEAD is followed, and only to the same scheme, host (compared without case) and
    port; the target is resolved against the request's URL first (a relative Location stays on the origin); a
    change of origin, https to http among them, or a target carrying a user name or password raises RedirectRefused
    naming the status and the target's host, whether or not the request carries a credential. An Authorization
    header (`auth=`, or given in `headers=`) is unredirected: urllib never sends it again, not even on the same
    origin.
- `redact(text, values)`: every value (as written, and in the forms JSON escapes it to) replaced by `***`, before
  anything shortens the text.

Standard library only (`requests` is not a declared dependency of this repository).
"""
from __future__ import annotations

import http.client
import http.cookiejar
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Iterable, NamedTuple

POLICIES = ("never", "same-origin")
FOLLOWED_METHODS = ("GET", "HEAD")


class RedirectRefused(urllib.error.URLError):
    """A redirect the rule does not follow; `target` is the host it named (never the whole URL: a query may carry data)."""

    def __init__(self, code: int, target: str, why: str = "another origin"):
        super().__init__(f"redirect {code} to {target} refused ({why})")
        self.code, self.target, self.why = code, target, why


def origin(url: str) -> tuple[str, str, int | None]:
    """(scheme, host, port) of `url`, the port defaulted by scheme; a port that is not a number is no origin."""
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    try:
        port = parts.port
    except ValueError:
        return scheme, "", -1
    return scheme, (parts.hostname or "").lower(), port or {"https": 443, "http": 80}.get(scheme)


class Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, policy: str = "same-origin"):
        if policy not in POLICIES:
            raise ValueError(f"redirect policy {policy!r}: one of {POLICIES}")
        self.policy = policy

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if self.policy == "never":
            return None   # urllib then raises HTTPError: the 3xx is the caller's answer
        try:
            return self._follow(req, fp, code, msg, headers, newurl)
        except RedirectRefused:
            if fp is not None:
                fp.close()   # the refused answer is not read further
            raise

    def _follow(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        try:
            host = urllib.parse.urlsplit(target).hostname or "?"
        except ValueError:
            host = "?"
        if req.get_method() not in FOLLOWED_METHODS:
            raise RedirectRefused(code, host, f"a {req.get_method()} is never redirected")
        if origin(target)[2] == -1:
            raise RedirectRefused(code, host, "a port that is not a number")
        if "@" in urllib.parse.urlsplit(target).netloc:
            raise RedirectRefused(code, host, "a user name or password in the target")
        if origin(target) != origin(req.full_url):
            raise RedirectRefused(code, host, "another origin")
        return super().redirect_request(req, fp, code, msg, headers, target)


def opener(redirects: str = "same-origin", *, cookies: bool = False, proxies: bool = True,
           handlers: Iterable = ()) -> urllib.request.OpenerDirector:
    """An opener with the redirect rule; `cookies` keeps a session's cookies; `proxies=False` ignores http_proxy and
    the like (the request goes to the address named and nowhere else); `handlers` are added last (tests' fakes)."""
    chain: list = [Redirects(redirects)]
    if cookies:
        chain.append(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    if not proxies:
        chain.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*chain, *handlers)


class Answer(NamedTuple):
    status: int
    headers: dict
    body: bytes

    @property
    def reason(self) -> str:
        """The status's standard phrase (urllib's HTTPError.reason for a server that sends it)."""
        return http.client.responses.get(self.status, "")

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def ok(self, url: str) -> "Answer":
        """The answer itself when its status is below 400, else urllib's HTTPError for it (as urlopen raises)."""
        if self.status >= 400:
            raise urllib.error.HTTPError(url.split("?")[0], self.status, f"HTTP {self.status}", None, None)
        return self

    def json(self, empty: Any = None, invalid: str = "text") -> Any:
        """The decoded body; `empty` for a body of whitespace only; a body that is not JSON: its text (invalid="text"),
        None (invalid="none") or ValueError (invalid="raise")."""
        text = self.text
        if not text.strip():
            return empty
        try:
            return json.loads(text)
        except ValueError:
            if invalid == "raise":
                raise
            return text if invalid == "text" else None


_DEFAULT = opener()


def request(method: str, url: str, *, body: Any = None, form: dict | None = None, data: bytes | None = None,
            headers: dict | None = None, auth: str | None = None, timeout: float = 60,
            via: urllib.request.OpenerDirector | None = None, accept: str | None = "application/json",
            max_bytes: int | None = None) -> Answer:
    """One request. `body` is sent as JSON, `form` as application/x-www-form-urlencoded, `data` as given; `auth` is the
    Authorization header's value, unredirected (an Authorization given in `headers` is treated the same); `max_bytes` bounds what is read of the body (the caller sees a body
    of max_bytes when there was more). Every status is an Answer; see the module's docstring."""
    limit = -1 if max_bytes is None else max_bytes
    sent = dict(headers or {})
    for key in [k for k in sent if k.lower() == "authorization"]:
        given = sent.pop(key)
        auth = given if auth is None else auth
    if body is not None:
        data = json.dumps(body).encode()
        sent.setdefault("Content-Type", "application/json")
    elif form is not None:
        data = urllib.parse.urlencode(form).encode()
        sent.setdefault("Content-Type", "application/x-www-form-urlencoded")
    if accept and not any(k.lower() == "accept" for k in sent):
        sent["Accept"] = accept
    req = urllib.request.Request(url, data=data, method=method, headers=sent)
    if auth is not None:
        req.add_unredirected_header("Authorization", auth)
    try:
        with (via or _DEFAULT).open(req, timeout=timeout) as answer:
            return Answer(answer.status, dict(getattr(answer, "headers", None) or {}), answer.read(limit))
    except urllib.error.HTTPError as error:
        return Answer(error.code, dict(error.headers or {}), error.read(limit) or b"")


def redact(text: str, values: Iterable[str | None], mark: str = "***") -> str:
    """`text` with every non-empty value replaced by `mark`, as written and as JSON escapes it (ASCII or not)."""
    text = str(text)
    forms = set()
    for value in values:
        if value:
            forms.update({value, json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1]})
    for form in sorted(forms, key=len, reverse=True):
        if form:
            text = text.replace(form, mark)
    return text
