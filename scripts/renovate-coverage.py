#!/usr/bin/env python3
"""The dependency coverage inventory (TASK-130): for every deployed component, where its version is pinned, the
version that runs, what Renovate extracts, and a class. The table is not typed: it is the block `renovate-coverage`
of services/renovate/README.md, written by `make docs-maps` (scripts/docs-maps.py calls `view` below) from

  services/renovate/coverage.yaml        the components: owning file, a pattern that finds the pin, the depName
                                         Renovate reads, the live images, and a reason where one is needed
  services/renovate/coverage-facts.json  three snapshots, each refreshed from its source by this script, never by
                                         hand: what Renovate extracts (a dry run's report), the Dependency
                                         Dashboard's "Detected Dependencies", the images running in k3s

The file of each pin (linked, not its line) and the pinned version are read from the tree; nothing is read from git
history, so the table moves only with a pin, a row or a snapshot. The snapshots only inform the table: a row whose pin
moved after the extraction shows "snapshot older than pin". No check fails on the snapshots' age
(tests/renovate-coverage.py decides only what the tree says offline); the refresh prints how many of the files
Renovate reads changed since the snapshot it replaces, and stops on the gaps only snapshots show (snapshot_gaps).

  make renovate-coverage-refresh RENOVATE_PRESET=… [RENOVATE_DASHBOARD=…] [RENOVATE_LIVE=…]   all of the below
  renovate-coverage.py --dry-run PRESET.json --as-of WHEN       the CronJob's image (docker or podman run, see
                                                                container_command) on a copy of the tracked files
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
  snapshot older than pin    extracted, but the pin moved after the extraction: nothing is derived until a refresh
and chosen, with a reason, only where Renovate does not read the pin: intentionally pinned, not supported by
Renovate, missing coverage, unknown.
"""
import argparse
import fnmatch
import json
import os
import posixpath
import re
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
# The files a manager reads a pinned image, chart, action or module from, and what such a file contains: each needs a
# row in coverage.yaml (tests/renovate-coverage.py, offline). The patterns are renovate.json's for kubernetes and
# argocd, and Renovate 45.14.1's defaults for the others (lib/modules/manager/*/index.ts, defaultConfig).
MANAGED = [
    ("kubernetes", None, r"^\s*(?:-\s*)?(?:image|chart):"),
    ("argocd", None, r"^\s*(?:-\s*)?chart:|^\s*repoURL:"),
    ("helm-values", ["/(^|/)values\\.ya?ml$/"], r"^\s*(?:-\s*)?(?:image|repository):"),
    ("docker-compose", ["/(^|/)(?:docker-)?compose[^/]*\\.ya?ml$/"], r"^\s*image:"),
    ("dockerfile", ["/(^|/|\\.)([Dd]ocker|[Cc]ontainer)file$/", "/(^|/)([Dd]ocker|[Cc]ontainer)file[^/]*$/"], r"^\s*FROM\s"),
    ("forgejo workflows", ["/(^|/)(workflow-templates|\\.(?:github|gitea|forgejo)/(?:workflows|actions))/.+\\.ya?ml$/",
                           "/(^|/)action\\.ya?ml$/"], r"^\s*(?:-\s*)?uses:\s*\S+@"),
    # A module or provider from somewhere else; a local module (`../…`) has no version of its own.
    ("terraform", ["/\\.(?:tf|tofu)$/"], r"^\s*source\s*=\s*\"(?!\.\.?/)"),
    ("kustomize", ["/(^|/)kustomization\\.ya?ml$/"], r"^\s*helmCharts:|^\s*(?:-\s*)?newTag:"),
    # Read by no manager: an image written literally into a template of a role (a Compose file, a static pod) still
    # needs its row; one taken from a variable is pinned in the defaults or vars (the Ansible check of the test).
    ("no manager (Ansible template)", ["/^ansible/.+\\.ya?ml\\.j2$/"],
     r"^\s*(?:-\s*)?image:\s*[\"']?[^\s{\"'#]+[:@][^\s{]+(?:\s+#.*)?\s*$"),
]
# The preset's config:best-practices extends :ignoreModulesAndTests: Renovate reads nothing under these directories.
IGNORED = re.compile(r"(^|/)(node_modules|bower_components|vendor|examples|__tests__|test|tests|__fixtures__)/")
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
        # A row added after the snapshot (a new service): the next refresh shows what Renovate makes of it.
        return "snapshot older than pin", f"{', '.join(deps_of(row))} is not in the extraction snapshot yet; refresh it ({REFRESH})"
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
        _, version = pin_of(row)
        kind, reason = classify(row, extracted)
        counts[kind] += 1
        managers = sorted({f"{e['manager']} / {e['datasource'] or '—'}" + (f" ({e['skip']})" if e["skip"] else "")
                           for e in entries_of(row, extracted)})
        target = posixpath.relpath(row["file"], posixpath.dirname(page))
        lines.append([row["component"], row["runs"], f"[{row['file']}]({target})", f"`{version}`",
                      live_of(row, facts["live"]["images"]), "; ".join(managers) or "none",
                      dashboard_of(row, facts["dashboard"]["deps"]), kind, reason])
    summary = ", ".join(f"{name} {count}" for name, count in counts.items() if count)
    extraction, live = facts["extraction"], facts["live"]
    omitted = live.get("omitted", [])
    commit = extraction.get("commit", "")
    head = (f"{len(rows)} components: {summary}. Extraction: {extraction['source']}, {extraction['as_of']}, tree "
            f"{commit[:12] or 'not recorded'}. Dashboard: {facts['dashboard']['as_of']}. Live: {live['as_of']}"
            + (f"; {len(omitted)} containers without a namespace in that list are left out (to be read again): "
               + ", ".join(f"`{o.split('@')[0].removeprefix('sha256:')[:40]}`" for o in omitted) if omitted else "")
            + ".\n\n")
    headers = ["Component", "Runs on", "Pinned at", "Pinned", "Live", "Extracted by (manager / datasource)",
               "On the dashboard", "Class", "Reason"]
    table = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    table += ["| " + " | ".join(cell(value) for value in row) + " |" for row in lines]
    return head + "\n".join(table)


