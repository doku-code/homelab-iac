// Topology views: the code of the Business Charts panel (volkovlabs-echarts-panel) on the dashboards of the folder
// Topology (work package #463; design docs/architecture/topology-in-grafana.md, "Visualization"; guide
// docs/guides/topology-views.md).
//
// This file is the source. `services/observability/panels/build.py` copies it into the panel's `options.getOption`
// of each dashboard of services/observability/dashboards/Topology/, after one line that names the view
// (`const VIEW = 'l2';`); edit here, never there. The plugin (7.3.0) runs it as the body of
// `new Function('context', code)` at each query result.
//
// What it reads: the topology model only (scripts/topology-model.py), four instant queries of the panel:
//   A tlast_over_time(homelab_topology_node_info[7d])            each entity's label set and when it was last pushed
//   B tlast_over_time(homelab_topology_edge_info[7d])            each link's, likewise
//   C last_over_time(homelab_topology_last_seen_timestamp_seconds[7d])   when each one's evidence was last seen
//   D last_over_time(homelab_topology_snapshot_timestamp_seconds[7d])    when the model was last pushed
// Seven days back: a failed run empties nothing; an entity whose label set changed keeps its newest one.
//
// How it draws. ECharts `graph`, `layout: 'none'`: every position is computed here, a pure function of the set of
// ids, the view's configuration (VIEWS) and the panel's size. Entities sit in cells of a fixed size; a container (a
// device holding its ports, a host its guests, a prefix its members, Garage its buckets) is a box whose columns are
// fixed by the view and whose rows always leave one cell free, so one more entity changes only its own box. Tiers go
// left to right; the boxes of a tier stack in columns, and the column height is the one that lets the whole drawing
// be largest in the panel. Two invisible anchors at the panel's corners make ECharts' view keep these pixels as they
// are. Nothing moves at a refresh unless the model changed; zoom and pan are kept (the option never sets them).
//
// Safety (GHSA-fgmj-fm8m-jvvx, the Business Charts reference): no data item has a `name`; the tooltip is this code's
// own formatter and escapes everything it shows; labels are canvas text from a label formatter.

const CONFIG = {
  staleSeconds: 2700, // evidence older than this (three runs of the inventory job) is drawn stale
  snapshotStaleSeconds: 3600, // a model older than this: the banner (and the alert TopologyModelStale)
  cell: [150, 62], // an entity's cell, in layout units: icon above, name below
  icon: 24, // the icon's size in layout units
  pad: 10, // inside a box
  header: 22, // a box's title band
  gap: [46, 14], // between tiers and columns, between boxes of a column
  margin: [12, 58, 12, 12], // top (the legend and the banner), right, bottom, left, in pixels
  maxScale: 1.4, // a sparse view is not blown up beyond this
  zoom: [1, 5], // the wheel's limits
  font: 11,
};

// Per view: which entities and links it shows, its tiers, its containers and their columns, and what the layer lacks.
const VIEWS = {
  overview: { title: 'Infrastructure overview', kinds: ['device', 'vm'], links: ['cable'], collapseCables: true,
    containers: { hosts: 2 }, tiers: ['edge', 'switch', 'hosts', 'unplaced'] },
  l2: { title: 'Physical network (L2)', kinds: ['device', 'port'], links: ['cable'],
    containers: { ports: 1, switchPorts: 2 }, tiers: ['edge', 'switch', 'hosts'] },
  l3: { title: 'Logical network (L3)', kinds: ['prefix', 'device', 'vm'], links: [],
    containers: { prefixes: 4 }, tiers: ['prefixes', 'outside'] },
  workloads: { title: 'Workloads and virtualization', kinds: ['device', 'vm'], links: [],
    containers: { hosts: 3 }, tiers: ['hosts', 'unplaced'] },
  applications: { title: 'Application dependencies', kinds: ['service', 'bucket', 'vm'], links: ['route', 'uses'],
    containers: { buckets: 2 }, tiers: ['consumers', 'backends', 'data'] },
};

const COLOR = {
  device: '#4fc3f7', port: '#90a4ae', vm: '#81c784', prefix: '#b39ddb', service: '#ffb74d', bucket: '#f48fb1',
  box: 'rgba(255,255,255,0.035)', boxBorder: '#3a3f47', text: '#d8d9da', muted: '#8e939c', stale: '#6b7078',
  banner: '#ff4d4f', link: '#9fb3c8',
};
const FONT = 'sans-serif';

