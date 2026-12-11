// Security Operations, the live map: the code of the Business Charts panel (volkovlabs-echarts-panel).
//
// This file is the source. `services/observability/panels/build.py` copies it verbatim into the panel's
// `options.getOption` of services/observability/dashboards/Security/security-operations.json; edit here, never there.
// The plugin (7.3.0) runs it as the body of `new Function('context', code)` only for data in the state Done or
// Streaming, so never while the query fails: the dashboard's status strip says "not live" then. It reads only
// the log field contract of the pipeline (stream labels and structured metadata of job="pfsense-filterlog").
//
// Nothing is drawn that was not observed. A trajectory stands for one source location and the events seen there.
// No data item has a `name`, and the tooltip has its own escaping formatter: the bundled ECharts 5.6.0 writes a
// lines series' item name into the page unescaped (GHSA-fgmj-fm8m-jvvx), and AS names are written by outsiders.

const CONFIG = {
  ttlMs: 20000, // how long a trajectory stays after the last event seen at its source
  lateMs: 10000, // pfSense stamps whole seconds: an entry this much older than the newest seen still counts as new
  maxTrails: 60, // source locations animated at once; the others are counted, not drawn
  maxLines: 500, // the line limit of query A: that many entries means the result was cut
  staleMs: 20000, // no successful refresh for this long: the panel says so
  burst: 3, // events at one source from which it is red instead of amber
  mapName: 'homelab-world',
  mapUrl: '/public/homelab-geo/world-110m.geojson', // served by Grafana itself
  site: [-73.6, 45.5], // used if the dashboard constants are missing: an approximate point for Greater Montreal
};
const COLOR = { amber: '#ffb020', red: '#ff4d4f', site: '#5ad8ff', text: '#d8d9da', muted: '#8e939c' };

const chart = context.panel.chart;
const echarts = context.echarts;
const data = context.panel.data;

const read = (field, i) => (field.values.get ? field.values.get(i) : field.values[i]);

// One event per log entry of query A.
function parseEvents(series) {
  const events = [];
  for (const frame of series.filter((s) => s.refId === 'A')) {
    const byName = (...names) => frame.fields.find((f) => names.includes(f.name));
    const time = byName('Time', 'timestamp') || frame.fields.find((f) => f.type === 'time');
    const labels = byName('labels');
    const line = byName('Line', 'body');
    const tsNs = byName('tsNs');
    if (!time || !labels || !line) continue;
    for (let i = 0; i < frame.length; i++) {
      const meta = read(labels, i) || {};
      const lat = parseFloat(meta.src_lat);
      const lon = parseFloat(meta.src_lon);
      events.push({
        ts: Number(read(time, i)),
        // Identity: the entry's own timestamp and its line.
        id: `${tsNs ? read(tsNs, i) : read(time, i)}|${read(line, i)}`,
        coord: Math.abs(lat) <= 90 && Math.abs(lon) <= 180 ? [lon, lat] : null,
        country: meta.src_country || '',
        city: meta.src_city || '',
        asOrg: meta.src_as_org || '',
      });
    }
  }
  return events;
}

// The events of this result that were not seen before: a result window overlaps the one before it. Loki keeps one of
// two identical entries (same timestamp, same line), so an id stands for one event.
function unseen(state, events, now) {
  const floor = state.newest === null ? now - CONFIG.ttlMs : state.newest - CONFIG.lateMs;
  const fresh = [];
  for (const event of events) {
    if (!state.seen.has(event.id) && event.ts >= floor) fresh.push(event);
    state.seen.set(event.id, event.ts);
  }
  for (const event of events) state.newest = state.newest === null ? event.ts : Math.max(state.newest, event.ts);
  // Entries older than the floor can never be new again: forgetting them keeps the memory bounded.
  for (const [id, ts] of state.seen) {
    if (ts < state.newest - CONFIG.lateMs) state.seen.delete(id);
  }
  return fresh;
}

