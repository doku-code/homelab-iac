"""The OpenProject structure configuration, services/openproject/structure.yaml (TASK-094; guide:
docs/guides/openproject-structure.md), and the rules that place a task record in it.

- load(path) validates and returns the configuration; every problem is one ConfigError line (fails closed).
- task_records(root) and milestone_records(root): the front matter of tasks/*.md and milestones/*.md.
- project_of(task, config): the project key of a record ('parent' or a repository key), from program.repo through
  the explicit spelling table; an unknown spelling is a MappingError, never a guess.
- status_of(task, statuses, config): the status a record's evidence supports (the rules are commented in the
  YAML), never a blanket Backlog; a status that contradicts its stage is a MappingError.
- record_problems(config, tasks) and registry_problems(config, root): what tests/openproject-structure.py and the
  plan check before anything is written.
Used by scripts/openproject-structure.py (and by TASK-095's migration tool, retired with Plane: TASK-126).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import yaml

import openproject_api as op

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "services/openproject/structure.yaml"
FORMAT = "homelab-iac-openproject-structure/1"
REGISTRY = ROOT / "docs/architecture/dokulab-program.md"
PARENT = "parent"
ROLE_KEYS = ("lead", "worker", "reader", "migration", "operator")
CATEGORIES = ("to_do", "in_progress", "closed")
TASK_STATUSES = ("planned", "in-progress", "blocked", "completed", "cancelled")
STAGES = ("planned", "implementation", "review", "ci", "publication", "consumer-integration",
          "operational-verification", "done")
IDENTIFIER = re.compile(r"^[a-z][a-z0-9_-]{0,99}$")  # OpenProject project identifier: lower case, digits, - and _
LOGIN = re.compile(r"^[a-z][a-z0-9._-]{1,63}$")
INVALID_EMAIL = re.compile(r"^[a-z0-9._-]+@[a-z0-9.-]+\.invalid$")
PERMISSION = re.compile(r"^[a-z][a-z_]{2,63}$")
# OpenProject 18.0.1's project permissions with their interface labels (generated from the sources by
# tests/fixtures/openproject/reduce-permissions.py): a role may name only these.
PERMISSIONS_PATH = ROOT / "services/openproject/permissions-18.0.1.yaml"
# The project roles OpenProject seeds (app/seeders/common.yml at v18.0.1: project_roles, work_package_roles,
# project_query_roles). DokuLab's roles are separate, and no DokuLab project member gets one of these.
BUILTIN_ROLES = ("Non member", "Anonymous", "Member", "Reader", "Project admin", "Work package editor",
                 "Work package commenter", "Work package viewer", "Project query viewer", "Project query editor")
TASK_ID = re.compile(r"^TASK-[0-9]{3,}$")
MILESTONE_ID = re.compile(r"^M[0-9]{3,}$")
QUERY_KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
FILTER_NAME = re.compile(r"^[a-z][A-Za-z0-9]{1,47}$")
OPERATORS = ("=", "!", "*", "!*", "o", "c", "~", "!~", ">t-", "<t-", "t-", "w", "t")
SORT_KEYS = ("id", "priority", "updatedAt", "createdAt", "status", "subject", "type", "project", "assignee")
FORGEJO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}/([a-z0-9][a-z0-9._-]{0,62})$")
_FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.S)


# The environment variables that hold an OpenProject token, by account: the tools may use these and no other
# (openproject_api.Client checks only a name's form; which accounts exist is this program's policy).
TOKEN_ENVS = {"admin": "OPENPROJECT_ADMIN_TOKEN", "lead": "OPENPROJECT_LEAD_TOKEN",
              "worker": "OPENPROJECT_WORKER_TOKEN", "reader": "OPENPROJECT_READER_TOKEN"}


def client(token_env: str, **kwargs) -> op.Client:
    """An API client with one of TOKEN_ENVS' tokens; any other variable is refused before the environment is read."""
    if token_env not in TOKEN_ENVS.values():
        raise op.OpenProjectError("CONFIG", "token", None, detail=f"unknown token variable {token_env!r}")
    return op.Client(token_env=token_env, **kwargs)


class ConfigError(ValueError):
    pass


class MappingError(ValueError):
    """A record value has no mapping in the configuration; nothing is written."""


def _list_of_str(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) and v for v in value)


