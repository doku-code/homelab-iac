#!/usr/bin/env python3
"""The agents' browsers on agent-compute-01 (#1066, docs/guides/agent-compute.md "Browser"), offline: no host, no root,
no credential. `make agent-compute-check` runs it after tests/agent-compute.py.

It checks:
- the role: dokulab-browser installed root-owned, its configuration rendered with every key it reads; no sudo rule, no
  root helper, no system unit (each account runs its browsers as itself, #1066's review); the user slice and the
  scope's limits; the packages a headed browser needs; the registered command in its new form, and the rollback
  rendering it as before #1066;
- the user scope: only for an account whose user manager answers on its runtime directory's bus, never inside one
  already; the systemd-run --user it builds (the slice, the limits, OOMPolicy=stop, the command by absolute path);
- profiles: names and origins, directory and files private, Chromium's "continue where you left off" written at
  creation; the lock exclusive across processes and free again when its holder is killed; a killed browser's
  singleton files and leftover process cleared, nothing else touched;
- runs: directories private, those of killed runs removed, a live one's kept; the per-account slots; the MCP settings
  per mode (ephemeral: the same as before #1066); children of a run die with it and start at oom_score_adj 800; the
  scores of a run's descendants raised, never lowered; orphans re-parented to the run collected, its own children not;
- a sign-in, with stand-ins for Xvfb, xauth, x11vnc and node: its own display and X cookie, x11vnc on loopback for one
  viewer with a one-time password file it removes, the instructions, the end when the viewer leaves, the browser given
  nothing of the caller's environment, nothing left; refused while the profile is open and past 60 minutes;
- where Playwright and its Chromium are installed (agent-compute-01), the command's run of the MCP server: every
  process of the browser at oom_score_adj 800 or more while it runs (Chromium lowers some; the run raises them again),
  a session cookie kept across a restart, another origin blocked, a second browser on the same profile refused, the
  account's slots refused past their number, the lock free after a kill -9, nothing left behind.
"""
from __future__ import annotations

import http.server
import importlib.util
import json
import os
import pwd
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import jinja2
import jinja2.nativetypes
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ansible/roles/agent_compute"
FILES = ROLE / "files"
LEAD, WORKER, GATE = "ubuntu", "claude-worker", "claude-gate"


sys.dont_write_bytecode = True  # the role's files/ stay as committed (other tests read every file there)


def module(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), FILES / f"{name}.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


browser = module("dokulab-browser")


def variables(**extra):
    """The role's defaults with the layout file, every template in them resolved."""
    values = {**yaml.safe_load((ROLE / "defaults/main.yml").read_text()), **yaml.safe_load((ROOT / "ansible/vars/agent-layout.yml").read_text()),
              "ansible_user": LEAD, "inventory_hostname": "agent-compute-01", **extra}
    native = jinja2.nativetypes.NativeEnvironment(undefined=jinja2.StrictUndefined)

    def resolve(value):
        if isinstance(value, str) and "{{" in value:
            return native.from_string(value).render(**values)
        if isinstance(value, list):
            return [resolve(v) for v in value]
        if isinstance(value, dict):
            return {k: resolve(v) for k, v in value.items()}
        return value
    for _ in range(3):
        values = {k: resolve(v) for k, v in values.items()}
    return values


def render(name, **extra):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True, trim_blocks=True)
    env.filters["to_nice_json"] = lambda value, indent=4: json.dumps(value, indent=indent)
    return env.from_string((ROLE / "templates" / name).read_text()).render(**variables(**extra))


def rendered_config():
    return json.loads(render("dokulab-browser.json.j2"))


