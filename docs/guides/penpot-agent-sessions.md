---
title: Penpot agent sessions
description: 'Unattended Penpot MCP for a project''s agents: a headless Chromium per project as its own account, a tab per file, verified readiness, leases, idle stop, a prototype viewer, limits, recovery'
published: true
tags:
- guide
- current
- penpot
- mcp
- agent-compute
- playwright
- systemd
editor: markdown
date: '2026-12-23T00:00:00.000Z'
dateCreated: '2026-12-21T00:00:00.000Z'
---

# Penpot agent sessions

> **ID:** GUIDE-penpot-agent-sessions · **Type:** guide · **Status:** current · **Updated:** 2026-12-23 · **Source:** Homelab/homelab-iac · commit [df44c78335c3](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/df44c78335c3bf72eea7cfabedb44408a69d5aba/docs/guides/penpot-agent-sessions.md) · `docs/guides/penpot-agent-sessions.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/penpot-agent-sessions.md)
>
> **Related:** [Penpot project onboarding](/docs/guides/penpot-project-onboarding) · [Penpot](/docs/guides/penpot)

Penpot 2.20.0's MCP server works through a browser tab: each tool call runs in the Penpot plugin of a tab signed in as
the profile whose key the client presents ([how it works](/docs/guides/penpot-project-onboarding#how-the-mcp-integration-works-220)).
A **design session** keeps that tab without a person: a headless Chromium on agent-compute-01, signed in as a project's
own automation identity, with one tab per requested file and the plugin connected. The operator approved this
architecture on #681 (comment 1815), after the proof of concept of #696 (comment 1811).

**State (2026-12-21):** the registry, the role, the supervisor, the command and the offline tests exist (#696). Nothing
is applied: the accounts, the sockets and the stored credentials are the lead's steps (below), and every number in
[What is verified](#what-is-verified-documented-unsupported-untested) marked *not measured yet* waits for the lead's
live validation.

## How it is built

| Piece | Where | What it does |
|---|---|---|
| Registry | `ansible/vars/penpot-sessions.yml` | the projects allowed a session, their consumers, the names of their credentials, the limits. Registering starts nothing |
| Role | `ansible/roles/penpot_session` (playbook `configure-penpot-sessions.yml`) | per project: the account `penpot-session-<key>`, the group `penpot-use-<key>`, the configuration `/etc/penpot-session/<key>.json`, the limits, the socket; the encrypted credentials |
| Supervisor | `/usr/local/lib/penpot-session/supervisor.mjs`, `core.mjs` and `viewer.mjs` (Node, Playwright's own installation by path) | the browser, the tabs, readiness, leases, idleness, the prototype viewer. `core.mjs` holds the logic without I/O (tested offline); `supervisor.mjs` drives the browser; `viewer.mjs` drives the viewer's tab (tested against a stand-in page) |
| Units | `penpot-session@<key>.socket`, `penpot-session@<key>.service`, `penpotsessions.slice` | the socket listens; the first command starts the service as the project's account, in the sessions' slice |
| Command | `penpot-session` (`scripts/penpot-session`) | what a consumer runs: `start`, `status`, `connect`, `release`, `stop`, `view …` |

Nothing new is installed: the supervisor runs the shared Node (`/usr/local/share/mise/installs/node/26.15.0`) and the
Playwright and Chromium that agent_compute installed and pins (`/opt/playwright-mcp`, `/opt/playwright-browsers`,
[Browser](/docs/guides/agent-compute#browser)). `tests/penpot-session.py` requires both roles to name the same paths.

### Why a socket started by systemd

The consumer must start the session without sudo, and nothing may run when nobody uses it. A socket unit does both:
systemd listens on `/run/penpot-session/<key>.sock` (owner the session's account, group `penpot-use-<key>`, mode 0660),
and the first connection starts `penpot-session@<key>.service` as the session's account. The supervisor stops itself
when idle and the socket keeps listening; no process of the project runs in between. The other choices were worse: a
socket the supervisor binds itself needs a permanent process, and starting the unit directly needs a polkit rule or
sudo for every consumer. The supervisor refuses to run without the socket from systemd (exit 78), and binds nothing
itself.

## Commands

```
penpot-session start   <project> <file-id>              open the file, connected; waits for readiness (up to about 3 minutes)
penpot-session status  <project>                        the tabs, their state, leases, session ids of tabs not leased
penpot-session connect <project> <file-id> [--lease L]  lease the tab; prints the session id, then "lease <L> until <time>"
penpot-session release <project> <file-id> --lease L    give the tab back
penpot-session stop    <project>                        close the tabs and the browser; refused while a lease is held
```

`--json` prints the session's answer as JSON. Exit status: 0 done, 1 refused (the reason on standard error), 2 wrong
usage (nothing is sent), 3 the session is unreachable (not registered here, or not a consumer). File ids are lowercase
UUIDs.

An agent's work on a file:

1. `penpot-session start <project> <file>`: reuses a healthy tab for that file, opens one otherwise (at most
   `max_tabs` per session).
2. `penpot-session connect <project> <file>`: the first line is the MCP session id. The tab is leased to this consumer.
3. Every MCP tool call names `sessionId` (the session id), with the project's key as `Authorization: Bearer` from the
   project's own store ([client entry](/docs/guides/penpot-project-onboarding#5-the-claude-code-client-entry)). The session never
   hands out the key.
4. `penpot-session release <project> <file> --lease <L>` when done. Running `connect` again with `--lease <L>` renews it.

### Prototype viewer

A consumer can open the prototype of a file of its project and test it like a visitor, in a tab of its own (#762):

```
penpot-session view open <project> <file-id> [--page P] [--viewport desktop|tablet|phone] [--index N]
penpot-session view click <project> (--at X,Y | --shape ID)   a point of the viewport, or the centre of a shape (a hotspot)
penpot-session view hover <project> (--at X,Y | --shape ID)   the pointer moves there (on-hover interactions)
penpot-session view scroll <project> --by DX,DY               the mouse wheel at the viewport's centre
penpot-session view goto <project> (--index N | --next | --prev)
penpot-session view layout <project>                          the board, its overlays and shapes: ids, positions, sizes
penpot-session view screenshot <project>                      a PNG; prints its path
penpot-session view errors <project>                          console errors, page errors, failed requests since the last call
penpot-session view close <project>
```

- **The route.** Penpot 2.20.0's viewer is the screen `viewer` of its query-string router (`routes.cljs`:
  `["/view" :viewer]`; `router.cljs`, `resolve`: `?screen=<name>&<params>`; `ui.cljs` reads `file-id`, `page-id`,
  `index`, `section`, `interactions-mode`, `frame-id`, `share-id`). The supervisor builds
  `?screen=viewer&file-id=…&page-id=…&section=interactions&index=N` from checked ids, the file's first page when none is
  given (the identity must be able to read the file: `get-file`).
- **Viewports.** `desktop` 1440 × 900, `tablet` 834 × 1194, `phone` 390 × 844 (CSS pixels). `--at` is inside the
  viewport; `--shape` clicks the centre of the shape's rendered box, which is how Penpot's on-click, while-pressing and
  navigation interactions are followed. After-delay interactions run by themselves; `goto` moves by the board's
  position (`index`).
- **The layout** (#794): the deployed Penpot (2.20.0) draws the board on a canvas (`viewer/viewport_wasm.cljs`), so
  its shapes are not elements of the page. What the viewer reports comes from two sources. The page gives which board
  is shown: the thumbnails strip outside the viewer's section, one svg per board in the order of `index`, whose
  outermost `shape-<id>` element is the board (`viewer/thumbnails.cljs`). It also gives where the board is drawn: the
  svg over the canvas, with the view box of the board's bounds (`viewer.cljs`, `calculate-size`), and the overlays
  (`overlay-<id>`). The file's own data, read as the identity with `get-file` at each call, gives the shapes' ids and
  boxes, placed on the board as drawn: the board's id and box, the overlays', and up to 500 shapes', depth first in the
  board's order, with the count of the others. A rotated shape is given as the box of its corners. Hidden shapes and
  their content are left out. No text, no name: nothing of the design's content.
- **What the layout cannot report.** A board drawn past its own box (a shadow, a blur, an outer stroke, content shown
  outside it) has bounds whose offset the page does not give. The layout names that board and gives no positions
  (`unavailable`), and `--shape` is refused there; `--at` still works, from a screenshot. The same field says when the
  viewer shows no thumbnails (no board known) or no drawing. Overlays have their id and box only, not their shapes. A
  shape clipped by the board, or out of the viewport, is listed with its box, but `--shape` refuses it while its centre
  is off the board as drawn (scroll, or another viewport). What lies under a shape's centre (another shape on top)
  is not checked: the click lands on whatever is drawn there.
- **Screenshots** go to `/var/lib/penpot-session/<key>/views/`, owned by the session's account, group
  `penpot-use-<key>`, mode 0750 without the setgid bit (the unit's `RestrictSUIDSGID=yes` refuses one); each file is
  created 0600, then given that group and 0640 through its own descriptor: only the consumers (and root) read them. The newest 20 are kept, each
  at most 8 MiB. The state directory is 0711 for that (it cannot be listed; everything else in it is the account's alone).
- **Errors** are kept by kind since the last call, at most 50 returned and the rest counted: a console or page error as
  one line of at most 200 characters, values that look like credentials redacted; a request by its method, path (no
  query) and status or the browser's error code; a navigation the viewer refused, a window it closed.
- **Isolation from the design tabs.** The viewer's tab never is, replaces, navigates or closes a plugin tab, and no
  viewer command reaches a plugin tab, its file or its lease (`tests/penpot-session.py` checks the calls). It runs in
  the session's own browser context: the persistent profile holds the identity's sign-in, a persistent context cannot
  host a second one, and a second browser would cost its own 0.8 GiB and sign-in. The plugin's connection is its tab's
  own (its WebSocket, its report through a binding that ignores other pages), so a viewer beside it changes nothing for
  it.
- **Only viewer routes.** A document navigation of the viewer's tab to anything but a viewer route of the session's
  Penpot is aborted before its first request is sent. A redirect is the exception: Playwright's routes see a
  navigation's first request, not its redirect hops, so a viewer address the server redirects elsewhere loads there,
  and the tab is closed once the page has loaded, not before. An address change of the application itself to another
  screen (the viewer can switch to the workspace, `data/viewer.cljs`) closes the viewer's tab. A guard over the whole
  browser context aborts the document navigations of any page that is neither a plugin tab nor the viewer's: a window
  an "open URL" interaction opens loads nothing and is closed. The guard is installed by the first `view open`, not
  with the browser (#791): Playwright turns a context's HTTP cache off once it has a route, and the workspace tabs
  would otherwise download Penpot's bundles at every open and repair; until then a window a workspace tab opened is
  not stopped. Each shows in `view errors`, or as `viewer closed: …` in the log.
- **Clicks on the prototype only.** Before a click or a hover, the element at the point must lie inside the viewer's
  section (`data-viewer-section`), not under the viewer's header with its share, export and *Edit* controls; otherwise
  `the point is outside the prototype`. A shape is clicked at the centre of its box from the layout, which must lie on
  the board as drawn and inside the viewport; a shape whose centre lies under the header is refused the same way.
  Every evaluation in the page gives up after 10 s.
- **Limits.** The viewer's tab counts as one of `max_tabs`: with two files open, `view open` is refused, and with the
  viewer open, a second file is. `view open` again reuses the tab. Viewer commands are activity: the session does not
  idle out while they come; `stop` and the idle stop close the viewer with the rest.

## Readiness is verified, never assumed

`start` answers *ready* only after this sequence, and after any reload the supervisor runs it again:

1. **Browser**: a persistent profile of the project's own (`/var/lib/penpot-session/<key>/profile`, 0700), headless,
   sandbox on.
2. **Sign-in**: the profile's sign-in is read (`get-profile`); when it has expired, the supervisor signs in again with
   the identity's address and password (`login-with-password`). A profile whose address is not the identity's is
   refused.
3. **File**: the file is opened by its id, in its team (read from the file through the API as the identity).
4. **Connect**: *MCP → Connect* is clicked (Penpot remembers nothing of it), and the plugin's own report gives the
   session id: the page posts its status and session id to a browser extension that says hello (`penpot-mcp:session`,
   frontend `mcp.cljs`); the supervisor reads that report. Any frame of the page could post one, so only a status of a
   few lowercase letters and a session id of letters, digits and `= _ -` are kept; anything else is `invalid`.
5. **Check through the MCP endpoint itself**: with the project's key and that session id, a read-only `execute_code`
   returns the tab's profile and open file. Only when both are the expected ones is the tab *ready*. `connect` repeats
   the check before every lease.

Any failure leaves the tab *failed* with the reason, and `connect` refuses. States: `starting`, `signing-in`,
`opening`, `connecting`, `verifying`, `ready`, `stale` (reloaded, closed, or its plugin stopped reporting `connected`
for a minute: repaired by itself within about 15 s), `failed`, `lost` (the browser exited).

## Safety rules

- **The session id is always explicit.** A consumer gets it from `connect` and passes it on every call. With two tabs
  connected, the server refuses a call without one, which `penpot-session-validate.py` checks.
- **One consumer per tab.** `connect` takes a lease (a random 128-bit token); a second `connect` without that token is
  refused until it is released or expires. A lease lasts `lease_minutes` (120) after its `connect` or the last MCP task
  seen in its tab. A leased tab's session id goes to its holder only (`connect`); `start` and `status` show it for a
  tab without a lease. **Inside a project's consumers' group the lease is advisory**: every consumer holds the
  project's MCP key, and the MCP server lists the connected session ids to any client with that key (its refusal of a
  call without `sessionId`). It keeps cooperating agents apart; it does not stop one that ignores it.
- **A check that cannot be made changes nothing.** `start` on a ready tab and every `connect` check the session again
  through the MCP endpoint. A timeout (the lease holder's own long task, a tool call is limited to 120 s), an HTTP
  error (a 502 while the MCP server restarts) or another error answer refuses the command with `the session could not
  be checked now (…): nothing changed, try again` and leaves the tab and its lease as they were.
- **A definitive answer does.** A mismatch (another profile, another file) fails the tab. The server's own answer that
  it holds no such session (`No Penpot sessions are connected`, a session not found: after an MCP pod restart the
  plugin reconnects under a new session id) makes the tab *stale*, its lease gone: `connect` answers `the session is
  not connected to the server: the tab is being reconnected`, the next tick (15 s) makes it ready again, and `start`
  on such a tab rebuilds it at once. The consumer then `connect`s for the new session id.
- **No driver or server text is passed on.** A failure reaches the log, `status` and the consumer as a reason this
  program wrote: `<step>: timeout`, `<step>: failed`, an HTTP status, or a named mismatch. Playwright's error messages
  carry a call log that can list request headers, the identity's session cookie among them: they stay inside the
  process, as does anything Node would report for an error that escapes (the supervisor logs its kind and leaves).
- **A reload ends the lease.** A reload, a renderer crash, a changed session id or a closed tab makes the tab *stale*:
  its session id and lease are gone, and the consumer must `connect` again for the new session id.
- **The supervisor changes nothing.** Its only MCP call is the read-only identity check. It never replays anything
  after a failure: a call interrupted by a reload fails at the server (`The plugin connection closed before the task
  finished`), and the consumer checks what was applied before it repeats anything.
- **One supervisor per project.** systemd runs one instance per unit name. Inside it, commands run one at a time (two
  `start` calls for one file open one tab), and Chromium's own profile lock refuses a second browser on the profile.

## Lifecycle

- **Idle**: no lease held, no `start`, `connect` or `release`, and no MCP task arriving in any tab for `idle_minutes`
  (30): the tabs close, the browser closes, the unit stops. The profile (the sign-in) stays. A supervisor without a
  browser (after a `status`) leaves after a minute.
- **How idleness is seen**: the supervisor watches the plugin's WebSocket in each tab and counts the frames that carry
  a task. Its limit: an agent that holds no lease and sends nothing for 30 minutes loses its tabs; `status` does not
  count as activity, so a monitor that only asks for status does not keep a browser running.
- **Never while leased**: neither the idle stop nor `stop` closes a session with a lease held. Stopping the unit by
  hand (`systemctl stop`) is the lead's override and does. The decision to stop is taken inside the command queue: a
  `connect` that waited behind a repair has its lease before idleness is judged, and once the session decided to stop
  it refuses every command still queued (`the session is stopping`) and closes its socket before the browser.
- **Stopped from outside** (`systemctl stop`, the kernel's OOM kill with `OOMPolicy=stop`): the list of open files is
  kept; `stop` and the idle stop clear it. How the run ended is systemd's own word (`$SERVICE_RESULT`, written to the
  state directory by the unit's `ExecStopPost`), and the next start within `idle_minutes` restores by it: after a run
  that ended well (`systemctl stop`), every tab; after a failed run (`oom-kill`, a crash's `exit-code`), the first tab
  only, so that the tab that exhausted memory is not reopened with the others into the next kill; after two failed runs
  in a row, none, and the consumers `start` their files again. The log says which (`the previous run ended with …`).
- **Crash**: when the browser exits on its own, the supervisor leaves with 1 and systemd starts it again (5 s later; at
  most 5 starts in 10 minutes). It opens files again from `/var/lib/penpot-session/<key>/tabs.json` (same boot, recent
  only): after a crash, a failed run, the first of them only (above); it signs in, connects and checks it; every lease
  is gone, every session id is new.

## Limits and resources

| | Value | Why |
|---|---|---|
| Tabs per session | 2 (`max_tabs`), the prototype viewer's tab included | the proof of concept of #696 measured about 0.8 GiB for the browser and about 0.67 GiB per open file (its figures, not measured again by #762); the viewer is counted as a file's tab |
| Sessions at once, host-wide | 1 | agent-compute-01 has 8 GiB with 4 GiB of swap: 7.9 GiB total and 6.6 GiB available on 2026-12-21, the workers' slice reclaimed above 4 GiB. With 12 GiB or more: 2, and the slice's memory with it. A supervisor that finds another session running refuses every command |
| Per session | `MemoryHigh` 2304M, `MemoryMax` 2816M, `MemorySwapMax` 1G, `CPUQuota` 200 %, `TasksMax` 512, `OOMPolicy=stop` | 0.8 + 2 × 0.67 GiB, plus headroom; the kernel kills inside the session only |
| Slice `penpotsessions.slice` | `CPUQuota` 200 %, `CPUWeight` 50, `IOWeight` 50, `MemoryHigh` 2560M, `MemoryMax` 3G | a top-level slice (in systemd a dash is a level: `penpot-sessions.slice` would sit alone below an implicit `penpot.slice`, its weights competing with nothing). At the top its weights compete with `user.slice` (the lead), `dokulab.slice` (holding the workers' `dokulab-workers.slice`) and `system.slice`, each at 100: the lead and the workers win when the host is contended; a browser cannot take the workers' memory |
| Network | `IPAddressDeny=any`, `IPAddressAllow=127.0.0.53 192.168.0.45` | whoever holds a project's MCP key runs code in its tab; the browser reaches nothing outside Traefik's front door (the answer of `penpot.doku-lab.net`; every application behind it stays reachable by name) and systemd-resolved's stub, which asks the internal resolvers from its own process. Not the rest of loopback, where the lead or the workers may serve something. The role refuses a host whose `/etc/resolv.conf` names another nameserver than the stub (agent-compute-01's names only it). Penpot proxies the fonts it offers through its own address (`/internal/gfonts/`); anything else a page asks for fails |

The numbers are in the registry; `tests/penpot-session.py` checks that the tabs fit the session and the sessions fit
the slice.

## Monitoring

`penpot-session-metrics` (`ansible/roles/penpot_session/files/penpot-session-metrics.py`) runs as root every minute
(`penpot-session-metrics.timer`) and writes `/var/lib/penpot-session-metrics/penpot_sessions.prom`, which Alloy's
textfile collector on agent-compute-01 reads (`alloy_agent_textfile_directory`). A reader, not the supervisor: the
supervisor runs only while a session is used, so it cannot report a failed unit, a start limit, or missing credentials
(the unit then never runs). No new service and nothing listening: the existing agent pushes the file's series.

| Series (label `session`, the key; nothing else names a session) | From |
|---|---|
| `penpot_session_unit_active`, `_unit_failed`, `_start_limit_hit`, `_socket_listening`, `_unit_restarts_total` | systemd (`systemctl show`) |
| `penpot_session_memory_bytes`, `_memory_high_bytes`, `_memory_max_bytes`, `_cpu_seconds_total` | the unit's cgroup, through systemd |
| `penpot_session_credentials_present` (0 to 3) | whether the credential files exist; never their content |
| `penpot_session_browser_running`, `_tabs`, `_tabs_ready`, `_viewer_open`, `_leases` | the supervisor's snapshot (`/var/lib/penpot-session/<key>/metrics.json`, 0600), counted only while the unit is active |
| `penpot_session_readiness_failures_total` (label `step`), `_signin_refused_total`, `_start_failures_total`, `_repair_failures_total` (failed reconnects), `_browser_lost_total`, `_last_ready_timestamp_seconds` | the same snapshot; the supervisor carries the counters over its restarts, so they only rise |
| `penpot_session_host_slice_memory_bytes`, `_peak_bytes`, `_swap_bytes` (label `slice`) | the top-level slices' cgroups: the sessions, the workers (`dokulab.slice`), the lead and other accounts (`user.slice`), the system ([Concurrency](#concurrency)) |
| `penpot_session_metrics_success`, `_timestamp_seconds` | the reader itself |

Alerts (`services/observability/alerts.yml`, group `penpot-sessions`, all warnings): **PenpotSessionReadinessFailing**
(three readiness failures in 30 minutes), **PenpotSessionSignInRefused** (one within the hour),
**PenpotSessionRestartLoop** (the start limit), **PenpotSessionUnitFailed** (failed for 5 minutes, not at the start
limit), **PenpotSessionMemoryNearLimit** (above 90 % of `MemoryMax` for 10 minutes), **PenpotSessionCredentialsMissing**
(fewer than three files for 15 minutes), **PenpotSessionMetricsStale** (the file older than 10 minutes),
**PenpotSessionMetricsFailing** (the reader writes, but systemd did not answer for every registered session, for 15
minutes; a host slice without a cgroup is left out, not a failure),
**PenpotSessionMetricsAbsent** (no series from agent-compute-01 for 15 minutes: the timer or Alloy's directory). A session
stopped because it is idle, or never started, fires none of them: its unit is inactive and its counters stay as they
were (`tests/observability.py` replays both). The dashboard *Virtual machines* has the row **Penpot design sessions
(agent-compute-01)**.

The lead applies it in this order, so that the rules exist when the series arrive and the directory exists when Alloy
reads it: `make observability-configure` (the rules, under its usual wrapper), step 1 below (the reader, its timer and
the directory), `make observability-agent-compute OBSERVABILITY_AGENT_COMPUTE_APPROVED=yes` (the textfile collector).

## Concurrency

`max_concurrent_sessions: 1` is a **memory** limit, nothing else (#762's investigation; the registry's comment and
#696's measurements). Nothing in the design needs one session at a time: each session has its own account, browser,
profile, socket, unit and credentials, the MCP server pairs a client with tabs by key, and the supervisor's cap only
counts the other instances in the slice. What changes with two: the slice's `MemoryHigh`, `MemoryMax` and `CPUQuota`
hold every session together, so they rise with the cap (the registry's test requires every admitted session's
`MemoryMax` to fit the slice's).

**Measured on agent-compute-01, read-only, 2026-12-22** (cgroup v2 files and `/proc/meminfo`; the host up 6.5 days, so
each peak is the highest since 2026-12-16; `memory.current` and its peak include the page cache, so they are upper
bounds of what a slice needs):

| | Now | Peak since boot | Of which now: anonymous / page cache / kernel |
|---|---|---|---|
| Host | 7.75 GiB total, 6.2 GiB available; swap 4 GiB, 0.18 GiB used | | |
| Workers (`dokulab-workers.slice`, `MemoryHigh` 4 GiB) | 1.56 GiB | 2.60 GiB | 0.33 / 0.86 / 0.35 GiB; no `high` event |
| The lead and the other accounts (`user.slice`) | 4.31 GiB | 7.01 GiB | 0.23 / 3.05 / 1.02 GiB |
| System (`system.slice`) | 0.95 GiB | 1.47 GiB | 0.08 / 0.82 / 0.06 GiB |
| Sessions (`penpotsessions.slice`, `MemoryHigh` 2.5 GiB, `MemoryMax` 3 GiB) | 0.01 GiB (none running) | **2.29 GiB**, swap peak 0.07 GiB | **133 `high` events**: a session ran against the slice's `MemoryHigh` and was reclaimed |

What this does not give: a time series. The figures during a merge-gate run and the lead's own use under load are not
separable from these since-boot peaks, and before #762 no metric held a slice's memory (the agent reads the host, not
cgroups: [alerts](/docs/guides/alerts#the-workstations-agent-task-120)). The reader now writes the four slices every minute; after
seven days the lead reads `max_over_time(penpot_session_host_slice_memory_bytes{slice="…"}[7d])` per slice, and the
same for `penpot_session_memory_bytes` while a session works (the cost per tab, to compare with 0.8 + 0.67 GiB per file).
The 133 events say the measured cost is right at the slice's `MemoryHigh` for two tabs: no headroom to add a second
session on today's limits.

**Recommendation** (the registry and the VM are unchanged; each line is the operator's decision with the VM's memory):

| VM memory | Sessions at once | `slice_memory_high` / `slice_memory_max` | `slice_cpu_quota` | What is left beside the workers' 4 GiB and the sessions' `MemoryMax` |
|---|---|---|---|---|
| 8 GiB (today) | **1** | 2560M / 3G (today's) | 200 | 7.75 − 4 − 3 = 0.75 GiB for the lead and the system: already relies on the workers staying below their `MemoryHigh` (peak 2.6 GiB) |
| 12 GiB | **2** | 5120M / 5888M (2 × 2816M + 256M) | 400 | 11.75 − 4 − 5.75 = 2 GiB |
| 16 GiB | **3** (or 2, and the workers' slice raised) | 7680M / 8704M (3 × 2816M + 256M) | 600 | 15.75 − 4 − 8.5 = 3.25 GiB |

Per session the values stay as today (`max_tabs` 2, `memory_high` 2304M, `memory_max` 2816M), unless the seven days of
per-session figures say otherwise. 16 vCPUs hold any of these: the sessions' slice weighs 50 against 100 for the lead
and the workers.

## Isolation, and what it does not give

Per project: its own system account (no login shell, no password, no sudo, no Docker group; one supplementary group,
its consumers', for the viewer's screenshots), its own browser profile (0700), its own state directory (0711: not
listable, its contents the account's alone but `views/`), its own credentials (encrypted on the host with systemd's
host key, decrypted by systemd for that unit only), its own socket (its consumers' group only). The control socket is a
Unix socket; Playwright drives Chromium over a pipe. The role's check that nothing listens on TCP or UDP as a session's
account sees only what runs at that moment, usually nothing: the proof is the live validation's, which checks it before
and while the browser runs. Chromium's sandbox stays on (agent_compute's AppArmor profile allows its user namespaces); the
unit adds the systemd hardening that leaves it working and leaves out `RestrictNamespaces=`, `MemoryDenyWriteExecute=`
and `SystemCallFilter=`. The program's worker and gate accounts can never be consumers (the role refuses them).

What it does **not** give:

- **The key is the boundary, not the socket.** The MCP server pairs a client with the identity's tabs by key alone
  and does not check the key with Penpot's backend. Anyone holding a project's key, from any machine that reaches the
  MCP endpoint, can drive that project's connected tabs, with or without a lease. Session ids are not secrets in
  Penpot's model (the server lists them in its refusal). The lease is a rule between a project's own consumers.
- **The identity's full power.** The plugin can do everything the profile may do: projects are kept apart by Penpot
  profile and team membership.
- **Root and the lead** can read everything on the host, credentials included.
- **The Unix account of the consumers.** See below.

### Two projects whose agents run as the same Unix account

Access to a session is by Unix account: the socket is `0660`, owner the session's account, group `penpot-use-<key>`.
Today `infra-validation` and `trame` both have `ubuntu` as consumer, so `ubuntu` is in both groups, and either project's
agent, running as `ubuntu`, can drive the other's session over its socket: `start` and `stop` its tabs, take or wait out
its leases, and open the other identity's files in the **prototype viewer** (`view layout`, `view screenshot`: what that
identity can see becomes visible to the other project). What it cannot do through the socket is send MCP tool calls to
the other's tabs: those need the other project's MCP key. Between such projects, the separation is the Penpot identity,
its team membership and its key, nothing on the host. Within one Unix account nothing else can be: the two agents can
read each other's files and environment and trace each other's processes.

An account in **neither** group can do nothing: the socket refuses it before the session sees a byte (`penpot-session`
exits 3, `not a consumer of '<key>'`). Checked offline (`tests/penpot-session.py`: the socket's mode and group as
rendered, the command's answer to a refused socket) and on the host by the live validation's step 10 (`sudo -n -u nobody
penpot-session status <key>`: exit 3).

What would separate them, evaluated only (no account or session is migrated):

| Option | Cost | What it isolates | Assessment |
|---|---|---|---|
| Each project's agent as its own Unix account (as the workers run as `claude-worker`), consumer of its own session only | an account, a home, the agent's sign-in and clone under it; the operator's decision (a new identity) | the socket, the session, the screenshots, and everything else of the agent: files, environment, processes | **recommended** when two projects must not see each other: the only option that does not stop at the account |
| A per-project consumer account, reached by the agent with `sudo -u` restricted to `penpot-session` | an account and a sudoers rule per project (a new privileged rule) | nothing between agents of one account: the rule lets that account into every project it names | not worth it: the boundary moves to the sudoers rule, which the shared account holds for both |
| A per-project token on the socket (the supervisor checks a secret from a file of the project's) | a token per project, its rotation, a change to the command and the supervisor | nothing between agents of one account: each can read the other's token file | not worth it alone; meaningful only with separate accounts, which already separate by group |

- **The AppArmor trade-off** of the shared browser ([Browser](/docs/guides/agent-compute#browser)) applies to the session's
  account as to any other.

## The lead's steps

1. **Configure** (accounts, groups, sockets, units, limits; the credentials):
   `scripts/secrets.py run /penpot -- make penpot-sessions-configure PENPOT_SESSIONS_CONFIGURE_APPROVED=yes`.
   The credentials are the identity's address, password and MCP key, by the variable names the registry gives
   (`PENPOT_MCP_TEST_EMAIL`, `PENPOT_MCP_TEST_PASSWORD`, `PENPOT_MCP_TEST_KEY` for `infra-validation`). The play names
   any variable that is missing and stores the others. Without the store's wrapper, it configures everything but the
   credentials. A session's socket listens only once its three credential files exist; until then the play names it
   and keeps the socket stopped. A consumer added to `penpot-use-<key>` gets access at its next login.
2. **Live validation**, on agent-compute-01 as a consumer (the lead for `infra-validation`):
   `scripts/secrets.py run /penpot -- make penpot-session-validate PENPOT_SESSION_VALIDATE_APPROVED=yes PENPOT_SESSION_FILE_A=<id of mcp-poc-a> PENPOT_SESSION_FILE_B=<id of mcp-poc-b>`.
   `scripts/penpot-session-validate.py` runs eleven steps and prints PASS or FAIL with times: readiness, lease, the
   design round trip (a scratch page, a board, a rectangle and a text, and a second board the rectangle's click leads
   to: created, read, changed, exported, read again),
   two sessions with their own files, the lease rules and the sandbox (every renderer in a user namespace other than
   the browser's and under a seccomp filter, read with `sudo -n readlink` and `/proc/<pid>/status`), the kill and
   recovery (`sudo pkill` of the session's browser), release (leases released, unit inactive, the scratch page kept),
   the prototype viewer on file A's scratch page (no plugin tab opened, the scratch board's layout with the rectangle
   in it, a click and a hover on the viewer's header refused with the viewer unchanged, a click on the rectangle by its
   id leading to the second board, a scroll, a screenshot readable by the consumer, the errors, the tab limit counting
   the viewer), no port, a non-member refused (`sudo -n -u nobody penpot-session status`: exit 3), and cleanup (A
   started again, the scratch page removed, lease released, unit inactive).
3. **What needs the operator** (decision work packages, not run by the script): a person editing the same file while
   an agent works, a restart of the MCP pod at an agreed time, the measurements over hours.

### Adding a project

An entry in the registry: the key, the project agent's Unix account as consumer, the store path and variable names of
the project's own identity (created as in [onboarding](/docs/guides/penpot-project-onboarding#2-the-projects-automation-identity),
its password and key in the project's own Phase application). Then step 1 with that store path. The project's agent
never receives the password; it needs only its key, from its own store.

### Registered projects

| Key | Consumer | Identity | Notes |
|---|---|---|---|
| `infra-validation` | the lead | the infrastructure test identity | live validation only |
| `trame` | the operator's account, as which the project's agent runs | a dedicated automation profile, created by the lead; its address, password and MCP key under the store path `/penpot` (`PENPOT_SESSION_TRAME_*`) | registered on the operator's authorization of 2026-12-22. The project's team, files, repository and agent are its own: the infrastructure provisions the session only |

What a registered project should know:

- **One session host-wide.** While one project's browser runs, another's `start` is refused (`host-wide limit reached`).
- **Same Unix account, no separation by account.** Two sessions whose consumers are the same account are kept apart
  only by Penpot identity, team membership and key ([what each can do to the other](#two-projects-whose-agents-run-as-the-same-unix-account)).
- **Nothing to keep awake.** The browser is headless and supervised: no window, no foreground tab, no person's
  computer. It stops after `idle_minutes` without a lease or a task and starts again on the next `start`; after a reboot
  the socket listens again and the next `start` brings the browser back.
- **A person can work in the same file** from their own browser under their own profile: the session is another
  participant of the file, not a replacement of theirs.
- **Prototypes.** `penpot-session view …` opens a file's prototype in the viewer and drives it
  ([Prototype viewer](#prototype-viewer)), in a tab of its own that counts in `max_tabs`.

## Recovery

| Symptom | Cause | What to do |
|---|---|---|
| `refused: not ready (failed: …)` | the readiness sequence failed at the step named | the reason says which step; `status` shows it. After a fix, `start` again |
| `not ready (stale …)` | the tab reloaded or its plugin disconnected | wait about 15 s: the supervisor repairs it; then `connect` again (new session id) |
| `credential … missing` in the unit's log (`journalctl -u penpot-session@<key>`), exit 78; or the unit failed with 243 (`CREDENTIALS`) before the supervisor ran | a credential was never stored, or its file was removed or cannot be decrypted | step 1 under the store's wrapper, then `sudo systemctl reset-failed penpot-session@<key>.service` and `sudo systemctl restart penpot-session@<key>.socket`. Neither status is restarted by systemd |
| `the session could not be checked now (verifying: timeout)` | the MCP endpoint did not answer the check in time: the lease holder's own long task, an MCP restart | nothing changed: try again a little later |
| `the session is not connected to the server: the tab is being reconnected` | the MCP server holds no such session any more (it restarted) | wait about 15 s, then `connect` again: the tab is ready under a new session id |
| fewer tabs, or none, after a restart; `the previous run ended with oom-kill` in the log | the previous run was killed (memory) or crashed: one tab restored after one such run, none after two | `start` the other files again; if it repeats, lower the tabs per session or raise the limits with the VM's memory |
| `sign-in refused: HTTP …` | the password changed, or the identity was disabled | store the current password (step 1), or reset it ([onboarding](/docs/guides/penpot-project-onboarding#recovery)) |
| `host-wide limit reached` | another project's session is running | wait for it to stop (idle or `stop`), or raise the limit with the VM's memory |
| `tab limit reached` | `max_tabs` files open | finish another file's work: `release`, then let it idle out, or `stop` |
| `the session answers as another profile` or `another file open` | the tab drifted (navigation, a profile switch) | the tab is *failed*; `start` again reloads it and checks again |
| the unit does not start again after crashes | five starts within 10 minutes | read the log, then `sudo systemctl reset-failed penpot-session@<key>.service` |
| `no viewer open: view open first` | the viewer was closed: by `view close`, `stop`, the idle stop, a restart, or because the application left the viewer (`viewer closed: …` in the log) | `view open` again |
| `view open: the file has no such page` | `--page` is not a page of that file | leave `--page` out (the first page), or take the id from the file |
| `view click: no such shape in the viewport` | the shape is not on the current board, or is hidden | `view layout` lists the shapes and their boxes; `goto` the board |
| `view click: the shape's centre is not on the board in the viewport` | the shape is clipped by the board, or the board is scrolled or larger than the viewport | scroll, or another viewport; `--at` a point from a screenshot |
| `view click: shapes have no position here (…)`; `unavailable` in `view layout` | the board is drawn past its box (shadow, blur, outer stroke, content outside), or the viewer shows no thumbnails | `--at` a point from a screenshot |
| `view screenshot: the consumers' group is unknown on this host` | the role did not create `penpot-use-<key>` or the unit lacks its supplementary group | run step 1 |

