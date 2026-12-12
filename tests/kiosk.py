#!/usr/bin/env python3
"""The rack display's kiosk (work package #466; role ansible/roles/kiosk, docs/guides/rack-display-kiosk.md), offline.

Ansible renders the role's templates on this machine (ansible_connection local) and the tests read what a guest would
get; nothing reaches a guest, Grafana or the store of secrets. Checked:
- the units: Cage with Chromium as its only client, as the unprivileged user through a logind session (PAM), started
  at boot into the graphical target, restarted by systemd; the supervision's oneshot and timer;
- the browser: kiosk mode on Wayland, the loopback proxy's address only, no flag that weakens it (no --no-sandbox,
  no certificate or web security switch, no remote debugging), the role refusing one if it is added; the policies
  (only the proxy's origin, no developer tools, no downloads);
- the token: in one rendered file only (mode 0600, root), never in the unit, its command line, the environment,
  the policies, the proxy's site or its log format; every task that sees it is no_log, and a verbose run (-vvv),
  including a refused input, prints it nowhere; the playbook takes it from the controller's environment only;
- the proxy: loopback only, HTTPS to Grafana with the certificate verified, a retry page with an error status;
- the display hours off by default, and the supervision pass (files/kiosk-check.sh with stub systemctl, curl,
  wlr-randr, setpriv and ddcutil): no schedule by default, outputs off and on by the hours (across midnight too), a
  failed unit started again, a stalled page and a reconnected display restarting the unit, the brightness over
  DDC/CI, the metrics with separate names for the kiosk, Grafana and the display;
- the alerts of the group kiosk, evaluated offline (tests/observability.py's PromQL);
- the playbook (group kiosk, the Alloy agent's textfile directory and units) and the Make target's approval.
"""
import importlib.util
import json
import os
import re
import socket
import stat
import subprocess
import sys
import tempfile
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
             "kiosk-check.env", "kiosk-check.service", "kiosk-check.timer", "kiosk-proxy.tmpfiles"]
TZ = ZoneInfo("America/Toronto")


def load(name, path):
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ansible(play, extra_vars=None, verbose=False):
    """Run one play on this machine with the role's defaults and vars; returns (returncode, all output)."""
    out = Path(tempfile.mkdtemp())
    (out / "templates").symlink_to(ROLE / "templates")  # lookup('template') beside the playbook, as in the role
    variables = {**DEFAULTS, **ROLE_VARS, "kiosk_grafana_token": TOKEN, "ansible_connection": "local",
                 "ansible_python_interpreter": sys.executable, **(extra_vars or {})}
    (out / "inventory.json").write_text(json.dumps({"all": {"hosts": {"kiosk-test": {}}, "vars": variables}}))
    (out / "play.yml").write_text(yaml.safe_dump([{"hosts": "all", "gather_facts": False, **play}], sort_keys=False))
    command = [str(ROOT / ".venv/bin/ansible-playbook"), "-i", str(out / "inventory.json"), str(out / "play.yml")]
    result = subprocess.run(command + (["-vvv"] if verbose else []), capture_output=True, text=True,
                            env={**os.environ, "ANSIBLE_NOCOLOR": "1", "ANSIBLE_LOCALHOST_WARNING": "0"})
    return result.returncode, result.stdout + result.stderr, out


def render():
    """Every template of the role, as a guest gets it."""
    tasks = [{"ansible.builtin.template": {"src": str(ROLE / f"templates/{name}.j2"), "dest": "{{ playbook_dir }}/" + name}}
             for name in TEMPLATES]
    code, output, out = ansible({"tasks": tasks})
    assert code == 0, output[-3000:]
    return {name: (out / name).read_text() for name in TEMPLATES}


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


