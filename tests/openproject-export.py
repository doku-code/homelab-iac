#!/usr/bin/env python3
"""Offline: the durable export of the OpenProject work packages (TASK-097, scripts/openproject-export.py).

Against the fake API (tests/fixtures/openproject/fake_openproject.py) with the structure applied, as in
tests/openproject-structure.py: every work package of the hierarchy whatever its status, versions, custom fields,
relations, comments with author and time, attachments with their digests; instance text sanitized in the JSON and
escaped in the Markdown; only GETs, only documented paths, the token in no output; a run that cannot show a
collection whole writes nothing (no total, a total that moves); an administrator, another account, a hierarchy the
account cannot see refused; OpenProject not answering is exit 3; Make and CI wiring.
No network, no listener, no credential: runs with PATH=/usr/bin:/bin.
"""
import copy
import datetime
import importlib.util
import io
import json
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


st = load("openproject_structure_tests", ROOT / "tests/openproject-structure.py")   # the fake, its world, the clients
ex = load("openproject_export", ROOT / "scripts/openproject-export.py")
fake_openproject, text_guard, href = st.fake_openproject, st.text_guard, st.fake_openproject._href
NOW = datetime.datetime(2026, 12, 8, 6, 0, 0, tzinfo=datetime.timezone.utc)
HOSTILE = "\x1b[31mred\x1b[0m ‮evil <b>#12</b> [x](javascript:alert(1)) {{macro}} @lead"


def world(prefix=None):
    """The structure applied, five work packages (one closed, one hostile), a relation, two comments, an attachment."""
    fake, add, blocks = st.ready_world(prefix)
    clients = st.role_clients(fake)
    uid = {u["login"]: u["id"] for u in fake.users.values()}
    wp = dict(first=add("first", prio="High", task="TASK-201"), done=add("finished", state="Done", task="TASK-202"),
              hostile=add(HOSTILE, task="TASK-203"), backlog=add("later", state="Backlog", task="TASK-204"))
    fake.work_packages[wp["hostile"]]["description"] = {"format": "markdown", "raw": f"line one\r\n{HOSTILE}\n\n<script>x</script>"}
    blocks(wp["done"], wp["first"])
    for text, who in (("a comment by the lead", "dokulab-lead"), (HOSTILE + "\nsecond line", "dokulab-worker")):
        aid = fake.new_id()
        fake.activities[aid] = {"_type": "Activity::Comment", "id": aid, "_wp": wp["first"],
                                "comment": {"format": "markdown", "raw": text}, "createdAt": "2026-12-08T05:00:00Z",
                                "updatedAt": "2026-12-08T05:00:00Z", "_links": {"self": href("activities", aid),
                                                                                "user": href("users", uid[who])}}
    aid = fake.new_id()
    fake.activities[aid] = {"_type": "Activity", "id": aid, "_wp": wp["first"], "comment": {"raw": ""},
                            "_links": {"self": href("activities", aid), "user": href("users", uid["dokulab-lead"])}}
    att = fake.new_id()
    fake.attachments[att] = {"_type": "Attachment", "id": att, "_wp": wp["done"], "fileName": "log <1>.txt", "fileSize": 3,
                             "_content": b"abc", "digest": {"algorithm": "md5", "hash": "900150983cd24fb0d6963f7d28e17f72"},
                             "_links": {"self": href("attachments", att), "author": href("users", uid["dokulab-lead"])}}
    return fake, clients, wp


def export(client, tmp, *argv, now=None):
    ex.LOCAL = Path(st.scratch.install())   # the test's .local/: --out must lie under it
    out = io.StringIO()
    code = ex.main(["--out", str(tmp), *argv], client=client, out=out, now=now or NOW)
    return code, out.getvalue()


def written(tmp):
    return sorted(p.name for p in Path(tmp).iterdir()) if Path(tmp).exists() else []


