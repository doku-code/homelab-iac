"""Fake doku-plane 0.2.0 for the offline tests (see README.md beside this package). Not the real SDK."""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
from typing import Any

from . import markdown  # the release's renderer, unchanged
from . import sync  # the release's render_description, unchanged

__version__ = "0.3.0"
PRIORITY_RANK = {"urgent": 0, "high": 1, "medium": 2, "low": 3, "none": 4}


class PlaneError(RuntimeError):
    """As the SDK's: a request's error carries method and path (status None: no answer); a local refusal (no key,
    an unknown project, a bad URL) carries neither."""

    def __init__(self, message: str, *, method: str = "", path: str = "", status: int | None = None, reason: str = ""):
        super().__init__(message)
        self.method, self.path, self.status, self.reason = method, path, status, reason or message


def store_path() -> Path:
    """FAKE_PLANE_STORE, or a file FAKE_PLANE_STORE beside the package (for a caller that clears the environment)."""
    beside = Path(__file__).resolve().parents[1] / "FAKE_PLANE_STORE"
    return Path(os.environ.get("FAKE_PLANE_STORE") or beside.read_text().strip())


# The projects that exist before the first reconciliation (as live: the program project and a sandbox); the
# repository projects are created by plane-sync.py (create_project). FAKE_PLANE_PROJECTS overrides (comma-separated).
PROJECTS = ("HOMEL", "SYNCTEST")
LEAD = "aaaaaaaa-0000-4000-8000-000000000001"


def load() -> dict:
    path = store_path()
    store = json.loads(path.read_text()) if path.exists() else {}
    store.setdefault("project", {"id": "p-1", "identifier": "HOMEL"})
    existing = tuple(filter(None, os.environ.get("FAKE_PLANE_PROJECTS", "").split(","))) or PROJECTS
    # A project that exists before the test was created by the automation account (the key's user, LEAD), as if
    # by an earlier run; `foreign_projects` names the ones a person created (a conflict for the reconciliation).
    store.setdefault("projects", {ident: {"id": "p-1" if ident == "HOMEL" else f"p-{ident.lower()}", "identifier": ident,
                                          "name": ident, "created_by": LEAD} for ident in existing})
    store.setdefault("project_members", {ident: [LEAD] for ident in store["projects"]})
    store.setdefault("members", [{"member": {"id": "aaaaaaaa-0000-4000-8000-000000000001", "display_name": "admin"}},
                                 {"member": {"id": "aaaaaaaa-0000-4000-8000-000000000002", "display_name": "visitor"}}])
    store.setdefault("seq", {})
    store.setdefault("label_defs", [])
    store.setdefault("states", [{"name": n, "group": g} for n, g in (
        ("Backlog", "backlog"), ("Todo", "unstarted"), ("In Progress", "started"), ("Done", "completed"),
        ("Cancelled", "cancelled"))])
    for key in ("items", "modules"):
        store.setdefault(key, {})
    for key in ("labels", "race", "calls"):
        store.setdefault(key, [])
    store.setdefault("clock", 0)
    store.setdefault("apply_trouble", {})  # external id -> failed | conflict, at apply
    return store


def save(store: dict) -> None:
    store_path().write_text(json.dumps(store, indent=1, sort_keys=True))


def project_ident(store: dict, project_id: str) -> str:
    return next(i for i, p in store["projects"].items() if p["id"] == project_id)


def in_project(item: dict, ident: str) -> bool:
    return item.get("project", "HOMEL") == ident


def next_sequence(store: dict, ident: str) -> int:
    used = [i.get("sequence_id", 0) for i in store["items"].values() if in_project(i, ident)]
    store["seq"][ident] = max([store["seq"].get(ident, 0), *used]) + 1
    return store["seq"][ident]


def stamp(clock: int) -> str:
    return f"2026-12-04T00:{clock // 60:02d}:{clock % 60:02d}Z"


def record_state(store: dict, item: dict, state: str) -> None:
    """A state activity, as Plane writes one for every state change (list_activities)."""
    item.setdefault("activities", []).append({"field": "state", "verb": "updated", "new_value": state,
                                              "actor": "aaaaaaaa-0000-4000-8000-000000000001", "created_at": stamp(store["clock"])})


