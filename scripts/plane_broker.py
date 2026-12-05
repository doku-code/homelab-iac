"""The worker broker's deployment (TASK-056, docs/guides/plane.md "Worker operations" and "Messages", ADR-022):
lead only.

Workers never hold a Plane credential. They read a mirror and append requests to their outbox with the
`doku-plane worker` CLI; the broker of the doku-plane SDK (process_outbox, deliver_messages, export_mirror),
called through scripts/plane_api.py by the lead's account (`plane-task.py broker`: `make plane-board`, every event,
the systemd user timer), is the only writer to Plane on their behalf. This module supplies what is particular to
this program:

- the policy (`doku-plane-policy/1`): one worker per slug with a live session (`agent-worker.sh list`), its
  assignment the program task whose `program.agent` is the slug (by external id, in the task's project), the worker
  projects of services/plane/projects.yaml to file discoveries in, and `ready-for-review` adding the label
  `worker:ready` without moving the state (the lead verifies, then sends `review`), `blocker` moving an item in an
  event state to Blocked;
- the trusted authors: the Plane user ids pinned in projects.yaml (operator, automation: the key's own user);
  the SDK marks only their comments on a worker's own item as instructions (`trusted_for` in the mirror). An
  UNSET placeholder trusts nobody: no instructions, a warning in every run;
- the places: the relay `/srv/plane-relay/` (root's, 0755, outside the work area, so no worker can rename or
  replace what is in it; `lead-uid` there records the lead's uid), with the spool `spool/<slug>/` (the root the
  lead's, 2750; each worker's directory 2770, written by the workers) and the mirror `mirror/` (the lead's, 2750),
  all created by the agent_worker role; and the ledger `.local/plane-sync/broker/` (0700, the broker's own records:
  handled lines, relayed, rejected, delivery state; with the SDK broker's lock `broker.lock` inside it). The SDK
  refuses a spool root, ledger or lock directory not owned by this account or writable by group or others, a
  worker directory on another filesystem, and links; it sets worker directories to 2770 and publishes copies 0640
  in their group. This module checks the relay root (root's, closed) and the mirror before writing and again right
  before the export: the SDK writes the mirror by path, which is safe only while the parent stays root-owned;
- the budgets per worker and run (LIMITS): what is left waits for the next run;
- the locks: the writer lock of plane_lock.py, shared with the events and the reconciliation (Busy, exit 5), then
  the SDK's own lock in the ledger;
- the pending index `mirror/pending.json` (written here from the ledger after each run): per worker, the message
  ids still pending with their comment ids and versions;
- the worker's inbox view (inbox_view) and its ack check (pending_ids): the relay chain verified link by link (root,
  lead-uid, mirror, comments/, each file) and trust from the lead-owned mirror only, never from the spool's copy.

Isolation is attribution and policy, not credentials: the workers share one Unix account, so a worker could write
into another slug's spool; the SDK checks that every request names its directory's worker and acts only within that
worker's policy.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import stat
import unicodedata
from pathlib import Path
from typing import Callable

import plane_api
import plane_lock
import plane_projects

POLICY_FORMAT = "doku-plane-policy/1"
# Per worker and run (doku-plane 0.3.0 defaults, stated so a release changing them changes nothing here).
LIMITS = {"run_requests": 20, "run_bytes": 4 * 1024 * 1024, "run_calls": 60, "run_rejections": 20}
READY_LABEL = "worker:ready"
BLOCKED = "Blocked / Waiting for Approval"
EVENT_STATES = ("Implementation", "Review", "Waiting for CI", "Integration / Operational Verification")
MAX_TEXT = 4000                       # characters of a lead message (plane-task.py message)
SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
OPEN = ("planned", "in-progress", "blocked")


class Busy(RuntimeError):
    """Another Plane writer holds the lock."""


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


# Fixed, never read from the environment: a reader's environment is the shared uid's (a co-worker can set it through
# a shell profile or Claude settings), so the relay's place and owner are constants. Tests pass them as arguments
# (Relay, inbox_view, pending_ids) or patch these two in a subprocess (tests/fixtures/relay-override).
RELAY_ROOT = "/srv/plane-relay"
RELAY_OWNER = 0                       # root: the agent_worker role creates the relay root
LEAD_UID_FILE = "lead-uid"            # written by the agent_worker role: the lead's numeric uid, root's, 0644
PENDING_FILE = "pending.json"         # in the mirror: per worker, the pending message ids (write_pending)
PENDING_FORMAT = "homelab-iac-pending/1"


class SettingError(ValueError):
    """An environment setting with a value that is not usable."""


def env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        value = None
    if value is None or value < minimum:
        raise SettingError(f"{name}={raw!r} is not an integer of at least {minimum}")
    return value


def relay_root() -> Path:
    return Path(RELAY_ROOT)


def spool_root() -> Path:
    return relay_root() / "spool"


def mirror_root() -> Path:
    return relay_root() / "mirror"


def ledger_dir(state: Path) -> Path:
    return state / "broker"


def ledger_lock(state: Path) -> Path:
    return ledger_dir(state) / "broker.lock"


def clean(text: str) -> str:
    """Control and format characters removed (newline and tab kept): no terminal escapes, no bidi tricks."""
    return "".join(c for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co"))


def sessions_of(rows: list[dict]) -> dict[str, dict]:
    """name → {status, id} from `agent-worker.sh list` (an active row wins over older ones)."""
    out: dict[str, dict] = {}
    for row in rows:
        name = row.get("name")
        if not name:
            continue
        status = row.get("status") or ("busy" if row.get("state") == "working" else "waiting" if row.get("waitingFor") else "idle")
        if (out.get(name) or {}).get("status") not in ("busy", "waiting"):
            out[name] = {"status": status, "id": row.get("sessionId")}
    return out


def assignments(tasks: list[dict], sessions: dict[str, dict], config: dict) -> tuple[dict[str, dict], list[str]]:
    """slug → assignment for every open program task delegated to a slug that has a worker session; and warnings.
    A slug named by two open tasks gets no assignment (nothing is relayed until the lead resolves it)."""
    found: dict[str, list[dict]] = {}
    for task in tasks:
        prog = task.get("program")
        agent = prog.get("agent") if isinstance(prog, dict) else None
        if not isinstance(agent, str) or agent == "lead" or not SLUG.match(agent) or task.get("status") not in OPEN:
            continue
        found.setdefault(agent, []).append(task)
    out, warnings = {}, []
    for slug, owned in sorted(found.items()):
        if len(owned) > 1:
            warnings.append(f"slug {slug} is the agent of {', '.join(t['id'] for t in owned)}: no assignment")
            continue
        if slug not in sessions:
            continue
        task = owned[0]
        try:  # routed project first; the program project while the item is not migrated (located in _apply)
            projects = plane_projects.task_projects(task, config)
        except plane_projects.ConfigError as error:
            warnings.append(f"{task['id']}: {error}")
            continue
        out[slug] = {"slug": slug, "task": task["id"], "project": projects[0], "projects": projects,
                     "session": sessions[slug].get("id"), "session_status": sessions[slug]["status"]}
    return out, warnings


def policy_of(current: dict[str, dict], sessions: dict[str, dict], config: dict, source: str) -> dict:
    """The SDK broker's policy: every slug with a session is a worker (without an assignment it may only
    acknowledge messages); its assignment is its task's item, by external id."""
    workers = {}
    for slug in sorted(s for s in sessions if SLUG.match(s)):
        assigned = current.get(slug)
        workers[slug] = {
            "assignment": {"project": assigned["project"], "external_source": source, "external_id": assigned["task"]}
            if assigned else None,
            "projects": list(config["worker_projects"]),
        }
    return {
        "format": POLICY_FORMAT,
        "workers": workers,
        "limits": dict(LIMITS),
        "create": {"state": "Backlog", "labels": ["proposed"], "relation": "relates_to"},
        "dependency": {"label": "proposed-dep"},
        # ready-for-review marks the item; the state moves to Review only through the lead's `review` event. A blocker
        # moves an item in an event state to Blocked (elsewhere the guard refuses and only the comment is posted).
        "transitions": {
            "ready-for-review": {"add_labels": [READY_LABEL]},
            "blocker": {"to_state": BLOCKED, "expect_states": list(EVENT_STATES), "remove_labels": [READY_LABEL]},
        },
        "mirror_projects": sorted({config["program"], *config["worker_projects"]}),
    }


