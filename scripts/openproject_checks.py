"""The permission and transition table (services/openproject/permission-checks.yaml): run it with the lead's, the
worker's and the reader's tokens (`openproject-structure.py checks`, the tests against the fake), and render it for
the structure guide. Every account must be a non-administrator: an administrator passes every permission check and
every workflow, so its answers prove nothing.

Two kinds of row, one table: an API v3 call (method, path, body; the status code is compared) and an MCP call
through OpenProject's native endpoint (a tool and its arguments, or a resource template; scripts/openproject_mcp.py
classifies the answer). The MCP rows fail closed:
- before the first row, each role's `initialize`, `tools/list` (names, arguments, readOnlyHint) and `current_user`
  are compared with services/openproject/mcp-18.0.1.yaml and the role's API v3 account; a difference aborts the run;
- a refusal is only a result {"error": <message>} or a JSON-RPC error with a listed code; anything else fails;
- a refused writing row is bracketed by reads through the lead's API v3 client: a write fails it, and so does a value
  the lead cannot read before the call; a writing tool without a read-back cannot be expected refused (BLIND tools
  only in a recorded row);
- a refused row passes only with a reason that is a permission decision: its `control` (a lead row with the same
  arguments) passes, or its message matches `reason`; without either it is `open` (unconfirmed), and a `record` row
  is recorded: neither counts as a pass.

Output: one line per row (`ok`, `FAIL`, `wait` until its control settles it, `open` or `rec`, role, call, observed and
expected outcome; for a write, the object's href, for the administrator to delete), one line per control, the
summary and `not a full pass: …` naming unconfirmed and recorded rows; never a token or a body; server text only
through mcp.short(). Exit 0, 3 (unconfirmed), 2 (unexpected) or 1 (error, abort).
"""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

import openproject_api as op
import openproject_mcp as mcp
import openproject_text as opt

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ROOT / "services/openproject/permission-checks.yaml"
MCP_FILE = ROOT / "services/openproject/mcp-18.0.1.yaml"
FORMAT = "homelab-iac-openproject-permission-checks/1"
MCP_FORMAT = "homelab-iac-openproject-mcp/1"
ROLES = ("lead", "worker", "reader")
TOKEN_ENV = {"lead": "OPENPROJECT_LEAD_TOKEN", "worker": "OPENPROJECT_WORKER_TOKEN", "reader": "OPENPROJECT_READER_TOKEN"}
_PLACEHOLDER = re.compile(r"\{([a-z_]+)(?::([^}]+))?\}")
UPLOAD_CONTENT = b"permission check: a scratch attachment, delete with the scratch work packages\n"
_FILE_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")
_MCP_KEYS = {"role", "tool", "resource", "args", "expect", "why", "save", "status", "login", "shows", "hides",
             "control", "reason", "record"}
# the work package an MCP row's {lv} is read from: its `id` or `work_package_id` argument
_MCP_TARGET = re.compile(r'"(?:id|work_package_id)":\s*\{([a-z_]+)\}')
# an API v3 relation creation: `readback: relations` counts the relations involving its work package before and after
_RELATIONS_PATH = re.compile(r"work_packages/\{[a-z_]+\}/relations")
PREFIX = {"pass": "ok  ", "fail": "FAIL", "unconfirmed": "open", "recorded": "rec ", "pending": "wait"}
# the writing tools a refused row may call: each has a read-back through the lead's API v3 client (snapshot()), or
# none the lead's role can ever make (BLIND: such a row is recorded and its line says so)
READ_BACK = ("create_work_package", "update_work_package", "create_work_package_comment", "create_work_package_relation",
             "update_work_package_relation", "delete_work_package_relation")
_TIME = "blind: the lead's role cannot read time entries (no view_time_entries); the administrator reads them"
BLIND = {"create_time_entry": _TIME, "update_time_entry": _TIME, "delete_time_entry": _TIME}


class Unreadable(str):
    """A read-back value the lead could not read: before the call it fails the row, it never lets one pass."""


def load_mcp(path: Path = MCP_FILE) -> dict:
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != MCP_FORMAT or not isinstance(data.get("tools"), dict) \
            or set(data.get("server") or {}) != {"name", "version", "protocol"} \
            or not all(isinstance(c, int) for c in data.get("refusal_codes", [])):
        raise ValueError(f"{path.name}: not a {MCP_FORMAT} file")
    return data


