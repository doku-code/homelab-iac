"""A browser-shaped session with OpenProject 18.0.1's web interface (TASK-094, scripts/openproject-admin.py).

What the administration interface does has no write API in 18.0.1 (statuses, types, custom fields, form
configurations, roles, workflows, a user's password, an API token). This module speaks to the pages as a person's
browser does: it signs in with the login form, keeps the session cookie in memory, reads each form and its CSRF token,
and submits the fields the 18.0.1 form templates submit. Nothing here touches the database or the application.

Secrets: the password, the session cookie, CSRF tokens and anything a page shows once (an API token) are never
printed, never written and never part of an exception text. Errors (`WebError`) carry the step, the method, the
path, the status and the validation messages the page shows. `debug_dir` (under .local/, files mode 600) keeps the
HTML of a failed page with every input value, the CSRF meta tag, cookies and token-shaped strings blanked; a request
marked `secret` (the token pages, the password forms) is never saved.

Transport: a callable `(method, url, headers, body: bytes | None, timeout) -> (status, [(name, value)], body: bytes)`
that never follows a redirect; `urllib_transport` by default, a fake object in the tests (no socket).
"""
from __future__ import annotations

import html
import html.parser
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TIMEOUT = 30
MAX_REDIRECTS = 5
_URL = re.compile(r"^(https://[A-Za-z0-9.-]+|http://127\.0\.0\.1)(:[0-9]{1,5})?$")
# What a debug file never keeps: long runs of token characters (API tokens are 64 hex characters, CSRF tokens 88
# base64 characters, session cookies longer).
_TOKENISH = re.compile(r"[A-Za-z0-9+/=_-]{24,}")
TURBO = "text/vnd.turbo-stream.html, text/html, application/xhtml+xml"


class WebError(RuntimeError):
    """One line a person can act on: step, method, path, status, the page's validation messages. Never a secret."""

    def __init__(self, step: str, method: str, path: str, status: int | None, messages: list[str] | None = None,
                 detail: str = ""):
        self.step, self.method, self.path, self.status = step, method, path, status
        self.messages = [m for m in (messages or []) if m]
        unanswered = "form differs" if isinstance(self, FormMismatch) else "no answer"
        line = f"{step}: {method} {path}: {status if status is not None else unanswered}"
        if detail:
            line += f" ({detail})"
        if self.messages:
            line += ": " + "; ".join(self.messages)
        super().__init__(line)


class FormMismatch(WebError):
    """The page does not have the form the tool knows (another version, another setting): stopped before submitting."""


def verb_of(form, method=None) -> str:
    return (method or form.method or "POST").upper()


def redact(text: str) -> str:
    return _TOKENISH.sub("…", text)


class _Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # never follow: the session does it itself
        return None


_OPENER = urllib.request.build_opener(_Redirect)


def urllib_transport(method: str, url: str, headers: dict, body: bytes | None, timeout: float):
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _OPENER.open(request, timeout=timeout) as answer:  # https URL from configuration
            return answer.status, list(answer.headers.items()), answer.read()
    except urllib.error.HTTPError as error:
        return error.code, list((error.headers or {}).items()), error.read() or b""


# -- HTML ---------------------------------------------------------------------------------------------------------
class Field:
    __slots__ = ("name", "kind", "value", "checked", "required", "disabled", "options")

    def __init__(self, name, kind, value="", checked=False, required=False, disabled=False):
        self.name, self.kind, self.value = name, kind, value
        self.checked, self.required, self.disabled = checked, required, disabled
        self.options: list[tuple[str, str, bool]] = []   # select: (value, label, selected)


