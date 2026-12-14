#!/usr/bin/env python3
"""A hand-started preview of the return to the preferred node (#544): prints a Job built from the CronJob in
descheduler.yaml (same service account, gate, policies, image) that shows what a run would evict and evicts nothing.
Nothing here reaches the cluster: the lead pipes the output to kubectl (guide, "What the lead checks at rollout").

  python3 -I services/scheduling/descheduler-dry-run.py          | kubectl --context doku-lab create -f -
  python3 -I services/scheduling/descheduler-dry-run.py --probe  | kubectl --context doku-lab create -f -

Default, --dry-run: the descheduler's own dry-run mode, which talks to a fake client and cannot evict. In v0.37.0 the
fake client is a copy of the real informers, filled asynchronously, and nothing waits for the copy before the first
cycle (docs/reference/external/kubernetes-descheduler-0-37-0-node-affinity-plugin-evictor-a.md, "Dry run"): a
single cycle can see no pod at all and report evictedPods=0. So this job loops every INTERVAL and is read from its
second cycle on; it does not end by itself (deleted after reading, or killed at DEADLINE).

--probe: the real client and the real cache, as the CronJob runs, with maxNoOfPodsToEvictPerNamespace set to 0 by an
init container after the gate. Upstream refuses an eviction over a limit before calling the eviction API
(evictions.go EvictPod), and the plugin logs "Evicting pod" for each candidate before asking, then goes on to the
next: every candidate is named, none is evicted. The init container fails (and the descheduler never starts) unless
the policy the gate wrote carries exactly the expected limit, or is the paused policy without a plugin. One cycle.

The descheduler container is renamed so that the dry run's "Evicted pod in dry run mode" lines do not count towards
NodePreferenceEvictionsRepeated (services/observability/log-alerts.yml matches container="descheduler").
"""
import copy
import json
import sys
from pathlib import Path

import yaml

SCHED = Path(__file__).resolve().parent
INTERVAL = "20s"
DEADLINE = 300
CONTAINER = "descheduler-preview"
LIMIT_FROM = "maxNoOfPodsToEvictPerNamespace: 1\n"
LIMIT_TO = "maxNoOfPodsToEvictPerNamespace: 0\n"
# Runs after the gate on the policy file it wrote: refuses anything but the expected active policy or the paused one.
LIMIT_SCRIPT = (
    "import pathlib,sys\n"
    "p=pathlib.Path('/policy-dir/policy.yaml'); t=p.read_text()\n"
    "if 'enabled: [RemovePodsViolatingNodeAffinity]' not in t: print('probe: paused policy, nothing to limit'); sys.exit(0)\n"
    f"if t.count({LIMIT_FROM!r}) != 1: sys.exit('probe: limit line not found, refusing to run')\n"
    f"p.write_text(t.replace({LIMIT_FROM!r}, {LIMIT_TO!r})); print('probe: maxNoOfPodsToEvictPerNamespace set to 0')\n"
)


def cronjob():
    docs = [d for d in yaml.safe_load_all((SCHED / "descheduler.yaml").read_text()) if d]
    (cron,) = [d for d in docs if d["kind"] == "CronJob"]
    return cron


def job(probe=False):
    cron = cronjob()
    spec = copy.deepcopy(cron["spec"]["jobTemplate"]["spec"])
    spec["activeDeadlineSeconds"] = DEADLINE
    spec["ttlSecondsAfterFinished"] = 3600
    pod = spec["template"]["spec"]
    (container,) = pod["containers"]
    container["name"] = CONTAINER
    if probe:
        gate = pod["initContainers"][0]
        pod["initContainers"].append({
            "name": "probe-limit",
            "image": gate["image"],
            "command": ["python", "-I", "-c", LIMIT_SCRIPT],
            "resources": copy.deepcopy(gate["resources"]),
            "securityContext": copy.deepcopy(gate["securityContext"]),
            "volumeMounts": [{"name": "policy-dir", "mountPath": "/policy-dir"}],
        })
    else:
        container["args"] = container["args"] + ["--dry-run", "--descheduling-interval", INTERVAL]
    mode = "probe" if probe else "dry-run"
    labels = dict(cron["metadata"].get("labels", {}), **{"doku-lab.net/descheduler-preview": mode})
    spec["template"]["metadata"]["labels"] = dict(spec["template"]["metadata"].get("labels", {}),
                                                  **{"doku-lab.net/descheduler-preview": mode})
    return {"apiVersion": "batch/v1", "kind": "Job",
            "metadata": {"generateName": f"descheduler-{mode}-", "namespace": cron["metadata"]["namespace"],
                         "labels": labels},
            "spec": spec}


def main(argv):
    if argv not in ([], ["--probe"]):
        sys.exit(__doc__)
    json.dump(job(probe=argv == ["--probe"]), sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