def new_comment(store: dict, item: dict, text: str, *, key=None, actor="aaaaaaaa-0000-4000-8000-000000000001") -> dict:
    comment = {"key": key, "text": text, "id": f"c-{store['clock']}-{len(item['comments'])}", "actor": actor,
               "at": f"2026-12-04T00:{store['clock'] // 60:02d}:{store['clock'] % 60:02d}Z"}
    item["comments"].append(comment)
    return comment


def external_id_of(key: str, item: dict):
    """A synced item is keyed by its external id; a second copy in another project (a migration) carries it."""
    return item["external_id"] if item.get("external_id") else (None if key.startswith("#") else key)


def item_in(store: dict, ident: str, external_id: str):
    return next(((k, i) for k, i in store["items"].items() if in_project(i, ident) and external_id_of(k, i) == external_id),
                (None, None))


def find(store: dict, *, item_id=None, project=None, source=None, external_id=None):
    for key, item in store["items"].items():
        if item_id is not None and item["id"] == item_id:
            return key, item
        if external_id is not None and external_id_of(key, item) == external_id and in_project(item, project) \
                and item.get("external_source", source) == source:
            return key, item
    return None, None


def pairs(metadata) -> list:
    """Metadata as stored by the fake: ordered [key, value] pairs (the store's JSON is written with sorted keys)."""
    return [[k, v] for k, v in (metadata.items() if isinstance(metadata, dict) else metadata or ())]


def description_html(item: dict) -> str:
    """As doku-plane 0.3.0's render_description: the Markdown rendered, then the metadata as a list. A person's
    edit made in Plane (`description_html` set directly in the store) is returned as is."""
    if item.get("description_html") is not None:
        return item["description_html"]
    return sync.render_description(sync.DesiredItem(external_id="-", title="-", description=item.get("description") or "",
                                                    metadata=tuple((k, v) for k, v in pairs(item.get("metadata")))))


def record(item: dict, key: str) -> dict:
    return {"id": item["id"], "sequence_id": item.get("sequence_id"), "name": item.get("title"),
            "description_stripped": item.get("description"), "description_html": description_html(item),
            "state": item["state"], "priority": item.get("priority"),
            "external_source": item.get("external_source"), "external_id": external_id_of(key, item),
            "labels": list(item.get("labels", [])), "assignees": list(item.get("assignees", [])), "archived_at": None,
            "created_at": stamp(item.get("created", 0)), "created_by": item.get("created_by", LEAD)}


def call(store: dict, what: str) -> None:
    if store.get("down"):
        raise PlaneError("connection refused", method="GET", path=f"/api/v1/{what.split()[0]}", status=None)
    # Injected failures: {"prefix": "update_work_item i-x", "status": 400 (None: unreachable), "times": 1}
    for rule in store.get("fail_calls", []):
        if what.startswith(rule["prefix"]) and rule.get("times", 1) > 0:
            rule["times"] = rule.get("times", 1) - 1
            save(store)
            raise PlaneError("injected failure", method="POST", path=f"/api/v1/{what.split()[0]}", status=rule.get("status", 400))
    store["calls"].append(what)


