// Firewall Analytics, the map of the selected filters and range: the code of the Business Charts panel
// (volkovlabs-echarts-panel).
//
// This file is the source. `services/observability/panels/build.py` copies it verbatim into the panel's
// `options.getOption` of services/observability/dashboards/Security/firewall-analytics.json; edit here, never there.
// The plugin (7.3.0) runs it as the body of `new Function('context', code)` at each query result.
//
// It is an analysis view, not a live one: the panel's query counts the events of the dashboard's filters over its
// range, by approximate location (topk 300, instant). The answer is drawn once, as ECharts series, without any
// animation: a point per location sized by its events (a square-root scale up to a cap), and static curved arcs from the
// busiest locations to the site, their width and opacity by events; amber, red for the busiest. The map is the one of
// Security Operations (security-map.js): the same geometry, colours, site marker and whole-world fit at any panel ratio.
//
// No data item has a `name` and the built-in tooltip is off: the bundled ECharts 5.6.0 writes an item's name into the
// page unescaped (GHSA-fgmj-fm8m-jvvx). The status line is drawn on the canvas, never as HTML.

const CONFIG = {
  maxArcs: 50, // the busiest locations that get an arc to the site
  redTop: 5, // the busiest locations drawn red instead of amber
  pointMin: 4, // the smallest point, in pixels
  pointMax: 26, // the cap: the busiest location's point (a square-root scale between)
  arcMin: 0.8, // an arc's width for the least busy of the drawn ones, in pixels
  arcMax: 3, // and for the busiest
  curveness: 0.25,
  maxLocations: 300, // the query's topk: that many locations means the answer was cut
  mapTop: 36, // room above the map for the status line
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

const read = (field, i) => (field.values.get ? field.values.get(i) : field.values[i]);
const number = (value) => (value === null || value === undefined || value === '' ? NaN : Number(value));
const valid = (lon, lat) => Number.isFinite(lon) && Number.isFinite(lat) && Math.abs(lat) <= 90 && Math.abs(lon) <= 180;

// The locations of query A: [{ coord: [lon, lat], events }], the busiest first, and the events that had no location.
// An instant Loki query reaches the panel in one of two shapes: one frame per series, the labels on its value field, or
// one table frame with a column per label.
function parseLocations(series) {
  const places = new Map();
  let unlocated = 0;
  const add = (lon, lat, events) => {
    if (!Number.isFinite(events) || events <= 0) return;
    if (!valid(lon, lat)) {
      unlocated += events;
      return;
    }
    const key = `${lon.toFixed(2)},${lat.toFixed(2)}`;
    const place = places.get(key);
    if (place) place.events += events;
    else places.set(key, { coord: [lon, lat], events });
  };
  for (const frame of series.filter((s) => s.refId === undefined || s.refId === 'A')) {
    const fields = frame.fields || [];
    const column = (...names) => fields.find((f) => names.includes(f.name));
    const lat = column('src_lat', 'latitude');
    const lon = column('src_lon', 'longitude');
    const values = fields.filter((f) => f.type === 'number' && f !== lat && f !== lon);
    if (lat && lon) {
      // A table: a row per location.
      const events = column('events', 'Value #A', 'Value') || values[0];
      if (!events) continue;
      for (let i = 0; i < frame.length; i++) add(number(read(lon, i)), number(read(lat, i)), number(read(events, i)));
      continue;
    }
    // A series per location: the labels on the value field; an instant query has one row, the last is the count.
    for (const field of values) {
      const labels = field.labels || {};
      if (labels.src_lat === undefined && labels.src_lon === undefined) continue;
      if (frame.length > 0) add(number(labels.src_lon), number(labels.src_lat), number(read(field, frame.length - 1)));
    }
  }
  const list = [...places.values()].sort((a, b) => b.events - a.events);
  return { list, unlocated };
}

function siteCoord() {
  const value = (variable, fallback) => {
    const number = parseFloat(context.grafana.replaceVariables('${' + variable + '}'));
    return Number.isFinite(number) ? number : fallback;
  };
  return [value('site_lon', CONFIG.site[0]), value('site_lat', CONFIG.site[1])];
}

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

// The whole world, centred, in the room the panel leaves between the status line and the caption, at any ratio of
// width to height: the largest map of the world's own proportions that fits, the bands left over shared evenly.
function geoLayout(width, height, aspect) {
  const room = height - CONFIG.mapTop - CONFIG.mapBottom;
  if (!(width > 0) || !(room > 0)) return { top: CONFIG.mapTop, bottom: CONFIG.mapBottom };
  const mapWidth = Math.min(width, room * aspect) * CONFIG.mapFit;
  const size = aspect >= 1 ? mapWidth : mapWidth / aspect; // ECharts' layoutSize: the longer side
  return { layoutCenter: [width / 2, CONFIG.mapTop + room / 2], layoutSize: size };
}

const stamp = (time) => {
  const date = new Date(time);
  return Number.isNaN(date.getTime()) ? '?' : date.toLocaleString();
};

function statusText(found, range) {
  const events = found.list.reduce((sum, place) => sum + place.events, 0);
  const span = `${stamp(range.from)} to ${stamp(range.to)}`;
  const missing = found.unlocated ? `  ·  ${found.unlocated} without location` : '';
  if (!found.list.length) return `No event with a location for these filters  ·  ${span}${missing}`;
  const shown = Math.min(CONFIG.maxArcs, found.list.length);
  return `${events} events at ${found.list.length} locations` +
    (found.list.length >= CONFIG.maxLocations ? ` (the ${CONFIG.maxLocations} busiest)` : '') +
    `  ·  arcs from the ${shown} busiest  ·  ${span}${missing}`;
}

// One option per answer: the same answer gives the same picture. Nothing moves.
function option(found, site, size, aspect, range) {
  const top = found.list.length ? found.list[0].events : 1;
  const share = (events) => Math.sqrt(events / top);
  const color = (rank) => (rank < CONFIG.redTop ? COLOR.red : COLOR.amber);
  const points = found.list.map((place, rank) => ({
    value: [place.coord[0], place.coord[1], place.events],
    symbolSize: Math.min(CONFIG.pointMax, CONFIG.pointMin + (CONFIG.pointMax - CONFIG.pointMin) * share(place.events)),
    itemStyle: { color: color(rank), opacity: 0.7 },
  }));
  const arcs = found.list.slice(0, CONFIG.maxArcs).map((place, rank) => ({
    coords: [place.coord, site],
    lineStyle: {
      color: color(rank),
      width: CONFIG.arcMin + (CONFIG.arcMax - CONFIG.arcMin) * share(place.events),
      opacity: 0.25 + 0.55 * share(place.events),
    },
  }));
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
    series: [
      {
        id: 'arcs',
        type: 'lines',
        coordinateSystem: 'geo',
        silent: true,
        lineStyle: { curveness: CONFIG.curveness },
        data: arcs,
      },
      {
        id: 'locations',
        type: 'scatter',
        coordinateSystem: 'geo',
        silent: true,
        data: points,
      },
      {
        id: 'site',
        type: 'scatter',
        coordinateSystem: 'geo',
        silent: true,
        symbolSize: 9,
        itemStyle: { color: COLOR.site, shadowBlur: 12, shadowColor: COLOR.site },
        data: [{ value: site }],
      },
    ],
    graphic: [
      {
        id: 'status', type: 'text', left: 12, top: 8, silent: true,
        style: { text: statusText(found, range), fill: COLOR.text, font: `15px ${FONT}` },
      },
      {
        id: 'caption', type: 'text', left: 12, bottom: 6, silent: true,
        style: { text: 'Arcs are illustrative, not the route the packets took; locations are approximate (GeoIP).', fill: COLOR.muted, font: `12px ${FONT}` },
      },
    ],
  };
}

