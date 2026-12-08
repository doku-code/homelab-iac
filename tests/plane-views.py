#!/usr/bin/env python3
"""Offline: the scheduling views (services/plane/views.yaml), the generated pages (services/plane/pages.yaml,
scripts/plane-pages.py) and the optional web-session module (scripts/plane_web.py) against a fake of Plane v1.5.1's
web application API on a loopback port. Nothing else is contacted."""
from __future__ import annotations

import contextlib
import copy
import datetime
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import http.client
import http.cookiejar
import io
import urllib.parse
import urllib.request
import urllib.response
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import plane_projects  # noqa: E402
import plane_views  # noqa: E402
import plane_web  # noqa: E402
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import plane_writes  # noqa: E402 - the worlds write whichever value the cutover commit leaves (TASK-097)
plane_writes.install()


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pages_mod = load("plane_pages", ROOT / "scripts/plane-pages.py")
NOW = datetime.datetime(2026, 12, 5, tzinfo=datetime.timezone.utc)
ME = "1d13ce47-f4b7-44e0-96dd-1e76893d8707"
PERSON = "6f4dc0f3-97fc-4c7e-9187-c14a013e566a"


def entry(tid, state, group, priority="medium", labels=(), project="IAC", updated="2026-12-04T10:00:00Z", rank=None):
    return {"external_id": tid, "state": state, "state_group": group, "priority": priority, "labels": list(labels),
            "project": project, "updated_at": updated, "ready_rank": rank}


