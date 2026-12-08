#!/usr/bin/env python3
"""Offline: the program tasks become the desired Plane document, and the Make targets keep their gates.

The state table (status, stage, blockers, dependencies, triage) including the lifecycle of a task; milestone
modules; workstream labels and the retired `stage:` labels; the done-backed flag; a fixture backlog gives the
committed expected document byte for byte, twice; the real tasks/ maps without an error; unknown values are
errors and write nothing; the Make targets keep the approval gate, the schedule guard, the lock, the fixed targets
and the API key out of every command line (fake doku-secrets and the fake SDK of tests/fixtures/fake-doku-plane;
nothing is contacted). Events, board and the adapter: tests/plane-orchestration.py.
"""
import contextlib
import fcntl
import importlib.metadata
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/plane-sync"
FAKE_SDK = ROOT / "tests/fixtures/fake-doku-plane"
spec = importlib.util.spec_from_file_location("plane_sync", ROOT / "scripts/plane-sync.py")
ps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ps)
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import plane_writes  # noqa: E402 - the worlds write whichever value the cutover commit leaves (TASK-097)
plane_writes.install()

PLACEHOLDER = "PLACEHOLDER-PLANE-KEY-0123456789"
MAKEFILE = (ROOT / "Makefile").read_text()


def write_task(root, tid, **meta):
    meta = {"id": tid, "title": f"Task {tid}", "summary": "s", "type": "task", "status": "in-progress",
            "priority": "medium", "program": {"repo": "homelab-iac", "stage": "implementation"}, **meta}
    meta = {k: v for k, v in meta.items() if v is not ...}  # ... drops a key; None writes null
    (root / "tasks").mkdir(exist_ok=True)
    (root / "tasks" / f"{tid}-x.md").write_text("---\n" + json.dumps(meta) + "\n---\n\n# x\n")


def test_package_pin():
    pinned = re.search(r"^doku-plane==([0-9.]+)", (ROOT / "requirements-doku.txt").read_text(), re.M).group(1)
    assert importlib.metadata.version("doku-plane") == pinned, "the pinned doku-plane is installed"


def test_targets_and_policy():
    for variable, value in (("PLANE_URL", ps.PLANE_URL), ("PLANE_WORKSPACE", ps.PLANE_WORKSPACE),
                            ("PLANE_PROJECT", ps.PLANE_PROJECT), ("PLANE_SYNC_SOURCE", ps.SOURCE), ("PLANE_OWNERSHIP", "git")):
        assert f"\n{variable} := {value}\n" in MAKEFILE, f"{variable}: := so that the environment cannot retarget a run"
    assert ps.SOURCE == "homelab-iac/tasks", "namespaced, never changed after the first apply"
    assert ps.LABEL_PREFIXES == ("repo:", "milestone:", "approval:") and "stage:" in ps.RETIRED_LABEL_PREFIXES
    assert ps.RETIRED_SOURCE != ps.SOURCE and ps.RETIRED_SOURCE.startswith(ps.SOURCE), "a moved item leaves the sync"
    assert ps.LABEL_GROUPS == ("workstream",), "the workstream children are owned through their label group"
    git, plane = ps.policy("git"), ps.policy("plane")
    assert git["owned_label_groups"] == plane["owned_label_groups"] == ["workstream"]
    assert (git["state_policy"], git["priority_policy"], git["guard"]) == ("own", "own", None), "today's behaviour"
    assert (plane["state_policy"], plane["priority_policy"]) == ("guarded", "create-only")
    assert plane["guard"] == {"people_states": ["Backlog", "Ready", "Blocked / Waiting for Approval", "Cancelled"],
                              "event_states": ["Implementation", "Review", "Waiting for CI",
                                               "Integration / Operational Verification"], "done_state": "Done"}
    try:
        ps.policy("both")
    except ps.MappingError:
        pass
    else:
        raise AssertionError("an unknown ownership is refused")
    names = [s["name"] for s in ps.STATES]
    assert len(names) == 9 and set(names) == set(ps.PEOPLE_STATES) | set(ps.EVENT_STATES) | {"Done"}
    renames = {s["name"]: s.get("rename_from") for s in ps.STATES if s.get("rename_from")}
    assert renames == {"Ready": "Todo", "Implementation": "In Progress"}, "renamed in place, ids kept"
    groups = {s["name"]: s["group"] for s in ps.STATES}
    assert groups["Blocked / Waiting for Approval"] == "unstarted" and groups["Waiting for CI"] == "started"


def state(status="planned", stage="planned", blockers=(), agent=None, depends=(), workstream="Infrastructure", statuses=None):
    program = {"repo": "homelab-iac", "stage": stage, "blockers": list(blockers)}
    if agent:
        program["agent"] = agent
    if workstream:
        program["workstream"] = workstream
    return ps.state_of({"id": "TASK-1", "status": status, "depends_on": list(depends), "program": program},
                       statuses or {"TASK-2": "completed", "TASK-3": "in-progress"})


def test_state_table():
    table = [
        (dict(), "Ready"),
        (dict(depends=["TASK-2"]), "Ready"),
        (dict(depends=["TASK-3"]), "Backlog"),                       # a dependency still open
        (dict(depends=["TASK-404"]), "Backlog"),                     # unknown dependency counts as open
        (dict(workstream=None), "Backlog"),                          # not yet triaged
        (dict(blockers=["operator login"]), "Blocked / Waiting for Approval"),
        (dict(status="in-progress"), "Ready"),                       # assigned, program work not started
        (dict(status="in-progress", stage="implementation", agent="w"), "Implementation"),
        (dict(status="in-progress", stage="implementation", agent="w", blockers=["x"]), "Implementation"),
        (dict(status="in-progress", stage="implementation", blockers=["x"]), "Blocked / Waiting for Approval"),
        (dict(status="in-progress", stage="review", agent="lead"), "Review"),
        (dict(status="in-progress", stage="ci"), "Waiting for CI"),
        (dict(status="in-progress", stage="publication"), "Integration / Operational Verification"),
        (dict(status="in-progress", stage="consumer-integration"), "Integration / Operational Verification"),
        (dict(status="in-progress", stage="operational-verification"), "Integration / Operational Verification"),
        (dict(status="blocked", stage="review", agent="lead"), "Blocked / Waiting for Approval"),
        (dict(status="blocked", stage="planned", workstream="Infrastructure"), "Blocked / Waiting for Approval"),
        (dict(status="completed", stage="done"), "Done"),
        (dict(status="cancelled", stage="implementation"), "Cancelled"),
        (dict(status="cancelled", stage="planned", depends=["TASK-3"]), "Cancelled"),
    ]
    for kwargs, expected in table:
        assert state(**kwargs) == expected, (kwargs, state(**kwargs), expected)
    assert set(ps.STAGE_STATES) == set(ps.program_board.STAGES) - {"planned", "done"}

    # The operator's lifecycle of one task, as the lead moves it through Git: dependency open, triaged and free,
    # assigned, review, CI, publication, consumer integration, verification, done.
    lifecycle = [
        (dict(depends=["TASK-3"], workstream=None), "Backlog"),
        (dict(depends=["TASK-3"]), "Backlog"),
        (dict(depends=["TASK-3"], statuses={"TASK-3": "completed"}), "Ready"),
        (dict(status="in-progress", stage="implementation", agent="task-1-w"), "Implementation"),
        (dict(status="blocked", stage="implementation", agent="task-1-w", blockers=["needs a token"]), "Blocked / Waiting for Approval"),
        (dict(status="in-progress", stage="implementation", agent="task-1-w"), "Implementation"),
        (dict(status="in-progress", stage="review", agent="lead"), "Review"),
        (dict(status="in-progress", stage="ci", agent="lead"), "Waiting for CI"),
        (dict(status="in-progress", stage="publication", agent="lead"), "Integration / Operational Verification"),
        (dict(status="in-progress", stage="consumer-integration", agent="lead"), "Integration / Operational Verification"),
        (dict(status="in-progress", stage="operational-verification", agent="lead"), "Integration / Operational Verification"),
        (dict(status="completed", stage="done", agent="lead"), "Done"),
    ]
    assert [state(**kwargs) for kwargs, _ in lifecycle] == [expected for _, expected in lifecycle]


