"""Stages as separate commands, explicit paths, no site value:

  python -m doku_proxmox_bootstrap check-observation --observation O
  python -m doku_proxmox_bootstrap check-input --settings S --input I
  python -m doku_proxmox_bootstrap plan        --settings S --input I --workdir W
  python -m doku_proxmox_bootstrap iso         --settings S --input I --workdir W --source-iso ISO --authorized-digest D
  python -m doku_proxmox_bootstrap release     --settings S --workdir R --source-iso ISO [--answer-url U --cert-fingerprint F]
  python -m doku_proxmox_bootstrap network-authorize --settings S --input I --workdir W --authorized-digest D
                                               --observation O --server A --cert-fingerprint F [--valid-minutes M]
  python -m doku_proxmox_bootstrap stick       --settings S --input I --workdir W --release R/release --live-iso L
                                               --authorized-digest D [--serial-console]
  python -m doku_proxmox_bootstrap envelope    --settings S --input I --workdir W --authorized-digest D --decision REF
                                               --valid-hours H [--candidate ID=FP,FP ...] [--card MAC ...]
  python -m doku_proxmox_bootstrap bundle      --settings S --input I --workdir W --authorized-digest D
  python -m doku_proxmox_bootstrap onsite-bundle --settings S --intent N --workdir W --decision REF [--valid-hours H]
                                               [--authorized-digest D]
  python -m doku_proxmox_bootstrap media-stick --settings S --workdir W --release R/release --live-iso L
                                               [--bundle W/bundle/HOST ...] [--name N] [--serial-console]
  python -m doku_proxmox_bootstrap tui         --settings S --observation O [--input I --envelope E --answer A]
                                               [--stick ID] [--collect] --out D

onsite-bundle (#1236, comment 5546) makes one named host's bundle for on-site selection, in two steps: the first makes
the doku.onsite-authorization/1 of the intent N (a deployment input without its hardware: no serial, UUID, disk or
MAC) and the decision REF, valid H hours (default 24, at most 72), keeps it in W/onsite/HOST-pending.json, which is
not an authorization, and prints what it permits (MAY BE ERASED: the one disk chosen on the console) and its digest;
the second, given that digest as --authorized-digest after the operator authorized it, makes it again with the
pending one's times, compares, and writes W/bundle/HOST: the authorization, the settings as JSON and the root
password's crypt (the password from the variable the intent's secret reference names; never printed).

check-observation checks a doku.hardware-observation/1 (the collector's output) and prints what the operator chooses
the target disk from. check-input reads nothing secret. plan and iso need the root password in the environment variable the input's secret
reference names (`secrets.root_password.key`; the caller injects it from Phase) and never print it. plan writes
plan.json and plan.txt; iso refuses unless D is the digest the operator authorized and it is the digest of plan.json
and of the plan the same inputs give now (unaltered, not expired), then writes the ISO and manifest.json.
release prepares one Proxmox VE release for the single stick (#1236; no secret, once per release and first-boot
script) into R/release; with --answer-url and --cert-fingerprint, the network installation's release instead (#1237:
the installer fetches its answer from U over HTTPS pinned to F; no secret, one for every machine).
network-authorize, behind the iso stage's gate, writes W/network-authorization.json, the bundle the provisioning VM's
answer service opens (network.py): the plan's answer with a throw-away password's crypt and the notice section,
validated by the assistant, for the machine the observation O shows (at most 24 hours old, agreeing with the input),
valid M minutes (default 60, at most 240) from now; sensitive, removed once sent. stick checks the plan as iso does and writes W/<target>-stick.img, the stick with this plan's
answer and its one-time flag, and its manifest (stick.py). envelope is the controller side's, behind the same gate as
stick: it writes W/envelope.json, the doku.authorization-envelope/1 of the operator's decision REF for this input
(envelope.py): the input's target the first candidate, --candidate adds a disk of the input with every fingerprint it
holds approved for destruction (ID=, with nothing after it, for an empty disk), --card another card of the input; valid
H hours from now, never beyond the input's plan. It holds serials and disk identities: keep W private.
bundle, behind the same gate and W/envelope.json (this plan's, open now), writes W/bundle/HOST: the input, the envelope,
the settings as JSON and the root password's crypt, never the password (sensitive: keep W private). media-stick writes
W/N.img, the single-media stick (#1236 increment 3): no answer and no flag; its live system starts the launcher
(launch.sh, media.py), which discovers, offers the one bundle naming the observed machine on the console, and whose boot
step checks the handoff again before it arms the installer once. Without --bundle it is the universal stick: it holds no
credential and only discovers and reports.
tui is the console on the machine itself (tui/): the observation O, the input I and its envelope E, the crypt of the
root password read from the input's answer file A (never shown), the stick's udev identity ID; it opens nothing,
creates no envelope and asks for no secret. r and the handoff read the hardware again: with --collect by running the
collector, otherwise by reading O again (run the collector first). w writes D/session-report.txt; the confirmed
handoff writes the derived input, its answer, its plan and the report into D/handoff (0700, files 0600).
Exit codes: 0 done, 1 refused, 2 usage.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import Refused, answer, collector, deployment_input, envelope, hardware, iso, network, observation, plan, stick, validation
from . import identity as machine

FIRST_BOOT = Path(__file__).resolve().parent / "first-boot.sh"
SHA256 = re.compile(r"[0-9a-f]{64}")


def check_settings(settings):
    """The site's settings: the ISO and assistant pins, the plan's validity, the deployment and hardware profiles."""
    try:
        i, a = settings["iso"], settings["assistant"]
        release = i["release"]
        if i["product"] != "proxmox-ve" or not re.fullmatch(r"[0-9]+\.[0-9]+-[0-9]+", release):
            raise Refused("settings.iso: product proxmox-ve and a release like 9.3-1")
        if not i["url"].startswith("https://") or i["url"].rsplit("/", 1)[-1] != f"proxmox-ve_{release}.iso":
            raise Refused(f"settings.iso.url: an https URL of proxmox-ve_{release}.iso")
        if not SHA256.fullmatch(i["sha256"]) or not SHA256.fullmatch(a["keyring_sha256"]):
            raise Refused("settings: the ISO and keyring checksums are SHA-256 hex digests")
        if not re.fullmatch(r"[^@\s]+@sha256:[0-9a-f]{64}", a["image"]):
            raise Refused("settings.assistant.image: pinned by digest")
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", a["package_version"]):
            raise Refused("settings.assistant.package_version: an exact version")
        for key in ("keyring_url", "repository", "suite", "component"):
            if not re.fullmatch(r"[A-Za-z0-9:/._-]+", a[key]):
                raise Refused(f"settings.assistant.{key}: a plain URL or word")
        if "live" in settings:
            check_live(settings["live"])
        if "stick" in settings:
            stick.check_loaders(settings["stick"])
        answer.check_profiles(settings["deployment_profiles"])
        validation.check_validation_only(settings["deployment_profiles"])
        hardware.check_profiles(settings["hardware_profiles"], settings["deployment_profiles"])
        settings["plan_validity_days"]
    except (KeyError, TypeError) as error:
        raise Refused(f"settings: missing or malformed ({error})") from None
    return settings


def check_live(live):
    """The live-stick discovery's image pins (settings.live, optional for the installer's own commands)."""
    try:
        if (not re.fullmatch(r"https://[A-Za-z0-9./_-]+/debian-live-[0-9.]+-amd64-standard\.iso", live["url"])
                or not SHA256.fullmatch(live["sha256"])):
            raise Refused("settings.live: an https URL of a Debian live standard image and its SHA-256")
        for key in ("kernel", "initrd"):
            if not re.fullmatch(r"/live/[A-Za-z0-9.+_-]+", live[key]):
                raise Refused(f"settings.live.{key}: a file under /live of the image")
        if not re.fullmatch(r"[A-Za-z0-9_.=${} -]+", live["parameters"]) or "boot=live" not in live["parameters"].split():
            raise Refused("settings.live.parameters: the menu entry's kernel parameters, boot=live among them")
    except (KeyError, TypeError) as error:
        raise Refused(f"settings.live: missing or malformed ({error})") from None
    return live


def load_settings(path):
    import yaml  # here only: the stick's live system has no PyYAML and reads the settings as JSON (media.py)
    return check_settings(yaml.safe_load(Path(path).read_text()))


def checked(args):
    settings = load_settings(args.settings)
    document = deployment_input.check(deployment_input.load(args.input), settings["deployment_profiles"], settings["iso"]["release"])
    return settings, document


def rendered(settings, document):
    """The answer file and the plan the inputs give now: the same function for plan and iso."""
    key = document["secrets"]["root_password"]["key"]
    password = os.environ.get(key)
    if not password:
        ref = document["secrets"]["root_password"]
        raise Refused(f"{key} is not in the environment: run under the secret store's runner for {ref['path']} "
                      "(the secrets stage creates it)")
    profile = settings["deployment_profiles"][document["profile"]]
    text = answer.render(document, profile, answer.hash_password(password, answer.salt(document)))
    first_boot = FIRST_BOOT.read_bytes()
    return text, first_boot, plan.build(document, text, first_boot, settings), profile


def private_dir(path):
    path = Path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def identified(seen):
    """How the observation identifies the machine (identity.py), or why it cannot: words, no value."""
    try:
        return machine.describe(observation.identity(seen))
    except Refused as refusal:
        return f"NOTHING: {refusal}"


def summary(seen):
    """What a person reads to choose the target and approve signatures: identities, sizes, signatures, cards."""
    # Every value below came from the observed machine: each is cleaned before it is formatted (observation.printable),
    # so none moves the cursor or forges a line ("usable for planning: yes" included).
    p = observation.printable
    system = seen["identity"]["system"]
    lines = [f"observation {p(seen['session']['id'])} of {p(seen['session']['finished'])} "
             f"({observation.digest(seen)[:16]}…): {p(system['manufacturer'] or '?')} {p(system['product'] or '?')}",
             f"  system serial {'read' if system['serial'] else 'NOT READ'}, UUID {'read' if system['uuid'] else 'NOT READ'};"
             f" boot {p(seen['boot']['mode'])}, secure boot {p(seen['boot']['secure_boot'])}",
             f"  identified by {identified(seen)}",
             "disks (every one goes into the deployment input, as target or excluded):"]
    for d in seen["storage"]:
        identity = next((f"{k}={p(d['udev'][k])}" for k in observation.FILTER_KEYS if k in d["udev"]), "NO IDENTITY")
        if d["signatures"] is None:
            signed = "NOT READ (contents unknown)"
        else:
            signed = ", ".join(f"{p(s['kind'])} {p(s['fingerprint'][:12])}" for s in d["signatures"]) or "none recognised"
        removable = {True: ", removable", None: ", removable UNKNOWN"}.get(d["removable"], "")
        lines.append(f"  {p(d['name_kernel'])}: {p(d['kind'])}, {d['size_bytes'] / 1e9:.1f} GB, {identity}"
                     f"{removable}; signatures: {signed}")
    lines.append("network cards:")
    for c in seen["network"]:
        speed, carrier = c["link"]["speed_mbps"], c["link"]["carrier"]
        mac = (f"permanent MAC {p(c['mac_permanent'])}" if c["mac_permanent"] else
               f"current MAC {p(c['mac_current'])} (permanent UNKNOWN)")
        lines.append(f"  {p(c['name_kernel'])}: {mac}{' (wireless)' if c['wireless'] else ''}, "
                     f"{ {True: 'carrier', False: 'no carrier', None: 'carrier unknown'}[carrier]}"
                     + (f", {p(speed)} Mb/s" if speed else ""))
    codes = sorted({p(a["code"]) for a in seen["anomalies"]})
    lines.append(f"anomalies: {len(seen['anomalies'])}" + (f" ({', '.join(codes)})" if codes else ""))
    found = observation.problems(seen)  # cleaned per value there
    lines.append("usable for planning: " + ("yes" if not found else "NO:\n  " + "\n  ".join(found)))
    return "\n".join(lines) + "\n"


def command_check_observation(args):
    """The summary of any well-formed observation; exit 1 (Refused) when it cannot be planned on."""
    seen = observation.check(deployment_input.load(args.observation))
    print(summary(seen), end="")
    observation.usable(seen)


def command_check_input(args):
    _, document = checked(args)
    print(f"{args.input}: a valid {deployment_input.SCHEMA_ID} for {document['target']['name']} "
          f"(sha256 {deployment_input.digest(document)})")


def command_plan(args):
    settings, document = checked(args)
    _, _, made, profile = rendered(settings, document)
    workdir = private_dir(args.workdir)
    try:
        previous = json.loads((workdir / "plan.json").read_text()).get("digest")
    except (OSError, ValueError, AttributeError):
        previous = None
    if previous != made["digest"]:
        iso.discard(workdir, document)  # an ISO and manifest of another plan never stay beside this one
        for name in ENVELOPE_FILES:  # nor an envelope (or one waiting for its authorization) of another plan
            (workdir / name).unlink(missing_ok=True)
        discard_bundle(workdir)  # nor a bundle, which holds that plan's envelope and the crypt (comment 5488)
    iso.write_private(workdir / "plan.json", (json.dumps(made, indent=2, sort_keys=True) + "\n").encode())
    report = plan.text(document, made, settings, profile)
    iso.write_private(workdir / "plan.txt", report.encode())
    print(report, end="")
    print(f"written: {workdir / 'plan.json'}, {workdir / 'plan.txt'}")


def authorized(args, engine=True, clears=False):
    """The iso, stick and envelope stages' gate: the saved plan is the one the inputs give now, unaltered, not expired,
    and its digest is the one the operator authorized. engine: whether the stage needs the container engine. clears:
    whether the stage clears the plan's disks to clear (the network installation only, #1237); every other stage
    refuses a plan that lists any, since it would install beside them as they are."""
    if not SHA256.fullmatch(args.authorized_digest or ""):
        raise Refused("--authorized-digest: the plan digest the operator authorized (64 hex digits)")
    settings, document = checked(args)
    if deployment_input.cleared(document) and not clears:
        raise Refused("the input lists disks to clear: only the network installation clears them (make "
                      "provisioning-authorize); for this stage, remove `clear` from the input and plan again")
    text, first_boot, current, _ = rendered(settings, document)
    workdir = private_dir(args.workdir)
    saved = workdir / "plan.json"
    if not saved.exists():
        raise Refused(f"{saved}: no plan: run the plan stage and have its digest authorized first")
    verified = plan.verify(json.loads(saved.read_text()), current)
    if args.authorized_digest != verified["digest"]:
        raise Refused(f"the authorized digest {args.authorized_digest} is not this plan's ({verified['digest']}): "
                      "an authorization covers one plan; have this one authorized or plan what was authorized")
    # The engine's client never holds the password (it is not passed into the container either).
    env = {k: v for k, v in os.environ.items() if k != document["secrets"]["root_password"]["key"]}
    return settings, document, text, first_boot, verified, workdir, engine_of(args) if engine else None, env


def engine_of(args):
    engine = args.engine or shutil.which("docker") or shutil.which("podman")
    if not engine:
        raise Refused("docker or podman is needed for the assistant")
    return engine


def command_iso(args, run=subprocess.run):
    settings, document, text, first_boot, verified, workdir, engine, env = authorized(args)
    path, record = iso.build(document, verified, text, first_boot, settings, workdir, args.source_iso, engine, run, env=env)
    print(f"{path}: sha256 {record['artifact']['sha256']} (plan {record['plan_digest']}, valid until {record['valid_until']})")
    print(f"manifest: {workdir / 'manifest.json'}; sensitive: {record['disposal']}")


def command_release(args, run=subprocess.run):
    settings = load_settings(args.settings)
    if "stick" not in settings:
        raise Refused("settings.stick: the single stick's loader pins are missing")
    workdir = private_dir(args.workdir)
    if (args.answer_url is None) != (args.cert_fingerprint is None):
        raise Refused("--answer-url and --cert-fingerprint go together (the network installation's release)")
    fetch = {"url": args.answer_url, "cert_fingerprint": args.cert_fingerprint} if args.answer_url else None
    path, record = stick.build_release(settings, workdir, args.source_iso, FIRST_BOOT.read_bytes(), engine_of(args), run,
                                       fetch=fetch)
    print(f"{path}: Proxmox VE {record['source_iso']['release']} for the single stick; "
          + ", ".join(f"{name} {v['sha256'][:12]}" for name, v in sorted(record["files"].items())))


def command_network_authorize(args, run=subprocess.run):
    settings, document, text, _, verified, workdir, engine, env = authorized(args, clears=True)
    made = network.authorization(document, verified, text, deployment_input.load(args.observation), settings,
                                 plan.utcnow(), server=args.server, fingerprint=args.cert_fingerprint,
                                 valid=datetime.timedelta(minutes=args.valid_minutes))
    network.validate(made["answer"], settings, workdir, engine, run, env)
    path = workdir / "network-authorization.json"
    iso.write_private(path, (json.dumps(made, indent=2, sort_keys=True) + "\n").encode())
    record = made["authorization"]
    print(f"{path}: authorization {record['id']} for {record['device']}, plan {record['plan_digest']}, valid until "
          f"{record['expires']}; selected by {len(record['match']['macs'])} card(s)"
          + "".join(f" and the {k.replace('system_', 'system ')}" for k in ("system_serial", "system_uuid")
                    if k in record["match"])
          + f"; clears {len(record['clear'])} excluded disk(s) before the installer starts"
          + "; sensitive: send it, then remove it")


def command_stick(args, run=subprocess.run):
    settings, document, text, first_boot, verified, workdir, engine, env = authorized(args)
    if "stick" not in settings or "live" not in settings:
        raise Refused("settings.stick and settings.live: the single stick's pins are missing")
    path, record = stick.assemble(settings, args.release, args.live_iso, text, workdir,
                                  f"{document['target']['name']}-stick", engine, run, first_boot, plan=verified,
                                  serial=args.serial_console, env=env)
    print(f"{path}: sha256 {record['image']['sha256']} (plan {record['plan_digest']}, valid until {record['valid_until']}, "
          f"armed {record['armed']})")
    print(f"manifest: {workdir / (path.stem + '.json')}; sensitive: {record['disposal']}")


def discard_bundle(workdir):
    """The work directory's bundles, removed with the plan or the envelope they were made from."""
    bundles = Path(workdir) / "bundle"
    if bundles.is_symlink():
        bundles.unlink()
    shutil.rmtree(bundles, ignore_errors=True)
    if bundles.exists():
        raise Refused(f"{bundles}: an earlier bundle could not be removed: remove it before going on")


