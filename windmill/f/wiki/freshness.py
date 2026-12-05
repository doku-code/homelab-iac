# requirements:
# pyyaml==6.0.3
"""Does the wiki show the current main? Scheduled check of the documentation publication (TASK-088,
docs/guides/wiki.md "Failure detection").

Downloads scripts/wiki-export.py from main of the public homelab-iac repository and runs its `--freshness` check:
an anonymous, read-only fetch of main and of the branch `wiki`, comparing the commit the last export recorded
(`.wiki-export.json`) with main's newest change to what the export reads. A scheduled run (WM_SCHEDULE_PATH set)
pushes the result to VictoriaMetrics on infra-observability-01 (the import API; its firewall admits the k3s servers):

- homelab_job_*{job="wiki-publication"}: the last success is now while the branch is the export of main, otherwise
  the time of the first commit the export has not taken (stateless: the branch was current until then). vmalert's
  group `automation` alerts when that is over 30 minutes old (AutomationJobStale: the export workflow failed or did
  not run) and when the check itself failed 3 runs in a row (AutomationJobFailing);
- homelab_wiki_export_pages: how many pages the export holds. The wiki's own metrics endpoint gives
  wiki_pages_total; WikiPagesNotPulled (group `wiki`) fires when the two differ for 30 minutes: the wiki's pull of
  the branch is failing or stale.

No credential anywhere: the repository is public, the import API needs none. Needs `git` in the worker image.
A failed push is logged and never changes the job's outcome. Manual runs push nothing.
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


def metrics_text(status, failures, now):
    """The check's result as Prometheus text. status is the JSON of `wiki-export.py --freshness`, or None when the
    check itself failed (then only the run, the exit code and the failures in a row are reported)."""
    lines = [f"homelab_job_last_run_timestamp_seconds{METRICS_LABELS} {int(now)}",
             f"homelab_job_last_exit_code{METRICS_LABELS} {0 if status else 1}",
             f"homelab_job_consecutive_failures{METRICS_LABELS} {int(failures)}"]
    if status:
        success = int(now) if status["current"] else int(status["behind_since"])
        lines += [f"homelab_job_last_success_timestamp_seconds{METRICS_LABELS} {success}",
                  f"homelab_wiki_export_pages{METRICS_LABELS} {int(status['pages'])}"]
    return "\n".join(lines) + "\n"


def check():
    with tempfile.TemporaryDirectory() as directory:
        script = Path(directory) / "wiki-export.py"
        with urllib.request.urlopen(EXPORTER, timeout=60) as response:
            script.write_bytes(response.read())
        result = subprocess.run([sys.executable, str(script), "--freshness", REMOTE], capture_output=True, text=True,
                                timeout=600, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": directory})
        if result.returncode != 0:
            raise RuntimeError(f"wiki-export.py --freshness failed (exit {result.returncode}): {result.stderr[-2000:]}")
        return json.loads(result.stdout)


def report(status):
    """A scheduled run's result to the alert route; never raises."""
    if not os.environ.get("WM_SCHEDULE_PATH"):
        return
    try:
        state = wmill.get_state() or {}
    except Exception:  # noqa: BLE001 - a missing state is a first run
        state = {}
    failures = 0 if status else int((state if isinstance(state, dict) else {}).get("failures") or 0) + 1
    try:
        wmill.set_state({"failures": failures})
    except Exception as error:  # noqa: BLE001
        print(f"status: the script state was not saved ({type(error).__name__})")
    try:
        request = urllib.request.Request(METRICS_URL, data=metrics_text(status, failures, time.time()).encode(), method="POST",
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
    print(json.dumps({"wiki_freshness": status}, sort_keys=True))
    return status