def test_role():
    tasks = yaml.safe_load((ROLE / "tasks/browser.yml").read_text())
    by_name = {t["name"]: t for t in tasks}
    values = variables()
    install = by_name["Install dokulab-browser"]["ansible.builtin.copy"]
    assert install == {"src": "dokulab-browser.py", "dest": "{{ agent_compute_browser_wrapper }}", "owner": "root", "group": "root",
                       "mode": "0755"}, install
    assert values["agent_compute_browser_wrapper"] == "/usr/local/bin/dokulab-browser"
    assert sorted(p.name for p in FILES.glob("*.py")) == ["dokulab-browser.py"], "one program, no helper"
    text = (FILES / "dokulab-browser.py").read_text()
    assert text.startswith("#!/usr/bin/python3 -I\n"), "isolated mode, the system's Python"
    imported = set(re.findall(r"^import (\w+)", text, re.M)) | set(re.findall(r"^from (\w+)", text, re.M))
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}, imported - set(sys.stdlib_module_names)
    # No right is added (lead's comment 3995): no sudo, no setuid, no system unit, no polkit rule.
    role = (ROLE / "tasks/browser.yml").read_text() + (ROLE / "tasks/browser_clients.yml").read_text()
    for word in ("sudoers", "polkit", "setuid", "/etc/systemd/system/", "linger", "become_user: root"):
        assert word not in role, word
    assert not re.search(r"\bsudo\b", text), "dokulab-browser never calls sudo"
    slice_task = by_name["Install the browsers' user slice"]["ansible.builtin.template"]
    assert slice_task["dest"] == "/etc/systemd/user/{{ agent_compute_browser_slice }}" and slice_task["mode"] == "0644"
    config = rendered_config()
    assert config["node"] == "/usr/local/share/mise/installs/node/26.15.0/bin/node"
    assert config["mcp_cli"] == "/opt/playwright-mcp/node_modules/@playwright/mcp/cli.js" and config["browsers"] == "/opt/playwright-browsers"
    assert config["ssh_target"] == f"{LEAD}@agent-compute-01" and config["scratch"] == "/srv/agents/scratch"
    assert config["per_account"] == 3 and config["wrapper"] == "/usr/local/bin/dokulab-browser"
    with tempfile.NamedTemporaryFile("w", suffix=".json") as handle:
        json.dump(config, handle)
        handle.flush()
        assert browser.load_config(handle.name) == config, "the command reads the rendered configuration, every key"
    slice_unit = render("dokulabbrowsers.slice.j2")
    assert values["agent_compute_browser_slice"] == "dokulabbrowsers.slice"
    for key in ("CPUWeight=20", "MemoryHigh=2G", "MemoryMax=2560M", "TasksMax=2048"):
        assert f"\n{key}\n" in slice_unit, key
    scope = config["scope"]
    assert scope == {"MemoryHigh": "1G", "MemoryMax": "1280M", "MemorySwapMax": "512M", "TasksMax": 512}, scope
    for package in ("xvfb", "x11vnc", "xauth"):
        assert package in values["agent_compute_browser_apt"], package
    assert config["signin_minutes"] == {"default": 15, "max": 60} and config["vnc_ports"] == [5990, 5999]
    # The registered command: the same path as before #1066, now through dokulab-browser; the rollback renders it as it was.
    scoped = render("dokulab-playwright-mcp.j2")
    assert scoped.strip().endswith("exec /usr/bin/python3 -I /usr/local/bin/dokulab-browser mcp"), scoped
    before = render("dokulab-playwright-mcp.j2", agent_compute_browser_scoped=False)
    assert "--config /etc/dokulab/playwright-mcp.json --output-dir \"$out\" \"$@\"" in before and "dokulab-browser" not in before.split("set -eu", 1)[1]
    assert values["agent_compute_browser_command"] == "/usr/local/bin/dokulab-playwright-mcp", "the accounts' registration is unchanged"
    # The ephemeral server's settings are the ones before #1066, which stay in /etc/dokulab/playwright-mcp.json.
    assert browser.mcp_config(config, None, False) == json.loads(render("playwright-mcp.json.j2"))
    print("PASS: the role installs dokulab-browser and its configuration, a user slice, Xvfb, x11vnc, xauth; no sudo, no "
          "helper, no system unit; the registered command through dokulab-browser, its rollback as before")


