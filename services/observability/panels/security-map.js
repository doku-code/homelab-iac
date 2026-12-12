// Security Operations, the live map: the code of the Business Charts panel (volkovlabs-echarts-panel).
//
// This file is the source. `services/observability/panels/build.py` copies it verbatim into the panel's
// `options.getOption` of services/observability/dashboards/Security/security-operations.json; edit here, never there.
// The plugin (7.3.0) runs it as the body of `new Function('context', code)` at each query result in the state Done or
// Streaming, never while the query fails. It reads only the log field contract of the pipeline (stream labels and
// structured metadata of job="pfsense-filterlog").
//
// How it draws (work package #417). The dashboard refreshes every CONFIG.refreshMs and the query returns the blocked
// events of the last 30 s. Each event not seen before is replayed at its own time plus the age its answer arrived with
// (the screen's clock offset and the pipeline's delay, measured from the data), one refresh interval and a margin
// (`replayMs`): the map runs that much behind the firewall, whatever this screen's clock says, and arcs come steadily,
// not in a burst at each refresh. Each event is one arc: it leaves the source, travels for about a second, ends in a short impact at the site,
// fades and is removed. The arcs are zrender elements on their own canvas layer (CONFIG.zlevel), animated by zrender's
// own loop, which sleeps when nothing moves; ECharts' option (the map, the site) is the same at every refresh, so a
// refresh never touches the arcs. Nothing is drawn that was not read from Loki.
//
// No data item has a `name` and the built-in tooltip is off: the bundled ECharts 5.6.0 writes a lines series' item
// name into the page unescaped (GHSA-fgmj-fm8m-jvvx). The status texts are drawn on the canvas, never as HTML.

const CONFIG = {
  refreshMs: 10000, // the dashboard's refresh (tests/security-map.py checks that they agree)
  slackMs: 2000, // added to the replay delay: pfSense's whole-second stamps
  maxLateMs: 10000, // an event whose moment passed longer ago than this is not drawn (hidden tab, late answer)
  spreadMs: 1500, // what is past its moment (page opened, tab shown again) is drawn over this, in order, not at once
  forgetMs: 120000, // entries this much older than the oldest of the current answer are forgotten (window: 30 s)
  stepMs: 30000, // an answer's age this far from the recent ones: a clock changed, the measure starts again
  clockBand: [-1000, 15000], // ages outside this band: the status says the screen's clock is off
  waitMs: 100, // the map not drawn yet (first answer): look again after this
  mergeMs: 1000, // the same source, port and protocol in the same second: one arc
  maxInFlight: 150, // arcs on screen at once: the oldest is removed for a new one
  maxQueue: 1000, // events waiting for their moment
  travelMs: 1000, // from the source to the site
  impactMs: 500, // the ring at the site
  fadeMs: 700, // the arc fading after the impact
  countMs: 300000, // what the status line counts: the last 5 minutes
  burst: 3, // arcs from one location within countMs from which it is red instead of amber
  maxLines: 300, // the line limit of the query: that many entries means the answer was cut
  staleMs: 30000, // no successful refresh for this long: the panel says it is not live
  idleMs: 60000, // no arc for this long: the panel says it is idle
  zlevel: 10, // the arcs' own canvas layer: drawing them never repaints the map
  mapTop: 60, // room above the map for the status lines
  mapBottom: 26, // and below it for the caption
  mapFit: 0.98, // the world takes this much of the room it is fitted into: its outline is not cut at the edge
  aspectScale: 0.75, // ECharts' geo scales the map's height by this (its default for longitude and latitude)
  worldAspect: 1.94, // the world's width over its height as ECharts lays it out, if the geometry cannot be read
  mapName: 'homelab-world',
  mapUrl: '/public/homelab-geo/world-110m.geojson', // served by Grafana itself
  site: [-73.6, 45.5], // used if the dashboard constants are missing: an approximate point for Greater Montreal
};
const COLOR = { amber: '#ffb020', red: '#ff4d4f', site: '#5ad8ff', text: '#d8d9da', muted: '#8e939c' };
const FONT = 'sans-serif';

const chart = context.panel.chart;
const echarts = context.echarts;
const data = context.panel.data;
const G = echarts.graphic;