def command_bundle(args):
    """One machine's bundle for the single-media stick (#1236 increment 3, comment 5488), behind the plan's gate and the
    envelope: workdir/bundle/<host>/ with the input, the envelope, the settings as JSON and the root password's crypt
    (never the password), private. The envelope must be this plan's and open now."""
    settings, document, text, _, verified, workdir, _, _ = authorized(args, engine=False)
    try:
        made = json.loads((workdir / ENVELOPE_FILES[0]).read_text())
    except (OSError, ValueError):
        raise Refused(f"{workdir / ENVELOPE_FILES[0]}: no envelope: run the envelope stage first") from None
    envelope.read(made, document, plan.utcnow())
    if made.get("base_plan", {}).get("digest") != verified["digest"]:
        raise Refused("the envelope is not the authorized plan's: run the envelope stage for this plan")
    crypt = CRYPT.search(text)
    if not crypt or not answer.HASH.fullmatch(crypt.group(1)):
        raise Refused("the plan's answer file holds no root-password crypt")
    try:
        files = {"input.json": document, "envelope.json": made, "settings.json": settings}
        encoded = {name: (json.dumps(value, indent=2, sort_keys=True) + "\n").encode() for name, value in files.items()}
    except (TypeError, ValueError) as error:
        raise Refused(f"the input or the settings cannot be written as JSON ({error})") from None
    name = document["host"]["hostname"]
    target = private_dir(workdir / "bundle") / name
    if target.is_symlink():
        raise Refused(f"{target}: a link, not a bundle directory")
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(mode=0o700)
    for file, data in encoded.items():
        iso.write_private(target / file, data)
    iso.write_private(target / stick.CRYPT_FILE, (crypt.group(1) + "\n").encode())
    stick.check_bundle(target, settings, plan.utcnow())
    print(f"{target}: bundle for {name}, plan {verified['digest']}, envelope {made['digest']}, valid until "
          f"{made['expires']}; sensitive: the root password's crypt, deleted from the stick once used or refused")


