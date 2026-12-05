"""Fake doku_plane.events (0.2.0 interface): compare-and-set transitions, idempotent by event key."""
from __future__ import annotations

import dataclasses

from . import call, in_project, item_in, load, new_comment, project_ident, save, record_state


@dataclasses.dataclass
class EventResult:
    status: str
    before: dict | None
    after: dict | None
    detail: str
    error: dict | None = None  # {"op", "status", "reason"} when status is "failed"


def _view(item: dict) -> dict:
    return {"state": item["state"], "labels": sorted(item["labels"]), "updated_at": str(item["updated_at"])}


def transition(api, project_id, external_source, external_id, *, to_state, expect_states=None, add_labels=(),
               remove_labels=(), comment=None, event_key, dry_run=False, create_labels=True,
               exclusive_label_prefix=None) -> EventResult:
    store = load()
    call(store, f"transition {external_id} {to_state} {event_key}")
    _, item = item_in(store, project_ident(store, project_id), external_id)
    if item is not None and item.get("external_source", external_source) != external_source:
        item = None
    if store.get("fail_events"):  # the write failed after the SDK's retries (0.2.0 answers `failed`, never raises)
        status = None if store["fail_events"] == "none" else 503 if store["fail_events"] is True else store["fail_events"]
        save(store)
        return EventResult("failed", None, None, f"update_work_item failed ({status})",
                           error={"op": "update_work_item", "status": status, "reason": "injected"})
    if item is None:
        save(store)
        return EventResult("refused", None, None, f"no work item {external_id}")
    if to_state is not None and to_state not in {s["name"] for s in store["states"]}:
        save(store)
        return EventResult("refused", _view(item), None, f"no state {to_state!r}")
    before = _view(item)
    if any(c.get("key") == event_key for c in item["comments"]):
        save(store)
        return EventResult("unchanged", before, before, "event already applied")
    if exclusive_label_prefix:
        mine = [n for n in add_labels if n.startswith(exclusive_label_prefix)]
        held = [n for n in item["labels"] if n.startswith(exclusive_label_prefix) and n not in remove_labels and n not in mine]
        if mine and held:  # 0.2.0: a conflict, after = before
            save(store)
            return EventResult("conflict", before, before, f"the item already carries {', '.join(held)}; nothing written")
    if expect_states is not None and item["state"] not in expect_states:
        save(store)  # 0.2.0: a conflict reports after = before
        return EventResult("conflict", before, before, f"state is {item['state']!r}, expected one of {expect_states}")
    if external_id in store["race"]:  # a person edits the item between our read and our write
        store["race"].remove(external_id)
        store["clock"] += 1
        item["updated_at"] = store["clock"]
        save(store)
        return EventResult("conflict", before, _view(item), "updated_at moved between read and write")
    if dry_run:
        save(store)
        return EventResult("applied", before, None, "dry run: nothing written")
    store["clock"] += 1
    if to_state is not None:
        if to_state != item["state"]:
            record_state(store, item, to_state)
        item["state"] = to_state
    item["labels"] = sorted((set(item["labels"]) | set(add_labels)) - set(remove_labels))
    new_comment(store, item, comment, key=event_key)
    item["updated_at"], item["updated_by"] = store["clock"], "lead"
    save(store)
    return EventResult("applied", before, _view(item), "")
