---
title: Grafana Business Charts 7.3.0 on Grafana 13.3.1
description: 'Evaluation of the volkovlabs-echarts-panel plugin: maintainer, signature, advisories, code editor trust, map geometry; adopt with limits'
published: true
tags:
- library-reference
- current
- reference
- external
editor: markdown
date: '2026-12-11T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Grafana Business Charts 7.3.0 on Grafana 13.3.1

> **ID:** REF-grafana-business-charts-7-3-0-on-grafana-13-3-1 · **Type:** library-reference · **Status:** current · **Updated:** 2026-12-11 · **Source:** Homelab/homelab-iac · commit [419cf055126d](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/419cf055126dad44ecd77d435ee59737588351a8/docs/reference/external/grafana-business-charts-7-3-0-on-grafana-13-3-1.md) · `docs/reference/external/grafana-business-charts-7-3-0-on-grafana-13-3-1.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/grafana-business-charts-7-3-0-on-grafana-13-3-1.md)

## Purpose

Decide whether this panel plugin can draw the animated map of the dashboard Security Operations, and on what terms.

## Usage in this project

The one plugin panel of that dashboard, provisioned by the `observability` role; see the [guide](/docs/guides/security-dashboards).

**Recommendation: adopt with limits.**

Nothing in Grafana's security settings has to be weakened: the plugin is signed (`community` level, signed by
Grafana Labs), so no `allow_loading_unsigned_plugins`; the panel is not sanitised HTML, so no
`disable_sanitize_html`; no content security policy is configured here to relax. The limits:

1. **ECharts advisory.** The plugin bundles Apache ECharts 5.6.0, affected by
   [GHSA-fgmj-fm8m-jvvx](https://github.com/advisories/GHSA-fgmj-fm8m-jvvx) (medium, CVSS 6.1, fixed in ECharts
   6.1.0): the built-in tooltip of a `lines` series writes `data[i].name` into the page as HTML. Source fields such as
   the AS organisation name are written by outsiders. The panel code gives no data item a `name`, sets its own
   tooltip formatter and escapes every value it shows. `tests/security-map.py` checks both.
2. **Dashboard code is trusted code.** The code editor runs JavaScript from the dashboard with `new Function` in the
   viewer's browser, with the viewer's Grafana session. Keep the code in Git and the dashboard provisioned.
3. **No bundled map.** The plugin's `maps/world.json` is the `johan/world.geo.json` data set (172 of 179 shapes
   identical), whose own README says "Legal status of this dataset: dubious?". The panel registers its own geometry.
4. **No external map providers.** The Baidu, Gaode and Google options load scripts from those hosts; `map` stays
   `none`.
5. **Own staleness clock.** The panel runs its code only for `Done` or `Streaming` data and skips every other
   state without a message (open upstream issue, "Panel silently stops updating"). The panel code expires
   trajectories and shows the age of the last good refresh with its own timer. It never runs while a newly opened
   panel's query fails, so a stat panel of Grafana's own above the map says "NOT LIVE" then.

## Key APIs

| API | Notes |
|-----|-------|
| `options.getOption` | The body of `new Function('context', code)`; may return a promise |
| `context.panel.data`, `context.panel.chart` | The query result; the ECharts instance, kept across data updates |
| `context.echarts`, `context.grafana.replaceVariables` | `registerMap`/`getMap`; dashboard variables |
| `return {version: 2, notMerge, option}` | With `notMerge: false`, keys left out stay as they are; the plugin sets `{backgroundColor: 'transparent', ...option}` at every run |
| `return {..., unsubscribe}` | Called as the React effect's cleanup: before **every** next run (each data update), not only when the panel goes away; the live map does not use it |
| `chart.getZr()`, `context.echarts.graphic` | zrender instance and shape classes (`Group`, `Text`, `Circle`, `BezierCurve`, …); elements added with `zr.add` stay across `setOption` and `chart.clear()` (which is `setOption({series: []}, true)`) |
| `chart.convertToPixel({geoIndex: 0}, [lon, lat])` | Pixel position on the `geo` component; **throws** (`reading 'queryComponents'`) before any option is set, so code that runs before the plugin's `setOption` must catch it |

## Gotchas

Read at tag `v7.3.0` (commit `c370b92c5dba1a8dd6b1349d7af9557fbbdbd3c9`, the commit grafana.com lists for the archive).
`module.ts` registers `EchartsPanel` and a migration that rewrites `getOption` only below `pluginVersion` 6.0.0; the
editor mode defaults to `visual` there, so the dashboard sets `code`. `EchartsPanel.tsx` calls the code and honours
`{version: 2, notMerge}`; the shipped `module.js` does the same.

**Drawing animated elements outside ECharts' option** (read 2026-12-11 in ECharts 5.6.0 and zrender 5.6.1, the
versions the plugin bundles, and run under Node, below). The canvas painter repaints only the layers (`zlevel`) holding
an element marked dirty; the animation loop stops after 10 frames without a change and wakes on the next change
(`ZRender._flush`, `_sleepAfterStill`). `BezierCurve`'s `shape.percent` draws part of the curve; `animateTo(target,
{duration, easing, during, done})` animates `shape` and `style` keys; `stopAnimation()` ends it without calling
`done`. Every `setOption` runs ECharts' whole update, and `MapDraw` rebuilds a `geo` map's regions each time
(`regionsGroup.removeAll()`): an animation driven by `setOption`, or `graphic` elements added and removed per event,
redraws the map each time. The plugin calls `chart.resize()` on a size change without an event for the code: the live
map checks the size every second. The plugin disposes the chart and makes a new one when the renderer, map or theme
option changes, so state kept on the chart starts again then.

**The `graph` series for the topology views** (work package #425, read 2026-12-11 in the npm package `echarts@5.6.0`,
`lib/chart/graph/`): with `layout` `'none'` (or unset) `simpleLayoutHelper` places each node at its own `x`, `y`
(`node.setLayout([+model.get('x'), +model.get('y')])`), so identical data gives an identical picture; `'force'` and
`'circular'` compute positions instead. Defaults in `GraphSeries`: `roam: false`, `draggable: false`,
`edgeSymbol: ['none', 'none']`. `emphasis.focus: 'adjacency'` highlights a node's edges and neighbours
(`GraphView`); `categories` with a `legend` component filter nodes by category (`categoryFilter`). Containers
(subnet, host) are not a graph feature: they are drawn as shapes behind the nodes, positioned by the same code.
The same advisory rule applies: no data item gets a `name` that holds outside text, the tooltip is the code's own
formatter and escapes what it shows.

**Unverified until deployment** (nothing here was run): that Grafana 13.3.1 loads the plugin and accepts its
signature, that it serves the geometry under `/public/homelab-geo/`, that the ECharts running in the browser is the
bundled 5.6.0 (read from the archive's `module.js`, not observed), and everything drawn.


| Question | Finding (read 2026-12-11) |
|---|---|
| Newest compatible release | 7.3.0, 2026-11-03; `grafanaDependency >=12.3.0`, built against `@grafana/*` 13.0.2 \[verified: grafana.com plugin API, package.json\] |
| Maintainer | Grafana Labs, since the Volkov Labs repository was archived (last push 2025-09-22). Its README: pull requests reviewed "on a best-effort basis", a new maintainer is wanted \[verified: README\] |
| Cadence of the Grafana fork | 7.2.0 (2025-10), 7.2.2 (2025-10), 7.2.4 (2026-03), 7.2.5 (2026-05), 7.3.0 (2026-11) \[verified: grafana.com\] |
| Signature | `community`, `signedByOrg: grafana`, manifest 2.0.0 \[verified: `MANIFEST.txt` of the archive\] |
| Archive | `https://grafana.com/api/plugins/volkovlabs-echarts-panel/versions/7.3.0/download`, SHA-256 `b3255abba531d1c9878354dc59e393edd337019b4305c123a5ed42b4b10ce921`, equal to the catalog's \[observed: project\] |
| Advisories | None published on `grafana/business-charts`; the bundled ECharts one above \[verified: GitHub advisory API\] |
| Grafana 13.3.1 | Declared compatible. **Not loaded or rendered in a running Grafana** \[unverified\] |

### Who can run code in whose browser here

Grafana accounts come from Authentik with `role_attribute_strict`: only `homelab-admins` get in, as Grafana
administrators; local sign-up is off, anonymous access is not enabled, and the local administrator remains
(`ansible/roles/observability/templates/grafana.ini.j2`). So whoever can edit a dashboard is already an
administrator. The file provider does not allow saving a provisioned dashboard from the UI. The consequence: a
change to the panel's code is a change to what runs with an administrator's session, so it is reviewed like code.
Giving anyone else a Grafana editor role would need this decision revisited.

### World geometry

[Natural Earth](https://www.naturalearthdata.com/) `ne_110m_admin_0_countries` at tag `v5.1.2`
(public domain: [LICENSE.md](https://github.com/nvkelso/natural-earth-vector/blob/v5.1.2/LICENSE.md)), reduced to
the outlines with two decimals by `services/observability/panels/build.py` and committed. Grafana serves it from its
own static directory; the panel fetches it from the same origin and calls `echarts.registerMap`. No outside host is
contacted when the dashboard is viewed.

### Without the plugin

The native Geomap panel can show source markers sized by count, and a route or line layer between points, on a base
map that must then be self-hosted (a GeoJSON layer; the default tile layers are outside hosts). It has no animated
trails and no pulse, which is what the operator asked for.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-11 | grafana.com plugin and versions API; GitHub repository, release, advisory and issue APIs | As in the table above |
| 2026-12-11 | Downloaded the 7.3.0 archive, compared SHA-256, read `plugin.json`, `MANIFEST.txt`, `module.js`, `maps/world.json` | Checksum matches; ECharts 5.6.0 from `package.json` of the repository at the same version |
| 2026-12-11 | Read `EchartsPanel.tsx`, `module.ts`, `migration.ts` and `code-parameter-builder.ts` at tag `v7.3.0`; searched the archive's `module.js` | Chart instance kept across data updates; `{version: 2, notMerge}` honoured, `notMerge` true by default; states other than Done and Streaming skipped; ECharts `5.6.0` in the bundle |
| 2026-12-11 | Read `EchartsPanel.tsx` at `v7.3.0` again (#417): resize, re-initialisation, `unsubscribe` | As in Key APIs: `chart.resize()` on size change, cleanup before every run |
| 2026-12-11 | npm packages `echarts@5.6.0` and `zrender@5.6.1`: read `Painter.ts`, `zrender.ts`, `BezierCurve.ts`, `Element.ts`, `MapDraw.js`, `echarts.js`; ran the live map's code (#417) on ECharts 5.6.0 under Node (SVG renderer, server-side, real timers) | Arc on `zlevel` 10 travelled (`percent` 0.46 at 550 ms), impact and fade, removed after about 2 s; 0 frames rendered in 1.5 s without events; after `chart.resize` the arc in flight followed the map; the code stopped after `dispose`; `convertToPixel` on a chart without an option threw a `TypeError` (checked again after #417's review, with the code as revised). In a browser: not run |
