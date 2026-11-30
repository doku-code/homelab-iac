#!/usr/bin/env bash
# Put the official Home Assistant OS KVM image on a Proxmox node, ready for `import_from` (TASK-040).
# Proxmox can download an image itself but cannot unpack .xz, so this does the three steps on the node:
# download the release asset from GitHub, compare its SHA256 with the pinned one, unpack it into the node's
# import directory. Idempotent: an image that is already there is left alone.
# Usage: scripts/haos-image.sh <proxmox-node-ip> <version> <sha256 of the .qcow2.xz asset>
set -euo pipefail

node="${1:?proxmox node IP}"
version="${2:?Home Assistant OS version}"
sha256="${3:?SHA256 of haos_ova-<version>.qcow2.xz}"

case "$node" in 192.168.0.10|192.168.0.11|192.168.0.12|192.168.0.14|192.168.0.16) ;; *) echo "refused: $node is not a doku-lab node" >&2; exit 2;; esac
[[ "$version" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || { echo "refused: $version is not a released version" >&2; exit 2; }
[[ "$sha256" =~ ^[0-9a-f]{64}$ ]] || { echo "refused: the SHA256 has 64 hexadecimal characters" >&2; exit 2; }

ssh -o BatchMode=yes "root@$node" bash -s -- "$version" "$sha256" <<'REMOTE'
set -euo pipefail
version="$1" sha256="$2"
directory="$(pvesm path local:import/placeholder.qcow2 | xargs dirname)"
target="$directory/haos_ova-$version.qcow2"
if [ -s "$target" ]; then echo "already there: local:import/haos_ova-$version.qcow2"; exit 0; fi
mkdir -p "$directory"
work="$(mktemp -d "$directory/.haos.XXXXXX")"
trap 'rm -rf "$work"' EXIT
curl --fail --silent --show-error --location --proto '=https' --tlsv1.2 \
  -o "$work/image.qcow2.xz" "https://github.com/home-assistant/operating-system/releases/download/$version/haos_ova-$version.qcow2.xz"
printf '%s  %s\n' "$sha256" "$work/image.qcow2.xz" | sha256sum --check --quiet
xz --decompress "$work/image.qcow2.xz"
qemu-img check "$work/image.qcow2" >/dev/null
mv "$work/image.qcow2" "$target"
echo "imported: local:import/haos_ova-$version.qcow2 ($(qemu-img info --output=json "$target" | sed -n 's/.*"virtual-size": \([0-9]*\).*/\1/p' | head -n 1) bytes virtual)"
REMOTE
