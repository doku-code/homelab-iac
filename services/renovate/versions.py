#!/usr/bin/env python3
"""Renovate's own report as a few gauges in VictoriaMetrics (TASK-131): the last container of the Renovate CronJob.

Renovate runs first (an init container) and writes its report (`reportType: 'file'`, config.js); when it exits 0,
this script reads that report and components.json (written by `make docs-maps` from services/renovate/coverage.yaml:
one entry per deployed component, its pin in Git, its files and dependencies) and pushes, in Prometheus text format,
to the import API of VictoriaMetrics (the Service victoria-metrics.monitoring.svc names the observability VM; its
firewall admits the k3s nodes; no credential). Nothing polls a registry: upstream and pending come from the run that
just happened. Standard library only (the image is plain Python); no file is written.

  homelab_renovate_report_timestamp_seconds                           when this push was made (after a successful run)
  homelab_renovate_repository_problems{repository, level}             warnings and errors Renovate recorded per repository
  homelab_renovate_repository_branches{repository, result}            branches per result (Renovate's BranchResult)
  homelab_renovate_component_info{component, class, risk, app,        one per component; value: the push time (the
                                  desired, latest}                    newest series of a component is the current one)
  homelab_renovate_component_state{component, state}                  0 or 1 per state of STATES
  homelab_renovate_component_update_released_timestamp_seconds{component}    the oldest release among its pending updates
  homelab_renovate_component_approval_released_timestamp_seconds{component}  the same, among those awaiting approval
  homelab_renovate_component_image{component, namespace, repository, version}  the image and tag Git deploys in k3s, where
                                                                      the pin is that tag (drift against kube-state-metrics)

Bounded: one series per component and state, versions only as labels of the info and image series, every label value
from a closed set or from our own inventory and pins, never from a pull request title or a package description.

It never fails the run: a report it cannot read or a push that is refused is printed and the script exits 0; the
missing push is what VersionMetricsStale (services/observability/alerts.yml) sees.

  versions.py [--components PATH] [--report PATH] [--url URL|off] [--print]
"""
import argparse
import calendar
import json
import re
import sys
import time
import urllib.request

COMPONENTS = "/opt/renovate/components.json"
REPORT = "/tmp/renovate/report.json"
IMPORT_URL = "http://victoria-metrics.monitoring.svc:8428/api/v1/import/prometheus"
STATES = ("update_available", "pr_open", "needs_approval", "blocked", "security")
# Renovate 45.14.1's BranchResult (lib/workers/types.ts); anything else is counted as "other".
RESULTS = ("already-existed", "automerged", "done", "error", "needs-approval", "needs-pr-approval", "not-scheduled",
           "no-work", "pending", "pr-created", "pr-edited", "pr-limit-reached", "commit-per-run-limit-reached",
           "commit-hourly-limit-reached", "branch-limit-reached", "rebase", "update-not-scheduled",
           "minimum-group-size-not-met", "other")
# An update that has a branch but no pull request, for a reason other than the operator's approval.
BLOCKED = {"error", "needs-pr-approval", "not-scheduled", "pending", "pr-limit-reached", "commit-per-run-limit-reached",
           "commit-hourly-limit-reached", "branch-limit-reached", "update-not-scheduled", "minimum-group-size-not-met"}
LEVELS = {40: "warn", 50: "error", 60: "fatal"}
RANK = {"major": 0, "minor": 1, "patch": 2, "digest": 3}
NOT_REPORTED = "not reported"


def label_value(text):
    """A version as a label: a digest cut to sha256 and 12 hex digits, anything outside a version's characters
    replaced, at most 64 characters."""
    text = re.sub(r"(sha256:[0-9a-f]{12})[0-9a-f]*", r"\1", str(text))
    return re.sub(r"[^0-9A-Za-z._+:@/ -]", "_", text)[:64]


