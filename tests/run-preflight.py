#!/usr/bin/env python3
"""Offline tests of the preflight before a memory-heavy manual run (TASK-130): scripts/run-preflight.py on recorded
answers, and make renovate-run with a stubbed kubectl. Nothing reaches Alertmanager, VictoriaMetrics or the cluster.

Recorded answers (tests/fixtures/run-preflight/), in the shapes the real APIs return:
- alerts.json: Alertmanager's GET /api/v2/alerts, a list of gettableAlert (labels, annotations, startsAt, endsAt,
  fingerprint, receivers, updatedAt, generatorURL, status {state active|suppressed|unprocessed, silencedBy,
  inhibitedBy}), as Alertmanager's OpenAPI document api/v2/openapi.yaml defines it;
- nodes.json: kubectl get nodes -o json, a v1 List of Node (metadata.name, spec.unschedulable and spec.taints when
  set, status.allocatable.memory, status.conditions with type Ready);
- metrics.json: VictoriaMetrics' /api/v1/query, the Prometheus query API's instant vector ({status, data {resultType,
  result [{metric, value [time, "string"]}]}}), with the label names of this repository's collectors (instance is the
  host's name, as HostSilent and KubernetesNodesLost read it; kube-state-metrics' node).
"""
import copy
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends (TASK-112)

TMP = Path(scratch.install(Path(__file__).stem))
FIXTURES = ROOT / "tests/fixtures/run-preflight"
MIB = 1024 * 1024

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("run_preflight", ROOT / "scripts/run-preflight.py")
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

ALERTS = json.loads((FIXTURES / "alerts.json").read_text())
NODES = json.loads((FIXTURES / "nodes.json").read_text())
METRICS = json.loads((FIXTURES / "metrics.json").read_text())


def readers(alerts=None, nodes=None, metrics=None, fail=()):
    alerts = ALERTS if alerts is None else alerts
    nodes = NODES if nodes is None else nodes
    metrics = METRICS if metrics is None else metrics

    def read_alerts(url):
        if "alerts" in fail:
            raise OSError("connection refused")
        return copy.deepcopy(alerts)

    def read_nodes(context):
        assert context == "doku-lab"
        if "nodes" in fail:
            raise P.ReadError("kubectl get nodes: exit 1: Unable to connect to the server")
        return copy.deepcopy(nodes)

    def read_metric(url, expression):
        if "metrics" in fail:
            raise P.ReadError("VictoriaMetrics: error")
        key = next((k for k in ("node_memory_MemAvailable_bytes", "node_memory_MemTotal_bytes") if k in expression), "requested")
        if key != "requested":
            listed = "|".join(n["metadata"]["name"] for n in nodes["items"]) or "none"
            assert f'instance=~"{listed}"' in expression, expression
        return copy.deepcopy(metrics[key]["data"]["result"])
    return {"alerts": read_alerts, "nodes": read_nodes, "metric": read_metric}


def run(need=1536 * MIB, **kwargs):
    return P.preflight(need, "http://alertmanager.invalid:9093", "doku-lab", "http://metrics.invalid:8428", readers(**kwargs))


def alert(name, severity, instance=""):
    labels = {"alertname": name, "severity": severity, **({"instance": instance} if instance else {})}
    return {"labels": labels, "annotations": {}, "status": {"state": "active", "silencedBy": [], "inhibitedBy": []},
            "startsAt": "2026-12-08T12:00:00.000Z", "endsAt": "2026-12-08T13:30:00.000Z", "fingerprint": "0", "receivers": [{"name": "discord"}],
            "updatedAt": "2026-12-08T13:20:00.000Z", "generatorURL": ""}


def definitions():
    """One definition each: the capacity alerts exist, the margin is MemoryAvailableLow's, the needs are the manifests'."""
    groups = yaml.safe_load((ROOT / "services/observability/alerts.yml").read_text())["groups"]
    names = {r["alert"] for g in groups for r in g["rules"] if "alert" in r}
    missing = sorted(set(P.CAPACITY_ALERTS) - names)
    assert not missing, f"capacity alerts not in services/observability/alerts.yml: {missing}"
    assert {"KubernetesNodeNotReady", "EtcdMembersMissing", "ProxmoxHostSilent", "MemoryAvailableLow", "MemoryThrashing"} <= set(P.CAPACITY_ALERTS)
    assert P.margin_share() == 0.15
    changed = (ROOT / "services/observability/alerts.yml").read_text().replace("node_memory_MemTotal_bytes < 0.15", "node_memory_MemTotal_bytes < 0.2", 1)
    assert P.margin_share(changed) == 0.2, "read from alerts.yml, not a copy"
    cronjob = yaml.safe_load((ROOT / "services/renovate/cronjob.yaml").read_text())
    assert P.pod_request(cronjob) == 1536 * MIB, "Renovate's init container: 1536Mi (versions, 32Mi, runs after it)"
    bigger = copy.deepcopy(cronjob)
    bigger["spec"]["jobTemplate"]["spec"]["template"]["spec"]["initContainers"][0]["resources"]["requests"]["memory"] = "2Gi"
    assert P.pod_request(bigger) == 2048 * MIB, "the number comes from the manifest"
    values = yaml.safe_load((ROOT / "services/openproject/values.yaml").read_text())
    assert P.value_at(values, "resources.requests.memory") == 1536 * MIB
    assert [P.quantity(q) for q in ("8121700Ki", "1536Mi", "3Gi", "512M", "1073741824")] == [8121700 * 1024, 1536 * MIB, 3072 * MIB, 512 * 10 ** 6, 1073741824]