// One icon set (SVG paths in a 0..24 box), drawn as `path://`.
const ICON = {
  router: 'M12 2a10 10 0 1 0 0 20a10 10 0 1 0 0-20zM7 11h10v2H7zM11 7h2v10h-2z',
  switch: 'M2 7h20v10H2zM5 10h2v2H5zM9 10h2v2H9zM13 10h2v2h-2zM17 10h2v2h-2z',
  server: 'M4 3h16v5H4zM4 10h16v5H4zM4 17h16v4H4zM6 5h2v1H6zM6 12h2v1H6z',
  nas: 'M5 2h14v20H5zM8 5h8v2H8zM8 9h8v2H8zM8 13h8v2H8zM11 18h2v2h-2z',
  ap: 'M12 13a2 2 0 1 0 0 4a2 2 0 1 0 0-4zM6 10a8 8 0 0 1 12 0l-1.5 1.3a6 6 0 0 0-9 0zM3 7a12 12 0 0 1 18 0l-1.5 1.3a10 10 0 0 0-15 0z',
  device: 'M3 5h18v12H3zM8 19h8v2H8z',
  port: 'M4 6h16v12H4zM8 10h8v6H8z',
  vm: 'M3 4h18v14H3zM5 6v10h14V6zM9 20h6v2H9z',
  service: 'M12 2l9 5v10l-9 5l-9-5V7z',
  database: 'M12 2c5 0 8 1.5 8 3v14c0 1.5-3 3-8 3s-8-1.5-8-3V5c0-1.5 3-3 8-3zM4 9c0 1.5 3 3 8 3s8-1.5 8-3',
  bucket: 'M4 5h16l-2 16H6zM4 5c0-1.5 3.5-2.5 8-2.5s8 1 8 2.5',
};
const ROLE_ICON = { router: 'router', firewall: 'router', switch: 'switch', hypervisor: 'server', nas: 'nas',
  'access-point': 'ap', 'backup-server': 'server' };

const chart = context.panel.chart;
const data = context.panel.data;
const VIEW_NAME = typeof VIEW === 'string' ? VIEW : 'overview';
const view = VIEWS[VIEW_NAME] || VIEWS.overview;

const read = (field, i) => (field.values.get ? field.values.get(i) : field.values[i]);
const escape = (text) => String(text).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// The last value and the labels of every series of one query.
function samples(refId) {
  const out = [];
  for (const frame of (data.series || []).filter((s) => s.refId === refId)) {
    for (const field of frame.fields) {
      if (!field.labels || field.type === 'time' || field.name === 'Time') continue;
      const n = field.values.length !== undefined ? field.values.length : frame.length;
      if (!n) continue;
      const value = Number(read(field, n - 1));
      if (Number.isFinite(value)) out.push({ labels: field.labels, value });
    }
  }
  return out;
}

// The model: per id the label set pushed last, the time its evidence was last seen, the model's own time.
function model() {
  const newest = (items) => {
    const byId = new Map();
    for (const item of items) {
      const id = item.labels.id;
      if (!id) continue;
      const kept = byId.get(id);
      if (!kept || item.value > kept.value || (item.value === kept.value && JSON.stringify(item.labels) < JSON.stringify(kept.labels))) byId.set(id, item);
    }
    return new Map([...byId].map(([id, item]) => [id, item.labels]));
  };
  const seen = new Map(samples('C').map((s) => [s.labels.id, s.value]));
  const snapshot = Math.max(-Infinity, ...samples('D').map((s) => s.value));
  return { nodes: newest(samples('A')), edges: newest(samples('B')), seen, snapshot };
}

const byId = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

