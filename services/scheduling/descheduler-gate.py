"""The descheduler's gate (#544): runs before every descheduler run and hands it the active policy only when the
cluster has settled; otherwise the paused one (no plugin, nothing evicted). Standard library only; it reads nodes and
pods with the descheduler's own service account and writes nothing to the cluster.

Settled means all of:
- every node is Ready, has been Ready for at least SETTLE_SECONDS (a Ready condition without a transition time
  counts as not settled), and is not cordoned: a node being drained or kept out of scheduling pauses everything, as
  the descheduler itself would still count a cordoned node as a better home;
- no node carries a NoSchedule or NoExecute taint, and no node reports a *Pressure condition True: the descheduler
  ignores both when it weighs a home, so a pod would be evicted and placed back on the same node at every run;
- every pod of NAMESPACES (the namespaces the policy acts on) that is not finished is Running, Ready and not being
  deleted: the previous run's evictions are back before the next piece of a service moves.
Every node counts, the buffer included: a buffer that is NotReady pauses the return too (the guide says why).

Exit status 0 when it wrote a policy (active or paused); 1 when the API could not be read: no policy is written, the
pod fails, the descheduler does not run, and NodePreferenceReturnStale reports a mechanism that stays broken.
"""
import datetime
import json
import os
import shutil
import ssl
import sys
import urllib.request

ACCOUNT = "/var/run/secrets/kubernetes.io/serviceaccount"
POLICIES = "/policies"      # the ConfigMap descheduler-policy: policy.yaml and paused.yaml
POLICY_DIR = "/policy-dir"  # the emptyDir the descheduler reads policy.yaml from


def reasons_to_pause(nodes, pods, now, settle_seconds):
    """What keeps this run paused (an empty list: settled). nodes and pods are API objects (dicts)."""
    reasons = []
    for node in nodes:
        name = node["metadata"]["name"]
        if node.get("spec", {}).get("unschedulable"):
            reasons.append(f"node {name} is cordoned")
        for taint in node.get("spec", {}).get("taints") or []:
            if taint.get("effect") in ("NoSchedule", "NoExecute"):
                reasons.append(f"node {name} has the taint {taint.get('key')}:{taint['effect']}")
        conditions = node.get("status", {}).get("conditions") or []
        for condition in conditions:
            if condition.get("type", "").endswith("Pressure") and condition.get("status") == "True":
                reasons.append(f"node {name} reports {condition['type']}")
        ready = next((c for c in conditions if c.get("type") == "Ready"), None)
        if not ready or ready.get("status") != "True":
            reasons.append(f"node {name} is not Ready")
            continue
        if not ready.get("lastTransitionTime"):
            reasons.append(f"node {name} is Ready since an unknown time")
            continue
        since = datetime.datetime.fromisoformat(ready["lastTransitionTime"].replace("Z", "+00:00"))
        age = (now - since).total_seconds()
        if age < settle_seconds:
            reasons.append(f"node {name} Ready for {int(age)}s only (settling time {settle_seconds}s)")
    for pod in pods:
        meta, status = pod["metadata"], pod.get("status", {})
        if status.get("phase") in ("Succeeded", "Failed"):
            continue
        name = f"{meta.get('namespace')}/{meta['name']}"
        if meta.get("deletionTimestamp"):
            reasons.append(f"pod {name} is terminating")
        elif status.get("phase") != "Running":
            reasons.append(f"pod {name} is {status.get('phase', 'without a phase')}")
        elif not any(c.get("type") == "Ready" and c.get("status") == "True" for c in status.get("conditions") or []):
            reasons.append(f"pod {name} is not Ready")
    return reasons


def get(path):
    host = os.environ["KUBERNETES_SERVICE_HOST"]
    port = os.environ.get("KUBERNETES_SERVICE_PORT", "443")
    with open(f"{ACCOUNT}/token") as handle:
        token = handle.read().strip()
    request = urllib.request.Request(f"https://{host}:{port}{path}", headers={"Authorization": f"Bearer {token}"})
    context = ssl.create_default_context(cafile=f"{ACCOUNT}/ca.crt")
    with urllib.request.urlopen(request, context=context, timeout=30) as response:
        return json.load(response)["items"]


def main():
    settle = int(os.environ["SETTLE_SECONDS"])
    namespaces = os.environ["NAMESPACES"].split(",")
    try:
        nodes = get("/api/v1/nodes")
        pods = [pod for namespace in namespaces for pod in get(f"/api/v1/namespaces/{namespace}/pods")]
    except Exception as error:  # noqa: BLE001 - any failure to read the cluster: fail closed
        print(f"gate: cannot read the cluster ({type(error).__name__}: {error}); the descheduler does not run", flush=True)
        return 1
    reasons = reasons_to_pause(nodes, pods, datetime.datetime.now(datetime.timezone.utc), settle)
    source = f"{POLICIES}/paused.yaml" if reasons else f"{POLICIES}/policy.yaml"
    shutil.copyfile(source, f"{POLICY_DIR}/policy.yaml")
    if reasons:
        print("gate: paused this run: " + "; ".join(reasons), flush=True)
    else:
        print(f"gate: settled ({len(nodes)} nodes, {len(pods)} pods in {len(namespaces)} namespaces): active policy", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
