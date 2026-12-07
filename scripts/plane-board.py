#!/usr/bin/env python3
"""The Plane board against the worker sessions (TASK-056, docs/guides/plane.md "Board").

First runs the worker broker (plane_broker.py: relays the worker outboxes, delivers messages, exports the mirror;
--no-broker skips it; a broker run already in progress is a note). Then reads every program item (external source
homelab-iac/tasks, in the program project and, for promoted tasks, in their own projects) through the doku-plane
SDK and the real worker sessions (`scripts/agent-worker.sh list`), and reports:
- ready work, in the SDK's assignment order (priority, active cycle, task id);
- in-flight work with its agent and the agent's session status, and the items whose worker reports ready
  (label worker:ready: the lead verifies, then `plane-task.py review`);
- unblocked items: Blocked items a trusted author answered after they were blocked (a `message` event or a
  person's comment, never the lead's other event comments), or, under git ownership, that Git no longer blocks;
- drift: an item in Implementation without a busy session, an `agent:` label without a live session, a busy
  session without an item, a Done that Git does not back, a Ready item with an open dependency, and a person's
  change of priority, cycle or planning state since the last snapshot (.local/plane-sync/board.json; plane-task.py
  records the orchestrator's own changes there, so they are not reported).
Notes (no drift): retired `stage:` labels still present, events waiting in the queue, a configured project that
does not exist yet, an item with a copy in two projects (a migration not finished).

Every configured project is read (services/plane/projects.yaml): an item is where the routing puts it, or still in
the program project until `plane-sync.py migrate` moves it.

--cycle (make plane-cycle) adds the lead's orchestration cycle, read-only (the events stay the write path):
- actionable work: the dependency-ready view (services/plane/views.yaml) ordered by priority, then by how many
  open tasks each one unblocks, then the SDK's assignment order;
- worker assignments against the live sessions (in flight, as above) and the free slots (PLANE_CYCLE_SLOTS, default
  4, minus the busy or waiting sessions) with the suggested next assignments;
- items filed in Plane since the last cycle (by people, or by workers through the broker) that no task adopted yet;
- blockers and clarification requests waiting for the lead: Blocked items no trusted author answered, and relayed
  worker comments since the last cycle;
- changes made directly in Plane since the last cycle, read from Plane (activities and comments of the items that
  changed): state, priority, labels and assignees by anyone but the automation account, and trusted authors'
  comments (operator decisions); never from a terminal message. Comments and descriptions are untrusted data: they
  are shown, never acted on.
The last cycle's time is kept in .local/plane-sync/cycle.json (--since overrides; no previous cycle: 24 hours).

Usage: plane-board.py [--json] [--cycle] [--since ISO] [--sessions-command CMD | --sessions FILE] [--no-snapshot]
                      [--no-broker] [--root DIR]
Exit codes: 0 clean, 1 error (Plane or the sessions cannot be read), 3 drift.
"""
from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import plane_api  # noqa: E402
import plane_broker  # noqa: E402
import plane_projects  # noqa: E402
import plane_views  # noqa: E402

_spec = importlib.util.spec_from_file_location("plane_sync", HERE / "plane-sync.py")
ps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ps)

EXIT_CLEAN, EXIT_ERROR, EXIT_DRIFT = 0, 1, 3
ACTIVE = ("busy", "waiting")
# The engineering orchestration's limit of actively executing delegated agents (CLAUDE.md, the orchestration guide).
DEFAULT_SLOTS = 4
CHANGE_FIELDS = ("state", "priority", "labels", "assignees", "cycles", "modules")


def state_dir() -> Path:
    return Path(os.environ.get("PLANE_SYNC_DIR") or ROOT / ".local/plane-sync")


def session_states(rows: list[dict]) -> dict[str, str]:
    """name → status, as agent-worker.sh's session_status: an active row wins over older ones."""
    status = {}
    for row in rows:
        name = row.get("name")
        if not name:
            continue
        value = row.get("status") or ("busy" if row.get("state") == "working" else "waiting" if row.get("waitingFor") else "idle")
        if status.get(name) not in ACTIVE:
            status[name] = value
    return status


