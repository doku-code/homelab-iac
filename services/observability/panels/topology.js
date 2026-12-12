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
// ids, the view's configuration (VIEWS) and the panel's size. A band at the top holds the layer's note, the banner
// and the legend; nothing is drawn in it. Below it, each view has its own arrangement:
//   overview      the switch on top, one row of cards under it (the router, each Proxmox host holding its guests, the
//                 other devices): every cable leaves the switch downwards and ends on the top edge of a card
//   l2            the switch as a faceplate (its ports in numeric order), each device card above or below its own
//                 ports, holding its ports: a cable is a short line from port to port
//   l3, workloads cards packed in rows to fill the panel: a prefix holding its members (devices, hosts, guests), a
//                 host holding its guests
//   applications  three tiers left to right (names and applications, the guests they route to, the data services),
//                 ordered to reduce crossings (barycentre, ties by name); what has no declared link in a block apart
// A card is a rectangle with a small radius and a header strip; its entities sit in cells of a fixed size, and its
// rows always leave one cell free, so one more entity changes only its own card. The scale is the largest that fits
// the panel. Two invisible anchors at the panel's corners make ECharts' view keep these pixels as they are. Nothing
// moves at a refresh unless the model changed; zoom and pan are kept (the option never sets them).
//
// Safety (GHSA-fgmj-fm8m-jvvx, the Business Charts reference): no data item has a `name`; the tooltip is this code's
// own formatter and escapes everything it shows; labels are canvas text from a label formatter.

const CONFIG = {
  staleSeconds: 2700, // evidence older than this (three runs of the inventory job) is drawn stale
  snapshotStaleSeconds: 3600, // a model older than this: the banner (and the alert TopologyModelStale)
  cell: [176, 26], // an entity's cell at scale 1: its icon, then its name
  port: [40, 34], // a port's cell at scale 1 (wider when its name needs it)
  scale: [0.6, 1.3], // the scales tried, largest first
  pad: 8, // inside a card
  gap: 14, // between cards
  radius: 6, // a card's corners
  margin: 10, // around the drawing, in pixels
  zoom: [1, 5], // the wheel's limits
};

// Per view: its arrangement, the kinds the legend explains, the links it draws, and what the layer lacks (one line).
const VIEWS = {
  overview: { title: 'Infrastructure overview', layout: 'overview', links: ['cable'],
    legend: ['router', 'switch', 'server', 'nas', 'ap', 'device', 'vm'],
    note: 'Devices and the guests each Proxmox host runs; the cables between two devices are one line (each one in its tooltip). The four views give the detail.' },
  l2: { title: 'Physical network (L2)', layout: 'l2', links: ['cable'],
    legend: ['router', 'switch', 'server', 'nas', 'ap', 'device'],
    note: 'No VLAN is recorded and the switch answers neither LLDP nor its bridge tables: links are the cables NetBox holds, those the Proxmox hosts hear marked observed. Port state is not joined.' },
  l3: { title: 'Logical network (L3)', layout: 'l3', links: [],
    legend: ['prefix', 'router', 'switch', 'server', 'nas', 'ap', 'device', 'vm'],
    note: 'A prefix holds the devices and guests with an address in it (inferred from the addresses NetBox holds). No gateway, route between prefixes or VLAN is recorded.' },
  workloads: { title: 'Workloads and virtualization', layout: 'workloads', links: [],
    legend: ['server', 'nas', 'device', 'vm'],
    note: 'Guests on the Proxmox host that runs them, as Proxmox reports them every 15 minutes. k3s namespaces and workloads are not in the model yet.' },
  applications: { title: 'Application dependencies', layout: 'applications', links: ['route', 'uses'],
    legend: ['service', 'vm', 'device', 'database', 'bucket'],
    note: 'Declared in Git, not observed: the edge routes to their guest, the applications of the shared PostgreSQL, Garage\'s buckets and their consumers. Observed traffic waits for #428.' },
};

const COLOR = {
  device: '#4fc3f7', port: '#9fb3c8', vm: '#81c784', prefix: '#b39ddb', service: '#ffb74d', bucket: '#f48fb1',
  card: 'rgba(255,255,255,0.03)', cardBorder: '#3d434c', header: 'rgba(255,255,255,0.06)', text: '#d8d9da',
  muted: '#8e939c', stale: '#6b7078', banner: '#ff6b6b', link: '#9fb3c8', portFree: '#5c6370', portText: '#11161d',
};
const FONT = 'Inter, Helvetica, Arial, sans-serif';

// One icon set (SVG paths in a 0..24 box), drawn as `path://`.
const ICON = {
  router: 'M12 2a10 10 0 1 0 0 20a10 10 0 1 0 0-20zM7 11h10v2H7zM11 7h2v10h-2z',
  switch: 'M2 7h20v10H2zM5 10h2v2H5zM9 10h2v2H9zM13 10h2v2h-2zM17 10h2v2h-2z',
  server: 'M4 3h16v5H4zM4 10h16v5H4zM4 17h16v4H4zM6 5h2v1H6zM6 12h2v1H6z',
  nas: 'M5 2h14v20H5zM8 5h8v2H8zM8 9h8v2H8zM8 13h8v2H8zM11 18h2v2h-2z',
  ap: 'M12 13a2 2 0 1 0 0 4a2 2 0 1 0 0-4zM6 10a8 8 0 0 1 12 0l-1.5 1.3a6 6 0 0 0-9 0zM3 7a12 12 0 0 1 18 0l-1.5 1.3a10 10 0 0 0-15 0z',
  device: 'M3 5h18v12H3zM8 19h8v2H8z',
  vm: 'M3 4h18v14H3zM5 6v10h14V6zM9 20h6v2H9z',
  prefix: 'M3 3h18v4H3zM3 10h8v11H3zM13 10h8v11h-8z',
  service: 'M12 2l9 5v10l-9 5l-9-5V7z',
  database: 'M12 2c5 0 8 1.5 8 3v14c0 1.5-3 3-8 3s-8-1.5-8-3V5c0-1.5 3-3 8-3zM4 9c0 1.5 3 3 8 3s8-1.5 8-3',
  bucket: 'M4 5h16l-2 16H6zM4 5c0-1.5 3.5-2.5 8-2.5s8 1 8 2.5',
};
const ICON_LABEL = { router: 'router', switch: 'switch', server: 'host', nas: 'NAS', ap: 'access point', device: 'device',
  vm: 'guest', prefix: 'prefix', service: 'service', database: 'database', bucket: 'bucket' };
const ICON_COLOR = { router: COLOR.device, switch: COLOR.device, server: COLOR.device, nas: COLOR.device, ap: COLOR.device,
  device: COLOR.device, vm: COLOR.vm, prefix: COLOR.prefix, service: COLOR.service, database: COLOR.service, bucket: COLOR.bucket };