def check_units(files):
    service = unit(files["kiosk.service"])
    one = {key: value[-1] for key, value in service.items()}
    assert one["Service", "User"] == DEFAULTS["kiosk_user"] == "kiosk" and one["Service", "PAMName"] == "kiosk"
    assert one["Service", "TTYPath"] == "/dev/tty7" and one["Service", "StandardInput"] == "tty-fail"
    assert one["Service", "Restart"] == "always" and one["Install", "WantedBy"] == "graphical.target"
    assert one["Unit", "Conflicts"] == "getty@tty7.service" and one["Unit", "Requires"] == "nginx.service"
    assert ("Service", "Group") not in service and ("Service", "AmbientCapabilities") not in service
    assert service["Service", "ExecStartPost"] == ["+/usr/bin/chvt 7"], "only chvt runs privileged ('+')"
    start = one["Service", "ExecStart"]
    argv = start.split()
    assert argv[:4] == ["/usr/bin/cage", "-d", "--", "/usr/bin/chromium"], argv
    assert argv[-1] == "http://127.0.0.1:8099/playlists/play/rack-display?kiosk", argv[-1]
    for flag in ("--kiosk", "--ozone-platform=wayland", "--no-first-run", "--noerrdialogs", "--user-data-dir=/run/kiosk/profile"):
        assert flag in argv, flag
    assert argv.count("--user-data-dir=/run/kiosk/profile") == 1 and one["Service", "RuntimeDirectory"] == "kiosk"
    for forbidden in ROLE_VARS["kiosk_forbidden_flags"]:
        assert not any(a == forbidden or a.startswith(forbidden + "=") for a in argv[4:-1] if a != "--user-data-dir=/run/kiosk/profile"), forbidden
    for word in ("--no-sandbox", "--disable-setuid-sandbox", "--ignore-certificate-errors", "--remote-debugging",
                 "--disable-web-security", "--allow-running-insecure-content", "--test-type"):
        assert word not in "\n".join(files.values()), word
    assert {"--no-sandbox", "--disable-setuid-sandbox", "--ignore-certificate-errors", "--remote-debugging-port"} <= set(ROLE_VARS["kiosk_forbidden_flags"])
    pam = [line.split() for line in files["pam-kiosk"].splitlines() if line and not line.startswith("#")]
    assert ["auth", "required", "pam_deny.so"] in pam and ["session", "required", "pam_systemd.so"] in pam
    assert not any("pam_permit" in " ".join(line) for line in pam), "the session asks no authentication of anyone"
    check = {key: value[-1] for key, value in unit(files["kiosk-check.service"]).items()}
    assert check["Service", "Type"] == "oneshot" and check["Service", "ExecStart"] == "/usr/local/lib/kiosk/kiosk-check"
    assert check["Service", "EnvironmentFile"] == "/etc/default/kiosk-check"
    timer = {key: value[-1] for key, value in unit(files["kiosk-check.timer"]).items()}
    assert timer["Timer", "OnUnitActiveSec"] == "1min" and timer["Install", "WantedBy"] == "timers.target"
    assert "d /run/kiosk-proxy 0750 www-data root -" in files["kiosk-proxy.tmpfiles"]
    print("PASS: Cage with Chromium as its only client, user kiosk through a logind session on tty7, restarted by "
          "systemd, booted into; no sandbox, certificate or debugging switch; the supervision's oneshot and timer")


def check_browser(files):
    policy = json.loads(files["chromium-policy.json"])
    assert policy["URLBlocklist"] == ["*"] and policy["URLAllowlist"] == ["http://127.0.0.1:8099/*"]
    assert policy["DeveloperToolsAvailability"] == 2 and policy["DownloadRestrictions"] == 3
    assert policy["PasswordManagerEnabled"] is False and policy["BrowserSignin"] == 0
    # The role refuses a flag that weakens the browser, whatever the inventory says.
    refuse = next(t for t in TASKS if t["name"] == "Refuse a browser flag that weakens Chromium")
    for added in ("--no-sandbox", "--ignore-certificate-errors", "--remote-debugging-port=9222"):
        code, output, _ = ansible({"tasks": [refuse]}, {"kiosk_chromium_flags": DEFAULTS["kiosk_chromium_flags"] + [added]})
        assert code != 0 and "kiosk_chromium_flags holds one of" in output, (added, output[-2000:])
    code, output, _ = ansible({"tasks": [refuse]})
    assert code == 0, output[-2000:]
    print("PASS: the policies allow the proxy's origin alone, no developer tools, no downloads; the role refuses "
          "--no-sandbox, --ignore-certificate-errors and remote debugging if they are added")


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


