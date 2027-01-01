#!/usr/bin/env bash
# Publishes a prepared release (the Proxmox VE installer, or the live system of the discovery) to Garage's bucket boot-images (make provisioning-publish, #1107). Needs
# BOOT_IMAGES_ACCESS_KEY_ID and BOOT_IMAGES_SECRET_ACCESS_KEY (scripts/secrets.py run /provisioning -- ...).
# The local files are checked against their SHA256SUMS, each upload is signed with the file's SHA-256 (Garage refuses
# other content), and SHA256SUMS goes last. A published release is never changed. No answer file or password is sent.
set -euo pipefail
dir="${1:?release directory}"
endpoint="${PROVISIONING_S3_ENDPOINT:-http://192.168.0.13:30188}"
: "${BOOT_IMAGES_ACCESS_KEY_ID:?run through scripts/secrets.py run /provisioning}" "${BOOT_IMAGES_SECRET_ACCESS_KEY:?run through scripts/secrets.py run /provisioning}"
[ -f "$dir/release.json" ] && [ -f "$dir/SHA256SUMS" ] || { echo "$dir holds no prepared release (docs/guides/network-provisioning.md)" >&2; exit 2; }
if [ "$(jq -r 'has("live")' "$dir/release.json")" = true ]; then
  kind=debian-live files=(vmlinuz initrd.img filesystem.squashfs)
  release="$(jq -r '.live.release // empty' "$dir/release.json")"
else
  kind=proxmox-ve files=(vmlinuz initrd.img pve.iso)
  release="$(jq -r '.source_iso.release // empty' "$dir/release.json")"
  # The network installation's release (#1237): fetch mode http, under the first 16 hex digits of the certificate pin
  # it carries, so that another certificate never serves an installer pinned to the old one. It holds no token.
  if [ "$(jq -r '.fetch.mode // empty' "$dir/release.json")" = http ]; then
    pin="$(jq -r '.fetch.cert_fingerprint // empty' "$dir/release.json" | tr -d ':' | tr 'A-F' 'a-f')"
    [[ "$pin" =~ ^[0-9a-f]{64}$ ]] || { echo "release.json names no certificate pin" >&2; exit 2; }
    kind="proxmox-ve-http/${pin:0:16}"
  fi
fi
[[ "$release" =~ ^[0-9]+(\.[0-9]+)*(-[0-9]+)?$ ]] || { echo "release.json names no release: '$release'" >&2; exit 2; }
(cd "$dir" && sha256sum --quiet -c SHA256SUMS)
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
grep -E '^[0-9a-f]{64}  (vmlinuz|initrd\.img|pve\.iso|filesystem\.squashfs)$' "$dir/SHA256SUMS" > "$work/SHA256SUMS" || true
[ "$(wc -l < "$work/SHA256SUMS")" = 3 ] || { echo "SHA256SUMS lacks a boot file" >&2; exit 2; }
base="$endpoint/boot-images/$kind/$release"
# The key goes to curl on its standard input: never on a command line.
s3() { printf 'user = "%s:%s"\n' "$BOOT_IMAGES_ACCESS_KEY_ID" "$BOOT_IMAGES_SECRET_ACCESS_KEY" |
  curl --config - --silent --show-error --aws-sigv4 "aws:amz:garage:s3" --connect-timeout 10 "$@"; }
code="$(s3 --output "$work/published" --write-out '%{http_code}' "$base/SHA256SUMS")"
case "$code" in
  200) cmp -s "$work/published" "$work/SHA256SUMS" && { echo "$release is already published"; exit 0; }
       echo "$release is published with other checksums: a published release is never changed" >&2; exit 3 ;;
  404) ;;
  *) echo "Garage answered HTTP $code" >&2; exit 1 ;;
esac
put() { s3 --fail --output /dev/null --upload-file "$1" --header "x-amz-content-sha256: $(sha256sum "$1" | cut -d' ' -f1)" "$base/$2"; echo "sent $2"; }
for name in "${files[@]}"; do put "$dir/$name" "$name"; done
put "$work/SHA256SUMS" SHA256SUMS
echo "$release published"