class Plane:
    def __init__(self, url: str, workspace: str):
        self.url, self.workspace = url, workspace

    @classmethod
    def from_environment(cls, url: str | None = None, workspace: str | None = None, **_: Any) -> "Plane":
        if not os.environ.get("PLANE_API_KEY"):
            raise PlaneError("PLANE_API_KEY is not set", status=None)
        store = load()
        call(store, f"connect {url} {workspace}")
        save(store)
        return cls(url, workspace)

    def me_id(self) -> str:
        return "aaaaaaaa-0000-4000-8000-000000000001"  # the key's user: the lead

    def resolve_project(self, project: str) -> dict:
        store = load()
        call(store, f"project {project}")
        save(store)
        if project not in store["projects"]:
            raise PlaneError(f"no project {project!r} in workspace {self.workspace!r}")  # 0.3.0: local, no status
        return dict(store["projects"][project])

    # 0.1.0 client primitives (plane_api: promotion and the broker)
    def _do(self, what, function):
        store = load()
        call(store, what)
        out = function(store)
        # {"prefix": …, "times": 1} in fail_after: the write lands, its answer is lost (an unreachable Plane)
        for rule in store.get("fail_after", []):
            if what.startswith(rule["prefix"]) and rule.get("times", 1) > 0:
                rule["times"] = rule.get("times", 1) - 1
                save(store)
                raise PlaneError("connection reset after the write", method="PATCH", path=f"/api/v1/{what.split()[0]}", status=None)
        save(store)
        return out

    def list_projects(self):
        return self._do("list_projects", lambda st: [{**p, "created_by": "f0000000-0000-4000-8000-00000000000f"}
                                                     if p["identifier"] in st.get("foreign_projects", []) else dict(p)
                                                     for p in st["projects"].values()])

    def create_project(self, body):
        """POST projects/: the creator (the key's user) is a project admin, and so is `project_lead`; the project
        starts with Plane's five default states (the fake keeps one state list for every project)."""
        def run(st):
            ident = body["identifier"]
            # As Plane 1.5.1 (Project.FORBIDDEN_IDENTIFIER_CHARS_PATTERN): found at the first live apply, 2026-12-05.
            if any(c in "&+,:;$^}{*=?@#|'<>.()%!-" for c in str(body["name"]) + str(ident)):
                raise PlaneError("non_field_errors: Project name cannot contain special characters.", method="POST",
                                 path="/api/v1/projects", status=400)
            if ident in st["projects"] or any(p["name"] == body["name"] for p in st["projects"].values()):
                raise PlaneError("conflict", method="POST", path="/api/v1/projects", status=409)
            record_ = {"id": f"p-{ident.lower()}", "identifier": ident, "name": body["name"], "created_by": LEAD,
                       "description": body.get("description", ""), "project_lead": body.get("project_lead"),
                       # As Plane 1.5.1: both off unless the request turns them on (Project model defaults).
                       "module_view": body.get("module_view", False), "issue_views_view": body.get("issue_views_view", False)}
            st["projects"][ident] = record_
            st["project_members"][ident] = [LEAD] + ([body["project_lead"]] if body.get("project_lead") not in (None, LEAD) else [])
            return dict(record_)
        return self._do(f"create_project {body.get('identifier')}", run)

    def list_members(self, project_id):
        """projects/{id}/members/: the project's members as users (UserLiteSerializer)."""
        return self._do("list_members", lambda st: [{"id": uid} for uid in st["project_members"].get(project_ident(st, project_id), [])])

    def request(self, method, path, body=None, query=None):
        """The client's generic call; the fake serves POST projects/{id}/members/ ({member, role}) only: 403 when
        `members_forbidden` lists the project (the key's user is not its admin), 400 when the user is not a
        workspace member."""
        def run(st):
            parts = path.strip("/").split("/")
            if method != "POST" or parts[-1] != "members" or len(parts) != 5:
                raise PlaneError("not found", method=method, path=path, status=404)
            ident = project_ident(st, parts[3])
            if ident in st.get("members_forbidden", []):
                raise PlaneError("forbidden", method=method, path=path, status=403)
            workspace = {(m.get("member") or {}).get("id") for m in st["members"]}
            if body["member"] not in workspace:
                raise PlaneError("Member not found in workspace", method=method, path=path, status=400)
            st["project_members"].setdefault(ident, []).append(body["member"])
            return {"member": body["member"], "role": body.get("role")}
        return self._do(f"request {method} {path}", run)

    def get_project(self, project_id):
        return self._do("get_project", lambda st: dict(st["projects"][project_ident(st, project_id)]))

    def update_project(self, project_id, body):
        return self._do(f"update_project {body}", lambda st: st["projects"][project_ident(st, project_id)].update(body))

    def list_workspace_members(self):
        return self._do("members", lambda st: list(st["members"]))

    def list_work_items(self, project_id, query=None):
        return self._do("list_work_items", lambda st: [record(i, k) for k, i in sorted(st["items"].items())
                                                         if in_project(i, project_ident(st, project_id))])

    def find_work_item(self, project_id, external_source, external_id):
        def run(st):
            key, item = find(st, project=project_ident(st, project_id), source=external_source, external_id=external_id)
            return record(item, key) if item else None
        return self._do(f"find {external_id}", run)

    def update_work_item(self, project_id, item_id, body):
        def run(st):
            key, item = find(st, item_id=item_id)
            if item is None:
                raise PlaneError("not found", status=404)
            for dropped in st.get("ignore_fields", []):  # a field Plane drops from the write
                body.pop(dropped, None)
            item.update({k: v for k, v in body.items() if k in ("external_source", "external_id", "priority", "assignees")})
            if "state" in body:
                name = body["state"][2:] if str(body["state"]).startswith("s-") else body["state"]
                if name != item["state"]:
                    record_state(st, item, name)
                item["state"] = name
            if "labels" in body:
                item["labels"] = sorted({lb[2:] if str(lb).startswith("l-") else lb for lb in body["labels"]})
            st["clock"] += 1
            item["updated_at"], item["updated_by"] = st["clock"], LEAD
            if body.get("external_id") and body["external_id"] != key:
                st["items"][body["external_id"]] = st["items"].pop(key)
            return record(item, key)
        return self._do(f"update_work_item {item_id} {sorted(body)}", run)

    def create_work_item(self, project_id, body):
        def run(st):
            ident = project_ident(st, project_id)
            key, existing = find(st, project=ident, source=body.get("external_source"), external_id=body.get("external_id"))
            if existing is not None:
                raise PlaneError("conflict", status=409)
            seq = next_sequence(st, ident)
            st["clock"] += 1
            item = {"id": f"i-{ident}-{seq}", "project": ident, "sequence_id": seq, "title": body["name"],
                    "description": body.get("description_html", ""), "state": body.get("state", "s-Backlog")[2:],
                    "priority": "none", "labels": [lb[2:] for lb in body.get("labels", [])], "modules": [],
                    "blocked_by": [], "comments": [], "cycle": None, "assignees": [], "updated_at": st["clock"],
                    "updated_by": "admin", "created": st["clock"], "external_source": body.get("external_source"),
                    "external_id": body.get("external_id")}
            st["items"][f"#{ident}-{seq}"] = item
            return record(item, f"#{ident}-{seq}")
        return self._do(f"create_work_item {body.get('name')}", run)

    def list_states(self, project_id):
        return self._do("list_states", lambda st: [{"id": f"s-{s['name']}", "name": s["name"]} for s in st["states"]])

    def list_labels(self, project_id):
        return self._do("list_labels", lambda st: [{"id": f"l-{n}", "name": n} for n in st["label_defs"]])

    def create_label(self, project_id, body):
        return self._do("create_label", lambda st: st["label_defs"].append(body["name"]) or {"id": f"l-{body['name']}", "name": body["name"]})

    def list_comments(self, project_id, item_id):
        def run(st):
            _, item = find(st, item_id=item_id)
            # Event comments (the lead's and relays) carry the SDK's source doku-plane:event, a person's none.
            return [{"id": c["id"], "actor": c.get("actor", "aaaaaaaa-0000-4000-8000-000000000001"), "created_by": c.get("actor", "aaaaaaaa-0000-4000-8000-000000000001"),
                     "created_at": c.get("at", ""), "comment_html": c.get("text") or "", "external_id": c.get("key"),
                     "external_source": c.get("source") or ("doku-plane:event" if c.get("key") else None)}
                    for c in item["comments"]]
        return self._do(f"list_comments {item_id}", run)

    def get_work_item(self, project_id, item_id):
        def run(st):
            key, item = find(st, item_id=item_id)
            if item is None:
                raise PlaneError("not found", status=404)
            return {**record(item, key), "state": item["state"], "created_at": stamp(item.get("created", 0))}
        return self._do(f"get_work_item {item_id}", run)

    def list_activities(self, project_id, item_id, *, order_by="created_at"):
        def run(st):
            _, item = find(st, item_id=item_id)
            return sorted(item.get("activities", []), key=lambda a: a["created_at"])
        return self._do(f"list_activities {item_id}", run)

    def create_comment(self, project_id, item_id, body):
        def run(st):
            where, item = find(st, item_id=item_id)
            refused = st.get("comment_trouble", {}).get(external_id_of(where, item))
            if refused:  # {external id: status}: Plane refuses comments on this item
                raise PlaneError("comment refused", method="POST", path="/api/v1/comments", status=refused)
            key = body.get("external_id")
            if key and any(c.get("key") == key for i in st["items"].values() if in_project(i, project_ident(st, project_id))
                           for c in i["comments"]):
                raise PlaneError("conflict", method="POST", path="/api/v1/comments", status=409)  # taken in the project
            st["clock"] += 1
            comment = new_comment(st, item, body["comment_html"], key=key, actor=body.get("actor", LEAD))
            if body.get("external_source"):
                comment["source"] = body["external_source"]
            return comment
        return self._do(f"create_comment {item_id}", run)

    def list_relations(self, project_id, item_id):
        """Like Plane: grouped by type, from both ends (an item blocked by X is listed under X's `blocking`;
        relates_to and duplicate from either end). The sync's blocked_by are external ids in the item's project;
        relations written by id may name any project's item."""
        reverse = {"blocked_by": "blocking", "blocking": "blocked_by", "relates_to": "relates_to", "duplicate": "duplicate",
                   "start_before": "start_after", "start_after": "start_before", "finish_before": "finish_after",
                   "finish_after": "finish_before"}

        def edges(st, other):
            here = {external_id_of(k, i): i["id"] for k, i in st["items"].items() if in_project(i, other.get("project", "HOMEL"))}
            for b in other.get("blocked_by", []):
                yield "blocked_by", here.get(b, b)
            for kind, vs in other.get("relations", {}).items():
                for v in vs:
                    yield kind, v

        def run(st):
            _, item = find(st, item_id=item_id)
            out: dict = {}
            for kind, target in edges(st, item):
                out.setdefault(kind, set()).add(target)
            for other in st["items"].values():
                if other is not item:
                    for kind, target in edges(st, other):
                        if target == item["id"]:
                            out.setdefault(reverse.get(kind, kind), set()).add(other["id"])
            return {k: [{"issue_id": v} for v in sorted(vs)] for k, vs in out.items()}
        return self._do(f"list_relations {item_id}", run)

    def create_relation(self, project_id, item_id, relation_type, item_ids):
        def run(st):
            _, item = find(st, item_id=item_id)
            item.setdefault("relations", {}).setdefault(relation_type, [])
            item["relations"][relation_type] = sorted(set(item["relations"][relation_type]) | set(item_ids))
        return self._do(f"create_relation {item_id} {relation_type}", run)


