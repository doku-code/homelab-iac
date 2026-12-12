#!/bin/bash
# Proxmox hookscript of the kiosk VM (#465; docs/architecture/kiosk-display.md). Installed by the role
# pve_kiosk_display on pve-lab as local:snippets/kiosk-display.sh; Proxmox calls it with <vmid> <phase>.
#
# pre-start:  only when the VM's configuration passes the display mapping (hostpci… mapping=kiosk-display): detach the
#             host's framebuffer text consoles, then unbind each device of /etc/kiosk-display/devices from its host
#             driver, in the file's order (the audio function first, then the adapter). Proxmox binds them to vfio-pci
#             itself. What was taken is added to the record under /run/kiosk-display, never truncated: a start that
#             failed after this hook (Proxmox runs no post-stop then) leaves the devices on vfio-pci and the record
#             intact, and the next pre-start finds them there and keeps it. A failure inside this hook gives back what
#             this run took (the guest never used it).
# post-stop:  by default leaves the devices on vfio-pci and the record as it is, and logs it: the adapter has no
#             function-level reset, and amdgpu initialising a GPU a guest used may hang the host's kernel; the console
#             comes back at the next planned reboot of pve-lab. Only with /etc/kiosk-display/rebind present (or
#             KIOSK_REBIND=yes for a manual run) does it give back, in reverse order: unbind from vfio-pci, bind the
#             recorded driver, reattach the recorded consoles.
# Manual give-back (after a failed start, or to try the rebind once):
#   KIOSK_REBIND=yes /var/lib/vz/snippets/kiosk-display.sh <vmid> post-stop
# Every other phase, and a VM without the mapping: exit 0 without touching anything.
# The test (tests/kiosk-vm.py) runs this against a fake sysfs.
set -u
vmid="${1:?vmid}"
phase="${2:?phase}"
SYSFS="${KIOSK_SYSFS:-/sys}"
CONF="${KIOSK_CONF:-/etc/kiosk-display}"
RUN="${KIOSK_RUN:-/run/kiosk-display}"
LOG="${KIOSK_LOG:-/var/log/kiosk-display-hook.log}"
QM="${KIOSK_QM:-qm}"
MAPPING="${KIOSK_MAPPING:-kiosk-display}"
REBIND="${KIOSK_REBIND:-}"

# Every write to sysfs goes through here. KIOSK_WRITE names a program that stands in for the kernel in the test (it
# moves the driver links as the kernel does); on the host it is unset.
put() {
  if [ -n "${KIOSK_WRITE:-}" ]; then "$KIOSK_WRITE" "$2" "$1"; else printf '%s\n' "$1" 2>/dev/null >"$2"; fi
}

log() { printf '%s vm %s %s: %s\n' "$(date -u +%FT%TZ)" "$vmid" "$phase" "$*" >>"$LOG"; }

# Adds a line to a record file unless it is already there (the record only grows until a give-back).
record() { grep -qxF -- "$2" "$1" 2>/dev/null || echo "$2" >>"$1"; }

driver_of() {
  local link="$SYSFS/bus/pci/devices/$1/driver"
  if [ -e "$link" ]; then basename "$(readlink "$link")"; fi
}

# Gives back the "<device> <driver>" lines given on stdin, in the order given, then reattaches the consoles named in $1.
give_back() {
  local consoles="$1" dev drv now c
  while read -r dev drv; do
    [ -n "$dev" ] || continue
    now="$(driver_of "$dev")"
    if [ -n "$now" ] && [ "$now" != "$drv" ]; then
      put "$dev" "$SYSFS/bus/pci/drivers/$now/unbind" || log "$dev: could not unbind from $now"
    fi
    if [ "$now" = "$drv" ]; then
      log "$dev already on $drv"
    elif put "$dev" "$SYSFS/bus/pci/drivers/$drv/bind"; then
      log "$dev given back to $drv"
    else
      log "$dev: $drv refused it; it stays without a driver until pve-lab next boots"
    fi
  done
  for c in $consoles; do
    put 1 "$c/bind" && log "reattached $c" || log "could not reattach $c"
  done
}

reverse() { tac "$1" 2>/dev/null; }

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
    touch "$RUN/drivers" "$RUN/consoles"
    taken=""     # "<device> <driver>" lines this run unbound, newest first
    detached=""  # consoles this run detached
    # Kernel 7.0 may run the console as a DRM client without an fbcon vtconsole: every one is logged by name, only
    # bound framebuffer ones are detached.
    for c in "$SYSFS"/class/vtconsole/vtcon*; do
      [ -e "$c/name" ] || continue
      name="$(cat "$c/name")"
      bound="$(cat "$c/bind" 2>/dev/null)"
      log "console $(basename "$c"): $name (bind=$bound)"
      case "$name" in *"frame buffer"*) ;; *) continue ;; esac
      [ "$bound" = 1 ] || continue
      if put 0 "$c/bind"; then
        record "$RUN/consoles" "$c"; detached="$detached $c"; log "detached $(basename "$c")"
      else
        log "could not detach $(basename "$c")"; printf '%s' "$taken" | give_back "$detached"; exit 1
      fi
    done
    [ -n "$detached" ] || log "no framebuffer console detached (none bound, or the console is a DRM client)"
    while read -r dev; do
      case "$dev" in ''|\#*) continue ;; esac
      if [ ! -e "$SYSFS/bus/pci/devices/$dev" ]; then
        log "$dev is not on this host: refusing to start"; printf '%s' "$taken" | give_back "$detached"; exit 1
      fi
      drv="$(driver_of "$dev")"
      if [ -z "$drv" ]; then log "$dev has no driver"; continue; fi
      if [ "$drv" = vfio-pci ]; then log "$dev already on vfio-pci (record kept)"; continue; fi
      if put "$dev" "$SYSFS/bus/pci/drivers/$drv/unbind"; then
        record "$RUN/drivers" "$dev $drv"; taken="$dev $drv"$'\n'"$taken"; log "$dev unbound from $drv"
      else
        log "$dev: could not unbind from $drv: refusing to start"; printf '%s' "$taken" | give_back "$detached"; exit 1
      fi
    done <"$CONF/devices"
    ;;
  post-stop)
    [ -s "$RUN/drivers" ] || [ -s "$RUN/consoles" ] || exit 0
    if [ -e "$CONF/rebind" ] || [ "$REBIND" = yes ]; then
      reverse "$RUN/drivers" | give_back "$(reverse "$RUN/consoles" | tr '\n' ' ')"
      : >"$RUN/drivers"
      : >"$RUN/consoles"
    else
      log "left on vfio-pci: $(tr '\n' ' ' <"$RUN/drivers")(no rebind without $CONF/rebind; the console comes back at pve-lab's next boot)"
    fi
    ;;
esac
exit 0
