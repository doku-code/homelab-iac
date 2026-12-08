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
stale (`make docs-maps-check`, tests/renovate-coverage.py) as soon as a pin moves. The extraction snapshot records the
commit it was taken at and, per file it vouches for, a hash of the lines that can hold a version (VERSION_LINE):
tests/renovate-coverage.py fails when one of them changed since, or a manifest naming an image or chart appeared.

  make renovate-coverage-refresh RENOVATE_PRESET=… [RENOVATE_DASHBOARD=…] [RENOVATE_LIVE=…]   all of the below
  renovate-coverage.py --dry-run PRESET.json --as-of WHEN       run Renovate (lookup only) and take its report
  renovate-coverage.py --extraction REPORT.json --as-of WHEN    a Renovate --report-type=file report of this tree
  renovate-coverage.py --dashboard ISSUE.md --as-of WHEN        the Dependency Dashboard issue's body
  renovate-coverage.py --live IMAGES.tsv --as-of WHEN           namespace, image, image ID per container (read by the
                                                                lead from the cluster; this script never reads it)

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
import hashlib
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = "services/renovate/coverage.yaml"
FACTS = "services/renovate/coverage-facts.json"
CLASSES = ("automatically tracked", "tracked with a constraint", "pending update", "intentionally pinned",
           "not supported by Renovate", "missing coverage", "unknown", "snapshot older than pin")
REFRESH = "`make renovate-coverage-refresh`"
# The files of the managers that read images and charts: renovate.json's kubernetes and argocd patterns, and the
# helm-values manager's default (Renovate 45.14.1, lib/modules/manager/helm-values).
HELM_VALUES_DEFAULT = "/(^|/)values\\.ya?ml$/"
IMAGE_OR_CHART = re.compile(r"^\s*(?:-\s*)?(?:image|chart):", re.M)
# A line that can hold what Renovate reads: something shaped like a version, a digest, an annotation, or a key that
# names an image, chart or action. The snapshot keeps a hash of these lines per file; any other line may change freely.
VERSION_LINE = re.compile(r"\d+\.\d+|sha256:|renovate:|^\s*(?:-\s*)?(?:image|chart|repository|tag|targetRevision|version"
                          r"|uses|name)\s*:|^\s*FROM\s|:=")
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


def snapshot_value(entry):
    """The version the extraction saw, as the tree writes it (a pip requirement's `==` dropped)."""
    return str(entry["currentValue"] or "").removeprefix("==")


def snapshot_older(row, extracted):
    """The values the extraction saw for the row's pin when none of them is the pin in the tree (the pin moved after
    the snapshot), else []."""
    active = [e for e in entries_of(row, extracted) if not e["skip"]]
    if not active:
        return []
    values = sorted({snapshot_value(e) for e in active})
    return [] if pin_of(row)[1] in values else values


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
        older = snapshot_older(row, extracted)
        if older:
            # What the snapshot proposed may be the pin now: no class is derived from it until it is refreshed.
            return "snapshot older than pin", f"the extraction saw {', '.join(older)}; refresh it ({REFRESH})"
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
    extraction, live = facts["extraction"], facts["live"]
    omitted = live.get("omitted", [])
    head = (f"{len(rows)} components: {summary}. Extraction: {extraction['source']}, {extraction['as_of']}, tree "
            f"{extraction.get('commit', 'not recorded')[:12]}. Dashboard: {facts['dashboard']['as_of']}. Live: {live['as_of']}"
            + (f"; {len(omitted)} containers without a namespace in that list are left out (to be read again): "
               + ", ".join(f"`{o.split('@')[0].removeprefix('sha256:')[:40]}`" for o in omitted) if omitted else "")
            + ".\n\n")
    headers = ["Component", "Runs on", "Pinned at", "Pinned", "Live", "Extracted by (manager / datasource)",
               "On the dashboard", "Class", "Reason"]
    table = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    table += ["| " + " | ".join(cell(value) for value in row) + " |" for row in lines]
    return head + "\n".join(table)


def tracked_files():
    run = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT, check=True, capture_output=True)
    return sorted(name for name in run.stdout.decode().split("\0") if name and (ROOT / name).is_file())


def manifest_files(files):
    """The tracked files the kubernetes, argocd and helm-values managers would read that name an image or a chart."""
    config = json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))
    patterns = config["kubernetes"]["managerFilePatterns"] + config["argocd"]["managerFilePatterns"] + [HELM_VALUES_DEFAULT]
    regexes = [re.compile(p.strip("/")) for p in patterns]
    return [f for f in files if any(r.search(f) for r in regexes)
            and IMAGE_OR_CHART.search((ROOT / f).read_text(encoding="utf-8", errors="replace"))]


def fingerprint(path):
    lines = [line for line in (ROOT / path).read_text(encoding="utf-8", errors="replace").splitlines() if VERSION_LINE.search(line)]
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:16]


def snapshot_files(deps, files):
    """What the extraction snapshot vouches for: every file it extracted from, and every manifest naming an image or a
    chart (extracted or not)."""
    return sorted({d["file"] for d in deps} | set(manifest_files(files)))


def commit_of_tree():
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, check=True,
                           capture_output=True, text=True).stdout.strip()
    return head + ("+local changes" if dirty else "")


def renovate_version():
    """The Renovate version the CronJob runs (services/renovate/cronjob.yaml)."""
    text = (ROOT / "services/renovate/cronjob.yaml").read_text(encoding="utf-8")
    return re.search(r"image: ghcr\.io/renovatebot/renovate:([0-9.]+)@", text)[1]