def problems(data) -> list[str]:  # noqa: C901 (one flat list of checks reads best)
    if not isinstance(data, dict):
        return ["the configuration must be a mapping"]
    out = []
    if data.get("format") != FORMAT:
        out.append(f"format must be {FORMAT}")
    keys = ("format", "openproject", "projects", "repository_spellings", "records_without_program", "statuses",
            "status_mapping", "priorities", "types", "type_overrides", "roles", "worker_forbidden_permissions",
            "workflows", "custom_fields", "labels", "versions", "users", "members", "queries", "boards", "content",
            "lead_notifications", "operator_user_ids")
    out += [f"unknown key {k!r}" for k in data if k not in keys + OPTIONAL_KEYS]
    out += [f"{k} is required" for k in keys if k not in data]
    if out:
        return out
    projects = data["projects"]
    parent = projects.get("parent") if isinstance(projects, dict) else None
    repos = projects.get("repositories") if isinstance(projects, dict) else None
    domains = projects.get("domains") if isinstance(projects, dict) else None
    if not isinstance(parent, dict) or not isinstance(repos, dict) or not repos or not isinstance(domains, dict):
        return out + ["projects needs parent, repositories (non-empty) and domains (a mapping, may be empty)"]
    identifiers, names = [], []
    for key, spec in [(PARENT, parent), *repos.items(), *domains.items()]:
        if not isinstance(spec, dict) or not isinstance(spec.get("identifier"), str) or not isinstance(spec.get("name"), str):
            out.append(f"project {key}: identifier and name are required")
            continue
        if not IDENTIFIER.match(spec["identifier"]):
            out.append(f"project {key}: identifier {spec['identifier']!r} is not an OpenProject identifier")
        identifiers.append(spec["identifier"])
        names.append(spec["name"].lower())
        if key in repos:
            found = FORGEJO.match(str(spec.get("forgejo") or ""))
            if not found or found.group(1) != key:
                out.append(f"project {key}: forgejo must be <owner>/{key}")
    if len(set(identifiers)) != len(identifiers):
        out.append("project identifiers must be unique")
    if len(set(names)) != len(names):
        out.append("project names must be unique")
    for key in domains:
        if key in repos or key == PARENT:
            out.append(f"domain {key}: the key is taken")
    targets = set(repos) | set(domains) | {PARENT}
    spellings = data["repository_spellings"]
    if not isinstance(spellings, dict) or not spellings:
        out.append("repository_spellings must be a non-empty mapping")
    else:
        out += [f"repository_spellings: {s!r} maps to unknown project {t!r}" for s, t in spellings.items() if t not in targets]
    out += cycle_problems(data)
    if data["records_without_program"] not in targets:
        out.append("records_without_program must name a project key")
    statuses = data["statuses"]
    status_names = []
    if not isinstance(statuses, list) or not statuses:
        out.append("statuses must be a non-empty list")
    else:
        for status in statuses:
            if not isinstance(status, dict) or not isinstance(status.get("name"), str) \
                    or status.get("category") not in CATEGORIES or set(status) - {"name", "category", "default", "excluded_from_totals"}:
                out.append(f"status {status!r}: name and category ({', '.join(CATEGORIES)}), optional default and excluded_from_totals")
                continue
            status_names.append(status["name"])
        if [s for s in statuses if isinstance(s, dict) and s.get("default")].__len__() != 1:
            out.append("exactly one status is the default")
        if len({n.lower() for n in status_names}) != len(status_names):
            out.append("status names must be unique (OpenProject compares them case-insensitively)")
    mapping = data["status_mapping"]
    if not isinstance(mapping, dict):
        out.append("status_mapping must be a mapping")
    else:
        used = [*(mapping.get("by_status") or {}).values(), *(mapping.get("by_stage") or {}).values(),
                mapping.get("superseded"), mapping.get("approval"), mapping.get("ready"), mapping.get("not_ready")]
        out += [f"status_mapping: {u!r} is not a status" for u in used if u not in status_names]
        if set(mapping.get("by_stage") or {}) != set(STAGES) - {"planned", "done"}:
            out.append(f"status_mapping.by_stage must map every stage past planned: {sorted(set(STAGES) - {'planned', 'done'})}")
        sbs = mapping.get("stages_by_status") or {}
        if set(sbs) != set(TASK_STATUSES) or not all(_list_of_str(v) and set(v) <= set(STAGES) for v in sbs.values()):
            out.append("status_mapping.stages_by_status must give every task status its stages")
        legacy = mapping.get("records_without_program_stage") or {}
        if set(legacy) != set(TASK_STATUSES) or any(legacy[s] not in sbs.get(s, []) for s in legacy):
            out.append("status_mapping.records_without_program_stage must give every task status a stage it admits")
        if not _list_of_str(mapping.get("approval_prefixes")):
            out.append("status_mapping.approval_prefixes must be a list of text")
    priorities = data["priorities"]
    if not isinstance(priorities, dict) or set(priorities) != {"critical", "high", "medium", "low"}:
        out.append("priorities must map critical, high, medium and low")
    types = data["types"]
    type_names = []
    if not isinstance(types, dict) or not _list_of_str(types.get("reuse")) or not _list_of_str(types.get("add")):
        out.append("types needs reuse and add (lists of names) and default")
    else:
        type_names = types["reuse"] + types["add"]
        if types.get("default") not in type_names:
            out.append("types.default must be one of the types")
        if len({t.lower() for t in type_names}) != len(type_names):
            out.append("type names must be unique")
    overrides = data["type_overrides"]
    if not isinstance(overrides, dict) or not all(TASK_ID.match(str(k)) and v in type_names for k, v in overrides.items()):
        out.append("type_overrides maps TASK-NNN to a type")
    roles = data["roles"]
    if not isinstance(roles, dict) or set(roles) != set(ROLE_KEYS):
        out.append("roles must be " + ", ".join(ROLE_KEYS))
    else:
        for key, role in roles.items():
            if not isinstance(role, dict) or not isinstance(role.get("name"), str):
                out.append(f"role {key}: name and permissions are required")
                continue
            perms = role.get("permissions")
            if not (_list_of_str(perms) and all(PERMISSION.match(p) for p in perms)) or len(set(perms)) != len(perms):
                out.append(f"role {key}: permissions is an explicit list of permission names, each once")
                continue
            catalogue = permission_catalogue()
            out += [f"role {key}: {p} is not a project permission of OpenProject 18.0.1 ({PERMISSIONS_PATH.name})"
                    for p in perms if p not in catalogue]
            # Roles::BaseContract#check_permission_prerequisites: a dependency is validated on save, never added;
            # public permissions are added to every project role on save, hidden ones are exempt
            exempt = public_permissions() | {n for n, e in catalogue.items() if e.get("hidden")}
            out += [f"role {key}: {p} needs {d} (OpenProject refuses to save the role without it)"
                    for p in perms if p in catalogue for d in catalogue[p].get("dependencies", [])
                    if d not in perms and d not in exempt]
            if role["name"].lower() in {b.lower() for b in BUILTIN_ROLES}:
                out.append(f"role {key}: {role['name']!r} is the name of a role OpenProject seeds")
    forbidden = data["worker_forbidden_permissions"]
    if not _list_of_str(forbidden):
        out.append("worker_forbidden_permissions must be a list")
    elif isinstance(roles, dict) and isinstance(roles.get("worker"), dict) and isinstance(roles["worker"].get("permissions"), list):
        out += [f"role worker holds the forbidden permission {p}" for p in roles["worker"]["permissions"] if p in forbidden]
    workflows = data["workflows"]
    if not isinstance(workflows, dict) or set(workflows) != set(ROLE_KEYS) or workflows.get("lead") != "all" \
            or workflows.get("migration") != "all" or workflows.get("operator") != "all":
        out.append("workflows: lead, migration and operator are `all`, worker and reader are lists of transitions")
    else:
        for key in ("worker", "reader"):
            for step in workflows[key] or []:
                if not isinstance(step, dict) or step.get("from") not in status_names or step.get("to") not in status_names \
                        or set(step) - {"from", "to", "assignee", "author"}:
                    out.append(f"workflows.{key}: {step!r} needs from and to (statuses), optional assignee/author")
        closing = {s["name"] for s in statuses if isinstance(s, dict) and s.get("category") == "closed"} \
            if isinstance(statuses, list) else set()
        out += [f"workflows.worker: {s.get('to')} closes work; a worker may not set it" for s in workflows["worker"] or []
                if isinstance(s, dict) and s.get("to") in closing]
        out += [f"workflows.worker: {s.get('from')} → {s.get('to')} must require assignee: true (its own work)"
                for s in workflows["worker"] or [] if isinstance(s, dict) and s.get("assignee") is not True]
    fields = data["custom_fields"]
    if not isinstance(fields, dict) or set(fields) != {"task_id", "source"}:
        out.append("custom_fields must be task_id and source")
    else:
        for key, spec in fields.items():
            if not isinstance(spec, dict) or not isinstance(spec.get("name"), str) or spec.get("format") != "string":
                out.append(f"custom field {key}: a name and format string")
    labels = data["labels"]
    if not isinstance(labels, dict) or not isinstance(labels.get("workstreams"), dict) or not isinstance(labels.get("approval"), str):
        out.append("labels needs workstreams (workstream → label) and approval")
    versions = data["versions"]
    if not isinstance(versions, dict) or versions.get("sharing") not in ("descendants", "hierarchy", "tree") \
            or not isinstance(versions.get("status_by_milestone"), dict):
        out.append("versions needs sharing (descendants, hierarchy or tree) and status_by_milestone")
    users = data["users"]
    logins = set()
    if not isinstance(users, dict):
        out.append("users must be a mapping")
    else:
        for key, spec in users.items():
            if not isinstance(spec, dict) or not LOGIN.match(str(spec.get("login") or "")) \
                    or not INVALID_EMAIL.match(str(spec.get("email") or "")) or not spec.get("first_name") or not spec.get("last_name"):
                out.append(f"user {key}: login, first_name, last_name and a synthetic .invalid email")
                continue
            logins.add(spec["login"])
    members = data["members"]
    if not isinstance(members, dict) or not set(members) <= set(roles if isinstance(roles, dict) else {}):
        out.append("members maps role keys to logins")
    else:
        for key, value in members.items():
            if not _list_of_str(value) or not all(LOGIN.match(v) for v in value):
                out.append(f"members.{key}: a list of logins")
    queries = data["queries"]
    if not isinstance(queries, list) or not queries:
        out.append("queries must be a non-empty list")
    else:
        seen = set()
        label_names = set((labels or {}).get("workstreams", {}).values()) | {(labels or {}).get("approval")} \
            if isinstance(labels, dict) and isinstance(labels.get("workstreams"), dict) else set()
        priority_names = set(priorities.values()) if isinstance(priorities, dict) else set()
        for query in queries:
            out += query_problems(query, seen, set(status_names), priority_names, label_names)
    content = data["content"]
    if not isinstance(content, dict) or set(content) != {"forgejo", "wiki"} \
            or not all(re.match(r"^https://[a-z0-9.-]+(/[A-Za-z0-9._~/-]*)?$", str(v)) for v in content.values()):
        out.append("content needs forgejo and wiki, https URLs")
    boards = data["boards"]
    if not isinstance(boards, dict) or not _list_of_str(boards.get("columns")) \
            or not set(boards["columns"]) <= set(status_names):
        out.append("boards needs a name and columns (statuses)")
    out += operator_account_problems(data, logins)
    out += independent_projects_problems(data)
    return out


