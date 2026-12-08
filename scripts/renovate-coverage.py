#!/usr/bin/env python3
"""The dependency coverage inventory (TASK-130): for every deployed component, where its version is pinned, the
version that runs, what Renovate extracts, and a class. The table is not typed: it is the block `renovate-coverage`
of services/renovate/README.md, written by `make docs-maps` (scripts/docs-maps.py calls `view` below) from

  services/renovate/coverage.yaml        the components: owning file, a pattern that finds the pin, the depName
                                         Renovate reads, the live images, and a reason where one is needed
  services/renovate/coverage-facts.json  three snapshots, each refreshed from its source by this script, never by
                                         hand: what Renovate extracts (a local dry run's report), the Dependency
                                         Dashboard's "Detected Dependencies", the images running in k3s

The file and line of each pin, and the pinned version, are read from the repository at the commit, so the table is
stale (`make docs-maps-check`, tests/renovate-coverage.py) as soon as a pin moves.

  renovate-coverage.py --extraction REPORT.json [--as-of WHEN] [--source TEXT]   a Renovate --report-type=file report
  renovate-coverage.py --dashboard ISSUE.md [--as-of WHEN]                       the Dependency Dashboard issue's body
  renovate-coverage.py --live IMAGES.tsv [--as-of WHEN]                          namespace, image, image ID per container

The class of a component is derived, not chosen, wherever Renovate's extraction decides it:
  automatically tracked      extracted, looked up, nothing pending
  pending update             extracted, an update is proposed (the versions are in the reason)
  tracked with a constraint  extracted and looked up, and moved under a condition (the reason says which)
  missing coverage           extracted but skipped for a reason we can fix (no github.com token), or not extracted
                             and Renovate could read it (the reason says why it is not closed)
and chosen, with a reason, only where Renovate does not read the pin: intentionally pinned, not supported by
Renovate, missing coverage, unknown.
"""
import argparse
import fnmatch
import json
import posixpath
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = "services/renovate/coverage.yaml"
FACTS = "services/renovate/coverage-facts.json"
CLASSES = ("automatically tracked", "tracked with a constraint", "pending update", "intentionally pinned",
           "not supported by Renovate", "missing coverage", "unknown")
CHOSEN = ("intentionally pinned", "not supported by Renovate", "missing coverage", "unknown")
TOKEN = ("no github.com token in the live run: Renovate skips every GitHub releases lookup (`GITHUB_COM_TOKEN` at "
         "`/renovate`, [Token](#token))")
# What the extraction snapshot leaves out: structure, not versions.
NOISE_DATASOURCES = {"kubernetes-api", "deb"}
NOISE_DEP_TYPES = {"provider", "required_version"}


def load_rows():
    return yaml.safe_load((ROOT / DATA).read_text(encoding="utf-8"))["components"]


def load_facts():
    return json.loads((ROOT / FACTS).read_text(encoding="utf-8"))


