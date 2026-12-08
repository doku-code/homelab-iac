#!/usr/bin/env python3
"""What a reader's browser shows of the wiki, checked (TASK-111, TASK-129; docs/guides/wiki.md "Verifying the rendered
pages"). `wiki-admin.py verify` compares the stored source and render; this drives a headless Firefox of its own and
reads the page after the wiki's scripts ran: the diagrams drawn, the tables, the code, the theme's colours, the menu's
addresses, and the sign-in.

Usage (the password from the environment, as wiki-verify; never in argv or output):
  scripts/secrets.py run /wiki -- make wiki-browser-check [WIKI_BROWSER_PAGES="docs/guides/wiki …"]
  wiki-browser-check.py [<page path>…]       drives the browser: the default pages (PAGES) and those named
  wiki-browser-check.py --facts <facts.json> evaluates facts recorded by an earlier run, without a browser

It changes nothing in the wiki: GET navigation, plus the one sign-in call (PUT /_api/sites/{site}/auth/login, as
scripts/wiki-admin.py signs in). Firefox runs with a fresh profile under a directory of its own (geckodriver
--profile-root), never the operator's profile, removed on every exit path with the session cookie in it. Geckodriver
listens on a fixed loopback port (PORT): when that is taken the check stops and says so. Standard library only
(WebDriver over HTTP to the installed geckodriver). Writes facts.json and screenshots to .local/wiki-browser/.

FAILS (exit 1) on: a page that does not settle; "This page does not exist" outside the page's content, or no content
or an empty one, on a page or a menu address; a page whose source has a Mermaid fence showing no diagram; a Mermaid
diagram without a drawing; a table whose rows show as pipe text; a code block without its text; a visible backslash
before a bracket; a <br> in a paragraph or list item (a soft line break shown as a break); the theme's four colours (text, link,
code block, table head) differing from the palette; an anonymous visitor not sent to the sign-in; the Authentik
control not leading to the Authentik host. Exit 2: it could not run (no password, no geckodriver, port taken)."""
import base64
import contextlib
import importlib.util
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".local/wiki-browser"
PORT = 4477
AUTHENTIK = os.environ.get("AUTHENTIK_URL", "https://auth.doku-lab.net")
# A diagram, tables, code, prose links: what the checks need to see at least once.
PAGES = ("", "docs/home", "docs/hubs/architecture-map", "docs/guides/wiki")
NOT_FOUND = re.compile(r"this page does not exist", re.I)
# The theme's colours as the page must compute them: what the adapter sets each to (services/wiki/theme.css, dark).
COLOURS = {"text": "ink", "link": "link", "code": "surface-code", "table-head": "table-head"}


class Stop(Exception):
    pass


# ── evaluation: pure, on recorded facts ─────────────────────────────────────────────────────────────────────────────
def palette(root=ROOT):
    """The four colours as hex, from the tokens through the adapter's mapping (the same reading as tests/theme.py)."""
    tokens = json.loads((root / "services/_shared/theme/tokens.json").read_text())
    named = {**tokens["color"], **{f"series-{k}": v for k, v in tokens["series"].items()}}
    css = (root / "services/wiki/theme.css").read_text()
    own = re.sub(r"/\*.*?\*/", "", css.split("/* tokens:end */", 1)[1], flags=re.S)
    mapping = dict(re.findall(r"--content-([a-z0-9-]+): var\(--ct-([a-z0-9-]+)\);", own))
    return {name: named[mapping[prop]].upper() for name, prop in COLOURS.items()}


def hex_colour(css):
    """rgb()/rgba() as the browser computes it → #RRGGBB; None for a transparent or unreadable value."""
    found = re.fullmatch(r"rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)", (css or "").strip())
    if not found or (found.group(4) is not None and float(found.group(4)) == 0):
        return None
    return "#" + "".join(f"{int(found.group(i)):02X}" for i in (1, 2, 3))


def mermaid_pages(paths, root=ROOT):
    """The page paths whose source in this repository holds a Mermaid fence: each must show at least one diagram."""
    return {path for path in paths if path and (root / f"{path}.md").is_file()
            and re.search(r"^ {0,3}(`{3,}|~{3,})\s*mermaid\b", (root / f"{path}.md").read_text(), re.M)}


