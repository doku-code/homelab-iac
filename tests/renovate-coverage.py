#!/usr/bin/env python3
"""The dependency coverage inventory (TASK-130): the table of services/renovate/README.md is what
scripts/renovate-coverage.py writes from services/renovate/coverage.yaml and coverage-facts.json (stale output
fails), and nothing deployed is left out of it silently.

What fails is decided by the tree alone, offline (no Renovate run, no cluster, nothing about the snapshots' age):
- every Argo CD application has an entry, or is listed as deploying no version of its own;
- every version or image pin of the Ansible defaults and vars has an entry whose pattern finds that very line;
- every TrueNAS app and VM, every requirements file and every literal `*_VERSION` of the Makefile has an entry;
- every file a manager reads a pinned image, chart, action or module from (kubernetes, argocd, helm-values,
  docker-compose, Dockerfile, workflow `uses:`, a .tf module or provider source) has an entry;
- each entry's pin pattern finds its pin (scripts/renovate-coverage.py pin_of);
- no row proposes a version that is already the pin, and a pin that moved after the snapshot leaves the test green
  (the row shows "snapshot older than pin").

The snapshots are checked when they are refreshed, not here: `make renovate-coverage-refresh` refuses an extracted
dependency or a running image that no entry answers for (scripts/renovate-coverage.py snapshot_gaps).
"""
import fnmatch
import importlib.util
import re
import shutil
import tempfile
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


def moved_pin(rows, extracted):
    """A pin that moves after the snapshot (main moved it, a Renovate pull request was merged) leaves the test green:
    the row is marked, nothing is asserted on it. Simulated on a copy of the extraction for every looked-up row."""
    checked = 0
    for row in rows:
        entries = [e for e in coverage.entries_of(row, extracted) if not e["skip"]]
        if not entries or row.get("class"):
            continue
        older = [dict(e, currentValue="0.0.0-older") if e in entries else e for e in extracted]
        kind, reason = coverage.classify(row, older)
        assert kind == "snapshot older than pin" and "0.0.0-older" in reason, (row["component"], kind, reason)
        checked += 1
    new_row = {"component": "a service added after the snapshot", "file": rows[0]["file"], "pin": rows[0]["pin"],
               "dep": "example.org/not-yet-extracted"}
    assert coverage.classify(new_row, extracted)[0] == "snapshot older than pin"
    assert checked > 30, checked


def unrelated_changes(rows):
    """The committed table moves only with a pin, a row or a snapshot: an unrelated change (a Makefile variable above
    the pins, a workflow step, a commit) leaves it as it is. Rendered from a copy of the files it reads."""
    page = ROOT / PAGE
    before = coverage.view(PAGE)
    files = {coverage.DATA, coverage.FACTS, "Makefile", ".forgejo/workflows/validate.yml"} | {r["file"] for r in rows}
    with tempfile.TemporaryDirectory(prefix="renovate-coverage-test-") as work:
        for name in files:
            (Path(work) / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, Path(work) / name)
        makefile, workflow = Path(work) / "Makefile", Path(work) / ".forgejo/workflows/validate.yml"
        makefile.write_text("UNRELATED_TOOL_VERSION := 0.5\n\n" + makefile.read_text())
        text = workflow.read_text()
        assert "    steps:\n" in text
        workflow.write_text(text.replace("    steps:\n", "    steps:\n      - name: An unrelated step\n        run: true\n", 1))
        root = coverage.ROOT
        coverage.ROOT = Path(work)
        try:
            after = coverage.view(PAGE)
        finally:
            coverage.ROOT = root
    assert after == before, f"{page}: the table moved with a change that is not a pin (line numbers, git history?)"


