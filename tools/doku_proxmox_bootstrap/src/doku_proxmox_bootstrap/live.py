"""The live-stick discovery route, proven on a disposable VM before a physical machine (#1107 step 3, comment 4769).

The first physical discovery boots a stock Debian live system from a stick on a machine whose internal disk holds an old
Proxmox VE installation. This module holds what that proof decides without touching a machine; the site's runner
drives the VM, its host and the console:

- OLD_DISK: the root script that makes a disk look like an old Proxmox VE disk (GPT, an EFI partition, the `pve` volume
  group with `swap`, `root` holding one file, the `data` thin pool and one thin volume), run in the VM's ordinary Debian
  system before the live system ever sees the disk; it leaves the group inactive;
- STICK: the root script that makes the small FAT disk standing in for the operator's second stick and copies
  collector.py (read from standard input) onto it;
- OPERATOR: what the operator types at the live system's console, exactly (the guide, #1108, takes it from here);
  everything else the run types (GRUB's command line, the shell's set-up, the state it reads, the observation it reads
  back) is the run's alone and marked so in the result;
- grub_boot() and session(): the console dialogue, over any transport that reads and writes the console's bytes;
- checks() and report(): the verdicts, and the work package's Markdown.

The live image (debian-live-13.8.0-amd64-standard.iso; its .packages list and /boot/grub read 2026-12-31) has
dmidecode, ethtool, util-linux (wipefs), python3, lvm2 and thin-provisioning-tools, and no qemu-guest-agent: the
console is the VM's serial port. Its GRUB menu has no timeout and draws on the graphics terminal only
(boot/grub/config.cfg: `terminal_output gfxterm`), so the serial port shows nothing of it until GRUB's command line
switches its output to the EFI console, which OVMF copies to the serial port.
"""
import base64
import binascii
import json
import re
import time

from . import Refused, observation

STICK_LABEL = "DOKUSTICK"
MARK = "DOKU-RUN"
FIRST_PROMPT = re.compile(r"[$#] $")
PROMPT = re.compile(r"DOKU-PROMPT[$#] $")
GRUB_PROMPT = re.compile(r"grub> $")
LOGIN = re.compile(r"login: $")
PASSWORD_PROMPT = re.compile(r"Password: $")
# Debian live's documented default account (live-config): public, not a secret of this site.
LIVE_USER = "user"
LIVE_LOGIN_WORD = "live"
CONSOLE_PARAMETERS = "console=tty0 console=ttyS0,115200n8"
# Up to eight kernel parameters a run may add (to find the one that keeps the old disk untouched): plain words only.
EXTRA_PARAMETERS = re.compile(r"[A-Za-z0-9_.,:=/-]{1,64}( [A-Za-z0-9_.,:=/-]{1,64}){0,7}")
SECTIONS = ("LVM", "SWAPS", "MOUNTS", "TOOLS", "CMDLINE", "END")
# The logical volumes OLD_DISK makes in the group `pve`, as the live system lists them (an observation: measured on a
# VM, the stock live system activates them and writes nothing to the disk; `nolvm` changes nothing).
OLD_VOLUMES = ("data", "root", "swap", "vm-100-disk-0")
GRUB_ERROR = re.compile(r"^error:", re.M)
# What Debian live may print at its power-off before it stops the machine.
REMOVE_MEDIUM = re.compile(r"press ENTER", re.I)
TOOLS = ("dmidecode", "ethtool", "wipefs", "python3")