const ROLE_ICON = { router: 'router', firewall: 'router', switch: 'switch', hypervisor: 'server', nas: 'nas',
  'access-point': 'ap', 'backup-server': 'server' };

const chart = context.panel.chart;
const data = context.panel.data;
const VIEW_NAME = typeof VIEW === 'string' && VIEWS[VIEW] ? VIEW : 'overview';
const view = VIEWS[VIEW_NAME];

const read = (field, i) => (field.values.get ? field.values.get(i) : field.values[i]);
const escape = (text) => String(text).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const round = (v) => Math.round(v * 100) / 100;
const byId = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
// Natural order: 2 before 10, and a name that starts with a digit before one that does not (ports 1..48, then mgmt, vlan1).
function natural(a, b) {
  const x = String(a).split(/(\d+)/);
  const y = String(b).split(/(\d+)/);
  for (let i = 0; i < Math.min(x.length, y.length); i++) {
    if (x[i] === y[i]) continue;
    if (/^\d+$/.test(x[i]) && /^\d+$/.test(y[i])) return Number(x[i]) - Number(y[i]) || byId(x[i], y[i]);
    return byId(x[i], y[i]);
  }
  return x.length - y.length;
}
const textWidth = (text, font) => String(text).length * font * 0.6;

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
    const kept = new Map();
    for (const item of items) {
      const id = item.labels.id;
      if (!id) continue;
      const old = kept.get(id);
      if (!old || item.value > old.value || (item.value === old.value && JSON.stringify(item.labels) < JSON.stringify(old.labels))) kept.set(id, item);
    }
    return new Map([...kept].map(([id, item]) => [id, item.labels]));
  };
  const seen = new Map(samples('C').map((s) => [s.labels.id, s.value]));
  const snapshot = Math.max(-Infinity, ...samples('D').map((s) => s.value));
  return { nodes: newest(samples('A')), edges: newest(samples('B')), seen, snapshot };
}

function index(m) {
  const label = (id) => m.nodes.get(id) || {};
  const kind = (id) => label(id).kind;
  const role = (id) => label(id).group || '';
  const name = (id) => label(id).name || id;
  const edges = [...m.edges.values()].sort((a, b) => byId(a.id, b.id));
  const byName = (a, b) => natural(name(a), name(b)) || byId(a, b);
  const ids = (k) => [...m.nodes.keys()].filter((id) => kind(id) === k).sort(byName);
  // What a container holds now: a guest that moved within the seven days keeps its old host's `contains` link in the
  // window; its newest label set's `parent` names the current one (round 3: the same guest twice is a duplicate node).
  const contains = (source, k) => [...new Set(edges.filter((e) => e.kind === 'contains' && e.source === source && kind(e.target) === k
    && (!label(e.target).parent || label(e.target).parent === source)).map((e) => e.target))];
  return { label, kind, role, name, edges, byName, ids, contains };
}

function iconKey(labels) {
  if (labels.kind === 'device') return ROLE_ICON[labels.group] || 'device';
  if (labels.kind === 'service' && labels.id === 'svc/postgresql') return 'database';
  return ICON[labels.kind] ? labels.kind : 'device';
}

// Sizes at one scale. Text follows the panel's width only (12 px, 13 at 1920, 14 on a wall screen); a cell is
// never lower than its text needs, whatever the scale.
function metrics(width, s) {
  const font = Math.max(12, Math.min(14, Math.round(width / 145)));
  const ch = Math.max(CONFIG.cell[1] * s, font + 8);
  return { s, font, cw: CONFIG.cell[0] * s, ch, icon: Math.max(12, Math.min(18, ch - 8)),
    pw: CONFIG.port[0] * s, ph: Math.max(CONFIG.port[1] * s, font + 14), pad: CONFIG.pad, gap: CONFIG.gap, header: font + 14 };
}

// The largest scale at which `attempt` fits the area (attempt returns {width, height, ...}).
function fit(width, height, attempt) {
  let last = null;
  for (let s = CONFIG.scale[1]; s >= CONFIG.scale[0] - 1e-9; s -= 0.02) {
    const result = attempt(metrics(width, round(s)));
    if (!result) continue;
    last = result;
    if (result.width <= width + 0.01 && result.height <= height + 0.01) return result;
  }
  return last; // nothing fits even at the smallest scale: drawn anyway (tests/topology-views.py says when)
}

// A card's size: columns and rows of cells, always one cell free; an empty card is one line.
function cardSize(card, mt, rowsWanted) {
  const titleWidth = textWidth(`${card.title}  ${card.compact ? '' : card.items ? card.items.length : ''}`, mt.font + 1) + mt.icon + 3 * mt.pad;
  if (card.single) return { w: mt.cw, h: mt.ch, cols: 1, rows: 1 };
  if (card.compact) return { w: titleWidth, h: mt.header, cols: 0, rows: 0 };
  const n = card.items.length;
  if (!n) return { w: Math.max(mt.cw + 2 * mt.pad, titleWidth), h: mt.header + mt.ch + mt.pad, cols: 1, rows: 1 };
  const cols = Math.max(1, Math.ceil((n + 1) / rowsWanted));
  const rows = Math.ceil((n + 1) / cols);
  return { w: Math.max(cols * mt.cw + 2 * mt.pad, titleWidth), h: mt.header + rows * mt.ch + mt.pad, cols, rows };
}

// Cards in rows, left to right, wrapping at the width (one row only when `oneRow`).
function shelves(cards, width, mt, rowsWanted, oneRow) {
  const placed = new Map();
  let x = 0;
  let y = 0;
  let lineHeight = 0;
  let used = 0;
  for (const card of cards) {
    const size = cardSize(card, mt, rowsWanted);
    if (!oneRow && x > 0 && x + size.w > width) {
      y += lineHeight + mt.gap;
      x = 0;
      lineHeight = 0;
    }
    placed.set(card.key, { ...size, x, y });
    x += size.w + mt.gap;
    lineHeight = Math.max(lineHeight, size.h);
    used = Math.max(used, x - mt.gap);
  }
  return { placed, width: used, height: y + lineHeight };
}

// The best number of cell rows for a set of cards at one scale: the first (widest cards) that fits, else the lowest.
function pack(cards, width, height, mt, oneRow) {
  let best = null;
  for (let rows = 1; rows <= 80; rows++) {
    const r = shelves(cards, width, mt, rows, oneRow);
    if (r.width <= width + 0.01 && r.height <= height + 0.01) return { ...r, mt };
    if (!best || Math.max(r.width / width, r.height / height) < Math.max(best.width / width, best.height / height)) best = { ...r, mt };
  }
  return best;
}

// ───────────── arrangements: each returns {mt, width, height, cards, cells, ports, notes, titles, where} ─────────────
// Coordinates are relative to the drawing's area; `place` moves them into the panel.

