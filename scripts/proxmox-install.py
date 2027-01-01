#!/usr/bin/env python3
"""Proxmox VE automated installation for one NetBox device (#1107): homelab-iac's paths and settings around the
package tools/doku_proxmox_bootstrap (stages as separate commands, each idempotent).

  scripts/proxmox-install.py observe <device> --host <address>
  scripts/proxmox-install.py check-observation <device>
  scripts/proxmox-install.py check-input <device>
  scripts/secrets.py run <the input's secret path> -- scripts/proxmox-install.py plan <device>
  scripts/secrets.py run <the input's secret path> -- scripts/proxmox-install.py iso <device> --authorized-digest D [--download]
  scripts/secrets.py run <the input's secret path> -- scripts/proxmox-install.py envelope <device> --authorized-digest D
      --decision R --valid-hours H [--candidate ID=FP,FP]… [--card MAC]… [--authorized-envelope-digest E]

envelope (#1235): the authorization envelope for the console on the machine, from the decision R, behind the same gate
as iso. One that opens nothing beyond the authorized plan is written at once; one that opens more (a candidate disk
the plan keeps, another card) prints each as MAY BE ERASED or MAY CARRY THE MANAGEMENT ADDRESS with the envelope's
digest and writes nothing usable; once the operator has authorized that digest E, the same command with
--authorized-envelope-digest E writes envelope.json.

<device> is the NetBox device name. Its files live in .local/proxmox-install/<device>/ (git-ignored, mode 0700):
observation.json (the hardware observation: `observe` runs the package's collector over root SSH on a running system,
reading only; the login itself leaves the host's own journal and login records; from a stock live system, the operator
copies the file the collector wrote),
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
import resource
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools/doku_proxmox_bootstrap/src"))

# A module import, not `from … import`: tests/collection-adoption.py counts every name imported from a doku package
# as one no script may define, and `cli` or `main` are names other scripts use for their own functions.
import doku_proxmox_bootstrap.cli as bootstrap  # noqa: E402
import doku_proxmox_bootstrap.collector as discovery  # noqa: E402
import doku_proxmox_bootstrap.identity as machine  # noqa: E402
import doku_proxmox_bootstrap.iso as artifacts  # noqa: E402
import doku_proxmox_bootstrap.observation as observed  # noqa: E402

SETTINGS = ROOT / "services/proxmox-install/settings.yaml"
WORK = ROOT / ".local/proxmox-install"
DEVICE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
HOST = re.compile(r"[0-9]{1,3}(\.[0-9]{1,3}){3}|[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?")


# The ssh client's choices are this script's, not the local configuration's: no prompt, a known host key only, no agent
# or port forwarding toward the observed machine.
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ForwardAgent=no",
       "-o", "ClearAllForwardings=yes", "-o", "ConnectTimeout=8"]
# -I: no user site, no working directory on sys.path (root's own json.py never runs); -B: no .pyc written.
REMOTE = ["python3", "-I", "-B", "-"]
OBSERVE_TIMEOUT = discovery.DEADLINE + 120  # the collector's own deadline, and the connection's time around it
MAX_OUTPUT = 16 << 20  # bytes of observation; the kernel stops ssh beyond it (RLIMIT_FSIZE on its output file)


def bounded_run(argv, input, timeout):
    """argv with `input` on standard input; its output in files the kernel caps at MAX_OUTPUT bytes; killed after
    `timeout` seconds (subprocess.TimeoutExpired)."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        limit = lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT, MAX_OUTPUT))  # noqa: E731
        child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=out, stderr=err, preexec_fn=limit)
        try:
            child.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            raise
        out.seek(0)
        err.seek(0)
        return subprocess.CompletedProcess(argv, child.returncode, out.read(MAX_OUTPUT + 1), err.read(MAX_OUTPUT))


def tail(text, length):
    """The end of a short identifier, enough to compare with a label and no more; cleaned (it came from the host)."""
    return f"…{observed.printable(text[-length:])}" if text else "NOT READ"


