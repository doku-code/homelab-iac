---
id: GUIDE-rack-display-kiosk
title: Rack display kiosk
summary: "The rack display's kiosk: Cage and Chromium on Debian 13, a Grafana playlist through a loopback proxy holding a read-only token; recovery, display hours, health, what is unverified"
type: guide
status: current
importance: 3
created: 2026-12-11
updated: 2026-12-11
tags: [guide, kiosk, grafana, observability]
related: [REF-grafana-kiosk-1-0-14-cage-0-2-0-and-chromium-156-for-an-unat]
source_paths: [ansible/roles/kiosk, ansible/playbooks/configure-kiosk.yml, tests/kiosk.py]
---

# Rack display kiosk

The rack display (2560×720) shows a Grafana playlist, signed in without a person, and recovers by itself. The kiosk
VM is work package #465 and the Grafana side (service account, playlist `rack-display`) is #467. This page covers the
guest's configuration: role `kiosk` (work package #466, parent #464). Why these components and not grafana-kiosk is
in the [reference](../reference/external/grafana-kiosk-1-0-14-cage-0-2-0-and-chromium-156-for-an-unat.md).

## What runs

| Piece | What | As |
|---|---|---|
| `kiosk.service` | Cage (a Wayland kiosk compositor) with Chromium as its only client, in `--kiosk` mode, on tty7, opening `http://127.0.0.1:8099/playlists/play/rack-display?kiosk` | user `kiosk` (no password, no shell), seat session through PAM (`/etc/pam.d/kiosk`, `pam_systemd`); only `chvt` runs as root |
| nginx, site `kiosk-proxy` | listens on 127.0.0.1:8099 only and adds the token as `Authorization: Bearer`. It goes to Grafana over HTTPS and verifies the certificate. When Grafana or the network is missing it answers 503 with a page that reloads every 15 s | master root, workers `www-data` |
| `/etc/nginx/kiosk-token.conf` | the token, the only place it is written | mode 0600, root |
| Chromium policies | `/etc/chromium/policies/managed/kiosk.json`: only the proxy's origin can be opened; no developer tools, downloads, sign-in or password manager | — |
| `kiosk-check.timer` → `kiosk-check.service` | every minute: health metrics, the recoveries systemd cannot see, display hours, brightness | root, reads no secret |

There is no desktop environment and no display manager. The guest boots into `graphical.target`, and the kiosk unit
is the only thing on screen. The browser keeps its sandbox. The role refuses `--no-sandbox`, certificate switches and
remote debugging (`kiosk_forbidden_flags`). Each start gets a fresh browser profile in `/run/kiosk`.

## Recovery

| Failure | What recovers it |
|---|---|
| Browser crash or exit | Cage exits with it, and `Restart=always` starts both again after 5 s |
| Compositor crash | the same unit |
| Too many restarts (20 in 10 minutes) | systemd marks the unit failed. `kiosk-check` resets it and starts it again on its next pass (`kiosk_recoveries_total{reason="failed"}`) |
| Grafana or the network unavailable at start or later | the proxy's retry page reloads every 15 s. Inside Grafana, the playlist's own queries retry |
| Page stuck: the browser asked the proxy nothing for 15 minutes while the display should be on | `kiosk-check` restarts the unit (`reason="stall"`) |
| Display unplugged and plugged again | Cage handles output hotplug. In addition, `kiosk-check` restarts the unit after a reconnect (`reason="reconnect"`, `kiosk_restart_on_reconnect`) and sets the brightness again |

How the lead can test each case on the guest:

- browser crash: `pkill -f chromium`;
- compositor crash: `pkill cage`;
- failed unit: `systemctl kill -s KILL kiosk` 21 times;
- network or Grafana loss: a firewall rule for Grafana's address;
- display loss: the cable.

## Changing the URL, the hours and the brightness

All in the inventory (host or group vars for `kiosk`), then `make kiosk-configure` (below). The defaults are in
`ansible/roles/kiosk/defaults/main.yml`.

- **Grafana:** `kiosk_grafana_url` (HTTPS only) and `kiosk_grafana_path` (another playlist or dashboard, e.g.
  `/d/<uid>?kiosk`). The policies follow by themselves, because the browser only ever sees the proxy's origin.
- **Display hours:** `kiosk_display_hours_enabled: true`, `kiosk_display_on: "07:00"`, `kiosk_display_off: "23:00"`,
  in `kiosk_display_timezone` (America/Toronto). They are **off by default**: the output stays on. A window across
  midnight (on 22:00, off 06:00) works. Mechanism: `kiosk-check` turns Cage's output off and on with `wlr-randr`,
  through Cage's output management, as the kiosk user. Cage has no output power protocol, so `wlopm` does not work.
  While the output is off, the stall restart is suspended.
- **Brightness:** `kiosk_brightness_percent` (40) with `kiosk_brightness_method: ddcci`. `ddcutil setvcp 10` over the
  display's DDC/CI (`i2c-dev` is loaded at boot). It is set once per boot and after each reconnect;
  `kiosk_brightness_applied` reports whether the display answered. `none` leaves the display's own setting. The
  display's HID is not used (experimental), and no firmware is changed.