def test_fixture():
    expected = (FIXTURE / "expected-document.json").read_text()
    document, errors = ps.build(FIXTURE, harness_clean=True)
    assert errors == [], errors
    assert ps.render(document) == expected, "fixture output differs from tests/fixtures/plane-sync/expected-document.json"
    items = {i["external_id"]: i for i in document["items"]}
    assert "TASK-800" not in items, "a task without a program block is not published"
    assert {k: v["state"] for k, v in items.items()} == {
        "TASK-901": "Implementation", "TASK-902": "Done", "TASK-903": "Blocked / Waiting for Approval", "TASK-904": "Ready",
        "TASK-905": "Backlog", "TASK-906": "Cancelled", "TASK-907": "Ready", "TASK-908": "Waiting for CI",
        "TASK-909": "Integration / Operational Verification", "TASK-910": "Blocked / Waiting for Approval", "TASK-911": "Backlog"}
    full = items["TASK-901"]
    assert full["priority"] == "urgent"
    assert full["labels"] == ["milestone:M017", "milestone:M018", "repo:doku-example-sdk", "repo:homelab-iac", "workstream/Automation SDK"]
    assert full["modules"] == ["M017 Engineering infrastructure", "M018 Automation SDK foundation"], "milestone + related_milestones"
    assert full["blocked_by"] == ["TASK-902"], "only published ids; TASK-800 (no program) and TASK-999 (absent) dropped"
    assert list(full["metadata"]) == list(ps.METADATA_KEYS) + ["source", "content"] and "workspace" not in full["metadata"]
    assert "[tasks/TASK-901-every-field.md](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-901-every-field.md)" \
        in full["description"], "the task file is linked (test_content covers the rest of the content)"
    assert not any(lb.startswith("stage:") for i in items.values() for lb in i["labels"]), "the stage: namespace is retired"
    assert [i["external_id"] for i in items.values() if i["done_backed"]] == ["TASK-902"]
    assert items["TASK-906"]["blocked_by"] == [], "a task never blocks itself"
    # Routing: several repositories, a repository without a project → the program project; one repository → its own.
    assert {k: v["project"] for k, v in items.items()} == {
        "TASK-901": "HOMEL", "TASK-903": "HOMEL", "TASK-905": "HOMEL", **{t: "IAC" for t in (
            "TASK-902", "TASK-904", "TASK-906", "TASK-907", "TASK-908", "TASK-909", "TASK-910", "TASK-911")}}
    modules = {m["name"]: m for m in document["modules"]}
    assert {n: m["status"] for n, m in modules.items()} == {"M017 Engineering infrastructure": "in-progress",
                                                            "M018 Automation SDK foundation": "planned",
                                                            "M019 First operational workflow": "completed"}
    assert modules["M017 Engineering infrastructure"]["description"].endswith("/src/branch/main/milestones/M017-x.md)")
    assert [s["name"] for s in document["states"]] == [s["name"] for s in ps.STATES]
    # Without a clean harness check nothing is done-backed.
    unclean, _ = ps.build(FIXTURE, harness_clean=False)
    assert not any(i["done_backed"] for i in unclean["items"])

    # Deterministic through the command line: two runs, identical bytes; the harness command is replaceable.
    with tempfile.TemporaryDirectory() as tmp:
        outputs = []
        for n in (1, 2):
            out = Path(tmp) / f"document-{n}.json"
            result = subprocess.run([sys.executable, str(ROOT / "scripts/plane-sync.py"), "--root", str(FIXTURE), "--output", str(out)],
                                    capture_output=True, text=True, env={**os.environ, "PLANE_SYNC_HARNESS": "true"})
            assert result.returncode == 0, result.stderr
            assert "11 items, 3 modules; states Backlog 2, Blocked / Waiting for Approval 2, Cancelled 1, Done 1" in result.stderr, result.stderr
            assert "harness check clean" in result.stderr
            outputs.append(out.read_bytes())
        assert outputs[0] == outputs[1] == expected.encode()
        result = subprocess.run([sys.executable, str(ROOT / "scripts/plane-sync.py"), "--root", str(FIXTURE)], capture_output=True,
                                text=True, env={**os.environ, "PLANE_SYNC_HARNESS": "false"})
        assert result.returncode == 0 and "harness check NOT clean" in result.stderr
        assert not any(i["done_backed"] for i in json.loads(result.stdout)["items"])


