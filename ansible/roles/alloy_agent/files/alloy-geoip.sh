#!/bin/bash
# Managed by Ansible (role alloy_agent), on the observability VM only. The GeoIP databases of the firewall log
# pipeline (docs/guides/firewall-log-pipeline.md, work package #399): <dir>/city.mmdb and <dir>/asn.mmdb.
#
#   alloy-geoip ensure   copies the empty placeholder to each database file that is missing. Alloy refuses its whole
#                        configuration when a stage.geoip file is missing: run before every start of Alloy.
#   alloy-geoip update   downloads the configured source, checks it, installs it when its content differs; then, as a
#                        step of its own whatever the download did, expires a database not refreshed for
#                        GEOIP_MAX_AGE_DAYS (GeoLite2's licence); restarts Alloy only when a file changed.
#
# Settings: /etc/alloy-geoip/source.env (the unit's EnvironmentFile, no secret). The MaxMind credential is a curl
# configuration file (user = "<account id>:<licence key>") that systemd passes as $CREDENTIALS_DIRECTORY/maxmind:
# never an argument or an environment variable. curl sends it to the download host only (a redirect to another host
# goes without it). Nothing but the source's URLs is contacted.
set -euo pipefail

dir=${GEOIP_DIR:-/var/lib/alloy-geoip}
placeholders=${GEOIP_PLACEHOLDERS:-/usr/local/share/alloy-geoip}
kinds=(city asn)
declare -A types=([city]='GeoLite2-City|DBIP-City-Lite' [asn]='GeoLite2-ASN|DBIP-ASN-Lite')
changed=0
failed=0
work=""

log() { echo "alloy-geoip: $*"; }

ensure() {
	local kind
	for kind in "${kinds[@]}"; do
		if [ ! -e "$dir/$kind.mmdb" ]; then
			install -m 0644 "$placeholders/$kind.mmdb" "$dir/$kind.mmdb"
			log "$kind: placeholder put in place (no database: events carry no GeoIP fields)"
		fi
	done
}

# put <kind> <file>: replace the database by <file> when the content differs (rename: never half a file).
put() {
	cmp -s "$2" "$dir/$1.mmdb" && return 1
	install -m 0644 "$2" "$dir/.$1.mmdb.new"
	mv -f "$dir/.$1.mmdb.new" "$dir/$1.mmdb"
	changed=1
}

fetch() {
	local args=(--fail --silent --show-error --location --proto "=https" --proto-redir "=https" --max-time 900
		--max-filesize "$GEOIP_MAX_DOWNLOAD" --output "$2")
	if [ "${GEOIP_CREDENTIAL:-no}" = yes ]; then
		args+=(--config "${CREDENTIALS_DIRECTORY:?no credential passed (LoadCredential=maxmind)}/maxmind")
	fi
	curl "${args[@]}" "$1"
}

# download <kind> <work>: the checked database of the source at <work>/<kind>.mmdb.
download() {
	local kind=$1 work=$2 prefix="GEOIP_${1^^}"
	local url_var="${prefix}_URL" sha_var="${prefix}_SHA256_URL" packaging_var="${prefix}_PACKAGING"
	local url=${!url_var} sha=${!sha_var:-} packaging=${!packaging_var} urls=() candidate got=""
	if [[ $url == *'{month}'* ]]; then # DB-IP: this month's file, else last month's (not out yet)
		urls=("${url//\{month\}/$(date -u +%Y-%m)}" "${url//\{month\}/$(date -u -d "$(date -u +%Y-%m-01) -1 day" +%Y-%m)}")
	else
		urls=("$url")
	fi
	for candidate in "${urls[@]}"; do
		if fetch "$candidate" "$work/$kind.download"; then got=$candidate && break; fi
	done
	[ -n "$got" ] || { log "$kind: download failed"; return 1; }
	if [ -n "$sha" ]; then
		fetch "$sha" "$work/$kind.sha256" || { log "$kind: checksum download failed"; return 1; }
		if [ "$(cut -d' ' -f1 <"$work/$kind.sha256")" != "$(sha256sum <"$work/$kind.download" | cut -d' ' -f1)" ]; then
			log "$kind: SHA-256 differs from the published one"
			return 1
		fi
	fi
	# Decompression capped: at most GEOIP_MAX_DATABASE bytes are kept, and a larger result is refused.
	set +o pipefail
	case $packaging in
	tar.gz) tar -xzOf "$work/$kind.download" --wildcards '*.mmdb' ;;
	gz) gzip -dc "$work/$kind.download" ;;
	*) cat "$work/$kind.download" ;;
	esac 2>/dev/null | head -c "$((GEOIP_MAX_DATABASE + 1))" >"$work/$kind.mmdb"
	set -o pipefail
	local size
	size=$(stat -c %s "$work/$kind.mmdb")
	if [ "$size" -eq 0 ] || [ "$size" -gt "$GEOIP_MAX_DATABASE" ]; then
		log "$kind: unpacked database empty or larger than $GEOIP_MAX_DATABASE bytes"
		return 1
	fi
	# A MaxMind DB ends with its metadata: a truncated, HTML or wrong-kind file lacks the marker or the type.
	if ! tail -c 131072 "$work/$kind.mmdb" | grep -a -q -F 'MaxMind.com' ||
		! tail -c 131072 "$work/$kind.mmdb" | grep -a -q -E "${types[$kind]}"; then
		log "$kind: not a $kind database of the expected type"
		return 1
	fi
}

update() {
	ensure
	local kind
	if [ -n "${GEOIP_SOURCE:-}" ]; then
		work=$(mktemp -d "$dir/.work.XXXXXX")
		trap 'rm -rf "${work:?}"' EXIT
		for kind in "${kinds[@]}"; do
			if download "$kind" "$work"; then
				touch "$dir/$kind.ok"
				if put "$kind" "$work/$kind.mmdb"; then log "$kind: $GEOIP_SOURCE database installed"; else log "$kind: unchanged"; fi
			else
				failed=1
			fi
		done
	fi
	# Expiry, whatever the download did.
	for kind in "${kinds[@]}"; do
		if [ -z "${GEOIP_SOURCE:-}" ]; then
			if put "$kind" "$placeholders/$kind.mmdb"; then log "$kind: no source configured: placeholder put in place"; fi
		elif [ "${GEOIP_MAX_AGE_DAYS:-30}" -gt 0 ] && [ -z "$(find "$dir/$kind.ok" -mtime "-${GEOIP_MAX_AGE_DAYS:-30}" 2>/dev/null)" ]; then
			if put "$kind" "$placeholders/$kind.mmdb"; then log "$kind: no successful update for ${GEOIP_MAX_AGE_DAYS:-30} days: placeholder put in place"; fi
		fi
	done
	if [ "$changed" = 1 ]; then
		systemctl try-restart alloy.service
		log "Alloy restarted to load the databases"
	fi
	return "$failed"
}

case ${1:-} in
ensure) ensure ;;
update) update ;;
*)
	echo "usage: alloy-geoip ensure|update" >&2
	exit 2
	;;
esac
