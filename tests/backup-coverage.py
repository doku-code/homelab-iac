#!/usr/bin/env python3
"""The backup coverage matrix (TASK-070, docs/architecture/backup-and-recovery.md) names every service.

Fails when an Argo CD application (services/argocd/apps/*.yaml) or a service with services/<name>/service.yaml has no
row, when a service of TASK-070 is missing, when a guest of the PBS jobs or a Garage bucket is not mentioned, or when
a row lacks a column or a known state; and the storage policy (#685) where it is cheap to check: no copy on a volume
served from a compute node, every backup dataset of backup-pool named in a row. Offline: reads files only.
"""
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/architecture/backup-and-recovery.md"
COLUMNS = ["Service", "Data lives", "Covered by", "Consistency", "Restore (one line)", "Needs first", "State today",
           "Outside `backup-pool`"]
# The services TASK-070 names, and the ones its brief adds (one key each).
REQUIRED = {"postgresql", "plane", "forgejo", "phase", "authentik", "vaultwarden", "netbox", "opentofu-state", "wiki",
            "windmill", "grafana", "victoriametrics", "loki", "home-assistant", "dns", "edge", "k3s", "argocd"}
STATES = ("covered", "designed", "blocked", "out of scope")


def matrix(text):
    """The rows of the table under '## Coverage matrix': a list of cell lists, the header checked."""
    section = text.split("## Coverage matrix", 1)[1].split("\n## ", 1)[0]
    lines = [line for line in section.splitlines() if line.startswith("|")]
    header = [cell.strip() for cell in lines[0].strip("|").split("|")]
    assert header == COLUMNS, header
    assert set(lines[1].replace("|", "").strip()) <= {"-", " "}, "separator line"
    return [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in lines[2:]]


def keys(rows):
    found = {}
    for row in rows:
        for key in re.findall(r"`([a-z0-9-]+)`", row[0]):
            assert key not in found, f"key {key} in two rows"
            found[key] = row
    return found


def expected_services(root=ROOT):
    apps = {yaml.safe_load(path.read_text())["metadata"]["name"] for path in (root / "services/argocd/apps").glob("*.yaml")}
    described = {path.parent.name for path in (root / "services").glob("*/service.yaml")}
    return apps, described


def missing(rows, apps, described):
    found = keys(rows)
    return sorted((apps | described | REQUIRED) - set(found))


GUEST_IDS = re.compile(r"\b(?:VMs?|CTs?) (\d{3}(?:(?:[–/-]|, )\d{3})*)")


def mentioned_numbers(rows):
    """The guest ids the matrix names in its "Data lives" column, after "VM", "VMs", "CT" or "CTs" (lists like
    "VMs 302, 303", "370/371" and ranges like "361–363" expanded). Any other three-digit number (a size, a port, a
    task, a follow-up) is not a guest."""
    column = COLUMNS.index("Data lives")
    numbers = set()
    for row in rows:
        for group in GUEST_IDS.findall(row[column]):
            for part in re.split(r", |/", group):
                ends = re.split(r"[–-]", part)
                numbers |= set(range(int(ends[0]), int(ends[-1]) + 1))
    return numbers