def test_content():
    """TASK-087: the whole task in the description, as Markdown doku-plane renders (headings, lists, code, links);
    tables, task lists, nested lists and relative links rewritten; template residue left out; HTML stays text; the
    source link carries the commit; a file the harness content scan flags is not rendered; deterministic."""
    import shutil
    import tempfile

    import plane_content
    import plane_projects
    from doku_plane import markdown

    fake = (ROOT / "tests/fixtures/fake-doku-plane/doku_plane/markdown.py").read_text().split("\n", 2)[2]
    installed = Path(markdown.__file__).read_text()
    assert fake == installed, "the fake renders with the release's markdown.py, unchanged"
    document, errors = ps.build(FIXTURE, harness_clean=True)
    assert errors == []
    item = next(i for i in document["items"] if i["external_id"] == "TASK-904")
    html = markdown.to_html(item["description"])
    for wanted in ("<h2>Goal</h2>", "<h2>Acceptance criteria</h2>", "☐ First criterion, open", "☑ Second criterion, met",
                   "↳ ☐ a nested criterion", "<strong>Test file</strong>: tests/plane-sync.py",
                   "<pre><code>make plane-sync-check   # &lt;b&gt;not bold&lt;/b&gt;</code></pre>",
                   "&lt;script&gt;alert(", "src/branch/main/docs/decisions/ADR-900-fixture.md#context",
                   "https://wiki.doku-lab.net/docs/decisions/adr-900-fixture", "https://example.invalid/page",
                   "<em>Not completed.</em>"):
        assert wanted in html, wanted
    assert "https://wiki.doku-lab.net/tasks/" not in html, "task records are not pages of the portal (TASK-111)"
    for unwanted in ("<script", "Task template comment", "Relevant documents, prior decisions", "<h2>Context</h2>",
                     "<h2>Evidence</h2>", "not run", "<h1>"):
        assert unwanted not in html, unwanted
    assert item["metadata"]["source"] == "tasks/TASK-904-not-started.md @ main"
    assert item["metadata"]["content"] == ps.content_digest(item["description"], {k: v for k, v in item["metadata"].items() if k != "content"})
    first = next(i for i in document["items"] if i["external_id"] == "TASK-901")["description"]
    assert "TASK-999 (no document with this id)" in first, "a missing reference is named, never a failure"
    assert ps.render(ps.build(FIXTURE, harness_clean=True)[0]) == ps.render(document), "deterministic"
    # At a commit: the source link is a permalink, the current version on main beside it.
    sha = "0123456789abcdef0123456789abcdef01234567"
    at = next(i for i in ps.build(FIXTURE, harness_clean=True, commit=sha)[0]["items"] if i["external_id"] == "TASK-904")
    assert f"src/commit/{sha}/tasks/TASK-904-not-started.md" in at["description"] and "current version on main" in at["description"]
    assert f"src/commit/{sha}/docs/decisions/ADR-900-fixture.md" in at["description"]
    assert at["metadata"]["source"].endswith(f"@ {sha}") and at["metadata"]["content"] != item["metadata"]["content"]
    try:
        ps.source_commit(FIXTURE, "main")
        raise AssertionError("a commit is 40 hex digits")
    except ps.MappingError:
        pass
    assert ps.source_commit(FIXTURE) is None, "no Git checkout: the links point at main"
    # The harness content scan runs first: a flagged file is not rendered (line numbers and pattern names only).
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory) / "repo"
        shutil.copytree(FIXTURE, root)
        path = root / "tasks/TASK-904-not-started.md"
        value = "AK" + "IA" + "QWERTYUIOPASDFGH"  # an access-key shape, assembled here so no file carries it
        path.write_text(path.read_text() + f"\nkey {value}\n")
        flagged = next(i for i in ps.build(root, harness_clean=True)[0]["items"] if i["external_id"] == "TASK-904")
        assert plane_content.NOT_RENDERED in flagged["description"] and value not in flagged["description"]
        assert "AWS access key" in flagged["description"] and "Render the whole task" not in flagged["description"]
    # The configuration of the links: https base URLs only.
    config = plane_projects.load()
    assert config["content"] == {"forgejo": "https://git.doku-lab.net/Homelab/homelab-iac", "wiki": "https://wiki.doku-lab.net"}
    assert plane_projects.problems({**config, "content": {"wiki": "http://wiki.doku-lab.net"}})
    assert plane_projects.problems({**config, "content": {"other": "https://x.example"}})


def test_renderer():
    """TASK-087 round e, findings 6 to 9: code is never rewritten (a `# comment` in a fence is not a heading, a
    comment in a fence stays, a link in inline code stays), an escaped pipe stays in its cell, a numbered task item
    gets its box, a link whose text is another address shows its target; a description above the cap is cut."""
    import plane_content
    from doku_plane import markdown

    links = {"forgejo": plane_content.FORGEJO, "wiki": "https://wiki.doku-lab.net"}

    def body(text):
        return plane_content.body_markdown(text, "tasks/TASK-1-x.md", links, None)

    # 6: a fenced comment line is code, not an H1; the sections after the block are not swallowed by it.
    out = body("## Verification\n\n```sh\n# apply\nmake plane-sync-apply\n```\n\n## Tests\n\nReal text.\n")
    assert "```sh\n# apply\nmake plane-sync-apply\n```" in out and "## Tests\n\nReal text." in out, out
    html_text = markdown.to_html(out)
    assert "<h2>Tests</h2>" in html_text and html_text.count("<pre>") == 1, html_text
    only = body("## Rollback\n\n```sh\n# apply\n```\n\n## Next\n\nText.\n")
    assert "# apply" in only and "## Rollback" in only, "a section holding only code is content"
    # 8: comments in a fence stay; outside, they go.
    out = body("<!-- template -->\n## Notes\n\n```html\n<!-- keep me -->\n```\n")
    assert "<!-- keep me -->" in out and "template" not in out, out
    # 8: a link inside inline code is not rewritten; outside it is.
    out = body("See `[x](../docs/a.md)` and [y](../docs/a.md).\n")
    assert "`[x](../docs/a.md)`" in out and "[y](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/a.md)" in out, out
    # 8: an escaped pipe and a pipe in inline code stay in their cell.
    out = body("| Check | Result |\n|---|---|\n| a \\| b | `x|y` |\n")
    assert out == "- **Check**: a | b; **Result**: `x|y`", out
    # 8: a top-level numbered task item gets its box (numbering kept); nested ones are marked.
    out = body("1. [ ] first\n2. [x] second\n   - [ ] nested\n")
    assert out.split("\n") == ["1. ☐ first", "2. ☑ second", "- ↳ ☐ nested"], out
    # 9: link text that looks like another address shows the real target; the same address is not repeated.
    out = body("[https://git.doku-lab.net/x](https://evil.example/y) and [https://e.example/](https://e.example/)\n")
    assert "[https://git.doku-lab.net/x](https://evil.example/y) (https://evil.example/y)" in out, out
    assert out.endswith("[https://e.example/](https://e.example/)"), out
    # 7: the cap. Evidence goes first, then body sections from the end; a line names the cut and links the task.
    meta = {"summary": "S.", "status": "completed", "evidence": ["e" * 200]}
    text = "## Goal\n\n" + "g" * 300 + "\n\n## Evidence\n\n" + "v" * 300 + "\n\n## Notes\n\n" + "n" * 300 + "\n"
    full = plane_content.render(meta, text, "tasks/TASK-1-x.md", links=links, commit=None, docs={}, measure=len, limit=10_000)
    assert "## Evidence" in full and "### Evidence (task record)" in full and "**Cut**" not in full
    cut = plane_content.render(meta, text, "tasks/TASK-1-x.md", links=links, commit=None, docs={}, measure=len, limit=1300)
    assert "## Goal" in cut and "## Notes" in cut and "## Evidence" not in cut and "### Evidence (task record)" not in cut, cut
    assert "**Cut**" in cut and "the record's evidence, Evidence" in cut and "src/branch/main/tasks/TASK-1-x.md" in cut
    assert len(cut) <= 1300
    small = plane_content.render(meta, text, "tasks/TASK-1-x.md", links=links, commit=None, docs={}, measure=len, limit=900)
    assert "## Notes" not in small and "## Goal" in small and "Notes" in small.split("**Cut**")[1], small
    assert plane_content.MAX_DESCRIPTION_CHARS == 100_000


