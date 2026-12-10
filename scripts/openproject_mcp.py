"""The smallest client for OpenProject's native MCP endpoint (TASK-096, docs/guides/openproject-structure.md "MCP").

`POST /mcp` on OpenProject 18.0.1 (Community edition) is a streamable-HTTP MCP server (`openproject_mcp` 1.0.0,
protocol 2025-06-18) that takes an account's ordinary API token as `Authorization: Bearer` and keeps no session
(read live with the role accounts' tokens, 2026-12-07; docs/reference/external/openproject-18-0-1-api-v3-and-administration.md).
A tool acts as the account whose token is sent: the role decides what it may do.

- Identity: the token of the API client it stands beside (`beside(client)`: the same environment variable,
  OPENPROJECT_LEAD_TOKEN, OPENPROJECT_WORKER_TOKEN or OPENPROJECT_READER_TOKEN, the same OPENPROJECT_URL). Never
  printed, never in an error.
- Protocol: JSON-RPC 2.0 over HTTPS POST: `initialize` (then the `notifications/initialized` notification),
  `tools/list`, `resources/templates/list`, `resources/read`, `tools/call`. An answer is `application/json` or a
  `text/event-stream` whose `data:` lines carry the message. An `Mcp-Session-Id` header, if the server sends one, is
  sent back; `MCP-Protocol-Version` after initialization.
- Bounds: every request has a socket timeout; an answer is read up to MAX_BYTES, and the reading stops once
  DEADLINE seconds have passed (checked between reads, each of which may wait up to the socket timeout: the bound is
  DEADLINE plus one timeout). No request is retried (a tool call may write) and no redirect is followed for POST
  (scripts/http_json.py, through openproject_api).
- `call(tool, arguments, refusal_codes)` returns an Outcome: `ok` with the tool's structured result, `refused`, or
  `unclassified` (never a pass; the reason is named). Only two answers are a refusal:
  - a tool result whose content is exactly `{"error": "<message>"}` with `isError` false: what every OpenProject 18.0.1
    tool answers when the service behind it refuses (app/services/mcp_tools/base.rb `handle_request`; its specs read
    `structuredContent.error`). Read in the v18.0.1 source, 2026-12-07; not yet seen live;
  - a JSON-RPC error whose code is in `refusal_codes` (services/openproject/mcp-18.0.1.yaml: none until one is read
    live).
  Not a refusal, so unclassified: any HTTP status but 200 (a 403 may be a proxy's page, a 404 the transport's
  "session expired"), any other JSON-RPC error (-32700 parse error, -32600 invalid request, -32601 method not found,
  -32602 invalid params or unknown tool, -32603 internal error: a write may have happened before it), `isError: true`
  (arguments outside the tool's input schema), an `error` beside other keys, a message with both a result and an
  error.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

import openproject_api as op

PROTOCOL = "2025-06-18"
MAX_BYTES = 4 * 1024 * 1024
DEADLINE = 60.0
CLIENT_INFO = {"name": "homelab-iac-openproject-checks", "version": "1"}
_UNPRINTABLE = re.compile(r"[^\x20-\x7e]")
JSON_RPC = {-32700: "parse error", -32600: "invalid request", -32601: "method not found",
            -32602: "invalid params or unknown tool", -32603: "internal error"}


class McpError(op.OpenProjectError):
    """The endpoint could not be used (initialization refused, no answer): one line, never a token or a body."""

    def __init__(self, what: str, status: int | None, detail: str = ""):
        super().__init__("POST", f"/mcp {what}", status, detail=detail)


@dataclass
class Outcome:
    kind: str                     # "ok", "refused" or "unclassified"
    form: str                     # "result", "tool error", "JSON-RPC error -32001", or why it is not classified
    data: dict | None = None      # the structured result (ok)
    message: str = ""             # the server's message, printable ASCII, at most 120 characters

    def text(self) -> str:
        if self.kind == "ok":
            return "ok"
        return f"{self.kind} ({self.form}{': ' + self.message if self.message else ''})"


def short(value) -> str:
    """Server text for one output line: printable ASCII only, at most 120 characters (it is not ours)."""
    return _UNPRINTABLE.sub("?", str(value if value is not None else ""))[:120]


def bounded_transport(method: str, url: str, headers: dict, body: bytes | None, timeout: float):
    """urllib with openproject_api's redirect rules, reading at most MAX_BYTES + 1 (see the module's bounds)."""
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


def answer_to(status: int, headers: dict, body: bytes, request_id) -> tuple[dict | None, str]:
    """The JSON-RPC message answering `request_id`, or (None, why not)."""
    if len(body) > MAX_BYTES:
        return None, f"answer larger than {MAX_BYTES} bytes"
    if status == 401:
        return None, "HTTP 401: the token was not accepted"
    if status != 200:
        return None, f"HTTP {status}"
    try:
        found = [m for m in messages(headers, body) if isinstance(m, dict) and m.get("id") == request_id]
    except (ValueError, UnicodeDecodeError):
        return None, "the answer is not JSON"
    if len(found) != 1 or found[0].get("jsonrpc") != "2.0":
        return None, "no JSON-RPC answer to this request"
    if "result" in found[0] and "error" in found[0]:
        return None, "both a result and an error"
    return found[0], ""


def classify(status: int, headers: dict, body: bytes, request_id, refusal_codes=()) -> Outcome:
    """One tools/call answer as ok, refused or unclassified (the module's rules)."""
    message, why = answer_to(status, headers, body, request_id)
    if message is None:
        return Outcome("unclassified", why)
    if "error" in message:
        error = message["error"] if isinstance(message["error"], dict) else {}
        code = error.get("code")
        if not isinstance(code, int) or isinstance(code, bool):
            return Outcome("unclassified", "a JSON-RPC error without a code")
        text = short(error.get("message"))
        if code in refusal_codes:
            return Outcome("refused", f"JSON-RPC error {code}", message=text)
        return Outcome("unclassified", f"JSON-RPC error {code}, {JSON_RPC.get(code, 'not a listed refusal')}", message=text)
    result = message.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("isError", False), bool):
        return Outcome("unclassified", "no tool result")
    content = result.get("content") if isinstance(result.get("content"), list) else []
    texts = [c.get("text") for c in content if isinstance(c, dict) and c.get("type") == "text"]
    if result.get("isError"):
        return Outcome("unclassified", "isError: arguments outside the tool's input schema, not a permission decision",
                       message=short(texts[0] if texts else ""))
    data = result.get("structuredContent")
    if data is None and len(texts) == 1:   # the response format "content only": the same JSON as text
        try:
            data = json.loads(texts[0])
        except (ValueError, TypeError):
            data = None
    if not isinstance(data, dict):
        return Outcome("unclassified", "no structured result")
    if "error" in data:
        if set(data) != {"error"}:
            return Outcome("unclassified", "an error beside other keys")
        if not isinstance(data["error"], str):
            return Outcome("unclassified", "an error that is not a message")
        return Outcome("refused", "tool error", message=short(data["error"]))
    return Outcome("ok", "result", data=data)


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
            raise McpError(str(message.get("method")), None, detail=f"{type(error).__name__}, no answer") from None

    def request(self, method: str, params: dict | None = None) -> tuple[int, dict, bytes, str]:
        self.next_id += 1
        rid = f"check-{self.next_id}"
        message = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            message["params"] = params
        return (*self.post(message), rid)

    def result(self, method: str, params: dict | None = None) -> dict:
        """The result of a request that is not a tool call; anything else raises McpError."""
        status, headers, body, rid = self.request(method, params)
        message, why = answer_to(status, headers, body, rid)
        if message is None or not isinstance(message.get("result"), dict):
            raise McpError(method, status, detail=why or "no result")
        return message["result"]

    def initialize(self) -> dict:
        """initialize, then the initialized notification; the server's name, version and protocol."""
        status, headers, body, rid = self.request("initialize", {
            "protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": CLIENT_INFO})
        message, why = answer_to(status, headers, body, rid)
        result = message.get("result") if message else None
        if not isinstance(result, dict) or not isinstance(result.get("protocolVersion"), str):
            raise McpError("initialize", status, detail=why or "no initialize result")
        self.protocol = result["protocolVersion"]
        self.session = _header(headers, "Mcp-Session-Id") or None
        status, _, _ = self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        if not 200 <= status < 300:
            raise McpError("notifications/initialized", status)
        info = result.get("serverInfo") if isinstance(result.get("serverInfo"), dict) else {}
        return {"name": info.get("name"), "version": info.get("version"), "protocol": self.protocol}

    def pages(self, method: str, key: str, limit: int = 20) -> list:
        """Every item of a paginated list (`nextCursor`), at most `limit` pages."""
        items, cursor = [], None
        for _ in range(limit):
            result = self.result(method, {"cursor": cursor} if cursor else {})
            if not isinstance(result.get(key), list):
                raise McpError(method, 200, detail=f"no {key}")
            items += result[key]
            cursor = result.get("nextCursor")
            if not cursor:
                return items
        raise McpError(method, 200, detail=f"more than {limit} pages")

    def tools(self) -> dict[str, dict]:
        """tools/list: name → {"args": its input-schema property names, sorted; "read_only": its readOnlyHint
        annotation (None when absent or not a boolean)}."""
        out = {}
        for tool in self.pages("tools/list", "tools"):
            tool = tool if isinstance(tool, dict) else {"name": tool}
            schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {}
            properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
            hint = (tool.get("annotations") or {}).get("readOnlyHint") if isinstance(tool.get("annotations"), dict) else None
            out[str(tool.get("name"))] = {"args": sorted(properties), "read_only": hint if isinstance(hint, bool) else None}
        return out

    def templates(self) -> dict[str, str]:
        """resources/templates/list: name → URI template."""
        return {str(t.get("name")): str(t.get("uriTemplate")) for t in self.pages("resources/templates/list", "resourceTemplates")
                if isinstance(t, dict)}

    def read(self, uri: str) -> Outcome:
        """resources/read: `ok` with the one JSON document read, `empty` when the server answers no content (a
        resource the account may not see answers that on 18.0.1, app/services/mcp_resources.rb), else unclassified."""
        status, headers, body, rid = self.request("resources/read", {"uri": uri})
        message, why = answer_to(status, headers, body, rid)
        if message is None:
            return Outcome("unclassified", why)
        if "error" in message:
            error = message["error"] if isinstance(message["error"], dict) else {}
            return Outcome("unclassified", f"JSON-RPC error {short(error.get('code'))}", message=short(error.get("message")))
        contents = (message.get("result") or {}).get("contents") if isinstance(message.get("result"), dict) else None
        if contents == []:
            return Outcome("empty", "no content")
        if not isinstance(contents, list) or len(contents) != 1 or not isinstance(contents[0], dict):
            return Outcome("unclassified", "not one content")
        try:
            data = json.loads(contents[0].get("text") or "")
        except (ValueError, TypeError):
            return Outcome("unclassified", "the content is not JSON")
        return Outcome("ok", "result", data=data) if isinstance(data, dict) else Outcome("unclassified", "not an object")

    def call(self, tool: str, arguments: dict, refusal_codes=()) -> Outcome:
        if self.protocol is None:
            self.initialize()
        status, headers, body, rid = self.request("tools/call", {"name": tool, "arguments": arguments})
        return classify(status, headers, body, rid, refusal_codes)


def beside(api: op.Client, transport=None) -> Client:
    """The MCP client of the same instance and account as an API v3 client (its token, its environment variable).
    The tests' fake transport is shared; urllib's is replaced by the bounded one."""
    if transport is None and api.transport is not op.urllib_transport:
        transport = api.transport
    return Client(api.base, api._bearer, transport=transport, timeout=api.timeout)
