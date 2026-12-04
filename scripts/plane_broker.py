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
- the trusted authors: the Plane user ids pinned in projects.yaml (operator, automation: the key's own user);
  the SDK marks only their comments on a worker's own item as instructions (`trusted_for` in the mirror). An
  UNSET placeholder trusts nobody: no instructions, a warning in every run;
- the places: the spool `/srv/agent-work/.plane-spool/<slug>/` (the workers', written by them), the mirror
  `/srv/agent-work/.plane-mirror/` (written here only when it exists: the agent_worker role and agent-worker.sh
  prepare create it), and the ledger `.local/plane-sync/broker/` (0700, the broker's own records: handled lines,
  relayed, rejected, delivery state; with the SDK broker's lock `broker.lock` inside it). The SDK refuses a spool
  root, ledger or lock directory not owned by this account or writable by group or others, a worker directory on
  another filesystem, and links; it sets worker directories to 2770 and publishes copies 0640 in their group;
- the budgets per worker and run (LIMITS): what is left waits for the next run;
- the locks: the writer lock of plane_lock.py, shared with the events and the reconciliation (Busy, exit 5), then
  the SDK's own lock in the ledger;
- the worker's inbox view (inbox_view): trust from the lead-owned mirror only, never from the spool's copy.

Isolation is attribution and policy, not credentials: the workers share one Unix account, so a worker could write
into another slug's spool; the SDK checks that every request names its directory's worker and acts only within that
worker's policy.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import stat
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


MESSAGE_EVENT = re.compile(r"^TASK-[0-9]+/message/[0-9a-f]{6,64}$")  # keep in step with plane-task.py build_spec  # the lead's `message` events (plane-task.py)
READ_LIMIT = 4 * 1024 * 1024


def read_bounded(path: Path, limit: int = READ_LIMIT) -> bytes:
    """A spool or mirror file as the SDK reads one: opened without following a link and without blocking (a FIFO
    never hangs the reader), used only if it is a regular file with one link, at most `limit` bytes. b"" when it
    does not exist; OSError otherwise."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    except FileNotFoundError:
        return b""
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError(f"{path}: not a regular file with one link; not read")
        chunks, left = [], limit
        while left > 0:
            chunk = os.read(fd, min(left, 65536))
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def pending_lines(spool: Path, workers) -> int:
    """Outbox lines in the spool (an upper bound of the requests still to relay, for the report); bounded reads."""
    total = 0
    for slug in workers:
        try:
            data = read_bounded(spool / slug / "outbox.jsonl")
        except OSError:
            continue
        total += sum(1 for line in data.splitlines() if line.strip())
    return total


def is_instruction(comment: dict, slug: str) -> bool:
    """A mirror comment is an instruction for `slug` only when the SDK listed the slug in its `trusted_for` (a trusted
    author on the slug's own item, not relayed text) and it is a person's comment or the lead's `message` event; the
    lead's other event comments (assign, blocked, ci, integrate, review…) are notices."""
    event_key = comment.get("event_key")
    return slug in (comment.get("trusted_for") or []) and (not event_key or bool(MESSAGE_EVENT.match(str(event_key))))


def inbox_view(slug: str, spool: Path | None = None, mirror: Path | None = None) -> dict:
    """The worker's inbox with trust taken from the mirror only (the lead's, read-only to workers). The spool's
    inbox.jsonl is a copy any worker under the shared uid could rewrite: its lines only say which messages are
    pending; their `kind`/`trusted` fields are ignored, and a message the mirror does not confirm is a notice."""
    spool, mirror = spool or spool_root(), mirror or mirror_root()
    out = {"worker": slug, "assignment": None, "instructions": [], "notices": [], "rejected": 0, "problems": []}
    try:
        index = json.loads(read_bounded(mirror / "index.json") or b"{}")
        out["assignment"] = (index.get("assignments") or {}).get(slug)
    except (OSError, ValueError) as error:
        out["problems"].append(f"mirror index: {error}")
        index = {}
    confirmed: dict[str, dict] = {}
    if out["assignment"] and re.fullmatch(r"[A-Z0-9]{1,12}-[1-9][0-9]{0,9}", str(out["assignment"])):
        try:
            data = json.loads(read_bounded(mirror / "comments" / f"{out['assignment']}.json") or b"{}")
            confirmed = {str(c.get("id")): c for c in data.get("comments") or [] if isinstance(c, dict)}
        except (OSError, ValueError) as error:
            out["problems"].append(f"mirror comments: {error}")
    try:
        lines = read_bounded(spool / slug / "inbox.jsonl").splitlines()
        out["rejected"] = sum(1 for line in read_bounded(spool / slug / "rejected.jsonl").splitlines() if line.strip())
    except OSError as error:
        out["problems"].append(f"spool: {error}")
        lines = []
    for line in lines:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict):
            continue
        comment = confirmed.get(str(message.get("comment_id")))
        base = {"message_id": str(message.get("message_id") or ""), "item": message.get("item")}
        if comment is not None and message.get("item") == out["assignment"] and is_instruction(comment, slug):
            out["instructions"].append({**base, "author": comment.get("author_name"), "created_at": comment.get("created_at"),
                                        "text": clean(str(comment.get("text") or ""))})
        else:
            why = ("not in the mirror (unconfirmed)" if comment is None else
                   "not an instruction for this worker" if slug not in (comment.get("trusted_for") or []) else
                   "a lead event notice")
            text = comment.get("text") if comment is not None else message.get("text")
            out["notices"].append({**base, "why": why, "text": clean(str(text or ""))[:MAX_TEXT]})
    return out


class RootRefused(RuntimeError):
    """A root the broker writes into or reads from (the mirror) is not the lead's own, closed directory."""


def check_root(path: Path, what: str) -> bool:
    """Open `path` without following a link and require it to be a directory owned by this user (or root) that
    neither group nor others can write (2750 in the work group is fine). False when it does not exist; RootRefused
    otherwise. The same check the SDK makes on the spool root and the ledger."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    except FileNotFoundError:
        return False
    except OSError as error:
        raise RootRefused(f"{what} {path}: a symbolic link or not a directory ({error.strerror}); not used") from None
    try:
        info = os.fstat(fd)
    finally:
        os.close(fd)
    if info.st_uid not in (os.geteuid(), 0) or info.st_mode & 0o022:
        raise RootRefused(f"{what} {path}: must belong to the lead and not be writable by group or others "
                          f"(owner uid {info.st_uid}, mode {stat.S_IMODE(info.st_mode):o}); not used")
    return True


STATUS_FORMAT = "homelab-iac-broker-status/1"
UNREACHABLE_RUNS = 5  # consecutive runs without Plane (10 minutes on the timer) before a run fails
STALE_SECONDS = 900   # make plane-board reports the broker as stale past this without a successful run


def status_path(state: Path) -> Path:
    return state / "broker-status.json"


def read_status(state: Path) -> dict:
    try:
        value = json.loads(status_path(state).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) and value.get("format") == STATUS_FORMAT else {}


def record_status(state: Path, report: dict) -> None:
    """The lead's record of broker runs (0600): the last success and how many runs in a row Plane was unreachable;
    plane-board shows a stale one. A run fails (exit 1) on a failure, an abort, or Plane unreachable for
    UNREACHABLE_RUNS runs in a row."""
    status = read_status(state) or {"format": STATUS_FORMAT}
    status["last_run"] = report["at"]
    unreachable = report["plane"] != "ok"
    status["consecutive_unreachable"] = int(status.get("consecutive_unreachable") or 0) + 1 if unreachable else 0
    if report["failure"] or report["aborted"]:
        status["last_error"] = report["failure"] or f"aborted: {report['aborted']}"
    elif unreachable:
        status["last_error"] = report["plane"]
    else:
        status["last_success"] = report["at"]
        status["last_error"] = None
    limit = int(os.environ.get("PLANE_BROKER_UNREACHABLE_RUNS") or UNREACHABLE_RUNS)
    if unreachable and status["consecutive_unreachable"] >= limit and not report["failure"]:
        report["failure"] = f"Plane unreachable for {status['consecutive_unreachable']} runs in a row: {report['plane']}"
    write_private(status_path(state), json.dumps(status, indent=1, sort_keys=True) + "\n")


def staleness(state: Path, now_at: datetime.datetime | None = None) -> dict | None:
    """None when the last successful run is recent; otherwise what plane-board reports."""
    status = read_status(state)
    limit = int(os.environ.get("PLANE_BROKER_STALE_SECONDS") or STALE_SECONDS)
    last = status.get("last_success")
    try:
        when = datetime.datetime.fromisoformat(str(last).replace("Z", "+00:00")) if last else None
    except ValueError:
        when = None
    now_at = now_at or datetime.datetime.now(datetime.timezone.utc)
    if when is not None and (now_at - when).total_seconds() <= limit:
        return None
    return {"kind": "broker_stale", "last_success": last, "last_error": status.get("last_error"),
            "consecutive_unreachable": status.get("consecutive_unreachable", 0), "limit_seconds": limit}


def run(root: Path, tasks: list[dict], rows: list[dict], *, state: Path, connect: Callable, apply: bool = True,
        source: str = "homelab-iac/tasks", config: dict | None = None) -> dict:
    """One broker run: relay the outboxes, deliver messages, export the mirror. `connect()` returns the program
    project's session or raises plane_api.Unreachable/PlaneFailure. Outcomes, kept apart:
    - `plane`: "ok" or "unavailable: …" (no answer, 429, 5xx): the requests wait in the outboxes, in order;
    - `failure`: everything else that stops the run (no key, a refused root, a local OSError, Plane refusing, an
      invalid policy, Plane unreachable UNREACHABLE_RUNS times in a row): the run exits 1;
    - `aborted`: the SDK stopped on a 401, 403 or 404 off the item (exit 1, nothing rejected).
    A dry run builds and reports the policy, writes nothing. Raises Busy when another writer holds the lock."""
    config = config or plane_projects.load()
    spool, mirror, ledger = spool_root(), mirror_root(), ledger_dir(state)
    sessions = sessions_of(rows)
    current, warnings = assignments(tasks, sessions, config)
    policy = policy_of(current, sessions, config, source)
    if plane_projects.unset_roles(config):
        warnings.append(f"trusted_authors {', '.join(plane_projects.unset_roles(config))} not set in "
                        "services/plane/projects.yaml (make plane-trusted-ids): those comments are not instructions")
    report = {"at": now(), "mode": "apply" if apply else "dry-run", "plane": "ok", "failure": None, "relayed": [],
              "rejected": [], "failed": [], "delivered": 0, "pending": 0, "warnings": warnings, "problems": [],
              "aborted": None, "assignments": {slug: a["task"] for slug, a in current.items()}, "policy": policy}
    if not apply:
        return report
    try:
        with plane_lock.writer(wait=0):
            _apply(report, policy, config, spool, mirror, ledger, state, connect)
            record_status(state, report)
    except plane_lock.Busy as error:
        raise Busy(str(error)) from None
    return report


def _apply(report: dict, policy: dict, config: dict, spool: Path, mirror: Path, ledger: Path, state: Path,
           connect: Callable) -> None:
    """Under the writer lock; the SDK broker also takes its own lock in the ledger (one run at a time)."""
    try:
        write_private(state / "broker-policy.json", json.dumps(policy, indent=1, sort_keys=True) + "\n")
        ledger.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(ledger, 0o700)
        lock = ledger_lock(state)
        mirror_ok = check_root(mirror, "mirror")  # before anything is written: a refused root fails the run
        base = connect()
        trusted = sorted(plane_projects.trusted_ids(config))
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
        if mirror_ok and check_root(mirror, "mirror"):  # checked again right before the export
            exported = plane_api.broker_mirror(base, policy, mirror, trusted)
            report["problems"] += exported.get("problems", [])
        elif not mirror_ok:
            report["warnings"].append(f"{mirror} does not exist (the agent_worker role creates it): no mirror written")
    except plane_api.Busy as error:
        raise Busy(str(error)) from None
    except plane_api.NoKey as error:
        report["failure"] = f"no Plane key: {error}"
    except plane_api.Unreachable as error:
        report["plane"] = f"unavailable: {error}"
    except (plane_api.PlaneFailure, plane_api.LocalFailure, RootRefused, OSError) as error:
        report["failure"] = f"{type(error).__name__}: {error}"
    report["pending"] = pending_lines(spool, policy["workers"]) if report["plane"] != "ok" else len(report["failed"])
