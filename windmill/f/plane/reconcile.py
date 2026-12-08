# requirements:
# pyyaml==6.0.3
# wmill==1.876.1
"""Scheduled Plane reconciliation of the program tasks (TASK-056, docs/guides/plane.md "Scheduled reconciliation").

Reads tasks/ and milestones/ from the public homelab-iac repository at main (an archive download, read-only),
installs the hash-pinned doku-plane from requirements-doku.txt and the vendored harness from that same archive,
and runs `scripts/plane-sync.py reconcile` there. The Plane API key is the workspace variable f/plane/api_key
(written by make windmill-bootstrap from Phase /plane, key PLANE_API_KEY); it reaches the subprocess in its
environment only and is never printed. Any error fails the job; drift and conflicts are in the result, which is also
printed as one JSON line for the logs.

Failures reach the operator through the platform's alert route, not through Windmill: the schedule error handler
(`on_failure`) is an Enterprise Edition feature and this Windmill is the Community Edition. A scheduled run
(WM_SCHEDULE_PATH set) pushes its status to VictoriaMetrics on infra-observability-01 (the import API; its firewall
admits the k3s servers) as homelab_job_*{job="plane-reconcile"}: last run, last success, exit, failures in a row (in
the script's state, wmill.get_state). vmalert's group `automation` alerts through Alertmanager to Discord when it
failed 3 runs in a row or has not succeeded for 30 minutes. No webhook is needed here. A failed push is logged and
never changes the job's outcome. Manual runs push nothing.
"""
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

import wmill

ARCHIVE = "https://git.doku-lab.net/Homelab/homelab-iac/archive/main.tar.gz"
PLANE_URL = "https://plane.doku-lab.net"
PLANE_WORKSPACE = "homelab-iac"
PLANE_PROJECT = "HOMEL"
SOURCE = "homelab-iac/tasks"
OWNERSHIPS = ("git", "plane")
METRICS_URL = "http://192.168.0.55:8428/api/v1/import/prometheus"
METRICS_LABELS = '{job="plane-reconcile",instance="windmill"}'


def fetch(target: Path) -> Path:
    """The repository at main, extracted under target; returns its root."""
    archive = target / "main.tar.gz"
    with urllib.request.urlopen(urllib.request.Request(ARCHIVE, method="GET"), timeout=60) as response:
        archive.write_bytes(response.read())
    with tarfile.open(archive) as tar:
        tar.extractall(target / "src", filter="data")  # no absolute paths, links out or devices
    (root,) = [p for p in (target / "src").iterdir() if p.is_dir()]
    return root


def archive_commit(target: Path) -> str | None:
    """The commit the archive was made from: `git archive` (Forgejo's archive endpoint) writes it as the pax global
    header `comment`. None when absent or not a commit id: the descriptions then link to main (TASK-087)."""
    archive = target / "main.tar.gz"
    if not archive.exists():
        return None
    try:
        with tarfile.open(archive) as tar:
            value = str(tar.pax_headers.get("comment") or "").strip()
    except (OSError, tarfile.TarError):
        return None
    return value if re.fullmatch(r"[0-9a-f]{40}", value) else None


def install(root: Path, lib: Path) -> None:
    """doku-plane (hash-pinned, from the DokuLab index named in the file) and the harness, into lib only."""
    pip = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--target", str(lib)]
    subprocess.run([*pip, "--isolated", "--require-hashes", "--no-deps", "--only-binary", ":all:", "-r",
                    str(root / "requirements-doku.txt")], check=True)
    subprocess.run([*pip, "--no-deps", str(root / "tools/agent-harness")], check=True)


