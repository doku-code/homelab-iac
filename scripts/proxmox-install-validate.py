#!/usr/bin/env python3
"""Proxmox VE installation tooling proven on a disposable VM of pve-lab (#1107 step 3), on scripts/disposable-vm.py's
slot, lease, plan policy and guarded destroy (its `live-discovery`, `installer` and `single-stick` machines).

  scripts/proxmox-install-validate.py live-discovery --owner WHO [--extra-parameters "WORD ..."] [--keep-on-failure]
  scripts/proxmox-install-validate.py install --owner WHO [--download] [--keep-on-failure]
  scripts/proxmox-install-validate.py single-stick --owner WHO [--download] [--keep-on-failure]
  scripts/proxmox-install-validate.py single-media --group ext4|mirror --owner WHO [--download] [--keep-on-failure]

through `make proxmox-install-live-discovery`, `make proxmox-install-validate-install` and
`make proxmox-install-validate-single-stick`, which run it under
doku-secrets with /pve-management (the read-only
Proxmox API and OpenTofu) and /netbox (the lease). The host is reached as scripts/pin-guest-hostkey.sh reaches it: the
workstation's root SSH to pve-lab, with fixed scripts whose arguments the scripts check again.

live-discovery (comment 4769): the route of the first physical discovery, a stock Debian live system booted from a
stick on a machine whose internal disk holds an old Proxmox VE installation, must leave that disk untouched.
  1. `up` of a live-discovery VM (UEFI, OS disk, an 8 GB disk on scsi1, a 1 GB disk on scsi2), verified as any.
  2. From its Debian system: scsi1 made into an old Proxmox VE disk, scsi2 into a FAT stick carrying collector.py
     (doku_proxmox_bootstrap.live: OLD_DISK, STICK); then the VM powers off.
  3. Through the host, the VM stopped: SHA-256 of the whole old disk.
  4. The pinned live image on `media` (the host downloads it and checks its SHA-256; kept if it was there before),
     attached as CD-ROM and booted first.
  5. On the serial console: GRUB's command line boots the image's kernel with its menu entry's parameters (less
     `quiet splash`, plus the serial console and --extra-parameters); then the operator's commands (live.OPERATOR)
     run the collector from the stick; the run reads the state before and after and the observation back.
  6. The live system powers off; SHA-256 of the old disk again; the CD-ROM detached.
  7. Teardown: guarded destroy, lease released, the image removed from `media` if this run put it there; on failure
     with --keep-on-failure, everything is kept.
Result: .local/proxmox-install/validation/live-discovery-<UTC time>/ holds result.json (each check), report.md (for the
work package) and console.txt (the serial console).

install (comment 4727; decisions in comment 4779): the generator's installer, proven on a VM, refuses wrong answers.
  1. `up` of an installer VM (UEFI, 4 GiB, the Debian disk, an empty 32 GB target on scsi1, a 4 GB disk on scsi2).
  2. From its Debian system: scsi2 gets ext4 with one file (validation.EXCLUDED_DISK); the package's collector makes
     a real observation; the VM powers off; through the host, SHA-256 of the target's first 64 MiB and of scsi2.
  3. The deployment input from the observation (target scsi1 by its identity, the others excluded, the slot's address,
     the controller's key, a throw-away root password in this process and the stages' environment only), then the
     stages check-input, plan and iso as the operator runs them; the run authorizes its own plan (a disposable
     target). Two negative installers from its validated answer (validation.negative_answer: a disk serial that does
     not exist, another card's MAC), built by the package's iso.build, which the iso stage would refuse.
  4. Each negative installer on pve-lab's `local` storage, booted from its CD-ROM alone (the order read back before
     the start): the VM must stay on for NEGATIVE_WAIT seconds with the Debian address silent, its screen taken and not
     blank (named in report.md, for a person to read), and scsi0, the target's first
     64 MiB (blank before the first) and scsi2 stay as they were; then a forced stop and the installer off `local`.
  5. The installer: it must power off within INSTALL_WAIT (the wait fails early when the Debian address answers),
     write the target and leave scsi0 and scsi2 alone;
     NEGATIVE_WAIT must be longer than the installation took. Its installer off `local`.
  6. The installed system's first boot: the host key it shows (ssh-keyscan); the ACPI power button. Debian again from
     scsi0: it boots as itself, `running`, and reads the installed system with it off (validation.READ_INSTALLED: host keys,
     first-boot report, login screen). The two keys must agree before the key is pinned (this run's own known_hosts).
  7. The installed system's second boot, as root over SSH with that key: release, hostname, address, first-boot report
     (and that it ran once), standalone, key-only root login, no plain password and no foreign private key; its
     power-off; scsi2 still unchanged.
  8. Teardown at every end: the forced stop, every generated installer off `local` and out of the work directory with
     any run-* box an interrupted build left (the password forgotten), the guarded destroy; an error or interruption
     there is recorded, the result still written. With --keep-on-failure the VM is kept, the installers are not.
Result: .local/proxmox-install/validation/install-<UTC time>/ holds result.json, report.md (validation.report), the
observation, the input, the plan, the manifests, what the installed system printed and the negative runs' screens.

single-stick (#1236 increment 1; the lead's comments 5150 and 5167): the single provisioning stick on a VM.
  0. Refused before the lease when the workstation lacks the space for the release, one stick and a margin (run 2).
  1. `up` of a single-stick VM (the installer machine's disks, 6 GiB: the installer image is held in memory); steps 2
     and 3 of install up to the plan.
  2. The release stage. Each stick image is made in the work directory just before its control and deleted after it:
     two controls without an answer (stick.assemble's validation variants), then the stick stage's (the run's plan,
     its answer, its one-time flag, the serial console).
  3. Each image onto `local` (sparse; the free space checked first) and attached as a USB disk by one fixed QEMU `args`
     line (STICK_ARGS: the image's path its only variable, derived and checked by the host scripts), booted ahead of
     the order scsi1; the console read throughout, its lines of interest in report.md:
     (a) no-newc: the installer's init must find no medium; (b) no-answer: it finds the ISO in its initial RAM disk
     (experiment 1) and must stay on its error; (c) the installation from the answer on the stick's partition
     (experiment 2) and the install run's checks of the installed system; (d) the same stick, its flag cleared by its
     first boot, must reach the live system and start no installer. After each, the three disks compared.
  4. Teardown at every end: the stick's `args` off the VM (every stop removes exactly them and refuses any other), every
     image off `local` and out of the work directory, the guarded destroy, then the leftovers read on the host (no
     `args` on any VM of the range, no stick image). The stick images hold the answer: never kept, never published.
Result: .local/proxmox-install/validation/single-stick-<UTC time>/ as for install, plus console-stick-<case>.txt.

single-media (#1236 increment 3; comments 5487, 5488, 5499, 5510 and 5526): the twelve points of #1236 on one
storage-protection VM with one reusable stick, the console driven over the serial port with keys as an operator would
(SingleMedia's text: the kept disks, the controls of a stale plan and an expired envelope, the handoff, the boot step,
the installation, its first boot with the stick attached, the report read back). Its sticks: their own fixed `args`
templates with removable=on (MEDIA_LIVE, MEDIA_ATTACHED), live or attached, in the compared list; the VM's card counted
on the host (tap) for the network silence of the live boots. Group ext4: the target changed on the console among the
envelope's candidates; mirror: the two-disk ZFS, its set fixed by the envelope (the exchange refused, a target kept out,
the undo). Result: .local/proxmox-install/validation/single-media-<group>-<UTC time>/ with report.md (the twelve points
and the checks that show each), the consoles, the screens as text, the installation result.

JSON result on stdout, log on stderr. Exit codes as disposable-vm.py's: 0 passed, 1 tool failure, 2 refused,
3 conflict, 4 a check failed.
"""
import argparse
import base64
import binascii
import datetime
import hashlib
import importlib.util
import json
import os
import re
import select
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools/doku_proxmox_bootstrap/src"))
# Module imports, not `from … import` (tests/collection-adoption.py counts imported names).
import doku_proxmox_bootstrap.cli as bootstrap  # noqa: E402
import doku_proxmox_bootstrap.collector as discovery  # noqa: E402
import doku_proxmox_bootstrap.deployment_input as inputs  # noqa: E402
import doku_proxmox_bootstrap.installation_result as installation  # noqa: E402
import doku_proxmox_bootstrap.iso as artifacts  # noqa: E402
import doku_proxmox_bootstrap.live as live_route  # noqa: E402
import doku_proxmox_bootstrap.observation as observed  # noqa: E402
import doku_proxmox_bootstrap.stick as sticks  # noqa: E402
import doku_proxmox_bootstrap.validation as validation  # noqa: E402
import doku_proxmox_bootstrap.vt as terminal  # noqa: E402
from doku_proxmox_bootstrap.tui import screens as console_screens  # noqa: E402
import yaml  # noqa: E402


