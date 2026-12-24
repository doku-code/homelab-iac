#!/usr/bin/env python3
"""TASK-109 (audit A1-05): the scripts' one Proxmox read client (scripts/proxmox_read.py) and one job-metrics push
(scripts/job_metrics.py), offline against loopback HTTP servers.

The callers keep their own tests (tests/netbox.py, disposable-vm.py, mgmt-control.py, pbs.py, media-audit.py,
ci-runner.py); this file covers the shared modules, the two callers that wrap the reader's errors, and
that VictoriaMetrics' address has one definition. tests/collection-adoption.py stops new copies from appearing.

The merge gate's steps unit denies loopback: there the checks without a listener still run (the reader's code,
defaults and TLS, the callers' construction, the metrics address and its switch) and the HTTP cases print SKIPPED (CI
runs them).
"""
import ast
import contextlib
import importlib.util
import io
import json
import os
import re
import ssl
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import job_metrics  # noqa: E402
import proxmox_read  # noqa: E402

TOKEN = "automation@pve!read=00000000-0000-0000-0000-000000000000"  # noqa: S105 - a test value


class Server:
    """Loopback HTTP: records every request, answers `{"data": ...}` for GET and 204 for POST; /missing is a 404;
    /moved a 302 to `moved_to` (another server: another origin) or to its own /nodes."""

    def __init__(self, post_status=204):
        self.seen = []
        self.moved_to = None
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _answer(self, status, payload=None):
                body = b"" if payload is None else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                server.seen.append(("GET", self.path, dict(self.headers), b""))
                if self.path.startswith("/api2/json/missing"):
                    return self._answer(404, {"errors": "no such path"})
                if self.path.startswith("/api2/json/moved"):
                    self.send_response(302)
                    self.send_header("Location", (server.moved_to or "") + "/api2/json/nodes")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                parts = urllib.parse.urlsplit(self.path)
                self._answer(200, {"data": {"path": parts.path, "query": dict(urllib.parse.parse_qsl(parts.query))}})

            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                server.seen.append(("POST", self.path, dict(self.headers), body))
                self._answer(post_status)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"

    def __enter__(self):
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.http.shutdown()
        self.http.server_close()


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def reader_offline():
    source = (ROOT / "scripts/proxmox_read.py").read_text()
    assert source.count("urllib.request.Request(") == 1 and 'method="GET"' in source and not re.search(r'method="(?!GET)', source)
    client = proxmox_read.ProxmoxReader("https://192.0.2.1:8006/", TOKEN)
    assert TOKEN not in repr(client) and client.timeout == 20
    assert client.context.verify_mode == ssl.CERT_REQUIRED and client.context.check_hostname, "TLS verified by default"
    own = ssl.create_default_context()
    assert proxmox_read.ProxmoxReader("https://192.0.2.1:8006", TOKEN, context=own, timeout=30).context is own


def reader():
    with Server() as server:
        client = proxmox_read.ProxmoxReader(server.url + "/", TOKEN)
        assert client.get("/nodes") == {"path": "/api2/json/nodes", "query": {}}
        # A query parameter may be called `path` (pve-discover asks /access/permissions?path=...).
        assert client.get("/access/permissions", path="/vms")["query"] == {"path": "/vms"}
        try:
            client.get("/missing")
        except urllib.error.HTTPError as error:
            assert error.code == 404
        else:
            raise AssertionError("an HTTP error propagates")
        methods = {method for method, _, _, _ in server.seen}
        assert methods == {"GET"}
        assert all(headers["Authorization"] == f"PVEAPIToken={TOKEN}" for _, _, headers, _ in server.seen)
    # #823: a redirect to another origin (another port) is refused: nothing reaches that server and its answer is never
    # taken for Proxmox data (review round 1); to the same origin it is followed without the token
    with Server() as endpoint, Server() as elsewhere:
        endpoint.moved_to = elsewhere.url
        client = proxmox_read.ProxmoxReader(endpoint.url, TOKEN)
        try:
            client.get("/moved")
            raise AssertionError("a redirect to another origin followed")
        except urllib.error.URLError as error:
            assert type(error).__name__ == "RedirectRefused" and "another origin" in str(error), error
        assert [(p, h.get("Authorization")) for _, p, h, _ in endpoint.seen] == [("/api2/json/moved", f"PVEAPIToken={TOKEN}")]
        assert elsewhere.seen == [], elsewhere.seen
        # the rule is http_json's (https to http, another host or port: refused; tests/http-json.py covers them)
        assert any(type(h).__name__ == "Redirects" and h.policy == "same-origin" for h in client._opener.handlers)
        endpoint.seen.clear()
        endpoint.moved_to = None
        client.get("/moved")
        assert [(p, h.get("Authorization")) for _, p, h, _ in endpoint.seen] == [
            ("/api2/json/moved", f"PVEAPIToken={TOKEN}"), ("/api2/json/nodes", None)], endpoint.seen