OLD_DISK = r"""set -euo pipefail
disk="$1"; size="$2"
case "$disk" in /dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi[1-7]) ;; *) echo "refused: $disk" >&2; exit 2 ;; esac
test -b "$disk"
test "$(blockdev --getsize64 "$disk")" = "$size" || { echo "refused: $disk is not $size bytes" >&2; exit 2; }
test -z "$(lsblk -nro MOUNTPOINTS "$disk" | tr -d '\n')" || { echo "refused: $disk is in use" >&2; exit 2; }
export DEBIAN_FRONTEND=noninteractive
apt-get install -y -q --no-install-recommends lvm2 thin-provisioning-tools dosfstools e2fsprogs >/dev/null
wipefs -a "$disk" >/dev/null
sfdisk -q --label gpt "$disk" <<'LAYOUT'
size=512MiB, type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B
type=E6D6D379-F507-44C2-A23C-238F2A3DF928
LAYOUT
udevadm settle
part() { lsblk -nrpo NAME "$disk" | sed -n "$(( $1 + 1 ))p"; }
mkfs.vfat -F 32 "$(part 1)" >/dev/null
pvcreate -q "$(part 2)"
vgcreate -q pve "$(part 2)"
lvcreate -q -y -L 512M -n swap pve
mkswap -q /dev/pve/swap
lvcreate -q -y -L 1G -n root pve
mkfs.ext4 -q /dev/pve/root
lvcreate -q -y --type thin-pool -l 80%FREE -n data pve
lvcreate -q -y -V 1G --thin -n vm-100-disk-0 pve/data
mount /dev/pve/root /mnt
echo "an old Proxmox VE root (doku validation)" > /mnt/old-root-marker
umount /mnt
vgchange -q -an pve
sync
echo "old disk ready"
"""

STICK = r"""set -euo pipefail
disk="$1"; size="$2"
case "$disk" in /dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi[1-7]) ;; *) echo "refused: $disk" >&2; exit 2 ;; esac
test -b "$disk"
test "$(blockdev --getsize64 "$disk")" = "$size" || { echo "refused: $disk is not $size bytes" >&2; exit 2; }
test -z "$(lsblk -nro MOUNTPOINTS "$disk" | tr -d '\n')" || { echo "refused: $disk is in use" >&2; exit 2; }
export DEBIAN_FRONTEND=noninteractive
apt-get install -y -q --no-install-recommends dosfstools >/dev/null
wipefs -a "$disk" >/dev/null
sfdisk -q --label gpt "$disk" <<'LAYOUT'
type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7
LAYOUT
udevadm settle
stick="$(lsblk -nrpo NAME "$disk" | sed -n 2p)"
mkfs.vfat -F 32 -n DOKUSTICK "$stick" >/dev/null
mount "$stick" /mnt
cat > /mnt/collector.py
sha256sum /mnt/collector.py
umount /mnt
sync
echo "stick ready"
"""

# What the operator types at the live system's console, in order, exactly. The stick is found by its label and mounted
# for the user, so the observation is written by the user's shell, never by root.
OPERATOR = [
    f"sudo mount -o uid=$(id -u),gid=$(id -g) LABEL={STICK_LABEL} /mnt",
    "sudo python3 -I -B /mnt/collector.py > /mnt/observation.json; echo collector exit $?",
    "sync; sudo umount /mnt",
]
POWER_OFF = "sudo poweroff"
# The run's own shell set-up: a prompt it can recognise, no kernel messages, no line wrapping, no bracketed paste.
SHELL_SETUP = "PS1='DOKU-PROMPT\\$ '; sudo dmesg -n 1; stty cols 4000; bind 'set enable-bracketed-paste off'"


def diagnostics(step):
    """What the run alone types (never the operator): the state it reports, between marker lines. Read-only."""
    tools = " ".join(TOOLS)
    return (f"echo {MARK}-{step}-LVM; sudo lvs --noheadings -o vg_name,lv_name,lv_attr; echo {MARK}-{step}-SWAPS; "
            f"cat /proc/swaps; echo {MARK}-{step}-MOUNTS; grep '^/dev/' /proc/mounts; echo {MARK}-{step}-TOOLS; "
            f"sudo sh -c 'for t in {tools}; do command -v $t || echo missing $t; done'; echo {MARK}-{step}-CMDLINE; "
            f"cat /proc/cmdline; echo {MARK}-{step}-END")


