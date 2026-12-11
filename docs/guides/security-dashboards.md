---
id: GUIDE-security-dashboards
title: Security dashboards
summary: "The Grafana folder Security: what the live map shows, how it stays honest, how its plugin and geometry are provisioned"
type: guide
status: current
importance: 3
created: 2026-12-11
updated: 2026-12-11
tags: [guide]
related: []
---

# Security dashboards

The Grafana folder **Security** shows what pfSense blocked. Its events come from Loki (`job="pfsense-filterlog"`,
the field contract of the pipeline that ships them). So far the folder holds one panel, the live map of the dashboard
**Security Operations**.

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

How it behaves: the dashboard refreshes every 5 s and the panel queries the last 5 minutes. An event is animated once:
results overlap, so the panel remembers entries by timestamp and line, and counts two identical entries as two.
pfSense stamps whole seconds, so an entry up to 10 s older than the newest one seen still counts as new. A trajectory
stays 20 s after its last event. At most 60 source locations are drawn; events without a location are counted only.
The marker is an approximate point for Greater Montreal (dashboard constants `site_lon`, `site_lat`): never put the
real location there, the dashboard is in a public repository.

Load per open dashboard: one log query (at most 500 lines) and one count over 5 minutes every 5 s. Panels added to
this dashboard refresh at the same rate, so heavy analysis belongs on another dashboard.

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

### Deploying and checking

`make observability-configure` (approval-gated, from the workstation) downloads the archive, verifies it and
recreates Grafana. None of this has run yet. After the first deployment, and with real events:

1. Grafana's log shows the plugin registered, without a signature error, and the map's outlines load.
2. The entries' labels carry `src_lat` and `src_lon`, and the count line agrees with Explore over the same 5 minutes.
3. Trajectories keep running across refreshes, expire, and the stale message appears when Loki is stopped on a test
   instance or the browser is offline.
4. The `event to screen` figure is plausible (it compares pfSense's clock with the browser's).
