#!/usr/bin/env python3
"""Read-only memory preflight of a CI pool runner's node (ADR-025, TASK-078): GET requests only.

Usage (through `make ci-runner-pool-plan`, after the plan and before its checksum is printed, or on its own through
`make ci-runner-pool-preflight`; both apply pve-auth-guard.py first):
  ci-runner-pool-preflight.py --plan-json <tofu show -json of the saved plan>
  ci-runner-pool-preflight.py --endpoint https://192.168.0.10:8006/ --runner pve-core:304:5120 [--exclude-stopped 700,701]

For each node that would hold a planned runner, it adds up the configured maximum memory of every guest on the node
(VMs and containers, running or stopped: what they may take), the disposable slots at their largest size (four slots
of 2 GiB on pve-lab, in place of whatever slot guests exist right now) and the planned runners (in place of the same
VMIDs if they exist already), and refuses when the sum is above the node's memory less the reserve (3 GiB by default:
the Proxmox host itself, its page cache and the guests' overhead). --exclude-stopped names stopped guests the operator
does not count (they stay stopped while the runner exists): each is printed as excluded; refused are a running guest,
one that starts at boot (onboot=1) or is managed by HA (either could start later and overcommit the node: clear it
first; the HA state is read from the guest's own status, and a status without it refuses), and a VMID found on none of
the nodes checked. The exclusions are not part of the plan: record the printed
list and the reason each guest stays stopped in TASK-078 next to the plan summary. It prints the sum per node and never
a credential.
TLS is always verified (the cluster's authority keys/pve-management-root-ca.crt, or --cafile).
"""

import argparse
import json
import os
import sys
import urllib.error
from pathlib import Path

MIB = 1024 ** 2
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from proxmox_read import ProxmoxReader  # noqa: E402 - the scripts' shared Proxmox client (GET only)
# The disposable slots of terraform/stacks/disposable-vm: lab-disp-01..04, VMIDs 901-904, at most "medium" (2 GiB).
SLOT_NODE, SLOT_VMIDS, SLOT_MAX_MIB = "pve-lab", range(901, 905), 2048
DEFAULT_RESERVE_MIB = 3072


def planned_runners(plan):
    """(node, vmid, memory MiB, name) of every VM the saved plan creates or updates."""
    runners = []
    for change in plan.get("resource_changes", []):
        if change.get("type") != "proxmox_virtual_environment_vm":
            continue
        actions, after = change["change"]["actions"], change["change"].get("after") or {}
        if "create" not in actions and "update" not in actions:
            continue
        memory = (after.get("memory") or [{}])[0].get("dedicated")
        runners.append((after["node_name"], int(after["vm_id"]), int(memory), after.get("name") or change["address"]))
    return runners


class ExcludeError(ValueError):
    pass


def assess(node, total_bytes, guests, runners, reserve_mib, exclude=frozenset()):
    """guests: [{'vmid', 'name', 'maxmem' (bytes), 'status', and for an excluded one 'onboot' and 'ha'}] on the node;
    runners: the planned ones on it; exclude: VMIDs of stopped guests the operator does not count. Raises ExcludeError
    for an excluded guest that is absent, not stopped, starts at boot or is managed by HA."""
    planned = {vmid for _node, vmid, _memory, _name in runners}
    present = {int(g["vmid"]): g for g in guests}
    for vmid in sorted(exclude):
        if vmid not in present:
            raise ExcludeError(f"{node}: guest {vmid} is not on this node; exclude only stopped guests of the node checked")
        if present[vmid].get("status") != "stopped":
            raise ExcludeError(f"{node}: guest {vmid} ({present[vmid].get('name', '?')}) is {present[vmid].get('status', 'in an unknown state')}; only a stopped guest may be excluded")
        if int(present[vmid].get("onboot") or 0):
            raise ExcludeError(f"{node}: guest {vmid} ({present[vmid].get('name', '?')}) starts at boot (onboot=1); "
                               "clear onboot first or count it")
        if present[vmid].get("ha") == "unknown":
            raise ExcludeError(f"{node}: guest {vmid} ({present[vmid].get('name', '?')}): its status reports no HA field, so "
                               "whether HA may start it is unknown; count it")
        if present[vmid].get("ha"):
            raise ExcludeError(f"{node}: guest {vmid} ({present[vmid].get('name', '?')}) is managed by HA "
                               f"({present[vmid]['ha']}); remove it from HA first or count it")
    lines, used = [], 0
    for guest in sorted(guests, key=lambda g: int(g["vmid"])):
        vmid = int(guest["vmid"])
        if vmid in planned or (node == SLOT_NODE and vmid in SLOT_VMIDS):
            continue
        if vmid in exclude:
            lines.append(f"  {vmid:>5} {guest.get('name', '?'):<24} {int(guest.get('maxmem', 0)) // MIB:>6} MiB excluded "
                         "(stopped, onboot=0, not under HA, --exclude-stopped)")
            continue
        mib = int(guest.get("maxmem", 0)) // MIB
        used += mib
        lines.append(f"  {vmid:>5} {guest.get('name', '?'):<24} {mib:>6} MiB")
    if node == SLOT_NODE:
        slots = len(SLOT_VMIDS) * SLOT_MAX_MIB
        used += slots
        lines.append(f"  slots disposable lab-disp-01..04 {slots:>6} MiB (4 x {SLOT_MAX_MIB})")
    for _node, vmid, memory, name in runners:
        used += memory
        lines.append(f"  {vmid:>5} {name:<24} {memory:>6} MiB (planned)")
    total_mib = int(total_bytes) // MIB
    limit = total_mib - reserve_mib
    verdict = used <= limit
    lines.append(f"  {node}: {used} MiB of {limit} MiB ({total_mib} MiB less a {reserve_mib} MiB reserve): "
                 + ("fits" if verdict else f"REFUSED, {used - limit} MiB over"))
    return verdict, lines


