#!/usr/bin/env python3
"""Generate the Plane pages from the repository's documents (TASK-056, docs/guides/plane.md "Pages"). Offline and
deterministic: never contacts Plane, the same input gives the same bytes.

Program project pages: services/plane/pages.yaml (sections quoted from the documents, links to the sources, and
`portal`: documents linked on the Wiki.js portal and on Forgejo, never copied). Plane pages stay light (TASK-087):
planning context and links; the knowledge base is read in the portal or in Git. Every repository project: one overview page from the registry (docs/architecture/dokulab-program.md "Registry" and
"Package dependencies"), services/plane/projects.yaml and the open program tasks routed to the project.

Each page states that Git is authoritative and ends with a marker line `homelab-iac page <PROJECT>/<key>, version
<hash>` (the hash of the body): scripts/plane_web.py publishes only pages carrying its marker, and a page whose
version did not change is left alone.

Usage: plane-pages.py [--root DIR] [--output DIR] [--list]
  --output DIR (default .local/plane-pages): <PROJECT>/<key>.md (to paste by hand), <PROJECT>/<key>.html (to
  publish) and index.json; --list prints the pages for manual paste.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import posixpath
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import plane_content  # noqa: E402
import plane_projects  # noqa: E402

FORGEJO = "https://git.doku-lab.net"
SOURCE_URL = f"{FORGEJO}/Homelab/homelab-iac/src/branch/main/"
FORMAT = "homelab-iac-plane-pages/1"
MARKER = "homelab-iac page {project}/{key}, version {version}"


class PageError(ValueError):
    pass


# ---------------------------------------------------------------- the documents

def section(root: Path, doc: str, heading: str) -> str:
    """The text under `## heading` (any level) of a document, up to the next heading of the same or a higher level."""
    lines = (root / doc).read_text(encoding="utf-8").splitlines()
    for n, line in enumerate(lines):
        found = re.match(r"^(#{1,6}) (.+?)\s*$", line)
        if found and found.group(2) == heading:
            level, body = len(found.group(1)), []
            fenced = False
            for rest in lines[n + 1:]:
                fenced ^= rest.startswith("```")
                stop = re.match(r"^(#{1,6}) ", rest)
                if stop and not fenced and len(stop.group(1)) <= level:
                    break
                body.append(rest)
            return "\n".join(body).strip()
    raise PageError(f"{doc}: no heading {heading!r}")


def absolute(target: str, doc: str) -> str:
    """A link of a document as an address on Forgejo (relative paths resolved against the document)."""
    if re.match(r"^[a-z]+:", target):
        return target
    path, _, anchor = target.partition("#")
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(doc), path)) if path else doc
    return SOURCE_URL + resolved + (f"#{anchor}" if anchor else "")


def relink(text: str, doc: str) -> str:
    """Markdown links and <…> autolinks of `doc` made absolute."""
    text = re.sub(r"\]\(([^)\s]+)\)", lambda m: f"]({absolute(m.group(1), doc)})", text)
    return text


def frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return {}
    return yaml.safe_load(text[4:text.find("\n---", 4)]) or {}


def registry(root: Path) -> dict[str, dict]:
    """docs/architecture/dokulab-program.md "Registry": repository name → its row."""
    text = section(root, "docs/architecture/dokulab-program.md", "Registry")
    rows = [line for line in text.splitlines() if line.startswith("|")]
    header = [c.strip() for c in rows[0].strip("|").split("|")]
    out = {}
    for line in rows[2:]:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        row = dict(zip(header, cells))
        found = re.fullmatch(r"`([A-Za-z0-9._-]+)/([a-z0-9._-]+)`", row.get("Repository", ""))
        if found:
            out[found.group(2)] = {**row, "path": f"{found.group(1)}/{found.group(2)}"}
    return out


# ---------------------------------------------------------------- Markdown → HTML (the subset the documents use)

def inline(text: str) -> str:
    out, last = [], 0
    pattern = re.compile(r"`([^`]+)`|\*\*([^*]+)\*\*|\[([^\]]+)\]\(([^)\s]+)\)|<(https?://[^>\s]+)>|\*([^*\s][^*]*)\*")
    for m in pattern.finditer(text):
        out.append(html.escape(text[last:m.start()], quote=False))
        if m.group(1) is not None:
            out.append(f"<code>{html.escape(m.group(1), quote=False)}</code>")
        elif m.group(2) is not None:
            out.append(f"<strong>{html.escape(m.group(2), quote=False)}</strong>")
        elif m.group(3) is not None:
            out.append(f'<a href="{html.escape(m.group(4))}">{inline(m.group(3))}</a>')
        elif m.group(5) is not None:
            out.append(f'<a href="{html.escape(m.group(5))}">{html.escape(m.group(5), quote=False)}</a>')
        else:
            out.append(f"<em>{inline(m.group(6))}</em>")
        last = m.end()
    out.append(html.escape(text[last:], quote=False))
    return "".join(out)


def to_html(markdown: str) -> str:
    lines, out, n = markdown.splitlines(), [], 0
    while n < len(lines):
        line = lines[n]
        if line.startswith("```"):
            body = []
            n += 1
            while n < len(lines) and not lines[n].startswith("```"):
                body.append(lines[n])
                n += 1
            out.append("<pre><code>" + html.escape("\n".join(body), quote=False) + "</code></pre>")
            n += 1
            continue
        heading = re.match(r"^(#{1,6}) (.+)$", line)
        if heading:
            level = min(len(heading.group(1)), 3)
            out.append(f"<h{level}>{inline(heading.group(2))}</h{level}>")
            n += 1
            continue
        if line.startswith("|"):
            rows = []
            while n < len(lines) and lines[n].startswith("|"):
                rows.append([c.strip() for c in lines[n].strip().strip("|").split("|")])
                n += 1
            head, body = rows[0], [r for r in rows[1:] if not all(re.fullmatch(r":?-+:?", c) for c in r)]
            out.append("<table><thead><tr>" + "".join(f"<th>{inline(c)}</th>" for c in head) + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in body)
                       + "</tbody></table>")
            continue
        item = re.match(r"^(\s*)([-*]|[0-9]+\.) (.+)$", line)
        if item:
            tag = "ol" if item.group(2)[0].isdigit() else "ul"
            entries = []
            while n < len(lines):
                found = re.match(r"^(\s*)([-*]|[0-9]+\.) (.+)$", lines[n])
                if found:
                    entries.append(found.group(3))
                elif lines[n].startswith("  ") and lines[n].strip() and entries:
                    entries[-1] += " " + lines[n].strip()  # a wrapped (or nested) line continues the entry
                else:
                    break
                n += 1
            out.append(f"<{tag}>" + "".join(f"<li>{inline(e)}</li>" for e in entries) + f"</{tag}>")
            continue
        if not line.strip():
            n += 1
            continue
        para = []
        while n < len(lines) and lines[n].strip() and not re.match(r"^(#{1,6} |```|\||\s*([-*]|[0-9]+\.) )", lines[n]):
            para.append(lines[n].strip())
            n += 1
        out.append(f"<p>{inline(' '.join(para))}</p>")
    return "\n".join(out)


# ---------------------------------------------------------------- the pages

def authority(sources: list[str]) -> str:
    links = ", ".join(f"[{s}]({SOURCE_URL}{s})" for s in sources)
    return (f"*Generated from the homelab-iac repository; Git is authoritative and this page is replaced on the next "
            f"publication. Edit the sources instead: {links}.*")


def portal(docs: list[str], wiki: str | None) -> list[str]:
    """One line per document: its Wiki.js page (when the wiki publishes it) and its source on Forgejo."""
    out = []
    for doc in docs:
        url = plane_content.wiki_url(wiki, doc)
        out.append(f"- [{doc}]({url}) ([source]({SOURCE_URL}{doc}))" if url else f"- [{doc}]({SOURCE_URL}{doc})")
    return out


def program_page(root: Path, spec: dict, wiki: str | None = None) -> tuple[str, list[str]]:
    sources = sorted({s["doc"] for s in spec["sections"]}) or ["services/plane/pages.yaml"]
    parts = [spec["intro"], "", authority(sources)]
    if spec.get("milestones"):
        parts += ["", "## Milestones", "", "| Milestone | Title | Status |", "|---|---|---|"]
        for path in sorted((root / "milestones").glob("M*.md")):
            meta = frontmatter(path)
            rel = path.relative_to(root).as_posix()
            parts.append(f"| [{meta.get('id')}]({SOURCE_URL}{rel}) | {meta.get('title')} | {meta.get('status')} |")
    for s in spec["sections"]:
        parts += ["", f"## {s['heading']}", "", relink(section(root, s["doc"], s["heading"]), s["doc"])]
    if spec.get("portal"):
        parts += ["", "## In the portal", ""] + portal(spec["portal"], wiki)
    if spec["links"]:
        parts += ["", "## Sources", ""] + [f"- [{link}]({SOURCE_URL}{link})" for link in spec["links"]]
    return "\n".join(parts), sources


def repository_page(root: Path, project: str, repo: str, spec: dict, row: dict | None, tasks: list[dict]) -> tuple[str, list[str]]:
    sources = ["docs/architecture/dokulab-program.md", "services/plane/projects.yaml"]
    url = f"{FORGEJO}/{spec['forgejo']}"
    row = row or {}
    dependencies = section(root, "docs/architecture/dokulab-program.md", "Package dependencies")
    package = re.findall(r"`([^`]+)`", row.get("Package / artifact", ""))
    names = {repo, *package}
    mentions = [s.strip() for s in re.split(r"(?<=\.)\s+", " ".join(dependencies.split())) if any(n in s for n in names)]
    parts = [f"The work of the repository [{spec['forgejo']}]({url}): bugs, improvements, tests, technical debt. "
             "Program-level work (several repositories, milestones, decisions) is in Program Management.", "",
             authority(sources), "",
             "## Responsibilities", "", row.get("Purpose") or "(not in the registry yet)", "",
             "## Public interface", "",
             f"- Package or artifact: {row.get('Package / artifact') or 'none'}",
             f"- Version: {row.get('Version') or 'n/a'}",
             f"- Documentation: [README]({url}/src/branch/main/README.md), [CHANGELOG]({url}/src/branch/main/CHANGELOG.md)", "",
             "## Dependencies", ""]
    parts += [f"- {m}" for m in mentions] or ["- No package dependency recorded in the registry."]
    parts += [f"- Consumers: {row.get('Consumers') or 'none recorded'}", "",
              "## Conventions", "",
              f"- The program's [repository conventions]({SOURCE_URL}docs/architecture/dokulab-program.md#repository-conventions) "
              "(README, AGENTS.md, CHANGELOG, packaging, offline tests, CI, protected main, Renovate, security note).",
              f"- The repository's own rules: [AGENTS.md]({url}/src/branch/main/AGENTS.md).", "",
              "## Integration status", "",
              f"- Registry status: {row.get('Status') or 'unknown'}; tasks: {row.get('Task') or 'none'}.", ""]
    if tasks:
        parts += ["| Task | Title | Status | Stage |", "|---|---|---|---|"]
        parts += [f"| [{t['id']}]({SOURCE_URL}{t['path']}) | {t['title']} | {t['status']} | {t['stage']} |" for t in tasks]
    else:
        parts.append("No open program task is routed to this project.")
    parts += ["", "## Links", "", f"- Repository: <{url}>",
              f"- Registry: [DokuLab program, Registry]({SOURCE_URL}docs/architecture/dokulab-program.md#registry)",
              f"- Plane: this project ({project}); the program's items: Program Management (HOMEL)"]
    return "\n".join(parts), sources


def load_spec(root: Path) -> dict:
    path = root / "services/plane/pages.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    keys = ("key", "title", "intro", "sections", "links")
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("program"), list):
        raise PageError(f"{path}: expected format {FORMAT} with a list `program`")
    seen = set()
    for n, page in enumerate(data["program"]):
        if not isinstance(page, dict) or not set(keys) <= set(page) or not set(page) <= {*keys, "milestones", "portal"}:
            raise PageError(f"{path}: program[{n}] needs {', '.join(keys)} (and optionally milestones, portal)")
        if page["key"] in seen or not re.fullmatch(r"[a-z][a-z0-9-]{0,40}", str(page["key"])):
            raise PageError(f"{path}: program[{n}]: key {page['key']!r} is not unique or not lower-case")
        seen.add(page["key"])
        for s in page["sections"]:
            section(root, s["doc"], s["heading"])  # raises when a section is gone: the page would be stale
        for link in [*page["links"], *(page.get("portal") or [])]:
            if not (root / link).exists():
                raise PageError(f"{path}: {page['key']}: {link} does not exist")
    return data


def open_tasks(root: Path, config: dict) -> dict[str, list[dict]]:
    """project → the open program tasks routed to it, in task order."""
    out: dict[str, list[dict]] = {}
    for path in sorted((root / "tasks").glob("TASK-*.md"), key=lambda p: int(re.search(r"TASK-([0-9]+)", p.name).group(1))):
        meta = frontmatter(path)
        if not isinstance(meta.get("program"), dict) or meta.get("status") in ("completed", "cancelled"):
            continue
        try:
            project = plane_projects.task_projects(meta, config)[0]
        except plane_projects.ConfigError:
            continue
        out.setdefault(project, []).append({"id": meta["id"], "title": str(meta.get("title", "")).replace("|", "/"),
                                            "status": meta.get("status"), "stage": meta["program"].get("stage", "planned"),
                                            "path": path.relative_to(root).as_posix()})
    return out


def build(root: Path, config: dict | None = None) -> list[dict]:
    """Every page: {project, key, title, markdown, html, version, sources}, sorted by project and key."""
    config = config or plane_projects.load()
    spec = load_spec(root)
    rows = registry(root)
    tasks = open_tasks(root, config)
    pages = []
    wiki = (config.get("content") or {}).get("wiki")
    for page in spec["program"]:
        markdown, sources = program_page(root, page, wiki)
        pages.append({"project": config["program"], "key": page["key"], "title": page["title"], "markdown": markdown,
                      "sources": sources})
    for repo, rspec in sorted(config["repositories"].items()):
        markdown, sources = repository_page(root, rspec["project"], repo, rspec, rows.get(repo), tasks.get(rspec["project"], []))
        pages.append({"project": rspec["project"], "key": "overview", "title": f"{repo}: overview", "markdown": markdown,
                      "sources": sources})
    for page in pages:
        page["version"] = hashlib.sha256(page["markdown"].encode()).hexdigest()[:12]
        marker = MARKER.format(project=page["project"], key=page["key"], version=page["version"])
        page["markdown"] += f"\n\n---\n\n{marker}\n"
        page["html"] = to_html(page["markdown"].replace("\n---\n", "\n"))
        page["marker"] = marker
    return sorted(pages, key=lambda p: (p["project"] != config["program"], p["project"], p["key"]))


def write(pages: list[dict], out: Path) -> None:
    for page in pages:
        folder = out / page["project"]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{page['key']}.md").write_text(page["markdown"], encoding="utf-8")
        (folder / f"{page['key']}.html").write_text(page["html"] + "\n", encoding="utf-8")
    index = [{k: p[k] for k in ("project", "key", "title", "version", "marker", "sources")} for p in pages]
    (out / "index.json").write_text(json.dumps(index, indent=1) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--output", type=Path, default=ROOT / ".local/plane-pages")
    ap.add_argument("--list", action="store_true", help="print the pages for manual paste")
    args = ap.parse_args(argv)
    try:
        pages = build(args.root)
    except (PageError, plane_projects.ConfigError, OSError) as error:
        print(f"plane-pages: {error}", file=sys.stderr)
        return 1
    write(pages, args.output)
    if args.list:
        for page in pages:
            print(f"{page['project']:<6} {page['title']:<40} paste {args.output / page['project'] / (page['key'] + '.md')}")
    print(f"plane-pages: {len(pages)} pages in {args.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