def main():
    text = DOC.read_text()
    rows = matrix(text)
    assert len(rows) >= len(REQUIRED) - 4, len(rows)
    for row in rows:
        assert len(row) == len(COLUMNS), f"{row[0]}: {len(row)} cells"
        assert all(cell for cell in row), f"{row[0]}: an empty cell (write — for none)"
        assert re.findall(r"`[a-z0-9-]+`", row[0]), f"{row[0]}: no key in backticks"
        assert row[6].startswith(STATES), f"{row[0]}: state {row[6]!r} starts with one of {STATES}"
    apps, described = expected_services()
    assert apps, "the Argo CD applications are found"
    gaps = missing(rows, apps, described)
    assert not gaps, f"services without a row in {DOC.relative_to(ROOT)}: {gaps}"

    # Every guest the PBS jobs back up (or leave out) is named, so the matrix and the jobs cannot drift apart silently.
    jobs = yaml.safe_load((ROOT / "services/pbs/backup-jobs.yaml").read_text())
    guests = {g["vmid"]: g["name"] for job in jobs["jobs"] for g in job["guests"]}
    guests.update({g["vmid"]: g["name"] for g in jobs.get("excluded", []) if not str(g["name"]).startswith("w11")
                   and "Windows" not in g.get("reason", "")})
    numbers = mentioned_numbers(rows)
    # Only the column counts: a number elsewhere in a row, or a guest word in another column, names no guest.
    probe = [[""] * len(COLUMNS)]
    probe[0][COLUMNS.index("Data lives")] = "VMs 361–363, data disk 300 GiB, port 8008; CTs 372/373; VMs 302, 303; VM 100"
    probe[0][COLUMNS.index("Covered by")] = "VM 999"
    assert mentioned_numbers(probe) == {361, 362, 363, 372, 373, 302, 303, 100}, mentioned_numbers(probe)
    unnamed = sorted(f"{vmid} {name}" for vmid, name in guests.items() if vmid not in numbers)
    assert not unnamed, f"PBS guests the matrix does not mention: {unnamed}"
    # Every `make <target>` the document names exists: a restore line never points at a target that is gone.
    targets = set(re.findall(r"^([a-z0-9][a-z0-9-]*):", (ROOT / "Makefile").read_text(), re.M))
    stale = sorted(set(re.findall(r"`make ([a-z0-9][a-z0-9-]*)", text)) - targets)
    assert not stale, f"make targets named in the document but not in the Makefile: {stale}"
    # Penpot (#685): database and assets are rehearsed by the exercise; the assets' copy is on backup-pool.
    (penpot,) = [row for row in rows if "`penpot`" in row[0]]
    assert "`make penpot-restore-exercise`" in penpot[2] and "`backup-pool/backups/penpot-assets`" in penpot[2], penpot[2]
    assert "**none**" not in penpot[2], penpot[2]

    # Storage policy (operator, #685): durable backups land on TrueNAS, backup-pool mandatory, never a repository on a
    # Proxmox compute node or a volume served from one. Checked where it is cheap: the section exists, no row's
    # "Covered by" names a volume of storage-01 (nvme-shared) as its copy, and every backup dataset the NAS declares
    # (backup-pool/backups/<service>) is named in a row's "Covered by".
    assert "### Storage policy" in text and "**Durable backups land on TrueNAS.**" in text
    covered = COLUMNS.index("Covered by")
    on_compute = [row[0] for row in rows if "nvme-shared" in row[covered]]
    assert not on_compute, f"rows whose copy is on a volume served from a compute node: {on_compute}"
    storage = yaml.safe_load((ROOT / "services/truenas/storage.yaml").read_text())
    copies = [d["name"] for d in storage["datasets"] if d["name"].startswith("backup-pool/backups/")]
    assert copies, "the backup datasets are declared on backup-pool"
    for name in copies:
        assert any(f"`{name}`" in row[covered] for row in rows), f"{name}: a backup dataset no row's 'Covered by' names"
    assert not [d["name"] for d in storage["datasets"] if "/backups/" in d["name"] and not d["name"].startswith("backup-pool/")], \
        "backup datasets live on backup-pool only"
    # Every consumer bucket in Garage is named (the self-test's are not data).
    buckets = yaml.safe_load((ROOT / "services/garage/buckets.yaml").read_text())["buckets"]
    for bucket in buckets:
        if not bucket.startswith("garage-selftest"):
            assert f"`{bucket}`" in text, f"bucket {bucket} is not in the matrix's document"

    # The shared failure domain is said plainly, with the data that needs another copy.
    assert "not 3-2-1" in text and "**single USB disk**" in text and "**single NVMe disk**" in text and "one chassis" in text
    assert "### Data that needs a copy outside `backup-pool`" in text
    # Follow-ups referenced in the matrix exist in the list.
    listed = {int(n) for n in re.findall(r"^(\d+)\. \*\*", text.split("## Follow-up tasks", 1)[1], re.M)}
    for number in re.findall(r"follow-up (\d+)", text):
        assert int(number) in listed, f"follow-up {number} is referenced but not listed"

    # The check itself: a service added without a row is found.
    assert missing(rows, apps | {"new-thing"}, described) == ["new-thing"]
    assert missing(rows, apps, described | {"another"}) == ["another"]
    print(f"PASS: {len(rows)} rows cover {len(apps)} Argo CD applications, {len(described)} service.yaml files, the "
          f"{len(REQUIRED)} services of TASK-070, {len(guests)} PBS guests and every consumer bucket; one-disk failure "
          "domain stated; follow-ups listed")


if __name__ == "__main__":
    sys.exit(main())
