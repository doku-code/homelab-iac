"""The single provisioning stick (#1234, #1236): one GPT disk image for every machine, built in files without root.

Layout (the feasibility assessment on #1234, section 1):

  1 PROVBOOT     FAT32, ESP  Debian's signed shim and GRUB (our menu, its one-time flag in grubenv) and Proxmox's own
                             signed shim and GRUB, taken from the official ISO (our installer entry)
  2 PVEREL       FAT32       one Proxmox VE release: vmlinuz, initrd.img and pve.iso from `prepare-iso --fetch-from
                             partition --pxe`, its two loaders and SHA256SUMS
  3 PROVLIVE     ext4        the pinned Debian live image as one file, booted by GRUB's loopback and live-boot's findiso
  4 PROXMOX-AIS  FAT32       answer.toml only, between an approval and the next discovery (the installer looks for the
                             label proxmox-ais as given, in upper case and in lower case)
  5 PROVDATA     ext4        observations, plans and results (empty when built)

Boot: Debian's shim and GRUB start our menu, whose default is the discovery system. The installer entry exists only
when the one-time flag next_entry=install is in grubenv: the menu clears it, reads it back and starts the installer
only if the clearing held; otherwise it stays on discovery. The installer entry chainloads Proxmox's shim, whose GRUB
loads the release's kernel and initial RAM disk and adds pve.iso to it as /proxmox.iso (`newc:`), which the installer's
early boot mounts instead of searching the disks for its medium. Nothing of the official installer is changed apart
from prepare-iso.

Two recipes run in the pinned assistant container, both writing only into their run's own directory:
release_script once per Proxmox release (no secret: the first-boot script is the same for every machine) and
assembly_script per stick. A stick built with an answer is sensitive (the root password's hash, the public keys):
mode 0600, never committed or published, deleted with its plan. Without an answer and the flag it is the reusable
stick: the live system's arm step (a later increment) writes them.
"""
import datetime
import hashlib
import json
import math
import os
import re
import shutil
import tempfile
import tomllib
from pathlib import Path

from . import Refused, __version__
from .iso import STAGING, assistant_setup, container_name, sha256_file, write_private

RELEASE_SCHEMA = "doku.stick-release/1"
STICK_SCHEMA = "doku.stick-manifest/1"
MIB = 1 << 20
SECTOR = 512
ANSWER_LABEL = "proxmox-ais"  # prepare-iso's default --partition-label
RELEASE_FILES = ("vmlinuz", "initrd.img", "pve.iso", "loaders/shimx64.efi", "loaders/grubx64.efi")
LIVE_FILE = "live.iso"
GRUBENV_BYTES = 1024
# The automated entry of the official ISO's boot/grub/grub.cfg (9.3-1), read by the assessment (#1234 comment 5146).
INSTALLER_PARAMETERS = ("ro", "ramdisk_size=16777216", "rw", "quiet", "splash=silent", "proxmox-start-auto-installer")
QUIET = ("quiet", "splash", "splash=silent")
SERIAL_CONSOLE = ("console=tty0", "console=ttyS0,115200")
TYPES = {"esp": "C12A7328-F81F-11D2-BA4B-00A0C93EC93B", "data": "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7",
         "linux": "0FC63DAF-8483-4772-8E79-3D69D8477DE4"}
# Fixed sizes in MiB, or what a partition holds (sized to it): small, the image is sparse.
PARTITIONS = (
    {"number": 1, "label": "PROVBOOT", "fs": "vfat", "type": "esp", "mib": 64},
    {"number": 2, "label": "PVEREL", "fs": "vfat", "type": "data", "holds": "release"},
    {"number": 3, "label": "PROVLIVE", "fs": "ext4", "type": "linux", "holds": "live"},
    {"number": 4, "label": "PROXMOX-AIS", "fs": "vfat", "type": "data", "mib": 64},
    {"number": 5, "label": "PROVDATA", "fs": "ext4", "type": "linux", "mib": 64},
)
FIRST_MIB = 1  # the GPT before the first partition, and its backup after the last
# The single-media stick (#1236 increment 3; the lead's decisions, comment 5488): the live system boots into the
# launcher on PROVLIVE (media.py) instead of its default target; PROVDATA carries the stick's settings, its marker and
# the bundles, one directory per named machine.
# live-media=removable-usb: live-boot examines removable USB disks only, never falls back to the others (so it never
# mounts, or replays the journal of, a target machine's own partitions; the lead's reading of live-boot, comment 5499);
# a medium that is not removable USB does not start. doku.partuuid=: the PROVLIVE partition GRUB started from, compared
# by media.identify (review 1, finding 1).
# nonetworking: live-boot writes no /etc/network/interfaces. Without it every wired card is "allow-hotplug, inet dhcp"
# and up before the launcher runs: frames on the network, and a link media.read_links may not read (run 5, 28 frames;
# 9990-netbase.sh of live-boot 20250815 read in the pinned image, whose own file names no card).
MEDIA_PARAMETERS = ("live-media=removable-usb", "nonetworking", "systemd.run=/run/live/findiso/doku/launch",
                    "systemd.run_success_action=none", "systemd.run_failure_action=none", "doku.partuuid=$doku_partuuid")
