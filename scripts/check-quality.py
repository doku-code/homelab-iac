"""Offline parsing and validation-workflow guards; no infrastructure calls."""

import ast
from pathlib import Path
import re
import subprocess

import yaml


ROOT = Path(__file__).resolve().parents[1]
# Vendored harness templates contain {{placeholders}}; they are rendered, not parsed, as YAML.
TEMPLATE_DIRS = ("tools/agent-harness/harness/assets/workflows/",)


BLUEPRINT_DIR = "services/authentik/blueprints/"


class BlueprintLoader(yaml.SafeLoader):
    """SafeLoader that accepts any application tag and builds the plain value under it."""


def _plain(loader, _suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_mapping(node, deep=True)


BlueprintLoader.add_multi_constructor("!", _plain)


# Temporary files of the tests (TASK-112): /tmp on the workstation is a small memory-backed filesystem shared by every
# session, and leftover test directories filled it on 2026-12-07. A heuristic, cheap and offline:
# - a top-level test (tests/*.py; fixture modules and helpers are not matched) whose code calls mkdtemp, mkstemp or
#   passes delete=False calls tests/fixtures/scratch.py's install() on a line of its own (one directory for the run,
#   removed when it ends), or is listed below with the reason its files are removed anyway;
# - a shell script's `$(mktemp` has a `trap` somewhere in the script; a Make recipe's `$$(mktemp` has its trap in the
#   same recipe line (continuations joined); a harness.yaml verification command's, in the same command.
# tests/tempdirs.py runs some tests and checks that they leave TMPDIR empty.
KEEPS_TEMPORARY = re.compile(r"\bmkdtemp\(|\bmkstemp\(|delete=False")
INSTALLS_SCRATCH = re.compile(r"^\s*(?:\w+\s*=\s*)?scratch\.install\(", re.M)
MKTEMP = re.compile(r"\$\$?\(\s*mktemp\b")
TEMPORARY_CLEANED_OTHERWISE = {
    "tests/truenas-storage.py": "its one NamedTemporaryFile is unlinked in a finally",
    "tests/pbs.py": "its one mkdtemp is removed by atexit",
    "tests/merge-gate.py": "only as root: the home of the account the cases run as, removed by atexit",
    "tests/ci-runner.py": "its mkdtemp is inside a TemporaryDirectory's context",
    "tests/openproject-structure.py": "the text check's dump directories, under the checkout's .local and tests/ as the dump rule needs them, each removed in a finally",
}


def temporary_files(relative: str, text: str) -> None:
    if re.fullmatch(r"tests/[^/]+\.py", relative) and KEEPS_TEMPORARY.search(text) and not INSTALLS_SCRATCH.search(text):
        assert relative in TEMPORARY_CLEANED_OTHERWISE, (
            f"{relative}: a top-level test that creates temporary files without a context manager: call "
            "scratch.install() (tests/fixtures/scratch.py) or remove them yourself and list the file in "
            "TEMPORARY_CLEANED_OTHERWISE (scripts/check-quality.py)")
    if relative.endswith(".sh"):
        code = "\n".join(line.split(" #", 1)[0] for line in text.splitlines() if not line.lstrip().startswith("#"))
        assert not MKTEMP.search(code) or "trap " in code, f"{relative}: mktemp without a trap that removes it"
    if relative.endswith(("Makefile", ".mk")):
        for line in re.sub(r"\\\n", " ", text).splitlines():
            if MKTEMP.search(line):
                assert "trap " in line, f"{relative}: a recipe's mktemp needs its trap in the same recipe line: {line.strip()[:120]}"
    if relative == "harness.yaml":
        for command in (yaml.safe_load(text).get("verification") or {}).get("commands") or []:
            run = str(command.get("run") or "")
            if MKTEMP.search(run):
                assert "trap " in run, f"harness.yaml: the verification command {command.get('name')}'s mktemp needs its trap"


# Processes of the tests (TASK-122): a timeout signals the direct child only (subprocess's timeout= kills it, timeout(1)
# signals it), and a provider that OpenTofu or Terraform started, or a recipe's tool under make, lives on. In a test
# (tests/**/*.py, the helper itself aside), tofu, terraform or make started with a timeout= (or under timeout(1)), or
# by Popen outside a session of its own, goes through tests/fixtures/reaper.py (reaper.run, reaper.popen), which ends
# the whole run; or the file is listed below with the reason it cannot leave a process behind.
BOUNDED_TOOLS = {"make", "tofu", "terraform"}
TOOL_RUNS_OTHERWISE = {
    "tests/garage-backend.py": "live only; its terraform runs use the built-in terraform_data (no provider plugin), "
                               "and the lock holder runs in a session of its own, killed by its group",
}


def _tool(node) -> str | None:
    """The tool an argv literal starts (a string, or a variable named after tofu or terraform), else None."""
    if not isinstance(node, (ast.List, ast.Tuple)) or not node.elts:
        return None
    first = node.elts[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        name = first.value.rsplit("/", 1)[-1]
        if name == "timeout":
            later = {e.value.rsplit("/", 1)[-1] for e in node.elts[1:]
                     if isinstance(e, ast.Constant) and isinstance(e.value, str)}
            return "timeout(1)" if BOUNDED_TOOLS & later else None
        return name if name in BOUNDED_TOOLS else None
    if isinstance(first, ast.Name) and any(t in first.id.lower() for t in ("tofu", "terraform")):
        return first.id
    return None


def tool_runs(relative: str, text: str) -> None:
    if not (relative.startswith("tests/") and relative.endswith(".py")) or relative == "tests/fixtures/reaper.py" \
            or relative in TOOL_RUNS_OTHERWISE:
        return
    for node in ast.walk(ast.parse(text, relative)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess"):
            continue
        tool = _tool(node.args[0])
        if tool is None:
            continue
        keywords = {k.arg: k.value for k in node.keywords}
        session = keywords.get("start_new_session")
        own_session = isinstance(session, ast.Constant) and session.value is True
        if node.func.attr == "Popen":
            bad, how = not own_session, "in the caller's session"
        else:
            bad, how = tool == "timeout(1)" or "timeout" in keywords, "with a timeout"
        assert not bad, (
            f"{relative}:{node.lineno}: {tool} started by subprocess.{node.func.attr} {how}: a signal or a timeout "
            "reaches the direct child only and leaves its children (a provider) running; use reaper.run or "
            "reaper.popen (tests/fixtures/reaper.py), or list the file in TOOL_RUNS_OTHERWISE (scripts/check-quality.py)")


def main():
    paths = subprocess.check_output(
        ["git", "ls-files", "-z"], cwd=ROOT
    ).decode().split("\0")
    counts = {"yaml": 0, "python": 0, "shell": 0}
    for relative in filter(None, paths):
        path = ROOT / relative
        if (relative.endswith((".py", ".sh", "Makefile", ".mk")) or relative == "harness.yaml") and path.is_file() \
                and not path.is_symlink():
            temporary_files(relative, path.read_text(encoding="utf-8", errors="replace"))
            if relative.endswith(".py"):
                tool_runs(relative, path.read_text(encoding="utf-8", errors="replace"))
        if path.suffix in (".yml", ".yaml"):
            if relative.startswith(TEMPLATE_DIRS):
                continue
            # Authentik blueprints use their own tags (!Env, !Find, !KeyOf); tests/authentik.py checks their content.
            loader = BlueprintLoader if relative.startswith(BLUEPRINT_DIR) else yaml.SafeLoader
            list(yaml.load_all(path.read_text(), Loader=loader))  # noqa: S506 - both loaders are safe loaders
            counts["yaml"] += 1
        elif path.suffix == ".py":
            compile(path.read_text(), relative, "exec")
            counts["python"] += 1
        elif path.suffix == ".sh":
            subprocess.run(["bash", "-n", str(path)], check=True)
            counts["shell"] += 1

    # BaseLoader preserves the workflow key 'on' instead of YAML 1.1's boolean.
    for path in sorted((ROOT / ".forgejo/workflows").glob("*.yml")):
        workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        for job in workflow["jobs"].values():
            for step in job["steps"]:
                if "run" in step:
                    subprocess.run(["bash", "-n"], input=step["run"], text=True, check=True)
                    counts["shell"] += 1

    source = (ROOT / ".forgejo/workflows/validate.yml").read_text()
    workflow = yaml.load(source, Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"push", "workflow_dispatch"}
    assert workflow["on"]["push"]["branches"] == ["main"]
    # Installed Forgejo ignores GitHub-style permissions; do not imply isolation.
    assert "permissions" not in workflow
    job = workflow["jobs"]["validate"]
    assert "permissions" not in job
    assert job["if"] == "forgejo.ref == 'refs/heads/main' && vars.CI_QUALITY_APPROVED == 'true'"
    assert job["runs-on"] == "homelab-iac"
    assert "container" not in job and "services" not in job
    assert "secrets." not in source and "podman.sock" not in source
    assert "docker.sock" not in source
    checkout = job["steps"][0]
    assert checkout["with"] == {"persist-credentials": "false", "fetch-depth": "0"}
    assert "-backend=false -input=false -lockfile=readonly" in source
    for root in sorted((ROOT / "terraform").glob("*/*/versions.tf")):
        assert str(root.parent.relative_to(ROOT)) in source, root.parent
    assert "tests/tfstate-backups.py" in source
    assert "tests/runner-connections.py" in source

    # Wiki publication: same main-only gate and runner; only the job's own token, only in the publish step.
    source = (ROOT / ".forgejo/workflows/harness-wiki-publish.yml").read_text()
    workflow = yaml.load(source, Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"push", "workflow_dispatch"}
    assert workflow["on"]["push"]["branches"] == ["main"]
    assert "permissions" not in workflow
    job = workflow["jobs"]["publish"]
    assert job["if"] == "forgejo.ref == 'refs/heads/main' && vars.CI_QUALITY_APPROVED == 'true'"
    assert job["runs-on"] == "homelab-iac"
    assert "container" not in job and "services" not in job
    assert "secrets." not in source and "PROXMOX" not in source and "homelab-deploy" not in source
    assert job["steps"][0]["with"] == {"persist-credentials": "false", "fetch-depth": "0"}
    assert "-r requirements-agents.txt" in source
    token_steps = [s for s in job["steps"] if "forgejo.token" in str(s)]
    # One step pushes with the job's own token (the Wiki.js page tree; the Forgejo built-in wiki is no longer published,
    # ADR-029): from the environment only.
    assert len(token_steps) == 1 and all("forgejo." not in s["run"] for s in token_steps)
    assert token_steps[0]["env"]["WIKI_EXPORT_TOKEN"] == "${{ forgejo.token }}"
    assert token_steps[0]["run"].endswith('scripts/wiki-export.py --publish "$WIKI_EXPORT_REMOTE"')
    assert "HARNESS_WIKI" not in source.split("\njobs:", 1)[1], "no step of the harness's own wiki publication"
    print(f"PASS: {counts}; main-only activation gate and workflow configuration guards")


if __name__ == "__main__":
    main()
