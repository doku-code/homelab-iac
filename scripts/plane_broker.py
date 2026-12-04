"""The worker broker (TASK-056, docs/guides/plane.md "Worker operations" and "Messages", ADR-022): lead only.

Workers never hold a Plane credential. They read a mirror and write requests to their spool; this broker, run by
the lead's account (`plane-task.py broker`: `make plane-board`, every event, the systemd user timer), is the only
writer to Plane on their behalf:

1. outboxes: each line of <spool>/<slug>/outbox.jsonl is validated (schema, size, control characters) and checked
   against the slug's assignment (from the task program blocks plus the live worker sessions). An accepted request
   is executed as a guarded event (event key = slug + line hash, so a line is relayed once) and recorded in
   relayed.jsonl; a refused one goes to rejected.jsonl with the reason and shows in the worker's inbox.
2. messages: new comments on each active assignment's item are copied into <spool>/<slug>/inbox.jsonl, keyed by
   the Plane comment id (cursor in .local/plane-sync/cursors.json). A comment is an instruction only if a trusted
   member wrote it, it is not a relayed worker comment, and it sits on that worker's assigned item. A message stays
   in the inbox until the worker acknowledges it (`ack`), and is never duplicated.
3. mirror: <mirror>/ gets the open items per project, the comments of the assigned items, and per slug the
   assigned item's file (acceptance criteria, verification, references, dependencies).

Isolation is attribution and policy, not credentials: every worker runs as the same Unix account, so a worker could
write into another slug's spool. The broker refuses whatever the slug's assignment does not allow and records the
slug and session of every request; it never executes anything from request or comment text.
"""
from __future__ import annotations

import contextlib
import datetime
import fcntl
import hashlib
import html
import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path
from typing import Callable

import plane_api
import plane_lock
import plane_projects

VERSION = 1
RELAY_SOURCE = "homelab-iac/broker"   # external source of the items workers file (create)
FRAME = "doku-relay"                  # marks a relayed worker comment; such a comment is never an instruction
READY_LABEL = "worker:ready"
PROPOSED_LABEL, PROPOSED_DEP_LABEL = "proposed", "proposed-dep"
BLOCKED = "Blocked / Waiting for Approval"
EVENT_STATES = ("Implementation", "Review", "Waiting for CI", "Integration / Operational Verification")
MAX_LINE = 16384                      # bytes of one outbox line
MAX_TEXT = 4000                       # characters of a text field
MAX_SHORT = 200                       # characters of any other field
KEEP = 2000                           # processed ids and line hashes kept per slug or item
COMMON = ("v", "op", "slug", "item")
OPTIONAL_COMMON = ("session", "at")
# op → (required fields, optional fields).
OPS = {
    "progress": (("text",), ("ref",)),
    "evidence": (("text",), ("commit", "command", "result", "ref")),
    "blocker": (("reason",), ("decision",)),
    "clarify": (("question",), ()),
    "review-request": ((), ("text", "ref")),
    "ready-for-review": ((), ("text", "ref")),
    "ack": (("message",), ()),
    "create": (("project", "title", "context", "acceptance"), ("priority",)),
    "propose-dependency": (("blocked_by",), ("reason",)),
}
TEXT_FIELDS = ("text", "reason", "decision", "question", "context", "acceptance")
SUGGESTED_PRIORITIES = ("urgent", "high", "medium", "low", "none")
ITEM_REF = re.compile(r"^(TASK-[0-9]+|[A-Z][A-Z0-9]{1,11}-[1-9][0-9]{0,8})$")
SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
OPEN = ("planned", "in-progress", "blocked")


class Busy(RuntimeError):
    """Another broker run holds the lock."""


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def spool_root() -> Path:
    return Path(os.environ.get("PLANE_SPOOL_ROOT") or "/srv/agent-work/.plane-spool")


def mirror_root() -> Path:
    return Path(os.environ.get("PLANE_MIRROR_ROOT") or "/srv/agent-work/.plane-mirror")


# ---------------------------------------------------------------------------------------------- requests

