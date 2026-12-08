#!/usr/bin/env python3
"""Plane reconciliation of the program tasks: tasks/TASK-*.md with a `program` block → Program Management (HOMEL).

Two modes (TASK-056, docs/guides/plane.md "Program tasks in Plane", ADR-022):

  plane-sync.py [--root DIR] [--output FILE] [--no-harness-check]
      Offline: the desired document (states, milestone modules, items) as JSON; never contacts Plane.
  plane-sync.py reconcile [--apply] [--ownership git|plane] [--url U --workspace W --project P --source S]
                          [--root DIR] [--report FILE]
      Plans (dry run, the default) or applies the document through the doku-plane SDK (scripts/plane_api.py).
      PLANE_API_KEY comes from the environment only. Exit 0 done, 1 error (nothing or not everything written).

The desired document:
- states: the nine states of the design, Todo and In Progress renamed in place (ids kept);
- modules: one per milestones/M*.md, "<id> <title>", its status from the milestone's status;
- items: every task whose frontmatter has a `program` mapping. State from status, stage, blockers and
  dependencies (state_of, STATE_TABLE in the guide); labels `repo:*`, `milestone:*`, `workstream/<name>`;
  modules from `milestone` and `related_milestones`; `done_backed` = status completed and `harness check` clean.
  `stage:` labels are no longer written: the state carries the stage (stale ones are reported, never removed).
- projects (services/plane/projects.yaml, plane_projects.py): every configured project is created when it does
  not exist (with the states and the owned label groups) and gets the configured members. Each item has a
  `project` (plane_projects.route, docs/guides/plane.md "Routing"): program-level work (`program.level: program`,
  several repositories, a repository without a project) in the program project (HOMEL, renamed "Program
  Management", identifier and ids kept), the work of one repository in that repository's project; a task promoted
  from a Plane item (`plane: PROJECT-n`) stays in that item's project and is adopted there, never recreated.
  Milestones: the program project has a module per milestone; a repository project has the modules of the
  milestones its items belong to (same name), and every item carries `milestone:Mxxx`. A dependency between
  items of two projects is a cross-project `blocked_by` relation (Plane relates work items workspace-wide).
- an item that already exists in another project than its routed one (the 55 items created in the program project
  before the routing) stays where it is, reported as `awaiting_migration`, until `migrate` moves it: nothing is
  ever created twice.

  plane-sync.py migrate [--apply] [--ownership git|plane] [--root DIR] [--mapping FILE] [--report FILE]
      Moves the items awaiting migration (Plane cannot move a work item between projects): creates the item in
      its routed project through the reconciliation (description, state, priority, labels, modules, relations),
      copies a person's state and priority (plane ownership), verifies it, records old and new identifiers in the
      committed mapping (services/plane/migration.yaml), then links both items by comments and retires the old
      one: its external source becomes homelab-iac/tasks:moved (it leaves the sync and the board) and its state
      Cancelled. Plans by default; idempotent; never deletes anything.

Ownership (PLANE_OWNERSHIP / --ownership): `git` (default until ADR-022's switch) sets state and priority from
Git on every apply, as before; `plane` sets the priority only at creation and guards the state: a planning state
moves to the one Git derives only while it is the state the sync wrote last (doku-plane's sync-state provenance),
otherwise it is a person's and is kept (people_state drift); an event state set by a person is reported as drift;
an unbacked Done is reverted.

Every value is mapped through an explicit table; an unknown or contradictory value is an error line (exit 1,
nothing written), never a silent default or a traceback. Output is deterministic (sorted, fixed key order).
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TASK_URL = "https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/"
sys.path.insert(0, str(Path(__file__).resolve().parent))

_spec = importlib.util.spec_from_file_location("program_board", Path(__file__).resolve().parent / "program-board.py")
program_board = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(program_board)
import plane_content  # noqa: E402
import plane_description  # noqa: E402
import plane_lock  # noqa: E402
import plane_projects  # noqa: E402

# The fixed targets (also in the Makefile and the Windmill script; tests/plane-sync.py keeps them equal).
PLANE_URL = "https://plane.doku-lab.net"
PLANE_WORKSPACE = "homelab-iac"
PLANE_PROJECT = "HOMEL"
SOURCE = "homelab-iac/tasks"
# A migrated item's old copy: out of the sync and the board, kept for its history (never deleted).
RETIRED_SOURCE = "homelab-iac/tasks:moved"
# The comments that link the two copies of a migrated item (external id <task>/moved-to, <task>/moved-from).
MAPPING = ROOT / "services/plane/migration.yaml"
MAPPING_FORMAT = "homelab-iac-plane-migration/1"

# The states of project HOMEL (name, group, renamed from): the design's table, in board order.
BACKLOG, READY, BLOCKED = "Backlog", "Ready", "Blocked / Waiting for Approval"
IMPLEMENTATION, REVIEW, WAITING_CI = "Implementation", "Review", "Waiting for CI"
INTEGRATION, DONE, CANCELLED = "Integration / Operational Verification", "Done", "Cancelled"
STATES = (
    {"name": BACKLOG, "group": "backlog"},
    {"name": READY, "group": "unstarted", "rename_from": "Todo"},
    {"name": BLOCKED, "group": "unstarted"},
    {"name": IMPLEMENTATION, "group": "started", "rename_from": "In Progress"},
    {"name": REVIEW, "group": "started"},
    {"name": WAITING_CI, "group": "started"},
    {"name": INTEGRATION, "group": "started"},
    {"name": DONE, "group": "completed"},
    {"name": CANCELLED, "group": "cancelled"},
)
# People's planning decisions (kept under the guard), the orchestrator's event states (a person setting one is
# drift, not reverted), and Done (reverted when Git does not back it).
PEOPLE_STATES = (BACKLOG, READY, BLOCKED, CANCELLED)
EVENT_STATES = (IMPLEMENTATION, REVIEW, WAITING_CI, INTEGRATION)
GUARD = {"people_states": list(PEOPLE_STATES), "event_states": list(EVENT_STATES), "done_state": DONE}
# program.stage past planned → the state that carries it.
STAGE_STATES = {"implementation": IMPLEMENTATION, "review": REVIEW, "ci": WAITING_CI, "publication": INTEGRATION,
                "consumer-integration": INTEGRATION, "operational-verification": INTEGRATION}
# The program stages each status admits; any other pair contradicts itself and is an error (fails closed).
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
# Milestone status → Plane module status.
MODULE_STATUS = {"planned": "planned", "active": "in-progress", "blocked": "paused", "completed": "completed",
                 "cancelled": "cancelled"}
# The program block, in this order, as the item's metadata (workspace is a local path of the lead's machine: left out).
METADATA_KEYS, METADATA_DEFAULTS = plane_description.METADATA_KEYS, plane_description.METADATA_DEFAULTS
# The label namespaces this sync owns: two prefixes and the `workstream` label group (its children, written
# `workstream/<name>`); `stage:` is retired (reported as stale, removed by the lead).
# `approval:` as a whole: doku-plane 0.3.0 accepts only a namespace (a prefix ending in ':' or '/'), not one exact
# label, so a person's other approval:* label on a managed item is removed by the sync (reported as an operation).
LABEL_PREFIXES = ("repo:", "milestone:", "approval:")
# approval:operator: an open task whose program.authorization starts with one of these (the operator's decision or
# approval is pending; ADR-021 lists what needs it). The "operator decisions and approvals" view filters on it.
APPROVAL_LABEL = "approval:operator"
APPROVAL_PREFIXES = ("needs the operator", "needs operator", "required")
LABEL_GROUPS = ("workstream",)
RETIRED_LABEL_PREFIXES = ("stage:",)
OWNERSHIPS = {
    "git": {"state_policy": "own", "priority_policy": "own"},
    "plane": {"state_policy": "guarded", "priority_policy": "create-only"},
}
_LABEL_VALUE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
_MILESTONE = re.compile(r"^M[0-9]{3,}$")


class MappingError(ValueError):
    """A task value has no mapping; nothing is written."""


def task_number(task_id: str) -> tuple[int, str]:
    found = re.fullmatch(r"TASK-([0-9]+)", task_id)
    return (int(found.group(1)) if found else sys.maxsize, task_id)


def repo_names(repo: str) -> list[str]:
    """The repository names of program.repo (plane_projects.repo_names), a bad one a MappingError."""
    try:
        return plane_projects.repo_names(repo)
    except plane_projects.ConfigError as error:
        raise MappingError(str(error)) from None


def needs_approval(task: dict) -> bool:
    """An open task waiting for the operator's decision or approval (program.authorization, APPROVAL_PREFIXES)."""
    text = str(task["program"].get("authorization") or "").strip().lower()
    return task.get("status") not in ("completed", "cancelled") and text.startswith(APPROVAL_PREFIXES)


_value = plane_description._value


