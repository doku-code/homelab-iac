"""The single-media flow on the stick's own live system (#1236 increment 3; the lead's decisions, comment 5488).

Our GRUB menu boots the pinned Debian live image unmodified, with `systemd.run=` naming the launcher on PROVLIVE
(doku/launch): the system boots into that one unit instead of its default target, so nothing else of the live system
starts (no getty, no network). The launcher checks itself and this package against doku/SHA256SUMS before any of it
runs, then runs main() as root on the console; a launcher or a main() that fails says why there and leaves the operator
a shell, never goes on. The check finds a damaged or incomplete copy; it is no signature: whoever can write the stick
can write both.

At every boot, in this order:

1. The stick (review 1, finding 1): the disk of the partition live-boot's findiso mounted, which must be its PROVLIVE
   and the partition GRUB started from (doku.partuuid= on the command line), that disk removable USB (live-boot's
   live-media=removable-usb examined no other), its partitions by number with exactly stick.PARTITIONS' labels, and no
   other disk carrying one of those labels or the same file-system or partition UUIDs (a copy of a stick image on an
   internal disk or a second stick). All read from one listing before any mount; no other disk is mounted. PROVBOOT and
   PROXMOX-AIS (FAT) and PROVDATA (ext4) are mounted nosuid,nodev,noexec under /run/doku.
2. Housekeeping: an answer file on PROXMOX-AIS is removed, and a one-time flag found still set is cleared. At a live
   boot neither is in force (the menu clears the flag before it starts the installer), so a second boot after a
   finished or an interrupted installation never installs again without a new confirmation.
3. The boot step, when PROVDATA/session/handoff exists (what the console handed off before the restart): everything is
   read again in this fresh boot (boot_step). Refused: the reasons on the console, the handoff moved aside as refused.
   Permitted: the answer file freshly rendered onto PROXMOX-AIS, the handoff moved aside as used, the flag set last,
   each read back, and a restart into the installer entry. Either way the machine's crypt is removed from its bundle
   and the handoff's answer file deleted: the stick keeps no used machine's credential material (the answer file on
   PROXMOX-AIS until the next live boot's housekeeping aside, which the installer needs).
4. Discovery: the collector, its observation kept under PROVDATA/observations, the stick's own signatures printed (the
   measurement of #1235 finding 6: does writing the stick change its fingerprints?).
5. The console (tui/): with the bundle PROVDATA/bundle/<host name>/ whose input names the observed machine, exactly
   one; otherwise, or on a stick without bundles, review and report only, nothing can be installed. A confirmed
   handoff restarts the machine for the boot step; without one the machine powers off.

No network is brought up here. Every line main() prints for the runs starts with MARK.
"""
import datetime
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from . import Refused, answer, collector, deployment_input, envelope, observation, plan, stick
from .cli import FIRST_BOOT, check_settings
from .tui import model

MARK = "DOKU-MEDIA"
LAUNCHER = Path(__file__).resolve().parent / "launch.sh"  # copied to PROVLIVE as doku/launch by the stick stage
FINDISO = Path("/run/live/findiso")  # where live-boot mounts the partition holding the image it booted (findiso=)
MOUNTS = Path("/run/doku")
LABELS = {p["number"]: p["label"] for p in stick.PARTITIONS}
BOOT, LIVE, ANSWER, DATA = 1, 3, 4, 5
FS = {BOOT: "vfat", ANSWER: "vfat", DATA: "ext4"}
OPTIONS = {"vfat": "nosuid,nodev,noexec,umask=077", "ext4": "nosuid,nodev,noexec"}
GRUBENV = ("EFI", "debian", "grubenv")
DEVICE_COLUMNS = "NAME,TYPE,PKNAME,PARTN,LABEL,UUID,PARTUUID,TRAN,RM"
DEVICE_KEYS = tuple(c.lower() for c in DEVICE_COLUMNS.split(","))
PARTUUID = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
ANSWER_FILE = "answer.toml"
SETTINGS_FILE = "settings.json"
BUNDLE_FILES = ("input.json", "envelope.json", SETTINGS_FILE)
CRYPT_FILE = "password.crypt"
HOSTNAME = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
STAMP = "%Y%m%dT%H%M%SZ"


def stamp(now):
    return now.astimezone(datetime.timezone.utc).strftime(STAMP)


