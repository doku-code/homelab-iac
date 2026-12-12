#!/usr/bin/env python3
"""The live map of the dashboard Security Operations: its plugin pin, what its files ask of Grafana and of the
network, and the behaviour of the panel's code run under Node on synthetic Loki-shaped frames (documentation address
ranges, invented coordinates), with a stand-in clock, timers and zrender animator. No Grafana, browser or network:
what the arcs look like and how smooth they are is not exercised. A missing `node` fails the
test; SECURITY_MAP_SKIP_NODE=1 skips that part where someone chooses to.
"""
import configparser
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
PANELS = ROOT / "services/observability/panels"
BOARD = ROOT / "services/observability/dashboards/Security/security-operations.json"
RACK_BOARD = ROOT / "services/observability/dashboards/Rack Display/rack-threat-map.json"
FIREWALL_BOARD = ROOT / "services/observability/dashboards/Security/firewall-analytics.json"
ROLE = ROOT / "ansible/roles/observability"
PLUGIN = "volkovlabs-echarts-panel"
# The pipeline's field contract: the stream labels a query may select on, and the metadata the panel may read.
LABELS = {"job", "firewall", "interface", "zone", "action", "direction", "ip_version", "protocol", "parse"}
METADATA = {"src_ip", "src_port", "dst_ip", "dst_port", "rule", "tcp_flags", "src_country_code", "src_country",
            "src_city", "src_lat", "src_lon", "src_asn", "src_as_org"}

