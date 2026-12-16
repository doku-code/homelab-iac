#!/usr/bin/env python3
"""Offline tests of the preflight before a memory-heavy manual run (TASK-130): scripts/run-preflight.py on recorded
answers, and make renovate-run with a stubbed kubectl. Nothing reaches Alertmanager, VictoriaMetrics or the cluster.

Recorded answers (tests/fixtures/run-preflight/), in the shapes the real APIs return:
- alerts.json: Alertmanager's GET /api/v2/alerts, a list of gettableAlert (labels, annotations, startsAt, endsAt,
  fingerprint, receivers, updatedAt, generatorURL, status {state active|suppressed|unprocessed, silencedBy,
  inhibitedBy}), as Alertmanager's OpenAPI document api/v2/openapi.yaml defines it;
- nodes.json, pods.json: kubectl get nodes -o json and kubectl get pods -A -o json, v1 Lists of Node (metadata.name,
  spec.unschedulable and spec.taints when set, status.allocatable.memory, status.conditions with type Ready) and of
  Pod (metadata.namespace and labels, spec.nodeName, spec.initContainers and containers with resources.requests,
  status.phase);
- metrics.json: VictoriaMetrics' /api/v1/query, the Prometheus query API's instant vector ({status, data {resultType,
  result [{metric, value [time, "string"]}]}}); instance is the host's name, as HostSilent and KubernetesNodesLost
  read it (seen equal to the node names live, 2026-12-08).
"""
import copy
import importlib.util
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends (TASK-112)
import reaper  # noqa: E402 - make and what its recipe started end with the run, a timeout included (TASK-122)

TMP = Path(scratch.install(Path(__file__).stem))
FIXTURES = ROOT / "tests/fixtures/run-preflight"
MIB = 1024 * 1024

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("run_preflight", ROOT / "scripts/run-preflight.py")
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

ALERTS = json.loads((FIXTURES / "alerts.json").read_text())
NODES = json.loads((FIXTURES / "nodes.json").read_text())
PODS = json.loads((FIXTURES / "pods.json").read_text())
METRICS = json.loads((FIXTURES / "metrics.json").read_text())
CRONJOB = yaml.safe_load((ROOT / "services/renovate/cronjob.yaml").read_text())
TERMS = P.anti_affinity(CRONJOB)


def readers(alerts=None, nodes=None, pods=None, metrics=None, fail=()):
    alerts = ALERTS if alerts is None else alerts
    nodes = NODES if nodes is None else nodes
    pods = PODS if pods is None else pods
    metrics = METRICS if metrics is None else metrics

    def read_alerts(url):
        if "alerts" in fail:
            raise OSError("connection refused")
        return copy.deepcopy(alerts)

    def read_kubernetes(context, kind):
        assert context == "doku-lab" and kind in ("nodes", "pods")
        if kind in fail:
            raise P.ReadError(f"kubectl get {kind}: exit 1: Unable to connect to the server")
        return copy.deepcopy(nodes if kind == "nodes" else pods)

    def read_metric(url, expression):
        if "metrics" in fail:
            raise P.ReadError("VictoriaMetrics: error")
        key = next(k for k in ("node_memory_MemAvailable_bytes", "node_memory_MemTotal_bytes") if k in expression)
        listed = "|".join(n["metadata"]["name"] for n in nodes["items"]) or "none"
        assert f'instance=~"{listed}"' in expression, expression
        return copy.deepcopy(metrics[key]["data"]["result"])
    return {"alerts": read_alerts, "kubernetes": read_kubernetes, "metric": read_metric}


def run(need=1536 * MIB, terms=TERMS, **kwargs):
    return P.preflight(need, "http://alertmanager.invalid:9093", "doku-lab", "http://metrics.invalid:8428", readers(**kwargs), terms)


def alert(name, severity, instance="", silenced=False, inhibited=False, status=True, state=None):
    labels = {"alertname": name, "severity": severity, **({"instance": instance} if instance else {})}
    found = {"labels": labels, "annotations": {}, "startsAt": "2026-12-08T12:00:00.000Z", "endsAt": "2026-12-08T13:30:00.000Z",
             "fingerprint": "0", "receivers": [{"name": "discord"}], "updatedAt": "2026-12-08T13:20:00.000Z", "generatorURL": ""}
    if status:
        found["status"] = {"state": state or ("suppressed" if silenced or inhibited else "active"),
                           "silencedBy": ["5d6e7f80"] if silenced else [], "inhibitedBy": ["9a0b1c2d"] if inhibited else []}
    return found


