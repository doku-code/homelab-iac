#!/usr/bin/env python3
"""Offline: the lead's OpenProject helper (scripts/openproject_lead.py) against an in-memory transport.

Each subcommand (new, note, status, state, desc, setdesc, last, operator); the refusal of a status outside the
DokuLab workflow at creation and at a change; the refused transition printed as one line with the allowed statuses;
comments read over several pages; `last` without comments prints nothing and exits 0; the token in no output.
No network, no listener, no credential: runs with PATH=/usr/bin:/bin.
"""
import io
import json
import sys
import tempfile
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import openproject_api as op  # noqa: E402
import openproject_config as oc  # noqa: E402
import openproject_lead as lead  # noqa: E402

FAKE = "not-a-real-credential"
CONFIG = oc.load()
NAMES = [s["name"] for s in CONFIG["statuses"]]
failures = []


def check(condition, label):
    if not condition:
        failures.append(label)
        print(f"FAIL {label}")


def href(kind, ident, name=None):
    return {"href": f"/api/v3/{kind}/{ident}", "title": name}


class Fake:
    """Just enough of the API: collections, one work package form, activities in the pages the client asks for."""
    def __init__(self):
        self.calls = []
        self.fail = {}   # (method, path) -> status to answer with a body that must never be printed
        self.statuses = [{"id": i + 1, "name": n} for i, n in enumerate(NAMES)] + [{"id": 99, "name": "New"}]
        self.wp = {"id": 7, "subject": "seven \x1b[31mred", "lockVersion": 3, "updatedAt": "2026-12-14T10:00:00Z",
                   "description": {"raw": "d" * 40},
                   "_links": {"status": href("statuses", 2, "Ready"), "project": href("projects", 1, "hygtools"),
                              "assignee": href("users", 9, "Operator")}}
        self.allowed = ["Implementation", "Blocked"]
        self.activities = [{"id": i, "createdAt": f"2026-12-14T10:0{i}:00Z", "comment": {"raw": f"comment {i}"},
                            "_links": {"user": href("users", 5)}} for i in range(1, 231)]
        self.activities.insert(2, {"id": 50, "comment": {"raw": ""}, "_links": {"user": href("users", 5)}})

    def collection(self, items, query):
        page, size = int(query.get("offset", ["1"])[0]), int(query.get("pageSize", ["100"])[0])
        part = items[(page - 1) * size:page * size]
        return {"total": len(items), "_embedded": {"elements": part}}

    def transport(self, method, url, headers, body, timeout):
        assert FAKE not in url
        parts = urllib.parse.urlsplit(url)
        query = urllib.parse.parse_qs(parts.query)
        path = parts.path.removeprefix("/api/v3/")
        data = json.loads(body) if body else None
        self.calls.append((method, path, query, data))
        if (method, path) in self.fail:
            return self.fail[(method, path)], {}, b'{"message": "BODY-TEXT"}'

        def answer(obj, status=200):
            return status, {}, json.dumps(obj).encode()
        if path == "statuses":
            return answer(self.collection(self.statuses, query))
        if path in ("types", "priorities", "labels", "projects"):
            items = {"types": [{"id": 1, "name": "Task"}], "priorities": [{"id": 3, "name": "High"}],
                     "labels": [{"id": 4, "name": "ops"}], "projects": [{"id": 1, "identifier": "hygtools"}]}[path]
            return answer(self.collection(items, query))
        if path == "work_packages" and method == "GET":
            if "~" in (query.get("filters") or [""])[0]:
                return answer(self.collection([], query))
            return answer(self.collection([self.wp], query))
        if path == "work_packages" and method == "POST":
            self.created = data
            link = data["_links"]["status"]["href"]
            title = next(s["name"] for s in self.statuses if f"/{s['id']}" == "/" + link.rsplit("/", 1)[1])
            return answer({"id": 8, "subject": data["subject"], "_links": {"status": href("statuses", 1, title)}}, 201)
        if path == "work_packages/8/relations":
            return answer({"id": 1}, 201)
        if path == "work_packages/7" and method == "GET":
            return answer(self.wp)
        if path == "work_packages/7" and method == "PATCH":
            if "description" in data:
                self.wp["description"] = data["description"]
            else:
                sid = int(data["_links"]["status"]["href"].rsplit("/", 1)[1])
                self.wp["_links"]["status"] = href("statuses", sid, next(s["name"] for s in self.statuses if s["id"] == sid))
            return answer(self.wp)
        if path == "work_packages/7/form":
            sid = int(data["_links"]["status"]["href"].rsplit("/", 1)[1])
            name = next(s["name"] for s in self.statuses if s["id"] == sid)
            embedded = {"payload": data, "validationErrors": {}, "schema": {"status": {"_embedded": {"allowedValues": [
                {"name": n} for n in self.allowed]}}}}
            if name not in self.allowed:
                embedded["validationErrors"] = {"status": {"errorIdentifier": "urn:x:inclusion", "message": "BODY-TEXT"}}
            return answer({"_embedded": embedded})
        if path == "work_packages/7/activities" and method == "GET":
            return answer(self.collection(self.activities, query))
        if path == "work_packages/7/activities" and method == "POST":
            self.comment = data
            return answer({"id": 61}, 201)
        if path == "work_packages/9/activities":
            return answer(self.collection([], query))
        return 404, {}, b'{"message": "BODY-TEXT"}'