def write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


MESSAGE_EVENT = re.compile(r"^TASK-[0-9]+/message/[0-9a-f]{6,64}$")  # the lead's `message` events; keep in step with plane-task.py build_spec
READ_LIMIT = 4 * 1024 * 1024
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)


class ChainRefused(OSError):
    """A link of the relay chain (root, lead-uid, mirror, its directories and files) is not as the role made it."""


def _read_at(name, what: str, *, dir_fd: int | None = None, owner: int | None = None, limit: int = READ_LIMIT) -> bytes:
    """A file read as the SDK reads one: opened without following a link and without blocking (a FIFO never hangs
    the reader), used only if it is a regular file with one link, at most `limit` bytes; with `owner`, it must
    belong to that uid and not be writable by group or others. b"" when it does not exist; ChainRefused otherwise."""
    try:
        fd = os.open(name, _FILE_FLAGS, dir_fd=dir_fd)
    except FileNotFoundError:
        return b""
    except OSError as error:
        raise ChainRefused(f"{what}: a symbolic link or unreadable ({error.strerror}); not read") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ChainRefused(f"{what}: not a regular file with one link; not read")
        if owner is not None and (info.st_uid != owner or info.st_mode & 0o022):
            raise ChainRefused(f"{what}: owner uid {info.st_uid}, mode {stat.S_IMODE(info.st_mode):o}; must be uid "
                               f"{owner} and not writable by group or others; not read")
        chunks, left = [], limit
        while left > 0:
            chunk = os.read(fd, min(left, 65536))
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _open_dir(name, what: str, *, owner: int, dir_fd: int | None = None, group_writable: bool = False) -> int:
    """A directory of the chain, opened without following a link (relative to `dir_fd`): it must belong to `owner`
    and not be writable by others (nor by its group, unless `group_writable`: a worker's spool directory).
    FileNotFoundError when it does not exist; ChainRefused otherwise."""
    try:
        fd = os.open(name, _DIR_FLAGS, dir_fd=dir_fd)
    except FileNotFoundError:
        raise
    except OSError as error:
        raise ChainRefused(f"{what}: a symbolic link or not a directory ({error.strerror}); not used") from None
    info = os.fstat(fd)
    if info.st_uid != owner or info.st_mode & (0o002 if group_writable else 0o022):
        os.close(fd)
        raise ChainRefused(f"{what}: owner uid {info.st_uid}, mode {stat.S_IMODE(info.st_mode):o}; must be uid {owner} "
                           f"and not writable by {'others' if group_writable else 'group or others'}; not used")
    return fd


