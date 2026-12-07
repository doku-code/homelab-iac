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
ATTRIBUTES, a class (work package links, mentions and macros carry one), or a link whose target is not one gfm() kept
(a strict URL, a kept destination). Benign entries are reported with what was rendered.

Output: one line per entry; never a token, and a request body only as the corpus entry's id.
"""
from __future__ import annotations

import html.parser
import json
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
ALLOWED = {"p", "a", "code", "pre", "ul", "ol", "li", "table", "thead", "tbody", "tr", "th", "td", "em", "strong",
           "h1", "h2", "h3", "h4", "h5", "h6", "br", "blockquote", "del", "s", "hr", "input"}
ATTRIBUTES = {"a": {"href", "rel", "target", "title"}, "input": {"type", "disabled", "checked"},
              "th": {"align", "style"}, "td": {"align", "style"}, "ol": {"start"}, "code": {"lang"}, "pre": {"lang"}}


class Refused(RuntimeError):
    """The check does not run here: outside a scratch hierarchy."""


def load(path: Path = CORPUS) -> list[dict]:
    import yaml

    entries = yaml.safe_load(path.read_text(encoding="utf-8"))["entries"]
    for entry in entries:
        if entry.get("kind") not in ("adversarial", "benign") or not entry.get("id") or "source" not in entry:
            raise ValueError(f"{path.name}: every entry needs id, kind (adversarial|benign) and source")
    return entries


class _Elements(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements: list[tuple[str, dict]] = []

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, {k: v or "" for k, v in attrs}))

    handle_startendtag = handle_starttag


def kept_targets(source: str) -> set[str]:
    """The link targets gfm() leaves as written in gfm(source): strict URLs, explicit autolinks, kept destinations."""
    text = str(opt.gfm(source))
    code = opt.code_regions(text)
    return {text[a:b].strip("<>") for a, b in opt.protected_regions(text)
            if not any(x <= a and b <= y for x, y in code) and text[a:b].strip("<>")}


def verdict(source: str, rendered: str) -> list[str]:
    """What is wrong with OpenProject's HTML for an adversarial entry; empty when nothing is."""
    parser = _Elements()
    parser.feed(rendered or "")
    parser.close()
    targets = kept_targets(source)
    problems = []
    for tag, attrs in parser.elements:
        if tag not in ALLOWED:
            problems.append(f"element <{tag}>")
            continue
        extra = sorted(set(attrs) - ATTRIBUTES.get(tag, set()))
        if extra:
            problems.append(f"<{tag}> with {', '.join(extra)}")
        if tag == "a" and attrs.get("href") not in targets:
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


def run(client: op.Client, config: dict, prefix: str | None, out, entries: list[dict] | None = None) -> int:
    """0 when no adversarial entry renders anything but plain Markdown, 2 when one does, 1 on an error."""
    identifier = scratch_project(config, prefix)
    op.identity(client, admin=False)
    entries = entries if entries is not None else load()
    project = client.get(f"projects/{identifier}") or {}
    types = {str(t.get("name")): t["id"] for t in client.collection("types")}
    if "Task" not in types:
        raise op.OpenProjectError("GET", "types", 200, detail="type Task does not exist")
    created = client.post(f"projects/{project['id']}/work_packages",
                          {"subject": opt.plain(SUBJECT), "_links": {"type": {"href": f"{op.API}/types/{types['Task']}"}}},
                          params=QUIET)
    wp = created["id"]
    print(f"work package #{wp} in {identifier} (left there; nothing is deleted)", file=out)
    failures = 0
    for entry in entries:
        client.update(f"work_packages/{wp}", {"description": {"format": "markdown", "raw": opt.gfm(entry["source"])}},
                      params=QUIET)
        rendered = ((client.get(f"work_packages/{wp}") or {}).get("description") or {}).get("html") or ""
        if entry["kind"] == "benign":
            print(f"info {entry['id']}: {json.dumps(rendered, ensure_ascii=False)}", file=out)
            continue
        problems = verdict(entry["source"], rendered)
        failures += bool(problems)
        print(f"{'FAIL' if problems else 'ok  '} {entry['id']}" + (f": {'; '.join(problems)}" if problems else ""), file=out)
    adversarial = sum(entry["kind"] == "adversarial" for entry in entries)
    print(f"text-check: {len(entries)} entr(ies), {adversarial} adversarial, {failures} rendered more than plain Markdown",
          file=out)
    return 2 if failures else 0