// Events aggregated per source location.
function addTrails(state, fresh, now) {
  for (const event of fresh) {
    if (!event.coord) continue;
    const key = event.coord.map((v) => v.toFixed(1)).join(',');
    const trail = state.trails.get(key) || { coord: event.coord, count: 0 };
    Object.assign(trail, { country: event.country, city: event.city, asOrg: event.asOrg, lastAt: now });
    trail.count += 1;
    state.trails.set(key, trail);
  }
}

function expireTrails(state, now) {
  for (const [key, trail] of state.trails) {
    if (now - trail.lastAt >= CONFIG.ttlMs) state.trails.delete(key);
  }
}

const drawn = (state) =>
  [...state.trails].sort((a, b) => b[1].lastAt - a[1].lastAt || b[1].count - a[1].count).slice(0, CONFIG.maxTrails);

function siteCoord() {
  const value = (name, fallback) => {
    const number = parseFloat(context.grafana.replaceVariables('${' + name + '}'));
    return Number.isFinite(number) ? number : fallback;
  };
  return [value('site_lon', CONFIG.site[0]), value('site_lat', CONFIG.site[1])];
}

const escapeHtml = (text) =>
  String(text).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

function tooltip(state, params) {
  if (params.seriesId === 'site') return 'Site (approximate)';
  const trail = state.trails.get(params.data && params.data.id);
  if (!trail) return '';
  const place = [trail.city, trail.country].filter(Boolean).join(', ') || 'Unknown place';
  return [place, trail.asOrg, `${trail.count} blocked event(s)`].filter(Boolean).map(escapeHtml).join('<br>');
}

function statusOption(state, now) {
  const age = Math.round((now - state.refreshedAt) / 1000);
  const stale = now - state.refreshedAt > CONFIG.staleMs;
  const hidden = Math.max(0, state.trails.size - CONFIG.maxTrails);
  const facts = [
    `Window ${state.windowMinutes} min: ${state.total} blocked inbound events`,
    `new at last refresh: ${state.freshCount}`,
    `sources animated: ${state.trails.size - hidden}` + (hidden ? ` (+${hidden} not drawn)` : ''),
  ];
  if (state.unlocated) facts.push(`without location, last refresh: ${state.unlocated}`);
  if (state.truncated) facts.push('result truncated: newest entries only');
  const health = [
    `last successful refresh ${new Date(state.refreshedAt).toLocaleTimeString()} (${age} s ago)`,
    `event to screen: ${state.latencyMs === null ? 'not observed yet' : `~${(state.latencyMs / 1000).toFixed(0)} s`}`,
  ];
  let idle = '';
  if (stale) idle = `No successful refresh for ${age} s: this is not live`;
  else if (!state.trails.size) idle = `Idle: no new blocked inbound events in the last ${CONFIG.ttlMs / 1000} s`;
  return {
    title: {
      text: facts.join('  ·  '),
      subtext: health.join('  ·  '),
      left: 12,
      top: 8,
      textStyle: { color: COLOR.text, fontSize: 13, fontWeight: 'normal' },
      subtextStyle: { color: stale ? COLOR.red : COLOR.muted, fontSize: 12 },
    },
    graphic: [
      { id: 'idle', type: 'text', left: 'center', top: 'middle', silent: true, style: { text: idle, fill: stale ? COLOR.red : COLOR.muted, font: '14px sans-serif' } },
      { id: 'caption', type: 'text', left: 12, bottom: 8, silent: true, style: { text: 'Paths are illustrative; locations are approximate (GeoIP).', fill: COLOR.muted, font: '11px sans-serif' } },
    ],
  };
}

