#!/usr/bin/env bash
# Publishes the prepared Proxmox VE release to infra-provisioning-01 (make provisioning-publish, #1107): checks the local
# files against their SHA256SUMS, sends only the kernel, the initial RAM disk and the image, and lets the VM's
# provisioning-publish check them again. No answer file, password or key is ever sent.
set -euo pipefail
dir="${1:?release directory}" host="${2:?user@address}"
[ -f "$dir/release.json" ] && [ -f "$dir/SHA256SUMS" ] || { echo "$dir holds no prepared release (docs/guides/network-provisioning.md)" >&2; exit 2; }
release="$(jq -r '.release // .source_iso.release // empty' "$dir/release.json")"
[[ "$release" =~ ^[0-9]+(\.[0-9]+)*-[0-9]+$ ]] || { echo "release.json names no release: '$release'" >&2; exit 2; }
(cd "$dir" && sha256sum --quiet -c SHA256SUMS)
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
grep -E '^[0-9a-f]{64}  (vmlinuz|initrd\.img|pve\.iso)$' "$dir/SHA256SUMS" > "$work/SHA256SUMS"
[ "$(wc -l < "$work/SHA256SUMS")" = 3 ] || { echo "SHA256SUMS lacks a boot file" >&2; exit 2; }
digest="$(sha256sum "$work/SHA256SUMS" | cut -d' ' -f1)"
tar -c -C "$dir" vmlinuz initrd.img pve.iso -C "$work" SHA256SUMS |
  ssh -o BatchMode=yes "$host" sudo -n /usr/local/sbin/provisioning-publish "$release" "$digest"
