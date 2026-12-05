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
Notes (no drift): retired `stage:` labels still present, events waiting in the queue.

Usage: plane-board.py [--json] [--sessions-command CMD | --sessions FILE] [--no-snapshot] [--no-broker] [--root DIR]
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

_spec = importlib.util.spec_from_file_location("plane_sync", HERE / "plane-sync.py")
ps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ps)

EXIT_CLEAN, EXIT_ERROR, EXIT_DRIFT = 0, 1, 3
ACTIVE = ("busy", "waiting")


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


def git_view(root: Path) -> dict[str, dict]:
    """task id → {status, depends_on, derived state} for the program tasks."""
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
        view[tid] = {"status": meta.get("status"), "derived": derived, "plane": meta.get("plane"),
                     "open_dependencies": sorted(str(d) for d in meta.get("depends_on") or [] if statuses.get(str(d)) != "completed")}
    return view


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
    args = ap.parse_args(argv)
    try:
        rows = read_rows(args)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"plane-board: the worker sessions cannot be read: {error}", file=sys.stderr)
        return EXIT_ERROR
    sessions = session_states(rows)
    git = git_view(args.root)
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
        except Exception as error:  # noqa: BLE001 - the board is still read
            broker_note = {"kind": "broker", "failed": f"{type(error).__name__}: {error}"}
    try:
        session = connect()
        board = plane_api.read_board(session, ps.SOURCE, ready_state=ps.READY)
        where = {i["external_id"]: session for i in board}
        config = plane_projects.load()
        for project in sorted({plane_projects.parse_ref(i["plane"], config)[0] for i in git.values() if i.get("plane")}
                              - {config["program"]}):
            other = plane_api.project(session, project)
            more = plane_api.read_board(other, ps.SOURCE, ready_state=ps.READY)
            where.update({i["external_id"]: other for i in more})
            board += more
        trusted = plane_projects.trusted_ids(config)
        evidence = {i["external_id"]: plane_api.block_evidence(where[i["external_id"]], i["id"], i["external_id"],
                                                               ps.BLOCKED, trusted)
                    for i in board if i["state"] == ps.BLOCKED}
    except (plane_api.Unreachable, plane_api.PlaneFailure, plane_projects.ConfigError) as error:
        print(f"plane-board: {error}; orchestration continues from tasks/ (make program-board) and the sessions", file=sys.stderr)
        return EXIT_ERROR
    path = state_dir() / "board.json"
    snapshot = json.loads(path.read_text()) if path.exists() else None
    report = analyse(board, sessions, git, snapshot, evidence, args.ownership)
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
    print(json.dumps(report, indent=1) if args.json else text_report(report))
    if not args.no_snapshot:
        ps.write_atomic(path, json.dumps({"taken": report["read_at"], "items": {
            i["external_id"]: {"state": i["state"], "priority": i["priority"], "cycle": i["cycle"]} for i in board}},
            indent=1, sort_keys=True) + "\n")
    return EXIT_DRIFT if report["drift"] else EXIT_CLEAN


if __name__ == "__main__":
    sys.exit(main())
