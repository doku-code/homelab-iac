// Managed by homelab-iac (ansible/roles/penpot_session; #696, docs/guides/penpot-agent-sessions.md).
// The design session's logic without I/O: tabs and their readiness, leases, the command lock, idleness and every
// refusal. supervisor.mjs gives it a driver (the browser, the MCP check) and a clock; tests/penpot-session.py gives it
// fakes. Nothing here reads a credential, opens a socket or starts a process.
import { randomBytes } from "node:crypto";

export const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
export const NIL_UUID = "00000000-0000-0000-0000-000000000000";
export const KEY = /^[a-z][a-z0-9-]{1,16}$/;
export const LEASE = /^[0-9a-f]{32}$/;
export const OPS = ["start", "status", "connect", "release", "stop"];
// A tab whose plugin has not reported "connected" for this long while ready is reloaded and connected again.
export const STALE_MS = 60_000;
// A supervisor with no browser (a status call, a refusal) leaves after this long without a request.
export const EMPTY_IDLE_MS = 60_000;

export class Refusal extends Error {}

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
  throw new Error(`no answer to request ${id} from the MCP endpoint`);
}

// The identity check's answer, wherever the tool put the JSON the check returned (as text, possibly quoted again).
export function identityFrom(message) {
  if (message.error) throw new Error(`MCP error: ${message.error.message ?? JSON.stringify(message.error)}`);
  const result = message.result ?? {};
  const text = (result.content ?? []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
  if (result.isError) throw new Error(`the identity check failed in the tab: ${text.slice(0, 300)}`);
  for (const candidate of [text, text.replace(/\\"/g, '"')]) {
    const match = candidate.match(/\{"penpotSessionCheck":\{"user":("[^"]*"|null),"file":("[^"]*"|null)\}\}/);
    if (match) {
      const found = JSON.parse(match[0]).penpotSessionCheck;
      return { user: found.user, file: found.file };
    }
  }
  throw new Error("the identity check's answer is not in the tool's result");
}

// The read-only check sent through the MCP endpoint: the signed-in profile and the open file, nothing else.
export const IDENTITY_CODE =
  'return JSON.stringify({penpotSessionCheck: {user: penpot.currentUser ? penpot.currentUser.id : null, ' +
  "file: penpot.currentFile ? penpot.currentFile.id : null}});";

export class Session {
  constructor({ config, driver, now = () => Date.now(), token = () => randomBytes(16).toString("hex"), log = () => {}, refuseAll = null }) {
    this.config = checkConfig(config);
    this.driver = driver;
    this.now = now;
    this.token = token;
    this.log = log;
    this.refuseAll = refuseAll; // the host-wide cap: every command is refused, nothing starts
    this.tabs = new Map(); // file id -> tab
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
      return { ok: false, error: error instanceof Refusal ? error.message : `failed: ${error.message}` };
    }
  }

  async dispatch({ op, file, lease }) {
    if (!OPS.includes(op)) throw new Refusal(`unknown command ${JSON.stringify(op)}`);
    if (this.refuseAll) throw new Refusal(this.refuseAll);
    if (op === "status") return { ok: true, ...this.status() };
    if (op === "stop") return this.stop();
    if (!UUID.test(file ?? "")) throw new Refusal("a file id is a lowercase UUID");
    if (lease !== undefined && lease !== null && !LEASE.test(lease)) throw new Refusal("malformed lease");
    this.lastActivity = this.now();
    if (op === "start") return this.start(file);
    if (op === "connect") return this.connect(file, lease);
    return this.release(file, lease);
  }

  async start(file) {
    let tab = this.tabs.get(file);
    if (tab && tab.state === "ready") return { ok: true, reused: true, ...this.view(tab) };
    if (!tab) {
      if (this.tabs.size >= this.config.max_tabs) {
        throw new Refusal(`tab limit reached (${this.config.max_tabs} per session): stop a file's work first`);
      }
      tab = { file, state: "new", handle: null, sessionId: null, lease: null, announced: null, error: null };
      this.tabs.set(file, tab);
      this.changed();
    }
    await this.ready(tab);
    if (tab.state !== "ready") return { ok: false, error: `not ready: ${tab.error}`, ...this.view(tab) };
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
      if (!this.browser) {
        await this.driver.launch();
        this.browser = true;
      }
      tab.state = "signing-in";
      this.profile = await this.driver.signIn();
      if (!UUID.test(this.profile ?? "") || this.profile === NIL_UUID) throw new Error("no signed-in profile");
      tab.state = "opening";
      if (tab.handle) await this.driver.reload(tab.handle);
      else tab.handle = await this.driver.openTab(tab.file);
      tab.state = "connecting";
      const sessionId = await this.driver.connect(tab.handle);
      if (!sessionId) throw new Error("the plugin reported no session id");
      tab.state = "verifying";
      await this.verify(tab, sessionId);
      tab.sessionId = sessionId;
      tab.announced = { status: "connected", sessionId, at: this.now() };
      tab.state = "ready";
      this.log(`ready: file ${tab.file}`);
    } catch (error) {
      tab.state = "failed";
      tab.error = error.message;
      this.log(`not ready: file ${tab.file}: ${error.message}`);
    }
  }

  async verify(tab, sessionId) {
    const seen = await this.driver.verify(sessionId);
    if (seen.user !== this.profile) throw new Error("the session answers as another profile than the signed-in identity");
    if (seen.file !== tab.file) throw new Error("the session has another file open than the requested one");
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
    await this.shutdown();
    this.exitCode = 0;
    return { ok: true, stopped: true };
  }

  async shutdown() {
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
    };
  }

  view(tab) {
    return {
      file: tab.file,
      state: tab.state,
      sessionId: tab.state === "ready" ? tab.sessionId : null,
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
      tab.announced = { status: detail.status, sessionId: detail.sessionId ?? null, at: this.now() };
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
    this.browser = false;
    this.exitCode = 1;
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
    for (const tab of repair) await this.serialized(() => (tab.state === "stale" ? this.ready(tab) : null));
    const leased = [...this.tabs.values()].some((t) => t.lease);
    const limit = this.browser ? this.config.idle_minutes * 60_000 : EMPTY_IDLE_MS;
    if (!leased && now - this.lastActivity >= limit) {
      await this.serialized(() => this.shutdown());
      this.exitCode = 0;
      return "idle";
    }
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