def observe(workdir, host, device, run=bounded_run):
    """The collector piped to python3 over root SSH; its output checked, then kept (0600) as observation.json, even
    when a disk could not be read (the summary says so; only planning refuses it). An observation of another machine
    (another identity by the one rule, identity.py: the system serial and UUID, or the cards and component serials; or
    none to compare) is never overwritten."""
    script = Path(discovery.__file__).read_bytes()
    try:
        result = run(SSH + [f"root@{host}", *REMOTE], input=script, timeout=OBSERVE_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise SystemExit(f"proxmox-install: the collector did not finish on {host} within {OBSERVE_TIMEOUT} s: "
                         "nothing kept") from None
    if result.returncode != 0:
        raise SystemExit(f"proxmox-install: the collector failed on {host} (exit {result.returncode}): "
                         f"{observed.printable(result.stderr.decode(errors='replace').strip()[-300:])}")
    if len(result.stdout) > MAX_OUTPUT:
        raise SystemExit(f"proxmox-install: {host} sent more than {MAX_OUTPUT} bytes: nothing kept")
    try:
        seen = json.loads(result.stdout)
        if not isinstance(seen, dict) or not isinstance(seen.get("collector"), dict):
            raise ValueError("not an observation")
        seen["collector"]["sha256"] = hashlib.sha256(script).hexdigest()  # what was sent, whatever the host says
        observed.check(seen)
    except (ValueError, AttributeError, TypeError, RecursionError, observed.Refused) as error:
        # A refusal's lines are built from cleaned values; any other error is cleaned whole (one line).
        shown = str(error) if isinstance(error, observed.Refused) else observed.printable(error)
        raise SystemExit(f"proxmox-install: nothing kept from {host}: {shown[:2000]}") from None
    system = seen["identity"]["system"]
    kept = workdir / "observation.json"
    try:
        now = machine.of(seen)
    except observed.Refused:
        now = None
    if kept.exists():
        try:
            before = machine.of(json.loads(kept.read_text()))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, observed.Refused):
            before = None
        if before is None or before != now:
            raise SystemExit(f"proxmox-install: {kept} is the observation of a machine with another (or no) system "
                             f"serial and UUID, or cards and component serials: not overwritten; move it aside if {host} "
                             f"really is {device}")
    bootstrap.private_dir(workdir)
    artifacts.write_private(kept, (json.dumps(seen, indent=1, sort_keys=True) + "\n").encode())
    print(bootstrap.summary(seen), end="")
    if now is not None and machine.form(now) == "components":
        print(f"identified by {machine.describe(now)}: {machine.shown(now, tail)}: not proven to be {device}: compare "
              "with the labels")
    else:
        print(f"system serial {tail(system['serial'], 4)}, UUID {tail((system['uuid'] or '').split('-')[-1], 12)}: "
              f"not proven to be {device}: compare with the label")
    print(f"observation of {host} written to {kept}")


def cached(url, download):
    """A pinned image in the cache, fetched once; its SHA-256 is checked by the stage that uses it."""
    cache = WORK / "iso"
    path = cache / url.rsplit("/", 1)[-1]
    if not path.exists():
        if not download:
            raise SystemExit(f"proxmox-install: {path} is missing: run again with --download")
        bootstrap.private_dir(cache)
        print(f"downloading {url}", file=sys.stderr)
        partial = path.with_suffix(".partial")
        urllib.request.urlretrieve(url, partial)
        partial.rename(path)
    return path


def source_iso(settings, download):
    return cached(settings["iso"]["url"], download)


def live_iso(settings, download):
    """The pinned Debian live image the single stick carries (#1236)."""
    return cached(settings["live"]["url"], download)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("observe", "check-observation", "check-input", "plan", "iso", "envelope"))
    parser.add_argument("device", help="the NetBox device name")
    parser.add_argument("--download", action="store_true", help="fetch the official ISO when it is not cached")
    parser.add_argument("--authorized-digest", default="", help="iso, envelope: the plan digest the operator authorized")
    parser.add_argument("--decision", default="", help="envelope: where the operator's decision is recorded")
    parser.add_argument("--valid-hours", default="24", help="envelope: how long it is valid (1 to 720 hours)")
    parser.add_argument("--candidate", action="append", default=[], help="envelope: ID=FP,FP, one more candidate disk")
    parser.add_argument("--card", action="append", default=[], help="envelope: one more card for the management address")
    parser.add_argument("--authorized-envelope-digest", default="",
                        help="envelope: the envelope digest the operator authorized (the second step)")
    parser.add_argument("--host", help="observe: the running system's address")
    args = parser.parse_args(argv)
    if not DEVICE.fullmatch(args.device):
        parser.error(f"{args.device!r} is not a device name")
    workdir = WORK / args.device
    if args.command == "observe":
        if not args.host or not HOST.fullmatch(args.host):
            parser.error("observe needs --host <address>")
        observe(workdir, args.host, args.device)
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
    if args.command == "envelope":
        passed += ["--authorized-digest", args.authorized_digest, "--decision", args.decision,
                   "--valid-hours", args.valid_hours]
        passed += [part for value in args.candidate for part in ("--candidate", value)]
        passed += [part for value in args.card for part in ("--card", value)]
        if args.authorized_envelope_digest:
            passed += ["--authorized-envelope-digest", args.authorized_envelope_digest]
    return bootstrap.main(passed)


if __name__ == "__main__":
    sys.exit(main())
