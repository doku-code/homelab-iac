#!/usr/bin/env python3
"""Refuse an OpenTofu plan that does what a root must never do (TASK-067).

Reads `tofu show -json <plan>` (a file, or - for standard input) and checks it against the given rules:
  --forbid-delete TYPE   no instance of TYPE is deleted or replaced (pve-media: a file on media is retired only by
                         `tofu state rm` and a record, never as a side effect of dropping a key; the container roots
                         edge, vaultwarden and media, #820: a container and its rootfs are never replaced or removed
                         as a side effect of an input change)
  --forbid-create TYPE   no instance of TYPE is created, except one named with --allow-create (edge and media, #1101: a
                         container moved by hand between nodes is planned as a create, because the provider finds
                         none on the node its state names; that create would build a second container with the same
                         VMID and address. A first creation from an empty state, or a container added on purpose, is
                         named by the Make target)
  --allow-create NAME    the instance whose for_each key is NAME may be created (with --forbid-create)
  --no-change            nothing is created, updated, replaced or deleted (pve-media-storage: the definition is written
                         by root with pvesm; the root only reconciles, its plan shows no change)
Exit 0 when the plan complies, 3 with one line per offending address otherwise, 2 on unusable input. Prints no
attribute values (a plan can hold sensitive ones).
Not refused: a `removed` block with `destroy = false` plans the instance as `forget` (it leaves the state, the
resource stays), which is no delete; it needs an explicit block in the reviewed change, so it is accepted (#820 review).
"""

import argparse
import json
import re
import sys

EXIT_OK, EXIT_GUARD, EXIT_VIOLATION = 0, 2, 3
HARMLESS = {"no-op", "read"}
# What to do instead, by type (the refusal names it); another type gets the generic line.
INSTEAD = {
    "proxmox_download_file": "retire with `tofu state rm` and a record",
    "proxmox_virtual_environment_container": "its rootfs and data would be lost: find the input that forces it; a "
                                             "deliberate replacement is its own reviewed change",
}
CREATE_INSTEAD = {
    "proxmox_virtual_environment_container": "if it runs on another node than the state says, it was moved by hand: "
                                             "adopt it (guides/proxmox-hosts.md, a container moved by hand); a new "
                                             "container is named on purpose",
}
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")


def instance_keys(address):
    """The for_each keys of an address, module instances included: module.edge["a"].x.this -> {"a"}."""
    return set(re.findall(r'\["([^"]*)"\]', address))


def violations(plan, forbid_delete=(), no_change=False, forbid_create=(), allow_create=()):
    found = []
    for change in plan.get("resource_changes") or []:
        actions = list((change.get("change") or {}).get("actions") or [])
        address, kind = change.get("address", "?"), change.get("type", "?")
        if kind in forbid_delete and "delete" in actions:
            found.append(f"{address}: {'replace' if 'create' in actions else 'delete'} refused "
                         f"({INSTEAD.get(kind, 'forbidden by this root plan policy')})")
        elif kind in forbid_create and actions == ["create"] and not instance_keys(address) & set(allow_create):
            found.append(f"{address}: create refused ({CREATE_INSTEAD.get(kind, 'forbidden by this root plan policy')})")
        elif no_change and not set(actions) <= HARMLESS:
            found.append(f"{address}: {'/'.join(actions)} refused (this root only reconciles; change it with pvesm as root)")
    return found


def main(argv=None, stdin=sys.stdin, out=sys.stdout, err=sys.stderr):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("plan_json", help="output of `tofu show -json <plan>`, or - for standard input")
    parser.add_argument("--forbid-delete", action="append", default=[], metavar="TYPE")
    parser.add_argument("--forbid-create", action="append", default=[], metavar="TYPE")
    parser.add_argument("--allow-create", action="append", default=[], metavar="NAME")
    parser.add_argument("--no-change", action="store_true")
    args = parser.parse_args(argv)
    if not args.forbid_delete and not args.no_change and not args.forbid_create:
        print("refused: give at least one rule (--forbid-delete TYPE, --forbid-create TYPE or --no-change)", file=err)
        return EXIT_GUARD
    if args.allow_create and not args.forbid_create:
        print("refused: --allow-create only goes with --forbid-create", file=err)
        return EXIT_GUARD
    bad = [name for name in args.allow_create if not NAME.fullmatch(name)]
    if bad:
        print(f"refused: --allow-create takes an instance name (lower case, digits, dashes), not {len(bad)} value(s) given", file=err)
        return EXIT_GUARD
    try:
        text = stdin.read() if args.plan_json == "-" else open(args.plan_json).read()
        plan = json.loads(text)
        if not isinstance(plan, dict) or "format_version" not in plan:
            raise ValueError("not a plan in JSON form")
    except (OSError, ValueError) as error:
        print(f"refused: unreadable plan: {error}", file=err)
        return EXIT_GUARD
    found = violations(plan, set(args.forbid_delete), args.no_change, set(args.forbid_create), set(args.allow_create))
    for line in found:
        print(line, file=err)
    if found:
        print(f"plan refused by policy: {len(found)} change(s)", file=err)
        return EXIT_VIOLATION
    print("plan policy: ok", file=out)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
