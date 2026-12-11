#!/usr/bin/env bash
# Run once after a node restart, when Proxmox has started its guests (homelab-media-boot.service). The media
# containers bind directories of NFS shares the node mounts; a NAS that is late leaves a share unmounted (fstab
# `nofail`: nothing tries again), and then a container either fails to start or starts without the share. This
# waits, for a bounded time, for the shares and then starts what is stopped and restarts what lacks its share.
#
# The containers are the node's own with the tag `media` (terraform/stacks/media) and `onboot: 1`; their shares are
# read from their configuration. Nothing else is touched. A container is started at most 3 times and restarted at most
# once; one that still lacks its share or does not start is reported and left as it is. Exit 1 when the time is up or
# any container is reported.
set -uo pipefail

conf_dir="${MEDIA_BOOT_CONF_DIR:-/etc/pve/lxc}"
fstab="${MEDIA_BOOT_FSTAB:-/etc/fstab}"
wait_seconds="${MEDIA_BOOT_WAIT_SECONDS:-1800}"
interval="${MEDIA_BOOT_INTERVAL_SECONDS:-15}"
exec_timeout="${MEDIA_BOOT_EXEC_TIMEOUT_SECONDS:-20}"
# After the one restart of a container, how long a missing share is still given time to appear.
settle_seconds="${MEDIA_BOOT_SETTLE_SECONDS:-60}"
max_starts=3

declare -A starts restarted_at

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

# 0: running with every share; 1: not yet (it is tried again); 2: given up, reported, left as it is. A container is
# started at most $max_starts times and restarted at most once.
settle() {
  local id="$1" pairs="$2" share target type
  while IFS=' ' read -r share target; do
    mounted "$share" || { echo "CT $id: waiting for $share"; return 1; }
  done <<<"$pairs"
  if [ "$(pct status "$id" 2>/dev/null)" != "status: running" ]; then
    starts[$id]=$(( ${starts[$id]:-0} + 1 ))
    echo "CT $id: stopped, starting it (attempt ${starts[$id]} of $max_starts)"
    if ! pct start "$id"; then
      [ "${starts[$id]}" -lt "$max_starts" ] && return 1
      echo "CT $id: not started after $max_starts attempts" >&2
      return 2
    fi
  fi
  while IFS=' ' read -r share target; do
    type="$(timeout "$exec_timeout" pct exec "$id" -- findmnt -n -o FSTYPE --target "$target" </dev/null 2>/dev/null)" || return 1
    [[ "$type" == nfs* ]] && continue
    if [ -z "${restarted_at[$id]:-}" ]; then
      echo "CT $id: runs without the share at $target, restarting it (once)"
      restarted_at[$id]=$SECONDS
      pct reboot "$id" || echo "CT $id: restart failed"
    elif [ $((SECONDS - restarted_at[$id])) -ge "$settle_seconds" ]; then
      echo "CT $id: still without the share at $target after its restart; left running" >&2
      return 2
    fi
    return 1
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
failed=()
while :; do
  left=()
  for id in "${pending[@]}"; do
    settle "$id" "${needs[$id]}"
    case $? in 0) ;; 1) left+=("$id") ;; *) failed+=("$id") ;; esac
  done
  pending=("${left[@]}")
  [ "${#pending[@]}" -gt 0 ] || break
  [ "$SECONDS" -lt "$deadline" ] || break
  sleep "$interval"
done
[ "${#pending[@]}" -eq 0 ] || echo "gave up after $wait_seconds s: CT ${pending[*]} still without a share or not running" >&2
[ "${#failed[@]}" -eq 0 ] || echo "failed: CT ${failed[*]}" >&2
[ "${#pending[@]}" -eq 0 ] && [ "${#failed[@]}" -eq 0 ]
