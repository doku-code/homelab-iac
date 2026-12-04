#!/usr/bin/env python3
"""Orchestration events to Plane (TASK-056, docs/guides/plane.md "Events"): run by the lead only.

  plane-task.py assign    TASK-x --agent SLUG [--repo R] [--branch B]   Ready/Blocked → Implementation, + agent:SLUG
  plane-task.py review    TASK-x --agent SLUG                           → Review
  plane-task.py ci        TASK-x --pr REF --sha SHA                     → Waiting for CI
  plane-task.py integrate TASK-x --evidence TEXT                        → Integration / Operational Verification
  plane-task.py blocked   TASK-x --reason TEXT [--waiting-on TASK-y|operator] [--agent SLUG]
                                                                        → Blocked / Waiting for Approval, agent label(s) removed
  plane-task.py release   TASK-x --agent SLUG                           − agent:SLUG; the state follows Git
  plane-task.py done      TASK-x                                        → Done, only if Git backs it
  plane-task.py replay                                                  send the queued events

Options before the event: --dry-run, --secrets CMD (run through `CMD run /plane --` when PLANE_API_KEY is not
set), --queue-only (queue without contacting Plane), --event-key KEY.

Every write is a compare-and-set transition (plane_api.transition): the state must be one the event expects and
the item must not change between the read and the write; otherwise nothing is written and the conflict is
reported. Each event carries an event key, so a replayed event is applied once. When Plane cannot be reached (or
the secret store cannot provide the key) the event is appended to .local/plane-sync/pending.jsonl and the
command succeeds with a warning: Plane never blocks the orchestration. The queue is replayed, in order, before
every later event (and by `replay`); an event that conflicts on replay goes to rejected.jsonl and is reported.
`done` is refused unless the Git task is completed and `harness check` is clean.

Exit codes: 0 applied, unchanged or queued; 1 Plane refused or failed; 2 usage; 3 refused (done not backed,
unknown task, missing item); 4 conflict.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import fcntl
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import plane_api  # noqa: E402
import plane_projects  # noqa: E402

_spec = importlib.util.spec_from_file_location("plane_sync", HERE / "plane-sync.py")
ps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ps)

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_REFUSED, EXIT_CONFLICT = 0, 1, 2, 3, 4
RESULT_KEY = "plane_task"
ALL_STATES = [s["name"] for s in ps.STATES]
# The broker's mark for a worker's ready-for-review report: the state moves to Review only through `review`,
# after the lead has verified (docs/guides/plane.md "Worker operations").
READY_LABEL = "worker:ready"
EVENTS = ("assign", "review", "ci", "integrate", "blocked", "release", "done")


class Refused(Exception):
    pass


def state_dir() -> Path:
    return Path(os.environ.get("PLANE_SYNC_DIR") or ROOT / ".local/plane-sync")


def warn(message: str) -> None:
    print(f"plane-task: {message}", file=sys.stderr)


def git_task(root: Path, task_id: str) -> tuple[dict, dict]:
    """(task frontmatter, statuses of every task) for a task with a program block."""
    statuses, found = {}, None
    for path in sorted((root / "tasks").glob("TASK-*.md")):
        meta = ps.program_board.frontmatter(path)
        if isinstance(meta, dict) and isinstance(meta.get("id"), str):
            statuses[meta["id"]] = meta.get("status")
            if meta["id"] == task_id:
                found = meta
    if found is None:
        raise Refused(f"{task_id}: no such task in tasks/")
    if not isinstance(found.get("program"), dict):
        raise Refused(f"{task_id}: has no program block, so it is not in Plane")
    return found, statuses


def build_spec(args: argparse.Namespace, root: Path) -> dict:
    """The transition an event stands for, decided from Git now (so a queued event replays the same intent)."""
    task, statuses = git_task(root, args.task)
    tid, prog = args.task, task["program"]
    key = args.event_key or f"{tid}/{args.event}/{uuid.uuid4().hex[:12]}"
    spec = {"task": tid, "event": args.event, "event_key": key, "add_labels": [], "remove_labels": [],
            "remove_label_prefix": None, "release": False}
    if task.get("plane"):  # promoted from a Plane item: the item stays in its own project
        try:
            spec["project"] = plane_projects.parse_ref(task["plane"], plane_projects.load())[0]
        except plane_projects.ConfigError as error:
            raise Refused(f"{tid}: {error}") from error
    agent = getattr(args, "agent", None)
    if agent is not None and not ps._LABEL_VALUE.match(agent):
        raise SystemExit(f"plane-task: --agent {agent!r} is not a worker slug")
    if args.event == "assign":
        repo, branch = args.repo or prog.get("repo") or "?", args.branch or prog.get("branch") or "?"
        spec.update(to_state=ps.IMPLEMENTATION, expect_states=[ps.READY, ps.BLOCKED], add_labels=[f"agent:{agent}"],
                    comment=f"Assigned to agent `{agent}` (repository {repo}, branch `{branch}`).")
    elif args.event == "review":
        spec.update(to_state=ps.REVIEW, expect_states=[ps.IMPLEMENTATION, ps.WAITING_CI], remove_labels=[READY_LABEL],
                    comment=f"Review: agent `{agent}` reported; the lead verified the report and reviews.")
    elif args.event == "ci":
        spec.update(to_state=ps.WAITING_CI, expect_states=[ps.IMPLEMENTATION, ps.REVIEW],
                    comment=f"Waiting for CI: {args.pr} at `{args.sha}`.")
    elif args.event == "integrate":
        spec.update(to_state=ps.INTEGRATION, expect_states=[ps.REVIEW, ps.WAITING_CI],
                    comment=f"Integration / operational verification: {args.evidence}")
    elif args.event == "blocked":
        waiting = f" Waiting on {args.waiting_on}." if args.waiting_on else ""
        spec.update(to_state=ps.BLOCKED, expect_states=[s for s in ALL_STATES if s not in (ps.DONE, ps.CANCELLED)],
                    comment=f"Blocked: {args.reason}.{waiting} The agent slot is freed.")
        if agent:
            spec["remove_labels"] = [f"agent:{agent}", READY_LABEL]
        else:
            spec.update(remove_labels=[READY_LABEL], remove_label_prefix="agent:")
    elif args.event == "release":
        derived = ps.state_of(task, statuses)
        spec.update(to_state=derived, expect_states=[s for s in ALL_STATES if s not in (ps.DONE, ps.CANCELLED)],
                    remove_labels=[f"agent:{agent}", READY_LABEL], release=True,
                    comment=f"Agent `{agent}` released; the state follows Git ({derived}).")
    elif args.event == "done":
        if task.get("status") != "completed":
            raise Refused(f"{tid}: Git status is {task.get('status')!r}, not completed: Done refused")
        clean, line = ps.harness_check(root)
        if not clean:
            raise Refused(f"{tid}: harness check is not clean ({line}): Done refused")
        evidence = task.get("evidence") or []
        shown = "; ".join(str(e) for e in evidence[:5]) if isinstance(evidence, list) else str(evidence)
        spec.update(to_state=ps.DONE, expect_states=[s for s in ALL_STATES if s != ps.CANCELLED],
                    comment=f"Done: {tid} is completed in Git and harness check is clean ({line}). Evidence: {shown or 'see the task file'}.")
    return spec


def run_spec(session, spec: dict, *, dry_run: bool, board: list | None = None) -> dict:
    """Run one transition spec; returns the adapter's result with `exit`."""
    session = plane_api.project(session, spec.get("project") or ps.PLANE_PROJECT)
    remove = list(spec["remove_labels"])
    if spec.get("remove_label_prefix"):
        board = board if board is not None else plane_api.read_board(session, ps.SOURCE, ready_state=ps.READY)
        item = next((i for i in board if i["external_id"] == spec["task"]), None)
        remove += [lb for lb in (item or {}).get("labels", []) if lb.startswith(spec["remove_label_prefix"])]
    kwargs = dict(to_state=spec["to_state"], expect_states=spec["expect_states"], add_labels=spec["add_labels"],
                  remove_labels=remove, comment=spec["comment"], event_key=spec["event_key"], dry_run=dry_run)
    result = plane_api.transition(session, ps.SOURCE, spec["task"], **kwargs)
    before = result.get("before") or {}
    if result["status"] == "conflict" and spec.get("release") and before.get("state") in (ps.DONE, ps.CANCELLED) \
            and not result.get("after"):
        # Released after Done or Cancelled: only the label goes, the state stays.
        kwargs.update(to_state=before["state"], expect_states=[before["state"]])
        result = plane_api.transition(session, ps.SOURCE, spec["task"], **kwargs)
        before = result.get("before") or {}
    if result["status"] == "conflict" and before.get("state") == spec["to_state"] \
            and set(spec["add_labels"]) <= set(before.get("labels") or []) \
            and not set(remove) & set(before.get("labels") or []):
        result = {**result, "status": "unchanged", "detail": "already in the requested state"}
    result["exit"] = {"applied": EXIT_OK, "unchanged": EXIT_OK, "conflict": EXIT_CONFLICT}.get(result["status"], EXIT_REFUSED)
    return result


