"""The Plane projects configuration, services/plane/projects.yaml (TASK-056, docs/guides/plane.md "Projects").

load(path) validates and returns {program, projects, repositories, worker_projects, members, trusted_authors}; every
problem is a ConfigError line (fails closed: no Plane operation runs on a configuration with an error).
trusted_authors maps a role (operator, automation) to a Plane user id; trusted_ids(config) is the set of ids that
are set (an UNSET… placeholder is ignored, so an unconfigured file trusts nobody). `members` names the roles every
project gets as members (member_ids). route(...) is the routing rule: which project a program task's item lives in
(docs/guides/plane.md "Routing"). PLANE_PROJECTS_CONFIG names another file (the offline tests).

Optional keys: `writes` (enabled, the default, or disabled: the cutover switch to OpenProject, TASK-097 and ADR-030;
writes_refusal() is what every Plane writer asks first), `routing` (repository, the default; program routes every task to the program project: the rollback
of the migration, docs/guides/plane.md "Rollback") and `adopt` (repository projects that exist in Plane, were not
created by the automation account and may be managed all the same; any other such project is a conflict, left
untouched).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "services/plane/projects.yaml"
KEYS = ("program", "projects", "repositories", "worker_projects", "members", "trusted_authors")
OPTIONAL = ("routing", "adopt", "content", "writes")
WRITES = ("enabled", "disabled")
CUTOVER = ("Plane takes no writes since the cutover to OpenProject (TASK-097, ADR-030): services/plane/projects.yaml "
           "says writes: disabled")
HTTPS = re.compile(r"^https://[a-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~/-]*)?$")
ROUTINGS = ("repository", "program")
KINDS = ("program", "repository", "sandbox")
IDENTIFIER = re.compile(r"^[A-Z][A-Z0-9]{1,11}$")
REF = re.compile(r"^([A-Z][A-Z0-9]{1,11})-([1-9][0-9]{0,8})$")
REPOSITORY = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
USER_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")  # a Plane user id: a UUID, lower case
UNSET = "UNSET"
ROLE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
FORGEJO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}/[a-z0-9][a-z0-9._-]{0,62}$")  # owner/name


class ConfigError(ValueError):
    pass


def problems(data) -> list[str]:
    if not isinstance(data, dict):
        return ["the configuration must be a mapping"]
    out = [f"unknown key {k!r}" for k in data if k not in KEYS + OPTIONAL]
    if data.get("writes", "enabled") not in WRITES:
        out.append(f"writes {data.get('writes')!r} not in {list(WRITES)}")
    if data.get("routing", "repository") not in ROUTINGS:
        out.append(f"routing {data.get('routing')!r} not in {list(ROUTINGS)}")
    adopt = data.get("adopt", [])
    if not isinstance(adopt, list) or not all(isinstance(a, str) for a in adopt):
        out.append("adopt must be a list of project identifiers")
    elif isinstance(data.get("projects"), dict):
        out += [f"adopt: {a!r} is not a configured repository project" for a in adopt
                if (data["projects"].get(a) or {}).get("kind") != "repository"]
    content = data.get("content", {})
    if not isinstance(content, dict) or set(content) - {"forgejo", "wiki"}:
        out.append("content: a mapping with forgejo and wiki (base URLs) only")
    else:
        out += [f"content.{k}: {v!r} is not an https URL" for k, v in content.items() if v and not HTTPS.match(str(v))]
    out += [f"{k} is required" for k in KEYS if k not in data]
    if out:
        return out
    projects = data["projects"]
    if not isinstance(projects, dict) or not projects:
        return ["projects must be a non-empty mapping"]
    for ident, spec in projects.items():
        if not IDENTIFIER.match(str(ident)):
            out.append(f"project {ident!r}: an identifier is 2-12 upper-case letters and digits")
        if not isinstance(spec, dict) or set(spec) != {"name", "kind"}:
            out.append(f"project {ident}: needs exactly name and kind")
            continue
        if spec["kind"] not in KINDS:
            out.append(f"project {ident}: kind {spec['kind']!r} not in {list(KINDS)}")
        if not isinstance(spec["name"], str) or not spec["name"].strip():
            out.append(f"project {ident}: name must be text")
        elif PLANE_FORBIDDEN_NAME.search(spec["name"]):
            out.append(f"project {ident}: Plane refuses a project name with any of & + , : ; $ ^ }} {{ * = ? @ # | ' < > . ( ) % ! - "
                       f"({spec['name']!r}); write a repository's name with spaces for hyphens")
    programs = [i for i, s in projects.items() if isinstance(s, dict) and s.get("kind") == "program"]
    if programs != [data["program"]]:
        out.append(f"program {data['program']!r} must be the one project of kind program (found {programs})")
    repositories = data["repositories"]
    if not isinstance(repositories, dict):
        return out + ["repositories must be a mapping"]
    shared: dict[str, list[str]] = {}
    for repo, spec in repositories.items():
        if not REPOSITORY.match(str(repo)):
            out.append(f"repository {repo!r} is not a repository name")
        if not isinstance(spec, dict) or not set(spec) <= {"project", "module", "forgejo"} or "project" not in spec \
                or "forgejo" not in spec:
            out.append(f"repository {repo}: needs project and forgejo (and optionally module)")
            continue
        if not isinstance(spec["forgejo"], str) or not FORGEJO.match(spec["forgejo"]) \
                or spec["forgejo"].rsplit("/", 1)[1] != repo:
            out.append(f"repository {repo}: forgejo must be <owner>/{repo}")
        kind = (projects.get(spec["project"]) or {}).get("kind") if isinstance(projects.get(spec["project"]), dict) else None
        if kind != "repository":
            out.append(f"repository {repo}: project {spec['project']!r} is not a repository project")
        shared.setdefault(spec["project"], []).append(repo)
    for ident, repos in shared.items():
        for repo in repos:
            has_module = isinstance(repositories[repo], dict) and bool(repositories[repo].get("module"))
            if len(repos) > 1 and not has_module:
                out.append(f"repository {repo}: project {ident} is shared, so the repository needs a module")
    workers = data["worker_projects"]
    if not isinstance(workers, list) or not workers:
        out.append("worker_projects must be a non-empty list")
    else:
        for ident in workers:
            spec = projects.get(ident)
            if not isinstance(spec, dict) or spec.get("kind") != "repository":
                out.append(f"worker_projects: {ident!r} is not a repository project")
    trusted = data["trusted_authors"]
    wanted = data["members"]
    if not isinstance(wanted, list) or not all(isinstance(r, str) for r in wanted):
        out.append("members must be a list of trusted_authors roles")
    elif isinstance(trusted, dict):
        out += [f"members: {role!r} is not a trusted_authors role" for role in wanted if role not in trusted]
    if not isinstance(trusted, dict) or not trusted:
        out.append("trusted_authors must be a mapping, role → Plane user id")
    else:
        for role, uid in trusted.items():
            if not isinstance(role, str) or not ROLE.match(role):
                out.append(f"trusted_authors: {role!r} is not a role name")
            elif not isinstance(uid, str) or not (uid.startswith(UNSET) or USER_ID.match(uid)):
                out.append(f"trusted_authors.{role}: a Plane user id, a lower-case UUID (or an {UNSET}… placeholder)")
    return out


def trusted_ids(config: dict) -> set[str]:
    """The Plane user ids whose comments are instructions; placeholders are left out (an empty set trusts nobody)."""
    return {uid for uid in config["trusted_authors"].values() if not uid.startswith(UNSET)}


def member_ids(config: dict) -> dict[str, str]:
    """role → Plane user id of the `members` roles that are set (an UNSET… placeholder is reported, not added)."""
    return {role: config["trusted_authors"][role] for role in config["members"]
            if not config["trusted_authors"][role].startswith(UNSET)}


def unset_roles(config: dict) -> list[str]:
    return sorted(role for role, uid in config["trusted_authors"].items() if uid.startswith(UNSET))


def load(path: Path | None = None) -> dict:
    path = path or Path(os.environ.get("PLANE_PROJECTS_CONFIG") or PATH)
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise ConfigError(f"{path}: cannot be read ({type(error).__name__})") from error
    found = problems(data)
    if found:
        raise ConfigError(f"{path}: " + "; ".join(found))
    return data


def writes_refusal(config: dict | None = None) -> str | None:
    """CUTOVER when the configuration says `writes: disabled`, else None. A configuration that cannot be loaded is
    not a refusal here: every writer loads it again and stops on the ConfigError."""
    if config is None:
        try:
            config = load()
        except ConfigError:
            return None
    return CUTOVER if config.get("writes", "enabled") == "disabled" else None


def parse_ref(ref: str, config: dict) -> tuple[str, int]:
    """PROJECT-n → (project, n) for a configured project; ConfigError otherwise."""
    found = REF.match(str(ref))
    if not found:
        raise ConfigError(f"{ref!r} is not a Plane item reference (PROJECT-n)")
    if found.group(1) not in config["projects"]:
        raise ConfigError(f"{ref}: project {found.group(1)} is not in services/plane/projects.yaml")
    return found.group(1), int(found.group(2))


def project_of_repository(repo: str, config: dict) -> tuple[str, str | None] | None:
    spec = config["repositories"].get(repo)
    return (spec["project"], spec.get("module")) if spec else None


def route(repos: list[str], level: str | None, config: dict) -> tuple[str, str]:
    """(project, reason) for a program task (docs/guides/plane.md "Routing"): `program.level: program` or several
    repositories → the program project; one repository with a project → that project; one repository without one (not
    created yet, or not a participating repository) → the program project. Promotion (`plane: PROJECT-n`) is decided
    by the caller before this: a promoted item stays where it was filed."""
    if level == "program":
        return config["program"], "program.level: program"
    if len(repos) != 1:
        return config["program"], "several repositories" if repos else "no repository"
    found = project_of_repository(repos[0], config)
    if found is None:
        return config["program"], f"{repos[0]} has no project"
    return found[0], f"repository {repos[0]}"


def repository_of_project(ident: str, config: dict) -> tuple[str, dict] | None:
    """(repository, spec) of a repository project with exactly one repository; None otherwise."""
    found = [(repo, spec) for repo, spec in config["repositories"].items() if spec["project"] == ident]
    return found[0] if len(found) == 1 else None


# Plane 1.5.1, plane/db/models/project.py: FORBIDDEN_IDENTIFIER_CHARS_PATTERN = r"^.*[&+,:;$^}{*=?@#|'<>.()%!-].*$",
# applied to a project's name and identifier on create and update (plane/api/serializers/project.py): "Project name
# cannot contain special characters." Read in the installed image on 2026-12-05.
PLANE_FORBIDDEN_NAME = re.compile(r"[&+,:;$^}{*=?@#|'<>.()%!-]")
_REPO_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")


def repo_names(repo: str) -> list[str]:
    """The repository names of program.repo: 'doku-automation/doku-plane-sdk + Homelab/homelab-iac' →
    ['doku-plane-sdk', 'homelab-iac']; the owner and a parenthesised note are dropped, names lower-cased. A part
    that is not a repository name is a ConfigError."""
    names = []
    for part in re.sub(r"\([^)]*\)", "", str(repo or "")).split("+"):
        name = part.strip().rstrip("/").rsplit("/", 1)[-1].strip().lower()
        if not _REPO_NAME.match(name):
            raise ConfigError(f"program.repo {repo!r}: {name!r} is not a repository name")
        if name not in names:
            names.append(name)
    return sorted(names)


def routed(task: dict, config: dict) -> tuple[str, str]:
    """(project, reason) of a program task under the configuration's routing (`routing: program` sends every task
    to the program project)."""
    prog = task.get("program") if isinstance(task.get("program"), dict) else {}
    project, reason = route(repo_names(prog.get("repo") or ""), prog.get("level"), config)
    if config.get("routing", "repository") == "program" and project != config["program"]:
        return config["program"], "routing: program"
    return project, reason


def task_projects(task: dict, config: dict) -> list[str]:
    """The projects a program task's item may be in, the authoritative one first: a promoted task's (`plane:`)
    project only; otherwise the routed project, then the other place it may still be until `plane-sync.py migrate`
    moves it (the program project; under `routing: program`, the repository project)."""
    if task.get("plane"):
        return [parse_ref(task["plane"], config)[0]]
    prog = task.get("program") if isinstance(task.get("program"), dict) else {}
    by_repository, _ = route(repo_names(prog.get("repo") or ""), prog.get("level"), config)
    out = []
    for project in (routed(task, config)[0], by_repository, config["program"]):
        if project not in out:
            out.append(project)
    return out


def adoptable(ident: str, config: dict) -> bool:
    return ident == config["program"] or ident in config.get("adopt", [])


def ownership_problem(ident: str, record: dict, config: dict, me: str | None) -> str | None:
    """Why the existing Plane project `record` with the configured identifier `ident` is not ours (None: it is). The
    one rule every writer and reader uses (owned): the program project is ours; a repository project only when the
    automation account (`me`, the key's user) created it or it is listed under `adopt`, and only under its
    configured name. Anything else (a person's or a demo project with that identifier) is left untouched."""
    if ident not in config["projects"]:
        return f"{ident} is not a configured project"
    if ident == config["program"]:
        return None
    creator = str(record.get("created_by") or "")
    if ident not in config.get("adopt", []) and (not me or creator != str(me)):
        return (f"{ident} exists and was not created by the automation account (created by {creator or 'unknown'}): "
                "left untouched; list it under adopt in services/plane/projects.yaml to manage it")
    name = config["projects"][ident]["name"]
    if record.get("name") != name:
        return f"{ident} is named {record.get('name')!r}, not {name!r}: left untouched"
    return None


def owned(config: dict, records, me: str | None) -> dict[str, dict]:
    """{identifier: record} of the configured projects that exist in Plane (`records`: Plane's project list) and
    are ours (ownership_problem)."""
    out = {}
    for record in records or []:
        ident = str(record.get("identifier") or "")
        if ident in config["projects"] and ident not in out and ownership_problem(ident, record, config, me) is None:
            out[ident] = record
    return out
