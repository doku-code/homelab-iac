"""A task document as a self-contained Plane work-item description (TASK-087, docs/guides/plane.md "Work-item
content").

`render` turns a task file (front matter and Markdown body) into the Markdown that doku-plane renders to the
description HTML (doku_plane.markdown.to_html, 0.3.0): headings, paragraphs, one-level lists, fenced code blocks,
quotes, rules, inline code, bold, italic and http(s)/mailto links; any HTML in the text is escaped by that renderer.
What it does not render is rewritten into what it does, never dropped:

- a table becomes one list item per row (`**Header**: value; …`);
- a task-list item `- [ ]` / `- [x]` becomes `- ☐ …` / `- ☑ …`;
- a nested list item becomes a top-level item marked `↳`;
- a relative link becomes a Forgejo link at the commit the content was rendered from (main when unknown), and a
  Wiki.js link next to it for a document the wiki publishes (scripts/wiki-export.py's page_path rule).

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
WIKI_TREES = ("docs/", "milestones/", "tasks/", "history/")  # scripts/wiki-export.py TREES (docs/archive/ excluded)

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_TASK_ITEM = re.compile(r"^(\s*)[-*+]\s+\[([ xX])\]\s*(.*)$")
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


def page_path(source: str) -> str:
    """scripts/wiki-export.py's rule: the lowercased path, underscores as hyphens, without the extension."""
    if source == "README.md":
        return "README"
    return re.sub(r"\.md$", "", source).lower().replace("_", "-")


def wiki_url(wiki: str | None, path: str) -> str | None:
    if not wiki or not path.endswith(".md") or not path.startswith(WIKI_TREES) or path.startswith("docs/archive/"):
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


def _links(text: str, base: str, links: dict, commit: str | None) -> str:
    def one(match: re.Match) -> str:
        label, target = match.group(1), match.group(2)
        if _SCHEME.match(target):
            return match.group(0)
        path, fragment = _resolve(target, base)
        if path.startswith("..") or not path:
            return label  # outside the repository: the text only
        url = source_url(links["forgejo"], path, commit) + (f"#{fragment}" if fragment else "")
        wiki = wiki_url(links.get("wiki"), path)
        return f"[{label}]({url})" + (f" ([wiki]({wiki}))" if wiki else "")
    return _LINK.sub(one, text)


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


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


def body_markdown(body: str, base: str, links: dict, commit: str | None) -> str:
    """The task body as Markdown the SDK renders: comments, the H1 and empty template sections removed; tables,
    task lists, nested lists and relative links rewritten (module text)."""
    text = _COMMENT.sub("", body.replace("\r\n", "\n").replace("\r", "\n"))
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
            out += [_links(r, base, links, commit) for r in _table(rows)]
            continue
        task = _TASK_ITEM.match(line)
        if task:
            indent, mark, rest = task.groups()
            if rest.strip():
                box = "☑" if mark in "xX" else "☐"
                out.append(("- ↳ " if len(indent) >= 2 else "- ") + f"{box} " + _links(rest, base, links, commit))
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
    keep = [True] * len(lines)
    for n, line in enumerate(lines):
        heading = _HEADING.match(line)
        if not heading:
            continue
        level = len(heading.group(1))
        end = n + 1
        while end < len(lines):
            other = _HEADING.match(lines[end])
            if other and len(other.group(1)) <= level:
                break
            end += 1
        content = [x.strip() for x in lines[n + 1:end] if x.strip()]
        if all(x in TEMPLATE_LINES for x in content):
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


def render(meta: dict, body: str, path: str, *, links: dict, commit: str | None, docs: dict[str, str],
           flagged: list[tuple[str, int]] | None = None) -> str:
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
    rendered = body_markdown(body, path, links, commit)
    if rendered:
        parts.append(rendered)
    return "\n\n".join(p for p in parts if p).strip()
