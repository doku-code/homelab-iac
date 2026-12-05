#!/usr/bin/env python3
"""The scheduling views (services/plane/views.yaml, TASK-056, docs/guides/plane.md "Views"): load and validate them,
evaluate one over board entries (the supported path: plane-task.py queue, the cycle report), print the manual
checklist, and translate a filter into Plane's rich filters for the optional saved views (scripts/plane_web.py).

Pure: never contacts Plane. Board entries are plane_api.read_board's dicts with `project`; `git` maps a task id to
{"open_dependencies": [...]} (plane-board.py's git_view).

Usage: plane_views.py checklist [--file F]     the exact filter of every view, for creating them by hand
       plane_views.py check [--file F]         validate the file (exit 1 on an error)
"""
from __future__ import annotations

import argparse
import datetime
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "services/plane/views.yaml"
FORMAT = "homelab-iac-plane-views/1"
STATES = ("Backlog", "Ready", "Blocked / Waiting for Approval", "Implementation", "Review", "Waiting for CI",
          "Integration / Operational Verification", "Done", "Cancelled")
GROUPS = ("backlog", "unstarted", "started", "completed", "cancelled")
PRIORITIES = ("urgent", "high", "medium", "low", "none")
PRIORITY_RANK = {p: n for n, p in enumerate(PRIORITIES)}
LIST_KEYS = {"states": STATES, "state_groups": GROUPS, "priorities": PRIORITIES, "labels_any": None,
             "label_prefixes_any": None, "no_label_prefixes": None}
FILTER_KEYS = (*LIST_KEYS, "dependencies_done", "updated_within_days", "any")
QUEUE_ONLY = ("dependencies_done", "updated_within_days")  # a saved view cannot express these
SCOPES = ("workspace", "project")
ORDERS = ("priority", "updated")
VIEW_KEYS = ("key", "name", "description", "scope", "order", "filter")


class ViewError(ValueError):
    pass


def filter_problems(where: str, spec) -> list[str]:
    if not isinstance(spec, dict) or not spec:
        return [f"{where}: a filter is a non-empty mapping"]
    out = [f"{where}: unknown filter key {k!r}" for k in spec if k not in FILTER_KEYS]
    for key, allowed in LIST_KEYS.items():
        if key not in spec:
            continue
        values = spec[key]
        if not isinstance(values, list) or not values or not all(isinstance(v, str) and v for v in values):
            out.append(f"{where}.{key}: a non-empty list of names")
        elif allowed is not None:
            out += [f"{where}.{key}: {v!r} not in {list(allowed)}" for v in values if v not in allowed]
    if "dependencies_done" in spec and spec["dependencies_done"] is not True:
        out.append(f"{where}.dependencies_done: only true")
    if "updated_within_days" in spec and not (isinstance(spec["updated_within_days"], int)
                                              and not isinstance(spec["updated_within_days"], bool)
                                              and spec["updated_within_days"] > 0):
        out.append(f"{where}.updated_within_days: a positive number of days")
    if "any" in spec:
        if not isinstance(spec["any"], list) or not spec["any"]:
            out.append(f"{where}.any: a non-empty list of filters")
        else:
            for n, sub in enumerate(spec["any"]):
                out += filter_problems(f"{where}.any[{n}]", sub)
                if isinstance(sub, dict) and "any" in sub:
                    out.append(f"{where}.any[{n}]: one level of any")
    return out


def problems(data) -> list[str]:
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("views"), list):
        return [f"expected format {FORMAT} with a list of views"]
    out, seen = [], set()
    for n, view in enumerate(data["views"]):
        where = f"views[{n}]"
        if not isinstance(view, dict) or set(view) != set(VIEW_KEYS):
            out.append(f"{where}: needs exactly {', '.join(VIEW_KEYS)}")
            continue
        key = view["key"]
        if not isinstance(key, str) or not key.replace("-", "").isalnum() or key != key.lower():
            out.append(f"{where}: key {key!r} is lower-case letters, digits and dashes")
        elif key in seen:
            out.append(f"{where}: key {key} twice")
        seen.add(key)
        for field in ("name", "description"):
            if not isinstance(view[field], str) or not view[field].strip():
                out.append(f"{where}.{field}: text")
        if not isinstance(view["scope"], list) or not view["scope"] or not set(view["scope"]) <= set(SCOPES):
            out.append(f"{where}.scope: a list of {list(SCOPES)}")
        if view["order"] not in ORDERS:
            out.append(f"{where}.order: one of {list(ORDERS)}")
        out += filter_problems(f"{where}.filter", view["filter"])
    return out


def load(path: Path | None = None) -> list[dict]:
    path = Path(path or PATH)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise ViewError(f"{path}: cannot be read ({type(error).__name__})") from error
    found = problems(data)
    if found:
        raise ViewError(f"{path}: " + "; ".join(found))
    return data["views"]


def by_key(views: list[dict], key: str) -> dict:
    for view in views:
        if view["key"] == key:
            return view
    raise ViewError(f"no view {key!r} (known: {', '.join(v['key'] for v in views)})")


def _when(text: str) -> datetime.datetime | None:
    try:
        when = datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=datetime.timezone.utc)


