#!/usr/bin/env python3
"""A durable export of the OpenProject work packages (TASK-097; it replaces `make plane-export` from the cutover).

    openproject-export.py [--as lead|reader] [--prefix scratch-] [--out DIR]     # make openproject-export

Read-only, as the lead's service account (OPENPROJECT_LEAD_TOKEN, the default) or the reader's
(OPENPROJECT_READER_TOKEN); an administrator is refused, and so is an account whose login is not `structure.yaml`
`users.<role>.login`. It reads the hierarchy of services/openproject/structure.yaml (every project must be visible),
each project's versions, every work package of those projects whatever its status, the relations between them, and
the statuses, priorities and types (their names), per work package its activities (the comments, with author and time) and its attachments (name, size, digest). The
names of custom fields come from each project and type's schema, read once. Only the declared projects are asked
for (without their subprojects); a work package of a project the structure does not declare is left out, counted by
project in the header and on the terminal (#1289); one of a project the account cannot read refuses the export.

Every page of every collection is read until the answer's `total` is reached; an answer without `total`, a page
that ends early, a total that changes between pages or a duplicate id stops the run: exit 1 and nothing is written.
A run is complete or it writes nothing.

Every text of the instance is data written by others: each line goes through openproject_ready.shown() (no control
or format character, no bidi override), so the JSON holds the text whole and inert; the Markdown file escapes
every ASCII punctuation character of one-line values and writes descriptions and comments as indented blocks, so
nothing from the instance renders as Markdown or HTML.

Output: `openproject-export-<UTC>.json` (complete) and `.md` (for a person, without OpenProject) under `--out`,
`openproject-export-<prefix><UTC>.*` for a scratch hierarchy
(default `.local/openproject-export/`, git-ignored: comments are people's text and are not published from here;
an `--out` outside `.local/` is refused). Both files or neither: written under temporary names and linked to their
final names only when both are complete; never overwritten; a directory it creates is 0700, an existing one keeps its
mode. The last line counts the requests by kind (a retried request counts in its kind).

Exit 0 written; 1 incomplete, refused, an error answer or a write that failed; 2 a configuration error (an `--out`
outside `.local/` included); 3 OpenProject did not answer.
This is a readable record, not a backup: OpenProject's database, bucket and secret key base belong to its backup.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import openproject_api as op  # noqa: E402
import openproject_config as oc  # noqa: E402
import openproject_ready as rd  # noqa: E402

ROOT = HERE.parent
LOCAL = ROOT / ".local"   # --out lies under it
OUT = LOCAL / "openproject-export"
FORMAT = "homelab-iac-openproject-export/1"
ROLES = {"lead": "OPENPROJECT_LEAD_TOKEN", "reader": "OPENPROJECT_READER_TOKEN"}
PAGE_SIZE = 100
MAX_PAGES = 1000
TERMS = ("users/me", "projects", "names", "versions", "work packages", "schemas", "relations", "activities", "attachments")
LINKS = ("project", "type", "status", "priority", "assignee", "responsible", "author", "parent", "version")
UNREACHABLE = 3
_PUNCTUATION = re.compile(r"([!-/:-@\[-`{-~])")


Incomplete = op.Incomplete   # a collection could not be shown to be read whole: nothing is written


class Refused(RuntimeError):
    """The account, the arguments or the hierarchy are not what the export runs with."""


# -- text ------------------------------------------------------------------------------------------------------------
def line(value) -> str:
    """One line of instance text, through the repository's sanitizer (openproject_ready.shown, whole)."""
    return rd.shown("" if value is None else value)


