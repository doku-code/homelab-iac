"""One authorization for the official installer's network fetch (#1237, brief 5611): the plan's answer, released once.

The network-authorize stage runs behind the iso stage's gate (cli.authorized: the saved plan is the one the input and
profile give now, and its digest is the one the operator authorized). It then needs:
- a profile of one ext4 disk, and exactly one target disk in the input;
- the machine's observation, at most max_age old, that agrees with the input: the same identity (identity.py), every
  disk once with its size and signatures, no other disk, the management card (tui.model.agreement);
and makes the bundle the provisioning VM's answer service opens (provisioning-answer.py admin open):
- the answer: the plan's, with three changes only, checked (network_answer): the root password's crypt is that of a
  throw-away password made here and forgotten at once (no real credential crosses the network; the host's own is set
  over SSH after the installation, from its crypt, checked with the notice's host keys: make provisioning-finish), the
  notice section ([post-installation-webhook]: this authorization's address and the VM's certificate fingerprint), and
  a restart instead of a power-off when done (#1237, comment 5667: nobody has to be at the machine; the USB path keeps
  its power-off, settings.yaml says why);
- the authorization: what selects it (every card the plan binds, the serial and UUID when the plan has them), the
  plan's release, its digest, the answer's SHA-256, a short validity, and the plan's disks to clear
  (deployment_input.cleared: each excluded disk the input marks, by its pin and size, each found exactly once in the
  observation). The live system fetches that list from the answer service just before it starts the installer, over
  HTTPS pinned to the same certificate as the answer, under the same authorization (provisioning-clear.py).
The answer is validated by the pinned assistant (validate-answer) before it leaves."""
import base64
import datetime
import hashlib
import os
import re
import shutil
import tempfile
import tomllib
import types
from pathlib import Path

from . import Refused, answer, deployment_input, iso, observation, stick
from .tui import model

SCHEMA = "doku.network-authorization/1"
STAMP = "%Y-%m-%dT%H:%M:%SZ"
FINGERPRINT = re.compile(r"([0-9A-F]{2}:){31}[0-9A-F]{2}")
SERVER = re.compile(r"[0-9]{1,3}(\.[0-9]{1,3}){3}")
VALIDITY = datetime.timedelta(hours=1)
MAX_VALIDITY = datetime.timedelta(hours=4)  # the service's own limit
OBSERVATION_AGE = datetime.timedelta(hours=24)
CLOCK_SKEW = datetime.timedelta(minutes=10)
WEBHOOK = "post-installation-webhook"


def stamp(moment):
    return moment.strftime(STAMP)


def checked_profile(document, settings):
    profile = settings["deployment_profiles"][document["profile"]]
    targets = [d for d in document["disks"] if d["role"] == "target"]
    if profile.get("filesystem") != "ext4" or profile.get("disks") != 1 or len(targets) != 1:
        raise Refused(f"profile {document['profile']}: the network installation takes exactly one ext4 target disk")
    return profile


def checked_observation(document, seen, now, max_age):
    """The observation agrees with the input and is recent, or Refused with every reason."""
    observation.check(seen)
    observation.usable(seen)
    try:
        finished = datetime.datetime.strptime(seen["session"]["finished"], STAMP).replace(tzinfo=datetime.timezone.utc)
    except (KeyError, TypeError, ValueError):
        raise Refused("the observation has no readable finishing time") from None
    if not now - max_age <= finished <= now + CLOCK_SKEW:
        raise Refused(f"the observation finished at {stamp(finished)}: older than {max_age} (or ahead of this clock); "
                      "discover the machine again")
    reasons = model.agreement(document, seen, types.SimpleNamespace(stick=None))
    if reasons:
        raise Refused("the observation does not show the input's machine and disks: " + "; ".join(reasons))


def clear_list(document, seen):
    """The plan's disks to clear, each found exactly once in the observation by its pin, with the plan's size, not
    removable; Refused otherwise (the observation was read at most max_age ago, and agrees with the input)."""
    found = []
    for entry in deployment_input.cleared(document):
        same = [d for d in seen.get("storage") or [] if isinstance(d.get("udev"), dict)
                and str(d["udev"].get(entry["property"], "")).casefold() == entry["value"].casefold()]
        if len(same) != 1 or same[0].get("size_bytes") != entry["size_bytes"] or same[0].get("removable") is not False:
            raise Refused(f"the disk to clear {entry['property']}={entry['value']} is not exactly one fixed disk of "
                          f"{entry['size_bytes']} bytes in the observation ({len(same)} found): nothing is authorized")
        found.append(entry)
    return found


