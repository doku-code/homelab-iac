#!/usr/bin/env python3
"""The dependency coverage inventory (TASK-130): the table of services/renovate/README.md is what
scripts/renovate-coverage.py writes from services/renovate/coverage.yaml and coverage-facts.json (stale output
fails), and nothing deployed is left out of it silently.

Checked against the current tree (a new file or pin fails at once):
- every Argo CD application has an entry, or is listed as deploying no version of its own;
- every version or image pin of the Ansible defaults and vars has an entry whose pattern finds that very line;
- every TrueNAS app and VM, every requirements file and every literal `*_VERSION` of the Makefile has an entry;
- every file of the kubernetes, argocd and helm-values managers that names an image or a chart is in the extraction
  snapshot, or is the file of an entry that says why Renovate does not read it;
- the extraction snapshot is not older than the tree: every file it vouches for has the same version-bearing lines
  (scripts/renovate-coverage.py VERSION_LINE) as when it was taken, and no manifest naming an image or chart is new;
- no row says "pending update" for a version that is already the pin.

Checked only against the saved snapshots (true when they were taken; `make renovate-coverage-refresh`):
- every dependency Renovate extracts is answered by an entry (a new image line in a known manifest fails above, as
  a changed fingerprint, until the refresh shows what Renovate makes of it);
- every image running in k3s is claimed by an entry (the lead reads the list from the cluster and hands it over).

Offline: no Renovate run, no cluster.
"""
import fnmatch
import importlib.util
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PAGE = "services/renovate/README.md"
# Ansible keys that look like a pin and are none: a schema number of the application's configuration file.
NOT_PINS = {("ansible/roles/adguard_home/defaults/main.yml", "adguard_schema_version")}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


coverage = load("renovate_coverage", "scripts/renovate-coverage.py")
maps = load("docs_maps", "scripts/docs-maps.py")


def lines_of(row):
    """The line numbers the row's pattern finds its version on."""
    text = (ROOT / row["file"]).read_text()
    return {text.count("\n", 0, m.start("version")) + 1 for m in re.finditer(row["pin"], text, re.M)}


def answered(rows, path):
    return [r for r in rows if any(fnmatch.fnmatchcase(path, f) for f in [r["file"]] + r.get("covers", []))]


