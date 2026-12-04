"""The worker broker's deployment (TASK-056, docs/guides/plane.md "Worker operations" and "Messages", ADR-022):
lead only.

Workers never hold a Plane credential. They read a mirror and append requests to their outbox with the
`doku-plane worker` CLI; the broker of the doku-plane SDK (process_outbox, deliver_messages, export_mirror),
called through scripts/plane_api.py by the lead's account (`plane-task.py broker`: `make plane-board`, every event,
the systemd user timer), is the only writer to Plane on their behalf. This module supplies what is particular to
this program:

- the policy (`doku-plane-policy/1`): one worker per slug with a live session (`agent-worker.sh list`), its
  assignment the program task whose `program.agent` is the slug (by external id, in the task's project), the worker
  projects of services/plane/projects.yaml to file discoveries in, and `ready-for-review` adding the label
  `worker:ready` without moving the state (the lead verifies, then sends `review`), `blocker` moving an item in an
  event state to Blocked;
- the trusted authors: the members named in projects.yaml plus the key's own user (the lead's events and
  messages); the SDK delivers only their comments on a worker's own item as instructions;
- the places: the spool `/srv/agent-work/.plane-spool/<slug>/` (the workers', written by them), the mirror
  `/srv/agent-work/.plane-mirror/` (written here only when it exists: the agent_worker role and agent-worker.sh
  prepare create it), and the ledger `.local/plane-sync/broker/` (0700, the broker's own records: handled lines,
  relayed, rejected, delivery state; with the SDK broker's lock `broker.lock` inside it). The SDK refuses a spool
  root, ledger or lock directory not owned by this account or writable by group or others, a worker directory on
  another filesystem, and links; it sets worker directories to 2770 and publishes copies 0640 in their group;
- the budgets per worker and run (LIMITS): what is left waits for the next run;
- the locks: the writer lock of plane_lock.py, shared with the events and the reconciliation (Busy, exit 5), then
  the SDK's own lock in the ledger;
- answers: Blocked items a trusted member wrote to since (unacknowledged instructions), for the board.

Isolation is attribution and policy, not credentials: the workers share one Unix account, so a worker could write
into another slug's spool; the SDK checks that every request names its directory's worker and acts only within that
worker's policy.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Callable

import plane_api
import plane_lock
import plane_projects

POLICY_FORMAT = "doku-plane-policy/1"
# Per worker and run (doku-plane 0.3.0 defaults, stated so a release changing them changes nothing here).
LIMITS = {"run_requests": 20, "run_bytes": 4 * 1024 * 1024, "run_calls": 60, "run_rejections": 20}
READY_LABEL = "worker:ready"
BLOCKED = "Blocked / Waiting for Approval"
EVENT_STATES = ("Implementation", "Review", "Waiting for CI", "Integration / Operational Verification")
MAX_TEXT = 4000                       # characters of a lead message (plane-task.py message)
SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
OPEN = ("planned", "in-progress", "blocked")


class Busy(RuntimeError):
    """Another Plane writer holds the lock."""


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def spool_root() -> Path:
    return Path(os.environ.get("PLANE_SPOOL_ROOT") or "/srv/agent-work/.plane-spool")


def mirror_root() -> Path:
    return Path(os.environ.get("PLANE_MIRROR_ROOT") or "/srv/agent-work/.plane-mirror")


def ledger_dir(state: Path) -> Path:
    return state / "broker"


def ledger_lock(state: Path) -> Path:
    return ledger_dir(state) / "broker.lock"


def clean(text: str) -> str:
    """Control and format characters removed (newline and tab kept): no terminal escapes, no bidi tricks."""
    return "".join(c for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co"))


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
        out[slug] = {"slug": slug, "task": task["id"], "project": project, "session": sessions[slug].get("id"),
                     "session_status": sessions[slug]["status"]}
    return out, warnings


def policy_of(current: dict[str, dict], sessions: dict[str, dict], config: dict, source: str) -> dict:
    """The SDK broker's policy: every slug with a session is a worker (without an assignment it may only
    acknowledge messages); its assignment is its task's item, by external id."""
    workers = {}
    for slug in sorted(s for s in sessions if SLUG.match(s)):
        assigned = current.get(slug)
        workers[slug] = {
            "assignment": {"project": assigned["project"], "external_source": source, "external_id": assigned["task"]}
            if assigned else None,
            "projects": list(config["worker_projects"]),
        }
    return {
        "format": POLICY_FORMAT,
        "workers": workers,
        "limits": dict(LIMITS),
        "create": {"state": "Backlog", "labels": ["proposed"], "relation": "relates_to"},
        "dependency": {"label": "proposed-dep"},
        # ready-for-review marks the item; the state moves to Review only through the lead's `review` event. A blocker
        # moves an item in an event state to Blocked (elsewhere the guard refuses and only the comment is posted).
        "transitions": {
            "ready-for-review": {"add_labels": [READY_LABEL]},
            "blocker": {"to_state": BLOCKED, "expect_states": list(EVENT_STATES), "remove_labels": [READY_LABEL]},
        },
        "mirror_projects": sorted({config["program"], *config["worker_projects"]}),
    }