def version_of(pin):
    """The pin as a version label: the tag without its digest, or the short digest where there is no tag."""
    tag = str(pin).split("@sha256:", 1)[0]
    return label_value(tag if tag and not tag.startswith("sha256:") else pin)


def dropped(rules, package_file, dep, update):
    """renovate.json's rules that switch some updates off (Renovate applies them after the report records its lookups;
    the same as scripts/renovate-coverage.py)."""
    name = dep.get("packageName", dep.get("depName"))
    return any(update.get("updateType") in rule["matchUpdateTypes"]
               and package_file in rule.get("matchFileNames", [package_file])
               and name in rule.get("matchPackageNames", [name]) for rule in rules)


def matches(pattern, name):
    """fnmatch's case-sensitive glob, without importing fnmatch's cache (a component's files: exact names or *)."""
    regex = "".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in pattern)
    return re.fullmatch(regex, name) is not None


def deps_of(report, repository, rules):
    """The report's dependencies of one repository: (file, dep, its updates after renovate.json's rules)."""
    found = []
    for files in report["repositories"].get(repository, {}).get("packageFiles", {}).values():
        for package_file in files:
            for dep in package_file.get("deps", []):
                updates = [u for u in dep.get("updates", []) if u.get("newValue") and u.get("updateType") not in ("pin", "pinDigest")
                           and not dropped(rules, package_file["packageFile"], dep, u)]
                found.append((package_file["packageFile"], dep, updates))
    return found


def owned(component, path, name):
    return name in component["deps"] and any(matches(f, path) for f in component["files"])


def classify(component, entries):
    """The class as scripts/renovate-coverage.py derives it, from this run's report instead of the snapshot (a fresh
    report has no "snapshot older than pin"): a dependency the run did not extract is missing coverage."""
    if component["deps"] and not entries:
        return "missing coverage"
    skips = {dep.get("skipReason") or "" for _, dep, _ in entries} - {""}
    active = [e for e in entries if not e[1].get("skipReason")]
    if active and skips <= {"disabled"}:
        if any(updates for _, _, updates in active):
            return "pending update"
        return "tracked with a constraint" if component["constraint"] else "automatically tracked"
    if "github-token-required" in skips:
        return "missing coverage"
    return component["class"] or "unknown"


def latest_of(entries):
    """The newest version Renovate proposes (a major before a minor before a patch), else the version it found
    current; "not reported" when it looked nothing up."""
    active = [e for e in entries if not e[1].get("skipReason")]
    updates = sorted(((RANK.get(u.get("updateType"), 4), dep.get("depName") or "", u) for _, dep, ups in active for u in ups),
                     key=lambda item: item[:2])
    if updates:
        update = updates[0][2]
        value = str(update["newValue"]).removeprefix("==")
        if update.get("updateType") == "digest" and update.get("newDigest"):
            value = f"{value}@{update['newDigest']}"
        return label_value(value)
    if active:
        return version_of(str(active[0][1].get("currentValue") or "").removeprefix("=="))
    return NOT_REPORTED


def released(updates):
    stamps = [u["releaseTimestamp"] for u in updates if u.get("releaseTimestamp")]
    if not stamps:
        return None
    oldest = min(stamps)
    try:
        return float(calendar.timegm(time.strptime(oldest[:19], "%Y-%m-%dT%H:%M:%S")))
    except ValueError:
        return None


