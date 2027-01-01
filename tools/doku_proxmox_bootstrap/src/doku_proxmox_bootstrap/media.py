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
2. Housekeeping: an answer file on PROXMOX-AIS is removed first, then a one-time flag found still set is cleared and a
   grubenv that cannot be read (cut short, missing) rewritten as cleared. At a live boot neither is in force (the menu
   clears the flag before it starts the installer), so a second boot after a finished or an interrupted installation
   never installs again without a new confirmation.
3. The boot step, when PROVDATA/session/handoff exists (what the console handed off before the restart): everything is
   read again in this fresh boot (boot_step), the confirmation at most 15 minutes old. Refused, for any failure of the
   checks: the crypts removed, the handoff moved aside as refused with its reasons (refusal.txt), the reasons on the
   console until a key is pressed. Permitted: the answer file freshly rendered onto PROXMOX-AIS, the handoff moved
   aside as used, the flag set last, each read back, and a restart into the installer entry; a failure after the first
   write clears the flag and removes the answer file again (disarm) and says what could not be undone. Either way the
   machine's crypt is removed from its bundle and the handoff's answer file deleted: the stick keeps no used machine's
   credential material (the answer file on PROXMOX-AIS until the next live boot's housekeeping aside, which the
   installer needs).
4. Discovery: the collector, its observation kept under PROVDATA/observations, the stick's own signatures printed (the
   measurement of #1235 finding 6: does writing the stick change its fingerprints?).
5. The console (tui/): with the bundle PROVDATA/bundle/<host name>/ whose input names the observed machine, or an
   on-site selection's bundle (its authorization names a host and no machine, #1236 comment 5546); when more than one
   is offered, the operator types the host name of the one to use. Otherwise, or on a stick without bundles, review
   and report only, nothing can be installed. A confirmed
   handoff restarts the machine for the boot step; without one the machine powers off.

