"""The only module of homelab-iac that calls the doku-plane SDK (TASK-056, docs/guides/plane.md).

Written against doku-plane 0.2.0 as built (TASK-063): `doku_plane.board` (BoardItem with title, cycle_active and
state {name, group}), `doku_plane.events.transition` (EventResult status applied|unchanged|conflict|refused|failed;
to_state=None for a label- or comment-only event), the guarded sync options (owned_modules, owned_label_groups,
priority_policy, state_policy guarded), `ensure_states` with renames, the output formats doku-plane-plan/2 and
doku-plane-apply/2 (SyncResult `failed` and apply-time `conflicts`), and the 0.1.0 client primitives (work
items, comments, relations, members, projects). When the SDK changes, adapt the calls here and nowhere else: the
scripts (plane-sync.py, plane-board.py, plane-task.py, plane_broker.py) see only plain dictionaries and the two
exceptions below.

- `Unreachable`: Plane cannot be reached or is overloaded (no connection, timeout, HTTP 429 or 5xx after the
  SDK's own bounded retries, an event the SDK reports `failed`), or no API key is in the environment. Callers
  queue (events, broker requests) or fail visibly (reconciliation).
- `PlaneFailure`: Plane answered and refused (4xx), or the SDK is missing or too old. Never queued.

The API key is read by the SDK from PLANE_API_KEY (environment only); this module never reads its value.
"""
from __future__ import annotations

import datetime
import dataclasses
import importlib
import os
import re
import sys
from pathlib import Path
from typing import Any

# 0.3.0: exclusive_label_prefix (assign), sync-state provenance (the guard), events that never raise.
REQUIRED = (0, 3, 0)


class Unreachable(RuntimeError):
    """Plane is not reachable now; the operation may be retried later."""


class NoKey(Unreachable):
    """PLANE_API_KEY is not in the environment: an event is queued (as for an outage), a broker run fails."""


class LocalFailure(RuntimeError):
    """A local refusal (a spool root, ledger or lock the SDK refuses): the deployment's to fix, never an outage."""


class PlaneFailure(RuntimeError):
    """Plane (or the SDK) refused the operation; retrying will not help."""


@dataclasses.dataclass
class Session:
    api: Any
    project_id: str
    project: str


def _version(text: str) -> tuple[int, ...]:
    return tuple(int("".join(c for c in part if c.isdigit()) or 0) for part in str(text).split(".")[:3])


HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:  # appended, never first: scripts/secrets.py must not shadow the standard library
    sys.path.append(str(HERE))
import plane_projects  # noqa: E402  (the one project-ownership rule)


def _import_without_scripts(name: str):
    """Import a package with this directory off sys.path: every script here runs with scripts/ first on the path,
    where scripts/secrets.py would shadow the standard library's `secrets` (doku-plane's broker imports it). A
    `secrets` already taken from here is dropped first, so the package gets the standard library's."""
    if name in sys.modules:
        return sys.modules[name]
    shadow = sys.modules.get("secrets")
    if shadow is not None and Path(getattr(shadow, "__file__", "") or "/").resolve().parent == HERE:
        del sys.modules["secrets"]
    saved = list(sys.path)
    sys.path[:] = [p for p in sys.path if Path(p or os.getcwd()).resolve() != HERE]
    try:
        importlib.import_module("secrets")
        return importlib.import_module(name)
    finally:
        sys.path[:] = saved
        if shadow is not None and "secrets" not in sys.modules:
            sys.modules["secrets"] = shadow


def sdk():
    """The doku_plane package, at least REQUIRED (the pinned version is requirements-doku.txt's)."""
    try:
        module = _import_without_scripts("doku_plane")
    except ImportError as error:
        raise PlaneFailure("doku-plane is not installed (make setup-controller)") from error
    installed = getattr(module, "__version__", "0")
    if _version(installed) < REQUIRED:
        raise PlaneFailure(f"doku-plane {'.'.join(map(str, REQUIRED))} or newer is required (installed {installed})")
    return module


def transient(status: int | None) -> bool:
    """An HTTP status (None: no answer) worth retrying later: no answer, 429 or 5xx."""
    return status is None or status == 429 or status >= 500


def classify(error: BaseException) -> RuntimeError:
    """An SDK or network error as Unreachable (transient) or PlaneFailure (permanent)."""
    if isinstance(error, (Unreachable, PlaneFailure)):
        return error
    status = getattr(error, "status", None)
    reason = getattr(error, "reason", "") or str(error)
    # A PlaneError of a request carries its method; one without (no key, an unknown project, a refused URL) is the
    # SDK refusing locally: permanent, whatever its status.
    sent = bool(getattr(error, "method", ""))
    if isinstance(error, (OSError, TimeoutError)) or (
            type(error).__name__ == "PlaneError" and sent and transient(status)):
        return Unreachable(f"Plane unreachable ({status or 'no answer'}): {reason}")
    return PlaneFailure(f"Plane refused ({status or type(error).__name__}): {reason}")


def connect(url: str, workspace: str, project: str) -> Session:
    if not os.environ.get("PLANE_API_KEY"):
        raise NoKey("PLANE_API_KEY is not in the environment (run through doku-secrets run /plane)")
    dp = sdk()
    try:
        api = dp.Plane.from_environment(url, workspace)
        record = api.resolve_project(project)
    except Exception as error:  # noqa: BLE001 - every SDK error is classified, none is swallowed
        raise classify(error) from error
    return Session(api=api, project_id=str(record["id"]), project=project)