def definitions():
    """One definition each: the capacity alerts exist, the margin is MemoryAvailableLow's, the scope is the k3s
    declaration, the needs and the anti-affinity are the manifests'."""
    groups = yaml.safe_load((ROOT / "services/observability/alerts.yml").read_text())["groups"]
    rules = {r["alert"]: r for g in groups for r in g["rules"] if "alert" in r}
    missing = sorted(set(P.CAPACITY_ALERTS) - set(rules))
    assert not missing, f"capacity alerts not in services/observability/alerts.yml: {missing}"
    assert {"KubernetesNodeNotReady", "EtcdMembersMissing", "ProxmoxHostSilent", "MemoryAvailableLow", "MemoryThrashing", "K3sServiceNotActive",
            "SwapFilling", "SwapNearlyFull", "DiskAlmostFull", "DiskFillingUp"} <= set(P.CAPACITY_ALERTS)
    assert set(P.CAPACITY_ALERTS.values()) <= {"any", "cluster", "nodes"}
    assert "KubernetesMetricsSourceMissing" not in P.CAPACITY_ALERTS and "kube_" not in (ROOT / "scripts/run-preflight.py").read_text(), \
        "nothing read from kube-state-metrics (else KubernetesMetricsSourceMissing belongs in the list)"
    # The margin: read from alerts.yml; an expression of another shape refuses (exit 2), it is never guessed.
    assert P.margin_share() == 0.15
    text = (ROOT / "services/observability/alerts.yml").read_text()
    assert P.margin_share(text.replace("node_memory_MemTotal_bytes < 0.15", "node_memory_MemTotal_bytes < 0.2", 1)) == 0.2, "not a copy"
    reshaped = text.replace("avg_over_time(node_memory_MemAvailable_bytes[10m]) / node_memory_MemTotal_bytes < 0.15",
                            "node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes < 0.15", 1)
    try:
        P.margin_share(reshaped)
        raise AssertionError("a changed expression must not be parsed")
    except ValueError:
        pass
    # The scope: the k3s servers and the Proxmox hosts that run them, from the k3s root's declaration.
    declared = P.cluster_hosts()
    assert declared == {"k3s-server-01": "pve-management", "k3s-server-02": "pve-core", "k3s-server-03": "pve-lab"}, declared
    assert set(declared) == {n["metadata"]["name"] for n in NODES["items"]}, "the declaration names the nodes the API reports"
    assert all(re.fullmatch(r"k3s-server-.+", n) for n in declared), "the k3s alerts' node=~\"k3s-server-.+\""
    try:
        P.cluster_hosts("nodes = {}\n")
        raise AssertionError("an empty declaration must refuse")
    except ValueError:
        pass
    # An entry whose first key is not node, or a name of another shape: refused, naming the file and the entry.
    original = P.CLUSTER_DECLARATION.read_text()
    for changed in (original.replace('"k3s-server-02" = { node = "pve-core", vm_id = 311,', '"k3s-server-02" = { vm_id = 311, node = "pve-core",'),
                    original.replace('"k3s-server-02" = {', '"K3s-Server-02" = {')):
        assert changed != original
        try:
            P.cluster_hosts(changed)
            raise AssertionError("an entry not read must refuse, not drop the server")
        except ValueError as error:
            assert P.DECLARATION in str(error) and "-02" in str(error), error
    # The needs.
    assert P.pod_request(CRONJOB) == 1536 * MIB, "Renovate's init container: 1536Mi (versions, 32Mi, runs after it)"
    bigger = copy.deepcopy(CRONJOB)
    bigger["spec"]["jobTemplate"]["spec"]["template"]["spec"]["initContainers"][0]["resources"]["requests"]["memory"] = "2Gi"
    assert P.pod_request(bigger) == 2048 * MIB, "the number comes from the manifest"
    values = yaml.safe_load((ROOT / "services/openproject/values.yaml").read_text())
    assert P.value_at(values, "resources.requests.memory") == 1536 * MIB
    assert [P.quantity(q) for q in ("8121700Ki", "1536Mi", "3Gi", "512M", "1073741824")] == [8121700 * 1024, 1536 * MIB, 3072 * MIB, 512 * 10 ** 6, 1073741824]
    # Effective requests: the larger of the largest init container and the containers' sum; sidecars add to both.
    containers = [{"resources": {"requests": {"memory": "100Mi"}}}, {"resources": {"requests": {"memory": "50Mi"}}}]
    assert P.effective_request({"containers": containers}) == 150 * MIB
    assert P.effective_request({"initContainers": [{"resources": {"requests": {"memory": "1Gi"}}}], "containers": containers}) == 1024 * MIB
    sidecar = {"restartPolicy": "Always", "resources": {"requests": {"memory": "64Mi"}}}
    assert P.effective_request({"initContainers": [sidecar, {"resources": {"requests": {"memory": "1Gi"}}}], "containers": containers}) == 1088 * MIB
    assert P.effective_request({"initContainers": [sidecar], "containers": containers}) == 214 * MIB
    # Renovate's required anti-affinity, as the manifest has it.
    assert TERMS == [(["openproject"], {"matchLabels": {"app.kubernetes.io/name": "openproject", "app.kubernetes.io/component": "web"}})], TERMS
    pod_spec = lambda c: c["spec"]["jobTemplate"]["spec"]["template"]["spec"]  # noqa: E731
    for change, why in ((lambda s: s["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0]["labelSelector"].update(
                             {"matchExpressions": [{"key": "tier", "operator": "Gt", "values": ["1"]}]}), "operator 'Gt'"),
                        (lambda s: s["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0].update({"topologyKey": "topology.kubernetes.io/zone"}), "topologyKey"),
                        (lambda s: s["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0].update({"namespaceSelector": {}}), "namespaceSelector"),
                        (lambda s: s.update({"nodeSelector": {"disk": "ssd"}}), "nodeSelector"),
                        (lambda s: s["affinity"].update({"podAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": [{"topologyKey": "kubernetes.io/hostname"}]}}), "required pod affinity"),
                        (lambda s: s["affinity"].update({"nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {"nodeSelectorTerms": [
                            {"matchExpressions": [{"key": "disk", "operator": "In", "values": ["ssd"]}]}]}}}), "required node affinity"),
                        (lambda s: s.update({"nodeName": "k3s-server-02"}), "nodeName"),
                        (lambda s: s.update({"topologySpreadConstraints": [{"maxSkew": 1, "topologyKey": "kubernetes.io/hostname", "whenUnsatisfiable": "DoNotSchedule"}]}),
                         "topologySpreadConstraints"),
                        (lambda s: s["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0].pop("labelSelector"), "without labelSelector"),
                        (lambda s: s["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0].update({"matchLabelKeys": ["pod-template-hash"]}),
                         "matchLabelKeys"),
                        (lambda s: s["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0]["labelSelector"].update({"matchFields": {}}),
                         "selector fields ['matchFields']")):
        changed = copy.deepcopy(CRONJOB)
        change(pod_spec(changed))
        try:
            P.anti_affinity(changed)
            raise AssertionError(f"{why}: not evaluated, so it must refuse")
        except P.Unevaluated as error:
            assert why in str(error), (why, error)
    labels = {"app": "a", "tier": "web"}
    for expressions, expected in (([{"key": "tier", "operator": "In", "values": ["web"]}], True), ([{"key": "tier", "operator": "NotIn", "values": ["web"]}], False),
                                  ([{"key": "app", "operator": "Exists"}], True), ([{"key": "app", "operator": "DoesNotExist"}], False),
                                  ([{"key": "zone", "operator": "NotIn", "values": ["x"]}], True)):
        assert P.selects({"matchExpressions": expressions}, labels) is expected, expressions


def scenarios():
    # ok: a warning that is no capacity alert, a silenced memory warning on a host outside the scope; the roomy node
    # (k3s-server-02) does not run OpenProject's web pod.
    code, lines = run()
    assert code == 0 and lines[-1].startswith("preflight: ok"), lines
    assert any(l.startswith("alert RenovateRunStale (warning, active): noted") for l in lines)
    assert any(l.startswith("alert MemoryAvailableLow infra-pbs-01 (warning, silenced): noted") for l in lines)
    per_node = [l for l in lines if l.startswith("node ")]
    assert [l.split(":")[0] for l in per_node] == ["node k3s-server-01", "node k3s-server-02", "node k3s-server-03"]
    assert per_node[1].endswith(": fits") and per_node[0].endswith(": too little"), per_node
    assert "available 4608 MiB of 11929 (needs 1536 + margin 1789), unrequested 5785 MiB of allocatable 11929" in per_node[1], per_node[1]
    assert "excluded by anti-affinity (openproject/openproject runs there)" in per_node[2], per_node[2]
    # Alerts: (a) a capacity alert in scope refuses whatever its severity and silence; (b) another critical refuses
    # unless silenced; an inhibition, a missing status, `unprocessed` or `suppressed` with empty lists count as active.
    rows = [
        (alert("PBSDown", "critical", silenced=True), 0, "alert PBSDown (critical, silenced): noted (critical, silenced): does not refuse"),
        (alert("PBSDown", "critical"), 1, "PBSDown firing (critical)"),
        (alert("CiliumAgentDown", "critical", "k3s-server-01", inhibited=True), 1, "CiliumAgentDown k3s-server-01 firing (critical)"),
        (alert("MemoryAvailableLow", "warning", "k3s-server-01", silenced=True), 1, "MemoryAvailableLow k3s-server-01 firing (capacity)"),
        (alert("KubernetesNodesLost", "critical", silenced=True), 1, "KubernetesNodesLost firing (capacity)"),
        (alert("PBSDown", "critical", status=False), 1, "PBSDown firing (critical)"),
        (alert("PBSDown", "critical", state="unprocessed"), 1, "PBSDown firing (critical)"),
        (alert("PBSDown", "critical", state="suppressed"), 1, "PBSDown firing (critical)"),
        (alert("PostgresMemberMissing", "warning", "postgresql-02"), 0, "alert PostgresMemberMissing postgresql-02 (warning, active): noted"),
        # The host scope: pve-compute runs no k3s server since k3s-server-01 moved to pve-management (WP #594).
        (alert("MemoryAvailableLow", "warning", "pve-compute"), 0, "alert MemoryAvailableLow pve-compute (warning, active): noted"),
        # Its critical form too, silenced or not: a capacity alert outside its scope measures a machine the run puts
        # no load on, and must not block a run in k3s (operator, 2026-12-08; it refused as "critical" before).
        (alert("MemoryAvailableCritical", "critical", "pve-compute", silenced=True), 0, "noted (outside the run's scope)"),
        (alert("MemoryAvailableCritical", "critical", "pve-compute"), 0, "noted (outside the run's scope)"),
        # pve-management runs k3s-server-01 since 2026-12-15: its memory alerts are in the scope now.
        (alert("MemoryAvailableLow", "warning", "pve-management"), 1, "MemoryAvailableLow pve-management firing (capacity)"),
        (alert("DiskAlmostFull", "warning", "pve-core"), 0, "noted (outside the run's scope)"),      # scope "nodes": a host is outside
        (alert("MemoryAvailableCritical", "critical", "pve-core"), 1, "MemoryAvailableCritical pve-core firing (capacity)"),
        (alert("CpuSaturated", "critical", "pve-management"), 1, "CpuSaturated pve-management firing (critical)"),   # not a scoped alert: rule (b) stands
        (alert("MemoryAvailableLow", "warning", "pve-lab"), 1, "MemoryAvailableLow pve-lab firing (capacity)"),
        (alert("SwapFilling", "warning", "pve-core"), 1, "SwapFilling pve-core firing (capacity)"),
        (alert("DiskAlmostFull", "warning", "k3s-server-02"), 1, "DiskAlmostFull k3s-server-02 firing (capacity)"),
        (alert("DiskAlmostFull", "warning", "pve-core"), 0, "alert DiskAlmostFull pve-core (warning, active): noted"),
        (alert("K3sServiceNotActive", "warning", "k3s-server-03"), 1, "K3sServiceNotActive k3s-server-03 firing (capacity)"),
        (alert("EtcdMembersMissing", "warning"), 1, "EtcdMembersMissing firing (capacity)"),
    ]
    groups = yaml.safe_load((ROOT / "services/observability/alerts.yml").read_text())["groups"]
    severity = {r["alert"]: r["labels"]["severity"] for g in groups for r in g["rules"] if "alert" in r}
    for extra, expected, text in rows:
        labels = extra["labels"]
        assert labels["severity"] == severity[labels["alertname"]], f"{labels['alertname']} is {severity[labels['alertname']]} in alerts.yml"
        code, lines = run(alerts=[extra])
        assert code == expected and any(text in l for l in lines), (extra["labels"], code, lines)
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
    # Anti-affinity: room only on the node that runs OpenProject's web pod -> refused; without the terms (--need) ok.
    pods = copy.deepcopy(PODS)
    web = next(p for p in pods["items"] if p["metadata"]["name"].startswith("openproject-web"))
    web["spec"]["nodeName"] = "k3s-server-02"
    code, lines = run(pods=pods)
    assert code == 1 and "no schedulable node" in lines[-1], lines
    assert any(l.startswith("node k3s-server-02: Ready, excluded by anti-affinity (openproject/openproject runs there)") and l.endswith("room, but not schedulable") for l in lines), lines
    assert run(pods=pods, terms=())[0] == 0, "a workload without the term fits there"
    web["metadata"]["labels"]["app.kubernetes.io/component"] = "worker"
    assert run(pods=pods)[0] == 0, "the selector is evaluated, not the namespace alone"
    # Requests from the API, init containers counted: a running pod whose request is on an init container fills the node.
    pods = copy.deepcopy(PODS)
    pods["items"].append({"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "seeder", "namespace": "x", "labels": {}},
                          "spec": {"nodeName": "k3s-server-02", "initContainers": [{"name": "migrate", "resources": {"requests": {"memory": "5Gi"}}}],
                                   "containers": [{"name": "main", "resources": {"requests": {"memory": "16Mi"}}}]},
                          "status": {"phase": "Running"}})
    code, lines = run(pods=pods)
    assert code == 1 and any("node k3s-server-02" in l and "unrequested 665 MiB" in l for l in lines), lines
    # Finished pods are not counted: a Failed and a Succeeded pod on k3s-server-02 leave its figure as it was.
    pods = copy.deepcopy(PODS)
    for phase in ("Failed", "Succeeded"):
        pods["items"].append({"apiVersion": "v1", "kind": "Pod", "metadata": {"name": f"done-{phase.lower()}", "namespace": "x", "labels": {}},
                              "spec": {"nodeName": "k3s-server-02", "containers": [{"name": "main", "resources": {"requests": {"memory": "4Gi"}}}]},
                              "status": {"phase": phase}})
    code, lines = run(pods=pods)
    assert code == 0 and any("node k3s-server-02" in l and "unrequested 5785 MiB" in l for l in lines), lines
    # A need nothing has.
    assert run(need=8 * 1024 * MIB)[0] == 1
    # A node without memory metrics does not count (never assumed to have room).
    metrics = copy.deepcopy(METRICS)
    metrics["node_memory_MemAvailable_bytes"]["data"]["result"].pop(1)
    code, lines = run(metrics=metrics)
    assert code == 1 and "node k3s-server-02: Ready; no memory metrics: does not count" in lines
    # The reads failing, or answering what cannot be read: refused, exit 2, whatever else was seen.
    for failing in ("alerts", "nodes", "pods", "metrics"):
        code, lines = run(fail=(failing,))
        assert code == 2 and lines[-1].startswith("preflight: refused:") and "unreadable" in lines[-1], (failing, lines)
    assert run(pods={"kind": "List"})[0] == 2, "a pod list without items"
    bad = copy.deepcopy(PODS)
    bad["items"][0]["spec"]["containers"][0]["resources"]["requests"]["memory"] = "lots"
    assert run(pods=bad)[0] == 2, "an unparsable request"
    for name in ("K3S-Server-01", "k3s-server-01\\", 'a"b', "-x", ""):
        nodes = copy.deepcopy(NODES)
        nodes["items"][0]["metadata"]["name"] = name
        code, lines = run(nodes=nodes)
        assert code == 2 and "unexpected node names" in lines[-1], (name, lines)
    assert run(alerts={"data": []})[0] == 2, "an answer that is not a list of alerts"
    # A Ready node the declaration does not name: refused (its Proxmox host would fall out of the scope); NotReady,
    # it refuses as NotReady only.
    nodes = copy.deepcopy(NODES)
    extra = copy.deepcopy(nodes["items"][0])
    extra["metadata"]["name"] = "k3s-agent-01"
    nodes["items"].append(extra)
    code, lines = run(nodes=nodes)
    assert code == 2 and "scope unreadable" in lines[-1] and f"not declared in {P.DECLARATION}: k3s-agent-01" in lines[-1], lines
    extra["status"]["conditions"][-1]["status"] = "False"
    code, lines = run(nodes=nodes)
    assert code == 1 and lines[-1].startswith("preflight: refused: k3s-agent-01 NotReady"), lines
    # The declaration missing or not read: "scope unreadable", never reported as the alerts.
    saved = P.CLUSTER_DECLARATION
    empty = TMP / "declaration.tfvars"
    empty.write_text("nodes = {}\n")
    try:
        for path in (TMP / "absent.tfvars", empty):
            P.CLUSTER_DECLARATION = path
            code, lines = run()
            assert code == 2 and "scope unreadable" in lines[-1] and "alerts unreadable" not in lines[-1], (path, lines)
    finally:
        P.CLUSTER_DECLARATION = saved
    assert run(nodes={"items": []})[0] == 1, "no node listed is no room"


def command_line():
    """main() as the Make target calls it: --cronjob applies the manifest's request and anti-affinity, --need neither."""
    import contextlib
    import io
    pods = copy.deepcopy(PODS)
    next(p for p in pods["items"] if p["metadata"]["name"].startswith("openproject-web"))["spec"]["nodeName"] = "k3s-server-02"
    fake = readers(pods=pods)
    saved = P.read_alerts, P.read_kubernetes, P.read_metric
    P.read_alerts, P.read_kubernetes, P.read_metric = fake["alerts"], fake["kubernetes"], fake["metric"]
    try:
        for argv, expected in ((["--cronjob", str(ROOT / "services/renovate/cronjob.yaml")], 1), (["--need", "1536Mi"], 0)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = P.main(argv + ["--alertmanager", "http://alertmanager.invalid:9093", "--metrics", "http://metrics.invalid:8428"])
            assert code == expected, (argv, out.getvalue())
            assert ("excluded by anti-affinity" in out.getvalue()) is (expected == 1), out.getvalue()
    finally:
        P.read_alerts, P.read_kubernetes, P.read_metric = saved


def make_target():
    """make renovate-run: the recipe with a stubbed preflight (exit 0, 1, 2) and a stubbed kubectl, then the real script
    refusing (unreadable). The Job is created only on the ok path with no run active."""
    bindir = TMP / "bin"
    bindir.mkdir()
    calls = TMP / "kubectl.calls"
    (bindir / "kubectl").write_text('#!/bin/sh\necho "kubectl $*" >> "$STUB_CALLS"\ncase "$*" in\n'
                                    f'  *"get nodes -o json"*) cat "{FIXTURES / "nodes.json"}" ;;\n'
                                    f'  *"get pods -o json -A"*) cat "{FIXTURES / "pods.json"}" ;;\n'
                                    '  *"get jobs"*) printf "%s" "$STUB_ACTIVE" ;;\n'
                                    '  *"get appproject platform"*sourceRepos*) echo "https://charts.openproject.org" ;;\n'
                                    '  *"get appproject platform"*destinations*) echo "openproject" ;;\nesac\n')
    (bindir / "kubectl").chmod(0o755)
    stub = TMP / "preflight-stub"
    stub.write_text('#!/bin/sh\necho "preflight $*" >> "$STUB_CALLS"\necho "preflight: stubbed, exit $STUB_EXIT"\nexit "$STUB_EXIT"\n')
    stub.chmod(0o755)
    venv = Path(sys.executable).parent.parent

    def make(preflight, active="", exit_code="0", *flags, target="renovate-run"):
        calls.write_text("")
        result = reaper.run(["make", "--no-print-directory", *flags, "-C", str(ROOT), target, f"VENV={venv}", f"RUN_PREFLIGHT={preflight}",
                             "OPENPROJECT_DEPLOY_APPROVED=yes"],
                                capture_output=True, text=True, timeout=120,
                                env={"PATH": f"{bindir}:/usr/bin:/bin", "STUB_CALLS": str(calls), "STUB_ACTIVE": active, "STUB_EXIT": exit_code,
                                     "TMPDIR": str(TMP), "HOME": str(TMP)})
        return result, calls.read_text()

    # ok: the preflight with the manifest, the active-run check, then the Job from the CronJob.
    result, made = make(str(stub))
    assert result.returncode == 0, (result.stdout, result.stderr)
    order = made.splitlines()
    assert order[0] == "preflight --cronjob services/renovate/cronjob.yaml", order
    assert order[1].startswith("kubectl --context doku-lab -n renovate get jobs") and re.fullmatch(
        r"kubectl --context doku-lab -n renovate create job --from=cronjob/renovate renovate-manual-[0-9]+", order[2]), order
    assert "follow it:" in result.stdout
    # A run active: refused by the recipe, nothing created.
    result, made = make(str(stub), "renovate-29436 ")
    assert result.returncode != 0 and "a Renovate run is active (renovate-29436 )" in result.stderr and "create job" not in made, made
    # The preflight refusing (1) or unreadable (2): the recipe stops, even under make -i and make -k.
    for code in ("1", "2"):
        for flags in ((), ("-i",), ("-k",)):
            result, made = make(str(stub), "", code, *flags)
            assert "get jobs" not in made and "create job" not in made, (code, flags, made)
            assert flags == ("-i",) or result.returncode != 0, (code, flags)
            # openproject-deploy: the project check, the preflight, then nothing (no Secret, no application, no wait).
            result, made = make(str(stub), "", code, *flags, target="openproject-deploy")
            assert "preflight --values services/openproject/values.yaml --key resources.requests.memory" in made, (code, flags, made)
            assert " apply " not in made and " create " not in made and " wait " not in made, (code, flags, made)
            assert flags == ("-i",) or result.returncode != 0, (code, flags)
    # The real script, both addresses replaced: nothing leaves this machine (VictoriaMetrics' default is a homelab
    # address, so the command line names a file URL that does not exist: unreadable, refused).
    served = TMP / "alertmanager/api/v2"
    served.mkdir(parents=True)
    (served / "alerts").write_text(json.dumps(ALERTS + [alert("KubernetesNodesLost", "critical")]))
    real = (f'{venv}/bin/python scripts/run-preflight.py --alertmanager "{(TMP / "alertmanager").as_uri()}" '
            f'--metrics "{(TMP / "no-metrics").as_uri()}"')
    result, made = make(real)
    assert result.returncode != 0 and "create job" not in made and "get jobs" not in made, made
    assert "KubernetesNodesLost firing (capacity)" in result.stdout and "capacity unreadable" in result.stdout, result.stdout
    assert "192.168.0." not in result.stdout + result.stderr
    # The recipe: one shell line from the preflight to the create; the memory from cronjob.yaml.
    makefile = (ROOT / "Makefile").read_text()
    recipe = re.search(r"^renovate-run:\n((?:\t.*\n)+)", makefile, re.M).group(1)
    assert recipe.startswith("\t@set -euo pipefail; $(RUN_PREFLIGHT) --cronjob services/renovate/cronjob.yaml; \\\n"), recipe
    assert all(line.endswith("\\") for line in recipe.rstrip("\n").split("\n")[:-1]), "one logical shell line"
    assert recipe.index("--cronjob") < recipe.index("get jobs") < recipe.index("create job --from=cronjob/renovate")
    assert "1536" not in recipe, "the memory comes from cronjob.yaml"
    deploy = re.search(r"^openproject-deploy:\n((?:\t.*\n)+)", makefile, re.M).group(1)
    deploy = deploy[deploy.index("\t@set -euo pipefail; $(RUN_PREFLIGHT) --values services/openproject/values.yaml --key resources.requests.memory; \\\n"):]
    assert all(line.endswith("\\") for line in deploy.rstrip("\n").split("\n")[:-1]), "one logical shell line from the preflight to the wait"
    assert deploy.index("openproject-secrets") < deploy.index("apply -f services/argocd/apps/openproject.yaml") < deploy.index("ARGOCD_WAIT,openproject")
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
    command_line()
    make_target()
    print("PASS: capacity alerts in alerts.yml, margin from MemoryAvailableLow, scope from the k3s declaration, needs and "
          "anti-affinity from the manifests; silenced and inhibited alerts, NotReady, cordon, taint, anti-affinity, init "
          "requests, missing metrics, unreadable (exit 2); make renovate-run creates the Job only when ok and no run is active")


if __name__ == "__main__":
    main()