def read_bounded(path: Path, limit: int = READ_LIMIT) -> bytes:
    """A spool file by path (an outbox for the report's count): bounded, no link, no FIFO; b"" when missing."""
    return _read_at(path, str(path), limit=limit)


class Relay:
    """The relay chain opened for reading by anyone (a worker's inbox and ack check): the root, owned by root
    (RELAY_OWNER unless given) and closed; `lead-uid` in it, root's, holding the lead's uid; below it every directory and file
    the lead's, by that recorded uid (never the caller's), opened relative to its parent without following a link.
    Only a worker's own spool directory may be group-writable, and the spool's files are hints, not checked."""

    def __init__(self, root: Path | None = None, owner: int | None = None):
        self.root = Path(root) if root is not None else relay_root()
        self.owner = RELAY_OWNER if owner is None else owner
        self.fd: int | None = None
        self.lead: int | None = None

    def __enter__(self) -> "Relay":
        owner = self.owner
        try:
            self.fd = _open_dir(self.root, f"relay root {self.root}", owner=owner)
        except FileNotFoundError:
            raise ChainRefused(f"relay root {self.root}: missing (the agent_worker role creates it)") from None
        try:
            raw = _read_at(LEAD_UID_FILE, f"{self.root}/{LEAD_UID_FILE}", dir_fd=self.fd, owner=owner, limit=32)
            try:
                self.lead = int(raw.decode("ascii").strip())
            except (UnicodeDecodeError, ValueError):
                raise ChainRefused(f"{self.root}/{LEAD_UID_FILE}: missing or not a uid (the agent_worker role writes it)") from None
        except BaseException:
            os.close(self.fd)  # the root's descriptor never leaks, whatever the lead-uid read raised
            self.fd = None
            raise
        return self

    def __exit__(self, *exc) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def _walk(self, parts: tuple[str, ...], *, group_writable_last: bool = False, check_file: bool = True) -> bytes:
        fds: list[int] = []
        try:
            parent = self.fd
            for n, name in enumerate(parts[:-1]):
                what = f"{self.root}/{'/'.join(parts[:n + 1])}"
                last_dir = n == len(parts) - 2
                try:
                    parent = _open_dir(name, what, owner=self.lead, dir_fd=parent, group_writable=group_writable_last and last_dir)
                except FileNotFoundError:
                    return b""
                fds.append(parent)
            return _read_at(parts[-1], f"{self.root}/{'/'.join(parts)}", dir_fd=parent,
                            owner=self.lead if check_file else None)
        finally:
            for fd in fds:
                os.close(fd)

    def mirror_file(self, *parts: str) -> bytes:
        return self._walk(("mirror", *parts))

    def spool_file(self, slug: str, name: str) -> bytes:
        """A worker's published copy (a hint only): the spool root and the worker's directory checked, the file not."""
        return self._walk(("spool", slug, name), group_writable_last=True, check_file=False)


