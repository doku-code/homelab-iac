#!/usr/bin/env python3
"""The Wiki tab of each repository (TASK-111, ADR-029): services/forgejo/external-wiki.yaml against the registry and the
portal's pages, scripts/forgejo-external-wiki.py plan/apply against a fake Forgejo (no listener, no credential), and
homelab-iac's README sufficient without the portal.
"""
import contextlib
import copy
import importlib.util
import io
import os
import re
import sys
import tempfile
import urllib.request
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = load("forgejo_external_wiki", "scripts/forgejo-external-wiki.py")
export = load("wiki_export", "scripts/wiki-export.py")
TOKEN = "synthetic-forgejo-token-0123456789"
GENERATED = {"name": "harness-wiki", "email": "harness-wiki@users.noreply.local"}


class FakeForgejo(tool.Forgejo):
    """Answers like Forgejo 17's API for the calls the tool makes; records every call. `obey` False: a PATCH is
    accepted and ignored (what a read-back must catch)."""

    def __init__(self, repositories, wikis, token=TOKEN, obey=True, cap=None):
        super().__init__("https://forge.test", token)
        self.repositories, self.wikis, self.obey, self.calls = copy.deepcopy(repositories), wikis, obey, []
        self.cap = cap  # a server's own maximum page size (Forgejo's [api] MAX_RESPONSE_ITEMS), below the limit asked

    def call(self, method, path, body=None):
        self.calls.append((method, path, copy.deepcopy(body)))
        match = re.fullmatch(r"/repos/([^/]+/[^/?]+)(/wiki/pages\?page=(\d+)&limit=(\d+))?", path)
        assert match, f"unexpected call {method} {path}"
        name, pages, number, limit = match.groups()
        if name not in self.repositories:
            return 404, None
        info = self.repositories[name]
        if pages:
            assert method == "GET"
            if not info["has_wiki"] or name not in self.wikis:
                return 404, None
            size = min(int(limit), self.cap or int(limit))
            start = (int(number) - 1) * size
            return 200, [{"title": t, "last_commit": {"author": a}} for t, a in self.wikis[name][start:start + size]]
        if method == "GET":
            return 200, copy.deepcopy(info)
        assert method == "PATCH" and set(body) <= {"has_wiki", "external_wiki"}, (method, body)
        if not self.token:
            return 401, None
        if self.obey:
            info["has_wiki"] = body["has_wiki"]
            if "external_wiki" in body:
                info["external_wiki"] = body["external_wiki"]
            elif body["has_wiki"]:
                info["external_wiki"] = None  # Gitea/Forgejo: has_wiki without an external URL is the built-in wiki
        return 200, copy.deepcopy(info)


def live_like():
    """The state read on 2026-12-07: every repository with its built-in wiki on and no external wiki; homelab-iac's
    built-in wiki holds 236 generated pages, the others none."""
    _, _, _, entries = tool.load()
    repositories = {name: {"full_name": name, "has_wiki": True, "external_wiki": None} for name, _, _ in entries}
    wikis = {"Homelab/homelab-iac": [(f"Page {i}", GENERATED) for i in range(236)]}
    return repositories, wikis


def quiet(function, *args):
    lines = []
    result = function(*args, out=lines.append)
    return result, lines


