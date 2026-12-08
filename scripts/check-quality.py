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
# (tests/**/*.py, the helper itself aside), tofu, terraform or make named anywhere in a command (an argv element, a
# shell string, under env, sudo or timeout(1)) and started by the subprocess module (by any name it is imported under)
# with a timeout= or under timeout(1), by Popen at all, or by os.system or os.popen, goes through
# tests/fixtures/reaper.py (reaper.run, reaper.popen), which ends the whole run; or the call's function is listed below
# with the reason it cannot leave a process behind.
# What the rule does not see (it reads one file's syntax, it runs nothing): an argv built in another module, returned by
# a function or assembled at run time beyond the literals and the names assigned in the same file; a tool reached
# through a script or a wrapper whose name is not one of these (a recipe, ./scripts/x.sh, python -m); a subprocess
# function passed around as a value (getattr, functools.partial); asyncio's and pexpect's process functions; a tool
# named only inside a file the command reads. Those stay the reviewer's.
BOUNDED_TOOLS = {"make", "tofu", "terraform"}
TOOL_RUNS_OTHERWISE = {
    ("tests/garage-backend.py", "tf"): "live only; its terraform runs use the built-in terraform_data (no provider "
                                       "plugin) and never set hold, so the local-exec (count 0) starts nothing: the "
                                       "timeout's kill leaves nothing behind",
}
SUBPROCESS_CALLS = {"run", "call", "check_call", "check_output", "Popen", "getoutput", "getstatusoutput"}
OS_CALLS = {"system", "popen"}
_WORD = re.compile(r"[^\s;|&()<>`'\"=]+")


def _strings(node, assigned, depth=0):
    """Every string literal in an argv expression, following names assigned in the same file (twice at most)."""
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            yield child.value
        elif isinstance(child, ast.Name) and depth < 2:
            if any(t in child.id.lower() for t in ("tofu", "terraform")):
                yield child.id.lower()
            for value in assigned.get(child.id, ()):
                yield from _strings(value, assigned, depth + 1)


def _tools(node, assigned) -> set[str]:
    """The bounded tools an argv expression names (a word's last path component), and "timeout(1)" for timeout."""
    words = {w.rsplit("/", 1)[-1] for text in _strings(node, assigned) for w in _WORD.findall(text)}
    return (BOUNDED_TOOLS & words) | ({"timeout(1)"} if "timeout" in words else set())


def tool_runs(relative: str, text: str) -> None:
    if not (relative.startswith("tests/") and relative.endswith(".py")) or relative == "tests/fixtures/reaper.py":
        return
    tree = ast.parse(text, relative)
    modules = {"subprocess": set(), "os": set()}  # the names each module is imported under
    functions = {}  # a name imported from one of them -> (module, function)
    assigned: dict[str, list] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in modules:
                    modules[alias.name].add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module in modules:
            for alias in node.names:
                functions[alias.asname or alias.name] = (node.module, alias.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                if isinstance(target, ast.Name):
                    assigned.setdefault(target.id, []).append(node.value)

    def called(func):
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            for module, names in modules.items():
                if func.value.id in names:
                    return module, func.attr
        if isinstance(func, ast.Name):
            return functions.get(func.id)
        return None

    def visit(node, function):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, child.name)
                continue
            if isinstance(child, ast.Call):
                check(child, function)
            visit(child, function)

    def check(node, function):
        target = called(node.func)
        if target is None or (relative, function) in TOOL_RUNS_OTHERWISE:
            return
        module, name = target
        if (module == "subprocess" and name not in SUBPROCESS_CALLS) or (module == "os" and name not in OS_CALLS):
            return
        keywords = {k.arg: k.value for k in node.keywords}
        argv = node.args[0] if node.args else keywords.get("args", keywords.get("cmd", keywords.get("command")))
        if argv is None:
            return
        tools = _tools(argv, assigned)
        if not tools & BOUNDED_TOOLS:
            return
        if module == "os":
            how = f"by os.{name}"
        elif name == "Popen":
            how = "by subprocess.Popen (reaper.popen adopts its group; a session of its own alone does not)"
        elif "timeout(1)" in tools or "timeout" in keywords:
            how = f"by subprocess.{name} with a timeout"
        else:
            return
        raise AssertionError(
            f"{relative}:{node.lineno}: {'/'.join(sorted(tools & BOUNDED_TOOLS))} started {how}: a signal or a timeout "
            "reaches the direct child only and leaves its children (a provider) running; use reaper.run or "
            "reaper.popen (tests/fixtures/reaper.py), or list the call's function in TOOL_RUNS_OTHERWISE "
            "(scripts/check-quality.py)")

    visit(tree, None)


# The rule's own cases (TASK-122 review, minor 8), run before the repository: each REFUSED snippet must be refused,
# each ACCEPTED one accepted.
TOOL_RUNS_REFUSED = {
    "an alias of the module": 'import subprocess as sp\nsp.run(["make", "check"], timeout=5)\n',
    "a function imported from it": 'from subprocess import run\nrun(["tofu", "validate"], timeout=5)\n',
    "a shell's command string": 'import subprocess\nsubprocess.run(["bash", "-c", "make check"], timeout=5)\n',
    "under env": 'import subprocess\nsubprocess.run(["env", "tofu", "plan"], timeout=5)\n',
    "under /usr/bin/env": 'import subprocess\nsubprocess.run(["/usr/bin/env", "terraform"], timeout=5)\n',
    "under sudo, by Popen": 'import subprocess\nsubprocess.Popen(["sudo", "make", "x"])\n',
    "os.system": 'import os\nos.system("make check")\n',
    "shell=True": 'import subprocess\nsubprocess.run("terraform validate", shell=True, timeout=5)\n',
    "a bare Popen in its own session": 'import subprocess\nsubprocess.Popen(["make", "x"], start_new_session=True)\n',
    "an argv in a variable": 'import subprocess\ncmd = ["make", "x"]\nsubprocess.run(cmd, timeout=5)\n',
    "under timeout(1)": 'import subprocess\nsubprocess.run(["timeout", "10", "tofu", "test"])\n',
}
TOOL_RUNS_ACCEPTED = {
    "the helper's run": 'import reaper\nreaper.run(["make", "x"], timeout=5)\n',
    "the helper's popen": 'import reaper\nreaper.popen(["tofu", "test"])\n',
    "no timeout": 'import subprocess\nsubprocess.run(["make", "x"])\n',
    "another tool": 'import subprocess\nsubprocess.run(["git", "log"], timeout=5)\n',
    "a word that only contains one": 'import subprocess\nsubprocess.run(["python3", "-c", "print(1)  # makes"], timeout=5)\n',
}


def _rule_cases() -> int:
    for name, text in TOOL_RUNS_REFUSED.items():
        try:
            tool_runs("tests/rule-case.py", text)
        except AssertionError:
            continue
        raise AssertionError(f"scripts/check-quality.py: the rule on tool runs accepts {name}: {text!r}")
    for name, text in TOOL_RUNS_ACCEPTED.items():
        try:
            tool_runs("tests/rule-case.py", text)
        except AssertionError as error:
            raise AssertionError(f"scripts/check-quality.py: the rule on tool runs refuses {name}: {error}") from None
    return len(TOOL_RUNS_REFUSED) + len(TOOL_RUNS_ACCEPTED)


def main():
    _rule_cases()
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