No network is brought up here. Every line main() prints for the runs starts with MARK.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from . import Refused, answer, collector, deployment_input, envelope, observation, plan, stick
from . import identity as machine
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
LINK_WAIT = 20  # seconds the cards' carriers are waited for, all at once, after they are set up (round 3, finding 2)
IFF_UP = 0x1  # /sys/class/net/<card>/flags: the card is set up (operstate says whether it has a carrier)
CONFIRMATION_VALID = datetime.timedelta(minutes=15)  # a confirmation is for the restart that follows it (finding 4)
HANDED_NOTE = "HANDED OFF: q RESTARTS INTO THE INSTALLATION; x cancels the handoff"  # fits 80 columns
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

    def settle(self):
        """udev's queue emptied, so every disk is listed and named before anything is read (review 1, finding 5)."""
        self.run(["udevadm", "settle", "--timeout=60"], timeout=90)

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

    def pause(self, prompt):
        """One key read from the console after the prompt: what is on the screen stays until the operator has read it.
        The terminal is put in cbreak before the prompt is printed: setcbreak's flush (TCSAFLUSH) then drops only keys
        typed before the prompt, never the answer to it (the third single-media run: an Enter sent the moment the
        prompt showed was flushed, and the launcher waited for ever)."""
        try:
            import termios
            import tty
            fd = sys.stdin.fileno()
            saved = termios.tcgetattr(fd)
        except Exception:  # noqa: BLE001 no terminal (termios.error, OSError, ValueError): nothing to wait for
            print(prompt, flush=True)
            return
        try:
            tty.setcbreak(fd)
            print(prompt, flush=True)
            os.read(fd, 1)
        except Exception:  # noqa: BLE001 the terminal went away: nothing more to wait for
            pass
        finally:
            try:
                termios.tcsetattr(fd, termios.TCSADRAIN, saved)
            except Exception:  # noqa: BLE001
                pass

    def ask(self, prompt):
        """The prompt, then one line read from the console (at most 64 characters kept); empty when none can be. A line
        typed before the prompt is dropped first (TCIFLUSH): only an answer to this prompt chooses a bundle."""
        try:
            import termios
            termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
        except Exception:  # noqa: BLE001 no terminal: nothing typed ahead to drop
            pass
        print(prompt, flush=True)
        try:
            return sys.stdin.readline(256).strip()[:64]
        except Exception:  # noqa: BLE001 no console: no answer
            return ""

    def read_links(self, root="/", wait=LINK_WAIT, sleep=None):
        """Each wired card's link, read with the card up for a moment (the lead's decision, #1236 comment 5510): IPv6
        disabled on it first (no link-local address: no router or neighbour solicitation, no duplicate address
        detection), no address, no DHCP, nothing else started; its carrier and speed read; the card down again. A card
        already up (IFF_UP in its flags, whatever its operstate: a card set up without carrier reads "down" there,
        round 3, finding 6), whose flags cannot be read, or whose IPv6 could not be disabled and read back, is not
        touched: its link stays "not read". Every eligible card is set up first, then one wait of at most `wait`
        seconds for all of them, ending when each shows its carrier (round 3, finding 2: a port that negotiates
        slowly is not read as without a link).
        {name: {"carrier": True/False/None, "speed_mbps": int or None, "before": operstate}}."""
        import time
        sleep = sleep or time.sleep
        base, found, raised = Path(root) / "sys/class/net", {}, []
        try:
            for card in sorted(base.iterdir()) if base.is_dir() else []:
                name = card.name
                if not collector.CARD_NAME.fullmatch(name) or not (card / "device").exists() or \
                        (card / "wireless").exists():
                    continue
                found[name] = {"carrier": None, "speed_mbps": None, "before": self.sysfs(card / "operstate")}
                flags = self.sysfs(card / "flags")
                try:
                    if flags is None or int(flags, 16) & IFF_UP:
                        continue
                except ValueError:
                    continue
                ipv6 = Path(root) / "proc/sys/net/ipv6/conf" / name / "disable_ipv6"
                try:
                    ipv6.write_text("1\n")
                except OSError:
                    continue
                if self.sysfs(ipv6) != "1":
                    continue
                raised.append(card)  # set down again in the finally, even when setting it up failed
                try:
                    self.run(["ip", "link", "set", "dev", name, "up"], timeout=20)
                except Refused:
                    raised.remove(card)
                    self.down(card, found)
            for _ in range(int(wait * 2)):  # one wait for every card set up
                if all(self.sysfs(card / "carrier") == "1" for card in raised):
                    break
                sleep(0.5)
            for card in raised:
                carrier, speed = self.sysfs(card / "carrier"), self.sysfs(card / "speed")
                found[card.name].update(carrier=carrier == "1" if carrier in ("0", "1") else None,
                                        speed_mbps=int(speed) if speed and speed.isdigit() and int(speed) > 0 else None)
        finally:
            for card in raised:
                self.down(card, found)
        return found

    def down(self, card, found):
        try:
            self.run(["ip", "link", "set", "dev", card.name, "down"], timeout=20)
        except Refused:
            found[card.name]["carrier"] = None  # a card left up says nothing we can stand by

    @staticmethod
    def sysfs(path):
        try:
            return path.read_text().strip()
        except OSError:
            return None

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
    except OSError as error:  # a failing stick (EIO): a refusal like any other (review 1, finding 2)
        raise Refused(f"{path.name}: not readable ({error.strerror or error.__class__.__name__})") from None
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
    left = found.answer / ANSWER_FILE
    if left.exists() or left.is_symlink():  # first: an unreadable grubenv never keeps it (review 1, finding 8)
        remove(left)
        say(f"{MARK} housekeeping: an answer file left from an earlier plan was removed")
    env = found.boot.joinpath(*GRUBENV)
    try:
        flag = stick.flag_of(read_file(env))
    except Refused:  # cut short by a power loss inside a write, or missing: rewritten as cleared (finding 8)
        write_synced(env, stick.grubenv(False))
        say(f"{MARK} housekeeping: the one-time flag's block was unreadable: rewritten as cleared")
    else:
        if flag:  # GRUB's own clearing leaves "next_entry=", empty: that is not a flag (finding 9)
            write_synced(env, stick.grubenv(False))
            say(f"{MARK} housekeeping: the one-time flag was still set at a live boot: cleared")
    if stick.flag_of(read_file(env)) or left.exists() or left.is_symlink():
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
    """A bundle's console context: its settings, input, envelope and crypt (Refused when a file is missing or not one).
    An on-site selection's bundle has no input: its authorization holds the intent (#1236 comment 5546)."""
    if not HOSTNAME.fullmatch(directory.name) or directory.is_symlink() or not directory.is_dir():
        raise Refused(f"bundle {directory.name!r}: not a bundle directory")
    settings = check_settings(read_json(directory / SETTINGS_FILE))
    made = read_json(directory / "envelope.json")
    if envelope.is_onsite(made):
        if (directory / "input.json").exists() or (directory / "input.json").is_symlink():
            raise Refused(f"bundle {directory.name}: an on-site selection's bundle holds no input")
        if not isinstance(made.get("intent"), dict) or \
                made["intent"].get("host", {}).get("hostname") != directory.name:
            raise Refused(f"bundle {directory.name}: its authorization is for another host")
        return model.Context(settings=settings, first_boot=FIRST_BOOT.read_bytes(), base=None, envelope=made,
                             password_hash=crypt_in(directory), stick=value, mode=model.OFFLINE)
    base = read_json(directory / "input.json")
    if not isinstance(base, dict) or base.get("host", {}).get("hostname") != directory.name:
        raise Refused(f"bundle {directory.name}: its input is for another host")
    return model.Context(settings=settings, first_boot=FIRST_BOOT.read_bytes(), base=base,
                         envelope=made, password_hash=crypt_in(directory),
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
    """Whether the observed machine is the one the input names: its identity, by the one rule (identity.py), equal."""
    try:
        return observation.identity(seen) == base["target"]["identity"]
    except (Refused, KeyError, TypeError):
        return False


def maybe_named_by(seen, base):
    """Whether the input may name the observed machine: one value the same (a serial, the UUID, a card address of its
    identity or of its cards, a component serial), whatever form either shows (identity.recognizes, #1294 review 5612,
    finding 1). What blocks a bundle or an on-site selection (#1236 review 5565, M2): a changed UUID, serial, card or
    module, or placeholders after a firmware reset, do not make a known machine a new one."""
    try:
        theirs = base["target"]["identity"]
        theirs = theirs if isinstance(theirs, dict) else {}
    except (KeyError, TypeError):
        theirs = {}
    try:  # read apart: an input whose cards cannot be read still names its machine by its identity (review 5623, C)
        cards = [c["mac"] for c in base["network"]["interfaces"] if isinstance(c.get("mac"), str)]
    except (KeyError, TypeError, AttributeError):
        cards = []
    return machine.recognizes(seen, theirs, cards)


def context_host(context):
    return (context.envelope["intent"] if model.onsite(context) else context.base)["host"]["hostname"]


def used_here(found, seen):
    """The used/ handoffs whose input names the observed machine: it was installed from this stick already."""
    root = found.data / "used"
    if not root.is_dir() or root.is_symlink():
        return []
    named = []
    for kept in sorted(root.iterdir()):
        try:
            if kept.is_dir() and not kept.is_symlink() and maybe_named_by(seen, read_json(kept / "input.json")):
                named.append(kept.name)
        except Exception:  # noqa: BLE001 an unreadable one names no machine
            pass
    return named


def known_here(directories, seen):
    """(named, unreadable): the bundles whose input may name the observed machine (one value of its identity the same,
    maybe_named_by), usable or not (#1236 review 5559, finding 1), and those whose input.json is there but cannot be
    read (review 5565, M1: it may name this machine, so it blocks the on-site bundles as well)."""
    named, unreadable = [], []
    for directory in directories:
        path = directory / "input.json"
        if not (path.exists() or path.is_symlink()):
            continue  # an on-site selection's bundle holds no input
        try:
            if maybe_named_by(seen, read_json(path)):
                named.append(directory.name)
        except Exception:  # noqa: BLE001
            unreadable.append(directory.name)
    return named, unreadable


def expired(directory, now):
    """The bundle's authorization's expiry when it is past by this clock, else None (an unreadable one: None, refused
    when offered)."""
    try:
        ends = envelope.parse(read_json(directory / "envelope.json")["expires"])
    except Exception:  # noqa: BLE001
        return None
    return ends if now is not None and ends < now else None


def offered(found, seen, say, ask=None, now=None):
    """The bundle the console uses, or None (then review and report only). A machine a used/ handoff names was
    installed from this stick: review only. A machine a bundle's input names, usable or not, is that bundle's alone:
    no on-site bundle is offered to it (#1236 review 5559, finding 1). Otherwise the on-site selections' bundles: one
    alone is offered, among more the operator types the host name (ask), and anything else offers none."""
    matches, onsite = [], []
    try:
        directories = bundles(found)
        installed = used_here(found, seen)
    except Exception as error:  # noqa: BLE001 (review 1, finding 2: a refusal, never a stop)
        say(f"{MARK} bundles: not readable: {reason_of(error)}")
        directories, installed = [], []
    if installed:
        say(f"{MARK} bundles: this machine was installed from this stick already (used/{installed[0]}): no bundle is "
            "offered, review and report only")
        return None
    known, unreadable = known_here(directories, seen)
    if known:
        say(f"{MARK} bundles: {', '.join(known)} names this machine: no on-site bundle is offered to it")
    if unreadable:
        say(f"{MARK} bundles: the input of {', '.join(unreadable)} cannot be read, so it may name this machine: no "
            "on-site bundle is offered")
    blocked = known or unreadable
    for directory in directories:
        ends = expired(directory, now)
        if ends is not None:  # reported and refused; a crypt stays, removed at the workstation (review 5565, M3)
            try:
                kept = "the crypt stays on the stick" if crypt_in(directory) is not None else "it holds no crypt"
            except Exception:  # noqa: BLE001
                kept = "its crypt file is not one crypt"
            say(f"{MARK} bundle {directory.name}: its authorization expired at {envelope.stamp(ends)} by this clock: "
                f"not offered ({kept})")
            continue
        try:
            context = bundle_context(directory, found.value)
            if model.onsite(context):
                if not blocked:
                    onsite.append(context)
            elif named_by(seen, context.base):
                matches.append(context)
        except Exception as error:  # noqa: BLE001 one malformed bundle is skipped, the others stay offered
            say(f"{MARK} bundle {directory.name}: not usable: {reason_of(error)}")
    if len(matches) > 1:
        say(f"{MARK} bundles: {len(matches)} name this machine: none is offered")
        return None
    usable = matches + onsite
    if not usable:
        say(f"{MARK} bundles: " + (f"{', '.join(blocked)} is not usable" if blocked else "none names this machine")
            + ": review and report only")
        return None
    if len(usable) == 1:
        chosen = usable[0]
    else:
        names = [context_host(c) + (" (on-site selection)" if model.onsite(c) else " (this machine)") for c in usable]
        say(f"{MARK} bundles offered: {', '.join(names)}")
        typed = (ask or (lambda _: ""))(f"{MARK} type the host name of the bundle to use (Enter: none, review only): ")
        picked = [c for c in usable if context_host(c) == typed]
        if len(picked) != 1:
            say(f"{MARK} bundles: {'no host name typed' if not typed else 'no bundle for that host name'}: review and "
                "report only")
            return None
        (chosen,) = picked
    say(f"{MARK} bundle {context_host(chosen)}: offered" + (" for on-site selection" if model.onsite(chosen) else "")
        + ("" if chosen.password_hash else " (no credential left: review only)"))
    return chosen


def drop_crypt(found, names, say):
    """Each named bundle's crypt removed; every one is tried, whatever an earlier one did (review 2, finding 8)."""
    failed = []
    for name in sorted(set(n for n in names if isinstance(n, str))):
        directory = found.data / "bundle" / name
        try:
            if HOSTNAME.fullmatch(name) and (directory / CRYPT_FILE).exists():
                remove(directory / CRYPT_FILE)
                say(f"{MARK} bundle {name}: its crypt was removed")
            if (directory / CRYPT_FILE).exists():
                failed.append(name)
        except Exception as error:  # noqa: BLE001
            failed.append(f"{name} ({reason_of(error)})")
    if failed:
        raise Refused(f"the crypt could not be removed from bundle {', '.join(failed)}")


# ── The boot step ─────────────────────────────────────────────────────────────────────────────────────────────────


def handoff_dir(found):
    return found.data / "session" / "handoff"


def reason_of(error):
    """One printable line for any failure: a refusal's own text, otherwise the exception's kind and text."""
    text = str(error) if isinstance(error, Refused) else f"{error.__class__.__name__}: {error}"
    return observation.printable(" ".join(text.split()))[:300] or error.__class__.__name__


def retire(found, kind, digest, now):
    """The handoff moved aside (used or refused), never used again; its answer file deleted first. The plan's digest
    names it only when it is one (64 hexadecimal digits: review 1, finding 2); something else in the handoff's place (a
    file, a link) is removed, never followed."""
    directory = handoff_dir(found)
    tag = digest[:12] if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) else "unread"
    base = private(found.data / kind)
    name, n = f"{stamp(now)}-{tag}", 1
    while (base / name).exists() or (base / name).is_symlink():
        n += 1
        name = f"{stamp(now)}-{tag}-{n}"
    target = base / name
    if directory.is_dir() and not directory.is_symlink():
        remove(directory / ANSWER_FILE)
        directory.rename(target)
    else:
        remove(directory)
        target.mkdir(mode=0o700)
    return target


