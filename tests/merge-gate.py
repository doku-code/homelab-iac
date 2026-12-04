"""Offline: the merge gate, the lead's integration path, the pre-push hook and Make's default goal (TASK-064).

Runs scripts/merge-gate.sh and scripts/lead-integrate.sh only against toy repositories in a temporary directory,
with stubs for sudo, the gate and the remote (a local bare repository); nothing leaves the machine.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap

import yaml

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "scripts/merge-gate.sh"
STEPS = ROOT / "scripts/merge-gate-steps.py"
INTEGRATE = ROOT / "scripts/lead-integrate.sh"
HOOK = ROOT / ".githooks/pre-push"
INSTALL_HOOKS = ROOT / "scripts/install-hooks.sh"


def load_steps_module():
    spec = importlib.util.spec_from_file_location("merge_gate_steps", STEPS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and not k.startswith("MERGE_GATE")}
    env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1", MERGE_GATE_PYTHON=sys.executable,
               MERGE_GATE_TMPDIR=str(tmp), LC_ALL="C")
    return env


def commit_all(repo, env, message):
    git(repo, env, "add", "-A")
    git(repo, env, "commit", "-q", "-m", message)
    return git(repo, env, "rev-parse", "HEAD")


# ── 1. the step parser against the real workflows ────────────────────────────────────────────────────────────
def check_real_workflows(steps_module):
    m = steps_module
    workflow_dir = ROOT / m.WORKFLOW_DIR
    files = sorted(p.name for p in workflow_dir.glob("*.yml"))
    for name in files:
        assert (name in m.GATED) != (name in m.NOT_GATED), f"{name}: exactly one of GATED or NOT_GATED"
    for name, reason in m.NOT_GATED.items():
        assert name in files and len(reason) > 20, name
    for name in m.GATED:
        assert m.triggers_on_push_to_main(m.load(ROOT, name)), f"{name} is gated but does not run on a push to main"
    # The two workflows the brief names, in CI's order.
    assert m.GATED == ("validate.yml", "harness-docs-validate.yml")

    steps = m.plan(ROOT)
    expected = []
    for name in m.GATED:
        for job in m.load(ROOT, name)["jobs"].values():
            expected += [(name, s) for s in job["steps"]]
    assert len(steps) == len(expected), "every workflow step appears in the plan exactly once"
    used_skips = set()
    for entry, (workflow, raw) in zip(steps, expected):
        assert entry["workflow"] == workflow and entry["name"] == raw["name"], (entry["name"], raw.get("name"))
        key = (workflow, raw["name"])
        if key in m.SKIPS:
            used_skips.add(key)
            assert entry["action"] == "skip" and len(entry["reason"]) > 20, key
            # A skip only ever covers machine setup: a checkout action, or a run that installs into the system.
            text = raw.get("run", "")
            assert "uses" in raw or any(marker in text for marker in (
                "apt-get install", "/usr/local/bin", "/opt/")), f"{key} is not machine setup"
        else:
            # Every step that is not explicitly skipped is run, with its own script.
            assert entry["action"] == "run", key
            script = raw["run"]
            for old, new in m.SUBSTITUTIONS.get(workflow, []):
                script = script.replace(old, new)
            assert entry["script"] == script, key
    assert used_skips == set(m.SKIPS), f"stale skips: {set(m.SKIPS) - used_skips}"
    for workflow, pairs in m.SUBSTITUTIONS.items():
        for old, _new in pairs:
            assert any(old in raw.get("run", "") for wf, raw in expected if wf == workflow
                       and (wf, raw["name"]) not in m.SKIPS), f"stale substitution {old}"
            assert not any(old in e.get("script", "") for e in steps), old
    # Every test the Validate workflow names is run by some step (the first incident of the day).
    validate = (workflow_dir / "validate.yml").read_text()
    scripts = "\n".join(e["script"] for e in steps if e["action"] == "run")
    for test in set(__import__("re").findall(r"tests/[a-z0-9_-]+\.py", validate)):
        assert test in scripts, test
    assert "tests/merge-gate.py" in scripts, "validate.yml runs this test"

    with tempfile.TemporaryDirectory() as out:
        m.emit(steps, Path(out))
        rows = [line.split("\t") for line in (Path(out) / "plan.tsv").read_text().splitlines()]
        run_rows = [r for r in rows if r[1] == "run"]
        assert len(run_rows) == sum(e["action"] == "run" for e in steps)
        assert len([r for r in rows if r[1] == "skip"]) == len(m.SKIPS)
        for row, entry in zip(run_rows, [e for e in steps if e["action"] == "run"]):
            rendered = Path(row[3]).read_text()
            assert entry["script"] in rendered and all(f"export {k}=" in rendered for k in entry["env"]), row

    listing = run([sys.executable, str(STEPS), "--root", str(ROOT), "--list"], ROOT, os.environ).stdout
    assert listing.count(" run  ") == len(run_rows) and listing.count(" skip ") == len(m.SKIPS)


def check_parser_refusals(steps_module, tmp: Path):
    m = steps_module
    base = {"on": {"push": {"branches": ["main"]}}, "jobs": {"j": {"runs-on": "x", "steps": []}}}
    cases = {
        "condition": {"name": "c", "run": "true", "if": "always()"},
        "action": {"name": "a", "uses": "https://example.invalid/some-action@v1"},
        "expression": {"name": "e", "run": "echo ${{ secrets.X }}"},
        "shell": {"name": "s", "run": "print(1)", "shell": "python"},
    }
    for label, step in cases.items():
        root = tmp / f"refuse-{label}"
        (root / m.WORKFLOW_DIR).mkdir(parents=True)
        for name in m.GATED:
            data = yaml.safe_load(yaml.safe_dump(base))
            if name == "validate.yml":
                data["jobs"]["j"]["steps"] = [step]
            (root / m.WORKFLOW_DIR / name).write_text(yaml.safe_dump(data))
        try:
            m.plan(root)
        except m.PlanError as error:
            assert "validate.yml" in str(error), error
        else:
            raise AssertionError(f"the parser accepted a step with {label}")


# ── 2. the gate on a toy repository ───────────────────────────────────────────────────────────────────────────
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
    steps:
      - name: Check out repository
        uses: https://code.forgejo.org/actions/checkout@v6.0.0
      - name: first
        run: echo first >> "$MARKS/order"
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
      - name: Install Python
        run: apt-get install -y python3
      - name: docs
        run: echo docs >> "$MARKS/order"
"""