// The groups of the view: {key, tier, box: entity id or null, title, cols, children: [display items]}.
// A display item is {key (unique in the drawing), id (the model's entity)}.
function groups(m) {
  const nodes = m.nodes;
  const kind = (id) => (nodes.get(id) || {}).kind;
  const role = (id) => (nodes.get(id) || {}).group || '';
  const edges = [...m.edges.values()];
  const out = [];
  const single = (tier, id) => out.push({ key: id, tier, box: null, cols: 1, children: [{ key: id, id }] });
  const box = (tier, key, entity, title, cols, children) =>
    out.push({ key, tier, box: entity, title, cols, children: children.sort(byId).map((id) => ({ key: entity ? `${key}|${id}` : id, id })) });
  const deviceTier = (id) => (['router', 'firewall'].includes(role(id)) ? 'edge' : role(id) === 'switch' ? 'switch' : 'hosts');
  const ids = (k) => [...nodes.keys()].filter((id) => kind(id) === k).sort(byId);
  const containsTo = (source, k) => edges.filter((e) => e.kind === 'contains' && e.source === source && kind(e.target) === k).map((e) => e.target);

  if (VIEW_NAME === 'l2') {
    for (const id of ids('device')) {
      const ports = containsTo(id, 'port');
      out.push({ key: id, tier: deviceTier(id), box: id, title: nodes.get(id).name, cols: role(id) === 'switch' ? view.containers.switchPorts : view.containers.ports,
        children: ports.sort(byId).map((p) => ({ key: p, id: p })) });
    }
  } else if (VIEW_NAME === 'workloads' || VIEW_NAME === 'overview') {
    const placed = new Set();
    for (const id of ids('device')) {
      const guests = containsTo(id, 'vm');
      guests.forEach((g) => placed.add(g));
      if (VIEW_NAME === 'workloads' && !guests.length && role(id) !== 'hypervisor') continue;
      if (VIEW_NAME === 'overview' && !guests.length && role(id) !== 'hypervisor') { single(deviceTier(id), id); continue; }
      out.push({ key: id, tier: VIEW_NAME === 'overview' ? deviceTier(id) : 'hosts', box: id, title: nodes.get(id).name, cols: view.containers.hosts,
        children: guests.sort(byId).map((g) => ({ key: g, id: g })) });
    }
    const orphans = ids('vm').filter((id) => !placed.has(id));
    if (orphans.length) box('unplaced', 'group/no-host', null, 'No host recorded', view.containers.hosts, orphans);
  } else if (VIEW_NAME === 'l3') {
    const members = new Map(ids('prefix').map((p) => [p, []]));
    const inside = new Set();
    for (const e of edges) {
      if (e.kind !== 'member' || !members.has(e.target)) continue;
      members.get(e.target).push(e.source);
      inside.add(e.source);
    }
    for (const [prefix, list] of members) box('prefixes', prefix, prefix, nodes.get(prefix).name, view.containers.prefixes, list);
    const outside = [...ids('device'), ...ids('vm')].filter((id) => !inside.has(id));
    if (outside.length) box('outside', 'group/outside', null, 'In no recorded prefix', view.containers.prefixes, outside);
  } else if (VIEW_NAME === 'applications') {
    const into = new Set(edges.filter((e) => (e.kind === 'uses' || e.kind === 'contains') && kind(e.source) === 'service').map((e) => e.target));
    const backends = new Set(edges.filter((e) => e.kind === 'route').map((e) => e.target));
    const inBox = new Set();
    for (const id of ids('service')) {
      const buckets = containsTo(id, 'bucket');
      if (buckets.length) {
        buckets.forEach((b) => inBox.add(b));
        box('data', id, id, nodes.get(id).name, view.containers.buckets, buckets);
      } else single(into.has(id) ? 'data' : 'consumers', id);
    }
    for (const id of ids('bucket')) if (!inBox.has(id)) single('data', id);
    for (const id of [...backends].sort(byId)) if (kind(id) === 'vm') single('backends', id);
  }
  return out;
}

// Sizes in layout units.
function groupSize(g) {
  const [cw, ch] = CONFIG.cell;
  if (!g.box && g.title === undefined) return [cw, ch];
  const rows = Math.floor(g.children.length / g.cols) + 1; // always one free cell: one more entity changes nothing else
  return [g.cols * cw + 2 * CONFIG.pad, CONFIG.header + rows * ch + CONFIG.pad];
}

