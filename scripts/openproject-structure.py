#!/usr/bin/env python3
"""The DokuLab structure in OpenProject: plan (default) or apply (TASK-094; guide:
docs/guides/openproject-structure.md).

    openproject-structure.py [plan] [--json FILE]
    openproject-structure.py apply            # only through `make openproject-structure-apply` (approval variable)
    openproject-structure.py checklist        # the administration steps (no connection)
    openproject-structure.py checks           # the permission table, as the lead, worker and reader (non-administrators)
    openproject-structure.py text-check --prefix scratch- [--dump .local/FILE] [--openproject-version V]   # as the lead
    openproject-structure.py ready [--prefix scratch-] [--json .local/FILE]   # the lead's ready work (read-only)
    openproject-structure.py cycle|ack|assign|release|notifications ...       # the lead's cycle (openproject_cycle.py)
    openproject-structure.py dispatch [--apply|--timer|--status|--claims] [--prefix scratch-]   # openproject_dispatch.py
    openproject-structure.py wait [--after N] [--prefix scratch-]   # one poll of make openproject-wait (exit 0 event, 5 none)

Reads services/openproject/structure.yaml and milestones/. Through API v3 it creates what API v3 can create:
projects (the parent, then each subproject with its parent link), users (invited, synthetic address), memberships,
labels, versions (in the parent, shared with its descendants) and public saved queries. Statuses, types, roles,
workflows and custom fields have no write API: a person enters them in the administration interface from the
checklist (`checklist`, scripts/openproject_checklist.py), and the plan verifies them through the read-only endpoints
(statuses with category, default and totals flags, types, roles, priorities, the custom fields in each project's work
package schemas with their maximum length, the types enabled in each project). The plan refuses to go on when they
differ. Role permissions and workflows cannot be read through the API: the guide's permission and transition table
verifies them. Boards are only reported.

Never deletes and never changes an existing object. An object of ours exists when its key matches and its owner
matches (a project's name and parent, a version's defining project, a query's author and public flag); one that
matches the key but not the rest is **foreign**: reported, never adopted, and apply then refuses to write anything.
Idempotent: a second apply reports nothing to do.

Exit codes: 0 done (plan: no blocking problem; apply: everything written), 1 refused or failed (a blocking problem,
an API error), 2 configuration error; the lead's commands (ready and the cycle) 3 when OpenProject does not answer
(nothing written by the command), 4 when one stopped after a write (openproject_cycle.WRITTEN). The token is read by scripts/openproject_api.py from the environment and
never printed; output holds identifiers, names and counts only.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import openproject_api as op  # noqa: E402
import openproject_checklist  # noqa: E402
import openproject_checks  # noqa: E402
import openproject_config as oc  # noqa: E402
import openproject_text as opt  # noqa: E402
import openproject_cycle  # noqa: E402
import openproject_dispatch  # noqa: E402
import openproject_ready  # noqa: E402
import openproject_text_check  # noqa: E402

ROUNDS = 6
CHECKLIST_SECTION = {"types": "checklist section C", "roles": "checklist section E",
                     "priorities": "seeded by OpenProject: restore the standard priorities"}
# The query column that shows a work package's target versions. Read live on 18.0.1 (2026-12-07, the lead's probe):
# `queries/columns/targetVersions` answers 200, `queries/columns/version` 404; a query created with `version` is stored
# with `targetVersions` (an alias, translated on create), so the answer would lack the column sent and stop apply;
# the allowed columns, sortBy and groupBy for versions are `targetVersions` and `observedInVersions`. No saved query
# filters, sorts or groups by version: this column is the tool's only use of the name.
VERSION_COLUMN = "targetVersions"
COLUMNS = ("id", "subject", "type", "status", "priority", "assignee", "project", VERSION_COLUMN, "updatedAt")


class Plan:
    def __init__(self):
        self.lines: list[str] = []        # every object: "<kind> <name>: <state>"
        self.actions: list[dict] = []     # {kind, name, method, path, payload} ready to run now
        self.pending: list[str] = []      # creations that wait for an object created first
        self.blocking: list[str] = []     # seed differences and foreign objects: apply refuses
        self.manual: list[str] = []       # what the administrator does by hand (boards, types in a project)
        self.facts: dict = {}             # ids the migration reuses (custom field keys, projects, versions)

    def add(self, kind, name, state):
        self.lines.append(f"{kind:<10} {name}: {state}")

    def create(self, kind, name, method, path, payload, form: str | None = None):
        self.actions.append({"kind": kind, "name": name, "method": method, "path": path, "payload": payload, "form": form})
        self.add(kind, name, "create")

    def wait(self, kind, name, reason):
        self.pending.append(f"{kind} {name}")
        self.add(kind, name, f"create (after {reason})")

    def block(self, kind, name, reason):
        self.blocking.append(f"{kind} {name}: {reason}")
        self.add(kind, name, f"BLOCKING {reason}")

    def summary(self) -> str:
        if not self.actions and not self.pending and not self.blocking:
            return "nothing to do"
        return (f"{len(self.actions) + len(self.pending)} to create, {len(self.blocking)} blocking, "
                f"{len(self.manual)} manual")

    def as_json(self) -> dict:
        return {"format": "homelab-iac-openproject-structure-plan/1", "lines": self.lines,
                "actions": [{k: a[k] for k in ("kind", "name", "method", "path")} for a in self.actions],
                "pending": self.pending, "blocking": self.blocking, "manual": self.manual, "facts": self.facts,
                "summary": self.summary()}


def by_name(elements) -> dict[str, dict]:
    return {str(e.get("name", "")).lower(): e for e in elements}


def verify_seed(client: op.Client, config: dict, plan: Plan) -> dict:
    """Statuses, types, roles and priorities as the administration checklist has them entered; {kind: {name: id}}."""
    found = {"statuses": {}, "types": {}, "roles": {}, "priorities": {}}
    statuses = by_name(client.collection("statuses"))
    for spec in config["statuses"]:
        status = statuses.get(spec["name"].lower())
        if not status:
            plan.block("status", spec["name"], "missing (checklist section B)")
            continue
        wrong = []
        if status.get("category") != spec["category"]:
            wrong.append(f"category {status.get('category')} (wanted {spec['category']})")
        if bool(status.get("isDefault")) != bool(spec.get("default")):
            wrong.append(f"default {bool(status.get('isDefault'))} (checklist section B)")
        if bool(status.get("excludedFromTotals")) != bool(spec.get("excluded_from_totals")):
            wrong.append(f"excludedFromTotals {bool(status.get('excludedFromTotals'))}")
        if wrong:
            plan.block("status", spec["name"], "differs: " + ", ".join(wrong))
        else:
            plan.add("status", spec["name"], "ok")
        found["statuses"][spec["name"]] = status["id"]
    for kind, names in (("types", oc.type_names(config)), ("roles", [r["name"] for r in config["roles"].values()]),
                        ("priorities", sorted(set(config["priorities"].values())))):
        present = by_name(client.collection(kind))
        for name in names:
            element = present.get(name.lower())
            if not element:
                plan.block(kind[:-1] if kind != "priorities" else "priority", name,
                           "missing (" + CHECKLIST_SECTION[kind] + ")")
            else:
                plan.add(kind[:-1] if kind != "priorities" else "priority", name, "ok")
                found[kind][name] = element["id"]
    return found


def verify_project_seed(client, config, plan: Plan, project: dict, seeded: dict, fields: dict):
    """In one existing project: our types are enabled and each carries both custom fields (work package schema)."""
    pid, ident = project["id"], project["identifier"]
    enabled = by_name(client.collection(f"projects/{pid}/types"))
    for name in oc.type_names(config):
        if name.lower() not in enabled:
            plan.manual.append(f"project {ident}: enable type {name} (checklist step H1: Project settings → Work "
                               "packages → Types)")
            plan.add("type", f"{ident}/{name}", "not enabled (manual)")
            continue
        tid = seeded["types"].get(name)
        if tid is None:
            continue
        schema = client.get(f"work_packages/schemas/{pid}-{tid}") or {}
        names = {v.get("name"): k for k, v in schema.items() if k.startswith("customField") and isinstance(v, dict)}
        for key, spec in config["custom_fields"].items():
            if spec["name"] not in names:
                plan.block("field", f"{ident}/{name}/{spec['name']}", "missing in the work package schema (checklist section D, "
                           "the form configuration of each type, then step H1)")
                continue
            prop = schema[names[spec["name"]]]
            # The 18.0.1 schema documents minLength/maxLength for text properties, nothing for a regular expression:
            # the checklist has the regular expression checked by hand.
            if prop.get("type") not in (None, "String"):
                plan.block("field", f"{ident}/{name}/{spec['name']}", f"type {prop.get('type')} (wanted String: checklist section D)")
            if spec.get("max_length") and "maxLength" in prop and prop["maxLength"] != spec["max_length"]:
                plan.block("field", f"{ident}/{name}/{spec['name']}",
                           f"maxLength {prop['maxLength']} (wanted {spec['max_length']}: checklist section D)")
            fields.setdefault(key, names[spec["name"]])
            if fields[key] != names[spec["name"]]:
                plan.block("field", spec["name"], f"two fields of that name ({fields[key]}, {names[spec['name']]})")


def project_payload(spec: dict, parent_id) -> dict:
    payload = {"identifier": spec["identifier"], "name": opt.plain(spec["name"]), "public": False}
    if spec.get("description"):
        payload["description"] = {"raw": opt.gfm(spec["description"])}
    if parent_id:
        payload["_links"] = {"parent": {"href": f"{op.API}/projects/{parent_id}"}}
    return payload


def plan_projects(client, config, plan: Plan) -> dict[str, dict]:
    """key → existing project of ours. A project with our identifier but another name or parent, or our name with
    another identifier, is foreign."""
    projects = client.collection("projects")
    by_ident = {p.get("identifier"): p for p in projects}
    names = {}
    for project in projects:
        names.setdefault(str(project.get("name", "")).lower(), []).append(project)
    ours: dict[str, dict] = {}
    parent_spec = config["projects"]["parent"]
    for key in oc.project_keys(config):
        spec = oc.project_spec(key, config)
        ident = spec["identifier"]
        existing = by_ident.get(ident)
        parent_id = None if key == oc.PARENT else (ours.get(oc.PARENT) or {}).get("id")
        if existing:
            actual_parent = op.href_id(((existing.get("_links") or {}).get("parent")))
            wanted_parent = None if key == oc.PARENT else (str(parent_id) if parent_id else "<the parent, not ours>")
            if existing.get("name") != spec["name"] or (actual_parent or None) != wanted_parent:
                plan.block("project", ident, f"foreign: exists as {existing.get('name')!r} under parent {actual_parent}")
            else:
                ours[key] = existing
                plan.add("project", ident, "ok")
            continue
        clash = [p for p in names.get(spec["name"].lower(), []) if p.get("identifier") != ident]
        if clash:
            plan.block("project", ident, f"foreign: the name {spec['name']!r} is taken by {clash[0].get('identifier')}")
            continue
        if key != oc.PARENT and not parent_id:
            plan.wait("project", ident, f"project {parent_spec['identifier']}")
            continue
        plan.create("project", ident, "POST", "projects", project_payload(spec, parent_id))
    return ours


def operator_login(config: dict) -> str | None:
    """The login of the operator's account: the one administrator accepted as a role holder."""
    return (config.get("operator_account") or {}).get("login")


