"""The smallest client for OpenProject's native MCP endpoint (TASK-096, docs/guides/openproject-structure.md "MCP").

`POST /mcp` on OpenProject 18.0.1 (Community edition) is a streamable-HTTP MCP server (`openproject_mcp` 1.0.0,
protocol 2025-06-18) that takes an account's ordinary API token as `Authorization: Bearer` and keeps no session
(read live with the role accounts' tokens, 2026-12-07; docs/reference/external/openproject-18-0-1-api-v3-and-administration.md).
A tool acts as the account whose token is sent: the role decides what it may do.

- Identity: the token of the API client it stands beside (`beside(client)`: the same environment variable,
  OPENPROJECT_LEAD_TOKEN, OPENPROJECT_WORKER_TOKEN or OPENPROJECT_READER_TOKEN, the same OPENPROJECT_URL). Never
  printed, never in an error.
- Protocol: JSON-RPC 2.0 over HTTPS POST: `initialize` (then the `notifications/initialized` notification), then
  `tools/call`. An answer is `application/json` or a `text/event-stream` whose `data:` lines carry the message. An
  `Mcp-Session-Id` header, if the server sends one, is sent back; `MCP-Protocol-Version` after initialization.
- Bounds: every request has a timeout and a deadline for the whole answer, an answer is read up to MAX_BYTES, no
  request is retried (a tool call may write) and no redirect is followed for POST (openproject_api.SafeRedirects).
- `call(tool, arguments)` returns an Outcome: `ok` with the tool's structured result, `refused` with the form the
  refusal took, or `unclassified` (never a pass). The forms of a refusal:
  - an HTTP status 403, 404 or 422 (a 401 is the token not accepted, a 429 or 5xx is no answer: unclassified);
  - a JSON-RPC `error` (an unknown tool, a malformed request);
  - a tool result with `isError: true` (the mcp gem's answer to arguments outside the tool's input schema);
  - a tool result whose content is exactly `{"error": "<message>"}` with `isError` false: what every OpenProject
    18.0.1 tool answers when its service refuses (app/services/mcp_tools/base.rb `handle_request`: a Failure becomes
    `{error:}` in an ordinary result; spec/requests/mcp/mcp_tools/*: "The given work package could not be found.",
    a contract's message). Read in the v18.0.1 source, 2026-12-07; not yet seen live.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

import openproject_api as op

PROTOCOL = "2025-06-18"
MAX_BYTES = 4 * 1024 * 1024
DEADLINE = 60.0
CLIENT_INFO = {"name": "homelab-iac-openproject-checks", "version": "1"}
_MESSAGE = re.compile(r"[^\x20-\x7e]")

# The tools of OpenProject 18.0.1's endpoint and their argument names, as tools/list answered the lead, the worker and
# the reader (2026-12-07): name → (read only by its own annotation, argument names).
TOOLS = {
    "create_time_entry": (False, ("data",)),
    "delete_time_entry": (False, ("id",)),
    "search_time_entries": (True, ("id", "page", "spent_since", "spent_until", "user_id", "work_package_id")),
    "update_time_entry": (False, ("data", "id")),
    "create_work_package": (False, ("data",)),
    "create_work_package_comment": (False, ("comment", "internal", "work_package_id")),
    "create_work_package_relation": (False, ("description", "from_work_package_id", "lag", "to_work_package_id", "type")),
    "current_user": (True, ()),
    "delete_work_package_relation": (False, ("id",)),
    "get_work_package_form": (True, ("project_id", "type_id", "work_package_id")),
    "list_statuses": (True, ()),
    "list_types": (True, ()),
    "list_work_package_comments": (True, ("page", "work_package_id")),
    "list_work_package_relations": (True, ("work_package_id",)),
    "search_custom_fields": (True, ("id", "name", "page")),
    "search_custom_field_items": (True, ("custom_field_id", "label")),
    "search_labels": (True, ("name", "page")),
    "search_portfolios": (True, ("identifier", "name", "page", "status_code")),
    "search_programs": (True, ("identifier", "name", "page", "status_code")),
    "search_projects": (True, ("identifier", "name", "page", "status_code")),
    "search_users": (True, ("page", "search_term")),
    "search_versions": (True, ("name", "page", "sharing")),
    "search_work_packages": (True, ("assigned_to_id", "author_id", "id", "label_id", "level_of_detail", "page",
                                    "project_id", "status_id", "subject", "target_version_id", "type_id", "version")),
    "update_work_package": (False, ("data", "id")),
    "update_work_package_relation": (False, ("description", "id", "lag", "type")),
}


class McpError(op.OpenProjectError):
    """The endpoint could not be used at all (initialization refused, no answer): one line, never a token or body."""

    def __init__(self, what: str, status: int | None, detail: str = ""):
        super().__init__("POST", f"/mcp {what}", status, detail=detail)


@dataclass
class Outcome:
    kind: str                     # "ok", "refused" or "unclassified"
    form: str                     # "result", "tool error", "isError", "JSON-RPC error -32600", "HTTP 403", or why not
    data: dict | None = None      # the tool's structured result (ok)
    message: str = ""             # the refusal's message, printable ASCII, at most 120 characters
    status: int | None = field(default=None)

    def text(self) -> str:
        if self.kind == "ok":
            return "ok"
        return f"{self.kind} ({self.form}{': ' + self.message if self.message else ''})"


def short(message) -> str:
    """A server message for one output line: printable ASCII only, bounded (it is the server's text, not ours)."""
    return _MESSAGE.sub("?", str(message or ""))[:120]


def bounded_transport(method: str, url: str, headers: dict, body: bytes | None, timeout: float):
    """urllib with openproject_api's redirect rules, reading at most MAX_BYTES + 1 within DEADLINE seconds."""
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    start = time.monotonic()

    def read(stream) -> bytes:
        data = b""
        while len(data) <= MAX_BYTES:
            if time.monotonic() - start > DEADLINE:
                raise TimeoutError("deadline")
            chunk = stream.read(65536)
            if not chunk:
                break
            data += chunk
        return data

    try:
        with op._OPENER.open(request, timeout=timeout) as answer:  # https URL from configuration
            return answer.status, dict(answer.headers), read(answer)
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers or {}), read(error) if error.fp else b""
    except op.RedirectRefused as error:
        raise McpError("redirect", error.code, detail=f"redirect to {error.target} refused") from None


