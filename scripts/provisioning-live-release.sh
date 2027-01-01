#!/usr/bin/env bash
# Prepares the discovery's live system for the network (make provisioning-live-release, #1107): the kernel, the initial
# RAM disk and the root file system of the pinned stock Debian live image (services/proxmox-install/settings.yaml, live),
# unchanged, with SHA256SUMS and release.json. In the pinned Debian container; the image is mounted read-only.
# It deletes nothing: a run that stops leaves <output>.partial, which the next run names and refuses.
set -euo pipefail
iso="${1:?the Debian live image}" out="${2:?output directory}"
python="${PYTHON:-.venv/bin/python}"
settings="$("$python" -c '
import re, yaml
s = yaml.safe_load(open("services/proxmox-install/settings.yaml"))
live = s["live"]
release = re.search(r"debian-live-([0-9.]+)-amd64", live["url"]).group(1)
print(live["sha256"], live["kernel"], live["initrd"], release, s["assistant"]["image"])
')"
read -r sha kernel initrd release image <<< "$settings"
echo "$sha  $iso" | sha256sum --quiet -c
for path in "$out" "$out.partial"; do
  [ ! -e "$path" ] || { echo "$path exists: look at it and remove it first" >&2; exit 2; }
done
mkdir -p "$(dirname "$out")"
mkdir -m 0755 "$out.partial"
docker run --rm -i -v "$(realpath "$iso"):/live.iso:ro" -v "$(realpath "$out.partial"):/out" "$image" \
  bash -s -- "$kernel" "$initrd" "$(id -u):$(id -g)" > /dev/null <<'IN'
set -euo pipefail
apt-get update -qq
apt-get install -y -qq --no-install-recommends xorriso > /dev/null 2>&1
xorriso -osirrox on -indev /live.iso -extract "$1" /out/vmlinuz -extract "$2" /out/initrd.img \
  -extract /live/filesystem.squashfs /out/filesystem.squashfs 2> /dev/null
chmod 0644 /out/vmlinuz /out/initrd.img /out/filesystem.squashfs
chown "$3" /out/vmlinuz /out/initrd.img /out/filesystem.squashfs
IN
(cd "$out.partial" && sha256sum vmlinuz initrd.img filesystem.squashfs > SHA256SUMS)
jq -n --arg release "$release" --arg sha "$sha" '{live: {release: $release, sha256: $sha}}' > "$out.partial/release.json"
mv -T "$out.partial" "$out"
echo "Debian live $release prepared in $out"