def load(path: Path = CHECKS, expected: dict | None = None) -> dict:
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("rows"), list):
        raise ValueError(f"{path.name}: not a {FORMAT} file")
    expected = expected or load_mcp()
    for n, row in enumerate(data["rows"], 1):
        if "tool" in row or "resource" in row:
            check_mcp_row(path, n, row, data["rows"], expected)
            continue
        if row.get("role") not in ROLES or row.get("method") not in ("GET", "POST", "PATCH", "DELETE") \
                or not row.get("path") or not row.get("expect"):
            raise ValueError(f"{path.name}: row {n} needs role ({'/'.join(ROLES)}), method, path and expect")
        if "upload" in row and (row["method"] != "POST" or "body" in row or not _FILE_NAME.fullmatch(str(row["upload"]))):
            raise ValueError(f"{path.name}: row {n}: an upload is a POST without a body, its file name [A-Za-z0-9._-]")
        if "readback" in row and any(c < 400 for c in row["expect"]):
            raise ValueError(f"{path.name}: row {n}: a read-back guards a refused row")
        if row.get("readback") == "relations":
            if row["method"] != "POST" or not _RELATIONS_PATH.fullmatch(row["path"]):
                raise ValueError(f"{path.name}: row {n}: the relations read-back guards a POST work_packages/{{x}}/relations")
        elif "readback" in row and (row["method"] not in ("PATCH", "DELETE")
                                    or not re.fullmatch(r"[A-Za-z]+(\.[A-Za-z]+)*", str(row["readback"]))):
            raise ValueError(f"{path.name}: row {n}: a read-back guards a refused PATCH or DELETE (a field name, dotted)")
        if "echo" in row and (not row.get("body") or any(c >= 300 for c in row["expect"])
                              or not isinstance(sent_value(json.loads(_PLACEHOLDER.sub("0", row["body"])), str(row["echo"])), str)):
            raise ValueError(f"{path.name}: row {n}: an echo checks a 2xx row's answer against a text its body sends")
        if row.get("readback") == "relations":
            check_relation_control(path, n, row, data["rows"])
    return data


def relation_pair(row: dict) -> frozenset | None:
    """The two placeholders an API v3 relation creation relates ({other} → {wp}), or None for another row."""
    start = re.fullmatch(r"work_packages/\{([a-z_]+)\}/relations", str(row.get("path", "")))
    end = re.search(r'"to":\s*\{"href":\s*"/api/v3/work_packages/\{([a-z_]+)\}"', str(row.get("body", "")))
    if row.get("method") != "POST" or not start or not end or "tool" in row:
        return None
    return frozenset((start.group(1), end.group(1)))


def check_relation_control(path: Path, n: int, row: dict, rows: list):
    """18.0.1 refuses a relation with 422 for a missing permission and for a pair already related alike: the refused row
    needs a pair no earlier lead row relates and a later lead row making the same call that must succeed (its control)."""
    pair = relation_pair(row)
    if pair is None:
        raise ValueError(f"{path.name}: row {n}: the relations read-back needs a body relating to a saved work package")
    if any(r.get("role") == "lead" and relation_pair(r) == pair for r in rows[:n - 1]):
        raise ValueError(f"{path.name}: row {n}: an earlier lead row relates the same pair: its 422 would prove nothing")
    if not any(r.get("role") == "lead" and r.get("method") == row["method"] and r.get("path") == row["path"]
               and r.get("body") == row.get("body") and r.get("expect") == [201] and "readback" not in r for r in rows[n:]):
        raise ValueError(f"{path.name}: row {n}: needs a later lead row with the same method, path and body expecting 201 "
                         "(its control)")


def sent_value(body, field: str):
    """The text a body sends for the answer's `field`: `comment.raw` is sent as `comment` (18.0.1's comment edit takes
    a string) or as the dotted path itself."""
    head = field.split(".")[0]
    if isinstance(body, dict) and isinstance(body.get(head), str):
        return body[head]
    for part in field.split("."):
        body = body.get(part) if isinstance(body, dict) else None
    return body