// The code's own text identifies its version: a state made by other code (the dashboard edited) is not reused. Where
// the function cannot read itself (strict mode forbids `arguments.callee`), every version has the same stamp and only
// a stopped state is replaced: the map must never fail for this.
const STAMP = (() => {
  let text;
  try {
    text = String(arguments.callee);
  } catch (error) {
    return 'unknown';
  }
  let hash = 0;
  for (let i = 0; i < text.length; i++) hash = (hash * 31 + text.charCodeAt(i)) | 0;
  return `${text.length}:${hash}`;
})();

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
        // Identity: the entry's own timestamp and its line. Loki keeps one of two identical entries.
        id: `${tsNs ? read(tsNs, i) : read(time, i)}|${read(line, i)}`,
        coord: Math.abs(lat) <= 90 && Math.abs(lon) <= 180 ? [lon, lat] : null,
        source: meta.src_ip || '',
        port: meta.dst_port || '',
        protocol: meta.protocol || '',
      });
    }
  }
  return events;
}

// The events of this answer that were not seen before: each answer's window overlaps the one before it. What is
// remembered is pruned against this answer (its oldest entry), never against an all-time maximum: a clock that steps
// back does not make an entry forgotten as soon as it is seen.
function unseen(state, events) {
  const fresh = [];
  let oldest = Infinity;
  for (const event of events) {
    if (!Number.isFinite(event.ts)) continue;
    oldest = Math.min(oldest, event.ts);
    if (state.seen.has(event.id)) continue;
    state.seen.set(event.id, event.ts);
    fresh.push(event);
  }
  if (oldest === Infinity) return fresh;
  const floor = oldest - CONFIG.forgetMs;
  for (const [id, ts] of state.seen) {
    if (ts < floor) state.seen.delete(id);
  }
  for (const [key, item] of state.merge) {
    if (item.ts < floor) state.merge.delete(key);
  }
  return fresh;
}

const median = (values) => [...values].sort((a, b) => a - b)[Math.floor(values.length / 2)];

// The age of the newest new event of an answer, on this screen's clock: the clock's offset from the firewall's plus
// the pipeline's delay. Answers without new events say nothing about it. A jump (a clock was set) starts the measure
// again instead of waiting for the median to follow.
function observe(state, fresh, now) {
  if (!fresh.length) return;
  const age = now - Math.max(...fresh.map((event) => event.ts));
  if (state.ages.length && Math.abs(age - median(state.ages)) > CONFIG.stepMs) state.ages = [];
  state.ages.push(age);
  if (state.ages.length > 10) state.ages.shift();
}

// The refresh interval as observed: one missed refresh does not move it.
const intervalMs = (state) => Math.max(CONFIG.refreshMs, state.gaps.length ? Math.min(median(state.gaps), 60000) : 0);
// How far after its own time an event is drawn, on this screen's clock.
const replayMs = (state) => (state.ages.length ? median(state.ages) : 0) + intervalMs(state) + CONFIG.slackMs;
// The screen's clock against the firewall's, when the data shows it: the smallest recent age outside what a correct
// clock gives. It contains the pipeline's delay, so an age that is too large may also be a late pipeline.
function clockOffset(state) {
  if (!state.ages.length) return 0;
  const smallest = Math.min(...state.ages);
  return smallest < CONFIG.clockBand[0] || smallest > CONFIG.clockBand[1] ? smallest : 0;
}

function count(state, kind, at) {
  state.counts[kind].push(at);
}

// Each new event gets its moment: its time plus the replay delay. pfSense stamps whole seconds, so the events of one
// second are spread evenly over it, in the order Loki gave them.
function schedule(state, fresh, now, first) {
  const delay = replayMs(state);
  const items = [];
  for (const event of [...fresh].sort((a, b) => a.ts - b.ts)) {
    if (!event.coord) {
      count(state, 'unlocated', now);
      continue;
    }
    // pfSense stamps whole seconds: within a second is within the same second.
    const key = `${event.source}|${event.port}|${event.protocol}|${Math.floor(event.ts / CONFIG.mergeMs)}`;
    const prior = event.source ? state.merge.get(key) : null;
    if (prior) {
      prior.weight += 1;
      count(state, 'merged', now);
      continue;
    }
    const item = { ...event, weight: 1, due: 0 };
    if (event.source) state.merge.set(key, item);
    items.push(item);
  }
  const perSecond = new Map();
  for (const item of items) perSecond.set(item.ts, (perSecond.get(item.ts) || 0) + 1);
  const placed = new Map();
  for (const item of items) {
    const n = perSecond.get(item.ts);
    const k = placed.get(item.ts) || 0;
    placed.set(item.ts, k + 1);
    item.due = item.ts + delay + (item.ts % 1000 === 0 ? Math.floor((k * 1000) / n) : 0);
    // The first answer holds what happened before the page was opened: what is past its moment is history, not news.
    if (now - item.due > CONFIG.maxLateMs) {
      if (!first) count(state, 'late', now);
      continue;
    }
    let at = state.queue.length;
    while (at > 0 && state.queue[at - 1].due > item.due) at--;
    state.queue.splice(at, 0, item);
  }
  while (state.queue.length > CONFIG.maxQueue) {
    state.queue.shift();
    count(state, 'cap', now);
  }
  spread(state, now);
}

