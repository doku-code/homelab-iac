#!/usr/bin/env python3
"""Offline: the OpenProject structure as code (TASK-094, docs/guides/openproject-structure.md).

- services/openproject/structure.yaml against the registry and every task record (every repository spelling and
  stage mapped, an unknown spelling refused, the status table), and the worker role's limits as data;
- scripts/openproject_api.py against the fake API (tests/fixtures/openproject/fake_openproject.py): pagination,
  bounded retries on 429/5xx then a one-line refusal, lockVersion conflicts retried, no token anywhere but the
  Authorization header;
- scripts/openproject-structure.py plan/apply against the fake: the administration gate, creation, idempotence (a second
  apply has nothing to do), a foreign object refused, a 5xx retried then refused, only documented paths
  (tests/fixtures/openproject/api-v3-reduced.yml);
- the permission table through API v3 and through the native MCP endpoint (scripts/openproject_mcp.py against the
  fake's POST /mcp): each refusal form counted, an unclassifiable answer failed, the token in no output;
- the administration checklist: generated from the same file, equal to the guide's copy, every permission of
  OpenProject 18.0.1 by its interface label; no seed writes anything; Make and CI wiring.
No network, no listener, no installed harness: runs with PATH=/usr/bin:/bin.
"""
import copy
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(1, str(ROOT / "tests/fixtures/openproject"))
import fake_openproject  # noqa: E402
import text_guard  # noqa: E402
import openproject_api as op  # noqa: E402
import openproject_checks  # noqa: E402
import openproject_mcp as mcp  # noqa: E402
import openproject_text as opt  # noqa: E402
import openproject_config as oc  # noqa: E402

TOKEN = "PLACEHOLDER-OPENPROJECT-TOKEN-0123456789"
URL = "https://openproject.example.invalid"
REDUCED = yaml.safe_load((ROOT / "tests/fixtures/openproject/api-v3-reduced.yml").read_text())


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ops = load("openproject_structure", ROOT / "scripts/openproject-structure.py")


def client(fake, **kwargs):
    kwargs.setdefault("sleep", lambda s: None)
    return text_guard.GuardedClient(URL, token_env=op.ADMIN_TOKEN_ENV, transport=fake, token=TOKEN, **kwargs)


def run(fake, *argv):
    out = io.StringIO()
    code = ops.main(list(argv), client=client(fake), out=out)
    return code, out.getvalue()


def documented(method: str, path: str) -> bool:
    path = path.split("?", 1)[0]
    for template, methods in REDUCED["paths"].items():
        pattern = "^" + re.sub(r"\\\{[a-z_]+\\\}", r"[^/]+", re.escape(template)) + "$"
        if re.match(pattern, path) and method.lower() in methods:
            return True
    return False


def assert_documented(fake):
    for method, url, _ in fake.log:
        path = url.split(URL, 1)[1]
        assert documented(method, path), f"{method} {path} is not in the reduced API v3 specification"


def assert_no_token(fake, *texts):
    for text in texts:
        assert TOKEN not in text, "the token appears in output"
    for _, url, headers in fake.log:
        assert TOKEN not in url
        assert all(TOKEN not in str(v) for k, v in headers.items() if k != "Authorization")


def config():
    return oc.load()


FAKES: list = []   # every fake of the running test: main() requires each one's `ignored` empty afterwards
# The tests that provoke a dropped link or column on purpose and assert it themselves.
EXPECTS_DROPS = {"test_apply_and_idempotence", "test_permission_table"}


def seeded_fake():
    fake = fake_openproject.Fake(token=TOKEN)
    FAKES.append(fake)
    fake.seed_standard()
    fake.seed_structure(config())
    return fake


# -- the configuration ---------------------------------------------------------------------------------------------
def test_structure_file():
    cfg = config()
    tasks = oc.task_records(ROOT)
    assert tasks and len(tasks) == len(list((ROOT / "tasks").glob("*.md"))), "every task record is read"
    assert oc.record_problems(cfg, tasks) == []
    assert oc.registry_problems(cfg, ROOT) == [], "one subproject per registry repository, no other"
    spellings = {t["program"]["repo"] for t in tasks if isinstance(t.get("program"), dict)}
    assert spellings <= set(cfg["repository_spellings"]), f"unmapped: {spellings - set(cfg['repository_spellings'])}"
    stages = {t["program"].get("stage", "planned") for t in tasks if isinstance(t.get("program"), dict)}
    assert stages <= set(oc.STAGES)
    # an unknown spelling is refused, never guessed
    bad = {"id": "TASK-999", "status": "planned", "priority": "low", "program": {"repo": "Homelab/homelab-IAC", "stage": "planned"}}
    try:
        oc.project_of(bad, cfg)
        raise AssertionError("an unknown spelling must be refused")
    except oc.MappingError as error:
        assert "repository_spellings" in str(error)
    # several repositories go to the parent, a record without a program block to homelab-iac
    assert oc.project_of({"id": "TASK-1", "program": {"repo": "Homelab/homelab-iac + doku-platform/renovate-config"}}, cfg) == "parent"
    assert oc.project_of({"id": "TASK-1"}, cfg) == "homelab-iac"
    # no empty domain project
    broken = copy.deepcopy(cfg)
    broken["projects"]["domains"]["observability"] = {"identifier": "observability", "name": "Observability"}
    assert any("empty project" in p for p in oc.record_problems(broken, tasks))
    # categories are the three of 18.0.1 and every status has one
    assert {s["category"] for s in cfg["statuses"]} == set(oc.CATEGORIES)
    assert [s["name"] for s in cfg["statuses"] if s.get("default")] == ["Backlog"]
    assert len(oc.milestone_records(ROOT)) == len(list((ROOT / "milestones").glob("*.md"))) > 0
    assert oc.version_name({"id": "M023", "title": "P0 storage"}) == "M023 P0 storage"
    # the validation catches what matters
    for mutate, needle in (
            (lambda c: c["roles"]["worker"]["permissions"].append("edit_work_packages"), "forbidden permission"),
            (lambda c: c["workflows"]["worker"].append({"from": "Review", "to": "Done", "assignee": True}), "closes work"),
            (lambda c: c["workflows"]["worker"].append({"from": "Ready", "to": "Implementation"}), "assignee: true"),
            (lambda c: c["repository_spellings"].update({"x": "nowhere"}), "unknown project"),
            (lambda c: c["statuses"].append({"name": "Odd", "category": "open"}), "category"),
            (lambda c: c["queries"][0]["filters"].append({"filter": "status", "operator": "=", "statuses": ["Nope"]}), "not defined"),
            (lambda c: c["users"]["worker"].update({"email": "someone@example.com"}), ".invalid"),
    ):
        data = copy.deepcopy(cfg)
        mutate(data)
        assert any(needle in p for p in oc.problems(data)), needle


def test_status_mapping():
    cfg = config()
    done = {"TASK-1": "completed", "TASK-2": "planned"}

    def task(**kw):
        prog = {"repo": "homelab-iac", "stage": kw.pop("stage", "planned"), "workstream": kw.pop("workstream", "Infrastructure")}
        prog.update(kw.pop("prog", {}))
        return {"id": "TASK-9", "status": kw.pop("status", "planned"), "priority": "high", "program": prog, **kw}

    assert oc.status_of(task(status="completed", stage="done"), done, cfg) == "Done"
    assert oc.status_of(task(status="cancelled"), done, cfg) == "Cancelled"
    assert oc.status_of(task(status="cancelled", superseded_by=["TASK-1"]), done, cfg) == "Superseded"
    assert oc.status_of(task(status="blocked"), done, cfg) == "Blocked"
    assert oc.status_of(task(status="blocked", prog={"authorization": "needs the operator: x"}), done, cfg) == "Waiting for Approval"
    assert oc.status_of(task(status="in-progress", stage="review", prog={"blockers": "x"}), done, cfg) == "Blocked", \
        "blockers and no agent working"
    for stage, status in (("implementation", "Implementation"), ("review", "Review"), ("ci", "Waiting for CI"),
                          ("publication", "Publication"), ("operational-verification", "Integration / Operational Verification"),
                          ("consumer-integration", "Integration / Operational Verification")):
        assert oc.status_of(task(status="in-progress", stage=stage, prog={"agent": "w1"}), done, cfg) == status
    assert oc.status_of(task(depends_on=["TASK-1"]), done, cfg) == "Ready"
    assert oc.status_of(task(depends_on=["TASK-2"]), done, cfg) == "Backlog", "an open dependency"
    assert oc.status_of(task(workstream=None), done, cfg) == "Backlog", "not triaged"
    try:
        oc.status_of(task(status="planned", stage="review"), done, cfg)
        raise AssertionError("a status that contradicts its stage is refused")
    except oc.MappingError:
        pass
    legacy = {"id": "TASK-5", "status": "completed", "priority": "low"}
    assert oc.status_of(legacy, done, cfg) == "Done"
    assert oc.status_of(dict(legacy, status="in-progress"), done, cfg) == "Implementation"
    # the real records: never a blanket Backlog
    tasks = oc.task_records(ROOT)
    statuses = {t["id"]: t["status"] for t in tasks}
    mapped = {oc.status_of(t, statuses, cfg) for t in tasks}
    assert {"Done", "Ready", "Backlog"} <= mapped and len(mapped) >= 5
    assert oc.priority_of({"priority": "critical"}, cfg) == "Immediate"


