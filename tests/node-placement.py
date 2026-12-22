#!/usr/bin/env python3
"""Node preferences and the return to the preferred node (#544): services/scheduling/placement.yaml is the one
declaration, and everything else agrees with it.

- every Argo CD application is an application (with a slot) or listed as running none; the slots are the nodes';
- every application workload carries exactly the preferred node affinity its slot gives (never a required term),
  in the values (always) and in the rendered charts (where helm renders, tests/chart_render.py); no hostPath;
- the memory requests homed on each main slot fit its budget, and the declared sums are the manifests' (rendered);
- a relief (#736): a temporary preferred term for a buffer node, first, the two terms kept; the relief node scores
  the most; the application is out of the return; its requests count on that node, within its relief budget;
- the k3s role labels the nodes from the same file;
- the descheduler: one plugin, preferred node affinity only, no utilisation plugin, and the bounds (interval,
  settling time, evictions per run and per namespace, minimum pod age, priority, protections, namespaces);
  pinned image, resources, least-privilege RBAC, the alert; the gate's decisions on synthetic clusters.
No cluster access.
"""
import datetime
import importlib.util
import os
import re
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests"))
from chart_render import ChartUnavailable, template  # noqa: E402

SCHED = ROOT / "services/scheduling"
PLACEMENT = yaml.safe_load((SCHED / "placement.yaml").read_text())
APPS_DIR = ROOT / "services/argocd/apps"
WORKLOADS = {"Deployment", "StatefulSet", "DaemonSet", "CronJob", "Job"}
# Where each chart takes the affinity of its pods (a list item: "*"). Checked on the values whether helm renders or
# not; the rendering then proves every pod of the chart got it.
VALUE_PATHS = {
    "services/openproject/values.yaml": [("affinity",)],
    "services/penpot/values.yaml": [("backend", "affinity"), ("frontend", "affinity"), ("exporter", "affinity"), ("mcp", "affinity"),
                                    ("adminConsole", "affinity")],
    "services/wiki/values.yaml": [("affinity",)],
    "services/headlamp/values.yaml": [("affinity",)],
    "services/netbox/values.yaml": [("affinity",), ("worker", "affinity")],
    "services/windmill/values.yaml": [("windmill", "app", "affinity"), ("windmill", "workerGroups", "*", "affinity")],
    "services/observability/alloy.yaml": [("controller", "affinity")],
    "services/observability/kube-state-metrics.yaml": [("affinity",)],
}


def load_all(path):
    return [d for d in yaml.safe_load_all(Path(path).read_text()) if d]


HOSTNAME = "kubernetes.io/hostname"


def expected_affinity(slot, relief=None):
    """The preferred terms of a slot; with a relief node, its hostname term first (#736)."""
    label, weights = PLACEMENT["label"], PLACEMENT["weights"]
    terms = [
        {"weight": weights["preferred"], "preference": {"matchExpressions": [{"key": label, "operator": "In", "values": [slot]}]}},
        {"weight": weights["not_buffer"], "preference": {"matchExpressions": [{"key": label, "operator": "NotIn", "values": ["buffer"]}]}},
    ]
    if relief:
        terms.insert(0, {"weight": weights["relief"], "preference": {"matchExpressions": [{"key": HOSTNAME, "operator": "In", "values": [relief]}]}})
    return {"preferredDuringSchedulingIgnoredDuringExecution": terms}


def affinity_of(name):
    """The affinity placement.yaml gives an application: its slot's, and its relief's while one stands."""
    app = PLACEMENT["applications"][name]
    return expected_affinity(app["slot"], app.get("relief", {}).get("node"))


def node_labels():
    """Each node's labels as the scheduler sees them for placement: its slot and its hostname."""
    return {name: {PLACEMENT["label"]: n["slot"], HOSTNAME: name} for name, n in PLACEMENT["nodes"].items()}


def apps():
    return {p.stem: yaml.safe_load(p.read_text()) for p in sorted(APPS_DIR.glob("*.yaml"))}


def namespace_of(app):
    return app["spec"]["destination"]["namespace"]


def pod_spec(doc):
    spec = doc["spec"]
    if doc["kind"] == "CronJob":
        spec = spec["jobTemplate"]["spec"]
    return spec["template"]["spec"]


def mib(quantity):
    number, unit = re.fullmatch(r"(\d+(?:\.\d+)?)(Mi|Gi|M|G)?", str(quantity)).groups()
    return float(number) * {"Mi": 1, "Gi": 1024, "M": 1e6 / 2**20, "G": 1e9 / 2**20, None: 1 / 2**20}[unit]


def plain_manifests(app):
    """The documents of the app's Git sources that are not chart values (a directory, its include, a kustomization)."""
    docs = []
    for source in app["spec"].get("sources", []):
        if "path" not in source:
            continue
        directory = ROOT / source["path"]
        include = source.get("directory", {}).get("include")
        if include:
            names = re.findall(r"[^{},']+\.ya?ml", include)
        elif (directory / "kustomization.yaml").exists():
            names = yaml.safe_load((directory / "kustomization.yaml").read_text()).get("resources", [])
        else:
            names = [p.name for p in sorted(directory.glob("*.yaml"))]
        for name in names:
            docs += load_all(directory / name)
    return docs