def check_mcp_row(path: Path, n: int, row: dict, rows: list, expected: dict):
    where = f"{path.name}: row {n}"
    if row.get("role") not in ROLES or ("tool" in row) == ("resource" in row) or set(row) - _MCP_KEYS \
            or not row.get("expect"):
        raise ValueError(f"{where} needs role, a tool or a resource, expect, and holds only {', '.join(sorted(_MCP_KEYS))}")
    args = json.loads(_PLACEHOLDER.sub("0", row.get("args") or "{}"))
    if not isinstance(args, dict):
        raise ValueError(f"{where}: args is a JSON object")
    if "resource" in row:
        if not set(row["expect"]) <= {"ok", "empty"} or not row.get("record") or set(row) & {"control", "reason", "save"}:
            raise ValueError(f"{where}: a resource row expects ok and/or empty and is recorded")
        return
    tool = expected["tools"].get(row["tool"])
    if tool is None:
        raise ValueError(f"{where}: {row['tool']} is not a tool of the endpoint ({MCP_FILE.name})")
    if not set(args) <= set(tool["args"]):
        raise ValueError(f"{where}: {row['tool']} takes {', '.join(tool['args']) or 'no argument'} only")
    if not set(row["expect"]) <= {"ok", "refused"} or (len(row["expect"]) > 1 and not row.get("record")):
        raise ValueError(f"{where}: expect is ok or refused; a row accepting both is recorded")
    if "refused" in row["expect"] and not tool["read_only"]:
        if row["tool"] in BLIND and not row.get("record"):
            raise ValueError(f"{where}: the lead cannot read back what {row['tool']} writes: the row is recorded")
        if row["tool"] not in READ_BACK and row["tool"] not in BLIND:
            raise ValueError(f"{where}: {row['tool']} writes and has no read-back: a refused row cannot be checked")
    if "control" in row:
        control = row["control"]
        other = rows[control - 1] if isinstance(control, int) and 0 < control <= len(rows) else {}
        if row["expect"] != ["refused"] or other.get("role") != "lead" or other.get("tool") != row["tool"] \
                or other.get("args") != row.get("args") or other.get("expect") != ["ok"]:
            raise ValueError(f"{where}: its control must be a lead row expecting ok with the same tool and arguments")
    if "reason" in row:
        re.compile(row["reason"])
    if sum(k in row for k in ("control", "reason", "record")) > 1:
        raise ValueError(f"{where}: one of control, reason and record")


def mcp_rows(data: dict) -> int:
    return sum("tool" in row or "resource" in row for row in data["rows"])


def call_text(row: dict) -> str:
    if "tool" in row:
        text = f"MCP `{row['tool']}`"
    elif "resource" in row:
        text = f"MCP resource `{row['resource']}`"
    else:
        text = f"`{row['method']} {row['path']}`"
    return text + (f" ({row['why']})" if row.get("why") else "")


def expected_text(row: dict) -> str:
    text = " or ".join(str(c) for c in row["expect"]) + (f", status {row['status']}" if row.get("status") else "")
    if row.get("control"):
        text += f", control row {row['control']}"
    elif row.get("reason"):
        text += ", reason matched"
    elif row.get("record"):
        text += " (recorded)"
    elif "tool" in row and row["expect"] == ["refused"]:
        text += " (reason unconfirmed)"
    return text


def table(data: dict | None = None) -> str:
    """The guide's table, in the rows' order."""
    data = data or load()
    lines = ["| # | Role | Call | Expected |", "|---|---|---|---|"]
    for n, row in enumerate(data["rows"], 1):
        lines.append(f"| {n} | {row['role']} | {call_text(row)} | {expected_text(row)} |")
    return "\n".join(lines) + "\n"


def integer_id(value) -> str | None:
    """An id taken from an answer, as text, only when it is an integer (it goes into paths and JSON)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int) or (isinstance(value, str) and re.fullmatch(r"[0-9]{1,12}", value)):
        return str(int(value))
    return None


class Context:
    """Ids and hrefs the rows refer to, resolved through the lead's client."""

    def __init__(self, lead: op.Client, project_identifier: str, clients: dict | None = None,
                 sandbox_identifier: str | None = None):
        self.lead = lead
        self.clients = clients or {}
        self.accounts: dict[str, str] = {}
        self.roles: dict[str, str] = {}    # role → its account's id
        self.logins: dict[str, str] = {}   # role → its account's login
        self.templates: dict[str, dict] = {}
        self.results: dict[int, str] = {}
        self.controlled: dict[int, list[int]] = {}
        project = lead.get(f"projects/{project_identifier}") or {}
        self.saved: dict[str, str] = {"project": str(project.get("id"))}
        if sandbox_identifier:
            self.saved["sandbox"] = str((lead.get(f"projects/{sandbox_identifier}") or {}).get("id"))
        self.names = {kind: {str(x.get("name")): x["id"] for x in lead.collection(kind)}
                      for kind in ("statuses", "priorities", "types", "roles")}
        versions = [v for v in lead.collection(f"projects/{project['id']}/versions") if v.get("status") == "open"]
        self.version = f"{op.API}/versions/{versions[0]['id']}" if versions else None

    def href(self, kind: str, name: str) -> str:
        store = {"status": "statuses", "priority": "priorities", "type": "types", "role": "roles"}[kind]
        if name not in self.names[store]:
            raise ValueError(f"{kind} {name!r} does not exist")
        return f"{op.API}/{store}/{self.names[store][name]}"

    def load_accounts(self):
        """Each role account's id and login, from its own `users/me`: a role without the global permission to manage
        users may not list them (18.0.1: GET users answers 403 to the lead, seen live 2026-12-07)."""
        if not self.accounts:
            for role, client in self.clients.items():
                me = client.get("users/me") or {}
                self.accounts[str(me.get("login"))] = self.roles[role] = str(me.get("id"))
                self.logins[role] = str(me.get("login"))

    def user_id(self, login: str) -> str:
        self.load_accounts()
        if login not in self.accounts:
            raise ValueError(f"user {login} is none of the accounts the checks run as ({', '.join(sorted(self.accounts))})")
        return self.accounts[login]

    def role_id(self, role: str) -> str:
        self.load_accounts()
        return self.roles[role]

    def user(self, login: str) -> str:
        return f"{op.API}/users/{self.user_id(login)}"

    def fill(self, text: str, lv) -> str:
        def one(match):
            key, arg = match.group(1), match.group(2)
            if key == "lv":
                return str(lv)
            if key == "version":
                if not self.version:
                    raise ValueError("no open version is visible in the project")
                return self.version
            if key == "user":
                return self.user(arg)
            if key == "user_id":
                return self.user_id(arg)
            if key in ("status", "priority", "type", "role"):
                return self.href(key, arg)
            if key in self.saved:
                return self.saved[key]
            raise ValueError(f"placeholder {match.group(0)} is not known yet")
        return _PLACEHOLDER.sub(one, text)

    def status_name(self, answer) -> str | None:
        held = op.href_id(((answer or {}).get("_links") or {}).get("status"))
        name = {str(v): k for k, v in self.names["statuses"].items()}.get(held)
        return mcp.short(name) if name is not None else None


