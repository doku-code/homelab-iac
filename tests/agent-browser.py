#!/usr/bin/env python3
"""The agents' browsers on agent-compute-01 (#1066, docs/guides/agent-compute.md "Browser"), offline: no host, no root,
no credential. `make agent-compute-check` runs it after tests/agent-compute.py.

It checks:
- the role: dokulab-browser installed root-owned, its launcher beside it (the same file, by name), its configuration
  rendered with every key it reads; no sudo rule, no root helper, no system unit (each account runs its browsers as
  itself); the user slice and the scope's limits; the packages a headed browser needs; sign-ins for the lead's account
  only; the registered command in its new form, and the rollback rendering it as before #1066;
- the user scope: only for an account whose user manager answers on its runtime directory's bus, never inside one
  already; the systemd-run --user it builds (the slice, the limits, OOMPolicy=stop, the command by absolute path);
- profiles: names and origins, directory and files private, Chromium's "continue where you left off" written at
  creation; an interrupted creation leaves no name behind and a half-made profile can be removed; the lock exclusive
  across processes, free again when its holder is killed, and looked at without being taken; a killed browser's
  singleton files and leftover process cleared, nothing else touched;
- runs: directories private, those of killed runs removed, a live one's kept; the per-account slots; the MCP settings
  per mode (through the launcher; otherwise as before #1066); children of a run die with it and start at
  oom_score_adj 800; the scores of a run's descendants raised, never lowered; orphans collected; a browser's main
  process found among its children, and its memory of its own counted;
- the launcher, with a stand-in Chromium: slot and profile lock held by Chromium itself and free when it is killed; a
  busy profile and a full house refused in words an agent can act on; the build chosen; no browser while the session's
  scope says OOMPolicy=stop; a browser ended for memory said once, by the next start;
- a run with a stand-in MCP server: its agent killed (SIGKILL) while the server is stopped (SIGSTOP), and wrapper,
  server, Chromium, Xvfb, lock and slot gone within a bounded time; a second signal during the clean-up does not cut
  Chromium's close short; a browser past the memory watch ended, the next start told why, the one after that allowed;
- a sign-in, with stand-ins for Xvfb, xauth, x11vnc and node: its own display, the X cookie given to xauth on standard
  input and on no command line, x11vnc on loopback for one viewer with a one-time password file it removes, the
  instructions, the end when the viewer leaves, the browser given nothing of the caller's environment, nothing left;
  refused for an account not listed, while the profile is open, and past 60 minutes;
- where Playwright and its Chromium are installed (agent-compute-01) and loopback is allowed, the real browser through
  the command: refused while this session's scope says stop, every process at oom_score_adj 800 or more, a server
  without a browser holding no slot, a session cookie kept across a restart, another origin blocked, a second browser
  on the profile and one past the slots refused as errors of that call, the lock free after a kill -9, nothing left.
  The merge gate's steps unit denies loopback (MERGE_GATE_NO_LOOPBACK): that last part is skipped there, and wherever
  Playwright is not installed (CI).
"""
from __future__ import annotations

import http.server
import importlib.util
import json
import os
import re
import shutil
import socket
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
ME = browser.account().pw_name
# The account the stand-ins' processes run as, seen from a clean environment (under fakeroot, CI's root locally, the
# test itself is "root" while what it starts with a clean environment is not).
RUNS_AS = subprocess.run(["id", "-un"], env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True).stdout.strip()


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


def wait_for(condition, seconds=20.0, step=0.1):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(step)
    return condition()


def alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def test_role():
    tasks = yaml.safe_load((ROLE / "tasks/browser.yml").read_text())
    by_name = {t["name"]: t for t in tasks}
    values = variables()
    install = by_name["Install dokulab-browser"]["ansible.builtin.copy"]
    assert install == {"src": "dokulab-browser.py", "dest": "{{ agent_compute_browser_wrapper }}", "owner": "root", "group": "root",
                       "mode": "0755"}, install
    link = next(t for t in tasks if t["name"].startswith("Install dokulab-browser's launcher"))["ansible.builtin.file"]
    assert link == {"src": "{{ agent_compute_browser_wrapper }}", "dest": "{{ agent_compute_browser_launcher }}", "state": "link",
                    "force": True, "owner": "root", "group": "root"}, link  # a first --check: the wrapper not there yet
    # The registered command changes last (review round 2, point 5): after the wrapper, its launcher, its configuration.
    order = [t["name"] for t in tasks]
    command_at = order.index("Install the browser server's command")
    assert command_at == len(order) - 1, order
    for name in ("Install dokulab-browser", "Write the browsers' configuration (paths, limits; read by dokulab-browser)"):
        assert order.index(name) < command_at, name
    assert order.index(next(n for n in order if n.startswith("Install dokulab-browser's launcher"))) < command_at
    assert values["agent_compute_browser_wrapper"] == "/usr/local/bin/dokulab-browser"
    assert Path(values["agent_compute_browser_launcher"]).name == browser.LAUNCHER, "the launcher is chosen by its name"
    assert sorted(p.name for p in FILES.glob("*.py")) == ["dokulab-browser.py"], "one program, no helper"
    text = (FILES / "dokulab-browser.py").read_text()
    assert text.startswith("#!/usr/bin/python3 -I\n"), "isolated mode, the system's Python"
    imported = set(re.findall(r"^import (\w+)", text, re.M)) | set(re.findall(r"^from (\w+)", text, re.M))
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}, imported - set(sys.stdlib_module_names)
    # No right is added (lead's comments 3995 and 4126): no sudo, no setuid, no system unit, no polkit rule, no
    # delegation.
    role = (ROLE / "tasks/browser.yml").read_text() + (ROLE / "tasks/browser_clients.yml").read_text()
    for word in ("sudoers", "polkit", "setuid", "/etc/systemd/system/", "linger", "become_user: root", "Delegate"):
        assert word not in role, word
    assert not re.search(r"\bsudo\b", text), "dokulab-browser never calls sudo"
    assert "cgroup.procs" not in text and "subtree_control" not in text, "no cgroup of its own outside systemd"
    slice_task = by_name["Install the browsers' user slice"]["ansible.builtin.template"]
    assert slice_task["dest"] == "/etc/systemd/user/{{ agent_compute_browser_slice }}" and slice_task["mode"] == "0644"
    config = rendered_config()
    assert config["node"] == "/usr/local/share/mise/installs/node/26.15.0/bin/node"
    assert config["mcp_cli"] == "/opt/playwright-mcp/node_modules/@playwright/mcp/cli.js" and config["browsers"] == "/opt/playwright-browsers"
    assert config["ssh_target"] == f"{LEAD}@agent-compute-01" and config["scratch"] == "/srv/agents/scratch"
    assert config["per_account"] == 3 and config["wrapper"] == "/usr/local/bin/dokulab-browser"
    assert config["launcher"] == "/usr/local/bin/dokulab-browser-chromium" and config["systemctl"] == "/usr/bin/systemctl"
    assert config["watch_mib"] == 1280, "the lead's figure (comment 4126)"
    assert config["signin_accounts"] == [LEAD], "a person's sign-in only in the lead's account (the review's rule)"
    # Review round 2, point 6: in a user scope the watch acts before the kernel's wall, so its message is seen.
    assert config["watch_mib"] < int(config["scope"]["MemoryMax"].rstrip("M")), (config["watch_mib"], config["scope"])
    with tempfile.NamedTemporaryFile("w", suffix=".json") as handle:
        json.dump(config, handle)
        handle.flush()
        assert browser.load_config(handle.name) == config, "the command reads the rendered configuration, every key"
    slice_unit = render("dokulabbrowsers.slice.j2")
    assert values["agent_compute_browser_slice"] == "dokulabbrowsers.slice"
    for key in ("CPUWeight=20", "MemoryHigh=2G", "MemoryMax=2560M", "TasksMax=2048"):
        assert f"\n{key}\n" in slice_unit, key
    scope = config["scope"]
    assert scope == {"MemoryHigh": "1G", "MemoryMax": "1536M", "MemorySwapMax": "512M", "TasksMax": 512}, scope
    for package in ("xvfb", "x11vnc", "xauth"):
        assert package in values["agent_compute_browser_apt"], package
    assert config["signin_minutes"] == {"default": 15, "max": 60} and config["vnc_ports"] == [5990, 5999]
    # The registered command: the same path as before #1066, now through dokulab-browser; the rollback renders it as it was.
    scoped = render("dokulab-playwright-mcp.j2")
    assert scoped.strip().endswith("exec /usr/bin/python3 -I /usr/local/bin/dokulab-browser mcp"), scoped
    before = render("dokulab-playwright-mcp.j2", agent_compute_browser_scoped=False)
    assert "--config /etc/dokulab/playwright-mcp.json --output-dir \"$out\" \"$@\"" in before and "dokulab-browser" not in before.split("set -eu", 1)[1]
    assert values["agent_compute_browser_command"] == "/usr/local/bin/dokulab-playwright-mcp", "the accounts' registration is unchanged"
    # The ephemeral server's settings: the ones before #1066 (still in /etc/dokulab/playwright-mcp.json), Chromium
    # started through the launcher.
    old = json.loads(render("playwright-mcp.json.j2"))
    old["browser"]["launchOptions"]["executablePath"] = config["launcher"]
    assert browser.mcp_config(config, None, False) == old
    print("PASS: the role installs dokulab-browser, its launcher and its configuration, a user slice, Xvfb, x11vnc, xauth; "
          "no sudo, no helper, no system unit, no delegation; sign-ins for the lead's account only; the registered command "
          "through dokulab-browser, its rollback as before")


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
    assert properties == ["MemoryHigh=1G", "MemoryMax=1536M", "MemorySwapMax=512M", "TasksMax=512", "OOMPolicy=stop"], properties
    assert argv[argv.index("--"):] == ["--", "/usr/bin/python3", "-I", "/usr/local/bin/dokulab-browser", "mcp", "--profile", "grafana"]
    # A sign-in goes the same way: in a scope of its own where a user manager answers (the lead's account).
    args = browser.parser().parse_args(["signin", "grafana", "--minutes", "5"])
    assert browser.words(args) == ["signin", "grafana", "--minutes", "5"]
    assert browser.words(browser.parser().parse_args(["mcp", "--headed"])) == ["mcp", "--headed"]
    text = (FILES / "dokulab-browser.py").read_text()
    main = text[text.index("def main("):]
    assert main.index('os.environ["DOKULAB_BROWSER_IN_SCOPE"] = "1"') < main.index("os.execvp(argv[0], argv)")
    assert main.index("read_profile(profile_name(args.profile))") < main.index("user_manager("), "names checked before the scope"
    assert main.index("run_launcher(") < main.index("parser().parse_args"), "the launcher's arguments are Chromium's, not parsed"
    print("PASS: a user scope only where the account's user manager answers, never nested, for a run and a sign-in alike; "
          "systemd-run --user into the browsers' slice with the scope's limits and OOMPolicy=stop, the command by absolute path")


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
    # An interrupted creation (review point 8): nothing under the name, the name free for the next try; a crash's
    # .new- folder is not a profile and `clean` removes it; a half-made profile (no profile.json) can be removed.
    rename = browser.os.rename
    browser.os.rename = lambda *a: (_ for _ in ()).throw(OSError("interrupted"))
    try:
        browser.create_profile("wiki", ["https://wiki.doku-lab.net"])
        raise AssertionError("created without its rename")
    except OSError:
        pass
    finally:
        browser.os.rename = rename
    assert not (work / "state/profiles/wiki").exists() and not list((work / "state/profiles").glob(".new-*")), "nothing left"
    browser.create_profile("wiki", ["https://wiki.doku-lab.net"])
    crashed = work / "state/profiles/.new-wiki-abc123"
    crashed.mkdir(mode=0o700)
    os.utime(crashed, (time.time() - 3600, time.time() - 3600))
    half = work / "state/profiles/broken"
    half.mkdir(mode=0o700)
    assert browser.profile_names() == ["broken", "grafana", "wiki"], "a .new- folder is never listed"
    try:
        browser.read_profile("broken")
        raise AssertionError("a profile without profile.json read")
    except browser.Refused as error:
        assert "profile remove broken" in str(error), error
    browser.remove_profile("broken")
    assert not half.exists()
    (work / "config.json").write_text(json.dumps({**rendered_config(), "scratch": str(work / "scratch")}))
    out = subprocess.run([sys.executable, "-I", "-B", str(FILES / "dokulab-browser.py"), "clean"], capture_output=True, text=True,
                         env={**os.environ, "DOKULAB_BROWSER_CONFIG": str(work / "config.json")})
    assert out.returncode == 0 and ".new-wiki-abc123: an interrupted profile creation, removed" in out.stdout, (out.stdout, out.stderr)
    assert not crashed.exists() and (work / "state/profiles/wiki/profile.json").exists()
    browser.remove_profile("wiki")
    # The lock: exclusive across processes, free again when its holder is killed (the kernel lets go).
    holder = subprocess.Popen([sys.executable, "-c", "import fcntl, os, sys, time; fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600); "
                               "fcntl.flock(fd, fcntl.LOCK_EX); print('held', flush=True); time.sleep(60)",
                               str(path / "lock")], stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline().strip() == "held"
    lock = browser.ProfileLock(path)
    assert not lock.free() and lock.holder() == str(holder.pid), (lock.holder(), holder.pid)
    try:
        lock.__enter__()
        raise AssertionError("taken while held")
    except browser.Refused as error:
        assert error.code == browser.EX_TEMPFAIL and str(holder.pid) in str(error) and "browser_close" in str(error)
    # Without /proc/locks (a sandbox that shows processes only, as the merge gate's) the open files name the same holder.
    bare = work / "proc"
    (bare / str(holder.pid)).mkdir(parents=True)
    (bare / str(holder.pid) / "fdinfo").symlink_to(f"/proc/{holder.pid}/fdinfo")
    assert browser.flock_holder(path / "lock", bare) == holder.pid
    holder.kill()
    holder.wait()
    assert browser.flock_holder(path / "lock", bare) is None
    assert lock.free(), "free once the holder was killed"
    with browser.ProfileLock(path) as held:
        assert held.holder() == str(os.getpid()) and not browser.ProfileLock(path).free()
    # A look never takes the lock (review point 9): `status` cannot refuse someone's start.
    flock = browser.fcntl.flock
    browser.fcntl.flock = lambda *a: (_ for _ in ()).throw(AssertionError("free() took the lock"))
    try:
        assert browser.ProfileLock(path).free() and browser.ProfileLock(work, "no-such-lock").free()
    finally:
        browser.fcntl.flock = flock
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
    print("PASS: profiles: names and origins checked, directory and files private, Chromium keeps session cookies; an "
          "interrupted creation leaves no name, a half-made profile is removed, clean takes a crash's folder; the lock is "
          "exclusive, free again when its holder is killed, and looked at without being taken; a killed browser's "
          "leftovers cleared, nothing else touched")


def test_runs(work: Path):
    config = {**rendered_config(), "scratch": str(work / "scratch")}
    base = browser.scratch_base(config)
    run, output = browser.run_directories(config)
    assert run.parent == base and output == base / "playwright-mcp" and (output.stat().st_mode & 0o777) == 0o700
    (run / "pid").write_text(f"{os.getpid()} {browser.start_time(os.getpid())}\n")
    dead = subprocess.Popen(["true"])
    dead.wait()
    ended = base / "dokulab-browser-ended"
    ended.mkdir()
    (ended / "pid").write_text(f"{dead.pid}\n")
    (ended / "Xauthority").write_text("cookie")
    reused = base / "dokulab-browser-reused"
    reused.mkdir()
    (reused / "pid").write_text(f"{os.getpid()} {browser.start_time(os.getpid()) - 1}\n")  # that pid, another process
    fresh = base / "dokulab-browser-fresh"
    fresh.mkdir()
    assert sorted(browser.stale_runs(base)) == sorted([ended, reused]) and run.exists() and fresh.exists(), \
        "a live run and one just created are kept; a pid file naming a reused pid is not a live run"
    shutil.rmtree(run)
    shutil.rmtree(fresh)
    # The account's slots: per_account browsers at once, the next refused; a slot is free again when its holder ends.
    os.environ["DOKULAB_BROWSER_STATE"] = str(work / "state")
    held = [browser.take_slot({**config, "per_account": 2}) for _ in range(2)]
    try:
        browser.take_slot({**config, "per_account": 2})
        raise AssertionError("a third browser with two slots")
    except browser.Refused as error:
        assert error.code == browser.EX_TEMPFAIL and "2 browsers running already" in str(error) and "browser_close" in str(error)
    held[0].__exit__()
    held[0] = browser.take_slot({**config, "per_account": 2})
    for slot in held:
        slot.__exit__()
    # The MCP configuration of a profile: its directory, its origins, Chromium through the launcher; the sandbox on.
    browser.create_profile("grafana", ["https://grafana.doku-lab.net"])
    profile = browser.read_profile("grafana")
    del os.environ["DOKULAB_BROWSER_STATE"]
    settings = browser.mcp_config(config, profile, False)
    launch = {"headless": True, "chromiumSandbox": True, "executablePath": "/usr/local/bin/dokulab-browser-chromium"}
    assert settings == {"browser": {"browserName": "chromium", "isolated": False, "userDataDir": str(profile["chromium"]),
                                    "launchOptions": launch}, "timeouts": {"idle": 600000},
                        "network": {"allowedOrigins": ["https://grafana.doku-lab.net"]}}, settings
    headed = browser.mcp_config(config, None, True)
    assert headed["browser"]["launchOptions"] == {**launch, "headless": False} and headed["browser"]["isolated"]
    assert [browser.binary_for(None, False), browser.binary_for(profile, False), browser.binary_for(None, True)] == \
        ["headless-shell", "chromium", "chromium"], "Playwright's own choice of build, kept"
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
    # A browser's main process among its children (theirs carry --type=), and its memory of its own.
    fake = Standins(work / "standins")
    fake_config = fake.config()
    chrome = str(browser.binaries(fake_config)["chromium"])
    root = subprocess.Popen([chrome, "-c", "import subprocess, sys, time; b = bytearray(64 << 20); b[::4096] = b'x' * len(b[::4096]); "
                             "subprocess.Popen([sys.argv[1], '-c', 'import time; time.sleep(30)', '--type=renderer']); time.sleep(30)", chrome])
    try:
        assert wait_for(lambda: len(browser.descendants(root.pid)) == 1, 10)
        renderer = browser.descendants(root.pid)[0]
        assert browser.browser_roots(fake_config, [root.pid, renderer]) == [root.pid], "the main process, not a renderer"
        assert wait_for(lambda: browser.own_memory([root.pid]) > 60 << 20, 10), browser.own_memory([root.pid])
        assert browser.own_memory([renderer]) < 60 << 20, "shared libraries are not counted as the browser's own"
    finally:
        signal_tree(root.pid, signal.SIGKILL)
        root.wait()
    fake_proc = work / "fake-proc"
    (fake_proc / "4242").mkdir(parents=True)
    (fake_proc / "4242" / "statm").write_text("1000 300 100 1 0 200 0\n")
    (fake_proc / "4242" / "status").write_text("Name:\tchrome\nVmRSS:\t1200 kB\nVmSwap:\t  2048 kB\n")
    page = os.sysconf("SC_PAGE_SIZE")
    assert browser.own_memory([4242], fake_proc) == 200 * page + 2048 * 1024, "swapped out counts (round 2, point 7)"
    print("PASS: run directories private, those of killed runs removed; the account's slots; the MCP settings per mode, "
          "through the launcher; a run's children die with it at score 800, its descendants' scores raised and never "
          "lowered, orphans collected; a browser's main process found, its own memory counted, swap included")


def signal_tree(pid: int, sig: int) -> None:
    for each in [pid, *browser.descendants(pid)]:
        try:
            os.kill(each, sig)
        except ProcessLookupError:
            pass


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

# The stand-in Chromium: Python under the build's name (argv[0] is the binary's path, as Chromium's), the script given
# first among Playwright's arguments. It records its pid and arguments, may take memory, and closes slowly on SIGTERM
# (a Chromium writing its cookies) when told to.
FAKE_CHROME = """
import json, os, signal, sys, time
home = os.environ["HOME"]
behaviour = json.load(open(os.path.join(home, "chrome.json"))) if os.path.exists(os.path.join(home, "chrome.json")) else {}
n = len([f for f in os.listdir(home) if f.startswith("chrome-") and f[7:].isdigit()])
open(os.path.join(home, f"chrome-{n}"), "w").write(json.dumps({"pid": os.getpid(), "argv": open("/proc/self/cmdline").read().split("\\0")[:-1], "binary": os.environ.get("DOKULAB_BROWSER_BINARY")}))
def term(*_):
    time.sleep(behaviour.get("flush_seconds", 0))
    sockets = os.path.join(home, "sockets")
    shown = os.path.isdir(sockets) and bool(os.listdir(sockets))  # its display still there while it closes
    open(os.path.join(home, f"flushed-{n}"), "w").write("display-up" if shown else "display-gone")
    os._exit(0)
deaf = {"left": 1 if behaviour.get("deaf_once") else 0}
def on_term(*_):
    if deaf["left"]:
        deaf["left"] -= 1
        return
    term()
signal.signal(signal.SIGTERM, signal.SIG_IGN if behaviour.get("ignore_term") else on_term)
if behaviour.get("lower"):
    open("/proc/self/oom_score_adj", "w").write("0")  # as Chromium does with its own (the browser, its zygotes)
held = bytearray(0)
if n == 0 and behaviour.get("first_mib"):
    held = bytearray(behaviour["first_mib"] << 20)
    held[::4096] = b"x" * len(held[::4096])
while True:
    time.sleep(0.2)
"""

# The stand-in MCP server: reads the run's settings as Playwright does and starts the browser through the launcher
# (executablePath), `launches` times one after the other, logging each launcher's exit code and words; then waits.
FAKE_NODE = """#!/usr/bin/python3
import json, os, signal, subprocess, sys, time
home = os.environ["HOME"]
behaviour = json.load(open(os.path.join(home, "node.json"))) if os.path.exists(os.path.join(home, "node.json")) else {}
log = lambda text: open(os.path.join(home, "node.log"), "a").write(text + "\\n")
open(os.path.join(home, "node.pid"), "w").write(str(os.getpid()))
if behaviour.get("ignore_term"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
settings = json.load(open(sys.argv[sys.argv.index("--config") + 1]))
data = settings["browser"].get("userDataDir") or os.path.join(home, "playwright_chromiumdev_profile-1")
log(f"singleton-lock {os.path.lexists(os.path.join(data, 'SingletonLock'))}")  # as Playwright looks, before it launches
for attempt in range(behaviour.get("launches", 1)):
    p = subprocess.Popen([settings["browser"]["launchOptions"]["executablePath"], os.path.join(home, "chrome.py"),
                          f"--user-data-dir={data}", "--headless"], stderr=subprocess.PIPE, text=True)
    err = p.communicate()[1]
    log(f"launch {attempt} rc={p.returncode} {err.strip()}")
while True:
    time.sleep(0.2)
"""


class Standins:
    """A stand-in Chromium build (both names), MCP server, systemctl and cgroup file, and the launcher by its name."""

    def __init__(self, work: Path, policy: str = "continue"):
        self.work = work
        work.mkdir(parents=True, exist_ok=True)
        python = os.path.realpath(sys.executable)
        for pattern in browser.BINARIES.values():
            path = work / "browsers" / pattern.replace("*", "1")
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                path.symlink_to(python)
        (work / "chrome.py").write_text(FAKE_CHROME)
        (work / "node").write_text(FAKE_NODE)
        (work / "node").chmod(0o755)
        (work / "systemctl").write_text('#!/bin/sh\nprintf "%s " "$@" >> "$HOME/systemctl.log"; echo >> "$HOME/systemctl.log"\n'
                                        'case "$(cat "$HOME/oom-policy")" in\n'
                                        '  fail) echo "Failed to connect to bus" >&2; exit 1 ;;\n'
                                        '  hang) exec sleep 30 ;;\n'
                                        '  empty) ;;\n'
                                        '  *) cat "$HOME/oom-policy" ;;\n'
                                        'esac\n')
        (work / "systemctl").chmod(0o755)
        (work / "oom-policy").write_text(policy + "\n")
        (work / "cgroup").write_text("0::/dokulab.slice/dokulab-workers.slice/run-p1-i2.scope\n")
        (work / "bin").mkdir(exist_ok=True)
        # The launcher as the role installs it: the program (0755) under the launcher's name.
        launcher = work / "bin" / browser.LAUNCHER
        shutil.copyfile(FILES / "dokulab-browser.py", launcher)
        launcher.chmod(0o755)
        # The wrapper with the system's configuration at a path of the test's own (signin_accounts is read only there).
        program = (FILES / "dokulab-browser.py").read_text()
        assert program.count('SYSTEM_CONFIG = "/etc/dokulab/browser.json"') == 1
        (work / "bin" / "dokulab-browser").write_text(program.replace('SYSTEM_CONFIG = "/etc/dokulab/browser.json"',
                                                                      f'SYSTEM_CONFIG = "{work / "system.json"}"'))
        self.system([])
        (work / "state").mkdir(mode=0o700, exist_ok=True)

    def config(self, **extra) -> dict:
        return {**rendered_config(), "browsers": str(self.work / "browsers"), "launcher": str(self.work / "bin" / browser.LAUNCHER),
                "systemctl": str(self.work / "systemctl"), "cgroup_file": str(self.work / "cgroup"), "node": str(self.work / "node"),
                "scratch": str(self.work / "scratch"), **extra}

    def system(self, accounts: list[str]) -> None:
        (self.work / "system.json").write_text(json.dumps({"signin_accounts": accounts}))

    def write(self, **extra) -> Path:
        path = self.work / "browser.json"
        path.write_text(json.dumps(self.config(**extra)))
        return path

    def env(self, **extra) -> dict:
        return {"PATH": "/usr/bin:/bin", "HOME": str(self.work), "DOKULAB_BROWSER_CONFIG": str(self.work / "browser.json"),
                "DOKULAB_BROWSER_STATE": str(self.work / "state"), "DOKULAB_BROWSER_NO_SCOPE": "1", **extra}

    def chromes(self) -> list[dict]:
        return [json.loads(p.read_text()) for p in sorted(self.work.glob("chrome-[0-9]*"), key=lambda p: int(p.name[7:]))]


def test_launcher(work: Path):
    """The launcher as Playwright starts it (review point 1): it becomes Chromium holding the slot and the lock."""
    fake = Standins(work)
    fake.write(per_account=1)
    env = fake.env()
    os.environ["DOKULAB_BROWSER_STATE"] = str(work / "state")
    chromium = browser.create_profile("grafana", ["https://grafana.doku-lab.net"]) / "chromium"
    profile = chromium.parent
    launcher = str(work / "bin" / browser.LAUNCHER)
    started = []
    try:
        first = subprocess.Popen([launcher, str(work / "chrome.py"), f"--user-data-dir={chromium}", "--headless"], env=env)
        started.append(first)
        assert wait_for(lambda: len(fake.chromes()) == 1, 15), "the stand-in Chromium started"
        record = fake.chromes()[0]
        assert record["pid"] == first.pid and record["argv"][0] == str(browser.binaries(fake.config())["chromium"]), \
            "the launcher became Chromium (exec): the same process, Chromium's binary"
        assert record["argv"][1:] == [str(work / "chrome.py"), f"--user-data-dir={chromium}", "--headless"], record["argv"]
        assert browser.ProfileLock(profile).holder() == str(first.pid), "the profile's lock is Chromium's"
        assert browser.ProfileLock(work / "state/slots", "0").holder() == str(first.pid), "so is the slot"
        assert Path(f"/proc/{first.pid}/oom_score_adj").read_text().strip() == "800"
        busy = subprocess.run([launcher, str(work / "chrome.py"), f"--user-data-dir={chromium}"], env=env, capture_output=True, text=True, timeout=30)
        assert busy.returncode == browser.EX_TEMPFAIL and "profile grafana is open in another browser" in busy.stderr, busy.stderr
        assert "browser_close" in busy.stderr, "words the agent can act on"
        full = subprocess.run([launcher, str(work / "chrome.py"), f"--user-data-dir={work / 'playwright_chromiumdev_profile-x'}"],
                              env=env, capture_output=True, text=True, timeout=30)
        assert full.returncode == browser.EX_TEMPFAIL and " has 1 browsers running already (dokulab-browser status)" in full.stderr, full.stderr
        assert len(fake.chromes()) == 1, "nothing started for a refusal"
        os.kill(first.pid, signal.SIGKILL)
        first.wait()
        assert browser.ProfileLock(profile).free() and browser.ProfileLock(work / "state/slots", "0").free(), "free after a kill -9"
        # The build: Playwright's choice for an ephemeral headless browser, the full Chromium otherwise.
        fake.write(per_account=3)
        shell = subprocess.Popen([launcher, str(work / "chrome.py"), f"--user-data-dir={work / 'playwright_chromiumdev_profile-y'}"],
                                 env={**env, "DOKULAB_BROWSER_BINARY": "headless-shell"})
        started.append(shell)
        assert wait_for(lambda: len(fake.chromes()) == 2, 15)
        assert fake.chromes()[1]["argv"][0] == str(browser.binaries(fake.config())["headless-shell"])
        assert browser.ProfileLock(profile).free(), "an ephemeral browser takes no profile's lock"
        shell.kill()
        shell.wait()
        # No browser while the session's scope says stop (lead's comment 4126); its own user scope is not asked.
        (work / "oom-policy").write_text("stop\n")
        stopped = subprocess.run([launcher, str(work / "chrome.py"), f"--user-data-dir={chromium}"], env=env, capture_output=True, text=True, timeout=30)
        assert stopped.returncode == browser.EX_TEMPFAIL and "run-p1-i2.scope has OOMPolicy=stop" in stopped.stderr, stopped.stderr
        assert (work / "systemctl.log").read_text().splitlines()[-1].strip() == "show -p OOMPolicy --value -- run-p1-i2.scope"
        (work / "cgroup").write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/dokulab-browser-0a1b.scope\n")
        assert browser.own_unit(str(work / "cgroup")) == ("dokulab-browser-0a1b.scope", True)
        own = subprocess.Popen([launcher, str(work / "chrome.py"), f"--user-data-dir={chromium}"], env=env)
        started.append(own)
        assert wait_for(lambda: len(fake.chromes()) == 3, 15), "in its own browser scope, OOMPolicy=stop is the design"
        own.kill()
        own.wait()
        (work / "cgroup").write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/claude-rc@x.service\n")
        browser_config = fake.config()
        assert browser.own_unit(str(work / "cgroup")) == ("claude-rc@x.service", True)
        home, os.environ["HOME"] = os.environ["HOME"], str(work)  # the stand-in systemctl's files
        try:
            browser.check_scope(browser_config)
            raise AssertionError("a user service saying stop accepted")
        except browser.Refused as error:
            assert "claude-rc@x.service has OOMPolicy=stop" in str(error), error
        finally:
            os.environ["HOME"] = home
        assert (work / "systemctl.log").read_text().splitlines()[-1].strip() == "--user show -p OOMPolicy --value -- claude-rc@x.service"
        # Review round 2, point 1: it fails closed. Only continue starts a browser; kill, no answer, a failed or a hung
        # systemctl, and a process in no unit all refuse.
        (work / "cgroup").write_text("0::/dokulab.slice/dokulab-workers.slice/run-p1-i2.scope\n")
        home, os.environ["HOME"] = os.environ["HOME"], str(work)
        try:
            for answer, said in (("kill", "OOMPolicy=kill:"), ("empty", "OOMPolicy=unknown (no answer)"),
                                 ("fail", "OOMPolicy=unknown (systemctl exited 1)"),
                                 ("hang", "OOMPolicy=unknown (systemctl did not answer within 10 s)")):
                (work / "oom-policy").write_text(answer + "\n")
                try:
                    browser.check_scope(browser_config)
                    raise AssertionError(f"systemctl answering {answer!r} accepted")
                except browser.Refused as error:
                    assert said in str(error) and error.code == browser.EX_TEMPFAIL, (answer, str(error))
            (work / "oom-policy").write_text("continue\n")
            browser.check_scope(browser_config)
            for text in ("0::/\n", "0::/dokulab.slice\n", ""):
                (work / "cgroup").write_text(text)
                try:
                    browser.check_scope(browser_config)
                    raise AssertionError(f"no unit ({text!r}) accepted")
                except browser.Refused as error:
                    assert "runs in no systemd unit" in str(error), error
        finally:
            os.environ["HOME"] = home
        (work / "oom-policy").write_text("fail\n")
        (work / "cgroup").write_text("0::/dokulab.slice/dokulab-workers.slice/run-p1-i2.scope\n")
        failed = subprocess.run([launcher, str(work / "chrome.py"), f"--user-data-dir={chromium}"], env=env, capture_output=True, text=True, timeout=30)
        assert failed.returncode == browser.EX_TEMPFAIL and "systemctl exited 1" in failed.stderr, failed.stderr
        assert len(fake.chromes()) == 3, "nothing started when the scope cannot be read"
        (work / "oom-policy").write_text("continue\n")
        # A browser ended for memory: the next start says so, once.
        run = work / "scratch" / "run-x"
        run.mkdir(parents=True)
        (run / "ended").write_text("the browser was ended at 1400 MiB of its own memory\n")
        told = subprocess.run([launcher, str(work / "chrome.py"), f"--user-data-dir={chromium}"], env={**env, "DOKULAB_BROWSER_RUN": str(run)},
                              capture_output=True, text=True, timeout=30)
        assert told.returncode == browser.EX_TEMPFAIL and "ended at 1400 MiB" in told.stderr and not (run / "ended").exists(), told.stderr
    finally:
        for process in started:
            if process.poll() is None:
                process.kill()
                process.wait()
        del os.environ["DOKULAB_BROWSER_STATE"]
    print("PASS: the launcher becomes Chromium holding the slot and the profile's lock, both free after a kill -9; a busy "
          "profile and a full house refused in words an agent can act on, nothing started; the build chosen; no browser "
          "unless the session's scope says OOMPolicy=continue (stop, kill, no answer, systemctl failed or hung, no unit: "
          "refused), its own browser scope not asked; a memory end said once")


AGENT = """
import subprocess, sys, time
p = subprocess.Popen(sys.argv[1:], stdin=subprocess.PIPE)
print(p.pid, flush=True)
time.sleep(120)
"""


def run_parts(fake: Standins) -> tuple[int, int, int]:
    """node, Chromium and Xvfb of the run, once all three are up."""
    assert wait_for(lambda: (fake.work / "node.pid").exists() and fake.chromes(), 20), "the run's server and browser started"
    node = int((fake.work / "node.pid").read_text())
    chrome = fake.chromes()[0]["pid"]
    stand_in = str(fake.work / "bin/Xvfb").encode()
    xvfb = [int(p.name) for p in Path("/proc").iterdir() if p.name.isdigit() and alive(int(p.name))
            and stand_in in (p / "cmdline").read_bytes().split(b"\0")]
    assert len(xvfb) == 1, xvfb
    xvfb = xvfb[0]
    return node, chrome, xvfb


def test_run_ends(work: Path):
    """The run with a stand-in MCP server (review points 4 and 7, the memory watch of comment 4126)."""
    fake = Standins(work)
    for name, text in (("Xvfb", FAKE_XVFB), ("xauth", FAKE_XAUTH)):
        (work / "bin" / name).write_text(text)
        (work / "bin" / name).chmod(0o755)
    (work / "sockets").mkdir()
    fake.write(xvfb=str(work / "bin/Xvfb"), xauth=str(work / "bin/xauth"), x_sockets=str(work / "sockets"), x_locks=str(work / "sockets"))
    env = fake.env(FAKE_X_SOCKETS=str(work / "sockets"))
    os.environ["DOKULAB_BROWSER_STATE"] = str(work / "state")
    profile = browser.create_profile("grafana", ["https://grafana.doku-lab.net"])
    del os.environ["DOKULAB_BROWSER_STATE"]
    command = [sys.executable, "-I", "-B", str(FILES / "dokulab-browser.py"), "mcp", "--profile", "grafana", "--headed"]

    def reset():
        for path in [*work.glob("chrome-*"), *work.glob("flushed-*"), work / "node.pid", work / "node.log", work / "node.json", work / "chrome.json"]:
            if path.exists():
                path.unlink()

    def gone(*pids):
        return wait_for(lambda: not any(alive(p) for p in pids), 25, 0.2)

    # 4: the agent killed while its server hangs (stopped, deaf to SIGTERM): all of it ends within a bounded time.
    (work / "node.json").write_text(json.dumps({"ignore_term": True}))
    agent = subprocess.Popen([sys.executable, "-I", "-c", AGENT, *command], env=env, stdout=subprocess.PIPE, text=True)
    wrapper = int(agent.stdout.readline())
    node, chrome, xvfb = run_parts(fake)
    assert not browser.ProfileLock(profile).free() and not browser.ProfileLock(work / "state/slots", "0").free()
    os.kill(node, signal.SIGSTOP)
    began = time.monotonic()
    os.kill(agent.pid, signal.SIGKILL)
    agent.wait()
    assert gone(wrapper, node, chrome, xvfb), [p for p in (wrapper, node, chrome, xvfb) if alive(p)]
    took = time.monotonic() - began
    assert took < 20, took
    assert browser.ProfileLock(profile).free() and browser.ProfileLock(work / "state/slots", "0").free(), "lock and slot free"
    assert not list((work / "sockets").iterdir()) and not list((work / "scratch").rglob("dokulab-browser-*")), "display and run gone"
    reset()
    # 7: a second SIGTERM during the clean-up: Chromium still closes in its own time (2 s here), then all ends.
    (work / "chrome.json").write_text(json.dumps({"flush_seconds": 2, "lower": True}))
    run = subprocess.Popen(command, env=env, stdin=subprocess.PIPE)
    node, chrome, xvfb = run_parts(fake)
    # The stand-in lowered its own score, as Chromium does: the run raises it again within its two-second watch.
    assert wait_for(lambda: Path(f"/proc/{chrome}/oom_score_adj").read_text().strip() == "800", 6), "score raised again"
    run.send_signal(signal.SIGTERM)
    time.sleep(0.3)
    run.send_signal(signal.SIGTERM)
    time.sleep(0.3)
    run.send_signal(signal.SIGINT)
    assert run.wait(25) == 128 + signal.SIGTERM
    assert (work / "flushed-0").exists(), "Chromium's close not cut short by the second signal"
    assert (work / "flushed-0").read_text() == "display-up", "Xvfb stopped only after Chromium had closed (round 2, point 4)"
    assert not any(alive(p) for p in (node, chrome, xvfb)) and browser.ProfileLock(profile).free()
    reset()
    # Review round 2, point 3: a SingletonLock left by a dead browser (its pid perhaps another process's now) is gone
    # before the server looks at the profile, as Playwright's does before it launches.
    (profile / "chromium" / "SingletonLock").symlink_to(f"{socket.gethostname()}-{os.getpid()}")
    # Round 3, point 1: and nothing else. A process naming the profile (another session's launcher before it has taken
    # the lock) is not the starting server's to end; only the launcher, holding the lock, ends what is left.
    (work / "node.json").write_text(json.dumps({"launches": 0}))
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", f"--user-data-dir={profile / 'chromium'}"])
    run = subprocess.Popen(command, env=env, stdin=subprocess.PIPE)
    try:
        assert wait_for(lambda: (work / "node.log").exists() and "singleton-lock" in (work / "node.log").read_text(), 20)
        assert "singleton-lock False" in (work / "node.log").read_text(), (work / "node.log").read_text()
        assert alive(bystander.pid), "a starting server ends no process naming the profile"
    finally:
        run.send_signal(signal.SIGTERM)
        run.wait(30)
        bystander.kill()
        bystander.wait()
    reset()
    # The memory watch: past watch_mib the browser is ended, the next start is told why, the one after runs.
    fake.write(watch_mib=48)
    (work / "chrome.json").write_text(json.dumps({"first_mib": 96}))
    (work / "node.json").write_text(json.dumps({"launches": 3}))
    run = subprocess.Popen([*command[:-1]], env=env, stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert wait_for(lambda: len(fake.chromes()) == 2, 30), (work / "node.log").read_text() if (work / "node.log").exists() else "no log"
        launches = [line for line in (work / "node.log").read_text().splitlines() if line.startswith("launch ")]
        assert launches[0].startswith("launch 0 rc=0"), launches
        assert launches[1].startswith(f"launch 1 rc={browser.EX_TEMPFAIL} dokulab-browser: the browser was ended at"), launches
        assert "(the limit is 48 MiB): open fewer or lighter pages" in launches[1], launches
        assert alive(fake.chromes()[1]["pid"]), "the third start runs"
    finally:
        run.send_signal(signal.SIGTERM)
        _, err = run.communicate(timeout=30)
    assert "the browser was ended at" in err, err
    # Review round 2, point 2: the wrapper killed (SIGKILL) while its Chromium ignores SIGTERM: Chromium outlives its
    # run with the lock and the slot. `status` names it, the next start, `clean` and `profile remove` end it; a live
    # run's browser and a record that does not match the holder (a reused pid) are left alone.
    plain = [sys.executable, "-I", "-B", str(FILES / "dokulab-browser.py")]
    fake.write(per_account=1)
    for how in ("next start", "next browser of a running server", "clean", "profile remove"):
        reset()
        (work / "chrome.json").write_text(json.dumps({"deaf_once": True} if how == "clean" else {"ignore_term": True}))
        run = subprocess.Popen(command[:-1], env=env, stdin=subprocess.PIPE)
        assert wait_for(lambda: fake.chromes(), 20)
        chrome = fake.chromes()[0]["pid"]
        os.kill(run.pid, signal.SIGKILL)
        run.wait()
        time.sleep(3)
        lock, slot = profile / "lock", work / "state/slots/0"
        assert alive(chrome) and browser.flock_holder(lock) == chrome and browser.flock_holder(slot) == chrome, \
            "the hung browser outlived its run, holding lock and slot"
        os.environ["DOKULAB_BROWSER_STATE"] = str(work / "state")
        try:
            assert browser.orphan(lock) == chrome and browser.orphan(slot) == chrome
            words = lock.read_text().split()
            lock.write_text(f"{words[0]} {int(words[1]) + 1} {words[2]} {words[3]}\n")  # another process under that pid
            assert browser.orphan(lock) is None, "a record naming another start time is not that browser"
            lock.write_text(" ".join(words) + "\n")
        finally:
            del os.environ["DOKULAB_BROWSER_STATE"]
        shown = subprocess.run(plain + ["status"], env=env, capture_output=True, text=True, timeout=30)
        assert f"pid {chrome}, its run ended: dokulab-browser clean ends it" in shown.stdout, shown.stdout
        (work / "chrome.json").write_text("{}")
        if how == "next start":
            # The orphan's Chromium left a SingletonLock; the next server may remove it only once the orphan is gone
            # (its lock free), so it is gone when the server looks only if `mcp` ended the orphan first (round 3).
            (profile / "chromium" / "SingletonLock").symlink_to(f"{socket.gethostname()}-{chrome}")
            (work / "node.log").unlink()
            again = subprocess.Popen(command[:-1], env=env, stdin=subprocess.PIPE)
            assert wait_for(lambda: len(fake.chromes()) == 2, 20), (work / "node.log").read_text()
            assert not alive(chrome) and browser.flock_holder(lock) == fake.chromes()[1]["pid"], "the next start ended it"
            assert "singleton-lock False" in (work / "node.log").read_text().splitlines()[0], (work / "node.log").read_text()
            # A live run's browser is never taken for one left over.
            cleaned = subprocess.run(plain + ["clean"], env=env, capture_output=True, text=True, timeout=30)
            assert "browsers left by ended runs: 0" in cleaned.stdout and alive(fake.chromes()[1]["pid"]), cleaned.stdout
            again.send_signal(signal.SIGTERM)
            again.wait(30)
        elif how == "next browser of a running server":
            # The launcher alone, as Playwright starts it for a server already running (its browser closed, a new call).
            launched = subprocess.Popen([str(work / "bin" / browser.LAUNCHER), str(work / "chrome.py"),
                                         f"--user-data-dir={profile / 'chromium'}"], env=env)
            try:
                assert wait_for(lambda: len(fake.chromes()) == 2, 20), "the launcher started Chromium"
                assert not alive(chrome) and browser.flock_holder(lock) == launched.pid, "the launcher ended it first"
            finally:
                launched.kill()
                launched.wait()
        elif how == "clean":
            cleaned = subprocess.run(plain + ["clean"], env=env, capture_output=True, text=True, timeout=30)
            assert f"browser {chrome} left by an ended run, closed" in cleaned.stdout, cleaned.stdout
            assert (work / "flushed-0").exists(), "asked with SIGTERM first: it closed in its own time (round 3, point 2)"
            assert not alive(chrome) and browser.flock_holder(lock) is None and browser.flock_holder(slot) is None
        else:
            removed = subprocess.run(plain + ["profile", "remove", "grafana"], env=env, capture_output=True, text=True, timeout=30)
            assert removed.returncode == 0 and not profile.exists() and not alive(chrome), removed.stderr
            assert not (work / "flushed-0").exists(), "deaf to SIGTERM: killed after its five seconds"
            assert browser.flock_holder(slot) is None, "its slot free with it"
    print("PASS: a run with a stand-in MCP server: its agent killed while the server hangs, and wrapper, server, Chromium, "
          f"Xvfb, lock and slot gone in {took:.0f} s; a second signal does not cut Chromium's close short; a browser past "
          "the memory watch ended, the next start told why, the one after that allowed; a score Chromium lowered raised again; "
          "Xvfb stopped after Chromium; a stale SingletonLock cleared before the server looks; a browser deaf to SIGTERM "
          "that outlived its killed run named by status and ended by the next start (its SingletonLock gone before the "
          "server looks), the launcher, clean (SIGTERM first: it closed) and profile remove (SIGKILL after 5 s), never a "
          "live run's or one whose start time differs")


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
FAKE_XAUTH = """#!/usr/bin/python3
# xauth -q -f FILE source -: the commands on standard input
import os, sys
given = sys.stdin.read()
log = open(os.path.join(os.environ["HOME"], "log"), "a"); log.write("xauth " + " ".join(sys.argv[1:]) + "\\n"); log.write("xauth-stdin " + given)
open(sys.argv[sys.argv.index("-f") + 1], "a").write(given)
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
FAKE_SIGNIN_NODE = """#!/usr/bin/python3
import os, sys
log = open(os.path.join(os.environ["HOME"], "log"), "a")
log.write("node " + os.path.basename(sys.argv[1]) + " " + ",".join(sorted(k for k in os.environ if not k.startswith(("DOKULAB_", "LC_")))) + " " + os.environ.get("DISPLAY", "") + " " + os.environ.get("DOKULAB_START_URL", "") + " " + os.environ.get("DOKULAB_LAUNCHER", "") + "\\n")
log.close()
sys.stdin.read()  # until the wrapper closes its input (the sign-in browser closes then)
"""


ORPHAN_HOLDER = """
import fcntl, os, signal, sys, time
fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
start = open("/proc/self/stat").read().rsplit(")", 1)[1].split()[19]
os.write(fd, f"{os.getpid()} {start} {sys.argv[2]} {sys.argv[3]}\\n".encode())
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print("held", flush=True)
time.sleep(60)
"""


def test_signin_with_stand_ins(work: Path):
    """dokulab-browser signin, with stand-ins for Xvfb, xauth, x11vnc and node: the display and its cookie (on xauth's
    standard input only), x11vnc on loopback with a one-time password file it removes, the instructions, the end when
    the viewer leaves, nothing left; refused for an account not listed, while the profile is open, past 60 minutes."""
    fake = Standins(work)
    bin_dir = work / "bin"
    for name, text in (("Xvfb", FAKE_XVFB), ("xauth", FAKE_XAUTH), ("x11vnc", FAKE_X11VNC), ("node", FAKE_SIGNIN_NODE)):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    (work / "sockets").mkdir()
    log = work / "log"
    extra = {"xvfb": str(bin_dir / "Xvfb"), "xauth": str(bin_dir / "xauth"), "x11vnc": str(bin_dir / "x11vnc"), "node": str(bin_dir / "node"),
             "x_sockets": str(work / "sockets"), "x_locks": str(work / "sockets")}
    fake.write(**extra)
    fake.system([RUNS_AS])
    env = fake.env(FAKE_LOG=str(log), FAKE_X_SOCKETS=str(work / "sockets"))
    command = [sys.executable, "-I", "-B", str(work / "bin" / "dokulab-browser")]
    made = subprocess.run(command + ["profile", "create", "grafana", "--origin", "https://grafana.doku-lab.net"], env=env, capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    # A browser left by an ended run holds the profile's lock (deaf to SIGTERM): the sign-in ends it, then runs.
    gone_run = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    gone_start = browser.start_time(gone_run.pid)
    gone_run.kill()
    gone_run.wait()
    holder = subprocess.Popen([sys.executable, "-I", "-c", ORPHAN_HOLDER, str(work / "state/profiles/grafana/lock"), str(gone_run.pid),
                               str(gone_start)], stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline().strip() == "held"
    out = subprocess.run(command + ["signin", "grafana", "--minutes", "2"], env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, (out.stdout, out.stderr)
    assert holder.wait(10) == -signal.SIGKILL, "the sign-in ended the browser its ended run left"
    port = int(re.search(r"ssh -N -L 5901:127\.0\.0\.1:(\d+) ubuntu@agent-compute-01\n", out.stdout).group(1))
    assert 5990 <= port <= 5999
    password = re.search(r"password (\S{8}) \(once\)", out.stdout).group(1)
    assert set(password) <= set(browser.VNC_ALPHABET), password
    assert "sign-in to grafana ended: the viewer left; the profile is kept" in out.stdout, out.stdout
    lines = log.read_text().splitlines()
    xvfb = next(line for line in lines if line.startswith("xvfb "))
    display = xvfb.split()[1]
    assert xvfb == f"xvfb {display} -screen 0 1280x900x24 -nolisten tcp -auth " + xvfb.split("-auth ")[1], xvfb
    # The X cookie (review point 3): on xauth's standard input, on no command line of any process the run started.
    added = next(line for line in lines if line.startswith("xauth-stdin "))
    cookie = re.fullmatch(rf"xauth-stdin add {re.escape(display)} \. ([0-9a-f]{{32}})", added).group(1)
    assert next(line for line in lines if line.startswith("xauth ")) == "xauth -q -f " + xvfb.split("-auth ")[1] + " source -"
    assert not any(cookie in line for line in lines if not line.startswith("xauth-stdin ")), "the cookie on a command line"
    vnc = next(line for line in lines if line.startswith("x11vnc ")).split()[1:]
    assert vnc[vnc.index("-display") + 1] == display and "-localhost" in vnc and "-noipv6" in vnc and "-once" in vnc
    assert vnc[vnc.index("-rfbport") + 1] == str(port) and vnc[vnc.index("-timeout") + 1] == "120"
    for flag in ("-noremote", "-nocmds", "-norc"):
        assert flag in vnc, flag
    assert not any(word in vnc for word in ("-nopw", "-forever", "-shared", "-viewonly")), vnc
    assert "password-length 8" in lines
    # The sign-in browser gets the display, its cookie's file and the launcher, nothing else of the caller's
    # environment (FAKE_LOG, here).
    assert (f"node signin.js DISPLAY,HOME,PATH,PLAYWRIGHT_BROWSERS_PATH,XAUTHORITY {display} https://grafana.doku-lab.net/ "
            f"{work / 'bin' / browser.LAUNCHER}") in lines, lines
    assert not list((work / "sockets").iterdir()), "Xvfb ended (its socket removed)"
    left = [p for p in (work / "scratch").rglob("dokulab-browser-*")]
    assert not left and list((work / "scratch").rglob("playwright-mcp")), f"the run's folder (cookie, password file) removed: {left}"
    os.environ["DOKULAB_BROWSER_STATE"] = str(work / "state")
    try:
        with browser.ProfileLock(browser.read_profile("grafana")["path"]):
            busy = subprocess.run(command + ["signin", "grafana"], env=env, capture_output=True, text=True, timeout=30)
        assert busy.returncode == browser.EX_TEMPFAIL and "open in another browser" in busy.stderr, busy.stderr
        refused = subprocess.run(command + ["signin", "grafana", "--minutes", "61"], env=env, capture_output=True, text=True, timeout=30)
        assert refused.returncode == browser.EX_USAGE and "--minutes is 1 to 60" in refused.stderr, refused.stderr
        (work / "oom-policy").write_text("stop\n")
        stopped = subprocess.run(command + ["signin", "grafana"], env=env, capture_output=True, text=True, timeout=30)
        assert stopped.returncode == browser.EX_TEMPFAIL and "OOMPolicy=stop" in stopped.stderr, stopped.stderr
        (work / "oom-policy").write_text("continue\n")
        # Review point 2: a person's sign-in only in a listed account (the lead's); the worker's is refused. Round 2,
        # point 8: the list is the system's; a configuration of the caller's own that lists the caller widens nothing.
        fake.system([LEAD])
        fake.write(**{**extra, "signin_accounts": [RUNS_AS]})
        if RUNS_AS != LEAD:
            worker = subprocess.run(command + ["signin", "grafana"], env=env, capture_output=True, text=True, timeout=30)
            assert worker.returncode == browser.EX_NOPERM and f"no sign-in for {RUNS_AS}" in worker.stderr, worker.stderr
            assert "not isolated from each other" in worker.stderr and str(work / "system.json") in worker.stderr
        fake.system([])
        none = subprocess.run(command + ["signin", "grafana"], env=env, capture_output=True, text=True, timeout=30)
        assert none.returncode == browser.EX_NOPERM and "accounts (none)" in none.stderr, none.stderr
        (work / "system.json").unlink()
        missing = subprocess.run(command + ["signin", "grafana"], env=env, capture_output=True, text=True, timeout=30)
        assert missing.returncode == browser.EX_NOPERM, "no system file: no sign-in anywhere"
    finally:
        del os.environ["DOKULAB_BROWSER_STATE"]
    print("PASS: a sign-in (stand-ins for Xvfb, xauth, x11vnc and node): its own display, the X cookie on xauth's standard "
          "input and on no command line, x11vnc on loopback for one viewer with a one-time password it removes, the "
          "instructions, the end when the viewer leaves, nothing left; a browser left by an ended run on the profile "
          "ended first; refused for an account not listed in the system's "
          "configuration (a caller's own configuration widens nothing), while the "
          "profile is open, while the scope says stop, and past 60 minutes")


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
    """The command's run of the MCP server, as `dokulab-browser mcp [--profile]` runs it where no user manager answers
    (the worker's case)."""

    def __init__(self, work: Path, profile: str, config: str = "browser.json"):
        self.proc = subprocess.Popen([sys.executable, "-I", "-B", "-c", RUNNER, str(FILES / "dokulab-browser.py"), str(work / config), profile],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     env={**os.environ, "DOKULAB_BROWSER_STATE": str(work / "live-state"),
                                          "DOKULAB_BROWSER_CONFIG": str(work / config)})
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
        print("SKIPPED the real browser through the command: Playwright or its Chromium is not installed here")
        return
    if os.environ.get("MERGE_GATE_NO_LOOPBACK") == "1":  # the merge gate's steps unit denies localhost (TASK-064)
        print("SKIPPED the real browser through the command against local pages: no loopback in the merge gate's steps unit")
        return
    fake = Standins(work / "standins")
    servers = [http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page) for _ in range(2)]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    allowed, other = (f"http://127.0.0.1:{s.server_address[1]}" for s in servers)
    base = {**config, "scratch": str(work / "live-scratch"), "launcher": str(fake.work / "bin" / browser.LAUNCHER)}
    (work / "live-scratch").mkdir()
    os.environ["DOKULAB_BROWSER_STATE"] = str(work / "live-state")
    chromium = browser.create_profile("live", [allowed]) / "chromium"
    del os.environ["DOKULAB_BROWSER_STATE"]
    started = []
    try:
        # This session's own scope, as systemctl reports it: with stop, the browser call is refused with that reason.
        unit = browser.own_unit()
        policy = browser.oom_policy(config, unit) if unit else ""
        if policy == "stop" and not unit[0].startswith("dokulab-browser-"):
            (work / "browser.json").write_text(json.dumps(base))
            refused = Server(work, "live").start()
            started.append(refused)
            failed, text = refused.tool("browser_navigate", {"url": allowed + "/"})
            assert failed and f"{unit[0]} has OOMPolicy=stop" in text, text[:400]
            assert refused.close() == 0
            scope_note = f"refused in {unit[0]} (OOMPolicy=stop) as it must, the rest with a stand-in systemctl saying continue"
        else:
            scope_note = f"this session's scope says {policy or 'nothing'}"
        # A stand-in that says continue whatever HOME is (the real server runs with the account's own).
        (fake.work / "systemctl-continue").write_text("#!/bin/sh\necho continue\n")
        (fake.work / "systemctl-continue").chmod(0o755)
        base["systemctl"] = str(fake.work / "systemctl-continue")
        (work / "browser.json").write_text(json.dumps(base))
        first = Server(work, "live").start()
        started.append(first)
        first.tool("browser_navigate", {"url": allowed + "/set"})
        assert "cookie=sid=abc" in first.page_text(allowed + "/"), "the page's session cookie, within the run"
        # Every process of the browser at 800 or more once the run's watch has passed (Chromium lowers its own).
        time.sleep(3)
        scores = {pid: int(Path(f"/proc/{pid}/oom_score_adj").read_text()) for pid in browser.descendants(first.proc.pid)
                  if Path(f"/proc/{pid}").exists()}
        assert len(scores) >= 5 and min(scores.values()) >= browser.OOM_SCORE_ADJ, scores
        # A second server on the same profile starts; its browser call is the one refused, in words.
        second = Server(work, "live").start()
        started.append(second)
        failed, text = second.tool("browser_navigate", {"url": allowed + "/"})
        # Playwright's MCP server sees the profile in use itself ("Browser is already in use for <dir>") before it starts
        # the launcher, whose refusal (the lock) stays the one that holds when Chromium is started some other way.
        assert failed and ("Browser is already in use for " + str(chromium) in text
                           or "profile live is open in another browser" in text), text[:400]
        assert second.close() == 0 and first.close() == 0
        # The slots follow the browsers, not the servers (review point 1): with one slot, a server without a browser
        # holds nothing; a second browser is refused while one runs.
        (work / "one-slot.json").write_text(json.dumps({**base, "per_account": 1}))
        idle = Server(work, "-", "one-slot.json").start()
        started.append(idle)
        holder = Server(work, "live", "one-slot.json").start()
        started.append(holder)
        assert "cookie=sid=abc" in holder.page_text(allowed + "/"), "a browser although another server runs: the slot is free"
        failed, text = idle.tool("browser_navigate", {"url": "about:blank"})
        assert failed and f"{RUNS_AS} has 1 browsers running already" in text, text[:400]
        holder.tool("browser_close", {})
        failed, text = idle.tool("browser_navigate", {"url": "about:blank"})
        assert not failed, "free again once the browser is closed, with its server still running: " + text[:300]
        assert idle.close() == 0 and holder.close() == 0
        again = Server(work, "live").start()
        started.append(again)
        assert "cookie=sid=abc" in again.page_text(allowed + "/"), "the session cookie kept across a restart"
        blocked, text = again.tool("browser_navigate", {"url": other + "/"})
        assert blocked and "ERR_BLOCKED_BY_CLIENT" in text, text[:300]
        again.proc.kill()
        again.proc.wait()
        assert wait_for(lambda: not browser.processes_of(os.getuid(), f"--user-data-dir={chromium}"), 15), "the browser ends with a killed run"
        last = Server(work, "live").start()
        started.append(last)
        assert "cookie=sid=abc" in last.page_text(allowed + "/"), "the lock free and the sign-in kept after a kill -9"
        assert last.close() == 0
        assert wait_for(lambda: not browser.processes_of(os.getuid(), f"--user-data-dir={chromium}"), 15)
        run_base = browser.scratch_base({"scratch": str(work / "live-scratch")})
        assert sorted(p.name for p in run_base.iterdir()) == ["playwright-mcp"], "the killed run's directory removed by the next"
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
    print(f"PASS: the real browser through the command (Playwright installed here; {scope_note}): every browser process at "
          "score 800 or more, a server without a browser holding no slot, a session cookie kept across a restart, another "
          "origin blocked, a second browser on the profile and one past the slots refused as errors of that call, the "
          "lock free after a kill -9, nothing left behind")


def end_leftovers(work: Path) -> None:
    """Whatever a failed test left running under its folder (a stand-in Chromium deaf to SIGTERM, say) is killed, so a
    failure ends the test instead of holding its output open."""
    needle = str(work).encode()
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit() and int(entry.name) != os.getpid():
            try:
                if needle in (entry / "cmdline").read_bytes():
                    os.kill(int(entry.name), signal.SIGKILL)
            except (OSError, ProcessLookupError):
                continue


def main():
    with tempfile.TemporaryDirectory(prefix="agent-browser-test-") as work:
        work = Path(work)
        for sub in ("profiles", "runs", "launcher", "ends", "signin", "live"):
            (work / sub).mkdir()
        try:
            test_role()
            test_user_scope()
            test_profiles(work / "profiles")
            test_runs(work / "runs")
            test_launcher(work / "launcher")
            test_run_ends(work / "ends")
            test_signin_with_stand_ins(work / "signin")
            test_live_profile(work / "live")
        finally:
            end_leftovers(work)
    print("agent-browser: all tests passed")


if __name__ == "__main__":
    sys.exit(main())