function plan() {
  return { cards: [], cells: [], ports: [], notes: [], titles: [], where: new Map() };
}

// Cells of a card, row by row, under its header.
function fillCard(out, card, box, mt) {
  const c = { key: card.key, entity: card.entity || null, title: card.title, count: card.items.length, x: box.x, y: box.y, w: box.w, h: box.h,
    icon: card.icon, headerAt: card.headerAt || 'top', compact: !!card.compact, dock: card.dock || '' };
  out.cards.push(c);
  if (card.entity) out.where.set(card.entity, `head:${card.key}`);
  if (card.compact) return;
  if (!card.items.length) {
    out.notes.push({ key: `note:${card.key}`, text: card.empty || 'none recorded', x: box.x + mt.pad, y: box.y + mt.header, w: box.w - 2 * mt.pad, h: mt.ch });
    return;
  }
  card.items.forEach((id, i) => {
    const key = card.prefixKeys ? `${card.key}|${id}` : id;
    out.cells.push({ key, id, x: box.x + mt.pad + (i % box.cols) * mt.cw, y: box.y + mt.header + Math.floor(i / box.cols) * mt.ch, w: mt.cw, h: mt.ch });
    if (!out.where.has(id)) out.where.set(id, key);
  });
}

function gridView(cards, width, height) {
  const r = fit(width, height, (mt) => pack(cards, width, height, mt, false));
  const out = { ...plan(), mt: r.mt, width: r.width, height: r.height };
  for (const card of cards) {
    const box = r.placed.get(card.key);
    if (card.single) {
      out.cells.push({ key: card.single, id: card.single, x: box.x, y: box.y, w: box.w, h: box.h });
      out.where.set(card.single, card.single);
    } else fillCard(out, card, box, r.mt);
  }
  return out;
}

function deviceCard(M, id, items, extra) {
  return { key: id, entity: id, title: M.name(id), icon: iconKey(M.label(id)), items, ...extra };
}

function kindRank(M, id) {
  if (M.kind(id) === 'device') return ['router', 'firewall'].includes(M.role(id)) ? 0 : M.role(id) === 'switch' ? 1 : M.role(id) === 'hypervisor' ? 3 : 2;
  return 4;
}

function workloads(m, M, width, height) {
  const placed = new Set();
  const cards = [];
  for (const id of M.ids('device')) {
    const guests = M.contains(id, 'vm').sort(M.byName);
    guests.forEach((g) => placed.add(g));
    if (guests.length || M.role(id) === 'hypervisor') cards.push(deviceCard(M, id, guests, { empty: 'no guest recorded' }));
  }
  const orphans = M.ids('vm').filter((id) => !placed.has(id));
  if (orphans.length) cards.push({ key: 'group/no-host', title: 'No host recorded', icon: 'vm', items: orphans });
  return gridView(cards, width, height);
}

function l3(m, M, width, height) {
  const members = new Map(M.ids('prefix').map((p) => [p, []]));
  const inside = new Set();
  for (const e of M.edges) {
    if (e.kind !== 'member' || !members.has(e.target)) continue;
    members.get(e.target).push(e.source);
    inside.add(e.source);
  }
  const order = (a, b) => kindRank(M, a) - kindRank(M, b) || M.byName(a, b);
  const cards = [...members.keys()].sort(M.byName).map((p) => ({ key: p, entity: p, title: M.name(p), icon: 'prefix',
    items: members.get(p).sort(order), prefixKeys: true, empty: 'no member recorded' }));
  const outside = [...M.ids('device'), ...M.ids('vm')].filter((id) => !inside.has(id)).sort(order);
  if (outside.length) cards.push({ key: 'group/outside', title: 'In no recorded prefix', icon: 'prefix', items: outside });
  return gridView(cards, width, height);
}

function overview(m, M, width, height) {
  const switches = M.ids('device').filter((id) => M.role(id) === 'switch');
  const placed = new Set();
  const routers = [];
  const hosts = [];
  const others = [];
  for (const id of M.ids('device')) {
    if (M.role(id) === 'switch') continue;
    const guests = M.contains(id, 'vm').sort(M.byName);
    guests.forEach((g) => placed.add(g));
    if (guests.length || M.role(id) === 'hypervisor') hosts.push(deviceCard(M, id, guests, { dock: 'top', empty: 'no guest recorded' }));
    else (['router', 'firewall'].includes(M.role(id)) ? routers : others).push(deviceCard(M, id, [], { dock: 'top', compact: true }));
  }
  const orphans = M.ids('vm').filter((id) => !placed.has(id));
  const cards = [...routers, ...hosts, ...others];
  if (orphans.length) cards.push({ key: 'group/no-host', title: 'No host recorded', icon: 'vm', items: orphans, dock: 'top' });
  const tops = switches.map((id) => deviceCard(M, id, [], { compact: true, dock: 'bottom' }));
  const r = fit(width, height, (mt) => {
    const top = switches.length ? mt.header + Math.max(44, height * 0.1) : 0;
    const row = pack(cards, width, height - top, mt, true);
    return { ...row, top, height: top + row.height };
  });
  const out = { ...plan(), mt: r.mt, width: r.width, height: r.height };
  tops.forEach((card, i) => {
    const size = cardSize(card, r.mt, 1);
    fillCard(out, card, { ...size, x: (r.width * (i + 0.5)) / tops.length - size.w / 2, y: 0 }, r.mt);
  });
  for (const card of cards) {
    const box = { ...r.placed.get(card.key) };
    box.y += r.top;
    if (card.single) {
      out.cells.push({ key: card.single, id: card.single, x: box.x, y: box.y, w: box.w, h: box.h });
      out.where.set(card.single, card.single);
    } else fillCard(out, card, box, r.mt);
  }
  return out;
}

