#!/usr/bin/env python3
"""Optional: saved views and pages through Plane's web application API (TASK-056, docs/guides/plane.md "Views",
"Pages"). Plane's public API (v1) has neither: in v1.5.1 /api/v1/…/views/ and …/pages/ answer 404. The web
application's API (/api/…, a browser session) has both; this module signs in as the automation account and uses it.

Bounded on purpose:
- pinned: refuses any Plane version other than SUPPORTED (GET /api/instances/); the web API is not a published
  contract and changes between releases. A new release is a new review of the endpoints below, then a new pin.
- the password only from the environment (PLANE_AUTOMATION_EMAIL, PLANE_AUTOMATION_PASSWORD: doku-secrets run
  /plane); never an argument, never written, never printed. The session lives in memory for one run.
- plan by default; --apply writes. It creates and updates only what it owns: a view owned by the automation account
  whose description carries `[homelab-iac view <key>]`, a page owned by it whose content carries the marker of
  scripts/plane-pages.py. Anything else (a person's view or page, even with the same name) is reported `foreign`
  and left alone. Only `views --remove` deletes, and only views it owns; pages are never deleted.
- removable: nothing else imports it; deleting this file, its Make targets and tests/plane-views.py's web case
  leaves the supported path (plane-task.py queue, the cycle, the checklist, pages for manual paste) intact.
- nothing read from Plane is executed or trusted: names and descriptions are compared, never interpreted.

Usage (through make plane-views-plan|apply, plane-pages-plan|apply):
  plane_web.py views [--apply] [--remove] [--url U] [--workspace W]
  plane_web.py pages [--apply] [--pages DIR] [--url U] [--workspace W]
Output: JSON {mode, version, actions: [{kind, key, project, name, status}]}; exit 0, 1 on an error, 2 on a refusal
(an unsupported version, no credentials, a failed sign-in).
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import plane_projects  # noqa: E402
import plane_views  # noqa: E402

SUPPORTED = ("1.5.1",)
URL = "https://plane.doku-lab.net"
WORKSPACE = "homelab-iac"
VIEW_MARKER = "[homelab-iac view {key}]"
PAGE_MARKER = re.compile(r"homelab-iac page ([A-Z0-9]+)/([a-z0-9-]+), version ([0-9a-f]{12})")
ORDER_BY = {"priority": "priority", "updated": "-updated_at"}
TIMEOUT = 30


class Refused(RuntimeError):
    """A precondition does not hold: nothing was written."""


class WebFailure(RuntimeError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # the sign-in answer is read, not followed
        return None


class Web:
    """One signed-in browser session of the automation account (cookies in memory, CSRF header on writes)."""

    def __init__(self, url: str, workspace: str, opener=None):
        self.url, self.workspace = url.rstrip("/"), workspace
        self.jar = http.cookiejar.CookieJar()
        self.opener = opener or urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), _NoRedirect)
        self.csrf = ""
        self.me = ""
        self.version = ""

    def _send(self, method: str, path: str, *, body=None, form=None) -> tuple[int, dict, bytes]:
        headers = {"Accept": "application/json", "Referer": self.url + "/", "Origin": self.url}
        data = None
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if method not in ("GET", "HEAD") and self.csrf:
            headers["X-CSRFToken"] = self.csrf
        request = urllib.request.Request(self.url + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=TIMEOUT) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as error:  # 3xx (not followed) and 4xx/5xx
            return error.code, dict(error.headers or {}), error.read() or b""
        except (urllib.error.URLError, OSError) as error:
            raise WebFailure(f"{method} {path}: Plane unreachable ({type(error).__name__})") from None

    def call(self, method: str, path: str, body=None):
        status, _, raw = self._send(method, path, body=body)
        if status >= 300:
            raise WebFailure(f"{method} {path}: HTTP {status}")
        if not raw:
            return None
        data = json.loads(raw)
        return data.get("results", data) if isinstance(data, dict) and "results" in data and method == "GET" else data

    def sign_in(self) -> None:
        email, password = os.environ.get("PLANE_AUTOMATION_EMAIL", ""), os.environ.get("PLANE_AUTOMATION_PASSWORD", "")
        if not email or not password:
            raise Refused("PLANE_AUTOMATION_EMAIL and PLANE_AUTOMATION_PASSWORD are not in the environment "
                          "(run through doku-secrets run /plane)")
        status, _, raw = self._send("GET", "/api/instances/")
        try:
            self.version = str(json.loads(raw)["instance"]["current_version"]).lstrip("v")
        except (ValueError, KeyError, TypeError):
            raise Refused(f"Plane's version cannot be read (GET /api/instances/: HTTP {status})") from None
        if self.version not in SUPPORTED:
            raise Refused(f"Plane {self.version} is not a supported version ({', '.join(SUPPORTED)}): the web API is "
                          "not a published contract; review the endpoints of scripts/plane_web.py, then pin the release")
        status, _, raw = self._send("GET", "/auth/get-csrf-token/")
        try:
            self.csrf = json.loads(raw)["csrf_token"]
        except (ValueError, KeyError, TypeError):
            raise Refused(f"no CSRF token (HTTP {status})") from None
        status, headers, _ = self._send("POST", "/auth/sign-in/",
                                        form={"email": email, "password": password, "csrfmiddlewaretoken": self.csrf})
        location = headers.get("Location", headers.get("location", ""))
        if "error_code" in location or not any(c.name == "session-id" for c in self.jar):
            code = urllib.parse.parse_qs(urllib.parse.urlparse(location).query).get("error_code", ["no session"])[0]
            raise Refused(f"the automation account's sign-in failed ({code}, HTTP {status})")
        for cookie in self.jar:  # Django rotates the token at login
            if cookie.name == "csrftoken":
                self.csrf = cookie.value
        me = self.call("GET", "/api/users/me/")
        self.me = str(me["id"])

    # ------------------------------------------------------------ reads

    def ws(self, rest: str) -> str:
        return f"/api/workspaces/{self.workspace}/{rest}"

    def projects(self) -> dict[str, dict]:
        return {p["identifier"]: p for p in self.call("GET", self.ws("projects/"))}

    def ids(self, project_ids: list[str]) -> dict:
        """State and label names → ids over these projects (plane_views.rich_filters' `ids`)."""
        out: dict = {"states": {}, "labels": {}}
        for pid in project_ids:
            for state in self.call("GET", self.ws(f"projects/{pid}/states/")):
                out["states"].setdefault(state["name"], []).append(str(state["id"]))
            labels = self.call("GET", self.ws(f"projects/{pid}/issue-labels/"))
            names = {str(label["id"]): label["name"] for label in labels}
            for label in labels:
                parent = names.get(str(label.get("parent") or ""))
                name = f"{parent}/{label['name']}" if parent and "/" not in label["name"] else label["name"]
                out["labels"].setdefault(name, []).append(str(label["id"]))
        return out


# ---------------------------------------------------------------- views

def view_body(view: dict, ids: dict) -> dict:
    marker = VIEW_MARKER.format(key=view["key"])
    queue_only = [k for k in plane_views.QUEUE_ONLY if k in json.dumps(view["filter"])]
    note = f" Not expressible here (use make plane-queue VIEW={view['key']}): {', '.join(queue_only)}." if queue_only else ""
    return {"name": view["name"], "description": f"{view['description']}{note} {marker}",
            "rich_filters": plane_views.rich_filters(view["filter"], ids),
            "display_filters": {"order_by": ORDER_BY[view["order"]], "layout": "list"}, "access": 1}


def owned_here(web: Web, config: dict) -> dict[str, dict]:
    """The configured projects that exist and are ours (plane_projects.owned, the rule every writer uses): a
    project with a configured identifier that the automation account did not create (and `adopt` does not list),
    or with another name, gets no view and no page. A project list without created_by makes every repository
    project not ours: nothing is written there (fails safe)."""
    return plane_projects.owned(config, list(web.projects().values()), web.me)


def plan_views(web: Web, views: list[dict], config: dict, *, remove: bool) -> list[dict]:
    projects = owned_here(web, config)
    wanted = sorted(projects)
    actions = []
    targets = []  # (scope path, project label, project ids the filter covers)
    for view in views:
        if "workspace" in view["scope"]:
            targets.append((view, "views/", "*", [projects[p]["id"] for p in wanted]))
        if "project" in view["scope"]:
            targets += [(view, f"projects/{projects[p]['id']}/views/", p, [projects[p]["id"]]) for p in wanted]
    existing: dict[str, list[dict]] = {}
    for _, path, _, _ in targets:
        if path not in existing:
            existing[path] = web.call("GET", web.ws(path)) or []
    for view, path, label, pids in targets:
        marker = VIEW_MARKER.format(key=view["key"])
        ours = [v for v in existing[path] if str(v.get("owned_by")) == web.me and marker in (v.get("description") or "")]
        foreign = [v for v in existing[path] if v not in ours and v.get("name") == view["name"]]
        base = {"kind": "view", "key": view["key"], "project": label, "name": view["name"]}
        if remove:
            actions += [{**base, "status": "delete", "id": v["id"], "path": path} for v in ours]
            continue
        try:
            body = view_body(view, web.ids(pids))
        except plane_views.ViewError as error:
            actions.append({**base, "status": "skipped", "detail": str(error)})
            continue
        if foreign and not ours:
            actions.append({**base, "status": "foreign", "detail": "a view with this name exists and is not ours: left alone"})
        elif not ours:
            actions.append({**base, "status": "create", "path": path, "body": body})
        else:
            current = ours[0]
            same = all(current.get(k) == body[k] for k in ("name", "description", "rich_filters")) and \
                (current.get("display_filters") or {}).get("order_by") == body["display_filters"]["order_by"]
            actions.append({**base, "status": "unchanged" if same else "update", "id": current["id"], "path": path, "body": body})
    return actions


def apply_views(web: Web, actions: list[dict]) -> None:
    for action in actions:
        if action["status"] == "create":
            action["id"] = web.call("POST", web.ws(action["path"]), action["body"])["id"]
            action["status"] = "created"
        elif action["status"] == "update":
            web.call("PATCH", web.ws(f"{action['path']}{action['id']}/"), action["body"])
            action["status"] = "updated"
        elif action["status"] == "delete":
            web.call("DELETE", web.ws(f"{action['path']}{action['id']}/"))
            action["status"] = "deleted"


# ---------------------------------------------------------------- pages

def plan_pages(web: Web, pages: list[dict], config: dict, generated: set[tuple[str, str]] | None = None) -> list[dict]:
    """`generated`: every (project, key) the generator made (with --only, `pages` is a part of it)."""
    projects = owned_here(web, config)
    actions, listed, matched = [], {}, set()
    for page in pages:
        base = {"kind": "page", "key": page["key"], "project": page["project"], "name": page["title"]}
        if page["project"] not in projects:
            actions.append({**base, "status": "skipped",
                            "detail": "the project does not exist yet or is not ours (run the reconciliation: a conflict is reported there)"})
            continue
        path = f"projects/{projects[page['project']]['id']}/pages/"
        if path not in listed:
            listed[path] = web.call("GET", web.ws(path)) or []
        same_name = [p for p in listed[path] if p.get("name") == page["title"]]
        ours = None
        for candidate in same_name:
            if str(candidate.get("owned_by")) != web.me:
                continue
            detail = web.call("GET", web.ws(f"{path}{candidate['id']}/"))
            found = PAGE_MARKER.search(detail.get("description_html") or "")
            if found and found.group(1, 2) == (page["project"], page["key"]):
                ours = {**candidate, "version": found.group(3)}
                matched.add(str(candidate["id"]))
                break
        if ours is None and same_name:
            actions.append({**base, "status": "foreign", "detail": "a page with this name exists without our marker: left alone"})
        elif ours is None:
            actions.append({**base, "status": "create", "path": path, "html": page["html"], "version": page["version"]})
        else:
            status = "unchanged" if ours["version"] == page["version"] else "update"
            actions.append({**base, "status": status, "id": ours["id"], "path": path, "html": page["html"], "version": page["version"]})
    # A page this module made that is no longer generated (pages.yaml dropped it): reported, never deleted; a person
    # archives it in Plane (docs/guides/plane.md "Pages").
    wanted = generated if generated is not None else {(p["project"], p["key"]) for p in pages}
    for path, rows in listed.items():
        for row in rows:
            if str(row.get("id")) in matched or str(row.get("owned_by")) != web.me:
                continue
            detail = web.call("GET", web.ws(f"{path}{row['id']}/"))
            found = PAGE_MARKER.search(detail.get("description_html") or "")
            if found and found.group(1, 2) not in wanted and not row.get("archived_at"):
                actions.append({"kind": "page", "key": found.group(2), "project": found.group(1), "name": row.get("name"),
                                "id": row["id"], "status": "retired",
                                "detail": "no longer generated: archive it in Plane (pages are never deleted from here)"})
    return actions


def apply_pages(web: Web, actions: list[dict], *, update: bool = False) -> None:
    """Creates the pages that do not exist; replaces the content of our pages whose version changed only with
    `update` (PATCH …/description/ with an empty description_binary: not verified live against a page's
    collaborative document, so the first update is a single-page canary checked in the UI)."""
    for action in actions:
        if action["status"] == "update" and not update:
            action["status"] = "update held (pass --update)"
            continue
        if action["status"] == "create":
            action["id"] = web.call("POST", web.ws(action["path"]),
                                    {"name": action["name"], "description_html": action["html"], "access": 0})["id"]
            action["status"] = "created"
        elif action["status"] == "update":
            web.call("PATCH", web.ws(f"{action['path']}{action['id']}/description/"),
                     {"description_html": action["html"], "description_binary": ""})
            action["status"] = "updated"


def load_pages(directory: Path) -> list[dict]:
    index = json.loads((directory / "index.json").read_text(encoding="utf-8"))
    return [{**entry, "html": (directory / entry["project"] / f"{entry['key']}.html").read_text(encoding="utf-8").rstrip("\n")}
            for entry in index]


def url_refusal(url: str) -> str | None:
    """None for https on the configured Plane host (no credentials, path, query or other port in the URL); the
    password is posted there. A loopback http address only for the offline tests (PLANE_WEB_LOOPBACK_TEST=1)."""
    parts = urllib.parse.urlparse(url)
    host = urllib.parse.urlparse(URL).hostname
    if os.environ.get("PLANE_WEB_LOOPBACK_TEST") == "1" and parts.scheme == "http" and parts.hostname == "127.0.0.1" \
            and parts.path in ("", "/") and not parts.username:
        return None
    if parts.scheme != "https" or parts.hostname != host or parts.port not in (None, 443) or parts.username \
            or parts.password is not None or parts.path not in ("", "/") or parts.query or parts.fragment:
        return f"--url {url!r}: only https://{host} (the automation account's password is sent there)"
    return None


def main(argv: list[str] | None = None, opener=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("what", choices=("views", "pages"))
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--remove", action="store_true", help="views only: delete the views this module created")
    ap.add_argument("--pages", type=Path, default=ROOT / ".local/plane-pages", help="scripts/plane-pages.py's output")
    ap.add_argument("--views", type=Path, default=plane_views.PATH)
    ap.add_argument("--url", default=URL, help=f"only https://{urllib.parse.urlparse(URL).hostname} (the password is sent there)")
    ap.add_argument("--only", action="append", default=[], metavar="PROJECT/KEY",
                    help="pages: only these (the single-page canary of the first live apply)")
    ap.add_argument("--update", action="store_true", help="pages: also replace the content of our changed pages")
    ap.add_argument("--workspace", default=WORKSPACE)
    args = ap.parse_args(argv)
    if args.remove and args.what != "views":
        ap.error("--remove is for views; pages are never deleted")
    if (args.only or args.update) and args.what != "pages":
        ap.error("--only and --update are for pages")
    refusal = url_refusal(args.url) or (args.apply and plane_projects.writes_refusal())
    if refusal:
        print(f"plane_web: refused: {refusal}", file=sys.stderr)
        return 2
    web = Web(args.url, args.workspace, opener)
    try:
        config = plane_projects.load()
        source = plane_views.load(args.views) if args.what == "views" else load_pages(args.pages)
        web.sign_in()
        if args.what == "views":
            actions = plan_views(web, source, config, remove=args.remove)
            if args.apply:
                apply_views(web, actions)
        else:
            generated = {(p["project"], p["key"]) for p in source}
            if args.only:
                unknown = sorted(set(args.only) - {f"{p['project']}/{p['key']}" for p in source})
                if unknown:
                    raise ValueError(f"--only: no generated page {', '.join(unknown)}")
                source = [p for p in source if f"{p['project']}/{p['key']}" in args.only]
            actions = plan_pages(web, source, config, generated)
            if args.apply:
                apply_pages(web, actions, update=args.update)
    except Refused as error:
        print(f"plane_web: refused: {error}", file=sys.stderr)
        return 2
    except (WebFailure, plane_views.ViewError, plane_projects.ConfigError, OSError, ValueError, KeyError) as error:
        print(f"plane_web: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    report = [{k: v for k, v in a.items() if k not in ("body", "html", "path")} for a in actions]
    print(json.dumps({"mode": "apply" if args.apply else "plan", "version": web.version, "actions": report}, indent=1))
    counts: dict[str, int] = {}
    for action in report:
        counts[action["status"]] = counts.get(action["status"], 0) + 1
    print(f"plane_web: {args.what}: " + ", ".join(f"{n} {s}" for s, n in sorted(counts.items())), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