def test_views_file():
    raw = yaml.safe_load((ROOT / "services/plane/views.yaml").read_text())
    views = plane_views.load()
    assert len(views) == 10 and len({v["key"] for v in views}) == 10
    assert [v["key"] for v in views] == ["active-assignments", "dependency-ready", "unassigned-backlog", "review-queue",
                                         "waiting-ci-publication", "blocked", "operator-decisions", "p0-infrastructure",
                                         "operational-verification", "recently-completed"]
    broken = {
        "unknown key": lambda d: d["views"][0]["filter"].update(colour=["red"]),
        "unknown state": lambda d: d["views"][1]["filter"].update(states=["Doing"]),
        "unknown priority": lambda d: d["views"][7]["filter"].update(priorities=["critical"]),
        "deps not true": lambda d: d["views"][1]["filter"].update(dependencies_done="yes"),
        "days not positive": lambda d: d["views"][9]["filter"].update(updated_within_days=0),
        "nested any": lambda d: d["views"][3]["filter"]["any"].append({"any": [{"states": ["Ready"]}]}),
        "duplicate key": lambda d: d["views"].append(copy.deepcopy(d["views"][0])),
        "bad scope": lambda d: d["views"][0].update(scope=["team"]),
        "bad order": lambda d: d["views"][0].update(order="random"),
        "missing field": lambda d: d["views"][0].pop("description"),
        "format": lambda d: d.update(format="x/2"),
        "empty filter": lambda d: d["views"][0].update(filter={}),
    }
    for name, change in broken.items():
        data = copy.deepcopy(raw)
        change(data)
        assert plane_views.problems(data), f"{name} is refused"
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "views.yaml"
        path.write_text("views: [")
        with contextlib.suppress(plane_views.ViewError):
            plane_views.load(path)
            raise AssertionError("unreadable file accepted")
    result = subprocess.run([sys.executable, str(ROOT / "scripts/plane_views.py"), "check"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_evaluate():
    views = {v["key"]: v for v in plane_views.load()}
    board = [entry("TASK-1", "Ready", "unstarted", "high"),
             entry("TASK-2", "Ready", "unstarted", "urgent", project="SSDK"),
             entry("TASK-3", "Ready", "unstarted", "urgent"),                                   # an open dependency
             entry("TASK-4", "Ready", "unstarted", "urgent", labels=["agent:w4"]),
             entry("TASK-5", "Implementation", "started", labels=["agent:w5", "worker:ready"]),
             entry("TASK-6", "Blocked / Waiting for Approval", "unstarted", "high", labels=["approval:operator"]),
             entry("TASK-7", "Done", "completed", updated="2026-12-01T00:00:00Z"),
             entry("TASK-8", "Done", "completed", updated="2026-10-01T00:00:00Z"),
             entry("TASK-9", "Backlog", "backlog", "urgent", labels=["workstream/Infrastructure"], project="HOMEL"),
             entry("TASK-10", "Review", "started", updated="2026-12-04T12:00:00Z")]
    git = {"TASK-3": {"open_dependencies": ["TASK-9"]}}
    keys = lambda key, project=None: [e["external_id"] for e in plane_views.evaluate(views[key], board, git, NOW, project)]  # noqa: E731
    assert keys("dependency-ready") == ["TASK-2", "TASK-1"], "priority first; open dependency and assigned left out"
    assert keys("dependency-ready", "IAC") == ["TASK-1"]
    assert keys("active-assignments") == ["TASK-4", "TASK-5"]
    assert keys("unassigned-backlog") == ["TASK-2", "TASK-3", "TASK-9", "TASK-1"]
    assert keys("review-queue") == ["TASK-10", "TASK-5"], "newest first; Review or worker:ready"
    assert keys("blocked") == keys("operator-decisions") == ["TASK-6"]
    assert keys("p0-infrastructure") == ["TASK-9"]
    assert keys("recently-completed") == ["TASK-7"], "older than 14 days left out"
    assert plane_views.evaluate(views["recently-completed"], [entry("T", "Done", "completed", updated="")], {}, NOW), \
        "an update time that cannot be read is kept"
    with contextlib.suppress(plane_views.ViewError):
        plane_views.by_key(list(views.values()), "nope")
        raise AssertionError("unknown view")


def test_checklist_and_rich_filters():
    views = plane_views.load()
    text = plane_views.checklist(views)
    for view in views:
        assert f"[{view['key']}] {view['name']}" in text
    assert "State is any of: Ready" in text and "not expressible in Plane: every dependency completed" in text
    assert "Labels do NOT include any label starting with: agent:" in text
    result = subprocess.run([sys.executable, str(ROOT / "scripts/plane_views.py"), "checklist"], capture_output=True, text=True)
    assert result.returncode == 0 and result.stdout.strip() == text.strip()
    ids = {"states": {"Ready": ["s-r1", "s-r2"], "Review": ["s-v"]},
           "labels": {"agent:w1": ["l-a1"], "agent:w2": ["l-a2"], "worker:ready": ["l-w"]}}
    by = {v["key"]: v for v in views}
    assert plane_views.rich_filters(by["dependency-ready"]["filter"], ids) == {
        "and": [{"state_id__in": ["s-r1", "s-r2"]}, {"not": {"label_id__in": ["l-a1", "l-a2"]}}]}, "dependencies_done is left out"
    assert plane_views.rich_filters(by["review-queue"]["filter"], ids) == {
        "or": [{"state_id__in": ["s-v"]}, {"label_id__in": ["l-w"]}]}
    assert {"state_group__in": ["none"]} in plane_views.rich_filters(by["operator-decisions"]["filter"], ids)["and"], \
        "a label that does not exist yet matches nothing (never an unfiltered view)"
    with contextlib.suppress(plane_views.ViewError):
        plane_views.rich_filters({"states": ["Done"]}, ids)
        raise AssertionError("a state without an id")


def test_pages():
    config = plane_projects.load()
    pages = pages_mod.build(ROOT, config)
    again = pages_mod.build(ROOT, config)
    assert pages == again, "deterministic"
    keyset = {(p["project"], p["key"]) for p in pages}
    assert {k for p, k in keyset if p == "HOMEL"} == {"handbook", "roadmap", "portal"}, "Plane pages stay light (TASK-087)"
    assert {(s["project"], "overview") for s in config["repositories"].values()} <= keyset, "every repository project"
    for page in pages:
        assert "Git is authoritative" in page["markdown"] and pages_mod.SOURCE_URL in page["markdown"]
        found = plane_web.PAGE_MARKER.search(page["html"])
        assert found and found.group(1, 2, 3) == (page["project"], page["key"], page["version"]), page["key"]
        assert "<script" not in page["html"].lower()
    homel = {p["key"]: p for p in pages if p["project"] == "HOMEL"}
    assert "| M017 " in homel["roadmap"]["markdown"] or "[M017]" in homel["roadmap"]["markdown"]
    portal = homel["portal"]["markdown"]
    assert "(https://wiki.doku-lab.net/docs/architecture/platform) ([source](" in portal and "## Overview" not in portal, \
        "the portal links the knowledge base, it never copies it"
    assert "services/plane/pages.yaml" in portal.split("\n\n")[1], "the portal page's own source"
    assert "](../" not in "".join(p["markdown"] for p in pages), "relative links are made absolute"
    psdk = next(p for p in pages if p["project"] == "PSDK")
    assert "doku-automation/doku-plane-sdk" in psdk["markdown"] and "## Public interface" in psdk["markdown"]
    # HTML: escaped, links kept.
    assert pages_mod.to_html("a <b> & [x](https://e/) `c<d>`") == \
        '<p>a &lt;b&gt; &amp; <a href="https://e/">x</a> <code>c&lt;d&gt;</code></p>'
    # A section that disappeared is an error, not a silently empty page.
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for rel in ("services/plane", "docs/architecture", "docs/hubs", "milestones", "tasks"):
            shutil.copytree(ROOT / rel, root / rel)
        for rel in ("docs/guides", "docs/decisions"):
            shutil.copytree(ROOT / rel, root / rel)
        (root / "docs/home.md").write_text("x")
        (root / "docs/handoff.md").write_text("x")
        out = root / "out"
        result = subprocess.run([sys.executable, str(ROOT / "scripts/plane-pages.py"), "--root", str(root), "--output", str(out), "--list"],
                                capture_output=True, text=True)
        assert result.returncode == 0 and "PSDK" in result.stdout, result.stderr
        index = json.loads((out / "index.json").read_text())
        assert len(index) == len(pages) and (out / "HOMEL/handbook.md").exists() and (out / "IAC/overview.html").exists()
        path = root / "docs/architecture/dokulab-program.md"
        path.write_text(path.read_text().replace("## Milestones and waves", "## Waves"))
        result = subprocess.run([sys.executable, str(ROOT / "scripts/plane-pages.py"), "--root", str(root), "--output", str(out)],
                                capture_output=True, text=True)
        assert result.returncode == 1 and "no heading 'Milestones and waves'" in result.stderr


# ---------------------------------------------------------------- a fake of Plane v1.5.1's web application API

SIGN_IN = "correct horse"  # the sign-in the fake accepts (a test value)


class FakeWeb:
    def __init__(self, version="1.5.1"):
        self.version, self.accepted = version, SIGN_IN
        # identifier → (id, name, created_by): TOFU has a configured identifier but a person created it (not ours)
        self.projects = {"HOMEL": ("p-homel", "Program", PERSON), "IAC": ("p-iac", "homelab iac", ME),
                         "TOFU": ("p-tofu", "Tofu demo", PERSON)}
        self.views = {"views/": [], "projects/p-homel/views/": [], "projects/p-iac/views/": [], "projects/p-tofu/views/": []}
        self.pages = {"projects/p-homel/pages/": [], "projects/p-iac/pages/": [], "projects/p-tofu/pages/": []}
        self.log: list[tuple[str, str]] = []
        self.seq = 0

    def answer(self, method: str, path: str, headers: dict[str, str], raw: bytes):
        """One request of Plane's web API: (status, JSON body or None, [(header, value)]); `headers` lower-cased."""
        fake = self

        def reply(status, body=None, extra=()):
            return status, body, list(extra)

        def signed_in():
            return "session-id=s1" in (headers.get("cookie") or "")

        fake.log.append((method, path))
        if path == "/api/instances/":
            return reply(200, {"config": {}, "instance": {"current_version": f"v{fake.version}"}})
        if path == "/auth/get-csrf-token/":
            return reply(200, {"csrf_token": "t0"}, [("Set-Cookie", "csrftoken=t0; Path=/")])
        if path == "/auth/sign-in/":
            form = urllib.parse.parse_qs(raw.decode())
            if form.get("csrfmiddlewaretoken") != ["t0"] or headers.get("x-csrftoken") != "t0":
                return reply(403, {"detail": "CSRF"})
            if form.get("password") != [fake.accepted]:
                return reply(302, None, [("Location", "/?error_code=5005&error_message=AUTHENTICATION_FAILED")])
            return reply(302, None, [("Location", "/"), ("Set-Cookie", "session-id=s1; Path=/; HttpOnly"),
                                          ("Set-Cookie", "csrftoken=t1; Path=/")])
        if not signed_in():
            return reply(401, {"detail": "not signed in"})
        if method != "GET" and headers.get("x-csrftoken") != "t1":
            return reply(403, {"detail": "CSRF rotated token expected"})
        if path == "/api/users/me/":
            return reply(200, {"id": ME})
        rest = path.removeprefix("/api/workspaces/homelab-iac/")
        if rest == "projects/":
            return reply(200, [{"id": pid, "identifier": ident, "name": name, "created_by": by}
                                    for ident, (pid, name, by) in fake.projects.items()])
        found = re.fullmatch(r"projects/(p-[a-z]+)/(states|issue-labels)/", rest)
        if found:
            if found.group(2) == "states":
                names = ["Backlog", "Ready", "Blocked / Waiting for Approval", "Implementation", "Review",
                         "Waiting for CI", "Integration / Operational Verification", "Done", "Cancelled"]
                return reply(200, [{"id": f"{found.group(1)}-s{n}", "name": s} for n, s in enumerate(names)])
            return reply(200, [{"id": f"{found.group(1)}-agent", "name": "agent:w1", "parent": None},
                                    {"id": f"{found.group(1)}-ws", "name": "workstream", "parent": None},
                                    {"id": f"{found.group(1)}-infra", "name": "workstream/Infrastructure", "parent": f"{found.group(1)}-ws"}])
        body = json.loads(raw) if raw else {}
        for store, kind in ((fake.views, "views/"), (fake.pages, "pages/")):
            for base, rows in store.items():
                if rest == base:
                    if method == "GET":
                        return reply(200, [{k: v for k, v in r.items() if k != "description_html"} for r in rows])
                    if method == "POST":
                        fake.seq += 1
                        row = {**body, "id": f"{kind[0]}{fake.seq}", "owned_by": ME}
                        rows.append(row)
                        return reply(201, row)
                if rest.startswith(base):
                    tail = rest[len(base):].strip("/").split("/")
                    row = next((r for r in rows if r["id"] == tail[0]), None)
                    if row is None:
                        return reply(404, {})
                    if row["owned_by"] != ME and method != "GET":
                        return reply(403, {"detail": "only the owner"})
                    if method == "GET":
                        return reply(200, row)
                    if method == "DELETE" and kind == "views/":
                        rows.remove(row)
                        return reply(204)
                    if method == "PATCH" and (kind == "views/" or tail[1:] == ["description"]):
                        row.update(body)
                        return reply(200, row)
        return reply(404, {"detail": rest})


class FakeHTTPS(urllib.request.BaseHandler):
    """The fake web API as a urllib handler: plane_web's real https URL, answered in process (no socket)."""
    handler_order = 50  # before the proxy and the real HTTPS handler

    def __init__(self, fake: FakeWeb):
        self.fake = fake

    def https_open(self, request):
        parts = urllib.parse.urlsplit(request.full_url)
        assert parts.hostname == "plane.doku-lab.net" and parts.port is None, request.full_url
        headers = {k.lower(): v for k, v in request.header_items()}
        status, body, extra = self.fake.answer(request.get_method(), parts.path, headers, request.data or b"")
        raw = json.dumps(body).encode() if body is not None else b""
        message = http.client.HTTPMessage()
        for name, value in extra:
            message[name] = value  # appended: two Set-Cookie headers stay two
        message["Content-Type"] = "application/json"
        message["Content-Length"] = str(len(raw))
        response = urllib.response.addinfourl(io.BytesIO(raw), message, request.full_url, status)
        response.msg = http.client.responses.get(status, "")
        return response


def web(fake: FakeWeb, *args, env=None):
    """plane_web.main in process against `fake`, at the production URL (https://plane.doku-lab.net), through the
    opener plane_web builds (cookies, no redirects) plus FakeHTTPS; PLANE_WEB_LOOPBACK_TEST is not set."""
    environment = {k: v for k, v in os.environ.items() if not k.startswith(("PLANE_AUTOMATION", "PLANE_WEB_LOOPBACK"))}
    environment.update(env if env is not None else {"PLANE_AUTOMATION_EMAIL": "automation@example.invalid",
                                                     "PLANE_AUTOMATION_PASSWORD": SIGN_IN})
    # Web reads its session from its own jar (Web.jar); the opener's cookie processor gets that same jar.
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), plane_web._NoRedirect, FakeHTTPS(fake))
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, environment, clear=True), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            mock.patch.object(plane_web.http.cookiejar, "CookieJar", lambda: jar):
        try:
            code = plane_web.main([*args, "--url", "https://plane.doku-lab.net"], opener=opener)
        except SystemExit as error:  # argparse
            code = error.code if isinstance(error.code, int) else 2
    result = types.SimpleNamespace(returncode=code, stdout=out.getvalue(), stderr=err.getvalue())
    return result, (json.loads(result.stdout) if code == 0 else None)