# The code runs as the plugin runs it, `new Function('context', code)`, against a stand-in chart and clock.
HARNESS = r"""
const assert = require('assert');
const code = require('fs').readFileSync(process.argv[2], 'utf8');

// A clock, timers and zrender's animator that the test moves forward by hand.
let now = 1_000_000_000_000;
Date.now = () => now;
let timers = [];
let timerId = 0;
global.setTimeout = (fn, ms) => { timers.push({ id: ++timerId, at: now + Math.max(0, ms || 0), fn }); return timerId; };
global.clearTimeout = (id) => { timers = timers.filter((t) => t.id !== id || t.every); };
global.setInterval = (fn, ms) => { timers.push({ id: ++timerId, at: now + ms, fn, every: ms }); return timerId; };
global.clearInterval = (id) => { timers = timers.filter((t) => t.id !== id); };
let anims = [];
let animateCalls = 0;
const listeners = {};
global.document = {
  hidden: false,
  addEventListener: (type, fn) => { listeners[type] = fn; },
  removeEventListener: (type, fn) => { if (listeners[type] === fn) delete listeners[type]; },
};
let fetched = [];
// A world as wide as the real one (360 by 139.3 degrees: the outlines' extent), as ECharts 5.6.0 keeps a registered map.
const world = { type: 'FeatureCollection', features: [{ type: 'Feature', geometry: { type: 'MultiPolygon', coordinates: [[[[-180, -55.6], [180, -55.6], [180, 83.7], [-180, 83.7], [-180, -55.6]]]] } }] };
global.fetch = async (url) => { fetched.push(url); return { ok: true, status: 200, json: async () => world }; };

class El {
  constructor(opts = {}) { Object.assign(this, { shape: {}, style: {}, ...JSON.parse(JSON.stringify(opts)) }); this.parent = null; }
  setShape(o) { Object.assign(this.shape, o); return this; }
  setStyle(o) { Object.assign(this.style, o); return this; }
  attr(o) { Object.assign(this, o); return this; }
  animateTo(target, cfg) {
    animateCalls += 1;
    const from = { shape: { ...this.shape }, style: { ...this.style } };
    anims.push({ el: this, target, cfg, from, start: now, end: now + cfg.duration });
  }
  stopAnimation() { anims = anims.filter((a) => a.el !== this); }
}
class Group extends El {
  constructor() { super(); this.children = []; }
  add(el) { this.children.push(el); el.parent = this; }
  remove(el) { this.children = this.children.filter((c) => c !== el); el.parent = null; }
}
const graphic = { Group, Text: class extends El {}, Circle: class extends El {}, BezierCurve: class extends El {} };
const step = (a) => {
  const p = Math.min(1, (now - a.start) / (a.end - a.start || 1));
  for (const part of ['shape', 'style']) {
    for (const [k, v] of Object.entries(a.target[part] || {})) a.el[part][k] = a.from[part][k] + (v - a.from[part][k]) * p;
  }
  if (a.cfg.during) a.cfg.during(p);
  return p;
};
// Moves the clock to `to`, firing timers and animation frames (every 16 ms while something animates) in order.
function advanceTo(to) {
  while (true) {
    const timer = timers.filter((t) => t.at <= to).sort((a, b) => a.at - b.at || a.id - b.id)[0];
    const frame = anims.length ? Math.min(now + 16, ...anims.map((a) => a.end)) : Infinity;
    const next = Math.min(timer ? timer.at : Infinity, frame);
    if (next > to) break;
    now = Math.max(now, next);
    if (timer && timer.at === next) {
      if (timer.every) timer.at += timer.every; else timers = timers.filter((t) => t !== timer);
      timer.fn();
    } else {
      for (const a of [...anims]) {
        if (!anims.includes(a)) continue;
        if (step(a) >= 1) {
          anims = anims.filter((b) => b !== a);
          if (a.cfg.done) a.cfg.done();
        }
      }
    }
  }
  now = to;
}
const advance = (ms) => advanceTo(now + ms);

let width = 1000;
let height = null;
const maps = {};
const echarts = { getMap: (n) => maps[n], registerMap: (n, g) => { maps[n] = { geoJson: g }; }, graphic };
const zrRoots = [];
const chart = {
  disposed: false, connected: true, ready: true, options: [],
  isDisposed() { return this.disposed; },
  getDom() { return { isConnected: this.connected }; },
  getZr() { return { add: (el) => zrRoots.push(el), remove: (el) => zrRoots.splice(zrRoots.indexOf(el), 1) }; },
  getWidth() { return width; },
  getHeight() { return height === null ? width / 2 : height; },
  setOption(option) { this.merged.push(option); },
  merged: [],
  convertToPixel(finder, [lon, lat]) {
    assert.deepEqual(finder, { geoIndex: 0 });
    // As ECharts 5.6.0 before an option is set.
    if (!this.ready) throw new TypeError("Cannot read properties of undefined (reading 'queryComponents')");
    return [(lon + 180) * (width / 360), (90 - lat) * (width / 360)];
  },
};
const site = { '${site_lon}': '-73.6', '${site_lat}': '45.5' };

let runs = 0;
let previous = null;
const event = (name, ts, extra = {}) => ({
  ts,
  line: `synthetic filterlog entry ${name}`,
  meta: { src_ip: `192.0.2.${(name.length * 7) % 250}`, dst_port: '22', protocol: 'tcp', src_lat: '10.0', src_lon: '20.0', ...extra },
});
const frames = (events) => [{ refId: 'A', length: events.length, fields: [
  { name: 'labels', type: 'other', values: events.map((e) => ({ job: 'pfsense-filterlog', ...e.meta })) },
  { name: 'Time', type: 'time', values: events.map((e) => e.ts) },
  { name: 'Line', type: 'string', values: events.map((e) => e.line) },
  { name: 'tsNs', type: 'string', values: events.map((e) => `${e.ts}000000`) },
] }];
async function run(data, source = code) {
  const context = { panel: { chart, data }, grafana: { replaceVariables: (v) => site[v] }, echarts };
  const result = await new Function('context', source)(context);
  assert.equal(result.version, 2);
  assert.equal(result.notMerge, false);
  chart.options.push(result.option);
  return result.option;
}
// A new query result, as the dashboard's refresh brings it.
async function refresh(events) {
  runs += 1;
  previous = { series: frames(events), request: { requestId: `Q${runs}` }, timeRange: { from: new Date(now - 30000), to: new Date(now) } };
  return run(previous);
}
const S = () => chart.secopsState;
const launched = () => S().counts.drawn.length;
const late = () => S().counts.late.length;
const layerArcs = () => S().layer.children.filter((c) => c.shape && 'percent' in c.shape);
const statusLine = () => S().statusText.style.text;
const centerLine = () => S().center.style.text;
const count = (kind, from) => S().counts[kind].filter((t) => t >= from).length;
const clocks = () => timers.filter((t) => t.every).length;
const nextSecond = () => advanceTo(Math.ceil((now + 1) / 1000) * 1000);
// A new state, as after the panel was detached for a moment: the old one stops, the next answer makes a new one.
async function restart(events) {
  const old = S();
  chart.connected = false;
  advance(1000);
  assert.equal(old.stopped, true);
  chart.connected = true;
  await refresh(events);
  assert.notEqual(S(), old, 'a stopped state is not reused');
  assert(!zrRoots.includes(old.layer) && zrRoots.includes(S().layer) && zrRoots.length === 1, 'the old layer removed');
  assert.equal(clocks(), 1, 'one status clock');
  return old;
}
// Answers every 10 s for `rounds` refreshes; each brings `per` new events `age` ms old by the screen's clock (the
// pipeline's delay and the clock's offset together), and repeats the two answers before it (overlapping windows).
async function steady(rounds, per, age, name, extra = () => ({})) {
  const all = [];
  for (let r = 0; r < rounds; r++) {
    advance(10000);
    const batch = Array.from({ length: per }, (_, i) => event(`${name}-${r}-${i}`, now - age - i * 2000,
      { src_ip: `198.18.${r % 250}.${i}`, ...extra(r, i) }));
    all.push(batch);
    await refresh(all.slice(-3).flat());
  }
  advance(30000);
  return all.flat().length;
}

(async () => {
  // ---- First answer, before the plugin has set the map: nothing is placed, nothing is lost. ----
  chart.ready = false;
  const t0 = now;
  const n = event('n', t0 - 3000); // the newest, 3 s old: replay 3 + 10 + 2 = 15 s, its moment t0 + 12 s
  const a = event('a', t0 - 6000); // moment t0 + 9 s
  const d1 = event('d1', t0 - 17000, { src_ip: '198.51.100.201', src_lat: '50.0', src_lon: '0.0' }); // moment t0 - 2 s
  const d2 = event('d2', t0 - 18000, { src_ip: '198.51.100.202', src_lat: '50.0', src_lon: '0.0' }); // moment t0 - 3 s
  const history = event('history', t0 - 29000); // moment 14 s ago: history from before the page was opened
  let option = await refresh([n, a, d1, d2, history]);
  assert.deepEqual(fetched, ['/public/homelab-geo/world-110m.geojson']);
  assert.equal(option.geo.map, 'homelab-world');
  assert.deepEqual(option.series.map((s) => [s.id, s.type, s.data]), [['site', 'scatter', [{ value: [-73.6, 45.5] }]]]);
  assert.deepEqual(option.tooltip, { show: false });
  assert.equal(zrRoots.length, 1, 'one layer, added once');
  assert.equal(S().queue.length, 4, 'history is not replayed');
  assert.equal(late(), 0, 'and not counted as late');
  // What is past its moment is spread over the next 1.5 s in its order, not drawn in one frame.
  assert.deepEqual(S().queue.slice(0, 2).map((item) => [item.id.split(' ').at(-1), item.due - t0]), [['d2', 0], ['d1', 750]]);
  advance(500);
  assert.equal(launched(), 0, 'the map does not answer yet: nothing drawn');
  assert.equal(S().counts.unlocated.length, 0, 'and nothing lost');
  chart.ready = true;
  advance(100);
  assert.equal(launched(), 1, 'd2 once the map answers');
  advanceTo(t0 + 749);
  assert.equal(launched(), 1);
  advanceTo(t0 + 750);
  assert.equal(launched(), 2, 'd1 after it');

  // ---- Replay by event time: each arc at its time plus the answer's age, the interval and the margin (15 s). ----
  advanceTo(t0 + 8999);
  assert.equal(launched(), 2);
  advanceTo(t0 + 9000);
  assert.equal(launched(), 3, 'a at its moment');
  const arcA = S().inFlight.at(-1);
  assert.equal(arcA.curve.zlevel, 10, 'arcs on their own layer');
  assert.deepEqual([arcA.curve.shape.x1, arcA.curve.shape.y1], [(20 + 180) * 1000 / 360, (90 - 10) * 1000 / 360]);
  assert(arcA.curve.shape.cpy1 < Math.min(arcA.curve.shape.y1, arcA.curve.shape.y2), 'the curve bends upwards');
  advance(500);
  assert(arcA.curve.shape.percent > 0.2 && arcA.curve.shape.percent < 0.8, 'travelling');
  const { cx, cy } = arcA.head.shape;
  assert(cx < arcA.curve.shape.x1 && cx > arcA.curve.shape.x2 && cy > 0, 'the head is on its way');
  advance(500);
  assert.equal(arcA.head, null, 'impact: the head is gone');
  assert(arcA.ring.style.opacity > 0, 'the ring');
  advanceTo(t0 + 12000);
  assert.equal(launched(), 4, 'n at its moment');
  advance(2000);
  assert.equal(S().inFlight.length, 0, 'faded and removed');
  assert.equal(layerArcs().length, 0, 'no element left');
  assert.deepEqual(S().layer.children.map((c) => c.style.text !== undefined), [true, true], 'only the status texts');
  assert.match(statusLine(), /replayed ~15 s behind the firewall/);
  assert.doesNotMatch(statusLine(), /clock/);

  // ---- Nothing arrives: nothing animates, no timer but the status clock. ----
  animateCalls = 0;
  advanceTo(t0 + 20000);
  await refresh([n, a, d1]);
  advance(9000);
  assert.equal(animateCalls, 0, 'an answer without new events animates nothing');
  assert.equal(anims.length, 0);
  assert.deepEqual(timers.map((t) => !!t.every), [true], 'only the one-second status clock');

  // ---- Overlapping windows and arcs in flight: a refresh never restarts them. ----
  const c = event('c', now - 3000);
  await refresh([c, n, a]);
  advanceTo(S().queue[0].due + 600);
  assert.equal(S().inFlight.length, 1);
  const arcC = S().inFlight[0];
  const percent = arcC.curve.shape.percent;
  animateCalls = 0;
  const d = event('d', now - 3000);
  await refresh([d, c, n]);
  advance(16);
  assert.equal(S().inFlight[0], arcC, 'the same arc');
  assert(arcC.curve.shape.percent > percent, 'still travelling, not restarted');
  assert.equal(animateCalls, 0, 'no animation set again');
  assert.equal(S().queue.length, 1, 'only d is new');
  // The same answer run again is not a refresh: nothing ingested, the time of the last refresh stays.
  const refreshedAt = S().refreshedAt;
  advance(3000);
  await run(previous);
  assert.equal(S().queue.length, 1);
  assert.equal(S().refreshedAt, refreshedAt);
  advance(20000);
  assert.equal(launched(), 6);

  // ---- Whole-second stamps: the events of one second are spread over it. ----
  nextSecond();
  const second = now - 3000;
  await refresh(['p', 'q', 'r', 's'].map((name, i) => event(name, second, { src_ip: `198.51.100.${i}` })));
  assert.deepEqual(S().queue.map((item) => item.due - S().queue[0].due), [0, 250, 500, 750]);
  advance(30000);

  // ---- Merge: the same source, port and protocol in the same second is one arc, counted as merged. ----
  nextSecond();
  const merged0 = S().counts.merged.length;
  const t3 = now;
  const same = (name, port = '22', ts = t3 - 3000) => event(name, ts, { src_ip: '203.0.113.5', dst_port: port });
  await refresh([same('m1'), same('m2'), same('m3', '23'), same('m4', '22', t3 - 5000)]);
  assert.equal(S().counts.merged.length - merged0, 1, 'm2 merged into m1');
  assert.equal(S().queue.length, 3, 'another port, or two seconds apart: separate arcs');
  assert.equal(S().queue.find((item) => item.id.endsWith('m1')).weight, 2);
  // An identical event arriving with the next answer (a late entry of the same second) merges too.
  await refresh([same('m5'), same('m1'), same('m2'), same('m3', '23'), same('m4', '22', t3 - 5000)]);
  assert.equal(S().counts.merged.length - merged0, 2);
  advance(30000);

  // ---- Burst: arcs in flight are capped, the oldest removed, what was not drawn is counted and said. ----
  nextSecond();
  const burst = Array.from({ length: 200 }, (_, i) => event(`burst-${i}`, now - 3000,
    { src_ip: `10.0.${i >> 8}.${i & 255}`, src_lat: String((i % 160) - 80), src_lon: String(i - 100) }));
  await refresh(burst);
  assert.equal(S().queue.length, 200);
  advanceTo(S().queue[0].due);
  let peak = 0;
  for (let i = 0; i < 100; i++) { advance(20); peak = Math.max(peak, S().inFlight.length, layerArcs().length); }
  assert(peak <= 150, `at most 150 arcs in flight (${peak})`);
  const capped = S().counts.cap.length;
  assert(capped > 0 && capped + Math.min(150, S().inFlight.length) <= 200, `over the cap: ${capped}`);
  advance(1000);
  assert.match(statusLine(), new RegExp(`not drawn: .*${capped} over the cap`));
  advance(5000);
  assert.equal(S().inFlight.length, 0);
  // The queue is capped too: what waits beyond it is dropped and counted.
  const cap0 = S().counts.cap.length;
  await refresh(Array.from({ length: 1200 }, (_, i) => event(`queued-${i}`, now - 3000 + Math.floor(i / 300) * 1000,
    { src_ip: `10.1.${i >> 8}.${i & 255}` })));
  assert.equal(S().queue.length, 1000);
  assert.equal(S().counts.cap.length - cap0, 200);
  advance(40000);

  // ---- No location: counted, never drawn. Truncated answers: said. ----
  const many = Array.from({ length: 300 }, (_, i) => event(`many-${i}`, now - 3000 - i, { src_lat: undefined, src_lon: undefined }));
  await refresh(many);
  advance(1000);
  assert.match(statusLine(), /300 without location/);
  assert.match(statusLine(), /answer cut at 300 lines/);

  // ---- A hidden tab launches nothing and replays no backlog when shown again. ----
  advance(60000);
  const hiddenAt = now;
  const since = (kind) => S().counts[kind].filter((t) => t >= hiddenAt).length;
  document.hidden = true;
  await refresh(Array.from({ length: 5 }, (_, i) => event(`hidden-${i}`, now - 7000 + i * 1000, { src_ip: `198.51.100.${50 + i}` })));
  advance(60000);
  assert.equal(since('drawn'), 0, 'nothing drawn while hidden');
  document.hidden = false;
  listeners.visibilitychange();
  assert.equal(S().queue.length, 0, 'the backlog is dropped at once');
  advance(100);
  assert.equal(since('drawn'), 0, 'nothing of it drawn');
  assert.equal(since('late'), 5, 'and counted as late');

  // A timer that fires late while the tab is shown (a busy browser): what is past its moment by more than 10 s is
  // counted as late, not drawn.
  await refresh([event('throttled', now - 3000, { src_ip: '198.51.100.77' })]);
  const stalledAt = now;
  now = S().queue[0].due + 10001;
  advance(0);
  assert.equal(count('drawn', stalledAt), 0);
  assert.equal(count('late', stalledAt), 1);

  // ---- A slower refresh: the replay follows the observed interval (median of the last five). ----
  for (let i = 0; i < 5; i++) { advance(30000); await refresh([]); }
  advance(1000);
  assert.match(statusLine(), /replayed ~35 s behind/);
  const slow = event('slow', now - 3000, { src_ip: '198.51.100.99' });
  await refresh([slow]);
  assert.equal(S().queue[0].due, slow.ts + 3000 + 30000 + 2000);
  advance(40000);
  for (let i = 0; i < 5; i++) { advance(10000); await refresh([]); }

  // ---- Resize: arcs in flight are re-projected within a second. ----
  await refresh([event('resize', now - 3000, { src_ip: '198.51.100.100' })]);
  advanceTo(S().queue[0].due + 100);
  const arcR = S().inFlight[0];
  assert(arcR && arcR.curve.shape.percent < 1);
  const x1 = arcR.curve.shape.x1;
  width = 500;
  advance(1000);
  assert.equal(arcR.curve.shape.x1, x1 / 2, 're-projected');
  assert.equal(S().center.x, 250);
  advance(3000);
  width = 1000;
  advance(1000);

  // ---- The world fits the panel at any ratio: centred, the bands shared evenly, laid out when the size changes, never
  // on a refresh. The room is the panel's height less 60 px above (status lines) and 26 px below (caption); the world is
  // 360 x 139.3 degrees, laid out by ECharts at 0.75 of its height: 1.94 wide for each unit of height.
  const aspect = (360 / 139.3) * 0.75;
  const fitted = (option, w, h) => {
    const { layoutCenter: [cx, cy], layoutSize: size } = option.geo;
    const room = h - 60 - 26;
    const [mapW, mapH] = [size, size / aspect];
    assert(mapW <= w + 1e-9 && mapH <= room + 1e-9, `${w}x${h}: the world is cut`);
    assert.equal(cx, w / 2, 'centred across');
    assert.equal(cy, 60 + room / 2, 'centred in the room');
    assert(Math.abs((cx - mapW / 2) - (w - (cx + mapW / 2))) < 1e-9 && Math.abs((cy - mapH / 2 - 60) - (60 + room - (cy + mapH / 2))) < 1e-9, 'bands even');
    assert(Math.abs(mapW - w) < w * 0.03 || Math.abs(mapH - room) < room * 0.03, `${w}x${h}: as large as it can be`);
  };
  for (const [w, h] of [[680, 750], [1000, 750], [1880, 540], [600, 750], [2400, 600]]) {
    width = w; height = h;
    advance(1000);
    const merged = chart.merged[chart.merged.length - 1];
    fitted(merged, w, h);
    const before = chart.merged.length;
    const refreshed = await refresh([]);
    assert.deepEqual(refreshed.geo.layoutCenter, merged.geo.layoutCenter, 'the same layout at a refresh');
    assert.equal(refreshed.geo.layoutSize, merged.geo.layoutSize);
    advance(3000);
    assert.equal(chart.merged.length, before, 'a refresh and a still panel set nothing');
  }
  width = 1000; height = null;
  advance(1000);

  // ---- Idle, then not live; the idle text claims only what the answers held. ----
  advance(60000);
  await refresh([]);
  advance(1000);
  assert.match(centerLine(), /^Idle: the answers of the last 60 s held no new event with a location$/);
  advance(31000);
  assert.match(centerLine(), /^No successful refresh for 3[12] s: this is not live$/);
  assert.equal(S().center.style.fill, '#ff4d4f');

  // ---- What is remembered stays bounded: pruned against each answer, and the colours' places on the clock. ----
  await restart([]);
  // 30 answers of 5 new events: more than 5 minutes, so the counts of the status line are read up to then.
  let from = now;
  const total = await steady(28, 5, 3000, 'bound', (r, i) => ({ src_lat: String(r % 60), src_lon: String(i * 10) }));
  assert.equal(count('drawn', from), total, 'each event drawn once');
  assert.equal(count('late', from), 0);
  assert(S().seen.size > 0 && S().seen.size <= 80, `seen: ${S().seen.size}`);
  assert(S().merge.size > 0 && S().merge.size <= 80, `merge: ${S().merge.size}`);
  assert(S().places.size > 0);
  advance(301000);
  assert.equal(S().places.size, 0, 'places forgotten after 5 minutes');

  // ---- This screen's clock ahead of the firewall's by 20 s: steady replay, nothing late, said in the status. ----
  await restart([]);
  let drawn = await steady(6, 2, 23000, 'ahead');
  assert.equal(launched(), drawn, 'every event drawn');
  assert.equal(late(), 0, 'none late');
  assert.equal(S().counts.unlocated.length, 0);
  assert.match(statusLine(), /Events arrive about 23 s old by this screen's clock: its clock is ahead or the pipeline is late/);
  // Behind by 30 s: the events look 27 s in the future.
  await restart([]);
  drawn = await steady(6, 2, -27000, 'behind');
  assert.equal(launched(), drawn, 'every event drawn');
  assert.equal(late(), 0, 'none late');
  assert.match(statusLine(), /This screen's clock is about 27 s behind the firewall's/);
  // The arcs come one by one: no two launched in the same moment.
  const moments = S().counts.drawn;
  assert.equal(new Set(moments).size, moments.length, 'no burst');

  // ---- The firewall's clock steps back by 200 s: each event still drawn once, the measure starts again. ----
  from = now;
  drawn = await steady(6, 2, 173000, 'stepped');
  assert.equal(count('drawn', from), drawn, 'each event once, none twice');
  assert.equal(count('late', from), 0);
  assert.equal(Math.min(...S().ages), 173000);

  // ---- Nothing from outside reaches HTML: no name on any item, the tooltip is off, the texts are canvas text. ----
  for (const o of chart.options) {
    for (const s of o.series) for (const item of s.data) assert.equal(item.name, undefined);
    assert.equal(o.tooltip.show, false);
  }

  // ---- Another version of the code on the same chart (the dashboard edited): a new state, the old one retired. ----
  const old = S();
  await run(previous, code + '\n// another version of the panel code\n');
  assert.notEqual(S(), old);
  assert.equal(old.stopped, true);
  assert(!zrRoots.includes(old.layer) && zrRoots.length === 1);
  assert.equal(clocks(), 1);
  await run(previous, code + '\n// another version of the panel code\n');
  assert.equal(S().stamp, chart.secopsState.stamp, 'the same version keeps its state');

  // ---- A disposed chart stops its clock and its listener. ----
  chart.disposed = true;
  advance(1000);
  assert.equal(S().stopped, true);
  assert.equal(timers.length, 0);
  assert.equal(listeners.visibilitychange, undefined);
  console.log('ok');
})().catch((error) => { console.error(error); process.exit(1); });
"""

