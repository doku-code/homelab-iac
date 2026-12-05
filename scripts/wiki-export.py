#!/usr/bin/env python3
"""Writes the DokuLab documentation as the tree the wiki pulls (TASK-029, TASK-088).

The wiki (Wiki.js, services/wiki) takes its pages from the branch `wiki` of this repository through its Git
storage, in pull-only mode: the repositories are the source, the wiki is a reader's view of them. This script
builds that branch's content:

- from this repository: README.md, AGENTS.md, docs/ (without the archive), milestones/, tasks/ and history/,
  as far as Git tracks them (an untracked or ignored file, `.local/` above all, is never read);
- from each SDK repository of the registry (docs/architecture/dokulab-program.md, section "Registry") that is
  public and names a release tag: its tracked Markdown at that tag, under repositories/<name>/;
- a portal home (the wiki's home page, README.md of the tree), a domain overview and one page per operational
  domain that has documents (domains/), grouped by the documents' own front matter (tags, topics, type), and
  one index page per folder;
- every page gets the front matter the wiki reads (title, description, tags, `editor: markdown`), its title
  as first heading, and one line of provenance: repository, the commit that last changed the file (an
  immutable link), its path and a link to the file on its branch or tag; the related documents its front
  matter names are linked under it;
- links between documents become wiki paths, links to anything else of a repository become links to the file
  on Forgejo;
- `.wiki-export.json` records what was exported from which commit (the wiki never reads a file whose name
  starts with a dot); `--freshness` compares it with main.

A document whose front matter says `visibility: private` is not exported; a page that looks like it holds a
credential stops the export. The output is the same for the same commits: no clock, no random order.

  wiki-export.py --out DIR [--no-repositories]   write the tree into DIR (emptied first, except .git)
  wiki-export.py --publish REMOTE                write it and push it to the branch `wiki` of REMOTE, as one
                                                 commit on top of the previous export (never forced: the wiki
                                                 applies the diff between the commit it last pulled and the new
                                                 one, deletions and renames included); nothing is pushed when
                                                 nothing changed
  wiki-export.py --freshness REMOTE              read-only: whether the branch `wiki` of REMOTE is the export
                                                 of main's newest change to what the export reads (one JSON line)
The push uses git's own credentials; when WIKI_EXPORT_TOKEN is set it is sent as a header from the environment
(never on a command line, never in a URL). The SDK repositories and --freshness are read anonymously: they are
public.
"""
import argparse
import base64
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
FORGEJO = "https://git.doku-lab.net/"
REPOSITORY = "Homelab/homelab-iac"
SOURCE_URL = f"{FORGEJO}{REPOSITORY}/src/branch/main/"
BRANCH = "wiki"
MANIFEST = ".wiki-export.json"
REGISTRY = "docs/architecture/dokulab-program.md"
SINGLE = ["README.md", "AGENTS.md"]
TREES = ["docs", "milestones", "tasks", "history"]
EXCLUDED = ("docs/archive/",)
# What a change of on main re-exports: the `paths` of .forgejo/workflows/harness-wiki-publish.yml (tests/wiki.py
# checks they are the same). --freshness looks for commits touching these after the exported one.
TRIGGERS = ["README.md", "AGENTS.md", "scripts/wiki-export.py", "scripts/forgejo-wiki.py", "scripts/docs-maps.py",
            "docs/**", "milestones/**", "tasks/**", "history/**", "harness.yaml", "tools/agent-harness/**",
            ".forgejo/workflows/harness-wiki-publish.yml"]