def fetch_observation():
    """What the run alone types to read the observation back over the console (base64, so no byte is mangled), after
    the operator's collector line and before the unmount."""
    return f"echo {MARK}-OBS; base64 -w0 /mnt/observation.json; echo; echo {MARK}-OBS-END"


def kernel_line(kernel, parameters, extra=""):
    """GRUB's `linux` line: the stock entry's parameters without `quiet splash` (so the boot can be read), the serial
    console, and the run's extra parameters."""
    if extra and not EXTRA_PARAMETERS.fullmatch(extra):
        raise Refused(f"extra kernel parameters: plain words only, not {extra!r}")
    kept = " ".join(word for word in parameters.split() if word not in ("quiet", "splash"))
    return " ".join(part for part in (f"linux {kernel}", kept, CONSOLE_PARAMETERS, extra) if part)


# ── The console dialogue ─────────────────────────────────────────────────────────────────────────────────────────

CSI = re.compile(r"\x1b(\[[0-9;?]*[ -/]*[@-~]|[()][0-9A-B]|[=>78])")


def clean(text):
    """Terminal output as a person reads it: escape sequences dropped, a carriage return overwriting its line."""
    text = CSI.sub("", text).replace("\r\n", "\n")
    return "\n".join(line.rsplit("\r", 1)[-1] for line in text.split("\n"))


class Console:
    """A console over a transport: read(timeout) returns the bytes that arrived (b"" if none), write(bytes) sends.
    Everything read is kept (the transcript); every line typed is kept with who it stands for."""

    def __init__(self, read, write, clock=time.monotonic, sleep=time.sleep):
        self.read_bytes, self.write_bytes, self.clock, self.sleep = read, write, clock, sleep
        self.raw, self.typed, self.pending, self.last = b"", [], "", ""

    @property
    def transcript(self):
        return clean(self.raw.decode("utf-8", "replace"))

    def expect(self, patterns, timeout):
        """Wait until one pattern matches the end of what arrived since the last match; its index, or Refused."""
        ends = self.clock() + timeout
        while True:
            shown = clean(self.pending)
            for index, pattern in enumerate(patterns):
                if pattern.search(shown):
                    self.pending, self.last = "", shown
                    return index
            if self.clock() > ends:
                raise Refused(f"the console did not show {' or '.join(p.pattern for p in patterns)!r} within "
                              f"{timeout} s; last output: {observation.printable(shown[-300:])!r}")
            chunk = self.read_bytes(min(5.0, max(0.1, ends - self.clock())))
            if chunk:
                self.raw += chunk
                self.pending += chunk.decode("utf-8", "replace")

    def key(self, data):
        self.write_bytes(data)

    def line(self, text, by="run"):
        if "\n" in text or "\r" in text:
            raise Refused("one line at a time")
        self.typed.append({"by": by, "line": text})
        self.write_bytes(text.encode() + b"\r")

    def run(self, text, timeout=120, by="run"):
        """Type a command line and wait for the run's prompt again."""
        self.line(text, by)
        self.expect([PROMPT], timeout)


def grub_boot(console, line, initrd, settle=45, attempts=4):
    """Boot the live kernel from GRUB's command line. The menu waits without a timeout and shows nothing on the serial
    port: after `settle` seconds `c` opens the command line and `terminal_output console` brings it to the serial
    port; Escape returns to the menu before another attempt."""
    console.sleep(settle)
    for attempt in range(attempts):
        if attempt:
            console.key(b"\x1b")
            console.sleep(3)
        console.key(b"c")
        console.sleep(2)
        console.line("terminal_output console")
        try:
            console.expect([GRUB_PROMPT], 15)
            break
        except Refused:
            continue
    else:
        raise Refused(f"GRUB's command line did not answer on the serial console after {attempts} attempts")
    for command, timeout in ((line, 60), (f"initrd {initrd}", 120)):
        console.line(command)
        console.expect([GRUB_PROMPT], timeout)
        if GRUB_ERROR.search(console.last):
            raise Refused(f"GRUB refused {command.split()[0]}: {observation.printable(console.last.strip()[-200:])!r}")
    console.line("boot")