def scenarios():
    # ok: a warning that is no capacity alert, and a silenced memory warning on a host that carries no k3s node.
    code, lines = run()
    assert code == 0 and lines[-1].startswith("preflight: ok"), lines
    assert any(l.startswith("alert RenovateRunStale (warning, active): noted") for l in lines)
    assert any(l.startswith("alert MemoryAvailableLow infra-pbs-01 (warning, suppressed): noted") for l in lines)
    per_node = [l for l in lines if l.startswith("node ")]
    assert [l.split(":")[0] for l in per_node] == ["node k3s-server-01", "node k3s-server-02", "node k3s-server-03"]
    assert per_node[1].endswith(": fits") and per_node[0].endswith(": too little") and per_node[2].endswith(": too little"), per_node
    assert "available 4608 MiB of 11929 (needs 1536 + margin 1789)" in per_node[1], per_node[1]
    # One critical alert, whatever it is (here silenced: a silence hides the message, not the condition).
    silenced = alert("PostgresMemberMissing", "critical", "postgresql-02")
    silenced["status"] = {"state": "suppressed", "silencedBy": ["x"], "inhibitedBy": []}
    code, lines = run(alerts=ALERTS + [silenced])
    assert code == 1 and lines[-1] == "preflight: refused: PostgresMemberMissing postgresql-02 firing (critical)", lines
    # A capacity alert of severity warning: on a k3s node, and wherever it fires for the cluster-wide ones.
    for extra, why in ((alert("MemoryAvailableLow", "warning", "k3s-server-01"), "MemoryAvailableLow k3s-server-01"),
                       (alert("KubernetesNodeNotReady", "warning"), "KubernetesNodeNotReady"),
                       (alert("EtcdMembersMissing", "warning"), "EtcdMembersMissing")):
        code, lines = run(alerts=[extra])
        assert code == 1 and lines[-1] == f"preflight: refused: {why} firing (capacity)", lines
    # A node NotReady, with room elsewhere.
    nodes = copy.deepcopy(NODES)
    nodes["items"][2]["status"]["conditions"][-1]["status"] = "Unknown"
    code, lines = run(nodes=nodes)
    assert code == 1 and lines[-1] == "preflight: refused: k3s-server-03 NotReady", lines
    # Enough memory only on a cordoned node; then only on a tainted one.
    for change, state in (({"unschedulable": True}, "cordoned"), ({"taints": [{"key": "node.kubernetes.io/unschedulable", "effect": "NoSchedule"}]}, "tainted")):
        nodes = copy.deepcopy(NODES)
        nodes["items"][1]["spec"].update(change)
        code, lines = run(nodes=nodes)
        assert code == 1 and "no schedulable node has 1536 MiB" in lines[-1], lines
        assert any(l.startswith("node k3s-server-02: Ready, " + state) and l.endswith("room, but not schedulable") for l in lines), lines
    # Enough free memory but the scheduler's room taken by requests; and a need nothing has.
    metrics = copy.deepcopy(METRICS)
    metrics["requested"]["data"]["result"][1]["value"][1] = str(11 * 1024 * MIB)
    assert run(metrics=metrics)[0] == 1
    assert run(need=8 * 1024 * MIB)[0] == 1
    # A node without memory metrics does not count (never assumed to have room).
    metrics = copy.deepcopy(METRICS)
    metrics["node_memory_MemAvailable_bytes"]["data"]["result"].pop(1)
    code, lines = run(metrics=metrics)
    assert code == 1 and "node k3s-server-02: Ready; no memory metrics: does not count" in lines
    # The reads failing: refused, exit 2, whatever else was seen.
    for failing in ("alerts", "nodes", "metrics"):
        code, lines = run(fail=(failing,))
        assert code == 2 and lines[-1].startswith("preflight: refused:") and "unreadable" in lines[-1], (failing, lines)
    assert run(nodes={"items": []})[0] == 1, "no node listed is no room"