def declaration():
    """Every repository the portal publishes has its Wiki tab declared: homelab-iac's to the portal, the SDKs' off."""
    forgejo, portal, generators, entries = tool.load()
    assert forgejo == export.FORGEJO.rstrip("/") and portal == "https://wiki.doku-lab.net"
    assert generators and all("@" in g for g in generators)
    published = {name for name, _, _ in export.registry()}
    declared = {name: (mode, url) for name, mode, url in entries}
    assert set(declared) == published | {export.REPOSITORY}, f"declared {sorted(declared)}, the portal publishes {sorted(published)}"
    # homelab-iac's tab opens the portal; the SDK repositories have none until TASK-110 has made their READMEs
    # sufficient and the operator has decided (lead, review of TASK-111). Either mode is checked below.
    assert declared[export.REPOSITORY] == ("external", f"{portal}/"), declared[export.REPOSITORY]
    assert all(mode == "off" for name, (mode, _) in declared.items() if name != export.REPOSITORY), declared
    for name, (mode, url) in declared.items():
        assert mode in ("external", "off"), f"{name}: Wiki.js is the one portal, no built-in wiki"
        if mode == "external" and name != export.REPOSITORY:  # the path the export gives the repository's README
            assert url == f"{portal}/repositories/{name.rsplit('/', 1)[1]}", f"{name}: {url}"
    access = (ROOT / "services/wiki/access.yaml").read_text()
    assert "wiki.doku-lab.net" in access, "the portal's route is the LAN-only one"
    # A broken declaration is refused before any call.
    for bad, why in (({"repository": "x", "wiki": "external", "url": "https://wiki.doku-lab.net/"}, "owner/repository"),
                     ({"repository": "o/r", "wiki": "external", "url": "https://elsewhere.test/"}, "page of the portal"),
                     ({"repository": "o/r", "wiki": "sideways"}, "one of"),
                     ({"repository": "o/r", "wiki": False}, "quoted string"),
                     ({"repository": "o/r", "wiki": "off", "url": "https://wiki.doku-lab.net/"}, "only goes with")):
        data = yaml.safe_load(tool.CONFIG.read_text())
        data["repositories"] = [bad]
        with tempfile.TemporaryDirectory(prefix="external-wiki-") as directory:  # never inside the checkout
            path = Path(directory) / "external-wiki.yaml"
            path.write_text(yaml.safe_dump(data))
            try:
                tool.load(path)
            except ValueError as refused:
                assert why in str(refused), (why, refused)
            else:
                raise AssertionError(f"accepted {bad}")


def plan_and_apply():
    _, _, generators, entries = tool.load()
    repositories, wikis = live_like()
    api = FakeForgejo(repositories, wikis)
    (todo, problems), lines = quiet(tool.plan, api, generators, entries)
    assert len(todo) == len(entries) and problems == 0, lines
    assert "Homelab/homelab-iac: built-in wiki -> external https://wiki.doku-lab.net/ (built-in wiki: 236 page(s), 236 generated)" in lines
    assert "doku-automation/doku-secrets-sdk: built-in wiki -> no Wiki tab (built-in wiki: 0 page(s), 0 generated)" in lines, lines
    assert all(method == "GET" for method, _, _ in api.calls), "plan only reads"
    assert sum(1 for _, path, _ in api.calls if "/wiki/pages" in path and "Homelab" in path) == 6, "236 pages in pages of 50, then the empty one"
    # A server that caps the page size below 50: the hand-written page on its third page is still found.
    capped = {name: list(pages) for name, pages in wikis.items()}
    capped["Homelab/homelab-iac"] = capped["Homelab/homelab-iac"][:60] + [("Notes", {"email": "someone@example.org"})]
    (todo, problems), lines = quiet(tool.plan, FakeForgejo(repositories, capped, cap=30), generators, entries)
    assert problems == 1 and any("Homelab/homelab-iac: left alone" in line and "'Notes' (someone@example.org)" in line for line in lines), lines
    # apply: one PATCH per repository, the exact body, each read back; a second run changes nothing.
    problems, lines = quiet(tool.apply, api, generators, entries)
    assert problems == 0, lines
    patches = [(path, body) for method, path, body in api.calls if method == "PATCH"]
    assert patches == [(f"/repos/{name}", {"has_wiki": True, "external_wiki": {"external_wiki_url": url}} if mode == "external"
                        else {"has_wiki": False}) for name, mode, url in entries]
    assert patches[1] == ("/repos/doku-automation/doku-secrets-sdk", {"has_wiki": False}), "off: the Wiki tab is switched off"
    assert "doku-automation/doku-secrets-sdk: no Wiki tab (read back)" in lines, lines
    for name, _, _ in entries:
        after = [method for method, path, _ in api.calls if path == f"/repos/{name}"]
        assert after[-2:] == ["PATCH", "GET"], f"{name}: read back after the change"
    assert all(line.endswith("(read back)") for line in lines if "->" not in line and "unchanged" not in line), lines
    api.calls.clear()
    (todo, problems), _ = quiet(tool.plan, api, generators, entries)
    assert todo == [] and problems == 0 and not [c for c in api.calls if "/wiki/pages" in c[1]], "matching: nothing to do, no inventory"
    # Never a deletion of any kind: no DELETE, no call to a wiki page, only these two fields.
    source = (ROOT / "scripts/forgejo-external-wiki.py").read_text()
    assert '"DELETE"' not in source and "/wiki/page/" not in source and "/wiki/new" not in source
    assert re.findall(r'api\.call\("([A-Z]+)"', source) == ["GET", "GET", "PATCH", "GET"]