def plan_users(client, config, plan: Plan) -> dict[str, dict]:
    users = {}
    wanted = {spec["login"]: spec for spec in config["users"].values()}
    logins = sorted({login for logins in config["members"].values() for login in logins} | set(wanted))
    for login in logins:
        found = client.collection("users", [{"login": {"operator": "=", "values": [login]}}])
        found = [u for u in found if u.get("login") == login]
        # every login the file names, a member or not: none of them but the operator's may be an administrator, and an
        # answer that does not show the flag is not taken for "no"
        if found and ("admin" not in found[0] or (found[0]["admin"] and login != operator_login(config))):
            users[login] = found[0]
            plan.block("user", login, "is an administrator: a role holder never is (an administrator bypasses the "
                       "role's permissions and workflow); use a non-administrator account" if found[0].get("admin") else
                       "the answer does not show `admin` (an administrator's token shows it): whether it is an administrator is not known")
        elif found:
            users[login] = found[0]
            plan.add("user", login, "ok")
        elif login in wanted:
            spec = wanted[login]
            plan.create("user", login, "POST", "users", {
                "login": login, "email": spec["email"], "firstName": opt.plain(spec["first_name"]), "lastName": opt.plain(spec["last_name"]),
                "admin": False, "language": "en", "status": "invited"})
        else:
            plan.manual.append(f"user {login}: does not exist and is not created by this tool (an administrator's account)")
            plan.add("user", login, "missing (manual)")
    return users