@dataclasses.dataclass
class ItemsFile:
    items: tuple
    modules: tuple


def load_items(data: dict) -> ItemsFile:
    for item in data["items"]:
        for key in ("external_id", "title", "state", "priority", "labels", "modules", "blocked_by", "done_backed"):
            if key not in item:
                raise ValueError(f"item {item.get('external_id')}: {key} missing")
    return ItemsFile(items=tuple(data["items"]), modules=tuple(data.get("modules", ())))


@dataclasses.dataclass(frozen=True)
class StateGuard:
    """0.2.0: the guard is an object; SyncOptions.validate refuses anything else."""
    people_states: tuple = ()
    event_states: tuple = ()
    done_state: str = "Done"

    @classmethod
    def from_dict(cls, data) -> "StateGuard":
        if not isinstance(data, dict) or set(data) - {"people_states", "event_states", "done_state", "revert_comment"}:
            raise ValueError("the state guard must be an object with people_states, event_states and done_state")
        return cls(tuple(data.get("people_states", [])), tuple(data.get("event_states", [])), data.get("done_state", "Done"))


@dataclasses.dataclass
class SyncOptions:
    external_source: str = "doku-plane"
    create_labels: bool = False
    owned_label_prefixes: tuple = ()
    owned_label_groups: tuple = ()
    owned_modules: tuple = ()
    state_policy: str = "own"
    priority_policy: str = "own"
    guard: StateGuard | None = None
    remove_relations: bool = False

    def owned(self) -> tuple:
        return tuple(self.owned_label_prefixes) + tuple(f"{g}/" for g in self.owned_label_groups)

    def validate(self, items: ItemsFile | None = None) -> None:
        if self.state_policy not in ("own", "create-only", "guarded"):
            raise ValueError(f"state_policy {self.state_policy!r}")
        if self.priority_policy not in ("own", "create-only"):
            raise ValueError(f"priority_policy {self.priority_policy!r}")
        if self.state_policy == "guarded" and not isinstance(self.guard, StateGuard):
            raise ValueError("state_policy guarded needs a state guard (people_states, event_states, done_state)")
        if self.state_policy != "guarded" and self.guard is not None:
            raise ValueError("a state guard is used only with state_policy guarded")
        for prefix in self.owned_label_prefixes:  # as doku-plane 0.3.0: a namespace, never one exact label
            if not prefix.endswith((":", "/")) or len(prefix) < 2:
                raise ValueError(f"owned label prefix {prefix!r}: must end with ':' or '/' (e.g. 'repo:'), so that it names a namespace")
        for item in (items.items if items else ()):
            for label in item["labels"]:
                if not label.startswith(self.owned()):
                    raise ValueError(f"{item['external_id']}: label {label!r} outside the owned prefixes")
            for module in item["modules"]:
                if module not in self.owned_modules:
                    raise ValueError(f"{item['external_id']}: module {module!r} not owned")