# The lead's notification settings (TASK-096): the global entry of users/me/preferences (the specification's
# my_preferences redirects there on 18.0.1); these must be on for the cycle.
CYCLE_NOTIFICATIONS = ("workPackageCreated", "workPackageCommented", "workPackageProcessed", "workPackagePrioritized")


def cycle_problems(data) -> list[str]:
    out = []
    flags = data["lead_notifications"]
    if not isinstance(flags, dict) or not flags or not all(isinstance(k, str) and isinstance(v, bool) for k, v in flags.items()):
        out.append("lead_notifications must map setting names to true or false")
    else:
        out += [f"lead_notifications: {k} must be true (the cycle reads it)" for k in CYCLE_NOTIFICATIONS if flags.get(k) is not True]
    ids = data["operator_user_ids"]
    if not isinstance(ids, list) or not all(isinstance(i, int) and not isinstance(i, bool) and i > 0 for i in ids):
        out.append("operator_user_ids must be a list of OpenProject user ids")
    return out


def query_problems(query, seen: set, statuses: set, priorities: set, labels: set) -> list[str]:
    if not isinstance(query, dict) or not QUERY_KEY.match(str(query.get("key") or "")) or not isinstance(query.get("name"), str):
        return [f"query {query!r}: key and name are required"]
    key, out = query["key"], []
    if key in seen:
        out.append(f"query {key}: duplicate key")
    seen.add(key)
    if set(query) - {"key", "name", "scope", "sort", "group_by", "filters", "limits"}:
        out.append(f"query {key}: unknown keys {sorted(set(query) - {'key', 'name', 'scope', 'sort', 'group_by', 'filters', 'limits'})}")
    if query.get("scope") not in ("global", "projects"):
        out.append(f"query {key}: scope is global or projects")
    for item in query.get("sort") or []:
        if not (isinstance(item, list) and len(item) == 2 and item[0] in SORT_KEYS and item[1] in ("asc", "desc")):
            out.append(f"query {key}: sort entries are [attribute, asc|desc]")
    filters = query.get("filters")
    if not isinstance(filters, list) or not filters:
        return out + [f"query {key}: filters must be a non-empty list"]
    for flt in filters:
        if not isinstance(flt, dict) or not FILTER_NAME.match(str(flt.get("filter") or "")) or flt.get("operator") not in OPERATORS:
            out.append(f"query {key}: filter {flt!r} needs filter (an API v3 filter name) and a known operator")
            continue
        for ref, known in (("statuses", statuses), ("priorities", priorities), ("labels", labels)):
            if ref in flt:
                out += [f"query {key}: {ref} {v!r} is not defined" for v in flt[ref] or [] if v not in known]
    return out


