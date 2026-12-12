---
title: Rack display kiosk
description: 'The rack display''s kiosk: Cage and Chromium on Debian 13, a Grafana playlist through a loopback proxy holding a read-only token; recovery, display hours, health, what is unverified'
published: true
tags:
- guide
- current
- kiosk
- grafana
- observability
editor: markdown
date: '2026-12-12T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Rack display kiosk

> **ID:** GUIDE-rack-display-kiosk · **Type:** guide · **Status:** current · **Updated:** 2026-12-12 · **Source:** Homelab/homelab-iac · commit [85844b6debd3](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/85844b6debd3a80b100bc0bbd1975647db0874c7/docs/guides/rack-display-kiosk.md) · `docs/guides/rack-display-kiosk.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/rack-display-kiosk.md)
>
> **Related:** [grafana-kiosk 1.0.14, Cage 0.2.0 and Chromium 156 for an unattended Grafana kiosk](/docs/reference/external/grafana-kiosk-1-0-14-cage-0-2-0-and-chromium-156-for-an-unat)

The rack display (2560×720) shows a Grafana playlist, signed in without a person, and recovers by itself. The kiosk
VM is work package #465 and the Grafana side (service account, playlist `rack-display`) is #467. This page covers the
guest's configuration: role `kiosk` (work package #466, parent #464). Why these components and not grafana-kiosk is
in the [reference](/docs/reference/external/grafana-kiosk-1-0-14-cage-0-2-0-and-chromium-156-for-an-unat).

## What runs

| Piece | What | As |
|---|---|---|
| `kiosk.service` | Cage (a Wayland kiosk compositor) with Chromium as its only client, in `--kiosk` mode, on tty7, opening `http://127.0.0.1:8099/playlists/play/rack-display?kiosk` | user `kiosk` (no password, no shell), seat session through PAM (`/etc/pam.d/kiosk`, `pam_systemd`); only `chvt` runs as root |
| `kiosk-egress.service` | loads `/etc/kiosk/egress.nft`, its own nftables table: the kiosk user's packets leave by loopback only. `kiosk.service` requires it: no rule, no browser | root, oneshot |
| nginx, site `kiosk-proxy` | listens on 127.0.0.1:8099 only and adds the token as `Authorization: Bearer`. It goes to Grafana over HTTPS and verifies the certificate. It forwards only what the dashboards need (below). When Grafana or the network is missing it answers 503 with a page that reloads every 15 s | master root, workers `www-data` |
| `/etc/nginx/kiosk-token.conf` | the token, the only place it is written | mode 0600, root |
| Chromium policies | `/etc/chromium/policies/managed/kiosk.json`: only the proxy's origin can be opened; no developer tools, downloads, file dialogs, incognito, guest or new profiles, pop-ups, sign-in, password manager or background networking. These are applied after the inventory's own policies, so an inventory cannot loosen them | — |
| `kiosk-input-watch.service` | notes the time of the last touch (or any input) | its own user (`DynamicUser`) in the group `input`, no network, reads the event devices only |
| `kiosk-check.timer` → `kiosk-check.service` | every minute: health metrics, the recoveries systemd cannot see, display hours, brightness | root, reads no secret |

There is no desktop environment and no display manager. The guest boots into `graphical.target`, and the kiosk unit
is the only thing on screen. The browser keeps its sandbox and site isolation. The role refuses the flags in
`kiosk_forbidden_flags` (the sandbox, site isolation, certificates, remote debugging, extensions). Each start gets a
fresh browser profile in `/run/kiosk`.

