"""The iso stage: the official ISO checked, the answer file and the first-boot script embedded by the pinned
proxmox-auto-install-assistant, the embedded answer read back and compared, a sanitized manifest written.

assistant_script() is a recipe of its own: other installers of the Proxmox family (Backup Server) use it too.
build() writes only into its work directory (mode 0600 files); it sends nothing anywhere. The ISO it makes holds the
password's hash and the public keys: it is sensitive, kept in the work directory or on the USB stick, never published,
and deleted once the installation is accepted (the manifest says until when it is valid).
"""
import datetime
import hashlib
import json
import os
import tomllib
from pathlib import Path

from . import Refused, __version__

MANIFEST_SCHEMA = "doku.installation-manifest/1"


def write_private(path, data, mode=0o600):
    """A file only its owner reads, whatever the umask: created with the mode, then set to it."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, data)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def assistant_script(assistant, source, output, inspect_to=None):
    """The shell commands run in the pinned Debian container: the Proxmox repository with its checked keyring, the
    pinned assistant, the answer validated, the ISO prepared from source (its path in the container) into
    /work/<output>; with inspect_to, the embedded answer read back into /work/<inspect_to>."""
    a = assistant
    steps = [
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
        f"proxmox-auto-install-assistant prepare-iso {source} --fetch-from iso --answer-file /work/answer.toml "
        f"--on-first-boot /work/first-boot.sh --output /work/{output}",
    ]
    if inspect_to:
        steps.append(f"proxmox-auto-install-assistant inspect-iso /work/{output} --show-sensitive > /work/{inspect_to}")
    steps.append(f'chown "$HOST_IDS" /work/{output}' + (f" /work/{inspect_to}" if inspect_to else ""))
    return " && ".join(steps)


def embedded_answer(text):
    """The answer the assistant read back from the ISO: the TOML document in its output (it may print a heading)."""
    for start in range(len(text.splitlines()) + 1):
        candidate = "\n".join(text.splitlines()[start:])
        try:
            parsed = tomllib.loads(candidate)
        except tomllib.TOMLDecodeError:
            continue
        if "global" in parsed and "disk-setup" in parsed:
            return parsed
    raise Refused("inspect-iso printed no answer file this stage can read: the ISO is not used")


def manifest(document, plan, iso_path, settings, now):
    """The sanitized manifest: digests, pins and hashed identities; no secret, no serial, no address in clear."""
    def hidden(value):
        return hashlib.sha256(value.encode()).hexdigest()[:16]
    b = plan["bound"]
    return {
        "schema": MANIFEST_SCHEMA,
        "generator": __version__,
        "made": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "valid_until": plan["valid_until"],
        "plan_digest": plan["digest"],
        "netbox_device_id": b["netbox_device_id"],
        "asset_tag": b["asset_tag"],
        "identities_sha256_16": {"system": {k: hidden(v) for k, v in b["system_identity"].items()},
                                 "target_disks": [hidden(d["value"]) for d in b["target_disks"]],
                                 "management_mac": hidden(b["management_mac"])},
        "profile": document["profile"],
        "artifact": {"file": iso_path.name, "sha256": sha256_file(iso_path), "bytes": iso_path.stat().st_size},
        "source_iso": {"release": settings["iso"]["release"], "sha256": settings["iso"]["sha256"]},
        "answer_sha256": plan["digests"]["answer"],
        "assistant": plan["digests"]["assistant"],
        "embedded_answer_verified": True,
        "disposal": "sensitive (password hash, public keys): keep it in the work directory or on the USB stick only; "
                    "never publish it; delete it and wipe the stick once the installation is accepted or the plan "
                    "expires",
    }


def build(document, plan, answer_text, first_boot, settings, workdir, source_iso, engine, run, now=None):
    """The ISO for a verified plan (plan.verify done by the caller). Returns (iso path, manifest)."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    workdir = Path(workdir)
    if sha256_file(source_iso) != settings["iso"]["sha256"]:
        raise Refused(f"{Path(source_iso).name}: its sha256 differs from the pinned one; not used")
    name = document["target"]["name"]
    output, inspected = f"{name}-installer.iso", "embedded-answer.txt"
    write_private(workdir / "answer.toml", answer_text.encode())
    write_private(workdir / "first-boot.sh", first_boot, 0o700)
    for stale in (output, inspected):
        (workdir / stale).unlink(missing_ok=True)
    source = Path(source_iso).resolve()
    script = assistant_script(settings["assistant"], f"/source/{source.name}", output, inspect_to=inspected)
    # The official ISO read-only from its cache, the work directory (this host's files) read-write.
    result = run([engine, "run", "--rm", "-e", f"HOST_IDS={os.getuid()}:{os.getgid()}", "-v", f"{source.parent}:/source:ro",
                  "-v", f"{workdir.resolve()}:/work", settings["assistant"]["image"], "sh", "-c", script])
    iso_path = workdir / output
    if result.returncode != 0 or not iso_path.exists():
        raise Refused("the assistant failed (answer.toml is kept in the work directory for inspection)")
    try:
        embedded = embedded_answer((workdir / inspected).read_text())
        if embedded != tomllib.loads(answer_text):
            raise Refused("the answer embedded in the ISO is not the planned one: the ISO was removed")
    except (OSError, Refused) as error:
        iso_path.unlink(missing_ok=True)
        if isinstance(error, Refused):
            raise
        raise Refused("inspect-iso wrote nothing to compare: the ISO was removed") from None
    finally:
        (workdir / inspected).unlink(missing_ok=True)
    iso_path.chmod(0o600)
    record = manifest(document, plan, iso_path, settings, now)
    write_private(workdir / "manifest.json", (json.dumps(record, indent=2, sort_keys=True) + "\n").encode())
    return iso_path, record
