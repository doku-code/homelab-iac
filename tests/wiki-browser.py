#!/usr/bin/env python3
"""Offline test of scripts/wiki-browser-check.py (TASK-111, TASK-129): the evaluation of recorded DOM facts, a good
page and each failure; the palette read from the tokens; and the driven part against a fake WebDriver: the profile
removed on every exit path, the password never in argv, output or facts, a taken port refused, only GET navigation and
the one sign-in call. The live run is the lead's (docs/guides/wiki.md, "Verifying the rendered pages")."""
import contextlib
import copy
import importlib.util
import io
import json
import os
import re
import socket
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
loader = importlib.util.spec_from_file_location("wiki_browser_check", ROOT / "scripts/wiki-browser-check.py")
check = importlib.util.module_from_spec(loader)
loader.loader.exec_module(check)
PALETTE = {"text": "#EDECE9", "link": "#8FA8BF", "code": "#1B1B19", "table-head": "#30302E"}
SECRET = "s3cret-Pass\\word"

PAGE = {"path": "/docs/guides/wiki", "title": "Wiki", "notFound": False, "diagrams": 1, "drawn": 1, "diagramErrors": [],
        "mermaidAsCode": 0, "pipeRows": 0, "tables": 3, "code": 4, "emptyCode": 0, "backslashBrackets": 0,
        "paragraphBreaks": 0, "settled_s": 2.5,
        "colours": {"text": "rgb(237, 236, 233)", "link": "rgb(143, 168, 191)", "code": "rgb(27, 27, 25)",
                    "table-head": "rgb(48, 48, 46)"}}
GOOD = {"anonymous": {"path": "/login", "signInShown": True}, "sso": {"control": "Authentik", "host": "auth.doku-lab.net"},
        "pages": {"docs/guides/wiki": PAGE, "": {**PAGE, "path": "/", "colours": {"text": "rgb(237, 236, 233)", "link": None,
                                                                                  "code": None, "table-head": None}}},
        "menu": {"/docs": {"path": "/docs", "title": "Docs", "notFound": False, "settled_s": 1.0}}}


def page(**change):
    facts = copy.deepcopy(GOOD)
    facts["pages"]["docs/guides/wiki"].update(change)
    return facts


# One fixture per failure the brief names, each with the one kind it must report.
FAILURES = {
    "unsettled": page(settled_s=None),
    "not-found": page(notFound=True),
    "diagram": page(drawn=0, diagramErrors=["Parse error on line 3"]),
    "pipe-table": page(pipeRows=4),
    "empty-code": page(emptyCode=1),
    "backslash": page(backslashBrackets=2),
    "soft-break": page(paragraphBreaks=7),
    "colour": page(colours={**PAGE["colours"], "table-head": "rgb(13, 17, 23)"}),
}
mermaid_as_code = page(mermaidAsCode=1)
menu_not_found = copy.deepcopy(GOOD)
menu_not_found["menu"]["/tasks"] = {"path": "/tasks", "title": "Tasks", "notFound": True, "settled_s": 1.0}
anonymous = copy.deepcopy(GOOD)
anonymous["anonymous"] = {"path": "/", "signInShown": False}
elsewhere = copy.deepcopy(GOOD)
elsewhere["sso"]["host"] = "wiki.doku-lab.net"
no_control = copy.deepcopy(GOOD)
no_control["sso"] = {"control": None, "host": None}
transparent_head = page(colours={**PAGE["colours"], "table-head": "rgba(0, 0, 0, 0)"})
unseen = page(colours={**PAGE["colours"], "code": None})


def kinds(facts):
    return [kind for _, kind, _ in check.evaluate(facts, PALETTE)]