def test_export():
    fake, clients, wp = world()
    fake.log.clear()
    tmp = Path(st.scratch.install()) / "export"
    code, out = export(clients["lead"], tmp)
    assert code == 0, out
    assert written(tmp) == ["openproject-export-20261208T060000Z.json", "openproject-export-20261208T060000Z.md"], written(tmp)
    data = json.loads((tmp / "openproject-export-20261208T060000Z.json").read_text())
    assert tmp.stat().st_mode & 0o777 == 0o700 and {p.stat().st_mode & 0o777 for p in tmp.iterdir()} == {0o600}
    assert data["format"] == "homelab-iac-openproject-export/1" and data["complete"] is True
    assert data["account"] == {"role": "lead", "login": "dokulab-lead"}
    config = st.config()
    assert [p["identifier"] for p in data["projects"]] == ex.hierarchy(config), "every project of the hierarchy, in order"
    by_id = {w["id"]: w for w in data["work_packages"]}
    assert set(wp.values()) <= set(by_id), "every work package, the closed one included"
    first, done, hostile = by_id[wp["first"]], by_id[wp["done"]], by_id[wp["hostile"]]
    assert done["status"]["title"] == "Done" and first["priority"]["title"] == "High"
    assert first["custom_fields"]["Task identifier"] == "TASK-201", first["custom_fields"]
    assert first["targetVersions"] and first["targetVersions"][0]["title"], "the version's name, read from the versions"
    assert first["relations"] == done["relations"] == [
        {"id": first["relations"][0]["id"], "type": "blocks", "from": wp["done"], "to": wp["first"]}]
    assert [c["author"]["title"] for c in first["comments"]] == ["DokuLab Lead", "DokuLab Worker"], first["comments"]
    assert first["comments"][0]["createdAt"] == "2026-12-08T05:00:00Z" and first["activities"] == 3, \
        "comments only; the change without a comment is counted, not listed"
    assert done["attachments"] == [{"id": done["attachments"][0]["id"], "fileName": "log <1>.txt", "fileSize": 3,
                                    "digest": {"algorithm": "md5", "hash": "900150983cd24fb0d6963f7d28e17f72"},
                                    "author": done["attachments"][0]["author"], "createdAt": None}]
    # The instance's text is data: no control or format character survives, the lines are kept.
    dumped = json.dumps(data, ensure_ascii=False)
    for bad in ("\x1b", "‮", "\r"):
        assert bad not in dumped, repr(bad)
    assert hostile["subject"].startswith("[31mred [0m evil") and "<b>#12</b>" in hostile["subject"], "kept as text, whole"
    assert hostile["description"].split("\n")[0] == "line one" and "<script>x</script>" in hostile["description"]
    assert first["comments"][1]["text"].endswith("\nsecond line")
    # The Markdown file renders nothing of it: one-line values escaped, multi-line text in indented blocks.
    page = (tmp / "openproject-export-20261208T060000Z.md").read_text()
    assert "\\<b\\>" in page and "\\[x\\]\\(javascript" in page and "\\{\\{macro\\}\\}" in page
    assert "\n    <script>x</script>\n" in page and "\n      second line\n" in page, "indented: text, not HTML"
    rendered = [row for row in page.splitlines() if not row.startswith("    ")]   # outside the indented blocks
    for raw in ("<script>", "<b>", "](javascript", "{{macro}}", " @lead"):
        assert not [row for row in rendered if raw in row], raw
    # Read-only, documented paths, the token nowhere; the request line counts every request.
    assert all(method == "GET" for method, _, _ in fake.log), [m for m, _, _ in fake.log if m != "GET"]
    st.assert_documented(fake)
    st.assert_no_token(fake, out, page, dumped)
    last = out.strip().splitlines()[-1]
    assert last.startswith(f"openproject-export: {len(by_id)} work package(s) in {len(data['projects'])} project(s)"), last
    assert f"; {len(fake.log)} request(s) = 1 users/me + 1 projects + 3 names + " in last and sum(data["requests"].values()) == len(fake.log), last
    assert data["requests"]["activities"] == data["requests"]["attachments"] == len(by_id), "one read each per work package"
    # Never overwritten: a second run in the same second refuses, and leaves the first run's files as they were.
    before = {name: (tmp / name).read_bytes() for name in written(tmp)}
    code, out = export(clients["lead"], tmp)
    assert code == 1 and "FileExistsError" in out and out.rstrip().endswith("nothing written"), out
    assert {name: (tmp / name).read_bytes() for name in written(tmp)} == before, "nothing overwritten, no part file left"
    # Both files or neither: the Markdown's name taken, the JSON is not left behind either.
    later = NOW + datetime.timedelta(seconds=1)
    (tmp / "openproject-export-20261208T060001Z.md").write_text("someone else's\n")
    code, out = export(clients["lead"], tmp, now=later)
    assert code == 1 and "nothing written" in out, out
    assert not (tmp / "openproject-export-20261208T060001Z.json").exists(), "the JSON is removed when the Markdown fails"
    assert (tmp / "openproject-export-20261208T060001Z.md").read_text() == "someone else's\n"
    assert not [n for n in written(tmp) if n.endswith(".part")], written(tmp)
    # An existing directory keeps its mode; one outside .local/ is refused before anything is read.
    shared = Path(st.scratch.install()) / "shared"
    shared.mkdir(mode=0o750)
    shared.chmod(0o750)
    code, out = export(clients["lead"], shared, now=later)
    assert code == 0 and shared.stat().st_mode & 0o777 == 0o750, (code, oct(shared.stat().st_mode))
    calls = len(fake.log)
    code, out = export(clients["lead"], ROOT / "docs", now=later)
    assert code == 2 and "is outside" in out and out.rstrip().endswith("nothing written") and len(fake.log) == calls, out