def load_script(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dv = load_script("disposable_vm", ROOT / "scripts/disposable-vm.py")
site_install = load_script("proxmox_install", ROOT / "scripts/proxmox-install.py")  # the official ISO's cache

SETTINGS = ROOT / "services/proxmox-install/settings.yaml"
WORK = ROOT / ".local/proxmox-install/validation"
MACHINE = "live-discovery"
SIZE = "medium"
# The VM's disks inside its guests: QEMU names a SCSI disk without a serial after its drive.
OLD_DISK = {"slot": "scsi1", "serial": "0QEMU_QEMU_HARDDISK_drive-scsi1", "bytes": 8 * 1024 ** 3}
STICK = {"slot": "scsi2", "serial": "0QEMU_QEMU_HARDDISK_drive-scsi2", "bytes": 1 * 1024 ** 3}
STOP_WAIT = 180  # seconds for the Debian system to power off
LIVE_STOP_WAIT = 300  # seconds for the live system to power off after the operator's last command
ISO_NAME = re.compile(r"debian-live-[0-9.]+-amd64-standard\.iso\Z")

# The installation run (comment 4727, decisions in 4779): an `installer` VM, its target on scsi1 (empty, 32 GB), the
# disk that must survive on scsi2 (4 GB, ext4 with one file); QEMU's identities, not fixed serials.
INSTALL_MACHINE = "installer"
OS_SLOT = "scsi0"  # the Debian disk
# The site's deployment profile of the disposable machines (services/proxmox-install/settings.yaml): standalone.
VALIDATION_PROFILE = "validation"
TARGET = {"slot": "scsi1", "serial": "0QEMU_QEMU_HARDDISK_drive-scsi1", "bytes": 32 * 1024 ** 3}
KEPT = {"slot": "scsi2", "serial": "0QEMU_QEMU_HARDDISK_drive-scsi2", "bytes": 4 * 1024 ** 3}
HEAD_BYTES = 64 * 1024 ** 2  # the target's first 64 MiB: the partition table and the start of every layout
INSTALL_WAIT = 1800  # seconds for the installation to power off (the brief's bound)
NEGATIVE_WAIT = 900  # seconds a negative run's installer must stay on (checked against the installation's duration)
BOOT_WAIT = 600  # seconds for a system to answer after its start
FIRST_BOOT_SETTLE = 120  # seconds the first-boot script gets after SSH answers (ordering fully-up: it runs last)
SHUTDOWN_WAIT = 300
# The run's checks of the installation itself, which its doku.installation-result/1 carries (#1152, review 1 finding 1):
# what the installer wrote (install.*), the installed system (installed.*) and the kept disk at the end (excluded.*).
# The harness's own checks (target.blank_before, iso.*, answer.*, negative.*, debian.*) are the validation's, not the
# installation's.
INSTALLATION_CHECKS = ("install.", "installed.", "excluded.")
# The slot's network as terraform/stacks/disposable-vm gives it (tests/proxmox-install-validate.py compares), and a
# reserved domain (RFC 6761) no real host has.
GATEWAY = "192.168.0.1"
DNS = "192.168.0.70"
DOMAIN = "validation.invalid"
PASSWORD_KEY = "DOKU_VALIDATION_ROOT_PASSWORD"

# The SHA-256 of one of the VM's extra disks, whole or of its first `bytes` (the installation target's first 64 MiB).
HOST_SHA256 = r"""set -euo pipefail
vmid="$1"; slot="$2"; bytes="${3:-}"
[[ "$vmid" =~ ^90[1-4]$ && "$slot" =~ ^scsi[0-7]$ && ( -z "$bytes" || "$bytes" =~ ^[1-9][0-9]{0,11}$ ) ]] || { echo "refused: $vmid $slot" >&2; exit 2; }
test "$(qm status "$vmid")" = "status: stopped" || { echo "refused: VM $vmid is not stopped" >&2; exit 2; }
volume="$(qm config "$vmid" | sed -n "s/^$slot: \([^,]*\),.*/\1/p")"
case "$volume" in "local-lvm:vm-$vmid-disk-"[0-9]*) ;; *) echo "refused: $slot of $vmid is '$volume'" >&2; exit 2 ;; esac
path="$(pvesm path "$volume")"
test -b "$path" || { echo "refused: $path is not an active block device" >&2; exit 2; }
if [ -n "$bytes" ]; then head -c "$bytes" "$path" | sha256sum | cut -d' ' -f1; else sha256sum "$path" | cut -d' ' -f1; fi
"""

# The pvesm listing on a line of its own, so that its failure stops the script (set -e) instead of reading as "absent";
# a file already at the image's path is "present" even when the listing misses it. Only "downloaded" lets the run
# remove the image afterwards.
HOST_IMAGE = r"""set -euo pipefail
node="$1"; storage="$2"; file="$3"; url="$4"; sha="$5"
[[ "$node" == pve-lab && "$storage" == media && "$file" =~ ^debian-live-[0-9.]+-amd64-standard\.iso$ &&
   "$url" =~ ^https://[A-Za-z0-9./_-]+$ && "$sha" =~ ^[0-9a-f]{64}$ ]] || { echo "refused" >&2; exit 2; }
listed="$(pvesm list "$storage" --content iso)"
path="$(pvesm path "$storage:iso/$file")"
if awk '{print $1}' <<<"$listed" | grep -qxF "$storage:iso/$file" || [ -e "$path" ]; then
  echo present
else
  pvesh create "/nodes/$node/storage/$storage/download-url" --content iso --filename "$file" --url "$url" \
    --checksum "$sha" --checksum-algorithm sha256 >&2
  echo downloaded
fi
sha256sum "$path" | cut -d' ' -f1
"""

# The CD-ROM goes on sata0 (ide2 is the VM's cloud-init drive): refused when the slot is taken; removed only when it
# holds a Debian live image of media or this VM's own generated installer on local, as a CD-ROM.
CDROM = "sata0"
# The boot order, set alone and read back (#1107 run 4): qemu-server's update appends a CD drive it adds to the order
# the configuration had before the call ("append new CD drives to bootorder to mark them bootable", PVE/API2/Qemu.pm)
# and writes a `boot` given in the same call from another branch of one loop over the call's options, in Perl's hash
# order: `--sata0 … --boot order=sata0` could end as `order=scsi0;sata0`, and the VM booted Debian. So a drive change
# and the order are two calls, and nothing starts unless the configuration reads exactly the order asked for.
BOOT_ORDER = r"""
set_order() {
  qm set "$vmid" --boot "order=$1" >/dev/null
  seen="$(qm config "$vmid" | sed -n 's/^boot: //p')"
  [ "$seen" = "order=$1" ] || { echo "refused: VM $vmid boots ${seen:-in no order}, not order=$1: not started" >&2; exit 3; }
}
"""
# The single stick (#1236; the lead's conditions, comment 5167): its image on `local` beside the generated installers,
# root's only, named for the VM id and the case; attached as a USB disk by one fixed `args` template whose only variable
# is the image's path, which the scripts derive from the VM id and the case themselves and check again by pattern.
# Nothing from the stick, the answer or the environment goes into it. bootindex 1 comes before every device of the
# configuration's order (qemu-server numbers them from 100).
STICK_MACHINE = "single-stick"
STICK_CASES = ("no-newc", "no-answer", "install")
STICK_ARGS = "-drive file={path},if=none,id=dokustick,format=raw -device usb-storage,bus=ehci.0,drive=dokustick,bootindex=1"
# The single-media run's sticks (#1236 increment 3; the lead's decision, comment 5510): the same image rules, four
# cases of their own, and two more fixed templates, the stick a removable USB disk (removable=on: the launcher and the
# first-boot step both require one): MEDIA_LIVE ahead of the configuration's order (the live boots), MEDIA_ATTACHED
# without a boot index (Debian, or the installed system's first boot, with the stick attached). Only the path varies.
MEDIA_CASES = ("media", "universal", "stale", "expired")
STICK_NAMES = "|".join(STICK_CASES + MEDIA_CASES)
MEDIA_ATTACHED = ("-drive file={path},if=none,id=dokustick,format=raw "
                  "-device usb-storage,bus=ehci.0,drive=dokustick,removable=on")
MEDIA_LIVE = MEDIA_ATTACHED + ",bootindex=1"
STICK_PATH = r"""
stick_path() {
  local p
  p="$(pvesm path "local:iso/doku-validation-$vmid-stick-$1.img")"
  [[ "$p" =~ ^/[A-Za-z0-9/_.-]+/doku-validation-$vmid-stick-(STICK_NAMES)\.img$ ]] || { echo "refused: stick path '$p'" >&2; exit 2; }
  printf '%s' "$p"
}
stick_args() { printf '%s' "STICK_ARGS"; }
media_live() { printf '%s' "MEDIA_LIVE"; }
media_attached() { printf '%s' "MEDIA_ATTACHED"; }
""".replace("STICK_ARGS", STICK_ARGS.replace("{path}", "$1")).replace("STICK_NAMES", STICK_NAMES).replace(
    "MEDIA_LIVE", MEDIA_LIVE.replace("{path}", "$1")).replace("MEDIA_ATTACHED", MEDIA_ATTACHED.replace("{path}", "$1"))
# The NVMe disks of the storage-protection machine (#1236 increment 2; the lead's decision 2, comment 5322): Proxmox has
# no NVMe bus for a VM disk, so two fixed QEMU `args` templates, one per slot, under the stick's rules. Each image is a
# sparse raw file on `local`, root's only, named for the VM id and the slot; the scripts derive its path and check it
# by pattern; the serials are synthetic and fixed. Slot 1 is the NVMe case's target (15 GiB, 16.1 GB: at or above
# the NVMe cases' own profile's 16 GB minimum, validation.NVME_PROFILE), slot 2 a disk to leave alone (2 GiB: an ext4
# file system and its marker), so that both images, a stick and the margin fit the validation host's `local` (26.0 GiB
# free, #1236 comment 5410). The "order" case gives slot 2's device first, so that the kernel
# enumerates the two the other way round (the lead, 2027-01-01: a fifth fixed combination, no reordering of disks). Only
# a VM with the storage-protection machine's disks (scsi4) gets them; the free space is checked for the images' whole
# size, and put-stick counts their unwritten part as taken, so they cannot fill `local` however much of them is written.
NVME_MACHINE = "storage-protection"
NVME_SLOTS = {1: 15 * 1024 ** 3, 2: 2 * 1024 ** 3}  # bytes (slot 1: validation.NVME_PROFILE's target)
NVME_ARGS = "-drive file={path},if=none,id=dokunvme{slot},format=raw -device nvme,serial=DOKUSYN-NVME-{slot},drive=dokunvme{slot}"
# The "ambiguous" case (the lead, 2027-01-01): slot 2 reports the short serial QEMU gives the SCSI disk scsi2, the key a
# mirror's second target is named by, so that one filter value matches two observed disks of different buses.
NVME_TWIN_SERIAL = validation.NVME_TWIN_SERIAL  # "drive-scsi2"; the guest scripts resolve slot 2 by it too
NVME_BOOT = ",bootindex=1"  # slot 1 ahead of the configuration's order: the installed system of the NVMe case
NVME_PATH = r"""
nvme_path() {
  local p
  p="$(pvesm path "local:iso/doku-validation-$vmid-nvme-$1.img")"
  [[ "$p" =~ ^/[A-Za-z0-9/_.-]+/doku-validation-$vmid-nvme-$1\.img$ ]] || { echo "refused: nvme path '$p'" >&2; exit 2; }
  printf '%s' "$p"
}
nvme_args() { printf '%s' "NVME_ARGS"; }
nvme_reversed() { printf '%s' "NVME_REVERSED"; }
nvme_twin() { printf '%s' "NVME_TWIN"; }
nvme_stored() {
  [ -f "$1" ] && [ ! -L "$1" ] || { echo "refused: $1 is not a stored NVMe image" >&2; exit 2; }
  [ "$(stat -c '%u %a' -- "$1")" = "0 600" ] || { echo "refused: $1 is not root's only" >&2; exit 2; }
}
""".replace("NVME_ARGS", NVME_ARGS.format(path="$1", slot=1) + "$3 " + NVME_ARGS.format(path="$2", slot=2)).replace(
    "NVME_REVERSED", NVME_ARGS.format(path="$2", slot=2) + " " + NVME_ARGS.format(path="$1", slot=1)).replace(
    "NVME_TWIN", NVME_ARGS.format(path="$1", slot=1) + " " + NVME_ARGS.format(path="$2", slot=2).replace(
        "serial=DOKUSYN-NVME-2", f"serial={NVME_TWIN_SERIAL}"))
# The `args` a VM of the range may carry, exactly: the stick alone, the stick with both NVMe disks, both NVMe disks
# (Debian's boot), both with slot 1 booting first (the installed system of the NVMe case), both with slot 2 given first
# (Debian's boot in the order case), both with slot 2 reporting scsi2's short serial (the ambiguous case), and each
# single-media stick alone, live or attached (#1236 comment 5510). Nothing else. Called as a
# statement, not in a command substitution (where bash drops `set -e`): a path refused stops the script.
ALLOWED_ARGS = r"""
allowed_args() {
  local c s p p1 p2
  p1="$(nvme_path 1)"
  p2="$(nvme_path 2)"
  allowed=""
  for c in no-newc no-answer install; do
    p="$(stick_path "$c")"
    s="$(stick_args "$p")"
    allowed+="$s"$'\n'"$s $(nvme_args "$p1" "$p2" "")"$'\n'
  done
  allowed+="$(nvme_args "$p1" "$p2" "")"$'\n'"$(nvme_args "$p1" "$p2" "NVME_BOOT")"$'\n'"$(nvme_reversed "$p1" "$p2")"$'\n'"$(nvme_twin "$p1" "$p2")"$'\n'
  for c in MEDIA_NAMES; do
    p="$(stick_path "$c")"
    allowed+="$(media_live "$p")"$'\n'"$(media_attached "$p")"$'\n'
  done
}
""".replace("NVME_BOOT", NVME_BOOT).replace("MEDIA_NAMES", " ".join(MEDIA_CASES))
# Every stop and detach removes the stick's `args` when they are exactly this VM's stick, and refuses any other `args`.
# (`qm config` shows pending values: on a running VM the removal is pending until its next start.)
UNSTICK = STICK_PATH + NVME_PATH + ALLOWED_ARGS + r"""
seen_args="$(qm config "$vmid" | sed -n 's/^args: //p')"
if [ -n "$seen_args" ]; then
  allowed_args
  ours=no
  while IFS= read -r a; do
    if [ -n "$a" ] && [ "$seen_args" = "$a" ]; then ours=yes; fi
  done <<<"$allowed"
  [ "$ours" = yes ] || { echo "refused: args of VM $vmid are not this run's stick: $seen_args" >&2; exit 2; }
  qm set "$vmid" --delete args >/dev/null
  after="$(qm config "$vmid")"
  if grep -q '^args:' <<<"$after"; then echo "the args of VM $vmid were not removed" >&2; exit 1; fi
fi
"""
DETACH = BOOT_ORDER + UNSTICK + r"""
config="$(qm config "$vmid")"
line="$(grep '^sata0:' <<<"$config" || true)"
case "$line" in
  "") ;;
  "sata0: media:iso/debian-live-"*"-amd64-standard.iso,media=cdrom"*) qm set "$vmid" --delete sata0 >/dev/null; set_order scsi0 ;;
  "sata0: local:iso/doku-validation-$vmid-"*".iso,media=cdrom"*) qm set "$vmid" --delete sata0 >/dev/null; set_order scsi0 ;;
  *) echo "refused: sata0 of $vmid is not this run's CD-ROM: $line" >&2; exit 2 ;;
esac
"""
# The installers the installation run generates (#1107 step 3, comment 4779): on pve-lab's own `local` storage, never
# on shared storage, one per case and VM, removed at the end on every path.
CASES = ("install", "absent-disk", "other-card")
GENERATED = r"local:iso/doku-validation-90[1-4]-(install|absent-disk|other-card)\.iso"

# The VM of this run's lease, in two parts: OWN_VM checks the arguments (before any Proxmox command, so that a script
# refuses a bad argument before it reads anything), OWNED reads the VM's own configuration: its disposable tag and its
# lease id. Every script that changes the VM has both (review 2, finding 9).
OWN_VM = r"""set -euo pipefail
vmid="$1"; lease="$2"
[[ "$vmid" =~ ^90[1-4]$ && "$lease" =~ ^[A-Za-z0-9-]{8,64}$ ]] || { echo "refused" >&2; exit 2; }
"""
OWNED = r"""config="$(qm config "$vmid")"
grep -Eq '^tags: (.*[;, ])?disposable([;, ].*)?$' <<<"$config" || { echo "refused: VM $vmid has no disposable tag" >&2; exit 2; }
grep -qF -e "lease $lease" -e "lease%20$lease" <<<"$config" || { echo "refused: VM $vmid is not lease $lease's" >&2; exit 2; }
"""

# The stock live image boots first and falls back to the Debian disk; a generated installer boots alone (review 2,
# finding 1): when its CD-ROM does not boot, nothing else does, so a negative run cannot pass on a Debian system.
HOST_BOOT_IMAGE = OWN_VM + r"""volume="$3"
if [[ "$volume" =~ ^media:iso/debian-live-[0-9.]+-amd64-standard\.iso$ ]]; then order="sata0;scsi0"
elif [[ "$volume" =~ ^local:iso/doku-validation-$vmid-(install|absent-disk|other-card)\.iso$ ]]; then order="sata0"
else echo "refused" >&2; exit 2; fi
""" + OWNED + r"""test "$(qm status "$vmid")" = "status: stopped" || { echo "refused: VM $vmid is not stopped" >&2; exit 2; }
config="$(qm config "$vmid")"
if grep -q '^sata0:' <<<"$config"; then echo "refused: sata0 of $vmid is in use" >&2; exit 2; fi
qm set "$vmid" --sata0 "$volume,media=cdrom" >/dev/null
""" + BOOT_ORDER + r"""set_order "$order"
qm start "$vmid"
"""

HOST_DETACH = OWN_VM + OWNED + r"""test "$(qm status "$vmid")" = "status: stopped" || { echo "refused: VM $vmid is not stopped" >&2; exit 2; }
""" + DETACH

# Before the guarded destroy: the VM of this run's lease is stopped at once (the live system has no guest agent and
# GRUB ignores ACPI, so a shutdown would wait out its timeout), then its CD-ROM is removed.
HOST_STOP = OWN_VM + OWNED + r"""if [ "$(qm status "$vmid")" != "status: stopped" ]; then qm stop "$vmid"; fi
""" + DETACH

HOST_FREE = r"""set -euo pipefail
storage="$1"; file="$2"
[[ "$storage" == media && "$file" =~ ^debian-live-[0-9.]+-amd64-standard\.iso$ ]] || { echo "refused" >&2; exit 2; }
pvesm free "$storage:iso/$file"
"""

# A generated installer onto `local`, from standard input (this script is the command's argument): refused unless the
# storage has room for it and 2 GiB more (`local` is the host's root file system; review 2, finding 7), written beside
# its final name, its size and SHA-256 checked, then moved; root's only (it holds a password hash and public keys).
UPLOAD_MARGIN = 2 * 1024 ** 3
HOST_PUT_ISO = r"""set -euo pipefail
vmid="$1"; case="$2"; sha="$3"; bytes="$4"
[[ "$vmid" =~ ^90[1-4]$ && "$case" =~ ^(install|absent-disk|other-card)$ && "$sha" =~ ^[0-9a-f]{64}$ &&
   "$bytes" =~ ^[1-9][0-9]{0,11}$ ]] || { echo "refused" >&2; exit 2; }
path="$(pvesm path "local:iso/doku-validation-$vmid-$case.iso")"
dir="$(dirname -- "$path")"
avail="$(df --output=avail -B1 -- "$dir" | tail -n 1 | tr -d ' ')"
[[ "$avail" =~ ^[0-9]+$ ]] || { echo "refused: no free space read for $dir" >&2; exit 2; }
(( avail >= bytes + """ + str(UPLOAD_MARGIN) + r""" )) || { echo "refused: $dir has $avail bytes free; the upload needs $bytes and 2 GiB more" >&2; exit 2; }
partial="$path.partial"
trap 'rm -f -- "$partial"' EXIT
(umask 077; head -c "$bytes" > "$partial")
test "$(stat -c %s "$partial")" = "$bytes" || { echo "the upload is $(stat -c %s "$partial") bytes, not $bytes" >&2; exit 1; }
test "$(sha256sum "$partial" | cut -d' ' -f1)" = "$sha" || { echo "the upload's SHA-256 is not $sha" >&2; exit 1; }
mv -f -- "$partial" "$path"
echo stored
"""

# This VM's generated installers off `local`, one case or every case (and a partial upload); what was there is
# listed. Each removal is tried even when another fails (review 2, finding 10); `done` only when none failed.
HOST_FREE_ISO = r"""set -euo pipefail
vmid="$1"; only="${2:-}"
[[ "$vmid" =~ ^90[1-4]$ && ( -z "$only" || "$only" =~ ^(install|absent-disk|other-card)$ ) ]] || { echo "refused" >&2; exit 2; }
if [ -n "$only" ]; then cases=("$only"); else cases=(install absent-disk other-card); fi
failed=0
for case in "${cases[@]}"; do
  path="$(pvesm path "local:iso/doku-validation-$vmid-$case.iso")"
  rm -f -- "$path.partial" || failed=1
  if [ -e "$path" ]; then
    if pvesm free "local:iso/doku-validation-$vmid-$case.iso"; then echo "removed $case"; else echo "not removed $case"; failed=1; fi
  fi
done
[ "$failed" = 0 ] || exit 1
echo "done"
"""

# Boot this lease's VM, stopped, without a CD-ROM and without the stick's `args`, from one of its disks alone: scsi1 (the
# installed system), scsi2 (the single-media run's, its target changed on the console to scsi2) or scsi0 (Debian).
HOST_BOOT_DISK = OWN_VM + r"""slot="$3"
[[ "$slot" =~ ^scsi[012]$ ]] || { echo "refused" >&2; exit 2; }
""" + OWNED + r"""test "$(qm status "$vmid")" = "status: stopped" || { echo "refused: VM $vmid is not stopped" >&2; exit 2; }
config="$(qm config "$vmid")"
if grep -q '^sata0:' <<<"$config"; then echo "refused: sata0 of $vmid still holds a CD-ROM" >&2; exit 2; fi
if grep -q '^args:' <<<"$config"; then echo "refused: VM $vmid still has args (the stick)" >&2; exit 2; fi
""" + BOOT_ORDER + r"""set_order "$slot"
qm start "$vmid"
"""

# The ACPI power button of this lease's running VM, through QEMU's monitor (the installed system has no guest agent,
# so `qm shutdown` with the VM's agent option would not reach it).
HOST_POWERDOWN = OWN_VM + OWNED + r"""test "$(qm status "$vmid")" = "status: running" || { echo "refused: VM $vmid is not running" >&2; exit 2; }
pvesh create "/nodes/pve-lab/qemu/$vmid/monitor" --command system_powerdown >/dev/null
echo sent
"""

# What this lease's running VM shows on its screen (a negative run's installer error), as a base64 PPM; evidence only.
HOST_SCREEN = OWN_VM + OWNED + r"""test "$(qm status "$vmid")" = "status: running" || { echo "refused: VM $vmid is not running" >&2; exit 2; }
shot="$(mktemp --tmpdir --suffix=.ppm doku-screen-XXXXXX)"
trap 'rm -f -- "$shot"' EXIT
pvesh create "/nodes/pve-lab/qemu/$vmid/monitor" --command "screendump $shot" >/dev/null
base64 -w0 "$shot"
"""

# A stick image onto `local`, from standard input, as HOST_PUT_ISO stores an installer (the free space checked first,
# for the image's whole size and 2 GiB more, written beside its final name, its size and SHA-256 checked, root's only),
# written sparse: the image's unused blocks take no room.
HOST_PUT_STICK = r"""set -euo pipefail
vmid="$1"; case="$2"; sha="$3"; bytes="$4"
[[ "$vmid" =~ ^90[1-4]$ && "$case" =~ ^(STICK_NAMES)$ && "$sha" =~ ^[0-9a-f]{64}$ &&
   "$bytes" =~ ^[1-9][0-9]{0,11}$ ]] || { echo "refused" >&2; exit 2; }
""".replace("STICK_NAMES", STICK_NAMES) + STICK_PATH + NVME_PATH + r"""path="$(stick_path "$case")"
dir="$(dirname -- "$path")"
avail="$(df --output=avail -B1 -- "$dir" | tail -n 1 | tr -d ' ')"
[[ "$avail" =~ ^[0-9]+$ ]] || { echo "refused: no free space read for $dir" >&2; exit 2; }
# This VM's sparse NVMe images may still take their unwritten part: counted as taken.
unwritten=0
for n in 1 2; do
  p="$(nvme_path "$n")"
  if [ -L "$p" ]; then echo "refused: $p is a link" >&2; exit 2; fi
  if [ -f "$p" ]; then
    read -r size blocks unit < <(stat -c '%s %b %B' -- "$p")
    [[ "$size" =~ ^[0-9]+$ && "$blocks" =~ ^[0-9]+$ && "$unit" =~ ^[0-9]+$ ]] || { echo "refused: no size read for $p" >&2; exit 2; }
    (( size > blocks * unit )) && unwritten=$(( unwritten + size - blocks * unit ))
  fi
done
(( avail >= bytes + unwritten + """ + str(UPLOAD_MARGIN) + r""" )) || { echo "refused: $dir has $avail bytes free; the stick needs $bytes, this VM's NVMe images $unwritten more at most, and 2 GiB more" >&2; exit 2; }
partial="$path.partial"
trap 'rm -f -- "$partial"' EXIT
(umask 077; head -c "$bytes" | dd of="$partial" bs=1M iflag=fullblock conv=sparse status=none)
test "$(stat -c %s "$partial")" = "$bytes" || { echo "the upload is $(stat -c %s "$partial") bytes, not $bytes" >&2; exit 1; }
test "$(sha256sum "$partial" | cut -d' ' -f1)" = "$sha" || { echo "the upload's SHA-256 is not $sha" >&2; exit 1; }
mv -f -- "$partial" "$path"
echo stored
"""

# This lease's VM, stopped, without a CD-ROM and without `args`, booted with its stored stick as a USB disk ahead of
# the order scsi1 (the target: blank before the installation, so a stick that does not boot boots nothing; the
# installed system after it, which the default boot's checks would show). `args` are read back before the start.
HOST_BOOT_STICK = OWN_VM + r"""case="$3"; nvme="${4:-}"
[[ "$case" =~ ^(no-newc|no-answer|install)$ && ( -z "$nvme" || "$nvme" == nvme ) ]] || { echo "refused" >&2; exit 2; }
""" + OWNED + r"""test "$(qm status "$vmid")" = "status: stopped" || { echo "refused: VM $vmid is not stopped" >&2; exit 2; }
config="$(qm config "$vmid")"
if grep -q '^sata0:' <<<"$config"; then echo "refused: sata0 of $vmid still holds a CD-ROM" >&2; exit 2; fi
if grep -q '^args:' <<<"$config"; then echo "refused: VM $vmid already has args" >&2; exit 2; fi
""" + STICK_PATH + NVME_PATH + r"""path="$(stick_path "$case")"
[ -f "$path" ] && [ ! -L "$path" ] || { echo "refused: $path is not a stored stick" >&2; exit 2; }
[ "$(stat -c '%u %a' -- "$path")" = "0 600" ] || { echo "refused: $path is not root's only" >&2; exit 2; }
args="$(stick_args "$path")"
if [ -n "$nvme" ]; then  # the storage-protection machine only, both of its NVMe images stored
  grep -q '^scsi4:' <<<"$config" || { echo "refused: VM $vmid is not a storage-protection machine" >&2; exit 2; }
  p1="$(nvme_path 1)"
  p2="$(nvme_path 2)"
  nvme_stored "$p1"
  nvme_stored "$p2"
  args="$args $(nvme_args "$p1" "$p2" "")"
fi
qm set "$vmid" --args "$args" >/dev/null
seen="$(qm config "$vmid" | sed -n 's/^args: //p')"
[ "$seen" = "$args" ] || { echo "refused: VM $vmid has args '$seen', not the stick's: not started" >&2; exit 3; }
""" + BOOT_ORDER + r"""set_order scsi1
qm start "$vmid"
"""

# The stick's `args` off this lease's VM, running or not (the teardown of a kept VM: pending until its next start).
HOST_UNSTICK = OWN_VM + OWNED + UNSTICK + r"""echo done
"""

# This lease's VM, stopped, without a CD-ROM and without `args`, booted with both NVMe disks attached: `debian` from
# scsi0 (the preparation and the listings before and after), `installed` with slot 1 ahead of scsi0 (the installed
# system of the NVMe case), `reversed` from scsi0 with slot 2's device given first (the order case's observation),
# `twin` from scsi0 with slot 2 reporting scsi2's short serial (the ambiguous case's observation).
# `args` are read back before the start.
HOST_BOOT_NVME = OWN_VM + r"""mode="$3"
[[ "$mode" =~ ^(debian|installed|reversed|twin)$ ]] || { echo "refused" >&2; exit 2; }
""" + OWNED + r"""test "$(qm status "$vmid")" = "status: stopped" || { echo "refused: VM $vmid is not stopped" >&2; exit 2; }
config="$(qm config "$vmid")"
grep -q '^scsi4:' <<<"$config" || { echo "refused: VM $vmid is not a storage-protection machine" >&2; exit 2; }
if grep -q '^sata0:' <<<"$config"; then echo "refused: sata0 of $vmid still holds a CD-ROM" >&2; exit 2; fi
if grep -q '^args:' <<<"$config"; then echo "refused: VM $vmid already has args" >&2; exit 2; fi
""" + NVME_PATH + r"""p1="$(nvme_path 1)"
p2="$(nvme_path 2)"
nvme_stored "$p1"
nvme_stored "$p2"
if [ "$mode" = installed ]; then boot="NVME_BOOT"; else boot=""; fi
case "$mode" in
  reversed) args="$(nvme_reversed "$p1" "$p2")" ;;
  twin) args="$(nvme_twin "$p1" "$p2")" ;;
  *) args="$(nvme_args "$p1" "$p2" "$boot")" ;;
esac
qm set "$vmid" --args "$args" >/dev/null
seen="$(qm config "$vmid" | sed -n 's/^args: //p')"
[ "$seen" = "$args" ] || { echo "refused: VM $vmid has args '$seen', not its NVMe disks': not started" >&2; exit 3; }
""".replace("NVME_BOOT", NVME_BOOT) + BOOT_ORDER + r"""set_order scsi0
qm start "$vmid"
"""

# The two NVMe images of this lease's storage-protection VM onto `local`, blank and sparse, root's only; refused when
# either exists or `local` has less room than both images' whole size and 2 GiB more.
HOST_MAKE_NVME = OWN_VM + OWNED + r"""grep -q '^scsi4:' <<<"$config" || { echo "refused: VM $vmid is not a storage-protection machine" >&2; exit 2; }
""" + NVME_PATH + r"""p1="$(nvme_path 1)"
p2="$(nvme_path 2)"
for p in "$p1" "$p2"; do
  if [ -e "$p" ] || [ -L "$p" ]; then echo "refused: $p exists" >&2; exit 2; fi
done
dir="$(dirname -- "$p1")"
avail="$(df --output=avail -B1 -- "$dir" | tail -n 1 | tr -d ' ')"
[[ "$avail" =~ ^[0-9]+$ ]] || { echo "refused: no free space read for $dir" >&2; exit 2; }
(( avail >= NVME_TOTAL + UPLOAD_MARGIN )) || { echo "refused: $dir has $avail bytes free; the NVMe images need NVME_TOTAL and 2 GiB more" >&2; exit 2; }
(umask 077 && truncate -s NVME_SIZE_1 -- "$p1" && truncate -s NVME_SIZE_2 -- "$p2")
echo made
""".replace("NVME_TOTAL", str(sum(NVME_SLOTS.values()))).replace("UPLOAD_MARGIN", str(UPLOAD_MARGIN)).replace(
    "NVME_SIZE_1", str(NVME_SLOTS[1])).replace("NVME_SIZE_2", str(NVME_SLOTS[2]))

# The SHA-256 of one of this VM's NVMe images (slot 1 or 2), whole or of its first `bytes`, with the VM stopped: the
# image's path derived and checked as every NVMe script does.
HOST_SHA256_NVME = r"""set -euo pipefail
vmid="$1"; n="$2"; bytes="${3:-}"
[[ "$vmid" =~ ^90[1-4]$ && "$n" =~ ^[12]$ && ( -z "$bytes" || "$bytes" =~ ^[1-9][0-9]{0,11}$ ) ]] || { echo "refused: $vmid $n" >&2; exit 2; }
test "$(qm status "$vmid")" = "status: stopped" || { echo "refused: VM $vmid is not stopped" >&2; exit 2; }
""" + NVME_PATH + r"""path="$(nvme_path "$n")"
nvme_stored "$path"
if [ -n "$bytes" ]; then head -c "$bytes" -- "$path" | sha256sum | cut -d' ' -f1; else sha256sum -- "$path" | cut -d' ' -f1; fi
"""

# This VM's NVMe images off `local`; each removal tried even when another fails; `done` only when none failed.
HOST_FREE_NVME = r"""set -euo pipefail
vmid="$1"
[[ "$vmid" =~ ^90[1-4]$ ]] || { echo "refused" >&2; exit 2; }
code=0; status="$(qm status "$vmid" 2>&1)" || code=$?
case "$code:$status" in
  "0:status: stopped") ;;
  "2:Configuration file 'nodes/NODE/qemu-server/$vmid.conf' does not exist") ;;
  *) echo "refused: VM $vmid is neither stopped nor absent: $status" >&2; exit 2 ;;
esac
""".replace("NODE", dv.NODE) + NVME_PATH + r"""failed=0
for n in 1 2; do
  path="$(nvme_path "$n")"
  if [ -e "$path" ] || [ -L "$path" ]; then
    if pvesm free "local:iso/doku-validation-$vmid-nvme-$n.img"; then echo "removed $n"; else echo "not removed $n"; failed=1; fi
  fi
done
[ "$failed" = 0 ] || exit 1
echo "done"
"""

# This VM's stick images off `local`, one case or every case (and a partial upload), as HOST_FREE_ISO.
HOST_FREE_STICK = r"""set -euo pipefail
vmid="$1"; only="${2:-}"
[[ "$vmid" =~ ^90[1-4]$ && ( -z "$only" || "$only" =~ ^(STICK_NAMES)$ ) ]] || { echo "refused" >&2; exit 2; }
""".replace("STICK_NAMES", STICK_NAMES) + STICK_PATH + r"""if [ -n "$only" ]; then cases=("$only"); else cases=(ALL_CASES); fi
failed=0
for case in "${cases[@]}"; do
  path="$(stick_path "$case")"
  rm -f -- "$path.partial" || failed=1
  if [ -e "$path" ]; then
    if pvesm free "local:iso/doku-validation-$vmid-stick-$case.img"; then echo "removed $case"; else echo "not removed $case"; failed=1; fi
  fi
done
[ "$failed" = 0 ] || exit 1
echo "done"
""".replace("ALL_CASES", " ".join(STICK_CASES + MEDIA_CASES))

# Read only, before the run and after the destroy: no `args` on any VM of the disposable range, no stick image (or
# partial upload) of any. It answers `none` only when it could look (security review, finding 2): the configuration
# directory is there (pmxcfs mounted), each configuration is read in full, and `local`'s directory is a path of the
# stick's pattern that exists; otherwise it fails.
HOST_STICK_LEFTOVERS = r"""set -euo pipefail
confs=/etc/pve/qemu-server
[ -d "$confs" ] || { echo "refused: $confs is not there (is /etc/pve mounted?)" >&2; exit 2; }
found=0
for v in 901 902 903 904; do
  conf="$confs/$v.conf"
  if [ -e "$conf" ]; then
    text="$(cat -- "$conf")"
    if grep -q '^args:' <<<"$text"; then echo "args on VM $v"; found=1; fi
  fi
done
probe="$(pvesm path local:iso/doku-validation-901-stick-install.img)"
[[ "$probe" =~ ^/[A-Za-z0-9/_.-]+/doku-validation-901-stick-install\.img$ ]] || { echo "refused: stick path '$probe'" >&2; exit 2; }
dir="${probe%/*}"
[ -d "$dir" ] || { echo "refused: $dir is not a directory" >&2; exit 2; }
for f in "$dir"/doku-validation-90[1-4]-stick-* "$dir"/doku-validation-90[1-4]-nvme-*; do
  if [ -e "$f" ] || [ -L "$f" ]; then echo "image $(basename -- "$f")"; found=1; fi
done
if [ "$found" = 0 ]; then echo none; fi
"""

# A single-media stick on this lease's storage-protection VM, stopped, without a CD-ROM and without `args`: `live` with
# MEDIA_LIVE ahead of the order `slot` (scsi1 or scsi2: a blank target before the installation, so a stick that does
# not boot boots nothing, the installed system after it), `attached` with MEDIA_ATTACHED and the order `slot` alone
# (scsi0 Debian, scsi1 or scsi2 the installed system's first boot). `args` and the order read back before the start.
HOST_BOOT_MEDIA = OWN_VM + r"""case="$3"; mode="$4"; slot="$5"
[[ "$case" =~ ^(MEDIA_NAMES)$ && ( ( "$mode" == live && "$slot" =~ ^scsi[12]$ ) ||
   ( "$mode" == attached && "$slot" =~ ^scsi[012]$ ) ) ]] || { echo "refused" >&2; exit 2; }
""".replace("MEDIA_NAMES", "|".join(MEDIA_CASES)) + OWNED + r"""test "$(qm status "$vmid")" = "status: stopped" || { echo "refused: VM $vmid is not stopped" >&2; exit 2; }
config="$(qm config "$vmid")"
grep -q '^scsi4:' <<<"$config" || { echo "refused: VM $vmid is not a storage-protection machine" >&2; exit 2; }
if grep -q '^sata0:' <<<"$config"; then echo "refused: sata0 of $vmid still holds a CD-ROM" >&2; exit 2; fi
if grep -q '^args:' <<<"$config"; then echo "refused: VM $vmid already has args" >&2; exit 2; fi
""" + STICK_PATH + r"""path="$(stick_path "$case")"
[ -f "$path" ] && [ ! -L "$path" ] || { echo "refused: $path is not a stored stick" >&2; exit 2; }
[ "$(stat -c '%u %a' -- "$path")" = "0 600" ] || { echo "refused: $path is not root's only" >&2; exit 2; }
if [ "$mode" = live ]; then args="$(media_live "$path")"; else args="$(media_attached "$path")"; fi
qm set "$vmid" --args "$args" >/dev/null
seen="$(qm config "$vmid" | sed -n 's/^args: //p')"
[ "$seen" = "$args" ] || { echo "refused: VM $vmid has args '$seen', not the stick's: not started" >&2; exit 3; }
""" + BOOT_ORDER + r"""set_order "$slot"
qm start "$vmid"
"""

# What the running VM's network card has carried since its start (#1236 comment 5510: the live boots must send no
# frame): the counters of its tap device on the host, read only. rx_packets counts what the guest sent.
HOST_TAP = r"""set -euo pipefail
vmid="$1"
[[ "$vmid" =~ ^90[1-4]$ ]] || { echo "refused" >&2; exit 2; }
test "$(qm status "$vmid")" = "status: running" || { echo "refused: VM $vmid is not running" >&2; exit 2; }
dir="/sys/class/net/tap${vmid}i0/statistics"
[ -d "$dir" ] || { echo "refused: VM $vmid has no tap${vmid}i0" >&2; exit 2; }
for c in rx_packets rx_bytes tx_packets; do
  v="$(cat -- "$dir/$c")"
  [[ "$v" =~ ^[0-9]+$ ]] || { echo "refused: $c reads '$v'" >&2; exit 2; }
  echo "$c $v"
done
"""

# The SHA-256 of one of this VM's stored single-media sticks, the VM stopped (what a live boot wrote on it).
HOST_SHA256_STICK = r"""set -euo pipefail
vmid="$1"; case="$2"
[[ "$vmid" =~ ^90[1-4]$ && "$case" =~ ^(MEDIA_NAMES)$ ]] || { echo "refused" >&2; exit 2; }
test "$(qm status "$vmid")" = "status: stopped" || { echo "refused: VM $vmid is not stopped" >&2; exit 2; }
""".replace("MEDIA_NAMES", "|".join(MEDIA_CASES)) + STICK_PATH + r"""path="$(stick_path "$case")"
[ -f "$path" ] && [ ! -L "$path" ] || { echo "refused: $path is not a stored stick" >&2; exit 2; }
[ "$(stat -c '%u %a' -- "$path")" = "0 600" ] || { echo "refused: $path is not root's only" >&2; exit 2; }
sha256sum -- "$path" | cut -d' ' -f1
"""

HOST_SCRIPTS = {"sha256": HOST_SHA256, "image": HOST_IMAGE, "boot-image": HOST_BOOT_IMAGE, "detach": HOST_DETACH,
                "stop": HOST_STOP, "free": HOST_FREE, "put-iso": HOST_PUT_ISO, "free-iso": HOST_FREE_ISO,
                "boot-disk": HOST_BOOT_DISK, "powerdown": HOST_POWERDOWN, "screen": HOST_SCREEN,
                "put-stick": HOST_PUT_STICK, "boot-stick": HOST_BOOT_STICK, "unstick": HOST_UNSTICK,
                "free-stick": HOST_FREE_STICK, "stick-leftovers": HOST_STICK_LEFTOVERS, "boot-nvme": HOST_BOOT_NVME,
                "make-nvme": HOST_MAKE_NVME, "free-nvme": HOST_FREE_NVME, "sha256-nvme": HOST_SHA256_NVME,
                "boot-media": HOST_BOOT_MEDIA, "tap": HOST_TAP, "sha256-stick": HOST_SHA256_STICK}
UPLOADS = ("put-iso", "put-stick")  # the scripts that read a file on standard input


class Failure(dv.Failure):
    pass


class Interrupted(KeyboardInterrupt):
    """SIGTERM or SIGHUP (a closed terminal), raised where the run is, so that it tears down as after Ctrl-C."""


def terminated(signum, frame):
    raise Interrupted(f"signal {signum}")


SIGNALS = (signal.SIGTERM, signal.SIGHUP)  # handled as Ctrl-C (security review of #1236, finding 4)


# What the run knows of the live image on media: absent (not asked yet), maybe (asked, no answer: a download may have
# happened or still run), present (there before the run), downloaded (put there by this run).
IMAGE_STATES = ("absent", "maybe", "present", "downloaded")


def log(message):
    dv.log(message)


# ── Interfaces the tests fake ──────────────────────────────────────────────────────────────────────────────────


class Host:
    """pve-lab over the workstation's root SSH: fixed scripts on standard input, their arguments on the command line."""

    def __init__(self, address=dv.NODE_ADDRESS, ssh="ssh"):
        self.address, self.ssh = address, ssh

    def argv(self, *remote, tty=False):
        return [self.ssh, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", *(["-T"] if not tty else []),
                f"root@{self.address}", *remote]

    def script(self, name, *args, timeout=1800, data_path=None):
        """A fixed script on the host's standard input, or, with data_path, as the command's argument with that file on
        standard input (the upload of a generated installer)."""
        text = HOST_SCRIPTS[name]
        quoted = [shlex.quote(str(a)) for a in args]
        log(f"root@{self.address}: {name} {' '.join(map(str, args))}")
        try:
            if data_path is None:
                done = subprocess.run(self.argv("bash", "-s", "--", *quoted), input=text.encode(), capture_output=True,
                                      timeout=timeout, env=dv.child_env())
            else:
                with open(data_path, "rb") as data:
                    done = subprocess.run(self.argv("bash", "-c", shlex.quote(text), "doku", *quoted), stdin=data,
                                          capture_output=True, timeout=timeout, env=dv.child_env())
        except (OSError, subprocess.TimeoutExpired) as error:
            raise Failure(dv.EXIT_ERROR, f"host script failed: {error}") from None
        stdout, stderr = done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")
        if stderr:
            print(stderr[-4000:], file=sys.stderr, end="")
        if done.returncode != 0:
            raise Failure(dv.EXIT_GUARD if done.returncode == 2 else dv.EXIT_ERROR,
                          f"host script exited {done.returncode}: {stderr.strip()[-300:]}")
        return stdout

    def console(self, vmid):
        """The VM's serial port (its QEMU socket on the host) as a byte stream."""
        return SerialStream(subprocess.Popen(self.argv("socat", "-", f"UNIX-CONNECT:/var/run/qemu-server/{int(vmid)}.serial0"),
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr,
                                             env=dv.child_env()))


class SerialStream:
    def __init__(self, process):
        self.process = process

    def read(self, timeout):
        ready, _, _ = select.select([self.process.stdout], [], [], timeout)
        if not ready:
            return b""
        chunk = os.read(self.process.stdout.fileno(), 65536)
        if not chunk:
            raise bootstrap.Refused("the serial console closed")
        return chunk

    def write(self, data):
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()


class Guest:
    """The VM's Debian system as user debian, with the host key pinned by `up`."""

    def __init__(self, known_hosts, ssh="ssh"):
        self.known_hosts, self.ssh = known_hosts, ssh

    def root(self, ip, script, *args, data=b"", timeout=900):
        command = " ".join(["sudo", "bash", "-c", shlex.quote(script), "doku"] + [shlex.quote(str(a)) for a in args])
        argv = [self.ssh, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o",
                f"UserKnownHostsFile={self.known_hosts}", "-o", "ConnectTimeout=10", f"{dv.SSH_USER}@{ip}", command]
        try:
            done = subprocess.run(argv, input=data, capture_output=True, timeout=timeout, env=dv.child_env())
        except (OSError, subprocess.TimeoutExpired) as error:
            return 255, "", str(error)
        return done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")


class Installed:
    """The installed Proxmox VE over SSH as root, once its host key is pinned in this run's own known_hosts file (two
    channels agreed: the key it shows on the network and the key read from its disk with the machine off); before
    that, only whether its port answers and which key it shows."""

    def __init__(self, known_hosts=None, ssh="ssh", keyscan="ssh-keyscan"):
        self.known_hosts, self.ssh, self.keyscan_tool = known_hosts, ssh, keyscan

    def port_open(self, ip, timeout=5):
        try:
            with socket.create_connection((ip, 22), timeout=timeout):
                return True
        except OSError:
            return False

    def keyscan(self, ip):
        """The Ed25519 host key the system shows ("ssh-ed25519 AAAA…"), or ""; nothing is sent but the scan."""
        try:
            done = subprocess.run([self.keyscan_tool, "-T", "10", "-t", "ed25519", ip], capture_output=True, text=True,
                                  timeout=60, env=dv.child_env())
        except (OSError, subprocess.TimeoutExpired):
            return ""
        for line in done.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0] == ip and parts[1] == "ssh-ed25519":
                return f"{parts[1]} {parts[2]}"
        return ""

    def pin(self, ip, key):
        write_private(self.known_hosts, f"{ip} {key}\n")

    def root(self, ip, command, data=b"", timeout=900):
        argv = [self.ssh, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o",
                f"UserKnownHostsFile={self.known_hosts}", "-o", "GlobalKnownHostsFile=/dev/null", "-o", "ForwardAgent=no",
                "-o", "ClearAllForwardings=yes", "-o", "ConnectTimeout=10", f"root@{ip}", command]
        try:
            done = subprocess.run(argv, input=data, capture_output=True, timeout=timeout, env=dv.child_env())
        except (OSError, subprocess.TimeoutExpired) as error:
            return 255, "", str(error)
        return done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")


