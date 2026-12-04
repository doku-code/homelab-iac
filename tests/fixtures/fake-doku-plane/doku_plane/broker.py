"""Fake doku_plane.broker (0.3.0 interface): enough to test the deployment around it (scripts/plane_broker.py):
the policy it is given, the lock, the ledger, a relayed comment per outbox line, delivery of trusted comments. The
real relay, validation, defanging and trust rules are the SDK's: tests/plane-contract.py checks them."""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
from pathlib import Path

from . import call, find, load, new_comment, record_state, save

POLICY_FORMAT = "doku-plane-policy/1"


class PolicyError(ValueError):
    pass


class BrokerBusy(Exception):
    pass


class SpoolError(Exception):
    pass


def _check_root(path: Path, what: str) -> None:
    """As the SDK: a root owned by this user (or root), not writable by group or others."""
    if not path.exists():
        return
    info = path.lstat()
    if path.is_symlink() or info.st_uid not in (os.geteuid(), 0) or info.st_mode & 0o022:
        raise SpoolError(f"{what} {path}: must belong to the broker's user and not be writable by group or others")


class Policy:
    def __init__(self, data: dict):
        self.data = data

    @classmethod
    def from_dict(cls, value) -> "Policy":
        if not isinstance(value, dict) or value.get("format") != POLICY_FORMAT:
            raise PolicyError(f"policy.format: must be {POLICY_FORMAT!r}")
        if not isinstance(value.get("workers"), dict) or not value["workers"]:
            raise PolicyError("policy.workers: an object, worker id → {assignment, projects, operations}")
        return cls(value)

    def assignments(self) -> dict:
        return {w: p["assignment"] for w, p in self.data["workers"].items()}


class _Report:
    def __init__(self, fmt: str, **fields):
        self.fields = {"format": fmt, **fields}

    def to_dict(self) -> dict:
        return dict(self.fields)