def text(value) -> str:
    """Several lines of instance text: each line through the sanitizer, the line breaks kept."""
    raw = "" if value is None else str(value)
    return "\n".join(line(part) if part.strip() else "" for part in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip("\n")


def md(value) -> str:
    """A one-line value for the Markdown file: sanitized, then every ASCII punctuation character escaped."""
    return _PUNCTUATION.sub(r"\\\1", line(value)) or "-"


def block(value, indent: int = 4) -> list[str]:
    """Several lines as an indented block (Markdown shows it as text, never as Markdown or HTML)."""
    body = text(value)
    return [" " * indent + part if part else "" for part in body.split("\n")] if body else [" " * indent + "(empty)"]


# -- reading ---------------------------------------------------------------------------------------------------------
class Reader:
    """The client, the request count by kind, and complete reads."""

    def __init__(self, client: op.Client):
        self.client = client
        self.count: Counter = Counter()

    def get(self, term: str, path: str, params: dict | None = None):
        before = self.client.calls
        try:
            return self.client.get(path, params)
        finally:
            self.count[term] += self.client.calls - before

    def whole(self, term: str, path: str, params: dict | None = None) -> list[dict]:
        """Every element of a collection (openproject_api.whole); Incomplete otherwise."""
        return op.whole(lambda page: self.get(term, path, dict(params or {}, **page)), path, page_size=PAGE_SIZE,
                        max_pages=MAX_PAGES)


def link_id(link) -> int | None:
    value = op.href_id(link) if isinstance(link, dict) else None
    return int(value) if value and value.isdigit() else None


def link_value(link, names: dict | None = None) -> dict | None:
    """{id, title} of a HAL link (the title the answer carries, else a name read elsewhere), or None when unset."""
    if not isinstance(link, dict) or not link.get("href"):
        return None
    ident = link_id(link)
    title = link.get("title") or (names or {}).get(ident)
    return {"id": ident, "title": line(title) if title else None}


def identity(reader: Reader, config: dict, role: str) -> dict:
    want = config["users"][role]["login"]
    before = reader.client.calls
    try:
        return op.identity(reader.client, admin=False, want=f"the {role}'s service account ({ROLES[role]})", login=want)
    except op.WrongAccount as error:
        raise Refused(f"users/me is {rd.shown(error.seen, rd.NAME_WIDTH)}, not the {role}'s account {want}") from None
    finally:
        reader.count["users/me"] += reader.client.calls - before


def hierarchy(config: dict) -> list[str]:
    projects = config["projects"]
    return [projects["parent"]["identifier"]] + [p["identifier"] for p in projects["repositories"].values()] \
        + [p["identifier"] for p in (projects.get("domains") or {}).values()]


def custom_value(wp: dict, key: str):
    value = (wp.get("_links") or {}).get(key)
    if isinstance(value, list):
        return [link_value(v) for v in value]
    if isinstance(value, dict):
        return link_value(value)
    value = wp.get(key)
    if isinstance(value, dict):   # a formattable text
        return text(value.get("raw"))
    return text(value) if isinstance(value, str) else value


def collect(reader: Reader, config: dict, role: str) -> dict:  # noqa: C901 (one read in order)
    me = identity(reader, config, role)
    wanted = hierarchy(config)
    visible = {p.get("identifier"): p for p in reader.whole("projects", "projects")}
    missing = [i for i in wanted if i not in visible]
    if missing:
        raise Refused(f"not visible to {me.get('login')}: project(s) {', '.join(missing)} (the account must be a member "
                      "of every project of the hierarchy)")
    projects = [visible[i] for i in wanted]
    project_ids = {p["id"]: p for p in projects}

    versions: dict[int, dict] = {}
    for project in projects:
        for version in reader.whole("versions", f"projects/{project['id']}/versions"):
            versions.setdefault(version["id"], version)
    names = {"version": {vid: v.get("name") for vid, v in versions.items()},
             "project": {p["id"]: p.get("name") for p in projects}}
    for link, path in (("status", "statuses"), ("priority", "priorities"), ("type", "types")):
        # a collection may carry no link titles: the names come from the collections themselves
        names[link] = {e["id"]: e.get("name") for e in reader.whole("names", path)}

    # The project filter adds each project's descendants unless includeSubprojects is false (18.0.1: ProjectFilter's
    # projects_and_descendants, the query's include_subprojects, by default the setting display_subprojects_work_packages):
    # only the declared projects are asked for. The answer is checked all the same (#1289): a work package of a project
    # this account sees but the structure does not declare is left out and said so; one of a project it cannot read
    # at all refuses the export.
    filters = [{"status": {"operator": "*", "values": []}},
               {"project": {"operator": "=", "values": [str(pid) for pid in project_ids]}}]
    answered = reader.whole("work packages", "work_packages",
                            {"filters": filters, "sortBy": [["id", "asc"]], "includeSubprojects": "false"})
    known = {p.get("id"): p.get("identifier") for p in visible.values()}
    packages, left_out, unreadable = [], Counter(), []
    for wp in answered:
        pid = link_id((wp.get("_links") or {}).get("project"))
        if pid in project_ids:
            packages.append(wp)
        elif pid in known:
            left_out[line(known[pid])] += 1
        else:
            unreadable.append(wp.get("id"))
    if unreadable:
        raise Incomplete(f"work_packages: {len(unreadable)} work package(s) of no project this account can read: "
                         f"{unreadable[:5]}", "project", answered)
    wp_ids = {w["id"] for w in packages}

    schemas: dict[tuple[int, int], dict] = {}
    relations = [r for r in reader.whole("relations", "relations")
                 if link_id(r["_links"].get("from")) in wp_ids or link_id(r["_links"].get("to")) in wp_ids]

    out_packages = []
    for wp in sorted(packages, key=lambda w: w["id"]):
        links = wp.get("_links") or {}
        pair = (link_id(links.get("project")), link_id(links.get("type")))
        if pair not in schemas:
            schemas[pair] = reader.get("schemas", f"work_packages/schemas/{pair[0]}-{pair[1]}") or {}
        fields = {key: line((spec or {}).get("name") or key) for key, spec in schemas[pair].items()
                  if key.startswith("customField")}
        activities = reader.whole("activities", f"work_packages/{wp['id']}/activities")
        attachments = reader.whole("attachments", f"work_packages/{wp['id']}/attachments")
        entry = {"id": wp["id"], "subject": line(wp.get("subject")), "lockVersion": wp.get("lockVersion"),
                 "createdAt": line(wp.get("createdAt")) or None, "updatedAt": line(wp.get("updatedAt")) or None,
                 "startDate": wp.get("startDate"), "dueDate": wp.get("dueDate"),
                 **{name: link_value(links.get(name), names.get(name)) for name in LINKS},
                 "targetVersions": [link_value(v, names["version"]) for v in links.get("targetVersions") or []],
                 "custom_fields": {fields[key]: custom_value(wp, key) for key in sorted(fields)
                                   if custom_value(wp, key) not in (None, "", [])},
                 "description": text((wp.get("description") or {}).get("raw")),
                 "relations": [{"id": r.get("id"), "type": line(r.get("type")), "from": link_id(r["_links"].get("from")),
                                "to": link_id(r["_links"].get("to"))}
                               for r in relations if wp["id"] in (link_id(r["_links"].get("from")), link_id(r["_links"].get("to")))],
                 "comments": [{"id": a.get("id"), "author": link_value((a.get("_links") or {}).get("user")),
                               "createdAt": line(a.get("createdAt")) or None, "updatedAt": line(a.get("updatedAt")) or None,
                               "text": text((a.get("comment") or {}).get("raw"))}
                              for a in sorted(activities, key=lambda a: a.get("id") or 0)
                              if text((a.get("comment") or {}).get("raw"))],
                 "activities": len(activities),
                 "attachments": [{"id": a.get("id"), "fileName": line(a.get("fileName")), "fileSize": a.get("fileSize"),
                                  "digest": {"algorithm": line((a.get("digest") or {}).get("algorithm")),
                                             "hash": line((a.get("digest") or {}).get("hash"))},
                                  "author": link_value((a.get("_links") or {}).get("author")),
                                  "createdAt": line(a.get("createdAt")) or None}
                                 for a in sorted(attachments, key=lambda a: a.get("id") or 0)]}
        out_packages.append(entry)

    return {
        "format": FORMAT,
        "account": {"role": role, "login": line(me.get("login"))},
        "projects": [{"id": p["id"], "identifier": line(p.get("identifier")), "name": line(p.get("name")),
                      "parent": link_value((p.get("_links") or {}).get("parent"))} for p in projects],
        "versions": [{"id": v["id"], "name": line(v.get("name")), "status": line(v.get("status")),
                      "sharing": line(v.get("sharing")),
                      "definingProject": link_value((v.get("_links") or {}).get("definingProject"))}
                     for v in sorted(versions.values(), key=lambda v: v["id"])],
        "work_packages": out_packages,
        "relations": len(relations),
        "left_out": {"work_packages": sum(left_out.values()), "projects": dict(sorted(left_out.items()))},
    }


def left_out_line(data: dict) -> str | None:
    """What the export left out (#1289): the work packages of projects the structure does not declare, or None."""
    left = data.get("left_out") or {}
    if not left.get("work_packages"):
        return None
    return (f"{left['work_packages']} work package(s) of project(s) the structure does not declare: "
            + ", ".join(f"{name} ({count})" for name, count in left["projects"].items()))


# -- writing ---------------------------------------------------------------------------------------------------------
def title(value) -> str:
    return md((value or {}).get("title") or (f"#{value['id']}" if value and value.get("id") else "-")) if value else "-"


def markdown(data: dict) -> str:
    counts = data["counts"]
    out = [f"# OpenProject export {data['exported_at']}", "",
           f"Read as {md(data['account']['login'])} ({data['account']['role']}){', prefix ' + md(data['prefix']) if data['prefix'] else ''}: "
           f"{counts['projects']} project(s), {counts['versions']} version(s), {counts['work_packages']} work package(s), "
           f"{counts['relations']} relation(s), {counts['comments']} comment(s), {counts['attachments']} attachment(s).",
           *(["", f"Left out: {md(left_out_line(data))}."] if left_out_line(data) else []),
           "", "Everything below is data from OpenProject: one-line values are escaped, descriptions and comments are "
           "indented blocks. Not a backup: OpenProject's database and bucket are.", "", "## Projects", ""]
    out += [f"- {md(p['identifier'])}: {md(p['name'])} (parent {title(p['parent'])})" for p in data["projects"]]
    out += ["", "## Versions", ""]
    out += [f"- {md(v['name'])}: {md(v['status'])}, sharing {md(v['sharing'])}, defined in {title(v['definingProject'])}"
            for v in data["versions"]]
    out += ["", "## Work packages", ""]
    for wp in data["work_packages"]:
        out += [f"### #{wp['id']} {md(wp['subject'])}", ""]
        for label, key in (("Project", "project"), ("Type", "type"), ("Status", "status"), ("Priority", "priority"),
                           ("Assignee", "assignee"), ("Accountable", "responsible"), ("Author", "author"),
                           ("Parent", "parent")):
            out.append(f"- {label}: {title(wp[key])}")
        out.append("- Target versions: " + (", ".join(title(v) for v in wp["targetVersions"]) or "-"))
        out.append(f"- Created {md(wp['createdAt'])}, updated {md(wp['updatedAt'])}")
        for name, value in wp["custom_fields"].items():
            shown = (", ".join(title(v) for v in value) if isinstance(value, list) else
                     title(value) if isinstance(value, dict) else md(value))
            out.append(f"- {md(name)}: {shown}")
        for relation in wp["relations"]:
            out.append(f"- Relation {relation['id']}: #{relation['from']} {md(relation['type'])} #{relation['to']}")
        for attachment in wp["attachments"]:
            out.append(f"- Attachment {md(attachment['fileName'])}: {attachment['fileSize']} bytes, "
                       f"{md(attachment['digest']['algorithm'])} {md(attachment['digest']['hash'])}")
        out += ["", "Description:", ""] + block(wp["description"]) + [""]
        out.append(f"Comments: {len(wp['comments'])} of {wp['activities']} activit(ies)")
        for comment in wp["comments"]:
            out += ["", f"- {md(comment['createdAt'])} by {title(comment['author'])} (activity {comment['id']}"
                    f"{', edited ' + md(comment['updatedAt']) if comment['updatedAt'] and comment['updatedAt'] != comment['createdAt'] else ''}):",
                    ""] + block(comment["text"], 6)
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


def out_refusal(out_dir: Path) -> str | None:
    """--out must lie under the repository's .local/ (git-ignored; people's text is never published from here)."""
    local = LOCAL.resolve()
    target = out_dir.resolve()
    if target != local and local not in target.parents:
        return f"--out {out_dir} is outside {local}: refused"
    return None


def write(out_dir: Path, data: dict, when: datetime.datetime, prefix: str = "") -> tuple[Path, Path]:
    """Both files or neither: each is written under a temporary name (O_EXCL, 0600) and linked to its final name only
    when both are complete; a final name that exists is never overwritten (link refuses it). A directory this creates
    is 0700 (people's text, as plane-export's); an existing one keeps its mode."""
    if not out_dir.exists():
        out_dir.mkdir(parents=True, mode=0o700)
        os.chmod(out_dir, 0o700)   # mkdir's mode is masked by the umask
    stamp = f"{prefix}{when:%Y%m%dT%H%M%SZ}"   # a scratch export is named apart: it never counts as the real one's
    json_path, md_path = out_dir / f"openproject-export-{stamp}.json", out_dir / f"openproject-export-{stamp}.md"
    bodies = ((json_path, json.dumps(data, ensure_ascii=False, indent=1) + "\n"), (md_path, markdown(data)))
    temporary: list[Path] = []
    final: list[Path] = []
    try:
        for path, body in bodies:
            part = path.with_name(f".{path.name}.{os.getpid()}.part")
            with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as handle:
                temporary.append(part)
                handle.write(body)
                handle.flush()
                os.fsync(handle.fileno())
        for part, (path, _) in zip(temporary, bodies):
            os.link(part, path)   # refuses an existing name: never overwritten
            final.append(path)
    except BaseException:
        for path in final:
            path.unlink(missing_ok=True)
        raise
    finally:
        for part in temporary:
            part.unlink(missing_ok=True)
    return json_path, md_path


def main(argv: list[str] | None = None, client: op.Client | None = None, out=None,
         now: datetime.datetime | None = None) -> int:
    out = out or sys.stderr
    ap = argparse.ArgumentParser(prog="openproject-export.py", description=__doc__.splitlines()[0])
    ap.add_argument("--as", dest="role", choices=sorted(ROLES), default="lead")
    ap.add_argument("--prefix", help="the scratch hierarchy (scratch-)")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    refusal = out_refusal(args.out)
    if refusal:
        print(f"openproject-export: {refusal}; nothing written", file=out)
        return 2
    try:
        config = oc.with_prefix(oc.load(), args.prefix)
    except oc.ConfigError as error:
        print(f"openproject-export: {error}", file=out)
        return 2
    try:
        reader = Reader(client or oc.client(ROLES[args.role]))
    except (op.OpenProjectError, op.NoToken) as error:
        print(f"openproject-export: {error}; nothing written", file=out)
        return 1
    try:
        data = collect(reader, config, args.role)
    except op.Unreachable as error:
        print(f"openproject-export: OpenProject did not answer: {error}; nothing written", file=out)
        return UNREACHABLE
    except (Incomplete, Refused, op.OpenProjectError) as error:
        kind = "incomplete" if isinstance(error, Incomplete) else "refused" if isinstance(error, Refused) else "error"
        print(f"openproject-export: {kind}: {error}; nothing written", file=out)
        return 1
    when = (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc).replace(microsecond=0)
    packages = data["work_packages"]
    data = {**data, "exported_at": when.strftime("%Y-%m-%dT%H:%M:%SZ"), "prefix": args.prefix or "",
            "counts": {"projects": len(data["projects"]), "versions": len(data["versions"]),
                       "work_packages": len(packages), "relations": data["relations"],
                       "comments": sum(len(w["comments"]) for w in packages),
                       "attachments": sum(len(w["attachments"]) for w in packages)},
            "requests": {term: reader.count[term] for term in TERMS}, "complete": True}
    try:
        paths = write(args.out, data, when, args.prefix or "")
    except OSError as error:
        print(f"openproject-export: {type(error).__name__}: {error}; nothing written", file=out)
        return 1
    counts = data["counts"]
    print(f"openproject-export: {paths[0]} (and {paths[1].name})", file=out)
    print(f"openproject-export: {counts['work_packages']} work package(s) in {counts['projects']} project(s), "
          f"{counts['versions']} version(s), {counts['relations']} relation(s), {counts['comments']} comment(s), "
          f"{counts['attachments']} attachment(s); {reader.client.calls} request(s) = "
          + " + ".join(f"{reader.count[t]} {t}" for t in TERMS), file=out)
    if left_out_line(data):
        print(f"openproject-export: left out {left_out_line(data)}", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