def group_labels(items: list[dict], groups) -> list[dict]:
    """The setup spec of the owned label groups: each group, and as its children the labels `<group>/<name>` the
    items carry."""
    spec = []
    for group in groups:
        children = sorted({lb for item in items for lb in item.get("labels") or () if lb.startswith(f"{group}/")})
        spec += [{"name": group}] + [{"name": lb, "parent": group} for lb in children]
    return spec


def _setup_dict(value: Any) -> dict:
    """A SetupPlan or SetupResult (doku-plane-setup/1) as a plain dict."""
    return _plain(value.to_dict() if hasattr(value, "to_dict") else value)


def _plain(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {k: _plain(v) for k, v in dataclasses.asdict(value).items()}
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _state(value: Any) -> tuple[str | None, str | None]:
    """BoardItem.state is (name, group): a pair, a mapping or an object with both."""
    if value is None:
        return None, None
    if isinstance(value, dict):
        return value.get("name"), value.get("group")
    if isinstance(value, (list, tuple)):
        return (value[0] if value else None), (value[1] if len(value) > 1 else None)
    return getattr(value, "name", str(value)), getattr(value, "group", None)


def read_board(session: Session, external_source: str, *, ready_state: str) -> list[dict]:
    """Every item of the external source as a plain dict, sorted by external id. `ready_rank` is the position in
    the SDK's assignment order (`ready()`: priority, active cycle, external id) for the assignable items, else None."""
    sdk()
    board = _import_without_scripts("doku_plane.board")
    try:
        items = board.read_board(session.api, session.project_id, external_source)
        ready = board.ready(items, ready_state=ready_state, agent_prefix="agent:")
    except Exception as error:  # noqa: BLE001
        raise classify(error) from error
    rank = {item.external_id: n for n, item in enumerate(ready)}
    out = []
    for item in items:
        name, group = _state(item.state)
        out.append({
            "external_id": item.external_id, "id": str(item.id), "sequence_id": item.sequence_id,
            "ref": f"{session.project}-{item.sequence_id}", "title": getattr(item, "title", None) or "",
            "state": name, "state_group": group, "priority": item.priority or "none", "cycle": item.cycle,
            "cycle_active": bool(getattr(item, "cycle_active", False)),
            "modules": sorted(item.modules or ()), "assignees": sorted(item.assignees or ()),
            "labels": sorted(item.labels or ()), "updated_at": str(item.updated_at or ""),
            "updated_by": item.updated_by, "ready_rank": rank.get(item.external_id),
        })
    return sorted(out, key=lambda i: str(i["external_id"]))


def transition(session: Session, external_source: str, external_id: str, *, to_state: str | None,
               expect_states: list[str] | None, add_labels=(), remove_labels=(), comment: str | None = None,
               event_key: str, dry_run: bool = False, exclusive_label_prefix: str | None = None) -> dict:
    """One guarded, compare-and-set change (doku_plane.events.transition); to_state None changes only labels and
    adds the comment. `exclusive_label_prefix` ("agent:" for assign): a `conflict` when the item already carries
    another label with that prefix, so a held item is never taken by a second agent. Returns {status: applied|unchanged|conflict|refused, before, after, detail}.

    The SDK does not raise for Plane's errors: after its bounded retries it answers `failed` with
    `error.status`. No answer (None), 429 or 5xx raises Unreachable, so the caller queues the event and replays it
    (the event key keeps the replay idempotent); any other status (4xx: Plane refused the request, e.g. 409 for an
    event key used on another item) is returned as `refused`, never queued."""
    sdk()
    events = _import_without_scripts("doku_plane.events")
    try:
        result = events.transition(session.api, session.project_id, external_source, external_id, to_state=to_state,
                                   expect_states=list(expect_states) if expect_states is not None else None,
                                   add_labels=tuple(add_labels), remove_labels=tuple(remove_labels), comment=comment,
                                   event_key=event_key, dry_run=dry_run, exclusive_label_prefix=exclusive_label_prefix)
    except Exception as error:  # noqa: BLE001
        raise classify(error) from error
    if result.status == "failed":
        status = (getattr(result, "error", None) or {}).get("status")
        if transient(status):
            raise Unreachable(f"Plane did not take the event ({status or 'no answer'}: {_plain(result.detail)})")
        return {"status": "refused", "before": _plain(result.before), "after": _plain(result.after),
                "detail": f"Plane refused ({status}): {_plain(result.detail)}"}
    return {"status": result.status, "before": _plain(result.before), "after": _plain(result.after),
            "detail": _plain(result.detail)}


# The SDK names its output formats doku-plane-plan/N and doku-plane-apply/N.
FORMATS = {"plan": "doku-plane-plan/2", "apply": "doku-plane-apply/2"}


def _hold(plan, held: set[str]) -> None:
    """Drop the description from the planned updates of `held` items (a person's edit under `plane` ownership):
    doku-plane 0.3.0 builds each PATCH from the operation's `changes` (sync.apply_plan, cas_update), so the item's
    other fields are still written and its description is not. An update left with nothing is dropped."""
    if not held:
        return
    kept = []
    for op in plan.operations:
        if op.get("op") in ("update_work_item", "update") and op.get("external_id") in held:  # update: the test fake
            changes = {k: v for k, v in (op.get("changes") or {}).items() if k != "description"}
            if not changes:
                continue
            op["changes"] = changes
        kept.append(op)
    plan.operations[:] = kept
    for op in plan.operations:  # fail closed: an SDK that names or carries the description otherwise
        if op.get("external_id") in held and _mentions_description(op):
            raise PlaneFailure(f"{op.get('external_id')}: the planned operation {op.get('op')!r} still carries the "
                               "description after the hold (an SDK this adapter does not know); nothing written")


def _mentions_description(value) -> bool:
    """Whether a key anywhere in `value` (dicts and lists, recursively) names the description."""
    if isinstance(value, dict):
        return any("description" in str(k) or _mentions_description(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(_mentions_description(v) for v in value)
    return False


def reconcile(session: Session, document: dict, policy: dict, *, apply: bool, hold_description: set[str] | None = None) -> dict:
    """Plan (with apply: also run) the reconciliation of one project's desired document under the policy
    {external_source, owned_label_prefixes, owned_label_groups, state_policy own|guarded, priority_policy
    own|create-only, guard}.

    Setup first: the states (renames keep their ids) and the owned label groups with the children the items use
    (`workstream` and `workstream/<name>`: the SDK owns a group's label only when its parent is the group, and never
    creates a label outside its prefixes). Setup failures of an applied run, and setup problems, are in `failed`
    (op `setup:<kind>`). In a dry run, the sync's "does not exist" problems for states and labels the setup would
    create (or rename) are dropped: the apply sets them up first. Items carrying `plane` (a promoted Plane item, PROJECT-n)
    whose external id is not on the board yet are adopted first: the existing item gets the external source and
    id, it is never recreated. Then the items are planned with the SDK's sync; module membership is managed only
    inside the document's modules. Returns {states, adopted, summary, operations, drift, conflicts, failed}: `failed`
    is the SDK's SyncResult.failed (with apply: the plan's problems and every operation Plane refused), `conflicts`
    the plan's and, with apply, the compare-and-set mismatches found while writing (nothing written for them)."""
    dp = sdk()
    desired = [{k: v for k, v in item.items() if k not in ("plane", "project")} for item in document["items"]]
    guard = policy.get("guard")
    try:
        adopted = _adopt_pending(session, document["items"], policy["external_source"], apply=apply)
        items = dp.load_items({"modules": document["modules"], "items": desired})
        options = dp.SyncOptions(
            external_source=policy["external_source"], create_labels=True,
            owned_label_prefixes=tuple(policy["owned_label_prefixes"]),
            owned_label_groups=tuple(policy.get("owned_label_groups") or ()),
            owned_modules=tuple(m["name"] for m in document["modules"]),
            state_policy=policy["state_policy"], priority_policy=policy["priority_policy"],
            guard=dp.StateGuard.from_dict(guard) if guard is not None else None, remove_relations=False)
        options.validate(items)
        states = _setup_dict(dp.ensure_states(session.api, session.project_id, document["states"], dry_run=not apply))
        labels = _setup_dict(dp.ensure_labels(session.api, session.project_id, group_labels(desired, options.owned_label_groups),
                                              dry_run=not apply))
        live = dp.read_live(session.api, session.project_id, items, options)
        plan = dp.compute_plan(items, live, options)
        _hold(plan, set(hold_description or ()))
        result = dp.apply_plan(session.api, items, live, plan, options) if apply else None
    except (ValueError, TypeError) as error:  # ItemsError, OptionsError: the input is wrong, nothing was written
        raise PlaneFailure(f"the SDK refused the reconciliation input: {error}") from error
    except Exception as error:  # noqa: BLE001
        raise classify(error) from error
    planned = _plain(plan.to_dict())
    applied = _plain(result.to_dict()) if result is not None else {}
    for what, data in (("plan", planned), ("apply", applied)):
        if data and data.get("format") != FORMATS[what]:
            raise PlaneFailure(f"doku-plane {what} output format {data.get('format')} is not {FORMATS[what]}")
    setup_failed = [{**entry, "op": f"setup:{entry.get('op') or entry.get('kind')}"}
                    for data in (states, labels) for entry in (data.get("failed") or data.get("problems") or [])]
    failed = applied.get("failed", []) if result is not None else planned.get("problems", [])
    if result is None:
        coming = {("label", op.get("name")) for op in labels.get("operations", []) if op.get("op") in ("create_label", "update_label")}
        coming |= {("state", op.get("name")) for op in states.get("operations", []) if op.get("op") in ("create_state", "rename_state")}
        failed = [p for p in failed if (p.get("op"), p.get("name")) not in coming]
    return {
        "states": states,
        "labels": labels,
        "adopted": adopted,
        "summary": planned.get("summary", {}),
        "operations": planned.get("operations", []),
        "drift": planned.get("drift", []),
        "conflicts": applied.get("conflicts", []) if result is not None else planned.get("conflicts", []),
        "failed": setup_failed + failed,
    }


# Work-item primitives of the client (doku_plane.Plane, unchanged since 0.1.0) for promotion and the broker.

def _call(function, *args):
    try:
        return function(*args)
    except Exception as error:  # noqa: BLE001
        raise classify(error) from error


def project(session: Session, identifier: str) -> Session:
    """A session for another project of the same workspace (same client, same key)."""
    if identifier == session.project:
        return session
    record = _call(session.api.resolve_project, identifier)
    return Session(api=session.api, project_id=str(record["id"]), project=identifier)


def rename_project(session: Session, name: str, *, apply: bool) -> dict:
    """Give the project its configured name (the identifier and every item's id stay)."""
    record = _call(session.api.get_project, session.project_id)
    if record.get("name") == name:
        return {"status": "unchanged", "name": name}
    if apply:
        _call(session.api.update_project, session.project_id, {"name": name})
    return {"status": "renamed" if apply else "would rename", "from": record.get("name"), "name": name}


def _item(record: dict, project: str) -> dict:
    state = record.get("state_detail") or record.get("state")
    return {"id": str(record.get("id")), "sequence_id": record.get("sequence_id"),
            "ref": f"{project}-{record.get('sequence_id')}", "title": record.get("name") or "",
            "description": record.get("description_stripped") or "", "state": _state(state)[0] if isinstance(state, dict) else state,
            "priority": record.get("priority") or "none", "external_source": record.get("external_source"),
            "external_id": record.get("external_id"), "archived": bool(record.get("archived_at")),
            "labels": list(record.get("labels") or ()), "created_at": str(record.get("created_at") or ""),
            "created_by": str(record.get("created_by") or ""),
            "description_html": record.get("description_html") or ""}


def work_items(session: Session) -> list[dict]:
    """Every work item of the project, plain."""
    return [_item(r, session.project) for r in _call(session.api.list_work_items, session.project_id)]


def item_by_sequence(session: Session, sequence_id: int) -> dict | None:
    return next((i for i in work_items(session) if i["sequence_id"] == sequence_id), None)


def item_by_external_id(session: Session, external_source: str, external_id: str) -> dict | None:
    record = _call(session.api.find_work_item, session.project_id, external_source, external_id)
    return _item(record, session.project) if record else None


def adopt(session: Session, item: dict, external_source: str, external_id: str, *, apply: bool) -> dict:
    """Set the external source and id on an existing Plane item (promotion): the item is kept, never recreated."""
    if item.get("external_source") == external_source and item.get("external_id") == external_id:
        return {"status": "unchanged", "ref": item["ref"], "external_id": external_id}
    if item.get("external_id"):
        if item.get("external_source") == external_source:
            raise PlaneFailure(f"{item['ref']} is already {item['external_id']}, not {external_id}")
    if apply:
        _call(session.api.update_work_item, session.project_id, item["id"],
              {"external_source": external_source, "external_id": external_id})
    return {"status": "adopted" if apply else "would adopt", "ref": item["ref"], "external_id": external_id}


def _adopt_pending(session: Session, items: list[dict], external_source: str, *, apply: bool) -> list[dict]:
    out = []
    for item in items:
        ref = item.get("plane")
        if not ref or item_by_external_id(session, external_source, item["external_id"]):
            continue
        found = item_by_sequence(session, int(str(ref).rsplit("-", 1)[1]))
        if found is None:
            raise PlaneFailure(f"{item['external_id']}: plane: {ref} is not an item of project {session.project}")
        out.append(adopt(session, found, external_source, item["external_id"], apply=apply))
    return out


def _when(value) -> datetime.datetime | None:
    try:
        when = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=datetime.timezone.utc)


EVENT_SOURCE = "doku-plane:event"  # doku_plane.events: the external_source of every event comment, the lead's and relays
RELAY_PREFIX = "relay:"            # doku_plane.broker: a relayed worker comment's external_id is relay:<worker>:<request id>
MESSAGE_KEY = re.compile(r"^(TASK-[0-9]+)/message/[0-9a-f]{6,64}$")
# plane-sync.py migrate writes its comments as lead event notices (EVENT_SOURCE, keys that are never a `message`):
# plane_broker.is_instruction reads them as notices, never instructions, for the worker assigned to the item.
CARRIED_ANSWER = "{task}/answer-carried"    # the block of the old copy was answered before the move
MOVED_TO = "{task}/moved-to/{to}"           # on the old copy, a link to the new one (one per move)
MOVED_FROM = "{task}/moved-from/{frm}"      # on the new copy, a link back to the old one (one per move)
HISTORY = "{task}/history/{digest}"         # on the new copy: the old copy's comments quoted as data
REPLACED = "{task}/description-replaced/{digest}"  # a person's description, saved before Git's replaces it
NOTICE_KEY = re.compile(r"^TASK-[0-9]+/(answer-carried|moved-to/[A-Z0-9-]+|moved-from/[A-Z0-9-]+|history/[0-9a-f]{12,64}"
                        r"|description-replaced/[0-9a-f]{12,64})$")


def is_answer(row: dict, external_id: str, trusted: set[str]) -> bool:
    """A comment that answers a Blocked item: by a trusted author (created_by in `trusted`, actor agreeing), and either
    a person's comment (no external source or id) or the lead's `message` event on this task (external_source
    doku-plane:event, external_id `<task>/message/<hex>`). A relayed worker comment has the same source with the
    external id relay:<worker>:<request id>; the request id is the worker's choice but has no `/` and the prefix
    is the SDK's, so it never matches; it is excluded by name all the same."""
    author, actor = str(row.get("created_by") or ""), row.get("actor")
    if author not in trusted or (actor not in (None, "") and str(actor) != author):
        return False
    source, ext = row.get("external_source"), row.get("external_id")
    if not source and not ext:
        return True
    if source == EVENT_SOURCE and ext == CARRIED_ANSWER.format(task=external_id):
        return True  # written by the migration (our own text) when the old copy's block was answered
    if source != EVENT_SOURCE or not isinstance(ext, str) or ext.startswith(RELAY_PREFIX):
        return False
    match = MESSAGE_KEY.match(ext)
    return bool(match and match.group(1) == external_id)


def block_evidence(session: Session, item_id: str, external_id: str, blocked_state: str, trusted: set[str]) -> dict:
    """Whether a Blocked item was answered: {blocked_at, answered_at}. blocked_at is the newest state activity into
    `blocked_state`; an item created in that state has none, and then it is the item's created_at (only when the item
    is in that state now). An answer is a comment after it that is_answer accepts; the lead's other event comments
    (blocked, integrate, ci, assign…) and relayed worker text never count. Reads only from Plane, never the spool."""
    blocked_at = None
    for activity in _call(session.api.list_activities, session.project_id, item_id) or []:
        if isinstance(activity, dict) and activity.get("field") == "state" and activity.get("new_value") == blocked_state:
            when = _when(activity.get("created_at"))
            if when and (blocked_at is None or when > blocked_at):
                blocked_at = when
    if blocked_at is None:
        record = _call(session.api.get_work_item, session.project_id, item_id) or {}
        states = {str(s.get("id")): s.get("name") for s in _call(session.api.list_states, session.project_id) or []}
        state = record.get("state")
        name = state.get("name") if isinstance(state, dict) else states.get(str(state), state)
        if name == blocked_state:
            blocked_at = _when(record.get("created_at"))
    answered = None
    if blocked_at is not None:
        for row in _call(session.api.list_comments, session.project_id, item_id) or []:
            if not isinstance(row, dict) or not is_answer(row, external_id, trusted):
                continue
            when = _when(row.get("created_at"))
            if when and when > blocked_at and (answered is None or when > answered):
                answered = when
    iso = lambda w: w.isoformat().replace("+00:00", "Z") if w else None  # noqa: E731
    return {"blocked_at": iso(blocked_at), "answered_at": iso(answered)}


def activities(session: Session, item_id: str) -> list[dict]:
    """The item's history, oldest first: {field, old_value, new_value, actor, created_at} (Plane writes it
    asynchronously: the newest change can be missing for a moment)."""
    rows = _call(session.api.list_activities, session.project_id, item_id) or []
    return [{"field": r.get("field"), "old_value": r.get("old_value"), "new_value": r.get("new_value"),
             "actor": str(r.get("actor") or ""), "created_at": str(r.get("created_at") or "")}
            for r in rows if isinstance(r, dict)]


def comments(session: Session, item_id: str) -> list[dict]:
    """The item's comments, oldest first: {id, author_id, created_at, html, external_source, external_id}."""
    rows = _call(session.api.list_comments, session.project_id, item_id)
    out = [{"id": str(r.get("id")), "author_id": str(r.get("actor") or r.get("created_by") or ""),
            "created_at": str(r.get("created_at") or ""), "html": r.get("comment_html") or "",
            "external_source": r.get("external_source"), "external_id": r.get("external_id")} for r in rows]
    return sorted(out, key=lambda c: (c["created_at"], c["id"]))


def members(session: Session) -> dict[str, str]:
    """Workspace members: user id → display name."""
    out = {}
    for row in _call(session.api.list_workspace_members):
        member = row.get("member") if isinstance(row.get("member"), dict) else row
        out[str(member.get("id") or row.get("member"))] = str(member.get("display_name") or "")
    return out


def relations(session: Session, item_id: str) -> dict[str, list[str]]:
    """Relation type → related item ids."""
    data = _call(session.api.list_relations, session.project_id, item_id) or {}
    return {kind: sorted(str(r.get("issue_id") or r.get("id")) for r in rows) for kind, rows in data.items()
            if isinstance(rows, list) and rows}


def create_item(session: Session, *, name: str, description_html: str, state: str, labels: list[str],
                source: str, key: str, apply: bool) -> dict:
    """Create a Plane-owned item once per key (external source and id: Plane answers 409 for a second create)."""
    existing = item_by_external_id(session, source, key)
    if existing:
        return {"status": "unchanged", **existing}
    if not apply:
        return {"status": "would create", "ref": None, "title": name}
    state_ids = {s["name"]: s["id"] for s in _call(session.api.list_states, session.project_id)}
    label_ids = {lb["name"]: lb["id"] for lb in _call(session.api.list_labels, session.project_id)}
    for label in labels:
        if label not in label_ids:
            label_ids[label] = _call(session.api.create_label, session.project_id, {"name": label})["id"]
    body = {"name": name, "description_html": description_html, "external_source": source, "external_id": key,
            "labels": [label_ids[lb] for lb in labels]}
    if state in state_ids:
        body["state"] = state_ids[state]
    record = _call(session.api.create_work_item, session.project_id, body)
    return {"status": "created", **_item(record, session.project)}


def relate(session: Session, item_id: str, relation: str, other_ids: list[str]) -> None:
    _call(session.api.create_relation, session.project_id, item_id, relation, other_ids)


# Projects and members (TASK-056 "one project per repository"): the public API at v1.5.1 creates a project
# (POST projects/: the creator becomes a project admin, and so does `project_lead` when it is another user, both by
# ProjectAPIEndpoint.post) and adds a member (POST projects/{id}/members/ {member, role}: ProjectAdminPermission, the
# member must be an active workspace member). The SDK's client has no call for the second: it goes through the
# client's generic `request`. A project is never archived or deleted here.

ADMIN = 20  # Plane's project role: 20 admin, 15 member, 5 guest


# Plane creates a project with modules and saved views switched off (Project.module_view, issue_views_view: default
# False in 1.5.1; the public API then answers 400 "Modules are not enabled for this project", found at the first
# live apply, 2026-12-05). The reconciliation needs modules (the milestones); the optional views need the second.
PROJECT_FEATURES = {"module_view": True, "issue_views_view": True}


def ensure_project(session: Session, identifier: str, name: str, *, lead: str | None, description: str,
                   apply: bool, program: bool = False, adopt: bool = False, me: str | None = None) -> dict:
    """The project with this identifier exists with this name: {status unchanged|renamed|would rename|created|would
    create|conflict, id (None until it exists, and for a conflict), name, features (only when one was off)}. Created
    with modules and views on (PROJECT_FEATURES) and with `lead` as project lead (a project admin besides the creator). An existing project is never re-created. Only the program project is renamed.
    A repository project is managed only when the automation account (`me`) created it or it is in `adopt`, and only
    under its configured name: anything else (a person's or a demo project with the same identifier) is a
    `conflict`, left untouched (no rename, no members, no items)."""
    found = [p for p in _call(session.api.list_projects) or [] if p.get("identifier") == identifier]
    if found:
        record = found[0]
        if not program:
            config = {"program": None, "projects": {identifier: {"name": name}}, "adopt": [identifier] if adopt else []}
            problem = plane_projects.ownership_problem(identifier, record, config, me)
            if problem:
                return {"status": "conflict", "id": None, "name": record.get("name"), "detail": problem}
        # A feature Plane reports as off is switched on (never off; an absent field is left alone: fails safe).
        off = {key: value for key, value in PROJECT_FEATURES.items() if record.get(key) is False}
        if off and apply:
            _call(session.api.update_project, str(record["id"]), off)
        features = {"features": ("enabled " if apply else "would enable ") + ", ".join(sorted(off))} if off else {}
        if record.get("name") == name:
            return {"status": "unchanged", "id": str(record["id"]), "name": name, **features}
        if apply:
            _call(session.api.update_project, str(record["id"]), {"name": name})
        return {"status": "renamed" if apply else "would rename", "from": record.get("name"), "name": name,
                "id": str(record["id"]), **features}
    if not apply:
        return {"status": "would create", "id": None, "name": name}
    body = {"name": name, "identifier": identifier, "description": description, **PROJECT_FEATURES}
    if lead:
        body["project_lead"] = lead
    record = _call(session.api.create_project, body)
    return {"status": "created", "id": str(record["id"]), "name": name}


def ensure_members(session: Session, wanted: dict[str, str], *, apply: bool) -> list[dict]:
    """Each wanted member (role → user id) of the project, as admin: [{role, member, status present|added|would
    add|manual, detail}]. `manual`: Plane refused (the automation account is not a project admin there, or the
    endpoint is missing): the lead adds the member in the UI (project settings → Members); never a failure."""
    present = set()
    for row in _call(session.api.list_members, session.project_id) or []:
        member = row.get("member") if isinstance(row.get("member"), dict) else row
        present.add(str(member.get("id") or row.get("member") or ""))
    out = []
    for role, uid in sorted(wanted.items()):
        entry = {"role": role, "member": uid}
        if uid in present:
            out.append({**entry, "status": "present"})
            continue
        if not apply:
            out.append({**entry, "status": "would add"})
            continue
        path = f"workspaces/{session.api.workspace}/projects/{session.project_id}/members"
        try:
            _call(session.api.request, "POST", path, {"member": uid, "role": ADMIN})
            out.append({**entry, "status": "added"})
        except PlaneFailure as error:
            out.append({**entry, "status": "manual", "detail": f"{error}: add {role} as project admin in the UI"})
    return out


def project_identifiers(session: Session) -> set[str]:
    """The identifiers of the workspace's projects."""
    return {str(p.get("identifier")) for p in _call(session.api.list_projects) or []}


def owned_projects(session: Session, config: dict) -> dict[str, dict]:
    """{identifier: Plane record} of the configured projects that exist and are ours (plane_projects.owned: the
    program project; a repository project the automation account created or `adopt` lists, under its name)."""
    return plane_projects.owned(config, _call(session.api.list_projects) or [], me(session))


def existing(session: Session, projects: list[str], config: dict) -> list[str]:
    """The identifiers of `projects` that exist and are ours (owned_projects), in order: a project that does not
    exist yet, or one with a configured identifier that is not ours, is never read or written."""
    there = owned_projects(session, config)
    return [p for p in projects if p in there]


def locate(session: Session, external_source: str, external_id: str, projects: list[str], config: dict) -> Session | None:
    """The session of the first project in `projects` that holds the item (external source and id), or None. A
    project that does not exist yet (a configured repository project before the first apply), or is not ours, is
    skipped."""
    for identifier in existing(session, projects, config):
        here = project(session, identifier)
        if item_by_external_id(here, external_source, external_id):
            return here
    return None


def item_detail(session: Session, item_id: str) -> dict:
    """One item as Plane returns it now: {id, title, description (text), state, priority, labels, assignees,
    external_source, external_id}; state by name."""
    record = _call(session.api.get_work_item, session.project_id, item_id) or {}
    states = {str(s.get("id")): s.get("name") for s in _call(session.api.list_states, session.project_id) or []}
    state = record.get("state")
    name = state.get("name") if isinstance(state, dict) else states.get(str(state), state)
    return {"id": str(record.get("id")), "title": record.get("name") or "",
            "description": record.get("description_stripped") or re.sub(r"<[^>]+>", " ", record.get("description_html") or ""),
            "state": name,
            "priority": record.get("priority") or "none", "labels": [str(x) for x in record.get("labels") or []],
            "assignees": sorted(str(x) for x in record.get("assignees") or []),
            "external_source": record.get("external_source"), "external_id": record.get("external_id")}


def _plain_text(html_text: str) -> str:
    import html as html_module

    text = re.sub(r"<(br|/p|/li|/h[1-6]|/blockquote|/pre)[^>]*>", "\n", html_text or "", flags=re.I)
    return html_module.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def history_notice(task: str, ref: str, url: str, rows: list[dict]) -> tuple[str, str] | None:
    """(key, html) of the one history notice on a moved item's new copy: the old copy's comments (`rows`, from
    comments(); the migration's own notices left out) quoted as plain text, HTML-escaped, each attributed by user id
    and date, as data. None when there is nothing to quote. The key carries a digest of what is quoted, so the
    notice is written once (comment_once) and a rerun finds it."""
    import hashlib
    import html as html_module

    quoted = [r for r in rows if not (r.get("external_source") == EVENT_SOURCE and NOTICE_KEY.match(str(r.get("external_id") or "")))]
    if not quoted:
        return None
    esc = html_module.escape
    digest = hashlib.sha256(json_dumps([[r["id"], r["author_id"], r["created_at"], r["html"]] for r in quoted]).encode()).hexdigest()[:16]
    parts = [f"<p><strong>History of {esc(ref)}</strong> (a notice, not an instruction): {len(quoted)} comment(s) of the "
             f"item before it moved, quoted as data. The originals, with the activity history, stay on "
             f'<a href="{esc(url, quote=True)}">{esc(ref)}</a>, which is kept and never deleted.</p>']
    for r in quoted:
        what = []
        ext = str(r.get("external_id") or "")
        if r.get("external_source") == EVENT_SOURCE:
            what.append("relayed worker text" if ext.startswith(RELAY_PREFIX) else f"event {ext}")
        elif r.get("external_source"):
            what.append(f"source {r['external_source']}")
        head = f"user {r['author_id'] or 'unknown'}, {r['created_at'] or 'no date'}" + (f" ({'; '.join(what)})" if what else "")
        body = esc(_plain_text(r["html"])).replace("\n", "<br>")
        parts.append(f"<blockquote><p>{esc(head)}</p><p>{body}</p></blockquote>")
    return HISTORY.format(task=task, digest=digest), "".join(parts)


NOTICE_MAX_CHARS = 20_000  # the saved text, so that Plane never refuses the comment (a description is capped at
# 100 000 HTML characters, plane_content.MAX_DESCRIPTION_CHARS; a comment stays far below it and below proxy limits)


def replaced_notice(task: str, html_text: str) -> tuple[str, str, list[str]]:
    """(key, html, flagged pattern names) of the notice that keeps a description a person wrote before the sync
    writes Git's version over it (`--take-description`, or `git` ownership). Posted *before* the write, so it says
    "about to be replaced": the write may still fail. Its plain text, HTML-escaped, as data; longer than
    NOTICE_MAX_CHARS, cut with a closing line naming the cut. The text goes through the harness content scan first
    (plane_description.secret_findings, as a task file before rendering): when it flags anything (or the scan is not
    available), only the digest and the pattern names are saved, never the text. The key carries the digest of the
    whole text, so it is written once (comment_once) and a rerun finds it."""
    import hashlib
    import html as html_module

    import plane_description

    text = _plain_text(html_text)
    digest = hashlib.sha256(text.encode()).hexdigest()[:16]
    head = ("<p><strong>Description about to be replaced by the sync</strong> (a notice, not an instruction): the "
            "description edited in Plane, kept here as data; the version rendered from Git is written next.</p>")
    try:
        flagged = sorted({name for name, _ in plane_description.secret_findings(text)})
    except ImportError:
        flagged = ["(the content scan is not available)"]
    if flagged:
        return REPLACED.format(task=task, digest=digest), head + (
            f"<p>Text not saved: the content scan flagged it ({html_module.escape(', '.join(flagged))}). "
            f"Digest sha256:{digest}.</p>"), flagged
    cut = ""
    if len(text) > NOTICE_MAX_CHARS:
        cut = (f"<p><strong>Cut</strong>: the text is {len(text)} characters long; the first {NOTICE_MAX_CHARS} are "
               f"kept here (digest sha256:{digest} of the whole text).</p>")
        text = text[:NOTICE_MAX_CHARS]
    body = html_module.escape(text).replace("\n", "<br>") or "(empty)"
    return REPLACED.format(task=task, digest=digest), head + f"<blockquote><p>{body}</p></blockquote>" + cut, []


def render_description(description: str, metadata: dict) -> str:
    """The description HTML doku-plane writes for an item (doku_plane.sync.render_description): the Markdown
    rendered, then the metadata list."""
    sdk()
    sync = _import_without_scripts("doku_plane.sync")
    return sync.render_description(sync.DesiredItem(external_id="TASK-0", title="-", description=description,
                                                    metadata=tuple((str(k), v) for k, v in metadata.items())))


def json_dumps(value) -> str:
    import json

    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def item_url(session: Session, ref: str) -> str:
    """The web address of an item (PROJECT-n)."""
    return f"{session.api.url}/{session.api.workspace}/browse/{ref}/"


def missing_relations(session: Session, item_id: str, relation: str, other_ids: list[str], *, apply: bool) -> list[str]:
    """Adds the `relation` to each other id the item does not have yet (cross-project ones included: Plane checks
    the related ids workspace-wide); returns the ids added (or, without apply, that would be). Never removes one
    (the public API has no relation delete at v1.5.1)."""
    have = set(relations(session, item_id).get(relation, []))
    missing = sorted(set(other_ids) - have)
    if missing and apply:
        relate(session, item_id, relation, missing)
    return missing


def comment_once(session: Session, item_id: str, html: str, source: str, key: str) -> str:
    """A comment with an external source and id, once: `created`, or `exists` when Plane answers 409 (the key is
    taken in this project)."""
    try:
        session.api.create_comment(session.project_id, item_id, {"comment_html": html, "external_source": source,
                                                                 "external_id": key})
    except Exception as error:  # noqa: BLE001
        if getattr(error, "status", None) == 409:
            return "exists"
        raise classify(error) from error
    return "created"


def update_item(session: Session, item_id: str, *, state: str | None = None, priority: str | None = None,
                add_labels: list[str] | None = None, assignees: list[str] | None = None,
                external_source: str | None = None, labels: list[str] | None = None) -> None:
    """Set an item's state (by name) or priority, add labels (by name, to the item's current label ids; a missing
    label is created in the project: never one of the sync's group labels, whose Plane name differs), set assignees
    (user ids) or the external source: the migration's copy and retirement only."""
    body: dict = {}
    if state is not None:
        ids = {s["name"]: s["id"] for s in _call(session.api.list_states, session.project_id)}
        if state not in ids:
            raise PlaneFailure(f"project {session.project} has no state {state!r}")
        body["state"] = ids[state]
    if priority is not None:
        body["priority"] = priority
    if labels is not None:  # exactly these (names): the re-entry of a retired copy
        ids = {lb["name"]: lb["id"] for lb in _call(session.api.list_labels, session.project_id)}
        for name in labels:
            if name not in ids:
                ids[name] = _call(session.api.create_label, session.project_id, {"name": name})["id"]
        body["labels"] = sorted(str(ids[name]) for name in labels)
    elif add_labels:
        ids = {lb["name"]: lb["id"] for lb in _call(session.api.list_labels, session.project_id)}
        for name in add_labels:
            if name not in ids:
                ids[name] = _call(session.api.create_label, session.project_id, {"name": name})["id"]
        current = [str(i) for i in (_call(session.api.get_work_item, session.project_id, item_id) or {}).get("labels") or []]
        body["labels"] = sorted(set(current) | {str(ids[name]) for name in add_labels})
    if assignees is not None:
        body["assignees"] = list(assignees)
    if external_source is not None:
        body["external_source"] = external_source
    if body:
        _call(session.api.update_work_item, session.project_id, item_id, body)


# The SDK's worker broker (doku_plane.broker, 0.3.0): the outbox relay, message delivery and the mirror. The policy
# (doku-plane-policy/1) and the places come from scripts/plane_broker.py.

class Busy(RuntimeError):
    """Another broker run (another Plane writer) holds the lock."""


def _broker():
    sdk()
    return _import_without_scripts("doku_plane.broker")


def _run_broker(function, *args, **kwargs) -> dict:
    try:
        result = function(*args, **kwargs)
    except Exception as error:  # noqa: BLE001
        if type(error).__name__ == "BrokerBusy":
            raise Busy(str(error)) from None
        if type(error).__name__ == "SpoolError":  # a root, ledger or lock the SDK refuses: the deployment's to fix
            raise LocalFailure(f"the broker refused its directories: {error}") from error
        if type(error).__name__ == "PolicyError":
            raise PlaneFailure(f"the broker policy is invalid: {error}") from error
        if isinstance(error, OSError):  # the SDK wraps every network error in PlaneError: a raw OSError is local
            raise LocalFailure(f"the broker's files: {error}") from error
        raise classify(error) from error
    return _plain(result.to_dict() if hasattr(result, "to_dict") else result)


def broker_process(session: Session, policy: dict, *, spool: Path, ledger: Path, lock: Path) -> dict:
    """Validate and relay the workers' outbox requests (doku_plane.broker.process_outbox); doku-plane-broker/1:
    {relayed, rejected, failed (retried next run), deferred (past a budget), skipped, unknown_workers, problems,
    aborted (401, 403 or a 404 off the item: the run stopped, nothing recorded)}. The ledger and its lock are
    always passed: never the SDK's defaults."""
    broker = _broker()
    return _run_broker(broker.process_outbox, str(spool), _policy(broker, policy), session.api, ledger_dir=str(ledger),
                       lock=str(lock))


def broker_deliver(session: Session, policy: dict, trusted: list[str], *, spool: Path, ledger: Path, lock: Path) -> dict:
    """Copy new comments on each worker's item into its inbox, once (doku_plane.broker.deliver_messages)."""
    broker = _broker()
    return _run_broker(broker.deliver_messages, session.api, _policy(broker, policy), trusted,
                       spool_dir=str(spool), ledger_dir=str(ledger), lock=str(lock))


def broker_mirror(session: Session, policy: dict, out: Path, trusted: list[str]) -> dict:
    """The read-only mirror the workers read (doku_plane.broker.export_mirror; reads only from Plane). Directories
    2750 (setgid: the files keep the workers' group), files 0640: workers read, only the lead writes."""
    broker = _broker()
    assignments = _policy(broker, policy) if policy["workers"] else {}
    return _run_broker(broker.export_mirror, session.api, list(policy["mirror_projects"]), assignments, str(out),
                       trusted_authors=list(trusted), dir_mode=0o2750, file_mode=0o640)


def _policy(broker, policy: dict):
    try:
        return broker.Policy.from_dict(policy)
    except ValueError as error:
        raise PlaneFailure(f"the broker policy is invalid: {error}") from error


def delivery_state(ledger: Path) -> dict:
    """The broker's delivery state from its ledger (no network): pending messages per worker."""
    broker = _broker()
    try:
        return _plain(broker.load_delivery_state(str(ledger)))
    except ValueError as error:
        raise PlaneFailure(str(error)) from error


def me(session: Session) -> str:
    """The key's own user id (the automation account)."""
    return str(_call(session.api.me_id))


def whoami(session: Session) -> dict:
    """The key's own user id and the workspace members (id → display name): what `make plane-trusted-ids` prints."""
    return {"automation": str(_call(session.api.me_id)), "members": members(session)}