def step_checks(found, handoff, fresh, now):
    """(reasons, context, the plan made again, its answer): everything checked in this boot. Empty reasons: permitted."""
    document = handoff["input"]
    name = document.get("host", {}).get("hostname") if isinstance(document, dict) else None
    if not isinstance(name, str) or not HOSTNAME.fullmatch(name):
        return ["the handed-off input names no host"], None, None, None
    context = bundle_context(found.data / "bundle" / name, found.value)
    reasons = []
    try:  # the confirmation is for the restart that follows it: at most CONFIRMATION_VALID old, never from the future
        confirmed_at = envelope.parse(handoff["confirmation"].get("confirmed_at"))
        if confirmed_at > now:
            reasons.append(f"the confirmation ({envelope.stamp(confirmed_at)}) is later than this clock "
                           f"({envelope.stamp(now)})")
        elif now - confirmed_at > CONFIRMATION_VALID:
            reasons.append(f"the confirmation ({envelope.stamp(confirmed_at)}) is more than 15 minutes old by this "
                           f"clock ({envelope.stamp(now)}): confirm again on the console")
    except (Refused, TypeError, ValueError):
        reasons.append("the handoff holds no readable time of its confirmation")
    moved = model.across_boots_differences(handoff["observation"], fresh)  # without kernel names (finding 5)
    if moved:
        reasons.append(f"the {', '.join(moved)} differ from what was confirmed")
    session = model.start(context, fresh, now)
    if session.context.envelope is None:
        reasons.append(session.message or "the envelope is not usable")
    again = model.recompute(session, document, now)
    ok, why = model.permitted(again, confirmation=False)
    reasons += why
    try:  # the envelope's (or the on-site authorization's) digest and window, by this step itself
        model.read_authorization(context, now)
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
             "confirmation": read_json(directory / "confirmation.json"),
             "answer": read_file(directory / ANSWER_FILE).decode("utf-8", "replace"),
             "report": read_file(directory / "report.txt").decode("utf-8", "replace")}
    if not all(isinstance(files[k], dict) for k in ("plan", "observation", "confirmation")):
        raise Refused("the handoff's plan, observation or confirmation is not a JSON object")
    return files


