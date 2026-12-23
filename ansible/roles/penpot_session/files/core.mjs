// Managed by homelab-iac (ansible/roles/penpot_session; #696, docs/guides/penpot-agent-sessions.md).
// The design session's logic without I/O: tabs and their readiness, leases, the command lock, idleness and every
// refusal. supervisor.mjs gives it a driver (the browser, the MCP check) and a clock; tests/penpot-session.py gives it
// fakes. Nothing here reads a credential, opens a socket or starts a process.
import { randomBytes } from "node:crypto";

export const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
export const NIL_UUID = "00000000-0000-0000-0000-000000000000";
export const KEY = /^[a-z][a-z0-9-]{1,16}$/;
export const LEASE = /^[0-9a-f]{32}$/;
export const OPS = ["start", "status", "connect", "release", "stop", "view"];
// A tab whose plugin has not reported "connected" for this long while ready is reloaded and connected again.
export const STALE_MS = 60_000;
// A supervisor with no browser (a status call, a refusal) leaves after this long without a request.
export const EMPTY_IDLE_MS = 60_000;

// The prototype viewer (#762): one tab per session, its own, beside the plugin tabs. It counts in max_tabs (the memory
// budget's arithmetic, tests/penpot-session.py) and never is, replaces, navigates or closes a plugin tab.
export const VIEW_ACTIONS = ["open", "click", "hover", "scroll", "goto", "layout", "screenshot", "errors", "close"];
// The declared viewports (CSS pixels): a laptop, a tablet held upright, a phone.
export const VIEWPORTS = { desktop: { width: 1440, height: 900 }, tablet: { width: 834, height: 1194 }, phone: { width: 390, height: 844 } };
export const VIEW_MAX_INDEX = 9999;
export const VIEW_MAX_SCROLL = 20_000;
export const VIEW_MAX_CHILDREN = 500;
export const VIEW_MAX_ERRORS = 50;
export const SCREENSHOT_MAX_BYTES = 8 * 1024 * 1024;
export const SCREENSHOT_KEEP = 20;
export const SCREENSHOT_NAME = /^view-[0-9]{13}-[0-9]{4}[.]png$/;

// Penpot 2.20.0's viewer route (frontend/src/app/main/ui/routes.cljs: ["/view" :viewer]; router.cljs, resolve: the
// route travels in the query string, ?screen=<name>&<params>; ui.cljs reads file-id, page-id, index, section,
// interactions-mode, frame-id and share-id for :viewer). Built here only, from checked ids.
export function viewerUrl(base, { file, page, index = 0 }) {
  const query = new URLSearchParams({ screen: "viewer", "file-id": file, "page-id": page, section: "interactions", index: String(index) });
  return `${base}/?${query}`;
}

// Whether an address is a viewer route of the session's Penpot: same origin, the root path, screen=viewer, a file id,
// the interactions section, no share link. The viewer tab loads nothing else: a navigation elsewhere is aborted before
// it leaves (the driver's route), an address change of the application itself elsewhere closes the tab.
export function isViewerUrl(url, base) {
  let parsed;
  try { parsed = new URL(url); } catch { return false; }
  const params = parsed.searchParams;
  return parsed.origin === new URL(base).origin && parsed.pathname === "/" && !parsed.hash.includes("screen=")
    && params.getAll("screen").length === 1 && params.get("screen") === "viewer" && UUID.test(params.get("file-id") ?? "")
    && ["interactions", null].includes(params.get("section")) && !params.has("share-id");
}

// The current board's index, as the viewer keeps it in its address (index=).
export function viewerIndex(url) {
  try {
    const value = new URL(url).searchParams.get("index");
    return /^[0-9]{1,4}$/.test(value ?? "") ? Number(value) : null;
  } catch {
    return null;
  }
}

function finite(n) {
  return typeof n === "number" && Number.isFinite(n) ? Math.round(n * 10) / 10 : null;
}

function boxOf(entry) {
  const box = { x: finite(entry.x), y: finite(entry.y), width: finite(entry.width), height: finite(entry.height) };
  return Object.values(box).every((v) => v !== null) ? box : null;
}

// Why a layout has no positions (#794): fixed texts, the only ones a layout carries.
export const LAYOUT_UNAVAILABLE = {
  boards: "the viewer shows no list of boards (its thumbnails): the board is not known",
  drawing: "the board's drawing is not in the viewer's page",
  page: "the board is not a board of the file's page",
  bounds: "the board is drawn past its own box (a shadow, a blur, an outer stroke or content outside it): positions are not offered",
};

// A shape's field in Penpot's JSON answer, whichever case it comes in (pages-index or pagesIndex).
function field(object, kebab) {
  if (!object || typeof object !== "object") return undefined;
  return object[kebab] ?? object[kebab.replace(/-([a-z])/g, (_, c) => c.toUpperCase())];
}

// The objects of a page of a file as get-file answers it (no features asked for: the server resolves the pointer
// maps itself, backend rpc/commands/files.clj), or null.
export function pageObjects(file, page) {
  const pages = field(field(file, "data"), "pages-index");
  const objects = pages && typeof pages === "object" && UUID.test(page ?? "") ? field(pages[page], "objects") : null;
  return objects && typeof objects === "object" ? objects : null;
}