// What is already past its moment (the first answer, a tab shown again) is drawn over the next spreadMs, in its
// order, not all in the same frame.
function spread(state, now) {
  const late = state.queue.filter((item) => item.due < now);
  if (late.length < 2) return;
  late.forEach((item, k) => {
    item.due = now + Math.floor((k * CONFIG.spreadMs) / late.length);
  });
  state.queue.sort((a, b) => a.due - b.due);
}

function siteCoord() {
  const value = (variable, fallback) => {
    const number = parseFloat(context.grafana.replaceVariables('${' + variable + '}'));
    return Number.isFinite(number) ? number : fallback;
  };
  return [value('site_lon', CONFIG.site[0]), value('site_lat', CONFIG.site[1])];
}

// ---- Drawing: zrender elements on their own layer ----

// Before the plugin has set the option, ECharts 5.6.0's convertToPixel throws (no model yet): no map, no position.
const pixel = (coord) => {
  let point;
  try {
    point = chart.convertToPixel({ geoIndex: 0 }, coord);
  } catch (error) {
    return null;
  }
  return point && Number.isFinite(point[0]) && Number.isFinite(point[1]) ? point : null;
};

// The curve from the source to the site bends upwards on screen, by a quarter of its length. Called at launch and
// again when the panel's size changed, so arcs in flight follow the map.
function project(arc) {
  const from = pixel(arc.item.coord);
  const to = pixel(arc.site);
  if (!from || !to) return false;
  const [x1, y1] = from;
  const [x2, y2] = to;
  const dx = x2 - x1;
  const dy = y2 - y1;
  const length = Math.hypot(dx, dy) || 1;
  let [nx, ny] = [-dy / length, dx / length];
  if (ny > 0) [nx, ny] = [-nx, -ny];
  const bend = length * 0.25;
  arc.curve.setShape({ x1, y1, x2, y2, cpx1: (x1 + x2) / 2 + nx * bend, cpy1: (y1 + y2) / 2 + ny * bend });
  arc.ring.setShape({ cx: x2, cy: y2 });
  moveHead(arc);
  return true;
}

// The head of the arc, on the quadratic curve at the share already drawn.
function moveHead(arc) {
  if (!arc.head) return;
  const { x1, y1, x2, y2, cpx1, cpy1, percent } = arc.curve.shape;
  const u = 1 - percent;
  const t = percent;
  arc.head.setShape({ cx: u * u * x1 + 2 * u * t * cpx1 + t * t * x2, cy: u * u * y1 + 2 * u * t * cpy1 + t * t * y2 });
}

function removeArc(state, arc) {
  if (arc.removed) return;
  arc.removed = true;
  for (const el of [arc.curve, arc.head, arc.ring]) {
    if (!el) continue;
    el.stopAnimation();
    state.layer.remove(el);
  }
  const at = state.inFlight.indexOf(arc);
  if (at >= 0) state.inFlight.splice(at, 1);
}

