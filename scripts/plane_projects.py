"""The Plane projects configuration, services/plane/projects.yaml (TASK-056, docs/guides/plane.md "Projects").

load(path) validates and returns {program, projects, repositories, worker_projects, trusted_authors}; every
problem is a ConfigError line (fails closed: no Plane operation runs on a configuration with an error).
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "services/plane/projects.yaml"
KEYS = ("program", "projects", "repositories", "worker_projects", "trusted_authors")
KINDS = ("program", "repository", "sandbox")
IDENTIFIER = re.compile(r"^[A-Z][A-Z0-9]{1,11}$")
REF = re.compile(r"^([A-Z][A-Z0-9]{1,11})-([1-9][0-9]{0,8})$")
REPOSITORY = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")


class ConfigError(ValueError):
    pass


def problems(data) -> list[str]:
    if not isinstance(data, dict):
        return ["the configuration must be a mapping"]
    out = [f"unknown key {k!r}" for k in data if k not in KEYS]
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
        if not isinstance(spec, dict) or not set(spec) <= {"project", "module"} or "project" not in spec:
            out.append(f"repository {repo}: needs project (and optionally module)")
            continue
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
    if not isinstance(trusted, list) or not trusted or not all(isinstance(a, str) and a.strip() for a in trusted):
        out.append("trusted_authors must be a non-empty list of member display names")
    return out


def load(path: Path = PATH) -> dict:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise ConfigError(f"{path}: cannot be read ({type(error).__name__})") from error
    found = problems(data)
    if found:
        raise ConfigError(f"{path}: " + "; ".join(found))
    return data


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
