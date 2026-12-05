# Copied unchanged from the doku-plane 0.3.0 release (src/doku_plane/markdown.py): the fake renders
# descriptions exactly as the SDK does (tests/plane-sync.py checks the copy against the installed SDK).
"""A small, safe Markdown → HTML renderer for work-item descriptions, and the comparison of HTML as Plane stores it.

Plane stores ``description_html`` and sanitises it (lxml re-serialisation, then nh3): what it gives back is not
always byte for byte what was sent (a fragment of several blocks comes back wrapped in a ``<div>``, attributes may
be dropped or reordered). :func:`canonical_html` reduces both sides to the same comparable form, so that a
second run sees no change.

Supported Markdown: ATX headings, paragraphs, hard-wrapped lines, ``-``/``*``/``+`` and ``1.`` lists (one level),
fenced code blocks, ``>`` quotes, horizontal rules, inline code, ``**bold**``, ``*italic*``/``_italic_``, and
``[text](https://…)`` links (http, https and mailto only). Everything else is text: HTML in the input is escaped.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_ORDERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_RULE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_SAFE_SCHEMES = ("http://", "https://", "mailto:")


class MarkdownError(RuntimeError):
    """The renderer could not produce safe HTML (an internal error, never caused by input text)."""


_CODE = re.compile(r"`([^`]+)`")
_SLOT = re.compile(r"\x00(\d+)\x00")


def _emphasis(escaped: str) -> str:
    """Bold and italic on escaped text that holds no tag (links and code are placeholders by now)."""
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", escaped)
    return re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])", r"<em>\1</em>", escaped)


def inline(text: str) -> str:
    """Escape, then apply code spans, links, bold and italic. Code spans and links are set aside as placeholders
    first, so that emphasis never reaches into a URL, an attribute or across tags. Placeholders are NUL-delimited
    (NUL is removed from the input first) and none can survive into the output: Plane refuses NUL characters."""
    rendered: list[str] = []  # HTML of each slot
    source: list[str] = []  # the Markdown text it replaced

    def keep(fragment: str, raw: str) -> str:
        rendered.append(fragment)
        source.append(raw)
        return f"\x00{len(rendered) - 1}\x00"

    def expand(value: str, table: list[str]) -> str:
        for _ in range(len(table) + 1):  # slots nest at most as deep as there are slots
            if not _SLOT.search(value):
                break
            value = _SLOT.sub(lambda m: table[int(m.group(1))], value)
        if "\x00" in value:
            # NUL is removed from the input up front, so only an unexpanded placeholder can be left: a bug,
            # which must fail loudly rather than reach Plane as a stray digit.
            raise MarkdownError("internal error: a placeholder was left unexpanded")
        return value

    def code(match: re.Match[str]) -> str:
        return keep(f"<code>{html.escape(match.group(1), quote=False)}</code>", match.group(0))

    def link(match: re.Match[str]) -> str:
        label = match.group(1)
        target = expand(match.group(2), source)  # a code span inside a URL is just text of the URL
        if not target.lower().startswith(_SAFE_SCHEMES):
            return match.group(0)  # not a link: its code spans are expanded with the rest
        label_html = expand(_emphasis(html.escape(label, quote=False)), rendered)
        return keep(f'<a href="{html.escape(target, quote=True)}">{label_html}</a>', expand(match.group(0), source))

    text = text.replace("\x00", "")
    text = _CODE.sub(code, text)
    text = _LINK.sub(link, text)
    return expand(_emphasis(html.escape(text, quote=False)), rendered)


def to_html(markdown: str) -> str:
    """Render Markdown to the HTML Plane's editor expects (block elements, no attributes but ``href``)."""
    lines = (markdown or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[str] = []
    paragraph: list[str] = []
    items: list[str] = []
    list_tag = ""
    quote: list[str] = []
    i = 0

    def flush_paragraph() -> None:
        if paragraph:
            blocks.append("<p>" + "<br>".join(inline(p.strip()) for p in paragraph) + "</p>")
            paragraph.clear()

    def flush_list() -> None:
        nonlocal list_tag
        if items:
            blocks.append(f"<{list_tag}>" + "".join(f"<li><p>{inline(t)}</p></li>" for t in items) + f"</{list_tag}>")
            items.clear()
        list_tag = ""

    def flush_quote() -> None:
        if quote:
            blocks.append("<blockquote>" + to_html("\n".join(quote)) + "</blockquote>")
            quote.clear()

    def flush() -> None:
        flush_paragraph()
        flush_list()
        flush_quote()

    while i < len(lines):
        line = lines[i]
        fence = _FENCE.match(line)
        if fence:
            flush()
            marker = fence.group(1)
            code: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(marker):
                code.append(lines[i])
                i += 1
            blocks.append("<pre><code>" + html.escape("\n".join(code), quote=False) + "</code></pre>")
            i += 1
            continue
        if line.lstrip().startswith(">"):
            flush_paragraph()
            flush_list()
            quote.append(re.sub(r"^\s*>\s?", "", line))
            i += 1
            continue
        flush_quote()
        if not line.strip():
            flush()
        elif _RULE.match(line):
            flush()
            blocks.append("<hr>")
        elif heading := _HEADING.match(line):
            flush()
            level = len(heading.group(1))
            blocks.append(f"<h{level}>{inline(heading.group(2))}</h{level}>")
        elif (bullet := _BULLET.match(line)) or (ordered := _ORDERED.match(line)):
            flush_paragraph()
            tag, text = ("ul", bullet.group(1)) if bullet else ("ol", ordered.group(1))
            if list_tag and list_tag != tag:
                flush_list()
            list_tag = tag
            items.append(text)
        elif items and line.startswith((" ", "\t")):
            items[-1] += " " + line.strip()  # continuation of a list item
        else:
            flush_list()
            paragraph.append(line)
        i += 1
    flush()
    return "".join(blocks)


# ───────────────────────── comparison ─────────────────────────

_VOID = {"br", "hr", "img"}
_TRANSPARENT = {"div", "span", "html", "body"}  # wrappers lxml and editors add or remove
_KEPT_ATTRIBUTES = {"href"}


class _Canonical(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tokens: list[str] = []
        self.pre = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _TRANSPARENT:
            return
        if tag == "pre":
            self.pre += 1
        kept = sorted((k, v or "") for k, v in attrs if k in _KEPT_ATTRIBUTES)
        self.tokens.append("<" + tag + "".join(f" {k}={v}" for k, v in kept) + ">")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag in _TRANSPARENT or tag in _VOID:
            return
        if tag == "pre":
            self.pre = max(0, self.pre - 1)
        self.tokens.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        text = data if self.pre else " ".join(data.split())
        if text.strip():
            if self.tokens and not self.tokens[-1].startswith("<"):
                self.tokens[-1] += text
            else:
                self.tokens.append(text)


def canonical_html(value: str | None) -> str:
    """The structure and text of an HTML fragment: tags without attributes (but ``href``), wrappers dropped,
    whitespace collapsed outside ``<pre>``. ``""`` and Plane's empty ``<p></p>`` are the same."""
    parser = _Canonical()
    parser.feed(value or "")
    parser.close()
    tokens = parser.tokens
    text = "".join(tokens)
    return "" if text in ("<p></p>", "") else text


def same_html(a: str | None, b: str | None) -> bool:
    return canonical_html(a) == canonical_html(b)
