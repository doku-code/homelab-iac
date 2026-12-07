"""A task document as a self-contained Plane work-item description (TASK-087, docs/guides/plane.md "Work-item
content").

`render` turns a task file (front matter and Markdown body) into the Markdown that doku-plane renders to the
description HTML (doku_plane.markdown.to_html, 0.3.0): headings, paragraphs, one-level lists, fenced code blocks,
quotes, rules, inline code, bold, italic and http(s)/mailto links; any HTML in the text is escaped by that renderer.
What it does not render is rewritten into what it does, never dropped:

- a table becomes one list item per row (`**Header**: value; …`);
- a task-list item `- [ ]` / `- [x]` (or `1. [ ]`) becomes `- ☐ …` / `- ☑ …` (`1. ☐ …`);
- a nested list item becomes a top-level item marked `↳`;
- a relative link becomes a Forgejo link at the commit the content was rendered from (main when unknown), and a
  Wiki.js link next to it for a document the wiki publishes (scripts/wiki-export.py's page_path rule);
- a link whose text is itself an http(s) URL other than its target shows the target after it, in parentheses.

Code (fenced blocks and inline code spans) is never rewritten: no comment removed, no link changed, no heading seen
in it. A description longer than MAX_DESCRIPTION_CHARS is cut (`fit`): the evidence first, then body sections from
the end, with a line that names what was cut and links the full task.

The task's template residue (the leading comment, the H1 title, empty template sections and placeholder rows) is
left out. The text is untrusted data for a worker, as before: nothing here interprets it. A task file the harness
content scan flags is not rendered at all (`not_rendered`): the description says so and names the line numbers
and pattern names only. Deterministic: the same inputs give the same Markdown.
"""

from __future__ import annotations

import posixpath
import re

FORGEJO = "https://git.doku-lab.net/Homelab/homelab-iac"
NOT_RENDERED = "Content not rendered: the harness content scan flagged this task file"
# The pages scripts/wiki-export.py publishes: its TREES, without docs/archive/ and its EXCLUDED_FILES (tests/wiki.py
# checks both). Task records, milestones and history records are not pages since TASK-111: their link is Forgejo's.
WIKI_TREES = ("docs/",)
WIKI_EXCLUDED = ("docs/knowledge-map.md", "docs/dashboard.md")

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_TASK_ITEM = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+\[([ xX])\]\s*(.*)$")
_LIST_ITEM = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.I)
# The task template's own sentences (tools/agent-harness task template): not content.
TEMPLATE_LINES = {
    "Relevant documents, prior decisions and existing implementations to reuse:",
    "Commands that prove the criteria (also listed in `verification_commands`):",
    "Tests added or updated for this change (paths also listed in `related_tests`):",
    "-", "- [ ]", "* [ ]", "```", "~~~",
}
PLACEHOLDER_CELLS = {"", "not run", "not verified"}
_CODE_SPAN = re.compile(r"(`+)(.+?)\1")
_URL_TEXT = re.compile(r"^https?://\S+$", re.I)
# The longest description the reconciliation sends, as HTML characters (doku-plane's rendering of the Markdown,
# the metadata list not counted: under 2 000 more). Plane 1.5.1 stores description_html in a text column without a
# limit, but the request passes the ingress and Plane's proxy, whose body limits a write must stay far below, and
# the web editor gets slow on very long documents. The largest task renders to about 21 400 characters (TASK-019,
# 2026-12-05; tests/plane-sync.py prints the current maximum): the cap leaves room to grow and is never near a
# proxy limit. A description above it is cut (fit).
MAX_DESCRIPTION_CHARS = 100_000
CUT_NOTE = "**Cut**: this description is longer than {limit} characters; left out here: {what}. The full task: {link}."


def page_path(source: str) -> str:
    """scripts/wiki-export.py's rule: the lowercased path, underscores as hyphens, without the extension."""
    if source == "README.md":
        return "README"
    return re.sub(r"\.md$", "", source).lower().replace("_", "-")


def wiki_url(wiki: str | None, path: str) -> str | None:
    if (not wiki or not path.endswith(".md") or not path.startswith(WIKI_TREES) or path.startswith("docs/archive/")
            or path in WIKI_EXCLUDED):
        return None
    return f"{wiki.rstrip('/')}/{page_path(path)}"


def source_url(forgejo: str, path: str, commit: str | None) -> str:
    ref = f"commit/{commit}" if commit else "branch/main"
    return f"{forgejo.rstrip('/')}/src/{ref}/{path}"