def state_of(task: dict, statuses: dict[str, str]) -> str:
    """The Plane state Git derives for a task (the design's state table). statuses: task id → status of every
    task in tasks/ (a dependency that is not there counts as open)."""
    status = task.get("status")
    if not isinstance(status, str) or status not in STATUS_STAGES:
        raise MappingError(f"status {status!r} has no Plane state (known: {', '.join(STATUS_STAGES)})")
    prog = task["program"]
    stage = prog.get("stage", "planned")
    if not isinstance(stage, str) or stage not in program_board.STAGES:
        raise MappingError(f"program.stage {stage!r} is not a program stage")
    if stage not in STATUS_STAGES[status]:
        raise MappingError(f"status {status} contradicts program.stage {stage} "
                           f"(allowed: {', '.join(s for s in program_board.STAGES if s in STATUS_STAGES[status])})")
    if status == "completed":
        return DONE
    if status == "cancelled":
        return CANCELLED
    if status == "blocked" or (prog.get("blockers") and not prog.get("agent")):
        return BLOCKED  # blocked, or waiting on something with no agent working
    if stage != "planned":
        return STAGE_STATES[stage]
    if any(statuses.get(str(d)) != "completed" for d in task.get("depends_on") or []):
        return BACKLOG  # a dependency is still open
    if not prog.get("workstream"):
        return BACKLOG  # not yet triaged
    return READY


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
    for key in ("depends_on", "related_milestones"):
        value = task.get(key)
        if value is not None and not (isinstance(value, list) and all(isinstance(d, str) for d in value)):
            out.append(f"{key} must be a list of ids")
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


def milestone_ids(task: dict) -> list[str]:
    ids = ([task["milestone"]] if task.get("milestone") else []) + list(task.get("related_milestones") or [])
    for mid in ids:
        if not _MILESTONE.match(str(mid)):
            raise MappingError(f"milestone {mid!r} is not a milestone id")
    return sorted(set(map(str, ids)))


# The rendering inputs of each task of the last build (external id → keyword arguments of plane_content.render):
# the reconciliation renders a description again at the commit Plane already shows (settle_descriptions).
RENDER_INPUTS: dict[str, dict] = {}
RENDER_META: dict[str, dict] = {}
_SHA = re.compile(r"^[0-9a-f]{40}$")


def content_digest(markdown: str, metadata: dict | None = None) -> str:
    """The `content` metadata value: `sha256:<body>/<meta>` (plane_description: the canonical body as doku-plane
    renders it, and the metadata list without this row)."""
    return "sha256:" + plane_description.content_value(markdown, metadata or {}).removeprefix("sha256:")


def secret_findings(text: str) -> list[tuple[str, int]]:
    """The harness content scan of a task file (plane_description.secret_findings); without the harness nothing is
    rendered rather than something unscanned (MappingError)."""
    try:
        return plane_description.secret_findings(text)
    except ImportError as error:
        raise MappingError("the harness content scan is not available (install tools/agent-harness)") from error


doc_index = plane_description.doc_index
links_of = plane_description.links_of
SOURCE_NOTE: list[str] = []  # why the run renders at the commit it does (for the report)


def source_commit(root: Path, given: str | None = None) -> str | None:
    """The commit the content is rendered from: `given` (--source-commit; the Windmill job reads it from the
    archive of main), else the checkout's HEAD when tasks/, milestones/ and docs/ are clean and HEAD is on
    origin/main as the checkout knows it (no network; the lead fetches before a live apply); else None (the links
    point at main). The reason is kept in SOURCE_NOTE."""
    SOURCE_NOTE.clear()
    if given:
        if not _SHA.match(given):
            raise MappingError(f"--source-commit {given!r} is not a 40-hex commit id")
        SOURCE_NOTE.append(f"--source-commit {given[:12]}")
        return given
    commit, why = plane_description.head_commit(root)
    SOURCE_NOTE.append(why)
    return commit


def item_of(task: dict, path: str, published: set[str], statuses: dict[str, str], modules: dict[str, str],
            harness_clean: bool, render: dict | None = None) -> dict:
    prog = task["program"]
    priority = task.get("priority")
    if priority not in PRIORITIES:
        raise MappingError(f"priority {priority!r} has no Plane priority (known: {', '.join(PRIORITIES)})")
    title = str(task.get("title") or "").strip()
    if not title:
        raise MappingError("title is required")
    labels = [f"repo:{name}" for name in repo_names(str(prog.get("repo") or ""))]
    milestones = milestone_ids(task)
    labels += [f"milestone:{mid}" for mid in milestones]
    if prog.get("workstream"):
        labels.append(f"workstream/{prog['workstream']}")
    if needs_approval(task):
        labels.append(APPROVAL_LABEL)
    unknown = [mid for mid in milestones if mid not in modules]
    if unknown:
        raise MappingError(f"milestone {unknown[0]} has no file milestones/{unknown[0]}-*.md")
    summary = str(task.get("summary") or "").strip()
    metadata = plane_description.git_metadata(task)
    if render is None:  # the short form (a summary and the link): only when no body is given
        description = (f"{summary}\n\n" if summary else "") + f"Task file: [{path}]({TASK_URL}{path})"
    else:
        description = plane_content.render(task, **render)
        RENDER_INPUTS[task["id"]], RENDER_META[task["id"]] = render, task
        metadata["source"] = f"{path} @ {render['commit'] or 'main'}"
        metadata["content"] = content_digest(description, metadata)
    state = state_of(task, statuses)
    return {
        "external_id": task["id"],
        "title": title,
        "description": description,
        "state": state,
        "priority": PRIORITIES[priority],
        "labels": sorted(labels),
        "modules": sorted(modules[mid] for mid in milestones),
        "blocked_by": sorted({str(d) for d in task.get("depends_on") or [] if str(d) in published and str(d) != task["id"]},
                             key=task_number),
        "done_backed": task.get("status") == "completed" and harness_clean,
        "metadata": metadata,
    }


def module_specs(root: Path) -> tuple[list[dict], dict[str, str], list[str]]:
    """One module per milestones/M*.md: (specs, milestone id → module name, errors)."""
    specs, names, errors = [], {}, []
    for path in sorted((root / "milestones").glob("M*.md")):
        relative = path.relative_to(root).as_posix()
        try:
            meta = program_board.frontmatter(path)
        except Exception as error:  # noqa: BLE001 - reported per file
            errors.append(f"{relative}: frontmatter cannot be read ({type(error).__name__})")
            continue
        mid, title, status = meta.get("id"), meta.get("title"), meta.get("status")
        if not (isinstance(mid, str) and _MILESTONE.match(mid) and isinstance(title, str) and title.strip()):
            errors.append(f"{relative}: a milestone needs an id M<nnn> and a title")
            continue
        if status not in MODULE_STATUS:
            errors.append(f"{mid}: milestone status {status!r} has no module status (known: {', '.join(MODULE_STATUS)})")
            continue
        name = f"{mid} {title.strip()}"
        names[mid] = name
        summary = str(meta.get("summary") or "").strip()
        specs.append({"name": name, "status": MODULE_STATUS[status],
                      "description": (f"{summary}\n\n" if summary else "") + f"Milestone file: [{relative}]({TASK_URL}{relative})"})
    return specs, names, errors


def build(root: Path, harness_clean: bool = False, config: dict | None = None, commit: str | None = None,
          full: bool = True) -> tuple[dict, list[str]]:
    """The desired document for root and the errors found (meaningful only without errors). An item promoted
    from Plane carries `plane` (PROJECT-n): its project is checked against the projects configuration. `full`: the
    description is the whole task (plane_content.render) at `commit`; otherwise the short form."""
    RENDER_INPUTS.clear()
    RENDER_META.clear()
    modules, module_names, errors = module_specs(root)
    if config is None:
        try:
            config = plane_projects.load()
        except plane_projects.ConfigError as error:
            return {"states": [dict(s) for s in STATES], "modules": modules, "items": []}, errors + [str(error)]
    tasks, statuses = [], {}
    for path in sorted((root / "tasks").glob("TASK-*.md")):
        relative = path.relative_to(root).as_posix()
        try:
            meta = program_board.frontmatter(path)
        except Exception as error:  # yaml.YAMLError, a decoding error: reported per file, never a traceback
            errors.append(f"{relative}: frontmatter cannot be read ({type(error).__name__})")
            continue
        if not isinstance(meta, dict) or not meta.get("id"):
            continue
        if isinstance(meta["id"], str):
            statuses[meta["id"]] = meta.get("status")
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
            except Exception as error:  # noqa: BLE001 - a value program-board cannot read (e.g. an empty program.ci)
                found = [f"{meta['id']}: program block cannot be checked ({type(error).__name__}: {error})"]
        errors += found
        if not found:
            checked.append((meta, path))
    published = {meta["id"] for meta, _ in tasks}
    items = []
    docs = doc_index(root) if full and checked else {}
    links = links_of(config)
    for meta, path in sorted(checked, key=lambda t: task_number(t[0]["id"])):
        try:
            render = None
            if full:
                text = (root / path).read_text(encoding="utf-8")
                end = text.find("\n---", 4) if text.startswith("---\n") else -1
                body = text[end + 4:] if end != -1 else text
                render = {"body": body, "path": path, "links": links, "commit": commit, "docs": docs,
                          "flagged": secret_findings(text) or None, "measure": plane_description.html_length}
            item = item_of(meta, path, published, statuses, module_names, harness_clean, render)
            item["project"] = plane_projects.task_projects(meta, config)[0]
            if meta.get("plane"):
                item["plane"] = meta["plane"]
            items.append(item)
        except (MappingError, plane_projects.ConfigError) as error:
            errors.append(f"{meta['id']}: {error}")
    seen = collections.Counter(item["external_id"] for item in items)
    errors += [f"{tid}: task id used by {n} files" for tid, n in sorted(seen.items()) if n > 1]
    errors += program_board.duplicate_refs([meta for meta, _ in tasks])
    return {"states": [dict(s) for s in STATES], "modules": modules, "items": items}, errors