COMPONENTS = "services/renovate/components.json"


def slug(name):
    """A component's id in the version metrics (services/renovate/versions.py): its inventory name, lowercase, any other
    character a dash, at most 60 characters (tests/versions.py checks they stay unique)."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60].rstrip("-")


def gated():
    """The packages renovate.json holds for the operator's approval whatever the update type (the platform's base)."""
    config = json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))
    return sorted({name for rule in config["packageRules"] if rule.get("dependencyDashboardApproval") is True
                   and not rule.get("matchUpdateTypes") for name in rule.get("matchPackageNames", [])})


def image_of(row, version):
    """{namespace, repository, kind} where the pin is the tag of one image written literally in a k3s manifest (`image:
    REPOSITORY:TAG[@digest]`), so that the tag a container runs (kube-state-metrics' image_spec) compares with it;
    else None (a chart version, a binary, a host). kind: the manifest's kind of the object that holds the image, or
    "Helm values" for a values file; versions.py compares only long-running workloads (Deployment, StatefulSet,
    DaemonSet): a CronJob's completed pods keep their old tag."""
    namespace = row.get("namespace") or (re.fullmatch(r"k3s \(([a-z0-9-]+)\)", row["runs"]) or [None, None])[1]
    tag = version.split("@sha256:", 1)[0]
    if not namespace or not deps_of(row) or not row["file"].startswith("services/") or not tag or tag.startswith("sha256:"):
        return None
    text = (ROOT / row["file"]).read_text(encoding="utf-8")
    found = set(re.findall(r'^\s*(?:-\s*)?image:\s*"?([^\s"@]+):' + re.escape(tag) + r'(?:@sha256:[0-9a-f]{64})?"?\s*(?:#.*)?$', text, re.M))
    if len(found) != 1:
        return None
    repository = found.pop()
    kinds = {doc.get("kind", "Helm values") for doc in yaml.safe_load_all(text)
             if isinstance(doc, dict) and f"{repository}:{tag}" in json.dumps(doc)}
    if len(kinds) != 1:
        return None
    return {"namespace": namespace, "repository": repository, "kind": kinds.pop()}


def components():
    """services/renovate/components.json: what versions.py needs in the CronJob, where neither this tree nor PyYAML
    is: per component its id, files, dependencies, pin, chosen class, application, risk and image; renovate.json's
    update rules that the report does not apply."""
    risky, entries = set(gated()), []
    for row in load_rows():
        _, version = pin_of(row)
        entries.append({"id": slug(row["component"]), "component": row["component"], "files": [row["file"]] + row.get("covers", []),
                        "deps": deps_of(row), "desired": version, "class": row.get("class"),
                        "constraint": bool(row.get("constraint")), "app": row.get("app"),
                        "risk": "platform-base" if risky & set(deps_of(row)) else "ordinary", "image": image_of(row, version)})
    return {"repository": "Homelab/homelab-iac", "rules": update_rules(), "components": entries}


def components_text():
    return json.dumps(components(), indent=1, sort_keys=True) + "\n"


def tracked_files():
    """The files git tracks (never an untracked one), as they are on disk."""
    run = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True)
    return sorted(name for name in run.stdout.decode().split("\0") if name and (ROOT / name).is_file())


