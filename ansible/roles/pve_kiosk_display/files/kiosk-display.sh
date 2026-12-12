#!/bin/bash
# Proxmox hookscript of the kiosk VM (#465; docs/architecture/kiosk-display.md, "Hand-over at VM start"). Installed by
# the role pve_kiosk_display on pve-lab as local:snippets/kiosk-display.sh; Proxmox calls it with <vmid> <phase>.
#
# pre-start:  only when the VM's configuration passes the display mapping (hostpci … mapping=kiosk-display): detach
#             the host's text console from the framebuffer, then unbind each listed device (the adapter and its audio
#             function, /etc/kiosk-display/devices) from its host driver. Proxmox binds them to vfio-pci itself. What
#             was unbound is recorded under /run/kiosk-display, so a failure part-way gives back what was taken.
# post-stop:  give back what pre-start recorded: unbind from vfio-pci, bind the recorded host driver, reattach the
#             console. Nothing recorded (the VM ran without the mapping, or the host rebooted since): nothing to do.
# Every other phase, and a VM without the mapping: exit 0 without touching anything.
#
# Whether amdgpu takes the adapter back after a guest used it (it has no function-level reset) is the trial's
# question, not a promise: if the bind fails the host keeps no console until its next boot, which is logged and
# otherwise harmless (SSH stays the remote path). The test (tests/kiosk.py) runs this against a fake sysfs.
set -u
vmid="${1:?vmid}"
phase="${2:?phase}"
SYSFS="${KIOSK_SYSFS:-/sys}"
CONF="${KIOSK_CONF:-/etc/kiosk-display}"
RUN="${KIOSK_RUN:-/run/kiosk-display}"
LOG="${KIOSK_LOG:-/var/log/kiosk-display-hook.log}"
QM="${KIOSK_QM:-qm}"
MAPPING="${KIOSK_MAPPING:-kiosk-display}"

log() { printf '%s vm %s %s: %s\n' "$(date -u +%FT%TZ)" "$vmid" "$phase" "$*" >>"$LOG"; }

consoles() {  # the virtual consoles bound to a framebuffer (fbcon), the ones that hold the adapter
  local c
  for c in "$SYSFS"/class/vtconsole/vtcon*; do
    [ -e "$c/name" ] && grep -q "frame buffer" "$c/name" && echo "$c"
  done
}

give_back() {
  local dev drv c
  if [ -f "$RUN/drivers" ]; then
    while read -r dev drv; do
      [ -n "$dev" ] || continue
      if [ -e "$SYSFS/bus/pci/devices/$dev/driver" ]; then
        echo "$dev" >"$SYSFS/bus/pci/devices/$dev/driver/unbind" 2>/dev/null || log "could not unbind $dev from its current driver"
      fi
      if echo "$dev" >"$SYSFS/bus/pci/drivers/$drv/bind" 2>/dev/null; then
        log "$dev given back to $drv"
      else
        log "$dev: $drv did not take it back (no reset of the adapter): the host has no console until it reboots"
      fi
    done <"$RUN/drivers"
    rm -f "$RUN/drivers"
  fi
  if [ -f "$RUN/consoles" ]; then
    while read -r c; do
      [ -n "$c" ] && { echo 1 >"$c/bind" 2>/dev/null || log "could not reattach $c"; }
    done <"$RUN/consoles"
    rm -f "$RUN/consoles"
  fi
}

case "$phase" in
  pre-start)
    if ! "$QM" config "$vmid" 2>/dev/null | grep -Eq "^hostpci[0-9]+: .*mapping=$MAPPING(,|$)"; then
      exit 0
    fi
    if [ ! -r "$CONF/devices" ]; then
      log "no $CONF/devices: refusing to start with the display mapping"
      exit 1
    fi
    mkdir -p "$RUN"
    : >"$RUN/drivers"
    : >"$RUN/consoles"
    for c in $(consoles); do
      if echo 0 >"$c/bind" 2>/dev/null; then echo "$c" >>"$RUN/consoles"; log "detached $c"; else log "could not detach $c"; give_back; exit 1; fi
    done
    while read -r dev; do
      case "$dev" in ''|\#*) continue ;; esac
      if [ ! -e "$SYSFS/bus/pci/devices/$dev" ]; then
        log "$dev is not on this host: refusing to start"; give_back; exit 1
      fi
      if [ -e "$SYSFS/bus/pci/devices/$dev/driver" ]; then
        drv="$(basename "$(readlink "$SYSFS/bus/pci/devices/$dev/driver")")"
        [ "$drv" = vfio-pci ] && continue
        if echo "$dev" >"$SYSFS/bus/pci/devices/$dev/driver/unbind"; then
          echo "$dev $drv" >>"$RUN/drivers"; log "$dev unbound from $drv"
        else
          log "$dev: could not unbind from $drv"; give_back; exit 1
        fi
      fi
    done <"$CONF/devices"
    ;;
  post-stop)
    give_back
    ;;
esac
exit 0
