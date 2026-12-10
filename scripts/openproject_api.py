"""A thin client for OpenProject's API v3 (TASK-094, docs/guides/openproject-structure.md).

Written against the API v3 specification of OpenProject 18.0.1 (opf/openproject, tag v18.0.1,
docs/api/apiv3/openapi-spec.yml and paths/*.yml; the parts the tests rely on are reduced into
tests/fixtures/openproject/api-v3-reduced.yml). Standard library only: `requests` is not a declared dependency of
this repository (only a transitive one of the controller's packages), and urllib is enough for JSON over HTTPS.

- Identity: each tool names the environment variable of its own token; which variables a tool may use is the
  caller's policy (openproject_config.TOKEN_ENVS), the client only checks the name's form. The token is read from
  the environment only (never an argument, never printed, never in an error) and sent as HTTP basic authentication
  with the literal user `apikey` (the documented form, `UserBasicAuth`). `identity` checks users/me against the
  account the caller names.
- Whole collections: `whole(get, label)` reads every page or raises Incomplete (the one completeness rule).
- Transport: OPENPROJECT_URL names the instance, https://host[:port] only (plain http only to 127.0.0.1, for a local
  test). Redirects: never followed for a request other than GET (refused with the status and the target host); on a
  GET, the Authorization header is dropped when the scheme, host or port changes, and a redirect to http is refused.
- Collections (HAL `_embedded.elements`): `pages()` follows `pageSize` and `offset` (OpenProject's offset is the
  1-based page number, not an element index) until `total` elements were read; `filters` are sent as the JSON the
  API documents (`[{"status": {"operator": "o", "values": []}}]`).
- Forms: `form(path, payload)` posts to `<path>/form` and returns the validated payload and its validation errors.
- `update(path, change)`: PATCH with the current `lockVersion`; on 409 UpdateConflict it reads the resource again and
  retries at most LOCK_RETRIES times, then raises.
- Bounded retries (RETRIES) with exponential backoff; a `Retry-After` is honoured up to MAX_BACKOFF seconds. Every
  call has a timeout. GET and PATCH (PATCH carries the lockVersion, so a repeated one that already applied answers
  409 and `update` re-reads) are retried on 429, 5xx and connection failures. POST creates: it is retried only on 429
  (the request was refused before any work). A 5xx, a timeout or a lost connection after a POST raises `Uncertain`:
  OpenProject may have committed it. The caller then looks the object up again and adopts it, or creates it once
  more if it is absent (openproject-structure.py plans again).
- Errors are one line: method, path, status and OpenProject's `errorIdentifier` (never a request or response body:
  a body may hold a description). `Unreachable` is a connection failure or a 429/5xx after the retries;
  `OpenProjectError` is any other refusal.

The transport is a callable `(method, url, headers, body: bytes | None, timeout) -> (status, headers, body: bytes)`:
`urllib_transport` by default, a fake object in the tests (tests/fixtures/openproject/fake_openproject.py), so no
test opens a socket.
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Iterator

API = "/api/v3"
URL_ENV = "OPENPROJECT_URL"
TIMEOUT = 30
RETRIES = 4
LOCK_RETRIES = 3
BACKOFF = 1.0
MAX_BACKOFF = 30.0
PAGE_SIZE = 100
CONFLICT = "urn:openproject-org:api:v3:errors:UpdateConflict"
_TOKEN_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_URL = re.compile(r"^(https://[A-Za-z0-9.-]+|http://127\.0\.0\.1)(:[0-9]{1,5})?$")

Transport = Callable[[str, str, dict, "bytes | None", float], "tuple[int, dict, bytes]"]


class OpenProjectError(RuntimeError):
    """OpenProject answered and refused (or answered something that is not the API's JSON)."""

    def __init__(self, method: str, path: str, status: int | None, identifier: str | None = None, detail: str = "",
                 message: str | None = None):
        self.method, self.path, self.status, self.identifier = method, path, status, identifier
        # the refusal's message as the server wrote it (the first embedded error's, else the top-level one): untrusted
        # text, never part of the line below; whoever prints it shortens and sanitises it (openproject_mcp.short)
        self.message = message
        line = f"{method} {path}: {status if status is not None else 'no answer'}"
        if identifier:
            line += f" {identifier}"
        if detail:
            line += f" ({detail})"
        super().__init__(line)


class Unreachable(OpenProjectError):
    """No connection, a timeout, or 429/5xx after the bounded retries: may be retried later."""


class Uncertain(Unreachable):
    """A POST failed in a way that does not tell whether OpenProject committed it (5xx, timeout, lost connection)."""


class NoToken(RuntimeError):
    pass


class RedirectRefused(urllib.error.URLError):
    def __init__(self, code: int, target: str):
        super().__init__(f"redirect {code} to {target} refused")
        self.code, self.target = code, target


def _origin(url: str) -> tuple[str, str, int | None]:
    parts = urllib.parse.urlsplit(url)
    return parts.scheme, (parts.hostname or "").lower(), parts.port or {"https": 443, "http": 80}.get(parts.scheme)


class SafeRedirects(urllib.request.HTTPRedirectHandler):
    """Redirects: only for GET, never to http from https, and without the Authorization header as soon as the
    scheme, host or port changes (an attachment download may be redirected to the object store)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        host = urllib.parse.urlsplit(target).hostname or "?"
        if req.get_method() != "GET":
            raise RedirectRefused(code, host)
        old, new_origin = _origin(req.full_url), _origin(target)
        if old[0] == "https" and new_origin[0] != "https":
            raise RedirectRefused(code, host)
        new = super().redirect_request(req, fp, code, msg, headers, target)
        if new is not None and new_origin != old:
            for key in [k for k in new.headers if k.lower() == "authorization"]:
                del new.headers[key]
            for key in [k for k in new.unredirected_hdrs if k.lower() == "authorization"]:
                del new.unredirected_hdrs[key]
        return new


_OPENER = urllib.request.build_opener(SafeRedirects)


def urllib_transport(method: str, url: str, headers: dict, body: bytes | None, timeout: float):
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _OPENER.open(request, timeout=timeout) as answer:  # https URL from configuration
            return answer.status, dict(answer.headers), answer.read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers or {}), error.read() or b""
    except RedirectRefused as error:
        raise OpenProjectError(method, urllib.parse.urlsplit(url).path, error.code,
                               detail=f"redirect to {error.target} refused") from None


def _message(body: bytes) -> str | None:
    """The first embedded error's message (18.0.1's MultipleErrors carries the reasons there), else the top-level one."""
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    errors = (data.get("_embedded") or {}).get("errors") if isinstance(data.get("_embedded"), dict) else None
    first = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else data
    message = first.get("message")
    return message if isinstance(message, str) else None


def _identifier(body: bytes) -> str | None:
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if isinstance(data, dict):
        ident = data.get("errorIdentifier")
        if isinstance(ident, str) and len(ident) < 200:
            return ident
    return None


def _query(params: dict | None) -> str:
    if not params:
        return ""
    out = {}
    for key, value in params.items():
        if value is None:
            continue
        out[key] = json.dumps(value, separators=(",", ":")) if isinstance(value, (list, dict)) else str(value)
    return "?" + urllib.parse.urlencode(out) if out else ""


def href_id(link: dict | str | None) -> str | None:
    """The trailing id of a HAL link (`{"href": "/api/v3/projects/3"}` → "3")."""
    href = link.get("href") if isinstance(link, dict) else link
    if not href:
        return None
    return str(href).rstrip("/").rsplit("/", 1)[-1]


# A work package's versions on 18.0.1: `targetVersions`, a list link (schema type `[]Version`, "Target versions"),
# beside `observedInVersions`; there is no single `version` (read live 2026-12-07, docs/guides/openproject-migration.md).
TARGET_VERSIONS = "targetVersions"


def dropped_links(sent: dict | None, answer: dict | None) -> list[str]:
    """The `_links` names a payload set that the server's answer does not hold as sent. OpenProject 18.0.1 ignores a
    link name it does not know, with 200 and no error (seen live 2026-12-07: `_links.version` on a work package,
    whose field is `targetVersions`), so a write is checked against its answer, never taken for done. A list link
    (labels, targetVersions, columns) is held when every id sent is in the answer's list. A link sent with a null href
    (a global query's project) is held when the answer's key is absent or its href null (18.0.1 answers a global
    query's project as `{"href": null}`, read 2026-12-07)."""
    held = (answer or {}).get("_links") or {}
    out = []
    for name, link in ((sent or {}).get("_links") or {}).items():
        if isinstance(link, dict) and href_id(link) is None:
            if href_id(held.get(name)) is not None:
                out.append(name)
        elif name not in held:
            out.append(name)
        elif isinstance(link, list):
            have = held[name]
            if not isinstance(have, list) or not {href_id(x) for x in link} <= {href_id(x) for x in have}:
                out.append(name)
        elif href_id(link) != href_id(held[name]):
            out.append(name)
    return out


def dropped_values(sent: dict | None, answer: dict | None, names) -> list[str]:
    """The properties among `names` a payload set that the answer does not hold with the same value."""
    return [n for n in names if n in (sent or {}) and (answer or {}).get(n) != sent[n]]


class Client:
    def __init__(self, base_url: str | None = None, *, token_env: str, transport: Transport | None = None, token: str | None = None,
                 timeout: float = TIMEOUT, retries: int = RETRIES, sleep: Callable[[float], None] = time.sleep):
        base = (base_url or os.environ.get(URL_ENV) or "").rstrip("/")
        if not _URL.match(base):
            raise OpenProjectError("CONFIG", URL_ENV, None, detail="OPENPROJECT_URL must be https://host[:port]")
        if not isinstance(token_env, str) or not _TOKEN_NAME.match(token_env):
            raise OpenProjectError("CONFIG", "token", None, detail="the token variable must be an environment variable name")
        self.token_env = token_env
        self.base = base
        # `token` is for the tests' fake only; scripts never pass one (the environment is the only source).
        secret = token if token is not None else os.environ.get(token_env)
        if not secret:
            raise NoToken(f"{token_env} is not set")
        self._auth = "Basic " + base64.b64encode(f"apikey:{secret}".encode()).decode()
        # the same token as the MCP endpoint takes it (scripts/openproject_mcp.py): `Authorization: Bearer`
        self._bearer = "Bearer " + secret
        self.transport = transport or urllib_transport
        self.timeout, self.retries, self.sleep = timeout, retries, sleep
        self.calls = 0
        self.last_status: int | None = None

    def __repr__(self) -> str:  # never shows the token
        return f"Client({self.base!r})"

    # -- one request --------------------------------------------------------------------------------------------
    def request(self, method: str, path: str, payload: Any = None, params: dict | None = None,
                raw: bytes | None = None, content_type: str | None = None, accept_json: bool = True):
        path = path if path.startswith("/") else f"{API}/{path}"
        url = self.base + path + _query(params)
        headers = {"Authorization": self._auth, "Accept": "application/hal+json"}
        body = raw
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif content_type:
            headers["Content-Type"] = content_type
        attempt = 0
        while True:
            attempt += 1
            self.calls += 1
            try:
                status, answer_headers, answer = self.transport(method, url, headers, body, self.timeout)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as error:
                if method == "POST":
                    raise Uncertain(method, path, None, detail=f"{type(error).__name__}; it may have been created") from None
                if attempt > self.retries:
                    raise Unreachable(method, path, None, detail=type(error).__name__) from None
                self.sleep(self._backoff(attempt, None))
                continue
            if status >= 500 and method == "POST":
                raise Uncertain(method, path, status, _identifier(answer), detail="it may have been created")
            if status == 429 or status >= 500:
                if attempt > self.retries:
                    raise Unreachable(method, path, status, _identifier(answer), detail=f"after {attempt} attempts")
                self.sleep(self._backoff(attempt, answer_headers))
                continue
            if status >= 400:
                raise OpenProjectError(method, path, status, _identifier(answer), message=_message(answer))
            self.last_status = status   # the exact 2xx, for the permission table
            if not accept_json:
                return answer
            if status == 204 or not answer:
                return None
            try:
                return json.loads(answer.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise OpenProjectError(method, path, status, detail="the answer is not JSON") from None

    def _backoff(self, attempt: int, headers: dict | None) -> float:
        after = None
        for key, value in (headers or {}).items():
            if key.lower() == "retry-after":
                try:
                    after = float(value)
                except (TypeError, ValueError):
                    after = None
        wait = after if after is not None else BACKOFF * 2 ** (attempt - 1)
        return max(0.0, min(wait, MAX_BACKOFF))

    def get(self, path: str, params: dict | None = None):
        return self.request("GET", path, params=params)

    def post(self, path: str, payload: Any, params: dict | None = None):
        return self.request("POST", path, payload, params=params)

    # -- collections and forms ----------------------------------------------------------------------------------
    def pages(self, path: str, filters: list | None = None, page_size: int = PAGE_SIZE,
              params: dict | None = None) -> Iterator[dict]:
        """Every element of a HAL collection, page by page (offset = page number, from 1)."""
        offset, seen = 1, 0
        while True:
            query = dict(params or {}, pageSize=page_size, offset=offset)
            if filters is not None:
                query["filters"] = filters
            page = self.get(path, query) or {}
            elements = (page.get("_embedded") or {}).get("elements") or []
            yield from elements
            seen += len(elements)
            total = page.get("total")
            if elements and len(elements) < page_size and isinstance(total, int) and seen < total:
                # a server that caps the page size: the collection ends here as before, and the path is recorded
                # for a caller that must not take a partial answer for a whole one (openproject_ready)
                self.short_pages = getattr(self, "short_pages", []) + [path]
            if not elements or (isinstance(total, int) and seen >= total) or len(elements) < page_size:
                return
            offset += 1
            if offset > 10_000:  # a server that never ends a collection
                raise OpenProjectError("GET", path, None, detail="more than 10000 pages")

    def collection(self, path: str, filters: list | None = None, page_size: int = PAGE_SIZE,
                   params: dict | None = None) -> list[dict]:
        return list(self.pages(path, filters, page_size, params))

    def form(self, path: str, payload: dict) -> tuple[dict, dict]:
        """POST <path>/form: (the validated payload, {attribute: error message identifier})."""
        answer = self.post(path.rstrip("/") + "/form", payload) or {}
        embedded = answer.get("_embedded") or {}
        errors = {}
        for attribute, error in (embedded.get("validationErrors") or {}).items():
            errors[attribute] = (error or {}).get("errorIdentifier") or "invalid"
        return embedded.get("payload") or {}, errors

    def update(self, path: str, change: dict | Callable[[dict], dict | None], params: dict | None = None) -> dict | None:
        """PATCH with the resource's lockVersion; a 409 UpdateConflict re-reads and retries (LOCK_RETRIES).
        `change` is the payload or a function of the current resource (None: nothing to change)."""
        for attempt in range(LOCK_RETRIES + 1):
            current = self.get(path) or {}
            payload = change(current) if callable(change) else dict(change)
            if payload is None:
                return current
            payload = dict(payload, lockVersion=current.get("lockVersion"))
            try:
                return self.request("PATCH", path, payload, params=params)
            except OpenProjectError as error:
                if error.status == 409 and error.identifier in (CONFLICT, None) and attempt < LOCK_RETRIES:
                    continue
                raise
        raise OpenProjectError("PATCH", path, 409, CONFLICT, detail="lock retries exhausted")  # pragma: no cover


class Incomplete(RuntimeError):
    """A collection that `whole` could not read completely. `kind` says why (shape, total, short, bound, count);
    `partial` holds what was read, for a caller that reports it as such (never one that acts on it)."""

    def __init__(self, message: str, kind: str, partial: list):
        super().__init__(message)
        self.kind, self.partial = kind, partial


def whole(get: Callable[[dict], dict | None], label: str, *, page_size: int = PAGE_SIZE, max_pages: int = 1000,
          collection_of: Callable[[dict], dict] = lambda answer: answer) -> list[dict]:
    """Every element of a HAL collection, or Incomplete: the one completeness rule of the tools.

    `get(params)` reads one page (`params` holds pageSize and offset, the 1-based page number; the caller adds its
    filters and keeps its own client: an API client, a counting reader, the web session's API). `collection_of` finds
    the collection in an answer (a saved query nests it under `_embedded.results`). Every page must state its elements
    and an integer `total`; the total must not change during the read; a page shorter than asked while elements remain
    ends the read (a server that caps the page size, or an empty page); more than `max_pages` pages ends it; and the
    elements read must be exactly `total`, with distinct ids. `label` starts every message."""
    out: list[dict] = []
    total = None
    for offset in range(1, max_pages + 1):
        collection = collection_of(get({"pageSize": page_size, "offset": offset}) or {}) or {}
        elements = (collection.get("_embedded") or {}).get("elements")
        page_total = collection.get("total")
        if not isinstance(elements, list) or not isinstance(page_total, int) or isinstance(page_total, bool):
            raise Incomplete(f"{label}: an answer without its elements or its total", "shape", out)
        if total is None:
            total = page_total
        elif page_total != total:
            raise Incomplete(f"{label}: the total changed from {total} to {page_total} during the run "
                             "(something changed in OpenProject: run again)", "total", out)
        out += elements
        if len(out) >= total:
            break
        if len(elements) < page_size:
            raise Incomplete(f"{label}: a page of {len(elements)} where {page_size} were asked, {len(out)} of {total} "
                             "read", "short", out)
    else:
        raise Incomplete(f"{label}: more than {max_pages} pages of {page_size}", "bound", out)
    ids = [e.get("id") if isinstance(e, dict) else None for e in out]   # elements without an id count as repeats
    if len(out) != total or len(set(ids)) != len(ids):
        raise Incomplete(f"{label}: {len(out)} element(s) read, {len(set(ids))} distinct, the total says {total}",
                         "count", out)
    return out


def identity(client: Client, *, admin: bool, want: str, login: str | None = None) -> dict:
    """users/me, refused unless the account is (admin=True) or is not (admin=False) an administrator and, with `login`,
    unless its login is that one (an account reads its own login). `want` names the account the refusal asks for."""
    me = client.get("users/me") or {}
    if bool(me.get("admin")) != admin:
        raise OpenProjectError("GET", f"{API}/users/me", 200, detail=f"{me.get('login') or '?'}: this tool runs with {want}")
    if login is not None and me.get("login") != login:
        raise WrongAccount(me.get("login") or "?", login, want)
    return me


class WrongAccount(RuntimeError):
    """users/me is not the login the tool runs as; `seen` is the server's text (untrusted: the caller shortens it)."""

    def __init__(self, seen: str, login: str, want: str):
        super().__init__(f"users/me is {seen}, not {login} ({want})")
        self.seen, self.login, self.want = seen, login, want
