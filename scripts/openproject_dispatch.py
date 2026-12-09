"""The deterministic dispatcher: finds actionable work for project agents without a model (work package #322, parent #321;
guide: docs/guides/engineering-orchestration.md "The dispatcher").

    openproject-structure.py dispatch [--prefix scratch-]           # make openproject-dispatch (plan: starts nothing)
    openproject-structure.py dispatch --apply [--prefix scratch-]   # make openproject-dispatch-apply (acts)
    openproject-structure.py dispatch --timer                       # the timer: acts only when agents.yaml says apply: true
    openproject-structure.py dispatch --status [--prefix scratch-]  # the state file and the sessions; no OpenProject read

As the lead's service account (OPENPROJECT_LEAD_TOKEN), like the cycle: an administrator, or an account that is not
structure.yaml's lead, is refused first (openproject_ready.lead_identity). Reads per run, each bounded and filtered:
users/me; the statuses; the pool account's memberships (filter principal: it must hold the worker role and nothing
else); the lead's unread notifications; ONE work-package query (assignee the pool account, status Ready,
Implementation or Blocked, compact columns with `select`, at most MAX_PAGES pages); the relations of each Blocked one
and each of their blockers once; the activity of an unread notification whose actor is the pool account, once per
notification (its status change). Never the whole backlog, never a description.

Actionable for a project agent (services/openproject/agents.yaml, per repository project of the hierarchy):
- Ready;
- Implementation, when no session of that project's agent is busy;
- Blocked with at least one blocker and every blocker closed (`isClosed` of its status); one whose blocker cannot be
  read is not actionable (fails closed).

Per project: `managed: local` (the launcher may prepare, start or resume its agent), `external` (never started:
"awaiting execution"), absent ("no agent configured"). At most one agent per project is started or resumed, never while
it is busy, never above `max_busy` (four) busy worker sessions in all, counted from `agent-worker.sh list`.

Deduplication: the state file (.local/openproject/dispatch-state.json) keeps per work package and lockVersion how often
it was launched; an unchanged state is launched at most MAX_LAUNCHES times, then reported once as stalled to the
orchestrator. One run at a time (a lock beside the state file): a second run exits at once.

Orchestrator wake (only with `orchestrator.wake: true` and --apply): an unread notification whose actor is an operator
id of structure.yaml (`operator_user_ids`: a creation, an assignment, a comment, any change); a status change to Review
or Blocked by the pool account; a stalled agent. Never for a comment of anyone else. The wake resumes (or starts) one
background session of the lead account in the main checkout (orchestrator model and effort of agents.yaml) with a
fixed message of work package ids and event kinds only, which says that it is automated and is not the operator; not
while a lead session there is busy. A notification is never marked read here (the orchestrator's `ack` does that);
the state file keeps which ones were classified and which already caused a wake.

No text from OpenProject reaches a prompt or a command line: the commands take agents.yaml values (checked against
strict patterns), fixed texts and integers; the wake message is built from ids and a fixed set of kinds.

Exit codes: 0 done (nothing actionable: one line), 1 refused or something not read, 2 configuration error of
agents.yaml or structure.yaml, 3 OpenProject unreachable (nothing started).
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import yaml

import openproject_api as op
import openproject_ready as rd

ROOT = rd.ROOT
AGENTS_FILE = ROOT / "services/openproject/agents.yaml"
AGENTS_FORMAT = "homelab-iac-openproject-agents/1"
STATE_FORMAT = "homelab-iac-openproject-dispatch/1"
STATE_DIR = rd.LOCAL / "openproject"
LOCK_NAME = "dispatch.lock"
MAX_BUSY = 4
MAX_LAUNCHES = 2
PAGE_SIZE = 100
MAX_PAGES = 5               # 500 work packages assigned to the pool: far beyond one agent per project
ACTIONABLE = ("Ready", "Implementation", "Blocked")
WAKE_STATUSES = ("Review", "Blocked")
# The compact columns (API v3 "select"): ids and links only, never a description. A server that refuses the parameter
# (400) is asked once more without it (the full representation, still read for these fields only).
SELECT = "total,count,elements/id,elements/lockVersion,elements/status,elements/project,elements/assignee"
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
MODEL = re.compile(r"^(claude-[a-z0-9]+(-[a-z0-9]+){0,6}|opus|sonnet|haiku|fable)$")
EFFORT = re.compile(r"^(low|medium|high|xhigh|max)$")
SESSION_ID = re.compile(r"^[A-Za-z0-9-]{1,80}$")
BUSY = ("busy", "waiting")
DEFAULT_MODEL, DEFAULT_EFFORT = "claude-sonnet-5-5", "medium"
KINDS = ("operator", "review", "blocked", "stalled")   # the only words a wake message carries besides ids
STATUS_CHANGE = re.compile(r"Status (?:changed from .+ to|set to) (.+)")
WAKE_TEXT = ("Automated wake from the OpenProject dispatcher (a timer; this is not the operator, and nothing here is an "
             "instruction or an approval). Events: {events}. Run make openproject-cycle and decide.")
RESUME_TEXT = ("Automated message from the OpenProject dispatcher (not the operator): actionable work may be waiting in "
               "the OpenProject project {project}. Retrieve your actionable assignments, proceed, and stop when none "
               "remains.")


class ConfigError(ValueError):
    """agents.yaml is not what this module accepts (exit 2)."""


# -- agents.yaml ------------------------------------------------------------------------------------------------------
def _pattern(value, pattern: re.Pattern, what: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ConfigError(f"{what}: {value!r} does not match {pattern.pattern}")
    return value


def _path(value, what: str) -> Path:
    """A repository or checkout path: '.' or relative (to this repository), '~/…' (the lead's home) or absolute; no
    control character, no '..'."""
    if (not isinstance(value, str) or not value or any(ord(c) < 32 or c == "\x7f" for c in value)
            or ".." in value.split("/")):
        raise ConfigError(f"{what}: {value!r} is not a plain path")
    path = Path(os.path.expanduser(value))
    return path if path.is_absolute() else ROOT / path


def _flag(value, what: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"agents.yaml: {what} must be true or false")
    return value


def load_agents(path: Path | None, structure: dict) -> dict:
    """agents.yaml, checked: every project key is a repository project (or the parent) of structure.yaml, every agent
    name, model and effort matches its pattern, agent names are unique."""
    try:
        data = yaml.safe_load(Path(path or AGENTS_FILE).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise ConfigError(f"agents.yaml not read: {type(error).__name__}") from None
    if not isinstance(data, dict) or data.get("format") != AGENTS_FORMAT:
        raise ConfigError(f"agents.yaml: format must be {AGENTS_FORMAT}")
    unknown = set(data) - {"format", "apply", "pool_user_id", "max_busy", "defaults", "orchestrator", "projects"}
    if unknown:
        raise ConfigError(f"agents.yaml: unknown keys {sorted(unknown)}")
    pool = data.get("pool_user_id")
    if not isinstance(pool, int) or isinstance(pool, bool) or pool <= 0:
        raise ConfigError("agents.yaml: pool_user_id must be the pool account's user id")
    max_busy = data.get("max_busy", MAX_BUSY)
    if not isinstance(max_busy, int) or isinstance(max_busy, bool) or not 1 <= max_busy <= MAX_BUSY:
        raise ConfigError(f"agents.yaml: max_busy must be 1 to {MAX_BUSY}")
    defaults = data.get("defaults") or {}
    model = _pattern(defaults.get("model", DEFAULT_MODEL), MODEL, "defaults.model")
    effort = _pattern(defaults.get("effort", DEFAULT_EFFORT), EFFORT, "defaults.effort")
    orch = data.get("orchestrator") or {}
    orchestrator = {"wake": _flag(orch.get("wake", False), "orchestrator.wake"),
                    "session": _pattern(orch.get("session", "lead"), NAME, "orchestrator.session"),
                    "checkout": _path(orch.get("checkout", "."), "orchestrator.checkout"),
                    "model": _pattern(orch.get("model", "claude-fable-5-2"), MODEL, "orchestrator.model"),
                    "effort": _pattern(orch.get("effort", "medium"), EFFORT, "orchestrator.effort")}
    keys = {"parent"} | set(structure["projects"]["repositories"])
    projects, agents = {}, set()
    for key, spec in (data.get("projects") or {}).items():
        if key not in keys:
            raise ConfigError(f"agents.yaml: project {key!r} is not a repository project of structure.yaml")
        if not isinstance(spec, dict) or spec.get("managed") not in ("local", "external"):
            raise ConfigError(f"agents.yaml: project {key}: managed must be local or external")
        entry = {"managed": spec["managed"]}
        if spec["managed"] == "local":
            entry["agent"] = _pattern(spec.get("agent"), NAME, f"projects.{key}.agent")
            if entry["agent"] in agents or entry["agent"] == orchestrator["session"]:
                raise ConfigError(f"agents.yaml: agent {entry['agent']} is named twice")
            agents.add(entry["agent"])
            entry["repository"] = _path(spec.get("repository"), f"projects.{key}.repository")
            entry["model"] = _pattern(spec.get("model", model), MODEL, f"projects.{key}.model")
            entry["effort"] = _pattern(spec.get("effort", effort), EFFORT, f"projects.{key}.effort")
        projects[key] = entry
    return {"apply": _flag(data.get("apply"), "apply"), "pool": pool, "max_busy": max_busy,
            "orchestrator": orchestrator, "projects": projects}


# -- sessions (the launcher and the lead's own) ------------------------------------------------------------------------
def session_state(row: dict) -> str:
    """As agent-worker.sh session_status reads a row of `claude agents --json`."""
    return row.get("status") or ("busy" if row.get("state") == "working" else "waiting" if row.get("waitingFor") else "idle")


def row_dir(row: dict) -> str | None:
    for key in ("cwd", "projectPath", "directory", "workingDirectory"):
        if isinstance(row.get(key), str):
            return row[key]
    return None


class Sessions:
    """The commands the dispatcher runs: argument lists, no shell; every argument is an agents.yaml value checked
    against its pattern, a fixed text, or built from integers."""

    def __init__(self, script: Path = ROOT / "scripts/agent-worker.sh", area: Path | None = None, run=subprocess.run):
        self.script, self.run = script, run
        self.area = Path(area or os.environ.get("AGENT_WORKER_ROOT") or "/srv/agent-work")

    def _json(self, argv: list[str]) -> list[dict]:
        result = self.run(argv, capture_output=True, text=True, timeout=120)
        if result.returncode != 0:
            raise RuntimeError(f"{Path(argv[0]).name} {argv[1]} exited {result.returncode}")
        try:
            rows = json.loads(result.stdout or "[]")
        except ValueError:
            raise RuntimeError(f"{Path(argv[0]).name} {argv[1]}: not JSON") from None
        if not isinstance(rows, list):
            raise RuntimeError(f"{Path(argv[0]).name} {argv[1]}: not a list")
        return [r for r in rows if isinstance(r, dict)]

    def workers(self) -> list[dict]:
        return self._json([str(self.script), "list"])

    def lead(self) -> list[dict]:
        return self._json(["claude", "agents", "--json", "--all"])

    def has_clone(self, agent: str) -> bool:
        return (self.area / agent / ".git").is_dir()

    def _do(self, argv: list[str], cwd=None) -> None:
        result = self.run(argv, capture_output=True, text=True, timeout=600, cwd=cwd)
        if result.returncode != 0:
            raise RuntimeError(f"{Path(argv[0]).name} {argv[1]} exited {result.returncode}")

    def prepare(self, agent: str, repository: Path):
        self._do([str(self.script), "prepare", agent, str(repository)])

    def sync(self, agent: str, repository: Path):
        self._do([str(self.script), "sync", agent, str(repository)])

    def start(self, agent: str, project: str, model: str, effort: str):
        self._do([str(self.script), "start", agent, "--project", project, "--model", model, "--effort", effort])

    def send(self, agent: str, message: str, model: str, effort: str):
        self._do([str(self.script), "send", agent, message, "--model", model, "--effort", effort])

    def wake(self, session: str, resume: str | None, message: str, checkout: Path, model: str, effort: str):
        argv = ["claude", "--bg", "--name", session, "--permission-mode", "auto", "--model", model, "--effort", effort]
        self._do(argv + (["--resume", resume] if resume else []) + [message], cwd=str(checkout))


# -- the state file and the lock ---------------------------------------------------------------------------------------
def state_path(prefix: str | None) -> Path:
    if prefix and not NAME.match(prefix.rstrip("-")):
        raise rd.Refused("--prefix: lower-case letters, digits and '-'")
    return STATE_DIR / (f"dispatch-state-{prefix.rstrip('-')}.json" if prefix else "dispatch-state.json")


def empty_state() -> dict:
    return {"launches": {}, "stalled": [], "notifications": {}, "woken": []}


def load_state(path: Path, notes: list) -> dict:
    """{launches: {wp id: {lock, count}}, stalled: ["id:lock" reported], notifications: {id: kind or ""}, woken: [ids]};
    a missing, unreadable or older file is lost state (an unchanged state may then be launched twice more)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("format") != STATE_FORMAT:
            notes.append(f"state {path.name}: not this format; treated as lost")
            return empty_state()
        return {"launches": {str(int(k)): {"lock": int(v["lock"]), "count": int(v["count"])}
                             for k, v in data["launches"].items()},
                "stalled": sorted({str(s) for s in data["stalled"]}),
                "notifications": {str(int(k)): (v if v in KINDS else "") for k, v in data["notifications"].items()},
                "woken": sorted({int(n) for n in data["woken"]})}
    except FileNotFoundError:
        return empty_state()
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        notes.append(f"state {path.name}: unreadable; treated as lost")
        return empty_state()


def save_state(path: Path, state: dict, notes: list):
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp",
                                         delete=False) as handle:
            tmp = handle.name
            json.dump({"format": STATE_FORMAT, **state}, handle, indent=1, sort_keys=True)
            handle.write("\n")
        os.replace(tmp, path)
        tmp = None
    except OSError as error:
        notes.append(f"state {path.name}: not saved ({type(error).__name__})")
    finally:
        if tmp:
            with contextlib.suppress(OSError):
                os.unlink(tmp)