def main():
    rows = coverage.load_rows()
    data = yaml.safe_load((ROOT / coverage.DATA).read_text())
    facts = coverage.load_facts()

    # The table is what the data says (make docs-maps), and every entry is well formed (classify raises otherwise).
    page = ROOT / PAGE
    assert maps.render(page) == page.read_text(), f"{PAGE}: stale coverage table, run `make docs-maps`"
    assert "<!-- map:renovate-coverage:start -->" in page.read_text()
    assert len({r["component"] for r in rows}) == len(rows), "one entry per component"
    for row in rows:
        kind, reason = coverage.classify(row, facts["extraction"]["deps"])
        assert kind in coverage.CLASSES and (kind == "automatically tracked" or reason), row["component"]
        assert set(row) <= {"component", "runs", "file", "pin", "dep", "covers", "live", "app", "namespace", "constraint",
                            "class", "reason"}, row["component"]

    # The update-level rules the refresh applies itself are of the one shape it understands (Renovate applies them
    # after the report): exact file and package names.
    for rule in coverage.update_rules():
        assert set(rule) <= coverage.UPDATE_RULE_KEYS, f"an update rule with a key the refresh does not apply: {rule}"
        names = rule.get("matchPackageNames", []) + rule.get("matchFileNames", [])
        assert not any(v.startswith(("/", "!")) or any(c in v for c in "*?{") for v in names), \
            f"a pattern in an update rule: scripts/renovate-coverage.py matches exact names only: {rule}"

    # The extraction snapshot is not older than the tree (content, not wall-clock time), and it knows every manifest
    # that names an image or a chart.
    extraction = facts["extraction"]
    refresh = f"refresh the snapshot: {coverage.REFRESH} (services/renovate/README.md, Coverage inventory)"
    assert extraction.get("commit") and extraction.get("fingerprints"), f"the extraction snapshot records no tree: {refresh}"
    files = coverage.tracked_files()
    manifests = coverage.manifest_files(files)
    known = extraction["fingerprints"]
    for path in sorted(set(manifests) | set(known)):
        assert path in known, f"{path}: names an image or a chart and is newer than the extraction snapshot: {refresh}"
        assert (ROOT / path).is_file() and coverage.fingerprint(path) == known[path], \
            f"{path}: a version-bearing line changed after the extraction snapshot ({extraction['commit'][:12]}): {refresh}"
    extracted_files = {d["file"] for d in extraction["deps"]}
    for path in manifests:
        explained = [r for r in answered(rows, path) if r.get("class") in coverage.CHOSEN]
        assert path in extracted_files or explained, \
            f"{path}: names an image or a chart that Renovate does not extract, and no entry says why"

    # No row proposes what is already pinned (a snapshot older than the pin shows as such instead).
    for row in rows:
        kind, reason = coverage.classify(row, extraction["deps"])
        pinned = coverage.pin_of(row)[1]
        proposed = re.findall(r"(\S+) \((?:major|minor|patch|digest)\)", reason.split("proposed: ", 1)[-1]) if "proposed: " in reason else []
        assert pinned not in proposed, f"{row['component']}: proposes {pinned}, which is the pin"
    assert all(image["namespace"] for image in facts["live"]["images"]), "a live image without a namespace"

    # Everything Renovate extracts has an entry.
    for dep in facts["extraction"]["deps"]:
        assert any(dep["depName"] in coverage.deps_of(r) for r in answered(rows, dep["file"])), \
            f"{dep['file']}: {dep['depName']} is extracted but no entry answers for it"

    # Every Argo CD application.
    apps = {p.stem for p in (ROOT / "services/argocd/apps").glob("*.yaml")}
    covered = {r["app"] for r in rows if r.get("app")} | set(data["applications_without_versions"])
    assert apps == covered, f"Argo CD applications without an entry: {sorted(apps - covered)}, unknown: {sorted(covered - apps)}"

    # Every image running in k3s.
    claimed = {repository for r in rows for repository in r.get("live", [])}
    running = {image["repository"] for image in facts["live"]["images"]}
    assert running <= claimed, f"images running in k3s without an entry: {sorted(running - claimed)}"

    # Every pin of the Ansible defaults and vars: a key ending in version or image, a whole image reference, or a
    # value under a `# renovate:` annotation.
    pin_line = re.compile(r"^\s*-?\s*([a-z0-9_-]+): \"?([^\"\s{]+)\"?\s*$")
    image_value = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+(:\d+)?/\S+:\S+$")
    files = sorted({*ROOT.glob("ansible/roles/*/defaults/main.yml"), *ROOT.glob("ansible/roles/*/vars/*.yml"),
                    *ROOT.glob("ansible/vars/*.yml")})
    for path in files:
        relative = path.relative_to(ROOT).as_posix()
        lines = path.read_text().splitlines()
        for number, line in enumerate(lines, 1):
            match = pin_line.match(line)
            if not match or (relative, match[1]) in NOT_PINS:
                continue
            annotated = number > 1 and lines[number - 2].lstrip().startswith("# renovate:")
            if not (annotated or match[1].endswith(("version", "image")) or image_value.match(match[2])):
                continue
            owners = [r for r in rows if r["file"] == relative and number in lines_of(r)]
            covers = [r for r in rows if relative in r.get("covers", [])]
            assert owners or covers, f"{relative}:{number}: a pin without an entry: {line.strip()}"

    # The NAS's apps and VMs, the requirements files, the Makefile's literal versions.
    for path in [*ROOT.glob("services/truenas/apps/*.yaml"), *ROOT.glob("services/truenas/vms/*.yaml"), *ROOT.glob("requirements*.txt")]:
        relative = path.relative_to(ROOT).as_posix()
        assert answered(rows, relative), f"{relative}: no entry"
    makefile = (ROOT / "Makefile").read_text()
    for number, line in enumerate(makefile.splitlines(), 1):
        if re.match(r"^[A-Z0-9_]+_VERSION := [^$\s]+$", line):
            assert any(r["file"] == "Makefile" and number in lines_of(r) for r in rows) or \
                (number > 1 and makefile.splitlines()[number - 2].startswith("# renovate:")), f"Makefile:{number}: {line}"
    # Makefile chart pins are extracted (their annotation): each is answered through its application's entry, by name.
    print(f"PASS: coverage inventory of {len(rows)} components is current; in the tree, every Argo CD application, "
          f"Ansible pin, TrueNAS app and VM, requirements file, Makefile version and image or chart manifest has an "
          f"entry, and the extraction snapshot ({extraction['commit'][:12]}) is not older than the tree; in the "
          f"snapshots, every extracted dependency and image running in k3s has an entry")


if __name__ == "__main__":
    main()