// Tiers left to right; in each tier the groups (by key) stack in columns no taller than `limit`.
function arrange(list, limit) {
  const [tierGap, rowGap] = CONFIG.gap;
  const placed = new Map();
  let x = 0;
  let height = 0;
  for (const tier of view.tiers) {
    const members = list.filter((g) => g.tier === tier).sort((a, b) => byId(a.key, b.key));
    if (!members.length) continue;
    let colX = x;
    let colW = 0;
    let y = 0;
    for (const g of members) {
      const [w, h] = groupSize(g);
      if (y > 0 && y + h > limit) {
        colX += colW + tierGap / 2;
        colW = 0;
        y = 0;
      }
      placed.set(g.key, [colX, y, w, h]);
      colW = Math.max(colW, w);
      y += h + rowGap;
      height = Math.max(height, y - rowGap);
    }
    x = colX + colW + tierGap;
  }
  return { placed, width: Math.max(1, x - tierGap), height: Math.max(1, height) };
}

// The column height that makes the drawing largest in the panel (ties: the shorter), then the scale and offset.
function layout(list, width, height) {
  const [top, right, bottom, left] = CONFIG.margin;
  const room = [Math.max(1, width - left - right), Math.max(1, height - top - bottom)];
  const sizes = list.map(groupSize);
  const tallest = Math.max(CONFIG.cell[1], ...sizes.map((s) => s[1]));
  const total = sizes.reduce((sum, s) => sum + s[1] + CONFIG.gap[1], 0);
  let best = null;
  for (let k = 1; k <= 24; k++) {
    const limit = Math.max(tallest, total / k);
    const result = arrange(list, limit);
    const scale = Math.min(room[0] / result.width, room[1] / result.height, CONFIG.maxScale);
    if (!best || scale > best.scale + 1e-9) best = { ...result, scale };
  }
  const offset = [left + (room[0] - best.width * best.scale) / 2, top + (room[1] - best.height * best.scale) / 2];
  return { ...best, offset };
}

function stale(m, id, now) {
  const seen = m.seen.get(id);
  return !Number.isFinite(seen) || now / 1000 - seen > CONFIG.staleSeconds;
}

function ago(seconds) {
  if (!Number.isFinite(seconds)) return 'never';
  const s = Math.max(0, Math.round(seconds));
  if (s < 90) return `${s} s ago`;
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 172800) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
}

const CATEGORIES = ['confirmed', 'observed', 'declared', 'inferred', 'unknown', 'stale', 'container'];

function iconOf(labels) {
  if (labels.kind === 'device') return ICON[ROLE_ICON[labels.group]] || ICON.device;
  if (labels.kind === 'service' && labels.id === 'svc/postgresql') return ICON.database;
  return ICON[labels.kind] || ICON.device;
}

function nodeStyle(labels, isStale) {
  const color = isStale ? COLOR.stale : COLOR[labels.kind] || COLOR.text;
  const c = labels.confidence;
  return {
    color: c === 'unknown' ? 'transparent' : color,
    borderColor: isStale ? COLOR.stale : c === 'unknown' ? COLOR.muted : color,
    borderWidth: c === 'unknown' ? 1.5 : c === 'confirmed' ? 2 : 0,
    borderType: c === 'unknown' ? 'dashed' : 'solid',
    opacity: isStale ? 0.55 : c === 'declared' ? 0.8 : c === 'inferred' ? 0.65 : 1,
  };
}

function lineStyle(labels, isStale) {
  const c = labels.confidence;
  return {
    color: isStale ? COLOR.stale : COLOR.link,
    width: c === 'confirmed' ? 2.6 : c === 'observed' ? 1.8 : 1.3,
    type: isStale || c === 'inferred' ? 'dotted' : c === 'declared' ? 'dashed' : 'solid',
    opacity: isStale ? 0.5 : 0.85,
    curveness: 0,
  };
}

function tip(rows) {
  return rows.filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => `<b>${escape(k)}</b> ${escape(v)}`).join('<br/>');
}

