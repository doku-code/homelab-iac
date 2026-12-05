#!/usr/bin/env bash
# Put the official Home Assistant OS KVM image on the shared installation media storage, ready for `import_from`
# (TASK-040, TASK-067). Proxmox can download an image itself but cannot unpack .xz, so this does the three steps
# through one node: download the release asset from GitHub, compare its SHA256 with the pinned one, unpack it into
# the import directory of the storage. The storage is shared (NFS on the NAS): every node sees the one file.
# Idempotent: an image that is already there is left alone. A lock on the storage keeps two runs (from any node)
# from unpacking the same version at once.
#
# No fallback: when the storage is not active on the node, the script stops; it never writes to node-local storage.
# Usage: scripts/haos-image.sh <proxmox-node-ip> <version> <sha256 of the .qcow2.xz asset> [storage, default media]
set -euo pipefail

node="${1:?proxmox node IP}"
version="${2:?Home Assistant OS version}"
sha256="${3:?SHA256 of haos_ova-<version>.qcow2.xz}"
storage="${4:-media}"

case "$node" in 192.168.0.10|192.168.0.11|192.168.0.12|192.168.0.14|192.168.0.16) ;; *) echo "refused: $node is not a doku-lab node" >&2; exit 2;; esac
[[ "$version" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || { echo "refused: $version is not a released version" >&2; exit 2; }
[[ "$sha256" =~ ^[0-9a-f]{64}$ ]] || { echo "refused: the SHA256 has 64 hexadecimal characters" >&2; exit 2; }
[[ "$storage" =~ ^[a-z][a-z0-9-]{1,31}$ ]] || { echo "refused: $storage is not a storage ID" >&2; exit 2; }
case "$storage" in local|local-lvm|lab-vms) echo "refused: $storage is node-local; images live on the shared media storage" >&2; exit 2;; esac

ssh -o BatchMode=yes "root@$node" bash -s -- "$version" "$sha256" "$storage" <<'REMOTE'
set -euo pipefail
version="$1" sha256="$2" storage="$3"
# Active, shared and with the import content on this node, or nothing happens. `|| true`: a missing storage makes
# pvesm fail, and the refusal below must still be printed (set -e would end the script silently).
state="$(pvesm status --storage "$storage" 2>/dev/null | awk -v s="$storage" '$1 == s {print $3}' || true)"
if [ "$state" != active ]; then
  echo "refused: storage $storage is not active on $(hostname) (NAS down or not registered: see the installation media guide); no fallback to node-local storage" >&2
  exit 3
fi
# This node's entry for the storage (GET /nodes/<node>/storage: one JSON object per storage, split on braces).
entry="$(pvesh get "/nodes/$(hostname)/storage" --output-format json 2>/dev/null | tr '{}' '\n\n' | grep -F "\"storage\":\"$storage\"" || true)"
case "$entry" in *'"shared":1'*) ;; *) echo "refused: storage $storage is not shared on $(hostname)" >&2; exit 3;; esac
case "$entry" in *'"content":"'*import*) ;; *) echo "refused: storage $storage has no import content type" >&2; exit 3;; esac
directory="$(pvesm path "$storage:import/placeholder.qcow2" | xargs dirname)"
target="$directory/haos_ova-$version.qcow2"
mkdir -p "$directory"
# The lock lives on the shared storage (NFS locks are cluster-wide): a second run waits, then finds the image.
exec 9>"$directory/.haos_ova-$version.lock"
flock --wait 1800 9 || { echo "refused: another run holds the lock for haos_ova-$version" >&2; exit 4; }
if [ -s "$target" ]; then echo "already there: $storage:import/haos_ova-$version.qcow2"; exit 0; fi
# Work directories of an interrupted run (older than a day, so never one in use) are removed before a new one starts.
find "$directory" -maxdepth 1 -type d -name '.haos.??????' -mmin +1440 -exec rm -rf -- {} + 2>/dev/null || true
work="$(mktemp -d "$directory/.haos.XXXXXX")"
trap 'rm -rf "$work"' EXIT
curl --fail --silent --show-error --location --proto '=https' --tlsv1.2 \
  -o "$work/image.qcow2.xz" "https://github.com/home-assistant/operating-system/releases/download/$version/haos_ova-$version.qcow2.xz"
printf '%s  %s\n' "$sha256" "$work/image.qcow2.xz" | sha256sum --check --quiet
xz --decompress "$work/image.qcow2.xz"
qemu-img check "$work/image.qcow2" >/dev/null
mv "$work/image.qcow2" "$target"
echo "imported: $storage:import/haos_ova-$version.qcow2 ($(qemu-img info --output=json "$target" | sed -n 's/.*"virtual-size": \([0-9]*\).*/\1/p' | head -n 1) bytes virtual)"
REMOTE