# -- the operator's account ------------------------------------------------------------------------------------------
def plan_operator(client, config, plan: Plan) -> dict:
    """The configuration with the operator's login among the members of its role once the account exists (it comes from
    the operator's LDAP sign-in); unchanged, with a manual line, before that. Never creates or changes an account."""
    account = config.get("operator_account")
    if not account:
        return config
    login, role = account["login"], account["role"]
    found = client.collection("users", [{"login": {"operator": "=", "values": [login]}}])
    if not any(u.get("login") == login for u in found):
        plan.manual.append(f"user {login}: the operator signs in through LDAP first; this tool creates no account")
        plan.add("operator", login, "missing (manual): signs in through LDAP first")
        return config
    return {**config, "members": {**config["members"], role: [*config["members"].get(role, []), login]}}


def check_principals(client, ident: str, memberships: list[dict], plan: Plan, seen: dict, operator: str | None):
    """Every member of a project, configured or not: an administrator other than the operator's account, or a group
    (whose users this does not read), is blocking. A membership's principal is a link to /api/v3/users/{id},
    /groups/{id} or /placeholder_users/{id} (18.0.1 membership_read_model.yml); `admin` is shown to an administrator
    caller."""
    for membership in memberships:
        href = str(((membership.get("_links") or {}).get("principal") or {}).get("href") or "")
        kind, pid = (href.rstrip("/").split("/")[-2:] + ["", ""])[:2] if href.count("/") >= 2 else ("", "")
        if kind == "users":
            if pid not in seen:
                seen[pid] = client.get(f"users/{pid}") or {}
            user = seen[pid]
            if "admin" not in user:
                plan.block("member", f"{ident}/{user.get('login') or pid}", "the answer does not show `admin` (an administrator's token shows it): whether it is an administrator is not known")
            elif user["admin"] and (operator is None or user.get("login") != operator):
                plan.block("member", f"{ident}/{user.get('login') or pid}", "is an administrator: no administrator but "
                           "the operator's account holds a role in a DokuLab project (it bypasses the role's permissions "
                           "and workflow); remove the membership in Project settings → Members")
        elif kind == "groups":
            plan.block("member", f"{ident}/group {pid}", "a group is a member: its users are not checked for "
                       "administrators; DokuLab's projects have user members only (remove it, or add its users)")


