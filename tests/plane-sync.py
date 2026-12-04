#!/usr/bin/env python3
"""Offline: the program tasks become a doku-plane items file that the package itself accepts.

The items file of the real tasks/ passes doku-plane's load_items and the options the Make targets use; every
status and stage in tasks/ maps; a fixture backlog with each field gives the committed expected file byte for byte,
twice; unknown values are errors and write nothing; the Make targets keep the approval gate, the lock and the API
key out of every command line (fake doku-secrets and doku-plane; nothing is contacted).
"""
import contextlib
import fcntl
import io
import importlib.metadata
import importlib.util
import json
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/plane-sync"
spec = importlib.util.spec_from_file_location("plane_sync", ROOT / "scripts/plane-sync.py")
ps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ps)

import doku_plane  # noqa: E402  (installed by make setup-controller from requirements-doku.txt)
from doku_plane import SyncOptions, load_items  # noqa: E402

PLACEHOLDER = "PLACEHOLDER-PLANE-KEY-0123456789"
SOURCE = "homelab-iac/tasks"
MAKEFILE = (ROOT / "Makefile").read_text()


def make_flags():
    """The doku-plane flags of the Make targets, as one argument list (the quoted $$ variables left as names)."""
    block = re.search(r"^PLANE_SYNC_FLAGS := (.*?)\n(?=\S)", MAKEFILE, re.M | re.S).group(1)
    source = re.search(r"^PLANE_SYNC_SOURCE := (\S+)$", MAKEFILE, re.M).group(1)
    return shlex.split(block.replace("\\\n", " ").replace("$(PLANE_SYNC_SOURCE)", source))


def options_of(flags):
    prefixes = tuple(flags[i + 1] for i, f in enumerate(flags) if f == "--owned-label-prefix")
    return SyncOptions(external_source=flags[flags.index("--external-source") + 1], owned_label_prefixes=prefixes,
                       state_policy=flags[flags.index("--state-policy") + 1], create_labels="--create-labels" in flags)


def write_task(root, tid, **meta):
    meta = {"id": tid, "title": f"Task {tid}", "summary": "s", "type": "task", "status": "in-progress",
            "priority": "medium", "program": {"repo": "homelab-iac", "stage": "implementation"}, **meta}
    meta = {k: v for k, v in meta.items() if v is not ...}  # ... drops a key; None writes null
    (root / "tasks").mkdir(exist_ok=True)
    (root / "tasks" / f"{tid}-x.md").write_text("---\n" + json.dumps(meta) + "\n---\n\n# x\n")


def test_package_pin():
    pinned = re.search(r"^doku-plane==([0-9.]+)", (ROOT / "requirements-doku.txt").read_text(), re.M).group(1)
    assert importlib.metadata.version("doku-plane") == doku_plane.__version__ == pinned, "the pinned doku-plane is installed"


def test_flags_and_prefixes():
    flags = make_flags()
    assert flags[flags.index("--external-source") + 1] == SOURCE, "namespaced, never changed after the first apply"
    assert flags[flags.index("--state-policy") + 1] == "own", "tasks/ owns the state until an ADR says otherwise"
    assert "--create-labels" in flags and "--create-states" not in flags and "--move-orphans" not in flags
    options = options_of(flags)
    assert options.owned_label_prefixes == ps.LABEL_PREFIXES, "the script writes labels only in the owned namespaces"
    options.validate()
    # The installed CLI's own parser accepts the targets' flags for both commands.
    from doku_plane.cli import build_parser
    concrete = [{"$$PLANE_URL": "https://plane.doku-lab.net", "$$PLANE_WORKSPACE": "homelab-iac",
                 "$$PLANE_PROJECT": "HOMEL", "$(PLANE_SYNC_ITEMS)": "items.json"}.get(f, f) for f in flags]
    for command in ("plan", "apply"):
        parsed = build_parser().parse_args([command, *concrete])
        assert parsed.owned_label_prefix == list(ps.LABEL_PREFIXES) and parsed.state_policy == "own" and parsed.create_labels
    for variable, value in (("PLANE_URL", "https://plane.doku-lab.net"), ("PLANE_WORKSPACE", "homelab-iac"),
                            ("PLANE_PROJECT", "HOMEL")):
        assert f"\n{variable} := {value}\n" in MAKEFILE, f"{variable}: := so that the environment cannot retarget a run"
    assert "PLANE_API_KEY" not in " ".join(flags), "the key never on a command line"


