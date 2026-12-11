#!/bin/bash
# Managed by Ansible (role alloy_agent), on the observability VM only. The GeoIP databases of the firewall log
# pipeline (docs/guides/firewall-log-pipeline.md, work packages #399 and #406): <dir>/city.mmdb and <dir>/asn.mmdb.
#
#   alloy-geoip ensure   copies the empty placeholder to each database file that is missing. Alloy refuses its whole
#                        configuration when a stage.geoip file is missing: run before every start of Alloy.
#   alloy-geoip update   downloads the configured source, validates it (type, size, a real IPv4 and IPv6 lookup with
#                        mmdblookup, run as nobody), installs it when its content differs and it is not older than the
#                        installed one: a candidate that fails stays out and the installed database stays. Then, as a
#                        step of its own whatever the download did and only where the source's licence asks for it
#                        (GEOIP_EXPIRE, GeoLite2), expires a database not refreshed for GEOIP_MAX_AGE_DAYS. Restarts
#                        Alloy only when a file changed, keeping the replaced file as <kind>.mmdb.prev until Alloy is
#                        active again (else the previous files go back). On exit, however it ends, writes the
#                        databases' build time and the run's result for node_exporter's textfile collector
#                        (GEOIP_METRICS_DIR): "failed" unless the run reached its end.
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
# The field a real lookup must answer, and the smallest plausible database (GeoLite2 City about 60 MB, DB-IP City Lite
# about 125 MB; both ASN databases about 10 MB).
declare -A fields=([city]='country iso_code' [asn]='autonomous_system_number')
declare -A minimum=([city]=${GEOIP_CITY_MIN_SIZE:-20971520} [asn]=${GEOIP_ASN_MIN_SIZE:-2097152})
read -r -a addresses <<<"${GEOIP_CHECK_ADDRESSES:-1.1.1.1 2606:4700:4700::1111}"
changed=()
failed=0
completed=0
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

# put <kind> <file>: replace the database by <file> when the content differs (rename: never half a file), keeping the
# replaced one as <kind>.mmdb.prev until Alloy has loaded the new one (settle). Returns 0 when replaced, 1 when
# unchanged, 2 when it could not be written (disk full): the old file stays, the partial copy is removed. Called in
# `if`, where set -e does not apply: every step is chained.
put() {
	cmp -s "$2" "$dir/$1.mmdb" && return 1
	if install -m 0644 "$2" "$dir/.$1.mmdb.new" && ln -f "$dir/$1.mmdb" "$dir/$1.mmdb.prev" &&
		mv -f "$dir/.$1.mmdb.new" "$dir/$1.mmdb"; then
		changed+=("$1")
		return 0
	fi
	rm -f "$dir/.$1.mmdb.new" "$dir/$1.mmdb.prev"
	log "$1: could not write the database (the installed one stays)"
	return 2
}

# as_nobody <command...>: a downloaded file is parsed (libmaxminddb) without root's rights.
as_nobody() {
	if [ "$(id -u)" = 0 ]; then
		setpriv --reuid=nobody --regid=nogroup --clear-groups -- "$@"
	else
		"$@"
	fi
}

# build_time <file>: the database's build time from its metadata; 0 for the placeholder or an unreadable file.
build_time() {
	local kind=$1 file=$2 epoch
	if cmp -s "$file" "$placeholders/$kind.mmdb"; then
		echo 0
		return 0
	fi
	epoch=$(as_nobody mmdblookup --file "$file" --ip "${addresses[0]}" --verbose 2>&1 |
		sed -n 's/^ *Build epoch: *\([0-9][0-9]*\).*/\1/p' || true)
	echo "${epoch:-0}"
}

