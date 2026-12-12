---
id: REF-grafana-kiosk-1-0-14-cage-0-2-0-and-chromium-156-for-an-unat
title: grafana-kiosk 1.0.14, Cage 0.2.0 and Chromium 156 for an unattended Grafana kiosk
summary: Why the rack display uses Cage, Chromium and a loopback nginx proxy rather than grafana-kiosk; the sources and versions behind the kiosk role
type: library-reference
status: current
importance: 3
technology: grafana-kiosk, Cage, Chromium, nginx, wlr-randr, wlopm, ddcutil
version: grafana-kiosk v1.0.14; Grafana 13.3.1 (frontend calls); Debian 13 (trixie) cage 0.2.0-2 (wlroots 0.18), chromium 156.0.8078.149-1~deb13u1, nginx 1.26.3-3+deb13u12, wlr-randr 0.4.1-1, wlopm 0.1.0-1, ddcutil 2.2.0-2
source: https://github.com/grafana/grafana-kiosk
source_authority: official
verified: 2026-12-11
created: 2026-12-11
updated: 2026-12-12
tags: [reference, external, kiosk, grafana, wayland, chromium]
related_tasks: []
related_milestones: []
related_implementations: [ansible/roles/kiosk, ansible/playbooks/configure-kiosk.yml, tests/kiosk.py]
---

<!--
Library/SDK reference: the subset that matters to this project, pinned to a version.
Label statements: [verified: source], [observed: project], [inferred], [unverified].
-->

# grafana-kiosk 1.0.14, Cage 0.2.0 and Chromium 156 for an unattended Grafana kiosk

## Purpose

