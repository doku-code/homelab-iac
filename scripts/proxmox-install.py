#!/usr/bin/env python3
"""Proxmox VE automated installation for one NetBox device (#1107): homelab-iac's paths and settings around the
package tools/doku_proxmox_bootstrap (stages as separate commands, each idempotent).

  scripts/proxmox-install.py observe <device> --host <address>
  scripts/proxmox-install.py check-observation <device>
  scripts/proxmox-install.py check-input <device>
  scripts/secrets.py run <the input's secret path> -- scripts/proxmox-install.py plan <device>
  scripts/secrets.py run <the input's secret path> -- scripts/proxmox-install.py iso <device> --authorized-digest D [--download]

<device> is the NetBox device name. Its files live in .local/proxmox-install/<device>/ (git-ignored, mode 0700):
observation.json (the hardware observation: `observe` runs the package's collector over root SSH on a running system,
reading only and leaving nothing behind; from a stock live system, the operator copies the file the collector wrote),
deployment-input.json (made by a later input stage from doku-netbox's doku.netbox-host-intent/1 and the observation;
until then written by hand from them), plan.json and plan.txt, answer.toml, the ISO and manifest.json. The official
ISO is cached once in .local/proxmox-install/iso/ and checked against services/proxmox-install/settings.yaml at each
use; --download fetches it when it is missing. D is the plan digest the operator authorized on the decision work package.
The input's target.name must be <device>: an input copied from another device's directory is refused. Nothing is sent anywhere; writing the stick and installing are the
operator's (docs/guides/proxmox-ve-automated-installation.md).
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools/doku_proxmox_bootstrap/src"))

# A module import, not `from … import`: tests/collection-adoption.py counts every name imported from a doku package
# as one no script may define, and `cli` or `main` are names other scripts use for their own functions.
import doku_proxmox_bootstrap.cli as bootstrap  # noqa: E402
import doku_proxmox_bootstrap.collector as discovery  # noqa: E402
import doku_proxmox_bootstrap.iso as artifacts  # noqa: E402
import doku_proxmox_bootstrap.observation as observed  # noqa: E402

SETTINGS = ROOT / "services/proxmox-install/settings.yaml"
WORK = ROOT / ".local/proxmox-install"
DEVICE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
HOST = re.compile(r"[0-9]{1,3}(\.[0-9]{1,3}){3}|[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?")


def observe(workdir, host, run=subprocess.run):
    """The collector piped to python3 over root SSH; its output checked, then kept (0600) as observation.json."""
    script = Path(discovery.__file__).read_bytes()
    result = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", f"root@{host}", "python3", "-"],
                 input=script, capture_output=True, timeout=600)
    if result.returncode != 0:
        raise SystemExit(f"proxmox-install: the collector failed on {host} (exit {result.returncode}): "
                         f"{result.stderr.decode(errors='replace').strip()[-300:]}")
    try:
        seen = json.loads(result.stdout)
        if isinstance(seen.get("collector"), dict) and seen["collector"].get("sha256") is None:
            seen["collector"]["sha256"] = hashlib.sha256(script).hexdigest()  # piped: the digest of the bytes sent
        observed.check(seen)
    except (ValueError, AttributeError, observed.Refused) as error:
        raise SystemExit(f"proxmox-install: nothing kept from {host}: {error}") from None
    bootstrap.private_dir(workdir)
    artifacts.write_private(workdir / "observation.json", (json.dumps(seen, indent=1, sort_keys=True) + "\n").encode())
    print(f"observation of {host} written to {workdir / 'observation.json'}")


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
    parser.add_argument("command", choices=("observe", "check-observation", "check-input", "plan", "iso"))
    parser.add_argument("device", help="the NetBox device name")
    parser.add_argument("--download", action="store_true", help="fetch the official ISO when it is not cached")
    parser.add_argument("--authorized-digest", default="", help="iso: the plan digest the operator authorized")
    parser.add_argument("--host", help="observe: the running system's address")
    args = parser.parse_args(argv)
    if not DEVICE.fullmatch(args.device):
        parser.error(f"{args.device!r} is not a device name")
    workdir = WORK / args.device
    if args.command == "observe":
        if not args.host or not HOST.fullmatch(args.host):
            parser.error("observe needs --host <address>")
        observe(workdir, args.host)
        return 0
    if args.command == "check-observation":
        return bootstrap.main(["check-observation", "--observation", str(workdir / "observation.json")])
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
