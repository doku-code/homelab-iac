#!/usr/bin/env python3
"""Program board: the open tasks that carry a `program` block, read from tasks/*.md.

Read-only view of the engineering program for the lead orchestration session
(docs/guides/engineering-orchestration.md). tasks/ stays the only registry; this script
never writes. `--check` validates the program blocks and exits 1 on an error.

Usage: program-board.py [--all] [--check] [--root DIR]
"""
from __future__ import annotations

import argparse
import collections
import re
import sys
from pathlib import Path

import yaml

STAGES = ("planned", "implementation", "review", "ci", "publication", "consumer-integration",
          "operational-verification", "done")
CI_STATES = ("none", "pending", "passed", "failed")
OPEN = ("planned", "in-progress", "blocked")
KEYS = ("repo", "stage", "agent", "workspace", "branch", "pr", "ci", "artifacts", "blockers",
        "authorization", "workstream", "level")
# Optional program.level: `program` keeps a task in the program project (Program Management) whatever its
# repositories (milestone coordination, decisions); `repository` is the default (docs/guides/plane.md "Routing").
LEVELS = ("program", "repository")
# Optional program.workstream: one of these names, exactly (the child labels of Plane's `workstream` label group,
# docs/guides/plane.md). A task without one is not yet triaged.
WORKSTREAMS = ("Infrastructure", "Automation SDK", "Engineering Platform", "Operational Workflows", "Observability",
               "Security and Recovery", "Experiments", "Home Services")

# Optional task frontmatter key `plane: PROJECT-n`: the Plane item this task was promoted from and adopted
# (plane-task.py promote, docs/guides/plane.md "Work originating in Plane"). One task per item.
PLANE_REF = re.compile(r"^[A-Z][A-Z0-9]{1,11}-[1-9][0-9]{0,8}$")


def frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---", 4)
    return (yaml.safe_load(text[4:end]) or {}) if end != -1 else {}


def load(root: Path) -> list[dict]:
    return [m for m in (frontmatter(p) for p in sorted((root / "tasks").glob("TASK-*.md"))) if m.get("id")]


def split_lists(task: dict) -> list[str]:
    """A list field written from a string (`evidence += "text"` instead of appending it) holds one item per
    character: twelve records carried up to 929 such items until 2026-12-07, and a work package would have shown
    each character as its own line."""
    fields = {**{k: v for k, v in task.items() if isinstance(v, list)},
              **{f"program.{k}": v for k, v in (task.get("program") or {}).items() if isinstance(v, list)}
              } if isinstance(task.get("program") or {}, dict) else {}
    return [f"{task['id']}: {name} holds {sum(1 for x in value if x is None or (isinstance(x, str) and len(x) <= 1))} "
            "one-character items: a string was added to the list character by character; join them into one entry"
            for name, value in fields.items()
            if sum(1 for x in value if x is None or (isinstance(x, str) and len(x) <= 1)) > 3]


def problems(task: dict) -> list[str]:
    tid = task["id"]
    out_plane = split_lists(task)
    if "plane" in task and not (isinstance(task["plane"], str) and PLANE_REF.match(task["plane"])):
        out_plane.append(f"{tid}: plane {task['plane']!r} is not a Plane item reference (PROJECT-n)")
    prog = task.get("program")
    if prog is None:
        return out_plane
    if not isinstance(prog, dict):
        return out_plane + [f"{tid}: program must be a mapping"]
    out = out_plane + [f"{tid}: unknown program key {k!r}" for k in prog if k not in KEYS]
    if not prog.get("repo"):
        out.append(f"{tid}: program.repo is required")
    stage = prog.get("stage", "planned")
    if stage not in STAGES:
        out.append(f"{tid}: program.stage {stage!r} not in {list(STAGES)}")
    ci = prog.get("ci", "none")
    if not str(ci or "").split() or str(ci).split()[0] not in CI_STATES:
        out.append(f"{tid}: program.ci must start with one of {list(CI_STATES)}")
    if "workstream" in prog and prog["workstream"] not in WORKSTREAMS:
        out.append(f"{tid}: program.workstream {prog['workstream']!r} not in {list(WORKSTREAMS)}")
    if "level" in prog and prog["level"] not in LEVELS:
        out.append(f"{tid}: program.level {prog['level']!r} not in {list(LEVELS)}")
    for key in ("artifacts", "blockers"):
        if not isinstance(prog.get(key, []), list):
            out.append(f"{tid}: program.{key} must be a list")
    # agent: none (or empty) means nobody is assigned; any other name but the lead needs its workspace.
    if prog.get("agent") not in (None, "", "none", "lead") and not prog.get("workspace"):
        out.append(f"{tid}: a delegated assignment needs program.workspace")
    if stage == "done" and task.get("status") in OPEN:
        out.append(f"{tid}: program.stage done but status {task.get('status')}")
    if task.get("status") == "completed" and stage != "done":
        out.append(f"{tid}: status completed but program.stage {stage}")
    return out


def duplicate_refs(tasks: list[dict]) -> list[str]:
    """A Plane item is adopted by one task at most."""
    seen = collections.defaultdict(list)
    for t in tasks:
        if isinstance(t.get("plane"), str):
            seen[t["plane"]].append(str(t["id"]))
    return [f"{ref}: adopted by {', '.join(ids)}" for ref, ids in sorted(seen.items()) if len(ids) > 1]


def board(tasks: list[dict], show_all: bool) -> str:
    rows = [("TASK", "STATUS", "REPO", "WORKSTREAM", "STAGE", "AGENT", "BRANCH", "PR", "CI", "BLOCKERS", "AUTH")]
    for t in tasks:
        prog = t.get("program") if isinstance(t.get("program"), dict) else None
        if prog is None or (not show_all and t.get("status") not in OPEN):
            continue
        rows.append((t["id"], str(t.get("status", "")), str(prog.get("repo", "")),
                     str(prog.get("workstream") or "-"), str(prog.get("stage", "planned")), str(prog.get("agent") or "-"),
                     str(prog.get("branch") or "-"), str(prog.get("pr") or "-"),
                     str(prog.get("ci", "none")), str(len(prog.get("blockers") or [])),
                     str(prog.get("authorization") or "none")))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--all", action="store_true", help="include completed and cancelled tasks")
    ap.add_argument("--check", action="store_true", help="validate program blocks, exit 1 on error")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = ap.parse_args(argv)
    tasks = load(args.root)
    errors = [e for t in tasks for e in problems(t)] + duplicate_refs(tasks)
    if args.check:
        for e in errors:
            print(f"ERROR {e}", file=sys.stderr)
        print(f"program blocks: {sum(1 for t in tasks if 'program' in t)}, errors: {len(errors)}")
        return 1 if errors else 0
    print(board(tasks, args.all))
    for e in errors:
        print(f"WARNING {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