def plan_memberships(client, config, plan: Plan, projects: dict, users: dict, roles: dict):
    principals: dict = {}
    for key in oc.project_keys(config):
        ident = oc.project_spec(key, config)["identifier"]
        project = projects.get(key)
        if not project:
            for role_key, logins in config["members"].items():
                for login in logins:
                    plan.wait("member", f"{ident}/{login}", f"project {ident}")
            continue
        existing = client.collection("memberships", [{"project": {"operator": "=", "values": [str(project["id"])]}}])
        check_principals(client, ident, existing, plan, principals, operator_login(config))
        by_principal: dict = {}
        for m in existing:
            by_principal.setdefault(op.href_id(m["_links"].get("principal")), []).append(m)
        logins_by_id = {str(u["id"]): login for login, u in users.items()}
        for pid, held_by in by_principal.items():
            if len(held_by) > 1:   # which one would count is not known: neither is taken for the member's roles
                plan.block("member", f"{ident}/{logins_by_id.get(str(pid)) or f'principal {pid}'}",
                           f"holds {len(held_by)} memberships in this project ("
                           + ", ".join(f"#{m.get('id')}" for m in held_by) + "): one is expected; read them in "
                           "Project settings → Members before changing anything")
        for role_key, logins in config["members"].items():
            role_name = config["roles"][role_key]["name"]
            role_id = roles.get(role_name)
            for login in logins:
                user = users.get(login)
                name = f"{ident}/{login}"
                if not user or role_id is None:
                    plan.wait("member", name, f"user {login}" if not user else f"role {role_name}")
                    continue
                held_by = by_principal.get(str(user["id"])) or []
                if len(held_by) > 1:
                    continue      # blocked above
                membership = held_by[0] if held_by else None
                if membership:
                    held = {op.href_id(r) for r in membership["_links"].get("roles") or []}
                    if held == {str(role_id)}:
                        plan.add("member", name, f"ok ({role_name})")
                    else:   # an extra role (Project admin added by hand) widens it as much as a wrong one
                        plan.block("member", name, f"differs: its roles are not exactly {role_name} ({len(held)} role(s); "
                                   "changed by hand?): Project settings → Members")
                    continue
                plan.create("member", name, "POST", "memberships", {"_links": {
                    "project": {"href": f"{op.API}/projects/{project['id']}"},
                    "principal": {"href": f"{op.API}/users/{user['id']}"},
                    "roles": [{"href": f"{op.API}/roles/{role_id}"}]}, "_meta": {"sendNotification": False}})


def plan_labels(client, config, plan: Plan) -> dict[str, int]:
    present = by_name(client.collection("labels"))
    found = {}
    wanted = list(config["labels"]["workstreams"].values()) + [config["labels"]["approval"]]
    for name in wanted:
        label = present.get(name.lower())
        if label:
            found[name] = label["id"]
            plan.add("label", name, "ok")
        else:
            plan.create("label", name, "POST", "labels", {"name": opt.plain(name)})
    return found


