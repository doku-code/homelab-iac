#!/usr/bin/env python3
"""Offline: the migration of the task records into OpenProject (TASK-095, docs/guides/openproject-migration.md).

- the renderer on this repository's real task records (GitHub-flavoured Markdown: tables, task lists and code kept,
  links pinned to the commit, the wiki link) and the publication filter of the wiki export on a small Git
  repository (untracked, private, credential-like, a link into .local/);
- plan (dry run: nothing written, the manifest), apply against the fake API after openproject-structure.py apply
  (every record once, relations, versions, labels, comments as quoted notes, attachments with SHA-256, closed
  milestones' versions closed), idempotence, resume from a checkpoint, a duplicate identifier, conflicts with the
  Plane export, an item only in Plane, a checksum mismatch, a 5xx refused, and the verify report (0, 2, 1);
- no token, description or comment text in the output; Make, CI and offline lists.
No network, no listener, no installed harness: runs with PATH=/usr/bin:/bin.
"""
import copy
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends (TASK-112)
import reaper  # noqa: E402 - make and what its recipe started end with the run, a timeout included (TASK-122)

scratch.install(Path(__file__).stem)
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(1, str(ROOT / "tests/fixtures/openproject"))
sys.path.insert(2, str(ROOT / "tests/fixtures/fake-doku-plane"))  # doku-plane's Markdown, for the description check
import fake_openproject  # noqa: E402
import text_guard  # noqa: E402
import openproject_api as op  # noqa: E402
import openproject_config as oc  # noqa: E402
import plane_content  # noqa: E402
import plane_description  # noqa: E402
import yaml  # noqa: E402

# Speed, not behaviour: every plan, apply and verify reads the same unchanged repository again (front matter of each
# task record, the document index, each task inside plane_description.verify): parsing that YAML was 70 % of the
# suite (cProfile: 141,467 yaml.safe_load calls for 133 runs). Within this test process a text parses once; each
# caller gets its own deep copy, and a text that does not parse raises every time.
_YAML_PARSED: dict[str, object] = {}
_safe_load = yaml.safe_load


def _memo_safe_load(stream):
    if not isinstance(stream, str):
        return _safe_load(stream)
    if stream not in _YAML_PARSED:
        _YAML_PARSED[stream] = _safe_load(stream)
    return copy.deepcopy(_YAML_PARSED[stream])


yaml.safe_load = _memo_safe_load

TOKEN = "PLACEHOLDER-OPENPROJECT-TOKEN-0123456789"
MIGRATION_TOKEN = "PLACEHOLDER-MIGRATION-TOKEN-0123456789"
URL = "https://openproject.example.invalid"
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mig = load("openproject_migrate", ROOT / "scripts/openproject-migrate.py")


# Speed, not behaviour (cProfile, after the YAML memo above): the rest went to rendering the same unchanged task
# records again for every plan, apply and verify (render_records, and plane_description.verify re-rendering each of
# the Plane descriptions, one per program record). Both are memoised in this test process by their exact inputs: the checkout's root, the
# path, modification time and size of every file under tasks/, milestones/ and docs/ (a change to any is a miss),
# the commit and configuration, and for a verdict the description's HTML and task id. Callers get copies.
def _tree_state(root: Path) -> str:
    entries = []
    for folder in ("tasks", "milestones", "docs"):
        for path in sorted((Path(root) / folder).rglob("*")) if (Path(root) / folder).is_dir() else []:
            stat = path.stat()
            entries.append(f"{path}:{stat.st_mtime_ns}:{stat.st_size}")
    return hashlib.sha256("\n".join(entries).encode()).hexdigest()


_render_records, _description_checker = mig.render_records, mig.description_checker
_RECORDS_MEMO: dict[tuple, list] = {}
_VERDICTS: dict[tuple, dict] = {}


def _memo_render_records(root, config, commit):
    key = (str(root), _tree_state(root), commit, repr(config))
    if key not in _RECORDS_MEMO:
        _RECORDS_MEMO[key] = _render_records(root, config, commit)
    return copy.deepcopy(_RECORDS_MEMO[key])


def _memo_description_checker(root):
    state, check = _tree_state(root), []

    def verdict(html_text, task_id):
        key = (str(root), state, html_text, task_id)
        if key not in _VERDICTS:
            if not check:
                check.append(_description_checker(root))
            _VERDICTS[key] = check[0](html_text, task_id)
        return dict(_VERDICTS[key])
    return verdict


mig.render_records, mig.description_checker = _memo_render_records, _memo_description_checker
ops = load("openproject_structure", ROOT / "scripts/openproject-structure.py")
RECORDS = mig.render_records(ROOT, oc.load(), COMMIT)


def client(fake):
    return text_guard.GuardedClient(URL, token_env=op.MIGRATION_TOKEN_ENV, transport=fake, token=MIGRATION_TOKEN, sleep=lambda s: None)


def admin_client(fake):
    return text_guard.GuardedClient(URL, token_env=op.ADMIN_TOKEN_ENV, transport=fake, token=TOKEN, sleep=lambda s: None)


def structured(prefix=None):
    """A fake instance after the administration steps and openproject-structure.py apply."""
    fake = fake_openproject.Fake(token=TOKEN)
    fake.seed_standard()
    fake.seed_structure(oc.load())
    argv = ["apply"] + (["--prefix", prefix] if prefix else [])
    assert ops.main(argv, client=admin_client(fake), out=io.StringIO()) == 0
    fake.token_for(MIGRATION_TOKEN, "dokulab-migration")  # the user structure apply created, not an administrator
    return fake


def sync_report(**counts):
    """plane-sync's dry-run report as `make plane-sync-plan` writes it (the fields the migration reads)."""
    return {"mode": "dry-run", "ownership": "git", "harness_clean": True, "items": 60,
            "source_commit": {"commit": COMMIT, "why": "test"}, "stale_labels": [],
            "generated_at": "2026-12-05T12:05:00Z",   # after the fixture export (12:00), before any test runs
            "plane": {"host": "plane.example.invalid", "workspace": "homelab-iac", "project": "HOMEL", "projects": ["HOMEL"]},
            **{k: [{"kind": "x"}] * counts.get(k, 0) for k in ("operations", "drift", "conflicts", "failed")}}


WORLDS: list = []   # every World of the running test: main() requires each fake's `ignored` empty afterwards
# The tests that provoke a dropped field on purpose and assert it themselves.
EXPECTS_DROPS = {"test_ignored_field_stops", "test_fake_is_strict"}


class World:
    def __init__(self, prefix=None):
        WORLDS.append(self)
        self.fake = structured(prefix)
        self.tmp = Path(tempfile.mkdtemp())
        self.local = self.tmp / "local"
        self.git_copy = self.tmp / "mapping.yaml"
        self.decisions = self.tmp / "migration-decisions.yaml"   # absent unless a test writes it
        self.prefix = prefix
        self.export = plane_export(tmp=self.tmp)
        self.sync_report = self.tmp / "plane-sync-report.json"   # make plane-sync-plan, no drift, at COMMIT
        self.sync_report.write_text(json.dumps(sync_report()))

    def run(self, *argv, export=True):
        """The tool as `make` runs it: the export is given unless the test says otherwise."""
        out = io.StringIO()
        argv = list(argv) + (["--prefix", self.prefix] if self.prefix else [])
        if export and "--export" not in argv and "--no-plane-export" not in argv:
            argv += ["--export", str(self.export)]
        if not self.prefix and "--plane-sync-report" not in argv:
            argv += ["--plane-sync-report", str(self.sync_report)]
        code = mig.main(argv, client=client(self.fake), root=ROOT, local=self.local, git_copy=self.git_copy,
                        commit=COMMIT, decisions=self.decisions, out=out)
        return code, out.getvalue()

    def counted(self, count):
        return {"count": count, "export_sha256": hashlib.sha256(self.export.read_bytes()).hexdigest(), "counted_by": "test",
                "counted_on": "2026-12-05"}

    def plan(self, *argv, attachments=0, choose=None, export=True):
        """Plan, record a decision for every line it prints (the first allowed choice, or choose[field] =
        choice or (choice, target)), and plan again: what the lead does after reviewing the lines."""
        scope = self.local / (self.prefix.rstrip("-") if self.prefix else "real")
        self.decisions.write_text(yaml.safe_dump({"format": mig.DECISIONS_FORMAT, "attachments": self.counted(attachments),
                                                  "decisions": []}))
        todo = scope / "decisions-todo.yaml"
        if todo.exists():
            todo.unlink()
        code, out = self.run("plan", *argv, export=export)
        assert code == 0, out
        entries = yaml.safe_load(todo.read_text()) if todo.exists() else []
        for entry in entries:
            pick = (choose or {}).get(entry["field"]) or entry["choose"].split(" | ")[0]
            entry["choose"], target = (pick, None) if isinstance(pick, str) else pick
            if target:
                entry["target"] = target
            entry.update(reason="test decision", date="2026-12-05", by="test")
        self.decisions.write_text(yaml.safe_dump({"format": mig.DECISIONS_FORMAT, "attachments": self.counted(attachments),
                                                  "decisions": entries}))
        code, out = self.run("plan", *argv, export=export)
        assert code == 0 and "UNDECIDED" not in out and "PROBLEM" not in out, out
        return code, out

    def writes(self):
        return [(m, url) for m, url, _ in self.fake.log if m != "GET"]

    def wp(self, task_id):
        return next(w for w in self.fake.work_packages.values() if w.get(self.field("Task identifier")) == task_id)

    def field(self, name):
        return next(f"customField{cid}" for cid, f in self.fake.custom_fields.items() if f["name"] == name)


_SYNCED: dict[str, str] = {}


def synced_html(task_id: str) -> str:
    """A description exactly as plane-sync writes it for this record now (its own build and rendering), so the
    migration's recomputed check (plane_description.verify) holds for an unedited item."""
    if not _SYNCED:
        import plane_api

        ps = load("plane_sync", ROOT / "scripts/plane-sync.py")
        document, errors = ps.build(ROOT, harness_clean=True)
        assert errors == [], errors
        _SYNCED.update({i["external_id"]: plane_api.render_description(i["description"], i["metadata"])
                        for i in document["items"]})
    return _SYNCED[task_id]


def plane_export(records=RECORDS, tmp=None) -> Path:
    """A homelab-iac-plane-export/2 file consistent with Git: one item per program record, the blocked-by
    relations between program records, one comment (as on HOMEL-68)."""
    reverse = {}
    for state, statuses in mig.PLANE_STATES.items():
        for status in statuses:
            reverse.setdefault(status, state)
    priorities = {v: k for k, v in mig.PLANE_PRIORITIES.items()}
    program = [r for r in records if r["program"]]
    refs = {r["id"]: f"HOMEL-{n}" for n, r in enumerate(program, 1)}
    items = []
    approval = oc.load()["labels"]["approval"]
    for r in program:
        labels = [f"milestone:{r['milestone']}"] if r["milestone"] else []
        labels += [f"workstream/{r['workstream']}"] if r["workstream"] else []
        labels += [mig.APPROVAL_LABEL] if approval in r["labels"] else []
        labels += ["repo:homelab-iac"]
        relations = {"blocked_by": [refs[d] for d in r["depends_on"] if d in refs],
                     "blocking": [refs[o["id"]] for o in program if r["id"] in o["depends_on"]]}
        items.append({"ref": refs[r["id"]], "id": f"uuid-{r['id']}", "project": "HOMEL", "title": r["title"],
                      "state": reverse[r["status"]], "priority": priorities[r["harness_priority"]], "labels": sorted(labels),
                      "assignees": [], "external_source": mig.TASK_SOURCE, "external_id": r["id"],
                      "created_at": "2026-12-04T10:00:00Z", "updated_at": "2026-12-05T10:00:00Z",
                      "description_text": f"Task {r['id']}", "description_html": synced_html(r["id"]),
                      "comments": [], "relations": {k: v for k, v in relations.items() if v}})
    items[0]["comments"] = [{"author_id": "u-op", "author": "Operator", "at": "2026-12-05T10:00:00Z", "key": None,
                             "source": None, "text": "Please keep this & that\nsecond line"}]
    data = {"excluded": "Not included: archived work items …", "format": mig.EXPORT_FORMAT,
            "projects": {"HOMEL": "Program Management"}, "counts": {"HOMEL": len(items)}, "items": items,
            "exported_at": "2026-12-05T12:00:00+00:00"}
    path = Path(tmp or tempfile.mkdtemp()) / "plane-export-20261205T120000Z.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def attachments_manifest(task_id, tmp) -> Path:
    folder = Path(tmp) / "attachments"
    folder.mkdir(parents=True, exist_ok=True)
    content = b"synthetic attachment\n" * 10
    (folder / "evidence.txt").write_bytes(content)
    path = folder / "attachments.json"
    path.write_text(json.dumps({"format": mig.ATTACHMENTS_FORMAT, "attachments": [
        {"task": task_id, "file_name": "evidence.txt", "path": "evidence.txt", "sha256": hashlib.sha256(content).hexdigest()}]}))
    return path