# The analysis map of Firewall Analytics (work package #540): the same stand-in chart, run on both shapes an instant Loki
# query may reach the panel in, on empty data and on events without a location. Nothing animates: no timer is used.
FIREWALL_HARNESS = r"""
const assert = require('assert');
const code = require('fs').readFileSync(process.argv[2], 'utf8');
const world = { type: 'FeatureCollection', features: [{ type: 'Feature', geometry: { type: 'MultiPolygon', coordinates: [[[[-180, -55.6], [180, -55.6], [180, 83.7], [-180, 83.7], [-180, -55.6]]]] } }] };
let fetched = [];
global.fetch = async (url) => { fetched.push(url); return { ok: true, status: 200, json: async () => world }; };
global.setTimeout = global.setInterval = () => assert.fail('the analysis map starts no timer');
const observers = [];
global.ResizeObserver = class {
  constructor(fn) { this.fn = fn; this.disconnected = false; observers.push(this); }
  observe(dom) { this.dom = dom; }
  disconnect() { this.disconnected = true; }
};
const maps = {};
const echarts = { getMap: (n) => maps[n], registerMap: (n, g) => { maps[n] = { geoJson: g }; } };
let width = 1000;
let height = 500;
const chart = {
  disposed: false, connected: true, merged: [],
  isDisposed() { return this.disposed; },
  getDom() { return { isConnected: this.connected }; },
  getWidth() { return width; },
  getHeight() { return height; },
  setOption(option) { this.merged.push(option); },
};
let constants = { '${site_lon}': '-73.6', '${site_lat}': '45.5' };
const range = { from: new Date(Date.UTC(2026, 11, 12, 6, 0, 0)), to: new Date(Date.UTC(2026, 11, 12, 12, 0, 0)) };

const places = (n) => Array.from({ length: n }, (_, i) => ({
  lat: -60 + (i % 140), lon: -170 + ((i * 7) % 340), events: Math.max(1, Math.round(100000 / (i + 1) ** 2)), country: 'ZZ', city: `City ${i}`,
}));
// One frame per series, the labels on the value field; the values may be a plain array or a Vector with get().
const perSeries = (list, vector = false) => list.map((p) => {
  const values = [p.events];
  return { refId: 'A', length: 1, fields: [
    { name: 'Time', type: 'time', values: [Date.now()] },
    { name: 'Value', type: 'number', values: vector ? { get: (i) => values[i], length: 1 } : values,
      labels: { src_lat: String(p.lat), src_lon: String(p.lon), src_country: p.country, src_city: p.city } },
  ] };
});
// One table frame, a column per label.
const table = (list, names = ['src_lat', 'src_lon', 'src_country', 'src_city', 'Value #A']) => [{ refId: 'A', length: list.length, fields: [
  { name: names[0], type: 'string', values: list.map((p) => String(p.lat)) },
  { name: names[1], type: 'string', values: list.map((p) => String(p.lon)) },
  { name: names[2], type: 'string', values: list.map((p) => p.country) },
  { name: names[3], type: 'string', values: list.map((p) => p.city) },
  { name: names[4], type: 'number', values: list.map((p) => p.events) },
] }];
async function run(series, source = code) {
  const context = { panel: { chart, data: { series, timeRange: range } }, grafana: { replaceVariables: (v) => constants[v] }, echarts };
  const result = await new Function('context', source)(context);
  assert.equal(result.version, 2);
  assert.equal(result.notMerge, false);
  return result.option;
}
const walk = (node, fn) => {
  if (node && typeof node === 'object') {
    for (const [k, v] of Object.entries(node)) { fn(k, v); walk(v, fn); }
  }
};
const by = (option, id) => option.series.find((s) => s.id === id);
const status = (option) => option.graphic.find((g) => g.id === 'status').style.text;

(async () => {
  const list = places(120);
  const total = list.reduce((sum, p) => sum + p.events, 0);
  const shapes = {
    'a frame per series': perSeries(list),
    'a frame per series, Vector values': perSeries(list, true),
    'one table frame': table(list),
    'one table frame, renamed columns': table(list, ['latitude', 'longitude', 'country', 'city', 'events']),
  };
  let first = null;
  for (const [name, series] of Object.entries(shapes)) {
    const option = await run(series);
    first = first || option;
    assert.deepEqual(option.series.map((s) => [s.id, s.type]), [['arcs', 'lines'], ['locations', 'scatter'], ['site', 'scatter']], name);
    const points = by(option, 'locations').data;
    const arcs = by(option, 'arcs').data;
    assert.equal(points.length, 120, name);
    assert.equal(arcs.length, 50, `${name}: arcs from the 50 busiest`);
    // The busiest first: its point is the cap, the five busiest are red, the rest amber, nothing else is coloured.
    assert.equal(points[0].symbolSize, 26, name);
    assert.deepEqual(points.map((p) => p.itemStyle.color).slice(0, 7), ['#ff4d4f', '#ff4d4f', '#ff4d4f', '#ff4d4f', '#ff4d4f', '#ffb020', '#ffb020'], name);
    assert.deepEqual(arcs.map((a) => a.lineStyle.color).slice(3, 7), ['#ff4d4f', '#ff4d4f', '#ffb020', '#ffb020'], name);
    // A square-root scale: four times the events, twice the share of the way from the smallest to the cap.
    const sizes = points.map((p) => p.symbolSize);
    assert(sizes.every((s) => s >= 4 && s <= 26) && sizes.every((s, i) => i === 0 || s <= sizes[i - 1]), `${name}: sizes within the cap, by events`);
    const quarter = list.findIndex((p) => p.events <= list[0].events / 4);
    assert(Math.abs((sizes[quarter] - 4) / (26 - 4) - Math.sqrt(list[quarter].events / list[0].events)) < 1e-9, `${name}: square root`);
    const widths = arcs.map((a) => a.lineStyle.width);
    assert(widths.every((w, i) => i === 0 || w <= widths[i - 1]) && widths[0] === 3 && widths.at(-1) >= 0.8, `${name}: arcs by events`);
    assert(arcs.every((a) => a.lineStyle.opacity > 0 && a.lineStyle.opacity <= 0.8));
    // Every arc ends at the site; the site is the dashboard's constant.
    assert(arcs.every((a) => a.coords.length === 2 && a.coords[1][0] === -73.6 && a.coords[1][1] === 45.5), name);
    assert.deepEqual(by(option, 'site').data, [{ value: [-73.6, 45.5] }]);
    assert.match(status(option), new RegExp(`^${total} events at 120 locations  ·  arcs from the 50 busiest  ·  `), name);
    assert(!/without location/.test(status(option)), name);
    // The same picture whatever the shape of the answer.
    assert.deepEqual(JSON.parse(JSON.stringify(option)), JSON.parse(JSON.stringify(first)), `${name}: the same option`);
  }
  assert.deepEqual(fetched, ['/public/homelab-geo/world-110m.geojson'], 'the geometry is fetched once and registered');
  assert.equal(first.geo.map, 'homelab-world');
  assert.equal(first.geo.roam, false);
  assert.deepEqual(first.tooltip, { show: false });
  assert.equal(first.animation, false);
  // The whole world in the room the panel leaves, at any ratio (a 1000 x 500 panel: 500 - 36 - 26 = 438 px of height).
  assert.deepEqual(first.geo.layoutCenter, [500, 36 + 438 / 2]);
  assert(Math.abs(first.geo.layoutSize - Math.min(1000, 438 * (360 / 139.3) * 0.75) * 0.98) < 1e-9, 'the largest world that fits, 98% of it');
  // Nothing from outside reaches HTML: no item has a name, the built-in tooltip is off, the texts are canvas text.
  walk(first, (key) => assert.notEqual(key, 'name', 'no name on any item'));
  assert.notEqual(first.series.length, 0);
  assert(first.graphic.every((g) => g.type === 'text'));
  assert.equal(first.series.filter((s) => s.effect || s.trailLength).length, 0);

  // ---- The map follows the panel: any ratio, still the whole world inside the panel, and a new size is laid out. ----
  for (const [w, h] of [[1000, 500], [400, 700], [1600, 300], [2560, 720], [100, 40]]) {
    width = w; height = h;
    const o = await run(shapes['one table frame']);
    const room = h - 36 - 26;
    if (room > 0) {
      assert.equal(o.geo.layoutCenter[0], w / 2);
      assert.equal(o.geo.layoutCenter[1], 36 + room / 2);
      const mapW = o.geo.layoutSize; // aspect >= 1: the longer side is the width
      assert(mapW <= w + 1e-9 && mapW / (360 / 139.3 * 0.75) <= room + 1e-9, `${w}x${h}: inside the panel`);
    }
  }
  width = 1000; height = 500;
  const before = observers.length;
  await run(shapes['one table frame']);
  const watcher = observers.at(-1);
  assert.equal(observers.length, before + 1);
  assert(observers.slice(0, -1).every((o) => o.disconnected), 'one observer per chart: the earlier ones are disconnected');
  chart.merged = [];
  watcher.fn();
  assert.equal(chart.merged.length, 0, 'a callback without a change of size sets nothing');
  width = 2000; height = 800;
  watcher.fn();
  assert.equal(chart.merged.length, 1);
  assert.deepEqual(Object.keys(chart.merged[0]), ['geo'], 'only the layout is set on a resize');
  assert.deepEqual(chart.merged[0].geo.layoutCenter, [1000, 36 + (800 - 62) / 2]);
  chart.connected = false;
  width = 100;
  watcher.fn();
  assert.equal(watcher.disconnected, true, 'a detached chart ends its observer');
  chart.connected = true;
  width = 1000; height = 500;

  // ---- Another panel: the filters give nothing, or give events that have no location. ----
  let option = await run([]);
  assert.deepEqual([by(option, 'arcs').data, by(option, 'locations').data], [[], []]);
  assert.match(status(option), /^No event with a location for these filters  ·  /);
  option = await run([{ refId: 'A', length: 0, fields: [{ name: 'Time', type: 'time', values: [] }, { name: 'Value', type: 'number', values: [], labels: {} }] }]);
  assert.deepEqual(by(option, 'locations').data, []);
  option = await run(table([{ lat: '', lon: '', events: 7, country: '', city: '' }, { lat: 'x', lon: '10', events: 5, country: '', city: '' },
                            { lat: 95, lon: 10, events: 3, country: '', city: '' }, { lat: 10, lon: 190, events: 2, country: '', city: '' }]));
  assert.deepEqual(by(option, 'locations').data, [], 'a location out of range or not a number is not drawn');
  assert.match(status(option), /^No event with a location for these filters  ·  .*  ·  17 without location$/);
  option = await run(perSeries([{ lat: 'x', lon: '', events: 4 }, { lat: 10, lon: 20, events: 6, country: 'ZZ', city: 'a' }]));
  assert.equal(by(option, 'locations').data.length, 1);
  assert.match(status(option), /^6 events at 1 locations  ·  arcs from the 1 busiest  ·  .*  ·  4 without location$/);
  // Frames of another query, a frame without labels or columns, zero counts: nothing breaks, nothing is drawn from them.
  option = await run([{ refId: 'B', length: 1, fields: [{ name: 'Value', type: 'number', values: [9], labels: { src_lat: '1', src_lon: '2' } }] },
                      { refId: 'A', length: 1, fields: [{ name: 'Value', type: 'number', values: [9], labels: { job: 'x' } }] },
                      { refId: 'A', length: 1, fields: [{ name: 'src_lat', type: 'string', values: ['1'] }, { name: 'src_lon', type: 'string', values: ['2'] }] },
                      ...perSeries([{ lat: 1, lon: 2, events: 0, country: '', city: '' }])]);
  assert.deepEqual(by(option, 'locations').data, []);
  // Two rows at one place count together; the query's topk of 300 is said when reached.
  option = await run(table([{ lat: 10, lon: 20, events: 6, country: 'A', city: 'x' }, { lat: 10, lon: 20, events: 4, country: 'A', city: 'y' }]));
  assert.deepEqual(by(option, 'locations').data.map((p) => p.value), [[20, 10, 10]]);
  option = await run(table(places(300)));
  assert.equal(by(option, 'arcs').data.length, 50);
  assert.match(status(option), / at 300 locations \(the 300 busiest\)  ·  arcs from the 50 busiest/);
  // The dashboard's constants move the site; missing ones fall back to the approximate default.
  constants = { '${site_lon}': '2.35', '${site_lat}': '48.85' };
  option = await run(table(list));
  assert.deepEqual(by(option, 'site').data, [{ value: [2.35, 48.85] }]);
  constants = {};
  option = await run(table(list));
  assert.deepEqual(by(option, 'site').data, [{ value: [-73.6, 45.5] }]);
  // A geometry that cannot be fetched is an error the panel shows, not an empty map.
  delete maps['homelab-world'];
  global.fetch = async () => ({ ok: false, status: 404 });
  await assert.rejects(() => run(table(list)), /World geometry: .* answered 404/);
  console.log('ok');
})().catch((error) => { console.error(error); process.exit(1); });
"""