@contextlib.contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _check_root(path.parent, "lock directory")
    with open(path, "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BrokerBusy(f"another broker run holds {path}") from None
        yield


def _item(store: dict, assignment) -> dict | None:
    if not assignment:
        return None
    return find(store, project=assignment["project"], source=assignment["external_source"],
                external_id=assignment["external_id"])[1]


def _ledger(path: Path) -> dict:
    file = path / "delivery.json"
    return json.loads(file.read_text()) if file.exists() else {"format": "doku-plane-delivery-state/1", "workers": {}}


def process_outbox(spool_dir, policy, api, *, ledger_dir, lock, now=None):
    """`lock` has no default here: the deployment always passes it (the SDK's default is the ledger's)."""
    policy = policy if isinstance(policy, Policy) else Policy.from_dict(policy)
    ledger = Path(ledger_dir)
    _check_root(Path(spool_dir), "spool")
    _check_root(ledger, "ledger")
    with _locked(Path(lock)):
        store = load()
        call(store, "process_outbox")
        if store.get("broker_abort"):  # 401, 403 or a 404 off the item: the run stops, nothing is recorded
            save(store)
            return _Report("doku-plane-broker/1", relayed=[], rejected=[], failed=[], deferred=[], skipped=0,
                           unknown_workers=[], problems=[], aborted=store["broker_abort"])
        store["broker_policy"] = policy.data
        relayed, rejected = [], []
        positions = json.loads((ledger / "positions.json").read_text()) if (ledger / "positions.json").exists() else {}
        for worker, spec in sorted(policy.data["workers"].items()):
            outbox = Path(spool_dir) / worker / "outbox.jsonl"
            lines = outbox.read_text().splitlines() if outbox.exists() else []
            for line in lines[positions.get(worker, 0):]:
                request = json.loads(line)
                item = _item(store, spec["assignment"])
                if item is None or request.get("worker") != worker:
                    rejected.append({"worker": worker, "op": request.get("op"), "reason": "no assignment or another worker"})
                    continue
                store["clock"] += 1
                new_comment(store, item, f"relayed {request['op']}: {request.get('fields', {}).get('text', '')}",
                            key=f"relay:{worker}:{request.get('request_id')}")
                transition = policy.data.get("transitions", {}).get(request["op"], {})
                if not transition.get("expect_states") or item["state"] in transition["expect_states"]:
                    for label in transition.get("add_labels", []):
                        if label not in item["labels"]:
                            item["labels"].append(label)
                    for label in transition.get("remove_labels", []):
                        if label in item["labels"]:
                            item["labels"].remove(label)
                    if transition.get("to_state") and transition["to_state"] != item["state"]:
                        record_state(store, item, transition["to_state"])
                        item["state"] = transition["to_state"]
                relayed.append({"worker": worker, "op": request["op"]})
            positions[worker] = len(lines)
        ledger.mkdir(parents=True, exist_ok=True)
        (ledger / "positions.json").write_text(json.dumps(positions))
        save(store)
    return _Report("doku-plane-broker/1", relayed=relayed, rejected=rejected, failed=[], deferred=[], skipped=0,
                   unknown_workers=[], problems=[], aborted=None)


def deliver_messages(api, assignments, trusted_authors, *, spool_dir, ledger_dir, lock, now=None, **_):
    policy = assignments if isinstance(assignments, Policy) else None
    ledger = Path(ledger_dir)
    with _locked(Path(lock)):
        store = load()
        call(store, "deliver_messages")
        state = _ledger(ledger)
        delivered = []
        for worker, spec in sorted((policy.data["workers"] if policy else {}).items()):
            entry = state["workers"].setdefault(worker, {"pending": [], "acked": [], "seen": []})
            item = _item(store, spec["assignment"])
            for comment in (item or {}).get("comments", []):
                if comment["id"] in entry["seen"] or str(comment.get("key") or "").startswith("relay:"):
                    continue
                entry["seen"].append(comment["id"])
                trusted = comment.get("actor") in set(trusted_authors)
                message = {"message_id": f"m-{comment['id']}", "comment_id": comment["id"], "version": 1,
                           "item": spec["assignment"]["external_id"],  # the fake's item key is its external id
                           "kind": "instruction" if trusted else "comment", "trusted": trusted,
                           "created_at": comment.get("at"), "text": comment.get("text")}
                entry["pending"].append(message)
                delivered.append({"worker": worker, "message_id": message["message_id"]})
            directory = Path(spool_dir) / worker
            if directory.is_dir():
                os.chmod(directory, 0o2770)
                (directory / "inbox.jsonl").write_text("".join(json.dumps(m) + "\n" for m in entry["pending"]))
        ledger.mkdir(parents=True, exist_ok=True)
        (ledger / "delivery.json").write_text(json.dumps(state))
        save(store)
    return _Report("doku-plane-delivery/1", delivered=delivered, redelivered=[], acknowledged=[], dropped=[],
                   skipped_relays=0, problems=[])


def export_mirror(api, projects, assignments, out_dir, *, trusted_authors=(), now=None, file_mode=0o640, dir_mode=0o750):
    store = load()
    call(store, "export_mirror")
    save(store)
    if isinstance(assignments, Policy):
        assignments = assignments.assignments()
    out = Path(out_dir)
    os.chmod(out, dir_mode)
    (out / "index.json").write_text(json.dumps({"projects": list(projects), "assignments": {
        w: (a or {}).get("external_id") for w, a in assignments.items()}, "trusted": sorted(trusted_authors)}))
    os.chmod(out / "index.json", file_mode)
    # comments/<KEY>.json of each assigned item, as the SDK writes them: trusted_for lists the workers assigned to the
    # item when the author is trusted and the comment is not relayed text; event_key is the comment's external id.
    (out / "comments").mkdir(exist_ok=True)
    os.chmod(out / "comments", dir_mode)
    for key in sorted({a["external_id"] for a in assignments.values() if a}):
        item = _item(store, next(a for a in assignments.values() if a and a["external_id"] == key))
        workers = sorted(w for w, a in assignments.items() if a and a["external_id"] == key)
        comments = []
        for c in (item or {}).get("comments", []):
            relayed = str(c.get("key") or "").startswith("relay:")
            trusted = c.get("actor", "aaaaaaaa-0000-4000-8000-000000000001") in set(trusted_authors) and not relayed
            comments.append({"id": c["id"], "created_at": c.get("at"), "author": c.get("actor", "aaaaaaaa-0000-4000-8000-000000000001"),
                             "author_name": c.get("actor", "aaaaaaaa-0000-4000-8000-000000000001"), "relayed": relayed,
                             "trusted_for": workers if trusted else [], "event_key": c.get("key"), "text": c.get("text")})
        path = out / "comments" / f"{key}.json"
        path.write_text(json.dumps({"item": key, "comments": comments}))
        os.chmod(path, file_mode)
    return {"format": "doku-plane-mirror/1", "projects": list(projects), "problems": []}


def load_delivery_state(ledger_dir) -> dict:
    return _ledger(Path(ledger_dir))
