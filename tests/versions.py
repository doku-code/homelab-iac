#!/usr/bin/env python3
"""Version metrics (TASK-131), offline: Renovate's report as gauges (services/renovate/versions.py), the component
list it reads (services/renovate/components.json, written by `make docs-maps`), the CronJob that runs it, the version
dashboard (scripts/grafana-dashboards.py, versions.json) and the alert group software-lifecycle.

  - the conversion of a synthetic report in Renovate 45.14.1's report shape (tests/fixtures/renovate/report.json):
    states, classes, versions, ages, problems and branch results; the class agrees with scripts/renovate-coverage.py's
  - bounded cardinality and label hygiene: one series per component and state at most, versions only on the info and
    image series, every label value from a closed set or our own inventory, never a pull request title or a message
  - the CronJob reads what the converter expects where Renovate writes it, and pushes where VictoriaMetrics listens
  - every dashboard and alert query names only series the converter or kube-state-metrics' allow-list produces, and
    only their labels; every query parses (the offline PromQL of tests/observability.py), and the rules fire as meant
    on synthetic series (stale run, suspended, push missing, drift, approval per risk class), never per release

No cluster, no network, no registry.
"""
import contextlib
import copy
import importlib.util
import io
import json
import os
import re
import socket
import sys
import tempfile
import threading
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "tests/fixtures/renovate/report.json"
DASHBOARD = ROOT / "services/observability/dashboards/Engineering/versions.json"
NOW = 1_796_700_000  # 2026-12-08 02:40 UTC
DAY = 86400
METRIC = re.compile(r"\bhomelab_renovate_[a-z_]+")
LABEL_VALUE = re.compile(r"[0-9A-Za-z._+:@/ -]{0,64}")


def load(name, path):
    sys.dont_write_bytecode = True  # no __pycache__ beside the files of the ConfigMap
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


versions = load("versions", ROOT / "services/renovate/versions.py")
coverage = load("renovate_coverage", ROOT / "scripts/renovate-coverage.py")
obs = load("observability_checks", ROOT / "tests/observability.py")