def test_fixture():
    expected = (FIXTURE / "expected-items.json").read_text()
    document, errors = ps.build(FIXTURE)
    assert errors == [], errors
    assert ps.render(document) == expected, "fixture output differs from tests/fixtures/plane-sync/expected-items.json"
    items = {i["external_id"]: i for i in document["items"]}
    assert "TASK-800" not in items, "a task without a program block is not published"
    full = items["TASK-901"]
    assert full["priority"] == "urgent" and full["state"] == "In Progress"
    assert full["labels"] == ["milestone:M017", "repo:doku-example-sdk", "repo:homelab-iac", "stage:implementation"]
    assert full["blocked_by"] == ["TASK-902"], "only published ids; TASK-800 (no program) and TASK-999 (absent) dropped"
    assert list(full["metadata"]) == list(ps.METADATA_KEYS) and "workspace" not in full["metadata"]
    assert full["description"].endswith("(https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-901-every-field.md)")
    assert {k: items[k]["state"] for k in items} == {"TASK-901": "In Progress", "TASK-902": "Done", "TASK-903": "In Progress",
                                                     "TASK-904": "Todo", "TASK-905": "Todo", "TASK-906": "Cancelled"}
    assert items["TASK-903"]["labels"][1:3] == ["repo:forgejo", "repo:homelab-iac"]
    assert items["TASK-906"]["blocked_by"] == [], "a task never blocks itself"
    assert items["TASK-902"]["metadata"]["artifacts"] == [] and items["TASK-902"]["metadata"]["ci"] == "none"
    parsed = load_items(document)
    options_of(make_flags()).validate(parsed)
    rendered = doku_plane.render_description(parsed.items[0])
    assert "<strong>pr</strong>: <a href=" in rendered and "<code>code</code>" in rendered

    # Deterministic through the command line: two runs, identical bytes, and equal to the expected file.
    with tempfile.TemporaryDirectory() as tmp:
        outputs = []
        for n in (1, 2):
            out = Path(tmp) / f"items-{n}.json"
            result = subprocess.run([sys.executable, str(ROOT / "scripts/plane-sync.py"), "--root", str(FIXTURE), "--output", str(out)],
                                    capture_output=True, text=True)
            assert result.returncode == 0, result.stderr
            assert "6 items; states Cancelled 1, Done 1, In Progress 2, Todo 2" in result.stderr, result.stderr
            outputs.append(out.read_bytes())
        assert outputs[0] == outputs[1] == expected.encode()


def test_real_tasks():
    document, errors = ps.build(ROOT)
    assert errors == [], errors
    assert ps.render(document) == ps.render(ps.build(ROOT)[0]), "deterministic"
    parsed = load_items(json.loads(ps.render(document)))
    options_of(make_flags()).validate(parsed)
    published = {i["external_id"] for i in document["items"]}
    program_tasks = {m["id"] for m in ps.program_board.load(ROOT) if "program" in m}
    assert published == program_tasks and published, "every task with a program block, and only those"
    ids = [i["external_id"] for i in document["items"]]
    assert ids == sorted(ids, key=ps.task_number)
    for item in document["items"]:
        assert item["state"] in set(ps.STATES.values()) and item["blocked_by"] == sorted(set(item["blocked_by"]) & published, key=ps.task_number)
        assert all(label.startswith(ps.LABEL_PREFIXES) for label in item["labels"])
    # Every status, stage and priority of a published task has a mapping and an admitted status/stage pair.
    for meta in ps.program_board.load(ROOT):
        if not isinstance(meta.get("program"), dict):
            continue
        stage = meta["program"].get("stage", "planned")
        assert meta.get("status") in ps.STATES and meta.get("priority") in ps.PRIORITIES, meta["id"]
        assert stage in ps.STATUS_STAGES[meta["status"]], (meta["id"], meta["status"], stage)