// L2: the first switch with ports as a faceplate; each device cabled to it above or below its ports.
function l2(m, M, width, height) {
  const sw = M.ids('device').find((id) => M.role(id) === 'switch' && M.contains(id, 'port').length);
  if (!sw) return gridView(M.ids('device').map((id) => deviceCard(M, id, M.contains(id, 'port').sort(M.byName), { empty: 'no port recorded' })), width, height);
  const swPorts = M.contains(sw, 'port').sort(M.byName);
  const parent = (p) => M.label(p).parent;
  const peers = new Map(); // device -> its ports' peers on the switch
  for (const e of M.edges.filter((x) => x.kind === 'cable')) {
    for (const [mine, theirs] of [[e.source, e.target], [e.target, e.source]]) {
      if (parent(theirs) === sw && parent(mine) !== sw) peers.set(parent(mine), [...(peers.get(parent(mine)) || []), [mine, theirs]]);
    }
  }
  const attached = [...peers.keys()].filter((d) => M.kind(d) === 'device').sort(M.byName);
  const loose = M.ids('device').filter((id) => id !== sw && !peers.has(id));
  const portWidth = (p, mt) => Math.max(mt.pw, Math.min(textWidth(M.name(p), mt.font) + 12, 3 * mt.pw));
  const r = fit(width, height, (mt) => {
    const looseCard = loose.length ? { key: 'group/loose', title: 'Not cabled to the switch', icon: 'device', items: loose } : null;
    const looseBox = looseCard ? cardSize(looseCard, mt, loose.length + 1) : null;
    const area = width - (looseBox ? looseBox.w + 3 * mt.gap : 0);
    const titleW = textWidth(M.name(sw), mt.font + 1) + mt.icon + 3 * mt.pad;
    const widths = swPorts.map((p) => portWidth(p, mt));
    const total = widths.reduce((a, b) => a + b, 0);
    const oneRow = titleW + total + 2 * mt.pad <= area;
    const perRow = oneRow ? swPorts.length : Math.ceil(swPorts.length / 2);
    const rowsOf = [swPorts.slice(0, perRow), swPorts.slice(perRow)].filter((x) => x.length);
    const rowWidth = (list) => list.reduce((a, p) => a + portWidth(p, mt), 0);
    const faceW = titleW + Math.max(...rowsOf.map(rowWidth)) + 2 * mt.pad;
    const faceH = rowsOf.length * mt.ph + 2 * mt.pad;
    const faceX = Math.max(0, (area - faceW) / 2);
    const portAt = new Map();
    rowsOf.forEach((list, row) => {
      let x = faceX + titleW + mt.pad;
      for (const p of list) {
        portAt.set(p, { x, row, w: portWidth(p, mt) });
        x += portWidth(p, mt);
      }
    });
    const cards = attached.map((d) => {
      const pairs = peers.get(d).sort((a, b) => portAt.get(a[1]).x - portAt.get(b[1]).x || M.byName(a[0], b[0]));
      const own = [...new Set([...pairs.map((p) => p[0]), ...M.contains(d, 'port').sort(M.byName)])];
      const w = Math.max(own.reduce((a, p) => a + portWidth(p, mt), 0) + 2 * mt.pad, textWidth(M.name(d), mt.font + 1) + mt.icon + 3 * mt.pad);
      const centres = pairs.map((p) => portAt.get(p[1]).x + portAt.get(p[1]).w / 2);
      return { d, own, w, h: mt.header + mt.ph + mt.pad, anchor: centres.reduce((a, b) => a + b, 0) / centres.length, row: portAt.get(pairs[0][1]).row };
    }).sort((a, b) => a.anchor - b.anchor || byId(a.d, b.d));
    cards.forEach((c, i) => { c.side = rowsOf.length > 1 ? (c.row === 0 ? 'above' : 'below') : (i % 2 === 0 ? 'above' : 'below'); });
    let overflow = 0;
    for (const side of ['above', 'below']) {
      const list = cards.filter((c) => c.side === side);
      let right = 0;
      for (const c of list) { c.x = Math.max(c.anchor - c.w / 2, right); right = c.x + c.w + mt.gap; }
      let left = area;
      for (const c of [...list].reverse()) { c.x = Math.min(c.x, left - c.w); left = c.x - mt.gap; }
      if (list.length) overflow = Math.max(overflow, -list[0].x);
    }
    const aboveH = Math.max(0, ...cards.filter((c) => c.side === 'above').map((c) => c.h));
    const belowH = Math.max(0, ...cards.filter((c) => c.side === 'below').map((c) => c.h));
    const cableGap = Math.max(34, height * 0.08);
    const stack = aboveH + (aboveH ? cableGap : 0) + faceH + (belowH ? cableGap : 0) + belowH;
    return { mt, sw, cards, portAt, faceX, faceW, faceH, titleW, aboveH, cableGap, looseCard, looseBox, area,
      width: Math.max(faceW, area) + overflow + (looseBox ? looseBox.w + 3 * mt.gap : 0), height: Math.max(stack, looseBox ? looseBox.h : 0), stack };
  });
  const mt = r.mt;
  const out = { ...plan(), mt, width: r.width, height: r.height };
  const top = (r.height - r.stack) / 2;
  const faceY = top + r.aboveH + (r.aboveH ? r.cableGap : 0);
  out.cards.push({ key: sw, entity: sw, title: M.name(sw), count: swPorts.length, x: r.faceX, y: faceY, w: r.faceW, h: r.faceH, icon: iconKey(M.label(sw)), headerAt: 'left', headerW: r.titleW });
  out.where.set(sw, `head:${sw}`);
  const edgeOf = new Map();
  for (const c of r.cards) for (const p of c.own) edgeOf.set(p, c.side === 'above' ? 'bottom' : 'top');
  for (const c of r.cards) for (const [, theirs] of peers.get(c.d)) edgeOf.set(theirs, c.side === 'above' ? 'top' : 'bottom');
  for (const [p, at] of r.portAt) {
    out.ports.push({ key: p, id: p, x: at.x, y: faceY + mt.pad + at.row * mt.ph, w: at.w, h: mt.ph, edge: edgeOf.get(p) || '' });
    out.where.set(p, p);
  }
  for (const c of r.cards) {
    const y = c.side === 'above' ? top + r.aboveH - c.h : faceY + r.faceH + r.cableGap;
    out.cards.push({ key: c.d, entity: c.d, title: M.name(c.d), count: null, x: c.x, y, w: c.w, h: c.h, icon: iconKey(M.label(c.d)), headerAt: c.side === 'above' ? 'top' : 'bottom' });
    out.where.set(c.d, `head:${c.d}`);
    let x = c.x + mt.pad;
    for (const p of c.own) {
      const w = portWidth(p, mt);
      out.ports.push({ key: p, id: p, x, y: c.side === 'above' ? y + mt.header : y + mt.pad, w, h: mt.ph, edge: edgeOf.get(p) || '' });
      out.where.set(p, p);
      x += w;
    }
  }
  if (r.looseCard) {
    const box = { ...r.looseBox, x: r.width - r.looseBox.w, y: (r.height - r.looseBox.h) / 2 };
    fillCard(out, r.looseCard, box, mt);
    for (const d of loose) for (const p of M.contains(d, 'port')) out.where.set(p, d);
  }
  return out;
}