def write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def pending_lines(spool: Path, workers) -> int:
    """Outbox lines in the spool (an upper bound of the requests still to relay, for the report)."""
    total = 0
    for slug in workers:
        path = spool / slug / "outbox.jsonl"
        if path.is_file() and not path.is_symlink():
            total += sum(1 for line in path.read_bytes().splitlines() if line.strip())
    return total


def run(root: Path, tasks: list[dict], rows: list[dict], *, state: Path, connect: Callable, apply: bool = True,
        source: str = "homelab-iac/tasks", config: dict | None = None) -> dict:
    """One broker run: relay the outboxes, deliver messages, export the mirror. `connect()` returns the program
    project's session or raises plane_api.Unreachable/PlaneFailure: without Plane the requests wait in the outboxes,
    in order. A dry run builds and reports the policy, writes nothing. Raises Busy when another writer holds the
    lock."""
    config = config or plane_projects.load()
    spool, mirror, ledger = spool_root(), mirror_root(), ledger_dir(state)
    sessions = sessions_of(rows)
    current, warnings = assignments(tasks, sessions, config)
    policy = policy_of(current, sessions, config, source)
    report = {"at": now(), "mode": "apply" if apply else "dry-run", "plane": "ok", "relayed": [], "rejected": [],
              "failed": [], "delivered": 0, "pending": 0, "warnings": warnings, "problems": [], "aborted": None,
              "assignments": {slug: a["task"] for slug, a in current.items()}, "policy": policy}
    if not apply:
        return report
    try:
        with plane_lock.writer(wait=0):
            _apply(report, policy, config, spool, mirror, ledger, state, connect)
    except plane_lock.Busy as error:
        raise Busy(str(error)) from None
    return report


def _apply(report: dict, policy: dict, config: dict, spool: Path, mirror: Path, ledger: Path, state: Path,
           connect: Callable) -> None:
    """Under the writer lock; the SDK broker also takes its own lock in the ledger (one run at a time)."""
    write_private(state / "broker-policy.json", json.dumps(policy, indent=1, sort_keys=True) + "\n")
    ledger.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(ledger, 0o700)
    lock = ledger_lock(state)
    try:
        base = connect()
        trusted = plane_api.trusted_ids(base, config["trusted_authors"])
        if policy["workers"]:
            processed = plane_api.broker_process(base, policy, spool=spool, ledger=ledger, lock=lock)
            for key in ("relayed", "rejected", "failed", "problems"):
                report[key] += processed.get(key, [])
            report["unknown_workers"] = processed.get("unknown_workers", [])
            report["deferred"] = len(processed.get("deferred", []))
            if processed.get("aborted"):
                # 401, 403 or a 404 off the item: the key, workspace or project; nothing was recorded, nothing rejected.
                report["aborted"] = processed["aborted"]
                return
            delivered = plane_api.broker_deliver(base, policy, trusted, spool=spool, ledger=ledger, lock=lock)
            report["delivered"] = len(delivered.get("delivered", []))
            report["problems"] += delivered.get("problems", [])
        if mirror.is_dir():  # created by agent-worker.sh prepare; never created here
            exported = plane_api.broker_mirror(base, policy, mirror, trusted)
            report["problems"] += exported.get("problems", [])
        else:
            report["warnings"].append(f"{mirror} does not exist (agent-worker.sh prepare creates it): no mirror written")
    except plane_api.Busy as error:
        raise Busy(str(error)) from None
    except (plane_api.Unreachable, plane_api.PlaneFailure) as error:
        report["plane"] = f"unavailable: {error}"
    report["pending"] = pending_lines(spool, policy["workers"]) if report["plane"] != "ok" else len(report["failed"])


def answers(state: Path, board: list[dict]) -> dict[str, str]:
    """task → time of the newest unacknowledged instruction (a trusted member's comment) on its item, from the
    broker's delivery state: a Blocked item with one is reported as unblocked by the board."""
    by_ref = {item["ref"]: item["external_id"] for item in board if item.get("ref")}
    out: dict[str, str] = {}
    try:
        delivery = plane_api.delivery_state(ledger_dir(state))
    except (plane_api.PlaneFailure, ValueError, OSError):
        return out
    for worker in (delivery.get("workers") or {}).values():
        for message in worker.get("pending") or []:
            task = by_ref.get(message.get("item"))
            if task and message.get("trusted"):
                out[task] = max(out.get(task, ""), str(message.get("created_at") or ""))
    return out