def test_scratch_and_reader():
    fake, clients, wp = world("scratch-")
    tmp = Path(st.scratch.install()) / "scratch-export"
    code, out = export(clients["lead"], tmp, "--prefix", "scratch-")
    assert code == 0, out
    assert written(tmp) == ["openproject-export-scratch-20261208T060000Z.json", "openproject-export-scratch-20261208T060000Z.md"], \
        "a scratch export is named apart (it never satisfies the real hierarchy's freshness warning)"
    data = json.loads(next(tmp.glob("*.json")).read_text())
    assert data["prefix"] == "scratch-" and all(p["identifier"].startswith("scratch-") for p in data["projects"])
    assert {w["id"] for w in data["work_packages"]} >= set(wp.values())
    # The reader's account: its own login is required, the lead's token under --as reader is refused.
    code, out = export(clients["lead"], Path(st.scratch.install()) / "x", "--as", "reader", "--prefix", "scratch-")
    assert code == 1 and "refused: users/me is dokulab-lead, not the reader's account dokulab-reader" in out, out


def test_incomplete_writes_nothing():
    tmp = Path(st.scratch.install()) / "incomplete"
    # An answer without its total cannot be shown whole.
    fake, clients, _ = world()
    fake.activities_without_total = True
    code, out = export(clients["lead"], tmp)
    assert code == 1 and "incomplete: work_packages/" in out and "an answer without its elements or its total" in out, out
    assert out.rstrip().endswith("nothing written") and written(tmp) == []
    # A work package created between two pages: the total moves, the run stops.
    fake, _, _ = world()
    saved, ex.PAGE_SIZE = ex.PAGE_SIZE, 2   # pages of two, so the work packages take several

    def moving(method, url, headers, body, timeout):
        answer = fake(method, url, headers, body, timeout)
        if "/api/v3/work_packages?" in url and "offset=1" in url:
            fake.work_packages[fake.new_id()] = dict(next(iter(fake.work_packages.values())), id=fake.next_id)
        return answer
    client = text_guard.GuardedClient(st.URL, token_env="OPENPROJECT_LEAD_TOKEN", transport=moving,
                                      token="PLACEHOLDER-LEAD-TOKEN-0123456789", sleep=lambda s: None)
    try:
        code, out = export(client, tmp)
    finally:
        ex.PAGE_SIZE = saved
    assert code == 1 and "incomplete: work_packages: the total changed from" in out and written(tmp) == [], out
    # A server that caps the page size below what was asked: refused like every other tool's short page
    # (openproject_api.whole, #362: the strictest of the four readers' rules), nothing written.
    fake, clients, _ = world()
    fake.max_page_size = 2
    code, out = export(clients["lead"], tmp)
    assert code == 1 and "a page of 2 where 100 were asked" in out and written(tmp) == [], out


