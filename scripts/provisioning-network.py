#!/usr/bin/env python3
"""The network installation from the workstation (#1237, brief 5611; guide docs/guides/network-provisioning.md).

  release        the official installer's network release (fetch mode http, pinned to the VM's certificate) into
                 .local/proxmox-install/pxe/http/release; make provisioning-publish sends it to the catalogue
  authorize      opens one authorization on the VM for a device's authorized plan (the iso stage's gate, the device's
                 observation at most 24 hours old and agreeing with its input); prints its id and expiry
  authorizations lists them; revoke <id> revokes one
  root-password  after the installation, and only once the operator saw it finish on the machine's own screen: the host
                 keys of the installer's notice pin the first SSH connection to the new host, which sets its root password
                 from the variable the input's secret reference names (no_log). Whoever took the answer on the LAN knows
                 the notice's address and could send one with their own keys: when the real machine was refused its
                 answer, revoke, never run this

The VM is reached over SSH as debian with the pinned host key (make provisioning-hostkeys); its certificate's
fingerprint is read there, never taken from the network. Nothing secret is printed; the bundle (an answer with a
throw-away password's crypt) is removed once sent."""
import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools/doku_proxmox_bootstrap/src"))

import doku_proxmox_bootstrap.cli as bootstrap  # noqa: E402
import doku_proxmox_bootstrap.network as network  # noqa: E402

SETTINGS = ROOT / "services/proxmox-install/settings.yaml"
WORK = ROOT / ".local/proxmox-install"
DEVICE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
SERVER = re.compile(r"debian@([0-9]{1,3}(\.[0-9]{1,3}){3})")
ID = re.compile(r"[0-9a-f]{32}")
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ForwardAgent=no",
       "-o", "ClearAllForwardings=yes", "-o", "ConnectTimeout=8"]
ADMIN = ["sudo", "-n", "/usr/local/sbin/provisioning-authorization"]


def remote(server, command, data=None, run=subprocess.run):
    """A command on the VM; its standard output, or SystemExit with its error."""
    done = run(SSH + [server, "--", *command], input=data, capture_output=True, text=True, timeout=120)
    if done.returncode != 0:
        raise SystemExit(f"provisioning-network: on the VM, {command[-1] if command[:1] == ['sudo'] else command[0]}: "
                         f"{(done.stderr or done.stdout).strip()[-300:] or f'exit {done.returncode}'}")
    return done.stdout


def fingerprint(server, run=subprocess.run):
    found = remote(server, ["cat", "/etc/provisioning-answer/fingerprint"], run=run).strip()
    if not network.FINGERPRINT.fullmatch(found):
        raise SystemExit("provisioning-network: the VM's certificate fingerprint is not one (make provisioning-configure)")
    return found


def device_paths(device):
    if not DEVICE.fullmatch(device or ""):
        raise SystemExit(f"provisioning-network: {device!r} is not a device name")
    workdir = WORK / device
    given = workdir / "deployment-input.json"
    try:
        named = json.loads(given.read_text())["target"]["name"]
    except (OSError, ValueError, KeyError, TypeError):
        raise SystemExit(f"provisioning-network: {given}: no readable deployment input") from None
    if named != device:
        raise SystemExit(f"provisioning-network: {given} is the input of {named!r}, not of {device!r}: refused")
    return workdir, given


def release(server, source_iso, run=subprocess.run):
    address = SERVER.fullmatch(server).group(1)
    return bootstrap.main(["release", "--settings", str(SETTINGS), "--workdir", str(WORK / "pxe/http"),
                           "--source-iso", str(source_iso), "--answer-url", f"https://{address}/answer",
                           "--cert-fingerprint", fingerprint(server, run)])


