#!/usr/bin/env bash
# One archive of what the media services hold (TASK-036), written on the workstation: `make media-backup`.
# Usage: media-backup.sh <directory> then lines "name vmid address" on standard input.
#
#   jellyfin   a consistent copy of its SQLite databases (sqlite3 .backup) and its configuration
#   seerr      its settings file
#
# The PostgreSQL databases of Seerr, Radarr, Sonarr and Prowlarr are not in it: the shared cluster's own backups
# hold them (pgBackRest, docs/guides/postgresql-backups.md). The dumps this script made from the containers stopped
# working with the cluster's move to PostgreSQL 18 (the containers' client is version 17) and were a second copy.
# Metadata images and the transcoding cache are not saved: Jellyfin rebuilds them.
set -euo pipefail

directory="$1"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
umask 077
mkdir -p "$directory" "$work/media-$stamp"

while read -r name vmid address; do
  out="$work/media-$stamp/$name"
  case "$name" in
    jellyfin)
      mkdir -p "$out"
      ssh -o BatchMode=yes "root@$address" 'set -e; t=$(mktemp -d); for f in /var/lib/jellyfin/data/*.db; do sqlite3 "$f" ".backup $t/$(basename "$f").copy"; done; tar -C / -cf - etc/jellyfin var/lib/jellyfin/root var/lib/jellyfin/plugins -C "$t" . 2>/dev/null; rm -rf "$t"' </dev/null >"$out/jellyfin.tar" ;;
    seerr)
      mkdir -p "$out"
      ssh -o BatchMode=yes "root@$address" 'tar -C /var/lib/seerr -cf - settings.json 2>/dev/null' </dev/null >"$out/settings.tar" ;;
  esac
done
find "$work/media-$stamp" -type f -size 0 -print | sed 's/^/EMPTY: /' | tee "$work/empty"
tar -C "$work" -cf - "media-$stamp" | zstd -q -T0 >"$directory/media-$stamp.tar.zst"
ls -l "$directory/media-$stamp.tar.zst"
tar -I zstd -tvf "$directory/media-$stamp.tar.zst" | awk '{print $3, $6}' | grep -v '/$'
[ ! -s "$work/empty" ]
