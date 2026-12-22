#!/usr/bin/env bash
# The persistence check's port-forward (#758, review 1): make penpot-persistence-check and penpot-persistence-cleanup.
#
#   scripts/penpot-persistence-forward.sh <python> run|cleanup <state-file>
#
# kubectl picks a free local port on 127.0.0.1 itself (":6060") and holds it, so no port chosen in advance can already
# belong to another process on this shared host, and the test identity's password goes only to the forward kubectl
# reports. The check starts once kubectl has printed its "Forwarding from 127.0.0.1:<port>" line, the forward is still
# alive and the backend's /readyz answers 2xx through it (curl -f); otherwise it stops with kubectl's own output. The
# forward is stopped on exit. Environment: KUBECTL (default "kubectl --context doku-lab"), PENPOT_FORWARD_WAIT (tries,
# half a second apart, default 60).
set -euo pipefail

if [ "$#" -ne 3 ] || { [ "$2" != run ] && [ "$2" != cleanup ]; }; then
	echo "usage: $0 <python> run|cleanup <state-file>" >&2
	exit 2
fi
python="$1" action="$2" state="$3"
read -r -a kubectl <<<"${KUBECTL:-kubectl --context doku-lab}"
log="$(mktemp)"
pf=""
# shellcheck disable=SC2329  # run by the EXIT trap
stop() {
	if [ -n "$pf" ]; then kill "$pf" 2>/dev/null || true; fi
	rm -f "$log"
}
trap stop EXIT

"${kubectl[@]}" -n penpot port-forward --address 127.0.0.1 service/penpot-backend :6060 >"$log" 2>&1 &
pf=$!

port=""
ready=""
for _ in $(seq 1 "${PENPOT_FORWARD_WAIT:-60}"); do
	if ! kill -0 "$pf" 2>/dev/null; then
		echo "penpot-persistence: the port-forward ended before the check started; kubectl said:" >&2
		sed 's/^/  /' "$log" >&2
		exit 1
	fi
	if [ -z "$port" ]; then
		port="$(sed -n 's/^Forwarding from 127\.0\.0\.1:\([0-9][0-9]*\) -> [0-9][0-9]*$/\1/p' "$log" | head -n 1)"
	fi
	if [ -n "$port" ] && curl -fsS --max-time 2 -o /dev/null "http://127.0.0.1:$port/readyz" 2>/dev/null; then
		ready=yes
		break
	fi
	sleep 0.5
done
if [ -z "$ready" ]; then
	echo "penpot-persistence: no ready backend through the port-forward (port ${port:-not reported}); kubectl said:" >&2
	sed 's/^/  /' "$log" >&2
	exit 1
fi

rc=0
"$python" "$(dirname "$0")/penpot-persistence-check.py" "$action" "http://127.0.0.1:$port" "$state" || rc=$?
if ! kill -0 "$pf" 2>/dev/null; then
	echo "penpot-persistence: the port-forward ended during the check; kubectl said:" >&2
	sed 's/^/  /' "$log" >&2
	[ "$rc" -ne 0 ] || rc=1
fi
exit "$rc"
