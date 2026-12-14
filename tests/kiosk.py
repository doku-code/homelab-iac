#!/usr/bin/env python3
"""The rack display's kiosk (work package #466; role ansible/roles/kiosk, docs/guides/rack-display-kiosk.md), offline.

Ansible renders the role's templates on this machine (ansible_connection local) and the tests read what a guest would
get; nothing reaches a guest, Grafana or the store of secrets. Checked:
- the units: Cage with Chromium as its only client, as the unprivileged user through a logind session (PAM), started
  at boot into the graphical target, restarted by systemd with a back-off, never without the egress rule; the
  supervision's oneshot and timer; the input watcher's unit (its own user, group input, no network);
- the browser: kiosk mode on Wayland, the loopback proxy's address only, no flag that weakens it, the role refusing
  one if it is added; the confining policies forced whatever the inventory sets; `%` and `$` escaped for systemd, a
  path with whitespace refused;
- the egress rule: the kiosk user's packets leave by loopback only (loaded twice in a private network namespace
  where the machine allows one);
- the kernel: a cloud kernel refused; the passed-through GPU needs a connector and gets its firmware; a path with
  whitespace, quotes or a backslash refused;
- the token: in one rendered file only (mode 0600, root), never in the unit, its command line, the environment,
  the policies, the proxy's site or its log format; every task that sees it is no_log, and a verbose run (-vvv),
  including a refused input, prints it nowhere; the playbook takes it from the controller's environment only;
- the proxy: loopback only, HTTPS to Grafana with the certificate verified, a retry page with an error status;
  the methods and paths the token may be used for, evaluated on the rendered map (dashboards' reads and queries,
  the data sources' read endpoints, the user's stars and preferences read pass; writes, imports, snapshots, the
  profile, the data sources' pass-through and every other resource endpoint do not); sign-out and sign-in lead back
  to the display; a raw path that hides a '/', a '.', '..' or '//' refused; '$' in the display's path kept literal;
  kiosk-check's probe kept out of the activity log;
- the supervision pass (files/kiosk-check.sh with stub systemctl, curl, wlr-randr, setpriv and ddcutil): no schedule
  by default, outputs off and on by the hours (across midnight too); a stalled page restarted although the pass
  probes the proxy every minute (and, as a control, never restarted if the probe were logged); a failed or inactive
  unit started again with a back-off, not when held; the egress rule's table gone loaded again with the unit's
  restart, under the same back-off; a reconnect, a touch left alone restart the unit; a compositor that does not
  answer too, under the back-off; brightness over DDC/CI only when enabled; the named connector reported even when missing;
- the input watcher: an event on a device sets the stamp; an unplugged device does not stop it;
- the alerts of the group kiosk, evaluated offline (tests/observability.py's PromQL);
- the playbook (group kiosk, the Alloy agent's textfile directory and units) and the Make target's approval.
"""
import importlib.util
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends (TASK-112)

scratch.install(Path(__file__).stem)
ROLE = ROOT / "ansible/roles/kiosk"
PLAYBOOK = ROOT / "ansible/playbooks/configure-kiosk.yml"
MAKEFILE = (ROOT / "Makefile").read_text()
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
ROLE_VARS = yaml.safe_load((ROLE / "vars/main.yml").read_text())
TASKS = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
TOKEN = "glsa_KioskTestToken0123456789abcdefABCDEF_0a1b2c3d"  # not a credential: the tests' stand-in
TEMPLATES = ["kiosk.service", "pam-kiosk", "chromium-policy.json", "kiosk-proxy.conf", "kiosk-token.conf",
             "kiosk-check.env", "kiosk-check.service", "kiosk-check.timer", "kiosk-proxy.tmpfiles", "kiosk-egress.nft",
             "kiosk-egress.service", "kiosk-input-watch.service", "firmware.sources", "kiosk-gpu.rules", "kiosk-no-pointer.rules"]
TZ = ZoneInfo("America/Toronto")
PROBE_HEADER = "X-Kiosk-Check: 1"


def load(name, path):
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def task(name):
    return next(t for t in TASKS if t["name"] == name)


def ansible(play, extra_vars=None, verbose=False):
    """Run one play on this machine with the role's defaults and vars; returns (returncode, all output, its dir)."""
    out = Path(tempfile.mkdtemp())
    (out / "templates").symlink_to(ROLE / "templates")  # lookup('template') beside the playbook, as in the role
    variables = {**DEFAULTS, **ROLE_VARS, "kiosk_grafana_token": TOKEN, "ansible_connection": "local",
                 "ansible_python_interpreter": sys.executable, "ansible_distribution_release": "trixie",
                 "ansible_kernel": "6.12.57+deb13-amd64", **(extra_vars or {})}
    (out / "inventory.json").write_text(json.dumps({"all": {"hosts": {"kiosk-test": {}}, "vars": variables}}))
    (out / "play.yml").write_text(yaml.safe_dump([{"hosts": "all", "gather_facts": False, **play}], sort_keys=False))
    command = [str(ROOT / ".venv/bin/ansible-playbook"), "-i", str(out / "inventory.json"), str(out / "play.yml")]
    result = subprocess.run(command + (["-vvv"] if verbose else []), capture_output=True, text=True,
                            env={**os.environ, "ANSIBLE_NOCOLOR": "1", "ANSIBLE_LOCALHOST_WARNING": "0"})
    return result.returncode, result.stdout + result.stderr, out


def render(names=TEMPLATES, extra_vars=None):
    """Templates of the role, as a guest gets them."""
    tasks = [{"ansible.builtin.template": {"src": str(ROLE / f"templates/{name}.j2"), "dest": "{{ playbook_dir }}/" + name}}
             for name in names]
    code, output, out = ansible({"tasks": tasks}, extra_vars)
    assert code == 0, output[-3000:]
    return {name: (out / name).read_text() for name in names}


