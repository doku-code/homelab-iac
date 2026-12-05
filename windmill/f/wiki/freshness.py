# requirements:
# pyyaml==6.0.3
# wmill==1.876.1
"""Does the wiki show the current main? Scheduled check of the documentation publication (TASK-088,
docs/guides/wiki.md "Failure detection").

Downloads scripts/wiki-export.py from main of the public homelab-iac repository and runs its `--freshness` check:
an anonymous, read-only fetch of main and of the branch `wiki`, comparing the commit the last export recorded
(`.wiki-export.json`) with the commits on main's first-parent line that change what the export reads. A scheduled run
(WM_SCHEDULE_PATH set) pushes the result to VictoriaMetrics on infra-observability-01 (the import API; its firewall
admits the k3s servers):

- homelab_job_*{job="wiki-publication"}: the last success is now while the branch is the export of main; otherwise
  the moment this check first saw the oldest commit the export has not taken (kept in the script state, so a commit
  written hours before it was merged does not count from its author's clock; the first scheduled run, with no state
  yet, counts from now). Only when the state cannot be read or saved does it fall back to the commit time on the
  first-parent line. vmalert's group `automation` alerts when that is over 30 minutes old
  (AutomationJobStale: the export workflow failed or did not run) and when the check itself failed 3 runs in a row
  (AutomationJobFailing);
- homelab_wiki_export_pages: how many pages the export holds; WikiPagesNotPulled (group `wiki`) compares it with
  the wiki's own wiki_pages_total.

No credential anywhere: the repository is public, the import API needs none. The exporter runs with PATH, HOME and
PYTHONPATH only (Windmill's requirements are on PYTHONPATH; the rest of the environment holds the job's token and
is never passed on). Needs `git` in the worker image (unverified: the manual run before the schedule is enabled
proves it). A failed push is logged and never changes the job's outcome. Manual runs push nothing.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import wmill

EXPORTER = "https://git.doku-lab.net/Homelab/homelab-iac/raw/branch/main/scripts/wiki-export.py"
REMOTE = "https://git.doku-lab.net/Homelab/homelab-iac.git"
METRICS_URL = "http://192.168.0.55:8428/api/v1/import/prometheus"
METRICS_LABELS = '{job="wiki-publication",instance="windmill"}'
PASSED_ON = ("PATH", "HOME", "PYTHONPATH")


def child_environment(environ, home):
    """What the exporter may see: PATH and PYTHONPATH (the script's requirements), and a scratch HOME."""
    env = {key: environ[key] for key in PASSED_ON if key in environ and key != "HOME"}
    env.setdefault("PATH", "/usr/bin:/bin")
    env["HOME"] = str(home)
    return env


def behind_since(status, seen, now):
    """When the branch fell behind, and the state to keep: {pending commit: first time this check saw it}.

    seen is the state of the previous run (None when it could not be read: then the first-parent commit time)."""
    if status["current"]:
        return int(now), {}
    pending = [sha for sha, _ in status["pending"]]
    if seen is None:
        return int(status["behind_since"]), {sha: int(now) for sha in pending}
    kept = {sha: int(seen.get(sha, now)) for sha in pending}
    return kept[pending[0]], kept


def metrics_text(status, failures, now, since=None):
    """The check's result as Prometheus text. status is the JSON of `wiki-export.py --freshness`, or None when the
    check itself failed (then only the run, the exit code and the failures in a row are reported); since is the
    time the branch fell behind (behind_since)."""
    lines = [f"homelab_job_last_run_timestamp_seconds{METRICS_LABELS} {int(now)}",
             f"homelab_job_last_exit_code{METRICS_LABELS} {0 if status else 1}",
             f"homelab_job_consecutive_failures{METRICS_LABELS} {int(failures)}"]
    if status:
        success = int(now) if status["current"] else int(since if since is not None else status["behind_since"])
        lines += [f"homelab_job_last_success_timestamp_seconds{METRICS_LABELS} {success}",
                  f"homelab_wiki_export_pages{METRICS_LABELS} {int(status['pages'])}"]
    return "\n".join(lines) + "\n"


def check():
    with tempfile.TemporaryDirectory() as directory:
        script = Path(directory) / "wiki-export.py"
        with urllib.request.urlopen(EXPORTER, timeout=60) as response:
            script.write_bytes(response.read())
        result = subprocess.run([sys.executable, str(script), "--freshness", REMOTE], capture_output=True, text=True,
                                timeout=600, env=child_environment(os.environ, directory))
        if result.returncode != 0:
            raise RuntimeError(f"wiki-export.py --freshness failed (exit {result.returncode}): {result.stderr[-2000:]}")
        return json.loads(result.stdout)


def report(status):
    """A scheduled run's result to the alert route; never raises."""
    if not os.environ.get("WM_SCHEDULE_PATH"):
        return
    try:
        state = wmill.get_state()
        state = state if isinstance(state, dict) else {}
        # No state yet (the first scheduled run: manual runs save none) is an empty one: pending commits first seen now.
        seen = state.get("seen") if isinstance(state.get("seen"), dict) else {}
    except Exception:  # noqa: BLE001 - unreadable state: the first-parent fallback
        state, seen = {}, None
    failures = 0 if status else int(state.get("failures") or 0) + 1
    now = time.time()
    since, kept = behind_since(status, seen, now) if status else (None, state.get("seen") or {})
    try:
        wmill.set_state({"failures": failures, "seen": kept})
    except Exception as error:  # noqa: BLE001 - not kept, "first seen now" would never age: the first-parent fallback
        print(f"status: the script state was not saved ({type(error).__name__})")
        if status:
            since = behind_since(status, None, now)[0]
    try:
        request = urllib.request.Request(METRICS_URL, data=metrics_text(status, failures, now, since).encode(), method="POST",
                                         headers={"Content-Type": "text/plain"})
        with urllib.request.urlopen(request, timeout=10):
            pass
    except Exception as error:  # noqa: BLE001 - the alert route is down or unreachable: the job's own outcome stands
        print(f"status: not published to {METRICS_URL} ({type(error).__name__})")


def main():
    try:
        status = check()
    except BaseException:
        report(None)
        raise
    report(status)
    print(json.dumps({"wiki_freshness": {k: v for k, v in status.items() if k != "pending"}}, sort_keys=True))
    return status