class Form:
    def __init__(self, action: str, method: str, attrs: dict):
        self.action, self.method, self.attrs = action, method.upper(), attrs
        self.fields: list[Field] = []

    def names(self) -> set[str]:
        return {f.name for f in self.fields}

    def field(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)

    def checked(self, name: str) -> list[str]:
        """Values of the checked boxes (or the selected option) named `name`."""
        out = []
        for f in self.fields:
            if f.name != name or f.disabled:
                continue
            if f.kind in ("checkbox", "radio") and f.checked:
                out.append(f.value)
            elif f.kind == "select":
                out += [v for v, _, sel in f.options if sel]
        return out

    def value(self, name: str) -> str | None:
        same = [f for f in self.fields if f.name == name]
        if not same:
            return None
        if any(f.kind in ("checkbox", "radio") for f in same):   # Rails: a hidden "0" precedes each check box
            values = self.checked(name)
            if values:
                return values[-1]
            hidden = [f.value for f in same if f.kind == "hidden" and not f.disabled]
            return hidden[-1] if hidden else None
        f = same[0]
        if f.kind == "select":
            chosen = [v for v, _, sel in f.options if sel]
            return chosen[0] if chosen else (f.options[0][0] if f.options else "")
        if f.kind in ("checkbox", "radio"):
            values = self.checked(name)
            return values[-1] if values else None
        return f.value

    def disabled(self, name: str) -> bool:
        """The page renders the control `name` disabled (its hidden companion aside): a browser sends nothing for it."""
        return any(f.disabled for f in self.fields if f.name == name and f.kind != "hidden")

    def shown(self, step: str, path: str, name: str, allow_disabled: bool = False) -> str | None:
        """What the page shows for `name`, disabled or not (state, not submission: value() and defaults() skip
        disabled fields as a browser does). A check box: its value when checked, "0" when not; a radio group: the
        checked value; a select: the selected option. A control rendered disabled that the caller does not expect
        (`allow_disabled`) is a FormMismatch: its state may not be what the tool would read."""
        same = [f for f in self.fields if f.name == name and f.kind != "hidden"]
        if not same:
            return None
        if not allow_disabled and any(f.disabled for f in same):
            raise FormMismatch(step, "GET", path, None,
                               detail=f"{name} is rendered disabled, which the tool does not expect there")
        if any(f.kind in ("checkbox", "radio") for f in same):
            checked = [f.value for f in same if f.kind in ("checkbox", "radio") and f.checked]
            if checked:
                return checked[-1]
            return "0" if any(f.kind == "checkbox" for f in same) else None
        f = same[0]
        if f.kind == "select":
            chosen = [v for v, _, sel in f.options if sel]
            return chosen[0] if chosen else (f.options[0][0] if f.options else "")
        return f.value

    def shown_all(self, step: str, path: str, name: str) -> list[str]:
        """Every value the page shows chosen for `name` (a list of boxes, a multiple select). A disabled one is a
        FormMismatch: the tool would read a state it cannot change."""
        same = [f for f in self.fields if f.name == name and f.kind != "hidden"]
        if any(f.disabled for f in same):
            raise FormMismatch(step, "GET", path, None,
                               detail=f"{name} is rendered disabled, which the tool does not expect there")
        out = []
        for f in same:
            if f.kind in ("checkbox", "radio") and f.checked:
                out.append(f.value)
            elif f.kind == "select":
                out += [v for v, _, sel in f.options if sel]
        return out

    def defaults(self, skip: set[str] = frozenset()) -> list[tuple[str, str]]:
        """What a browser would submit untouched: hidden fields, the text of inputs and text areas, checked boxes and
        radios, selected options; minus the names in `skip` (the values the tool sets itself)."""
        out = []
        for f in self.fields:
            if f.disabled or f.name in skip:
                continue
            if f.kind in ("checkbox", "radio"):
                if f.checked:
                    out.append((f.name, f.value))
            elif f.kind == "select":
                chosen = [v for v, _, sel in f.options if sel] or ([f.options[0][0]] if f.options else [])
                out += [(f.name, v) for v in chosen]
            elif f.kind != "file":
                out.append((f.name, f.value))
        return out

    def hidden(self) -> list[tuple[str, str]]:
        return [(f.name, f.value) for f in self.fields if f.kind == "hidden" and not f.disabled]

    def require(self, step: str, path: str, expected: list[str] | set[str], known: list[str] | set[str] = ()):
        """Stop before a submit when an expected field is missing, or when the page requires a field the tool does not
        know (rule 4 of the brief): the field is named, nothing is sent."""
        names = self.names()
        missing = sorted(set(expected) - names)
        if missing:
            raise FormMismatch(step, self.method, path, None, detail="the form has no field " + ", ".join(missing))
        allowed = set(expected) | set(known) | {"authenticity_token", "_method", "utf8"}
        unknown = sorted({f.name for f in self.fields if f.required and not f.disabled and f.name not in allowed})
        if unknown:
            raise FormMismatch(step, self.method, path, None, detail="the form requires a field the tool does not know: "
                               + ", ".join(unknown))