// Applications: columns left to right (routed names, the guests behind them, applications without a route, the data
// services), ordered to reduce crossings; what has no declared link in a card apart.
function applications(m, M, width, height) {
  const links = M.edges.filter((e) => e.kind === 'route' || e.kind === 'uses');
  const routed = new Set(links.filter((e) => e.kind === 'route').map((e) => e.source));
  const sources = new Set(links.map((e) => e.source));
  const targets = new Set(links.map((e) => e.target));
  const stores = M.ids('service').filter((s) => M.contains(s, 'bucket').length);
  const inStore = new Map(stores.flatMap((s) => M.contains(s, 'bucket').map((b) => [b, s])));
  const names = M.ids('service').filter((s) => routed.has(s) && !stores.includes(s));
  const guests = [...new Set(links.filter((e) => e.kind === 'route').map((e) => e.target))].filter((id) => m.nodes.has(id)).sort(M.byName);
  const apps = M.ids('service').filter((s) => sources.has(s) && !routed.has(s) && !stores.includes(s));
  const data = [...M.ids('service').filter((s) => !sources.has(s) && targets.has(s) && !stores.includes(s)), ...stores,
    ...M.ids('bucket').filter((b) => !inStore.has(b) && targets.has(b))];
  const drawn = new Set([...names, ...guests, ...apps, ...data, ...inStore.keys()]);
  const apart = [...M.ids('service'), ...M.ids('bucket')].filter((id) => !drawn.has(id));
  // Barycentre ordering: a column sorted by the mean position (0..1) of its neighbours in the other columns; ties by name.
  const unit = (id) => inStore.get(id) || id; // a bucket counts where its store is
  const neighbours = new Map();
  for (const e of links) {
    for (const [a, b] of [[unit(e.source), unit(e.target)], [unit(e.target), unit(e.source)]]) neighbours.set(a, [...(neighbours.get(a) || []), b]);
  }
  const position = new Map();
  const setPositions = (list) => list.forEach((id, i) => position.set(id, (i + 0.5) / list.length));
  const sortBy = (list) => {
    const own = new Set(list);
    const value = new Map(list.map((id) => {
      const known = (neighbours.get(id) || []).filter((n) => position.has(n) && !own.has(n));
      return [id, known.length ? known.reduce((a, n) => a + position.get(n), 0) / known.length : (position.get(id) ?? 0.5)];
    }));
    return [...list].sort((a, b) => (value.get(a) - value.get(b)) || M.byName(a, b));
  };
  let cols = { names, guests, apps, data };
  setPositions(names);
  for (let pass = 0; pass < 3; pass++) {
    for (const key of ['guests', 'data', 'apps', 'names']) {
      cols[key] = sortBy(cols[key]);
      setPositions(cols[key]);
    }
  }
  const bucketValue = (b) => {
    const ps = links.filter((e) => e.target === b).map((e) => position.get(e.source)).filter((v) => v !== undefined);
    return ps.length ? ps.reduce((x, y) => x + y, 0) / ps.length : 0.5;
  };
  const storeItems = new Map(stores.map((s) => [s, M.contains(s, 'bucket').sort((a, b) => bucketValue(a) - bucketValue(b) || M.byName(a, b))]));
  const columns = [
    { key: 'names', title: 'Routed names', list: cols.names },
    { key: 'guests', title: 'Guests they route to', list: cols.guests },
    { key: 'apps', title: 'Applications without a route', list: cols.apps },
  ].filter((c) => c.list.length);
  // The scale with the fewest sub-columns wins (a column in one piece keeps its order readable), then the largest.
  const attempt = (mt) => {
    const titleH = mt.font + 14;
    const avail = height - titleH;
    const rowsAvail = Math.max(1, Math.floor(avail / mt.ch));
    const ks = columns.map((c) => Math.max(1, Math.ceil(c.list.length / rowsAvail)));
    const sizes = cols.data.map((id) => (stores.includes(id) ? cardSize({ title: M.name(id), items: storeItems.get(id) }, mt, storeItems.get(id).length + 1) : { w: mt.cw, h: mt.ch }));
    const hData = sizes.reduce((a, s) => a + s.h, 0) + Math.max(0, sizes.length - 1) * mt.gap;
    const wData = Math.max(mt.cw, ...sizes.map((s) => s.w));
    const apartCard = apart.length ? { key: 'group/no-dependency', title: 'No declared dependency', icon: 'service', items: apart } : null;
    const apartBox = apartCard ? cardSize(apartCard, mt, Math.max(1, Math.floor((avail - mt.header - mt.pad) / mt.ch))) : null;
    const minGap = Math.max(48, width * 0.035);
    const need = ks.reduce((a, k) => a + k * mt.cw, 0) + wData + columns.length * minGap + (apartBox ? apartBox.w + minGap : 0);
    const tallest = Math.max(hData, apartBox ? apartBox.h : 0, ...columns.map((c, i) => Math.ceil(c.list.length / ks[i]) * mt.ch));
    return { mt, titleH, avail, ks, sizes, hData, wData, apartCard, apartBox, minGap, width: need, height: titleH + tallest };
  };
  let r = null;
  for (let s = CONFIG.scale[1]; s >= CONFIG.scale[0] - 1e-9; s -= 0.02) {
    const a = attempt(metrics(width, round(s)));
    const fits = a.width <= width + 0.01 && a.height <= height + 0.01;
    const k = a.ks.reduce((x, y) => x + y, 0);
    if (fits && (!r || k < r.ks.reduce((x, y) => x + y, 0))) r = a;
  }
  if (!r) r = attempt(metrics(width, CONFIG.scale[0])); // nothing fits: drawn anyway (tests/topology-views.py says when)
  const mt = r.mt;
  // The columns spread over the whole area (each centred in it): the drawing is the area, or more when it does not fit.
  const out = { ...plan(), mt, width: Math.max(r.width, width), height: Math.max(r.height, height) };
  // Spare width: half widens the columns' cells (up to 1.6 times), the rest goes to the gaps the links cross.
  const spare = Math.max(0, width - r.width);
  const subColumns = r.ks.reduce((a, k) => a + k, 0);
  const cw = Math.min(mt.cw * 1.6, mt.cw + spare / 2 / Math.max(1, subColumns));
  const gap = r.minGap + (spare - (cw - mt.cw) * subColumns) / (columns.length + (r.apartBox ? 1 : 0));
  let x = 0;
  columns.forEach((c, i) => {
    const k = r.ks[i];
    out.titles.push({ key: `title:${c.key}`, text: `${c.title}  (${c.list.length})`, x, y: 0, w: k * cw, h: r.titleH });
    const rows = Math.max(1, Math.ceil(c.list.length / k));
    const rowH = Math.min(mt.ch * 1.5, r.avail / rows);
    const y0 = r.titleH + (r.avail - rows * rowH) / 2;
    c.list.forEach((id, j) => {
      out.cells.push({ key: id, id, x: x + Math.floor(j / rows) * cw, y: y0 + (j % rows) * rowH + (rowH - mt.ch) / 2, w: cw, h: mt.ch });
      out.where.set(id, id);
    });
    x += k * cw + gap;
  });
  out.titles.push({ key: 'title:data', text: 'Data services', x, y: 0, w: r.wData, h: r.titleH });
  let y = r.titleH + (r.avail - r.hData) / 2;
  cols.data.forEach((id, i) => {
    const size = r.sizes[i];
    if (stores.includes(id)) fillCard(out, { key: id, entity: id, title: M.name(id), icon: iconKey(M.label(id)), items: storeItems.get(id) }, { ...size, x, y }, mt);
    else {
      out.cells.push({ key: id, id, x, y, w: mt.cw, h: mt.ch });
      out.where.set(id, id);
    }
    y += size.h + mt.gap;
  });
  if (r.apartCard) fillCard(out, r.apartCard, { ...r.apartBox, x: out.width - r.apartBox.w, y: r.titleH + (r.avail - r.apartBox.h) / 2 }, mt);
  return out;
}

