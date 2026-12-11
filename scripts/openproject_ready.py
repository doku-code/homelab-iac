"""The lead's ready-work selection, read from OpenProject (TASK-096; guide: docs/guides/engineering-orchestration.md).

    openproject-structure.py ready [--prefix scratch-] [--json .local/FILE]   # make openproject-ready

As the lead's service account (OPENPROJECT_LEAD_TOKEN; an administrator is refused), read-only: the saved query
"Dependency-ready work" of services/openproject/structure.yaml (status Ready, no assignee, priority then id; global,
so in a scratch run its "[scratch] " name), its results page by page, every status once, per candidate its relations
(`GET /relations` with the `involved` filter) and each blocker once. A candidate is **ready** when every work package
that blocks it is closed (`isClosed` of the blocker's status), **blocked** when one is open, **undecided** when its
relations or a blocker's status cannot be read, or when the result itself is not what the query promises (status
Ready, no assignee, from the element's own links): never ready by default. A blocker is the other end of a `blocks`
relation that ends in the candidate, or of a `blocked` relation that starts from it; a relation where the candidate is
the blocking end blocks someone else and changes nothing (18.0.1, read live 2026-12-07: every relation reads back as
`blocks` from the blocker, `reverseType` `blocked`, whatever form created it; both forms are handled).

The stored query is compared with structure.yaml (filters, sort criteria, `showHierarchies` false): a difference is
printed and makes the exit non-zero (someone edited the query in the interface).

Scope: the query is global, so a result of a project that this run's hierarchy (structure.yaml `projects`, prefixed in
a scratch run) does not declare is left out before anything else is read about it (`in_hierarchy`): no row, no
request, only a count. The cycle applies the same rule (openproject_cycle).

What it reads, per run: users/me, the global queries, the query's results (one request per page of PAGE_SIZE, at most
MAX_PAGES), the statuses, one relations read per candidate, one read per distinct blocker (18.0.1 embeds no
`_embedded.from`/`to` in the relations collection, read live 2026-12-07; an embedded end is used when present). The
last line breaks the count down by these terms; a retried request counts in its term. Never the whole database.

What it cannot see: a relation to a work package the lead may not view is absent from the answer, so such a blocker
reads as none. The lead is a member of every project of the hierarchy (structure.yaml `members`), which keeps that
case out of the hierarchy.

What it does not decide: who takes the work (assignment), review, and nothing about the Git task records.

Output: one line per candidate, most important first (the query's order: priority, then id): state, work package
id, task identifier (the query's "Task identifier" column), type, priority, project, target versions, subject
(cut at SUBJECT_WIDTH in the table); then one line per candidate that is not ready with its open blockers' ids, or
why it is undecided; then what could not be read. Every value from the instance is data: printed through plain()
(no control character, no line break) with Unicode control and format characters (bidi overrides) removed; the JSON
holds the same sanitized text, whole. The account must be the lead's (`users.lead.login` of structure.yaml). Exit 0 when everything was read and the query matches, 1 otherwise (or when
the command is refused), 2 on a configuration error of structure.yaml, 3 when OpenProject does not answer
(openproject_cycle.UNREACHABLE). `--json` writes a new file under .local/.
"""
from __future__ import annotations

import json
import unicodedata
import urllib.parse
from pathlib import Path

import openproject_api as op
import openproject_text as opt

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
TOKEN_ENV = "OPENPROJECT_LEAD_TOKEN"
QUERY_KEY = "dependency-ready"
PAGE_SIZE = 100
MAX_PAGES = 20             # 2000 candidates: far beyond the program; a longer answer is reported, not followed
SUBJECT_WIDTH = 60         # the table only; the JSON keeps the whole subject
NAME_WIDTH = 24            # a project or version name in the table (the JSON keeps it whole)
TERMS = ("users/me", "queries", "query pages", "statuses", "relations", "blockers")


class Refused(RuntimeError):
    """The selection does not run: a configuration or an argument the command refuses."""


def shown(value, width: int | None = None) -> str:
    """A value of the instance as one line of plain text: plain() (control characters and line breaks become spaces),
    then no Unicode control or format character (a bidi override reorders what a terminal shows)."""
    text = "".join(" " if unicodedata.category(ch) in ("Cc", "Cf") else ch for ch in str(opt.plain(value)))
    text = " ".join(text.split())
    return text if width is None or len(text) <= width else text[: width - 1] + "…"


def _title(link) -> str:
    return shown((link or {}).get("title") or op.href_id(link) or "-") if isinstance(link, dict) else "-"