# One transfer: at most 180 s. A run makes at most 4 (two files and their checksums, or two months of two files):
# 720 s, under the unit's TimeoutStartSec (15 min), so the expiry step always gets its turn.
fetch() {
	local args=(--fail --silent --show-error --location --proto "=https" --proto-redir "=https" --connect-timeout 30
		--max-time 180 --max-filesize "$GEOIP_MAX_DOWNLOAD" --output "$2")
	if [ "${GEOIP_CREDENTIAL:-no}" = yes ]; then
		if [ ! -r "${CREDENTIALS_DIRECTORY:-}/maxmind" ]; then
			log "no MaxMind credential passed (LoadCredential=maxmind)"
			return 1
		fi
		args+=(--config "$CREDENTIALS_DIRECTORY/maxmind")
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
	# Decompression capped: at most GEOIP_MAX_DATABASE + 1 bytes are kept, and a larger result is refused (the
	# decompressor may then die of SIGPIPE: that status does not matter). A result within the cap was read to its
	# end, so the decompressor must have succeeded: a corrupt archive (CRC, truncation) is refused.
	local status size
	set +o pipefail
	case $packaging in
	tar.gz) tar -xzOf "$work/$kind.download" --wildcards '*.mmdb' ;;
	gz) gzip -dc "$work/$kind.download" ;;
	*) cat "$work/$kind.download" ;;
	esac 2>/dev/null | head -c "$((GEOIP_MAX_DATABASE + 1))" >"$work/$kind.mmdb"
	status=("${PIPESTATUS[@]}")
	set -o pipefail
	size=$(stat -c %s "$work/$kind.mmdb")
	if [ "$size" -eq 0 ] || [ "$size" -gt "$GEOIP_MAX_DATABASE" ]; then
		log "$kind: unpacked database empty or larger than $GEOIP_MAX_DATABASE bytes"
		return 1
	fi
	if [ "${status[0]}" -ne 0 ] || [ "${status[1]}" -ne 0 ]; then
		log "$kind: unpacking failed (status ${status[*]}): corrupt archive"
		return 1
	fi
	# A MaxMind DB ends with its metadata: a truncated, HTML or wrong-kind file lacks the marker or the type.
	if ! tail -c 131072 "$work/$kind.mmdb" | grep -a -q -F 'MaxMind.com' ||
		! tail -c 131072 "$work/$kind.mmdb" | grep -a -q -E "${types[$kind]}"; then
		log "$kind: not a $kind database of the expected type"
		return 1
	fi
	if [ "$size" -lt "${minimum[$kind]}" ]; then
		log "$kind: $size bytes, less than the plausible ${minimum[$kind]}"
		return 1
	fi
	lookups "$kind" "$work/$kind.mmdb"
}

# lookups <kind> <file>: each check address (one IPv4, one IPv6) must answer the kind's field in <file>, read by
# libmaxminddb (mmdblookup), a reader other than Alloy's.
lookups() {
	local address answer path
	read -r -a path <<<"${fields[$1]}"
	for address in "${addresses[@]}"; do
		if ! answer=$(as_nobody mmdblookup --file "$2" --ip "$address" "${path[@]}" 2>&1) || [[ $answer != *'<'* ]]; then
			log "$1: no ${fields[$1]} for $address in the downloaded database: ${answer//$'\n'/ }"
			return 1
		fi
	done
}

# metrics: the installed databases' build time (their metadata; 0 for the placeholder) and this run's result, as
# node_exporter text for Alloy's textfile collector, replaced whole. Nothing without a source.
metrics() {
	local out=${GEOIP_METRICS_DIR:-} kind
	[ -n "$out" ] || return 0
	if [ -z "${GEOIP_SOURCE:-}" ]; then
		rm -f "$out/alloy-geoip.prom"
		return 0
	fi
	if ! {
		echo "# HELP alloy_geoip_database_build_timestamp_seconds When the installed GeoIP database was built (0: placeholder or unreadable)."
		echo "# TYPE alloy_geoip_database_build_timestamp_seconds gauge"
		for kind in "${kinds[@]}"; do
			echo "alloy_geoip_database_build_timestamp_seconds{database=\"$kind\",source=\"$GEOIP_SOURCE\"} $(build_time "$kind" "$dir/$kind.mmdb")"
		done
		echo "# HELP alloy_geoip_update_success Whether the last run of alloy-geoip update succeeded (1) or failed (0)."
		echo "# TYPE alloy_geoip_update_success gauge"
		echo "alloy_geoip_update_success{source=\"$GEOIP_SOURCE\"} $((1 - failed))"
		echo "# HELP alloy_geoip_update_timestamp_seconds When alloy-geoip update last ended."
		echo "# TYPE alloy_geoip_update_timestamp_seconds gauge"
		echo "alloy_geoip_update_timestamp_seconds{source=\"$GEOIP_SOURCE\"} $(date +%s)"
	} >"$out/.alloy-geoip.prom.new" || ! mv -f "$out/.alloy-geoip.prom.new" "$out/alloy-geoip.prom"; then
		rm -f "$out/.alloy-geoip.prom.new"
		log "could not write the metrics to $out"
	fi
}

