#!/usr/bin/env python3
"""The Penpot design sessions' metrics for Alloy's textfile collector on agent-compute-01 (#762).

Managed by homelab-iac (ansible/roles/penpot_session; docs/guides/penpot-agent-sessions.md "Monitoring"). Run as root
every minute by penpot-session-metrics.timer; writes penpot_sessions.prom whole, then renames it into place.

Why a reader and not the supervisor: the supervisor runs only while a session is used (the socket starts it, it stops
when idle), so it cannot say that its unit failed, hit its start limit, or lacks a credential (then it never runs).
This reader asks systemd for every registered session (/etc/penpot-session/<key>.json): the unit's state, result,
restarts, memory and CPU; whether the three credential files exist (never their content); and reads the supervisor's
own snapshot (/var/lib/penpot-session/<key>/metrics.json: tabs, leases, counters that carry over restarts). It also
reads the memory of the host's top-level slices, the figures the concurrency recommendation needs.

Labels: the session's key, a readiness step, a slice name. Never a file id, a session id, an address, a document name
or a credential. A session stopped because it is idle, or never started, reports an inactive unit and no failure.
"""
import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

ETC = Path(os.environ.get("PENPOT_SESSION_ETC", "/etc/penpot-session"))
STATE = Path(os.environ.get("PENPOT_SESSION_STATE", "/var/lib/penpot-session"))
CREDSTORE = Path(os.environ.get("PENPOT_SESSION_CREDSTORE", "/etc/credstore.encrypted"))
CGROUP = Path(os.environ.get("PENPOT_SESSION_CGROUP", "/sys/fs/cgroup"))
OUT = Path(os.environ.get("PENPOT_SESSION_METRICS", "/var/lib/penpot-session-metrics/penpot_sessions.prom"))
SYSTEMCTL = os.environ.get("PENPOT_SESSION_SYSTEMCTL", "systemctl")
KEY = re.compile(r"[a-z][a-z0-9-]{1,16}")
STEPS = ("starting", "signing-in", "opening", "connecting", "verifying")
CREDENTIALS = ("email", "password", "mcp-key")
# The top-level slices of agent-compute-01: the sessions, the workers (dokulab.slice holds dokulab-workers.slice), the
# lead and the other accounts (user.slice), the system's services.
SLICES = ("penpotsessions.slice", "dokulab.slice", "user.slice", "system.slice")
PROPERTIES = ("Id", "ActiveState", "SubState", "Result", "NRestarts", "MemoryCurrent", "MemoryHigh", "MemoryMax", "CPUUsageNSec")
UNSET = 2 ** 64 - 1  # systemd's "no value" for a 64-bit figure

