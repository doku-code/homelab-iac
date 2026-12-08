#!/usr/bin/env python3
"""May a workload needing N MiB start in k3s now? The preflight before a memory-heavy manual run (TASK-130).

  scripts/run-preflight.py --need 1536Mi --alertmanager http://192.168.0.55:9093
  scripts/run-preflight.py --cronjob services/renovate/cronjob.yaml ...  (N: the pod's effective memory request; its
                                                                           required pod anti-affinity is applied)
  scripts/run-preflight.py --values services/openproject/values.yaml --key resources.requests.memory ...

Read-only, no credential of its own (kubectl's context). Two sources:
  alerts    Alertmanager's alerts now (GET /api/v2/alerts: active, silenced and inhibited alike).
            (a) A capacity alert (CAPACITY_ALERTS, in its scope) refuses whatever its severity, silenced or inhibited:
                a silence hides the message, not the condition.
                The same alert outside its scope (a host or guest the run does not execute on) is noted and does
                not refuse, critical or not: it measures a machine this run puts no load on.
            (b) Any other critical alert refuses unless status.silencedBy is non-empty: a silence is a person's
                statement that the condition is known; an inhibition is only the rule set's de-duplication and still
                refuses. A missing status, `unprocessed`, or `suppressed` with both lists empty count as active.
            Scopes: the k3s nodes, and the Proxmox hosts that run them, both from the k3s root's declaration
            (terraform/stacks/k3s/terraform.tfvars.example, CLUSTER_DECLARATION) and the nodes the API lists; an entry
            not read or a Ready node not declared refuses (exit 2, "scope unreadable").
  capacity  from the Kubernetes API: the nodes (Ready, cordoned, NoSchedule taints, allocatable) and the pods (Pending
            and Running with a node: each pod's effective memory request, init containers included); from
            VictoriaMetrics (scripts/job_metrics.py's address) each node's available memory
            (node_memory_MemAvailable_bytes, the measure of MemoryAvailableLow/Critical).
            Refused unless every node is Ready and one schedulable node, not excluded by the workload's required pod
            anti-affinity, has available memory >= N + margin and allocatable - requested >= N. The margin is
            MemoryAvailableLow's share of the node's memory (read from services/observability/alerts.yml): starting the
            workload must not put the node under the warning threshold.
One line per finding, then `preflight: ok …` (exit 0) or `preflight: refused: …` (exit 1); a read that fails, or a
constraint the script cannot evaluate, also refuses (exit 2): never fail open. There is no override: a refused run
waits, or the operator decides by hand.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import job_metrics  # noqa: E402 - VictoriaMetrics' address, one definition

ALERTS_FILE = ROOT / "services/observability/alerts.yml"
# Where the k3s servers run: the k3s root's declaration (name = { node = "<Proxmox host>", ... }). Its real tfvars is
# the workstation's (git-ignored); the example is the tracked copy of the allocation (tests/run-preflight.py ties it to
# the node names the API reports in the recorded node list and to the k3s alerts' names).
DECLARATION = "terraform/stacks/k3s/terraform.tfvars.example"
CLUSTER_DECLARATION = ROOT / DECLARATION
# Alerts that say the cluster has less room than it should, refused whatever their severity and silence. Scope:
# "any" wherever it fires; "cluster" the k3s nodes and the Proxmox hosts that run them; "nodes" the k3s nodes alone.
CAPACITY_ALERTS = {
    "KubernetesNodeNotReady": "any",
    "KubernetesNodesLost": "any",
    "KubernetesControlPlaneDegraded": "any",
    "KubernetesMemoryNotN1": "any",
    "EtcdNoLeader": "any",
    "EtcdMembersMissing": "any",
    "EtcdQuorumAtRisk": "any",
    "ProxmoxHostSilent": "cluster",
    "HostSilent": "cluster",
    "MemoryAvailableLow": "cluster",
    "MemoryAvailableCritical": "cluster",
    "MemoryStalling": "cluster",
    "MemoryThrashing": "cluster",
    "HostOomKill": "cluster",
    "SwapFilling": "cluster",
    "SwapNearlyFull": "cluster",
    "K3sServiceNotActive": "nodes",
    # Renovate's emptyDir takes up to 4Gi of the node's disk.
    "DiskAlmostFull": "nodes",
    "DiskFillingUp": "nodes",
}
# Not listed: KubernetesMetricsSourceMissing. Nothing here reads kube-state-metrics, kubelet or cAdvisor any more (the
# requests come from the API); a source missing blinds alerts, which the critical rule and the API reads cover.
MIB = 1024 * 1024
UNITS = {"Ki": 1024, "Mi": MIB, "Gi": 1024 * MIB, "Ti": 1024 ** 4, "k": 1000, "M": 1000 ** 2, "G": 1000 ** 3, "T": 1000 ** 4, "": 1}
NODE_NAME = re.compile(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?")
OPERATORS = ("In", "NotIn", "Exists", "DoesNotExist")


class ReadError(Exception):
    pass


class Unevaluated(Exception):
    """A constraint of the workload the preflight does not evaluate: refused, never ignored."""


def quantity(text) -> int:
    """A Kubernetes quantity (1536Mi, 3Gi, 7930628Ki, 512M) in bytes."""
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)(Ki|Mi|Gi|Ti|k|M|G|T|)", str(text).strip())
    if not match:
        raise ValueError(f"not a memory quantity: {text!r}")
    return int(float(match.group(1)) * UNITS[match.group(2)])


def margin_share(text: str | None = None) -> float:
    """MemoryAvailableLow's threshold: the share of a node's memory that must stay available."""
    groups = yaml.safe_load(text if text is not None else ALERTS_FILE.read_text())["groups"]
    rule = next(r for g in groups for r in g["rules"] if r.get("alert") == "MemoryAvailableLow")
    match = re.fullmatch(r"avg_over_time\(node_memory_MemAvailable_bytes\[\w+\]\) / node_memory_MemTotal_bytes < (0\.[0-9]+)", rule["expr"])
    if not match:
        raise ValueError(f"MemoryAvailableLow's expression changed: {rule['expr']}")
    return float(match.group(1))


def cluster_hosts(text: str | None = None) -> dict:
    """k3s server -> the Proxmox host that runs it, from the k3s root's declaration. An entry this does not read (node
    not its first key, a name of another shape) refuses: a server dropped silently would take its host out of scope."""
    text = text if text is not None else CLUSTER_DECLARATION.read_text()
    found = {}
    for line in text.splitlines():
        if not re.match(r'\s*"[^"]*"\s*=\s*\{', line):
            continue
        entry = re.match(r'\s*"([a-z0-9-]+)"\s*=\s*\{\s*node\s*=\s*"([a-z0-9-]+)"', line)
        if not entry:
            raise ValueError(f"{DECLARATION}: an entry not read (node must be its first key): {line.strip()[:80]}")
        found[entry.group(1)] = entry.group(2)
    if not found:
        raise ValueError(f"no k3s server declared in {DECLARATION}")
    return found


def effective_request(spec: dict) -> int:
    """The memory a pod asks the scheduler for: the larger of the containers' sum (plus restartable init containers,
    the sidecars) and each other init container plus the sidecars started before it (Kubernetes' effective request)."""
    def request(container):
        return quantity(((container.get("resources") or {}).get("requests") or {}).get("memory", "0"))
    sidecars, init_peak = 0, 0
    for container in spec.get("initContainers") or []:
        if container.get("restartPolicy") == "Always":
            sidecars += request(container)
        else:
            init_peak = max(init_peak, sidecars + request(container))
    return max(init_peak, sum(request(c) for c in spec.get("containers") or []) + sidecars)


def pod_request(cronjob: dict) -> int:
    return effective_request(cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"])


def value_at(document: dict, key: str) -> int:
    for part in key.split("."):
        document = document[part]
    return quantity(document)


def anti_affinity(cronjob: dict) -> list:
    """The required pod anti-affinity terms of a CronJob's pod as (namespaces, selector); Unevaluated for any placement
    constraint this script does not evaluate (it would otherwise say ok for a pod that stays Pending)."""
    namespace = cronjob.get("metadata", {}).get("namespace", "default")
    spec = cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    if spec.get("nodeSelector") or spec.get("nodeName") or spec.get("topologySpreadConstraints"):
        raise Unevaluated("nodeSelector, nodeName or topologySpreadConstraints")
    affinity = spec.get("affinity") or {}
    if (affinity.get("nodeAffinity") or {}).get("requiredDuringSchedulingIgnoredDuringExecution"):
        raise Unevaluated("required node affinity")
    if (affinity.get("podAffinity") or {}).get("requiredDuringSchedulingIgnoredDuringExecution"):
        raise Unevaluated("required pod affinity")
    terms = []
    for term in (affinity.get("podAntiAffinity") or {}).get("requiredDuringSchedulingIgnoredDuringExecution") or []:
        if term.get("topologyKey") != "kubernetes.io/hostname":
            raise Unevaluated(f"anti-affinity over topologyKey {term.get('topologyKey')!r}")
        if term.get("namespaceSelector") is not None or term.get("matchLabelKeys") or term.get("mismatchLabelKeys"):
            raise Unevaluated("anti-affinity with namespaceSelector, matchLabelKeys or mismatchLabelKeys")
        selector = term.get("labelSelector")
        if selector is None:
            raise Unevaluated("anti-affinity without labelSelector")
        for expression in selector.get("matchExpressions") or []:
            if expression.get("operator") not in OPERATORS:
                raise Unevaluated(f"anti-affinity operator {expression.get('operator')!r}")
        if set(selector) - {"matchLabels", "matchExpressions"}:
            raise Unevaluated(f"anti-affinity selector fields {sorted(set(selector) - {'matchLabels', 'matchExpressions'})}")
        terms.append((list(term.get("namespaces") or [namespace]), selector))
    return terms


def selects(selector: dict, labels: dict) -> bool:
    if any(labels.get(k) != v for k, v in (selector.get("matchLabels") or {}).items()):
        return False
    for e in selector.get("matchExpressions") or []:
        key, operator, values = e["key"], e["operator"], e.get("values") or []
        if operator == "In" and labels.get(key) not in values:
            return False
        if operator == "NotIn" and key in labels and labels[key] in values:
            return False
        if operator == "Exists" and key not in labels:
            return False
        if operator == "DoesNotExist" and key in labels:
            return False
    return True


# ── The reads (replaced by recorded answers in tests/run-preflight.py) ─────────────────────────────────────────

def read_alerts(alertmanager: str) -> list:
    with urllib.request.urlopen(alertmanager.rstrip("/") + "/api/v2/alerts", timeout=15) as response:  # noqa: S310
        return json.load(response)


def read_kubernetes(context: str, kind: str) -> dict:
    command = ["kubectl", "--context", context, "get", kind, "-o", "json"] + (["-A"] if kind == "pods" else [])
    result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise ReadError(f"kubectl get {kind}: exit {result.returncode}: {result.stderr.strip()[:200]}")
    return json.loads(result.stdout)


def read_metric(url: str, expression: str) -> list:
    query = url.rstrip("/") + "/api/v1/query?" + urllib.parse.urlencode({"query": expression})
    with urllib.request.urlopen(query, timeout=15) as response:  # noqa: S310
        body = json.load(response)
    if body.get("status") != "success":
        raise ReadError(f"VictoriaMetrics: {body.get('error', body.get('status'))}")
    return body["data"]["result"]


# ── The judgement ─────────────────────────────────────────────────────────────────────────────────────────────

def in_scope(scope: str, instance: str, nodes: set, hosts: set) -> bool:
    if scope == "any":
        return True
    return instance in nodes or (scope == "cluster" and instance in hosts)


def judge_alerts(alerts: list, nodes: set, hosts: set) -> tuple[list, list]:
    """(lines, refusals) for the alerts firing now; nodes: the k3s nodes, hosts: the Proxmox hosts that run them."""
    lines, refusals = [], []
    if not isinstance(alerts, list):
        raise ReadError("Alertmanager's answer is not a list of alerts")
    for alert in sorted(alerts, key=lambda a: (a["labels"].get("alertname", ""), a["labels"].get("instance", ""))):
        labels = alert["labels"]
        name, severity, instance = labels.get("alertname", "?"), labels.get("severity", "none"), labels.get("instance", "")
        status = alert.get("status") or {}
        silenced, inhibited = bool(status.get("silencedBy")), bool(status.get("inhibitedBy"))
        state = "silenced" if silenced else "inhibited" if inhibited else "active"
        where = f" {instance}" if instance else ""
        scope = CAPACITY_ALERTS.get(name)
        if scope and in_scope(scope, instance, nodes, hosts):
            why = "capacity"
        elif scope:
            # A capacity alert of a machine the run does not execute on (a Proxmox host without a k3s server, a guest
            # outside the cluster) says nothing about the room this run needs: noted whatever its severity, so that a
            # standing alert elsewhere cannot block a run here (operator, 2026-12-08). The alert stays firing.
            lines.append(f"alert {name}{where} ({severity}, {state}): noted (outside the run's scope): does not refuse")
            continue
        elif severity == "critical" and not silenced:
            why = "critical"
        elif severity == "critical":
            lines.append(f"alert {name}{where} ({severity}, {state}): noted (critical, silenced): does not refuse")
            continue
        else:
            lines.append(f"alert {name}{where} ({severity}, {state}): noted, does not refuse")
            continue
        lines.append(f"alert {name}{where} ({severity}, {state}): refuses ({why})")
        refusals.append(f"{name}{where} firing ({why})")
    return lines, refusals


def pods_by_node(pods: dict) -> dict:
    """node -> [(namespace, labels, effective request)] of the pods Pending or Running there."""
    found = {}
    for pod in pods.get("items", []):
        node = (pod.get("spec") or {}).get("nodeName")
        if not node or (pod.get("status") or {}).get("phase") not in ("Pending", "Running"):
            continue
        meta = pod.get("metadata") or {}
        found.setdefault(node, []).append((meta.get("namespace", ""), meta.get("labels") or {}, effective_request(pod["spec"])))
    return found


def judge_capacity(need: int, share: float, nodes: dict, pods: dict, available: list, total: list, terms=()) -> tuple[list, list]:
    """(lines, refusals): every node Ready, and one schedulable node, not excluded by the anti-affinity terms, with room."""
    by_instance = {}
    for name, series in (("available", available), ("total", total)):
        for sample in series:
            by_instance.setdefault(sample["metric"].get("instance", ""), {})[name] = float(sample["value"][1])
    placed = pods_by_node(pods)
    lines, refusals, fitting = [], [], []
    items = nodes.get("items", [])
    if not items:
        return ["nodes: the API lists none"], ["no node listed"]
    for node in sorted(items, key=lambda n: n["metadata"]["name"]):
        name = node["metadata"]["name"]
        ready = any(c.get("type") == "Ready" and c.get("status") == "True" for c in node.get("status", {}).get("conditions", []))
        cordoned = bool(node.get("spec", {}).get("unschedulable"))
        tainted = [t["key"] for t in node.get("spec", {}).get("taints", []) or [] if t.get("effect") in ("NoSchedule", "NoExecute")]
        allocatable = quantity(node.get("status", {}).get("allocatable", {}).get("memory", "0"))
        here = placed.get(name, [])
        excluded = sorted({f"{ns}/{labels.get('app.kubernetes.io/name', '?')}" for ns, labels, _ in here
                           for namespaces, selector in terms if ns in namespaces and selects(selector, labels)})
        memory = by_instance.get(name, {})
        state = ("Ready" if ready else "NotReady") + (", cordoned" if cordoned else "") + (f", tainted {','.join(tainted)}" if tainted else "")
        if excluded:
            state += f", excluded by anti-affinity ({', '.join(excluded)} runs there)"
        if not ready:
            refusals.append(f"{name} NotReady")
        if "available" not in memory or "total" not in memory:
            lines.append(f"node {name}: {state}; no memory metrics: does not count")
            continue
        margin = share * memory["total"]
        free = allocatable - sum(request for _, _, request in here)
        enough = memory["available"] >= need + margin and free >= need
        schedulable = ready and not cordoned and not tainted and not excluded
        verdict = "fits" if enough and schedulable else ("room, but not schedulable" if enough else "too little")
        lines.append(f"node {name}: {state}; available {memory['available'] / MIB:.0f} MiB of {memory['total'] / MIB:.0f} "
                     f"(needs {need / MIB:.0f} + margin {margin / MIB:.0f}), unrequested {free / MIB:.0f} MiB of "
                     f"allocatable {allocatable / MIB:.0f}: {verdict}")
        if enough and schedulable:
            fitting.append(name)
    if not fitting:
        refusals.append(f"no schedulable node has {need / MIB:.0f} MiB plus the margin available and unrequested")
    return lines, refusals


def preflight(need: int, alertmanager: str, context: str, metrics: str, readers=None, terms=()) -> tuple[int, list]:
    """Exit code (0 ok, 1 refused, 2 a read failed) and the lines to print."""
    readers = readers or {"alerts": read_alerts, "kubernetes": read_kubernetes, "metric": read_metric}
    lines, refusals, failed = [f"preflight: a workload needing {need / MIB:.0f} MiB"], [], []
    nodes, names = None, []
    try:
        nodes = readers["kubernetes"](context, "nodes")
        names = [n["metadata"]["name"] for n in nodes.get("items", [])]
        if not all(isinstance(n, str) and NODE_NAME.fullmatch(n) for n in names):
            raise ReadError(f"unexpected node names: {names}")
    except Exception as error:  # noqa: BLE001 - any failure to read refuses
        failed.append(f"nodes unreadable ({type(error).__name__}: {error})")
        nodes = None
    declared = {}
    try:
        declared = cluster_hosts()
        # A Ready node the declaration does not name: its Proxmox host would fall out of the scope.
        undeclared = [n["metadata"]["name"] for n in (nodes or {}).get("items", []) if n["metadata"]["name"] not in declared and any(
            c.get("type") == "Ready" and c.get("status") == "True" for c in n.get("status", {}).get("conditions", []))]
        if undeclared:
            raise ValueError(f"Ready in the API, not declared in {DECLARATION}: {', '.join(undeclared)}")
    except Exception as error:  # noqa: BLE001
        failed.append(f"scope unreadable ({type(error).__name__}: {error})")
    try:
        k3s_nodes, hosts = set(declared) | set(names), set(declared.values())
        alert_lines, alert_refusals = judge_alerts(readers["alerts"](alertmanager), k3s_nodes, hosts)
        lines += alert_lines or ["alerts: none firing"]
        refusals += alert_refusals
    except Exception as error:  # noqa: BLE001
        failed.append(f"alerts unreadable ({alertmanager}: {type(error).__name__}: {error})")
    if nodes is not None:
        try:
            pods = readers["kubernetes"](context, "pods")
            if not isinstance(pods.get("items"), list):
                raise ReadError("the pod list has no items")
            # A PromQL string: no backslash (re.escape's \- is not a valid escape there); a dot as [.].
            selector = "|".join(name.replace(".", "[.]") for name in names) or "none"
            available = readers["metric"](metrics, f'node_memory_MemAvailable_bytes{{instance=~"{selector}"}}')
            total = readers["metric"](metrics, f'node_memory_MemTotal_bytes{{instance=~"{selector}"}}')
            node_lines, node_refusals = judge_capacity(need, margin_share(), nodes, pods, available, total, terms)
            lines += node_lines
            refusals += node_refusals
        except Exception as error:  # noqa: BLE001
            failed.append(f"capacity unreadable ({type(error).__name__}: {error})")
    if failed:
        lines += [f"preflight: refused: {'; '.join(failed + refusals)}"]
        return 2, lines
    if refusals:
        lines.append(f"preflight: refused: {'; '.join(refusals)}")
        return 1, lines
    lines.append(f"preflight: ok: no critical or capacity alert, every node Ready, room for {need / MIB:.0f} MiB")
    return 0, lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    need = parser.add_mutually_exclusive_group(required=True)
    need.add_argument("--need", help="the memory the workload needs (a Kubernetes quantity, 1536Mi)")
    need.add_argument("--cronjob", help="a CronJob manifest: its pod's effective memory request and required anti-affinity")
    need.add_argument("--values", help="a YAML file holding the quantity at --key")
    parser.add_argument("--key", help="the dotted key of --values (resources.requests.memory)")
    parser.add_argument("--alertmanager", required=True)
    parser.add_argument("--context", default="doku-lab")
    parser.add_argument("--metrics", default=job_metrics.VICTORIAMETRICS_URL)
    args = parser.parse_args(argv)
    terms = []
    try:
        if args.cronjob:
            cronjob = yaml.safe_load(Path(args.cronjob).read_text())
            amount, terms = pod_request(cronjob), anti_affinity(cronjob)
        elif args.values:
            if not args.key:
                parser.error("--values needs --key")
            amount = value_at(yaml.safe_load(Path(args.values).read_text()), args.key)
        else:
            amount = quantity(args.need)
    except Unevaluated as error:
        print(f"preflight: refused: a placement constraint this preflight does not evaluate ({error})")
        return 2
    except (OSError, KeyError, ValueError, TypeError) as error:
        print(f"preflight: refused: the need is unreadable ({error})")
        return 2
    code, lines = preflight(amount, args.alertmanager, args.context, args.metrics, terms=terms)
    print("\n".join(lines), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