def stage_detail(stderr):
    """The report's detail of a failed stage: the stage's own refusal line (`refused: …`, the last one), never the
    container's raw output that precedes it (run 1 of #1236 quoted the assistant's lines); the log keeps the rest."""
    refusals = [line for line in stderr.splitlines() if line.startswith("refused: ")]
    if refusals:
        return observed.printable(refusals[-1].removeprefix("refused: "))[:300]
    return "no refusal line from the stage; its output is in the log"


def refusal_text(stderr):
    """A stage's last refusal with its reasons (the indented lines after it), printable, at most 4000 characters."""
    lines = stderr.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith("refused: ")]
    if not starts:
        return ""
    block = [lines[starts[-1]]]
    for line in lines[starts[-1] + 1:]:
        if not line.startswith("  "):
            break
        block.append(line)
    return "\n".join(observed.printable(line)[:300] for line in block)[:4000]


class Tools:
    """The stages of doku_proxmox_bootstrap as the operator runs them (`python -m doku_proxmox_bootstrap`), in a child
    whose environment holds the session and the throw-away root password only; the negative installers through the
    package's iso.build (their plans are refused by the iso stage on purpose); the official ISO from its cache."""

    def __init__(self, download=False, run=subprocess.run, engine=None):
        self.download, self.run, self.engine = download, run, engine

    def source_iso(self, settings):
        try:
            return site_install.source_iso(settings, self.download)
        except SystemExit as error:
            raise Failure(dv.EXIT_GUARD, str(error)) from None

    def live_iso(self, settings):
        try:
            return site_install.live_iso(settings, self.download)
        except SystemExit as error:
            raise Failure(dv.EXIT_GUARD, str(error)) from None

    def cached_bytes(self, settings):
        """The pinned images' sizes in the cache ("iso", "live"), None for one not fetched yet: read without fetching."""
        sizes = {}
        for key, find in (("iso", site_install.source_iso), ("live", site_install.live_iso)):
            try:
                sizes[key] = find(settings, False).stat().st_size
            except (SystemExit, OSError):
                sizes[key] = None
        return sizes

    def free_bytes(self, path):
        """The free bytes of the file system that holds path (its nearest existing directory)."""
        path = Path(path).absolute()
        while not path.exists():
            path = path.parent
        return shutil.disk_usage(path).free

    def negative_stick(self, settings, release, live, workdir, name, newc):
        """A stick without an answer, its flag set (the single-stick run's controls a and b): stick.assemble's
        validation variants, which the CLI never builds."""
        engine = self.engine or shutil.which("docker") or shutil.which("podman")
        if not engine:
            raise Failure(dv.EXIT_GUARD, "docker or podman is needed for the assistant")
        try:
            path, _ = sticks.assemble(settings, release, live, None, workdir, name, engine, self.logged,
                                      bootstrap.FIRST_BOOT.read_bytes(), serial=True, newc=newc, armed=True,
                                      env=dv.child_env())
        except bootstrap.Refused as error:
            raise Failure(dv.EXIT_ERROR, f"the {name} stick was not built: {error}") from None
        return path

    def media_control_stick(self, settings, release, live, workdir, name, bundle, handoff, now):
        """A single-media stick with a handoff already on it (the single-media run's controls of point 12):
        stick.assemble's handoff, which the CLI never builds; its bundle checked at `now`, the handoff's time."""
        engine = self.engine or shutil.which("docker") or shutil.which("podman")
        if not engine:
            raise Failure(dv.EXIT_GUARD, "docker or podman is needed for the assistant")
        try:
            path, _ = sticks.assemble(settings, release, live, None, workdir, name, engine, self.logged,
                                      bootstrap.FIRST_BOOT.read_bytes(), serial=True, media=[Path(bundle)],
                                      handoff=Path(handoff), now=now, env=dv.child_env())
        except bootstrap.Refused as error:
            raise Failure(dv.EXIT_ERROR, f"the {name} stick was not built: {error}") from None
        return path

    def logged(self, argv, **kwargs):
        """The assistant's own output to the log (file descriptor 2), never to standard output, which carries the JSON
        result (review 2, finding 10)."""
        return self.run(argv, stdout=2, **kwargs)

    def stage(self, args, password):
        env = {**dv.child_env(), "PYTHONPATH": str(ROOT / "tools/doku_proxmox_bootstrap/src"), PASSWORD_KEY: password}
        log(f"doku_proxmox_bootstrap {' '.join(map(str, args))}")
        try:
            done = subprocess.run([sys.executable, "-B", "-m", "doku_proxmox_bootstrap", *map(str, args)], env=env,
                                  capture_output=True, text=True, timeout=3600)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise Failure(dv.EXIT_ERROR, f"the {args[0]} stage did not finish: {error}") from None
        print(done.stdout[-4000:] + done.stderr[-4000:], file=sys.stderr, end="")
        if done.returncode != 0:
            raise Failure(dv.EXIT_GUARD if done.returncode == 1 else dv.EXIT_ERROR,
                          f"the {args[0]} stage exited {done.returncode}: {stage_detail(done.stderr)}")
        return done.stdout

    def refusal(self, args, password):
        """A stage the case expects to refuse: its exit code and its refusal with every reason (the lines after the
        last `refused:` line), never raised; the rest of its output to the log."""
        env = {**dv.child_env(), "PYTHONPATH": str(ROOT / "tools/doku_proxmox_bootstrap/src"), PASSWORD_KEY: password}
        log(f"doku_proxmox_bootstrap {' '.join(map(str, args))} (a refusal expected)")
        try:
            done = subprocess.run([sys.executable, "-B", "-m", "doku_proxmox_bootstrap", *map(str, args)], env=env,
                                  capture_output=True, text=True, timeout=600)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise Failure(dv.EXIT_ERROR, f"the {args[0]} stage did not finish: {error}") from None
        print(done.stdout[-4000:] + done.stderr[-4000:], file=sys.stderr, end="")
        return done.returncode, refusal_text(done.stderr)

    def stop_container(self, name):
        """An assistant container an interrupted build left running (review 2, finding 6); absent is fine."""
        engine = self.engine or shutil.which("docker") or shutil.which("podman")
        if engine:
            subprocess.run([engine, "rm", "-f", name], capture_output=True, timeout=120, env=dv.child_env())

    def negative_iso(self, document, plan, text, workdir, source, settings):
        engine = self.engine or shutil.which("docker") or shutil.which("podman")
        if not engine:
            raise Failure(dv.EXIT_GUARD, "docker or podman is needed for the assistant")
        try:
            path, _ = artifacts.build(document, plan, text, bootstrap.FIRST_BOOT.read_bytes(), settings, workdir, source,
                                      engine, self.logged, env=dv.child_env())
        except bootstrap.Refused as error:
            raise Failure(dv.EXIT_ERROR, f"the negative installer was not built: {error}") from None
        return path


# ── The runs ───────────────────────────────────────────────────────────────────────────────────────────────────


def by_id(disk):
    return f"/dev/disk/by-id/scsi-{disk['serial']}"


class Run:
    """What both runs share: the lease and its slot lock, the ownership checks, SIGTERM handled as Ctrl-C, the forced
    stop and the guarded destroy at every end (or what is left, with the command), the result and the report."""
    MACHINE = None
    SIZE = SIZE

    def __init__(self, workflow, host, guest, work, owner, ttl, ssh_public_key, keep_on_failure=False, lock_timeout=300):
        self.w, self.host, self.guest, self.d = workflow, host, guest, workflow.d
        self.work, self.owner, self.ttl, self.key = Path(work), owner, ttl, ssh_public_key
        self.keep, self.lock_timeout = keep_on_failure, lock_timeout
        self.name = self.vmid = self.up = None

    # The parts of a run that differ.
    def initial(self):
        return {"action": self.MACHINE, "checks": {}}

    def before_up(self):
        pass

    def body(self, result, name, vmid, ip, up):
        raise NotImplementedError

    def record(self, result):
        pass

    def kept(self):
        return {}

    def state(self):
        return {}

    def before_down(self, outcome):
        pass

    def after_down(self, code, outcome):
        return True

    def left(self, teardown):
        return ""

    def report(self, result):
        raise NotImplementedError

    # Shared.
    def wait_stopped(self, vmid, seconds, what, detail=None):
        ends = self.d.clock() + seconds
        while self.d.proxmox.vm_status(dv.NODE, vmid).get("status") != "stopped":
            if self.d.clock() > ends:
                raise Failure(dv.EXIT_VERIFY, f"{what}: VM {vmid} still running after {seconds} s"
                                              + (f"; {detail()}" if detail else ""))
            self.d.sleep(5)

    def wait_installed(self, vmid, ip, started):
        """The installation's power-off, within INSTALL_WAIT; stopped early when the Debian address answers SSH (the
        installer does not open it: the VM booted Debian, #1107 run 4)."""
        ends = started + INSTALL_WAIT
        while self.d.proxmox.vm_status(dv.NODE, vmid).get("status") != "stopped":
            if self.installed.port_open(ip):
                raise Failure(dv.EXIT_VERIFY, f"the installation: {ip}:22 answered after about {int(self.d.clock() - started)} s"
                                              ": the VM booted Debian, not the installer")
            if self.d.clock() > ends:
                raise Failure(dv.EXIT_VERIFY, f"the installation: VM {vmid} still running after {INSTALL_WAIT} s")
            self.d.sleep(5)

    def power_off(self, ip):
        self.guest.root(ip, "systemctl poweroff", timeout=60)  # the connection may drop: the VM's state decides

    def own(self, name, up):
        """The slot's lease is still this run's (the lease id `up` returned) and its VM is there and ours."""
        lease, config = self.w.ownership(name, self.owner)
        if lease.get("lease_id") != up["lease"] or config is None:
            raise Failure(dv.EXIT_GUARD, f"{name} is no longer this run's VM (lease {lease.get('lease_id')}, this run's "
                                         f"{up['lease']}; VM {'present' if config is not None else 'absent'}): not touched")

    def run(self):
        result = self.initial()
        self.work.mkdir(mode=0o700, parents=True, exist_ok=False)
        os.chmod(self.work, 0o700)  # mkdir's mode is masked, and a setgid parent passes its bit on
        previous = {s: signal.signal(s, terminated) for s in SIGNALS}
        try:
            return self.steps(result)
        finally:
            for s, handler in previous.items():
                signal.signal(s, handler)

    def steps(self, result):
        try:
            self.before_up()
        except dv.Failure as error:  # refused before anything was leased
            return self.finish(error.code, result, str(error))
        try:
            code, up = self.w.up(self.owner, self.SIZE, self.ttl, None, self.key, self.keep, self.lock_timeout,
                                 machine=self.MACHINE)
        except KeyboardInterrupt as error:
            result["leftovers"] = "interrupted during up: a lease or a VM may remain (make disposable-vm-list)"
            return self.finish(dv.EXIT_ERROR, result, f"interrupted during up ({error or 'Ctrl-C'})")
        result["up"] = {k: up.get(k) for k in ("name", "vmid", "address", "lease", "status", "error", "teardown")}
        if code != dv.EXIT_OK:
            return self.finish(code, result, f"up failed: {up.get('error')}")
        name, vmid, ip = up["name"], up["vmid"], dv.host(up["address"])
        result["machine"], self.name, self.vmid, self.up = name, name, vmid, up
        slot, failure = None, None
        try:
            slot = self.w.slot_lock(name).acquire(self.lock_timeout)
            self.own(name, up)
            self.body(result, name, vmid, ip, up)
            failed = sorted(k for k, v in result["checks"].items() if not v["ok"])
            if failed:
                failure = Failure(dv.EXIT_VERIFY, "checks failed: " + ", ".join(failed))
        except (dv.Failure, bootstrap.Refused, *dv.TOOL_ERRORS) as error:
            failure = error if isinstance(error, dv.Failure) else Failure(
                dv.EXIT_VERIFY if isinstance(error, bootstrap.Refused) else dv.EXIT_ERROR, str(error))
        except KeyboardInterrupt as error:
            failure = Failure(dv.EXIT_ERROR, f"interrupted ({error or 'Ctrl-C'})")
        finally:
            self.record(result)
            if slot is not None:
                slot.release()
        if failure is not None and self.keep:
            result["teardown"] = {"status": "kept", "reason": "--keep-on-failure", **self.kept()}
        else:
            try:
                result["teardown"] = self.teardown(name, vmid, up)
            except (dv.Failure, *dv.TOOL_ERRORS, KeyboardInterrupt) as error:
                result["teardown"] = {"status": "failed", "error": f"{type(error).__name__}: {error}", **self.state()}
        if result["teardown"]["status"] != "ok":
            result["leftovers"] = self.leftovers(name, result["teardown"])
            log(f"LEFT: {result['leftovers']}")
            if failure is None:
                failure = Failure(dv.EXIT_ERROR, "teardown failed")
        return self.finish(failure.code if failure else dv.EXIT_OK, result, str(failure) if failure else None)

    def leftovers(self, name, teardown):
        vm = ("destroyed" if teardown.get("destroyed") else
              f"{name} may remain: make disposable-vm-down DISPOSABLE_VM_APPROVED=yes DISPOSABLE_NAME={name}")
        return f"VM: {vm}; {self.left(teardown)}"

    def teardown(self, name, vmid, up):
        """Stop this run's VM at once and remove its CD-ROM, then the guarded destroy, and what the run put elsewhere."""
        outcome = {"status": "failed", "destroyed": False}
        try:
            self.own(name, up)
        except dv.Failure as error:
            outcome.update(error=str(error), **self.state())
            return outcome
        try:
            self.host.script("stop", vmid, up["lease"])
        except dv.Failure as error:
            outcome["stop_error"] = str(error)  # the guarded destroy still runs; it may wait for a shutdown
        self.before_down(outcome)
        code, down = self.w.down(name, self.owner, self.lock_timeout)
        outcome.update(destroyed=code == dv.EXIT_OK, error=down.get("error"), checks=down.get("checks"))
        clean = self.after_down(code, outcome)
        outcome["status"] = "ok" if code == dv.EXIT_OK and clean else "failed"
        return outcome

    def finish(self, code, result, error):
        result["status"] = "ok" if code == dv.EXIT_OK else "failed"
        if error:
            result["error"] = error
            log(f"FAILED: {error}")
        result["exit_code"] = code
        result["artifacts"] = str(self.work)
        write_private(self.work / "result.json", json.dumps(result, indent=2, default=str) + "\n")
        write_private(self.work / "report.md", self.report(result))
        return code, result


class LiveDiscovery(Run):
    MACHINE = MACHINE

    def __init__(self, workflow, host, guest, settings, collector_bytes, work, owner, ttl, ssh_public_key, extra="",
                 keep_on_failure=False, lock_timeout=300, settle=45):
        super().__init__(workflow, host, guest, work, owner, ttl, ssh_public_key, keep_on_failure, lock_timeout)
        self.pins = bootstrap.check_live(settings.get("live") or {})
        self.collector = collector_bytes
        self.extra, self.settle = extra, settle
        self.file = self.pins["url"].rsplit("/", 1)[-1]
        if not ISO_NAME.match(self.file):
            raise Failure(dv.EXIT_GUARD, f"settings.live.url names {self.file!r}, not a Debian live standard image")
        self.volume = f"{dv.MEDIA_DATASTORE}:iso/{self.file}"
        self.line = live_route.kernel_line(self.pins["kernel"], self.pins["parameters"], extra)
        self.console = None

    def prepare(self, ip):
        code, out, err = self.guest.root(ip, live_route.OLD_DISK, by_id(OLD_DISK), OLD_DISK["bytes"])
        if code != 0 or out.strip().splitlines()[-1:] != ["old disk ready"]:
            raise Failure(dv.EXIT_ERROR, f"the old disk was not prepared (exit {code}): {err.strip()[-300:]}")
        code, out, err = self.guest.root(ip, live_route.STICK, by_id(STICK), STICK["bytes"], data=self.collector)
        want = hashlib.sha256(self.collector).hexdigest()
        if code != 0 or out.strip().splitlines()[-1:] != ["stick ready"] or f"{want}  /mnt/collector.py" not in out:
            raise Failure(dv.EXIT_ERROR, f"the stick was not prepared with collector.py {want[:16]}… (exit {code}): "
                                         f"{err.strip()[-300:]}")

    def old_disk_sha256(self, vmid):
        out = self.host.script("sha256", vmid, OLD_DISK["slot"]).strip()
        if not re.fullmatch(r"[0-9a-f]{64}", out):
            raise Failure(dv.EXIT_ERROR, f"no SHA-256 of the old disk: {out[-100:]!r}")
        return out

    def image(self):
        lines = self.host.script("image", dv.NODE, dv.MEDIA_DATASTORE, self.file, self.pins["url"],
                                 self.pins["sha256"], timeout=3600).split()
        if len(lines) != 2 or lines[0] not in ("present", "downloaded"):
            raise Failure(dv.EXIT_ERROR, f"the live image on {dv.MEDIA_DATASTORE}: unexpected answer {lines!r}")
        if lines[1] != self.pins["sha256"]:
            raise Failure(dv.EXIT_GUARD, f"{self.volume} has SHA-256 {lines[1][:16]}…, not the pinned "
                                         f"{self.pins['sha256'][:16]}…: not booted (remove it by hand)")
        return lines[0] == "downloaded"

    def initial(self):
        return {"action": MACHINE, "image": self.file, "extra_parameters": self.extra, "kernel_line": self.line,
                "checks": {}, "observations": {}, "typed": []}

    def before_up(self):
        self.image_state = "absent"

    def body(self, result, name, vmid, ip, up):
        self.prepare(ip)
        self.power_off(ip)
        self.wait_stopped(vmid, STOP_WAIT, "the Debian system's power-off")
        before = self.old_disk_sha256(vmid)
        result["old_disk_before"] = before
        self.image_state = "maybe"
        self.image_state = "downloaded" if self.image() else "present"
        self.own(name, up)  # still this run's VM, right before the host writes to its configuration
        self.host.script("boot-image", vmid, up["lease"], self.volume)
        stream = self.host.console(vmid)
        self.console = live_route.Console(stream.read, stream.write, clock=self.d.clock, sleep=self.d.sleep)
        try:
            live_route.grub_boot(self.console, self.line, self.pins["initrd"], settle=self.settle)
            live_route.session(self.console)
        finally:
            stream.close()
        self.wait_stopped(vmid, LIVE_STOP_WAIT, "the live system's power-off")
        after = self.old_disk_sha256(vmid)
        result["old_disk_after"] = after
        self.host.script("detach", vmid, up["lease"])
        result["checks"] = live_route.checks(self.console.transcript, before, after, OLD_DISK["serial"], STICK["serial"],
                                             self.line)

    def record(self, result):
        if self.console is not None:
            result["typed"] = self.console.typed
            result["observations"] = live_route.observations(self.console.transcript)
            write_private(self.work / "console.txt", self.console.transcript)

    def kept(self):
        return {"image": self.image_state}

    def state(self):
        return {"image": self.image_state}

    def after_down(self, code, outcome):
        """The image leaves media only if this run put it there and the VM that used it is gone."""
        if self.image_state == "downloaded" and code == dv.EXIT_OK:
            try:
                self.host.script("free", dv.MEDIA_DATASTORE, self.file)
                outcome["image"] = "removed"
            except dv.Failure as error:
                outcome.update(image="downloaded, not removed", image_error=str(error))
                return False
            return True
        outcome["image"] = {"absent": "not touched", "maybe": "may have been downloaded", "present": "kept (there before)",
                            "downloaded": "kept (the VM was not destroyed)"}[self.image_state]
        return self.image_state != "maybe"

    def left(self, teardown):
        image = {"absent": "not touched", "maybe": f"{self.volume} may have been downloaded (or still be downloading): "
                 f"check pvesm list {dv.MEDIA_DATASTORE} --content iso",
                 "present": f"{self.volume} was there before the run: kept",
                 "downloaded": f"{self.volume} downloaded by this run"
                 + (": removed" if teardown.get("image") == "removed" else ": still there")}[self.image_state]
        return f"image: {image}"

    def report(self, result):
        return live_route.report(result)