INDEX_TITLES = {
    "docs": "Documentation", "docs/architecture": "Architecture", "docs/decisions": "Decisions",
    "docs/investigations": "Investigations", "docs/hubs": "Maps", "docs/reference": "Reference", "docs/reference/external": "External references",
    "milestones": "Milestones", "tasks": "Tasks (historical record)", "history": "History",
}
INDEX_NOTES = {
    "tasks": "The Git record of each program task: goal, scope, evidence and completion. Their work state (status, "
             "assignment, progress) is owned by Plane (ADR-022, TASK-087); this list is kept as the record and, like "
             "every page of this wiki, is read-only: change the repository.",
}
# The operational domains of the portal: (slug, title, what it covers, terms). A document of docs/ belongs to every
# domain one of whose terms is among its tags or topics, or is `type:<its type>`; a domain no document belongs to
# gets no page and no entry.
DOMAINS = [
    ("architecture", "Infrastructure architecture", "Layers, owners and the shape of the platform.",
     {"architecture", "platform", "overview", "vision", "strategy", "dependencies", "bootstrap", "type:architecture", "type:overview"}),
    ("proxmox", "Proxmox hosts and cluster", "The hypervisor hosts, the doku-lab cluster and its guests.",
     {"proxmox", "pve-management", "pve-core", "pve-infra", "pve-compute", "pve-lab", "corosync", "qdevice", "quorum",
      "hardware", "bpg-proxmox", "cloud-init", "lxc", "disposable-vm", "capacity", "placement", "guests"}),
    ("network", "Networking and DNS", "Addresses, names, routes, the edge proxies and the pod network.",
     {"network", "dns", "ingress", "edge", "edge-proxy", "keepalived", "tls", "cilium", "hubble", "cni", "flannel",
      "kube-proxy", "iperf3"}),
    ("storage", "TrueNAS and storage", "TrueNAS, the NVMe and Ceph storage and how volumes reach the cluster.",
     {"truenas", "storage", "nvme", "ceph", "rbd", "cephfs", "csi", "storageclass", "fio"}),
    ("kubernetes", "Kubernetes and GitOps", "The k3s cluster and what Argo CD keeps in it.",
     {"k3s", "kubernetes", "argocd", "gitops", "flux", "helm", "headlamp", "etcd"}),
    ("services", "Platform services", "The services people use and how each is integrated.",
     {"services", "service", "service-catalog", "homepage", "media", "jellyfin", "home-assistant", "smart-home",
      "windmill", "netbox", "inventory", "ipam", "vaultwarden", "wiki", "theme", "design-system", "monitoring",
      "observability", "grafana", "integration"}),
    ("data-services", "Databases and data services", "The shared PostgreSQL, caches and brokers.",
     {"postgresql", "patroni", "database", "data-services", "valkey", "redis", "rabbitmq", "cache", "broker",
      "pg_upgrade", "replication", "failover", "bundled-database", "zalando"}),
    ("garage", "Garage object storage", "The S3-compatible object store and its buckets.",
     {"garage", "s3", "object-storage", "buckets", "minio"}),
    ("recovery", "Backup and recovery", "Backups, the recovery bundle and how the platform comes back after a loss.",
     {"backup", "backups", "recovery", "pbs", "break-glass", "state"}),
    ("forgejo", "Forgejo and CI/CD", "The source of truth, its workflows, runners and checks.",
     {"forgejo", "ci", "runner", "runners", "merge-gate", "renovate", "deployment"}),
    ("plane", "Plane and orchestration", "Work tracking and how the agents of the program are coordinated.",
     {"plane", "orchestration", "agents", "program", "delegation", "subagents", "worktrees", "background-sessions",
      "worker-rules", "brief-template", "claude-code", "backlog", "session-recovery", "intake", "program-sync",
      "reconciliation", "worker-broker", "project-management", "roadmap"}),
    ("sdk", "SDK catalog and interfaces", "The DokuLab repositories and packages, and the external interfaces used.",
     {"sdk", "packages", "type:api-reference", "type:library-reference", "type:cli-reference"}),
    ("procedures", "Procedures", "How to do things: the guides and the day-to-day operations.",
     {"type:guide", "operations", "handoff"}),
    ("troubleshooting", "Troubleshooting", "Known issues, investigations and what they found.",
     {"type:known-issue", "issue", "type:investigation", "performance", "audit"}),
    ("security", "Security and access", "Sign-in, secrets, credentials and who may do what.",
     {"security", "authentik", "sso", "single-sign-on", "oidc", "authentication", "authorization", "secrets",
      "phase", "sops", "age", "infisical", "identity", "api-token", "ownership", "blueprints"}),
    ("decisions", "Decisions and contracts", "Decision records and the contracts the platform keeps.",
     {"type:decision", "contract", "decisions"}),
]
# The maps (docs/hubs, tag `map`) are ways in: they appear in the domains of their subject, not under procedures.
MAP_TAG = "map"
START_HERE = ["docs/home.md", "docs/project-overview.md", "docs/handoff.md", "docs/architecture/platform.md"]
RELATIONS = ["related", "related_decisions", "related_tasks", "related_milestones", "depends_on", "superseded_by"]
# A page that looks like it holds a credential stops the export (what was matched is named, never the value).
SENSITIVE = [
    ("a private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("an authorization header with a value", re.compile(r"Authorization:\s*(?:Basic|Bearer)\s+[A-Za-z0-9+/=._-]{20,}")),
    ("an access token", re.compile(r"\b(?:ghp|gho|ghs|glpat)_[A-Za-z0-9]{20,}")),
    ("an AWS-style access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("an age secret key", re.compile(r"\bAGE-SECRET-KEY-1[0-9A-Z]{50,}")),
]
FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)
LEADING_COMMENT = re.compile(r"\A\s*<!--.*?-->\s*", re.S)
LINK = re.compile(r"(?<!\!)\[([^\]\n]*)\]\(([^)\s]+)((?:\s+\"[^\"]*\")?)\)")
H1 = re.compile(r"\A#[ \t]+(.+?)[ \t]*\n")
TAG = re.compile(r"\bv\d+\.\d+\.\d+\b")


def git_out(directory, *args):
    return subprocess.run(["git", "-C", str(directory), *args], check=True, text=True, capture_output=True).stdout.strip()


def tracked(root, paths):
    """The files Git tracks under these paths: an ignored or untracked file is never published."""
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", *paths], check=True, capture_output=True).stdout
    return sorted(name for name in out.decode().split("\0") if name)


def last_commits(root, documents, head):
    """The commit that last gave each document its content, as `git log -1 -- <file>` says (a merge that brought the
    change counts, so the linked revision holds exactly the published text); the head in a shallow clone."""
    return {document: git_out(root, "log", "-1", "--format=%H", "HEAD", "--", document) or head for document in documents}


class Repository:
    """A repository whose documentation is published: where its files are read, at which revision (`ref` is
    `branch/<name>` or `tag/<name>`, as in a Forgejo URL), under which wiki prefix, and how a file is linked back."""

    def __init__(self, name, root, ref, prefix, documents, commits=True):
        self.name, self.root, self.ref, self.prefix, self.documents = name, Path(root), ref, prefix, documents
        self.commit = git_out(self.root, "rev-parse", "HEAD") if commits else "0" * 40
        self.last = last_commits(self.root, documents, self.commit) if commits else {}

    @property
    def short(self):
        return self.name.rsplit("/", 1)[-1]

    @property
    def revision(self):
        return self.ref.split("/", 1)[1]

    def url(self, path, commit=None):
        return f"{FORGEJO}{self.name}/src/{'commit/' + commit if commit else self.ref}/{path}"


def page_path(source):
    """The wiki files a page under its lowercased path, underscores as hyphens, without the extension; a README
    below the root is its folder's page."""
    if source == "README.md":
        return "README"
    path = re.sub(r"\.md$", "", source)
    if "/" in path and posixpath.basename(path).lower() == "readme":
        path = posixpath.dirname(path)
    return path.lower().replace("_", "-")


def split(text):
    meta = {}
    match = FRONT_MATTER.match(text)
    if match:
        loaded = yaml.safe_load(match.group(1))
        meta = loaded if isinstance(loaded, dict) else {}
        text = text[match.end():]
    return meta, text


def private(root, source):
    meta, _ = split((Path(root) / source).read_text())
    return str(meta.get("visibility") or "").strip().lower() == "private"


def hidden(source):
    return any(part.startswith(".") for part in source.split("/"))


def sources(root=ROOT):
    """This repository's published documents: tracked, outside the archive and hidden folders, not marked private."""
    return [s for s in tracked(root, SINGLE + TREES)
            if s.endswith(".md") and (s in SINGLE or "/" in s) and not s.startswith(EXCLUDED) and not hidden(s) and not private(root, s)]


def sdk_sources(root):
    """An SDK repository's published documents: its tracked Markdown outside tests/ and hidden folders."""
    return [s for s in tracked(root, ["*.md"]) if not hidden(s) and "tests" not in s.split("/")[:-1] and not private(root, s)]


def read(root, source):
    meta, text = split((Path(root) / source).read_text())
    while LEADING_COMMENT.match(text):
        text = LEADING_COMMENT.sub("", text, count=1)
    text = text.lstrip("\n")
    heading = H1.match(text)
    title = (heading.group(1) if heading else None) or str(meta.get("title") or Path(source).stem)
    body = text[heading.end():] if heading else text
    # Tasks, milestones and decisions are known by their number: it leads the title, so lists sort by it.
    number = str(meta.get("id") or "")
    if re.fullmatch(r"(TASK|ADR)-\d+|M\d+", number) and not title.startswith(number):
        title = f"{number} — {title.strip()}"
    return meta, title.strip(), body.strip("\n")


def one_line(value, limit=250):
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def as_list(value):
    return value if isinstance(value, list) else [value] if value else []


def tags_of(meta):
    tags = []
    for value in [meta.get("type"), meta.get("status"), *as_list(meta.get("tags"))]:
        tag = str(value).strip().lower() if value else ""
        if tag and tag not in tags:
            tags.append(tag)
    return tags


def terms_of(meta):
    terms = {str(t).strip().lower() for t in as_list(meta.get("tags")) + as_list(meta.get("topics"))}
    return terms | ({f"type:{meta['type']}"} if meta.get("type") else set())


def domains_of(meta):
    terms = terms_of(meta)
    if MAP_TAG in terms:
        terms.discard("type:guide")
    return [slug for slug, _, _, match in DOMAINS if terms & match]


def rewrite_links(body, source, pages, folders, repository=None):
    """Links to exported documents become wiki paths; links to other files of the repository go to Forgejo (at
    the repository's published branch or tag)."""
    repository = repository or Repository(REPOSITORY, ROOT, "branch/main", "", [], commits=False)
    base = posixpath.dirname(source)

    def target(match):
        label, link, title = match.groups()
        if re.match(r"[a-z][a-z0-9+.-]*:|#|//", link, re.I):
            return match.group(0)
        path, _, anchor = link.partition("#")
        resolved = posixpath.normpath(posixpath.join(base, path)) if not path.startswith("/") else path.lstrip("/")
        anchor = f"#{anchor}" if anchor else ""
        folder = resolved.rstrip("/")
        if resolved in pages:
            return f"[{label}](/{pages[resolved]}{anchor}{title})"
        if f"{folder}/README.md" in pages:
            return f"[{label}](/{pages[folder + '/README.md']}{anchor}{title})"
        if folder in folders:
            return f"[{label}](/{repository.prefix}{folder.lower()}{title})"
        if resolved != "." and not resolved.startswith("..") and (repository.root / resolved).exists():
            kind = "" if (repository.root / resolved).is_file() else "/"
            return f"[{label}]({repository.url(folder)}{kind}{anchor}{title})"
        return match.group(0)

    out, fenced = [], False
    for line in body.split("\n"):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        out.append(line if fenced else LINK.sub(target, line))
    return "\n".join(out)


def front_matter(title, description, tags, meta):
    data = {"title": title, "description": description, "published": True, "tags": tags, "editor": "markdown"}
    for key, name in (("updated", "date"), ("created", "dateCreated")):
        if meta.get(key):
            data[name] = f"{meta[key]}T00:00:00.000Z"
    return "---\n" + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000) + "---\n\n"


