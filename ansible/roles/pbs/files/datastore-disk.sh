#!/bin/bash
# Decides whether the datastore disk may be formatted (role pbs, TASK-066). Run by Ansible on the server; changes
# nothing. Usage: datastore-disk.sh <disk> <label> <filesystem> <bytes>
# Prints {"disk": …, "bytes": …, "state": "empty" | "ours"} and exits 0, or says why on standard error and exits 1:
#   - the disk is the system disk, or any disk the root filesystem lives on (through LVM, partitions, …);
#   - its size is not exactly <bytes>, the zvol's (the wrong disk);
#   - it could not be read or probed (an error is never taken for "nothing found");
#   - it carries anything (filesystem, partition table, RAID or LVM signature) but this role's own filesystem.
# "empty" needs both probes to agree: blkid -p (exit 2, nothing on standard error) and wipefs (no signature listed).
set -euo pipefail

refuse() { echo "datastore disk: $*; nothing formatted" >&2; exit 1; }

[ "$#" -eq 4 ] || refuse "usage: $0 <disk> <label> <filesystem> <bytes>"
disk="$(readlink -f "$1")" || refuse "$1 does not resolve to a device"
label="$2" fstype="$3" expected="$4"
case "$expected" in ''|*[!0-9]*) refuse "the expected size '$expected' is not a number of bytes";; esac
name="$(basename "$disk")"

bytes="$(blockdev --getsize64 "$disk" 2>/dev/null)" || refuse "the size of $disk cannot be read"
root="$(readlink -f "$(findmnt -no SOURCE /)")" || refuse "the root filesystem's device cannot be found"
# Raw, inverse dependencies of the root device: one "NAME TYPE" line per device, down to the disks under it
# (pbs-root lvm / vda3 part / vda disk). The tree form (lsblk -nso NAME) prints glyphs and cannot be compared.
system_disks="$(lsblk -rnso NAME,TYPE "$root" | awk '$2 == "disk" {print $1}')"
[ -n "$system_disks" ] || refuse "no disk found under the root filesystem $root"
for system in $system_disks; do
  [ "$system" != "$name" ] || refuse "$disk is the system disk"
done
[ "$bytes" -eq "$expected" ] || refuse "$disk has $bytes bytes, not the $expected of the datastore zvol: not the datastore disk"

errors="$(mktemp)"
trap 'rm -f "$errors"' EXIT
rc=0
probe="$(blkid -p -o export "$disk" 2>"$errors")" || rc=$?
if [ "$rc" -eq 2 ] && [ ! -s "$errors" ]; then
  signatures="$(wipefs --noheadings --output TYPE "$disk" 2>/dev/null)" || refuse "wipefs cannot read $disk"
  [ -z "$signatures" ] || refuse "$disk carries $(echo "$signatures" | tr '\n' ' ')(wipefs) though blkid found nothing"
  state=empty
elif [ "$rc" -eq 0 ]; then
  if printf '%s\n' "$probe" | grep -qx "TYPE=$fstype" && printf '%s\n' "$probe" | grep -qx "LABEL=$label"; then
    state=ours
  else
    refuse "$disk already carries $(printf '%s' "$probe" | tr '\n' ' '); not this role's filesystem: inspect it by hand"
  fi
else
  refuse "$disk could not be probed (blkid exit $rc: $(head -c 200 "$errors"))"
fi
printf '{"disk": "%s", "bytes": %s, "state": "%s"}\n' "$disk" "$bytes" "$state"
