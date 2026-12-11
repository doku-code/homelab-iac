---
title: Security dashboards
description: 'The Grafana folder Security: Security Operations and Firewall Analytics, what they query and cost, how the live map''s plugin and geometry are provisioned, what to check after deployment'
published: true
tags:
- guide
- current
editor: markdown
date: '2026-12-11T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Security dashboards

> **ID:** GUIDE-security-dashboards · **Type:** guide · **Status:** current · **Updated:** 2026-12-11 · **Source:** Homelab/homelab-iac · commit [dc2b25a66c21](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/dc2b25a66c21a03078d8d9dc394d7b0fe3874cde/docs/guides/security-dashboards.md) · `docs/guides/security-dashboards.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/security-dashboards.md)

The Grafana folder **Security** shows what pfSense blocked. Its events come from Loki (`job="pfsense-filterlog"`,
the [field contract of the pipeline](/docs/guides/firewall-log-pipeline#field-contract) that ships them). Blocked traffic is not a
confirmed attack, GeoIP locations are approximate and a source address can be spoofed or shared: the panels say
"blocked events" and "observed sources".

| Dashboard | For | Time | Refresh |
|---|---|---|---|
| **Security Operations** (`security-operations`) | What is happening now: the live map, the last hour, the last 6 hours | Fixed per panel; the time picker changes nothing | 5 s |
| **Firewall Analytics** (`firewall-analytics`) | Looking into a period: map, sources, events, with filters | Picker, 6 h by default | 1 min |

Loki keeps 7 days: a longer range shows 7 days, and a "previous period" older than that shows nothing.

**GeoIP attribution.** The locations and networks come from the DB-IP Lite databases, looked up on the observability VM
([GeoIP in the pipeline guide](/docs/guides/firewall-log-pipeline#geoip)); their licence (CC BY 4.0) asks for the credit
**[IP Geolocation by DB-IP](https://db-ip.com)**. Both dashboards show it as a one-row text panel directly under their
map (the live map on Security Operations, the Geomap on Firewall Analytics), visible without hovering. It is the
dashboards' only link outside Grafana, and a link the viewer may follow, not a request made when the page loads
(`tests/security-dashboards.py` and `tests/security-map.py` check both).

## Live map

Each curve runs from the approximate location of a source address that pfSense blocked on the Internet side to a
marker for the site. **The path is an illustration**: it is not the route the packets took. The location is a GeoIP
estimate, and a source address can be spoofed or belong to a relay. Nothing is drawn that was not read from Loki.

| What you see | Meaning |
|---|---|
| Amber trajectory | One or two events seen at this source location |
| Red trajectory | Three or more; the number beside the source is the count |
| First line | Events in the 5-minute window (counted by Loki, not by what the panel read), new events at the last refresh, locations animated and not drawn |
| Second line | Time of the last successful refresh, and the age of the newest events when the browser drew them |
| `Idle: …` | Refreshes succeed and nothing new was blocked in the last 20 s |
| `No successful refresh …` | The query is failing or the page cannot reach Grafana: the picture is not live |
| Strip `NOT LIVE: no answer from Loki` | The strip above the map got no answer from Loki |
| Empty map under that strip | The page was opened while Loki did not answer: the plugin runs no code until a query succeeds |

How it behaves: the dashboard refreshes every 5 s and the panel queries the last 5 minutes. An event is animated once:
results overlap, so the panel remembers entries by timestamp and line (Loki itself keeps only one of two identical
entries). "Blocked" here means pfSense's `block` or `reject`; `reject` was never observed here.
pfSense stamps whole seconds, so an entry up to 10 s older than the newest one seen still counts as new. A trajectory
stays 20 s after its last event. At most 60 source locations are drawn; events without a location are counted only.
The marker is an approximate point for Greater Montreal (dashboard constants `site_lon`, `site_lat`): never put the
real location there, the dashboard is in a public repository.

## Security Operations: overview and activity

Below the map, all on inbound events on the Internet side (`zone="wan"`):

- **Last hour, beside the hour before:** blocked events, blocked events per minute, observed source addresses, source
  countries; also allowed events (only rules that log are seen), the most targeted destination port (a link to
  Firewall Analytics for it) and, over 5 minutes, log lines received and lines not parsed.
- **Last 6 hours:** blocked and allowed events, events per minute by direction, by protocol, by rule (eight largest
  of each step), blocked TCP SYN events, and the same window 24 hours earlier.

**What it costs.** Grafana has one refresh interval per dashboard, so these queries run every 5 s with the live map.
Their windows are fixed at 5 min, 1 h or 6 h (the hour before and the day before included, nothing reads more than
6 h at once), whatever range the picker holds. At the volume seen on 2026-12-11 (about 21,000 events a day) 6 hours
are about 5,000 lines. Not measured. If it is too much, the first step is a longer refresh for the dashboard, which
the live map pays for with delay.

## Firewall Analytics

Filters: firewall, interface, zone (`wan`), direction (`in`), action (`blocked`: block or reject), protocol, source
country code and destination port. The last two are text: they are regular expressions on fields that are not stream
labels, and `.*` means any (an empty box matches only events without the field). Every filter applies to every panel.

- **Map:** one marker per approximate location, the 300 with the most events, sized by count. The basemap is the
  country outlines of the live map: no map tiles are requested from outside. The count beside it says how many events
  have a location; 0 beside events means no location data yet.
- **Sources:** countries, addresses, networks (AS), destination ports, protocols, and sources with 5 or more events to
  one port.
- **Recent events:** the newest 200 events, with column filters. Source and rule cells open Explore for that address
  or rule.

Without a GeoIP database the country count, the map, the country and network tables and the country column say there
is no data; everything else reads the same.

**Limit.** Loki refuses a metric query that answers more series than `max_query_series`, and a top-N by source
address counts every distinct address of the range before `topk` keeps the largest. Observed on real events
(2026-12-11): about 400 distinct sources an hour on the WAN, so Loki's default of 500 refused the source tables
beyond about an hour ("maximum number of series (500) reached"). The observability role sets the limit to 100,000
(`loki.yml.j2`), which covers the seven days kept at the observed rate (about 10,000 distinct sources a day). A range
with more than that shows the error in those panels: narrow the range or the filters.

## Live map files and load

The live map costs one log query (at most 500 lines) and two counts over 5 minutes every 5 s.

### Files

| Path | What it is |
|---|---|
| `services/observability/panels/security-map.js` | The panel's code; the source |
| `services/observability/panels/build.py` | Copies it into the dashboard (`--check`), and rebuilds the world outlines (`--world`) |
| `services/observability/panels/world-110m.geojson` | Natural Earth 1:110m countries (public domain), served by Grafana at `/public/homelab-geo/` |
| `services/observability/dashboards/Security/security-operations.json` | The dashboard |
| `ansible/roles/observability/defaults/main.yml` | The plugin's version and checksum |

The code runs in the viewer's browser with the viewer's Grafana session, so review a change to it as code. Edit the
`.js` file, run `build.py`, then `.venv/bin/python tests/security-map.py`.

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
6. Loki's load with Security Operations open (query rate and duration at a 5 s refresh).

### Deploying and checking the live map

`make observability-configure` (approval-gated, from the workstation) downloads the archive, verifies it and
recreates Grafana. None of this has run yet. Check after the first deployment, with real events:

1. Grafana's log shows the plugin registered, without a signature error.
2. Grafana serves `/public/homelab-geo/world-110m.geojson` (HTTP 200), and the map shows the outlines.
3. In Explore, the entries of the panel's query carry the structured metadata (`src_ip`, `src_lat`, `src_lon`,
   `src_country`) in the frame's `labels` field; the panel reads it from there.
4. The label values are the ones the query selects: `job="pfsense-filterlog"`, `zone="wan"`, `action="block"` or
   `"reject"`, `direction="in"`, `parse="ok"`.
5. pfSense's clock and time zone agree with the browser's: an event stamped in the wrong zone looks hours old or in the
   future, and is then not animated or shows a wrong delay.
6. The `event to screen` figure is plausible. It includes the wait for the next refresh (up to 5 s), not only the
   time through the pipeline.
7. The count line agrees with Explore over the same 5 minutes.
8. Trajectories keep running across refreshes and expire; with Loki stopped on a test instance, the open panel says it
   is not live, and a newly opened one shows the strip's `NOT LIVE`.
