#!/usr/bin/env python3
"""Configures the wiki through its API, so that nothing is clicked and a rebuilt wiki is the same (TASK-029).

  wiki-admin.py configure   site name, trust in the proxy's headers, the metrics endpoint, Git storage (pull-only from the branch
                            written by wiki-export.py), sign-in through Authentik, the theme (as `theme --apply`); then one
                            sync and import of the whole tree
  wiki-admin.py theme [--apply]
                            the site's theme (Charcoal Titanium, TASK-129) against what the wiki holds: without --apply only
                            reads and prints what would change; with it, writes what differs and reads it back
  wiki-admin.py markdown [--apply]
                            the site's Markdown options (MARKDOWN) against what the wiki holds: without --apply only reads
                            and prints what would change; with it, saves the site's editors to .local/wiki-editors-*.json,
                            sends them whole with the options changed, and requires to read back exactly that
  wiki-admin.py markdown --restore FILE [--apply]
                            puts back the editors such a file holds (plan without --apply), saved and read back the same way
  wiki-admin.py rerender [--apply] [--all] [--tree DIR]
                            the export's pages (the branch `wiki`, or the tree in DIR; --all: every page of the wiki)
                            rendered again from their stored source after the Markdown options changed: without --apply
                            only counts them; with it, queues one render per page
  wiki-admin.py sync        asks the wiki to pull now instead of at its next interval
  wiki-admin.py status      what the wiki holds against what the last export published, how its storage is doing (read-only)
  wiki-admin.py verify [--json] [--tree DIR]
                            every page of the last export (the branch `wiki`, read anonymously, or an exported tree in DIR)
                            against the page the wiki holds: present, nothing more, title, stored source and stored render
                            (headings, table cells, code blocks, links; rendering defects). Read-only: after the sign-in
                            only GET is sent. One summary line, then `path<TAB>kind` per difference; exit 1 on any.
                            --json writes the details to .local/wiki-verify.json

Signs in as the wiki's local administrator: WIKI_ADMIN_PASSWORD (store path /wiki). `configure` also needs
SSO_WIKI_CLIENT_SECRET (store path /authentik). Nothing secret is printed. Running `configure` again changes
only what differs.
"""
import html
import html.parser
import importlib.util
import http.cookiejar
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = os.environ.get("WIKI_URL", "https://wiki.doku-lab.net")
ADMIN = "admin@doku-lab.net"
LOCAL_STRATEGY = "5a528c4c-0a82-4ad2-96a5-2b23811e6588"  # the wiki's built-in local sign-in (backend/base.yml)
SITE = {
    "title": "Doku Lab",
    "description": "Documentation of the doku-lab homelab, generated from the homelab-iac repository",
}
SECURITY = {"trustProxy": True}
# Site-wide storage settings and the Git target. The repository is public on the LAN: no credentials.
STORAGE = {"localePrefix": False, "stripLeadingH1": True, "mapReadmeToHome": True, "syncInterval": "5m"}
GIT = {
    "authType": "basic", "repoUrl": "https://git.doku-lab.net/Homelab/homelab-iac.git", "branch": "wiki",
    "syncMode": "pull", "verifySSL": True, "basicUsername": "", "basicPassword": "",
    "alwaysUseDefaultAuthor": True, "defaultName": "Wiki.js", "defaultEmail": "wiki@doku-lab.net",
}
GIT_CONTENT = ["pages"]
# The wiki's own Prometheus endpoint (TASK-088): wiki_pages_total and wiki_scheduler_healthy, scraped without a
# credential from inside the cluster (services/observability/cluster.alloy); an address outside the private ranges
# would need the read:metrics permission. Nothing of the runtime: the alert compares page counts only.
METRICS = {"isEnabled": True, "path": "/metrics", "allowAnonymousLocal": True, "allowAnonymousPrivate": True,
           "allowAnonymousExternal": False, "includeRuntime": False, "includeWiki": True}
# What the last export published (scripts/wiki-export.py writes it to the branch the wiki pulls; read anonymously).
EXPORT_MANIFEST = "https://git.doku-lab.net/Homelab/homelab-iac/raw/branch/wiki/.wiki-export.json"
ROOT = Path(__file__).resolve().parent.parent
# The site's theme (TASK-129, docs/guides/wiki.md "Theme"): Wiki.js's supported theme settings (PUT
# /_api/sites/{site}/theme, merged onto what is stored), every colour taken from the shared tokens by name, and the
# adapter services/wiki/theme.css (generated tokens block, scripts/theme.py) as injectCSS for what the settings
# cannot reach. Solid buttons draw a white label on the primary and secondary colours (frontend WBtn.vue), so those two
# are tones a white label reads on (tests/theme.py checks every pair); links and the page title in the dark theme come
# from the adapter. No highlight.js theme: code takes the palette the adapter sets. Inter is the first face of the
# tokens' sans stack that Wiki.js ships (Geist is not offered).
THEME_TOKENS = ROOT / "services/_shared/theme/tokens.json"
THEME_CSS = ROOT / "services/wiki/theme.css"
THEME_COLORS = {"colorPrimary": "fg-disabled", "colorSecondary": "surface-active", "colorAccent": "warning",
                "colorHeader": "canvas", "colorSidebar": "sidebar"}
THEME_SETTINGS = {"dark": True, "codeBlocksTheme": "", "baseFont": "inter", "contentFont": "inter"}
# Settings a version does not have: sent only from the first version they were read in (the schema of 3.5.0 has no
# underlineLinks; a key it does not know would be stored but never read back, so every run would rewrite it).
THEME_SINCE = {"underlineLinks": ((3, 8, 1), True)}
# The site's Markdown options (editors.markdown.config, merged onto what is stored by PUT /_api/sites/{site}; the
# renderer reads them in frontend/src/renderers/markdown.js of Wiki.js 3.8.1). The repository's Markdown is written for
# CommonMark/GFM as Forgejo reads it; each option below is the value that reads it the same way, with what the source
# says the other value does (docs/guides/wiki.md, "Markdown options"):
# - lineBreaks: markdown-it's `breaks`, a single newline inside a paragraph becomes <br>. Git and Forgejo read it as a
#   space; the sources wrap at about 120 columns, so on, every wrap showed as a break.
# - underline: modules/markdown-it-underline.js renders emphasis written `_text_` as <u> instead of <em>.
# - wikiLinks: modules/markdown-it-wikilinks.js takes `[[Page]]` as a link to /page; Forgejo shows the text.
# - typographer: off as by default; on, it rewrites quotes and dashes (`--` to an en dash) that Git shows as written.
# - allowHTML, linkify: on as by default, and kept on: the export writes a table cell's code as an HTML <code> element
#   (for_the_wiki), and a bare URL is a link on Forgejo too (GFM autolinks).
# Left to the site: multimdTable (guide, "Verifying the rendered pages": no exported page depends on it), quotes (used
# only by the typographer), tabWidth and minimap (the editor), cjkFriendly and inlineMath (syntax the sources do not use).
MARKDOWN = {"lineBreaks": False, "underline": False, "wikiLinks": False, "typographer": False, "allowHTML": True, "linkify": True}
SSO_NAME = "Authentik"
SSO_GROUP = "Administrators"  # Authentik lets only homelab-admins in; whoever signs in administers the wiki