def evaluation():
    assert check.evaluate(GOOD, PALETTE) == [], check.evaluate(GOOD, PALETTE)
    for kind, facts in FAILURES.items():
        assert kinds(facts) == [kind], (kind, check.evaluate(facts, PALETTE))
    assert kinds(mermaid_as_code) == ["diagram"]
    assert check.evaluate(FAILURES["diagram"], PALETTE)[0][2].endswith(": Parse error on line 3")
    assert check.evaluate(menu_not_found, PALETTE) == [("menu /tasks", "not-found", "the menu address answers \"This page does not exist\"")]
    assert kinds(anonymous) == ["anonymous"] and kinds(elsewhere) == ["sso"] and kinds(no_control) == ["sso"]
    assert "not auth.doku-lab.net" in check.evaluate(elsewhere, PALETTE)[0][2]
    assert kinds(transparent_head) == ["colour"], "a transparent head (th, not thead) is not the palette's"
    assert check.evaluate(unseen, PALETTE) == [("(pages)", "colour", "no page showed a code to read its colour: add a page that has one")]
    assert kinds({**GOOD, "menu": {}}) == ["menu"]
    assert check.hex_colour("rgb(48, 48, 46)") == "#30302E" and check.hex_colour("rgba(0, 0, 0, 0)") is None
    assert check.hex_colour("rgba(48, 48, 46, 1)") == "#30302E" and check.hex_colour("transparent") is None
    # The page script counts a <br> in a list item as in a paragraph (this repository wraps list items everywhere).
    assert "all('p br, li br').filter(b => !b.closest('table, pre, code'))" in check.FACTS
    # The palette is the tokens through the adapter's mapping, not a copy of them.
    assert check.palette() == PALETTE, check.palette()
    tokens = json.loads((ROOT / "services/_shared/theme/tokens.json").read_text())
    assert check.palette()["table-head"] == tokens["color"]["surface-active"].upper()
    # The report: one line per failure, then the summary as the last line.
    lines, failed = check.report(GOOD, PALETTE)
    assert not failed and lines == ["wiki-browser-check: PASS: 2 page(s), 1 menu address(es)"], lines
    lines, failed = check.report(menu_not_found, PALETTE)
    assert failed and lines[-1] == "wiki-browser-check: FAIL, 1 problem(s): 2 page(s), 2 menu address(es)", lines


def recorded_facts():
    """--facts evaluates a recorded run without a browser: exit 0 on a good record, 1 on a failure."""
    with tempfile.TemporaryDirectory() as work:
        for facts, code in ((GOOD, 0), (FAILURES["soft-break"], 1)):
            path = Path(work) / "facts.json"
            path.write_text(json.dumps(facts))
            out = io.StringIO()
            with contextlib.redirect_stdout(out), mock.patch.object(check, "Browser", side_effect=AssertionError("no browser")):
                assert check.main(["--facts", str(path)]) == code
            assert out.getvalue().splitlines()[-1].startswith("wiki-browser-check: " + ("PASS" if code == 0 else "FAIL, 1"))
    err = io.StringIO()
    with contextlib.redirect_stderr(err), mock.patch.dict(os.environ, {"WIKI_ADMIN_PASSWORD": ""}), \
            mock.patch.object(check, "Browser", side_effect=AssertionError("no browser")):
        assert check.main([]) == 2 and "set WIKI_ADMIN_PASSWORD" in err.getvalue()
        assert check.main(["--password", "x"]) == 2 and check.main(["--facts"]) == 2


class FakeDriver:
    """The geckodriver process: records its argv, ends when terminated."""
    started = []

    def __init__(self, argv, **kwargs):
        self.argv, self.returncode = argv, None
        FakeDriver.started.append(self)

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = 0

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


