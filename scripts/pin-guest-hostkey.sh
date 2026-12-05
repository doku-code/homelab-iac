#!/usr/bin/env bash
# Pin a new guest's SSH host key only after two independent channels agree:
#   1. the key the guest presents on the network (ssh-keyscan), and
#   2. the key read out-of-band from the guest's own disk on its Proxmox node (read-only loop device +
#      debugfs -c for a VM, `pct exec` for a container, over the workstation's root SSH to the node).
# Then the known_hosts entry for the guest IP is replaced (a rebuilt VM legitimately gets a new key).
# Usage: scripts/pin-guest-hostkey.sh <proxmox-node-ip> <vmid> <guest-ip>
set -euo pipefail

node="${1:?proxmox node IP}"
vmid="${2:?VMID}"
guest="${3:?guest IP}"
known_hosts="${KNOWN_HOSTS:-$HOME/.ssh/known_hosts}"

# Nodes of doku-lab only (192.168.0.14 is pve-compute since 2026-11-24).
case "$node" in 192.168.0.10|192.168.0.11|192.168.0.12|192.168.0.14|192.168.0.16) ;; *) echo "refused: $node is not a doku-lab node" >&2; exit 2;; esac
[[ "$vmid" =~ ^[0-9]{3,4}$ ]] || { echo "refused: bad VMID $vmid" >&2; exit 2; }
[[ "$guest" =~ ^192\.168\.0\.[0-9]{1,3}$ ]] || { echo "refused: bad guest IP $guest" >&2; exit 2; }

network_key=""
for _ in $(seq 1 60); do
  network_key="$(ssh-keyscan -T 5 -t ed25519 "$guest" 2>/dev/null | awk '$2 == "ssh-ed25519" {print $2" "$3; exit}')"
  [ -n "$network_key" ] && break
  sleep 5
done
[ -n "$network_key" ] || { echo "no SSH host key from $guest after 5 minutes" >&2; exit 1; }
# The disk is read without replaying the filesystem journal (debugfs -c on a read-only loop device): a key that
# cloud-init has just written is in the journal within seconds and in its final blocks only after writeback (about
# 30 s). So the read is repeated until it agrees with the network key; an empty or different read is final only at
# the last attempt. Both channels still have to agree before anything is pinned.
read_disk_key() {
  ssh -o BatchMode=yes "root@$node" bash -s -- "$vmid" <<'REMOTE'
set -euo pipefail
vmid="$1"
# A container: its file is read through the node, without the network.
if [ -e "/etc/pve/lxc/$vmid.conf" ]; then
  pct exec "$vmid" -- cat /etc/ssh/ssh_host_ed25519_key.pub | awk '$1 == "ssh-ed25519" {print $1" "$2; exit}'
  exit 0
fi
volume="$(qm config "$vmid" | sed -n 's/^scsi0: \([^,]*\).*/\1/p')"
dev="$(pvesm path "$volume")"
loop="$(losetup -r -P -f --show "$dev")"
trap 'losetup -d "$loop"' EXIT
debugfs -c -R "cat /etc/ssh/ssh_host_ed25519_key.pub" "${loop}p1" 2>/dev/null | awk '$1 == "ssh-ed25519" {print $1" "$2; exit}'
REMOTE
}
attempts="${PIN_DISK_ATTEMPTS:-13}" # every 10 s: about two minutes
[[ "$attempts" =~ ^[1-9][0-9]?$ ]] || { echo "refused: bad PIN_DISK_ATTEMPTS $attempts" >&2; exit 2; }
disk_key=""
for attempt in $(seq 1 "$attempts"); do
  sleep 10
  disk_key="$(read_disk_key || true)"
  [ "$disk_key" != "$network_key" ] || break
  [ "$attempt" = "$attempts" ] || echo "host key of VM $vmid not on its disk yet (read $attempt of $attempts)" >&2
done
[ -n "$disk_key" ] || { echo "could not read the host key from VM $vmid's disk on $node" >&2; exit 1; }

if [ "$network_key" != "$disk_key" ]; then
  echo "MISMATCH for $guest: network key differs from the key on VM $vmid's disk; not pinned" >&2
  exit 1
fi

touch "$known_hosts"
ssh-keygen -R "$guest" -f "$known_hosts" >/dev/null 2>&1 || true
printf '%s %s\n' "$guest" "$network_key" >> "$known_hosts"
printf 'pinned %s %s\n' "$guest" "$(printf '%s %s\n' "$guest" "$network_key" | ssh-keygen -lf - | awk '{print $2}')"