def _cell(value: str, column: str) -> str:
    if column in ("project", "versions"):
        return shown(value, NAME_WIDTH)
    return shown(value, SUBJECT_WIDTH) if column == "subject" else str(value)


def in_hierarchy(config: dict, project_name: str) -> bool:
    """The project is this run's hierarchy (the prefixed configuration's parent or one of its projects)."""
    projects = config["projects"]
    names = {projects["parent"]["name"].lower()} | {spec["name"].lower() for group in ("repositories", "domains")
                                                    for spec in projects[group].values()}
    return str(project_name).lower() in names


def wp_in_hierarchy(config: dict, wp: dict) -> bool:
    """in_hierarchy by a work package's own project link (its title is the project's name)."""
    return in_hierarchy(config, _title((wp.get("_links") or {}).get("project")))


def query_spec(config: dict) -> dict:
    spec = next((q for q in config["queries"] if q.get("key") == QUERY_KEY), None)
    if spec is None or spec.get("scope") != "global":
        raise Refused(f"structure.yaml has no global query {QUERY_KEY!r}")
    return spec


def find_query(client: op.Client, name: str) -> dict:
    """The public global query of that name (as structure-apply created it)."""
    found = [q for q in client.collection("queries", [{"project": {"operator": "!*", "values": []}}])
             if str(q.get("name", "")).lower() == name.lower() and q.get("public")]
    if len(found) != 1:
        raise Refused(f"{len(found)} public global quer(ies) named {name!r} (make openproject-structure-apply)")
    return found[0]


def _results(client: op.Client, query_id, problems: list) -> tuple[list[dict], dict, int]:
    """The query's work packages, page by page (`GET /queries/{id}` with pageSize and offset, a page number: read live
    2026-12-07), the query itself (its columns name the task identifier's custom field) and the pages read. A total
    that moves between pages (a work package changed meanwhile) is read once more from the first page; a page shorter
    than asked while `total` says more remain, a total that moves again, or any other answer openproject_api.whole
    refuses, is a problem: what was read is shown, marked incomplete, and the rest is not read (ready and the cycle
    then exit 1, as for any problem)."""
    last = {"query": {}, "pages": 0}

    def get(params):
        last["query"] = client.get(f"queries/{query_id}", params) or {}
        last["pages"] += 1
        return last["query"]

    for attempt in (1, 2):
        try:
            elements = op.whole(get, "query", page_size=PAGE_SIZE, max_pages=MAX_PAGES,
                                collection_of=lambda q: (q.get("_embedded") or {}).get("results") or {})
            break
        except op.Incomplete as error:
            if error.kind == "total" and attempt == 1:
                continue   # one more reading of the whole collection, from its first page
            again = "; read twice, it moved both times" if error.kind == "total" else ""
            problems.append(f"{error}{again}; the rest is not read")
            elements = error.partial
            break
    return elements, last["query"], last["pages"]


def _identifier_field(query: dict, name: str) -> str | None:
    """The custom field (customFieldN) of the query's column titled `name`."""
    for column in (query.get("_links") or {}).get("columns") or []:
        if str(column.get("title", "")).lower() == name.lower():
            ident = op.href_id(column)
            if ident and ident.startswith("customField"):
                return ident
    return None


def _value_name(link: dict, statuses: dict) -> str:
    """A filter value as structure.yaml names it: a status by its name, anything else by its title or id."""
    ident = op.href_id(link)
    if "/statuses/" in str(link.get("href", "")) and ident in statuses:
        return str(statuses[ident].get("name"))
    return str(link.get("title") or ident)


def query_differences(query: dict, spec: dict, statuses: dict) -> list[str]:
    """What the stored query has that structure.yaml does not say: filters (name, operator, values), sort criteria,
    showHierarchies (a hierarchy view may list ancestors that are not Ready)."""
    stored = []
    for item in query.get("filters") or []:
        links = item.get("_links") or {}
        operator = urllib.parse.unquote(op.href_id(links.get("operator")) or "")
        values = sorted([_value_name(v, statuses) for v in links.get("values") or []] + [str(v) for v in item.get("values") or []])
        stored.append((op.href_id(links.get("filter")), operator, values))
    wanted = [(f["filter"], f["operator"], sorted(f.get("statuses") or f.get("priorities") or f.get("labels")
                                                  or [str(v) for v in f.get("values") or []])) for f in spec["filters"]]
    out = []
    if sorted(stored) != sorted(wanted):
        out.append(f"query filters {shown(stored)} differ from structure.yaml {wanted}")
    sort = [op.href_id(s) for s in (query.get("_links") or {}).get("sortBy") or []]
    if sort != [f"{a}-{d}" for a, d in spec.get("sort") or []]:
        out.append(f"query sort {shown(sort)} differs from structure.yaml")
    if query.get("showHierarchies"):
        out.append("query shows hierarchies (ancestors may be listed); structure.yaml has none")
    return out