def dashboard():
    board = json.loads(BOARD.read_text())
    code = (PANELS / "security-map.js").read_text()
    config = {k: int(v) for k, v in re.findall(r"^  (\w+): (\d+),", code, re.M)}
    # The replay delay is one refresh interval: the code's interval is the dashboard's.
    assert board["uid"] == "security-operations" and board["refresh"] == f"{config['refreshMs'] // 1000}s" == "10s"
    (panel,) = [p for p in board["panels"] if p["type"] == PLUGIN]
    assert panel["gridPos"]["w"] >= 16 and panel["gridPos"]["h"] >= 16, "the map takes most of the screen"
    assert panel["pluginVersion"] == pins()["observability_echarts_plugin_version"]
    options = panel["options"]
    assert (options["renderer"], options["map"], options["editorMode"]) == ("canvas", "none", "code"), "no map provider"
    assert options["getOption"] == code, "run services/observability/panels/build.py"
    constants = {v["name"]: v for v in board["templating"]["list"] if v["type"] == "constant"}
    assert (constants["site_lon"]["query"], constants["site_lat"]["query"]) == ("-73.6", "45.5"), "the approximate default"
    assert "illustrative" in panel["description"] and "approximate" in panel["description"] and "illustrative" in code

    # Nothing outside Grafana is asked for when the dashboard is viewed. The DB-IP attribution (#406) is a link the
    # viewer may follow, not a request: the one exception, exactly this text (tests/security-dashboards.py).
    attribution = "Locations: [IP Geolocation by DB-IP](https://db-ip.com) (CC BY 4.0), looked up on the observability VM."
    assert not re.search(r"https?://|//[a-z0-9-]+\.[a-z]{2,}/", BOARD.read_text().replace(attribution, "")), "an outside URL"
    assert re.findall(r"fetch\(([^)]*)\)", code) == ["CONFIG.mapUrl"] and "mapUrl: '/public/homelab-geo/" in code
    # GHSA-fgmj-fm8m-jvvx: no data item has a name, the built-in tooltip is off, nothing is written as HTML.
    assert not re.search(r"\bname:", code), "a data item with a name reaches the built-in tooltip"
    assert "tooltip: { show: false }" in code and "formatter" not in code and "innerHTML" not in code
    assert "document.createElement" not in code and "insertAdjacent" not in code and "dangerously" not in code

    # Event-driven: no looping effect, no trail, no ripple, no option set on a timer; arcs on their own canvas layer.
    for looping in ("effect:", "trailLength", "rippleEffect", "effectScatter", "type: 'lines'", "loop: true"):
        assert looping not in code, looping
    # The one option set from the code is the map's layout, when the panel's size changed (never for an event).
    assert re.findall(r"setOption\(.*", code) == ["setOption({ geo: geoLayout(size[0], size[1], state.aspect) });"], "an option set from the code"
    assert "chart.getZr().add(" in code and "zlevel: CONFIG.zlevel" in code and "convertToPixel({ geoIndex: 0 }" in code

    # The one log query: the blocked inbound events of about two refresh intervals and a margin, a bounded number of
    # lines, the newest first; the code knows the limit to say when the answer was cut.
    (logs,) = panel["targets"]
    selector = logs["expr"]
    assert logs["queryType"] == "range" and logs["datasource"] == {"type": "loki", "uid": "loki"}
    assert re.fullmatch(r"\{[^{}]*\}", selector), "a plain selector: the panel reads the metadata from the labels field"
    assert set(re.findall(r"(\w+)\s*=~?", selector)) <= LABELS and 'job="pfsense-filterlog"' in selector
    assert 'zone="wan"' in selector and 'action=~"block|reject"' in selector and 'direction="in"' in selector
    assert logs["maxLines"] == config["maxLines"] and logs.get("direction", "backward") == "backward"
    assert panel["timeFrom"] == "30s" and 2 * config["refreshMs"] <= 30000 <= 3 * config["refreshMs"]
    assert config["forgetMs"] > 30000, "an entry is remembered for longer than the window that can return it again"
    assert set(re.findall(r"meta\.(\w+)", code)) <= METADATA | LABELS
    # The ticker reuses this answer: Grafana's Dashboard data source, no query of its own.
    (ticker,) = [p for p in board["panels"] if p.get("datasource", {}).get("uid") == "-- Dashboard --"]
    assert [t["panelId"] for t in ticker["targets"]] == [panel["id"]] and ticker["type"] == "table"

    # The rack display's copy (work package #540): the same panel, query, code and constants on a board that refreshes at
    # the code's own interval, so the replay delay is right there too; nothing in it needs the other panels.
    rack = json.loads(RACK_BOARD.read_text())
    assert rack["uid"] == "rack-threat-map" and rack["refresh"] == f"{config['refreshMs'] // 1000}s", "the rack board's refresh is the code's"
    (copy,) = [p for p in rack["panels"] if p["type"] == PLUGIN]
    assert copy["options"] == options and copy["pluginVersion"] == panel["pluginVersion"] and copy["targets"] == panel["targets"]
    assert copy["timeFrom"] == "30s" and copy["hideTimeOverride"] is True
    assert {v["name"]: v["query"] for v in rack["templating"]["list"]} == {"site_lon": "-73.6", "site_lat": "45.5"}
    assert not re.search(r"https?://|//[a-z0-9-]+\.[a-z]{2,}/", RACK_BOARD.read_text()), "an outside URL"
    assert not [p for p in rack["panels"] if p.get("datasource", {}).get("uid") == "-- Dashboard --"], "no panel reads the map's answer"


