#!/usr/bin/env python3
"""Penpot design sessions on agent-compute-01 (#696, docs/guides/penpot-agent-sessions.md), offline: no host, no
browser, no Penpot, no credential. `make penpot-sessions-check` runs it after the playbook's syntax check.

- the registry: the registered projects (infra-validation, trame), keys and names that fit Linux's 32 characters, consumers that are
  never the worker, the gate or root, variable names only, a memory budget that holds the measured browser and tabs
  and that the slice holds;
- the role uses agent_compute's browser by path (the same node, Playwright and Chromium), installs nothing, and is the
  only place credentials pass (an encrypted file per credential, from the environment, never logged);
- the rendered units: the session's own account and slice, its limits, the credentials loaded by systemd, Chromium's
  sandbox left working, restart on a crash but not on a configuration error, a Unix control socket open to the
  consumers' group only and no network listener;
- the supervisor: sandbox on, Playwright's pipe (no debugging port), the socket from systemd only, credentials never
  in a log line; its state machine (tests/fixtures/penpot-session/core-check.mjs, with a fake browser and clock) under
  node when available;
- the prototype viewer (#762): its commands in the state machine (core-check.mjs), and its Playwright side
  (tests/fixtures/penpot-session/viewer-check.mjs) against a stand-in page served by Playwright's routing, no listener,
  when Playwright and its Chromium are installed (agent-compute-01);
- the CLI against a fake session socket: requests, answers, exit statuses, refusals before anything is sent;
- the monitoring (#762): penpot-session-metrics against a fake systemctl, state and cgroup tree (an idle session, a
  running one, a failed one, missing credentials, a snapshot that is not what it should be), its units, the textfile
  directory Alloy reads; the alerts themselves in tests/observability.py;
- the playbook, the Make targets' guards and the validation step in CI.
"""
import contextlib
import importlib.util
import json
import os
import re
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import jinja2
import yaml

sys.path.append(str(Path(__file__).resolve().parent / "fixtures"))  # last: nothing there shadows another module
import reaper  # noqa: E402 - make and what its recipe started end with the run, a timeout included

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ansible/roles/penpot_session"
REGISTRY = ROOT / "ansible/vars/penpot-sessions.yml"
CLI = ROOT / "scripts/penpot-session"
FORBIDDEN = {"root", "claude-worker", "claude-gate"}


def load(path):
    return yaml.safe_load(Path(path).read_text())


def mib(value):
    number, unit = re.fullmatch(r"(\d+)([MG])", value).groups()
    return int(number) * (1024 if unit == "G" else 1)


def effective():
    registry = load(REGISTRY)
    return registry, {key: {**registry["penpot_sessions_defaults"], **entry} for key, entry in registry["penpot_sessions"].items()}


def test_registry():
    registry, sessions = effective()
    assert set(sessions) == {"infra-validation", "trame"}, \
        "the test identity, and the operator's own project on their explicit authorization of 2026-12-22; any other entry is a decision"
    stores = [tuple(s["credentials"][k] for k in ("email_var", "password_var", "mcp_key_var")) for s in sessions.values()]
    assert len({name for names in stores for name in names}) == 3 * len(stores), "no session shares a credential variable with another"
    host = registry["penpot_sessions_host"]
    for key, s in sessions.items():
        assert re.fullmatch(r"[a-z][a-z0-9-]{1,16}", key), key
        assert len(f"penpot-session-{key}") <= 32 and len(f"penpot-use-{key}") <= 32
        assert s["consumers"] and not set(s["consumers"]) & FORBIDDEN, "never the worker, the gate or root"
        creds = s["credentials"]
        assert set(creds) == {"store_path", "email_var", "password_var", "mcp_key_var"}
        assert all(re.fullmatch(r"[A-Z][A-Z0-9_]+", creds[k]) for k in ("email_var", "password_var", "mcp_key_var")), "names, not values"
        # The proof of concept's measurements: about 0.8 GiB for the browser, about 0.67 GiB per open file. The
        # prototype viewer's tab (#762) is one of max_tabs (core.mjs refuses a viewer beyond them, and a file's tab
        # beside a viewer that would exceed them): the budget holds the browser and max_tabs tabs of any kind.
        assert mib(s["memory_high"]) >= 800 + 670 * s["max_tabs"], key
        assert mib(s["memory_high"]) < mib(s["memory_max"])
        assert 1 <= s["max_tabs"] <= 4 and s["idle_minutes"] >= 5 and s["lease_minutes"] >= s["idle_minutes"]
        assert s["tasks_max"] >= 256 and s["cpu_quota"] <= host["slice_cpu_quota"]
        assert host["max_concurrent_sessions"] * mib(s["memory_max"]) <= mib(host["slice_memory_max"]), \
            "every session the cap admits fits the slice"
    assert mib(host["slice_memory_high"]) < mib(host["slice_memory_max"])
    # 8 GiB VM: the workers' 4 GiB, the lead, and one session (raised with the VM's memory).
    assert host["max_concurrent_sessions"] == 1 and mib(host["slice_memory_max"]) <= 3072
    assert host["slice_cpu_weight"] < 100 and host["slice_io_weight"] < 100, "the lead and the workers win when contended"
    text = REGISTRY.read_text()
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text), "no address in the registry"


