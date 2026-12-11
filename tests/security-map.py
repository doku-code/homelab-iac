#!/usr/bin/env python3
"""The live map of the dashboard Security Operations: its plugin pin, what its files ask of Grafana and of the
network, and the behaviour of the panel's code run under Node on a synthetic Loki-shaped frame (documentation address
ranges, invented coordinates). No Grafana, browser or network: drawing is not exercised. A missing `node` fails the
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
let now = 1_000_000_000_000;
Date.now = () => now;
let tick = null;
global.setInterval = (fn) => { tick = fn; return 1; };
global.clearInterval = () => { tick = null; };
let fetched = [];
global.fetch = async (url) => { fetched.push(url); return { ok: true, status: 200, json: async () => ({}) }; };

const maps = {};
const echarts = { getMap: (n) => maps[n], registerMap: (n, g) => { maps[n] = g; } };
const chart = { calls: [], disposed: false, isDisposed() { return this.disposed; }, setOption(o) { this.calls.push(o); } };
const event = (name, ageMs, extra = {}) => ({
  ts: now - ageMs,
  line: `synthetic filterlog entry ${name}`,
  meta: { src_ip: '192.0.2.10', src_lat: '10.0', src_lon: '20.0', src_country: 'Nowhere', src_as_org: 'EXAMPLE', ...extra },
});
let runs = 0;
let previous = null;
const frames = (events, total) => [
  { refId: 'A', length: events.length, fields: [
    { name: 'labels', type: 'other', values: events.map((e) => ({ job: 'pfsense-filterlog', ...e.meta })) },
    { name: 'Time', type: 'time', values: events.map((e) => e.ts) },
    { name: 'Line', type: 'string', values: events.map((e) => e.line) },
    { name: 'tsNs', type: 'string', values: events.map((e) => `${e.ts}000000`) },
  ] },
  { refId: 'B', length: 1, fields: [{ name: 'Value', type: 'number', values: [total] }] },
];
const site = { '${site_lon}': '-73.6', '${site_lat}': '45.5' };
async function run(data) {
  const context = { panel: { chart, data }, grafana: { replaceVariables: (v) => site[v] }, echarts };
  const result = await new Function('context', code)(context);
  assert.equal(result.version, 2);
  assert.equal(result.notMerge, false);
  return result.option;
}
// A new query result; `run(previous)` is the plugin running the code again on the result it already had.
async function refresh(events, total = events.length) {
  runs += 1;
  previous = { series: frames(events, total), request: { requestId: `Q${runs}` }, timeRange: { from: new Date(now - 300000), to: new Date(now) } };
  return run(previous);
}
const series = (option, id) => (option.series || []).find((s) => s.id === id);
const counts = () => Object.fromEntries([...chart.secopsState.trails].map(([k, t]) => [k, t.count]));
const idle = (option) => option.graphic.find((g) => g.id === 'idle').style.text;

(async () => {
  // First result: only what is recent is animated, old events of the window are not replayed.
  const old = event('old', 120000, { src_lat: '-30.0', src_lon: '40.0' });
  const a = event('a', 3000);
  let option = await refresh([a, old], 2);
  assert.deepEqual(counts(), { '20.0,10.0': 1 });
  assert.deepEqual(series(option, 'trails').data[0].coords, [[20, 10], [-73.6, 45.5]]);
  assert.deepEqual(series(option, 'site').data, [{ value: [-73.6, 45.5] }]);
  assert.equal(chart.secopsState.latencyMs, null);
  assert.deepEqual(fetched, ['/public/homelab-geo/world-110m.geojson']);
  assert.match(option.title.text, /Window 5 min: 2 blocked inbound events/);

  // The same window again: nothing is new, and the running animations are not set again.
  now += 5000;
  option = await refresh([a, old], 2);
  assert.deepEqual(counts(), { '20.0,10.0': 1 });
  assert.equal(option.series, undefined);
  assert.equal(fetched.length, 1);

  // New entries are counted, the overlap is not; the same entry twice in one result is one event, as Loki keeps it.
  const b = event('b', 1000);
  option = await refresh([b, b, event('c', 1000), a, old], 4);
  assert.deepEqual(counts(), { '20.0,10.0': 3 });
  assert.equal(series(option, 'sources').data[0].label.formatter, '3');
  assert.equal(series(option, 'trails').data[0].lineStyle.color, '#ff4d4f');
  assert.equal(chart.secopsState.latencyMs, 1000);
  option = await refresh([b, event('c', 1000), a, old], 4);
  assert.deepEqual(counts(), { '20.0,10.0': 3 });
  option = await refresh([event('d', 1000), b, event('c', 1000), a, old], 5);
  assert.deepEqual(counts(), { '20.0,10.0': 4 });

  // The same result run again later is not a refresh: the time of the last one stays.
  const refreshedAt = chart.secopsState.refreshedAt;
  now += 7000;
  option = await run(previous);
  assert.equal(chart.secopsState.refreshedAt, refreshedAt);
  assert.match(option.title.subtext, /\(7 s ago\)/);
  now -= 7000;

  // An entry well before the newest one seen is not animated; one of the same moment, arriving late, is.
  const late = event('late', 60000, { src_lat: '1.0', src_lon: '2.0' });
  const same = event('same-second', 1000, { src_lat: '1.0', src_lon: '2.0' });
  await refresh([same, late, b], 7);
  assert.equal(counts()['2.0,1.0'], 1);

  // No location: counted, never drawn.
  option = await refresh([event('nowhere', 0, { src_lat: undefined, src_lon: undefined })], 8);
  assert.equal(Object.keys(counts()).length, 2);
  assert.match(option.title.text, /without location, last refresh: 1/);

  // No item carries a name, and what comes from outside is escaped in the tooltip.
  now += 100;
  option = await refresh([event('evil', 0, { src_as_org: '<img src=x onerror=alert(1)>' })], 9);
  for (const s of chart.calls.concat([option]).flatMap((o) => o.series || [])) {
    for (const item of s.data) assert.equal(item.name, undefined);
  }
  const first = await (async () => { chart.secopsState.signature = null; return refresh([], 9); })();
  const html = first.tooltip.formatter({ seriesId: 'trails', data: { id: '20.0,10.0' } });
  assert(html.includes('&lt;img') && !html.includes('<img'), html);

  // A burst from many places: the animations are capped, the rest is counted.
  now += 30000;
  tick();
  assert.deepEqual(counts(), {});
  const burst = Array.from({ length: 90 }, (_, i) => event(`burst-${i}`, 0, { src_lat: String(i - 45), src_lon: String(i) }));
  option = await refresh(burst, 5000);
  assert.equal(series(option, 'trails').data.length, 60);
  assert.match(option.title.text, /sources animated: 60 \(\+30 not drawn\)/);
  assert.match(option.title.text, /: 5000 blocked inbound events/);

  // Result cut by the line limit: said so.
  const many = Array.from({ length: 500 }, (_, i) => event(`many-${i}`, 0));
  assert.match((await refresh(many, 900)).title.text, /result truncated/);

  // No data arriving: the trajectories expire by the panel's own clock, and it says it is not live.
  now += 21000;
  chart.calls.length = 0;
  tick();
  const last = chart.calls.at(-1);
  assert.deepEqual(series(last, 'trails').data, []);
  assert.match(idle(last), /No successful refresh for 21 s/);

  // Data again, without events: the idle state.
  option = await refresh([], 0);
  assert.match(idle(option), /^Idle: no new blocked inbound events/);

  // A disposed chart stops the clock.
  chart.disposed = true;
  tick();
  assert.equal(tick, null);
  console.log('ok');
})().catch((error) => { console.error(error); process.exit(1); });
"""


