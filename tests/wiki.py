#!/usr/bin/env python3
"""Wiki.js (TASK-029, TASK-088, TASK-111): render the pinned official chart with our values, check the route and the
wiring, run the documentation export on this repository (portal by audience, domains, provenance, links, what is not
published) and on small repositories made here (privacy, removal and rename, freshness, SDK repositories), the
configuration tool and its read-only comparison of the wiki's pages with the export against an in-memory wiki, and that
no workflow publishes the Forgejo built-in wiki again.

Needs `helm` and the chart download; no cluster, wiki or Forgejo access.
"""
import contextlib
import copy
import importlib.util
import io
import json
import os
import shutil
import posixpath
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "services/wiki"
HOST = "wiki.doku-lab.net"
sys.dont_write_bytecode = True


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The retired Forgejo-wiki publication is checked against the vendored harness's own code. The documentation workflow
# installs that copy; Validate's environment (CI and the merge gate) does not, so the test reads it from the repository.
try:
    import harness  # noqa: F401
except ImportError:
    sys.path.insert(0, str(ROOT / "tools/agent-harness"))

export = load("wiki_export", "scripts/wiki-export.py")
maps = load("docs_maps", "scripts/docs-maps.py")
admin = load("wiki_admin", "scripts/wiki-admin.py")
sys.modules.setdefault("wmill", type(sys)("wmill"))  # Windmill's client: the scheduled check's state and nothing else
fresh = load("wiki_freshness", "windmill/f/wiki/freshness.py")


def recipe(target):
    match = re.search(rf"^{target}:.*\n((?:\t.*\n)+)", (ROOT / "Makefile").read_text(), re.M)
    assert match, target
    return match.group(1)


# Download failures only (the network, or the registry refusing an anonymous pull); any other helm error fails the test.
UNREACHABLE = re.compile(r"no such host|dial tcp|connection refused|i/o timeout|network is unreachable|failed to do request|"
                         r"toomanyrequests|failed to fetch anonymous token|"
                         r"temporary failure in name resolution|TLS handshake timeout", re.I)


def chart():
    """The rendered chart; None (with a printed SKIPPED line) where helm or the chart download is unavailable."""
    application = yaml.safe_load((ROOT / "services/argocd/apps/wiki.yaml").read_text())
    source = application["spec"]["sources"][0]
    assert re.fullmatch(r"\d+\.\d+\.\d+", source["targetRevision"]) and source["helm"]["releaseName"] == "wiki"
    assert application["spec"]["syncPolicy"]["automated"] == {"prune": False, "selfHeal": True}
    if not shutil.which("helm"):
        assert os.environ.get("CHART_RENDER_REQUIRED") != "1", "helm is not installed, and CHART_RENDER_REQUIRED=1 requires it"  # tests/chart_render.py
        print("SKIPPED: the chart rendering (helm is not installed); run tests/wiki.py where helm is")
        return None
    result = subprocess.run(["helm", "template", "wiki", f"oci://{source['repoURL']}/{source['chart']}", "--version", source["targetRevision"],
                             "--namespace", "wiki", "-f", str(DIR / "values.yaml")], capture_output=True, text=True)
    if result.returncode != 0 and UNREACHABLE.search(result.stderr):
        assert os.environ.get("CHART_RENDER_REQUIRED") != "1", "the chart could not be downloaded, and CHART_RENDER_REQUIRED=1 requires the rendering (the runner needs egress to the chart repository): " + result.stderr.strip()[-300:]  # tests/chart_render.py
        print(f"SKIPPED: the chart rendering (the chart could not be downloaded: {result.stderr.strip()[-160:]})")
        return None
    if result.returncode != 0:
        print(f"FAILED: helm template: {result.stderr.strip()[-500:]}")
    assert result.returncode == 0, result.stderr
    docs = [d for d in yaml.safe_load_all(result.stdout) if d]
    kinds = [d["kind"] for d in docs]
    assert "Secret" not in kinds, "every credential comes from the Secret made by `make wiki-deploy`"
    assert "StatefulSet" not in kinds and "PersistentVolumeClaim" not in kinds, "no bundled PostgreSQL, no volume: the pages come from Git"
    assert "Ingress" not in kinds and "HTTPRoute" not in kinds, "the route is in access.yaml"
    (deployment,) = [d for d in docs if d["kind"] == "Deployment"]
    assert deployment["spec"]["replicas"] == 1, "one replica per service for now"
    pod = deployment["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False, "the wiki needs no Kubernetes credentials"
    (main,) = pod["containers"]
    # Pinned by digest, the tag the same version as the chart (TASK-128; tests/renovate.py checks Renovate reads both).
    image = yaml.safe_load((DIR / "values.yaml").read_text())["image"]
    assert image["tag"] == source["targetRevision"], "image and chart are pinned together"
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", image["digest"]) and main["image"] == f"ghcr.io/requarks/wiki@{image['digest']}", \
        "the chart runs the image by its digest"
    assert deployment["metadata"]["labels"]["app.kubernetes.io/version"] == image["tag"], "the label holds the tag, never the digest"
    assert main["securityContext"]["readOnlyRootFilesystem"] and main["securityContext"]["runAsNonRoot"]
    assert main["resources"]["requests"]["memory"] and main["resources"]["limits"]["memory"]
    assert main["readinessProbe"]["httpGet"]["path"] == "/_ready" and main["livenessProbe"]["httpGet"]["path"] == "/_live"
    references = {(e["valueFrom"]["secretKeyRef"]["name"], e["valueFrom"]["secretKeyRef"]["key"]) for e in main["env"] if "valueFrom" in e}
    assert references == {("wiki-secrets", "db-password"), ("wiki-secrets", "admin-password")}
    written = recipe("wiki-deploy")
    assert "admin-password=%s" in written and "db-password=%s" in written and 'test "$(WIKI_DEPLOY_APPROVED)" = yes' in written
    (config,) = [d for d in docs if d["kind"] == "ConfigMap"]
    settings = yaml.safe_load(config["data"]["config.yml"])
    assert settings["db"]["host"] == "192.168.0.60" and settings["db"]["db"] == "wiki" and settings["db"]["user"] == "wiki"
    assert settings["db"]["ssl"] is True, "the connection to the shared PostgreSQL is encrypted"
    assert settings["offline"] is True, "no update check and no downloads from the internet"
    assert settings["db"]["pass"] == "$(DB_PASS)", "the password is substituted from the Secret when the file is read"
    (service,) = [d for d in docs if d["kind"] == "Service"]
    return service["metadata"]["name"], service["spec"]["ports"][0]["port"]


def access_and_database(rendered):
    docs = {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all((DIR / "access.yaml").read_text()) if d}
    assert ("Namespace", "wiki") in docs
    assert docs[("Middleware", "admin-lan")]["spec"]["ipAllowList"]["sourceRange"] == ["192.168.0.0/24", "10.42.0.0/16"]
    route = docs[("IngressRoute", "wiki")]["spec"]
    (rule,) = route["routes"]
    assert route["entryPoints"] == ["websecure"] and rule["match"] == f"Host(`{HOST}`) && !PathRegexp(`(?i)^/+metrics/?$`)" and route["tls"] == {}, \
        "the metrics endpoint is scraped from the Service, never served through the route"
    assert rule["middlewares"] == [{"name": "admin-lan"}], "LAN only"
    # The pattern as Go's regexp (Traefik v3) reads it; Python's re agrees for this one.
    excluded = re.compile(re.search(r"PathRegexp\(`([^`]+)`\)", rule["match"]).group(1))
    assert all(excluded.search(p) for p in ("/metrics", "/metrics/", "//metrics", "/Metrics", "///METRICS/"))
    assert not any(excluded.search(p) for p in ("/metrics-overview", "/metricsx", "/docs/metrics", "/metrics/x", "/")), "only the endpoint"
    if rendered:
        service, port = rendered
        assert rule["services"] == [{"name": service, "port": port}], "the route points at the chart's Service"
    apps = yaml.safe_load((ROOT / "ansible/vars/postgresql-apps.yml").read_text())["postgresql_apps"]
    assert "wiki" in [a["name"] for a in apps]
    assert not (ROOT / "services/ingress/legacy-routes.yaml").exists(), "the route to the old container is gone"
    project = (ROOT / "services/argocd/access.yaml").read_text()
    assert "namespace: wiki}" in project and "ghcr.io/requarks/charts" in project
    assert "wiki-chart" in (ROOT / "services/argocd/values.yaml").read_text()


def exported_tree():
    with tempfile.TemporaryDirectory(prefix="wiki-export-test-") as first, tempfile.TemporaryDirectory(prefix="wiki-export-test-") as second:
        files = export.build(first)
        assert files == export.build(second), "same commit, same tree"
        for name in files:
            assert (Path(first) / name).read_bytes() == (Path(second) / name).read_bytes(), f"{name}: not reproducible"
        assert {"README.md", "repositories/homelab-iac.md", "docs/handoff.md", "docs/decisions.md", "domains.md", export.MANIFEST} <= set(files)
        assert not [f for f in files if f.startswith("docs/archive")], "the archive is not published"
        # Records and generated bulk stay in Git (audit A3-06, ADR-029): linked on Forgejo, never pages.
        assert not [f for f in files if f.split("/")[0] in ("tasks", "tasks.md", "milestones", "milestones.md", "history", "history.md", "agents.md")], "records stay on Forgejo"
        assert not {"docs/knowledge-map.md", "docs/dashboard.md"} & set(files), "generated bulk stays on Forgejo"
        assert (ROOT / "docs/knowledge-map.md").is_file() and (ROOT / "docs/dashboard.md").is_file(), "the exclusion names files that exist"
        assert all(f in ("README.md", export.MANIFEST) or (f == f.lower() and "_" not in f) for f in files), "paths as the wiki files them"
        pages = {f[:-3] for f in files if f.endswith(".md")}
        manifest = json.loads((Path(first) / export.MANIFEST).read_text())
        assert manifest["pages"] == len(pages) and manifest["repositories"][0]["repository"] == export.REPOSITORY
        assert manifest["repositories"][0]["commit"] == export.git_out(ROOT, "rev-parse", "HEAD")
        export_as_verify_reads(first, files)
        folders_have_pages(first, files)
        assert export.MANIFEST.startswith("."), "a file whose name starts with a dot is never read by the wiki (storageFiles.isIgnoredPath)"
        generated = {"README", "domains"} | {p for p in pages if p.startswith("domains/")} | {f.lower() for f in index_pages(first)}
        generated |= {p for p in pages if "index of /" in (Path(first) / f"{p}.md").read_text().split("---", 2)[1]}  # folder_indexes
        for name in [f for f in files if f.endswith(".md")]:
            text = (Path(first) / name).read_text()
            match = export.FRONT_MATTER.match(text)
            assert match, name
            meta = yaml.safe_load(match.group(1))
            assert meta["editor"] == "markdown", f"{name}: without an editor the wiki keeps the front matter in the body"
            assert meta["title"] and meta["published"] is True and isinstance(meta["tags"], list) and len(meta["description"]) <= 250, name
            body = text[match.end():].lstrip("\n")
            assert body.startswith(f"# {meta['title']}\n"), f"{name}: the first heading is the page title"
            if name[:-3] not in generated:
                # Provenance: repository, the commit that last changed the file (immutable link), its path, the branch.
                source = re.search(r"\*\*Source:\*\* (\S+) · commit \[([0-9a-f]{12})\]\(([^)]+)\) · `([^`]+)` · \[on main\]\(([^)]+)\)", body)
                assert source, f"{name}: no provenance line"
                repository, short, immutable, path, branch = source.groups()
                assert repository == export.REPOSITORY and (ROOT / path).is_file(), name
                commit = export.git_out(ROOT, "log", "-1", "--format=%H", "--", path)
                assert commit.startswith(short) and immutable == f"{export.FORGEJO}{export.REPOSITORY}/src/commit/{commit}/{path}", name
                assert branch == f"{export.SOURCE_URL}{path}", name
            fenced = False
            for line in body.split("\n"):
                if line.lstrip().startswith(("```", "~~~")):
                    fenced = not fenced
                    continue
                if fenced:
                    continue
                for _, link, _ in export.LINK.findall(line):
                    if link.startswith("/"):
                        assert link.split("#")[0].lstrip("/") in pages, f"{name}: {link} leads to no page"
                    else:
                        relative = not re.match(r"[a-z][a-z0-9+.-]*:|#", link, re.I)
                        assert not (relative and link.split("#")[0].endswith(".md")
                                    and (ROOT / Path(name).parent / link.split("#")[0]).exists()), f"{name}: {link} was not rewritten"
        portal_and_domains(Path(first), pages)
    # Link rules on a made-up document.
    pages = {"docs/a.md": "docs/a", "tasks/TASK-001-x.md": "tasks/task-001-x", "docs/m/README.md": "docs/m"}
    body = ("[t](../tasks/TASK-001-x.md#goal) [d](../tasks/) [s](../Makefile) [e](https://example.org/x.md) [h](#here) [m](m/)\n"
            "```\n[c](../tasks/TASK-001-x.md)\n```")
    out = export.rewrite_links(body, "docs/a.md", pages, {"tasks"})
    assert "[t](/tasks/task-001-x#goal)" in out and "[d](/tasks)" in out and f"[s]({export.SOURCE_URL}Makefile)" in out and "[m](/docs/m)" in out
    assert "[e](https://example.org/x.md)" in out and "[h](#here)" in out and "[c](../tasks/TASK-001-x.md)" in out, "code blocks are left alone"
    assert export.page_path("docs/Some_File.md") == "docs/some-file" and export.page_path("README.md") == "README"
    assert export.page_path("modules/vm/README.md") == "modules/vm", "a README below the root is its folder's page"
    workflow = (ROOT / ".forgejo/workflows/harness-wiki-publish.yml").read_text()
    assert 'scripts/wiki-export.py --publish "$WIKI_EXPORT_REMOTE"' in workflow and "WIKI_EXPORT_TOKEN: ${{ forgejo.token }}" in workflow
    assert yaml.safe_load(workflow)[True]["push"]["paths"] == export.TRIGGERS, "the export runs when what it reads changes"
    assert fresh.TRIGGERS == export.TRIGGERS, "the freshness check looks at what starts the export"
    read = {f"{path}/**" if path in ("tasks", "milestones", "history") else path for path, _ in export.RECORDS_ON_FORGEJO}
    # Only the records kept on Forgejo are checked here. Not covered: any other repository file a document links to
    # (rewrite_links checks it exists), so a linked file added or removed later shows until the next export.
    assert read <= set(export.TRIGGERS), "the records kept on Forgejo (titles in Related lines, link targets) start the export"
    # The Wiki.js links that Plane and OpenProject descriptions carry lead to pages the export writes.
    content = load("plane_content", "scripts/plane_content.py")
    assert content.WIKI_TREES == tuple(f"{t}/" for t in export.TREES) and content.WIKI_EXCLUDED == export.EXCLUDED_FILES
    assert content.wiki_url("https://w", "docs/guides/wiki.md") == "https://w/docs/guides/wiki"
    assert not [p for p in ("tasks/TASK-001-x.md", "milestones/M001-x.md", "docs/dashboard.md", "docs/archive/x.md") if content.wiki_url("https://w", p)]
    assert all(t.endswith("/**") or (ROOT / t).is_file() for t in export.TRIGGERS), "every trigger names a file that exists"
    source = (ROOT / "scripts/wiki-export.py").read_text()
    assert "GIT_CONFIG_VALUE_0" in source and "--force" not in source, "the token travels in the environment; history is kept"
    pushes = [line for line in source.split("\n") if '"push"' in line]
    assert pushes and not [line for line in pushes if re.search(r'"-f"|"--force|"\+|f"\+|\+refs', line)], "never a forced push"


def folders_have_pages(out, files):
    """Every folder of the export (top-level and second-level ones above all: the menu shows them) has a page at its own
    path, which the wiki's menu links the folder to; a generated one lists each page and sub-folder it holds, and none
    offers to create anything."""
    pages = {f[:-3] for f in files if f.endswith(".md")}
    folders = {"/".join(p.split("/")[:depth]) for p in pages for depth in range(1, p.count("/") + 1)}
    assert {f for f in folders if f.count("/") <= 1} <= pages, sorted({f for f in folders if f.count("/") <= 1} - pages)
    assert folders <= pages, sorted(folders - pages)
    for folder in folders:
        text = (Path(out) / f"{folder}.md").read_text()
        assert "create" not in text.lower().split("---\n", 2)[-1].replace("created", ""), f"{folder}: an index never offers to create"
        if "index of /" in text:  # written by folder_indexes: one line per page and sub-folder it holds
            held = {p for p in pages if posixpath.dirname(p) == folder}
            assert all(f"](/{p})" in text for p in held), f"{folder}: {sorted(p for p in held if f'](/{p})' not in text)}"


def index_pages(out):
    """The folder index pages of an export (generated, so without provenance)."""
    folders = {posixpath.dirname(s) for s in export.sources() if "/" in s}
    folders |= {posixpath.dirname(f) for f in folders if "/" in f}
    return [f for f in folders if f and (Path(out) / f"{f.lower()}.md").exists()]


def portal_and_domains(out, pages):
    """The portal home, the domain overview and the domain pages: every entry leads to a page, none is empty, a domain
    exists exactly when a document's front matter names it, and every document of docs/ is reachable from one."""
    home = (out / "README.md").read_text()
    overview = (out / "domains.md").read_text()
    members = {}
    for source in export.sources():
        meta, _, _ = export.read(ROOT, source)
        if source.startswith("docs/"):
            for slug in export.domains_of(meta):
                members.setdefault(slug, set()).add(export.page_path(source))
            if not export.domains_of(meta):
                assert meta.get("type") in (None, "index") or "home" in export.terms_of(meta), f"{source}: in no domain"
    written = {p.split("/", 1)[1] for p in pages if p.startswith("domains/")}
    assert written == set(members), "a domain page for each domain with documents, and only those"
    assert [s for s, *_ in export.DOMAINS if s in members] == re.findall(r"\]\(/domains/([a-z-]+)\)", overview)
    # The home page by audience: each domain under exactly one audience, every entry a published document.
    owners = [d for _, _, _, _, domains in export.AUDIENCES for d in domains]
    assert sorted(owners) == sorted(s for s, *_ in export.DOMAINS), "every domain belongs to exactly one audience"
    assert [a[0] for a in export.AUDIENCES] == ["using", "operating", "developing", "decisions", "reference"]
    published = set(export.sources())
    for _, title, _, entries, _ in export.AUDIENCES:
        assert f"\n## {title}\n" in home, title
        for source in entries:
            assert source in published and f"](/{export.page_path(source)})" in home, f"{title}: {source}"
    expected = [d for _, _, _, _, domains in export.AUDIENCES for d, *_ in export.DOMAINS if d in domains and d in members]
    assert re.findall(r"\]\(/domains/([a-z-]+)\)", home) == expected, "the domains, in their audience's order"
    assert home.index("## Developing the SDKs") < home.index("| Repository | Published revision | Status |") < home.index("## Decisions")
    assert "| live, public |" in home, "the registry's status of each repository"
    kept = home.split("## Kept in Git, not published here", 1)[1]
    for path, _ in export.RECORDS_ON_FORGEJO + [(f, None) for f in export.EXCLUDED_FILES]:
        assert f"]({export.SOURCE_URL}{path}" in kept, f"{path}: reachable on Forgejo from the home page"
    for slug, expected in members.items():
        page = (out / f"domains/{slug}.md").read_text()
        listed = set(re.findall(r"^\| \[[^\]]+\]\(/([^)]+)\)", page, re.M))
        folder = export.DOMAIN_INDEXES.get(slug)
        if folder:
            inside = {p for p in expected if posixpath.dirname(p) == folder.lower()}
            assert inside and f"](/{folder})" in page and f"The {len(inside)} documents of `{folder}/`" in page, slug
            assert not listed & inside, f"domains/{slug} repeats its index"
            expected = expected - inside
        assert listed == expected, f"domains/{slug}: {sorted(listed ^ expected)}"
    assert export.domains_of({"type": "guide", "tags": ["map", "network"]}) == ["network"], "a map is not a procedure"
    assert export.domains_of({"type": "decision", "topics": ["backup"]}) == ["recovery", "decisions"]
    assert export.domains_of({"type": "nothing-known", "tags": ["unrelated"]}) == []
    assert "](/docs/home)" in home and "](/docs/hubs/infrastructure-map)" in home and "](/repositories/homelab-iac)" in home
    assert export.git_out(ROOT, "rev-parse", "HEAD") in home, "the home page says which commit it shows"
    # The knowledge graph of the front matter is kept as links.
    adr = (out / "docs/decisions" / (export.page_path(next(s for s in export.sources() if "/ADR-017-" in s)).rsplit("/", 1)[1] + ".md")).read_text()
    assert re.search(r"> \*\*Related:\*\* .*\]\(/docs/decisions/adr-004-", adr), "related documents are linked"
    assert "owned by Plane" not in "".join((out / f"{p}.md").read_text() for p in pages), "no stale ownership statement"
    # A related task is linked on Forgejo (records are not pages).
    wiki_guide = (out / "docs/guides/wiki.md").read_text()
    assert re.search(r"> \*\*Related:\*\* .*\[TASK-088 — [^\]]+\]\(" + re.escape(export.SOURCE_URL) + r"tasks/TASK-088-", wiki_guide)


GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}