function launch(state, item, now) {
  if (state.inFlight.length >= CONFIG.maxInFlight) {
    removeArc(state, state.inFlight[0]);
    count(state, 'cap', now);
  }
  const place = item.coord.map((v) => v.toFixed(1)).join(',');
  const times = (state.places.get(place) || []).filter((t) => now - t < CONFIG.countMs);
  times.push(now);
  state.places.set(place, times);
  const color = times.length >= CONFIG.burst ? COLOR.red : COLOR.amber;
  const common = { silent: true, zlevel: CONFIG.zlevel };
  const arc = {
    item,
    site: state.site,
    curve: new G.BezierCurve({
      ...common,
      shape: { x1: 0, y1: 0, x2: 0, y2: 0, cpx1: 0, cpy1: 0, percent: 0 },
      style: { stroke: color, fill: null, lineWidth: 1.2 + Math.min(item.weight - 1, 3) * 0.6, opacity: 0.85 },
    }),
    head: new G.Circle({ ...common, shape: { cx: 0, cy: 0, r: 2.5 }, style: { fill: color, opacity: 1 } }),
    ring: new G.Circle({ ...common, shape: { cx: 0, cy: 0, r: 2 }, style: { stroke: color, fill: null, lineWidth: 1.5, opacity: 0 } }),
    removed: false,
  };
  if (!project(arc)) {
    count(state, 'unlocated', now);
    return;
  }
  for (const el of [arc.curve, arc.head, arc.ring]) state.layer.add(el);
  state.inFlight.push(arc);
  count(state, 'drawn', now);
  state.lastDrawnAt = now;
  arc.curve.animateTo({ shape: { percent: 1 } }, {
    duration: CONFIG.travelMs,
    easing: 'cubicInOut',
    during: () => moveHead(arc),
    done: () => impact(state, arc),
  });
}

function impact(state, arc) {
  if (arc.removed) return;
  arc.head.stopAnimation();
  state.layer.remove(arc.head);
  arc.head = null;
  arc.ring.setStyle({ opacity: 0.9 });
  arc.ring.animateTo({ shape: { r: 14 }, style: { opacity: 0 } }, { duration: CONFIG.impactMs, easing: 'cubicOut' });
  arc.curve.animateTo({ style: { opacity: 0 } }, {
    duration: CONFIG.fadeMs,
    easing: 'linear',
    done: () => removeArc(state, arc),
  });
}

// ---- The clock: arcs at their moment, the status line ----

const hidden = () => typeof document !== 'undefined' && document.hidden === true;
const gone = () => chart.isDisposed() || (chart.getDom && chart.getDom() && chart.getDom().isConnected === false);

function stop(state) {
  clearTimeout(state.timer);
  clearInterval(state.clock);
  state.timer = state.clock = null;
  if (state.onVisible) document.removeEventListener('visibilitychange', state.onVisible);
  state.stopped = true;
}

function arm(state, delay) {
  clearTimeout(state.timer);
  state.timer = setTimeout(() => pump(state), Math.max(0, delay));
}

// Launches what is due. A hidden tab launches nothing; when it is shown again, what is past its moment by more than
// maxLateMs is dropped (counted as late), so no backlog is replayed at once.
function pump(state) {
  state.timer = null;
  if (state.stopped) return;
  if (gone()) return stop(state);
  if (hidden()) return;
  // The first answer arrives before the plugin has set the map: nothing can be placed until the map answers.
  if (!pixel(state.site)) return arm(state, CONFIG.waitMs);
  const now = Date.now();
  while (state.queue.length && state.queue[0].due <= now) {
    const item = state.queue.shift();
    if (now - item.due > CONFIG.maxLateMs) count(state, 'late', now);
    else launch(state, item, now);
  }
  if (state.queue.length) arm(state, state.queue[0].due - now);
  status(state, now);
}

// Every second: a resize re-projects the arcs in flight, and the status follows the clock (stale, idle, counts).
function tick(state) {
  if (gone()) return stop(state);
  const now = Date.now();
  for (const [place, times] of state.places) {
    if (now - times[times.length - 1] >= CONFIG.countMs) state.places.delete(place);
  }
  const size = [chart.getWidth(), chart.getHeight()];
  if (!state.size || size[0] !== state.size[0] || size[1] !== state.size[1]) {
    state.size = size;
    // The plugin sets the option again only with the next answer: the map is laid out for the new size now.
    chart.setOption({ geo: geoLayout(size[0], size[1], state.aspect) });
    for (const arc of [...state.inFlight]) if (!project(arc)) removeArc(state, arc);
    state.center.attr({ x: size[0] / 2, y: size[1] / 2 });
  }
  status(state, now);
}