class _Parser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms: list[Form] = []
        self.meta: dict[str, str] = {}
        self.elements: list[tuple[str, dict]] = []   # every start tag with its attributes (data-*, href, …)
        self.text: list[str] = []
        self._form: Form | None = None
        self._select: Field | None = None
        self._option: list | None = None
        self._textarea: Field | None = None
        self.links: list[tuple[str, str]] = []   # (href, text) of every <a>
        self._link: list | None = None

    def handle_starttag(self, tag, attrs):
        a = {k: (v if v is not None else "") for k, v in attrs}
        self.elements.append((tag, a))
        if tag == "a" and a.get("href") is not None and self._link is None:
            self._link = [a["href"], ""]
        if tag == "meta" and a.get("name"):
            self.meta[a["name"]] = a.get("content", "")
        elif tag == "form":
            self._form = Form(a.get("action", ""), a.get("method", "get"), a)
            self.forms.append(self._form)
        elif tag == "input" and self._form is not None and a.get("name"):
            kind = (a.get("type") or "text").lower()
            if kind in ("submit", "button", "image", "reset"):
                return
            self._form.fields.append(Field(a["name"], kind, a.get("value", "on" if kind == "checkbox" else ""),
                                           "checked" in a, "required" in a, "disabled" in a))
            if a["name"] == "_method":
                self._form.method = a.get("value", self._form.method).upper()
        elif tag == "select" and self._form is not None and a.get("name"):
            self._select = Field(a["name"], "select", required="required" in a, disabled="disabled" in a)
            self._form.fields.append(self._select)
        elif tag == "option" and self._select is not None:
            self._option = [a.get("value"), "", "selected" in a]
        elif tag == "textarea" and self._form is not None and a.get("name"):
            self._textarea = Field(a["name"], "textarea", required="required" in a, disabled="disabled" in a)
            self._form.fields.append(self._textarea)

    def handle_endtag(self, tag):
        if tag == "a" and self._link is not None:
            self.links.append((self._link[0], " ".join(self._link[1].split())))
            self._link = None
        if tag == "form":
            self._form = None
        elif tag == "select":
            self._select = None
        elif tag == "option" and self._option is not None and self._select is not None:
            value, label, selected = self._option
            self._select.options.append((label.strip() if value is None else value, label.strip(), selected))
            self._option = None
        elif tag == "textarea":
            self._textarea = None

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_data(self, data):
        if self._link is not None:
            self._link[1] += data
        if self._option is not None:
            self._option[1] += data
        if self._textarea is not None:
            self._textarea.value += data
        self.text.append(data)