def ensure_states(api: Plane, project_id: str, spec: list, *, dry_run: bool = False) -> dict:
    store = load()
    call(store, "ensure_states")
    names = {s["name"] for s in store["states"]}
    out = {"renamed": [], "created": [], "dry_run": dry_run}
    for wanted in spec:
        if wanted["name"] in names:
            continue
        old = next((s for s in store["states"] if s["name"] == wanted.get("rename_from")), None)
        if old:
            out["renamed"].append([old["name"], wanted["name"]])
            if not dry_run:
                old["name"] = wanted["name"]
        else:
            out["created"].append(wanted["name"])
            if not dry_run:
                store["states"].append({"name": wanted["name"], "group": wanted["group"]})
    save(store)
    return out


def ensure_labels(api: Plane, project_id: str, spec: list, *, dry_run: bool = False) -> dict:
    """Labels and label groups (one level), created when missing, parent updated; `label_parents` holds each
    label's group. `"setup_fail": true` fails every write."""
    store = load()
    call(store, "ensure_labels")
    parents = store.setdefault("label_parents", {})
    ops, failed = [], []
    for wanted in spec:
        name, parent = wanted["name"], wanted.get("parent")
        exists = name in store["label_defs"]
        if exists and parents.get(name) == parent:
            continue
        op = {"op": "update_label" if exists else "create_label", "name": name, "parent": parent}
        ops.append(op)
        if dry_run:
            continue
        if store.get("setup_fail"):
            failed.append({"kind": "label", "name": name, "op": op["op"], "status": 400, "reason": "injected"})
            continue
        if not exists:
            store["label_defs"].append(name)
        parents[name] = parent
    save(store)
    if dry_run:
        return {"format": "doku-plane-setup/1", "mode": "plan", "operations": ops, "problems": []}
    done = {f["name"] for f in failed}
    return {"format": "doku-plane-setup/1", "mode": "apply", "operations": ops,
            "applied": [o for o in ops if o["name"] not in done], "failed": failed}