def series(inventory, report, now):
    """[(name, labels, value)] for one report."""
    out = [("homelab_renovate_report_timestamp_seconds", {}, now)]
    for repository, data in sorted(report["repositories"].items()):
        repository = label_value(repository)
        levels = {name: 0 for name in LEVELS.values()}
        for problem in data.get("problems", []):
            level = LEVELS.get(problem.get("level"))
            if level:
                levels[level] += 1
        out += [("homelab_renovate_repository_problems", {"repository": repository, "level": level}, count)
                for level, count in levels.items()]
        results = {name: 0 for name in RESULTS}
        for branch in data.get("branches", []):
            result = branch.get("result")
            results[result if result in results else "other"] += 1
        out += [("homelab_renovate_repository_branches", {"repository": repository, "result": result}, count)
                for result, count in results.items()]
    if inventory["repository"] not in report["repositories"]:
        return out
    deps = deps_of(report, inventory["repository"], inventory["rules"])
    branches = report["repositories"][inventory["repository"]].get("branches", [])
    for component in inventory["components"]:
        entries = [e for e in deps if owned(component, e[0], e[1].get("depName"))]
        pending = [u for _, dep, updates in entries if not dep.get("skipReason") for u in updates]
        mine = [(branch, upgrade) for branch in branches for upgrade in branch.get("upgrades", [])
                if owned(component, upgrade.get("packageFile") or "", upgrade.get("depName"))]
        awaiting = [u for branch, upgrade in mine if branch.get("result") == "needs-approval"
                    for u in pending if u.get("newValue") == upgrade.get("newValue")]
        state = {"update_available": bool(pending),
                 "pr_open": any(branch.get("prNo") for branch, _ in mine),
                 "needs_approval": any(branch.get("result") == "needs-approval" for branch, _ in mine),
                 "blocked": any(branch.get("result") in BLOCKED and not branch.get("prNo") for branch, _ in mine),
                 "security": any(u.get("isVulnerabilityAlert") for u in pending)}
        name = component["id"]
        out.append(("homelab_renovate_component_info",
                    {"component": name, "class": classify(component, entries), "risk": component["risk"],
                     "app": component["app"] or "none", "desired": version_of(component["desired"]),
                     "latest": latest_of(entries)}, now))
        out += [("homelab_renovate_component_state", {"component": name, "state": s}, int(state[s])) for s in STATES]
        for metric, updates in (("homelab_renovate_component_update_released_timestamp_seconds", pending),
                                ("homelab_renovate_component_approval_released_timestamp_seconds", awaiting)):
            stamp = released(updates)
            if stamp is not None:
                out.append((metric, {"component": name}, stamp))
        if component.get("image"):
            image = component["image"]
            out.append(("homelab_renovate_component_image", {"component": name, "namespace": image["namespace"],
                                                              "repository": image["repository"],
                                                              "version": version_of(component["desired"])}, 1))
    return out


def text(samples):
    lines = []
    for name, labels, value in samples:
        inner = ",".join(f'{key}="{value}"' for key, value in sorted(labels.items()))
        number = format(value, ".15g")  # a timestamp keeps its seconds
        lines.append(f"{name}{{{inner}}} {number}" if inner else f"{name} {number}")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--components", default=COMPONENTS)
    parser.add_argument("--report", default=REPORT)
    parser.add_argument("--url", default=IMPORT_URL, help="the import API, or off to print only")
    parser.add_argument("--print", action="store_true", help="print the series")
    args = parser.parse_args()
    try:
        with open(args.components, encoding="utf-8") as handle:
            inventory = json.load(handle)
        with open(args.report, encoding="utf-8") as handle:
            report = json.load(handle)
        samples = series(inventory, report, time.time())
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"msg": "versions: report not converted, nothing pushed", "error": type(error).__name__,
                          "detail": str(error)[:200]}))
        return 0
    body = text(samples)
    if args.print:
        sys.stdout.write(body)
    if args.url != "off":
        try:
            request = urllib.request.Request(args.url, data=body.encode(), method="POST", headers={"Content-Type": "text/plain"})
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - the configured import API
                if not 200 <= response.status < 300:
                    raise OSError(f"HTTP {response.status}")
        except OSError as error:
            print(json.dumps({"msg": "versions: push refused", "error": str(error)[:200]}))
            return 0
    print(json.dumps({"msg": "versions: pushed" if args.url != "off" else "versions: converted", "series": len(samples),
                      "components": sum(1 for name, _, _ in samples if name == "homelab_renovate_component_info")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
