"""The lead's ready-work selection, read from OpenProject (TASK-096; guide: docs/guides/engineering-orchestration.md).

    openproject-structure.py ready [--prefix scratch-] [--json .local/FILE]   # make openproject-ready

As the lead's service account (OPENPROJECT_LEAD_TOKEN; an administrator is refused), read-only: the saved query
"Dependency-ready work" of services/openproject/structure.yaml (status Ready, no assignee, priority then id; global,
so in a scratch run its "[scratch] " name), its results page by page, every status once, and per candidate its
relations (`GET /relations` with the `involved` filter). A candidate is **ready** when every work package that blocks
it is closed (`isClosed` of the blocker's status), **blocked** when one is open, **undecided** when its relations or a
blocker's status cannot be read: never ready by default. A blocker is the other end of a `blocks` relation that ends
in the candidate, or of a `blocked` relation that starts from it (whether 18.0.1 reads a posted `blocked` back as
`blocks` with the ends swapped is not documented: both are read).

What it reads, per run: users/me, the global queries (one page), the query's results (one request per page of
PAGE_SIZE, at most MAX_PAGES), the statuses (once), one relations read per candidate (more only for a candidate with
more than PAGE_SIZE relations, or a blocker the relation does not embed). Never the whole database: no work package
collection, no project, no per-blocker read while the relation embeds its ends (relation_read_model.yml documents
`_embedded.from` and `_embedded.to`; not read live yet).

What it does not decide: who takes the work (assignment), review, and nothing about the Git task records, which stay
the program's source of selection (`make program-board`) until the ownership transition.

Output: one line per candidate, most important first (the query's order: priority, then id): work package id, task
identifier (the query's "Task identifier" column), type, priority, project, target versions, subject; then one line
per candidate that is not ready with its open blockers' ids, or why it is undecided. Every value from the instance
is data: printed through plain() (no control character, no line break) and with Unicode format characters (bidi
overrides) removed. Exit 0 when everything was read, 1 when anything could not be (named), 2 on a configuration
error. `--json` writes the same to a new file under .local/.
"""
from __future__ import annotations

import json
import unicodedata
from pathlib import Path

import openproject_api as op
import openproject_text as opt

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
TOKEN_ENV = "OPENPROJECT_LEAD_TOKEN"
QUERY_KEY = "dependency-ready"
PAGE_SIZE = 100
MAX_PAGES = 20             # 2000 candidates: far beyond the program; a longer answer is reported, not followed
SUBJECT_WIDTH = 60
NAME_WIDTH = 24            # a project or version name in the table (the JSON keeps it whole)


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
    return shown(value, NAME_WIDTH) if column in ("project", "versions") else str(value)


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


def _results(client: op.Client, query_id, problems: list) -> tuple[list[dict], dict]:
    """The query's work packages, page by page (`GET /queries/{id}` with pageSize and offset: the results are
    `_embedded.results`), and the query itself (its columns name the task identifier's custom field)."""
    elements, query, offset = [], {}, 1
    while True:
        query = client.get(f"queries/{query_id}", {"pageSize": PAGE_SIZE, "offset": offset}) or {}
        results = (query.get("_embedded") or {}).get("results") or {}
        page = (results.get("_embedded") or {}).get("elements") or []
        elements += page
        total = results.get("total")
        if not page or len(page) < PAGE_SIZE or (isinstance(total, int) and len(elements) >= total):
            return elements, query
        if offset >= MAX_PAGES:
            problems.append(f"query: more than {MAX_PAGES} pages of {PAGE_SIZE}; the rest is not read")
            return elements, query
        offset += 1


