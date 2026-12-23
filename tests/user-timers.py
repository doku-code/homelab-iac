#!/usr/bin/env python3
"""Offline: the four user timers' install targets render their units for the orchestration host (#644).

Each `make …-install` target runs for real, in a sandbox:
- HOME is a temporary directory;
- `sudo`, `systemctl` and `loginctl` are stubs that record their calls;
- `phase`, `tofu` and `claude` are stubs laid out as on agent-compute-01:
  - `phase` in the system mise shims (the role's agent_compute_system_mise_dir);
  - `tofu` in /usr/local/bin;
  - `claude` in the lead's own mise shims, which come first on a login shell's PATH.

Covered:
- WorkingDirectory and ExecStart name the checkout the target ran in;
- PATH is each tool's directory, then /usr/local/bin:/usr/bin:/bin;
- no placeholder is left and no host name is written in a unit; the NetBox success metric takes the host's own short
  name (systemd's %H);
- the units and timers are installed with mode 0644 under any umask (the test runs under 002), the timers unchanged;
- each target enables only its own timer, and refuses without its approval variable.
Nothing is enabled on this machine: every systemctl call goes to the stub.
"""
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends (TASK-112)

scratch.install(Path(__file__).stem)

RECORD = '#!/usr/bin/env bash\nprintf "%s %s\\n" "$(basename "$0")" "$*" >> "$STUB_LOG"\nexit 0\n'
TOOL = "#!/usr/bin/env bash\nexit 0\n"
# target, approval variable, service unit (source), timer, tools whose directories PATH holds (in order)
TIMERS = (
    ("ci-collector-install", "CI_COLLECTOR_INSTALL_APPROVED", "services/forgejo/ci-collector/ci-collector.service", None),
    ("netbox-autosync-install", "NETBOX_AUTOSYNC_APPROVED", "services/netbox/autosync/netbox-autosync.service", ("phase", "tofu")),
    ("os-patching-report-install", "OS_PATCHING_TIMER_APPROVED", "services/os-patching/os-patching-report.service", ("phase",)),
    ("openproject-dispatch-install", "OPENPROJECT_DISPATCH_TIMER_APPROVED", "services/openproject/dispatch/openproject-dispatch.service",
     ("phase", "claude")),
)


def main():
    defaults = yaml.safe_load((ROOT / "ansible/roles/agent_compute/defaults/main.yml").read_text())
    system_shims = defaults["agent_compute_system_mise_dir"] + "/shims"
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        home, stubs = tmp / "home/ubuntu", tmp / "stubs"
        where = {"phase": tmp / system_shims.lstrip("/"), "tofu": tmp / "usr/local/bin",
                 "claude": home / ".local/share/mise/shims"}
        for d in (home, stubs, *where.values()):
            d.mkdir(parents=True, exist_ok=True)
        for name in ("sudo", "systemctl", "loginctl"):
            (stubs / name).write_text(RECORD)
            (stubs / name).chmod(0o755)
        for name, d in where.items():
            (d / name).write_text(TOOL)
            (d / name).chmod(0o755)
        log = tmp / "stub.log"
        # A login shell on agent-compute-01: the account's own shims, then the system's (docs/guides/agent-compute.md).
        path = ":".join(str(p) for p in (where["claude"], where["phase"], where["tofu"], stubs)) + ":" + os.environ["PATH"]
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MAKE", "GNUMAKE")) and not k.endswith("_APPROVED")}
        env.update(HOME=str(home), USER="ubuntu", PATH=path, STUB_LOG=str(log))
        os.umask(0o002)   # a group-writable default: the unit's mode must still come out 0644
        units = home / ".config/systemd/user"
        for target, approval, source, tools in TIMERS:
            name = Path(source).stem
            # Without its approval: refused, nothing written, nothing called.
            result = subprocess.run(["make", "-s", "-C", str(ROOT), target], env=env, capture_output=True, text=True)
            assert result.returncode != 0 and approval in result.stderr, (target, result)
            assert not (units / f"{name}.service").exists() and not log.exists(), target
            result = subprocess.run(["make", "-s", "-C", str(ROOT), target, f"{approval}=yes"], env=env,
                                    capture_output=True, text=True)
            assert result.returncode == 0, (target, result)
            calls = log.read_text().splitlines()
            log.unlink()
            assert calls == ["sudo loginctl enable-linger ubuntu", "systemctl --user daemon-reload",
                             f"systemctl --user enable --now {name}.timer",
                             f"systemctl --user list-timers {name}.timer --no-pager"], (target, calls)
            unit = (units / f"{name}.service").read_text()
            assert not re.findall(r"@[A-Z]+@", unit), (target, re.findall(r"@[A-Z]+@", unit))
            assert f"WorkingDirectory={ROOT}\n" in unit, target
            body = unit.split("[Unit]", 1)[1]   # the header comments name the hosts; the directives never do
            assert "mgmt-control-01" not in body and "agent-compute-01" not in body, f"{target}: no host name in the unit"
            if tools:
                expected = ":".join(dict.fromkeys(str(where[t]) for t in tools)) + ":/usr/local/bin:/usr/bin:/bin"
                assert f"Environment=PATH={expected}\n" in unit, (target, re.search(r"Environment=PATH=.*", unit))
            else:
                assert "Environment=PATH=" not in unit and f"ExecStart={ROOT}/.venv/bin/python " in unit, target
            timer = source.replace(".service", ".timer")
            assert (units / f"{name}.timer").read_text() == (ROOT / timer).read_text(), f"{target}: the timer unchanged"
            for f in (units / f"{name}.service", units / f"{name}.timer"):
                assert stat.S_IMODE(f.stat().st_mode) == 0o644, (f, oct(f.stat().st_mode))   # whatever the umask
            assert not list(units.glob("*.new")), f"{target}: no temporary file left"
        netbox = (units / "netbox-autosync.service").read_text()
        assert re.search(r"^ExecStartPost=-/usr/bin/python3 scripts/job-success-metric.py netbox-autosync %H$", netbox, re.M), \
            "the success metric names the host by systemd's %H"
    print("user-timers: ok (four units rendered for agent-compute-01's layout: checkout, PATH, %H, timers, approvals)")


if __name__ == "__main__":
    main()