@contextlib.contextmanager
def locked():
    directory = state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    with open(directory / "plane-task.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def read_queue() -> list[dict]:
    path = state_dir() / "pending.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def write_queue(entries: list[dict]) -> None:
    ps.write_atomic(state_dir() / "pending.jsonl", "".join(json.dumps(e, sort_keys=True) + "\n" for e in entries))


def enqueue(spec: dict, reason: str) -> None:
    entry = {**spec, "queued_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    write_queue(read_queue() + [entry])
    warn(f"WARNING Plane not updated ({reason}); {spec['event']} {spec['task']} queued in "
         f"{state_dir() / 'pending.jsonl'} and replayed with the next event")


def update_snapshot(spec: dict, result: dict) -> None:
    """Record the orchestrator's own change in the board snapshot, so plane-board does not report it as a person's."""
    path = state_dir() / "board.json"
    after = result.get("after") or {}
    if not path.exists() or not after.get("state"):
        return
    snapshot = json.loads(path.read_text())
    entry = snapshot.get("items", {}).get(spec["task"])
    if entry is not None:
        entry["state"] = after["state"]
        ps.write_atomic(path, json.dumps(snapshot, indent=1, sort_keys=True) + "\n")


def replay(session, *, dry_run: bool) -> bool:
    """Send the queued events in order. False if Plane became unreachable (the rest stays queued)."""
    queue = read_queue()
    if not queue:
        return True
    remaining = list(queue)
    try:
        for entry in queue:
            result = run_spec(session, entry, dry_run=dry_run)
            remaining.pop(0)
            if result["exit"] == EXIT_OK:
                warn(f"replayed {entry['event']} {entry['task']}: {result['status']}")
                if not dry_run:
                    update_snapshot(entry, result)
            else:
                warn(f"WARNING replayed {entry['event']} {entry['task']} not applied: {result['status']} ({result['detail']}); "
                     f"moved to rejected.jsonl")
                with open(state_dir() / "rejected.jsonl", "a") as handle:
                    handle.write(json.dumps({**entry, "result": result}, sort_keys=True) + "\n")
    except plane_api.Unreachable as error:
        warn(f"WARNING replay stopped, {len(remaining)} event(s) stay queued: {error}")
        return False
    finally:
        if not dry_run:
            write_queue(remaining)
    return True


def emit(result: dict) -> int:
    print(json.dumps({RESULT_KEY: True, **{k: result[k] for k in sorted(result)}}))  # the marker first
    return result["exit"]


def via_secrets(secrets: str, spec: dict | None, argv: list[str]) -> int:
    """Run this script again under `secrets run /plane --`; queue when the secret store fails (no result line)."""
    env = {**os.environ, "PLANE_TASK_CHILD": "1"}
    if spec is not None:
        env["PLANE_TASK_SPEC"] = json.dumps(spec)
    try:
        child = subprocess.run([*shlex.split(secrets), "run", "/plane", "--", sys.executable, str(Path(__file__).resolve()), *argv],
                               env=env, stdout=subprocess.PIPE, text=True)
        out = child.stdout
    except OSError as error:
        out, child = "", None
        warn(f"{secrets}: {error.strerror}")
    sys.stdout.write(out)
    lines = [line for line in out.splitlines() if line.startswith('{"' + RESULT_KEY)]
    if lines:
        return json.loads(lines[-1])["exit"]
    if spec is None:  # replay only: nothing to queue
        warn("WARNING the secret store did not provide PLANE_API_KEY; the queue stays as it is")
        return EXIT_OK
    with locked():
        enqueue(spec, f"the secret store failed (exit {child.returncode if child else 'not run'})")
    return emit({"status": "queued", "exit": EXIT_OK, "detail": "secret store unavailable", "before": None, "after": None})


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="read and check, write nothing (the queue is kept)")
    ap.add_argument("--secrets", help="doku-secrets command line: run through `CMD run /plane --` if PLANE_API_KEY is unset")
    ap.add_argument("--queue-only", action="store_true", help="queue the event without contacting Plane")
    ap.add_argument("--event-key", help="idempotency key (default: a new one per invocation, kept in the queue)")
    ap.add_argument("--root", type=Path, default=ROOT)
    sub = ap.add_subparsers(dest="event", required=True)
    for name in EVENTS:
        p = sub.add_parser(name)
        p.add_argument("task")
        if name in ("assign", "review", "release"):
            p.add_argument("--agent", required=True)
        if name == "assign":
            p.add_argument("--repo")
            p.add_argument("--branch")
        if name == "ci":
            p.add_argument("--pr", required=True)
            p.add_argument("--sha", required=True)
        if name == "integrate":
            p.add_argument("--evidence", required=True)
        if name == "blocked":
            p.add_argument("--reason", required=True)
            p.add_argument("--waiting-on")
            p.add_argument("--agent")
    sub.add_parser("replay")
    return ap


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = parser().parse_args(argv)
    if args.event != "replay" and not ps.re.fullmatch(r"TASK-[0-9]+", args.task):
        warn(f"{args.task!r} is not a task id")
        return EXIT_USAGE
    spec = None
    if args.event != "replay":
        if os.environ.get("PLANE_TASK_SPEC"):
            spec = json.loads(os.environ["PLANE_TASK_SPEC"])
        else:
            try:
                spec = build_spec(args, args.root)
            except (Refused, ps.MappingError) as error:
                warn(f"REFUSED {error}")
                return emit({"status": "refused", "exit": EXIT_REFUSED, "detail": str(error), "before": None, "after": None})
    if args.queue_only:
        if spec is None:
            warn("--queue-only needs an event")
            return EXIT_USAGE
        with locked():
            enqueue(spec, "--queue-only")
        return emit({"status": "queued", "exit": EXIT_OK, "detail": "--queue-only", "before": None, "after": None})
    if args.secrets and not os.environ.get("PLANE_API_KEY") and not os.environ.get("PLANE_TASK_CHILD"):
        child_argv = [a for a in argv]
        i = child_argv.index("--secrets") if "--secrets" in child_argv else None
        if i is not None:
            del child_argv[i:i + 2]
        else:
            child_argv = [a for a in child_argv if not a.startswith("--secrets=")]
        return via_secrets(args.secrets, spec, child_argv)
    with locked():
        try:
            session = plane_api.connect(ps.PLANE_URL, ps.PLANE_WORKSPACE, ps.PLANE_PROJECT)
            if not replay(session, dry_run=args.dry_run):
                raise plane_api.Unreachable("Plane became unreachable during the replay")
            if spec is None:
                return emit({"status": "replayed", "exit": EXIT_OK, "detail": "", "before": None, "after": None})
            result = run_spec(session, spec, dry_run=args.dry_run)
        except plane_api.Unreachable as error:
            if spec is None:
                warn(f"WARNING {error}; the queue stays as it is")
                return EXIT_OK
            if args.dry_run:
                warn(f"WARNING {error} (dry run: nothing queued)")
                return EXIT_OK
            enqueue(spec, str(error))
            return emit({"status": "queued", "exit": EXIT_OK, "detail": str(error), "before": None, "after": None})
        except plane_api.PlaneFailure as error:
            warn(f"ERROR {error}")
            return emit({"status": "failed", "exit": EXIT_ERROR, "detail": str(error), "before": None, "after": None})
        if result["status"] == "applied" and not args.dry_run:
            update_snapshot(spec, result)
        elif result["exit"] == EXIT_CONFLICT:
            warn(f"CONFLICT {spec['event']} {spec['task']}: {result['detail']} (Plane: {result.get('before')}); nothing written")
        elif result["exit"] == EXIT_REFUSED:
            warn(f"REFUSED {spec['event']} {spec['task']}: {result['detail']}")
        return emit(result)


if __name__ == "__main__":
    sys.exit(main())