def no_content(page):
    """Whatever the wiki says about it: a page whose content container is missing or holds no text is not a page."""
    return ("no page content (.page-contents absent): a missing page whose notice the check did not recognise"
            if not page.get("hasContent") else "the page content (.page-contents) holds no text")


def evaluate(facts, colours, authentik=AUTHENTIK, diagram_pages=()):
    """The failures the recorded facts show: [(where, kind, detail)], empty when the wiki reads as it should.
    diagram_pages: the pages whose source has a Mermaid fence, so that a diagram shown some other way does not pass."""
    failures = []
    anonymous = facts.get("anonymous") or {}
    if not anonymous.get("signInShown"):
        failures.append(("/", "anonymous", f"a visitor without a session is not sent to the sign-in (at {anonymous.get('path')!r})"))
    sso = facts.get("sso") or {}
    wanted = urllib.parse.urlsplit(authentik).netloc
    if not sso.get("control"):
        failures.append(("/login", "sso", "no Authentik control on the sign-in page"))
    elif sso.get("host") != wanted:
        failures.append(("/login", "sso", f"the {sso['control']!r} control leads to {sso.get('host')!r}, not {wanted}"))
    seen = {}
    for where, page in sorted((facts.get("pages") or {}).items()):
        where = "/" + where
        if page.get("settled_s") is None:
            failures.append((where, "unsettled", "the page did not settle (its text kept changing or a spinner showed)"))
        if page.get("notFoundOutside"):
            failures.append((where, "not-found", "the wiki answers \"This page does not exist\""))
        elif not page.get("hasContent") or not page.get("contentText"):
            failures.append((where, "no-content", no_content(page)))
        if where[1:] in diagram_pages and not page.get("diagrams") and not page.get("mermaidAsCode"):
            failures.append((where, "diagram", "its source has a Mermaid fence, the page shows no diagram block"))
        if page.get("diagrams", 0) > page.get("drawn", 0) or page.get("mermaidAsCode", 0):
            errors = "; ".join(page.get("diagramErrors") or [])
            failures.append((where, "diagram", f"{page.get('drawn', 0)} of {page.get('diagrams', 0)} diagram(s) drawn, "
                                               f"{page.get('mermaidAsCode', 0)} Mermaid fence(s) shown as code" + (f": {errors}" if errors else "")))
        if page.get("pipeRows"):
            failures.append((where, "pipe-table", f"{page['pipeRows']} line(s) of pipe text: a table not rendered as one"))
        if page.get("emptyCode"):
            failures.append((where, "empty-code", f"{page['emptyCode']} code block(s) without text"))
        if page.get("backslashBrackets"):
            failures.append((where, "backslash", f"{page['backslashBrackets']} visible backslash(es) before a bracket"))
        if page.get("paragraphBreaks"):
            failures.append((where, "soft-break", f"{page['paragraphBreaks']} line break(s) inside paragraphs: the site's "
                                                  "lineBreaks on, or a render made while it was (make wiki-rerender-apply)"))
        for name, value in (page.get("colours") or {}).items():
            if value is not None:
                seen.setdefault(name, []).append((where, value))
    for name, expected in colours.items():
        observed = seen.get(name)
        if not observed:
            failures.append(("(pages)", "colour", f"no page showed a {name} to read its colour: add a page that has one"))
            continue
        for where, value in observed:
            if hex_colour(value) != expected.upper():
                failures.append((where, "colour", f"{name} is {value} ({hex_colour(value)}), the palette says {expected.upper()}"))
    for where, page in sorted((facts.get("menu") or {}).items()):
        if page.get("settled_s") is None:
            failures.append((f"menu {where}", "unsettled", "the menu address did not settle"))
        if page.get("notFoundOutside"):
            failures.append((f"menu {where}", "not-found", "the menu address answers \"This page does not exist\""))
        elif not page.get("hasContent") or not page.get("contentText"):
            failures.append((f"menu {where}", "no-content", no_content(page)))
    if not facts.get("menu"):
        failures.append(("(menu)", "menu", "the side menu held no address to check"))
    return failures


