#!/usr/bin/env python3
"""Refuse an OpenTofu plan that does what a root must never do (TASK-067).

Reads `tofu show -json <plan>` (a file, or - for standard input) and checks it against the given rules:
  --forbid-delete TYPE   no instance of TYPE is deleted or replaced (pve-media: a file on media is retired only by
                         `tofu state rm` and a record, never as a side effect of dropping a key; the container roots
                         edge, vaultwarden and media, #820: a container and its rootfs are never replaced or removed
                         as a side effect of an input change)
  --no-change            nothing is created, updated, replaced or deleted (pve-media-storage: the definition is written
                         by root with pvesm; the root only reconciles, its plan shows no change)
Exit 0 when the plan complies, 3 with one line per offending address otherwise, 2 on unusable input. Prints no
attribute values (a plan can hold sensitive ones).
Not refused: a `removed` block with `destroy = false` plans the instance as `forget` (it leaves the state, the
resource stays), which is no delete; it needs an explicit block in the reviewed change, so it is accepted (#820 review).
"""

import argparse
import json
import sys

EXIT_OK, EXIT_GUARD, EXIT_VIOLATION = 0, 2, 3
HARMLESS = {"no-op", "read"}
# What to do instead, by type (the refusal names it); another type gets the generic line.
INSTEAD = {
    "proxmox_download_file": "retire with `tofu state rm` and a record",
    "proxmox_virtual_environment_container": "its rootfs and data would be lost: find the input that forces it; a "
                                             "deliberate replacement is its own reviewed change",
}


def violations(plan, forbid_delete=(), no_change=False):
    found = []
    for change in plan.get("resource_changes") or []:
        actions = list((change.get("change") or {}).get("actions") or [])
        address, kind = change.get("address", "?"), change.get("type", "?")
        if kind in forbid_delete and "delete" in actions:
            found.append(f"{address}: {'replace' if 'create' in actions else 'delete'} refused "
                         f"({INSTEAD.get(kind, 'forbidden by this root plan policy')})")
        elif no_change and not set(actions) <= HARMLESS:
            found.append(f"{address}: {'/'.join(actions)} refused (this root only reconciles; change it with pvesm as root)")
    return found


def main(argv=None, stdin=sys.stdin, out=sys.stdout, err=sys.stderr):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("plan_json", help="output of `tofu show -json <plan>`, or - for standard input")
    parser.add_argument("--forbid-delete", action="append", default=[], metavar="TYPE")
    parser.add_argument("--no-change", action="store_true")
    args = parser.parse_args(argv)
    if not args.forbid_delete and not args.no_change:
        print("refused: give at least one rule (--forbid-delete TYPE or --no-change)", file=err)
        return EXIT_GUARD
    try:
        text = stdin.read() if args.plan_json == "-" else open(args.plan_json).read()
        plan = json.loads(text)
        if not isinstance(plan, dict) or "format_version" not in plan:
            raise ValueError("not a plan in JSON form")
    except (OSError, ValueError) as error:
        print(f"refused: unreadable plan: {error}", file=err)
        return EXIT_GUARD
    found = violations(plan, set(args.forbid_delete), args.no_change)
    for line in found:
        print(line, file=err)
    if found:
        print(f"plan refused by policy: {len(found)} change(s)", file=err)
        return EXIT_VIOLATION
    print("plan policy: ok", file=out)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