def disarm(found):
    """After a failure past the boot step's first write (review 1, finding 3): the flag cleared and the answer file
    removed, both read back; the line says what holds, or exactly what could not be undone."""
    env, left, undone = found.boot.joinpath(*GRUBENV), found.answer / ANSWER_FILE, []
    for what, undo, holds in (
            ("the one-time flag", lambda: write_synced(env, stick.grubenv(False)),
             lambda: stick.flag_of(read_file(env)) is None),
            ("the answer file", lambda: remove(left), lambda: not (left.exists() or left.is_symlink()))):
        try:
            undo()
            if not holds():
                undone.append(f"{what} (still there after the attempt)")
        except Exception as error:  # noqa: BLE001 each undo is tried, whatever the other did
            undone.append(f"{what} ({reason_of(error)})")
    if undone:
        return ("NOT undone: " + "; ".join(undone) + ": the stick may start the installer at its next boot; remove it "
                "and do not boot from it again before it is rebuilt")
    return "the flag was cleared and the answer file removed, both read back: nothing is armed"


def handoff_host(directory):
    """The host the handoff's input names, when it can be read at all (its crypt goes whatever else fails)."""
    try:
        document = read_json(directory / "input.json")
        name = document.get("host", {}).get("hostname")
        return name if isinstance(name, str) and HOSTNAME.fullmatch(name) else None
    except Exception:  # noqa: BLE001
        return None