def pending_lines(spool: Path, workers) -> int:
    """Outbox lines in the spool (an upper bound of the requests still to relay, for the report); bounded reads."""
    total = 0
    for slug in workers:
        try:
            data = read_bounded(spool / slug / "outbox.jsonl")
        except OSError:
            continue
        total += sum(1 for line in data.splitlines() if line.strip())
    return total


def is_instruction(comment: dict, slug: str) -> bool:
    """A mirror comment is an instruction for `slug` only when the SDK listed the slug in its `trusted_for` (a trusted
    author on the slug's own item, not relayed text) and it is a person's comment or the lead's `message` event; the
    lead's other event comments (assign, blocked, ci, integrate, review…) are notices."""
    event_key = comment.get("event_key")
    return slug in (comment.get("trusted_for") or []) and (not event_key or bool(MESSAGE_EVENT.match(str(event_key))))


def _json_of(data: bytes) -> dict:
    value = json.loads(data or b"{}")
    return value if isinstance(value, dict) else {}


def _pending_of(document: dict, slug: str) -> list[dict]:
    if document.get("format") != PENDING_FORMAT:
        return []
    entry = (document.get("workers") or {}).get(slug) or {}
    return [m for m in entry.get("messages") or [] if isinstance(m, dict) and m.get("message_id")]


def pending_ids(slug: str, relay: Path | None = None, owner: int | None = None) -> set[str]:
    """The message ids pending for `slug` according to the lead's mirror (what `report ack` may acknowledge).
    ChainRefused or ValueError when the chain or the file is not the lead's."""
    with Relay(relay, owner) as chain:
        return {str(m["message_id"]) for m in _pending_of(_json_of(chain.mirror_file(PENDING_FILE)), slug)}


def inbox_view(slug: str, relay: Path | None = None, owner: int | None = None) -> dict:
    """The worker's inbox from the lead's mirror only. Instructions are exactly the messages `pending.json` lists for
    the slug whose comment the mirror's comments/<KEY>.json confirms as an instruction (is_instruction), on the slug's
    assignment, with the mirror's text. The spool's inbox.jsonl is a copy any worker under the shared uid could
    rewrite: at most a hint; a line the mirror does not list, or whose message id and comment id do not match the
    mirror's pairing, is a notice. When a link of the chain is not the lead's (Relay), nothing is an instruction."""
    out = {"worker": slug, "assignment": None, "instructions": [], "notices": [], "rejected": 0, "problems": []}
    messages: list[dict] = []
    confirmed: dict[str, dict] = {}
    lines: list[bytes] = []
    try:
        with Relay(relay, owner) as chain:
            index = _json_of(chain.mirror_file("index.json"))
            out["assignment"] = (index.get("assignments") or {}).get(slug)
            messages = _pending_of(_json_of(chain.mirror_file(PENDING_FILE)), slug)
            if out["assignment"] and re.fullmatch(r"[A-Z0-9]{1,12}-[1-9][0-9]{0,9}", str(out["assignment"])):
                data = _json_of(chain.mirror_file("comments", f"{out['assignment']}.json"))
                confirmed = {str(c.get("id")): c for c in data.get("comments") or [] if isinstance(c, dict)}
            try:
                lines = chain.spool_file(slug, "inbox.jsonl").splitlines()
                out["rejected"] = sum(1 for line in chain.spool_file(slug, "rejected.jsonl").splitlines() if line.strip())
            except OSError as error:
                out["problems"].append(f"spool: {error}")
    except (OSError, ValueError) as error:
        out["problems"].append(f"the relay chain is not the lead's ({error}): nothing is an instruction")
        out["assignment"], messages, confirmed = None, [], {}
        try:
            lines = read_bounded(Path(relay or relay_root()) / "spool" / slug / "inbox.jsonl").splitlines()
        except OSError:
            lines = []
    paired = {str(m["message_id"]): m for m in messages}
    for message in messages:
        comment = confirmed.get(str(message.get("comment_id")))
        base = {"message_id": str(message["message_id"]), "comment_id": str(message.get("comment_id")),
                "version": message.get("version"), "item": message.get("item")}
        if comment is not None and message.get("item") == out["assignment"] and is_instruction(comment, slug):
            out["instructions"].append({**base, "author": comment.get("author_name"), "created_at": comment.get("created_at"),
                                        "text": clean(str(comment.get("text") or ""))})
        else:
            why = ("not in the mirror's comments (unconfirmed)" if comment is None else
                   "not on this worker's assignment" if message.get("item") != out["assignment"] else
                   "not an instruction for this worker" if slug not in (comment.get("trusted_for") or []) else
                   "a lead event notice")
            text = comment.get("text") if comment is not None else ""
            out["notices"].append({**base, "why": why, "text": clean(str(text or ""))[:MAX_TEXT]})
    for line in lines:
        try:
            hint = json.loads(line)
        except ValueError:
            continue
        if not isinstance(hint, dict):
            continue
        mid, cid = str(hint.get("message_id") or ""), str(hint.get("comment_id") or "")
        known = paired.get(mid)
        if known is not None and str(known.get("comment_id")) == cid:
            continue  # listed above, from the mirror
        why = ("message id and comment id do not match the mirror's pairing" if known is not None else
               "not pending for this worker in the mirror (unconfirmed)")
        out["notices"].append({"message_id": mid, "comment_id": cid, "version": hint.get("version"), "item": hint.get("item"),
                               "why": why, "text": clean(str(hint.get("text") or ""))[:MAX_TEXT]})
    return out