class Host:
    """What main() needs of the live system, as root: the commands it runs. The tests give a fake."""

    def run(self, argv, timeout=120):
        try:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise Refused(f"{argv[0]} could not be run ({error.__class__.__name__})") from None
        if done.returncode != 0:
            raise Refused(f"{' '.join(argv[:2])} failed (exit {done.returncode}): {done.stderr.strip()[-200:]}")
        return done.stdout

    def source_of(self, path):
        return self.run(["findmnt", "-n", "-o", "SOURCE", "--mountpoint", str(path)]).strip()

    def cmdline(self):
        return read_file(Path("/proc/cmdline"), 65536).decode("ascii", "replace")

    def devices(self):
        """Every block device of this system, flat: {name, type, pkname, partn, label, uuid, partuuid, tran, rm}."""
        try:
            tree = json.loads(self.run(["lsblk", "-J", "-p", "-o", DEVICE_COLUMNS]))["blockdevices"]
        except (ValueError, KeyError, TypeError):
            raise Refused("lsblk's listing is not the JSON expected") from None
        flat, stack = [], list(tree)
        while stack:
            device = stack.pop()
            if isinstance(device, dict):
                stack += device.get("children") or []
                flat.append({k: device.get(k) for k in DEVICE_KEYS})
        return flat

    def udev(self, disk):
        lines = self.run(["udevadm", "info", "--query=property", f"--name={disk}"]).splitlines()
        return dict(line.split("=", 1) for line in lines if "=" in line)

    def mount(self, device, where, fstype):
        where.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.run(["mount", "-t", fstype, "-o", OPTIONS[fstype], device, str(where)])

    def collect(self):
        """A fresh observation: the collector, as the console's r does (cli.observer with --collect)."""
        out = self.run([sys.executable, "-I", "-B", collector.__file__], timeout=collector.DEADLINE + 60)
        try:
            return observation.check(json.loads(out))
        except ValueError:
            raise Refused("the collector's output is not a JSON document") from None

    def sync(self):
        os.sync()

    def reboot(self):
        self.run(["systemctl", "reboot"])

    def poweroff(self):
        self.run(["systemctl", "poweroff"])


class Stick:
    """The stick as this boot found it: its disk, its partitions by number, the udev value naming it, the mounts."""

    def __init__(self, disk, devices, value, mounts=MOUNTS):
        self.disk, self.devices, self.value = disk, devices, value
        self.boot, self.answer, self.data = mounts / "boot", mounts / "answer", mounts / "data"

    def where(self, number):
        return {BOOT: self.boot, ANSWER: self.answer, DATA: self.data}[number]


def started_from(cmdline):
    """The PROVLIVE partition UUID GRUB passed (doku.partuuid=), or None."""
    values = [w.split("=", 1)[1] for w in cmdline.split() if w.startswith("doku.partuuid=")]
    return values[-1].lower() if values and PARTUUID.fullmatch(values[-1]) else None


def removable_usb(device):
    """live-boot's removable USB disk: on USB, and removable (lsblk gives RM as a boolean or as 0/1)."""
    return device.get("tran") == "usb" and device.get("rm") in (True, 1, "1")


def identify(host, mounts=MOUNTS):
    """The stick (the module's text, point 1), or Refused before any mount."""
    live = host.source_of(FINDISO)
    if not re.fullmatch(r"/dev/[A-Za-z0-9/_-]+", live or ""):
        raise Refused(f"the partition of the live image is not known ({live!r}): the stick is not identified")
    wanted = started_from(host.cmdline())
    if wanted is None:
        raise Refused("the command line names no doku.partuuid=: the partition GRUB started from is not known")
    devices = host.devices()
    by_name = {d.get("name"): d for d in devices}
    disk = (by_name.get(live) or {}).get("pkname")
    if not disk or (by_name.get(disk) or {}).get("type") != "disk":
        raise Refused(f"the disk of {live} is not known: the stick is not identified")
    parts = {int(d["partn"]): d for d in devices if d.get("pkname") == disk and d.get("type") == "part"
             and str(d.get("partn") or "").isdigit()}
    labels = {number: d.get("label") or "" for number, d in parts.items()}
    if labels != LABELS:
        raise Refused(f"{disk} is not a provisioning stick: its partitions are {labels}, not {LABELS}")
    if parts[LIVE].get("name") != live:
        raise Refused(f"the live image was found on {live}, not on the stick's PROVLIVE {parts[LIVE].get('name')}")
    if (parts[LIVE].get("partuuid") or "").lower() != wanted:
        raise Refused(f"{live} is not the partition GRUB started from (doku.partuuid={wanted}): another disk holds a "
                      "copy of the stick")
    if not removable_usb(by_name[disk]):
        raise Refused(f"{disk} is not a removable USB disk: the stick must be one (live-media=removable-usb)")
    mine = {str(v).lower() for d in parts.values() for v in (d.get("uuid"), d.get("partuuid")) if v}
    clash = sorted(d.get("name") or "?" for d in devices
                   if d.get("name") != disk and d.get("pkname") != disk
                   and ((d.get("label") or "") in LABELS.values()
                        or mine & {str(v).lower() for v in (d.get("uuid"), d.get("partuuid")) if v}))
    if clash:
        raise Refused(f"{', '.join(clash)} carry the stick's labels or identities: a copy of a stick is attached; "
                      "nothing is mounted (detach it, or every disk but the stick)")
    properties = host.udev(disk)
    value = next((properties[k] for k in observation.FILTER_KEYS if properties.get(k)), None)
    if value is None:
        raise Refused(f"{disk} has none of {', '.join(observation.FILTER_KEYS)}: the stick cannot be named")
    return Stick(disk, {number: d["name"] for number, d in parts.items()}, value, mounts)