function statusTexts(state, now) {
  for (const kind of Object.keys(state.counts)) {
    const list = state.counts[kind];
    while (list.length && now - list[0] >= CONFIG.countMs) list.shift();
  }
  const c = (kind) => state.counts[kind].length;
  const notDrawn = [
    [c('unlocated'), 'without location'],
    [c('late'), 'late or tab hidden'],
    [c('cap'), 'over the cap'],
  ].filter(([n]) => n).map(([n, why]) => `${n} ${why}`);
  const offset = clockOffset(state);
  const lines = [
    `Blocked inbound attempts, replayed ~${Math.round((replayMs(state) - offset) / 1000)} s behind the firewall` +
      `  ·  last refresh ${new Date(state.refreshedAt).toLocaleTimeString()}`,
    `Last 5 min: ${c('drawn')} arcs  ·  ${c('merged')} merged (same source and port within 1 s)  ·  not drawn: ` +
      (notDrawn.length ? notDrawn.join(', ') : 'none') +
      (state.truncated ? `  ·  answer cut at ${CONFIG.maxLines} lines` : ''),
  ];
  if (offset < 0) lines.push(`This screen's clock is about ${Math.round(-offset / 1000)} s behind the firewall's: the replay allows for it`);
  if (offset > 0) {
    lines.push(`Events arrive about ${Math.round(offset / 1000)} s old by this screen's clock: its clock is ahead or the pipeline is late; the replay allows for it`);
  }
  const age = now - state.refreshedAt;
  let center = '';
  let alarm = false;
  if (age > CONFIG.staleMs) {
    center = `No successful refresh for ${Math.round(age / 1000)} s: this is not live`;
    alarm = true;
  } else if (!state.inFlight.length && !state.queue.length && (state.lastDrawnAt === null || now - state.lastDrawnAt > CONFIG.idleMs)) {
    center = `Idle: the answers of the last ${CONFIG.idleMs / 1000} s held no new event with a location`;
  }
  return { status: lines.join('\n'), center, alarm };
}

// A text is set only when what it says changed: an unchanged text repaints nothing.
function status(state, now) {
  const texts = statusTexts(state, now);
  if (texts.status !== state.shown.status || texts.alarm !== state.shown.alarm) {
    state.statusText.setStyle({ text: texts.status, fill: texts.alarm ? COLOR.red : COLOR.text });
  }
  if (texts.center !== state.shown.center || texts.alarm !== state.shown.alarm) {
    state.center.setStyle({ text: texts.center, fill: texts.alarm ? COLOR.red : COLOR.muted });
  }
  state.shown = texts;
}

// ---- The option ECharts holds: the same at every refresh, it never carries an event ----

// The map's aspect as ECharts lays it out: the bounding box of the geometry, its height scaled by aspectScale.
function worldAspect() {
  const map = echarts.getMap(CONFIG.mapName);
  const geometry = map && (map.geoJson || map.geoJSON);
  const box = [Infinity, Infinity, -Infinity, -Infinity];
  const walk = (node) => {
    if (typeof node[0] === 'number') {
      box[0] = Math.min(box[0], node[0]);
      box[1] = Math.min(box[1], node[1]);
      box[2] = Math.max(box[2], node[0]);
      box[3] = Math.max(box[3], node[1]);
    } else {
      node.forEach(walk);
    }
  };
  try {
    (geometry.features || []).forEach((feature) => walk(feature.geometry.coordinates));
  } catch (error) {
    return CONFIG.worldAspect;
  }
  const aspect = ((box[2] - box[0]) / (box[3] - box[1])) * CONFIG.aspectScale;
  return Number.isFinite(aspect) && aspect > 0 ? aspect : CONFIG.worldAspect;
}

// The whole world, centred, in the room the panel leaves between the status lines and the caption, at any ratio of
// width to height: the largest map of the world's own proportions that fits, the bands left over shared evenly. It
// depends on the panel's size only: it is computed when that changes and returned unchanged at every refresh.
function geoLayout(width, height, aspect) {
  const room = height - CONFIG.mapTop - CONFIG.mapBottom;
  if (!(width > 0) || !(room > 0)) return { top: CONFIG.mapTop, bottom: CONFIG.mapBottom };
  const mapWidth = Math.min(width, room * aspect) * CONFIG.mapFit;
  const size = aspect >= 1 ? mapWidth : mapWidth / aspect; // ECharts' layoutSize: the longer side
  return { layoutCenter: [width / 2, CONFIG.mapTop + room / 2], layoutSize: size };
}