def upload(file_name: str) -> tuple[opt.Body, str]:
    """A small text file as the multipart body of an attachment upload (metadata, then the file)."""
    name = opt.plain(file_name)
    boundary = uuid.uuid4().hex
    data = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"\r\nContent-Type: application/json\r\n\r\n"
            ).encode() + json.dumps({"fileName": name}).encode() + \
        (f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
         "Content-Type: text/plain\r\n\r\n").encode() + UPLOAD_CONTENT + f"\r\n--{boundary}--\r\n".encode()
    return opt.body(data, name), f"multipart/form-data; boundary={boundary}"


def created(answer, verb: str = "created") -> str:
    """The href (or id) of what a write created or changed, for an output line: the administrator deletes it."""
    if not isinstance(answer, dict):
        return ""
    href = ((answer.get("_links") or {}).get("self") or {}).get("href")
    return f", {verb} {mcp.short(href)}" if href else \
        (f", {verb} id {mcp.short(answer['id'])}" if answer.get("id") is not None else "")


def lock_version(ctx: Context, saved_key: str | None):
    if not saved_key or saved_key not in ctx.saved:
        return None
    return (ctx.lead.get(f"work_packages/{ctx.saved[saved_key]}") or {}).get("lockVersion")


def read_field(ctx: Context, path: str, field: str):
    """One field of an object, read through the lead's API v3 client (a dotted name: `comment.raw`); Unreadable when
    the lead cannot read it."""
    try:
        value = ctx.lead.get(path) or {}
    except op.OpenProjectError as error:
        return Unreadable(f"unreadable ({error.status})")
    value = read_path(value, field)
    return value if value is not None else Unreadable("not in the answer")


def read_path(value, field: str):
    for part in field.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def read_back(ctx: Context, path: str, readback: str):
    """The value a refused API v3 row must leave as it was: a field of the object at `path`, or with `relations` the
    number of relations involving the work package of `work_packages/{id}/relations` (18.0.1 refuses a relation with
    422, for a missing permission and for a pair already related alike: the count shows that nothing was created)."""
    if readback != "relations":
        return read_field(ctx, path, readback)
    wid = integer_id(path.split("/")[1])
    try:
        found = ctx.lead.get("relations", params={"filters": [{"involved": {"operator": "=", "values": [wid]}}]}) or {}
    except op.OpenProjectError as error:
        return Unreadable(f"unreadable ({error.status})")
    return known(found.get("total"))