def test_role_reuses_the_browser():
    mine = load(ROLE / "defaults/main.yml")
    theirs = load(ROOT / "ansible/roles/agent_compute/defaults/main.yml")
    node = f"{theirs['agent_compute_system_mise_dir']}/installs/node/{theirs['agent_compute_system_tools']['node']}/bin/node"
    assert mine["penpot_session_node"] == node
    assert mine["penpot_session_playwright_root"] == theirs["agent_compute_browser_root"]
    assert mine["penpot_session_browsers"] == theirs["agent_compute_browser_cache"]
    assert set(mine["penpot_session_forbidden_consumers"]) == FORBIDDEN
    tasks = "\n".join(p.read_text() for p in sorted((ROLE / "tasks").glob("*.yml")))
    for word in ("ansible.builtin.apt", "npm ", "ansible.builtin.pip", "get_url", "unarchive", "install chromium"):
        assert word not in tasks, f"the role installs nothing ({word})"
    main = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    assert not any("lookup('ansible.builtin.env'" in json.dumps(t) for t in main), "credentials only in credentials.yml"
    creds = yaml.safe_load((ROLE / "tasks/credentials.yml").read_text())
    encrypt = next(t for t in creds if "ansible.builtin.command" in t)
    assert encrypt["no_log"] is True and encrypt["ansible.builtin.command"]["stdin_add_newline"] is False
    argv = encrypt["ansible.builtin.command"]["argv"]
    assert argv[:3] == ["systemd-creds", "encrypt", "--with-key=host"] and argv[4] == "-", "the value on standard input only"
    for task in creds:
        if "ansible.builtin.debug" in task:
            assert "lookup" not in task["ansible.builtin.debug"]["msg"], "a missing credential is named, never shown"
    user = next(t for t in main if "ansible.builtin.user" in t)["ansible.builtin.user"]
    assert user["shell"] == "/usr/sbin/nologin" and user["system"] is True and user["groups"] == [] and user["password"] == "!"
    dirs = next(t for t in main if t["name"] == "Create the sessions' directories")["loop"]
    assert {"path": "{{ penpot_session_credstore }}", "mode": "0700"} in dirs
    # A socket only for a session whose three credential files exist (review S4).
    names = [t["name"] for t in main]
    assert names.index("Store the identities' credentials") < names.index("Look for each session's credential files") \
        < names.index("Listen on each complete session's control socket (no browser runs until a consumer's first command)")
    listen_socket = next(t for t in main if t["name"].startswith("Listen on each complete session's control socket"))
    assert listen_socket["loop"] == "{{ penpot_session_complete }}"
    closed = next(t for t in main if t["name"] == "Keep the socket of a session without all its credentials closed")
    assert closed["ansible.builtin.systemd_service"]["state"] == "stopped" and closed["ansible.builtin.systemd_service"]["enabled"] is False
    # The units allow the stub resolver only: the role refuses a host whose resolv.conf names another nameserver.
    assert names.index("Read the host's resolver configuration") < names.index("Require systemd-resolved's stub as the only nameserver") \
        < names.index("Create each session's own group and its consumers' group")
    resolv = next(t for t in main if t["name"] == "Require systemd-resolved's stub as the only nameserver")["ansible.builtin.assert"]["that"][0]
    assert "== [penpot_session_stub_resolver]" in resolv and load(ROLE / "defaults/main.yml")["penpot_session_stub_resolver"] == "127.0.0.53"
    listen = next(t for t in main if t["name"] == "Prove that no session listens on a network port")
    assert "uid:" in listen["ansible.builtin.assert"]["that"][0]
    assert next(t for t in main if t["name"] == "Read the listening sockets")["ansible.builtin.command"]["argv"] == \
        ["ss", "-H", "-t", "-u", "-l", "-n", "-e"]
    # agent_compute stays free of secrets: nothing of this role moved there.
    assert "penpot" not in "\n".join(p.read_text() for p in sorted((ROOT / "ansible/roles/agent_compute").rglob("*")) if p.is_file())


def render(name, **extra):
    registry, sessions = effective()
    defaults = load(ROLE / "defaults/main.yml")
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True, trim_blocks=True)
    env.filters["to_nice_json"] = lambda v: json.dumps(v, indent=4, sort_keys=True)
    values = {**defaults, **registry, **extra}
    return env.from_string((ROLE / "templates" / name).read_text()).render(**values)


def directives(text):
    found = {}
    for line in text.splitlines():
        if line and not line.startswith(("#", "[")) and "=" in line:
            key, value = line.split("=", 1)
            found.setdefault(key, []).append(value)
    return found


