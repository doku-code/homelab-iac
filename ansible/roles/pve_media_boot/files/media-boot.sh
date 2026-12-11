#!/usr/bin/env bash
# Run once after a node restart, when Proxmox has started its guests (homelab-media-boot.service). The media
# containers bind directories of NFS shares the node mounts; a NAS that is late leaves a share unmounted (fstab
# `nofail`: nothing tries again), and then a container either fails to start or starts without the share. This
# waits, for a bounded time, for the shares and then starts what is stopped and restarts what lacks its share.
#
# The containers are the node's own with the tag `media` (terraform/stacks/media) and `onboot: 1`; their shares are
# read from their configuration. Nothing else is touched. Exit 1 when the time is up and something is still wrong.
set -uo pipefail

conf_dir="${MEDIA_BOOT_CONF_DIR:-/etc/pve/lxc}"
fstab="${MEDIA_BOOT_FSTAB:-/etc/fstab}"
wait_seconds="${MEDIA_BOOT_WAIT_SECONDS:-1800}"
interval="${MEDIA_BOOT_INTERVAL_SECONDS:-15}"

# The current configuration of a container: what precedes its first snapshot section.
current() { awk '/^\[/ { exit } { print }' "$1"; }

selected() {
  local config
  config="$(current "$1")"
  grep -qE '^onboot: *1$' <<<"$config" && grep -qE '^tags:(.*[; ])? *media *(;|$)' <<<"$config"
}

# The NFS mount point a directory of the node lies on: from fstab, or a Proxmox storage (/mnt/pve/<name>).
share_of() {
  local found
  found="$(awk -v p="$1" '$1 !~ /^#/ && $3 ~ /^nfs/ && (p == $2 || index(p, $2 "/") == 1) && length($2) > length(best) { best = $2 } END { print best }' "$fstab")"
  if [ -z "$found" ] && [[ "$1" =~ ^(/mnt/pve/[^/]+)(/|$) ]]; then found="${BASH_REMATCH[1]}"; fi
  printf '%s' "$found"
}

# "<share> <path in the container>" for every bind of a container that lies on an NFS share.
binds() {
  local source target share
  while IFS=' ' read -r source target; do
    share="$(share_of "$source")"
    [ -z "$share" ] || printf '%s %s\n' "$share" "$target"
  done < <(current "$1" | sed -nE 's/^mp[0-9]+: *(\/[^,]*),(.*,)?mp=([^,]*).*$/\1 \3/p')
}

# Mounted, or asked for now: an fstab share is retried through its unit (Proxmox mounts its own storages).
mounted() {
  mountpoint -q "$1" && return 0
  [[ "$1" == /mnt/pve/* ]] || timeout 60 systemctl start "$(systemd-escape --path --suffix=mount "$1")" >/dev/null 2>&1
  mountpoint -q "$1"
}

# 0: running with every share; 1: not yet (it is tried again).
settle() {
  local id="$1" pairs="$2" share target type
  while IFS=' ' read -r share target; do
    mounted "$share" || { echo "CT $id: waiting for $share"; return 1; }
  done <<<"$pairs"
  if [ "$(pct status "$id" 2>/dev/null)" != "status: running" ]; then
    echo "CT $id: stopped, starting it"
    pct start "$id" || return 1
  fi
  while IFS=' ' read -r share target; do
    type="$(pct exec "$id" -- findmnt -n -o FSTYPE --target "$target" </dev/null 2>/dev/null)" || return 1
    if [[ "$type" != nfs* ]]; then
      echo "CT $id: runs without the share at $target, restarting it"
      pct reboot "$id" || echo "CT $id: restart failed"
      return 1
    fi
  done <<<"$pairs"
  echo "CT $id: running with its shares"
}

pending=()
declare -A needs
for conf in "$conf_dir"/*.conf; do
  [ -e "$conf" ] || continue
  selected "$conf" || continue
  id="$(basename "$conf" .conf)"
  needs[$id]="$(binds "$conf")"
  [ -z "${needs[$id]}" ] || pending+=("$id")
done
[ "${#pending[@]}" -gt 0 ] || { echo "no onboot media container binds an NFS share: nothing to do"; exit 0; }

deadline=$((SECONDS + wait_seconds))
while :; do
  left=()
  for id in "${pending[@]}"; do settle "$id" "${needs[$id]}" || left+=("$id"); done
  [ "${#left[@]}" -gt 0 ] || exit 0
  pending=("${left[@]}")
  [ "$SECONDS" -lt "$deadline" ] || break
  sleep "$interval"
done
echo "gave up after $wait_seconds s: CT ${pending[*]} still without a share or not running" >&2
exit 1