def dashboard():
    board = json.loads(BOARD.read_text())
    assert board["uid"] == "security-operations" and board["refresh"] == "5s"
    (panel,) = [p for p in board["panels"] if p["type"] == PLUGIN]
    assert panel["gridPos"]["w"] == 24 and panel["timeFrom"] == "5m"
    assert panel["pluginVersion"] == pins()["observability_echarts_plugin_version"]
    options = panel["options"]
    assert (options["renderer"], options["map"], options["editorMode"]) == ("canvas", "none", "code"), "no map provider"
    code = (PANELS / "security-map.js").read_text()
    assert options["getOption"] == code, "run services/observability/panels/build.py"
    constants = {v["name"]: v for v in board["templating"]["list"] if v["type"] == "constant"}
    assert (constants["site_lon"]["query"], constants["site_lat"]["query"]) == ("-73.6", "45.5"), "the approximate default"
    assert "illustrative" in panel["description"] and "approximate" in panel["description"] and "illustrative" in code

    # Nothing outside Grafana is asked for when the dashboard is viewed. The DB-IP attribution (#406) is a link the
    # viewer may follow, not a request: the one exception, exactly this text (tests/security-dashboards.py).
    attribution = "Locations: [IP Geolocation by DB-IP](https://db-ip.com) (CC BY 4.0), looked up on the observability VM."
    assert not re.search(r"https?://|//[a-z0-9-]+\.[a-z]{2,}/", BOARD.read_text().replace(attribution, "")), "an outside URL"
    assert re.findall(r"fetch\(([^)]*)\)", code) == ["CONFIG.mapUrl"] and "mapUrl: '/public/homelab-geo/" in code
    assert not re.search(r"\bname:", code), "a data item with a name reaches the built-in tooltip (GHSA-fgmj-fm8m-jvvx)"
    assert "innerHTML" not in code and "formatter: (params) => tooltip(state, params)" in code

    # The queries and the code keep to the field contract.
    (logs, count) = panel["targets"]
    selector = logs["expr"]
    assert set(re.findall(r"(\w+)\s*=~?", selector)) <= LABELS and 'job="pfsense-filterlog"' in selector
    assert 'zone="wan"' in selector and 'action=~"block|reject"' in selector and 'direction="in"' in selector
    assert count["expr"] == f"sum(count_over_time({selector} [$__range]))" and count["queryType"] == "instant"
    assert logs["maxLines"] == int(re.search(r"maxLines: (\d+)", code).group(1))
    # The plugin runs no code while the query fails, so a panel of Grafana's own, above the map, says "not live". With
    # `or vector(0)` an answer without events is 0, and only no answer leaves it without a value.
    (strip,) = [p for p in board["panels"] if p["title"] == "Live map source"]
    assert strip["gridPos"]["y"] < panel["gridPos"]["y"] and strip["timeFrom"] == "5m"
    assert strip["fieldConfig"]["defaults"]["noValue"].startswith("NOT LIVE")
    assert [t["expr"] for t in strip["targets"]] == [count["expr"] + " or vector(0)"]
    assert set(re.findall(r"meta\.(\w+)", code)) <= METADATA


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
    print("PASS: the panel's code under Node: de-duplication without merging repeats, expiry, cap, true count, stale "
          "and idle states, escaped tooltip")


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
