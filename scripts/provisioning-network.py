#!/usr/bin/env python3
"""The network installation from the workstation (#1237, brief 5611; guide docs/guides/network-provisioning.md).

  release        the official installer's network release (fetch mode http, pinned to the VM's certificate) into
                 .local/proxmox-install/pxe/http/release; make provisioning-publish sends it to the catalogue
  authorize      opens one authorization on the VM for a device's authorized plan (the iso stage's gate, the device's
                 observation at most 24 hours old and agreeing with its input); prints its id and expiry
  authorizations lists them; revoke <id> revokes one
  waiting        the machines in discovery that wait for their approval (#1304): model, since when; no serial, no card
  cards          the card registry the menu reads: installed (leaves to its own disk by itself) or hold (nothing starts)
  card           registers one card (--card, --class installed|hold|forget); an authorization that closes with its
                 notice registers the machine's cards as installed by itself
  finish         right after authorize, with the same device and authorization (#1237, comment 5667): waits for the
                 installer's notice and finishes the host without anyone at the machine (finish() says each step and why
                 it is safe); one result line, done or failed with the reason; run again after an interruption, it
                 repeats no completed step and restarts at most once
  root-password  the manual way, only once the operator saw the installation finish on the machine's own screen: the
                 host keys of the installer's notice pin the first SSH connection to the new host, which sets its root
                 password from the variable the input's secret reference names (no_log). Whoever took the answer on the
                 LAN knows the notice's address and could send one with their own keys: when the real machine was
                 refused its answer, revoke, never run this

The VM is reached over SSH as debian with the pinned host key (make provisioning-hostkeys); its certificate's
fingerprint is read there, never taken from the network. Nothing secret is printed; the bundle (an answer with a
throw-away password's crypt) is removed once sent."""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools/doku_proxmox_bootstrap/src"))

import doku_proxmox_bootstrap.answer as answer  # noqa: E402
import doku_proxmox_bootstrap  # noqa: E402
import doku_proxmox_bootstrap.cli as bootstrap  # noqa: E402
import doku_proxmox_bootstrap.deployment_input as deployment_input  # noqa: E402
import doku_proxmox_bootstrap.network as network  # noqa: E402

SETTINGS = ROOT / "services/proxmox-install/settings.yaml"
WORK = ROOT / ".local/proxmox-install"
DEVICE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
SERVER = re.compile(r"debian@([0-9]{1,3}(\.[0-9]{1,3}){3})")
ID = re.compile(r"[0-9a-f]{32}")
CARD = re.compile(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}")
CARD_CLASSES = ("installed", "hold", "forget")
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


FILES = ROOT / "ansible/playbooks/files"
POLL = 15  # seconds between two looks at the authorization or the host
NOTICE_MINUTES = 60  # the installation's own time, from the authorization on (the finish limit)
HOST_MINUTES = 15  # from the notice, or from a restart, to SSH on the new host


class Stop(Exception):
    """Why finish ends before it is done; the one result line."""


def wait(what, minutes, attempt, clock, sleep):
    """attempt() until it returns something other than None, or Stop after `minutes`."""
    deadline = clock() + minutes * 60
    while True:
        found = attempt()
        if found is not None:
            return found
        if clock() >= deadline:
            raise Stop(f"{what} within {minutes} minutes")
        sleep(POLL)


def notice_of(server, record_id, run):
    """The installer's notice once the authorization is closed; None while it waits (open or used); Stop when it can no
    longer be trusted to come from the real machine: revoked, expired unused, or a refused request named it (the answer
    may have gone to another machine, whose notice would then be a claim, never a fact)."""
    status = json.loads(remote(server, ADMIN + ["status", record_id], run=run))
    if status.get("refused"):
        latest = status["refused"][-1]
        raise Stop(f"a request for this authorization was refused ({latest.get('at')}: {latest.get('reason')}): the answer "
                   "may have gone to another machine; revoke it (make provisioning-revoke) and authorize again")
    state = status.get("state")
    if state in ("revoked", "expired"):
        raise Stop(f"the authorization is {state}" + (": the machine never asked for its answer" if state == "expired" else ""))
    if state == "closed":
        if not isinstance(status.get("notice"), dict):
            raise Stop("the authorization is closed but its notice is missing on the provisioning VM")
        return status["notice"]
    return None