def inline_preset(config, preset):
    """renovate.json with the shared preset's content in place of `local>doku-platform/renovate-config#…`, which
    --platform=local cannot fetch: the preset's own extends and options, its rules before the repository's."""
    (ref,) = config["extends"]
    if not ref.startswith("local>doku-platform/renovate-config#"):
        raise SystemExit(f"renovate.json extends {ref}: give the preset it names")
    preset = {k: v for k, v in preset.items() if k not in ("$schema", "description")}
    merged = {"extends": preset.pop("extends"), **{k: v for k, v in preset.items() if k != "packageRules"}}
    merged.update({k: v for k, v in config.items() if k not in ("extends", "$schema", "packageRules")})
    merged["packageRules"] = preset.get("packageRules", []) + config["packageRules"]
    return ref, merged


def dry_run(preset_path, report, renovate):
    """A lookup-only Renovate run (--platform=local) on a copy of the tracked files, with the preset inlined. No
    token is passed: only PATH and HOME reach Renovate, which reads public registries only."""
    with tempfile.TemporaryDirectory(prefix="renovate-coverage-") as work:
        for name in tracked_files():
            source = ROOT / name
            if source.is_symlink():
                continue
            (Path(work) / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, Path(work) / name)
        config = json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))
        ref, merged = inline_preset(config, json.loads(Path(preset_path).read_text(encoding="utf-8")))
        (Path(work) / "renovate.json").write_text(json.dumps(merged, indent=2), encoding="utf-8")
        command = shlex.split(renovate or f"npx --yes --package renovate@{renovate_version()} renovate")
        env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ} | {"LOG_LEVEL": "warn"}
        subprocess.run(command + ["--platform=local", "--dry-run=lookup", "--onboarding=false", "--report-type=file",
                                  f"--report-path={Path(report).resolve()}"], cwd=work, env=env, check=True)
    return ref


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


def from_live(path, omit_unnamespaced=False):
    """namespace, image, image ID (repository@digest) per container: the repository and the tag or digest that runs.
    A line without a namespace is refused (an image cannot be told from the same image of another component): the
    input is read again. With omit_unnamespaced, such lines are left out and returned, to be shown as left out."""
    images, unnamespaced = [], []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        namespace, image, image_id = (line.split("\t") + ["", ""])[:3]
        if not namespace.strip():
            unnamespaced.append(image_id or image)
            continue
        repository, _, digest = image_id.partition("@")
        tag = image.rsplit(":", 1)[1] if not image.startswith("sha256:") and ":" in image.rsplit("/", 1)[-1] else ""
        entry = {"namespace": namespace, "repository": repository or image.rsplit(":", 1)[0],
                 "version": tag or digest[:19]}
        if entry not in images:
            images.append(entry)
    if unnamespaced and not omit_unnamespaced:
        raise SystemExit(f"{path}: {len(unnamespaced)} container(s) without a namespace: read the list again "
                         "(namespace, image, image ID of every container, init containers included):\n  "
                         + "\n  ".join(unnamespaced))
    return sorted(images, key=lambda i: (i["repository"], i["version"], i["namespace"])), sorted(set(unnamespaced))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", metavar="PRESET_JSON",
                        help="run Renovate (lookup only) on a copy of the tracked files, the shared preset's default.json "
                             "at the tag renovate.json extends inlined, and take its report as the extraction")
    parser.add_argument("--renovate", help="the Renovate command for --dry-run (default: npx renovate@<cronjob.yaml's version>)")
    parser.add_argument("--extraction", metavar="REPORT_JSON", help="an existing --report-type=file report of this tree")
    parser.add_argument("--dashboard")
    parser.add_argument("--live")
    parser.add_argument("--live-omit-unnamespaced", action="store_true",
                        help="leave out the containers without a namespace, listed as left out, instead of refusing")
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--source", default="")
    args = parser.parse_args()
    facts = load_facts() if (ROOT / FACTS).exists() else {
        "extraction": {"as_of": "", "source": "", "deps": []}, "dashboard": {"as_of": "", "deps": []},
        "live": {"as_of": "", "images": []}}
    deps, source = None, args.source
    if args.dry_run:
        with tempfile.TemporaryDirectory(prefix="renovate-coverage-report-") as work:
            report = str(Path(work) / "report.json")
            ref = dry_run(args.dry_run, report, args.renovate)
            deps = from_report(report)
        version = renovate_version()
        if args.renovate:  # the version the given command reports, never its path
            version = subprocess.run(shlex.split(args.renovate) + ["--version"], check=True, capture_output=True,
                                     text=True).stdout.strip().splitlines()[-1]
        source = source or (f"local dry run of Renovate {version} (platform local, lookup only, "
                            f"{ref.split('>', 1)[1]} inlined, no token)")
    elif args.extraction:
        deps = from_report(args.extraction)
    if deps is not None:
        files = tracked_files()
        facts["extraction"] = {"as_of": args.as_of, "source": source or "Renovate report", "commit": commit_of_tree(),
                               "deps": deps, "fingerprints": {f: fingerprint(f) for f in snapshot_files(deps, files)}}
    if args.dashboard:
        facts["dashboard"] = {"as_of": args.as_of, "deps": from_dashboard(args.dashboard)}
    if args.live:
        images, omitted = from_live(args.live, args.live_omit_unnamespaced)
        facts["live"] = {"as_of": args.as_of, "images": images, "omitted": omitted}
    if deps is None and not (args.dashboard or args.live):
        sys.exit("nothing to refresh: give --dry-run, --extraction, --dashboard or --live (the table: make docs-maps)")
    write_facts(facts)
    print(f"{FACTS}: extraction {len(facts['extraction']['deps'])}, dashboard {len(facts['dashboard']['deps'])}, "
          f"live {len(facts['live']['images'])}; run make docs-maps")


if __name__ == "__main__":
    main()