def sso_config(secret):
    return {
        "clientId": "wiki", "clientSecret": secret, "issuer": "https://auth.doku-lab.net/application/o/wiki/",
        "useDiscovery": True, "scopes": "openid profile email", "idClaim": "sub", "emailClaim": "email",
        "displayNameClaim": "name", "mapGroups": False,
    }


class Stop(Exception):
    pass


class Wiki:
    def __init__(self, base=BASE):
        self.base = base
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.site = None
        self.read_only = False  # set by verify after the sign-in: from then on anything but a GET is refused here

    def call(self, method, path, body=None, expect=(200,)):
        if self.read_only and method != "GET":
            raise Stop(f"{method} {path.split('?')[0]}: refused, this command only reads")
        return self.send(method, path, body, expect)

    def send(self, method, path, body=None, expect=(200,)):
        data = None if body is None else json.dumps(body).encode()
        headers = {"Accept": "application/json", **({"Content-Type": "application/json"} if data is not None else {})}
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(request, timeout=120) as response:
                status, text = response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            status, text = error.code, error.read().decode(errors="replace")
        try:
            answer = json.loads(text) if text else None
        except ValueError:
            answer = None
        if status not in expect:
            message = answer.get("message") if isinstance(answer, dict) else text[:200]
            raise Stop(f"{method} {path.split('?')[0]}: HTTP {status} {message}")
        return answer

    def sign_in(self, password):
        self.site = self.call("GET", "/_api/sites/" + self.base.split("//")[1])["id"]
        answer = self.call("PUT", f"/_api/sites/{self.site}/auth/login",
                           {"strategyId": LOCAL_STRATEGY, "username": ADMIN, "password": password})
        if not answer.get("authenticated"):
            raise Stop(f"the wiki did not accept the local administrator ({answer.get('nextAction')})")

    def git_target(self):
        storage = self.call("GET", f"/_api/sites/{self.site}/storage")
        return storage, next(t for t in storage["targets"] if t["module"] == "git")

    def action(self, target, name):
        return self.call("POST", f"/_api/sites/{self.site}/storage/targets/{target['id']}/actions/{name}").get("message", "")

    def page_count(self):
        return int(self.call("GET", "/_api/system/info").get("pagesTotal") or 0)


def differs(current, wanted):
    return {k: v for k, v in wanted.items() if current.get(k) != v}


def configure_site(wiki):
    current = wiki.call("GET", f"/_api/sites/{wiki.site}")
    change = differs(current, SITE)
    if change:
        wiki.call("PUT", f"/_api/sites/{wiki.site}", change)
    return f"site: {'updated ' + ', '.join(change) if change else 'unchanged'}"


def version_of(text):
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?", str(text or "").strip())
    return tuple(int(part) for part in match.groups()) if match else None


def theme(version):
    """The theme the site should have, for a wiki of this version (None: unknown, so no version-bound setting)."""
    color = json.loads(THEME_TOKENS.read_text())["color"]
    wanted = {**THEME_SETTINGS, **{key: color[token] for key, token in THEME_COLORS.items()}, "injectCSS": THEME_CSS.read_text()}
    for key, (since, value) in THEME_SINCE.items():
        if version is not None and version >= since:
            wanted[key] = value
    return wanted


def configure_theme(wiki, apply=True):
    version = version_of((wiki.call("GET", "/_api/system/info") or {}).get("currentVersion"))
    wanted = theme(version)
    current = (wiki.call("GET", f"/_api/sites/{wiki.site}") or {}).get("theme") or {}
    change = differs(current, wanted)
    shown = ", ".join(f"{k} ({len(v)} bytes)" if k == "injectCSS" else f"{k}={v!r}" for k, v in sorted(change.items()))
    skipped = [k for k in THEME_SINCE if k not in wanted]
    note = f"; not on {'.'.join(map(str, version)) if version else 'an unknown version'}: {', '.join(skipped)}" if skipped else ""
    if not change:
        return f"theme: unchanged ({len(wanted)} settings{note})"
    if not apply:
        return f"theme: would update {shown}{note}"
    wiki.call("PUT", f"/_api/sites/{wiki.site}/theme", change)
    left = differs((wiki.call("GET", f"/_api/sites/{wiki.site}") or {}).get("theme") or {}, wanted)
    if left:
        raise Stop(f"theme: the wiki did not keep {', '.join(sorted(left))} (read back after the update)")
    return f"theme: updated {', '.join(sorted(change))}, read back{note}"


def site_editors(wiki):
    return (wiki.call("GET", f"/_api/sites/{wiki.site}") or {}).get("editors") or {}


def first_change(held, sent, at="editors"):
    """The first key (dotted, in sorted order) where two JSON values differ; None when they are equal."""
    if isinstance(held, dict) and isinstance(sent, dict):
        for key in sorted(set(held) | set(sent)):
            if key not in held or key not in sent:
                return f"{at}.{key}"
            found = first_change(held[key], sent[key], f"{at}.{key}")
            if found:
                return found
        return None
    return None if held == sent else at


def save_editors(wiki, editors):
    """The site's `editors` as they were, to .local/ (mode 0600: site state, no secret), so that a change can be put
    back with `markdown --restore <file> --apply`. Returns the path as printed."""
    BACKUPS.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    for number in range(100):
        path = BACKUPS / f"wiki-editors-{stamp}{'-' + str(number) if number else ''}.json"
        try:
            handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(handle, "w") as file:
            json.dump({"site": wiki.site, "saved": stamp, "editors": editors}, file, indent=1, sort_keys=True)
            file.write("\n")
        return os.path.relpath(path) if Path.cwd() in path.parents else str(path)  # usable as given, from where it ran
    raise Stop("markdown: no free name for the copy of the site's editors under .local/")


def put_editors(wiki, editors, what):
    """The whole `editors` object, saved first, then sent and read back: correct whether the server merges the update
    onto what it holds (Wiki.js 3.8.1 models/sites.ts updateSite: lodash mergeWith, read in the source) or replaces it."""
    saved = save_editors(wiki, site_editors(wiki))
    try:
        wiki.call("PUT", f"/_api/sites/{wiki.site}", {"editors": editors})
    except Stop as stop:
        raise Stop(f"{what}: the update was refused ({stop}); what the wiki held before is in {saved}") from None
    differing = first_change(site_editors(wiki), editors)
    if differing:
        raise Stop(f"{what}: the wiki holds other editors than sent, first at {differing} (read back after the update); "
                   f"what it held before is in {saved}: wiki-admin.py markdown --restore {saved} --apply")
    return saved