class Installation(Run):
    """The installation proven end to end on an `installer` VM (#1107 step 3, comment 4727; decisions in comment 4779):
    the negative runs on the empty target first, then the installation, its first boot, the installed system read with
    it off, its checks over SSH with the pinned key; every generated installer removed at every end."""
    MACHINE = INSTALL_MACHINE

    def __init__(self, workflow, host, guest, installed, tools, settings, collector_bytes, work, owner, ttl,
                 ssh_public_key, keep_on_failure=False, lock_timeout=300, settings_path=SETTINGS):
        super().__init__(workflow, host, guest, work, owner, ttl, ssh_public_key, keep_on_failure, lock_timeout)
        self.installed, self.tools, self.settings, self.collector = installed, tools, settings, collector_bytes
        self.settings_path = settings_path
        self.release = settings["iso"]["release"]
        self.password = None
        self.isos = {}  # case -> the generated installer in the work directory
        self.uploaded = False
        self.generated = "none uploaded"
        self.local_left = []

    def initial(self):
        return {"action": "install", "release": self.release, "negative_wait": NEGATIVE_WAIT, "checks": {}}

    def verdict(self, result, name, found, stop=False):
        result["checks"][name] = found
        if stop and not found["ok"]:
            raise Failure(dv.EXIT_VERIFY, f"{name}: {found['detail']}")
        return found

    # The machine before anything is installed.
    def prepare(self, ip):
        code, out, err = self.guest.root(ip, validation.EXCLUDED_DISK, by_id(KEPT), KEPT["bytes"])
        if code != 0 or out.strip().splitlines()[-1:] != ["excluded disk ready"]:
            raise Failure(dv.EXIT_ERROR, f"the kept disk was not prepared (exit {code}): {err.strip()[-300:]}")

    def observe(self, ip):
        """The package's collector in the VM's Debian system, as root over the run's SSH: a real observation."""
        code, out, err = self.guest.root(ip, "exec python3 -I -B -", data=self.collector, timeout=discovery.DEADLINE + 120)
        if code != 0:
            raise Failure(dv.EXIT_ERROR, f"the collector failed in the VM (exit {code}): "
                                         f"{observed.printable(err.strip()[-300:])}")
        try:
            seen = json.loads(out)
            seen["collector"]["sha256"] = hashlib.sha256(self.collector).hexdigest()  # what was sent
            observed.check(seen)
        except (ValueError, KeyError, TypeError, AttributeError, observed.Refused) as error:
            raise Failure(dv.EXIT_ERROR, f"no usable observation came back: {observed.printable(str(error))[:300]}") from None
        write_private(self.work / "observation.json", json.dumps(seen, indent=1, sort_keys=True) + "\n")
        return seen

    def digests(self, vmid):
        """SHA-256 of the whole Debian disk, of the target's first 64 MiB and of the whole kept disk, read through the
        host with the VM stopped. The Debian disk's too (review 2, finding 2): a Debian boot changes it, an installer
        must not."""
        found = {"os": self.host.script("sha256", vmid, OS_SLOT).strip(),
                 "target": self.host.script("sha256", vmid, TARGET["slot"], HEAD_BYTES).strip(),
                 "kept": self.host.script("sha256", vmid, KEPT["slot"]).strip()}
        if not all(validation.DIGEST.fullmatch(d) for d in found.values()):
            raise Failure(dv.EXIT_ERROR, f"no SHA-256 of the VM's disks: {found!r}")
        return found

    # Input, plan, installers.
    def planned(self, seen, name, ip, result):
        """The deployment input from the observation, a throw-away root password, the check-input and plan stages: the
        stage directory, the input's path and the official ISO."""
        stage_dir = bootstrap.private_dir(self.work / "install")
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        document = validation.vm_input(seen, name=name, target_serial=TARGET["serial"], address=f"{ip}/24",
                                       gateway=GATEWAY, dns=DNS, domain=DOMAIN, ssh_public_keys=[self.key],
                                       release=self.release, password_key=PASSWORD_KEY, device_id=1, last_updated=now,
                                       profile=VALIDATION_PROFILE)
        source = self.tools.source_iso(self.settings)
        path = stage_dir / "deployment-input.json"
        write_private(path, json.dumps(document, indent=1, sort_keys=True) + "\n")
        # A throw-away root password, in this process and the stages' environment only: never stored, never printed.
        # (os.urandom itself: the repository's tests directory holds a module that shadows the standard one.)
        self.password = base64.urlsafe_b64encode(os.urandom(24)).decode().rstrip("=")
        self.tools.stage(["check-input", "--settings", self.settings_path, "--input", path], self.password)
        self.tools.stage(["plan", "--settings", self.settings_path, "--input", path, "--workdir", stage_dir], self.password)
        plan = json.loads((stage_dir / "plan.json").read_text())
        result["plan_digest"] = plan["digest"]
        self.plan, self.document = plan, json.loads(path.read_text())
        return stage_dir, path, source

    def build(self, seen, name, ip, result):
        stage_dir, path, source = self.planned(seen, name, ip, result)
        plan = self.plan
        # The run authorizes its own plan: its target is a disposable VM, and the operator's approval of the run is the
        # Make target's PROXMOX_VALIDATION_APPROVED.
        self.tools.stage(["iso", "--settings", self.settings_path, "--input", path, "--workdir", stage_dir, "--source-iso", source,
                          "--authorized-digest", plan["digest"]], self.password)
        iso_path = stage_dir / f"{name}-installer.iso"
        self.isos["install"] = iso_path
        record = json.loads((stage_dir / "manifest.json").read_text())
        built = record.get("embedded_answer_verified") is True and record.get("plan_digest") == plan["digest"] and \
            iso_path.is_file() and record["artifact"]["sha256"] == artifacts.sha256_file(iso_path)
        self.verdict(result, "iso.built", validation.check(built, f"plan {plan['digest'][:16]}…, installer "
                                                                  f"{record['artifact']['sha256'][:16]}…, its embedded "
                                                                  "answer read back and compared"), stop=True)
        text = (stage_dir / "answer.toml").read_text()
        self.verdict(result, "answer.secrets", validation.answer_secrets_check(text, self.password), stop=True)
        checked = inputs.check(inputs.load(path), self.settings["deployment_profiles"], self.release)
        macs = [c["mac_permanent"] for c in seen["network"] if c.get("mac_permanent")]
        for case in validation.NEGATIVE_CASES:
            wrong = validation.negative_answer(text, case, own_macs=macs)
            made = validation.negative_plan(plan, wrong, case)
            self.isos[case] = self.tools.negative_iso(checked, made, wrong, bootstrap.private_dir(self.work / f"negative-{case}"),
                                                      source, self.settings)

    def boot_installer(self, case, name, vmid, up):
        path = self.isos[case]
        self.own(name, up)  # before the upload too (review 2, finding 9)
        self.uploaded = True
        self.host.script("put-iso", vmid, case, artifacts.sha256_file(path), path.stat().st_size, timeout=3600,
                         data_path=path)
        self.own(name, up)
        self.host.script("boot-image", vmid, up["lease"], f"local:iso/doku-validation-{vmid}-{case}.iso")

    def free_case(self, name, vmid, up, case):
        """One generated installer off `local` right after its run (review 2, finding 7): at most one is stored. Its
        file is named for the VM id, so only while the slot is still this run's."""
        self.own(name, up)
        out = self.host.script("free-iso", vmid, case)
        if out.strip().splitlines()[-1:] != ["done"]:
            raise Failure(dv.EXIT_ERROR, f"the {case} installer was not removed from local: {out[-200:]!r}")

    def screen(self, vmid, up, case, result):
        """What a negative run's installer shows, as PNG in the work directory, for a person to read (review 2,
        finding 1): a screen not taken fails its check."""
        evidence = result.setdefault("evidence", {})
        try:
            data = base64.b64decode(self.host.script("screen", vmid, up["lease"], timeout=120), validate=True)
            name = f"negative-{case}-screen.png"
            artifacts.write_private(self.work / name, ppm_to_png(data))
            evidence[case] = name
        except (dv.Failure, ValueError, binascii.Error) as error:
            evidence[case] = f"not taken: {error}"
        shot = evidence[case]
        if not shot.endswith(".png"):
            return validation.check(False, f"screen {shot}")
        # A screen of one colour shows no installer error (#1107 run 4: black, the VM had booted Debian from scsi0).
        if blank_ppm(data):
            return validation.check(False, f"{shot}: blank, one colour: no installer on the screen")
        return validation.check(True, shot)

    def compare(self, result, at, before, after, target=None):
        """The Debian disk and the kept disk as they were; the target's first 64 MiB as they were (target "unchanged")
        or written (target "written")."""
        self.verdict(result, f"{at}.os_unchanged", validation.unchanged_check(before["os"], after["os"], "the Debian disk"))
        self.verdict(result, f"{at}.excluded_unchanged",
                     validation.unchanged_check(before["kept"], after["kept"], "the kept disk"))
        what = "the target's first 64 MiB"
        if target == "unchanged":
            self.verdict(result, f"{at}.target_unchanged", validation.unchanged_check(before["target"], after["target"], what),
                         stop=True)
        elif target == "written":
            self.verdict(result, f"{at}.target_written", validation.changed_check(before["target"], after["target"], what),
                         stop=True)

    def negative(self, case, name, vmid, ip, up, before, result):
        """A wrong answer: the installer must stay on its error (no power-off within the bound), its screen taken for a
        person to read (and not blank), the Debian address silent during the whole wait (the VM runs the installer,
        not Debian), and the Debian disk, the target's first 64 MiB and the kept disk as they were (beyond the
        target's first 64 MiB nothing is compared). Its installer leaves `local` right after."""
        self.boot_installer(case, name, vmid, up)
        ends, stopped, answered = self.d.clock() + NEGATIVE_WAIT, False, None
        while self.d.clock() < ends and not stopped:
            self.d.sleep(10)
            stopped = self.d.proxmox.vm_status(dv.NODE, vmid).get("status") == "stopped"
            if answered is None and not stopped and self.installed.port_open(ip):
                answered = int(self.d.clock() - (ends - NEGATIVE_WAIT))
        self.verdict(result, f"negative.{case}.debian_silent",
                     validation.check(answered is None, f"{ip}:22 silent during the wait" if answered is None else
                                      f"{ip}:22 answered after about {answered} s: the VM booted Debian, not the installer"))
        if stopped:
            result.setdefault("evidence", {})[case] = "not taken: the VM had powered off"
            shot = validation.check(False, "screen not taken: the VM had powered off")
        else:
            shot = self.screen(vmid, up, case, result)
        self.verdict(result, f"negative.{case}.screen", shot)
        self.verdict(result, f"negative.{case}.no_power_off",
                     validation.check(not stopped, "powered off: the installer went on" if stopped else
                                      f"still on after {NEGATIVE_WAIT} s"))
        self.own(name, up)
        self.host.script("stop", vmid, up["lease"])
        self.free_case(name, vmid, up, case)
        self.compare(result, f"negative.{case}", before, self.digests(vmid), target="unchanged")

    # The installation and the installed system.
    def wait_port(self, ip, what):
        ends = self.d.clock() + BOOT_WAIT
        while not self.installed.port_open(ip):
            if self.d.clock() > ends:
                raise Failure(dv.EXIT_VERIFY, f"{what}: {ip} answers no SSH connection after {BOOT_WAIT} s")
            self.d.sleep(5)

    def retried(self, ask, what):
        """A command repeated until the system answers it (it may still be starting), for BOOT_WAIT at most."""
        ends = self.d.clock() + BOOT_WAIT
        while True:
            code, out, err = ask()
            if code == 0:
                return out
            if self.d.clock() > ends:
                raise Failure(dv.EXIT_VERIFY, f"{what}: no answer after {BOOT_WAIT} s (exit {code}): {err.strip()[-200:]}")
            self.d.sleep(10)

    def first_boot(self, name, vmid, ip, up):
        """The installed system's first boot: the key it shows on the network; the ACPI power button once its
        first-boot script had the time to run."""
        self.own(name, up)
        self.host.script("boot-disk", vmid, up["lease"], TARGET["slot"])
        self.wait_port(ip, "the installed system's first boot")
        key = ""
        for _ in range(6):
            key = self.installed.keyscan(ip)
            if key:
                break
            self.d.sleep(10)
        self.d.sleep(FIRST_BOOT_SETTLE)
        self.own(name, up)
        self.host.script("powerdown", vmid, up["lease"])
        self.wait_stopped(vmid, SHUTDOWN_WAIT, "the installed system's shutdown")
        return key

    def read_installed(self, name, vmid, ip, up, result):
        """Debian again from the first disk: it still boots as itself, its state judged; the installed system read with
        it off."""
        self.own(name, up)
        self.host.script("boot-disk", vmid, up["lease"], OS_SLOT)
        out = self.retried(lambda: self.guest.root(ip, "hostname; systemctl is-system-running --wait || true", timeout=600),
                           "the Debian system after the installation")
        lines = out.splitlines() + ["", ""]
        self.verdict(result, "debian.boots_clean", validation.boots_clean_check(lines[0], name, lines[1]))
        code, out, err = self.guest.root(ip, validation.READ_INSTALLED, by_id(TARGET), timeout=900)
        found = validation.installed_of(out)
        write_private(self.work / "installed-offline.txt", out)
        if code != 0 or found is None:
            raise Failure(dv.EXIT_VERIFY, f"the installed system was not read from its disk (exit {code}): "
                                          f"{err.strip()[-300:]}")
        self.power_off(ip)
        self.wait_stopped(vmid, STOP_WAIT, "the Debian system's power-off")
        return found

    def over_ssh(self, name, vmid, ip, up, pinned, offline, result):
        """The installed system's second boot, its checks as root over SSH with the pinned key; then its power-off."""
        self.own(name, up)
        self.host.script("boot-disk", vmid, up["lease"], TARGET["slot"])
        self.wait_port(ip, "the installed system's second boot")
        state = self.retried(lambda: self.installed.root(ip, "systemctl is-system-running --wait || true", timeout=600),
                             "the installed system over SSH")
        commands = {**installation.VERIFY_COMMANDS, "keys": validation.private_key_scan_command()}
        seen = {"state": state.strip()}
        for key, command in commands.items():
            seen[key] = self.installed.root(ip, command, timeout=1800)[1]
        # The password on standard input, one line: grep reads it as its one pattern.
        seen["passwords"] = self.installed.root(ip, validation.password_scan_command(), data=self.password.encode() + b"\n",
                                                timeout=1800)[1]
        write_private(self.work / "installed-ssh.json", json.dumps(seen, indent=1) + "\n")
        # The post-installation checks are the package's (#1152): the same ones, by name, that its result carries.
        checks = installation.verification(self.document, seen, pinned)
        for check_name, found in checks.items():
            self.verdict(result, check_name, found)
        self.verdict(result, "installed.first_boot_once", validation.once_check(offline["report"].get("done"), seen["done"]))
        self.ssh_seen = seen
        self.installed.root(ip, "systemctl poweroff", timeout=60)  # the connection may drop: the VM's state decides
        self.wait_stopped(vmid, SHUTDOWN_WAIT, "the installed system's power-off")

    def install(self, name, vmid, ip, up, before, result):
        self.boot_installer("install", name, vmid, up)
        started = self.d.clock()
        try:
            self.wait_installed(vmid, ip, started)
        except Failure as failure:
            self.verdict(result, "install.powered_off", validation.check(False, str(failure)))
            raise
        seconds = int(self.d.clock() - started)
        result["install_seconds"] = seconds
        self.verdict(result, "install.powered_off", validation.check(True, f"powered off after about {seconds} s"))
        self.verdict(result, "negative.bound_covers_install", validation.bound_check(seconds, NEGATIVE_WAIT))
        self.own(name, up)
        self.host.script("detach", vmid, up["lease"])
        self.free_case(name, vmid, up, "install")
        # The Debian disk compared here for the last time: Debian boots next.
        self.compare(result, "install", before, self.digests(vmid), target="written")
        network_key = self.first_boot(name, vmid, ip, up)
        offline = self.read_installed(name, vmid, ip, up, result)
        self.verdict(result, "installed.host_key_pinned", validation.host_key_check(network_key, offline["keys"]), stop=True)
        self.verdict(result, "installed.login_screen", validation.login_screen_check(offline["report"].get("issue"),
                                                                                     network_key))
        self.installed.pin(ip, network_key)
        self.over_ssh(name, vmid, ip, up, network_key, offline, result)
        self.verdict(result, "excluded.unchanged_at_end",
                     validation.unchanged_check(before["kept"], self.digests(vmid)["kept"], "the kept disk"))
        self.installation_result(result)

    def installation_result(self, result):
        """The doku.installation-result/1 of this installation, from the package's producer (which checks it against the
        schema), written after the last check (review 1, finding 1): every check of the installation, the verification's
        over SSH among them, so a failed installation is never a passed result."""
        checks = {n: c for n, c in result["checks"].items() if n.startswith(INSTALLATION_CHECKS)}
        made = installation.build(self.plan, self.document, self.ssh_seen, checks)
        write_private(self.work / "installation-result.json", json.dumps(made, indent=1, sort_keys=True) + "\n")
        result["installation_result"] = {"status": made["status"], "file": "installation-result.json"}

    def body(self, result, name, vmid, ip, up):
        self.installed.known_hosts = self.work / "installed_known_hosts"
        self.prepare(ip)
        seen = self.observe(ip)
        self.power_off(ip)
        self.wait_stopped(vmid, STOP_WAIT, "the Debian system's power-off")
        before = self.digests(vmid)
        result["disks_before"] = {"os": before["os"], "target_first_64_mib": before["target"], "kept": before["kept"]}
        # The brief's target is empty (review 2, finding 8): anything on it would need an approval in the input.
        self.verdict(result, "target.blank_before", validation.blank_check(before["target"], HEAD_BYTES), stop=True)
        self.build(seen, name, ip, result)
        for case in validation.NEGATIVE_CASES:
            self.negative(case, name, vmid, ip, up, before, result)
        self.install(name, vmid, ip, up, before, result)

    # Every end: the generated installers off `local` (the VM's CD-ROM is already removed by the stop script) and out
    # of the work directory, with the answers holding the password's hash; the password itself forgotten.
    def free_local(self):
        """The work directory's installers and answers, and what an interrupted assistant left (review 2, finding 6):
        its container removed first (named for its run-* directory), then the directory. What could not be removed is
        listed in self.local_left. Each item is tried even when another fails."""
        left = []
        for directory in self.local_directories():
            for box in sorted(directory.glob("run-*")):
                try:
                    self.tools.stop_container(artifacts.container_name(box))
                except (OSError, subprocess.SubprocessError) as error:
                    left.append(f"{box}: its container ({error})")
                shutil.rmtree(box, ignore_errors=True)
                if box.exists():
                    left.append(str(box))
            for leftover in [*directory.glob("*.iso"), *directory.glob("*.img"), directory / "answer.toml",
                             directory / "embedded-answer.txt"]:
                try:
                    leftover.unlink(missing_ok=True)
                except OSError as error:
                    left.append(f"{leftover} ({error.strerror})")
            release = directory / "release"  # the single stick's release: no secret, but 1.7 GiB per run
            shutil.rmtree(release, ignore_errors=True)
            if release.exists():
                left.append(str(release))
        self.password = None
        self.local_left = left
        return left

    def local_directories(self):
        return [self.work / "install"] + [self.work / f"negative-{c}" for c in validation.NEGATIVE_CASES]

    def free_generated(self):
        """Called right after an ownership check only: the files it removes on the host are named for this VM."""
        self.free_local()
        if not self.uploaded or self.vmid is None:
            self.generated = "none uploaded"
            return self.generated
        try:
            out = self.host.script("free-iso", self.vmid)
            self.generated = "removed" if out.strip().splitlines()[-1:] == ["done"] else f"unexpected answer: {out[-200:]!r}"
        except dv.Failure as error:
            self.generated = f"not removed: {error}"
        return self.generated

    def host_made(self):
        """Whether the run put something on the host that its teardown removes (review of comment 5378, finding 2)."""
        return self.uploaded

    def free_owned(self):
        """The generated installers off the host only while the slot is still this run's: once another lease holds
        it, files named for its VM id may be that run's."""
        try:
            self.own(self.name, self.up)
        except (dv.Failure, *dv.TOOL_ERRORS) as error:
            self.free_local()
            self.generated = f"not removed: {error}" if self.host_made() else "none uploaded"
            return self.generated
        return self.free_generated()

    def guarded(self, free):
        """kept(), state() and before_down() run in the teardown and in its handlers: a second Ctrl-C, a SIGTERM or an
        error there is recorded, never lost, so the leftovers and the result are always written (review 2, finding 5)."""
        try:
            return free()
        except (Exception, KeyboardInterrupt) as error:
            self.generated = f"not removed: {type(error).__name__}: {error}"
            self.password = None
            try:  # interrupted before the work directory was cleaned (in the ownership check): cleaned now
                self.free_local()
            except (Exception, KeyboardInterrupt) as again:
                self.local_left = self.local_left + [f"the work directory was not cleaned: {type(again).__name__}"]
            return self.generated

    def record(self, result):
        result["assumptions"] = validation.assumptions(result["checks"])

    def work_state(self):
        return "clean" if not self.local_left else "left: " + "; ".join(self.local_left)

    def kept(self):
        generated = self.guarded(self.free_owned)
        kept = {"generated": generated, "work_directory": self.work_state()}
        if self.uploaded:  # the kept VM was not stopped, so its CD-ROM may still name an installer removed here
            kept["cdrom"] = (f"sata0 may still name a removed installer: on pve-lab, qm set {self.vmid} --delete sata0 "
                             "before the VM is started again")
        return kept

    def state(self):
        generated = self.guarded(self.free_owned)
        return {"generated": generated, "work_directory": self.work_state()}

    def before_down(self, outcome):
        outcome["generated"] = self.guarded(self.free_generated)
        outcome["work_directory"] = self.work_state()

    def after_down(self, code, outcome):
        return outcome.get("generated") in ("removed", "none uploaded") and not self.local_left

    def left(self, teardown):
        generated = teardown.get("generated", self.generated)
        parts = [f"generated installers: {generated}" if generated in ("removed", "none uploaded") else
                 f"generated installers: {generated}; on pve-lab, remove local:iso/doku-validation-{self.vmid}-<case>.iso "
                 f"(cases {', '.join(CASES)}) with pvesm free"]
        if self.local_left:
            parts.append("work directory: " + "; ".join(self.local_left) + " (remove by hand)")
        if teardown.get("status") == "kept" and teardown.get("cdrom"):
            parts.append(teardown["cdrom"])
        return "; ".join(parts)

    def report(self, result):
        """The validation's report, then the installation result's lines, read back from its file by its consumer
        (installation_result.summary, which reads it as doku.installation-result/1 first)."""
        text = validation.report(result)
        if result.get("installation_result"):
            written = json.loads((self.work / result["installation_result"]["file"]).read_text())
            text += "\n" + "\n".join(installation.summary(written)) + "\n"
        return text


STICK_FOUND = "found proxmox ISO image inside initrd image"  # Proxmox's init, the ISO in the initial RAM disk
STICK_NOT_FOUND = "no device with valid ISO found"  # Proxmox's init, no medium found
# The workstation's space for a single-stick run (run 2 of #1236), checked before the lease: the release is the official
# ISO prepared with --pxe (run 2: 1.8 GiB from the 1.6 GiB ISO) and its loaders; a stick is sized by stick.layout from
# the release and the live image (sparse, so its real content is less); an image not yet in the cache is counted at
# its estimate; the margin stays free for every other session on the machine.
GIB = 1024 ** 3
RELEASE_EXTRA = GIB // 2
ISO_ESTIMATE = 2 * GIB
LIVE_ESTIMATE = 4 * GIB
SPACE_MARGIN = 4 * GIB
STICK_ISO_WAIT = 900  # seconds for the installer's init to say whether it found its ISO (1.7 GiB read over USB first)
LIVE_BOOT_WAIT = 600  # seconds for the default boot to reach the live system's prompt
NEVER = re.compile(r"(?!)")
# The console lines a report quotes (the lead: "which message texts were actually seen"); never a line naming a password
# or holding a crypt hash.
STICK_TEXTS = re.compile(r"proxmox|answer|\biso\b|installer|command line|doku:", re.I)
SECRET_LINE = re.compile(r"password|\$[0-9a-z]{1,2}\$", re.I)


def secret(line, password=None):
    return bool(SECRET_LINE.search(line) or (password and password in line))


def without_secrets(text, password=None):
    """The text without its lines that name a password or hold a crypt hash."""
    return "\n".join(line for line in text.split("\n") if not secret(line, password))


def seen_lines(text, password=None, limit=40):
    out = []
    for line in text.split("\n"):
        line = observed.printable(line.strip())[:200]
        if not line or not STICK_TEXTS.search(line) or secret(line, password):
            continue
        if line not in out:
            out.append(line)
    return out[:limit]


def holds(path, needle, chunk=1 << 24):
    """Whether a file holds the bytes `needle` anywhere (read in chunks, overlapping by the needle's length)."""
    tail = b""
    with open(path, "rb") as stream:
        while block := stream.read(chunk):
            if needle in tail + block:
                return True
            tail = block[-len(needle):]
    return False