def report(facts, colours, diagram_pages=()):
    failures = evaluate(facts, colours, diagram_pages=diagram_pages)
    lines = [f"FAIL {where}: {kind}: {detail}" for where, kind, detail in failures]
    counts = f"{len(facts.get('pages') or {})} page(s), {len(facts.get('menu') or {})} menu address(es)"
    lines.append(f"wiki-browser-check: {'FAIL, ' + str(len(failures)) + ' problem(s)' if failures else 'PASS'}: {counts}")
    return lines, bool(failures)


# ── the driven part: geckodriver over HTTP ───────────────────────────────────────────────────────────────────────────
FACTS = r"""
const root = document.querySelector('.page-contents') || document.body;
const all = (s) => [...root.querySelectorAll(s)];
const css = (el, p) => el ? getComputedStyle(el)[p] : null;
const prose = all('p, li, td, th, h1, h2, h3, h4, blockquote').filter(e => !e.closest('pre, code, block-diagram'));
const texts = [];
const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
while (walker.nextNode()) { const n = walker.currentNode; if (!n.parentElement.closest('pre, code, block-diagram, script, style')) texts.push(n.nodeValue); }
const diagrams = all('block-diagram');
const code = all('pre').filter(p => !p.closest('block-diagram'));
// The wiki's own notice is outside the page's content: a page that quotes the sentence is not a missing page.
const outside = [];
const around = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
while (around.nextNode()) { const n = around.currentNode; if (!n.parentElement.closest('.page-contents, script, style')) outside.push(n.nodeValue); }
const lines = (e, drop) => { const c = e.cloneNode(true); c.querySelectorAll(drop).forEach(x => x.remove()); return c.textContent.split('\n'); };
return {
  path: location.pathname, title: document.title,
  hasContent: !!document.querySelector('.page-contents'),
  contentText: (document.querySelector('.page-contents') || {innerText: ''}).innerText.trim().length,
  notFoundOutside: /this page does not exist/i.test(outside.join(' ').replace(/\s+/g, ' ')),
  diagrams: diagrams.length,
  drawn: diagrams.filter(d => (d.shadowRoot && d.shadowRoot.querySelector('svg')) || d.querySelector('svg')).length,
  diagramErrors: diagrams.map(d => d.shadowRoot && d.shadowRoot.querySelector('.error')).filter(e => e).map(e => e.textContent.trim().slice(0, 120)),
  mermaidAsCode: code.filter(p => p.matches('pre.codeblock-mermaid')).length,
  pipeRows: all('p, li').filter(e => !e.closest('pre, table, block-diagram'))
    .flatMap(e => lines(e, e.matches('li') ? 'pre, code, table, ul, ol, p, block-diagram' : 'code')).filter(l => /^\s*\|.*\|\s*$/.test(l)).length,
  tables: all('table').length,
  code: code.length,
  emptyCode: code.filter(p => !p.textContent.trim()).length,
  backslashBrackets: (texts.join('\n').match(/\\[\[\]]/g) || []).length,
  paragraphBreaks: all('p br, li br').filter(b => !b.closest('table, pre, code')).length,
  colours: {
    text: css(root, 'color'),
    link: css(prose.map(e => e.querySelector('a[href]')).find(a => a), 'color'),
    code: css(code[0], 'backgroundColor'),
    'table-head': css(all('thead')[0], 'backgroundColor'),
  },
};
"""
SETTLE = ("return [document.body ? document.body.innerText.length : 0, [...document.querySelectorAll("
          "'.q-spinner, .q-loading, .q-inner-loading')].filter(e => e.offsetParent !== null).length]")
# blocks/block-diagram/component.js (3.8.1) is a LitElement: it draws into its open shadow root; light DOM counted too.
PENDING_DIAGRAMS = ("return [...document.querySelectorAll('block-diagram')].filter(d => !((d.shadowRoot && "
                    "d.shadowRoot.querySelector('svg, .error')) || d.querySelector('svg'))).length")