def command_media_stick(args, run=subprocess.run):
    """The single-media stick: no answer, no flag, no plan; the live system starts the launcher; each --bundle (the
    bundle stage's directories, checked again) on PROVDATA. Without a bundle: the universal stick, no credential."""
    settings = load_settings(args.settings)
    if "stick" not in settings or "live" not in settings:
        raise Refused("settings.stick and settings.live: the single stick's pins are missing")
    workdir = private_dir(args.workdir)
    path, record = stick.assemble(settings, args.release, args.live_iso, None, workdir, args.name, engine_of(args), run,
                                  FIRST_BOOT.read_bytes(), serial=args.serial_console, media=list(args.bundle or ()),
                                  now=plan.utcnow())  # the CLI's one clock, as every stage's
    bundles = ", ".join(record["media"]["bundles"]) or "none (the universal stick: it discovers and reports only)"
    print(f"{path}: sha256 {record['image']['sha256']}, single-media, launcher {record['media']['launcher_sums_sha256']}, "
          f"bundles {bundles}")
    print(f"manifest: {workdir / (path.stem + '.json')}; {record['disposal']}")


def candidate_arg(value):
    """ID=FP,FP (ID= alone: an empty disk): one more candidate disk and the fingerprints approved on it."""
    disk, sep, approved = value.partition("=")
    if not sep or not disk:
        raise argparse.ArgumentTypeError("ID=FP,FP: a udev identity of a disk of the input, then its fingerprints")
    return {"id": disk, "approved": [f for f in approved.split(",") if f]}