def test_verify():
    """Round f, findings 1 and 3: empty paragraphs (Plane's editor may add one on a save that changes nothing) are
    ignored before comparing and digesting; metadata rows forged with a recomputed digest are caught by verify (the
    metadata Git renders now). Against the real tasks and doku-plane's own rendering."""
    import plane_api
    import plane_projects

    pd = ps.plane_description
    document, errors = ps.build(ROOT, harness_clean=True)
    assert errors == []
    config = plane_projects.load()
    for item in document["items"]:  # the metadata verify computes is the one the sync writes
        path = item["metadata"]["source"].split(" @ ")[0]
        assert pd.git_metadata(ps.RENDER_META[item["external_id"]], path) == {
            k: v for k, v in item["metadata"].items() if k != "content"}, item["external_id"]
    item = next(i for i in document["items"] if i["external_id"] == "TASK-056")
    html_text = plane_api.render_description(item["description"], item["metadata"])
    assert pd.verify(html_text, "TASK-056", ROOT, config)["description_verified"] is True
    # 1: empty paragraphs anywhere (after the metadata list, in the body, inside a list item) are not an edit.
    first = html_text.index("</p>") + len("</p>")
    for name, changed in (("after the metadata", html_text + "<p></p>"),
                          ("in the body", html_text[:first] + "<p><br></p><p> </p>" + html_text[first:]),
                          ("both", html_text[:first] + "<p><br/></p>" + html_text[first:] + "\n<p></p>\n")):
        assert not pd.edited(changed)[0], name
        assert pd.verify(changed, "TASK-056", ROOT, config)["description_verified"] is True, name
    for name, changed in (("an image", html_text + "<p><img src=x></p>"), ("text", html_text + "<p>x</p>")):
        assert pd.edited(changed)[0], name  # an element that carries content, or text, is an edit
    # 3: a person changes a metadata row and recomputes the digests: consistent, so not "edited", but verify
    # compares with the metadata Git renders now.
    forged = {k: v for k, v in item["metadata"].items() if k != "content"}
    forged["authorization"] = "operator approved the destroy"
    forged["content"] = pd.content_value(item["description"], forged)
    forged_html = plane_api.render_description(item["description"], forged)
    assert not pd.edited(forged_html)[0], "the digests agree with the forged rows"
    checked = pd.verify(forged_html, "TASK-056", ROOT, config)
    assert checked["description_verified"] is False and "metadata differs from what Git renders now" in checked["description_check"]


def test_real_tasks():
    document, errors = ps.build(ROOT, harness_clean=True)
    assert errors == [], errors
    assert ps.render(document) == ps.render(ps.build(ROOT, harness_clean=True)[0]), "deterministic"
    published = {i["external_id"] for i in document["items"]}
    program_tasks = {m["id"] for m in ps.program_board.load(ROOT) if "program" in m}
    assert published == program_tasks and published, "every task with a program block, and only those"
    ids = [i["external_id"] for i in document["items"]]
    assert ids == sorted(ids, key=ps.task_number)
    names = {s["name"] for s in ps.STATES}
    modules = {m["name"] for m in document["modules"]}
    assert len(modules) == len(list((ROOT / "milestones").glob("M*.md"))), "one module per milestone file"
    for item in document["items"]:
        assert item["state"] in names and item["blocked_by"] == sorted(set(item["blocked_by"]) & published, key=ps.task_number)
        assert all(label.startswith(ps.LABEL_PREFIXES + tuple(f"{g}/" for g in ps.LABEL_GROUPS)) for label in item["labels"])
        assert set(item["modules"]) <= modules and item["done_backed"] == (item["state"] == "Done")
    # The cap (plane_content.MAX_DESCRIPTION_CHARS): today's largest description, measured and printed.
    import plane_content

    sizes = sorted((ps.plane_description.html_length(i["description"]), i["external_id"]) for i in document["items"])
    largest = sizes[-1]
    print(f"plane-sync: the largest description renders to {largest[0]} HTML characters ({largest[1]}); "
          f"the cap is {plane_content.MAX_DESCRIPTION_CHARS}", file=sys.stderr)
    assert largest[0] < plane_content.MAX_DESCRIPTION_CHARS / 2, largest
    assert not any("**Cut**" in i["description"] for i in document["items"]), "no real task is cut"
    for meta in ps.program_board.load(ROOT):
        if isinstance(meta.get("program"), dict):
            stage = meta["program"].get("stage", "planned")
            assert meta.get("status") in ps.STATUS_STAGES and meta.get("priority") in ps.PRIORITIES, meta["id"]
            assert stage in ps.STATUS_STAGES[meta["status"]], (meta["id"], meta["status"], stage)


def test_errors():
    cases = [
        ({"status": "paused"}, "status 'paused' has no Plane state"),
        ({"priority": "urgent"}, "priority 'urgent' has no Plane priority"),
        ({"priority": ...}, "priority must be a string, not NoneType"),
        ({"priority": ["high"]}, "priority must be a string, not list"),
        ({"status": {"a": 1}}, "status must be a string, not dict"),
        ({"program": []}, "program must be a mapping, not list"),
        ({"program": "homelab-iac"}, "program must be a mapping, not str"),
        ({"program": {"repo": "homelab-iac", "stage": ["review"]}}, "program.stage must be a string"),
        ({"program": {"repo": "homelab-iac", "stage": "review", "agent": {"a": 1}}}, "program.agent must be a plain value"),
        ({"program": {"repo": "homelab-iac", "ci": ""}}, "program.ci must start with"),
        ({"program": {"repo": "homelab-iac", "workstream": "SDK"}}, "program.workstream 'SDK'"),
        ({"depends_on": "TASK-001"}, "depends_on must be a list of ids"),
        ({"related_milestones": "M001"}, "related_milestones must be a list of ids"),
        ({"related_milestones": ["next"]}, "is not a milestone id"),
        ({"milestone": "M404"}, "milestone M404 has no file milestones/M404-*.md"),
        ({"status": "planned", "program": {"repo": "homelab-iac", "stage": "review"}}, "status planned contradicts program.stage review"),
        ({"status": "blocked", "program": {"repo": "homelab-iac", "stage": "done"}}, "program.stage done but status blocked"),
        ({"status": "cancelled", "program": {"repo": "homelab-iac", "stage": "done"}}, "status cancelled contradicts program.stage done"),
        ({"status": "in-progress", "program": {"repo": "homelab-iac", "stage": "done"}}, "program.stage done but status in-progress"),
        ({"program": {"repo": "homelab-iac", "stage": "merged"}}, "program.stage 'merged'"),
        ({"program": {"repo": "Homelab/Home Lab", "stage": "review"}}, "is not a repository name"),
        ({"program": {"stage": "review"}}, "program.repo is required"),
        ({"milestone": "next"}, "is not a milestone id"),
        ({"title": ""}, "title is required"),
        ({"status": "completed"}, "status completed but program.stage"),
    ]
    for meta, expected in cases:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_task(root, "TASK-001")
            write_task(root, "TASK-002", **meta)
            out = root / "out" / "document.json"
            with contextlib.redirect_stderr(io.StringIO()) as stderr:
                assert ps.main(["--root", tmp, "--output", str(out), "--no-harness-check"]) == 1, meta
            assert "no file written" in stderr.getvalue()
            assert not out.exists(), "nothing written on an error"
            _, errors = ps.build(root)
            assert any(expected in e and e.startswith("TASK-002") for e in errors), (meta, errors)

    # A milestone file the modules cannot map is an error too.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_task(root, "TASK-001")
        (root / "milestones").mkdir()
        (root / "milestones/M001-x.md").write_text("---\nid: M001\ntitle: One\nstatus: paused\n---\n")
        (root / "milestones/M002-x.md").write_text("---\nid: M002\nstatus: active\n---\n")
        _, errors = ps.build(root)
        assert any("milestone status 'paused'" in e for e in errors) and any("needs an id M<nnn> and a title" in e for e in errors), errors

    # program: null is no program block, for both scripts: not published, not on the board, no error.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_task(root, "TASK-001")
        write_task(root, "TASK-002", program=None)
        document, errors = ps.build(root)
        assert errors == [] and [i["external_id"] for i in document["items"]] == ["TASK-001"]
        assert "TASK-002" not in ps.program_board.board(ps.program_board.load(root), show_all=True)

    # A failed write leaves neither the output nor a temporary file behind.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_task(root, "TASK-001")
        out = root / "out" / "document.json"

        def refuse(*_):
            raise OSError("disk full")
        saved, ps.os.replace = ps.os.replace, refuse
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                ps.main(["--root", tmp, "--output", str(out), "--no-harness-check"])
        except OSError:
            pass
        else:
            raise AssertionError("the write error is not swallowed")
        finally:
            ps.os.replace = saved
        assert list((root / "out").iterdir()) == [], list((root / "out").iterdir())