def stamp(text):
    import calendar
    import time
    return float(calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%S")))


def inventory():
    return json.loads((ROOT / coverage.COMPONENTS).read_text())


def report():
    return json.loads(SAMPLE.read_text())


def by_id(name):
    return coverage.slug(name)


def component_list():
    """components.json is what `make docs-maps` writes; ids are unique; each image entry is literally in its file."""
    data = inventory()
    assert (ROOT / coverage.COMPONENTS).read_text() == coverage.components_text(), "stale components.json: run make docs-maps"
    ids = [c["id"] for c in data["components"]]
    assert len(ids) == len(set(ids)) == len(coverage.load_rows()), "one id per component"
    assert all(re.fullmatch(r"[a-z0-9-]{1,60}", i) for i in ids)
    images = [(c["image"]["namespace"], c["image"]["repository"]) for c in data["components"] if c["image"]]
    assert len(images) == len(set(images)) >= 5, "one component per image and namespace (the dashboard joins on them)"
    for c in data["components"]:
        if c["image"]:
            tag = c["desired"].split("@sha256:")[0]
            assert f"{c['image']['repository']}:{tag}" in (ROOT / c["files"][0]).read_text(), c["id"]
        assert c["risk"] in ("platform-base", "ordinary")
    assert data["rules"] == coverage.update_rules() and data["repository"] == "Homelab/homelab-iac"
    risky = {c["id"] for c in data["components"] if c["risk"] == "platform-base"}
    assert by_id("Argo CD (chart argo-cd; server, repo server, controller, Redis)") in risky and by_id("Homepage") not in risky
    return data


def conversion(data):
    """The sample report, converted: what each state, class and version is."""
    samples = versions.series(data, report(), NOW)
    info = {labels["component"]: labels for name, labels, _ in samples if name == "homelab_renovate_component_info"}
    assert set(info) == {c["id"] for c in data["components"]}

    def states(component):
        return {l["state"] for n, l, v in samples if n == "homelab_renovate_component_state" and l["component"] == component and v == 1}

    def value(name, component):
        found = [v for n, l, v in samples if n == name and l.get("component") == component]
        return found[0] if found else None

    argo, homepage, ansible = by_id("Argo CD (chart argo-cd; server, repo server, controller, Redis)"), by_id("Homepage"), by_id("Ansible (controller)")
    paramiko = by_id("Python packages of the controller (paramiko, pytz)")
    renovate, traefik = by_id("Renovate"), by_id("Edge proxy (Traefik)")
    seeder = by_id("OpenProject seeder (PostgreSQL client, pg_isready)")
    sidecars = by_id("Homepage (Python sidecars)")
    assert {k: info[argo][k] for k in ("class", "latest", "risk", "desired")} == {
        "class": "pending update", "latest": "10.20.4", "risk": "platform-base", "desired": "10.18.1"}, info[argo]
    assert states(argo) == {"update_available", "needs_approval"}
    assert value("homelab_renovate_component_approval_released_timestamp_seconds", argo) == stamp("2026-11-20T10:00:00")
    # A pull request open; the digest pin Renovate also proposes is not an update; desired is the tag without its digest.
    assert states(homepage) == {"update_available", "pr_open"} and (info[homepage]["latest"], info[homepage]["desired"]) == ("v2.9.0", "v2.8.0")
    assert value("homelab_renovate_component_update_released_timestamp_seconds", homepage) == stamp("2026-12-01T00:00:00")
    # A major awaiting approval and a minor not scheduled: the newest is the latest, the oldest release is the age.
    assert states(ansible) == {"update_available", "needs_approval", "blocked"} and info[ansible]["latest"] == "15.1.0"
    assert value("homelab_renovate_component_approval_released_timestamp_seconds", ansible) == stamp("2026-11-10T00:00:00")
    assert value("homelab_renovate_component_update_released_timestamp_seconds", ansible) == stamp("2026-11-10T00:00:00")
    assert states(paramiko) == {"update_available", "pr_open", "security"}
    assert states(renovate) == {"update_available", "blocked"}, "release age pending: blocked, no pull request"
    assert value("homelab_renovate_component_update_released_timestamp_seconds", renovate) is None, "no release date: no age"
    # renovate.json switches the seeder's major off: no update, tracked under its constraint.
    assert (info[seeder]["class"], info[seeder]["latest"], states(seeder)) == ("tracked with a constraint", "18.7-alpine", set())
    assert (info[traefik]["class"], info[traefik]["latest"]) == ("missing coverage", versions.NOT_REPORTED)
    assert (info[sidecars]["class"], info[sidecars]["latest"]) == ("automatically tracked", "3.13.18-alpine3.24")
    pinned = [c["id"] for c in data["components"] if c["class"] == "intentionally pinned" and not c["deps"]]
    assert pinned and all(info[i]["class"] == "intentionally pinned" and info[i]["latest"] == versions.NOT_REPORTED for i in pinned)
    problems = {(l["repository"], l["level"]): v for n, l, v in samples if n == "homelab_renovate_repository_problems"}
    assert problems[("Homelab/homelab-iac", "error")] == 1 and problems[("Homelab/homelab-iac", "warn")] == 1, "info is not counted"
    branches = {(l["repository"], l["result"]): v for n, l, v in samples if n == "homelab_renovate_repository_branches"}
    assert branches[("Homelab/homelab-iac", "needs-approval")] == 2 and branches[("Homelab/homelab-iac", "other")] == 1
    assert ("homelab_renovate_component_image", {"component": homepage, "namespace": "homepage", "repository": "ghcr.io/gethomepage/homepage",
                                                 "version": "v2.8.0"}, NOW) in samples, "valued with the push time, as the info series"
    # Only images of long-running workloads are compared: a CronJob's (Renovate itself, the Python of versions, Plane's
    # mirror) or a Helm values file's image has no image series, so its running cell reads "not reported".
    kinds = {c["id"]: c["image"]["kind"] for c in data["components"] if c["image"]}
    imaged = {l["component"] for n, l, _ in samples if n == "homelab_renovate_component_image"}
    assert imaged == {i for i, k in kinds.items() if k in versions.LONG_RUNNING} and len(imaged) >= 4, (imaged, kinds)
    assert kinds[renovate] == "CronJob" and renovate not in imaged and kinds[by_id("NetBox (image)")] == "Helm values"
    # A report without the repository of the inventory: the run's series only, no component is guessed.
    other = {"repositories": {"doku-automation/doku-secrets-sdk": report()["repositories"]["doku-automation/doku-secrets-sdk"]}}
    assert not [n for n, _, _ in versions.series(data, other, NOW) if n.startswith("homelab_renovate_component_")]
    return samples


def consistency(data):
    """In-run classes agree with scripts/renovate-coverage.py's on the same report, wherever that one derives a class
    (not where its snapshot rule applies)."""
    extracted = coverage.from_report(SAMPLE)
    deps = versions.deps_of(report(), data["repository"], data["rules"])
    compared = 0
    for row, component in zip(coverage.load_rows(), data["components"]):
        kind, _ = coverage.classify(row, extracted)
        if kind == "snapshot older than pin":
            continue
        entries = [e for e in deps if versions.owned(component, e[0], e[1].get("depName"))]
        assert versions.classify(component, entries) == kind, (component["id"], kind)
        compared += 1
    assert compared >= 20, compared


def hygiene(data, samples):
    """Bounded and clean: one series per component and state at most; label names fixed per metric; values short, from
    a closed set or our inventory; nothing of a title or a message."""
    keys = {}
    for name, labels, _ in samples:
        keys.setdefault(name, set()).add(tuple(sorted(labels)))
        assert all(LABEL_VALUE.fullmatch(str(v)) for v in labels.values()), labels
    assert all(len(k) == 1 for k in keys.values()), f"fixed label names per metric: {keys}"
    seen = [(n, l.get("component"), l.get("state")) for n, l, _ in samples if n.startswith("homelab_renovate_component_")]
    assert len(seen) == len(set(seen)), "one series per component and state"
    components, repositories = len(data["components"]), len(report()["repositories"])
    bound = 1 + components * (1 + len(versions.STATES) + 3) + repositories * (len(versions.LEVELS) + len(versions.RESULTS))
    assert len(samples) <= bound and len(samples) < 1000, (len(samples), bound)
    versioned = {n for n, l, _ in samples if {"desired", "latest", "version"} & set(l)}
    assert versioned == {"homelab_renovate_component_info", "homelab_renovate_component_image"}, "versions only on info series"
    for name, labels, _ in samples:
        assert labels.get("class", "pending update") in coverage.CLASSES and labels.get("class") != "snapshot older than pin"
        assert labels.get("state", "update_available") in versions.STATES and labels.get("result", "done") in versions.RESULTS
        assert labels.get("level", "warn") in versions.LEVELS.values() and labels.get("risk", "ordinary") in ("ordinary", "platform-base")
    text = versions.text(samples)
    for line in text.splitlines():
        assert re.fullmatch(r'homelab_renovate_[a-z_]+(\{[a-z_]+="[^"\\\n]*"(,[a-z_]+="[^"\\\n]*")*\})? -?[0-9.e+]+', line), line
    for free in ("quoted", "synthetic", "Update ", "SECURITY", "with quotes"):
        assert free not in text, f"free text in a label: {free}"
    assert versions.label_value("v1@sha256:" + "a" * 64) == "v1@sha256:" + "a" * 12 and versions.label_value('x"y\n') == "x_y_"
    assert versions.version_of("sha256:" + "b" * 64) == "sha256:" + "b" * 12 and versions.version_of("v2@sha256:" + "c" * 64) == "v2"
    # A value that reaches text() unsanitized (an id, an app or a namespace of components.json) is escaped.
    assert versions.text([("m", {"app": 'a"b\\c\nd'}, 1)]) == 'm{app="a\\"b\\\\c\\nd"} 1\n'
    quoted = copy.deepcopy(data)
    quoted["components"][0]["app"] = 'say "hi"'
    line = next(l for l in versions.text(versions.series(quoted, report(), NOW)).splitlines() if 'app="say' in l)
    assert 'app="say \\"hi\\""' in line, line


def wiring():
    """The CronJob: Renovate writes the report the converter reads; the converter reads the component list from the
    ConfigMap and pushes to the in-cluster name of VictoriaMetrics."""
    job = yaml.safe_load((ROOT / "services/renovate/cronjob.yaml").read_text())
    pod = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    (renovate,), (convert,) = pod["initContainers"], pod["containers"]
    mounts = {m["name"]: m["mountPath"] for m in renovate["volumeMounts"]}
    assert versions.COMPONENTS == f"{mounts['config']}/components.json" and versions.REPORT == f"{mounts['report']}/report.json"
    assert {m["name"] for m in convert["volumeMounts"]} == {"config", "report"}, "never Renovate's clones and cache"
    assert convert["command"][-1] == f"{mounts['config']}/versions.py"
    config = (ROOT / "services/renovate/config.js").read_text()
    assert "reportType: 'file'," in config and f"reportPath: '{versions.REPORT}'," in config
    files = yaml.safe_load((ROOT / "services/renovate/kustomization.yaml").read_text())["configMapGenerator"][0]["files"]
    assert {"config.js", "versions.py", "components.json"} <= set(files)
    access = {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all((ROOT / "services/observability/access.yaml").read_text())}
    port = access[("Service", "victoria-metrics")]["spec"]["ports"][0]["port"]
    assert versions.IMPORT_URL == f"http://victoria-metrics.monitoring.svc:{port}/api/v1/import/prometheus"
    assert "kube_pod_container_info" in yaml.safe_load((ROOT / "services/observability/kube-state-metrics.yaml").read_text())["metricAllowlist"]
    assert not re.search(r"\b(requests|yaml)\b", (ROOT / "services/renovate/versions.py").read_text().split('"""', 2)[2].split("def ")[0]), \
        "standard library only: the image is plain Python"


def queries_and_rules(samples):
    """Dashboard and alerts ask only for series and labels that exist; everything parses."""
    board = json.loads(DASHBOARD.read_text())
    targets = [(t["expr"], t.get("legendFormat", "")) for p in board["panels"] for t in p.get("targets", [])]
    rules = [r for g in yaml.safe_load((ROOT / "services/observability/alerts.yml").read_text())["groups"]
             if g["name"] == "software-lifecycle" for r in g["rules"]]
    assert [r["alert"] for r in rules] == ["RenovateRunStale", "RenovateSuspended", "RenovateUnobserved", "VersionMetricsStale",
                                           "VersionDrift", "VersionApprovalPending"]
    produced = {n for n, _, _ in samples}
    allowed = set(yaml.safe_load((ROOT / "services/observability/kube-state-metrics.yaml").read_text())["metricAllowlist"])
    labels = {k for _, l, _ in samples for k in l} | {"namespace", "cronjob", "image_spec", "running", "repository", "version"}
    for expr, legend in targets + [(r["expr"], "") for r in rules]:
        obs.PromQL(expr)  # parses
        assert obs.balanced(expr), expr
        assert set(METRIC.findall(expr)) <= produced, sorted(set(METRIC.findall(expr)) - produced)
        assert set(re.findall(r"\bkube_[a-z_]+", expr)) <= allowed, expr
        used = set(re.findall(r"(\w+)\s*(?:=~|!=|!~|=)\s*\"", expr)) | set(re.findall(r"\{\{(\w+)\}\}", legend))
        for group in re.findall(r"\b(?:by|on|group_left)\s*\(([^)]*)\)", expr):
            used |= {g.strip() for g in group.split(",") if g.strip()}
        assert used <= labels, f"{expr}: {sorted(used - labels)}"
    assert board["uid"] == "versions" and any(l["url"] == "https://git.doku-lab.net/doku-renovate" for l in board["links"])
    table = next(p for p in board["panels"] if p["title"] == "Each component")
    assert {"matcher": {"id": "byName", "options": "running"}, "properties": [{"id": "noValue", "value": "not reported"}]} in table["fieldConfig"]["overrides"]
    for rule in rules:
        assert obs.duration(rule["for"]) >= 1800 and rule["labels"]["severity"] == "warning", rule["alert"]
        assert not {"latest", "desired", "depName", "result"} & set(re.findall(r"\b(?:by|on)\s*\(([^)]*)\)", rule["expr"])), "never per release"
    return {r["alert"]: r for r in rules}, board


def at_times(times, build):
    """[(labels with __name__, [(t, v)])] of the samples build(t) gives at each time."""
    found = {}
    for t in times:
        for name, labels, value in build(t):
            key = tuple(sorted({**labels, "__name__": name}.items()))
            found.setdefault(key, []).append((t, value))
    return [(dict(k), v) for k, v in found.items()]


def gauge(name, labels, value, start, end, step=60):
    return ({**labels, "__name__": name}, [(t, value(t) if callable(value) else value) for t in range(start, end + 1, step)])


def behaviour(rules, data, board):
    """The rules on synthetic series."""
    cron = {"namespace": "renovate", "cronjob": "renovate"}
    start, end = NOW - 2 * DAY, NOW

    def fires(name, series, at=end):
        return obs.firing(rules[name], series, at)

    stale = [gauge("kube_cronjob_status_last_successful_time", cron, NOW - 9 * 3600, start, end),
             gauge("kube_cronjob_spec_suspend", cron, 0, start, end)]
    assert fires("RenovateRunStale", stale) and not fires("RenovateRunStale", [stale[0], gauge("kube_cronjob_spec_suspend", cron, 1, start, end)])
    assert not fires("RenovateRunStale", [gauge("kube_cronjob_status_last_successful_time", cron, lambda t: t - 3600, start, end), stale[1]])
    assert fires("RenovateSuspended", [gauge("kube_cronjob_spec_suspend", cron, 1, start, end)])
    assert not fires("RenovateSuspended", [gauge("kube_cronjob_spec_suspend", cron, lambda t: int(t > end - 20 * 3600), start, end)])
    assert fires("RenovateUnobserved", []) and not fires("RenovateUnobserved", [stale[1]])

    # Pushes every four hours, one sample each, as the CronJob does.
    runs = list(range(start, end + 1, 4 * 3600))
    success = gauge("kube_cronjob_status_last_successful_time", cron, lambda t: max(r for r in runs if r <= t) + 30, start, end)
    pushed = at_times(runs, lambda t: [("homelab_renovate_report_timestamp_seconds", {}, t)])
    assert not fires("VersionMetricsStale", [success] + pushed), "each run pushed"
    assert fires("VersionMetricsStale", [success] + at_times([r for r in runs if r < end - 10 * 3600], lambda t: [("homelab_renovate_report_timestamp_seconds", {}, t)]))
    assert fires("VersionMetricsStale", [success]), "never pushed"
    assert not fires("VersionMetricsStale", [gauge("kube_cronjob_status_last_successful_time", cron, start, start, end)] +
                     at_times([start], lambda t: [("homelab_renovate_report_timestamp_seconds", {}, t)])), "a failing Renovate is not this"

    # Drift: Git deploys homepage v2.8.0; a container runs another tag, the same, or none.
    converted = at_times(runs, lambda t: versions.series(data, report(), t))

    def container(tag, repository="ghcr.io/gethomepage/homepage", namespace="homepage"):
        return gauge("kube_pod_container_info", {"namespace": namespace, "pod": "homepage-abc", "container": "homepage",
                                                 "image_spec": f"{repository}:{tag}@sha256:{'0' * 64}"}, 1, start, end)

    homepage = by_id("Homepage")
    drifted = fires("VersionDrift", converted + [container("v2.7.0")])
    assert {dict(k)["component"] for k in drifted} == {homepage}, drifted
    assert not fires("VersionDrift", converted + [container("v2.8.0")]) and not fires("VersionDrift", converted), "same tag, or not running"
    assert not fires("VersionDrift", converted + [container("v2.7.0")], at=start + 12 * 3600), "a day first"

    # Approval: one alert per risk class (argo-cd 18 days, ansible's major 28 days), none while recent.
    pending = fires("VersionApprovalPending", converted)
    assert {dict(k)["risk"] for k in pending} == {"platform-base", "ordinary"} and len(pending) == 2, pending
    early = [NOW - 20 * DAY + r - start for r in runs]
    assert not fires("VersionApprovalPending", at_times(early, lambda t: versions.series(data, report(), t)), at=early[-1])

    # The table's running column: the tag for the image components that run, nothing (shown "not reported") elsewhere.
    table = next(p for p in board["panels"] if p["title"] == "Each component")
    running = obs.PromQL(table["targets"][1]["expr"]).evaluate(converted + [container("v2.7.0")], end)
    assert [(l["component"], l["running"]) for l, _ in running] == [(homepage, "v2.7.0")], running
    current = obs.PromQL(table["targets"][0]["expr"]).evaluate(converted, end)
    assert len(current) == len(data["components"]), "one current row per component"


class Importer:
    """A local import API on 127.0.0.1 that answers each request with `answer` (raw bytes) and records the bodies."""

    def __init__(self, answer):
        self.answer, self.bodies = answer, []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}/api/v1/import/prometheus"
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                data = b""
                while b"\r\n\r\n" not in data:
                    data += conn.recv(65536)
                head, body = data.split(b"\r\n\r\n", 1)
                length = int(re.search(rb"(?i)content-length: (\d+)", head).group(1))
                while len(body) < length:
                    body += conn.recv(65536)
                self.bodies.append(body.decode())
                conn.sendall(self.answer)

    def close(self):
        self.sock.close()


