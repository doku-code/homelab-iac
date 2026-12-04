#!/usr/bin/env python3
"""Turn the CI workflows that run on a push to main into the merge gate's step plan (TASK-064).

scripts/merge-gate.sh runs the copy beside itself (main's, when lead-integrate.sh runs it) on the candidate's
own workflow YAML, so the gate runs the steps of the commit it validates: every `run:` step of every gated
workflow, in order. The only steps it does not run are the
ones in SKIPS, which set up the CI machine (checkout, tool installation into /usr/local/bin or /opt); each carries
its reason and the tools the gate must find on PATH instead. Machine paths the remaining steps use are rewritten
by SUBSTITUTIONS. Anything the gate cannot run faithfully (expressions, step conditions, another shell) is an
error, never a silent skip. tests/merge-gate.py checks these tables against the real workflows.

  merge-gate-steps.py --root DIR --list        print the plan
  merge-gate-steps.py --root DIR --emit OUT    write OUT/plan.tsv and one OUT/NNN.sh per step to run
"""
from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path

import yaml

WORKFLOW_DIR = ".forgejo/workflows"
# Run in this order: the workflows a push to main triggers that validate the commit.
GATED = ("validate.yml", "harness-docs-validate.yml")
# Every other workflow, and why the gate does not run it.
NOT_GATED = {
    "deploy.yml": "manual (workflow_dispatch) OpenTofu plan/apply on the deploy runner: an operation, not a check",
    "harness-wiki-publish.yml": "publishes the generated wiki to Forgejo: publication, not a check",
    "publish-ci-base.yml": "manual (workflow_dispatch) image build and push: publication, not a check",
}
# (workflow, step name) -> (reason, tools the gate must find on PATH in its place).
SKIPS = {
    ("validate.yml", "Check out repository"): (
        "the gate checks out the exact candidate commit itself, full history, in a fresh directory", ()),
    ("validate.yml", "Install verified secret scanner"): (
        "installs gitleaks into /usr/local/bin; the gate uses the worker's verified copy", ("gitleaks",)),
    ("validate.yml", "Install validation tools"): (
        "apt-get on the CI container; the workstation has the packages", ("python3", "unzip")),
    ("validate.yml", "Install standalone Compose v2 for static validation"): (
        "installs docker-compose into /usr/local/bin; the gate uses the workstation's Compose v2", ("docker-compose",)),
    ("validate.yml", "Install Terraform"): (
        "installs terraform into /usr/local/bin; the worker has it (mise)", ("terraform",)),
    ("validate.yml", "Install pinned controller Python"): (
        "unpacks Python into /opt/controller-python; the gate passes MERGE_GATE_CONTROLLER_PYTHON instead",
        ("$MERGE_GATE_CONTROLLER_PYTHON",)),
    ("validate.yml", "Install pinned OpenTofu"): (
        "installs tofu into /usr/local/bin; the workstation has it", ("tofu",)),
    ("validate.yml", "Install pinned kubectl for offline Kustomize rendering"): (
        "installs kubectl into /usr/local/bin; the worker has it (mise)", ("kubectl",)),
    ("harness-docs-validate.yml", "Check out repository"): (
        "the gate checks out the exact candidate commit itself, full history, in a fresh directory", ()),
    ("harness-docs-validate.yml", "Install Python"): (
        "apt-get on the CI container; the workstation has the packages", ("git", "python3")),
}
# workflow -> [(CI machine path, replacement)]: applied to every step of that workflow that the gate runs.
SUBSTITUTIONS = {
    "validate.yml": [("/opt/controller-python/bin/python3", '"$MERGE_GATE_CONTROLLER_PYTHON"')],
    # /tmp is shared by parallel jobs on the workstation: the gate's own temporary directory instead.
    "harness-docs-validate.yml": [("/tmp/harness-venv", '"$MERGE_GATE_TMP/harness-venv"')],
}
STEP_KEYS = {"name", "run", "uses", "with", "env", "working-directory", "shell", "id"}


class PlanError(Exception):
    pass


def load(root: Path, workflow: str) -> dict:
    data = yaml.safe_load((root / WORKFLOW_DIR / workflow).read_text())
    if True in data:  # PyYAML reads the bare key `on` as True
        data["on"] = data.pop(True)
    return data


