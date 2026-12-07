"""Every text the DokuLab tools send to OpenProject passes through one of three functions, chosen by its format, and
comes out as `Text` (a str marking that it did): the tests' client refuses a write whose text fields are plain str.

- `plain(text)`: a single-line field OpenProject does not format (a subject, a name, a custom field value): control
  characters and line breaks become spaces.
- `neutral(text)`: untrusted text (from Plane) placed inside Markdown: it renders as its characters, nothing else.
- `gfm(markdown)`: a GitHub-flavoured Markdown document of ours (a task description, a note we compose): its
  Markdown stays, but outside code spans, fenced code blocks and link destinations nothing becomes an OpenProject
  link, macro, mention or HTML element.

gfm()'s rule (rule A, TASK-095 round 5): it protects only (i) a fenced block whose opening fence has no indentation
(closed by a fence of 0 to 3 spaces); (ii) a code span on one line, in a paragraph without `](`, `]:` or an
unescaped `|`, whose per-paragraph pairing (CommonMark) equals the per-line pairing on every line; (iii) nothing
else. A bare URL is rewritten as an explicit `<url>` autolink only when it is a strict URL (http or https, none of
`*_~,<>` backtick, quote, backslash or whitespace, not ending in punctuation) whose text holds no link form, mention or
macro as neutral() finds them in text (OpenProject's link matcher reads an autolink's text: on 18.0.1 `<https://x-#12>`
became a link to `https://x-` and a work package link `#12`; an explicit `<url>` is judged the same); a link
`[text](dest "title")` keeps
its destination only if that is a strict URL or a relative path or `#anchor` of `[A-Za-z0-9._~/#?=&%-]` not starting
with `//` or with `/` and a backslash, has no backtick and the document defines no reference (`]:`), and only if the
destination is inert like a kept URL (no link form, `@`, `{{` or `[[`: a relative `#12` or `user#4` is never kept),
its title has no backslash before its closing quote and its line holds no unescaped `|` (a table row splits there
first): whenever CommonMark may read no link, the destination is text, so it must be harmless as text. 18.0.1's
renderer (comrak) takes the longest title it can: `[x](#12 "a\\") … "` stretched the title and linked `(#12`,
`[a](/u "t\\\\") x "y"` may stretch it whatever the count of backslashes (TASK-095 review rounds 1 and 2). A relative
destination starting with `www.` (any case) is never kept: as text it autolinks. Text and title are escaped, and any
other construct is escaped as text. A kept URL or destination holds no character reference: an
`&` only as a query separator followed by `name=` ([A-Za-z0-9_.-]+). An image is never kept: its `[` is escaped and
it stays text. Everything else is escaped. Cost, accepted: a visible `!` or `&lt;` in some code and odd links.

A form after `_` gets its `!` too (an unescaped `_` may vanish as emphasis: `_#12_` linked #12 on 18.0.1; the visible
`!` is the accepted cost). What stays text must not become a link by another way (TASK-095, OpenProject 18.0.1 on 2026-12-07): every `](` and
`]:` that does not open a kept link is escaped (a backslash before the `]`), so no inline link, reference definition or reference link forms
from a construct the link pattern does not recognise (a pointy destination, a backtick in a destination or title); and
every `http:`, `https:`, `ftp:` scheme and `www.` left as text gets a WORD JOINER before its `:` or `.` (OpenProject
autolinks bare URLs in text, as GitHub does), and every `@` one after it (cmark-gfm's e-mail autolink takes `-`, `.` and
`_` after the `@`: `a@-x.example` became a mailto: link on 18.0.1), in gfm() and in neutral().

The WORD JOINER's costs, accepted: a URL, address or `{{…}}` copied from the rendered page carries the invisible
U+2060; a search for `a@x.example` or `https://` misses the text; a manual edit in OpenProject's editor may strip it
(the text is then live: the next migrate run's verify reports the change, its SHA-256 covers the joiner). Not
observed: whether OpenProject's storage and its editor keep U+2060 byte for byte; the lead reads it back with the
API (`description.raw` of the text check's work package holds `\\u2060`) or the dump's `gfm` against its `html`.

The forms escaped (docs/reference/external/openproject-18-0-1-api-v3-and-administration.md, from the 18.0.1 user
guide "Links to OpenProject resources" and "Macros"): `#12`, `##12`, `###12`, `version#3`, `version:"…"`,
`project#`, `project:"…"`, `attachment:…`, `meeting#`, `document#`, `user#4`, `user:"…"`, `message#`, `r43`,
`commit:…`, `source:"…"`, the `workPackageValue:`/`workPackageLabel:`/`projectValue:`/`projectLabel:` macros: the
documented `!` prefix ("`!#12` will prevent linking"). `{{…}}`, double-bracket wiki links and `@name`: a WORD
JOINER (U+2060, invisible) between the characters (no escape is documented). HTML: `<` as `&lt;`, `&` as `&amp;` but in `&amp;`, `&lt;`, `&gt;`, `&quot;` (and in `neutral`
every Markdown punctuation character escaped too). Observed on 18.0.1 (2026-12-07, the lead's text check runs and
probe 3): `!` after `\\#` is honoured; the WORD JOINER stops autolinks (also after `@`); `\\](` makes no link; code
spans and unindented fences link nothing; a bare `https://x.example/a#12` is one link to that URL. Not verified: that
storage and the editor keep U+2060, and that four leading spaces still make a code block.
"""
from __future__ import annotations

