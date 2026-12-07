#!/usr/bin/env bash
# The digest of a published ci-base version, read anonymously from the Forgejo registry (TASK-113, audit A2-03).
#   scripts/ci-base-digest.sh <version>           prints git.doku-lab.net/doku-code/ci-base:<version>@sha256:<digest>
#                                                  (the value of ci_runner_ci_base_image); fails if it is not published
#   scripts/ci-base-digest.sh --absent <version>  succeeds only if <version> is NOT published (publish-ci-base.yml
#                                                  refuses to push a tag twice)
# No credentials: the registry gives an anonymous pull token for a public package. CI_BASE_REGISTRY and
# CI_BASE_REPOSITORY override the defaults (tests).
set -euo pipefail

registry="${CI_BASE_REGISTRY:-git.doku-lab.net}"
repository="${CI_BASE_REPOSITORY:-doku-code/ci-base}"
absent=no
if [ "${1:-}" = --absent ]; then
  absent=yes
  shift
fi
version="${1:-}"
semver='^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$'
if ! printf '%s\n' "$version" | grep -Eq "$semver"; then
  echo "usage: $0 [--absent] <MAJOR.MINOR.PATCH>" >&2
  exit 2
fi

token="$(curl -fsS "https://${registry}/v2/token?scope=repository:${repository}:pull" |
  python3 -I -c 'import json, sys; print(json.load(sys.stdin)["token"])')"
accept='application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.docker.distribution.manifest.v2+json'
headers="$(mktemp)"
trap 'rm -f "$headers"' EXIT
status="$(curl -sS -o /dev/null -D "$headers" -w '%{http_code}' -I \
  -H "Authorization: Bearer ${token}" -H "Accept: ${accept}" \
  "https://${registry}/v2/${repository}/manifests/${version}")"

if [ "$absent" = yes ]; then
  case "$status" in
    404) echo "${registry}/${repository}:${version} is not published yet"; exit 0 ;;
    200) echo "${registry}/${repository}:${version} exists already: a tag is never pushed twice, choose a new version" >&2; exit 1 ;;
    *) echo "registry answered ${status} for ${version}; refusing" >&2; exit 1 ;;
  esac
fi
if [ "$status" != 200 ]; then
  echo "${registry}/${repository}:${version} is not published (registry answered ${status})" >&2
  exit 1
fi
digest="$(tr -d '\r' < "$headers" | sed -n 's/^[Dd]ocker-[Cc]ontent-[Dd]igest: *//p' | head -n 1)"
if ! printf '%s\n' "$digest" | grep -Eq '^sha256:[0-9a-f]{64}$'; then
  echo "no valid Docker-Content-Digest in the registry's answer for ${version}" >&2
  exit 1
fi
printf '%s/%s:%s@%s\n' "$registry" "$repository" "$version" "$digest"