## Sign-in expiry, key rotation and revocation

- **Sign-in**: a Penpot browser sign-in lasts 168 hours without use and 720 hours at most. The supervisor reads the
  profile at every readiness and signs in again with the stored password when it expired: no step for anyone.
- **Rotating the MCP key**: signed in as the identity, *Settings → Integrations → Regenerate*; the old key stops at once.
  Store the new value in the project's store (for `infra-validation`, `/penpot`), run step 1, then
  `penpot-session stop <project>` (or let it idle) so that the next start reads it. The plugin reads its key from the
  backend when the tab loads, so open tabs keep working until they reload; the supervisor's check uses the stored one.
- **Rotating the password**: the same, with the identity's password.
- **Revoking a project**: remove its entry and run step 1: the socket stops and its configuration, limits and
  credentials are removed. The account and its browser profile stay until the lead deletes them
  (`userdel penpot-session-<key>`, `rm -r /var/lib/penpot-session/<key>`). On Penpot's side: delete the key or turn MCP
  off for the identity, and remove it from the project's team.

## What is verified, documented, unsupported, untested

| Item | State |
|---|---|
| The supervisor's logic: readiness order, the lock, the tab limit, leases (one consumer, renewal, expiry, extension by traffic, the session id to the holder only), invalidation on reload, repair, stop and idle rules decided inside the queue, refusal once stopping, a failed check that changes nothing, a session the server lost made stale and repaired, the plugin's report filtered, crash and restore (all tabs, one, none by how the previous run ended), the host-wide limit, the MCP answer formats, no driver error text in an answer or the log, the control socket's line handling (size cap, malformed JSON, a second line ignored) | **verified offline**: `tests/fixtures/penpot-session/core-check.mjs`, 42 checks with a fake browser and clock (`make penpot-sessions-check`) |
| The command: requests, outputs, exit statuses, refusals before sending | **verified offline** against a fake socket |
| The concurrency figures: the host's memory and swap, each top-level slice's current and since-boot peak, the sessions' slice's `high` events | **measured** read-only on agent-compute-01, 2026-12-22 ([Concurrency](#concurrency)); the seven-day series start with the reader |
| A non-member refused by the socket (exit 3) | **verified offline** (mode and group as rendered, the command's answer); on the host **untested** until the live validation's step 10 |
| The prototype viewer's logic: arguments refused before the browser, the viewer route built and recognised, the tab limit counting it both ways, no viewer action reaching a plugin tab, layout and error reports reduced (no text, redaction, bounds), the layout placed from the file's data (zoom and offset, depth-first order, rotation, hidden shapes, a board drawn past its box, only a board of the page; #794), screenshots bounded in size and count, the viewer gone, stopped or lost | **verified offline**: the same `core-check.mjs`, 10 of its 46 checks (a tab gone as it opens not kept; C1, bidirectional and zero-width characters removed; presigned signatures redacted) |
| The viewer's Playwright side: the viewport, refusal of any other address before a request, a navigation elsewhere aborted, the application leaving the viewer closing the tab, a popup that loads nothing and is closed, a page that is neither a plugin tab nor the viewer navigating nowhere (and no route of the driver before the first `view open`, one after), a click or hover outside the prototype (the viewer's header, a shape under it, the live validation's header point) refused, hover, click on a hotspot by the shape's id, wheel, the layout of a board drawn on a canvas (the board from the thumbnails, the shapes from the file's data; a shape clipped by the board refused; a board drawn past its box without positions; #794), errors by kind, screenshots in a 0750 directory as 0640 files of the consumers' group with rotation | **verified** against a stand-in page rendered as the deployed Penpot renders the viewer (canvas, hotspots without ids, thumbnails outside the section), served by Playwright's routing (no listener), this host's Chromium (`tests/fixtures/penpot-session/viewer-check.mjs`, 15 checks, run by `make penpot-sessions-check` where Playwright is installed), 2026-12-23 |
| The viewer's route and what it reads in the page (`?screen=viewer`, `data-viewer-section`, the thumbnails' `shape-<id>`, the svg over the canvas and its view box, `overlay-<id>`) and in `get-file` (pages-index, a shape's type, parent, shapes, hidden, selrect, points) | **documented**: Penpot 2.20.0's source (`routes.cljs`, `router.cljs`, `ui.cljs`, `viewer.cljs`, `viewer/viewport_wasm.cljs`, `viewer/thumbnails.cljs`, `viewer/shapes.cljs`, backend `rpc/commands/files.clj`); the canvas and the thumbnails seen live by the lead (#794, 2026-12-23) |
| The viewer against our Penpot (the board and shapes found, interactions followed, the screenshot, the 0711 state directory and the group's access) | **untested** until the live validation's step 8; before #794, step 8 failed on 2026-12-23 (`board: null`: the board drawn on a canvas) |
| The monitoring: the reader's output (idle, running, failed and incomplete sessions, a snapshot of the wrong shape, systemctl failing), its units, the counters in the supervisor (by step, sign-in refused, failed starts and reconnects, browser lost, carried over a restart), the alerts replayed (each fires; none for an idle or never started session), the dashboard generated | **verified offline**: `tests/penpot-session.py`, `core-check.mjs`, `tests/observability.py` |
| The reader on agent-compute-01 (systemd's property names and values on Ubuntu 26.04, `memory.peak`, Alloy reading the file) | **untested** until the lead applies it |
| The units, limits, slice and configuration as rendered; the registry's arithmetic | **verified offline**; the rendered units pass `systemd-analyze verify`, exposure 4.3 by `systemd-analyze security --offline` (2026-12-21) |
| The supervisor under socket activation: refuses without systemd's socket, answers `status`, refusals, `stop`, persists its tabs | **verified** on agent-compute-01 as the worker with `systemd-socket-activate` and synthetic credentials (no browser, no Penpot), 2026-12-21 |
| The Playwright calls the driver uses (persistent profile with the sandbox on, init script, exposed function, the hello and report, the menu click), on this host's Chromium 160.0.8195.19 | **verified** against a local stand-in page, not Penpot, 2026-12-21 |
| The role's tasks and expressions | **verified** in check mode on agent-compute-01 without root (nothing changed) |
| The menu's test id `mcp-btn`, the item *Connect*, the report `penpot-mcp:session`, the workspace address `?screen=workspace&team-id=…&file-id=…` | **documented**: Penpot 2.20.0's source (`mcp_menu.cljs`, `mcp.cljs`, `routes.cljs`), not run against our Penpot by this change |
| The readiness sequence, the design round trip, two sessions, kill and recovery against our Penpot | **untested** until the lead's live validation: not measured yet |
| Chromium's sandbox under the unit's `NoNewPrivileges=` with agent_compute's AppArmor profile | **untested** until the live validation's step 5 (expected to work: the transition is from an unconfined process) |
| `IPAddressAllow=` against our Penpot (the frontend, the API, the MCP WebSocket through the front door; no request elsewhere that the workspace needs) | **untested** until the live validation |
| A person editing the same file while an agent works; a restart of the MCP pod; stability over hours; memory per tab under the unit | **untested**: they need the operator or time |
| A browser-independent mode, a service identity, a check of the key by the backend | **unsupported** by Penpot 2.20.0 (upstream issue 12760 open) |
