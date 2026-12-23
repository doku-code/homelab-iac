#!/usr/bin/env python3
"""Push one successful run of an orchestration host's timer to VictoriaMetrics through scripts/job_metrics.py (the shared
helper; its docstring says what is pushed and why): `homelab_job_last_success_timestamp_seconds{job, instance}`, which
vmalert's AutomationJobStale (services/observability/alerts.yml, group `automation`) watches. A unit calls it as
`ExecStartPost=-`, so it runs only after a successful run and a failed push never fails the unit.

    job-success-metric.py <job> <instance>      JOB_METRICS_URL=off disables the push
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import job_metrics  # noqa: E402 - VictoriaMetrics' address and the push (scripts/job_metrics.py)

METRICS_URL = job_metrics.IMPORT_URL


def metrics_text(job, instance, at):
    return f'homelab_job_last_success_timestamp_seconds{{job="{job}",instance="{instance}"}} {at:.0f}\n'


def main(argv):
    if len(argv) != 2:
        sys.exit("usage: job-success-metric.py <job> <instance>")
    url = job_metrics.url_from("JOB_METRICS_URL")
    if url is None:
        return
    try:
        job_metrics.push(metrics_text(*argv, time.time()), url)
    except OSError as error:
        sys.exit(f"job-success-metric: push to {url} failed ({error})")


if __name__ == "__main__":
    main(sys.argv[1:])
