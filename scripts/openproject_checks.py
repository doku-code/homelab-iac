"""The permission and transition table (services/openproject/permission-checks.yaml): run it with the lead's, the
worker's and the reader's tokens (`openproject-structure.py checks`, the tests against the fake), and render it for
the structure guide. Every account must be a non-administrator: an administrator passes every permission check and
every workflow, so its answers prove nothing.

Output: one line per row (`ok`/`FAIL`, role, call, observed and expected status; for a row that created something
it should not have, the created object's href, for the administrator to delete); never a token or a body.
"""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

import openproject_api as op
import openproject_text as opt

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ROOT / "services/openproject/permission-checks.yaml"
FORMAT = "homelab-iac-openproject-permission-checks/1"
ROLES = ("lead", "worker", "reader")
TOKEN_ENV = {"lead": "OPENPROJECT_LEAD_TOKEN", "worker": "OPENPROJECT_WORKER_TOKEN", "reader": "OPENPROJECT_READER_TOKEN"}
_PLACEHOLDER = re.compile(r"\{([a-z_]+)(?::([^}]+))?\}")
UPLOAD_CONTENT = b"permission check: a scratch attachment, delete with the scratch work packages\n"
_FILE_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")


def load(path: Path = CHECKS) -> dict:
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("rows"), list):
        raise ValueError(f"{path.name}: not a {FORMAT} file")
    for n, row in enumerate(data["rows"], 1):
        if row.get("role") not in ROLES or row.get("method") not in ("GET", "POST", "PATCH", "DELETE") \
                or not row.get("path") or not row.get("expect"):
            raise ValueError(f"{path.name}: row {n} needs role ({'/'.join(ROLES)}), method, path and expect")
        if "upload" in row and (row["method"] != "POST" or "body" in row or not _FILE_NAME.fullmatch(str(row["upload"]))):
            raise ValueError(f"{path.name}: row {n}: an upload is a POST without a body, its file name [A-Za-z0-9._-]")
    return data


def call_text(row: dict) -> str:
    text = f"`{row['method']} {row['path']}`"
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

    def __init__(self, lead: op.Client, project_identifier: str, clients: dict | None = None):
        self.lead = lead
        self.clients = clients or {}
        self.accounts: dict[str, str] = {}
        project = lead.get(f"projects/{project_identifier}") or {}
        self.saved: dict[str, str] = {"project": str(project.get("id"))}
        self.names = {kind: {str(x.get("name")): x["id"] for x in lead.collection(kind)}
                      for kind in ("statuses", "priorities", "types", "roles")}
        versions = [v for v in lead.collection(f"projects/{project['id']}/versions") if v.get("status") == "open"]
        self.version = f"{op.API}/versions/{versions[0]['id']}" if versions else None

    def href(self, kind: str, name: str) -> str:
        store = {"status": "statuses", "priority": "priorities", "type": "types", "role": "roles"}[kind]
        if name not in self.names[store]:
            raise ValueError(f"{kind} {name!r} does not exist")
        return f"{op.API}/{store}/{self.names[store][name]}"

    def user_id(self, login: str) -> str:
        """The id of one of the roles' accounts, from its own `users/me`: a role without the global permission to
        manage users may not list them (18.0.1: GET users answers 403 to the lead, seen live 2026-12-07)."""
        if not self.accounts:
            for client in self.clients.values():
                me = client.get("users/me") or {}
                self.accounts[str(me.get("login"))] = str(me.get("id"))
        if login not in self.accounts:
            raise ValueError(f"user {login} is none of the accounts the checks run as ({', '.join(sorted(self.accounts))})")
        return self.accounts[login]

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


def upload(file_name: str) -> tuple[opt.Body, str]:
    """A small text file as the multipart body of an attachment upload (metadata, then the file)."""
    name = opt.plain(file_name)
    boundary = uuid.uuid4().hex
    data = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"\r\nContent-Type: application/json\r\n\r\n"
            ).encode() + json.dumps({"fileName": name}).encode() + \
        (f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
         "Content-Type: text/plain\r\n\r\n").encode() + UPLOAD_CONTENT + f"\r\n--{boundary}--\r\n".encode()
    return opt.body(data, name), f"multipart/form-data; boundary={boundary}"


def created(answer) -> str:
    """The href (or id) of what a write created, for a FAIL line: the administrator deletes it."""
    if not isinstance(answer, dict):
        return ""
    href = ((answer.get("_links") or {}).get("self") or {}).get("href")
    return f", created {href}" if href else (f", created id {answer['id']}" if answer.get("id") is not None else "")


def run(clients: dict[str, op.Client], out, data: dict | None = None) -> int:
    """Run every row; 0 when each status is as expected, 2 when not, 1 on an error (one line naming the row)."""
    data = data or load()
    for role in ROLES:
        op.identity(clients[role], admin=False)
    ctx = Context(clients["lead"], data["project"], clients)
    failures = 0
    for n, row in enumerate(data["rows"], 1):
        label = f"{n:>2} {row['role']:<6} {row['method']} {row['path']}" + (f" ({row['why']})" if row.get("why") else "")
        target = re.match(r"work_packages/\{([a-z_]+)\}", row["path"])
        lv = None
        if target and "{lv}" in (row.get("body") or ""):
            lv = (ctx.lead.get(f"work_packages/{ctx.saved[target.group(1)]}") or {}).get("lockVersion")
        try:
            path = ctx.fill(row["path"], lv)
            body = opt.prepared(json.loads(ctx.fill(row["body"], lv))) if row.get("body") else None
        except (ValueError, KeyError) as error:
            print(f"error: row {n}: {error}", file=out)
            return 1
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
            held = op.href_id((answer.get("_links") or {}).get("status"))
            names = {str(v): k for k, v in ctx.names["statuses"].items()}
            if names.get(held) != row["status"]:
                good = False
                status = f"{status}, status {names.get(held)}"
        code = re.match(r"\d{3}", str(status))
        if not good and row["method"] == "POST" and code and 200 <= int(code.group()) < 300:
            status = f"{status}{created(answer)}"   # a creation that should have been refused: name what it left
        failures += not good
        expected = " or ".join(str(c) for c in row["expect"])
        print(f"{'ok  ' if good else 'FAIL'} {label}: {status} (expected {expected})", file=out)
    print(f"checks: {len(data['rows'])} row(s), {failures} unexpected", file=out)
    return 0 if not failures else 2