def fake_webdriver(fail_at=None, signed=True):
    """A WebDriver answering for a wiki whose pages are good; `fail_at` makes that script or command raise."""
    calls = []
    hosts = iter(["wiki.doku-lab.net", "auth.doku-lab.net", "auth.doku-lab.net"])

    def wd(self, method, path, body=None):
        calls.append((method, path, body))
        script = (body or {}).get("script") if "/execute/" in path else None
        if fail_at == "signal" and script == check.MENU:
            raise SystemExit(143)
        if fail_at and (fail_at == path.rsplit("/", 1)[-1] or fail_at == script):
            raise check.Stop(f"webdriver {method}: failed")
        if path == "/session":
            return {"sessionId": "s-1"}
        if path.endswith("/execute/async"):
            assert script == check.SIGN_IN
            return {"authenticated": signed}
        if script == check.SETTLE:
            return [1200, 0]
        if script == check.PENDING_DIAGRAMS:
            return 0
        if script == check.FACTS:
            return copy.deepcopy(PAGE)
        if script == check.SSO_CLICK:
            return "Authentik"
        if script == check.MENU:
            return ["/docs", "/tasks"]
        if script == "return location.host":
            return next(hosts)
        if script and "signInShown" in script:
            return {"path": "/login", "signInShown": True}
        if path.endswith("/screenshot/full"):
            return "iVBORw0KGgo="
        return None
    return wd, calls


def driven():
    admin = mock.Mock(LOCAL_STRATEGY="local", ADMIN="admin@doku-lab.net", BASE="https://wiki.doku-lab.net")
    with tempfile.TemporaryDirectory() as work:
        parent, out = Path(work) / "snap", Path(work) / "out"
        parent.mkdir()
        patches = (mock.patch.object(check, "profile_parent", lambda: parent), mock.patch.object(check, "OUT", out),
                   mock.patch.object(check.subprocess, "Popen", FakeDriver), mock.patch.object(check.time, "sleep", lambda s: None),
                   mock.patch.object(check.shutil, "which", lambda name: sys.executable),
                   mock.patch.object(check.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"{}")),
                   mock.patch.object(check, "free", lambda port: True))
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            # A full run: facts for every page and menu address, nothing but GET navigation and the one sign-in.
            wd, calls = fake_webdriver()
            with mock.patch.object(check.Browser, "wd", wd):
                facts = check.drive("https://wiki.doku-lab.net", ["", "docs/guides/wiki"], SECRET, admin)
            assert set(facts["pages"]) == {"", "docs/guides/wiki"} and set(facts["menu"]) == {"/docs", "/tasks"}
            assert check.evaluate(facts, PALETTE) == [], check.evaluate(facts, PALETTE)
            assert list(parent.iterdir()) == [], "the profile root is removed"
            driver = FakeDriver.started[-1]
            assert driver.argv[1:3] == ["--port", str(check.PORT)] and driver.argv[3] == "--profile-root"
            assert Path(driver.argv[4]).parent == parent and Path(driver.argv[4]).name.startswith("wiki-browser-check-")
            assert "-profile" not in driver.argv and SECRET not in " ".join(driver.argv) and driver.returncode == 0
            assert SECRET not in (out / "facts.json").read_text() and SECRET not in json.dumps(facts)
            urls = [body["url"] for method, path, body in calls if path.endswith("/url")]
            assert urls[:2] == ["https://wiki.doku-lab.net/", "https://wiki.doku-lab.net/login"] and "https://wiki.doku-lab.net/tasks" in urls
            signs = [body for method, path, body in calls if path.endswith("/execute/async")]
            assert len(signs) == 1 and signs[0]["args"][3] == SECRET, "the password goes once, to the page's sign-in call"
            assert calls[-1] == ("DELETE", "/session/s-1", None)
            # The scripts the page runs: only the sign-in writes (a PUT), the rest reads.
            for name in ("FACTS", "SETTLE", "PENDING_DIAGRAMS", "SSO_CLICK", "MENU"):
                assert "fetch(" not in getattr(check, name) and "method:" not in getattr(check, name), name
            assert re.findall(r"method: '(\w+)'", check.SIGN_IN) == ["PUT"] and check.SIGN_IN.count("fetch(") == 2
            # Every exit path removes the profile: a WebDriver failure, a refused sign-in, a signal (SystemExit).
            # SystemExit stands for a signal: the check's SIGTERM/SIGHUP handler raises it so the finally blocks run.
            cases = (("a WebDriver failure", fake_webdriver(check.FACTS), check.Stop),
                     ("a refused sign-in", fake_webdriver(signed=False), check.Stop),
                     ("a failed session", fake_webdriver("session"), check.Stop),
                     ("a signal", fake_webdriver("signal"), SystemExit))
            for name, (wd, calls), raised in cases:
                with mock.patch.object(check.Browser, "wd", wd):
                    try:
                        check.drive("https://wiki.doku-lab.net", ["docs/guides/wiki"], SECRET, admin)
                        raise AssertionError(f"{name} must stop the run")
                    except raised as stop:
                        assert SECRET not in str(stop)
                        if name == "a refused sign-in":
                            assert str(stop) == "the local administrator's sign-in failed (not authenticated)"
                assert list(parent.iterdir()) == [], f"the profile root is removed after {name}"
                assert FakeDriver.started[-1].returncode is not None, f"geckodriver is ended after {name}"
                assert (out / "facts.json").exists() and SECRET not in (out / "facts.json").read_text()
            # A WebDriver error message that quotes the script's arguments does not carry the password out.
            browser = check.Browser.__new__(check.Browser)
            browser.secret = SECRET
            error = check.urllib.error.HTTPError("http://127.0.0.1", 500, "x", {}, io.BytesIO(json.dumps(
                {"value": {"error": "javascript error", "message": f"bad argument {SECRET}"}}).encode()))
            with mock.patch.object(check.urllib.request, "urlopen", side_effect=error):
                try:
                    browser.wd("POST", "/session/s-1/execute/async", {})
                    raise AssertionError("an HTTP error must stop")
                except check.Stop as stop:
                    assert SECRET not in str(stop) and "***" in str(stop)
    # A taken port: refused before anything starts, with a message that says so.
    with socket.socket() as holder:
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        try:
            holder.bind(("127.0.0.1", check.PORT))
            holder.listen()
        except OSError:
            pass  # taken by something else already: the check must refuse it all the same
        started = len(FakeDriver.started)
        with mock.patch.object(check.subprocess, "Popen", FakeDriver):
            try:
                check.Browser(SECRET)
                raise AssertionError("a taken port must stop the check")
            except check.Stop as stop:
                assert str(stop).startswith(f"port {check.PORT} is taken") and len(FakeDriver.started) == started