def report(ok: bool) -> None:
    """A scheduled run's status to the alert route (see the module text); never raises."""
    if not os.environ.get("WM_SCHEDULE_PATH"):
        return
    now = int(time.time())
    try:
        state = wmill.get_state() or {}
    except Exception:  # noqa: BLE001 - a missing state is a first run
        state = {}
    state = dict(state) if isinstance(state, dict) else {}
    state["failures"] = 0 if ok else int(state.get("failures") or 0) + 1
    if ok:
        state["last_success"] = now
    try:
        wmill.set_state(state)
    except Exception as error:  # noqa: BLE001
        print(f"status: the script state was not saved ({type(error).__name__})")
    lines = [f"homelab_job_last_run_timestamp_seconds{METRICS_LABELS} {now}",
             f"homelab_job_last_exit_code{METRICS_LABELS} {0 if ok else 1}",
             f"homelab_job_consecutive_failures{METRICS_LABELS} {state['failures']}"]
    if state.get("last_success"):
        lines.append(f"homelab_job_last_success_timestamp_seconds{METRICS_LABELS} {int(state['last_success'])}")
    try:
        request = urllib.request.Request(METRICS_URL, data=("\n".join(lines) + "\n").encode(), method="POST",
                                         headers={"Content-Type": "text/plain"})
        with urllib.request.urlopen(request, timeout=10):
            pass
    except Exception as error:  # noqa: BLE001 - the alert route is down or unreachable: the job's own outcome stands
        print(f"status: not published to {METRICS_URL} ({type(error).__name__})")


def _state() -> dict:
    try:
        state = wmill.get_state() or {}
    except Exception:  # noqa: BLE001 - a missing state is a first run
        state = {}
    return dict(state) if isinstance(state, dict) else {}


def remember_refused(path: Path) -> None:
    """The refused descriptions plane-sync.py wrote (`--refused-state`), kept in the script state for the next run:
    a refusal already reported for the same content does not fail every run."""
    try:
        refused = json.loads(path.read_text())
    except (OSError, ValueError):
        return
    if isinstance(refused, dict):
        state = _state()
        state["description_refused"] = refused
        try:
            wmill.set_state(state)
        except Exception as error:  # noqa: BLE001
            print(f"status: the refused descriptions were not saved ({type(error).__name__})")


def main(dry_run: bool = True, ownership: str = "git"):
    try:
        outcome = reconcile(dry_run, ownership)
    except BaseException:
        report(False)
        raise
    # A disabled run (the cutover, TASK-097) is not a healthy reconciliation: a schedule re-enabled by mistake after the
    # cutover shows as failing on the dashboard.
    report(outcome.get("mode") != "disabled")
    return outcome


def reconcile(dry_run: bool, ownership: str):
    if ownership not in OWNERSHIPS:
        raise ValueError(f"ownership must be one of {OWNERSHIPS}")
    key = wmill.get_variable("f/plane/api_key")
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        root = fetch(work)
        lib = work / "lib"
        install(root, lib)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": directory, "PYTHONPATH": str(lib),
               "PLANE_API_KEY": key, "PLANE_SYNC_HARNESS": f"{sys.executable} -m harness.cli",
               "PLANE_SYNC_RUNNER": "windmill"}  # the schedule itself: exempt from the local schedule check
        report = work / "report.json"
        refused = work / "description-refused.json"
        refused.write_text(json.dumps(_state().get("description_refused") or {}))
        command = [sys.executable, str(root / "scripts/plane-sync.py"), "reconcile", "--root", str(root),
                   "--ownership", ownership, "--url", PLANE_URL, "--workspace", PLANE_WORKSPACE,
                   "--project", PLANE_PROJECT, "--source", SOURCE, "--report", str(report),
                   "--refused-state", str(refused)]
        commit = archive_commit(work)
        if commit:
            command += ["--source-commit", commit]
        if not dry_run:
            command.append("--apply")
        result = subprocess.run(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                timeout=900)
        print(result.stderr.replace(key, "***")[-8000:])
        if not dry_run:
            remember_refused(refused)
        if result.returncode != 0:
            raise RuntimeError(f"plane-sync reconcile failed (exit {result.returncode}); see the log above")
        if not report.exists() and "reconcile disabled: " in result.stderr:
            # The cutover switch (TASK-097): main says writes: disabled; plane-sync read and wrote nothing, no report.
            print(json.dumps({"plane_reconcile": {"mode": "disabled", "ownership": ownership}}))
            return {"mode": "disabled"}
        outcome = json.loads(report.read_text())
    counts = {k: len(outcome.get(k) or []) for k in ("operations", "drift", "conflicts", "failed", "stale_labels",
                                                      "awaiting_migration", "waiting_for_project", "retired_here",
                                                      "kept_completed")}
    print(json.dumps({"plane_reconcile": {"mode": outcome["mode"], "ownership": ownership, **counts}}))
    return outcome