**Kernel.** The role refuses a cloud kernel (the `-cloud-` flavour of Debian's genericcloud image). That kernel has no
amdgpu and no drivers for a physical display's HID or I2C. The VM must boot Debian's generic kernel (#465).

### What the token may be used for

nginx checks the method and the normalized path (`$uri`) of each request before adding the token. The first rule
that matches decides; the refusing rules ignore case:

- **Refused with 400:** a request whose raw path (before `?`) holds `%2F`, `%2E`, a `..`, `.` or empty (`//`)
  segment. The rules read the normalized path, but nginx forwards the raw one, which could mean something else to
  Grafana.
- **Back to the display:** `/logout` answers with a redirect to the display's address. `/login` answers with a page
  that loads the display after 15 s. A redirect there would loop: Grafana itself sends a browser whose token it
  refuses to `/login`.
- **Refused with 403**, whatever the method:
  - `/profile`, `/signup`, `/invite`;
  - dashboard creation and import;
  - snapshots;
  - the user's password and sessions;
  - API keys and service accounts;
  - an app plugin's routes, `/api/plugin-proxy/…`: the kiosk needs none;
  - the data sources' pass-through, `/api/datasources/proxy/…` (and a `proxy` path under any
    `/apis/<group>/…`, with or without a plugin name: `/apis/datasource.grafana.app/…` too). It forwards any path to the data source with the data source's own
    credentials, and VictoriaMetrics answers state-changing GETs (`/snapshot/create`, `/snapshot/delete_all`,
    `/internal/force_merge`);
  - any data source path containing `admin`.
- **The data sources' resource endpoints** (`/api/datasources/…/resources/…`, and `resources` under any `/apis/<group>/…`):
  GET and POST on the read endpoints the dashboards use only:
  - Prometheus: `api/v1/` labels, label values, series, metadata, query, query_range, query_exemplars,
    status/buildinfo;
  - Loki: labels, label values, series, index/stats, index/volume, detected_fields, detected_labels.

  Every other resource path is refused, for every method.
- **Allowed:** any other GET or HEAD (pages, dashboards, the playlist, the user's stars and preferences, Live's
  websocket), and the POSTs the dashboards make. The POST list comes from Grafana 13.3.1's
  `DataSourceWithBackend.ts` and `pkg/api/api.go`:
  - `/api/ds/query`;
  - the query service at `/apis/{query,datasource}.grafana.app/v0alpha1/namespaces/*/query`;
  - the resource endpoints above;
  - `/api/frontend-metrics`.
- Every other write is refused as well: the user's stars and preferences are read, never changed.

The lead checks this list on a test Grafana (see "What was not verified").

## Recovery

| Failure | What recovers it |
|---|---|
| Browser crash or exit | Cage exits with it, and systemd starts both again: after 5 s, growing over 8 steps to 10 minutes (`RestartSteps`, `RestartMaxDelaySec`), so a session that crashes at start does not modeset the display every few seconds |
| Compositor crash | the same unit |
| Compositor hung (does not answer `wlr-randr` within 10 s) | `kiosk-check` restarts the unit (reason `compositor`), under its back-off (next row): a compositor that hangs again right away is not restarted every minute |
| Unit failed (20 starts in 10 minutes) or inactive (nginx was restarted, a condition failed) | `kiosk-check` starts it again with its own back-off. It starts it at once, then 2, 4, 8 … up to 60 minutes later. The back-off is kept across boots and starts over after 10 minutes of running (reasons `failed`, `inactive`). A hung compositor and a missing egress rule share it |
| Egress rule gone (starting or reloading `nftables.service` flushes the whole rule set) | each pass checks `nft list table inet kiosk_egress`. When the table is missing, `kiosk-check` restarts `kiosk-egress.service` and the kiosk in one transaction, under the back-off (reason `egress`). `kiosk_egress_loaded` reports it; `KioskEgressMissing` warns after 5 minutes |
| Grafana or the network unavailable at start or later | the proxy's retry page reloads every 15 s. Inside Grafana, the playlist's own queries retry |
| Page stuck: the browser asked the proxy nothing for 15 minutes while the display should be on | `kiosk-check` restarts the unit (reason `stall`). Its own probe through the proxy carries `X-Kiosk-Check: 1`, which keeps it out of the activity log |
| A touch opened a tab or a menu | 10 minutes after the last input, `kiosk-check` restarts the unit (reason `touch`, `kiosk_touch_reset_minutes`, 0 turns it off). Touch keeps working |
| Display unplugged and plugged again | Cage handles output hotplug. `kiosk-check` also restarts the unit after a reconnect (reason `reconnect`, `kiosk_restart_on_reconnect`) and sets the brightness again when that is enabled |

**Holding the kiosk.** To stop it on purpose, run `sudo touch /run/kiosk-check/hold`, then `sudo systemctl stop
kiosk`. With the hold file present, `kiosk-check` starts and restarts nothing (`kiosk_held` is 1, and `KioskNotRunning`
fires after 5 minutes). Remove the file to give the kiosk back to the supervision. A reboot removes it.

How the lead can test each case on the guest:

- browser crash: `pkill -f chromium`;
- compositor crash: `pkill cage`;
- hung compositor: `pkill -STOP cage`, then `pkill -CONT cage` after the restart;
- egress rule gone: `sudo nft delete table inet kiosk_egress` (the next pass loads it again and restarts the kiosk);
- failed unit: `systemctl kill -s KILL kiosk`, repeated until the unit fails;
- inactive unit: `systemctl restart nginx`, or stop the kiosk without a hold;
- network or Grafana loss: a firewall rule for Grafana's address;
- touch: tap a link that opens a tab;
- display loss: the cable.

## Changing the URL, the hours and the brightness

All in the inventory (host or group vars for `kiosk`), then `make kiosk-configure` (below). The defaults are in
`ansible/roles/kiosk/defaults/main.yml`.

- **Grafana:** `kiosk_grafana_url` (an HTTPS origin) and `kiosk_grafana_path` (another playlist or dashboard, e.g.
  `/d/<uid>?kiosk`; no whitespace, quotes or backslashes). The policies follow by themselves, because the browser only ever sees the proxy's
  origin.
- **The display:** `kiosk_display: virtual` (the default: the VM's virtual display) or `passthrough` (the passed-through
  AMD GPU). With `passthrough`, the role adds Debian's `non-free-firmware` component and installs
  `firmware-amd-graphics`. `kiosk_connector` is then required: the display's DRM connector as the guest names it
  (`ls /sys/class/drm`). A virtual connector that stays connected can then no longer hide an unplugged display.
  Both come from the kiosk root's inventory (`display_mapping` makes `kiosk_display` passthrough, `display_connector`
  is `kiosk_connector`), so `make kiosk-configure` needs no `-e`. The guest then has two DRM cards, the virtual display
  and amdgpu, in either order. Cage is given the amdgpu one alone: a udev rule (`/etc/udev/rules.d/70-kiosk-gpu.rules`)
  links the card whose driver is amdgpu as `/dev/dri/kiosk-gpu` (`kiosk_gpu_link`), and `kiosk.service` sets
  `WLR_DRM_DEVICES` to it and waits for it at boot. A card index would depend on probe order, and a `by-path` name
  cannot be used: wlroots splits the variable on `:`. On the first run of the role the rule applies and the unit
  restarts; in `virtual` mode none of this exists.