def pins():
    return yaml.safe_load((ROLE / "defaults/main.yml").read_text())


def provisioning():
    values = pins()
    assert re.fullmatch(r"\d+\.\d+\.\d+", values["observability_echarts_plugin_version"])
    assert re.fullmatch(r"[0-9a-f]{64}", values["observability_echarts_plugin_sha256"])
    assert "# renovate: datasource=github-tags depName=grafana/business-charts" in (ROLE / "defaults/main.yml").read_text()
    tasks = {t["name"]: t for t in yaml.safe_load((ROLE / "tasks/main.yml").read_text())}
    download = tasks["Download the panel plugin and check its checksum"]["ansible.builtin.get_url"]
    assert download["checksum"] == "sha256:{{ observability_echarts_plugin_sha256 }}"
    assert "{{ observability_echarts_plugin_version }}" in download["url"] and download["url"].startswith("https://grafana.com/")
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    compose = yaml.safe_load(env.from_string((ROLE / "templates/compose.yml.j2").read_text()).render(**values))
    grafana = compose["services"]["grafana"]
    version = values["observability_echarts_plugin_version"]
    assert f"./plugins/{version}/{PLUGIN}:/var/lib/grafana/plugins/{PLUGIN}:ro" in grafana["volumes"]
    assert "./geo:/usr/share/grafana/public/homelab-geo:ro" in grafana["volumes"]
    # No installation by Grafana itself, and nothing weakened to load the plugin.
    settings = configparser.RawConfigParser()
    settings.read_string((ROLE / "templates/grafana.ini.j2").read_text().replace("{{", "").replace("}}", ""))
    text = (ROLE / "templates/grafana.ini.j2").read_text() + (ROLE / "templates/compose.yml.j2").read_text()
    for weakening in ("allow_loading_unsigned_plugins", "disable_sanitize_html", "GF_PLUGINS_", "GF_INSTALL_PLUGINS",
                      "GF_PANELS_", "anonymous"):
        assert weakening not in text, weakening