def refusals():
    _, _, generators, entries = tool.load()
    repositories, wikis = live_like()
    # A hand-written page in homelab-iac's built-in wiki: that repository is left alone, named with its author; the
    # others proceed; the run's exit says something is left.
    wikis["Homelab/homelab-iac"].append(("Notes from the operator", {"name": "o", "email": "Operator@Example.org"}))
    api = FakeForgejo(repositories, wikis)
    problems, lines = quiet(tool.apply, api, generators, entries)
    assert problems == 1, lines
    assert any("Homelab/homelab-iac: left alone" in line and "'Notes from the operator' (operator@example.org)" in line and "reconcile" in line
               for line in lines), lines
    assert "Homelab/homelab-iac" not in [path.rsplit("/repos/", 1)[1] for method, path, _ in api.calls if method == "PATCH"]
    assert len([c for c in api.calls if c[0] == "PATCH"]) == len(entries) - 1
    # `off` is refused the same way when the built-in wiki holds a page nobody generated.
    repositories, wikis = live_like()
    wikis["doku-automation/doku-netbox-sdk"] = [("Install notes", {"email": "someone@example.org"})]
    api = FakeForgejo(repositories, wikis)
    (todo, problems), lines = quiet(tool.plan, api, generators, entries)
    assert problems == 1 and "doku-automation/doku-netbox-sdk" not in [name for name, _, _ in todo]
    assert any(line.startswith("doku-automation/doku-netbox-sdk: left alone") and "'Install notes'" in line for line in lines), lines
    # A wiki already external is not inventoried, and `off` from external needs no inventory either.
    repositories, wikis = live_like()
    api = FakeForgejo(repositories, wikis, obey=False)
    problems, lines = quiet(tool.apply, api, generators, entries[:1])
    assert problems == 1 and "read-back says built-in wiki" in lines[-1], "a change that did not happen is reported"
    api = FakeForgejo(repositories, wikis, token=None)
    problems, lines = quiet(tool.apply, api, generators, entries[:1])
    assert problems == 1 and "HTTP 401" in lines[-1]
    # A repository that cannot be read is named; the others are still planned.
    del repositories["doku-automation/doku-ansible-collection"]
    (todo, problems), lines = quiet(tool.plan, FakeForgejo(repositories, wikis, token=None), generators, entries)
    assert problems == 1 and "doku-automation/doku-ansible-collection: " in "\n".join(lines) and "FORGEJO_TOKEN" in "\n".join(lines)
    assert len(todo) == len(entries) - 1
    # Shapes: off and builtin.
    assert tool.change("off", None) == {"has_wiki": False} and tool.change("builtin", None) == {"has_wiki": True}
    assert tool.current({"has_wiki": False, "external_wiki": {"external_wiki_url": "https://x"}}) == {"has_wiki": False, "external_wiki_url": None}