def refused_web(*args, url="http://127.0.0.1:9", env=None):
    """plane_web.py as a process, refused before any request: `url` is never contacted (nothing listens there)."""
    environment = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_AUTOMATION")}
    environment["PLANE_WEB_LOOPBACK_TEST"] = "1"
    environment.update(env if env is not None else {"PLANE_AUTOMATION_EMAIL": "automation@example.invalid",
                                                     "PLANE_AUTOMATION_PASSWORD": SIGN_IN})
    return subprocess.run([sys.executable, str(ROOT / "scripts/plane_web.py"), *args, "--url", url], capture_output=True,
                          text=True, env=environment, timeout=120)


def test_web_refusals():
    """Refusals that come before any request (never skipped): no password; a password as an argument; the sign-in
    only to https://plane.doku-lab.net (plain http, another host, port, user@, a path, localhost); the loopback
    address only with PLANE_WEB_LOOPBACK_TEST=1 (the tests'); `pages --remove`. Stderr and exit code only."""
    result = refused_web("views", env={})
    assert result.returncode == 2 and "PLANE_AUTOMATION_PASSWORD" in result.stderr, result.stderr
    result = refused_web("views", "--password", "x")
    assert result.returncode == 2 and "unrecognized arguments" in result.stderr
    for other in ("http://plane.doku-lab.net", "https://plane.example.invalid", "https://plane.doku-lab.net:8443",
                  "https://user@plane.doku-lab.net", "https://plane.doku-lab.net/x", "http://localhost:9"):
        result = refused_web("views", url=other)
        assert result.returncode == 2 and "only https://plane.doku-lab.net" in result.stderr, (other, result.stderr)
    result = refused_web("views", env={"PLANE_AUTOMATION_EMAIL": "a@example.invalid", "PLANE_AUTOMATION_PASSWORD": SIGN_IN,
                                       "PLANE_WEB_LOOPBACK_TEST": ""})
    assert result.returncode == 2 and "refused" in result.stderr and "only https://plane.doku-lab.net" in result.stderr, \
        "loopback only for the tests"
    result = refused_web("pages", "--remove")
    assert result.returncode == 2 and "pages are never deleted" in result.stderr