const ARRANGE = { overview, l2, l3, workloads, applications };

// ───────────────────────────── drawing ─────────────────────────────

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

function nodeStyle(labels, isStale) {
  const color = isStale ? COLOR.stale : COLOR[labels.kind] || COLOR.text;
  const c = labels.confidence;
  return {
    color: c === 'unknown' ? 'transparent' : color,
    borderColor: isStale ? COLOR.stale : c === 'unknown' ? COLOR.muted : color,
    borderWidth: c === 'unknown' ? 1.5 : c === 'confirmed' ? 2 : 0,
    borderType: c === 'unknown' ? 'dashed' : 'solid',
    opacity: isStale ? 0.6 : c === 'declared' ? 0.85 : c === 'inferred' ? 0.7 : 1,
  };
}

const LINE = {
  confirmed: { width: 2.6, type: 'solid' }, observed: { width: 1.8, type: 'solid' }, declared: { width: 1.4, type: 'dashed' },
  inferred: { width: 1.4, type: 'dotted' }, unknown: { width: 1.2, type: 'dotted' },
};

function lineStyle(labels, isStale, curveness, light) {
  const look = LINE[labels.confidence] || LINE.unknown;
  return { color: isStale ? COLOR.stale : COLOR.link, width: look.width, type: isStale ? 'dotted' : look.type,
    opacity: isStale ? 0.5 : light ? 0.45 : 0.8, curveness };
}

function tip(rows) {
  return rows.filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => (k ? `<b>${escape(k)}</b> ${escape(v)}` : `<b>${escape(v)}</b>`)).join('<br/>');
}

const roundRect = (w, h, r, top, bottom) => {
  const a = top ? r : 0;
  const b = bottom ? r : 0;
  const n = (v) => round(v);
  return `path://M${n(a)} 0H${n(w - a)}Q${n(w)} 0 ${n(w)} ${n(a)}V${n(h - b)}Q${n(w)} ${n(h)} ${n(w - b)} ${n(h)}H${n(b)}Q0 ${n(h)} 0 ${n(h - b)}V${n(a)}Q0 0 ${n(a)} 0Z`;
};

// The band: the banner (when the model is old), the layer's note, the legend. Returns its height and its elements.
function band(width, font, banner) {
  const lineH = font + 8;
  const children = [];
  const icons = [];
  let y = 4;
  const left = CONFIG.margin;
  if (banner) {
    children.push({ type: 'text', id: 'banner', x: left, y, style: { text: banner, fill: COLOR.banner, font: `bold ${font + 1}px ${FONT}`, verticalAlign: 'top' } });
    y += lineH + 2;
  }
  const words = view.note.split(' ');
  const lines = [''];
  for (const word of words) {
    const next = lines[lines.length - 1] ? `${lines[lines.length - 1]} ${word}` : word;
    if (textWidth(next, font) > width - 2 * left && lines[lines.length - 1]) lines.push(word);
    else lines[lines.length - 1] = next;
  }
  children.push({ type: 'text', id: 'note', x: left, y, style: { text: lines.join('\n'), fill: COLOR.muted, font: `${font}px ${FONT}`, lineHeight: lineH, verticalAlign: 'top' } });
  y += lines.length * lineH + 4;
  // Legend entries: [draw(x, y) -> elements, text].
  const entries = [];
  const sample = 16;
  for (const key of view.legend) {
    // The graphic component has no path element: a kind's icon is a node of the fixed legend series (see option()).
    entries.push([(x, yy) => { icons.push({ id: `legend:${key}`, x: x + sample / 2, y: yy + sample / 2, symbol: `path://${ICON[key]}`, symbolSize: sample,
      symbolKeepAspect: true, itemStyle: { color: ICON_COLOR[key] }, label: { show: false } }); return []; }, ICON_LABEL[key]]);
  }
  if (VIEW_NAME === 'l2') {
    entries.push([(x, yy) => [{ type: 'rect', x, y: yy + 2, shape: { x: 0, y: 0, width: sample + 4, height: sample - 4, r: 2 }, style: { fill: COLOR.port } }], 'port with a cable']);
    entries.push([(x, yy) => [{ type: 'rect', x, y: yy + 2, shape: { x: 0, y: 0, width: sample + 4, height: sample - 4, r: 2 }, style: { fill: 'transparent', stroke: COLOR.portFree, lineWidth: 1.2 } }], 'free port']);
  }
  if (view.links.length) {
    for (const c of ['confirmed', 'observed', 'declared', 'inferred']) {
      const look = LINE[c];
      entries.push([(x, yy) => [{ type: 'line', x, y: yy, shape: { x1: 0, y1: sample / 2, x2: 24, y2: sample / 2 },
        style: { stroke: COLOR.link, lineWidth: look.width, lineDash: look.type === 'dashed' ? [5, 3] : look.type === 'dotted' ? [1.5, 3] : null } }], `${c} link`]);
    }
    entries.push([(x, yy) => [{ type: 'line', x, y: yy, shape: { x1: 0, y1: sample / 2, x2: 24, y2: sample / 2 }, style: { stroke: COLOR.stale, lineWidth: 1.4, lineDash: [1.5, 3] } }], 'stale link']);
  }
  entries.push([(x, yy) => [{ type: 'circle', x, y: yy, shape: { cx: sample / 2, cy: sample / 2, r: sample / 2 - 2 }, style: { fill: 'transparent', stroke: COLOR.muted, lineWidth: 1.4, lineDash: [3, 2] } }], 'unknown: no evidence of the relationship']);
  entries.push([(x, yy) => [{ type: 'circle', x, y: yy, shape: { cx: sample / 2, cy: sample / 2, r: sample / 2 - 2 }, style: { fill: COLOR.stale } }], `stale: evidence older than ${CONFIG.staleSeconds / 60} min (label says since when)`]);
  let x = left;
  for (const [draw, text] of entries) {
    const w = 28 + textWidth(text, font) + 18;
    if (x > left && x + w > width - left) {
      x = left;
      y += lineH + 2;
    }
    children.push(...draw(x, y + (lineH - sample) / 2 - 2));
    children.push({ type: 'text', x: x + 28, y, style: { text, fill: COLOR.text, font: `${font}px ${FONT}`, verticalAlign: 'top' } });
    x += w;
  }
  y += lineH + 6;
  return { height: y, icons, group: { type: 'group', id: 'band', $action: 'replace', x: 0, y: 0, info: { bottom: y }, children } };
}