ENVELOPE_FILES = ("envelope.json", "envelope-pending.json")


def command_envelope(args):
    """The authorization envelope, behind the plan's gate. One that opens nothing beyond the authorized plan (its
    target the one candidate, its card the one card) is written at once. One that opens more is made in two steps
    (#1235 review 1, finding 5, the lead's comment 5327): the first prints what it opens (MAY BE ERASED, one line per
    candidate the plan keeps; one per extra card) and its digest, and keeps it in envelope-pending.json, which is not an
    envelope; the second, given that digest as --authorized-envelope-digest after the operator authorized it, makes it
    again from the inputs with the pending one's times, compares, and only then writes envelope.json."""
    settings, document, _, _, verified, workdir, _, _ = authorized(args, engine=False)
    if not 1 <= args.valid_hours <= 24 * 30:
        raise Refused("--valid-hours: from 1 to 720")
    pending_path, final = workdir / ENVELOPE_FILES[1], workdir / ENVELOPE_FILES[0]

    def made_at(created):
        return envelope.build(document, settings["deployment_profiles"], settings, decision=args.decision,
                              created=created, expires=created + datetime.timedelta(hours=args.valid_hours),
                              base_plan=verified, candidates=args.candidate or (), cards=args.card or ())

    def write(made):
        discard_bundle(workdir)  # a bundle holds the envelope it was made with: never one beside another envelope
        iso.write_private(final, (json.dumps(made, indent=2, sort_keys=True) + "\n").encode())
        pending_path.unlink(missing_ok=True)
        print(f"{final}: {envelope.SCHEMA} {made['digest']} for plan {verified['digest']}, "
              f"{len(made['candidate_disks'])} candidate disk(s), {len(made['management_macs'])} card(s), valid until "
              f"{made['expires']} (decision {made['decision']['reference']}); private: serials and disk identities")

    now = plan.utcnow()
    if args.authorized_envelope_digest is not None:
        if not SHA256.fullmatch(args.authorized_envelope_digest):
            raise Refused("--authorized-envelope-digest: the envelope digest the operator authorized (64 hex digits)")
        try:
            pending = json.loads(pending_path.read_text())["pending_envelope"]
            created = envelope.parse(pending["created"])
        except (OSError, ValueError, KeyError, TypeError, Refused):
            raise Refused(f"{pending_path}: no envelope waits for its authorization: run this stage without "
                          "--authorized-envelope-digest first") from None
        made = made_at(created)
        if made != pending:
            raise Refused("the envelope the inputs give now is not the one waiting (the candidates, the cards, the "
                          "decision or the validity differ): run the first step again and have its digest authorized")
        if args.authorized_envelope_digest != made["digest"]:
            raise Refused(f"the authorized digest {args.authorized_envelope_digest} is not this envelope's "
                          f"({made['digest']}): an authorization covers one envelope")
        ok, line = envelope.window(made, now)
        if not ok:
            raise Refused(f"the waiting envelope: {line}: run the first step again")
        write(made)
        return
    made = made_at(now)
    lines = envelope.opened_lines(made, document)
    if not lines:
        write(made)
        return
    final.unlink(missing_ok=True)  # a new decision is being prepared: no earlier envelope stays beside it
    discard_bundle(workdir)
    iso.write_private(pending_path, (json.dumps({"pending_envelope": made}, indent=2, sort_keys=True) + "\n").encode())
    print(f"The envelope for plan {verified['digest']} opens more than that plan (decision "
          f"{made['decision']['reference']}, valid until {made['expires']}):")
    for line in lines:
        print(f"  {line}")
    print(f"envelope digest {made['digest']}")
    print("Nothing usable is written: once the operator has authorized this envelope digest, run this stage again "
          "with the same options and --authorized-envelope-digest <digest>.")