What the rack display's kiosk ([guide](../../guides/rack-display-kiosk.md), role `kiosk`, work package #466) relies on,
and why its session to Grafana goes through a loopback reverse proxy rather than grafana-kiosk. The contract with
Grafana (work package #467): a service account token of a restricted read-only identity, in the store at `/kiosk`
(`GRAFANA_KIOSK_TOKEN`), and the playlist `rack-display`. The session must survive restarts without the token in a URL,
a log, a process argument or a world-readable file, with HTTPS to Grafana and its certificate validated.

## Usage in this project

### grafana-kiosk v1.0.14: evaluated, not used

- Login methods: `anon`, `local`, `gcom`, `goauth`, `idtoken`, `apikey`, `aws`, `azuread`. [verified: README]
- `apikey`: the key comes from the `-apikey` argument or the environment variable `KIOSK_APIKEY_APIKEY`; the README
  documents no key for it in the configuration file. [verified: README]
  The argument puts the token in the process's command line, readable by every local user (`/proc/<pid>/cmdline`).
  The environment keeps it in the process's memory and `/proc/<pid>/environ`, where only the same user and root can
  read it.
- How the key reaches Grafana: grafana-kiosk drives Chromium through the DevTools protocol (chromedp). It intercepts
  requests with `Fetch.enable` on the pattern `<scheme>://<host>/*` and adds `Authorization: Bearer <key>` to each
  one. [verified: pkg/kiosk/login/apikey/apikey.go] So the browser runs with a remote debugging channel open for its
  whole life. Anything that reaches that channel controls the signed-in session.
- Flags: `ignore-certificate-errors` is an option, off by default. [verified: pkg/kiosk/login/shared/chromedp_utils.go]
  No `--no-sandbox` in that file. [verified: same] Unless `DisableChromiumKioskOptimizations` is set it adds
  `disable-popup-blocking`, `disable-client-side-phishing-detection`, `safebrowsing-disable-auto-update` and
  `use-fake-ui-for-media-stream`. [verified: same]
- Packaging: release binaries only, no Debian package. A binary outside the archive also needs its own update path.
  [verified: releases page, v1.0.14]
- **Refused here.** It does not disable the sandbox or certificate validation, and it does not need root. It fails the
  contract anyway:
  - the token would be in an argument or in the environment;
  - the browser would carry an open DevTools channel for its whole life;
  - it weakens protections the kiosk does not need to weaken.

### The loopback proxy (nginx 1.26, Debian package): used

- nginx's master process runs as root and reads `/etc/nginx/kiosk-token.conf` (mode 0600, root) at start and reload.
  Its workers, as `www-data`, keep the header value in memory. The browser opens `http://127.0.0.1:<port>/…`; nginx
  adds `Authorization: Bearer …` and goes to Grafana over HTTPS. [verified: nginx docs, `proxy_set_header`,
  `include`; observed: the role's rendering in tests/kiosk.py]
- Certificate validation: `proxy_ssl_verify on`, `proxy_ssl_trusted_certificate` (the system bundle),
  `proxy_ssl_server_name on`, `proxy_ssl_name <grafana host>`. nginx verifies nothing upstream by default, so these
  lines are required. [verified: nginx docs, ngx_http_proxy_module]
- `proxy_pass` with a variable, plus `resolver`: the name is resolved at request time, so nginx starts without DNS.
  With a variable nginx rewrites no `Location`, hence the explicit `proxy_redirect`. [verified: nginx docs,
  `proxy_pass`, `proxy_redirect`]
- `proxy_intercept_errors` and `error_page 502 503 504 @named`: the browser gets a page that loads the same address
  again (`meta refresh`), with status 503. Chromium does not retry an error page by itself. [verified: nginx docs;
  inferred for Chromium from its behaviour with net errors]
- What stays open: any local process on the guest can send requests through the proxy and act with the token's
  read-only identity. The guest runs the kiosk alone and has no other user accounts. [inferred]

### Cage 0.2.0 (Debian 13, wlroots 0.18)

- Usage: `cage [-d] [-m last|extend] [-s] [-v] -- application…`. It shows one application full screen. It exits with
  the application's status (128 + the signal when killed). [verified: cage.c v0.2.0, manual page]
- A new output gets its preferred mode. With the native resolution from the connector this gives 2560×720 on the
  display, and the virtual display's own mode otherwise. Hotplug of outputs is handled. [verified: output.c v0.2.0]
- It implements `wlr-output-management-unstable-v1`, so `wlr-randr --output X --off/--on` works. It does not implement
  `wlr-output-power-management-unstable-v1`, so `wlopm` does not work. [verified: cage.c v0.2.0 globals]
- Losing the last output: Cage terminates when the last nested (Wayland/X11 backend) output goes away. Removing a real
  DRM output is not handled specially. [verified: output.c] What the display's unplugging does on this hardware is
  unverified.
- systemd pattern from the project wiki: a unit with `User=`, `PAMName=`, `TTYPath=`, `StandardInput=tty-fail` and a
  PAM stack ending in `pam_systemd`, so logind gives the session the seat (DRM and input devices) without root.
  [verified: cage wiki, "Starting Cage on boot with systemd"]
- Touch: libinput through wlroots, no configuration. [verified: wlroots backend; the device itself: unverified]

### Chromium 156 (Debian 13 security updates)

- `--ozone-platform=wayland` and `--kiosk`. Managed policies are read from `/etc/chromium/policies/managed/*.json`:
  `URLBlocklist`/`URLAllowlist`, `DeveloperToolsAvailability`, `DownloadRestrictions`. [verified: Chromium policy
  list; Debian's chromium package path]
- The sandbox needs nothing from the role. Debian's Chromium uses unprivileged user namespaces, enabled in Debian 13's
  kernel. [verified: Debian chromium README; the guest's sysctl: unverified]
- Hardware acceleration: Mesa's VA-API and GL drivers where the guest's GPU driver offers them. The virtual display
  renders in software. [inferred]

### Display hours and brightness

| Mechanism | Tool | Used for | Status |
|---|---|---|---|
| Compositor output management | `wlr-randr --output X --off/--on` (wlr-output-management) | display hours | [verified: Cage implements it]; whether the panel's backlight turns off with the output: unverified on the hardware |
| Compositor output power | `wlopm` (wlr-output-power-management) | not used | Cage 0.2.0 does not implement it [verified] |
| DDC/CI | `ddcutil setvcp 10 <0-100>` over `/dev/i2c-*` (`i2c-dev`) | brightness, 40 % proposed, off by default until tried on the display | [verified: ddcutil docs, VCP 0x10]; whether the display answers over the GPU's connector: unverified |
| The display's HID | — | not used | experimental (vendor protocol), refused by the work package |

### Grafana 13.3.1: what the dashboards send (the proxy's allow-list)

- `packages/grafana-runtime/src/utils/DataSourceWithBackend.ts`. All three use `getBackendSrv().fetch`:
  [verified: source at tag v13.3.1]
  - queries: POST `/api/ds/query?ds_type=…`, or the query service, POST
    `/apis/{query|datasource}.grafana.app/v0alpha1/namespaces/<ns>/query?ds_type=…`, depending on the feature flags;
  - data source resources: GET or POST `/api/datasources/uid/<uid>/resources/<path>`, or
    `/apis/<plugin>.datasource.grafana.app/v0alpha1/namespaces/<ns>/datasources/<uid>/resources/<path>`;
  - health: GET `…/health`.
- `pkg/api/api.go`: [verified: source at tag v13.3.1]
  - POST `/api/frontend-metrics`;
  - GET `/logout`, POST `/login`, GET `/profile/`;
  - POST `/api/snapshots/`;
  - GET `/dashboard/import/`;
  - GET `/api/user/stars`;
  - GET, PUT and PATCH `/api/user/preferences`.
- Which resource paths Prometheus (VictoriaMetrics) and Loki panels POST to was not read from their plugins. The
  allow-list names their read endpoints (labels, series, metadata, queries, stats, volume). [unverified: the lead
  checks it on a test Grafana]

### Chromium's URL policies and the network

- `URLBlocklist` and `URLAllowlist` decide which URLs can be opened. They do not stop a page's subresources, fetch,
  XHR or WebSockets, nor Chromium's own background services, from reaching other addresses. [verified: Chromium policy
  documentation, URLBlocklist] Hence the nftables rule: `meta skuid kiosk oifname != "lo" drop`, in its own table.
- No policy stops a user-initiated `target=_blank` link from opening a tab. `DefaultPopupsSetting: 2` blocks script
  pop-ups only. [inferred from the policy list] Hence the restart after the last touch.

## Key APIs

| API | Notes |
|-----|-------|
| `cage -d -- /usr/bin/chromium …` | `-d`: no client-side decorations; Cage exits with Chromium, so one unit supervises both |
| `wlr-randr` | lists outputs (`Enabled: yes/no`); run as the session's user with its `XDG_RUNTIME_DIR` and `WAYLAND_DISPLAY` |
| `ddcutil --noverify setvcp 10 <pct>` | brightness; root (or the i2c group) on `/dev/i2c-*` |
| nginx `proxy_ssl_verify on` | required: nginx does not verify upstream certificates by default |
| Chromium `URLBlocklist ["*"]` + `URLAllowlist [origin/*]` | only the proxy's origin can be opened |

## Gotchas

- `--remote-debugging-port`, `--remote-debugging-pipe`, `--no-sandbox`, `--disable-setuid-sandbox`,
  `--ignore-certificate-errors` and `--disable-web-security` are refused by the role (`kiosk_forbidden_flags`).
- grafana-kiosk's `apikey` mode cannot be used without a DevTools channel. That is how it injects the header.
- `wlopm` fails silently against Cage (no protocol). Use wlr-randr.
- nginx's `proxy_pass` with a variable needs `resolver` and an explicit `proxy_redirect`.
- `access_log … if=$var` leaves a request out of the log when the variable is empty or "0". That is how
  kiosk-check's probe (`X-Kiosk-Check: 1`) stays out of the activity log. [verified: nginx docs, `access_log`]
- In a `map`, regular expressions are tried in the order they appear, and the first match wins. `~*` ignores case,
  `~` does not. [verified: nginx docs, ngx_http_map_module]
- `$uri` is normalized: %-escapes decoded, `.` and `..` segments resolved, `//` merged. `proxy_pass` without a URI part
  forwards the request URI as the client sent it. Rules on `$uri` can therefore pass a path that means something else
  upstream, so the site refuses, on `$request_uri`, a raw path holding `%2F`, `%2E`, `..`, `.` or `//`. [verified:
  nginx docs, `$uri` and `proxy_pass`]
- nginx has no escape for `$` in a string. A `geo` variable whose value is `"$"` (geo values are literal) stands in
  for it: the display's path is written with `${kiosk_dollar}`. [inferred from the nginx docs; no nginx here to run
  `nginx -t`, which the role's handler runs on the guest]
- A named location cannot be the target of `return`; `error_page 418 = @name` with `return 418` sends a request
  there, with the named location's own status. [inferred from the nginx docs, `error_page`; not run here]
- Grafana's VictoriaMetrics (Prometheus) data source: `/api/datasources/proxy/…` forwards any path, GETs included,
  and VictoriaMetrics changes state on some GETs (`/snapshot/create`, `/snapshot/delete_all`,
  `/internal/force_merge`). [the lead's review of #466, 2026-12-12: the homelab's instance answers `/snapshot/list`
  without an auth key; the state-changing GETs as the review states them, not read here]
- systemd's `RestartSteps=` and `RestartMaxDelaySec=` (systemd 254 and later; Debian 13 has 257) grow `RestartSec`
  towards the maximum. [verified: systemd.service(5)]

## Sources

- grafana-kiosk: https://github.com/grafana/grafana-kiosk (README; `pkg/kiosk/login/shared/chromedp_utils.go`;
  `pkg/kiosk/login/apikey/apikey.go`; release v1.0.14).
- Cage: https://github.com/cage-kiosk/cage (tag v0.2.0: `cage.c`, `output.c`; wiki "Starting Cage on boot with
  systemd").
- Debian 13 packages: https://packages.debian.org/trixie/cage, …/wlr-randr, …/wlopm, …/ddcutil, …/chromium, …/nginx.
- nginx: https://nginx.org/en/docs/http/ngx_http_proxy_module.html.
- Chromium policies: https://chromeenterprise.google/policies/.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-11 | Read the sources above (grafana-kiosk's code at v1.0.14, Cage at v0.2.0, the Debian package pages) | as labelled above |
| 2026-12-11 | tests/kiosk.py: the role rendered offline, the supervision against stubs | passes; nothing run on a guest or the display |
| 2026-12-12 | Read Grafana v13.3.1's DataSourceWithBackend.ts and pkg/api/api.go for the proxy's allow-list | as labelled above |