def _header(headers: dict, name: str) -> str:
    return next((str(v) for k, v in (headers or {}).items() if k.lower() == name.lower()), "")


def messages(headers: dict, body: bytes) -> list:
    """The JSON-RPC messages of one answer: a JSON document, or the `data:` of each event of an event stream."""
    text = body.decode("utf-8")
    if _header(headers, "Content-Type").split(";")[0].strip().lower() == "text/event-stream":
        out, data = [], []
        for line in text.replace("\r\n", "\n").split("\n") + [""]:
            if line.startswith("data:"):
                value = line[5:]
                data.append(value[1:] if value.startswith(" ") else value)   # one leading space is the separator
            elif not line and data:
                out.append(json.loads("\n".join(data)))
                data = []
        return out
    return [json.loads(text)]


def classify(status: int, headers: dict, body: bytes, request_id) -> Outcome:
    """One tools/call answer as ok, refused (and in which form) or unclassified."""
    if len(body) > MAX_BYTES:
        return Outcome("unclassified", f"answer larger than {MAX_BYTES} bytes", status=status)
    if status in (403, 404, 422):
        return Outcome("refused", f"HTTP {status}", status=status)
    if status == 401:
        return Outcome("unclassified", "HTTP 401: the token was not accepted", status=status)
    if status != 200:
        return Outcome("unclassified", f"HTTP {status}", status=status)
    try:
        found = [m for m in messages(headers, body) if isinstance(m, dict) and m.get("id") == request_id]
    except (ValueError, UnicodeDecodeError):
        return Outcome("unclassified", "the answer is not JSON", status=status)
    if len(found) != 1 or found[0].get("jsonrpc") != "2.0":
        return Outcome("unclassified", "no JSON-RPC answer to this request", status=status)
    message = found[0]
    if "error" in message:
        error = message["error"] if isinstance(message["error"], dict) else {}
        code = error.get("code")
        if not isinstance(code, int):
            return Outcome("unclassified", "a JSON-RPC error without a code", status=status)
        return Outcome("refused", f"JSON-RPC error {code}", message=short(error.get("message")), status=status)
    result = message.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("isError", False), bool):
        return Outcome("unclassified", "no tool result", status=status)
    content = result.get("content") if isinstance(result.get("content"), list) else []
    texts = [c.get("text") for c in content if isinstance(c, dict) and c.get("type") == "text"]
    if result.get("isError"):
        return Outcome("refused", "isError", message=short(texts[0] if texts else ""), status=status)
    data = result.get("structuredContent")
    if data is None and len(texts) == 1:   # the response format "content only": the same JSON as text
        try:
            data = json.loads(texts[0])
        except (ValueError, TypeError):
            data = None
    if not isinstance(data, dict):
        return Outcome("unclassified", "no structured result", status=status)
    if set(data) == {"error"}:
        if not isinstance(data["error"], str):
            return Outcome("unclassified", "an error that is not a message", status=status)
        return Outcome("refused", "tool error", message=short(data["error"]), status=status)
    return Outcome("ok", "result", data=data, status=status)