MEDIA_DIR = "doku"  # on PROVLIVE, beside the live image: launch, SHA256SUMS, pkg/doku_proxmox_bootstrap
STICK_CONTRACT = "doku.provisioning-stick/1"  # PROVDATA/stick.json: what first boot looks for before it writes
BUNDLE_FILES = ("input.json", "envelope.json", "settings.json")
CRYPT_FILE = "password.crypt"
BUNDLE_NAME = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
PACKAGE = Path(__file__).resolve().parent
MEDIA_SOURCE = "/media-source"  # in the container: the trees as the controller wrote them, read-only


def fitted(content_bytes):
    """MiB for a partition holding content_bytes: 3 % and 32 MiB for the file system's own structures."""
    return math.ceil((content_bytes * 1.03 + 32 * MIB) / MIB)


def layout(release_bytes, live_bytes):
    """The partitions with their start and size in sectors, and the image's size in bytes."""
    holds = {"release": release_bytes, "live": live_bytes}
    parts, mib = [], FIRST_MIB
    for p in PARTITIONS:
        size = p["mib"] if "mib" in p else fitted(holds[p["holds"]])
        parts.append({**{k: p[k] for k in ("number", "label", "fs", "type")},
                      "start": mib * MIB // SECTOR, "sectors": size * MIB // SECTOR})
        mib += size
    return parts, (mib + FIRST_MIB) * MIB


def sfdisk_script(parts):
    lines = ["label: gpt", "unit: sectors", f"first-lba: {FIRST_MIB * MIB // SECTOR}"]
    lines += [f'start={p["start"]}, size={p["sectors"]}, type={TYPES[p["type"]]}, name="{p["label"]}"' for p in parts]
    return "\n".join(lines) + "\n"


def grubenv(armed):
    """GRUB's environment block: 1024 bytes, padded with '#' (grub-editenv's format); armed: the one-time flag."""
    text = "# GRUB Environment Block\n" + ("next_entry=install\n" if armed else "")
    return (text + "#" * (GRUBENV_BYTES - len(text))).encode()


def flag_of(block):
    """The one-time flag a grubenv block holds: 'install', another value, or None."""
    if len(block) != GRUBENV_BYTES or not block.startswith(b"# GRUB Environment Block\n"):
        raise Refused("grubenv: not a 1024-byte GRUB environment block")
    for line in block.decode("ascii", "replace").splitlines()[1:]:
        if line.startswith("next_entry="):
            return line.split("=", 1)[1]
    return None


def parameters(words, serial):
    words = [w for w in words if not (serial and w in QUIET)]
    return " ".join(words + (list(SERIAL_CONSOLE) if serial else []))


def terminal(serial):
    if not serial:
        return []
    return ["serial --unit=0 --speed=115200", "terminal_input console serial", "terminal_output console serial"]


def disk_of_root():
    """The stick's own disk from GRUB's root (the ESP it started from, e.g. hd0,gpt1): the release and the live system
    are read from the same disk, never found by label on another (a second stick, an old disk)."""
    return ["regexp --set=1:doku_disk '^([^,]+),' \"$root\"",
            'if [ -z "$doku_disk" ]; then echo "doku: the stick\'s own disk is unknown ($root): nothing is started"; '
            "sleep 60; halt; fi"]


def menu(live, serial=False, media=False):
    """Debian GRUB's configuration (EFI/debian/grub.cfg, its prefix): discovery by default; the installer entry is
    defined only after the one-time flag was found, cleared and read back cleared. media: the live system starts the
    launcher on PROVLIVE (MEDIA_PARAMETERS) instead of its own default target."""
    words = [w for w in live["parameters"].replace("${iso_path}", f"/{LIVE_FILE}").split()]
    words += list(MEDIA_PARAMETERS) if media else []
    lines = ["# doku-proxmox-bootstrap stick menu: generated; the stick's state is grubenv beside it", *terminal(serial),
             "set timeout_style=menu", "set timeout=5", "set default=discovery", "set doku_armed=no",
             *disk_of_root(),
             "load_env --file $prefix/grubenv next_entry",
             'if [ "$next_entry" = "install" ]; then',
             "  set next_entry=",
             "  save_env --file $prefix/grubenv next_entry",
             "  set next_entry=unread",
             "  load_env --file $prefix/grubenv next_entry",
             '  if [ -z "$next_entry" ]; then',
             "    set doku_armed=yes", "    set default=install", "    set timeout=0",
             "  else",
             '    echo "doku: the one-time flag could not be cleared: the installer is not started"', "    sleep 10",
             "  fi",
             "fi",
             "menuentry 'Discovery (Debian live)' --id discovery {",
             "  set root=($doku_disk,gpt3)",
             *(["  probe --part-uuid --set=doku_partuuid ($doku_disk,gpt3)"] if media else []),
             f"  loopback loop /{LIVE_FILE}",
             f"  linux (loop){live['kernel']} {parameters(words, serial)}",
             f"  initrd (loop){live['initrd']}",
             "}",
             'if [ "$doku_armed" = "yes" ]; then',
             "  menuentry 'Install Proxmox VE (the approved plan, once)' --id install {",
             "    set root=($doku_disk,gpt1)",
             "    chainloader /EFI/pve-installer/shimx64.efi",
             "  }",
             "fi"]
    return "\n".join(lines) + "\n"


def installer_menu(serial=False, newc=True):
    """Proxmox GRUB's configuration (EFI/proxmox/grub.cfg, its prefix): the release's kernel and initial RAM disk,
    pve.iso added to it as /proxmox.iso. newc=False only for the validation's negative control (the installer must then
    search for its medium and not find it)."""
    initrd = "initrd /initrd.img" + (" newc:proxmox.iso:/pve.iso" if newc else "")
    lines = ["# doku-proxmox-bootstrap installer entry: generated", *terminal(serial), *disk_of_root(),
             "set root=($doku_disk,gpt2)",
             "rmmod tpm",  # the TPM verifier buffers each file whole: 1.7 GiB would not fit (#1234, section F)
             f"linux /vmlinuz {parameters(INSTALLER_PARAMETERS, serial)}", initrd, "boot"]
    return "\n".join(lines) + "\n"


def pinned_stem(settings):
    return f"proxmox-ve_{settings['iso']['release']}"


# What the release stage reads back from the prepared pve.iso, with the container's xorriso: the official inspect-iso
# cannot read the --pxe output (run 1 of #1236, comments 5245 and 5246): --pxe removes /boot, the El Torito catalogue
# still names its boot image past the shortened image's end, xorriso reports that as SORRY and exits 32, inspect-iso
# fails. Read at the threshold FAILURE, the known SORRY passes and a missing or unreadable file does not (exit 5).
READBACK = {"/auto-installer-mode.toml": "auto-installer-mode.toml", "/proxmox-first-boot": "proxmox-first-boot",
            "/.disk/info": "disk-info"}
KNOWN_SORRY = re.compile(r"libburn : SORRY : Read start address [0-9]+s larger than number of readable blocks [0-9]+")
TOLERANT = "xorriso -return_with FAILURE 32 -osirrox on -indev /work/release/pve.iso"
# Every exit of the recipe, a failed one and a signal included, hands the run's directory back to the host user: under
# a rootful engine a failed release left root-owned files the stage could not remove (run 1, finding 7 again).
HAND_BACK = ("trap 'chown -R \"$HOST_IDS\" /work 2>/dev/null || true' EXIT && trap 'exit 143' TERM && trap 'exit 129' HUP "
             "&& trap 'exit 130' INT")


def release_script(assistant, source, stem, staging=STAGING, fetch=None):
    """Once per release: the partition-mode, PXE-ready files of the pinned ISO, read back (READBACK, by the container's
    xorriso: the mode file, the first-boot script, the disk info; whether /answer.toml is there); the two Proxmox
    loaders taken from the official ISO itself (efi.img's shim, the disk GRUB); their checksums."""
    extract = " ".join(f"-extract {inside} /work/readback/{name}" for inside, name in READBACK.items())
    steps = [HAND_BACK] + assistant_setup(assistant, ("ca-certificates", "curl", "xorriso", "mtools")) + [
        "mkdir -p /work/release/loaders /work/readback",
        f"proxmox-auto-install-assistant prepare-iso {source} --fetch-from {mode_of(fetch)} "
        + (f"--url {fetch['url']} --cert-fingerprint {fetch['cert_fingerprint']} " if fetch else "")
        + f"--on-first-boot /work/first-boot.sh --pxe --output /work/release --tmp {staging}",
        f"mv /work/release/{stem}-auto-from-{suffix_of(fetch)}.iso /work/release/pve.iso",
        f"{TOLERANT} {extract} 2> /work/readback/xorriso.log",
        f"if {TOLERANT} -extract /answer.toml /work/readback/answer.toml 2>/dev/null; then echo present; else echo absent; fi "
        "> /work/readback/answer",
        f"xorriso -osirrox on -indev {source} -extract /efi.img /work/efi.img "
        "-extract /boot/grubx64.efi.signed /work/release/loaders/grubx64.efi 2>/dev/null",
        "mcopy -n -i /work/efi.img ::/EFI/BOOT/BOOTX64.EFI /work/release/loaders/shimx64.efi",
        "rm -f /work/efi.img",
        "chmod -R u+w /work/release",
        "cd /work/release && sha256sum " + " ".join(RELEASE_FILES) + " > SHA256SUMS",
    ]
    return " && ".join(steps)


def mode_of(fetch):
    return "http" if fetch else "partition"


def suffix_of(fetch):
    """How the assistant names the ISO: the mode, then what is built in (address, certificate fingerprint)."""
    return "http-url-fp" if fetch else "partition"


HTTP_URL = re.compile(r"https://[0-9]{1,3}(\.[0-9]{1,3}){3}/answer")
HTTP_FINGERPRINT = re.compile(r"([0-9A-F]{2}:){31}[0-9A-F]{2}")


def checked_fetch(fetch):
    """The network installation's fetch settings (#1237): the answer service's address and certificate pin, nothing
    else (no token: nothing secret in a release)."""
    if fetch is not None and (set(fetch) != {"url", "cert_fingerprint"} or not HTTP_URL.fullmatch(fetch["url"] or "")
                              or not HTTP_FINGERPRINT.fullmatch(fetch["cert_fingerprint"] or "")):
        raise Refused("the network release needs https://<VM address>/answer and its certificate's SHA-256 pin")
    return fetch


def disk_info(text):
    """/.disk/info as the cd builder writes it and the assistant reads it: shell-style KEY='value' lines."""
    found = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        found[key.strip()] = value.strip().strip("'\"")
    return found


def check_readback(readback, settings, first_boot, fetch=None):
    """The prepared pve.iso proves itself (READBACK): fetch mode partition with the default label and no HTTP
    setting, the pinned product and release, the planned first-boot script by digest, no answer file; xorriso's log
    holds no SORRY but the known one (anything worse already fails the read)."""
    readback = Path(readback)
    try:
        log = (readback / "xorriso.log").read_text(errors="replace")
        mode_text = (readback / "auto-installer-mode.toml").read_text()
        info = disk_info((readback / "disk-info").read_text(errors="replace"))
        script = (readback / "proxmox-first-boot").read_bytes()
        answer = (readback / "answer").read_text().strip()
    except OSError:
        raise Refused("the prepared ISO was not read back in full: no release is kept") from None
    sorry = [line.strip() for line in log.splitlines() if ": SORRY :" in line and not KNOWN_SORRY.search(line)]
    if sorry or re.search(r": (FAILURE|FATAL|ABORT) :", log):
        raise Refused("xorriso reported more than the known SORRY of a --pxe image while reading it back: no release is kept")
    try:
        mode = tomllib.loads(mode_text)
    except tomllib.TOMLDecodeError:
        raise Refused("auto-installer-mode.toml of the prepared ISO is not TOML: no release is kept") from None
    want_http = {"url": fetch["url"], "cert_fingerprint": fetch["cert_fingerprint"]} if fetch else {}
    if mode.get("mode") != mode_of(fetch) or mode.get("partition_label", ANSWER_LABEL) != ANSWER_LABEL \
            or set(mode) - {"mode", "partition_label", "http"} or mode.get("http", {}) != want_http:
        raise Refused(f"the prepared ISO's mode is not fetch mode {mode_of(fetch)} with the planned settings (and no "
                      "token): no release is kept")
    release = f"{info.get('RELEASE')}-{info.get('ISORELEASE')}"
    if info.get("PRODUCT") != "pve" or not info.get("PRODUCTLONG", "").startswith("Proxmox VE") or release != settings["iso"]["release"]:
        raise Refused(f"the prepared ISO is not Proxmox VE {settings['iso']['release']} (its disk info): no release is kept")
    if hashlib.sha256(script).hexdigest() != hashlib.sha256(first_boot).hexdigest():
        raise Refused("the prepared ISO's first-boot script is not the planned one: no release is kept")
    if answer != "absent" or (readback / "answer.toml").exists():
        raise Refused("the prepared ISO holds an answer file: no release is kept")


BUILD = "/tmp/doku-stick"  # in the container, not mounted


def assembly_script(loaders, parts, total_bytes, with_answer, media=False):
    """Per stick, in the pinned container, all in one file (no loop device, no mount): Debian's shim and GRUB from
    their pinned packages, the release checked, the GPT, each file system written at its partition's offset."""
    s, g = loaders["shim"], loaders["grub"]
    by = {p["label"]: p for p in parts}

    def at(label):
        p = by[label]
        return p["start"], p["start"] * SECTOR, p["sectors"] * SECTOR // 1024

    # The packages and the ESP's tree are built in the container's own /tmp (BUILD), never in the mounted work
    # directory: a failed or interrupted assembly under a rootful engine leaves no root-owned directory there (security
    # review of #1236, finding 7); only stick.img and loaders.sha256 are written into /work.
    steps = [
        "set -eu",
        "apt-get update -qq",
        "apt-get install -y -qq --no-install-recommends ca-certificates curl fdisk dosfstools mtools e2fsprogs >/dev/null",
        f"mkdir -p {BUILD}", "cd /work",
        f"curl -fsSL -o {BUILD}/shim.deb '{s['url']}'", f"echo '{s['sha256']}  {BUILD}/shim.deb' | sha256sum -c --quiet",
        f"curl -fsSL -o {BUILD}/grub.deb '{g['url']}'", f"echo '{g['sha256']}  {BUILD}/grub.deb' | sha256sum -c --quiet",
        f"dpkg-deb -x {BUILD}/shim.deb {BUILD}/debs", f"dpkg-deb -x {BUILD}/grub.deb {BUILD}/debs",
        "(cd /release; sha256sum -c --quiet SHA256SUMS)",
        f"mkdir -p {BUILD}/esp/EFI/BOOT {BUILD}/esp/EFI/debian {BUILD}/esp/EFI/pve-installer {BUILD}/esp/EFI/proxmox",
        f"cp {BUILD}/debs/usr/lib/shim/shimx64.efi.signed {BUILD}/esp/EFI/BOOT/BOOTX64.EFI",
        f"cp {BUILD}/debs/usr/lib/grub/x86_64-efi-signed/grubx64.efi.signed {BUILD}/esp/EFI/BOOT/grubx64.efi",
        f"cp /release/loaders/shimx64.efi /release/loaders/grubx64.efi {BUILD}/esp/EFI/pve-installer/",
        f"cp menu/debian.cfg {BUILD}/esp/EFI/debian/grub.cfg", f"cp menu/grubenv {BUILD}/esp/EFI/debian/grubenv",
        f"cp menu/proxmox.cfg {BUILD}/esp/EFI/proxmox/grub.cfg",
        f"(cd {BUILD}; sha256sum esp/EFI/BOOT/BOOTX64.EFI esp/EFI/BOOT/grubx64.efi) > loaders.sha256",
        f"truncate -s {total_bytes} stick.img",
        "sfdisk --quiet stick.img < menu/layout.sfdisk",
    ]
    for label in ("PROVBOOT", "PVEREL", "PROXMOX-AIS"):
        sector, offset, kib = at(label)
        small = " -s 1" if label != "PVEREL" else ""
        steps.append(f"mkfs.fat -F 32{small} -n {label} --offset {sector} stick.img {kib} >/dev/null")
        if label == "PROVBOOT":
            steps.append(f"mcopy -s -i stick.img@@{offset} {BUILD}/esp/EFI ::/")
        elif label == "PVEREL":
            steps.append(f"mcopy -i stick.img@@{offset} /release/vmlinuz /release/initrd.img /release/pve.iso "
                         "/release/SHA256SUMS ::/")
            steps.append(f"mcopy -s -i stick.img@@{offset} /release/loaders ::/")
        elif with_answer:
            steps.append(f"mcopy -i stick.img@@{offset} ais/answer.toml ::/answer.toml")
    if media:
        # The launcher and PROVDATA's tree as root's, whatever uid the controller has (mke2fs -d records the owner it
        # sees): copied inside the container from their read-only mounts, then owned by root, nobody else writing.
        steps += [f"cp -R {MEDIA_SOURCE}/{MEDIA_DIR} /livefs/{MEDIA_DIR}", f"cp -R {MEDIA_SOURCE}/datafs {BUILD}/datafs",
                  f"chown -R 0:0 /livefs/{MEDIA_DIR} {BUILD}/datafs", f"chmod -R go-w /livefs/{MEDIA_DIR}",
                  f"chmod -R go-rwx {BUILD}/datafs"]
    for label, source in (("PROVLIVE", " -d /livefs"), ("PROVDATA", f" -d {BUILD}/datafs" if media else "")):
        _, offset, kib = at(label)
        steps.append(f"mke2fs -q -t ext4 -L {label} -m 0 -E offset={offset},root_owner=0:0{source} stick.img {kib}k")
    steps += ["sfdisk --verify stick.img >/dev/null", 'chown "$HOST_IDS" stick.img loaders.sha256']
    return " && ".join(steps)


def check_loaders(loaders):
    try:
        for name in ("shim", "grub"):
            pin = loaders[name]
            if not re.fullmatch(r"https://snapshot\.debian\.org/archive/debian/[0-9]{8}T[0-9]{6}Z/pool/main/"
                                r"[a-z0-9]/[a-z0-9.+-]+/[A-Za-z0-9.+~_-]+_amd64\.deb", pin["url"]):
                raise Refused(f"settings.stick.{name}.url: a snapshot.debian.org pool URL of an amd64 package")
            if not re.fullmatch(r"[0-9a-f]{64}", pin["sha256"]) or not re.fullmatch(r"[A-Za-z0-9.+~:-]+", pin["version"]):
                raise Refused(f"settings.stick.{name}: its SHA-256 and exact version")
    except (KeyError, TypeError) as error:
        raise Refused(f"settings.stick: missing or malformed ({error})") from None
    return loaders


def recipe_digest(settings):
    """Both recipes and their pins, by placeholders: what a release or stick manifest names as its recipe."""
    parts, total = layout(0, 0)
    return hashlib.sha256(json.dumps({
        "assistant": settings["assistant"], "loaders": settings["stick"],
        "release": release_script(settings["assistant"], "/source/SOURCE", "STEM"),
        "assembly": assembly_script(settings["stick"], parts, total, True)}, sort_keys=True).encode()).hexdigest()


def run_container(engine, run, box, mounts, image, script, env):
    argv = [engine, "run", "--rm", "--name", container_name(box), "-e", f"HOST_IDS={os.getuid()}:{os.getgid()}"]
    for host, inside, mode in mounts:
        argv += ["-v", f"{host}:{inside}:{mode}"]
    return run(argv + [image, "sh", "-c", script], env=env)


def build_release(settings, workdir, source_iso, first_boot, engine, run, env=None, now=None, fetch=None):
    """The release directory (workdir/release) and its manifest. The official ISO checked first; the files read
    back (fetch mode partition, the default label) and checked against SHA256SUMS before they replace an older one."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    workdir = Path(workdir)
    if sha256_file(source_iso) != settings["iso"]["sha256"]:
        raise Refused(f"{Path(source_iso).name}: its sha256 differs from the pinned one; not used")
    source = Path(source_iso).resolve()
    box = Path(tempfile.mkdtemp(prefix="run-", dir=workdir))
    try:
        write_private(box / "first-boot.sh", first_boot, 0o700)
        script = release_script(settings["assistant"], f"/source/{source.name}", pinned_stem(settings),
                                fetch=checked_fetch(fetch))
        result = run_container(engine, run, box, [(source.parent, "/source", "ro"), (box.resolve(), "/work", "rw")],
                               settings["assistant"]["image"], script, env)
        made = box / "release"
        if result.returncode != 0 or not all((made / f).is_file() for f in RELEASE_FILES):
            raise Refused("the assistant failed: no release is kept")
        check_readback(box / "readback", settings, first_boot, fetch)
        files = {f: {"sha256": sha256_file(made / f), "bytes": (made / f).stat().st_size} for f in RELEASE_FILES}
        listed = {line.split(None, 1)[1].strip(): line.split()[0]
                  for line in (made / "SHA256SUMS").read_text().splitlines() if line.strip()}
        if listed != {f: v["sha256"] for f, v in files.items()}:
            raise Refused("SHA256SUMS does not list the files as they are: no release is kept")
        record = {"schema": RELEASE_SCHEMA, "generator": __version__, "made": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "source_iso": {"release": settings["iso"]["release"], "sha256": settings["iso"]["sha256"]},
                  "first_boot_sha256": hashlib.sha256(first_boot).hexdigest(),
                  "assistant": f"{settings['assistant']['package_version']} {settings['assistant']['image']}",
                  "recipe": recipe_digest(settings), "files": files}
        if fetch:
            record["fetch"] = {"mode": "http", **fetch}
        write_private(made / "release.json", (json.dumps(record, indent=2, sort_keys=True) + "\n").encode())
        final = workdir / "release"
        shutil.rmtree(final, ignore_errors=True)
        made.rename(final)
    except Refused as refused:
        shutil.rmtree(box, ignore_errors=True)
        if box.exists():  # the message must not say that nothing is kept when the run's directory is still there
            raise Refused(f"{refused}; the run's directory {box} is left: it could not be removed") from None
        raise
    finally:
        shutil.rmtree(box, ignore_errors=True)
    return final, record


def check_release(release_dir, settings, first_boot):
    """The release a stick is assembled from: its manifest matches the pins and the first-boot script, its files their
    checksums (read in full: a changed byte refuses)."""
    release_dir = Path(release_dir)
    try:
        record = json.loads((release_dir / "release.json").read_text())
    except (OSError, ValueError):
        raise Refused(f"{release_dir}: no readable release.json: build the release first") from None
    want = {"schema": RELEASE_SCHEMA, "source_iso": {"release": settings["iso"]["release"], "sha256": settings["iso"]["sha256"]},
            "first_boot_sha256": hashlib.sha256(first_boot).hexdigest(), "recipe": recipe_digest(settings)}
    for key, value in want.items():
        if record.get(key) != value:
            raise Refused(f"{release_dir}: release.json {key} is not this site's ({record.get(key)!r}): build the release again")
    if "fetch" in record:
        raise Refused(f"{release_dir}: the network installation's release, not the stick's")
    for name in RELEASE_FILES:
        path = release_dir / name
        if not path.is_file() or sha256_file(path) != record["files"].get(name, {}).get("sha256"):
            raise Refused(f"{release_dir}/{name}: missing or not the file the release recorded")
    return record


def media_tree(directory):
    """PROVLIVE's doku/: the launcher, this package (no byte code) and SHA256SUMS over both, as launch.sh checks them."""
    doku = directory / MEDIA_DIR
    files = sorted(p for p in PACKAGE.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc")
    for source in files:
        target = doku / "pkg" / PACKAGE.name / source.relative_to(PACKAGE)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    shutil.copyfile(PACKAGE / "launch.sh", doku / "launch")
    (doku / "launch").chmod(0o755)
    listed = sorted(p for p in doku.rglob("*") if p.is_file())
    sums = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  ./{p.relative_to(doku)}\n" for p in listed)
    (doku / "SHA256SUMS").write_text(sums)
    return doku, hashlib.sha256(sums.encode()).hexdigest(), sum(p.stat().st_size for p in doku.rglob("*") if p.is_file())


ONSITE_FILES = ("envelope.json", "settings.json")


def bundle_files(directory):
    """The JSON files of a bundle: an on-site selection's has no input (#1236 comment 5546)."""
    return ONSITE_FILES if not (Path(directory) / "input.json").exists() else BUNDLE_FILES


def check_onsite_bundle(directory, settings, now, first_boot):
    from . import answer, envelope
    name = directory.name
    present = sorted(p.name for p in directory.iterdir())
    if present != sorted((*ONSITE_FILES, CRYPT_FILE)) or any((directory / f).is_symlink() for f in present):
        raise Refused(f"bundle {name}: holds {present}, not exactly {sorted((*ONSITE_FILES, CRYPT_FILE))}")
    try:
        made, site = (json.loads((directory / f).read_text()) for f in ONSITE_FILES)
    except ValueError:
        raise Refused(f"bundle {name}: a file is not JSON") from None
    if site != json.loads(json.dumps(settings)):
        raise Refused(f"bundle {name}: made with other settings than this stick's")
    if first_boot is None:
        raise Refused(f"bundle {name}: an on-site bundle is checked against the first-boot script")
    try:
        envelope.read_onsite(made, settings, first_boot, now)
        if made["intent"]["host"]["hostname"] != name:
            raise Refused(f"its authorization is for host {made['intent']['host']['hostname']}")
    except Refused as refused:
        raise Refused(f"bundle {name}: {refused}") from None
    crypt = (directory / CRYPT_FILE).read_text().strip()
    if not answer.HASH.fullmatch(crypt) or not crypt.startswith(f"$6${answer.onsite_salt(made['intent'])}$"):
        raise Refused(f"bundle {name}: {CRYPT_FILE} is not this host's root-password crypt")
    return name, made["expires"]


def check_bundle(directory, settings, now, first_boot=None):
    """A bundle directory (the bundle stage's): its name the input's host, exactly its files, the input checked, the
    envelope for that input and inside its window now, the crypt this host's, the settings this stick's. An on-site
    selection's (the onsite-bundle stage's, no input): its authorization unaltered, inside its window, made with these
    settings and this first-boot script, the crypt of its intent's salt."""
    from . import answer, deployment_input, envelope
    directory = Path(directory)
    name = directory.name
    if not BUNDLE_NAME.fullmatch(name) or directory.is_symlink() or not directory.is_dir():
        raise Refused(f"bundle {name!r}: not a bundle directory")
    if bundle_files(directory) == ONSITE_FILES:
        return check_onsite_bundle(directory, settings, now, first_boot)
    present = sorted(p.name for p in directory.iterdir())
    if present != sorted((*BUNDLE_FILES, CRYPT_FILE)) or any((directory / f).is_symlink() for f in present):
        raise Refused(f"bundle {name}: holds {present}, not exactly {sorted((*BUNDLE_FILES, CRYPT_FILE))}")
    try:
        document, made, site = (json.loads((directory / f).read_text()) for f in BUNDLE_FILES)
    except ValueError:
        raise Refused(f"bundle {name}: a file is not JSON") from None
    if site != json.loads(json.dumps(settings)):
        raise Refused(f"bundle {name}: made with other settings than this stick's")
    try:
        document = deployment_input.check(document, settings["deployment_profiles"], settings["iso"]["release"])
        if document["host"]["hostname"] != name:
            raise Refused(f"its input is for host {document['host']['hostname']}")
        envelope.read(made, document, now)
    except Refused as refused:
        raise Refused(f"bundle {name}: {refused}") from None
    crypt = (directory / CRYPT_FILE).read_text().strip()
    if not answer.HASH.fullmatch(crypt) or not crypt.startswith(f"$6${answer.salt(document)}$"):
        raise Refused(f"bundle {name}: {CRYPT_FILE} is not this host's root-password crypt")
    return name, made["expires"]


def data_tree(directory, settings, bundles, now, handoff=None, first_boot=None):
    """PROVDATA's content: the stick's marker, its settings as JSON (no secret), and each bundle, private. handoff: a
    handoff directory (model.FileHandoff's files) put at session/handoff, the single-media run's controls only."""
    data = directory / "datafs"
    data.mkdir(mode=0o700)
    write_private(data / "stick.json", (json.dumps({"contract": STICK_CONTRACT, "generator": __version__,
                                                    "made": now.strftime("%Y-%m-%dT%H:%M:%SZ")}, indent=2, sort_keys=True)
                                        + "\n").encode())
    write_private(data / "settings.json", (json.dumps(settings, indent=2, sort_keys=True) + "\n").encode())
    names = []
    if bundles:
        (data / "bundle").mkdir(mode=0o700)
    for source in bundles:
        name, expires = check_bundle(source, settings, now, first_boot)
        if name in names:
            raise Refused(f"bundle {name}: given twice")
        target = data / "bundle" / name
        target.mkdir(mode=0o700)
        for file in (*bundle_files(source), CRYPT_FILE):
            write_private(target / file, (Path(source) / file).read_bytes())
        names.append(name)
    if handoff is not None:
        from .tui import model
        (data / "session").mkdir(mode=0o700)
        (data / "session/handoff").mkdir(mode=0o700)
        for file in model.FileHandoff.FILES:
            write_private(data / "session/handoff" / file, (Path(handoff) / file).read_bytes())
    return data, names


def assemble(settings, release_dir, live_iso, answer_text, workdir, name, engine, run, first_boot, plan=None,
             serial=False, newc=True, armed=None, env=None, now=None, media=None, handoff=None):
    """A stick image in workdir (mode 0600) and its manifest. answer_text: the plan's answer, written to PROXMOX-AIS
    (None: the partition stays empty); armed: the one-time flag, by default set exactly when there is an answer.
    With a plan, the release's first-boot script and source ISO must be the plan's. newc and armed=True without an
    answer are the validation's negative variants; the CLI builds neither. media: the single-media stick (#1236
    increment 3), a list of bundle directories (empty: the universal stick, no credential at all); it holds no answer
    and no flag, its live system starts the launcher, and PROVDATA carries the bundles. handoff: a handoff already on
    PROVDATA (the single-media run's stale-plan and expired-envelope controls); the CLI never builds one."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    armed = answer_text is not None if armed is None else armed
    if media is not None and (answer_text is not None or armed or plan is not None):
        raise Refused("a single-media stick holds no answer, no flag and no plan: its boot step writes them")
    if handoff is not None and media is None:
        raise Refused("a handoff goes only onto a single-media stick")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name):
        raise Refused(f"{name!r}: not a stick name")
    record = check_release(release_dir, settings, first_boot)
    if plan is not None:
        d = plan["digests"]
        if (d["first_boot"], d["source_iso"]) != (record["first_boot_sha256"], record["source_iso"]["sha256"]):
            raise Refused("the release was made from another first-boot script or ISO than the plan's")
        if answer_text is not None and hashlib.sha256(answer_text.encode()).hexdigest() != d["answer"]:
            raise Refused("the answer is not the plan's")
    live = settings["live"]
    if sha256_file(live_iso) != live["sha256"]:
        raise Refused(f"{Path(live_iso).name}: its sha256 differs from the pinned live image; not used")
    release_dir, live_iso, workdir = Path(release_dir).resolve(), Path(live_iso).resolve(), Path(workdir)
    release_bytes = sum(v["bytes"] for v in record["files"].values())
    final = workdir / f"{name}.img"
    for stale in (final, workdir / f"{name}.json"):
        stale.unlink(missing_ok=True)
    box = Path(tempfile.mkdtemp(prefix="run-", dir=workdir))
    names, launcher, extra = [], None, []
    try:
        media_bytes = 0
        if media is not None:
            doku, launcher, media_bytes = media_tree(box)
            data, names = data_tree(box, settings, media, now, handoff, first_boot)
            extra = [(doku.resolve(), f"{MEDIA_SOURCE}/{MEDIA_DIR}", "ro"), (data.resolve(), f"{MEDIA_SOURCE}/datafs", "ro")]
        parts, total = layout(release_bytes, live_iso.stat().st_size + media_bytes)
        (box / "menu").mkdir()
        write_private(box / "menu/debian.cfg", menu(live, serial, media is not None).encode())
        write_private(box / "menu/proxmox.cfg", installer_menu(serial, newc).encode())
        write_private(box / "menu/grubenv", grubenv(armed))
        write_private(box / "menu/layout.sfdisk", sfdisk_script(parts).encode())
        (box / "ais").mkdir(mode=0o700)
        if answer_text is not None:
            write_private(box / "ais/answer.toml", answer_text.encode())
        script = assembly_script(settings["stick"], parts, total, answer_text is not None, media is not None)
        result = run_container(engine, run, box, [(release_dir, "/release", "ro"), (live_iso, f"/livefs/{LIVE_FILE}", "ro"),
                                                  *extra, (box.resolve(), "/work", "rw")], settings["assistant"]["image"],
                               script, env)
        image = box / "stick.img"
        if result.returncode != 0 or not image.is_file() or image.stat().st_size != total:
            raise Refused("the stick was not assembled: no image is kept")
        sums = {path.rsplit("/", 1)[-1]: digest for digest, path in
                (line.split(None, 1) for line in (box / "loaders.sha256").read_text().splitlines() if line.strip())}
        image.chmod(0o600)
        image.rename(final)
    finally:
        shutil.rmtree(box, ignore_errors=True)
    manifest = {
        "schema": STICK_SCHEMA, "generator": __version__, "made": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "image": {"file": final.name, "sha256": sha256_file(final), "bytes": total},
        "partitions": [{k: p[k] for k in ("number", "label", "fs", "start", "sectors")} for p in parts],
        "release": {"source_iso": record["source_iso"], "files": record["files"], "recipe": record["recipe"]},
        "live": {"sha256": live["sha256"]},
        "loaders": {"shim": {"version": settings["stick"]["shim"]["version"], "sha256": sums.get("BOOTX64.EFI")},
                    "grub": {"version": settings["stick"]["grub"]["version"], "sha256": sums.get("grubx64.efi")}},
        "menu_sha256": hashlib.sha256(menu(live, serial, media is not None).encode()).hexdigest(),
        "installer_menu_sha256": hashlib.sha256(installer_menu(serial, newc).encode()).hexdigest(),
        "serial_console": serial, "armed": armed, "newc": newc,
        "answer_sha256": hashlib.sha256(answer_text.encode()).hexdigest() if answer_text is not None else None,
        "plan_digest": plan["digest"] if plan is not None else None,
        "valid_until": plan["valid_until"] if plan is not None else None,
        "media": {"launcher_sums_sha256": launcher, "bundles": names, "handoff": handoff is not None}
        if media is not None else None,
        "disposal": ("sensitive (password hash, public keys): never publish it; delete the image and wipe the stick's "
                     "answer once the installation is accepted or the plan expires") if answer_text is not None else
                    (f"sensitive (the root-password crypts of {', '.join(names)}): never publish it; delete the image "
                     "once those machines are installed or their envelopes expire") if names else
                    "holds no answer and no secret",
    }
    try:
        write_private(workdir / f"{name}.json", (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode())
    except BaseException:
        final.unlink(missing_ok=True)
        raise
    return final, manifest
