#!/usr/bin/env python3
"""The state entries of a root that name one Proxmox node (#1115): read `tofu show -json` (the state, no plan) from a
file or stdin and print the address of every resource instance whose `node_name` is that node, one per line, in the
state's order. What each one is (type, VMID) goes to stderr for the person who reads it before dropping them.

Used by `make edge-state-drop` and `make media-state-drop` (guides/proxmox-hosts.md, "A container moved by hand"):
after a node left the cluster, the provider cannot refresh an entry that names it (HTTP 595, no route to host), so
those entries are dropped from the state before the containers are imported at their new node. This script only
reads; it never changes a state.

Exit status: 0 with the list (empty when nothing names the node), 2 on a wrong argument or a document that is not a
state.
"""

import argparse
import json
import re
import sys

NODE = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")


def resources(module):
    """Every resource of a module of `tofu show -json`, its child modules after it, in order."""
    yield from module.get("resources", [])
    for child in module.get("child_modules", []):
        yield from resources(child)


def on_node(state, node):
    """(address, type, vmid) of each managed resource instance whose node_name is `node`."""
    if not isinstance(state, dict) or "format_version" not in state:
        raise ValueError("not the output of `tofu show -json`")
    root = (state.get("values") or {}).get("root_module") or {}
    return [(r["address"], r["type"], (r.get("values") or {}).get("vm_id"))
            for r in resources(root) if r.get("mode") == "managed" and (r.get("values") or {}).get("node_name") == node]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("state", help="the output of `tofu show -json`, or - for stdin")
    parser.add_argument("--node", required=True, help="the node the entries name")
    args = parser.parse_args(argv)
    if not NODE.fullmatch(args.node):
        parser.error(f"--node {args.node!r}: a node name (lower-case letters, digits, hyphens)")
    try:
        text = sys.stdin.read() if args.state == "-" else open(args.state, encoding="utf-8").read()
        found = on_node(json.loads(text), args.node)
    except (OSError, ValueError) as error:
        print(f"tofu-state-node: {error}", file=sys.stderr)
        return 2
    for address, kind, vmid in found:
        print(address)
        print(f"  {address}: {kind}{f', VMID {vmid}' if vmid is not None else ''}, node {args.node}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