class Page:
    """A parsed answer: forms, meta tags, every element's attributes, the text."""

    def __init__(self, status: int, path: str, body: bytes, headers: list[tuple[str, str]]):
        self.status, self.path, self.headers = status, path, headers
        self.html = body.decode("utf-8", errors="replace")
        parser = _Parser()
        parser.feed(self.html)
        parser.close()
        self.forms, self.meta, self.elements, self.links = parser.forms, parser.meta, parser.elements, parser.links
        self.text = " ".join(" ".join(parser.text).split())

    def form(self, step: str, action: str | re.Pattern, method: str | None = None) -> Form:
        """The form posting to `action` (exact path, or a pattern on the path)."""
        for form in self.forms:
            target = urllib.parse.urlsplit(form.action).path
            hit = action.fullmatch(target) if isinstance(action, re.Pattern) else target == action
            if hit and (method is None or form.method == method.upper()):
                return form
        want = action.pattern if isinstance(action, re.Pattern) else action
        raise FormMismatch(step, "GET", self.path, self.status, detail=f"no form posting to {want}")

    def link_ids(self, pattern: str) -> dict[str, str]:
        """{link text: first group of `pattern` in its href} for every link whose href matches."""
        rx = re.compile(pattern)
        out = {}
        for href, text in self.links:
            match = rx.search(urllib.parse.urlsplit(href).path)
            if match and text and text not in out:
                out[text] = match.group(1)
        return out

    def ids(self, pattern: str) -> list[str]:
        """The first group of `pattern` in every href, src or action of the page, in order, without repeats."""
        rx = re.compile(pattern)
        out = []
        for _, a in self.elements:
            for key in ("href", "src", "action", "data-src"):
                match = rx.search(urllib.parse.urlsplit(a.get(key, "")).path) if a.get(key) else None
                if match and match.group(1) not in out:
                    out.append(match.group(1))
        return out

    def with_attr(self, name: str, pattern: str | None = None) -> list[dict]:
        rx = re.compile(pattern) if pattern else None
        return [a for _, a in self.elements if name in a and (rx is None or rx.search(a[name]))]

    def messages(self, secrets=()) -> list[str]:
        """The validation and flash messages a person would read on the page (no input values). `secrets`: values
        to blank wherever they appear (a password a page echoes need not look like a token)."""
        known = sorted({s for s in secrets if s and len(s) >= 4}, key=len, reverse=True)
        out = []
        for chunk in re.findall(r'(?is)<(?:div|p|span|li)[^>]*class="[^"]*(?:errorExplanation|flash|op-toast--content|'
                                r'FormControl-inlineValidation|Banner-title|op-primer-flash)[^"]*"[^>]*>(.*?)</(?:div|p|span|li)>',
                                self.html):
            text = html.unescape(re.sub(r"<[^>]+>", " ", chunk))
            for value in known:
                text = text.replace(value, "…")
            text = " ".join(text.split())
            if text and text not in out:
                out.append(redact(text)[:300])
        return out[:5]


def _sanitized(page_html: str) -> str:
    out = re.sub(r'(?i)(value|content|data-[a-z-]*token[a-z-]*)="[^"]*"', r'\1=""', page_html)
    return redact(out)