import re

WORD_JOINER = "⁠"
_PREFIXES = ("version|project|attachment|meeting|document|user|message|commit|source|export|wiki|group|view|"
             "work_package|wp|workPackageValue|workPackageLabel|projectValue|projectLabel")
# A link form at the start of a word: not after an ASCII letter or digit, or `!`, in the text as it renders. `_` does
# not count as a letter: in gfm() an unescaped `_` may vanish as an emphasis delimiter and leave the form at the start
# of a text node (18.0.1, 2026-12-07: `_#12_` and `_x_#12` linked #12), so a form after it gets its `!` too; neutral()
# escapes every `_` (`\_#12` stayed text live) and follows the same rule, so both functions agree.
# In raw text (neutral) the rendered text is the raw text. In Markdown source (gfm) a backslash escape renders as the
# character alone (`\#12` is `#12`, `user\#4` is `user#4`): the forms are matched with their escapes, and the
# character before an escaping backslash is the one that counts.
_RAW_FORM = re.compile(r"(?<![A-Za-z0-9!])((?:#{1,3}\d)|(?:(?:" + _PREFIXES + r")(?:#|:))|(?:r\d+(?![A-Za-z0-9])))", re.IGNORECASE)
_MD_FORM = re.compile(r"(?:\\?#){1,3}\d|(?:" + _PREFIXES + r")\\?(?:#|:)|r\d+(?![A-Za-z0-9])", re.IGNORECASE)
_JOINED = re.compile(r"(\{\{|\}\}|\[\[|\]\]|@(?!\u2060))")
# a scheme or `www.` OpenProject would autolink in text (an escaped `\:` or `\.` renders as the character alone)
_AUTOLINKED = re.compile(r"(?:https?|ftp)(?=\\?:)|www(?=\\?\.)", re.IGNORECASE)
_PUNCTUATION = re.compile(r"([\\`*_{}\[\]()#+\-.!|~:\"'=^$%/?,])")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
_ASCII_PUNCTUATION = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
# rule A: a strict URL, a relative destination, a link construct (no backtick in it), an explicit autolink
_STRICT_URL = re.compile(r"https?://[^\s*_~,<>`'\"\\|]+")
_URL_TRAILING = "".join(sorted(_ASCII_PUNCTUATION - set("/")))
_RELATIVE = re.compile(r"[A-Za-z0-9._~/#?=&%-]+")
_QUERY_PAIR = re.compile(r"&[A-Za-z0-9_.-]+=")
_LINK = re.compile(r"\[(?P<text>[^\[\]\n`]*)\]\((?P<dest>[^\s()<>`\"]*)(?P<title>[ \t]+\"[^\"\n`]*\")?\)")
_AUTOLINK = re.compile(r"<(?P<url>https?://[^\s<>]+)>")
_AMPERSAND = re.compile(r"&(?!(?:amp|lt|gt|quot);)")
_FENCE = re.compile(r"^(`{3,}|~{3,})")          # an opening fence: no indentation at all (rule A (i))
_CLOSING_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")