def test_user_scope():
    uid = os.getuid()
    with tempfile.TemporaryDirectory() as runtime:
        assert not browser.user_manager({"XDG_RUNTIME_DIR": runtime}, uid), "another directory than /run/user/<uid>"
    own = f"/run/user/{uid}"
    answers = os.path.exists(f"{own}/bus")
    assert browser.user_manager({"XDG_RUNTIME_DIR": own}, uid) == answers
    assert not browser.user_manager({}, uid)
    bus = lambda path: path == f"{own}/bus"  # noqa: E731 - a user manager that answers
    assert browser.user_manager({"XDG_RUNTIME_DIR": own}, uid, bus)
    assert not browser.user_manager({"XDG_RUNTIME_DIR": own, "DOKULAB_BROWSER_IN_SCOPE": "1"}, uid, bus), "never a scope in a scope"
    assert not browser.user_manager({"XDG_RUNTIME_DIR": own, "DOKULAB_BROWSER_NO_SCOPE": "1"}, uid, bus)
    assert not browser.user_manager({"XDG_RUNTIME_DIR": f"/run/user/{uid + 1}"}, uid, lambda path: True), "another account's"
    config = rendered_config()
    argv = browser.user_scope(config, ["mcp", "--profile", "grafana"], "0a1b2c3d")
    assert argv[:7] == ["systemd-run", "--user", "--scope", "--quiet", "--collect", "--unit=dokulab-browser-0a1b2c3d",
                        "--slice=dokulabbrowsers.slice"], argv
    properties = [argv[i + 1] for i, word in enumerate(argv[: argv.index("--")]) if word == "-p"]
    assert properties == ["MemoryHigh=1G", "MemoryMax=1280M", "MemorySwapMax=512M", "TasksMax=512", "OOMPolicy=stop"], properties
    assert argv[argv.index("--"):] == ["--", "/usr/bin/python3", "-I", "/usr/local/bin/dokulab-browser", "mcp", "--profile", "grafana"]
    args = browser.parser().parse_args(["signin", "grafana", "--minutes", "5"])
    assert browser.words(args) == ["signin", "grafana", "--minutes", "5"]
    assert browser.words(browser.parser().parse_args(["mcp", "--headed"])) == ["mcp", "--headed"]
    text = (FILES / "dokulab-browser.py").read_text()
    main = text[text.index("def main("):]
    assert main.index('os.environ["DOKULAB_BROWSER_IN_SCOPE"] = "1"') < main.index("os.execvp(argv[0], argv)")
    assert main.index("read_profile(profile_name(args.profile))") < main.index("user_manager("), "names checked before the scope"
    print("PASS: a user scope only where the account's user manager answers, never nested; systemd-run --user into the "
          "browsers' slice with the scope's limits and OOMPolicy=stop, the command by absolute path")