def provenance(repository, source):
    """Repository, the commit that last changed the file (immutable link), its path, and the file on its branch or tag."""
    commit = repository.last[source]
    return (f"**Source:** {repository.name} · commit [{commit[:12]}]({repository.url(source, commit)}) · "
            f"`{source}` · [on {repository.revision}]({repository.url(source)})")


def info_line(meta, repository, source):
    parts = [f"**{label}:** {meta[key]}" for key, label in (("id", "ID"), ("type", "Type"), ("status", "Status"), ("updated", "Updated")) if meta.get(key)]
    return "> " + " · ".join(parts + [provenance(repository, source)])


def related_line(meta, by_id, own_id):
    """The knowledge graph of the front matter, as links to the pages it names (a name without a page is left out)."""
    links = []
    for key in RELATIONS:
        for value in as_list(meta.get(key)):
            name = str(value)
            if name in by_id and name != own_id and by_id[name] not in links:
                links.append(by_id[name])
    return "> **Related:** " + " · ".join(f"[{title}](/{page})" for page, title in links) if links else ""


class Site:
    """Everything one export publishes: the repositories, their documents and the wiki path of each."""

    def __init__(self, repositories):
        self.repositories = repositories
        self.pages = {}       # (repository name, source) -> wiki path
        self.documents = []   # (repository, source, meta, title)
        for repository in repositories:
            for source in repository.documents:
                if repository.prefix:
                    path = repository.prefix.rstrip("/") if source == "README.md" else repository.prefix + page_path(source)
                else:
                    path = f"repositories/{repository.short}" if source == "README.md" else page_path(source)
                self.pages[(repository.name, source)] = path
                meta, title, _ = read(repository.root, source)
                self.documents.append((repository, source, meta, title))
        paths = list(self.pages.values())
        assert len(set(paths)) == len(paths), "two documents would land on the same wiki path"
        self.by_id = {}
        for repository, source, meta, title in self.documents:
            if meta.get("id") and not repository.prefix:
                self.by_id.setdefault(str(meta["id"]), (self.pages[(repository.name, source)], title))

    def of(self, repository):
        return {source: page for (name, source), page in self.pages.items() if name == repository.name}