def wiring():
    make = (ROOT / "Makefile").read_text()
    recipe = re.search(r"^wiki-browser-check:\n((?:\t.*\n)+)", make, re.M)
    assert recipe and "scripts/wiki-browser-check.py $(WIKI_BROWSER_PAGES)" in recipe.group(1), "make wiki-browser-check"
    assert "tests/wiki-browser.py" in re.search(r"^wiki-check:\n((?:\t.*\n)+)", make, re.M).group(1)
    assert ".venv/bin/python tests/wiki-browser.py" in (ROOT / ".forgejo/workflows/validate.yml").read_text()
    guide = (ROOT / "docs/guides/wiki.md").read_text()
    section = guide.split("## Verifying the rendered pages", 1)[1].split("\n## ", 1)[0]
    assert "make wiki-browser-check" in section and "wiki-browser-check: PASS" in section
    assert ".local/wiki-browser" in (ROOT / "scripts/wiki-browser-check.py").read_text()
    assert ".local/" in (ROOT / ".gitignore").read_text()


def main():
    evaluation()
    recorded_facts()
    driven()
    wiring()
    print("PASS: wiki-browser-check evaluates recorded DOM facts (a good page passes, each failure fails with its kind, the "
          "palette from the tokens), and drives its own Firefox profile, removed on every exit path, with the password only "
          "in the one sign-in call and a taken port refused")


if __name__ == "__main__":
    main()
