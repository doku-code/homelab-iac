"""The permission and transition table (services/openproject/permission-checks.yaml): run it with the lead's, the
worker's and the reader's tokens (`openproject-structure.py checks`, the tests against the fake), and render it for
the structure guide. Every account must be a non-administrator: an administrator passes every permission check and
every workflow, so its answers prove nothing.

Two kinds of row, one table: an API v3 call (method, path, body; the status code is compared) and an MCP tool call
through OpenProject's native endpoint (tool, arguments; `ok` or `refused` is compared: scripts/openproject_mcp.py
classifies the answer and names the form a refusal took, and an answer it cannot classify fails the row).

Output: one line per row (`ok`/`FAIL`, role, call, observed and expected outcome; for a row that created or changed
something it should not have, the object's href, for the administrator to delete); never a token or a body.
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
FORMAT = "homelab-iac-openproject-permission-checks/1"
ROLES = ("lead", "worker", "reader")
TOKEN_ENV = {"lead": "OPENPROJECT_LEAD_TOKEN", "worker": "OPENPROJECT_WORKER_TOKEN", "reader": "OPENPROJECT_READER_TOKEN"}
_PLACEHOLDER = re.compile(r"\{([a-z_]+)(?::([^}]+))?\}")
UPLOAD_CONTENT = b"permission check: a scratch attachment, delete with the scratch work packages\n"
_FILE_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")
OUTCOMES = ("ok", "refused")
# An MCP row: role, tool, args (JSON with placeholders), expect (ok and/or refused), and for an `ok` answer: `save`
# (keep its id), `status` (the work package's status), `login` (current_user is this account), `hides` (search_users:
# no other account's item holds these keys; asserted on the keys, a value is never printed).
_MCP_KEYS = {"role", "tool", "args", "expect", "why", "save", "status", "login", "hides"}
# the work package an MCP row's {lv} is read from: its `id` or `work_package_id` argument
_MCP_TARGET = re.compile(r'"(?:id|work_package_id)":\s*\{([a-z_]+)\}')


def load(path: Path = CHECKS) -> dict:
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("rows"), list):
        raise ValueError(f"{path.name}: not a {FORMAT} file")
    for n, row in enumerate(data["rows"], 1):
        if "tool" in row:
            check_mcp_row(path, n, row)
            continue
        if row.get("role") not in ROLES or row.get("method") not in ("GET", "POST", "PATCH", "DELETE") \
                or not row.get("path") or not row.get("expect"):
            raise ValueError(f"{path.name}: row {n} needs role ({'/'.join(ROLES)}), method, path and expect")
        if "upload" in row and (row["method"] != "POST" or "body" in row or not _FILE_NAME.fullmatch(str(row["upload"]))):
            raise ValueError(f"{path.name}: row {n}: an upload is a POST without a body, its file name [A-Za-z0-9._-]")
    return data


def check_mcp_row(path: Path, n: int, row: dict):
    tool = mcp.TOOLS.get(row.get("tool"))
    if row.get("role") not in ROLES or tool is None or not row.get("expect") \
            or not set(row["expect"]) <= set(OUTCOMES) or set(row) - _MCP_KEYS:
        raise ValueError(f"{path.name}: row {n} needs role, a tool of the endpoint and expect (ok, refused), and holds "
                         f"only {', '.join(sorted(_MCP_KEYS))}")
    # the argument names (placeholders filled with a number): a name the tool does not take fails here, offline
    names = json.loads(_PLACEHOLDER.sub("0", row.get("args") or "{}"))
    if not isinstance(names, dict) or not set(names) <= set(tool[1]):
        raise ValueError(f"{path.name}: row {n}: {row['tool']} takes {', '.join(tool[1]) or 'no argument'} only")


def mcp_rows(data: dict) -> int:
    return sum("tool" in row for row in data["rows"])


def call_text(row: dict) -> str:
    text = f"MCP `{row['tool']}`" if "tool" in row else f"`{row['method']} {row['path']}`"
    return text + (f" ({row['why']})" if row.get("why") else "")


def table(data: dict | None = None) -> str:
    """The guide's table, in the rows' order."""
    data = data or load()
    lines = ["| # | Role | Call | Expected |", "|---|---|---|---|"]
    for n, row in enumerate(data["rows"], 1):
        expected = " or ".join(str(c) for c in row["expect"]) + (f", status {row['status']}" if row.get("status") else "")
        lines.append(f"| {n} | {row['role']} | {call_text(row)} | {expected} |")
    return "\n".join(lines) + "\n"


class Context:
    """Ids and hrefs the rows refer to, resolved through the lead's client."""

    def __init__(self, lead: op.Client, project_identifier: str, clients: dict | None = None,
                 sandbox_identifier: str | None = None):
        self.lead = lead
        self.clients = clients or {}
        self.accounts: dict[str, str] = {}
        self.roles: dict[str, str] = {}   # role → its account's id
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
        """Each role account's id, from its own `users/me`: a role without the global permission to manage users
        may not list them (18.0.1: GET users answers 403 to the lead, seen live 2026-12-07)."""
        if not self.accounts:
            for role, client in self.clients.items():
                me = client.get("users/me") or {}
                self.accounts[str(me.get("login"))] = self.roles[role] = str(me.get("id"))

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
        return {str(v): k for k, v in self.names["statuses"].items()}.get(held)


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
    """The href (or id) of what a write created or changed, for a FAIL line: the administrator deletes it."""
    if not isinstance(answer, dict):
        return ""
    href = ((answer.get("_links") or {}).get("self") or {}).get("href")
    return f", {verb} {href}" if href else (f", {verb} id {answer['id']}" if answer.get("id") is not None else "")