def make_target():
    """make renovate-run with a stubbed kubectl: refused, no Job is created; the recipe creates one only after the
    preflight and the check for an active run."""
    bindir = TMP / "bin"
    bindir.mkdir()
    calls = TMP / "kubectl.calls"
    stub = bindir / "kubectl"
    stub.write_text('#!/bin/sh\necho "$*" >> "$STUB_CALLS"\ncase "$*" in\n'
                    f'  *"get nodes -o json"*) cat "{FIXTURES / "nodes.json"}" ;;\n'
                    '  *"get jobs"*) ;;\n  *) ;;\nesac\n')
    stub.chmod(0o755)
    served = TMP / "alertmanager/api/v2"
    served.mkdir(parents=True)
    venv = Path(sys.executable).parent.parent
    for name, alerts in (("critical", ALERTS + [alert("KubernetesNodesLost", "critical")]), ("unreadable", None)):
        if alerts is None:
            url = (TMP / "nowhere").as_uri()
        else:
            (served / "alerts").write_text(json.dumps(alerts))
            url = (TMP / "alertmanager").as_uri()
        calls.write_text("")
        # The real script, with both addresses replaced: nothing leaves this machine (VictoriaMetrics' default is a
        # homelab address, so the command line names a file URL that does not exist: unreadable, refused).
        preflight = f'{venv}/bin/python scripts/run-preflight.py --alertmanager "{url}" --metrics "{(TMP / "no-metrics").as_uri()}"'
        result = subprocess.run(["make", "--no-print-directory", "-C", str(ROOT), "renovate-run", f"VENV={venv}", f"RUN_PREFLIGHT={preflight}"],
                                capture_output=True, text=True, timeout=120,
                                env={"PATH": f"{bindir}:/usr/bin:/bin", "STUB_CALLS": str(calls), "TMPDIR": str(TMP), "HOME": str(TMP)})
        made = calls.read_text()
        assert result.returncode != 0, (name, result.stdout, result.stderr)
        assert "create job" not in made and "get jobs" not in made, (name, made)
        assert "preflight: refused:" in result.stdout, (name, result.stdout)
        assert "capacity unreadable" in result.stdout and "192.168.0." not in result.stdout, result.stdout
        if alerts is not None:
            assert "KubernetesNodesLost firing (critical)" in result.stdout, result.stdout
    # The recipe: the preflight with the CronJob's manifest (not a number), then the active-run check, then the Job.
    recipe = re.search(r"^renovate-run:\n((?:\t.*\n)+)", (ROOT / "Makefile").read_text(), re.M).group(1)
    assert recipe.index("$(RUN_PREFLIGHT) --cronjob services/renovate/cronjob.yaml") < recipe.index("get jobs") < recipe.index("create job --from=cronjob/renovate")
    assert not re.search(r"^\t[@]*-", recipe, re.M), "no recipe line ignores its failure"
    assert "1536" not in recipe, "the memory comes from cronjob.yaml"
    makefile = (ROOT / "Makefile").read_text()
    deploy = re.search(r"^openproject-deploy:\n((?:\t.*\n)+)", makefile, re.M).group(1)
    assert deploy.index("$(RUN_PREFLIGHT) --values services/openproject/values.yaml --key resources.requests.memory") < deploy.index("apply -f services/argocd/apps/openproject.yaml")
    assert makefile.count("http://192.168.0.55:9093") == 1 and "PBS_ALERTMANAGER := $(ALERTMANAGER_URL)" in makefile
    # The guides name the target, never the bare kubectl line.
    for path in ("services/renovate/cronjob.yaml", "services/renovate/README.md"):
        text = (ROOT / path).read_text()
        assert "make renovate-run" in text and "create job --from=cronjob/renovate renovate-manual" not in text, path
    # No override: the script has no option that skips a check.
    options = set(re.findall(r'add_argument\("(--[a-z-]+)"', (ROOT / "scripts/run-preflight.py").read_text()))
    assert options == {"--need", "--cronjob", "--values", "--key", "--alertmanager", "--context", "--metrics"}, options


def main():
    definitions()
    scenarios()
    make_target()
    print("PASS: capacity alerts in alerts.yml, margin from MemoryAvailableLow, needs from the manifests; ok, critical, capacity "
          "warning, NotReady, room only on a cordoned or tainted node, requests, missing metrics, unreadable (exit 2); "
          "make renovate-run creates no Job when refused")


if __name__ == "__main__":
    main()