def managed_files(files):
    """{file: manager} for the files a manager reads that pin an image, chart, action or module (MANAGED)."""
    config = json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))
    found = {}
    for manager, patterns, content in MANAGED:
        regexes = [re.compile(p.strip("/")) for p in (patterns or config[manager]["managerFilePatterns"])]
        for name in files:
            if name not in found and not IGNORED.search(name) and any(r.search(name) for r in regexes) and \
                    re.search(content, (ROOT / name).read_text(encoding="utf-8", errors="replace"), re.M):
                found[name] = manager
    return found


def changed_since(commit, files):
    """How many of `files` differ between the snapshot's commit and the tree on disk; None when the commit is not in
    this checkout's history (a shallow clone)."""
    base = commit.split("+", 1)[0]
    run = subprocess.run(["git", "diff", "--name-only", base, "--", *files], cwd=ROOT, capture_output=True, text=True)
    return len(run.stdout.split()) if run.returncode == 0 else None


def commit_of_tree():
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, check=True,
                           capture_output=True, text=True).stdout.strip()
    return head + ("+local changes" if dirty else "")


def renovate_image():
    """The image the CronJob runs, by tag and digest (services/renovate/cronjob.yaml): (reference, version)."""
    text = (ROOT / "services/renovate/cronjob.yaml").read_text(encoding="utf-8")
    match = re.search(r"image: (ghcr\.io/renovatebot/renovate:([0-9.]+)@sha256:[0-9a-f]{64})\s*$", text, re.M)
    return match[1], match[2]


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


def container_command(engine, image, tree, out, uid, gid):
    """`docker run` (or podman) of the CronJob's image on a copy of the tracked tree: a read-only root, an empty HOME
    on a tmpfs, the tree read-only, one writable output directory, the caller's uid, no capability, no credential (no
    environment but these variables, no socket, no other mount), the default bridge network for the registries."""
    return [engine, "run", "--rm", "--read-only", "--user", f"{uid}:{gid}", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "--tmpfs", "/tmp:rw,nosuid,nodev,size=2g",
            "--env", "HOME=/tmp", "--env", "RENOVATE_BASE_DIR=/tmp/renovate", "--env", "LOG_LEVEL=warn",
            "--volume", f"{tree}:/work:ro", "--volume", f"{out}:/out:rw", "--workdir", "/work", image,
            # Flags only: the image's entrypoint hands them to renovate, as for the CronJob (no command, no args).
            "--platform=local", "--dry-run=lookup", "--onboarding=false", "--report-type=file",
            "--report-path=/out/report.json"]


