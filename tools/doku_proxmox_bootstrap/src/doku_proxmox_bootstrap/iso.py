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
import shutil
import tempfile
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


# Where prepare-iso stages its copy of the source ISO in the iso stage: the run's own directory, never /source.
STAGING = "/work"


def assistant_script(assistant, source, output, inspect_to=None, staging=None):
    """The shell commands run in the pinned Debian container: the Proxmox repository with its checked keyring, the
    pinned assistant, the answer validated, the ISO prepared from source (its path in the container) into
    /work/<output>; with inspect_to, the embedded answer read back into /work/<inspect_to>. prepare-iso stages a copy
    of the source ISO in staging (its --tmp), by default the source's own directory: a caller whose source is
    mounted read-only names a writable one."""
    steps = assistant_setup(assistant) + [
        "proxmox-auto-install-assistant validate-answer /work/answer.toml",
        f"proxmox-auto-install-assistant prepare-iso {source} --fetch-from iso --answer-file /work/answer.toml "
        f"--on-first-boot /work/first-boot.sh --output /work/{output}" + (f" --tmp {staging}" if staging else ""),
    ]
    if inspect_to:
        steps.append(f"proxmox-auto-install-assistant inspect-iso /work/{output} --show-sensitive > /work/{inspect_to}")
    steps.append(f'chown "$HOST_IDS" /work/{output}' + (f" /work/{inspect_to}" if inspect_to else ""))
    return " && ".join(steps)


def assistant_setup(assistant, packages=("ca-certificates", "curl", "xorriso")):
    """The container's first steps: its packages, the Proxmox repository with its checked keyring, the pinned
    assistant. The iso stage's recipe and the stick's release recipe (stick.release_script) both start with them."""
    a = assistant
    return [
        "set -eu",
        "apt-get update -qq",
        f"apt-get install -y -qq --no-install-recommends {' '.join(packages)} >/dev/null",
        f"curl -fsSL -o /usr/share/keyrings/proxmox-archive-keyring.gpg {a['keyring_url']}",
        f"echo '{a['keyring_sha256']}  /usr/share/keyrings/proxmox-archive-keyring.gpg' | sha256sum -c --quiet",
        f"printf 'Types: deb\\nURIs: {a['repository']}\\nSuites: {a['suite']}\\nComponents: {a['component']}\\n"
        "Signed-By: /usr/share/keyrings/proxmox-archive-keyring.gpg\\n' > /etc/apt/sources.list.d/proxmox.sources",
        "apt-get update -qq",
        f"apt-get install -y -qq --no-install-recommends proxmox-auto-install-assistant={a['package_version']} >/dev/null",
    ]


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
    """The sanitized manifest: digests and pins; no secret, serial, MAC or address, hashed or not (a hash of a MAC or a
    short serial is reversed by trying them all: the plan digest binds the identities instead)."""
    b = plan["bound"]
    return {
        "schema": MANIFEST_SCHEMA,
        "generator": __version__,
        "made": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "valid_until": plan["valid_until"],
        "plan_digest": plan["digest"],
        "netbox_device_id": b["netbox_device_id"],
        "asset_tag": b["asset_tag"],
        "profile": document["profile"],
        "artifact": {"file": iso_path.name, "sha256": sha256_file(iso_path), "bytes": iso_path.stat().st_size},
        "source_iso": {"release": settings["iso"]["release"], "sha256": settings["iso"]["sha256"]},
        "answer_sha256": plan["digests"]["answer"],
        "assistant": plan["digests"]["assistant"],
        "assistant_recipe": plan["digests"]["assistant_recipe"],
        "embedded_answer_verified": True,
        "disposal": "sensitive (password hash, public keys): keep it in the work directory or on the USB stick only; "
                    "never publish it; delete it and wipe the stick once the installation is accepted or the plan "
                    "expires",
    }


# The assistant's container is named for its run's own directory: a caller whose build was interrupted (the child
# killed, the container still running) finds the run-* directory and removes the container by that name first.
CONTAINER_PREFIX = "doku-proxmox-iso-"


def container_name(box):
    return CONTAINER_PREFIX + Path(box).name


def artifacts(document):
    """The files of an earlier build in the work directory: they describe one plan and go when another replaces it."""
    return (f"{document['target']['name']}-installer.iso", "manifest.json")


def discard(workdir, document):
    for name in artifacts(document):
        (Path(workdir) / name).unlink(missing_ok=True)


def build(document, plan, answer_text, first_boot, settings, workdir, source_iso, engine, run, env=None, now=None):
    """The ISO for a verified plan (plan.verify done by the caller, which passes the saved plan). Returns (iso path,
    manifest). Each run gets a fresh directory of its own as the container's /work (the answer, the first-boot script,
    the ISO and the read-back; never the plan or the input), removed when the run ends: a container still running after
    an interrupted build writes only into that removed directory. The ISO is moved to its final name only once its
    embedded answer is the planned one, and removed again if the manifest cannot be written, so no failure leaves an
    ISO without its manifest. env: the engine's environment (the caller leaves the password out)."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    workdir = Path(workdir)
    name = document["target"]["name"]
    final, partial, inspected = f"{name}-installer.iso", f"partial-{name}-installer.iso", "embedded-answer.txt"
    # Whatever an earlier run left: its ISO and manifest describe another build.
    for stale in (final, partial, inspected, "manifest.json"):
        (workdir / stale).unlink(missing_ok=True)
    if sha256_file(source_iso) != settings["iso"]["sha256"]:
        raise Refused(f"{Path(source_iso).name}: its sha256 differs from the pinned one; not used")
    # Kept beside the plan for inspection; the container gets its own copies.
    write_private(workdir / "answer.toml", answer_text.encode())
    write_private(workdir / "first-boot.sh", first_boot, 0o700)
    source = Path(source_iso).resolve()
    # The source is mounted read-only: prepare-iso stages its copy in this run's directory, removed with it.
    script = assistant_script(settings["assistant"], f"/source/{source.name}", partial, inspect_to=inspected,
                              staging=STAGING)
    box = Path(tempfile.mkdtemp(prefix="run-", dir=workdir))  # mode 0700
    try:
        write_private(box / "answer.toml", answer_text.encode())
        write_private(box / "first-boot.sh", first_boot, 0o700)
        # The official ISO read-only from its cache, this run's directory read-write.
        result = run([engine, "run", "--rm", "--name", container_name(box), "-e", f"HOST_IDS={os.getuid()}:{os.getgid()}", "-v",
                      f"{source.parent}:/source:ro", "-v", f"{box.resolve()}:/work", settings["assistant"]["image"],
                      "sh", "-c", script], env=env)
        if result.returncode != 0 or not (box / partial).exists():
            raise Refused("the assistant failed: no ISO is kept (answer.toml stays in the work directory for inspection)")
        try:
            text = (box / inspected).read_text()
        except OSError:
            raise Refused("inspect-iso wrote nothing to compare: no ISO is kept") from None
        if embedded_answer(text) != tomllib.loads(answer_text):
            raise Refused("the answer embedded in the ISO is not the planned one: no ISO is kept")
        (box / partial).chmod(0o600)
        (box / partial).rename(workdir / final)
    finally:
        shutil.rmtree(box, ignore_errors=True)
    iso_path = workdir / final
    try:
        record = manifest(document, plan, iso_path, settings, now)
        write_private(workdir / "manifest.json", (json.dumps(record, indent=2, sort_keys=True) + "\n").encode())
    except BaseException:
        discard(workdir, document)
        raise
    return iso_path, record