def load_sync():
    with mock.patch.dict(os.environ, {"NETBOX_SYNC_TOKEN": "x"}):
        return load("netbox_sync_shared", "scripts/netbox-sync.py")


def callers_offline():
    """The callers build their reader as before: netbox-sync's timeout and TLS choices, pbs-proxmox's subclass."""
    sync = load_sync()
    proxmox = sync.Proxmox({"endpoint": "https://192.0.2.1:8006", "insecure": True}, TOKEN)
    assert proxmox.reader.timeout == 30 and proxmox.context.verify_mode == ssl.CERT_NONE, "the old host's self-signed certificate"
    verified = sync.Proxmox({"endpoint": "https://192.0.2.1:8006", "ca": "keys/pve-management-root-ca.crt"}, TOKEN)
    assert verified.context.verify_mode == ssl.CERT_REQUIRED
    pbs = load("pbs_proxmox_shared", "scripts/pbs-proxmox.py")
    assert issubclass(pbs.Api, proxmox_read.ProxmoxReader)


def callers():
    """The two callers that turn the reader's HTTP errors into their own, as before."""
    with Server() as server:
        sync = load_sync()
        proxmox = sync.Proxmox({"endpoint": server.url, "insecure": True}, TOKEN)
        assert proxmox.get("/version")["path"] == "/api2/json/version"
        try:
            proxmox.get("/missing")
        except RuntimeError as error:
            assert str(error) == f'GET {server.url}/api2/json/missing: HTTP 404 {{"errors": "no such path"}}', error
        else:
            raise AssertionError("netbox-sync: an HTTP error is a RuntimeError")
        try:
            proxmox.get("/missing?type=vm")
        except RuntimeError as error:  # the message names the path without its query string, as before
            assert str(error).startswith(f"GET {server.url}/api2/json/missing: HTTP 404"), error
        else:
            raise AssertionError("netbox-sync: an HTTP error is a RuntimeError")

        pbs = load("pbs_proxmox_shared", "scripts/pbs-proxmox.py")
        api = pbs.Api(server.url, TOKEN)
        assert api.get("/cluster/backup", type="vm")["query"] == {"type": "vm"}
        try:
            api.get("/missing")
        except pbs.Failure as error:
            assert str(error) == "GET /missing: HTTP 404 Not Found", error
        else:
            raise AssertionError("pbs-proxmox: an HTTP error is a Failure")
        assert {method for method, _, _, _ in server.seen} == {"GET"}


def metrics_offline():
    assert job_metrics.IMPORT_URL == job_metrics.VICTORIAMETRICS_URL + "/api/v1/import/prometheus"
    with mock.patch.dict(os.environ, {}, clear=True):
        assert job_metrics.url_from("JOB_METRICS_URL") == job_metrics.IMPORT_URL
    with mock.patch.dict(os.environ, {"JOB_METRICS_URL": "off"}):
        assert job_metrics.url_from("JOB_METRICS_URL") is None
    with mock.patch.dict(os.environ, {"JOB_METRICS_URL": "http://127.0.0.1:9/x"}):
        assert job_metrics.url_from("JOB_METRICS_URL") == "http://127.0.0.1:9/x"
    pusher = load("job_success_metric_shared", "scripts/job-success-metric.py")
    with mock.patch.dict(os.environ, {"JOB_METRICS_URL": "off"}), mock.patch.object(job_metrics, "push") as push:
        pusher.main(["a", "b"])
        push.assert_not_called()
    # The merge gate's run report (TASK-112) pushes through job_metrics too: its own loader takes scripts/job_metrics.py,
    # off means no push, a malformed URL is the push's failure (exit 1), never the report's.
    report = load("merge_gate_report_shared", "scripts/merge-gate-report.py")
    assert report.load_pusher().__file__ == str(ROOT / "scripts/job_metrics.py")
    with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ, {"JOB_METRICS_URL": "off"}), \
            contextlib.redirect_stdout(io.StringIO()):
        assert report.write(gate_report(report), Path(directory), True) == 0
    with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ, {"JOB_METRICS_URL": "not a url"}), \
            contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as stderr:
        assert report.write(gate_report(report), Path(directory), True) == 1
        assert (Path(directory) / f"{'a' * 40}.report.json").exists() and "metric push failed (ValueError" in stderr.getvalue()
    # One push: the workstation helper keeps no push or URL function of its own.
    helper = (ROOT / "scripts/job-success-metric.py").read_text()
    assert "def push" not in helper and "def metrics_url" not in helper and "urlopen" not in helper


