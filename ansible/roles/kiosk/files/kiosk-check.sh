#!/bin/bash
# kiosk-check (role kiosk, work package #466): one supervision pass of the rack display's kiosk, run every minute by
# kiosk-check.timer as root, configured by /etc/default/kiosk-check. It reads no secret, and the only address it asks
# is Grafana's (health, and one search through the loopback proxy, marked so the proxy does not count it as the
# browser's). In order:
#   1. the connectors' status (/sys/class/drm), and a reconnect (disconnected -> connected since the last pass);
#   2. whether the browser asked the loopback proxy anything since the last pass (its activity log, which leaves out
#      this script's own probe);
#   3. recovery systemd cannot do itself, unless an operator holds the kiosk (the file $KIOSK_RUN/hold): the egress
#      rule's table gone (a rule set loaded since, which flushes it) is loaded again and the unit restarted; a failed
#      or inactive unit is started again; a reconnect, a page that asked nothing for KIOSK_STALL_SECONDS while the
#      display is meant to be on, or a touch left the screen KIOSK_TOUCH_RESET_SECONDS ago (a tab or a menu opened by
#      hand) restart the unit. The egress rule, a failed or inactive unit and a compositor that does not answer (4.)
#      share a back-off (at once, then 2, 4, 8 ... 60 minutes, kept across boots, reset after 10 minutes of running),
#      so a session that cannot start or keeps hanging is not restarted forever;
#   4. the display hours (when enabled): the outputs off outside [KIOSK_ON, KIOSK_OFF) in KIOSK_TIMEZONE, on inside,
#      through the compositor (wlr-randr, as the kiosk user, on its Wayland socket, 10 s at most: a compositor that
#      does not answer is restarted, with the back-off);
#   5. the brightness over DDC/CI (ddcutil), once per boot and after each reconnect, when enabled;
#   6. Grafana's health from the guest (HTTPS, certificate verified) and through the proxy (signed in);
#   7. the metrics, written whole to KIOSK_METRICS for the Alloy agent's textfile collector.
# Nothing here says the picture is visible: only what the guest can see.
set -u
umask 022

unit=${KIOSK_UNIT:-kiosk.service}
state=${KIOSK_STATE:-/var/lib/kiosk-check}   # counters and the back-off (kept across boots)
run=${KIOSK_RUN:-/run/kiosk-check}           # what is true for this boot only
mkdir -p "$state" "$run"
now=${KIOSK_NOW:-$(date +%s)}   # KIOSK_NOW: the tests' clock
uid=$(id -u "$KIOSK_USER" 2>/dev/null)
gid=$(id -g "$KIOSK_USER" 2>/dev/null)
[[ $uid =~ ^[0-9]+$ && $gid =~ ^[0-9]+$ && $uid -ne 0 ]] || { echo "kiosk-check: no unprivileged user $KIOSK_USER" >&2; exit 1; }
xdg=${KIOSK_XDG_RUNTIME:-/run/user/$uid}   # the session's runtime directory (pam_systemd)
log() { echo "kiosk-check: $*"; }
REASONS="failed inactive stall reconnect touch compositor egress"

number() { local v; v=$(cat "$1" 2>/dev/null); [[ $v =~ ^[0-9]+$ ]] && echo "$v" || echo 0; }
counter() { number "$state/$1"; }
bump() { echo $(( $(counter "$1") + 1 )) > "$state/$1"; }
held=0; [ -e "$run/hold" ] && held=1

recover() {   # $1: the reason, then units to restart with the kiosk's. Restart (or start) the unit, counted.
    local reason=$1; shift
    log "restarting $unit ($reason)"
    systemctl reset-failed "$unit" "$@" 2>/dev/null
    systemctl restart --no-block "$@" "$unit"   # one transaction: the kiosk comes after the units it requires
    bump "recoveries_$reason"
    echo "$now" > "$run/last_activity"   # a restarted page gets the whole stall period again
}
# The recoveries that could repeat without end (a unit that cannot start, a compositor that hangs again, a rule that
# does not load): at once, then not before the back-off's delay (doubling from 2 minutes to an hour). 0: recovered.
recover_with_backoff() {
    local next delay
    next=$(counter backoff_next)
    if [ "$now" -lt "$next" ]; then
        log "$unit: $1, next recovery in $(( next - now )) s (back-off)"
        return 1
    fi
    delay=$(counter backoff_delay)
    delay=$(( delay == 0 ? 120 : delay * 2 )); [ "$delay" -gt 3600 ] && delay=3600
    echo "$delay" > "$state/backoff_delay"; echo $(( now + delay )) > "$state/backoff_next"
    recover "$@"
}

