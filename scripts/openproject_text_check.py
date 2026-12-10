"""The live check of gfm() against OpenProject's renderer (TASK-095 review round 5, decision C;
`openproject-structure.py text-check --prefix scratch-`, `make openproject-text-check`).

gfm() decides from the source what is code; OpenProject parses gfm()'s output. The offline tests show only that gfm()
follows its rule; this check shows whether OpenProject agrees. In the scratch hierarchy only, under the lead's
non-administrator token, it creates one work package in the scratch sandbox project, sets its description to
gfm(source) for each entry of the shared corpus (tests/fixtures/openproject/text-corpus.yaml) in turn, and reads back
the rendered `description.html`. It never deletes: the work package stays in the scratch project, as the other
scratch runs leave theirs.

Verdict for an adversarial entry: FAIL when the HTML holds an element that OpenProject's formatter does not emit for
plain Markdown (ALLOWED: a mention, a macro, any tag the source spelled is one of those), an attribute outside
ATTRIBUTES, a class or a wrapper outside OpenProject's user-content decoration (below), or a link whose target is not
one gfm() kept (a strict URL, a kept destination). Benign entries are reported with what was rendered.

The decoration, observed on OpenProject 18.0.1 on 2026-12-07 (tests/fixtures/openproject/rendered-18.0.1.json), is
an allow-list per element, exact names, nothing by prefix: CLASSES (each class an element may carry), the table
wrapper `<figure class="op-uc-figure"><div class="op-uc-figure--content"><table …>` and nothing else in either, a
heading's `id` only `op-frag-…` with its permalink `<a>` (exactly PERMALINK, `aria-hidden="true"`, `rel` as observed,
`href` = `#` + the heading's id), `<pre>` with `lang` and the classes `op-uc-code-block`, `highlight` and
`highlight-<its lang>`, `<span>` only inside a `<pre>` with one highlighter token class (a lower-case letter and at
most two lower-case letters or digits: `nv`, `o`, `s2`) and no other attribute, a link's `rel` and `target` exactly
as observed. Anything else fails with its name, so a new OpenProject version shows what changed. A work package link
(`issue work_package`, hover-card data, `aria-label`), a mention or a macro keeps failing.

A `plane` entry is Plane text: it is sent as neutral(source) (the migration's comments), a `quoted` entry as
quoted(source) (an imported comment); either may render only paragraphs, line breaks and block quotes, no link at
all. An entry with `also: plane` is sent a second time as Plane text, under the id `<id>-as-plane`.

The dump (`--dump`, a new file under `.local/` only) keeps no text of the instance: the text and title of a link
OpenProject made (a work package, user, version or project link, a mention, a macro) and every `aria-label`,
`title` and `data-*` value are replaced. Its `openproject_pinned` field is the version the caller
states (`--openproject-version`, the Make target passes the image tag pinned in Git, not what the instance runs): API v3 shows `coreVersion` to administrators
only, and the check refuses an administrator. A run that stops writes what it has, with `complete: false`.

Output: one line per entry; never a token, and a request body only as the corpus entry's id.
"""
from __future__ import annotations

import collections
import html.parser
import json
import re
from pathlib import Path

import openproject_api as op
import openproject_text as opt

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "tests/fixtures/openproject/text-corpus.yaml"
TOKEN_ENV = "OPENPROJECT_LEAD_TOKEN"
SUBJECT = "gfm() text check"
PROJECT_KEY = "dokulab-sandbox"
QUIET = {"notify": "false"}   # as the migration writes: the corpus spells mentions; no account is notified
# what OpenProject's formatter emits for plain Markdown (the lead's list, decision C), plus GFM's strikethrough and
# task list checkbox and a thematic break (the corpus holds `~~…~~`, `- [ ]` and a `---` table delimiter row)
# plus OpenProject's wrappers: the table's figure and div, the highlighter's span (DECORATION below)
ALLOWED = {"p", "a", "code", "pre", "ul", "ol", "li", "table", "thead", "tbody", "tr", "th", "td", "em", "strong",
           "h1", "h2", "h3", "h4", "h5", "h6", "br", "blockquote", "del", "s", "hr", "input", "figure", "div", "span"}