def load(path: Path | None = None) -> dict:
    path = Path(path or os.environ.get("OPENPROJECT_STRUCTURE") or PATH)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise ConfigError(f"{path}: cannot be read ({type(error).__name__})") from error
    found = problems(data)
    if found:
        raise ConfigError(f"{path}: " + "; ".join(found))
    return data


# -- records -------------------------------------------------------------------------------------------------------
def front_matter(path: Path) -> dict:
    text = Path(path).read_text(encoding="utf-8")
    found = _FRONT.match(text)
    if not found:
        raise MappingError(f"{path}: no front matter")
    data = yaml.safe_load(found.group(1))
    if not isinstance(data, dict):
        raise MappingError(f"{path}: the front matter is not a mapping")
    return data


def task_records(root: Path = ROOT) -> list[dict]:
    out = []
    for path in sorted((Path(root) / "tasks").glob("TASK-*.md")):
        data = front_matter(path)
        data["_path"] = path.relative_to(root).as_posix()
        out.append(data)
    return out


def milestone_records(root: Path = ROOT) -> list[dict]:
    out = []
    for path in sorted((Path(root) / "milestones").glob("M*.md")):
        data = front_matter(path)
        data["_path"] = path.relative_to(root).as_posix()
        out.append(data)
    return out


def program(task: dict) -> dict | None:
    return task.get("program") if isinstance(task.get("program"), dict) else None