def handoff_binds(directory, fresh):
    """Whether the handoff's input can be read and names the observed machine."""
    try:
        return fresh is not None and named_by(fresh, read_json(directory / "input.json"))
    except Exception:  # noqa: BLE001
        return False


def onsite_bundles(found):
    named = []
    for d in bundles(found):
        try:
            if envelope.is_onsite(read_json(d / "envelope.json")):
                named.append(d.name)
        except Exception:  # noqa: BLE001 an unreadable authorization: its crypt goes too
            named.append(d.name)
    return named


def boot_step(found, host, now, say):
    """True when the installer was armed and the restart asked for, False when the handoff was refused. Any failure of
    the checks is a refusal with its reason (review 1, finding 2). The handoff's host is read first, so its crypt goes
    even when the collector fails (7). From the first write on: arm_and_restart."""
    directory = handoff_dir(found)
    names, digest, fresh, made, text = [], None, None, None, None
    name = handoff_host(directory)
    names += [name] if name else []
    try:
        handoff = read_handoff(directory)
        digest = handoff["plan"].get("digest")
        fresh = host.collect()
        reasons, _, made, text = step_checks(found, handoff, fresh, now)
    except Exception as error:  # noqa: BLE001
        reasons = [reason_of(error)]
    if not reasons:
        arm_and_restart(found, host, now, say, names, made, text)
        return True
    refuse_handoff(found, host, now, say, reasons, names, digest, fresh)
    return False