def _identifier_field(query: dict, name: str) -> str | None:
    """The custom field (customFieldN) of the query's column titled `name`."""
    for column in (query.get("_links") or {}).get("columns") or []:
        if str(column.get("title", "")).lower() == name.lower():
            ident = op.href_id(column)
            if ident and ident.startswith("customField"):
                return ident
    return None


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
    """Read and classify; the requests are counted by the client."""
    op.identity(client, admin=False)
    spec = query_spec(config)
    problems: list[str] = []
    query = find_query(client, spec["name"])
    elements, query = _results(client, query["id"], problems)
    statuses = {str(s["id"]): s for s in client.collection("statuses")}
    field = _identifier_field(query, config["custom_fields"]["task_id"]["name"])
    if field is None:
        problems.append(f"query: no column {config['custom_fields']['task_id']['name']!r}; task identifiers not shown")
    rows = []
    for wp in elements:
        wid = str(wp.get("id"))
        links = wp.get("_links") or {}
        row = {"id": wid, "task": shown(wp.get(field) or "-") if field else "-", "type": _title(links.get("type")),
               "priority": _title(links.get("priority")), "project": _title(links.get("project")),
               "versions": ", ".join(_title(v) for v in links.get("targetVersions") or []) or "-",
               "subject": shown(wp.get("subject"), SUBJECT_WIDTH), "state": "ready", "blockers": [], "why": ""}
        try:
            relations = client.collection("relations", [{"involved": {"operator": "=", "values": [wid]}}],
                                          page_size=PAGE_SIZE)
        except op.OpenProjectError as error:
            row.update(state="undecided", why=f"relations not read ({error.status or 'no answer'})")
            problems.append(f"#{wid}: relations not read ({error.status or 'no answer'})")
            rows.append(row)
            continue
        unknown = []
        for blocker_id, blocker in _blockers(wid, relations):
            if blocker is None:   # not embedded: read it (an assumption of the reference: embedded)
                try:
                    blocker = client.get(f"work_packages/{blocker_id}") or {}
                except op.OpenProjectError as error:
                    unknown.append(f"#{blocker_id} not read ({error.status or 'no answer'})")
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
        rows.append(row)
    return {"query": {"id": query.get("id"), "name": shown(query.get("name"))}, "rows": rows, "problems": problems}


def _json_path(path: Path | None) -> Path | None:
    if path is None:
        return None
    path = Path(path).resolve()
    if not path.is_relative_to(LOCAL.resolve()):
        raise Refused(f"--json {path}: written under {LOCAL} only")
    if path.exists() or not path.parent.is_dir():
        raise Refused(f"--json {path}: the file exists or its directory does not (never overwritten)")
    return path


def run(client: op.Client, config: dict, out, json_path: Path | None = None) -> int:
    json_path = _json_path(json_path)
    before = client.calls
    result = select(client, config)
    rows = result["rows"]
    print(f"query #{result['query']['id']} {result['query']['name']}: {len(rows)} candidate(s)", file=out)
    columns = ("id", "task", "type", "priority", "project", "versions", "subject")
    widths = {c: max([len(c)] + [len(_cell(r[c], c)) for r in rows]) for c in columns[:-1]}
    print("  ".join(["state    "] + [c.ljust(widths[c]) for c in columns[:-1]] + ["subject"]).rstrip(), file=out)
    for row in rows:
        print("  ".join([row["state"].ljust(9)] + [_cell(row[c], c).ljust(widths[c]) for c in columns[:-1]]
                        + [row["subject"]]).rstrip(), file=out)
    for row in rows:
        if row["state"] == "blocked":
            print(f"blocked   #{row['id']}: open blocker(s) " + ", ".join(f"#{b}" for b in row["blockers"]), file=out)
        elif row["state"] == "undecided":
            print(f"undecided #{row['id']}: {row['why']}", file=out)
    for problem in result["problems"]:
        print(f"not read: {problem}", file=out)
    requests = client.calls - before
    counts = {s: sum(r["state"] == s for r in rows) for s in ("ready", "blocked", "undecided")}
    print(f"ready: {counts['ready']} ready, {counts['blocked']} blocked, {counts['undecided']} undecided; "
          f"{requests} request(s)", file=out)
    if json_path is not None:
        with json_path.open("x", encoding="utf-8") as handle:
            json.dump({**result, "requests": requests, "complete": not result["problems"]}, handle,
                      ensure_ascii=False, indent=1)
            handle.write("\n")
        print(f"json: {json_path}", file=out)
    return 1 if result["problems"] else 0
