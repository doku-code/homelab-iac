"""Fake doku_plane.board (0.2.0 interface)."""
from __future__ import annotations

import dataclasses

from . import PRIORITY_RANK, call, load, save


@dataclasses.dataclass
class BoardItem:
    external_id: str
    id: str
    sequence_id: int
    state: tuple
    priority: str
    cycle: str | None
    modules: list
    assignees: list
    labels: list
    updated_at: str
    updated_by: str


def read_board(api, project_id: str, external_source: str) -> list[BoardItem]:
    store = load()
    call(store, "read_board")
    save(store)
    groups = {s["name"]: s["group"] for s in store["states"]}
    return [BoardItem(external_id=key, id=item["id"], sequence_id=n + 1, state=(item["state"], groups.get(item["state"])),
                      priority=item["priority"], cycle=item.get("cycle"), modules=item["modules"],
                      assignees=item.get("assignees", []), labels=item["labels"], updated_at=str(item["updated_at"]),
                      updated_by=item.get("updated_by", "")) for n, (key, item) in enumerate(sorted(store["items"].items()))]


def ready(items: list[BoardItem], *, ready_state: str, agent_prefix: str = "agent:") -> list[BoardItem]:
    found = [i for i in items if i.state[0] == ready_state and not any(lb.startswith(agent_prefix) for lb in i.labels)]
    return sorted(found, key=lambda i: (PRIORITY_RANK.get(i.priority, 9), i.cycle is None, i.external_id))