SIGN_IN = """const [host, strategy, user, password, done] = arguments;
fetch('/_api/sites/' + host).then(r => r.json()).then(site =>
  fetch('/_api/sites/' + site.id + '/auth/login', {method: 'PUT', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({strategyId: strategy, username: user, password})}))
  .then(r => r.json()).then(a => done({authenticated: !!a.authenticated, next: a.nextAction || null}))
  .catch(e => done({error: String(e.name || 'error')}));"""
SSO_CLICK = """const el = [...document.querySelectorAll('button, a, [role=button], .q-item, .q-btn')]
  .find(e => /authentik/i.test(e.innerText || e.getAttribute('aria-label') || ''));
if (!el) return null; const t = (el.innerText || el.getAttribute('aria-label')).trim().replace(/\\s+/g, ' ').slice(0, 60); el.click(); return t;"""
MENU = ("return [...new Set([...document.querySelectorAll('.q-drawer a[href], aside a[href], nav a[href]')]"
        ".map(a => a.getAttribute('href')))].filter(h => h && /^\\/(?!_|login|logout)/.test(h))")


# What geckodriver and Firefox need from the environment, and nothing else: not WIKI_ADMIN_PASSWORD, nor any other
# value a `secrets.py run` exports (the password reaches the page only as the sign-in script's argument).
KEPT_ENVIRONMENT = re.compile(r"(PATH|HOME|USER|LOGNAME|SHELL|LANG|LANGUAGE|TZ|TMPDIR|DISPLAY|WAYLAND_DISPLAY|"
                              r"DBUS_SESSION_BUS_ADDRESS|LC_[A-Z]+|XDG_[A-Z_]+)")


def clean_environment(environ=None):
    return {k: v for k, v in (os.environ if environ is None else environ).items() if KEPT_ENVIRONMENT.fullmatch(k)}


def free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        # Without this the closed connections of a run that ended less than a minute ago (TIME_WAIT) refuse the bind,
        # and a second run in a row was told the port is taken; a listener still refuses it.
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def profile_parent():
    """The Firefox snap cannot read /tmp: its profiles live under its own common directory."""
    snap = Path.home() / "snap/firefox/common"
    return snap if snap.is_dir() else Path(tempfile.gettempdir())


def left_behind(parent=None, age=600):
    """Profiles a killed run left (SIGKILL runs no finally): removed once the port is free, which no live run allows,
    and only when older than `age` seconds. Returns their names."""
    parent = parent or profile_parent()
    gone = []
    for stale in parent.glob("wiki-browser-check-*"):
        if stale.is_symlink() or not stale.is_dir():
            continue  # a link is not followed: what it points to is not this tool's
        status = stale.lstat()
        if status.st_uid == os.getuid() and time.time() - status.st_mtime > age:
            shutil.rmtree(stale, ignore_errors=True)
            gone.append(stale.name)
    return gone