def run_api_row(n: int, row: dict, ctx: Context, clients: dict, out) -> tuple[str | None, str]:
    """One API v3 row: (pass or fail, the observed status text); (None, "") after an error line."""
    target = re.match(r"work_packages/\{([a-z_]+)\}", row["path"])
    lv = lock_version(ctx, target.group(1)) if target and "{lv}" in (row.get("body") or "") else None
    try:
        path = ctx.fill(row["path"], lv)
        body = opt.prepared(json.loads(ctx.fill(row["body"], lv))) if row.get("body") else None
    except (ValueError, KeyError) as error:
        print(f"error: row {n}: {error}", file=out)
        return None, ""
    before = read_back(ctx, path, row["readback"]) if row.get("readback") else None
    try:
        if row.get("upload"):
            raw, content_type = upload(row["upload"])
            answer = clients[row["role"]].request(row["method"], path, raw=raw, content_type=content_type)
        else:
            answer = clients[row["role"]].request(row["method"], path, body)
        status = clients[row["role"]].last_status
    except op.OpenProjectError as error:
        answer, status, message = None, error.status, error.message
    else:
        message = None
    good = status in row["expect"]
    # a write that succeeds holds what it sent: 18.0.1 answers 200 to a link it does not know and drops it
    # (`version`, 2026-12-07), so a 2xx alone does not prove the row
    dropped = op.dropped_links(body, answer) if good and status and status < 300 and isinstance(body, dict) \
        and isinstance(answer, dict) else []
    if dropped:
        good = False
        status = f"{status}, ignored {', '.join(dropped)}"
    if good and row.get("save") and isinstance(answer, dict):
        ident = integer_id(answer.get("id"))
        if ident is None:
            good, status = False, f"{status}, an id that is not an integer"
        else:
            ctx.saved[row["save"]] = ident
    if good and row.get("status") and isinstance(answer, dict):
        if ctx.status_name(answer) != row["status"]:
            good = False
            status = f"{status}, status {ctx.status_name(answer)}"
    if good and row.get("echo"):   # the answer holds the text sent (never printed)
        if not isinstance(answer, dict):
            good, status = False, f"{status}, the answer is not an object ({row['echo']} not compared)"
        elif read_path(answer, row["echo"]) != sent_value(body, row["echo"]):
            good, status = False, f"{status}, {row['echo']} is not the text sent"
        else:
            status = f"{status}, {row['echo']} as sent"
    if row.get("readback"):   # a refused edit leaves the object as it was, read by the lead before and after
        if message:   # the refusal's own words (a 422 for a permission and for a related pair differ only there)
            status = f"{status} ({mcp.short(message)})"
        after = read_back(ctx, path, row["readback"])
        if isinstance(before, Unreadable):
            good, status = False, f"{status}, read-back blind before the call: {row['readback']} {before}"
        elif isinstance(after, Unreadable):
            good, status = False, f"{status}, read-back blind after the call: {row['readback']} {after}"
        elif before != after:
            good, status = False, f"{status}, wrote: {path} {row['readback']} changed"
        else:
            status = f"{status}, {row['readback']} unchanged"
    code = re.match(r"\d{3}", str(status))
    if not good and row["method"] == "POST" and code and 200 <= int(code.group()) < 300:
        status = f"{status}{created(answer)}"   # a creation that should have been refused: name what it left
    return ("pass" if good else "fail"), str(status)


def keys_matching(value, patterns) -> set[str]:
    """The key names, at any depth, that hold one of the patterns in any case (`mail` finds email, emailAddress)."""
    found = set()
    if isinstance(value, dict):
        for key, inner in value.items():
            if any(p.lower() in str(key).lower() for p in patterns):
                found.add(mcp.short(key))
            found |= keys_matching(inner, patterns)
    elif isinstance(value, list):
        for inner in value:
            found |= keys_matching(inner, patterns)
    return found


def snapshot(ctx: Context, row: dict, arguments: dict) -> dict[str, object]:
    """What a refused writing row could have changed, read through the lead's API v3 client before and after it."""
    facts: dict[str, object] = {}
    tool = row["tool"]

    def work_package(wid):
        wid = integer_id(wid)
        current = ctx.lead.get(f"work_packages/{wid}") or {}
        activities = ctx.lead.get(f"work_packages/{wid}/activities") or {}
        facts[f"work package {wid} lockVersion"] = known(current.get("lockVersion"))
        facts[f"work package {wid} activities"] = known(activities.get("total", activities.get("count")))

    def relations_of(wid):
        wid = integer_id(wid)
        found = ctx.lead.get("relations", params={"filters": [{"involved": {"operator": "=", "values": [wid]}}]}) or {}
        facts[f"relations of work package {wid}"] = known(found.get("total"))

    if tool == "update_work_package":
        work_package(arguments["id"])
    elif tool == "create_work_package_comment":
        work_package(arguments["work_package_id"])
    elif tool == "create_work_package_relation":
        relations_of(arguments["from_work_package_id"])
    elif tool in ("update_work_package_relation", "delete_work_package_relation"):
        rid = integer_id(arguments["id"])
        try:
            relation = ctx.lead.get(f"relations/{rid}") or {}
            links = relation.get("_links") or {}
            facts[f"relation {rid}"] = (mcp.short(relation.get("type")), op.href_id(links.get("from")),
                                        op.href_id(links.get("to")), mcp.short(relation.get("description")))
            relations_of(op.href_id(links.get("from")))
        except op.OpenProjectError as error:
            facts[f"relation {rid}"] = Unreadable(f"unreadable ({error.status})")
    elif tool == "create_work_package":
        subject = str((arguments.get("data") or {}).get("subject"))
        listed = ctx.lead.collection("work_packages", filters=[
            {"project": {"operator": "=", "values": [ctx.saved["sandbox"]]}}, {"status": {"operator": "*", "values": []}}])
        facts["sandbox work packages with this subject"] = sum(w.get("subject") == subject for w in listed)
    return facts