def first_prompt(console, boot_timeout, quiet=60):
    """The first prompt or login, which must end the output: a line the system prints after it (a late systemd status)
    hides it, so after `quiet` seconds without one a carriage return asks for it again."""
    ends = console.clock() + boot_timeout
    while True:
        try:
            return console.expect([FIRST_PROMPT, LOGIN], max(1, min(quiet, ends - console.clock())))
        except Refused:
            if console.clock() >= ends:
                raise
            console.key(b"\r")


def session(console, boot_timeout=600, collector_timeout=1020, stop_timeout=120):
    """The dialogue with the live system, from its boot to its power-off: log in if it asks (live-config usually logs
    in by itself), set the shell up, read the state, the operator's commands, the observation read back, the state
    again, power off; if the power-off asks to remove the medium and press Enter, Enter (the operator's too)."""
    if first_prompt(console, boot_timeout) == 1:
        console.line(LIVE_USER)
        if console.expect([PASSWORD_PROMPT, FIRST_PROMPT], 60) == 0:
            console.line(LIVE_LOGIN_WORD)
            console.expect([FIRST_PROMPT], 60)
    console.run(SHELL_SETUP)
    console.run(diagnostics("BOOT"))
    mount, collect, unmount = OPERATOR
    console.run(mount, by="operator")
    console.run(collect, timeout=collector_timeout, by="operator")
    console.run(fetch_observation())
    console.run(unmount, by="operator")
    console.run(diagnostics("END"))
    console.line(POWER_OFF, by="operator")
    try:
        console.expect([REMOVE_MEDIUM], stop_timeout)
    except Refused:  # it stopped without asking, or the console closed with it
        return console
    console.line("", by="operator")
    return console


# ── Reading the transcript ───────────────────────────────────────────────────────────────────────────────────────


def section(transcript, step, name, following):
    """The output lines between the marker lines `MARK-step-name` and `MARK-step-following` (the typed command holds the
    markers too, but never as a line of its own). None when the section is not there."""
    lines = transcript.split("\n")
    try:
        start = lines.index(f"{MARK}-{step}-{name}")
        end = lines.index(f"{MARK}-{step}-{following}", start + 1)
    except ValueError:
        return None
    return [line.strip() for line in lines[start + 1:end] if line.strip()]


def state(transcript, step):
    """The live system's state at one step: active logical volumes, swap devices in use, block devices mounted, missing
    tools, the kernel's command line; None for what was not read."""
    found = {name: section(transcript, step, name, following) for name, following in zip(SECTIONS, SECTIONS[1:])}
    lvm, swaps, mounts, tools, cmdline = (found[name] for name in SECTIONS[:-1])
    return {
        "volumes": None if lvm is None else {f"{p[0]}/{p[1]}": p[2] for p in (line.split() for line in lvm) if len(p) == 3},
        "swaps": None if swaps is None else [line.split()[0] for line in swaps if not line.startswith("Filename")],
        "mounts": None if mounts is None else [line.split()[0] for line in mounts if line.startswith("/dev/")],
        "missing_tools": None if tools is None else sorted(line.split()[1] for line in tools
                                                            if line.startswith("missing ") and len(line.split()) == 2),
        "cmdline": cmdline[0] if cmdline else None,
    }


def collector_exit(transcript):
    found = re.findall(r"^collector exit ([0-9]+)$", transcript, re.M)
    return int(found[-1]) if found else None


def observation_of(transcript):
    """The observation the console printed (base64 between its markers), decoded; None when not there or broken."""
    lines = transcript.split("\n")
    try:
        start = lines.index(f"{MARK}-OBS")
        end = lines.index(f"{MARK}-OBS-END", start + 1)
    except ValueError:
        return None
    try:
        return json.loads(base64.b64decode("".join(lines[start + 1:end]).strip(), validate=True))
    except (binascii.Error, ValueError, RecursionError):
        return None