def lock_version(ctx: Context, saved_key: str | None):
    if not saved_key or saved_key not in ctx.saved:
        return None
    return (ctx.lead.get(f"work_packages/{ctx.saved[saved_key]}") or {}).get("lockVersion")


def run_api_row(n: int, row: dict, ctx: Context, clients: dict, out) -> tuple[bool | None, str]:
    """One API v3 row: (as expected, the observed status text); (None, "") after an error line."""
    target = re.match(r"work_packages/\{([a-z_]+)\}", row["path"])
    lv = lock_version(ctx, target.group(1)) if target and "{lv}" in (row.get("body") or "") else None
    try:
        path = ctx.fill(row["path"], lv)
        body = opt.prepared(json.loads(ctx.fill(row["body"], lv))) if row.get("body") else None
    except (ValueError, KeyError) as error:
        print(f"error: row {n}: {error}", file=out)
        return None, ""
    try:
        if row.get("upload"):
            raw, content_type = upload(row["upload"])
            answer = clients[row["role"]].request(row["method"], path, raw=raw, content_type=content_type)
        else:
            answer = clients[row["role"]].request(row["method"], path, body)
        status = clients[row["role"]].last_status
    except op.OpenProjectError as error:
        answer, status = None, error.status
    good = status in row["expect"]
    # a write that succeeds holds what it sent: 18.0.1 answers 200 to a link it does not know and drops it
    # (`version`, 2026-12-07), so a 2xx alone does not prove the row
    dropped = op.dropped_links(body, answer) if good and status and status < 300 and isinstance(body, dict) \
        and isinstance(answer, dict) else []
    if dropped:
        good = False
        status = f"{status}, ignored {', '.join(dropped)}"
    if good and row.get("save") and isinstance(answer, dict):
        ctx.saved[row["save"]] = str(answer.get("id"))
    if good and row.get("status") and isinstance(answer, dict):
        if ctx.status_name(answer) != row["status"]:
            good = False
            status = f"{status}, status {ctx.status_name(answer)}"
    code = re.match(r"\d{3}", str(status))
    if not good and row["method"] == "POST" and code and 200 <= int(code.group()) < 300:
        status = f"{status}{created(answer)}"   # a creation that should have been refused: name what it left
    return good, str(status)