# --- 1. connectors -------------------------------------------------------------------------------------------------
declare -A connected
reconnected=0
for status in "${KIOSK_DRM:-/sys/class/drm}"/card*-*/status; do
    [ -e "$status" ] || continue
    name=${status%/status}; name=${name##*/}; name=${name#card*-}
    [ -n "${KIOSK_CONNECTOR:-}" ] && [ "$name" != "$KIOSK_CONNECTOR" ] && continue
    present=0; [ "$(cat "$status" 2>/dev/null)" = connected ] && present=1
    before=$(cat "$run/connector_$name" 2>/dev/null || echo "$present")
    [ "$before" = 0 ] && [ "$present" = 1 ] && reconnected=1
    echo "$present" > "$run/connector_$name"
    connected[$name]=$present
done
# The named connector missing altogether (the GPU not handed over, its driver absent) is a display not connected.
if [ -n "${KIOSK_CONNECTOR:-}" ] && [ -z "${connected[$KIOSK_CONNECTOR]+set}" ]; then
    connected[$KIOSK_CONNECTOR]=0
    echo 0 > "$run/connector_$KIOSK_CONNECTOR"
fi
any_connected=0
for name in "${!connected[@]}"; do [ "${connected[$name]}" = 1 ] && any_connected=1; done

# --- egress rule ---------------------------------------------------------------------------------------------------
# The table of /etc/kiosk/egress.nft (kiosk-egress.service), which keeps the kiosk user's packets on loopback.
egress_loaded=0
nft list table inet kiosk_egress >/dev/null 2>&1 && egress_loaded=1

# --- 2. activity ---------------------------------------------------------------------------------------------------
active=$(systemctl show -P ActiveState "$unit")
entered=$(systemctl show -P ActiveEnterTimestampMonotonic "$unit")
# Whole seconds, in the shell's own 64-bit arithmetic: an older mawk (Debian 12's, validation CI's image) caps
# printf "%d" at 2^31-1, which microseconds of uptime exceed after 36 minutes.
read -r uptime_s _ < "${KIOSK_UPTIME:-/proc/uptime}"; uptime_s=${uptime_s%%.*}
[[ $uptime_s =~ ^[0-9]+$ ]] || uptime_s=0
running_for=0
if [ "$active" = active ] && [[ $entered =~ ^[0-9]+$ ]] && [ "$entered" -gt 0 ]; then
    running_for=$(( uptime_s - entered / 1000000 )); [ "$running_for" -lt 0 ] && running_for=0
fi
started=$(( now - running_for ))
if [ -s "$KIOSK_ACTIVITY_LOG" ]; then
    echo "$now" > "$run/last_activity"
    : > "$KIOSK_ACTIVITY_LOG"   # nginx appends (O_APPEND): truncating keeps its file
fi
last_activity=$(number "$run/last_activity")
# Never older than the unit's start: a page gets the whole stall period after each start.
[ "$last_activity" -lt "$started" ] && last_activity=$started
last_input=0
[ -e "${KIOSK_INPUT_STAMP:-}" ] && last_input=$(stat -c %Y "$KIOSK_INPUT_STAMP")

# --- display hours: what the outputs should be ---------------------------------------------------------------------
scheduled_on=1
if [ "$KIOSK_HOURS_ENABLED" = true ]; then
    hm=$(TZ="$KIOSK_TIMEZONE" date -d "@$now" +%H%M)
    hm=$((10#$hm)); on=$((10#$KIOSK_ON)); off=$((10#$KIOSK_OFF))
    if [ "$on" -le "$off" ]; then
        { [ "$hm" -ge "$on" ] && [ "$hm" -lt "$off" ]; } || scheduled_on=0
    else   # across midnight
        { [ "$hm" -ge "$on" ] || [ "$hm" -lt "$off" ]; } || scheduled_on=0
    fi
fi

# --- 3. recovery ---------------------------------------------------------------------------------------------------
# A unit that ran 10 minutes has recovered: the back-off starts again from its first step.
if [ "$active" = active ] && [ "$running_for" -ge 600 ]; then rm -f "$state/backoff_delay" "$state/backoff_next"; fi
if [ "$held" = 1 ]; then
    [ "$active" = active ] || log "$unit is $active and held ($run/hold): not started"
    [ "$egress_loaded" = 1 ] || log "the egress rule is not loaded and the kiosk is held: not loaded again"
elif [ "$egress_loaded" = 0 ]; then
    # Loaded again by its unit's restart; the kiosk restarts with it (and starts, if it was not running).
    recover_with_backoff egress kiosk-egress.service && active=restarting
elif [ "$active" = failed ] || [ "$active" = inactive ]; then
    recover_with_backoff "$active" && active=restarting
elif [ "$active" = active ] && [ "$reconnected" = 1 ] && [ "$KIOSK_RESTART_ON_RECONNECT" = true ]; then
    recover reconnect; active=restarting
elif [ "$active" = active ] && [ "$scheduled_on" = 1 ] && [ "$running_for" -ge "$KIOSK_STALL_SECONDS" ] \
        && [ $(( now - last_activity )) -ge "$KIOSK_STALL_SECONDS" ]; then
    recover stall; active=restarting
elif [ "$active" = active ] && [ "${KIOSK_TOUCH_RESET_SECONDS:-0}" -gt 0 ] && [ "$last_input" -gt "$started" ] \
        && [ $(( now - last_input )) -ge "$KIOSK_TOUCH_RESET_SECONDS" ]; then
    recover touch; active=restarting
fi

# --- 4. outputs through the compositor -----------------------------------------------------------------------------
wayland() {   # a Wayland client as the kiosk user, on the session's socket, 10 s at most (124: no answer)
    local socket
    socket=$(find "$xdg" -maxdepth 1 -name 'wayland-[0-9]*' -type s -printf '%f\n' 2>/dev/null | sort | head -n1)
    [ -n "$socket" ] || return 1
    timeout 10 setpriv --reuid="$uid" --regid="$gid" --init-groups --reset-env \
        env XDG_RUNTIME_DIR="$xdg" WAYLAND_DISPLAY="$socket" "$@"
}
declare -A enabled
if [ "$active" = active ]; then
    outputs=$(wayland wlr-randr 2>/dev/null); answer=$?
    if [ "$answer" = 124 ]; then
        [ "$held" = 1 ] || recover_with_backoff compositor
    elif [ "$answer" = 0 ]; then
        while read -r name on_off; do
            [ -n "${KIOSK_CONNECTOR:-}" ] && [ "$name" != "$KIOSK_CONNECTOR" ] && continue
            if [ "$on_off" = yes ]; then enabled[$name]=1; else enabled[$name]=0; fi
            [ "$KIOSK_HOURS_ENABLED" = true ] || continue
            if [ "$scheduled_on" = 0 ] && [ "${enabled[$name]}" = 1 ]; then
                wayland wlr-randr --output "$name" --off && enabled[$name]=0 && log "output $name off (display hours)"
            elif [ "$scheduled_on" = 1 ] && [ "${enabled[$name]}" = 0 ]; then
                wayland wlr-randr --output "$name" --on && enabled[$name]=1 && log "output $name on (display hours)"
            fi
        done < <(awk '/^[^ ]/ {name = $1} /^  Enabled:/ {print name, $2}' <<< "$outputs")
    fi
fi

# --- 5. brightness -------------------------------------------------------------------------------------------------
brightness_applied=$(number "$run/brightness_applied")
if [ "$KIOSK_BRIGHTNESS_METHOD" = ddcci ] && [ "$any_connected" = 1 ] \
        && { [ ! -e "$run/brightness_tried" ] || [ "$reconnected" = 1 ]; }; then
    if timeout 30 ddcutil --noverify setvcp 10 "$KIOSK_BRIGHTNESS" >/dev/null 2>&1; then
        brightness_applied=1; log "brightness $KIOSK_BRIGHTNESS % set over DDC/CI"
    else
        brightness_applied=0; log "brightness not set: no display answered over DDC/CI"
    fi
    touch "$run/brightness_tried"   # after ddcutil returned: a pass stopped meanwhile tries again
    echo "$brightness_applied" > "$run/brightness_applied"
fi

# --- 6. Grafana ----------------------------------------------------------------------------------------------------
probe() { curl -fsS -o /dev/null --max-time 10 --proto '=https,http' "$@" >/dev/null 2>&1 && echo 1 || echo 0; }
grafana_reachable=$(probe "$KIOSK_GRAFANA_HEALTH")
# Through the proxy, a request that needs a signed-in identity: 200 only with a valid token. The header keeps it out
# of the proxy's activity log, which must show the browser's requests alone (the stall detection above).
signed_in=$(probe -H "X-Kiosk-Check: 1" "$KIOSK_PROXY_SIGNED_IN")

# --- 7. metrics ----------------------------------------------------------------------------------------------------
tmp=$(mktemp "${KIOSK_METRICS}.XXXXXX") || exit 1
trap 'rm -f "$tmp"' EXIT   # a pass that stops before the rename leaves no partial file
{
    echo "# HELP kiosk_check_timestamp_seconds When kiosk-check last ran to its end."
    echo "# TYPE kiosk_check_timestamp_seconds gauge"
    echo "kiosk_check_timestamp_seconds $now"
    echo "# HELP kiosk_display_connected A DRM connector of the guest reports a display (1) or none (0)."
    echo "# TYPE kiosk_display_connected gauge"
    for name in "${!connected[@]}"; do echo "kiosk_display_connected{connector=\"$name\"} ${connected[$name]}"; done
    echo "# HELP kiosk_output_enabled The compositor drives this output (1) or has it off (0)."
    echo "# TYPE kiosk_output_enabled gauge"
    for name in "${!enabled[@]}"; do echo "kiosk_output_enabled{connector=\"$name\"} ${enabled[$name]}"; done
    echo "# HELP kiosk_display_hours_enabled The display hours are configured (1) or the output is always on (0)."
    echo "# TYPE kiosk_display_hours_enabled gauge"
    if [ "$KIOSK_HOURS_ENABLED" = true ]; then echo "kiosk_display_hours_enabled 1"; else echo "kiosk_display_hours_enabled 0"; fi
    echo "# HELP kiosk_display_scheduled_on The display hours want the output on now (1) or off (0)."
    echo "# TYPE kiosk_display_scheduled_on gauge"
    echo "kiosk_display_scheduled_on $scheduled_on"
    echo "# HELP kiosk_browser_last_request_timestamp_seconds When the browser last asked the loopback proxy anything."
    echo "# TYPE kiosk_browser_last_request_timestamp_seconds gauge"
    echo "kiosk_browser_last_request_timestamp_seconds $last_activity"
    echo "# HELP kiosk_egress_loaded The egress rule's table (the kiosk user's packets stay on loopback) is loaded."
    echo "# TYPE kiosk_egress_loaded gauge"
    echo "kiosk_egress_loaded $egress_loaded"
    echo "# HELP kiosk_held An operator holds the kiosk (no automatic start or restart)."
    echo "# TYPE kiosk_held gauge"
    echo "kiosk_held $held"
    echo "# HELP kiosk_recoveries_total Restarts of the kiosk unit by kiosk-check, by reason (systemd's own: node_systemd_service_restart_total)."
    echo "# TYPE kiosk_recoveries_total counter"
    for reason in $REASONS; do echo "kiosk_recoveries_total{reason=\"$reason\"} $(counter "recoveries_$reason")"; done
    echo "# HELP kiosk_grafana_reachable Grafana's health endpoint answers the guest over HTTPS with a valid certificate."
    echo "# TYPE kiosk_grafana_reachable gauge"
    echo "kiosk_grafana_reachable $grafana_reachable"
    echo "# HELP kiosk_grafana_signed_in Grafana accepts the kiosk's identity through the loopback proxy."
    echo "# TYPE kiosk_grafana_signed_in gauge"
    echo "kiosk_grafana_signed_in $signed_in"
    echo "# HELP kiosk_brightness_applied The brightness was set over DDC/CI since boot or the last reconnect."
    echo "# TYPE kiosk_brightness_applied gauge"
    echo "kiosk_brightness_applied $brightness_applied"
} > "$tmp"
chmod 0644 "$tmp"
mv -f "$tmp" "$KIOSK_METRICS"
