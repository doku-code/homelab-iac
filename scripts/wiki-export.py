#!/usr/bin/env python3
"""Writes the DokuLab documentation as the tree the wiki pulls (TASK-029, TASK-088, TASK-111; ADR-029).

The wiki (Wiki.js, services/wiki) takes its pages from the branch `wiki` of this repository through its Git
storage, in pull-only mode: the repositories are the source, the wiki is a reader's view of them. This script is
the one publication of the documentation (the Forgejo built-in wiki is no longer published, ADR-029). It builds
that branch's content:

- from this repository: README.md and docs/, as far as Git tracks them (an untracked or ignored file, `.local/`
  above all, is never read), without the archive and the generated bulk (EXCLUDED_FILES). The task records,
  milestones, history records and AGENTS.md (RECORDS_ON_FORGEJO) stay in Git and are linked on Forgejo wherever
  a page refers to them;
- from each SDK repository of the registry (docs/architecture/dokulab-program.md, section "Registry") that is
  public and names a release tag: its tracked Markdown at that tag, under repositories/<name>/;
- a portal home (the wiki's home page, README.md of the tree) arranged by audience (AUDIENCES: using the
  platform, operating it, developing the SDKs, decisions, reference), a domain overview and one page per
  operational domain that has documents (domains/), grouped by the documents' own front matter (tags, topics,
  type), and one index page per folder;
- every page gets the front matter the wiki reads (title, description, tags, `editor: markdown`), its title
  as first heading, and one line of provenance: repository, the commit that last changed the file (an
  immutable link), its path and a link to the file on its branch or tag; the related documents its front
  matter names are linked under it (a page of the wiki, or the record on Forgejo);
- links between documents become wiki paths, links to anything else of a repository become links to the file
  on Forgejo;
- what the wiki renders otherwise than Forgejo is written in its own form (for_the_wiki): a Mermaid fence inside a
  diagram block, two adjacent tables kept apart, a pipe in a code span of a table cell as an HTML code element;
- `.wiki-export.json` records what was exported from which commit (the wiki never reads a file whose name
  starts with a dot); the scheduled check windmill/f/wiki/freshness.py compares it with main.

Only regular files are read (never a symbolic link, a submodule or a path that leads out of the repository), each
at most MAX_DOCUMENT bytes of UTF-8; anything else is left out and named on stderr. A document whose front matter
says `visibility: private` is not exported; a page that looks like it holds a credential stops the export (a second
net behind gitleaks, not a replacement). The output is the same for the same commits: no clock, no random order.

  wiki-export.py --out DIR [--no-repositories]   write the tree into DIR (emptied first, except .git)
  wiki-export.py --publish REMOTE                write it and push it to the branch `wiki` of REMOTE, as one
                                                 commit on top of the previous export (never forced: the wiki
                                                 applies the diff between the commit it last pulled and the new
                                                 one, deletions and renames included); nothing is pushed when
                                                 nothing changed
The push uses git's own credentials; when WIKI_EXPORT_TOKEN is set it is taken out of this process's environment at
start and given, as a header in the environment, to the one `git push` only (never on a command line, never in a URL,
never to another child). An export never replaces a newer one: when the branch already holds the export of a commit
that is not an ancestor of HEAD (a newer main, or a re-run of an old job), nothing is pushed. The SDK repositories are
read anonymously: they are public. A registry row pins each release tag to its commit; the tag is checked against it
before the clone, and a newer release tag of the same repository is named in the output (the row is behind).
"""
import argparse
import base64
import json
import os
import posixpath
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import stat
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
SINGLE = ["README.md"]
TREES = ["docs"]
EXCLUDED = ("docs/archive/",)
# Generated bulk of docs/: the harness's catalogue and dashboard (tens of kilobytes of tables each, rewritten by every
# change of a document). They stay in Git and are linked on Forgejo.
EXCLUDED_FILES = ("docs/knowledge-map.md", "docs/dashboard.md")
# Records kept in Git and not published (audit A3-06, ADR-029): the work state of tasks and milestones is
# OpenProject's (ADR-027), their text is read on Forgejo. A page that links one, or names one in its front matter,
# leads to the file on Forgejo; the portal home links each folder there.
RECORDS_ON_FORGEJO = [("tasks", "Task records"), ("milestones", "Milestones"), ("history", "History records"),
                      ("AGENTS.md", "Agent instructions")]
# What a change of on main re-exports: the `paths` of .forgejo/workflows/harness-wiki-publish.yml (tests/wiki.py
# checks they are the same, and that windmill/f/wiki/freshness.py looks for the same paths).
# The records kept on Forgejo are in it: the export reads their titles and link targets (Related lines, links).
# Not in it: the other repository files a document links to (rewrite_links checks they exist); a link to one added
# or removed later is corrected by the next export.
TRIGGERS = ["README.md", "docs/**", "tasks/**", "milestones/**", "history/**", "AGENTS.md", "scripts/wiki-export.py",
            "scripts/docs-maps.py", ".forgejo/workflows/harness-wiki-publish.yml"]