def render(site, repository, source, folders):
    meta, title, body = read(repository.root, source)
    body = rewrite_links(body, source, site.of(repository), folders, repository)
    description = one_line(meta.get("summary") or meta.get("description"))
    related = related_line(meta, site.by_id, str(meta.get("id") or ""))
    head = f"# {title}\n\n{info_line(meta, repository, source)}\n" + (f">\n{related}\n" if related else "")
    if repository.prefix and source == "README.md":
        others = [(s, t) for r, s, _, t in site.documents if r is repository and s != "README.md"]
        if others:
            body += "\n\n## Documentation of this release\n\n" + "\n".join(
                f"- [{t}](/{site.pages[(repository.name, s)]}) (`{s}`)" for s, t in others)
    return front_matter(title, description, tags_of(meta), meta) + f"{head}\n{body}\n"


def table_row(cells):
    return "| " + " | ".join(str(cell).replace("|", "\\|") for cell in cells) + " |"


def index(folder, site, home, folders):
    """One page per folder: its sub-folders and its documents with status and summary."""
    title = INDEX_TITLES.get(folder, folder.rsplit("/", 1)[-1].replace("-", " ").capitalize())
    lines = [f"# {title}", "", f"> Generated from the repository: [{folder}/]({home.url(folder)}/)", ""]
    if folder in INDEX_NOTES:
        lines += [INDEX_NOTES[folder], ""]
    children = sorted(f for f in folders if posixpath.dirname(f) == folder)
    if children:
        lines += ["## Sections", ""] + [f"- [{INDEX_TITLES.get(c, c.rsplit('/', 1)[-1])}](/{c.lower()})" for c in children] + [""]
    here = [(s, m, t) for r, s, m, t in site.documents if r is home and posixpath.dirname(s) == folder]
    if here:
        lines += ["## Documents", "", "| Document | Status | Summary |", "|----------|--------|---------|"]
        for source, meta, doc_title in here:
            lines.append(table_row([f"[{doc_title}](/{site.pages[(home.name, source)]})", meta.get("status") or "",
                                    one_line(meta.get("summary"), 200)]))
        lines.append("")
    description = f"{title}: index of {folder}/ in the {home.short} repository"
    return front_matter(title, description, ["index"], {}) + "\n".join(lines)