# ── The verdicts ─────────────────────────────────────────────────────────────────────────────────────────────────


def check(ok, detail):
    return {"ok": bool(ok), "detail": detail}


def disks_with(seen, identity):
    return [d for d in seen["storage"] if identity in {d["udev"].get(k) for k in observation.FILTER_KEYS}]


def valid(seen):
    """The observation, if it passes the schema and the consistency checks; None otherwise."""
    if seen is None:
        return None
    try:
        observation.check(seen)
    except Refused:
        return None
    return seen


def volumes_observation(volumes, lines):
    """What the live system did with the old disk's group: activated (a volume of `pve` in a state other than `-`,
    lv_attr's fifth character), not activated (each volume listed, all `-`), or None, not read (`lvs` did not list
    the group). It records, never decides: whether the disk changed is the hash's to say."""
    if volumes is None:
        return {"activated": None, "detail": "not read", "lines": None}
    listed = {v: volumes[f"pve/{v}"] for v in OLD_VOLUMES if f"pve/{v}" in volumes}
    active = [f"pve/{v} ({attr})" for v, attr in listed.items() if attr[4:5] != "-"]
    missing = [f"pve/{v}" for v in OLD_VOLUMES if v not in listed]
    if active:
        activated, detail = True, f"activated: {', '.join(active)}"
    elif missing:
        activated, detail = None, "not read"
    else:
        activated, detail = False, f"not activated: {', '.join(OLD_VOLUMES)} listed, all inactive"
    if missing:
        detail += f"; not listed: {', '.join(missing)}"
    return {"activated": activated, "detail": detail, "lines": lines}


def observations(transcript):
    """What the run records without deciding on it: the old disk's volume group as the live system saw it, at boot and
    at the end."""
    found = {}
    for step in ("BOOT", "END"):
        lines = section(transcript, step, "LVM", "SWAPS")
        found[f"live.{step.lower()}.pve_volumes"] = volumes_observation(state(transcript, step)["volumes"], lines)
    return found


def cmdline_check(cmdline, line):
    """The kernel's command line holds every word of GRUB's `linux` line (findiso= aside: GRUB expands it) and
    boot=live: a character lost on the console does not pass for a parameter in effect."""
    if cmdline is None:
        return check(False, "not read")
    wanted = [w for w in line.split()[2:] if not w.startswith("findiso=")]
    missing = [w for w in wanted if w not in cmdline.split()]
    if "boot=live" not in wanted:
        missing.append("boot=live")
    return check(not missing, f"{cmdline!r}" + (f"; missing: {', '.join(missing)}" if missing else ""))