def check_gate(tmp: Path):
    env = toy_env(tmp)
    marks = tmp / "marks"
    marks.mkdir()
    env["MARKS"] = str(marks)
    repo = tmp / "toy-gate"
    (repo / "scripts").mkdir(parents=True)
    (repo / ".forgejo/workflows").mkdir(parents=True)
    shutil.copy(STEPS, repo / "scripts/merge-gate-steps.py")
    (repo / ".forgejo/workflows/harness-docs-validate.yml").write_text(TOY_DOCS)
    (repo / ".forgejo/workflows/validate.yml").write_text(
        TOY_VALIDATE.format(breaks="third", body="echo third >> \"$MARKS/order\""))
    git(repo, env, "init", "-q")
    sha = commit_all(repo, env, "toy: passing")
    tree = git(repo, env, "rev-parse", "HEAD^{tree}")
    (repo / "untracked.txt").write_text("not committed: the gate must not see it\n")
    (marks / "expected").write_text(sha + "\n")

    result = run(["bash", str(GATE), str(repo), "main"], tmp, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    assert f"merge-gate: candidate {sha} tree {tree}" in out, out
    assert f"merge-gate: PASS sha={sha} tree={tree} ran=5 skipped=3 " in out, out
    assert (marks / "order").read_text().split() == ["first", "second", "third", "after", "docs"]
    assert out.count("merge-gate: ok ") == 5 and out.count("merge-gate: skip ") == 3
    assert not list(tmp.glob("merge-gate.*")), "a passing gate removes its work directory"

    # A failing step stops the gate: its name, exit code and output tail are reported, later steps never run.
    (marks / "order").unlink()
    (repo / "untracked.txt").unlink()
    (repo / ".forgejo/workflows/validate.yml").write_text(
        TOY_VALIDATE.format(breaks="breaks on purpose", body="echo boom-on-stderr >&2; exit 3"))
    bad = commit_all(repo, env, "toy: failing")
    (marks / "expected").write_text(bad + "\n")
    result = run(["bash", str(GATE), str(repo), bad], tmp, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 1, out
    assert "merge-gate: FAIL step 4/8 validate.yml: breaks on purpose (exit 3" in out, out
    assert "  | context-line" in out and "  | boom-on-stderr" in out, out
    assert f"candidate {bad} tree " in out and "NOT validated" in out and "PASS" not in out, out
    assert (marks / "order").read_text().split() == ["first", "second"], "nothing runs after the failing step"
    kept = list(tmp.glob("merge-gate.*"))
    assert len(kept) == 1, "a failing gate keeps its work directory for inspection"
    shutil.rmtree(kept[0])

    # A tool that a skipped step stands for is missing: nothing runs.
    env_missing = dict(env, MERGE_GATE_CONTROLLER_PYTHON="/nonexistent/python3")
    (repo / ".forgejo/workflows/validate.yml").write_text(TOY_VALIDATE.format(breaks="third", body="true").replace(
        "      - name: first\n",
        "      - name: Install pinned controller Python\n        run: mkdir -p /opt/controller-python\n"
        "      - name: first\n"))
    commit_all(repo, env, "toy: needs the controller python")
    (marks / "order").unlink()
    result = run(["bash", str(GATE), str(repo), "HEAD"], tmp, env_missing, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 1 and "missing tool '$MERGE_GATE_CONTROLLER_PYTHON'" in out, out
    assert not (marks / "order").exists(), "no step runs when a tool is missing"
    for leftover in tmp.glob("merge-gate.*"):
        shutil.rmtree(leftover)


# ── 3. lead-integrate.sh with stubs ───────────────────────────────────────────────────────────────────────────
FAKE_GATE = """\
#!/usr/bin/env bash
# Stub gate: says which copy it is (GATE_ID), where it runs from, and passes unless FAKE_GATE=fail.
set -euo pipefail
GATE_ID={gate_id}
sha=$(git --git-dir="$1" rev-parse "$2^{{commit}}")
tree=$(git --git-dir="$1" rev-parse "$2^{{tree}}")
echo "merge-gate: candidate $sha tree $tree"
test -f "$(dirname "$0")/merge-gate-steps.py"
echo "$GATE_ID $(id -un) $1 $2 $(dirname "$0")" >> "$GATE_CALLS"
if [ "${{FAKE_GATE:-pass}}" = fail ]; then echo "merge-gate: FAIL step 3/9 validate.yml: toy (exit 1, 0s)"; exit 1; fi
echo "merge-gate: PASS sha=$sha tree=$tree ran=1 skipped=0 workflows=validate.yml,harness-docs-validate.yml"
"""
# A candidate's gate weakened to pass anything at once.
WEAK_GATE = """\
#!/usr/bin/env bash
echo weakened-gate-ran >> "$GATE_CALLS"
echo "merge-gate: PASS sha=$(git --git-dir="$1" rev-parse "$2^{commit}") tree=$(git --git-dir="$1" rev-parse "$2^{tree}") ran=0 skipped=0"
exit 0
"""
SUDO_STUB = """\
#!/usr/bin/env bash
# Stub sudo: records its arguments, drops the options and runs the command as the current user.
echo "$*" >> "$SUDO_LOG"
while [ $# -gt 0 ]; do case "$1" in -u|-g) shift 2 ;; -*) shift ;; *) break ;; esac; done
if [ "$1" = bash ] && [ "$2" = -lc ]; then shift 2; exec bash -c "$@"; fi
exec "$@"
"""
HARNESS_STUB = """\
#!/usr/bin/env bash
# Stub harness: `docs index` regenerates docs/index.txt from the tracked feature files.
[ "$1 $2" = "docs index" ] || exit 1
mkdir -p docs; ls feature-*.txt 2>/dev/null > docs/index.txt
"""
TOY_MAKEFILE = """\
VENV := .venv
docs-maps:
\t@test -x $(VENV)/bin/harness
\t@mkdir -p docs; ls feature-*.txt | wc -l > docs/maps.txt
"""


def fake_gate_files(gate_id):
    return {"scripts/merge-gate.sh": FAKE_GATE.format(gate_id=gate_id),
            "scripts/merge-gate-steps.py": "# stub parser: the fake gate only checks that it sits beside it\n"}


def setup_integration(tmp: Path, gate_files: dict):
    """A remote, the lead's checkout of it (hook installed), the bare gate repository and the stubs."""
    env = toy_env(tmp)
    stubs = tmp / "stubs"
    stubs.mkdir()
    (stubs / "sudo").write_text(SUDO_STUB)
    (stubs / "sudo").chmod(0o755)
    (tmp / "code").mkdir()
    env.update(PATH=f"{stubs}:{env['PATH']}", SUDO_LOG=str(tmp / "sudo.log"), GATE_CALLS=str(tmp / "gate.calls"),
               MERGE_GATE_LEAD_GIT=str(tmp / "lead.git"), MERGE_GATE_USER="claude-worker",
               MERGE_GATE_CODE_PARENT=str(tmp / "code"))
    (tmp / "gate.calls").write_text("")
    origin = tmp / "origin.git"
    git(tmp, env, "init", "-q", "--bare", str(origin))
    git(tmp, env, "init", "-q", "--bare", str(tmp / "lead.git"))
    seed = tmp / "seed"
    (seed / "scripts").mkdir(parents=True)
    (seed / ".githooks").mkdir()
    for path, text in gate_files.items():
        (seed / path).parent.mkdir(parents=True, exist_ok=True)
        (seed / path).write_text(text)
    shutil.copy(HOOK, seed / ".githooks/pre-push")
    (seed / "Makefile").write_text(TOY_MAKEFILE)
    (seed / ".gitignore").write_text(".local/\n.venv/\n")
    (seed / "feature-0.txt").write_text("base\n")
    (seed / "shared.txt").write_text("one\n")
    git(seed, env, "init", "-q")
    commit_all(seed, env, "toy: base")
    git(seed, env, "push", "-q", str(origin), "main")
    lead = tmp / "lead"
    git(tmp, env, "clone", "-q", str(origin), str(lead))
    (lead / ".venv/bin").mkdir(parents=True)
    (lead / ".venv/bin/harness").write_text(HARNESS_STUB)
    (lead / ".venv/bin/harness").chmod(0o755)
    run(["bash", str(INSTALL_HOOKS)], lead, env)
    return env, origin, lead


def worker_branch(lead, env, name, files):
    git(lead, env, "checkout", "-q", "-b", name, "origin/main")
    for path, text in files.items():
        (lead / path).parent.mkdir(parents=True, exist_ok=True)
        (lead / path).write_text(text)
    sha = commit_all(lead, env, f"feat: {name}")
    git(lead, env, "checkout", "-q", "main")
    return sha


def gate_calls(tmp):
    """[(gate id, user, git dir, ref, code dir)] of the stub gates, in order."""
    return [tuple(line.split()) for line in (tmp / "gate.calls").read_text().splitlines()]


def check_integration(tmp: Path):
    env, origin, lead = setup_integration(tmp, fake_gate_files("main"))
    stamps = lead / ".local/merge-gate"
    start = git(lead, env, "rev-parse", "main")

    def origin_main():
        return git(lead, env, "--git-dir", str(origin), "rev-parse", "main")

    # The gate fails: no stamp, main and origin unchanged.
    worker_branch(lead, env, "task/one", {"feature-1.txt": "one\n"})
    result = run(["bash", str(INTEGRATE), "task/one"], lead, dict(env, FAKE_GATE="fail"), check=False)
    out = result.stdout + result.stderr
    assert result.returncode != 0 and "the main merge gate failed" in out, out
    assert git(lead, env, "rev-parse", "main") == start and origin_main() == start
    assert not list(stamps.glob("*.ok")), "no stamp without a pass"
    assert list(stamps.glob("*.log")), "the gate's output is kept"
    sudo = (tmp / "sudo.log").read_text()
    assert sudo.startswith("-n -u claude-worker -H bash -lc "), sudo
    calls = gate_calls(tmp)
    assert len(calls) == 1 and calls[0][0] == "main" and calls[0][2] == str(tmp / "lead.git"), calls
    # The trusted copy runs from its own directory under MERGE_GATE_CODE_PARENT, never from the candidate's tree.
    assert Path(calls[0][4]).parent == tmp / "code", calls
    assert not list((tmp / "code").iterdir()), "the copied gate is removed afterwards"
    kept = [line.split(" ", 1)[1] for line in git(lead, env, "worktree", "list", "--porcelain").splitlines()
            if line.startswith("worktree ")][1:]
    assert len(kept) == 1 and "worktree kept" in out, "a failed gate leaves the worktree for the lead"
    git(lead, env, "worktree", "remove", "--force", kept[0])

    # The gate passes, --no-push: stamp, fast-forward of main to a --no-ff merge with the regenerated files, no push.
    result = run(["bash", str(INTEGRATE), "task/one", "--message", "merge: task one", "--no-push"], lead, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    assert "GATE ITSELF CHANGED" not in out and "WARNING" not in out, out
    assert [c[0] for c in gate_calls(tmp)] == ["main", "main"], "an unchanged gate runs once, main's copy"
    sha = git(lead, env, "rev-parse", "main")
    tree = git(lead, env, "rev-parse", "main^{tree}")
    assert len(git(lead, env, "rev-list", "--parents", "-n1", "main").split()) == 3, "a merge commit (--no-ff)"
    assert git(lead, env, "log", "-1", "--format=%s", "main") == "merge: task one"
    assert git(lead, env, "show", "main:docs/index.txt").split() == ["feature-0.txt", "feature-1.txt"]
    assert git(lead, env, "show", "main:docs/maps.txt") == "2", "make docs-maps ran and was committed"
    assert origin_main() == start, "--no-push pushes nothing"
    stamp = (stamps / f"{sha}.ok").read_text().splitlines()
    assert f"sha={sha}" in stamp and f"tree={tree}" in stamp, stamp
    assert any(line.startswith(f"summary=merge-gate: PASS sha={sha} tree={tree}") for line in stamp), stamp
    assert not any(line.startswith(("summary_candidate_gate=", "gate=bootstrap")) for line in stamp), stamp
    assert git(lead, env, "worktree", "list", "--porcelain").count("worktree ") == 1, "the worktree is removed"
    # The stamp lets the lead push later through the hook.
    git(lead, env, "push", "-q", "origin", "main")
    assert origin_main() == sha

    # The gate passes with push: main on origin is the stamped merge.
    worker_branch(lead, env, "task/two", {"feature-2.txt": "two\n"})
    result = run(["bash", str(INTEGRATE), "task/two"], lead, env, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    pushed = origin_main()
    assert pushed == git(lead, env, "rev-parse", "main") and (stamps / f"{pushed}.ok").is_file()

    # The candidate changes the gate: main's gate, then the candidate's; both pass; the change is announced.
    worker_branch(lead, env, "task/gate", fake_gate_files("candidate"))
    before_calls = len(gate_calls(tmp))
    result = run(["bash", str(INTEGRATE), "task/gate"], lead, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    assert "THE GATE ITSELF CHANGED in this candidate: scripts/merge-gate.sh (" in out, out
    assert [c[0] for c in gate_calls(tmp)[before_calls:]] == ["main", "candidate"], gate_calls(tmp)
    merged = origin_main()
    stamp = (stamps / f"{merged}.ok").read_text()
    assert f"summary_candidate_gate=merge-gate: PASS sha={merged} " in stamp, stamp
    # ... and when the candidate's gate fails, nothing moves even though main's passed.
    worker_branch(lead, env, "task/gate-fails", {"scripts/merge-gate.sh": "#!/usr/bin/env bash\nexit 1\n",
                                                 "feature-3.txt": "three\n"})
    result = run(["bash", str(INTEGRATE), "task/gate-fails"], lead, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode != 0 and "the candidate merge gate failed" in out, out
    assert origin_main() == merged == git(lead, env, "rev-parse", "main")

    # A conflict stops before the gate; the worktree is left for the lead.
    worker_branch(lead, env, "task/conflict", {"shared.txt": "worker\n"})
    other = tmp / "other"
    git(tmp, env, "clone", "-q", str(origin), str(other))
    (other / "shared.txt").write_text("lead\n")
    racing = commit_all(other, env, "toy: someone else's change on main")
    calls = (tmp / "gate.calls").read_text()
    git(other, env, "push", "-q", "--no-verify", "origin", "main")
    before = git(lead, env, "rev-parse", "main")
    result = run(["bash", str(INTEGRATE), "task/conflict"], lead, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode != 0 and "merge conflict" in out, out
    assert git(lead, env, "rev-parse", "main") == before and origin_main() == racing
    assert (tmp / "gate.calls").read_text() == calls, "no gate run after a conflict"
    left = [p for p in (lead / ".local/integrate").iterdir() if p.name.startswith("task-conflict-")]
    assert len(left) == 1 and (left[0] / "shared.txt").read_text().startswith("<<<<<<<"), "worktree left for the lead"


def check_integration_bootstrap(tmp: Path):
    """origin/main has no gate yet: the candidate's gate runs, with a warning, and the stamp says so."""
    env, origin, lead = setup_integration(tmp, {})
    worker_branch(lead, env, "task/introduce", fake_gate_files("introduced"))
    result = run(["bash", str(INTEGRATE), "task/introduce"], lead, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    assert "WARNING: origin/main has no merge gate yet (bootstrap)" in out, out
    assert [c[0] for c in gate_calls(tmp)] == ["introduced"], gate_calls(tmp)
    sha = git(lead, env, "--git-dir", str(origin), "rev-parse", "main")
    assert "gate=bootstrap" in (lead / f".local/merge-gate/{sha}.ok").read_text()
    # Without a gate on either side, nothing is integrated.
    git(lead, env, "checkout", "-q", "-b", "task/no-gate", "origin/main")
    git(lead, env, "rm", "-q", "-r", "scripts")
    commit_all(lead, env, "toy: candidate without a gate")
    git(lead, env, "checkout", "-q", "main")
    result = run(["bash", str(INTEGRATE), "task/no-gate"], lead, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode != 0 and "the candidate removes the merge gate" in out, out
    assert git(lead, env, "--git-dir", str(origin), "rev-parse", "main") == sha


def check_weakened_gate(tmp: Path):
    """The real gate on main fails a candidate whose own gate was weakened to pass at once."""
    gate = {"scripts/merge-gate.sh": GATE.read_text(), "scripts/merge-gate-steps.py": STEPS.read_text(),
            ".forgejo/workflows/validate.yml": TOY_VALIDATE.format(breaks="third", body="true"),
            ".forgejo/workflows/harness-docs-validate.yml": TOY_DOCS}
    env, origin, lead = setup_integration(tmp, gate)
    marks = tmp / "marks"
    marks.mkdir()
    env["MARKS"] = str(marks)
    start = git(lead, env, "rev-parse", "main")
    (lead / ".local").mkdir(exist_ok=True)
    worker_branch(lead, env, "task/weaken", {
        "scripts/merge-gate.sh": WEAK_GATE,
        ".forgejo/workflows/validate.yml": TOY_VALIDATE.format(breaks="breaks on purpose", body="exit 3"),
    })
    result = run(["bash", str(INTEGRATE), "task/weaken"], lead,
                 dict(env, MERGE_GATE_TMPDIR=str(tmp)), check=False)
    out = result.stdout + result.stderr
    assert result.returncode != 0, out
    assert "THE GATE ITSELF CHANGED in this candidate:" in out and "scripts/merge-gate.sh" in out, out
    assert "the main merge gate failed" in out, out
    assert "merge-gate: FAIL step 4/8 validate.yml: breaks on purpose (exit 3" in out, out
    assert "weakened-gate-ran" not in (tmp / "gate.calls").read_text(), "the weakened gate never got to vote"
    assert git(lead, env, "rev-parse", "main") == start
    assert git(lead, env, "--git-dir", str(origin), "rev-parse", "main") == start
    assert not list((lead / ".local/merge-gate").glob("*.ok"))


# ── 4. the pre-push hook ──────────────────────────────────────────────────────────────────────────────────────
def check_hook(tmp: Path):
    env = toy_env(tmp)
    origin = tmp / "hook-origin.git"
    git(tmp, env, "init", "-q", "--bare", str(origin))
    repo = tmp / "hook"
    (repo / ".githooks").mkdir(parents=True)
    shutil.copy(HOOK, repo / ".githooks/pre-push")
    (repo / ".gitignore").write_text(".local/\n")
    git(repo, env, "init", "-q")
    git(repo, env, "remote", "add", "origin", str(origin))
    out = run(["bash", str(INSTALL_HOOKS)], repo, env).stdout
    assert "pre-push" in out and (repo / ".git/hooks/pre-push").resolve() == (repo / ".githooks/pre-push").resolve()
    run(["bash", str(INSTALL_HOOKS)], repo, env)  # idempotent
    assert git(repo, env, "config", "--get", "core.hooksPath", check=False) == "", "pre-commit hooks keep working"
    stamps = repo / ".local/merge-gate"
    stamps.mkdir(parents=True)

    def push(*extra, bypass=None):
        e = dict(env)
        if bypass is not None:
            e["MERGE_GATE_BYPASS"] = bypass
        return run(["git", "push", "origin", *extra], repo, e, check=False)

    (repo / "a.txt").write_text("a\n")
    sha = commit_all(repo, env, "toy: a")
    tree = git(repo, env, "rev-parse", "HEAD^{tree}")
    # Unstamped: refused.
    result = push("main")
    assert result.returncode != 0 and "has no merge-gate stamp" in result.stderr, result.stderr
    assert git(repo, env, "ls-remote", "origin", "refs/heads/main") == ""
    # Another branch is not the hook's concern.
    assert push("main:refs/heads/topic").returncode == 0
    # A stamp for another tree: refused.
    (repo / "b.txt").write_text("b\n")
    git(repo, env, "add", "b.txt")
    other_tree = git(repo, env, "write-tree")
    git(repo, env, "reset", "-q", "b.txt")
    assert other_tree != tree
    (stamps / f"{sha}.ok").write_text(f"sha={sha}\ntree={other_tree}\nsummary=merge-gate: PASS\n")
    result = push("main")
    assert result.returncode != 0 and "for another tree" in result.stderr, result.stderr
    # A matching stamp: accepted.
    (stamps / f"{sha}.ok").write_text(f"sha={sha}\ntree={tree}\ndate=2026-12-04T00:00:00Z\nsummary=merge-gate: PASS\n")
    result = push("main")
    assert result.returncode == 0, result.stderr
    assert git(repo, env, "ls-remote", "origin", "refs/heads/main").split()[0] == sha
    # The bypass: accepted, printed and logged with its reason.
    (repo / "c.txt").write_text("c\n")
    unstamped = commit_all(repo, env, "toy: c")
    result = push("main", bypass="")
    assert result.returncode != 0, "an empty bypass is no bypass"
    result = push("main", bypass="gate host down, operator approved")
    assert result.returncode == 0 and "MERGE GATE BYPASSED" in result.stderr, result.stderr
    log = (stamps / "bypass.log").read_text()
    assert f"sha={unstamped}" in log and "reason=gate host down, operator approved" in log, log
    assert "ref=refs/heads/main" in log


# ── 5. Make's default goal and the documentation ──────────────────────────────────────────────────────────────
def check_default_goal_and_docs():
    makefile = (ROOT / "Makefile").read_text()
    assert ".DEFAULT_GOAL := help" in makefile
    dry = run(["make", "-n"], ROOT, os.environ).stdout
    # The default goal only prints: every command it would run is an echo.
    assert dry and all(line.startswith("echo ") for line in dry.splitlines()), dry
    out = run(["make", "-s"], ROOT, os.environ).stdout
    for target in ("setup-controller", "install-hooks", "lead-integrate.sh"):
        assert target in out, target
    assert run(["make", "-n", "setup-controller"], ROOT, os.environ).stdout.count("venv --clear") == 1
    assert run(["make", "-n", "install-hooks"], ROOT, os.environ).stdout.strip() == "scripts/install-hooks.sh"
    readme = (ROOT / "README.md").read_text()
    assert "make setup-controller" in readme and "requirements-agents.txt" in readme
    assert "scripts/merge-gate.sh" in (ROOT / "AGENTS.md").read_text()
    guide = (ROOT / "docs/guides/engineering-orchestration.md").read_text()
    assert "scripts/lead-integrate.sh" in guide and "MERGE_GATE_BYPASS" in guide
    for script in (GATE, INTEGRATE, HOOK, INSTALL_HOOKS):
        subprocess.run(["bash", "-n", str(script)], check=True)
        assert os.access(script, os.X_OK), script
    assert "set -euo pipefail" in INTEGRATE.read_text()


def main():
    steps_module = load_steps_module()
    check_real_workflows(steps_module)
    check_default_goal_and_docs()
    with tempfile.TemporaryDirectory(prefix="merge-gate-test.") as tmp:
        check_parser_refusals(steps_module, Path(tmp))
    with tempfile.TemporaryDirectory(prefix="merge-gate-test.") as tmp:
        check_gate(Path(tmp))
    with tempfile.TemporaryDirectory(prefix="merge-gate-test.") as tmp:
        check_integration(Path(tmp))
    with tempfile.TemporaryDirectory(prefix="merge-gate-test.") as tmp:
        check_integration_bootstrap(Path(tmp))
    with tempfile.TemporaryDirectory(prefix="merge-gate-test.") as tmp:
        check_weakened_gate(Path(tmp))
    with tempfile.TemporaryDirectory(prefix="merge-gate-test.") as tmp:
        check_hook(Path(tmp))
    print("merge gate: parser, gate, integration, pre-push hook and default goal ok")


if __name__ == "__main__":
    main()