def _resolve(target: str, base: str) -> tuple[str, str]:
    """(repository path, fragment) of a relative link in the file at `base`."""
    path, _, fragment = target.partition("#")
    if not path:
        return base, fragment
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(base), path)) if not path.startswith("/") else path.lstrip("/")
    return joined, fragment


def _outside_code(text: str, function) -> str:
    """`function` applied to the parts of a line outside inline code spans (`…`); the spans unchanged."""
    out, last = [], 0
    for span in _CODE_SPAN.finditer(text):
        out += [function(text[last:span.start()]), span.group(0)]
        last = span.end()
    return "".join(out + [function(text[last:])])


def _links(text: str, base: str, links: dict, commit: str | None) -> str:
    def one(match: re.Match) -> str:
        label, target = match.group(1), match.group(2)
        if _SCHEME.match(target):
            url, wiki = target, None
        else:
            path, fragment = _resolve(target, base)
            if path.startswith("..") or not path:
                return label  # outside the repository: the text only
            if links.get("exclude") and links["exclude"](path):
                return label  # a path the caller does not publish (OpenProject: hidden folders such as .local/)
            url = source_url(links["forgejo"], path, commit) + (f"#{fragment}" if fragment else "")
            wiki = wiki_url(links.get("wiki"), path)
        shown = f"[{label}]({url})"
        if _URL_TEXT.match(label.strip()) and label.strip() != url:
            shown += f" ({url})"  # the text looks like an address: the real one is shown too
        return shown + (f" ([wiki]({wiki}))" if wiki else "")
    return _outside_code(text, lambda part: _LINK.sub(one, part))


def _cells(line: str) -> list[str]:
    """The cells of a table row; `\\|` is a pipe inside a cell, and so is one inside inline code."""
    row = line.strip()
    row = row[1:] if row.startswith("|") else row
    row = row[:-1] if row.endswith("|") and not row.endswith("\\|") else row
    cells, current, code = [], [], ""
    i = 0
    while i < len(row):
        ch = row[i]
        if ch == "\\" and i + 1 < len(row) and row[i + 1] == "|":
            current.append("|")
            i += 2
            continue
        if ch == "`":
            run = len(row[i:]) - len(row[i:].lstrip("`"))
            ticks = row[i:i + run]
            code = "" if code == ticks else (ticks if not code else code)
            current.append(ticks)
            i += run
            continue
        if ch == "|" and not code:
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
        i += 1
    cells.append("".join(current).strip())
    return cells


def _strip_comments(text: str) -> str:
    """HTML comments removed outside fenced code blocks; a block's text stays as written."""
    out, chunk, fence = [], [], None
    for line in text.split("\n"):
        marker = _FENCE.match(line)
        if fence is None and marker:
            out.append(_COMMENT.sub("", "\n".join(chunk)))
            chunk, fence = [], marker.group(1)
            out.append(line)
        elif fence is not None:
            out.append(line)
            if line.strip().startswith(fence):
                fence = None
        else:
            chunk.append(line)
    if fence is None:
        out.append(_COMMENT.sub("", "\n".join(chunk)))
    else:
        out.append("\n".join(chunk))
    return "\n".join(part for part in out if part is not None)


def _fenced(lines: list[str]) -> list[bool]:
    """Per line: inside (or opening/closing) a fenced code block."""
    flags, fence = [], None
    for line in lines:
        marker = _FENCE.match(line)
        if fence is None and marker:
            fence = marker.group(1)
            flags.append(True)
        elif fence is not None:
            flags.append(True)
            if line.strip().startswith(fence):
                fence = None
        else:
            flags.append(False)
    return flags


def _table(rows: list[str]) -> list[str]:
    """A Markdown table as one list item per data row; placeholder rows (template residue) left out."""
    if len(rows) < 2 or not _TABLE_RULE.match(rows[1]):
        return [f"- {r.strip()}" for r in rows]
    head = _cells(rows[0])
    out = []
    for row in rows[2:]:
        cells = _cells(row)
        if all(c.lower() in PLACEHOLDER_CELLS for c in cells):
            continue
        if cells and cells[0] == "" and all(c.lower() in PLACEHOLDER_CELLS for c in cells[1:]):
            continue
        parts = [f"**{h}**: {c}" if h else c for h, c in zip(head + [""] * len(cells), cells) if c]
        out.append("- " + "; ".join(parts))
    return out