class Client:
    def __init__(self, base: str, authorization: str, transport=None, timeout: float = op.TIMEOUT):
        if not op._URL.match(base):
            raise McpError("configuration", None, detail="OPENPROJECT_URL must be https://host[:port]")
        self.url = base + "/mcp"
        self._authorization = authorization
        self.transport = transport or bounded_transport
        self.timeout = timeout
        self.protocol: str | None = None
        self.session: str | None = None
        self.next_id = 0
        self.calls = 0

    def __repr__(self) -> str:  # never shows the token
        return f"McpClient({self.url!r})"

    def post(self, message: dict) -> tuple[int, dict, bytes]:
        headers = {"Authorization": self._authorization, "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        if self.protocol:
            headers["MCP-Protocol-Version"] = self.protocol
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        self.calls += 1
        try:
            return self.transport("POST", self.url, headers, json.dumps(message).encode("utf-8"), self.timeout)
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as error:
            raise McpError(str(message.get("method")), None,
                           detail=f"{type(error).__name__}; a tool call may have been applied") from None

    def request_id(self) -> str:
        self.next_id += 1
        return f"check-{self.next_id}"

    def initialize(self) -> dict:
        """initialize, then the initialized notification; the server's info (name, version, protocol)."""
        rid = self.request_id()
        status, headers, body = self.post({"jsonrpc": "2.0", "id": rid, "method": "initialize", "params": {
            "protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": CLIENT_INFO}})
        try:
            found = [m for m in messages(headers, body) if isinstance(m, dict) and m.get("id") == rid] \
                if status == 200 and len(body) <= MAX_BYTES else []
        except (ValueError, UnicodeDecodeError):
            found = []
        result = found[0].get("result") if found and isinstance(found[0], dict) else None
        if not isinstance(result, dict) or not isinstance(result.get("protocolVersion"), str):
            raise McpError("initialize", status, detail="no initialize result")
        self.protocol = result["protocolVersion"]
        self.session = _header(headers, "Mcp-Session-Id") or None
        status, _, _ = self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        if not 200 <= status < 300:
            raise McpError("notifications/initialized", status)
        info = result.get("serverInfo") if isinstance(result.get("serverInfo"), dict) else {}
        return {"name": info.get("name"), "version": info.get("version"), "protocol": self.protocol}

    def call(self, tool: str, arguments: dict) -> Outcome:
        if self.protocol is None:
            self.initialize()
        rid = self.request_id()
        status, headers, body = self.post({"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                                           "params": {"name": tool, "arguments": arguments}})
        return classify(status, headers, body, rid)


def beside(api: op.Client, transport=None) -> Client:
    """The MCP client of the same instance and account as an API v3 client (its token, its environment variable).
    The tests' fake transport is shared; urllib's is replaced by the bounded one."""
    if transport is None and api.transport is not op.urllib_transport:
        transport = api.transport
    return Client(api.base, api._bearer, transport=transport, timeout=api.timeout)