def read_live(api: Plane, project_id: str, items: ItemsFile, options: SyncOptions) -> dict:
    store = load()
    call(store, "read_live")
    save(store)
    ident = project_ident(store, project_id)
    live = dict(store)
    live["items"] = {external_id_of(k, i): i for k, i in store["items"].items() if external_id_of(k, i) and in_project(i, ident)
                     and i.get("external_source", options.external_source) == options.external_source}
    live["project_ident"] = ident
    return live


@dataclasses.dataclass
class Plan:
    operations: list
    drift: list
    conflicts: list

    def to_dict(self) -> dict:
        summary: dict = {}
        for op in self.operations:
            summary[op["op"]] = summary.get(op["op"], 0) + 1
        return {"format": "doku-plane-plan/2", "summary": summary, "operations": self.operations, "drift": self.drift, "conflicts": self.conflicts}


def change_of(field: str) -> str:
    return {"metadata": "description", "description_html": "description", "comment": "state"}.get(field, field)


def compute_plan(items: ItemsFile, live: dict, options: SyncOptions) -> Plan:
    ops, drift = [], []
    for module in items.modules:
        current = live["modules"].get(module["name"])
        if current is None:
            ops.append({"op": "create_module", "name": module["name"], "fields": module})
        elif current != {k: v for k, v in module.items() if k != "name"}:
            ops.append({"op": "update_module", "name": module["name"], "fields": module})
    guard = options.guard or StateGuard()
    for item in items.items:
        current = live["items"].get(item["external_id"])
        if current is None:
            ops.append({"op": "create", "external_id": item["external_id"], "fields": {
                **{k: item[k] for k in ("title", "description", "state", "priority", "labels", "modules", "blocked_by")},
                "metadata": pairs(item.get("metadata"))}})
            continue
        fields = {k: item[k] for k in ("title",) if current.get(k) != item[k]}
        # as the SDK: the description is compared as rendered (Markdown and metadata), a person's HTML edit included
        if markdown.canonical_html(description_html(current)) != markdown.canonical_html(
                description_html({"description": item["description"], "metadata": item.get("metadata") or {}})):
            fields.update(description=item["description"], metadata=pairs(item.get("metadata")), description_html=None)
        owned = [lb for lb in current["labels"] if lb.startswith(options.owned())]
        if sorted(owned) != sorted(item["labels"]):
            fields["labels"] = sorted(set(current["labels"]) - set(owned) | set(item["labels"]))
        mods = [m for m in current["modules"] if m in options.owned_modules]
        if sorted(mods) != sorted(item["modules"]):
            fields["modules"] = sorted(set(current["modules"]) - set(mods) | set(item["modules"]))
        if options.priority_policy == "own" and current["priority"] != item["priority"]:
            fields["priority"] = item["priority"]
        missing = sorted(set(item["blocked_by"]) - set(current["blocked_by"]))
        if missing:
            fields["blocked_by"] = sorted(set(current["blocked_by"]) | set(missing))
        for stale in sorted(set(current["blocked_by"]) - set(item["blocked_by"])):
            drift.append({"kind": "stale_relation", "external_id": item["external_id"], "blocked_by": stale})
        state = current["state"]
        if options.state_policy == "own" and state != item["state"]:
            fields["state"] = item["state"]
        elif options.state_policy == "guarded" and state != item["state"]:
            # 0.3.0 provenance: `sync_state` stands for the item's sync-state:<id>:<n> comments (the state the sync
            # wrote last under the guard); a planning state moves only while it is that one.
            if state == guard.done_state and not item["done_backed"]:
                fields["state"] = item["state"]
                fields["comment"] = "Done reverted: the Git task is not completed with evidence"
                drift.append({"kind": "unbacked_done", "external_id": item["external_id"], "reverted_to": item["state"]})
            elif state == guard.done_state:
                drift.append({"kind": "state_differs", "external_id": item["external_id"], "state": state, "desired": item["state"]})
            elif item["state"] == guard.done_state:
                if item["done_backed"]:
                    fields["state"] = item["state"]
            elif state in guard.people_states:
                if current.get("sync_state") == state and item["state"] not in guard.event_states:
                    fields["state"] = item["state"]
                else:
                    drift.append({"kind": "people_state", "external_id": item["external_id"], "state": state, "desired": item["state"]})
            elif state in guard.event_states:
                drift.append({"kind": "event_state", "external_id": item["external_id"], "plane": state, "git": item["state"]})
            else:
                fields["state"] = item["state"]
        if fields:
            # as 0.3.0: an update carries only `changes` (one per field, its new value under "to") and the write is
            # built from them (an adapter may drop one: plane_api._hold)
            changes: dict = {}
            for k, v in fields.items():
                changes.setdefault(change_of(k), {"to": {}})["to"][k] = v
            ops.append({"op": "update", "external_id": item["external_id"], "changes": changes})
    for external_id in sorted(set(live["items"]) - {i["external_id"] for i in items.items}):
        drift.append({"kind": "orphaned", "external_id": external_id})
    return Plan(operations=ops, drift=drift, conflicts=[])