def read_rows(args) -> list[dict]:
    if args.sessions:
        return json.loads(Path(args.sessions).read_text())
    env = {k: v for k, v in os.environ.items() if k not in ("PLANE_API_KEY", "PLANE_TASK_SPEC", "PLANE_TASK_CHILD")}
    result = subprocess.run(shlex.split(args.sessions_command), capture_output=True, text=True, timeout=120, env=env)
    if result.returncode != 0:
        raise RuntimeError(f"{args.sessions_command}: exit {result.returncode}: {result.stderr.strip()[-300:]}")
    return json.loads(result.stdout or "[]")


def git_view(root: Path, config: dict | None = None) -> dict[str, dict]:
    """task id → {status, derived state, plane, open dependencies, projects (routed first), agent, unblocks} for the
    program tasks."""
    statuses, tasks = {}, {}
    for path in sorted((root / "tasks").glob("TASK-*.md")):
        meta = ps.program_board.frontmatter(path)
        if isinstance(meta, dict) and isinstance(meta.get("id"), str):
            statuses[meta["id"]] = meta.get("status")
            if isinstance(meta.get("program"), dict):
                tasks[meta["id"]] = meta
    view = {}
    for tid, meta in tasks.items():
        try:
            derived = ps.state_of(meta, statuses)
        except ps.MappingError:
            derived = None
        try:
            projects = plane_projects.task_projects(meta, config) if config else []
        except plane_projects.ConfigError:
            projects = [config["program"]] if config else []
        view[tid] = {"status": meta.get("status"), "derived": derived, "plane": meta.get("plane"), "projects": projects,
                     "agent": meta["program"].get("agent"), "repo": meta["program"].get("repo"),
                     "open_dependencies": sorted(str(d) for d in meta.get("depends_on") or [] if statuses.get(str(d)) != "completed")}
    for tid, meta in tasks.items():  # how many open tasks wait for this one
        if statuses.get(tid) != "completed":
            for dep in meta.get("depends_on") or []:
                if str(dep) in view:
                    view[str(dep)]["unblocks"] = view[str(dep)].get("unblocks", 0) + 1
    return view


def read_boards(session, config: dict, source: str, git: dict[str, dict]) -> tuple[list[dict], dict, list[dict]]:
    """Every configured project's board: (entries with `project`, external id → the project's session, notes). An
    item with copies in two projects keeps the routed one (the other is a migration not finished, a note)."""
    entries, where, notes = {}, {}, []
    order = [config["program"]] + sorted(p for p in config["projects"] if p != config["program"])
    ours = plane_api.owned_projects(session, config)
    for ident in order:
        if ident not in ours:  # missing, or a configured identifier that is not ours (plane_projects.owned)
            notes.append({"kind": "missing_project", "project": ident,
                          "fix": "make plane-sync-apply creates it (or reports the conflict)"})
            continue
        try:
            here = plane_api.project(session, ident)
        except plane_api.PlaneFailure:
            notes.append({"kind": "missing_project", "project": ident, "fix": "make plane-sync-apply creates it"})
            continue
        for entry in plane_api.read_board(here, source, ready_state=ps.READY):
            entry = {**entry, "project": ident}
            tid = entry["external_id"]
            if tid in entries:
                routed = ((git.get(tid) or {}).get("projects") or [None])[0]
                notes.append({"kind": "two_copies", "task": tid, "projects": sorted([entries[tid]["project"], ident]),
                              "fix": "make plane-migrate-apply"})
                if ident != routed:
                    continue
            entries[tid] = entry
            where[tid] = here
    return [entries[k] for k in sorted(entries)], where, notes


def agents_of(item: dict) -> list[str]:
    return sorted(lb.split(":", 1)[1] for lb in item["labels"] if lb.startswith("agent:"))


def schedule_ownership() -> str:
    """The ownership the scheduled reconciliation runs under (windmill/f/plane/reconcile_every_15min.schedule.yaml)."""
    path = ROOT / "windmill/f/plane/reconcile_every_15min.schedule.yaml"
    try:
        value = (yaml.safe_load(path.read_text()) or {}).get("args", {}).get("ownership")
    except (OSError, yaml.YAMLError):
        value = None
    return value if value in ("git", "plane") else "plane"