def test_worker_role_limits():
    cfg = config()
    worker = cfg["roles"]["worker"]["permissions"]
    # add_work_packages: 18.0.1 creates in any status of the type (live, 2026-12-07), so a worker that creates could
    # approve its own work; it reports discovered work as a comment instead (TASK-094)
    for permission in ("add_work_packages", "edit_work_packages", "delete_work_packages", "manage_members",
                       "manage_public_queries", "save_queries", "manage_board_views", "manage_versions", "assign_versions"):
        assert permission in cfg["worker_forbidden_permissions"] and permission not in worker, permission
    # the exact set, as for the reader: a permission added to the role fails here whether the forbidden list names it
    assert worker == ["view_project", "view_members", "view_work_packages", "add_work_package_comments",
                      "edit_own_work_package_comments", "add_work_package_attachments", "change_work_package_status",
                      "work_package_assigned", "view_work_package_watchers"], worker
    catalogue = oc.permission_catalogue()
    assert set(cfg["worker_forbidden_permissions"]) <= set(catalogue), "the forbidden list names 18.0.1's permissions"
    assert not set(cfg["worker_forbidden_permissions"]) & set(worker)
    closed = {s["name"] for s in cfg["statuses"] if s["category"] == "closed"}
    assert all(step["to"] not in closed and step["assignee"] is True for step in cfg["workflows"]["worker"])
    assert {(s["from"], s["to"]) for s in cfg["workflows"]["worker"]} == {("Implementation", "Review")}
    assert cfg["workflows"]["reader"] == [] and cfg["roles"]["reader"]["permissions"] == \
        ["view_project", "view_members", "view_work_packages", "view_work_package_watchers"]
    lead = cfg["roles"]["lead"]["permissions"]
    catalogue = oc.permission_catalogue()
    assert isinstance(lead, list) and set(lead) <= set(catalogue), "explicit project permissions only"
    for permission in ("manage_members", "delete_work_packages", "import_work_packages", "select_project_modules",
                       "edit_project", "manage_types", "view_internal_comments", "add_internal_comments"):
        assert permission not in lead, permission
    for role in cfg["roles"].values():
        assert role["name"] not in oc.BUILTIN_ROLES
    # `all`, an unknown permission or a seeded role's name is refused
    for change in ({"permissions": "all"}, {"permissions": ["view_project", "administer_everything"]}, {"name": "Member"}):
        broken = copy.deepcopy(cfg)
        broken["roles"]["lead"].update(change)
        assert oc.problems(broken), change
    # public permissions (18.0.1 `public: true`; permissions-18.0.1.yaml records file and line): no check box, every
    # project role holds them after a save. They stay in structure.yaml as the statement of what each role can do;
    # the administration tool neither submits nor compares them.
    public = oc.public_permissions()
    assert public == {"view_project", "search_project", "view_news", "view_messages", "view_project_activity"}, public
    assert catalogue["view_project"]["line"] == "config/initializers/permissions.rb:120"
    in_file = {key: sorted(set(r["permissions"]) & public) for key, r in cfg["roles"].items()}
    assert in_file == {"lead": ["search_project", "view_project", "view_project_activity"], "worker": ["view_project"],
                       "reader": ["view_project"], "migration": ["view_project"]}, in_file
    # a dependency is validated on save, never added: every role carries its non-public dependencies
    broken = copy.deepcopy(cfg)
    broken["roles"]["reader"]["permissions"] = ["view_project", "view_members", "view_work_package_watchers"]
    assert any("view_work_package_watchers needs view_work_packages" in p for p in oc.problems(broken)), oc.problems(broken)
    # the members of DokuLab's projects get DokuLab roles only
    assert set(cfg["members"]) <= set(cfg["roles"])


# -- the client ----------------------------------------------------------------------------------------------------
def test_dropped_links():
    """The answer check: a list link is held as a set of ids; a sent null href is held when the answer's key is
    absent or null (18.0.1 answers a global query's project as {"href": null})."""
    null = {"_links": {"project": {"href": None}}}
    assert op.dropped_links(null, {"_links": {}}) == [] and op.dropped_links(null, null) == []
    assert op.dropped_links(null, {"_links": {"project": {"href": "/api/v3/projects/3"}}}) == ["project"]
    sent = {"_links": {"columns": [{"href": "/api/v3/queries/columns/id"}, {"href": "/api/v3/queries/columns/subject"}]}}
    assert op.dropped_links(sent, {"_links": {"columns": list(reversed(sent["_links"]["columns"]))}}) == []
    assert op.dropped_links(sent, {"_links": {"columns": sent["_links"]["columns"][:1]}}) == ["columns"]
    assert op.dropped_links({"_links": {"type": {"href": "/api/v3/types/1"}}}, {"_links": {"type": {"href": "/api/v3/types/1/"}}}) == []
    assert op.dropped_values({"subject": "a", "customField1": "TASK-001"}, {"subject": "a"}, ["subject", "customField1"]) == ["customField1"]


def test_client():
    fake = fake_openproject.Fake(token=TOKEN)
    for i in range(7):
        fake.labels[i + 1] = {"_type": "Label", "id": i + 1, "name": f"L{i}"}
    c = client(fake)
    assert [x["name"] for x in c.collection("labels", page_size=3)] == [f"L{i}" for i in range(7)]
    offsets = [re.search(r"offset=(\d+)", url).group(1) for m, url, _ in fake.log]
    assert offsets == ["1", "2", "3"], "offset is the page number"
    # 503 twice then success; the waits grow and are bounded
    waits = []
    fake.fail("GET", "/statuses$", 503, 2)
    c = op.Client(URL, token_env=op.ADMIN_TOKEN_ENV, transport=fake, token=TOKEN, sleep=waits.append)
    assert c.collection("statuses") == []
    assert waits == [1.0, 2.0]
    # 429 with Retry-After honoured up to the cap
    calls = []

    def limited(method, url, headers, body, timeout):
        calls.append(timeout)
        if len(calls) == 1:
            return 429, {"Retry-After": "999"}, b""
        return fake(method, url, headers, body, timeout)
    waits.clear()
    assert op.Client(URL, token_env=op.ADMIN_TOKEN_ENV, transport=limited, token=TOKEN, sleep=waits.append, timeout=7).collection("types") == []
    assert waits == [op.MAX_BACKOFF] and calls[0] == 7
    # persistent 5xx: refused after the bounded retries, one line, no body
    fake.fail("POST", "/labels$", 502, 99)
    try:
        client(fake).post("labels", {"name": opt.plain("secret description text")})
        raise AssertionError("must refuse")
    except op.Unreachable as error:
        line = str(error)
        assert line.startswith("POST /api/v3/labels: 502 urn:openproject-org:api:v3:errors:InternalError")
        assert "\n" not in line and "secret description" not in line and TOKEN not in line
    # a 4xx is not retried
    fake.faults.clear()
    before = len(fake.log)
    try:
        client(fake).get("projects/12345")
    except op.OpenProjectError as error:
        assert error.status == 404 and "NotFound" in str(error)
    assert len(fake.log) - before == 1
    # lockVersion conflict: retried, then refused when it keeps happening
    pid = fake.add_project("p", "P")
    wp = fake.route_work("POST", ["work_packages"], {}, {"subject": "x", "_project": pid,
                                                          "_links": {"type": {"href": f"/api/v3/types/{fake.add_type('T')}"}}},
                         None, {}, {})
    wid = json.loads(wp[2])["id"]
    fake.conflict_next(wid, 2)
    c.update(f"work_packages/{wid}", {"subject": "y"})
    assert fake.work_packages[wid]["subject"] == "y"
    fake.conflict_next(wid, 99)
    try:
        c.update(f"work_packages/{wid}", {"subject": "z"})
        raise AssertionError("must refuse after the lock retries")
    except op.OpenProjectError as error:
        assert error.status == 409 and "UpdateConflict" in str(error)
    # the API key comes from the environment only and is never shown
    assert TOKEN not in repr(c)
    test_redirects_and_urls(fake)
    assert_no_token(fake)