MAX_MIRROR_ITEM = 4 * 1024 * 1024  # bytes read of one mirrored item (the largest description is far below)


def annotate_descriptions(mirror: Path, root: Path, config: dict, source: str) -> list[str]:
    """Every mirrored item with a description gets `description_verified` and `description_check`
    (plane_description.verify: Plane holds what the sync wrote, and that is the rendering of the task file in the
    lead's checkout at the stored commit). Always set by the lead, never read from the description: an item of
    another source, an edited description or one that cannot be checked is false, and `plane-task.py mine` says the
    description is information only (docs/guides/agent-worker-rules.md). Written like the export: relative to the
    mirror's directory descriptors, files 0640. Returns problems (one per item that could not be annotated)."""
    import plane_description

    problems: list[str] = []
    fd = _open_dir(mirror, f"mirror {mirror}", owner=os.geteuid())
    try:
        try:
            items = _open_dir("items", f"mirror {mirror}/items", owner=os.geteuid(), dir_fd=fd)
        except FileNotFoundError:
            return problems
        try:
            docs = None
            for name in sorted(os.listdir(items)):
                if not name.endswith(".json") or name.startswith("."):
                    continue
                try:
                    handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), dir_fd=items)
                    with os.fdopen(handle, "rb") as stream:
                        data = json.loads(stream.read(MAX_MIRROR_ITEM).decode())
                except (OSError, ValueError) as error:
                    problems.append(f"mirror item {name}: not annotated ({type(error).__name__})")
                    continue
                if not isinstance(data, dict) or "description_html" not in data:
                    continue
                task = str(data.get("external_id") or "") if data.get("external_source") == source else None
                if docs is None:
                    docs = plane_description.doc_index(root)
                data.update(plane_description.verify(str(data.get("description_html") or ""), task, root, config, docs))
                text = (json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True) + "\n").encode()
                tmp = f".{name}.tmp"
                out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), 0o640, dir_fd=items)
                try:
                    os.fchmod(out, 0o640)
                    view = memoryview(text)
                    while view:
                        view = view[os.write(out, view):]
                finally:
                    os.close(out)
                os.replace(tmp, name, src_dir_fd=items, dst_dir_fd=items)
        finally:
            os.close(items)
    finally:
        os.close(fd)
    return problems


def write_pending(mirror: Path, delivery: dict, workers, at: str) -> None:
    """The pending index in the mirror (the lead's, 0640): per worker of the policy, the messages still pending in
    the ledger's delivery state, as {message_id, comment_id, version, item}. Written relative to the mirror's
    directory descriptor, after the same root check as the export."""
    document = {"format": PENDING_FORMAT, "generated_at": at, "workers": {}}
    for slug in sorted(workers):
        entry = (delivery.get("workers") or {}).get(slug) or {}
        document["workers"][slug] = {"messages": [
            {"message_id": str(m["message_id"]), "comment_id": str(m.get("comment_id")), "version": m.get("version", 1),
             "item": m.get("item")}
            for m in entry.get("pending") or [] if isinstance(m, dict) and m.get("message_id")]}
    data = (json.dumps(document, indent=1, sort_keys=True) + "\n").encode()
    fd = _open_dir(mirror, f"mirror {mirror}", owner=os.geteuid())
    try:
        tmp = f".{PENDING_FILE}.tmp"
        out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), 0o640, dir_fd=fd)
        try:
            os.fchmod(out, 0o640)
            view = memoryview(data)
            while view:
                view = view[os.write(out, view):]
        finally:
            os.close(out)
        os.replace(tmp, PENDING_FILE, src_dir_fd=fd, dst_dir_fd=fd)
    finally:
        os.close(fd)


class RootRefused(RuntimeError):
    """A root the broker writes into or reads from (the mirror) is not the lead's own, closed directory."""


