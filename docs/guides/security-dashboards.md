---
title: Security dashboards
description: 'The Grafana folder Security: Security Operations (the event-driven live map wall) and Firewall Analytics, what they query and cost, how the live map draws and its delay, what to check after deployment'
published: true
tags:
- guide
- current
editor: markdown
date: '2026-12-12T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Security dashboards

> **ID:** GUIDE-security-dashboards · **Type:** guide · **Status:** current · **Updated:** 2026-12-12 · **Source:** Homelab/homelab-iac · commit [5e3962fb127a](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/5e3962fb127a3409c3f639fa9bde0448bc466845/docs/guides/security-dashboards.md) · `docs/guides/security-dashboards.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/security-dashboards.md)

The Grafana folder **Security** shows what pfSense blocked. Its events come from Loki (`job="pfsense-filterlog"`,
the [field contract of the pipeline](/docs/guides/firewall-log-pipeline#field-contract) that ships them). Blocked traffic is not a
confirmed attack, GeoIP locations are approximate and a source address can be spoofed or shared: the panels say
"blocked events" and "observed sources".

| Dashboard | For | Time | Refresh |
|---|---|---|---|
| **Security Operations** (`security-operations`) | A wall: what is blocked now, the last hour, whether the feed is live; the map and the rate fit one 1080p kiosk screen | Fixed per panel; the time picker changes nothing | 10 s |
| **Firewall Analytics** (`firewall-analytics`) | Looking into a period: map, sources, events, with filters | Picker, 6 h by default | 1 min |

Loki keeps 7 days: a longer range shows 7 days, and a "previous period" older than that shows nothing.

**GeoIP attribution.** The locations and networks come from the DB-IP Lite databases, looked up on the observability VM
([GeoIP in the pipeline guide](/docs/guides/firewall-log-pipeline#geoip)); their licence (CC BY 4.0) asks for the credit
**[IP Geolocation by DB-IP](https://db-ip.com)**. Both dashboards show it as a one-row text panel directly under their
map (the live map on Security Operations, the analysis map on Firewall Analytics), visible without hovering. It is the
dashboards' only link outside Grafana, and a link the viewer may follow, not a request made when the page loads
(`tests/security-dashboards.py` and `tests/security-map.py` check both).

## Security Operations

Made to be read from across a room, and readable first: the live map is the first and largest thing, two ranked bars
beside it, then the rate and the sources, the feed's health, two more rankings and the newest events, one row after
the other. In kiosk mode (`?kiosk`) at 1080p the map, its attribution and the rate are in view without scrolling; the
page scrolls for the rest (it was first squeezed onto one screen, and the operator found the lower panels unreadable).
Every number is on the Internet side (`zone="wan"`), inbound, blocked (`block` or `reject`; `reject` was never
observed here).

**Grid** (24 columns, rows of 30 px; about 80 px a column at 1920 px, 60 px at 1440 px):

| Row (y) | Panels (columns wide × rows high) |
|---|---|
| 0 | Live map 16 × 17, with the DB-IP credit under it (16 × 2); beside it Source countries 8 × 9 and Targeted services 8 × 10 |
| 19 | Blocked inbound per minute 16 × 6, Distinct sources 8 × 6 |
| 25 | Feed health 24 × 5: three tiles side by side (`orientation: vertical`; `horizontal` makes three full-width bars) |
| 30 | Source networks 12 × 9, Most active sources 12 × 9 |
| 39 | Recent blocked attempts 24 × 9 |

What the rendered pages showed (work package #423, round 2), and what the dashboards do about it:

- **A bar is named by its row.** The `organize` transformation renames the value column to `events`, which gives that
  field a display name, and a bar's title is its value field's display name when it has one: all four bar gauges showed
  six bars titled `events`. An override on the field `events` sets `displayName` from the row (`${__data.fields.src_country}`,
  `…dst_port`, `…src_as_org} · ${…src_asn}`, `…src_ip} ${…src_country}`, with the value mappings still applied), and the
  panel reads the numeric fields (`reduceOptions.fields` empty), because `/^events$/` no longer matches a display name.
  The test refuses a bar gauge whose renamed value has no such override.
- **An empty cell is a dash.** `noValue` at a panel's defaults applies to every empty cell, so an ICMP event showed the
  panel's "Nothing blocked in the last 30 s" as its service. Every table's `noValue` is `-`; an empty table says
  Grafana's own "No data".
- **The credit line is two rows high**: one row cut its letters in half.
- **The live map is fitted to its panel** (below, "Live map files"): the whole world at any ratio from 0.8 : 1 to 4 : 1.

`tests/security-dashboards.py` holds the rules both dashboards follow: a stat tile is 6 columns wide at least and has
one value for each 6 columns; a bar gauge or a table is at least 8 columns wide (a bar gauge 9 rows high for its six
bars, a table 8); a timeseries, map or live map at least 12 wide; at most three panels in a row (the credit line is a
caption); the map first and the largest panel; and in kiosk mode at 1080p the rate ends within 1040 px. The map is 17
rows (about 640 px): the world needs about 515 px of height in a 1000 px wide panel (1920 px with the menu docked) and
about 360 px in a 690 px one (1440 px), and 20 rows left a quarter of it empty.

| Panel | Answers | Reads |
|---|---|---|
| Live map | What is being blocked now, from roughly where | Loki: the events of the last 30 s |
| Source countries (1 h) | Where the blocked sources are, approximately | VictoriaMetrics, `…:country:count1m` |
| Targeted services (1 h) | What is being tried: the service usually found on the port (`SSH · 22`, `RDP · 3389`, `port 8443` when unnamed) | VictoriaMetrics, `…:port:count1h` |
| Source networks (1 h) | Which networks (AS) the sources belong to | VictoriaMetrics, `…:network:count1h` |
| Blocked inbound per minute | Is it busier than usual: the mean of the last ten minutes (0 after ten quiet minutes) against the same time yesterday (no data until a day is recorded), the last hour as a line | VictoriaMetrics, `pfsense:firewall_events:count1m` |
| Distinct sources (1 h) | How many addresses, the last 6 hours as a line | VictoriaMetrics, `…:sources:count1h` |
| Most active sources (1 h) | The five addresses with the most blocked events | Loki, one instant query |
| Recent blocked attempts | The newest events, newest first | The live map's answer (Grafana's Dashboard data source), no query of its own |
| Feed health | Is the picture live: age of the last recorded blocked inbound event on the Internet side, what the map shows (red past 10 min, `1 day` when none for a day), age of the GeoIP database (red past 45 days, as the alert), lines that did not parse in the last hour | VictoriaMetrics |

The metrics are recorded once a minute by Loki's ruler from the same logs (work package #416's contract: `pfsense:…`
names; no metric carries an address). So a ranking is at most a minute old, and "last hour" is the sum of the last 60
one-minute samples, except for the ports and the networks (#429): Loki ranks those over the hour itself, once a minute,
and records the 10 largest (`…:count1h`); the panel reads their latest value (`last_over_time` over 3 minutes, so that
one missed evaluation does not blank it) and shows six, never adding the values up. Their counts are the hour's true
counts, not lower bounds; a port or network outside the hour's top 10 is not shown, as it would not be among the six.
"Most active" ranks by events in the hour, not by how many minutes a
source was seen: that would take a Loki range query or addresses as metrics, both excluded.

A service name says what usually listens on that port, not what the sender meant; the number is always beside it.

### Live map

Each arc is one blocked inbound event: it leaves the approximate location of the source, travels to the site in about
a second, ends in a short ring at the site, fades and is gone (about two seconds in all). **The path is an
illustration**, not the route the packets took. The location is a GeoIP estimate, and a source address can be spoofed or
belong to a relay. Nothing is drawn that was not read from Loki.

| What you see | Meaning |
|---|---|
| Amber arc | One event |
| Red arc | The third or later arc from the same location (0.1°) in 5 minutes |
| Thicker arc | Several events merged into one arc (the same source, port and protocol in the same second) |
| First line | How far the map runs behind the firewall, and the time of the last successful refresh |
| Third line, when shown | This screen's clock is off against the firewall's (or the pipeline is late); the replay allows for it |
| Second line | Over the last 5 minutes: arcs drawn, events merged, and what was not drawn: without location, late (or the tab was hidden), over the cap |
| `answer cut at 300 lines` | The last answer reached the query's line limit: some events of those 30 s were not read |
| `Idle: …` in the middle | Refreshes succeed and their answers held no new event with a location for a minute. It claims no more: a screen clock more than 30 s ahead makes every answer empty (the panels beside the map show the counts) |
| `No successful refresh for … s: this is not live` in red | No answer for 30 s: Loki fails or the page cannot reach Grafana |

**How it works, and its delay.** The dashboard refreshes every 10 s; the map's one query returns the blocked events of
the last 30 s (300 lines at most, newest first). Each answer overlaps the one before; the panel remembers entries by
timestamp and line (Loki itself keeps one of two identical entries) and takes only the new ones. Each new event is
scheduled at **its own time plus its answer's age, the refresh interval and 2 s**. The age is the median, over the
last ten answers that brought new events, of this screen's clock minus the time of the newest new event: it holds the
pipeline's delay and any offset between this screen's clock and the firewall's, so the replay is steady whatever the
screen's clock says (a jump of more than 30 s, a clock being set, starts the measure again). The 2 s cover pfSense's
whole-second stamps. The map runs about 15 s behind the firewall and says so, and arcs come one by one at the pace the
events happened, not in a burst at each refresh. When the smallest recent age is below -1 s or above 15 s the status
says the screen's clock is off (an age that is too large may also be a late pipeline; the two cannot be told apart from
the data). The events of one second are spread evenly over that second. The interval
used is the median of the last five observed between answers, so one slow refresh does not move it, and a slower
refresh chosen in the picker makes the map run further behind instead of bunching. An event whose moment passed more
than 10 s ago when it could be drawn is not drawn but counted as late: a hidden tab draws nothing and replays no
backlog when shown again. The first answer after opening the page draws only what is within 10 s of its moment; older
events of that window are history and are not counted. What is already past its moment (at page open, when a tab is
shown again) is drawn over the next 1.5 s in its order, not in one frame. Nothing is launched before the map answers
(`convertToPixel` throws until the plugin has set the option). What the panel remembers is pruned against each answer
(entries two minutes older than its oldest), and a state is never reused once stopped (the panel was detached) or made
by another version of the code (the dashboard was edited): the old one's timers and elements are removed first.

At most 150 arcs are in flight; a new arc removes the oldest, which is counted. Events without a location are counted
only. The marker is an approximate point for Greater Montreal (dashboard constants `site_lon`, `site_lat`): never put
the real location there, the dashboard is in a public repository.

**Why it is cheap to draw.** The arcs are zrender shapes (a curve drawn by its `percent`, a head, a ring) added to the
chart's zrender instance on their own canvas layer (`zlevel` 10), with pixel positions from `convertToPixel` on the
map, recomputed within a second when the panel is resized. **The map's layout** (`geoLayout`) is the largest map of the
world's own proportions (the geometry's bounding box, its height scaled by 0.75 as ECharts does for longitude and
latitude) that fits the room between the status lines (60 px above) and the caption (26 px below), centred, the bands
left over shared evenly, through the geo component's `layoutCenter` and `layoutSize`; with `top` and `bottom` alone
ECharts sizes the map by the height and cuts it at the sides of a panel narrower than 2 : 1. The layout depends on the
panel's size only: the option returned at each refresh carries it unchanged, and the one clock tick that sees the size
change sets it (`chart.setOption({ geo })`, the only option the code sets itself) and moves the arcs. zrender repaints only the layers whose elements changed and
its animation loop sleeps when nothing moves: the map is painted when the option is set, the arcs' layer only while an
arc moves, and **nothing is repainted when nothing arrives** (no looping effect, no trail, no ripple). The option
ECharts holds (the map, the site, the caption) is the same at every refresh, so a refresh never touches an arc in
flight. ECharts' `graphic` component with keyframe animations was the alternative: each arc would be added and removed
by `setOption`, and every `setOption` runs ECharts' whole update, which rebuilds the map's regions (`MapDraw` in
ECharts 5.6.0), two full redraws per event.

**What it costs per refresh.** Loki: one log query over 30 s (about 7 lines at the 14 events a minute seen on
2026-12-11, at most 300) and one instant `topk` over the last hour for the most active sources. VictoriaMetrics: nine
small queries on series recorded once a minute. The ticker reuses the map's answer. No Loki range query, nothing over
6 hours. `tests/security-dashboards.py` counts the queries by data source and type.

**Why 10 s.** The delay shown on the map is the pipeline's delay, one interval and 2 s: about 15 s at 10 s, 35 s at
30 s. Below 10 s Grafana
re-renders every panel of the page more often for metrics that change once a minute, and the map's window would have
to shrink below the pipeline's own delay. 10 s keeps the map within a quarter minute of the firewall at two Loki
queries per refresh.

## Firewall Analytics

Filters: firewall, interface, zone (`wan`), direction (`in`), action (`blocked`: block or reject), protocol, source
country code and destination port. The last two are text: they are regular expressions on fields that are not stream
labels, and `.*` means any (an empty box matches only events without the field). Every filter applies to every panel.

- **Map:** Security Operations' map for the selected filters and range (work package #540), a Business Charts panel
  with the live map's geometry, colours, site marker and whole-world fit (below): a point per approximate location, the
  300 with the most events, sized by a square root of its events up to a cap, and a curved arc to the site from each of
  the 50 busiest, wider and stronger with its events; amber, red for the five busiest. It is an analysis view, not a
  live one: drawn once per answer, nothing moves; the status line on the canvas gives the events and locations drawn and
  the range. No map tiles are requested from outside. The count beside it says how many events have a location; 0
  beside events means no location data yet. Locations are approximate GeoIP estimates, the arcs are illustrative, and
  whether the events were blocked or allowed depends on the Action filter. Code: `services/observability/panels/firewall-map.js`,
  copied into the panel by `panels/build.py`; it accepts the answer of the instant query as a frame per location or as a
  table. No item has a name and the built-in tooltip is off (GHSA-fgmj-fm8m-jvvx, as for the live map).
- **Sources:** countries, addresses, networks (AS), destination ports, protocols, and sources with 5 or more events to
  one port.
- **Recent events:** the newest 200 events, with column filters. Source and rule cells open Explore for that address
  or rule.

Without a GeoIP database the country count, the map, the country and network tables and the country column have no
data (the tables say Grafana's own "No data", an empty cell a dash); everything else reads the same.

**The map's view.** Since #540 the map is the live map's own panel and its whole-world fit (`geoLayout`: the world's
proportions in the room the panel leaves, centred, laid out again when the panel's size changes, no roam, no zoom). What
follows describes the Geomap it replaced, kept for what was learned. The Geomap's view was fixed: `coords`, centred on 20° N, 0° E, zoom 0, wheel zoom off. Grafana
13.3.1 never shows the world narrower than its panel (one world, no copies), so zoom 0 means "the world as wide as the
panel" at any panel size; nothing in it depends on the events, the filters or the range, and it is the same before and
after each refresh. The projection is Mercator, so a panel wider than the world is high cuts the poles: centred on
20° N, a 2 to 1 panel (16 columns by 17 rows at 1920 px in kiosk) shows about 72° N to 55° S, every inhabited
coast; a narrower panel (1440 px with the menu) shows the whole world with a band of ocean above and below; a very
wide one (2560 × 720) shows about 67° N to 44° S. The two counts are stacked beside it (8 × 8 and 8 × 9) and the
credit is two rows high under it.

What was tried and refused, seen rendered on 2026-12-12: the view `fit` on the basemap's layer (`allLayers: false`,
`layer: "countries"`). At the first load the outlines are not there yet and Grafana shows its default (the equator in
the middle: northern Europe and Siberia cut in kiosk, empty ocean below); at the first refresh the fit is applied,
the centre jumps to about 46° N and Australia, southern Africa and most of South America leave the panel. A view that
moves once after a minute and hides a third of the inhabited world is worse than a fixed one.

**Limit.** Loki refuses a metric query that answers more series than `max_query_series`, and a top-N by source
address counts every distinct address of the range before `topk` keeps the largest. Observed on real events
(2026-12-11): about 400 distinct sources an hour on the WAN, so Loki's default of 500 refused the source tables
beyond about an hour ("maximum number of series (500) reached"). The observability role sets the limit to 100,000
(`loki.yml.j2`), which covers the seven days kept at the observed rate (about 10,000 distinct sources a day). A range
with more than that shows the error in those panels: narrow the range or the filters.

## Live map files

### Files

| Path | What it is |
|---|---|
| `services/observability/panels/security-map.js` | The panel's code; the source |
| `services/observability/panels/build.py` | Copies it into the dashboard (`--check`), and rebuilds the world outlines (`--world`) |
| `services/observability/panels/world-110m.geojson` | Natural Earth 1:110m countries (public domain), served by Grafana at `/public/homelab-geo/` |
| `services/observability/dashboards/Security/security-operations.json` | The dashboard |
| `ansible/roles/observability/defaults/main.yml` | The plugin's version and checksum |

The code runs in the viewer's browser with the viewer's Grafana session, so review a change to it as code. Edit the
`.js` file, run `build.py`, then `.venv/bin/python tests/security-map.py`: it runs the code under Node with a stand-in
clock, timers and zrender animator, and checks the replay by event time, the spreading of whole seconds, de-duplication
across overlapping answers, that a refresh restarts nothing, the merge, the cap, the hidden tab, the re-projection on
resize, the idle and not-live states, and that nothing animates when nothing arrives. What it cannot show is how smooth
it looks: only a browser shows that.

The plugin, why it is used with limits, and its advisory: [Business Charts
reference](../reference/external/grafana-business-charts-7-3-0-on-grafana-13-3-1.md). To update it, change the version
and the checksum of the archive together, read its changelog and which ECharts it bundles, and check the panel in a
browser.

### Deploying and checking the other panels

None of these dashboards' queries has run against Loki, and neither dashboard has been drawn in a browser. After
deployment:

1. Both dashboards load without a panel error over 1 h, 24 h and 7 d; note how long the slow queries take.
2. The map: markers sit at plausible places (latitude and longitude arrived as numbers), the outlines show, and the
   panel inspector's data holds `latitude`, `longitude`, `events`.
3. Recent events has its columns (they are extracted from the `labels` field of Loki's answer).
4. Each filter changes the panels; `.*` in the two text filters shows events without a country or a port.
5. A source cell opens Explore with that address; the port number opens Firewall Analytics filtered to it.
6. Firewall Analytics' load on Loki over 7 d (its queries scan the logs; Security Operations no longer does).

### Deploying and checking the live map

`make observability-configure` (approval-gated, from the workstation) downloads the plugin's archive, verifies it and
recreates Grafana. The page needs the metrics of work package #416 (Loki's ruler writing to VictoriaMetrics): without
them every panel but the map, the ticker and the most active sources says there is no data, and Feed health shows
`1 day`. Check after deployment, with real events, on the screen it is meant for:

1. Grafana's log shows the plugin registered, without a signature error; Grafana serves
   `/public/homelab-geo/world-110m.geojson` (HTTP 200) and the map shows the outlines.
2. In Explore, the entries of the map's query carry the structured metadata (`src_ip`, `src_lat`, `src_lon`,
   `src_country`, `dst_port`) in the frame's `labels` field; the panel and the ticker read it from there.
3. No status line says the screen's clock is off. The replay allows for an offset of a few seconds or minutes, but
   an event stamped in the wrong time zone lies hours outside the query's 30 s window and never reaches the map: check
   pfSense's clock and zone against the logs' times in Explore.
4. Arcs come one by one, not in bursts every 10 s; nothing moves when nothing is blocked (the browser's performance
   panel shows no frames then); the status line's delay is about 15 s and `late` stays near 0 while the tab is visible.
   **Smoothness is for the eye: no test here can show it.**
5. In kiosk mode at 1080p the map, its credit and the rate are in view without scrolling; every panel has room for its
   content at 1920×1080, 2560×1440 and 1440×900 (a panel squeezed to invisibility was the operator's finding), and
   the names and numbers read from a few metres away.
6. The ranked bars agree with Firewall Analytics over the last hour (the port and network bars are Loki's own count over
   the hour, at most a minute old; Analytics counts to the second); the service names show with the port number; the ticker lists the newest events.
7. Feed health: last event under 2 min, GeoIP database age in days, parse failures 0. With a test instance's Loki
   stopped, the map says it is not live within 30 s and last event turns red within 10 min.
8. Loki's and Grafana's load with the page open: two Loki queries every 10 s, none cancelled.

## What was verified, and how

| What | How | Result |
|---|---|---|
| Layout rules (widths, heights, panels per row, map first and largest, the rate in view in kiosk at 1080p) | `tests/security-dashboards.py` asserts them on the JSON of both dashboards | Pass; the layout before work package #423 fails them |
| The Geomap's view (replaced by #540) | The same test, and the Grafana 13.3.1 source read (above) | Superseded |
| Firewall Analytics' map: both shapes of an instant Loki query, empty data, events without a location, the site constants, layout at any ratio and on resize, no item name, no timer | `tests/security-map.py` under Node; the panel, query, constants and code from Git in `tests/security-dashboards.py` | Pass; **not rendered** |
| The live map's code | `tests/security-map.py` under Node | Pass; smoothness is not shown by it |
| The live map's layout: the whole world, centred, the bands even, at 680×750, 1000×750, 1880×540, 600×750 and 2400×600; laid out when the size changes, not on a refresh | The test, and the layout function run against the real ECharts 5.6.0 (SVG, server-side): the world's corners fall inside the panel with equal bands at each size | Pass |
| The bars' names, the empty cells, Feed health's tiles, the credit line | The lead's rendering at 1920×1080, 1440×900 and kiosk (round 2 of #423) found them; the tests now assert the cure | Asserted on the JSON; **not rendered by this change** |
| Rendered dashboards at 1920×1080, 2560×1440, 1440×900, kiosk and 2560×720 | Not by this change: it needs the read-only Grafana identity that work package #427 decides | **Not verified**; the lead takes the screenshots and what they show is corrected here |