def rendered(app):
    """Every chart source rendered with its values; ChartUnavailable where helm cannot render here."""
    docs = []
    for source in app["spec"].get("sources", []):
        if "chart" not in source:
            continue
        helm = source.get("helm", {})
        chart = ([source["chart"], "--repo", source["repoURL"]] if source["repoURL"].startswith("http")
                 else [f"oci://{source['repoURL']}/{source['chart']}"])
        values = [arg for v in helm.get("valueFiles", []) for arg in ("-f", str(ROOT / v.replace("$values/", "")))]
        out = template([helm.get("releaseName", source["chart"]), *chart, "--version", source["targetRevision"],
                        "-n", namespace_of(app), *values])
        docs += [d for d in yaml.safe_load_all(out) if d]
    return docs


def check_workloads(name, docs, affinity):
    """Every workload of the application carries exactly its declared preference; returns its long-running memory requests."""
    total = 0.0
    for doc in docs:
        if doc.get("kind") not in WORKLOADS:
            continue
        label = f"{name}: {doc['kind']} {doc['metadata']['name']}"
        assert doc["kind"] != "DaemonSet", f"{label}: an application DaemonSet runs everywhere; no preference applies"
        spec = pod_spec(doc)
        node = spec.get("affinity", {}).get("nodeAffinity")
        assert node == affinity, f"{label}: node affinity {node}, expected {affinity}"
        # A chart's operating-system selector chooses no node here (every node is Linux).
        selector = {k: v for k, v in (spec.get("nodeSelector") or {}).items() if (k, v) != ("kubernetes.io/os", "linux")}
        assert not selector and not spec.get("nodeName"), f"{label}: a hard placement"
        assert not any("hostPath" in v for v in spec.get("volumes") or []), f"{label}: hostPath is node-local data"
        if doc["kind"] in ("Deployment", "StatefulSet"):
            replicas = doc["spec"].get("replicas", 1)
            assert replicas <= 1, f"{label}: one replica per service (operator's rule)"
            for container in spec["containers"]:
                total += replicas * mib(container.get("resources", {}).get("requests", {}).get("memory", 0))
    return total


def dig(values, path):
    """The values at a path, '*' meaning every item of a list."""
    if not path:
        return [values]
    head, rest = path[0], path[1:]
    if head == "*":
        return [v for item in values for v in dig(item, rest)]
    return dig(values[head], rest)


def test_declaration():
    nodes = PLACEMENT["nodes"]
    slots = [n["slot"] for n in nodes.values()]
    # core on one node, compute on at most one (vacant while its node's host is unfit, WP #594), buffer on the rest.
    assert slots.count("core") == 1 and slots.count("compute") <= 1 and set(slots) <= {"buffer", "compute", "core"}, slots
    assert PLACEMENT["label"] == "doku-lab.net/slot"
    assert PLACEMENT["weights"]["preferred"] > PLACEMENT["weights"]["not_buffer"] > 0
    # The nodes as the OpenTofu root's example declares them (host, cores, memory).
    example = (ROOT / "terraform/stacks/k3s/terraform.tfvars.example").read_text()
    for name, node in nodes.items():
        row = re.search(rf'"{name}"\s*=\s*\{{([^}}]*)\}}', example).group(1)
        assert f'node = "{node["host"]}"' in row and f"cores = {node['cores']}," in row, name
        assert f"memory = {node['memory_gib'] * 1024}," in row, name
    assert nodes["k3s-server-03"]["slot"] == "buffer" and nodes["k3s-server-03"]["host"] == "pve-lab", "pve-lab is the buffer host"
    # The larger main node gets the larger budget; the buffer none.
    by_slot = {n["slot"]: n for n in nodes.values() if n["slot"] != "buffer"}
    budget = PLACEMENT["budget_mib"]
    assert set(budget) == {"core", "compute"}
    if "compute" in by_slot:
        assert (by_slot["core"]["memory_gib"] > by_slot["compute"]["memory_gib"]) == (budget["core"] > budget["compute"])
    for slot, limit in budget.items():
        # A relieved application's requests count on its relief node, not on its slot.
        homed = sum(a["requests_mib"] for a in PLACEMENT["applications"].values() if a["slot"] == slot and "relief" not in a)
        assert homed <= limit, f"{slot}: {homed} MiB of requests homed, budget {limit} MiB"
        if slot in by_slot:
            assert limit < by_slot[slot]["memory_gib"] * 1024 / 2, f"{slot}: room left for the other main node's pods"
    # A vacant compute slot: the core node holds its own budget and the room the compute budget needs (the case the
    # budgets were sized for: the other main node away).
    if "compute" not in by_slot:
        assert budget["core"] + budget["compute"] < by_slot["core"]["memory_gib"] * 1024, "core cannot hold both homes"
    # Every Argo CD application, once.
    declared = set(PLACEMENT["applications"]) | set(PLACEMENT["not_applications"])
    assert not set(PLACEMENT["applications"]) & set(PLACEMENT["not_applications"])
    assert declared == set(apps()), f"undeclared: {sorted(set(apps()) - declared)}, unknown: {sorted(declared - set(apps()))}"
    for name, app in PLACEMENT["applications"].items():
        assert app["slot"] in ("core", "compute"), f"{name}: the buffer is never a home"
        assert app.get("why"), f"{name}: the reason for its slot"
    test_reliefs()