def analyse(board: list[dict], sessions: dict[str, str], git: dict[str, dict], snapshot: dict | None,
            evidence: dict[str, dict] | None = None, ownership: str = "plane") -> dict:
    """`evidence`: task → {blocked_at, answered_at} for the Blocked items (plane_api.block_evidence). An item is
    unblocked only when a trusted `message` or person's comment came after the blocking (answered_at), or, under
    git ownership, Git no longer blocks it; under plane ownership Git's state does not count."""
    drift, notes, in_flight, worker_ready, unblocked = [], [], [], [], []

    def add(kind, item=None, **extra):
        drift.append({"kind": kind, **({"task": item} if item else {}), **extra})

    labelled = set()
    for item in board:
        tid, agents = item["external_id"], agents_of(item)
        labelled.update(agents)
        if agents or item["state"] in ps.EVENT_STATES:
            in_flight.append({"task": tid, "state": item["state"], "agents": [{"agent": a, "session": sessions.get(a, "none")} for a in agents]})
        if item["state"] == ps.IMPLEMENTATION and not any(sessions.get(a) == "busy" for a in agents):
            add("implementation_without_busy_session", tid, agents=agents)
        for agent in agents:
            if sessions.get(agent) not in ACTIVE + ("idle",):
                add("agent_label_without_session", tid, agent=agent)
        info = git.get(tid)
        if plane_broker.READY_LABEL in item["labels"]:
            worker_ready.append({"task": tid, "state": item["state"], "agents": agents})
        if item["state"] == ps.BLOCKED:
            found = (evidence or {}).get(tid) or {}
            if found.get("answered_at"):
                unblocked.append({"task": tid, "why": "answered", "at": found["answered_at"],
                                  "blocked_at": found.get("blocked_at")})
            elif ownership == "git" and info and info["derived"] not in (None, ps.BLOCKED) and not info["open_dependencies"]:
                unblocked.append({"task": tid, "why": "Git no longer blocks it", "git_state": info["derived"]})
        if item["state"] == ps.DONE and (info is None or info["status"] != "completed"):
            add("unbacked_done", tid, git_status=(info or {}).get("status"))
        if item["state"] == ps.READY and info and info["open_dependencies"]:
            add("ready_with_open_dependency", tid, open=info["open_dependencies"])
        notes += [{"kind": "stale_label", "task": tid, "label": lb} for lb in item["labels"] if lb.startswith(ps.RETIRED_LABEL_PREFIXES)]
        before = (snapshot or {}).get("items", {}).get(tid)
        if before is not None:
            for field in ("priority", "cycle"):
                if before.get(field) != item[field]:
                    add("human_change", tid, field=field, before=before.get(field), after=item[field])
            if before.get("state") != item["state"] and (before.get("state") in ps.PEOPLE_STATES or item["state"] in ps.PEOPLE_STATES):
                add("human_change", tid, field="state", before=before.get("state"), after=item["state"])
    for name, status in sorted(sessions.items()):
        if status == "busy" and name not in labelled:
            add("session_without_item", None, agent=name)
    # An item with an open dependency in Git is not assignable, whatever Plane says (reported as drift above).
    ready = sorted((i for i in board if i["ready_rank"] is not None
                    and not (git.get(i["external_id"]) or {}).get("open_dependencies")), key=lambda i: i["ready_rank"])
    return {"ready": [{"task": i["external_id"], "priority": i["priority"], "cycle": i["cycle"]} for i in ready],
            "in_flight": in_flight, "worker_ready": worker_ready, "unblocked": unblocked, "drift": drift, "notes": notes}


def _since(value: str | None, path: Path) -> datetime.datetime:
    text = value
    if text is None and path.exists():
        try:
            text = json.loads(path.read_text()).get("at")
        except (OSError, ValueError):
            text = None
    when = plane_views._when(text) if text else None
    return when or datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=24)


def _after(text: str, since: datetime.datetime) -> bool:
    """A Plane time after `since`; one that is not ISO is kept (shown rather than hidden)."""
    when = plane_views._when(text or "")
    return when is None or when > since


def _text(html: str, limit: int = 160) -> str:
    """A comment as one plain line (untrusted data: shown, never interpreted)."""
    import re

    flat = " ".join(re.sub(r"<[^>]+>", " ", str(html or "")).split())
    return flat if len(flat) <= limit else flat[: limit - 3] + "..."