def test_redirects_and_urls(fake=None):
    """Redirects: refused for anything but GET; on GET the Authorization header goes only to the same scheme, host and
    port; never from https to http. URLs: https only (http only to 127.0.0.1). Tokens: one variable per identity."""
    import urllib.request

    fake = fake or fake_openproject.Fake(token=TOKEN)
    handler = op.SafeRedirects()

    def follow(method, target, code=302, url="https://a.example.invalid/x"):
        request = urllib.request.Request(url, headers={"Authorization": "Basic x"}, method=method)
        return handler.redirect_request(request, None, code, "Found", {}, target)

    def auth(request):
        return [v for k, v in [*request.headers.items(), *request.unredirected_hdrs.items()] if k.lower() == "authorization"]

    assert auth(follow("GET", "https://a.example.invalid/z")) == ["Basic x"], "same origin keeps it"
    assert auth(follow("GET", "/relative")) == ["Basic x"]
    assert auth(follow("GET", "https://b.example.invalid/y")) == [], "another host drops it"
    assert auth(follow("GET", "https://a.example.invalid:8443/y")) == [], "another port drops it"
    for method in ("POST", "PATCH", "DELETE"):
        for code in (301, 302, 303, 307, 308):
            try:
                follow(method, "https://a.example.invalid/elsewhere", code)
                raise AssertionError(f"{method} {code} must not be followed")
            except op.RedirectRefused as error:
                assert error.code == code and error.target == "a.example.invalid"
    try:
        follow("GET", "http://a.example.invalid/y")
        raise AssertionError("a downgrade to http is refused")
    except op.RedirectRefused:
        pass
    # the transport turns a refused redirect into one OpenProjectError line naming the status and the target host
    original = op._OPENER

    class Refusing:
        def open(self, request, timeout):
            raise op.RedirectRefused(307, "objects.example.invalid")
    op._OPENER = Refusing()
    try:
        op.urllib_transport("POST", "https://a.example.invalid/api/v3/work_packages", {}, b"{}", 5)
        raise AssertionError("must raise")
    except op.OpenProjectError as error:
        assert str(error) == "POST /api/v3/work_packages: 307 (redirect to objects.example.invalid refused)"
    finally:
        op._OPENER = original
    for url, ok in (("https://openproject.example.invalid", True), ("https://op.example.invalid:8443", True),
                    ("http://127.0.0.1:8080", True), ("http://openproject.example.invalid", False),
                    ("http://localhost:8080", False), ("https://x.invalid/path", False), ("ftp://x.invalid", False)):
        try:
            op.Client(url, token_env=op.ADMIN_TOKEN_ENV, transport=fake, token=TOKEN)
            assert ok, url
        except op.OpenProjectError:
            assert not ok, url
    try:
        op.Client(URL, token_env="OPENPROJECT_API_TOKEN", transport=fake, token=TOKEN)
        raise AssertionError("only the two named token variables")
    except op.OpenProjectError:
        pass
    env = dict(os.environ)
    try:
        for name in (op.ADMIN_TOKEN_ENV, op.MIGRATION_TOKEN_ENV):
            os.environ.pop(name, None)
        os.environ[op.MIGRATION_TOKEN_ENV] = TOKEN
        try:
            op.Client(URL, token_env=op.ADMIN_TOKEN_ENV, transport=fake)
            raise AssertionError("the migration token never stands in for the administrator's")
        except op.NoToken as error:
            assert str(error) == "OPENPROJECT_ADMIN_TOKEN is not set"
    finally:
        os.environ.clear()
        os.environ.update(env)
    # the structure tool refuses a non-administrator; the identity check names the variable to use
    fake.token_for("PLACEHOLDER-WORKER-TOKEN", "dokulab-worker")
    worker = op.Client(URL, token_env=op.ADMIN_TOKEN_ENV, transport=fake, token="PLACEHOLDER-WORKER-TOKEN")
    out = io.StringIO()
    assert ops.main(["plan"], client=worker, out=out) == 1
    assert "dokulab-worker: this tool runs with the administrator token (OPENPROJECT_ADMIN_TOKEN)" in out.getvalue()


# -- plan and apply ------------------------------------------------------------------------------------------------
def test_administration_gate():
    fake = fake_openproject.Fake(token=TOKEN)
    fake.seed_standard()
    code, out = run(fake, "plan")
    assert code == 1 and "status Backlog: BLOCKING missing" in re.sub(r"\s+", " ", out)
    code, out = run(fake, "apply")
    assert code == 1 and "refused" in out
    assert "checklist section B" in out
    assert not [m for m, *_ in fake.log if m != "GET"], "nothing written while the administration steps are missing"
    # a status with the wrong category is a difference too
    fake = seeded_fake()
    next(s for s in fake.statuses.values() if s["name"] == "Blocked")["category"] = "in_progress"
    code, out = run(fake, "plan")
    assert code == 1 and "category in_progress (wanted to_do)" in out
    # a custom field missing from a type's schema blocks once the projects exist
    fake = seeded_fake()
    assert run(fake, "apply")[0] == 0
    for field in fake.custom_fields.values():
        field["types"] = field["types"][1:]
    code, out = run(fake, "plan")
    assert code == 1 and "missing in the work package schema" in out