function build(m, width, height, now) {
  const list = groups(m);
  const plan = layout(list, width, height);
  const s = plan.scale;
  const [cw, ch] = CONFIG.cell;
  const at = (ux, uy) => [plan.offset[0] + ux * s, plan.offset[1] + uy * s];
  const items = [];
  const where = new Map(); // entity id -> display keys (an entity in two prefixes is drawn twice in L3)
  const describe = (id, extra) => {
    const l = m.nodes.get(id) || {};
    const seen = m.seen.get(id);
    return tip([['', l.name], ['kind', l.kind + (l.group ? ` (${l.group})` : '')], ['id', id], ['evidence', l.evidence],
      ['confidence', l.confidence], ['state', stale(m, id, now) ? 'stale' : 'current'], ['last seen', ago(now / 1000 - seen)], ...(extra || [])]);
  };
  const entity = (key, id, x, y) => {
    const l = m.nodes.get(id);
    const isStale = stale(m, id, now);
    where.set(id, [...(where.get(id) || []), key]);
    items.push({
      id: key, x, y, symbol: `path://${iconOf(l)}`, symbolSize: CONFIG.icon * s, symbolKeepAspect: true,
      category: CATEGORIES.indexOf(isStale ? 'stale' : l.confidence), itemStyle: nodeStyle(l, isStale),
      label: { show: true, position: 'bottom', distance: 3, width: Math.max(10, cw * s - 6), overflow: 'truncate',
        fontSize: CONFIG.font, color: isStale ? COLOR.stale : COLOR.text, fontFamily: FONT },
      text: l.name, tip: describe(id), cell: [cw * s, ch * s],
    });
  };
  for (const g of list) {
    const [ux, uy, uw, uh] = plan.placed.get(g.key);
    if (!g.box && g.title === undefined) {
      const [x, y] = at(ux + cw / 2, uy + CONFIG.icon / 2 + 6);
      entity(g.children[0].key, g.children[0].id, x, y);
      continue;
    }
    const [x, y] = at(ux + uw / 2, uy + uh / 2);
    const l = g.box ? m.nodes.get(g.box) : null;
    const isStale = g.box ? stale(m, g.box, now) : false;
    if (g.box) where.set(g.box, [...(where.get(g.box) || []), `box:${g.key}`]);
    items.push({
      id: `box:${g.key}`, x, y, symbol: 'roundRect', symbolSize: [uw * s, uh * s], z: 1,
      category: CATEGORIES.indexOf('container'),
      itemStyle: { color: COLOR.box, borderColor: l ? (isStale ? COLOR.stale : COLOR[l.kind]) : COLOR.boxBorder,
        borderWidth: 1, borderType: l && l.confidence === 'declared' ? 'solid' : l ? 'solid' : 'dashed', opacity: 1 },
      label: { show: true, position: 'insideTopLeft', distance: 6, width: Math.max(10, uw * s - 12), overflow: 'truncate',
        fontSize: CONFIG.font + 1, fontWeight: 'bold', color: l ? COLOR.text : COLOR.muted, fontFamily: FONT },
      emphasis: { disabled: true },
      text: g.title + (g.children.length ? `  (${g.children.length})` : ''),
      tip: g.box ? describe(g.box, [['holds', g.children.length]]) : tip([['', g.title], ['holds', g.children.length]]),
      box: [uw * s, uh * s],
    });
    g.children.forEach((child, i) => {
      const col = i % g.cols;
      const row = Math.floor(i / g.cols);
      const [cx, cy] = at(ux + CONFIG.pad + col * cw + cw / 2, uy + CONFIG.header + row * ch + CONFIG.icon / 2 + 6);
      entity(child.key, child.id, cx, cy);
    });
  }
  // The links of the view between the entities it draws (first display of each end).
  const links = [];
  const shown = new Map(); // drawn pair -> its link: cables between the same two devices are one line in the overview
  for (const e of [...m.edges.values()].sort((a, b) => byId(a.id, b.id))) {
    let source = e.source;
    let target = e.target;
    if (!view.links.includes(e.kind)) continue;
    if (view.collapseCables && e.kind === 'cable') {
      source = (m.nodes.get(source) || {}).parent || source;
      target = (m.nodes.get(target) || {}).parent || target;
    }
    const a = (where.get(source) || [])[0];
    const b = (where.get(target) || [])[0];
    if (!a || !b || a === b) continue;
    const isStale = stale(m, e.id, now);
    const rows = tip([['', `${e.kind}: ${e.source} → ${e.target}`], ['ports', [e.source_port, e.target_port].filter(Boolean).join(' – ')],
      ['evidence', e.evidence], ['confidence', e.confidence], ['state', isStale ? 'stale' : 'current'], ['last seen', ago(now / 1000 - m.seen.get(e.id))]]);
    const key = `${a}>${b}`;
    const drawn = shown.get(key);
    if (drawn) {
      drawn.tip += `<br/><br/>${rows}`; // the line keeps the style of the first link by id; the tooltip names each
      continue;
    }
    const link = { source: a, target: b, lineStyle: lineStyle(e, isStale), tip: rows };
    shown.set(key, link);
    links.push(link);
  }
  // Anchors at the panel's corners: ECharts maps the drawing's bounding box onto the panel, so these keep it 1:1.
  for (const [key, x, y] of [['anchor:0', 0, 0], ['anchor:1', width, height]]) {
    items.push({ id: key, x, y, symbolSize: 0, label: { show: false }, emphasis: { disabled: true }, tooltip: { show: false }, category: CATEGORIES.indexOf('container') });
  }
  return { items, links, plan };
}