def test_web_views():
    fake = FakeWeb()
    fake.views["projects/p-iac/views/"].append({"id": "person-1", "name": "Blocked", "owned_by": PERSON,
                                                "description": "mine", "rich_filters": {}})
    with contextlib.nullcontext(fake) as url:
        # No password in the environment: refused before any request (test_web_refusals for the process).
        result, _ = web(url, "views", env={})
        assert result.returncode == 2 and "PLANE_AUTOMATION_PASSWORD" in result.stderr and fake.log == []
        # A sign-in the fake does not accept: refused, the value never printed.
        fake.accepted = "other"
        result, _ = web(url, "views")
        assert result.returncode == 2 and "5005" in result.stderr and SIGN_IN not in result.stderr + result.stdout
        fake.accepted = SIGN_IN
        # Plan: 10 workspace views + 10 per project; the person's view of the same name is foreign.
        result, plan = web(url, "views")
        assert result.returncode == 0, result.stderr
        status = [(a["project"], a["key"], a["status"]) for a in plan["actions"]]
        assert ("IAC", "blocked", "foreign") in status and len(status) == 30
        assert sum(s == "create" for _, _, s in status) == 29 and plan["mode"] == "plan" and plan["version"] == "1.5.1"
        assert not [m for m, _ in fake.log if m != "GET" and m != "POST"] and \
            {p for m, p in fake.log if m == "POST"} == {"/auth/sign-in/"}, "a plan writes nothing"
        # Apply, then idempotent; the person's view is untouched.
        result, applied = web(url, "views", "--apply")
        assert result.returncode == 0 and sum(a["status"] == "created" for a in applied["actions"]) == 29, result.stderr
        ours = [v for v in fake.views["projects/p-iac/views/"] if v["owned_by"] == ME]
        dep = next(v for v in ours if v["name"] == "Dependency-ready")
        assert "[homelab-iac view dependency-ready]" in dep["description"] and "dependencies_done" in dep["description"]
        assert dep["rich_filters"] == {"and": [{"state_id__in": ["p-iac-s1"]}, {"not": {"label_id__in": ["p-iac-agent"]}}]}
        assert dep["display_filters"]["order_by"] == "priority"
        ws_p0 = next(v for v in fake.views["views/"] if v["name"] == "P0 infrastructure")
        assert {"label_id__in": ["p-homel-infra", "p-iac-infra"]} in ws_p0["rich_filters"]["and"], "a workspace view spans projects"
        assert fake.views["projects/p-tofu/views/"] == [] and not [p for _, p in fake.log if "p-tofu" in p], \
            "a project with a configured identifier that is not ours is never read or written (plane_projects.owned)"
        assert "TOFU" not in {a["project"] for a in applied["actions"]}
        result, again = web(url, "views", "--apply")
        assert {a["status"] for a in again["actions"]} == {"unchanged", "foreign"}
        # A changed definition is an update of our view only.
        dep["description"] = "edited in the UI [homelab-iac view dependency-ready]"
        result, again = web(url, "views", "--apply")
        assert [(a["project"], a["key"]) for a in again["actions"] if a["status"] == "updated"] == [("IAC", "dependency-ready")]
        # Remove: only ours; the person's view stays.
        result, removed = web(url, "views", "--remove", "--apply")
        assert result.returncode == 0 and sum(a["status"] == "deleted" for a in removed["actions"]) == 29
        assert fake.views["projects/p-iac/views/"] == [{"id": "person-1", "name": "Blocked", "owned_by": PERSON,
                                                        "description": "mine", "rich_filters": {}}]
        assert not [p for m, p in fake.log if m == "DELETE" and "person-1" in p]
        # Another release: refused before signing in.
        fake.version, before = "1.6.0", len(fake.log)
        result, _ = web(url, "views")
        assert result.returncode == 2 and "1.6.0 is not a supported version" in result.stderr
        assert [p for _, p in fake.log[before:]] == ["/api/instances/"]