# -- the session --------------------------------------------------------------------------------------------------
class Session:
    def __init__(self, base_url: str, *, transport=None, timeout: float = TIMEOUT, debug_dir: Path | None = None):
        base = (base_url or "").rstrip("/")
        if not _URL.match(base):
            raise WebError("configuration", "-", "OPENPROJECT_URL", None, detail="OPENPROJECT_URL must be https://host[:port]")
        self.base = base
        self.transport = transport or urllib_transport
        self.timeout = timeout
        self.debug_dir = debug_dir
        self._cookies: dict[str, str] = {}
        self._csrf: str | None = None
        self.user: str | None = None
        self._last_page: Page | None = None   # the last page that was not a secret request (for keep_last)

    def __repr__(self) -> str:  # never shows a cookie or a token
        return f"Session({self.base!r}, user={self.user!r})"

    # cookies and CSRF stay inside this object
    def _store_cookies(self, headers):
        for name, value in headers:
            if name.lower() != "set-cookie":
                continue
            pair = value.split(";", 1)[0]
            if "=" in pair:
                key, val = pair.split("=", 1)
                if val == "" or "max-age=0" in value.lower():
                    self._cookies.pop(key.strip(), None)
                else:
                    self._cookies[key.strip()] = val

    def _headers(self, extra: dict | None) -> dict:
        headers = {"User-Agent": "homelab-iac openproject-admin", "Accept": "text/html,application/xhtml+xml"}
        if self._cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        headers.update(extra or {})
        return headers

    def _raw(self, step, method, path, body=None, headers=None):
        url = self.base + path
        try:
            status, answer_headers, answer = self.transport(method, url, self._headers(headers), body, self.timeout)
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as error:
            raise WebError(step, method, path.split("?", 1)[0], None, detail=type(error).__name__) from None
        self._store_cookies(answer_headers)
        return status, answer_headers, answer

    def request(self, step: str, method: str, path: str, fields: list[tuple[str, str]] | None = None, *,
                headers: dict | None = None, secret: bool = False, expect=(200,), json_body: bytes | None = None,
                blank: list[str] | None = None) -> Page:
        """One request; a redirect after it is followed with GET on the same origin. A status outside `expect` (after
        the redirects) is a WebError with the page's messages."""
        body = None
        extra = dict(headers or {})
        if fields is not None:
            body = urllib.parse.urlencode(fields).encode()
            extra["Content-Type"] = "application/x-www-form-urlencoded"
        if json_body is not None:
            body = json_body
            extra["Content-Type"] = "application/json"
        if method != "GET" and self._csrf:
            extra["X-CSRF-Token"] = self._csrf
        status, answer_headers, answer = self._raw(step, method, path, body, extra)
        hops = 0
        while status in (301, 302, 303, 307, 308):
            location = next((v for k, v in answer_headers if k.lower() == "location"), "")
            target = urllib.parse.urlsplit(urllib.parse.urljoin(self.base + path, location))
            if f"{target.scheme}://{target.netloc}" != self.base or hops >= MAX_REDIRECTS:
                raise WebError(step, method, path.split("?", 1)[0], status, detail=f"redirect to {target.hostname} refused")
            path = target.path + (f"?{target.query}" if target.query else "")
            method, hops = "GET", hops + 1
            status, answer_headers, answer = self._raw(step, "GET", path, None, {k: v for k, v in (headers or {}).items()
                                                                                 if k.lower() != "content-type"})
        page = Page(status, path.split("?", 1)[0], answer, answer_headers)
        if page.meta.get("csrf-token"):
            self._csrf = page.meta["csrf-token"]
        self._last_page = None if secret else page   # a secret page is never held for keeping
        if status not in expect:
            self._debug(step, page, secret)
            # the password fields' values this request sent, the cookies and the CSRF token are blanked even when a
            # message quotes them in a form redact() does not recognise (an API token is token-shaped: redact());
            # the login, names and other values stay, so a message keeps what it names
            raise WebError(step, method, page.path, status,
                           page.messages([*(blank or []), *self._cookies.values(), self._csrf or ""]))
        return page

    def get(self, step: str, path: str, **kwargs) -> Page:
        return self.request(step, "GET", path, **kwargs)

    def submit(self, step: str, form: Form, values: list[tuple[str, str]], *, path: str | None = None,
               method: str | None = None, turbo: bool = False, secret: bool = False, expect=(200,),
               as_offered: bool = False) -> Page:
        """Submit `form` with its hidden fields (CSRF token included) and `values`; the Rails `_method` of the form
        is honoured. `values` override fields of the same name. `as_offered`: every other field as the page offers it
        (what a person leaves untouched), else the hidden fields only."""
        action = path or urllib.parse.urlsplit(form.action).path or "/"
        if urllib.parse.urlsplit(form.action).query and not path:
            action += "?" + urllib.parse.urlsplit(form.action).query
        names = {name for name, _ in values}
        locked = sorted(n for n in names if form.disabled(n))
        if locked:   # a browser sends nothing for a disabled control; the tool never does either
            raise FormMismatch(step, verb_of(form, method), action, None,
                               detail="the tool would send " + ", ".join(locked) + ", which the form renders disabled")
        base = form.defaults(skip=names) if as_offered else [(n, v) for n, v in form.hidden() if n not in names]
        fields = base + list(values)
        verb = (method or form.method or "POST").upper()
        http_verb = "POST" if verb in ("PATCH", "PUT", "DELETE") else verb
        if verb != http_verb and not any(n == "_method" for n, _ in fields):
            fields.append(("_method", verb.lower()))
        headers = {"Accept": TURBO} if turbo else None
        passwords = {f.name for f in form.fields if f.kind == "password"}
        return self.request(step, http_verb, action, fields, headers=headers, secret=secret, expect=expect,
                            blank=[v for n, v in fields if n in passwords])

    def action(self, step: str, method: str, path: str, values: list[tuple[str, str]], *, turbo: bool = True,
               secret: bool = False, expect=(200,)) -> Page:
        """A button's request without a page form (Stimulus actions: a move, a matrix save): the session's CSRF token
        in the header and the body, the Rails `_method` for PATCH/PUT/DELETE."""
        fields = list(values)
        if self._csrf:
            fields.append(("authenticity_token", self._csrf))
        http_verb = "POST" if method in ("PATCH", "PUT", "DELETE") else method
        if http_verb != method:
            fields.append(("_method", method.lower()))
        headers = {"Accept": TURBO} if turbo else None
        return self.request(step, http_verb, path, fields, headers=headers, secret=secret, expect=expect)

    def api(self, step: str, method: str, path: str, payload: bytes | None = None, expect=(200, 201, 204)):
        """API v3 with the session (the frontend's way: same cookie, the CSRF header, X-Requested-With)."""
        import json

        # 18.0.1 lib_static/open_project/authentication/strategies/warden/session.rb: a session authenticates an API
        # request other than GET only with Sec-Fetch-Site: same-origin (or X-Requested-With without https).
        headers = {"Accept": "application/hal+json", "X-Requested-With": "XMLHttpRequest", "Sec-Fetch-Site": "same-origin"}
        target = path if path.startswith("/") else f"/api/v3/{path}"
        if method != "GET" and payload is None:
            payload = b"{}" if method != "DELETE" else None
        page = self.request(step, method, target, headers=headers, json_body=payload, expect=expect, secret=True)
        if not page.html.strip():
            return None
        try:
            return json.loads(page.html)
        except ValueError:
            raise WebError(step, method, page.path, page.status, detail="the answer is not JSON") from None

    def _debug(self, step: str, page: Page, secret: bool):
        if not self.debug_dir or secret:
            return
        self.debug_dir.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^a-z0-9]+", "-", step.lower()).strip("-")[:60] or "page"
        target = self.debug_dir / f"{name}.html"
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(_sanitized(page.html))
        os.chmod(target, 0o600)

    def keep_last(self, step: str):
        """After a FormMismatch: keep the page the form was read from in the debug directory, as a failed request's
        page is kept (values blanked, mode 600); nothing when that read was a secret request (sign-in, tokens)."""
        if self._last_page is not None:
            self._debug(step, self._last_page, False)

    def forget(self):
        """Drop the session (cookies, CSRF): after a sign-out, or before signing in as another account."""
        self._cookies.clear()
        self._csrf = None
        self.user = None
        self._last_page = None