def gate_report(report):
    """A minimal run report as merge-gate-report.py builds it (no unit)."""
    return report.build([], "a" * 40, "b" * 40, "none", "pass", 0, 1.0, 2.0, "")


def metrics():
    with Server() as server:
        job_metrics.push('homelab_job_last_success_timestamp_seconds{job="j",instance="i"} 1\n', server.url + "/api/v1/import/prometheus")
        ((method, path, headers, body),) = server.seen
        assert (method, path, headers["Content-Type"]) == ("POST", "/api/v1/import/prometheus", "text/plain")
        assert body == b'homelab_job_last_success_timestamp_seconds{job="j",instance="i"} 1\n'
    with Server(post_status=500) as server:
        try:
            job_metrics.push("x 1\n", server.url)
        except OSError:
            pass
        else:
            raise AssertionError("a refused push is an OSError")

    # The workstation helper as a unit runs it: its own directory on the path, the shared push underneath.
    with Server() as server:
        pusher = load("job_success_metric_shared", "scripts/job-success-metric.py")
        with mock.patch.dict(os.environ, {"JOB_METRICS_URL": server.url + "/p"}):
            pusher.main(["netbox-autosync", "mgmt-control-01"])
        assert server.seen[0][1] == "/p" and server.seen[0][3].startswith(b'homelab_job_last_success_timestamp_seconds{job="netbox-autosync"')

    # The merge gate's run report: one push of its three samples, through job_metrics.push.
    with Server() as server, tempfile.TemporaryDirectory() as directory:
        report = load("merge_gate_report_shared", "scripts/merge-gate-report.py")
        with mock.patch.dict(os.environ, {"JOB_METRICS_URL": server.url + "/r"}), contextlib.redirect_stdout(io.StringIO()):
            assert report.write(gate_report(report), Path(directory), True) == 0
        ((method, path, _, body),) = server.seen
        assert (method, path) == ("POST", "/r") and body.count(b"homelab_merge_gate_") == 3, body


def one_address():
    """VictoriaMetrics' address is written once in scripts/; Windmill's script carries a copy that must equal it."""
    literal = job_metrics.VICTORIAMETRICS_URL.removeprefix("http://")
    holders = sorted(p.name for p in (ROOT / "scripts").glob("*.py") if literal in p.read_text())
    assert holders == ["job_metrics.py"], holders
    for script in ("windmill/f/wiki/freshness.py",):
        tree = ast.parse((ROOT / script).read_text())
        (value,) = [node.value.value for node in tree.body if isinstance(node, ast.Assign)
                    and [t.id for t in node.targets if isinstance(t, ast.Name)] == ["METRICS_URL"]]
        assert value == job_metrics.IMPORT_URL, script
    assert "job_metrics.VICTORIAMETRICS_URL" in (ROOT / "scripts/disposable-vm.py").read_text()


# State files and run locks (#362, inventory L1): scripts/local_state.py, and these files that keep their own for a
# stated reason. A new script that writes a record by rename or takes an flock uses the module.
STATE_OUTSIDE = {
    "merge-gate-report.py": "a merge-gate file: the gate copies its files into a trusted directory (#362 limitations)",
    "secrets.py": "the secret-store entry point, outside #362",
}
STATE_CODE = re.compile(r"fcntl\.flock\(|os\.replace\(|tempfile\.mkstemp\(|NamedTemporaryFile\(")


def one_state_module():
    holders = sorted(p.name for p in (ROOT / "scripts").glob("*.py") if STATE_CODE.search(p.read_text()))
    assert holders == sorted(["local_state.py", *STATE_OUTSIDE]), (
        f"a private atomic write or flock outside scripts/local_state.py: {holders}")
    for name in ("openproject_cycle.py", "openproject_dispatch.py", "ci-collector.py", "pbs-proxmox.py", "disposable-vm.py"):
        assert "local_state." in (ROOT / "scripts" / name).read_text(), f"{name} uses scripts/local_state.py"


# HTTP (#362, inventory H1, H2, R1): scripts/http_json.py holds the one redirect rule and the one redaction of a value
# in its JSON-escaped forms; these scripts send through it.
HTTP_CALLERS = ("authentik-admin.py", "windmill-admin.py", "forgejo-external-wiki.py", "media-connect.py", "wiki-admin.py",
                "garage-buckets.py", "ci-collector.py", "sdk-release-upload.py", "netbox-sync.py", "sso-check.py",
                "home-assistant-config.py", "homepage-jellyfin-key.py", "topology-model.py")