def known(value):
    """A counter or lock version read back: an integer, else Unreadable."""
    return value if isinstance(value, int) and not isinstance(value, bool) else Unreadable("not in the answer")


def check_answer(row: dict, answer: dict, ctx: Context) -> list[str]:
    """What is wrong with an `ok` answer; empty when the row's checks hold."""
    wrong = []
    sent = (row.get("_arguments") or {}).get("data")
    dropped = op.dropped_links(sent, answer) if isinstance(sent, dict) else []
    if dropped:
        wrong.append(f"ignored {', '.join(dropped)}")
    if row.get("status") and ctx.status_name(answer) != row["status"]:
        wrong.append(f"status {ctx.status_name(answer)}")
    if row.get("login") and answer.get("login") != row["login"]:
        wrong.append("another account")   # never the login read: a value
    for pattern in row.get("shows") or []:
        if not keys_matching(answer, [pattern]):
            wrong.append(f"no {pattern} key: the key names are not proven")
    if row.get("hides") and "tool" in row:
        items = answer.get("items")
        own = ctx.role_id(row["role"])
        if not isinstance(items, list):
            wrong.append("no items")
        else:
            others = [i for i in items if isinstance(i, dict) and str(i.get("id")) != own]
            mine = [i for i in items if isinstance(i, dict) and str(i.get("id")) == own]
            if not others:
                wrong.append("no other account listed")
            if not mine:
                wrong.append("the caller's own item is missing")
            for pattern in row["hides"]:
                if mine and not keys_matching(mine[0], [pattern]):
                    wrong.append(f"the caller's own item has no {pattern} key: the key names are not proven")
            shown = keys_matching(others, row["hides"])
            if shown:
                wrong.append(f"{' and '.join(sorted(shown))} of another account shown")
            elif not wrong:
                row["_note"] = f", {len(others)} other account(s) without {' or '.join(row['hides'])}"
    if row.get("hides") and "resource" in row:
        shown = keys_matching(answer, row["hides"])
        if shown:
            wrong.append(f"{' and '.join(sorted(shown))} of another account shown")
    if row.get("save"):
        ident = integer_id(answer.get("id"))
        project = op.href_id(((answer.get("_links") or {}).get("project")))
        if ident is None:
            wrong.append("an id that is not an integer")
        elif row["tool"] == "create_work_package" and project != ctx.saved.get("sandbox"):
            wrong.append("created outside the sandbox")
        elif not wrong:
            ctx.saved[row["save"]] = ident
    return wrong


def run_resource_row(n: int, row: dict, ctx: Context, endpoints: dict, out) -> tuple[str | None, str]:
    template = ctx.templates.get(row["role"], {}).get(row["resource"])
    try:
        variables = json.loads(ctx.fill(row.get("args") or "{}", None))
    except (ValueError, KeyError) as error:
        print(f"error: row {n}: {error}", file=out)
        return None, ""
    uri = template
    for name, value in variables.items():
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(value)):
            print(f"error: row {n}: the value of {name} is not an identifier", file=out)
            return None, ""
        uri = uri.replace("{" + name + "}", str(value))
    outcome = endpoints[row["role"]].read(uri)
    text = outcome.text() if outcome.kind != "empty" else "empty (no content)"
    if outcome.kind not in row["expect"]:
        return "fail", text
    wrong = check_answer(row, outcome.data, ctx) if outcome.kind == "ok" else []
    if wrong:
        return "fail", f"{text}, {'; '.join(wrong)}"
    if outcome.kind == "ok" and row.get("hides"):
        text += f", without {' or '.join(row['hides'])}"
    return "recorded", text