def split(document: dict, config: dict, stay: dict[str, str] | None = None) -> tuple[dict[str, dict], list[dict]]:
    """One document per configured project ({project: document}, the program project first) and the dependencies
    that cross projects ({external_id, item_project, blocked_by, project}: written as cross-project relations).
    `stay`: external id → the project an item already lives in when that is not its routed one (it stays there
    until `migrate` moves it). The program project has every milestone module; a repository project the modules of
    its own items' milestones."""
    program = config["program"]
    stay = stay or {}
    where = {item["external_id"]: stay.get(item["external_id"], item["project"]) for item in document["items"]}
    out: dict[str, dict] = {program: {"states": document["states"], "modules": document["modules"], "items": []}}
    for ident in config["projects"]:
        out.setdefault(ident, {"states": document["states"], "modules": [], "items": []})
    crossing = []
    for item in document["items"]:
        project = where[item["external_id"]]
        kept = [d for d in item["blocked_by"] if where.get(d) == project]
        crossing += [{"external_id": item["external_id"], "item_project": project, "blocked_by": d, "project": where[d]}
                     for d in item["blocked_by"] if d not in kept]
        out.setdefault(project, {"states": document["states"], "modules": [], "items": []})["items"].append({**item, "blocked_by": kept})
    specs = {module["name"]: module for module in document["modules"]}
    for project, part in out.items():
        if project != program:
            part["modules"] = [specs[name] for name in sorted({m for i in part["items"] for m in i["modules"]})]
    return out, crossing


def harness_check(root: Path) -> tuple[bool, str]:
    """`harness check` in root: (clean, last line). PLANE_SYNC_HARNESS overrides the command (a shell word list)."""
    command = shlex.split(os.environ.get("PLANE_SYNC_HARNESS", "")) or [
        str(ROOT / ".venv/bin/harness") if (ROOT / ".venv/bin/harness").exists() else (shutil.which("harness") or "harness")]
    try:
        env = {k: v for k, v in os.environ.items() if k not in ("PLANE_API_KEY", "PLANE_TASK_SPEC", "PLANE_TASK_CHILD")}
        result = subprocess.run([*command, "check"], cwd=root, capture_output=True, text=True, timeout=600, env=env)
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, f"harness check could not run: {error}"
    lines = (result.stdout + result.stderr).strip().splitlines()
    return result.returncode == 0, (lines[-1] if lines else f"exit {result.returncode}")


def policy(ownership: str, source: str = SOURCE) -> dict:
    if ownership not in OWNERSHIPS:
        raise MappingError(f"ownership must be one of {', '.join(OWNERSHIPS)}, not {ownership!r}")
    return {"external_source": source, "owned_label_prefixes": list(LABEL_PREFIXES),
            "owned_label_groups": list(LABEL_GROUPS), **OWNERSHIPS[ownership],
            "guard": GUARD if ownership == "plane" else None}


def stale_labels(board: list[dict]) -> list[dict]:
    """Labels of a retired namespace still on an item: reported for the lead to remove, never removed here."""
    return [{"external_id": item["external_id"], "label": label} for item in board for label in item["labels"]
            if label.startswith(RETIRED_LABEL_PREFIXES)]


def render(document: dict) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def summary(document: dict) -> str:
    items = document["items"]
    states = collections.Counter(item["state"] for item in items)
    labels = collections.Counter(re.split(r"(?<=[:/])", label, maxsplit=1)[0] for item in items for label in item["labels"])
    return (f"plane-sync: {len(items)} items, {len(document['modules'])} modules; states "
            + ", ".join(f"{k} {v}" for k, v in sorted(states.items()))
            + "; labels " + ", ".join(f"{k} {v}" for k, v in sorted(labels.items())))


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False, prefix=f".{path.name}.")
    try:
        with handle:
            handle.write(text)
        os.replace(handle.name, path)
    except BaseException:
        Path(handle.name).unlink(missing_ok=True)
        raise


# The scheduled reconciliation in Windmill (windmill/f/plane/reconcile_every_15min.schedule.yaml): while it is
# enabled it owns the writes, and a local apply refuses. Checked live, never from the committed file.
WINDMILL_URL = "https://windmill.doku-lab.net"
WINDMILL_WORKSPACE = "homelab"
SCHEDULE_PATH = "f/plane/reconcile_every_15min"


SCHEDULE_SCRIPT = "f/plane/reconcile"


def schedule_refusal() -> str | None:
    """None when a local apply may write; else why not. Fails closed: a local apply runs only when Windmill's API
    (WINDMILL_TOKEN, store path /windmill) finds the schedule, it is the reconciliation's (path and script match)
    and it is disabled, or with the explicit override PLANE_SYNC_LOCAL=1, which the output names. A 404 is a refusal
    too (the schedule may live under another path or workspace). Windmill and a local writer are not serialised by a
    lock (they run on different hosts): only by this check and the SDK's compare-and-set. The scheduled job itself
    (PLANE_SYNC_RUNNER=windmill, set by windmill/f/plane/reconcile.py) is not checked: one run at a time by its own
    concurrency limit."""
    if os.environ.get("PLANE_SYNC_RUNNER") == "windmill":
        return None
    if os.environ.get("PLANE_SYNC_LOCAL") == "1":
        print("plane-sync: WARNING PLANE_SYNC_LOCAL=1: the Windmill schedule is not checked; only compare-and-set "
              "separates this apply from a scheduled run", file=sys.stderr)
        return None
    force = "; set PLANE_SYNC_LOCAL=1 to write anyway"
    token = os.environ.get("WINDMILL_TOKEN")
    if not token:
        return f"cannot tell whether the Windmill schedule {SCHEDULE_PATH} is enabled (no WINDMILL_TOKEN, store path /windmill){force}"
    url = f"{os.environ.get('WINDMILL_URL') or WINDMILL_URL}/api/w/{WINDMILL_WORKSPACE}/schedules/get/{SCHEDULE_PATH}"
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            answer = json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return f"Windmill has no schedule {SCHEDULE_PATH} in workspace {WINDMILL_WORKSPACE}: cannot tell where it runs{force}"
        return f"Windmill answered {error.code} for the schedule {SCHEDULE_PATH}: cannot tell whether it is enabled{force}"
    except (OSError, ValueError) as error:
        return f"Windmill cannot be asked about the schedule {SCHEDULE_PATH} ({type(error).__name__}){force}"
    if not isinstance(answer, dict):
        return f"Windmill's answer for {SCHEDULE_PATH} is not a schedule: cannot tell{force}"
    if answer.get("path") != SCHEDULE_PATH or answer.get("script_path") != SCHEDULE_SCRIPT:
        return (f"Windmill's schedule {SCHEDULE_PATH} does not match (path {answer.get('path')!r}, script "
                f"{answer.get('script_path')!r}, expected {SCHEDULE_SCRIPT!r}): cannot tell{force}")
    if answer.get("enabled") is True:
        return f"the scheduled reconciliation {SCHEDULE_PATH} is enabled in Windmill: it owns the writes{force}"
    if answer.get("enabled") is False:
        return None
    return f"Windmill's answer for {SCHEDULE_PATH} has no enabled flag: cannot tell{force}"


def disabled(what: str, apply: bool) -> int | None:
    """The cutover switch (services/plane/projects.yaml `writes: disabled`, TASK-097): a plan says the synchronization is
    disabled and exits 0; an apply is refused (exit 1). Neither reads Plane, the lock or the secret store's key."""
    refusal = plane_projects.writes_refusal()
    if not refusal:
        return None
    if apply:
        print(f"plane-sync: REFUSED {what} --apply: {refusal}; nothing sent to Plane", file=sys.stderr)
        return 1
    print(json.dumps({"mode": "disabled", "what": what, "reason": refusal}))
    print(f"plane-sync: {what} disabled: {refusal}; nothing read, nothing written", file=sys.stderr)
    return 0


def errors_out(errors: list[str], what: str) -> int:
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    print(f"plane-sync: {len(errors)} error(s), {what}", file=sys.stderr)
    return 1