def test_profiles(work: Path):
    os.environ["DOKULAB_BROWSER_STATE"] = str(work / "state")
    path = browser.create_profile("grafana", ["https://grafana.doku-lab.net", "http://127.0.0.1:*", "https://grafana.doku-lab.net"])
    for sub in (work / "state", work / "state/profiles", path, path / "chromium", path / "chromium/Default"):
        assert (sub.stat().st_mode & 0o777) == 0o700, sub
    for file in (path / "profile.json", path / "chromium/Default/Preferences"):
        assert (file.stat().st_mode & 0o777) == 0o600, file
    assert json.loads((path / "chromium/Default/Preferences").read_text()) == {"session": {"restore_on_startup": 1}}
    profile = browser.read_profile("grafana")
    assert profile["origins"] == ["https://grafana.doku-lab.net", "http://127.0.0.1:*"], "the order given, once each"
    assert browser.start_url(profile["origins"]) == "https://grafana.doku-lab.net/"
    assert browser.start_url(["http://127.0.0.1:*"]) == "about:blank"
    for name, origins in (("Grafana", ["https://a.b"]), ("g", ["https://a.b"]), ("-x", ["https://a.b"]), ("x" * 33, ["https://a.b"]),
                          ("ok", []), ("ok", ["https://a.b/path"]), ("ok", ["file:///etc"]), ("ok", ["https://A.b"]), ("ok", ["javascript:x"])):
        try:
            browser.create_profile(browser.profile_name(name), origins)
        except browser.Refused:
            continue
        raise AssertionError((name, origins))
    try:
        browser.create_profile("grafana", ["https://a.b"])
        raise AssertionError("created twice")
    except browser.Refused:
        pass
    os.chmod(path, 0o750)
    try:
        browser.read_profile("grafana")
        raise AssertionError("a profile open to the group")
    except browser.Refused as error:
        assert error.code == browser.EX_NOPERM
    os.chmod(path, 0o700)
    # The lock: exclusive across processes, free again when its holder is killed (the kernel lets go).
    holder = subprocess.Popen([sys.executable, "-c", "import fcntl, os, sys, time; fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600); "
                               "fcntl.flock(fd, fcntl.LOCK_EX); os.write(fd, b'%d 0' % os.getpid()); print('held', flush=True); time.sleep(60)",
                               str(path / "lock")], stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline().strip() == "held"
    lock = browser.ProfileLock(path)
    assert not lock.free() and lock.holder() == str(holder.pid)
    try:
        lock.__enter__()
        raise AssertionError("taken while held")
    except browser.Refused as error:
        assert error.code == browser.EX_TEMPFAIL and str(holder.pid) in str(error)
    holder.kill()
    holder.wait()
    assert lock.free(), "free once the holder was killed"
    with browser.ProfileLock(path) as held:
        assert held.holder() == str(os.getpid()) and not browser.ProfileLock(path).free()
    # Stale state of a killed browser: Chromium's singleton files and a process still naming the profile's directory.
    for name in browser.CHROMIUM_LOCKS:
        os.symlink("agent-compute-01-12345", path / "chromium" / name)
    leftover = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", f"--user-data-dir={path / 'chromium'}"])
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", f"--user-data-dir={work / 'elsewhere'}"])
    time.sleep(0.3)
    with browser.ProfileLock(path):
        cleared = browser.clear_stale(profile)
    assert cleared[0] == f"process {leftover.pid}" and cleared[1:] == list(browser.CHROMIUM_LOCKS), cleared
    assert leftover.wait(5) == -signal.SIGKILL and other.poll() is None, "only the process naming this profile"
    other.kill()
    other.wait()
    assert not any(os.path.lexists(path / "chromium" / name) for name in browser.CHROMIUM_LOCKS)
    browser.remove_profile("grafana")
    assert not path.exists()
    try:
        browser.read_profile("grafana")
        raise AssertionError("read after removal")
    except browser.Refused:
        pass
    del os.environ["DOKULAB_BROWSER_STATE"]
    print("PASS: profiles: names and origins checked, directory and files private, Chromium keeps session cookies; the lock "
          "is exclusive and free again when its holder is killed; a killed browser's leftovers cleared, nothing else touched")


def test_runs(work: Path):
    config = {**rendered_config(), "scratch": str(work / "scratch")}
    base = browser.scratch_base(config)
    run, output = browser.run_directories(config)
    assert run.parent == base and output == base / "playwright-mcp" and (output.stat().st_mode & 0o777) == 0o700
    (run / "pid").write_text(f"{os.getpid()}\n")
    dead = subprocess.Popen(["true"])
    dead.wait()
    ended = base / "dokulab-browser-ended"
    ended.mkdir()
    (ended / "pid").write_text(f"{dead.pid}\n")
    (ended / "Xauthority").write_text("cookie")
    fresh = base / "dokulab-browser-fresh"
    fresh.mkdir()
    assert browser.stale_runs(base) == [ended] and run.exists() and fresh.exists(), "a live run and one just created are kept"
    shutil.rmtree(run)
    shutil.rmtree(fresh)
    # The account's slots: per_account browsers at once, the next refused; a slot is free again when its holder ends.
    os.environ["DOKULAB_BROWSER_STATE"] = str(work / "state")
    held = [browser.take_slot({**config, "per_account": 2}) for _ in range(2)]
    try:
        browser.take_slot({**config, "per_account": 2})
        raise AssertionError("a third browser with two slots")
    except browser.Refused as error:
        assert error.code == browser.EX_TEMPFAIL and "2 browsers running already" in str(error)
    held[0].__exit__()
    held[0] = browser.take_slot({**config, "per_account": 2})
    for slot in held:
        slot.__exit__()
    # The MCP configuration of a profile: its directory, the full Chromium (the sign-in's build), its origins; the sandbox on.
    browser.create_profile("grafana", ["https://grafana.doku-lab.net"])
    profile = browser.read_profile("grafana")
    del os.environ["DOKULAB_BROWSER_STATE"]
    settings = browser.mcp_config(config, profile, False)
    assert settings == {"browser": {"browserName": "chromium", "isolated": False, "userDataDir": str(profile["chromium"]),
                                    "launchOptions": {"headless": True, "chromiumSandbox": True, "channel": "chromium"}},
                        "timeouts": {"idle": 600000}, "network": {"allowedOrigins": ["https://grafana.doku-lab.net"]}}, settings
    headed = browser.mcp_config(config, None, True)
    assert headed["browser"]["launchOptions"] == {"headless": False, "chromiumSandbox": True, "channel": "chromium"} and headed["browser"]["isolated"]
    text = (FILES / "dokulab-browser.py").read_text()
    for words in ("--no-sandbox", "remote-debugging-port", "allow-unrestricted-file-access", "cdpEndpoint", "--port", "args"):
        assert f'"{words}' not in text and f"'{words}" not in text, f"the command never passes {words}"
    assert "-localhost" in text and "-once" in text and '"-timeout"' in text and "rm:{secret}" in text and '"-nolisten", "tcp"' in text
    assert "secrets.choice(VNC_ALPHABET) for _ in range(8)" in text
    # A run's children: they die with it and start at the score the kernel picks first.
    probe = subprocess.run([sys.executable, "-I", "-B", "-c", RUN_CHILD, str(FILES / "dokulab-browser.py")], capture_output=True, text=True, timeout=30)
    assert probe.returncode == 0 and probe.stdout.split() == [str(browser.OOM_SCORE_ADJ), str(signal.SIGKILL)], (probe.stdout, probe.stderr)
    # Descendants (a grandchild too), their scores raised and never lowered, a process outside the tree untouched.
    outside = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    parent = subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time; c = subprocess.Popen([sys.executable, '-c', "
                               "'import time; time.sleep(30)']); print(c.pid, flush=True); time.sleep(30)"], stdout=subprocess.PIPE, text=True)
    grandchild = int(parent.stdout.readline())
    try:
        found = browser.descendants(os.getpid())
        assert parent.pid in found and grandchild in found and outside.pid in found, "children and their children"
        assert browser.descendants(parent.pid) == [grandchild]
        Path(f"/proc/{grandchild}/oom_score_adj").write_text("900")
        assert browser.raise_scores([parent.pid, grandchild]) == 1
        assert Path(f"/proc/{parent.pid}/oom_score_adj").read_text().strip() == "800"
        assert Path(f"/proc/{grandchild}/oom_score_adj").read_text().strip() == "900", "never lowered"
        assert Path(f"/proc/{outside.pid}/oom_score_adj").read_text().strip() == "0", "only the processes given"
    finally:
        for process in (outside, parent):
            process.kill()
            process.wait()
        try:
            os.kill(grandchild, signal.SIGKILL)
        except ProcessLookupError:
            pass
    # As the subreaper of its run: an orphan's exit status collected, a child's left to its Popen.
    reaped = subprocess.run([sys.executable, "-I", "-B", "-c", REAP_CHILD, str(FILES / "dokulab-browser.py")], capture_output=True, text=True, timeout=30)
    assert reaped.returncode == 0 and reaped.stdout.split() == ["orphan-collected", "child-kept", "0"], (reaped.stdout, reaped.stderr)
    print("PASS: run directories private, those of killed runs removed; the account's slots; the MCP settings per mode; a "
          "run's children die with it at score 800, its descendants' scores raised and never lowered, orphans collected")


RUN_CHILD = """
import importlib.util, subprocess, sys
spec = importlib.util.spec_from_file_location("b", sys.argv[1]); b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
probe = "import ctypes; v = ctypes.c_int(); ctypes.CDLL(None).prctl(2, ctypes.byref(v)); print(open('/proc/self/oom_score_adj').read().strip(), v.value)"
print(b.child([sys.executable, "-I", "-c", probe], stdout=subprocess.PIPE, text=True).communicate()[0].strip())
"""

REAP_CHILD = """
import importlib.util, os, subprocess, sys, time
spec = importlib.util.spec_from_file_location("b", sys.argv[1]); b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
b.prctl(b.PR_SET_CHILD_SUBREAPER, 1)
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1)"])
middle = subprocess.Popen([sys.executable, "-c", "import subprocess, sys; p = subprocess.Popen(['true']); print(p.pid, flush=True)"], stdout=subprocess.PIPE, text=True)
orphan = int(middle.stdout.readline())
middle.wait()
time.sleep(0.5)
b.reap_orphans({child.pid})
print("orphan-collected" if not os.path.exists(f"/proc/{orphan}") else "orphan-left")
print("child-kept" if child.poll() is None or child.returncode == 0 else "child-lost")
print(child.wait())
"""


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = f"<h1>cookie={self.headers.get('Cookie') or 'none'}</h1>".encode()
        self.send_response(200)
        if self.path == "/set":
            self.send_header("Set-Cookie", "sid=abc; Path=/; HttpOnly")  # a session cookie: no expiry
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


RUNNER = """
import importlib.util, json, sys
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("b", sys.argv[1]); b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
try:
    sys.exit(b.run_mcp(json.load(open(sys.argv[2])), None if sys.argv[3] == "-" else sys.argv[3], False))
except b.Refused as error:
    print("dokulab-browser:", error, file=sys.stderr); sys.exit(error.code)
"""


class Server:
    """The command's run of the MCP server for one profile, as `dokulab-browser mcp --profile` runs it where no user
    manager answers (the worker's case)."""

    def __init__(self, work: Path, profile: str, config: str = "browser.json"):
        self.proc = subprocess.Popen([sys.executable, "-I", "-B", "-c", RUNNER, str(FILES / "dokulab-browser.py"), str(work / config), profile],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     env={**os.environ, "DOKULAB_BROWSER_STATE": str(work / "live-state")})
        self.n = 0

    def call(self, method, params):
        self.n += 1
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n").encode())
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError(f"closed during {method}: {self.proc.stderr.read().decode()[-300:]}")
            reply = json.loads(line)
            if reply.get("id") == self.n:
                return reply.get("result") or {"isError": True, "content": [{"type": "text", "text": json.dumps(reply.get("error"))}]}

    def start(self):
        self.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "agent-browser-test", "version": "1"}})
        self.proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        self.proc.stdin.flush()
        return self

    def tool(self, name, arguments):
        result = self.call("tools/call", {"name": name, "arguments": arguments})
        return result.get("isError", False), " ".join(c.get("text", "") for c in result.get("content", []))

    def page_text(self, url):
        self.tool("browser_navigate", {"url": url})
        return self.tool("browser_evaluate", {"function": "() => document.body.innerText"})[1]

    def close(self):
        self.proc.stdin.close()
        return self.proc.wait(30)