def misspelt_dep(rows, facts):
    """A row whose dependency a fresh extraction lacks (a typo in `dep:`) is a gap of the refresh. Simulated on the
    saved extraction, comparing with the rows as they are: CI never fails on such a gap itself (a row added for a new
    service is not in the extraction until the next refresh)."""
    def missing(gaps):
        return [g for g in gaps if "is not extracted from" in g]
    as_is = missing(coverage.snapshot_gaps(facts, rows))
    row = next(r for r in rows if isinstance(r.get("dep"), str) and not r.get("covers")
               and not any(r["component"] + ":" in g for g in as_is))
    typo = dict(row, dep=row["dep"] + "-typo")
    gaps = [g for g in missing(coverage.snapshot_gaps(facts, [typo if r is row else r for r in rows])) if g not in as_is]
    assert len(gaps) == 1 and row["dep"] + "-typo" in gaps[0], gaps
    assert missing(coverage.snapshot_gaps(facts, [typo], fresh_extraction=False)) == []


def template_images():
    """An image written literally into an Ansible template needs a row, with or without a trailing comment; one taken
    from a variable does not (its variable is pinned in the defaults or vars)."""
    (content,) = [c for manager, _, c in coverage.MANAGED if manager.startswith("no manager (Ansible template)")]
    literal = ["    image: docker.io/library/redis:8.2.3", "    image: docker.io/library/redis:8.2.3  # the cache",
               '    image: "ghcr.io/example/app:1.0@sha256:' + "0" * 64 + '" # pinned', "  - image: quay.io/x/y:v1"]
    variable = ["    image: {{ phase_redis_image }}", "    image: ghcr.io/goauthentik/server:{{ authentik_version }}",
                "    image: {{ observability_images['loki'] }}  # from defaults", "    # image: docker.io/old/app:1.0"]
    assert all(re.search(content, line) for line in literal), [line for line in literal if not re.search(content, line)]
    assert not any(re.search(content, line) for line in variable), [line for line in variable if re.search(content, line)]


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

    # Every file a manager reads a pinned image, chart, action or module from has an entry (offline: the tree only;
    # no check depends on the snapshots' age).
    for path, manager in coverage.managed_files(coverage.tracked_files()).items():
        owners = answered(rows, path)
        assert owners, f"{path}: {manager} reads a pin from it and no entry of {coverage.DATA} answers for it"
        if manager == "forgejo workflows":  # one row covers every workflow by glob: each action needs its own row
            for action in re.findall(r"^\s*(?:-\s*)?uses:\s*(\S+)@", (ROOT / path).read_text(), re.M):
                assert any(action in coverage.deps_of(r) for r in owners), f"{path}: action {action} has no entry"

    # The snapshots only mark rows. A pin that moved after the extraction shows "snapshot older than pin" (never a
    # proposal of what is already pinned), whatever the age of the snapshot.
    extraction = facts["extraction"]
    for row in rows:
        kind, reason = coverage.classify(row, extraction["deps"])
        pinned = coverage.pin_of(row)[1]
        proposed = re.findall(r"(\S+) \((?:major|minor|patch|digest)\)", reason.split("proposed: ", 1)[-1]) if "proposed: " in reason else []
        assert pinned not in proposed, f"{row['component']}: proposes {pinned}, which is the pin"
    moved_pin(rows, extraction["deps"])
    unrelated_changes(rows)
    misspelt_dep(rows, facts)
    template_images()
    assert all(image["namespace"] for image in facts["live"]["images"]), "a live image without a namespace"

    # Every Argo CD application.
    apps = {p.stem for p in (ROOT / "services/argocd/apps").glob("*.yaml")}
    covered = {r["app"] for r in rows if r.get("app")} | set(data["applications_without_versions"])
    assert apps == covered, f"Argo CD applications without an entry: {sorted(apps - covered)}, unknown: {sorted(covered - apps)}"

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
    print(f"PASS: coverage inventory of {len(rows)} components is current; every Argo CD application, Ansible pin, "
          f"TrueNAS app and VM, requirements file, Makefile version and file a manager reads a pin from has an entry "
          f"whose pattern finds its pin; a pin moved after the snapshot only marks its row")


if __name__ == "__main__":
    main()
