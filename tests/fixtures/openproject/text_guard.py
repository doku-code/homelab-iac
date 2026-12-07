"""A client for the tests that refuses a write whose text fields did not pass through scripts/openproject_text.py
(plain, neutral or gfm): every POST and PATCH of the structure tool, the migration and the permission checks goes
through it, so a text sent raw fails the test that sends it (a marker type, not a grep)."""
from __future__ import annotations

import openproject_api as op
import openproject_mcp
import openproject_text as opt


class GuardedClient(op.Client):
    checked = 0   # the writes seen, across clients (a test can show the guard ran)

    def request(self, method, path, payload=None, params=None, raw=None, content_type=None, accept_json=True):
        if method in ("POST", "PATCH", "PUT") and raw is not None:
            bad = opt.unchecked_body(raw)
            if bad:
                raise AssertionError(f"{method} {path}: raw body sent unchecked: {', '.join(bad)}")
            GuardedClient.checked += 1
        if method in ("POST", "PATCH", "PUT") and payload is not None:
            bad = opt.unchecked(payload)
            if bad:
                raise AssertionError(f"{method} {path}: text sent without plain(), neutral() or gfm(): {', '.join(bad)}")
            GuardedClient.checked += 1
        return super().request(method, path, payload, params=params, raw=raw, content_type=content_type,
                               accept_json=accept_json)


class GuardedMcpClient(openproject_mcp.Client):
    """The same refusal for an MCP tool call (TASK-096): its arguments' text (a subject, a comment) must have passed
    plain() or gfm(), as an API v3 payload's."""

    def call(self, tool, arguments, refusal_codes=()):
        bad = opt.unchecked(arguments)
        if bad:
            raise AssertionError(f"MCP {tool}: text sent without plain(), neutral() or gfm(): {', '.join(bad)}")
        GuardedClient.checked += 1
        return super().call(tool, arguments, refusal_codes)


def guarded_beside(api) -> GuardedMcpClient:
    return GuardedMcpClient(api.base, api._bearer, transport=api.transport, timeout=api.timeout)