HELP = {
    "penpot_session_registered": ("gauge", "1 for each session registered on this host (/etc/penpot-session/<key>.json)"),
    "penpot_session_unit_active": ("gauge", "1 while penpot-session@<key>.service is active (a browser may run), 0 when stopped or idle"),
    "penpot_session_unit_failed": ("gauge", "1 while the unit is in the failed state"),
    "penpot_session_start_limit_hit": ("gauge", "1 when systemd stopped restarting the unit (five starts within 10 minutes)"),
    "penpot_session_socket_listening": ("gauge", "1 while the control socket listens"),
    "penpot_session_unit_restarts_total": ("counter", "systemd's automatic restarts of the unit (NRestarts)"),
    "penpot_session_credentials_present": ("gauge", "how many of the three credential files exist (0 to 3)"),
    "penpot_session_memory_bytes": ("gauge", "the unit's memory (its cgroup), 0 when not running"),
    "penpot_session_memory_high_bytes": ("gauge", "the unit's MemoryHigh"),
    "penpot_session_memory_max_bytes": ("gauge", "the unit's MemoryMax"),
    "penpot_session_cpu_seconds_total": ("counter", "the unit's CPU time since it started"),
    "penpot_session_browser_running": ("gauge", "1 while the session's browser runs"),
    "penpot_session_tabs": ("gauge", "the files' tabs open (the viewer's not included)"),
    "penpot_session_tabs_ready": ("gauge", "the files' tabs ready"),
    "penpot_session_viewer_open": ("gauge", "1 while the prototype viewer's tab is open"),
    "penpot_session_leases": ("gauge", "the leases held"),
    "penpot_session_readiness_failures_total": ("counter", "readiness sequences that failed, by the step that failed"),
    "penpot_session_signin_refused_total": ("counter", "sign-ins Penpot refused (the password changed, the identity disabled)"),
    "penpot_session_start_failures_total": ("counter", "start commands, and restores after a restart, that ended not ready"),
    "penpot_session_repair_failures_total": ("counter", "reconnects of a stale tab that failed"),
    "penpot_session_browser_lost_total": ("counter", "times the browser exited on its own (the supervisor restarts through systemd)"),
    "penpot_session_last_ready_timestamp_seconds": ("gauge", "when a tab last became ready"),
    "penpot_session_host_slice_memory_bytes": ("gauge", "memory of the host's top-level slices (cgroup memory.current)"),
    "penpot_session_host_slice_memory_peak_bytes": ("gauge", "highest memory of each top-level slice since it was created (memory.peak)"),
    "penpot_session_host_slice_swap_bytes": ("gauge", "swap of each top-level slice (memory.swap.current)"),
    "penpot_session_metrics_success": ("gauge", "1 when systemd answered for every registered session (a host slice without a cgroup is left out, not a failure)"),
    "penpot_session_metrics_timestamp_seconds": ("gauge", "when this file was written"),
}


def number(value):
    """systemd's figure as a number, or None (unset, infinity, not a number)."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return None if n < 0 or n >= UNSET else n


def show(units):
    """systemctl show for every unit at once: {unit: {property: value}}."""
    out = subprocess.run([SYSTEMCTL, "show", "--property=" + ",".join(PROPERTIES), "--", *units],
                         capture_output=True, text=True, timeout=30, check=True).stdout
    found = {}
    for block in out.strip().split("\n\n"):
        props = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if props.get("Id"):
            found[props["Id"]] = props
    return found


SNAPSHOT_MAX = 64 * 1024   # a snapshot is a few hundred bytes; anything larger is not read further


def read_snapshot(path):
    """The file's bytes, read safely by root from a directory the session's account controls: never through a link
    (O_NOFOLLOW), never blocking on a FIFO or a device (O_NONBLOCK, then a regular file required by fstat), at most
    SNAPSHOT_MAX bytes. Raises OSError otherwise."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC | getattr(os, "O_NOCTTY", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{path}: not a regular file")
        data = os.read(fd, SNAPSHOT_MAX + 1)
    finally:
        os.close(fd)
    if len(data) > SNAPSHOT_MAX:
        raise OSError(f"{path}: larger than {SNAPSHOT_MAX} bytes")
    return data


