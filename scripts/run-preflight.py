#!/usr/bin/env python3
"""May a workload needing N MiB start in k3s now? The preflight before a memory-heavy manual run (TASK-130).

  scripts/run-preflight.py --need 1536Mi --alertmanager http://192.168.0.55:9093
  scripts/run-preflight.py --cronjob services/renovate/cronjob.yaml ...       (N: the pod's effective memory request)
  scripts/run-preflight.py --values services/openproject/values.yaml --key resources.requests.memory ...

Read-only, no credential of its own, two reads:
  alerts    Alertmanager's alerts now (GET /api/v2/alerts: active, silenced and inhibited alike; a silence or an
            inhibition hides a message, not the condition). Refused on any alert of severity critical, and on the
            capacity alerts of CAPACITY_ALERTS whatever their severity (the memory ones where they concern a k3s node
            or a Proxmox host).
  capacity  the nodes from the Kubernetes API (kubectl get nodes: Ready, cordoned, NoSchedule taints, allocatable;
            the cordon is in no metric) and, from VictoriaMetrics (scripts/job_metrics.py's address), each node's
            available memory (node_memory_MemAvailable_bytes, the measure of MemoryAvailableLow/Critical) and the
            memory its pods request (kube-state-metrics). Refused unless every node is Ready and one schedulable node
            has available memory >= N + margin and allocatable - requested >= N. The margin is MemoryAvailableLow's
            share of the node's memory (read from services/observability/alerts.yml): starting the workload must not
            put the node under the warning threshold.
One line per finding, then `preflight: ok …` (exit 0) or `preflight: refused: …` (exit 1); a read that fails also
refuses (exit 2): never fail open. There is no override: a refused run waits, or the operator decides by hand.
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
# Alerts that say the cluster has less room than it should, refused whatever their severity. A pattern limits an alert
# to the instances that carry the cluster (a k3s node, a Proxmox host under one); None: wherever it fires.
CLUSTER_HOSTS = r"k3s-.+|pve-.+"
CAPACITY_ALERTS = {
    "KubernetesNodeNotReady": None,
    "KubernetesNodesLost": None,
    "KubernetesControlPlaneDegraded": None,
    "KubernetesMemoryNotN1": None,
    "EtcdNoLeader": None,
    "EtcdMembersMissing": None,
    "EtcdQuorumAtRisk": None,
    "ProxmoxHostSilent": None,
    "HostSilent": CLUSTER_HOSTS,
    "MemoryAvailableLow": CLUSTER_HOSTS,
    "MemoryAvailableCritical": CLUSTER_HOSTS,
    "MemoryStalling": CLUSTER_HOSTS,
    "MemoryThrashing": CLUSTER_HOSTS,
    "HostOomKill": CLUSTER_HOSTS,
}
MIB = 1024 * 1024
UNITS = {"Ki": 1024, "Mi": MIB, "Gi": 1024 * MIB, "Ti": 1024 ** 4, "k": 1000, "M": 1000 ** 2, "G": 1000 ** 3, "T": 1000 ** 4, "": 1}
REQUESTED = ('sum by (node) (kube_pod_container_resource_requests{resource="memory"} * on (namespace, pod) group_left () '
             'max by (namespace, pod) (kube_pod_status_phase{phase=~"Pending|Running"} == 1))')


class ReadError(Exception):
    pass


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


def pod_request(cronjob: dict) -> int:
    """The memory a CronJob's pod asks the scheduler for: the larger of the largest init container and the sum of the
    containers (Kubernetes' effective request)."""
    spec = cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]

    def request(container):
        return quantity(container.get("resources", {}).get("requests", {}).get("memory", "0"))
    return max([request(c) for c in spec.get("initContainers", [])] + [sum(request(c) for c in spec["containers"])])


def value_at(document: dict, key: str) -> int:
    for part in key.split("."):
        document = document[part]
    return quantity(document)


# ── The reads (replaced by recorded answers in tests/run-preflight.py) ─────────────────────────────────────────

def read_alerts(alertmanager: str) -> list:
    with urllib.request.urlopen(alertmanager.rstrip("/") + "/api/v2/alerts", timeout=15) as response:  # noqa: S310
        return json.load(response)