def project_of(task: dict, config: dict) -> str:
    """'parent' or a repository/domain key."""
    prog = program(task)
    if prog is None:
        return config["records_without_program"]
    spelling = prog.get("repo")
    if not isinstance(spelling, str) or spelling not in config["repository_spellings"]:
        raise MappingError(f"{task.get('id')}: program.repo {spelling!r} is not in repository_spellings "
                           "(services/openproject/structure.yaml): add it explicitly")
    return config["repository_spellings"][spelling]


def project_spec(key: str, config: dict) -> dict:
    projects = config["projects"]
    if key == PARENT:
        return projects["parent"]
    return projects["repositories"].get(key) or projects["domains"][key]


def needs_approval(task: dict, config: dict) -> bool:
    prog = program(task) or {}
    text = str(prog.get("authorization") or "").strip().lower()
    prefixes = tuple(p.lower() for p in config["status_mapping"]["approval_prefixes"])
    return task.get("status") not in ("completed", "cancelled") and text.startswith(prefixes)


def stage_of(task: dict, config: dict) -> str:
    status = task.get("status")
    mapping = config["status_mapping"]
    if status not in mapping["stages_by_status"]:
        raise MappingError(f"{task.get('id')}: status {status!r} has no mapping")
    prog = program(task)
    stage = prog.get("stage", "planned") if prog is not None else mapping["records_without_program_stage"][status]
    if stage not in STAGES:
        raise MappingError(f"{task.get('id')}: program.stage {stage!r} is not a program stage")
    if stage not in mapping["stages_by_status"][status]:
        raise MappingError(f"{task.get('id')}: status {status} contradicts program.stage {stage}")
    return stage