def onsite_intent(path):
    try:
        intent = json.loads(Path(path).read_text())
    except (OSError, ValueError) as error:
        raise Refused(f"{path}: not a readable JSON document ({error.__class__.__name__})") from None
    if not isinstance(intent, dict):
        raise Refused(f"{path}: not an intent (a JSON object)")
    return intent


def command_onsite_bundle(args):
    """One named host's bundle for on-site selection, in two steps (see the module's text): nothing usable is written
    before the operator authorized the authorization's digest."""
    settings, intent, workdir = load_settings(args.settings), onsite_intent(args.intent), Path(args.workdir)
    if not 1 <= args.valid_hours <= envelope.ONSITE_MAX.total_seconds() / 3600:
        raise Refused(f"--valid-hours: from 1 to {envelope.ONSITE_MAX.total_seconds() / 3600:.0f}")
    first_boot = FIRST_BOOT.read_bytes()

    def made_at(created):
        return envelope.build_onsite(intent, settings, first_boot, decision=args.decision, created=created,
                                     expires=created + datetime.timedelta(hours=args.valid_hours))
    name = intent.get("host", {}).get("hostname") if isinstance(intent.get("host"), dict) else None
    if not isinstance(name, str) or not stick.BUNDLE_NAME.fullmatch(name):
        raise Refused("the intent names no host (host.hostname)")
    pending_path = private_dir(workdir / "onsite") / f"{name}-pending.json"
    target = private_dir(workdir / "bundle") / name
    if target.is_symlink() or pending_path.is_symlink():
        raise Refused(f"{target} or {pending_path}: a link")
    now = plan.utcnow()
    if args.authorized_digest is None:
        made = made_at(now)
        shutil.rmtree(target, ignore_errors=True)  # a new decision is being prepared: no earlier bundle stays
        if target.exists():
            raise Refused(f"{target}: an earlier bundle could not be removed: remove it before going on")
        iso.write_private(pending_path, (json.dumps({"pending_authorization": made}, indent=2, sort_keys=True)
                                         + "\n").encode())
        print(f"The on-site authorization for {name} (decision {made['decision']['reference']}) permits:")
        for line in envelope.authorization_lines(made):
            print(f"  {line}")
        print(f"authorization digest {made['digest']}")
        print("Nothing usable is written: once the operator has authorized this digest, run this stage again with the "
              "same options and --authorized-digest <digest>.")
        return
    if not SHA256.fullmatch(args.authorized_digest):
        raise Refused("--authorized-digest: the authorization digest the operator authorized (64 hex digits)")
    try:
        pending = json.loads(pending_path.read_text())["pending_authorization"]
        created = envelope.parse(pending["created"])
    except (OSError, ValueError, KeyError, TypeError, Refused):
        raise Refused(f"{pending_path}: no authorization waits: run this stage without --authorized-digest first") \
            from None
    made = made_at(created)
    if made != pending:
        raise Refused("the authorization the inputs give now is not the one waiting (the intent, the settings, the "
                      "decision or the validity differ): run the first step again and have its digest authorized")
    if args.authorized_digest != made["digest"]:
        raise Refused(f"the authorized digest {args.authorized_digest} is not this authorization's ({made['digest']})")
    envelope.read_onsite(made, settings, first_boot, now)
    key = intent["secrets"]["root_password"]["key"]
    password = os.environ.get(key)
    if not password:
        raise Refused(f"{key} is not in the environment: run under the secret store's runner for "
                      f"{intent['secrets']['root_password']['path']}")
    crypt = answer.hash_password(password, answer.onsite_salt(intent))
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(mode=0o700)
    iso.write_private(target / "envelope.json", (json.dumps(made, indent=2, sort_keys=True) + "\n").encode())
    iso.write_private(target / "settings.json", (json.dumps(settings, indent=2, sort_keys=True) + "\n").encode())
    iso.write_private(target / stick.CRYPT_FILE, (crypt + "\n").encode())
    stick.check_bundle(target, settings, now, first_boot)
    if not args.keep_pending:  # kept, the caller removes it once what it builds from the bundle exists
        pending_path.unlink()
    print(f"{target}: on-site bundle for {name}, authorization {made['digest']}, valid until {made['expires']}; "
          "sensitive: the root password's crypt, deleted from the stick once used or refused")