class Text(str):
    """A str that passed plain(), neutral() or gfm(); `kind` names which."""

    kind = "plain"


def _mark(value: str, kind: str) -> Text:
    text = Text(value)
    text.kind = kind
    return text


def plain(text) -> Text:
    return _mark(_CONTROL.sub(" ", str(text if text is not None else "")).strip(), "plain")


def _joined(value: str) -> str:
    """A WORD JOINER inside `{{`, `}}`, `[[`, `]]` and after every `@` (none already after it: idempotent)."""
    return _JOINED.sub(lambda m: m.group(1)[0] + WORD_JOINER + m.group(1)[1:], value)


def _not_autolinked(value: str) -> str:
    """A WORD JOINER after each scheme or `www` in text: the URL reads the same and is no autolink."""
    return _AUTOLINKED.sub(lambda m: m.group(0) + WORD_JOINER, value)


def _inert_url(url: str) -> bool:
    """A URL or link destination whose text, should it render as text or as a link's text, holds nothing OpenProject's
    matchers would turn into a link, mention or macro (the test neutral() applies to text: a form not after an ASCII
    letter, digit or `!`; no `{{`, `[[` or `@`). A kept destination is text whenever CommonMark does not read the
    construct as the link gfm() saw (18.0.1, 2026-12-07: `[x](#12 "a\")` rendered `(#12` as a work package link)."""
    return not _RAW_FORM.search(url) and not _JOINED.search(url)


def _closed_brackets(value: str) -> str:
    """Every `]` directly before `(` or `:` escaped: no inline link or reference definition can form from text."""
    return "".join("\\]" if char == "]" and value[i + 1:i + 2] in ("(", ":") and value[i + 1:i + 2]
                   and _backslashes_before(value, i) % 2 == 0 else char for i, char in enumerate(value))