def status_of(task: dict, statuses: dict[str, str], config: dict) -> str:
    """The OpenProject status a record supports. statuses: record id → harness status of every record."""
    mapping = config["status_mapping"]
    status = task.get("status")
    stage = stage_of(task, config)
    prog = program(task) or {}
    if status == "completed":
        return mapping["by_status"]["completed"]
    if status == "cancelled":
        return mapping["superseded"] if task.get("superseded_by") else mapping["by_status"]["cancelled"]
    if status == "blocked" or (prog.get("blockers") and not prog.get("agent")):
        return mapping["approval"] if needs_approval(task, config) else mapping["by_status"]["blocked"]
    if stage != "planned":
        return mapping["by_stage"][stage]
    if any(statuses.get(str(d)) != "completed" for d in task.get("depends_on") or []):
        return mapping["not_ready"]
    if program(task) is not None and not prog.get("workstream"):
        return mapping["not_ready"]
    if program(task) is None:
        return mapping["not_ready"]  # an older record was never triaged for the program: Backlog until the lead does
    return mapping["ready"]


def priority_of(task: dict, config: dict) -> str:
    value = task.get("priority")
    if value not in config["priorities"]:
        raise MappingError(f"{task.get('id')}: priority {value!r} has no mapping")
    return config["priorities"][value]


def type_of(task: dict, config: dict) -> str:
    return config["type_overrides"].get(task.get("id"), config["types"]["default"])


def labels_of(task: dict, config: dict) -> list[str]:
    prog = program(task) or {}
    out = []
    workstream = prog.get("workstream")
    if workstream:
        if workstream not in config["labels"]["workstreams"]:
            raise MappingError(f"{task.get('id')}: workstream {workstream!r} has no label")
        out.append(config["labels"]["workstreams"][workstream])
    if needs_approval(task, config):
        out.append(config["labels"]["approval"])
    return out


def version_name(milestone: dict) -> str:
    return f"{milestone['id']} {str(milestone.get('title') or '').strip()}".strip()


def all_statuses(config: dict) -> list[str]:
    return [s["name"] for s in config["statuses"]]


def type_names(config: dict) -> list[str]:
    return config["types"]["reuse"] + config["types"]["add"]


def project_keys(config: dict) -> list[str]:
    return [PARENT, *config["projects"]["repositories"], *config["projects"]["domains"]]


def record_problems(config: dict, tasks: list[dict]) -> list[str]:
    """Every record maps: its repository spelling, status, stage, priority and workstream."""
    out = []
    statuses = {str(t.get("id")): t.get("status") for t in tasks}
    used_projects = set()
    for task in tasks:
        tid = str(task.get("id"))
        if not TASK_ID.match(tid):
            out.append(f"{task.get('_path')}: id {tid!r} is not TASK-NNN")
            continue
        try:
            used_projects.add(project_of(task, config))
            status_of(task, statuses, config)
            priority_of(task, config)
            labels_of(task, config)
        except MappingError as error:
            out.append(str(error))
    # No empty project: a repository project must receive at least one record; a domain project must too.
    for key in [*config["projects"]["domains"]]:
        if key not in used_projects:
            out.append(f"domain project {key} receives no record: an empty project is not created")
    return out


def registry_repositories(root: Path = ROOT) -> list[str]:
    """The repository names of the registry table (docs/architecture/dokulab-program.md "Registry")."""
    text = (Path(root) / REGISTRY.relative_to(ROOT)).read_text(encoding="utf-8")
    section = text.split("\n## Registry", 1)[1].split("\n## ", 1)[0]
    return [m.group(2) for m in re.finditer(r"^\| `([A-Za-z0-9._-]+)/([a-z0-9._-]+)` \|", section, re.M)]


def registry_problems(config: dict, root: Path = ROOT) -> list[str]:
    registry = registry_repositories(root)
    configured = list(config["projects"]["repositories"])
    out = [f"registry repository {r} has no project" for r in registry if r not in configured]
    out += [f"project {r} is not a repository of the registry" for r in configured if r not in registry]
    return out


PREFIX = re.compile(r"^[a-z][a-z0-9]{0,15}-$")