def test_units():
    registry, sessions = effective()
    service = directives(render("penpot-session@.service.j2"))
    assert service["User"] == ["penpot-session-%i"] and service["Group"] == ["penpot-session-%i"]
    # A top-level slice (review S2): a dash is a level, and a slice alone below an implicit parent competes with
    # nothing; at the top it competes with user.slice (the lead), dokulab.slice (the workers) and system.slice.
    assert service["Slice"] == ["penpotsessions.slice"]
    name = service["Slice"][0].removesuffix(".slice")
    assert "-" not in name, "the effective hierarchy: one level, beside the lead's and the workers' top-level slices"
    workers = load(ROOT / "ansible/roles/agent_worker/defaults/main.yml")["agent_worker_slice"]
    assert workers.split("-")[0] + ".slice" != service["Slice"][0] and workers.count("-") >= 1, \
        "the workers' slice sits below its own top-level parent, a sibling of this one"
    # Egress (review S3, round 2): Penpot's front door and systemd-resolved's stub only; not the rest of loopback, where
    # the lead or the workers may serve something, nor the resolvers (the stub asks them from its own process).
    assert service["IPAddressDeny"] == ["any"]
    allowed = service["IPAddressAllow"][0].split()
    front = next(d["answer"] for d in load(ROOT / "ansible/vars/dns.yml")["adguard_rewrites"] if d["domain"] == "penpot.doku-lab.net")
    assert allowed == ["127.0.0.53", front], (allowed, front)
    assert not {"localhost", "127.0.0.1", "127.0.0.0/8", "::1", "any"} & set(allowed)
    # How the run ended, for the next start's restore plan (review N2): systemd's own result, into the state directory.
    assert service["ExecStopPost"] == ["""/bin/sh -c 'printf "%%s\\n" "$$SERVICE_RESULT" > "$$STATE_DIRECTORY/last-result"'"""], service["ExecStopPost"]
    assert service["ExecStart"] == ["/usr/local/share/mise/installs/node/26.15.0/bin/node /usr/local/lib/penpot-session/supervisor.mjs /etc/penpot-session/%i.json"]
    assert sorted(v.split(":")[0] for v in service["LoadCredentialEncrypted"]) == ["email", "mcp-key", "password"]
    assert all(v.split(":", 1)[1].startswith("/etc/credstore.encrypted/penpot-session-%i.") for v in service["LoadCredentialEncrypted"])
    # 78: the supervisor's configuration or credential error; 243: systemd could not load a credential (review S4).
    assert service["Restart"] == ["on-failure"] and service["RestartPreventExitStatus"] == ["78 243"]
    # 0711 and the consumers' group as a supplementary group: the viewer's screenshots in views/ (0750, that group, each file given it)
    # reach the consumers, nothing else of the state directory does (UMask=0077), and the directory cannot be listed.
    assert service["OOMPolicy"] == ["stop"] and service["StateDirectoryMode"] == ["0711"] and service["UMask"] == ["0077"]
    assert service["SupplementaryGroups"] == ["penpot-use-%i"], "the consumers' group only"
    assert service["Requires"] == ["penpot-session@%i.socket"]
    for key in ("NoNewPrivileges", "ProtectHome", "PrivateTmp", "PrivateDevices", "ProtectKernelTunables", "RestrictSUIDSGID"):
        assert service[key] == ["yes"], key
    assert service["ProtectSystem"] == ["strict"] and service["CapabilityBoundingSet"] == [""]
    for key in ("RestrictNamespaces", "MemoryDenyWriteExecute", "SystemCallFilter", "PrivateNetwork"):
        assert key not in service, f"{key} would break Chromium's sandbox or JIT, or the session's reach to Penpot"
    assert "Environment" in service and "PLAYWRIGHT_BROWSERS_PATH=/opt/playwright-browsers" in service["Environment"]
    socket_unit = directives(render("penpot-session@.socket.j2"))
    assert socket_unit["ListenStream"] == ["/run/penpot-session/%i.sock"], "a Unix socket, never a port"
    assert socket_unit["SocketUser"] == ["penpot-session-%i"] and socket_unit["SocketGroup"] == ["penpot-use-%i"]
    assert socket_unit["SocketMode"] == ["0660"] and socket_unit["Accept"] == ["no"]
    assert not any(k.startswith(("ListenDatagram", "ListenSequential", "BindToDevice")) for k in socket_unit)
    host = registry["penpot_sessions_host"]
    slice_unit = directives(render("penpotsessions.slice.j2"))
    assert slice_unit == {"Description": ["Penpot design sessions (headless browsers, #696)"],
                          "CPUQuota": [f"{host['slice_cpu_quota']}%"], "CPUWeight": [str(host["slice_cpu_weight"])],
                          "IOWeight": [str(host["slice_io_weight"])], "MemoryHigh": [host["slice_memory_high"]],
                          "MemoryMax": [host["slice_memory_max"]]}
    for key, s in sessions.items():
        limits = directives(render("limits.conf.j2", item={"key": key, "value": s}))
        assert limits == {"MemoryHigh": [s["memory_high"]], "MemoryMax": [s["memory_max"]], "MemorySwapMax": ["1G"],
                          "CPUQuota": [f"{s['cpu_quota']}%"], "TasksMax": [str(s["tasks_max"])]}
        config = json.loads(render("session.json.j2", item={"key": key, "value": s}))
        assert config == {"key": key, "base_url": "https://penpot.doku-lab.net", "playwright_root": "/opt/playwright-mcp",
                          "max_tabs": s["max_tabs"], "idle_minutes": s["idle_minutes"], "lease_minutes": s["lease_minutes"],
                          "max_concurrent_sessions": host["max_concurrent_sessions"]}, "no secret in the configuration"


def test_viewer_text():
    """The viewer's Playwright side (#762): its own tab, viewer routes only, no text read, nothing listening."""
    viewer = (ROLE / "files/viewer.mjs").read_text()
    supervisor = (ROLE / "files/supervisor.mjs").read_text()
    core = (ROLE / "files/core.mjs").read_text()
    for word in ("remote-debugging", "cdpPort", "connectOverCDP", "listen(", "createServer", "launch(", "newContext(",
                 "textContent", "innerText", "innerHTML", "outerHTML", ".characters", "exposeBinding", "addInitScript",
                 "new Error("):
        assert word not in viewer, f"the viewer opens no port, no context of its own, reads no text, adds no binding ({word})"
    assert viewer.count("this.context.newPage()") == 1, "one tab, in the session's context"
    route = viewer.split('await page.route("**/*"', 1)[1].split("\n    });", 1)[0]
    assert "request.isNavigationRequest() && request.frame() === page.mainFrame() && !isViewerUrl(request.url(), this.base)" in route
    assert 'route.abort("aborted")' in route and "route.fallback()" in route
    assert 'page.on("popup", (popup) =>' in viewer and "popup.close()" in viewer
    assert "!isViewerUrl(frame.url(), this.base)" in viewer and 'this.gone(handle, "the application left the viewer")' in viewer
    assert viewer.count("if (!isViewerUrl(url, this.base)) throw new Reason(") == 2, "open and navigate check the address first"
    # No setgid bit anywhere (the unit's RestrictSUIDSGID=yes would refuse it): the directory 0750, each file given the
    # consumers' group and 0640 through the descriptor this call created.
    assert "chmodSync(this.views, 0o750)" in viewer and "0o2750" not in viewer and "0o2" not in viewer.replace("0o200", "")
    assert 'openSync(path, "wx", 0o600)' in viewer and "fchownSync(fd, process.getuid(), this.gid)" in viewer and "fchmodSync(fd, 0o640)" in viewer
    unit = (ROLE / "templates/penpot-session@.service.j2").read_text()
    assert "RestrictSUIDSGID=yes" in unit, "kept: the viewer needs no setgid bit"
    # The guard over the whole context, and the point check before any click or hover.
    # Installed by the first view open, not with the browser (#791): a route turns the context's HTTP cache off.
    assert "this.viewer.guard()" not in supervisor and "isPluginPage: (page) => this.pages.has(page)" in supervisor
    opening = viewer.split("  async open(url, viewport) {", 1)[1].split("\n  }\n", 1)[0]
    assert opening.index("await this.guard();") < opening.index("this.context.newPage()"), "the guard before the viewer's page"
    guard = viewer.split("async install() {", 1)[1].split("\n  }\n", 1)[0]
    assert "this.viewerPages.has(page) || this.isPluginPage(page)" in guard and 'route.abort("aborted")' in guard
    pointer = viewer.split("async pointer(handle, kind, target) {", 1)[1].split("\n  }\n", 1)[0]
    assert pointer.index("insideViewer") < pointer.index("page.mouse.click"), "the point checked before the click"
    assert "page.evaluate(" not in viewer.replace("Promise.race([page.evaluate(fn, arg), late])", ""), "every evaluation bounded"
    # Penpot 2.20.0's viewer route, cited where it is built.
    assert 'routes.cljs: ["/view" :viewer]' in core and 'screen: "viewer"' in core
    # The supervisor gives the viewer the same context and only viewer handles reach it.
    assert "new ViewerDriver({" in supervisor and "context: this.context" in supervisor
    assert re.search(r"viewer\w*\(handle", supervisor) and "closeTab(handle) {\n    await handle.page.close();" in supervisor
    session = core.split("async viewCommand(args) {", 1)[1].split("\n  async verify(", 1)[0]
    for call in re.findall(r"this\.driver\.(\w+)\(([^,)]*)", session):
        assert call[0] in {"viewerTarget", "openViewer", "viewerAlive", "viewerNavigate", "viewerUrl", "viewerPointer", "viewerScroll",
                           "viewerLayout", "viewerErrors", "viewerScreenshot", "listScreenshots", "saveScreenshot",
                           "closeViewer", "launch", "signIn"}, f"a viewer action reaches the driver's {call[0]}"
        assert "tab" not in call[1], call