- **No mouse cursor:** Cage draws a cursor while the seat has a pointer, and the guest has several mouse-class devices
  that are not the touch screen: the VM's PS/2 mouse (two event nodes), QEMU's USB tablet and the touch controller's
  second HID interface (`27c0:0859`, interface 02). The touch itself is a separate touchscreen device (interface 00).
  The role writes `/etc/udev/rules.d/90-kiosk-no-pointer.rules` (both display modes), which sets
  `LIBINPUT_IGNORE_DEVICE=1` on every input device with `ID_INPUT_MOUSE=1` that is not `ID_INPUT_TOUCHSCREEN=1`: Cage
  (libinput) sees no pointer, touch is unaffected. The event nodes stay, so `kiosk-input-watch`, which reads evdev and
  not libinput, still sees every touch. The first run replays the input devices' udev events and restarts the kiosk.
  `kiosk_keep_pointer: true` removes the rule, to diagnose with a mouse. Whether the cursor really is gone on the
  panel and touch still works is checked on the display, not here.
- **Display hours:** `kiosk_display_hours_enabled: true`, `kiosk_display_on: "07:00"`, `kiosk_display_off: "23:00"`,
  in `kiosk_display_timezone` (America/Toronto). They are **off by default**: the output stays on. A window across
  midnight (on 22:00, off 06:00) works. Mechanism: `kiosk-check` turns Cage's output off and on with `wlr-randr`,
  through Cage's output management, as the kiosk user. Cage has no output power protocol, so `wlopm` does not work.
  While the output is off, the stall restart is suspended.