function build(m, width, height, now) {
  const M = index(m);
  const snapshotAge = now / 1000 - m.snapshot;
  const banner = !Number.isFinite(m.snapshot) ? 'No topology model in the last 7 days: the inventory job has not pushed one.'
    : snapshotAge > CONFIG.snapshotStaleSeconds ? `The topology model is ${ago(snapshotAge).replace(' ago', '')} old: this is the last one pushed, not the current state.` : '';
  const font0 = metrics(width, 1).font;
  const top = band(width, Math.max(12, font0 - 1), banner);
  const area = [CONFIG.margin, top.height, width - 2 * CONFIG.margin, height - top.height - CONFIG.margin];
  const p = ARRANGE[view.layout](m, M, area[2], area[3]);
  const mt = p.mt;
  const ox = area[0] + Math.max(0, (area[2] - p.width) / 2);
  const oy = area[1] + Math.max(0, (area[3] - p.height) / 2);
  const items = [];
  const describe = (id, extra) => {
    const l = M.label(id);
    return tip([['', l.name], ['kind', l.kind + (l.group ? ` (${l.group})` : '')], ['id', id], ['evidence', l.evidence],
      ['confidence', l.confidence], ['state', stale(m, id, now) ? 'stale' : 'current'], ['last seen', ago(now / 1000 - m.seen.get(id))], ...(extra || [])]);
  };
  const labelText = (id) => {
    const isStale = stale(m, id, now);
    return M.name(id) + (isStale ? `  · ${ago(now / 1000 - m.seen.get(id))}` : '');
  };
  // Cards first: drawn under what they hold.
  for (const c of p.cards) {
    const x = ox + c.x;
    const y = oy + c.y;
    const l = c.entity ? M.label(c.entity) : null;
    const isStale = c.entity ? stale(m, c.entity, now) : false;
    const holds = c.compact ? [] : [['holds', c.count]];
    const tipText = c.entity ? describe(c.entity, holds) : tip([['', c.title], ...holds]);
    items.push({ id: `box:${c.key}`, x: x + c.w / 2, y: y + c.h / 2, symbol: roundRect(c.w, c.h, CONFIG.radius, true, true), symbolSize: [c.w, c.h],
      itemStyle: { color: COLOR.card, borderColor: isStale ? COLOR.stale : COLOR.cardBorder, borderWidth: 1, borderType: isStale || !l ? 'dashed' : 'solid' },
      label: { show: false }, emphasis: { disabled: true }, tip: tipText, rect: [x, y, c.w, c.h], radius: CONFIG.radius });
    const left = c.headerAt === 'left';
    const hw = left ? c.headerW : c.w;
    const hh = left ? c.h : mt.header;
    const hx = x;
    const hy = c.headerAt === 'bottom' ? y + c.h - hh : y;
    const text = `{t|${c.title}}${left || c.compact || c.count === null ? '' : `  {c|${c.count}}`}${isStale ? `  {c|· ${ago(now / 1000 - m.seen.get(c.entity))}}` : ''}`;
    // A card that links reach (the overview's) has its header node on its top edge, the strip drawn under that point:
    // a link ends on the card's edge, and a click on the header highlights the card's links.
    const hd = c.dock === 'top' ? 0 : c.dock === 'bottom' ? hh : hh / 2;
    items.push({ id: `head:${c.key}`, x: hx + hw / 2, y: hy + hd, symbolOffset: [0, hh / 2 - hd], edge: c.dock || '',
      symbol: left || c.compact ? roundRect(hw, hh, CONFIG.radius, true, true) : roundRect(hw, hh, CONFIG.radius, c.headerAt !== 'bottom', c.headerAt === 'bottom'),
      symbolSize: [hw, hh], itemStyle: { color: COLOR.header, borderWidth: 0 },
      label: { show: true, position: 'insideLeft', distance: mt.pad + mt.icon + 8, width: Math.max(10, hw - mt.icon - 3 * mt.pad), overflow: 'truncate',
        rich: { t: { fontSize: mt.font + 1, fontWeight: 'bold', color: isStale ? COLOR.stale : COLOR.text, fontFamily: FONT }, c: { fontSize: mt.font, color: COLOR.muted, fontFamily: FONT } } },
      text, tip: tipText, rect: [hx, hy, hw, hh] });
    const iconColor = isStale ? COLOR.stale : ICON_COLOR[c.icon] || COLOR.muted;
    items.push({ id: `hicon:${c.key}`, x: hx + mt.pad + mt.icon / 2, y: left ? hy + mt.header / 2 + mt.pad : hy + hh / 2, symbol: `path://${ICON[c.icon] || ICON.device}`,
      symbolSize: mt.icon, symbolKeepAspect: true, itemStyle: { color: iconColor }, label: { show: false }, tip: tipText });
  }
  for (const c of p.cells) {
    const l = M.label(c.id);
    const isStale = stale(m, c.id, now);
    const x = ox + c.x;
    const y = oy + c.y;
    items.push({ id: c.key, x: x + mt.icon / 2 + 6, y: y + c.h / 2, symbol: `path://${ICON[iconKey(l)]}`, symbolSize: mt.icon, symbolKeepAspect: true,
      itemStyle: nodeStyle(l, isStale),
      label: { show: true, position: 'right', distance: 6, width: Math.max(10, c.w - mt.icon - 20), overflow: 'truncate', fontSize: mt.font,
        color: isStale ? COLOR.stale : COLOR.text, fontFamily: FONT },
      text: labelText(c.id), tip: describe(c.id), rect: [x, y, c.w, c.h], entity: c.id });
  }
  const cabled = new Map();
  for (const e of M.edges) if (e.kind === 'cable') for (const end of [e.source, e.target]) cabled.set(end, e);
  for (const c of p.ports) {
    const l = M.label(c.id);
    const e = cabled.get(c.id);
    const isStale = e ? stale(m, e.id, now) : false;
    const x = ox + c.x;
    const y = oy + c.y;
    const fill = !e ? 'transparent' : isStale ? COLOR.stale : COLOR.port;
    // A port with a cable sits on the edge its cable leaves from (the square drawn inside the port's cell under that
    // point): the cable starts at the port's edge and crosses no neighbouring port.
    const dy = c.edge === 'top' ? 0 : c.edge === 'bottom' ? c.h : c.h / 2;
    items.push({ id: c.key, x: x + c.w / 2, y: y + dy, symbolOffset: [0, c.h / 2 - dy], edge: c.edge, symbol: 'roundRect', symbolSize: [c.w - 6, c.h - 8],
      itemStyle: { color: fill, borderColor: e ? fill : COLOR.portFree, borderWidth: 1.2, borderType: e && e.confidence === 'declared' ? 'dashed' : 'solid',
        opacity: e && e.confidence === 'declared' ? 0.85 : 1 },
      label: { show: true, position: 'inside', width: c.w - 10, overflow: 'truncate', fontSize: mt.font, color: e ? COLOR.portText : COLOR.muted, fontFamily: FONT },
      text: l.name, tip: describe(c.id, [['cable', e ? `${e.evidence}, ${e.confidence}` : 'none recorded']]), rect: [x, y, c.w, c.h], entity: c.id, port: true });
  }
  for (const n of p.notes) {
    items.push({ id: n.key, x: ox + n.x, y: oy + n.y + n.h / 2, symbolSize: 0, label: { show: true, position: 'right', distance: 0, width: n.w, overflow: 'truncate',
      fontSize: mt.font, fontStyle: 'italic', color: COLOR.muted, fontFamily: FONT }, emphasis: { disabled: true }, text: n.text, tooltip: { show: false }, rect: [ox + n.x, oy + n.y, n.w, n.h] });
  }
  for (const t of p.titles) {
    items.push({ id: t.key, x: ox + t.x, y: oy + t.y + t.h / 2, symbolSize: 0, label: { show: true, position: 'right', distance: 0, width: t.w, overflow: 'truncate',
      fontSize: mt.font + 1, fontWeight: 'bold', color: COLOR.muted, fontFamily: FONT }, emphasis: { disabled: true }, text: t.text, tooltip: { show: false }, rect: [ox + t.x, oy + t.y, t.w, t.h] });
  }
  // The links of the view between what it draws; in the overview a cable is drawn between the two devices.
  const links = [];
  const shown = new Map();
  const at = new Map(items.map((i) => [i.id, i]));
  for (const e of M.edges) {
    if (!view.links.includes(e.kind)) continue;
    let source = e.source;
    let target = e.target;
    if (VIEW_NAME === 'overview') {
      source = M.label(source).parent || source;
      target = M.label(target).parent || target;
    }
    const a = p.where.get(source);
    const b = p.where.get(target);
    if (!a || !b || a === b || !at.has(a) || !at.has(b)) continue;
    const isStale = stale(m, e.id, now);
    const rows = tip([['', `${e.kind}: ${e.source} → ${e.target}`], ['ports', [e.source_port, e.target_port].filter(Boolean).join(' – ')],
      ['evidence', e.evidence], ['confidence', e.confidence], ['state', isStale ? 'stale' : 'current'], ['last seen', ago(now / 1000 - m.seen.get(e.id))]]);
    const key = [a, b].sort().join('>');
    const drawn = shown.get(key);
    if (drawn) {
      drawn.tip += `<br/><br/>${rows}`; // the line keeps the style of the first link by id; the tooltip names each
      continue;
    }
    const level = Math.abs(at.get(a).y - at.get(b).y) < 1;
    const curve = VIEW_NAME === 'applications' ? 0.08 : level ? 0.3 : 0;
    const link = { source: a, target: b, lineStyle: lineStyle(e, isStale, curve, VIEW_NAME === 'applications'), tip: rows };
    shown.set(key, link);
    links.push(link);
  }
  // Anchors at the panel's corners: ECharts maps the drawing's bounding box onto the panel, so these keep it 1:1.
  for (const [key, x, y] of [['anchor:0', 0, 0], ['anchor:1', width, height]]) {
    items.push({ id: key, x, y, symbolSize: 0, label: { show: false }, emphasis: { disabled: true }, tooltip: { show: false }, band: top.height, font: mt.font });
  }
  const ids = new Set();
  const unique = items.filter((i) => (ids.has(i.id) ? false : ids.add(i.id)));
  return { items: unique, links: links.filter((l) => ids.has(l.source) && ids.has(l.target) && l.source !== l.target), band: top };
}