def write_facts(facts):
    (ROOT / FACTS).write_text(json.dumps(facts, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def pin_of(row):
    """(line, version) of the row's pin: its pattern matches in its file, every match the same version (the line is
    the first one's)."""
    text = (ROOT / row["file"]).read_text(encoding="utf-8")
    matches = list(re.finditer(row["pin"], text, re.M))
    if not matches or len({m["version"] for m in matches}) != 1:
        raise SystemExit(f"{DATA}: {row['component']}: the pin pattern finds {[m['version'] for m in matches]} in {row['file']}")
    return text.count("\n", 0, matches[0].start("version")) + 1, matches[0]["version"]


def deps_of(row):
    dep = row.get("dep")
    return [] if dep is None else [dep] if isinstance(dep, str) else list(dep)


def entries_of(row, extracted):
    files = [row["file"]] + row.get("covers", [])
    return [e for e in extracted if e["depName"] in deps_of(row) and any(fnmatch.fnmatchcase(e["file"], f) for f in files)]


def classify(row, extracted):
    """The row's class and reason."""
    entries = entries_of(row, extracted)
    if deps_of(row) and not entries:
        raise SystemExit(f"{DATA}: {row['component']}: {deps_of(row)} is not in the extraction snapshot of {row['file']}")
    skips = {e["skip"] for e in entries if e["skip"]}
    # Looked up by one manager is tracked, whatever another manager switched off for the same pin does.
    active = [e for e in entries if not e["skip"]]
    if active and skips <= {"disabled"}:
        if row.get("class"):
            raise SystemExit(f"{DATA}: {row['component']}: extracted and looked up, its class is derived, not chosen")
        updates = sorted({u for e in active for u in e["updates"]})
        if updates:
            reason = (row["constraint"] + "; " if row.get("constraint") else "") + "proposed: " + ", ".join(updates)
            return "pending update", reason
        if row.get("constraint"):
            return "tracked with a constraint", row["constraint"]
        return "automatically tracked", row.get("reason", "")
    if "github-token-required" in skips:
        return "missing coverage", TOKEN + (". " + row["reason"] if row.get("reason") else "")
    if row.get("class") not in CHOSEN or not row.get("reason"):
        raise SystemExit(f"{DATA}: {row['component']}: not looked up by Renovate ({sorted(skips) or 'not extracted'}): "
                         f"needs a class among {CHOSEN} and a reason")
    return row["class"], row["reason"]


def live_of(row, live):
    found = []
    for repository in row.get("live", []):
        for image in live:
            running = f"{repository.rsplit('/', 1)[-1]} {image['version']}"
            if row.get("namespace") and image["namespace"] != row["namespace"]:
                continue  # the same image elsewhere is another component's
            if image["repository"] == repository and running not in found:
                found.append(running)
    return ", ".join(found)


def dashboard_of(row, dashboard):
    if not deps_of(row):
        return "—"
    files = [row["file"]] + row.get("covers", [])
    listed = [d for d in dashboard if d["depName"] in deps_of(row) and any(fnmatch.fnmatchcase(d["file"], f) for f in files)]
    return "listed" if listed else "not listed"


def cell(value):
    return re.sub(r"\s+", " ", str(value if value is not None else "")).replace("|", "\\|").strip()


def view(page):
    """The block of the page (scripts/docs-maps.py): the summary, then one row per component."""
    rows, facts = load_rows(), load_facts()
    extracted = facts["extraction"]["deps"]
    lines, counts = [], {name: 0 for name in CLASSES}
    for row in rows:
        line, version = pin_of(row)
        kind, reason = classify(row, extracted)
        counts[kind] += 1
        managers = sorted({f"{e['manager']} / {e['datasource'] or '—'}" + (f" ({e['skip']})" if e["skip"] else "")
                           for e in entries_of(row, extracted)})
        target = posixpath.relpath(row["file"], posixpath.dirname(page))
        lines.append([row["component"], row["runs"], f"[{row['file']}:{line}]({target}#L{line})", f"`{version}`",
                      live_of(row, facts["live"]["images"]), "; ".join(managers) or "none",
                      dashboard_of(row, facts["dashboard"]["deps"]), kind, reason])
    summary = ", ".join(f"{name} {count}" for name, count in counts.items() if count)
    head = (f"{len(rows)} components: {summary}. Extraction: {facts['extraction']['source']}, {facts['extraction']['as_of']}. "
            f"Dashboard: {facts['dashboard']['as_of']}. Live: {facts['live']['as_of']}.\n\n")
    headers = ["Component", "Runs on", "Pinned at", "Pinned", "Live", "Extracted by (manager / datasource)",
               "On the dashboard", "Class", "Reason"]
    table = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    table += ["| " + " | ".join(cell(value) for value in row) + " |" for row in lines]
    return head + "\n".join(table)


UPDATE_RULE_KEYS = {"description", "matchFileNames", "matchPackageNames", "matchUpdateTypes", "enabled"}


def update_rules():
    """The rules of renovate.json that switch off some updates of a dependency (matchUpdateTypes, enabled: false).
    Renovate applies them after the report records its lookups (45.14.1, workers/repository/updates/flatten.js), so
    the report still lists those updates: they are dropped here. Only exact file and package names are understood;
    tests/renovate-coverage.py refuses any other key in such a rule."""
    config = json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))
    return [r for r in config["packageRules"] if r.get("matchUpdateTypes") and r.get("enabled") is False]