def test_reliefs():
    """A relief (#736): temporary, stated, on a buffer node with a relief budget, the node scoring the most, out of
    the return, its requests within that node's relief budget."""
    nodes, weights = PLACEMENT["nodes"], PLACEMENT["weights"]
    assert 0 < weights["relief"] <= 100, "the API refuses a preferred term weighing more than 100"
    bounds = PLACEMENT["relief_budget_mib"]
    for node, bound in bounds.items():
        assert nodes[node]["slot"] == "buffer", f"{node}: a relief budget on a node that is not a buffer"
        assert 0 < bound < nodes[node]["memory_gib"] * 1024 / 2, f"{node}: room left for what falls to it"
    held = dict.fromkeys(bounds, 0)
    labels = node_labels()
    for name, app in PLACEMENT["applications"].items():
        relief = app.get("relief")
        if relief is None:
            continue
        assert set(relief) == {"node", "until", "reason"} and relief["until"] and relief["reason"], f"{name}: {relief}"
        node = relief["node"]
        assert node in bounds, f"{name}: relief node {node} has no relief budget (a buffer node in relief_budget_mib)"
        assert app.get("return") is False, f"{name}: a relieved application is out of the return"
        affinity = affinity_of(name)
        scores = {n: node_weight(affinity, l) for n, l in labels.items()}
        assert all(scores[node] > s for n, s in scores.items() if n != node), f"{name}: {node} must score the most: {scores}"
        held[node] += app["requests_mib"]
    for node, bound in bounds.items():
        assert held[node] <= bound, f"{node}: {held[node]} MiB of relieved requests, relief budget {bound} MiB"
    # The rule itself, on a synthetic relief: the hostname term first, the two terms kept, nothing required.
    synthetic = expected_affinity("compute", "k3s-server-03")
    assert [t["weight"] for t in synthetic["preferredDuringSchedulingIgnoredDuringExecution"]] == \
        [weights["relief"], weights["preferred"], weights["not_buffer"]]
    assert synthetic["preferredDuringSchedulingIgnoredDuringExecution"][1:] == \
        expected_affinity("compute")["preferredDuringSchedulingIgnoredDuringExecution"]
    assert node_weight(synthetic, labels["k3s-server-03"]) == weights["relief"]


def test_workloads():
    skipped = []
    for name, app in apps().items():
        if name not in PLACEMENT["applications"]:
            continue
        affinity = affinity_of(name)
        total = check_workloads(name, plain_manifests(app), affinity)
        for source in app["spec"].get("sources", []):
            for value_file in source.get("helm", {}).get("valueFiles", []):
                path = value_file.replace("$values/", "")
                assert path in VALUE_PATHS, f"{name}: {path} has no affinity path in this test"
                values = yaml.safe_load((ROOT / path).read_text())
                for key in VALUE_PATHS[path]:
                    for value in dig(values, key):
                        assert value == {"nodeAffinity": affinity}, f"{path}: {'.'.join(key)}"
        if not any("chart" in s for s in app["spec"]["sources"]):
            charts = []
        else:
            try:
                charts = rendered(app)
            except ChartUnavailable as reason:
                # Where helm is part of the environment (CI, TASK-134) the requests sum is never skipped.
                assert os.environ.get("CHART_RENDER_REQUIRED") != "1", f"{name}: chart not rendered ({reason})"
                skipped.append(f"{name} ({reason})")
                continue
        total += check_workloads(name, charts, affinity)
        declared = PLACEMENT["applications"][name]["requests_mib"]
        assert round(total) == declared, f"{name}: the long-running pods request {round(total)} MiB, placement.yaml says {declared}"
    if skipped:
        print("SKIPPED chart rendering (values checked): " + "; ".join(skipped))