def triggers_on_push_to_main(data: dict) -> bool:
    on = data.get("on") or {}
    if isinstance(on, str):
        return on == "push"
    if isinstance(on, list):
        return "push" in on
    if "push" not in on:
        return False
    push = on["push"]
    if not isinstance(push, dict):
        return True
    branches = push.get("branches")
    return branches is None or "main" in branches


def _no_expression(where: str, value) -> None:
    if "${{" in str(value):
        raise PlanError(f"{where}: contains a ${{{{ }}}} expression the gate cannot evaluate")


def _env(where: str, env) -> dict:
    env = env or {}
    for key, value in env.items():
        _no_expression(f"{where} env {key}", value)
    return {str(k): "" if v is None else str(v) for k, v in env.items()}


def plan(root: Path) -> list[dict]:
    """Every step of the gated workflows in order: {workflow, job, name, action: run|skip, ...}."""
    steps = []
    for workflow in GATED:
        data = load(root, workflow)
        wf_env = _env(workflow, data.get("env"))
        for job_id, job in (data.get("jobs") or {}).items():
            where = f"{workflow} job {job_id}"
            job_env = {**wf_env, **_env(where, job.get("env"))}
            for unsupported in ("strategy", "container", "services", "defaults"):
                if unsupported in job:
                    raise PlanError(f"{where}: '{unsupported}' is not supported by the merge gate")
            for number, step in enumerate(job.get("steps") or [], 1):
                name = str(step.get("name") or step.get("run") or step.get("uses") or f"step {number}").splitlines()[0]
                here = f"{where} step '{name}'"
                extra = set(step) - STEP_KEYS
                if extra:
                    # `if:`, `continue-on-error:`, `timeout-minutes:`... change what runs: refuse, never guess.
                    raise PlanError(f"{here}: unsupported keys {sorted(extra)}")
                entry = {"workflow": workflow, "job": job_id, "name": name}
                skip = SKIPS.get((workflow, name))
                if skip:
                    entry.update(action="skip", reason=skip[0], requires=list(skip[1]))
                elif "uses" in step:
                    raise PlanError(f"{here}: an action (uses: {step['uses']}) the gate cannot run and SKIPS does not cover")
                elif "run" not in step:
                    raise PlanError(f"{here}: neither run nor uses")
                else:
                    if step.get("shell", "bash") != "bash":
                        raise PlanError(f"{here}: shell '{step['shell']}' is not supported (bash only)")
                    script = str(step["run"])
                    _no_expression(here, script)
                    _no_expression(here, step.get("working-directory", ""))
                    for old, new in SUBSTITUTIONS.get(workflow, []):
                        script = script.replace(old, new)
                    entry.update(action="run", script=script,
                                 env={**job_env, **_env(here, step.get("env"))},
                                 workdir=step.get("working-directory"))
                steps.append(entry)
    return steps


def render(entry: dict) -> str:
    lines = [f"# {entry['workflow']} / {entry['job']} / {entry['name']}"]
    lines += [f"export {key}={shlex.quote(value)}" for key, value in entry["env"].items()]
    if entry.get("workdir"):
        lines.append(f"cd {shlex.quote(entry['workdir'])}")
    lines.append(entry["script"])
    return "\n".join(lines) + "\n"


def emit(steps: list[dict], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for index, entry in enumerate(steps, 1):
        label = f"{entry['workflow']}: {entry['name']}".replace("\t", " ")
        if entry["action"] == "run":
            script = out / f"{index:03d}.sh"
            script.write_text(render(entry))
            rows.append(f"{index}\trun\t{label}\t{script}")
        else:
            rows.append(f"{index}\tskip\t{label}\t{entry['reason']}")
            rows += [f"{index}\trequire\t{label}\t{tool}" for tool in entry["requires"]]
    (out / "plan.tsv").write_text("\n".join(rows) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true")
    group.add_argument("--emit", type=Path)
    args = parser.parse_args()
    try:
        steps = plan(args.root)
    except PlanError as error:
        print(f"merge-gate-steps: {error}", file=sys.stderr)
        return 2
    if args.emit:
        emit(steps, args.emit)
    else:
        for index, entry in enumerate(steps, 1):
            note = f"  ({entry['reason']})" if entry["action"] == "skip" else ""
            print(f"{index:3d} {entry['action']:4s} {entry['workflow']}: {entry['name']}{note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