def unpacking():
    """The role's tasks that unpack the plugin, run here on stand-in archives: only a whole plugin gets the name the
    Compose project mounts."""
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    names = [t["name"] for t in tasks]
    steps = json.loads(json.dumps(tasks[names.index("Look for the unpacked panel plugin"):names.index("Unpack the panel plugin") + 1]))
    for task in steps[1]["block"]:
        for module in task.values():
            if isinstance(module, dict):
                module.pop("owner", None), module.pop("group", None)  # not root here
    with tempfile.TemporaryDirectory() as directory:
        top = Path(directory)
        (top / "downloads").mkdir()
        (top / "plugins").mkdir()
        play = top / "play.yml"
        play.write_text(yaml.safe_dump([{"hosts": "localhost", "gather_facts": False, "tasks": steps, "vars": {
            "observability_directory": str(top), "observability_echarts_plugin_version": "1.0.0"}}]))

        def run(*files):
            with zipfile.ZipFile(top / "downloads/volkovlabs-echarts-panel-1.0.0.zip", "w") as archive:
                for name in files:
                    archive.writestr(f"{PLUGIN}/{name}", "{}")
            ran = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", "localhost,", "-c", "local", str(play)],
                                 capture_output=True, text=True, env={**os.environ, "ANSIBLE_NOCOLOR": "1"})
            return ran.returncode, ran.stdout + ran.stderr, sorted(p.relative_to(top / "plugins").as_posix()
                                                                  for p in (top / "plugins").rglob("*"))

        code, output, left = run("plugin.json")
        assert code != 0 and "holds no" in output and left == [], (output, left)
        # A partial directory of an earlier attempt is replaced.
        (top / f"plugins/1.0.0/{PLUGIN}").mkdir(parents=True)
        (top / f"plugins/1.0.0/{PLUGIN}/plugin.json").write_text("partial")
        whole = ["1.0.0", f"1.0.0/{PLUGIN}", f"1.0.0/{PLUGIN}/module.js", f"1.0.0/{PLUGIN}/plugin.json"]
        code, output, left = run("plugin.json", "module.js")
        assert code == 0 and left == whole, (output, left)
        code, output, left = run("plugin.json", "module.js")
        assert code == 0 and "changed=0" in output and left == whole, (output, left)