def test_node_labels():
    defaults = (ROOT / "ansible/roles/k3s/defaults/main.yml").read_text()
    assert "k3s_placement: \"{{ lookup('ansible.builtin.file', role_path ~ '/../../../services/scheduling/placement.yaml') | from_yaml }}\"" in defaults
    assert (ROOT / "ansible/roles/k3s" / "../../../services/scheduling/placement.yaml").resolve() == SCHED / "placement.yaml"
    tasks = yaml.safe_load((ROOT / "ansible/roles/k3s/tasks/main.yml").read_text())
    (task,) = [t for t in tasks if t["name"].startswith("Label this node with its placement slot")]
    assert task["ansible.builtin.command"]["argv"][2:] == [
        "label", "--overwrite", "node/{{ inventory_hostname }}",
        "{{ k3s_placement.label }}={{ k3s_placement.nodes[inventory_hostname].slot }}"]
    assert "not labeled" in task["changed_when"] and "inventory_hostname in k3s_placement.nodes" in task["when"]
    names = [t["name"] for t in tasks]
    assert names.index(task["name"]) > names.index("Wait until this node is Ready"), "labelled once it is Ready"


def policy_namespaces():
    by_app = apps()
    return sorted(namespace_of(by_app[n]) for n, a in PLACEMENT["applications"].items() if a.get("return", True))


def test_policy():
    policy = yaml.safe_load((SCHED / "descheduler-policy.yaml").read_text())
    assert policy["apiVersion"] == "descheduler/v1alpha2" and policy["kind"] == "DeschedulerPolicy"
    assert policy["maxNoOfPodsToEvictTotal"] == 2, "at most two pods per run"
    assert policy["maxNoOfPodsToEvictPerNamespace"] == 1, "one piece of a service at a time"
    (profile,) = policy["profiles"]
    assert profile["plugins"] == {"deschedule": {"enabled": ["RemovePodsViolatingNodeAffinity"]}}, \
        "one plugin, no balance plugin: free room never moves a pod"
    config = {c["name"]: c["args"] for c in profile["pluginConfig"]}
    assert set(config) == {"DefaultEvictor", "RemovePodsViolatingNodeAffinity"}
    affinity = config["RemovePodsViolatingNodeAffinity"]
    assert affinity["nodeAffinityType"] == ["preferredDuringSchedulingIgnoredDuringExecution"]
    assert affinity["namespaces"] == {"include": policy_namespaces()}, "the application namespaces, nothing else"
    for never in ("kube-system", "argocd", "cert-manager", "renovate"):
        assert never not in affinity["namespaces"]["include"], never
    evictor = config["DefaultEvictor"]
    assert evictor["nodeFit"] is True
    assert evictor["minPodAge"] == "30m"
    classes = {c["metadata"]["name"]: c["value"] for c in load_all(SCHED / "priority-classes.yaml")}
    assert evictor["priorityThreshold"] == {"value": classes["doku-high"]}, "doku-high and the system classes stay"
    assert evictor["podProtections"] == {
        "defaultDisabled": ["PodsWithLocalStorage"], "extraEnabled": ["PodsWithPVC"],
        "config": {"PodsWithPVC": {"protectedStorageClasses": [{"name": "local-path"}]}}}, "node-local claims never move"
    assert not any(k.startswith(("evict", "ignore")) for k in evictor), "the deprecated booleans are not mixed in"

    paused = yaml.safe_load((SCHED / "descheduler-paused.yaml").read_text())
    (profile,) = paused["profiles"]
    assert profile["plugins"] == {}, "the paused policy enables no plugin: it evicts nothing"
    assert not any(k.startswith("maxNoOfPods") for k in paused), "no limit whose meaning at 0 the reference does not establish"
    assert [c["name"] for c in profile["pluginConfig"]] == ["DefaultEvictor"]