# restart: Alloy reads its databases only when it starts. When it was active and is not active once the restart has
# settled (it refuses its whole configuration for a file it cannot read), the previous files go back and it is
# restarted again; the run fails. A failed systemctl call fails the run, it does not abort it.
restart() {
	local kind was_active=no
	systemctl is-active --quiet alloy.service && was_active=yes
	if ! systemctl try-restart alloy.service; then
		log "the restart of Alloy failed"
		failed=1
	fi
	sleep "${GEOIP_SETTLE_SECONDS:-15}"
	if [ "$was_active" = yes ] && ! systemctl is-active --quiet alloy.service; then
		log "Alloy is not active with the new databases (${changed[*]}): the previous ones are put back"
		failed=1
		for kind in "${changed[@]}"; do
			[ ! -e "$dir/$kind.mmdb.prev" ] || mv -f "$dir/$kind.mmdb.prev" "$dir/$kind.mmdb" || log "$kind: could not put the previous database back"
		done
		systemctl try-restart alloy.service || log "the restart of Alloy failed"
		return 0
	fi
	log "Alloy restarted to load the databases (${changed[*]})"
	for kind in "${changed[@]}"; do rm -f "$dir/$kind.mmdb.prev"; done
}

# finish (EXIT): the metrics, whatever ended the run; "failed" unless it reached its end.
finish() {
	[ "$completed" = 1 ] || failed=1
	[ -z "$work" ] || rm -rf "$work"
	metrics
}

update() {
	trap finish EXIT
	trap 'exit 143' TERM INT
	ensure
	local kind candidate installed
	if [ -n "${GEOIP_SOURCE:-}" ]; then
		work=$(mktemp -d "$dir/.work.XXXXXX")
		chmod 0755 "$work" # read by nobody (as_nobody)
		for kind in "${kinds[@]}"; do
			if ! download "$kind" "$work"; then
				failed=1
				continue
			fi
			# Never back in time: last month's file (the {month} fallback after a timeout) over this month's.
			candidate=$(build_time "$kind" "$work/$kind.mmdb")
			installed=$(build_time "$kind" "$dir/$kind.mmdb")
			if [ "$candidate" -lt "$installed" ]; then
				log "$kind: the downloaded database (built $candidate) is older than the installed one (built $installed): kept out"
				continue
			fi
			if put "$kind" "$work/$kind.mmdb"; then
				touch "$dir/$kind.ok"
				log "$kind: $GEOIP_SOURCE database installed"
			elif [ $? -eq 1 ]; then
				touch "$dir/$kind.ok"
				log "$kind: unchanged"
			else
				failed=1
			fi
		done
	fi
	# Expiry, whatever the download did: GeoLite2's licence only (GEOIP_EXPIRE); a DB-IP database stays in use, and the
	# freshness alert (GeoIPDatabaseStale) says when it is old.
	for kind in "${kinds[@]}"; do
		local reason=""
		if [ -z "${GEOIP_SOURCE:-}" ]; then
			reason="no source configured"
		elif [ "${GEOIP_EXPIRE:-no}" = yes ] && [ "${GEOIP_MAX_AGE_DAYS:-30}" -gt 0 ] &&
			[ -z "$(find "$dir/$kind.ok" -mtime "-${GEOIP_MAX_AGE_DAYS:-30}" 2>/dev/null)" ]; then
			reason="no successful update for ${GEOIP_MAX_AGE_DAYS:-30} days"
		fi
		[ -n "$reason" ] || continue
		if put "$kind" "$placeholders/$kind.mmdb"; then
			log "$kind: $reason: placeholder put in place"
		elif [ $? -eq 2 ]; then
			failed=1
		fi
	done
	[ "${#changed[@]}" -eq 0 ] || restart
	completed=1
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