# -- rendering -----------------------------------------------------------------------------------------------------
def test_renderer_on_real_records():
    assert len(RECORDS) == len(list((ROOT / "tasks").glob("TASK-*.md")))
    by_id = {r["id"]: r for r in RECORDS}
    tables = [r for r in RECORDS if re.search(r"^\|[ -:|]*-{3,}", r["description"], re.M)]
    assert len(tables) > 20, "tables are kept as tables"
    assert any(re.search(r"^\s*- \[[ xX]\] \S", r["description"], re.M) for r in RECORDS), "task lists are kept"
    assert not any("☐" in r["description"] or "↳" in r["description"] for r in RECORDS), "no Plane rewriting"
    non_empty = re.compile(r"^```[a-z]*\n(?!```)[^\n]*\S", re.M)  # an empty template block is dropped on purpose
    fenced = [r for r in RECORDS if non_empty.search((ROOT / r["path"]).read_text().split("\n---\n", 1)[-1])]
    assert fenced and all(non_empty.search(r["description"]) for r in fenced), "code blocks are kept"
    for record in RECORDS:
        d = record["description"]
        assert f"/src/commit/{COMMIT}/{record['path']}" in d, "the source pinned to the commit"
        assert "/.local/" not in d and ".local/" not in re.sub(r"`[^`]*`", "", "".join(re.findall(r"\]\(([^)]*)\)", d)))
        assert record["source"] == f"homelab-iac:{record['path']}@{COMMIT}"
    first = by_id["TASK-001"]["description"]
    assert "wiki.doku-lab.net/tasks/" not in first, "task records are not pages of the portal (TASK-111): Forgejo's link only"
    # every record whose file has acceptance criteria with text keeps them (counted from the files, not pinned; a
    # template's empty `- [ ]` section is not rendered)
    def has_criteria(path):
        body = path.read_text().split("\n---\n", 1)[-1]
        heading = mig.ACCEPTANCE.search(body)
        section = re.split(r"^#{1,3} ", body[heading.end():], maxsplit=1, flags=re.M)[0] if heading else ""
        return bool(re.search(r"\w", re.sub(r"^\s*[-*]\s*(\[[ xX]\])?", "", section, flags=re.M)))
    criteria = [p for p in sorted((ROOT / "tasks").glob("*.md")) if has_criteria(p)]
    assert criteria and sum(r["acceptance"] for r in RECORDS) == len(criteria)
    assert {r["status"] for r in RECORDS} >= {"Done", "Ready", "Backlog", "Integration / Operational Verification"}
    # the renderer's Plane mode is unchanged
    body = "## A\n\n| h | v |\n|---|---|\n| a | b |\n\n- [ ] open\n  - nested\n"
    plane = plane_content.body_markdown(body, "tasks/x.md", {"forgejo": "https://f.invalid/r", "wiki": None}, None)
    assert "**h**: a" in plane and "☐ open" in plane and "↳ nested" in plane
    gfm = plane_content.body_markdown(body, "tasks/x.md", {"forgejo": "https://f.invalid/r", "wiki": None}, None, gfm=True)
    assert "| a | b |" in gfm and "- [ ] open" in gfm and "  - nested" in gfm
    links = {"forgejo": "https://f.invalid/r", "wiki": None, "exclude": mig.hidden}
    text = plane_content.body_markdown("See [the plan](../.local/plan.json) and [doc](../docs/a.md).", "tasks/x.md", links, COMMIT, gfm=True)
    assert "See the plan and [doc](https://f.invalid/r/src/commit/" in text