REDIRECT_RULES = ("sso-check.py", "openproject_web.py", "garage-selftest.py", "forgejo-external-wiki.py",
                  "sdk-release-upload.py", "ci-collector.py", "openproject_api.py")
REDACTIONS = ("media-connect.py", "sdk-release-upload.py", "wiki-browser-check.py")
JSON_ESCAPED = re.compile(r"json\.dumps\([^()]*\)\[1:-1\]")


def one_http_module():
    scripts = {p.name: p.read_text() for p in (ROOT / "scripts").glob("*.py")}
    rules = sorted(name for name, text in scripts.items() if "HTTPRedirectHandler" in text)
    assert rules == ["http_json.py"], f"a redirect handler outside scripts/http_json.py: {rules}"
    escaped = sorted(name for name, text in scripts.items() if JSON_ESCAPED.search(text))
    assert escaped == ["http_json.py"], f"a JSON-escaped redaction outside scripts/http_json.py: {escaped}"
    for name in sorted({*HTTP_CALLERS, *REDIRECT_RULES, *REDACTIONS}):
        assert "http_json." in scripts[name], f"{name} uses scripts/http_json.py"
    for name in HTTP_CALLERS:
        assert not re.search(r"urllib\.request\.Request\(|urlopen\(", scripts[name]), f"{name}: a request beside scripts/http_json.py"


def one_truenas_session():
    """TrueNAS (#362, inventory T1): the exporter's session and the job wait live in scripts/truenas_session.py."""
    scripts = {p.name: p.read_text() for p in (ROOT / "scripts").glob("*.py")}
    loaders = sorted(name for name, text in scripts.items() if "spec_from_file_location(\"truenas_exporter\"" in text)
    assert loaders == ["truenas_session.py"], f"the exporter's client loaded outside scripts/truenas_session.py: {loaders}"
    waits = sorted(name for name, text in scripts.items() if '"core.get_jobs"' in text)
    assert waits == ["truenas_session.py"], f"a TrueNAS job wait outside scripts/truenas_session.py: {waits}"
    for name in ("truenas-apps.py", "truenas-storage.py", "truenas-vms.py"):
        assert "truenas_session.connect(die)" in scripts[name], f"{name} connects through scripts/truenas_session.py"


def _top_level_names(tree: ast.Module) -> set[str]:
    """Every name a module defines at its top level, conditionals and try blocks included; not inside a def or class."""
    names: set[str] = set()
    todo = list(tree.body)
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
        for child in ast.walk(node) if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)) else ():
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                names.add(child.id)
        for field in ("body", "orelse", "finalbody", "handlers"):
            todo.extend(getattr(node, field, []) or [])
    return names


def sibling_attributes_exist():
    """A script that uses `module.name` of a sibling module under scripts/ names something that module defines: a
    function removed on one branch and still called on another merges without a conflict and fails only when the
    call is reached (WP #362 and #363: the wait's client)."""
    sources = {path: path.read_text() for path in sorted((ROOT / "scripts").glob("*.py"))}
    trees = {path.stem: ast.parse(text) for path, text in sources.items()}
    defined = {stem: _top_level_names(tree) for stem, tree in trees.items()}
    missing = []
    for path, text in sources.items():
        tree = trees[path.stem]
        aliases = {}
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in defined:
                        aliases[alias.asname or alias.name] = alias.name
        rebound = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
        rebound |= {arg.arg for node in ast.walk(tree) if isinstance(node, ast.arguments)
                    for arg in node.args + node.kwonlyargs + node.posonlyargs}
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases
                    and node.value.id not in rebound and node.attr not in defined[aliases[node.value.id]]):
                missing.append(f"{path.name}:{node.lineno} {node.value.id}.{node.attr} (scripts/{aliases[node.value.id]}.py)")
    assert not missing, "a sibling module's name that it does not define:\n  " + "\n  ".join(missing)


def main():
    reader_offline()
    callers_offline()
    metrics_offline()
    one_address()
    one_state_module()
    one_http_module()
    one_truenas_session()
    sibling_attributes_exist()
    # From here on loopback HTTP servers.
    if os.environ.get("MERGE_GATE_NO_LOOPBACK") == "1":  # the merge gate's steps unit denies localhost (TASK-064)
        print("SKIPPED HTTP cases against loopback servers: no loopback in the merge gate's steps unit (CI runs it)")
        print("PASS: the shared Proxmox reader and metrics push, their callers' construction and VictoriaMetrics' "
              "address defined once (no loopback here)")
        return
    reader()
    callers()
    metrics()
    print("PASS: one GET-only Proxmox client and one job-metrics push for the scripts, VictoriaMetrics' address defined once")


if __name__ == "__main__":
    main()