def matches(spec: dict, entry: dict, git: dict[str, dict], now: datetime.datetime) -> bool:
    labels = entry.get("labels") or []
    if "states" in spec and entry.get("state") not in spec["states"]:
        return False
    if "state_groups" in spec and entry.get("state_group") not in spec["state_groups"]:
        return False
    if "priorities" in spec and (entry.get("priority") or "none") not in spec["priorities"]:
        return False
    if "labels_any" in spec and not set(spec["labels_any"]) & set(labels):
        return False
    if "label_prefixes_any" in spec and not any(lb.startswith(tuple(spec["label_prefixes_any"])) for lb in labels):
        return False
    if "no_label_prefixes" in spec and any(lb.startswith(tuple(spec["no_label_prefixes"])) for lb in labels):
        return False
    if spec.get("dependencies_done") and (git.get(entry["external_id"]) or {}).get("open_dependencies"):
        return False
    if "updated_within_days" in spec:
        when = _when(entry.get("updated_at") or "")
        # An update time Plane did not give in ISO form is not judged (kept): the filter narrows, never hides.
        if when is not None and now - when > datetime.timedelta(days=spec["updated_within_days"]):
            return False
    if "any" in spec and not any(matches(sub, entry, git, now) for sub in spec["any"]):
        return False
    return True


def evaluate(view: dict, board: list[dict], git: dict[str, dict], now: datetime.datetime | None = None,
             project: str | None = None) -> list[dict]:
    """The board entries the view shows (one project's, or every project's), in the view's order."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    found = [e for e in board if (project is None or e.get("project") == project) and matches(view["filter"], e, git, now)]
    if view["order"] == "priority":
        return sorted(found, key=lambda e: (PRIORITY_RANK.get(e.get("priority") or "none", 9),
                                            e["ready_rank"] if e.get("ready_rank") is not None else 10**6, e["external_id"]))
    return sorted(found, key=lambda e: (str(e.get("updated_at") or ""), e["external_id"]), reverse=True)


def describe(spec: dict) -> list[str]:
    """The filter as checklist lines (Plane's filter menu words)."""
    names = {"states": "State is any of", "state_groups": "State group is any of", "priorities": "Priority is any of",
             "labels_any": "Labels include any of"}
    lines = [f"{names[k]}: {', '.join(spec[k])}" for k in names if k in spec]
    if "label_prefixes_any" in spec:
        lines.append(f"Labels include any label starting with: {', '.join(spec['label_prefixes_any'])} "
                     "(select every such label that exists; add new ones when they appear)")
    if "no_label_prefixes" in spec:
        lines.append(f"Labels do NOT include any label starting with: {', '.join(spec['no_label_prefixes'])}")
    if spec.get("dependencies_done"):
        lines.append("(not expressible in Plane: every dependency completed; use make plane-queue for the exact list)")
    if "updated_within_days" in spec:
        lines.append(f"(not expressible as a relative date: updated in the last {spec['updated_within_days']} days; "
                     "sort by Last updated instead)")
    if "any" in spec:
        lines.append("ANY of: " + "  OR  ".join("(" + "; ".join(describe(sub)) + ")" for sub in spec["any"]))
    return lines


def checklist(views: list[dict]) -> str:
    out = ["Plane saved views, to create by hand (Views → New view; workspace views: Workspace views → New).",
           "Each view: the name, the description, the filters below (AND unless ANY), the order. services/plane/views.yaml",
           "is authoritative; make plane-queue VIEW=<key> gives the exact list without a saved view.", ""]
    for view in views:
        out.append(f"[{view['key']}] {view['name']}  (scope: {', '.join(view['scope'])}; order: "
                   f"{'Priority' if view['order'] == 'priority' else 'Last updated, newest first'})")
        out.append(f"  description: {view['description']}")
        out += [f"  - {line}" for line in describe(view["filter"])]
        out.append("")
    return "\n".join(out)


def rich_filters(spec: dict, ids: dict) -> dict:
    """Plane v1.5.1 rich filters (ComplexFilterBackend: and/or/not over IssueFilterSet fields) for a filter.
    `ids`: {"states": name → [ids], "groups": None, "labels": name → [ids]} over the projects the view covers.
    The queue-only keys are left out. Raises ViewError for a state with no id (the setup step must run first); a
    label that does not exist yet matches nothing."""
    def ids_of(kind: str, names: list[str]) -> list[str]:
        out = []
        for name in names:
            if not ids[kind].get(name):
                raise ViewError(f"no {kind[:-1]} {name!r} in the projects of the view (run the reconciliation first)")
            out += ids[kind][name]
        return sorted(set(out))

    def prefixed(prefixes: list[str]) -> list[str]:
        return sorted({i for name, found in ids["labels"].items() if name.startswith(tuple(prefixes)) for i in found})

    parts: list[dict] = []
    if "states" in spec:
        parts.append({"state_id__in": ids_of("states", spec["states"])})
    if "state_groups" in spec:
        parts.append({"state_group__in": list(spec["state_groups"])})
    if "priorities" in spec:
        parts.append({"priority__in": list(spec["priorities"])})
    if "labels_any" in spec:
        # A label no item carries yet does not exist in the project: matching nothing is its exact meaning.
        found = sorted({i for name in spec["labels_any"] for i in ids["labels"].get(name, [])})
        parts.append({"label_id__in": found} if found else {"state_group__in": ["none"]})
    if "label_prefixes_any" in spec:
        found = prefixed(spec["label_prefixes_any"])
        # No such label yet: nothing can match; an impossible state keeps the view empty rather than unfiltered.
        parts.append({"label_id__in": found} if found else {"state_group__in": ["none"]})
    if "no_label_prefixes" in spec:
        found = prefixed(spec["no_label_prefixes"])
        if found:
            parts.append({"not": {"label_id__in": found}})
    if "any" in spec:
        parts.append({"or": [rich_filters(sub, ids) for sub in spec["any"]]})
    return {"and": parts} if len(parts) != 1 else parts[0]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("checklist", "check"))
    ap.add_argument("--file", type=Path, default=PATH)
    args = ap.parse_args(argv)
    try:
        views = load(args.file)
    except ViewError as error:
        print(f"plane-views: {error}", file=sys.stderr)
        return 1
    if args.command == "checklist":
        print(checklist(views))
    else:
        print(f"plane-views: {len(views)} views valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