def plan_versions(client, config, plan: Plan, projects: dict, root: Path) -> dict[str, int]:
    found = {}
    parent = projects.get(oc.PARENT)
    milestones = oc.milestone_records(root)
    if not parent:
        for milestone in milestones:
            plan.wait("version", oc.version_name(milestone), f"project {config['projects']['parent']['identifier']}")
        return found
    visible = client.collection(f"projects/{parent['id']}/versions")
    by_version = {}
    for version in visible:
        by_version.setdefault(str(version.get("name", "")).lower(), []).append(version)
    for milestone in milestones:
        name = oc.version_name(milestone)
        candidates = by_version.get(name.lower(), [])
        mine = [v for v in candidates if op.href_id(v["_links"].get("definingProject")) == str(parent["id"])]
        if mine:
            version = mine[0]
            if version.get("sharing") != config["versions"]["sharing"]:
                plan.block("version", name, f"differs: sharing {version.get('sharing')}")
            else:
                plan.add("version", name, "ok")
            found[milestone["id"]] = version["id"]
        elif candidates:
            plan.block("version", name, "foreign: a version of that name is shared from another project")
        else:
            plan.create("version", name, "POST", "versions", {
                "name": opt.plain(name), "sharing": config["versions"]["sharing"], "status": "open",
                "description": {"raw": opt.gfm(str(milestone.get("summary") or "")[:1000])},
                "_links": {"definingProject": {"href": f"{op.API}/projects/{parent['id']}"}}})
    return found


def query_payload(query: dict, project_id, seeded: dict, labels: dict, fields: dict) -> dict | str:
    """The API v3 body of a saved query, or the reason it cannot be built yet."""
    filters = []
    for flt in query["filters"]:
        # The operator's id percent-encoded, as the API's own links carry it (`%3Et-`): 18.0.1 answers 422
        # ResourceTypeMismatch to `/queries/operators/>t-` (live, 2026-12-07) and takes `=`, `!*`, `*` in either form.
        operator = urllib.parse.quote(flt["operator"], safe="")
        item = {"_links": {"filter": {"href": f"{op.API}/queries/filters/{flt['filter']}"},
                           "operator": {"href": f"{op.API}/queries/operators/{operator}"}}}
        values = []
        for ref, kind, ids in (("statuses", "statuses", seeded["statuses"]), ("priorities", "priorities", seeded["priorities"]),
                               ("labels", "labels", labels)):
            for name in flt.get(ref) or []:
                if name not in ids:
                    return f"{ref[:-1] if ref != 'statuses' else 'status'} {name}"
                values.append({"href": f"{op.API}/{kind}/{ids[name]}"})
        if values:
            item["_links"]["values"] = values
        elif "values" in flt:
            item["values"] = [str(v) for v in flt["values"]]
        else:
            item["_links"]["values"] = []
        filters.append(item)
    columns = [{"href": f"{op.API}/queries/columns/{c}"} for c in COLUMNS]
    if fields.get("task_id"):
        columns.insert(1, {"href": f"{op.API}/queries/columns/{fields['task_id']}"})
    links = {"project": {"href": f"{op.API}/projects/{project_id}" if project_id else None},
             "columns": columns,
             "sortBy": [{"href": f"{op.API}/queries/sort_bys/{a}-{d}"} for a, d in query.get("sort") or []]}
    payload = {"name": opt.plain(query["name"]), "public": True, "filters": filters, "_links": links}
    if query.get("group_by"):
        # a grouped query cannot also show the hierarchy, which is the default of a new query (18.0.1: 422 on
        # showHierarchies when both are set)
        links["groupBy"] = {"href": f"{op.API}/queries/group_bys/{query['group_by']}"}
        payload["showHierarchies"] = False
    return payload