def check_proxy(files):
    proxy = files["kiosk-proxy.conf"]
    assert re.findall(r"^\s*listen\s+([^;]+);", proxy, re.M) == ["127.0.0.1:8099"]
    for line in ("set $kiosk_upstream https://grafana.doku-lab.net;", "proxy_ssl_verify on;", "proxy_ssl_server_name on;",
                 "proxy_ssl_name grafana.doku-lab.net;", "proxy_ssl_trusted_certificate /etc/ssl/certs/ca-certificates.crt;",
                 "proxy_set_header Host grafana.doku-lab.net;", "proxy_redirect https://grafana.doku-lab.net/ /;",
                 "error_page 502 503 504 @kiosk_retry;", "proxy_set_header Cookie \"\";"):
        assert line in proxy, line
    assert "proxy_ssl_verify off" not in proxy and "http://grafana" not in proxy
    retry = re.search(r"return 503 '([^']*)';", proxy).group(1)
    assert '<meta http-equiv="refresh" content="15">' in retry and "\n" not in retry
    print("PASS: the proxy listens on 127.0.0.1 only, goes to Grafana over HTTPS with the certificate verified, and "
          "answers 503 with a page that loads again when Grafana or the network is not there")


class Guest:
    """A fake guest for files/kiosk-check.sh: stub systemctl, curl, wlr-randr, setpriv and ddcutil on PATH."""

    STUBS = {
        "systemctl": 'echo "systemctl $*" >> "$G/calls"\n'
                     'case "$*" in "show -P ActiveState "*) cat "$G/active";; "show -P ActiveEnterTimestampMonotonic "*) cat "$G/entered";; esac',
        "curl": 'echo "curl $*" >> "$G/calls"\ncase "$*" in *api/health*) exit "$(cat "$G/health_rc")";; *) exit "$(cat "$G/signed_rc")";; esac',
        "wlr-randr": 'echo "wlr-randr $* WAYLAND_DISPLAY=$WAYLAND_DISPLAY" >> "$G/calls"\n'
                     'if [ $# -eq 0 ]; then printf "HDMI-A-1 \\"Display\\"\\n  Enabled: %s\\n" "$(cat "$G/enabled")"; exit 0; fi\n'
                     'case "$3" in --off) echo no > "$G/enabled";; --on) echo yes > "$G/enabled";; esac',
        "setpriv": 'echo "setpriv $*" >> "$G/calls"\nwhile [ "$1" != env ]; do shift; done\nexec "$@"',
        "ddcutil": 'echo "ddcutil $*" >> "$G/calls"\nexit "$(cat "$G/ddc_rc")"',
    }

    def __init__(self, env_file):
        self.dir = Path(tempfile.mkdtemp())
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
        self.env.update(KIOSK_USER=os.environ.get("USER") or subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip(),
                        KIOSK_STATE=str(self.dir / "state"), KIOSK_RUN=str(self.dir / "run"), KIOSK_DRM=str(self.dir / "drm"),
                        KIOSK_UPTIME=str(self.dir / "uptime"), KIOSK_XDG_RUNTIME=str(self.dir / "xdg"),
                        KIOSK_ACTIVITY_LOG=str(self.dir / "activity.log"), KIOSK_METRICS=str(self.dir / "metrics/kiosk.prom"))
        self.set(active="active", entered=str(9_000 * 10**6), health_rc="0", signed_rc="0", enabled="yes", ddc_rc="0")
        (self.dir / "uptime").write_text("10000.00 20000.00\n")  # the unit has run 1000 s
        self.connect(HDMI=True, Virtual=False)
        (self.dir / "activity.log").write_text("")

    def set(self, **values):
        for key, value in values.items():
            (self.dir / key).write_text(value + "\n")

    def connect(self, HDMI, Virtual):
        (self.dir / "drm/card0-HDMI-A-1/status").write_text("connected\n" if HDMI else "disconnected\n")
        (self.dir / "drm/card0-Virtual-1/status").write_text("connected\n" if Virtual else "disconnected\n")

    def run(self, toronto, **env):
        """One pass at the given America/Toronto time ("YYYY-MM-DD HH:MM"); returns (calls, metrics)."""
        (self.dir / "calls").write_text("")
        now = int(datetime.strptime(toronto, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp())
        result = subprocess.run(["bash", str(ROLE / "files/kiosk-check.sh")], capture_output=True, text=True,
                                env={"PATH": f"{self.dir / 'bin'}:/usr/bin:/bin", "G": str(self.dir), "TMPDIR": os.environ["TMPDIR"],
                                     **self.env, "KIOSK_NOW": str(now), **env})
        assert result.returncode == 0, result.stdout + result.stderr
        metrics = {}
        for line in (self.dir / "metrics/kiosk.prom").read_text().splitlines():
            if not line.startswith("#"):
                name, value = line.rsplit(" ", 1)
                metrics[name] = float(value)
        assert stat.S_IMODE((self.dir / "metrics/kiosk.prom").stat().st_mode) == 0o644
        return (self.dir / "calls").read_text().splitlines(), metrics


def check_supervision(files):
    env = files["kiosk-check.env"]
    assert DEFAULTS["kiosk_display_hours_enabled"] is False and "KIOSK_HOURS_ENABLED=false" in env.splitlines()
    assert DEFAULTS["kiosk_display_timezone"] == "America/Toronto" and DEFAULTS["kiosk_brightness_percent"] == 40
    assert "KIOSK_ON=0700" in env and "KIOSK_OFF=2300" in env and "KIOSK_BRIGHTNESS=40" in env
    assert subprocess.run(["bash", "-n", str(ROLE / "files/kiosk-check.sh")]).returncode == 0
    restarts = lambda calls: [c for c in calls if c.startswith("systemctl restart")]  # noqa: E731

    # The defaults at 03:00: no schedule, the outputs stay as they are, the brightness set once, everything reported.
    guest = Guest(env)
    (guest.dir / "activity.log").write_text("1765000000.000 200\n")
    calls, m = guest.run("2026-12-10 03:00")
    assert not restarts(calls) and not any("--off" in c or "--on" in c for c in calls), calls
    assert "ddcutil --noverify setvcp 10 40" in calls and m["kiosk_brightness_applied"] == 1
    assert m["kiosk_display_hours_enabled"] == 0 and m["kiosk_display_scheduled_on"] == 1
    assert m['kiosk_display_connected{connector="HDMI-A-1"}'] == 1 and m['kiosk_display_connected{connector="Virtual-1"}'] == 0
    assert m['kiosk_output_enabled{connector="HDMI-A-1"}'] == 1
    assert m["kiosk_grafana_reachable"] == 1 and m["kiosk_grafana_signed_in"] == 1
    assert m["kiosk_check_timestamp_seconds"] == m["kiosk_browser_last_request_timestamp_seconds"]
    assert (guest.dir / "activity.log").read_text() == "", "the activity log is emptied after each pass"
    assert any(c.startswith("curl ") and "https://grafana.doku-lab.net/api/health" in c for c in calls)
    assert any(c.startswith("curl ") and "http://127.0.0.1:8099/api/search?limit=1" in c for c in calls)
    assert not any("-k" in c.split() or "--insecure" in c for c in calls if c.startswith("curl "))
    assert any("WAYLAND_DISPLAY=wayland-0" in c for c in calls if c.startswith("wlr-randr"))
    assert all(name.startswith("kiosk_") for name in m) and len({n.split("{")[0] for n in m}) == 10
    calls, m = guest.run("2026-12-10 03:01")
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
    calls, m = guest.run("2026-12-10 07:00")
    assert "wlr-randr --output HDMI-A-1 --on WAYLAND_DISPLAY=wayland-0" in calls and m["kiosk_display_scheduled_on"] == 1
    # Across midnight: on 22:00, off 06:00.
    guest = Guest(env)
    guest.env.update(KIOSK_HOURS_ENABLED="true", KIOSK_ON="2200", KIOSK_OFF="0600")
    (guest.dir / "activity.log").write_text("x\n")
    for at, on in (("2026-12-10 23:00", 1), ("2026-12-11 05:59", 1), ("2026-12-11 06:00", 0), ("2026-12-11 21:59", 0)):
        (guest.dir / "activity.log").write_text("x\n")
        assert guest.run(at)[1]["kiosk_display_scheduled_on"] == on, at

    # A page that asked nothing for the stall period while the display is meant to be on: restarted, counted.
    guest = Guest(env)
    guest.env.update(KIOSK_STALL_SECONDS="900")
    calls, m = guest.run("2026-12-10 12:00")  # the unit has run 1000 s, no request since it started
    assert "systemctl restart --no-block kiosk.service" in calls and m['kiosk_recoveries_total{reason="stall"}'] == 1
    calls, m = guest.run("2026-12-10 12:01")
    assert not restarts(calls), "a restarted page gets the whole period again"
    (guest.dir / "uptime").write_text("950.00 0\n")
    guest.set(entered=str(100 * 10**6))  # started 850 s ago: younger than the period
    calls, _ = guest.run("2026-12-10 13:00")
    assert not restarts(calls)

    # A failed unit (systemd's start limit reached) is started again; a reconnected display restarts the unit and
    # sets the brightness again.
    guest = Guest(env)
    guest.set(active="failed")
    calls, m = guest.run("2026-12-10 12:00")
    assert "systemctl reset-failed kiosk.service" in calls and "systemctl restart --no-block kiosk.service" in calls
    assert m['kiosk_recoveries_total{reason="failed"}'] == 1 and not any(c.startswith("wlr-randr") for c in calls)
    guest = Guest(env)
    (guest.dir / "activity.log").write_text("x\n")
    guest.connect(HDMI=False, Virtual=False)
    calls, m = guest.run("2026-12-10 12:00")
    assert m['kiosk_display_connected{connector="HDMI-A-1"}'] == 0 and not any(c.startswith("ddcutil") for c in calls)
    guest.connect(HDMI=True, Virtual=False)
    (guest.dir / "activity.log").write_text("x\n")
    calls, m = guest.run("2026-12-10 12:01")
    assert "systemctl restart --no-block kiosk.service" in calls and m['kiosk_recoveries_total{reason="reconnect"}'] == 1
    assert "ddcutil --noverify setvcp 10 40" in calls
    assert (Path(guest.env["KIOSK_STATE"]) / "recoveries_reconnect").read_text().strip() == "1", "counters survive a boot"

    # Grafana down, the token refused, no DDC/CI: reported, nothing fails; kiosk_connector names the one output.
    guest = Guest(env)
    guest.set(health_rc="7", signed_rc="22", ddc_rc="1")
    guest.env.update(KIOSK_CONNECTOR="Virtual-1")
    calls, m = guest.run("2026-12-10 12:00")
    assert m["kiosk_grafana_reachable"] == 0 and m["kiosk_grafana_signed_in"] == 0
    assert m["kiosk_brightness_applied"] == 0 and list(k for k in m if k.startswith("kiosk_display_connected")) == ['kiosk_display_connected{connector="Virtual-1"}']
    guest.env.update(KIOSK_BRIGHTNESS_METHOD="none")
    guest2 = Guest(env)
    guest2.env.update(KIOSK_BRIGHTNESS_METHOD="none")
    assert not any(c.startswith("ddcutil") for c in guest2.run("2026-12-10 12:00")[0])
    print("PASS: kiosk-check: no schedule by default; the outputs off and on by the hours, across midnight too, as the "
          "kiosk user; a stalled page, a failed unit and a reconnect restart the kiosk, counted; brightness over DDC/CI "
          "once per boot and reconnect; Grafana, the token and the display reported under their own names")


def check_alerts():
    obs = load("observability_checks", ROOT / "tests/observability.py")
    rules = {r["alert"]: r for g in yaml.safe_load((ROOT / "services/observability/alerts.yml").read_text())["groups"]
             if g["name"] == "kiosk" for r in g["rules"]}
    assert set(rules) == {"KioskNotRunning", "KioskDisplayDisconnected", "KioskGrafanaUnreachable", "KioskGrafanaRefused",
                          "KioskRestartingOften", "KioskSupervisionStale"}, sorted(rules)
    assert {n for n, r in rules.items() if r["labels"]["severity"] == "critical"} == {"KioskNotRunning", "KioskDisplayDisconnected"}
    for rule in rules.values():
        obs.PromQL(rule["expr"])
        assert obs.balanced(rule["expr"]) and rule["annotations"]["summary"]
        assert "visible" not in rule["annotations"]["summary"]
    start, at = obs.hm("10:00"), obs.hm("12:00")
    host = {"instance": "kiosk-01"}

    def s(metric, value, **labels):
        return obs.series_of(start, at, {"__name__": metric, **host, **labels}, value, step=60)

    state = lambda v: s("node_systemd_unit_state", v, name="kiosk.service", state="active")  # noqa: E731
    assert obs.firing(rules["KioskNotRunning"], [state(0.0)], at) and not obs.firing(rules["KioskNotRunning"], [state(1.0)], at)
    display = rules["KioskDisplayDisconnected"]
    assert obs.firing(display, [s("kiosk_display_connected", 0.0, connector="HDMI-A-1"), s("kiosk_display_connected", 0.0, connector="DP-1")], at)
    assert not obs.firing(display, [s("kiosk_display_connected", 1.0, connector="HDMI-A-1"), s("kiosk_display_connected", 0.0, connector="DP-1")], at)
    assert not obs.firing(display, [], at), "the VM down is HostSilent's, not the display's"
    reach, signed = rules["KioskGrafanaUnreachable"], rules["KioskGrafanaRefused"]
    assert obs.firing(signed, [s("kiosk_grafana_reachable", 1.0), s("kiosk_grafana_signed_in", 0.0)], at)
    down = [s("kiosk_grafana_reachable", 0.0), s("kiosk_grafana_signed_in", 0.0)]
    assert obs.firing(reach, down, at) and not obs.firing(signed, down, at), "Grafana down is not a refused token"
    often = rules["KioskRestartingOften"]
    systemd_restarts = s("node_systemd_service_restart_total", lambda t: float((t - start) // 600), name="kiosk.service")
    other = s("node_systemd_service_restart_total", lambda t: float((t - start) // 60), name="nginx.service")
    checks = s("kiosk_recoveries_total", lambda t: float((t - start) // 1800), reason="stall")
    assert obs.firing(often, [systemd_restarts, checks, other], at), "6 + 2 restarts of the kiosk in an hour"
    assert not obs.firing(often, [checks, other], at), "nginx's restarts are not the kiosk's"
    stale = rules["KioskSupervisionStale"]
    assert obs.firing(stale, [s("kiosk_check_timestamp_seconds", float(obs.hm("10:30")))], at)
    assert not obs.firing(stale, [s("kiosk_check_timestamp_seconds", lambda t: float(t))], at)
    print("PASS: the kiosk's alerts: not running and no display wake someone (critical); Grafana unreachable, the token "
          "refused, frequent restarts and a stale supervision warn; each fires on its own case only")


def check_playbook():
    play = yaml.safe_load(PLAYBOOK.read_text())[0]
    assert play["hosts"] == "kiosk" and play["become"] is True
    assert play["roles"] == ["doku.infra.headless_baseline", "doku.infra.internal_resolvers", "kiosk", "alloy_agent"]
    assert play["vars"]["alloy_agent_textfile_directory"] == DEFAULTS["kiosk_metrics_directory"]
    assert play["vars"]["alloy_agent_systemd_units"] == ["kiosk.service", "nginx.service"]
    alloy = yaml.safe_load((ROOT / "ansible/roles/alloy_agent/defaults/main.yml").read_text())
    assert {"alloy_agent_textfile_directory", "alloy_agent_systemd_units"} <= set(alloy)
    assert "kiosk_display_hours_enabled" not in json.dumps(play), "the schedule stays off unless the inventory says so"
    result = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "--syntax-check", "-i", str(ROOT / "ansible/inventories/homelab.yml"),
                             str(PLAYBOOK)], capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "\nkiosk-check:\n" in MAKEFILE and "tests/kiosk.py" in MAKEFILE
    print("PASS: the playbook for the group kiosk with the Alloy agent's textfile directory and units, syntax checked; "
          "make kiosk-configure needs KIOSK_CONFIGURE_APPROVED=yes")


def main():
    files = render()
    check_units(files)
    check_browser(files)
    check_token(files)
    check_proxy(files)
    check_supervision(files)
    check_alerts()
    check_playbook()


if __name__ == "__main__":
    main()
