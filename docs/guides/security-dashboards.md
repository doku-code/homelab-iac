---
title: Security dashboards
description: 'The Grafana folder Security: what the live map shows, how it stays honest, how its plugin and geometry are provisioned'
published: true
tags:
- guide
- current
editor: markdown
date: '2026-12-11T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Security dashboards

> **ID:** GUIDE-security-dashboards · **Type:** guide · **Status:** current · **Updated:** 2026-12-11 · **Source:** Homelab/homelab-iac · commit [7cf647b28b3a](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/7cf647b28b3a0f08fb68ce02ee6c35e1ea6d20c8/docs/guides/security-dashboards.md) · `docs/guides/security-dashboards.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/security-dashboards.md)

The Grafana folder **Security** shows what pfSense blocked. Its events come from Loki (`job="pfsense-filterlog"`,
the field contract of the pipeline that ships them). So far the folder holds the live map of the dashboard
**Security Operations** and the one-line status strip above it.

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

Load per open dashboard: one log query (at most 500 lines) and two counts over 5 minutes every 5 s. Panels added to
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