def test_cronjob():
    docs = {d["kind"]: d for d in load_all(SCHED / "descheduler.yaml")}
    assert set(docs) == {"ServiceAccount", "ClusterRole", "ClusterRoleBinding", "CronJob"}
    cron = docs["CronJob"]
    assert cron["metadata"]["namespace"] == "kube-system"
    spec = cron["spec"]
    assert spec["schedule"] == "*/10 * * * *" and spec["concurrencyPolicy"] == "Forbid"
    # Merging is the rollout (Argo CD syncs automatically): it shipped suspended; the lead turned it on after the checks.
    assert spec["suspend"] is False, "the descheduler runs: turned on after the rollout checks (#544)"
    job = spec["jobTemplate"]["spec"]
    assert job["backoffLimit"] == 0 and job["activeDeadlineSeconds"] <= 600
    pod = job["template"]["spec"]
    assert pod["serviceAccountName"] == "descheduler" and pod["restartPolicy"] == "Never"
    assert pod["securityContext"]["runAsNonRoot"] is True
    (gate,) = pod["initContainers"]
    (descheduler,) = pod["containers"]
    assert re.fullmatch(r"registry\.k8s\.io/descheduler/descheduler:v0\.37\.0@sha256:[0-9a-f]{64}", descheduler["image"])
    assert re.fullmatch(r"docker\.io/library/python:[^@]+@sha256:[0-9a-f]{64}", gate["image"])
    assert descheduler["args"][:2] == ["--policy-config-file", "/policy-dir/policy.yaml"]
    for container in (gate, descheduler):
        resources = container["resources"]
        assert set(resources["requests"]) == set(resources["limits"]) == {"cpu", "memory"}, container["name"]
        context = container["securityContext"]
        assert context["readOnlyRootFilesystem"] and not context["allowPrivilegeEscalation"] and context["capabilities"] == {"drop": ["ALL"]}
    env = {e["name"]: e["value"] for e in gate["env"]}
    assert int(env["SETTLE_SECONDS"]) == 900, "a node Ready for 15 minutes before anything moves"
    assert env["NAMESPACES"].split(",") == policy_namespaces(), "the gate watches the namespaces the policy acts on"
    assert gate["command"] == ["python", "-I", "/gate/descheduler-gate.py"]

    # Least privilege: reads, evictions through the API (PodDisruptionBudgets hold), events; nothing else.
    rules = docs["ClusterRole"]["rules"]
    granted = {(g, r, v) for rule in rules for g in rule["apiGroups"] for r in rule["resources"] for v in rule["verbs"]}
    writes = {(g, r, v) for g, r, v in granted if v not in ("get", "list", "watch")}
    assert writes == {("events.k8s.io", "events", "create"), ("events.k8s.io", "events", "update"), ("", "pods/eviction", "create")}
    assert not any("*" in x for t in granted for x in t) and not any(r in ("secrets", "leases") for _, r, _ in granted)
    binding = docs["ClusterRoleBinding"]
    assert binding["roleRef"]["name"] == "descheduler"
    assert binding["subjects"] == [{"kind": "ServiceAccount", "name": "descheduler", "namespace": "kube-system"}]

    kustomization = yaml.safe_load((SCHED / "kustomization.yaml").read_text())
    assert kustomization["resources"] == ["priority-classes.yaml", "descheduler.yaml"]
    maps = {m["name"]: m["files"] for m in kustomization["configMapGenerator"]}
    assert maps == {"descheduler-policy": ["policy.yaml=descheduler-policy.yaml", "paused.yaml=descheduler-paused.yaml"],
                    "descheduler-gate": ["descheduler-gate.py"]}
    volumes = {v["name"]: v.get("configMap", {}).get("name") for v in pod["volumes"]}
    assert volumes == {"gate": "descheduler-gate", "policies": "descheduler-policy", "policy-dir": None}

    app = apps()["scheduling"]
    assert app["spec"]["sources"] == [{"repoURL": "https://git.doku-lab.net/Homelab/homelab-iac.git",
                                       "targetRevision": "main", "path": "services/scheduling"}]
    rules = {r["alert"]: r for g in yaml.safe_load((ROOT / "services/observability/alerts.yml").read_text())["groups"]
             for r in g["rules"]}
    stale = rules["NodePreferenceReturnStale"]["expr"]
    selector = '{namespace="kube-system", cronjob="descheduler"}'
    # Stale after a success an hour old, or never a success an hour after creation; never while suspended.
    assert f"time() - kube_cronjob_status_last_successful_time{selector} > 3600" in stale
    assert f"(time() - kube_cronjob_created{selector} > 3600) unless on(namespace, cronjob) kube_cronjob_status_last_successful_time{selector}" in stale
    assert stale.endswith(f"and on(namespace, cronjob) (kube_cronjob_spec_suspend{selector} == 0)")
    metrics = yaml.safe_load((ROOT / "services/observability/kube-state-metrics.yaml").read_text())["metricAllowlist"]
    assert {"kube_cronjob_status_last_successful_time", "kube_cronjob_spec_suspend", "kube_cronjob_created"} <= set(metrics)

    # Repeated evictions of one workload are seen (Loki's ruler): the pattern names the workload of an eviction line.
    log_rules = {r["alert"]: r for g in yaml.safe_load((ROOT / "services/observability/log-alerts.yml").read_text())["groups"]
                 for r in g["rules"]}
    repeated = log_rules["NodePreferenceEvictionsRepeated"]["expr"]
    assert '{namespace="kube-system", container="descheduler"} |= "Evicted pod"' in repeated and repeated.endswith("[6h])) >= 3")
    pattern = re.search(r"\| regexp `([^`]+)`", repeated).group(1)
    line = ('I1213 12:00:00.000000       1 evictions.go:600] "Evicted pod" pod="{}" reason="" '
            'strategy="RemovePodsViolatingNodeAffinity" node="k3s-server-03" profile="return-to-preferred-node"')
    samples = {"openproject/openproject-web-6d9f7c8b5-x2kqz": "openproject/openproject-web",
               "windmill/windmill-workers-default-7b9c6d5f4-abcde": "windmill/windmill-workers-default",
               "homepage/homepage-5c7d8f9b6-q8w2e": "homepage/homepage",
               "monitoring/alloy-0-x": None}
    for pod_name, workload in samples.items():
        match = re.search(pattern, line.format(pod_name))
        assert (match and match["evicted"]) == workload, (pod_name, match and match["evicted"])