def plan_queries(client, config, plan: Plan, projects: dict, me: dict, seeded: dict, labels: dict, fields: dict):
    names = sorted({f["filter"] for q in config["queries"] for f in q["filters"]})
    unknown = []
    for name in names:
        try:
            client.get(f"queries/filters/{name}")
        except op.OpenProjectError as error:
            if error.status != 404:
                raise
            unknown.append(name)
    for name in unknown:
        plan.block("filter", name, "the instance does not know this filter (GET /api/v3/queries/filters/<name>: 404)")
    existing_global = client.collection("queries", [{"project": {"operator": "!*", "values": []}}])
    per_project: dict = {}
    for query in config["queries"]:
        if query["scope"] == "global":
            targets = [(None, None)]
        else:
            targets = [(key, projects.get(key)) for key in oc.project_keys(config)]
        for key, project in targets:
            ident = oc.project_spec(key, config)["identifier"] if key else "global"
            name = f"{ident}/{query['name']}"
            if key and not project:
                plan.wait("query", name, f"project {ident}")
                continue
            if key:
                if project["id"] not in per_project:
                    per_project[project["id"]] = client.collection(
                        "queries", [{"project": {"operator": "=", "values": [str(project["id"])]}}])
                existing = per_project[project["id"]]
            else:
                existing = existing_global
            same = [q for q in existing if str(q.get("name", "")).lower() == query["name"].lower()]
            if same:
                q = same[0]
                author = op.href_id((q.get("_links") or {}).get("user"))
                if author != str(me["id"]) or not q.get("public"):
                    plan.block("query", name, f"foreign: a query of that name exists (author {author}, public {q.get('public')})")
                else:
                    plan.add("query", name, "ok")
                continue
            if unknown:
                plan.wait("query", name, "the filters the instance knows")
                continue
            if not fields.get("task_id"):  # the identifier column: read from a project's work package schema
                plan.wait("query", name, f"custom field {config['custom_fields']['task_id']['name']}")
                continue
            payload = query_payload(query, project["id"] if project else None, seeded, labels, fields)
            if isinstance(payload, str):
                plan.wait("query", name, payload)
                continue
            plan.create("query", name, "POST", "queries", payload, form="queries")


def plan_boards(client, config, plan: Plan, projects: dict):
    try:
        grids = client.collection("grids")
    except op.OpenProjectError as error:
        plan.add("board", "*", f"cannot be read ({error.status})")
        return
    scopes = {}
    for grid in grids:
        scope = str(((grid.get("_links") or {}).get("scope") or {}).get("href") or "")
        scopes.setdefault(scope, []).append(grid)
    for key in oc.project_keys(config):
        ident = oc.project_spec(key, config)["identifier"]
        project = projects.get(key)
        boards = []
        if project:
            for candidate in (f"/projects/{ident}/boards", f"/projects/{project['id']}/boards"):
                boards += scopes.get(candidate, [])
        named = [b for b in boards if b.get("name") == config["boards"]["name"]]
        if named:
            plan.add("board", f"{ident}/{config['boards']['name']}", "present")
        else:
            plan.add("board", f"{ident}/{config['boards']['name']}", "missing (make openproject-admin-apply, guide \"Boards\")")
            plan.manual.append(f"board {ident}: {config['boards']['name']!r} is created by make openproject-admin-apply "
                               "(guide \"Boards\")")


def make_plan(client: op.Client, config: dict, root: Path) -> Plan:
    plan = Plan()
    problems = oc.record_problems(config, oc.task_records(root))
    for problem in problems:
        plan.block("record", "", problem)
    me = client.get("users/me") or {}
    seeded = verify_seed(client, config, plan)
    projects = plan_projects(client, config, plan)
    fields: dict = {}
    for key, project in projects.items():
        verify_project_seed(client, config, plan, project, seeded, fields)
    with_operator = plan_operator(client, config, plan)
    users = plan_users(client, with_operator, plan)
    plan_memberships(client, with_operator, plan, projects, users, seeded["roles"])
    labels = plan_labels(client, config, plan)
    versions = plan_versions(client, config, plan, projects, root)
    plan_queries(client, config, plan, projects, me, seeded, labels, fields)
    plan_boards(client, config, plan, projects)
    plan.facts = {"projects": {k: p["id"] for k, p in projects.items()}, "custom_fields": fields,
                  "labels": labels, "versions": versions, **{k: v for k, v in seeded.items()}}
    return plan


def run_action(client: op.Client, action: dict):
    if action.get("form"):
        _, errors = client.form(action["form"], action["payload"])
        if errors:
            raise op.OpenProjectError("POST", f"/api/v3/{action['form']}/form", 422,
                                      detail="validation: " + ", ".join(f"{k} {v.rsplit(':', 1)[-1]}" for k, v in sorted(errors.items())))
    answer = client.request(action["method"], action["path"], action["payload"])
    # 18.0.1 drops a link it does not know without an error (a work package's `version`, 2026-12-07): a query's
    # columns, sort and grouping are read back from the answer, never taken for written
    if action["kind"] == "query":
        dropped = op.dropped_links(action["payload"], answer)
        if dropped:
            raise op.OpenProjectError(action["method"], f"/api/v3/{action['path']}", None,
                                      detail=f"query {action['name']}: sent, not in OpenProject's answer (the server "
                                             f"ignored them): {', '.join(dropped)}")


