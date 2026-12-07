#!/usr/bin/env python3
"""Prepare the unattended installation ISO of Proxmox Backup Server (TASK-066) on the operator workstation.

  scripts/secrets.py run /pbs -- .venv/bin/python scripts/pbs-iso.py [--source path/to/proxmox-backup-server_X.iso]

1. the official ISO (downloaded into .local/pbs/ when --source is not given) is checked against the checksum of
   services/pbs/pbs.yaml;
2. the answer file services/pbs/answer.toml.j2 is rendered into .local/pbs/answer.toml (mode 0600) with the SHA-512
   crypt of PBS_ROOT_PASSWORD (openssl, the password on standard input only), PBS_ROOT_SSH_PUBLIC_KEY and the system
   disk's serial from services/truenas/vms/pbs.yaml, the one source of it (filter.ID_SERIAL: the installer takes no
   other disk); refused when that file gives none;
3. proxmox-auto-install-assistant, installed in a pinned Debian 13 container from the Proxmox repository (keyring
   checked), validates the answer file and writes .local/pbs/pbs-installer.iso with the answer file and
   services/pbs/first-boot.sh embedded.

Nothing is sent anywhere: copying the ISO to the NAS is the next, separate step of the guide. The prepared ISO holds
the password's hash and the public key: it is replaced by the official ISO on the NAS once the installation is done.
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = ROOT / "services/pbs/pbs.yaml"
VM = ROOT / "services/truenas/vms/pbs.yaml"
# What udev keeps of a virtio disk's serial as ID_SERIAL (scripts/truenas-vms.py SERIAL_PATTERN).
SERIAL = r"[A-Za-z0-9._-]{1,20}"
WORK = ROOT / ".local/pbs"
OUTPUT = "pbs-installer.iso"


def die(message):
    print(f"pbs-iso: {message}", file=sys.stderr)
    sys.exit(1)


def settings():
    return yaml.safe_load(SETTINGS.read_text())


def system_serial(vm=None):
    """The serial of the VM's system disk: its one DISK installed on (not attach: after-install). TrueNAS fixes it at
    creation; the file records what TrueNAS holds."""
    import re
    vm = vm if vm is not None else yaml.safe_load(VM.read_text())
    disks = [d for d in vm.get("devices") or [] if d.get("dtype") == "DISK" and d.get("attach", "always") != "after-install"]
    if len(disks) != 1:
        die(f"{VM.relative_to(ROOT)}: expected one system disk (a DISK without attach: after-install), found {len(disks)}")
    serial = disks[0].get("serial")
    if not isinstance(serial, str) or not re.fullmatch(SERIAL, serial) or re.search(r"-part[0-9]+\Z", serial):
        die(f"{VM.relative_to(ROOT)}: the system disk has no usable serial ({serial!r}): the answer file selects the disk "
            "by it; record the serial TrueNAS holds (make truenas-vms-plan shows it)")
    others = [d for d in vm.get("devices") or [] if d.get("dtype") == "DISK" and d is not disks[0] and d.get("serial") == serial]
    if others:
        die(f"{VM.relative_to(ROOT)}: another disk has the system disk's serial {serial!r}: the filter would take either")
    return serial


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def render_answer(values, password_hash, public_key, vm=None):
    """The answer file; refuses values that would break its TOML strings or its meaning."""
    serial = system_serial(vm)
    if not password_hash.startswith("$6$") or any(c in password_hash for c in '"\\\n'):
        die("the password hash is not a SHA-512 crypt string")
    if not public_key.startswith(("ssh-ed25519 ", "ssh-rsa ", "ecdsa-sha2-")) or any(c in public_key for c in '"\\\n'):
        die("PBS_ROOT_SSH_PUBLIC_KEY is not one OpenSSH public key line")
    template = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True).from_string(
        (ROOT / "services/pbs/answer.toml.j2").read_text())
    return template.render(pbs_fqdn=values["fqdn"], pbs_timezone=values["timezone"], pbs_address=values["address"],
                           pbs_gateway=values["gateway"], pbs_dns=values["dns"], pbs_mac=values["mac"],
                           pbs_root_password_hashed=password_hash, pbs_root_ssh_public_key=public_key.strip(),
                           pbs_system_serial=serial)


def hash_password(password):
    if len(password) < 12:
        die("PBS_ROOT_PASSWORD is shorter than 12 characters")
    result = subprocess.run(["openssl", "passwd", "-6", "-stdin"], input=password + "\n", capture_output=True, text=True)
    if result.returncode != 0:
        die("openssl passwd failed: " + result.stderr.strip()[:200])
    return result.stdout.strip()


def container_script(values, source_name):
    """What runs in the Debian container: the repository with its checked keyring, the pinned assistant, then the ISO."""
    a = values["assistant"]
    return " && ".join([
        "set -eu",
        "apt-get update -qq",
        "apt-get install -y -qq --no-install-recommends ca-certificates curl xorriso >/dev/null",
        f"curl -fsSL -o /usr/share/keyrings/proxmox-archive-keyring.gpg {a['keyring_url']}",
        f"echo '{a['keyring_sha256']}  /usr/share/keyrings/proxmox-archive-keyring.gpg' | sha256sum -c --quiet",
        f"printf 'Types: deb\\nURIs: {a['repository']}\\nSuites: {a['suite']}\\nComponents: {a['component']}\\n"
        "Signed-By: /usr/share/keyrings/proxmox-archive-keyring.gpg\\n' > /etc/apt/sources.list.d/proxmox.sources",
        "apt-get update -qq",
        f"apt-get install -y -qq --no-install-recommends proxmox-auto-install-assistant={a['package_version']} >/dev/null",
        "proxmox-auto-install-assistant validate-answer /work/answer.toml",
        f"proxmox-auto-install-assistant prepare-iso /work/{source_name} --fetch-from iso --answer-file /work/answer.toml "
        f"--on-first-boot /work/first-boot.sh --output /work/{OUTPUT}",
        f'chown "$HOST_IDS" /work/{OUTPUT}',
    ])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--source", type=Path, help="the official ISO, already downloaded")
    args = parser.parse_args(argv)
    values = settings()
    for name in ("PBS_ROOT_PASSWORD", "PBS_ROOT_SSH_PUBLIC_KEY"):
        if not os.environ.get(name):
            die(f"set {name} in the environment (scripts/secrets.py run /pbs -- …; make pbs-secrets creates it)")
    engine = shutil.which("docker") or shutil.which("podman") or die("docker or podman is needed for the assistant")
    os.umask(0o077)
    WORK.mkdir(parents=True, exist_ok=True)
    source = WORK / Path(values["iso"]["url"]).name
    if args.source:
        shutil.copyfile(args.source, source)
    elif not source.exists():
        print(f"downloading {values['iso']['url']}", file=sys.stderr)
        urllib.request.urlretrieve(values["iso"]["url"], source)
    if sha256(source) != values["iso"]["sha256"]:
        die(f"{source.name}: checksum differs from services/pbs/pbs.yaml; not used")
    answer = WORK / "answer.toml"
    answer.write_text(render_answer(values, hash_password(os.environ["PBS_ROOT_PASSWORD"]), os.environ["PBS_ROOT_SSH_PUBLIC_KEY"]))
    answer.chmod(0o600)
    shutil.copyfile(ROOT / "services/pbs/first-boot.sh", WORK / "first-boot.sh")
    (WORK / OUTPUT).unlink(missing_ok=True)
    run = subprocess.run([engine, "run", "--rm", "-e", f"HOST_IDS={os.getuid()}:{os.getgid()}", "-v", f"{WORK}:/work", values["assistant"]["image"], "sh", "-c",
                          container_script(values, source.name)])
    if run.returncode != 0 or not (WORK / OUTPUT).exists():
        die("the assistant failed; .local/pbs/answer.toml is kept for inspection")
    print(f"{WORK / OUTPUT}: sha256 {sha256(WORK / OUTPUT)}")
    print(f"next: copy it to the NAS as {values['nas_iso_path']} (guide, step 'Installation media')")
    return 0


if __name__ == "__main__":
    sys.exit(main())