def read_nodes(context: str) -> dict:
    result = subprocess.run(["kubectl", "--context", context, "get", "nodes", "-o", "json"], capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise ReadError(f"kubectl get nodes: exit {result.returncode}: {result.stderr.strip()[:200]}")
    return json.loads(result.stdout)


def read_metric(url: str, expression: str) -> list:
    query = url.rstrip("/") + "/api/v1/query?" + urllib.parse.urlencode({"query": expression})
    with urllib.request.urlopen(query, timeout=15) as response:  # noqa: S310
        body = json.load(response)
    if body.get("status") != "success":
        raise ReadError(f"VictoriaMetrics: {body.get('error', body.get('status'))}")
    return body["data"]["result"]


# ── The judgement ─────────────────────────────────────────────────────────────────────────────────────────────

def judge_alerts(alerts: list) -> tuple[list, list]:
    """(lines, refusals) for the alerts firing now."""
    lines, refusals = [], []
    for alert in sorted(alerts, key=lambda a: (a["labels"].get("alertname", ""), a["labels"].get("instance", ""))):
        labels = alert["labels"]
        name, severity, instance = labels.get("alertname", "?"), labels.get("severity", "none"), labels.get("instance", "")
        state = alert.get("status", {}).get("state", "active")
        where = f" {instance}" if instance else ""
        scope = CAPACITY_ALERTS.get(name, False)
        if severity == "critical":
            why = "critical"
        elif scope is not False and (scope is None or re.fullmatch(scope, instance)):
            why = "capacity"
        else:
            lines.append(f"alert {name}{where} ({severity}, {state}): noted, does not refuse")
            continue
        lines.append(f"alert {name}{where} ({severity}, {state}): refuses ({why})")
        refusals.append(f"{name}{where} firing ({why})")
    return lines, refusals


def judge_capacity(need: int, share: float, nodes: dict, available: list, total: list, requested: list) -> tuple[list, list]:
    """(lines, refusals): every node Ready, and one schedulable node with room for `need`."""
    by_instance = {}
    for name, series in (("available", available), ("total", total)):
        for sample in series:
            by_instance.setdefault(sample["metric"].get("instance", ""), {})[name] = float(sample["value"][1])
    asked = {s["metric"].get("node", ""): float(s["value"][1]) for s in requested}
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
        memory = by_instance.get(name, {})
        state = ("Ready" if ready else "NotReady") + (", cordoned" if cordoned else "") + (f", tainted {','.join(tainted)}" if tainted else "")
        if not ready:
            refusals.append(f"{name} NotReady")
        if "available" not in memory or "total" not in memory:
            lines.append(f"node {name}: {state}; no memory metrics: does not count")
            continue
        margin = share * memory["total"]
        free = allocatable - asked.get(name, 0.0)
        enough = memory["available"] >= need + margin and free >= need
        schedulable = ready and not cordoned and not tainted
        verdict = "fits" if enough and schedulable else ("room, but not schedulable" if enough else "too little")
        lines.append(f"node {name}: {state}; available {memory['available'] / MIB:.0f} MiB of {memory['total'] / MIB:.0f} "
                     f"(needs {need / MIB:.0f} + margin {margin / MIB:.0f}), unrequested {free / MIB:.0f} MiB of "
                     f"allocatable {allocatable / MIB:.0f}: {verdict}")
        if enough and schedulable:
            fitting.append(name)
    if not fitting:
        refusals.append(f"no schedulable node has {need / MIB:.0f} MiB plus the margin available and unrequested")
    return lines, refusals


def preflight(need: int, alertmanager: str, context: str, metrics: str, readers=None) -> tuple[int, list]:
    """Exit code (0 ok, 1 refused, 2 a read failed) and the lines to print."""
    readers = readers or {"alerts": read_alerts, "nodes": read_nodes, "metric": read_metric}
    lines, refusals, failed = [f"preflight: a workload needing {need / MIB:.0f} MiB"], [], []
    try:
        alert_lines, alert_refusals = judge_alerts(readers["alerts"](alertmanager))
        lines += alert_lines or ["alerts: none firing"]
        refusals += alert_refusals
    except Exception as error:  # noqa: BLE001 - any failure to read refuses
        failed.append(f"alerts unreadable ({alertmanager}: {type(error).__name__}: {error})")
    try:
        nodes = readers["nodes"](context)
        names = [n["metadata"]["name"] for n in nodes.get("items", [])]
        if not all(re.fullmatch(r"[a-z0-9.-]+", name) for name in names):
            raise ReadError(f"unexpected node names: {names}")
        # A PromQL string: no backslash (re.escape's \- is not a valid escape there); a dot as [.].
        hosts = "|".join(name.replace(".", "[.]") for name in names) or "none"
        available = readers["metric"](metrics, f'node_memory_MemAvailable_bytes{{instance=~"{hosts}"}}')
        total = readers["metric"](metrics, f'node_memory_MemTotal_bytes{{instance=~"{hosts}"}}')
        requested = readers["metric"](metrics, REQUESTED)
        node_lines, node_refusals = judge_capacity(need, margin_share(), nodes, available, total, requested)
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
    need.add_argument("--cronjob", help="a CronJob manifest: its pod's effective memory request")
    need.add_argument("--values", help="a YAML file holding the quantity at --key")
    parser.add_argument("--key", help="the dotted key of --values (resources.requests.memory)")
    parser.add_argument("--alertmanager", required=True)
    parser.add_argument("--context", default="doku-lab")
    parser.add_argument("--metrics", default=job_metrics.VICTORIAMETRICS_URL)
    args = parser.parse_args(argv)
    try:
        if args.cronjob:
            amount = pod_request(yaml.safe_load(Path(args.cronjob).read_text()))
        elif args.values:
            if not args.key:
                parser.error("--values needs --key")
            amount = value_at(yaml.safe_load(Path(args.values).read_text()), args.key)
        else:
            amount = quantity(args.need)
    except (OSError, KeyError, ValueError, TypeError) as error:
        print(f"preflight: refused: the need is unreadable ({error})")
        return 2
    code, lines = preflight(amount, args.alertmanager, args.context, args.metrics)
    print("\n".join(lines), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