def geometry():
    path = PANELS / "world-110m.geojson"
    world = json.loads(path.read_text())
    assert world["type"] == "FeatureCollection" and len(world["features"]) > 150
    assert path.stat().st_size < 300_000
    for feature in world["features"]:
        assert set(feature["properties"]) == {"name"} and feature["geometry"]["type"] == "MultiPolygon"
    spec = importlib.util.spec_from_file_location("panel_build", PANELS / "build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    assert build.board_text() == BOARD.read_text()
    assert build.board_text(RACK_BOARD, build.CODE) == RACK_BOARD.read_text()
    assert build.board_text(FIREWALL_BOARD, build.FIREWALL_CODE) == FIREWALL_BOARD.read_text()


def behaviour():
    node = shutil.which("node")
    if os.environ.get("SECURITY_MAP_SKIP_NODE") == "1":
        print("SKIPPED: the panel code's behaviour (SECURITY_MAP_SKIP_NODE=1)")
        return
    assert node, "node is not on PATH: install it, or set SECURITY_MAP_SKIP_NODE=1 to skip the panel code's behaviour"
    ran = subprocess.run([node, "-", str(PANELS / "security-map.js")], input=HARNESS, capture_output=True, text=True,
                         timeout=60)
    assert ran.returncode == 0 and ran.stdout.strip() == "ok", ran.stdout + ran.stderr
    ran = subprocess.run([node, "-", str(PANELS / "firewall-map.js")], input=FIREWALL_HARNESS, capture_output=True, text=True,
                         timeout=60)
    assert ran.returncode == 0 and ran.stdout.strip() == "ok", ran.stdout + ran.stderr
    print("PASS: the analysis map's code under Node: both shapes of an instant Loki query (a frame per series, a table) draw "
          "the same points and arcs (square-root sizes up to the cap, the busiest red, arcs from the 50 busiest), whole-world "
          "layout at any ratio and on resize, empty data, no location, other queries' frames, the site constants, a failing "
          "geometry, no name on any item, no timer")
    print("PASS: the panel's code under Node: replay by event time one interval behind whatever the screen's clock "
          "(ahead, behind, a clock stepping back), waiting for the map, late events spread, whole seconds spread, "
          "de-duplication across overlapping windows with bounded memory, no restart on refresh, merge, caps, hidden "
          "tab, resize, idle and stale states, no stopped or other version's state reused, nothing animating without "
          "events")


def main():
    dashboard()
    provisioning()
    unpacking()
    geometry()
    behaviour()
    print("PASS: the live map's plugin is pinned and verified, its dashboard holds the code from Git, asks no outside "
          "host and keeps to the field contract")


if __name__ == "__main__":
    main()