- **Connector:** `kiosk_connector` (e.g. `HDMI-A-1`) limits the connector metrics and the hours to one output. When it
  is empty, all connectors count.

## Deploying

The lead deploys from the operator workstation. The token is never in Git:

```sh
scripts/secrets.py run /kiosk -- make kiosk-configure KIOSK_CONFIGURE_APPROVED=yes
```

The inventory comes from the kiosk VM's root (`KIOSK_DIR`, default `terraform/stacks/kiosk`, output
`ansible_inventory`), or from `KIOSK_INVENTORY=<file with the group kiosk>`. Add `KIOSK_ANSIBLE_ARGS=--check` for a dry
run. To rotate the token: change it in the store, then run the same command. nginx is reloaded, and the browser keeps
its page. `make kiosk-check` runs the offline tests.

## Health

The guest's Alloy agent (role `alloy_agent`) reports two things:

- the systemd state and restart counts of `kiosk.service` and `nginx.service`;
- through the textfile collector (`/var/lib/kiosk-metrics/kiosk.prom`), the metrics below.

| Metric | Means |
|---|---|
| `kiosk_display_connected{connector}` | the DRM connector reports a display |
| `kiosk_output_enabled{connector}` | the compositor drives the output (off during display hours) |
| `kiosk_display_hours_enabled`, `kiosk_display_scheduled_on` | the schedule, and what it wants now |
| `kiosk_grafana_reachable` | Grafana's health endpoint answers the guest over HTTPS with a valid certificate |
| `kiosk_grafana_signed_in` | Grafana accepts the kiosk's token, checked through the proxy |
| `kiosk_browser_last_request_timestamp_seconds` | the last time the browser asked the proxy anything |
| `kiosk_recoveries_total{reason}` | `kiosk-check`'s restarts: `failed`, `stall` or `reconnect` |
| `kiosk_brightness_applied` | the display accepted the brightness over DDC/CI |
| `kiosk_check_timestamp_seconds` | the last full pass |

Each question has its own name:

- the VM is running: `HostSilent`, as for every guest;
- the kiosk is running;
- Grafana is reachable;
- a display is connected.

**Nothing says the picture is visible.** The guest cannot see the panel. A connected and enabled output with a
running kiosk is as far as it goes.

Alerts (group `kiosk` in `services/observability/alerts.yml`). None fires while the VM is down; that is HostSilent's
case.

| Alert | Severity | Means |
|---|---|---|
| `KioskNotRunning` | critical | `kiosk.service` not active for 5 minutes |
| `KioskDisplayDisconnected` | critical | no connector reports a display for 5 minutes while the guest reports |
| `KioskGrafanaUnreachable` | warning | Grafana's health unreachable from the guest for 10 minutes |
| `KioskGrafanaRefused` | warning | Grafana answers but refuses the token for 10 minutes |
| `KioskRestartingOften` | warning | 5 or more restarts in an hour (systemd's and `kiosk-check`'s) |
| `KioskSupervisionStale` | warning | `kiosk-check` has not finished a pass for 10 minutes |

## Looking at it remotely

- **The metrics and alerts above:** Grafana (Explore, `kiosk_*` and `node_systemd_unit_state{name="kiosk.service"}`).
- **Over SSH (key only):**
  - `systemctl status kiosk nginx kiosk-check.timer`;
  - `journalctl -u kiosk -u kiosk-check -b`;
  - `cat /var/lib/kiosk-metrics/kiosk.prom`;
  - `cat /sys/class/drm/card*-*/status`.
- **What is on the outputs:** `sudo setpriv --reuid=kiosk --regid=kiosk --init-groups env XDG_RUNTIME_DIR=/run/user/$(id
  -u kiosk) WAYLAND_DISPLAY=wayland-0 wlr-randr` lists the outputs, modes and whether they are enabled.
- **The picture itself:** the Proxmox console shows the virtual display before the GPU hand-over. After it, only a
  person in front of the rack can see the picture. Debian 13 has no screenshot tool for Cage, and none is installed.

## What was not verified

The role has only been rendered and tested offline (`tests/kiosk.py`, with stubs for systemctl, curl, wlr-randr,
setpriv and ddcutil). Nothing has run on a guest, against Grafana, or on the display. Open until the lead's first
deployment and the hardware:

- the seat session and Cage starting on the guest's GPU (virtual display, then the passed-through GPU), and Chromium's
  sandbox on the guest (unprivileged user namespaces);
- 2560×720 as the preferred mode of the display's EDID, hardware acceleration with the passed-through GPU's driver,
  and touch without configuration;
- whether turning the output off through Cage also turns off the panel's backlight, or only blanks it;
- whether the display answers DDC/CI over its connector (brightness), and how long it takes;
- what Cage does when the real DRM output is unplugged: Cage 0.2.0 handles hotplug but has no special case for losing
  the last DRM output. `kiosk-check`'s restart after a reconnect covers a picture that does not come back;
- Grafana's answer through the proxy: playlist navigation, Live's websocket with the rewritten `Origin`, and redirects
  through `proxy_redirect`;
- the kiosk's alert routing to Discord (critical) once the guest reports.