def test_apply_and_idempotence():
    fake = seeded_fake()
    code, out = run(fake, "plan")
    assert code == 0 and "project    dokulab-program: create" in out
    assert "doku-secrets-sdk: create (after project dokulab-program)" in out
    code, out = run(fake, "apply")
    assert code == 0, out
    cfg = config()
    projects = {p["identifier"]: p for p in fake.projects.values()}
    parent = projects["dokulab-program"]
    assert parent["name"] == "DokuLab Engineering — Program Management"
    for repo, spec in cfg["projects"]["repositories"].items():
        assert projects[spec["identifier"]]["_links"]["parent"]["href"] == f"/api/v3/projects/{parent['id']}"
    assert len(fake.projects) == 1 + len(cfg["projects"]["repositories"])
    assert len(fake.versions) == len(oc.milestone_records(ROOT))
    assert all(v["sharing"] == "descendants" and v["status"] == "open" for v in fake.versions.values())
    assert {v["name"] for v in fake.versions.values()} >= {"M023 " + next(m["title"] for m in oc.milestone_records(ROOT) if m["id"] == "M023")}
    assert len(fake.labels) == len(cfg["labels"]["workstreams"]) + 1
    assert {u["login"] for u in fake.users.values()} == {"admin", "dokulab-lead", "dokulab-worker", "dokulab-reader",
                                                         "dokulab-migration"}
    assert all(u["status"] == "invited" and not u["admin"] for u in fake.users.values() if u["login"] != "admin")
    admin = next(u for u in fake.users.values() if u["login"] == "admin")
    assert not any(op.href_id(m["_links"]["principal"]) == str(admin["id"]) for m in fake.memberships.values()), \
        "the administrator is a member of nothing"
    assert len(fake.memberships) == len(fake.projects) * len(config()["members"])
    global_queries = [q for q in fake.queries.values() if not q["_links"]["project"]["href"]]
    assert len(global_queries) == sum(1 for q in cfg["queries"] if q["scope"] == "global")
    assert len(fake.queries) == len(global_queries) + len(fake.projects)
    assert all(q["public"] for q in fake.queries.values())
    ready = next(q for q in fake.queries.values() if q["name"] == "Dependency-ready work")
    hrefs = [f["_links"]["filter"]["href"] for f in ready["filters"]]
    assert hrefs == ["/api/v3/queries/filters/status", "/api/v3/queries/filters/assignee"]
    ready_id = next(s["id"] for s in fake.statuses.values() if s["name"] == "Ready")
    assert ready["filters"][0]["_links"]["values"] == [{"href": f"/api/v3/statuses/{ready_id}"}]
    recent = next(q for q in fake.queries.values() if q["name"] == "Recently completed")
    assert recent["filters"][1]["values"] == ["14"]
    # Operator ids percent-encoded in their links, as the API's own are: 18.0.1 refuses a raw `>` (the fake too; the
    # first live apply stopped at this query, 2026-12-07).
    assert recent["filters"][1]["_links"]["operator"] == {"href": "/api/v3/queries/operators/%3Et-"}
    assert ready["filters"][0]["_links"]["operator"] == {"href": "/api/v3/queries/operators/%3D"}
    operators = {f["_links"]["operator"]["href"].rsplit("/", 1)[-1] for q in fake.queries.values() for f in q["filters"]}
    assert operators == {"%3D", "o", "%21%2A", "%2A", "%3Et-"}, operators
    task_field = next(cid for cid, f in fake.custom_fields.items() if f["name"] == "Task identifier")
    assert {"href": f"/api/v3/queries/columns/customField{task_field}"} in ready["_links"]["columns"]
    # A grouped query does not show the hierarchy: 18.0.1 refuses both together (the fake too; the second live apply
    # stopped at the first "Status by repository", 2026-12-07). An ungrouped one leaves the default alone.
    grouped = [q for q in fake.queries.values() if q["name"] == "Status by repository"]
    assert len(grouped) == len(fake.projects)
    assert all(q["_links"]["groupBy"] == {"href": "/api/v3/queries/group_bys/status"} and q["showHierarchies"] is False
               for q in grouped)
    assert ready["_links"]["groupBy"] == {"href": None} and ready["showHierarchies"] is True
    assert "manual     board dokulab-program" in out
    # second apply: nothing to do, nothing written
    writes = sum(1 for m, *_ in fake.log if m != "GET")
    code, out2 = run(fake, "apply")
    assert code == 0 and "applied: 0 created; nothing to do" in out2
    assert sum(1 for m, *_ in fake.log if m != "GET") == writes
    with tempfile.TemporaryDirectory() as tmp:
        code, out3 = run(fake, "plan", "--json", f"{tmp}/plan.json")
        assert code == 0 and out3.rstrip().endswith("plan: nothing to do"), out3[-300:]
        facts = json.loads(Path(f"{tmp}/plan.json").read_text())["facts"]
    assert facts["custom_fields"]["task_id"] == f"customField{task_field}"
    assert set(facts["projects"]) == set(oc.project_keys(cfg))
    assert "M000" in facts["versions"]
    # a board created by hand is reported present
    fake.grids[1] = {"_type": "Grid", "id": 1, "name": "Status board",
                     "_links": {"scope": {"href": "/projects/homelab-iac/boards"}}}
    assert "board      homelab-iac/Status board: present" in run(fake, "plan")[1]
    assert_documented(fake)
    assert_no_token(fake, out, out2, out3)
    assert fake.ignored == [], fake.ignored
    assert all({"href": f"/api/v3/queries/columns/{ops.VERSION_COLUMN}"} in q["_links"]["columns"] for q in fake.queries.values())
    # the column as the first branch had it: 18.0.1 stores `version` as `targetVersions`, the answer lacks the column
    # sent, and the first query created stops apply (review round 1, the blocker)
    fake = seeded_fake()
    saved = ops.COLUMNS
    ops.COLUMNS = tuple("version" if c == ops.VERSION_COLUMN else c for c in saved)
    try:
        code, out = run(fake, "apply")
    finally:
        ops.COLUMNS = saved
    assert code == 1 and len(fake.queries) == 1, out[-500:]
    assert {"href": "/api/v3/queries/columns/targetVersions"} in next(iter(fake.queries.values()))["_links"]["columns"]
    assert out.strip().splitlines()[-1].startswith("error: POST /api/v3/queries") and \
        f"sent, not in OpenProject's answer (the server ignored them): columns" in out, out[-500:]
    # a column the server does not know at all (the fake drops it; whether 18.0.1 drops or refuses is not read)
    fake = seeded_fake()
    fake.column_names.discard(ops.VERSION_COLUMN)
    code, out = run(fake, "apply")
    assert code == 1 and len(fake.queries) == 1 and "columns" in out.strip().splitlines()[-1], out[-500:]


def test_foreign_objects():
    # a project with our identifier but another name: reported, not adopted, nothing written
    fake = seeded_fake()
    fake.add_project("homelab-iac", "Someone's homelab")
    code, out = run(fake, "apply")
    assert code == 1 and "homelab-iac: BLOCKING foreign" in out
    assert not [m for m, *_ in fake.log if m != "GET"]
    # our name under another identifier
    fake = seeded_fake()
    fake.add_project("dokulab", "DokuLab Engineering — Program Management")
    code, out = run(fake, "plan")
    assert code == 1 and "the name 'DokuLab Engineering — Program Management' is taken by dokulab" in out
    # a public query of the same name by someone else
    fake = seeded_fake()
    assert run(fake, "apply")[0] == 0
    query = next(q for q in fake.queries.values() if q["name"] == "Review queue")
    query["_links"]["user"] = {"href": "/api/v3/users/77"}
    code, out = run(fake, "plan")
    assert code == 1 and "global/Review queue: BLOCKING foreign" in out
    # a version of that name defined elsewhere and shared into the parent
    fake = seeded_fake()
    assert run(fake, "apply")[0] == 0
    version = next(iter(fake.versions.values()))
    other = fake.add_project("other", "Other")
    version["_links"]["definingProject"] = {"href": f"/api/v3/projects/{other}"}
    version["sharing"] = "system"
    code, out = run(fake, "plan")
    assert code == 1 and "BLOCKING foreign: a version of that name is shared from another project" in out
    # a filter the instance does not know
    fake = seeded_fake()
    fake.filter_names.discard("label")
    code, out = run(fake, "plan")
    assert code == 1 and "filter     label: BLOCKING" in out


def test_retries_then_refusal():
    fake = seeded_fake()
    fake.fail("POST", "/projects$", 503, 1)
    code, out = run(fake, "apply")
    assert code == 0 and "uncertain  project dokulab-program" in out, "a 5xx on a POST: planned again, created once"
    assert len(fake.projects) == len(oc.project_keys(config()))
    # committed, then the answer lost (timeout) or replaced (502): the next plan finds it; nothing twice
    for status in (None, 502):
        fake = seeded_fake()
        fake.fail_after_commit("POST", "/projects$", status, 1)
        fake.fail_after_commit("POST", "/versions$", status, 1)
        fake.fail_after_commit("POST", "/queries$", status, 1)
        code, out = run(fake, "apply")
        assert code == 0 and fake.committed_then_failed == 3, out
        assert len(fake.projects) == len(oc.project_keys(config()))
        assert len({v["name"] for v in fake.versions.values()}) == len(fake.versions)
        assert len({(q["name"], str(q["_links"].get("project"))) for q in fake.queries.values()}) == len(fake.queries)
        assert run(fake, "apply")[1].strip().endswith("nothing to do")
    fake = seeded_fake()
    fake.fail("POST", "/projects$", 503, 99)
    code, out = run(fake, "apply")
    assert code == 1 and out.strip().splitlines()[-1].startswith("error: POST /api/v3/projects: 503")
    assert sum(1 for m, url, _ in fake.log if m == "POST" and url.endswith("/projects")) == 2, "a POST is never retried blindly"
    # a refusal of the queries form writes no query
    fake = seeded_fake()
    fake.filter_names.discard("updatedAt")
    code, out = run(fake, "apply")
    assert code == 1 and not fake.queries
    assert_no_token(fake, out)