def match_of(document):
    """What selects the authorization: every card the plan binds (the management card, and the wired cards of an
    identity by components), the serial and UUID when the identity has them. Identifiers select, never authenticate."""
    identity = document["target"]["identity"]
    management = [c["mac"] for c in document["network"]["interfaces"] if c["management"]]
    if len(management) != 1:
        raise Refused("the input names no single management card")
    match = {"macs": sorted(set(management) | set(identity.get("wired_macs", [])))}
    match.update({k: identity[k] for k in ("system_serial", "system_uuid") if k in identity})
    return match


def throwaway_hash(run=None):
    """The crypt of a password nobody keeps: made, hashed and dropped here (the salt random too)."""
    # os.urandom, not the secrets module: a test directory on sys.path may hold a module of that name.
    salt = base64.b64encode(os.urandom(12), altchars=b"./").decode()
    return answer.hash_password(base64.urlsafe_b64encode(os.urandom(32)).decode(), salt, run)


def network_answer(plan_text, password_hash, url, fingerprint):
    """The plan's answer with its crypt replaced, the notice section added and a restart when done; checked to differ in
    nothing else."""
    text, replaced = re.subn(r'^root-password-hashed = "[^"\n]*"$', f"root-password-hashed = {answer.quoted(password_hash)}",
                             plan_text, flags=re.M)
    if replaced != 1:
        raise Refused("the plan's answer holds no single root-password crypt")
    text, replaced = re.subn(r'^reboot-mode = "(power-off|reboot)"$', 'reboot-mode = "reboot"', text, flags=re.M)
    if replaced != 1:
        raise Refused("the plan's answer holds no single reboot mode")
    text = text.rstrip("\n") + f"\n\n[{WEBHOOK}]\nurl = {answer.quoted(url)}\ncert-fingerprint = {answer.quoted(fingerprint)}\n"
    before, after = tomllib.loads(plan_text), tomllib.loads(text)
    webhook = after.pop(WEBHOOK)
    restart = after["global"].get("reboot-mode")
    for parsed in (before, after):
        parsed["global"].pop("root-password-hashed")
        parsed["global"].pop("reboot-mode", None)
    if (WEBHOOK in before or before != after or webhook != {"url": url, "cert-fingerprint": fingerprint}
            or restart != "reboot"):
        raise Refused("the network answer differs from the plan's in more than the crypt, the notice and the restart")
    return text


def validate(text, settings, workdir, engine, run, env=None):
    """validate-answer of the pinned assistant on the answer, in its container; the answer only in a private,
    read-only mounted directory, removed at the end."""
    box = Path(tempfile.mkdtemp(prefix="validate-", dir=workdir))
    try:
        iso.write_private(box / "answer.toml", text.encode())
        script = " && ".join(iso.assistant_setup(settings["assistant"], ("ca-certificates", "curl"))
                             + ["proxmox-auto-install-assistant validate-answer /work/answer.toml"])
        result = stick.run_container(engine, run, box, [(box.resolve(), "/work", "ro")], settings["assistant"]["image"],
                                     script, env)
        if result.returncode != 0:
            raise Refused("the assistant's validate-answer refused the network answer")
    finally:
        shutil.rmtree(box, ignore_errors=True)


def authorization(document, verified, plan_text, seen, settings, now, *, server, fingerprint, valid=VALIDITY,
                  max_age=OBSERVATION_AGE, run=None):
    """The bundle {authorization, answer} for the answer service, or Refused. verified: the plan cli.authorized
    returned (the gate already passed); plan_text: its answer."""
    if not SERVER.fullmatch(server or ""):
        raise Refused("--server: the provisioning VM's IPv4 address")
    if not FINGERPRINT.fullmatch(fingerprint or ""):
        raise Refused("--cert-fingerprint: the VM certificate's SHA-256 fingerprint, AA:BB:… (32 pairs, upper case)")
    if not datetime.timedelta(minutes=5) <= valid <= MAX_VALIDITY:
        raise Refused(f"the validity is between 5 minutes and {MAX_VALIDITY}")
    checked_profile(document, settings)
    checked_observation(document, seen, now, max_age)
    if hashlib.sha256(plan_text.encode()).hexdigest() != verified["digests"]["answer"]:
        raise Refused("the answer is not the authorized plan's")
    record_id = os.urandom(16).hex()
    text = network_answer(plan_text, throwaway_hash(run), f"https://{server}/installed/{record_id}", fingerprint)
    release, _, isorelease = settings["iso"]["release"].partition("-")
    record = {"schema": SCHEMA, "id": record_id, "device": document["host"]["hostname"], "match": match_of(document),
              "iso": {"release": release, "isorelease": isorelease}, "plan_digest": verified["digest"],
              "answer_sha256": hashlib.sha256(text.encode()).hexdigest(), "created": stamp(now),
              "expires": stamp(now + valid), "clear": clear_list(document, seen)}
    return {"authorization": record, "answer": text}