CRYPT = re.compile(r'^root-password-hashed = "([^"\n]*)"$', re.M)


def crypt_of(path):
    """The root password's crypt from an answer file (the plan's, on the stick): readiness only, never shown."""
    if path is None:
        return None
    found = CRYPT.findall(Path(path).read_text())
    if len(found) != 1 or not answer.HASH.fullmatch(found[0]):
        raise Refused(f"{path}: not an answer file with one root-password-hashed crypt")
    return found[0]


def observer(args, run=subprocess.run):
    """How the console reads the hardware again: the collector (--collect, as root on the machine) or the file."""
    def collect():
        try:
            result = run([sys.executable, "-I", "-B", collector.__file__], stdin=subprocess.DEVNULL,
                         capture_output=True, timeout=collector.DEADLINE + 60)
        except subprocess.TimeoutExpired:
            raise Refused(f"the collector did not finish within {collector.DEADLINE + 60} s") from None
        except OSError as error:
            raise Refused(f"the collector could not be started ({error.__class__.__name__})") from None
        if result.returncode != 0:
            raise Refused(f"the collector failed (exit {result.returncode})")
        try:
            return observation.check(json.loads(result.stdout))
        except ValueError:
            raise Refused("the collector's output is not a JSON document") from None

    def reread():
        return observation.check(deployment_input.load(args.observation))
    return collect if args.collect else reread