def arm_and_restart(found, host, now, say, names, made, text):
    """The answer file written, the handoff retired, the crypt removed, the flag set, each read back, then the restart:
    one try, with SIGHUP and SIGTERM ignored from the first write on (review 2, finding 1), so that nothing but a
    power loss stops it between the first write and either the restart or the undo. Whatever fails in it, the print
    included, ends in the undo: the flag cleared and the answer removed (disarm), and the handoff and the crypt gone
    when the failure came before they were (review 2, finding 6); the result is raised."""
    import signal
    saved = {n: signal.signal(n, signal.SIG_IGN) for n in (signal.SIGHUP, signal.SIGTERM)}
    try:
        try:
            write_synced(found.answer / ANSWER_FILE, text.encode())
            if read_file(found.answer / ANSWER_FILE).decode() != text:
                raise Refused("the answer file did not read back as written")
            retire(found, "used", made["digest"], now)
            drop_crypt(found, names, say)
            host.sync()  # the crypt gone on the stick before the flag exists (#1236 review 5559)
            env = found.boot.joinpath(*GRUBENV)
            write_synced(env, stick.grubenv(True))
            if stick.flag_of(read_file(env)) != "install":
                raise Refused("the one-time flag did not read back")
            host.sync()
            say(f"{MARK} boot-step armed: plan {made['digest']}; the machine restarts into the installer, once")
            host.reboot()
        except BaseException as error:
            undone = [disarm(found)]
            directory = handoff_dir(found)
            if directory.exists() or directory.is_symlink():
                try:
                    kept = retire(found, "refused", made["digest"], now)
                    write_synced(kept / "refusal.txt", f"{reason_of(error)}\n".encode())
                    undone.append(f"the handoff was moved aside to refused/{kept.name}")
                except Exception as again:  # noqa: BLE001
                    undone.append(f"the handoff could NOT be moved aside ({reason_of(again)}): it expires 15 minutes "
                                  "after its confirmation")
            try:
                drop_crypt(found, names, lambda _: None)
            except Exception as again:  # noqa: BLE001
                undone.append(reason_of(again))
            try:  # the undo on the stick before anything else (round 3, finding 5): a power loss now keeps it
                host.sync()
            except Exception as again:  # noqa: BLE001
                undone.append(f"the stick could not be synced after the undo ({reason_of(again)})")
            raise Refused(f"the boot step failed after its first write ({reason_of(error)}); "
                          + "; ".join(undone)) from None
    finally:
        for number, handler in saved.items():
            signal.signal(number, handler)