def test_cli_without_environment():
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp")}
    answer = subprocess.run([sys.executable, str(ROOT / "scripts/openproject-structure.py"), "plan"], env=env,
                            capture_output=True, text=True, timeout=60)
    assert answer.returncode == 1 and "Traceback" not in answer.stderr + answer.stdout
    assert "OPENPROJECT_URL" in answer.stdout
    env[op.URL_ENV] = URL
    answer = subprocess.run([sys.executable, str(ROOT / "scripts/openproject-structure.py"), "plan"], env=env,
                            capture_output=True, text=True, timeout=60)
    assert answer.returncode == 1 and "OPENPROJECT_ADMIN_TOKEN is not set" in answer.stdout


def test_checklist():
    """The seed is gone; the checklist is generated, the guide holds the same text, every value comes from the file."""
    assert not (ROOT / "services/openproject/seed").exists()
    cfg = config()
    out = io.StringIO()
    assert ops.main(["checklist"], out=out) == 0
    text = out.getvalue()
    guide = (ROOT / "docs/guides/openproject-structure.md").read_text()
    block = re.search(r"<!-- checklist:start -->\n```text\n(.*?)```\n<!-- checklist:end -->", guide, re.S)
    assert block and block.group(1) == text, "the guide's checklist differs: run make openproject-structure-checklist"
    for spec in cfg["statuses"]:
        assert f'Name "{spec["name"]}"' in text
    for name in cfg["types"]["add"]:
        assert f'+ Type: Name "{name}"' in text
    catalogue = oc.permission_catalogue()
    public = oc.public_permissions()
    for role in cfg["roles"].values():
        boxes = [p for p in role["permissions"] if p not in public]
        assert f'Name "{role["name"]}"' in text and f"these {len(boxes)} permissions" in text
        for perm in boxes:
            assert f"     - {catalogue[perm]['label']} ({perm})" in text
        held = [p for p in role["permissions"] if p in public]
        assert f"   Public, no check box (every role holds them): {', '.join(held)}." in text
    assert f"({'view_project'})" not in text, "a public permission is never a box to check"
    assert cfg["custom_fields"]["task_id"]["regexp"] in text and "Maximum length 16" in text
    assert "Implementation → Review (tab User is assignee)" in text
    assert re.search(r"Unmark, rename or delete nothing", text)
    # counts in the guide are derived from the files, not literals that age
    assert not re.search(r"\b\d+ versions\b|M000 to M0", guide)
    header = (ROOT / "services/openproject/permissions-18.0.1.yaml").read_text().splitlines()[0]
    assert "reduce-permissions.py" in header
    # the plan names the checklist section for each missing object, and blocks a field of the wrong length
    fake = seeded_fake()
    assert run(fake, "apply")[0] == 0
    next(f for f in fake.custom_fields.values() if f["name"] == "Task identifier")["maxLength"] = 255
    code, out = run(fake, "plan")
    assert code == 1 and "maxLength 255 (wanted 16: checklist section D)" in out
    # step H enables the new types in every project of the file, and names both ways for the custom fields; a type
    # missing in a project is a manual line pointing to that step
    idents = [oc.project_spec(k, cfg)["identifier"] for k in oc.project_keys(cfg)]
    h1 = next(x for x in text.splitlines() if x.startswith("H1. "))
    assert all(i in h1 for i in idents) and all(f'"{t}"' in h1 for t in cfg["types"]["add"])
    h2 = next(x for x in text.splitlines() if x.startswith("H2. "))
    # 18.0.1 settles the old "(a)/(b)": a work package field has no "For all projects"; its form configuration offers it
    assert "nothing per project" in h2 and "form configuration" in h2
    assert "has no \"For all projects\" for a work package field" in text and "For all projects: checked" not in text
    # round 4 item 5: the checklist has the administrator's membership checked after apply (verify live)
    h3 = next(x for x in text.splitlines() if x.startswith("H3. "))
    assert "Members" in h3 and "administrator" in h3 and "verify live" in h3 and "remove that membership" in h3
    assert "checklist step H3 has it checked and removed by hand" in guide
    fake = seeded_fake()
    assert run(fake, "apply")[0] == 0
    pid = next(p["id"] for p in fake.projects.values() if p["identifier"] == "doku-plane-sdk")
    debt = next(t["id"] for t in fake.types.values() if t["name"] == "Technical Debt")
    fake.project_types[pid].discard(debt)
    code, out = run(fake, "plan")
    assert "project doku-plane-sdk: enable type Technical Debt (checklist step H1" in out, out


def role_clients(fake):
    clients = {}
    for role, login in (("lead", "dokulab-lead"), ("worker", "dokulab-worker"), ("reader", "dokulab-reader")):
        token = f"PLACEHOLDER-{role.upper()}-TOKEN-0123456789"
        fake.token_for(token, login)
        clients[role] = text_guard.GuardedClient(URL, token_env=openproject_checks.TOKEN_ENV[role], transport=fake,
                                                 token=token, sleep=lambda s: None)
    return clients


def checks(fake, out, data=None):
    """The permission table against the fake, API v3 and MCP clients refusing unchecked text."""
    clients = role_clients(fake)
    endpoints = {role: text_guard.guarded_beside(c) for role, c in clients.items()}
    if data is not None:
        return openproject_checks.run(clients, out, data, endpoints)
    return ops.main(["checks"], out=out, role_clients=clients, role_endpoints=endpoints)


def summary(data, failures=0) -> str:
    tools = openproject_checks.mcp_rows(data)
    return f"checks: {len(data['rows'])} row(s) ({len(data['rows']) - tools} API v3, {tools} MCP), {failures} unexpected"