def test_supervisor_text():
    text = (ROLE / "files/supervisor.mjs").read_text()
    core = (ROLE / "files/core.mjs").read_text()
    assert "chromiumSandbox: true" in text and "launchPersistentContext" in text and "headless: true" in text
    assert "server.listen({ fd: 3 })" in text and 'process.env.LISTEN_FDS !== "1"' in text, "the socket from systemd only"
    for word in ("remote-debugging", "cdpPort", "connectOverCDP", "--no-sandbox", "ignoreHTTPSErrors", "listen(0",
                 "--disable-setuid-sandbox", "--no-zygote", "ignoreDefaultArgs", "--single-process", "--disable-seccomp"):
        assert word not in text, f"no debugging port, no sandbox bypass, no listener of its own ({word})"
    # Chromium's arguments: Playwright's own only; an argument added here needs an entry in this allow-list (review M3).
    allowed_args = set()
    for found in re.findall(r"\bargs\s*:\s*\[([^\]]*)\]", text):
        assert set(re.findall(r'"([^"]+)"', found)) <= allowed_args, found
    assert not re.search(r"\bargs\s*:", text), "no Chromium argument at all today"
    # Errors (review B1): only a Reason written here is ever thrown; the socket's handling is core's lineHandler.
    assert "new Error(" not in text and "throw new Reason(" in text
    assert "createServer(lineHandler(session" in text and 'socket.on("data"' not in text
    assert re.search(r'process\.on\(event, \(error\) => \{\n\s+log\(`penpot-session: unexpected error \(\$\{reason\("internal", error\)\}\)', text), \
        "an error escaping a command is logged by its kind, never by its text"
    assert "${error.message}" not in text.replace("fatal(`cannot read", "")
    assert "persist([])" not in text.split("async function leave", 1)[1].split("\n}\n", 1)[0], "a SIGTERM keeps the tabs (M1)"
    assert "server.close();" in text.split("async function leave", 1)[1].split("\n}\n", 1)[0], "the listener closes first (S1)"
    assert not re.search(r"\bport\s*:", text), "no port option anywhere"
    assert text.count(".listen(") == 1
    assert "process.env.CREDENTIALS_DIRECTORY" in text and "readFileSync(join(credentials, name)" in text
    for line in text.splitlines():
        if re.search(r"\blog\(|console\.", line):
            assert "secret" not in line and "password" not in line.lower().replace("password (", ""), line
    assert "createRequire(join(config.playwright_root" in text, "Playwright by its installed path"
    assert 'page.on("load"' in text and 'page.on("framenavigated"' not in text, "the application's own address changes are no reload"
    assert 'data-testid="mcp-btn"' in text and '"penpot-mcp-extension:hello"' in text and '"penpot-mcp:session"' in text
    # The supervisor's own MCP call is the read-only identity check, nothing else.
    assert text.count('name: "execute_code"') == 1 and "arguments: { code: IDENTITY_CODE, sessionId }" in text
    assert re.search(r"IDENTITY_CODE =\s+'return JSON\.stringify\(\{penpotSessionCheck", core)
    for word in ("create", "remove(", "appendChild", "fills"):
        assert word not in core.split("IDENTITY_CODE =", 1)[1].split(";\n", 1)[0], f"the check changes nothing ({word})"
    assert "exitCode = 1" in core and "browserLost" in text, "a lost browser restarts the session through systemd"
    # The plugin's report filtered where the page hands it over (N3); a restart restores by core's plan (N2).
    binding = text.split('exposeBinding("__penpotSessionReport"', 1)[1].split("});", 1)[0]
    assert "pluginReport(rawStatus, rawSessionId)" in binding and "handle.reported = { status, sessionId }" in binding
    assert "restorePlan(saved.files, lastResult(), saved.failures)" in text and 'join(state, "last-result")' in text
    assert "session.restore(plan.files)" in text and "session.restore(files)" not in text


def header_point():
    """HEADER_POINT of scripts/penpot-session-validate.py: a point of the phone viewport (core.mjs VIEWPORTS)."""
    script = (ROOT / "scripts/penpot-session-validate.py").read_text()
    x, y = map(int, re.search(r"^HEADER_POINT = \((\d+), (\d+)\)$", script, re.M).groups())
    phone = re.search(r"phone: \{ width: (\d+), height: (\d+) \}", (ROLE / "files/core.mjs").read_text())
    assert 0 <= x < int(phone.group(1)) and 0 <= y < 30 < int(phone.group(2)), (x, y)
    return x, y


def test_validation_header_refusal():
    """#791: step 8 of the live validation clicks and hovers on the viewer's header and expects the refusal, then the
    viewer where it was; before the shape click, so a refusal that let the click through would show in the layout."""
    script = (ROOT / "scripts/penpot-session-validate.py").read_text()
    viewer = script.split("    def viewer():", 1)[1].split("\n    if step(", 1)[0]
    header_point()
    refusal = viewer.index('for kind in ("click", "hover"):')
    assert '"--at", f"{HEADER_POINT[0]},{HEADER_POINT[1]}", check=False' in viewer
    assert 'code == 1 and "outside the prototype" in refused.get("error", "")' in viewer
    assert '(after["board"], after["index"]) == (layout["board"], layout["index"])' in viewer
    assert viewer.index('cli("view", "layout", args.project)') < refusal < viewer.index('cli("view", "click", args.project, "--shape", shape)')
    refused = (ROLE / "files/viewer.mjs").read_text()
    assert "the point is outside the prototype" in refused, "the text step 8 expects is the driver's"