// The plugin sets the option again only with the next answer: a panel resized in between is laid out here, for the new
// size (the same call as the one Security Operations' map makes). One observer per chart; a detached chart ends it.
function follow(aspect) {
  if (chart.firewallMapObserver) chart.firewallMapObserver.disconnect();
  if (typeof ResizeObserver === 'undefined') return;
  let size = [chart.getWidth(), chart.getHeight()];
  const observer = new ResizeObserver(() => {
    if (chart.isDisposed() || (chart.getDom() && chart.getDom().isConnected === false)) {
      observer.disconnect();
      return;
    }
    const now = [chart.getWidth(), chart.getHeight()];
    if (now[0] === size[0] && now[1] === size[1]) return;
    size = now;
    chart.setOption({ geo: geoLayout(now[0], now[1], aspect) });
  });
  observer.observe(chart.getDom());
  chart.firewallMapObserver = observer;
}

async function run() {
  if (!echarts.getMap(CONFIG.mapName)) {
    const response = await fetch(CONFIG.mapUrl);
    if (!response.ok) throw new Error(`World geometry: ${CONFIG.mapUrl} answered ${response.status}`);
    echarts.registerMap(CONFIG.mapName, await response.json());
  }
  const aspect = worldAspect();
  follow(aspect);
  const range = { from: data.timeRange.from.valueOf(), to: data.timeRange.to.valueOf() };
  const found = parseLocations(data.series || []);
  return { version: 2, notMerge: false, option: option(found, siteCoord(), [chart.getWidth(), chart.getHeight()], aspect, range) };
}

return run();