def command_tui(args, run=subprocess.run, loop=None):
    from .tui import app, model
    # Before any file is read (#1235 review 2, N1): what an earlier session handed off proves nothing about this one,
    # and a start refused for any reason leaves none of it.
    try:
        out = private_dir(args.out)
    except OSError as error:
        raise Refused(f"--out: the directory cannot be made private ({error.strerror or error.__class__.__name__}): "
                      "an old handoff in it may remain") from None
    handoff = model.FileHandoff(out / "handoff")
    handoff.clear()
    settings = load_settings(args.settings)
    base = deployment_input.load(args.input) if args.input else None
    found = deployment_input.load(args.envelope) if args.envelope else None
    if found is not None and base is None:
        raise Refused("--envelope: it authorizes choices on an input: give --input too")
    context = model.Context(settings=settings, first_boot=FIRST_BOOT.read_bytes(), base=base, envelope=found,
                            password_hash=crypt_of(args.answer), stick=args.stick)
    session = model.start(context, observation.check(deployment_input.load(args.observation)), plan.utcnow())
    environment = app.Environment(clock=plan.utcnow, observe=observer(args, run), deliver=handoff,
                                  report_path=out / "session-report.txt", void=handoff.clear)
    last = (loop or app.main)(session, environment)
    print(f"plan {last.plan['digest'] if last.plan else 'none'}, confirmed {last.confirmed or 'no'}; "
          f"{len(last.requests)} request(s) for the controller")