def run_mcp_row(n: int, row: dict, ctx: Context, endpoints: dict, out) -> tuple[bool | None, str]:
    """One MCP row: (as expected, the observed outcome text); (None, "") after an error line."""
    args_text = row.get("args") or "{}"
    target = _MCP_TARGET.search(args_text)
    lv = lock_version(ctx, target.group(1) if target else None) if "{lv}" in args_text else None
    try:
        arguments = opt.prepared(json.loads(ctx.fill(args_text, lv)))
    except (ValueError, KeyError) as error:
        print(f"error: row {n}: {error}", file=out)
        return None, ""
    outcome = endpoints[row["role"]].call(row["tool"], arguments)
    good = outcome.kind in row["expect"]
    text = outcome.text()
    answer = outcome.data
    if good and outcome.kind == "ok":
        sent = arguments.get("data") if isinstance(arguments.get("data"), dict) else None
        dropped = op.dropped_links(sent, answer) if sent else []
        if dropped:
            good, text = False, f"{text}, ignored {', '.join(dropped)}"
        if row.get("status") and ctx.status_name(answer) != row["status"]:
            good, text = False, f"{text}, status {ctx.status_name(answer)}"
        if row.get("login") and answer.get("login") != row["login"]:
            good, text = False, f"{text}, another account"   # never the login read: a value
        if row.get("hides"):
            items = answer.get("items")
            if not isinstance(items, list):
                good, text = False, f"{text}, no items"
            else:
                own = ctx.role_id(row["role"])
                others = [i for i in items if isinstance(i, dict) and str(i.get("id")) != own]
                shown = sorted({key for i in others for key in row["hides"] if key in i})
                if shown:
                    good, text = False, f"{text}, {' and '.join(shown)} of another account shown"
                else:
                    text = f"{text}, {len(others)} other account(s) without {' or '.join(row['hides'])}"
        if good and row.get("save"):
            ctx.saved[row["save"]] = str(answer.get("id"))
    if not good and outcome.kind == "ok":
        # a write that should have been refused: name what it left
        verb = "created" if row["tool"].startswith("create_") else \
            "deleted" if row["tool"].startswith("delete_") else "changed"
        if not mcp.TOOLS[row["tool"]][0]:
            text = f"{text}{created(answer, verb)}"
    return good, text


def run(clients: dict[str, op.Client], out, data: dict | None = None, endpoints: dict | None = None) -> int:
    """Run every row; 0 when each outcome is as expected, 2 when not, 1 on an error (one line naming the row)."""
    data = data or load()
    for role in ROLES:
        op.identity(clients[role], admin=False)
    ctx = Context(clients["lead"], data["project"], clients, data.get("sandbox"))
    if mcp_rows(data):
        endpoints = endpoints or {role: mcp.beside(clients[role]) for role in ROLES}
        for role in ROLES:
            info = endpoints[role].initialize()
            print(f"MCP {role}: {mcp.short(info.get('name'))} {mcp.short(info.get('version'))}, "
                  f"protocol {mcp.short(info.get('protocol'))}", file=out)
    failures = 0
    for n, row in enumerate(data["rows"], 1):
        if "tool" in row:
            label = f"{n:>2} {row['role']:<6} MCP {row['tool']}"
            good, text = run_mcp_row(n, row, ctx, endpoints, out)
        else:
            label = f"{n:>2} {row['role']:<6} {row['method']} {row['path']}"
            good, text = run_api_row(n, row, ctx, clients, out)
        if good is None:
            return 1
        label += f" ({row['why']})" if row.get("why") else ""
        failures += not good
        expected = " or ".join(str(c) for c in row["expect"])
        print(f"{'ok  ' if good else 'FAIL'} {label}: {text} (expected {expected})", file=out)
    total, tools = len(data["rows"]), mcp_rows(data)
    print(f"checks: {total} row(s) ({total - tools} API v3, {tools} MCP), {failures} unexpected", file=out)
    return 0 if not failures else 2
