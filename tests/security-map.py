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
global.fetch = async (url) => { fetched.push(url); return { ok: true, status: 200, json: async () => ({}) }; };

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
const maps = {};
const echarts = { getMap: (n) => maps[n], registerMap: (n, g) => { maps[n] = g; }, graphic };
const zrRoots = [];
const chart = {
  disposed: false, connected: true, options: [],
  isDisposed() { return this.disposed; },
  getDom() { return { isConnected: this.connected }; },
  getZr() { return { add: (el) => zrRoots.push(el) }; },
  getWidth() { return width; },
  getHeight() { return width / 2; },
  convertToPixel(finder, [lon, lat]) {
    assert.deepEqual(finder, { geoIndex: 0 });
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
async function run(data) {
  const context = { panel: { chart, data }, grafana: { replaceVariables: (v) => site[v] }, echarts };
  const result = await new Function('context', code)(context);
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
const layerArcs = () => S().layer.children.filter((c) => c.shape && 'percent' in c.shape);
const statusLine = () => S().statusText.style.text;
const centerLine = () => S().center.style.text;

(async () => {
  // ---- First answer: the map and the site are set, nothing is drawn before the plugin has set them. ----
  const t0 = now;
  const history = event('history', t0 - 29000); // its moment (t0 + 15 s - 29 s) passed more than 10 s ago
  const a = event('a', t0 - 12000); // moment t0 + 3 s
  const b = event('b', t0 - 9000, { src_lat: '-30.0', src_lon: '40.0' }); // moment t0 + 6 s
  const due = event('due', t0 - 16000, { src_lat: '50.0', src_lon: '0.0' }); // moment passed 1 s ago: drawn at once
  let option = await refresh([b, a, due, history]);
  assert.deepEqual(fetched, ['/public/homelab-geo/world-110m.geojson']);
  assert.equal(option.geo.map, 'homelab-world');
  assert.deepEqual(option.series.map((s) => [s.id, s.type, s.data]), [['site', 'scatter', [{ value: [-73.6, 45.5] }]]]);
  assert.deepEqual(option.tooltip, { show: false });
  assert.equal(launched(), 0, 'nothing drawn while the option is not set');
  assert.equal(zrRoots.length, 1, 'one layer, added once');
  assert.equal(S().queue.length, 3, 'history before the page opened is not replayed');
  assert.equal(S().counts.late.length, 0, 'and not counted as late');
  advance(0);
  assert.equal(launched(), 1, 'what is due is drawn once the plugin has set the option');
  advance(2000);

  // ---- Replay by event time: each arc at its own time plus the refresh and the margin (15 s). ----
  advanceTo(t0 + 2999);
  assert.equal(launched(), 1);
  advanceTo(t0 + 3000);
  assert.equal(launched(), 2, 'a at its moment');
  const arcA = S().inFlight[0];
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
  advanceTo(t0 + 6000);
  assert.equal(launched(), 3, 'b at its moment');
  advance(2000);
  assert.equal(S().inFlight.length, 0, 'faded and removed');
  assert.equal(layerArcs().length, 0, 'no element left');
  assert.deepEqual(S().layer.children.map((c) => c.style.text !== undefined), [true, true], 'only the status texts');

  // ---- Nothing arrives: nothing animates, no timer but the status clock. ----
  animateCalls = 0;
  await refresh([b, a, history]);
  advance(9000);
  assert.equal(animateCalls, 0, 'an answer without new events animates nothing');
  assert.equal(anims.length, 0);
  assert.deepEqual(timers.map((t) => !!t.every), [true], 'only the one-second status clock');

  // ---- Overlapping windows and arcs in flight: a refresh never restarts them. ----
  const t1 = now;
  const c = event('c', t1 - 14500);
  await refresh([c, b, a]);
  advance(600);
  assert.equal(S().inFlight.length, 1);
  const arcC = S().inFlight[0];
  const percent = arcC.curve.shape.percent;
  animateCalls = 0;
  const d = event('d', t1 - 5000);
  await refresh([d, c, b, a]);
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
  assert.equal(launched(), 5);

  // ---- Whole-second stamps: the events of one second are spread over it. ----
  const t2 = now - (now % 1000);
  now = t2;
  const second = t2 - 14000;
  const four = ['p', 'q', 'r', 's'].map((n, i) => event(n, second, { src_ip: `198.51.100.${i}` }));
  await refresh(four);
  const dues = S().queue.map((item) => item.due - S().queue[0].due);
  assert.deepEqual(dues, [0, 250, 500, 750]);

  // ---- Merge: the same source, port and protocol within a second is one arc, counted as merged. ----
  advance(20000);
  const merged0 = S().counts.merged.length;
  const t3 = now;
  const same = (n, port = '22', ts = t3 - 14000) => event(n, ts, { src_ip: '203.0.113.5', dst_port: port });
  await refresh([same('m1'), same('m2'), same('m3', '23'), same('m4', '22', t3 - 12000)]);
  assert.equal(S().counts.merged.length - merged0, 1, 'm2 merged into m1');
  assert.equal(S().queue.length, 3, 'another port, or two seconds apart: separate arcs');
  assert.equal(S().queue[0].weight, 2);
  // An identical event arriving with the next answer (a late entry of the same second) merges too.
  await refresh([same('m5'), same('m1'), same('m2'), same('m3', '23'), same('m4', '22', t3 - 12000)]);
  assert.equal(S().counts.merged.length - merged0, 2);
  advance(20000);

  // ---- Burst: the arcs in flight are capped, the oldest removed, what was not drawn is counted and said. ----
  const t4 = now - (now % 1000);
  now = t4;
  const burst = Array.from({ length: 200 }, (_, i) => event(`burst-${i}`, t4 - 14000, { src_ip: `10.0.${i >> 8}.${i & 255}`, src_lat: String((i % 160) - 80), src_lon: String(i - 100) }));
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

  // ---- No location: counted, never drawn. Truncated answers: said. ----
  const many = Array.from({ length: 300 }, (_, i) => event(`many-${i}`, now - 25000 - i, { src_lat: undefined, src_lon: undefined }));
  await refresh(many);
  advance(1000);
  assert.match(statusLine(), /300 without location/);
  assert.match(statusLine(), /answer cut at 300 lines/);
  assert.match(statusLine(), /replayed ~\d+ s behind the firewall/);

  // ---- A hidden tab launches nothing and replays no backlog when shown again. ----
  advance(60000);
  const before = launched();
  const lateBefore = S().counts.late.length;
  document.hidden = true;
  const t5 = now;
  await refresh(Array.from({ length: 5 }, (_, i) => event(`hidden-${i}`, t5 - 14000 + i * 1000, { src_ip: `198.51.100.${50 + i}` })));
  advance(60000);
  assert.equal(launched(), before, 'nothing drawn while hidden');
  document.hidden = false;
  listeners.visibilitychange();
  advance(100);
  assert.equal(launched(), before, 'nothing of the backlog drawn');
  assert.equal(S().counts.late.length - lateBefore, 5, 'and counted as late');

  // ---- A slower refresh: the replay delay follows the observed interval (median of the last five). ----
  for (let i = 0; i < 5; i++) { advance(30000); await refresh([]); }
  assert.match(statusLine(), /replayed ~35 s behind/);
  const t6 = now;
  await refresh([event('slow', t6 - 20000, { src_ip: '198.51.100.99' })]);
  assert.equal(S().queue[0].due, t6 - 20000 + 35000);
  advance(30000);
  for (let i = 0; i < 5; i++) { advance(10000); await refresh([]); }

  // ---- Resize: arcs in flight are re-projected within a second. ----
  const t7 = now;
  await refresh([event('resize', t7 - 14000, { src_ip: '198.51.100.100' })]);
  advance(1100);
  const arcR = S().inFlight[0];
  assert(arcR && arcR.curve.shape.percent < 1);
  const x1 = arcR.curve.shape.x1;
  width = 500;
  advance(1000);
  assert.equal(arcR.curve.shape.x1, x1 / 2, 're-projected');
  assert.equal(S().center.x, 250);
  advance(3000);

  // ---- Idle, then not live. ----
  advance(60000);
  await refresh([]);
  advance(1000);
  assert.match(centerLine(), /^Idle: no blocked inbound attempt/);
  advance(31000);
  assert.match(centerLine(), /^No successful refresh for 3[12] s: this is not live$/);
  assert.equal(S().center.style.fill, '#ff4d4f');

  // ---- Nothing from outside reaches HTML: no name on any item, the tooltip is off, the texts are canvas text. ----
  for (const o of chart.options) {
    for (const s of o.series) for (const item of s.data) assert.equal(item.name, undefined);
    assert.equal(o.tooltip.show, false);
  }

  // ---- A panel that is gone stops its clock and its listener. ----
  chart.connected = false;
  advance(1000);
  assert.equal(S().stopped, true);
  assert.equal(timers.length, 0);
  assert.equal(listeners.visibilitychange, undefined);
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
    assert panel["gridPos"]["w"] >= 16 and panel["gridPos"]["h"] >= 18, "the map takes most of the screen"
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
    for looping in ("effect:", "trailLength", "rippleEffect", "effectScatter", "type: 'lines'", "setOption", "loop: true"):
        assert looping not in code, looping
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


def behaviour():
    node = shutil.which("node")
    if os.environ.get("SECURITY_MAP_SKIP_NODE") == "1":
        print("SKIPPED: the panel code's behaviour (SECURITY_MAP_SKIP_NODE=1)")
        return
    assert node, "node is not on PATH: install it, or set SECURITY_MAP_SKIP_NODE=1 to skip the panel code's behaviour"
    ran = subprocess.run([node, "-", str(PANELS / "security-map.js")], input=HARNESS, capture_output=True, text=True,
                         timeout=60)
    assert ran.returncode == 0 and ran.stdout.strip() == "ok", ran.stdout + ran.stderr
    print("PASS: the panel's code under Node: replay by event time one interval behind, whole seconds spread, "
          "de-duplication across overlapping windows, no restart on refresh, merge, cap, hidden tab, resize, idle and "
          "stale states, nothing animating without events")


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