def result_mismatch(wp: dict, spec: dict, statuses: dict) -> str:
    """Why a result is not what the query promises, from its own links; '' when it is."""
    links = wp.get("_links") or {}
    for flt in spec["filters"]:
        if flt["filter"] == "status" and flt["operator"] == "=":
            status = statuses.get(str(op.href_id(links.get("status"))), {}).get("name")
            if status not in flt["statuses"]:
                return f"status {shown(status or '?')}"
        if flt["filter"] == "assignee" and flt["operator"] == "!*" and op.href_id(links.get("assignee")):
            return "assigned"
    return ""


def _blockers(candidate_id: str, relations: list[dict]) -> list[tuple[str, dict | None]]:
    """(blocker id, the blocker as the relation embeds it or None) for each relation that blocks the candidate."""
    out = []
    for relation in relations:
        links, embedded = relation.get("_links") or {}, relation.get("_embedded") or {}
        frm, to = op.href_id(links.get("from")), op.href_id(links.get("to"))
        if relation.get("type") == "blocks" and to == candidate_id and frm:
            out.append((frm, embedded.get("from")))
        elif relation.get("type") == "blocked" and frm == candidate_id and to:
            out.append((to, embedded.get("to")))
    return out


def select(client: op.Client, config: dict) -> dict:
    """Read and classify; `requests` counts the client's calls per term."""
    requests = dict.fromkeys(TERMS, 0)

    def counted(term, call):
        before = client.calls
        try:
            return call()
        finally:
            requests[term] += client.calls - before

    me = counted("users/me", lambda: lead_identity(client, config))
    spec = query_spec(config)
    problems: list[str] = []
    query = counted("queries", lambda: find_query(client, spec["name"]))
    elements, query, _pages = counted("query pages", lambda: _results(client, query["id"], problems))
    statuses = {str(s["id"]): s for s in counted("statuses", lambda: client.collection("statuses"))}
    problems += query_differences(query, spec, statuses)
    field = _identifier_field(query, config["custom_fields"]["task_id"]["name"])
    if field is None:
        problems.append(f"query: no column {config['custom_fields']['task_id']['name']!r}; task identifiers not shown")
    short_before = len(getattr(client, "short_pages", []))
    blockers_seen: dict[str, dict | str] = {}   # blocker id → the work package, or why it is not read
    rows = []
    outside: dict[str, str] = {}   # work package id → project, never printed or written (assign's refusal names it)
    for wp in elements:
        if not wp_in_hierarchy(config, wp):
            outside[shown(wp.get("id"))] = _title((wp.get("_links") or {}).get("project"))
            continue
        wid = shown(wp.get("id"))
        links = wp.get("_links") or {}
        row = {"id": wid, "task": shown(wp.get(field) or "-") if field else "-", "type": _title(links.get("type")),
               "priority": _title(links.get("priority")), "project": _title(links.get("project")),
               "versions": ", ".join(_title(v) for v in links.get("targetVersions") or []) or "-",
               "subject": shown(wp.get("subject")), "state": "ready", "blockers": [], "why": "",
               "lockVersion": wp.get("lockVersion")}   # the assignment's compare-and-set (openproject_cycle.assign)
        rows.append(row)
        mismatch = result_mismatch(wp, spec, statuses)
        if mismatch:
            why = f"the saved query's result is not Ready and unassigned ({mismatch}): was the query edited?"
            row.update(state="undecided", why=why)
            problems.append(f"#{wid}: {why}")
            continue
        try:
            relations = counted("relations", lambda: client.collection(
                "relations", [{"involved": {"operator": "=", "values": [wid]}}], page_size=PAGE_SIZE))
        except op.OpenProjectError as error:
            row.update(state="undecided", why=f"relations not read ({error.status or 'no answer'})")
            problems.append(f"#{wid}: relations not read ({error.status or 'no answer'})")
            continue
        unknown = []
        for blocker_id, blocker in _blockers(wid, relations):
            blocker_id = shown(blocker_id)
            if blocker is None:   # 18.0.1 embeds no ends: each blocker is read once per run
                if blocker_id not in blockers_seen:
                    try:
                        blockers_seen[blocker_id] = counted("blockers", lambda: client.get(f"work_packages/{blocker_id}") or {})
                    except op.OpenProjectError as error:
                        blockers_seen[blocker_id] = f"not read ({error.status or 'no answer'})"
                blocker = blockers_seen[blocker_id]
            if isinstance(blocker, str):
                unknown.append(f"#{blocker_id} {blocker}")
                continue
            status = statuses.get(str(op.href_id((blocker.get("_links") or {}).get("status"))))
            if status is None or "isClosed" not in status:
                unknown.append(f"#{blocker_id} status unknown")
            elif not status["isClosed"]:
                row["blockers"].append(blocker_id)
        if unknown:
            row.update(state="undecided", why="; ".join(unknown))
            problems.append(f"#{wid}: " + "; ".join(unknown))
        elif row["blockers"]:
            row["state"] = "blocked"
    for path in getattr(client, "short_pages", [])[short_before:]:
        problems.append(f"{shown(path)}: a page shorter than asked while the total says more remain; the rest is not read")
    return {"query": {"id": query.get("id"), "name": shown(query.get("name"))}, "rows": rows, "problems": problems,
            "outside_hierarchy": len(outside), "requests": requests,
            "_me": me, "_outside": outside}   # `_…`: for the cycle and assign, never in the JSON