function option(m, width, height, now) {
  const { items, links, band: top } = build(m, width, height, now);
  return {
    backgroundColor: 'transparent',
    animation: false,
    tooltip: { show: true, trigger: 'item', confine: true, backgroundColor: '#1f2329', borderColor: '#3a3f47',
      textStyle: { color: COLOR.text, fontSize: 13 }, formatter: (p) => (p.data && p.data.tip) || '' },
    graphic: [top.group],
    series: [{
      id: 'topology', type: 'graph', layout: 'none', coordinateSystem: 'view', left: 0, top: 0, right: 0, bottom: 0,
      roam: true, scaleLimit: { min: CONFIG.zoom[0], max: CONFIG.zoom[1] }, nodeScaleRatio: 1, draggable: false,
      label: { formatter: (p) => (p.data && p.data.text) || '' },
      emphasis: { focus: 'adjacency', lineStyle: { width: 3, opacity: 1 } },
      blur: { itemStyle: { opacity: 0.18 }, lineStyle: { opacity: 0.06 }, label: { opacity: 0.25 } },
      edgeSymbol: ['none', 'none'],
      data: items,
      links,
    }, {
      // The legend's icons: a second graph without roam, silent, its own anchors at the panel's corners (fixed in place).
      id: 'legend', type: 'graph', layout: 'none', coordinateSystem: 'view', left: 0, top: 0, right: 0, bottom: 0, roam: false,
      silent: true, draggable: false, tooltip: { show: false }, emphasis: { disabled: true },
      data: [...top.icons, { id: 'legend-anchor:0', x: 0, y: 0, symbolSize: 0 }, { id: 'legend-anchor:1', x: width, y: height, symbolSize: 0 }],
      links: [],
    }],
  };
}

function run() {
  const now = Date.now();
  const m = model();
  const width = chart.getWidth();
  const height = chart.getHeight();
  if (!chart.topologyClick) {
    // A click keeps a node's neighbours highlighted (the rest dimmed) until the next click on the background.
    chart.topologyClick = true;
    chart.on('click', (p) => {
      chart.dispatchAction({ type: 'downplay', seriesIndex: 0 });
      const id = String((p && p.data && p.data.id) || '');
      if (p && p.seriesIndex === 0 && p.dataType === 'node' && !/^(box|hicon|title|note):/.test(id)) chart.dispatchAction({ type: 'highlight', seriesIndex: 0, dataIndex: p.dataIndex });
    });
    chart.getZr().on('click', (e) => { if (!e.target) chart.dispatchAction({ type: 'downplay', seriesIndex: 0 }); });
  }
  return { version: 2, notMerge: false, option: option(m, width, height, now) };
}

return run();