def apply(client: op.Client, config: dict, root: Path, out) -> int:
    done = 0
    uncertain: str | None = None  # the action whose POST failed uncertainly in the last round
    for _ in range(ROUNDS):
        plan = make_plan(client, config, root)
        if plan.blocking:
            for line in plan.lines:
                print(line, file=out)
            print(f"refused: {len(plan.blocking)} blocking problem(s); nothing more is written", file=out)
            for line in plan.blocking:
                print(f"  {line}", file=out)
            return 1
        if not plan.actions:
            for line in plan.manual:
                print(f"manual     {line}", file=out)
            print(f"applied: {done} created; " + ("nothing to do" if done == 0 else "now nothing to do"), file=out)
            return 0
        for action in plan.actions:
            try:
                run_action(client, action)
            except op.Uncertain as error:
                # OpenProject may have created it: plan again, which finds it (ours) or creates it once more
                name = f"{action['kind']} {action['name']}"
                if uncertain == name:
                    print(f"error: {error} (twice for {name}; nothing more is written)", file=out)
                    return 1
                uncertain = name
                print(f"uncertain  {name}: {error}; planning again", file=out)
                break
            done += 1
            print(f"created    {action['kind']} {action['name']}", file=out)
    print(f"refused: still creating after {ROUNDS} rounds", file=out)
    return 1