def check_root(path: Path, what: str) -> bool:
    """Open `path` without following a link and require it to be a directory owned by this user (or root) that
    neither group nor others can write (2750 in the work group is fine). False when it does not exist; RootRefused
    otherwise. The same check the SDK makes on the spool root and the ledger."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    except FileNotFoundError:
        return False
    except OSError as error:
        raise RootRefused(f"{what} {path}: a symbolic link or not a directory ({error.strerror}); not used") from None
    try:
        info = os.fstat(fd)
    finally:
        os.close(fd)
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise RootRefused(f"{what} {path}: must belong to the lead and not be writable by group or others "
                          f"(owner uid {info.st_uid}, mode {stat.S_IMODE(info.st_mode):o}); not used")
    return True


def check_relay(relay: Path) -> None:
    """The relay root as the agent_worker role makes it: root's (RELAY_OWNER), not a link, closed to group and others,
    with `lead-uid` naming this account. The SDK writes the mirror and the spool's copies by path; no worker can
    race those writes only while this parent stays root-owned. RootRefused otherwise (a failure, exit 1)."""
    try:
        with Relay(relay) as chain:
            lead = chain.lead
    except OSError as error:
        raise RootRefused(str(error)) from None
    if lead != os.geteuid():
        raise RootRefused(f"{relay}/{LEAD_UID_FILE} names uid {lead}, not this account ({os.geteuid()}): not used")


STATUS_FORMAT = "homelab-iac-broker-status/1"
UNREACHABLE_RUNS = 5  # consecutive runs without Plane (10 minutes on the timer) before a run fails
STALE_SECONDS = 900   # make plane-board reports the broker as stale past this without a successful run


def status_path(state: Path) -> Path:
    return state / "broker-status.json"


def read_status(state: Path) -> dict:
    try:
        value = json.loads(status_path(state).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) and value.get("format") == STATUS_FORMAT else {}


def record_status(state: Path, report: dict) -> None:
    """The lead's record of broker runs (0600): the last success and how many runs in a row Plane was unreachable;
    plane-board shows a stale one. A run fails (exit 1) on a failure, an abort, or Plane unreachable for
    UNREACHABLE_RUNS runs in a row."""
    status = read_status(state) or {"format": STATUS_FORMAT}
    status["last_run"] = report["at"]
    unreachable = report["plane"] != "ok"
    status["consecutive_unreachable"] = int(status.get("consecutive_unreachable") or 0) + 1 if unreachable else 0
    if report["failure"] or report["aborted"]:
        status["last_error"] = report["failure"] or f"aborted: {report['aborted']}"
    elif unreachable:
        status["last_error"] = report["plane"]
    else:
        status["last_success"] = report["at"]
        status["last_error"] = None
    try:
        limit = env_int("PLANE_BROKER_UNREACHABLE_RUNS", UNREACHABLE_RUNS)
    except SettingError as error:
        limit = UNREACHABLE_RUNS
        report["failure"] = report["failure"] or f"setting: {error}"
    if unreachable and status["consecutive_unreachable"] >= limit and not report["failure"]:
        report["failure"] = f"Plane unreachable for {status['consecutive_unreachable']} runs in a row: {report['plane']}"
    write_private(status_path(state), json.dumps(status, indent=1, sort_keys=True) + "\n")


# The alert route (docs/guides/plane.md "Failure visibility"): each timer run pushes its status to VictoriaMetrics
# on infra-observability-01 (the import API, Prometheus text format; the VM's firewall admits the workstation), and
# vmalert's group `automation` (services/observability/alerts.yml) alerts through Alertmanager to Discord.
METRICS_URL = "http://192.168.0.55:8428/api/v1/import/prometheus"
METRICS_JOB = "plane-broker"
METRICS_INSTANCE = "mgmt-control-01"


def record_exit(state: Path, code: int, at: str | None = None) -> dict:
    """The exit of a timer run, in the status file: its code and how many runs in a row failed (exit not 0)."""
    status = read_status(state) or {"format": STATUS_FORMAT}
    status["last_exit_code"] = int(code)
    status["last_exit_at"] = at or now()
    status["consecutive_failures"] = int(status.get("consecutive_failures") or 0) + 1 if code else 0
    write_private(status_path(state), json.dumps(status, indent=1, sort_keys=True) + "\n")
    return status


def _epoch(value) -> float | None:
    try:
        return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp() if value else None
    except ValueError:
        return None


def metrics_text(job: str, instance: str, status: dict) -> str:
    """The status as Prometheus text: last run, last success (when there was one), last exit code, failures in a row."""
    labels = f'{{job="{job}",instance="{instance}"}}'
    lines = [f"homelab_job_last_run_timestamp_seconds{labels} {_epoch(status.get('last_exit_at')) or 0:.0f}",
             f"homelab_job_last_exit_code{labels} {int(status.get('last_exit_code') or 0)}",
             f"homelab_job_consecutive_failures{labels} {int(status.get('consecutive_failures') or 0)}"]
    success = _epoch(status.get("last_success"))
    if success is not None:
        lines.append(f"homelab_job_last_success_timestamp_seconds{labels} {success:.0f}")
    return "\n".join(lines) + "\n"


def metrics_url() -> str | None:
    """Where the timer's status goes: PLANE_BROKER_METRICS_URL (the lead's setting; `off` disables), else METRICS_URL."""
    value = os.environ.get("PLANE_BROKER_METRICS_URL")
    if value == "off":
        return None
    return value or METRICS_URL


def push_metrics(text: str, url: str, timeout: float = 10.0) -> None:
    """POST the text to the import API; OSError (urllib's errors included) when it is not accepted."""
    import urllib.request
    request = urllib.request.Request(url, data=text.encode(), method="POST", headers={"Content-Type": "text/plain"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        if not 200 <= response.status < 300:
            raise OSError(f"{url}: HTTP {response.status}")


def staleness(state: Path, now_at: datetime.datetime | None = None) -> dict | None:
    """None when the last successful run is recent; otherwise what plane-board reports. SettingError for a bad
    PLANE_BROKER_STALE_SECONDS."""
    status = read_status(state)
    limit = env_int("PLANE_BROKER_STALE_SECONDS", STALE_SECONDS, minimum=0)
    last = status.get("last_success")
    try:
        when = datetime.datetime.fromisoformat(str(last).replace("Z", "+00:00")) if last else None
    except ValueError:
        when = None
    now_at = now_at or datetime.datetime.now(datetime.timezone.utc)
    if when is not None and (now_at - when).total_seconds() <= limit:
        return None
    return {"kind": "broker_stale", "last_success": last, "last_error": status.get("last_error"),
            "consecutive_unreachable": status.get("consecutive_unreachable", 0), "limit_seconds": limit}


def run(root: Path, tasks: list[dict], rows: list[dict], *, state: Path, connect: Callable, apply: bool = True,
        source: str = "homelab-iac/tasks", config: dict | None = None) -> dict:
    """One broker run: relay the outboxes, deliver messages, export the mirror. `connect()` returns the program
    project's session or raises plane_api.Unreachable/PlaneFailure. Outcomes, kept apart:
    - `plane`: "ok" or "unavailable: …" (no answer, 429, 5xx): the requests wait in the outboxes, in order;
    - `failure`: everything else that stops the run (no key, a refused root, a local OSError, Plane refusing, an
      invalid policy, Plane unreachable UNREACHABLE_RUNS times in a row): the run exits 1;
    - `aborted`: the SDK stopped on a 401, 403 or 404 off the item (exit 1, nothing rejected).
    A dry run builds and reports the policy, writes nothing. Raises Busy when another writer holds the lock."""
    config = config or plane_projects.load()
    relay, ledger = relay_root(), ledger_dir(state)
    sessions = sessions_of(rows)
    current, warnings = assignments(tasks, sessions, config)
    policy = policy_of(current, sessions, config, source)
    if plane_projects.unset_roles(config):
        warnings.append(f"trusted_authors {', '.join(plane_projects.unset_roles(config))} not set in "
                        "services/plane/projects.yaml (make plane-trusted-ids): those comments are not instructions")
    report = {"at": now(), "mode": "apply" if apply else "dry-run", "plane": "ok", "failure": None, "relayed": [],
              "rejected": [], "failed": [], "delivered": 0, "pending": 0, "warnings": warnings, "problems": [],
              "aborted": None, "assignments": {slug: a["task"] for slug, a in current.items()}, "policy": policy}
    if not apply:
        return report
    if not os.path.lexists(relay):
        # Not deployed (the agent_worker role creates the relay): a failure, never a quiet success. The run exits 1,
        # counts in the status file and in the pushed series. A dry run above only reports.
        report["failure"] = f"{relay} does not exist: apply the agent_worker role (it creates the Plane relay)"
        record_status(state, report)
        return report
    try:
        with plane_lock.writer(wait=0):
            _apply(report, policy, config, relay, ledger, state, connect, current, root=root, source=source)
            record_status(state, report)
    except plane_lock.Busy as error:
        raise Busy(str(error)) from None
    return report


def locate_assignments(base, policy: dict, current: dict[str, dict], config: dict) -> None:
    """Each assignment names the project its item is in now: the routed project, or the program project while the
    item is not migrated yet (plane_projects.task_projects). A project that does not exist yet is skipped; when the
    item is found nowhere and its routed project does not exist, the assignment names the program project (the SDK
    refuses a policy naming a missing project)."""
    there = set(plane_api.owned_projects(base, config))
    program = config["program"]
    for slug, assigned in current.items():
        target = (policy["workers"].get(slug) or {}).get("assignment")
        if not target:
            continue
        candidates = [p for p in (assigned.get("projects") or [target["project"]]) if p in there]
        found = plane_api.locate(base, target["external_source"], target["external_id"], candidates, config) if candidates else None
        if found is not None:
            target["project"] = found.project
        elif target["project"] not in there and program in there:
            target["project"] = program


def restrict_projects(base, policy: dict, config: dict) -> list[str]:
    """The policy names only the projects that exist and are ours (plane_projects.owned; the SDK refuses a run
    naming one that does not exist: a repository project not created yet by the reconciliation; a project with a
    configured identifier that is not ours is never read or written). Returns the configured projects left out."""
    existing = set(plane_api.owned_projects(base, config))
    missing = sorted({p for w in policy["workers"].values() for p in w["projects"]} | set(policy["mirror_projects"]))
    missing = [p for p in missing if p not in existing]
    for worker in policy["workers"].values():
        worker["projects"] = [p for p in worker["projects"] if p in existing]
    policy["mirror_projects"] = [p for p in policy["mirror_projects"] if p in existing]
    return missing


def _apply(report: dict, policy: dict, config: dict, relay: Path, ledger: Path, state: Path, connect: Callable,
           current: dict[str, dict] | None = None, *, root: Path, source: str) -> None:
    """Under the writer lock; the SDK broker also takes its own lock in the ledger (one run at a time)."""
    spool, mirror = relay / "spool", relay / "mirror"
    try:
        write_private(state / "broker-policy.json", json.dumps(policy, indent=1, sort_keys=True) + "\n")
        ledger.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(ledger, 0o700)
        lock = ledger_lock(state)
        check_relay(relay)  # before anything is written: a refused root fails the run
        mirror_ok = check_root(mirror, "mirror")
        base = connect()
        missing = restrict_projects(base, policy, config)
        if missing:
            report["warnings"].append(f"projects not in Plane yet or not ours (run the reconciliation; a conflict is "
                                      f"in its report): {', '.join(missing)}")
        locate_assignments(base, policy, current or {}, config)
        write_private(state / "broker-policy.json", json.dumps(policy, indent=1, sort_keys=True) + "\n")
        trusted = sorted(plane_projects.trusted_ids(config))
        if policy["workers"]:
            processed = plane_api.broker_process(base, policy, spool=spool, ledger=ledger, lock=lock)
            for key in ("relayed", "rejected", "failed", "problems"):
                report[key] += processed.get(key, [])
            report["unknown_workers"] = processed.get("unknown_workers", [])
            report["deferred"] = len(processed.get("deferred", []))
            if processed.get("aborted"):
                # 401, 403 or a 404 off the item: the key, workspace or project; nothing was recorded, nothing rejected.
                report["aborted"] = processed["aborted"]
                return
            delivered = plane_api.broker_deliver(base, policy, trusted, spool=spool, ledger=ledger, lock=lock)
            report["delivered"] = len(delivered.get("delivered", []))
            report["problems"] += delivered.get("problems", [])
        if mirror_ok:
            check_relay(relay)  # checked again right before the export: owner and mode of the root and the mirror
            check_root(mirror, "mirror")
            exported = plane_api.broker_mirror(base, policy, mirror, trusted)
            report["problems"] += exported.get("problems", [])
            try:  # a failure here never stops delivery: the items stay unflagged, which reads as unverified
                report["problems"] += annotate_descriptions(mirror, root, config, source)
            except Exception as error:  # noqa: BLE001
                report["problems"].append(f"descriptions not checked ({type(error).__name__}: {str(error)[:200]}): "
                                          "every description reads as not verified")
            write_pending(mirror, plane_api.delivery_state(ledger), policy["workers"], report["at"])
        else:
            report["warnings"].append(f"{mirror} does not exist (the agent_worker role creates it): no mirror written")
    except plane_api.Busy as error:
        raise Busy(str(error)) from None
    except plane_api.NoKey as error:
        report["failure"] = f"no Plane key: {error}"
    except plane_api.Unreachable as error:
        report["plane"] = f"unavailable: {error}"
    except (plane_api.PlaneFailure, plane_api.LocalFailure, RootRefused, SettingError, OSError) as error:
        report["failure"] = f"{type(error).__name__}: {error}"
    report["pending"] = pending_lines(spool, policy["workers"]) if report["plane"] != "ok" else len(report["failed"])