- **Brightness:** **off by default** (`kiosk_brightness_method: none`). DDC/CI writes to the monitor, and nobody has
  tried it on this display yet. To try it on the guest after the hand-over:
  1. `sudo apt install ddcutil` (the role installs it only once the method is `ddcci`), then `sudo modprobe i2c-dev`;
  2. `sudo ddcutil detect`: the display must be listed;
  3. `sudo ddcutil getvcp 10`: the current brightness;
  4. `sudo ddcutil setvcp 10 40`.

  If all four work, set `kiosk_brightness_method: ddcci` (and `kiosk_brightness_percent`, 40 proposed). The role then
  loads `i2c-dev` at boot, and `kiosk-check` sets the brightness once per boot and after each reconnect.
  `kiosk_brightness_applied` reports whether the display answered. The display's HID is not used (experimental), and
  no firmware is changed.

## Deploying

The lead deploys from the operator workstation. The token is never in Git:

```sh
scripts/secrets.py run /kiosk -- make kiosk-configure KIOSK_CONFIGURE_APPROVED=yes
```

The inventory comes from the kiosk VM's root (`KIOSK_DIR`, default `terraform/stacks/kiosk`, output
`ansible_inventory`), or from `KIOSK_INVENTORY=<file with the group kiosk>`. Add `KIOSK_ANSIBLE_ARGS=--check` for a dry
run. To rotate the token: change it in the store, then run the same command. nginx is reloaded, and the browser keeps
its page. `make kiosk-role-check` runs the offline tests.

## Health

The guest's Alloy agent (role `alloy_agent`) reports two things:

- the systemd state and restart counts of `kiosk.service`, `nginx.service`, `kiosk-egress.service` and
  `kiosk-input-watch.service`;
- through the textfile collector (`/var/lib/kiosk-metrics/kiosk.prom`), the metrics below.

| Metric | Means |
|---|---|
| `kiosk_display_connected{connector}` | the DRM connector reports a display; a named connector the guest does not have is reported as 0 |
| `kiosk_output_enabled{connector}` | the compositor drives the output (off during display hours) |
| `kiosk_display_hours_enabled`, `kiosk_display_scheduled_on` | the schedule, and what it wants now |
| `kiosk_grafana_reachable` | Grafana's health endpoint answers the guest over HTTPS with a valid certificate |
| `kiosk_grafana_signed_in` | Grafana accepts the kiosk's token, checked through the proxy |
| `kiosk_browser_last_request_timestamp_seconds` | the last time the browser (not the probe) asked the proxy anything |
| `kiosk_recoveries_total{reason}` | `kiosk-check`'s restarts: `failed`, `inactive`, `stall`, `reconnect`, `touch`, `compositor` or `egress` |
| `kiosk_egress_loaded` | the egress rule's table is loaded (the kiosk user's packets stay on loopback) |
| `kiosk_held` | an operator holds the kiosk |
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
| `KioskDisplayDisconnected` | critical | for 5 minutes, either the display's connector reports no display, or the guest reports but has no connector at all |
| `KioskGrafanaUnreachable` | warning | Grafana's health unreachable from the guest for 10 minutes |
| `KioskGrafanaRefused` | warning | Grafana answers but refuses the token for 10 minutes |
| `KioskRestartingOften` | warning | 5 or more restarts in an hour (systemd's and `kiosk-check`'s) |
| `KioskSupervisionStale` | warning | `kiosk-check` has not finished a pass for 10 minutes |
| `KioskEgressMissing` | warning | the egress rule's table not loaded for 5 minutes: it does not load, the back-off waits, or the kiosk is held. The browser is then confined by its policies alone |