def main(argv=None, *, client: op.Client | None = None, root: Path = oc.ROOT, out=sys.stdout,
         role_clients: dict | None = None, role_endpoints: dict | None = None,
         sessions=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", nargs="?", choices=("plan", "apply", "checklist", "checks", "text-check", "ready", "cycle",
                                                          "ack", "assign", "release", "notifications", "dispatch", "wait"),
                        default="plan")
    parser.add_argument("--json", type=Path, help="also write the plan as JSON (plan), the selection under .local/ (ready)")
    parser.add_argument("--config", type=Path, help="another structure file (tests)")
    parser.add_argument("--prefix", help="a scratch hierarchy: identifiers and names prefixed (guide \"Scratch run\")")
    parser.add_argument("--dump", type=Path, help="text-check only: also write each entry's source, text sent, HTML and "
                                                  "verdict to this new file under .local/ (the evidence; a new version's fixture)")
    parser.add_argument("--openproject-version", help="text-check only: the OpenProject version the dump names (the pinned "
                                                      "image tag; API v3 shows coreVersion to administrators only)")
    parser.add_argument("--ids", help="ack: the notification ids to mark read, separated by spaces")
    parser.add_argument("--wp", type=int, help="assign, release: the work package id")
    parser.add_argument("--session", help="assign, release: the worker session's slug; none: the project agents")
    parser.add_argument("--repo", help="assign: the repository, when the work package's project is not one repository's")
    parser.add_argument("--branch", help="assign: the branch (default task/<task identifier>)")
    parser.add_argument("--status", nargs="?", const="", help="release: the status the work package takes (a structure.yaml "
                                                              "status); dispatch: without a value, the state file and "
                                                              "the sessions (no OpenProject read)")
    parser.add_argument("--apply", action="store_true", help="notifications: write the lead's settings (else plan); "
                                                             "dispatch: start agents and wake the orchestrator (else plan)")
    parser.add_argument("--timer", action="store_true", help="dispatch: act only when agents.yaml says apply: true")
    parser.add_argument("--claims", action="store_true", help="dispatch: print the launcher's --claimed value (the "
                                                              "workers whose repository has work in Implementation, #688); "
                                                              "starts nothing")
    parser.add_argument("--agents", type=Path, help="dispatch, wait: another agents.yaml (tests)")
    parser.add_argument("--after", type=int, default=0, help="wait: ignore notifications up to this id")
    parser.add_argument("--stalled-seen", help="wait: deferred stalled states already handled, <id>:<lockVersion>,...")
    args = parser.parse_args(argv)
    try:
        config = oc.with_prefix(oc.load(args.config), args.prefix)
    except oc.ConfigError as error:
        print(f"configuration error: {error}", file=out)
        return 2
    if args.command == "checklist":
        print(openproject_checklist.checklist(config), end="", file=out)
        return 0
    if args.command == "checks":
        try:
            clients = role_clients or {role: oc.client(env) for role, env in openproject_checks.TOKEN_ENV.items()}
            return openproject_checks.run(clients, out, endpoints=role_endpoints)
        except (op.OpenProjectError, op.NoToken) as error:
            print(f"error: {error}", file=out)
            return 1
    if args.command == "wait":
        dp = openproject_dispatch
        try:
            agents = dp.load_agents(args.agents, config)
            seen = dp.parse_seen(args.stalled_seen)
        except dp.ConfigError as error:
            print(f"configuration error: {error}", file=out)
            return 2
        try:
            lead = (role_clients or {}).get("lead") or oc.client(openproject_ready.TOKEN_ENV)
            return dp.wait(lead, config, agents, out, after=max(args.after, 0), prefix=args.prefix, seen=seen)
        except op.Unreachable:
            # retried by the loop (make openproject-wait), not an exit of the wait
            print("wait: OpenProject did not answer; polling again", file=out)
            return openproject_cycle.UNREACHABLE
        except (op.OpenProjectError, op.NoToken, openproject_ready.Refused) as error:
            print(f"error: {openproject_ready.shown(error)}", file=out)
            return 1
    if args.command == "dispatch":
        dp = openproject_dispatch
        try:
            agents = dp.load_agents(args.agents, config)
        except dp.ConfigError as error:
            print(f"configuration error: {error}", file=out)
            return 2
        try:
            if args.status is not None:
                return dp.status(agents, out, prefix=args.prefix, sessions=sessions)
            lead = (role_clients or {}).get("lead") or oc.client(openproject_ready.TOKEN_ENV)
            if args.claims:
                return dp.claims(lead, config, agents, out)
            return dp.dispatch(lead, config, agents, out, apply=args.apply or (args.timer and agents["apply"]),
                               prefix=args.prefix, sessions=sessions)
        except op.Unreachable as error:
            print(f"unreachable: {openproject_ready.shown(error)}; nothing started", file=out)
            return openproject_cycle.UNREACHABLE
        except (op.OpenProjectError, op.NoToken, openproject_ready.Refused, RuntimeError) as error:
            print(f"error: {openproject_ready.shown(error)}", file=out)
            return 1
    if args.command in ("ready", "cycle", "ack", "assign", "release", "notifications"):
        cy = openproject_cycle
        try:
            lead = (role_clients or {}).get("lead") or oc.client(openproject_ready.TOKEN_ENV)
            if args.command == "ready":
                return openproject_ready.run(lead, config, out, json_path=args.json)
            if args.command == "cycle":
                return cy.cycle(lead, config, out, prefix=args.prefix)
            if args.command == "ack":
                return cy.ack(lead, config, args.ids, out, prefix=args.prefix)
            if args.command == "notifications":
                return cy.notifications(lead, config, out, apply=args.apply)
            if args.wp is None:
                raise cy.Refused("WP is required")
            if args.command == "assign":
                return cy.assign(lead, config, args.wp, args.session, out, repo=args.repo, branch=args.branch,
                                 prefix=args.prefix)
            if not args.status:
                raise cy.Refused("STATUS is required (the status the work package takes, e.g. Ready)")
            return cy.release(lead, config, args.wp, args.session, args.status, out, prefix=args.prefix)
        except cy.Written as error:
            # stopped after a write: what is written and the next command, one line
            print(f"written: {openproject_ready.shown(error)}", file=out)
            return cy.WRITTEN
        except op.Unreachable as error:
            # one line and a distinct code: the sessions keep their assignments (guide "When OpenProject does not answer")
            print(f"unreachable: {openproject_ready.shown(error)}; nothing more done, run it again when OpenProject "
                  "answers", file=out)
            return openproject_cycle.UNREACHABLE
        except (op.OpenProjectError, op.NoToken, openproject_ready.Refused) as error:
            print(f"error: {openproject_ready.shown(error)}", file=out)   # an error identifier or login is the instance's
            return 1
    if args.command == "text-check":
        try:
            lead = (role_clients or {}).get("lead") or oc.client(openproject_text_check.TOKEN_ENV)
            return openproject_text_check.run(lead, config, args.prefix, out, dump=args.dump,
                                              version=args.openproject_version)
        except (op.OpenProjectError, op.NoToken, openproject_text_check.Refused) as error:
            print(f"error: {error}", file=out)
            return 1
    try:
        client = client or oc.client(oc.TOKEN_ENVS["admin"])
        op.identity(client, admin=True, want="the administrator token (OPENPROJECT_ADMIN_TOKEN)")
        if args.command == "apply":
            return apply(client, config, root, out)
        plan = make_plan(client, config, root)
    except (op.OpenProjectError, op.NoToken, oc.MappingError) as error:
        print(f"error: {error}", file=out)
        return 1
    for line in plan.lines:
        print(line, file=out)
    for line in plan.manual:
        print(f"manual     {line}", file=out)
    print(f"plan: {plan.summary()}", file=out)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(plan.as_json(), indent=2) + "\n", encoding="utf-8")
    return 1 if plan.blocking else 0


if __name__ == "__main__":
    sys.exit(main())
