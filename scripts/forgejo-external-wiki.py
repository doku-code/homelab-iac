#!/usr/bin/env python3
"""The Wiki tab of each repository from services/forgejo/external-wiki.yaml, through Forgejo's API (TASK-111, ADR-029).

  plan    read each repository and print what would change; exit 2 when something would, 0 when every repository
          matches the file, 1 when one cannot be read or is refused
  apply   make it so (FORGEJO_EXTERNAL_WIKI_APPROVED=yes, FORGEJO_TOKEN): one PATCH per repository that differs, each
          read back; exit 0 when every repository matches afterwards, 1 otherwise

`wiki: external` sets {"has_wiki": true, "external_wiki": {"external_wiki_url": url}}: the tab opens the URL, the
portal's page of the repository. `wiki: off` sets {"has_wiki": false}. `wiki: builtin` sets {"has_wiki": true}
(Forgejo then serves its built-in wiki). Forgejo 17 API, EditRepoOption (docs/reference/external: the audit's part 3,
section 5, read from the instance's swagger.v1.json).

A repository whose built-in wiki is the one in use is switched away from it only when every page that wiki holds was
last written by one of the file's `generators` (the inventory before the switch): a page anyone else wrote is named,
with its author, and that repository is left alone until a person has reconciled it (its content moved into the
repository's docs/, or recorded as not needed). Nothing is ever deleted: no page, no wiki, no repository setting
other than these two fields. The built-in wiki's Git repository stays where Forgejo keeps it.

The token comes from FORGEJO_TOKEN in the environment only (a token with administration of the listed
repositories), is sent as a header, never in a URL, and is never printed. plan without a token reads anonymously
(the repositories are public); apply refuses to run without one. Requests go only to the file's `forgejo` origin
(https; no environment variable replaces it); the header is never copied onto a redirect, and a redirect to another
origin is refused.
"""
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "services/forgejo/external-wiki.yaml"
MODES = ("external", "off", "builtin")
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
PAGE_LIMIT = 50
MAX_PAGES = 200  # requests of at most PAGE_LIMIT pages each: a wiki that needs more is refused rather than half read


class ForgejoError(RuntimeError):
    pass


def die(message, code=1):
    print(f"forgejo-external-wiki: {message}", file=sys.stderr)
    sys.exit(code)


def origin(url):
    """(scheme, host, port) of url; a port that is not a number (urlsplit raises ValueError) is refused."""
    parts = urllib.parse.urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        raise ForgejoError(f"refused: {parts.hostname or 'a URL'} with a port that is not a number") from None
    return (parts.scheme.lower(), (parts.hostname or "").lower(), port or {"https": 443, "http": 80}.get(parts.scheme.lower()))


