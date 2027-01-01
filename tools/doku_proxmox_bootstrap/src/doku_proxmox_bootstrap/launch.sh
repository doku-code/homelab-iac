#!/bin/bash
# The stick's launcher (#1236 increment 3; the lead's decision 1, comment 5488). The stick's GRUB menu starts it with
# systemd.run= in the pinned, unmodified Debian live system, as root, with nothing else of that system running and no
# network. It checks itself and the package beside it against SHA256SUMS (every file listed, none added, each digest;
# a damaged or incomplete copy, not a signature), then runs the single-media flow (doku_proxmox_bootstrap/media.py) on
# the console. Whatever fails, it says why on the console and leaves a shell there: it never goes on, and it never
# restarts the machine itself.
set -uo pipefail
mark="DOKU-MEDIA"

console() {  # the kernel's last console=: ttyS0 on a stick built for a serial console, tty1 otherwise. A serial console
  # without its port on this machine falls back to tty1 (review 1, finding 10; review 2, finding 9): the flow and the
  # shell stay on a screen someone can see. The port must open (read-only: that creates nothing) and, where the serial
  # driver lists its ports, have a UART ("uart:unknown" is a port the driver reserved without hardware: its open works,
  # nothing reaches a screen). Arguments for the tests only: the command line's file, /dev, the driver's list.
  local cmdline="${1:-/proc/cmdline}" dev="${2:-/dev}" driver="${3:-/proc/tty/driver/serial}" found="" word uart
  for word in $(cat "$cmdline"); do
    case "$word" in console=*) found="${word#console=}"; found="${found%%,*}" ;; esac
  done
  case "$found" in
    ttyS[0-9])
      if { : <"$dev/$found"; } 2>/dev/null; then
        uart=""
        [ -r "$driver" ] && uart="$(sed -n "s/^${found#ttyS}: uart:\([^ ]*\).*/\1/p" "$driver")"
        if [ ! -r "$driver" ] || { [ -n "$uart" ] && [ "$uart" != unknown ]; }; then echo "$dev/$found"; return; fi
      fi ;;
  esac
  echo "$dev/tty1"
}

if [ "${1:-}" != --on-console ]; then
  tty="$(console)"
  exec setsid --ctty --wait /bin/bash "$0" --on-console <"$tty" >"$tty" 2>&1
fi

shell() {
  echo "$mark launcher: $*: nothing more is started; a shell follows (power off with: systemctl poweroff)"
  exec /bin/bash --login -i
}

here="$(cd "$(dirname "$0")" && pwd -P)" || shell "the launcher's directory cannot be entered"
cd "$here" || shell "the launcher's directory cannot be entered"
case "$(tty)" in /dev/ttyS*) TERM=vt220 ;; *) TERM=linux ;; esac
export LANG=C.UTF-8 TERM
[ -f SHA256SUMS ] && [ ! -L SHA256SUMS ] || shell "SHA256SUMS is missing beside the launcher"
[ -z "$(find . -type l -print -quit)" ] || shell "a link beside the launcher"
lines="$(grep -c '' SHA256SUMS)"
listed="$(sed -n 's/^[0-9a-f]\{64\}  \(\.\/[A-Za-z0-9._/-]*\)$/\1/p' SHA256SUMS | LC_ALL=C sort)"
present="$(find . -type f ! -path ./SHA256SUMS | LC_ALL=C sort)"
[ "$lines" = "$(printf '%s\n' "$listed" | grep -c .)" ] || shell "SHA256SUMS has a line that is not 'digest  ./path'"
[ "$listed" = "$present" ] || shell "the files beside the launcher are not the ones SHA256SUMS lists"
sha256sum --check --strict --quiet SHA256SUMS >/dev/null 2>&1 || shell "a file beside the launcher does not match SHA256SUMS"
echo "$mark launcher: $lines files checked against SHA256SUMS"
# Ctrl-C reaches neither the flow nor this launcher while the flow runs (review 1, finding 4): an interrupted console
# would leave no shell; the flow itself clears an unfinished handoff on any other end. The shell afterwards has it back.
trap '' INT
python3 -I -B -c 'import sys; sys.path.insert(0, sys.argv[1]); from doku_proxmox_bootstrap import media; sys.exit(media.entry())' \
  "$here/pkg"
code=$?
trap - INT
[ "$code" = 0 ] || shell "the single-media flow stopped (exit $code)"