def test_live_profile(work: Path):
    config = rendered_config()
    if not Path(config["mcp_cli"]).is_file() or not Path(config["node"]).is_file() or not any(Path(config["browsers"]).glob("chromium-*")):
        print("note: Playwright or its Chromium not installed here, the profile's browser run was not exercised")
        return
    if os.environ.get("MERGE_GATE_NO_LOOPBACK") == "1":  # the merge gate's steps unit denies localhost (TASK-064)
        print("SKIPPED the profile's browser run against local pages: no loopback in the merge gate's steps unit")
        return
    servers = [http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page) for _ in range(2)]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    allowed, other = (f"http://127.0.0.1:{s.server_address[1]}" for s in servers)
    (work / "browser.json").write_text(json.dumps({**config, "scratch": str(work / "live-scratch")}))
    (work / "live-scratch").mkdir()
    os.environ["DOKULAB_BROWSER_STATE"] = str(work / "live-state")
    chromium = browser.create_profile("live", [allowed]) / "chromium"
    del os.environ["DOKULAB_BROWSER_STATE"]
    started = []
    try:
        first = Server(work, "live").start()
        started.append(first)
        first.tool("browser_navigate", {"url": allowed + "/set"})
        assert "cookie=sid=abc" in first.page_text(allowed + "/"), "the page's session cookie, within the run"
        # Every process of the browser at 800 or more once the run's watch has passed (Chromium lowers its own).
        time.sleep(3)
        scores = {pid: int(Path(f"/proc/{pid}/oom_score_adj").read_text()) for pid in browser.descendants(first.proc.pid)
                  if Path(f"/proc/{pid}").exists()}
        assert len(scores) >= 5 and min(scores.values()) >= browser.OOM_SCORE_ADJ, scores
        second = Server(work, "live")
        started.append(second)
        _, err = second.proc.communicate(timeout=30)
        assert second.proc.returncode == browser.EX_TEMPFAIL and b"open in another browser" in err, (second.proc.returncode, err[-200:])
        assert first.close() == 0
        # The account's slots: with one, a second browser (another profile, or none) is refused while the first runs.
        (work / "one-slot.json").write_text(json.dumps({**config, "scratch": str(work / "live-scratch"), "per_account": 1}))
        holder = Server(work, "live", "one-slot.json").start()
        started.append(holder)
        refused = Server(work, "-", "one-slot.json")
        started.append(refused)
        _, err = refused.proc.communicate(timeout=30)
        assert refused.proc.returncode == browser.EX_TEMPFAIL and b"1 browsers running already" in err, (refused.proc.returncode, err[-200:])
        assert holder.close() == 0
        again = Server(work, "live").start()
        started.append(again)
        assert "cookie=sid=abc" in again.page_text(allowed + "/"), "the session cookie kept across a restart"
        blocked, text = again.tool("browser_navigate", {"url": other + "/"})
        assert blocked and "ERR_BLOCKED_BY_CLIENT" in text, text[:300]
        again.proc.kill()
        again.proc.wait()
        time.sleep(2)
        assert not browser.processes_of(os.getuid(), f"--user-data-dir={chromium}"), "the browser ends with a killed run"
        last = Server(work, "live").start()
        started.append(last)
        assert "cookie=sid=abc" in last.page_text(allowed + "/"), "the lock free and the sign-in kept after a kill -9"
        assert last.close() == 0
        time.sleep(1)
        assert not browser.processes_of(os.getuid(), f"--user-data-dir={chromium}")
        base = browser.scratch_base({"scratch": str(work / "live-scratch")})
        assert sorted(p.name for p in base.iterdir()) == ["playwright-mcp"], "the killed run's directory removed by the next"
        assert not any(os.path.lexists(chromium / name) for name in browser.CHROMIUM_LOCKS)
    finally:
        for server in started:
            if server.proc.poll() is None:
                server.proc.kill()
                server.proc.wait()
        for pid in browser.processes_of(os.getuid(), f"--user-data-dir={chromium}"):
            os.kill(pid, signal.SIGKILL)
        for server in servers:
            server.shutdown()
    print("PASS: a profile's browser through the command (Playwright installed here): every browser process at score 800 "
          "or more, a session cookie kept across a restart, another origin blocked, a second browser on the profile and one "
          "past the account's slots refused, the lock free after a kill -9, nothing left behind")