class SingleStick(Installation):
    """The single stick proven on a `single-stick` VM (#1236 increment 1; the lead's comments 5150 and 5167): the stick
    image as a USB disk, the controls (a) to (d) on one VM.
      (a) no-newc: the installer entry without the ISO in its initial RAM disk: its init must say it found no medium
          ("no device with valid ISO found"); nothing written.
      (b) no-answer: the ISO in the initial RAM disk ("found proxmox ISO image inside initrd image", experiment 1), an
          empty answer partition: the installer stays on its error for NEGATIVE_WAIT; nothing written.
      (c) install: the CLI's stick with the plan's answer and its one-time flag: experiment 1's line, then experiment 2
          (the answer from the stick's partition, the installation powers off), then the installation run's checks.
      (d) the same stick again, its flag cleared by its own first boot: the live system's prompt, no installer, and
          the installed disk, the Debian disk and the kept disk as they were.
    Each stick image is made just before its control, goes onto `local`, and leaves `local` and the work directory
    after its control (the install stick after d), so the workstation holds the release and one image at most (run 2
    of #1236: three images at once filled its disk); the stick's `args` leave the VM at every stop; the leftovers are
    read after the destroy. The run is refused before its lease when the workstation lacks the space (before_up)."""
    MACHINE = STICK_MACHINE

    def record(self, result):
        result["assumptions"] = validation.assumptions(result["checks"], single_stick=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.sticks = {}  # case -> the stick image in the work directory, while it exists
        self.made = None  # what the sticks are made from: the stage directory, the input, the release, the live image
        self.stick_uploaded = False
        self.leftovers_seen = "not read"
        self.result = None
        self.stream = self.console = None

    def initial(self):
        return {"action": STICK_MACHINE, "release": self.release, "negative_wait": NEGATIVE_WAIT, "checks": {},
                "console_seen": {}}

    def local_directories(self):
        return [self.work / "install"] + [self.work / f"stick-{c}" for c in STICK_CASES if c != "install"]

    # The sticks.
    def build(self, seen, name, ip, result):
        """The plan and the release (the release stage checks its image); the sticks are made later, one per control."""
        stage_dir, path, source = self.planned(seen, name, ip, result)
        live = self.tools.live_iso(self.settings)
        self.tools.stage(["release", "--settings", self.settings_path, "--workdir", stage_dir, "--source-iso", source],
                         self.password)
        self.made = {"stage_dir": stage_dir, "input": path, "release": stage_dir / "release", "live": live, "name": name}

    def make_stick(self, case, result):
        """The case's stick image, made now: the CLI's stick with the plan's answer (checked before it is uploaded), or
        a control's stick without an answer."""
        made, name = self.made, self.made["name"]
        if case != "install":
            self.sticks[case] = self.tools.negative_stick(self.settings, made["release"], made["live"],
                                                          bootstrap.private_dir(self.work / f"stick-{case}"),
                                                          f"{name}-stick-{case}", case != "no-newc")
            return
        stage_dir = made["stage_dir"]
        # The run authorizes its own plan, as the installation run does (a disposable target, PROXMOX_VALIDATION_APPROVED).
        self.tools.stage(["stick", "--settings", self.settings_path, "--input", made["input"], "--workdir", stage_dir,
                          "--release", made["release"], "--live-iso", made["live"], "--serial-console",
                          "--authorized-digest", self.plan["digest"]], self.password)
        image = stage_dir / f"{name}-stick.img"
        self.sticks["install"] = image
        record = json.loads((stage_dir / f"{name}-stick.json").read_text())
        built = (image.is_file() and record.get("plan_digest") == self.plan["digest"] and record.get("armed") is True
                 and record.get("newc") is True and record.get("serial_console") is True
                 and record.get("answer_sha256") == self.plan["digests"]["answer"]
                 and record["image"]["sha256"] == artifacts.sha256_file(image))
        loaders = record.get("loaders") or {}
        result["stick"] = {"bytes": record["image"]["bytes"], "sha256": record["image"]["sha256"],
                           "partitions": record.get("partitions"), "shim": loaders.get("shim"), "grub": loaders.get("grub")}
        self.verdict(result, "stick.built", validation.check(built, f"plan {self.plan['digest'][:16]}…, stick "
                                                                    f"{record['image']['sha256'][:16]}…, "
                                                                    f"{record['image']['bytes']} bytes, armed"), stop=True)
        plain = holds(image, self.password.encode())
        self.verdict(result, "stick.no_plain_password",
                     validation.check(not plain, "the root password is in the stick image" if plain else
                                      "the root password is nowhere in the stick image"), stop=True)

    def drop_stick(self, case):
        """The case's image out of the work directory once `local` no longer holds it (its manifest stays)."""
        path = self.sticks.pop(case, None)
        if path is not None:
            path.unlink(missing_ok=True)

    def put_stick(self, case, name, vmid, up):
        self.make_stick(case, self.result)
        path = self.sticks[case]
        self.own(name, up)
        self.stick_uploaded = True
        self.host.script("put-stick", vmid, case, artifacts.sha256_file(path), path.stat().st_size, timeout=3600,
                         data_path=path)

    def boot_stick(self, case, name, vmid, up):
        self.own(name, up)
        self.host.script("boot-stick", vmid, up["lease"], case)
        stream = self.host.console(vmid)
        return stream, live_route.Console(stream.read, stream.write, clock=self.d.clock, sleep=self.d.sleep)

    def free_stick(self, name, vmid, up, case):
        self.own(name, up)
        out = self.host.script("free-stick", vmid, case)
        if out.strip().splitlines()[-1:] != ["done"]:
            raise Failure(dv.EXIT_ERROR, f"the {case} stick was not removed from local: {out[-200:]!r}")

    def drain(self, console, seconds, until=NEVER):
        """The console read for `seconds` at most; True when `until` showed. A closed console (the VM stopped) waits."""
        started = self.d.clock()
        try:
            console.expect([until], seconds)
            return True
        except bootstrap.Refused:
            if self.d.clock() - started < 1:
                self.d.sleep(5)
            return False

    def watch(self, console, vmid, ip, seconds, until=None):
        """Until `until` shows or `seconds` pass: whether it showed, whether the VM stopped, whether the Debian address
        answered."""
        ends, shown, stopped, answered = self.d.clock() + seconds, False, False, False
        while self.d.clock() < ends and not shown:
            shown = self.drain(console, min(10, max(1, ends - self.d.clock())), until or NEVER) and until is not None
            stopped = self.d.proxmox.vm_status(dv.NODE, vmid).get("status") == "stopped"
            answered = answered or (not stopped and self.installed.port_open(ip))
            if stopped:
                break
        return shown, stopped, answered

    def keep_console(self, case, console, result):
        """The console kept as evidence without a line that names a password or holds a crypt hash (as the report's
        lines); the unfiltered text is returned for the checks only."""
        text = console.transcript
        write_private(self.work / f"console-stick-{case}.txt", without_secrets(text, self.password))
        result["console_seen"][case] = seen_lines(text, self.password)
        return text

    def stick_negative(self, case, name, vmid, ip, up, before, result):
        """Control (a) or (b): its stick, its console, its screen; the VM's three disks as they were."""
        self.put_stick(case, name, vmid, up)
        stream, console = self.boot_stick(case, name, vmid, up)
        try:
            if case == "no-newc":
                _, stopped, answered = self.watch(console, vmid, ip, STICK_ISO_WAIT, until=re.compile(re.escape(STICK_NOT_FOUND)))
            else:
                _, stopped, answered = self.watch(console, vmid, ip, NEGATIVE_WAIT)
        finally:
            stream.close()
        text = self.keep_console(case, console, result)
        at = f"stick.{case}"
        if case == "no-newc":
            self.verdict(result, f"{at}.iso_not_found", validation.check(
                STICK_NOT_FOUND in text and STICK_FOUND not in text,
                f"the console showed {STICK_NOT_FOUND!r}" if STICK_NOT_FOUND in text else
                f"the console did not show {STICK_NOT_FOUND!r} within {STICK_ISO_WAIT} s"))
        else:
            self.verdict(result, f"{at}.iso_found", validation.check(
                STICK_FOUND in text, f"the console {'showed' if STICK_FOUND in text else 'did not show'} {STICK_FOUND!r}"))
            self.verdict(result, f"{at}.no_power_off", validation.check(
                not stopped, "powered off: the installer went on" if stopped else f"still on after {NEGATIVE_WAIT} s"))
        self.verdict(result, f"{at}.debian_silent", validation.check(
            not answered, f"{ip}:22 silent" if not answered else f"{ip}:22 answered: a system booted from a disk"))
        if not stopped:
            shot = self.screen(vmid, up, f"stick-{case}", result)
            if case == "no-answer":
                self.verdict(result, f"{at}.screen", shot)
        self.own(name, up)
        self.host.script("stop", vmid, up["lease"])
        self.free_stick(name, vmid, up, case)
        self.drop_stick(case)
        self.compare(result, at, before, self.digests(vmid), target="unchanged")

    # Control (c): Installation.install with the stick as its medium.
    def boot_installer(self, case, name, vmid, up):
        self.put_stick(case, name, vmid, up)
        self.stream, self.console = self.boot_stick(case, name, vmid, up)

    def wait_installed(self, vmid, ip, started):
        """Installation.wait_installed, reading the console meanwhile; experiment 1's line judged at its end."""
        try:
            ends = started + INSTALL_WAIT
            while self.d.proxmox.vm_status(dv.NODE, vmid).get("status") != "stopped":
                if self.installed.port_open(ip):
                    raise Failure(dv.EXIT_VERIFY, f"the installation: {ip}:22 answered after about "
                                                  f"{int(self.d.clock() - started)} s: the VM booted a disk, not the stick")
                if self.d.clock() > ends:
                    raise Failure(dv.EXIT_VERIFY, f"the installation: VM {vmid} still running after {INSTALL_WAIT} s")
                self.drain(self.console, 5)
        finally:
            self.stream.close()
            text = self.keep_console("install", self.console, self.result)
            self.verdict(self.result, "stick.install.iso_found", validation.check(
                STICK_FOUND in text, f"the console {'showed' if STICK_FOUND in text else 'did not show'} {STICK_FOUND!r}"))

    def free_case(self, name, vmid, up, case):
        """The install stick stays on `local` for the default boot (d), which removes it."""

    # Control (d).
    def default_boot(self, name, vmid, ip, up, result):
        before = self.digests(vmid)
        stream, console = self.boot_stick("install", name, vmid, up)
        reached = True
        try:
            live_route.first_prompt(console, LIVE_BOOT_WAIT)
        except bootstrap.Refused:
            reached = False  # its text may quote the console: the detail is fixed, the console is in its file
        finally:
            stream.close()
        text = self.keep_console("default", console, result)
        self.verdict(result, "stick.default.live_reached", validation.check(
            reached, "the live system's prompt" if reached else
            f"no live system's prompt within {LIVE_BOOT_WAIT} s (console-stick-default.txt)"))
        installer = [t for t in (STICK_FOUND, STICK_NOT_FOUND, "proxmox-start-auto-installer") if t in text]
        self.verdict(result, "stick.default.no_installer", validation.check(
            not installer, "no line of the installer" if not installer else f"the installer started: {installer}"))
        self.own(name, up)
        self.host.script("stop", vmid, up["lease"])
        self.free_stick(name, vmid, up, "install")
        self.drop_stick("install")
        self.compare(result, "stick.default", before, self.digests(vmid), target="unchanged")

    def body(self, result, name, vmid, ip, up):
        self.result = result
        self.installed.known_hosts = self.work / "installed_known_hosts"
        self.prepare(ip)
        seen = self.observe(ip)
        self.power_off(ip)
        self.wait_stopped(vmid, STOP_WAIT, "the Debian system's power-off")
        before = self.digests(vmid)
        result["disks_before"] = {"os": before["os"], "target_first_64_mib": before["target"], "kept": before["kept"]}
        self.verdict(result, "target.blank_before", validation.blank_check(before["target"], HEAD_BYTES), stop=True)
        self.build(seen, name, ip, result)
        for case in ("no-newc", "no-answer"):
            self.stick_negative(case, name, vmid, ip, up, before, result)
        self.install(name, vmid, ip, up, before, result)
        self.default_boot(name, vmid, ip, up, result)

    # Every end: the stick's args off the VM, its images off `local` and out of the work directory; the leftovers read.
    def free_generated(self):
        """Called right after an ownership check only: the args and files it removes on the host are this VM's."""
        self.free_local()
        if not self.host_made() or self.vmid is None:
            self.generated = "none uploaded"
            return self.generated
        # Each removal is tried even when the other fails (security review, finding 1): an image whose args could not
        # be removed (a read-back that differed, an SSH error) still leaves `local`. The args also go when only NVMe
        # images were made (review of comment 5378, finding 3).
        errors = []
        try:
            self.host.script("unstick", self.vmid, self.up["lease"])
        except dv.Failure as error:
            errors.append(f"args: {error}")
        if self.stick_uploaded:
            try:
                out = self.host.script("free-stick", self.vmid)
                if out.strip().splitlines()[-1:] != ["done"]:
                    errors.append(f"images: unexpected answer {out[-200:]!r}")
            except dv.Failure as error:
                errors.append(f"images: {error}")
        self.generated = "removed" if not errors else "not removed: " + "; ".join(errors)
        return self.generated

    def space_needed(self):
        """What the run writes to the work directory's file system at its peak (the release and one stick), the pinned
        images still to fetch on the same file system, and the margin left for every other session on the machine."""
        sizes = self.tools.cached_bytes(self.settings)
        release = (sizes["iso"] or ISO_ESTIMATE) + RELEASE_EXTRA
        stick = sticks.layout(release, sizes["live"] or LIVE_ESTIMATE)[1]
        fetched = sum(estimate for key, estimate in (("iso", ISO_ESTIMATE), ("live", LIVE_ESTIMATE)) if sizes[key] is None)
        return {"release": release, "stick": stick, "fetch": fetched, "margin": SPACE_MARGIN,
                "total": release + stick + fetched + SPACE_MARGIN}

    def before_up(self):
        """Refused before anything is leased when the workstation lacks the space for the release and one stick plus the
        margin (run 2 of #1236); and unless pve-lab holds no stick leftovers (security review, finding 4): a killed run
        leaves its args and images, and this run would otherwise find them only after its own destroy."""
        need, free = self.space_needed(), self.tools.free_bytes(self.work)
        if free < need["total"]:
            gib = lambda n: f"{n / GIB:.1f} GiB"  # noqa: E731
            fetch = f", the images to fetch {gib(need['fetch'])}" if need["fetch"] else ""
            raise Failure(dv.EXIT_GUARD, f"the workstation has {gib(free)} free where the run works; it needs "
                                         f"{gib(need['total'])} (the release {gib(need['release'])}, one stick "
                                         f"{gib(need['stick'])}{fetch}, {gib(need['margin'])} left free for the other "
                                         "sessions): refused before anything is leased")
        seen = self.read_leftovers()
        if seen != "none":
            raise Failure(dv.EXIT_GUARD, f"pve-lab holds stick leftovers ({seen}); remove them first: qm set <vmid> "
                                         "--delete args, pvesm free local:iso/doku-validation-<vmid>-stick-<case>.img "
                                         "(and -nvme-<n>.img)")

    def host_made(self):
        return super().host_made() or self.stick_uploaded

    def state(self):
        """A teardown that stopped at the ownership check reads the leftovers again (review of comment 5378, finding
        2): what before_up read says nothing of what this run put there."""
        state = super().state()
        try:  # as guarded(): a second Ctrl-C or SIGTERM here is recorded, never lost (round 2, finding 4)
            state["stick_leftovers"] = self.read_leftovers()
        except (Exception, KeyboardInterrupt) as error:
            self.leftovers_seen = state["stick_leftovers"] = (
                "not read: interrupted" if isinstance(error, KeyboardInterrupt) else f"not read: {type(error).__name__}: {error}")
        return state

    def read_leftovers(self):
        try:
            out = self.host.script("stick-leftovers").strip().splitlines()
            self.leftovers_seen = "none" if out == ["none"] else "; ".join(out) or "no answer"
        except dv.Failure as error:
            self.leftovers_seen = f"not read: {error}"
        return self.leftovers_seen

    def kept(self):
        generated = self.guarded(self.free_owned)
        kept = {"generated": generated, "work_directory": self.work_state(), "stick_leftovers": self.read_leftovers()}
        if self.stick_uploaded:
            kept["stick"] = (f"the kept VM still runs with the stick attached: its args are removed as a pending change "
                             f"and its image deleted; on pve-lab, qm stop {self.vmid} before it is started again")
        return kept

    def after_down(self, code, outcome):
        clean = super().after_down(code, outcome)
        outcome["stick_leftovers"] = self.read_leftovers()
        return clean and outcome["stick_leftovers"] == "none"

    def left(self, teardown):
        generated = teardown.get("generated", self.generated)
        parts = [f"stick images: {generated}" if generated in ("removed", "none uploaded") else
                 f"stick images: {generated}; on pve-lab, qm set {self.vmid} --delete args and pvesm free "
                 f"local:iso/doku-validation-{self.vmid}-stick-<case>.img (cases {', '.join(STICK_CASES + MEDIA_CASES)})"]
        seen = teardown.get("stick_leftovers", self.leftovers_seen)
        if seen != "none":
            parts.append(f"leftovers on pve-lab: {seen}")
        if self.local_left:
            parts.append("work directory: " + "; ".join(self.local_left) + " (remove by hand)")
        if teardown.get("status") == "kept" and teardown.get("stick"):
            parts.append(teardown["stick"])
        return "; ".join(parts)

    def report(self, result):
        """The installation run's report, then the stick: its size and loaders, and the console lines each control
        showed (the lead: which message texts were actually seen)."""
        text = super().report(result)
        stick = result.get("stick") or {}
        lines = ["", "**The single stick**", ""]
        if stick:
            lines.append(f"- image: {stick['bytes']} bytes, sha256 {str(stick['sha256'])[:16]}…; shim "
                         f"{(stick.get('shim') or {}).get('version')}, GRUB {(stick.get('grub') or {}).get('version')}")
        for case in (*STICK_CASES, "default"):
            seen = (result.get("console_seen") or {}).get(case)
            if seen is not None:
                lines.append(f"- {case}: " + ("; ".join(f"`{line}`" for line in seen) if seen else "no line of interest"))
        return text + "\n".join(lines) + "\n"


# ── The storage-protection runs (#1236 increment 2; the cases of comment 5317, the lead's decisions of comment 5322) ─

PROTECT_MACHINE = NVME_MACHINE
PROTECT_BYTES = {"scsi1": 32 * GIB, "scsi2": 32 * GIB, "scsi3": 4 * GIB, "scsi4": 4 * GIB,
                 "nvme1": NVME_SLOTS[1], "nvme2": NVME_SLOTS[2]}
MIRROR, NVME, EXT4 = validation.MIRROR_PROFILE, validation.NVME_PROFILE, VALIDATION_PROFILE
# Each case: its profile, its targets, the foreign metadata on disks that are no target (slot: ext4, a pool's name, or
# `pve`, a former Proxmox VE's volume group), and what must happen: refused at the input stage (the signature named),
# or installed with every other disk as it was. `full`: the kept disk's listing in full in the report (decision 5).
PROTECT_CASES = {
    "rpool": {"profile": MIRROR, "targets": ("scsi1", "scsi2"), "foreign": {"scsi3": "rpool"},
              "refused": "an excluded disk holds zfs_member", "pool": ("rpool", "scsi3")},
    "other-pool": {"profile": MIRROR, "targets": ("scsi1", "scsi2"), "foreign": {"scsi3": "dokuforeign"},
                   "refused": "an excluded disk holds zfs_member", "pool": ("dokuforeign", "scsi3")},
    "pve-beside-ext4": {"profile": EXT4, "targets": ("scsi1",), "foreign": {"scsi3": "pve"},
                        "refused": "an excluded disk holds lvm2_member", "group": ("pve", "scsi3")},
    "mirror": {"profile": MIRROR, "targets": ("scsi1", "scsi2"), "foreign": {"scsi3": "ext4"}},
    "rpool-beside-ext4": {"profile": EXT4, "targets": ("scsi1",), "foreign": {"scsi3": "rpool", "scsi4": "ext4"},
                          "full": "scsi3", "pool": ("rpool", "scsi3")},
    "pve-beside-zfs": {"profile": MIRROR, "targets": ("scsi1", "scsi2"), "foreign": {"scsi3": "pve", "scsi4": "ext4"},
                       "full": "scsi3", "group": ("pve", "scsi3")},
    "nvme": {"profile": NVME, "targets": ("nvme1",), "foreign": {"nvme2": "ext4", "scsi3": "ext4"}},
    "order": {"profile": NVME, "targets": ("nvme1",), "foreign": {"nvme2": "ext4", "scsi3": "ext4"}, "reversed": True},
    # Two disks sharing the value a filter names: a mirror, whose second target is named by ID_SERIAL_SHORT (a single
    # target is named by ID_SERIAL, which an NVMe device cannot share with a SCSI one: QEMU puts its model first), and
    # slot 2 reporting that value as its serial (the host's twin combination).
    "ambiguous": {"profile": MIRROR, "targets": ("scsi1", "scsi2"), "foreign": {}, "twin": True,
                  "refused": "is also the ID_SERIAL_SHORT of disks"},
}
# One VM at a time (decision 4), each group on its own lease; a group shares a VM only where no case is weakened: the
# refusals write nothing, the order case gets blank NVMe images again. Each installed case otherwise has its own VM
# and so blank targets.
PROTECT_GROUPS = {"refusals": ("rpool", "other-pool", "pve-beside-ext4"), "mirror": ("mirror",),
                  "rpool-beside-ext4": ("rpool-beside-ext4",), "pve-beside-zfs": ("pve-beside-zfs",),
                  "nvme": ("nvme", "order", "ambiguous")}


def serial_of(slot):
    return f"DOKUSYN-NVME-{slot[-1]}" if slot.startswith("nvme") else f"0QEMU_QEMU_HARDDISK_{'drive-' + slot}"


class StorageProtection(SingleStick):
    """The storage-protection cases on a `storage-protection` VM, one group of cases per run and lease: the foreign
    metadata prepared from the VM's Debian system, the real observation, the input; a case the input stage must refuse
    stops there (nothing made, nothing booted); an installed case runs the stick's installation on its blank targets
    and compares every other disk, whole (the 4 GiB ones, the Debian disk) or its first 64 MiB (a larger disk that is
    no target), and the metadata listing of every disk before and after. The NVMe disks exist only in the nvme group."""
    MACHINE = PROTECT_MACHINE

    def __init__(self, *args, group, **kwargs):
        super().__init__(*args, **kwargs)
        if group not in PROTECT_GROUPS:
            raise Failure(dv.EXIT_GUARD, f"--group: one of {', '.join(PROTECT_GROUPS)}")
        self.group, self.cases = group, PROTECT_GROUPS[group]
        self.nvme = any(s.startswith("nvme") for c in self.cases for s in PROTECT_CASES[c]["targets"])
        # ZFS tools where a pool is made, or listed after a mirror's installation.
        self.zfs = any(set(PROTECT_CASES[c]["foreign"].values()) & {"rpool", "dokuforeign"} or
                       (PROTECT_CASES[c]["profile"] == MIRROR and "refused" not in PROTECT_CASES[c]) for c in self.cases)
        self.slots = [s for s in PROTECT_BYTES if self.nvme or not s.startswith("nvme")]
        self.nvme_made, self.nvme_state, self.stick_state = False, None, None
        self.zfs_built = False  # the tools built ZFS: from then on each boot of the Debian system must load it
        self.protection_path = None
        self.names = {}  # case -> the kernel name of its first target in its observation

    def initial(self):
        return {"action": PROTECT_MACHINE, "group": self.group, "release": self.release, "checks": {}, "cases": {},
                "console_seen": {}, "not_provable": {}}

    def record(self, result):
        """Each case's outcome, from its own checks: what the report states first."""
        for case in self.cases:
            checks = {k: v for k, v in result["checks"].items() if k.startswith(f"{case}.")}
            entry = result["cases"].setdefault(case, {})
            ok = bool(checks) and all(c["ok"] for c in checks.values()) and entry.get("complete", False)
            if case in result["not_provable"]:
                entry["outcome"] = f"not provable on this VM: {result['not_provable'][case]}"
                continue
            entry["outcome"] = (("refused at the input stage; every disk as it was" if "refused" in PROTECT_CASES[case] else
                                 "installed; every other disk as it was") if ok else
                                "not shown" if not checks else "failed")

    # The VM's Debian system.
    def debian_up(self, what):
        self.retried(lambda: self.guest.root(self.ip, "hostname; systemctl is-system-running --wait || true", timeout=600),
                     what)
        if self.zfs and self.zfs_built:
            self.zfs_ready(what)

    def zfs_ready(self, what):
        """ZFS loaded in the kernel that runs, after each boot once it is built (comment 5409), or the run refused
        before any listing or case reads a pool, with the kernel and DKMS's state."""
        code, out, err = self.guest.root(self.ip, validation.ZFS_READY, timeout=300)
        lines = out.strip().splitlines()
        kernel = next((line.split(" ", 1)[1] for line in lines if line.startswith("kernel ")), "not read")
        self.result.setdefault("boots", []).append({"what": what, "kernel": kernel, "zfs": lines[-1:] == ["zfs ready"]})
        if code != 0 or lines[-1:] != ["zfs ready"]:
            raise Failure(dv.EXIT_ERROR, f"ZFS cannot be loaded in {what} (kernel {kernel}, exit {code}): "
                                         f"{observed.printable(out.strip()[-400:])}; no case runs on it")

    def root_ok(self, what, ready, script, *args, timeout=900):
        code, out, err = self.guest.root(self.ip, script, *args, timeout=timeout)
        if code != 0 or out.strip().splitlines()[-1:] != [ready]:
            raise Failure(dv.EXIT_ERROR, f"{what} (exit {code}): {observed.printable(err.strip()[-300:])}")
        return out

    def tools_ready(self, result):
        out = self.root_ok("the tools were not installed", "tools ready", validation.PROTECT_TOOLS,
                           "yes" if self.zfs else "no", timeout=3600)
        seconds = dict(line.split()[:2] for line in out.splitlines()
                       if line.startswith(("seconds_", "zfs ", "kernel_default ")))
        kernels = dict(line.split()[1::2] for line in out.splitlines() if re.fullmatch(r"kernel \S+ zfs \S+", line))
        result["tools"] = {"zfs": self.zfs, "seconds_base": int(seconds.get("seconds_base", -1)),
                           "seconds_zfs": int(seconds["seconds_zfs"]) if "seconds_zfs" in seconds else None,
                           "zfs_version": seconds.get("zfs"), "zfs_kernels": kernels if self.zfs else None,
                           "kernel_default": seconds.get("kernel_default")}
        if self.zfs and not kernels:
            raise Failure(dv.EXIT_ERROR, "the tools named no kernel with a ZFS module")
        self.zfs_built = self.zfs

    def usb_ready(self, result):
        """The generic kernel runs and sees the stick, before anything reads or writes a disk (the cloud kernel has no
        USB, the lead's first single-media run): refused otherwise, with the kernel that booted."""
        code, out, err = self.guest.root(self.ip, validation.USB_READY, timeout=120)
        try:
            kernel, disks = validation.usb_ready(out if code == 0 else "")
        except validation.Refused as refusal:
            self.verdict(result, "media.usb_ready", validation.check(False, str(refusal)), stop=True)
        result["attached_boot"] = {"kernel": kernel, "usb_disks": disks}
        self.verdict(result, "media.usb_ready", validation.check(
            True, f"kernel {kernel}, not the cloud one; one removable USB disk ({disks[0]})"))

    def foreign(self, slot, kind):
        if kind == "pve":
            self.root_ok(f"the volume group pve was not made on {slot}", "old disk ready", live_route.OLD_DISK,
                         by_id({"serial": serial_of(slot)}), PROTECT_BYTES[slot])
        else:
            self.root_ok(f"{kind} was not made on {slot}", f"foreign {kind} ready", validation.FOREIGN, kind, slot)

    def listing(self, case, when):
        code, out, err = self.guest.root(self.ip, validation.LISTING, *self.slots, timeout=900)
        write_private(self.work / f"listing-{case}-{when}.txt", out)
        try:
            return validation.listing_of(out)
        except bootstrap.Refused as error:
            raise Failure(dv.EXIT_ERROR, f"the {case} listing {when} (exit {code}): {error}: "
                                         f"{observed.printable(err.strip()[-200:])}") from None

    def nvme_fresh(self, vmid, up, mode, again):
        """Both NVMe images blank (made again when `again`), the VM booted into Debian with them in the mode's order."""
        self.power_off(self.ip)
        self.wait_stopped(vmid, STOP_WAIT, "the Debian system's power-off")
        self.own(self.name, up)
        self.host.script("unstick", vmid, up["lease"])  # a power-off from Debian leaves the NVMe args: removed first
        if again:
            out = self.host.script("free-nvme", vmid)
            if out.strip().splitlines()[-1:] != ["done"]:
                raise Failure(dv.EXIT_ERROR, f"the NVMe images were not removed: {out[-200:]!r}")
        self.nvme_made = True
        if self.host.script("make-nvme", vmid, up["lease"]).strip().splitlines()[-1:] != ["made"]:
            raise Failure(dv.EXIT_ERROR, "the NVMe images were not made")
        self.own(self.name, up)
        self.host.script("boot-nvme", vmid, up["lease"], mode)
        self.debian_up("the Debian system with its NVMe disks")

    def debian_again(self, vmid, up, mode="debian", what="the Debian system after the installation"):
        self.own(self.name, up)
        if self.nvme:
            self.host.script("unstick", vmid, up["lease"])  # a power-off from Debian leaves the NVMe args
            self.own(self.name, up)
            self.host.script("boot-nvme", vmid, up["lease"], mode)
        else:
            self.host.script("boot-disk", vmid, up["lease"], OS_SLOT)
        self.debian_up(what)

    # The disks, read through the host with the VM stopped.
    def slot_digests(self, vmid, targets):
        found = {OS_SLOT: self.host.script("sha256", vmid, OS_SLOT).strip()}
        self.read = {OS_SLOT: "whole"}
        for slot in self.slots:
            head = slot in targets or PROTECT_BYTES[slot] > 4 * GIB
            extra = (HEAD_BYTES,) if head else ()
            script, where = ("sha256-nvme", slot[-1]) if slot.startswith("nvme") else ("sha256", slot)
            found[slot] = self.host.script(script, vmid, where, *extra).strip()
            self.read[slot] = "first 64 MiB" if head else "whole"
        if not all(validation.DIGEST.fullmatch(d) for d in found.values()):
            raise Failure(dv.EXIT_ERROR, f"no SHA-256 of the VM's disks: {found!r}")
        return found

    # A case.
    def case_input(self, case, seen):
        spec = PROTECT_CASES[case]
        stage_dir = bootstrap.private_dir(self.work / f"case-{case}")
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        targets = spec["targets"]
        document = validation.vm_input(seen, name=self.name, target_serial=serial_of(targets[0]),
                                       second_serial=serial_of(targets[1]) if len(targets) > 1 else None,
                                       address=f"{self.ip}/24", gateway=GATEWAY, dns=DNS, domain=DOMAIN,
                                       ssh_public_keys=[self.key], release=self.release, password_key=PASSWORD_KEY,
                                       device_id=1, last_updated=now, profile=spec["profile"])
        path = stage_dir / "deployment-input.json"
        write_private(path, json.dumps(document, indent=1, sort_keys=True) + "\n")
        settings = self.protection_path if spec["profile"] in (MIRROR, NVME) else self.settings_path
        return stage_dir, path, settings

    def protect_case(self, index, case, vmid, up, result):
        spec, entry = PROTECT_CASES[case], result["cases"].setdefault(case, {})
        entry.update(profile=spec["profile"], targets=list(spec["targets"]), foreign=dict(spec["foreign"]))
        if index:  # the previous case's metadata off the disks this case prepares (the refusals write nothing else)
            for slot in PROTECT_CASES[self.cases[index - 1]]["foreign"]:
                if not slot.startswith("nvme"):
                    self.root_ok(f"{slot} was not wiped", "wiped", validation.WIPE, slot, timeout=1800)
            if self.nvme:
                mode = "reversed" if spec.get("reversed") else "twin" if spec.get("twin") else "debian"
                self.nvme_fresh(vmid, up, mode, again=True)
        for slot, kind in spec["foreign"].items():
            self.foreign(slot, kind)
        seen = self.observe(self.ip)
        (self.work / "observation.json").rename(self.work / f"observation-{case}.json")
        first = next((d for d in seen["storage"] if serial_of(spec["targets"][0]) in d["udev"].values()), None)
        self.names[case] = first["name_kernel"] if first else None
        for slot, kind in spec["foreign"].items():
            signature = {"ext4": "ext4", "pve": "lvm2_member"}.get(kind, "zfs_member")
            self.verdict(result, f"{case}.seen.{slot}", validation.signature_seen_check(seen, serial_of(slot), signature))
        before = self.listing(case, "before")
        if spec.get("twin"):
            shared = validation.shared_check(seen, "ID_SERIAL_SHORT", NVME_TWIN_SERIAL)
            if not shared["ok"]:  # the keys do not collide on this VM: said so, with what was seen (the lead)
                result["not_provable"][case] = (f"{shared['detail']}; the refusal of a value two observed disks share "
                                                "is proven offline (the package's tests)")
                entry["complete"] = True
                return
            self.verdict(result, f"{case}.shared_seen", shared)
        stage_dir, path, settings = self.case_input(case, seen)
        if "refused" in spec:
            self.refused_case(case, spec, vmid, up, result, before, stage_dir, path, settings)
            entry["complete"] = True
            return
        self.tools.stage(["check-input", "--settings", settings, "--input", path], self.password)
        self.tools.stage(["plan", "--settings", settings, "--input", path, "--workdir", stage_dir], self.password)
        self.plan, self.document = json.loads((stage_dir / "plan.json").read_text()), json.loads(path.read_text())
        entry["plan_digest"] = self.plan["digest"]
        self.power_off(self.ip)
        self.wait_stopped(vmid, STOP_WAIT, "the Debian system's power-off")
        digests = self.slot_digests(vmid, spec["targets"])
        entry["read"] = dict(self.read)
        for slot in spec["targets"]:
            self.verdict(result, f"{case}.{slot}.blank_before", validation.blank_check(digests[slot], HEAD_BYTES), stop=True)
        self.made.update(stage_dir=stage_dir, input=path)
        self.install_case(case, vmid, up, result, settings)
        after = self.slot_digests(vmid, spec["targets"])
        for slot in [OS_SLOT, *self.slots]:
            what = f"{slot} ({self.read[slot]})"
            if slot in spec["targets"]:
                self.verdict(result, f"{case}.{slot}.written", validation.changed_check(digests[slot], after[slot], what))
            else:
                self.verdict(result, f"{case}.{slot}.unchanged", validation.unchanged_check(digests[slot], after[slot], what))
        self.debian_again(vmid, up)
        later = self.listing(case, "after")
        for slot in self.slots:
            if slot not in spec["targets"]:
                self.verdict(result, f"{case}.{slot}.metadata", validation.metadata_check(before, later, slot))
        if spec["profile"] == MIRROR:
            self.verdict(result, f"{case}.mirror", validation.mirror_check(later, spec["targets"]))
        self.kept_checks(case, spec, before, later, result)
        if spec.get("reversed"):
            other = self.names.get("nvme")
            self.verdict(result, f"{case}.names_differ", validation.check(
                other is not None and other != self.names[case],
                f"the target was {self.names[case]} in this observation, {other} in the nvme case's"))
        entry["complete"] = True

    def kept_checks(self, case, spec, before, later, result):
        if "pool" in spec:
            self.verdict(result, f"{case}.kept_pool", validation.kept_pool_check(before, later, *spec["pool"]))
        if "group" in spec:
            self.verdict(result, f"{case}.kept_group", validation.kept_group_check(before, later, *spec["group"]))

    def refused_case(self, case, spec, vmid, up, result, before, stage_dir, path, settings):
        """A negative test shows both that the refusing stage ran and that the protected disks are unchanged (the
        operator; the review of comment 5378, finding 1): every disk's SHA-256 with the VM stopped before and after the
        refusal, then Debian again, in the case's own order, for the listing after, every disk's metadata and the kept
        pool or volume group compared with the listing before."""
        entry = result["cases"][case]
        self.power_off(self.ip)
        self.wait_stopped(vmid, STOP_WAIT, "the Debian system's power-off")
        digests = self.slot_digests(vmid, ())
        entry["read"] = dict(self.read)
        code, text = self.tools.refusal(["check-input", "--settings", settings, "--input", path], self.password)
        write_private(self.work / f"refusal-{case}.txt", text + "\n")
        self.verdict(result, f"{case}.refused", validation.refusal_check(code, text, spec["refused"]))
        made = sorted(p.name for p in stage_dir.iterdir() if p.name != "deployment-input.json")
        self.verdict(result, f"{case}.nothing_made", validation.check(not made, "nothing made after the input" if
                                                                      not made else f"made: {made}"))
        after = self.slot_digests(vmid, ())
        for slot in [OS_SLOT, *self.slots]:
            self.verdict(result, f"{case}.{slot}.unchanged",
                         validation.unchanged_check(digests[slot], after[slot], f"{slot} ({self.read[slot]})"))
        mode = "reversed" if spec.get("reversed") else "twin" if spec.get("twin") else "debian"
        self.debian_again(vmid, up, mode, "the Debian system after the refusal")
        later = self.listing(case, "after")
        for slot in self.slots:
            self.verdict(result, f"{case}.{slot}.metadata", validation.metadata_check(before, later, slot))
        self.kept_checks(case, spec, before, later, result)

    def install_case(self, case, vmid, up, result, settings):
        """The case's stick (its plan authorized by the run), the installation from it with the NVMe disks attached
        where the group has them, its power-off within INSTALL_WAIT; the stick's args and image removed after."""
        self.settings_path, site = settings, self.settings_path
        try:
            self.make_stick("install", result)
        finally:
            self.settings_path = site
        self.verdict(result, f"{case}.stick_built", result["checks"].pop("stick.built"))
        self.verdict(result, f"{case}.no_plain_password", result["checks"].pop("stick.no_plain_password"))
        path = self.sticks["install"]
        self.own(self.name, up)
        self.stick_uploaded = True
        self.host.script("put-stick", vmid, "install", artifacts.sha256_file(path), path.stat().st_size, timeout=3600,
                         data_path=path)
        self.own(self.name, up)
        if self.nvme:  # Debian's NVMe args off first: boot-stick sets the stick's with the disks, and only on none
            self.host.script("unstick", vmid, up["lease"])
        self.host.script("boot-stick", vmid, up["lease"], "install", *(("nvme",) if self.nvme else ()))
        stream = self.host.console(vmid)
        console = live_route.Console(stream.read, stream.write, clock=self.d.clock, sleep=self.d.sleep)
        started, failure = self.d.clock(), None
        try:
            while self.d.proxmox.vm_status(dv.NODE, vmid).get("status") != "stopped":
                if self.installed.port_open(self.ip):
                    failure = f"{self.ip}:22 answered after about {int(self.d.clock() - started)} s: a disk booted"
                    break
                if self.d.clock() > started + INSTALL_WAIT:
                    failure = f"VM {vmid} still running after {INSTALL_WAIT} s"
                    break
                self.drain(console, 5)
        finally:
            stream.close()
            text = console.transcript
            write_private(self.work / f"console-{case}.txt", without_secrets(text, self.password))
            result["console_seen"][case] = seen_lines(text, self.password)
        seconds = int(self.d.clock() - started)
        result["cases"][case]["install_seconds"] = seconds
        self.verdict(result, f"{case}.iso_found", validation.check(
            STICK_FOUND in text, f"the console {'showed' if STICK_FOUND in text else 'did not show'} {STICK_FOUND!r}"))
        self.verdict(result, f"{case}.powered_off", validation.check(
            failure is None, failure or f"powered off after about {seconds} s"), stop=True)
        self.own(self.name, up)
        self.host.script("stop", vmid, up["lease"])
        self.free_stick(self.name, vmid, up, "install")
        self.drop_stick("install")

    def body(self, result, name, vmid, ip, up):
        self.result, self.name, self.ip, self.vmid_now = result, name, ip, vmid
        self.password = base64.urlsafe_b64encode(os.urandom(24)).decode().rstrip("=")
        self.protection_path = self.work / "settings-storage-protection.yaml"
        write_private(self.protection_path, yaml.safe_dump(validation.protection_settings(
            yaml.safe_load(Path(self.settings_path).read_text())), sort_keys=False))
        if self.nvme:
            self.nvme_fresh(vmid, up, "debian", again=False)
        self.tools_ready(result)
        if any("refused" not in PROTECT_CASES[c] for c in self.cases):
            source, live = self.tools.source_iso(self.settings), self.tools.live_iso(self.settings)
            release_dir = bootstrap.private_dir(self.work / "release")
            self.tools.stage(["release", "--settings", self.settings_path, "--workdir", release_dir, "--source-iso",
                              source], self.password)
            self.made = {"stage_dir": release_dir, "input": None, "release": release_dir / "release", "live": live,
                         "name": name}
        for index, case in enumerate(self.cases):
            self.protect_case(index, case, vmid, up, result)

    def local_directories(self):
        return [self.work / "release"] + [self.work / f"case-{c}" for c in self.cases]

    def host_made(self):
        return super().host_made() or self.nvme_made

    # One storage-protection VM at a time (decision 4; review of comment 5378, finding 4): an exclusive lock for the
    # whole run on the workstation, and no run while another VM of this machine exists on the cluster.
    def steps(self, result):
        lock = dv.Lock(self.w.d.state_dir / ".storage-protection.lock", self.w.d, "the storage-protection run")
        try:
            lock.acquire(0)
        except dv.Failure as error:
            return self.finish(error.code, result, f"{error}: one storage-protection run at a time")
        try:
            return super().steps(result)
        finally:
            lock.release()

    def before_up(self):
        super().before_up()
        proxmox = self.w.d.proxmox
        others = sorted(r["vmid"] for r in proxmox.vms() if r.get("vmid") in dv.VMID_RANGE
                        and "scsi4" in proxmox.vm_config(r["node"], r["vmid"]))
        if others:
            raise Failure(dv.EXIT_GUARD, f"another storage-protection machine exists (VM {', '.join(map(str, others))}): "
                                         "one at a time; refused before anything is leased")
        if self.nvme:  # make-nvme and put-stick ask for this later, after the lease (round 2, finding 1)
            need = sum(NVME_SLOTS.values()) + self.space_needed()["stick"] + UPLOAD_MARGIN
            local = next((x for x in proxmox.storages(dv.NODE) if x.get("storage") == "local"), None)
            avail = local.get("avail") if local and local.get("active") else None
            if not isinstance(avail, int) or isinstance(avail, bool):
                raise Failure(dv.EXIT_GUARD, f"the free space of local on {dv.NODE} was not read; refused before anything "
                                             "is leased")
            if avail < need:
                raise Failure(dv.EXIT_GUARD, f"local on {dv.NODE} has {avail / GIB:.1f} GiB free; the NVMe images, a stick "
                                             f"and 2 GiB need {need / GIB:.1f} GiB: refused before anything is leased")

    def after_down(self, code, outcome):
        """After a destroy, the NVMe images a running VM kept are removed now that it is absent, before the leftovers
        are read (round 2, finding 2)."""
        if code == dv.EXIT_OK and self.nvme_made and self.nvme_state != "removed" and self.vmid is not None:
            try:
                out = self.host.script("free-nvme", self.vmid)
                if out.strip().splitlines()[-1:] == ["done"]:
                    self.nvme_state, self.generated = "removed", self.stick_state
                    outcome["generated"] = self.generated
            except dv.Failure:
                pass  # still named in the leftovers read next
        return super().after_down(code, outcome)

    def kept(self):
        kept = super().kept()
        if self.nvme_made:  # free-nvme refuses a VM that runs: QEMU holds the images
            kept["nvme"] = (f"the kept VM runs with its NVMe images, which remain: on pve-lab, qm stop {self.vmid}, then "
                            f"pvesm free local:iso/doku-validation-{self.vmid}-nvme-1.img and -nvme-2.img")
        return kept

    def left(self, teardown):
        text = super().left(teardown)
        generated = teardown.get("generated", self.generated)
        if self.nvme_made and generated not in ("removed", "none uploaded"):
            text += (f"; NVMe images: once VM {self.vmid} is stopped or destroyed, on pve-lab, pvesm free "
                     f"local:iso/doku-validation-{self.vmid}-nvme-<n>.img (n 1, 2)")
        if teardown.get("status") == "kept" and teardown.get("nvme"):
            text += "; " + teardown["nvme"]
        return text

    def free_generated(self):
        """SingleStick's removals, then the NVMe images (each tried even when another failed)."""
        generated = self.stick_state = super().free_generated()
        if not self.nvme_made or self.vmid is None:
            return generated
        try:
            out = self.host.script("free-nvme", self.vmid)
            nvme = "removed" if out.strip().splitlines()[-1:] == ["done"] else f"not removed: {out[-200:]!r}"
        except dv.Failure as error:
            nvme = f"not removed: {error}"
        self.nvme_state = nvme
        self.generated = generated if nvme == "removed" else f"{generated}; NVMe images {nvme}"
        return self.generated

    def report(self, result):
        """The cases first (their outcome, the tools' time), then the listings in full for the two mixed cases."""
        lines = [f"# Storage protection, group {self.group} (#1236 increment 2)", ""]
        tools = result.get("tools") or {}
        if tools:
            lines.append(f"- tools: lvm2 in {tools.get('seconds_base')} s" + (
                f"; ZFS {tools.get('zfs_version')} built by DKMS in {tools.get('seconds_zfs')} s for the kernels "
                f"{', '.join(tools.get('zfs_kernels') or {}) or 'none'}" if tools.get("zfs") else ""))
        for boot in result.get("boots", []):
            lines.append(f"- {boot['what']}: kernel {boot['kernel']}, ZFS {'loaded' if boot['zfs'] else 'NOT loaded'}")
        lines += ["", "| case | profile | targets | foreign metadata | outcome |", "|---|---|---|---|---|"]
        for case in self.cases:
            entry = result["cases"].get(case, {})
            foreign = ", ".join(f"{k} {v}" for k, v in PROTECT_CASES[case]["foreign"].items())
            lines.append(f"| {case} | {PROTECT_CASES[case]['profile']} | {', '.join(PROTECT_CASES[case]['targets'])} | "
                         f"{foreign} | {entry.get('outcome', 'not shown')} |")
        for case, why in (result.get("not_provable") or {}).items():
            lines.append(f"| {case} | | | | not provable on this VM: {why} |")
        lines += ["", "**Checks**", ""]
        for name, found in result["checks"].items():
            lines.append(f"- {'ok' if found['ok'] else 'FAILED'} `{name}`: {found['detail']}")
        for case in self.cases:
            slot = PROTECT_CASES[case].get("full")
            if not slot:
                continue
            for when in ("before", "after"):
                path = self.work / f"listing-{case}-{when}.txt"
                if path.is_file():
                    try:
                        listing = validation.listing_of(path.read_text())
                    except bootstrap.Refused:
                        continue
                    disk = listing["disks"].get(slot, {})
                    lines += ["", f"**{case}: {slot} {when}**", "", "```", f"sfdisk --dump:\n{disk.get('sfdisk', '')}",
                              f"blkid -p:\n{disk.get('blkid', '')}", f"zpool import (listed):\n{listing['zpool']}",
                              f"pvs:\n{listing['pvs']}", f"vgs:\n{listing['vgs']}", "```"]
        status = result.get("status")
        lines += ["", f"Status: {status}; error: {result.get('error')}", f"Teardown: {result.get('teardown')}"]
        return "\n".join(lines) + "\n"


def ppm_pixels(data):
    match = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255\s", data)
    if not match:
        raise ValueError("not an 8-bit binary PPM")
    width, height = int(match.group(1)), int(match.group(2))
    pixels = data[match.end():match.end() + width * height * 3]
    if len(pixels) < width * height * 3:
        raise ValueError("the PPM is cut off")
    return width, height, pixels


def blank_ppm(data):
    """A screen of one colour (black, or any other): every pixel the first one's."""
    _, _, pixels = ppm_pixels(data)
    return not pixels or pixels == pixels[:3] * (len(pixels) // 3)


def ppm_to_png(data):
    """A binary PPM (P6, 8 bits, what QEMU's screendump writes) as a PNG, with the standard library only."""
    width, height, pixels = ppm_pixels(data)
    rows = b"".join(b"\0" + pixels[y * width * 3:(y + 1) * width * 3] for y in range(height))

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


# ── The single-media run (#1236 increment 3; the proposal of comment 5487 as agreed in 5488, 5499, 5510 and 5526) ───
# One storage-protection VM and one reusable stick carrying the machine's bundle: the twelve points driven over the
# serial console as an operator would, for the one-disk ext4 profile (its target changed on the console among the
# envelope's candidates) or the two-disk mirror (its target set fixed by the envelope, comment 5526: the exchange
# refused, a target kept out and the keeping undone). Before them, the kept disks of comment 5499 (c) through a live
# boot, then the controls of point 12 (a handoff confirmed then altered, an envelope expired), each refused by the boot
# step itself.
MEDIA_MACHINE = "single-media"
MEDIA_GROUPS = {"ext4": {"profile": EXT4, "targets": ("scsi1",), "candidate": "scsi2", "installed": ("scsi2",)},
                "mirror": {"profile": MIRROR, "targets": ("scsi1", "scsi2"), "candidate": None,
                           "installed": ("scsi1", "scsi2")},
                # On-site selection (#1236, after review 5565): a bundle without hardware; scsi1 holds an existing
                # installation (an LVM physical volume) and is chosen on the console, nothing preselected; scsi2 stays.
                "onsite": {"profile": EXT4, "targets": ("scsi1",), "candidate": None, "installed": ("scsi1",),
                           "onsite": True}}
ONSITE_SLOT = "scsi1"
UNCLEAN_SLOT, OLD_STICK_SLOT = "scsi3", "scsi4"
MEDIA_DECISION = "#1236 comment 5488"  # the run authorizes its own envelope, as it does its plan (a disposable target)
MEDIA_VALID_HOURS = 2
# The expired control's envelope: made 50 minutes before its handoff, expiring 2 minutes after it; the run waits for
# the expiry (and 30 s more) before that stick boots.
EXPIRING = (datetime.timedelta(minutes=50), datetime.timedelta(minutes=2))
MEDIA_BOOT_WAIT = 600  # seconds for a live boot to reach the launcher's lines (the live image read over USB first)
SCREEN_WAIT = 120  # seconds for the console to show what a key asked for
MARK = "DOKU-MEDIA"
DOWN = b"\x1b[B"  # the cursor key as vt220 sends it (the launcher's TERM on a serial port)
STEP_REASON = re.compile(r"DOKU-MEDIA boot-step reason: (.*)")
CONTROLS = {"stale": "plan: the saved plan was altered after it was made", "expired": "envelope: the envelope expired"}
NO_CREDENTIAL = "(no credential left: review only)"


def control_after(case, name):
    """The line a control's live system prints after the pause, once the operator pressed a key: the stale plan's
    bundle offered without its credential; the expired one refused, no crypt left. Never a line of the refusal itself
    ("bundle X: its crypt was removed" comes before the pause: the third single-media run waited on it)."""
    if case == "stale":
        return rf"{MARK} bundle {re.escape(name)}: offered {re.escape(NO_CREDENTIAL)}"
    return (rf"{MARK} bundle {re.escape(name)}: its authorization expired at \S+ by this clock: not offered "
            r"\(it holds no crypt\)")


# The launcher on a machine a used/ handoff names (#1236 review 5559, finding 1): no bundle offered at all.
INSTALLED_HERE = "this machine was installed from this stick already"
# What shows each of the twelve points: a check's name, or a prefix ending in a dot.
POINTS = {1: ("media.booted", "media.grub_part_uuid", "media.network_silent"),
          2: ("media.discovered", "media.bundle_offered"), 3: ("media.reviewed",),
          4: ("media.target_changed", "media.exchange_refused", "media.kept_out", "media.undone"),
          5: ("media.confirmed",), 6: ("media.handed_off", "media.boot_step_armed"),
          7: ("install.", "excluded."), 8: ("media.first_boot", "installed.host_key_pinned", "installed.login_screen"),
          9: ("installed.",), 10: ("media.result_recovered", "stick.report_agrees"),
          11: ("media.safe_reboot", "media.no_second_installation", "media.crypt_removed", "safe."),
          12: ("stale.", "expired.")}
# What waits for Proxmox's first-boot units on the installed system (the lead's condition 5, comment 5510), and the
# stick step's own log: read over SSH, evidence.
FIRST_BOOT_UNITS = ("for u in $(systemctl list-unit-files --no-legend --plain 'proxmox-first-boot*' | awk '{print $1}'); "
                    "do echo \"DOKU-UNIT $u\"; systemctl show --no-pager -p Id,ActiveState,Result,After,Before \"$u\"; "
                    "systemctl list-dependencies --before --plain --no-pager \"$u\" | sed 's/^/before /'; done; "
                    "echo DOKU-STICK-STEP; cat /root/doku-install-report/stick 2>/dev/null || true")


# The onsite group: point 4 is the choice on the console, point 5 the confirmation with the disk's short identity;
# point 12 (the controls) is the ext4 group's.
ONSITE_POINTS = {**{k: v for k, v in POINTS.items() if k != 12},
                 4: ("onsite.nothing_preselected", "onsite.target_chosen", "onsite.signature_acknowledged",
                     "onsite.card_chosen"),
                 5: ("media.confirmed", "onsite.short_identity_required"),
                 7: ("install.", "excluded.", "onsite.old_installation", "onsite.plan_recovered")}


def point_checks(checks, point, points=None):
    return sorted(n for n in checks for p in (points or POINTS)[point] if n == p or (p.endswith(".") and n.startswith(p)))


class Live:
    """The stick's serial console while the VM boots from it: the transcript (live_route.Console) and the screen it
    draws (vt.Screen, 24x80) from the same bytes; each key the run types kept as it would be named."""

    def __init__(self, run, vmid, name):
        self.run, self.vmid, self.name, self.stream = run, vmid, name, run.host.console(vmid)
        self.console = live_route.Console(self.stream.read, self.stream.write, clock=run.d.clock, sleep=run.d.sleep)
        self.screen, self.keys, self.kept = terminal.Screen(24, 80), [], 0

    def keep(self, final=False):
        """console-<name>.txt as the text arrives (the lead, after the second ext4 run: a failure lost it), through the
        run's filter. Until the end only whole lines: the filter drops a line that names a secret, which a part of one
        might not show yet."""
        text = self.console.transcript
        if not final:
            text = text[:text.rfind("\n") + 1]
            if len(text) == self.kept:
                return
        self.kept = len(text)
        self.run.keep_console(self.name, text)

    def last_line(self):
        """The console's last non-empty line the filter keeps, printable and bounded: what a failure names."""
        lines = [observed.printable(line.strip())[:200] for line in self.console.transcript.split("\n")
                 if line.strip() and not secret(line, self.run.password)]
        return lines[-1] if lines else "nothing"

    def pump(self, seconds):
        """One read; False once nothing came and the VM is stopped. The console closing (the VM powered off: QEMU, socat
        and ssh end) is no failure: a short wait, then whether the VM still runs (#1236 round 3, finding 1)."""
        try:
            chunk = self.console.read_bytes(max(0.1, min(5.0, seconds)))
        except bootstrap.Refused:
            self.run.d.sleep(1)
            return self.run.d.proxmox.vm_status(dv.NODE, self.vmid).get("status") != "stopped"
        if chunk:
            self.console.raw += chunk
            self.console.pending += chunk.decode("utf-8", "replace")
            self.screen.feed(chunk)
            self.keep()
            return True
        return self.run.d.proxmox.vm_status(dv.NODE, self.vmid).get("status") != "stopped"

    def wait(self, shown, seconds):
        ends = self.run.d.clock() + seconds
        while not shown():
            left = ends - self.run.d.clock()
            if left <= 0 or not self.pump(left):
                return shown()
        return True

    def text(self, pattern, seconds, after=0):
        """Whether the transcript shows `pattern` within `seconds` (the launcher's lines); with `after` (a mark), only in
        what arrived since that mark, so an earlier line cannot satisfy it."""
        return self.wait(lambda: re.search(pattern, self.since(after)) is not None, seconds)

    def mark(self):
        """Where the console is now (its raw bytes so far): text(after=) and since() read from there."""
        return len(self.console.raw)

    def since(self, mark):
        return live_route.clean(self.console.raw[mark:].decode("utf-8", "replace"))

    def shows(self, needle, seconds=SCREEN_WAIT):
        """Whether the screen shows `needle` within `seconds` (the terminal interface)."""
        return self.wait(lambda: needle in self.screen, seconds)

    def settle(self, quiet=1.0, most=15):
        """Read on until nothing arrives for `quiet` seconds: what shows() waited for may be the start of a line still on
        its way over the serial port (the fourth single-media run read a message before its end)."""
        ends = self.run.d.clock() + most
        while self.run.d.clock() < ends:
            before = len(self.console.raw)
            if not self.pump(quiet) or len(self.console.raw) == before:
                return

    def key(self, data, name):
        self.console.key(data)
        self.keys.append(name)

    def close(self):
        self.stream.close()


class SingleMedia(StorageProtection):
    """The twelve points of #1236 on one storage-protection VM, group ext4 or mirror (see the block above).
      0. The Debian system: the tools (Debian's generic kernel made the default, ZFS for the mirror); the release; the universal stick (no bundle) onto `local`.
      1. The kept disks (comment 5499 (c)): an old stick image on scsi4, an ext4 left unclean on scsi3 (the VM stopped
         hard, its journal never replayed); a live boot of the universal stick must refuse before any mount (a copy of
         a stick is attached), every disk and the stick as they were.
      2. Debian with the stick attached: the generic kernel running and the one stick seen (media.usb_ready), the old
         stick wiped, the observation (the stick a removable USB disk in it).
         The input, its plan, the envelope (ext4: scsi2 one more candidate, authorized in its second step), the bundle,
         the machine's stick (media-stick, the serial console).
      3. Point 12: the stale plan and the expired envelope, each its own stick built offline (validation.offline_handoff,
         expiring_bundle, stick.assemble's handoff) and booted: the boot step refuses it, nothing installed, the crypt
         removed, every disk as it was.
      4. Points 1 to 7 on the machine's stick: the launcher's lines, every screen, point 4, the host name, the handoff,
         q; the next boot's step arms; the installation powers off; the VM's card carried no frame from the guest.
      5. Points 8 and 9: the first boot with the stick attached (its report onto the stick), the installed system read
         with it off (READ_INSTALLED, READ_INSTALLED_ZFS), the key pinned, the checks over SSH, what waits for
         Proxmox's first-boot units.
      6. Points 10 and 11: a live boot of the stick reads the report back (its SHA-256 the one the system's files give),
         names the machine's used/ handoff and offers no bundle (review only), installs nothing and writes no disk.
    The installation result is the plan the console handed off (validation.changed_target for ext4)."""
    MACHINE = PROTECT_MACHINE

    def __init__(self, *args, group, **kwargs):
        SingleStick.__init__(self, *args, **kwargs)
        if group not in MEDIA_GROUPS:
            raise Failure(dv.EXIT_GUARD, f"--group: one of {', '.join(MEDIA_GROUPS)}")
        self.group, self.spec, self.cases = group, MEDIA_GROUPS[group], ()
        self.onsite = bool(self.spec.get("onsite"))
        self.points = ONSITE_POINTS if self.onsite else POINTS
        self.nvme, self.nvme_made, self.nvme_state, self.stick_state = False, False, None, None
        self.zfs, self.zfs_built = self.spec["profile"] == MIRROR, False
        self.slots = [s for s in PROTECT_BYTES if not s.startswith("nvme")]
        self.protection_path = self.stage_settings = self.bundle = self.seen = self.stick_value = None
        self.crypt_dropped = False
        self.installed_plan = self.installed_document = self.claimed = self.kept_before = self.handed_digest = None
        self.ssh_seen, self.report_bytes, self.names = None, None, {}

    def now(self):
        return datetime.datetime.now(datetime.timezone.utc)

    def initial(self):
        return {"action": MEDIA_MACHINE, "group": self.group, "release": self.release, "checks": {}, "points": {},
                "console_seen": {}, "screens": [], "controls": {}, "boots": []}

    def record(self, result):
        for point in self.points:
            names = point_checks(result["checks"], point, self.points)
            result["points"][point] = {"checks": names,
                                       "ok": bool(names) and all(result["checks"][n]["ok"] for n in names)}

    def local_directories(self):
        return [self.work / "release", self.work / "media"] + [self.work / f"stick-{c}" for c in MEDIA_CASES
                                                               if c != "media"]

    def free_local(self):
        """SingleStick's, and every bundle and handoff of the work directory: the crypt they hold is the throw-away
        password's, and it leaves with the password."""
        left = super().free_local()
        for directory in self.local_directories():
            for name in ("bundle", "handoff"):
                shutil.rmtree(directory / name, ignore_errors=True)
                if (directory / name).exists():
                    left.append(str(directory / name))
        self.local_left = left
        return left

    # The sticks: each made just before it goes onto `local`, its image out of the work directory once it is there.
    def built(self, case, path, manifest, bundles, handoff):
        record = json.loads(manifest.read_text())
        media = record.get("media") or {}
        ok = (path.is_file() and record["image"]["sha256"] == artifacts.sha256_file(path)
              and media.get("bundles") == bundles and media.get("handoff") is handoff
              and record.get("serial_console") is True and record.get("armed") is False
              and record.get("answer_sha256") is None)
        self.result.setdefault("sticks", {})[case] = {"bytes": record["image"]["bytes"],
                                                      "sha256": record["image"]["sha256"],
                                                      "bundles": media.get("bundles"), "handoff": media.get("handoff")}
        self.verdict(self.result, f"sticks.{case}.built", validation.check(ok, (
            f"{record['image']['bytes']} bytes, bundles {', '.join(bundles) or 'none'}, handoff "
            f"{'yes' if handoff else 'no'}, no answer, no flag")), stop=True)
        plain = holds(path, self.password.encode())
        self.verdict(self.result, f"sticks.{case}.no_plain_password", validation.check(
            not plain, "the root password is in the stick image" if plain else "the root password is nowhere in it"),
            stop=True)

    def media_stick(self, case, bundles):
        """The universal stick (no bundle) or the machine's (its bundle), by the media-stick stage."""
        workdir = bootstrap.private_dir(self.work / ("media" if case == "media" else f"stick-{case}"))
        stick_name = f"{self.name}-stick-{case}"
        extra = [a for b in bundles for a in ("--bundle", b)]
        self.tools.stage(["media-stick", "--settings", self.stage_settings, "--workdir", workdir, "--release",
                          self.made["release"], "--live-iso", self.made["live"], "--serial-console", "--name",
                          stick_name, *extra], self.password)
        self.sticks[case] = workdir / f"{stick_name}.img"
        self.built(case, self.sticks[case], workdir / f"{stick_name}.json", [Path(b).name for b in bundles], False)

    def control_stick(self, case, bundle, handoff, now):
        workdir = bootstrap.private_dir(self.work / f"stick-{case}")
        stick_name = f"{self.name}-stick-{case}"
        self.sticks[case] = self.tools.media_control_stick(bootstrap.load_settings(self.stage_settings),
                                                           self.made["release"], self.made["live"], workdir,
                                                           stick_name, bundle, handoff, now)
        self.built(case, self.sticks[case], workdir / f"{stick_name}.json", [Path(bundle).name], True)

    def put_media(self, case, vmid, up):
        path = self.sticks[case]
        self.own(self.name, up)
        self.stick_uploaded = True
        self.host.script("put-stick", vmid, case, artifacts.sha256_file(path), path.stat().st_size, timeout=3600,
                         data_path=path)
        self.drop_stick(case)

    def boot_media(self, case, mode, slot, vmid, up):
        self.own(self.name, up)
        self.host.script("boot-media", vmid, up["lease"], case, mode, slot)

    def stop_media(self, vmid, up):
        """The VM stopped at once (when it runs) and the stick's args removed (the stop script's detach)."""
        self.own(self.name, up)
        self.host.script("stop", vmid, up["lease"])

    def stick_digest(self, vmid, case):
        digest = self.host.script("sha256-stick", vmid, case).strip()
        if not validation.DIGEST.fullmatch(digest):
            raise Failure(dv.EXIT_ERROR, f"no SHA-256 of the {case} stick: {digest!r}")
        return digest

    def tap(self, vmid):
        out = self.host.script("tap", vmid)
        found = dict(line.split() for line in out.splitlines() if len(line.split()) == 2)
        try:
            return {k: int(found[k]) for k in ("rx_packets", "rx_bytes", "tx_packets")}
        except (KeyError, ValueError):
            raise Failure(dv.EXIT_ERROR, f"the VM's card counters were not read: {out[-200:]!r}") from None

    def awaited(self, live, case, found, what, seconds):
        """found, or the control stopped there, naming the text that did not come and the console's last line."""
        if not found:
            raise Failure(dv.EXIT_VERIFY, f"the {case} control: {what} did not come within {seconds} s; the console's "
                                          f"last line: {live.last_line()} (console-control-{case}.txt)")
        return found

    def keep_console(self, name, text):
        write_private(self.work / f"console-{name}.txt", without_secrets(text, self.password))

    def keep_live(self, name, live):
        """The whole console text kept and its launcher lines recorded; called in each live boot's finally, so a failure
        keeps it too, before the teardown."""
        text = live.console.transcript
        live.keep(final=True)
        self.result["console_seen"][name] = [observed.printable(line.strip())[:200] for line in text.split("\n")
                                             if (MARK in line or STICK_FOUND in line) and not secret(line, self.password)
                                             ][:60]
        return text

    def shot(self, live, name):
        """The screen as the console shows it now, kept as text (the interface's screenshots)."""
        live.settle()
        file = f"screen-{len(self.result['screens']) + 1:02d}-{name}.txt"
        text = live.screen.text()
        write_private(self.work / file, without_secrets(text, self.password) + "\n")
        self.result["screens"].append(file)
        return text

    def unchanged(self, prefix, before, after, slots=None):
        for slot in slots or [OS_SLOT, *self.slots]:
            self.verdict(self.result, f"{prefix}.{slot}.unchanged",
                         validation.unchanged_check(before[slot], after[slot], f"{slot} ({self.read[slot]})"))

    # 1. The kept disks: the old stick's labels make the launcher refuse before any mount.
    def kept_disks(self, vmid, up, result):
        out = self.root_ok("the old stick image was not written", "old stick ready", validation.OLD_STICK,
                           OLD_STICK_SLOT)
        result["old_stick_labels"] = [line.split(" ", 1)[1] for line in out.splitlines() if line.startswith("label ")]
        out = self.root_ok("the unclean ext4 was not made", "unclean ext4 mounted", validation.UNCLEAN_EXT4,
                           UNCLEAN_SLOT)
        features = next((line.split(" ", 1)[1] for line in out.splitlines() if line.startswith("features ")), "")
        self.verdict(result, "kept.unclean_journal", validation.check(
            "needs_recovery" in features.split(),
            f"{UNCLEAN_SLOT} mounted and written; its features: {features or 'not read'}"))
        self.stop_media(vmid, up)  # at once, the file system still mounted: its journal is never replayed
        before = self.slot_digests(vmid, ())
        self.kept_before = dict(before)
        stick_before = self.stick_digest(vmid, "universal")
        self.boot_media("universal", "live", self.spec["targets"][0], vmid, up)
        live = Live(self, vmid, "kept-disks")
        try:
            refused = live.text(r"carry the stick's labels or identities", MEDIA_BOOT_WAIT)
        finally:
            live.close()
            text = self.keep_live("kept-disks", live)
        self.stop_media(vmid, up)
        mounted = re.search(rf"{MARK} stick /dev/", text) is not None
        self.verdict(result, "kept.launcher_refused", validation.check(
            refused and not mounted, "the launcher refused before any mount: a copy of a stick is attached" if refused
            and not mounted else f"no refusal before a mount within {MEDIA_BOOT_WAIT} s (console-kept-disks.txt)"))
        self.unchanged("kept", before, self.slot_digests(vmid, ()))
        self.verdict(result, "kept.stick_unchanged", validation.unchanged_check(
            stick_before, self.stick_digest(vmid, "universal"), "the universal stick"))

    # 2. The controller's side from the observation: the input, its plan, the envelope, the bundle.
    def media_plan(self, result):
        stage_dir = bootstrap.private_dir(self.work / "media")
        targets = self.spec["targets"]
        document = validation.vm_input(self.seen, name=self.name, target_serial=serial_of(targets[0]),
                                       second_serial=serial_of(targets[1]) if len(targets) > 1 else None,
                                       address=f"{self.ip}/24", gateway=GATEWAY, dns=DNS, domain=DOMAIN,
                                       ssh_public_keys=[self.key], release=self.release, password_key=PASSWORD_KEY,
                                       device_id=1, last_updated=self.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
                                       profile=self.spec["profile"])
        path = stage_dir / "deployment-input.json"
        write_private(path, json.dumps(document, indent=1, sort_keys=True) + "\n")
        common = ["--settings", self.stage_settings, "--input", path, "--workdir", stage_dir]
        self.tools.stage(["check-input", "--settings", self.stage_settings, "--input", path], self.password)
        self.tools.stage(["plan", *common], self.password)
        self.plan = json.loads((stage_dir / "plan.json").read_text())
        self.document = json.loads(path.read_text())
        result["plan_digest"] = self.plan["digest"]
        step = ["envelope", *common, "--authorized-digest", self.plan["digest"], "--decision", MEDIA_DECISION,
                "--valid-hours", str(MEDIA_VALID_HOURS)]
        if self.spec["candidate"]:
            step += ["--candidate", f"{serial_of(self.spec['candidate'])}="]  # a blank disk: nothing to approve on it
        self.tools.stage(step, self.password)
        pending = stage_dir / "envelope-pending.json"
        if pending.is_file():  # it opens more than the plan: the run authorizes it, as it does the plan
            digest = json.loads(pending.read_text())["pending_envelope"]["digest"]
            self.tools.stage([*step, "--authorized-envelope-digest", digest], self.password)
        made = json.loads((stage_dir / "envelope.json").read_text())
        result["envelope"] = {"digest": made["digest"], "expires": made["expires"],
                              "candidates": len(made.get("candidate_disks") or [])}
        self.tools.stage(["bundle", *common, "--authorized-digest", self.plan["digest"]], self.password)
        self.bundle = stage_dir / "bundle" / self.name

    # 2'. The onsite group: an authorization without hardware, in its two steps, and its bundle.
    def media_plan_onsite(self, result):
        stage_dir = bootstrap.private_dir(self.work / "media")
        document = validation.vm_input(self.seen, name=self.name, target_serial=serial_of(ONSITE_SLOT),
                                       address=f"{self.ip}/24", gateway=GATEWAY, dns=DNS, domain=DOMAIN,
                                       ssh_public_keys=[self.key], release=self.release, password_key=PASSWORD_KEY,
                                       device_id=1, last_updated=self.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
                                       profile=self.spec["profile"])
        intent_path = stage_dir / "intent.json"
        write_private(intent_path, json.dumps(validation.onsite_intent(document), indent=1, sort_keys=True) + "\n")
        step = ["onsite-bundle", "--settings", self.stage_settings, "--intent", intent_path, "--workdir", stage_dir,
                "--decision", MEDIA_DECISION, "--valid-hours", str(MEDIA_VALID_HOURS)]
        self.tools.stage(step, self.password)
        pending = json.loads((stage_dir / "onsite" / f"{self.name}-pending.json").read_text())["pending_authorization"]
        self.tools.stage([*step, "--authorized-digest", pending["digest"]], self.password)  # the run authorizes it
        self.bundle, self.document, self.plan = stage_dir / "bundle" / self.name, document, None
        result["authorization"] = {"digest": pending["digest"], "expires": pending["expires"]}

    def old_installation(self, result):
        """scsi1 made an existing installation (an LVM physical volume) in the Debian system, before the observation."""
        out = self.root_ok(f"{ONSITE_SLOT} was not made an existing installation", "old installation ready",
                           validation.OLD_INSTALL, ONSITE_SLOT)
        kinds = [line.split(" ", 1)[1] for line in out.splitlines() if line.startswith("signature ")]
        if kinds != ["LVM2_member"]:
            raise Failure(dv.EXIT_ERROR, f"{ONSITE_SLOT} holds {', '.join(kinds) or 'nothing'}, not an LVM volume")

    # 3. Point 12: each control its own stick, refused by the boot step at its boot.
    def control(self, case, vmid, up, result):
        now, expires = self.now(), None
        box = bootstrap.private_dir(self.work / f"stick-{case}")
        bundle = self.bundle
        if case == "expired":
            expires = now + EXPIRING[1]
            bundle = validation.expiring_bundle(self.bundle, box / "bundle", bootstrap.load_settings(self.stage_settings),
                                                self.plan, now - EXPIRING[0], expires)
        handoff = validation.offline_handoff(box / "handoff", bundle, self.seen, now, self.stick_value,
                                             alter="plan" if case == "stale" else None)
        self.control_stick(case, bundle, handoff, now)
        for name in ("handoff", "bundle"):  # the crypt: the stick holds the one copy it needs
            shutil.rmtree(box / name, ignore_errors=True)
        self.put_media(case, vmid, up)
        while expires is not None and self.now() <= expires + datetime.timedelta(seconds=30):
            self.d.sleep(10)
        before = self.slot_digests(vmid, ())
        self.boot_media(case, "live", self.spec["targets"][0], vmid, up)
        live = Live(self, vmid, f"control-{case}")
        try:  # each awaited text stops the control when it does not come: no key is sent blind
            refused = self.awaited(live, case, live.text(rf"{MARK} boot-step refused", MEDIA_BOOT_WAIT),
                                   "the boot step's refusal", MEDIA_BOOT_WAIT)
            self.awaited(live, case, live.text(rf"{MARK} boot-step: the handoff was refused", SCREEN_WAIT),
                         "the refusal's pause", SCREEN_WAIT)
            pressed = live.mark()
            live.key(b"\r", "Enter")  # the pause: the operator has read the reasons
            # the case's own line, after the Enter; without it the crypt check below fails, and the first screen is
            # still awaited before q (the second run's q went to the pause)
            offered = live.text(control_after(case, self.name), MEDIA_BOOT_WAIT, after=pressed)
            self.awaited(live, case, live.shows(console_screens.FOOTERS[1][:40]), "the console's first screen",
                         SCREEN_WAIT)
            self.shot(live, f"{case}-console-after-the-refusal")
            live.key(b"q", "q")
            self.awaited(live, case, live.text(rf"{MARK} nothing handed off", SCREEN_WAIT),
                         "the line 'nothing handed off' after q", SCREEN_WAIT)
            self.wait_stopped(vmid, LIVE_STOP_WAIT, f"the live system's power-off after the {case} control",
                              detail=lambda: f"the console's last line: {live.last_line()} (console-control-{case}.txt)")
        finally:
            live.close()
            text = self.keep_live(f"control-{case}", live)
        self.stop_media(vmid, up)
        reasons = STEP_REASON.findall(text)
        result["controls"][case] = {"reasons": reasons}
        self.verdict(result, f"{case}.refused_by_the_boot_step", validation.check(
            refused and any(r.startswith(CONTROLS[case]) for r in reasons) and "boot-step armed" not in text,
            f"the boot step refused; its reasons: {'; '.join(reasons)}" if refused else
            f"no refusal of the boot step within {MEDIA_BOOT_WAIT} s (console-control-{case}.txt)"))
        self.verdict(result, f"{case}.no_installer", validation.check(
            STICK_FOUND not in text, "no line of the installer" if STICK_FOUND not in text else "the installer started"))
        # the refusal removed the crypt (its line), and the stick then offers the bundle without one (stale) or, its
        # authorization expired, refuses it and says it holds no crypt (#1236 review 5565, M3)
        dropped = f"{MARK} bundle {self.name}: its crypt was removed" in text
        removed = offered and dropped
        self.verdict(result, f"{case}.crypt_removed", validation.check(
            removed, "the refusal removed its crypt, and after the key the stick holds none for it" if removed else
            f"crypt removed by the refusal: {dropped}; after the key, none for it: {offered} "
            f"(console-control-{case}.txt)"))
        self.unchanged(case, before, self.slot_digests(vmid, ()))
        self.free_stick(self.name, vmid, up, case)

    # 4. Points 1 to 7 on the machine's stick.
    def handoff_flow(self, vmid, up, result):
        spec = self.spec
        before = self.slot_digests(vmid, ())
        self.boot_media("media", "live", spec["targets"][0], vmid, up)
        counted = {"at_start": self.tap(vmid)}
        live = Live(self, vmid, "main")
        try:
            self.drive(live, result)
            counted["at_the_boot_step"] = self.tap(vmid)
            self.install_from(live, vmid, result)
        finally:
            live.close()
            self.keep_live("main", live)
            result["network"] = counted
        # The card's tap is made at the VM's start: what it received from the guest since, over both live boots.
        sent = counted["at_the_boot_step"]["rx_packets"]
        self.verdict(result, "media.network_silent", validation.check(
            sent == 0, "the guest sent no frame over both live boots (the tap's rx_packets 0 at the boot step)"
            if sent == 0 else f"the guest sent {sent} frame(s) during its live boots: not read as silent"))
        self.stop_media(vmid, up)
        after = self.slot_digests(vmid, spec["installed"])
        for slot in spec["installed"]:
            self.verdict(result, f"install.{slot}.written", validation.changed_check(
                before[slot], after[slot], f"{slot}'s first 64 MiB"), stop=True)
        for slot in [OS_SLOT, *self.slots]:
            if slot not in spec["installed"]:
                self.verdict(result, f"excluded.{slot}.unchanged",
                             validation.unchanged_check(before[slot], after[slot], f"{slot} ({self.read[slot]})"))

    def drive(self, live, result):
        """The console driven as an operator would: its lines read, each screen looked at, the target changed (ext4)
        or its exchange refused, a target kept out and the undo (mirror), the host name typed, the handoff, q."""
        spec, name = self.spec, self.name
        booted = live.text(rf"{MARK} stick /dev/\S+ \(", MEDIA_BOOT_WAIT)
        self.verdict(result, "media.booted", validation.check(booted, "the launcher identified and mounted the stick "
                                                                      "it booted from" if booted else
                                                              f"no launcher line within {MEDIA_BOOT_WAIT} s"), stop=True)
        # identify() compared the partition GRUB's probe --part-uuid named (doku.partuuid=) with the stick's PROVLIVE:
        # the stick was mounted, so the signed GRUB has the probe (the lead's condition 5, comment 5510).
        self.verdict(result, "media.grub_part_uuid", validation.check(
            "names no doku.partuuid" not in live.console.transcript,
            "GRUB passed doku.partuuid= from probe --part-uuid; the launcher matched it to the stick"))
        discovered = live.text(rf"{MARK} observation \S+ kept on the stick", MEDIA_BOOT_WAIT)
        self.verdict(result, "media.discovered", validation.check(
            discovered, "the collector's observation kept on the stick" if discovered else "no observation line"),
            stop=True)
        if self.onsite:
            return self.drive_onsite(live, result)
        offered = live.text(rf"{MARK} bundle {re.escape(name)}: offered", SCREEN_WAIT)
        line = next((x for x in live.console.transcript.split("\n") if f"bundle {name}: offered" in x), "")
        self.verdict(result, "media.bundle_offered", validation.check(
            offered and NO_CREDENTIAL not in line, f"bundle {name} offered with its credential" if offered and
            NO_CREDENTIAL not in line else f"bundle {name} not offered with its credential: {line or 'no line'}"),
            stop=True)
        links = re.search(rf"{MARK} links, [^\n]*", live.console.transcript)
        result["links"] = observed.printable(links.group(0))[:300] if links else "not shown"
        if not live.shows(console_screens.FOOTERS[1][:40]):
            raise Failure(dv.EXIT_VERIFY, "the terminal interface did not show its first screen")
        self.shot(live, "1-hardware")
        reviewed = []
        for number, words in ((2, "c request a change for the controller"), (3, "Space management card"),
                              (5, console_screens.FOOTERS[5]), (6, "w write the session report")):
            live.key(str(number).encode(), str(number))
            reviewed.append((number, live.shows(words)))
            self.shot(live, str(number))
        self.verdict(result, "media.reviewed", validation.check(
            all(ok for _, ok in reviewed), "screens 1, 2, 3, 5 and 6 shown" if all(ok for _, ok in reviewed) else
            f"not shown: screen {', '.join(str(n) for n, ok in reviewed if not ok)}"))
        live.key(b"4", "4")
        live.shows(console_screens.FOOTERS[4][:30])
        self.shot(live, "4-storage")
        rows = json.loads((self.bundle / "input.json").read_text())["disks"]
        second = serial_of(spec["candidate"] or spec["targets"][1])
        row = next((i for i, d in enumerate(rows) if second in d["udev"].values()), None)
        if row is None:  # a Failure, never StopIteration, which would skip the teardown (round 3, finding 3)
            raise Failure(dv.EXIT_ERROR, f"the disk {second} is not in the bundle's input: no row to move to")
        for _ in range(row):
            live.key(DOWN, "Down")
        expected = self.plan
        if spec["candidate"]:
            changed = validation.changed_target(self.bundle, self.seen, second, self.now(), self.stick_value)
            live.key(b" ", "Space")
            shown = live.shows("The plan was recomputed")
            digests = re.search(r"digest ([0-9a-f]{8}) -> ([0-9a-f]{8})", " ".join(self.shot(live, "4-target").split()))
            expected, self.installed_document = changed.plan, changed.derived
            ok = shown and digests is not None and digests.groups() == (self.plan["digest"][:8], expected["digest"][:8])
            self.verdict(result, "media.target_changed", validation.check(ok, (
                f"the target moved to {spec['candidate']}; the plan recomputed {digests.group(1)} -> {digests.group(2)}"
                f", the run's own {expected['digest'][:8]}") if digests else "no recomputed plan shown"), stop=True)
        else:
            live.key(b" ", "Space")
            refused = live.shows("A mirror's targets are changed on the controller")
            self.shot(live, "4-exchange-refused")
            self.verdict(result, "media.exchange_refused", validation.check(
                refused, "a mirror's member is not exchanged on the console" if refused else "no refusal shown"))
            live.key(b"k", "k")
            kept = live.shows("is kept out")
            self.shot(live, "4-kept-out")
            self.verdict(result, "media.kept_out", validation.check(
                kept, f"{spec['targets'][1]} kept out: no plan" if kept else "the keeping was not shown"))
            live.key(b"u", "u")
            live.shows("Undone.")
            self.shot(live, "4-undone")
            self.installed_document = self.document
        live.key(b"6", "6")
        planned = live.shows(f"Plan       {expected['digest']}")
        self.shot(live, "6-plan")
        if not spec["candidate"]:
            self.verdict(result, "media.undone", validation.check(
                planned, "the undo restored the authorized set and its plan" if planned else
                "the plan screen shows another plan"))
        live.key(b"7", "7")
        live.shows("Type the host name to confirm")
        self.shot(live, "7-approval")
        for char in name:
            live.key(char.encode(), char)
        live.key(b"\r", "Enter")
        confirmed = live.shows(f"plan {expected['digest'][:12]}")
        self.shot(live, "7-confirmed")
        self.verdict(result, "media.confirmed", validation.check(
            confirmed, f"the host name typed: plan {expected['digest'][:12]} confirmed" if confirmed else
            "no confirmation of the expected plan shown"), stop=True)
        live.key(b"h", "h")
        handed = live.shows("HANDED OFF: q RESTARTS INTO THE INSTALLATION")
        self.shot(live, "7-handed-off")
        live.key(b"q", "q")
        self.verdict(result, "media.handed_off", validation.check(
            handed, "handed off; every screen says what q and x do" if handed else "no handoff shown"), stop=True)
        armed = live.text(rf"{MARK} boot-step armed: plan {expected['digest']}", MEDIA_BOOT_WAIT)
        self.verdict(result, "media.boot_step_armed", validation.check(
            armed, "the next boot's step checked the handoff and armed the installer, once" if armed else
            f"the boot step did not arm plan {expected['digest'][:12]} within {MEDIA_BOOT_WAIT} s"), stop=True)
        self.installed_plan = expected
        self.crypt_dropped = f"{MARK} bundle {self.name}: its crypt was removed" in live.console.transcript
        result["keys"] = list(live.keys)

    def reviewed_screens(self, live, result):
        reviewed = []
        for number, words in ((2, "c request a change for the controller"), (3, "Space management card"),
                              (5, console_screens.FOOTERS[5]), (6, "w write the session report")):
            live.key(str(number).encode(), str(number))
            reviewed.append((number, live.shows(words)))
            self.shot(live, str(number))
        self.verdict(result, "media.reviewed", validation.check(
            all(ok for _, ok in reviewed), "screens 1, 2, 3, 5 and 6 shown" if all(ok for _, ok in reviewed) else
            f"not shown: screen {', '.join(str(n) for n, ok in reviewed if not ok)}"))

    def cursor_on(self, live, serial, limit=12):
        """Down until the line under the cursor is the disk whose serial line names `serial` (two lines a disk);
        False at the end of the list."""
        for _ in range(limit):
            live.settle()  # the cursor's line is drawn before its serial line: half a screen would skip the disk
            lines = live.screen.text().split("\n")
            at = next((i for i, line in enumerate(lines) if line.startswith(" > ")), None)
            if at is not None and at + 1 < len(lines) and f"serial {serial} " in lines[at + 1] + " ":
                return True
            before = live.screen.text()
            live.key(DOWN, "Down")
            if not live.wait(lambda: live.screen.text() != before, SCREEN_WAIT):
                return False
        return False

    def drive_onsite(self, live, result):
        """The onsite group's console: the bundle offered for on-site selection; nothing preselected; scsi1 chosen by
        its serial, its one signature acknowledged, the card chosen; the host name alone refused, then the host name
        and the disk's short identity; the handoff, q."""
        name = self.name
        offered = live.text(rf"{MARK} bundle {re.escape(name)}: offered for on-site selection", SCREEN_WAIT)
        self.verdict(result, "media.bundle_offered", validation.check(
            offered, f"bundle {name} offered for on-site selection" if offered else f"bundle {name} not offered"),
            stop=True)
        links = re.search(rf"{MARK} links, [^\n]*", live.console.transcript)
        result["links"] = observed.printable(links.group(0))[:300] if links else "not shown"
        if not live.shows(console_screens.FOOTERS[1][:40]):
            raise Failure(dv.EXIT_VERIFY, "the terminal interface did not show its first screen")
        self.shot(live, "1-hardware")
        self.reviewed_screens(live, result)
        live.key(b"4", "4")
        live.shows(console_screens.FOOTERS[4][:30])
        text = self.shot(live, "4-storage")
        erase = [line for line in text.split("\n") if re.search(r"\sERASE\s", line)]
        hint = "nothing is preselected" in " ".join(text.split())
        self.verdict(result, "onsite.nothing_preselected", validation.check(
            not erase and hint, "no disk is the target until one is chosen" if not erase and hint else
            f"preselected: {erase[:1] or 'no hint shown'}"), stop=True)
        short_serial = f"drive-{ONSITE_SLOT}"  # the serial line shows ID_SERIAL_SHORT
        if not self.cursor_on(live, short_serial):
            raise Failure(dv.EXIT_VERIFY, f"the storage screen lists no disk with serial {short_serial}")
        live.key(b" ", "Space")
        chosen = live.shows("It holds 1 signature(s)")
        text = self.shot(live, "4-target")
        marked = next((line for line in text.split("\n") if line.startswith(" > ")), "")
        self.verdict(result, "onsite.target_chosen", validation.check(
            chosen and " ERASE " in marked, f"{ONSITE_SLOT} chosen, one signature to acknowledge" if chosen and
            " ERASE " in marked else f"not chosen: {observed.printable(marked.strip())[:120] or 'no cursor'}"), stop=True)
        live.key(b"a", "a")
        acknowledged = live.shows("Acknowledged for destruction: lvm2_member") and live.shows("1 of 1 acknowledged")
        self.shot(live, "4-acknowledged")
        self.verdict(result, "onsite.signature_acknowledged", validation.check(
            acknowledged, "its lvm2_member acknowledged (1 of 1)" if acknowledged else "no acknowledgement shown"),
            stop=True)
        live.key(b"3", "3")
        live.shows("Space management card")
        live.key(b" ", "Space")
        card = live.shows("Management card ->")
        self.shot(live, "3-card")
        self.verdict(result, "onsite.card_chosen", validation.check(
            card, "the wired card chosen as the management card" if card else "no card chosen"), stop=True)
        live.key(b"6", "6")
        live.shows("Plan       ")
        plan = re.search(r"Plan\s+([0-9a-f]{64})", self.shot(live, "6-plan"))
        if plan is None:
            raise Failure(dv.EXIT_VERIFY, "the plan screen shows no plan after the on-site choices")
        digest = plan.group(1)
        live.key(b"7", "7")
        live.shows("the disk's short identity")
        prompt = re.search(r"short identity (\S+), Esc", " ".join(self.shot(live, "7-approval").split()))
        short = prompt.group(1) if prompt else None
        for char in name:
            live.key(char.encode(), char)
        live.key(b"\r", "Enter")
        refused = live.shows("That is not the host name and the disk's short identity")
        self.shot(live, "7-host-name-alone")
        self.verdict(result, "onsite.short_identity_required", validation.check(
            refused and short == short_serial[-6:], f"the host name alone refused; the prompt names {short}" if
            refused and short == short_serial[-6:] else f"the prompt names {short}; the host name alone "
                                                        f"{'refused' if refused else 'not refused'}"), stop=True)
        for char in f"{name} {short}":
            live.key(char.encode(), char)
        live.key(b"\r", "Enter")
        confirmed = live.shows(f"plan {digest[:12]}")
        self.shot(live, "7-confirmed")
        self.verdict(result, "media.confirmed", validation.check(
            confirmed, f"the host name and {short} typed: plan {digest[:12]} confirmed" if confirmed else
            "no confirmation shown"), stop=True)
        live.key(b"h", "h")
        handed = live.shows("HANDED OFF: q RESTARTS INTO THE INSTALLATION")
        self.shot(live, "7-handed-off")
        live.key(b"q", "q")
        self.verdict(result, "media.handed_off", validation.check(
            handed, "handed off; every screen says what q and x do" if handed else "no handoff shown"), stop=True)
        armed = live.text(rf"{MARK} boot-step armed: plan {digest}", MEDIA_BOOT_WAIT)
        self.verdict(result, "media.boot_step_armed", validation.check(
            armed, "the next boot's step checked the handoff and armed the installer, once" if armed else
            f"the boot step did not arm plan {digest[:12]} within {MEDIA_BOOT_WAIT} s"), stop=True)
        self.handed_digest = digest
        self.crypt_dropped = f"{MARK} bundle {self.name}: its crypt was removed" in live.console.transcript
        result["keys"] = list(live.keys)

    def used_handoff(self, result):
        """The onsite group: the handoff the console made, read back from the stick (READ_USED): the plan the boot step
        armed, bound to scsi1 alone, and its input, whose plan the installation result names."""
        out = self.root_ok("the stick's used handoff was not read", "used read", validation.READ_USED)
        used = validation.used_of(out)
        (entry,) = used.values() if len(used) == 1 else (None,)
        plan, document = (entry or {}).get("plan"), (entry or {}).get("input")
        bound = (plan or {}).get("bound", {}).get("target_disks")
        ok = (isinstance(plan, dict) and plan.get("digest") == self.handed_digest and isinstance(bound, list)
              and [x.get("value") for x in bound] == [serial_of(ONSITE_SLOT)]
              and isinstance(document, dict) and document.get("host", {}).get("hostname") == self.name)
        self.verdict(result, "onsite.plan_recovered", validation.check(ok, (
            f"used/ holds the plan {plan['digest'][:12]} the boot step armed, its target {ONSITE_SLOT} alone")
            if ok else f"{len(used)} used handoff(s); plan {(plan or {}).get('digest', 'none')[:12]}, target {bound}"),
            stop=True)
        self.installed_plan, self.installed_document = plan, document

    def install_from(self, live, vmid, result):
        started, failure = self.d.clock(), None
        while self.d.proxmox.vm_status(dv.NODE, vmid).get("status") != "stopped":
            if self.installed.port_open(self.ip):
                failure = f"{self.ip}:22 answered after about {int(self.d.clock() - started)} s: a disk booted"
                break
            if self.d.clock() > started + INSTALL_WAIT:
                failure = f"VM {vmid} still running after {INSTALL_WAIT} s"
                break
            live.pump(5)
        text = live.console.transcript
        result["install_seconds"] = int(self.d.clock() - started)
        self.verdict(result, "install.iso_found", validation.check(
            STICK_FOUND in text, f"the console {'showed' if STICK_FOUND in text else 'did not show'} {STICK_FOUND!r}"))
        self.verdict(result, "install.powered_off", validation.check(
            failure is None, failure or f"powered off after about {result['install_seconds']} s"), stop=True)

    # 5. Points 8 and 9.
    def media_first_boot(self, vmid, up, result):
        """The installed system's first boot with the stick attached (its first-boot step writes its report onto the
        stick): the key it shows on the network; the ACPI power button once the step had the time to run."""
        self.boot_media("media", "attached", self.spec["installed"][0], vmid, up)
        self.wait_port(self.ip, "the installed system's first boot")
        key = ""
        for _ in range(6):
            key = self.installed.keyscan(self.ip)
            if key:
                break
            self.d.sleep(10)
        self.d.sleep(FIRST_BOOT_SETTLE)
        self.own(self.name, up)
        self.host.script("powerdown", vmid, up["lease"])
        self.wait_stopped(vmid, SHUTDOWN_WAIT, "the installed system's shutdown")
        self.stop_media(vmid, up)
        self.verdict(result, "media.first_boot", validation.check(
            bool(key), "the installed system's first boot, the stick attached, showed its host key" if key else
            "no host key shown at the first boot"), stop=True)
        return key

    def read_offline(self, vmid, up, result):
        self.own(self.name, up)
        if self.onsite:  # the stick attached: what the console handed off is read back from it (used_handoff)
            self.boot_media("media", "attached", OS_SLOT, vmid, up)
        else:
            self.host.script("boot-disk", vmid, up["lease"], OS_SLOT)
        self.debian_up("the Debian system after the installation")
        targets = [by_id({"serial": serial_of(s)}) for s in self.spec["installed"]]
        if self.zfs:
            self.verdict(result, "installed.mirror", validation.mirror_check(self.listing("installed", "after"),
                                                                             list(self.spec["installed"])))
            code, out, err = self.guest.root(self.ip, validation.READ_INSTALLED_ZFS, *targets, timeout=900)
        else:
            code, out, err = self.guest.root(self.ip, validation.READ_INSTALLED, *targets, timeout=900)
        found = validation.installed_of(out)
        write_private(self.work / "installed-offline.txt", out)
        if code != 0 or found is None:
            raise Failure(dv.EXIT_VERIFY, f"the installed system was not read from its disk (exit {code}): "
                                          f"{observed.printable(err.strip()[-300:])}")
        if self.onsite:
            self.used_handoff(result)
        self.power_off(self.ip)
        self.wait_stopped(vmid, STOP_WAIT, "the Debian system's power-off")
        if self.onsite:
            self.stop_media(vmid, up)
        return found

    def media_ssh(self, vmid, up, result):
        """The installed system's second boot (without the stick), as root over SSH with the pinned key: the
        verification's commands, the report's files as the first-boot step read them, the first-boot units."""
        self.own(self.name, up)
        self.host.script("boot-disk", vmid, up["lease"], self.spec["installed"][0])
        self.wait_port(self.ip, "the installed system's second boot")
        state = self.retried(lambda: self.installed.root(self.ip, "systemctl is-system-running --wait || true",
                                                         timeout=600), "the installed system over SSH")
        seen = {"state": state.strip()}
        for key, command in {**installation.VERIFY_COMMANDS, "keys": validation.private_key_scan_command()}.items():
            seen[key] = self.installed.root(self.ip, command, timeout=1800)[1]
        seen["passwords"] = self.installed.root(self.ip, validation.password_scan_command(),
                                                data=self.password.encode() + b"\n", timeout=1800)[1]
        facts = validation.report_facts_of(self.installed.root(self.ip, validation.report_facts_command(),
                                                               timeout=120)[1])
        units = self.installed.root(self.ip, FIRST_BOOT_UNITS, timeout=120)[1]
        write_private(self.work / "installed-ssh.json", json.dumps(seen, indent=1) + "\n")
        write_private(self.work / "installed-first-boot-units.txt", units)
        result["first_boot_units"] = [observed.printable(x)[:200] for x in units.split("DOKU-STICK-STEP")[0].splitlines()
                                      if x.startswith(("DOKU-UNIT", "Id=", "ActiveState=", "Result=", "Before=",
                                                       "before "))][:40]
        result["stick_step"] = [observed.printable(x)[:200] for x in
                                units.split("DOKU-STICK-STEP", 1)[-1].strip().splitlines()][:10]
        self.ssh_seen = seen
        self.report_bytes = validation.first_boot_report_bytes(facts) if len(facts) == len(validation.REPORT_FACTS) \
            else None
        self.installed.root(self.ip, "systemctl poweroff", timeout=60)  # the connection may drop: the VM's state decides
        self.wait_stopped(vmid, SHUTDOWN_WAIT, "the installed system's power-off")

    # 6. Points 10 and 11.
    def result_boot(self, vmid, up, result):
        """A live boot of the stick after the installation, ahead of the installed disk: the report read back, the
        machine's used/ handoff named and no bundle offered, no boot step, no installer, no disk written."""
        before = self.slot_digests(vmid, self.spec["installed"])
        self.boot_media("media", "live", self.spec["installed"][0], vmid, up)
        live = Live(self, vmid, "result-boot")
        try:
            reached = live.text(rf"{MARK} bundles: {re.escape(INSTALLED_HERE)} \(used/", MEDIA_BOOT_WAIT)
            if live.shows(console_screens.FOOTERS[1][:40]):
                self.shot(live, "result-boot")
            live.key(b"q", "q")
            live.text(rf"{MARK} nothing handed off", SCREEN_WAIT)
            self.wait_stopped(vmid, LIVE_STOP_WAIT, "the live system's power-off after the result was read",
                              detail=lambda: f"the console's last line: {live.last_line()} (console-result-boot.txt)")
        finally:
            live.close()
            text = self.keep_live("result-boot", live)
        self.stop_media(vmid, up)
        shown = validation.results_shown(text)
        result["results_shown"] = {k: list(v) for k, v in shown.items()}
        mine = [v for k, v in shown.items() if k.startswith(f"{self.name}-")]
        digest = hashlib.sha256(self.report_bytes).hexdigest() if self.report_bytes else None
        same = len(mine) == 1 and digest is not None and mine[0][2] == digest
        self.verdict(result, "media.result_recovered", validation.check(same, (
            f"one report of {self.name} on the stick; its SHA-256 is the one the installed system's files give" if same
            else f"{len(mine)} report(s) of {self.name} on the stick ({', '.join(v[2][:16] for v in mine) or 'none'}); "
                 f"the installed system's files give {digest[:16] if digest else 'nothing'}")))
        self.claimed = installation.read_report(json.loads(self.report_bytes)) if same else None
        self.verdict(result, "media.safe_reboot", validation.check(
            reached, "the live system came up with the stick ahead of the installed disk" if reached else
            "no launcher line naming this machine's used/ handoff"))
        quiet = "boot-step" not in text and STICK_FOUND not in text
        self.verdict(result, "media.no_second_installation", validation.check(
            quiet, "no handoff in force, no installer" if quiet else "a boot step or the installer ran"))
        removed = self.crypt_dropped and INSTALLED_HERE in text
        self.verdict(result, "media.crypt_removed", validation.check(
            removed, "the boot step removed the bundle's crypt, and the stick offers no bundle to the machine it "
            "installed" if removed else f"crypt removed at the boot step: {self.crypt_dropped}; the launcher "
            f"{'said' if INSTALLED_HERE in text else 'did not say'} {INSTALLED_HERE!r}"))
        self.unchanged("safe", before, self.slot_digests(vmid, self.spec["installed"]))

    def installation_result(self, result):
        """The doku.installation-result/1 of the plan the console handed off, from the package's producer."""
        checks = {n: c for n, c in result["checks"].items() if n.startswith(INSTALLATION_CHECKS + ("stick.",))}
        made = installation.build(self.installed_plan, self.installed_document, self.ssh_seen, checks)
        write_private(self.work / "installation-result.json", json.dumps(made, indent=1, sort_keys=True) + "\n")
        result["installation_result"] = {"status": made["status"], "file": "installation-result.json"}

    def body(self, result, name, vmid, ip, up):
        self.result, self.name, self.ip, self.vmid_now = result, name, ip, vmid
        self.installed.known_hosts = self.work / "installed_known_hosts"
        self.password = base64.urlsafe_b64encode(os.urandom(24)).decode().rstrip("=")
        self.stage_settings = self.settings_path
        if self.zfs:  # the mirror's profile is the storage-protection runs' own
            self.protection_path = self.stage_settings = self.work / "settings-storage-protection.yaml"
            write_private(self.protection_path, yaml.safe_dump(validation.protection_settings(
                yaml.safe_load(Path(self.settings_path).read_text())), sort_keys=False))
        self.tools_ready(result)
        source, live = self.tools.source_iso(self.settings), self.tools.live_iso(self.settings)
        release_dir = bootstrap.private_dir(self.work / "release")
        self.tools.stage(["release", "--settings", self.settings_path, "--workdir", release_dir, "--source-iso",
                          source], self.password)
        self.made = {"stage_dir": release_dir, "input": None, "release": release_dir / "release", "live": live,
                     "name": name}
        self.media_stick("universal", [])
        self.put_media("universal", vmid, up)
        self.kept_disks(vmid, up, result)
        self.boot_media("universal", "attached", OS_SLOT, vmid, up)
        self.debian_up("the Debian system with the stick attached")
        self.usb_ready(result)
        self.root_ok(f"{OLD_STICK_SLOT} was not wiped", "wiped", validation.WIPE, OLD_STICK_SLOT, timeout=1800)
        if self.onsite:
            self.old_installation(result)
        self.seen = self.observe(ip)
        if self.onsite:
            self.verdict(result, "onsite.old_installation", validation.signature_seen_check(
                self.seen, serial_of(ONSITE_SLOT), "lvm2_member"), stop=True)
        sticks_seen = [d for d in self.seen["storage"] if d.get("kind") == "usb" and d.get("removable") is True]
        self.power_off(ip)
        self.wait_stopped(vmid, STOP_WAIT, "the Debian system's power-off")
        self.stop_media(vmid, up)
        self.verdict(result, "media.stick_seen", validation.check(
            len(sticks_seen) == 1, f"{len(sticks_seen)} removable USB disk(s) in the observation: the stick's"),
            stop=True)
        self.stick_value = next((sticks_seen[0]["udev"][k] for k in observed.FILTER_KEYS
                                 if sticks_seen[0]["udev"].get(k)), None)
        if self.stick_value is None:  # round 3, finding 3
            raise Failure(dv.EXIT_ERROR, "the stick in the observation has no udev identity (serial or WWN)")
        self.free_stick(name, vmid, up, "universal")
        (self.media_plan_onsite if self.onsite else self.media_plan)(result)
        self.media_stick("media", [self.bundle])
        self.put_media("media", vmid, up)
        for case in () if self.onsite else ("stale", "expired"):  # point 12 is the ext4 group's
            self.control(case, vmid, up, result)
        self.handoff_flow(vmid, up, result)
        pinned = self.media_first_boot(vmid, up, result)
        offline = self.read_offline(vmid, up, result)
        self.verdict(result, "installed.host_key_pinned", validation.host_key_check(pinned, offline["keys"]), stop=True)
        self.verdict(result, "installed.login_screen", validation.login_screen_check(offline["report"].get("issue"),
                                                                                     pinned))
        self.installed.pin(ip, pinned)
        self.media_ssh(vmid, up, result)
        self.result_boot(vmid, up, result)
        checks = installation.verification(self.installed_document, self.ssh_seen, pinned, claimed=self.claimed)
        if self.claimed is None:
            checks["stick.report_agrees"] = validation.check(False, "the stick's report was not recovered")
        for check_name, found in checks.items():
            self.verdict(result, check_name, found)
        self.verdict(result, "installed.first_boot_once", validation.once_check(offline["report"].get("done"),
                                                                                self.ssh_seen["done"]))
        self.verdict(result, "kept.unclean_at_the_end", validation.unchanged_check(
            self.kept_before[UNCLEAN_SLOT], self.slot_digests(vmid, self.spec["installed"])[UNCLEAN_SLOT],
            f"{UNCLEAN_SLOT}, left unclean, through every boot of the run"))
        self.installation_result(result)
        self.free_stick(name, vmid, up, "media")

    def report(self, result):
        lines = [f"# Single media, group {self.group} (#1236 increment 3)", "", "| point | shown by | outcome |",
                 "|---|---|---|"]
        for point in self.points:
            entry = (result.get("points") or {}).get(point) or {}
            names = entry.get("checks", [])
            outcome = "passed" if entry.get("ok") else "not shown" if not names else "failed"
            lines.append(f"| {point} | {', '.join(f'`{c}`' for c in names) or '-'} | {outcome} |")
        network = result.get("network") or {}
        lines += ["", f"- links: {result.get('links', 'not shown')}",
                  f"- the VM's card (its tap's counters): at the start {network.get('at_start')}, at the boot step "
                  f"{network.get('at_the_boot_step')}",
                  "- controls: " + ("; ".join(f"{c}: {' / '.join(v['reasons']) or 'no reason shown'}"
                                              for c, v in (result.get("controls") or {}).items()) or "none ran"),
                  f"- old stick on {OLD_STICK_SLOT}: {', '.join(result.get('old_stick_labels') or []) or 'not made'}",
                  f"- results read back at the next live boot: {result.get('results_shown', 'none')}",
                  f"- Proxmox's first-boot units and what waits for them: "
                  f"{'; '.join(result.get('first_boot_units') or []) or 'not read'}",
                  f"- the stick step's log: {'; '.join(result.get('stick_step') or []) or 'not read'}",
                  f"- keys typed: {' '.join(result.get('keys') or []) or 'none'}",
                  f"- screens: {', '.join(result.get('screens') or []) or 'none'}", "", "**Checks**", ""]
        for name, found in result["checks"].items():
            lines.append(f"- {'ok' if found['ok'] else 'FAILED'} `{name}`: {found['detail']}")
        for case, seen in (result.get("console_seen") or {}).items():
            lines.append(f"- console {case}: " + ("; ".join(f"`{line}`" for line in seen[:20]) or "no line of interest"))
        if result.get("installation_result"):
            written = json.loads((self.work / result["installation_result"]["file"]).read_text())
            lines += [""] + installation.summary(written)
        lines += ["", f"Status: {result.get('status')}; error: {result.get('error')}",
                  f"Teardown: {result.get('teardown')}", f"Leftovers on the host: {self.leftovers_seen}"]
        return "\n".join(lines) + "\n"


def write_private(path, text):
    dv.write_private(path, text)


# ── Entry point ─────────────────────────────────────────────────────────────────────────────────────────────────


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state-dir", default=str(ROOT / ".local/disposable"))
    parser.add_argument("--work-dir", default=str(WORK))
    parser.add_argument("--pve-endpoint", default=os.environ.get("DISPOSABLE_PVE_ENDPOINT", f"https://{dv.NODE_ADDRESS}:8006/"))
    parser.add_argument("--cafile", default=os.environ.get("PVE_CA_FILE") or None)
    parser.add_argument("--metrics-url", default=os.environ.get("DISPOSABLE_METRICS_URL", dv.job_metrics.VICTORIAMETRICS_URL))
    parser.add_argument("--known-hosts", default=os.environ.get("KNOWN_HOSTS", str(Path.home() / ".ssh/known_hosts")))
    parser.add_argument("--lock-timeout", type=int, default=300)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("live-discovery", "install", STICK_MACHINE, PROTECT_MACHINE, MEDIA_MACHINE):
        run = sub.add_parser(command)
        run.add_argument("--owner", required=True)
        run.add_argument("--ttl", default="24h")
        run.add_argument("--ssh-public-key-file", default=str(Path.home() / ".ssh/id_ed25519.pub"))
        run.add_argument("--keep-on-failure", action="store_true")
        if command == PROTECT_MACHINE:
            run.add_argument("--group", required=True, choices=list(PROTECT_GROUPS))
        if command == MEDIA_MACHINE:
            run.add_argument("--group", required=True, choices=list(MEDIA_GROUPS))
        if command == "live-discovery":
            run.add_argument("--extra-parameters", default="")
        else:
            run.add_argument("--download", action="store_true", help="fetch the official ISO (and the live image for "
                                                                     "single-stick) when it is not cached")
    return parser.parse_args(argv)


def execute(args, deps, host, guest, installed=None, tools=None):
    if not dv.OWNER_RE.match(args.owner):
        raise Failure(dv.EXIT_GUARD, "--owner: letters, digits and . _ @ - only, at most 64 characters")
    if not dv.TTL_RE.match(args.ttl) or dv.ttl_seconds(args.ttl) > dv.ttl_seconds(dv.MAX_TTL):
        raise Failure(dv.EXIT_GUARD, f"--ttl: hours or days, at most {dv.MAX_TTL}")
    key_file = Path(args.ssh_public_key_file)
    key = key_file.read_text().strip() if key_file.is_file() else ""
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]+=*( [^\r\n]*)?", key):
        raise Failure(dv.EXIT_GUARD, f"no Ed25519 public SSH key (ssh-ed25519 AAAA… [comment]) in {key_file}")
    try:
        settings = bootstrap.load_settings(SETTINGS)
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        if args.command in ("install", STICK_MACHINE, PROTECT_MACHINE, MEDIA_MACHINE):
            kind = {"install": Installation, STICK_MACHINE: SingleStick, PROTECT_MACHINE: StorageProtection,
                    MEDIA_MACHINE: SingleMedia}[args.command]
            extra = {"group": args.group} if args.command in (PROTECT_MACHINE, MEDIA_MACHINE) else {}
            work = Path(args.work_dir) / (f"{args.command}-{args.group}-{stamp}" if extra else f"{args.command}-{stamp}")
            run = kind(dv.Workflow(deps, args.pve_endpoint), host, guest, installed or Installed(),
                       tools or Tools(args.download), settings, Path(discovery.__file__).read_bytes(), work, args.owner,
                       args.ttl, key, keep_on_failure=args.keep_on_failure, lock_timeout=args.lock_timeout, **extra)
            return run.run()
        run = LiveDiscovery(dv.Workflow(deps, args.pve_endpoint), host, guest, settings,
                            Path(discovery.__file__).read_bytes(), Path(args.work_dir) / f"{MACHINE}-{stamp}", args.owner,
                            args.ttl, key, extra=args.extra_parameters, keep_on_failure=args.keep_on_failure,
                            lock_timeout=args.lock_timeout)
    except bootstrap.Refused as error:
        raise Failure(dv.EXIT_GUARD, str(error)) from None
    return run.run()


def main(argv=None, deps=None, host=None, guest=None, installed=None, tools=None):
    args = parse(argv)
    try:
        if deps is None:
            deps = dv.Deps(dv.Runner(), dv.Proxmox(args.pve_endpoint, args.cafile), dv.Metrics(args.metrics_url),
                           args.state_dir, args.known_hosts, doku_netbox=dv.tool("doku-netbox", "DISPOSABLE_DOKU_NETBOX"),
                           tofu=os.environ.get("TOFU", "tofu"), ansible=dv.tool("ansible-playbook", "DISPOSABLE_ANSIBLE_PLAYBOOK"))
        code, result = execute(args, deps, host or Host(), guest or Guest(args.known_hosts), installed, tools)
    except (dv.Failure, *dv.TOOL_ERRORS) as error:
        failure = dv.as_failure(error)
        log(f"FAILED: {failure}")
        code, result = failure.code, {"action": args.command, "status": "failed", "error": str(failure), "exit_code": failure.code}
    print(json.dumps(result, indent=2, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