// A shape's box in the file's coordinates: its corners (points: rotation included), else its selrect.
function extent(shape, own = false) {
  const points = field(shape, "points");
  if (!own && Array.isArray(points) && points.length >= 3 && points.every((p) => finite(p && p.x) !== null && finite(p && p.y) !== null)) {
    const xs = points.map((p) => p.x);
    const ys = points.map((p) => p.y);
    return { x: Math.min(...xs), y: Math.min(...ys), width: Math.max(...xs) - Math.min(...xs), height: Math.max(...ys) - Math.min(...ys) };
  }
  const r = field(shape, "selrect") ?? shape;
  const box = { x: r.x, y: r.y, width: r.width, height: r.height };
  return Object.values(box).every((v) => typeof v === "number" && Number.isFinite(v)) ? box : null;
}

// The layout of the board the viewer shows, from the file's own data (#794): Penpot 2.20.0 draws the board on a canvas
// (viewer/viewport_wasm.cljs), so its shapes are not elements of the page. The page gives only where the board is drawn:
// the svg over the canvas, of the board's bounds (viewer.cljs, calculate-size: its view box "0 0 <bounds' width>
// <bounds' height>", laid at the bounds' origin, scaled by the zoom). The bounds are the board's own box unless it is
// drawn past it (shadow, blur, outer stroke, content shown outside): a view box of the board's size says they are the
// same, and only then are positions offered. Ids and boxes only; hidden shapes and their content are left out.
// objects: the page's (pageObjects); board: its id; drawing: the svg's box in the viewport and its view box.
export function boardLayout(objects, board, drawing) {
  const frame = objects && UUID.test(board ?? "") ? objects[board] : null;
  if (!frame || field(frame, "type") !== "frame" || field(frame, "parent-id") !== NIL_UUID) {
    return { board: null, unavailable: LAYOUT_UNAVAILABLE.page };
  }
  const own = extent(frame, true);
  const view = drawing && drawing.viewBox;
  const near = (a, b) => typeof a === "number" && typeof b === "number" && Math.abs(a - b) <= 0.5;
  if (!own || !view || !boxOf(drawing) || !(view.width > 0 && view.height > 0)) return { board, unavailable: LAYOUT_UNAVAILABLE.drawing };
  if (!near(view.x, 0) || !near(view.y, 0) || !near(view.width, own.width) || !near(view.height, own.height)) {
    return { board, unavailable: LAYOUT_UNAVAILABLE.bounds };
  }
  const sx = drawing.width / view.width;
  const sy = drawing.height / view.height;
  const at = (e) => ({ x: drawing.x + (e.x - own.x) * sx, y: drawing.y + (e.y - own.y) * sy, width: e.width * sx, height: e.height * sy });
  const children = [];
  const seen = new Set([board]);
  let total = 0;
  // Depth first, in the board's order (a parent's shapes, bottom first: the order Penpot draws them in).
  const stack = [...(field(frame, "shapes") ?? [])].reverse();
  while (stack.length) {
    const id = stack.pop();
    if (typeof id !== "string" || seen.has(id)) continue;
    seen.add(id);
    const shape = objects[id];
    if (!shape || field(shape, "hidden") === true) continue;
    const e = extent(shape);
    if (e && UUID.test(id)) {
      total += 1;
      if (children.length < VIEW_MAX_CHILDREN) children.push({ id, ...at(e) });
    }
    stack.push(...[...(field(shape, "shapes") ?? [])].reverse());
  }
  return { board, boardBox: at(own), children, total };
}

// What the page gave for the layout, reduced to ids, positions and sizes (no text, no name), bounded.
export function layoutReport(raw, url) {
  const ids = new Set();
  const boxes = (list, max) => {
    const out = [];
    for (const entry of Array.isArray(list) ? list : []) {
      if (out.length >= max) break;
      const box = entry && UUID.test(entry.id ?? "") && !ids.has(entry.id) ? boxOf(entry) : null;
      if (box) {
        ids.add(entry.id);
        out.push({ id: entry.id, ...box });
      }
    }
    return out;
  };
  const r = raw && typeof raw === "object" ? raw : {};
  const board = UUID.test(r.board ?? "") ? r.board : null;
  const boardBox = board && r.boardBox ? boxOf(r.boardBox) : null;
  if (board) ids.add(board);
  const overlays = boxes(r.overlays, 20);
  const children = boxes(r.children, VIEW_MAX_CHILDREN);
  const total = Number.isInteger(r.total) && r.total >= 0 ? r.total : children.length;
  const unavailable = Object.values(LAYOUT_UNAVAILABLE).includes(r.unavailable) ? { unavailable: r.unavailable } : {};
  return { index: viewerIndex(url), board, boardBox, overlays, children, truncated: Math.max(0, total - children.length), ...unavailable };
}