def domain_members(site):
    """Domain slug -> its documents (maps first, then by type and title), for the domains that have any. The
    documents of docs/ are sorted by their front matter; each SDK repository's landing page belongs to `sdk`."""
    members = {slug: [] for slug, _, _, _ in DOMAINS}
    for repository, source, meta, title in site.documents:
        if repository.prefix:
            if source == "README.md":
                members["sdk"].append((repository, source, {"type": "repository", "status": repository.revision,
                                                            "summary": f"{repository.name}, release {repository.revision}"}, title))
        elif source.startswith("docs/"):
            for slug in domains_of(meta):
                members[slug].append((repository, source, meta, title))
    order = lambda item: (MAP_TAG not in terms_of(item[2]), str(item[2].get("type") or ""), item[3].lower())  # noqa: E731
    return {slug: sorted(items, key=order) for slug, items in members.items() if items}


def domain_page(slug, site, items):
    _, title, summary, match = next(d for d in DOMAINS if d[0] == slug)
    lines = [f"# {title}", "", f"> {summary} Documents whose front matter names one of: "
             + ", ".join(f"`{term}`" for term in sorted(match)) + ". [All domains](/domains)", "",
             "| Document | Type | Status | Summary |", "|----------|------|--------|---------|"]
    for repository, source, meta, doc_title in items:
        kind = "map" if MAP_TAG in terms_of(meta) else meta.get("type") or ""
        lines.append(table_row([f"[{doc_title}](/{site.pages[(repository.name, source)]})", kind, meta.get("status") or "",
                                one_line(meta.get("summary"), 200)]))
    return front_matter(title, f"Domain: {summary}", ["domain"], {}) + "\n".join(lines) + "\n"