INDEX_TITLES = {
    "docs": "Documentation", "docs/architecture": "Architecture", "docs/decisions": "Decisions", "docs/guides": "Guides",
    "docs/investigations": "Investigations", "docs/hubs": "Maps", "docs/reference": "Reference", "docs/reference/external": "External references",
    "docs/issues": "Known issues", "repositories": "Repositories",
}
INDEX_NOTES = {
    "docs/decisions": "Decision records are snapshots: a later decision supersedes an earlier one, it does not edit it.",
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
    ("plane", "Work tracking and orchestration", "OpenProject, the retired Plane, and how the agents of the program are coordinated.",
     {"plane", "openproject", "orchestration", "agents", "program", "delegation", "subagents", "worktrees", "background-sessions",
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
# Domains whose documents are mostly one folder that already has its index page: the domain page links to that index
# and lists only its documents outside the folder.
DOMAIN_INDEXES = {"decisions": "docs/decisions", "procedures": "docs/guides"}
# The maps (docs/hubs, tag `map`) are ways in: they appear in the domains of their subject, not under procedures.
MAP_TAG = "map"
# The portal home, by audience: (slug, title, who it is for, entry documents, domains). Every domain belongs to
# exactly one audience; every entry is a published document (tests/wiki.py checks both).
AUDIENCES = [
    ("using", "Using the platform", "What runs, where it answers and how to sign in.",
     ["docs/hubs/service-catalog.md", "docs/hubs/network-map.md", "docs/hubs/identity-and-secrets-map.md"],
     ["services"]),
    ("operating", "Operating the platform", "The current state, the procedures, backup and recovery, what to do when something fails.",
     ["docs/handoff.md", "docs/hubs/operations.md", "docs/hubs/infrastructure-map.md", "docs/hubs/deployment-map.md",
      "docs/architecture/backup-and-recovery.md", "docs/guides/tracing-a-failed-request.md"],
     ["proxmox", "network", "storage", "kubernetes", "data-services", "garage", "recovery", "security", "forgejo",
      "procedures", "troubleshooting"]),
    ("developing", "Developing the SDKs", "The DokuLab repositories, their published releases and how the program builds them.",
     ["docs/architecture/dokulab-program.md", "docs/hubs/ci-cd-map.md", "docs/guides/engineering-orchestration.md"],
     ["sdk", "plane"]),
    ("decisions", "Decisions", "Why the platform is built the way it is: the decision records and the vision they serve.",
     ["docs/hubs/architecture-decisions.md", "docs/project-overview.md"],
     ["decisions"]),
    ("reference", "Reference", "Architecture, inventory, the maps and the external interfaces the platform uses.",
     ["docs/architecture/platform.md", "docs/reference/infrastructure-inventory.md", "docs/home.md",
      "docs/hubs/architecture-map.md", "docs/hubs/dependency-map.md"],
     ["architecture"]),
]
RELATIONS = ["related", "related_decisions", "related_tasks", "related_milestones", "depends_on", "superseded_by"]
# A page that looks like it holds a credential stops the export (what was matched is named, never the value).
SENSITIVE = [
    ("a private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("an authorization header with a value", re.compile(r"Authorization:\s*(?:Basic|Bearer)\s+[A-Za-z0-9+/=._-]{20,}")),
    ("an access token", re.compile(r"\b(?:ghp|gho|ghs|glpat)_[A-Za-z0-9]{20,}")),
    # AWS's documented example keys end in EXAMPLE and are allowed.
    ("an AWS-style access key", re.compile(r"\bAKIA(?![0-9A-Z]{9}EXAMPLE\b)[0-9A-Z]{16}\b")),
    ("an age secret key", re.compile(r"\bAGE-SECRET-KEY-1[0-9A-Z]{50,}")),
    ("a NetBox token", re.compile(r"\bnbt_[A-Za-z0-9]{8,}\.?[A-Za-z0-9]{16,}")),
    ("a Phase service token", re.compile(r"\bpss_(?:service|user):v\d+:[A-Za-z0-9:_-]{20,}")),
    ("a token or password assigned a 40-character hexadecimal value",
     re.compile(r"(?i)\b(?:[a-z0-9]+[_-])*(?:token|password|passwd|secret|api_key)\b[\"']?\s*[=:]\s*[\"']?[0-9a-f]{40}\b")),
]
FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)
LEADING_COMMENT = re.compile(r"\A\s*<!--.*?-->\s*", re.S)
LINK = re.compile(r"(?<!\!)\[([^\]\n]*)\]\(([^)\s]+)((?:\s+\"[^\"]*\")?)\)")
H1 = re.compile(r"\A#[ \t]+(.+?)[ \t]*\n")
TAG = re.compile(r"\bv\d+\.\d+\.\d+\b")
PINNED = re.compile(r"\bcommit ([0-9a-f]{40})\b")
MAX_DOCUMENT = 1_000_000          # bytes of one document
MAX_REPOSITORY = 200_000_000      # bytes of one SDK repository's checkout
GIT_TIMEOUT = 120                 # seconds of one clone or ls-remote


def git_out(directory, *args):
    return subprocess.run(["git", "-C", str(directory), *args], check=True, text=True, capture_output=True).stdout.strip()


def skipped(root, name, reason):
    print(f"wiki-export: {Path(root).name}/{name} not published: {reason}", file=sys.stderr)


def tracked(root, paths):
    """The regular files Git tracks under these paths: an ignored or untracked file is never published, nor a symbolic
    link (mode 120000) or a submodule, nor a file whose path leads through a link or out of the repository."""
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-s", "-z", "--", *paths], check=True, capture_output=True).stdout
    base, found = Path(root).resolve(), []
    for entry in out.decode().split("\0"):
        if not entry:
            continue
        info, name = entry.split("\t", 1)
        if info.split()[0] not in ("100644", "100755"):
            if name.endswith(".md"):
                skipped(root, name, f"not a regular file in Git (mode {info.split()[0]})")
            continue
        path = Path(root) / name
        if path.is_symlink() or path.resolve() != base / name or not path.is_file():
            if name.endswith(".md"):
                skipped(root, name, "a link, or not a regular file under the repository")
            continue
        found.append(name)
    return sorted(found)


def content(root, source):
    """A document's text, read without following a link, or None (named on stderr) when it is not a regular file,
    larger than MAX_DOCUMENT or not UTF-8."""
    try:
        descriptor = os.open(Path(root) / source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        skipped(root, source, f"cannot be opened ({error.strerror})")
        return None
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_DOCUMENT:
            skipped(root, source, f"not a regular file of at most {MAX_DOCUMENT} bytes")
            return None
        data = handle.read(MAX_DOCUMENT + 1)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        skipped(root, source, "not UTF-8 text")
        return None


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


def publishable(root, source):
    """Readable as a document (content) and not marked `visibility: private`."""
    text = content(root, source)
    if text is None:
        return False
    try:
        meta, _ = split(text)
    except yaml.YAMLError:
        meta = {}
    return str(meta.get("visibility") or "").strip().lower() != "private"


def hidden(source):
    return any(part.startswith(".") for part in source.split("/"))


def eligible(root, paths):
    """The Markdown documents under paths that the export's rules allow: tracked regular files outside hidden folders,
    not marked private. scripts/openproject-migrate.py (retired, TASK-126) applied the same rules to the task
    records, which the portal does not publish."""
    return [s for s in tracked(root, paths) if s.endswith(".md") and not hidden(s) and publishable(root, s)]


def sources(root=ROOT):
    """This repository's published documents: eligible, outside the archive, not generated bulk."""
    return [s for s in eligible(root, SINGLE + TREES)
            if (s in SINGLE or "/" in s) and not s.startswith(EXCLUDED) and s not in EXCLUDED_FILES]


def records(root=ROOT):
    """The records kept on Forgejo that a front matter can name: ID -> (Forgejo URL of the file, title). A record
    marked `visibility: private` is left out: its id and title never reach a published Related line."""
    found = {}
    for source in tracked(root, [path for path, _ in RECORDS_ON_FORGEJO]):
        if not source.endswith(".md"):
            continue
        text = content(root, source)
        try:
            meta = split(text)[0] if text else {}
        except yaml.YAMLError:
            meta = {}
        if str(meta.get("visibility") or "").strip().lower() == "private":
            continue
        if meta.get("id"):
            title = str(meta.get("title") or Path(source).stem)
            found.setdefault(str(meta["id"]), (SOURCE_URL + source, f"{meta['id']} — {title}" if not title.startswith(str(meta["id"])) else title))
    return found


def sdk_sources(root):
    """An SDK repository's published documents: its tracked Markdown outside tests/ and hidden folders."""
    return [s for s in tracked(root, ["*.md"]) if not hidden(s) and "tests" not in s.split("/")[:-1] and publishable(root, s)]


def read(root, source):
    meta, text = split(content(root, source) or "")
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


def related_line(meta, by_id, own_id, on_forgejo=None):
    """The knowledge graph of the front matter, as links to the pages it names, or to the record on Forgejo for a
    task, milestone or history record (a name with neither is left out)."""
    links, on_forgejo = [], on_forgejo or {}
    for key in RELATIONS:
        for value in as_list(meta.get(key)):
            name = str(value)
            if name == own_id:
                continue
            target = (f"/{by_id[name][0]}", by_id[name][1]) if name in by_id else on_forgejo.get(name)
            if target and target not in links:
                links.append(target)
    return "> **Related:** " + " · ".join(f"[{title}]({url})" for url, title in links) if links else ""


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
        self.on_forgejo = {}  # ID -> (URL, title) of the records kept on Forgejo (filled by build)

    def of(self, repository):
        return {source: page for (name, source), page in self.pages.items() if name == repository.name}


def render(site, repository, source, folders):
    meta, title, body = read(repository.root, source)
    body = rewrite_links(body, source, site.of(repository), folders, repository)
    description = one_line(meta.get("summary") or meta.get("description"))
    related = related_line(meta, site.by_id, str(meta.get("id") or ""), site.on_forgejo if not repository.prefix else None)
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


def page_heading(text):
    """(title, description) of a page the export wrote, from its front matter."""
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    data = (yaml.safe_load(match.group(1)) if match else None) or {}
    return str(data.get("title") or ""), one_line(data.get("description") or "", 200)


def folder_indexes(written):
    """An index page for every folder of the tree that has none yet. The wiki's menu links a folder to the page at the
    folder's own path (navigationAutomation.ts, folderCreated: `showLink`), and without one that link answers "This
    page does not exist yet": so every folder gets a page, listing what it holds, one line each (its sub-folders, then
    its pages, by title). The folder indexes of docs/ (index) and the domains index are written before and kept."""
    names = [name[:-3] for name in written if name.endswith(".md")]
    folders = {"/".join(name.split("/")[:depth]) for name in names for depth in range(1, name.count("/") + 1)}
    pages, made = set(names), {}
    titled = lambda path: INDEX_TITLES.get(path, path.rsplit("/", 1)[-1].replace("-", " ").capitalize())  # noqa: E731
    for folder in sorted(folders - pages):
        title = titled(folder)
        lines = [f"# {title}", "", f"Generated: what the wiki holds under `/{folder}`, one line each.", ""]
        children = sorted(f for f in folders if posixpath.dirname(f) == folder)
        if children:
            lines += ["## Sections", ""]
            for child in children:
                name = page_heading(written[f"{child}.md"])[0] if child in pages else ""
                lines.append(f"- [{name or titled(child)}](/{child})")
            lines.append("")
        here = sorted((page_heading(written[f"{n}.md"]), n) for n in names if posixpath.dirname(n) == folder and n not in folders)
        if here:
            lines += ["## Pages", ""]
            lines += [f"- [{name or n.rsplit('/', 1)[-1]}](/{n})" + (f": {description}" if description else "")
                      for (name, description), n in here]
            lines.append("")
        made[f"{folder}.md"] = front_matter(title, f"{title}: index of /{folder}", ["index"], {}) + "\n".join(lines)
    return made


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
             + ", ".join(f"`{term}`" for term in sorted(match)) + ". [All domains](/domains)", ""]
    folder = DOMAIN_INDEXES.get(slug)
    if folder:
        inside = [item for item in items if posixpath.dirname(item[1]) == folder and not item[0].prefix]
        items = [item for item in items if item not in inside]
        lines += [f"The {len(inside)} documents of `{folder}/` are listed in [{INDEX_TITLES.get(folder, folder)}](/{folder}); "
                  + ("the others:" if items else "there are no others."), ""]
    if items:
        lines += ["| Document | Type | Status | Summary |", "|----------|------|--------|---------|"]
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


def portal(site, home, members, statuses=None):
    """The wiki's home page, by audience (AUDIENCES): for each, its entry documents and its domains; the repositories
    with their published revision and registry status under "Developing the SDKs"; the records kept on Forgejo."""
    own, statuses = site.of(home), statuses or {}
    lines = ["# DokuLab documentation", "",
             f"> Generated from Git by `scripts/wiki-export.py`: export of {home.name} at "
             f"[{home.commit[:12]}]({FORGEJO}{home.name}/commit/{home.commit}). Each repository owns its documentation: "
             "change it there, never here. Every page names its repository, commit and path.", ""]
    hubs = sorted((meta.get("nav_order", 99), title, own[source]) for r, source, meta, title in site.documents
                  if r is home and source.startswith("docs/hubs/"))
    for slug, title, who, entries, domains in AUDIENCES:
        lines += [f"## {title}", "", who, ""]
        for source in entries:
            if source in own:
                meta, doc_title, _ = read(home.root, source)
                lines.append(f"- [{doc_title}](/{own[source]}): {one_line(meta.get('summary'), 160)}")
        listed = [f"[{d_title}](/domains/{d_slug}) ({len(members[d_slug])})" for d_slug, d_title, _, _ in DOMAINS
                  if d_slug in domains and d_slug in members]
        if listed:
            lines.append("- By topic: " + " · ".join(listed))
        if slug == "decisions" and any(posixpath.dirname(s) == "docs/decisions" for s in own):
            lines.append("- [Every decision record](/docs/decisions)")
        if slug == "reference" and hubs:
            lines.append("- Maps: " + " · ".join(f"[{h_title}](/{page})" for _, h_title, page in hubs))
        if slug == "developing":
            lines += ["", "| Repository | Published revision | Status | Documents |", "|------------|--------------------|--------|-----------|"]
            for repository in site.repositories:
                landing = site.pages.get((repository.name, "README.md"))
                lines.append(table_row([f"[{repository.name}](/{landing})" if landing else repository.name,
                                        f"{repository.revision} at [{repository.commit[:12]}]({FORGEJO}{repository.name}/commit/{repository.commit})",
                                        statuses.get(repository.name, ""), len(repository.documents)]))
        lines.append("")
    lines += ["## Kept in Git, not published here", "",
              "Read them on Forgejo. The work state of tasks and milestones is OpenProject's (ADR-027).", ""]
    lines += [f"- [{title}]({home.url(path)}{'' if path.endswith('.md') else '/'})" for path, title in RECORDS_ON_FORGEJO]
    lines += [f"- [{read(home.root, path)[1]}]({home.url(path)})" for path in EXCLUDED_FILES if (Path(home.root) / path).is_file()]
    return front_matter("DokuLab documentation", "Portal of the DokuLab documentation, generated from Git", ["index", "home"], {}) + "\n".join(lines) + "\n"


# What the wiki's renderer needs that Forgejo does not (Wiki.js 3.5.0, docs/reference/external/wiki-js-3-5-git-storage-
# navigation-and-metrics.md). Applied to the exported tree only: the repository's Markdown stays the GFM Forgejo renders.
# - A Mermaid fence is drawn only as the body of a diagram block (frontend/src/renderers/shared.js:323-331, blocks/
#   block-diagram/component.js): `::block-diagram`, the fence unchanged, then `::` (the block fence frontend/src/helpers/
#   blocks.js:126-127 and 188-190 write for a block whose template holds no `::`).
# - Two tables apart only by blank lines are one table to the MultiMarkdown plugin the site setting `multimdTable` turns
#   on (multibody): a reference definition between them ends the first whatever the setting, and renders as nothing.
# - A pipe in a code span of a table row splits the cell in GFM unless escaped, and stays escaped (`\|`) with the
#   MultiMarkdown plugin: written as an HTML code element whose punctuation is character references, it is one cell
#   holding `|` either way (the site setting `allowHTML`, on by default).
DIAGRAM_BLOCK = ("::block-diagram", "::")
TABLE_SEPARATOR = "[//]: # (end of table)"
WIKI_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
CODE_SPAN = re.compile(r"(?<!\\)(`+)(?!`)(.+?)(?<!`)\1(?!`)")


def fence_opening(line):
    """The fence a line opens or closes (WIKI_FENCE), or None: a backtick fence whose info string holds a backtick is
    not a fence in CommonMark, it is text (a code span perhaps)."""
    opening = WIKI_FENCE.match(line)
    if opening and opening.group(1)[0] == "`" and "`" in opening.group(2):
        return None
    return opening


def code_element(match):
    code = match.group(2).replace("\\|", "|")
    if "|" not in code:
        return match.group(0)
    # Every character but letters, digits and spaces as a character reference: inside an HTML element the text is still
    # Markdown (emphasis, links) and MDC (`{...}` inline props), and a decoded character is never syntax.
    return "<code>" + "".join(c if c.isalnum() or c == " " else f"&#{ord(c)};" for c in code) + "</code>"


def for_the_wiki(text):
    """A page's Markdown in the forms this wiki renders as meant (see above, and escape_brackets); fenced code is left as
    it is."""
    out, fence, block, last_row, opened = [], None, False, None, 0
    for line in text.split("\n"):
        opening = fence_opening(line)
        if fence:
            out.append(line)
            if opening and opening.group(1)[0] == fence[0] and len(opening.group(1)) >= len(fence) and not opening.group(2).strip():
                fence = None
                if block:
                    out.append(DIAGRAM_BLOCK[1])
                    block = False
            continue
        if opening:
            fence = opening.group(1)
            block = opening.group(2).strip().split(" ")[0].split("{")[0] == "mermaid" and not line.startswith(" ")
            if block:
                opened = len(out)
                out.append(DIAGRAM_BLOCK[0])
            out.append(line)
            last_row = None
            continue
        if TABLE_ROW.match(line):
            if last_row is not None and last_row < len(out) - 1:
                out[last_row + 1:] = ["", TABLE_SEPARATOR, ""]
            out.append(CODE_SPAN.sub(code_element, line))
            last_row = len(out) - 1
            continue
        if line.strip():
            last_row = None
        out.append(line)
    if block:  # a fence left open runs to the end of the page: a closing marker would land inside it, so no block
        del out[opened]
    return escape_brackets("\n".join(out))

# Text in braces outside code is dropped by the wiki's Markdown renderer (Wiki.js 3.8.1, frontend/src/renderers/
# markdown.js; docs/reference/external/wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it.md), and Forgejo
# shows it, so the loss is silent. Two plugins share `{`: markdown-it-mdc 0.2.12's inline props take a brace stuck to the
# character before it, up to the next `}` or to the end of the inline text (`truenas_info{version}` renders as
# `truenas_info`), and markdown-it-attrs 5.0.1 takes the others when they end a paragraph, heading, list item or cell, or
# follow an inline element. Which exact positions survive depends on both plugins and on how Wiki.js wraps them, and no
# escape has been seen to survive a live render yet: so every `{` in inline text is refused, certain rather than clever.
# Not inline text, so not checked: front matter, fenced code (also inside a blockquote), code spans, HTML comments, the
# inside of an HTML tag and a link's destination. Indented code blocks are not recognised: write code fenced. The fix
# is to write the expression as code. This repository's pages stop the export; an SDK repository's pages are published
# unchanged with a warning (the lead's decision, 2026-12-08: another repository's release never blocks this one's).
HTML_TAG = re.compile(r"</?[A-Za-z][^<>]*>")
LINK_DESTINATION = re.compile(r"\]\([^()\s]*(?:\([^()\s]*\)[^()\s]*)*(?:\s+\"[^\"]*\")?\)")
REFERENCE_DEFINITION = re.compile(r"^ {0,3}\[[^\]]+\]:\s*\S+")
BLOCK_START = re.compile(r"^\s*(?:[-*+]\s|\d+[.)]\s)")
HEADING = re.compile(r"^ {0,3}#{1,6}(?:\s|$)")
QUOTE = re.compile(r"^ {0,3}> ?")
HTML_COMMENT_BLOCK = re.compile(r"^ {0,3}<!--")


def quoted(line, most=None):
    """(blockquote depth, the line without its markers): at most `most` markers are read (inside a fence opened at depth
    d, a `>` past the d-th is the code's own text)."""
    depth = 0
    while (most is None or depth < most) and (marker := QUOTE.match(line)):
        depth, line = depth + 1, line[marker.end():]
    return depth, line


def inline_code_and_comments(text):
    """text with every code span (CommonMark: a run of n backticks up to the next run of exactly n, across line breaks)
    and every inline HTML comment replaced by spaces, line breaks kept, so positions still map to lines. Whichever
    starts first wins, as in markdown-it: a code span holding `<!--` opens no comment. Unmatched, both stay as text."""
    out, at = [], 0
    while at < len(text):
        if text[at] == "\\" and at + 1 < len(text) and text[at + 1] in "`<\\":  # escaped: opens neither
            out.append(text[at:at + 2])
            at += 2
            continue
        if text.startswith("<!--", at):
            end = text.find("-->", at + 4)
            if end != -1:
                out.append("".join("\n" if c == "\n" else " " for c in text[at:end + 3]))
                at = end + 3
                continue
        if text[at] != "`":
            out.append(text[at])
            at += 1
            continue
        run = len(text[at:]) - len(text[at:].lstrip("`"))
        found = re.compile(r"(?<!`)" + "`" * run + r"(?!`)").search(text, at + run)
        if not found:
            out.append("`" * run)
            at += run
            continue
        out.append("".join("\n" if c == "\n" else " " for c in text[at:found.end()]))
        at = found.end()
    return "".join(out)


def brace_forms(text):
    """[(line number, the braced text)] for every `{` in this page's inline text (see above): the export refuses them,
    wiki-admin.py verify looks for each in the stored render."""
    lines = text.split("\n")
    first = 0
    if lines and lines[0] == "---":  # the export's front matter: read by the wiki's import, never rendered
        first = next((i + 1 for i in range(1, len(lines)) if lines[i] == "---"), 0)
    blocks, block, fence, comment, depth_before = [], [], None, None, 0

    def close():
        if block:
            blocks.append(list(block))
            block.clear()

    for number in range(first, len(lines)):
        depth, line = quoted(lines[number])
        if fence and depth < fence[1]:  # the blockquote holding the fence ended, and the fence with it
            fence = None
        if fence:
            line = quoted(lines[number], fence[1])[1]
            opening = fence_opening(line)
            if opening and opening.group(1)[0] == fence[0][0] and len(opening.group(1)) >= len(fence[0]) and not opening.group(2).strip():
                fence = None
            continue
        if comment:  # an HTML block that is a comment runs to the line holding `-->`, blank lines and fences included,
            # or to the end of its container: the blockquote it is in, or the list item it is indented under
            indent = len(line) - len(line.lstrip(" "))
            if depth < comment[0] or (line.strip() and indent < comment[1]):
                comment = None
            else:
                comment = None if "-->" in line else comment
                continue
        if HTML_COMMENT_BLOCK.match(line):
            close()
            if "-->" not in line[line.index("<!--") + 4:]:
                comment = (depth, len(line) - len(line.lstrip(" ")))
            continue
        opening = fence_opening(line)
        if opening:
            close()
            fence = (opening.group(1), depth)
            continue
        # One inline text: a paragraph or list item runs over its lines (a code span may too); a table row, a heading,
        # the start of an item or a change of blockquote depth begins a new one, and a heading is one line.
        if not line.strip() or TABLE_ROW.match(line) or BLOCK_START.match(line) or HEADING.match(line) or depth != depth_before:
            close()
        depth_before = depth
        if line.strip():
            block.append((number + 1, line))
        if TABLE_ROW.match(line) or HEADING.match(line):
            close()
    close()
    found = []
    for block in blocks:
        text_lines = inline_code_and_comments("\n".join(line for _, line in block)).split("\n")
        for (number, _), line in zip(block, text_lines):
            line = HTML_TAG.sub(lambda m: " " * len(m.group(0)), LINK_DESTINATION.sub(lambda m: "]" + " " * (len(m.group(0)) - 1),
                                                                                 REFERENCE_DEFINITION.sub(lambda m: " " * len(m.group(0)), line)))
            for at, char in enumerate(line):
                if char != "{":
                    continue
                end = line.find("}", at)
                found.append((number, line[at:end + 1] if end != -1 else line[at:].rstrip()))
    return found


def source_lines(source_text):
    """Braced text -> the lines of the source holding it outside code, in order, as the export reads the source: so an
    occurrence is named by its own line, never by an earlier copy inside code. One pass per page."""
    lines = {}
    for number, found in brace_forms(for_the_wiki(source_text)):
        lines.setdefault(found, []).append(number)
    return lines


def outside_code(raw):
    """The braced texts of a source outside code, front matter values included (a title or summary reaches the
    generated pages from there)."""
    lines = raw.split("\n")
    head = []
    if lines and lines[0] == "---":
        end = next((i for i in range(1, len(lines)) if lines[i] == "---"), 0)
        head = lines[1:end]
    return {snippet for _, snippet in brace_forms(raw)} | {snippet for _, snippet in brace_forms("\n\n".join(head))}


def check_braces(written, origins=None, warnings=None, own=None):
    """Find the text a page holds that the wiki's renderer would drop (see brace_forms), naming each place: the source
    file and line for a document, else the exported page and its line. origins: exported name -> (repository, root,
    source, whether it is an SDK repository's). An SDK repository's page is advisory: one line per occurrence on stderr,
    appended to warnings, the page published unchanged; any other stops the export (ValueError), nothing written.
    A generated page (index, domain, portal) is advisory for a text only when all three hold: the page holds it more
    often than own (the generated pages as this repository alone writes them) does, an SDK source holds it outside code,
    and no source of this repository holds it anywhere."""
    problems, origins, own = [], origins or {}, own or {}
    sources = {name: content(origin[1], origin[2]) or "" for name, origin in origins.items()}
    sdk = {name: outside_code(held) for name, held in sorted(sources.items()) if origins[name][3]}
    home = [held for name, held in sources.items() if not origins[name][3]]
    for name, text in sorted(written.items()):
        if not name.endswith(".md"):
            continue
        origin, original = origins.get(name), sources.get(name)
        lines = source_lines(original) if original is not None else {}
        own_counts = {}
        for _, snippet in brace_forms(own.get(name, "")):
            own_counts[snippet] = own_counts.get(snippet, 0) + 1
        seen = {}
        for number, snippet in brace_forms(text):
            ordinal = seen[snippet] = seen.get(snippet, -1) + 1
            where = f"{name} (exported) line {number}"
            if ordinal < len(lines.get(snippet, ())):
                where = f"{origin[2]}:{lines[snippet][ordinal]}"
            owner = origin
            if origin is None and ordinal >= own_counts.get(snippet, 0):  # not written by this repository's own pages
                copied = next((other for other, held in sdk.items() if snippet in held), None)
                if copied and not any(snippet in held for held in home):
                    owner, where = origins[copied], f"{name} (exported) line {number}, from {origins[copied][2]}"
            if owner and owner[3]:
                line = f"{owner[0]} {where}: {snippet!r}"
                print(f"wiki-export: warning: text in braces outside code, which the wiki's renderer drops: {line} "
                      "(published unchanged; write it as code in that repository)", file=sys.stderr)
                if warnings is not None:
                    warnings.append(line)
            else:
                problems.append(f"{where}: {snippet!r}")
    if problems:
        raise ValueError("text in braces outside code, which the wiki's renderer drops (markdown-it-mdc, markdown-it-attrs); "
                         "write it as code (`...`); nothing exported:\n  " + "\n  ".join(problems))


# A bare pair of square brackets loses its brackets in the wiki's render: markdown-it-mdc 0.2.12's inline span rule,
# registered before `link`, reads every `[` up to its matching `]` (or, with none, to the end of the inline text) as
# `<span>` unless the character after that `]` is `(` or `[`, so `[verified: source]` is stored as
# `<span>verified: source</span>`. Wiki.js 3.8.1 (frontend/src/renderers/markdown.js) wraps the rule: a footnote
# reference `[^…`, a task-list marker `[ ] `/`[x] ` at the start of the inline text and a shortcut reference whose label
# has a definition on the page are left to their own rules. markdown-it 15.0.3's `escape` rule runs before it, so a
# backslash-escaped `\[` is plain text (read in the source; unverified live). The export therefore writes `\[` and `\]`
# for every pair the span rule would take, outside code, and leaves links, references, footnotes, images, task lists,
# definitions, bare URLs, HTML, front matter and the page's leading heading as they are (Wiki.js's import takes that
# heading's raw text as the title, backend/helpers/storageFiles.ts takeLeadingH1, so a backslash there would show); the
# Markdown in Git stays as Forgejo and editors read it.
# docs/reference/external/wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it.md has the sources.
# A reference definition, as markdown-it's `reference` block rule accepts one: the label (not blank), a destination
# (on the label's line or the next), and nothing after it on its line but a title, which may start on the next line,
# hold escaped quotes and run over several lines (never a blank one). Matched against the line and those after it.
_DEFINITION_TITLE = r"(?:\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|\((?:[^()\\]|\\.)*\))"
DEFINITION = re.compile(r"\[((?:[^\[\]\\]|\\.)+)\]:[ \t]*\n?[ \t]*(?:<(?:[^<>\n\\]|\\.)*>|[^\s<]\S*)"
                        r"(?:(?:[ \t]+|[ \t]*\n[ \t]*)" + _DEFINITION_TITLE + r")?[ \t]*(?:\n|\Z)")
FOOTNOTE_DEFINITION = re.compile(r"^\[\^[^\]]+\]:")
ABBREVIATION = re.compile(r"^\*\[[^\]]+\]:")
HTML_BLOCK_NAMES = ("address article aside base basefont blockquote body caption center col colgroup dd details dialog dir "
                    "div dl dt fieldset figcaption figure footer form frame frameset h1 h2 h3 h4 h5 h6 head header hr html "
                    "iframe legend li link main menu menuitem nav noframes ol optgroup option p param search section summary "
                    "table tbody td tfoot th thead title tr track ul").split()
HTML_BLOCK = re.compile(r"^ {0,3}</?(" + "|".join(HTML_BLOCK_NAMES) + r")(?:\s|/?>|$)", re.I)  # CommonMark type 6
HTML_TAG_LINE = re.compile(r"^ {0,3}</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>\s*$")                # type 7
HTML_RAW_BLOCK = re.compile(r"^ {0,3}<(pre|script|style|textarea)(?:\s|>|$)", re.I)               # type 1
HTML_OTHER_BLOCKS = ((re.compile(r"^ {0,3}<\?"), "?>"), (re.compile(r"^ {0,3}<![A-Za-z]"), ">"),  # types 3, 4, 5
                     (re.compile(r"^ {0,3}<!\[CDATA\["), "]]>"))
LIST_ITEM = re.compile(r"^([-*+]|\d{1,9}[.)])( +|$)")
TASK_MARKER = re.compile(r"\[[ xX]\] ")
HEADING_MARK = re.compile(r"^ {0,3}#{1,6}(?: +|$)")
LEADING_H1 = re.compile(r"^#[ \t]+")
SETEXT_H1_UNDERLINE = re.compile(r"^=+[ \t]*$")
INLINE_DESTINATION = re.compile(r"\]\((?:<[^<>\n]*>|[^()\s]*(?:\([^()\s]*\)[^()\s]*)*)(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^()]*\)))?\s*\)")
BARE_URL = re.compile(r"(?:https?|ftp)://[^\s<>]*|www\.[^\s<>]*")


def reference_label(label):
    """A reference label as markdown-it compares them (normalizeReference): trimmed, inner whitespace one space, case
    folded."""
    return " ".join(label.split()).casefold()


def table_cells_at(line, start):
    """[(begin, end)] of the cells of a table row (positions in line): split at each `|` neither escaped nor in a code
    span, the outer pipes dropped."""
    cells, at, ticks = [], line.index("|", start) + 1, 0
    begin = at
    while at < len(line):
        char = line[at]
        if char == "\\":
            at += 2
            continue
        if char == "`":
            run = len(line[at:]) - len(line[at:].lstrip("`"))
            ticks = 0 if ticks == run else ticks or run
            at += run
            continue
        if char == "|" and not ticks:
            cells.append((begin, at))
            begin = at + 1
        at += 1
    if line[begin:].strip():
        cells.append((begin, len(line)))
    return cells


def inline_texts(text):
    """The page's inline texts as the renderer splits them, for the bracket rule: (the reference labels defined on the
    page, [[(line index, begin, end)]]). A paragraph or list item runs over its lines, a heading is one line, each table
    cell is its own. Not inline text: front matter, the leading heading (the page's title), fenced and indented code,
    HTML blocks and comments, reference and abbreviation definitions (a footnote's definition is: its text is). A
    definition is one only where markdown-it reads one: not inside an open paragraph, and with nothing after its
    destination but a title; under a list item it may be indented to the item's text, or be the item's first content."""
    lines = text.split("\n")
    first = 0
    if lines and lines[0] == "---":
        first = next((i + 1 for i in range(1, len(lines)) if lines[i] == "---"), 0)
    while first < len(lines) and not lines[first].strip():
        first += 1
    # the title (storageFiles.ts takeLeadingH1 takes its text as written, from the trimmed body): an ATX H1, else a
    # setext one, its text over a line of `=`
    if first < len(lines) and LEADING_H1.match(lines[first].strip()):
        first += 1
    elif first + 1 < len(lines) and lines[first].strip() and SETEXT_H1_UNDERLINE.match(lines[first + 1]):
        first += 2
    labels, blocks, block = set(), [], []
    fence, comment, html, code, depth_before, blank_before, item_indent = None, None, None, False, 0, True, None
    skip = 0

    def close():
        if block:
            blocks.append(list(block))
            block.clear()

    def definition_at(rest, number):
        """The label when rest (the line from where a block may start) is a reference definition, else None."""
        nonlocal skip
        if block or not rest.startswith("["):  # a definition cannot interrupt a paragraph
            return None
        following = [rest]
        for later in lines[number + 1:number + 12]:  # what a title may run over: up to a blank line
            later = quoted(later)[1]
            if not later.strip():
                break
            following.append(later)
        found = DEFINITION.match("\n".join(following))
        if not found or not found.group(1).strip() or found.group(1).startswith("^"):
            return None
        skip = found.group(0).rstrip("\n").count("\n")  # the lines after this one that the definition takes
        return found.group(1)

    for number in range(first, len(lines)):
        raw = lines[number]
        if skip:
            skip -= 1
            continue
        depth, line = quoted(raw)
        start = len(raw) - len(line)
        if fence and depth < fence[1]:
            fence = None
        if fence:
            opening = fence_opening(quoted(raw, fence[1])[1])
            if opening and opening.group(1)[0] == fence[0][0] and len(opening.group(1)) >= len(fence[0]) and not opening.group(2).strip():
                fence = None
            continue
        indent = len(line) - len(line.lstrip(" "))
        if comment:
            if depth < comment[0] or (line.strip() and indent < comment[1]):
                comment = None
            else:
                comment = None if "-->" in line else comment
                continue
        if html:  # an HTML block: raw text to its end (a blank line, or its end marker)
            if html == "blank" and not line.strip():
                html = None
            else:
                if html != "blank" and html in line.lower():
                    html = None
                continue
        blank = not line.strip()
        floor = 0 if item_indent is None else item_indent
        if code and (blank or indent >= floor + 4):
            continue
        code = False
        # indented code: four spaces past the container where no paragraph is open (after a blank line, or directly
        # after a heading, a table, a fence, a definition or an HTML block, none of which a line can continue)
        if not blank and (blank_before or not block) and indent >= floor + 4 and "\t" not in line[:indent + 1]:
            close()
            code = True
            continue
        if blank:
            close()
            blank_before = True
            continue
        if item_indent is not None and blank_before and indent < item_indent and not (indent < floor + 4 and LIST_ITEM.match(line[indent:])):
            item_indent = None  # a block less indented than the item's text after a blank line ends the list
            floor = 0
        if indent >= floor + 4:  # not a block start: a paragraph's continuation
            block.append((number, start + indent, len(raw)))
            continue
        rest = line[indent:]
        if depth > depth_before:  # a blockquote's start interrupts the paragraph, before any other block test; a line
            close()               # after a blockquote without its marker continues the quote's paragraph (lazy)
        if HTML_COMMENT_BLOCK.match(rest):
            close()
            if "-->" not in rest[4:]:
                comment = (depth, indent)
            blank_before = False
            continue
        opening = fence_opening(rest)
        if opening:
            close()
            fence = (opening.group(1), depth)
            continue
        raw_block = HTML_RAW_BLOCK.match(rest)
        other = next((end for pattern, end in HTML_OTHER_BLOCKS if pattern.match(rest)), None)
        if raw_block or other or HTML_BLOCK.match(rest) or (HTML_TAG_LINE.match(rest) and not block):
            close()
            end = f"</{raw_block.group(1).lower()}" if raw_block else other
            if end is None:
                html = "blank"
            elif end not in rest.lower()[2:]:
                html = end
            blank_before = False
            continue
        label = definition_at(rest, number)
        if label is not None or ABBREVIATION.match(rest):
            close()
            if label is not None:
                labels.add(reference_label(label))
            blank_before = False
            continue
        if depth != depth_before:
            close()
        depth_before, blank_before = depth, False
        item, heading = LIST_ITEM.match(rest), HEADING_MARK.match(rest)
        if TABLE_ROW.match(line):
            close()
            blocks.extend([[(number, start + begin, start + end)] for begin, end in table_cells_at(line, 0)])
            continue
        if heading:
            close()
            blocks.append([(number, start + indent + heading.end(), len(raw))])
            continue
        ordered = item and item.group(1)[:-1].isdigit()
        if item and block and item_indent is None and ((ordered and int(item.group(1)[:-1]) != 1) or not item.group(2)):
            item = None  # an ordered list not starting at 1, or an empty item, cannot interrupt a paragraph
        if item:
            close()
            content = indent + item.end() if item.group(2) else indent + len(item.group(1)) + 1
            item_indent = content
            label = definition_at(line[content:], number)
            if label is not None:  # a definition as the item's first content
                labels.add(reference_label(label))
                continue
            block.append((number, start + indent + item.end(), len(raw)))
            continue
        footnote = FOOTNOTE_DEFINITION.match(rest)
        if footnote:  # a footnote's definition: its text is inline text
            close()
            block.append((number, start + indent + footnote.end(), len(raw)))
            continue
        block.append((number, start + indent, len(raw)))
    close()
    return labels, blocks


def bracket_pairs(s, labels):
    """[(open, close or None)] for the brackets of one inline text s that the span rule takes (see above); None: no
    `]` matches, and the span runs to the end of the text. One pass: a chain of references with undefined labels,
    `[a][b]…[z]`, is followed to its end, whose fate decides the whole chain's."""
    masked = BARE_URL.sub(lambda m: " " * len(m.group(0)),
                          HTML_TAG.sub(lambda m: " " * len(m.group(0)), inline_code_and_comments(s)))

    def match(start):  # MDC's own scan: depth counted, a backslash skips the next character
        at, depth = start + 1, 0
        while at < len(s):
            if s[at] == "\\":
                at += 2
                continue
            if s[at] == "[":
                depth += 1
            elif s[at] == "]":
                if depth == 0:
                    return at
                depth -= 1
            at += 1
        return None

    def opener(at):
        """Whether the `[` at `at` is one the span rule (or a link) is offered: unescaped, outside code, HTML and bare
        URLs, not a footnote (`[^`, `^[`), not a task marker."""
        if at >= len(s) or s[at] != "[" or masked[at] != "[":
            return False
        escaped = len(s[:at]) - len(s[:at].rstrip("\\"))
        if escaped % 2 or s.startswith("[^", at) or (at and s[at - 1] == "^"):
            return False
        # (the inline text is trimmed, as markdown-it trims it: `[x]` alone in a cell is no task marker)
        return not (not s[:at].strip() and TASK_MARKER.match(s.strip()))

    def fate(at):
        """What the renderer makes of the `[` at `at`: ("link", end) a link (inline, or a defined reference) and where
        scanning goes on, ("text", None) plain text, ("bare", close) a span (close None: unclosed). A pair followed by
        another `[` whose reference is undefined is plain text while that `[` stays one; the export escapes the next
        pair when it is bare, so a chain `[a][b]…[z]` takes its fate from its end, followed here to it in one pass."""
        first, chained = at, False
        while True:
            close = match(at)
            if close is None:
                kind, where = "bare", None
                break
            label, after = s[at + 1:close], s[close + 1:close + 2]
            if after == "(":
                destination = INLINE_DESTINATION.match(s, close)
                kind, where = "link", destination.end() if destination else close + 1
                break
            if after == "[":
                second = match(close + 1)
                if second is not None and reference_label(s[close + 2:second] or label) in labels:
                    kind, where = "link", second + 1
                    break
                if not opener(close + 1):  # what follows stays a `[`: this one is plain text
                    kind, where = "text", None
                    break
                chained, at = True, close + 1
                continue
            kind, where = ("link", close + 1) if label.strip() and reference_label(label) in labels else ("bare", close)
            break
        if not chained:
            return kind, where
        return ("bare", match(first)) if kind == "bare" else ("text", None)

    pairs = []

    def scan(at, end):
        while at < end:
            if s[at] == "\\":
                at += 2
                continue
            if not opener(at):
                at += 1
                continue
            kind, where = fate(at)
            close = match(at)
            if kind == "link":
                scan(at + 1, close)
                at = where
            elif kind == "text":
                at += 1
            elif where is None:  # unclosed: the span runs to the end, only this bracket is lost
                pairs.append((at, None))
                at += 1
            else:
                pairs.append((at, close))
                scan(at + 1, close)
                at = close + 1

    scan(0, len(s))
    return sorted(pairs), masked


def _bracket_blocks(text):
    """(lines, [(inline text, [(offset in it, line index, begin)], pairs, masked)]) for the page's inline texts with
    pairs."""
    lines = text.split("\n")
    labels, blocks = inline_texts(text)
    out = []
    for block in blocks:
        s, starts = "", []
        for number, begin, end in block:
            starts.append((len(s), number, begin))
            s += lines[number][begin:end] + "\n"
        pairs, masked = bracket_pairs(s, labels)
        if pairs:
            out.append((s, starts, pairs, masked))
    return lines, out


def bare_brackets(text):
    """[(line number, the pair as written)] for every bracket pair of this page that the span rule takes (see above):
    the export escapes them, wiki-admin.py verify looks for each in the stored render."""
    found = []
    for s, starts, pairs, _ in _bracket_blocks(text)[1]:
        for opening, closing in pairs:
            number = max(n for offset, n, _ in starts if offset <= opening)
            end = closing + 1 if closing is not None else s.index("\n", opening)
            found.append((number + 1, s[opening:end]))
    return found


def escaped_brackets(text):
    """[(line number, the pair as the render should show it)] for every escaped pair `\\[…\\]` in this page's inline
    texts (what escape_brackets writes): wiki-admin.py verify checks that the render shows each with its brackets."""
    lines = text.split("\n")
    found = []
    for block in inline_texts(text)[1]:
        s, starts = "", []
        for number, begin, end in block:
            starts.append((len(s), number, begin))
            s += lines[number][begin:end] + "\n"
        masked = inline_code_and_comments(s)
        opened = []
        at = 0
        while at < len(s):
            if s[at] == "\\" and at + 1 < len(s) and masked[at] == "\\":
                if s[at + 1] == "[":
                    opened.append(at)
                elif s[at + 1] == "]" and opened:
                    begin = opened.pop()
                    number = max(n for offset, n, _ in starts if offset <= begin)
                    shown = re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", s[begin:at + 2])
                    found.append((number + 1, shown))
                at += 2
                continue
            at += 1
    return sorted(found)


def escape_brackets(text):
    """text with a backslash before each bracket the span rule would take (see above), in one pass; nothing else
    changed, and never a backslash inside code (a `]` inside a code span leaves the pair's `[` escaped alone)."""
    lines, blocks = _bracket_blocks(text)
    for s, starts, pairs, masked in reversed(blocks):  # right to left: an insertion never moves a later one
        marks = sorted({at for pair in pairs for at in pair if at is not None and masked[at] == s[at]}, reverse=True)
        for at in marks:
            offset, number, begin = max(entry for entry in starts if entry[0] <= at)
            column = begin + at - offset
            lines[number] = lines[number][:column] + "\\" + lines[number][column:]
    return "\n".join(lines)


def check_sensitive(name, text):
    for what, pattern in SENSITIVE:
        if pattern.search(text):
            raise ValueError(f"{name}: looks like it holds {what}; nothing exported (fix the source document)")


def home_repository(root=ROOT):
    return Repository(REPOSITORY, root, "branch/main", "", sources(root))


def sdk_repository(name, root, tag):
    return Repository(name, root, f"tag/{tag}", f"repositories/{name.rsplit('/', 1)[-1]}/", sdk_sources(root))


def read_registry(root=ROOT):
    """The SDK repositories of the registry: ([(repository, tag, pinned commit)], [(repository, why it is skipped)]).

    A row is published when its status column has the word `public` as one of its comma-separated parts and its
    version column names a release tag `vX.Y.Z` with `commit <hex>`; a row that is not public or names no tag is
    skipped (and named). A public row with a tag but no commit is an error: a tag alone can move."""
    section = (Path(root) / REGISTRY).read_text().split("\n## Registry", 1)[1].split("\n## ", 1)[0]
    entries, skipped_rows = [], []
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 7 or not re.fullmatch(r"`[\w.-]+/[\w.-]+`", cells[0]):
            continue
        name, version = cells[0].strip("`"), cells[3]
        if name == REPOSITORY:
            continue
        public = "public" in [part.strip().lower() for part in cells[5].split(",")]
        tag = TAG.search(version)
        # Only the text up to the next tag: an older release's commit further on in the cell is not this tag's.
        pinned = PINNED.search(TAG.split(version, maxsplit=2)[1]) if tag else None
        if not public:
            skipped_rows.append((name, "not public"))
        elif not tag:
            skipped_rows.append((name, "no release tag"))
        elif not pinned:
            raise ValueError(f"{REGISTRY}: {name} names the tag {tag.group(0)} without `commit <40-character hash>`: pin it")
        else:
            entries.append((name, tag.group(0), pinned.group(1)))
    return entries, skipped_rows


def registry_status(root=ROOT):
    """Repository -> the registry's status cell (`public`, `public, being retired: ...`), as the portal shows it; empty
    when the registry is missing (a fixture)."""
    path = Path(root) / REGISTRY
    text = path.read_text() if path.is_file() else ""
    if "\n## Registry" not in text:
        return {}
    found = {}
    for line in text.split("\n## Registry", 1)[1].split("\n## ", 1)[0].splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 7 and re.fullmatch(r"`[\w.-]+/[\w.-]+`", cells[0]):
            found[cells[0].strip("`")] = one_line(cells[5].replace("**", ""), 120)
    return found


def registry(root=ROOT):
    return read_registry(root)[0]


def bounded(argv, env, timeout=None):
    """Run argv in its own process group; on timeout the whole group is killed (git's helpers included), so nothing
    outlives it in the temporary directory. Returns (exit code, stdout, stderr); raises TimeoutError."""
    process = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        out, err = process.communicate(timeout=timeout or GIT_TIMEOUT)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise TimeoutError(f"{' '.join(argv[:3])} took over {timeout or GIT_TIMEOUT} seconds") from None
    return process.returncode, out, err


def tag_commit(url, tag, env):
    """The commit a tag points at on the remote (peeled for an annotated tag), or None."""
    code, out, err = bounded(["git", "ls-remote", url, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"], env)
    if code != 0:
        raise RuntimeError(err.strip()[-300:])
    out = out.split("\n")
    refs = dict(reversed(line.split("\t")) for line in out if "\t" in line)
    return refs.get(f"refs/tags/{tag}^{{}}") or refs.get(f"refs/tags/{tag}")


def newer_tags(url, tag, env):
    """Release tags vX.Y.Z of the remote newer than tag, highest first: the registry row is behind them. Named in the
    output, never published by themselves: a release reaches the portal through a reviewed change of its row."""
    code, out, err = bounded(["git", "ls-remote", "--tags", "--refs", url, "refs/tags/v*"], env)
    if code != 0:
        raise RuntimeError(err.strip()[-300:])
    version = lambda name: tuple(int(part) for part in name[1:].split("."))  # noqa: E731
    found = {line.rsplit("/", 1)[-1] for line in out.split("\n") if "\trefs/tags/" in line}
    return sorted((t for t in found if re.fullmatch(r"v\d+\.\d+\.\d+", t) and version(t) > version(tag)), key=version, reverse=True)


def size_of(directory):
    return sum(path.lstat().st_size for path in Path(directory).rglob("*"))


def fetch_repositories(work, entries, base=FORGEJO):
    """Each registry entry cloned at its tag, anonymously and read-only, into work, after checking that the tag still
    points at the pinned commit. A failure stops the export, naming the repository: one left out would delete its
    pages from the wiki at the next pull."""
    env = {key: value for key, value in os.environ.items() if key != "WIKI_EXPORT_TOKEN"}
    env["GIT_TERMINAL_PROMPT"] = "0"
    repositories = []
    for name, tag, pinned in entries:
        url, target = f"{base}{name}.git", Path(work) / name.replace("/", "__")
        try:
            commit = tag_commit(url, tag, env)
            if commit != pinned:
                raise RuntimeError(f"the tag points at {commit or 'nothing'}, the registry pins {pinned}")
            try:  # informational: a failing listing never stops the publication
                newer = newer_tags(url, tag, env)
            except (RuntimeError, TimeoutError) as error:
                newer = []
                print(f"wiki-export: warning: {name}: newer release tags not checked ({error})", file=sys.stderr)
            if newer:
                print(f"wiki-export: registry row {name} names {tag}; the repository has the newer release tag(s) "
                      f"{', '.join(newer)}: update the row (docs/architecture/dokulab-program.md, Registry)", file=sys.stderr)
            code, _, err = bounded(["git", "-c", "advice.detachedHead=false", "clone", "--quiet", "--depth", "1", "--branch", tag,
                                    url, str(target)], env)
            if code != 0:
                raise RuntimeError(err.strip()[-300:])
            if git_out(target, "rev-parse", "HEAD") != pinned:
                raise RuntimeError("the clone is not at the pinned commit")
            if size_of(target) > MAX_REPOSITORY:
                raise RuntimeError(f"larger than {MAX_REPOSITORY} bytes")
        except (RuntimeError, TimeoutError, subprocess.SubprocessError) as error:
            raise RuntimeError(f"{name} {tag} could not be read: {error}") from None
        repositories.append(sdk_repository(name, target, tag))
    return repositories


def generated(site, home, indexed, root):
    """The pages the export writes itself: folder indexes, domain pages, the domains index and the portal."""
    written = {f"{folder.lower()}.md": index(folder, site, home, indexed) for folder in indexed}
    members = domain_members(site)
    for slug, items in members.items():
        written[f"domains/{slug}.md"] = domain_page(slug, site, items)
    written["domains.md"] = domains_index(members)
    written["README.md"] = portal(site, home, members, registry_status(root))
    return written


def build(out, repositories=(), root=ROOT, warnings=None):
    """Write the tree into out; repositories are SDK repositories already checked out (sdk_repository). warnings, a list,
    receives one line per text in braces of an SDK repository's page (check_braces), which is published unchanged."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for entry in out.iterdir():
        if entry.name != ".git":
            shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
    home = home_repository(root)
    site = Site([home, *repositories])
    site.on_forgejo = {key: value for key, value in records(root).items() if key not in site.by_id}
    documents = home.documents
    folders = sorted({posixpath.dirname(s) for s in documents if "/" in s}
                     | {posixpath.dirname(posixpath.dirname(s)) for s in documents if s.count("/") > 1})
    folders = [f for f in folders if f]
    # A folder's index lives beside the folder; a document already filed there keeps the path.
    indexed = [f for f in folders if f.lower() not in site.pages.values()]
    written = {}
    for repository, source, _, _ in site.documents:
        written[f"{site.pages[(repository.name, source)]}.md"] = render(site, repository, source, set(indexed) if repository is home else set())
    written.update(generated(site, home, indexed, root))
    written.update(folder_indexes(written))
    written = {name: for_the_wiki(text) for name, text in written.items()}
    for name, text in written.items():
        check_sensitive(name, text)
    origins = {f"{site.pages[(repository.name, source)]}.md": (repository.name, repository.root, source, repository is not home)
               for repository, source, _, _ in site.documents}
    own = None
    if repositories:  # the generated pages as this repository alone writes them: what they hold besides is the SDKs'
        alone = Site([home])
        alone.on_forgejo = {key: value for key, value in records(root).items() if key not in alone.by_id}
        own = {name: for_the_wiki(text) for name, text in generated(alone, home, indexed, root).items()}
    check_braces(written, origins, warnings, own)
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


def exported_commit(tree):
    """The homelab-iac commit an exported tree records, or None (no manifest yet)."""
    manifest = Path(tree) / MANIFEST
    if not manifest.is_file():
        return None
    return next((r["commit"] for r in json.loads(manifest.read_text())["repositories"] if r["repository"] == REPOSITORY), None)


def is_ancestor(root, older, newer):
    """Whether older is in newer's history. A commit this full clone does not know is not (it reached main after this
    checkout: a newer export); in a shallow clone that cannot be told, so it is an error."""
    known = subprocess.run(["git", "-C", str(root), "cat-file", "-e", f"{older}^{{commit}}"], capture_output=True).returncode == 0
    if not known:
        if git_out(root, "rev-parse", "--is-shallow-repository") == "true":
            raise RuntimeError(f"the commit {older[:12]} of the last export is unknown in this shallow clone: publish from a full clone")
        return False
    return subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", older, newer], capture_output=True).returncode == 0


def on_remote_main(root, remote, commit, env):
    """Whether commit is in the history of the remote's main (fetched, without credentials, when this clone does not
    know that commit yet). Returns the remote main's commit, or raises naming both."""
    code, out, err = bounded(["git", "ls-remote", remote, "refs/heads/main"], env)
    main = out.split("\t", 1)[0].strip() if code == 0 else ""
    if not main:
        raise RuntimeError(f"the main branch of {remote} cannot be read: {err.strip()[-200:]}")
    known = subprocess.run(["git", "-C", str(root), "cat-file", "-e", f"{main}^{{commit}}"], capture_output=True).returncode == 0
    if not known:
        code, _, err = bounded(["git", "-C", str(root), "fetch", "--quiet", "--no-tags", remote, "refs/heads/main"], env)
        if code != 0:
            raise RuntimeError(f"the main branch of {remote} cannot be fetched: {err.strip()[-200:]}")
    if subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", commit, main], capture_output=True).returncode != 0:
        raise RuntimeError(f"{commit} is not on main of {remote} (main is {main}): only a commit on main is published, "
                           "or every later export would stop at it")
    return main


def braces(warnings):
    """The summary line's count of the SDK pages' texts in braces (published unchanged, see check_braces)."""
    return f"; {len(warnings)} text(s) in braces in SDK pages, published unchanged (warnings above)" if warnings else ""


def publish(remote, with_repositories=True, root=ROOT):
    """Push the export of HEAD unless the branch already holds the export of a commit HEAD does not contain. Returns
    True when the branch holds this export afterwards (pushed or unchanged), False when a newer one was left alone."""
    token = os.environ.pop("WIKI_EXPORT_TOKEN", None)  # no child but the push ever sees it
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    push_env = dict(env)
    if token:
        header = "Authorization: Basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()
        push_env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.extraheader", GIT_CONFIG_VALUE_0=header)
    commit = git(root, "rev-parse", "HEAD", capture=True).stdout.strip()
    on_remote_main(root, remote, commit, env)
    with tempfile.TemporaryDirectory(prefix="wiki-export-") as directory:
        repositories = fetch_repositories(Path(directory) / "sdk", registry(root)) if with_repositories else []
        # Two attempts: a push refused because another export landed meanwhile is checked again, never forced.
        for attempt in (1, 2):
            work = Path(directory) / f"tree-{attempt}"
            exists = subprocess.run(["git", "ls-remote", "--exit-code", "--heads", remote, BRANCH], env=env, capture_output=True).returncode == 0
            if exists:
                subprocess.run(["git", "clone", "--quiet", "--depth", "1", "--branch", BRANCH, remote, str(work)], check=True, env=env)
            else:
                work.mkdir()
                git(work, "init", "--quiet", "--initial-branch", BRANCH)
            previous = exported_commit(work)
            if previous and previous != commit and not is_ancestor(root, previous, commit):
                print(f"wiki-export: the branch {BRANCH} holds the export of {previous}, which {commit} does not "
                      "contain (a newer main or an old job run again): nothing pushed")
                return False
            warnings = []
            files = build(work, repositories, root, warnings)
            git(work, "add", "--all")
            if not git(work, "status", "--porcelain", capture=True).stdout.strip():
                print(f"wiki-export: {len(files)} files, nothing changed since the last export{braces(warnings)}")
                return True
            identity = ["-c", "user.name=homelab-iac wiki export", "-c", "user.email=wiki-export@doku-lab.net"]
            git(work, *identity, "commit", "--quiet", "-m", f"docs: export of {commit}")
            pushed = subprocess.run(["git", "-C", str(work), "push", "--quiet", remote, f"HEAD:refs/heads/{BRANCH}"],
                                    env=push_env, capture_output=True, text=True)
            if pushed.returncode == 0:
                print(f"wiki-export: {len(files)} files pushed to the branch {BRANCH} (export of {commit[:12]}){braces(warnings)}")
                return True
            if attempt == 2:
                raise RuntimeError(f"the push to {BRANCH} was refused twice: {pushed.stderr.strip()[-300:]}")
            print(f"wiki-export: the push was refused (the branch {BRANCH} moved meanwhile); checking again")
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--out")
    group.add_argument("--publish")
    parser.add_argument("--no-repositories", action="store_true", help="leave the SDK repositories out (offline)")
    args = parser.parse_args()
    if args.publish:
        publish(args.publish, not args.no_repositories)
        for name, reason in read_registry()[1]:
            print(f"wiki-export: registry row {name} not published: {reason}")
    else:
        with tempfile.TemporaryDirectory(prefix="wiki-export-") as directory:
            repositories = [] if args.no_repositories else fetch_repositories(directory, registry())
            warnings = []
            files = build(args.out, repositories, warnings=warnings)
        for name, reason in ([] if args.no_repositories else read_registry()[1]):
            print(f"wiki-export: registry row {name} not published: {reason}")
        print(f"wiki-export: {len(files)} files written to {args.out}{braces(warnings)}")


if __name__ == "__main__":
    sys.exit(main())