def test_publication_filter():
    """The wiki export's rules on a small Git repository: untracked, private and credential-like records are withheld."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for folder in ("tasks", "milestones", "docs/architecture"):
            (root / folder).mkdir(parents=True)
        (root / "docs/architecture/dokulab-program.md").write_text((ROOT / "docs/architecture/dokulab-program.md").read_text())
        (root / "milestones/M001-x.md").write_text("---\nid: M001\ntitle: X\nstatus: completed\n---\n# X\n")
        head = "---\nid: {id}\ntitle: T {id}\nsummary: s\ntype: task\nstatus: completed\npriority: low\nmilestone: M001\n{extra}---\n"
        bodies = {
            "TASK-001": ("", "# T\n\n## Acceptance criteria\n\n- [x] done\n\n```\ncode | kept\n```\n\nSee [x](../.local/x.json).\n"),
            "TASK-002": ("visibility: private\n", "# T\n\nprivate text\n"),
            "TASK-003": ("", "# T\n\nAuthorization: Bearer " + "a" * 30 + "\n"),
        }
        for tid, (extra, body) in bodies.items():
            (root / f"tasks/{tid}-t.md").write_text(head.format(id=tid, extra=extra) + body)
        git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(git + ["init", "-q"], check=True)
        subprocess.run(git + ["add", "tasks/TASK-001-t.md", "tasks/TASK-002-t.md", "tasks/TASK-003-t.md", "milestones", "docs"], check=True)
        subprocess.run(git + ["commit", "-qm", "x"], check=True)
        (root / "tasks/TASK-004-t.md").write_text(head.format(id="TASK-004", extra="") + "# T\n\nuntracked\n")
        records = {r["id"]: r for r in mig.render_records(root, oc.load(), COMMIT)}
        assert records["TASK-001"]["withheld"] is None and "code | kept" in records["TASK-001"]["description"]
        assert "See x." in records["TASK-001"]["description"] and records["TASK-001"]["acceptance"]
        assert "private" in records["TASK-002"]["withheld"] and "private text" not in records["TASK-002"]["description"]
        assert "credential" in records["TASK-003"]["withheld"] and "Bearer" not in records["TASK-003"]["description"]
        assert "untracked" in records["TASK-004"]["withheld"] and "Content withheld" in records["TASK-004"]["description"]


# -- plan, apply, resume -------------------------------------------------------------------------------------------
def test_plan_is_a_dry_run():
    w = World()
    export = plane_export(tmp=w.tmp)
    before = len(w.writes())
    code, out = w.run("plan", "--export", str(export))
    assert code == 0, out
    assert len(w.writes()) == before, "plan writes nothing to OpenProject"
    program = sum(1 for r in RECORDS if r["program"])
    assert f"plan: {len(RECORDS)} record(s) ({program} with a program block, {len(RECORDS) - program} older)" in out, out
    assert f"plan: {len(RECORDS)} to create, 0 already in OpenProject" in out
    # The counts follow the task records of the checkout, read from the files themselves: every record file becomes a
    # work package and every depends_on entry of Git is kept, none is lost on the way to a relation.
    files = sorted((ROOT / "tasks").glob("*.md"))
    assert len(RECORDS) == len(files), "every record file in tasks/ is a work package"
    pairs = sum(len((yaml.safe_load(p.read_text().split("---\n", 2)[1]) or {}).get("depends_on") or []) for p in files)
    assert pairs and pairs == sum(len(r["raw_depends_on"]) for r in RECORDS) == sum(len(r["depends_on"]) for r in RECORDS), \
        "every pair of today's records is valid and kept"
    assert f"{pairs} blocked-by relation(s) ({pairs} depends_on entries in Git)" in out, "raw and kept counts: all kept"
    assert "CONFLICT" not in out, "the fixture export agrees with Git"
    losses = len(mig.PLANE_FACTS)
    assert out.count("UNSUPPORTED") == losses and out.count("[UNDECIDED]") == losses, out
    assert "PROBLEM    migration-decisions.yaml: attachments is required" in out
    manifest = json.loads((w.local / "real/manifest.json").read_text())
    assert manifest["format"] == mig.MANIFEST_FORMAT and manifest["identifiers"] == [r["id"] for r in RECORDS]
    assert manifest["source"]["export"]["comments"] == 1 and manifest["expected"][RECORDS[0]["id"]]["project"] == "homelab-iac"
    assert sum(manifest["source"]["by_status"].values()) == len(RECORDS)
    assert oct((w.local / "real/manifest.json").stat().st_mode & 0o777) == "0o600"


def test_apply_idempotent_and_verify():
    w = World()
    export = plane_export(tmp=w.tmp)
    first = next(r for r in RECORDS if r["program"])
    files = attachments_manifest(first["id"], w.tmp)
    w.plan("--export", str(export), "--attachments", str(files), attachments=1)
    code, out = w.run("apply", "--export", str(export), "--attachments", str(files))
    assert code == 0, out
    assert len(w.fake.work_packages) == len(RECORDS)
    # fields
    for record in RECORDS[:10] + RECORDS[-10:]:
        wp = w.wp(record["id"])
        assert wp["subject"] == record["title"] and wp["description"]["raw"] == mig.description_of(record, None if not record["program"] else
                                                                                               mig.cross_check(RECORDS, json.loads(export.read_text()), oc.load())[0].get(record["id"]))
        assert wp[w.field("Source reference")] == record["source"]
        status = next(s["name"] for s in w.fake.statuses.values() if str(s["id"]) == op.href_id(wp["_links"]["status"]))
        assert status == record["status"]
        assert "createdAt" not in wp, "history is off by default"
    # relations: one per depends_on pair
    assert len(w.fake.relations) == sum(len(r["depends_on"]) for r in RECORDS)
    # target versions: every record with a milestone holds its version as its one target version (18.0.1 has no
    # single `version`); the closed milestones' versions closed afterwards
    with_milestone = [r for r in RECORDS if r["milestone"]]
    version_id = {v["name"].split()[0]: str(v["id"]) for v in w.fake.versions.values()}
    assert all([op.href_id(x) for x in w.wp(r["id"])["_links"]["targetVersions"]] == [version_id[r["milestone"]]]
               for r in with_milestone)
    assert all(w.wp(r["id"])["_links"]["targetVersions"] == [] for r in RECORDS if not r["milestone"])
    assert all("version" not in wp["_links"] for wp in w.fake.work_packages.values())
    assert w.fake.ignored == [], f"the tool wrote a field OpenProject 18.0.1 does not know: {w.fake.ignored[:3]}"
    assert sum(1 for line in out.splitlines() if line.startswith("version    ")) == len(with_milestone)
    closed = {m["id"] for m in oc.milestone_records(ROOT) if m["status"] in ("completed", "cancelled")}
    assert {v["name"].split()[0] for v in w.fake.versions.values() if v["status"] == "closed"} == closed
    # labels
    labelled = [r for r in RECORDS if r["labels"]]
    assert labelled and all(len(w.wp(r["id"])["_links"].get("labels") or []) == len(r["labels"]) for r in labelled)
    # the comment: a quoted note naming author, time and source; posted by the migration, nobody impersonated
    notes = [a for a in w.fake.activities.values()]
    assert len(notes) == 1
    raw = notes[0]["comment"]["raw"]
    assert ("Imported comment** from Plane item HOMEL\\-1, written by Operator (Plane user u\\-op) on "
            "2026\\-12\\-05T10\\:00\\:00Z") in raw, raw
    assert "> Please keep this &amp; that\n> second line" in raw and raw.splitlines()[-1].startswith("`plane-comment:HOMEL-1:")
    assert set(notes[0]) == {"_type", "id", "_wp", "comment", "_links"}, "no author or time sent with the comment"
    assert notes[0]["_links"]["user"]["href"].endswith(f"/users/{w.fake.tokens[MIGRATION_TOKEN]}")
    # the attachment, checked
    assert [a["fileName"] for a in w.fake.attachments.values()] == ["evidence.txt"]
    # the mapping and its Git copy
    mapping = json.loads((w.local / "real/mapping.json").read_text())
    assert set(mapping["tasks"]) == {r["id"] for r in RECORDS} and mapping["runs"][-1]["finished"]
    entry = mapping["tasks"][first["id"]]
    assert entry["plane"] == "HOMEL-1" and entry["work_package"] == w.wp(first["id"])["id"] and entry["comments"] == 1
    copy_text = w.git_copy.read_text()
    assert f"  {first['id']}: {{plane: \"HOMEL-1\"" in copy_text and "last_run" not in copy_text
    # only documented API v3 paths, except the download link the API itself returns (downloadLocation)
    reduced = __import__("yaml").safe_load((ROOT / "tests/fixtures/openproject/api-v3-reduced.yml").read_text())["paths"]
    patterns = [("^" + re.sub(r"\\\{[a-z_]+\\\}", "[^/]+", re.escape(t)) + "$", set(m)) for t, m in reduced.items()]
    downloads = {a["_links"]["downloadLocation"]["href"] for a in w.fake.attachments.values()}
    for method, url, _ in w.fake.log:
        path = url.split(URL, 1)[1].split("?", 1)[0]
        assert path in downloads or any(re.match(rx, path) and method.lower() in ms for rx, ms in patterns), f"{method} {path}"
    # a second run: nothing written
    writes = len(w.writes())
    code, out2 = w.run("apply", "--export", str(export), "--attachments", str(files))
    assert code == 0 and "applied: 0 work package(s) created" in out2, out2
    assert len(w.writes()) == writes, w.writes()[writes:]
    # verify: equal, then differences, then an error
    code, out3 = w.run("verify", "--export", str(export), "--attachments", str(files))
    assert code == 0 and "verify: equal" in out3, out3
    wp = w.wp(RECORDS[5]["id"])
    wp["_links"]["status"] = {"href": f"/api/v3/statuses/{next(s['id'] for s in w.fake.statuses.values() if s['name'] == 'Cancelled')}"}
    wp["description"]["raw"] = "edited"
    removed = w.wp(RECORDS[6]["id"])
    del w.fake.work_packages[removed["id"]]
    code, out4 = w.run("verify", "--export", str(export), "--attachments", str(files))
    assert code == 2, out4
    assert f"DIFF       {RECORDS[6]['id']}: missing in OpenProject" in out4
    assert f"DIFF       {RECORDS[5]['id']}: status Cancelled (expected {RECORDS[5]['status']})" in out4
    assert "counts by status" in out4 and "source link" in out4
    if RECORDS[5]["acceptance"]:
        assert f"{RECORDS[5]['id']}: acceptance criteria missing" in out4
    empty = World()
    code, out5 = empty.run("verify")
    assert code == 1 and "run plan first" in out5
    for text in (out, out2, out3, out4):
        assert TOKEN not in text and "Please keep this" not in text
        assert RECORDS[0]["description"][:60] not in text


def test_resume_from_checkpoint():
    w = World()
    w.plan()
    code, out = w.run("apply", "--limit", "10")
    assert code == mig.EXIT_CHECKPOINT and "checkpoint: stopped after 10 creation(s)" in out
    assert len(w.fake.work_packages) == 10
    mapping = json.loads((w.local / "real/mapping.json").read_text())
    assert len(mapping["tasks"]) == 10 and mapping["runs"][-1]["stopped"]
    code, out = w.run("apply")
    assert code == 0, out
    ids = [wp[w.field("Task identifier")] for wp in w.fake.work_packages.values()]
    assert sorted(ids) == sorted(r["id"] for r in RECORDS) and len(ids) == len(set(ids)), "nothing created twice"
    assert f"applied: {len(RECORDS) - 10} work package(s) created" in out


def test_duplicates_conflicts_and_refusals():
    # a duplicate identifier is an error, nothing more written
    w = World()
    w.plan()
    assert w.run("apply", "--limit", "2")[0] == mig.EXIT_CHECKPOINT
    original = next(iter(w.fake.work_packages.values()))
    clone = copy.deepcopy(original)
    clone["id"] = 99999
    w.fake.work_packages[99999] = clone
    writes = len(w.writes())
    code, out = w.run("apply")
    assert code == 1 and "duplicate task identifiers" in out and len(w.writes()) == writes
    # a checksum mismatch after upload stops the run
    w = World()
    first = next(r for r in RECORDS if r["program"])
    files = attachments_manifest(first["id"], w.tmp)
    w.plan("--attachments", str(files), attachments=1)
    w.fake.corrupt_uploads = True
    code, out = w.run("apply", "--attachments", str(files))
    assert code == 1 and "checksum mismatch after upload" in out
    # a changed source file is refused before upload
    (w.tmp / "attachments/evidence.txt").write_bytes(b"changed")
    w.fake.corrupt_uploads = False
    code, out = w.run("apply", "--attachments", str(files))
    assert code == 1 and "does not match its manifest's sha256" in out
    # a persistent 5xx: the POST is never retried blindly; looked up, tried once more, then one line naming the record
    w = World()
    w.plan()
    w.fake.fail("POST", "/work_packages$", 503, 99)
    code, out = w.run("apply")
    last = out.strip().splitlines()[-1]
    assert code == 1 and last.startswith(f"error: {RECORDS[0]['id']} work package: not created after two uncertain attempts"), last
    assert "POST /api/v3/work_packages: 503" in last
    assert sum(1 for m, url, _ in w.fake.log if m == "POST" and url.split("?")[0].endswith("/work_packages")) == 2
    # before the structure exists: refused with the step to run
    bare = fake_openproject.Fake(token=TOKEN)
    bare.seed_standard()
    bare.token_for(MIGRATION_TOKEN, "dokulab-migration")
    out = io.StringIO()
    code = mig.main(["apply", "--export", str(w.export), "--plane-sync-report", str(w.sync_report)], client=client(bare), root=ROOT, local=w.local, git_copy=None,
                    commit=COMMIT, decisions=w.decisions, out=out)
    assert code == 1 and "make openproject-structure-apply" in out.getvalue()


def test_decisions():
    """Every Plane-originated difference or Plane-only object blocks until a matching decision; Git wins with the
    Plane value kept as a note; a value that changed since voids the decision; Plane never wins by decision."""
    w = World()
    data = json.loads(w.export.read_text())
    items = data["items"]
    ids = [i["external_id"] for i in items]
    items[1]["title"] = "Renamed in Plane"
    items[2]["priority"] = "urgent" if items[2]["priority"] != "urgent" else "low"
    items[3]["relations"].setdefault("blocked_by", []).append(items[4]["ref"])
    items[4]["relations"].setdefault("blocking", []).append(items[3]["ref"])  # Plane shows both sides
    items[5]["labels"] = sorted(items[5]["labels"] + ["agent:worker-3"])
    items[6]["assignees"] = [{"id": "u-9", "name": "Worker Three"}]
    items[7]["relations"]["relates_to"] = [items[8]["ref"]]
    edited = synced_html(ids[8]).replace("</p>", " Edited by a person in Plane</p>", 1)
    items[8]["description_html"], items[8]["description_text"] = edited, "Edited by a person in Plane"
    items.append({**items[0], "ref": "IAC-7", "id": "u7", "external_source": None, "external_id": None,
                  "title": "Filed in Plane", "comments": [{"author_id": "u-op", "author": "Operator",
                                                           "at": "2026-12-05T11:00:00Z", "key": None, "source": None,
                                                           "text": "only here"}]})
    items.append({**items[9], "ref": "HOMEL-900", "id": "u900", "external_source": f"{mig.TASK_SOURCE}:moved",
                  "comments": [{"author_id": "u-op", "author": "Operator", "at": "2026-12-01T09:00:00Z", "key": None,
                                "source": None, "text": "said before the move"}]})
    items.append({**items[10], "ref": "HOMEL-901", "id": "u901", "comments": []})  # a second item for one task
    w.export.write_text(json.dumps(data))
    code, out = w.run("plan")
    assert code == 0
    for text in (f"CONFLICT    {ids[1]}: title differs (Plane 'Renamed in Plane'", f"CONFLICT    {ids[2]}: priority differs",
                 f"CONFLICT    {ids[3]}: blocked_by differs", f"CONFLICT    {ids[4]}: blocking differs",
                 f"CONFLICT    {ids[5]}: label agent:worker-3 differs", f"CONFLICT    {ids[6]}: assignees differs",
                 f"CONFLICT    {ids[7]}: relation relates_to differs", f"CONFLICT    {ids[8]}: description edited in Plane",
                 "UNSUPPORTED IAC-7: exists only in Plane ('Filed in Plane')",
                 f"UNSUPPORTED HOMEL-900: a retired copy of {ids[9]} (moved, TASK-056) with 1 comment(s)",
                 f"UNSUPPORTED HOMEL-901: a second Plane item for {ids[10]}"):
        assert any(line.startswith(text) and line.endswith("[UNDECIDED]") for line in out.splitlines()), (text, out)
    todo = yaml.safe_load((w.local / "real/decisions-todo.yaml").read_text())
    assert {e["field"] for e in todo} >= {"title", "priority", "description", "plane-only item", "moved copy", "second item"}
    writes = len(w.writes())
    code, out = w.run("apply")
    assert code == 1 and "refused:" in out and "undecided line(s)" in out and len(w.writes()) == writes
    # decided: Git wins on the fields, the Plane-only item is kept as a note on a named work package
    target = ids[0]
    w.plan(choose={"plane-only item": ("note", target), "moved copy": ("note", ids[9]), "second item": "exclude"})
    code, out = w.run("apply")
    assert code == 0, out
    assert w.wp(ids[1])["subject"] != "Renamed in Plane", "Git's value is written"

    def notes(task_id):
        wp = w.wp(task_id)
        return [a["comment"]["raw"] for a in w.fake.activities.values() if a["_wp"] == wp["id"]]
    title_note = next(n for n in notes(ids[1]) if "Plane value not migrated" in n)
    assert "> Renamed in Plane" in title_note and "Decided 2026\\-12\\-05 by test: test decision" in title_note
    assert title_note.rstrip().endswith("`") and title_note.splitlines()[-1].startswith(f"`plane-decision:{ids[1]}:")
    assert any("> Edited by a person in Plane" in n for n in notes(ids[8]))
    assert any("> agent\\:worker\\-3" in n for n in notes(ids[5]))
    kept = next(n for n in notes(target) if "Plane item kept as a note" in n)
    assert "> Plane item IAC\\-7\\: Filed in Plane" in kept and "> only here" in kept
    assert any("said before the move" in n for n in notes(ids[9]))
    writes = len(w.writes())
    assert w.run("apply")[0] == 0 and len(w.writes()) == writes, "notes are written once"
    code, out = w.run("verify")
    assert code == 0 and "2 item(s) kept as notes" in out and "1 excluded" in out, out
    # a value that changed since the decision voids it: the line blocks again, the entry is reported unused
    items[1]["title"] = "Renamed again"
    w.export.write_text(json.dumps(data))
    code, out = w.run("plan")
    assert any(line.startswith(f"CONFLICT    {ids[1]}: title differs (Plane 'Renamed again'") and "UNDECIDED" in line
               for line in out.splitlines())
    assert f"UNUSED     decision {ids[1]} / title" in out
    # the decisions file is checked: no Plane-wins choice, a note needs its target, the attachment count must agree
    decisions = yaml.safe_load(w.decisions.read_text())
    decisions["decisions"][0]["choose"] = "plane"
    decisions["decisions"][1]["choose"] = "note"
    decisions["decisions"][1].pop("target", None)
    stale = dict(decisions["attachments"])
    decisions["attachments"] = w.counted(2)
    w.decisions.write_text(yaml.safe_dump(decisions))
    code, out = w.run("plan")
    assert "Plane never wins by decision" in out and "note needs target" in out
    assert "PROBLEM    the attachments manifest holds 0 file(s), Plane held 2" in out
    # a count made with another export is refused, and the file needs who and when
    decisions["attachments"] = stale
    w.decisions.write_text(yaml.safe_dump(decisions))
    code, out = w.run("plan")
    assert "the attachments were counted with export" in out and "count again for this export" in out
    decisions["attachments"] = {"count": 0}
    w.decisions.write_text(yaml.safe_dump(decisions))
    code, out = w.run("plan")
    assert "attachments needs count (a number), export_sha256" in out
    # Before the cutover the committed file holds no count; from the cutover (TASK-097, 2026-12-08) it holds the one
    # counted with the final export, complete: never a placeholder or a count without its export, who and when.
    committed = yaml.safe_load((ROOT / "services/openproject/migration-decisions.yaml").read_text())["attachments"]
    assert committed is None or (
        isinstance(committed.get("count"), int) and re.fullmatch(r"[0-9a-f]{64}", str(committed.get("export_sha256")))
        and committed.get("counted_by") and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(committed.get("counted_on")))
    ), "the committed file holds no count, or the complete one of the final export"
    assert w.run("apply")[0] == 1
    # nothing of a Plane value or comment appears in the output
    assert "only here" not in out and "Edited by a person" not in out


def test_verify_depth():
    """verify checks every field the migration wrote, relations missing and extra, attachments by count and
    checksum, decision notes, a missing version, and the manifest against the export's own counts."""
    w = World()
    first = next(r for r in RECORDS if r["program"])
    files = attachments_manifest(first["id"], w.tmp)
    w.plan("--attachments", str(files), attachments=1)
    assert w.run("apply", "--attachments", str(files))[0] == 0
    code, out = w.run("verify", "--attachments", str(files))
    items = sum(1 for r in RECORDS if r["program"])   # the fixture export: one item per program record
    assert code == 0 and "verify: equal" in out and \
        f"export {items} item(s), 1 comment(s): {items} items and 1 comments imported" in out, out
    blocked = next(r for r in RECORDS if r["depends_on"])
    free = [r for r in RECORDS if not r["depends_on"] and r["id"] != first["id"]]
    milestone = next(r for r in RECORDS if r["milestone"])
    w.wp(free[0]["id"])["subject"] = "Renamed by hand"
    other_type = next(t["id"] for t in w.fake.types.values() if t["name"] != free[1]["type"])
    w.wp(free[1]["id"])["_links"]["type"] = {"href": f"/api/v3/types/{other_type}"}
    wp_blocked, wp_dep = w.wp(blocked["id"]), w.wp(blocked["depends_on"][0])
    for rid, rel in list(w.fake.relations.items()):
        ends = {op.href_id(rel["_links"]["from"]), op.href_id(rel["_links"]["to"])}
        if ends == {str(wp_blocked["id"]), str(wp_dep["id"])}:
            del w.fake.relations[rid]
    a, b = w.wp(free[2]["id"]), w.wp(free[3]["id"])
    w.fake.relations[900001] = {"_type": "Relation", "id": 900001, "type": "blocked",
                                "_links": {"from": {"href": f"/api/v3/work_packages/{a['id']}"},
                                           "to": {"href": f"/api/v3/work_packages/{b['id']}"}}}
    w.fake.relations[900002] = {"_type": "Relation", "id": 900002, "type": "relates",
                                "_links": {"from": {"href": f"/api/v3/work_packages/{a['id']}"},
                                           "to": {"href": f"/api/v3/work_packages/{b['id']}"}}}
    next(iter(w.fake.attachments.values()))["_content"] = b"replaced"
    w.fake.activities.clear()
    gone = next(k for k, v in w.fake.versions.items() if v["name"].split()[0] == milestone["milestone"])
    del w.fake.versions[gone]
    code, out = w.run("verify", "--attachments", str(files))
    assert code == 2, out
    for text in (f"{free[0]['id']}: title differs from the manifest's", f"{free[1]['id']}: type ",
                 f"{blocked['id']}: not blocked by {blocked['depends_on'][0]}",
                 f"{free[2]['id']}: blocked by {free[3]['id']} (not in Git)",
                 f"{free[2]['id']}: relation relates with {free[3]['id']} (not in Git)",
                 f"{first['id']}: attachment checksums differ", f"{first['id']}: 0 imported comment(s) (expected 1)",
                 f"{milestone['id']}: version {milestone['milestone']} does not exist in OpenProject",
                 "export: 1 comment(s) to import, 0 in OpenProject"):
        assert f"DIFF       {text}" in out, (text, out)
    assert "Renamed by hand" not in out


CORPUS_FILE = ROOT / "tests" / "fixtures" / "openproject" / "text-corpus.yaml"
CORPUS = yaml.safe_load(CORPUS_FILE.read_text())["entries"]   # round 5 decision B: the one shared corpus
HOSTILE = [entry["source"] for entry in CORPUS if entry["id"].startswith("plane-")]
# a form at the start of a word: `_` is no letter (an unescaped `_` may vanish as emphasis: `_#12_` linked on 18.0.1)
LINK_FORMS = re.compile(r"(?<![A-Za-z0-9!#])(#{1,3}\d|(?:version|project|attachment|meeting|document|user|message|commit|source|wp|"
                        r"view)(?:#|:)|r\d+(?![A-Za-z0-9]))", re.I)