def test_gate():
    spec = importlib.util.spec_from_file_location("gate", SCHED / "descheduler-gate.py")
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    now = datetime.datetime(2026, 12, 13, 12, 0, tzinfo=datetime.timezone.utc)

    def node(name, ready="True", since_minutes=60, cordoned=False, taints=(), pressure=None, stamp=True):
        ready_condition = {"type": "Ready", "status": ready}
        if stamp:
            ready_condition["lastTransitionTime"] = (now - datetime.timedelta(minutes=since_minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        spec = {**({"unschedulable": True} if cordoned else {}), **({"taints": list(taints)} if taints else {})}
        return {"metadata": {"name": name}, "spec": spec,
                "status": {"conditions": [{"type": t, "status": "True" if t == pressure else "False"}
                                          for t in ("MemoryPressure", "DiskPressure", "PIDPressure")] + [ready_condition]}}

    def pod(name, phase="Running", ready="True", deleting=False):
        meta = {"name": name, "namespace": "openproject", **({"deletionTimestamp": "x"} if deleting else {})}
        return {"metadata": meta, "status": {"phase": phase, "conditions": [{"type": "Ready", "status": ready}]}}

    calm = [node("a"), node("b"), node("c")]
    assert gate.reasons_to_pause(calm, [pod("web"), pod("seeder", phase="Succeeded", ready="False")], now, 900) == []
    cases = {
        "cordoned": ([node("a"), node("b", cordoned=True), node("c")], [], "node b is cordoned"),
        "not ready": ([node("a", ready="False"), node("b"), node("c")], [], "node a is not Ready"),
        "unknown": ([node("a", ready="Unknown"), node("b"), node("c")], [], "node a is not Ready"),
        "settling": ([node("a", since_minutes=14), node("b"), node("c")], [], "node a Ready for 840s only"),
        "pending": (calm, [pod("web", phase="Pending", ready="False")], "pod openproject/web is Pending"),
        "starting": (calm, [pod("web", ready="False")], "pod openproject/web is not Ready"),
        "terminating": (calm, [pod("web", deleting=True)], "pod openproject/web is terminating"),
        "memory pressure": ([node("a", pressure="MemoryPressure"), node("b"), node("c")], [], "node a reports MemoryPressure"),
        "disk pressure": ([node("a"), node("b", pressure="DiskPressure"), node("c")], [], "node b reports DiskPressure"),
        "NoSchedule": ([node("a", taints=[{"key": "node.kubernetes.io/memory-pressure", "effect": "NoSchedule"}]), node("b"), node("c")],
                       [], "node a has the taint node.kubernetes.io/memory-pressure:NoSchedule"),
        "NoExecute": ([node("a", taints=[{"key": "node.kubernetes.io/unreachable", "effect": "NoExecute"}]), node("b"), node("c")],
                      [], "node a has the taint node.kubernetes.io/unreachable:NoExecute"),
        "no transition time": ([node("a", stamp=False), node("b"), node("c")], [], "node a is Ready since an unknown time"),
    }
    for case, (nodes, pods, reason) in cases.items():
        reasons = gate.reasons_to_pause(nodes, pods, now, 900)
        assert len(reasons) == 1 and reasons[0].startswith(reason), (case, reasons)
    assert gate.reasons_to_pause([node("a", since_minutes=15)], [], now, 900) == [], "exactly the settling time: settled"
    # The failed pods of a Job are history, not a service starting.
    assert gate.reasons_to_pause(calm, [pod("old", phase="Failed", ready="False")], now, 900) == []
    # A preference, not a restriction: PreferNoSchedule does not pause.
    soft = [node("a", taints=[{"key": "x", "effect": "PreferNoSchedule"}]), node("b"), node("c")]
    assert gate.reasons_to_pause(soft, [], now, 900) == []

    # main(): the policy it hands over, and fail closed when the cluster cannot be read.
    with tempfile.TemporaryDirectory() as directory:
        policies, policy_dir = Path(directory) / "policies", Path(directory) / "policy-dir"
        policies.mkdir()
        policy_dir.mkdir()
        (policies / "policy.yaml").write_text("active\n")
        (policies / "paused.yaml").write_text("paused\n")
        gate.POLICIES, gate.POLICY_DIR = str(policies), str(policy_dir)
        os.environ.update(SETTLE_SECONDS="900", NAMESPACES="openproject,wiki")
        written = policy_dir / "policy.yaml"

        def refuse(path):
            raise OSError("connection refused")
        gate.get = refuse
        assert gate.main() == 1 and not written.exists(), "no policy when the API cannot be read: the descheduler does not run"

        old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        settled = {"metadata": {"name": "a"}, "spec": {},
                   "status": {"conditions": [{"type": "Ready", "status": "True", "lastTransitionTime": old}]}}
        gate.get = lambda path: [settled] if path == "/api/v1/nodes" else [pod("web")]
        assert gate.main() == 0 and written.read_text() == "active\n"
        gate.get = lambda path: [dict(settled, spec={"unschedulable": True})] if path == "/api/v1/nodes" else []
        assert gate.main() == 0 and written.read_text() == "paused\n"


def term_matches(expression, labels):
    """One matchExpression of a preferred term on a node's labels (In / NotIn: the only operators placement uses)."""
    value = labels.get(expression["key"])
    if expression["operator"] == "In":
        return value in expression["values"]
    assert expression["operator"] == "NotIn", expression
    return value not in expression["values"]


def node_weight(affinity, labels):
    """Upstream v0.37.0 utils.GetNodeWeightGivenPodPreferredAffinity: the sum of the weights of the matching terms."""
    return sum(t["weight"] for t in affinity["preferredDuringSchedulingIgnoredDuringExecution"]
               if all(term_matches(e, labels) for e in t["preference"]["matchExpressions"]))


def would_evict(policy, pod, node, nodes, include=None):
    """The preferred branch of upstream's RemovePodsViolatingNodeAffinity (node_affinity.go 102-111) and the evictor
    checks this policy turns on, on a pod as the live cluster showed it. Fit is assumed (no taint, no cordon, 9 %
    requests: the observation of 2026-12-14)."""
    (profile,) = policy["profiles"]
    config = {c["name"]: c["args"] for c in profile["pluginConfig"]}
    evictor, plugin = config["DefaultEvictor"], config["RemovePodsViolatingNodeAffinity"]
    if pod["namespace"] not in (plugin["namespaces"]["include"] if include is None else include):
        return False
    if not pod["owner"] or pod["priority"] >= evictor["priorityThreshold"]["value"]:
        return False
    if pod["age_minutes"] < int(evictor["minPodAge"].rstrip("m")):
        return False
    protected = {c["name"] for c in evictor["podProtections"]["config"]["PodsWithPVC"]["protectedStorageClasses"]}
    if protected & set(pod["claim_classes"]):
        return False
    affinity = pod["affinity"]
    best = max(node_weight(affinity, n) for n in nodes.values())
    return best > node_weight(affinity, nodes[node])


def test_policy_decides_the_observed_pods():
    """The policy, as upstream evaluates it, evicts the pods the dry run of 2026-12-14 left on the buffer: the zero
    came from the dry run, not from the policy (reference, "Dry run")."""
    policy = yaml.safe_load((SCHED / "descheduler-policy.yaml").read_text())
    nodes = node_labels()
    buffer = next(name for name, n in PLACEMENT["nodes"].items() if n["slot"] == "buffer")
    home = {n["slot"]: name for name, n in PLACEMENT["nodes"].items()}
    headlamp = {"namespace": "headlamp", "owner": "ReplicaSet", "priority": 0, "age_minutes": 275, "claim_classes": [],
                "affinity": expected_affinity("core")}
    assert would_evict(policy, headlamp, buffer, nodes), "headlamp on the buffer scores 0 against 110 at home"
    assert not would_evict(policy, headlamp, home["core"], nodes), "at home nothing scores more"
    penpot = dict(headlamp, namespace="penpot", affinity=expected_affinity("compute"))  # a compute application in the return
    assert would_evict(policy, penpot, buffer, nodes)
    if "compute" in home:
        assert would_evict(policy, headlamp, home["compute"], nodes), "on the other main node: 10 against 110"
    else:
        # Vacant compute slot (WP #594): every buffer scores 0 for a compute application, the core node 10.
        assert not would_evict(policy, penpot, home["core"], nodes), "with compute vacant the core node is the best"
        for name, n in PLACEMENT["nodes"].items():
            if n["slot"] == "buffer":
                assert would_evict(policy, penpot, name, nodes) and would_evict(policy, headlamp, name, nodes), name
    assert not would_evict(policy, dict(headlamp, age_minutes=10), buffer, nodes), "minPodAge"
    assert not would_evict(policy, dict(headlamp, claim_classes=["local-path"]), buffer, nodes), "node-local data"
    assert not would_evict(policy, dict(headlamp, priority=100000), buffer, nodes), "doku-high stays"
    assert not would_evict(policy, dict(headlamp, namespace="argocd"), buffer, nodes), "namespaces.include"
    # A relieved application (#736) is never returned: its namespace is out of the policy, and on its relief node
    # nothing scores more anyway; elsewhere (its relief node away) it stays where the scheduler put it.
    included = policy["profiles"][0]["pluginConfig"][1]["args"]["namespaces"]["include"]
    by_app = apps()
    for name, app in PLACEMENT["applications"].items():
        if "relief" not in app:
            continue
        namespace = namespace_of(by_app[name])
        assert namespace not in included, f"{name}: relieved, yet in the descheduler's namespaces"
        pod = dict(headlamp, namespace=namespace, affinity=affinity_of(name))
        assert not would_evict(policy, pod, app["relief"]["node"], nodes)
        for other in nodes:
            assert not would_evict(policy, pod, other, nodes), f"{name} on {other}: never evicted"
        assert would_evict(policy, pod, app["relief"]["node"], nodes,
                           include=[namespace]) is False, f"{name}: on its relief node nothing scores more"


def test_preview():
    """The hand-started preview (descheduler-dry-run.py): v0.37.0's --dry-run fills its fake client asynchronously and
    its first cycle can see no pod, so a dry run must run several cycles; the probe uses the real cache and cannot
    evict; neither feeds the repeated-evictions alert; the CronJob itself never runs in dry-run mode."""
    spec = importlib.util.spec_from_file_location("preview", SCHED / "descheduler-dry-run.py")
    preview = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(preview)
    cron = {d["kind"]: d for d in load_all(SCHED / "descheduler.yaml")}["CronJob"]
    template = cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    (scheduled,) = template["containers"]
    assert "--dry-run" not in scheduled["args"], "the CronJob evicts for real; the preview is a separate Job"
    kustomization = yaml.safe_load((SCHED / "kustomization.yaml").read_text())
    assert "descheduler-dry-run.py" not in str(kustomization), "the preview is never deployed by Argo CD"

    log_rules = {r["alert"]: r for g in yaml.safe_load((ROOT / "services/observability/log-alerts.yml").read_text())["groups"]
                 for r in g["rules"]}
    assert 'container="descheduler"' in log_rules["NodePreferenceEvictionsRepeated"]["expr"]

    for probe in (False, True):
        job = preview.job(probe=probe)
        assert job["kind"] == "Job" and job["metadata"]["namespace"] == "kube-system"
        assert job["metadata"]["generateName"].startswith("descheduler-") and "name" not in job["metadata"]
        pod = job["spec"]["template"]["spec"]
        (container,) = pod["containers"]
        assert container["name"] != "descheduler", "a preview's lines never count towards NodePreferenceEvictionsRepeated"
        assert container["image"] == scheduled["image"] and container["volumeMounts"] == scheduled["volumeMounts"]
        assert pod["initContainers"][0] == template["initContainers"][0], "the same gate decides"
        for key in ("serviceAccountName", "volumes", "securityContext", "restartPolicy"):
            assert pod[key] == template[key], key
        assert job["spec"]["backoffLimit"] == 0 and job["spec"]["activeDeadlineSeconds"] <= 600

    dry = preview.job()["spec"]
    (container,) = dry["template"]["spec"]["containers"]
    assert container["args"] == scheduled["args"] + ["--dry-run", "--descheduling-interval", preview.INTERVAL]
    interval = int(preview.INTERVAL.rstrip("s"))
    assert dry["activeDeadlineSeconds"] >= 4 * interval, "time for the cycles after the first, which alone proves nothing"
    assert len(dry["template"]["spec"]["initContainers"]) == 1

    probe = preview.job(probe=True)["spec"]
    (container,) = probe["template"]["spec"]["containers"]
    assert container["args"] == scheduled["args"], "the real client: no --dry-run, one cycle"
    gate, limit = probe["template"]["spec"]["initContainers"]
    assert limit["image"] == gate["image"] and limit["securityContext"] == gate["securityContext"]
    script = limit["command"][3]
    assert limit["command"][:3] == ["python", "-I", "-c"]
    active = (SCHED / "descheduler-policy.yaml").read_text()
    paused = (SCHED / "descheduler-paused.yaml").read_text()
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "policy.yaml"
        run = script.replace("/policy-dir/policy.yaml", str(target))

        def apply(text):
            target.write_text(text)
            try:
                exec(compile(run, "probe-limit", "exec"), {})  # noqa: S102 - the init container's own script
            except SystemExit as stop:
                if stop.code not in (None, 0):
                    return None
            return target.read_text()

        limited = yaml.safe_load(apply(active))
        assert limited["maxNoOfPodsToEvictPerNamespace"] == 0, "every candidate refused before the eviction API"
        assert dict(limited, maxNoOfPodsToEvictPerNamespace=1) == yaml.safe_load(active), "nothing else changes"
        assert apply(paused) == paused, "the paused policy evicts nothing as it is"
        assert apply(active.replace(preview.LIMIT_FROM, "maxNoOfPodsToEvictPerNamespace: 2\n")) is None, \
            "an unexpected policy stops the probe before the descheduler starts"

    guide = (ROOT / "docs/guides/k3s-node-preferences-and-the-return-to-the-preferred-node.md").read_text()
    assert "services/scheduling/descheduler-dry-run.py" in guide and "--probe" in guide, "the rollout's preview step"


def main():
    test_declaration()
    test_workloads()
    test_node_labels()
    test_policy()
    test_policy_decides_the_observed_pods()
    test_cronjob()
    test_preview()
    test_gate()
    print("PASS: node preferences (placement.yaml, every workload, node labels, budgets), descheduler policy and bounds, "
          "the observed off-slot pods evicted by the policy, CronJob, preview Job (dry run over several cycles, probe), RBAC, gate")


if __name__ == "__main__":
    main()