function option(m, width, height, now) {
  const { items, links } = build(m, width, height, now);
  const snapshotAge = now / 1000 - m.snapshot;
  const banner = !Number.isFinite(m.snapshot) ? 'No topology model in the last 7 days: the inventory job has not pushed one.'
    : snapshotAge > CONFIG.snapshotStaleSeconds ? `The topology model is ${ago(snapshotAge).replace(' ago', '')} old: this is the last one pushed, not the current state.` : '';
  const legendStyle = { color: COLOR.text, fontFamily: FONT, fontSize: 11 };
  return {
    backgroundColor: 'transparent',
    animation: false,
    tooltip: { show: true, trigger: 'item', confine: true, backgroundColor: '#1f2329', borderColor: '#3a3f47',
      textStyle: { color: COLOR.text, fontSize: 12 }, formatter: (p) => (p.data && p.data.tip) || '' },
    legend: { top: 6, left: 12, itemWidth: 14, itemHeight: 10, textStyle: legendStyle,
      data: CATEGORIES.slice(0, 6), selectedMode: 'multiple' },
    series: [{
      id: 'topology', type: 'graph', layout: 'none', coordinateSystem: 'view', left: 0, top: 0, right: 0, bottom: 0,
      roam: true, scaleLimit: { min: CONFIG.zoom[0], max: CONFIG.zoom[1] }, nodeScaleRatio: 1, draggable: false,
      categories: CATEGORIES.map((c) => ({ name: c, itemStyle: nodeStyle({ kind: 'device', confidence: c === 'stale' || c === 'container' ? 'observed' : c }, c === 'stale') })),
      label: { formatter: (p) => (p.data && p.data.text) || '' },
      emphasis: { focus: 'adjacency', lineStyle: { width: 3 } },
      blur: { itemStyle: { opacity: 0.2 }, lineStyle: { opacity: 0.1 } },
      edgeSymbol: ['none', 'none'],
      data: items,
      links,
    }],
    graphic: [
      { id: 'banner', type: 'text', right: 12, top: 8, silent: true, invisible: !banner,
        style: { text: banner, fill: COLOR.banner, font: `bold 13px ${FONT}` } },
      { id: 'key', type: 'text', right: 12, bottom: 6, silent: true,
        style: { text: `${view.title}  ·  links: solid observed, thick confirmed, dashed declared, dotted inferred, grey dotted stale  ·  hollow dashed: unknown`, fill: COLOR.muted, font: `11px ${FONT}` } },
    ],
  };
}

function run() {
  const now = Date.now();
  const m = model();
  const width = chart.getWidth();
  const height = chart.getHeight();
  if (!chart.topologyClick) {
    // A click keeps the neighbours highlighted until the next click on the background; nothing else is changed.
    chart.topologyClick = true;
    chart.on('click', (p) => {
      chart.dispatchAction({ type: 'downplay', seriesIndex: 0 });
      if (p && p.dataType === 'node' && !String((p.data && p.data.id) || '').startsWith('box:')) chart.dispatchAction({ type: 'highlight', seriesIndex: 0, dataIndex: p.dataIndex });
    });
    chart.getZr().on('click', (e) => { if (!e.target) chart.dispatchAction({ type: 'downplay', seriesIndex: 0 }); });
  }
  return { version: 2, notMerge: false, option: option(m, width, height, now) };
}

return run();
