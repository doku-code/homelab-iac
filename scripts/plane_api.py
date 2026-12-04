"""The only module of homelab-iac that calls the doku-plane SDK (TASK-056, docs/guides/plane.md).

Written against the doku-plane 0.2.0 interface (TASK-063: `doku_plane.board`, `doku_plane.events`, the guarded
sync options, `ensure_states`). When the release lands, adapt the calls here and nowhere else: the scripts
(plane-sync.py, plane-board.py, plane-task.py) see only plain dictionaries and the two exceptions below.

- `Unreachable`: Plane cannot be reached or is overloaded (no connection, timeout, HTTP 429 or 5xx after the
  SDK's own bounded retries), or no API key is in the environment. Callers queue or fail visibly.
- `PlaneFailure`: Plane answered and refused (4xx), or the SDK is missing or too old. Never queued.

The API key is read by the SDK from PLANE_API_KEY (environment only); this module never reads its value.
"""
from __future__ import annotations

import dataclasses
import importlib
import os
from typing import Any

REQUIRED = (0, 2, 0)


class Unreachable(RuntimeError):
    """Plane is not reachable now; the operation may be retried later."""


class PlaneFailure(RuntimeError):
    """Plane (or the SDK) refused the operation; retrying will not help."""


@dataclasses.dataclass
class Session:
    api: Any
    project_id: str
    project: str


def _version(text: str) -> tuple[int, ...]:
    return tuple(int("".join(c for c in part if c.isdigit()) or 0) for part in str(text).split(".")[:3])


def sdk():
    """The doku_plane package, at least REQUIRED (the pinned version is requirements-doku.txt's)."""
    try:
        module = importlib.import_module("doku_plane")
    except ImportError as error:
        raise PlaneFailure("doku-plane is not installed (make setup-controller)") from error
    installed = getattr(module, "__version__", "0")
    if _version(installed) < REQUIRED:
        raise PlaneFailure(f"doku-plane {'.'.join(map(str, REQUIRED))} or newer is required (installed {installed})")
    return module


def classify(error: BaseException) -> RuntimeError:
    """An SDK or network error as Unreachable (transient) or PlaneFailure (permanent)."""
    if isinstance(error, (Unreachable, PlaneFailure)):
        return error
    status = getattr(error, "status", None)
    reason = getattr(error, "reason", "") or str(error)
    if isinstance(error, (OSError, TimeoutError)) or (
            type(error).__name__ == "PlaneError" and (status is None or status == 429 or status >= 500)):
        return Unreachable(f"Plane unreachable ({status or 'no answer'}): {reason}")
    return PlaneFailure(f"Plane refused ({status or type(error).__name__}): {reason}")


def connect(url: str, workspace: str, project: str) -> Session:
    if not os.environ.get("PLANE_API_KEY"):
        raise Unreachable("PLANE_API_KEY is not in the environment (run through doku-secrets run /plane)")
    dp = sdk()
    try:
        api = dp.Plane.from_environment(url, workspace)
        record = api.resolve_project(project)
    except Exception as error:  # noqa: BLE001 - every SDK error is classified, none is swallowed
        raise classify(error) from error
    return Session(api=api, project_id=str(record["id"]), project=project)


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
    board = importlib.import_module("doku_plane.board")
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
            "state": name, "state_group": group, "priority": item.priority or "none", "cycle": item.cycle,
            "modules": sorted(item.modules or ()), "assignees": sorted(item.assignees or ()),
            "labels": sorted(item.labels or ()), "updated_at": str(item.updated_at or ""),
            "updated_by": item.updated_by, "ready_rank": rank.get(item.external_id),
        })
    return sorted(out, key=lambda i: str(i["external_id"]))


def transition(session: Session, external_source: str, external_id: str, *, to_state: str,
               expect_states: list[str] | None, add_labels=(), remove_labels=(), comment: str | None = None,
               event_key: str, dry_run: bool = False) -> dict:
    """One guarded, compare-and-set state change (doku_plane.events.transition). Returns
    {status: applied|unchanged|conflict|refused, before, after, detail}."""
    sdk()
    events = importlib.import_module("doku_plane.events")
    try:
        result = events.transition(session.api, session.project_id, external_source, external_id, to_state=to_state,
                                   expect_states=list(expect_states) if expect_states is not None else None,
                                   add_labels=tuple(add_labels), remove_labels=tuple(remove_labels), comment=comment,
                                   event_key=event_key, dry_run=dry_run)
    except Exception as error:  # noqa: BLE001
        raise classify(error) from error
    return {"status": result.status, "before": _plain(result.before), "after": _plain(result.after),
            "detail": _plain(result.detail)}


def reconcile(session: Session, document: dict, policy: dict, *, apply: bool) -> dict:
    """Plan (with apply: also run) the reconciliation of plane-sync.py's desired document under the policy
    {external_source, owned_label_prefixes, state_policy own|guarded, priority_policy own|create-only, guard}.

    States are ensured first (renames keep their ids), then the items are planned with the SDK's sync; module
    membership is managed only inside the document's modules. Returns
    {states, summary, operations, drift, conflicts, failures}."""
    dp = sdk()
    try:
        items = dp.load_items({"modules": document["modules"], "items": document["items"]})
        options = dp.SyncOptions(
            external_source=policy["external_source"], create_labels=True,
            owned_label_prefixes=tuple(policy["owned_label_prefixes"]),
            owned_modules=tuple(m["name"] for m in document["modules"]),
            state_policy=policy["state_policy"], priority_policy=policy["priority_policy"],
            guard=policy.get("guard"), remove_relations=False)
        options.validate(items)
        states = dp.ensure_states(session.api, session.project_id, document["states"], dry_run=not apply)
        live = dp.read_live(session.api, session.project_id, items, options)
        plan = dp.compute_plan(items, live, options)
        result = dp.apply_plan(session.api, items, live, plan, options) if apply else None
    except (ValueError, TypeError) as error:  # ItemsError, OptionsError: the input is wrong, nothing was written
        raise PlaneFailure(f"the SDK refused the reconciliation input: {error}") from error
    except Exception as error:  # noqa: BLE001
        raise classify(error) from error
    planned = _plain(plan.to_dict())
    return {
        "states": _plain(states),
        "summary": planned.get("summary", {}),
        "operations": planned.get("operations", []),
        "drift": planned.get("drift", []),
        "conflicts": planned.get("conflicts", []),
        "failures": _plain(result.to_dict()).get("failures", []) if result is not None else [],
    }