## Looking at it remotely

- **The metrics and alerts above:** Grafana (Explore, `kiosk_*` and `node_systemd_unit_state{name="kiosk.service"}`).
- **Over SSH (key only):**
  - `systemctl status kiosk kiosk-egress nginx kiosk-check.timer kiosk-input-watch`;
  - `journalctl -u kiosk -u kiosk-check -b`;
  - `cat /var/lib/kiosk-metrics/kiosk.prom`;
  - `cat /sys/class/drm/card*-*/status`;
  - `sudo nft list table inet kiosk_egress` (its counter shows dropped packets);
  - `sudo tail /var/log/nginx/kiosk-proxy.error.log`.
- **What is on the outputs:** `sudo setpriv --reuid=kiosk --regid=kiosk --init-groups env XDG_RUNTIME_DIR=/run/user/$(id
  -u kiosk) WAYLAND_DISPLAY=wayland-0 wlr-randr` lists the outputs, modes and whether they are enabled.
- **The picture itself:** the Proxmox console shows the virtual display before the GPU hand-over. After it, only a
  person in front of the rack can see the picture. Debian 13 has no screenshot tool for Cage, and none is installed.

## What was not verified

The role has only been rendered and tested offline (`tests/kiosk.py`):

- templates rendered by Ansible;
- the supervision pass run against stubs for systemctl, curl, wlr-randr, setpriv, ddcutil and nft;
- the input watcher run on a FIFO;
- the proxy's method and path rules evaluated from the rendered nginx maps (an emulation of nginx's order: exact
  keys, then the regexes in order). No nginx runs here: the site's syntax is checked on the guest, by the handler's
  `nginx -t` before each reload;
- the egress rule checked statically. It is loaded only where the test machine allows a private network namespace,
  which the worker's does not.

Nothing has run on a guest, against Grafana, or on the display. Open until the lead's first deployment and the
hardware:

- the seat session and Cage starting on the guest's GPU (virtual display, then the passed-through GPU), and Chromium's
  sandbox on the guest (unprivileged user namespaces);
- the egress rule's effect: Chromium still reaches the proxy and the DNS stub, and nothing else;
- the proxy's allowed paths on a Grafana 13.3.1: the playlist, every panel of its dashboards, Live's websocket with
  the rewritten `Origin`, and redirects through `proxy_redirect`. A refused request shows as a 403 in the error log
  and as a panel error. The resource endpoints were read from Grafana's core, not from the Prometheus and Loki
  plugins, so a panel or a query editor may call one the list lacks;
- sign-out and sign-in leading back to the display, and `$` in the display's path kept literal (`${kiosk_dollar}`);
- 2560×720 as the preferred mode of the display's EDID, hardware acceleration with the passed-through GPU's driver,
  and touch without configuration;
- the input watcher seeing the display's touch device, and whether reading it alongside Cage disturbs anything;
- whether turning the output off through Cage also turns off the panel's backlight, or only blanks it;
- whether the display answers DDC/CI (brightness, off until then);
- what Cage does when the real DRM output is unplugged: Cage 0.2.0 handles hotplug but has no special case for losing
  the last DRM output. `kiosk-check`'s restart after a reconnect covers a picture that does not come back;
- the kiosk's alert routing to Discord (critical) once the guest reports.