Client = ProxmoxReader  # scripts/proxmox_read.py; a name tests/ci-runner.py replaces with its fake


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plan-json", type=Path)
    parser.add_argument("--runner", action="append", default=[], help="node:vmid:memory_mib of a proposed runner")
    parser.add_argument("--endpoint", help="default: the plan's proxmox_endpoint, else https://192.168.0.10:8006/")
    parser.add_argument("--reserve-mib", type=int, default=DEFAULT_RESERVE_MIB)
    parser.add_argument("--exclude-stopped", default="", help="comma-separated VMIDs of stopped guests not to count")
    default_ca = ROOT / "keys/pve-management-root-ca.crt"
    parser.add_argument("--cafile", default=os.environ.get("PVE_CA_FILE") or (str(default_ca) if default_ca.exists() else None))
    args = parser.parse_args(argv)

    runners, endpoint = [], args.endpoint
    if args.plan_json:
        plan = json.loads(args.plan_json.read_text())
        runners += planned_runners(plan)
        endpoint = endpoint or ((plan.get("variables") or {}).get("proxmox_endpoint") or {}).get("value")
    for spec in args.runner:
        node, vmid, memory = spec.split(":")
        runners.append((node, int(vmid), int(memory), f"proposed-{vmid}"))
    if not runners:
        print("ci-runner-pool-preflight: no runner created or resized, nothing to check")
        return 0
    endpoint = endpoint or "https://192.168.0.10:8006/"
    client = Client(endpoint, os.environ["PROXMOX_VE_API_TOKEN"], args.cafile)

    exclude = {int(v) for v in args.exclude_stopped.split(",") if v.strip()}
    nodes = sorted({r[0] for r in runners})
    readings = {}
    try:
        for node in nodes:
            total = client.get(f"/nodes/{node}/status")["memory"]["total"]
            guests = []
            for kind in ("qemu", "lxc"):
                for guest in client.get(f"/nodes/{node}/{kind}"):
                    vmid = int(guest["vmid"])
                    if vmid in exclude:
                        config = client.get(f"/nodes/{node}/{kind}/{vmid}/config")
                        # Whether the HA manager may start it, from the guest's own status (VM.Audit on the guest:
                        # "ha": {"managed": 0|1, "state": …} on Proxmox VE 9), not from /cluster/ha/resources, which
                        # needs Sys.Audit on "/" (the automation token does not hold it). No such field: unknown,
                        # and an unknown guest is not excluded.
                        ha = client.get(f"/nodes/{node}/{kind}/{vmid}/status/current").get("ha")
                        managed = ha.get("managed") if isinstance(ha, dict) else None
                        state = "unknown" if managed is None else ((ha.get("state") or "managed") if int(managed) else None)
                        guest = {**guest, "onboot": config.get("onboot", 0), "ha": state}
                    guests.append(guest)
            readings[node] = (total, guests)
    except urllib.error.HTTPError as error:
        print(f"ci-runner-pool-preflight: HTTP {error.code} {error.reason} (VM.Audit on the guests and Sys.Audit on the node are needed)", file=sys.stderr)
        return 1
    except urllib.error.URLError as error:
        print(f"ci-runner-pool-preflight: cannot read the cluster: {error.reason}", file=sys.stderr)
        return 1
    found = {int(g["vmid"]) for _total, guests in readings.values() for g in guests}
    if exclude - found:
        print(f"ci-runner-pool-preflight: refused: guest(s) {', '.join(map(str, sorted(exclude - found)))} are on none of "
              f"the nodes checked ({', '.join(nodes)}); exclude only stopped guests of those nodes", file=sys.stderr)
        return 1

    ok = True
    for node in nodes:
        total, guests = readings[node]
        # Each excluded VMID applies to the node that has it.
        here = exclude & {int(g["vmid"]) for g in guests}
        try:
            verdict, lines = assess(node, total, guests, [r for r in runners if r[0] == node], args.reserve_mib, here)
        except ExcludeError as error:
            print(f"ci-runner-pool-preflight: refused: {error}", file=sys.stderr)
            return 1
        print("\n".join(lines))
        ok = ok and verdict
    if exclude:
        print("ci-runner-pool-preflight: guests excluded: " + ", ".join(map(str, sorted(exclude)))
              + ". The plan does not carry this list: record it, with the reason each stays stopped, in TASK-078 next to "
              "the plan summary.")
    if not ok:
        print("ci-runner-pool-preflight: refused. Size the runner down (5 GiB: 2 slots), place it on another node, or "
              "free memory on the node first (ADR-025, 'Numbers').", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