FAKE_XVFB = """#!/usr/bin/python3
import os, signal, sys, time
sockets = os.environ["FAKE_X_SOCKETS"]
display = sys.argv[1]
log = open(os.path.join(os.environ["HOME"], "log"), "a"); log.write("xvfb " + " ".join(sys.argv[1:]) + "\\n"); log.close()
path = os.path.join(sockets, "X" + display[1:])
open(path, "w").close()
signal.signal(signal.SIGTERM, lambda *a: (os.unlink(path), sys.exit(0)))
while True:
    time.sleep(1)
"""
FAKE_XAUTH = """#!/bin/sh
# xauth -q -f FILE add DISPLAY . COOKIE
printf '%s %s\\n' "$5" "$7" >> "$3"
"""
FAKE_X11VNC = """#!/usr/bin/python3
import os, sys, time
args = sys.argv[1:]
log = open(os.path.join(os.environ["HOME"], "log"), "a"); log.write("x11vnc " + " ".join(args) + "\\n")
secret = args[args.index("-passwdfile") + 1]
assert secret.startswith("rm:")
password = open(secret[3:]).read().strip()
os.unlink(secret[3:])
log.write("password-length " + str(len(password)) + "\\n"); log.close()
time.sleep(float(os.environ.get("FAKE_VIEWER_SECONDS", "2")))  # a viewer came and left: -once ends x11vnc
"""
FAKE_NODE = """#!/usr/bin/python3
import os, sys
log = open(os.path.join(os.environ["HOME"], "log"), "a")
log.write("node " + os.path.basename(sys.argv[1]) + " " + ",".join(sorted(k for k in os.environ if not k.startswith(("DOKULAB_", "LC_")))) + " " + os.environ.get("DISPLAY", "") + " " + os.environ.get("DOKULAB_START_URL", "") + "\\n")
log.close()
sys.stdin.read()  # until the wrapper closes its input (the sign-in browser closes then)
"""