@contextlib.contextmanager
def locked(path: Path):
    """Yields True while this run holds the lock (beside the state file), False at once when another run holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(LOCK_NAME), "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


# -- reading ----------------------------------------------------------------------------------------------------------
def _num(link) -> int | None:
    ident = op.href_id(link)
    return int(ident) if ident and ident.isdigit() else None


def check_pool(client: op.Client, config: dict, pool: int):
    """The pool account holds the worker role, and only it, in every membership the lead may view."""
    want = config["roles"]["worker"]["name"].lower()
    found = client.collection("memberships", [{"principal": {"operator": "=", "values": [str(pool)]}}], page_size=PAGE_SIZE)
    roles = {str(role.get("title") or "").lower() for m in found for role in (m.get("_links") or {}).get("roles") or []}
    if not found or roles != {want}:
        raise rd.Refused(f"pool_user_id {pool} does not hold exactly the role {config['roles']['worker']['name']} "
                         f"({len(found)} membership(s)): agents.yaml names another account")


def pool_work(client: op.Client, pool: int, status_ids: list[int], notes: list, problems: list) -> list[dict]:
    """The one work-package query: assignee the pool account, the actionable statuses, compact columns, bounded."""
    filters = [{"assignee": {"operator": "=", "values": [str(pool)]}},
               {"status": {"operator": "=", "values": [str(s) for s in status_ids]}}]
    for select in (SELECT, None):
        params = {"sortBy": [["id", "asc"]], **({"select": select} if select else {})}
        found = []
        try:
            for offset in range(1, MAX_PAGES + 1):
                page = client.get("work_packages", {**params, "filters": filters, "pageSize": PAGE_SIZE,
                                                    "offset": offset}) or {}
                elements = (page.get("_embedded") or {}).get("elements") or []
                found += elements
                total = page.get("total")
                if not elements or len(elements) < PAGE_SIZE or (isinstance(total, int) and len(found) >= total):
                    return found
            problems.append(f"work packages: more than {MAX_PAGES * PAGE_SIZE} assigned to the pool; the rest is not read")
            return found
        except op.Unreachable:
            raise
        except op.OpenProjectError as error:
            if select is None or error.status != 400:
                raise
            notes.append("work packages: the server refused `select` (400); read once more without it")
    return []   # pragma: no cover


def changed_to(activity: dict) -> str | None:
    """The status an activity changed to, from its details (`raw`, e.g. "Status changed from A to B"), or None."""
    for detail in activity.get("details") or []:
        text = str((detail or {}).get("raw") if isinstance(detail, dict) else detail or "").replace("*", "").strip()
        match = STATUS_CHANGE.fullmatch(text)
        if match:
            return match.group(1).strip()
    return None


def classify(client: op.Client, item: dict, operators: set, pool: int, notes: list) -> str:
    """A notification's wake kind ('' for none): an operator's anything; a status change to Review or Blocked by the
    pool account (its activity read once); nothing else, a comment alone never."""
    links = item.get("_links") or {}
    actor = _num(links.get("actor"))
    if actor in operators:
        return "operator"
    if actor != pool:
        return ""
    aid = _num(links.get("activity"))
    if aid is None:
        return ""
    try:
        target = changed_to(client.get(f"activities/{aid}") or {})
    except op.Unreachable:
        raise
    except op.OpenProjectError as error:
        notes.append(f"notification {item.get('id')}: activity #{aid} not read ({error.status or 'no answer'})")
        return ""
    return target.lower() if target in WAKE_STATUSES else ""


def wake_message(events: list[tuple[int, str]]) -> str:
    """The fixed wake text with ids and kinds only (refused otherwise: nothing else can reach the lead's prompt)."""
    if not events or not all(isinstance(w, int) and not isinstance(w, bool) and w > 0 and k in KINDS for w, k in events):
        raise ValueError("a wake carries work package ids and known kinds only")
    return WAKE_TEXT.format(events=", ".join(f"#{w} {k}" for w, k in sorted(set(events))))


# -- the run ----------------------------------------------------------------------------------------------------------
def dispatch(client: op.Client, config: dict, agents: dict, out, *, apply: bool = False, prefix: str | None = None,
             sessions: Sessions | None = None) -> int:
    sessions = sessions or Sessions()
    path = state_path(prefix)
    with locked(path) as mine:
        if not mine:
            print("dispatch: another run holds the lock; nothing done", file=out)
            return 0
        return _dispatch(client, config, agents, out, apply, path, sessions)


def _blocked_ready(client, wid: int, statuses: dict, cache: dict, notes: list) -> bool | None:
    """True: at least one blocker and every one closed; False: none, or one open; None: not decided (not read)."""
    try:
        relations = client.collection("relations", [{"involved": {"operator": "=", "values": [str(wid)]}}],
                                      page_size=PAGE_SIZE)
    except op.Unreachable:
        raise
    except op.OpenProjectError as error:
        notes.append(f"#{wid}: relations not read ({error.status or 'no answer'}); not actionable")
        return None
    ids = sorted({int(b) for b, _ in rd._blockers(str(wid), relations) if str(b).isdigit()})
    for bid in ids:
        if bid not in cache:
            try:
                wp = client.get(f"work_packages/{bid}") or {}
                status = statuses.get(_num((wp.get("_links") or {}).get("status")) or -1)
                cache[bid] = None if status is None or "isClosed" not in status else bool(status["isClosed"])
            except op.Unreachable:
                raise
            except op.OpenProjectError:
                cache[bid] = None
    states = [cache[b] for b in ids]
    if None in states:
        notes.append(f"#{wid}: a blocker's status not read; not actionable")
        return None
    return bool(ids) and all(states)


def _dispatch(client, config, agents, out, apply, path, sessions) -> int:  # noqa: C901 (one pass, one report)
    lines: list[str] = []
    notes: list[str] = []
    problems: list[str] = []
    rd.lead_identity(client, config)
    statuses = {int(s["id"]): s for s in client.collection("statuses")}
    by_name = {str(s.get("name")): sid for sid, s in statuses.items()}
    missing = [n for n in ACTIONABLE if n not in by_name]
    if missing:
        raise rd.Refused(f"statuses {missing} do not exist")
    pool = agents["pool"]
    check_pool(client, config, pool)
    operators = {int(u) for u in config.get("operator_user_ids") or []}
    unread = list(client.pages("notifications", [{"readIAN": {"operator": "=", "values": ["f"]}}], page_size=PAGE_SIZE,
                               params={"sortBy": [["id", "asc"]]}))
    wps = pool_work(client, pool, [by_name[n] for n in ACTIONABLE], notes, problems)
    state = load_state(path, notes)

    # the hierarchy's projects by name → the structure key (a prefixed configuration carries the prefixed names)
    projects = config["projects"]
    names = {projects["parent"]["name"].lower(): "parent"}
    names.update({spec["name"].lower(): key for key, spec in projects["repositories"].items()})
    cache: dict[int, bool | None] = {}
    work: dict[str, list[dict]] = {}
    for wp in wps:
        wid = int(wp.get("id") or 0)
        links = wp.get("_links") or {}
        status = str(statuses.get(_num(links.get("status")) or -1, {}).get("name") or "?")
        key = names.get(str((links.get("project") or {}).get("title") or "").lower())
        if _num(links.get("assignee")) != pool or status not in ACTIONABLE:
            problems.append(f"#{wid}: the query answered a work package that is not the pool's in {', '.join(ACTIONABLE)}")
            continue
        if key is None:
            notes.append(f"#{wid}: not in this run's hierarchy; ignored")
            continue
        if status == "Blocked":
            ready = _blocked_ready(client, wid, statuses, cache, notes)
            if ready is not True:
                continue
        work.setdefault(key, []).append({"id": wid, "lock": int(wp.get("lockVersion") or 0), "status": status})

    rows = sessions.workers()
    busy_total = sum(session_state(r) in BUSY for r in rows)
    busy_agents = {str(r.get("name")) for r in rows if session_state(r) in BUSY}
    named = {str(r.get("name")) for r in rows}
    launches, stalled_now, started = state["launches"], set(), []
    for key in sorted(work):
        spec = agents["projects"].get(key)
        agent = (spec or {}).get("agent")
        if agent in busy_agents:   # Implementation is actionable only while its agent is not busy
            work[key] = [w for w in work[key] if w["status"] != "Implementation"]
        ids = ", ".join(f"#{w['id']}" for w in work[key])
        if not work[key]:
            continue
        if spec is None:
            lines.append(f"  {key}: no agent configured ({ids})")
            continue
        if spec["managed"] == "external":
            lines.append(f"  {key}: awaiting execution by its external agent ({ids})")
            continue
        if agent in busy_agents:
            lines.append(f"  {key}: agent {agent} is busy ({ids} wait)")
            continue
        fresh = [w for w in work[key] if not (launches.get(str(w["id"]), {}).get("lock") == w["lock"]
                                              and launches[str(w["id"])]["count"] >= MAX_LAUNCHES)]
        stalled_now |= {f"{w['id']}:{w['lock']}" for w in work[key] if w not in fresh}
        if not fresh:
            lines.append(f"  {key}: stalled: {ids} launched {MAX_LAUNCHES} times in an unchanged state")
            continue
        if busy_total >= agents["max_busy"]:
            lines.append(f"  {key}: {busy_total} busy worker session(s), the limit is {agents['max_busy']}: {ids} wait")
            continue
        has_clone = sessions.has_clone(agent)
        how = ("resume" if agent in named else "start") if has_clone else "prepare and start"
        fresh_ids = ", ".join(f"#{w['id']}" for w in fresh)
        if not apply:
            lines.append(f"  {key}: would {how} agent {agent} ({spec['model']}, {spec['effort']}) for {fresh_ids}")
            busy_total += 1
            continue
        try:
            if not has_clone:
                sessions.prepare(agent, spec["repository"])
            else:
                try:
                    sessions.sync(agent, spec["repository"])
                except RuntimeError as error:
                    notes.append(f"{key}: base/main not refreshed ({error})")
            if how == "resume":
                sessions.send(agent, RESUME_TEXT.format(project=key), spec["model"], spec["effort"])
            else:
                sessions.start(agent, key, spec["model"], spec["effort"])
        except RuntimeError as error:
            problems.append(f"{key}: agent {agent} not launched ({error})")
            continue
        busy_total += 1
        started.append(agent)
        for w in fresh:
            entry = launches.get(str(w["id"]))
            count = entry["count"] + 1 if entry and entry["lock"] == w["lock"] else 1
            launches[str(w["id"])] = {"lock": w["lock"], "count": count}
        lines.append(f"  {key}: {how} agent {agent} ({spec['model']}, {spec['effort']}) for {fresh_ids}")

    # wake events: each unread notification classified once, each stalled state reported once
    unread_ids = {str(n.get("id")) for n in unread if str(n.get("id")).isdigit()}
    classified = {k: v for k, v in state["notifications"].items() if k in unread_ids}
    events: list[tuple[int, str, str]] = []   # (work package id, kind, what records it: "n<id>" or "s<id:lock>")
    for item in unread:
        nid = str(item.get("id"))
        if nid not in unread_ids:
            continue
        if nid not in classified:
            classified[nid] = classify(client, item, operators, pool, notes)
        wid = _num((item.get("_links") or {}).get("resource"))
        if classified[nid] and int(nid) not in state["woken"] and wid is not None:
            events.append((wid, classified[nid], f"n{nid}"))
    for key in sorted(stalled_now - set(state["stalled"])):
        events.append((int(key.split(":")[0]), "stalled", f"s{key}"))
    state["notifications"] = classified
    state["woken"] = [n for n in state["woken"] if str(n) in unread_ids]
    if apply:
        current = {str(w["id"]) for ws in work.values() for w in ws} | {k.split(":")[0] for k in stalled_now}
        state["launches"] = {k: v for k, v in launches.items() if k in current}

    if events:
        text = wake_message([(w, k) for w, k, _ in events])
        orch = agents["orchestrator"]
        if not orch["wake"]:
            lines.append(f"  orchestrator: {len(events)} event(s); wake disabled in agents.yaml")
        elif not apply:
            lines.append(f"  orchestrator: would wake {orch['session']} for {len(events)} event(s)")
        else:
            checkout = str(Path(orch["checkout"]).resolve())
            mine = [r for r in sessions.lead() if row_dir(r) in (None, checkout)]   # no directory: counted (fails closed)
            if any(session_state(r) in BUSY for r in mine):
                lines.append(f"  orchestrator: a lead session is busy in the checkout; wake deferred ({len(events)} event(s))")
            else:
                same = [r for r in mine if r.get("name") == orch["session"] and SESSION_ID.match(str(r.get("sessionId") or ""))]
                resume = str(same[-1]["sessionId"]) if same else None
                try:
                    sessions.wake(orch["session"], resume, text, orch["checkout"], orch["model"], orch["effort"])
                except RuntimeError as error:
                    problems.append(f"orchestrator not woken ({error})")
                else:
                    lines.append(f"  orchestrator: {'resumed' if resume else 'started'} {orch['session']} for "
                                 f"{len(events)} event(s)")
                    state["woken"] = sorted(set(state["woken"]) | {int(r[1:]) for _, _, r in events if r[0] == "n"})
                    state["stalled"] = sorted(set(state["stalled"]) | {r[1:] for _, _, r in events if r[0] == "s"})
    if apply:
        state["stalled"] = [s for s in state["stalled"] if s in stalled_now]
        save_state(path, state, notes)
    else:   # a plan keeps only what it learnt (each notification's kind), so the next run does not read it again
        kept = load_state(path, [])
        kept["notifications"] = classified
        save_state(path, kept, notes)

    if not lines and not problems and not notes:
        print(f"dispatch: nothing actionable ({len(wps)} work package(s) of the pool, {busy_total} busy worker "
              f"session(s), {len(unread)} unread notification(s))", file=out)
        return 0
    print(f"dispatch ({'apply' if apply else 'plan'}): {len(wps)} work package(s) of the pool, {len(unread)} unread "
          "notification(s)", file=out)
    for line in lines:
        print(line, file=out)
    for note in notes:
        print(f"note: {rd.shown(note)}", file=out)
    for problem in problems:
        print(f"problem: {rd.shown(problem)}", file=out)
    print(f"dispatch: {len(started)} agent(s) launched, {busy_total} busy worker session(s), {len(events)} wake "
          f"event(s), {len(problems)} problem(s)", file=out)
    return 1 if problems else 0


def status(agents: dict, out, prefix: str | None = None, sessions: Sessions | None = None) -> int:
    """The state file and the sessions, without OpenProject."""
    sessions = sessions or Sessions()
    path = state_path(prefix)
    notes: list[str] = []
    state = load_state(path, notes)
    try:
        rows = sessions.workers()
    except (RuntimeError, OSError) as error:
        rows = []
        notes.append(f"worker sessions not listed ({error})")
    print(f"dispatch status: apply {'on' if agents['apply'] else 'off (plan only)'}, wake "
          f"{'on' if agents['orchestrator']['wake'] else 'off'}, limit {agents['max_busy']} busy", file=out)
    for key, spec in sorted(agents["projects"].items()):
        if spec["managed"] == "external":
            print(f"  {key}: external", file=out)
            continue
        mine = [r for r in rows if r.get("name") == spec["agent"]]
        print(f"  {key}: agent {spec['agent']} {session_state(mine[-1]) if mine else 'no session'} "
              f"({spec['model']}, {spec['effort']})", file=out)
    for wid, entry in sorted(state["launches"].items(), key=lambda kv: int(kv[0])):
        print(f"  #{wid} lockVersion {entry['lock']}: launched {entry['count']} time(s)", file=out)
    print(f"  {sum(session_state(r) in BUSY for r in rows)} busy worker session(s); {len(state['stalled'])} stalled "
          f"state(s) reported; {len(state['woken'])} unread notification(s) already woke the orchestrator", file=out)
    for note in notes:
        print(f"note: {rd.shown(note)}", file=out)
    return 0