def run_mcp_row(n: int, row: dict, ctx: Context, endpoints: dict, expected: dict, out) -> tuple[str | None, str]:
    """One MCP row: (pass, fail, unconfirmed or recorded, the observed outcome text); (None, "") after an error line."""
    if "resource" in row:
        return run_resource_row(n, row, ctx, endpoints, out)
    args_text = row.get("args") or "{}"
    target = _MCP_TARGET.search(args_text)
    tool = expected["tools"][row["tool"]]
    writing = not tool["read_only"]
    try:
        lv = lock_version(ctx, target.group(1) if target else None) if "{lv}" in args_text else None
        arguments = opt.prepared(json.loads(ctx.fill(args_text, lv)))
        guarded = writing and "refused" in row["expect"] and row["tool"] in READ_BACK
        before = snapshot(ctx, row, arguments) if guarded else {}
    except (ValueError, KeyError, op.OpenProjectError) as error:
        print(f"error: row {n} (MCP {row['tool']}): {mcp.short(error)}", file=out)
        return None, ""
    try:
        outcome = endpoints[row["role"]].call(row["tool"], arguments, tuple(expected.get("refusal_codes") or ()))
    except mcp.McpError as error:
        print(f"error: row {n} (MCP {row['tool']}, as {row['role']}): {mcp.short(error)}; it may have been applied"
              + (f": read back {', '.join(before)}" if before else ""), file=out)
        return None, ""
    try:
        after = snapshot(ctx, row, arguments) if guarded else {}
    except op.OpenProjectError as error:
        print(f"error: row {n} (MCP {row['tool']}): reading back {', '.join(before)}: {mcp.short(error)}", file=out)
        return None, ""
    blind = [f"{key} {value}" for key, value in before.items() if isinstance(value, Unreadable)]
    wrote = [f"{key} {mcp.short(before[key])} -> {mcp.short(after.get(key, 'not read'))}" for key in before
             if before[key] != after.get(key) and not isinstance(before[key], Unreadable)]
    text = outcome.text()
    state = "pass" if outcome.kind in row["expect"] else "fail"
    if outcome.kind == "ok":
        checked = dict(row, _arguments=arguments)
        wrong = check_answer(checked, outcome.data, ctx)
        text += checked.get("_note", "")
        if wrong:
            state, text = "fail", f"{text}, {'; '.join(wrong)}"
        if writing and row["tool"].startswith("create_"):
            text += created(outcome.data)
        elif writing and (state == "fail" or row.get("record")):
            text += created(outcome.data, "deleted" if row["tool"].startswith("delete_") else "changed")
    if wrote:
        text += f", wrote: {'; '.join(wrote)}"
        if outcome.kind != "ok":
            state = "fail"   # answered as a refusal, but it wrote
    if blind and outcome.kind != "ok":
        state, text = "fail", f"{text}, read-back blind before the call: {'; '.join(blind)}"
    if writing and outcome.kind != "ok" and row["tool"] in BLIND:
        text += f", read-back {BLIND[row['tool']]}"
    if state == "pass" and outcome.kind == "refused":
        if row.get("control"):
            state, text = "pending", f"{text}; awaits control row {row['control']}"
            ctx.controlled.setdefault(row["control"], []).append(n)
        elif row.get("reason"):
            if re.search(row["reason"], outcome.message, re.I):
                text += "; reason as expected"
            else:
                state, text = "fail", f"{text}; not the expected reason"
        elif not row.get("record"):
            state = "unconfirmed"
            text = f"refused ({outcome.form}, unconfirmed reason: {outcome.message})"
    if state == "pass" and row.get("record"):
        state = "recorded"
    return state, text


