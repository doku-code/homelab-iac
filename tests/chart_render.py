"""`helm template` for the offline tests, with the SKIPPED convention of tests/observability.py.

ChartUnavailable is raised only when helm is not installed, or when the pinned chart cannot be downloaded on a machine
that reaches nothing outside (the merge gate's steps unit). Any other helm error, or a download error where the
Internet is reachable (a wrong repository name, say), fails the test.

With CHART_RENDER_REQUIRED=1 in the environment (set where helm and the chart repositories are part of the
environment: the CI job, once its image carries helm, TASK-134), a missing helm and a chart that cannot be downloaded
are failures too, never a SKIPPED; a download failure says so, a render error fails with helm's own message. Without
the variable nothing changes.
"""
import os
import re
import shutil
import socket
import subprocess

UNREACHABLE = re.compile(r"no such host|dial tcp|connection refused|i/o timeout|network is unreachable|failed to do request|"
                         r"temporary failure in name resolution|TLS handshake timeout|could not find protocol handler", re.I)


class ChartUnavailable(Exception):
    """helm is missing or the chart cannot be downloaded here; the caller prints SKIPPED and runs its other parts."""


def internet_reachable():
    try:
        socket.create_connection(("github.com", 443), timeout=5).close()
        return True
    except OSError:
        return False


def template(argv):
    """The output of `helm template <argv...>`."""
    if not shutil.which("helm"):
        assert os.environ.get("CHART_RENDER_REQUIRED") != "1", "helm is not installed, and CHART_RENDER_REQUIRED=1 requires it"
        raise ChartUnavailable("helm is not installed")
    result = subprocess.run(["helm", "template", *argv], capture_output=True, text=True)
    if result.returncode != 0 and UNREACHABLE.search(result.stderr) and not internet_reachable():
        assert os.environ.get("CHART_RENDER_REQUIRED") != "1", "the chart could not be downloaded, and CHART_RENDER_REQUIRED=1 requires the rendering (the runner needs egress to the chart repository): " + result.stderr.strip()[-300:]
        raise ChartUnavailable(f"the chart could not be downloaded: {result.stderr.strip()[-160:]}")
    assert result.returncode == 0, result.stderr
    return result.stdout
