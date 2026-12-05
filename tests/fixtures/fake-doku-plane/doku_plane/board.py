"""Fake doku_plane.board (0.2.0 interface)."""
from __future__ import annotations

import dataclasses

from . import PRIORITY_RANK, call, external_id_of, in_project, load, project_ident, save


@dataclasses.dataclass
class BoardItem:
    external_id: str
    id: str
    title: str
    sequence_id: int
    state: tuple
    priority: str
    cycle: str | None
    modules: list
    assignees: list
    labels: list
    updated_at: str
    updated_by: str
    cycle_active: bool = False


def read_board(api, project_id: str, external_source: str) -> list[BoardItem]:
    store = load()
    call(store, "read_board")
    save(store)
    groups = {s["name"]: s["group"] for s in store["states"]}
    ident = project_ident(store, project_id)
    return [BoardItem(external_id=external_id_of(key, item), id=item["id"], title=item.get("title", ""), sequence_id=item.get("sequence_id", n + 1),
                      state={"name": item["state"], "group": groups.get(item["state"])},
                      priority=item["priority"], cycle=item.get("cycle"), modules=item["modules"],
                      assignees=item.get("assignees", []), labels=item["labels"], updated_at=str(item["updated_at"]),
                      updated_by=item.get("updated_by", ""), cycle_active=bool(item.get("cycle_active")))
            for n, (key, item) in enumerate(sorted(store["items"].items()))
            if external_id_of(key, item) and in_project(item, ident) and item.get("external_source", external_source) == external_source]


def ready(items: list[BoardItem], *, ready_state: str, agent_prefix: str = "agent:") -> list[BoardItem]:
    found = [i for i in items if i.state["name"] == ready_state and not any(lb.startswith(agent_prefix) for lb in i.labels)]
    return sorted(found, key=lambda i: (PRIORITY_RANK.get(i.priority, 9), not i.cycle_active, i.external_id))