class Browser:
    def __init__(self, secret):
        self.secret, self.driver, self.sid, self.profiles = secret, None, None, None
        if not free(PORT):
            raise Stop(f"port {PORT} is taken: another wiki-browser-check or geckodriver is running (one a killed run "
                       f"left: pkill -u \"$USER\" -f 'geckodriver --port {PORT}'); stop it, then run again")
        left_behind()
        gecko = shutil.which("geckodriver") or "/snap/bin/geckodriver"
        if not Path(gecko).exists():
            raise Stop("geckodriver is not installed (the Firefox snap ships it as /snap/bin/geckodriver)")
        self.profiles = Path(tempfile.mkdtemp(prefix="wiki-browser-check-", dir=profile_parent()))
        try:
            self.driver = subprocess.Popen([gecko, "--port", str(PORT), "--profile-root", str(self.profiles)], env=clean_environment(),
                                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(60):
                if self.driver.poll() is not None:
                    raise Stop(f"geckodriver exited ({self.driver.returncode}) before answering on port {PORT}")
                with contextlib.suppress(OSError):
                    urllib.request.urlopen(f"http://127.0.0.1:{PORT}/status", timeout=2).close()
                    break
                time.sleep(0.25)
            else:
                raise Stop(f"geckodriver did not answer on port {PORT}")
            caps = {"capabilities": {"alwaysMatch": {"browserName": "firefox", "acceptInsecureCerts": False,
                                                     "moz:firefoxOptions": {"args": ["-headless", "--width=1440", "--height=1000"]}}}}
            session = self.wd("POST", "/session", caps)
            self.sid = session["sessionId"]
            profile = str((session.get("capabilities") or {}).get("moz:profile") or "")
            # A collision guard, not a defence against a hostile local process (which can name any profile): it stops
            # a run that reached another run's or account's geckodriver. Compared by path components, so a sibling
            # `<root>-x/...` is not under the root.
            if not profile or self.profiles.resolve() not in Path(profile).resolve().parents:
                self.sid = None  # not ours: nothing more is sent to it, not even the end of its session
                raise Stop(f"the WebDriver on port {PORT} runs a profile outside this run's ({profile or 'none named'}): "
                           "another account's or run's geckodriver answered; nothing was sent")
            self.wd("POST", f"/session/{self.sid}/timeouts", {"script": 30000, "pageLoad": 60000})
        except BaseException:
            self.close()  # a start that fails half-way leaves no profile and no geckodriver behind
            raise

    def wd(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=data, method=method,
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=90) as answer:
                return json.load(answer)["value"]
        except urllib.error.HTTPError as error:
            value = (json.load(error) or {}).get("value") or {}
            raise Stop(f"webdriver {method} {path.rsplit('/', 1)[-1]}: {self.mask(value.get('error'))}: "
                       f"{self.mask(value.get('message'))[:200]}") from None

    def mask(self, text):
        """The password out of a text, as written and as JSON escapes it, before anything shortens the text."""
        text = str(text)
        if self.secret:
            for form in {self.secret, json.dumps(self.secret)[1:-1], json.dumps(self.secret, ensure_ascii=False)[1:-1]}:
                text = text.replace(form, "***")
        return text

    def go(self, url):
        self.wd("POST", f"/session/{self.sid}/url", {"url": url})

    def js(self, script, *args):
        return self.wd("POST", f"/session/{self.sid}/execute/sync", {"script": script, "args": list(args)})

    def js_async(self, script, *args):
        return self.wd("POST", f"/session/{self.sid}/execute/async", {"script": script, "args": list(args)})

    def settle(self, limit=30):
        """Seconds until the text stopped growing with no spinner showing; None when it did not within the limit."""
        last, same, start = -1, 0, time.time()
        while time.time() - start < limit:
            length, spinning = self.js(SETTLE)
            same = same + 1 if (length == last and not spinning and length) else 0
            if same >= 4:
                return round(time.time() - start, 1)
            last = length
            time.sleep(0.5)
        return None

    def facts(self, limit=30):
        took = self.settle(limit)
        start = time.time()
        while took is not None and time.time() - start < 20 and self.js(PENDING_DIAGRAMS):
            time.sleep(0.5)  # a diagram draws after the page settled; one still pending is reported as undrawn
        found = self.js(FACTS)
        found["settled_s"] = took
        return found

    def shot(self, name):
        with contextlib.suppress(Stop):
            (OUT / f"{name}.png").write_bytes(base64.b64decode(self.wd("GET", f"/session/{self.sid}/moz/screenshot/full")))

    def close(self):
        if self.sid:
            with contextlib.suppress(Exception):
                self.wd("DELETE", f"/session/{self.sid}")
        if self.driver:
            self.driver.terminate()
            try:
                self.driver.wait(10)
            except subprocess.TimeoutExpired:
                self.driver.kill()
        if self.profiles:
            shutil.rmtree(self.profiles, ignore_errors=True)  # the session cookie goes with the profile


def slug(path):
    return re.sub(r"[^a-z0-9]+", "-", path.lower()).strip("-")[:70] or "home"


def visit(browser, base, pages, secret, admin, facts):
    """What the run reads, into facts: the anonymous visit, the Authentik control, the sign-in, pages and menu."""
    # 1. A visitor without a session, then the single sign-on control (followed, nothing entered).
    browser.go(base + "/")
    browser.settle()
    facts["anonymous"] = browser.js("return {path: location.pathname, signInShown: location.pathname.startsWith('/login') "
                                    "|| !!document.querySelector('input[type=password]')}")
    browser.shot("00-anonymous")
    browser.go(base + "/login")
    browser.settle()
    control = browser.js(SSO_CLICK)
    facts["sso"] = {"control": control, "host": None}
    if control:
        start, home = time.time(), urllib.parse.urlsplit(base).netloc
        while time.time() - start < 20 and browser.js("return location.host") == home:
            time.sleep(0.5)
        facts["sso"]["host"] = browser.js("return location.host")
        browser.shot("01-sso")
    # 2. The local administrator, signed in from the page itself: the one call that is not a GET.
    browser.go(base + "/login")
    browser.settle()
    signed = browser.js_async(SIGN_IN, urllib.parse.urlsplit(base).netloc, admin.LOCAL_STRATEGY, admin.ADMIN, secret) or {}
    if not signed.get("authenticated"):
        raise Stop(f"the local administrator's sign-in failed ({'error' if signed.get('error') else 'not authenticated'})")
    # 3. The pages, then every address of the side menu.
    for number, path in enumerate(pages):
        browser.go(f"{base}/{path}" if path else base + "/")
        facts["pages"][path] = browser.facts()
        browser.shot(f"{10 + number:02d}-{slug(path)}")
    browser.go(base + "/")
    browser.settle()
    for href in browser.js(MENU):
        browser.go(base + href)
        found = browser.facts(20)
        facts["menu"][href] = {k: found.get(k) for k in ("path", "title", "hasContent", "contentText", "notFoundOutside", "settled_s")}


def drive(base, pages, secret, admin):
    facts = {"started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "base": base, "pages": {}, "menu": {}}
    browser = None
    OUT.mkdir(parents=True, exist_ok=True)
    try:
        try:
            browser = Browser(secret)
            visit(browser, base, pages, secret, admin, facts)
        finally:
            if browser:
                browser.close()  # first: the profile with the session cookie goes whatever happens to the facts
    finally:
        (OUT / "facts.json").write_text(json.dumps(facts, indent=1) + "\n")
    return facts


def terminate(signum, frame):
    raise SystemExit(128 + signum)  # so that the finally blocks close the browser and remove the profile


def main(argv):
    try:
        if argv[:1] == ["--facts"]:
            if len(argv) != 2:
                raise Stop("usage: wiki-browser-check.py --facts <facts.json>")
            facts = json.loads(Path(argv[1]).read_text())
            print(f"facts of the run started {facts.get('started') or '(no start time recorded)'} against "
                  f"{facts.get('base') or '(no address recorded)'}")
        else:
            if any(a.startswith("-") for a in argv):
                raise Stop("usage: wiki-browser-check.py [<page path>…] | --facts <facts.json>")
            secret = os.environ.get("WIKI_ADMIN_PASSWORD")
            if not secret:
                raise Stop("set WIKI_ADMIN_PASSWORD (store path /wiki): scripts/secrets.py run /wiki -- make wiki-browser-check")
            loader = importlib.util.spec_from_file_location("wiki_admin", ROOT / "scripts/wiki-admin.py")
            admin = importlib.util.module_from_spec(loader)
            loader.loader.exec_module(admin)
            for each in (signal.SIGTERM, signal.SIGHUP):
                signal.signal(each, terminate)
            pages = list(dict.fromkeys([*PAGES, *(a.strip("/") for a in argv)]))
            facts = drive(admin.BASE.rstrip("/"), pages, secret, admin)
    except Stop as stop:
        print(f"wiki-browser-check: {stop}", file=sys.stderr)
        return 2
    lines, failed = report(facts, palette(), mermaid_pages(facts.get("pages") or {}))
    if argv[:1] != ["--facts"]:
        print(f"facts and screenshots in {OUT.relative_to(ROOT)}")
    print("\n".join(lines))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