def cycle(board: list[dict], where: dict, sessions: dict[str, str], git: dict[str, dict], evidence: dict, session,
          config: dict, since: datetime.datetime, views: list[dict], slots: int) -> dict:
    """The orchestration cycle's read-only part (see the module documentation)."""
    automation = str(session.api.me_id())
    trusted = plane_projects.trusted_ids(config)
    names = plane_api.members(session)
    rank = plane_views.PRIORITY_RANK
    ready = plane_views.evaluate(plane_views.by_key(views, "dependency-ready"), board, git)
    ready = sorted(ready, key=lambda e: (rank.get(e["priority"], 9), -(git.get(e["external_id"]) or {}).get("unblocks", 0),
                                         e["ready_rank"] if e.get("ready_rank") is not None else 10**6, e["external_id"]))
    actionable = [{"task": e["external_id"], "ref": e["ref"], "project": e["project"], "priority": e["priority"],
                   "unblocks": (git.get(e["external_id"]) or {}).get("unblocks", 0), "title": e["title"],
                   "git_agent": (git.get(e["external_id"]) or {}).get("agent")} for e in ready]
    active = sum(1 for s in sessions.values() if s in ACTIVE)
    free = max(slots - active, 0)
    suggested = [a for a in actionable if a["git_agent"] in (None, "", "none")][:free]
    blocked = [{"task": e["external_id"], "ref": e["ref"], "blocked_at": (evidence.get(e["external_id"]) or {}).get("blocked_at")}
               for e in board if e["state"] == ps.BLOCKED and not (evidence.get(e["external_id"]) or {}).get("answered_at")]
    changes, decisions, worker_notes = [], [], []
    for entry in board:
        if not _after(entry.get("updated_at"), since):
            continue
        here, tid = where[entry["external_id"]], entry["external_id"]
        for row in plane_api.activities(here, entry["id"]):
            if row["field"] in CHANGE_FIELDS and row["actor"] != automation and _after(row["created_at"], since):
                changes.append({"task": tid, "ref": entry["ref"], "field": row["field"], "from": row["old_value"],
                                "to": row["new_value"], "by": names.get(row["actor"], row["actor"]),
                                "trusted": row["actor"] in trusted, "at": row["created_at"]})
        for row in plane_api.comments(here, entry["id"]):
            if not _after(row["created_at"], since):
                continue
            if str(row.get("external_id") or "").startswith(plane_api.RELAY_PREFIX):
                worker = str(row["external_id"]).split(":")[1] if row["external_id"].count(":") >= 2 else "?"
                worker_notes.append({"task": tid, "ref": entry["ref"], "worker": worker, "text": _text(row["html"])})
            elif not row.get("external_source") and row["author_id"] in trusted and row["author_id"] != automation:
                # a person's decision: the automation account's own comments are never an operator decision
                decisions.append({"task": tid, "ref": entry["ref"], "by": names.get(row["author_id"], row["author_id"]),
                                  "at": row["created_at"], "text": _text(row["html"])})
    filed = []
    for ident in sorted(set(plane_api.owned_projects(session, config))):
        try:
            here = plane_api.project(session, ident)
        except plane_api.PlaneFailure:
            continue
        for item in plane_api.work_items(here):
            if item.get("external_source") in (ps.SOURCE, ps.RETIRED_SOURCE) or not _after(item.get("created_at"), since):
                continue
            author = item.get("created_by") or ""
            filed.append({"ref": item["ref"], "project": ident, "title": _text(item["title"], 120),
                          "by": "a worker, through the broker" if author == automation else names.get(author, author or "?"),
                          "promote": f"scripts/plane-task.py promote {item['ref']}"})
    return {"since": since.isoformat(timespec="seconds"), "actionable": actionable, "slots": slots, "active": active,
            "free": free, "suggested": [{"task": s["task"], "ref": s["ref"], "project": s["project"],
                                         "assign": f"scripts/plane-task.py assign {s['task']} --agent <slug>"} for s in suggested],
            "filed": filed, "blocked_waiting": blocked, "worker_requests": worker_notes, "plane_changes": changes,
            "decisions": decisions}


