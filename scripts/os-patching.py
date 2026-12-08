#!/usr/bin/env python3
"""Operating-system patching (TASK-132): the guide's table from services/os-patching/inventory.yaml, and the read-only
report of ansible/playbooks/report-os-patching.yml as bounded metrics.

  os-patching.py table [--check]          write (or check) the generated table of docs/guides/operating-system-patching.md
  os-patching.py metrics REPORT [--out FILE] [--push]
                                          Prometheus text from .local/os-patching/report.json: one series per host and
                                          measure, labels job, instance and class only (no package name, no version);
                                          --push sends it to VictoriaMetrics' import API (scripts/job_metrics.py;
                                          OS_PATCHING_METRICS_URL overrides the address, `off` disables the push)

Offline except --push. The class of a host is the inventory class one of whose groups the host is in (the report
carries each host's groups), else the class that names the host; "unclassified" otherwise, which the guide's open list
asks to fix in the inventory.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "services/os-patching/inventory.yaml"
GUIDE = ROOT / "docs/guides/operating-system-patching.md"
START, END = "<!-- os-patching:table:start -->", "<!-- os-patching:table:end -->"
MECHANISMS = ("unattended-upgrades", "appliance-updater", "windows-update", "rebuild", "none, manual")
JOB = "os-patching"
PREFIX = "homelab_os_patch_"
# measure -> (report field, kind); kind "bool" exports 0/1, "count" and "timestamp" the number; None leaves it out.
MEASURES = {
    "upgrades_pending": ("upgrades_pending", "count"),
    "security_upgrades_pending": ("security_upgrades_pending", "count"),
    "reboot_required": ("reboot_required", "bool"),
    "reboot_required_since_timestamp_seconds": ("reboot_required_since_timestamp", "timestamp"),
    "unattended_upgrades_enabled": ("unattended_upgrades_enabled", "bool"),
    "unattended_upgrades_last_success_timestamp_seconds": ("unattended_upgrades_last_success_timestamp", "timestamp"),
    "last_upgrade_timestamp_seconds": ("last_upgrade_timestamp", "timestamp"),
    "package_lists_timestamp_seconds": ("package_lists_timestamp", "timestamp"),
    "kernel_running_is_newest": ("kernel.running_is_newest", "bool"),
}


def load(path: Path = INVENTORY) -> dict:
    return yaml.safe_load(path.read_text())


def class_of(host: str, groups: list[str], inventory: dict) -> str:
    groups = set(groups)
    for subgroup, parent in (inventory.get("subgroups") or {}).items():
        if subgroup in groups and isinstance(parent, str):
            groups.add(parent)
    for item in inventory["classes"]:
        if any(m.get("group") in groups for m in item["members"]):
            return item["id"]
    for item in inventory["classes"]:
        if any(m.get("host") == host for m in item["members"]):
            return item["id"]
    return "unclassified"


def _cell(text) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def table(inventory: dict) -> str:
    rows = ["| Class | Members | Mechanism (set by) | Owner | Restarts | Window | Pending reboot | Last patch | Collected |",
            "|---|---|---|---|---|---|---|---|---|"]
    for item in inventory["classes"]:
        members = ", ".join(f"`{m.get('group') or m.get('host') or 'guests ' + str(m.get('guests'))}`"
                            for m in item["members"])
        mechanism = f"**{item['mechanism']}**{'' if item['verified'] else ' (assumed)'}: {item['source']}"
        window = item["window"] + (f"; proposed: {item['proposal']}" if item.get("proposal") else "")
        rows.append("| " + " | ".join(_cell(v) for v in (
            f"{item['title']} ({item['os']})", members, mechanism, item["owner"], item["restarts"], window,
            item["pending_reboot"], item["last_patch"],
            "yes" if item["collected"] else f"no: {item['not_collected_because']}")) + " |")
    rows += ["", "Not managed, per class:", ""]
    for item in inventory["classes"]:
        rows.append(f"- **{item['title']}**: " + "; ".join(_cell(n) for n in item["not_managed"]) + ".")
    return "\n".join(rows)


def render_guide(text: str, inventory: dict) -> str:
    head, rest = text.split(START, 1)
    _, tail = rest.split(END, 1)
    return f"{head}{START}\n{table(inventory)}\n{END}{tail}"


def _field(probe: dict, path: str):
    value = probe
    for part in path.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def metrics(report: dict, inventory: dict) -> str:
    lines = []
    for host in sorted(report.get("hosts", {})):
        entry = report["hosts"][host]
        labels = f'job="{JOB}",instance="{host}",class="{class_of(host, entry.get("groups", []), inventory)}"'
        probe = entry.get("probe", {})
        for measure, (field, kind) in MEASURES.items():
            value = _field(probe, field)
            if value is None:
                continue
            lines.append(f"{PREFIX}{measure}{{{labels}}} {int(bool(value)) if kind == 'bool' else int(value)}")
        lines.append(f"{PREFIX}collected_timestamp_seconds{{{labels}}} {int(report['collected_at'])}")
    return "\n".join(lines) + ("\n" if lines else "")


def _job_metrics():
    spec = importlib.util.spec_from_file_location("job_metrics", Path(__file__).resolve().parent / "job_metrics.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    t = sub.add_parser("table")
    t.add_argument("--check", action="store_true")
    m = sub.add_parser("metrics")
    m.add_argument("report", type=Path)
    m.add_argument("--out", type=Path)
    m.add_argument("--push", action="store_true")
    args = parser.parse_args(argv)
    inventory = load()
    if args.command == "table":
        current = GUIDE.read_text()
        wanted = render_guide(current, inventory)
        if args.check:
            if current != wanted:
                print(f"{GUIDE.relative_to(ROOT)}: the table is not current; run scripts/os-patching.py table",
                      file=sys.stderr)
                return 1
            return 0
        GUIDE.write_text(wanted)
        return 0
    report = json.loads(args.report.read_text())
    text = metrics(report, inventory)
    if args.out:
        args.out.write_text(text)
    else:
        sys.stdout.write(text)
    unclassified = sorted(h for h, e in report.get("hosts", {}).items()
                          if class_of(h, e.get("groups", []), inventory) == "unclassified")
    if unclassified:
        print("unclassified (add them to services/os-patching/inventory.yaml): " + ", ".join(unclassified),
              file=sys.stderr)
    if args.push:
        job_metrics = _job_metrics()
        url = job_metrics.url_from("OS_PATCHING_METRICS_URL")
        if url:
            job_metrics.push(text, url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