def main_items(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Offline: the desired Plane document of the program tasks, as JSON.")
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--output", type=Path, help="file to write (default: standard output)")
    ap.add_argument("--no-harness-check", action="store_true", help="do not run harness check (done_backed is false)")
    args = ap.parse_args(argv)
    clean = False
    if not args.no_harness_check:
        clean, line = harness_check(args.root)
        print(f"plane-sync: harness check {'clean' if clean else 'NOT clean'} ({line})", file=sys.stderr)
    document, errors = build(args.root, clean)
    if errors:
        return errors_out(errors, "no file written")
    text = render(document)
    if args.output is None:
        sys.stdout.write(text)
    else:
        write_atomic(args.output, text)
    print(summary(document), file=sys.stderr)
    return 0


def project_description(ident: str, config: dict) -> str:
    repo = plane_projects.repository_of_project(ident, config)
    what = (f"Work of the repository {repo[1]['forgejo']}: one repository, one project." if repo else
            "Program-level work of the DokuLab program: milestones, cross-repository work, decisions.")
    return what + " Configured in services/plane/projects.yaml (homelab-iac); tasks/ in Git keeps the definitions."


def setup_projects(session, config: dict, *, apply: bool) -> tuple[dict, dict, list[dict]]:
    """Every configured project exists (created when missing; the program project renamed to its configured name)
    and has the configured members: ({identifier: session} of the projects that exist and are ours, {identifier:
    status}, [member status]). A repository project that exists but was not created by the automation account (and
    is not in `adopt`), or has another name, is a `conflict`: left untouched, its items wait."""
    import plane_api

    wanted = plane_projects.member_ids(config)
    lead = wanted.get("operator")
    me = plane_api.me(session)
    order = [config["program"]] + sorted(p for p in config["projects"] if p != config["program"])
    sessions, projects, members = {}, {}, []
    for ident in order:
        done = plane_api.ensure_project(session, ident, config["projects"][ident]["name"], lead=lead,
                                        description=project_description(ident, config), apply=apply,
                                        program=ident == config["program"],
                                        adopt=plane_projects.adoptable(ident, config), me=me)
        projects[ident] = done
        if done["id"] is None:
            continue
        sessions[ident] = plane_api.project(session, ident)
        members += [{**m, "project": ident} for m in plane_api.ensure_members(sessions[ident], wanted, apply=apply)]
    return sessions, projects, members


FINISHED = (DONE, CANCELLED)

def live_description(html_text: str) -> dict:
    """What a work item's description says about itself (plane_description.inspect), plus `stored`: the content
    value the sync wrote (`sha256:<body>/<meta>`, None before TASK-087)."""
    state = plane_description.inspect(html_text)
    stored = f"sha256:{state['stored_body']}/{state['stored_meta']}" if state["stored_meta"] else None
    return {**state, "stored": stored}


def legacy_digest(item: dict) -> str:
    """The body digest of the description as written before TASK-087 (the summary and the task-file link)."""
    inputs = RENDER_INPUTS.get(item["external_id"]) or {}
    path = inputs.get("path") or ""
    summary = str((RENDER_META.get(item["external_id"]) or {}).get("summary") or "").strip()
    return plane_description.body_digest((f"{summary}\n\n" if summary else "") + f"Task file: [{path}]({TASK_URL}{path})")


def rerender(item: dict, commit: str | None) -> None:
    """The item's description and metadata rendered at `commit` (the same content, other links)."""
    inputs = {**RENDER_INPUTS[item["external_id"]], "commit": commit}
    item["description"] = plane_content.render(RENDER_META[item["external_id"]], **inputs)
    metadata = {k: v for k, v in item["metadata"].items() if k != "content"}
    metadata["source"] = f"{inputs['path']} @ {commit or 'main'}"
    item["metadata"] = {**metadata, "content": content_digest(item["description"], metadata)}


def description_refused(done: dict) -> list[dict]:
    """The failed writes refused *because of the description*: the planned write carried it, and the answer is 413
    (a request body above a proxy's limit) or names the description. Reported apart from the other failures; any
    other failure (a 400 for another reason included) stays `failed`. doku-plane records each failure for its item and
    goes on, so the project's other items are written. Whether a proxy's 413 reaches the SDK as an error with a status
    is a live check (docs/guides/plane.md)."""
    with_description = {op.get("external_id") for op in done.get("operations", [])
                        if "description" in (op.get("changes") or op.get("fields") or {})}
    return [entry for entry in done.get("failed", []) if isinstance(entry, dict)
            and entry.get("op") in ("create_work_item", "update_work_item", "create", "update")
            and entry.get("external_id") in with_description
            and (entry.get("status") == 413 or "description" in str(entry.get("reason") or "").lower())]


def refused_state(path: Path) -> dict[str, str]:
    """The refusals already reported: {external id: content digest} for refused descriptions, {"notice:<external
    id>": text digest} for replaced-description notices Plane refused. Missing or unreadable: none."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def settle_descriptions(part: dict, live: dict[str, dict], ownership: str, take: set[str], commit: str | None,
                        root: Path | None = None) -> dict:
    """Before the reconciliation of one project: each existing item's description against what Plane holds
    (plane_description.edited: the body and the metadata area, both against the digests the sync wrote).

    - not edited, same content: rendered at the commit Plane shows, so nothing is written. That commit is checked
      against origin/main (plane_description.on_main): on main, kept; known and not on main (an apply from an
      unpushed checkout: its permalinks answer 404), rendered at the run's commit when that one is on main
      (`relinked`), else kept and counted (`dead_links`); unknown to this checkout, kept and counted
      (`unknown_commits`), never rewritten to an older commit;
    - not edited, content changed in Git: rendered at the run's commit and written;
    - edited by a person: under `plane` ownership the description is **held** (the item stays in the document, its
      other Git-owned fields are written; the description change is dropped from the plan: plane_api.reconcile
      `hold_description`), drift `description_edited`; `--take-description TASK` writes Git's version. Under `git`
      Git's version is written (drift `description_overwritten`). Whenever an edited description is replaced, the
      text is saved first as a notice on the item (`replaced`: plane_api.replaced_notice).

    Returns {report, drift, held: {external id}, replaced: [{external_id, id, html}], relinked, dead_links};
    `part` is changed in place (descriptions re-rendered)."""
    report, drift, held, replaced = [], [], set(), []
    relinked = dead = unknown = 0
    for item in part["items"]:
        tid = item["external_id"]
        here = live.get(tid)
        if here is None or tid not in RENDER_INPUTS:
            report.append({"external_id": tid, "status": "new" if here is None else "short form"})
            continue
        html_text = here.get("description_html") or ""
        changed, state = plane_description.edited(html_text, legacy_body=legacy_digest(item))
        stored = f"sha256:{state['stored_body']}/{state['stored_meta']}" if state["stored_meta"] else None
        if changed:
            if ownership == "plane" and tid not in take:
                held.add(tid)
                drift.append({"kind": "description_edited", "external_id": tid, "held": "description only",
                              "fix": f"keep Plane's text (nothing to do), or write Git's: --take-description {tid}"})
                report.append({"external_id": tid, "status": "held: edited in Plane"})
                continue
            if ownership != "plane":
                drift.append({"kind": "description_overwritten", "external_id": tid, "note": "edited in Plane; Git owns it"})
            replaced.append({"external_id": tid, "id": here.get("id"), "html": html_text})
            report.append({"external_id": tid, "status": "taken from Git" if tid in take else "overwritten"})
            continue
        if state["commit"] != commit:
            rerender(item, state["commit"])
            if item["metadata"]["content"] != stored:
                rerender(item, commit)  # the content changed: rendered from the run's commit
            elif state["commit"] and root is not None:
                where = plane_description.on_main(root, state["commit"])
                if where is None:
                    unknown += 1  # this checkout cannot tell (e.g. behind the commit Windmill stored): kept
                elif where is False:
                    if commit and plane_description.on_main(root, commit) is True:
                        rerender(item, commit)
                        relinked += 1
                    else:
                        dead += 1
        status = "unchanged" if item["metadata"]["content"] == stored else "rendered"
        report.append({"external_id": tid, "status": status})
    return {"report": report, "drift": drift, "held": held, "replaced": replaced, "relinked": relinked, "dead_links": dead,
            "unknown_commits": unknown}


def locations(boards: dict[str, list[dict]], document: dict) -> tuple[dict[str, str], list[dict], list[dict]]:
    """Where each item is against where it belongs. (stay, awaiting, kept): `stay` maps an item that exists only
    outside its routed project to the project it is in (it stays there until migrated); `awaiting` lists every open
    item with a copy outside its routed project ({external_id, from, to, created}: created when the routed copy
    exists too, an interrupted migration); `kept` lists the finished items (Done, Cancelled) that exist only outside
    their routed project: they stay where they were finished, with their history, and are never migrated."""
    found: dict[str, list[tuple[str, dict]]] = {}
    for ident, board in sorted(boards.items()):
        for entry in board:
            found.setdefault(entry["external_id"], []).append((ident, entry))
    stay, awaiting, kept = {}, [], []
    for item in document["items"]:
        here = found.get(item["external_id"], [])
        projects = [p for p, _ in here]
        elsewhere = [(p, e) for p, e in here if p != item["project"]]
        if not elsewhere:
            continue
        if item["project"] not in projects:
            stay[item["external_id"]] = elsewhere[0][0]
            if elsewhere[0][1]["state"] in FINISHED:
                kept.append({"external_id": item["external_id"], "project": elsewhere[0][0], "state": elsewhere[0][1]["state"]})
                continue
        awaiting.append({"external_id": item["external_id"], "from": elsewhere[0][0], "to": item["project"],
                         "created": item["project"] in projects})
    order = lambda a: task_number(a["external_id"])  # noqa: E731
    return stay, sorted(awaiting, key=order), sorted(kept, key=order)


def retired_items(sessions: dict, source: str = RETIRED_SOURCE) -> dict[str, dict[str, dict]]:
    """project → external id → the board entry of each retired copy (left behind by a migration)."""
    import plane_api

    return {ident: {e["external_id"]: e for e in plane_api.read_board(here, source, ready_state=READY)}
            for ident, here in sessions.items()}


def drop_retired(documents: dict[str, dict], boards: dict[str, list[dict]], retired: dict[str, dict]) -> list[dict]:
    """The reconciliation never creates an item in a project that holds a retired copy of the same task: the item is
    left out of that project's document and reported `retired_here` (only `migrate` re-enters a project, by
    reactivating the retired copy). Covers a run whose boards were read before a retirement, a routing that sends a
    task back to where it was, and the code before the routing. Returns the refused items."""
    out = []
    for project, part in documents.items():
        live = {e["external_id"] for e in boards.get(project, [])}
        gone = {i["external_id"] for i in part["items"] if i["external_id"] in retired.get(project, {})
                and i["external_id"] not in live}
        if not gone:
            continue
        part["items"] = [{**i, "blocked_by": [b for b in i.get("blocked_by", []) if b not in gone]}
                         for i in part["items"] if i["external_id"] not in gone]
        out += [{"external_id": tid, "project": project, "retired": retired[project][tid]["ref"],
                 "detail": f"{retired[project][tid]['ref']} is the retired copy of {tid} in {project}: nothing is "
                           "created there; run plane-sync.py migrate (it reactivates the retired copy)"}
                for tid in sorted(gone, key=task_number)]
    return out


def cross_relations(sessions: dict, crossing: list[dict], source: str, *, apply: bool) -> tuple[list[dict], list[dict]]:
    """The cross-project dependencies as blocked_by relations (only added, never removed): (entries, failed)."""
    import plane_api

    entries, failed = [], []
    for cross in crossing:
        entry = dict(cross)
        try:
            a, b = sessions.get(cross["item_project"]), sessions.get(cross["project"])
            item = a and plane_api.item_by_external_id(a, source, cross["external_id"])
            dep = b and plane_api.item_by_external_id(b, source, cross["blocked_by"])
            if not item or not dep:
                entry["status"] = "waiting: an item is not created yet"
            else:
                added = plane_api.missing_relations(a, item["id"], "blocked_by", [dep["id"]], apply=apply)
                entry["status"] = ("related" if apply else "would relate") if added else "present"
        except plane_api.PlaneFailure as error:
            entry["status"] = "failed"
            failed.append({"op": "cross_relation", "external_id": cross["external_id"], "blocked_by": cross["blocked_by"],
                           "reason": str(error)})
        entries.append(entry)
    return entries, failed


def prepare(args, what: str):
    """The common start of reconcile and migrate: (rules, clean, document, config) or an exit code."""
    try:
        rules = policy(args.ownership, args.source)
    except MappingError as error:
        print(f"plane-sync: {error}", file=sys.stderr)
        return 2
    if args.apply and what == "reconcile":  # migrate checks more strictly (migrate_refusal) before this
        refusal = schedule_refusal()
        if refusal:
            return errors_out([refusal], "nothing sent to Plane")
    clean, line = harness_check(args.root)
    print(f"plane-sync: harness check {'clean' if clean else 'NOT clean'} ({line})", file=sys.stderr)
    try:
        args.commit = source_commit(args.root, getattr(args, "source_commit", None))
    except MappingError as error:
        return errors_out([str(error)], "nothing sent to Plane")
    document, errors = build(args.root, clean, commit=args.commit)
    if errors:
        return errors_out(errors, "nothing sent to Plane")
    if args.ownership == "plane" and not clean:
        # Under the guard an unbacked Done is reverted: with harness check failing every Done would look
        # unbacked. Refuse instead of reverting the whole board; the failing job makes it visible.
        return errors_out([f"harness check is not clean ({line}): Done cannot be judged"], "nothing sent to Plane")
    print(summary(document), file=sys.stderr)
    return rules, clean, document, plane_projects.load()


def arguments(prog: str, description: str) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=prog, description=description)
    ap.add_argument("--apply", action="store_true", help="write (default: dry run, nothing written)")
    ap.add_argument("--ownership", default=os.environ.get("PLANE_OWNERSHIP") or "git", help="git (default) or plane")
    ap.add_argument("--url", default=PLANE_URL)
    ap.add_argument("--workspace", default=PLANE_WORKSPACE)
    ap.add_argument("--project", default=PLANE_PROJECT)
    ap.add_argument("--source", default=SOURCE)
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--report", type=Path, help="also write the result JSON here")
    ap.add_argument("--refused-state", type=Path, default=plane_lock.state_dir() / "description-refused.json",
                    help="refused descriptions already reported (item and digest; Windmill keeps it in its script state)")
    ap.add_argument("--source-commit", help="the commit tasks/ was read at (default: the checkout's clean HEAD)")
    ap.add_argument("--take-description", action="append", default=[], metavar="TASK",
                    help="under plane ownership: write Git's description over a person's edit of this task's item")
    return ap


def main_reconcile(argv: list[str]) -> int:
    import plane_api

    args = arguments("plane-sync.py reconcile", "Plan or apply the reconciliation.").parse_args(argv)
    off = disabled("reconcile", args.apply)
    if off is not None:
        return off
    ready = prepare(args, "reconcile")
    if isinstance(ready, int):
        return ready
    rules, clean, document, config = ready
    result = {"projects": {}, "members": [], "states": {}, "labels": {}, "adopted": [], "summary": {}, "operations": [],
              "drift": [], "conflicts": [], "failed": [], "awaiting_migration": [], "kept_completed": [],
              "retired_here": [], "waiting_for_project": [], "cross_project": [], "descriptions": [], "description_refused": [], "description_refused_known": [], "not_rendered": [
                  i["external_id"] for i in document["items"] if plane_content.NOT_RENDERED in i["description"]]}
    result["replaced_saved"], result["replaced_not_saved"], result["replaced_not_saved_known"] = [], [], []
    result["source_commit"] = {"commit": args.commit, "why": "; ".join(SOURCE_NOTE)}
    relinked = dead_links = unknown_commits = 0
    refused_before, refused_now = refused_state(args.refused_state), {}
    boards: dict[str, list[dict]] = {}
    held = contextlib.ExitStack()
    try:
        held.enter_context(plane_lock.writer())
    except plane_lock.Busy as error:
        return errors_out([str(error)], "nothing sent to Plane")
    try:
        session = plane_api.connect(args.url, args.workspace, args.project)
        sessions, result["projects"], result["members"] = setup_projects(session, config, apply=args.apply)
        boards = {ident: plane_api.read_board(here, args.source, ready_state=READY) for ident, here in sessions.items()}
        stay, result["awaiting_migration"], result["kept_completed"] = locations(boards, document)
        documents, crossing = split(document, config, stay)
        result["retired_here"] = drop_retired(documents, boards, retired_items(sessions))
        result["failed"] += [{"op": "retired_here", **r} for r in result["retired_here"]]
        result["failed"] += [{"op": "project", "project": ident, "reason": done["detail"]}
                             for ident, done in result["projects"].items() if done["status"] == "conflict"]
        for project, part in documents.items():
            here = sessions.get(project)
            if here is None:  # a dry run before the project is created, or a project in conflict
                if part["items"]:
                    result["waiting_for_project"].append({"project": project, "items": len(part["items"])})
                continue
            live = {i["external_id"]: i for i in plane_api.work_items(here)
                    if i.get("external_source") == args.source and i.get("external_id")}
            settled = settle_descriptions(part, live, args.ownership, set(args.take_description), args.commit, args.root)
            result["descriptions"] += [{**s, "project": project} for s in settled["report"]]
            result["drift"] += [{**d, "project": project} for d in settled["drift"]]
            relinked += settled["relinked"]
            dead_links += settled["dead_links"]
            unknown_commits += settled["unknown_commits"]
            for gone in settled["replaced"]:  # the text a person wrote, kept as a notice before Git's replaces it
                key, notice, flagged = plane_api.replaced_notice(gone["external_id"], gone["html"])
                saved = {"external_id": gone["external_id"], "project": project, "key": key}
                if flagged:
                    saved["text_not_saved"] = flagged
                if args.apply and gone["id"]:
                    try:
                        plane_api.comment_once(here, gone["id"], notice, plane_api.EVENT_SOURCE, key)
                    except plane_api.PlaneFailure as error:  # this item's text is not saved: its description is kept
                        settled["held"].add(gone["external_id"])
                        # Remembered like a refused description: the same refusal for the same text fails one run.
                        pair, digest = f"notice:{gone['external_id']}", key.rsplit("/", 1)[1]
                        refused_now[pair] = digest
                        known = refused_before.get(pair) == digest
                        result["replaced_not_saved_known" if known else "replaced_not_saved"].append(
                            {**saved, "reason": str(error), "digest": digest,
                             "kept": "the description is not overwritten this run"})
                        continue
                result["replaced_saved"].append(saved)
            done = plane_api.reconcile(here, part, rules, apply=args.apply, hold_description=settled["held"])
            result["states"][project] = done["states"]
            result["labels"][project] = done["labels"]
            refused = description_refused(done)
            digests = {i["external_id"]: str((i.get("metadata") or {}).get("content") or "") for i in part["items"]}
            for entry in refused:  # a refusal already reported for the same content does not fail the run again
                pair = {**entry, "project": project, "digest": digests.get(entry.get("external_id"), "")}
                refused_now[pair["external_id"]] = pair["digest"]
                known = refused_before.get(pair["external_id"]) == pair["digest"]
                result["description_refused_known" if known else "description_refused"].append(pair)
            for key in ("adopted", "operations", "drift", "conflicts", "failed"):
                result[key] += [{**entry, "project": project} if isinstance(entry, dict) else entry for entry in done[key]
                                if not (key == "failed" and entry in refused)]
            for op, n in done["summary"].items():
                result["summary"][op] = result["summary"].get(op, 0) + n
        result["cross_project"], failed = cross_relations(sessions, crossing, args.source, apply=args.apply)
        result["failed"] += failed
    except (plane_api.Unreachable, plane_api.PlaneFailure) as error:
        return errors_out([str(error)], "reconciliation not completed")
    finally:
        held.close()
    if args.apply:  # the refusals of this run (a description no longer refused, or changed, is forgotten)
        write_atomic(args.refused_state, json.dumps(refused_now, indent=1, sort_keys=True) + "\n")
    result["source_commit"].update(relinked=relinked, dead_links=dead_links, unknown_commits=unknown_commits)
    print(f"plane-sync: rendering at {args.commit[:12] if args.commit else 'main'}: {result['source_commit']['why']}",
          file=sys.stderr)
    if relinked:
        print(f"plane-sync: {relinked} description(s) linked a commit that is not on main: rendered at the run's commit",
              file=sys.stderr)
    if dead_links:
        print(f"plane-sync: {dead_links} description(s) keep links to a commit that is not on main (their content is "
              "unchanged); run from a checkout whose HEAD is on origin/main to rewrite them", file=sys.stderr)
    if unknown_commits:
        print(f"plane-sync: {unknown_commits} description(s) link a commit this checkout does not know (fetch?): kept",
              file=sys.stderr)
    board = [entry for ident in sorted(boards) for entry in boards[ident]]
    import datetime
    import urllib.parse

    # when and against what the run compared (read by openproject-migrate.py's precondition, TASK-095)
    compared = {"generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "plane": {"host": urllib.parse.urlsplit(str(args.url)).hostname, "workspace": args.workspace,
                          "project": args.project, "projects": sorted(result["projects"])}}
    report = {"mode": "apply" if args.apply else "dry-run", "ownership": args.ownership, "harness_clean": clean,
              "items": len(document["items"]), "modules": len(document["modules"]), **result,
              "stale_labels": stale_labels(board), **compared}
    text = json.dumps(report, indent=1, ensure_ascii=False) + "\n"
    sys.stdout.write(text)
    if args.report:
        write_atomic(args.report, text)
    manual = [m for m in report["members"] if m["status"] == "manual"]
    print(f"plane-sync: {report['mode']} ({args.ownership}): {len(report['operations'])} operation(s), "
          f"{len(report['drift'])} drift, {len(report['conflicts'])} conflict(s), {len(report['failed'])} failed, {len(report['description_refused'])} description(s) refused ({len(report['description_refused_known'])} known), "
          f"{len(report['replaced_not_saved'])} replaced text(s) not saved ({len(report['replaced_not_saved_known'])} known), "
          f"{len(report['stale_labels'])} stale label(s), {len(report['awaiting_migration'])} awaiting migration, "
          f"{len(manual)} member(s) to add by hand", file=sys.stderr)
    # A refused operation (a retired copy where an item would be created, a project in conflict included), or
    # (apply) a write not made because the item changed meanwhile: the job fails, so the
    # Windmill alert fires; the next run retries from a fresh read.
    return 1 if report["failed"] or report["description_refused"] or report["replaced_not_saved"] or \
        (args.apply and report["conflicts"]) else 0


# The migration (docs/guides/plane.md "Migration"): Plane CE v1.5.1 cannot move a work item to another project
# (`project` is read-only in the public API's IssueSerializer), so an item moves by creation (or reactivation of a
# retired copy), copy, verification, relation mapping and retirement of the old copy; the mapping file records every
# move, append-only.

def load_mapping(path: Path) -> dict:
    """{format, moves: {task: [move, …]}}: every move of a task, oldest first; never rewritten, only completed."""
    if not path.exists():
        return {"format": MAPPING_FORMAT, "moves": {}}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict) or data.get("format") != MAPPING_FORMAT or not isinstance(data.get("moves"), dict) \
            or not all(isinstance(v, list) for v in data["moves"].values()):
        raise MappingError(f"{path}: not a {MAPPING_FORMAT} mapping (moves: task → list of moves)")
    return data


def write_mapping(path: Path, mapping: dict) -> None:
    head = ("# Plane items moved between projects (TASK-056, docs/guides/plane.md \"Migration\"): written by\n"
            "# `plane-sync.py migrate --apply`, committed by the lead. Append-only: every move of a task, oldest first\n"
            "# (from/to references and ids, time, retired, the relations copied and those left on the old copy, the\n"
            "# comments kept on the old copy). The old item is kept under the external source homelab-iac/tasks:moved.\n")
    write_atomic(path, head + yaml.safe_dump({"format": MAPPING_FORMAT, "moves": mapping["moves"]}, sort_keys=True))


def mapping_entry(mapping: dict, tid: str, from_id: str, to_id: str) -> dict | None:
    """The move of `tid` from `from_id` to `to_id` not retired yet (an interrupted run), or None."""
    return next((m for m in mapping["moves"].get(tid, []) if m["from_id"] == from_id and m["to_id"] == to_id
                 and not m.get("retired")), None)


def id_map(mapping: dict) -> dict[str, str]:
    """Every earlier id of a moved task → its live id, the `to_id` of its last retired move. A round trip (HOMEL →
    IAC → HOMEL, the old copy reactivated) maps the IAC copy back to the HOMEL item, never into a cycle."""
    out = {}
    for moves in mapping["moves"].values():
        done = [m for m in moves if m.get("retired")]
        if not done:
            continue
        live = done[-1]["to_id"]
        for move in moves:
            for item in (move["from_id"], move["to_id"]):
                if item != live:
                    out[item] = live
    return out


def now_iso() -> str:
    import datetime

    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def owned_label(label: str) -> bool:
    return label.startswith(LABEL_PREFIXES + RETIRED_LABEL_PREFIXES) or any(label.startswith(f"{g}/") or label == g
                                                                           for g in LABEL_GROUPS)


QUEUE_PATH = "/api/w/{workspace}/jobs/queue/list?script_path_exact={script}"


def migrate_refusal() -> str | None:
    """None when `migrate --apply` may write; else why not. A migration must not overlap a reconciliation that read
    the boards before a retirement. Local runs are serialised by the writer lock (plane_lock, held for the whole
    migration); a Windmill job is not, so Windmill must show the schedule disabled or absent (404: not deployed)
    and no queued or running job of the reconciliation script. Asked once, at the start of the apply: a job started
    by hand during the migration is not seen (the schedule stays disabled until the migration is done). There is no
    override: PLANE_SYNC_LOCAL=1 does not apply, and a Windmill that cannot be asked refuses."""
    if os.environ.get("PLANE_SYNC_RUNNER") == "windmill":
        return "the migration never runs as the scheduled job"
    escape = " (docs/guides/plane.md \"Migration\")"
    token = os.environ.get("WINDMILL_TOKEN")
    if not token:
        return f"cannot ask Windmill whether a reconciliation runs (no WINDMILL_TOKEN, store path /windmill){escape}"
    base = os.environ.get("WINDMILL_URL") or WINDMILL_URL
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    def get(path: str):
        with urllib.request.urlopen(urllib.request.Request(base + path, headers=headers), timeout=20) as response:
            return json.loads(response.read() or b"null")

    try:
        try:
            schedule = get(f"/api/w/{WINDMILL_WORKSPACE}/schedules/get/{SCHEDULE_PATH}")
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            schedule = None  # absent: nothing schedules the reconciliation
        if schedule is not None and (not isinstance(schedule, dict) or schedule.get("enabled") is not False):
            return f"the schedule {SCHEDULE_PATH} is not disabled in Windmill: disable it for the migration{escape}"
        jobs = get(QUEUE_PATH.format(workspace=WINDMILL_WORKSPACE, script=SCHEDULE_SCRIPT))
    except (OSError, ValueError) as error:
        return f"Windmill cannot be asked about the reconciliation ({type(error).__name__}){escape}"
    if not isinstance(jobs, list):
        return f"Windmill's job queue answer is not a list: cannot tell{escape}"
    if jobs:
        return f"{len(jobs)} job(s) of {SCHEDULE_SCRIPT} are queued or running in Windmill: wait for them"
    return None


def ledger_messages(ledger: Path) -> tuple[set[str], set[str]]:
    """(seen, pending) comment ids of the broker's delivery state: seen anywhere in it (delivered at least once),
    pending (delivered, not acknowledged). Empty when there is no ledger."""
    import plane_api

    try:
        state = plane_api.delivery_state(ledger) if ledger.exists() else {}
    except plane_api.PlaneFailure:
        state = {}
    seen: set[str] = set()

    def walk(value):
        if isinstance(value, dict):
            for k, v in value.items():
                seen.add(str(k))
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
        elif value is not None:
            seen.add(str(value))

    walk(state)
    pending = {str(m.get("comment_id")) for w in (state.get("workers") or {}).values() if isinstance(w, dict)
               for m in w.get("pending") or [] if isinstance(m, dict)}
    return seen, pending


def hold_reason(there, tid: str, before: dict, seen: set[str], pending: set[str], allow_undelivered: set[str]) -> str | None:
    """Why an item may not move now (None: it may). An item a worker holds (an agent: label) moves only after the
    lead released it; a lead message on it that the broker has not delivered, or that is not acknowledged, would be
    stranded on the old copy."""
    import plane_api

    agents = [lb for lb in before["labels"] if lb.startswith("agent:")]
    if agents:
        return f"assigned ({', '.join(agents)}): release it first (agent-worker.sh stop … --task {tid})"
    if tid in allow_undelivered:
        return None
    stranded = []
    for row in plane_api.comments(there, before["id"]):
        key = row.get("external_id") or ""
        if row.get("external_source") == plane_api.EVENT_SOURCE and plane_api.MESSAGE_KEY.match(key):
            if row["id"] not in seen or row["id"] in pending:
                stranded.append(row["id"])
    if stranded:
        return (f"{len(stranded)} lead message(s) not delivered or not acknowledged ({', '.join(stranded)}): run the "
                f"broker first, or --allow-undelivered {tid} and send them again on the new item")
    return None


def main_migrate(argv: list[str]) -> int:
    import plane_api

    ap = arguments("plane-sync.py migrate", "Plan or apply the move of items into their routed projects.")
    ap.add_argument("--mapping", type=Path, default=MAPPING, help="the mapping file (committed)")
    ap.add_argument("--ledger", type=Path, default=Path(os.environ.get("PLANE_SYNC_DIR") or ROOT / ".local/plane-sync") / "broker",
                    help="the broker's ledger (delivery state), to find undelivered lead messages")
    ap.add_argument("--allow-undelivered", action="append", default=[], metavar="TASK",
                    help="move this task although a lead message on it is not delivered (send it again afterwards)")
    ap.add_argument("--allow-relation-loss", action="append", default=[], metavar="TASK",
                    help="retire this task's old copy although some of its relations could not be copied (listed)")
    args = ap.parse_args(argv)
    off = disabled("migrate", args.apply)
    if off is not None:
        return off
    if args.apply:
        refusal = migrate_refusal()
        if refusal:
            return errors_out([refusal], "nothing sent to Plane")
    ready = prepare(args, "migrate")
    if isinstance(ready, int):
        return ready
    rules, clean, document, config = ready
    try:
        mapping = load_mapping(args.mapping)
    except MappingError as error:
        return errors_out([str(error)], "nothing sent to Plane")
    report = {"mode": "apply" if args.apply else "dry-run", "ownership": args.ownership, "projects": {}, "members": [],
              "moves": [], "held": [], "kept_completed": [], "retirements": [], "retired_here": [], "cross_project": [],
              "failed": [], "conflicts": []}
    held = contextlib.ExitStack()
    try:
        held.enter_context(plane_lock.writer())
    except plane_lock.Busy as error:
        return errors_out([str(error)], "nothing sent to Plane")
    try:
        session = plane_api.connect(args.url, args.workspace, args.project)
        sessions, report["projects"], report["members"] = setup_projects(session, config, apply=args.apply)
        boards = {ident: plane_api.read_board(here, args.source, ready_state=READY) for ident, here in sessions.items()}
        retired = retired_items(sessions)
        stay, awaiting, report["kept_completed"] = locations(boards, document)
        report["retirements"] = pending_retirements(sessions, mapping, awaiting, args)
        seen, pending = ledger_messages(args.ledger)
        old, moving = {}, []
        for a in awaiting:
            tid = a["external_id"]
            before = next(e for e in boards[a["from"]] if e["external_id"] == tid)
            old[tid] = before
            if a["to"] not in sessions:
                report["held"].append({"task": tid, "from": before["ref"], "reason": f"project {a['to']} does not exist yet"})
                continue
            reason = hold_reason(sessions[a["from"]], tid, before, seen, pending, set(args.allow_undelivered))
            if reason:
                report["held"].append({"task": tid, "from": before["ref"], "reason": reason})
                continue
            back = retired.get(a["to"], {}).get(tid)
            moving.append(a)
            report["moves"].append({"task": tid, "from": before["ref"], "to_project": a["to"], "state": before["state"],
                                    "priority": before["priority"], "reenter": back["ref"] if back else None,
                                    "status": "would move" if not args.apply else "pending",
                                    "copy": sorted(lb for lb in before["labels"] if not owned_label(lb))})
        if args.apply and moving:
            migrate_apply(args, rules, document, config, sessions, stay, moving, old, retired, mapping, report)
    except (plane_api.Unreachable, plane_api.PlaneFailure) as error:
        return errors_out([str(error)], "migration not completed (run it again: it resumes)")
    finally:
        held.close()
    text = json.dumps(report, indent=1, ensure_ascii=False) + "\n"
    sys.stdout.write(text)
    if args.report:
        write_atomic(args.report, text)
    moved = sum(1 for m in report["moves"] if m["status"] == "moved")
    print(f"plane-sync: migrate {report['mode']}: {len(report['moves'])} item(s) to move, {moved} moved, "
          f"{len(report['held'])} held, {len(report['kept_completed'])} finished kept in place, "
          f"{len(report['failed'])} failed; mapping {args.mapping}", file=sys.stderr)
    return 1 if report["failed"] or report["conflicts"] else 0


def pending_retirements(sessions: dict, mapping: dict, awaiting: list[dict], args) -> list[dict]:
    """Moves recorded with retired: false (the retirement's answer was lost): the old copy is read again. Retired in
    Plane (its source is homelab-iac/tasks:moved) → recorded (apply); still live under the sync's source → the move
    resumes (it is in `awaiting`); otherwise reported for the lead."""
    import plane_api

    out, moving = [], {a["external_id"] for a in awaiting}
    for tid, moves in sorted(mapping["moves"].items()):
        for move in moves:
            if move.get("retired"):
                continue
            project = move["from"].rsplit("-", 1)[0]
            here = sessions.get(project)
            entry = {"task": tid, "from": move["from"], "to": move["to"]}
            if here is None:
                out.append({**entry, "status": f"project {project} not readable"})
                continue
            try:
                source = plane_api.item_detail(here, move["from_id"]).get("external_source")
            except plane_api.PlaneFailure as error:
                out.append({**entry, "status": f"old copy not readable ({error}): deleted in Plane? check by hand"})
                continue
            if source == RETIRED_SOURCE:
                if args.apply:
                    move["retired"] = True
                    write_mapping(args.mapping, mapping)
                out.append({**entry, "status": "retired (recorded now)" if args.apply else "retired (would record)"})
            elif tid in moving:
                out.append({**entry, "status": "resumes"})
            else:
                out.append({**entry, "status": f"old copy has source {source!r}: check by hand"})
    return out


def verify_copy(check: dict | None, detail: dict | None, want: dict) -> list[str]:
    """What is wrong with a migrated item as read back from Plane (empty: verified): title, state, priority, labels,
    assignees, modules and the description's link to the task file."""
    if check is None or detail is None:
        return ["not on the board"]
    problems = []
    for field in ("title", "state", "priority"):
        if check[field] != want[field]:
            problems.append(f"{field} {check[field]!r}, not {want[field]!r}")
    if not set(want["labels"]) <= set(check["labels"]):
        problems.append(f"labels miss {sorted(set(want['labels']) - set(check['labels']))}")
    if want.get("exact") and sorted(check["labels"]) != sorted(want["labels"]):
        problems.append(f"labels {sorted(check['labels'])}, not exactly {sorted(want['labels'])} (re-entry)")
    if (want["assignees"] or want.get("exact")) and sorted(check["assignees"]) != sorted(want["assignees"]):
        problems.append(f"assignees {check['assignees']}, not {want['assignees']}")
    if not set(want["modules"]) <= set(check["modules"]):
        problems.append(f"modules miss {sorted(set(want['modules']) - set(check['modules']))}")
    if want["path"] and want["path"] not in detail["description"]:
        problems.append(f"description does not link {want['path']}")
    return problems


def pointing_to_old(there, old_id: str, new_id: str, dead: set[str], refs: dict[str, str]) -> list[dict]:
    """The live items whose relations still name the old copy (Plane v1.5.1's public API cannot remove a relation):
    every item the old copy relates to, seen from the old copy (`kind`), except retired copies and the new copy.
    The lead removes these relations in the UI (the new copy has its own)."""
    import plane_api

    return [{"kind": kind, "item": refs.get(t, t)} for kind, targets in sorted(plane_api.relations(there, old_id).items())
            for t in targets if t not in dead and t not in (old_id, new_id)]


def copy_relations(there, here, old_id: str, new_id: str, ids: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """Every relation of the old copy, both directions as Plane lists them (blocked_by, blocking, relates_to,
    duplicate, start/finish), recreated on the new copy, each related item mapped to its new copy when it moved:
    (copied, not copied). The old copy keeps its relations (the public API has no relation delete)."""
    import plane_api

    copied, missed = [], []
    for kind, targets in sorted(plane_api.relations(there, old_id).items()):
        mapped = sorted({ids.get(t, t) for t in targets} - {old_id, new_id})
        if not mapped:
            continue
        try:
            plane_api.missing_relations(here, new_id, kind, mapped, apply=True)
            copied += [{"kind": kind, "item": t} for t in mapped]
        except plane_api.PlaneFailure as error:
            missed += [{"kind": kind, "item": t, "reason": str(error)} for t in mapped]
    return copied, missed


def migrate_apply(args, rules, document, config, sessions, stay, moving, old, retired, mapping, report) -> None:
    import plane_api

    moves = {m["task"]: m for m in report["moves"]}
    ids = {a["external_id"] for a in moving}
    # 1. re-entry: a retired copy in the target project (the task was there before) is reactivated, never a third
    # item; its labels and assignees are set to exactly the leaving copy's (copy_fields), never its old ones
    reentered = set()
    for a in moving:
        back = retired.get(a["to"], {}).get(a["external_id"])
        if back is not None:
            plane_api.update_item(sessions[a["to"]], back["id"], external_source=args.source)
            retired[a["to"]].pop(a["external_id"])
            reentered.add(a["external_id"])
    # 2. create (or find) each item in its routed project: Git's fields, guard provenance. Items not moving now
    # (held) stay where they are; no project gets an item it holds a retired copy of.
    documents, crossing = split(document, config, {k: v for k, v in stay.items() if k not in ids})
    fresh_boards = {p: plane_api.read_board(sessions[p], args.source, ready_state=READY) for p in sessions}
    report["retired_here"] = drop_retired(documents, fresh_boards, retired)
    targets = sorted({a["to"] for a in moving})
    for project in targets:
        done = plane_api.reconcile(sessions[project], documents[project], rules, apply=True)
        report["failed"] += [{**f, "project": project} for f in done["failed"]]
        report["conflicts"] += [{**c, "project": project} for c in done["conflicts"]]
    report["cross_project"], failed = cross_relations(sessions, crossing, args.source, apply=True)
    report["failed"] += failed
    fresh = {p: {e["external_id"]: e for e in plane_api.read_board(sessions[p], args.source, ready_state=READY)} for p in targets}
    desired = {item["external_id"]: item for item in document["items"]}
    ids_map = id_map(mapping)
    ids_map.update({old[a["external_id"]]["id"]: fresh[a["to"]][a["external_id"]]["id"] for a in moving
                    if a["external_id"] in fresh[a["to"]]})
    # retired copies and the old copies retired by this run: a relation to one of them is not a live one
    dead = set(ids_map) | {r["id"] for here in retired.values() for r in here.values()}
    refs = {e["id"]: e["ref"] for board in fresh_boards.values() for e in board}
    refs.update({e["id"]: e["ref"] for board in fresh.values() for e in board.values()})
    trusted = plane_projects.trusted_ids(config)
    verified = []
    # 3. copy what is Plane's and verify, item by item; a failure leaves that item's old copy untouched
    for a in moving:
        tid, before = a["external_id"], old[a["external_id"]]
        move, here = moves[tid], sessions[a["to"]]
        new = fresh[a["to"]].get(tid)
        try:
            if new is None:
                raise plane_api.PlaneFailure("not created in the target project")
            want = copy_fields(args, here, before, new, move, desired[tid], exact=tid in reentered)
            check = next((e for e in plane_api.read_board(here, args.source, ready_state=READY) if e["external_id"] == tid), None)
            detail = plane_api.item_detail(here, check["id"]) if check else None
            problems = verify_copy(check, detail, want)
            if problems:
                raise plane_api.PlaneFailure("verification: " + "; ".join(problems))
        except plane_api.PlaneFailure as error:
            move["status"] = f"failed: {error}"
            report["failed"].append({"op": "migrate", "external_id": tid, "reason": move["status"]})
            continue
        entry = mapping_entry(mapping, tid, before["id"], check["id"])
        if entry is None:
            entry = {"from": before["ref"], "from_id": before["id"], "to": check["ref"], "to_id": check["id"],
                     "at": now_iso(), "retired": False}
            mapping["moves"].setdefault(tid, []).append(entry)
            write_mapping(args.mapping, mapping)
        verified.append((a, before, check, entry))
    # 4. relations (every moved item has its new id now), the block's answer, the history notice, links both ways,
    # then retirement. Every comment the migration writes is a lead event notice (EVENT_SOURCE, a key that is never
    # a `message`): plane_broker.is_instruction never reads one as an instruction.
    allowed_loss = set(getattr(args, "allow_relation_loss", []) or [])
    for a, before, check, entry in verified:
        tid, move, here, there = a["external_id"], moves[a["external_id"]], sessions[a["to"]], sessions[a["from"]]
        try:
            copied, missed = copy_relations(there, here, before["id"], check["id"], ids_map)
            pointing = pointing_to_old(there, before["id"], check["id"], dead, refs)
            entry.update(relations_copied=copied, relations_left_on_old=missed, relations_pointing_to_old=pointing)
            move["relations_pointing_to_old"] = pointing
            if missed and tid not in allowed_loss:
                write_mapping(args.mapping, mapping)  # recorded, retired: false; the old copy stays live
                raise plane_api.PlaneFailure(f"{len(missed)} relation(s) not copied ({'; '.join(m['reason'] for m in missed)}): "
                                             f"the old copy is kept; rerun, or --allow-relation-loss {tid}")
            if before["state"] == BLOCKED and check["state"] == BLOCKED:
                evidence = plane_api.block_evidence(there, before["id"], tid, BLOCKED, trusted)
                if evidence["answered_at"]:
                    plane_api.comment_once(here, check["id"], f"<p>The block of {tid} was answered on {before['ref']} at "
                                           f"{evidence['answered_at']} (before the move); the answer stays there.</p>",
                                           plane_api.EVENT_SOURCE, plane_api.CARRIED_ANSWER.format(task=tid))
            rows = plane_api.comments(there, before["id"])
            kept = sum(1 for r in rows if not (r.get("external_source") == plane_api.EVENT_SOURCE
                                               and plane_api.NOTICE_KEY.match(str(r.get("external_id") or ""))))
            entry["comments_kept_on_old"] = kept
            old_url, new_url = plane_api.item_url(there, before["ref"]), plane_api.item_url(here, check["ref"])
            notice = plane_api.history_notice(tid, before["ref"], old_url, rows)
            if notice:
                plane_api.comment_once(here, check["id"], notice[1], plane_api.EVENT_SOURCE, notice[0])
                entry["history_notice"] = notice[0]
            plane_api.comment_once(there, before["id"], f"<p>Moved to {check['ref']}: <a href=\"{new_url}\">{new_url}</a>. "
                                   f"{tid} lives in project {a['to']} now; this item is kept, retired, with its comments "
                                   "and history; it is never deleted or archived.</p>", plane_api.EVENT_SOURCE,
                                   plane_api.MOVED_TO.format(task=tid, to=check["ref"]))
            plane_api.comment_once(here, check["id"], f"<p>Moved from {before['ref']}: <a href=\"{old_url}\">{old_url}</a>. "
                                   f"Its {kept} comment(s), with their authors and dates, and its activity history stay "
                                   "there (quoted in the history notice).</p>", plane_api.EVENT_SOURCE,
                                   plane_api.MOVED_FROM.format(task=tid, frm=before["ref"]))
            write_mapping(args.mapping, mapping)
            # retired: out of the sync (its source), open work Cancelled (finished items are never moved)
            plane_api.update_item(there, before["id"], state=CANCELLED if before["state"] != CANCELLED else None,
                                  external_source=RETIRED_SOURCE)
        except plane_api.PlaneFailure as error:
            move["status"] = f"failed: {error}"
            report["failed"].append({"op": "migrate", "external_id": tid, "reason": move["status"]})
            continue
        entry["retired"] = True
        write_mapping(args.mapping, mapping)
        move.update(status="moved", to=check["ref"], relations=len(copied), relations_left_on_old=missed)


def copy_fields(args, here, before: dict, new: dict, move: dict, desired: dict, *, exact: bool = False) -> dict:
    """Copy what is Plane's onto the new copy: labels outside the sync's namespaces (worker:ready, people's), the
    assignees, and under plane ownership a person's planning state and priority (Git's are already written).
    `exact` (a reactivated retired copy): labels are the sync's own plus exactly the leaving copy's others, and the
    assignees exactly the leaving copy's (the retired copy's old ones never come back). Returns what the
    verification expects."""
    import plane_api

    state = before["state"] if args.ownership == "plane" and before["state"] != DONE else new["state"]
    priority = before["priority"] if args.ownership == "plane" else new["priority"]
    if exact:
        labels = sorted({lb for lb in new["labels"] if owned_label(lb)} | set(move["copy"]))
        plane_api.update_item(here, new["id"], state=state if state != new["state"] else None,
                              priority=priority if priority != new["priority"] else None,
                              labels=labels if sorted(new["labels"]) != labels else None,
                              assignees=list(before["assignees"]))
    else:
        labels = sorted(set(new["labels"]) | set(move["copy"]))
        plane_api.update_item(here, new["id"], state=state if state != new["state"] else None,
                              priority=priority if priority != new["priority"] else None,
                              add_labels=sorted(set(move["copy"]) - set(new["labels"])),
                              assignees=before["assignees"] or None)
    found = re.search(r"^(tasks/\S+\.md) @ ", str((desired.get("metadata") or {}).get("source") or "")) or \
        re.search(r"Task file: \[([^\]]+)\]", desired.get("description") or "")
    return {"title": desired["title"], "state": state, "priority": priority, "labels": labels,
            "assignees": sorted(before["assignees"]), "modules": desired["modules"],
            "path": found.group(1) if found else "", "exact": exact}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["reconcile"]:
        return main_reconcile(argv[1:])
    if argv[:1] == ["migrate"]:
        return main_migrate(argv[1:])
    return main_items(argv)


if __name__ == "__main__":
    sys.exit(main())