def test_core_under_node():
    node = shutil.which("node")
    if not node:
        print("note: node not found, the supervisor's state machine was checked textually only")
        return
    for path in ("files/core.mjs", "files/supervisor.mjs", "files/viewer.mjs"):
        subprocess.run([node, "--check", str(ROLE / path)], check=True)
    out = subprocess.run([node, str(ROOT / "tests/fixtures/penpot-session/core-check.mjs"), str(ROLE / "files/core.mjs")],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr
    assert out.stdout.strip().endswith("checks passed"), out.stdout
    print(out.stdout.strip().splitlines()[-1])
    # The viewer's Playwright side against a stand-in page, where Playwright and its Chromium are (agent-compute-01's,
    # the paths the role uses): every request answered by Playwright's routing, nothing listens, nothing leaves.
    defaults = load(ROLE / "defaults/main.yml")
    root, browsers = Path(defaults["penpot_session_playwright_root"]), Path(defaults["penpot_session_browsers"])
    if not (root / "node_modules/playwright").is_dir() or not any(browsers.glob("chromium*")):
        print("note: Playwright or its Chromium not installed here, the viewer's browser side was checked textually only")
        return
    with tempfile.TemporaryDirectory() as scratch:
        group = subprocess.run(["id", "-gn"], capture_output=True, text=True, check=True).stdout.strip()
        # The live validation's header point (step 8), tried on the stand-in at the phone viewport.
        x, y = header_point()
        out = reaper.run([node, str(ROOT / "tests/fixtures/penpot-session/viewer-check.mjs"), str(ROLE / "files"), str(root), scratch],
                         capture_output=True, text=True, timeout=180,
                         env={**os.environ, "PLAYWRIGHT_BROWSERS_PATH": str(browsers), "VIEW_GROUP": group,
                              "VIEW_HEADER_POINT": f"{x},{y}"})
    assert out.returncode == 0, out.stdout + out.stderr
    assert out.stdout.strip().endswith("checks passed"), out.stdout
    print(out.stdout.strip().splitlines()[-1])


class FakeSession(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def fake_session(directory, answers):
    requests = []

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            request = json.loads(self.rfile.readline())
            requests.append(request)
            self.wfile.write((json.dumps(answers[request["op"]]) + "\n").encode())

    with inside(directory):
        server = FakeSession("infra-validation.sock", Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, requests


# A socket's path has at most 107 bytes, and a temporary directory can be deeper (the merge gate's is): the sockets are
# bound and reached by their name relative to their directory, whatever TMPDIR is.
@contextlib.contextmanager
def inside(directory):
    before = os.getcwd()
    os.chdir(directory)
    try:
        yield
    finally:
        os.chdir(before)


def cli(directory, *args):
    env = {**os.environ, "PENPOT_SESSION_RUNTIME": ".", "PENPOT_SESSION_TIMEOUT": "10"}
    return subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, env=env, timeout=30, cwd=directory)


def test_cli():
    # The CLI's second filter before a terminal: C0, C1 and the format characters (bidirectional controls, zero-width)
    # become spaces, printable text stays.
    from importlib.machinery import SourceFileLoader
    cli_module = SourceFileLoader("penpot_session_cli", str(ROOT / "scripts/penpot-session")).load_module()
    assert cli_module.safe("a\x1b[31mb\x9bc\u202ed\u2066e\u200bf é") == "a [31mb c d e f é"
    file = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    lease = "0123456789abcdef0123456789abcdef"
    answers = {
        "start": {"ok": True, "reused": False, "file": file, "state": "ready", "sessionId": "SID-A", "leased": False,
                  "leaseExpires": None, "error": None},
        "status": {"ok": True, "session": "infra-validation", "browser": True, "idleSeconds": 4, "tabs": [
            {"file": file, "state": "ready", "sessionId": None, "leased": True, "leaseExpires": "2026-12-21T16:00:00.000Z", "error": None}]},
        "connect": {"ok": True, "file": file, "sessionId": "SID-A", "lease": lease, "leaseExpires": "2026-12-21T16:00:00.000Z"},
        "release": {"ok": False, "error": "this lease is not the tab's"},
        "stop": {"ok": False, "error": "a lease is held (" + file + "): release it first"},
        "view": {"ok": True, "file": file, "page": file, "viewport": "phone", "index": 2, "board": file, "overlays": []},
    }
    with tempfile.TemporaryDirectory() as directory:
        server, requests = fake_session(directory, answers)
        try:
            out = cli(directory, "start", "infra-validation", file)
            assert out.returncode == 0 and out.stdout == f"{file} ready, session SID-A\n", out
            out = cli(directory, "connect", "infra-validation", file)
            assert out.returncode == 0 and out.stdout.splitlines() == ["SID-A", f"lease {lease} until 2026-12-21T16:00:00.000Z"]
            out = cli(directory, "status", "infra-validation")
            assert out.returncode == 0 and f"{file} ready leased until" in out.stdout and "browser running" in out.stdout
            assert "SID-A" not in out.stdout, "a leased tab's session id goes to its holder only"
            out = cli(directory, "release", "infra-validation", file, "--lease", lease)
            assert out.returncode == 1 and "refused: this lease is not the tab's" in out.stderr and not out.stdout
            out = cli(directory, "--json", "stop", "infra-validation")
            assert out.returncode == 1 and json.loads(out.stdout)["ok"] is False
            out = cli(directory, "connect", "infra-validation", file, "--lease", lease)
            assert requests[-1] == {"op": "connect", "file": file, "lease": lease}
            assert [r["op"] for r in requests] == ["start", "connect", "status", "release", "stop", "connect"]
            assert requests[0] == {"op": "start", "file": file}
            before = len(requests)
            for bad in (["start", "infra-validation", "NOT-A-UUID"], ["status", "../etc/passwd"], ["status", "Infra"],
                        ["release", "infra-validation", file], ["release", "infra-validation", file, "--lease", "xyz"],
                        ["connect", "infra-validation"]):
                out = cli(directory, *bad)
                assert out.returncode == 2, (bad, out)
            assert len(requests) == before, "a wrong usage sends nothing"
            # The prototype viewer (#762): one op, its action and checked arguments.
            before = len(requests)
            out = cli(directory, "view", "open", "infra-validation", file, "--viewport", "phone", "--index", "2")
            assert out.returncode == 0 and out.stdout == f"viewer {file} (phone): board {file} index 2\n", out
            for args, sent in (
                (["view", "open", "infra-validation", file, "--page", file], {"action": "open", "file": file, "viewport": "desktop", "index": 0, "page": file}),
                (["view", "click", "infra-validation", "--at", "12,34.5"], {"action": "click", "x": 12.0, "y": 34.5}),
                (["view", "hover", "infra-validation", "--shape", file], {"action": "hover", "shape": file}),
                (["view", "scroll", "infra-validation", "--by", "0,-300"], {"action": "scroll", "dx": 0, "dy": -300}),
                (["view", "goto", "infra-validation", "--next"], {"action": "goto", "step": "next"}),
                (["view", "goto", "infra-validation", "--index", "4"], {"action": "goto", "index": 4}),
                (["view", "layout", "infra-validation"], {"action": "layout"}),
                (["view", "close", "infra-validation"], {"action": "close"}),
            ):
                cli(directory, "--json", *args)
                assert requests[-1] == {"op": "view", **sent}, (args, requests[-1])
            for bad in (["view", "click", "infra-validation"], ["view", "click", "infra-validation", "--at", "1"],
                        ["view", "click", "infra-validation", "--at", "1,2", "--shape", file],
                        ["view", "open", "infra-validation", file, "--viewport", "watch"],
                        ["view", "open", "infra-validation", file, "--page", "nope"],
                        ["view", "scroll", "infra-validation", "--by", "0.5,1"], ["view", "goto", "infra-validation"],
                        ["view", "explode", "infra-validation"]):
                out = cli(directory, *bad)
                assert out.returncode == 2, (bad, out)
            assert len(requests) == before + 9, "a wrong usage sends nothing"
            out = cli(directory, "status", "other-project")
            assert out.returncode == 3 and "no session 'other-project'" in out.stderr
        finally:
            server.shutdown()
            server.server_close()
        locked = Path(directory) / "locked.sock"
        with socket.socket(socket.AF_UNIX) as s, inside(directory):
            s.bind(locked.name)
            s.listen()
            locked.chmod(0)
            out = cli(directory, "status", "locked")
            if os.geteuid() != 0:
                assert out.returncode == 3 and "not a consumer of 'locked' (group penpot-use-locked)" in out.stderr, out


METRICS = ROLE / "files/penpot-session-metrics.py"


def prom(text):
    """{(name, frozenset(labels)): value} of a textfile."""
    found = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r'([a-z_]+)(?:\{([^}]*)\})? (\S+)', line)
        assert match, line
        labels = frozenset(re.findall(r'(\w+)="([^"]*)"', match.group(2) or ""))
        found[(match.group(1), labels)] = float(match.group(3))
    return found


def test_metrics_reader():
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        etc, state, creds, cgroup = base / "etc", base / "state", base / "creds", base / "cgroup"
        for d in (etc, state, creds, cgroup):
            d.mkdir()
        # Four sessions: idle (stopped, its counters from earlier runs), running (two tabs, one leased, the viewer),
        # failed (its start limit), and one whose credentials are missing and that never ran.
        for key in ("idle", "running", "broken", "new-one"):
            (etc / f"{key}.json").write_text("{}")
        (etc / "Bad Key.json").write_text("{}")
        for key in ("idle", "running", "broken"):
            for name in ("email", "password", "mcp-key"):
                (creds / f"penpot-session-{key}.{name}").write_text("ciphertext")
        (creds / "penpot-session-new-one.email").write_text("ciphertext")
        snapshot = {"browser": True, "tabs": 2, "ready": 2, "leases": 1, "viewer": True, "signinRefused": 1, "startFailures": 2,
                    "repairFailures": 3, "browserLost": 4, "lastReady": 1_766_000_000_000,
                    "readinessFailures": {"starting": 0, "signing-in": 1, "opening": 0, "connecting": 5, "verifying": 0}}
        for key in ("idle", "running"):
            (state / key).mkdir()
            (state / key / "metrics.json").write_text(json.dumps(snapshot))
        (state / "broken").mkdir()
        (state / "broken" / "metrics.json").write_text(json.dumps({"tabs": "9", "leases": -1, "browser": "yes", "signinRefused": 1.5,
                                                                    "readinessFailures": {"opening": 2, "file-id": 7}, "secret": "x"}))
        for name, current in (("penpotsessions.slice", 1_500_000_000), ("dokulab.slice", 2_000_000_000), ("user.slice", 900_000_000)):
            (cgroup / name).mkdir()
            (cgroup / name / "memory.current").write_text(f"{current}\n")
            (cgroup / name / "memory.swap.current").write_text("4096\n")
        (cgroup / "user.slice" / "memory.peak").write_text("1200000000\n")
        answers = {
            "idle": ("inactive", "dead", "success", "0", "[not set]", "2415919104", "2952790016", "[not set]", "active"),
            "running": ("active", "running", "success", "1", "1610612736", "2415919104", "2952790016", "41000000000", "active"),
            "broken": ("failed", "failed", "start-limit-hit", "5", "[not set]", "2415919104", "2952790016", "[not set]", "active"),
            "new-one": ("inactive", "dead", "success", "0", "[not set]", "2415919104", "infinity", "[not set]", "inactive"),
        }
        blocks = []
        for key, (active, sub, result, restarts, memory, high, mx, cpu, sock) in answers.items():
            blocks.append(f"Id=penpot-session@{key}.service\nActiveState={active}\nSubState={sub}\nResult={result}\nNRestarts={restarts}\n"
                          f"MemoryCurrent={memory}\nMemoryHigh={high}\nMemoryMax={mx}\nCPUUsageNSec={cpu}")
            blocks.append(f"Id=penpot-session@{key}.socket\nActiveState={sock}\nSubState=listening\nResult=success\nNRestarts=[not set]\n"
                          "MemoryCurrent=[not set]\nMemoryHigh=infinity\nMemoryMax=infinity\nCPUUsageNSec=[not set]")
        (base / "show.txt").write_text("\n\n".join(blocks) + "\n")
        fake = base / "systemctl"
        fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{base}/calls"\ncat "{base}/show.txt"\n')
        fake.chmod(0o755)
        out = base / "out" / "penpot_sessions.prom"
        env = {**os.environ, "PENPOT_SESSION_ETC": str(etc), "PENPOT_SESSION_STATE": str(state), "PENPOT_SESSION_CREDSTORE": str(creds),
               "PENPOT_SESSION_CGROUP": str(cgroup), "PENPOT_SESSION_METRICS": str(out), "PENPOT_SESSION_SYSTEMCTL": str(fake)}
        result = subprocess.run([sys.executable, str(METRICS)], env=env, capture_output=True, text=True, timeout=30)
        assert result.returncode == 0 and not result.stdout and not result.stderr, result
        text = out.read_text()
        assert out.stat().st_mode & 0o777 == 0o644 and not list(out.parent.glob(".*"))
        m = prom(text)
        calls = (base / "calls").read_text().split()
        assert calls[:2] == ["show", "--property=Id,ActiveState,SubState,Result,NRestarts,MemoryCurrent,MemoryHigh,MemoryMax,CPUUsageNSec"]
        assert "penpot-session@Bad Key.service" not in " ".join(calls) and "Bad" not in text

        def v(name, **labels):
            return m.get((name, frozenset(labels.items())))
        # idle: stopped, its counters kept, no live figure
        assert (v("penpot_session_unit_active", session="idle"), v("penpot_session_browser_running", session="idle"),
                v("penpot_session_tabs", session="idle"), v("penpot_session_leases", session="idle"),
                v("penpot_session_memory_bytes", session="idle"), v("penpot_session_unit_failed", session="idle")) == (0, 0, 0, 0, 0, 0)
        assert v("penpot_session_readiness_failures_total", session="idle", step="connecting") == 5
        # running: the snapshot's live figures, systemd's memory, limits and CPU
        assert (v("penpot_session_unit_active", session="running"), v("penpot_session_browser_running", session="running"),
                v("penpot_session_tabs", session="running"), v("penpot_session_tabs_ready", session="running"),
                v("penpot_session_leases", session="running"), v("penpot_session_viewer_open", session="running")) == (1, 1, 2, 2, 1, 1)
        assert v("penpot_session_memory_bytes", session="running") == 1610612736 and v("penpot_session_memory_max_bytes", session="running") == 2952790016
        assert v("penpot_session_cpu_seconds_total", session="running") == 41.0 and v("penpot_session_unit_restarts_total", session="running") == 1
        assert v("penpot_session_last_ready_timestamp_seconds", session="running") == 1_766_000_000
        for name, value in (("signin_refused", 1), ("start_failures", 2), ("repair_failures", 3), ("browser_lost", 4)):
            assert v(f"penpot_session_{name}_total", session="running") == value, name
        # broken: failed at its start limit; its snapshot's wrong types count as nothing, its unknown keys are dropped
        assert v("penpot_session_unit_failed", session="broken") == 1 and v("penpot_session_start_limit_hit", session="broken") == 1
        assert v("penpot_session_readiness_failures_total", session="broken", step="opening") == 2
        assert v("penpot_session_signin_refused_total", session="broken") == 0 and v("penpot_session_last_ready_timestamp_seconds", session="broken") is None
        assert "file-id" not in text and "secret" not in text
        # new-one: one credential of three, its socket closed, never ran (no counter, no limit of infinity)
        assert v("penpot_session_credentials_present", session="new-one") == 1 and v("penpot_session_socket_listening", session="new-one") == 0
        assert v("penpot_session_readiness_failures_total", session="new-one", step="opening") is None
        assert v("penpot_session_memory_max_bytes", session="new-one") is None and v("penpot_session_credentials_present", session="idle") == 3
        # the slices; the reader's own health
        assert v("penpot_session_host_slice_memory_bytes", slice="dokulab.slice") == 2_000_000_000
        assert v("penpot_session_host_slice_memory_peak_bytes", slice="user.slice") == 1_200_000_000
        # system.slice has no cgroup here (a slice no unit has started): its series left out, not a failure (#791)
        assert v("penpot_session_host_slice_memory_bytes", slice="system.slice") is None
        assert v("penpot_session_metrics_success") == 1 and v("penpot_session_metrics_timestamp_seconds") > 1_700_000_000
        labels = {k for (_, ls) in m for k, _ in ls}
        assert labels == {"session", "step", "slice"}, labels
        assert all(f"# TYPE {name} " in text for name, _ in m), "every series announced"
        # systemctl failing: the registered sessions and the failure are still reported
        fake.write_text("#!/bin/sh\nexit 1\n")
        subprocess.run([sys.executable, str(METRICS)], env=env, check=True, timeout=30)
        m = prom(out.read_text())
        assert m[("penpot_session_metrics_success", frozenset())] == 0 and m[("penpot_session_registered", frozenset({("session", "idle")}))] == 1
    # Root reads a file in a directory the session's account controls: a link (to /dev/zero), a FIFO (nobody writing)
    # or an oversized file is not read, and nothing blocks; a regular snapshot is.
    spec = importlib.util.spec_from_file_location("penpot_session_metrics", METRICS)
    reader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
    with tempfile.TemporaryDirectory() as directory:
        reader.STATE = Path(directory)
        for key in ("link", "fifo", "big", "dir", "fine"):
            (reader.STATE / key).mkdir()
        (reader.STATE / "link" / "metrics.json").symlink_to("/dev/zero")
        os.mkfifo(reader.STATE / "fifo" / "metrics.json")
        (reader.STATE / "big" / "metrics.json").write_text('{"tabs": 1, "pad": "' + "x" * (64 * 1024) + '"}')
        (reader.STATE / "dir" / "metrics.json").mkdir()
        (reader.STATE / "fine" / "metrics.json").write_text('{"tabs": 2}')
        started = time.monotonic()
        for key in ("link", "fifo", "big", "dir", "missing"):
            assert reader.snapshot(key) == {}, key
        assert time.monotonic() - started < 5, "nothing blocked"
        assert reader.snapshot("fine")["tabs"] == 2
    service = directives(render("penpot-session-metrics.service.j2"))
    assert service["MemoryMax"] == ["128M"] and service["TimeoutStartSec"] == ["50s"], "a run that hangs or grows is stopped"
    assert service["ExecStart"] == ["/usr/bin/python3 /usr/local/lib/penpot-session/penpot-session-metrics.py"]
    assert service["ReadWritePaths"] == ["/var/lib/penpot-session-metrics"] and service["ProtectSystem"] == ["strict"]
    assert service["PrivateNetwork"] == ["yes"] and service["Type"] == ["oneshot"]
    timer = directives(render("penpot-session-metrics.timer.j2"))
    assert timer["OnUnitActiveSec"] == ["1min"]
    # Alloy reads the directory the reader writes, on agent-compute-01 only.
    alloy = (ROOT / "ansible/roles/alloy_agent/defaults/main.yml").read_text()
    directory = load(ROLE / "defaults/main.yml")["penpot_session_metrics_directory"]
    assert f"('{directory}' if 'agent_compute' in group_names else '')" in alloy
    main = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    assert next(t for t in main if t["name"] == "Collect the sessions' metrics every minute")["ansible.builtin.systemd_service"]["name"] == "penpot-session-metrics.timer"
    supervisor = (ROLE / "files/supervisor.mjs").read_text()
    assert 'join(state, "metrics.json")' in supervisor and "counters: previousCounters()" in supervisor
    assert supervisor.count("writeMetrics();") >= 4, "after a command, at each tick, at start and when leaving"


def make(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PENPOT_", "MGMT_", "INFISICAL_", "PROXMOX_"))}
    return reaper.run(["make", "--no-print-directory", *args], cwd=ROOT, capture_output=True, text=True, env=env, timeout=60)


def test_metrics_host_label():
    """#791: PenpotSessionMetricsAbsent matches instance="agent-compute-01". That label is Alloy's inventory host name,
    the agent-compute root's ansible_inventory takes it from var.name, and var.name can only be agent-compute-01; the
    textfile collector reads the reader's directory on that group. A rename anywhere breaks this test, not the alert."""
    rules = {r["alert"]: r for g in load(ROOT / "services/observability/alerts.yml")["groups"] for r in g["rules"] if "alert" in r}
    absent = re.search(r'instance="([^"]+)"', rules["PenpotSessionMetricsAbsent"]["expr"]).group(1)
    root = ROOT / "terraform/stacks/agent-compute"
    variables = (root / "variables.tf").read_text()
    name = variables.split('variable "name" {', 1)[1].split("\n}\n", 1)[0]
    assert f'default = "{absent}"' in name and f'condition     = var.name == "{absent}"' in name, name
    outputs = (root / "outputs.tf").read_text().split('output "ansible_inventory" {', 1)[1]
    assert re.search(r"agent_compute = \{\s*hosts = \{\s*\(var\.name\) = \{", outputs), "the inventory's host is var.name"
    alloy = (ROOT / "ansible/roles/alloy_agent/templates/config.alloy.j2").read_text()
    relabel = alloy.split('prometheus.relabel "host" {', 1)[1].split("\n}\n", 1)[0]
    assert 'target_label = "instance"' in relabel and 'replacement  = "{{ inventory_hostname }}"' in relabel
    defaults = (ROOT / "ansible/roles/alloy_agent/defaults/main.yml").read_text()
    assert "'/var/lib/penpot-session-metrics' if 'agent_compute' in group_names" in defaults
    alerts = (ROOT / "services/observability/alerts.yml").read_text()
    assert "ansible/inventories/agent-compute.yml" not in alerts, "a file that does not exist"


def test_playbook_make_and_ci():
    play = yaml.safe_load((ROOT / "ansible/playbooks/configure-penpot-sessions.yml").read_text())[0]
    assert play["hosts"] == "agent_compute" and play["vars_files"] == ["../vars/penpot-sessions.yml"]
    assert [r["role"] for r in play["roles"]] == ["penpot_session"]
    agent = yaml.safe_load((ROOT / "ansible/playbooks/configure-agent-compute.yml").read_text())[0]
    assert "penpot_session" not in json.dumps(agent), "the host's own play stays free of credentials"
    makefile = (ROOT / "Makefile").read_text()
    body = makefile.split("\npenpot-sessions-check:\n", 1)[1].split("\n\n", 1)[0]
    assert "\t$(VENV)/bin/python tests/penpot-session.py" in body
    validate = (ROOT / ".forgejo/workflows/validate.yml").read_text()
    assert "        run: make penpot-sessions-check\n" in validate
    for target, approval in (("penpot-sessions-configure", "PENPOT_SESSIONS_CONFIGURE_APPROVED"),
                             ("penpot-session-validate", "PENPOT_SESSION_VALIDATE_APPROVED")):
        out = make(target)
        assert out.returncode != 0 and approval in out.stderr, (target, out.stderr)
        assert "ansible-playbook" not in out.stdout and "penpot-session-validate.py" not in out.stdout
    out = make("penpot-session-validate", "PENPOT_SESSION_VALIDATE_APPROVED=yes",
               "PENPOT_SESSION_FILE_A=aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "PENPOT_SESSION_FILE_B=mcp-poc-b")
    assert out.returncode != 0 and "ids of the disposable files" in out.stderr and "validate.py" not in out.stdout, out
    script = (ROOT / "scripts/penpot-session-validate.py").read_text()
    assert 'os.environ.get("PENPOT_MCP_KEY") or os.environ.get("PENPOT_MCP_TEST_KEY")' in script
    assert "print(key" not in script and "{key}" not in script, "the key is never printed"
    assert '["sudo", "-n", "pkill", "-KILL", "-u", account, "-f", "chrom"]' in script, "only the session's browser is killed"


def main():
    tests = [test_registry, test_role_reuses_the_browser, test_units, test_viewer_text, test_supervisor_text, test_core_under_node,
             test_cli, test_metrics_reader, test_metrics_host_label, test_validation_header_refusal, test_playbook_make_and_ci]
    for test in tests:
        test()
    print(f"penpot-session: {len(tests)} tests passed")


if __name__ == "__main__":
    sys.exit(main())
