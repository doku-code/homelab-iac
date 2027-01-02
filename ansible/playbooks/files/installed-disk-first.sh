#!/bin/sh
# On a newly installed Proxmox VE host: its own disk first in the firmware's boot order (operator, 2027-01-02).
# `set` puts the entry of the mounted EFI partition first and starts it once more at the next restart, so the host comes
# back even if the firmware drops the order; `check`, after that restart, says whether the order was kept.
set -eu
part=$(lsblk -rno PARTUUID "$(findmnt -no SOURCE /boot/efi)")
entry=$(efibootmgr | grep -iE "^Boot[0-9A-F]{4}\*? .*GPT,$part," | grep -iF '\EFI\PROXMOX\' | sed -E 's/^Boot([0-9A-F]{4}).*/\1/')
[ "$(printf '%s\n' "$entry" | grep -c .)" = 1 ] || { echo "expected one boot entry for the installed disk, found: ${entry:-none}" >&2; exit 1; }
order=$(efibootmgr | sed -n 's/^BootOrder: //p')
case $1 in
set)
  [ "${order%%,*}" = "$entry" ] && { echo "already first"; exit 0; }
  rest=$(printf '%s' "$order" | tr , '\n' | grep -v "^$entry$" | paste -sd, -)
  efibootmgr -q -o "$entry${rest:+,$rest}"
  efibootmgr -q -n "$entry"
  echo "changed" ;;
check)
  [ "${order%%,*}" = "$entry" ] || { echo "the firmware put back its own order: put the installed disk first by hand, in its setup" >&2; exit 1; } ;;
*) exit 2 ;;
esac