def domains_index(members):
    lines = ["# Domains", "", "> The documentation by operational domain. A document appears in every domain its front "
             "matter names; a domain without documents has no page.", "",
             "| Domain | Covers | Documents |", "|--------|--------|-----------|"]
    lines += [table_row([f"[{title}](/domains/{slug})", summary, len(members[slug])]) for slug, title, summary, _ in DOMAINS if slug in members]
    return front_matter("Domains", "The DokuLab documentation by operational domain", ["index", "domain"], {}) + "\n".join(lines) + "\n"


def portal(site, home, members):
    """The wiki's home page: domains, entry documents, maps and the repositories with their published revision."""
    own = site.of(home)
    lines = ["# DokuLab documentation", "",
             f"> Generated from Git by `scripts/wiki-export.py`: export of {home.name} at "
             f"[{home.commit[:12]}]({FORGEJO}{home.name}/commit/{home.commit}). Each repository owns its documentation: "
             "change it there, never here. Every page names its repository, commit and path.", "", "## Domains", ""]
    lines += [f"- [{title}](/domains/{slug}) ({len(members[slug])})" for slug, title, _, _ in DOMAINS if slug in members]
    lines += ["", "## Start here", ""]
    for source in START_HERE:
        if source in own:
            meta, title, _ = read(home.root, source)
            lines.append(f"- [{title}](/{own[source]}): {one_line(meta.get('summary'), 160)}")
    hubs = sorted((meta.get("nav_order", 99), title, own[source]) for r, source, meta, title in site.documents
                  if r is home and source.startswith("docs/hubs/"))
    if hubs:
        lines += ["", "## Maps", ""] + [f"- [{title}](/{page})" for _, title, page in hubs]
    lines += ["", "## Repositories", "", "| Repository | Published revision | Documents |", "|------------|--------------------|-----------|"]
    for repository in site.repositories:
        landing = site.pages.get((repository.name, "README.md"))
        lines.append(table_row([f"[{repository.name}](/{landing})" if landing else repository.name,
                                f"{repository.revision} at [{repository.commit[:12]}]({FORGEJO}{repository.name}/commit/{repository.commit})",
                                len(repository.documents)]))
    records = [(f, INDEX_TITLES[f]) for f in ("docs/decisions", "milestones", "tasks", "history") if any(posixpath.dirname(s) == f for s in own)]
    if records:
        lines += ["", "## Records", ""] + [f"- [{title}](/{folder})" for folder, title in records]
    return front_matter("DokuLab documentation", "Portal of the DokuLab documentation, generated from Git", ["index", "home"], {}) + "\n".join(lines) + "\n"