const REDACT = /(bearer\s+|(?:auth-token|token|key|password|secret|signature|credential)=)[^\s&;,"']+/gi;
// What a terminal could act on: C0 and C1 controls, DEL, and the invisible and bidirectional formatting characters
// (zero-width, line and paragraph separators, embeddings, overrides, isolates, the byte order mark).
const UNSAFE = /[\u0000-\u001f\u007f-\u009f\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb]/g;
// The console errors, page errors and failed requests since the last call, as safe text: one line, at most 200
// characters, credentials-looking values redacted (X-Amz-Signature= and X-Amz-Credential= of a presigned address
// included), no control or bidirectional character; a request by its method, origin and path (no query) and its status
// or the browser's error code; at most VIEW_MAX_ERRORS, the rest counted.
export function errorReport(raw, base) {
  const text = (value) => String(value ?? "").split(/\r?\n/, 1)[0].replace(UNSAFE, " ").replace(REDACT, "$1…").slice(0, 200);
  const where = (value) => {
    try {
      const u = new URL(String(value));
      return u.origin === new URL(base).origin ? u.pathname : `${u.protocol}//${u.hostname}/…`;
    } catch {
      return "?";
    }
  };
  const entries = Array.isArray(raw && raw.entries) ? raw.entries : [];
  const out = [];
  for (const e of entries) {
    if (out.length >= VIEW_MAX_ERRORS) break;
    if (!e || !["console", "page", "request", "viewer"].includes(e.kind)) continue;
    if (e.kind === "request") {
      const failure = /^net::[A-Z_]{2,48}$/.test(e.failure ?? "") ? e.failure : e.failure ? "failed" : null;
      out.push({ kind: "request", method: /^[A-Z]{3,7}$/.test(e.method ?? "") ? e.method : "?", path: where(e.url),
        status: Number.isInteger(e.status) ? e.status : null, failure });
    } else {
      out.push({ kind: e.kind, text: text(e.text) });
    }
  }
  const dropped = (Number.isInteger(raw && raw.dropped) ? raw.dropped : 0) + Math.max(0, entries.length - out.length);
  return { errors: out, dropped };
}

// The screenshots to remove so that the newest SCREENSHOT_KEEP - 1 stay beside the next one (names sort by time).
export function screenshotPlan(names) {
  const own = (Array.isArray(names) ? names : []).filter((n) => SCREENSHOT_NAME.test(n)).sort();
  return own.slice(0, Math.max(0, own.length - (SCREENSHOT_KEEP - 1)));
}

// The request's arguments for a viewer action, checked; anything else is a refusal before the browser is touched.
export function viewArguments(r) {
  const action = r.action;
  if (!VIEW_ACTIONS.includes(action)) throw new Refusal(`unknown view action ${JSON.stringify(action)}: ${VIEW_ACTIONS.join(", ")}`);
  const int = (value, low, high) => Number.isInteger(value) && value >= low && value <= high;
  if (action === "open") {
    if (!UUID.test(r.file ?? "")) throw new Refusal("a file id is a lowercase UUID");
    if (r.page !== undefined && r.page !== null && !UUID.test(r.page)) throw new Refusal("a page id is a lowercase UUID");
    const viewport = r.viewport ?? "desktop";
    if (!Object.hasOwn(VIEWPORTS, viewport)) throw new Refusal(`viewport: one of ${Object.keys(VIEWPORTS).join(", ")}`);
    const index = r.index ?? 0;
    if (!int(index, 0, VIEW_MAX_INDEX)) throw new Refusal(`index: a board's position, 0 to ${VIEW_MAX_INDEX}`);
    return { action, file: r.file, page: r.page ?? null, viewport, index };
  }
  if (action === "click" || action === "hover") {
    if (r.shape !== undefined && r.shape !== null) {
      if (!UUID.test(r.shape) || r.x !== undefined || r.y !== undefined) throw new Refusal("a shape id (a lowercase UUID), or x and y: not both");
      return { action, shape: r.shape };
    }
    if (!(typeof r.x === "number" && typeof r.y === "number" && Number.isFinite(r.x) && Number.isFinite(r.y))) {
      throw new Refusal("x and y in CSS pixels of the viewport, or a shape id");
    }
    return { action, x: r.x, y: r.y };
  }
  if (action === "scroll") {
    const dx = r.dx ?? 0;
    const dy = r.dy ?? 0;
    if (!int(dx, -VIEW_MAX_SCROLL, VIEW_MAX_SCROLL) || !int(dy, -VIEW_MAX_SCROLL, VIEW_MAX_SCROLL) || (dx === 0 && dy === 0)) {
      throw new Refusal(`dx and dy: whole pixels, at most ${VIEW_MAX_SCROLL} either way, not both 0`);
    }
    return { action, dx, dy };
  }
  if (action === "goto") {
    if (r.step !== undefined && r.step !== null) {
      if (!["next", "prev"].includes(r.step) || r.index !== undefined) throw new Refusal("step: next or prev, or an index: not both");
      return { action, step: r.step };
    }
    if (!int(r.index, 0, VIEW_MAX_INDEX)) throw new Refusal(`index: a board's position, 0 to ${VIEW_MAX_INDEX}`);
    return { action, index: r.index };
  }
  return { action };
}

// The session's counters for its monitoring (#762, penpot-session-metrics): cumulative, kept by the supervisor in its
// state directory across restarts and idle stops, so that a counter only ever rises. Steps are the readiness
// sequence's; nothing here names a file, a session id or an address.
export const READINESS_STEPS = ["starting", "signing-in", "opening", "connecting", "verifying"];
export function restoreCounters(raw) {
  const count = (v) => (Number.isSafeInteger(v) && v >= 0 ? v : 0);
  const r = raw && typeof raw === "object" ? raw : {};
  const steps = r.readinessFailures && typeof r.readinessFailures === "object" ? r.readinessFailures : {};
  return {
    readinessFailures: Object.fromEntries(READINESS_STEPS.map((s) => [s, count(steps[s])])),
    signinRefused: count(r.signinRefused),
    startFailures: count(r.startFailures),
    repairFailures: count(r.repairFailures),
    browserLost: count(r.browserLost),
    lastReady: count(r.lastReady), // milliseconds since the epoch, 0: never
  };
}

export class Refusal extends Error {}
// A reason written by this program, safe to show a consumer and to log. Nothing else is ever passed on: the text of a
// driver's error (Playwright's call log can list request headers, the session cookie among them) or of a server's
// answer stays inside the process; a consumer sees "<step>: timeout" or "<step>: failed" instead (review B1).
export class Reason extends Error {}
// The session answers as another profile or with another file open: the tab is not what it claims to be.
export class Mismatch extends Reason {}
// The MCP server says, definitively, that it holds no such session (after an MCP pod restart the tab's plugin
// reconnects under a new session id, or not at all): the tab's session id is dead and the tab is repaired (review N1).
// A timeout or an HTTP error is not this: it changes nothing.
export class Gone extends Reason {}

// The plugin's report, as any frame of the page can post it (exposeBinding): a status of a few lowercase letters and a
// session id of letters, digits and = _ -, or nothing; anything else is "invalid" and no session id (review N3). Only
// these reach a tab, a consumer or the log.
export const PLUGIN_STATUS = /^[a-z-]{1,24}$/;
export const PLUGIN_SESSION = /^[A-Za-z0-9=_-]{8,128}$/;
export function pluginReport(status, sessionId) {
  const s = typeof status === "string" && PLUGIN_STATUS.test(status) ? status : "invalid";
  const id = typeof sessionId === "string" && PLUGIN_SESSION.test(sessionId) ? sessionId : null;
  return { status: s, sessionId: s === "invalid" ? null : id };
}

// What a restart restores (review N2). lastResult: systemd's $SERVICE_RESULT for the previous run, written by the
// unit's ExecStopPost ("success" for a stop, an idle exit or a SIGTERM; "oom-kill", "exit-code", "signal", ... when it
// failed); failures: how many runs in a row failed before it. After a run that ended well, every saved tab; after one
// failed run, one tab (the first saved), so that a tab that exhausted memory is not reopened with the others; after
// two in a row, none: the consumers start their files again. Returns { files, failures, note }.
export function restorePlan(files, lastResult, failures) {
  const saved = (Array.isArray(files) ? files : []).filter((f) => UUID.test(f));
  const result = /^[a-z-]{1,32}$/.test(lastResult ?? "") ? lastResult : "unknown";
  if (result === "success") return { files: saved, failures: 0, note: null };
  const failed = (Number.isInteger(failures) && failures >= 0 ? failures : 0) + 1;
  const keep = failed === 1 ? saved.slice(0, 1) : [];
  return { files: keep, failures: failed,
    note: `the previous run ended with ${result} (${failed} in a row): ${keep.length} of ${saved.length} tab(s) restored` };
}

export function reason(step, error) {
  if (error instanceof Reason || error instanceof Refusal) return error.message;
  const name = error && error.name;
  return `${step}: ${name === "TimeoutError" || name === "AbortError" ? "timeout" : "failed"}`;
}

export function checkConfig(c) {
  const problems = [];
  if (!KEY.test(c.key ?? "")) problems.push("key");
  if (!/^https:\/\/[a-z0-9.-]+$/.test(c.base_url ?? "")) problems.push("base_url");
  for (const name of ["max_tabs", "idle_minutes", "lease_minutes", "max_concurrent_sessions"]) {
    if (!Number.isInteger(c[name]) || c[name] < 1) problems.push(name);
  }
  if (problems.length) throw new Error(`invalid configuration: ${problems.join(", ")}`);
  return c;
}

// How many other sessions run on the host: the instance cgroups below the sessions' slice that hold a process,
// without the caller's own. entries: [{ name, procs }] as read from the slice's directory.
export function otherSessions(entries, own) {
  return entries.filter((e) => /^penpot-session@[a-z0-9-]+\.service$/.test(e.name) && e.name !== own && e.procs > 0).length;
}

// One JSON-RPC answer from the MCP endpoint's body: plain JSON, or Server-Sent Events whose data lines carry it.
export function mcpMessage(contentType, text, id) {
  const candidates = [];
  if ((contentType ?? "").includes("text/event-stream")) {
    for (const event of text.split(/\r?\n\r?\n/)) {
      const data = event.split(/\r?\n/).filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trimStart()).join("\n");
      if (data) candidates.push(data);
    }
  } else if (text.trim()) {
    candidates.push(text);
  }
  for (const raw of candidates) {
    let message;
    try { message = JSON.parse(raw); } catch { continue; }
    for (const m of Array.isArray(message) ? message : [message]) {
      if (m && m.id === id) return m;
    }
  }
  throw new Reason(`no answer to request ${id} from the MCP endpoint`);
}

