#!/usr/bin/env python3
"""Operating-system patching (TASK-132): the guide's table from services/os-patching/inventory.yaml, and the read-only
report of ansible/playbooks/report-os-patching.yml as bounded metrics.

  os-patching.py table [--check]          write (or check) the generated table of docs/guides/operating-system-patching.md
  os-patching.py metrics REPORT [--out FILE] [--push]
                                          Prometheus text from .local/os-patching/report.json: one series per host and
                                          measure, labels job, instance and class only (no package name); two info
                                          series per host carry its OS and its running and newest kernel as labels;
                                          `host_collected` is 1 for a host that answered and 0 for one whose class
                                          expects a result and that gave none (nothing for a host left out by design);
                                          a host of services/parked-hosts.yaml (stopped on purpose and kept) gets
                                          `host_parked` 1 instead of a 0, and is named on stderr if it answered;
                                          and the run's own series: its time and its count of hosts per state (a run
                                          with --limit gives neither those nor the 0s).
                                          --push sends it to VictoriaMetrics' import API (scripts/job_metrics.py;
                                          OS_PATCHING_METRICS_URL overrides the address, `off` disables the push);
                                          a failed push exits 1 with the reason; a report below the floor
                                          (no host collected, or none from NetBox when netbox.yml is a source)
                                          exits 3 after writing its hosts' series without the run's series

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
PARKED = ROOT / "services/parked-hosts.yaml"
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


def parked(path: Path = PARKED) -> dict:
    """The hosts stopped on purpose and kept (#764), by name."""
    return {entry["host"]: entry for entry in (yaml.safe_load(path.read_text()) or {}).get("parked") or []}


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


def metrics(report: dict, inventory: dict, parked_hosts: dict | None = None) -> str:
    parked_hosts = parked() if parked_hosts is None else parked_hosts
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
        lines.append(f"{PREFIX}host_collected{{{labels}}} 1")
        if host in parked_hosts:
            lines.append(f"{PREFIX}host_parked{{{labels}}} 1")
        if entry.get("os", "").strip():
            lines.append(f'{PREFIX}os_info{{{labels},os="{_quote(entry["os"].strip())}"}} 1')
        kernel = probe.get("kernel") or {}
        if kernel.get("running"):
            newest = kernel.get("newest_installed") or "unknown"
            lines.append(f'{PREFIX}kernel_info{{{labels},running="{_quote(kernel["running"])}",newest="{_quote(newest)}"}} 1')
    if report.get("limit") or floor_problem(report, inventory):
        # A run with --limit reached only part of the inventory on purpose, and a run below the floor says more about
        # the workstation than about the hosts: the series of the hosts that answered, no absence, no freshness.
        return "\n".join(lines) + ("\n" if lines else "")
    states = {"collected": len(report.get("hosts", {})), "not_collected_expected": 0, "not_collected_by_design": 0,
              "not_collected_parked": 0}
    groups = report.get("not_collected_groups", {})
    for host in sorted(report.get("not_collected", [])):
        name, wanted = expected(host, groups.get(host, []), inventory)
        if host in parked_hosts:
            # Stopped on purpose (services/parked-hosts.yaml): neither missing nor collected.
            states["not_collected_parked"] += 1
            lines.append(f'{PREFIX}host_parked{{job="{JOB}",instance="{host}",class="{name}"}} 1')
        elif wanted:
            states["not_collected_expected"] += 1
            lines.append(f'{PREFIX}host_collected{{job="{JOB}",instance="{host}",class="{name}"}} 0')
        else:
            states["not_collected_by_design"] += 1
    lines.append(f'{PREFIX}report_timestamp_seconds{{job="{JOB}"}} {int(report["collected_at"])}')
    for state, count in states.items():
        lines.append(f'{PREFIX}report_hosts{{job="{JOB}",state="{state}"}} {count}')
    return "\n".join(lines) + "\n"


# The classes the static inventories supply (proxmox-hosts.yml, pbs.yml); every other collected class comes from
# netbox.yml. tests/os-patching.py checks this against the inventory files.
STATIC_CLASSES = ("proxmox-ve", "proxmox-backup-server")


def floor_problem(report: dict, inventory: dict) -> str | None:
    """Why a report is not a report, or None. No host collected: the workstation could not reach any (SSH, the
    network, the unit's environment). With netbox.yml among the sources, no collected host of a class NetBox supplies:
    NetBox answered with no host (an unparsable source is already fatal in the Make target). One host is the floor:
    it catches an empty NetBox answer without failing a day on which most VMs are down, which the per-host alert
    reports."""
    hosts = report.get("hosts", {})
    if not hosts:
        return "no host collected"
    if report.get("limit") or "netbox.yml" not in report.get("sources", []):
        return None
    if not {class_of(h, e.get("groups", []), inventory) for h, e in hosts.items()} - set(STATIC_CLASSES):
        return "no host of a class NetBox supplies was collected: did netbox.yml return no host?"
    return None


def _quote(value) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def expected(host: str, groups: list[str], inventory: dict) -> tuple[str, bool]:
    """The host's class, and whether that class expects a result from the report (`collected: true`, or unclassified)."""
    name = class_of(host, groups, inventory)
    item = next((c for c in inventory["classes"] if c["id"] == name), None)
    return name, item is None or bool(item["collected"])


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
    answered = sorted(set(report.get("hosts", {})) & set(parked()))
    if answered:
        print("parked but answered (end its entry in services/parked-hosts.yaml, or stop it): " + ", ".join(answered),
              file=sys.stderr)
    if args.push:
        job_metrics = _job_metrics()
        url = job_metrics.url_from("OS_PATCHING_METRICS_URL")
        if url:
            try:
                job_metrics.push(text, url)
            except (OSError, ValueError) as error:
                print(f"push to {url} failed: {error}", file=sys.stderr)
                return 1
    problem = floor_problem(report, inventory)
    if problem:
        print(f"not a report ({problem}): no freshness and no host marked missing were written", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