def run_main(args):
    """versions.main() as the container runs it: (exit code, its JSON lines)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = versions.main(args)
    return code, [json.loads(line) for line in out.getvalue().splitlines() if line.startswith("{")]


@contextlib.contextmanager
def recorded_pushes():
    """versions.push replaced by a recorder: the cases that need no socket run in the merge gate too."""
    bodies, real = [], versions.push
    versions.push = lambda body, url: bodies.append(body)
    try:
        yield bodies
    finally:
        versions.push = real


def failures():
    """versions never fails the Job: a malformed report, a refused push, a cut or garbled answer all exit 0 with one
    JSON line naming the exception's type (never its message), and no push or exactly one whole push."""
    components = str(ROOT / "services/renovate/components.json")
    expected = versions.text(versions.series(inventory(), report(), NOW))
    url = "http://import.invalid/api/v1/import/prometheus"
    with tempfile.TemporaryDirectory() as work, recorded_pushes() as bodies:
        cases = {"repositories null": {"repositories": None},
                 "branches a string": {"repositories": {"Homelab/homelab-iac": {"branches": "x", "packageFiles": {}}}},
                 "a dependency a list": {"repositories": {"Homelab/homelab-iac": {"packageFiles": {"regex": [{"packageFile": "Makefile", "deps": [[1]]}]}}}},
                 "updates a number": {"repositories": {"Homelab/homelab-iac": {"packageFiles": {"regex": [
                     {"packageFile": "Makefile", "deps": [{"depName": "argo-cd", "updates": 3}]}]}}}},
                 "a list": [1, 2]}
        for label, body in cases.items():
            path = Path(work) / "report.json"
            path.write_text(json.dumps(body))
            code, lines = run_main(["--components", components, "--report", str(path), "--url", url])
            assert code == 0 and len(lines) == 1 and "nothing pushed" in lines[0]["msg"], (label, lines)
            assert re.fullmatch(r"[A-Za-z]+Error|[A-Za-z]+Exception", lines[0]["error"]), (label, lines)
        (Path(work) / "cut.json").write_text(SAMPLE.read_text()[:500])
        code, lines = run_main(["--components", components, "--report", str(Path(work) / "cut.json"), "--url", url])
        assert code == 0 and lines[0]["error"] == "JSONDecodeError", lines
        code, lines = run_main(["--components", components, "--report", str(Path(work) / "missing.json"), "--url", url])
        assert code == 0 and lines[0]["error"] == "FileNotFoundError" and lines[0]["report_bytes"] is None, lines
        assert bodies == [], "nothing pushed from a report that does not convert"
        # The sample converts and is pushed whole, once.
        code, lines = run_main(["--components", components, "--report", str(SAMPLE), "--url", url])
        assert code == 0 and lines[0]["msg"] == "versions: pushed" and lines[0]["peak_mib"] > 0, lines
        assert len(bodies) == 1 and bodies[0].count("\n") == expected.count("\n"), "one whole push"
    if os.environ.get("MERGE_GATE_NO_LOOPBACK") == "1":  # the merge gate's steps unit denies localhost (TASK-064)
        print("SKIPPED versions push to a local import API: no loopback in the merge gate's steps unit (CI runs it)")
        print("SKIPPED versions push to a closed local port: no loopback in the merge gate's steps unit (CI runs it)")
        return
    # The real transport: a local import API receives the one whole push.
    importer = Importer(b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n")
    try:
        code, lines = run_main(["--components", components, "--report", str(SAMPLE), "--url", importer.url])
    finally:
        importer.close()
    assert code == 0 and lines[0]["msg"] == "versions: pushed", lines
    assert len(importer.bodies) == 1 and importer.bodies[0].count("\n") == expected.count("\n"), "one whole push"
    # Refused (a closed local port), a cut answer, a garbled status line, a server error: exit 0, the type only.
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()
    secret_url = f"http://user:synthetic-secret@127.0.0.1:{port}/api/v1/import/prometheus"
    code, lines = run_main(["--components", components, "--report", str(SAMPLE), "--url", secret_url])
    assert code == 0 and lines[0]["msg"] == "versions: push failed" and "synthetic-secret" not in json.dumps(lines), lines
    for answer, error in ((b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\npartial", "IncompleteRead"),
                          (b"garbage\r\n\r\n", "BadStatusLine"),
                          (b"HTTP/1.1 500 Internal Server Error\r\nContent-Length: 0\r\n\r\n", "HTTPError")):
        server = Importer(answer)
        try:
            code, lines = run_main(["--components", components, "--report", str(SAMPLE), "--url", server.url])
        finally:
            server.close()
        assert code == 0 and lines == [dict(lines[0], msg="versions: push failed", error=error)], (error, lines)
        assert len(server.bodies) == 1 and server.bodies[0].count("\n") == expected.count("\n"), "the one push was whole"


def bump(rules, data, board):
    """A deployed bump: homepage v2.8.0, then v2.9.0 merged and pushed within the 12 h window. Only the newest pin
    counts: no drift once v2.9.0 runs, drift only while the running tag differs from v2.9.0."""
    start, end = NOW - 2 * DAY, NOW
    bumped = copy.deepcopy(data)
    homepage = by_id("Homepage")
    next(c for c in bumped["components"] if c["id"] == homepage)["desired"] = "v2.9.0@sha256:" + "1" * 64
    switch = end - 6 * 3600  # the push of the new pin, six hours before the evaluation: both pins in the window
    runs = range(start, end + 1, 4 * 3600)
    pushed = at_times(runs, lambda t: versions.series(data if t < switch else bumped, report(), t))
    table = next(p for p in board["panels"] if p["title"] == "Each component")
    drift_column = obs.PromQL(table["targets"][-1]["expr"])
    stat = obs.PromQL(next(p for p in board["panels"] if p["title"] == "Running tag differs from Git")["targets"][0]["expr"])

    def pod(tag, since=start):
        return gauge("kube_pod_container_info", {"namespace": "homepage", "pod": f"homepage-{tag}", "container": "homepage",
                                                 "image_spec": f"ghcr.io/gethomepage/homepage:{tag}@sha256:{'0' * 64}"}, 1, since, end)

    # The rollout: the v2.8.0 pod goes ten minutes after the new pin is pushed, the v2.9.0 pod comes.
    new_running = [(pod("v2.8.0")[0], [(t, 1) for t in range(start, switch + 600, 60)]), pod("v2.9.0", switch + 600)]
    assert drift_column.evaluate(pushed + new_running, end) == [], "the new tag runs: no drift, the old pin is not compared"
    assert stat.evaluate(pushed + new_running, end) == [({}, 0.0)]
    stuck = drift_column.evaluate(pushed + [pod("v2.8.0")], end)
    assert [l["component"] for l, _ in stuck] == [homepage], "still the old tag after the bump: drift"
    rule = obs.PromQL(rules["VersionDrift"]["expr"]).evaluate(pushed + [pod("v2.8.0")], end)
    assert [(l["component"], l["version"]) for l, _ in rule] == [(homepage, "v2.9.0")], "the newest pin only"
    assert obs.PromQL(rules["VersionDrift"]["expr"]).evaluate(pushed + new_running, end) == []


def risk_change(rules, data, board):
    """A component whose risk class changes between two pushes inside the window: one risk per component (the newest),
    the rule and the panel evaluate without a many-to-many match."""
    start, end = NOW - DAY, NOW
    changed = copy.deepcopy(data)
    argo = by_id("Argo CD (chart argo-cd; server, repo server, controller, Redis)")
    next(c for c in changed["components"] if c["id"] == argo)["risk"] = "ordinary"
    switch = end - 6 * 3600
    pushed = at_times(range(start, end + 1, 4 * 3600), lambda t: versions.series(data if t < switch else changed, report(), t))
    risks = {dict(k)["risk"] for k in obs.firing(rules["VersionApprovalPending"], pushed, end)}
    assert risks == {"ordinary"}, f"argo-cd counts in its new class only: {risks}"
    panel = next(p for p in board["panels"] if p["title"] == "Oldest pending update, per risk class")
    ages = obs.PromQL(panel["targets"][0]["expr"]).evaluate(pushed, end)
    assert {l["risk"] for l, _ in ages} == {"ordinary"}, ages


def main():
    data = component_list()
    samples = conversion(data)
    consistency(data)
    hygiene(data, samples)
    wiring()
    rules, board = queries_and_rules(samples)
    behaviour(rules, data, board)
    failures()
    bump(rules, data, board)
    risk_change(rules, data, board)
    print(f"PASS: version metrics of {len(data['components'])} components from a Renovate report ({len(samples)} series, "
          "bounded, clean labels), classes as the coverage inventory derives them, the CronJob wired (the report alone shared), "
          "every dashboard and alert query on produced series, the software-lifecycle rules fire as meant and never per release; "
          "versions exits 0 on a malformed report, a refused, cut or garbled push; a deployed bump shows no drift; a risk change "
          "keeps one risk per component")


if __name__ == "__main__":
    main()