def token_login(base_url: str, token: str, *, transport=None, timeout: float = TIMEOUT) -> str | None:
    """The login an API token answers `GET /api/v3/users/me` as; None when it does not answer as anybody."""
    state, login = token_state(base_url, token, transport=transport, timeout=timeout)
    return login if state == "answers" else None


def token_state(base_url: str, token: str, *, transport=None, timeout: float = TIMEOUT) -> tuple[str, str | None]:
    """What `GET /api/v3/users/me` says of an API token: ("answers", login); ("refused", None) on 401 or 403, the
    only answers that say the token does not work; ("unknown", None) for anything else (a 5xx, a timeout, a
    redirect, a page that is not the user), which says nothing about the token."""
    import base64
    import json

    base = (base_url or "").rstrip("/")
    if not _URL.match(base) or not token:
        return "unknown", None
    headers = {"Authorization": "Basic " + base64.b64encode(f"apikey:{token}".encode()).decode(),
               "Accept": "application/hal+json", "User-Agent": "homelab-iac openproject-admin"}
    try:
        status, _, body = (transport or urllib_transport)("GET", base + "/api/v3/users/me", headers, None, timeout)
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
        return "unknown", None
    if status in (401, 403):
        return "refused", None
    if status != 200:
        return "unknown", None
    try:
        me = json.loads(body.decode("utf-8"))
    except ValueError:
        return "unknown", None
    login = str(me.get("login") or "")
    return ("answers", login) if login else ("unknown", None)