def test_errors():
    cases = [
        ({"status": "paused"}, "status 'paused' has no Plane state"),
        ({"priority": "urgent"}, "priority 'urgent' has no Plane priority"),
        ({"priority": ...}, "priority must be a string, not NoneType"),
        ({"priority": ["high"]}, "priority must be a string, not list"),
        ({"status": {"a": 1}}, "status must be a string, not dict"),
        ({"status": ["in-progress"]}, "status must be a string, not list"),
        ({"program": []}, "program must be a mapping, not list"),
        ({"program": "homelab-iac"}, "program must be a mapping, not str"),
        ({"program": {"repo": "homelab-iac", "stage": ["review"]}}, "program.stage must be a string"),
        ({"program": {"repo": "homelab-iac", "stage": "review", "agent": {"a": 1}}}, "program.agent must be a plain value"),
        ({"program": {"repo": "homelab-iac", "ci": ""}}, "program block cannot be checked"),
        ({"depends_on": "TASK-001"}, "depends_on must be a list"),
        ({"status": "planned", "program": {"repo": "homelab-iac", "stage": "review"}}, "status planned contradicts program.stage review"),
        ({"status": "blocked", "program": {"repo": "homelab-iac", "stage": "planned"}}, "status blocked contradicts program.stage planned"),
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
            out = root / "out" / "items.json"
            with contextlib.redirect_stderr(io.StringIO()) as stderr:
                assert ps.main(["--root", tmp, "--output", str(out)]) == 1, meta
            assert "no items file written" in stderr.getvalue()
            assert not out.exists(), "nothing written on an error"
            _, errors = ps.build(root)
            assert any(expected in e and e.startswith("TASK-002") for e in errors), (meta, errors)

    # program: null is no program block, for both scripts: not published, not on the board, no error.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_task(root, "TASK-001")
        write_task(root, "TASK-002", program=None)
        document, errors = ps.build(root)
        assert errors == [] and [i["external_id"] for i in document["items"]] == ["TASK-001"]
        tasks = ps.program_board.load(root)
        assert all(ps.program_board.problems(m) == [] for m in tasks)
        assert "TASK-002" not in ps.program_board.board(tasks, show_all=True)

    # A failed write leaves neither the output nor a temporary file behind.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_task(root, "TASK-001")
        out = root / "out" / "items.json"

        def refuse(*_):
            raise OSError("disk full")
        saved, ps.os.replace = ps.os.replace, refuse
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                ps.main(["--root", tmp, "--output", str(out)])
        except OSError:
            pass
        else:
            raise AssertionError("the write error is not swallowed")
        finally:
            ps.os.replace = saved
        assert list((root / "out").iterdir()) == [], list((root / "out").iterdir())


def fakes(tmp):
    log = tmp / "calls.log"
    secrets = tmp / "doku-secrets"
    # Logs its arguments; with EXEC=1 puts the key in the environment and runs the command after `--`, like the real one.
    secrets.write_text(f'#!/bin/sh\nfor a in "$@"; do printf "secrets %s\\n" "$a"; done >> "{log}"\n'
                       'if [ -n "$EXEC" ]; then while [ "$1" != "--" ]; do shift; done; shift; '
                       f'PLANE_API_KEY={PLACEHOLDER} exec "$@"; fi\n')
    plane = tmp / "doku-plane"
    plane.write_text(f'#!/bin/sh\nfor a in "$@"; do printf "plane %s\\n" "$a"; done >> "{log}"\n'
                     f'[ "$PLANE_API_KEY" = "{PLACEHOLDER}" ] && echo "plane key-in-environment" >> "{log}"\n'
                     'echo \'{"summary": {"operations": 0}}\'\n')
    for fake in (secrets, plane):
        fake.chmod(0o755)
    return log, secrets, plane


def test_make_targets():
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        log, secrets, plane = fakes(tmp)
        items, lock = tmp / "items.json", tmp / "plane-sync.lock"

        def make(*args, execute=False, environment=None):
            log.write_text("")
            env = {"PATH": "/usr/bin:/bin", "HOME": directory, **({"EXEC": "1"} if execute else {}), **(environment or {})}
            result = subprocess.run(["make", "--no-print-directory", "-s", f"DOKU_SECRETS={secrets}", f"DOKU_PLANE={plane}",
                                     f"PLANE_SYNC_ITEMS={items}", f"PLANE_SYNC_LOCK={lock}", "PLANE_SYNC_LOCK_WAIT=0", *args],
                                    cwd=ROOT, capture_output=True, text=True, env=env)
            calls = [line.split(" ", 1) for line in log.read_text().splitlines()]
            assert PLACEHOLDER not in result.stdout + result.stderr + log.read_text().replace(f"PLANE_API_KEY={PLACEHOLDER}", "")
            return result, calls

        # The gate: no apply without approval, nothing called.
        result, calls = make("plane-sync-apply")
        assert result.returncode != 0 and "PLANE_SYNC_APPROVED=yes" in result.stderr and calls == []
        result, calls = make("plane-sync-apply", "PLANE_SYNC_APPROVED=no")
        assert result.returncode != 0 and calls == []

        # The dry run shows doku-secrets with /plane only, and the flags.
        result, _ = make("-n", "plane-sync-plan")
        assert result.returncode == 0, result.stderr
        assert f"{secrets} run /plane -- {plane} plan --items {items}" in result.stdout, result.stdout
        assert "flock -w" in result.stdout and "--state-policy own" in result.stdout

        expected = ["--items", str(items), "--url", "https://plane.doku-lab.net", "--workspace", "homelab-iac",
                    "--project", "HOMEL", "--external-source", SOURCE, "--owned-label-prefix", "repo:",
                    "--owned-label-prefix", "stage:", "--owned-label-prefix", "milestone:", "--state-policy", "own",
                    "--create-labels"]
        for target, extra, command in (("plane-sync-plan", (), "plan"), ("plane-sync-apply", ("PLANE_SYNC_APPROVED=yes",), "apply")):
            result, calls = make(target, *extra, execute=True)
            assert result.returncode == 0, result.stderr
            assert [a for who, a in calls if who == "secrets"] == ["run", "/plane", "--", str(plane), command, *expected]
            assert [a for who, a in calls if who == "plane"] == [command, *expected, "key-in-environment"], calls
            assert json.loads(items.read_text()) == ps.build(ROOT)[0], "the items file of the real tasks/"

        # A value left exported in the shell (the names doku-plane reads) never retargets a run.
        shell = {"PLANE_URL": "https://plane.other.example", "PLANE_WORKSPACE": "other", "PLANE_PROJECT": "OTHER",
                 "PLANE_SYNC_SOURCE": "other/tasks"}
        result, calls = make("plane-sync-plan", execute=True, environment=shell)
        assert result.returncode == 0, result.stderr
        assert [a for who, a in calls if who == "plane"] == ["plan", *expected, "key-in-environment"], calls
        # A command-line override still applies (and is checked).
        result, calls = make("plane-sync-plan", "PLANE_WORKSPACE=lab", execute=True)
        assert result.returncode == 0 and ["plane", "lab"] in calls, calls

        # The items file is not written: doku-plane never runs (set -e, pipefail).
        result, calls = make("plane-sync-plan", "PLANE_SYNC=false", execute=True)
        assert result.returncode != 0 and calls == [], (result.returncode, calls)
        result, calls = make("plane-sync-apply", "PLANE_SYNC_APPROVED=yes", f"PLANE_SYNC={sys.executable} -c 'raise SystemExit(1)'", execute=True)
        assert result.returncode != 0 and calls == [], (result.returncode, calls)

        # The offline preview never touches the file a locked plan or apply reads, and needs no lock.
        items.unlink()
        preview = tmp / "preview.json"
        with open(lock, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            result, calls = make("plane-sync-items", f"PLANE_SYNC_PREVIEW={preview}")
        assert result.returncode == 0 and calls == [] and preview.exists() and not items.exists(), result.stderr
        assert json.loads(preview.read_text()) == ps.build(ROOT)[0]

        # Operator input is checked whole before anything runs.
        for bad in ("PLANE_PROJECT=HOMEL; id", "PLANE_URL=http://plane.doku-lab.net", "PLANE_URL=https://x/api/v1",
                    "PLANE_WORKSPACE=../other", "PLANE_SYNC_LOCK_WAIT=soon"):
            result, calls = make("plane-sync-plan", bad, execute=True)
            assert result.returncode != 0 and calls == [], bad

        # Two runs never overlap: with the lock held, a run fails without calling anything.
        with open(lock, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            result, calls = make("plane-sync-plan", execute=True)
            assert result.returncode != 0 and "another plane-sync run" in result.stderr and calls == [], result.stderr

    section = MAKEFILE[MAKEFILE.index("# Program tasks in Plane"):MAKEFILE.index(".PHONY: plane-sync-check")]
    assert "secrets" + ".py" not in section and "PLANE_API_KEY=" not in section
    preview_recipe = MAKEFILE[MAKEFILE.index("\nplane-sync-items:"):].split("\n\n", 1)[0]
    assert "PLANE_SYNC_ITEMS" not in preview_recipe and "PLANE_SYNC_PREVIEW" in preview_recipe


def test_ci():
    workflow = (ROOT / ".forgejo/workflows/validate.yml").read_text()
    assert "run: .venv/bin/python tests/plane-sync.py" in workflow
    harness = (ROOT / "harness.yaml").read_text()
    offline = harness[harness.index("- name: offline-tests"):].split("- name:", 2)[1]
    assert " plane-sync" in offline


def main():
    for test in (test_package_pin, test_flags_and_prefixes, test_fixture, test_real_tasks, test_errors, test_make_targets, test_ci):
        test()
    document = ps.build(ROOT)[0]
    print(f"PASS: plane-sync ({ps.summary(document)}); fixture byte-identical twice; load_items accepts it; Make gate, "
          "lock and key-only-in-environment hold")


if __name__ == "__main__":
    main()