def with_prefix(config: dict, prefix: str | None) -> dict:
    """The configuration for a scratch hierarchy (guide "Scratch run"): every project identifier gets `prefix`
    (scratch-dokulab-program), every project and query name "[prefix] " in front; versions follow their project.
    Users, roles, labels and the seeded objects are the instance's, shared with the real hierarchy."""
    if not prefix:
        return config
    if not PREFIX.match(prefix):
        raise ConfigError(f"prefix {prefix!r}: lower-case letters and digits ending in '-' (scratch-)")
    if prefix.rstrip("-") == "real":
        raise ConfigError("prefix 'real-' is refused: its local state would be the real run's (.local/openproject/real)")
    import copy

    out = copy.deepcopy(config)
    tag = f"[{prefix.rstrip('-')}] "
    projects = out["projects"]
    for spec in [projects["parent"], *projects["repositories"].values(), *projects["domains"].values()]:
        spec["identifier"] = prefix + spec["identifier"]
        spec["name"] = tag + spec["name"]
    for query in out["queries"]:
        query["name"] = tag + query["name"]
    out.pop("operator_account", None)   # the operator's account is the real hierarchy's: no scratch memberships
    return out


_CATALOGUE: dict | None = None


def permission_catalogue() -> dict[str, dict]:
    """{permission: {module, label, public?, hidden?, dependencies?, line}} of OpenProject 18.0.1's project
    permissions."""
    global _CATALOGUE
    if _CATALOGUE is None:
        _CATALOGUE = yaml.safe_load(PERMISSIONS_PATH.read_text(encoding="utf-8"))["permissions"]
    return _CATALOGUE


def public_permissions() -> set[str]:
    """The public project permissions of 18.0.1 (`public: true`): granted to anybody; the role form has no check box
    for them (Roles::BaseContract#assignable_permissions) and saving a project role adds every one of them
    (Roles::SetAttributesService). They stay in structure.yaml as the statement of what a role can do."""
    return {name for name, entry in permission_catalogue().items() if entry.get("public")}


# -- the operator's personal account (TASK-097) ----------------------------------------------------------------------
# Only its login and role are in structure.yaml. The account itself comes from the operator's LDAP sign-in: nothing here
# creates it, changes it or reads an address or a name.
OPTIONAL_KEYS = ("operator_account", "independent_projects")


def operator_account_problems(data: dict, logins: set) -> list[str]:
    account = data.get("operator_account")
    if account is None:
        return []
    if not isinstance(account, dict) or set(account) != {"login", "role"} or not LOGIN.match(str(account.get("login") or "")):
        return ["operator_account: login and role (the DokuLab role its memberships hold)"]
    out = []
    if account["login"] in logins or any(account["login"] in v for v in (data.get("members") or {}).values() if isinstance(v, list)):
        out.append("operator_account: its login is not in users or members (openproject-admin would set its password)")
    if account["role"] != "operator":
        out.append("operator_account: role is operator (its own role; the cycle finds the operator as its only holder)")
    return out


# -- independent projects (the operator's own projects on the shared services; #585) ---------------------------------
# Outside this hierarchy: never a project here. Their workspace prefixes tell scripts/lead-cleanup.sh which clones in the
# workers' area are not ours to judge.
WORKSPACE_PREFIX = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}\Z")


def independent_projects_problems(data: dict) -> list[str]:
    projects = data.get("independent_projects")
    if projects is None:
        return []
    if not isinstance(projects, dict):
        return ["independent_projects: a mapping of name to {workspaces: [slug prefix, ...]}"]
    out = []
    identifiers = {s.get("identifier") for s in [data["projects"]["parent"], *data["projects"]["repositories"].values(),
                                                  *data["projects"]["domains"].values()] if isinstance(s, dict)}
    for name, spec in projects.items():
        ws = spec.get("workspaces") if isinstance(spec, dict) else None
        if not isinstance(spec, dict) or set(spec) != {"workspaces"} or not isinstance(ws, list) or not ws \
                or not all(isinstance(w, str) and WORKSPACE_PREFIX.match(w) for w in ws):
            out.append(f"independent_projects: {name!r} needs workspaces, a non-empty list of slug prefixes")
        if name in identifiers:
            out.append(f"independent_projects: {name!r} is a project of this hierarchy")
    return out
