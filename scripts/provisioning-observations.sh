#!/usr/bin/env bash
# Brings the hardware observations machines sent in discovery to .local/ (make provisioning-observations, #1107) and
# checks each one. Read-only on the VM; private here (serial numbers). They are claims from the LAN, not facts: a person
# compares each with the machine before anything uses it.
set -euo pipefail
host="${1:?user@address}" out="${2:?output directory}"
umask 077
mkdir -p "$out"
remote=/var/lib/private/provisioning-observations
names="$(ssh -o BatchMode=yes "$host" sudo -n find "$remote" -maxdepth 1 -name '*.json' -printf '%f\\n')"
[ -n "$names" ] || { echo "no observation yet"; exit 0; }
while read -r name; do
  [[ "$name" =~ ^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}\.json$ ]] || { echo "ignored: a name the receiver does not give" >&2; continue; }
  if [ ! -e "$out/$name" ]; then
    ssh -n -o BatchMode=yes "$host" sudo -n cat "$remote/$name" > "$out/.partial"  # a broken copy never gets the name
    mv -n "$out/.partial" "$out/$name"
  fi
  echo "== $out/$name"
  PYTHONPATH=tools/doku_proxmox_bootstrap/src "${PYTHON:-.venv/bin/python}" -m doku_proxmox_bootstrap check-observation --observation "$out/$name" || true
done <<< "$names"
