#!/usr/bin/env python3
"""The dependency coverage inventory (TASK-130): the table of services/renovate/README.md is what
scripts/renovate-coverage.py writes from services/renovate/coverage.yaml and coverage-facts.json (stale output
fails), and nothing deployed is left out of it silently:

- every dependency of the extraction snapshot (what Renovate reads) is answered by an entry;
- every Argo CD application has an entry, or is listed as deploying no version of its own;
- every image running in k3s (the live snapshot) is claimed by an entry;
- every version or image pin of the Ansible defaults and vars has an entry whose pattern finds that very line;
- every TrueNAS app and VM, every requirements file and every literal `*_VERSION` of the Makefile has an entry.

Offline: no Renovate run, no cluster; the snapshots are refreshed by the script (see its docstring).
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
    print(f"PASS: coverage inventory of {len(rows)} components is current; every extracted dependency, Argo CD "
          f"application, image running in k3s, Ansible pin, TrueNAS app and VM, requirements file and Makefile "
          f"version has an entry")


if __name__ == "__main__":
    main()