def check_sensitive(name, text):
    for what, pattern in SENSITIVE:
        if pattern.search(text):
            raise ValueError(f"{name}: looks like it holds {what}; nothing exported (fix the source document)")


def home_repository(root=ROOT):
    return Repository(REPOSITORY, root, "branch/main", "", sources(root))


def sdk_repository(name, root, tag):
    return Repository(name, root, f"tag/{tag}", f"repositories/{name.rsplit('/', 1)[-1]}/", sdk_sources(root))


def registry(root=ROOT):
    """(repository, tag) of each SDK repository of the registry that is public and names a release tag."""
    section = (Path(root) / REGISTRY).read_text().split("\n## Registry", 1)[1].split("\n## ", 1)[0]
    found = []
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 7 or not re.fullmatch(r"`[\w.-]+/[\w.-]+`", cells[0]):
            continue
        name, tag = cells[0].strip("`"), TAG.search(cells[3])
        if name != REPOSITORY and tag and re.search(r"\bpublic\b", cells[5].lower()):
            found.append((name, tag.group(0)))
    return found


def fetch_repositories(work, entries, base=FORGEJO):
    """Each registry entry cloned at its tag, anonymously and read-only, into work. A failure stops the export: a
    repository left out would delete its pages from the wiki at the next pull."""
    repositories = []
    for name, tag in entries:
        target = Path(work) / name.replace("/", "__")
        clone = subprocess.run(["git", "-c", "advice.detachedHead=false", "clone", "--quiet", "--depth", "1", "--branch", tag,
                                f"{base}{name}.git", str(target)], env=dict(os.environ, GIT_TERMINAL_PROMPT="0"), capture_output=True, text=True)
        if clone.returncode != 0:
            raise RuntimeError(f"{name} {tag} could not be read: {clone.stderr.strip()[-300:]}")
        repositories.append(sdk_repository(name, target, tag))
    return repositories