def _table_gfm(rows: list[str]) -> list[str]:
    """A Markdown table kept as a table (GitHub-flavoured Markdown, OpenProject); placeholder rows left out."""
    if len(rows) < 2 or not _TABLE_RULE.match(rows[1]):
        return rows
    kept = [r for r in rows[2:] if not all(c.lower() in PLACEHOLDER_CELLS for c in _cells(r))
            and not (_cells(r) and _cells(r)[0] == "" and all(c.lower() in PLACEHOLDER_CELLS for c in _cells(r)[1:]))]
    return rows[:2] + kept if kept else []


def body_markdown(body: str, base: str, links: dict, commit: str | None, gfm: bool = False) -> str:
    """The task body as Markdown the SDK renders: comments, the H1 and empty template sections removed; tables,
    task lists, nested lists and relative links rewritten (module text). gfm=True (OpenProject, which renders
    GitHub-flavoured Markdown): tables, task lists and nested lists are kept as written, only links rewritten."""
    text = _strip_comments(body.replace("\r\n", "\n").replace("\r", "\n"))
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if _FENCE.match(line):  # a code block: unchanged, links and all
            marker = _FENCE.match(line).group(1)
            block = [line]
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(marker):
                block.append(lines[i])
                i += 1
            if i < len(lines):
                block.append(lines[i])
            i += 1
            if len(block) > 2 or (len(block) == 2 and not block[1].strip().startswith(marker)):
                out += block
            continue
        heading = _HEADING.match(line)
        if heading and len(heading.group(1)) == 1:
            i += 1
            continue  # the H1 is the item's title
        if _TABLE_ROW.match(line):
            rows = []
            while i < len(lines) and _TABLE_ROW.match(lines[i]):
                rows.append(lines[i])
                i += 1
            out += [_links(r, base, links, commit) for r in (_table_gfm(rows) if gfm else _table(rows))]
            continue
        if gfm and (_TASK_ITEM.match(line) or _LIST_ITEM.match(line)):
            empty_box = _TASK_ITEM.match(line) and not _TASK_ITEM.match(line).group(4).strip()
            if not empty_box:  # an empty `- [ ]` is template residue
                out.append(_links(line, base, links, commit))
            i += 1
            continue
        task = _TASK_ITEM.match(line)
        if task:
            indent, bullet, mark, rest = task.groups()
            if rest.strip():
                box = "☑" if mark in "xX" else "☐"
                lead = "- ↳ " if len(indent) >= 2 else ("- " if bullet in "-*+" else f"{bullet} ")
                out.append(lead + f"{box} " + _links(rest, base, links, commit))
            i += 1
            continue
        item = _LIST_ITEM.match(line)
        if item and len(item.group(1)) >= 2:
            out.append("- ↳ " + _links(item.group(3), base, links, commit))
            i += 1
            continue
        out.append(_links(line, base, links, commit))
        i += 1
    return _drop_empty_sections("\n".join(out))


def _drop_empty_sections(text: str) -> str:
    """Leave out a heading whose section holds nothing but template lines (up to the next heading of the same or a
    higher level); collapse runs of blank lines."""
    lines = text.split("\n")
    fenced = _fenced(lines)
    keep = [True] * len(lines)
    for n, line in enumerate(lines):
        heading = _HEADING.match(line) if not fenced[n] else None
        if not heading:
            continue
        level = len(heading.group(1))
        end = n + 1
        while end < len(lines):
            other = _HEADING.match(lines[end]) if not fenced[end] else None
            if other and len(other.group(1)) <= level:
                break
            end += 1
        content = [x.strip() for k, x in enumerate(lines[n + 1:end], n + 1) if x.strip()]
        code = [k for k in range(n + 1, end) if fenced[k]]
        inside = [lines[k].strip() for k in code]
        if all(x in TEMPLATE_LINES for x in content) and all(x in ("```", "~~~") or not x for x in inside):
            for k in range(n, end):
                keep[k] = False
    out, blank = [], False
    for line, kept in zip(lines, keep):
        if not kept:
            continue
        if not line.strip():
            if blank or not out:
                continue
            blank = True
        else:
            blank = False
        out.append(line.rstrip())
    return "\n".join(out).strip()


def _ids(value) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    return [str(v) for v in value or [] if v not in (None, "")]


def _ref(doc_id: str, docs: dict[str, str], links: dict, commit: str | None) -> str:
    path = docs.get(doc_id)
    if not path:
        return f"{doc_id} (no document with this id)"
    wiki = wiki_url(links.get("wiki"), path)
    return f"[{doc_id}]({source_url(links['forgejo'], path, commit)})" + (f" ([wiki]({wiki}))" if wiki else "")


