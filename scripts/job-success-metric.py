#!/usr/bin/env python3
"""Push one successful run of a workstation timer to VictoriaMetrics, in the pattern of the Plane broker
(docs/guides/plane.md "Failure visibility"): `homelab_job_last_success_timestamp_seconds{job, instance}`, which
vmalert's AutomationJobStale (services/observability/alerts.yml, group `automation`) watches. A unit calls it as
`ExecStartPost=-`, so it runs only after a successful run and a failed push never fails the unit.

    job-success-metric.py <job> <instance>      JOB_METRICS_URL=off disables the push

The workstation's one push helper: scripts/merge-gate-report.py loads push() from this file (TASK-112, audit A1-05)
instead of keeping its own copy of the endpoint.
"""
import os
import sys
import time
import urllib.request

METRICS_URL = "http://192.168.0.55:8428/api/v1/import/prometheus"


def metrics_text(job, instance, at):
    return f'homelab_job_last_success_timestamp_seconds{{job="{job}",instance="{instance}"}} {at:.0f}\n'


def metrics_url():
    """JOB_METRICS_URL, else the VictoriaMetrics import API; "off" means no push."""
    return os.environ.get("JOB_METRICS_URL") or METRICS_URL


def push(text, url=None):
    """POST Prometheus text to the import API; returns the URL used, or None when the push is off. Raises OSError
    (or ValueError for a malformed URL) when the push fails."""
    url = url or metrics_url()
    if url == "off":
        return None
    request = urllib.request.Request(url, data=text.encode(), method="POST", headers={"Content-Type": "text/plain"})
    with urllib.request.urlopen(request, timeout=10) as response:
        if not 200 <= response.status < 300:
            raise OSError(f"HTTP {response.status}")
    return url


def main(argv):
    if len(argv) != 2:
        sys.exit("usage: job-success-metric.py <job> <instance>")
    url = metrics_url()
    try:
        push(metrics_text(*argv, time.time()), url)
    except (OSError, ValueError) as error:
        sys.exit(f"job-success-metric: push to {url} failed ({error})")


if __name__ == "__main__":
    main(sys.argv[1:])