def build(out, repositories=(), root=ROOT):
    """Write the tree into out; repositories are SDK repositories already checked out (sdk_repository)."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for entry in out.iterdir():
        if entry.name != ".git":
            shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
    home = home_repository(root)
    site = Site([home, *repositories])
    documents = home.documents
    folders = sorted({posixpath.dirname(s) for s in documents if "/" in s}
                     | {posixpath.dirname(posixpath.dirname(s)) for s in documents if s.count("/") > 1})
    folders = [f for f in folders if f]
    # A folder's index lives beside the folder; a document already filed there keeps the path.
    indexed = [f for f in folders if f.lower() not in site.pages.values()]
    written = {}
    for repository, source, _, _ in site.documents:
        written[f"{site.pages[(repository.name, source)]}.md"] = render(site, repository, source, set(indexed) if repository is home else set())
    for folder in indexed:
        written[f"{folder.lower()}.md"] = index(folder, site, home, indexed)
    members = domain_members(site)
    for slug, items in members.items():
        written[f"domains/{slug}.md"] = domain_page(slug, site, items)
    written["domains.md"] = domains_index(members)
    written["README.md"] = portal(site, home, members)
    for name, text in written.items():
        check_sensitive(name, text)
    written[MANIFEST] = json.dumps({
        "generator": "scripts/wiki-export.py", "pages": len(written),
        "repositories": [{"repository": r.name, "ref": r.ref, "commit": r.commit, "documents": len(r.documents)} for r in site.repositories],
    }, indent=2) + "\n"
    for name, text in sorted(written.items()):
        target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    return sorted(written)


def git(directory, *args, env=None, capture=False):
    return subprocess.run(["git", "-C", str(directory), *args], check=True, env=env, text=True, capture_output=capture)


def publish(remote, with_repositories=True, root=ROOT):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    token = os.environ.get("WIKI_EXPORT_TOKEN")
    if token:
        header = "Authorization: Basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.extraheader", GIT_CONFIG_VALUE_0=header)
    commit = git(root, "rev-parse", "HEAD", capture=True).stdout.strip()
    with tempfile.TemporaryDirectory(prefix="wiki-export-") as directory:
        # Read before the token is in any git call: the SDK repositories are public and fetched without it.
        repositories = fetch_repositories(Path(directory) / "sdk", registry(root)) if with_repositories else []
        work = Path(directory) / "tree"
        exists = subprocess.run(["git", "ls-remote", "--exit-code", "--heads", remote, BRANCH], env=env, capture_output=True).returncode == 0
        if exists:
            subprocess.run(["git", "clone", "--quiet", "--depth", "1", "--branch", BRANCH, remote, str(work)], check=True, env=env)
        else:
            work.mkdir()
            git(work, "init", "--quiet", "--initial-branch", BRANCH)
        files = build(work, repositories, root)
        git(work, "add", "--all")
        if not git(work, "status", "--porcelain", capture=True).stdout.strip():
            print(f"wiki-export: {len(files)} files, nothing changed since the last export")
            return
        identity = ["-c", "user.name=homelab-iac wiki export", "-c", "user.email=wiki-export@doku-lab.net"]
        git(work, *identity, "commit", "--quiet", "-m", f"docs: export of {commit}")
        git(work, "push", "--quiet", remote, f"HEAD:refs/heads/{BRANCH}", env=env)
        print(f"wiki-export: {len(files)} files pushed to the branch {BRANCH} (export of {commit[:12]})")


def trigger_pathspecs():
    """TRIGGERS as git pathspecs (`docs/**` is the folder docs)."""
    return [t[:-3] if t.endswith("/**") else t for t in TRIGGERS]


def freshness(remote, now=None):
    """Whether the branch `wiki` of remote is the export of main's newest change to what the export reads.

    Read-only and anonymous. `behind_since` is the commit time of the oldest commit on main, after the exported
    one, that touches a path the export reads (None when the export is current): the branch has been behind
    since then. `pages` is the number of pages of the export, which the wiki should hold too."""
    now = int(now if now is not None else time.time())
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    with tempfile.TemporaryDirectory(prefix="wiki-freshness-") as directory:
        subprocess.run(["git", "init", "--quiet", "--bare", directory], check=True, capture_output=True)
        subprocess.run(["git", "-C", directory, "fetch", "--quiet", "--filter=blob:none", remote,
                        "+refs/heads/main:refs/heads/main", f"+refs/heads/{BRANCH}:refs/heads/{BRANCH}"],
                       check=True, env=env, capture_output=True)
        manifest = json.loads(git_out(directory, "show", f"{BRANCH}:{MANIFEST}"))
        exported = next(r["commit"] for r in manifest["repositories"] if r["repository"] == REPOSITORY)
        main = git_out(directory, "rev-parse", "main")
        if subprocess.run(["git", "-C", directory, "merge-base", "--is-ancestor", exported, "main"], capture_output=True).returncode != 0:
            raise ValueError(f"the exported commit {exported[:12]} is not on main")
        log = git_out(directory, "log", "--reverse", "--format=%H %ct", f"{exported}..main", "--", *trigger_pathspecs())
        pending = [line.split() for line in log.split("\n") if line]
    return {"main": main, "exported": exported, "current": not pending, "behind_since": int(pending[0][1]) if pending else None,
            "pending_commits": len(pending), "pages": int(manifest["pages"]), "checked_at": now}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--out")
    group.add_argument("--publish")
    group.add_argument("--freshness")
    parser.add_argument("--no-repositories", action="store_true", help="leave the SDK repositories out (offline)")
    args = parser.parse_args()
    if args.freshness:
        print(json.dumps(freshness(args.freshness), sort_keys=True))
    elif args.publish:
        publish(args.publish, not args.no_repositories)
    else:
        with tempfile.TemporaryDirectory(prefix="wiki-export-") as directory:
            repositories = [] if args.no_repositories else fetch_repositories(directory, registry())
            files = build(args.out, repositories)
        print(f"wiki-export: {len(files)} files written to {args.out}")


if __name__ == "__main__":
    sys.exit(main())