def approved(document):
    """What the notice and the host must show: the host name, the firmware's serial and UUID when the plan has them,
    the installed disks by their pins."""
    identity = document["target"]["identity"]
    return {"fqdn": f"{document['host']['hostname']}.{document['host']['domain']}",
            "serial": identity.get("system_serial"), "uuid": (identity.get("system_uuid") or "").lower() or None,
            "disks": sorted((name, value) for _, name, value in deployment_input.filters(document))}


def compare_notice(notice, want):
    """The notice agrees with the approved input, or Stop naming the difference (the values are not shown)."""
    dmi = notice.get("dmi") if isinstance(notice.get("dmi"), dict) else {}
    system = dmi.get("system") if isinstance(dmi.get("system"), dict) else {}
    if notice.get("fqdn") != want["fqdn"]:
        raise Stop("the notice names another host")
    if want["serial"] and str(system.get("serial") or "").strip() != want["serial"]:
        raise Stop("the notice's system serial is not the plan's")
    if want["uuid"] and str(system.get("uuid") or "").strip().lower() != want["uuid"]:
        raise Stop("the notice's system UUID is not the plan's")
    boot = [d.get("udev-properties") or {} for d in notice.get("disks") or [] if isinstance(d, dict) and d.get("is-bootdisk")]
    if len(boot) != len(want["disks"]) or any(sum(1 for props in boot if props.get(name) == value) != 1
                                              for name, value in want["disks"]):
        raise Stop("the notice's installed disk is not the plan's")


def facts(text):
    """installed-host-facts.sh's lines: {key: value}, root_disk a list, disk {name: {property: value}}."""
    found = {"root_disk": [], "disk": {}}
    for line in text.splitlines():
        if line.startswith("disk ") and line.count(" ") >= 2 and "=" in line:
            _, name, pair = line.split(" ", 2)
            key, value = pair.split("=", 1)
            found["disk"].setdefault(name, {})[key] = value
        elif line.startswith("root_disk="):
            found["root_disk"].append(line.split("=", 1)[1])
        elif "=" in line:
            key, value = line.split("=", 1)
            found[key] = value
    return found


def compare_host(seen, want):
    """The host agrees with the approved input and is in no cluster, or Stop naming the difference."""
    if want["serial"] and seen.get("serial", "").strip() != want["serial"]:
        raise Stop("the host's system serial is not the plan's")
    if want["uuid"] and seen.get("uuid", "").strip().lower() != want["uuid"]:
        raise Stop("the host's system UUID is not the plan's")
    installed = {name for name, props in seen["disk"].items() if any(props.get(k) == v for k, v in want["disks"])}
    used = set(seen["root_disk"]) | ({seen["efi_disk"]} if seen.get("efi_disk") else set())
    if len(installed) != len(want["disks"]) or not used or used != installed:
        raise Stop("the host does not run from the plan's disk (its root or EFI partition is elsewhere)")
    if seen.get("cluster") != "none":
        raise Stop("the host is in a cluster: nothing is changed on it")