def unit(text):
    """A systemd unit as {(section, key): [values]} (no continuation lines in these units)."""
    section, values = None, {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            section = line.strip("[]")
            continue
        key, _, value = line.partition("=")
        values.setdefault((section, key), []).append(value)
    return values


def last(text):
    return {key: value[-1] for key, value in unit(text).items()}


def check_units(files):
    service = unit(files["kiosk.service"])
    one = last(files["kiosk.service"])
    assert one["Service", "User"] == DEFAULTS["kiosk_user"] == "kiosk" and one["Service", "PAMName"] == "kiosk"
    assert one["Service", "TTYPath"] == "/dev/tty7" and one["Service", "StandardInput"] == "tty-fail"
    assert one["Service", "Restart"] == "always" and one["Install", "WantedBy"] == "graphical.target"
    assert one["Unit", "Conflicts"] == "getty@tty7.service"
    # nginx stopping does not stop the kiosk (it shows the connection error until nginx is back, and the stall restart
    # covers it); the egress rule missing does: no browser without it.
    assert "nginx.service" in one["Unit", "Wants"] and "nginx.service" not in " ".join(service.get(("Unit", "Requires"), []))
    assert service["Unit", "Requires"] == ["kiosk-egress.service"] and "kiosk-egress.service" in service["Unit", "After"]
    # systemd's own back-off: 5 s growing to 10 minutes.
    assert (one["Service", "RestartSec"], one["Service", "RestartSteps"], one["Service", "RestartMaxDelaySec"]) == ("5", "8", "10min")
    assert ("Service", "Group") not in service and ("Service", "AmbientCapabilities") not in service
    assert service["Service", "ExecStartPost"] == ["+/usr/bin/chvt 7"], "only chvt runs privileged ('+')"
    argv = one["Service", "ExecStart"].split()
    assert argv[:4] == ["/usr/bin/cage", "-d", "--", "/usr/bin/chromium"], argv
    assert argv[-1] == "http://127.0.0.1:8099/playlists/play/rack-display?kiosk", argv[-1]
    for flag in ("--kiosk", "--ozone-platform=wayland", "--no-first-run", "--noerrdialogs", "--user-data-dir=/run/kiosk/profile"):
        assert flag in argv, flag
    assert argv.count("--user-data-dir=/run/kiosk/profile") == 1 and one["Service", "RuntimeDirectory"] == "kiosk"
    for forbidden in ROLE_VARS["kiosk_forbidden_flags"]:
        assert not any(a == forbidden or a.startswith(forbidden + "=") for a in argv[4:-1] if a != "--user-data-dir=/run/kiosk/profile"), forbidden
    for word in ("--no-sandbox", "--disable-setuid-sandbox", "--ignore-certificate-errors", "--remote-debugging",
                 "--disable-web-security", "--allow-running-insecure-content", "--test-type", "--single-process"):
        assert word not in "\n".join(files.values()), word
    # A path with systemd's specifier and variable characters reaches Chromium as written.
    escaped = render(["kiosk.service"], {"kiosk_grafana_path": "/d/abc?var-a=$b&p=%41"})["kiosk.service"]
    assert last(escaped)["Service", "ExecStart"].endswith(" http://127.0.0.1:8099/d/abc?var-a=$$b&p=%%41")
    # Cage on the Radeon alone, in passthrough mode only (observed on the deployment: with the virtual display as card0
    # Cage rendered there and could not enable DP-2). A stable name made by udev, never a card index, and no by-path name
    # (wlroots splits the variable on ':').
    virtual = unit(files["kiosk.service"])
    assert not any("WLR_DRM_DEVICES" in v or "udevadm" in v for vs in virtual.values() for v in vs), "virtual mode unchanged"
    pass_vars = {"kiosk_display": "passthrough", "kiosk_connector": "DP-2"}
    both = render(["kiosk.service", "kiosk-gpu.rules"], pass_vars)
    passthrough = unit(both["kiosk.service"])
    assert "Environment=WLR_DRM_DEVICES=/dev/dri/kiosk-gpu" in both["kiosk.service"].splitlines()
    assert ["HOME=/var/lib/kiosk"] == [v for v in passthrough["Service", "Environment"] if v.startswith("HOME")]
    assert passthrough["Service", "ExecStartPre"] == ["/usr/bin/udevadm settle --timeout=30 --exit-if-exists=/dev/dri/kiosk-gpu"]
    value = last(both["kiosk.service"])["Service", "Environment"]
    assert re.fullmatch(r"WLR_DRM_DEVICES=/dev/dri/kiosk-gpu", value) and ":" not in value.split("=", 1)[1] \
        and "card" not in value and "by-path" not in value
    rule = [l for l in both["kiosk-gpu.rules"].splitlines() if l and not l.startswith("#")]
    assert rule == ['SUBSYSTEM=="drm", KERNEL=="card[0-9]*", DRIVERS=="amdgpu", SYMLINK+="dri/kiosk-gpu"'], rule
    assert unit(both["kiosk.service"]).keys() - virtual.keys() == {("Service", "ExecStartPre")}, "only the udev wait is added"
    rules_task = task("Name the passed-through GPU's DRM card for the compositor")
    assert rules_task["when"] == "kiosk_display == 'passthrough'" and rules_task["notify"] == "Apply the udev rule"
    assert rules_task["ansible.builtin.template"]["dest"] == "/etc/udev/rules.d/70-kiosk-gpu.rules"
    handlers = yaml.safe_load((ROLE / "handlers/main.yml").read_text())
    names = [h["name"] for h in handlers]
    assert names.index("Apply the udev rule") < names.index("Restart the kiosk")
    assert "--subsystem-match=drm --action=add" in next(h for h in handlers if h["name"] == "Apply the udev rule")["ansible.builtin.shell"]
    # No cursor on the rack screen (both modes; kiosk_keep_pointer, off by default, keeps the pointers): libinput ignores
    # every mouse-class device that is not a touch screen. The rule is evaluated on the guest's four mouse-class devices
    # and its touch screen; kiosk-input-watch reads the evdev nodes, which the rule does not touch.
    assert DEFAULTS["kiosk_keep_pointer"] is False
    rule_lines = [l for l in files["kiosk-no-pointer.rules"].splitlines() if l and not l.startswith("#")]
    assert rule_lines == ['ACTION!="remove", SUBSYSTEM=="input", ENV{ID_INPUT_MOUSE}=="1", ENV{ID_INPUT_TOUCHSCREEN}!="1", '
                          'ENV{LIBINPUT_IGNORE_DEVICE}="1"'], rule_lines
    assert not re.search(r"\b(MODE|GROUP|OWNER|TAG|SYMLINK|RUN|OPTIONS)\b", rule_lines[0]), "libinput's view only: no node changed"
    conditions = [(k, op, v) for k, op, v in re.findall(r'([A-Z_]+(?:\{\w+\})?)(!=|==)"([^"]*)"', rule_lines[0])]
    assert [(k, op) for k, op, _ in conditions] == [("ACTION", "!="), ("SUBSYSTEM", "=="), ("ENV{ID_INPUT_MOUSE}", "=="),
                                                    ("ENV{ID_INPUT_TOUCHSCREEN}", "!=")], conditions

    def ignored(action, subsystem, **env):
        have = {"ACTION": action, "SUBSYSTEM": subsystem, **{f"ENV{{{k}}}": v for k, v in env.items()}}
        return all((have.get(k, "") == v) == (op == "==") for k, op, v in conditions)

    for name, env, expected in (("PS/2 VMMouse event node", {"ID_INPUT_MOUSE": "1"}, True),
                                ("PS/2 VMMouse second node", {"ID_INPUT_MOUSE": "1", "ID_INPUT_KEY": "1"}, True),
                                ("QEMU USB tablet", {"ID_INPUT_MOUSE": "1", "ID_INPUT_TABLET": "1"}, True),
                                ("touch controller, HID interface 02", {"ID_INPUT_MOUSE": "1"}, True),
                                ("touch controller, touch screen (interface 00)", {"ID_INPUT_TOUCHSCREEN": "1"}, False),
                                ("a touch screen that also claims to be a mouse", {"ID_INPUT_MOUSE": "1", "ID_INPUT_TOUCHSCREEN": "1"}, False),
                                ("the keyboard", {"ID_INPUT_KEYBOARD": "1"}, False)):
        assert ignored("add", "input", **env) is expected, name
    assert not ignored("remove", "input", ID_INPUT_MOUSE="1") and not ignored("add", "drm", ID_INPUT_MOUSE="1")
    pointer = task("Have libinput ignore the pointers that are not the touch screen")
    assert pointer["when"] == "not kiosk_keep_pointer | bool" and pointer["notify"] == "Apply the udev rule"
    assert pointer["ansible.builtin.template"]["dest"] == "/etc/udev/rules.d/90-kiosk-no-pointer.rules"
    keep = task("Keep the pointers (kiosk_keep_pointer, for diagnosis)")
    assert keep["when"] == "kiosk_keep_pointer | bool" and keep["ansible.builtin.file"]["state"] == "absent"
    assert keep["ansible.builtin.file"]["path"] == pointer["ansible.builtin.template"]["dest"]
    assert "--subsystem-match=input --action=add" in next(h for h in handlers if h["name"] == "Apply the udev rule")["ansible.builtin.shell"]
    # Touch is seen through evdev, whatever libinput ignores.
    watcher = (ROLE / "files/kiosk-input-watch.py").read_text()
    assert 'KIOSK_INPUT_GLOB", "/dev/input/event*"' in watcher and "libinput" not in watcher.lower() and "LIBINPUT" not in watcher
    assert "LIBINPUT" not in files["kiosk-input-watch.service"] and "LIBINPUT" not in files["kiosk.service"]
    pam = [line.split() for line in files["pam-kiosk"].splitlines() if line and not line.startswith("#")]
    assert ["auth", "required", "pam_deny.so"] in pam and ["session", "required", "pam_systemd.so"] in pam
    assert not any("pam_permit" in " ".join(line) for line in pam), "the session asks no authentication of anyone"
    check = last(files["kiosk-check.service"])
    assert check["Service", "Type"] == "oneshot" and check["Service", "ExecStart"] == "/usr/local/lib/kiosk/kiosk-check"
    assert check["Service", "EnvironmentFile"] == "/etc/default/kiosk-check" and check["Service", "TimeoutStartSec"] == "120s"
    timer = last(files["kiosk-check.timer"])
    assert timer["Timer", "OnUnitActiveSec"] == "1min" and timer["Install", "WantedBy"] == "timers.target"
    assert "d /run/kiosk-proxy 0750 www-data root -" in files["kiosk-proxy.tmpfiles"]
    watch = last(files["kiosk-input-watch.service"])
    assert watch["Service", "ExecStart"] == "/usr/local/lib/kiosk/kiosk-input-watch"
    assert (watch["Service", "DynamicUser"], watch["Service", "SupplementaryGroups"], watch["Service", "PrivateNetwork"]) == ("yes", "input", "yes")
    assert watch["Service", "DeviceAllow"] == "char-input r" and watch["Service", "CapabilityBoundingSet"] == ""
    print("PASS: Cage with Chromium as its only client, user kiosk through a logind session on tty7, restarted by "
          "systemd with a back-off, never without the egress rule, booted into; no sandbox, certificate or debugging "
          "switch; '%' and '$' escaped; the supervision's oneshot and timer; the input watcher without privileges")


def check_browser(files):
    policy = json.loads(files["chromium-policy.json"])
    assert policy["URLBlocklist"] == ["*"] and policy["URLAllowlist"] == ["http://127.0.0.1:8099"]
    assert policy["DeveloperToolsAvailability"] == 2 and policy["DownloadRestrictions"] == 3
    assert policy["PasswordManagerEnabled"] is False and policy["BrowserSignin"] == 0
    assert (policy["AllowFileSelectionDialogs"], policy["IncognitoModeAvailability"], policy["BrowserGuestModeEnabled"],
            policy["BrowserAddPersonEnabled"], policy["DefaultPopupsSetting"]) == (False, 1, False, False, 2)
    assert (policy["ComponentUpdatesEnabled"], policy["NetworkPredictionOptions"], policy["DnsOverHttpsMode"]) == (False, 2, "off")
    # An inventory cannot loosen them: the confining policies are applied last.
    loosened = json.loads(render(["chromium-policy.json"], {"kiosk_chromium_policies": {
        "URLBlocklist": [], "URLAllowlist": ["*"], "DeveloperToolsAvailability": 0, "IncognitoModeAvailability": 0,
        "PrintingEnabled": True}})["chromium-policy.json"])
    assert loosened["URLBlocklist"] == ["*"] and loosened["URLAllowlist"] == ["http://127.0.0.1:8099"]
    assert loosened["DeveloperToolsAvailability"] == 2 and loosened["IncognitoModeAvailability"] == 1
    assert loosened["PrintingEnabled"] is True, "the convenience ones stay the inventory's"
    assert not set(DEFAULTS["kiosk_chromium_policies"]) & set(ROLE_VARS["kiosk_chromium_forced_policies"])
    # The role refuses a flag that weakens the browser, whatever the inventory says.
    refuse = task("Refuse a browser flag that weakens Chromium")
    for added in ("--no-sandbox", "--ignore-certificate-errors", "--remote-debugging-port=9222", "--single-process",
                  "--no-zygote", "--disable-site-isolation-trials", "--load-extension=/tmp/x",
                  "--unsafely-treat-insecure-origin-as-secure=http://x", "--allow-file-access-from-files"):
        code, output, _ = ansible({"tasks": [refuse]}, {"kiosk_chromium_flags": DEFAULTS["kiosk_chromium_flags"] + [added]})
        assert code != 0 and "kiosk_chromium_flags holds one of" in output, (added, output[-2000:])
    code, output, _ = ansible({"tasks": [refuse]})
    assert code == 0, output[-2000:]
    print("PASS: the policies allow the proxy's origin alone, no developer tools, downloads, file dialogs, incognito, "
          "guest or new profiles, pop-ups or background networking, applied over the inventory's; the role refuses the "
          "sandbox, site isolation, certificate, debugging and extension flags if they are added")


def check_egress_and_kernel(files):
    rule = files["kiosk-egress.nft"]
    assert "table inet kiosk_egress {" in rule and "type filter hook output priority filter; policy accept;" in rule
    assert re.findall(r"^\s*(meta skuid .*)$", rule, re.M) == ['meta skuid "kiosk" oifname != "lo" counter drop']
    assert rule.index("delete table inet kiosk_egress") < rule.index("table inet kiosk_egress {"), "reloading replaces it"
    egress = last(files["kiosk-egress.service"])
    assert egress["Service", "ExecStart"] == "/usr/sbin/nft -f /etc/kiosk/egress.nft" and egress["Service", "RemainAfterExit"] == "yes"
    assert egress["Unit", "PartOf"] == "nftables.service" and egress["Unit", "Before"] == "kiosk.service"
    assert egress["Service", "ExecStop"] == "-/usr/sbin/nft delete table inet kiosk_egress", "a table already gone"
    written = task("Write the kiosk user's egress rule")["ansible.builtin.template"]
    assert written["validate"] == "/usr/sbin/nft -c -f %s" and written["dest"] == "/etc/kiosk/egress.nft"
    loaded = "checked statically: no private network namespace here to load it in"
    if shutil.which("nft") and subprocess.run(["unshare", "-rn", "true"], capture_output=True).returncode == 0:
        path = Path(tempfile.mkdtemp()) / "egress.nft"
        path.write_text(rule.replace('skuid "kiosk"', 'skuid "root"'))
        result = subprocess.run(["unshare", "-rn", "sh", "-c", f"nft -f {path} && nft -f {path} && nft list ruleset"],
                                capture_output=True, text=True)
        assert result.returncode == 0 and result.stdout.count("table inet kiosk_egress") == 1, result.stdout + result.stderr
        loaded = "loaded twice in a private network namespace"
    # The kernel: a cloud kernel is refused; the passed-through GPU needs its connector and gets its firmware.
    kernel = task("Refuse a cloud kernel")
    code, output, _ = ansible({"tasks": [kernel]}, {"ansible_kernel": "6.12.57+deb13-cloud-amd64"})
    assert code != 0 and "cloud kernel" in output, output[-2000:]
    assert ansible({"tasks": [kernel]})[0] == 0
    inputs = task("Check the inputs")
    assert ansible({"tasks": [inputs]}, {"kiosk_display": "passthrough"})[0] != 0, "passthrough without a connector"
    assert ansible({"tasks": [inputs]}, {"kiosk_display": "passthrough", "kiosk_connector": "DP-1"})[0] == 0
    assert ansible({"tasks": [inputs]}, {"kiosk_grafana_path": "/d/abc ?kiosk"})[0] != 0, "whitespace in the path"
    for bad in ('"', "'", "\\"):  # they would end nginx's strings (the redirect and the page back to the display)
        assert ansible({"tasks": [inputs]}, {"kiosk_grafana_path": f"/d/abc?var-a={bad}x"})[0] != 0, bad
    assert ansible({"tasks": [inputs]}, {"kiosk_grafana_path": "/d/abc?var-a=$b&kiosk"})[0] == 0, "'$' is allowed"
    assert ansible({"tasks": [inputs]}, {"kiosk_grafana_url": "http://grafana.example"})[0] != 0
    assert DEFAULTS["kiosk_display"] == "virtual"
    firmware = task("Install the passed-through GPU's firmware")
    assert firmware["ansible.builtin.apt"]["name"] == "firmware-amd-graphics" and firmware["when"] == "kiosk_display == 'passthrough'"
    sources = files["firmware.sources"]
    assert sources.count("Components: non-free-firmware") == 2 and "Suites: trixie trixie-updates" in sources
    print(f"PASS: the kiosk user's packets leave by loopback only (the rule {loaded}); a cloud kernel is refused; the "
          "passed-through GPU needs its connector and gets firmware-amd-graphics; an inventory path with whitespace, "
          "quotes or a backslash and an origin without HTTPS are refused")


def check_token(files):
    holders = [name for name, text in files.items() if TOKEN in text]
    assert holders == ["kiosk-token.conf"], holders
    assert files["kiosk-token.conf"].strip().endswith(f'proxy_set_header Authorization "Bearer {TOKEN}";')
    proxy = files["kiosk-proxy.conf"]
    assert "include /etc/nginx/kiosk-token.conf;" in proxy
    log_format = re.search(r"log_format kiosk_activity '([^']*)';", proxy).group(1)
    assert log_format == "$msec $status", "the activity log has no path, no header"
    assert not re.search(r"\$(http_authorization|request|args|uri)\b", log_format)
    seen = [t for t in TASKS if "kiosk_grafana_token" in yaml.safe_dump(t) or "kiosk-token" in yaml.safe_dump(t)]
    assert {t["name"] for t in seen} == {"Check the inputs", "Write the token for nginx's master process, readable by root alone"}
    assert all(t.get("no_log") is True for t in seen)
    written = next(t for t in seen if "ansible.builtin.template" in t)["ansible.builtin.template"]
    assert (written["dest"], written["mode"], written["owner"], written["group"]) == ("/etc/nginx/kiosk-token.conf", "0600", "root", "root")
    role_text = "\n".join(p.read_text() for p in ROLE.rglob("*") if p.is_file())
    assert role_text.count("kiosk_grafana_token") == 4, "defaults (empty), the input check (twice), the token file"
    assert DEFAULTS["kiosk_grafana_token"] == ""
    # A verbose run of the tasks that see the token, one that succeeds and one refused for another input, prints it
    # nowhere (the file is written to the test's directory, mode 0600, without the owner a non-root run cannot set).
    local = [dict(t) for t in seen]
    local[1] = {**local[1], "ansible.builtin.template": {**written, "src": str(ROLE / "templates/kiosk-token.conf.j2"),
                                                          "dest": "{{ playbook_dir }}/kiosk-token.conf"}}
    del local[1]["ansible.builtin.template"]["owner"], local[1]["ansible.builtin.template"]["group"]
    local[1]["notify"] = []
    code, output, out = ansible({"tasks": local}, verbose=True)
    assert code == 0, output[-3000:]
    assert TOKEN not in output and TOKEN[5:20] not in output
    assert stat.S_IMODE((out / "kiosk-token.conf").stat().st_mode) == 0o600
    code, output, _ = ansible({"tasks": local}, {"kiosk_display_on": "25:00"}, verbose=True)
    assert code != 0 and TOKEN not in output and TOKEN[5:20] not in output, output[-2000:]
    code, output, _ = ansible({"tasks": local[:1]}, {"kiosk_grafana_token": ""}, verbose=True)
    assert code != 0, "no token, no kiosk"
    # The play takes it from the controller's environment; the Make target needs it there and the approval.
    play = yaml.safe_load(PLAYBOOK.read_text())[0]
    assert play["vars"]["kiosk_grafana_token"] == "{{ lookup('ansible.builtin.env', 'GRAFANA_KIOSK_TOKEN') }}"
    recipe = MAKEFILE[MAKEFILE.index("\nkiosk-configure:"):]
    recipe = recipe.split("\n\n")[0]
    assert '@test "$(KIOSK_CONFIGURE_APPROVED)" = yes ||' in recipe.strip().splitlines()[1]
    assert "GRAFANA_KIOSK_TOKEN" in recipe and "echo $$GRAFANA" not in recipe and "-e " not in recipe
    print("PASS: the token in /etc/nginx/kiosk-token.conf alone (0600 root), never in the unit, its command line, the "
          "environment, the policies or the log format; every task that sees it is no_log and -vvv prints it nowhere")


def nginx_map(conf, variable):
    """A `map` block of the rendered site as (source, [(pattern or exact, value)], default), in nginx's order."""
    block = re.search(r"map (\S+) \$" + variable + r" \{\n(.*?)\n\}", conf, re.S)
    source, entries, default = block.group(1).strip('"'), [], None
    for line in block.group(2).splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        key, value = re.fullmatch(r"""("(?:[^"\\]|\\.)*"|'[^']*'|\S+)\s+(\S+);""", line).groups()
        key = key[1:-1] if key[:1] in "\"'" else key
        if key == "default":
            default = value
        else:
            entries.append((key, value))
    return source, entries, default


def map_value(entries, default, value):
    """nginx's choice: an exact key first, then the regexes in order (the first that matches), then the default."""
    exact = {k: v for k, v in entries if not k.startswith("~")}
    if value in exact:
        return exact[value]
    for key, result in entries:
        if not key.startswith("~"):
            continue
        caseless = key.startswith("~*")  # ~* ignores case, ~ does not
        if re.search(key[2:] if caseless else key[1:], value, re.I if caseless else 0):
            return result
    return default


RESOURCES = ["/api/datasources/uid/vm/resources", "/apis/prometheus.datasource.grafana.app/v0alpha1/namespaces/default/datasources/vm/resources",
             # the group without a plugin name, which Grafana 13.3.1 uses for its query route
             "/apis/datasource.grafana.app/v0alpha1/namespaces/default/datasources/vm/resources"]
ALLOWED = [("GET", "/playlists/play/rack-display"), ("GET", "/d/abc/slug"), ("HEAD", "/"), ("GET", "/api/live/ws"),
           ("GET", "/api/user"), ("GET", "/apis/playlist.grafana.app/v0alpha1/namespaces/default/playlists/rack-display"),
           ("GET", "/d/abc/resources"), ("GET", "/api/user/stars"), ("GET", "/api/user/preferences"),
           ("GET", "/api/datasources/uid/vm/health"),
           ("POST", "/api/ds/query"), ("POST", "/apis/query.grafana.app/v0alpha1/namespaces/default/query"),
           ("POST", "/apis/datasource.grafana.app/v0alpha1/namespaces/default/query"),
           ("POST", "/api/datasources/uid/vm/resources/api/v1/labels"),
           ("GET", "/api/datasources/uid/vm/resources/api/v1/labels"),
           ("POST", "/api/datasources/uid/vm/resources/api/v1/label/job/values"),
           ("GET", "/api/datasources/uid/vm/resources/api/v1/query_range"),
           ("GET", "/api/datasources/uid/vm/resources/api/v1/status/buildinfo"),
           ("POST", "/apis/prometheus.datasource.grafana.app/v0alpha1/namespaces/default/datasources/vm/resources/api/v1/series"),
           ("GET", "/apis/loki.datasource.grafana.app/v0alpha1/namespaces/default/datasources/loki/resources/labels"),
           ("POST", "/api/datasources/uid/loki/resources/index/stats"), ("GET", "/api/datasources/uid/loki/resources/detected_labels"),
           ("POST", "/api/frontend-metrics")]
DENIED = [("POST", "/api/dashboards/db"), ("DELETE", "/api/dashboards/uid/abc"), ("PUT", "/api/user"),
          ("PUT", "/api/user/preferences"), ("PATCH", "/api/user/preferences"), ("GET", "/profile"),
          ("GET", "/profile/password"), ("GET", "/PROFILE"), ("POST", "/api/snapshots"), ("GET", "/api/snapshots/abc"),
          ("POST", "/api/dashboards/import"), ("GET", "/dashboard/import"), ("POST", "/api/user/stars/dashboard/uid/abc"),
          ("DELETE", "/api/user/stars/dashboard/uid/abc"), ("POST", "/api/serviceaccounts"), ("GET", "/api/serviceaccounts/search"),
          ("POST", "/api/datasources/uid/vm/resources/api/v1/admin/tsdb/delete_series"),
          ("GET", "/api/datasources/uid/vm/resources/api/v1/admin/tsdb/snapshot"), ("POST", "/api/ds/query/other"),
          ("PATCH", "/api/playlists/rack-display"), ("POST", "/api/live/publish"), ("PUT", "/api/frontend-metrics"),
          ("POST", "/api/datasources/uid/vm/resources/api/v1/import"), ("OPTIONS", "/api/ds/query"),
          # The data sources' pass-through, whatever the method and the case: it forwards any path, and VictoriaMetrics
          # answers state-changing GETs.
          ("GET", "/api/datasources/proxy/uid/vm/snapshot/create"), ("GET", "/api/datasources/proxy/1/snapshot/delete_all"),
          ("GET", "/api/datasources/proxy/uid/vm/api/v1/query"), ("GET", "/API/DataSources/Proxy/uid/vm/snapshot/create"),
          ("HEAD", "/api/datasources/proxy/uid/vm/internal/force_merge"), ("GET", "/api/datasources/proxy"),
          ("GET", "/apis/prometheus.datasource.grafana.app/v0alpha1/namespaces/default/datasources/vm/proxy/snapshot/create"),
          ("GET", "/apis/datasource.grafana.app/v0alpha1/namespaces/default/datasources/vm/proxy/snapshot/create"),
          ("POST", "/apis/datasource.grafana.app/v0alpha1/namespaces/default/datasources/vm/proxy/api/v1/query"),
          # An app plugin's routes, with its credentials: the kiosk never needs one.
          ("GET", "/api/plugin-proxy/grafana-app/route"), ("POST", "/api/plugin-proxy/grafana-app/route"),
          ("GET", "/API/Plugin-Proxy/x"), ("DELETE", "/api/plugin-proxy")] + [
          # Every other resource endpoint of a data source, by uid, by id or through /apis.
          (method, f"{prefix}/{path}") for prefix in RESOURCES + ["/api/datasources/5/resources"]
          for method, path in (("GET", "snapshot/create"), ("GET", "snapshot/delete_all"), ("GET", "internal/force_merge"),
                               ("GET", "api/v1/export"), ("HEAD", "api/v1/labels"), ("GET", "api/v1/labels/extra"),
                               ("GET", "api/v1/status/tsdb"), ("PUT", "api/v1/labels"), ("GET", ""))]
BACK = [("GET", "/logout", "logout"), ("POST", "/logout", "logout"), ("GET", "/LOGOUT", "logout"), ("GET", "/login", "login"),
        ("POST", "/login", "login"), ("GET", "/login/generic_oauth", "login")]
BAD_PATHS = ["/api/datasources/uid/vm/resources/api%2Fv1/labels", "/api/%2e%2e/datasources/proxy/1/x", "/%2E%2E/x",
             "/api/x/../datasources/proxy/1/snapshot/create", "//api/ds/query", "/api/ds//query", "/./api/ds/query",
             "/d/abc/%2f?kiosk"]
GOOD_PATHS = ["/playlists/play/rack-display?kiosk", "/api/ds/query?ds_type=prometheus", "/d/abc/slug?from=now-6h&a=b//c%2F..",
              "/api/datasources/uid/vm/resources/api/v1/label/__name__/values?match%5B%5D=up", "/public/build/app.js",
              "/.well-known/x", "/d/abc/x.y"]


def check_proxy(files):
    proxy = files["kiosk-proxy.conf"]
    assert re.findall(r"^\s*listen\s+([^;]+);", proxy, re.M) == ["127.0.0.1:8099"]
    for line in ("set $kiosk_upstream https://grafana.doku-lab.net;", "proxy_ssl_verify on;", "proxy_ssl_server_name on;",
                 "proxy_ssl_name grafana.doku-lab.net;", "proxy_ssl_trusted_certificate /etc/ssl/certs/ca-certificates.crt;",
                 "proxy_set_header Host grafana.doku-lab.net;", "proxy_redirect https://grafana.doku-lab.net/ /;",
                 "error_page 502 503 504 @kiosk_retry;", "proxy_set_header Cookie \"\";",
                 "proxy_set_header X-Kiosk-Check \"\";"):
        assert line in proxy, line
    assert "proxy_ssl_verify off" not in proxy and "http://grafana" not in proxy
    retry = re.search(r"return 503 '([^']*)';", proxy).group(1)
    assert '<meta http-equiv="refresh" content="15">' in retry and "\n" not in retry
    # The probe is not the browser: requests marked X-Kiosk-Check are not written to the activity log.
    source, entries, default = nginx_map(proxy, "kiosk_log")
    assert source == "$http_x_kiosk_check" and map_value(entries, default, "") == "1" and map_value(entries, default, "1") == "0"
    assert re.findall(r"^\s*access_log (.*);$", proxy, re.M) == ["/run/kiosk-proxy/activity.log kiosk_activity if=$kiosk_log"]
    # What the token may be used for: the rendered map, evaluated as nginx does, and applied to the proxied location.
    source, entries, default = nginx_map(proxy, "kiosk_denied")
    assert source == "$request_method:$uri" and default == "1"
    for method, path in ALLOWED:
        assert map_value(entries, default, f"{method}:{path}") == "0", (method, path)
    for method, path in DENIED:
        assert map_value(entries, default, f"{method}:{path}") == "1", (method, path)
    for method, path, value in BACK:
        assert map_value(entries, default, f"{method}:{path}") == value, (method, path)
    # The raw path: the rules read the normalized one, nginx forwards the raw one.
    source, entries, default = nginx_map(proxy, "kiosk_bad_path")
    assert source == "$request_uri" and default == "0"
    for path in BAD_PATHS:
        assert map_value(entries, default, path) == "1", path
    for path in GOOD_PATHS:
        assert map_value(entries, default, path) == "0", path
    location = proxy[proxy.index("location / {"):proxy.index("location @kiosk_back")]
    order = [location.index(text) for text in ("if ($kiosk_bad_path) {\n            return 400;",
                                               "if ($kiosk_denied = logout) {\n            return 302 ",
                                               "if ($kiosk_denied = login) {\n            return 418;",
                                               "if ($kiosk_denied) {\n            return 403;", "proxy_pass")]
    assert order == sorted(order), order
    assert 'return 302 "http://127.0.0.1:8099/playlists/play/rack-display?kiosk";' in location
    assert "error_page 418 = @kiosk_back;" in location
    back = re.search(r"location @kiosk_back \{\n(.*?)\n    \}", proxy, re.S).group(1)
    page = re.search(r"return 403 '([^']*)';", back).group(1)
    assert "default_type text/html;" in back and "\n" not in page
    assert '<meta http-equiv="refresh" content="15;url=http://127.0.0.1:8099/playlists/play/rack-display?kiosk">' in page
    # '$' in the display's path stays literal in nginx's strings (a variable otherwise), through the geo value '$'.
    assert re.search(r'geo \$kiosk_dollar \{\n    default "\$";\n\}', proxy)
    dollar = render(["kiosk-proxy.conf"], {"kiosk_grafana_path": "/d/abc?var-a=$b&kiosk"})["kiosk-proxy.conf"]
    assert 'return 302 "http://127.0.0.1:8099/d/abc?var-a=${kiosk_dollar}b&kiosk";' in dollar
    assert "content=\"15;url=http://127.0.0.1:8099/d/abc?var-a=${kiosk_dollar}b&amp;kiosk\"" in dollar
    assert "=$b" not in dollar
    print("PASS: the proxy listens on 127.0.0.1 only, goes to Grafana over HTTPS with the certificate verified, answers "
          f"503 with a page that loads again; {len(ALLOWED)} reads and queries of the dashboards pass, {len(DENIED)} "
          "writes, imports, snapshots, profile, pass-through and resource calls get 403; sign-out and sign-in lead back "
          f"to the display; {len(BAD_PATHS)} raw paths that differ from their normalized form get 400; '$' in the path "
          "stays literal; the probe stays out of the activity log")


class Guest:
    """A fake guest for files/kiosk-check.sh: stub systemctl, curl, wlr-randr, setpriv and ddcutil on PATH. The curl
    stub writes a request to the proxy into the activity log as the rendered site does: unless it carries the probe's
    header (or, for the control, always)."""

    STUBS = {
        "systemctl": 'echo "systemctl $*" >> "$G/calls"\n'
                     'case "$*" in "show -P ActiveState "*) cat "$G/active";; "show -P ActiveEnterTimestampMonotonic "*) cat "$G/entered";; esac',
        "curl": 'echo "curl $*" >> "$G/calls"\n'
                'case "$*" in *127.0.0.1:8099*) case "$*" in *"X-Kiosk-Check: 1"*) [ -e "$G/log_probe" ] && echo "1 200" >> "$G/activity.log";; '
                '*) echo "1 200" >> "$G/activity.log";; esac;; esac\n'
                'case "$*" in *api/health*) exit "$(cat "$G/health_rc")";; *) exit "$(cat "$G/signed_rc")";; esac',
        "wlr-randr": 'echo "wlr-randr $* WAYLAND_DISPLAY=$WAYLAND_DISPLAY" >> "$G/calls"\n'
                     '[ -e "$G/hang" ] && exec sleep 30\n'
                     'if [ $# -eq 0 ]; then printf "HDMI-A-1 \\"Display\\"\\n  Enabled: %s\\n" "$(cat "$G/enabled")"; exit 0; fi\n'
                     'case "$3" in --off) echo no > "$G/enabled";; --on) echo yes > "$G/enabled";; esac',
        "setpriv": 'echo "setpriv $*" >> "$G/calls"\nwhile [ "$1" != env ]; do shift; done\nexec "$@"',
        "ddcutil": 'echo "ddcutil $*" >> "$G/calls"\nexit "$(cat "$G/ddc_rc")"',
        "nft": 'echo "nft $*" >> "$G/calls"\nexit "$(cat "$G/egress_rc")"',
        # The account's ids, whoever runs the tests: validation CI runs them as root in its container, and the check
        # rightly refuses root as the kiosk user (run 1091 and the seven before it failed on that, 2026-12-12/13).
        "id": 'case "${@: -1}" in root) echo 0 ;; no-such-user-kiosk) exit 1 ;; *) echo 1000 ;; esac',
    }

    def __init__(self, env_file):
        # A short directory: the Wayland socket's path must fit AF_UNIX's 108 bytes, which a long TMPDIR (the merge
        # gate's run directory) exceeds.
        self.dir = Path(tempfile.mkdtemp(prefix="k", dir="/tmp" if os.access("/tmp", os.W_OK) else None))
        (self.dir / "bin").mkdir()
        for name, body in self.STUBS.items():
            path = self.dir / "bin" / name
            path.write_text("#!/bin/bash\n" + body + "\n")
            path.chmod(0o755)
        for d in ("state", "run", "metrics", "xdg", "drm/card0-HDMI-A-1", "drm/card0-Virtual-1"):
            (self.dir / d).mkdir(parents=True)
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.bind(str(self.dir / "xdg/wayland-0"))
        self.env = dict(line.split("=", 1) for line in env_file.splitlines() if line and not line.startswith("#"))
        self.env.update(KIOSK_USER="kiosk",  # resolved by the `id` stub, not by the machine the tests run on
                        KIOSK_STATE=str(self.dir / "state"), KIOSK_RUN=str(self.dir / "run"), KIOSK_DRM=str(self.dir / "drm"),
                        KIOSK_UPTIME=str(self.dir / "uptime"), KIOSK_XDG_RUNTIME=str(self.dir / "xdg"),
                        KIOSK_ACTIVITY_LOG=str(self.dir / "activity.log"), KIOSK_METRICS=str(self.dir / "metrics/kiosk.prom"),
                        KIOSK_INPUT_STAMP=str(self.dir / "input-last"))
        self.set(active="active", entered=str(9_000 * 10**6), health_rc="0", signed_rc="0", enabled="yes", ddc_rc="0",
                 egress_rc="0")
        self.uptime(10_000)  # the unit has run 1000 s
        self.connect(HDMI=True, Virtual=False)
        (self.dir / "activity.log").write_text("")

    def set(self, **values):
        for key, value in values.items():
            (self.dir / key).write_text(value + "\n")

    def rm(self, key):
        (self.dir / key).unlink()

    def uptime(self, seconds):
        (self.dir / "uptime").write_text(f"{seconds}.00 0\n")

    def connect(self, HDMI, Virtual):
        (self.dir / "drm/card0-HDMI-A-1/status").write_text("connected\n" if HDMI else "disconnected\n")
        (self.dir / "drm/card0-Virtual-1/status").write_text("connected\n" if Virtual else "disconnected\n")

    def browser_asks(self):
        with open(self.dir / "activity.log", "a") as log:
            log.write("1765000000.000 200\n")

    def run(self, toronto, expect=0, **env):
        """One pass at the given America/Toronto time ("YYYY-MM-DD HH:MM"); returns (calls, metrics)."""
        (self.dir / "calls").write_text("")
        now = epoch(toronto)
        result = subprocess.run(["bash", str(ROLE / "files/kiosk-check.sh")], capture_output=True, text=True,
                                env={"PATH": f"{self.dir / 'bin'}:/usr/bin:/bin", "G": str(self.dir), "TMPDIR": os.environ["TMPDIR"],
                                     **self.env, "KIOSK_NOW": str(now), **env})
        assert result.returncode == expect, result.stdout + result.stderr
        if expect:
            return result.stdout + result.stderr, {}
        metrics = {}
        for line in (self.dir / "metrics/kiosk.prom").read_text().splitlines():
            if not line.startswith("#"):
                name, value = line.rsplit(" ", 1)
                metrics[name] = float(value)
        assert stat.S_IMODE((self.dir / "metrics/kiosk.prom").stat().st_mode) == 0o644
        return (self.dir / "calls").read_text().splitlines(), metrics


def epoch(toronto):
    return int(datetime.strptime(toronto, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp())


def restarts(calls):
    return [c for c in calls if c.startswith("systemctl restart")]


def at(minute):
    return f"2026-12-10 12:{minute:02d}" if minute < 60 else f"2026-12-10 13:{minute - 60:02d}"


def check_supervision(files):
    env = files["kiosk-check.env"]
    assert DEFAULTS["kiosk_display_hours_enabled"] is False and "KIOSK_HOURS_ENABLED=false" in env.splitlines()
    assert DEFAULTS["kiosk_display_timezone"] == "America/Toronto" and DEFAULTS["kiosk_brightness_percent"] == 40
    assert "KIOSK_ON=0700" in env and "KIOSK_OFF=2300" in env and "KIOSK_BRIGHTNESS=40" in env
    assert DEFAULTS["kiosk_brightness_method"] == "none" and "KIOSK_BRIGHTNESS_METHOD=none" in env, "no write to the monitor by default"
    assert "KIOSK_TOUCH_RESET_SECONDS=600" in env and "KIOSK_INPUT_STAMP=/run/kiosk-input/last" in env
    assert subprocess.run(["bash", "-n", str(ROLE / "files/kiosk-check.sh")]).returncode == 0
    ddc = {"KIOSK_BRIGHTNESS_METHOD": "ddcci"}

    # The defaults at 03:00: no schedule, no brightness, the outputs stay as they are, everything reported.
    guest = Guest(env)
    guest.browser_asks()
    calls, m = guest.run("2026-12-10 03:00")
    assert not restarts(calls) and not any("--off" in c or "--on" in c for c in calls), calls
    assert not any(c.startswith("ddcutil") for c in calls) and m["kiosk_brightness_applied"] == 0
    assert m["kiosk_display_hours_enabled"] == 0 and m["kiosk_display_scheduled_on"] == 1 and m["kiosk_held"] == 0
    assert m['kiosk_display_connected{connector="HDMI-A-1"}'] == 1 and m['kiosk_display_connected{connector="Virtual-1"}'] == 0
    assert m['kiosk_output_enabled{connector="HDMI-A-1"}'] == 1
    assert m["kiosk_grafana_reachable"] == 1 and m["kiosk_grafana_signed_in"] == 1
    assert m["kiosk_check_timestamp_seconds"] == m["kiosk_browser_last_request_timestamp_seconds"]
    assert (guest.dir / "activity.log").read_text() == "", "the activity log is emptied after each pass"
    assert any(c.startswith("curl ") and "https://grafana.doku-lab.net/api/health" in c for c in calls)
    probes = [c for c in calls if c.startswith("curl ") and "http://127.0.0.1:8099/api/search?limit=1" in c]
    assert len(probes) == 1 and f"-H {PROBE_HEADER}" in probes[0], "the probe through the proxy carries its mark"
    assert not any("-k" in c.split() or "--insecure" in c for c in calls if c.startswith("curl "))
    assert any("WAYLAND_DISPLAY=wayland-0" in c for c in calls if c.startswith("wlr-randr"))
    assert all(name.startswith("kiosk_") for name in m) and len({n.split("{")[0] for n in m}) == 12
    assert {k for k in m if k.startswith("kiosk_recoveries_total")} == {
        f'kiosk_recoveries_total{{reason="{r}"}}' for r in ("failed", "inactive", "stall", "reconnect", "touch", "compositor", "egress")}
    assert "nft list table inet kiosk_egress" in calls and m["kiosk_egress_loaded"] == 1
    # Brightness when enabled: once per boot, again after a reconnect.
    calls, m = guest.run("2026-12-10 03:01", **ddc)
    assert "ddcutil --noverify setvcp 10 40" in calls and m["kiosk_brightness_applied"] == 1
    calls, m = guest.run("2026-12-10 03:02", **ddc)
    assert not any(c.startswith("ddcutil") for c in calls), "the brightness once per boot, not every minute"

    # Display hours on: off at 03:00 (and no stall restart while off), on again at 07:00.
    guest = Guest(env)
    guest.env.update(KIOSK_HOURS_ENABLED="true")
    calls, m = guest.run("2026-12-10 03:00")
    assert "wlr-randr --output HDMI-A-1 --off WAYLAND_DISPLAY=wayland-0" in calls and not restarts(calls), calls
    assert any(c.startswith("setpriv --reuid=") for c in calls), "wlr-randr runs as the kiosk user"
    assert m["kiosk_display_scheduled_on"] == 0 and m['kiosk_output_enabled{connector="HDMI-A-1"}'] == 0
    calls, m = guest.run("2026-12-10 03:30")
    assert not any("--off" in c for c in calls) and not restarts(calls), "no change, no call; no stall while off"
    guest.browser_asks()
    calls, m = guest.run("2026-12-10 07:00")
    assert "wlr-randr --output HDMI-A-1 --on WAYLAND_DISPLAY=wayland-0" in calls and m["kiosk_display_scheduled_on"] == 1
    guest = Guest(env)
    guest.env.update(KIOSK_HOURS_ENABLED="true", KIOSK_ON="2200", KIOSK_OFF="0600")
    for when, on in (("2026-12-10 23:00", 1), ("2026-12-11 05:59", 1), ("2026-12-11 06:00", 0), ("2026-12-11 21:59", 0)):
        guest.browser_asks()
        assert guest.run(when)[1]["kiosk_display_scheduled_on"] == on, when

    # The blocker of round 2: a page that asks nothing is restarted after the stall period although every pass probes
    # the proxy. Started 100 s before 12:00; one pass a minute; the period is 900 s: restarted at 12:14, not before.
    # The control: were the probe logged as the browser's, the page would never be restarted.
    for control in (False, True):
        guest = Guest(env)
        guest.env.update(KIOSK_STALL_SECONDS="900")
        guest.set(entered=str(9_900 * 10**6))
        if control:
            guest.set(log_probe="1")
        restarted = []
        for minute in range(17):
            guest.uptime(10_000 + 60 * minute)
            calls, m = guest.run(at(minute))
            if restarts(calls):
                restarted.append(minute)
                break
        assert restarted == ([] if control else [14]), (control, restarted)
    assert m['kiosk_recoveries_total{reason="stall"}'] == 0  # the control's last pass
    # After the restart the page gets the period again; a younger unit is left alone.
    guest = Guest(env)
    guest.env.update(KIOSK_STALL_SECONDS="900")
    calls, m = guest.run(at(0))
    assert "systemctl restart --no-block kiosk.service" in calls and m['kiosk_recoveries_total{reason="stall"}'] == 1
    assert not restarts(guest.run(at(1))[0]), "a restarted page gets the whole period again"
    guest.uptime(950)
    guest.set(entered=str(100 * 10**6))
    assert not restarts(guest.run(at(30))[0])

    # A failed unit is started again with a back-off: 12:00, then 12:02, then 12:06; not at every pass.
    guest = Guest(env)
    guest.set(active="failed")
    started = []
    for minute in range(8):
        calls, m = guest.run(at(minute))
        if restarts(calls):
            assert "systemctl reset-failed kiosk.service" in calls
            started.append(minute)
    assert started == [0, 2, 6], started
    assert m['kiosk_recoveries_total{reason="failed"}'] == 3 and not any(c.startswith("wlr-randr") for c in calls)
    assert (Path(guest.env["KIOSK_STATE"]) / "backoff_delay").read_text().strip() == "480", "kept across boots"
    (Path(guest.env["KIOSK_STATE"]) / "backoff_delay").write_text("3000\n")
    guest.run(at(30))
    assert (Path(guest.env["KIOSK_STATE"]) / "backoff_delay").read_text().strip() == "3600", "an hour at most"
    guest.set(active="active")  # running 1000 s: recovered, the back-off starts again
    guest.browser_asks()
    guest.run(at(59))
    assert not (Path(guest.env["KIOSK_STATE"]) / "backoff_delay").exists()
    # An inactive unit (nginx stopped it, a condition failed) too; nothing when an operator holds the kiosk.
    guest = Guest(env)
    guest.set(active="inactive")
    calls, m = guest.run(at(0))
    assert "systemctl restart --no-block kiosk.service" in calls and m['kiosk_recoveries_total{reason="inactive"}'] == 1
    guest = Guest(env)
    guest.set(active="inactive")
    (guest.dir / "run/hold").write_text("")
    calls, m = guest.run(at(0))
    assert not restarts(calls) and m["kiosk_held"] == 1 and m['kiosk_recoveries_total{reason="inactive"}'] == 0

    # A reconnected display restarts the unit and sets the brightness again (when enabled).
    guest = Guest(env)
    guest.env.update(ddc)
    guest.browser_asks()
    guest.connect(HDMI=False, Virtual=False)
    calls, m = guest.run(at(0))
    assert m['kiosk_display_connected{connector="HDMI-A-1"}'] == 0 and not any(c.startswith("ddcutil") for c in calls)
    guest.connect(HDMI=True, Virtual=False)
    guest.browser_asks()
    calls, m = guest.run(at(1))
    assert "systemctl restart --no-block kiosk.service" in calls and m['kiosk_recoveries_total{reason="reconnect"}'] == 1
    assert "ddcutil --noverify setvcp 10 40" in calls
    assert (Path(guest.env["KIOSK_STATE"]) / "recoveries_reconnect").read_text().strip() == "1", "counters survive a boot"

    # A touch left alone for 10 minutes restarts the browser (a tab or a menu opened by hand), once.
    guest = Guest(env)
    stamp = Path(guest.env["KIOSK_INPUT_STAMP"])
    stamp.write_text("")
    for ago, expected in ((300, False), (2_000, False), (700, True)):  # too recent; before the unit's start; due
        os.utime(stamp, (epoch(at(0)) - ago, epoch(at(0)) - ago))
        guest.browser_asks()
        calls, m = guest.run(at(0))
        assert bool(restarts(calls)) == expected, (ago, calls)
    assert m['kiosk_recoveries_total{reason="touch"}'] == 1
    guest.set(entered=str(10_000 * 10**6))  # restarted at 12:00: the touch is older than the new session
    guest.uptime(10_060)
    guest.browser_asks()
    assert not restarts(guest.run(at(1))[0])
    guest = Guest(env)  # a touch that is due, with the reset turned off
    Path(guest.env["KIOSK_INPUT_STAMP"]).write_text("")
    os.utime(guest.env["KIOSK_INPUT_STAMP"], (epoch(at(0)) - 700, epoch(at(0)) - 700))
    guest.browser_asks()
    assert not restarts(guest.run(at(0), KIOSK_TOUCH_RESET_SECONDS="0")[0])

    # A compositor that does not answer within 10 s is restarted, under the back-off: the next pass that finds it
    # hanging again waits, and so does a failed unit after it; 2 minutes after the first, it is restarted again.
    guest = Guest(env)
    guest.browser_asks()
    guest.set(hang="1")
    began = time.monotonic()
    calls, m = guest.run(at(0))
    assert 9 <= time.monotonic() - began < 30 and m['kiosk_recoveries_total{reason="compositor"}'] == 1, calls
    guest.set(entered=str(10_000 * 10**6))  # restarted at 12:00
    guest.uptime(10_060)
    guest.browser_asks()
    calls, m = guest.run(at(1))
    assert not restarts(calls) and m['kiosk_recoveries_total{reason="compositor"}'] == 1, "two hung passes, one restart"
    guest.set(active="failed")
    guest.rm("hang")
    guest.uptime(10_090)
    calls, m = guest.run(at(1))
    assert not restarts(calls), "the back-off is shared"
    guest.uptime(10_120)
    calls, m = guest.run(at(2))
    assert restarts(calls) and m['kiosk_recoveries_total{reason="failed"}'] == 1

    # The egress rule's table gone (nftables.service started since): its unit and the kiosk restarted in one
    # transaction, under the back-off; reported; not when an operator holds the kiosk.
    guest = Guest(env)
    guest.browser_asks()
    guest.set(egress_rc="1")
    calls, m = guest.run(at(0))
    assert "systemctl restart --no-block kiosk-egress.service kiosk.service" in calls, calls
    assert "systemctl reset-failed kiosk.service kiosk-egress.service" in calls
    assert m["kiosk_egress_loaded"] == 0 and m['kiosk_recoveries_total{reason="egress"}'] == 1
    guest.set(entered=str(10_000 * 10**6))  # the kiosk restarted with it
    guest.uptime(10_060)
    guest.browser_asks()
    calls, m = guest.run(at(1))
    assert not restarts(calls) and m["kiosk_egress_loaded"] == 0, "the rule does not load: the back-off waits"
    guest.uptime(10_120)
    guest.browser_asks()
    assert "systemctl restart --no-block kiosk-egress.service kiosk.service" in guest.run(at(2))[0]
    guest.set(egress_rc="0")
    guest.browser_asks()
    assert guest.run(at(3))[1]["kiosk_egress_loaded"] == 1
    guest = Guest(env)
    guest.set(egress_rc="1", active="inactive")  # the kiosk stopped too: started again with the rule
    assert "systemctl restart --no-block kiosk-egress.service kiosk.service" in guest.run(at(0))[0]
    guest = Guest(env)
    guest.set(egress_rc="1")
    (guest.dir / "run/hold").write_text("")
    guest.browser_asks()
    calls, m = guest.run(at(0))
    assert not restarts(calls) and m["kiosk_egress_loaded"] == 0 and m["kiosk_held"] == 1

    # Grafana down, the token refused, no DDC/CI: reported, nothing fails; the named connector is reported even when
    # the guest has none of that name; no unprivileged user, no pass.
    guest = Guest(env)
    guest.set(health_rc="7", signed_rc="22", ddc_rc="1")
    guest.env.update(KIOSK_CONNECTOR="Virtual-1", **ddc)
    guest.browser_asks()
    calls, m = guest.run(at(0))
    assert m["kiosk_grafana_reachable"] == 0 and m["kiosk_grafana_signed_in"] == 0 and m["kiosk_brightness_applied"] == 0
    assert [k for k in m if k.startswith("kiosk_display_connected")] == ['kiosk_display_connected{connector="Virtual-1"}']
    guest.browser_asks()
    calls, m = guest.run(at(1), KIOSK_CONNECTOR="DP-1")
    assert [k for k in m if k.startswith("kiosk_display_connected")] == ['kiosk_display_connected{connector="DP-1"}']
    assert m['kiosk_display_connected{connector="DP-1"}'] == 0
    output, _ = guest.run(at(2), expect=1, KIOSK_USER="no-such-user-kiosk")
    assert "no unprivileged user" in output
    output, _ = guest.run(at(3), expect=1, KIOSK_USER="root")
    print("PASS: kiosk-check: no schedule and no brightness by default; outputs off and on by the hours, across midnight, "
          "as the kiosk user; a stalled page restarted at the period although each pass probes the proxy (never, were "
          "the probe logged); failed and inactive units, a silent compositor and a missing egress rule recovered under "
          "one back-off (2, 4 ... 60 minutes), not when held; reconnect and touch restart the kiosk; the named connector "
          "reported when missing")


def check_input_watch():
    """The watcher on a FIFO standing for an event device: an event sets the stamp; the device going away does not
    stop it."""
    work = Path(tempfile.mkdtemp())
    device, stamp = work / "event0", work / "last"
    os.mkfifo(device)
    writer = os.open(device, os.O_RDWR | os.O_NONBLOCK)  # a writer from the start: the watcher's open never blocks
    watcher = subprocess.Popen([sys.executable, str(ROLE / "files/kiosk-input-watch.py")],
                               env={**os.environ, "KIOSK_INPUT_GLOB": str(work / "event*"), "KIOSK_INPUT_STAMP": str(stamp),
                                    "KIOSK_INPUT_RESCAN": "0.2"})
    try:
        time.sleep(1)
        assert not stamp.exists(), "no input, no stamp"
        os.write(writer, b"\0" * 24)
        deadline = time.monotonic() + 10
        while not stamp.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert stamp.exists() and stamp.read_text() == "", "the stamp holds nothing but its time"
        os.close(writer)
        time.sleep(1)
        assert watcher.poll() is None, "an unplugged device does not stop the watcher"
    finally:
        watcher.terminate()
        watcher.wait(timeout=10)
    print("PASS: kiosk-input-watch stamps the time of an input and outlives an unplugged device")


def check_alerts():
    obs = load("observability_checks", ROOT / "tests/observability.py")
    rules = {r["alert"]: r for g in yaml.safe_load((ROOT / "services/observability/alerts.yml").read_text())["groups"]
             if g["name"] == "kiosk" for r in g["rules"]}
    assert set(rules) == {"KioskNotRunning", "KioskDisplayDisconnected", "KioskGrafanaUnreachable", "KioskGrafanaRefused",
                          "KioskRestartingOften", "KioskSupervisionStale", "KioskEgressMissing"}, sorted(rules)
    assert {n for n, r in rules.items() if r["labels"]["severity"] == "critical"} == {"KioskNotRunning", "KioskDisplayDisconnected"}
    for rule in rules.values():
        obs.PromQL(rule["expr"])
        assert obs.balanced(rule["expr"]) and rule["annotations"]["summary"]
        assert "visible" not in rule["annotations"]["summary"]
    start, now = obs.hm("10:00"), obs.hm("12:00")
    host = {"instance": "kiosk-01"}

    def s(metric, value, **labels):
        return obs.series_of(start, now, {"__name__": metric, **host, **labels}, value, step=60)

    state = lambda v: s("node_systemd_unit_state", v, name="kiosk.service", state="active")  # noqa: E731
    assert obs.firing(rules["KioskNotRunning"], [state(0.0)], now) and not obs.firing(rules["KioskNotRunning"], [state(1.0)], now)
    display, check = rules["KioskDisplayDisconnected"], s("kiosk_check_timestamp_seconds", lambda t: float(t))
    assert obs.firing(display, [check, s("kiosk_display_connected", 0.0, connector="HDMI-A-1"), s("kiosk_display_connected", 0.0, connector="DP-1")], now)
    assert not obs.firing(display, [check, s("kiosk_display_connected", 1.0, connector="HDMI-A-1"), s("kiosk_display_connected", 0.0, connector="DP-1")], now)
    assert obs.firing(display, [check], now), "a guest that reports with no connector at all"
    assert not obs.firing(display, [], now), "the VM down is HostSilent's, not the display's"
    reach, signed = rules["KioskGrafanaUnreachable"], rules["KioskGrafanaRefused"]
    assert obs.firing(signed, [s("kiosk_grafana_reachable", 1.0), s("kiosk_grafana_signed_in", 0.0)], now)
    down = [s("kiosk_grafana_reachable", 0.0), s("kiosk_grafana_signed_in", 0.0)]
    assert obs.firing(reach, down, now) and not obs.firing(signed, down, now), "Grafana down is not a refused token"
    often = rules["KioskRestartingOften"]
    systemd_restarts = s("node_systemd_service_restart_total", lambda t: float((t - start) // 600), name="kiosk.service")
    other = s("node_systemd_service_restart_total", lambda t: float((t - start) // 60), name="nginx.service")
    checks = s("kiosk_recoveries_total", lambda t: float((t - start) // 1800), reason="stall")
    assert obs.firing(often, [systemd_restarts, checks, other], now), "6 + 2 restarts of the kiosk in an hour"
    assert not obs.firing(often, [checks, other], now), "nginx's restarts are not the kiosk's"
    stale = rules["KioskSupervisionStale"]
    assert obs.firing(stale, [s("kiosk_check_timestamp_seconds", float(obs.hm("10:30")))], now)
    assert not obs.firing(stale, [check], now)
    egress = rules["KioskEgressMissing"]
    assert obs.firing(egress, [check, s("kiosk_egress_loaded", 0.0)], now)
    assert not obs.firing(egress, [check, s("kiosk_egress_loaded", 1.0)], now)
    assert not obs.firing(egress, [check, s("kiosk_egress_loaded", lambda t: 0.0 if t >= now - 120 else 1.0)], now), "5 minutes"
    print("PASS: the kiosk's alerts: not running and no display (or no connector at all on a reporting guest) wake "
          "someone; Grafana unreachable, the token refused, frequent restarts, a stale supervision and a missing egress "
          "rule warn; each fires on "
          "its own case only")


def check_playbook():
    play = yaml.safe_load(PLAYBOOK.read_text())[0]
    assert play["hosts"] == "kiosk" and play["become"] is True
    assert play["roles"] == ["doku.infra.headless_baseline", "doku.infra.internal_resolvers", "kiosk", "alloy_agent"]
    assert play["vars"]["alloy_agent_textfile_directory"] == DEFAULTS["kiosk_metrics_directory"]
    assert play["vars"]["alloy_agent_systemd_units"] == ["kiosk.service", "nginx.service", "kiosk-egress.service", "kiosk-input-watch.service"]
    alloy = yaml.safe_load((ROOT / "ansible/roles/alloy_agent/defaults/main.yml").read_text())
    assert {"alloy_agent_textfile_directory", "alloy_agent_systemd_units"} <= set(alloy)
    assert "kiosk_display_hours_enabled" not in json.dumps(play), "the schedule stays off unless the inventory says so"
    result = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "--syntax-check", "-i", str(ROOT / "ansible/inventories/homelab.yml"),
                             str(PLAYBOOK)], capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "\nkiosk-role-check:\n" in MAKEFILE and "tests/kiosk.py" in MAKEFILE
    print("PASS: the playbook for the group kiosk with the Alloy agent's textfile directory and units, syntax checked; "
          "make kiosk-configure needs KIOSK_CONFIGURE_APPROVED=yes")


def main():
    files = render()
    check_units(files)
    check_browser(files)
    check_egress_and_kernel(files)
    check_token(files)
    check_proxy(files)
    check_supervision(files)
    check_input_watch()
    check_alerts()
    check_playbook()


if __name__ == "__main__":
    main()