def commit(root, files, when, message="change"):
    """Write (or, for None, delete) files in the repository at root and commit them at the given time."""
    for name, text in files.items():
        path = Path(root) / name
        if text is None:
            subprocess.run(["git", "-C", str(root), "rm", "-q", name], check=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        subprocess.run(["git", "-C", str(root), "add", "--", name], check=True)
    env = {**os.environ, **GIT_ENV, "GIT_AUTHOR_DATE": f"@{when} +0000", "GIT_COMMITTER_DATE": f"@{when} +0000"}
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", message], check=True, env=env)


def fixture(directory):
    """A small repository shaped like this one: README, docs with links between them, one private, one secret-free."""
    root = Path(directory) / "src"
    subprocess.run(["git", "init", "-q", "--initial-branch", "main", str(root)], check=True)
    doc = "---\nid: {id}\ntitle: {title}\nsummary: s\ntype: guide\nstatus: current\ntags: [{tags}]\nrelated: [{related}]\n---\n\n# {title}\n\n{body}\n"
    commit(root, {
        ".gitignore": ".local/\n",
        "README.md": "# Fixture\n\nSee [a](docs/a.md).\n",
        "docs/a.md": doc.format(id="DOC-a", title="A", tags="network", related="DOC-b, TASK-001, TASK-002", body="To [b](b.md) and [the Makefile](../Makefile), [the task](../tasks/TASK-001-t.md)."),
        "docs/b.md": doc.format(id="DOC-b", title="B", tags="garage", related="", body="Back to [a](a.md)."),
        "docs/private.md": "---\ntitle: P\nvisibility: private\n---\n\n# P\n",
        "docs/knowledge-map.md": "# Knowledge map\n\nGenerated.\n",
        "AGENTS.md": "# Agents\n",
        "tasks/TASK-001-t.md": "---\nid: TASK-001\ntitle: T\ntype: task\nstatus: planned\n---\n\n# T\n",
        "tasks/TASK-002-secret-plan.md": "---\nid: TASK-002\ntitle: Secret plan\ntype: task\nstatus: planned\nvisibility: private\n---\n\n# S\n",
        "milestones/M001-m.md": "---\nid: M001\ntitle: M\ntype: milestone\nstatus: active\n---\n\n# M\n",
        "history/2026/x.md": "# a history record\n",
        "Makefile": "all:\n",
    }, 1_700_000_000)
    (root / ".local").mkdir()
    (root / ".local/notes.md").write_text("# ignored\n")
    (root / "docs/untracked.md").write_text("# not committed\n")
    return root


def sensitive_and_private():
    """Only what Git tracks is published, never .local, an untracked file or a page marked private; a page that
    looks like it holds a credential stops the export."""
    with tempfile.TemporaryDirectory(prefix="wiki-fixture-") as directory:
        root = fixture(directory)
        out = Path(directory) / "out"
        files = export.build(out, root=root)
        assert {"README.md", "repositories/homelab-iac.md", "docs/a.md", "docs/b.md", "docs.md", "domains.md", "domains/network.md", "domains/procedures.md",
                "domains/garage.md", "repositories.md", export.MANIFEST} == set(files), files
        folders_have_pages(out, files)
        assert not any("private" in f or "untracked" in f or "local" in f for f in files)
        a = (out / "docs/a.md").read_text()
        assert "[b](/docs/b)" in a and f"{export.SOURCE_URL}Makefile" in a
        task = f"{export.SOURCE_URL}tasks/TASK-001-t.md"
        assert f"> **Related:** [B](/docs/b) · [TASK-001 — T]({task})" in a, "a related record is linked on Forgejo"
        assert "TASK-002" not in a and "Secret plan" not in a, "a private record's id and title are not published"
        assert "TASK-002" not in export.records(root) and "TASK-001" in export.records(root)
        assert f"[the task]({task})" in a, "a link to a record leads to Forgejo"
        # A tracked link (mode 120000) to a file outside, one to a file inside, a dangling one, a link to a folder
        # holding a document, an oversized and a binary document: none is read, none stops the export.
        outside = Path(directory) / "environ"
        outside.write_text("WIKI_EXPORT_TOKEN=" + "0123456789abcdef" * 2 + "01234567\n")
        (root / "docs/notes.md").symlink_to(outside)
        (root / "docs/inside.md").symlink_to("a.md")
        (root / "docs/dangling.md").symlink_to("nothing.md")
        (root / "docs/linked").symlink_to(Path(directory) / "elsewhere", target_is_directory=True)
        (Path(directory) / "elsewhere").mkdir()
        (Path(directory) / "elsewhere/c.md").write_text("# outside the repository\n")
        (root / "docs/big.md").write_text("# Big\n\n" + "x" * export.MAX_DOCUMENT)
        (root / "docs/binary.md").write_bytes(b"# B\n\xff\xfe\x00")
        subprocess.run(["git", "-C", str(root), "add", "docs"], check=True)
        commit(root, {}, 1_700_000_050, "links")
        assert export.git_out(root, "ls-files", "-s", "docs/notes.md").startswith("120000"), "the link is tracked as a link"
        # Each layer on its own: the index (mode, link, outside the root) and the read (no link followed, size, UTF-8).
        # Tracked as a regular file but a link on disk; tracked as a link but a plain file on disk (core.symlinks=false).
        commit(root, {"docs/swapped.md": "# Swapped\n"}, 1_700_000_055)
        (root / "docs/swapped.md").unlink()
        (root / "docs/swapped.md").symlink_to(outside)
        blob = subprocess.run(["git", "-C", str(root), "hash-object", "-w", "--stdin"], input=str(outside), text=True,
                              capture_output=True, check=True).stdout.strip()
        subprocess.run(["git", "-C", str(root), "update-index", "--add", "--cacheinfo", f"120000,{blob},docs/plain-link.md"], check=True)
        (root / "docs/plain-link.md").write_text(str(outside))
        with mock.patch("builtins.print"):
            listed = export.tracked(root, ["docs"])
            assert not {"docs/notes.md", "docs/inside.md", "docs/dangling.md", "docs/linked/c.md", "docs/swapped.md", "docs/plain-link.md"} & set(listed), listed
            assert "docs/a.md" in listed and "docs/big.md" in listed, "regular files stay listed; their size is the read's concern"
            for name in ("notes.md", "inside.md", "dangling.md", "big.md", "binary.md"):
                assert export.content(root, f"docs/{name}") is None, name
            assert export.content(root, "docs/a.md").startswith("---\n")
        with mock.patch("builtins.print"):
            files = export.build(Path(directory) / "out-links", root=root)
        assert not [f for f in files if Path(f).stem in ("notes", "inside", "dangling", "big", "binary") or "linked" in f], files
        assert "0123456789abcdef" not in "".join((Path(directory) / "out-links" / f).read_text() for f in files)
        for name in ("notes.md", "inside.md", "dangling.md", "linked", "big.md", "binary.md", "swapped.md", "plain-link.md"):
            subprocess.run(["git", "-C", str(root), "rm", "-q", "-f", "--cached", "-r", f"docs/{name}"], check=True)
            path = root / "docs" / name
            path.unlink()
        commit(root, {}, 1_700_000_060, "no links")
        # The patterns: a second net behind gitleaks. AWS's documented example key is allowed.
        allowed = "AKIA" + "IOSFODNN7" + "EXAMPLE"
        commit(root, {"docs/b.md": f"# B\n\n`{allowed}`, `token: <from Phase>`, commit 0123456789abcdef0123456789abcdef01234567\n"}, 1_700_000_080)
        export.build(out, root=root)
        hexadecimal = "0123456789abcdef" * 2 + "01234567"
        for leak in ("-----BEGIN OPENSSH " + "PRIVATE KEY-----", "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123", "AKIA" + "ABCDEFGHIJKLMNOP",
                     "nbt_" + "AbCdEf123456." + "0123456789abcdefABCDEF", "pss_" + "service:v2:" + "abcdef0123456789abcdef0123",
                     "token: " + hexadecimal, "access_token: " + hexadecimal, "WIKI-API-TOKEN=" + hexadecimal, 'password = "' + hexadecimal + '"'):
            commit(root, {"docs/b.md": f"# B\n\n```\n{leak}\n```\n"}, 1_700_000_100)
            try:
                export.build(out, root=root)
            except ValueError as refused:
                assert "docs/b.md" in str(refused) and leak not in str(refused), "the file is named, the value never"
            else:
                raise AssertionError(f"{leak[:20]}: exported")


def forced(argv):
    """The arguments of a git call that would rewrite a branch: -f, --force*, --mirror or a + refspec."""
    return [a for a in argv if a in ("-f", "--force", "--mirror") or a.startswith(("--force-", "+"))] if "push" in argv else []


def removal_and_rename():
    """The branch is a chain of commits, never forced: Wiki.js 3.5 applies `git diff --name-status -M` between the
    commit it last pulled and the new head (D deletes the page, R moves it; docs/reference/external Wiki.js Git
    storage). A removed or renamed document shows up as exactly that between two exports."""
    with tempfile.TemporaryDirectory(prefix="wiki-fixture-") as directory:
        root = fixture(directory)
        remote = Path(directory) / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        subprocess.run(["git", "-C", str(root), "push", "-q", str(remote), "main"], check=True)
        env = {**os.environ, **GIT_ENV, "WIKI_EXPORT_TOKEN": "synthetic-token-for-the-test"}
        real, calls = subprocess.run, []

        def recording(argv, *args, **kwargs):
            calls.append((list(argv), kwargs.get("env")))
            return real(argv, *args, **kwargs)

        with mock.patch.dict(os.environ, env), mock.patch("builtins.print"), mock.patch("subprocess.run", recording):
            export.publish(f"file://{remote}", with_repositories=False, root=root)
            assert "WIKI_EXPORT_TOKEN" not in os.environ, "taken out of the process's environment"
        for argv, child in calls:
            seen = child if child is not None else {}
            pushing = "push" in argv
            assert "WIKI_EXPORT_TOKEN" not in seen, argv
            assert ("GIT_CONFIG_VALUE_0" in seen) == pushing, f"the header goes to the push only: {argv}"
            assert not forced(argv), f"never forced: {argv}"
        assert [argv for argv, _ in calls if "push" in argv], "the export was pushed"
        env.pop("WIKI_EXPORT_TOKEN")
        with mock.patch.dict(os.environ, env), mock.patch("builtins.print"):
            first = export.git_out(remote, "rev-parse", "wiki")
            export.publish(f"file://{remote}", with_repositories=False, root=root)
            assert export.git_out(remote, "rev-parse", "wiki") == first, "nothing changed: nothing pushed"
            commit(root, {"docs/b.md": None, "docs/a.md": None, "docs/c.md": (root / "docs/a.md").read_text().replace("To [b](b.md) and ", "")}, 1_700_000_200)
            subprocess.run(["git", "-C", str(root), "push", "-q", str(remote), "main"], check=True)
            export.publish(f"file://{remote}", with_repositories=False, root=root)
        assert export.git_out(remote, "rev-parse", "wiki~1") == first, "one commit on top of the previous export"
        changes = export.git_out(remote, "diff", "--name-status", "-M", "wiki~1", "wiki").split("\n")
        # A rename is R when git finds the two files similar enough (the page moves, its history kept), otherwise D and
        # A (the old page is deleted, the new one created): either way nothing of the old path stays in the wiki.
        gone = {line.split("\t")[1] for line in changes if line[0] in "DR"}
        arrived = {line.split("\t")[-1] for line in changes if line[0] in "AR"}
        assert {"docs/a.md", "docs/b.md", "domains/garage.md"} <= gone and "docs/c.md" in arrived, changes
        assert not {"docs/a.md", "docs/b.md"} & set(export.git_out(remote, "ls-tree", "-r", "--name-only", "wiki").split("\n"))


def bounded_timeout():
    """A clone or ls-remote that times out is stopped with every process it started."""
    with tempfile.TemporaryDirectory(prefix="wiki-timeout-") as directory:
        pidfile = Path(directory) / "pid"
        try:
            started = time.monotonic()
            export.bounded(["sh", "-c", f"sleep 60 >/dev/null 2>&1 & echo $! > {pidfile}; wait"], dict(os.environ), timeout=1)
        except TimeoutError as stopped:
            assert "sh -c" in str(stopped) and time.monotonic() - started < 10, "stopped at the timeout, not when the helper ends"
        else:
            raise AssertionError("the timeout must be raised")
        helper = int(pidfile.read_text())
        for _ in range(50):
            try:
                os.kill(helper, 0)
            except ProcessLookupError:
                break
            try:  # the helper may end between the signal above and this read: gone is what the check waits for
                if Path(f"/proc/{helper}/stat").read_text().split()[2] == "Z":
                    break
            except FileNotFoundError:
                pass  # no /proc entry to read here: the signal check alone decides
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            raise AssertionError("the helper process outlived the timeout")
    assert export.bounded(["git", "--version"], dict(os.environ))[0] == 0


def newer_export_kept():
    """Two exports in either order, and an old job run again: the branch ends with the newest commit's export."""
    with tempfile.TemporaryDirectory(prefix="wiki-fixture-") as directory:
        root = fixture(directory)
        older = export.git_out(root, "rev-parse", "HEAD")
        newer_root = Path(directory) / "newer"
        subprocess.run(["git", "clone", "-q", str(root), str(newer_root)], check=True)
        commit(newer_root, {"docs/b.md": "# B, newer\n"}, 1_700_000_100)
        newer = export.git_out(newer_root, "rev-parse", "HEAD")
        remote = Path(directory) / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        to_main = lambda clone: subprocess.run(["git", "-C", str(clone), "push", "-q", str(remote), "HEAD:refs/heads/main"], check=True)  # noqa: E731
        to_main(root)
        exported = lambda: json.loads(export.git_out(remote, "show", f"wiki:{export.MANIFEST}"))["repositories"][0]["commit"]  # noqa: E731
        with mock.patch.dict(os.environ, {**os.environ, **GIT_ENV}), mock.patch("builtins.print"):
            # In order: the older commit's run, then the newer one's.
            assert export.publish(f"file://{remote}", with_repositories=False, root=root) is True and exported() == older
            to_main(newer_root)
            assert export.publish(f"file://{remote}", with_repositories=False, root=newer_root) is True and exported() == newer
            pushed = export.git_out(remote, "rev-parse", "wiki")
            # Out of order: the older commit's run finishes last; its clone did not know the newer commit. It exits 0 and
            # names both commits.
            with mock.patch("builtins.print") as said:
                assert export.publish(f"file://{remote}", with_repositories=False, root=root) is False
            assert newer in str(said.call_args) and older in str(said.call_args) and "nothing pushed" in str(said.call_args)
            assert export.git_out(remote, "rev-parse", "wiki") == pushed and exported() == newer, "the newer export stays"
            # An old job run again from a full clone that knows the newer commit: not an ancestor, nothing pushed.
            subprocess.run(["git", "-C", str(newer_root), "checkout", "-q", older], check=True)
            assert export.publish(f"file://{remote}", with_repositories=False, root=newer_root) is False
            assert export.git_out(remote, "rev-parse", "wiki") == pushed
            # A shallow clone of the older commit: the remote's main is fetched, so it can tell, and pushes nothing.
            shallow = Path(directory) / "shallow"
            subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{root}", str(shallow)], check=True)
            subprocess.run(["git", "-C", str(shallow), "checkout", "-q", older], check=True)
            assert export.publish(f"file://{remote}", with_repositories=False, root=shallow) is False
            try:  # a commit a shallow clone does not know: it stops rather than guess
                export.is_ancestor(shallow, "0" * 40, older)
            except RuntimeError as refused:
                assert "shallow" in str(refused)
            else:
                raise AssertionError("a shallow clone must not decide which export is newer")
            # A commit that is not on the remote's main (a workstation's own commit) is refused, naming both, and
            # nothing is pushed: recorded in the manifest, it would stop every later export.
            local = Path(directory) / "local"
            subprocess.run(["git", "clone", "-q", f"file://{remote}", str(local)], check=True)
            commit(local, {"docs/a.md": "# A, only here\n"}, 1_700_000_150)
            try:
                export.publish(f"file://{remote}", with_repositories=False, root=local)
            except RuntimeError as refused:
                mine, theirs = export.git_out(local, "rev-parse", "HEAD"), export.git_out(remote, "rev-parse", "main")
                assert mine in str(refused) and theirs in str(refused) and "not on main" in str(refused)
            else:
                raise AssertionError("a commit outside the remote's main must never be published")
            assert export.git_out(remote, "rev-parse", "wiki") == pushed
            # A push refused because another export landed between the clone and the push is checked again, not forced.
            subprocess.run(["git", "-C", str(newer_root), "checkout", "-q", "main"], check=True)
            commit(newer_root, {"docs/a.md": "# A, newest\n"}, 1_700_000_200)
            to_main(newer_root)
            real_build, raced = export.build, []

            def racing(out, repositories=(), root=export.ROOT, warnings=None):
                if not raced:
                    raced.append(1)
                    other = Path(directory) / "other"
                    subprocess.run(["git", "clone", "-q", "--branch", "wiki", f"file://{remote}", str(other)], check=True)
                    (other / "extra.md").write_text("# meanwhile\n")
                    subprocess.run(["git", "-C", str(other), "add", "extra.md"], check=True)
                    subprocess.run(["git", "-C", str(other), "commit", "-q", "-m", "meanwhile"], check=True)
                    subprocess.run(["git", "-C", str(other), "push", "-q", "origin", "wiki"], check=True)
                return real_build(out, repositories, root, warnings)

            with mock.patch.object(export, "build", racing):
                assert export.publish(f"file://{remote}", with_repositories=False, root=newer_root) is True
            assert exported() == export.git_out(newer_root, "rev-parse", "HEAD")
            assert export.git_out(remote, "rev-parse", "wiki~1") != pushed, "built on top of what landed meanwhile"


def freshness():
    """windmill/f/wiki/freshness.py: current right after an export; behind since the first commit on main that touches what the
    export reads; a change elsewhere does not count."""
    with tempfile.TemporaryDirectory(prefix="wiki-fixture-") as directory:
        root = fixture(directory)
        remote = Path(directory) / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        push = lambda: subprocess.run(["git", "-C", str(root), "push", "-q", str(remote), "main"], check=True)  # noqa: E731
        push()
        with mock.patch.dict(os.environ, {**os.environ, **GIT_ENV}), mock.patch("builtins.print"):
            export.publish(f"file://{remote}", with_repositories=False, root=root)
        # The check's git sees PATH, PYTHONPATH and a scratch HOME only, never the job's token.
        real, seen = subprocess.run, []
        with mock.patch.object(fresh.subprocess, "run", lambda argv, *a, **k: seen.append(k.get("env")) or real(argv, *a, **k)):
            state = fresh.freshness(str(remote), now=1_800_000_000, environ={"PATH": os.environ["PATH"], "WM_TOKEN": "synthetic", "HOME": "/root"})
        assert seen and all(env and "WM_TOKEN" not in env and env["HOME"] != "/root" for env in seen), "git never sees the job's token"
        assert state["current"] and state["behind_since"] is None and state["pages"] == 10 and state["checked_at"] == 1_800_000_000
        commit(root, {"terraform/x.tf": "# not documentation\n"}, 1_700_000_300)
        push()
        assert fresh.freshness(str(remote))["current"], "a commit outside the export's paths changes nothing"
        commit(root, {"tasks/TASK-001-t.md": "# T, changed\n"}, 1_700_000_400)  # a record: its title shows in Related lines
        commit(root, {"docs/a.md": "# A again\n"}, 1_700_000_500)
        push()
        state = fresh.freshness(str(remote))
        assert not state["current"] and state["behind_since"] == 1_700_000_400 and state["pending_commits"] == 2
        assert state["main"] == export.git_out(root, "rev-parse", "HEAD") and [t for _, t in state["pending"]] == [1_700_000_400, 1_700_000_500]
        # A worker's commit written long before it is merged: on the first-parent line the merge's time counts.
        subprocess.run(["git", "-C", str(root), "checkout", "-q", "-b", "work", "HEAD~2"], check=True)
        commit(root, {"docs/a.md": "# A, from a worker\n"}, 1_600_000_000)
        subprocess.run(["git", "-C", str(root), "checkout", "-q", "main"], check=True)
        merged_at = {**os.environ, **GIT_ENV, "GIT_AUTHOR_DATE": "@1700000600 +0000", "GIT_COMMITTER_DATE": "@1700000600 +0000"}
        subprocess.run(["git", "-C", str(root), "merge", "-q", "--no-ff", "-X", "theirs", "-m", "merge", "work"], check=True, env=merged_at, capture_output=True)
        push()
        state = fresh.freshness(str(remote))
        assert 1_600_000_000 not in [t for _, t in state["pending"]], "the worker's commit itself is not on the first-parent line"
        assert state["pending"][-1][1] == 1_700_000_600 and state["behind_since"] == 1_700_000_400
    assert fresh.trigger_pathspecs()[:2] == ["README.md", "docs"]


def registry_and_repositories():
    """The SDK repositories come from the registry (public, with a release tag) and are published from that tag with
    their provenance; links inside one stay inside it, other files lead to Forgejo at the tag."""
    entries = {name: (tag, pinned) for name, tag, pinned in export.registry()}
    # Which tag each row names is the registry's to say (it changes with every release); what is checked here is that
    # every published repository is public, tagged and pinned, and that the two special rows are treated as intended.
    assert {"doku-automation/doku-secrets-sdk", "doku-automation/doku-netbox-sdk", "doku-automation/doku-tofu-modules",
            "doku-automation/doku-ansible-collection"} <= set(entries), "the published packages of the registry"
    assert all(re.fullmatch(r"v\d+\.\d+\.\d+", tag) for tag, _ in entries.values())
    assert all(re.fullmatch(r"[0-9a-f]{40}", pinned) for _, pinned in entries.values()), "every published tag is pinned to its full commit"
    published, skipped = export.read_registry()
    assert export.REPOSITORY not in entries and export.REPOSITORY not in dict(skipped), "this repository is the export's own source"
    assert dict(skipped)["doku-platform/dokulab-sandbox"] == "not public", "skipped and named"
    with tempfile.TemporaryDirectory(prefix="wiki-registry-") as directory:
        table = ("# R\n\n## Registry\n\n| Repository | Purpose | Package | Version | Consumers | Status | Task |\n|---|---|---|---|---|---|---|\n"
                 "| `o/a` | p | x | v1.0.0 (commit 0123456789abcdef0123456789abcdef01234567) | c | public, active | T |\n"
                 "| `o/b` | p | x | v1.0.0 (commit 0123456789abcdef0123456789abcdef01234567) | c | not public | T |\n"
                 "| `o/c` | p | x | v1.0.0 (commit 0123456789abcdef0123456789abcdef01234567) | c | private (public later) | T |\n"
                 "| `o/d` | p | x | planned | c | public | T |\n\n## Next\n")
        (Path(directory) / export.REGISTRY).parent.mkdir(parents=True)
        (Path(directory) / export.REGISTRY).write_text(table)
        assert export.read_registry(directory) == ([("o/a", "v1.0.0", "0123456789abcdef0123456789abcdef01234567")], [("o/b", "not public"), ("o/c", "not public"), ("o/d", "no release tag")])
        for unpinned in ("v1.0.0", "v1.0.0 (commit 0123456789ab)"):  # no commit, or an abbreviated one
            (Path(directory) / export.REGISTRY).write_text(table.replace("v1.0.0 (commit 0123456789abcdef0123456789abcdef01234567) | c | public, active",
                                                                         f"{unpinned} | c | public"))
            try:
                export.read_registry(directory)
            except ValueError as refused:
                assert "o/a" in str(refused) and "40-character" in str(refused)
            else:
                raise AssertionError("a public tag without its full commit must be refused: a tag can move")
    with tempfile.TemporaryDirectory(prefix="wiki-fixture-") as directory:
        root = fixture(directory)
        sdk = Path(directory) / "sdk"
        subprocess.run(["git", "init", "-q", "--initial-branch", "main", str(sdk)], check=True)
        commit(sdk, {"README.md": "# doku-x\n\nSee [the module](modules/vm/) and [changes](CHANGELOG.md), [license](LICENSE).\n",
                     "CHANGELOG.md": "# Changelog\n", "LICENSE": "MIT\n", "modules/vm/README.md": "# vm\n\nBack [up](../../README.md).\n",
                     "tests/fixtures/README.md": "# fixture\n", ".github/notes.md": "# hidden\n"}, 1_700_000_000)
        subprocess.run(["git", "-C", str(sdk), "tag", "v1.2.3"], check=True)
        served = Path(directory) / "served/org"
        served.mkdir(parents=True)
        subprocess.run(["git", "clone", "-q", "--bare", str(sdk), str(served / "doku-x.git")], check=True)
        tagged = export.git_out(sdk, "rev-parse", "HEAD")
        repositories = export.fetch_repositories(Path(directory) / "work", [("org/doku-x", "v1.2.3", tagged)], base=f"file://{served.parent}/")
        # The informational listing of newer tags fails or times out: a warning, and the repository is still fetched.
        for failure in (RuntimeError("ls-remote: refused"), TimeoutError("git ls-remote took over 60 seconds")):
            err = io.StringIO()
            with mock.patch.object(export, "newer_tags", side_effect=failure), contextlib.redirect_stderr(err):
                again = export.fetch_repositories(Path(directory) / f"work-{type(failure).__name__}", [("org/doku-x", "v1.2.3", tagged)],
                                                  base=f"file://{served.parent}/")
            assert len(again) == 1 and "warning: org/doku-x: newer release tags not checked" in err.getvalue(), err.getvalue()
        out = Path(directory) / "out"
        files = export.build(out, repositories, root=root)
        assert {"repositories/doku-x.md", "repositories/doku-x/changelog.md", "repositories/doku-x/modules/vm.md"} <= set(files)
        folders_have_pages(out, files)
        modules = (out / "repositories/doku-x/modules.md").read_text()
        assert "title: Modules" in modules and "- [vm](/repositories/doku-x/modules/vm)" in modules, modules
        assert "](/repositories/doku-x)" in (out / "repositories.md").read_text()
        assert not any("tests" in f or "github" in f for f in files), "tests and hidden folders are not documentation"
        landing = (out / "repositories/doku-x.md").read_text()
        assert f"**Source:** org/doku-x · commit [{tagged[:12]}]({export.FORGEJO}org/doku-x/src/commit/{tagged}/README.md)" in landing
        assert f"[on v1.2.3]({export.FORGEJO}org/doku-x/src/tag/v1.2.3/README.md)" in landing
        assert "[the module](/repositories/doku-x/modules/vm)" in landing and "[changes](/repositories/doku-x/changelog)" in landing
        assert f"[license]({export.FORGEJO}org/doku-x/src/tag/v1.2.3/LICENSE)" in landing and "## Documentation of this release" in landing
        assert "[up](/repositories/doku-x)" in (out / "repositories/doku-x/modules/vm.md").read_text()
        home = (out / "README.md").read_text()
        assert f"| [org/doku-x](/repositories/doku-x) | v1.2.3 at [{tagged[:12]}]" in home and "](/repositories/doku-x)" in (out / "domains/sdk.md").read_text()
        manifest = json.loads((out / export.MANIFEST).read_text())
        assert {"repository": "org/doku-x", "ref": "tag/v1.2.3", "commit": tagged, "documents": 3} in manifest["repositories"]
        # A newer release tag than the row names is reported (the registry row is behind), never published by itself.
        subprocess.run(["git", "-C", str(sdk), "tag", "v1.10.0"], check=True)
        subprocess.run(["git", "-C", str(sdk), "tag", "v1.2.0"], check=True)
        subprocess.run(["git", "-C", str(sdk), "push", "-q", str(served / "doku-x.git"), "refs/tags/v1.10.0", "refs/tags/v1.2.0"], check=True)
        with mock.patch("sys.stderr") as said:
            again = export.fetch_repositories(Path(directory) / "newer", [("org/doku-x", "v1.2.3", tagged)], base=f"file://{served.parent}/")
        told = "".join(str(call) for call in said.write.call_args_list)
        assert "org/doku-x names v1.2.3" in told and "v1.10.0" in told and "v1.2.0" not in told, told
        assert again[0].revision == "v1.2.3", "the row's tag is published, not the newest"
        try:
            export.fetch_repositories(Path(directory) / "again", [("org/doku-x", "v9.9.9", tagged)], base=f"file://{served.parent}/")
        except RuntimeError as failed:
            assert "org/doku-x v9.9.9" in str(failed)
        else:
            raise AssertionError("a release that cannot be read must stop the export, or its pages would be deleted")
        # A tag moved to another commit: refused, naming the repository, before anything is cloned.
        commit(sdk, {"README.md": "# doku-x, changed\n"}, 1_700_000_100)
        subprocess.run(["git", "-C", str(sdk), "tag", "-f", "v1.2.3"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(sdk), "push", "-q", "-f", str(served / "doku-x.git"), "refs/tags/v1.2.3"], check=True)
        try:
            export.fetch_repositories(Path(directory) / "moved", [("org/doku-x", "v1.2.3", tagged)], base=f"file://{served.parent}/")
        except RuntimeError as moved:
            assert "org/doku-x v1.2.3" in str(moved) and f"pins {tagged}" in str(moved), "the full commits are named"
            assert not (Path(directory) / "moved/org__doku-x").exists(), "nothing cloned"
        else:
            raise AssertionError("a moved tag must stop the export")
        # An abbreviated pin is not a pin: the tag must equal the full commit.
        current = export.git_out(sdk, "rev-parse", "HEAD")
        try:
            export.fetch_repositories(Path(directory) / "short", [("org/doku-x", "v1.2.3", current[:12])], base=f"file://{served.parent}/")
        except RuntimeError as short:
            assert f"points at {current}" in str(short)
        else:
            raise AssertionError("a pin shorter than the full commit must stop the export")
        # Too large: refused, never published in part.
        with mock.patch.object(export, "MAX_REPOSITORY", 10):
            try:
                export.fetch_repositories(Path(directory) / "big", [("org/doku-x", "v1.2.3", export.git_out(sdk, "rev-parse", "HEAD"))],
                                          base=f"file://{served.parent}/")
            except RuntimeError as big:
                assert "org/doku-x" in str(big) and "larger" in str(big)
            else:
                raise AssertionError("a repository over the size cap must stop the export")


def windmill_freshness():
    """The scheduled check reports through the existing route: homelab_job_* (AutomationJobStale/Failing) and the page
    count WikiPagesNotPulled compares with the wiki's own."""
    check = fresh
    current = check.metrics_text({"current": True, "behind_since": None, "pages": 223}, 0, 1_800_000_000)
    assert 'homelab_job_last_success_timestamp_seconds{job="wiki-publication",instance="windmill"} 1800000000' in current
    assert 'homelab_wiki_export_pages{job="wiki-publication",instance="windmill"} 223' in current
    behind = check.metrics_text({"current": False, "behind_since": 1_700_000_400, "pages": 223}, 0, 1_800_000_000)
    assert 'homelab_job_last_success_timestamp_seconds{job="wiki-publication",instance="windmill"} 1700000400' in behind
    # The time a pending commit was first seen counts, not its author's clock; a commit already exported drops out.
    status = {"current": False, "behind_since": 1_600_000_000, "pages": 223, "pending": [["aaa", 1_600_000_000], ["bbb", 1_600_000_100]]}
    since, seen = check.behind_since(status, {}, 1_800_000_000)
    assert since == 1_800_000_000 and seen == {"aaa": 1_800_000_000, "bbb": 1_800_000_000}, "first seen now, not hours ago"
    later = {**status, "pending": [["bbb", 1_600_000_100], ["ccc", 1_600_000_200]]}
    assert check.behind_since(later, seen, 1_800_000_900) == (1_800_000_000, {"bbb": 1_800_000_000, "ccc": 1_800_000_900})
    assert check.behind_since(status, None, 1_800_000_000)[0] == 1_600_000_000, "no state: the first-parent time"
    assert check.behind_since({"current": True}, seen, 1_800_000_000) == (1_800_000_000, {})
    # report(): the first scheduled run (no state yet) counts from now; an unreadable or unsaved state falls back.
    def reported(get_state, set_state=lambda state: None):
        pushed = []
        check.wmill.get_state, check.wmill.set_state = get_state, set_state
        with mock.patch.dict(os.environ, {"WM_SCHEDULE_PATH": "f/wiki/freshness_every_15min"}), \
                mock.patch.object(check.time, "time", lambda: 1_800_000_000), mock.patch("builtins.print"), \
                mock.patch.object(check.urllib.request, "urlopen", lambda request, timeout: pushed.append(request.data.decode()) or mock.MagicMock()):
            check.report(status)
        return int(re.search(r"last_success_timestamp_seconds\S* (\d+)", pushed[0]).group(1))

    def unavailable(*_):
        raise RuntimeError("no state")

    assert reported(lambda: None) == 1_800_000_000, "no state yet: first seen now"
    assert reported(unavailable) == 1_600_000_000, "unreadable state: the first-parent time"
    assert reported(lambda: None, unavailable) == 1_600_000_000, "a state that cannot be saved would never age: the first-parent time"
    stale = check.metrics_text(status, 0, 1_800_000_900, since=1_800_000_000)
    assert 'homelab_job_last_success_timestamp_seconds{job="wiki-publication",instance="windmill"} 1800000000' in stale
    environ = {"PATH": "/usr/bin", "PYTHONPATH": "/tmp/windmill/cache/pip", "WM_TOKEN": "synthetic", "HOME": "/root", "WM_WORKSPACE": "w"}
    child = check.child_environment(environ, "/tmp/scratch")
    assert child == {"PATH": "/usr/bin", "PYTHONPATH": "/tmp/windmill/cache/pip", "HOME": "/tmp/scratch", "GIT_TERMINAL_PROMPT": "0"}, "never the token"
    source = (ROOT / "windmill/f/wiki/freshness.py").read_text()
    # A requirements header replaces what Windmill infers from the imports, its own client included (the first live
    # run failed on "No module named 'wmill'"): listed, at the version the server runs (services/windmill/values.yaml).
    server = re.search(r'^  tag: "([0-9.]+)"$', (ROOT / "services/windmill/values.yaml").read_text(), re.M).group(1)
    assert source.startswith(f"# requirements:\n# wmill=={server}\n#") or source.startswith(f"# requirements:\n# wmill=={server}\n\"\"\""), "the whole list"
    assert "env = child_environment(os.environ if environ is None else environ" in source and "os.environ.copy()" not in source and "**os.environ" not in source
    # The check's code is what was reviewed (audit A4-10): pushed by windmill-admin.py from the commit, never fetched and
    # run at run time. Its only network call besides git is the metrics push.
    assert "raw/branch" not in source and "EXPORTER" not in source and "exec(" not in source and "sys.executable" not in source
    assert source.count("urlopen(") == 1 and source.count("urllib.request.Request(") == 1 and "urllib.request.Request(METRICS_URL" in source
    assert "--filter" not in source, "a full fetch: the partial clone against Forgejo is untested"
    failed = check.metrics_text(None, 3, 1_800_000_000)
    assert "homelab_job_consecutive_failures" in failed and " 3\n" in failed and "last_success" not in failed
    assert check.REMOTE == admin.GIT["repoUrl"] and (check.BRANCH, check.MANIFEST, check.REPOSITORY) == (export.BRANCH, export.MANIFEST, export.REPOSITORY)
    rules = {r["alert"]: r for g in yaml.safe_load((ROOT / "services/observability/alerts.yml").read_text())["groups"] for r in g["rules"]}
    assert 'job="wiki-publication"' in rules["WikiPagesNotPulled"]["expr"] and "wiki_pages_total" in rules["WikiPagesNotPulled"]["expr"]
    assert rules["WikiPagesNotPulled"]["for"] == "1h", "longer than an export and the next pulls"
    assert 'absent(up{job="wiki"})' in rules["WikiMetricsMissing"]["expr"] and 'up{job="wiki"}) == 0' in rules["WikiMetricsMissing"]["expr"]
    assert "1800" in rules["AutomationJobStale"]["expr"] and "homelab_job_last_success_timestamp_seconds" in rules["AutomationJobStale"]["expr"]
    schedule = yaml.safe_load((ROOT / "windmill/f/wiki/freshness_every_15min.schedule.yaml").read_text())
    assert schedule["enabled"] is True and schedule["script_path"] == "f/wiki/freshness"  # on since the verified manual run


class FakeWiki(admin.Wiki):
    """Answers like the wiki's API for the calls the tool makes; records what was written."""

    def __init__(self):
        super().__init__("https://wiki.test")
        self.site = "site-1"
        self.writes = []
        # A new site's editors (backend/models/sites.ts createSite, 3.8.1): the Markdown options as the live site has them.
        self.site_settings = {"title": "Default Site", "description": "", "editors": {"markdown": {"isActive": True, "config": {
            "allowHTML": True, "cjkFriendly": True, "lineBreaks": True, "linkify": True, "multimdTable": True, "quotes": "english",
            "tabWidth": 2, "minimap": False, "typographer": False, "underline": True, "wikiLinks": True, "inlineMath": "katex"}},
            "asciidoc": {"isActive": True, "config": {"math": "katex", "minimap": False}}}}
        self.storage = {"localePrefix": True, "stripLeadingH1": False, "mapReadmeToHome": False, "syncInterval": "5m"}
        self.target = {"id": "git-1", "module": "git", "isEnabled": False, "config": {"authType": "ssh", "repoUrl": "", "syncMode": "sync"},
                       "contentTypes": {"activeTypes": ["pages", "images"]}}
        self.strategies = [{"id": admin.LOCAL_STRATEGY, "module": "local", "displayName": "Local Authentication", "isEnabled": True}]
        self.pages = 0
        self.security = {"trustProxy": False, "disallowIframe": True}
        self.metrics = {"isEnabled": False, "path": "/metrics", "allowAnonymousLocal": True, "allowAnonymousPrivate": False,
                        "allowAnonymousExternal": False, "includeRuntime": True, "includeWiki": True}
        # The theme a new site gets (backend/models/sites.ts createSite, 3.5.0 and 3.8.1), and the keys the Site
        # schema of each version returns: a key it does not know is stored by the merge but never read back.
        self.version = "3.5.0"
        self.theme = {"dark": False, "codeBlocksTheme": "github-dark", "colorPrimary": "#1976D2", "colorSecondary": "#02C39A",
                      "colorAccent": "#FF9800", "colorHeader": "#000000", "colorSidebar": "#1976D2", "injectCSS": "",
                      "injectHead": "", "injectBody": "", "contentWidth": "full", "sidebarPosition": "left", "tocPosition": "right",
                      "invertPositionsForRtl": True, "showPrintBtn": True, "showPageProgress": True, "pageTransitions": True,
                      "baseFont": "roboto", "contentFont": "roboto"}
        self.theme_schema = {"3.5.0": set(self.theme), "3.8.1": set(self.theme) | {"underlineLinks"}}

    def send(self, method, path, body=None, expect=(200,)):
        if method != "GET":
            self.writes.append((method, path, body))
        if path == "/_api/sites/site-1" and method == "GET":
            return {**self.site_settings, "theme": {k: v for k, v in self.theme.items() if k in self.theme_schema[self.version]}}
        if path == "/_api/sites/site-1/theme" and method == "PUT":
            # Validated against Site#/properties/theme, then merged onto what is stored (api/sites.ts, models/sites.ts).
            assert isinstance(body, dict) and body and all(k in self.theme_schema["3.8.1"] for k in body), body
            assert all(re.fullmatch(r"#(?:[a-fA-F0-9]{3,4}|[a-fA-F0-9]{6}|[a-fA-F0-9]{8})", v) for k, v in body.items() if k.startswith("color"))
            self.theme.update(body)
            return {"ok": True, "message": "Site theme updated successfully."}
        if path == "/_api/sites/site-1" and method == "PUT":
            # The config blob is merged, not assigned (models/sites.ts updateSite: lodash mergeWith, arrays replaced).
            def merge(into, patch):
                for key, value in patch.items():
                    if isinstance(value, dict) and isinstance(into.get(key), dict):
                        merge(into[key], value)
                    else:
                        into[key] = copy.deepcopy(value)
            merge(self.site_settings, body)
            return {"ok": True}
        if path == "/_api/sites/site-1/storage" and method == "GET":
            return {**self.storage, "targets": [dict(self.target)]}
        if path == "/_api/sites/site-1/storage" and method == "PUT":
            (patch,) = body["targets"]
            self.storage.update({k: v for k, v in body.items() if k != "targets"})
            self.target.update(patch)
            return {"ok": True}
        if path == "/_api/system/security" and method == "GET":
            return dict(self.security)
        if path == "/_api/system/security" and method == "PUT":
            self.security = dict(body)
            return {"ok": True}
        if path == "/_api/system/metrics" and method == "GET":
            return dict(self.metrics)
        if path == "/_api/system/metrics" and method == "PUT":
            # Replaced as a whole, as for the security settings: a partial object is refused.
            if set(body) != set(self.metrics):
                raise AssertionError(f"partial metrics object: {sorted(set(self.metrics) - set(body))} missing")
            self.metrics = dict(body)
            return {"ok": True}
        if path == "/_api/groups":
            return [{"id": "group-admin", "name": "Administrators"}, {"id": "group-users", "name": "Users"}]
        if path == "/_api/authentication/strategies" and method == "GET":
            return [dict(s, config=dict(s.get("config", {}), clientSecret="********")) for s in self.strategies]
        if path == "/_api/authentication/strategies" and method == "POST":
            self.strategies.append({"id": "oidc-1", **body})
            return {"ok": True, "id": "oidc-1"}
        if path == "/_api/authentication/strategies/oidc-1" and method == "PUT":
            self.strategies[-1].update(body)
            return {"ok": True}
        if path.endswith("/actions/sync"):
            return {"message": "taken up as it stands. Run Import Everything if needed."}
        if path.endswith("/actions/importAll"):
            self.pages = 82
            return {"message": "Imported 82 page(s) and 0 asset(s)."}
        if path == "/_api/system/info":
            return {"pagesTotal": self.pages, "currentVersion": self.version}
        raise AssertionError(f"unexpected call {method} {path}")


def configuration():
    assert admin.GIT["syncMode"] == "pull" and admin.GIT["branch"] == export.BRANCH, "the wiki only reads, from the branch the export writes"
    assert admin.GIT["repoUrl"].startswith("https://git.doku-lab.net/") and admin.GIT["basicPassword"] == "" and admin.GIT["verifySSL"] is True
    assert admin.STORAGE == {"localePrefix": False, "stripLeadingH1": True, "mapReadmeToHome": True, "syncInterval": "5m"}
    admin.time.sleep = lambda _seconds: None
    wiki = FakeWiki()
    assert "updated" in admin.configure_site(wiki) and wiki.site_settings["title"] == "Doku Lab"
    assert "trustProxy" in admin.configure_security(wiki) and wiki.security == {"trustProxy": True, "disallowIframe": True}, "other settings kept"
    assert "pull wiki" in admin.configure_storage(wiki)
    assert wiki.target["isEnabled"] and wiki.target["config"] == admin.GIT and wiki.target["contentTypes"]["activeTypes"] == ["pages"]
    assert "updated" in admin.configure_metrics(wiki) and wiki.metrics == admin.METRICS
    assert wiki.writes[-1] == ("PUT", "/_api/system/metrics", admin.METRICS), "the whole object, with the changes"
    assert admin.METRICS["allowAnonymousExternal"] is False
    assert "created" in admin.configure_sso(wiki, "synthetic-secret")
    oidc = wiki.strategies[-1]
    assert oidc["module"] == "oidc" and oidc["autoEnrollGroups"] == ["group-admin"] and oidc["config"]["clientSecret"] == "synthetic-secret"
    assert wiki.site_settings["authStrategies"][0] == {"id": admin.LOCAL_STRATEGY, "order": 0, "isVisible": True}, "the local sign-in stays offered"
    assert "82 pages" in admin.pull(wiki)
    # A second run writes the sign-in method again (its secret cannot be read back) and nothing else.
    wiki.writes.clear()
    assert "unchanged" in admin.configure_site(wiki) and "unchanged" in admin.configure_storage(wiki) and "unchanged" in admin.configure_security(wiki)
    assert "unchanged" in admin.configure_metrics(wiki)
    assert wiki.writes == []
    assert "updated" in admin.configure_sso(wiki, "synthetic-secret") and len(wiki.strategies) == 2
    assert 'test "$(WIKI_CONFIGURE_APPROVED)" = yes' in recipe("wiki-configure") and 'test "$(WIKI_PUBLISH_APPROVED)" = yes' in recipe("wiki-publish")
    text = (ROOT / "scripts/wiki-admin.py").read_text()
    assert "print(secret" not in text and "print(password" not in text


def theme_configuration():
    """TASK-129: the site's theme from the shared tokens and the adapter, planned without writing, applied as a partial
    update, read back, idempotent; a setting is sent only to a version that has it."""
    tokens = json.loads((ROOT / "services/_shared/theme/tokens.json").read_text())["color"]
    for version in ("3.5.0", "3.8.1"):
        wiki = FakeWiki()
        wiki.version = version
        wanted = admin.theme(admin.version_of(version))
        assert {k: wanted[k] for k in admin.THEME_COLORS} == {k: tokens[t] for k, t in admin.THEME_COLORS.items()}, "colours by token name"
        assert wanted["injectCSS"] == (ROOT / "services/wiki/theme.css").read_text() and wanted["dark"] is True
        assert wanted["codeBlocksTheme"] == "" and {wanted["baseFont"], wanted["contentFont"]} == {"inter"}
        assert ("underlineLinks" in wanted) == (version == "3.8.1")
        # The plan only reads (as `theme` without --apply: the client refuses anything but a GET).
        wiki.read_only = True
        plan = admin.configure_theme(wiki, apply=False)
        assert plan.startswith("theme: would update ") and "injectCSS (" in plan and wiki.writes == [], plan
        assert ("not on 3.5.0: underlineLinks" in plan) == (version == "3.5.0"), plan
        wiki.read_only = False
        before = dict(wiki.theme)
        assert admin.configure_theme(wiki).startswith("theme: updated ")
        ((method, path, body),) = wiki.writes
        assert (method, path) == ("PUT", "/_api/sites/site-1/theme") and set(body) <= set(wanted), "only the theme's own route"
        assert all(wiki.theme[k] == before[k] for k in ("contentWidth", "sidebarPosition", "tocPosition", "injectHead", "injectBody")), \
            "what the theme does not set is left as it was"
        wiki.writes.clear()
        assert admin.configure_theme(wiki).startswith("theme: unchanged") and wiki.writes == [], "a second run writes nothing"
        # Changed by hand in the administration: only that setting is written back.
        wiki.theme["colorPrimary"] = "#1976d2"
        assert admin.configure_theme(wiki) == f"theme: updated colorPrimary, read back{'; not on 3.5.0: underlineLinks' if version == '3.5.0' else ''}"
        assert wiki.writes[-1][2] == {"colorPrimary": tokens["fg-disabled"]}
    # A wiki that keeps something else than it was sent is a failure, not a silent rewrite on every run.
    wiki = FakeWiki()
    wiki.theme_schema["3.5.0"].discard("baseFont")
    try:
        admin.configure_theme(wiki)
    except admin.Stop as stop:
        assert "did not keep baseFont" in str(stop)
    else:
        raise AssertionError("a setting the wiki does not read back must fail")
    # An unknown version gets no version-bound setting; configure applies the theme before the pull.
    assert "underlineLinks" not in admin.theme(admin.version_of("unknown")) and admin.version_of("v3.8.1-rc.1") == (3, 8, 1)
    text = (ROOT / "scripts/wiki-admin.py").read_text()
    assert "configure_theme, configure_markdown, pull):" in text
    assert admin.main(["theme", "--force"]) == 2 and admin.main(["status", "--apply"]) == 2
    assert 'test "$(WIKI_THEME_APPROVED)" = yes' in recipe("wiki-theme-apply") and "wiki-admin.py theme --apply" in recipe("wiki-theme-apply")
    assert "wiki-admin.py theme" in recipe("wiki-theme") and "--apply" not in recipe("wiki-theme")


def markdown_configuration():
    """The site's Markdown options read the repository's Markdown as Forgejo does (a single newline is a space): planned
    without writing, applied as a partial update of editors.markdown.config, read back, idempotent; then every page
    rendered again through the render queue."""
    assert admin.MARKDOWN["lineBreaks"] is False and admin.MARKDOWN["underline"] is False and admin.MARKDOWN["wikiLinks"] is False
    assert admin.MARKDOWN["allowHTML"] is True, "the export writes a table cell's code as an HTML <code> element"
    backups_dir = tempfile.TemporaryDirectory(prefix="wiki-editors-")
    backups = Path(backups_dir.name)
    with mock.patch.object(admin, "BACKUPS", backups):
        wiki = FakeWiki()
        before = copy.deepcopy(wiki.site_settings["editors"])
        wiki.read_only = True
        plan = admin.configure_markdown(wiki, apply=False)
        assert plan == "markdown: would update lineBreaks=False, underline=False, wikiLinks=False", plan
        assert wiki.writes == [] and list(backups.iterdir()) == [], "the plan writes nothing, in the wiki or on disk"
        wiki.read_only = False
        done = admin.configure_markdown(wiki)
        assert done.startswith("markdown: updated lineBreaks, underline, wikiLinks, read back; the editors before are in ") and "rerender" in done, done
        ((method, path, body),) = wiki.writes
        sent = copy.deepcopy(before)
        sent["markdown"]["config"].update(lineBreaks=False, underline=False, wikiLinks=False)
        assert (method, path, body) == ("PUT", "/_api/sites/site-1", {"editors": sent}), "the whole editors object, only three keys changed"
        (saved,) = backups.iterdir()
        assert saved.stat().st_mode & 0o777 == 0o600 and saved.name in done
        assert json.loads(saved.read_text()) == {"site": "site-1", "saved": saved.name[13:-5], "editors": before}
        wiki.writes.clear()
        assert admin.configure_markdown(wiki) == f"markdown: unchanged ({len(admin.MARKDOWN)} options)" and wiki.writes == []
        # Put back: planned without writing, then the saved editors whole (the current ones saved first), read back.
        wiki.read_only = True
        plan = admin.restore_markdown(wiki, saved, apply=False)
        assert plan == f"markdown: would put back the editors of {saved} (they differ first at editors.markdown.config.lineBreaks)", plan
        assert wiki.writes == [] and len(list(backups.iterdir())) == 1
        wiki.read_only = False
        assert admin.restore_markdown(wiki, saved).startswith(f"markdown: put back the editors of {saved}, read back")
        assert wiki.site_settings["editors"] == before and len(list(backups.iterdir())) == 2
        assert admin.restore_markdown(wiki, saved) == f"markdown: the site's editors already are those of {saved}"
        other = backups / "wiki-editors-other.json"
        other.write_text(json.dumps({"site": "site-2", "editors": before}))
        elsewhere = Path(backups_dir.name + "-x") / saved.name  # a sibling folder whose name starts like the copies folder
        elsewhere.parent.mkdir()
        elsewhere.write_text(saved.read_text())
        link = backups / "wiki-editors-link.json"
        link.symlink_to(saved)
        renamed = backups / "editors.json"
        renamed.write_text(saved.read_text())
        not_ours = "is not one of the copies in"
        wiki.writes.clear()
        for bad, says in ((other, "holds the editors of site 'site-2'"), (backups / "wiki-editors-none.json", "is not a copy of the site's editors"),
                          (elsewhere, not_ours), (link, not_ours), (renamed, not_ours), (backups / ".." / backups.name / renamed.name, not_ours)):
            try:
                admin.restore_markdown(wiki, bad)
                raise AssertionError(f"{bad} must be refused")
            except admin.Stop as stop:
                assert says in str(stop), (bad, stop)
        assert wiki.writes == [], "a refused file sends nothing"
        for made in (other, link, renamed, elsewhere):
            made.unlink()
        elsewhere.parent.rmdir()
        # A site whose editors are absent, or hold no markdown.config: stop, nothing sent, no copy written.
        copies = sorted(backups.iterdir())
        for shape in (None, {}, {"asciidoc": {"config": {}}}, {"markdown": {"isActive": True}}, {"markdown": {"config": {}}},
                      {"markdown": {"config": "x"}}):
            bare = FakeWiki()
            if shape is None:
                del bare.site_settings["editors"]
            else:
                bare.site_settings["editors"] = shape
            for apply in (False, True):
                try:
                    admin.configure_markdown(bare, apply=apply)
                    raise AssertionError(f"editors {shape!r} must stop")
                except admin.Stop as stop:
                    assert "no editors.markdown.config" in str(stop) and "nothing sent" in str(stop), stop
            assert bare.writes == [] and sorted(backups.iterdir()) == copies, shape
        # A PUT the wiki refuses: the error names the copy written before it.
        refusing = FakeWiki()
        original_send = refusing.send

        def refuse(method, path, body=None, expect=(200,)):
            if method == "PUT" and path == "/_api/sites/site-1":
                raise admin.Stop(f"{method} {path}: HTTP 400 Bad Request")
            return original_send(method, path, body, expect)
        refusing.send = refuse
        held = set(backups.iterdir())  # the copy of this call is the one file it adds: two copies can share an mtime
        try:
            admin.configure_markdown(refusing)
            raise AssertionError("a refused update must fail")
        except admin.Stop as stop:
            (newest,) = set(backups.iterdir()) - held
            assert "the update was refused" in str(stop) and "HTTP 400" in str(stop) and str(newest) in str(stop), stop

        def server(wiki, keep):
            """A wiki whose PUT /_api/sites/{id} replaces each top-level key it is given (no merge), then `keep` edits it."""
            original = wiki.send

            def send(method, path, body=None, expect=(200,)):
                if method == "PUT" and path == "/_api/sites/site-1":
                    wiki.writes.append((method, path, copy.deepcopy(body)))
                    wiki.site_settings.update(copy.deepcopy(body))
                    keep(wiki.site_settings)
                    return {"ok": True}
                return original(method, path, body, expect)
            wiki.send = send
            return wiki

        # A server that replaces `editors` instead of merging loses nothing: the whole object is what is sent.
        wiki = server(FakeWiki(), lambda site: None)
        admin.configure_markdown(wiki)
        assert wiki.site_settings["editors"]["asciidoc"] == before["asciidoc"] and wiki.site_settings["editors"]["markdown"]["isActive"]
        assert {k: v for k, v in wiki.site_settings["editors"]["markdown"]["config"].items() if k not in admin.MARKDOWN} == {
            k: v for k, v in before["markdown"]["config"].items() if k not in admin.MARKDOWN}
        # One that drops a key fails the read-back, names the key, and says where the editors before are.
        wiki = server(FakeWiki(), lambda site: site["editors"]["markdown"]["config"].pop("quotes"))
        held = set(backups.iterdir())
        try:
            admin.configure_markdown(wiki)
            raise AssertionError("a key the wiki did not keep must fail the read-back")
        except admin.Stop as stop:
            (newest,) = set(backups.iterdir()) - held
            assert "first at editors.markdown.config.quotes" in str(stop) and f"markdown --restore {newest} --apply" in str(stop), stop
        # And one that drops another editor than Markdown's fails as well: the whole object is compared.
        wiki = server(FakeWiki(), lambda site: site["editors"].pop("asciidoc"))
        try:
            admin.configure_markdown(wiki)
            raise AssertionError("an editor the wiki did not keep must fail the read-back")
        except admin.Stop as stop:
            assert "first at editors.asciidoc" in str(stop), stop
        # The first differing key, in sorted order, at any depth.
        assert admin.first_change({"a": {"b": 1, "c": 2}}, {"a": {"b": 1, "c": 3}}) == "editors.a.c"
        assert admin.first_change({"a": 1}, {"a": 1, "b": 2}) == "editors.b" and admin.first_change({"a": [1]}, {"a": [1]}) is None
    backups_dir.cleanup()
    # status names the jobs the wiki runs (the render queue's drain among them): the re-render is done when none runs.
    wiki = RenderedWiki({"home": {"title": "Home", "content": "x", "render": "<p>x</p>"}})
    wiki.active = 2
    wiki.target["isEnabled"] = True
    original = wiki.send
    answers = {"/_api/sites/site-1/storage/status": {"targets": [{"id": "git-1", "state": {"status": "ok"}}]},
               "/_api/system/metrics": {"isEnabled": True, "path": "/metrics"}}
    wiki.send = lambda m, p, b=None, e=(200,): answers[p] if p in answers else original(m, p, b, e)
    with mock.patch.object(admin, "exported", lambda: None):
        assert "\njobs running: 2\n" in admin.status(wiki)
    # rerender: the export's pages by default (a hand-made page is not ours), every page of the tree with --all (paged);
    # it names the status a refusal had and stops there, saying how many were queued.
    tree_dir = tempfile.TemporaryDirectory(prefix="wiki-rerender-")
    tree = Path(tree_dir.name)
    for name in ("README.md", "docs.md", "docs/a.md", "docs/b.md", "docs/new.md"):
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_text("x\n")
    with mock.patch.object(admin, "TREE_LIMIT", 2):
        wiki = RenderedWiki({p: {"title": p, "content": "x", "render": "<p>x</p>"} for p in ("home", "docs", "docs/a", "docs/b", "docs/c")})
        wiki.read_only = True
        assert admin.rerender(wiki, apply=False, tree=tree) == \
            "rerender: would queue 4 page(s) of the export (1 not in the wiki: run `make wiki-sync` first)" and wiki.queued == []
        assert admin.rerender(wiki, apply=False, every=True) == "rerender: would queue 5 page(s) of the wiki" and wiki.queued == []
        wiki.read_only = False
        assert admin.rerender(wiki, tree=tree).startswith("rerender: 4 page(s) of the export")
        assert wiki.queued == ["id-docs", "id-docs/a", "id-docs/b", "id-home"], "only the export's pages"
        wiki.queued.clear()
        assert admin.rerender(wiki, every=True).startswith("rerender: 5 page(s) of the wiki queued")
        assert wiki.queued == ["id-docs", "id-docs/a", "id-docs/b", "id-docs/c", "id-home"]
        # The page read back is the one asked for (as verify checks): another path is not queued, counted as absent.
        wiki.queued.clear()
        straight = wiki.send

        def misdirect(method, path, body=None, expect=(200,)):
            answer = straight(method, path, body, expect)
            if method == "GET" and isinstance(answer, dict) and answer.get("path") == "docs/b":
                answer = {**answer, "path": "docs/elsewhere"}
            return answer
        wiki.send = misdirect
        assert admin.rerender(wiki, tree=tree).startswith("rerender: 3 page(s) of the export (2 not in the wiki")
        assert "id-docs/b" not in wiki.queued and len(wiki.queued) == 3
        wiki.send = straight
        for status, message, says in ((503, "Rendering needs the Puppeteer extension", "Rerender All Pages"),
                                      (429, "Too Many Requests", "rate limit"), (401, "Unauthorized", "session was refused")):
            wiki.queued.clear()
            wiki.render_refused = (status, message, 2)
            try:
                admin.rerender(wiki, tree=tree)
                raise AssertionError(f"HTTP {status} must stop the run")
            except admin.Stop as stop:
                assert f"2 of 4 page(s) queued, then POST" in str(stop) and f"HTTP {status}" in str(stop) and says in str(stop), stop
                assert status == 503 or "Puppeteer" not in str(stop), "only a 503 is blamed on Puppeteer"
    tree_dir.cleanup()
    for options, valid in ((["--apply"], True), (["--restore", "f.json"], True), (["--restore", "f.json", "--apply"], True),
                           (["--restore"], False), (["--restore", "--apply"], False), (["--all"], False)):
        assert bool(admin.markdown_options(options)) == valid, options
    for options, valid in ((["--apply"], True), (["--all", "--apply"], True), (["--tree", "d"], True), (["--tree", "d", "--apply"], True),
                           (["--tree", "d", "--all"], False), (["--tree"], False), (["--apply", "--apply"], False), (["--json"], False)):
        assert bool(admin.rerender_options(options)) == valid, options
    text = (ROOT / "scripts/wiki-admin.py").read_text()
    assert "configure_theme, configure_markdown, pull):" in text, "configure sets the options before the pull"
    with mock.patch.dict(os.environ, {"WIKI_ADMIN_PASSWORD": ""}), contextlib.redirect_stderr(io.StringIO()):
        assert admin.main(["markdown", "--force"]) == 2 and admin.main(["rerender", "--json"]) == 2
    for target, flag in (("wiki-markdown-apply", "WIKI_MARKDOWN_APPROVED"), ("wiki-rerender-apply", "WIKI_RERENDER_APPROVED")):
        assert f'test "$({flag})" = yes' in recipe(target) and "--apply" in recipe(target), target
    assert "--apply" not in recipe("wiki-markdown") and "--apply" not in recipe("wiki-rerender") and "APPROVED" not in recipe("wiki-rerender")
    assert '--restore "$(WIKI_MARKDOWN_BACKUP)" $(if $(filter yes,$(WIKI_MARKDOWN_APPROVED)),--apply)' in recipe("wiki-markdown-restore")


def documentation_maps():
    """docs/home.md and docs/hubs say what the repository says, and every block they hold is generated."""
    hubs = sorted((ROOT / "docs/hubs").glob("*.md"))
    assert len(hubs) >= 10 and (ROOT / "docs/home.md").exists()
    orders = []
    for path in maps.pages():
        text = path.read_text()
        assert maps.render(path) == text, f"{path.relative_to(ROOT)}: run `make docs-maps` and commit the result"
        assert text.count(":start -->") == text.count(":end -->") == len(maps.BLOCK.findall(text)), f"{path.name}: a block is not closed"
        if path in hubs:
            orders.append(maps.meta(path.relative_to(ROOT))["nav_order"])
    assert len(set(orders)) == len(orders) == len(hubs), "each map has its own place in the sidebar"
    # What the blocks are built from: a few facts that must hold whatever the repository says today.
    home = (ROOT / "docs/home.md").read_text()
    assert all(f"](hubs/{hub.name})" in home for hub in hubs), "Home lists every map"
    apps = {app["name"]: app for app in maps.applications()}
    assert set(apps) == {p.stem for p in (ROOT / "services/argocd/apps").glob("*.yaml")}
    assert apps["wiki"]["sites"] == [HOST] and apps["wiki"]["database"] and apps["wiki"]["namespace"] == "wiki"
    assert apps["ingress"]["sites"] == [], "the routes to machines outside k3s are not sites of the ingress"
    assert maps.blueprints()[HOST] == "Authentik (OpenID Connect)"
    assert maps.secret_paths()["wiki-deploy"] == ["/wiki", "/postgresql"]
    assert maps.secret_paths()["observability-deploy"] == ["/truenas"], "paths named in a sentence count too"
    assert "/switch" in maps.secret_paths()["observability-agents"], "a command on its own comment line counts"
    assert maps.cell("a | b\n c") == "a \\| b c" and maps.table(["A"], [("x",)]) == "| A |\n|---|\n| x |"
    diagram = maps.view_infrastructure_diagram("docs/home.md")
    assert diagram.startswith("```mermaid\nflowchart TB\n") and diagram.endswith("\n```") and 'subgraph pve_core["pve-core' in diagram
    names = maps.view_names("docs/hubs/network-map.md")
    assert f"| `{HOST}` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/wiki/access.yaml`](../../services/wiki/access.yaml) |" in names
    roots = maps.view_roots("docs/hubs/deployment-map.md")
    assert "`make k3s-cluster-apply`" in roots and "`make k3s-install`" not in roots, "the root's own targets, not the retired lab's"
    for name, view in maps.VIEWS.items():  # nothing of a private file or a secret can reach a map
        assert "terraform.tfvars" not in view("docs/hubs/x.md") and ".local/" not in view("docs/hubs/x.md"), name


def forgejo_wiki_retired():
    """One exporter (audit A3-03, A3-04; ADR-029): no workflow publishes the Forgejo built-in wiki, and the vendored
    harness's publication, were a step taken back from its template, would get no token: it could neither push nor
    switch the built-in wiki back on through the API (bootstrap_wiki), which would undo the external Wiki tab."""
    from harness import cli, wiki as harness_wiki

    config = yaml.safe_load((ROOT / "harness.yaml").read_text())
    token_env = config["wiki"]["token_env"]
    template = (ROOT / "tools/agent-harness/harness/assets/workflows/harness-wiki-publish.yml").read_text()
    assert "HARNESS_WIKI_TOKEN" in template and token_env != "HARNESS_WIKI_TOKEN", "the template's variable is not the one read"
    assert not (ROOT / "scripts/forgejo-wiki.py").exists() and "forgejo-wiki" not in (ROOT / "Makefile").read_text()
    def strings(node):  # what a workflow runs and sets: its keys and values, not its comments
        if isinstance(node, dict):
            return [str(k) for k in node] + [v for value in node.values() for v in strings(value)]
        return [v for item in node for v in strings(item)] if isinstance(node, list) else [str(node)]

    for path in sorted((ROOT / ".forgejo/workflows").glob("*.y*ml")):
        text = "\n".join(strings(yaml.safe_load(path.read_text())))
        for forbidden in ("publish-wiki", "forgejo-wiki", ".wiki.git", "HARNESS_WIKI", token_env, "wiki.publish", "bootstrap_wiki",
                          "has_wiki"):
            assert forbidden not in text, f"{path.name}: {forbidden!r}: the Forgejo built-in wiki is no longer published"
        # keys and values are separate strings: an environment variable named exactly WIKI_TOKEN is a whole one
        assert "WIKI_TOKEN" not in text.split("\n"), f"{path.name}: sets WIKI_TOKEN"
    for path in [ROOT / "Makefile", *sorted((ROOT / "scripts").glob("*"))]:
        if path.is_file():
            assert token_env not in path.read_text(), f"{path.name} sets the retired publication's token"
    # What the harness does with that configuration, run through its own command with the template's environment.
    calls = []
    with mock.patch.object(harness_wiki, "publish", lambda config, **kwargs: calls.append(kwargs) or harness_wiki.PublishResult(remote="x")), \
            mock.patch.dict(os.environ, {"HARNESS_WIKI_TOKEN": "synthetic-job-token", "HARNESS_WIKI_REMOTE": "https://forge.test/o/r.wiki.git"}), \
            mock.patch("builtins.print"):
        args = type("Args", (), {"root": str(ROOT), "token_file": None, "token_env": None, "remote": None, "dry_run": False,
                                 "no_bootstrap": False, "message": None})()
        cli.cmd_docs_publish_wiki(args)
    assert calls and calls[0]["token"] is None, "the template's token never reaches the harness's publication"
    source = (ROOT / "tools/agent-harness/harness/wiki.py").read_text()
    assert "if not (bootstrap and token):" in source, "the vendored harness bootstraps (PATCH has_wiki) only with a token"
    # The document checks still run before the export's token is in the environment, and never on a pull request.
    workflow = (ROOT / ".forgejo/workflows/harness-wiki-publish.yml").read_text()
    assert "docs-maps.py --check" in workflow and workflow.index("docs-maps.py --check") < workflow.index("WIKI_EXPORT_TOKEN")
    assert "pull_request" not in yaml.safe_load(workflow).get(True, {}), "never on a pull request"
    assert "scripts/docs-maps.py" in recipe("netbox-docs") and "--check" in recipe("docs-maps-check")


def live_order():
    """The live checklists keep the order the change needs (review of TASK-111): the Plane descriptions written before
    it change once, so plane-sync is planned and applied, then the final Plane export, then a plan with 0 operations,
    before the OpenProject migration's plan reads its report."""
    guide = (ROOT / "docs/guides/wiki.md").read_text().split("## Live checklist: one exporter and the Wiki tabs (TASK-111)", 1)[1]
    guide = guide.split("\n## ", 1)[0]
    steps = ["f/plane/reconcile_every_15min` is still disabled", "make plane-sync-plan", "make plane-sync-apply PLANE_SYNC_APPROVED=yes",
             "the final `make plane-export`", "`0 operation(s), 0 drift`", "Only then the OpenProject"]
    places = [guide.find(step) for step in steps]
    assert -1 not in places and places == sorted(places), list(zip(steps, places))
    assert "PLANE_SYNC_LOCAL" not in guide, "the apply checks the schedule itself"
    # doku-plane's guarded mode reports a `restored` drift for items another account updated last: expected here
    assert '.kind != "restored" or .fields != ["description"]' in guide and "**Not expected, stop and look:**" in guide
    # the deployed freshness script calls the exporter's removed --freshness: its push is the step after the export
    assert guide.find("1. **Export.**") < guide.find("2. **Freshness check, right after the merge.**") < guide.find("3. **Plane descriptions.**")
    assert "AutomationJobFailing" in guide
    migration = (ROOT / "docs/guides/openproject-migration.md").read_text().split("## The real run", 1)[1]
    steps = ["(a) check that the Windmill schedule `f/plane/reconcile_every_15min` is still disabled", "(b) `make plane-sync-plan`",
             "(c) `make plane-sync-apply", "(d) `make plane-export` once: that file is the final export",
             "(e) `make plane-sync-plan` shows `0 operation(s), 0 drift`", "2. The order is"]
    places = [migration.find(step) for step in steps]
    assert -1 not in places and places == sorted(places), list(zip(steps, places))
    assert migration.split("2. The order is", 1)[0].count("make plane-export") == 2, "the export is named only in (d) and in the line for later runs"


class RenderedWiki(FakeWiki):
    """The fake with pages: the tree listing (paged) and one page by the hash of its path, as Wiki.js 3.5.0 answers them."""

    def __init__(self, pages):
        super().__init__()
        self.held = pages  # path -> {"title", "content", "render"}
        self.reads = []
        self.active = 0  # jobs the wiki runs (the render queue's drain among them)
        self.left_behind = {}  # folder -> entries: folders an earlier import left, with no page of their own
        self.queued = []  # pages asked to be rendered again

    def folders(self):
        """The folders of the tree: every folder above a held page, and those left behind."""
        found = dict(self.left_behind)
        for p in self.held:
            for depth in range(1, p.count("/") + 1):
                folder = "/".join(p.split("/")[:depth])
                found[folder] = sum(1 for q in self.held if posixpath.dirname(q) == folder) + sum(
                    1 for f in found if posixpath.dirname(f) == folder)
        return found

    def send(self, method, path, body=None, expect=(200,)):
        if method == "GET" and path == "/_api/system/info":
            return {"pagesTotal": len(self.held), "activeWorkers": self.active}
        if method == "GET" and path.startswith("/_api/sites/site-1/tree?"):
            query = dict(part.split("=", 1) for part in path.split("?", 1)[1].split("&"))
            assert query["types"] in ("page", "folder") and int(query["depth"]) == admin.TREE_DEPTH
            if query["types"] == "page":
                items = [{"id": f"id-{p}", "type": "page", "folderPath": posixpath.dirname(p), "fileName": posixpath.basename(p),
                          "title": page["title"]} for p, page in sorted(self.held.items())]
            else:
                items = [{"id": f"folder-{f}", "type": "folder", "folderPath": posixpath.dirname(f), "fileName": posixpath.basename(f),
                          "childrenCount": n} for f, n in sorted(self.folders().items())]
            start = int(query["offset"])
            self.reads.append("tree" if query["types"] == "page" else "folders")
            return items[start:start + int(query["limit"])]
        rendered = re.fullmatch(r"/_api/sites/site-1/pages/(id-.+)/render", path)  # the fake's ids hold the path
        if method == "POST" and rendered:
            # 202: the page joins the render queue (api/pages.ts, RE-RENDER PAGE); 503 without the Puppeteer extension.
            refused = getattr(self, "render_refused", None)  # (status, message) the route answers instead
            if refused and len(self.queued) >= refused[2]:
                raise admin.Stop(f"{method} {path}: HTTP {refused[0]} {refused[1]}")
            assert 202 in expect
            self.queued.append(rendered.group(1))
            return {"ok": True, "message": "Page queued for rendering."}
        if method == "GET" and path.startswith("/_api/sites/site-1/pages/"):
            hashed, query = path[len("/_api/sites/site-1/pages/"):].split("?", 1)
            assert "withContent=true" in query.split("&") and 404 in expect
            for p, page in self.held.items():
                if admin.path_hash(p) == hashed:
                    self.reads.append(p)
                    return {"id": f"id-{p}", "path": p, "hash": hashed, **page}
            return {"statusCode": 404, "message": "Page not found"}
        return super().send(method, path, body, expect)


CLEAN_SOURCE = "## Section\n\n| A | B |\n|---|---|\n| `x` | [y](/docs/a) |\n\n```sh\nmake wiki-verify\n```\n\n```mermaid\nflowchart TB\n```"
CLEAN_RENDER = ('<h2 id="section">Section</h2><table><thead><tr><th>A</th><th>B</th></tr></thead><tbody><tr><td><code>x</code></td>'
                '<td><a href="/docs/a">y</a></td></tr></tbody></table><pre class="codeblock hljs"><code class="language-sh">make '
                '<span class="hljs-built_in">wiki-verify</span>\n</code></pre><block-diagram><pre class="codeblock-mermaid"><code>'
                'flowchart TB\n</code></pre></block-diagram>')
# path -> (export body, what the wiki holds: (title, stored source, stored render) or None, expected kinds)
VERIFY_CASES = {
    "home": (CLEAN_SOURCE, ("Home", CLEAN_SOURCE, CLEAN_RENDER), set()),
    "docs": ("Index.", ("Docs", "Index.", "<p>Index.</p>"), set()),  # the index page of the folder docs
    # A folder an earlier import left behind, without a page at its path (the live /tasks and /milestones): reported.
    "tasks": (None, None, {"folder-without-page"}),
    "docs/a": ("Text with a [link](/home).", ("A", "Text with a [link](/home).", '<p>Text with a <a href="/home">link</a>.</p>'), set()),
    "docs/table": ("| A | B |\n|---|---|\n| 1 | 2 |", ("Table", "| A | B |\n|---|---|\n| 1 | 2 |", "<p>| A | B |\n|---|---|\n| 1 | 2 |</p>"),
                   {"render", "table-as-text"}),
    "docs/fence": ("```sh\nls\n```", ("Fence", "```sh\nls\n```", "<p>```sh\nls\n```</p>"), {"render", "fence-as-text"}),
    "docs/front": ("Text.", ("Front", "Text.", "<hr><h2>title: Front\ndescription: x\neditor: markdown</h2><p>Text.</p>"),
                   {"render", "frontmatter-as-text"}),
    "docs/mermaid": ("```mermaid\nflowchart TB\n```", ("Mermaid", "```mermaid\nflowchart TB\n```",
                                                      '<pre class="codeblock-mermaid"><code>flowchart TB\n</code></pre>'), {"mermaid-not-drawn"}),
    "docs/links": ("[old](../gone.md) and [here](/docs/a#top)", ("Links", "[old](../gone.md) and [here](/docs/a#top)",
                   '<p><a href="../gone.md">old</a> and <a href="/docs/a#top">here</a></p>'), {"unresolved-link"}),
    "docs/new": ("## New", ("New", "## New", ""), {"not-rendered"}),
    "docs/stale": ("## New", ("Stale", "## New", "<h2>Old</h2>"), {"render"}),
    "docs/unpulled": ("## New", ("Unpulled", "## Old", "<h2>Old</h2>"), {"source"}),
    "docs/renamed": ("Text.", ("Old name", "Text.", "<p>Text.</p>"), {"title"}),
    "docs/missing": ("Text.", None, {"missing"}),
    "docs/extra": (None, ("Extra", "Made in the wiki.", "<p>Made in the wiki.</p>"), {"extra"}),
    # What the export writes now (export.for_the_wiki), as Wiki.js 3.5.0 stores its render: accepted.
    "docs/diagram": (export.for_the_wiki("```mermaid\nflowchart TB\n```"), ("Diagram", None,
                     '<block-diagram>\n<pre class="codeblock-mermaid"><code>flowchart TB\n</code></pre></block-diagram>'), set()),
    "docs/apart": (export.for_the_wiki("| A |\n|---|\n| 1 |\n\n| B |\n|---|\n| 2 |"), ("Apart", None,
                   "<table><thead><tr><th>A</th></tr></thead><tbody><tr><td>1</td></tr></tbody></table>"
                   "<table><thead><tr><th>B</th></tr></thead><tbody><tr><td>2</td></tr></tbody></table>"), set()),
    "docs/piped": (export.for_the_wiki("| A | B |\n|---|---|\n| `text\\|json` | `{a|b}` |"), ("Piped", None,
                   "<table><thead><tr><th>A</th><th>B</th></tr></thead><tbody><tr><td><code>text|json</code></td>"
                   "<td><code>{a|b}</code></td></tr></tbody></table>"), set()),
    # The old forms, as the live run of 2026-12-08 found them: refused.
    "docs/merged": ("| A |\n|---|\n| 1 |\n\n| B |\n|---|\n| 2 |", ("Merged", None,
                    "<table><thead><tr><th>A</th></tr></thead><tbody><tr><td>1</td></tr></tbody><tbody><tr><td>B</td></tr>"
                    "<tr><td>---</td></tr><tr><td>2</td></tr></tbody></table>"), {"render"}),
    # A checklist as markdown-it-task-lists stores it: accepted (TASK-128).
    "docs/checklist": ("- [ ] open [the guide](/docs/a)\n- [x] done", ("Checklist", None,
                       '<ul class="contains-task-list"><li class="task-list-item"><input class="task-list-item-checkbox" disabled="" '
                       'type="checkbox"> open <a href="/docs/a">the guide</a></li><li class="task-list-item"><input '
                       'class="task-list-item-checkbox" checked="" disabled="" type="checkbox"> done</li></ul>'), set()),
    # Text in braces outside code, as markdown-it-mdc's inline props store it (the live finding of 2026-12-08): reported in a
    # paragraph and a list item, where headings, cells, code and links do not show it; code keeps its braces.
    "docs/braces": ("The exporter reports truenas_info{version} only.", ("Braces", None,
                    '<p>The exporter reports <span version="true">truenas_info</span> only.</p>'), {"text-lost"}),
    "docs/braceitem": ("- the metric node_load1{instance=a} reports", ("Braceitem", None,
                       '<ul><li>the metric <span instance="a">node_load1</span> reports</li></ul>'), {"text-lost"}),
    "docs/bracekept": ("Reports `truenas_info{version}`; a {{ b }} c; an escaped \\{x}.\n\n```\na{b}\n```", ("Bracekept", None,
                       "<p>Reports <code>truenas_info{version}</code>; a {{ b }} c; an escaped {x}.</p><pre><code>a{b}\n</code></pre>"), set()),
    # Bare square brackets, as markdown-it-mdc's inline span stores them (the live finding of 2026-12-08): reported; the
    # export's escaped form, rendered with its brackets, is not.
    "docs/bracketlost": ("A claim [verified: source] here.", ("Bracketlost", None,
                         "<p>A claim <span>verified: source</span> here.</p>"), {"brackets-lost"}),
    "docs/bracketkept": (export.for_the_wiki("A claim [verified: source] here, [x](/docs/a) a link."), ("Bracketkept", None,
                         '<p>A claim [verified: source] here, <a href="/docs/a">x</a> a link.</p>'), set()),
    # The export's escaped pair, rendered without its brackets (an escape that failed): reported as such.
    "docs/escapelost": (export.for_the_wiki("A claim [verified: source] here."), ("Escapelost", None,
                        "<p>A claim <span>verified: source</span> here.</p>"), {"escape-not-shown"}),
    # A rendered table whose cell holds code spans apart by escaped pipes (the Renovate report reference): no pipe row.
    "docs/pipecell": ("| A | B |\n|---|---|\n| `logging` \\| `file` \\| `s3` | x |", ("Pipecell", None,
                      "<table><thead><tr><th>A</th><th>B</th></tr></thead><tbody><tr><td><code>logging</code> | "
                      "<code>file</code> | <code>s3</code></td><td>x</td></tr></tbody></table>"), set()),
    # A wrapped paragraph as the site stored it with lineBreaks on (the lead's browser check, 2026-12-08): reported. The
    # breaks a source asks for (two spaces, a backslash, a <br> tag) and a <br> in a table cell are not.
    "docs/softbreak": ("Its one dependency, PyYAML,\ncomes from PyPI.", ("Softbreak", None,
                       "<p>Its one dependency, PyYAML,<br>\ncomes from PyPI.</p>"), {"soft-break"}),
    "docs/hardbreak": ("Asked  \nfor\\\nhere<br>too.\n\n| A |\n|---|\n| a<br>b |\n\n- a  \n  b", ("Hardbreak", None,
                       "<p>Asked<br>\nfor<br>\nhere<br>too.</p><table><thead><tr><th>A</th></tr></thead><tbody><tr><td>a<br>b</td></tr>"
                       "</tbody></table><ul><li>a<br>\nb</li></ul>"), set()),
    # A wrapped list item rendered with a break: reported (this repository wraps list items everywhere).
    "docs/listbreak": ("- a wrapped\n  item", ("Listbreak", None, "<ul><li>a wrapped<br>\nitem</li></ul>"), {"soft-break"}),
    # Two trailing spaces in an indented code block ask for nothing: they cannot hide a paragraph's break.
    "docs/indentbreak": ("Para\nwrapped.\n\n    code  \n    more", ("Indentbreak", None,
                         "<p>Para<br>\nwrapped.</p><pre><code>code  \nmore\n</code></pre>"), {"render", "soft-break"}),  # render: verify reads fenced code only
    # A break a list item asks for that renders as none (before a nested list) does not cancel a paragraph's: counted
    # per kind of container.
    "docs/cancelbreak": ("Para\nwrapped.\n\n- a\\\n  - b", ("Cancelbreak", None,
                         "<p>Para<br>\nwrapped.</p><ul><li>a\\<ul><li>b</li></ul></li></ul>"), {"soft-break"}),
    # A list item inside a blockquote asks for its break as a list item: nothing to report.
    "docs/quotebreak": ("> - a  \n>   b", ("Quotebreak", None, "<blockquote><ul><li>a<br>\nb</li></ul></blockquote>"), set()),
    # A <br> in a table row without outer pipes is the table's, not a paragraph's: it cannot hide one.
    "docs/pipelessbreak": ("A | B\n--- | ---\na<br>b | c\n\nPara\nwrapped.", ("Pipelessbreak", None,
                           "<table><thead><tr><th>A</th><th>B</th></tr></thead><tbody><tr><td>a<br>b</td><td>c</td></tr></tbody></table>"
                           "<p>Para<br>\nwrapped.</p>"), {"render", "soft-break"}),  # render: verify reads piped tables only
    # `* * *`, `- - -` and `___` are rules, not list items: the paragraphs after them ask for their breaks as paragraphs.
    "docs/rulebreak": ("* * *\nOne  \ntwo.\n\n- - -\nThree  \nfour.\n\n___\nFive  \nsix.", ("Rulebreak", None,
                       "<hr><p>One<br>\ntwo.</p><hr><p>Three<br>\nfour.</p><hr><p>Five<br>\nsix.</p>"), set()),
    "docs/rawblock": (export.for_the_wiki("```mermaid\nflowchart TB\n```"), ("Rawblock", None,
                      '<p>::block-diagram</p><pre class="codeblock-mermaid"><code>flowchart TB\n</code></pre><p>::</p>'), {"mermaid-not-drawn"}),
}


def verify_tree(directory, cases, count=None):
    """An exported tree of these pages, written as the export writes a page (front matter, then the title as heading)."""
    pages = 0
    for path, (body, _, _) in cases.items():
        if body is None:
            continue
        title = "Home" if path == "home" else posixpath.basename(path).capitalize()
        file = Path(directory) / ("README.md" if path == "home" else f"{path}.md")
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(export.front_matter(title, "", [], {}) + f"# {title}\n\n{body}\n")
        pages += 1
    manifest = {"pages": pages if count is None else count, "repositories": [{"repository": export.REPOSITORY, "commit": "c" * 40}]}
    (Path(directory) / export.MANIFEST).write_text(json.dumps(manifest))


def verify_command():
    """`wiki-admin.py verify` (TASK-111) against the fake: a clean tree, each kind of difference, and only reads."""
    for path, hashed in (("home", "1867eaf483ceab"), ("docs/guides/wiki", "fbe273487ef14"), ("é𝄞/ü", "ea355f2115e84")):
        assert admin.path_hash(path) == hashed, path  # the values of Wiki.js's own generatePathHash, run in Node
    # A table as the export means it: a pipe escaped or in a code span stays in its cell; short rows are padded.
    assert admin.table_cells("| `a|b` | c\\|d | e |") == [" `a|b` ", " c\\|d ", " e "]
    assert admin.markdown_items("| A | B |\n|---|---|\n| 1 |\n\n| C |\n|---|\n| --- |")["cells"] == ["A", "B", "1", "", "C", "---"]
    held = lambda cases: {p: dict(zip(("title", "content", "render"), (w[0], b if w[1] is None else w[1], w[2])))  # noqa: E731
                          for p, (b, w, _) in cases.items() if w}
    with mock.patch.object(admin, "TREE_LIMIT", 2), tempfile.TemporaryDirectory(prefix="wiki-verify-test-") as directory:
        clean = {p: VERIFY_CASES[p] for p in ("home", "docs", "docs/a")}
        verify_tree(Path(directory) / "clean", clean)
        wiki = RenderedWiki(held(clean))
        summary, differences = admin.verify(wiki, Path(directory) / "clean")
        assert differences == [] and "3 pages, the wiki lists 3" in summary and "no difference" in summary, (summary, differences)
        assert "not a browser view" in summary and wiki.writes == []

        verify_tree(Path(directory) / "all", VERIFY_CASES)
        wiki = RenderedWiki(held(VERIFY_CASES))
        wiki.left_behind = {p: 0 for p, (b, w, _) in VERIFY_CASES.items() if b is None and w is None}
        summary, differences = admin.verify(wiki, Path(directory) / "all")
        found = {}
        for path, kind, _ in differences:
            found.setdefault(path, set()).add(kind)
        assert found == {p: kinds for p, (_, _, kinds) in VERIFY_CASES.items() if kinds}, found
        assert set(admin.KINDS) - {"manifest"} == {k for _, _, kinds in VERIFY_CASES.values() for k in kinds}, "every kind has its case"
        assert dict((p, d) for p, k, d in differences if k == "unresolved-link") == {"docs/links": ["gone"]}
        assert wiki.writes == [] and wiki.reads.count("tree") == 18, "only reads; the tree is paged until a short answer"
        assert wiki.reads.count("folders") == 2, "the folders too: 2 folders in pages of 2, then the short answer"
        with contextlib.redirect_stdout(io.StringIO()) as out, mock.patch.object(admin, "VERIFY_REPORT", Path(directory) / ".local/v.json"):
            assert admin.run_verify(wiki, ["--tree", str(Path(directory) / "all"), "--json"]) == 1
        lines = out.getvalue().splitlines()
        assert lines[0] == summary and "23 page(s) differ" in lines[0] and lines[1] == "docs/missing\tmissing", lines[:2]
        assert "docs/extra\textra" in lines and "docs/table\ttable-as-text" in lines
        report = json.loads((Path(directory) / ".local/v.json").read_text())
        assert {d["kind"] for d in report["differences"]} == set(admin.KINDS) - {"manifest"}
        lost = next(d["detail"] for d in report["differences"] if d["path"] == "docs/braces" and d["kind"] == "text-lost")
        heading = export.front_matter("Braces", "", [], {}).count("\n") + 1  # the line of `# Braces` in the export file
        assert lost == [{"line": heading + 2, "text": "{version}"}], ("the export file's line", lost)
        # Bounded: a second copy of the text that survives elsewhere counts once, so one of the two is still reported.
        twice = admin.lost_braces("a{b}\n\nand {b} shown", admin.Render("<p>a</p><p>and {b} shown</p>"), 4)
        assert twice == [{"line": 7, "text": "{b}"}], twice
        assert admin.source_offset("---\nt: x\n---\n\n# T\n\nbody", "body") == 6
        assert "another copy of it elsewhere hides a loss" in admin.KINDS["text-lost"]
        lost = next(d["detail"] for d in report["differences"] if d["path"] == "docs/bracketlost" and d["kind"] == "brackets-lost")
        heading = export.front_matter("Bracketlost", "", [], {}).count("\n") + 1
        assert lost == [{"line": heading + 2, "text": "[verified: source]"}], ("the export file's line", lost)
        render = admin.Render("<p>a <span>b</span> and [b] c, <span><em>d</em></span></p>")
        assert admin.lost_brackets("a [b] and [b] c, [*d*]", render) == [{"line": 1, "text": "[b]"}], "counted; Markdown inside hides"
        assert admin.lost_brackets("a \\[b\\] c", admin.Render("<p>a [b] c</p>")) == []
        assert "Markdown inside the brackets hides a loss" in admin.KINDS["brackets-lost"]
        assert "never an escaped one" in admin.KINDS["brackets-lost"] and "escape" not in admin.KINDS["brackets-lost"].split("(")[0]
        # The verifier's rule on the line that only looks like a definition (wiki-js-3-5 reference, line 77): both lost.
        source = "- item text\n" + LINE_77 + "\n\nLater [unverified] here."
        render = admin.Render("<ul><li>item text <span>unverified</span>: check it under Administration → Navigation.</li></ul>"
                              "<p>Later <span>unverified</span> here.</p>")
        assert admin.lost_brackets(source, render) == [{"line": 2, "text": "[unverified]"}, {"line": 4, "text": "[unverified]"}]
        escaped = export.for_the_wiki("a [b] c and [b] d")
        assert admin.unshown_escapes(escaped, admin.Render("<p>a [b] c and [b] d</p>")) == []
        assert admin.unshown_escapes(escaped, admin.Render("<p>a [b] c and <span>b</span> d</p>"), 3) == [{"line": 4, "text": "[b]"}]
        # A pair holding Markdown is never found as text: silent, shown or lost, as KINDS says (never a false report).
        marked = export.for_the_wiki("a [*b*] c")
        assert marked == "a \\[*b*\\] c"
        assert admin.unshown_escapes(marked, admin.Render("<p>a [<em>b</em>] c</p>")) == []
        assert admin.unshown_escapes(marked, admin.Render("<p>a <span><em>b</em></span> c</p>")) == []
        assert "Markdown inside the brackets hides a loss" in admin.KINDS["brackets-lost"] and "Markdown inside the pair" in admin.KINDS["escape-not-shown"]
        stale = next(d["detail"] for d in report["differences"] if d["path"] == "docs/stale")
        assert stale == {"headings": {"export": 1, "wiki": 1, "at": 0, "export_item": "New", "wiki_item": "Old"}}, stale

        assert "may still be queued" not in summary
        wiki.active = 1
        assert admin.verify(wiki, Path(directory) / "all")[0].endswith("1 wiki job(s) running, renders may still be queued: run again when none runs")
        wiki = RenderedWiki(held(clean))
        wiki.active = 1
        assert "queued" not in admin.verify(wiki, Path(directory) / "clean")[0], "said only when a render differs"

        verify_tree(Path(directory) / "count", clean, count=4)
        assert admin.verify(RenderedWiki(held(clean)), Path(directory) / "count")[1] == [(".wiki-export.json", "manifest", {"manifest": 4, "files": 3})]
    # Read-only: once verify has begun, anything but a GET is refused before it reaches the wiki.
    wiki.writes.clear()
    for method in ("PUT", "POST", "DELETE", "PATCH"):
        try:
            wiki.call(method, "/_api/sites/site-1", {})
            raise AssertionError(f"{method} sent")
        except admin.Stop as stop:
            assert "refused, this command only reads" in str(stop)
    assert wiki.writes == []
    source = (ROOT / "scripts/wiki-admin.py").read_text()
    body = source[source.index("# ── verify (TASK-111)"):source.index("\ndef main(")]
    assert not re.search(r'"(PUT|POST|DELETE|PATCH)"', body), "verify's code sends only GET"
    assert 'credential.helper=' in body and 'startswith(("WIKI_", "SSO_"))' in body, "the branch is read anonymously; the clone never sees the password"
    with mock.patch.dict(os.environ, {"WIKI_ADMIN_PASSWORD": ""}), contextlib.redirect_stderr(io.StringIO()):
        assert admin.main(["verify", "--tree"]) == 2 and admin.main(["verify", "--password", "x"]) == 2 and admin.main(["status", "--json"]) == 2
    make = recipe("wiki-verify")
    assert "wiki-admin.py verify" in make and "APPROVED" not in make and "WIKI_ADMIN_PASSWORD" not in make, "a read; the password from the environment"


def wiki_forms():
    """export.for_the_wiki (TASK-111): the forms Wiki.js 3.5.0 renders as meant, and nothing else changed."""
    form = export.for_the_wiki
    assert form("a\n\n```mermaid\nflowchart TB\n  a --> b\n```\n\nb") == "a\n\n::block-diagram\n```mermaid\nflowchart TB\n  a --> b\n```\n::\n\nb"
    assert form("```` mermaid {title=\"x\"}\nx\n```\n````") == "::block-diagram\n```` mermaid {title=\"x\"}\nx\n```\n````\n::", "info string and fence kept"
    for kept in ("````md\n```mermaid\nx\n```\n````", "  ```mermaid\n  x\n  ```", "```mermaid\nx", "```sh\n| a |\n\n| b |\n```",
                 "```sh\n| `a|b` |\n```", "| A |\n|---|\n| 1 |\n\ntext\n\n| B |\n|---|\n| 2 |", "| `a` | b \\| c |"):
        assert form(kept) == kept, kept  # inside a fence, indented (a list's), left open; tables apart; no pipe in code
    assert form("| A |\n|---|\n| 1 |\n\n| B |\n|---|\n| 2 |") == "| A |\n|---|\n| 1 |\n\n[//]: # (end of table)\n\n| B |\n|---|\n| 2 |"
    assert form("| A |\n|---|\n| 1 |\n\n\n\n| B |") == "| A |\n|---|\n| 1 |\n\n[//]: # (end of table)\n\n| B |", "blank lines collapse"
    assert form("| `text\\|json` | ``a|b`` | `x` |") == "| <code>text&#124;json</code> | <code>a&#124;b</code> | `x` |"
    assert form("| `{a_b|[c]*}` and `|` and `x_y` |") == "| <code>&#123;a&#95;b&#124;&#91;c&#93;&#42;&#125;</code> and <code>&#124;</code> and `x_y` |", \
        "punctuation as references: inside an HTML element the text is still Markdown and MDC"
    assert "for_the_wiki" in (ROOT / "scripts/wiki-export.py").read_text().split("def build(", 1)[1], "applied to every page of the tree"
    # Checklists (TASK-128): written as GFM task lists, which the wiki's markdown-it-task-lists renders; neither the
    # link rewrite nor the wiki forms touch the box, a link in an item is rewritten like any other.
    checklist = "- [ ] open [the guide](b.md)\n- [x] done"
    assert form(checklist) == checklist
    assert export.rewrite_links(checklist, "docs/a.md", {"docs/b.md": "docs/b"}, set()) == "- [ ] open [the guide](/docs/b)\n- [x] done"
    # Images and assets (TASK-128): the export writes pages only and the wiki's Git target takes pages only
    # (wiki-admin.py GIT_CONTENT), so an image would have no asset. No published document has one: the image is left
    # as written and export_as_verify_reads refuses it, so the first document with an image decides how its asset is
    # published, in the same change.
    image = "![diagram](img/flow.png) and [a link](b.md)"
    assert admin.GIT_CONTENT == ["pages"]
    assert export.rewrite_links(image, "docs/a.md", {"docs/b.md": "docs/b"}, set()) == "![diagram](img/flow.png) and [a link](/docs/b)"
    assert form(image) == image
    with tempfile.TemporaryDirectory(prefix="wiki-image-test-") as directory:
        verify_tree(directory, {"docs/pictured": (image, None, set())})
        try:
            export_as_verify_reads(directory, ["docs/pictured.md", export.MANIFEST])
            raise AssertionError("an exported image was not refused")
        except AssertionError as refused:
            assert "an image, admonition or block" in str(refused), refused


# docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics.md line 77 (export of a78a0e75): a list
# item's continuation that only looks like a reference definition.
LINE_77 = "  [unverified]: check it under Administration → Navigation."


def bracket_rule():
    """A bare pair of square brackets (markdown-it-mdc's inline span takes it from the wiki's render, Wiki.js 3.8.1 lets
    footnotes, task markers and defined shortcut references go): the export writes it escaped, and nothing else."""
    form = export.for_the_wiki
    converted = {
        "paragraph": ("A claim [verified: source] here.", "A claim \\[verified: source\\] here."),
        "line start": ("[inferred] at the start", "\\[inferred\\] at the start"),
        "after a code span": ("`a` then [x] b", "`a` then \\[x\\] b"),
        "heading": ("## Heading [unverified live]", "## Heading \\[unverified live\\]"),
        "table cells": ("| A | B |\n|---|---|\n| [x] | `a\\|b` [y] |", "| A | B |\n|---|---|\n| \\[x\\] | <code>a&#124;b</code> \\[y\\] |"),
        "list item": ("- an item [z]", "- an item \\[z\\]"),
        "blockquote": ("> quoted [q]", "> quoted \\[q\\]"),
        "reference without definition": ("[missing] has none", "\\[missing\\] has none"),
        # escaping [missing] leaves [a] followed by a backslash: a span of its own, so it is escaped too
        "full reference without definition": ("[a][missing]", "\\[a\\]\\[missing\\]"),
        "nested": ("nested [a [b] c] pair", "nested \\[a \\[b\\] c\\] pair"),
        "empty and stuck": ("list[str] and []", "list\\[str\\] and \\[\\]"),
        "unclosed": ("an unclosed [ bracket", "an unclosed \\[ bracket"),
        "in a link's text": ("[see [x]](/docs/a)", "[see \\[x\\]](/docs/a)"),
        "a footnote's text": ("a[^1]\n\n[^1]: note [n]", "a[^1]\n\n[^1]: note \\[n\\]"),
        "over two lines": ("a [b\nc] d", "a \\[b\nc\\] d"),
        "after a task marker": ("- [x] done [z]", "- [x] done \\[z\\]"),
        "after an HTML code element": ("<code>&#91;x&#93;</code> [after]", "<code>&#91;x&#93;</code> \\[after\\]"),
        # A definition only where markdown-it reads one: not inside an open paragraph, nothing after the destination.
        "a continuation that looks like a definition": ("- item text\n" + LINE_77 + "\n\nLater [unverified] here.",
                                                        "- item text\n  \\[unverified\\]: check it under Administration → "
                                                        "Navigation.\n\nLater \\[unverified\\] here."),
        "text after the destination": ("[r]: /docs/a trailing text\n\n[r] here", "\\[r\\]: /docs/a trailing text\n\n\\[r\\] here"),
        "an empty label is no definition": ("[ ]: /docs/a\n\nsee [ ] here", "\\[ \\]: /docs/a\n\nsee \\[ \\] here"),
        "an ordered list not starting at 1 does not interrupt a paragraph": ("text\n2. [ ] y", "text\n2. \\[ \\] y"),
        "a title followed by text: no definition": ("[r]: /docs/a \"t\" junk\n\n[r] here", "\\[r\\]: /docs/a \"t\" junk\n\n\\[r\\] here"),
        "a definition-like line inside a paragraph":("para\n[r]: /docs/a\n\n[r] here", "para\n\\[r\\]: /docs/a\n\n\\[r\\] here"),
        # A line after a blockquote without its marker continues the quote's paragraph: it defines nothing.
        "a definition-like line continuing a blockquote": ("> quote\n[r]: /docs/a\n\n[r] here", "> quote\n\\[r\\]: /docs/a\n\n\\[r\\] here"),
        # A chain of undefined references: escaping the last makes the one before it a span, and so on, in one pass.
        "a chain of twelve": ("a" + "".join(f"[{i}]" for i in range(12)), "a" + "".join(f"\\[{i}\\]" for i in range(12))),
        # A `]` inside a code span closes the span rule's pair; no backslash goes inside code: the `[` alone is escaped.
        "a closing bracket inside code": ("[a `x]` b]", "\\[a `x]` b]"),
        "an inline footnote's text": ("a note^[inline [n]] here", "a note^[inline \\[n\\]] here"),
    }
    kept = {
        "inline link": "[link](/docs/a) and [b](</c d> \"t\")",
        "image": "![alt](/i.png)",
        "full and collapsed reference": "[text][r] and [r][]\n\n[r]: /docs/a",
        "shortcut reference with a definition": "[R] here\n\n[r]: /docs/a",
        "footnote reference": "a claim[^1]\n\n[^1]: the note",
        "task list": "- [ ] open\n- [x] done\n- [X] also",
        "code span": "`[x]` and ``a [b] c``",
        "fenced block": "```\n[code]\n```",
        "fence in a blockquote": "> ```\n> [code]\n> ```",
        "indented code": "text\n\n    [code]",
        "indented code in a list item": "- item\n\n      [code]",
        "HTML block": "<div>\n[html]\n</div>",
        "HTML comment": "<!-- [x] -->\n\na <!-- [y] --> b",
        "tag attribute": "<span title=\"[x]\">y</span>",
        "front matter": "---\ntitle: \"[x]\"\n---\n\n# T",
        "definition": "[r]: /docs/a \"[t]\"",
        "table separator": "[//]: # (end of table)",
        "escaped already": "already \\[escaped] and \\[both\\]",
        "diagram block": "::block-diagram\n```mermaid\nflowchart TB\n  a[x] --> b\n```\n::",
        "table code element": "| <code>&#91;c&#93;</code> |",
        "nested task item at four spaces": "1. Parent\n    - [ ] child\n    - [x] done",
        "definition indented under a list item": "- item\n\n    [r]: /docs/a\n\nUse [r] and [t][r].",
        "definition as an item's first content": "- [r]: /docs/a\n\nUse [r] and [t][r].",
        "definition with its destination on the next line": "[r]:\n/docs/a\n\n[r] here",
        "a chain ending in a link": "a" + "".join(f"[{i}]" for i in range(12)) + "(/docs/a)",
        "inline footnote": "a note^[the note] here",
        "bare URL with brackets": "see https://example.org/?a[0]=1 and www.example.org/b[1]",
        "processing instruction": "<?php [x] ?>",
        "declaration": "<!DOCTYPE html [x]>",
        "CDATA": "<![CDATA[ [x]\n]]>",
        "leading heading (the page title)": "---\ntitle: \"T [x]\"\n---\n\n# T [x]\n\nbody",
        # A blockquote interrupts a paragraph: the definition it opens with counts, the links that use it stay links.
        "definition opening a blockquote after a paragraph": "para\n> [r]: /docs/a\n\nUse [r] and [t][r].",
        # Definitions as markdown-it reads them: a title on the next line, with an escaped quote, over several lines.
        "definition, title on the next line": "[r]: /docs/a\n\"the [title]\"\n\nUse [r] and [t][r].",
        "definition, title with an escaped quote": "[r]: /docs/a \"a \\\" [b]\"\n\nUse [r] and [t][r].",
        "definition, title over two lines": "[r]: /docs/a \"a\n[b] c\"\n\nUse [r] and [t][r].",
        "definition, destination and title on their own lines": "[r]:\n/docs/a\n'title'\n\nUse [r] and [t][r].",
        "ordered list starting at 1 interrupting a paragraph": "text\n1. [ ] y",
        "ordered list's second item": "1. a\n2. [ ] b",
        # Definitions after a block that leaves no paragraph open, and each title style.
        "definition after a table": "| A |\n|---|\n| 1 |\n[r]: /docs/a\n\nUse [r] and [t][r].",
        "definition after a heading": "## H\n[r]: /docs/a\n\nUse [r] and [t][r].",
        "definition after a fence": "```\nx\n```\n[r]: /docs/a\n\nUse [r] and [t][r].",
        "definition, double-quoted title": "[r]: /docs/a \"t\"\n\nUse [r] and [t][r].",
        "definition, single-quoted title": "[r]: /docs/a 't'\n\nUse [r] and [t][r].",
        "definition, parenthesised title": "[r]: /docs/a (t)\n\nUse [r] and [t][r].",
        "definition, angle-bracket destination": "[r]: </docs/a b> \"t\"\n\nUse [r] and [t][r].",
        # An indented line right after a block no line continues is indented code, blank line or not.
        "indented code after a heading": "## H\n    [code]",
        "indented code after a table": "| A |\n|---|\n| 1 |\n    [code]",
        "indented code after a fence": "```\nx\n```\n    [code]",
        "indented code after a definition": "[r]: /docs/a\n    [code]",
        "indented code after an HTML block": "<?php x ?>\n    [code]",
    }
    for name, (text, written) in converted.items():
        assert form(text) == written, (name, form(text))
        assert export.bare_brackets(form(text)) == [], (name, "escaped once: nothing bare is left")
        assert form(form(text)) == form(text), (name, "not escaped twice")
    for name, text in kept.items():  # the bracket step alone: for_the_wiki would wrap the diagram block again
        assert export.escape_brackets(text) == text, (name, export.escape_brackets(text))
        assert export.bare_brackets(text) == [], (name, export.bare_brackets(text))
    assert form("```mermaid\nflowchart TB\n  a[x] --> b\n```\n\n[y]") == "::block-diagram\n```mermaid\nflowchart TB\n  a[x] --> b\n```\n::\n\n\\[y\\]"
    assert export.bare_brackets("x\n\na [b] c [d\ne] f") == [(3, "[b]"), (3, "[d\ne]")]
    assert export.bare_brackets("an unclosed [ bracket") == [(1, "[ bracket")]
    assert export.bare_brackets("- item text\n" + LINE_77) == [(2, "[unverified]")], "the verifier's rule sees it too"
    # The page title: Wiki.js's import takes the leading heading's raw text (storageFiles.ts takeLeadingH1); a later
    # heading is a section and is escaped.
    assert form("# T [x]\n\n## S [y]") == "# T [x]\n\n## S \\[y\\]"
    # A setext H1 is the title too (takeLeadingH1 tries it after the ATX form), on both sides; a later one is a section.
    assert form("---\ntitle: T\n---\n\nT [x]\n===\n\nbody [y]") == "---\ntitle: T\n---\n\nT [x]\n===\n\nbody \\[y\\]"
    assert form("# T\n\nS [x]\n===") == "# T\n\nS \\[x\\]\n==="
    assert admin.expected("---\ntitle: \"other\"\n---\n\nT [x]\n===\n\nbody [y]") == ("T [x]", "body [y]")
    assert admin.expected("---\ntitle: \"other\"\n---\n\n# T [x]\n\nbody") == ("T [x]", "body")
    assert export.escaped_brackets(form("a [b] and `\\[c\\]`, [d [e]]")) == [(1, "[b]"), (1, "[d [e]]"), (1, "[e]")]
    # Nothing in this step stops the export: a chain of any length takes one pass, no pass limit to reach.
    long_chain = "a" + "".join(f"[{i}]" for i in range(200))
    assert export.bare_brackets(form(long_chain)) == []
    # The page as the wiki receives it: written escaped in the export, the source in Git unchanged.
    with tempfile.TemporaryDirectory(prefix="wiki-bracket-test-") as directory:
        root = fixture(directory)
        commit(root, {"docs/b.md": "# B\n\nA claim [verified: source] and [a link](a.md).\n"}, 1_700_000_300)
        out = Path(directory) / "out"
        export.build(out, root=root)
        page = (out / "docs/b.md").read_text()
        assert "A claim \\[verified: source\\] and [a link](/docs/a)." in page, page
        assert "[verified: source]" in (root / "docs/b.md").read_text()


def brace_rule():
    """Text in braces outside code (markdown-it-mdc inline props take it from the wiki's render): the export refuses it
    in every inline text, names the source line and says to write it as code; code keeps its braces."""
    forms = export.brace_forms
    refused = {
        "paragraph": "The exporter reports truenas_info{version} only.",
        "list item": "- the metric node_load1{instance=\"<name>\"} within three minutes",
        "table cell": "| A | B |\n|---|---|\n| 1 | reports truenas_info{version} only |",
        "heading": "## Settings {#settings}",
        "link text": "See [the {name} page](/docs/a).",
        "unclosed": "an opening { with nothing after it",
        "after a code span": "`a` then {b}",
        # markdown-it-attrs takes a brace at the end of a paragraph that MDC leaves (after `$`, `{` or a space)
        "dollar brace": "the cost is ${b}",
        "double brace": "a {{ b }}",
        "escaped": "an escaped \\{x} (no escape is proven live yet)",
        "after a code span holding a comment opener": "`<!--` then {b}\n\nand {c}",
        "heading, one line": "## A `b\nc{d}` e",
        "after a backtick fence opener with a backtick": "```a`b\n{x}",
        "after an HTML comment block": "<!--\n\n```\n\n-->\n{y}",
        "indented code (write it fenced)": "text\n\n    a{b}",
    }
    accepted = {
        "code span": "The exporter reports `truenas_info{version}` only.",
        "fenced block": "```sh\ncurl -w '%{http_code}' x\n```",
        "code span over two lines": "a `jsonpath='{.spec\n.sourceRepos}'` b",
        "double code span": "``a {b} ` c``",
        "HTML comment": "<!-- {x} -->\ntext <!-- {y}\n{z} --> more",
        "tag attribute": "<span title=\"{x}\">y</span>",
        "link destination": "[x](/docs/a?q={y})",
        "front matter": "---\ntitle: \"{x}\"\n---\n\n# T",
        "entities": "<code>&#123;a&#125;</code>",
        "HTML comment block": "<!--\n{x}\n\n{y}\n-->",
        "fence in a blockquote": "> ```json\n> {\"a\": 1}\n> ```\n\nafter",
        "fence in a nested blockquote": "> > ~~~\n> > a{b}\n> > ~~~",
        "code span over two blockquote lines": "> a `x{y}\n> z` b",
        "comment holding a backtick": "a <!-- ` --> b `c{d}` e",
    }
    for name, text in refused.items():
        assert forms(text), f"{name}: not refused"
    for name, text in accepted.items():
        assert forms(text) == [], (name, forms(text))
    assert forms("x\n\nreports truenas_info{version} only") == [(3, "{version}")]
    assert forms("an opening { with nothing") == [(1, "{ with nothing")], "to the end of the line when no } follows"
    assert forms("a {{ b }} and ${c}") == [(1, "{{ b }"), (1, "{ b }"), (1, "{c}")], "each brace, whatever stands before it"
    assert forms("`<!--` then {b}\n\nand {c}") == [(1, "{b}"), (3, "{c}")], "a code span holding <!-- opens no comment"
    assert forms("## A `b\nc{d}` e") == [(2, "{d}")],"a heading ends its inline text: no code span across it"
    assert forms("```a`b\n{x}\n```\n{z}\n```") == [(2, "{x}")], "not a fence: the info string holds a backtick"
    assert forms("> ```\n> a{b}\n\n{c}") == [(4, "{c}")], "a fence in a blockquote ends with the blockquote"
    assert forms("<!--\n\n```\n\n-->\n{y}") == [(6, "{y}")], "an HTML comment block runs to -->, fences in it are not fences"
    # A top-level fence showing a blockquoted fence: its `>` lines are the code's text, so the outer fence holds, the
    # parity of the later fences is kept, and the braces after them are still refused.
    assert forms("```markdown\n> ```\n> {x}\n> ```\n```\n{y}\n\n```\n{z}\n```\nafter {w}") == [(6, "{y}"), (11, "{w}")]
    assert forms("> <!--\n> {a}\n\n{b}") == [(4, "{b}")], "an unclosed comment block ends with its blockquote"
    assert forms("- item\n  <!--\n  {a}\n\n{b}") == [(5, "{b}")], "an unclosed comment block ends with its list item"
    assert forms("a \\`x{b}` c") == [(1, "{b}")], "an escaped backtick opens no code span"
    assert forms("a \\\\`x{b}` c") == [], "an escaped backslash before a backtick: the span opens"
    assert forms("a \\<!-- {b} -->") == [(1, "{b}")], "an escaped < opens no comment"
    # In the export: the page's source line is named, the fix said, nothing written.
    with tempfile.TemporaryDirectory(prefix="wiki-brace-test-") as directory:
        root = fixture(directory)
        commit(root, {"docs/b.md": "# B\n\nThe exporter reports truenas_info{version} only.\n"}, 1_700_000_200)
        out = Path(directory) / "out"
        try:
            export.build(out, root=root)
            raise AssertionError("a brace outside code was exported")
        except ValueError as stopped:
            assert "docs/b.md:3: '{version}'" in str(stopped) and "write it as code" in str(stopped), stopped
        assert not (out / "docs/b.md").exists(), "nothing exported"
        commit(root, {"docs/b.md": "# B\n\nThe exporter reports `truenas_info{version}` only.\n"}, 1_700_000_210)
        assert "docs/b.md" in export.build(out, root=root)
        # The line named is the occurrence's own, not an earlier copy of the same text inside code.
        commit(root, {"docs/b.md": "# B\n\nThe code `a{b}` first.\n\nThen a{b} outside.\n"}, 1_700_000_220)
        try:
            export.build(out, root=root)
            raise AssertionError("a brace outside code was exported")
        except ValueError as stopped:
            assert "docs/b.md:5: '{b}'" in str(stopped) and "docs/b.md:3" not in str(stopped), stopped
        commit(root, {"docs/b.md": "# B\n\nPlain.\n"}, 1_700_000_230)
        # An SDK repository's page is advisory (the lead's decision): a warning per occurrence on stderr with repository,
        # file and line, the page published unchanged, the count in the summary; this repository's pages still stop it.
        sdk = Path(directory) / "sdk"
        subprocess.run(["git", "init", "-q", "--initial-branch", "main", str(sdk)], check=True)
        commit(sdk, {"README.md": "# doku-x {beta}\n\nSee [the guide](docs/guide.md).\n",
                     "docs/guide.md": "# Guide\n\nThe `a{b}` code.\n\nReports x{version} and\n\n- an item{y}\n"}, 1_700_000_240)
        repositories = [export.sdk_repository("org/doku-x", sdk, "v1.0.0")]
        warnings, err = [], io.StringIO()
        with contextlib.redirect_stderr(err):
            files = export.build(out, repositories, root=root, warnings=warnings)
        assert "repositories/doku-x/docs/guide.md" in files, files
        assert "Reports x{version} and" in (out / "repositories/doku-x/docs/guide.md").read_text(), "published unchanged"
        assert "org/doku-x docs/guide.md:5: '{version}'" in warnings and "org/doku-x docs/guide.md:7: '{y}'" in warnings, warnings
        assert "org/doku-x README.md:1: '{beta}'" in warnings, warnings
        assert [w for w in warnings if w.startswith("org/doku-x domains/sdk.md (exported) line ") and w.endswith("from README.md: '{beta}'")], \
            ("a generated page repeating the SDK's title is advisory too", warnings)
        assert not [w for w in warnings if not w.startswith("org/doku-x ")], warnings
        assert err.getvalue().count("wiki-export: warning: text in braces outside code") == len(warnings), err.getvalue()
        assert "org/doku-x docs/guide.md:5: '{version}' (published unchanged" in err.getvalue()
        assert export.braces(warnings) == f"; {len(warnings)} text(s) in braces in SDK pages, published unchanged (warnings above)"
        assert export.braces([]) == ""
        commit(root, {"docs/b.md": "# B\n\nThe exporter reports truenas_info{version} only.\n"}, 1_700_000_250)
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                export.build(out, repositories, root=root, warnings=[])
                raise AssertionError("this repository's brace was exported beside an SDK's")
            except ValueError as stopped:
                assert "docs/b.md:3: '{version}'" in str(stopped) and "doku-x" not in str(stopped), stopped
        # A generated page's text is the SDK's only when no source of this repository holds it (here inside code) ...
        commit(root, {"docs/b.md": "# B\n\nThe `x{beta}` code.\n"}, 1_700_000_252)
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                export.build(out, repositories, root=root, warnings=[])
                raise AssertionError("a generated page's brace held by both repositories was only a warning")
            except ValueError as stopped:
                assert "domains/sdk.md (exported) line " in str(stopped) and "'{beta}'" in str(stopped), stopped
        # ... and when this repository's own generated pages do not write it (an excluded file's title on the portal).
        commit(root, {"docs/b.md": "# B\n\nPlain.\n", "docs/knowledge-map.md": "# Knowledge map {beta}\n"}, 1_700_000_254)
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                export.build(out, repositories, root=root, warnings=[])
                raise AssertionError("an excluded file's title in braces was only a warning")
            except ValueError as stopped:
                assert "README.md (exported) line " in str(stopped) and "'{beta}'" in str(stopped), stopped
        commit(root, {"docs/knowledge-map.md": "# Knowledge map\n"}, 1_700_000_256)
        # ... and an SDK source holds it outside code (inside code it is not the SDK's text that reaches the page).
        texts = {"guide.md": "The `a{q}` code.\n", "own.md": "Plain.\n"}
        origins = {"sdk/guide.md": ("org/x", None, "guide.md", True), "own.md": ("home", None, "own.md", False)}
        written = {"sdk/guide.md": texts["guide.md"], "own.md": texts["own.md"], "domains/x.md": "a{q}\n"}
        with mock.patch.object(export, "content", lambda root, source: texts[source]), contextlib.redirect_stderr(io.StringIO()):
            try:
                export.check_braces(written, origins, [], {})
                raise AssertionError("a text the SDK holds only inside code was only a warning")
            except ValueError as stopped:
                assert "domains/x.md (exported) line 1: '{q}'" in str(stopped), stopped
            texts["guide.md"] = "Reports a{q}.\n"
            warned = []
            export.check_braces({**written, "sdk/guide.md": texts["guide.md"]}, origins, warned, {})
            assert "org/x domains/x.md (exported) line 1, from guide.md: '{q}'" in warned, warned
        # The summary line of `--out` counts them and the exit code stays 0.
        argv = ["wiki-export.py", "--out", str(Path(directory) / "cli")]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(export, "registry", lambda root=root: []), \
                mock.patch.object(export, "fetch_repositories", lambda work, entries: repositories), \
                mock.patch.object(export, "read_registry", lambda root=root: ([], [])), \
                contextlib.redirect_stdout(io.StringIO()) as printed, contextlib.redirect_stderr(io.StringIO()):
            assert not export.main()
        assert "text(s) in braces in SDK pages, published unchanged" in printed.getvalue(), printed.getvalue()
    build = (ROOT / "scripts/wiki-export.py").read_text().split("def build(", 1)[1]
    assert build.index("for_the_wiki(text)") < build.index("check_braces(written"), "checked in the form the wiki receives"


def export_as_verify_reads(out, files):
    """verify reads an exported tree as the wiki imports it: every page at its path, the title its heading, the source
    without the front matter; and the export writes no construct whose defect verify does not look for."""
    pages, manifest = admin.export_tree(out)
    assert set(pages) == {"home" if f == "README.md" else f[:-3] for f in files if f.endswith(".md")} and manifest["pages"] == len(pages)
    for path, raw in pages.items():
        title, source = admin.expected(raw)
        assert title == yaml.safe_load(raw.split("---\n", 2)[1])["title"] and not source.startswith(("---", "# ")), path
        admin.markdown_items(source)
        assert not re.search(r"!\[[^\]]*\]\(|^ {0,3}(?:> ?)?\[!(?:NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]|^:::|^::block-(?!diagram$)", source, re.M), \
            f"{path}: an image, admonition or block: add its defect kind to wiki-admin.py KINDS"
        lines = source.split("\n")
        mermaid = [i for i, line in enumerate(lines) if re.match(r"^ {0,3}```+\s*mermaid\b", line)]
        assert all(i and lines[i - 1] == "::block-diagram" for i in mermaid), f"{path}: a Mermaid fence outside a diagram block"
        assert lines.count("::block-diagram") == lines.count("::") == len(mermaid), f"{path}: a diagram block without its fence"
        rows = [i for i, line in enumerate(lines) if admin.PIPE_ROW.match(line)]
        assert not [i for a, i in zip(rows, rows[1:]) if i - a > 1 and not "".join(lines[a + 1:i]).strip()], f"{path}: two tables only blank lines apart"
        assert not [line for line in lines if admin.PIPE_ROW.match(line) and any("|" in m.group(2) for m in export.CODE_SPAN.finditer(line))], f"{path}: a pipe in a code span of a cell"


def main():
    access_and_database(chart())
    exported_tree()
    sensitive_and_private()
    removal_and_rename()
    bounded_timeout()
    newer_export_kept()
    freshness()
    registry_and_repositories()
    windmill_freshness()
    configuration()
    theme_configuration()
    markdown_configuration()
    wiki_forms()
    brace_rule()
    bracket_rule()
    verify_command()
    documentation_maps()
    forgejo_wiki_retired()
    live_order()
    print("PASS: Wiki.js chart pinned with one replica, no volume and no bundled database, encrypted connection to the shared "
          "PostgreSQL, LAN-only route, legacy route removed, reproducible export with wiki front matter, provenance on every "
          "page and working links, portal and domain pages exactly for the domains with documents, only tracked and non-private "
          "documents (never a link, an oversized or a binary file) and no credential-shaped text, removals and renames as one commit on top of the last export, never over a newer export, freshness "
          "against main, SDK repositories from their pinned registry tag, freshness metrics for the alert route; "
          "configuration tool idempotent with pull-only Git storage, the metrics endpoint and the local sign-in kept, the theme from the shared "
          "tokens planned, applied and read back; the export in the forms the wiki renders (Mermaid in a diagram "
          "block, tables kept apart, pipes in code cells), bare square brackets written escaped (links, references, footnotes, task lists and code kept), text in braces outside code refused with its own source line (an SDK page warned and published), blockquoted and commented code kept; verify finds each difference (text lost in braces included) of the stored pages and renders from the export and only reads; documentation maps equal to "
          "the repository; portal home by audience, records and generated bulk linked on Forgejo; the Forgejo built-in wiki not published "
          "by any workflow and the harness's publication left without a token")


if __name__ == "__main__":
    main()