def preflight(ctx: Context, endpoints: dict, expected: dict, data: dict, out) -> list[str]:
    """Each role's endpoint against the expectation and its account, before any row: the differences."""
    problems = []
    want_tools = {name: {"args": sorted(spec["args"]), "read_only": spec["read_only"]}
                  for name, spec in expected["tools"].items()}
    resources = {row["resource"] for row in data["rows"] if "resource" in row}
    ctx.load_accounts()
    for role in ROLES:
        info = endpoints[role].initialize()
        for key in ("name", "version", "protocol"):
            if str(info.get(key)) != str(expected["server"][key]):
                problems.append(f"{role}: server {key} {mcp.short(info.get(key))}, expected {expected['server'][key]}")
        tools = endpoints[role].tools()
        for name in sorted(set(want_tools) - set(tools)):
            problems.append(f"{role}: tool {name} is not offered")
        for name in sorted(set(tools) - set(want_tools)):
            problems.append(f"{role}: tool {mcp.short(name)} is offered and not expected")
        for name in sorted(set(tools) & set(want_tools)):
            if tools[name]["args"] != want_tools[name]["args"]:
                problems.append(f"{role}: {name} takes {', '.join(map(mcp.short, tools[name]['args'])) or 'nothing'}, "
                                f"expected {', '.join(want_tools[name]['args']) or 'nothing'}")
            if tools[name]["read_only"] is not want_tools[name]["read_only"]:
                problems.append(f"{role}: {name} readOnlyHint {tools[name]['read_only']}, "
                                f"expected {want_tools[name]['read_only']}")
        if resources:
            templates = endpoints[role].templates()
            ctx.templates[role] = {name: templates[name] for name in resources if name in templates}
            for name in sorted(resources - set(templates)):
                problems.append(f"{role}: resource template {name} is not offered")
        me = endpoints[role].call("current_user", {})
        if me.kind != "ok" or str(me.data.get("login")) != ctx.logins.get(role) \
                or str(me.data.get("id")) != ctx.roles.get(role):
            problems.append(f"{role}: current_user is not the account of the role's API v3 token")
        print(f"MCP {role}: {mcp.short(info.get('name'))} {mcp.short(info.get('version'))}, protocol "
              f"{mcp.short(info.get('protocol'))}, {len(tools)} tools", file=out)
    return problems


def run(clients: dict[str, op.Client], out, data: dict | None = None, endpoints: dict | None = None,
        expected: dict | None = None) -> int:
    """Run every row. Exit 0 when every row passed or is recorded, 3 when a row is unconfirmed (and none
    unexpected), 2 when one is unexpected, 1 on an error or an abort (one line each). A refused row with a control is
    printed `wait` and settled after the run: confirmed when its control passed, else unconfirmed."""
    expected = expected or load_mcp()
    data = data or load(expected=expected)
    for role in ROLES:
        op.identity(clients[role], admin=False, want=f"a non-administrator account ({TOKEN_ENV[role]})")
    ctx = Context(clients["lead"], data["project"], clients, data.get("sandbox"))
    if mcp_rows(data):
        endpoints = endpoints or {role: mcp.beside(clients[role]) for role in ROLES}
        problems = preflight(ctx, endpoints, expected, data, out)
        if problems:
            for problem in problems:
                print(f"MCP differs: {problem}", file=out)
            print(f"aborted before the first row: the endpoint is not the one {MCP_FILE.name} describes", file=out)
            return 1
    for n, row in enumerate(data["rows"], 1):
        if "tool" in row or "resource" in row:
            label = f"{n:>2} {row['role']:<6} MCP {row.get('tool') or 'resource ' + row['resource']}"
            state, text = run_mcp_row(n, row, ctx, endpoints, expected, out)
        else:
            label = f"{n:>2} {row['role']:<6} {row['method']} {row['path']}"
            state, text = run_api_row(n, row, ctx, clients, out)
        if state is None:
            return 1
        ctx.results[n] = state
        label += f" ({row['why']})" if row.get("why") else ""
        print(f"{PREFIX[state]} {label}: {text} (expected {expected_text(row)})", file=out)
        if state == "fail" and row.get("login"):
            print(f"aborted at row {n}: the {row['role']}'s token is not its account", file=out)
            return 1
    for control, rows in sorted(ctx.controlled.items()):
        passed = ctx.results.get(control) == "pass"
        for n in rows:
            ctx.results[n] = "pass" if passed else "unconfirmed"
        print(f"{'ok  ' if passed else 'open'} control row {control} {'passed' if passed else 'did not pass'}: "
              f"row(s) {', '.join(map(str, rows))} {'confirmed' if passed else 'unconfirmed'}", file=out)
    counts = {state: sum(v == state for v in ctx.results.values()) for state in PREFIX}
    total, tools = len(data["rows"]), mcp_rows(data)
    print(f"checks: {total} row(s) ({total - tools} API v3, {tools} MCP): {counts['pass']} passed, "
          f"{counts['unconfirmed']} unconfirmed, {counts['recorded']} recorded, {counts['fail']} unexpected", file=out)
    rows_in = {state: [str(n) for n, v in sorted(ctx.results.items()) if v == state] for state in ("unconfirmed", "recorded")}
    if rows_in["unconfirmed"] or rows_in["recorded"]:
        print(f"not a full pass: {counts['unconfirmed']} unconfirmed"
              + (f" (row(s) {', '.join(rows_in['unconfirmed'])})" if rows_in["unconfirmed"] else "")
              + (f"; recorded, to be read: row(s) {', '.join(rows_in['recorded'])}" if rows_in["recorded"] else ""), file=out)
    return 2 if counts["fail"] else 3 if counts["unconfirmed"] else 0