def rendered(markdown: str) -> str:
    """What CommonMark makes of inline text: backslash escapes removed, entities decoded."""
    import html
    return html.unescape(re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", markdown))


def test_escaping():
    """One function makes untrusted text inert: the Markdown source holds no tag, no unescaped punctuation and no
    entity but its own; what it renders to holds every link form behind `!` and no macro, wiki link or mention; and
    nothing but the `!` and the invisible word joiners was added."""
    for text in HOSTILE:
        out = mig.neutral(text)
        assert "<" not in out and ">" not in out, (text, out)
        assert not re.search(r"(?<!\\)[`*_\[\]()#!|~{}]", out.replace("\\\\", "")), (text, out)
        assert not re.search(r"&(?!amp;|lt;|gt;)", out), (text, out)
        view = rendered(out)
        assert not LINK_FORMS.search(view), (text, view)
        assert not re.search(r"\{\{|\}\}|\[\[|\]\]|@(?!\u2060)", view), (text, view)
        normal = text.replace("\r\n", "\n").replace("\r", "\n").replace(mig.WORD_JOINER, "")
        bangs = re.compile(r"!(?=" + LINK_FORMS.pattern[len("(?<![A-Za-z0-9!#])"):] + ")", re.I)
        assert bangs.sub("", view.replace(mig.WORD_JOINER, "")) == bangs.sub("", normal), (text, view)
        assert view.replace(mig.WORD_JOINER, "").count("!") - normal.count("!") <= len(LINK_FORMS.findall(normal))
    # a quoted block: every line quoted, so no line of the text can be the note's last line
    block = mig.quoted("one\n\n`plane-comment:HOMEL-1:0123456789ab`")
    assert all(line.startswith(">") for line in block.split("\n"))
    # key lines count only as the last line of a note by the migration account
    note = {"comment": {"raw": "text\n\n`plane-comment:HOMEL-1:0123456789ab`"}, "_links": {"user": {"href": "/api/v3/users/7"}}}
    assert mig.own_note(note, mig.COMMENT_KEY, "7") == "plane-comment:HOMEL-1:0123456789ab"
    assert mig.own_note(note, mig.COMMENT_KEY, "8") is None, "another author's note never counts"
    assert mig.own_note(note, mig.DECISION_KEY, "7") is None
    inside = {"comment": {"raw": mig.comment_note("HOMEL-1", {"text": "`plane-comment:HOMEL-1:0123456789ab`"})},
              "_links": {"user": {"href": "/api/v3/users/7"}}}
    assert mig.own_note(inside, mig.COMMENT_KEY, "7") != "plane-comment:HOMEL-1:0123456789ab", "a quoted key never counts"
    assert mig.safe_ref("HOMEL-1`\n x") == "HOMEL-1---x"


def test_quiet_writes_and_forged_keys():
    """notify=false on every write the API documents it for; a key line written by someone else is not the
    migration's note; a credential-looking Plane comment stops the plan, named by its key's hash only."""
    w = World()
    data = json.loads(w.export.read_text())
    data["items"][0]["comments"].append({"author_id": "u-x", "author": "<b>X</b> @admin", "at": "2026-12-05T11:00:00Z",
                                         "key": "#12 {{toc}}", "source": None, "text": "user#1 ##5 <mention>x</mention>"})
    w.export.write_text(json.dumps(data))
    w.plan()
    first = data["items"][0]["external_id"]
    assert w.run("apply", "--limit", "1")[0] == mig.EXIT_CHECKPOINT
    # someone else posts a copy of the first comment's key line before the migration does
    wp = w.wp(first)
    key = mig.comment_key(data["items"][0]["ref"], data["items"][0]["comments"][0])
    other = next(uid for uid in w.fake.users if uid != w.fake.tokens[MIGRATION_TOKEN])
    w.fake.activities[777777] = {"_type": "Activity::Comment", "id": 777777, "_wp": wp["id"],
                                 "comment": {"raw": f"forged\n\n`{key}`"}, "_links": {"user": {"href": f"/api/v3/users/{other}"}}}
    assert w.run("apply")[0] == 0
    ours = [a for a in w.fake.activities.values() if a["_wp"] == wp["id"] and a["id"] != 777777]
    assert len(ours) == 2, "the forged key line did not stop the import"
    hostile = next(a["comment"]["raw"] for a in ours if "u\\-x" in a["comment"]["raw"])
    assert "<b>" not in hostile and "&lt;b&gt;X&lt;\\/b&gt; @\u2060admin" in hostile and "\\!user\\#1" in hostile
    assert "\\[\\!\\#12 \\{\u2060\\{toc\\}\u2060\\}\\]" in hostile, hostile
    code, out = w.run("verify")
    assert code == 0, out
    for method, url, _ in w.fake.log:
        path = url.split(URL, 1)[1]
        documented = (method == "POST" and re.match(r"/api/v3/work_packages(\?|$)", path)) or \
            (method == "PATCH" and re.match(r"/api/v3/work_packages/\d+(\?|$)", path)) or \
            (method == "POST" and re.match(r"/api/v3/work_packages/\d+/activities(\?|$)", path))
        if documented:
            assert "notify=false" in path, (method, path)
    # a credential-looking comment: a PROBLEM in the plan, named by hash, never quoted; apply refused
    w = World()
    data = json.loads(w.export.read_text())
    secret = "ghp_" + "Q" * 30
    data["items"][2]["comments"] = [{"author_id": "u", "author": "U", "at": "2026-12-05T11:00:00Z", "key": None,
                                     "source": None, "text": f"use {secret}"}]
    w.export.write_text(json.dumps(data))
    code, out = w.run("plan")
    digest = hashlib.sha256(mig.comment_key(data["items"][2]["ref"], data["items"][2]["comments"][0]).encode()).hexdigest()[:12]
    assert f"PROBLEM    {data['items'][2]['external_id']}: the Plane comment {digest} looks like it holds a credential" in out
    assert secret not in out and w.run("apply")[0] == 1


def test_rerun_after_closing():
    """A rerun after the versions of finished milestones were closed: a work package that needs one reopens it, is
    assigned, and the version is closed again; an error line names the record and the step; `real-` is no prefix."""
    w = World()
    w.plan()
    assert w.run("apply")[0] == 0
    closed = {m["id"] for m in oc.milestone_records(ROOT) if m["status"] in ("completed", "cancelled")}
    record = next(r for r in RECORDS if r["milestone"] in closed)
    gone = w.wp(record["id"])["id"]
    del w.fake.work_packages[gone]
    for rid in [k for k, r in w.fake.relations.items()   # OpenProject deletes a work package's relations with it
                if str(gone) in (op.href_id(r["_links"]["from"]), op.href_id(r["_links"]["to"]))]:
        del w.fake.relations[rid]
    version = next(v for v in w.fake.versions.values() if v["name"].split()[0] == record["milestone"])
    assert version["status"] == "closed"
    code, out = w.run("apply")
    assert code == 0, out
    assert f"reopened   version {version['name']}" in out and f"closed     version {version['name']}" in out
    assert version["status"] == "closed"
    assert [op.href_id(x) for x in w.wp(record["id"])["_links"]["targetVersions"]] == [str(version["id"])]
    code, out = w.run("verify")
    assert code == 0, out
    # without the reopening the fake refuses, as OpenProject does
    payload = {"lockVersion": w.wp(record["id"])["lockVersion"],
               "_links": {"targetVersions": [{"href": f"/api/v3/versions/{version['id']}"}]}}
    w.wp(record["id"])["_links"]["targetVersions"] = []
    try:
        client(w.fake).request("PATCH", f"work_packages/{w.wp(record['id'])['id']}", payload)
        raise AssertionError("a closed version was assigned")
    except op.OpenProjectError as error:
        assert error.status == 422
    # an error line names the record and the step
    w = World()
    w.plan()
    w.fake.fail("PATCH", r"/work_packages/\d+$", 422, 1)
    code, out = w.run("apply")
    last = out.strip().splitlines()[-1]
    assert code == 1 and last.startswith(f"error: {RECORDS[0]['id']} target version and labels: PATCH /api/v3/work_packages/"), last
    for command in ("plan", "apply", "verify"):
        code, out = w.run(command, "--prefix", "real-")
        assert code == 1 and "prefix 'real-' is refused" in out, out


def test_target_versions_rerun():
    """The first live scratch run (2026-12-07, OpenProject 18.0.1) wrote `_links.version`, which 18.0.1 ignores: 117
    work packages exist with no target version, the versions of finished milestones closed. A rerun from exactly that
    state sets the missing target versions (reopening and closing again a closed version around them), keeps and
    reports one a person set, and writes nothing more the time after."""
    w = World()
    w.plan()
    assert w.run("apply")[0] == 0
    for wp in w.fake.work_packages.values():   # the state the scratch run left
        wp["_links"]["targetVersions"] = []
    closed = {m["id"] for m in oc.milestone_records(ROOT) if m["status"] in ("completed", "cancelled")}
    assert {v["name"].split()[0] for v in w.fake.versions.values() if v["status"] == "closed"} == closed
    with_milestone = [r for r in RECORDS if r["milestone"]]
    person = next(r for r in with_milestone if r["milestone"] not in closed)
    other = next(v for v in w.fake.versions.values() if v["status"] == "open" and v["name"].split()[0] != person["milestone"])
    w.wp(person["id"])["_links"]["targetVersions"] = [{"href": f"/api/v3/versions/{other['id']}"}]
    code, out = w.run("apply")
    assert code == 0 and "error:" not in out, out[-2000:]
    used_closed = sorted({r["milestone"] for r in with_milestone if r["milestone"] in closed})
    names = {v["name"].split()[0]: v["name"] for v in w.fake.versions.values()}
    assert [line for line in out.splitlines() if line.startswith("reopened")] == \
        [f"reopened   version {names[m]} (closed by an earlier run; closed again at the end)"
         for m in sorted(used_closed, key=lambda m: next(i for i, r in enumerate(RECORDS) if r["milestone"] == m))]
    assert sorted(line for line in out.splitlines() if line.startswith("closed     version")) == \
        sorted(f"closed     version {names[m]}" for m in used_closed)
    set_lines = [line for line in out.splitlines() if line.startswith("version    ")]
    assert set_lines == [f"version    {r['id']} {r['milestone']}" for r in with_milestone if r is not person], set_lines[:3]
    assert f"kept       {person['id']}: target versions {other['id']} set by a person, not {person['milestone']}" in out
    assert "applied: 0 work package(s) created" in out
    assert {v["name"].split()[0] for v in w.fake.versions.values() if v["status"] == "closed"} == closed
    assert w.fake.ignored == []
    code, out = w.run("verify")
    assert code == 2, out
    diffs = [line for line in out.splitlines() if line.startswith("DIFF")]
    assert diffs == [f"DIFF       {person['id']}: target versions {other['name'].split()[0]} (expected {person['milestone']} only)"], diffs
    writes = len(w.writes())
    assert w.run("apply")[0] == 0 and len(w.writes()) == writes, w.writes()[writes:]
    # a run that stops after reopening a version (here: the work package's write fails) names the versions it leaves
    # open and records them in the run; the next run closes them
    v = World()
    v.plan()
    assert v.run("apply")[0] == 0
    target = next(r for r in with_milestone if r["milestone"] in closed)
    v.wp(target["id"])["_links"]["targetVersions"] = []
    v.fake.fail("PATCH", rf"/work_packages/{v.wp(target['id'])['id']}$", 422)
    code, out = v.run("apply")
    last = out.strip().splitlines()[-1]
    assert code == 1 and last.startswith(f"error: {target['id']} target version and labels: ") and \
        last.endswith(f"; versions reopened by this run stay open until the next run closes them: {target['milestone']}"), last
    mapping = json.loads((v.local / "real/mapping.json").read_text())
    assert mapping["runs"][-1]["reopened"] == [target["milestone"]] and not mapping["runs"][-1].get("finished")
    version = next(x for x in v.fake.versions.values() if x["name"].split()[0] == target["milestone"])
    assert version["status"] == "open"
    code, out = v.run("apply")
    assert code == 0 and version["status"] == "closed" and f"version    {target['id']} {target['milestone']}" in out, out[-800:]


def test_ignored_field_stops():
    """A field the server drops without an error (18.0.1 and `_links.version`) is an error line naming the record and
    the field, and the run stops after that record: never "applied" with exit 0 again. Run with the tool's old field
    name, and with a server that drops a link the create sends."""
    w = World()
    w.plan()
    saved = mig.op.TARGET_VERSIONS
    mig.op.TARGET_VERSIONS = "version"   # the tool as the scratch run had it
    try:
        code, out = w.run("apply")
    finally:
        mig.op.TARGET_VERSIONS = saved
    first = next(r for r in RECORDS if r["milestone"])
    assert code == 1 and "applied:" not in out, out[-1500:]
    assert f"error: {first['id']} version: sent, not in OpenProject's answer (the server ignored the field)" in out, out[-1500:]
    assert out.strip().splitlines()[-1].startswith(f"stopped: at {first['id']} target version and labels, 1 field(s)"), out[-500:]
    assert [name for _, _, name in w.fake.ignored] == ["version"]
    mapping = json.loads((w.local / "real/mapping.json").read_text())
    assert "stopped" in mapping["runs"][-1] and not mapping["runs"][-1].get("finished")
    assert "fields" not in mapping["tasks"][first["id"]], "a record whose write was dropped is not recorded as written"
    assert all("fields" in mapping["tasks"][r["id"]] for r in RECORDS[:RECORDS.index(first)])
    # a server that drops the priority of a new work package: the first create stops the run
    v = World()
    v.plan()
    dropped = fake_openproject.WP_LINKS.pop("priority")
    try:
        code, out = v.run("apply")
    finally:
        fake_openproject.WP_LINKS["priority"] = dropped
    assert code == 1 and len(v.fake.work_packages) == 1, out[-800:]
    assert f"error: {RECORDS[0]['id']} priority: sent, not in OpenProject's answer" in out, out[-800:]
    assert out.strip().splitlines()[-1].startswith(f"stopped: at {RECORDS[0]['id']} work package"), out[-300:]
    # a server that does not store the task identifier (the key a rerun finds records by): the create stops the run
    u = World()
    u.plan()
    task_field = u.field("Task identifier")
    dispatch = u.fake.dispatch

    def forgetful(method, path, query, body, headers):
        status, head, data = dispatch(method, path, query, body, headers)
        if method == "POST" and path.endswith("/work_packages") and status == 201:
            answer = json.loads(data)
            u.fake.work_packages[answer["id"]].pop(task_field, None)
            answer.pop(task_field, None)
            data = json.dumps(answer).encode()
        return status, head, data
    u.fake.dispatch = forgetful
    code, out = u.run("apply")
    assert code == 1 and len(u.fake.work_packages) == 1, out[-800:]
    assert f"error: {RECORDS[0]['id']} {task_field}: sent, not in OpenProject's answer" in out, out[-800:]


def test_fake_is_strict():
    """The fake refuses what OpenProject refuses, and each refusal is exercised: required fields, a status change
    the role's workflow does not allow (creation takes any status, as observed on 18.0.1), the custom field's pattern and length, createdAt without an
    administrator and the setting, a closed version (test_rerun_after_closing); relations read back canonically;
    the work package collection's default filter (open statuses only) hides a closed work package from a query
    without `status *`, so a tool that dropped that filter would create done work again."""
    w = World()
    w.plan()
    assert w.run("apply")[0] == 0
    assert {r["type"] for r in w.fake.relations.values()} == {"blocks"}, "a posted blocked reads back as blocks"
    done = next(r for r in RECORDS if r["status"] == "Done")
    template = w.wp(done["id"])
    task_field = w.field("Task identifier")
    base = {"subject": "probe", "_links": {k: template["_links"][k] for k in ("project", "type")}}
    # the probes below are the test's own requests, not the tools': an unguarded client
    api = op.Client(URL, token_env=op.MIGRATION_TOKEN_ENV, transport=w.fake, token=MIGRATION_TOKEN, sleep=lambda s: None)
    admin_api = op.Client(URL, token_env=op.ADMIN_TOKEN_ENV, transport=w.fake, token=TOKEN, sleep=lambda s: None)

    def refused(payload, how=api):
        try:
            how.post("work_packages", payload)
        except op.OpenProjectError as error:
            return error.status == 422
        return False
    # 18.0.1's shape (read live 2026-12-07): the schema has targetVersions and observedInVersions, lists, and no
    # version; a work package holds both as lists; the form drops a `version` link without a validation error
    schema = api.get(f"work_packages/schemas/{op.href_id(template['_links']['project'])}-{op.href_id(template['_links']['type'])}")
    assert "version" not in schema and schema["targetVersions"]["type"] == "[]Version" \
        and schema["targetVersions"]["location"] == "_links" and schema["targetVersions"]["options"] == {"multiple": True}
    assert template["_links"]["observedInVersions"] == [] and "version" not in template["_links"]
    opened = next(v for v in w.fake.versions.values() if v["status"] == "open")
    target = [{"href": f"/api/v3/versions/{opened['id']}"}]
    for links, held in (({"version": target[0]}, []), ({"targetVersions": target}, target)):
        payload, errors = api.form(f"work_packages/{template['id']}", {"lockVersion": template["lockVersion"], "_links": links})
        assert errors == {} and payload["_links"]["targetVersions"] == (held or template["_links"]["targetVersions"]), payload
        assert "version" not in payload["_links"]
    assert w.fake.ignored[-1] == ("POST", f"work_packages/{template['id']}/form", "version")
    assert refused({"_links": base["_links"]}), "subject is required"
    assert refused({"subject": "x", "_links": {"project": base["_links"]["project"]}}), "type is required"
    assert refused({**base, task_field: "TASK-1"}), "the identifier's pattern"
    assert refused({**base, task_field: "TASK-" + "9" * 20}), "the identifier's length"
    assert refused({**base, "createdAt": "2026-01-01T00:00:00Z"}), "createdAt: not by a non-administrator"
    assert refused({**base, "createdAt": "2026-01-01T00:00:00Z"}, admin_api), "nor without the setting"
    w.fake.write_readonly_attributes = True
    assert not refused({**base, "createdAt": "2026-01-01T00:00:00Z"}, admin_api)
    # the status at creation: 18.0.1 takes any status of the type, the role's workflow not applied (live permission
    # checks, 2026-12-07: the worker created a Task in Done); the workflow holds a change of an existing one only
    done_status = {"href": f"/api/v3/statuses/{next(i for i, s in w.fake.statuses.items() if s['name'] == 'Done')}"}
    assert not refused({**base, "_links": {**base["_links"], "status": done_status}})
    entered = {k: set(v) for k, v in w.fake.workflows.items()}
    for key in list(w.fake.workflows):
        w.fake.workflows[key] = set()
    assert not refused({**base, "_links": {**base["_links"], "status": done_status}}), "no transition: Done at creation all the same"
    backlog = w.wp(next(r for r in RECORDS if r["status"] == "Backlog")["id"])
    try:
        api.request("PATCH", f"work_packages/{backlog['id']}", {"lockVersion": backlog["lockVersion"], "_links": {"status": done_status}})
        raise AssertionError("a status change without a transition was accepted")
    except op.OpenProjectError as error:
        assert error.status == 422, error
    # a fresh run without the migration role's transitions: every record lands in its status all the same (the
    # migration creates with the status and never changes it)
    v = World()
    v.fake.workflows = {k: set() for k in v.fake.workflows}
    v.plan()
    code, out = v.run("apply")
    assert code == 0, out[-400:]
    names = {str(i): st["name"] for i, st in v.fake.statuses.items()}
    assert all(names[op.href_id(v.wp(r["id"])["_links"]["status"])] == r["status"] for r in RECORDS)
    # the default filter: without `status *` the done work is invisible, and a rerun would create it again
    assert all(t != done["id"] for t in (wp.get(task_field) for wp in api.collection("work_packages")))

    class Unfiltered(text_guard.GuardedClient):
        def collection(self, path, filters=None, *args, **kwargs):
            filters = [f for f in filters or [] if "status" not in f] or None
            return super().collection(path, filters, *args, **kwargs)
    w.fake.workflows = entered
    before = len(w.fake.work_packages)
    out = io.StringIO()
    unfiltered = Unfiltered(URL, token_env=op.MIGRATION_TOKEN_ENV, transport=w.fake, token=MIGRATION_TOKEN, sleep=lambda s: None)
    mig.main(["apply", "--export", str(w.export), "--plane-sync-report", str(w.sync_report)], client=unfiltered, root=ROOT, local=w.local, git_copy=None, commit=COMMIT,
             decisions=w.decisions, out=out)
    assert len(w.fake.work_packages) > before, out.getvalue()[-300:] or "a tool without the status filter duplicates closed work: the test catches it"
    # relations stored as posted: the tools read both forms
    u = World()
    u.fake.canonical_relations = False
    u.plan()
    assert u.run("apply")[0] == 0 and {r["type"] for r in u.fake.relations.values()} == {"blocked"}
    assert u.run("verify")[0] == 0 and u.run("apply")[0] == 0


def test_plane_facts():
    """Every class of Plane fact the export does not carry is a blocking run line; an export that carries the field
    removes exactly that line (derived from the export, not a fixed list of losses)."""
    data = json.loads(plane_export().read_text())
    names = {name for name, _, _ in mig.missing_facts(data)}
    assert names == {name for name, _, _ in mig.PLANE_FACTS}, "today's /2 export carries none of them"
    assert {"links", "parent and sub-items", "archived items"} <= names
    for item in data["items"]:
        item["links"], item["parent"] = [], None
        for comment in item["comments"]:
            comment["html"] = "<p>x</p>"
    data["archived_items"] = []
    left = {name for name, _, _ in mig.missing_facts(data)}
    assert left == names - {"links", "parent and sub-items", "archived items", "comment formatting"}
    w = World()
    w.export.write_text(json.dumps(data))
    code, out = w.run("plan")
    assert "the export (homelab-iac-plane-export/2) has no item.links" not in out
    assert "the export (homelab-iac-plane-export/2) has no item.cycle: cycle membership not migrated" in out
    # round 3 item 7: with an attachments manifest the files are migrated: the line names the metadata only
    assert "item.attachments: attachment files and their metadata not migrated" in out
    files = attachments_manifest(next(r for r in RECORDS if r["program"])["id"], w.tmp)
    code, out = w.run("plan", "--attachments", str(files))
    assert "attachment files and their metadata not migrated" not in out
    assert "item.attachments: attachment metadata (who uploaded a file, when, its description): only the files of " \
           "the attachments manifest are migrated" in out, out


GFM_CORPUS = [entry["source"] for entry in CORPUS if entry["id"].startswith("r2-gfm-")]


def test_quoted_line_ends():
    """Round 3 item 6: a lone CR (and CRLF) ends a quoted line, so no line escapes the block quote."""
    out = mig.opt.quoted("one\rtwo #3\r\nthree")
    assert out == "> one\n> two \\!\\#3\n> three", repr(out)
    assert all(line.startswith(">") for line in out.split("\n"))


def test_gfm_fence_opener():
    """Round 3 item 1: a backtick line whose info string holds a backtick opens no fence (CommonMark), so the next
    line is escaped; a real fence, and an unclosed one (rendered as code to the end), stay as written."""
    opt = mig.opt
    out = opt.gfm('``` `x`\nsee #12 <mention data-id="3" data-type="user">')
    assert out.split("\n")[1] == 'see !#12 &lt;mention data-id="3" data-type="user">', out
    assert opt.gfm("```py\n#12 <b>\n```\n#3") == "```py\n#12 <b>\n```\n!#3"
    assert opt.gfm("~~~ `x`\n#12\n~~~") == "~~~ `x`\n#12\n~~~", "a tilde fence may hold backticks"
    assert opt.gfm("```\n#12 <b>") == "```\n#12 <b>", "unclosed: code to the end"


def test_gfm_bypasses():
    """Round 3 item 2: a `](…)` without link text protects nothing; an escaped backtick opens no code span; an
    entity cannot spell a link form."""
    opt = mig.opt
    # (a) the title of something that is not a link is escaped; a real link's text is escaped, its destination kept
    assert opt.gfm('a](b "#12 <macro class=toc></macro>")') == 'a\\](b "!#12 &lt;macro class=toc>&lt;/macro>")'
    assert opt.gfm('[see #3](https://x.example/a#4 "t")') == '[see !#3](https://x.example/a#4 "t")'
    # (b) an escaped backtick is a character; an escaped backslash before a backtick still opens a span
    assert opt.gfm("\\`#12 <x> `") == "\\`!#12 &lt;x> `"
    assert opt.gfm("\\\\`#6 <x>`") == "\\\\`#6 <x>`"
    # (c) numeric and named entities render as their literal text
    out = opt.gfm("&#35;12 user&#35;4 &num;5 &#x23;6 a & b")
    assert "&#" not in out and "&num;" not in out and out.count("&amp;") == 5, out
    assert "&amp;!#35;12" in out and "user&amp;!#35;4" in out, out
    assert opt.gfm("&amp; &lt; &gt; &quot;") == "&amp; &lt; &gt; &quot;", "what neutral() writes is kept"


def test_attachment_names():
    """Round 3 item 3: an attachment's file name (Plane data) with a quote, backslash, CR or LF is refused before
    anything is sent; the multipart body is built from the plain() name, and the tests' client checks raw bodies."""
    w = World()
    first = next(r for r in RECORDS if r["program"])
    for bad in ('a".txt', "a\r\nContent-Type: text/html.txt", "a\nb.txt", "a\\b.txt", " lead.txt"):
        files = attachments_manifest(first["id"], w.tmp)
        data = json.loads(files.read_text())
        data["attachments"][0]["file_name"] = bad
        files.write_text(json.dumps(data))
        code, out = w.run("plan", "--attachments", str(files))
        assert code == 1 and "rename the file and its manifest entry" in out and "\r\n" not in out, (bad, out)
    try:
        mig.multipart("evidence.txt", b"x")
        raise AssertionError("an unmarked name must be refused")
    except mig.Refused:
        pass
    body, _ = mig.multipart(mig.plain("evidence.txt"), b"x")
    assert isinstance(body, mig.opt.Body) and mig.opt.unchecked_body(body) == []
    guard = text_guard.GuardedClient(URL, token_env=op.MIGRATION_TOKEN_ENV, transport=fake_openproject.Fake(token=TOKEN),
                                     token=TOKEN, sleep=lambda s: None)
    try:
        guard.request("POST", "work_packages/1/attachments", raw=b"--x\r\nraw", content_type="multipart/form-data")
        refusal = None
    except AssertionError as error:
        refusal = str(error)
    assert refusal and "raw body sent unchecked" in refusal, refusal
    # the upload through the guarded client (test_apply_and_verify) succeeds with the checked body
    files = attachments_manifest(first["id"], w.tmp)
    w.plan("--attachments", str(files), attachments=1)
    before = text_guard.GuardedClient.checked
    assert w.run("apply", "--attachments", str(files))[0] == 0
    assert text_guard.GuardedClient.checked > before
    assert [a["fileName"] for a in w.fake.attachments.values()] == ["evidence.txt"]


# CommonMark 0.31.2, "Code spans", examples 328 to 349 as I reproduce them from the rule: the input and the code
# spans it holds (backtick strings included). 344 and 346 are left out on purpose: there an HTML tag or an autolink
# takes precedence over the backticks inside it, which code_spans() does not model; gfm() writes every `<` outside
# code as `&lt;` and protects no autolink holding a backtick, so its output never has such a context (asserted below).
COMMONMARK_CODE_SPANS = [
    (328, "`foo`", ["`foo`"]),
    (329, "`` foo ` bar ``", ["`` foo ` bar ``"]),
    (330, "` `` `", ["` `` `"]),
    (331, "`  ``  `", ["`  ``  `"]),
    (332, "` a`", ["` a`"]),
    (333, "` b `", ["` b `"]),
    (334, "` `\n`  `", ["` `", "`  `"]),
    (335, "``\nfoo\nbar  \nbaz\n``", ["``\nfoo\nbar  \nbaz\n``"]),
    (336, "``\nfoo \n``", ["``\nfoo \n``"]),
    (337, "`foo   bar \nbaz`", ["`foo   bar \nbaz`"]),
    (338, "`foo\\`bar`", ["`foo\\`"]),
    (339, "``foo`bar``", ["``foo`bar``"]),
    (340, "` foo `` bar `", ["` foo `` bar `"]),
    (341, "*foo`*`", ["`*`"]),
    (342, "[not a `link](/foo`)", ["`link](/foo`"]),
    (343, "`<a href=\"`\">`", ["`<a href=\"`"]),
    (345, "`<https://foo.bar.`baz>`", ["`<https://foo.bar.`"]),
    (347, "```foo``", []),
    (348, "`foo", []),
    (349, "`foo``bar``", ["``bar``"]),
]
PAYLOAD = "#12 <macro class=toc></macro>"


def exposed(markdown: str, links: bool = False) -> str:
    """The text of `markdown` outside what rule A leaves as written (protected_regions(), replaced by NUL). With
    `links`, only code is blanked: a kept destination, URL or autolink stays visible between NULs, since it must be
    inert too (TASK-095 review round 1: a kept `#12` destination became text when CommonMark read no link)."""
    code = mig.opt.code_regions(markdown)
    kept = [r for r in mig.opt.protected_regions(markdown) if not (links and not any(a <= r[0] and r[1] <= b for a, b in code))]
    out = []
    for i, ch in enumerate(markdown):
        if any(a <= i < b for a, b in kept):
            out.append("\0")
        elif links and any(a == i for a, _ in mig.opt.protected_regions(markdown)):
            out.append("\0" + ch)
        else:
            out.append(ch)
    return "".join(out)


def test_gfm_rule():
    """Round 4 item 1: the rule, not cases. Titles are never protected; a destination only after an unescaped
    [text] and only without whitespace, <, " or a backtick; code spans per paragraph by CommonMark's rule, and when in
    doubt not protected. The reviewer's cases, CommonMark's code span examples, and every combination of a small
    alphabet of prefixes and suffixes around a payload."""
    opt = mig.opt
    # (a) an escaped `[`, and an invalid destination: no link, nothing protected
    assert opt.gfm('\\[a](b "#12 <macro class=toc></macro>")') == '\\[a\\](b "!#12 &lt;macro class=toc>&lt;/macro>")'
    # TASK-095 (r4-2 on 18.0.1): a construct the link pattern does not take is still no link: its `](` is escaped
    assert opt.gfm('[a](<x "#12 <m>")') == '[a\\](&lt;x "!#12 &lt;m>")'
    assert opt.gfm('\\\\[a](b)') == '\\\\[a](b)', "an escaped backslash: the [ opens a link, b is kept"
    assert opt.gfm('[a](b "#5")') == '[a](b "!#5")', "a title is text"
    # a destination only of a complete link: no `)` (found by the generated cases), or an escaped `]`: text
    assert opt.gfm("[](#12 <macro class=toc></macro>") == "[\\](!#12 &lt;macro class=toc>&lt;/macro>"
    assert opt.gfm("[a\\](#12)") == "\\[a\\](!#12)"
    assert opt.gfm("[a](#t)") == "[a](#t)" and opt.gfm('[a](#t "t")') == '[a](#t "t")', "a complete link keeps it"
    # TASK-095 review round 1: a destination holding a link form is never kept (it is text whenever CommonMark reads
    # no link: `[x](#12 "a\\")` linked #12 on 18.0.1), nor a link whose title ends in an escaped quote
    assert opt.gfm("[a](#12)") == "\\[a\\](!#12)" and opt.gfm('[a](#12 "t")') == '\\[a\\](!#12 "t")'
    assert opt.gfm('[a](/u "t\\")') == '\\[a\\](/u "t\\")'
    assert opt.gfm("| [a](/u) |") == "| \\[a\\](/u) |", "no link kept on a line with an unescaped |"
    # review round 2: any backslash before a title's closing quote (comrak takes the longest title), a relative www.
    # destination in any case (it would autolink as text), and a revision form before `_`
    assert opt.gfm('[a](/u "t\\\\")') == '\\[a\\](/u "t\\\\")' and opt.gfm('[a](/u "t\\\\\\\\")').startswith("\\[a")
    assert opt.gfm("[a](www.x.example) [b](WWW.x.example/p)").count("\\[") == 2 and opt.gfm("[a](wwwx)") == "[a](wwwx)"
    assert opt.gfm("r12_ (r13_) r14. r15a") == "!r12_ (!r13_) !r14. r15a" and mig.neutral("r12_").startswith("\\!r12")
    # (b) a code span crosses a line break: it closes at "b`", the middle is text
    assert opt.gfm("see `a\nb` #12 <macro class=toc></macro> `c`") == \
        "see `a\nb` !#12 &lt;macro class=toc>&lt;/macro> `c`"
    # in doubt (the span would cross into another list item): nothing more in the paragraph is protected
    assert opt.gfm("- a `b\n- c #12 <m>` d") == "- a `b\n- c !#12 &lt;m>` d"
    # the functions agree with CommonMark's examples
    for number, text, spans in COMMONMARK_CODE_SPANS:
        found = opt.code_spans(text)
        assert [text[a:b] for a, b in found] == spans, (number, found)
    # 344 and 346 in gfm's output: the `<` is escaped, so the backticks are a code span there as code_spans() says
    for text in ('<a href="`">`', "<https://foo.bar.`baz>`"):
        out = opt.gfm(text)
        assert out.startswith("&lt;") and [out[a:b] for a, b in opt.code_spans(out)], out
    # generated: every prefix and suffix of up to two pieces around the payload
    import itertools
    alphabet = ["\\", "[", "](", "`", "``", "\n", "<", '"', "|", "]:", "*", "- ", "\n  "]
    pieces = [""] + alphabet + ["".join(x) for x in itertools.product(alphabet, repeat=2)]
    checked = 0
    for before in pieces:
        for after in pieces:
            out = opt.gfm(before + PAYLOAD + after)
            text = exposed(out)
            assert "<macro" not in text, (before, after, out)
            for match in re.finditer(r"#12", text):
                lead = text[max(0, match.start() - 2):match.start()]
                assert lead.endswith("!") or lead == "!\\", (before, after, out)
            checked += 1
    assert checked == len(pieces) ** 2 == 183 ** 2


ROUND5 = [entry["source"] for entry in CORPUS if entry["id"].startswith("r5-")]


def test_gfm_rule_a():
    """Round 5, rule A: what gfm() protects is decided by a rule that protects very little; the reviewer's inputs
    (backticks in a destination, a title or a reference definition, a fence in a list item, a table row, bare URLs)
    leave no form unescaped outside what the rule keeps."""
    opt = mig.opt
    for text in ROUND5:
        out = opt.gfm(text)
        view = exposed(out)
        assert "<macro" not in view and "<mention" not in view, (text, out)
        assert not re.search(r"(?<![!\\\w])#12|(?<!!)user#4", view.replace("!\\#", "!#")), (text, out)
    # the destinations and URLs rule A keeps, and what it does not
    # TASK-095 (r5-11 on 18.0.1): OpenProject's matcher reads an autolink's text, so a URL whose text holds a form is
    # text, with no autolink either (a WORD JOINER after the scheme)
    assert opt.gfm("https://x-#12") == "https\u2060://x-!#12", "a form in the URL's text: not kept"
    assert opt.gfm("https://x.example/a.#12") == "https\u2060://x.example/a.!#12", "observed inert, kept out all the same"
    assert opt.gfm("<https://x-#12>") == "&lt;https\u2060://x-!#12>", "an explicit autolink is judged the same"
    assert opt.gfm("https://x.example/a#12") == "<https://x.example/a#12>", "after a letter: no form, kept"
    assert opt.gfm("https://x.example/a") == "<https://x.example/a>", "a strict URL becomes an explicit autolink"
    assert opt.gfm("see https://x.example/a.") == "see <https://x.example/a>.", "trailing punctuation is text"
    assert opt.gfm("[c](javascript:alert)") == "\\[c\\](javascript:alert)", "a destination that does not pass: text"
    assert opt.gfm("[r]: /x\n[a](#12)") == "[r\\]: /x\n[a\\](!#12)", "a document with a reference keeps no destination"
    assert opt.gfm("  ```\n#12\n  ```") == "  ```\n!#12\n  ```", "an indented fence protects nothing"
    assert opt.gfm("a `#1` b\n`c") == "a `#1` b\n`c", "per-line pairing equals the paragraph's"
    assert opt.gfm("a `x\nb `#1` c") == "a `x\nb `!#1` c", "an unpaired backtick before changes the pairing: none"
    assert opt.gfm("a `#1` | b") == "a `!#1` | b", "an unescaped | in the paragraph: none"
    assert opt.gfm("a `#1` \\| b") == "a `#1` \\| b", "an escaped | does not count"
    # round 5 follow-up: (1) an image is never kept, inline, by reference or with a pointy destination
    assert opt.gfm("![i](https://img.example/p.png)") == "!\\[i\\](https\u2060://img.example/p.png)"
    assert opt.gfm("![x][r]\n\n[r]: https://img.example/p").startswith("!\\[x][r]")
    assert opt.gfm("![i](https://x/(a))").startswith("!\\[i\\]"), "no image through a <url> the rewrite makes"
    # (2) no protocol-relative destination, nor / and a backslash
    assert opt.gfm("[a](//other.example/x)") == "\\[a\\](//other.example/x)"
    assert opt.gfm("[a](/\\other.example/x)") == "\\[a\\](/\\other.example/x)"
    assert opt.gfm("[a](/x/y)") == "[a](/x/y)"
    # (3) no character reference in a kept URL or destination; & only before name=
    assert opt.gfm("https://x.example/?a=1&b.c=2") == "<https://x.example/?a=1&b.c=2>"
    assert opt.gfm("[d](/p?a=1&b_c=2#t)") == "[d](/p?a=1&b_c=2#t)"
    for bad in ("https://x.example/?a=&#35;12", "https://x.example/&amp;x=1", "https://x.example/?a=1&b", "https://x.example/&x;"):
        assert "<https" not in opt.gfm(bad), bad
    for bad in ("[e](/p?a=&#35;1)", "[e](/p&amp;x=1)", "[e](https://x.example/?q&)"):
        assert opt.gfm(bad).startswith("\\[e\\]"), bad


def test_text_corpus():
    """Round 5 decision B: every entry of the shared corpus. Adversarial: outside what rule A keeps as written, the
    output holds no tag, and what it renders to holds every link form behind `!` and no macro, wiki link or mention.
    Benign: exactly the recorded output (the cosmetic cost of rule A is visible in the fixture). TASK-095 (what
    OpenProject 18.0.1 rendered): outside what rule A keeps, no `](` or `]:` is unescaped and no scheme or `www.` can be
    autolinked; a plane entry (Plane text, sent through neutral()) holds no link construct and no autolink at all."""
    opt = mig.opt
    ids = [entry["id"] for entry in CORPUS]
    assert len(ids) == len(set(ids)) and {entry["kind"] for entry in CORPUS} == {"adversarial", "plane", "quoted", "benign"}
    assert len(HOSTILE) == 18 and len(GFM_CORPUS) == 4 and len(ROUND5) == 11
    assert all(entry["id"].startswith("plane-") for entry in CORPUS if entry["kind"] == "plane")
    # review round 1: plane-01 to plane-14 also go live through neutral(); quoted() has live entries of its own
    assert [e["id"] for e in CORPUS if e.get("also") == "plane"] == [f"plane-{n:02d}" for n in range(1, 15)]
    assert sum(e["kind"] == "quoted" for e in CORPUS) >= 2
    autolink = re.compile(r"(?i)(?:https?|ftp):|www\.")
    for entry in CORPUS:
        if entry["kind"] in ("plane", "quoted"):
            out = mig.neutral(entry["source"]) if entry["kind"] == "plane" else opt.quoted(entry["source"])
            shown = rendered(out.replace("\u2060", "\0"))
            assert not re.search(r"(?<!\\)[\[\]<]", out.replace("\\\\", "")) and not autolink.search(shown), (entry["id"], out)
            assert not LINK_FORMS.search(shown) and not re.search(r"@[^\0]|\{\{|\[\[", shown), (entry["id"], out)
            assert opt.gfm(out) == out, (entry["id"], out)
            continue
        out = opt.gfm(entry["source"])
        if entry["kind"] == "benign":
            assert out == entry["expected"] and opt.gfm(out) == out, (entry["id"], out)
            continue
        assert "expected" not in entry or out == entry["expected"], (entry["id"], out)
        view = exposed(out)
        assert not re.search(r"<[A-Za-z/!?]", view), (entry["id"], out)
        assert not re.search(r"(?<!\\)\](?=:|\((?!\0))", view.replace("\\\\", "")), (entry["id"], out)
        shown = rendered(view.replace("\u2060", "\0"))
        assert not autolink.search(shown), (entry["id"], out)
        # the forms: kept destinations and URLs visible (they must be inert even as text)
        shown = rendered(exposed(out, links=True).replace("\u2060", "\0"))
        assert not LINK_FORMS.search(shown.replace("workPackageValue", "wpv")), (entry["id"], out)
        # review round 2: a kept destination may render as text; a relative `www.` one would autolink then
        assert not re.search(r"(?i)(?<![/\w.])www\.", shown), (entry["id"], out)
        assert not re.search(r"(?<!!)(?:workPackageValue|projectLabel):|\{\{|\[\[|@[^\0]", shown), (entry["id"], out)


def test_text_into_openproject():
    """Every text the tools send passes plain(), neutral() or gfm() (the guarded client refuses anything else, in
    every test); Git's descriptions keep their Markdown but no link form, mention, macro or tag outside code; the
    footer's values are neutral."""
    opt = mig.opt
    guard = text_guard.GuardedClient(URL, token_env=op.MIGRATION_TOKEN_ENV, transport=fake_openproject.Fake(token=TOKEN),
                                     token=TOKEN, sleep=lambda s: None)
    for payload, why in (({"subject": "raw"}, "subject"), ({"description": {"raw": "raw"}}, "description.raw"),
                         ({"description": {"raw": opt.plain("x")}}, "plain() for formatted text"),
                         ({"comment": {"raw": "x"}}, "comment.raw"), ({"customField7": "TASK-001"}, "customField7")):
        try:
            guard.post("work_packages", payload)
            refusal = None
        except AssertionError as error:
            refusal = str(error)
        assert refusal and "text sent without plain(), neutral() or gfm()" in refusal and why in refusal, (why, refusal)
    for text in GFM_CORPUS:
        out = opt.gfm(text)
        assert isinstance(out, opt.Text) and out.kind == "gfm"
        view = rendered(out)
        assert not LINK_FORMS.search(view.replace("workPackageValue", "wpv")), (text, view)
        assert not re.search(r"workPackageValue:|projectLabel:", view.replace("!workPackageValue", "").replace("!projectLabel", ""))
        assert "<" not in out and not re.search(r"\{\{|\[\[|@\w", view), (text, out)
        assert opt.gfm(out) == out, "idempotent"
    # rule A: a one-line code span and an unindented fence are left as written; a link keeps a strict destination
    # and a bare strict URL becomes an explicit autolink, each only if its text holds no link form (text otherwise,
    # and no autolink: TASK-095 review round 1, a kept destination is text whenever CommonMark reads no link)
    code = "x `#12 <b>` y\n```\n#12 <mention>user#4</mention>\n```\n[a](https://x.example/#12) https://x.example/#3"
    assert opt.gfm(code) == ("x `#12 <b>` y\n```\n#12 <mention>user#4</mention>\n```\n\\[a\\](https\u2060://x.example/!#12) "
                             "https\u2060://x.example/!#3")
    assert opt.gfm("[a](https://x.example/a#12)") == "[a](https://x.example/a#12)", "after a letter: no form, kept"
    assert opt.gfm("see https://x.example/a") == "see <https://x.example/a>"
    for text in HOSTILE:   # gfm() never changes what neutral() made (notes are gfm() of neutral parts)
        assert opt.gfm(opt.neutral(text)) == opt.neutral(text), text
    # the real records: TASK-050's "PR #1" does not link work package #1; the footer's values are neutral
    w = World()
    data = json.loads(w.export.read_text())
    data["items"][0]["created_at"] = "#12 <b>x</b>"
    w.export.write_text(json.dumps(data))
    before = text_guard.GuardedClient.checked
    w.plan()
    assert w.run("apply")[0] == 0
    assert text_guard.GuardedClient.checked - before > len(RECORDS), "the guard saw every write"
    raw = w.wp("TASK-050")["description"]["raw"]
    assert "PR !#1 merged" in raw and "PR #1" not in raw
    first = w.wp(data["items"][0]["external_id"])["description"]["raw"]
    assert "created \\!\\#12 &lt;b&gt;x&lt;\\/b&gt;" in first, first[-200:]
    for record in RECORDS:
        view = rendered(re.sub(r"`[^`]*`", "", re.sub(r"```.*?```", "", w.wp(record["id"])["description"]["raw"], flags=re.S)))
        assert not re.search(r"(?<![\w!])#{1,3}\d", re.sub(r"\]\([^)]*\)|https?://\S+", "", view)), record["id"]
    assert w.run("verify")[0] == 0


def test_relation_graph():
    """The plan explains every depends_on entry (duplicates and self-references dropped with a line, a cycle a
    blocking line); a relation OpenProject refuses stops apply with the decision that would skip it; the decision is
    honoured, noted on both work packages and counted by verify."""
    recs = [{"id": "TASK-001", "raw_depends_on": ["TASK-002", "TASK-002", "TASK-001"], "unknown_depends_on": [],
             "depends_on": ["TASK-002"]},
            {"id": "TASK-002", "raw_depends_on": ["TASK-003", "TASK-999"], "unknown_depends_on": ["TASK-999"],
             "depends_on": ["TASK-003"]},
            {"id": "TASK-003", "raw_depends_on": ["TASK-001"], "unknown_depends_on": [], "depends_on": ["TASK-001"]}]
    cycles, info, counts = mig.relation_lines(recs)
    assert counts == {"raw": 6, "duplicate": 1, "self": 1, "unknown": 1}
    assert "TASK-001: depends_on lists TASK-002 more than once (kept once)" in info
    assert "TASK-001: depends_on names itself (dropped)" in info
    assert len(cycles) == 1 and cycles[0]["field"] == "depends_on cycle" and cycles[0]["choices"] == []
    assert "TASK-001 blocked by TASK-002 blocked by TASK-003 blocked by TASK-001" in cycles[0]["text"]
    decisions = {"skips": [{"subject": "TASK-003", "field": "relation TASK-001", "plane": "-", "git": "blocked_by",
                            "choose": "skip_relation", "reason": "r", "date": "2026-12-06", "by": "t"}]}
    lines, unused = mig.apply_skips(recs, decisions)
    assert not unused and recs[2]["depends_on"] == [] and {x["subject"] for x in lines} == {"TASK-001", "TASK-003"}
    assert not mig.relation_lines(recs)[0], "the skip breaks the cycle"
    # end to end: a refused relation, then its decision
    w = World()
    w.plan()
    w.fake.fail("POST", r"/relations$", 422, 1)
    code, out = w.run("apply")
    last = out.strip().splitlines()[-1]
    match = re.search(r"error: (TASK-\d+) blocked by (TASK-\d+): OpenProject refused the relation", last)
    assert code == 1 and match and "choose: skip_relation" in last, last
    a, b = match.groups()
    data = yaml.safe_load(w.decisions.read_text())
    data["decisions"].append({"subject": a, "field": f"relation {b}", "plane": "-", "git": "blocked_by",
                              "choose": "skip_relation", "reason": "OpenProject refuses it", "date": "2026-12-06", "by": "t"})
    w.decisions.write_text(yaml.safe_dump(data))
    code, out = w.run("plan")
    pairs = sum(len(r["depends_on"]) for r in RECORDS)
    assert code == 0 and f"- 1 skipped by decision = {pairs - 1} kept" in out and "UNDECIDED" not in out, out
    assert w.run("apply")[0] == 0
    wa, wb = w.wp(a), w.wp(b)
    assert not mig.relation_exists(mig.involved(client(w.fake), str(wa["id"])), str(wa["id"]), str(wb["id"]))
    for wp in (wa, wb):
        assert any("Relation not migrated" in x["comment"]["raw"] for x in w.fake.activities.values() if x["_wp"] == wp["id"])
    code, out = w.run("verify")
    assert code == 0 and "verify: 1 relation(s) skipped by decision" in out, out
    # round 3 item 8: plane must be `-`, as the message says
    bad = {**data["decisions"][-1], "plane": "x"}
    w.decisions.write_text(yaml.safe_dump({**data, "decisions": data["decisions"][:-1] + [bad]}))
    code, out = w.run("plan")
    assert "skip_relation needs subject TASK-A (the blocked task), field `relation TASK-B` (its blocker), plane `-`" in out
    # a skip that matches no relation is reported unused
    data["decisions"][-1]["field"] = "relation TASK-002"   # TASK-001 depends on nothing
    data["decisions"][-1]["subject"] = "TASK-001"
    assert not next(r for r in RECORDS if r["id"] == "TASK-001")["depends_on"]
    w.decisions.write_text(yaml.safe_dump(data))
    code, out = w.run("plan")
    assert "UNUSED     decision TASK-001 / relation TASK-002" in out, out


def test_personal_data():
    """People reach committed files only as a short hash of their Plane id, Plane-only titles only as the ref and a
    hash: the readable form is printed to the terminal, never written to the manifest, its committed copy or the
    decisions template."""
    w = World()
    data = json.loads(w.export.read_text())
    name, mail = "Jane Example-Person", "jane.person@example.org"
    data["items"][3]["assignees"] = [{"id": "u-jane", "name": name}, {"id": "u-mail", "name": mail}]
    # round 3 item 5: a matched item's edited title and a label of a person's, both naming someone
    data["items"][4]["title"] = f"Ask {mail} about {name}"
    data["items"][5]["labels"] = sorted(data["items"][5]["labels"] + [f"owner {mail}"])
    data["items"].append({**data["items"][0], "ref": "IAC-9", "id": "u9", "external_source": None, "external_id": None,
                          "title": f"Ask {mail} about {name}", "comments": []})
    w.export.write_text(json.dumps(data))
    code, out = w.run("plan")
    assert code == 0 and name in out and mail in out, "the terminal shows who and what"
    assert f"title differs (Plane 'Ask {mail} about {name}'" in out and f"label owner {mail} differs" in out, out
    committed = [w.local / "real/manifest.json", w.tmp / "migration-manifest.json", w.local / "real/decisions-todo.yaml"]
    for path in committed:
        text = path.read_text()
        assert name not in text and mail not in text and "u-jane" not in text and "Ask " not in text, path
    manifest = json.loads(committed[0].read_text())
    assignees = next(x for x in manifest["blocking"] if x["field"] == "assignees")
    assert mig.person("u-jane") in assignees["plane"] and mig.person("u-mail") in assignees["plane"]
    title = next(x for x in manifest["blocking"] if x["field"] == "title")
    assert title["plane"] == mig.hidden_title(f"Ask {mail} about {name}"), title
    label = next(x for x in manifest["blocking"] if x["field"].startswith("label "))
    assert label["field"] == f"label {mig.hashed('owner ' + mail)}" and label["plane"] == mig.hashed("owner " + mail)
    only = next(x for x in manifest["blocking"] if x["subject"] == "IAC-9")
    assert mig.hidden_title(f"Ask {mail} about {name}") in only["plane"] and "IAC-9" in only["text"]


def test_plane_sync_precondition():
    """The comparison trusts plane-sync for the sync-owned labels and moved copies: the real plan refuses without its
    dry-run report, blocks on any difference or another commit, and binds the report into the manifest (apply
    refuses a changed report); a scratch run needs none."""
    w = World()
    w.plan()
    out = io.StringIO()
    code = mig.main(["plan", "--export", str(w.export)], client=client(w.fake), root=ROOT, local=w.local, git_copy=None,
                    commit=COMMIT, decisions=w.decisions, out=out)
    assert code == 1 and "--plane-sync-report is required" in out.getvalue()
    for counts, says in (({"drift": 2}, "plane-sync shows differences (0 operations, 2 drift"),
                         ({"operations": 1}, "1 operations"), ({"failed": 1}, "1 failed")):
        w.sync_report.write_text(json.dumps(sync_report(**counts)))
        code, text = w.run("plan")
        assert "PROBLEM" in text and says in text, text
        before = len(w.writes())
        code, text = w.run("apply")
        assert code == 1 and "refused:" in text and len(w.writes()) == before, text
    w.sync_report.write_text(json.dumps({**sync_report(), "source_commit": {"commit": "f" * 40}}))
    code, text = w.run("plan")
    assert "rendered at ffffffffffff, this plan at 0123456789ab: run make plane-sync-plan at this commit" in text
    # round 3 item 4: fresh (export, then the report, then the plan), the export's projects, a clean git-owned run
    for change, says in ((dict(generated_at="2026-12-05T11:59:59Z"), "is older than the export"),
                         (dict(generated_at="2099-01-01T00:00:00Z"), "after this plan"),
                         (dict(generated_at=None), "no generated_at"),
                         (dict(generated_at="2026-12-05T12:05:00"), "no generated_at"),
                         (dict(plane={**sync_report()["plane"], "projects": ["HOMEL", "IAC"]}),
                          "project IAC: configured (plane-sync compared it) but not in the export"),
                         (dict(plane={**sync_report()["plane"], "projects": []}),
                          "project HOMEL: in the export but not compared by plane-sync"),
                         (dict(stale_labels=[{"external_id": "TASK-001", "label": "agent:worker-1"}]),
                          "stale label 'agent:worker-1' on TASK-001"),
                         (dict(stale_labels=None), "no stale_labels list"),
                         (dict(ownership="plane"), "a clean run under git ownership"),
                         (dict(harness_clean=False), "a clean run under git ownership")):
        w.sync_report.write_text(json.dumps({**sync_report(), **change}))
        code, text = w.run("plan")
        assert f"PROBLEM" in text and says in text, (change, text)
    # round 4 item 2: host and workspace are recorded, not compared (the export does not carry them)
    w.sync_report.write_text(json.dumps({**sync_report(), "plane": {**sync_report()["plane"], "host": "other.invalid",
                                                                      "workspace": "elsewhere"}}))
    code, text = w.run("plan")
    assert "PROBLEM" not in text, text
    stated = json.loads((w.local / "real/manifest.json").read_text())["plane_sync"]
    assert "other.invalid elsewhere/HOMEL" in stated, stated
    guide = (ROOT / "docs/guides/openproject-migration.md").read_text()
    # round 4 item 3: the expected ownership is one named constant, and the guide ties it to ADR-022
    assert mig.SYNC_OWNERSHIP == "git" and "`SYNC_OWNERSHIP` in `scripts/openproject-migrate.py`" in guide
    adr = next((ROOT / "docs/decisions").glob("ADR-022-*.md")).read_text()
    # never accepted: proposed, then superseded by ADR-030 (TASK-097); plane-sync stays under git until the cutover
    assert re.search(r"^status: (proposed|superseded)$", adr, re.M) and "status: accepted" not in adr \
        and re.search(r"^superseded_by: \[ADR-030\]$", adr, re.M), "ADR-022 changed: review SYNC_OWNERSHIP and this test"
    assert "ADR-022 was never accepted (superseded by ADR-030)" in guide
    assert "The host and workspace are recorded in that statement but not compared, because the export\ndoes not carry them." in guide
    w.sync_report.write_text(json.dumps({**sync_report(), "mode": "apply"}))
    assert "not a plane-sync dry-run report" in w.run("plan")[1]
    w.sync_report.write_text(json.dumps(sync_report()))
    assert w.run("plan")[0] == 0
    w.sync_report.write_text(json.dumps({**sync_report(), "items": 61}))   # another run: same verdict, other bytes
    before = len(w.writes())
    code, text = w.run("apply")
    assert code == 1 and "the inputs differ from the plan's manifest" in text and len(w.writes()) == before, text
    s = World(prefix="scratch-")
    code, text = s.run("plan", "--no-plane-export", export=False)
    assert "--plane-sync-report is required" not in text
    assert json.loads((s.local / "scratch/manifest.json").read_text())["plane_sync"] == "not required (scratch run)"


def test_description_recomputed():
    """The description check recomputes what plane-sync renders from Git (as tests/plane-sync.py's verify does): an
    edit whose stored digest was recomputed to match, which a stored-digest comparison accepts, is a conflict."""
    record = next(r for r in RECORDS if r["program"])
    original = synced_html(record["id"])
    edited = original.replace("</p>", " changed in Plane</p>", 1)
    state = plane_description.inspect(edited)
    forged = edited.replace(f"sha256:{state['stored_body']}/", f"sha256:{state['body']}/", 1)
    forged_state = plane_description.inspect(forged)
    assert forged_state["stored_body"] == forged_state["body"] and forged_state["meta_ok"], "consistent digests"
    check = mig.description_checker(ROOT)
    item = {"ref": "HOMEL-1", "description_html": original, "description_text": "x"}
    assert mig.description_line(record, item, check) is None, "an unedited description is what Git renders"
    found = mig.description_line(record, {**item, "description_html": forged}, check)
    assert found and found["kind"] == "CONFLICT" and "differs from the task file" in found["text"], found
    found = mig.description_line(record, {**item, "description_html": "<p>typed in Plane</p>"}, check)
    assert found and "not written by the sync" in found["text"]


def test_withheld_title():
    """Round 4 item 6: a withheld record's Git title (private or credential-flagged) reaches the title-conflict line
    only as a hash, in git and in text."""
    records = copy.deepcopy(RECORDS)
    record = next(r for r in records if r["program"])
    record["withheld"] = "it looks like it holds a credential (scripts/wiki-export.py SENSITIVE)"
    record["title"] = "Rotate the deploy key of jane.person@example.org"
    data = json.loads(plane_export().read_text())
    next(i for i in data["items"] if i["external_id"] == record["id"])["title"] = "Renamed in Plane"
    lines = mig.cross_check(records, data, oc.load(), lambda html, task: {"description_verified": True})[1]
    title = next(x for x in lines if x["subject"] == record["id"] and x["field"] == "title")
    assert title["git"] == mig.hidden_title(record["title"]) and title["plane"] == mig.hidden_title("Renamed in Plane")
    committed = json.dumps({k: v for k, v in title.items() if not k.startswith("_")})
    assert "deploy key" not in committed and "jane.person" not in committed and "Rotate" not in committed, committed
    assert "deploy key" not in title["_display"], "nor on the terminal"
    other = next(r for r in copy.deepcopy(RECORDS) if r["program"] and r["id"] != record["id"])
    data2 = json.loads(plane_export().read_text())
    next(i for i in data2["items"] if i["external_id"] == other["id"])["title"] = "Renamed in Plane"
    line2 = next(x for x in mig.cross_check([other], data2, oc.load(), lambda h, t: {"description_verified": True})[1]
                 if x["field"] == "title")
    assert line2["git"] == other["title"], "a published record's Git title is public and stays readable"


def test_bound_manifest():
    """The export is mandatory; the manifest binds commit, export, decisions and attachments; apply and verify refuse
    when anything changed since the plan; the committed copy holds no description or withheld title."""
    w = World()
    for command in ("plan", "apply", "verify"):
        code, out = w.run(command, export=False)
        assert code == 1 and "--export is required" in out, out
    code, out = w.run("plan", "--no-plane-export")
    assert code == 1 and "scratch hierarchy only" in out
    code, out = w.run("plan", "--decisions", str(w.decisions))
    assert code == 1 and "the real run uses the committed" in out
    w.plan()
    stored = (w.local / "real/manifest.json").read_text()
    manifest = json.loads(stored)
    assert manifest["inputs"] == {"commit": COMMIT, "export_sha256": hashlib.sha256(w.export.read_bytes()).hexdigest(),
                                  "plane_sync_report_sha256": hashlib.sha256(w.sync_report.read_bytes()).hexdigest(),
                                  "decisions_sha256": hashlib.sha256(w.decisions.read_bytes()).hexdigest(), "attachments_sha256": None}
    assert manifest["plane_sync"] == (f"plane-sync dry run at {COMMIT[:12]}, 2026-12-05T12:05:00Z, plane.example.invalid "
                                      "homelab-iac/HOMEL: 0 operations, 0 drift, 0 conflicts, 0 failed, 0 stale labels")
    # the committed copy: the same bytes, its hash, no description text
    copy_text = (w.tmp / "migration-manifest.json").read_text()
    assert copy_text == stored
    assert (w.tmp / "migration-manifest.sha256").read_text().split()[0] == hashlib.sha256(stored.encode()).hexdigest()
    for record in RECORDS[:20]:
        body = record["description"].split("\n## ", 1)[-1][:80]
        assert len(body) < 20 or body not in copy_text
    assert all(e["description_sha256"] and e["title_sha256"] for e in manifest["expected"].values())
    writes = len(w.writes())
    # a changed export, a decisions file written after the plan, a hand-edited manifest: refused, nothing written
    changed = json.loads(w.export.read_text())
    changed["items"][0]["comments"].append({"author_id": "u", "author": "X", "at": "2026-12-06T00:00:00Z", "key": None,
                                            "source": None, "text": "late"})
    other = w.tmp / "plane-export-later.json"
    other.write_text(json.dumps(changed))
    code, out = w.run("apply", "--export", str(other))
    assert code == 1 and "the inputs differ from the plan's manifest" in out and "inputs" in out, out
    decided = w.decisions.read_bytes()
    w.decisions.write_text("format: x\n")
    code, out = w.run("apply")
    assert code == 1 and "inputs" in out
    w.decisions.write_bytes(decided)
    tampered = json.loads(stored)
    tampered["expected"][RECORDS[3]["id"]]["status"] = "Done" if RECORDS[3]["status"] != "Done" else "Ready"
    (w.local / "real/manifest.json").write_text(json.dumps(tampered, indent=1, sort_keys=True) + "\n")
    for command in ("apply", "verify"):
        code, out = w.run(command)
        assert code == 1 and f"expected.{RECORDS[3]['id']}" in out, out
    assert len(w.writes()) == writes
    # unchanged inputs: apply goes ahead; the stored manifest renders at the plan's commit, whatever HEAD is now
    (w.local / "real/manifest.json").write_text(stored)
    code = mig.main(["apply", "--export", str(w.export), "--plane-sync-report", str(w.sync_report)], client=client(w.fake), root=ROOT, local=w.local,
                         git_copy=w.git_copy, commit="f" * 40, decisions=w.decisions, out=io.StringIO())
    assert code == 0
    # a scratch run may go without an export
    s = World(prefix="scratch-")
    code, out = s.run("plan", "--no-plane-export")
    assert code == 0 and "skipped    no Plane export given" in out and "UNSUPPORTED" not in out
    own = s.tmp / "scratch-decisions.yaml"
    own.write_text(yaml.safe_dump({"format": mig.DECISIONS_FORMAT, "attachments": s.counted(0), "decisions": []}))
    code, out = s.run("plan", "--decisions", str(own))
    assert code == 0 and "PROBLEM" not in out and out.count("[UNDECIDED]") == len(mig.PLANE_FACTS), out
    assert json.loads((s.local / "scratch/manifest.json").read_text())["inputs"]["decisions_sha256"] == \
        hashlib.sha256(own.read_bytes()).hexdigest()
    assert not (s.tmp / "migration-manifest.json").exists(), "a scratch plan writes no committed copy"


def test_uncertain_posts():
    """OpenProject commits a POST and the answer is lost (timeout) or replaced (502): every object class is looked up
    again and adopted, never created twice; the client never repeats a POST except after 429."""
    first = next(r for r in RECORDS if r["program"])
    dependent = next(r for r in RECORDS if r["depends_on"])
    for status in (None, 502):
        w = World()
        export = plane_export(tmp=w.tmp)
        files = attachments_manifest(first["id"], w.tmp)
        w.plan("--export", str(export), "--attachments", str(files), attachments=1)
        w.fake.fail_after_commit("POST", "/work_packages$", status, 2)
        w.fake.fail_after_commit("POST", "/relations$", status, 1)
        w.fake.fail_after_commit("POST", "/activities$", status, 1)
        w.fake.fail_after_commit("POST", "/attachments$", status, 1)
        code, out = w.run("apply", "--export", str(export), "--attachments", str(files))
        assert code == 0, out
        assert w.fake.committed_then_failed == 5 and out.count("adopted    ") == 5, out
        ids = [wp[w.field("Task identifier")] for wp in w.fake.work_packages.values()]
        assert len(ids) == len(set(ids)) == len(RECORDS), "one work package per record"
        assert len(w.fake.relations) == sum(len(r["depends_on"]) for r in RECORDS), "one relation per pair"
        assert len(w.fake.activities) == 1 and len(w.fake.attachments) == 1
        assert dependent["id"]  # the relation adopted belongs to a record with dependencies
        writes = len(w.writes())
        assert w.run("apply", "--export", str(export), "--attachments", str(files))[0] == 0
        assert len(w.writes()) == writes
    # the client: a POST answered 503 is sent once (Uncertain); answered 429 it is retried
    fake = structured()
    c = client(fake)
    fake.log.clear()
    fake.fail("POST", "/labels$", 503, 1)
    try:
        c.post("labels", {"name": mig.plain("x")})
        raise AssertionError("must raise")
    except op.Uncertain as error:
        assert error.status == 503
    assert sum(1 for m, url, _ in fake.log if m == "POST" and url.endswith("/labels")) == 1
    fake.fail("POST", "/labels$", 429, 2)
    c.post("labels", {"name": mig.plain("y")})
    assert sum(1 for m, url, _ in fake.log if m == "POST" and url.endswith("/labels")) == 4
    # a GET is still retried on 5xx
    fake.fail("GET", "/statuses$", 503, 2)
    assert c.collection("statuses")


def test_scratch_and_history():
    w = World(prefix="scratch-")
    assert {p["identifier"] for p in w.fake.projects.values()} >= {"scratch-dokulab-program", "scratch-homelab-iac"}
    w.plan()
    code, out = w.run("apply", "--limit", "1")
    assert code == mig.EXIT_CHECKPOINT
    wp = next(iter(w.fake.work_packages.values()))
    assert "createdAt" not in wp, "a non-administrator cannot set the creation time"
    assert re.search(r"\*Migrated from Git \(TASK-095\): task record created \d{4}\\-\d\d\\-\d\d", wp["description"]["raw"])
    # the migration runs as the service account, never as an administrator
    out = io.StringIO()
    code = mig.main(["apply", "--prefix", "scratch-", "--export", str(w.export)], client=admin_client(w.fake), root=ROOT,
                    local=w.local, git_copy=None, commit=COMMIT, decisions=w.decisions, out=out)
    assert code == 1 and "a non-administrator service account (OPENPROJECT_MIGRATION_TOKEN" in out.getvalue()
    migration_user = next(u["id"] for u in w.fake.users.values() if u["login"] == "dokulab-migration")
    assert op.href_id(wp["_links"]["author"]) == str(migration_user) and not w.fake.users[migration_user]["admin"]
    project = op.href_id(wp["_links"]["project"])
    assert w.fake.projects[int(project)]["identifier"].startswith("scratch-")
    assert (w.local / "scratch/mapping.json").exists() and not w.git_copy.exists(), "a scratch run has no Git copy"
    assert all(q["name"].startswith("[scratch] ") for q in w.fake.queries.values())


def test_wiring():
    makefile = (ROOT / "Makefile").read_text()
    for target in ("openproject-migrate-check", "openproject-migrate-plan", "openproject-migrate-apply", "openproject-migrate-verify"):
        assert re.search(rf"^{target}:", makefile, re.M), target
    assert 'test "$(OPENPROJECT_MIGRATE_APPROVED)" = yes' in makefile
    assert "tests/openproject-migrate.py" in (ROOT / ".forgejo/workflows/validate.yml").read_text()
    assert "openproject-migrate" in (ROOT / "harness.yaml").read_text()
    assert "openproject-migrate" in (ROOT / "AGENTS.md").read_text()
    answer = reaper.run(["make", "--no-print-directory", "openproject-migrate-apply", "DOKU_SECRETS=/bin/false"], cwd=ROOT,
                        capture_output=True, text=True, timeout=60, env={"PATH": "/usr/bin:/bin", "TMPDIR": os.environ["TMPDIR"]})
    assert answer.returncode != 0 and "OPENPROJECT_MIGRATE_APPROVED=yes" in answer.stderr
    source = (ROOT / "scripts/openproject-migrate.py").read_text()
    assert "eval(" not in source and "exec(" not in source
    assert source.count("subprocess.run(") == 1, "git rev-parse only"


def main():
    tests = (test_renderer_on_real_records, test_publication_filter, test_plan_is_a_dry_run, test_apply_idempotent_and_verify,
             test_resume_from_checkpoint, test_duplicates_conflicts_and_refusals, test_decisions, test_verify_depth, test_escaping,
             test_quiet_writes_and_forged_keys, test_rerun_after_closing, test_target_versions_rerun, test_ignored_field_stops,
             test_fake_is_strict, test_plane_facts,
             test_text_into_openproject, test_gfm_fence_opener, test_gfm_bypasses, test_gfm_rule, test_gfm_rule_a, test_text_corpus, test_quoted_line_ends, test_attachment_names, test_relation_graph, test_personal_data,
             test_plane_sync_precondition, test_description_recomputed, test_withheld_title,
             test_bound_manifest, test_uncertain_posts,
             test_scratch_and_history, test_wiring)
    for test in tests:
        if len(sys.argv) < 2 or test.__name__ in sys.argv[1:]:
            WORLDS.clear()
            test()
            if test.__name__ not in EXPECTS_DROPS:
                dropped = [x for w in WORLDS for x in w.fake.ignored]
                assert not dropped, f"{test.__name__}: OpenProject would have ignored {dropped[:3]}"
    print("PASS: openproject-migrate (renderer on the real task records, the wiki export's publication filter; dry run "
          "and manifest; apply: work packages, relations, versions, labels, quoted comments, attachments with SHA-256, "
          "closed milestones; idempotence; resume from a checkpoint; duplicate, conflicts, Plane-only item, checksum "
          "mismatch, 5xx refused; verify 0/2/1; decisions: every Plane difference blocks until decided, Git wins "
          "with the Plane value kept as a note, a changed value voids its decision; scratch hierarchy; Make and CI "
          "wiring)")


if __name__ == "__main__":
    main()