def test_web_pages():
    fake = FakeWeb()
    with tempfile.TemporaryDirectory() as directory:
        out = Path(directory)
        result = subprocess.run([sys.executable, str(ROOT / "scripts/plane-pages.py"), "--output", str(out)], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        fake.pages["projects/p-iac/pages/"].append({"id": "person-p", "name": "homelab-iac: overview", "owned_by": PERSON,
                                                    "description_html": "<p>my notes</p>"})
        # A page generated before TASK-087 slimmed the pages (pages.yaml no longer has it): reported, never deleted.
        fake.pages["projects/p-homel/pages/"].append({"id": "old-recovery", "name": "Recovery guidance", "owned_by": ME,
                                                      "description_html": "<p>homelab-iac page HOMEL/recovery, version 0123456789ab</p>"})
        with contextlib.nullcontext(fake) as url:
            result, plan = web(url, "pages", "--pages", str(out))
            assert result.returncode == 0, result.stderr
            status = {(a["project"], a["key"]): a["status"] for a in plan["actions"]}
            assert status[("HOMEL", "handbook")] == "create" and status[("IAC", "overview")] == "foreign"
            assert status[("HOMEL", "recovery")] == "retired" and ("HOMEL", "portal") in status
            assert status[("PSDK", "overview")] == "skipped", "a project that does not exist yet"
            result, _ = web(url, "pages", "--pages", str(out), "--apply")
            homel = fake.pages["projects/p-homel/pages/"]
            assert result.returncode == 0 and len(homel) == 4 and any(p["id"] == "old-recovery" for p in homel)
            assert all("Git is authoritative" in p["description_html"] for p in homel if p["id"] != "old-recovery")
            assert fake.pages["projects/p-iac/pages/"][0]["description_html"] == "<p>my notes</p>", "a person's page is left alone"
            assert fake.pages["projects/p-tofu/pages/"] == [] and status[("TOFU", "overview")] == "skipped", "not ours"
            result, again = web(url, "pages", "--pages", str(out), "--apply")
            assert {a["status"] for a in again["actions"]} == {"unchanged", "foreign", "skipped", "retired"}
            # A newer generation: only the changed page is updated, through the description endpoint.
            index = json.loads((out / "index.json").read_text())
            first = next(e for e in index if e["key"] == "handbook")
            html_path = out / "HOMEL/handbook.html"
            text = html_path.read_text().replace(first["version"], "0123456789ab").replace("<p>How", "<p>Now how")
            html_path.write_text(text)
            first["version"] = "0123456789ab"
            (out / "index.json").write_text(json.dumps(index))
            # An update is held without --update (the collaborative document: first a single-page canary).
            result, again = web(url, "pages", "--pages", str(out), "--apply")
            assert result.returncode == 0 and [a["key"] for a in again["actions"] if a["status"].startswith("update held")] == ["handbook"]
            assert not [m for m, _ in fake.log if m == "PATCH"]
            result, _ = web(url, "pages", "--pages", str(out), "--only", "HOMEL/nothing", "--apply", "--update")
            assert result.returncode == 1 and "no generated page HOMEL/nothing" in result.stderr
            result, _ = web(url, "views", "--only", "HOMEL/handbook")
            assert result.returncode == 2 and "--only and --update are for pages" in result.stderr
            result, again = web(url, "pages", "--pages", str(out), "--only", "HOMEL/handbook", "--apply", "--update")
            assert [(a["key"], a["status"]) for a in again["actions"]] == [("handbook", "updated"), ("recovery", "retired")], again
            assert ("PATCH", f"/api/workspaces/homelab-iac/projects/p-homel/pages/{next(p['id'] for p in homel if p['name'] == 'Handbook')}/description/") in fake.log
            assert not [m for m, _ in fake.log if m == "DELETE"], "pages are never deleted"


def test_wiring():
    makefile = (ROOT / "Makefile").read_text()
    for target in ("plane-cycle", "plane-queue", "plane-views-checklist", "plane-views-plan", "plane-views-apply",
                   "plane-pages", "plane-pages-plan", "plane-pages-apply", "plane-migrate-plan", "plane-migrate-apply"):
        assert re.search(rf"^{target}:", makefile, re.M), target
    assert "PLANE_VIEWS_APPROVED" in makefile and "PLANE_PAGES_APPROVED" in makefile and "PLANE_MIGRATE_APPROVED" in makefile
    assert "$(call PLANE_SYNC_RUN,--apply,/plane /windmill,migrate," in makefile and "PLANE_MIGRATE_NO_SCHEDULE" not in makefile, \
        "the migration always asks Windmill: no override"
    assert "$(foreach page,$(PLANE_PAGES_ONLY),--only $(page)) $(if $(filter yes,$(PLANE_PAGES_UPDATE)),--update)" in makefile
    assert makefile.count("$(PLANE_WEB_PAGES_FLAGS)") == 2, "plan and apply see the same pages"
    assert "tests/plane-views.py" in (ROOT / ".forgejo/workflows/validate.yml").read_text()
    assert "SUPPORTED = (\"1.5.1\",)" in (ROOT / "scripts/plane_web.py").read_text()
    for name in ("plane_web.py", "plane-pages.py", "plane_views.py"):
        text = (ROOT / "scripts" / name).read_text()
        assert "subprocess" not in text and "eval(" not in text and "exec(" not in text, f"{name}: nothing from Plane runs"
    assert "argv" not in re.sub(r"argv: list\[str\] \| None = None|parse_args\(argv\)|main\(argv", "",
                                (ROOT / "scripts/plane_web.py").read_text()), "the password is never an argument"


# The cases that need a local listener: none (the fake web API is a urllib handler, FakeHTTPS). The merge gate's
# steps unit denies loopback (TASK-064); a case added here prints SKIPPED there and runs in CI.
LOOPBACK: set[str] = set()


def main():
    tests = (test_views_file, test_evaluate, test_checklist_and_rich_filters, test_pages, test_web_refusals, test_web_views, test_web_pages, test_wiring)
    for test in tests:
        if test.__name__ in LOOPBACK and os.environ.get("MERGE_GATE_NO_LOOPBACK") == "1":
            print(f"SKIPPED {test.__name__}: no loopback in the merge gate's steps unit (CI runs it)")
            continue
        if len(sys.argv) < 2 or test.__name__ in sys.argv[1:]:
            test()
    print("PASS: plane-views (the ten views: file, evaluation, checklist, rich filters; generated pages: deterministic, "
          "authoritative source, markers; plane_web against a fake v1.5.1 web API: pinned version, password from the "
          "environment, plan/apply, only its own views and pages, removal, Make and CI wiring)")


if __name__ == "__main__":
    main()
