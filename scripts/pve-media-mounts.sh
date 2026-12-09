#!/usr/bin/env bash
# What only root on the node may give the media containers (TASK-036); run on the node over SSH by
# `make media-mounts`, idempotent. Usage: pve-media-mounts.sh <nas> <jellyfin-id> <radarr-id> <sonarr-id>
#
#   - the NAS's Plex library: read-only for Jellyfin; three of its directories read-write, each only into the
#     tool that files into it (Movies -> Radarr; Series, Animes -> Sonarr), nothing else of it anywhere
#   - the finished downloads (`complete`, a dataset of its own on the NAS), read-only for Radarr and Sonarr at
#     the path qBittorrent reports, /downloads/complete
#   - the test area, a directory of the node that Radarr and Sonarr write (the recycling bin is in it) and
#     Jellyfin reads
#   - the node's graphics device for Jellyfin's hardware transcoding
#
# Downloads and library are on different pools of the NAS: every import is a copy, never a hard link.
# The script refuses rather than guesses: a mount that is not in the mode of the table below, an fstab line for
# one of its mount points that says something else, a read-write directory that does not exist or is not
# writable stop it before any container changes. It never creates anything on the NAS.
# A container is restarted only when its mounts or devices change.
set -euo pipefail

nas="$1" jellyfin="$2" radarr="$3" sonarr="$4"
library=/mnt/media-nas/plex library_rw=/mnt/media-nas/plex-rw
complete=/mnt/media-nas/downloads-complete area=/srv/media-test
# Unprivileged containers: their user 2000 ("media") is 102000 on the node.
owner=102000

# 1. The NAS shares on the node: export, mount point, mode. The library is mounted twice, read-only for Jellyfin
#    and read-write for the imports (a different mode is a different NFS superblock, so neither changes the
#    other). The parent downloads share is not mounted and must not be exported to the node: while it is, an
#    NFSv4 mount of `complete` lands on the parent's empty directory instead of the child dataset (seen live on
#    2026-12-09); the NAS has it disabled.
#    An empty mount point is made immutable so that nothing is ever written under it when the NAS is away;
#    nofail lets the node boot without the NAS.
MOUNTS=(
  "/mnt/tank/plex_media $library ro"
  "/mnt/tank/plex_media $library_rw rw"
  "/mnt/fastpool/downloads/complete $complete ro"
)
# The parent downloads mount of earlier runs goes: unmounted, and its fstab line (exactly that share on that
# point) removed. Its empty, immutable mount point stays.
retired=/mnt/media-nas/downloads
if mountpoint -q "$retired"; then
  umount "$retired"
  echo "changed: $retired unmounted (the parent downloads share is no longer used)"
fi
if awk -v s="$nas:/mnt/fastpool/downloads" -v p="$retired" '$1 == s && $2 == p { found = 1 } END { exit !found }' /etc/fstab; then
  kept="$(awk -v s="$nas:/mnt/fastpool/downloads" -v p="$retired" '!($1 == s && $2 == p)' /etc/fstab)"
  printf '%s\n' "$kept" >/etc/fstab
  echo "changed: fstab line of $retired removed"
fi

for entry in "${MOUNTS[@]}"; do
  read -r share point mode <<<"$entry"
  if ! mountpoint -q "$point"; then
    mkdir -p "$point"
    chattr +i "$point" 2>/dev/null || true
  fi
  line="$nas:$share $point nfs $mode,nofail,_netdev,soft,timeo=100,retrans=3,x-systemd.mount-timeout=30 0 0"
  present="$(awk -v p="$point" '$2 == p' /etc/fstab)"
  if [ -z "$present" ]; then
    echo "$line" >>/etc/fstab
    echo "changed: fstab $point ($mode)"
  elif [ "$present" != "$line" ]; then
    echo "/etc/fstab has another line for $point than the table ($nas:$share, $mode): $present" >&2
    exit 1
  fi
done
systemctl daemon-reload
for entry in "${MOUNTS[@]}"; do
  read -r share point mode <<<"$entry"
  if ! mountpoint -q "$point"; then
    mount "$point" || { echo "$nas:$share could not be mounted on $point: is it exported to this node on the NAS?" >&2; exit 1; }
  fi
  mountpoint -q "$point" || { echo "$point is not mounted ($nas:$share)" >&2; exit 1; }
  source="$(findmnt -no SOURCE "$point")"
  [ "$source" = "$nas:$share" ] || { echo "$point is $source, not $nas:$share" >&2; exit 1; }
  actual="$(findmnt -no OPTIONS "$point" | cut -d, -f1)"
  [ "$actual" = "$mode" ] || { echo "$point is mounted $actual, the table says $mode" >&2; exit 1; }
done