def _json_path(path: Path | None) -> Path | None:
    if path is None:
        return None
    path = Path(path).resolve()
    if not path.is_relative_to(LOCAL.resolve()):
        raise Refused(f"--json {path}: written under {LOCAL} only")
    if path.exists() or not path.parent.is_dir():
        raise Refused(f"--json {path}: the file exists or its directory does not (never overwritten)")
    return path


def lead_identity(client: op.Client, config: dict) -> dict:
    """users/me: refused for an administrator, and unless its login is the lead's of structure.yaml (an account reads
    its own login): another account's token would make that account "the lead" for every check of authorship."""
    want = config["users"]["lead"]["login"]
    try:
        return op.identity(client, admin=False, want="the lead's service account (OPENPROJECT_LEAD_TOKEN)", login=want)
    except op.WrongAccount as error:
        raise Refused(f"users/me is {shown(error.seen, NAME_WIDTH)}, not the lead's account {want}: these "
                      "commands run with OPENPROJECT_LEAD_TOKEN") from None


def run(client: op.Client, config: dict, out, json_path: Path | None = None, selection: dict | None = None) -> int:
    """Print the selection; `selection` (a dict) receives the result, for the cycle."""
    json_path = _json_path(json_path)
    result = select(client, config)
    if selection is not None:
        selection.update(result)
    rows = result["rows"]
    print(f"query #{result['query']['id']} {result['query']['name']}: {len(rows)} candidate(s)", file=out)
    if result["outside_hierarchy"]:
        print(f"outside this hierarchy: {result['outside_hierarchy']} work package(s) of other projects, not candidates",
              file=out)
    columns = ("id", "task", "type", "priority", "project", "versions", "subject")
    widths = {c: max([len(c)] + [len(_cell(r[c], c)) for r in rows]) for c in columns[:-1]}
    print("  ".join(["state    "] + [c.ljust(widths[c]) for c in columns[:-1]] + ["subject"]).rstrip(), file=out)
    for row in rows:
        print("  ".join([row["state"].ljust(9)] + [_cell(row[c], c).ljust(widths[c]) for c in columns[:-1]]
                        + [_cell(row["subject"], "subject")]).rstrip(), file=out)
    for row in rows:
        if row["state"] == "blocked":
            print(f"blocked   #{row['id']}: open blocker(s) " + ", ".join(f"#{b}" for b in row["blockers"]), file=out)
        elif row["state"] == "undecided":
            print(f"undecided #{row['id']}: {row['why']}", file=out)
    for problem in result["problems"]:
        print(f"not read: {problem}", file=out)
    terms = result["requests"]
    counts = {s: sum(r["state"] == s for r in rows) for s in ("ready", "blocked", "undecided")}
    print(f"ready: {counts['ready']} ready, {counts['blocked']} blocked, {counts['undecided']} undecided; "
          f"{sum(terms.values())} request(s) = " + " + ".join(f"{terms[t]} {t}" for t in TERMS), file=out)
    if json_path is not None:
        with json_path.open("x", encoding="utf-8") as handle:
            json.dump({**{k: v for k, v in result.items() if not k.startswith("_")}, "complete": not result["problems"]},
                      handle, ensure_ascii=False, indent=1)
            handle.write("\n")
        print(f"json: {json_path}", file=out)
    return 1 if result["problems"] else 0