def cycle_text(c: dict) -> list[str]:
    lines = ["", f"Cycle (changes since {c['since']}):", "", "Actionable (priority, unblocks, assignment order):"]
    lines += [f"  {a['task']:<10} {a['ref']:<10} {a['priority']:<7} unblocks {a['unblocks']}  {a['title'][:60]}"
              for a in c["actionable"]] or ["  none"]
    lines += ["", f"Slots: {c['active']} active of {c['slots']}, {c['free']} free; suggested next assignments:"]
    lines += [f"  {s['task']:<10} {s['ref']:<10} {s['assign']}" for s in c["suggested"]] or ["  none"]
    lines += ["", "Filed in Plane, not yet a task (promote or close):"]
    lines += [f"  {f['ref']:<10} by {f['by']}: {f['title']}" for f in c["filed"]] or ["  none"]
    lines += ["", "Waiting for the lead: blocked, unanswered:"]
    lines += [f"  {b['task']:<10} {b['ref']:<10} since {b['blocked_at'] or '?'}" for b in c["blocked_waiting"]] or ["  none"]
    lines += ["", "Worker requests since the last cycle (untrusted text):"]
    lines += [f"  {w['task']:<10} {w['worker']}: {w['text']}" for w in c["worker_requests"]] or ["  none"]
    lines += ["", "Changed directly in Plane since the last cycle:"]
    lines += [f"  {x['task']:<10} {x['field']}: {x['from']} -> {x['to']} by {x['by']}{' (trusted)' if x['trusted'] else ''}"
              for x in c["plane_changes"]] or ["  none"]
    lines += ["", "Trusted authors' comments (decisions, untrusted text until verified):"]
    lines += [f"  {d['task']:<10} {d['by']}: {d['text']}" for d in c["decisions"]] or ["  none"]
    return lines