# The finished downloads must show the child dataset. Mounted but empty is the symptom of the parent share being
# exported to the node (NFSv4 then shows the parent's empty directory): refused, never bound empty.
if [ -z "$(ls -A "$complete")" ]; then
  echo "$complete ($nas:/mnt/fastpool/downloads/complete) is mounted but empty: the parent share /mnt/fastpool/downloads must not be exported to this node (disable it on the NAS, then run again); if qBittorrent really has no finished download, run again after one" >&2
  exit 1
fi

# The only parts of the library a container may write, and the tool each goes to. They must already exist on the
# NAS (they are the operator's folders) and the export must let the node write: nothing is created there.
RW_RADARR=(Movies) RW_SONARR=(Series Animes)
for dir in "${RW_RADARR[@]}" "${RW_SONARR[@]}"; do
  [ -d "$library_rw/$dir" ] || { echo "$library_rw/$dir does not exist on the NAS: refused (nothing is created there)" >&2; exit 1; }
  [ -w "$library_rw/$dir" ] || { echo "$library_rw/$dir is not writable: the NAS still exports the library read-only" >&2; exit 1; }
done

# 2. The test area.
# The recycling bin of Radarr and Sonarr is here, outside the library: a file they replace or delete is moved
# here (a copy across filesystems), never destroyed. It is emptied by hand (guide).
mkdir -p "$area/test-movies" "$area/test-series" "$area/recycle"
chown -R "$owner:$owner" "$area"

# 3. The graphics device back to the node's own driver (it was handed whole to the retired VM).
device=0000:00:02.0
if [ ! -e /dev/dri/renderD128 ]; then
  if [ -e "/sys/bus/pci/drivers/vfio-pci/$device" ]; then
    echo "$device" >/sys/bus/pci/drivers/vfio-pci/unbind
  fi
  echo >"/sys/bus/pci/devices/$device/driver_override"
  modprobe i915
  [ -e "/sys/bus/pci/devices/$device/driver" ] || echo "$device" >/sys/bus/pci/drivers_probe
  for _ in $(seq 1 20); do [ -e /dev/dri/renderD128 ] && break; sleep 1; done
fi
[ -e /dev/dri/renderD128 ] || { echo "no /dev/dri/renderD128 on the node: Jellyfin gets no graphics device" >&2; exit 1; }
# Jasper Lake only encodes in low-power mode, which needs the HuC firmware: without it the encoder offers a fixed
# quality only and Jellyfin's transcodes fail ("Driver does not support VBR RC mode"). The driver does not load it
# by default on this chip, and it cannot be reloaded while the node's console and sound use it: the option is
# written here and takes effect when the node restarts.
if [ "$(cat /sys/module/i915/parameters/enable_guc)" != 2 ]; then
  if ! grep -qsx "options i915 enable_guc=2" /etc/modprobe.d/i915-guc.conf; then
    echo "options i915 enable_guc=2" >/etc/modprobe.d/i915-guc.conf
    update-initramfs -u >/dev/null 2>&1 || true
  fi
  echo "changed: graphics driver set to load the HuC firmware; RESTART THE NODE for hardware transcoding to work"
fi

# 4. The containers. `pct set` rewrites the configuration; the container restarts only when it changed.
configure() {
  local id="$1"; shift
  local before after
  before="$(grep -E '^(mp|dev)[0-9]+:' "/etc/pve/lxc/$id.conf" | sort || true)"
  pct set "$id" "$@" >/dev/null
  after="$(grep -E '^(mp|dev)[0-9]+:' "/etc/pve/lxc/$id.conf" | sort || true)"
  if [ "$before" != "$after" ]; then
    pct reboot "$id" 2>/dev/null || { pct stop "$id" 2>/dev/null || true; pct start "$id"; }
    echo "changed: container $id restarted with its mounts"
  fi
}
render="$(pct exec "$jellyfin" -- getent group render | cut -d: -f3)"
[ -n "$render" ] || { echo "no group render in container $jellyfin (install Jellyfin first)" >&2; exit 1; }
configure "$jellyfin" -mp0 "$library,mp=/media/plex,ro=1" -mp1 "$area,mp=/data/media,ro=1" -dev0 "/dev/dri/renderD128,gid=$render,mode=0660"
configure "$radarr" -mp0 "$complete,mp=/downloads/complete,ro=1" -mp1 "$area,mp=/data/media" \
  -mp2 "$library_rw/Movies,mp=/media/library/Movies"
configure "$sonarr" -mp0 "$complete,mp=/downloads/complete,ro=1" -mp1 "$area,mp=/data/media" \
  -mp2 "$library_rw/Series,mp=/media/library/Series" -mp3 "$library_rw/Animes,mp=/media/library/Animes"
echo "library: $(findmnt -no SOURCE "$library"), $(ls "$library" | wc -l) entries (read-only; Movies, Series, Animes read-write for the imports)"
echo "downloads: $(findmnt -no SOURCE "$complete"), $(ls "$complete" | wc -l) entries (read-only); test area: $area"