def test_permission_table():
    """The lead role is held by a non-administrator; every row of the permission table runs under a non-administrator
    account and gets the expected status from a fake that enforces the role permissions and workflows as entered by
    the checklist; the guide holds the generated table."""
    guide = (ROOT / "docs/guides/openproject-structure.md").read_text()
    block = re.search(r"<!-- permission-table:start -->\n(.*?)<!-- permission-table:end -->", guide, re.S)
    assert block and block.group(1) == openproject_checks.table(), "the guide's permission table differs from the file"
    data = openproject_checks.load()
    rows = data["rows"]
    assert {r["role"] for r in rows} == set(openproject_checks.ROLES)
    lead = [r for r in rows if r["role"] == "lead"]
    assert any(r.get("method") == "DELETE" and r["expect"] == [403] for r in lead), "the lead may not delete"
    for why in ("edit", "assign", "comment", "relate", "set target version", "Backlog → Ready", "Review → Done",
                "add a member", "edit the project", "create an account"):
        assert any(r.get("why") == why for r in lead), why
    fake = seeded_fake()
    assert run(fake, "apply")[0] == 0
    assert not any(u["admin"] for u in fake.users.values() if u["login"] == "dokulab-lead")
    out = io.StringIO()
    code = checks(fake, out)
    text = out.getvalue()
    assert code == 0 and "FAIL" not in text and summary(data) in text, text
    # as observed on 18.0.1 (2026-12-07): the reader's comment answers 404; the worker's type change on its own work
    # package is refused per attribute (422, through the form there), and so is a status its workflow does not allow
    assert "ok   19 reader POST work_packages/{wp}/activities: 404 (expected 403 or 404)" in text, text
    assert "ok   25 worker PATCH work_packages/{assigned} (type (its own)): 422 (expected 403 or 422)" in text, text
    assert "ok   26 worker PATCH work_packages/{assigned} (Backlog → Ready (its own)): 422 (expected 422)" in text, text
    # the worker: no relation, no watcher of another, no edit of the lead's comment; its upload succeeds on any work
    # package it sees (add_work_package_attachments is project-wide); the fake refuses it the lead's attachment
    for line in ("ok   29 worker POST work_packages/{other}/relations (relate (not its own)): 403",
                 "ok   30 worker POST work_packages/{other}/watchers (add the lead as watcher): 403",
                 "ok   31 worker DELETE work_packages/{other}/watchers/{user_id:dokulab-lead} (remove the lead as watcher): 403",
                 "ok   32 worker PATCH activities/{comment} (edit the lead's comment): 403",
                 "ok   33 worker POST work_packages/{other}/attachments (attach a file (not its own)): 201",
                 "ok   34 worker DELETE attachments/{attachment} (delete the lead's attachment): 403"):
        assert line in text, (line, text)
    # through MCP: the same refusals, in the form the v18.0.1 source gives them (a result {"error": …}); the users
    # the worker and the reader list show no other account's login or e-mail
    for line in ("ok   46 lead   MCP current_user: ok (expected ok)",
                 "ok   59 worker MCP create_work_package (create): refused (tool error: MissingPermission",
                 "ok   60 worker MCP create_work_package (create in Done): refused (tool error: MissingPermission",
                 "ok   65 worker MCP update_work_package (Implementation → Done (its own)): refused (tool error",
                 "ok   66 worker MCP update_work_package (Implementation → Review (its own)): ok (expected ok)",
                 "ok   68 worker MCP update_work_package (Implementation → Review (not its own)): refused (tool error",
                 "ok   73 worker MCP create_work_package_comment (comment (not its own)): ok (expected ok)",
                 "ok   74 worker MCP create_work_package_comment (internal comment): refused (tool error",
                 "ok   76 worker MCP search_users: ok, 3 other account(s) without login or email (expected ok)",
                 "ok   80 reader MCP search_users: ok, 3 other account(s) without login or email (expected ok)",
                 "ok   89 lead   MCP update_work_package (Implementation → Cancelled): ok (expected ok)"):
        assert line in text, (line, text)
    assert fake.mcp_calls and all(set(args) <= set(mcp.TOOLS[tool][1]) for tool, args in fake.mcp_calls)
    assert {tool for tool, _ in fake.mcp_calls} == {r["tool"] for r in rows if "tool" in r}
    sandbox = next(p["id"] for p in fake.projects.values() if p["identifier"] == "dokulab-sandbox")
    assert sorted(w["subject"] for w in fake.work_packages.values() if op.href_id(w["_links"]["project"]) == str(sandbox)) == \
        ["permission check (MCP, assigned to the worker)", "permission check (MCP, not the worker's)"], "nothing else made"
    assert sorted(a["fileName"] for a in fake.attachments.values()) == ["permission-check-lead.txt",
                                                                       "permission-check-worker.txt"]
    lead_id = next(u["id"] for u in fake.users.values() if u["login"] == "dokulab-lead")
    assert any(lead_id in watchers for watchers in fake.watchers.values()), "the lead still watches"
    assert all(a["comment"]["raw"] != "edited by the worker" for a in fake.activities.values())
    assert_no_token(fake, text)
    # the expectations bite: a lead role that could delete, or a worker with edit rights, fails rows
    fake = seeded_fake()
    assert run(fake, "apply")[0] == 0
    lead_role = next(r["id"] for r in fake.roles.values() if r["name"] == "DokuLab Lead")
    worker_role = next(r["id"] for r in fake.roles.values() if r["name"] == "DokuLab Worker")
    fake.role_permissions[lead_role].add("delete_work_packages")
    fake.role_permissions[worker_role].add("edit_work_packages")
    out = io.StringIO()
    assert checks(fake, out) == 2
    text = out.getvalue()
    assert "FAIL 43 lead   DELETE" in text and "FAIL 27 worker PATCH work_packages/{wp} (priority)" in text, text
    assert "FAIL 25 worker PATCH work_packages/{assigned} (type (its own)): 200" in text, "the type row bites alone"
    assert "ok   26 worker PATCH work_packages/{assigned} (Backlog → Ready (its own)): 422" in text, "the workflow holds"
    for line in ("FAIL 61 worker MCP update_work_package (type (its own)): ok, changed /api/v3/work_packages/",
                 "FAIL 62 worker MCP update_work_package (priority (its own)): ok, changed",
                 "FAIL 67 worker MCP update_work_package (subject (not its own)): ok, changed",
                 "ok   65 worker MCP update_work_package (Implementation → Done (its own)): refused (tool error"):
        assert line in text, (line, text)
    # the worker role as it was entered live, with add_work_packages: it creates, and in Done too (18.0.1 applies no
    # workflow at creation, 2026-12-07); both creation rows fail, every other row holds
    fake = seeded_fake()
    assert run(fake, "apply")[0] == 0
    worker_role = next(r["id"] for r in fake.roles.values() if r["name"] == "DokuLab Worker")
    fake.role_permissions[worker_role].add("add_work_packages")
    out = io.StringIO()
    assert checks(fake, out) == 2
    fails = [line for line in out.getvalue().splitlines() if line.startswith("FAIL")]
    done = next(s["id"] for s in fake.statuses.values() if s["name"] == "Done")
    made = sorted(w["id"] for w in fake.work_packages.values() if w["subject"] == "worker check")
    in_done = [w["id"] for w in fake.work_packages.values() if op.href_id(w["_links"]["status"]) == str(done)
               and w["subject"] == "worker check"]
    assert len(made) == 2 and len(in_done) == 1, "created, one in Done"
    by_mcp = sorted(w["id"] for w in fake.work_packages.values() if w["subject"] == "worker check (MCP)")
    assert len(by_mcp) == 2, "the tool creates as the API does"
    # each FAIL names what the creation left, for the administrator to delete, through either interface
    assert fails == [f"FAIL 23 worker POST projects/{{project}}/work_packages (create): 201, created "
                     f"/api/v3/work_packages/{made[0]} (expected 403 or 422)",
                     f"FAIL 24 worker POST projects/{{project}}/work_packages (create in Done): 201, created "
                     f"/api/v3/work_packages/{made[1]} (expected 403 or 422)",
                     f"FAIL 59 worker MCP create_work_package (create): ok, created "
                     f"/api/v3/work_packages/{by_mcp[0]} (expected refused)",
                     f"FAIL 60 worker MCP create_work_package (create in Done): ok, created "
                     f"/api/v3/work_packages/{by_mcp[1]} (expected refused)"], fails
    # a 200 that dropped the link sent fails the row: the table as the first scratch run had it (`version`)
    fake = seeded_fake()
    assert run(fake, "apply")[0] == 0
    data = openproject_checks.load()
    row = next(r for r in data["rows"] if r.get("why") == "set target version")
    row["body"] = row["body"].replace('"targetVersions": [{"href": "{version}"}]', '"version": {"href": "{version}"}')
    out = io.StringIO()
    assert checks(fake, out, data) == 2
    assert "FAIL 13 lead   PATCH work_packages/{wp} (set target version): 200, ignored version (expected 200)" in out.getvalue(), out.getvalue()
    assert [name for *_, name in fake.ignored] == ["version"]
    # an administrator holding a role: the checks refuse it, the plan blocks it
    fake = seeded_fake()
    assert run(fake, "apply")[0] == 0
    clients = role_clients(fake)
    next(u for u in fake.users.values() if u["login"] == "dokulab-lead")["admin"] = True
    out = io.StringIO()
    assert ops.main(["checks"], out=out, role_clients=clients) == 1 and "non-administrator" in out.getvalue()
    code, text = run(fake, "plan")
    assert code == 1 and "dokulab-lead: BLOCKING is an administrator: a role holder never is" in text, text
    # round 3 item 9: every member of a project is read, not only the configured ones: an administrator added by hand
    # (the instance administrator here) and a group are blocking
    fake = seeded_fake()
    assert run(fake, "apply")[0] == 0
    code, text = run(fake, "plan")
    assert code == 0 and "BLOCKING" not in text, text
    project = next(p for p in fake.projects.values() if p["identifier"] == "doku-netbox-sdk")
    role = next(r["id"] for r in fake.roles.values() if r["name"] == "DokuLab Reader")
    admin = client(fake)
    for principal in ("users/1", "groups/77"):
        admin.post("memberships", {"_links": {"project": {"href": f"{op.API}/projects/{project['id']}"},
                                              "principal": {"href": f"{op.API}/{principal}"},
                                              "roles": [{"href": f"{op.API}/roles/{role}"}]}})
    fake.log.clear()
    code, text = run(fake, "plan")
    assert code == 1 and "doku-netbox-sdk/admin: BLOCKING is an administrator: no administrator holds a role" in text, text
    assert "doku-netbox-sdk/group 77: BLOCKING a group is a member" in text, text
    reads = [url for m, url, _ in fake.log if m == "GET" and re.search(r"/api/v3/users/\d+$", url)]
    assert reads and len(reads) == len(set(reads)), "each principal read once per plan"
    # the fake shows `admin` to an administrator caller only, as user_model.yml's condition says
    fake.token_for("PLACEHOLDER-READER-TOKEN-0123456789", "dokulab-reader")
    reader = op.Client(URL, token_env=op.ADMIN_TOKEN_ENV, transport=fake, token="PLACEHOLDER-READER-TOKEN-0123456789")
    assert "admin" not in reader.get("users/1") and admin.get("users/1")["admin"] is True


