#!/usr/bin/env python3
"""Plane items file from the program tasks: tasks/TASK-*.md with a `program` block, as doku-plane's input.

One-way, read-only: reads tasks/ through scripts/program-board.py's loader and writes a JSON items file for
`doku-plane plan|apply` (doku-plane 0.1.0, README "Items file"); it never contacts Plane. tasks/ stays the
authoritative registry (TASK-056, docs/guides/plane.md "Program tasks in Plane").

- Published: every task whose frontmatter has a `program` mapping (the program's opt-in, as on the program board).
  Tasks without one, or with `program: null`, are skipped: they predate the program and carry no repo or stage, and the sync never deletes,
  so publishing them now would leave dozens of items in Plane that no later decision could take back.
- Every value is mapped through an explicit table; an unknown status, stage, priority or repository name, a
  status/stage pair the table does not admit (STATUS_STAGES) or a value of the wrong type is an error line
  (exit 1, nothing written), never a silent default or a traceback. The program-board check runs first.
- Deterministic: items sorted by task number, keys in a fixed order, so an unchanged tasks/ gives the same bytes.

Usage: plane-sync.py [--root DIR] [--output FILE]   (default: standard output)
"""
from __future__ import annotations

import argparse
import collections
import importlib.util
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASK_URL = "https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/"

_spec = importlib.util.spec_from_file_location("program_board", Path(__file__).resolve().parent / "program-board.py")
program_board = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(program_board)

# Task status → Plane state (the default states of the HOMEL project; the sync never creates states).
STATES = {
    "planned": "Todo",
    "in-progress": "In Progress",
    "blocked": "In Progress",  # started but waiting; the reason is in metadata.blockers and the blocked-by relations
    "completed": "Done",
    "cancelled": "Cancelled",
}
# Where program.stage refines the status: a task marked in progress whose program work has not started yet.
STAGE_STATES = {("in-progress", "planned"): "Todo"}
# The program stages each status admits; any other pair contradicts itself and is an error (fails closed), as
# program-board already treats completed without done and an open task with done.
_WORKING = set(program_board.STAGES) - {"done"}
STATUS_STAGES = {
    "planned": {"planned"},                        # not started: no stage past planned
    "in-progress": _WORKING,                       # planned = assigned, program work not started yet (Todo)
    "blocked": _WORKING,                           # blocked before or after work started (waiting for approval included)
    "completed": {"done"},
    "cancelled": _WORKING,                         # stopped at any stage short of delivery
}
# Harness priority → Plane priority.
PRIORITIES = {"critical": "urgent", "high": "high", "medium": "medium", "low": "low"}
# The program block, in this order, as the item's metadata (workspace is a local path of the lead's machine: left out).
METADATA_KEYS = ("repo", "stage", "agent", "branch", "pr", "ci", "artifacts", "blockers", "authorization")
# program-board's defaults for an absent key.
METADATA_DEFAULTS = {"stage": "planned", "ci": "none", "artifacts": [], "blockers": []}
# The label namespaces this sync owns (doku-plane --owned-label-prefix): every label it writes starts with one.
LABEL_PREFIXES = ("repo:", "stage:", "milestone:")
_LABEL_VALUE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
_MILESTONE = re.compile(r"^M[0-9]{3,}$")


class MappingError(ValueError):
    """A task value has no mapping; nothing is written."""


def task_number(task_id: str) -> tuple[int, str]:
    found = re.fullmatch(r"TASK-([0-9]+)", task_id)
    return (int(found.group(1)) if found else sys.maxsize, task_id)


def repo_names(repo: str) -> list[str]:
    """The repository names of program.repo: 'doku-automation/doku-plane-sdk + Homelab/homelab-iac' →
    ['doku-plane-sdk', 'homelab-iac']; the owner and a parenthesised note are dropped, names lower-cased."""
    names = []
    for part in re.sub(r"\([^)]*\)", "", repo).split("+"):
        name = part.strip().rstrip("/").rsplit("/", 1)[-1].strip().lower()
        if not _LABEL_VALUE.match(name):
            raise MappingError(f"program.repo {repo!r}: {name!r} is not a repository name")
        if name not in names:
            names.append(name)
    return sorted(names)


def _value(value):
    """A program-block value as JSON text: lists stay lists of strings, None is empty."""
    if isinstance(value, (list, tuple)):
        return [_value(v) for v in value]
    return "" if value is None else str(value)


def state_of(task: dict) -> str:
    status = task.get("status")
    if not isinstance(status, str) or status not in STATES:
        raise MappingError(f"status {status!r} has no Plane state (known: {', '.join(STATES)})")
    stage = task["program"].get("stage", "planned")
    if not isinstance(stage, str) or stage not in program_board.STAGES:
        raise MappingError(f"program.stage {stage!r} is not a program stage")
    if stage not in STATUS_STAGES[status]:
        raise MappingError(f"status {status} contradicts program.stage {stage} "
                           f"(allowed: {', '.join(s for s in program_board.STAGES if s in STATUS_STAGES[status])})")
    return STAGE_STATES.get((status, stage), STATES[status])


_SCALAR = (str, int, float)