def checks(transcript, before, after, old_disk, stick, line):
    """Each verdict of the run. before/after: SHA-256 of the whole old disk, read through the host with the VM stopped;
    old_disk/stick: the udev identity (ID_SERIAL) of the old disk and of the stick inside the VM; line: GRUB's `linux`
    line as typed."""
    from .validation import unchanged_check
    results = {"old_disk.unchanged": unchanged_check(before, after, "the old disk")}
    seen = observation_of(transcript)
    old_names = [d["name_kernel"] for d in disks_with(valid(seen), old_disk)] if valid(seen) else []
    for step in ("BOOT", "END"):
        found, at = state(transcript, step), step.lower()
        if None in (found["volumes"], found["swaps"], found["mounts"]):
            results[f"live.{at}.state_read"] = check(False, "the state was not read")
            continue
        on_disk = [s for s in found["swaps"] if not s.startswith("/dev/zram")]
        results[f"live.{at}.no_disk_swap"] = check(not on_disk, f"swap in use: {', '.join(found['swaps']) or 'none'}")
        touched = [m for m in found["mounts"] if m.startswith(("/dev/pve/", "/dev/mapper/pve-"))
                   or any(re.fullmatch(rf"/dev/{re.escape(name)}p?[0-9]*", m) for name in old_names)]
        results[f"live.{at}.old_disk_unmounted"] = check(
            bool(old_names) and not touched,
            f"mounted from the old disk: {', '.join(touched) or 'nothing'}" if old_names
            else "the old disk's kernel name is unknown (no valid observation)")
        if step == "BOOT":
            missing = found["missing_tools"]
            results["live.tools"] = check(missing == [], "missing: " + ("not read" if missing is None
                                                                       else ", ".join(missing) or "none"))
            results["live.cmdline"] = cmdline_check(found["cmdline"], line)
    code = collector_exit(transcript)
    results["collector.exit"] = check(code == 0, f"exit {code}")
    if seen is None:
        results["observation.read"] = check(False, "no observation came back over the console")
        return results
    try:
        observation.check(seen)
    except Refused as error:
        results["observation.valid"] = check(False, str(error)[:300])
        return results
    found = observation.problems(seen)
    results["observation.valid"] = check(True, "schema and consistency; " + (f"not usable for planning: {'; '.join(found)}"
                                                                            if found else "usable for planning"))
    for name, identity, wanted in (("old_disk", old_disk, {"gpt", "vfat", "lvm2_member"}), ("stick", stick, {"gpt", "vfat"})):
        disks = disks_with(seen, identity)
        kinds = {s["kind"] for d in disks for s in (d["signatures"] or [])}
        results[f"observation.{name}"] = check(
            len(disks) == 1 and wanted <= kinds,
            f"{len(disks)} disk(s) {identity}; signatures {', '.join(sorted(kinds)) or 'none'} (wanted at least "
            f"{', '.join(sorted(wanted))})")
    return results


NOT_ON_A_VM = [
    "the live medium: here a CD-ROM (sr0), which the collector leaves out by design; on a machine it is a USB stick, "
    "which the observation must show as usb and removable",
    "the stick: here a SCSI disk of the VM, so its bus is scsi and it is not removable",
    "the boot menu: here the run boots the stock kernel and initrd from GRUB's command line with the stock parameters "
    "less `quiet splash` and with a serial console; the operator picks the first entry, Live system (amd64)",
    "the firmware: a machine's boot order and its Secure Boot keys (the VM's EFI disk has none enrolled)",
]


def report(result):
    """The work package's Markdown for a live-discovery result."""
    results = result.get("checks", {})
    failed = sorted(k for k, v in results.items() if not v.get("ok"))
    verdict = "passed" if result.get("status") == "ok" and not failed else "FAILED"
    lines = [f"**Live-stick discovery on {result.get('machine', '?')}: {verdict}** (live image {result.get('image', '?')}; "
             f"extra kernel parameters: {result.get('extra_parameters') or 'none'})", ""]
    lines += [f"- `{name}`: {'ok' if results[name]['ok'] else 'FAILED'}: {results[name]['detail']}" for name in sorted(results)]
    seen = result.get("observations") or {}
    if seen:
        lines += ["", "**Observed** (recorded, does not decide the run)", ""]
        for name in sorted(seen):
            lines.append(f"- `{name}`: {seen[name]['detail']}")
            lines += [f"  - `{line}`" for line in seen[name].get("lines") or []]
    lines += ["", "**At the live console** (the run typed exactly these lines; the operator first picks the boot "
              "menu's first entry, Live system (amd64))", "", "```"]
    lines += [entry["line"] or "(Enter, when asked to remove the medium)" for entry in result.get("typed", [])
              if entry.get("by") == "operator"]
    lines += ["```", "", "**Not provable on a VM**", ""] + [f"- {item}" for item in NOT_ON_A_VM]
    if result.get("error"):
        lines += ["", f"Stopped: {result['error']}"]
    return "\n".join(lines) + "\n"