// The identity check's answer, wherever the tool put the JSON the check returned (as text, possibly quoted again).
// The server's and the tab's own text are never passed on: a fixed reason per case.
export function identityFrom(message) {
  if (message.error) {
    const text = String(message.error.message ?? "");
    if (/Penpot sessions? (is|are) connected|session.*not (connected|found)/i.test(text)) {
      throw new Gone("MCP: the session is not connected to the server");
    }
    throw new Reason("MCP: the server answered with an error");
  }
  const result = message.result ?? {};
  const text = (result.content ?? []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
  if (result.isError) throw new Reason("the identity check failed in the tab");
  for (const candidate of [text, text.replace(/\\"/g, '"')]) {
    const match = candidate.match(/\{"penpotSessionCheck":\{"user":("[^"]*"|null),"file":("[^"]*"|null)\}\}/);
    if (match) {
      const found = JSON.parse(match[0]).penpotSessionCheck;
      return { user: found.user, file: found.file };
    }
  }
  throw new Reason("the identity check's answer is not in the tool's result");
}

// The read-only check sent through the MCP endpoint: the signed-in profile and the open file, nothing else.
export const IDENTITY_CODE =
  'return JSON.stringify({penpotSessionCheck: {user: penpot.currentUser ? penpot.currentUser.id : null, ' +
  "file: penpot.currentFile ? penpot.currentFile.id : null}});";

export class Session {
  constructor({ config, driver, now = () => Date.now(), token = () => randomBytes(16).toString("hex"), log = () => {}, refuseAll = null, counters = null }) {
    this.config = checkConfig(config);
    this.counters = restoreCounters(counters);
    this.driver = driver;
    this.now = now;
    this.token = token;
    this.log = log;
    this.refuseAll = refuseAll; // the host-wide cap: every command is refused, nothing starts
    this.tabs = new Map(); // file id -> tab
    this.viewer = null; // the prototype viewer's tab: { file, page, viewport, handle }, never in this.tabs
    this.browser = false;
    this.profile = null; // the signed-in profile's id, read again at every readiness
    this.lastActivity = now();
    this.queue = Promise.resolve();
    this.exitCode = null; // set when the supervisor must leave: 0 stopped or idle, 1 browser lost (systemd restarts it)
  }

  // Every command and every repair runs alone, in arrival order: two starts for one file never open two tabs.
  serialized(work) {
    const run = this.queue.then(work, work);
    this.queue = run.catch(() => {});
    return run;
  }

  async handle(request) {
    try {
      // status reads only: it answers at once, also while a start waits for its readiness.
      if (request && request.op === "status" && !this.refuseAll) return { ok: true, ...this.status() };
      return await this.serialized(() => this.dispatch(request ?? {}));
    } catch (error) {
      if (!(error instanceof Refusal)) this.log(`command failed: ${reason("command", error)}`);
      return { ok: false, error: error instanceof Refusal ? error.message : `failed: ${reason("command", error)}` };
    }
  }

  async dispatch(request) {
    const { op, file, lease } = request;
    if (!OPS.includes(op)) throw new Refusal(`unknown command ${JSON.stringify(op)}`);
    if (this.refuseAll) throw new Refusal(this.refuseAll);
    // Decided to stop (stop, idle) or lost the browser: nothing more is done here; the next command after the unit
    // ended starts it again through its socket.
    if (this.exitCode !== null) throw new Refusal("the session is stopping: send the command again in a few seconds");
    if (op === "status") return { ok: true, ...this.status() };
    if (op === "stop") return this.stop();
    if (op === "view") return this.viewCommand(viewArguments(request));
    if (!UUID.test(file ?? "")) throw new Refusal("a file id is a lowercase UUID");
    if (lease !== undefined && lease !== null && !LEASE.test(lease)) throw new Refusal("malformed lease");
    this.lastActivity = this.now();
    if (op === "start") return this.start(file);
    if (op === "connect") return this.connect(file, lease);
    return this.release(file, lease);
  }

  async start(file) {
    let tab = this.tabs.get(file);
    if (tab && tab.state === "ready") {
      // Checked again, as connect does (review M4): a transport error refuses and changes nothing; a mismatch, or a
      // session the server no longer holds (N1), makes the tab ready again from scratch, its lease gone.
      try {
        await this.verify(tab, tab.sessionId);
        return { ok: true, reused: true, ...this.view(tab) };
      } catch (error) {
        if (!(error instanceof Mismatch || error instanceof Gone)) {
          return { ok: false, ...this.view(tab), error: `the session could not be checked now (${reason("verifying", error)}): nothing changed, try again` };
        }
        this.invalidate(tab, error.message);
      }
    }
    if (!tab) {
      if (this.tabs.size + (this.viewer ? 1 : 0) >= this.config.max_tabs) {
        throw new Refusal(`tab limit reached (${this.config.max_tabs} per session${this.viewer ? ", the viewer's tab included" : ""}): stop a file's work first`);
      }
      tab = { file, state: "new", handle: null, sessionId: null, lease: null, announced: null, error: null };
      this.tabs.set(file, tab);
      this.changed();
    }
    await this.ready(tab);
    if (tab.state !== "ready") {
      this.counters.startFailures += 1;
      return { ok: false, ...this.view(tab), error: `not ready: ${tab.error}` };
    }
    return { ok: true, reused: false, ...this.view(tab) };
  }

  // The readiness sequence: browser, profile (signed in again when the sign-in expired), the file, Connect, then the
  // check through the MCP endpoint itself. Only its success makes a tab ready; a reload or a failure invalidates the
  // lease and the session id.
  async ready(tab) {
    tab.sessionId = null;
    tab.lease = null;
    tab.error = null;
    try {
      tab.state = "starting";
      await this.browserUp();
      tab.state = "signing-in";
      await this.signIn();
      tab.state = "opening";
      if (tab.handle) await this.driver.reload(tab.handle);
      else tab.handle = await this.driver.openTab(tab.file);
      tab.state = "connecting";
      const sessionId = await this.driver.connect(tab.handle);
      if (!sessionId) throw new Reason("the plugin reported no session id");
      tab.state = "verifying";
      await this.verify(tab, sessionId);
      tab.sessionId = sessionId;
      tab.announced = { status: "connected", sessionId, at: this.now() };
      tab.state = "ready";
      this.counters.lastReady = this.now();
      this.log(`ready: file ${tab.file}`);
    } catch (error) {
      if (READINESS_STEPS.includes(tab.state)) this.counters.readinessFailures[tab.state] += 1;
      if (tab.state === "signing-in" && error instanceof Reason && error.message.startsWith("sign-in refused")) this.counters.signinRefused += 1;
      tab.error = reason(tab.state, error);
      tab.state = "failed";
      this.log(`not ready: file ${tab.file}: ${tab.error}`);
    }
  }

  async browserUp() {
    if (!this.browser) {
      await this.driver.launch();
      this.browser = true;
    }
  }

  async signIn() {
    this.profile = await this.driver.signIn();
    if (!UUID.test(this.profile ?? "") || this.profile === NIL_UUID) throw new Reason("no signed-in profile");
  }

  // The prototype viewer's actions (#762). Only this.viewer.handle is ever passed to the driver here: no viewer action
  // reaches a plugin tab, its file or its lease. A failure is reported by its kind, never by the driver's text.
  async viewCommand(args) {
    this.lastActivity = this.now();
    const { action } = args;
    if (action === "open") return this.viewOpen(args);
    if (!this.viewer) throw new Refusal("no viewer open: view open first");
    const viewer = this.viewer;
    const step = `view ${action}`;
    try {
      if (action === "close") {
        this.viewer = null;
        await this.driver.closeViewer(viewer.handle);
        this.log("viewer closed");
        return { ok: true, closed: true };
      }
      if (action === "layout") return { ok: true, ...this.viewerView(), ...layoutReport(await this.driver.viewerLayout(viewer.handle), await this.driver.viewerUrl(viewer.handle)) };
      if (action === "errors") return { ok: true, ...errorReport(await this.driver.viewerErrors(viewer.handle), this.config.base_url) };
      if (action === "screenshot") return { ok: true, ...(await this.viewScreenshot(viewer)) };
      if (action === "click" || action === "hover") {
        const size = VIEWPORTS[viewer.viewport];
        if (args.shape === undefined && !(args.x >= 0 && args.y >= 0 && args.x < size.width && args.y < size.height)) {
          throw new Refusal(`x and y inside the ${viewer.viewport} viewport (${size.width} × ${size.height})`);
        }
        await this.driver.viewerPointer(viewer.handle, action, args.shape !== undefined ? { shape: args.shape } : { x: args.x, y: args.y });
      } else if (action === "scroll") {
        await this.driver.viewerScroll(viewer.handle, args.dx, args.dy);
      } else if (action === "goto") {
        let index = args.index;
        if (args.step) {
          const current = viewerIndex(await this.driver.viewerUrl(viewer.handle)) ?? 0;
          index = Math.min(VIEW_MAX_INDEX, Math.max(0, current + (args.step === "next" ? 1 : -1)));
        }
        await this.viewerNavigate(viewer, index);
      }
      const layout = layoutReport(await this.driver.viewerLayout(viewer.handle), await this.driver.viewerUrl(viewer.handle));
      return { ok: true, ...this.viewerView(), index: layout.index, board: layout.board, overlays: layout.overlays.map((o) => o.id) };
    } catch (error) {
      if (error instanceof Refusal) throw error;
      throw new Refusal(`${reason(step, error)}`);
    }
  }

  async viewOpen({ file, page, viewport, index }) {
    if (!this.viewer && this.tabs.size >= this.config.max_tabs) {
      throw new Refusal(`tab limit reached (${this.config.max_tabs} per session, the viewer's tab counts as one): stop a file's work first`);
    }
    try {
      await this.browserUp();
      await this.signIn();
      const target = await this.driver.viewerTarget(file, page);
      if (!UUID.test(target ?? "")) throw new Reason("the file has no page the identity can read");
      const url = viewerUrl(this.config.base_url, { file, page: target, index });
      if (!isViewerUrl(url, this.config.base_url)) throw new Reason("not a viewer address");
      if (this.viewer) {
        await this.driver.viewerNavigate(this.viewer.handle, url, VIEWPORTS[viewport]);
        Object.assign(this.viewer, { file, page: target, viewport });
      } else {
        const handle = await this.driver.openViewer(url, VIEWPORTS[viewport]);
        // The tab may have gone between its load and here (the application left the viewer: viewerGone found no
        // viewer to clear): never keep a dead tab, which would count against max_tabs until view close.
        if (!this.driver.viewerAlive(handle)) throw new Reason("the viewer's tab went away as it opened");
        this.viewer = { file, page: target, viewport, handle };
      }
      this.log(`viewer open: file ${file}`);
      const layout = layoutReport(await this.driver.viewerLayout(this.viewer.handle), await this.driver.viewerUrl(this.viewer.handle));
      return { ok: true, ...this.viewerView(), index: layout.index, board: layout.board };
    } catch (error) {
      if (error instanceof Refusal) throw error;
      throw new Refusal(reason("view open", error));
    }
  }

  async viewerNavigate(viewer, index) {
    const url = viewerUrl(this.config.base_url, { file: viewer.file, page: viewer.page, index });
    if (!isViewerUrl(url, this.config.base_url)) throw new Reason("not a viewer address");
    await this.driver.viewerNavigate(viewer.handle, url, VIEWPORTS[viewer.viewport]);
  }

  async viewScreenshot(viewer) {
    const bytes = await this.driver.viewerScreenshot(viewer.handle);
    if (!bytes || typeof bytes.length !== "number" || bytes.length === 0) throw new Reason("view screenshot: no image");
    if (bytes.length > SCREENSHOT_MAX_BYTES) throw new Reason(`view screenshot: larger than ${SCREENSHOT_MAX_BYTES} bytes, not kept`);
    this.shots = ((this.shots ?? 0) + 1) % 10_000;
    const name = `view-${String(this.now()).padStart(13, "0")}-${String(this.shots).padStart(4, "0")}.png`;
    const remove = screenshotPlan(await this.driver.listScreenshots());
    const path = await this.driver.saveScreenshot(name, bytes, remove);
    return { path, bytes: bytes.length, removed: remove.length };
  }

  viewerView() {
    return this.viewer ? { file: this.viewer.file, page: this.viewer.page, viewport: this.viewer.viewport } : {};
  }

  // The viewer's tab went away on its own: closed, crashed, or the application left the viewer routes (the driver
  // closes it then). Nothing else changes.
  viewerGone(why) {
    if (!this.viewer) return;
    this.viewer = null;
    this.log(`viewer closed: ${why}`);
  }

  async verify(tab, sessionId) {
    const seen = await this.driver.verify(sessionId);
    if (seen.user !== this.profile) throw new Mismatch("the session answers as another profile than the signed-in identity");
    if (seen.file !== tab.file) throw new Mismatch("the session has another file open than the requested one");
  }

  async connect(file, lease) {
    const tab = this.tabs.get(file);
    if (!tab) throw new Refusal("no tab for this file: start it first");
    if (tab.state !== "ready") throw new Refusal(`not ready (${tab.state}${tab.error ? `: ${tab.error}` : ""})`);
    this.expireLeases();
    if (tab.lease && tab.lease.token !== lease) throw new Refusal("the tab is leased to another consumer");
    try {
      await this.verify(tab, tab.sessionId);
    } catch (error) {
      // Only a real mismatch invalidates the tab (review S5). A timeout while the holder's own long task runs, or a
      // 502 while the MCP server restarts, refuses this connect and leaves the tab and its lease as they were; a tab
      // whose plugin really lost its server is repaired by the tick (STALE_MS).
      if (!(error instanceof Mismatch || error instanceof Gone)) {
        throw new Refusal(`the session could not be checked now (${reason("verifying", error)}): nothing changed, try again`);
      }
      // The server no longer holds the session (an MCP restart; review N1): the tab goes stale, its lease with it, and
      // the next tick makes it ready again under a new session id.
      if (error instanceof Gone) {
        this.invalidate(tab, error.message);
        throw new Refusal(`${error.message}: the tab is being reconnected; start it again in a minute, then connect`);
      }
      tab.state = "failed";
      tab.error = error.message;
      tab.sessionId = null;
      tab.lease = null;
      throw new Refusal(`not ready: ${error.message}`);
    }
    const token = tab.lease ? tab.lease.token : this.token();
    tab.lease = { token, expires: this.now() + this.config.lease_minutes * 60_000 };
    return { ok: true, file, sessionId: tab.sessionId, lease: token, leaseExpires: new Date(tab.lease.expires).toISOString() };
  }

  async release(file, lease) {
    const tab = this.tabs.get(file);
    if (!tab) throw new Refusal("no tab for this file");
    this.expireLeases();
    if (!tab.lease) throw new Refusal("the tab holds no lease");
    if (tab.lease.token !== lease) throw new Refusal("this lease is not the tab's");
    tab.lease = null;
    return { ok: true, file, released: true };
  }

  async stop() {
    this.expireLeases();
    const held = [...this.tabs.values()].filter((t) => t.lease).map((t) => t.file);
    if (held.length) throw new Refusal(`a lease is held (${held.join(", ")}): release it first`);
    this.exitCode = 0; // first: every command queued behind this one is refused
    await this.shutdown();
    return { ok: true, stopped: true };
  }

  async shutdown() {
    if (this.viewer) await this.driver.closeViewer(this.viewer.handle).catch(() => {});
    this.viewer = null;
    for (const tab of this.tabs.values()) {
      if (tab.handle) await this.driver.closeTab(tab.handle).catch(() => {});
    }
    this.tabs.clear();
    this.changed();
    if (this.browser) await this.driver.close().catch(() => {});
    this.browser = false;
  }

  status() {
    this.expireLeases();
    return {
      session: this.config.key,
      browser: this.browser,
      idleSeconds: Math.floor((this.now() - this.lastActivity) / 1000),
      tabs: [...this.tabs.values()].map((t) => this.view(t)),
      viewer: this.viewer ? this.viewerView() : null,
    };
  }

  // A leased tab's session id is given to its lease holder only (connect), never by start or status (review M4).
  // Inside the consumers' group this is advisory: every consumer holds the project's MCP key, and the MCP server lists
  // the connected session ids to any client with that key (a call without sessionId while two are connected).
  view(tab) {
    return {
      file: tab.file,
      state: tab.state,
      sessionId: tab.state === "ready" && !tab.lease ? tab.sessionId : null,
      leased: Boolean(tab.lease),
      leaseExpires: tab.lease ? new Date(tab.lease.expires).toISOString() : null,
      error: tab.error,
    };
  }

  expireLeases() {
    for (const tab of this.tabs.values()) {
      if (tab.lease && tab.lease.expires <= this.now()) tab.lease = null;
    }
  }

  // What the driver observed in a tab.
  //   traffic   an MCP task arrived over the plugin's WebSocket: activity, and the tab's lease lasts longer
  //   status    the plugin's own report (status, session id): a changed session id is a new session
  //   reloaded  the page navigated or its renderer crashed: the session id is gone
  //   closed    the page is gone
  event(file, kind, detail = {}) {
    const tab = this.tabs.get(file);
    if (!tab) return;
    if (kind === "traffic") {
      this.lastActivity = this.now();
      if (tab.lease) tab.lease.expires = Math.max(tab.lease.expires, this.now() + this.config.lease_minutes * 60_000);
      return;
    }
    if (kind === "status") {
      const { status, sessionId } = pluginReport(detail.status, detail.sessionId);
      detail = { status, sessionId };
      tab.announced = { status, sessionId, at: this.now() };
      if (tab.state === "ready" && detail.sessionId && detail.sessionId !== tab.sessionId) this.invalidate(tab, "the session id changed");
      return;
    }
    if (kind === "closed") tab.handle = null;
    if (tab.state === "ready") this.invalidate(tab, kind === "closed" ? "the tab closed" : "the tab reloaded");
  }

  invalidate(tab, why) {
    tab.state = "stale";
    tab.error = why;
    tab.sessionId = null;
    tab.lease = null;
    this.log(`stale: file ${tab.file}: ${why}`);
  }

  // The browser exited on its own (crash, killed): every tab and lease is gone. The supervisor leaves with 1; systemd
  // restarts it and the tabs are opened again from the persisted list, without leases.
  browserLost() {
    for (const tab of this.tabs.values()) {
      tab.handle = null;
      tab.lease = null;
      tab.sessionId = null;
      tab.state = "lost";
    }
    this.viewer = null;
    this.browser = false;
    this.counters.browserLost += 1;
    this.exitCode = 1;
  }

  // What the supervisor writes for penpot-session-metrics: the live state and the counters, numbers only.
  metrics() {
    this.expireLeases();
    const tabs = [...this.tabs.values()];
    return {
      at: this.now(),
      browser: this.browser,
      tabs: tabs.length,
      ready: tabs.filter((t) => t.state === "ready").length,
      leases: tabs.filter((t) => t.lease).length,
      viewer: Boolean(this.viewer),
      ...restoreCounters(this.counters),
    };
  }

  // Called periodically: leases expire, a tab whose plugin stopped reporting "connected" is repaired, a stale tab is
  // made ready again, and an idle session stops. Returns what it did, for the log and the tests.
  async tick() {
    if (this.exitCode !== null) return "exiting";
    this.expireLeases();
    const now = this.now();
    for (const tab of this.tabs.values()) {
      const a = tab.announced;
      if (tab.state === "ready" && a && a.status !== "connected" && now - a.at >= STALE_MS) {
        this.invalidate(tab, `the plugin reports ${a.status}`);
      }
    }
    const repair = [...this.tabs.values()].filter((t) => t.state === "stale");
    for (const tab of repair) {
      await this.serialized(async () => {
        if (tab.state !== "stale" || this.exitCode !== null) return;
        await this.ready(tab);
        if (tab.state !== "ready") this.counters.repairFailures += 1; // a reconnect that failed
      });
    }
    // Decided inside the serialized section, with the clock and the leases as they are then (review S1): a connect
    // queued behind a repair has run by now, with its lease and its activity.
    const idle = await this.serialized(async () => {
      if (this.exitCode !== null) return false;
      this.expireLeases();
      const leased = [...this.tabs.values()].some((t) => t.lease);
      const limit = this.browser ? this.config.idle_minutes * 60_000 : EMPTY_IDLE_MS;
      if (leased || this.now() - this.lastActivity < limit) return false;
      this.exitCode = 0; // first: every command queued behind this one is refused
      await this.shutdown();
      return true;
    });
    if (idle) return "idle";
    return repair.length ? "repaired" : "ok";
  }

  // The files to open again after a restart (never leases or session ids).
  persisted() {
    return [...this.tabs.keys()];
  }

  changed() {
    if (this.onChange) this.onChange(this.persisted());
  }

  // After a restart by systemd: the files of the persisted list (same boot, recent), opened again, without leases.
  async restore(files) {
    for (const file of files.filter((f) => UUID.test(f)).slice(0, this.config.max_tabs)) {
      await this.serialized(() => this.start(file)).catch(() => {});
    }
  }
}

// One connection on the control socket: one JSON line in (at most MAX_LINE bytes), one JSON line out, then the
// connection ends; anything after the first line is ignored, malformed JSON is an unknown command, an oversized line
// or a silent client is cut off without an answer. after() runs once the answer is written (the supervisor leaves there
// when the session decided to stop).
export const MAX_LINE = 4096;
export function lineHandler(session, after = () => {}, idleMs = 300_000) {
  return (socket) => {
    socket.setEncoding("utf8");
    socket.setTimeout(idleMs, () => socket.destroy());
    let buffer = "";
    let answered = false;
    socket.on("data", async (chunk) => {
      if (answered) return;
      buffer += chunk;
      const newline = buffer.indexOf("\n");
      if (newline < 0) {
        if (buffer.length > MAX_LINE) socket.destroy();
        return;
      }
      answered = true;
      const line = buffer.slice(0, newline);
      buffer = "";
      if (line.length > MAX_LINE) return socket.destroy();
      let request;
      try { request = JSON.parse(line); } catch { request = {}; }
      if (!request || typeof request !== "object" || Array.isArray(request)) request = {};
      const answer = await session.handle(request);
      socket.end(`${JSON.stringify(answer)}\n`);
      after();
    });
    socket.on("error", () => {});
  };
}
