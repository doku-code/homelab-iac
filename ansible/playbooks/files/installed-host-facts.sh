#!/bin/sh
# On a newly installed Proxmox VE host, read-only (#1237, make provisioning-finish): what the finish command compares with
# the approved input, one fact per line. The disk of a partition is asked with -d: without it, lsblk -no PKNAME prints
# a line per child too, and the wrong one when the partition holds LVM.
set -eu
printf 'serial=%s\n' "$(cat /sys/class/dmi/id/product_serial 2>/dev/null || true)"
printf 'uuid=%s\n' "$(cat /sys/class/dmi/id/product_uuid 2>/dev/null || true)"
printf 'boot_id=%s\n' "$(cat /proc/sys/kernel/random/boot_id)"
efi=$(findmnt -no SOURCE /boot/efi || true)
[ -z "$efi" ] || printf 'efi_disk=%s\n' "$(lsblk -ndo PKNAME "$efi")"
# Every disk under the root file system, through LVM or not (the inverse tree, -s, ends at the disks).
for disk in $(lsblk -nrso NAME,TYPE "$(findmnt -no SOURCE /)" | awk '$2 == "disk" { print $1 }' | sort -u); do
  printf 'root_disk=%s\n' "$disk"
done
for disk in $(lsblk -ndro NAME,TYPE | awk '$2 == "disk" { print $1 }'); do
  udevadm info --query=property --name="/dev/$disk" | sed -n "s/^\(ID_SERIAL\|ID_SERIAL_SHORT\|ID_WWN\)=/disk $disk \1=/p"
done
if [ -e /etc/pve/corosync.conf ] || [ -e /etc/corosync/corosync.conf ]; then echo cluster=member; else echo cluster=none; fi