def _sections(text: str) -> list[str]:
    """The text split before each level-2 heading outside code (the first part: what precedes the first one)."""
    lines = text.split("\n")
    fenced = _fenced(lines)
    parts, current = [], []
    for line, code in zip(lines, fenced):
        heading = _HEADING.match(line) if not code else None
        if heading and len(heading.group(1)) == 2 and current:
            parts.append("\n".join(current).strip("\n"))
            current = []
        current.append(line)
    parts.append("\n".join(current).strip("\n"))
    return parts


def _title(section: str) -> str:
    heading = _HEADING.match(section.split("\n", 1)[0])
    return heading.group(2) if heading else "the beginning"


def fit(parts: list[str], measure, limit: int, link: str) -> str:
    """The description from its parts (the head and the task record first, then the evidence of the task record,
    then the body's sections), cut to `limit` as measured by `measure` (HTML characters): the evidence goes first
    (the record's, then a body section named Evidence), then body sections from the end; a line names the cut."""
    whole = "\n\n".join(p for p in parts if p).strip()
    if measure(whole) <= limit:
        return whole
    order = list(range(len(parts)))
    evidence = [n for n in order if parts[n].startswith(("### Evidence (task record)", "## Evidence"))]
    rest = [n for n in reversed(order) if n not in evidence and n >= 2]
    dropped: list[int] = []
    for n in evidence + rest:
        dropped.append(n)
        what = ", ".join(_title(parts[k]) if not parts[k].startswith("### Evidence (task record)") else "the record's evidence"
                         for k in sorted(dropped))
        kept = [p for k, p in enumerate(parts) if p and k not in dropped]
        text = "\n\n".join(kept + [CUT_NOTE.format(limit=limit, what=what, link=link)]).strip()
        if measure(text) <= limit:
            return text
    return text


def render(meta: dict, body: str, path: str, *, links: dict, commit: str | None, docs: dict[str, str],
           flagged: list[tuple[str, int]] | None = None, measure=None, limit: int = MAX_DESCRIPTION_CHARS,
           gfm: bool = False) -> str:
    """The description Markdown of a task: summary, the source links, the task record (front matter that matters)
    and the body. `flagged` (the harness content scan's findings): nothing of the file is rendered."""
    summary = str(meta.get("summary") or "").strip()
    source = f"[{path}]({source_url(links['forgejo'], path, commit)})"
    where = [f"**Source**: {source} at " + (f"commit `{commit[:12]}`" if commit else "main (commit unknown)")]
    if commit:
        where.append(f"[current version on main]({source_url(links['forgejo'], path, None)})")
    wiki = wiki_url(links.get("wiki"), path)
    if wiki:
        where.append(f"[wiki]({wiki})")
    head = (f"{summary}\n\n" if summary and not flagged else "") + " · ".join(where)
    if flagged:
        found = ", ".join(f"line {line} ({name})" for name, line in flagged)
        return f"{head}\n\n**{NOT_RENDERED}** ({found}). Fix the file in Git; nothing of it is shown here."
    record = []
    for label, key in (("Status", "status"), ("Priority", "priority"), ("Milestone", "milestone")):
        if meta.get(key):
            record.append(f"- {label}: {meta[key]}")
    for label, key in (("Depends on", "depends_on"), ("Decisions", "related_decisions"), ("Related", "related")):
        ids = _ids(meta.get(key))
        if ids:
            record.append(f"- {label}: " + ", ".join(_ref(i, docs, links, commit) for i in ids))
    tests = _ids(meta.get("related_tests"))
    if tests:
        record.append("- Tests: " + ", ".join(f"[{t}]({source_url(links['forgejo'], t, commit)})" for t in tests))
    if str(meta.get("tests_justification") or "").strip():
        record.append(f"- Tests justification: {str(meta['tests_justification']).strip()}")
    parts = [head, "## Task record\n\n" + "\n".join(record) if record else ""]
    commands = _ids(meta.get("verification_commands"))
    if commands:
        parts.append("### Verification commands\n\n```\n" + "\n".join(c.replace("```", "'''") for c in commands) + "\n```")
    evidence = _ids(meta.get("evidence"))
    if evidence:
        parts.append("### Evidence (task record)\n\n" + "\n".join(f"- {e}" for e in evidence))
    rendered = body_markdown(body, path, links, commit, gfm=gfm)
    if rendered:
        parts += _sections(rendered)
    if measure is None:
        return "\n\n".join(p for p in parts if p).strip()
    return fit(parts, measure, limit, f"[{path}]({source_url(links['forgejo'], path, commit)})")