def test_mcp_checks():
    """The MCP rows count a refusal in each of its forms (HTTP status, JSON-RPC error, isError, and the result
    {"error": …} the v18.0.1 source gives), read an event stream like JSON, fail every answer they cannot classify,
    and never show the token."""
    data = openproject_checks.load()
    refused_only = [n for n, r in enumerate(data["rows"], 1) if "tool" in r and r["expect"] == ["refused"]]
    for setting, form in (({}, "tool error"), ({"mcp_refusal": "isError"}, "isError"),
                          ({"mcp_refusal": "jsonrpc"}, "JSON-RPC error -32600"), ({"mcp_refusal": "http"}, "HTTP 403"),
                          ({"mcp_stream": True}, "tool error"), ({"mcp_stream": True, "mcp_refusal": "jsonrpc"}, "JSON-RPC error")):
        fake = seeded_fake()
        assert run(fake, "apply")[0] == 0
        for key, value in setting.items():
            setattr(fake, key, value)
        out = io.StringIO()
        code = checks(fake, out)
        text = out.getvalue()
        assert code == 0 and summary(data) in text, (setting, text)
        lines = {int(x.split()[1]): x for x in text.splitlines() if x.startswith(("ok", "FAIL"))}
        assert all(f": refused ({form}" in lines[n] for n in refused_only), (setting, [lines[n] for n in refused_only])
        assert_no_token(fake, text)
    # a refusal in no known form fails every row that expected one; a row accepting either answer fails too
    fake = seeded_fake()
    assert run(fake, "apply")[0] == 0
    fake.mcp_garble = True
    out = io.StringIO()
    assert checks(fake, out) == 2
    fails = [x for x in out.getvalue().splitlines() if x.startswith("FAIL")]
    either = [n for n, r in enumerate(data["rows"], 1) if "tool" in r and set(r["expect"]) == {"ok", "refused"}]
    assert [int(x.split()[1]) for x in fails] == sorted(refused_only + either), fails
    assert all("unclassified (no structured result)" in x for x in fails), fails
    assert summary(data, len(fails)) in out.getvalue()
    # search_users showing every account's login and e-mail fails the worker's and the reader's rows, naming the keys
    # and never a value
    fake = seeded_fake()
    assert run(fake, "apply")[0] == 0
    fake.tool_search_users = lambda page=None, search_term=None: fake.page(
        [fake.user_full(u) for u in fake.users.values() if not u["admin"]])
    out = io.StringIO()
    assert checks(fake, out) == 2
    fails = [x for x in out.getvalue().splitlines() if x.startswith("FAIL")]
    assert fails == [f"FAIL {n} {role} MCP search_users: ok, email and login of another account shown (expected ok)"
                     for n, role in ((76, "worker"), (80, "reader"))], fails
    assert "@agents.invalid" not in out.getvalue()

    # the client's classification, answer by answer
    def answer(message, status=200, content_type="application/json"):
        return status, {"Content-Type": content_type}, json.dumps(message).encode()

    def result(value):
        return {"jsonrpc": "2.0", "id": "r", "result": value}

    cases = [
        (answer({}, 401), "unclassified", "HTTP 401: the token was not accepted"),
        (answer({}, 500), "unclassified", "HTTP 500"),
        (answer({}, 429), "unclassified", "HTTP 429"),
        (answer({}, 404), "refused", "HTTP 404"),
        ((200, {}, b"not json"), "unclassified", "the answer is not JSON"),
        (answer({"jsonrpc": "2.0", "id": "other", "result": {}}), "unclassified", "no JSON-RPC answer to this request"),
        (answer({"jsonrpc": "2.0", "id": "r", "error": {"message": "x"}}), "unclassified", "a JSON-RPC error without a code"),
        (answer(result({"isError": "yes"})), "unclassified", "no tool result"),
        (answer(result({"content": [], "isError": False})), "unclassified", "no structured result"),
        (answer(result({"structuredContent": {"error": 5}, "isError": False})), "unclassified", "an error that is not a message"),
        (answer(result({"structuredContent": {"error": "no\nway\u202e"}, "isError": False})), "refused", "tool error"),
        (answer(result({"content": [{"type": "text", "text": "{\"error\": \"no\"}"}], "isError": False})), "refused", "tool error"),
        (answer(result({"content": [{"type": "text", "text": "{\"id\": 3}"}], "isError": False})), "ok", "result"),
        (answer(result({"content": [], "isError": True})), "refused", "isError"),
        ((200, {"Content-Type": "text/event-stream"}, b"event: message\ndata: " + json.dumps(result({"structuredContent": {"id": 1}})).encode() + b"\n\n"),
         "ok", "result"),
        ((200, {}, b"{" + b" " * mcp.MAX_BYTES + b"}"), "unclassified", f"answer larger than {mcp.MAX_BYTES} bytes"),
    ]
    for (status, headers, body), kind, form in cases:
        outcome = mcp.classify(status, headers, body, "r")
        assert (outcome.kind, outcome.form) == (kind, form), (body[:80], outcome)
    assert mcp.classify(*answer(result({"structuredContent": {"error": "no\nway\u202e"}})), "r").message == "no?way?"
    # the token: only in the Authorization header, never in a repr, an output line or an error
    sent = []

    def transport(method, url, headers, body, timeout):
        sent.append((url, headers, body))
        raise TimeoutError("lost")

    api = op.Client(URL, token_env="OPENPROJECT_WORKER_TOKEN", transport=transport, token=TOKEN)
    client = mcp.beside(api)
    assert client.url == URL + "/mcp" and TOKEN not in repr(client)
    try:
        client.initialize()
        raise AssertionError("a lost answer is an error")
    except mcp.McpError as error:
        assert TOKEN not in str(error) and "TimeoutError" in str(error), str(error)
    url, headers, body = sent[0]
    assert headers["Authorization"] == f"Bearer {TOKEN}" and TOKEN not in url and TOKEN.encode() not in body
    assert json.loads(body)["method"] == "initialize" and "text/event-stream" in headers["Accept"]
    # a row naming an argument its tool does not take is refused offline, before anything runs
    bad = copy.deepcopy(data)
    row = next(r for r in bad["rows"] if r.get("tool") == "search_users")
    row["args"] = '{"login": "x"}'
    path = Path(tempfile.mkdtemp()) / "permission-checks.yaml"
    try:
        path.write_text(yaml.safe_dump(bad))
        try:
            openproject_checks.load(path)
            raise AssertionError("an unknown argument is refused")
        except ValueError as error:
            assert "search_users takes page, search_term only" in str(error), str(error)
    finally:
        path.unlink()
        path.parent.rmdir()