def command_line_and_token():
    """apply needs its approval and a token; the token is a header, never in a URL, never printed."""
    environ = {k: v for k, v in os.environ.items() if k not in ("FORGEJO_TOKEN", "FORGEJO_EXTERNAL_WIKI_APPROVED")}
    for extra, said in (({"FORGEJO_TOKEN": TOKEN}, "FORGEJO_EXTERNAL_WIKI_APPROVED=yes"), ({"FORGEJO_EXTERNAL_WIKI_APPROVED": "yes"}, "set FORGEJO_TOKEN")):
        err = io.StringIO()
        with mock.patch.dict(os.environ, {**environ, **extra}, clear=True), contextlib.redirect_stderr(err), \
                mock.patch.object(tool, "opener", side_effect=AssertionError("no call before the approval")):
            try:
                tool.main(["apply"])
            except SystemExit as stopped:
                assert stopped.code == 1
            else:
                raise AssertionError("apply ran without its approval or token")
        assert said in err.getvalue() and TOKEN not in err.getvalue()
    sent = []

    class Response(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def urlopen(request, timeout):
        assert tool.origin(request.full_url) == ("https", "git.doku-lab.net", 443), f"only the declared origin: {request.full_url}"
        sent.append(request)
        if "/wiki/pages" in request.full_url:
            return Response(b"[]")
        return Response(b'{"has_wiki": true, "external_wiki": {"external_wiki_url": "https://wiki.doku-lab.net/"}}')

    out, err = io.StringIO(), io.StringIO()
    stub = type("Opener", (), {"open": staticmethod(urlopen)})
    # FORGEJO_URL is not read: the token never goes to another host than the file's https origin.
    with mock.patch.dict(os.environ, {**environ, "FORGEJO_TOKEN": TOKEN, "FORGEJO_EXTERNAL_WIKI_APPROVED": "yes",
                                      "FORGEJO_URL": "http://elsewhere.test"}, clear=True), \
            mock.patch.object(tool, "opener", stub), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        tool.main(["plan"])
    assert sent and all(r.unredirected_hdrs.get("Authorization") == f"token {TOKEN}" and TOKEN not in r.full_url for r in sent)
    assert not [r for r in sent if "Authorization" in r.headers], "an unredirected header: never copied onto a redirect"
    assert all(r.get_header("User-agent") for r in sent), "a User-Agent the proxy accepts"
    assert TOKEN not in out.getvalue() + err.getvalue()
    sent.clear()
    with mock.patch.dict(os.environ, environ, clear=True), mock.patch.object(tool, "opener", stub), \
            contextlib.redirect_stdout(io.StringIO()):
        tool.main(["plan"])
    assert sent and not [r for r in sent if r.get_header("Authorization")], "plan without a token reads anonymously"
    # The real opener (which Forgejo.call uses: the stub above stands in for it) installs the scripts' redirect rule
    # (scripts/http_json.py) in place of urllib's own redirect handler, which would follow a redirect to any origin.
    handlers = tool.opener().handlers
    redirects = [h for h in handlers if isinstance(h, tool.http_json.Redirects)]
    assert redirects and redirects[0].policy == "same-origin", "the opener follows redirects through the shared rule"
    assert not any(type(h) is urllib.request.HTTPRedirectHandler for h in handlers), "and through no other handler"
    # A redirect is followed within the origin only, and the token header is not on the redirected request.
    handler = redirects[0]
    request = urllib.request.Request("https://git.doku-lab.net/api/v1/repos/o/r")
    request.add_unredirected_header("Authorization", f"token {TOKEN}")
    same = handler.redirect_request(request, None, 302, "Found", {}, "/api/v1/repos/o/r2")
    assert same.full_url == "https://git.doku-lab.net/api/v1/repos/o/r2" and not same.has_header("Authorization")
    for elsewhere in ("https://evil.test/api/v1/repos/o/r", "http://git.doku-lab.net/api/v1/repos/o/r", "https://git.doku-lab.net:8443/x"):
        try:
            handler.redirect_request(request, None, 302, "Found", {}, elsewhere)
        except tool.http_json.RedirectRefused as refused:
            assert "another origin" in str(refused) and TOKEN not in str(refused)
        else:
            raise AssertionError(f"redirect to {elsewhere} followed")
    # A Location with a port that is not a number is refused, not a traceback.
    for malformed in ("https://git.doku-lab.net:http/x", "https://git.doku-lab.net:99999/x"):
        try:
            handler.redirect_request(request, None, 302, "Found", {}, malformed)
        except tool.http_json.RedirectRefused as refused:
            assert "not a number" in str(refused) and TOKEN not in str(refused), refused
        else:
            raise AssertionError(f"redirect to {malformed} followed")
    assert "FORGEJO_URL" not in (ROOT / "scripts/forgejo-external-wiki.py").read_text()
    makefile = (ROOT / "Makefile").read_text()
    recipe = re.search(r"^forgejo-external-wiki-apply:.*\n((?:\t.*\n)+)", makefile, re.M).group(1)
    assert 'test "$(FORGEJO_EXTERNAL_WIKI_APPROVED)" = yes' in recipe and "FORGEJO_TOKEN" in recipe and "echo $$FORGEJO_TOKEN" not in recipe


def readme_sufficient():
    """homelab-iac's README stands on its own (directive and A3-08): what the repository is, where to start, how to
    set up and validate a change, the portal as one entry among others and never the only way to a document; no
    licence is invented."""
    text = (ROOT / "README.md").read_text()
    for heading in ("## Start here", "## Set up a workstation", "## Validate a change", "## Documentation", "## Licence"):
        assert f"\n{heading}\n" in text, heading
    assert text.count("no licence granted yet") == 1 and "MIT" not in text and "Apache" not in text and not (ROOT / "LICENSE").exists()
    for target in ("docs/handoff.md", "docs/project-overview.md", "docs/architecture/platform.md", "docs/guides/", "docs/decisions/",
                   "docs/guides/wiki.md"):
        assert f"]({target})" in text, f"the README links {target} in the repository"
    for label, target in re.findall(r"(?<!!)\[([^\]]+)\]\(([^)\s]+)\)", text):
        if not re.match(r"[a-z]+:", target):
            assert (ROOT / target.split("#")[0]).exists(), f"{label}: {target} does not exist"
    portal = [line for line in text.split("\n") if "wiki.doku-lab.net" in line]
    assert portal and all("LAN" in line for line in portal), "the portal is named as the LAN-only reader's view"
    for command in ("make setup-controller", "scripts/merge-gate.sh . HEAD", ".venv/bin/harness check", "git diff --check"):
        assert command in text, command
    # No stale statement the audit found (A3-08), and what the README says runs where is what the repository has.
    for stale in ("Docker Compose runs services", "standalone bootstrap", "Infisical supplies runtime secrets today", "## Legacy implementation"):
        assert stale not in text, stale
    for target in re.findall(r"`make ([a-z0-9-]+)`", text):
        assert re.search(rf"^{re.escape(target)}:", (ROOT / "Makefile").read_text(), re.M), f"make {target} does not exist"


def main():
    declaration()
    plan_and_apply()
    refusals()
    command_line_and_token()
    readme_sufficient()
    print("PASS: every published repository's Wiki tab declared (homelab-iac's to the portal, the SDKs' off); plan reads only and inventories the built-in "
          "wiki; apply needs its approval and a token, sends one PATCH per repository and reads it back, leaves a repository whose "
          "built-in wiki holds a hand-written page alone, never deletes; the token is a header, never printed; the README stands alone")


if __name__ == "__main__":
    main()