def authorize(server, device, digest, observation, minutes, run=subprocess.run, stage=bootstrap.main):
    workdir, given = device_paths(device)
    pin = fingerprint(server, run)
    bundle = workdir / "network-authorization.json"
    try:
        code = stage(["network-authorize", "--settings", str(SETTINGS), "--input", str(given), "--workdir", str(workdir),
                      "--authorized-digest", digest, "--observation", str(observation or workdir / "observation.json"),
                      "--server", SERVER.fullmatch(server).group(1), "--cert-fingerprint", pin,
                      "--valid-minutes", str(minutes)])
        if code != 0:
            return code
        print(remote(server, ADMIN + ["open"], bundle.read_text(), run).strip())
        return 0
    finally:
        bundle.unlink(missing_ok=True)


def host_keys(notice, document):
    """The SSH host public keys the installer's notice lists, for the host the input names; refused when the notice is
    of another host name."""
    host = document["host"]
    if notice.get("fqdn") != f"{host['hostname']}.{host['domain']}":
        raise SystemExit("provisioning-network: the notice names another host: refused")
    keys = [k.strip() for k in (notice.get("ssh-public-host-keys") or {}).values()  # proxmox-post-hook: kebab-case
            if isinstance(k, str) and re.fullmatch(r"(ssh-ed25519|ecdsa-sha2-nistp256|ssh-rsa) [A-Za-z0-9+/=]+( \S*)?", k.strip())]
    if not keys:
        raise SystemExit("provisioning-network: the notice lists no SSH host key: the new host cannot be reached safely")
    return [" ".join(k.split()[:2]) for k in keys]


def root_password(server, device, record_id, run=subprocess.run):
    if not ID.fullmatch(record_id or ""):
        raise SystemExit("provisioning-network: PROVISIONING_AUTHORIZATION: an authorization id (32 hex digits)")
    _, given = device_paths(device)
    document = json.loads(given.read_text())
    keys = host_keys(json.loads(remote(server, ADMIN + ["notice", record_id], run=run)), document)
    address = document["network"]["address"].split("/")[0]
    with tempfile.TemporaryDirectory(prefix="known-hosts-") as box:
        known = Path(box) / "known_hosts"
        known.write_text("".join(f"{address} {key}\n" for key in keys))
        done = run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", f"{address},", "-u", "root",
                    "--ssh-extra-args", f"-o StrictHostKeyChecking=yes -o UserKnownHostsFile={known}",
                    "-e", json.dumps({"proxmox_root_password_key": document["secrets"]["root_password"]["key"]}),
                    str(ROOT / "ansible/playbooks/set-proxmox-root-password.yml")])
    return done.returncode


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("release", "authorize", "authorizations", "revoke", "root-password"))
    parser.add_argument("--server", required=True, help="debian@<the provisioning VM's address>")
    parser.add_argument("--device", help="authorize, root-password: the NetBox device name")
    parser.add_argument("--authorized-digest", default="", help="authorize: the plan digest the operator authorized")
    parser.add_argument("--observation", type=Path, help="authorize: the observation (default: the device's)")
    parser.add_argument("--valid-minutes", type=int, default=60, help="authorize: 5 to 240, default 60")
    parser.add_argument("--authorization", default="", help="revoke, root-password: the authorization's id")
    parser.add_argument("--download", action="store_true", help="release: fetch the official ISO when it is not cached")
    args = parser.parse_args(argv)
    if not SERVER.fullmatch(args.server):
        parser.error("--server: debian@<IPv4 address>")
    if args.command == "release":
        import importlib.util
        spec = importlib.util.spec_from_file_location("proxmox_install", ROOT / "scripts/proxmox-install.py")
        wrapper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(wrapper)
        return release(args.server, wrapper.source_iso(bootstrap.load_settings(SETTINGS), args.download))
    if args.command == "authorize":
        return authorize(args.server, args.device, args.authorized_digest, args.observation, args.valid_minutes)
    if args.command == "authorizations":
        print(remote(args.server, ADMIN + ["list"]).rstrip())
        return 0
    if args.command == "revoke":
        if not ID.fullmatch(args.authorization):
            parser.error("--authorization: 32 hex digits")
        print(remote(args.server, ADMIN + ["revoke", args.authorization]).strip())
        return 0
    return root_password(args.server, args.device, args.authorization)


if __name__ == "__main__":
    sys.exit(main())