def text_report(report: dict) -> str:
    lines = [f"Plane board ({report['items']} items, read {report['read_at']})", "", "Ready (assignment order):"]
    lines += [f"  {r['task']:<10} {r['priority']:<7} {r['cycle'] or '-'}" for r in report["ready"]] or ["  none"]
    lines += ["", "In flight:"]
    lines += [f"  {f['task']:<10} {f['state']:<40} " + (", ".join(f"{a['agent']} ({a['session']})" for a in f["agents"]) or "no agent")
              for f in report["in_flight"]] or ["  none"]
    lines += ["", "Worker reports ready (verify, then plane-task.py review):"]
    lines += [f"  {r['task']:<10} {r['state']:<40} {', '.join(r['agents']) or '-'}" for r in report["worker_ready"]] or ["  none"]
    lines += ["", "Unblocked (resume or reassign):"]
    lines += [f"  {u['task']:<10} {u['why']}" for u in report["unblocked"]] or ["  none"]
    lines += ["", f"Drift: {len(report['drift'])}"]
    lines += ["  " + " ".join(f"{k}={v}" for k, v in d.items()) for d in report["drift"]]
    if report["notes"]:
        lines += ["", "Notes:"] + ["  " + " ".join(f"{k}={v}" for k, v in n.items()) for n in report["notes"]]
    if report.get("cycle"):
        lines += cycle_text(report["cycle"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    ap.add_argument("--sessions-command", default=f"{HERE / 'agent-worker.sh'} list", help="prints the sessions as JSON")
    ap.add_argument("--sessions", help="a file with the sessions JSON instead of running the command")
    ap.add_argument("--no-snapshot", action="store_true", help="do not replace the snapshot after reading")
    ap.add_argument("--no-broker", action="store_true", help="do not run the worker broker first")
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--ownership", choices=("git", "plane"), default=schedule_ownership(),
                    help="whose Blocked state counts (default: the committed Windmill schedule's ownership)")
    ap.add_argument("--cycle", action="store_true", help="add the orchestration cycle (make plane-cycle)")
    ap.add_argument("--since", help="ISO time of the last cycle (default: .local/plane-sync/cycle.json, else 24 hours)")
    args = ap.parse_args(argv)
    try:
        rows = read_rows(args)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"plane-board: the worker sessions cannot be read: {error}", file=sys.stderr)
        return EXIT_ERROR
    sessions = session_states(rows)
    try:
        config = plane_projects.load()
        views = plane_views.load() if args.cycle else []
    except (plane_projects.ConfigError, plane_views.ViewError) as error:
        print(f"plane-board: {error}", file=sys.stderr)
        return EXIT_ERROR
    git = git_view(args.root, config)
    connect = lambda: plane_api.connect(ps.PLANE_URL, ps.PLANE_WORKSPACE, ps.PLANE_PROJECT)  # noqa: E731
    broker_note = None
    if not args.no_broker and os.path.lexists(plane_broker.relay_root()):
        try:
            done = plane_broker.run(args.root, ps.program_board.load(args.root), rows, state=state_dir(), connect=connect,
                                    source=ps.SOURCE)
            broker_note = {"kind": "broker", "relayed": len(done["relayed"]), "rejected": len(done["rejected"]),
                           "delivered": done["delivered"], "pending": done["pending"], "plane": done["plane"]}
            if done["aborted"]:
                broker_note["aborted"] = done["aborted"]
            if done["failure"]:
                broker_note["failure"] = done["failure"]
        except plane_broker.Busy:
            broker_note = {"kind": "broker", "skipped": "another broker run holds the lock"}
        except plane_broker.Disabled as error:
            broker_note = {"kind": "broker", "skipped": str(error)}
        except Exception as error:  # noqa: BLE001 - the board is still read
            broker_note = {"kind": "broker", "failed": f"{type(error).__name__}: {error}"}
    cycle_path = state_dir() / "cycle.json"
    # The next cycle starts from this one's start, not from after the read: a change made while the boards are read
    # is shown again next time rather than lost.
    started = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    try:
        session = connect()
        board, where, board_notes = read_boards(session, config, ps.SOURCE, git)
        trusted = plane_projects.trusted_ids(config)
        evidence = {i["external_id"]: plane_api.block_evidence(where[i["external_id"]], i["id"], i["external_id"],
                                                               ps.BLOCKED, trusted)
                    for i in board if i["state"] == ps.BLOCKED}
        cycled = None
        if args.cycle:
            slots = plane_broker.env_int("PLANE_CYCLE_SLOTS", DEFAULT_SLOTS, 0)
            cycled = cycle(board, where, sessions, git, evidence, session, config, _since(args.since, cycle_path),
                           views, slots)
    except plane_broker.SettingError as error:
        print(f"plane-board: {error}", file=sys.stderr)
        return EXIT_ERROR
    except (plane_api.Unreachable, plane_api.PlaneFailure, plane_projects.ConfigError) as error:
        print(f"plane-board: {error}; orchestration continues from tasks/ (make program-board) and the sessions", file=sys.stderr)
        return EXIT_ERROR
    path = state_dir() / "board.json"
    snapshot = json.loads(path.read_text()) if path.exists() else None
    report = analyse(board, sessions, git, snapshot, evidence, args.ownership)
    report["notes"] += board_notes
    if broker_note:
        report["notes"].append(broker_note)
    try:  # whenever the broker has run here (a status file) or could run (the spool exists)
        known = plane_broker.status_path(state_dir()).exists() or plane_broker.spool_root().is_dir()
        stale = plane_broker.staleness(state_dir()) if known else None
    except plane_broker.SettingError as error:
        print(f"plane-board: {error}", file=sys.stderr)
        return EXIT_ERROR
    if stale:  # no successful broker run lately: shown as drift (exit 3), never silently
        report["drift"].append(stale)
    pending = state_dir() / "pending.jsonl"
    queued = sum(1 for line in pending.read_text().splitlines() if line.strip()) if pending.exists() else 0
    if queued:
        report["notes"].append({"kind": "queued_events", "count": queued, "replay": "scripts/plane-task.py replay"})
    report = {"items": len(board), "read_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
              "snapshot": bool(snapshot), **report}
    if cycled is not None:
        report["cycle"] = {**cycled, "started_at": started}
    print(json.dumps(report, indent=1) if args.json else text_report(report))
    if not args.no_snapshot:
        ps.write_atomic(path, json.dumps({"taken": report["read_at"], "items": {
            i["external_id"]: {"state": i["state"], "priority": i["priority"], "cycle": i["cycle"]} for i in board}},
            indent=1, sort_keys=True) + "\n")
        if cycled is not None:
            ps.write_atomic(cycle_path, json.dumps({"at": started}) + "\n")
    return EXIT_DRIFT if report["drift"] else EXIT_CLEAN


if __name__ == "__main__":
    sys.exit(main())