// The series, only when what is drawn changed: setting them again would restart the running animations.
function seriesOption(state) {
  const site = siteCoord();
  const trails = drawn(state);
  const signature = JSON.stringify([site, trails.map(([key, trail]) => [key, trail.count])]);
  if (signature === state.signature) return {};
  state.signature = signature;
  const color = (trail) => (trail.count >= CONFIG.burst ? COLOR.red : COLOR.amber);
  return {
    series: [
      {
        id: 'trails',
        type: 'lines',
        coordinateSystem: 'geo',
        zlevel: 2,
        effect: { show: true, period: 3, trailLength: 0.5, symbol: 'circle', symbolSize: 4 },
        lineStyle: { curveness: 0.25, width: 1, opacity: 0.35 },
        data: trails.map(([key, trail]) => ({ id: key, coords: [trail.coord, site], lineStyle: { color: color(trail) } })),
      },
      {
        id: 'sources',
        type: 'scatter',
        coordinateSystem: 'geo',
        zlevel: 3,
        symbolSize: 6,
        data: trails.map(([key, trail]) => ({
          id: key,
          value: [...trail.coord, trail.count],
          itemStyle: { color: color(trail), shadowBlur: 10, shadowColor: color(trail) },
          label: { show: trail.count > 1, position: 'right', color: COLOR.text, formatter: String(trail.count) },
        })),
      },
      {
        id: 'site',
        type: 'effectScatter',
        coordinateSystem: 'geo',
        zlevel: 3,
        symbolSize: 10,
        rippleEffect: { brushType: 'stroke', scale: 4, period: 3 },
        itemStyle: { color: COLOR.site, shadowBlur: 14, shadowColor: COLOR.site },
        data: [{ value: site }],
      },
    ],
  };
}

function baseOption(state) {
  return {
    backgroundColor: '#141619',
    tooltip: { trigger: 'item', confine: true, formatter: (params) => tooltip(state, params) },
    geo: {
      map: CONFIG.mapName,
      roam: false,
      silent: true,
      top: 52,
      bottom: 28,
      itemStyle: { areaColor: '#1f2329', borderColor: '#3a3f47', borderWidth: 0.5 },
    },
  };
}

// One state per chart instance, which the plugin keeps from one refresh to the next.
let state = chart.secopsState;
if (!state) {
  state = chart.secopsState = { seen: new Map(), trails: new Map(), newest: null, signature: null, latencyMs: null, refreshedAt: null, result: null };
}

async function run() {
  if (!echarts.getMap(CONFIG.mapName)) {
    const response = await fetch(CONFIG.mapUrl);
    if (!response.ok) throw new Error(`World geometry: ${CONFIG.mapUrl} answered ${response.status}`);
    echarts.registerMap(CONFIG.mapName, await response.json());
  }
  const now = Date.now();
  // The plugin also runs this code on the data it already had (a new data object for the same result): only another
  // query result is a refresh.
  const result = [data.request && data.request.requestId, data.timeRange.from.valueOf(), data.timeRange.to.valueOf()].join('|');
  if (result !== state.result) {
    state.result = result;
    ingest(now);
  }

  // Expiry and the age of the last refresh do not wait for data: the plugin runs this code only when a query succeeds.
  if (!state.timer) {
    state.timer = setInterval(() => {
      if (chart.isDisposed()) {
        clearInterval(state.timer);
        return;
      }
      const at = Date.now();
      expireTrails(state, at);
      chart.setOption({ ...statusOption(state, at), ...seriesOption(state) });
    }, 1000);
  }

  return { version: 2, notMerge: false, option: { ...baseOption(state), ...statusOption(state, now), ...seriesOption(state) } };
}

function ingest(now) {
  const events = parseEvents(data.series);
  const first = state.newest === null;
  const fresh = unseen(state, events, now);
  expireTrails(state, now);
  addTrails(state, fresh, now);

  // Query B counts every event of the window, whatever query A's line limit returned.
  const counted = data.series.filter((s) => s.refId === 'B').flatMap((s) => s.fields.filter((f) => f.type === 'number'));
  state.total = counted.reduce((sum, field) => sum + Number(read(field, field.values.length - 1) || 0), 0);
  state.truncated = events.length >= CONFIG.maxLines;
  state.windowMinutes = Math.round((data.timeRange.to.valueOf() - data.timeRange.from.valueOf()) / 60000);
  state.freshCount = fresh.length;
  state.unlocated = fresh.filter((event) => !event.coord).length;
  state.refreshedAt = now;
  // Age of the newly seen events when this browser drew them. The first result holds old events: not counted.
  if (!first && fresh.length) {
    const ages = fresh.map((event) => now - event.ts).sort((a, b) => a - b);
    state.latencyMs = Math.max(0, ages[Math.floor(ages.length / 2)]);
  }
}

return run();