def configure_markdown(wiki, apply=True):
    """The site's Markdown options as MARKDOWN says. Reads the site's whole `editors`, changes only the keys of
    editors.markdown.config that differ, sends the whole object back (after a copy of the old one to .local/) and
    requires to read back exactly what it sent. A stored render keeps the options it was made with: `rerender`."""
    held = site_editors(wiki)
    config = ((held.get("markdown") if isinstance(held, dict) else None) or {}).get("config")
    if not held or not isinstance(config, dict) or not config:
        # Not filled in: a site without them is not the one this was written against, and sending a nearly empty
        # object could replace what the server holds. Nothing is sent and no copy is written.
        raise Stop("markdown: the site answers no editors.markdown.config (the wiki's version or its answer is not the "
                   "expected one): nothing sent")
    wanted = json.loads(json.dumps(held))
    config = wanted["markdown"]["config"]
    change = differs(config, MARKDOWN)
    if not change:
        return f"markdown: unchanged ({len(MARKDOWN)} options)"
    shown = ", ".join(f"{k}={v!r}" for k, v in sorted(change.items()))
    if not apply:
        return f"markdown: would update {shown}"
    config.update(change)
    saved = put_editors(wiki, wanted, "markdown")
    return (f"markdown: updated {', '.join(sorted(change))}, read back; the editors before are in {saved}; the stored renders "
            "still have the old options: run `wiki-admin.py rerender --apply` (make wiki-rerender-apply)")


