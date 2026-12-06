"""Every text the DokuLab tools send to OpenProject passes through one of three functions, chosen by its format, and
comes out as `Text` (a str marking that it did): the tests' client refuses a write whose text fields are plain str.

- `plain(text)`: a single-line field OpenProject does not format (a subject, a name, a custom field value): control
  characters and line breaks become spaces.
- `neutral(text)`: untrusted text (from Plane) placed inside Markdown: it renders as its characters, nothing else.
- `gfm(markdown)`: a GitHub-flavoured Markdown document of ours (a task description, a note we compose): its
  Markdown stays, but outside code spans, fenced code blocks and link destinations nothing becomes an OpenProject
  link, macro, mention or HTML element.

gfm()'s rule, when in doubt not protected: (1) fenced blocks, and code spans per paragraph by CommonMark's rule (N
backticks close at the next run of exactly N; a span crossing into a possible other block ends protection there);
(2) a complete link's destination after an unescaped [text], without whitespace, <, ", ` or (); (3) URLs without `.

The forms escaped (docs/reference/external/openproject-18-0-1-api-v3-and-administration.md, from the 18.0.1 user
guide "Links to OpenProject resources" and "Macros"): `#12`, `##12`, `###12`, `version#3`, `version:"…"`,
`project#`, `project:"…"`, `attachment:…`, `meeting#`, `document#`, `user#4`, `user:"…"`, `message#`, `r43`,
`commit:…`, `source:"…"`, the `workPackageValue:`/`workPackageLabel:`/`projectValue:`/`projectLabel:` macros: the
documented `!` prefix ("`!#12` will prevent linking"). `{{…}}`, double-bracket wiki links and `@name`: a WORD
JOINER (U+2060, invisible) between the characters (no escape is documented). HTML: `<` as `&lt;`, `&` as `&amp;` but in `&amp;`, `&lt;`, `&gt;`, `&quot;` (and in `neutral`
every Markdown punctuation character escaped too). Not verified against a live instance: that the link matcher
honours `!` after these escapes, skips code spans, and that a bare URL is autolinked unchanged.
"""
from __future__ import annotations

import re

WORD_JOINER = "⁠"
_PREFIXES = ("version|project|attachment|meeting|document|user|message|commit|source|export|wiki|group|view|"
             "work_package|wp|workPackageValue|workPackageLabel|projectValue|projectLabel")
# A link form at the start of a word: not after a letter, a digit or `!` in the text as it renders.
# In raw text (neutral) the rendered text is the raw text. In Markdown source (gfm) a backslash escape renders as the
# character alone (`\#12` is `#12`, `user\#4` is `user#4`): the forms are matched with their escapes, and the
# character before an escaping backslash is the one that counts.
_RAW_FORM = re.compile(r"(?<![\w!])((?:#{1,3}\d)|(?:(?:" + _PREFIXES + r")(?:#|:))|(?:r\d+\b))", re.IGNORECASE)
_MD_FORM = re.compile(r"(?:\\?#){1,3}\d|(?:" + _PREFIXES + r")\\?(?:#|:)|r\d+\b", re.IGNORECASE)
_JOINED = re.compile(r"(\{\{|\}\}|\[\[|\]\]|@(?=\w))")
_PUNCTUATION = re.compile(r"([\\`*_{}\[\]()#+\-.!|~:\"'=^$%/?,])")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
# what gfm() leaves as it is outside code (the module's rule (2) and (3)): a link destination, an autolink, a bare URL
# (a destination only when the link is complete: `)` right after it, or one "title" and `)`; else it is text)
_PROTECTED = re.compile(r"\[[^\[\]\n]*(?P<close>\])\((?P<dest>[^\s<>\"()`]+)(?=\)|[ \t]+\"[^\"\n]*\"[ \t]*\))"
                        r"|(?P<auto><https?://[^>\s`]+>)"
                        r"|(?P<url>https?://[^\s<>()\[\]`]+)")
_ASCII_PUNCTUATION = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
# a line that may start a block of its own, so a code span does not cross into or out of it (when in doubt)
_BLOCK_START = re.compile(r"^(?: {4}|\t| {0,3}(?:[#>\-+*=|<_]|`{3}|~{3}|\d{1,9}[.)]))")
_AMPERSAND = re.compile(r"&(?!(?:amp|lt|gt|quot);)")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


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
    return _JOINED.sub(lambda m: m.group(1)[0] + WORD_JOINER + m.group(1)[1:], value)


def neutral(text) -> Text:
    """Untrusted text as inline Markdown that renders as the text: no element, mention, macro or link."""
    value = str(text if text is not None else "").replace("\r\n", "\n").replace("\r", "\n")
    value = _RAW_FORM.sub(lambda m: "!" + m.group(1), _joined(value))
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
        if before and (before.isalnum() or before in "_!"):
            continue
        out += [segment[last:match.start()], "!"]
        last = match.start()
    return "".join(out + [segment[last:]])


def _inline(segment: str) -> str:
    # `&` first: an entity (`&#35;12` renders as #12, `user&#35;4` as user#4) becomes its literal text; the four
    # that can only render `&`, `<`, `>` and `"` (what neutral() writes) are kept, so gfm(neutral(x)) == neutral(x)
    return _md_forms(_joined(_AMPERSAND.sub("&amp;", segment))).replace("<", "&lt;")


def _backslashes_before(text: str, pos: int) -> int:
    count = 0
    while pos - count > 0 and text[pos - count - 1] == "\\":
        count += 1
    return count