class SameOrigin(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only within the origin of the request; anything else is refused. The token is an
    unredirected header, so urllib does not copy it onto the redirected request in any case."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if origin(target) != origin(req.full_url):
            raise ForgejoError(f"redirect {code} to another origin refused: {origin(target)[1] or target}")
        return super().redirect_request(req, fp, code, msg, headers, target)


def opener():
    return urllib.request.build_opener(SameOrigin())


class Forgejo:
    """Forgejo's API v1: JSON in and out; the token, when there is one, as an `Authorization: token` header."""

    def __init__(self, url, token=None, timeout=30):
        self.url, self.token, self.timeout = url.rstrip("/"), token, timeout
        self.opener = None  # built at the first call

    def call(self, method, path, body=None):
        """(status, decoded JSON or None). An HTTP error is a status, not an exception; a network error raises."""
        request = urllib.request.Request(f"{self.url}/api/v1{path}", method=method,
                                         data=None if body is None else json.dumps(body).encode())
        request.add_header("Accept", "application/json")
        request.add_header("User-Agent", "homelab-iac forgejo-external-wiki")  # proxies refuse urllib's default agent
        if body is not None:
            request.add_header("Content-Type", "application/json")
        if self.token:
            request.add_unredirected_header("Authorization", f"token {self.token}")
        self.opener = self.opener or opener()
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                text = response.read().decode("utf-8", "replace")
                return response.status, (json.loads(text) if text.strip() else None)
        except urllib.error.HTTPError as error:
            return error.code, None
        except (urllib.error.URLError, OSError) as error:
            raise ForgejoError(f"{method} {path}: {getattr(error, 'reason', error)}") from None


def load(path=CONFIG):
    """The declaration, checked: (forgejo URL, portal URL, generators, [(repository, mode, url)])."""
    data = yaml.safe_load(Path(path).read_text())
    forgejo, portal = str(data["forgejo"]).rstrip("/"), str(data["portal"]).rstrip("/")
    for name, value in (("forgejo", forgejo), ("portal", portal)):
        if not re.fullmatch(r"https://[a-z0-9.-]+", value):
            raise ValueError(f"{name}: {value!r} is not an https origin")
    generators = [str(g).lower() for g in data.get("generators") or []]
    entries, seen = [], set()
    for entry in data["repositories"]:
        name, mode, url = str(entry["repository"]), entry["wiki"], entry.get("url")
        if not isinstance(mode, str):  # YAML 1.1 reads a bare off as false: the file quotes it
            raise ValueError(f"{name}: wiki must be a quoted string, one of {', '.join(MODES)}")
        if not REPOSITORY.fullmatch(name) or name in seen:
            raise ValueError(f"{name!r}: not owner/repository, or listed twice")
        if mode not in MODES:
            raise ValueError(f"{name}: wiki must be one of {', '.join(MODES)}")
        if mode == "external":
            if not (isinstance(url, str) and (url == portal + "/" or url.startswith(portal + "/"))) or any(c in url for c in " \"'<>"):
                raise ValueError(f"{name}: an external wiki is a page of the portal {portal}/")
        elif url:
            raise ValueError(f"{name}: a URL only goes with wiki: external")
        seen.add(name)
        entries.append((name, mode, url if mode == "external" else None))
    return forgejo, portal, generators, entries


def wanted(mode, url):
    return {"has_wiki": mode != "off", "external_wiki_url": url if mode == "external" else None}


def current(info):
    """What a repository's API object says about its Wiki tab, in the shape of wanted()."""
    external = (info.get("external_wiki") or {}).get("external_wiki_url") or None
    has_wiki = bool(info.get("has_wiki"))
    return {"has_wiki": has_wiki, "external_wiki_url": external if has_wiki else None}


def change(mode, url):
    """The PATCH body that makes a repository's Wiki tab what the file says (EditRepoOption)."""
    if mode == "external":
        return {"has_wiki": True, "external_wiki": {"external_wiki_url": url}}
    return {"has_wiki": mode == "builtin"}


def describe(state):
    if not state["has_wiki"]:
        return "no Wiki tab"
    return f"external {state['external_wiki_url']}" if state["external_wiki_url"] else "built-in wiki"


def builtin_pages(api, name):
    """[(page title, last author's e-mail)] of the repository's built-in wiki; [] when it has none (404)."""
    pages = []
    for number in range(1, MAX_PAGES + 1):
        status, listed = api.call("GET", f"/repos/{name}/wiki/pages?{urllib.parse.urlencode({'page': number, 'limit': PAGE_LIMIT})}")
        if status == 404 and number == 1:
            return []
        if status != 200 or not isinstance(listed, list):
            raise ForgejoError(f"{name}: the built-in wiki's pages cannot be listed (HTTP {status})")
        for page in listed:
            author = ((page.get("last_commit") or {}).get("author") or {})
            pages.append((str(page.get("title")), str(author.get("email") or "").lower()))
        if not listed:  # an empty page ends the list: a server that caps the limit below PAGE_LIMIT is read whole
            return pages
    raise ForgejoError(f"{name}: the built-in wiki's page list did not end within {MAX_PAGES} requests: not inventoried")


def examine(api, generators, name, mode, url):
    """One repository: (state now, state wanted, refusal or None, inventory line or None)."""
    status, info = api.call("GET", f"/repos/{name}")
    if status != 200 or not isinstance(info, dict):
        raise ForgejoError(f"{name}: cannot be read (HTTP {status})" + ("" if api.token else "; a private repository needs FORGEJO_TOKEN"))
    now, goal = current(info), wanted(mode, url)
    if now == goal or not (now["has_wiki"] and not now["external_wiki_url"]) or mode == "builtin":
        return now, goal, None, None
    pages = builtin_pages(api, name)
    foreign = [(title, author) for title, author in pages if author not in generators]
    inventory = f"built-in wiki: {len(pages)} page(s), {len(pages) - len(foreign)} generated"
    if foreign:
        listed = ", ".join(f"{title!r} ({author or 'unknown author'})" for title, author in foreign[:20])
        more = f" and {len(foreign) - 20} more" if len(foreign) > 20 else ""
        return now, goal, f"the built-in wiki holds page(s) nobody generated: {listed}{more}; reconcile them first", inventory
    return now, goal, None, inventory


def plan(api, generators, entries, out=print):
    """[(repository, mode, url)] that differ and may change, and the number of repositories refused or unreadable."""
    todo, problems = [], 0
    for name, mode, url in entries:
        try:
            now, goal, refused, inventory = examine(api, generators, name, mode, url)
        except ForgejoError as error:
            out(f"{name}: {error}")
            problems += 1
            continue
        note = f" ({inventory})" if inventory else ""
        if refused:
            out(f"{name}: left alone, {describe(now)}: {refused}")
            problems += 1
        elif now == goal:
            out(f"{name}: unchanged, {describe(now)}{note}")
        else:
            out(f"{name}: {describe(now)} -> {describe(goal)}{note}")
            todo.append((name, mode, url))
    return todo, problems


def apply(api, generators, entries, out=print):
    """Each change in turn, read back; returns the number of repositories that do not match the file afterwards."""
    todo, problems = plan(api, generators, entries, out)
    for name, mode, url in todo:
        status, _ = api.call("PATCH", f"/repos/{name}", change(mode, url))
        if status not in (200, 201):
            out(f"{name}: not changed (HTTP {status}; the token needs administration of the repository)")
            problems += 1
            continue
        status, info = api.call("GET", f"/repos/{name}")
        if status != 200 or not isinstance(info, dict) or current(info) != wanted(mode, url):
            out(f"{name}: changed, but the read-back says {describe(current(info)) if isinstance(info, dict) else f'HTTP {status}'}")
            problems += 1
            continue
        out(f"{name}: {describe(wanted(mode, url))} (read back)")
    return problems


def main(argv):
    if len(argv) != 1 or argv[0] not in ("plan", "apply"):
        die("usage: forgejo-external-wiki.py plan | apply")
    try:
        forgejo, _, generators, entries = load()
    except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError) as error:
        die(f"{CONFIG.relative_to(ROOT)}: {error}")
    token = os.environ.get("FORGEJO_TOKEN") or None
    api = Forgejo(forgejo, token)  # the declared https origin only: no override carries the token elsewhere
    try:
        if argv[0] == "plan":
            todo, problems = plan(api, generators, entries)
            return 1 if problems else 2 if todo else 0
        if os.environ.get("FORGEJO_EXTERNAL_WIKI_APPROVED") != "yes":
            die("read the plan first, then approve with FORGEJO_EXTERNAL_WIKI_APPROVED=yes")
        if not token:
            die("set FORGEJO_TOKEN in the environment (a token with administration of the listed repositories)")
        return 1 if apply(api, generators, entries) else 0
    except ForgejoError as error:
        die(str(error))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