def refuse_handoff(found, host, now, say, reasons, names, digest, fresh):
    """The refusal: the crypts first (the handoff's host's and the observed machine's: an altered handoff may name
    another), then the handoff moved aside with its reasons, then the reasons on the console until a key is pressed
    (review 1, finding 6). What could not be done is raised: the launcher leaves a shell."""
    problems = []
    if fresh is None:
        try:
            fresh = host.collect()
        except Exception as error:  # noqa: BLE001
            problems.append(f"the machine could not be observed, so only the handoff's host's crypt is removed "
                            f"({reason_of(error)})")
    try:
        for d in bundles(found) if fresh is not None else []:
            try:
                if named_by(fresh, read_json(d / "input.json")):
                    names.append(d.name)
            except Exception:  # noqa: BLE001 a malformed bundle names no machine
                pass
        # An on-site bundle binds no machine: unless the handoff's input is readable and names this machine, which
        # on-site bundle it came from is unknown, so every on-site crypt goes (#1236 review 5559).
        if not handoff_binds(handoff_dir(found), fresh):
            names += onsite_bundles(found)
        drop_crypt(found, names, say)
    except Exception as error:  # noqa: BLE001
        problems.append(f"a crypt could not be removed ({reason_of(error)})")
    try:
        kept = retire(found, "refused", digest, now)
    except Exception as error:  # noqa: BLE001
        problems.append(f"the handoff could not be moved aside ({reason_of(error)})")
    else:
        try:
            write_synced(kept / "refusal.txt", "".join(f"{r}\n" for r in reasons).encode())
            say(f"{MARK} boot-step: the handoff and its reasons are kept in {kept.parent.name}/{kept.name}")
        except Exception as error:  # noqa: BLE001 the handoff is aside all the same (review 2, finding 8)
            problems.append(f"the handoff was moved aside to {kept.parent.name}/{kept.name}, but its reasons could not "
                            f"be written there ({reason_of(error)})")
    try:
        host.sync()
    except Exception as error:  # noqa: BLE001
        problems.append(f"the stick could not be synced ({reason_of(error)})")
    say(f"{MARK} boot-step refused: nothing was armed and no disk was written")
    for reason in reasons:
        say(f"{MARK} boot-step reason: {observation.printable(reason)}")
    if problems:
        raise Refused("the refusal is incomplete: " + "; ".join(problems))
    host.pause(f"{MARK} boot-step: the handoff was refused (the reasons above); press a key for discovery")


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


def keep_reading(found, reading, now):
    """A reading the console uses, kept on the stick as it is (links included): the start reading and each re-read,
    so the digest a deployment input carries (source.observation) is that of a kept file (#1236 reviews 5559, 5565)."""
    base = private(found.data / "observations")
    path, n = base / f"{stamp(now)}-console.json", 1
    while path.exists() or path.is_symlink():
        n += 1
        path = base / f"{stamp(now)}-console-{n}.json"
    write_synced(path, (json.dumps(reading, indent=2, sort_keys=True) + "\n").encode())
    return reading


def with_links(seen, links):
    """The observation as the console shows it: each wired card's carrier and speed as read_links read them, where the
    collector (the card down) could not. Only the console's: the observation kept on the stick and the one the boot
    step compares across boots leave the link out (model.stable)."""
    shown = json.loads(json.dumps(seen))
    for card in shown.get("network") or []:
        read = links.get(card.get("name_kernel")) if isinstance(card, dict) else None
        if read and isinstance(card.get("link"), dict) and card["link"].get("carrier") is None:
            card["link"].update(carrier=read["carrier"], speed_mbps=read["speed_mbps"])
    return shown


def links_line(links):
    if not links:
        return "no wired card"
    words = {True: "carrier", False: "no carrier", None: "not read"}
    return ", ".join(f"{name} {words[v['carrier']]}" + (f" {v['speed_mbps']} Mb/s" if v["speed_mbps"] else "")
                     + f" (was {v['before'] or 'unknown'})" for name, v in sorted(links.items()))