function baseOption(site, size, aspect) {
  return {
    backgroundColor: 'transparent',
    animation: false,
    tooltip: { show: false },
    geo: {
      map: CONFIG.mapName,
      roam: false,
      silent: true,
      ...geoLayout(size[0], size[1], aspect),
      itemStyle: { areaColor: '#1f2329', borderColor: '#3a3f47', borderWidth: 0.5 },
    },
    series: [{
      id: 'site',
      type: 'scatter',
      coordinateSystem: 'geo',
      silent: true,
      symbolSize: 9,
      itemStyle: { color: COLOR.site, shadowBlur: 12, shadowColor: COLOR.site },
      data: [{ value: site }],
    }],
    graphic: [{
      id: 'caption', type: 'text', left: 12, bottom: 6, silent: true,
      style: { text: 'Arcs are illustrative, not the route the packets took; locations are approximate (GeoIP).', fill: COLOR.muted, font: `12px ${FONT}` },
    }],
  };
}

function createState() {
  const common = { silent: true, zlevel: CONFIG.zlevel };
  const state = {
    seen: new Map(), merge: new Map(), queue: [], inFlight: [], places: new Map(),
    counts: { drawn: [], merged: [], unlocated: [], late: [], cap: [] },
    stamp: STAMP, gaps: [], ages: [], result: null, refreshedAt: null, lastDrawnAt: null, truncated: false,
    aspect: worldAspect(), timer: null, clock: null, size: null, stopped: false, onVisible: null, site: siteCoord(), shown: {},
    layer: new G.Group(),
  };
  state.statusText = new G.Text({ ...common, x: 12, y: 8, style: { text: '', fill: COLOR.text, font: `15px ${FONT}`, lineHeight: 22 } });
  state.center = new G.Text({ ...common, style: { text: '', fill: COLOR.muted, font: `16px ${FONT}`, align: 'center', verticalAlign: 'middle' } });
  state.layer.add(state.statusText);
  state.layer.add(state.center);
  chart.getZr().add(state.layer);
  state.clock = setInterval(() => tick(state), 1000);
  if (typeof document !== 'undefined') {
    state.onVisible = () => {
      if (document.hidden || state.stopped) return;
      const now = Date.now();
      while (state.queue.length && now - state.queue[0].due > CONFIG.maxLateMs) {
        state.queue.shift();
        count(state, 'late', now);
      }
      spread(state, now);
      arm(state, 0);
    };
    document.addEventListener('visibilitychange', state.onVisible);
  }
  return state;
}

function ingest(state, now) {
  const events = parseEvents(data.series);
  const first = state.refreshedAt === null;
  if (!first) {
    state.gaps.push(now - state.refreshedAt);
    if (state.gaps.length > 5) state.gaps.shift();
  }
  state.refreshedAt = now;
  state.truncated = events.length >= CONFIG.maxLines;
  const fresh = unseen(state, events);
  observe(state, fresh, now);
  schedule(state, fresh, now, first);
  // Not now: on the first answer, the map exists only once the plugin has set the option returned below (pump waits).
  arm(state, 0);
}

async function run() {
  if (!echarts.getMap(CONFIG.mapName)) {
    const response = await fetch(CONFIG.mapUrl);
    if (!response.ok) throw new Error(`World geometry: ${CONFIG.mapUrl} answered ${response.status}`);
    echarts.registerMap(CONFIG.mapName, await response.json());
  }
  // One state per chart instance, which the plugin keeps from one refresh to the next; never one that was stopped (the
  // panel was detached) or made by another version of this code: that one is stopped and its elements removed.
  let state = chart.secopsState;
  if (state && (state.stopped || state.stamp !== STAMP)) {
    stop(state);
    for (const arc of [...state.inFlight]) removeArc(state, arc);
    chart.getZr().remove(state.layer);
    state = null;
  }
  if (!state) state = chart.secopsState = createState();
  // The plugin also runs this code again on the answer it already had: only another answer is a refresh.
  const result = [data.request && data.request.requestId, data.timeRange.from.valueOf(), data.timeRange.to.valueOf()].join('|');
  if (result !== state.result) {
    state.result = result;
    ingest(state, Date.now());
  }
  // The option's layout is for the size the panel has now; a later change of size is the clock's to see (tick).
  state.size = [chart.getWidth(), chart.getHeight()];
  return { version: 2, notMerge: false, option: baseOption(state.site, state.size, state.aspect) };
}

return run();