def run(fake, *argv):
    client = op.Client("https://op.example", token_env="OPENPROJECT_LEAD_TOKEN", token=FAKE, transport=fake.transport,
                       sleep=lambda s: None)
    out, err = io.StringIO(), io.StringIO()
    real = sys.stderr
    sys.stderr = err
    try:
        code = lead.main(list(argv), client=client, out=out, config=CONFIG)
    finally:
        sys.stderr = real
    check(FAKE not in out.getvalue() + err.getvalue(), f"no token in output of {argv[0]}")
    check("BODY-TEXT" not in out.getvalue() + err.getvalue(), f"no response body in output of {argv[0]}")
    check("\x1b" not in out.getvalue() + err.getvalue(), f"no control character in output of {argv[0]}")
    return code, out.getvalue(), err.getvalue()


with tempfile.TemporaryDirectory() as tmp:
    text = Path(tmp) / "text.md"
    text.write_text("  hello body  \n")

    # new: refused outside the workflow, before any request is written; accepted inside, with its options
    f = Fake()
    code, out, err = run(f, "new", "hygtools", "New", "High", "subject", str(text))
    check(code == 1 and err.count("\n") == 1 and "outside the DokuLab workflow" in err and "Backlog" in err, "new: seeded status refused")
    check(not any(c[0] == "POST" for c in f.calls), "new: nothing written for a refused status")
    code, _, err = run(f, "new", "hygtools", "In progress", "High", "subject", str(text))
    check(code == 1 and "outside the DokuLab workflow" in err, "new: In progress refused")
    code, out, err = run(f, "new", "hygtools", "Ready", "High", "a subject", str(text), "--parent", "3", "--blocked-by", "4", "5",
                         "--assignee", "12", "--label", "ops")
    check(code == 0 and out.startswith("created #8 [Ready]"), f"new: created {out!r}")
    links = f.created["_links"]
    check(f.created["description"]["raw"] == "hello body" and links["parent"]["href"].endswith("/work_packages/3")
          and links["assignee"]["href"].endswith("/users/12") and len(links["labels"]) == 1, "new: payload")
    check("  blocked by #4" in out and "  blocked by #5" in out, "new: relations")
    post = [c for c in f.calls if c[0] == "POST" and c[1] == "work_packages"][0]
    check(post[2].get("notify") == ["false"], "new: no notification by default")
    run(f, "new", "hygtools", "Ready", "High", "another", str(text), "--notify")
    post = [c for c in f.calls if c[0] == "POST" and c[1] == "work_packages"][-1]
    check("notify" not in post[2], "new --notify")
    code, _, err = run(f, "new", "nosuch", "Ready", "High", "x", str(text))
    check(code == 1 and "projects 'nosuch': 0 found" in err, "new: unknown project is one line")
    code, _, err = run(f, "new", "hygtools", "Ready", "High", "x", str(Path(tmp) / "missing"))
    check(code == 1 and err.count("\n") == 1 and "cannot be read" in err, "new: unreadable description file")

    # note
    f = Fake()
    code, out, _ = run(f, "note", "7", str(text))
    check(code == 0 and out == "#7: comment 61\n" and f.comment == {"comment": {"raw": "hello body"}}, "note")
    check([c for c in f.calls if c[0] == "POST"][0][2].get("notify") == ["false"], "note: silent by default")
    run(f, "note", "7", str(text), "--notify")
    check("notify" not in [c for c in f.calls if c[0] == "POST"][1][2], "note --notify")

    # status: the form first, then the change; a refused transition and an undeclared status are one line
    f = Fake()
    code, out, _ = run(f, "status", "7", "Implementation")
    check(code == 0 and out == "#7: Ready -> Implementation\n", "status: changed")
    methods = [(c[0], c[1]) for c in f.calls if c[1].startswith("work_packages/7")]
    check(methods.index(("POST", "work_packages/7/form")) < methods.index(("PATCH", "work_packages/7")), "status: form before change")
    f = Fake()
    code, out, err = run(f, "status", "7", "Done")
    check(code == 1 and err == "openproject_lead: #7: Ready -> Done is refused; allowed from Ready: Implementation, Blocked\n",
          f"status: refused transition message ({err!r})")
    check(not any(c[0] == "PATCH" for c in f.calls), "status: nothing patched after a refusal")
    f = Fake()
    code, _, err = run(f, "status", "7", "New")
    check(code == 1 and "outside the DokuLab workflow" in err and not any(c[1] == "work_packages/7/form" for c in f.calls),
          "status: undeclared status refused before the form")

    # state: the last n comments out of several pages, the empty comment skipped
    f = Fake()
    code, out, _ = run(f, "state", "7")
    lines = out.splitlines()
    check(code == 0 and lines[0] == "#7 [Ready] hygtools | assignee Operator | seven ?[31mred", f"state header {lines[:1]}")
    check([l.split()[1] for l in lines[1:]] == ["228", "229", "230"] and "user 5" in lines[1]
          and "'comment 230'" in lines[3], "state: last three")
    check(sum(1 for c in f.calls if c[1] == "work_packages/7/activities") == 3, "state: three pages of comments read (231 > 2 x 100)")
    code, out, _ = run(f, "state", "7", "1")
    check(len(out.splitlines()) == 2 and "comment 230" in out, "state n=1")

    # desc / setdesc
    code, out, _ = run(f, "desc", "7", "10")
    check(code == 0 and out == "seven ?[31mred\n" + "d" * 10 + "\n", "desc")
    code, out, _ = run(f, "setdesc", "7", str(text))
    check(code == 0 and out == "#7: description replaced\n" and f.wp["description"]["raw"] == "hello body", "setdesc")

    # last
    code, out, _ = run(f, "last", "7")
    check(code == 0 and out == "comment 230\n", "last")
    code, out, err = run(f, "last", "9")
    check(code == 0 and out == "" and err == "", "last without comments: nothing, exit 0")

    # operator: the operator ids of structure.yaml, open statuses only
    f = Fake()
    code, out, _ = run(f, "operator")
    call = [c for c in f.calls if c[1] == "work_packages"][0]
    check(code == 0 and out == "#7 [Ready] seven ?[31mred | updated 2026-12-14 | 40 chars\n", f"operator {out!r}")
    check('"values":["9"]' in call[2]["filters"][0] and '"operator":"o"' in call[2]["filters"][0], "operator: filter")

    # a write that fails: 422 on setdesc, 500 on new; non-zero, one line, no body, no token
    f = Fake()
    f.fail[("PATCH", "work_packages/7")] = 422
    code, out, err = run(f, "setdesc", "7", str(text))
    check(code == 1 and out == "" and err.count("\n") == 1 and "422" in err, f"setdesc 422 {err!r}")
    f = Fake()
    f.fail[("POST", "work_packages")] = 500
    code, out, err = run(f, "new", "hygtools", "Ready", "High", "a subject", str(text))
    check(code == 1 and "created" not in out and err.count("\n") == 1 and "500" in err, f"new 500 {err!r}")

    # a work package argument that is not a number never reaches a URL
    for argv in (["state", "7/../8"], ["new", "hygtools", "Ready", "High", "x", str(text), "--assignee", "1/../2"]):
        f = Fake()
        try:
            run(f, *argv)
            check(False, f"non-numeric argument accepted: {argv[0]}")
        except SystemExit as exit_:
            check(exit_.code == 2 and not f.calls, f"non-numeric argument refused: {argv[0]}")

    # errors are one line, without body or token
    f = Fake()
    code, out, err = run(f, "state", "404")
    check(code == 1 and err.count("\n") == 1 and err.startswith("openproject_lead: GET /api/v3/work_packages/404: 404"), f"error line {err!r}")

# a missing token is one line too
__import__("os").environ.pop("OPENPROJECT_LEAD_TOKEN", None)
__import__("os").environ["OPENPROJECT_URL"] = "https://op.example"
err = io.StringIO()
sys.stderr, saved = err, sys.stderr
try:
    code = lead.main(["operator"], out=io.StringIO(), config=CONFIG)
finally:
    sys.stderr = saved
check(code == 1 and err.getvalue() == "openproject_lead: OPENPROJECT_LEAD_TOKEN is not set\n", "missing token")

# wiring
validate = (ROOT / ".forgejo/workflows/validate.yml").read_text()
check("tests/openproject-lead.py" in validate, "validate.yml runs the test")
check(" openproject-lead " in (ROOT / "harness.yaml").read_text() and " openproject-lead " in (ROOT / "AGENTS.md").read_text(),
      "offline-tests lists it")

if failures:
    print(f"{len(failures)} failure(s)")
    sys.exit(1)
print("openproject-lead: ok")