def mount(host, found):
    for number in (BOOT, ANSWER, DATA):
        host.mount(found.devices[number], found.where(number), FS[number])


# ── Files on the stick ───────────────────────────────────────────────────────────────────────────────────────────


def read_file(path, limit=4 << 20):
    """A regular file's bytes, never through a link, at most `limit`."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as error:
        raise Refused(f"{path.name}: not readable ({error.strerror or error.__class__.__name__})") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Refused(f"{path.name}: not a regular file")
        data = os.read(fd, limit + 1)
    finally:
        os.close(fd)
    if len(data) > limit:
        raise Refused(f"{path.name}: larger than {limit} bytes")
    return data


def read_json(path):
    try:
        return json.loads(read_file(path))
    except ValueError:
        raise Refused(f"{path.name}: not a JSON document") from None


def write_synced(path, data):
    """A file written whole and flushed (FAT keeps no modes: its mount is umask=077)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)


def remove(path):
    """A file or a link removed (never followed); absent is fine."""
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def private(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


# ── Housekeeping ──────────────────────────────────────────────────────────────────────────────────────────────────


def housekeeping(found, say):
    """No answer file and no one-time flag survive into a live boot, nor a handoff the console did not finish writing."""
    directory = handoff_dir(found)
    for partial in sorted(directory.parent.glob(directory.name + model.FileHandoff.PARTIAL + "*")):
        if partial.is_dir() and not partial.is_symlink():
            shutil.rmtree(partial)
        else:
            remove(partial)
        say(f"{MARK} housekeeping: an unfinished handoff was removed")
    env = found.boot.joinpath(*GRUBENV)
    if stick.flag_of(read_file(env)) is not None:
        write_synced(env, stick.grubenv(False))
        say(f"{MARK} housekeeping: the one-time flag was still set at a live boot: cleared")
    left = found.answer / ANSWER_FILE
    if left.exists() or left.is_symlink():
        remove(left)
        say(f"{MARK} housekeeping: an answer file left from an earlier plan was removed")
    if stick.flag_of(read_file(env)) is not None or left.exists() or left.is_symlink():
        raise Refused("the housekeeping did not hold: the flag or the answer file is still there")


# ── Bundles ───────────────────────────────────────────────────────────────────────────────────────────────────────


def crypt_in(directory):
    """The bundle's crypt, or None when it has none (used, refused, or a bundle without credentials)."""
    path = directory / CRYPT_FILE
    if not (path.exists() or path.is_symlink()):
        return None
    text = read_file(path, 4096).decode("ascii", "replace").strip()
    if not answer.HASH.fullmatch(text):
        raise Refused(f"{directory.name}/{CRYPT_FILE}: not one root-password crypt")
    return text


def bundle_context(directory, value, now=None):
    """A bundle's console context: its settings, input, envelope and crypt (Refused when a file is missing or not one)."""
    if not HOSTNAME.fullmatch(directory.name) or directory.is_symlink() or not directory.is_dir():
        raise Refused(f"bundle {directory.name!r}: not a bundle directory")
    settings = check_settings(read_json(directory / SETTINGS_FILE))
    base = read_json(directory / "input.json")
    if not isinstance(base, dict) or base.get("host", {}).get("hostname") != directory.name:
        raise Refused(f"bundle {directory.name}: its input is for another host")
    return model.Context(settings=settings, first_boot=FIRST_BOOT.read_bytes(), base=base,
                         envelope=read_json(directory / "envelope.json"), password_hash=crypt_in(directory),
                         stick=value, mode=model.OFFLINE)


def universal_context(found):
    """The stick without a bundle for this machine: its settings only, no input, no envelope, no credential."""
    return model.Context(settings=check_settings(read_json(found.data / SETTINGS_FILE)), first_boot=FIRST_BOOT.read_bytes(),
                         stick=found.value, mode=model.OFFLINE)


def bundles(found):
    root = found.data / "bundle"
    if not root.is_dir() or root.is_symlink():
        return []
    return sorted(p for p in root.iterdir() if HOSTNAME.fullmatch(p.name) and p.is_dir() and not p.is_symlink())


def named_by(seen, base):
    """Whether the observed machine is the one the input names (the system serial and UUID)."""
    try:
        return observation.identity(seen) == base["target"]["identity"]
    except (Refused, KeyError, TypeError):
        return False


def offered(found, seen, say):
    """The one bundle for the observed machine, or None (then review and report only)."""
    matches = []
    for directory in bundles(found):
        try:
            context = bundle_context(directory, found.value)
        except Refused as refusal:
            say(f"{MARK} bundle {directory.name}: not usable: {refusal}")
            continue
        if named_by(seen, context.base):
            matches.append(context)
    if len(matches) > 1:
        say(f"{MARK} bundles: {len(matches)} name this machine: none is offered")
        return None
    if not matches:
        say(f"{MARK} bundles: none names this machine: review and report only")
        return None
    say(f"{MARK} bundle {matches[0].base['host']['hostname']}: offered"
        + ("" if matches[0].password_hash else " (no credential left: review only)"))
    return matches[0]


def drop_crypt(found, names, say):
    for name in sorted(set(names)):
        directory = found.data / "bundle" / name
        if HOSTNAME.fullmatch(name) and (directory / CRYPT_FILE).exists():
            remove(directory / CRYPT_FILE)
            say(f"{MARK} bundle {name}: its crypt was removed")
        if (directory / CRYPT_FILE).exists():
            raise Refused(f"bundle {name}: its crypt could not be removed")


# ── The boot step ─────────────────────────────────────────────────────────────────────────────────────────────────


def handoff_dir(found):
    return found.data / "session" / "handoff"


def retire(found, kind, digest, now):
    """The handoff moved aside (used or refused), never used again; its answer file deleted first."""
    directory = handoff_dir(found)
    remove(directory / ANSWER_FILE)
    name, n = f"{stamp(now)}-{digest[:12] if digest else 'unread'}", 1
    while (private(found.data / kind) / name).exists():
        n += 1
        name = f"{stamp(now)}-{digest[:12] if digest else 'unread'}-{n}"
    directory.rename(found.data / kind / name)
    return found.data / kind / name


def step_checks(found, handoff, fresh, now):
    """(reasons, context, the plan made again, its answer): everything checked in this boot. Empty reasons: permitted."""
    document = handoff["input"]
    name = document.get("host", {}).get("hostname") if isinstance(document, dict) else None
    if not isinstance(name, str) or not HOSTNAME.fullmatch(name):
        return ["the handed-off input names no host"], None, None, None
    context = bundle_context(found.data / "bundle" / name, found.value)
    reasons = []
    moved = model.hardware_differences(handoff["observation"], fresh)
    if moved:
        reasons.append(f"the {', '.join(moved)} differ from what was confirmed")
    session = model.start(context, fresh, now)
    if session.context.envelope is None:
        reasons.append(session.message or "the envelope is not usable")
    again = model.recompute(session, document, now)
    ok, why = model.permitted(again, confirmation=False)
    reasons += why
    try:  # the envelope's digest and window, by this step itself
        envelope.read(context.envelope, context.base, now)
    except Refused as refusal:
        reasons.append(f"envelope: {refusal}")
    if again.plan is None:
        reasons.append("no plan can be made from the handed-off input")
    else:
        try:  # the handed-off plan's digest, content and expiry against the plan made here
            plan.verify(handoff["plan"], again.plan, now)
        except Refused as refusal:
            reasons.append(f"plan: {refusal}")
        if handoff["answer"] != again.answer_text:
            reasons.append("the handed-off answer file is not the one this plan renders")
        confirmed = re.search(r"(?m)^confirmed: ([0-9a-f]{64})$", handoff["report"])
        if not confirmed or confirmed.group(1) != handoff["plan"].get("digest"):
            reasons.append("the handed-off plan is not the one confirmed on the console")
    return list(dict.fromkeys(reasons)), context, again.plan, again.answer_text


def read_handoff(directory):
    files = {"input": read_json(directory / "input.json"), "plan": read_json(directory / "plan.json"),
             "observation": read_json(directory / "observation.json"),
             "answer": read_file(directory / ANSWER_FILE).decode("utf-8", "replace"),
             "report": read_file(directory / "report.txt").decode("utf-8", "replace")}
    if not isinstance(files["plan"], dict) or not isinstance(files["observation"], dict):
        raise Refused("the handoff's plan or observation is not a JSON object")
    return files


def boot_step(found, host, now, say):
    """True when the installer is armed (the caller restarts), False when the handoff was refused."""
    directory = handoff_dir(found)
    names, digest, fresh = [], None, None
    try:
        fresh = host.collect()
        handoff = read_handoff(directory)
        digest = handoff["plan"].get("digest") if isinstance(handoff["plan"].get("digest"), str) else None
        name = handoff["input"].get("host", {}).get("hostname") if isinstance(handoff["input"], dict) else None
        names += [name] if isinstance(name, str) else []
        reasons, context, made, text = step_checks(found, handoff, fresh, now)
    except Refused as refusal:
        reasons, made, text = [str(refusal)], None, None
    if not reasons:
        write_synced(found.answer / ANSWER_FILE, text.encode())
        if read_file(found.answer / ANSWER_FILE).decode() != text:
            raise Refused("the answer file did not read back as written: nothing is armed")
        retire(found, "used", made["digest"], now)
        drop_crypt(found, names, say)
        env = found.boot.joinpath(*GRUBENV)
        write_synced(env, stick.grubenv(True))
        if stick.flag_of(read_file(env)) != "install":
            raise Refused("the one-time flag did not read back: nothing is armed")
        host.sync()
        say(f"{MARK} boot-step armed: plan {made['digest']}; the machine restarts into the installer, once")
        return True
    retire(found, "refused", digest, now)
    for d in bundles(found) if fresh is not None else []:  # the observed machine's too: an altered handoff may name another
        try:
            if named_by(fresh, read_json(d / "input.json")):
                names.append(d.name)
        except Refused:
            pass
    drop_crypt(found, names, say)
    host.sync()
    say(f"{MARK} boot-step refused: nothing was armed and no disk was written")
    for reason in reasons:
        say(f"{MARK} boot-step reason: {observation.printable(reason)}")
    return False


# ── Discovery and the console ─────────────────────────────────────────────────────────────────────────────────────


def discover(found, host, now, say):
    seen = host.collect()
    path = private(found.data / "observations") / f"{stamp(now)}.json"
    write_synced(path, (json.dumps(seen, indent=2, sort_keys=True) + "\n").encode())
    mine = [d for d in seen["storage"] if found.value in model.udev_values(d)]
    signatures = sorted(f"{s['kind']}:{s['fingerprint']}" for d in mine for s in d.get("signatures") or [])
    say(f"{MARK} stick {found.value}: {len(mine)} disk(s), signatures {' '.join(signatures) or 'none'}")
    say(f"{MARK} observation {path.name} kept on the stick")
    return seen


def console(found, context, seen, host, clock, loop):
    """The terminal interface on this console; True when it handed off a confirmed plan."""
    from .tui import app
    directory = private(found.data / "session")
    handoff = model.FileHandoff(directory / "handoff")
    handoff.clear()
    session = model.start(context, seen, clock())
    environment = app.Environment(clock=clock, observe=host.collect, deliver=handoff,
                                  report_path=directory / "report.txt", void=handoff.clear)
    (loop or app.main)(session, environment)
    return handoff.directory.is_dir() and not handoff.directory.is_symlink()


def main(host=None, clock=plan.utcnow, loop=None, say=print, mounts=MOUNTS):
    """The whole boot (see the module's text); returns 0, or raises Refused (the launcher then leaves a shell)."""
    host = host or Host()
    found = identify(host, mounts)
    mount(host, found)
    say(f"{MARK} stick {found.disk} ({found.value})")
    housekeeping(found, say)
    if handoff_dir(found).exists() or handoff_dir(found).is_symlink():
        if boot_step(found, host, clock(), say):
            host.reboot()
            return 0
    seen = discover(found, host, clock(), say)
    context = offered(found, seen, say) or universal_context(found)
    handed = console(found, context, seen, host, clock, loop)
    host.sync()
    if handed:
        say(f"{MARK} handed off: the machine restarts for the boot step")
        host.reboot()
    else:
        say(f"{MARK} nothing handed off: the observation and the report stay on the stick; the machine powers off")
        host.poweroff()
    return 0


def entry():
    """The launcher's call: a refusal printed for the operator, exit 1 (the launcher then leaves a shell)."""
    try:
        return main()
    except Refused as refusal:
        print(f"{MARK} refused: {refusal}", flush=True)
        return 1
