"""A fake OpenProject 18.0.1 API v3, server side, as a Python object (no listener, no socket).

An instance is the transport of scripts/openproject_api.py's Client: `fake(method, url, headers, body, timeout)`
returns (status, headers, body). It implements the subset of API v3 the tools use, shaped as the specification
of tag v18.0.1 documents it (tests/fixtures/openproject/api-v3-reduced.yml lists the paths and fields relied on):
HAL collections with `pageSize`/`offset` (offset = page number, from 1), `errorIdentifier` on errors, forms,
`lockVersion` on work packages (409 UpdateConflict), labels' create-or-return, memberships, versions with sharing,
queries, grids (read), work package schemas with custom fields, relations, activities, attachments with a digest.

Faults: `fake.fail(method, path_regex, status, times)` answers `status` to the next `times` matching requests;
`fake.conflict_next(wp_id)` bumps a work package's lockVersion before the next PATCH reaches it. Every request is
recorded in `fake.log` (method, path, headers) so tests can check the token never travels anywhere but the
Authorization header. Seeded content: `seed_standard()` (OpenProject's standard basic data) and
`seed_structure(config)` (what the administration checklist has a person create).
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import re
import urllib.parse
from pathlib import Path

API = "/api/v3"
E = "urn:openproject-org:api:v3:errors:"


def _href(kind: str, ident) -> dict:
    return {"href": f"{API}/{kind}/{ident}"}


def _id(link) -> str | None:
    href = (link or {}).get("href") if isinstance(link, dict) else link
    return str(href).rstrip("/").rsplit("/", 1)[-1] if href else None


# A work package's links on 18.0.1 (read live 2026-12-07 as the lead: the schema of a Task, a work package's
# `_links`, the form; /srv/agent-work/.op-version-field-probe.log): there is no single `version`. The versions are
# `targetVersions` and `observedInVersions`, lists. name → (schema type, writable, a list).
WP_LINKS = {
    "assignee": ("User", True, False), "author": ("User", False, False), "category": ("Category", True, False),
    "parent": ("WorkPackage", True, False), "priority": ("Priority", True, False), "project": ("Project", True, False),
    "responsible": ("User", True, False), "status": ("Status", True, False), "type": ("Type", True, False),
    "labels": ("[]Label", True, True), "targetVersions": ("[]Version", True, True),
    "observedInVersions": ("[]Version", True, True),
}
# Links of a work package the server writes itself (never in a payload the tools build).
WP_OWN_LINKS = {"self"}
# Schema properties of a Task on 18.0.1 that are not links (same probe), besides the custom fields.
WP_PROPERTIES = ("description", "dueDate", "duration", "estimatedTime", "percentageDone", "position", "remainingTime",
                 "scheduleManually", "startDate", "storyPoints", "subject")


class Fake:
    def __init__(self, token: str = "fake-token", admin_login: str = "admin"):
        self.token = token
        self.log: list[tuple[str, str, dict]] = []
        self.faults: list[list] = []
        self.after_commit: list[list] = []
        self.committed_then_failed = 0
        self.next_id = 100
        self.users = {1: {"id": 1, "login": admin_login, "name": "OpenProject Admin", "admin": True, "status": "active"}}
        self.me = 1
        self.tokens = {token: 1}  # API token → user id (`token_for` adds another account's)
        self.statuses: dict[int, dict] = {}
        self.types: dict[int, dict] = {}
        self.roles: dict[int, dict] = {}
        self.priorities: dict[int, dict] = {}
        self.custom_fields: dict[int, dict] = {}  # id → {name, types: [type ids]}
        self.projects: dict[int, dict] = {}
        self.project_types: dict[int, set] = {}
        self.memberships: dict[int, dict] = {}
        self.versions: dict[int, dict] = {}
        self.labels: dict[int, dict] = {}
        self.queries: dict[int, dict] = {}
        self.grids: dict[int, dict] = {}
        self.work_packages: dict[int, dict] = {}
        self.relations: dict[int, dict] = {}
        self.activities: dict[int, dict] = {}
        self.attachments: dict[int, dict] = {}
        self.watchers: dict[int, set] = {}  # work package id -> user ids
        self.conflicts: dict[int, int] = {}
        self.corrupt_uploads = False
        # what a person enters under Administration → Work packages → Workflows: (role id, type id) →
        # {(from, to, only when the user is the assignee)}; and under Roles and permissions: role id → permissions
        self.workflows: dict[tuple[int, int], set] = {}
        self.role_permissions: dict[int, set] = {}
        self.write_readonly_attributes = False   # the administration setting `apiv3_write_readonly_attributes`
        # The specification's relation model has one stored direction per pair; whether a posted `blocked` reads back
        # as `blocks` with the ends swapped is not documented (unverified live): the fake swaps, the tools accept both.
        # 18.0.1 (read live 2026-12-07, the lead's token): every relation reads back as `blocks` from the blocker,
        # `reverseType` `blocked`, whatever form created it.
        self.canonical_relations = True
        # 18.0.1 (read live 2026-12-07): the relations collection carries no `_embedded.from`/`to`, although the
        # specification's read model documents them; True answers with them, as a server that follows the model.
        self.embed_relations = False
        # A server that answers fewer elements than asked (a cap on pageSize) while `total` counts them all: None for
        # none (not observed on 18.0.1; a fault the tools must report, not take for the whole collection).
        self.max_page_size: int | None = None
        # 18.0.1 (2026-12-07, the lead's probe): the version filter is `targetVersion` (singular), `version` answers too;
        # `targetVersions` is 404. No tool filters by version.
        self.filter_names = {"status", "assignee", "label", "priority", "updatedAt", "project", "type", "blocked",
                             "version", "targetVersion", "id", "subject"}
        # The query column ids the fake keeps (read live 2026-12-07: `targetVersions` 200, `version` 404). A query
        # created with `version` is stored with `targetVersions` on 18.0.1 (COLUMN_ALIASES). Another column is
        # dropped without an error: an assumption of the fake, whether 18.0.1 drops or refuses (422) a truly unknown
        # column is not read.
        self.column_names = {"id", "subject", "type", "status", "priority", "assignee", "project", "targetVersions",
                             "observedInVersions", "updatedAt"}
        # What OpenProject 18.0.1 does with a work package link it does not know (`_links.version`): it answers 200 or
        # 201 without it and without an error. The fake does the same and keeps a record here, (method, path, name),
        # so that a test can require it empty: a tool that writes a name the server ignores fails offline.
        self.ignored: list[tuple[str, str, str]] = []
        # the MCP endpoint (TASK-096, `mcp` below): the tool calls received, the form a refusal takes ("tool error",
        # as the v18.0.1 source answers; "isError", "jsonrpc", "http"), answers as an event stream, refusals no client
        # can classify
        self.mcp_calls: list[tuple[str, dict]] = []
        self.mcp_refusal = "tool error"
        self.mcp_stream = False
        self.mcp_garble = False
        self.mcp_write_then_refuse = False
        self.unreadable_relations = False
        self.activities_without_total = False
        self.ignores_include_subprojects = False  # a server whose project filter always adds the descendants (#1289)
        self.hidden_projects: set[int] = set()  # projects left out of the projects list (not visible to the account)
        import yaml   # the endpoint as read live (services/openproject/mcp-18.0.1.yaml); a test may change its copy
        self.mcp_expected = yaml.safe_load((Path(__file__).resolve().parents[3] / "services/openproject/mcp-18.0.1.yaml")
                                           .read_text())
        self.time_entries: dict[int, dict] = {}
        # The lead's cycle (TASK-096). `journal` False keeps the stores as the migration's tests count them; True makes
        # each work package change and comment an activity with `details` and a notification for each other member
        # whose settings ask for it (one per activity and recipient; the order of reasons is an assumption, not read).
        self.journal = False
        self.notifications: dict[int, dict] = {}
        self.preferences: dict[int, list] = {}   # user id → the preferences' `notifications` (default: DEFAULT_NOTIFY)
        # The journal clock: each journal one second later. `aggregation` (seconds, None for off), as 18.0.1 behaved
        # live on 2026-12-07 (the lead's scratch cycle): a change by the same account within the window is merged into
        # that account's previous journal, the newest of the work package, even one with a comment, and the changes net
        # out (Ready → Implementation → Backlog is recorded as Ready → Backlog; an assignee set then deleted
        # disappears); a comment is never merged with another comment (each its own activity). The notifications of an
        # activity are created only when the window has passed since its last change (`advance(seconds)`; not yet
        # observed live). Whether a comment merges into a previous journal without one is not read: the fake merges it.
        self.clock = datetime.datetime(2026, 12, 7, 20, 0, tzinfo=datetime.timezone.utc)
        self.aggregation: int | None = None
        self.pending: dict[int, datetime.datetime] = {}   # activity id → when its notifications are created

    # 18.0.1, the lead's account (read live 2026-12-07): one global entry, these values.
    DEFAULT_NOTIFY = {"watched": True, "assignee": True, "responsible": True, "mentioned": True, "shared": True,
                      "workPackageCreated": False, "workPackageCommented": False, "workPackageProcessed": False,
                      "workPackagePrioritized": False, "workPackageScheduled": False}

    # -- helpers ------------------------------------------------------------------------------------------------
    def new_id(self) -> int:
        self.next_id += 1
        return self.next_id

    def fail(self, method: str, path: str, status: int, times: int = 1):
        self.faults.append([method, re.compile(path), status, times])

    def conflict_next(self, wp_id: int, times: int = 1):
        self.conflicts[wp_id] = times

    def seed_standard(self):
        for name, category in (("New", "to_do"), ("In progress", "in_progress"), ("Closed", "closed"),
                               ("Rejected", "closed")):
            self.add_status(name, category, default=(name == "New"))
        for name in ("Task", "Milestone", "Summary task", "Feature", "Epic", "User story", "Bug"):
            self.add_type(name)
        for name in ("Member", "Project admin", "Reader"):
            self.add_role(name)
        for pos, name in enumerate(("Low", "Normal", "High", "Immediate"), 1):
            pid = self.new_id()
            self.priorities[pid] = {"_type": "Priority", "id": pid, "name": name, "position": pos, "isDefault": name == "Normal"}

    def token_for(self, token: str, login: str) -> int:
        """Give the account `login` (created by openproject-structure apply, or here if missing) an API token."""
        user = next((u for u in self.users.values() if u["login"] == login), None)
        if user is None:
            uid = self.new_id()
            user = self.users[uid] = {"id": uid, "login": login, "name": login, "admin": False, "status": "active"}
        self.tokens[token] = user["id"]
        return user["id"]

    def seed_structure(self, config: dict):
        for status in config["statuses"]:
            if not self.find(self.statuses, status["name"]):
                self.add_status(status["name"], status["category"], default=bool(status.get("default")),
                                excluded=bool(status.get("excluded_from_totals")))
        type_ids = []
        for name in config["types"]["reuse"] + config["types"]["add"]:
            found = self.find(self.types, name)
            type_ids.append(found["id"] if found else self.add_type(name))
        for role in config["roles"].values():
            if not self.find(self.roles, role["name"]):
                self.add_role(role["name"])
            self.role_permissions[self.find(self.roles, role["name"])["id"]] = set(role["permissions"])
        for spec in config["custom_fields"].values():
            cid = self.new_id()
            self.custom_fields[cid] = {"id": cid, "name": spec["name"], "types": list(type_ids),
                                       "maxLength": spec.get("max_length"), "regexp": spec.get("regexp")}
        self.default_types = type_ids
        names = [st["name"] for st in config["statuses"]]
        ids = {n: self.find(self.statuses, n)["id"] for n in names}
        for key, role in config["roles"].items():
            rid = self.find(self.roles, role["name"])["id"]
            steps = config["workflows"].get(key)
            pairs = {(ids[a], ids[b], False) for a in names for b in names if a != b} if steps == "all" else \
                {(ids[st["from"]], ids[st["to"]], bool(st.get("assignee"))) for st in steps or []}
            for tid in type_ids:   # entered for Task, then "Copy workflow" to the other types
                self.workflows[(rid, tid)] = set(pairs)

    def add_status(self, name, category, default=False, excluded=False) -> int:
        sid = self.new_id()
        if default:
            for status in self.statuses.values():
                status["isDefault"] = False
        self.statuses[sid] = {"_type": "Status", "id": sid, "name": name, "category": category,
                              "isClosed": category == "closed", "isDefault": default, "excludedFromTotals": excluded,
                              "_links": {"self": _href("statuses", sid)}}
        return sid

    def add_type(self, name) -> int:
        tid = self.new_id()
        self.types[tid] = {"_type": "Type", "id": tid, "name": name, "_links": {"self": _href("types", tid)}}
        return tid

    def add_role(self, name) -> int:
        rid = self.new_id()
        self.roles[rid] = {"_type": "Role", "id": rid, "name": name, "_links": {"self": _href("roles", rid)}}
        return rid

    def add_project(self, identifier, name, parent=None) -> int:
        pid = self.new_id()
        self.projects[pid] = {"_type": "Project", "id": pid, "identifier": identifier, "name": name, "active": True,
                              "public": False,
                              "_links": {"self": _href("projects", pid),
                                         "parent": _href("projects", parent) if parent else {"href": None}}}
        self.project_types[pid] = set(getattr(self, "default_types", [t for t in self.types]))
        return pid

    @staticmethod
    def find(store: dict, name: str):
        return next((v for v in store.values() if str(v.get("name", "")).lower() == name.lower()), None)

    # -- transport ----------------------------------------------------------------------------------------------
    REDIRECTS = (301, 302, 303, 307, 308)

    def __call__(self, method, url, headers, body, timeout):
        """The transport, as openproject_api.urllib_transport behaves: a redirect is followed for a GET (same origin
        here) and refused for any other method, as SafeRedirects does (an OpenProjectError, nothing sent again)."""
        status, answer_headers, answer = self.serve(method, url, headers, body, timeout)
        location = answer_headers.get("Location") if status in self.REDIRECTS else None
        if location is None:
            return status, answer_headers, answer
        target = urllib.parse.urljoin(url, location)
        if method != "GET":
            from openproject_api import OpenProjectError   # the client's own refusal (urllib_transport)

            raise OpenProjectError(method, urllib.parse.urlsplit(url).path, status,
                                   detail=f"redirect to {urllib.parse.urlsplit(target).hostname} refused")
        return self(method, target, headers, body, timeout)

    def serve(self, method, url, headers, body, timeout):
        parsed = urllib.parse.urlsplit(url)
        path = parsed.path
        query = dict(urllib.parse.parse_qsl(parsed.query))
        self.log.append((method, url, dict(headers)))
        assert timeout and timeout > 0, "every call has a timeout"
        for token, uid in self.tokens.items():
            if headers.get("Authorization") == "Basic " + base64.b64encode(f"apikey:{token}".encode()).decode() or \
                    (path == "/mcp" and headers.get("Authorization") == f"Bearer {token}"):
                self.me = uid
                break
        else:
            return self.error(401, "Unauthenticated")
        for fault in self.faults:
            if fault[0] == method and fault[1].search(path) and fault[3] > 0:
                fault[3] -= 1
                return self.error(fault[2], "InternalError" if fault[2] >= 500 else "TooManyRequests")
        for fault in self.after_commit:
            if fault[0] == method and fault[1].search(path) and fault[3] > 0:
                fault[3] -= 1
                self.committed_then_failed += 1
                self.dispatch(method, path, query, body, headers)  # the request is committed …
                if fault[2] is None:
                    raise TimeoutError("timed out")              # … and the answer is lost
                return self.error(fault[2], "InternalError")   # … or replaced by a proxy's 5xx
        return self.dispatch(method, path, query, body, headers)

    def fail_after_commit(self, method: str, path_regex: str, status: int | None, times: int = 1):
        """Commit the next `times` matching requests, then answer `status` (None: a timeout): the case where
        OpenProject wrote the object and the proxy lost or replaced the answer."""
        self.after_commit.append([method, re.compile(path_regex), status, times])

    def dispatch(self, method, path, query, body, headers):
        if path == "/mcp":
            return self.mcp(method, body, headers)
        if not (path == API or path.startswith(API + "/")):
            return self.error(404, "NotFound")
        # 18.0.1 answers 406 to the acknowledgement without a JSON content type, and 204 with an empty JSON object
        # (observed live 2026-12-08; the specification shows no request body). Only what was observed is refused.
        if method == "POST" and path.endswith("/read_ian") and headers.get("Content-Type") != "application/json":
            return self.error(406, "NotAcceptable")
        payload = None
        if body and headers.get("Content-Type") == "application/json":
            payload = json.loads(body.decode("utf-8"))
        try:
            return self.route(method, path[len(API):], query, payload, body, headers)
        except KeyError:
            return self.error(404, "NotFound")

    def error(self, status, ident, message="error"):
        return status, {}, json.dumps({"_type": "Error", "errorIdentifier": E + ident, "message": message}).encode()

    def relation_refused(self, message):
        """18.0.1's refusal of a relation (live, 2026-12-07): 422 MultipleErrors, for a missing permission and for a
        pair already related alike, so a 422 alone does not say which (the specification documents 403 and 409)."""
        errors = [{"_type": "Error", "errorIdentifier": E + "PropertyConstraintViolation", "message": message}]
        return 422, {}, json.dumps({"_type": "Error", "errorIdentifier": E + "MultipleErrors",
                                    "message": "Multiple field constraints have been violated.",
                                    "_embedded": {"errors": errors}}).encode()

    def ok(self, data, status=200):
        return status, {"Content-Type": "application/hal+json"}, json.dumps(data).encode()

    def collection(self, elements, query):
        size = min(int(query.get("pageSize", 20)), self.max_page_size or 10**9)
        offset = int(query.get("offset", 1))
        page = elements[(offset - 1) * size: offset * size]
        return self.ok({"_type": "Collection", "total": len(elements), "count": len(page), "pageSize": size,
                        "offset": offset, "_embedded": {"elements": page}})

    @staticmethod
    def filters(query) -> dict:
        out = {}
        for item in json.loads(query.get("filters", "[]")):
            for key, value in item.items():
                out[key] = value
        return out

    def route(self, method, path, query, payload, raw, headers):  # noqa: C901 (a router)
        parts = path.strip("/").split("/")
        flt = self.filters(query)
        head = parts[0]
        if parts == [""] and method == "GET":   # the root
            # coreVersion only for an administrator (the API's root representer; 18.0.1 showed the lead none)
            root = {"_type": "Root", "instanceName": "OpenProject"}
            return self.ok({**root, "coreVersion": "18.0.1"} if self.users[self.me]["admin"] else root)
        if head == "users" and parts[1:] == ["me"]:
            return self.ok(self.user_repr(self.users[self.me]))
        if head == "activities" and len(parts) == 2 and method == "PATCH" and not isinstance((payload or {}).get("comment"), str):
            # 18.0.1 (live, 2026-12-07): a comment edit takes a string under `comment`; the object form the
            # specification documents ({"comment": {"raw": ...}}) is refused with 400 for every caller, the
            # comment's author editing its own included, before any permission check
            return self.error(400, "BadRequest", "Bad request: comment is invalid")
        refused = self.denied(method, parts, payload)
        if refused == "relation":
            return self.relation_refused("The selected work package cannot be added because you do not have edit "
                                         "permissions for the selected work package.")
        if refused:
            return self.error(refused, {403: "MissingPermission", 422: "PropertyIsReadOnly"}.get(refused, "NotFound"),
                              {403: "You are not authorized to access this resource."}.get(refused, "error"))
        if method == "GET" and head in ("statuses", "types", "roles", "priorities") and len(parts) == 1:
            store = getattr(self, head)
            return self.collection(list(store.values()), query)
        if head == "projects":
            return self.route_projects(method, parts, query, payload, flt)
        if head == "work_packages" and len(parts) >= 2 and parts[1] == "schemas":
            pid, tid = (int(x) for x in parts[2].split("-"))
            return self.schema(pid, tid)
        if head == "users" and len(parts) == 2 and method == "GET":
            user = self.users.get(int(parts[1])) if parts[1].isdigit() else None
            if user is None:
                return self.error(404, "NotFound")
            shown = self.user_repr(user)
            if not self.users[self.me]["admin"]:   # user_model.yml: `admin` has the condition "admin"
                shown.pop("admin")
                if user["id"] != self.me:   # `email`: shown to an administrator and to the account itself
                    shown.pop("email", None)
            return self.ok(shown)
        if head == "users" and len(parts) == 1:
            if method == "GET" and not self.users[self.me]["admin"]:
                # 18.0.1, seen live (2026-12-07): listing users needs a global permission none of the DokuLab roles
                # has; the lead's token got 403 MissingPermission.
                return self.error(403, "MissingPermission")
            if method == "GET":
                login = (flt.get("login") or {}).get("values", [None])[0]
                users = [self.user_repr(u) for u in self.users.values() if login is None or u["login"] == login]
                return self.collection(users, query)
            if method == "POST":
                if any(u["login"] == payload["login"] for u in self.users.values()):
                    return self.error(422, "PropertyConstraintViolation")
                uid = self.new_id()
                self.users[uid] = {"id": uid, "login": payload["login"], "name": f"{payload['firstName']} {payload['lastName']}",
                                   "admin": False, "status": payload.get("status", "invited"), "email": payload.get("email")}
                return self.ok(self.user_repr(self.users[uid]), 201)
        if head == "memberships":
            if method == "GET":
                project = (flt.get("project") or {}).get("values", [None])[0]
                items = [m for m in self.memberships.values() if project is None or _id(m["_links"]["project"]) == str(project)]
                return self.collection([self.membership_titled(m) for m in items], query)
            if method == "POST":
                project, principal = _id(payload["_links"]["project"]), _id(payload["_links"]["principal"])
                if any(_id(m["_links"]["project"]) == project and _id(m["_links"]["principal"]) == principal
                       for m in self.memberships.values()):
                    return self.error(422, "PropertyConstraintViolation")
                mid = self.new_id()
                kind = payload["_links"]["principal"]["href"].rstrip("/").split("/")[-2]   # users or groups
                self.memberships[mid] = {"_type": "Membership", "id": mid, "_links": {
                    "self": _href("memberships", mid), "project": _href("projects", project),
                    "principal": _href(kind, principal), "roles": list(payload["_links"]["roles"])}}
                return self.ok(self.memberships[mid], 201)
        if head == "labels":
            if method == "GET":
                return self.collection(sorted(self.labels.values(), key=lambda v: v["name"].lower()), query)
            if method == "POST":
                found = self.find(self.labels, payload["name"])
                if found:
                    return self.ok(found, 200)
                lid = self.new_id()
                self.labels[lid] = {"_type": "Label", "id": lid, "name": payload["name"], "_links": {"self": _href("labels", lid)}}
                return self.ok(self.labels[lid], 201)
        if head == "versions":
            if method == "POST" and len(parts) == 1:
                project = _id(payload["_links"]["definingProject"])
                if any(v["name"].lower() == payload["name"].lower() and _id(v["_links"]["definingProject"]) == project
                       for v in self.versions.values()):
                    return self.error(422, "PropertyConstraintViolation")
                vid = self.new_id()
                self.versions[vid] = {"_type": "Version", "id": vid, "name": payload["name"],
                                      "sharing": payload.get("sharing", "none"), "status": payload.get("status", "open"),
                                      "_links": {"self": _href("versions", vid), "definingProject": _href("projects", project)}}
                return self.ok(self.versions[vid], 201)
            if method == "PATCH" and len(parts) == 2:
                version = self.versions[int(parts[1])]
                version.update({k: v for k, v in payload.items() if k in ("status", "sharing", "name")})
                return self.ok(version)
        if head == "queries":
            return self.route_queries(method, parts, query, payload, flt)
        if head == "notifications":
            return self.route_notifications(method, parts, query, flt)
        if head == "my_preferences":
            # 18.0.1 (live, 2026-12-07, the lead's token): the specification's path is a redirect, relative, to
            # users/me/preferences: GET 301 (followed), PATCH 308 (refused by the client; nothing written)
            return {"GET": 301}.get(method, 308), {"Location": f"{API}/users/me/preferences"}, b""
        if head == "users" and parts[1:] == ["me", "preferences"]:
            entries = self.preferences.setdefault(self.me, [dict(self.DEFAULT_NOTIFY, _links={"project": {"href": None}})])
            if method == "PATCH":
                # update_my_preferences: the properties sent replace the stored ones; `notifications` as the list
                # sent (whether 18.0.1 merges or replaces the list is not read: the tool sends the whole list)
                entries[:] = [dict(e) for e in payload.get("notifications", entries)]
            return self.ok({"_type": "UserPreferences", "notifications": entries,
                            "_links": {"self": {"href": f"{API}/users/me/preferences"}, "user": _href("users", self.me)}})
        if head == "grids" and method == "GET":
            return self.collection(list(self.grids.values()), query)
        return self.route_work(method, parts, query, payload, raw, headers, flt)

    def membership_titled(self, membership):
        """A membership as the collection shows it: the principal's name and each role's name as link titles."""
        links = dict(membership["_links"])
        user = self.users.get(int(_id(links["principal"]) or 0))
        if user:
            links["principal"] = dict(links["principal"], title=user["name"])
        links["roles"] = [dict(r, title=self.roles.get(int(_id(r)), {}).get("name", "")) for r in links["roles"]]
        return {**membership, "_links": links}

    # -- notifications (TASK-096) --------------------------------------------------------------------------------
    # notifications.yml, notification.yml, notification_read.yml (18.0.1): the recipient's own only (another's is
    # 404), filters id and readIAN (`f`/`t`), sortBy id; reason, readIAN, createdAt and the links activity, actor,
    # project, resource (read live 2026-12-07 as the lead: these fields, one unread `watched`).
    def route_notifications(self, method, parts, query, flt):
        mine = [n for n in self.notifications.values() if n["_recipient"] == self.me]
        if len(parts) == 1 and method == "GET":
            for name, spec in flt.items():
                if name == "readIAN":
                    mine = [n for n in mine if n["readIAN"] == (spec["values"][0] in ("t", "true", True))]
                elif name == "id":
                    mine = [n for n in mine if str(n["id"]) in [str(v) for v in spec["values"]]]
                else:
                    return self.error(400, "InvalidQuery")
            for attribute, direction in reversed(json.loads(query.get("sortBy", "[]"))):
                if attribute != "id":
                    return self.error(400, "InvalidQuery")
                mine = sorted(mine, key=lambda n: n["id"], reverse=direction == "desc")
            return self.collection([self.notification_repr(n) for n in mine], query)
        found = next((n for n in mine if parts[1].isdigit() and n["id"] == int(parts[1])), None)
        if found is None:
            return self.error(404, "NotFound")
        if len(parts) == 2 and method == "GET":
            return self.ok(self.notification_repr(found))
        if parts[2:] == ["read_ian"] and method == "POST":
            found["readIAN"] = True
            return 204, {}, b""
        raise KeyError(parts)

    def notification_repr(self, item):
        wp = self.work_packages.get(item["_wp"])
        actor = self.users.get(item["_actor"]) or {}
        return {"_type": "Notification", **{k: v for k, v in item.items() if not k.startswith("_")},
                "_links": {"self": _href("notifications", item["id"]), "activity": _href("activities", item["_activity"]),
                           "actor": dict(_href("users", item["_actor"]), title=actor.get("name", "")),
                           "project": _href("projects", item["_project"]),
                           "resource": dict(_href("work_packages", item["_wp"]), **({"title": wp["subject"]} if wp else {})),
                           "readIAN": {"href": f"{API}/notifications/{item['id']}/read_ian", "method": "post"}}}

    def settings(self, uid) -> dict:
        entries = self.preferences.get(uid) or [dict(self.DEFAULT_NOTIFY)]
        return next((e for e in entries if not ((e.get("_links") or {}).get("project") or {}).get("href")), entries[0])

    @staticmethod
    def stamp(when: datetime.datetime) -> str:
        return when.strftime("%Y-%m-%dT%H:%M:%SZ")

    def record(self, wp: dict, comment: str | None = None, details: list | None = None, created=False, assigned=None):
        """One journal by the caller: a new activity, or with `aggregation` the caller's last one on this work package
        when it changed within the window; its notifications now, or after the window (journal True only)."""
        self.clock += datetime.timedelta(seconds=1)
        last = max((a for a in self.activities.values() if a["_wp"] == wp["id"]), key=lambda a: a["id"], default=None)
        if self.aggregation and last is not None and last.get("_actor") == self.me and not (comment and last["comment"]["raw"]) \
                and self.clock - last["_changed"] <= datetime.timedelta(seconds=self.aggregation):
            net = last["_net"]
            for label, old, new in details or []:   # the changes net out: the first old value, the last new one
                net[label] = (net[label][0] if label in net else old, new)
            last["details"] = self.rendered(net)
            if comment:
                last["comment"] = {"format": "markdown", "raw": comment}
                last["_type"] = "Activity::Comment"
            last["_assigned"] = net["Assignee"][1] if "Assignee" in net and net["Assignee"][0] != net["Assignee"][1] else None
            last["_changed"], last["updatedAt"] = self.clock, self.stamp(self.clock)
            self.pending[last["id"]] = self.clock + datetime.timedelta(seconds=self.aggregation)
            return last["id"]
        aid = self.new_id()
        version = 1 + sum(1 for a in self.activities.values() if a["_wp"] == wp["id"])
        self.activities[aid] = {"_type": "Activity::Comment" if comment else "Activity", "id": aid, "_wp": wp["id"],
                                "version": version, "comment": {"format": "markdown", "raw": comment or ""},
                                "details": self.rendered({label: (old, new) for label, old, new in details or []}),
                                "_net": {label: (old, new) for label, old, new in details or []}, "internal": False,
                                "createdAt": self.stamp(self.clock), "updatedAt": self.stamp(self.clock),
                                "_actor": self.me, "_changed": self.clock, "_assigned": assigned, "_created": created,
                                "_links": {"user": _href("users", self.me), "workPackage": _href("work_packages", wp["id"])}}
        if self.aggregation:
            self.pending[aid] = self.clock + datetime.timedelta(seconds=self.aggregation)
        else:
            self.notify(aid)
        return aid

    def advance(self, seconds: int):
        """The clock moves on; the notifications whose window has passed are created."""
        self.clock += datetime.timedelta(seconds=seconds)
        for aid, due in sorted(self.pending.items()):
            if due <= self.clock:
                del self.pending[aid]
                self.notify(aid)

    def notify(self, aid: int):
        """One notification per other member whose settings ask for it, one reason each (the order is an assumption)."""
        act = self.activities[aid]
        wp = self.work_packages[act["_wp"]]
        project = _id(wp["_links"]["project"])
        changed = {d["raw"].split(" ", 1)[0] for d in act["details"]}
        for uid in list(self.users):
            if uid == act["_actor"] or not self.may_as(uid, "view_work_packages", project):
                continue
            prefs = self.settings(uid)
            reasons = [("assigned", act["_assigned"] == uid and prefs.get("assignee")),
                       ("watched", uid in self.watchers.get(wp["id"], set()) and prefs.get("watched")),
                       ("commented", bool(act["comment"]["raw"]) and prefs.get("workPackageCommented")),
                       ("processed", "Status" in changed and prefs.get("workPackageProcessed")),
                       ("prioritized", "Priority" in changed and prefs.get("workPackagePrioritized")),
                       ("created", act["_created"] and prefs.get("workPackageCreated"))]
            reason = next((r for r, on in reasons if on), None)
            if reason:
                nid = self.new_id()
                self.notifications[nid] = {"id": nid, "reason": reason, "readIAN": False,
                                           "createdAt": self.stamp(self.clock), "_recipient": uid,
                                           "_actor": act["_actor"], "_wp": wp["id"], "_activity": aid, "_project": project}

    def activity_repr(self, act: dict) -> dict:
        """An activity as API v3 shows it: the author's name as the link title, none of the fake's own keys."""
        user = act["_links"]["user"]
        return dict({k: v for k, v in act.items() if k not in ("_actor", "_changed", "_assigned", "_created", "_net")},
                    _links=dict(act["_links"], user=dict(user, title=self.users.get(int(_id(user)), {}).get("name", ""))))

    def may_as(self, uid, permission, project) -> bool:
        me, self.me = self.me, uid
        try:
            return self.may(permission, project)
        finally:
            self.me = me

    def changes(self, wp: dict, links: dict) -> tuple[list[tuple], int | None]:
        """The changes of these links as (label, old, new): status and priority by name, the assignee by user id (None
        when unset); and the new assignee. rendered() writes them as an activity's details."""
        out, assigned = [], None
        for name, store, label in (("status", self.statuses, "Status"), ("priority", self.priorities, "Priority")):
            if name in links and _id(links[name]) != _id(wp["_links"].get(name)):
                old = store.get(int(_id(wp["_links"].get(name)) or 0), {}).get("name", "")
                out.append((label, old, store.get(int(_id(links[name])), {}).get("name", "")))
        if "assignee" in links and _id(links["assignee"]) != _id(wp["_links"].get("assignee")):
            new, old = _id(links["assignee"]), _id(wp["_links"].get("assignee"))
            assigned = int(new) if new else None
            out.append(("Assignee", int(old) if old else None, assigned))
        return out, assigned

    def rendered(self, net: dict) -> list[dict]:
        """An activity's details ("Status changed from Ready to Implementation", "Assignee set to …", "Assignee
        deleted"; OpenProject's wording in the formattable `raw` is an assumption of the fake), a change that netted
        out left out."""
        out = []
        for label, (old, new) in net.items():
            if old == new:
                continue
            if label != "Assignee":
                text = f"{label} changed from {old} to {new}"
            elif old is None:
                text = f"Assignee set to {self.users[new]['name']}"
            elif new is None:
                text = "Assignee deleted"
            else:
                text = f"Assignee changed from {self.users[old]['name']} to {self.users[new]['name']}"
            out.append({"format": "custom", "raw": text})
        return out

    def user_repr(self, user):
        shown = {"_type": "User", "id": user["id"], "login": user["login"], "name": user["name"],
                 "admin": user["admin"], "status": user["status"], "_links": {"self": _href("users", user["id"])}}
        if user.get("email"):
            shown["email"] = user["email"]
        return shown

    def route_projects(self, method, parts, query, payload, flt):
        if len(parts) == 1:
            if method == "GET":
                return self.collection([p for p in self.projects.values() if p["id"] not in self.hidden_projects], query)
            if method == "POST":
                if any(p["identifier"] == payload["identifier"] for p in self.projects.values()):
                    return self.error(422, "PropertyConstraintViolation")
                parent = _id((payload.get("_links") or {}).get("parent"))
                pid = self.add_project(payload["identifier"], payload["name"], int(parent) if parent else None)
                return self.ok(self.projects[pid], 201)
        pid = int(parts[1]) if parts[1].isdigit() else next(p["id"] for p in self.projects.values() if p["identifier"] == parts[1])
        if len(parts) == 2 and method == "GET":
            return self.ok(self.projects[pid])
        if parts[2] == "types" and method == "GET":
            return self.collection([self.types[t] for t in sorted(self.project_types[pid]) if t in self.types], query)
        if parts[2] == "versions" and method == "GET":
            visible = []
            chain = self.ancestors(pid)
            for version in self.versions.values():
                defining = int(_id(version["_links"]["definingProject"]))
                if defining == pid or version["sharing"] == "system" or (
                        defining in chain and version["sharing"] in ("descendants", "hierarchy", "tree")):
                    visible.append(version)
            return self.collection(visible, query)
        if parts[2] == "work_packages":
            return self.route_work(method, ["work_packages"], query, dict(payload or {}, _project=pid), None, {}, self.filters(query))
        raise KeyError(parts)

    def ancestors(self, pid) -> list[int]:
        out = []
        parent = _id(self.projects[pid]["_links"]["parent"])
        while parent:
            out.append(int(parent))
            parent = _id(self.projects[int(parent)]["_links"]["parent"])
        return out

    def schema(self, pid, tid):
        if tid not in self.project_types.get(pid, set()):
            return self.error(404, "NotFound")
        data = {"_type": "Schema"}
        for name in WP_PROPERTIES:
            data[name] = {"type": "String", "name": name[0].upper() + name[1:], "writable": True}
        for name, (kind, writable, multiple) in WP_LINKS.items():
            data[name] = {"type": kind, "name": name, "writable": writable, "location": "_links",
                          **({"options": {"multiple": True}} if multiple else {})}
        data["targetVersions"]["name"] = "Target versions"
        for cid, field in self.custom_fields.items():
            if tid in field["types"]:
                data[f"customField{cid}"] = {"type": "String", "name": field["name"], "writable": True,
                                             **({"maxLength": field["maxLength"]} if field.get("maxLength") else {})}
        return self.ok(data)

    def route_queries(self, method, parts, query, payload, flt):
        if len(parts) == 3 and parts[1] == "filters" and method == "GET":
            if parts[2] in self.filter_names or re.fullmatch(r"customField\d+", parts[2]):
                return self.ok({"_type": "QueryFilter", "id": parts[2]})
            return self.error(404, "NotFound")
        if method == "POST" and (len(parts) == 1 or parts[1:] == ["form"]):
            # 18.0.1, seen live: an operator link whose id holds a raw `<` or `>` is no operator link (422), on the
            # form and on the create alike; the API's own links carry the id percent-encoded.
            for item in payload.get("filters", []):
                href = str(item["_links"].get("operator", {}).get("href", ""))
                if re.search(r"[<>]", href.rsplit("/", 1)[-1]):
                    return self.error(422, "ResourceTypeMismatch")
        if len(parts) == 2 and parts[1] == "form" and method == "POST":
            errors = {}
            for item in payload.get("filters", []):
                name = _id(item["_links"]["filter"])
                if name not in self.filter_names and not re.fullmatch(r"customField\d+", name or ""):
                    errors["filters"] = {"errorIdentifier": E + "PropertyConstraintViolation"}
            # 18.0.1, seen live (2026-12-07): a grouped query that also shows the hierarchy, the default of a new
            # query, is refused on that property.
            if (payload.get("_links") or {}).get("groupBy", {}).get("href") and payload.get("showHierarchies", True):
                errors["showHierarchies"] = {"errorIdentifier": E + "PropertyConstraintViolation"}
            return self.ok({"_type": "Form", "_embedded": {"payload": payload, "validationErrors": errors}})
        if len(parts) == 1 and method == "GET":
            project = flt.get("project") or flt.get("project_id")
            items = list(self.queries.values())
            if project and project["operator"] == "!*":
                items = [q for q in items if not q["_links"]["project"].get("href")]
            elif project:
                items = [q for q in items if _id(q["_links"]["project"]) == str(project["values"][0])]
            return self.collection(items, query)
        if len(parts) == 1 and method == "POST":
            qid = self.new_id()
            links = payload.get("_links") or {}
            self.queries[qid] = {"_type": "Query", "id": qid, "name": payload["name"], "public": bool(payload.get("public")),
                                 "filters": payload.get("filters", []),
                                 "_links": {"self": _href("queries", qid), "user": _href("users", self.me),
                                            "project": links.get("project") or {"href": None},
                                            "sortBy": links.get("sortBy", []), "columns": self.known_columns(links.get("columns", [])),
                                            "groupBy": links.get("groupBy") or {"href": None}},
                                 "showHierarchies": payload.get("showHierarchies", False)}   # 18.0.1, read live 2026-12-07: created without it, stored false
            return self.ok(self.queries[qid], 201)
        if len(parts) == 2 and parts[1].isdigit() and method == "GET":
            return self.view_query(int(parts[1]), query)
        raise KeyError(parts)

    # -- a saved query's results (TASK-096) ---------------------------------------------------------------------
    # GET /api/v3/queries/{id} (query.yml, 18.0.1): the query with `_embedded.results`, a WorkPackageCollection
    # paged by `pageSize` and `offset`, a page number, 20 a page without a page size (read live 2026-12-07: the
    # scratch query's 12 results came 20 a page, `pageSize=5&offset=2` gave the 6th to 10th). Without a `filters` parameter
    # the persisted filters apply; the fake evaluates the filters and sort criteria the DokuLab queries use (status,
    # assignee, priority, type, project; priority and id) and answers 400 to another, so that a test never passes on a
    # filter it ignored. Visibility (query.yml's 404): a public query or one's own; results only of work packages in
    # projects with view_work_packages.
    QUERY_OPERATORS = {"=", "!", "*", "!*", "o", "c"}

    REVERSE = {"blocks": "blocked", "blocked": "blocks", "precedes": "follows", "follows": "precedes",
               "includes": "partof", "partof": "includes", "requires": "required", "required": "requires",
               "duplicates": "duplicated", "duplicated": "duplicates", "relates": "relates"}

    def view_query(self, qid: int, query: dict):
        stored = self.queries.get(qid)
        me = self.users[self.me]
        if stored is None or not (me["admin"] or stored["public"] or _id(stored["_links"]["user"]) == str(self.me)):
            return self.error(404, "NotFound")
        items = [w for w in self.work_packages.values()
                 if me["admin"] or self.may("view_work_packages", _id(w["_links"]["project"]))]
        for item in stored.get("filters", []):
            name = _id(item["_links"]["filter"])
            operator = urllib.parse.unquote(_id(item["_links"]["operator"]) or "")
            values = {_id(v) for v in item["_links"].get("values") or []} | {str(v) for v in item.get("values") or []}
            link = {"status": "status", "assignee": "assignee", "priority": "priority", "type": "type",
                    "project": "project"}.get(name)
            if link is None or operator not in self.QUERY_OPERATORS:
                return self.error(400, "InvalidQuery", f"the fake does not evaluate filter {name} {operator}")
            def value(w, link=link):
                return _id((w["_links"].get(link) or {}).get("href") if isinstance(w["_links"].get(link), dict) else None)
            if operator == "=":
                items = [w for w in items if value(w) in values]
            elif operator == "!":
                items = [w for w in items if value(w) not in values]
            elif operator == "*":
                items = [w for w in items if value(w)]
            elif operator == "!*":
                items = [w for w in items if not value(w)]
            else:   # o / c: open / closed status
                closed = operator == "c"
                items = [w for w in items if self.statuses[int(value(w))]["isClosed"] == closed]
        for href in reversed(stored["_links"].get("sortBy") or []):
            attribute, direction = _id(href).rsplit("-", 1)
            if attribute == "priority":
                key = lambda w: self.priorities.get(int(_id(w["_links"].get("priority")) or 0), {}).get("position", 0)  # noqa: E731
            elif attribute == "id":
                key = lambda w: w["id"]  # noqa: E731
            elif attribute == "updatedAt":   # "Active assignments" (the fake writes updatedAt on a PATCH)
                key = lambda w: str(w.get("updatedAt") or "")  # noqa: E731
            else:
                return self.error(400, "InvalidQuery", f"the fake does not sort by {attribute}")
            items = sorted(items, key=key, reverse=direction == "desc")
        size, offset = min(int(query.get("pageSize", 20)), self.max_page_size or 10**9), int(query.get("offset", 1))
        page = [self.titled(w) for w in items[(offset - 1) * size: offset * size]]
        results = {"_type": "WorkPackageCollection", "total": len(items), "count": len(page), "pageSize": size,
                   "offset": offset, "_embedded": {"elements": page}}
        columns = [dict(c, title=self.column_title(_id(c))) for c in stored["_links"].get("columns") or []]
        return self.ok({**stored, "_links": {**stored["_links"], "columns": columns}, "_embedded": {"results": results}})

    def column_title(self, name: str) -> str:
        field = self.custom_fields.get(int(name[len("customField"):])) if name.startswith("customField") else None
        return field["name"] if field else name

    def titled(self, wp: dict) -> dict:
        """A work package as a collection or an embedding shows it: its links carry the linked resource's title
        (link.yml: `title`), here for the links the selection prints."""
        stores = {"project": (self.projects, "name"), "type": (self.types, "name"), "priority": (self.priorities, "name"),
                  "status": (self.statuses, "name"), "targetVersions": (self.versions, "name"),
                  "assignee": (self.users, "name")}
        links = dict(wp["_links"])
        for name, (store, attribute) in stores.items():
            def title(link):
                ident = _id(link)
                found = store.get(int(ident)) if ident and ident.isdigit() else None
                return dict(link, title=found[attribute]) if found else link
            value = links.get(name)
            if isinstance(value, list):
                links[name] = [title(v) for v in value]
            elif isinstance(value, dict) and value.get("href"):
                links[name] = title(value)
        return {**wp, "_links": links}

    # -- work packages (TASK-095) -------------------------------------------------------------------------------
    def wp_repr(self, wp):
        return wp

    COLUMN_ALIASES = {"version": "targetVersions"}   # 18.0.1, observed 2026-12-07

    def known_columns(self, columns: list) -> list:
        kept = []
        for link in columns:
            name = _id(link)
            if name in self.COLUMN_ALIASES:
                kept.append({"href": f"/api/v3/queries/columns/{self.COLUMN_ALIASES[name]}"})
            elif name in self.column_names or re.fullmatch(r"customField\d+", name or ""):
                kept.append(link)
            else:
                self.ignored.append(("POST", "queries", f"column {name}"))
        return kept

    def known_links(self, method: str, path: str, links: dict) -> dict:
        """The links of a work package payload the server keeps: a writable name of the schema. Another name is
        dropped without an error, as 18.0.1 does (`version`), and recorded in self.ignored. The fake checks
        permissions (denied) on the raw payload first, so a role without edit_work_packages that sends an unknown
        link gets 403; the real order of those two checks is not read."""
        kept = {}
        for name, link in (links or {}).items():
            spec = WP_LINKS.get(name)
            if spec and spec[1]:
                kept[name] = link
            elif name not in WP_OWN_LINKS:
                self.ignored.append((method, path, name))
        return kept

    def refusal(self, payload: dict, current: dict | None = None) -> str | None:
        """What OpenProject 18.0.1 refuses on a work package write (422 with this identifier), or None."""
        user = self.users[self.me]
        links = payload.get("_links") or {}
        if current is None:
            if not str(payload.get("subject") or "").strip() or not links.get("type") or \
                    not (links.get("project") or payload.get("_project")):
                return "PropertyConstraintViolation"   # subject, type and project are required
        if "createdAt" in payload and not (user["admin"] and self.write_readonly_attributes):
            return "PropertyIsReadOnly"
        for key, value in payload.items():
            field = self.custom_fields.get(int(key[len("customField"):])) if re.fullmatch(r"customField\d+", key) else None
            if field and value is not None:
                if field.get("maxLength") and len(str(value)) > field["maxLength"]:
                    return "PropertyConstraintViolation"
                if field.get("regexp") and not re.search(field["regexp"], str(value)):
                    return "PropertyConstraintViolation"
        if self.closed_version(links, current):
            return "PropertyConstraintViolation"
        # The role's workflow holds a change of an existing work package only. At creation 18.0.1 takes any status
        # (live permission checks, 2026-12-07: the worker created a Task in Done; its form validated Done and Ready
        # while the schema listed only Backlog as allowed).
        if "status" in links and not user["admin"] and current is not None:
            target = int(_id(links["status"]))
            start = int(_id(current["_links"]["status"]))
            if target != start:
                project = str(_id(links.get("project")) or payload.get("_project") or _id((current or {})["_links"]["project"]))
                type_id = int(_id(links.get("type") or (current or {}).get("_links", {}).get("type")))
                roles = self.roles_in(project)
                assignee = current is not None and _id((current["_links"].get("assignee") or {})) == str(self.me)
                if not any(frm == start and to == target and (assignee or not own)
                           for rid in roles for frm, to, own in self.workflows.get((rid, type_id), set())):
                    return "PropertyConstraintViolation"   # no transition of this role ("no valid transition exists")
        return None

    def roles_in(self, project) -> list[int]:
        return [int(_id(r)) for m in self.memberships.values()
                if _id(m["_links"]["principal"]) == str(self.me) and _id(m["_links"]["project"]) == str(project)
                for r in m["_links"]["roles"]]

    def may(self, permission: str, project) -> bool:
        return any(permission in self.role_permissions.get(rid, set()) for rid in self.roles_in(project))

    def denied(self, method: str, parts: list[str], payload) -> int | None:  # noqa: C901 (one rule per endpoint)
        """The permission check OpenProject makes for a non-administrator (an administrator passes every one): the
        status to answer, or None. Only the endpoints the tools and the guide's permission table call."""
        if self.users[self.me]["admin"]:
            return None
        payload = payload or {}
        head, n = parts[0], len(parts)
        need = lambda permission, project: None if self.may(permission, project) else 403  # noqa: E731
        if head == "users" and method == "POST":
            return 403
        if head == "memberships" and method != "GET":
            return need("manage_members", _id(payload.get("_links", {}).get("project")))
        if head == "projects" and n == 1 and method == "POST":
            return 403
        if head == "projects" and n >= 2:
            pid = parts[1] if parts[1].isdigit() else next((str(p["id"]) for p in self.projects.values()
                                                             if p["identifier"] == parts[1]), None)
            if n == 2 and method == "PATCH":
                return need("edit_project", pid)
            if n == 3 and parts[2] == "work_packages" and method == "POST":
                return need("add_work_packages", pid)
        if head == "versions" and method in ("POST", "PATCH"):
            version = self.versions.get(int(parts[1])) if n == 2 and parts[1].isdigit() else None
            project = _id((version or payload)["_links"].get("definingProject"))
            return need("manage_versions", project)
        if head == "queries" and n == 1 and method == "POST" and payload.get("public"):
            project = _id((payload.get("_links") or {}).get("project"))
            ok = self.may("manage_public_queries", project) if project else \
                any(self.may("manage_public_queries", p) for p in self.projects)
            return None if ok else 403
        if head == "activities" and n == 2 and method == "PATCH":
            # the specification says "edit journals"; the role permissions are edit_work_package_comments (anyone's)
            # and edit_own_work_package_comments (the author's own)
            activity = self.activities.get(int(parts[1])) if parts[1].isdigit() else None
            if activity is None:
                return None
            project = _id(self.work_packages[activity["_wp"]]["_links"]["project"])
            own = _id(activity["_links"]["user"]) == str(self.me) and self.may("edit_own_work_package_comments", project)
            return None if own else need("edit_work_package_comments", project)
        if head == "attachments" and n == 2 and method == "DELETE":
            # the specification: edit permission for the container (not read live on 18.0.1: whether
            # add_work_package_attachments also deletes is unknown; the permission row accepts both answers)
            attachment = self.attachments.get(int(parts[1])) if parts[1].isdigit() else None
            if attachment is None:
                return None
            return need("edit_work_packages", _id(self.work_packages[attachment["_wp"]]["_links"]["project"]))
        if head == "work_packages" and n == 1 and method == "POST":
            return need("add_work_packages", _id((payload.get("_links") or {}).get("project")) or payload.get("_project"))
        if head == "work_packages" and n >= 2 and parts[1].isdigit():
            wp = self.work_packages.get(int(parts[1]))
            if wp is None:
                return None
            project = _id(wp["_links"]["project"])
            if not self.may("view_work_packages", project):
                return 404
            if n == 2 and method == "DELETE":
                return need("delete_work_packages", project)
            if n == 2 and method == "PATCH":
                links = payload.get("_links") or {}
                other = [k for k in payload if k not in ("lockVersion", "_links")] + \
                    [k for k in links if k not in ("status", "targetVersions")]
                if other and not self.may("edit_work_packages", project):
                    # a role that may change the status reaches the update and is refused per attribute, 422 (the
                    # worker's form, 2026-12-07: "Type was attempted to be written but is not writable"); one that
                    # may change nothing is refused as a whole
                    return 422 if self.may("change_work_package_status", project) else 403
                # assign_versions for the target versions: the permission's name; that it governs `targetVersions`
                # on 18.0.1 is not read live
                if "targetVersions" in links and not (self.may("assign_versions", project) or self.may("edit_work_packages", project)):
                    return 403
                if "status" in links and not (self.may("change_work_package_status", project)
                                              or self.may("edit_work_packages", project)):
                    return 403
            if n == 3 and method == "POST" and parts[2] == "activities":
                # 18.0.1 (live permission checks, 2026-12-07): the reader's comment answers 404, not 403
                return None if self.may("add_work_package_comments", project) else 404
            if n == 3 and method == "POST" and parts[2] == "watchers":
                # the specification (18.0.1, work_package_watchers.yml): view work package for oneself, add work
                # package watchers for another user
                if _id(payload.get("user")) == str(self.me):
                    return None
                return need("add_work_package_watchers", project)
            if n == 4 and method == "DELETE" and parts[2] == "watchers":
                return need("delete_work_package_watchers", project)  # the specification: delete work package watchers
            if n == 3 and method == "POST" and parts[2] == "relations":
                return None if self.may("manage_work_package_relations", project) else "relation"
            if n == 3 and method == "POST":
                return need({"activities": "add_work_package_comments",
                             "attachments": "add_work_package_attachments"}.get(parts[2], "edit_work_packages"), project)
        return None

    def closed_version(self, links: dict, current: dict | None = None) -> bool:
        """A closed (or locked) version takes no new target: 18.0.1 offers only the open versions as allowed values
        of `targetVersions` (20 in a scratch child project, against 28 for `observedInVersions`, closed ones included).
        Only a version the write adds is checked: one the work package already held before it was closed stays.
        That the write is refused (422) rather than the version dropped is not read live."""
        if "targetVersions" not in (links or {}):
            return False
        held = {_id(x) for x in ((current or {}).get("_links") or {}).get("targetVersions") or []}
        for link in links["targetVersions"] or []:
            vid = _id(link)
            if vid is None or vid in held:
                continue
            version = self.versions.get(int(vid))
            if version and version.get("status") in ("closed", "locked"):
                return True
        return False

    def route_work(self, method, parts, query, payload, raw, headers, flt):  # noqa: C901
        head = parts[0]
        if head == "work_packages" and len(parts) == 1:
            if method == "GET":
                items = list(self.work_packages.values())
                if "status" not in flt:   # the collection's default filter: open statuses only
                    items = [w for w in items if not self.statuses[int(_id(w["_links"]["status"]))]["isClosed"]]
                for key, spec in flt.items():
                    if key.startswith("customField") and spec["operator"] == "*":
                        items = [w for w in items if w.get(key)]
                    elif key.startswith("customField"):
                        items = [w for w in items if w.get(key) in spec["values"]]
                    elif key == "project":  # 18.0.1: each project with its descendants, unless includeSubprojects=false
                        wanted = {str(v) for v in spec["values"]}
                        if query.get("includeSubprojects") != "false" or self.ignores_include_subprojects:
                            wanted |= {str(pid) for pid in self.projects if wanted & {str(a) for a in self.ancestors(pid)}}
                        items = [w for w in items if _id(w["_links"]["project"]) in wanted]
                return self.collection(items, query)
            if method == "POST":
                payload = dict(payload)
                pid = payload.pop("_project", None) or _id(payload["_links"]["project"])
                refused = self.refusal({**payload, "_project": pid})
                if refused:
                    return self.error(422, refused)
                wid = self.new_id()
                links = {"targetVersions": [], "observedInVersions": [],   # 18.0.1: empty lists, never absent
                         **self.known_links(method, "/".join(parts), payload.get("_links"))}
                if "status" not in links:   # a work package starts in the default status
                    default = next((sid for sid, st in self.statuses.items() if st["isDefault"]), None)
                    if default is not None:
                        links["status"] = _href("statuses", default)
                wp = {"_type": "WorkPackage", "id": wid, "lockVersion": 0, **{k: v for k, v in payload.items() if k != "_links"},
                      "_links": {**links, "self": _href("work_packages", wid), "project": _href("projects", pid),
                                 "author": _href("users", self.me)}}
                self.work_packages[wid] = wp
                return self.ok(wp, 201)
        if head == "work_packages" and len(parts) == 2:
            wid = int(parts[1])
            wp = self.work_packages[wid]
            if method == "GET":
                return self.ok(wp)
            if method == "DELETE":
                del self.work_packages[wid]
                for rid in [k for k, r in self.relations.items() if str(wid) in (_id(r["_links"]["from"]), _id(r["_links"]["to"]))]:
                    del self.relations[rid]
                return 204, {}, b""
            if method == "PATCH":
                if self.conflicts.get(wid):
                    self.conflicts[wid] -= 1
                    wp["lockVersion"] += 1
                if payload.get("lockVersion") != wp["lockVersion"]:
                    return self.error(409, "UpdateConflict")
                refused = self.refusal(payload, wp)
                if refused:
                    return self.error(422, refused)
                if self.journal:
                    details, assigned = self.changes(wp, payload.get("_links") or {})
                    if details:
                        self.record(wp, details=details, assigned=assigned)
                for key, value in payload.items():
                    if key == "_links":
                        wp["_links"].update(self.known_links(method, "/".join(parts), value))
                    elif key != "lockVersion":
                        wp[key] = value
                wp["lockVersion"] += 1
                wp["updatedAt"] = f"2026-12-07T21:{wp['lockVersion'] % 60:02d}:{wid % 60:02d}Z"
                return self.ok(wp)
        if head == "work_packages" and len(parts) == 3 and parts[2] == "form" and method == "POST":
            # POST work_packages/{id}/form (18.0.1, seen live): the payload as the server would take it, its unknown
            # links dropped without a validation error (`version`: the answer holds `targetVersions: []`).
            wp = self.work_packages[int(parts[1])]
            links = self.known_links(method, "/".join(parts), payload.get("_links"))
            refused = self.refusal({**payload, "_links": links}, wp)
            answer = {k: v for k, v in payload.items() if k not in ("_links", "lockVersion")}
            answer["_links"] = {**{k: v for k, v in wp["_links"].items() if k in WP_LINKS}, **links}
            errors = {"base": {"errorIdentifier": E + refused}} if refused else {}
            return self.ok({"_type": "Form", "_embedded": {"payload": answer, "validationErrors": errors}})
        if head == "relations" and len(parts) == 2 and method == "GET":
            if self.unreadable_relations:   # a test: the lead cannot read a relation back
                return 404, {}, b""
            return self.ok(self.relations[int(parts[1])])
        if head == "time_entries" and len(parts) == 1 and method == "GET":
            wid = str((self.filters(query).get("work_package") or {}).get("values", [None])[0])
            return self.collection([e for e in self.time_entries.values() if e.get("_wp") == wid and self.sees_time(e)],
                                   query)
        if head == "relations" and len(parts) == 1 and method == "GET":
            # GET /api/v3/relations (documented filters: from, to, involved, type); 18.0.1 documents no GET on
            # /work_packages/{id}/relations, so the fake has none.
            items = list(self.relations.values())
            for name, spec in self.filters(query).items():
                values = {str(v) for v in spec["values"]}
                ends = {"from": ("from",), "to": ("to",), "involved": ("from", "to")}.get(name)
                if ends:
                    items = [r for r in items if any(str(_id(r["_links"][e])) in values for e in ends)]
                elif name == "type":
                    items = [r for r in items if r["type"] in values]
                else:   # 18.0.1 (read live 2026-12-07): a filter it does not know is refused, not ignored
                    return self.error(400, "InvalidQuery")
            if not self.users[self.me]["admin"]:   # relations between work packages one may see
                items = [r for r in items if all(self.may("view_work_packages", _id(self.work_packages[int(_id(r["_links"][e]))]["_links"]["project"]))
                                                 for e in ("from", "to") if int(_id(r["_links"][e])) in self.work_packages)]
            # relation_read_model.yml (18.0.1) documents `_embedded.from` and `_embedded.to`, the two work packages; that
            # the collection embeds them is the specification's model, not read live (2026-12-07). `embed_relations`
            # False answers without them, as a server that does not.
            if self.embed_relations:
                items = [{**r, "_embedded": {e: self.titled(self.work_packages[int(_id(r["_links"][e]))])
                                             for e in ("from", "to") if int(_id(r["_links"][e])) in self.work_packages}}
                         for r in items]
            return self.collection(items, query)
        if head == "work_packages" and len(parts) == 3 and parts[2] == "relations":
            wid = int(parts[1])
            if method == "POST":
                pair = {str(wid), _id(payload["_links"]["to"])}
                if any({_id(r["_links"]["from"]), _id(r["_links"]["to"])} == pair for r in self.relations.values()):
                    return self.relation_refused("This relation would create a circular dependency.")
                rid = self.new_id()
                kind, frm, to = payload["type"], _href("work_packages", wid), payload["_links"]["to"]
                if self.canonical_relations and kind in ("blocked", "follows", "duplicated", "partof", "requires"):
                    kind = {"blocked": "blocks", "follows": "precedes", "duplicated": "duplicates",
                            "partof": "includes", "requires": "required"}[kind]
                    frm, to = to, frm
                self.relations[rid] = {"_type": "Relation", "id": rid, "type": kind, "reverseType": self.REVERSE.get(kind),
                                       "_links": {"self": _href("relations", rid), "from": frm, "to": to}}
                return self.ok(self.relations[rid], 201)
        if head == "work_packages" and len(parts) == 3 and parts[2] == "activities":
            wid = int(parts[1])
            if method == "GET":
                items = [self.activity_repr(a) for a in self.activities.values() if a["_wp"] == wid]
                if self.activities_without_total:   # a test (TASK-096 MCP rows): an answer without its counts
                    return self.ok({"_type": "Collection", "_embedded": {"elements": items}})
                return self.collection(items, query)
            if method == "POST" and self.journal:
                aid = self.record(self.work_packages[wid], comment=payload["comment"]["raw"])
                return self.ok(self.activity_repr(self.activities[aid]), 201)
            if method == "POST":
                aid = self.new_id()
                self.activities[aid] = {"_type": "Activity::Comment", "id": aid, "_wp": wid, "comment": payload["comment"],
                                        "_links": {"user": _href("users", self.me)}}  # the author: the caller
                return self.ok(self.activities[aid], 201)
        if head == "work_packages" and len(parts) == 3 and parts[2] == "attachments":
            wid = int(parts[1])
            if method == "GET":
                return self.collection([{k: v for k, v in a.items() if k != "_content"}
                                        for a in self.attachments.values() if a["_wp"] == wid], query)
            if method == "POST":
                meta, content = self.multipart(raw, headers)
                stored = content + (b"x" if self.corrupt_uploads else b"")
                aid = self.new_id()
                self.attachments[aid] = {"_type": "Attachment", "id": aid, "_wp": wid, "fileName": meta.get("fileName"),
                                         "fileSize": len(stored), "_content": stored,
                                         "digest": {"algorithm": "md5", "hash": hashlib.md5(stored).hexdigest()},  # noqa: S324
                                         "_links": {"self": _href("attachments", aid),
                                                    "downloadLocation": {"href": f"{API}/attachments/{aid}/content"}}}
                return self.ok({k: v for k, v in self.attachments[aid].items() if k != "_content"}, 201)
        if head == "work_packages" and len(parts) == 3 and parts[2] == "watchers" and method == "POST":
            user = self.users[int(_id(payload["user"]))]
            watchers = self.watchers.setdefault(int(parts[1]), set())
            known = user["id"] in watchers
            watchers.add(user["id"])
            return self.ok(self.user_repr(user), 200 if known else 201)
        if head == "work_packages" and len(parts) == 4 and parts[2] == "watchers" and method == "DELETE":
            self.watchers.setdefault(int(parts[1]), set()).discard(int(parts[3]))
            return 204, {}, b""
        if head == "activities" and len(parts) == 2 and method == "PATCH":
            activity = self.activities[int(parts[1])]
            activity["comment"] = {"format": "markdown", "raw": payload["comment"]}   # sent as a string, read as raw
            return self.ok(activity)
        if head == "activities" and len(parts) == 2 and method == "GET":   # the permission rows' read-back
            activity = self.activities.get(int(parts[1])) if parts[1].isdigit() else None
            if activity is None or self.visible_wp(activity["_wp"]) is None:
                return 404, {}, b""
            return self.ok(self.activity_repr(activity))
        if head == "attachments" and len(parts) == 2 and method == "DELETE":
            del self.attachments[int(parts[1])]
            return 204, {}, b""
        if head == "attachments" and len(parts) == 3 and parts[2] == "content" and method == "GET":
            return 200, {"Content-Type": "application/octet-stream"}, self.attachments[int(parts[1])]["_content"]
        raise KeyError(parts)

    @staticmethod
    def multipart(raw: bytes, headers: dict):
        boundary = headers["Content-Type"].split("boundary=", 1)[1].encode()
        meta, content = {}, b""
        for part in raw.split(b"--" + boundary):
            if b"\r\n\r\n" not in part:
                continue
            head, data = part.split(b"\r\n\r\n", 1)
            data = data[:-2] if data.endswith(b"\r\n") else data
            if b'name="metadata"' in head:
                meta = json.loads(data.decode())
            elif b'name="file"' in head:
                content = data
        return meta, content

    # -- the native MCP endpoint (TASK-096) -----------------------------------------------------------------------
    # POST /mcp as OpenProject 18.0.1 serves it (the lead's probes with the role accounts' tokens, 2026-12-07: the
    # account's API token as Bearer, no session, JSON answers, the server and tools of services/openproject/mcp-18.0.1.yaml)
    # and as the v18.0.1 source writes it (app/services/mcp_tools/*.rb, app/services/mcp_resources*.rb, lib/api/mcp.rb).
    # Every writing tool goes through the API v3 side of this fake (`route`), so the same permission rules (`denied`)
    # and workflows (`refusal`) decide. Assumptions of the fake, 2026-12-07 (not read live):
    # - a refused service answers an ordinary result {"error": <message>} with isError false (the source's
    #   McpTools::Base#handle_request; its specs read `structuredContent.error`); `mcp_refusal` gives other forms
    #   ("isError", "jsonrpc", "http") for the tests, none of which is a refusal to the client;
    # - an unknown tool answers JSON-RPC -32602 and arguments outside the tool's schema answer isError (the mcp gem;
    #   the source's specs show isError for an enum value outside the schema; the unknown tool's code is not read);
    # - the Bearer token is taken on /mcp only (whether API v3 takes it too is not read; the API client sends Basic);
    # - the initialized notification answers 202 with no body (the server returns nothing for a notification);
    # - an internal comment is refused (WorkPackages::CreateNoteContract: Enterprise plan, project setting and
    #   add_internal_comments; the Community edition never has the first);
    # - search_users and the `user` resource list every account but the administrator; another account's login and
    #   e-mail are shown only to a caller holding edit_work_packages somewhere (the probe saw the first item of the
    #   lead's list with them and the first item of the worker's and the reader's without; the rule is not read); a
    #   caller's own item shows them; the `user` template is https://<host>/api/v3/users/{id} (the source) and answers
    #   no content for an account not listed;
    # - get_work_package_form refuses an update form without edit_work_packages or change_work_package_status, and a
    #   creation form without add_work_packages (the source's own checks; UpdateContract.update_allowed? not read);
    # - search_work_packages' condensed item holds id, subject, lockVersion and the project, status, type, author and
    #   assignee links (the source's condensed lists, fewer attributes);
    # - create_time_entry needs log_time or log_own_time in the work package's project (the costs module's
    #   permissions; no DokuLab role holds either); GET time_entries lists only the entries the caller sees
    #   (`sees_time`: view_time_entries, or view_own_time_entries for its own; no DokuLab role holds either, so the
    #   lead's list is empty, answered 200, never a 403).
    # `mcp_write_then_refuse` makes a refused writing tool write anyway (as an administrator) and still answer the
    # refusal: the case the runner's read-back must catch.
    def mcp(self, method, body, headers):
        if method != "POST":
            return 500, {}, b""   # GET /mcp answered 500 on 18.0.1 (2026-12-07)
        message = json.loads(body.decode("utf-8"))
        if "id" not in message:
            return 202, {}, b""
        rid, name, params = message["id"], message.get("method"), message.get("params") or {}
        expected = self.mcp_expected
        if name == "initialize":
            return self.mcp_answer(rid, {"protocolVersion": expected["server"]["protocol"],
                                         "capabilities": {"logging": {}, "prompts": {}, "resources": {}, "tools": {}},
                                         "serverInfo": {"name": expected["server"]["name"], "title": "OpenProject",
                                                        "version": expected["server"]["version"]}})
        if name == "tools/list":
            return self.mcp_answer(rid, {"tools": [
                {"name": tool, "annotations": {"readOnlyHint": spec["read_only"]},
                 "inputSchema": {"type": "object", "properties": {a: {} for a in spec["args"]}}}
                for tool, spec in expected["tools"].items()]})
        if name == "resources/templates/list":
            return self.mcp_answer(rid, {"resourceTemplates": [
                {"name": "user", "uriTemplate": "https://openproject.example.invalid/api/v3/users/{id}",
                 "mimeType": "application/json"}]})
        if name == "resources/read":
            found = re.fullmatch(r"https://openproject\.example\.invalid/api/v3/users/(\d+)", str(params.get("uri")))
            user = self.users.get(int(found.group(1))) if found else None
            if user is None or user["admin"]:
                return self.mcp_answer(rid, {"contents": []})
            return self.mcp_answer(rid, {"contents": [{"uri": params["uri"], "mimeType": "application/json",
                                                       "text": json.dumps(self.user_item(user))}]})
        if name != "tools/call":
            return self.mcp_answer(rid, error=(-32601, "Method not found"))
        tool, args = params["name"], params.get("arguments") or {}
        self.mcp_calls.append((tool, dict(args)))
        if tool not in expected["tools"]:
            return self.mcp_answer(rid, error=(-32602, "Tool not found"))
        if not set(args) <= set(expected["tools"][tool]["args"]):
            return self.mcp_answer(rid, {"content": [{"type": "text", "text": "Invalid arguments"}], "isError": True})
        kind, data = getattr(self, "tool_" + tool)(**args)
        if kind != "ok" and self.mcp_write_then_refuse and not expected["tools"][tool]["read_only"]:
            admin, self.users[self.me]["admin"] = self.users[self.me]["admin"], True
            try:
                getattr(self, "tool_" + tool)(**args)
            finally:
                self.users[self.me]["admin"] = admin
        if kind == "ok":
            return self.mcp_answer(rid, {"content": [{"type": "text", "text": json.dumps(data)}],
                                         "structuredContent": data, "isError": False})
        if self.mcp_garble:   # a refusal in no form the client knows
            return self.mcp_answer(rid, {"content": [], "isError": False})
        if self.mcp_refusal == "isError":
            return self.mcp_answer(rid, {"content": [{"type": "text", "text": data}], "isError": True})
        if self.mcp_refusal == "jsonrpc":
            return self.mcp_answer(rid, error=(-32600, data))
        if self.mcp_refusal == "http":
            return 403, {"Content-Type": "application/json"}, json.dumps(
                {"jsonrpc": "2.0", "error": {"code": -32600, "message": data}}).encode()
        error = {"error": data}
        return self.mcp_answer(rid, {"content": [{"type": "text", "text": json.dumps(error)}],
                                     "structuredContent": error, "isError": False})

    def mcp_answer(self, rid, result=None, error=None):
        message = {"jsonrpc": "2.0", "id": rid}
        if error:
            message["error"] = {"code": error[0], "message": error[1]}
        else:
            message["result"] = result
        if self.mcp_stream:
            return 200, {"Content-Type": "text/event-stream"}, \
                f"event: message\ndata: {json.dumps(message)}\n\n".encode()
        return 200, {"Content-Type": "application/json; charset=utf-8"}, json.dumps(message).encode()

    def api(self, method, path, payload=None):
        """The API v3 side, as the caller: (status, the answer's JSON or None)."""
        try:
            status, _, body = self.route(method, path, {}, payload, None, {})
        except KeyError:
            return 404, None
        return status, (json.loads(body) if body else None)

    @staticmethod
    def written(status, data):
        if status in (200, 201, 204):
            return "ok", data or {}
        identifier = str((data or {}).get("errorIdentifier", "")).rsplit(":", 1)[-1]
        return "refused", f"{identifier} (the fake's API v3 answer {status})"

    def visible_wp(self, wid):
        wp = self.work_packages.get(int(wid)) if str(wid).isdigit() else None
        if wp is None or not (self.users[self.me]["admin"] or self.may("view_work_packages", _id(wp["_links"]["project"]))):
            return None
        return wp

    NOT_FOUND = "The given work package could not be found."

    def user_full(self, user):
        return {**self.user_repr(user), "email": user.get("email", f"{user['login']}@agents.invalid")}

    def tool_current_user(self):
        return "ok", self.user_full(self.users[self.me])

    def tool_create_work_package(self, data):
        return self.written(*self.api("POST", "/work_packages", data))

    def tool_update_work_package(self, id, data):  # noqa: A002 (the tool's argument name)
        if not self.visible_wp(id):
            return "refused", self.NOT_FOUND
        return self.written(*self.api("PATCH", f"/work_packages/{id}", data))

    def tool_create_work_package_comment(self, work_package_id, comment, internal=False):
        if not self.visible_wp(work_package_id):
            return "refused", self.NOT_FOUND
        if internal:
            return "refused", "Internal comments require the Enterprise plan."
        return self.written(*self.api("POST", f"/work_packages/{work_package_id}/activities", {"comment": {"raw": comment}}))

    def tool_create_work_package_relation(self, from_work_package_id, to_work_package_id, type="relates",  # noqa: A002
                                          description=None, lag=None):
        if not self.visible_wp(from_work_package_id) or not self.visible_wp(to_work_package_id):
            return "refused", self.NOT_FOUND
        return self.written(*self.api("POST", f"/work_packages/{from_work_package_id}/relations",
                                      {"type": type, "_links": {"to": _href("work_packages", to_work_package_id)}}))

    def relation_for_change(self, id):  # noqa: A002
        relation = self.relations.get(int(id))
        if relation is None or not all(self.visible_wp(_id(relation["_links"][e])) for e in ("from", "to")):
            return None, "The given relation could not be found."
        project = _id(self.work_packages[int(_id(relation["_links"]["from"]))]["_links"]["project"])
        if not (self.users[self.me]["admin"] or self.may("manage_work_package_relations", project)):
            return None, "You are not authorized to access this resource."
        return relation, None

    def tool_update_work_package_relation(self, id, type=None, description=None, lag=None):  # noqa: A002
        relation, refused = self.relation_for_change(id)
        if relation is None:
            return "refused", refused
        if type:
            relation["type"] = type
        return "ok", relation

    def tool_delete_work_package_relation(self, id):  # noqa: A002
        relation, refused = self.relation_for_change(id)
        if relation is None:
            return "refused", refused
        return "ok", self.relations.pop(relation["id"])

    @staticmethod
    def page(items, page=None, size=40):
        page = int(page or 1)
        return "ok", {"items": items[(page - 1) * size: page * size], "total": len(items)}

    def tool_list_work_package_comments(self, work_package_id, page=None):
        if not self.visible_wp(work_package_id):
            return "refused", "Can't find given work package."
        return self.page([a for a in self.activities.values() if a["_wp"] == int(work_package_id)], page)

    def tool_list_work_package_relations(self, work_package_id):
        if not self.visible_wp(work_package_id):
            return "refused", "Can't find given work package."
        return self.page([r for r in self.relations.values()
                          if str(work_package_id) in (_id(r["_links"]["from"]), _id(r["_links"]["to"]))])

    def tool_search_work_packages(self, project_id=None, page=None, **filters):
        items = [{"id": w["id"], "subject": w.get("subject"), "lockVersion": w["lockVersion"],
                  "_links": {k: v for k, v in w["_links"].items() if k in ("project", "status", "type", "author", "assignee")}}
                 for w in self.work_packages.values() if self.visible_wp(w["id"])
                 and (project_id is None or _id(w["_links"]["project"]) == str(project_id))]
        return self.page(items, page)

    def user_item(self, user):
        full = self.users[self.me]["admin"] or any(self.may("edit_work_packages", p) for p in self.projects)
        if full or user["id"] == self.me:
            return self.user_full(user)
        return {"_type": "User", "id": user["id"], "name": user["name"], "avatar": "",
                "_links": {"self": _href("users", user["id"])}}

    def tool_search_users(self, page=None, search_term=None):
        return self.page([self.user_item(u) for u in self.users.values() if not u["admin"]], page, size=100)

    def tool_get_work_package_form(self, project_id=None, type_id=None, work_package_id=None):
        admin = self.users[self.me]["admin"]
        if work_package_id is not None:
            wp = self.visible_wp(work_package_id)
            if wp is None:
                return "refused", self.NOT_FOUND
            project = _id(wp["_links"]["project"])
            if not (admin or self.may("edit_work_packages", project) or self.may("change_work_package_status", project)):
                return "refused", "You are not allowed to edit this work package."
            return "ok", {"_type": "Form", "_embedded": {"payload": {"subject": wp.get("subject")}, "schema": {}}}
        if not (admin or self.may("add_work_packages", str(project_id))):
            return "refused", "You are not allowed to create work packages in this project."
        return "ok", {"_type": "Form", "_embedded": {"payload": {}, "schema": {}}}

    def sees_time(self, entry) -> bool:
        """TimeEntry.visible as the fake models it: an administrator, view_time_entries in the entry's project, or
        view_own_time_entries for one's own entry (an assumption, 2026-12-07; not read live)."""
        project = entry["_project"]
        return self.users[self.me]["admin"] or self.may("view_time_entries", project) or \
            (entry["_user"] == self.me and self.may("view_own_time_entries", project))

    def tool_create_time_entry(self, data):
        wp = self.visible_wp(_id((data.get("_links") or {}).get("entity")))
        if wp is None:
            return "refused", self.NOT_FOUND
        project = _id(wp["_links"]["project"])
        if not (self.users[self.me]["admin"] or self.may("log_time", project) or self.may("log_own_time", project)):
            return "refused", "You are not authorized to access this resource."
        tid = self.new_id()
        self.time_entries[tid] = {"_type": "TimeEntry", "id": tid, "hours": data.get("hours"), "_wp": str(wp["id"]),
                                  "_project": project, "_user": self.me, "_links": {"self": _href("time_entries", tid)}}
        return "ok", self.time_entries[tid]