def snapshot(key):
    """The supervisor's metrics.json, numbers only; {} when absent, unreadable, not a regular file or too large."""
    try:
        raw = json.loads(read_snapshot(STATE / key / "metrics.json"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}

    def count(v):
        return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 2 ** 53 else 0
    steps = raw.get("readinessFailures") if isinstance(raw.get("readinessFailures"), dict) else {}
    return {"browser": raw.get("browser") is True, "tabs": count(raw.get("tabs")), "ready": count(raw.get("ready")),
            "leases": count(raw.get("leases")), "viewer": raw.get("viewer") is True,
            "steps": {s: count(steps.get(s)) for s in STEPS}, "signinRefused": count(raw.get("signinRefused")),
            "startFailures": count(raw.get("startFailures")), "repairFailures": count(raw.get("repairFailures")),
            "browserLost": count(raw.get("browserLost")), "lastReady": count(raw.get("lastReady"))}


def slice_figures(name):
    figures = {}
    for metric, filename in (("memory", "memory.current"), ("peak", "memory.peak"), ("swap", "memory.swap.current")):
        try:
            figures[metric] = int((CGROUP / name / filename).read_text().split()[0])
        except (OSError, ValueError, IndexError):
            pass
    return figures


def collect():
    lines, ok = [], True

    def put(name, value, **labels):
        text = ",".join(f'{k}="{v}"' for k, v in labels.items())
        lines.append((name, f"{name}{{{text}}} {value}" if text else f"{name} {value}"))

    keys = sorted(p.stem for p in ETC.glob("*.json") if KEY.fullmatch(p.stem)) if ETC.is_dir() else []
    units = [f"penpot-session@{k}.{kind}" for k in keys for kind in ("service", "socket")]
    try:
        states = show(units) if units else {}
    except (OSError, subprocess.SubprocessError):
        states, ok = {}, False
    for key in keys:
        service = states.get(f"penpot-session@{key}.service")
        socket = states.get(f"penpot-session@{key}.socket")
        put("penpot_session_registered", 1, session=key)
        put("penpot_session_credentials_present", sum((CREDSTORE / f"penpot-session-{key}.{c}").is_file() for c in CREDENTIALS), session=key)
        if service is None or socket is None:
            ok = False
            continue
        active = service.get("ActiveState") == "active"
        put("penpot_session_unit_active", int(active), session=key)
        put("penpot_session_unit_failed", int(service.get("ActiveState") == "failed"), session=key)
        put("penpot_session_start_limit_hit", int(service.get("Result") == "start-limit-hit"), session=key)
        put("penpot_session_socket_listening", int(socket.get("ActiveState") == "active"), session=key)
        put("penpot_session_unit_restarts_total", number(service.get("NRestarts")) or 0, session=key)
        put("penpot_session_memory_bytes", (number(service.get("MemoryCurrent")) or 0) if active else 0, session=key)
        for prop, name in (("MemoryHigh", "penpot_session_memory_high_bytes"), ("MemoryMax", "penpot_session_memory_max_bytes")):
            if number(service.get(prop)) is not None:
                put(name, number(service.get(prop)), session=key)
        cpu = number(service.get("CPUUsageNSec"))
        put("penpot_session_cpu_seconds_total", f"{(cpu or 0) / 1e9:.3f}", session=key)
        snap = snapshot(key)
        # The supervisor's live figures count only while its unit runs: a stopped session holds no browser and no tab.
        put("penpot_session_browser_running", int(active and snap.get("browser", False)), session=key)
        for field, name in (("tabs", "penpot_session_tabs"), ("ready", "penpot_session_tabs_ready"), ("leases", "penpot_session_leases")):
            put(name, snap.get(field, 0) if active else 0, session=key)
        put("penpot_session_viewer_open", int(active and snap.get("viewer", False)), session=key)
        if snap:
            for step in STEPS:
                put("penpot_session_readiness_failures_total", snap["steps"][step], session=key, step=step)
            for field, name in (("signinRefused", "penpot_session_signin_refused_total"), ("startFailures", "penpot_session_start_failures_total"),
                                ("repairFailures", "penpot_session_repair_failures_total"), ("browserLost", "penpot_session_browser_lost_total")):
                put(name, snap[field], session=key)
            if snap["lastReady"]:
                put("penpot_session_last_ready_timestamp_seconds", f"{snap['lastReady'] / 1000:.3f}", session=key)
    for name in SLICES:
        figures = slice_figures(name)
        for metric, value in figures.items():
            put({"memory": "penpot_session_host_slice_memory_bytes", "peak": "penpot_session_host_slice_memory_peak_bytes",
                 "swap": "penpot_session_host_slice_swap_bytes"}[metric], value, slice=name)
    put("penpot_session_metrics_success", int(ok))
    put("penpot_session_metrics_timestamp_seconds", f"{time.time():.3f}")
    return lines


def render(lines):
    out, seen = [], set()
    for name in HELP:
        for metric, line in lines:
            if metric == name:
                if name not in seen:
                    kind, text = HELP[name]
                    out += [f"# HELP {name} {text}", f"# TYPE {name} {kind}"]
                    seen.add(name)
                out.append(line)
    return "\n".join(out) + "\n"


def main():
    text = render(collect())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    temporary = OUT.with_name(f".{OUT.name}.new")
    temporary.write_text(text)
    temporary.chmod(0o644)
    os.replace(temporary, OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
