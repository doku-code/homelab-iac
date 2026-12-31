#!/usr/bin/env python3
"""Proxmox VE automated installation for one NetBox device (#1107): homelab-iac's paths and settings around the
package tools/doku_proxmox_bootstrap (stages as separate commands, each idempotent).

  scripts/proxmox-install.py check-input <device>
  scripts/secrets.py run <the input's secret path> -- scripts/proxmox-install.py plan <device>
  scripts/secrets.py run <the input's secret path> -- scripts/proxmox-install.py iso <device> --authorized-digest D [--download]

<device> is the NetBox device name. Its files live in .local/proxmox-install/<device>/ (git-ignored, mode 0700):
deployment-input.json (made by the input stage from NetBox and the observation; until doku-netbox-sdk's side is
released, written by hand from them), plan.json and plan.txt, answer.toml, the ISO and manifest.json. The official
ISO is cached once in .local/proxmox-install/iso/ and checked against services/proxmox-install/settings.yaml at each
use; --download fetches it when it is missing. D is the plan digest the operator authorized on the decision work package.
The input's target.name must be <device>: an input copied from another device's directory is refused. Nothing is sent anywhere; writing the stick and installing are the
operator's (docs/guides/proxmox-ve-automated-installation.md).
"""
import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools/doku_proxmox_bootstrap/src"))

# A module import, not `from … import`: tests/collection-adoption.py counts every name imported from a doku package
# as one no script may define, and `cli` or `main` are names other scripts use for their own functions.
import doku_proxmox_bootstrap.cli as bootstrap  # noqa: E402

SETTINGS = ROOT / "services/proxmox-install/settings.yaml"
WORK = ROOT / ".local/proxmox-install"
DEVICE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")


def source_iso(settings, download):
    cache = WORK / "iso"
    path = cache / settings["iso"]["url"].rsplit("/", 1)[-1]
    if not path.exists():
        if not download:
            raise SystemExit(f"proxmox-install: {path} is missing: run again with --download")
        bootstrap.private_dir(cache)
        print(f"downloading {settings['iso']['url']}", file=sys.stderr)
        partial = path.with_suffix(".partial")
        urllib.request.urlretrieve(settings["iso"]["url"], partial)
        partial.rename(path)
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("check-input", "plan", "iso"))
    parser.add_argument("device", help="the NetBox device name")
    parser.add_argument("--download", action="store_true", help="fetch the official ISO when it is not cached")
    parser.add_argument("--authorized-digest", default="", help="iso: the plan digest the operator authorized")
    args = parser.parse_args(argv)
    if not DEVICE.fullmatch(args.device):
        parser.error(f"{args.device!r} is not a device name")
    workdir = WORK / args.device
    given = workdir / "deployment-input.json"
    try:
        named = json.loads(given.read_text())["target"]["name"]
    except (OSError, ValueError, KeyError, TypeError):
        named = args.device  # missing or unreadable: the package says why
    if named != args.device:
        raise SystemExit(f"proxmox-install: {given} is the input of {named!r}, not of {args.device!r}: refused")
    passed = [args.command, "--settings", str(SETTINGS), "--input", str(given)]
    if args.command != "check-input":
        passed += ["--workdir", str(workdir)]
    if args.command == "iso":
        passed += ["--authorized-digest", args.authorized_digest,
                   "--source-iso", str(source_iso(bootstrap.load_settings(SETTINGS), args.download))]
    return bootstrap.main(passed)


if __name__ == "__main__":
    sys.exit(main())