def restore_markdown(wiki, file, apply=True):
    """Puts back the `editors` a Markdown update saved (its file under .local/), whole, read back like the update. Only a
    copy of ours is taken: a file named wiki-editors-*.json directly in the copies folder, not a link."""
    given = Path(file)
    if (given.is_symlink() or not re.fullmatch(r"wiki-editors-[0-9A-Za-z-]+\.json", given.name)
            or given.resolve().parent != BACKUPS.resolve()):
        raise Stop(f"markdown: {file} is not one of the copies in {BACKUPS} (wiki-editors-*.json, not a link)")
    try:
        saved = json.loads(Path(file).read_text())
        editors = saved["editors"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise Stop(f"markdown: {file} is not a copy of the site's editors ({error.__class__.__name__})") from None
    if not isinstance(editors, dict) or saved.get("site") != wiki.site:
        raise Stop(f"markdown: {file} holds the editors of site {saved.get('site')!r}, this wiki's is {wiki.site!r}")
    differing = first_change(site_editors(wiki), editors)
    if not differing:
        return f"markdown: the site's editors already are those of {file}"
    if not apply:
        return f"markdown: would put back the editors of {file} (they differ first at {differing})"
    before = put_editors(wiki, editors, "markdown")
    return f"markdown: put back the editors of {file}, read back; the editors before are in {before}"


RENDER_REFUSED = {
    401: "the administrator's session was refused: sign in again",
    403: "the administrator may not edit that page",
    404: "the page is no longer in the wiki",
    429: "the render route's rate limit: run again later (it queues every page again)",
    503: "no Puppeteer extension: use Administration → Utilities → Rerender All Pages instead",
}


def rerender(wiki, apply=True, tree=None, every=False):
    """The export's pages (or, with every=True, every page the tree lists) rendered again from their stored source,
    through the wiki's render queue: POST /_api/sites/{site}/pages/{id}/render, one per page, which the source says
    answers 202 and renders one page at a time in a headless browser (read in the 3.8.1 source, not observed)."""
    if every:
        ids, offset = [], 0
        while True:
            items = wiki.call("GET", f"/_api/sites/{wiki.site}/tree?types=page&depth={TREE_DEPTH}&limit={TREE_LIMIT}&offset={offset}") or []
            ids += [item["id"] for item in items if item.get("type", "page") == "page" and item.get("id")]
            if len(items) < TREE_LIMIT:
                break
            offset += TREE_LIMIT
        which, absent = "page(s) of the wiki", 0
    else:
        exported_pages, _ = export_tree(tree)
        ids, absent = [], 0
        for path in sorted(exported_pages):
            page = page_of(wiki, path)
            # The path read back guards against queuing another page, as verify does.
            if isinstance(page, dict) and page.get("id") and str(page.get("path", path)).strip("/") in (path, "" if path == "home" else path):
                ids.append(page["id"])
            else:
                absent += 1
        which = "page(s) of the export" + (f" ({absent} not in the wiki: run `make wiki-sync` first)" if absent else "")
    if not apply:
        return f"rerender: would queue {len(ids)} {which}"
    for number, page in enumerate(ids, 1):
        try:
            wiki.call("POST", f"/_api/sites/{wiki.site}/pages/{page}/render", expect=(202,))
        except Stop as stop:
            code = re.search(r"HTTP (\d+)", str(stop))
            reason = RENDER_REFUSED.get(int(code.group(1)), "") if code else ""
            raise Stop(f"rerender: {number - 1} of {len(ids)} page(s) queued, then {stop}" + (f": {reason}" if reason else "")) from None
    return (f"rerender: {len(ids)} {which} queued; the queue renders one page at a time: run `make wiki-verify` once "
            "`make wiki-status` shows no job running")


def configure_security(wiki):
    """Traefik ends TLS: the wiki must believe the forwarded scheme and address, or it builds http:// callback
    addresses and counts every visitor as the same client."""
    current = wiki.call("GET", "/_api/system/security")
    change = differs(current, SECURITY)
    if change:
        wiki.call("PUT", "/_api/system/security", {**current, **change})
    return f"security: {'updated ' + ', '.join(change) if change else 'unchanged'}"


def configure_metrics(wiki):
    current = wiki.call("GET", "/_api/system/metrics") or {}
    change = differs(current, METRICS)
    if change:
        # The whole object, as configure_security does: nothing says the endpoint takes a partial one.
        wiki.call("PUT", "/_api/system/metrics", {**current, **change})
    return f"metrics: {'updated ' + ', '.join(sorted(change)) if change else 'unchanged'} ({METRICS['path']}, anonymous from private addresses)"


def exported():
    """The manifest of the last export: its page count and the commit of each repository (None when unreadable)."""
    try:
        with urllib.request.urlopen(EXPORT_MANIFEST, timeout=30) as response:
            return json.loads(response.read().decode())
    except (OSError, ValueError):
        return None


def configure_storage(wiki):
    storage, target = wiki.git_target()
    # The API masks nothing here but the password, which is empty: the whole configuration can be compared.
    same = (not differs(storage, STORAGE) and target["isEnabled"] and not differs(target.get("config") or {}, GIT)
            and (target.get("contentTypes") or {}).get("activeTypes") == GIT_CONTENT)
    if not same:
        wiki.call("PUT", f"/_api/sites/{wiki.site}/storage", {
            **STORAGE, "targets": [{"id": target["id"], "isEnabled": True, "contentTypes": {"activeTypes": GIT_CONTENT}, "config": GIT}]})
    return f"storage: {'unchanged' if same else 'Git target set to pull ' + GIT['branch']}"


def configure_sso(wiki, secret):
    groups = {g["name"]: g["id"] for g in wiki.call("GET", "/_api/groups")}
    wanted = {"displayName": SSO_NAME, "isEnabled": True, "registration": True, "allowedEmailRegex": "",
              "autoEnrollGroups": [groups[SSO_GROUP]], "config": sso_config(secret)}
    existing = [s for s in wiki.call("GET", "/_api/authentication/strategies") if s["module"] == "oidc" and s["displayName"] == SSO_NAME]
    if existing:
        strategy = existing[0]["id"]
        # The secret is masked when read back, so the strategy is rewritten every time: same result.
        wiki.call("PUT", f"/_api/authentication/strategies/{strategy}", wanted)
        state = "updated"
    else:
        strategy = wiki.call("POST", "/_api/authentication/strategies", {"module": "oidc", **wanted})["id"]
        state = "created"
    offered = [{"id": LOCAL_STRATEGY, "order": 0, "isVisible": True}, {"id": strategy, "order": 1, "isVisible": True}]
    wiki.call("PUT", f"/_api/sites/{wiki.site}", {"authStrategies": offered})
    return f"sign-in: Authentik {state}, offered beside the local sign-in (callback {wiki.base}/_api/auth/{strategy}/callback)"


def pull(wiki):
    _, target = wiki.git_target()
    message = wiki.action(target, "sync")
    before = wiki.page_count()
    if "Import Everything" in message or before == 0:
        # First contact with the branch: the wiki takes the remote as it stands and waits to be told to import.
        message = wiki.action(target, "importAll")
    for _ in range(30):
        time.sleep(2)
        count = wiki.page_count()
        if count and count == before:
            break
        before = count
    return f"storage: {message.split('.')[0].strip()}; {wiki.page_count()} pages"


def status(wiki):
    storage, target = wiki.git_target()
    health = wiki.call("GET", f"/_api/sites/{wiki.site}/storage/status")
    state = next(t["state"]["status"] for t in health["targets"] if t["id"] == target["id"])
    strategies = [f"{s['displayName']} ({s['module']}, {'on' if s['isEnabled'] else 'off'})" for s in wiki.call("GET", "/_api/authentication/strategies")]
    config = target.get("config") or {}
    pages, manifest = wiki.page_count(), exported()
    if manifest:
        commit = next((r["commit"][:12] for r in manifest["repositories"] if r["repository"] == "Homelab/homelab-iac"), "?")
        held = "the same" if pages == manifest["pages"] else "DIFFERENT: the pull is stale or failed, or pages were made in the wiki"
        pages = f"{pages}; the export of {commit} holds {manifest['pages']} ({held})"
    metrics = wiki.call("GET", "/_api/system/metrics") or {}
    jobs = int((wiki.call("GET", "/_api/system/info") or {}).get("activeWorkers") or 0)  # the render queue's drain among them
    return (f"pages: {pages}\njobs running: {jobs}\nmetrics endpoint: {'on at ' + str(metrics.get('path')) if metrics.get('isEnabled') else 'off'}\nGit storage: {'enabled' if target['isEnabled'] else 'disabled'}, {state}, "
            f"{config.get('syncMode')} {config.get('branch')} every {storage.get('syncInterval')}\nsign-in: {', '.join(strategies)}")


# ── verify (TASK-111): the pages as the wiki holds them, compared with the export ──────────────────────────────────────
# What Wiki.js 3.5.0 offers for it (docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics.md):
# - the list of pages is the tree (GET /_api/sites/{site}/tree, types=page, depth ≤ 10, limit ≤ 1000 per request);
#   GET /_api/sites/{site}/pages is not implemented and always answers [];
# - one page is GET /_api/sites/{site}/pages/{hash of its path}?withContent=true: its title, the stored source
#   (`content`) and the stored render (`render`), the HTML the server keeps. The server has no Markdown renderer: the
#   render of a page imported from Git is produced in a headless browser by the render queue, so a new page has an
#   empty render until that runs, and a changed page keeps the previous render until then. `verify` checks that
#   stored render; what a reader's browser draws from it (a diagram block, the page's scripts) is not checked.
VERIFY_REPORT = Path(__file__).resolve().parent.parent / ".local/wiki-verify.json"
BACKUPS = VERIFY_REPORT.parent  # .local/: the copies of the site's editors a Markdown update or restore saves first
TREE_DEPTH, TREE_LIMIT = 10, 1000
FRONT_MATTER = re.compile(r"\A---\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|\Z)")
LEADING_H1 = re.compile(r"\A#[ \t]+(.+?)[ \t#]*(?:\r?\n|\Z)")
LEADING_SETEXT_H1 = re.compile(r"\A([^\r\n]+)\r?\n=+[ \t]*(?:\r?\n|\Z)")  # storageFiles.ts, after the ATX form
MD_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
MD_LINK = re.compile(r"(?<!!)\[((?:[^\[\]\n]|\[[^\]\n]*\])*)\]\(<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\)")
FENCE = re.compile(r"^ *(`{3,}|~{3,})")
PIPE_ROW = re.compile(r"^\s*\|.*\|\s*$")
# The kinds of difference, in the order they are reported. The rendering defects are those the export can produce:
# it writes tables, fenced blocks (Mermaid among them), front matter and links; it writes no image and no admonition.
KINDS = {
    "missing": "an exported page the wiki does not have",
    "extra": "a wiki page outside the export",
    "folder-without-page": "a folder of the wiki's tree with no page at its own path: the menu links a folder to that path "
                           "(navigationAutomation.ts, folderCreated), so the folder's entry answers \"This page does not exist "
                           "yet\". The export writes an index for every folder it creates (folder_indexes), so this is a folder "
                           "an earlier export left behind (its pages gone, the folder and its menu item kept)",
    "manifest": "the export's manifest does not count the files of the branch",
    "title": "the title differs from the export's",
    "source": "the stored source differs from the export (the pull did not apply)",
    "not-rendered": "no stored render (the render queue has not run: it needs the Puppeteer extension)",
    "render": "the stored render's headings, table cells, code blocks or links differ from the export (stale or wrong)",
    "table-as-text": "a table left as pipe text",
    "fence-as-text": "a fenced block left as backticks",
    "frontmatter-as-text": "front matter shown as text",
    "mermaid-not-drawn": "a Mermaid fence outside a diagram block, or the block's markers shown as text (the diagram itself is drawn "
                         "in the reader's browser: the stored render holds the block and its source, never the drawing)",
    "unresolved-link": "a relative link that leads to no page",
    "soft-break": "the stored render's paragraphs or list items hold more line breaks (<br>) than the stored source "
                  "asks for there (a line ending in two spaces or a backslash, or a <br> tag, outside tables and code): a "
                  "plain newline rendered as a break, the site's Markdown option lineBreaks on (or the render made while "
                  "it was). Counted per page and kind of container (p, li), not placed: the detail gives both counts",
    "text-lost": "text in braces outside code in the export is not in the stored render's text (markdown-it-mdc and markdown-it-attrs "
                 "take `{...}`; the export refuses them in this repository's pages, so this is an SDK page, a page that slipped "
                 "past it or an escape that failed). Approximate: the literal text is searched in the page's text, so another "
                 "copy of it elsewhere hides a loss, and Markdown inside the braces is not compared (reported though shown); "
                 "the line is the export file's",
    "brackets-lost": "a bare pair of square brackets in the stored source, whose text the render holds without its "
                     "brackets (markdown-it-mdc's inline span takes `[text]`; the export escapes such pairs, so this is a "
                     "page exported before it). It sees only pairs bare in the stored source, never an escaped one (see "
                     "escape-not-shown). Approximate: reported only when the render's text holds the pair's text but not "
                     "`[text]` as often as the source holds the pair, so Markdown inside the brackets hides a loss, and so "
                     "does a copy of `[text]` elsewhere; the line is the export file's",
    "escape-not-shown": "an escaped pair `\\[text\\]` of the stored source (as the export writes it) whose text the render "
                        "holds without the brackets: the escape did not render as brackets. Approximate as brackets-lost: "
                        "reported only when the render's text holds the pair's text but not `[text]` as often as the "
                        "source holds the pair, so Markdown inside the pair, or another copy of `[text]`, hides a failure; "
                        "the line is the export file's",
}


def path_hash(path):
    """Wiki.js's generatePathHash (backend/helpers/common.ts, cyrb53, seed 0): how a page is addressed in the API, from
    its path without a leading slash, `home` for the home page. 32-bit JavaScript arithmetic over UTF-16 code units."""
    mask, h1, h2 = 0xFFFFFFFF, 0xDEADBEEF, 0x41C6CE57
    data = path.encode("utf-16-le")
    for i in range(0, len(data), 2):
        ch = data[i] | data[i + 1] << 8
        h1, h2 = ((h1 ^ ch) * 2654435761) & mask, ((h2 ^ ch) * 1597334677) & mask
    h1 = ((h1 ^ (h1 >> 16)) * 2246822507) & mask
    h1 ^= ((h2 ^ (h2 >> 13)) * 3266489909) & mask
    h2 = ((h2 ^ (h2 >> 16)) * 2246822507) & mask
    h2 ^= ((h1 ^ (h1 >> 13)) * 3266489909) & mask
    return format((h2 & 0x1FFFFF) * 4294967296 + h1, "x")


def plain(text):
    """Markdown inline text, roughly as the render shows it: link labels, and no raw HTML tag outside a code span. What is
    compared is only its letters and numbers (words), so emphasis, escapes and autolink brackets do not count."""
    parts = re.split(r"(`+[^`]*`+)", MD_LINK.sub(lambda m: m.group(1), text))
    text = "".join(part if part.startswith("`") else html.unescape(re.sub(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>", "", part))
                   for part in parts)
    return " ".join(text.split())


def words(text):
    return re.sub(r"[\W_]+", "", text).casefold()


def same_link(href):
    return urllib.parse.unquote(href.strip())


def table_cells(line):
    """The cells of a table row as the export means them: split at each `|` that is neither escaped nor in a code span."""
    cells, cell, ticks, text, at = [], "", 0, line.strip()[1:-1], 0
    while at < len(text):
        char = text[at]
        if char == "\\" and at + 1 < len(text):
            cell, at = cell + text[at:at + 2], at + 2
            continue
        if char == "`":
            run = len(text[at:]) - len(text[at:].lstrip("`"))
            ticks = 0 if ticks == run else ticks or run
            cell, at = cell + text[at:at + run], at + run
            continue
        if char == "|" and not ticks:
            cells.append(cell)
            cell = ""
        else:
            cell += char
        at += 1
    return cells + [cell]


def markdown_items(source):
    """What the render of this Markdown must hold: its headings, table cell texts, code block texts and link targets."""
    items = {"headings": [], "cells": [], "code": [], "links": set()}
    fence, code, columns, row = None, [], 0, 0
    for line in source.split("\n"):
        opening = FENCE.match(line)
        if fence:
            if opening and opening.group(1)[0] == fence[0] and len(opening.group(1)) >= len(fence) and not line.strip(" `~"):
                items["code"].append(" ".join("\n".join(code).split()))
                fence, code = None, []
            else:
                code.append(line)
            continue
        if opening:
            fence = opening.group(1)
            continue
        heading = MD_HEADING.match(line)
        if heading:
            items["headings"].append(plain(heading.group(2)))
        elif PIPE_ROW.match(line):
            # A table as markdown-it reads it: the header fixes the columns, the row under it is the delimiter, and a
            # body row is cut or padded to the header's width.
            cells = [plain(cell) for cell in table_cells(line)]
            row += 1
            if row == 1:
                columns = len(cells)
            if row != 2 or not all(re.fullmatch(r"\s*:?-+:?\s*", cell) for cell in cells):
                items["cells"] += (cells + [""] * columns)[:columns] if row > 1 else cells
        if not PIPE_ROW.match(line):
            row = 0
        for match in MD_LINK.finditer(re.sub(r"`[^`]*`", "", line)):
            items["links"].add(same_link(match.group(2)))
    if fence:  # an unclosed fence runs to the end, as in CommonMark
        items["code"].append(" ".join("\n".join(code).split()))
    return items


class Render(html.parser.HTMLParser):
    """The stored render read for what verify compares: the same items as markdown_items, the text outside code, and
    each Mermaid block with whether a diagram block holds it."""
    VOID = {"area", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
    BLOCK = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th", "tr", "div", "blockquote", "br", "hr", "pre", "table"}

    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.stack, self.capture = [], None
        self.items = {"headings": [], "cells": [], "code": [], "links": set()}
        self.hrefs, self.outside, self.prose, self.mermaid = [], [], [], []
        # <br> in a list item and in any other paragraph, outside tables and code: what a soft line break renders as with
        # lineBreaks. Kept apart so that a break a list item asks for cannot hide a paragraph's unasked one, or back.
        self.breaks = {"li": 0, "p": 0}
        self.feed(text)
        self.close()

    def inside(self, *tags):
        return any(tag in tags for tag, _ in self.stack)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "br" and self.inside("p", "li") and not self.inside("table", "pre", "code"):
            self.breaks["li" if self.inside("li") else "p"] += 1
        if tag in self.BLOCK:
            self.outside.append("\n")
            self.prose.append("\n")
        if tag == "a" and attrs.get("href"):
            self.hrefs.append(attrs["href"])
            self.items["links"].add(same_link(attrs["href"]))
        if tag == "pre" and not self.inside("pre"):
            classes = (attrs.get("class") or "").split()
            if "codeblock-mermaid" in classes:
                self.mermaid.append(any(t.startswith("block-diagram") for t, _ in self.stack))
            self.capture = ("code", [])
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6", "td", "th") and self.capture is None:
            self.capture = ("headings" if tag.startswith("h") else "cells", [])
        if tag not in self.VOID:
            self.stack.append((tag, self.capture))

    def handle_endtag(self, tag):
        if tag in self.VOID or not any(t == tag for t, _ in self.stack):
            return
        while self.stack:
            open_tag, capture = self.stack.pop()
            if open_tag == tag:
                break
        if tag in self.BLOCK:
            self.outside.append("\n")
            self.prose.append("\n")
        if self.capture and (tag == "pre" or tag in ("h1", "h2", "h3", "h4", "h5", "h6", "td", "th")) and not any(
                c is self.capture for _, c in self.stack):
            kind, parts = self.capture
            text = " ".join("".join(parts).split())
            self.items[kind].append(text.rstrip("¶#").rstrip() if kind == "headings" else text)
            self.capture = None

    def handle_data(self, data):
        if self.capture:
            self.capture[1].append(data)
        if not self.inside("pre", "code", "script", "style"):
            self.outside.append(data)
        if not self.inside("table", "pre", "script", "style"):
            self.prose.append("c" if self.inside("code") else data)

    def text(self):
        return "".join(self.outside)

    def prose_text(self):
        """The text outside tables and code blocks, an inline code element as one letter: what a Markdown table left as
        text would show its pipes in. A rendered table's cells are never read (a cell holding `a | b` is no pipe row),
        and a code element does not leave its line's pipes looking bare."""
        return "".join(self.prose)


def expected(raw):
    """A file of the export as the wiki imports it (helpers/storageFiles.ts, deserializePage and takeLeadingH1 with
    stripLeadingH1): its title and the source the page stores."""
    match = FRONT_MATTER.match(raw)
    meta, body = {}, raw
    if match:
        body = raw[match.end():]
        found = re.search(r"(?m)^title:[ \t]*(.+?)[ \t]*$", match.group(1))
        meta["title"] = json.loads(found.group(1)) if found and found.group(1).startswith('"') else (
            found.group(1).strip("'") if found else None)
    body = body.strip()
    heading = LEADING_H1.match(body) or LEADING_SETEXT_H1.match(body)
    title = meta.get("title")
    if heading and heading.group(1).strip():
        title, body = heading.group(1).strip(), (body[heading.end():].strip() or body)
    return title, body


def export_tree(directory):
    """Wiki path -> file text, for every page of an exported tree (README.md at the root is the home page), and the
    manifest."""
    root, pages = Path(directory), {}
    for file in sorted(root.rglob("*.md")):
        relative = file.relative_to(root).as_posix()
        if any(part.startswith(".") for part in relative.split("/")):
            continue  # the wiki ignores dotfiles and dot folders (.git included)
        path = relative[:-3]
        pages["home" if path == "README" else path] = file.read_text()
    manifest_file = root / ".wiki-export.json"
    manifest = json.loads(manifest_file.read_text()) if manifest_file.is_file() else None
    return pages, manifest


def fetch_export(directory):
    """The branch the wiki pulls, read anonymously (the repository is public), into directory."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("WIKI_", "SSO_"))}
    env["GIT_TERMINAL_PROMPT"] = "0"
    done = subprocess.run(["git", "-c", "credential.helper=", "clone", "--quiet", "--depth", "1", "--branch", GIT["branch"],
                           GIT["repoUrl"], str(directory)], env=env, capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        raise Stop(f"the branch {GIT['branch']} of {GIT['repoUrl']} cannot be read: {done.stderr.strip()[-200:]}")


def wiki_pages(wiki):
    """Every page path the tree lists (read as the administrator, so unpublished pages are listed too)."""
    paths, offset = set(), 0
    while True:
        items = wiki.call("GET", f"/_api/sites/{wiki.site}/tree?types=page&depth={TREE_DEPTH}&limit={TREE_LIMIT}&offset={offset}") or []
        for item in items:
            if item.get("type", "page") == "page":
                paths.add("/".join(part for part in (item.get("folderPath") or "", item["fileName"]) if part))
        if len(items) < TREE_LIMIT:
            return paths
        offset += TREE_LIMIT


def wiki_folders(wiki):
    """Every folder path the tree lists, with the number of entries it holds (childrenCount; None when not given)."""
    folders, offset = {}, 0
    while True:
        items = wiki.call("GET", f"/_api/sites/{wiki.site}/tree?types=folder&depth={TREE_DEPTH}&limit={TREE_LIMIT}&offset={offset}") or []
        for item in items:
            if item.get("type") == "folder":
                path = "/".join(part for part in (item.get("folderPath") or "", item["fileName"]) if part)
                folders[path] = item.get("childrenCount")
        if len(items) < TREE_LIMIT:
            return folders
        offset += TREE_LIMIT


def page_of(wiki, path):
    query = urllib.parse.urlencode({"withContent": "true", "path": path})
    return wiki.call("GET", f"/_api/sites/{wiki.site}/pages/{path_hash(path or 'home')}?{query}", expect=(200, 404))


def link_target(page, href):
    """The page path a link of `page` leads to, or None for a link that is not to a page of this wiki."""
    href = urllib.parse.unquote(href.split("#", 1)[0].split("?", 1)[0])
    if not href or re.match(r"[a-z][a-z0-9+.-]*:|//", href, re.I):
        return None
    path = href.lstrip("/") if href.startswith("/") else posixpath.normpath(posixpath.join(posixpath.dirname(page), href))
    path = re.sub(r"\.md$", "", path.strip("/"))
    if path.startswith("_"):
        return None  # the wiki's own routes (/_assets, /_api, ...)
    return path or "home"


HARD_BREAK = re.compile(r"(?: {2,}|\\)$")


LIST_ITEM = re.compile(r"^(\s*)(?:[-*+]|\d{1,9}[.)])(?:\s+|$)")
QUOTE = re.compile(r"^ {0,3}(?:>[ ]?)+")
THEMATIC = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
DELIMITER_ROW = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")


def table_lines(bodies):
    """The lines of GFM tables (header, delimiter row, rows up to a blank line), with or without outer pipes."""
    found = set()
    for number, body in enumerate(bodies):
        if number and "|" in body and DELIMITER_ROW.match(body) and "|" in bodies[number - 1]:
            found.update((number - 1, number))
            after = number + 1
            while after < len(bodies) and bodies[after].strip():
                found.add(after)
                after += 1
    return found


def hard_breaks(source):
    """The line breaks a Markdown source asks for outside tables and code (fenced, indented or in a code span), per kind
    of container as the render counts them ("li": inside a list item, "p": any other paragraph): a line ending in two
    spaces or a backslash with text on the next line, and each <br> tag. What a render may show as <br> whatever the
    lineBreaks option; any other <br> is a plain newline rendered as a break."""
    count, fence, lines = {"li": 0, "p": 0}, None, source.split("\n")
    bodies = [QUOTE.sub("", line) for line in lines]  # what is inside a blockquote is read as its own text
    tables = table_lines(bodies)
    in_list, indented_code, previous_blank = False, False, True
    for number, line in enumerate(lines):
        opening = FENCE.match(line)
        if fence:
            if opening and opening.group(1)[0] == fence[0] and len(opening.group(1)) >= len(fence) and not line.strip(" `~"):
                fence = None
            continue
        if opening:
            fence = opening.group(1)
            continue
        body = bodies[number]
        blank = not body.strip()
        indent = len(body) - len(body.lstrip(" "))
        if THEMATIC.match(body):  # `* * *`, `- - -`, `___`: a rule, not a list item; it ends a list
            in_list, previous_blank, indented_code = False, True, False
            continue
        item = LIST_ITEM.match(body)
        if item:
            in_list = True
        elif in_list and previous_blank and not blank and indent < 2:
            in_list = False  # a paragraph after a blank line, not indented under the item: the list has ended
        # An indented code block: four spaces after a blank line, outside a list; it goes on while indented or blank.
        if not in_list and not blank and indent >= 4 and (previous_blank or indented_code):
            indented_code = True
        elif not blank:
            indented_code = False
        previous_blank = blank
        if indented_code or blank or number in tables or PIPE_ROW.match(body):
            continue
        kind = "li" if in_list else "p"
        text = re.sub(r"(`+)[^`]*?\1", "", body)
        count[kind] += len(re.findall(r"<br\s*/?>", text, re.I))
        if HARD_BREAK.search(body) and number + 1 < len(lines) and bodies[number + 1].strip():
            count[kind] += 1
    return count


def defects(path, render, pages):
    found = []
    text = render.text()
    if any(PIPE_ROW.match(line) and line.count("|") >= 2 for line in render.prose_text().split("\n")):
        found.append("table-as-text")
    if "```" in text or re.search(r"(?m)^\s*~~~", text):
        found.append("fence-as-text")
    if "editor: markdown" in text or (re.search(r"(?m)^\s*title: ", text) and re.search(r"(?m)^\s*published: ", text)):
        found.append("frontmatter-as-text")
    if not all(render.mermaid) or re.search(r"(?m)^\s*::+block-", text):
        found.append("mermaid-not-drawn")
    unresolved = sorted({t for t in (link_target(path, h) for h in render.hrefs) if t is not None and t not in pages})
    if unresolved:
        found.append(("unresolved-link", unresolved))
    return found


def exporter():
    """scripts/wiki-export.py beside this file, loaded once: verify reads braces with the export's own rules."""
    global _EXPORTER
    if _EXPORTER is None:
        spec = importlib.util.spec_from_file_location("wiki_export", Path(__file__).with_name("wiki-export.py"))
        _EXPORTER = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_EXPORTER)
    return _EXPORTER


_EXPORTER = None


def lost_braces(source, render, offset=0):
    """The texts in braces outside code of the stored source that the render's text does not show, each with its line in
    the export's file (offset: the lines before the stored source, front matter and leading heading). Bounded, and
    approximate: each braced text is searched literally (whitespace collapsed, entities and backslash escapes read as
    the render shows them) in the render's text outside code, as many times as the source holds it; so a page without
    braces outside code is never reported, another copy of the same text elsewhere in the render hides a loss, and
    Markdown inside the braces (emphasis, a link) or a typographer's quotes are reported as lost though shown."""
    shown = " ".join(html.unescape(render.text()).split())
    lost, wanted_so_far = [], {}
    for number, snippet in exporter().brace_forms(source):
        wanted = " ".join(re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", html.unescape(snippet)).split())
        wanted_so_far[wanted] = wanted_so_far.get(wanted, 0) + 1
        if shown.count(wanted) < wanted_so_far[wanted]:
            lost.append({"line": number + offset, "text": snippet})
    return lost


def lost_brackets(source, render, offset=0):
    """The bare bracket pairs of the stored source (the export's own rule, bare_brackets) whose text the render's text
    holds without the brackets, each with its line in the export's file. Bounded as KINDS says: a pair is looked for
    literally (whitespace collapsed, entities and backslash escapes read as the render shows them), and only reported
    when its inner text is shown, so a page whose pairs are all escaped is never reported."""
    shown = " ".join(html.unescape(render.text()).split())
    read = lambda text: " ".join(re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", html.unescape(text)).split())  # noqa: E731
    lost, wanted_so_far = [], {}
    for number, pair in exporter().bare_brackets(source):
        inner = read(pair[1:-1] if pair.endswith("]") else pair[1:])
        wanted = read(pair)
        wanted_so_far[wanted] = wanted_so_far.get(wanted, 0) + 1
        if shown.count(wanted) < wanted_so_far[wanted] and inner and inner in shown:
            lost.append({"line": number + offset, "text": pair})
    return lost


def unshown_escapes(source, render, offset=0):
    """The escaped pairs `\\[…\\]` of the stored source (the export's escaped_brackets) whose text the render's text holds
    without the brackets, each with its line in the export's file; bounded as lost_brackets."""
    shown = " ".join(html.unescape(render.text()).split())
    lost, wanted_so_far = [], {}
    for number, pair in exporter().escaped_brackets(source):
        wanted, inner = " ".join(pair.split()), " ".join(pair[1:-1].split())
        wanted_so_far[wanted] = wanted_so_far.get(wanted, 0) + 1
        if shown.count(wanted) < wanted_so_far[wanted] and inner and inner in shown:
            lost.append({"line": number + offset, "text": pair})
    return lost


def source_offset(raw, source):
    """The number of lines of an export file before the source the wiki stores (front matter and leading heading)."""
    at = raw.find(source)
    return raw[:at].count("\n") if source and at != -1 else 0


def first_difference(export, wiki, key):
    """Where two lists part: their lengths and the first pair that differs (the whole lists would bury it)."""
    at = next((i for i, (a, b) in enumerate(zip(export, wiki)) if key(a) != key(b)), min(len(export), len(wiki)))
    return {"export": len(export), "wiki": len(wiki), "at": at, "export_item": export[at] if at < len(export) else None,
            "wiki_item": wiki[at] if at < len(wiki) else None}


def compare(path, raw, page, pages):
    """The differences of one page: (kind, detail) pairs."""
    title, source = expected(raw)
    out = []
    if " ".join(str(page.get("title") or "").split()) != " ".join(str(title or "").split()):
        out.append(("title", {"wiki": page.get("title"), "export": title}))
    stored = str(page.get("content") or "").replace("\r\n", "\n").strip()
    if stored != source.replace("\r\n", "\n").strip():
        return out + [("source", "the stored source is not the export's")]
    if not str(page.get("render") or "").strip():
        return out + [("not-rendered", "empty render")]
    render = Render(page["render"])
    wanted = markdown_items(source)
    keys = {"headings": words, "cells": words, "code": lambda text: text}
    differing = {key: first_difference(wanted[key], render.items[key], keys[key]) for key in keys
                 if list(map(keys[key], wanted[key])) != list(map(keys[key], render.items[key]))}
    if wanted["links"] - render.items["links"]:
        differing["links"] = {"not in the render": sorted(wanted["links"] - render.items["links"])}
    if differing:
        out.append(("render", differing))
    lost = lost_braces(source, render, source_offset(raw, source))
    if lost:
        out.append(("text-lost", lost))
    lost = lost_brackets(source, render, source_offset(raw, source))
    if lost:
        out.append(("brackets-lost", lost))
    lost = unshown_escapes(source, render, source_offset(raw, source))
    if lost:
        out.append(("escape-not-shown", lost))
    asked = hard_breaks(source)
    unasked = {kind: render.breaks[kind] - asked[kind] for kind in ("p", "li") if render.breaks[kind] > asked[kind]}
    if unasked:
        out.append(("soft-break", {"breaks": render.breaks, "asked": asked, "unasked": unasked}))
    for defect in defects(path, render, pages):
        out.append(defect if isinstance(defect, tuple) else (defect, None))
    return out


def verify(wiki, tree):
    """Compare the wiki with an exported tree. Only reads: after the sign-in, the wiki refuses anything but GET here.
    Returns (summary line, [(path, kind, detail)])."""
    wiki.read_only = True
    exported_pages, manifest = export_tree(tree)
    differences = []
    if not manifest or manifest.get("pages") != len(exported_pages):
        differences.append((".wiki-export.json", "manifest", {"manifest": (manifest or {}).get("pages"), "files": len(exported_pages)}))
    listed = wiki_pages(wiki)
    found = {}
    for path in sorted(exported_pages):
        page = page_of(wiki, path)
        # A 404 answers an error object; the path read back guards against reading another page.
        if isinstance(page, dict) and page.get("id") and str(page.get("path", path)).strip("/") in (path, "" if path == "home" else path):
            found[path] = page
        else:
            differences.append((path, "missing", None))
    held = listed | set(found)  # a page deeper than the tree lists is still found by its path
    for path, page in found.items():
        differences += [(path, kind, detail) for kind, detail in compare(path, exported_pages[path], page, held)]
    differences += [(path, "extra", None) for path in sorted(listed - set(exported_pages))]
    differences += [(folder, "folder-without-page", {"entries": entries}) for folder, entries in sorted(wiki_folders(wiki).items())
                    if folder not in held]
    order = list(KINDS)
    differences.sort(key=lambda d: (order.index(d[1]), d[0]))
    commit = next((r["commit"][:12] for r in (manifest or {}).get("repositories", []) if r.get("repository") == "Homelab/homelab-iac"), "?")
    pages_differing = len({d[0] for d in differences})
    summary = (f"wiki-verify: export of {commit}: {len(exported_pages)} pages, the wiki lists {len(listed)}; stored source and stored "
               f"render checked (not a browser view): {'no difference' if not differences else f'{pages_differing} page(s) differ, {len(differences)} difference(s)'}")
    # A render lands after the import, one page at a time (the render queue): while the wiki runs jobs, a `render` or
    # `not-rendered` difference may be one not yet replaced. Once none runs, what still differs is wrong, not stale.
    active = int((wiki.call("GET", "/_api/system/info") or {}).get("activeWorkers") or 0)
    if active and any(kind in ("render", "not-rendered") for _, kind, _ in differences):
        summary += f"; {active} wiki job(s) running, renders may still be queued: run again when none runs"
    return summary, differences


def verify_options(options):
    """`--json` and `--tree DIR` (an exported tree on disk instead of the branch), each at most once."""
    rest = list(options)
    if "--tree" in rest:
        at = rest.index("--tree")
        if at + 1 >= len(rest) or rest[at + 1].startswith("--"):
            return False
        del rest[at:at + 2]
    return rest in ([], ["--json"])


def valued(options, flag):
    """options without `flag VALUE` (at most once, VALUE not an option); None when the flag has no value."""
    rest = list(options)
    if flag in rest:
        at = rest.index(flag)
        if at + 1 >= len(rest) or rest[at + 1].startswith("--"):
            return None
        del rest[at:at + 2]
    return rest


def markdown_options(options):
    rest = valued(options, "--restore")
    return rest in ([], ["--apply"])


def rerender_options(options):
    rest = valued(options, "--tree")
    return rest is not None and len(set(rest)) == len(rest) and set(rest) <= {"--apply", "--all"} and not (
        "--all" in rest and "--tree" in options)


def run_verify(wiki, args):
    write_json = "--json" in args
    tree = args[args.index("--tree") + 1] if "--tree" in args else None
    with tempfile.TemporaryDirectory(prefix="wiki-verify-") as directory:
        if tree is None:
            tree = Path(directory) / "wiki"
            fetch_export(tree)
        summary, differences = verify(wiki, tree)
    print(summary)
    for path, kind, _ in differences:
        print(f"{path}\t{kind}")
    if write_json:
        VERIFY_REPORT.parent.mkdir(exist_ok=True)
        VERIFY_REPORT.write_text(json.dumps({"summary": summary, "kinds": KINDS, "differences": [
            {"path": path, "kind": kind, "detail": detail} for path, kind, detail in differences]}, indent=2, ensure_ascii=False) + "\n")
        print(f"wiki-verify: details in {VERIFY_REPORT.relative_to(VERIFY_REPORT.parent.parent)}")
    return 1 if differences else 0


def main(argv):
    options = argv[1:]
    if not argv or argv[0] not in ("configure", "sync", "status", "verify", "theme", "markdown", "rerender") or (
            options and not (argv[0] == "verify" and verify_options(options) or argv[0] == "theme" and options == ["--apply"] or
                             argv[0] == "markdown" and markdown_options(options) or argv[0] == "rerender" and rerender_options(options))):
        print(__doc__, file=sys.stderr)
        return 2
    password = os.environ.get("WIKI_ADMIN_PASSWORD")
    secret = os.environ.get("SSO_WIKI_CLIENT_SECRET")
    if not password or (argv[0] == "configure" and not secret):
        print("wiki-admin: set WIKI_ADMIN_PASSWORD (store path /wiki) and, for configure, SSO_WIKI_CLIENT_SECRET (/authentik)", file=sys.stderr)
        return 2
    wiki = Wiki()
    try:
        wiki.sign_in(password)
        if argv[0] == "configure":
            for step in (configure_site, configure_security, configure_metrics, configure_storage, lambda w: configure_sso(w, secret),
                         configure_theme, configure_markdown, pull):
                print(step(wiki))
        elif argv[0] == "sync":
            print(pull(wiki))
        elif argv[0] == "verify":
            return run_verify(wiki, options)
        elif argv[0] in ("theme", "markdown", "rerender"):
            wiki.read_only = "--apply" not in options  # the plan only reads: anything but a GET is refused
            apply = not wiki.read_only
            if argv[0] == "theme":
                print(configure_theme(wiki, apply=apply))
            elif argv[0] == "markdown":
                restore = options[options.index("--restore") + 1] if "--restore" in options else None
                print(restore_markdown(wiki, restore, apply=apply) if restore else configure_markdown(wiki, apply=apply))
            else:
                tree = options[options.index("--tree") + 1] if "--tree" in options else None
                with tempfile.TemporaryDirectory(prefix="wiki-rerender-") as directory:
                    if tree is None and "--all" not in options:
                        tree = Path(directory) / "wiki"
                        fetch_export(tree)
                    print(rerender(wiki, apply=apply, tree=tree, every="--all" in options))
        else:
            print(status(wiki))
    except Stop as stop:
        print(f"wiki-admin: {stop}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