def dropped(rules, package_file, dep, update):
    return any(update.get("updateType") in rule["matchUpdateTypes"]
               and package_file in rule.get("matchFileNames", [package_file])
               and dep.get("packageName", dep.get("depName")) in rule.get("matchPackageNames", [dep.get("packageName", dep.get("depName"))])
               for rule in rules)


def from_report(path):
    """The dependencies of a Renovate --report-type=file report, without structure (API versions, OS packages), and
    without the updates renovate.json switches off."""
    report = json.loads(Path(path).read_text(encoding="utf-8"))
    rules = update_rules()
    deps = []
    for repository in report["repositories"].values():
        for manager, files in repository["packageFiles"].items():
            for package_file in files:
                for dep in package_file["deps"]:
                    if (dep.get("datasource") in NOISE_DATASOURCES or dep.get("depType") in NOISE_DEP_TYPES
                            or dep.get("skipReason") == "local"
                            or (dep.get("skipReason") == "invalid-value" and manager == "argocd")):
                        continue
                    deps.append({"manager": manager, "file": package_file["packageFile"], "depName": dep.get("depName"),
                                 "datasource": dep.get("datasource") or "", "currentValue": dep.get("currentValue"),
                                 "skip": dep.get("skipReason") or "",
                                 "updates": sorted({f"{u['newValue']} ({u['updateType']})" for u in dep.get("updates", [])
                                                    if u.get("newValue") and u.get("updateType") not in ("pin", "pinDigest")
                                                    and not dropped(rules, package_file["packageFile"], dep, u)})})
    return sorted(deps, key=lambda d: (d["file"], d["manager"], d["depName"] or "", str(d["currentValue"])))


def from_dashboard(path):
    """`Detected Dependencies` of the Dependency Dashboard issue: manager, file, depName, version."""
    deps, manager, package_file, depth = [], None, None, 0
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        summary = re.match(r"<details><summary>(\S+) \(\d+\)</summary>", line)
        if summary:
            depth += 1
            if depth == 1:
                manager = summary[1]
            else:
                package_file = summary[1]
            continue
        if line.startswith("</details>"):
            depth -= 1
            continue
        dep = re.match(r" - `([^`]+?) (unknown version|[^`\s]+)`", line)
        if dep and depth == 2:
            deps.append({"manager": manager, "file": package_file, "depName": dep[1], "currentValue": dep[2]})
    return deps


def from_live(path):
    """namespace, image, image ID (repository@digest) per container: the repository and the tag or digest that runs."""
    images = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        namespace, image, image_id = (line.split("\t") + ["", ""])[:3]
        repository, _, digest = image_id.partition("@")
        tag = image.rsplit(":", 1)[1] if not image.startswith("sha256:") and ":" in image.rsplit("/", 1)[-1] else ""
        entry = {"namespace": namespace, "repository": repository or image.rsplit(":", 1)[0],
                 "version": tag or digest[:19]}
        if entry not in images:
            images.append(entry)
    return sorted(images, key=lambda i: (i["repository"], i["version"], i["namespace"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--extraction")
    parser.add_argument("--dashboard")
    parser.add_argument("--live")
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--source", default="")
    args = parser.parse_args()
    facts = load_facts() if (ROOT / FACTS).exists() else {
        "extraction": {"as_of": "", "source": "", "deps": []}, "dashboard": {"as_of": "", "deps": []},
        "live": {"as_of": "", "images": []}}
    if args.extraction:
        facts["extraction"] = {"as_of": args.as_of, "source": args.source or "Renovate report", "deps": from_report(args.extraction)}
    if args.dashboard:
        facts["dashboard"] = {"as_of": args.as_of, "deps": from_dashboard(args.dashboard)}
    if args.live:
        facts["live"] = {"as_of": args.as_of, "images": from_live(args.live)}
    if not (args.extraction or args.dashboard or args.live):
        sys.exit("nothing to refresh: give --extraction, --dashboard or --live (the table itself: make docs-maps)")
    write_facts(facts)
    print(f"{FACTS}: extraction {len(facts['extraction']['deps'])}, dashboard {len(facts['dashboard']['deps'])}, "
          f"live {len(facts['live']['images'])}; run make docs-maps")


if __name__ == "__main__":
    main()