def clean(text: str) -> str:
    """Control and format characters removed (newline and tab kept): no terminal escapes, no bidi tricks."""
    return "".join(c for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co"))


def validate(raw: str, slug: str, assignment: dict | None, config: dict, delivered: set[str]) -> tuple[dict | None, str | None]:
    """(request, None) when the line may be executed for this slug, else (None, reason)."""
    if len(raw.encode("utf-8", "replace")) > MAX_LINE:
        return None, f"line longer than {MAX_LINE} bytes"
    try:
        data = json.loads(raw)
    except ValueError:
        return None, "not JSON"
    if not isinstance(data, dict):
        return None, "not a JSON object"
    if data.get("v") != VERSION:
        return None, f"unsupported request version {data.get('v')!r} (expected {VERSION})"
    op = data.get("op")
    if op not in OPS:
        return None, f"operation {op!r} is not allowed for workers (allowed: {', '.join(OPS)})"
    required, optional = OPS[op]
    extra = sorted(set(data) - set(COMMON) - set(OPTIONAL_COMMON) - set(required) - set(optional))
    if extra:
        return None, (f"field(s) {', '.join(extra)} not allowed for {op} (workers never set state, priority, cycle, "
                      f"assignees or Git-owned fields)")
    missing = [k for k in (*COMMON, *required) if k not in data]
    if missing:
        return None, f"missing field(s) {', '.join(missing)}"
    request = {}
    for key, value in data.items():
        if key == "v":
            continue
        if key == "acceptance" and isinstance(value, list) and all(isinstance(v, str) for v in value):
            value = "\n".join(f"- {v}" for v in value)
        if not isinstance(value, str):
            return None, f"field {key} must be text"
        value = clean(value).strip()
        limit = MAX_TEXT if key in TEXT_FIELDS else MAX_SHORT
        if len(value) > limit:
            return None, f"field {key} longer than {limit} characters"
        if not value and key in (*COMMON, *required):
            return None, f"field {key} is empty"
        request[key] = value
    if request["slug"] != slug:
        return None, f"the line names slug {request['slug']!r} but is in the spool of {slug!r}"
    if assignment is None:
        return None, f"slug {slug} has no active assignment"
    if request["item"] not in assignment["refs"]:
        return None, f"item {request['item']} is not the assigned item of {slug} ({assignment['task']})"
    if op == "create":
        if request["project"] not in config["worker_projects"]:
            return None, f"project {request['project']!r} is not a worker project ({', '.join(config['worker_projects'])})"
        if request.get("priority", "none") not in SUGGESTED_PRIORITIES:
            return None, f"suggested priority {request['priority']!r} is not one of {', '.join(SUGGESTED_PRIORITIES)}"
    if op == "propose-dependency" and not ITEM_REF.match(request["blocked_by"]):
        return None, f"blocked_by {request['blocked_by']!r} is not an item reference"
    if op == "ack" and request["message"] not in delivered:
        return None, f"message {request['message']!r} was never delivered to {slug}"
    return {"op": op, **request}, None


def quoted(text: str) -> str:
    """Worker text inside the relay frame: HTML and the markers escaped, every line quoted."""
    text = html.escape(text, quote=False)
    text = re.sub(r"(?i)doku-(plane|relay)", lambda m: "doku‑" + m.group(1), text)
    return "\n".join(f"> {line}" if line else ">" for line in text.splitlines()) or ">"


def frame(request: dict, slug: str, session: str | None) -> str:
    """The fixed frame of a relayed request: it cannot imitate the lead's or the operator's markers."""
    head = (f"**Relayed worker request** ({FRAME}) · `{request['op']}` · agent `{slug}` · "
            f"session `{session or 'unknown'}` (reported `{quoted(request.get('session') or '-')[2:]}`)")
    parts = []
    for key in ("text", "reason", "decision", "question", "commit", "command", "result", "ref", "blocked_by", "title",
                "context", "acceptance", "priority", "project"):
        if request.get(key):
            parts.append(f"{key}:\n{quoted(request[key])}")
    return head + ("\n\n" + "\n\n".join(parts) if parts else "")


# ---------------------------------------------------------------------------------------------- assignments

def sessions_of(rows: list[dict]) -> dict[str, dict]:
    """name → {status, id} from `agent-worker.sh list` (an active row wins over older ones)."""
    out: dict[str, dict] = {}
    for row in rows:
        name = row.get("name")
        if not name:
            continue
        status = row.get("status") or ("busy" if row.get("state") == "working" else "waiting" if row.get("waitingFor") else "idle")
        if (out.get(name) or {}).get("status") not in ("busy", "waiting"):
            out[name] = {"status": status, "id": row.get("sessionId")}
    return out


def assignments(tasks: list[dict], sessions: dict[str, dict], config: dict) -> tuple[dict[str, dict], list[str]]:
    """slug → assignment for every open program task delegated to a slug that has a worker session; and warnings.
    A slug named by two open tasks gets no assignment (nothing is relayed until the lead resolves it)."""
    found: dict[str, list[dict]] = {}
    for task in tasks:
        prog = task.get("program")
        agent = prog.get("agent") if isinstance(prog, dict) else None
        if not isinstance(agent, str) or agent == "lead" or not SLUG.match(agent) or task.get("status") not in OPEN:
            continue
        found.setdefault(agent, []).append(task)
    out, warnings = {}, []
    for slug, owned in sorted(found.items()):
        if len(owned) > 1:
            warnings.append(f"slug {slug} is the agent of {', '.join(t['id'] for t in owned)}: no assignment")
            continue
        if slug not in sessions:
            continue
        task = owned[0]
        project = config["program"]
        if task.get("plane"):
            try:
                project = plane_projects.parse_ref(task["plane"], config)[0]
            except plane_projects.ConfigError as error:
                warnings.append(f"{task['id']}: {error}")
                continue
        refs = {task["id"]} | ({task["plane"]} if task.get("plane") else set())
        out[slug] = {"slug": slug, "task": task["id"], "refs": sorted(refs), "project": project,
                     "session": sessions[slug].get("id"), "session_status": sessions[slug]["status"],
                     "branch": task["program"].get("branch"), "repo": task["program"].get("repo")}
    return out, warnings


# ---------------------------------------------------------------------------------------------- files

def write_shared(path: Path, text: str, mode: int = 0o640) -> None:
    """Atomic write of a file the workers read (group-readable, never writable by them)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False, prefix=f".{path.name}.")
    try:
        with handle:
            handle.write(text)
        os.chmod(handle.name, mode)
        os.replace(handle.name, path)
    except BaseException:
        Path(handle.name).unlink(missing_ok=True)
        raise


def append_shared(path: Path, entry: dict) -> None:
    new = not path.exists()
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
    if new:
        os.chmod(path, 0o640)


def jsonl(rows: list[dict]) -> str:
    return "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows)


@contextlib.contextmanager
def lock(state: Path):
    """The writer lock (plane_lock.py, shared with the events and the reconciliation), without waiting: when another
    writer holds it the run refuses (Busy) and the timer's next run, or the next event, catches up."""
    state.mkdir(parents=True, exist_ok=True)
    try:
        with plane_lock.writer(wait=0):
            yield
    except plane_lock.Busy as error:
        raise Busy(str(error)) from None


def read_cursors(state: Path) -> dict:
    path = state / "cursors.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    for key in ("outbox", "seen", "comments", "delivered", "acked", "answers"):
        data.setdefault(key, {})
    return data


def new_lines(path: Path, offset: int) -> tuple[list[tuple[int, str]], int]:
    """Complete lines after offset as (end offset, line); a partial last line waits for the next run. A file
    shorter than the offset was replaced: it is read again from the start (line hashes prevent a second relay)."""
    if not path.exists():
        return [], 0
    data = path.read_bytes()
    if len(data) < offset:
        offset = 0
    out, position = [], offset
    while True:
        end = data.find(b"\n", position)
        if end == -1:
            break
        out.append((end + 1, data[position:end].decode("utf-8", "replace")))
        position = end + 1
    return out, offset


# ---------------------------------------------------------------------------------------------- execution

def execute(base, request: dict, assignment: dict, key: str, source: str, *, apply: bool) -> dict:
    """Run one accepted request in Plane (guarded events only). Unreachable propagates: the line stays pending."""
    op, slug = request["op"], assignment["slug"]
    session = plane_api.project(base, assignment["project"])
    task = assignment["task"]
    comment = frame(request, slug, assignment.get("session"))

    def event(to_state=None, expect=None, add=(), remove=(), text=comment, event_key=key):
        return plane_api.transition(session, source, task, to_state=to_state, expect_states=expect, add_labels=add,
                                    remove_labels=remove, comment=text, event_key=event_key, dry_run=not apply)

    if op == "blocker":
        result = event(BLOCKED, list(EVENT_STATES), remove=(READY_LABEL,))
        if result["status"] == "conflict":  # not in an event state: the report is recorded, the state is the lead's
            result = {**event(event_key=key + "/comment"), "note": f"state kept ({result['detail']})"}
        return result
    if op == "ready-for-review":
        # Shown as "worker reports ready"; the state moves to Review only through `plane-task.py review` after the
        # lead's verification.
        return event(add=(READY_LABEL,))
    if op == "propose-dependency":
        return event(add=(PROPOSED_DEP_LABEL,))
    if op == "create":
        target = plane_api.project(base, request["project"])
        description = (f"<p>Filed by agent <code>{html.escape(slug)}</code> while working on {html.escape(task)} "
                       f"({FRAME}); suggested priority {html.escape(request.get('priority', 'none'))}. Proposed: the "
                       f"lead triages it.</p><h3>Context</h3><pre>{html.escape(request['context'])}</pre>"
                       f"<h3>Acceptance criteria</h3><pre>{html.escape(request['acceptance'])}</pre>")
        created = plane_api.create_item(target, name=request["title"], description_html=description, state="Backlog",
                                        labels=[PROPOSED_LABEL], source=RELAY_SOURCE, key=key, apply=apply)
        note = None
        if apply and created.get("id"):
            assigned = plane_api.item_by_external_id(session, source, task)
            try:
                if assigned:
                    plane_api.relate(target, created["id"], "relates_to", [assigned["id"]])
            except plane_api.PlaneFailure as error:  # a cross-project relation Plane refuses: the comment links them
                note = f"relation not created: {error}"
        result = event(text=comment + f"\n\nFiled as {created.get('ref') or '(dry run)'} (label `{PROPOSED_LABEL}`).",
                       event_key=key + "/comment")
        return {**result, "created": created.get("ref"), "note": note}
    return event()  # progress, evidence, clarify, review-request: a comment


# ---------------------------------------------------------------------------------------------- messages

def text_of(markup: str) -> str:
    return clean(html.unescape(re.sub(r"<[^>]+>", " ", markup or ""))).strip()


def message_of(comment: dict, members: dict[str, str], trusted: list[str], ref: str) -> dict:
    """A comment as an inbox message. An instruction only if a trusted member wrote it and it is not relayed
    (the caller reads only the worker's own assigned item)."""
    author = members.get(comment["author_id"])
    relayed = FRAME in (comment["html"] or "")
    return {"id": f"c:{comment['id']}", "kind": "message", "item": ref, "author": author or "not a member",
            "instruction": bool(author) and author in trusted and not relayed, "relayed": relayed,
            "at": comment["created_at"], "text": text_of(comment["html"])[:MAX_TEXT]}


# ---------------------------------------------------------------------------------------------- task files

def section(text: str, title: str) -> str:
    found = re.search(rf"^## {re.escape(title)}[ \t]*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return found.group(1).strip() if found else ""


def item_file(root: Path, task: dict, statuses: dict[str, str], assignment: dict, plane_item: dict | None,
              states: dict[str, str]) -> dict:
    path = next(iter(sorted((root / "tasks").glob(f"{task['id']}-*.md"))), None)
    body = path.read_text(encoding="utf-8") if path else ""
    references = {k: task[k] for k in sorted(task) if (k.startswith("related") or k == "source_paths") and task[k]}
    return {
        "slug": assignment["slug"], "task": task["id"], "plane": task.get("plane"), "title": task.get("title"),
        "summary": task.get("summary"), "repo": assignment.get("repo"), "branch": assignment.get("branch"),
        "item": ({k: plane_item.get(k) for k in ("id", "ref", "sequence_id", "state", "priority")} if plane_item else None),
        "acceptance_criteria": section(body, "Acceptance criteria"),
        "verification": section(body, "Verification"),
        "verification_commands": task.get("verification_commands") or [],
        "references": references,
        "dependencies": [{"id": str(d), "status": statuses.get(str(d)), "state": states.get(str(d))}
                         for d in task.get("depends_on") or []],
        "task_file": path.relative_to(root).as_posix() if path else None,
    }


# ---------------------------------------------------------------------------------------------- run

def run(root: Path, tasks: list[dict], rows: list[dict], *, state: Path, connect: Callable, apply: bool = True,
        source: str = "homelab-iac/tasks", config: dict | None = None) -> dict:
    """One broker run; takes the lock (Busy when another run holds it). `connect()` returns the program project's
    session or raises plane_api.Unreachable/PlaneFailure: without Plane, requests stay pending in order and the
    Git part of the mirror (assignment files) is still written. A dry run reads and validates, writes nothing."""
    config = config or plane_projects.load()
    spool, mirror = spool_root(), mirror_root()
    report = {"at": now(), "mode": "apply" if apply else "dry-run", "plane": "ok", "relayed": [], "rejected": [],
              "delivered": 0, "pending": 0, "warnings": [], "assignments": {}}
    with lock(state):
        cursors = read_cursors(state)
        current, report["warnings"] = assignments(tasks, sessions_of(rows), config)
        report["assignments"] = {slug: a["task"] for slug, a in current.items()}
        base = None
        try:
            base = connect()
        except (plane_api.Unreachable, plane_api.PlaneFailure) as error:
            report["plane"] = f"unavailable: {error}"
        slugs = sorted(p.name for p in spool.iterdir() if p.is_dir() and SLUG.match(p.name)) if spool.is_dir() else []
        for slug in slugs:
            base = relay(spool / slug, slug, current.get(slug), cursors, config, base, source, report, apply=apply)
        base, plane_items, comments_of = deliver(current, cursors, config, base, source, report, apply=apply)
        if apply:
            for slug in slugs:
                acked = set(cursors["acked"].get(slug, []))
                waiting = [m for m in cursors["delivered"].get(slug, {}).values() if m["id"] not in acked]
                write_shared(spool / slug / "inbox.jsonl", jsonl(sorted(waiting, key=lambda m: (m["at"], m["id"]))))
            if mirror.is_dir():  # created by agent-worker.sh prepare; never created here
                export(root, tasks, current, plane_items, comments_of, base, config, report, mirror)
            else:
                report["warnings"].append(f"{mirror} does not exist (agent-worker.sh prepare creates it): no mirror written")
            write_shared(state / "cursors.json", json.dumps(cursors, indent=1, sort_keys=True) + "\n", 0o600)
    return report


def relay(directory: Path, slug: str, assignment: dict | None, cursors: dict, config: dict, base, source: str,
          report: dict, *, apply: bool):
    """Process one slug's new outbox lines in order; returns the session (None once Plane is unavailable)."""
    delivered = cursors["delivered"].setdefault(slug, {})
    seen = cursors["seen"].setdefault(slug, [])
    lines, offset = new_lines(directory / "outbox.jsonl", cursors["outbox"].get(slug, 0))
    for n, (end, raw) in enumerate(lines):
        digest = hashlib.sha256(f"{slug}\n{raw}".encode()).hexdigest()[:24]
        if not raw.strip() or digest in seen:
            offset = end
            continue
        request, reason = validate(raw, slug, assignment, config, set(delivered))
        entry = {"at": now(), "slug": slug, "line": digest}
        result = None
        if reason is None and request["op"] == "ack":
            acked = cursors["acked"].setdefault(slug, [])
            if apply and request["message"] not in acked:
                acked.append(request["message"])
            result = {"status": "acknowledged"}
        elif reason is None:
            if base is None:
                report["pending"] += len(lines) - n
                break  # Plane is needed: this line and the rest wait, in order
            try:
                result = execute(base, request, assignment, f"relay/{slug}/{digest[:16]}", source, apply=apply)
            except plane_api.Unreachable as error:
                report["plane"] = f"unavailable: {error}"
                report["pending"] += len(lines) - n
                base = None
                break
            except plane_api.PlaneFailure as error:
                reason = f"Plane refused: {error}"
        if reason is not None:
            shown = clean(raw)[:2000]
            if apply:
                append_shared(directory / "rejected.jsonl", {**entry, "reason": reason, "request": shown})
                delivered[f"r:{digest}"] = {"id": f"r:{digest}", "kind": "rejected", "at": entry["at"],
                                            "reason": reason, "request": shown[:500]}
            report["rejected"].append({"slug": slug, "reason": reason})
        else:
            if apply:
                append_shared(directory / "relayed.jsonl", {
                    **entry, "op": request["op"], "item": request["item"], "task": assignment["task"],
                    "session": assignment.get("session"), "reported_session": request.get("session"),
                    "status": result.get("status"), "detail": result.get("detail"), "created": result.get("created"),
                    "note": result.get("note")})
            report["relayed"].append({"slug": slug, "op": request["op"], "status": result.get("status")})
        if apply:
            seen.append(digest)
            del seen[:-KEEP]
        offset = end
    if apply:
        cursors["outbox"][slug] = offset
    return base


def deliver(current: dict, cursors: dict, config: dict, base, source: str, report: dict, *, apply: bool):
    """New comments on the assigned items into the inboxes (relayed worker comments are not delivered)."""
    plane_items, comments_of = {}, {}
    if base is None:
        return base, plane_items, comments_of
    try:
        members = plane_api.members(base)
        for slug, assignment in sorted(current.items()):
            session = plane_api.project(base, assignment["project"])
            item = plane_api.item_by_external_id(session, source, assignment["task"])
            if item is None:
                report["warnings"].append(f"{assignment['task']}: no Plane item yet (run the reconciliation)")
                continue
            plane_items[slug] = item
            if apply and item.get("state") != BLOCKED:
                cursors["answers"].pop(assignment["task"], None)
            listed = plane_api.comments(session, item["id"])
            comments_of[slug] = [message_of(c, members, config["trusted_authors"], assignment["task"]) for c in listed]
            cursor = cursors["comments"].setdefault(item["id"], {"last_id": None, "last_time": None, "processed": []})
            delivered = cursors["delivered"].setdefault(slug, {})
            for comment, message in zip(listed, comments_of[slug]):
                if comment["id"] in cursor["processed"]:
                    continue
                if not message["relayed"]:
                    report["delivered"] += 1
                if not apply:
                    continue
                cursor["processed"].append(comment["id"])
                del cursor["processed"][:-KEEP]
                cursor["last_id"], cursor["last_time"] = comment["id"], comment["created_at"]
                if message["relayed"]:
                    continue  # the worker's own reports are not messages to it
                delivered[message["id"]] = message
                if message["instruction"] and item.get("state") == BLOCKED:
                    cursors["answers"][assignment["task"]] = message["at"]
    except (plane_api.Unreachable, plane_api.PlaneFailure) as error:
        report["plane"] = f"unavailable: {error}"
        base = None
    return base, plane_items, comments_of


def export(root: Path, tasks: list[dict], current: dict, plane_items: dict, comments_of: dict, base, config: dict,
           report: dict, mirror: Path) -> None:
    """The read-only mirror (group-readable, regenerated each run, with timestamps)."""
    stamp = report["at"]
    statuses = {t["id"]: t.get("status") for t in tasks}
    states: dict[str, str] = {}
    projects = []
    if base is not None:
        try:
            for ident, spec in sorted(config["projects"].items()):
                try:
                    session = plane_api.project(base, ident)
                except plane_api.PlaneFailure:
                    continue  # not created yet
                rows = []
                for item in plane_api.work_items(session):
                    if item.get("external_id"):
                        states[item["external_id"]] = item["state"]
                    if item["archived"] or item["state"] in ("Done", "Cancelled"):
                        continue
                    rows.append({**{k: item[k] for k in ("ref", "external_id", "title", "state", "priority", "labels")},
                                 "relations": plane_api.relations(session, item["id"])})
                write_shared(mirror / "projects" / f"{ident}.json", json.dumps(
                    {"generated_at": stamp, "project": ident, "name": spec["name"], "items": rows},
                    indent=1, ensure_ascii=False) + "\n")
                projects.append(ident)
        except (plane_api.Unreachable, plane_api.PlaneFailure) as error:
            report["plane"] = f"unavailable during the export: {error}"
    by_id = {t["id"]: t for t in tasks}
    names = set()
    for slug, assignment in current.items():
        data = item_file(root, by_id[assignment["task"]], statuses, assignment, plane_items.get(slug), states)
        write_shared(mirror / "assignments" / f"{slug}.json",
                     json.dumps({"generated_at": stamp, **data}, indent=1, ensure_ascii=False) + "\n")
        if slug in comments_of:
            write_shared(mirror / "items" / f"{assignment['task']}.json", json.dumps(
                {"generated_at": stamp, "item": assignment["task"], "comments": comments_of[slug]},
                indent=1, ensure_ascii=False) + "\n")
        names.add(f"{slug}.json")
    if (mirror / "assignments").is_dir():
        for stale in (mirror / "assignments").glob("*.json"):
            if stale.name not in names:
                stale.unlink()
    write_shared(mirror / "generated.json", json.dumps(
        {"generated_at": stamp, "plane": report["plane"], "projects": projects,
         "assignments": {s: a["task"] for s, a in sorted(current.items())}}, indent=1) + "\n")