def neutral(text) -> Text:
    """Untrusted text as inline Markdown that renders as the text: no element, mention, macro or link."""
    value = str(text if text is not None else "").replace("\r\n", "\n").replace("\r", "\n")
    value = _RAW_FORM.sub(lambda m: "!" + m.group(1), _not_autolinked(_joined(value)))
    value = _PUNCTUATION.sub(r"\\\1", value)
    return _mark(value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"), "neutral")


def quoted(text) -> Text:
    """Untrusted text as a Markdown block quote, line by line, each line neutral."""
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")   # a lone CR ends a line too
    return _mark("\n".join(f"> {neutral(line)}" if line.strip() else ">" for line in lines), "neutral")


def _md_forms(segment: str) -> str:
    out, last = [], 0
    for match in _MD_FORM.finditer(segment):
        before = segment[match.start() - 1] if match.start() else ""
        if before == "\\" and match.start() >= 2:   # an escaped character renders alone: look before the escape
            before = segment[match.start() - 2]
        if before and ((before.isascii() and before.isalnum()) or before == "!"):
            continue
        out += [segment[last:match.start()], "!"]
        last = match.start()
    return "".join(out + [segment[last:]])


def _inline(segment: str) -> str:
    # `&` first: an entity (`&#35;12` renders as #12, `user&#35;4` as user#4) becomes its literal text; the four
    # that can only render `&`, `<`, `>` and `"` (what neutral() writes) are kept, so gfm(neutral(x)) == neutral(x)
    return _closed_brackets(_not_autolinked(_md_forms(_joined(_AMPERSAND.sub("&amp;", segment))))).replace("<", "&lt;")


def _backslashes_before(text: str, pos: int) -> int:
    count = 0
    while pos - count > 0 and text[pos - count - 1] == "\\":
        count += 1
    return count


def code_spans(text: str) -> list[tuple[int, int]]:
    """CommonMark's code span pairing over `text` alone: [(start, end) with the backtick strings]. A backslash
    escapes one backtick outside a span; a run of N backticks closes at the next run of exactly N, else it is
    literal. Nothing else of CommonMark is modelled (rule A uses it only where nothing else can interfere)."""
    spans: list[tuple[int, int]] = []
    i, n = 0, len(text)
    while i < n:
        if text[i] == "\\" and i + 1 < n and text[i + 1] in _ASCII_PUNCTUATION:
            i += 2
            continue
        if text[i] != "`":
            i += 1
            continue
        j = i
        while j < n and text[j] == "`":
            j += 1
        k, closer = j, None
        while k < n:
            if text[k] != "`":
                k += 1
                continue
            m = k
            while m < n and text[m] == "`":
                m += 1
            if m - k == j - i:
                closer = m
                break
            k = m
        if closer is None:
            i = j
            continue
        spans.append((i, closer))
        i = closer
    return spans


def _unescaped_pipe(text: str) -> bool:
    return any(char == "|" and _backslashes_before(text, i) % 2 == 0 for i, char in enumerate(text))


def paragraph_spans(paragraph: str) -> list[tuple[int, int]]:
    """Rule A (ii): the code spans protected in one paragraph (consecutive non-blank lines outside a protected
    fence): none if it holds `](`, `]:` or an unescaped `|`, or if the per-paragraph pairing differs from the
    per-line pairing on any line; otherwise the spans, each on one line."""
    if "](" in paragraph or "]:" in paragraph or _unescaped_pipe(paragraph):
        return []
    per_line, offset = [], 0
    for line in paragraph.split("\n"):
        per_line += [(offset + a, offset + b) for a, b in code_spans(line)]
        offset += len(line) + 1
    whole = code_spans(paragraph)
    return whole if whole == per_line else []


def _opens_fence(line: str):
    opening = _FENCE.match(line)
    if opening and opening.group(1)[0] == "`" and "`" in line[opening.end():]:
        return None   # CommonMark: a backtick fence's info string has no backtick, so this is no fence
    return opening


def code_regions(text: str) -> list[tuple[int, int]]:
    """Rule A (i) and (ii): the regions gfm() leaves as written as code: protected fenced blocks (an unclosed one to
    the end) and the protected code spans of each paragraph."""
    code: list[tuple[int, int]] = []
    paragraph: list[int] = []

    def close():
        if paragraph:
            code.extend((paragraph[0] + a, paragraph[0] + b) for a, b in paragraph_spans(text[paragraph[0]:paragraph[1]]))
            paragraph.clear()

    pos, fence = 0, None
    for line in text.split("\n"):
        start, end = pos, pos + len(line)
        pos = end + 1
        if fence:
            code.append((start, end))
            closing = _CLOSING_FENCE.match(line)
            if closing and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= len(fence):
                fence = None
            continue
        opening = _opens_fence(line)
        if opening:
            close()
            fence = opening.group(1)
            code.append((start, end))
            continue
        if not line.strip():
            close()
            continue
        if paragraph:
            paragraph[1] = end
        else:
            paragraph.extend((start, end))
    close()
    return code


def _strict_url(candidate: str) -> str | None:
    """The strict URL at the start of `candidate` (trailing punctuation left out), or None."""
    match = _STRICT_URL.match(candidate)
    if not match:
        return None
    url = match.group(0).rstrip(_URL_TRAILING)
    return url if len(url) > len(url.split("://")[0]) + 3 and _no_reference(url) else None


def _no_reference(value: str) -> bool:
    """No character reference: an `&` only as a query separator, directly followed by a name and `=`."""
    return all(_QUERY_PAIR.match(value, i) for i, char in enumerate(value) if char == "&")


def _kept_destination(dest: str) -> bool:
    """A destination gfm() keeps: a strict URL or a relative path of _RELATIVE, and inert (_inert_url) either way, so
    that it is harmless even as text: a relative `#12` or `user#4` is never kept."""
    if not _inert_url(dest):
        return False
    if dest.startswith(("http://", "https://")):
        return _strict_url(dest) == dest
    # a relative `www.…` would autolink as text (18.0.1, 2026-12-07: `[a](www.x.example "t\\") "y"` linked
    # http://www.x.example): never kept, in any case
    return bool(dest) and bool(_RELATIVE.fullmatch(dest)) and ":" not in dest.split("/")[0] \
        and not dest.startswith(("//", "/\\")) and not dest.lower().startswith("www.") and _no_reference(dest)


def _same_link(link: re.Match) -> bool:
    """Whether CommonMark surely reads _LINK's match as that link. A backslash before the title's closing quote makes
    it unsure: 18.0.1's renderer (comrak) takes the longest title it can, so `[a](/u "t\\") x "y"` closes the
    title at the later quote or makes no link at all, and `[y](user#4 "b\")` did link (TASK-095 review round 2).
    Not kept, whatever the count of backslashes: the destination is then text, and inert."""
    title = link.group("title")
    return not title or not title[:-1].endswith("\\")


def _text(segment: str, references: bool, regions: list | None = None, offset: int = 0, piped=lambda pos: False) -> str:
    """Rule A outside code: a link keeps a destination that passes, an explicit strict autolink is kept, a bare
    strict URL becomes one; all the rest is escaped. `regions` collects what is kept (offsets into the source). On a
    line with an unescaped `|` (a GFM table row splits its cells there before reading links: `| [a|b](#12) |` left
    `b](#12)` as text on 18.0.1) no link is kept (`piped`, by offset into the source)."""
    out, i, last, n = [], 0, 0, len(segment)
    while i < n:
        char = segment[i]
        if char == "[" and i and segment[i - 1] == "!":
            # an image is never kept (a remote image would load for every reader): its `[` escaped, the construct text
            image = _LINK.match(segment, i)
            end = image.end() if image else i + 1
            out += [_inline(segment[last:i]), "\\[", _inline(segment[i + 1:end])]
            i = last = end
            continue
        if char == "[" and not references and _backslashes_before(segment, i) % 2 == 0:
            link = _LINK.match(segment, i)
            if link and _backslashes_before(segment, link.start("dest") - 2) % 2 == 0 \
                    and _kept_destination(link.group("dest")) and _same_link(link) and not piped(offset + i):
                out += [_inline(segment[last:i]), "[", _inline(link.group("text")), "](", link.group("dest"),
                        _inline(link.group("title") or ""), ")"]
                if regions is not None:
                    regions.append((offset + link.start("dest"), offset + link.end("dest")))
                i = last = link.end()
                continue
            if link:   # a link whose destination does not pass: escaped as text, its `[` too, so it is no link
                out += [_inline(segment[last:i]), "\\["]
                i = last = i + 1
                continue
        if char == "<" and _backslashes_before(segment, i) % 2 == 0:
            auto = _AUTOLINK.match(segment, i)
            if auto and _strict_url(auto.group("url")) == auto.group("url") and _inert_url(auto.group("url")):
                out += [_inline(segment[last:i]), auto.group(0)]
                if regions is not None:
                    regions.append((offset + i, offset + auto.end()))
                i = last = auto.end()
                continue
        if char == "h" and (i == 0 or not segment[i - 1].isalnum()):
            url = _strict_url(segment[i:])
            if url and _inert_url(url):
                out += [_inline(segment[last:i]), f"<{url}>"]
                if regions is not None:
                    regions.append((offset + i, offset + i + len(url)))
                i = last = i + len(url)
                continue
        i += 1
    return "".join(out + [_inline(segment[last:])])


def _piped_lines(text: str):
    """By offset: whether the line holds an unescaped `|` (in code spans too: GFM splits a table row first)."""
    ranges, pos = [], 0
    for line in text.split("\n"):
        if _unescaped_pipe(line):
            ranges.append((pos, pos + len(line)))
        pos += len(line) + 1
    return lambda at: any(a <= at < b for a, b in ranges)


def _render(text: str, regions: list | None = None) -> str:
    code = code_regions(text)
    references = "]:" in text
    piped = _piped_lines(text)
    edges = sorted({0, len(text), *(x for region in code for x in region)})
    out = []
    for a, b in zip(edges, edges[1:]):
        piece = text[a:b]
        if any(x <= a and b <= y for x, y in code):
            out.append(piece)
            if regions is not None:
                regions.append((a, b))
        else:
            out.append(_text(piece, references, regions, a, piped))
    return "".join(out)


def protected_regions(text: str) -> list[tuple[int, int]]:
    """Everything rule A leaves as written in `text`: code (code_regions), kept link destinations, strict URLs and
    explicit strict autolinks. Applied to gfm()'s output by the tests: outside these, no form may stand unescaped."""
    regions: list[tuple[int, int]] = []
    _render(text, regions)
    return sorted(regions)


def gfm(markdown) -> Text:
    """A Markdown document of ours, made inert to OpenProject's link, macro and mention processing (rule A)."""
    return _mark(_render(str(markdown or "").replace("\r\n", "\n").replace("\r", "\n")), "gfm")


class Body(bytes):
    """A raw request body (a multipart upload) built from texts that each passed one of the functions above:
    `texts` lists them, so the tests' client can check a write it cannot parse as JSON."""

    texts: tuple = ()


def body(data: bytes, *texts) -> Body:
    out = Body(data)
    out.texts = texts
    return out


def unchecked_body(raw) -> list[str]:
    """What is wrong with a raw request body: not a Body, or built from a text that is not Text."""
    if not isinstance(raw, Body):
        return ["the raw body is not built by openproject_text.body()"]
    return [f"raw text {n}" for n, text in enumerate(raw.texts) if not isinstance(text, Text)]


PLAIN_KEYS = ("subject", "name", "firstName", "lastName", "description")


def prepared(payload):
    """A payload written as data (the permission table's bodies) with each text field through its function: `raw`
    through gfm(), a subject, name or custom field value through plain()."""
    if isinstance(payload, dict):
        out = {}
        for key, value in payload.items():
            if key != "_links" and isinstance(value, str) and key in ("raw", "comment"):
                out[key] = gfm(value)   # `comment`: an MCP tool's Markdown argument (create_work_package_comment)
            elif key != "_links" and isinstance(value, str) and (key in PLAIN_KEYS or re.fullmatch(r"customField\d+", str(key))):
                out[key] = plain(value)   # `description` as a string: an MCP relation tool's argument (TASK-096)
            else:
                out[key] = prepared(value) if key != "_links" else value
        return out
    if isinstance(payload, list):
        return [prepared(v) for v in payload]
    return payload


def unchecked(payload, where: str = "") -> list[str]:
    """The text fields of a write payload that are not Text: every `raw` (formatted) and every subject, name, first
    and last name and custom field value (plain). Links (`_links`) and enumerations are not text."""
    found = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            here = f"{where}.{key}" if where else str(key)
            if key == "_links":
                continue
            textual = key in ("raw", "comment", *PLAIN_KEYS) or \
                re.fullmatch(r"customField\d+", str(key))
            if textual and isinstance(value, str) and not isinstance(value, Text):
                found.append(here)
            elif key in ("raw", "comment") and isinstance(value, Text) and value.kind == "plain":
                found.append(f"{here} (plain() for formatted text)")
            else:
                found += unchecked(value, here)
    elif isinstance(payload, list):
        for n, value in enumerate(payload):
            found += unchecked(value, f"{where}[{n}]")
    return found
