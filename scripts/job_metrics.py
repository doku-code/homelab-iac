"""Job status to VictoriaMetrics: the one definition of its address and the one push (TASK-109, audit A1-05).

Workstation jobs push `homelab_job_*{job, instance}` in Prometheus text format to the import API of VictoriaMetrics on
infra-observability-01 (its firewall admits the workstation); vmalert's group `automation`
(services/observability/alerts.yml, AutomationJobStale) alerts through Alertmanager. No credential.

Users: scripts/job-success-metric.py (timer units' ExecStartPost), scripts/plane_broker.py (the broker timer's status),
scripts/merge-gate-report.py (the merge gate's run report; lead-integrate.sh copies this file beside it, so a change
here is a gate change), scripts/disposable-vm.py (its queries use VICTORIAMETRICS_URL). Windmill's f/plane/reconcile and f/wiki/freshness run
in Windmill, without this repository on their path: they keep their own push, and tests/shared-clients.py checks that
their address is IMPORT_URL.
"""
from __future__ import annotations

import os
import urllib.request

VICTORIAMETRICS_URL = "http://192.168.0.55:8428"
IMPORT_URL = VICTORIAMETRICS_URL + "/api/v1/import/prometheus"


def url_from(variable: str) -> str | None:
    """The import URL a job uses: the environment variable's value when set, `off` disabling the push (None),
    else IMPORT_URL."""
    value = os.environ.get(variable)
    if value == "off":
        return None
    return value or IMPORT_URL


def push(text: str, url: str = IMPORT_URL, timeout: float = 10.0) -> None:
    """POST the Prometheus text to the import API; OSError (urllib's errors included) when it is not accepted."""
    request = urllib.request.Request(url, data=text.encode(), method="POST", headers={"Content-Type": "text/plain"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - the configured import API
        if not 200 <= response.status < 300:
            raise OSError(f"{url}: HTTP {response.status}")