@dataclasses.dataclass
class SyncResult:
    """0.2.0's names: `failed` (the plan's problems, then refused operations) and `conflicts` (the plan's, then the
    compare-and-set mismatches found while writing)."""
    applied: list
    failed: list
    conflicts: list

    def to_dict(self) -> dict:
        return {"format": "doku-plane-apply/2", "applied": self.applied, "failed": self.failed, "conflicts": self.conflicts}


def apply_plan(api: Plane, items: ItemsFile, live: dict, plan: Plan, options: SyncOptions) -> SyncResult:
    store = load()
    call(store, "apply_plan")
    applied, failed, conflicts = [], [], list(plan.conflicts)
    for op in plan.operations:
        trouble = store["apply_trouble"].get(op.get("external_id") or "")
        if trouble == "failed":  # Plane refused the write (HTTP 400): recorded, the run goes on
            failed.append({"op": op["op"], "external_id": op["external_id"], "status": 400, "reason": "injected"})
            continue
        if trouble == "too_large":  # a proxy refused the request body (HTTP 413): recorded, the run goes on
            failed.append({"op": op["op"], "external_id": op["external_id"], "status": 413, "reason": "Request Entity Too Large"})
            continue
        if trouble == "description_invalid":  # Plane's validation names the description (HTTP 400)
            failed.append({"op": op["op"], "external_id": op["external_id"], "status": 400,
                           "reason": "description_html: invalid"})
            continue
        if trouble == "conflict":  # the item changed between the plan's read and the write: nothing written
            conflicts.append({"external_id": op["external_id"], "kind": "changed", "reason": "updated_at moved"})
            continue
        if op["op"] in ("create_module", "update_module") and \
                store["projects"].get(live["project_ident"], {}).get("module_view") is False:
            failed.append({"op": op["op"], "external_id": None, "status": 400,  # as Plane 1.5.1's module serializer
                           "reason": "non_field_errors: Modules are not enabled for this project"})
            continue
        applied.append(op)
        if op["op"] in ("create_module", "update_module"):
            store["modules"][op["name"]] = {k: v for k, v in op["fields"].items() if k != "name"}
            continue
        store["clock"] += 1
        guarded = options.state_policy == "guarded"
        if op["op"] == "create":
            ident = live["project_ident"]
            other = store["items"].get(op["external_id"])
            if other is not None:  # the same task id in another project (a migration): the old copy is re-keyed
                store["items"][f"{op['external_id']}@{other.get('project', 'HOMEL')}"] = {**store["items"].pop(op["external_id"]),
                                                                                        "external_id": op["external_id"]}
            seq = next_sequence(store, ident)
            # Unique per create (a migrated task has two items): the first copy keeps the plain id i-<task>.
            taken = {i["id"] for i in store["items"].values()}
            item_id = f"i-{op['external_id']}" if f"i-{op['external_id']}" not in taken else f"i-{ident}-{seq}"
            store["items"][op["external_id"]] = {**op["fields"], "id": item_id, "cycle": None,
                                                  "assignees": [], "comments": [], "updated_at": store["clock"],
                                                  "updated_by": "sync", "project": ident,
                                                  "sequence_id": seq,
                                                  "external_source": options.external_source,
                                                  **({"sync_state": op["fields"]["state"]} if guarded else {})}
        else:
            _, item = item_in(store, live["project_ident"], op["external_id"])
            fields = {k: v for change in op["changes"].values() for k, v in change["to"].items()}
            comment = fields.pop("comment", None)
            if "state" in fields and fields["state"] != item["state"]:
                record_state(store, item, fields["state"])
            item.update(fields)
            if guarded and "state" in fields:
                item["sync_state"] = fields["state"]  # the provenance comment of a state written under the guard
            if comment:
                new_comment(store, item, comment)
            item["updated_at"], item["updated_by"] = store["clock"], "sync"
    save(store)
    return SyncResult(applied=applied, failed=failed, conflicts=conflicts)