def shape_errors(task: dict) -> list[str]:
    """Types the mapping relies on; checked before anything else reads the task, so a malformed value is an
    error line, never a traceback."""
    out = []
    for key in ("status", "priority", "title"):
        if not isinstance(task.get(key), str):
            out.append(f"{key} must be a string, not {type(task.get(key)).__name__}")
    for key in ("summary", "milestone"):
        if task.get(key) is not None and not isinstance(task.get(key), str):
            out.append(f"{key} must be a string")
    depends = task.get("depends_on")
    if depends is not None and not (isinstance(depends, list) and all(isinstance(d, str) for d in depends)):
        out.append("depends_on must be a list of task ids")
    prog = task["program"]
    for key in ("repo", "stage"):
        if key in prog and not isinstance(prog[key], str):
            out.append(f"program.{key} must be a string")
    for key in METADATA_KEYS:
        value = prog.get(key)
        if isinstance(value, list):
            if not all(v is None or isinstance(v, _SCALAR) for v in value):
                out.append(f"program.{key} must hold plain values")
        elif not (value is None or isinstance(value, _SCALAR)):
            out.append(f"program.{key} must be a plain value or a list")
    return out


def item_of(task: dict, path: str, published: set[str]) -> dict:
    prog = task["program"]
    priority = task.get("priority")
    if priority not in PRIORITIES:
        raise MappingError(f"priority {priority!r} has no Plane priority (known: {', '.join(PRIORITIES)})")
    title = str(task.get("title") or "").strip()
    if not title:
        raise MappingError("title is required")
    stage = prog.get("stage", "planned")
    labels = [f"repo:{name}" for name in repo_names(str(prog.get("repo") or ""))] + [f"stage:{stage}"]
    milestone = task.get("milestone")
    if milestone:
        if not _MILESTONE.match(str(milestone)):
            raise MappingError(f"milestone {milestone!r} is not a milestone id")
        labels.append(f"milestone:{milestone}")
    summary = str(task.get("summary") or "").strip()
    description = (f"{summary}\n\n" if summary else "") + f"Task file: [{path}]({TASK_URL}{path})"
    metadata = {key: _value(prog.get(key, METADATA_DEFAULTS.get(key, ""))) for key in METADATA_KEYS}
    depends = task.get("depends_on") or []
    if not isinstance(depends, list):
        raise MappingError("depends_on must be a list")
    return {
        "external_id": task["id"],
        "title": title,
        "description": description,
        "state": state_of(task),
        "priority": PRIORITIES[priority],
        "labels": sorted(labels),
        "blocked_by": sorted({str(d) for d in depends if str(d) in published and str(d) != task["id"]}, key=task_number),
        "metadata": metadata,
    }


def build(root: Path) -> tuple[dict, list[str]]:
    """The items file for root/tasks and the errors found (the file is only meaningful without errors)."""
    tasks, errors = [], []
    for path in sorted((root / "tasks").glob("TASK-*.md")):
        relative = path.relative_to(root).as_posix()
        try:
            meta = program_board.frontmatter(path)
        except Exception as error:  # yaml.YAMLError, a decoding error: reported per file, never a traceback
            errors.append(f"{relative}: frontmatter cannot be read ({type(error).__name__})")
            continue
        if not isinstance(meta, dict) or not meta.get("id"):
            continue
        # As program-board: a missing or null program block is no program block (not published, not on the board).
        if meta.get("program") is None:
            continue
        if not isinstance(meta["id"], str):
            errors.append(f"{relative}: id must be a string")
        elif not isinstance(meta["program"], dict):
            errors.append(f"{meta['id']}: program must be a mapping, not {type(meta['program']).__name__}")
        else:
            tasks.append((meta, relative))
    checked = []
    for meta, path in tasks:
        found = [f"{meta['id']}: {e}" for e in shape_errors(meta)]
        if not found:
            try:
                found = program_board.problems(meta)
            except Exception as error:  # a value program-board cannot read (e.g. an empty program.ci)
                found = [f"{meta['id']}: program block cannot be checked ({type(error).__name__}: {error})"]
        errors += found
        if not found:
            checked.append((meta, path))
    published = {meta["id"] for meta, _ in tasks}
    items = []
    for meta, path in sorted(checked, key=lambda t: task_number(t[0]["id"])):
        try:
            items.append(item_of(meta, path, published))
        except MappingError as error:
            errors.append(f"{meta['id']}: {error}")
    seen = collections.Counter(item["external_id"] for item in items)
    errors += [f"{tid}: task id used by {n} files" for tid, n in sorted(seen.items()) if n > 1]
    return {"items": items}, errors


def render(document: dict) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def summary(document: dict) -> str:
    items = document["items"]
    states = collections.Counter(item["state"] for item in items)
    labels = collections.Counter(label.split(":", 1)[0] + ":" for item in items for label in item["labels"])
    return (f"plane-sync: {len(items)} items; states " + ", ".join(f"{k} {v}" for k, v in sorted(states.items()))
            + "; labels " + ", ".join(f"{k} {v}" for k, v in sorted(labels.items())))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--output", type=Path, help="items file to write (default: standard output)")
    args = ap.parse_args(argv)
    document, errors = build(args.root)
    if errors:
        for error in errors:
            print(f"ERROR {error}", file=sys.stderr)
        print(f"plane-sync: {len(errors)} error(s), no items file written", file=sys.stderr)
        return 1
    text = render(document)
    if args.output is None:
        sys.stdout.write(text)
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=args.output.parent, delete=False,
                                             prefix=f".{args.output.name}.")
        try:
            with handle:
                handle.write(text)
            os.replace(handle.name, args.output)
        except BaseException:
            Path(handle.name).unlink(missing_ok=True)
            raise
    print(summary(document), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