HEADINGS = {f"h{n}" for n in range(1, 7)}
KINDS = ("adversarial", "plane", "quoted", "benign")
PLANE_KINDS = ("plane", "quoted")
PLANE_ELEMENTS = {"p", "br", "blockquote"}   # all Plane text may render as (review round 1, minor 5)
LOCAL = ROOT / ".local"                        # the only place a dump may be written
REMOVED = "(removed by text-check --dump)"
# the dump keeps no text of the instance: a work package link's aria-label holds the subject of a real work package,
# a user link the user's name, a version or project link its name; hover-card URLs name the object
_INSTANCE_ATTRIBUTE = re.compile(r'\b(aria-label|title|data-[\w-]+)="[^"]*"')
_INSTANCE_ELEMENT = re.compile(r"(<(a|mention|macro|opce-[\w-]+)\b([^>]*)>)(.*?)(</\2\s*>)", re.S)
_PLAIN_LINK = re.compile(r'\bclass="(?:op-uc-link|op-uc-link_permalink icon-link op-uc-link)"')
ATTRIBUTES = {"a": {"href", "rel", "target", "title"}, "input": {"type", "disabled", "checked"},
              "th": {"align", "style"}, "td": {"align", "style"}, "ol": {"start"}, "pre": {"lang"},
              **{h: {"id"} for h in HEADINGS}}
# The decoration observed on OpenProject 18.0.1 on 2026-12-07: the classes each element may carry, exact names.
CLASSES = {"p": {"op-uc-p"}, "a": {"op-uc-link"}, "code": {"op-uc-code"}, "blockquote": {"op-uc-blockquote"},
           "ul": {"op-uc-list", "op-uc-list_task-list"}, "ol": {"op-uc-list"}, "li": {"op-uc-list--item"},
           "input": {"op-uc-list--task-checkbox"}, "table": {"op-uc-table"}, "thead": {"op-uc-table--head"},
           "tr": {"op-uc-table--row"}, "th": {"op-uc-table--cell", "op-uc-table--cell_head"},
           "td": {"op-uc-table--cell"}, "pre": {"op-uc-code-block"}, **{h: {f"op-uc-{h}"} for h in HEADINGS}}
FIGURE, FIGURE_CONTENT = "op-uc-figure", "op-uc-figure--content"   # the table wrapper, exactly these
PERMALINK = {"op-uc-link_permalink", "icon-link", "op-uc-link"}     # a heading's permalink, exactly these
LINK_REL, LINK_TARGET = "noopener noreferrer nofollow", "_top"
HEADING_ID = re.compile(r"op-frag-[\w-]+")
LANG = re.compile(r"[a-z0-9_+-]+")
TOKEN = re.compile(r"[a-z][a-z0-9]{0,2}")                           # a highlighter token: nv, o, nb, s2, err
VOID = {"br", "hr", "input", "img", "wbr", "meta", "link", "source", "col", "area", "base", "embed", "param", "track"}


class Refused(RuntimeError):
    """The check does not run here: outside a scratch hierarchy."""


def load(path: Path = CORPUS) -> list[dict]:
    import yaml

    entries = yaml.safe_load(path.read_text(encoding="utf-8"))["entries"]
    for entry in entries:
        if entry.get("kind") not in KINDS or not entry.get("id") or "source" not in entry \
                or entry.get("also", "plane") not in PLANE_KINDS:
            raise ValueError(f"{path.name}: every entry needs id, kind ({'|'.join(KINDS)}) and source; also: plane|quoted")
    return entries


def expanded(entries: list[dict]) -> list[dict]:
    """The entries the live check sends: each one, and after it the same source as its `also` kind."""
    out = []
    for entry in entries:
        out.append(entry)
        if entry.get("also"):
            out.append({**{k: v for k, v in entry.items() if k not in ("also", "expected")},
                        "id": f"{entry['id']}-as-{entry['also']}", "kind": entry["also"]})
    return out