def dry_run(preset_path, engine):
    """A lookup-only Renovate run (--platform=local) of the CronJob's own image on a copy of the tracked files, the
    preset inlined. Returns (deps, preset ref, image)."""
    image, _ = renovate_image()
    with tempfile.TemporaryDirectory(prefix="renovate-coverage-") as work:
        tree, out = Path(work) / "tree", Path(work) / "out"
        out.mkdir()
        for name in tracked_files():
            source = ROOT / name
            if source.is_symlink():
                continue
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, tree / name)
        config = json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))
        ref, merged = inline_preset(config, json.loads(Path(preset_path).read_text(encoding="utf-8")))
        (tree / "renovate.json").write_text(json.dumps(merged, indent=2), encoding="utf-8")
        # The engine runs as the caller (rootless podman needs its HOME); the container gets only the --env above.
        subprocess.run(container_command(engine, image, tree, out, os.getuid(), os.getgid()), check=True)
        return from_report(out / "report.json"), ref, image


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
                        help="run the CronJob's Renovate image (lookup only) on a copy of the tracked files, the shared "
                             "preset's default.json at the tag renovate.json extends inlined; its report is the extraction")
    parser.add_argument("--engine", default="docker", help="the container engine for --dry-run: docker (default) or podman")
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
    previous = facts["extraction"].get("commit", "")
    if args.dry_run:
        deps, ref, image = dry_run(args.dry_run, args.engine)
        version, digest = image.split(":", 1)[1].split("@")
        source = source or (f"dry run of Renovate {version} (the CronJob's image, {digest[:19]}; platform local, lookup "
                            f"only, {ref.split('>', 1)[1]} inlined, no token)")
    elif args.extraction:
        deps = from_report(args.extraction)
    if deps is not None:
        facts["extraction"] = {"as_of": args.as_of, "source": source or "Renovate report", "commit": commit_of_tree(),
                               "deps": deps}
    if args.dashboard:
        facts["dashboard"] = {"as_of": args.as_of, "deps": from_dashboard(args.dashboard)}
    if args.live:
        images, omitted = from_live(args.live, args.live_omit_unnamespaced)
        facts["live"] = {"as_of": args.as_of, "images": images, "omitted": omitted}
    if deps is None and not (args.dashboard or args.live):
        sys.exit("nothing to refresh: give --dry-run, --extraction, --dashboard or --live (the table: make docs-maps)")
    if deps is not None and previous:
        # How old the replaced snapshot was: printed here only, never in the committed table (it would move with
        # every unrelated change, and with a rewritten history).
        read = sorted({d["file"] for d in deps} | set(managed_files(tracked_files())))
        changed = changed_since(previous.split("+")[0], read)
        print(f"previous extraction {previous[:12]}: " + ("not in this checkout's history" if changed is None else
              f"{changed} of the {len(read)} files Renovate reads changed since"))
    write_facts(facts)
    print(f"{FACTS}: extraction {len(facts['extraction']['deps'])}, dashboard {len(facts['dashboard']['deps'])}, "
          f"live {len(facts['live']['images'])}; run make docs-maps")
    gaps = snapshot_gaps(facts, load_rows(), fresh_extraction=deps is not None)
    if gaps:
        sys.exit(f"{len(gaps)} gap(s) in {DATA}: add the entries, then make docs-maps\n  " + "\n  ".join(gaps))


def snapshot_gaps(facts, rows, fresh_extraction=True):
    """What the refreshed snapshots show that no entry answers for: an extracted dependency (in a file that is still
    tracked) or a running image; and, after a fresh extraction, an entry's dependency that Renovate does not extract
    from the entry's files (a misspelt `dep:`, a pin Renovate stopped reading). Checked here, at the refresh, never in
    CI: the snapshots' age decides nothing there."""
    tracked = set(tracked_files())
    gaps = []
    if fresh_extraction:
        for row in rows:
            found = {e["depName"] for e in entries_of(row, facts["extraction"]["deps"])}
            gaps += [f"{row['component']}: {dep} is not extracted from {row['file']}"
                     + (f" or {', '.join(row['covers'])}" if row.get("covers") else "") + " (dep: misspelt, or not read)"
                     for dep in deps_of(row) if dep not in found]
    for dep in facts["extraction"]["deps"]:
        owners = [r for r in rows if any(fnmatch.fnmatchcase(dep["file"], f) for f in [r["file"]] + r.get("covers", []))]
        if dep["file"] in tracked and not any(dep["depName"] in deps_of(r) for r in owners):
            gaps.append(f"{dep['file']}: {dep['depName']} is extracted and no entry answers for it")
    claimed = {repository for r in rows for repository in r.get("live", [])}
    gaps += [f"{image['namespace']}: {image['repository']} runs and no entry claims it (live)"
             for image in facts["live"]["images"] if image["repository"] not in claimed]
    return gaps


if __name__ == "__main__":
    main()