DISABLED = {"path": "f/plane/reconcile_every_15min", "script_path": "f/plane/reconcile", "enabled": False}
ENABLED = {**DISABLED, "enabled": True}


_fw_spec = importlib.util.spec_from_file_location("fake_windmill", ROOT / "tests/fixtures/relay-override/fake_windmill.py")
fake_windmill = importlib.util.module_from_spec(_fw_spec)
_fw_spec.loader.exec_module(fake_windmill)


class FakeWindmill(fake_windmill.State):
    """Windmill's schedules/get for f/plane/reconcile_every_15min (`answer`, (HTTP status, JSON body)) and
    jobs/queue/list (`queue`), without a socket (tests/fixtures/relay-override/fake_windmill.py): in this process
    through urllib's installed opener, in a subprocess through the tests' sitecustomize (`env`)."""

    def __init__(self):
        import urllib.request
        self._dir = tempfile.TemporaryDirectory()
        super().__init__(Path(self._dir.name) / "windmill.json", schedule=(200, DISABLED))
        self._saved = urllib.request._opener
        urllib.request.install_opener(fake_windmill.opener(self.path))

    def close(self):
        import urllib.request
        urllib.request.install_opener(self._saved)
        self._dir.cleanup()

def test_schedule_check():
    """A local apply asks Windmill live; it fails closed when it cannot tell."""
    windmill = FakeWindmill()
    base = {"WINDMILL_URL": "", "WINDMILL_TOKEN": "placeholder-windmill-token"}  # the production URL, answered by the fake
    try:
        def refusal(**env):
            values = {"PLANE_SYNC_RUNNER": "", "PLANE_SYNC_LOCAL": "", **base, **env}
            with mock.patch.dict(os.environ, values):
                return ps.schedule_refusal()

        assert refusal() is None and windmill.requests[-1] == (
            "/api/w/homelab/schedules/get/f/plane/reconcile_every_15min", "Bearer placeholder-windmill-token")
        windmill.answer = (200, ENABLED)
        assert "is enabled in Windmill" in refusal() and "PLANE_SYNC_LOCAL=1" in refusal()
        assert refusal(PLANE_SYNC_LOCAL="1") is None, "the operator's override"
        assert refusal(PLANE_SYNC_LOCAL="yes") is not None, "only the explicit 1"
        calls = len(windmill.requests)
        assert refusal(PLANE_SYNC_RUNNER="windmill") is None and len(windmill.requests) == calls, "the job itself"
        windmill.answer = (404, {"error": "not found"})
        assert "no schedule" in refusal(), "not found: fails closed (it may live elsewhere)"
        for other in ({"path": "f/other/x"}, {"script_path": "f/plane/other"}):
            windmill.answer = (200, {**DISABLED, **other})
            assert "does not match" in refusal(), other
        for status, body in ((401, {}), (500, {}), (200, {"path": "f/plane/reconcile_every_15min", "script_path": "f/plane/reconcile"})):
            windmill.answer = (status, body)
            assert "cannot tell" in refusal(), (status, body)
        assert "no WINDMILL_TOKEN" in refusal(WINDMILL_TOKEN="")
        assert "cannot be asked" in refusal(WINDMILL_URL="http://127.0.0.1:9")

        # The migration: stricter. PLANE_SYNC_LOCAL=1 does not apply and there is no override: the schedule disabled
        # or absent (404, not deployed) AND no queued or running job of the reconciliation, asked once at the start.
        def migrate(**env):
            values = {"PLANE_SYNC_RUNNER": "", "PLANE_SYNC_LOCAL": "", **base, **env}
            with mock.patch.dict(os.environ, values):
                return ps.migrate_refusal()

        windmill.answer = (200, DISABLED)
        assert migrate() is None
        assert windmill.requests[-1][0] == "/api/w/homelab/jobs/queue/list?script_path_exact=f/plane/reconcile"
        windmill.answer = (404, {"error": "not found"})
        assert migrate() is None, "no schedule deployed: nothing schedules the reconciliation; the queue is still asked"
        assert windmill.requests[-1][0].startswith("/api/w/homelab/jobs/queue/list")
        windmill.queue = (200, [{"id": "j1", "running": True}])
        assert "queued or running" in migrate(), "a job of the reconciliation may have read the boards already"
        windmill.queue = (200, [])
        windmill.answer = (200, ENABLED)
        assert "not disabled" in migrate() and "not disabled" in migrate(PLANE_SYNC_LOCAL="1"), "the local override does not apply"
        windmill.answer = (500, {})
        assert "cannot be asked" in migrate()
        assert "no WINDMILL_TOKEN" in migrate(WINDMILL_TOKEN="")
        assert "no WINDMILL_TOKEN" in migrate(WINDMILL_TOKEN="", PLANE_MIGRATE_NO_SCHEDULE="1"), "no override any more"
        assert migrate(PLANE_SYNC_RUNNER="windmill") == "the migration never runs as the scheduled job"
        windmill.queue = (200, {"not": "a list"})
        windmill.answer = (200, DISABLED)
        assert "not a list" in migrate()
    finally:
        windmill.close()


def fake_secrets(tmp):
    log = tmp / "calls.log"
    secrets = tmp / "doku-secrets"
    # Logs its arguments; puts the key in the environment and runs the command after `--`, like the real one.
    secrets.write_text(f'#!/bin/sh\nfor a in "$@"; do printf "secrets %s\\n" "$a"; done >> "{log}"\n'
                       f'while [ "$1" != "--" ]; do shift; done; shift; PLANE_API_KEY={PLACEHOLDER} exec "$@"\n')
    secrets.chmod(0o755)
    return log, secrets