def test_signin_with_stand_ins(work: Path):
    """dokulab-browser signin, with stand-ins for Xvfb, xauth, x11vnc and node: the display and its cookie, x11vnc on
    loopback with a one-time password file it removes, the instructions, the end when the viewer leaves, nothing left,
    the profile's lock free again; and a sign-in refused while the profile is open."""
    bin_dir = work / "bin"
    bin_dir.mkdir()
    for name, text in (("Xvfb", FAKE_XVFB), ("xauth", FAKE_XAUTH), ("x11vnc", FAKE_X11VNC), ("node", FAKE_NODE)):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    (work / "sockets").mkdir()
    log = work / "log"
    config = {**rendered_config(), "scratch": str(work / "scratch"), "xvfb": str(bin_dir / "Xvfb"), "xauth": str(bin_dir / "xauth"),
              "x11vnc": str(bin_dir / "x11vnc"), "node": str(bin_dir / "node"), "x_sockets": str(work / "sockets"), "x_locks": str(work / "sockets")}
    (work / "browser.json").write_text(json.dumps(config))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(work), "FAKE_LOG": str(log), "FAKE_X_SOCKETS": str(work / "sockets"),
           "DOKULAB_BROWSER_CONFIG": str(work / "browser.json"), "DOKULAB_BROWSER_STATE": str(work / "state"), "DOKULAB_BROWSER_NO_SCOPE": "1"}
    command = [sys.executable, "-I", "-B", str(FILES / "dokulab-browser.py")]
    made = subprocess.run(command + ["profile", "create", "grafana", "--origin", "https://grafana.doku-lab.net"], env=env, capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    out = subprocess.run(command + ["signin", "grafana", "--minutes", "2"], env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, (out.stdout, out.stderr)
    port = int(re.search(r"ssh -N -L 5901:127\.0\.0\.1:(\d+) ubuntu@agent-compute-01\n", out.stdout).group(1))
    assert 5990 <= port <= 5999
    password = re.search(r"password (\S{8}) \(once\)", out.stdout).group(1)
    assert set(password) <= set(browser.VNC_ALPHABET), password
    assert "sign-in to grafana ended: the viewer left; the profile is kept" in out.stdout, out.stdout
    lines = log.read_text().splitlines()
    xvfb = next(line for line in lines if line.startswith("xvfb "))
    display = xvfb.split()[1]
    assert xvfb == f"xvfb {display} -screen 0 1280x900x24 -nolisten tcp -auth " + xvfb.split("-auth ")[1], xvfb
    vnc = next(line for line in lines if line.startswith("x11vnc ")).split()[1:]
    assert vnc[vnc.index("-display") + 1] == display and "-localhost" in vnc and "-noipv6" in vnc and "-once" in vnc
    assert vnc[vnc.index("-rfbport") + 1] == str(port) and vnc[vnc.index("-timeout") + 1] == "120"
    for flag in ("-noremote", "-nocmds", "-norc"):
        assert flag in vnc, flag
    assert not any(word in vnc for word in ("-nopw", "-forever", "-shared", "-viewonly")), vnc
    assert "password-length 8" in lines
    # The sign-in browser gets the display and its cookie, and nothing else of the caller's environment (FAKE_LOG, here).
    assert f"node signin.js DISPLAY,HOME,PATH,PLAYWRIGHT_BROWSERS_PATH,XAUTHORITY {display} https://grafana.doku-lab.net/" in lines, lines
    assert not list((work / "sockets").iterdir()), "Xvfb ended (its socket removed)"
    left = [p for p in (work / "scratch").rglob("dokulab-browser-*")]
    assert not left and list((work / "scratch").rglob("playwright-mcp")), f"the run's folder (cookie, password file) removed: {left}"
    os.environ["DOKULAB_BROWSER_STATE"] = str(work / "state")
    try:
        assert browser.ProfileLock(browser.read_profile("grafana")["path"]).free()
        with browser.ProfileLock(browser.read_profile("grafana")["path"]):
            busy = subprocess.run(command + ["signin", "grafana"], env=env, capture_output=True, text=True, timeout=30)
        assert busy.returncode == browser.EX_TEMPFAIL and "open in another browser" in busy.stderr, busy.stderr
        refused = subprocess.run(command + ["signin", "grafana", "--minutes", "61"], env=env, capture_output=True, text=True, timeout=30)
        assert refused.returncode == browser.EX_USAGE and "--minutes is 1 to 60" in refused.stderr, refused.stderr
    finally:
        del os.environ["DOKULAB_BROWSER_STATE"]
    print("PASS: a sign-in (stand-ins for Xvfb, xauth, x11vnc and node): its own display and cookie, x11vnc on loopback "
          "for one viewer with a one-time password it removes, the instructions, the end when the viewer leaves, nothing "
          "left, the profile free again; refused while the profile is open and past 60 minutes")


def main():
    with tempfile.TemporaryDirectory(prefix="agent-browser-test-") as work:
        work = Path(work)
        for sub in ("profiles", "runs", "signin", "live"):
            (work / sub).mkdir()
        test_role()
        test_user_scope()
        test_profiles(work / "profiles")
        test_runs(work / "runs")
        test_signin_with_stand_ins(work / "signin")
        test_live_profile(work / "live")
    print("agent-browser: all tests passed")


if __name__ == "__main__":
    sys.exit(main())
