"""Fake doku-plane: the description rendering of the 0.3.0 release (src/doku_plane/sync.py, `DesiredItem`,
`_metadata_value`, `render_description`), copied unchanged so that the fake writes what the SDK writes.
tests/plane-contract.py checks plane_api.render_description against the real package."""
from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Any

from .markdown import inline, to_html


@dataclass(frozen=True)
class DesiredItem:
    external_id: str
    title: str
    description: str = ""
    state: str | None = None
    priority: str = "none"
    labels: tuple[str, ...] = ()
    blocked_by: tuple[str, ...] = ()
    cycle: str | None = None
    module: str | None = None
    metadata: tuple[tuple[str, Any], ...] = ()
    modules: tuple[str, ...] = ()
    done_backed: bool = False


def _metadata_value(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(_metadata_value(v) for v in value if v not in (None, ""))
    if isinstance(value, dict):
        return ", ".join(f"{html.escape(str(k), quote=False)}: {_metadata_value(v)}" for k, v in value.items())
    text = str(value)
    if text.startswith(("https://", "http://")) and " " not in text:
        return f'<a href="{html.escape(text, quote=True)}">{html.escape(text, quote=False)}</a>'
    return html.escape(text, quote=False)


def render_description(item: DesiredItem) -> str:
    """The item's Markdown description as HTML, followed by its metadata as a list (empty values left out)."""
    body = to_html(item.description)
    rows = [(k, v) for k, v in item.metadata if v not in (None, "", [], {})]
    if rows:
        listed = "".join(f"<li><p><strong>{inline(k)}</strong>: {_metadata_value(v)}</p></li>" for k, v in rows)
        body += f"<h3>Metadata</h3><ul>{listed}</ul>"
    return body or "<p></p>"
