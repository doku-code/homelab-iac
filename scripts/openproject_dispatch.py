"""The deterministic dispatcher: finds actionable work for project agents without a model (work package #322, parent #321;
guide: docs/guides/engineering-orchestration.md "The dispatcher").

    openproject-structure.py dispatch [--prefix scratch-]           # make openproject-dispatch (plan: starts nothing)
    openproject-structure.py dispatch --apply [--prefix scratch-]   # make openproject-dispatch-apply (acts)
    openproject-structure.py dispatch --timer                       # the timer: acts only when agents.yaml says apply: true
    openproject-structure.py dispatch --status [--prefix scratch-]  # the state file and the sessions (the lead's in the
                                                                    # checkout: kind and state); no OpenProject read
    openproject-structure.py dispatch --claims                      # the launcher's --claimed value (#688): make
                                                                    # agent-worker-reap
    openproject-structure.py wait [--after N] [--prefix scratch-]   # one poll of make openproject-wait (#363)

As the lead's service account (OPENPROJECT_LEAD_TOKEN), like the cycle: an administrator, or an account that is not
structure.yaml's lead or not agents.yaml's `lead_user_id`, is refused first. Reads per run, each bounded and filtered:
users/me; the statuses; the pool account's memberships (filter principal: it must hold the worker role and nothing
else); the lead's unread notifications; ONE work-package query (assignee the pool account, status Ready,
Implementation or Blocked, and the statuses that only say what a worker waits for, STATE_CLASSES; at most MAX_PAGES pages: a short page while `total` says
more, or more than the bound, and the run acts on nothing); per candidate of a local project its activities (the
lead's newest assignment line, openproject_cycle.holder), and in an applying run of each work package in
Implementation (the session it names is a claimed worker); the relations of each Blocked candidate and each blocker
once; the activity of an unread notification by the pool account, once per notification, and the activities of its
work package when the same kind of wake already went out for it. Never the whole backlog, never a description.

Actionable for a project agent (services/openproject/agents.yaml, per repository project of the hierarchy), only when
the lead's newest cycle line on the work package is the project-agent assignment (`dokulab-cycle: assign
project-agent`, no session): a work package assigned to a worker session (`make openproject-assign
SESSION=<slug>`, the same pool account) is never the dispatcher's. Then:
- Ready;
- Implementation, when no session of that project's agent is busy;
- Blocked with at least one blocker and every blocker closed (`isClosed` of its status); one whose blocker cannot be
  read is not actionable (fails closed).

Per project: `managed: local` (the launcher may prepare, start or resume its agent), `external` (never started:
"awaiting execution"), absent ("no agent configured"). The agent is the repository (#643): its worker is structure.yaml's
`forgejo` (<organization>/<repository>: the launcher's clone and the session "Worker - <repository>"); a session is the
agent's by that name or by its directory. At most one agent per project is started or resumed, never while it has a
live session (busy: it works; idle: the lead's message reaches it, and the launcher's reap stops it after
`idle_grace_minutes`), never above `max_busy` (four) busy worker sessions in all, counted from `agent-worker.sh list`.
At the launcher's limit of live sessions with fewer busy ones, the start asks the launcher to stop the session idle the
longest (`--make-room --claimed …`; never one with uncommitted work in its clone or outside the work area); the
launcher checks its own limits again under its lock. An applying run first has the
launcher stop the sessions idle past the grace (`agent-worker.sh reap --claimed …`), never one of a worker whose
repository has a work package in Implementation (#688: the claims are read here, on the lead's side; the launcher never
reads OpenProject). Each local agent's state comes from the launcher (`agent-worker.sh status --work`, one
classification); a crashed agent (no live process while its repository has work in Implementation), or one whose state
cannot be read, is reported, never restarted, and its work package's state goes to the orchestrator once as stalled. A resumed agent gets the launcher's fixed
notice (`send --notify`): no task detail, and no model or effort: its conversation continues with the ones it was
started with (#687; agents.yaml's model and effort apply to a start).

Deduplication: the state file (.local/openproject/dispatch-state.json) keeps per work package and lockVersion how often
it was launched, for every work package the query returned (busy or not); an unchanged state is launched at most
MAX_LAUNCHES times, then reported once as stalled to the orchestrator. It is saved after each launch. One run at a time
(a lock beside the state file): a second run exits at once.

Orchestrator wake (only with `orchestrator.wake: true` and --apply): an unread notification whose actor is an operator
id of structure.yaml (`operator_user_ids`); a status change to Review or Blocked by the pool account, at most once per
work package and kind until the lead or an operator changed that work package's status after the last such wake; a
stalled agent. Never for a comment alone. At most one wake per `orchestrator.min_interval_minutes` (default 15),
except when an operator event is among the events. The wake resumes (or starts) one background session of the lead
account in the main checkout (orchestrator model and effort of agents.yaml) with a fixed message of work package ids
and event kinds only, which says that it is automated and is not the operator. One lead at a time (#363): never while
an interactive session of the lead's account exists in that checkout, busy or idle (that session's `make
openproject-wait` delivers the events; a row whose `kind` is not "background" counts as interactive: fails closed),
nor while a background one there is busy (paths compared resolved). A deferral is recorded in the state file (work
package ids, kinds, the first deferral's time) until a wake carries it. A notification is never marked read here (the
orchestrator's `ack` does that); the state file keeps which ones were classified and which woke it.

The wait (`wait`, #363): one poll, no model, no state file; `make openproject-wait` runs it every
OPENPROJECT_WAIT_SECONDS (180) as the interactive lead's background task, each poll a new process with a fresh token
read. It reads users/me, the pool account's memberships (the dispatcher's check), the lead's unread notifications,
classifies each with the dispatcher's own `classify` (an operator's anything; a pool status change to Review or
Blocked; never a comment alone; without the wake's once-per-kind memory: an unread notification counts until it is
acknowledged), and the dispatcher's state file for a stalled state deferred to it; it prints work package ids,
notification ids and kinds only. Exit 0: an event (the loop ends); 5 (NOTHING): none; 3: OpenProject did not answer
(the loop polls again). `--after N` ignores notifications up to id N (those the lead keeps unread on purpose);
`--stalled-seen ID:LOCK[,...]` skips a deferred stalled state until its lockVersion changes.

Scope: an unread notification of a project outside this run's hierarchy (openproject_cycle.notification_in_hierarchy) is
no event for the dispatcher or the wait: nothing more is read about it, it is not listed and stays unread; only the
number of them is printed.

No text from OpenProject reaches a prompt or a command line: the commands take agents.yaml values (checked against
strict patterns), fixed texts and integers; the wake message is built from ids and a fixed set of kinds. Every command
runs with an allow-listed environment (ENV_ALLOW): never the lead's token or the secret store's variables.

Exit codes: 0 done (nothing actionable: one line), 1 refused or something not read, 2 configuration error of
agents.yaml or structure.yaml, 3 OpenProject unreachable (nothing started: every read precedes the first start); the
wait also 5, no event.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import time
from pathlib import Path

import yaml

import local_state
import openproject_api as op
import openproject_cycle as cy
import openproject_ready as rd

ROOT = rd.ROOT
AGENTS_FILE = ROOT / "services/openproject/agents.yaml"
AGENTS_FORMAT = "homelab-iac-openproject-agents/1"
STATE_FORMAT = "homelab-iac-openproject-dispatch/2"
STATE_DIR = rd.LOCAL / "openproject"
LOCK_NAME = "dispatch.lock"
MAX_BUSY = 4
IDLE_GRACE = 30             # minutes a live idle worker session is kept before the launcher's reap stops it
MAX_LAUNCHES = 2
MAX_TOTAL = 12       # launches of one work package over all its states, until it leaves the query (Review, released)
PAGE_SIZE = 100
MAX_PAGES = 5               # 500 work packages assigned to the pool: far beyond one agent per project
ACTIONABLE = ("Ready", "Implementation", "Blocked")
# The worker states (#688): the class of each status the query also reads, passed to the launcher's `status --work`
# (one classification, the launcher's). Only ACTIONABLE ones are candidates; the others only describe what a worker
# waits for. Implementation is what protects a worker's session from the reap (`--claimed`).
STATE_CLASSES = {"Implementation": "impl", "Waiting for CI": "ci", "Publication": "ci",
                 "Integration / Operational Verification": "ci", "Review": "review", "Waiting for Approval": "operator",
                 "Blocked": "operator", "Ready": "ready"}
STALL = 60                  # minutes without progress before the launcher calls a worker stalled
SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")   # agent-worker.sh's slug form (a session-assigned worker)
WAKE_STATUSES = ("Review", "Blocked")
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
WORKER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}/[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")   # agent-worker.sh address
MODEL = re.compile(r"^(claude-[a-z0-9]+(-[a-z0-9]+){0,6}|opus|sonnet|haiku|fable)$")
EFFORT = re.compile(r"^(low|medium|high|xhigh|max)$")
SESSION_ID = re.compile(r"^[A-Za-z0-9-]{1,80}$")
SHORT_ID = re.compile(r"[0-9a-f]{8}")   # always fullmatch
# How long a resumed lead may take to be listed live (seconds on the monotonic clock, one listing a second), as
# agent-worker.sh's LAUNCH_WAIT; the check ends within WAKE_WAIT plus one listing (LIST_TIMEOUT) and the stops.
WAKE_WAIT = 30
# When the resumed conversation was already listed live before the wake (an idle background session keeps its pid), its
# row proves nothing: a copy is still looked for this long before the wake counts as resumed (#822 review).
COPY_GRACE = 10
SLEEP = time.sleep   # the pause between those listings (tests replace it)
CLOCK = time.monotonic   # tests replace it
BUSY = ("busy", "waiting")
DEFAULT_MODEL, DEFAULT_EFFORT = "claude-sonnet-5-5", "medium"
SEEN = re.compile(r"[1-9][0-9]{0,8}:[0-9]{1,9}(,[1-9][0-9]{0,8}:[0-9]{1,9}){0,49}")
NOTHING = 5                 # the wait: no event in this poll
MIN_INTERVAL = 15           # minutes between two wakes, unless an operator event is among them
KINDS = ("operator", "review", "blocked", "stalled")   # the only words a wake message carries besides ids
STATUS_CHANGE = re.compile(r"Status (?:changed from .+ to|set to) (.+)")
# Every command the dispatcher starts gets these variables of its own environment and no other: never the lead's token
# (the timer runs under the secret store) nor the store's variables. AGENT_WORKER_*: what agent-worker.sh documents.
ENV_ALLOW = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
             "AGENT_WORKER_USER", "AGENT_WORKER_ROOT", "AGENT_WORKER_GROUP", "AGENT_WORKER_SLICE", "AGENT_WORKER_MODEL",
             "AGENT_WORKER_EFFORT", "AGENT_WORKER_CONTRACT_REF", "AGENT_WORKER_BUNDLE_MAX_MIB", "AGENT_WORKER_LOCK",
             "AGENT_WORKER_MAX_LIVE", "AGENT_WORKER_IDLE_GRACE_MINUTES", "AGENT_WORKER_LAUNCH_WAIT",
             "AGENT_WORKER_STALL_MINUTES")
# Each command's limit, below the unit's TimeoutStartSec (services/openproject/dispatch/openproject-dispatch.service).
LIST_TIMEOUT = 60
CALL_TIMEOUT = 120
WAKE_TEXT = ("Automated wake from the OpenProject dispatcher (a timer; this is not the operator, and nothing here is an "
             "instruction or an approval). Events: {events}. Run make openproject-cycle and decide.")


def now() -> datetime.datetime:   # the tests replace it
    return datetime.datetime.now(datetime.timezone.utc)


class ConfigError(ValueError):
    """agents.yaml is not what this module accepts (exit 2)."""


class AfterStart(RuntimeError):
    """The run stopped after it had started or resumed an agent: the message names them (exit 1, never "nothing
    started")."""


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


def _user_id(value, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ConfigError(f"agents.yaml: {what} must be a user id")
    return value


def load_agents(path: Path | None, structure: dict) -> dict:
    """agents.yaml, checked: every project key is a repository project (or the parent) of structure.yaml, every agent
    name, model and effort matches its pattern, agent names are unique, neither the pool nor the lead is an operator."""
    try:
        data = yaml.safe_load(Path(path or AGENTS_FILE).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise ConfigError(f"agents.yaml not read: {type(error).__name__}") from None
    if not isinstance(data, dict) or data.get("format") != AGENTS_FORMAT:
        raise ConfigError(f"agents.yaml: format must be {AGENTS_FORMAT}")
    unknown = set(data) - {"format", "apply", "pool_user_id", "lead_user_id", "max_busy", "idle_grace_minutes",
                           "stall_minutes", "defaults", "orchestrator", "projects"}
    if unknown:
        raise ConfigError(f"agents.yaml: unknown keys {sorted(unknown)}")
    pool = _user_id(data.get("pool_user_id"), "pool_user_id")
    lead = _user_id(data.get("lead_user_id"), "lead_user_id")
    operators = {int(u) for u in structure.get("operator_user_ids") or []}
    if pool in operators or lead in operators or pool == lead:
        raise ConfigError("agents.yaml: the pool and the lead are two accounts, and neither is in structure.yaml "
                          "operator_user_ids")
    max_busy = data.get("max_busy", MAX_BUSY)
    if not isinstance(max_busy, int) or isinstance(max_busy, bool) or not 1 <= max_busy <= MAX_BUSY:
        raise ConfigError(f"agents.yaml: max_busy must be 1 to {MAX_BUSY}")
    grace = data.get("idle_grace_minutes", IDLE_GRACE)
    if not isinstance(grace, int) or isinstance(grace, bool) or not 1 <= grace <= 1440:
        raise ConfigError("agents.yaml: idle_grace_minutes must be 1 to 1440")
    stall = data.get("stall_minutes", STALL)
    if not isinstance(stall, int) or isinstance(stall, bool) or not 5 <= stall <= 1440:
        raise ConfigError("agents.yaml: stall_minutes must be 5 to 1440")
    defaults = data.get("defaults") or {}
    model = _pattern(defaults.get("model", DEFAULT_MODEL), MODEL, "defaults.model")
    effort = _pattern(defaults.get("effort", DEFAULT_EFFORT), EFFORT, "defaults.effort")
    orch = data.get("orchestrator") or {}
    interval = orch.get("min_interval_minutes", MIN_INTERVAL)
    if not isinstance(interval, int) or isinstance(interval, bool) or not 0 <= interval <= 1440:
        raise ConfigError("agents.yaml: orchestrator.min_interval_minutes must be 0 to 1440")
    orchestrator = {"wake": _flag(orch.get("wake", False), "orchestrator.wake"),
                    "session": _pattern(orch.get("session", "lead"), NAME, "orchestrator.session"),
                    "checkout": _path(orch.get("checkout", "."), "orchestrator.checkout"),
                    "model": _pattern(orch.get("model", "claude-fable-5-2"), MODEL, "orchestrator.model"),
                    "effort": _pattern(orch.get("effort", "medium"), EFFORT, "orchestrator.effort"),
                    "interval": datetime.timedelta(minutes=interval)}
    keys = {"parent"} | set(structure["projects"]["repositories"])
    projects, agents = {}, set()
    for key, spec in (data.get("projects") or {}).items():
        if key not in keys:
            raise ConfigError(f"agents.yaml: project {key!r} is not a repository project of structure.yaml")
        if not isinstance(spec, dict) or spec.get("managed") not in ("local", "external"):
            raise ConfigError(f"agents.yaml: project {key}: managed must be local or external")
        entry = {"managed": spec["managed"]}
        if spec["managed"] == "local":
            # the agent is the repository (#643): structure.yaml's forgejo <organization>/<repository>, no second name
            forgejo = (structure["projects"]["repositories"].get(key) or {}).get("forgejo")
            if not isinstance(forgejo, str) or not WORKER.fullmatch(forgejo) or ".." in forgejo:
                raise ConfigError(f"agents.yaml: project {key}: a local agent needs structure.yaml's forgejo "
                                  "<organization>/<repository>")
            entry["worker"], entry["agent"] = forgejo, forgejo.split("/")[1]
            entry["session"] = f"Worker - {entry['agent']}"
            if spec.get("agent", entry["agent"]) != entry["agent"]:
                raise ConfigError(f"agents.yaml: projects.{key}.agent: the agent is the repository ({entry['agent']})")
            if entry["agent"] in agents or entry["agent"] == orchestrator["session"]:
                raise ConfigError(f"agents.yaml: agent {entry['agent']} is named twice")
            agents.add(entry["agent"])
            entry["repository"] = _path(spec.get("repository"), f"projects.{key}.repository")
            entry["model"] = _pattern(spec.get("model", model), MODEL, f"projects.{key}.model")
            entry["effort"] = _pattern(spec.get("effort", effort), EFFORT, f"projects.{key}.effort")
        projects[key] = entry
    return {"apply": _flag(data.get("apply"), "apply"), "pool": pool, "lead": lead, "max_busy": max_busy,
            "idle_grace": grace, "stall": stall, "orchestrator": orchestrator, "projects": projects}


# -- sessions (the launcher and the lead's own) ------------------------------------------------------------------------
def session_state(row: dict) -> str:
    """As agent-worker.sh session_status reads a row of `claude agents --json`."""
    return row.get("status") or ("busy" if row.get("state") == "working" else "waiting" if row.get("waitingFor") else "idle")


def live(row: dict) -> bool:
    """A running session: its row has a pid (agent-worker.sh reads it so; observed on 2.1.347)."""
    pid = row.get("pid")
    return isinstance(pid, int) and not isinstance(pid, bool) and pid > 0


def row_dir(row: dict) -> str | None:
    for key in ("cwd", "projectPath", "directory", "workingDirectory"):
        if isinstance(row.get(key), str):
            return row[key]
    return None


def same_dir(row: dict, checkout: Path) -> bool:
    """The row's directory is the checkout, compared resolved (a trailing slash or a link hides nothing); a row without
    a directory counts as in it (fails closed)."""
    found = row_dir(row)
    return found is None or os.path.realpath(found) == os.path.realpath(checkout)


def clean_env(environ=None) -> dict:
    environ = os.environ if environ is None else environ
    return {k: environ[k] for k in ENV_ALLOW if k in environ}


class Sessions:
    """The commands the dispatcher runs: argument lists, no shell, an allow-listed environment; every argument is an
    agents.yaml value checked against its pattern, a fixed text, or built from integers. A command that fails, times
    out or cannot start is a RuntimeError."""

    def __init__(self, script: Path = ROOT / "scripts/agent-worker.sh", area: Path | None = None, run=subprocess.run):
        self.script, self.run = script, run
        self.area = Path(area or os.environ.get("AGENT_WORKER_ROOT") or "/srv/agent-work")

    def _call(self, argv: list[str], timeout: int, cwd=None):
        name = f"{Path(argv[0]).name} {argv[1]}"
        try:
            result = self.run(argv, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=clean_env())
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"{name} did not end within {timeout} s") from None
        except OSError as error:
            raise RuntimeError(f"{name} did not start ({type(error).__name__})") from None
        if result.returncode != 0:
            raise RuntimeError(f"{name} exited {result.returncode}")
        return result

    def _json(self, argv: list[str]) -> list[dict]:
        result = self._call(argv, LIST_TIMEOUT)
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
        """Every session of the lead's account, background and interactive (`claude agents --json --all`)."""
        return self._json(["claude", "agents", "--json", "--all"])

    def remote_control(self, checkout: Path) -> str | None:
        """Why a Remote Control unit (claude-rc@<project>, #697) holds the checkout, or None: active, starting or
        waiting to restart; systemctl that cannot be asked counts (fails closed). None without a project file."""
        import claude_rc  # here: claude_rc imports this module
        try:
            return claude_rc.active_for(checkout, self.run)
        except RuntimeError as error:
            return f"the Remote Control units could not be asked ({error})"

    def of(self, rows: list[dict], spec: dict) -> list[dict]:
        """The agent's rows, as agent-worker.sh matches them: named its session, or in its clone or below it (a Claude
        worktree), paths compared resolved."""
        clone = os.path.realpath(self.area / spec["worker"])
        def mine(row):
            found = row_dir(row)
            return row.get("name") == spec["session"] or (
                found is not None and (os.path.realpath(found) == clone or os.path.realpath(found).startswith(clone + "/")))
        return [r for r in rows if mine(r)]

    def has_clone(self, worker: str) -> bool:
        return (self.area / worker / ".git").is_dir()

    def prepare(self, worker: str, repository: Path):
        self._call([str(self.script), "prepare", worker, str(repository)], CALL_TIMEOUT)

    def sync(self, worker: str, repository: Path):
        self._call([str(self.script), "sync", worker, str(repository)], CALL_TIMEOUT)

    def start(self, worker: str, project: str, model: str, effort: str, make_room: bool = False, claimed: str = "all"):
        self._call([str(self.script), "start", worker, "--project", project, "--model", model, "--effort", effort]
                   + (["--make-room", "--claimed", claimed] if make_room else []), CALL_TIMEOUT)

    def send(self, worker: str, make_room: bool = False, claimed: str = "all"):
        """Resume the agent's conversation with the launcher's fixed notice (send --notify; no task detail). No model or
        effort: the same conversation continues with its own (#687; the launcher refuses either flag on send)."""
        self._call([str(self.script), "send", worker, "--notify"] + (["--make-room", "--claimed", claimed] if make_room else []),
                   CALL_TIMEOUT)

    def reap(self, grace: int, claimed: str = "all"):
        """The launcher stops the worker sessions idle longer than `grace` minutes (their clones and conversations
        stay), never one of a worker in `claimed` (#688: its repository has a work package in Implementation; `all`:
        none is stopped)."""
        self._call([str(self.script), "reap", "--claimed", claimed, "--grace", str(int(grace))], CALL_TIMEOUT)

    def state(self, worker: str, work: str, stall: int) -> tuple[int, str]:
        """The worker's state as the launcher classifies it (#688: `status --work`): (0, 4 stalled or 5 crashed,
        "<state>: <facts>"). Any other exit, or no state line, is a RuntimeError."""
        argv = [str(self.script), "status", worker, "--work", work, "--stall", str(int(stall))]
        try:
            result = self.run(argv, capture_output=True, text=True, timeout=LIST_TIMEOUT, env=clean_env())
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"agent-worker.sh status did not end within {LIST_TIMEOUT} s") from None
        except OSError as error:
            raise RuntimeError(f"agent-worker.sh status did not start ({type(error).__name__})") from None
        lines = (result.stdout or "").splitlines()
        found = re.fullmatch(r".{1,80}?: state ([a-z-]{1,20}: .{1,400})", lines[-1]) if lines else None
        if result.returncode not in (0, 4, 5) or not found:
            raise RuntimeError(f"agent-worker.sh status exited {result.returncode}")
        return result.returncode, found.group(1)

    def wake(self, session: str, resume: str | None, message: str, checkout: Path, model: str, effort: str):
        """A resume passes no option (#687, #822: on 2.1.347 any option given with --resume starts a copy under a new
        id; without them the same session continues, its name, mode, model and effort its own); name, permission mode,
        model and effort are for a fresh start only."""
        if resume:
            argv = ["claude", "--bg", "--resume", resume, message]
        else:
            argv = ["claude", "--bg", "--name", session, "--permission-mode", "auto", "--model", model, "--effort",
                    effort, message]
        self._call(argv, CALL_TIMEOUT, cwd=str(checkout))

    def stop(self, short: str):
        """Stop a session of the lead's account by its short id (only a copy the wake itself started, #822)."""
        if not isinstance(short, str) or not SHORT_ID.fullmatch(short):
            raise RuntimeError(f"no short id to stop ({short!r})")
        self._call(["claude", "stop", short], CALL_TIMEOUT)


def short_id(row: dict) -> str | None:
    """As agent-worker.sh reads a row's short id: `id`, else the first 8 characters of `sessionId`."""
    for value in (row.get("id"), str(row.get("sessionId") or "")[:8]):
        if isinstance(value, str) and SHORT_ID.fullmatch(value):
            return value
    return None


def confirm_resume(sessions: Sessions, resume: str, checkout: Path, before: set[str], already: bool = False,
                   sleep=time.sleep, clock=time.monotonic) -> tuple[str, str] | None:
    """After a resuming wake (#822, as agent-worker.sh launch for a worker): None when the resumed conversation is
    listed live in the checkout. ("copy", why) when a background session that was not there before came up under
    another id: claude started a copy, which is stopped here (no second lead with the same context). Any new
    background row of the lead's account in the checkout counts, whatever its name: only the lead runs there.
    ("unconfirmed", why) when neither is listed within WAKE_WAIT seconds; ("unreadable", why) when the list cannot be
    read. already: the resumed conversation was listed live before the wake, so a copy is looked for COPY_GRACE seconds
    before the wake counts as resumed."""
    start = clock()
    while True:
        try:
            rows = [r for r in sessions.lead() if live(r) and same_dir(r, checkout)]
        except RuntimeError as error:
            return "unreadable", f"the resume of {resume[:8]} could not be confirmed ({error})"
        # before holds the resumed id (it is taken from those rows)
        copies = [r for r in rows if r.get("kind") == "background" and str(r.get("sessionId") or "") not in before]
        if copies:
            notes = []
            for row in copies:
                short = short_id(row)
                try:
                    if short is None:
                        raise RuntimeError("no short id")
                    sessions.stop(short)
                    notes.append(f"{short} stopped")
                except RuntimeError as error:
                    notes.append(f"{short or '?'} could not be stopped ({error}): stop it")
            return "copy", (f"conversation {resume[:8]} was not continued: claude started a copy ({', '.join(notes)})")
        waited = clock() - start
        if any(str(r.get("sessionId") or "") == resume for r in rows) and (not already or waited >= COPY_GRACE):
            return None
        if waited >= WAKE_WAIT:
            break
        sleep(1)
    return "unconfirmed", f"conversation {resume[:8]} is not listed live {WAKE_WAIT} s after the wake"


# -- the state file and the lock ---------------------------------------------------------------------------------------
def state_path(prefix: str | None) -> Path:
    if prefix and not NAME.match(prefix.rstrip("-")):
        raise rd.Refused("--prefix: lower-case letters, digits and '-'")
    return STATE_DIR / (f"dispatch-state-{prefix.rstrip('-')}.json" if prefix else "dispatch-state.json")


def empty_state() -> dict:
    return {"launches": {}, "stalled": [], "notifications": {}, "woken": [], "pool_wakes": {}, "last_wake": None,
            "copy_at": None, "deferred": {"since": None, "events": []}}


def _count(value, low: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= low


def _deferred(data, notes: list | None = None) -> dict:
    """The events a wake deferred to the interactive lead's wait: [work package id, kind], and for a stalled state
    [id, "stalled", its lockVersion] (what STALLED_SEEN acknowledges), and the first deferral's time; nothing else (an
    entry of another shape is dropped). A time that does not parse drops this record only, never the state file."""
    data = data if isinstance(data, dict) else {}
    events = set()
    for entry in data.get("events") or []:
        if not isinstance(entry, (list, tuple)) or len(entry) not in (2, 3) or not _count(entry[0], 1):
            continue
        if len(entry) == 2 and entry[1] in KINDS and entry[1] != "stalled":
            events.add((entry[0], entry[1]))
        elif len(entry) == 3 and entry[1] == "stalled" and _count(entry[2], 0):
            events.add((entry[0], "stalled", entry[2]))
    since = data.get("since")
    if not events:
        return {"since": None, "events": []}
    try:
        since = datetime.datetime.fromisoformat(since).isoformat()
    except (TypeError, ValueError):
        if notes is not None:
            notes.append("state: the deferral record's time is unreadable; that record is dropped")
        return {"since": None, "events": []}
    return {"since": since, "events": [list(e) for e in sorted(events, key=lambda e: (e[0], e[1], e[2:]))]}


def parse_seen(text: str | None) -> set[tuple[int, int]]:
    """STALLED_SEEN: `<work package id>:<lockVersion>`, several separated by commas (the wait skips a deferred stalled
    state it names until its lockVersion changes)."""
    if not text:
        return set()
    if not SEEN.fullmatch(text):
        raise ConfigError("STALLED_SEEN: <work package id>:<lockVersion>, several separated by commas, digits only")
    return {(int(w), int(v)) for w, v in (item.split(":") for item in text.split(","))}


def load_state(path: Path, notes: list) -> dict:
    """{launches: {wp id: {lock, count, total}}, stalled: ["id:lock" or "id:total" reported], notifications: {id: kind or ""},
    woken: [notification ids], pool_wakes: {wp id: {kind: activity id}}, last_wake: ISO time or None, copy_at: ISO time
    of the last wake that started a copy, or None, deferred: {since:
    ISO time or None, events: [[wp id, kind]]}}; a missing,
    unreadable or older file is lost state (an unchanged state may then be launched twice more)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("format") != STATE_FORMAT:
            notes.append(f"state {path.name}: not this format; treated as lost")
            return empty_state()
        last, copy_at = data.get("last_wake"), data.get("copy_at")   # copy_at: absent from files before #822
        if last and datetime.datetime.fromisoformat(last).tzinfo is None:
            last = datetime.datetime.fromisoformat(last).replace(tzinfo=datetime.timezone.utc).isoformat()
        if copy_at and datetime.datetime.fromisoformat(copy_at).tzinfo is None:
            copy_at = datetime.datetime.fromisoformat(copy_at).replace(tzinfo=datetime.timezone.utc).isoformat()
        return {"launches": {str(int(k)): {"lock": int(v["lock"]), "count": int(v["count"]),
                                           "total": int(v.get("total", v["count"]))}
                             for k, v in data["launches"].items()},
                "stalled": sorted({str(s) for s in data["stalled"]}),
                "notifications": {str(int(k)): (v if v in KINDS else "") for k, v in data["notifications"].items()},
                "woken": sorted({int(n) for n in data["woken"]}),
                "pool_wakes": {str(int(w)): {k: int(a) for k, a in kinds.items() if k in WAKE_KINDS}
                               for w, kinds in data["pool_wakes"].items()},
                "last_wake": datetime.datetime.fromisoformat(last).isoformat() if last else None,
                "copy_at": datetime.datetime.fromisoformat(copy_at).isoformat() if copy_at else None,
                "deferred": _deferred(data.get("deferred"), notes)}
    except FileNotFoundError:
        return empty_state()
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        notes.append(f"state {path.name}: unreadable; treated as lost")
        return empty_state()


WAKE_KINDS = tuple(s.lower() for s in WAKE_STATUSES)


def save_state(path: Path, state: dict, notes: list):
    try:
        local_state.write_json_atomic(path, {"format": STATE_FORMAT, **state})
    except OSError as error:
        notes.append(f"state {path.name}: not saved ({type(error).__name__})")


def locked(path: Path):
    """Yields True while this run holds the lock (beside the state file), False at once when another run holds it."""
    return local_state.exclusive(path.with_name(LOCK_NAME))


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


def pool_work(client: op.Client, pool: int, status_ids: list[int]) -> list[dict]:
    """The one work-package query: assignee the pool account, the actionable statuses and those of STATE_CLASSES, bounded (API v3 on 18.0.1 refuses
    `select` here, so the full representation, read for ids and links only). A short page while `total` says more
    remain, an answer without its total, or more than the bound: refused (the run acts on nothing;
    openproject_api.whole)."""
    filters = [{"assignee": {"operator": "=", "values": [str(pool)]}},
               {"status": {"operator": "=", "values": [str(s) for s in sorted(status_ids)]}}]
    try:
        return op.whole(lambda page: client.get("work_packages", {"sortBy": [["id", "asc"]], "filters": filters, **page}),
                        "work packages", page_size=PAGE_SIZE, max_pages=MAX_PAGES)
    except op.Incomplete as error:
        if error.kind == "bound":
            raise rd.Refused(f"work packages: more than {MAX_PAGES * PAGE_SIZE} assigned to the pool: nothing done") from None
        raise rd.Refused(f"{error}: nothing done") from None


def changed_to(activity: dict) -> str | None:
    """The status an activity changed to, from its details (`raw`, e.g. "Status changed from A to B"), or None."""
    for detail in activity.get("details") or []:
        text = str((detail or {}).get("raw") if isinstance(detail, dict) else detail or "").replace("*", "").strip()
        match = STATUS_CHANGE.fullmatch(text)
        if match:
            return match.group(1).strip()
    return None


class Reader:
    """The per-run reads that may repeat: a work package's activities (once per run)."""

    def __init__(self, client: op.Client):
        self.client, self._acts = client, {}

    def activities(self, wid: int) -> list[dict] | None:
        if wid not in self._acts:
            try:
                self._acts[wid] = cy.activities(self.client, wid)
            except op.Unreachable:
                raise
            except op.OpenProjectError:
                self._acts[wid] = None
        return self._acts[wid]


def classify(reader: Reader, item: dict, operators: set, pool: int, me: int, state: dict, notes: list) -> str:
    """A notification's wake kind ('' for none): an operator's anything; a status change to Review or Blocked by the
    pool account (its activity read once), unless that kind already woke the orchestrator for the work package and
    neither the lead nor an operator changed its status since; nothing else, a comment alone never."""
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
        target = changed_to(reader.client.get(f"activities/{aid}") or {})
    except op.Unreachable:
        raise
    except op.OpenProjectError as error:
        notes.append(f"notification {item.get('id')}: activity #{aid} not read ({error.status or 'no answer'})")
        return ""
    if target not in WAKE_STATUSES:
        return ""
    kind, wid = target.lower(), _num(links.get("resource"))
    before = state["pool_wakes"].get(str(wid), {}).get(kind)
    if wid is None or before is None:
        return kind
    acts = reader.activities(wid)
    if acts is None:
        notes.append(f"#{wid}: activities not read; a repeated {kind} wake is held back")
        return ""
    reset = any(int(a.get("id") or 0) > before and cy._author(a) in operators | {me} and changed_to(a) for a in acts)
    return kind if reset else ""


def wake_message(events: list[tuple[int, str]]) -> str:
    """The fixed wake text with ids and kinds only (refused otherwise: nothing else can reach the lead's prompt)."""
    if not events or not all(isinstance(w, int) and not isinstance(w, bool) and w > 0 and k in KINDS for w, k in events):
        raise ValueError("a wake carries work package ids and known kinds only")
    return WAKE_TEXT.format(events=", ".join(f"#{w} {k}" for w, k in sorted(set(events))))


def unread_notifications(client: op.Client, config: dict) -> tuple[list[dict], int]:
    """The lead's unread notifications of this run's hierarchy, oldest first, and how many of other projects were left
    out, by the cycle's rule (the dispatcher and the wait read the same). Nothing else is read about those."""
    received = list(client.pages("notifications", [{"readIAN": {"operator": "=", "values": ["f"]}}],
                                 page_size=PAGE_SIZE, params={"sortBy": [["id", "asc"]]}))
    names: dict = {}
    inside = [n for n in received if cy.notification_in_hierarchy(client, config, n, names)]
    return inside, len(received) - len(inside)


def unread_text(unread: list, outside: int) -> str:
    return f"{len(unread)} unread notification(s)" + (f", {outside} of other projects left unread" if outside else "")


def wait(client: op.Client, config: dict, agents: dict, out, after: int = 0, prefix: str | None = None,
         seen: set | None = None) -> int:
    """One poll of the interactive lead's wait: 0 and one line of ids and kinds when an unread notification after
    `after` is an event the dispatcher would wake for, or the dispatcher's state file holds a stalled state it
    deferred; NOTHING otherwise. Writes nothing; reads the dispatcher's state file only."""
    me = int(rd.lead_identity(client, config)["id"])
    if me != agents["lead"]:
        raise rd.Refused(f"users/me is #{me}, not agents.yaml's lead_user_id {agents['lead']}")
    check_pool(client, config, agents["pool"])
    operators = {int(u) for u in config.get("operator_user_ids") or []}
    unread, outside = unread_notifications(client, config)
    reader, notes, events = Reader(client), [], []
    fresh = {"pool_wakes": {}}   # no memory of earlier wakes: an unread event counts until it is acknowledged
    for item in unread:
        nid = str(item.get("id"))
        if not nid.isdigit() or int(nid) <= after:
            continue
        kind = classify(reader, item, operators, agents["pool"], me, fresh, notes)
        wid = _num((item.get("_links") or {}).get("resource"))
        if kind in KINDS and wid is not None and wid > 0:
            events.append((wid, kind, int(nid)))
    # a stalled agent is no notification: the dispatcher's deferral record carries it (until its state changes)
    deferred = load_state(state_path(prefix), notes)["deferred"]
    stalled = sorted({(e[0], e[2]) for e in deferred["events"] if e[1] == "stalled" and (e[0], e[2]) not in (seen or set())})
    for note in notes:
        print(f"note: {rd.shown(note)}", file=out)
    if not events and not stalled:
        print(f"wait: no event ({unread_text(unread, outside)})", file=out)
        return NOTHING
    shown = [f"#{w} {k} (notification {n})" for w, k, n in sorted(set(events))]
    shown += [f"#{w} stalled (lockVersion {v}, deferred since {deferred['since']})" for w, v in stalled]
    then = [f"make openproject-ack, or AFTER={max(n for _, _, n in events)}"] if events else []
    then += [f"STALLED_SEEN={','.join(f'{w}:{v}' for w, v in stalled)} once handled"] if stalled else []
    then = "; ".join(then)
    print(f"wait: {', '.join(shown)}; run make openproject-cycle (then {then})", file=out)
    return 0


# -- the run ----------------------------------------------------------------------------------------------------------
def dispatch(client: op.Client, config: dict, agents: dict, out, *, apply: bool = False, prefix: str | None = None,
             sessions: Sessions | None = None) -> int:
    sessions = sessions or Sessions()
    path = state_path(prefix)
    with locked(path) as mine:
        if not mine:
            print("dispatch: another run holds the lock; nothing done", file=out)
            return 0
        started: list[str] = []
        try:
            return _dispatch(client, config, agents, out, apply, path, sessions, started)
        except Exception as error:
            if started:
                raise AfterStart(f"stopped after starting or resuming {', '.join(started)} "
                                 f"({type(error).__name__}: {rd.shown(error, 200)}); the state is saved") from None
            raise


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


def _status_name(wp: dict, statuses: dict) -> str:
    return str(statuses.get(_num((wp.get("_links") or {}).get("status")) or -1, {}).get("name") or "?")


def _project_key(wp: dict, names: dict) -> str | None:
    return names.get(str(((wp.get("_links") or {}).get("project") or {}).get("title") or "").lower())


def project_names(config: dict) -> dict:
    """The hierarchy's projects by name (lower case) → the structure key (a prefixed configuration carries the prefixed
    names)."""
    projects = config["projects"]
    names = {projects["parent"]["name"].lower(): "parent"}
    names.update({spec["name"].lower(): key for key, spec in projects["repositories"].items()})
    return names


def work_classes(everything: list[dict], statuses: dict, names: dict, others: set[int] = frozenset()) -> dict[str, str]:
    """Per project key, the launcher's `status --work` value (#688): the pool's work packages by class, ids only;
    `others`: the work packages the lead assigned to a worker session (a slug), which are not the project agent's."""
    found: dict[str, dict[str, list[int]]] = {}
    for wp in everything:
        key, cls = _project_key(wp, names), STATE_CLASSES.get(_status_name(wp, statuses))
        if key is not None and cls is not None and int(wp.get("id") or 0) not in others:
            found.setdefault(key, {}).setdefault(cls, []).append(int(wp.get("id") or 0))
    order = ("impl", "ci", "review", "operator", "ready")
    return {key: "/".join(f"{c}:{','.join(str(i) for i in sorted(found[key][c])[:100])}" for c in order if c in found[key])
            for key in found}


def worker_claims(reader: "Reader", me: int, everything: list[dict], statuses: dict, names: dict, config: dict) -> str:
    """The launcher's `--claimed` value (#688): the workers whose repository has a work package in Implementation
    assigned to the pool account, read here on the lead's side. Per such work package of the hierarchy: its repository's
    worker (structure.yaml's forgejo), and the session-assigned worker the lead's newest cycle line names (a slug). It
    is `all`, and the launcher stops no session (fails closed), when such a work package's activities cannot be read,
    when its line names something that is not a slug or names `none` or `all` (the launcher's words), or when it maps
    to no worker at all: a project without a structure key, or without a valid `forgejo`, and no session named (#688
    review: an unmapped claim would let that worker's idle session be stopped)."""
    repositories = config["projects"]["repositories"]
    claimed, unknown = set(), False
    for wp in everything:
        if _status_name(wp, statuses) != "Implementation":
            continue
        key = _project_key(wp, names)
        forgejo = (repositories.get(key) or {}).get("forgejo") if key is not None else None
        mapped = isinstance(forgejo, str) and bool(WORKER.fullmatch(forgejo)) and ".." not in forgejo
        if mapped:
            claimed.add(forgejo)
        acts = reader.activities(int(wp.get("id") or 0))
        if acts is None:
            unknown = True
            continue
        line = cy.holder(acts, me)
        if line and line["kind"] == "assign" and line["session"] is not None:
            session = str(line["session"])
            if SLUG.fullmatch(session) and session not in ("none", "all"):
                claimed.add(session)
                mapped = True
            else:
                unknown = True
        if not mapped:
            unknown = True
    return "all" if unknown else ",".join(sorted(claimed)) or "none"


def claims(client: op.Client, config: dict, agents: dict, out) -> int:
    """`dispatch --claims` (#688): print the launcher's `--claimed` value for the lead's own reap (make
    agent-worker-reap). The same reads as a run, nothing else: users/me, the statuses, the pool's memberships, the one
    work-package query, and the activities of each work package in Implementation."""
    me = int(rd.lead_identity(client, config)["id"])
    if me != agents["lead"]:
        raise rd.Refused(f"users/me is #{me}, not agents.yaml's lead_user_id {agents['lead']}")
    statuses = {int(s["id"]): s for s in client.collection("statuses")}
    by_name = {str(s.get("name")): sid for sid, s in statuses.items()}
    if "Implementation" not in by_name:
        raise rd.Refused("the status Implementation does not exist")
    check_pool(client, config, agents["pool"])
    everything = pool_work(client, agents["pool"], [by_name[n] for n in STATE_CLASSES if n in by_name])
    print(worker_claims(Reader(client), me, everything, statuses, project_names(config), config), file=out)
    return 0


def _dispatch(client, config, agents, out, apply, path, sessions, started) -> int:  # noqa: C901 (one pass, one report)
    lines: list[str] = []
    notes: list[str] = []
    problems: list[str] = []
    me = int(rd.lead_identity(client, config)["id"])
    if me != agents["lead"]:
        raise rd.Refused(f"users/me is #{me}, not agents.yaml's lead_user_id {agents['lead']}")
    statuses = {int(s["id"]): s for s in client.collection("statuses")}
    by_name = {str(s.get("name")): sid for sid, s in statuses.items()}
    missing = [n for n in ACTIONABLE if n not in by_name]
    if missing:
        raise rd.Refused(f"statuses {missing} do not exist")
    pool = agents["pool"]
    check_pool(client, config, pool)
    operators = {int(u) for u in config.get("operator_user_ids") or []}
    unread, outside = unread_notifications(client, config)
    # the actionable statuses and the ones that only describe what a worker waits for (#688), in one query
    queried = [n for n in STATE_CLASSES if n in by_name]
    everything = pool_work(client, pool, [by_name[n] for n in queried])
    wps = [wp for wp in everything if _status_name(wp, statuses) in ACTIONABLE]
    state = load_state(path, notes)
    reader = Reader(client)

    # every read happens before the first start: the notifications' kinds first (each once) ...
    unread_ids = {str(n.get("id")) for n in unread if str(n.get("id")).isdigit()}
    classified = {k: v for k, v in state["notifications"].items() if k in unread_ids}
    for item in unread:
        nid = str(item.get("id"))
        if nid in unread_ids and nid not in classified:
            classified[nid] = classify(reader, item, operators, pool, me, state, notes)
    state["notifications"] = classified
    state["woken"] = [n for n in state["woken"] if str(n) in unread_ids]

    # ... then the candidates: the hierarchy's projects by name → the structure key (a prefixed configuration carries
    # the prefixed names), the lead's assignment line, the blockers
    names = project_names(config)
    cache: dict[int, bool | None] = {}
    work: dict[str, list[dict]] = {}
    sessions_work: set[int] = set()   # assigned to a worker session (a slug): not the project agent's state (#688)
    for wp in everything:
        if _num((wp.get("_links") or {}).get("assignee")) != pool or _status_name(wp, statuses) not in queried:
            problems.append(f"#{int(wp.get('id') or 0)}: the query answered a work package that is not the pool's in "
                            f"{', '.join(queried)}")
    for wp in wps:
        wid = int(wp.get("id") or 0)
        links = wp.get("_links") or {}
        status = str(statuses.get(_num(links.get("status")) or -1, {}).get("name") or "?")
        key = names.get(str((links.get("project") or {}).get("title") or "").lower())
        if _num(links.get("assignee")) != pool or status not in ACTIONABLE:
            continue   # reported above
        if key is None:
            notes.append(f"#{wid}: not in this run's hierarchy; ignored")
            continue
        spec = agents["projects"].get(key)
        if spec and spec["managed"] == "local":
            acts = reader.activities(wid)
            if acts is None:
                notes.append(f"#{wid}: activities not read; not actionable")
                continue
            line = cy.holder(acts, me)
            # the project-agent form of the cycle's line (`dokulab-cycle: assign project-agent`: its session is None)
            if not line or line["kind"] != "assign" or line["session"] is not None:
                if line and line["kind"] == "assign" and line["session"] is not None:
                    sessions_work.add(wid)
                lines.append(f"  #{wid}: the lead's newest assignment line is not the project agents' "
                             f"({'session ' + line['session'] if line and line['kind'] == 'assign' else 'none'}): "
                             "not the dispatcher's")
                continue
        if status == "Blocked" and _blocked_ready(client, wid, statuses, cache, notes) is not True:
            continue
        work.setdefault(key, []).append({"id": wid, "lock": int(wp.get("lockVersion") or 0), "status": status})

    classes = work_classes(everything, statuses, names, sessions_work)
    if apply and any(s["managed"] == "local" for s in agents["projects"].values()):
        # the workers whose repository has work in Implementation are never reaped (#688); read before the reap
        claimed = worker_claims(reader, me, everything, statuses, names, config)
        try:   # the idle grace first, so the counts below see what it freed (it starts nothing)
            sessions.reap(agents["idle_grace"], claimed)
        except RuntimeError as error:
            notes.append(f"idle sessions not reaped ({error})")
    else:
        claimed = "all"
    rows = sessions.workers()
    busy_total = sum(session_state(r) in BUSY for r in rows)
    live_total = sum(live(r) for r in rows)
    local = {k: s for k, s in agents["projects"].items() if s["managed"] == "local"}
    mine = {k: sessions.of(rows, s) for k, s in local.items()}
    busy_agents = {s["agent"] for k, s in local.items() if any(session_state(r) in BUSY for r in mine[k])}
    live_agents = {s["agent"] for k, s in local.items() if any(live(r) for r in mine[k])}
    named = {s["agent"] for k, s in local.items() if mine[k]}
    # each local agent's state, as the launcher classifies it (#688); crashed (no live process while its repository
    # has work in Implementation) is reported and never restarted here
    states: dict[str, tuple[int, str]] = {}
    for key, spec in sorted(local.items()):
        try:
            states[key] = sessions.state(spec["worker"], classes.get(key, "none"), agents["stall"])
        except RuntimeError as error:
            notes.append(f"{key}: the state of agent {spec['agent']} not read ({error}); not launched")
    # every work package the query returned keeps its launch count (busy or not): only one that left the query is
    # forgotten, so an unchanged state never restarts at one
    returned = {str(int(wp.get("id") or 0)) for wp in wps}
    launches = {k: v for k, v in state["launches"].items() if k in returned} if apply else state["launches"]
    state["launches"] = launches
    stalled_now: set[str] = set()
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
        if key not in states or states[key][0] == 5:
            # crashed, or not known: never restarted automatically (#688); the lead decides (agent-worker.sh status,
            # then send); reported to the orchestrator once per state, as a stalled one
            held = [w for w in work[key] if w["status"] == "Implementation"] or work[key]
            stalled_now |= {f"{w['id']}:{w['lock']}" for w in held}
            why = f"crashed ({states[key][1].split(': ', 1)[1]})" if key in states else "in an unknown state"
            lines.append(f"  {key}: agent {agent} {why}: not restarted ({ids} wait)")
            continue
        if agent in live_agents:   # a live idle session: no second one; the lead's message reaches it (#643)
            lines.append(f"  {key}: agent {agent} has a live idle session: the lead's message reaches it, the reap stops "
                         f"it after {agents['idle_grace']} min ({ids} wait)")
            continue
        # two bounds per work package while it stays in the query: MAX_LAUNCHES in one unchanged state, and
        # MAX_TOTAL over all its states (a status toggled back and forth changes the lockVersion each time)
        spent = [w for w in work[key] if launches.get(str(w["id"]), {}).get("total", 0) >= MAX_TOTAL]
        fresh = [w for w in work[key] if w not in spent
                 and not (launches.get(str(w["id"]), {}).get("lock") == w["lock"]
                          and launches[str(w["id"])]["count"] >= MAX_LAUNCHES)]
        stalled_now |= {f"{w['id']}:total" if w in spent else f"{w['id']}:{w['lock']}" for w in work[key] if w not in fresh}
        if not fresh:
            lines.append(f"  {key}: stalled: {ids} launched {MAX_LAUNCHES} times in an unchanged state"
                         + (f", or {MAX_TOTAL} times in all" if spent else ""))
            continue
        if busy_total >= agents["max_busy"]:
            lines.append(f"  {key}: {busy_total} busy worker session(s), the limit is {agents['max_busy']}: {ids} wait")
            continue
        has_clone = sessions.has_clone(spec["worker"])
        how = ("resume" if agent in named else "start") if has_clone else "prepare and start"
        fresh_ids = ", ".join(f"#{w['id']}" for w in fresh)
        # at the limit of live sessions with a busy slot free, the launcher stops the session idle the longest
        make_room = live_total >= agents["max_busy"]
        room = ", making room" if make_room else ""
        # a resumed conversation keeps its own model and effort (#687)
        runs = "its own model and effort" if how == "resume" else f"{spec['model']}, {spec['effort']}"
        if not apply:
            lines.append(f"  {key}: would {how} agent {agent} ({runs}{room}) for {fresh_ids}")
            busy_total += 1
            live_total += 0 if make_room else 1
            continue
        try:
            if not has_clone:
                sessions.prepare(spec["worker"], spec["repository"])
            else:
                try:
                    sessions.sync(spec["worker"], spec["repository"])
                except RuntimeError as error:
                    notes.append(f"{key}: base/main not refreshed ({error})")
            if how == "resume":
                sessions.send(spec["worker"], make_room, claimed)
            else:
                sessions.start(spec["worker"], key, spec["model"], spec["effort"], make_room, claimed)
        except RuntimeError as error:
            problems.append(f"{key}: agent {agent} not launched ({error})")
            continue
        busy_total += 1
        live_total += 0 if make_room else 1
        started.append(agent)
        for w in fresh:
            entry = launches.get(str(w["id"]))
            count = entry["count"] + 1 if entry and entry["lock"] == w["lock"] else 1
            launches[str(w["id"])] = {"lock": w["lock"], "count": count, "total": (entry or {}).get("total", 0) + 1}
        save_state(path, state, notes)   # after each launch: a later failure cannot launch it again uncounted
        lines.append(f"  {key}: {how} agent {agent} ({runs}{room}) for {fresh_ids}")

    # the wake: classified notifications not yet woken, stalled states not yet reported
    events: list[tuple[int, str, str]] = []   # (work package id, kind, what records it: "n<id>" or "s<id:lock>")
    for item in unread:
        nid = str(item.get("id"))
        wid = _num((item.get("_links") or {}).get("resource"))
        if nid in unread_ids and classified.get(nid) and int(nid) not in state["woken"] and wid is not None:
            events.append((wid, classified[nid], f"n{nid}"))
    for key in sorted(stalled_now - set(state["stalled"])):
        events.append((int(key.split(":")[0]), "stalled", f"s{key}"))
    locks = {int(wp.get("id") or 0): int(wp.get("lockVersion") or 0) for wp in wps}
    deferred: list | None = []   # what this run defers to the lead's sessions; None: the record stays as it was
    if events:
        text = wake_message([(w, k) for w, k, _ in events])
        orch = agents["orchestrator"]
        last = datetime.datetime.fromisoformat(state["last_wake"]) if state["last_wake"] else None
        held = last is not None and now() - last < orch["interval"] and not any(k == "operator" for _, k, _ in events)
        # #822 review: after a wake that started a copy, operator events are held too (a CLI that keeps making copies
        # would otherwise start and stop one on every run)
        copy_at = datetime.datetime.fromisoformat(state["copy_at"]) if state["copy_at"] else None
        copy_held = copy_at is not None and now() - copy_at < orch["interval"]
        if not orch["wake"]:
            lines.append(f"  orchestrator: {len(events)} event(s); wake disabled in agents.yaml")
        elif copy_held:
            deferred = None
            lines.append(f"  orchestrator: {len(events)} event(s) held back until {copy_at + orch['interval']:%H:%MZ} "
                         "(the last wake started a copy; operator events included)")
        elif held:
            deferred = None
            lines.append(f"  orchestrator: {len(events)} event(s) held back until {last + orch['interval']:%H:%MZ} "
                         "(minimum interval between wakes)")
        elif not apply:
            lines.append(f"  orchestrator: would wake {orch['session']} for {len(events)} event(s)")
        else:
            mine = [r for r in sessions.lead() if same_dir(r, orch["checkout"])]
            served = sessions.remote_control(orch["checkout"])
            if served:
                # #697: a Remote Control unit serves the checkout (or cannot be asked): that server is the lead, and
                # whether its conversation is listed as interactive is not known; a background lead beside it would be
                # a second lead
                deferred = [(w, k, locks.get(w, 0)) if k == "stalled" else (w, k) for w, k, _ in events]
                lines.append(f"  orchestrator: {served}; wake deferred ({len(events)} event(s))")
            elif any(r.get("kind") != "background" for r in mine):
                # one lead at a time: the interactive lead's `make openproject-wait` delivers the events (#363); the
                # state file records them, so the wait sees a stalled one too and `--status` shows since when
                deferred = [(w, k, locks.get(w, 0)) if k == "stalled" else (w, k) for w, k, _ in events]
                lines.append(f"  orchestrator: an interactive session of the lead's account is in the checkout; wake "
                             f"deferred to its wait ({len(events)} event(s))")
            elif any(session_state(r) in BUSY for r in mine):
                deferred = [(w, k, locks.get(w, 0)) if k == "stalled" else (w, k) for w, k, _ in events]
                lines.append(f"  orchestrator: the lead's background session is busy in the checkout; wake deferred "
                             f"({len(events)} event(s))")
            else:
                # only a row the CLI marks as a background session is resumed (read live on 2.1.335: `kind` is
                # "background" or "interactive"); anything else, an unknown kind included, starts a new session
                same = [r for r in mine if r.get("name") == orch["session"] and r.get("kind") == "background"
                        and SESSION_ID.match(str(r.get("sessionId") or ""))]
                resume = str(same[-1]["sessionId"]) if same else None
                before = {str(r.get("sessionId") or "") for r in mine}
                already = any(live(r) and str(r.get("sessionId") or "") == resume for r in mine)
                woken, checked = False, None
                try:
                    sessions.wake(orch["session"], resume, text, orch["checkout"], orch["model"], orch["effort"])
                    woken = True
                except RuntimeError as error:
                    deferred = None
                    problems.append(f"orchestrator not woken ({error})")
                if woken and resume:
                    checked = confirm_resume(sessions, resume, orch["checkout"], before, already, SLEEP, CLOCK)
                if checked is not None and checked[0] == "copy":
                    # #822: refused, the events stay to be delivered; no wake at all, operator events included, until
                    # the minimum interval has passed (copy_at), so a CLI that keeps making copies is not asked again
                    # on every run
                    woken, deferred = False, None
                    problems.append(f"orchestrator not woken: {checked[1]}")
                    state["last_wake"] = state["copy_at"] = now().isoformat()
                elif checked is not None and checked[0] == "unreadable":
                    # the call succeeded, but nothing shows what came up: the interval paces the next wake, the events
                    # stay to be delivered (a session that never came up must not lose them)
                    woken, deferred = False, None
                    problems.append(f"orchestrator woken, not confirmed: {checked[1]}; the events stay undelivered")
                    lines.append(f"  orchestrator: woke {orch['session']} for {len(events)} event(s), not confirmed")
                    state["last_wake"] = now().isoformat()
                elif checked is not None:
                    # the call succeeded and a session may be running: recorded as woken (never repeated), reported
                    problems.append(f"orchestrator woken, not confirmed: {checked[1]}")
                if woken:
                    done = "started" if not resume else "resumed" if checked is None else "woke"
                    lines.append(f"  orchestrator: {done} {orch['session']} for {len(events)} event(s)")
                    state["last_wake"], state["copy_at"] = now().isoformat(), None
                    state["woken"] = sorted(set(state["woken"]) | {int(r[1:]) for _, _, r in events if r[0] == "n"})
                    state["stalled"] = sorted(set(state["stalled"]) | {r[1:] for _, _, r in events if r[0] == "s"})
                    for item in unread:
                        nid = str(item.get("id"))
                        if classified.get(nid) in WAKE_KINDS:
                            links = item.get("_links") or {}
                            wid, aid = _num(links.get("resource")), _num(links.get("activity"))
                            if wid is not None and aid is not None:
                                state["pool_wakes"].setdefault(str(wid), {})[classified[nid]] = aid
    if apply:   # a stalled state stays reported while the query returns it unchanged (busy or not)
        current = {f"{int(wp.get('id') or 0)}:{int(wp.get('lockVersion') or 0)}" for wp in wps}
        current |= {f"{int(wp.get('id') or 0)}:total" for wp in wps}   # the total bound's report, while it is returned
        state["stalled"] = [s for s in state["stalled"] if s in current]
        if deferred is not None:
            before = state["deferred"]
            since = before["since"] if before["events"] and before["since"] else now().isoformat()
            state["deferred"] = _deferred({"since": since, "events": deferred})
        save_state(path, state, notes)
    else:   # a plan keeps only what it learnt (each notification's kind), so the next run does not read it again
        kept = load_state(path, [])
        kept["notifications"] = classified
        save_state(path, kept, notes)

    state_lines = ["  " + rd.shown(f"state {key}: {text}") for key, (_, text) in sorted(states.items())]
    if not lines and not problems and not notes:
        print(f"dispatch: nothing actionable ({len(wps)} work package(s) of the pool, {busy_total} busy worker "
              f"session(s), {unread_text(unread, outside)})", file=out)
        for line, (rc, _) in zip(state_lines, (states[k] for k in sorted(states))):
            if rc:   # a quiet run stays one line, unless an agent is stalled (4) or crashed (5)
                print(line, file=out)
        return 0
    print(f"dispatch ({'apply' if apply else 'plan'}): {len(wps)} work package(s) of the pool, "
          f"{unread_text(unread, outside)}", file=out)
    for line in lines + state_lines:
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
          f"{'on' if agents['orchestrator']['wake'] else 'off'}, limit {agents['max_busy']} busy, idle grace "
          f"{agents['idle_grace']} min", file=out)
    for key, spec in sorted(agents["projects"].items()):
        if spec["managed"] == "external":
            print(f"  {key}: external", file=out)
            continue
        mine = sessions.of(rows, spec)
        running = [r for r in mine if live(r)]
        shown = (session_state(running[-1]) if running else "no live session") if mine else "no session"
        print(f"  {key}: agent {spec['agent']} ({spec['worker']}) {shown} ({spec['model']}, {spec['effort']})", file=out)
    for wid, entry in sorted(state["launches"].items(), key=lambda kv: int(kv[0])):
        print(f"  #{wid} lockVersion {entry['lock']}: launched {entry['count']} time(s)", file=out)
    print(f"  {sum(session_state(r) in BUSY for r in rows)} busy worker session(s); {len(state['stalled'])} stalled "
          f"state(s) reported; {len(state['woken'])} unread notification(s) already woke the orchestrator; last wake "
          f"{state['last_wake'] or 'never'}", file=out)
    deferred = state["deferred"]
    if deferred["events"]:
        print(f"  deferred since {deferred['since']}: {len(deferred['events'])} event(s) "
              f"({', '.join(f'#{e[0]} {e[1]}' + (f' lockVersion {e[2]}' if len(e) == 3 else '') for e in deferred['events'])})",
              file=out)
    else:
        print("  deferred: nothing", file=out)
    # the lead's own sessions in the checkout, kind and state only: read before acting (a busy background lead and an
    # interactive one would be two leads)
    try:
        leads = [r for r in sessions.lead() if same_dir(r, agents["orchestrator"]["checkout"])]
    except (RuntimeError, OSError) as error:
        leads = None
        notes.append(f"lead sessions not listed ({error})")
    if leads is not None:
        print(f"  lead sessions in the checkout: {len(leads)}", file=out)
        for row in leads:
            kind = row.get("kind") if row.get("kind") in ("background", "interactive") else "unknown kind"
            state_text = session_state(row) if session_state(row) in ("busy", "waiting", "idle") else "unknown"
            print(f"    {kind} {state_text}", file=out)
    for note in notes:
        print(f"note: {rd.shown(note)}", file=out)
    return 0