def test_text_check():
    """Round 5 decision C: the live check of gfm() against OpenProject's renderer. Offline the fake renders nothing, so
    this tests its requests (one work package in the scratch sandbox, one description per corpus entry, read back,
    nothing deleted), its refusal outside a scratch hierarchy and under an administrator token, and its verdict on
    canned HTML."""
    import openproject_text_check as tc
    entries = tc.load()
    fake = seeded_fake()
    assert run(fake, "apply", "--prefix", "scratch-")[0] == 0
    fake.log.clear()
    out = io.StringIO()
    code = ops.main(["text-check", "--prefix", "scratch-"], out=out, role_clients=role_clients(fake))
    text = out.getvalue()
    adversarial = sum(e["kind"] == "adversarial" for e in entries)
    assert code == 0 and f"text-check: {len(entries)} entr(ies), {adversarial} adversarial, 0 rendered" in text, text
    created = [wp for wp in fake.work_packages.values() if wp["subject"] == tc.SUBJECT]
    assert len(created) == 1, "one work package per run"
    project = next(p for p in fake.projects.values() if op.href_id(created[0]["_links"]["project"]) == str(p["id"]))
    assert project["identifier"] == "scratch-dokulab-sandbox", project["identifier"]
    assert created[0]["description"]["raw"] == opt.gfm(entries[-1]["source"]), "the last entry's gfm() stays"
    methods = [m for m, url, _ in fake.log if "/api/v3/" in url]
    assert "DELETE" not in methods and methods.count("POST") == 1 and methods.count("PATCH") == len(entries), methods
    assert all(re.search(r"/api/v3/(users/me|projects/scratch-|types|projects/\d+/work_packages|work_packages/\d+)", url)
               for _, url, _ in fake.log), "only the scratch project and the work package it created"
    assert_documented(fake)
    assert all("notify=false" in url for m, url, _ in fake.log if m in ("POST", "PATCH")), "written with notify=false"
    assert text.count("\ninfo benign-") == sum(e["kind"] == "benign" for e in entries) and "description" not in text
    assert_no_token(fake, text)
    # refused: outside a scratch hierarchy, and under an administrator token; nothing written
    fake.log.clear()
    out = io.StringIO()
    assert ops.main(["text-check"], out=out, role_clients=role_clients(fake)) == 1
    assert "runs only in a scratch hierarchy" in out.getvalue() and not fake.log, out.getvalue()
    clients = role_clients(fake)
    next(u for u in fake.users.values() if u["login"] == "dokulab-lead")["admin"] = True
    out = io.StringIO()
    assert ops.main(["text-check", "--prefix", "scratch-"], out=out, role_clients=clients) == 1
    assert "non-administrator" in out.getvalue(), out.getvalue()
    assert not [m for m, _, _ in fake.log if m != "GET"], "nothing written under an administrator"
    # the verdict on canned HTML: plain Markdown passes; a work package link, a mention, a macro, a spelled tag, an
    # event handler or a link gfm() did not keep fails
    source = "see #12 and https://x.example/a [doc](docs/a.md)"
    good = ('<p>see #12 and <a href="https://x.example/a" rel="noopener noreferrer" target="_top">https://x.example/a</a> '
            '<a href="docs/a.md">doc</a></p><pre><code>x</code></pre><ul><li><em>a</em></li></ul><table><thead><tr>'
            '<th>a</th></tr></thead></table><h2>t</h2><blockquote><p>q<br></p></blockquote>')
    assert tc.verdict(source, good) == [], tc.verdict(source, good)
    bad = {
        '<p>see <a class="issue work_package preview-trigger" href="/work_packages/12">#12</a></p>': "with class",
        '<p><a href="/work_packages/12">#12</a></p>': "not a target gfm() kept",
        '<p><mention class="mention" data-id="4" data-type="user">@x</mention></p>': "element <mention>",
        '<p><macro class="toc"></macro></p>': "element <macro>",
        '<p><opce-macro-wp-quickinfo data-id="12"></opce-macro-wp-quickinfo></p>': "element <opce-macro-wp-quickinfo>",
        '<p><b>x</b></p>': "element <b>",
        '<p><img src="https://x.example/a"></p>': "element <img>",
        '<p><a href="https://x.example/a" onclick="x()">a</a></p>': "with onclick",
        '<p><a href="https://x.example/a*#12">a</a></p>': "not a target gfm() kept",
        '<p><input type="text"></p>': "other than a task list checkbox",
    }
    for rendered, why in bad.items():
        problems = tc.verdict(source, rendered)
        assert any(why in problem for problem in problems), (rendered, problems)
    # a failing render is reported by id, never with the body; the exit code is 2
    lines = []

    class Canned(op.Client):
        def __init__(self):
            pass

        def get(self, path, params=None):
            lines.append(("GET", path))
            if path == "users/me":
                return {"login": "dokulab-lead", "admin": False}
            if path.startswith("projects/"):
                return {"id": 7}
            return {"description": {"html": '<p><a class="issue work_package" href="/work_packages/12">#12</a></p>'}}

        def collection(self, path, filters=None, page_size=None):
            return [{"id": 1, "name": "Task"}]

        def post(self, path, payload, params=None):
            lines.append(("POST", path))
            return {"id": 99}

        def update(self, path, change, params=None):
            lines.append(("PATCH", path))
            return {}

    out = io.StringIO()
    one = [e for e in entries if e["id"] == "r5-1"]
    assert tc.run(Canned(), config_scratch(), "scratch-", out, one) == 2
    assert "FAIL r5-1: <a> with class" in out.getvalue() and "macro" not in out.getvalue(), out.getvalue()
    assert ("POST", "projects/7/work_packages") in lines and ("PATCH", "work_packages/99") in lines


def config_scratch():
    return oc.with_prefix(config(), "scratch-")


def test_wiring():
    makefile = (ROOT / "Makefile").read_text()
    for target in ("openproject-structure-check", "openproject-structure-plan", "openproject-structure-apply",
                   "openproject-structure-checklist"):
        assert re.search(rf"^{target}:", makefile, re.M), target
    assert 'test "$(OPENPROJECT_STRUCTURE_APPROVED)" = yes' in makefile
    assert re.search(r"^openproject-text-check:", makefile, re.M) and 'test "$(OPENPROJECT_TEXT_CHECK_APPROVED)" = yes' in makefile
    answer = subprocess.run(["make", "--no-print-directory", "openproject-text-check", "DOKU_SECRETS=/bin/false",
                             "OPENPROJECT_TEXT_CHECK_APPROVED=yes"], cwd=ROOT,
                            capture_output=True, text=True, timeout=60, env={"PATH": "/usr/bin:/bin"})
    assert answer.returncode != 0 and "OPENPROJECT_PREFIX=scratch-" in answer.stderr, "a scratch prefix is required"
    assert "tests/openproject-structure.py" in (ROOT / ".forgejo/workflows/validate.yml").read_text()
    assert "openproject-structure" in (ROOT / "harness.yaml").read_text()
    assert "openproject-structure" in (ROOT / "AGENTS.md").read_text()
    answer = subprocess.run(["make", "--no-print-directory", "openproject-structure-apply", "DOKU_SECRETS=/bin/false"], cwd=ROOT,
                            capture_output=True, text=True, timeout=60, env={"PATH": "/usr/bin:/bin"})
    assert answer.returncode != 0 and "OPENPROJECT_STRUCTURE_APPROVED=yes" in answer.stderr
    for name in ("openproject_api.py", "openproject-structure.py", "openproject_config.py", "openproject_checklist.py",
                 "openproject_text_check.py", "openproject_mcp.py"):
        source = (ROOT / "scripts" / name).read_text()
        assert "eval(" not in source and "exec(" not in source and "subprocess" not in source
        assert "print(" not in source or "secret" not in source


def main():
    tests = (test_structure_file, test_status_mapping, test_worker_role_limits, test_dropped_links, test_client, test_redirects_and_urls,
             test_administration_gate,
             test_apply_and_idempotence, test_foreign_objects, test_retries_then_refusal, test_cli_without_environment,
             test_checklist, test_permission_table, test_mcp_checks, test_text_check, test_wiring)
    for test in tests:
        if len(sys.argv) < 2 or test.__name__ in sys.argv[1:]:
            FAKES.clear()
            test()
            if test.__name__ not in EXPECTS_DROPS:
                dropped = [x for f in FAKES for x in f.ignored]
                assert not dropped, f"{test.__name__}: OpenProject would have ignored {dropped[:3]}"
    print("PASS: openproject-structure (structure file against the registry and every task record; status, priority and "
          "role mapping; the API client: pagination, bounded retries, lock conflicts, one-line errors, no token; plan "
          "and apply against the fake: administration gate, creation, idempotence, foreign objects, 5xx refused, "
          "documented paths only; the administration checklist equal to the guide; Make and CI wiring)")


if __name__ == "__main__":
    main()