class Host:
    """Root SSH to the new host, pinned to the notice's host keys only (a private known_hosts file)."""

    def __init__(self, address, known, run):
        self.address, self.known, self.run = address, known, run

    def __call__(self, command, data=None, timeout=120):
        argv = SSH + ["-o", f"UserKnownHostsFile={self.known}", "-o", "GlobalKnownHostsFile=/dev/null",
                      f"root@{self.address}", "--", *command]
        try:
            return self.run(argv, input=data, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(argv, 255, "", "timed out")

    def script(self, name, *args):
        done = self(["sh", "-s", "--", *args], (FILES / name).read_text())
        if done.returncode != 0:
            raise Stop(f"{name} {' '.join(args)} failed on the host: {(done.stderr or done.stdout).strip()[-200:]}")
        return done.stdout


class Progress:
    """The finish's own record of what it completed, private, beside the device's input: a second run skips those."""

    def __init__(self, path):
        self.path = path
        try:
            self.done = json.loads(path.read_text())
        except (OSError, ValueError):
            self.done = {}

    def __contains__(self, step):
        return step in self.done

    def mark(self, step, value=True):
        self.done[step] = value
        descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as f:
            json.dump(self.done, f, indent=1, sort_keys=True)


def known_host_lines(known_hosts, address, keys, run):
    """The verified keys still missing from the operator's known_hosts file; Stop when it holds another key for the
    address (an older installation's: removed by a person, never here)."""
    found = run(["ssh-keygen", "-F", address, "-f", str(known_hosts)], capture_output=True, text=True, timeout=30) \
        if known_hosts.exists() else subprocess.CompletedProcess([], 1, "", "")
    held = {" ".join(line.split()[1:3]) for line in found.stdout.splitlines() if line.strip() and not line.startswith("#")}
    if held - set(keys):
        raise Stop(f"{known_hosts} holds another host key for {address}: remove it (ssh-keygen -R {address} -f "
                   f"{known_hosts}) once sure it is the old installation's, then run this again")
    return [f"{address} {key}\n" for key in keys if key not in held]


def finish(server, device, record_id, known_hosts, minutes=NOTICE_MINUTES, run=subprocess.run, clock=time.monotonic,
           sleep=time.sleep, observe=None, environ=os.environ):
    """After the one approval, the installation finishes by itself (#1237, comment 5667). In order, each step skipped
    when a previous run completed it:
    1. waits for the installer's notice; stops when the authorization is revoked, expires unused, had a refused
       request, or nothing comes within `minutes`;
    2. compares the notice with the approved input (host name, serial, UUID, installed disk): any difference stops;
    3. waits for SSH with the notice's host keys only, then checks on the host its serial, UUID, the disk it runs from
       and that it is in no cluster;
    4. sets the root password from its SHA-512 crypt, made here (chpasswd -e): the password never leaves this machine,
       so whoever took the answer on the LAN, and could have sent a notice with its own keys, learns nothing usable;
    5. puts the installed disk first in the boot order, restarts once if that changed it, checks the order was kept;
    6. adds the verified host keys to `known_hosts`, observes the host (the collector, read-only) and names the
       netbox-machine command to run. It writes nothing to NetBox."""
    if not ID.fullmatch(record_id or ""):
        raise Stop("PROVISIONING_AUTHORIZATION: an authorization id (32 hex digits)")
    workdir, given = device_paths(device)
    document = json.loads(given.read_text())
    want, address = approved(document), document["network"]["address"].split("/")[0]
    progress = Progress(workdir / f"finish-{record_id}.json")
    key = document["secrets"]["root_password"]["key"]
    if "password" not in progress and len(environ.get(key, "")) < 16:
        raise Stop(f"the root password is not in the environment: run through the secret store's runner for the "
                   f"input's secret path (the variable {key})")
    notice = wait("no finish notice came", minutes, lambda: notice_of(server, record_id, run), clock, sleep)
    compare_notice(notice, want)
    keys = host_keys(notice, document)
    lines = known_host_lines(known_hosts, address, keys, run)  # a conflicting old key stops before anything is written
    with tempfile.TemporaryDirectory(prefix="known-hosts-") as box:
        pinned = Path(box) / "known_hosts"
        pinned.write_text("".join(f"{address} {k}\n" for k in keys))
        host = Host(address, pinned, run)

        def reached():
            return True if host(["true"], timeout=30).returncode == 0 else None
        wait(f"the new host did not answer SSH at {address} with the notice's host keys", HOST_MINUTES, reached, clock, sleep)
        seen = facts(host.script("installed-host-facts.sh"))
        compare_host(seen, want)
        if "password" not in progress:
            salt = base64.b64encode(os.urandom(12), altchars=b"./").decode()
            crypt = answer.hash_password(environ[key], salt)
            if host(["chpasswd", "-e"], f"root:{crypt}\n").returncode != 0:
                raise Stop("chpasswd -e failed on the host")
            progress.mark("password")
        if "restart" not in progress:
            changed = "changed" in host.script("installed-disk-first.sh", "set")
            progress.mark("restart", seen["boot_id"] if changed else "not needed")
        if progress.done["restart"] not in ("not needed", "restarted"):
            before = progress.done["restart"]
            if seen["boot_id"] == before:  # not restarted yet: a first run, or one interrupted before the restart
                host(["systemctl", "reboot"], timeout=30)
                sleep(POLL)

            def back():
                if host(["true"], timeout=30).returncode != 0:
                    return None
                now = facts(host.script("installed-host-facts.sh"))
                return now if now.get("boot_id") != before else None
            compare_host(wait("the host did not come back from its restart", HOST_MINUTES, back, clock, sleep), want)
            progress.mark("restart", "restarted")
        host.script("installed-disk-first.sh", "check")
    if lines:
        with open(known_hosts, "a") as f:
            f.writelines(lines)
    if "observed" not in progress:
        (observe or observe_host)(workdir, address, device, known_hosts)
        progress.mark("observed")
    disk = " ".join(f"{name}={value}" for name, value in want["disks"])
    return (f"provisioning-finish: done: {device} ({want['fqdn']}, {address}) runs from {disk}, its boot order kept, the "
            f"root password set, its host keys in {known_hosts}; next: make netbox-machine NETBOX_DEVICE={device} "
            f"NETBOX_OBSERVATION={workdir / 'observation.json'}")


def observe_host(workdir, address, device, known_hosts):
    """proxmox-install-observe, its ssh given the operator's known_hosts file (now holding the verified keys)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("proxmox_install", ROOT / "scripts/proxmox-install.py")
    wrapper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wrapper)

    def pinned(argv, input, timeout):
        return wrapper.bounded_run([argv[0], "-o", f"UserKnownHostsFile={known_hosts}", *argv[1:]], input, timeout)
    wrapper.observe(workdir, address, device, run=pinned)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("release", "authorize", "authorizations", "revoke", "finish", "root-password",
                                            "waiting", "cards", "card"))
    parser.add_argument("--server", required=True, help="debian@<the provisioning VM's address>")
    parser.add_argument("--device", help="authorize, root-password: the NetBox device name")
    parser.add_argument("--authorized-digest", default="", help="authorize: the plan digest the operator authorized")
    parser.add_argument("--observation", type=Path, help="authorize: the observation (default: the device's)")
    parser.add_argument("--valid-minutes", type=int, default=60, help="authorize: 5 to 240, default 60")
    parser.add_argument("--authorization", default="", help="revoke, finish, root-password: the authorization's id")
    parser.add_argument("--known-hosts", type=Path, help="finish: the known_hosts file the verified host keys are added to")
    parser.add_argument("--minutes", type=int, default=NOTICE_MINUTES, help="finish: how long to wait for the notice")
    parser.add_argument("--download", action="store_true", help="release: fetch the official ISO when it is not cached")
    parser.add_argument("--card", default="", help="card: the card's address (aa:bb:cc:dd:ee:ff)")
    parser.add_argument("--class", dest="card_class", default="", help="card: installed, hold or forget")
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
    if args.command in ("waiting", "cards"):
        print(remote(args.server, ADMIN + [args.command]).rstrip())
        return 0
    if args.command == "card":
        card = args.card.strip().lower().replace("-", ":")
        if not CARD.fullmatch(card) or args.card_class not in CARD_CLASSES:
            parser.error("card: --card aa:bb:cc:dd:ee:ff --class installed|hold|forget")
        print(remote(args.server, ADMIN + ["card", card, args.card_class]).strip())
        return 0
    if args.command == "revoke":
        if not ID.fullmatch(args.authorization):
            parser.error("--authorization: 32 hex digits")
        print(remote(args.server, ADMIN + ["revoke", args.authorization]).strip())
        return 0
    if args.command == "finish":
        if args.known_hosts is None or not 1 <= args.minutes <= 240:
            parser.error("finish: --known-hosts <file>, --minutes 1 to 240")
        try:
            print(finish(args.server, args.device, args.authorization, args.known_hosts, args.minutes))
        except (Stop, SystemExit, doku_proxmox_bootstrap.Refused, subprocess.TimeoutExpired) as stop:
            print(f"provisioning-finish: failed: {str(stop).removeprefix('provisioning-network: ')}", file=sys.stderr)
            return 1
        return 0
    return root_password(args.server, args.device, args.authorization)


if __name__ == "__main__":
    sys.exit(main())