def _plain_line(line: str) -> bool:
    return not _BLOCK_START.match(line) and "|" not in line


def code_spans(paragraph: str) -> tuple[list[tuple[int, int]], int | None]:
    """CommonMark's code spans of one paragraph: ([(start, end) with the backtick strings], the offset from which
    nothing is protected, or None). A backslash escapes one backtick; a run of N backticks closes at the next run of
    exactly N, else it is literal. A span that would cross a line break into or out of a line that may start another
    block (a list item, a quote, a heading, a table row, HTML, indented code) ends protection there: when in doubt,
    not protected."""
    spans: list[tuple[int, int]] = []
    i, n = 0, len(paragraph)
    while i < n:
        char = paragraph[i]
        if char == "\\" and i + 1 < n and paragraph[i + 1] in _ASCII_PUNCTUATION:
            i += 2
            continue
        if char != "`":
            i += 1
            continue
        j = i
        while j < n and paragraph[j] == "`":
            j += 1
        k, closer = j, None
        while k < n:
            if paragraph[k] != "`":
                k += 1
                continue
            m = k
            while m < n and paragraph[m] == "`":
                m += 1
            if m - k == j - i:
                closer = m
                break
            k = m
        if closer is None:   # no closing run: the backticks are literal
            i = j
            continue
        if "\n" in paragraph[i:closer]:
            first = paragraph.rfind("\n", 0, i) + 1
            last = paragraph.find("\n", closer)
            if not all(_plain_line(line) for line in paragraph[first:last if last != -1 else n].split("\n")):
                return spans, i
        spans.append((i, closer))
        i = closer
    return spans, None


def _opens_fence(line: str):
    opening = _FENCE.match(line)
    if opening and opening.group(1)[0] == "`" and "`" in line[opening.end():]:
        return None   # CommonMark: a backtick fence's info string has no backtick, so this is no fence
    return opening


def code_regions(text: str) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """(the regions CommonMark renders as code: fenced blocks, an unclosed one to the end, and the code spans of each
    paragraph; the regions where nothing is protected: a paragraph's rest after a doubtful span)."""
    code: list[tuple[int, int]] = []
    doubt: list[tuple[int, int]] = []
    paragraph: list[int] = []   # [start, end] of the current paragraph

    def close():
        if paragraph:
            spans, stop = code_spans(text[paragraph[0]:paragraph[1]])
            code.extend((paragraph[0] + a, paragraph[0] + b) for a, b in spans)
            if stop is not None:
                doubt.append((paragraph[0] + stop, paragraph[1]))
            paragraph.clear()

    pos, fence = 0, None
    for line in text.split("\n"):
        start, end = pos, pos + len(line)
        pos = end + 1
        if fence:
            code.append((start, end))
            stripped = line.strip()
            if stripped and set(stripped) == {fence[0]} and len(stripped) >= len(fence) and len(line) - len(line.lstrip(" ")) < 4:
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
    return code, doubt


def _text(segment: str) -> str:
    """Text outside code: protects a link destination after an unescaped `[…]`, an unescaped autolink, a bare URL."""
    out, last = [], 0
    for match in _PROTECTED.finditer(segment):
        start = match.start("dest") if match.group("dest") else match.start()
        if _backslashes_before(segment, match.start()) % 2:   # an escaped `[` or `<` opens nothing
            continue
        if match.group("dest") and _backslashes_before(segment, match.start("close")) % 2:   # an escaped `]`
            continue
        kept = match.group("dest") or match.group("auto") or match.group("url")
        out += [_inline(segment[last:start]), kept]
        last = start + len(kept)
    return "".join(out + [_inline(segment[last:])])


def gfm(markdown) -> Text:
    """A Markdown document of ours, made inert to OpenProject's link, macro and mention processing outside code
    (the module's rule)."""
    text = str(markdown or "").replace("\r\n", "\n").replace("\r", "\n")
    code, doubt = code_regions(text)
    edges = sorted({0, len(text), *(x for region in code + doubt for x in region)})
    out = []
    for a, b in zip(edges, edges[1:]):
        piece = text[a:b]
        if any(x <= a and b <= y for x, y in code):
            out.append(piece)
        elif any(x <= a and b <= y for x, y in doubt):
            out.append(_inline(piece))
        else:
            out.append(_text(piece))
    return _mark("".join(out), "gfm")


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


def prepared(payload):
    """A payload written as data (the permission table's bodies) with each text field through its function: `raw`
    through gfm(), a subject, name or custom field value through plain()."""
    if isinstance(payload, dict):
        out = {}
        for key, value in payload.items():
            if key != "_links" and isinstance(value, str) and key == "raw":
                out[key] = gfm(value)
            elif key != "_links" and isinstance(value, str) and (key in ("subject", "name", "firstName", "lastName")
                                                                 or re.fullmatch(r"customField\d+", str(key))):
                out[key] = plain(value)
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
            textual = key in ("raw", "subject", "name", "firstName", "lastName") or re.fullmatch(r"customField\d+", str(key))
            if textual and isinstance(value, str) and not isinstance(value, Text):
                found.append(here)
            elif key == "raw" and isinstance(value, Text) and value.kind == "plain":
                found.append(f"{here} (plain() for formatted text)")
            else:
                found += unchecked(value, here)
    elif isinstance(payload, list):
        for n, value in enumerate(payload):
            found += unchecked(value, f"{where}[{n}]")
    return found