def test_make_targets():
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        log, secrets = fake_secrets(tmp)
        store, report, lock = tmp / "store.json", tmp / "report.json", tmp / "plane-sync.lock"
        windmill = FakeWindmill()

        def make(*args, environment=None):
            log.write_text("")
            env = {"PATH": "/usr/bin:/bin", "HOME": directory, "PYTHONPATH": f"{ROOT / 'tests/fixtures/relay-override'}:{FAKE_SDK}",
                   "FAKE_PLANE_STORE": str(store), "PLANE_SYNC_HARNESS": "true", **windmill.env, **plane_writes.env(),
                   "WINDMILL_TOKEN": "placeholder-windmill-token",
                   **(environment or {})}
            result = subprocess.run(["make", "--no-print-directory", "-s", f"DOKU_SECRETS={secrets}", f"PLANE_SYNC_REPORT={report}",
                                     f"PLANE_SYNC_LOCK={lock}", "PLANE_SYNC_LOCK_WAIT=0", *args],
                                    cwd=ROOT, capture_output=True, text=True, env=env)
            calls = [line.split(" ", 1)[1] for line in log.read_text().splitlines()]
            assert PLACEHOLDER not in result.stdout + result.stderr, "the key is never printed"
            return result, calls

        def fake_plane():
            return json.loads(store.read_text()) if store.exists() else {"items": {}, "calls": []}

        # The gate: no apply without approval, nothing called.
        for extra in ((), ("PLANE_SYNC_APPROVED=no",)):
            result, calls = make("plane-sync-apply", *extra)
            assert result.returncode != 0 and "PLANE_SYNC_APPROVED=yes" in result.stderr and calls == []

        # The dry run shows doku-secrets with /plane only, the fixed targets and the default ownership.
        result, _ = make("-n", "plane-sync-plan")
        assert result.returncode == 0, result.stderr
        assert f"{secrets} run /plane -- .venv/bin/python scripts/plane-sync.py reconcile  --url" in result.stdout, result.stdout
        assert "flock" not in result.stdout and "--source homelab-iac/tasks" in result.stdout and "--apply" not in result.stdout

        # Plan writes nothing; apply creates every item and module of the real tasks/ under git ownership.
        result, calls = make("plane-sync-plan")
        assert result.returncode == 0, result.stderr
        assert calls[:4] == ["run", "/plane", "--", ".venv/bin/python"], calls
        planned = json.loads(report.read_text())
        assert planned["mode"] == "dry-run" and planned["ownership"] == "git" and fake_plane()["items"] == {}
        # what the OpenProject migration's precondition reads (TASK-095 review round 3 item 4)
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", planned["generated_at"]), planned["generated_at"]
        assert planned["plane"]["host"] and "/" not in planned["plane"]["host"] and planned["plane"]["workspace"]
        assert planned["plane"]["projects"] == sorted(planned["projects"]) and planned["plane"]["project"]
        assert "apply_plan" not in fake_plane()["calls"]
        document = ps.build(ROOT, harness_clean=True)[0]
        program = [i for i in document["items"] if i["project"] == "HOMEL"]
        # The repository projects do not exist yet: the plan says it would create them, and plans their items after.
        assert {p: s["status"] for p, s in planned["projects"].items()} == {
            "HOMEL": "would rename", **{p: "would create" for p in ("IAC", "SSDK", "NSDK", "PSDK", "TOFU", "ANSB", "RENO")}}
        assert planned["summary"] == {"create_module": len(document["modules"]), "create": len(program)}, planned["summary"]
        assert sum(w["items"] for w in planned["waiting_for_project"]) == len(document["items"]) - len(program)
        result, _ = make("plane-sync-apply", "PLANE_SYNC_APPROVED=yes")
        assert result.returncode == 0, result.stderr
        assert set(fake_plane()["items"]) == {i["external_id"] for i in document["items"]}
        assert {k: i["project"] for k, i in fake_plane()["items"].items()} == \
            {i["external_id"]: i["project"] for i in document["items"]}, "each item in its routed project"
        applied = json.loads(report.read_text())
        assert {p: s["status"] for p, s in applied["projects"].items() if p != "HOMEL"} == {
            p: "created" for p in ("IAC", "SSDK", "NSDK", "PSDK", "TOFU", "ANSB", "RENO")}
        assert applied["awaiting_migration"] == [] and applied["failed"] == [], applied["failed"]
        assert json.loads(report.read_text())["mode"] == "apply"
        result, _ = make("plane-sync-plan")
        assert json.loads(report.read_text())["operations"] == [], "a second run has nothing to do"

        # A value left exported in the shell never retargets a run or switches ownership; the command line does.
        shell = {"PLANE_URL": "https://plane.other.example", "PLANE_WORKSPACE": "other", "PLANE_PROJECT": "OTHER",
                 "PLANE_SYNC_SOURCE": "other/tasks", "PLANE_OWNERSHIP": "plane"}
        result, _ = make("plane-sync-plan", environment=shell)
        assert result.returncode == 0, result.stderr
        assert json.loads(report.read_text())["ownership"] == "git"
        sent = fake_plane()["calls"]
        last = max(i for i, c in enumerate(sent) if c.startswith("connect "))
        assert sent[last:last + 2] == [f"connect {ps.PLANE_URL} {ps.PLANE_WORKSPACE}", f"project {ps.PLANE_PROJECT}"], sent
        renames = [c for c in fake_plane()["calls"] if c.startswith("update_project")]
        assert renames == ["update_project {'name': 'Program Management'}"], "HOMEL renamed once, by the apply only"
        result, _ = make("plane-sync-plan", "PLANE_OWNERSHIP=plane")
        assert result.returncode == 0 and json.loads(report.read_text())["ownership"] == "plane", result.stderr
        result, _ = make("plane-sync-plan", "PLANE_PROJECT=OTHER")
        assert result.returncode != 0 and "no project 'OTHER'" in result.stderr and "unreachable" not in result.stderr, \
            "a command-line override applies (the fake has no OTHER), and an unknown project is a refusal, not an outage"

        # Operator input is checked whole before anything runs.
        for bad in ("PLANE_PROJECT=HOMEL; id", "PLANE_URL=http://plane.doku-lab.net", "PLANE_URL=https://x/api/v1",
                    "PLANE_WORKSPACE=../other", "PLANE_SYNC_LOCK_WAIT=soon", "PLANE_OWNERSHIP=both", "PLANE_OWNERSHIP=git;id"):
            result, calls = make("plane-sync-plan", bad)
            assert result.returncode != 0 and calls == [], bad

        # The scheduled reconciliation owns the writes while it is enabled in Windmill (asked live, through
        # /windmill); PLANE_SYNC_LOCAL=1 overrides and then needs no /windmill.
        result, calls = make("-n", "plane-sync-apply", "PLANE_SYNC_APPROVED=yes")
        assert f"{secrets} run /plane /windmill -- " in result.stdout, result.stdout
        windmill.answer = (200, ENABLED)
        sent = len(fake_plane()["calls"])
        result, calls = make("plane-sync-apply", "PLANE_SYNC_APPROVED=yes")
        assert result.returncode != 0 and "is enabled in Windmill" in result.stderr and len(fake_plane()["calls"]) == sent
        result, _ = make("plane-sync-plan")
        assert result.returncode == 0, "a plan is read-only and stays allowed"
        result, calls = make("plane-sync-apply", "PLANE_SYNC_APPROVED=yes", "PLANE_SYNC_LOCAL=1")
        assert result.returncode == 0 and calls[:3] == ["run", "/plane", "--"], (calls, result.stderr)
        windmill.answer = (200, DISABLED)

        # Two runs never overlap: with the lock held, a run fails without calling anything.
        with open(lock, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            sent = len(fake_plane()["calls"])
            result, calls = make("plane-sync-plan")
            assert result.returncode != 0 and "another Plane writer holds" in result.stderr, result.stderr
            assert len(fake_plane()["calls"]) == sent, "nothing sent to Plane"

        # The offline preview needs no lock, no key and no Plane.
        preview = tmp / "preview.json"
        with open(lock, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            result, calls = make("plane-sync-items", f"PLANE_SYNC_PREVIEW={preview}")
        assert result.returncode == 0 and calls == [] and json.loads(preview.read_text()) == document, result.stderr

        # The board and the replay run through doku-secrets /plane.
        result, _ = make("-n", "plane-board")
        assert f"{secrets} run /plane -- .venv/bin/python scripts/plane-board.py" in result.stdout, result.stdout
        result, _ = make("-n", "plane-task-replay")
        assert f'.venv/bin/python scripts/plane-task.py --secrets "{secrets}" replay' in result.stdout, result.stdout
        windmill.close()

    section = MAKEFILE[MAKEFILE.index("# Program tasks in Plane"):MAKEFILE.index("# k3s cluster on doku-lab")]
    assert "secrets" + ".py" not in section and "PLANE_API_KEY=" not in section
    assert "PLANE_SYNC_SCHEDULE" not in section, "the schedule is checked live, never from the committed file"


def test_ci():
    workflow = (ROOT / ".forgejo/workflows/validate.yml").read_text()
    for test in ("plane-sync", "plane-orchestration"):
        assert f"run: .venv/bin/python tests/{test}.py" in workflow, test
    harness = (ROOT / "harness.yaml").read_text()
    offline = harness[harness.index("- name: offline-tests"):].split("- name:", 2)[1]
    assert " plane-sync" in offline and " plane-orchestration" in offline


def registry_repositories() -> dict[str, str]:
    """docs/architecture/dokulab-program.md "Registry": repository name → owner/name, for the repositories that exist."""
    text = (ROOT / "docs/architecture/dokulab-program.md").read_text()
    table = text[text.index("## Registry"):].split("\n## ", 1)[0]
    out = {}
    for line in table.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        found = re.fullmatch(r"`([A-Za-z0-9._-]+/([a-z0-9._-]+))`", cells[0]) if len(cells) > 5 else None
        # a repository created after Plane's retirement began carries "no Plane project" (OpenProject only)
        if found and "not created" not in cells[5] and "no Plane project" not in cells[5]:
            out[found.group(2)] = found.group(1)
    return out


def test_routing():
    sys.path.insert(0, str(ROOT / "scripts"))
    import plane_projects

    config = plane_projects.load()
    # Every repository of the registry that exists has its own project (the initialisation step of a new
    # repository, docs/architecture/dokulab-program.md "Repository conventions"), and nothing else is configured.
    registry = registry_repositories()
    assert len(registry) >= 7 and "homelab-iac" in registry and "dokulab-sandbox" not in registry, registry
    assert {repo: spec["forgejo"] for repo, spec in config["repositories"].items()} == registry, \
        "services/plane/projects.yaml repositories = the registry's existing repositories, with their Forgejo paths"
    projects = [spec["project"] for spec in config["repositories"].values()]
    assert len(set(projects)) == len(projects), "one project per repository (no shared project)"
    assert sorted(config["worker_projects"]) == sorted(projects)
    assert all(config["projects"][p]["kind"] == "repository" for p in projects)
    assert config["members"] == ["operator", "automation"]
    route = plane_projects.route
    assert route(["homelab-iac"], None, config) == ("IAC", "repository homelab-iac")
    assert route(["homelab-iac"], "program", config)[0] == "HOMEL", "program.level: program wins"
    assert route(["doku-plane-sdk", "homelab-iac"], None, config) == ("HOMEL", "several repositories")
    assert route(["dokulab-sandbox"], None, config) == ("HOMEL", "dokulab-sandbox has no project")
    assert plane_projects.task_projects({"program": {"repo": "Homelab/homelab-iac"}}, config) == ["IAC", "HOMEL"], \
        "routed first, the program project while the item is not migrated"
    assert plane_projects.task_projects({"plane": "PSDK-4", "program": {"repo": "homelab-iac"}}, config) == ["PSDK"]
    # program.level is a program key; any other value is an error.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        shutil.copytree(FIXTURE / "milestones", root / "milestones")
        write_task(root, "TASK-1", program={"repo": "homelab-iac", "stage": "planned", "level": "program"}, status="planned")
        write_task(root, "TASK-2", program={"repo": "homelab-iac", "stage": "planned", "level": "team"}, status="planned")
        write_task(root, "TASK-3", status="planned", program={
            "repo": "homelab-iac", "stage": "planned", "authorization": "needs the operator: a firewall change"})
        write_task(root, "TASK-4", status="completed", program={
            "repo": "homelab-iac", "stage": "done", "authorization": "required: LIVE_CHANGE"})
        document, errors = ps.build(root, harness_clean=True)
        assert errors == ["TASK-2: program.level 'team' not in ['program', 'repository']"], errors
        items = {i["external_id"]: i for i in document["items"]}
        assert items["TASK-1"]["project"] == "HOMEL" and items["TASK-3"]["project"] == "IAC"
        assert "approval:operator" in items["TASK-3"]["labels"], "an open task waiting for the operator"
        assert "approval:operator" not in items["TASK-4"]["labels"] and "approval:operator" not in items["TASK-1"]["labels"]
    # split: a module per milestone in the program project, a repository project the modules of its items; a
    # dependency across projects is a crossing; an item that exists elsewhere stays there until migrated.
    document, _ = ps.build(FIXTURE, harness_clean=True)
    parts, crossing = ps.split(document, config)
    assert list(parts)[0] == "HOMEL" and set(parts) == set(config["projects"]), "every configured project gets a document"
    assert len(parts["HOMEL"]["modules"]) == 3 and [i["external_id"] for i in parts["HOMEL"]["items"]] == ["TASK-901", "TASK-903", "TASK-905"]
    iac_modules = {m["name"] for m in parts["IAC"]["modules"]}
    assert iac_modules == {m for i in parts["IAC"]["items"] for m in i["modules"]} and iac_modules
    assert parts["SSDK"] == {"states": document["states"], "modules": [], "items": []}
    assert {"external_id": "TASK-901", "item_project": "HOMEL", "blocked_by": "TASK-902", "project": "IAC"} in crossing
    held, _ = ps.split(document, config, {"TASK-907": "HOMEL"})
    assert "TASK-907" in [i["external_id"] for i in held["HOMEL"]["items"]]
    assert "TASK-907" not in [i["external_id"] for i in held["IAC"]["items"]]
    stay, awaiting, kept = ps.locations({"HOMEL": [{"external_id": "TASK-907", "state": "Ready"},
                                                   {"external_id": "TASK-908", "state": "Ready"},
                                                   {"external_id": "TASK-909", "state": "Done"}],
                                         "IAC": [{"external_id": "TASK-908", "state": "Ready"}]}, document)
    assert stay == {"TASK-907": "HOMEL", "TASK-909": "HOMEL"}, "only in the program project: it stays there"
    assert awaiting == [{"external_id": "TASK-907", "from": "HOMEL", "to": "IAC", "created": False},
                        {"external_id": "TASK-908", "from": "HOMEL", "to": "IAC", "created": True}], awaiting
    assert kept == [{"external_id": "TASK-909", "project": "HOMEL", "state": "Done"}], "finished work is never moved"
    # A retired copy in a project: nothing is created there (retired_here), the dependency on it is dropped.
    parts, _ = ps.split(document, config)
    refused = ps.drop_retired(parts, {"IAC": []}, {"IAC": {"TASK-902": {"ref": "IAC-9"}}})
    assert [r["external_id"] for r in refused] == ["TASK-902"] and refused[0]["retired"] == "IAC-9"
    assert "TASK-902" not in [i["external_id"] for i in parts["IAC"]["items"]]
    assert not [i for i in parts["IAC"]["items"] if "TASK-902" in i["blocked_by"]]
    parts, _ = ps.split(document, config)
    assert ps.drop_retired(parts, {"IAC": [{"external_id": "TASK-902"}]}, {"IAC": {"TASK-902": {"ref": "IAC-9"}}}) == [], \
        "a live copy beside a retired one is managed (a reactivated item)"
    # routing: program (the rollback) sends every task to the program project; the repository project comes second.
    flipped = {**config, "routing": "program"}
    assert plane_projects.task_projects({"program": {"repo": "homelab-iac"}}, flipped) == ["HOMEL", "IAC"]
    assert plane_projects.task_projects({"program": {"repo": "homelab-iac"}}, config) == ["IAC", "HOMEL"]
    assert plane_projects.problems({**config, "routing": "sideways"}) and plane_projects.problems({**config, "adopt": ["HOMEL"]})
    assert plane_projects.problems({**config, "adopt": ["IAC"]}) == []


def test_cutover_switch():
    """TASK-097: services/plane/projects.yaml `writes: disabled` turns every Plane-writing target off (a refusal naming
    the cutover, nothing sent, nothing queued) and the plans into a 'disabled' line; plane-export still reads. The
    committed file has exactly one `writes:` line, enabled before the cutover and disabled from its commit on (the one
    line the cutover commit changes, and its revert the rollback's): this test passes on both sides of it, and the
    refusal agrees with the committed value. The other test worlds write whichever value it is (plane_writes)."""
    plane_projects = ps.plane_projects
    committed_path = ROOT / "services/plane/projects.yaml"
    committed = committed_path.read_text()
    values = re.findall(r"^writes:[ \t]*(\S*)[ \t]*$", committed, re.M)
    assert len(values) == 1 and values[0] in ("enabled", "disabled"), f"exactly one writes: line, enabled or disabled: {values}"
    refusal = plane_projects.writes_refusal(plane_projects.load(committed_path))
    assert (refusal == plane_projects.CUTOVER) if values[0] == "disabled" else refusal is None, (values, refusal)
    assert plane_projects.problems({**plane_projects.load(committed_path), "writes": "off"}), "only enabled or disabled"
    assert plane_projects.writes_refusal() is None, "this process reads the enabled copy (tests/fixtures/plane_writes.py)"
    # Review round 2, finding 1: the runbook's step 7 message to a session kept across the cutover carries the worker
    # rules' block verbatim (its clone predates the flip: the message retires the Plane worker commands).
    rules = (ROOT / "docs/guides/agent-worker-rules.md").read_text()
    block = rules.split("```text\n", 1)[1].split("\n```\n", 1)[0]
    runbook = (ROOT / "docs/guides/openproject-cutover-runbook.md").read_text()
    step7 = runbook.split("### 7. ", 1)[1].split("### 8. ", 1)[0]
    assert block in step7 and "The Plane worker commands are retired" in step7, "runbook step 7: the worker rules verbatim"
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        log, secrets = fake_secrets(tmp)
        config = tmp / "projects.yaml"
        config.write_text(re.sub(r"^writes:.*$", "writes: disabled", committed, flags=re.M))
        store, report, state = tmp / "store.json", tmp / "report.json", tmp / "state"
        env = {"PATH": "/usr/bin:/bin", "HOME": directory, "PYTHONPATH": str(FAKE_SDK), "FAKE_PLANE_STORE": str(store),
               "PLANE_SYNC_HARNESS": "true", "PLANE_PROJECTS_CONFIG": str(config), "PLANE_SYNC_DIR": str(state),
               "WINDMILL_URL": "https://127.0.0.1:9", "WINDMILL_TOKEN": "placeholder-windmill-token"}

        def run(*args):
            log.write_text("")
            return subprocess.run(["make", "--no-print-directory", "-s", f"DOKU_SECRETS={secrets}", f"PLANE_SYNC_REPORT={report}",
                                   f"PLANE_SYNC_LOCK={tmp / 'lock'}", "PLANE_SYNC_LOCK_WAIT=0", *args],
                                  cwd=ROOT, capture_output=True, text=True, env=env)

        cutover = "since the cutover to OpenProject (TASK-097, ADR-030)"
        for target in ("plane-sync-plan", "plane-migrate-plan"):
            result = run(target)
            assert result.returncode == 0, (target, result.stderr)
            assert json.loads(result.stdout)["mode"] == "disabled", (target, result.stdout)
            assert "disabled: Plane takes no writes " + cutover in result.stderr, (target, result.stderr)
            assert "nothing read, nothing written" in result.stderr.splitlines()[-1], (target, result.stderr)
        for target in ("plane-sync-apply PLANE_SYNC_APPROVED=yes", "plane-migrate-apply PLANE_MIGRATE_APPROVED=yes",
                       "plane-broker", "plane-views-apply PLANE_VIEWS_APPROVED=yes"):
            result = run(*target.split())
            assert result.returncode != 0 and cutover in result.stderr, (target, result.returncode, result.stderr)
        for argv in (["assign", "TASK-001", "--agent", "w1"], ["release", "TASK-001", "--agent", "w1"], ["replay"],
                     ["refresh", "w1"], ["promote", "IAC-1"], ["--dry-run", "done", "TASK-001"]):
            result = subprocess.run([sys.executable, str(ROOT / "scripts/plane-task.py"), "--secrets", str(secrets), *argv],
                                    capture_output=True, text=True, env=env)
            assert result.returncode == 3 and "REFUSED " in result.stderr, (argv, result.returncode, result.stderr)
            assert cutover in result.stderr and "nothing queued" in result.stderr, (argv, result.stderr)
        result = subprocess.run([sys.executable, str(ROOT / "scripts/plane_web.py"), "pages", "--apply", "--pages", str(tmp)],
                                capture_output=True, text=True, env=env)
        assert result.returncode == 2 and cutover in result.stderr, result.stderr
        assert not store.exists() and not report.exists() and not (state / "pending.jsonl").exists(), \
            "nothing reached the fake Plane, no report, nothing queued for a replay"
        # Reads keep working: the export (history).
        out = tmp / "export"
        result = subprocess.run([sys.executable, str(ROOT / "scripts/plane-export.py"), "--out", str(out)],
                                capture_output=True, text=True, env={**env, "PLANE_API_KEY": PLACEHOLDER})
        assert result.returncode == 0 and "work item(s)" in result.stderr, result.stderr
        assert len(list(out.glob("plane-export-*.json"))) == 1


def main():
    for test in (test_package_pin, test_targets_and_policy, test_state_table, test_fixture, test_content, test_renderer, test_verify, test_real_tasks, test_errors,
                 test_routing, test_schedule_check, test_make_targets, test_ci, test_cutover_switch):
        test()
    document = ps.build(ROOT, harness_clean=True)[0]
    print(f"PASS: plane-sync ({ps.summary(document)}); state table and lifecycle; fixture byte-identical twice; Make gate, "
          "schedule guard, lock, fixed targets and key-only-in-environment hold")


if __name__ == "__main__":
    main()