class _Node:
    def __init__(self, tag: str, attrs: dict, parent):
        self.tag, self.attrs, self.parent, self.children = tag, attrs, parent, []
        self.classes = attrs.get("class", "").split()

    def inside(self, tag: str) -> bool:
        node = self.parent
        while node is not None:
            if node.tag == tag:
                return True
            node = node.parent
        return False


class _Elements(html.parser.HTMLParser):
    """Every element in document order, each with its parent and children (an unclosed one ends with its parent)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements: list[_Node] = []
        self.stack: list[_Node] = []

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, {k: v or "" for k, v in attrs}, self.stack[-1] if self.stack else None)
        if node.parent is not None:
            node.parent.children.append(node)
        self.elements.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if self.stack and self.stack[-1].tag == tag and tag not in VOID:
            self.stack.pop()

    def handle_endtag(self, tag):
        for depth in range(len(self.stack) - 1, -1, -1):
            if self.stack[depth].tag == tag:
                del self.stack[depth:]
                return


def _decoration(node: _Node) -> list[str]:
    """What in this element's classes, wrappers and decoration attributes is not OpenProject 18.0.1's decoration."""
    tag, attrs, classes = node.tag, node.attrs, set(node.classes)
    if tag == "a" and "op-uc-link_permalink" in classes:
        heading = node.parent
        problems = [] if classes == PERMALINK else [f"permalink <a> with class {' '.join(sorted(classes ^ PERMALINK))!r}"]
        if set(attrs) != {"href", "rel", "class", "aria-hidden"} or attrs.get("aria-hidden") != "true" \
                or attrs.get("rel") != LINK_REL:
            problems.append(f"permalink <a> with {', '.join(sorted(attrs))}")
        if heading is None or heading.tag not in HEADINGS or attrs.get("href") != "#" + heading.attrs.get("id", "\0"):
            problems.append(f"permalink <a> to {attrs.get('href')!r} outside its heading")
        return problems
    if tag == "figure":
        child = node.children
        ok = classes == {FIGURE} and set(attrs) == {"class"} and len(child) == 1 and child[0].tag == "div"
        return [] if ok else ["<figure> other than the table wrapper"]
    if tag == "div":
        ok = classes == {FIGURE_CONTENT} and set(attrs) == {"class"} and node.parent is not None \
            and node.parent.tag == "figure" and [c.tag for c in node.children] == ["table"]
        return [] if ok else ["<div> other than the table wrapper"]
    if tag == "span":
        ok = node.inside("pre") and set(attrs) == {"class"} and len(node.classes) == 1 and TOKEN.fullmatch(node.classes[0])
        return [] if ok else [f"<span> other than a highlighter token in <pre> ({attrs.get('class', '')!r})"]
    allowed = set(CLASSES.get(tag, set()))
    problems = []
    if tag == "pre" and attrs.get("lang"):
        if not LANG.fullmatch(attrs["lang"]):
            problems.append(f"<pre> lang {attrs['lang']!r}")
        allowed |= {"highlight", f"highlight-{attrs['lang']}"}
    unknown = sorted(classes - allowed)
    if unknown:
        problems.append(f"<{tag}> with class {' '.join(unknown)!r}")
    if tag in HEADINGS and "id" in attrs and not HEADING_ID.fullmatch(attrs["id"]):
        problems.append(f"<{tag}> id {attrs['id']!r}")
    if tag == "table" and not (node.parent is not None and node.parent.tag == "div" and FIGURE_CONTENT in node.parent.classes):
        problems.append("<table> outside the figure wrapper")
    if tag == "a" and attrs.get("rel", LINK_REL) != LINK_REL:
        problems.append(f"<a> rel {attrs['rel']!r}")
    if tag == "a" and attrs.get("target", LINK_TARGET) != LINK_TARGET:
        problems.append(f"<a> target {attrs['target']!r}")
    return problems


def kept_targets(source: str) -> collections.Counter:
    """The link targets gfm() keeps of `source`, each as often as it is kept (rule A, decided on the source, not
    re-read from gfm()'s output): strict URLs, explicit strict autolinks, kept destinations."""
    text = str(source or "").replace("\r\n", "\n").replace("\r", "\n")
    code = opt.code_regions(text)
    return collections.Counter(text[a:b].strip("<>") for a, b in opt.protected_regions(text)
                               if not any(x <= a and b <= y for x, y in code) and text[a:b].strip("<>"))


def sent(entry: dict) -> str:
    """What the check writes for an entry: neutral() for Plane text (kind plane), quoted() for an imported comment
    (kind quoted), gfm() otherwise."""
    if entry["kind"] == "plane":
        return opt.neutral(entry["source"])
    if entry["kind"] == "quoted":
        return opt.quoted(entry["source"])
    return opt.gfm(entry["source"])


def verdict(source: str, rendered: str, kind: str = "adversarial") -> list[str]:
    """What is wrong with OpenProject's HTML for an adversarial or plane entry; empty when nothing is."""
    parser = _Elements()
    parser.feed(rendered or "")
    parser.close()
    targets = collections.Counter() if kind in PLANE_KINDS else kept_targets(source)
    problems = []
    for node in parser.elements:
        tag, attrs = node.tag, node.attrs
        if tag not in ALLOWED:
            problems.append(f"element <{tag}>")
            continue
        if kind in PLANE_KINDS and tag not in PLANE_ELEMENTS | {"a"}:
            problems.append(f"element <{tag}> in Plane text")
        permalink = tag == "a" and "op-uc-link_permalink" in node.classes
        extra = sorted(set(attrs) - ATTRIBUTES.get(tag, set()) - {"class"} - ({"aria-hidden"} if permalink else set()))
        if extra:
            problems.append(f"<{tag}> with {', '.join(extra)}")
        problems += _decoration(node)
        if tag == "a" and not permalink:
            # per occurrence: a URL kept once and linked twice (a hidden autolink beside it) fails the second
            if targets[attrs.get("href")] > 0:
                targets[attrs.get("href")] -= 1
            else:
                problems.append(f"link to {attrs.get('href')!r}, not a target gfm() kept")
        if tag == "input" and attrs.get("type") != "checkbox":
            problems.append("<input> other than a task list checkbox")
    return problems


def scratch_project(config: dict, prefix: str | None) -> str:
    """The scratch sandbox project's identifier; refused outside a scratch hierarchy."""
    identifier = config["projects"]["repositories"][PROJECT_KEY]["identifier"]
    if not prefix or not identifier.startswith(prefix):
        raise Refused("the text check runs only in a scratch hierarchy (--prefix scratch-)")
    return identifier


def _dump_path(dump: Path | None) -> Path | None:
    if dump is None:
        return None
    dump = Path(dump).resolve()
    if not dump.is_relative_to(LOCAL.resolve()):
        raise Refused(f"--dump {dump}: a dump is written under {LOCAL} only (it holds what the instance rendered)")
    if dump.exists() or not dump.parent.is_dir():
        raise Refused(f"--dump {dump}: the file exists or its directory does not (a dump is never overwritten)")
    return dump


def redacted(rendered: str) -> str:
    """The HTML with no text of the instance: a link OpenProject made (any `<a>` but a plain or permalink one with no
    data-* attribute), a mention, a macro or a custom element keep their tags and attribute names, their text and
    attribute values of aria-label, title and data-* become REMOVED; every such value elsewhere too."""
    def element(match: re.Match) -> str:
        opening, tag, attributes, _inner, closing = match.groups()
        made = tag != "a" or not _PLAIN_LINK.search(attributes) or "data-" in attributes \
            or re.search(r'href="/(?!/)', attributes)
        return opening + (REMOVED if made else _inner) + closing if made else match.group(0)
    text = _INSTANCE_ELEMENT.sub(element, rendered or "")
    return _INSTANCE_ATTRIBUTE.sub(lambda m: f'{m.group(1)}="{REMOVED}"', text)


def run(client: op.Client, config: dict, prefix: str | None, out, entries: list[dict] | None = None,
        dump: Path | None = None, version: str | None = None) -> int:
    """0 when no adversarial, plane or quoted entry renders anything but plain Markdown, 2 when one does, 1 on an
    error. With `dump`, also writes {[openproject,] work_package, complete, entries: [{id, kind, source, gfm, html,
    problems}]} to that new file under .local/ (`gfm` holds what was sent; the HTML redacted()), also when the run
    stops (complete false): the evidence of the run, and the fixture for a new OpenProject version
    (tests/fixtures/openproject/rendered-<version>.json). `openproject` is `version` as given, absent without it."""
    identifier = scratch_project(config, prefix)
    dump = _dump_path(dump)
    op.identity(client, admin=False, want=f"the lead's non-administrator service account ({TOKEN_ENV})")
    entries = expanded(entries if entries is not None else load())
    records: list[dict] = []
    state = {"work_package": None, "complete": False}
    try:
        code = _run(client, identifier, out, entries, records, state)
        state["complete"] = True
        return code
    finally:
        if dump is not None:
            # `openproject_pinned`: the image tag pinned in Git, as the caller states it, never read from the instance
            data = {**({"openproject_pinned": version} if version else {}), "work_package": state["work_package"],
                    "complete": state["complete"], "entries": records}
            try:
                with dump.open("x", encoding="utf-8") as handle:
                    json.dump(data, handle, ensure_ascii=False, indent=1)
                    handle.write("\n")
                print(f"dump: {dump}" + ("" if state["complete"] else " (incomplete: the run stopped)"), file=out)
            except OSError as error:
                print(f"dump not written: {error}", file=out)
                if state["complete"]:
                    raise   # a stopped run's own error is the one that propagates


def _run(client: op.Client, identifier: str, out, entries: list[dict], records: list[dict], state: dict) -> int:
    project = client.get(f"projects/{identifier}") or {}
    types = {str(t.get("name")): t["id"] for t in client.collection("types")}
    if "Task" not in types:
        raise op.OpenProjectError("GET", "types", 200, detail="type Task does not exist")
    created = client.post(f"projects/{project['id']}/work_packages",
                          {"subject": opt.plain(SUBJECT), "_links": {"type": {"href": f"{op.API}/types/{types['Task']}"}}},
                          params=QUIET)
    wp = state["work_package"] = created["id"]
    print(f"work package #{wp} in {identifier} (left there; nothing is deleted)", file=out)
    failures = 0
    for entry in entries:
        text = sent(entry)
        client.update(f"work_packages/{wp}", {"description": {"format": "markdown", "raw": text}}, params=QUIET)
        rendered = ((client.get(f"work_packages/{wp}") or {}).get("description") or {}).get("html") or ""
        problems = [] if entry["kind"] == "benign" else verdict(entry["source"], rendered, entry["kind"])
        records.append({"id": entry["id"], "kind": entry["kind"], "source": entry["source"], "gfm": str(text),
                        "html": redacted(rendered),
                        "problems": problems})
        if entry["kind"] == "benign":
            print(f"info {entry['id']}: {json.dumps(redacted(rendered), ensure_ascii=False)}", file=out)
            continue
        failures += bool(problems)
        print(f"{'FAIL' if problems else 'ok  '} {entry['id']}" + (f": {'; '.join(problems)}" if problems else ""), file=out)
    judged = sum(entry["kind"] != "benign" for entry in entries)
    print(f"text-check: {len(entries)} entr(ies), {judged} adversarial, plane or quoted, {failures} rendered more than "
          "plain Markdown", file=out)
    return 2 if failures else 0