def test_undeclared_subprojects():
    """#1289: a subproject the structure does not declare (an independent project under a declared one). Only the
    declared projects are asked for (includeSubprojects=false): its work packages are in neither file. A server that adds
    them anyway: left out all the same, counted by project in the header and on the terminal. One of a project the
    account cannot read at all: the export refuses, nothing written."""
    def side_world():
        fake, clients, wp = world()
        home = next(p for p in fake.projects.values() if p["identifier"] == "homelab-iac")
        side = fake.add_project("side-project", "Side project", home["id"])
        for n in (1, 2):
            wid = fake.new_id()
            package = copy.deepcopy(fake.work_packages[wp["first"]])
            package.update(id=wid, subject=f"side work {n}")
            package["_links"].update(self=href("work_packages", wid), project=href("projects", side))
            fake.work_packages[wid] = package
        return fake, clients, side

    def files(tmp):
        data = json.loads(next(Path(tmp).glob("*.json")).read_text())
        return data, next(Path(tmp).glob("*.md")).read_text()
    fake, clients, _ = side_world()
    tmp = Path(st.scratch.install()) / "declared-only"
    code, out = export(clients["lead"], tmp)
    assert code == 0, out
    data, page = files(tmp)
    assert "side work" not in json.dumps(data) and "side work" not in page and "Left out" not in page, "asked for none"
    assert data["left_out"] == {"work_packages": 0, "projects": {}} and "left out" not in out, out
    asked = [url for method, url, _ in fake.log if "/api/v3/work_packages?" in url]
    assert asked and all("includeSubprojects=false" in url for url in asked), asked
    # A server that ignores the parameter: the answer is checked all the same.
    fake, clients, _ = side_world()
    fake.ignores_include_subprojects = True
    tmp = Path(st.scratch.install()) / "left-out"
    code, out = export(clients["lead"], tmp)
    assert code == 0, out
    data, page = files(tmp)
    assert "side work" not in json.dumps(data) and "side work" not in page, "left out of both files"
    assert data["left_out"] == {"work_packages": 2, "projects": {"side-project": 2}}, data["left_out"]
    said = "2 work package(s) of project(s) the structure does not declare: side-project (2)"
    assert f"\nLeft out: {ex.md(said)}.\n" in page, page[:800]
    assert out.strip().splitlines()[-1] == f"openproject-export: left out {said}", out
    # A project the account cannot read: not an export that can say what it left out.
    fake, clients, side = side_world()
    fake.ignores_include_subprojects, fake.hidden_projects = True, {side}
    tmp = Path(st.scratch.install()) / "unreadable"
    code, out = export(clients["lead"], tmp)
    assert code == 1 and "2 work package(s) of no project this account can read" in out, out
    assert out.rstrip().endswith("nothing written") and written(tmp) == [], out


def test_refusals():
    tmp = Path(st.scratch.install()) / "refused"
    fake, clients, _ = world()
    code, out = export(st.client(fake), tmp)   # the administrator's token
    assert code == 1 and "refused" not in out and "this tool runs with the lead's service account" in out, out
    code, out = export(clients["worker"], tmp)
    assert code == 1 and "not the lead's account dokulab-lead" in out, out
    hidden = next(p for p in fake.projects.values() if p["identifier"] == "dokulab-sandbox")
    del fake.projects[hidden["id"]]
    code, out = export(clients["lead"], tmp)
    assert code == 1 and "not visible to dokulab-lead: project(s) dokulab-sandbox" in out, out
    assert written(tmp) == []

    def down(method, url, headers, body, timeout):
        raise urllib.error.URLError("connection refused")
    client = text_guard.GuardedClient(st.URL, token_env="OPENPROJECT_LEAD_TOKEN", transport=down,
                                      token="PLACEHOLDER-LEAD-TOKEN-0123456789", sleep=lambda s: None)
    code, out = export(client, tmp)
    assert code == 3 and "OpenProject did not answer" in out and written(tmp) == [], out
    # Without the token in the environment: one line, nothing written.
    out = io.StringIO()
    assert ex.main(["--out", str(tmp)], out=out) == 1 and "nothing written" in out.getvalue(), out.getvalue()


def test_wiring():
    makefile = (ROOT / "Makefile").read_text()
    recipe = makefile.split("\nopenproject-export:\n", 1)[1].split("\n\n", 1)[0]
    assert "run $(OPENPROJECT_EXPORT_STORE) --" in recipe and "scripts/openproject-export.py --as" in recipe, recipe
    assert "OPENPROJECT_EXPORT_STORE = $(if $(filter reader,$(OPENPROJECT_EXPORT_ROLE)),/openproject-checks,/openproject-lead)" in makefile
    assert "/openproject " not in recipe and "/openproject-migration" not in recipe, "never the administrator's or the migration's"
    assert "tests/openproject-export.py" in (ROOT / ".forgejo/workflows/validate.yml").read_text()
    assert " openproject-export " in " ".join((ROOT / "harness.yaml").read_text().split())
    assert ".local/" in (ROOT / ".gitignore").read_text().split()


def main():
    for test in (test_export, test_scratch_and_reader, test_incomplete_writes_nothing, test_undeclared_subprojects,
                 test_refusals, test_wiring):
        if len(sys.argv) < 2 or test.__name__ in sys.argv[1:]:
            test()
    print("PASS: openproject-export (every work package of the hierarchy with versions, custom fields, relations, "
          "comments and attachments; sanitized JSON, inert Markdown; GET only on documented paths, no token; complete "
          "or nothing written; an undeclared subproject left out and counted, an unreadable one refused; administrator, "
          "another account, a hidden project refused; unreachable exit 3; wiring)")


if __name__ == "__main__":
    main()