def read_results(found, say):
    """The first-boot reports the installed systems wrote onto this stick (doku.first-boot-report/1, results/): each
    one's name, host, first-boot time and SHA-256 on the console (point 10), read bounded, never trusted: a claim."""
    from . import installation_result
    directory = found.data / "results"
    if directory.is_symlink() or not directory.is_dir():
        return
    names = sorted(p.name for p in directory.iterdir())
    for name in names[:20]:
        path = directory / name
        try:
            claimed = installation_result.read_report_file(path)
            digest = hashlib.sha256(read_file(path, installation_result.REPORT_FILE_MAX)).hexdigest()
            say(f"{MARK} result {observation.printable(name)[:80]}: host "
                f"{observation.printable(installation_result.first_line(claimed['hostname']))[:80]}, done "
                f"{observation.printable(installation_result.first_line(claimed['done']))[:40]}, sha256 {digest}")
        except Exception as error:  # noqa: BLE001 a damaged or forged file is named, nothing more
            say(f"{MARK} result {observation.printable(name)[:80]}: not read ({reason_of(error)})")
    if len(names) > 20:
        say(f"{MARK} results: {len(names) - 20} more not shown")


class Stopped(Exception):
    """A signal (the terminal gone, a termination) while the console runs."""


def console(found, context, seen, host, clock, loop, say=print, observe=None):
    """The terminal interface on this console; True when it handed off a confirmed plan. Any other end (an exception, a
    signal, the terminal gone) clears the handoff and says so (review 1, finding 4): nothing a person did not finish
    confirming survives into the next boot."""
    import signal
    from .tui import app
    directory = private(found.data / "session")
    handoff = model.FileHandoff(directory / "handoff")
    handoff.clear()
    session = model.start(context, seen, clock())
    environment = app.Environment(clock=clock, observe=observe or host.collect, deliver=handoff,
                                  report_path=directory / "report.txt", void=handoff.clear, handed_note=HANDED_NOTE)

    def stop(number, _frame):
        raise Stopped(signal.Signals(number).name)
    saved = {n: signal.signal(n, stop) for n in (signal.SIGHUP, signal.SIGTERM)}
    try:
        (loop or app.main)(session, environment)
    except BaseException as error:
        handoff.clear()
        say(f"{MARK} console stopped ({reason_of(error)}): the handoff was cleared; nothing will be installed")
        raise Refused(f"the console stopped ({reason_of(error)}); the handoff was cleared") from None
    finally:
        for number, handler in saved.items():
            signal.signal(number, handler)
    return handoff.directory.is_dir() and not handoff.directory.is_symlink()


def main(host=None, clock=plan.utcnow, loop=None, say=print, mounts=MOUNTS):
    """The whole boot (see the module's text); returns 0, or raises Refused (the launcher then leaves a shell)."""
    host = host or Host()
    try:
        host.settle()
    except Refused as refusal:  # not fatal: what is not listed yet fails the identity or the comparison, closed
        say(f"{MARK} udev did not settle ({refusal}): going on; a disk not yet listed makes a comparison refuse")
    found = identify(host, mounts)
    mount(host, found)
    say(f"{MARK} stick {found.disk} ({found.value})")
    housekeeping(found, say)
    if handoff_dir(found).exists() or handoff_dir(found).is_symlink():
        if boot_step(found, host, clock(), say):  # armed, and the restart asked for (arm_and_restart)
            return 0
    read_results(found, say)
    seen = discover(found, host, clock(), say)
    context = offered(found, seen, say, host.ask, clock()) or universal_context(found)
    links = host.read_links()
    say(f"{MARK} links, each card up for a moment with IPv6 off and no address: {links_line(links)}")

    def observe():  # the console's re-read: the collector, then the links again
        return keep_reading(found, with_links(host.collect(), host.read_links()), clock())
    handed = console(found, context, keep_reading(found, with_links(seen, links), clock()), host, clock, loop, say,
                     observe)
    host.sync()
    if handed:
        say(f"{MARK} handed off: the machine restarts for the boot step")
        host.reboot()
    else:
        say(f"{MARK} nothing handed off: the observation and the report stay on the stick; the machine powers off")
        host.poweroff()
    return 0


def entry(run=None):
    """The launcher's call: any failure printed for the operator, exit 1 (the launcher then leaves a shell). Every
    exception is caught (review 2, finding 1), a failing print too: the launcher's shell follows whatever happened."""
    try:
        return (run or main)()
    except Exception as error:  # noqa: BLE001
        word = "refused" if isinstance(error, Refused) else "stopped"
        try:
            print(f"{MARK} {word}: {reason_of(error)}", flush=True)
        except Exception:  # noqa: BLE001 the console itself is gone
            pass
        return 1
