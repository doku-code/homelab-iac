#!/usr/bin/env python3
"""A durable export of the Plane work items (TASK-087, docs/guides/plane.md "Export and backup").

Read-only: every **active** work item of the projects that are ours (plane_api.owned_projects: the program project
and the repository projects the automation account created or adopted), whatever its source (Git's tasks, a
person's item, a retired copy of a moved task): its fields, its description (as text, and the HTML Plane holds), its
comments (author id and display name, date, external key) and its relations (as references). Written as
`plane-export-<UTC time>.json` (complete) and `.md` (for a person, without Plane) under `--out`
(default `.local/plane-export/`, git-ignored: comments are people's text and are not published from here).

Not exported (EXCLUDED, printed at the top of both files): archived work items (Plane archives closed items
automatically after the project's auto-archive period), intake (triage) and draft items, and archived projects.
doku-plane 0.3.0's client lists only active items (`list_work_items`) and active projects; it has no listing of
archived or intake work items, and this script calls no endpoint the SDK does not document. Plane's database
backup (TASK-070) holds them.

This is a readable record, not a backup: Plane's database and uploads belong to the backup initiative (TASK-070).
Nothing here is needed to recover the infrastructure; the task files in Git stay the record of what Git owns.

  make plane-export            # /plane's key from Phase; nothing written to Plane
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import plane_api  # noqa: E402
import plane_projects  # noqa: E402

FORMAT = "homelab-iac-plane-export/2"
EXCLUDED = ("Not included: archived work items (Plane archives closed items automatically), intake (triage) and draft "
            "items, and archived projects: doku-plane 0.3.0 lists only active items and projects. Plane's database "
            "backup (TASK-070) holds them.")


def _names(rows) -> dict[str, str]:
    return {str(r.get("id")): str(r.get("name") or "") for r in rows or [] if isinstance(r, dict)}


def export_project(session: plane_api.Session, people: dict[str, str]) -> list[dict]:
    """Every work item of one project, with its comments and relations (ids, mapped to references later)."""
    states = _names(plane_api._call(session.api.list_states, session.project_id))
    labels = _names(plane_api._call(session.api.list_labels, session.project_id))
    out = []
    for record in plane_api._call(session.api.list_work_items, session.project_id) or []:
        item = plane_api._item(record, session.project)
        state = record.get("state_detail") or record.get("state")
        comments = [{"author_id": c["author_id"], "author": people.get(c["author_id"], ""), "at": c["created_at"],
                     "key": c["external_id"], "source": c["external_source"], "text": plane_api._plain_text(c["html"])}
                    for c in plane_api.comments(session, item["id"])]
        out.append({
            "ref": item["ref"], "id": item["id"], "project": session.project, "title": item["title"],
            "state": state.get("name") if isinstance(state, dict) else states.get(str(state), str(state or "")),
            "priority": item["priority"], "labels": sorted(labels.get(str(x), str(x)) for x in record.get("labels") or ()),
            "assignees": [{"id": str(a), "name": people.get(str(a), "")} for a in sorted(str(x) for x in record.get("assignees") or ())],
            "external_source": item["external_source"], "external_id": item["external_id"],
            "created_at": item["created_at"], "updated_at": str(record.get("updated_at") or ""),
            "description_text": plane_api._plain_text(item["description_html"]) or item["description"],
            "description_html": item["description_html"], "comments": comments,
            "relations": plane_api.relations(session, item["id"]),
        })
    return out


def collect(session: plane_api.Session, config: dict) -> dict:
    people = plane_api.members(session)
    projects = plane_api.owned_projects(session, config)
    items = []
    for ident in sorted(projects, key=lambda p: (p != config["program"], p)):
        items += export_project(plane_api.project(session, ident), people)
    refs = {i["id"]: i["ref"] for i in items}
    for item in items:
        item["relations"] = {kind: [refs.get(other, other) for other in others] for kind, others in sorted(item["relations"].items())}
    counts = {p: sum(1 for i in items if i["project"] == p) for p in sorted(projects)}
    return {"format": FORMAT, "excluded": EXCLUDED, "projects": {p: str(projects[p].get("name") or "") for p in sorted(projects)},
            "counts": counts, "items": items}


def markdown(data: dict, stamp: str) -> str:
    lines = [f"# Plane export {stamp}", "",
             f"Format {data['format']}; {len(data['items'])} work item(s) in {', '.join(data['projects']) or 'no project'}. "
             "Comments are people's and workers' text, quoted as data.", "", f"**{data['excluded']}**", ""]
    for item in data["items"]:
        lines += [f"## {item['ref']} {item['title']}", ""]
        fields = [("State", item["state"]), ("Priority", item["priority"]), ("Labels", ", ".join(item["labels"])),
                  ("Assignees", ", ".join(f"{a['name'] or '?'} ({a['id']})" for a in item["assignees"])),
                  ("Source", f"{item['external_source'] or '-'} {item['external_id'] or ''}".strip()),
                  ("Created", item["created_at"]), ("Updated", item["updated_at"])]
        fields += [(f"Relation {kind}", ", ".join(refs)) for kind, refs in item["relations"].items()]
        lines += [f"- **{k}**: {v}" for k, v in fields if v] + [""]
        if item["description_text"]:
            lines += ["### Description", "", *("    " + x if x else "" for x in item["description_text"].split("\n")), ""]
        if item["comments"]:
            lines += ["### Comments", ""]
            for c in item["comments"]:
                lines.append(f"- {c['at']} {c['author'] or '?'} ({c['author_id']})" + (f" [{c['key']}]" if c["key"] else "") + ":")
                lines += ["", *("    " + x if x else "" for x in (c["text"] or "").split("\n")), ""]
    lines += ["## Items per project", "", *(f"- {p}: {n}" for p, n in data["counts"].items()), ""]
    return "\n".join(lines).rstrip() + "\n"


def write(out: Path, data: dict, now: datetime.datetime) -> tuple[Path, Path]:
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    out.mkdir(parents=True, exist_ok=True)
    os.chmod(out, 0o700)
    paths = (out / f"plane-export-{stamp}.json", out / f"plane-export-{stamp}.md")
    texts = (json.dumps({"excluded": data["excluded"], **data, "exported_at": now.isoformat()}, indent=1, ensure_ascii=False) + "\n", markdown(data, stamp))
    for path, text in zip(paths, texts):
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(text, encoding="utf-8")
        os.chmod(temporary, 0o600)
        temporary.replace(path)
    return paths


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="plane-export.py", description="Write every Plane work item to a dated file.")
    ap.add_argument("--url", default="https://plane.doku-lab.net")
    ap.add_argument("--workspace", default="homelab-iac")
    ap.add_argument("--project", default="HOMEL")
    ap.add_argument("--out", type=Path, default=ROOT / ".local/plane-export")
    args = ap.parse_args(argv)
    try:
        session = plane_api.connect(args.url, args.workspace, args.project)
        data = collect(session, plane_projects.load())
    except (plane_api.Unreachable, plane_api.PlaneFailure) as error:
        print(f"plane-export: {error}; nothing written", file=sys.stderr)
        return 1
    paths = write(args.out, data, datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0))
    print(f"plane-export: {len(data['items'])} work item(s) → {paths[1]} (and {paths[0].name})", file=sys.stderr)
    print(f"plane-export: {EXCLUDED}", file=sys.stderr)
    for project, count in data["counts"].items():  # to compare with the board
        print(f"plane-export: {project}: {count} item(s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