def parser():
    p = argparse.ArgumentParser(prog="doku_proxmox_bootstrap", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("check-observation").add_argument("--observation", required=True, type=Path)
    for name in ("check-input", "plan", "iso", "stick", "envelope", "bundle"):
        s = sub.add_parser(name)
        s.add_argument("--settings", required=True, type=Path)
        s.add_argument("--input", required=True, type=Path)
        if name != "check-input":
            s.add_argument("--workdir", required=True, type=Path)
        if name == "iso":
            s.add_argument("--source-iso", required=True, type=Path)
        if name == "stick":
            s.add_argument("--release", required=True, type=Path, help="the release stage's directory")
            s.add_argument("--live-iso", required=True, type=Path, help="the pinned Debian live image")
            s.add_argument("--serial-console", action="store_true", help="menus and kernels on ttyS0 as well")
        if name in ("iso", "stick"):
            s.add_argument("--engine", help="the container engine (default: docker, else podman)")
        if name in ("iso", "stick", "envelope", "bundle"):
            s.add_argument("--authorized-digest", help="the plan digest the operator authorized (required)")
        if name == "envelope":
            s.add_argument("--decision", required=True, help="where the operator's decision is recorded")
            s.add_argument("--valid-hours", required=True, type=int)
            s.add_argument("--candidate", action="append", type=candidate_arg, help="ID=FP,FP: one more candidate disk")
            s.add_argument("--card", action="append", help="one more card allowed for the management address")
            s.add_argument("--authorized-envelope-digest", help="the envelope digest the operator authorized (the "
                                                                "second step, for an envelope that opens more)")
    s = sub.add_parser("onsite-bundle")
    s.add_argument("--settings", required=True, type=Path)
    s.add_argument("--intent", required=True, type=Path, help="the host's intent: a deployment input without hardware")
    s.add_argument("--workdir", required=True, type=Path)
    s.add_argument("--decision", required=True, help="where the operator's decision is recorded")
    s.add_argument("--valid-hours", type=int, default=int(envelope.ONSITE_DEFAULT.total_seconds() // 3600))
    s.add_argument("--authorized-digest", help="the authorization digest the operator authorized (the second step)")
    s.add_argument("--keep-pending", action="store_true",
                   help="keep the pending authorization after the bundle is made (the caller removes it)")
    s = sub.add_parser("media-stick")
    s.add_argument("--settings", required=True, type=Path)
    s.add_argument("--workdir", required=True, type=Path)
    s.add_argument("--release", required=True, type=Path, help="the release stage's directory")
    s.add_argument("--live-iso", required=True, type=Path, help="the pinned Debian live image")
    s.add_argument("--bundle", action="append", type=Path, help="a bundle stage's directory (none: the universal stick)")
    s.add_argument("--name", default="media-stick", help="the image's name (default: media-stick)")
    s.add_argument("--serial-console", action="store_true", help="menus and kernels on ttyS0 as well")
    s.add_argument("--engine", help="the container engine (default: docker, else podman)")
    s = sub.add_parser("release")
    s.add_argument("--settings", required=True, type=Path)
    s.add_argument("--workdir", required=True, type=Path)
    s.add_argument("--source-iso", required=True, type=Path)
    s.add_argument("--engine", help="the container engine (default: docker, else podman)")
    s.add_argument("--answer-url", help="the network installation's answer address (https://<VM>/answer)")
    s.add_argument("--cert-fingerprint", help="the answer service's certificate SHA-256 fingerprint")
    s = sub.add_parser("network-authorize")
    for name in ("--settings", "--input", "--workdir", "--observation"):
        s.add_argument(name, required=True, type=Path)
    s.add_argument("--authorized-digest", help="the plan digest the operator authorized (required)")
    s.add_argument("--server", required=True, help="the provisioning VM's address")
    s.add_argument("--cert-fingerprint", required=True, help="its certificate's SHA-256 fingerprint")
    s.add_argument("--valid-minutes", type=int, default=60)
    s.add_argument("--engine", help="the container engine (default: docker, else podman)")
    s = sub.add_parser("tui")
    s.add_argument("--settings", required=True, type=Path)
    s.add_argument("--observation", required=True, type=Path)
    s.add_argument("--input", type=Path, help="the deployment input (without it: review only)")
    s.add_argument("--envelope", type=Path, help="the doku.authorization-envelope/1 of the input")
    s.add_argument("--answer", type=Path, help="the input's answer file: the crypt it holds (never shown)")
    s.add_argument("--stick", help="a udev identity of the provisioning stick (ID_SERIAL and the like)")
    s.add_argument("--collect", action="store_true", help="read the hardware again with the collector")
    s.add_argument("--out", required=True, type=Path, help="the private directory of the report and the handoff")
    return p


def main(argv=None, run=subprocess.run):
    args = parser().parse_args(argv)
    try:
        if args.command == "check-observation":
            command_check_observation(args)
        elif args.command == "check-input":
            command_check_input(args)
        elif args.command == "plan":
            command_plan(args)
        elif args.command == "iso":
            command_iso(args, run)
        elif args.command == "release":
            command_release(args, run)
        elif args.command == "network-authorize":
            command_network_authorize(args, run)
        elif args.command == "envelope":
            command_envelope(args)
        elif args.command == "bundle":
            command_bundle(args)
        elif args.command == "onsite-bundle":
            command_onsite_bundle(args)
        elif args.command == "media-stick":
            command_media_stick(args, run)
        elif args.command == "tui":
            command_tui(args, run)
        else:
            command_stick(args, run)
    except Refused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    return 0
