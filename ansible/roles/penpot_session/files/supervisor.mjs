// Managed by homelab-iac (ansible/roles/penpot_session; #696, docs/guides/penpot-agent-sessions.md).
// The design session of one project: a headless Chromium (Playwright's, root-owned, pinned by path) with a persistent
// profile of the project's own, signed in as its Penpot automation identity, one tab per requested file with the MCP
// plugin connected. Run by penpot-session@<key>.service as penpot-session-<key>; commands arrive on the socket systemd
// passes (penpot-session@<key>.socket, file descriptor 3): one JSON line in, one JSON line out. It never binds a socket
// itself, never opens a debugging port (Playwright drives Chromium over a pipe), never sends a design change.
//
// Credentials come from systemd ($CREDENTIALS_DIRECTORY: email, password, mcp-key, decrypted for this unit only) and
// stay in this process: never in an argument, a log line or a file. Errors: only a Reason (text written here) reaches a
// log line or a consumer; a driver's or a server's error text never does (core.mjs, reason()).
import { readFileSync, writeFileSync, renameSync, readdirSync } from "node:fs";
import { createRequire } from "node:module";
import { createServer } from "node:net";
import { join } from "node:path";
import { IDENTITY_CODE, Reason, Session, UUID, identityFrom, lineHandler, mcpMessage, otherSessions, pluginReport, reason, restorePlan } from "./core.mjs";
import { ViewerDriver } from "./viewer.mjs";

const EX_CONFIG = 78; // the unit does not restart on it (RestartPreventExitStatus=78)
const configPath = process.argv[2];
const log = (line) => process.stdout.write(`${line}\n`);
// Whatever escapes (a driver call outside a command): a fixed line, never Node's report with the error's text and
// stack; exit 1, and systemd restarts the session.
for (const event of ["uncaughtException", "unhandledRejection"]) {
  process.on(event, (error) => {
    log(`penpot-session: unexpected error (${reason("internal", error)}): leaving`);
    process.exit(1);
  });
}

function fatal(message) {
  log(`penpot-session: ${message}`);
  process.exit(EX_CONFIG);
}

let config;
try {
  config = JSON.parse(readFileSync(configPath, "utf8"));
} catch (error) {
  fatal(`cannot read the configuration ${configPath} (${error.code ?? "not JSON"})`);
}
const state = process.env.STATE_DIRECTORY;
const credentials = process.env.CREDENTIALS_DIRECTORY;
if (!state || !credentials) fatal("run by penpot-session@.service only (StateDirectory=, LoadCredentialEncrypted=)");
if (process.env.LISTEN_PID !== String(process.pid) || process.env.LISTEN_FDS !== "1") {
  fatal("no socket from systemd: this program never binds one itself");
}
const secret = {};
for (const name of ["email", "password", "mcp-key"]) {
  try {
    secret[name] = readFileSync(join(credentials, name), "utf8").trim();
  } catch {
    fatal(`credential ${name} missing: the lead stores it (make penpot-sessions-configure)`);
  }
  if (!secret[name]) fatal(`credential ${name} is empty`);
}

const { chromium } = createRequire(join(config.playwright_root, "package.json"))("playwright");
const base = config.base_url;
const json = { Accept: "application/json", "Content-Type": "application/json" };
const timeouts = { load: 90_000, connect: 60_000, request: 30_000 };

// The plugin posts its status and session id to the page once an extension says hello (frontend mcp.cljs,
// announce-session): the same report Penpot gives its own browser extension, read here through one exposed function.
const INIT_SCRIPT = `
  window.addEventListener("message", (event) => {
    const d = event.data;
    if (event.source === window && d && d.type === "penpot-mcp:session" && window.__penpotSessionReport) {
      window.__penpotSessionReport(String(d.status), d.sessionId ? String(d.sessionId) : null);
    }
  });
`;

class Driver {
  constructor() {
    this.context = null;
    this.pages = new Map(); // page -> handle
    this.session = null; // set after construction
  }

  async launch() {
    this.context = await chromium.launchPersistentContext(join(state, "profile"), {
      headless: true,
      chromiumSandbox: true, // Playwright's default turns the sandbox off; agent_compute's AppArmor profile allows it on
      locale: "en-US",
      viewport: { width: 1440, height: 900 },
      handleSIGINT: false,
      handleSIGTERM: false,
      handleSIGHUP: false,
    });
    this.context.setDefaultTimeout(timeouts.request);
    await this.context.addInitScript({ content: INIT_SCRIPT });
    // Any frame of the page can call it: only a filtered report is kept (core.mjs, pluginReport; review N3).
    await this.context.exposeBinding("__penpotSessionReport", ({ page }, rawStatus, rawSessionId) => {
      const handle = this.pages.get(page);
      if (!handle) return;
      const { status, sessionId } = pluginReport(rawStatus, rawSessionId);
      handle.reported = { status, sessionId };
      for (const waiter of handle.waiters.splice(0)) waiter();
      this.session.event(handle.file, "status", { status, sessionId });
    });
    this.context.on("close", () => {
      if (!this.closing) {
        log("browser exited");
        this.session.browserLost();
      }
    });
    // The prototype viewer's tab (#762): the same context, because the persistent profile holds the identity's sign-in
    // and a persistent context cannot host a second one (a second browser would cost its own 0.8 GiB and sign-in). The
    // plugin's connection is its tab's own (its WebSocket, its report through the binding above, which ignores pages
    // that are not plugin tabs), so a viewer tab beside it changes nothing for it.
    this.viewer = new ViewerDriver({
      context: this.context, base, views: join(state, "views"), consumersGroup: `penpot-use-${config.key}`, timeouts,
      // The layout's ids and boxes come from the file's data (#794): the board is drawn on a canvas.
      readFile: (id) => this.rpc("get-file", { id }),
      onGone: (why) => { if (!this.closing) this.session.viewerGone(why); },
      isPluginPage: (page) => this.pages.has(page),
    });
    // The guard against a window an interaction opens is installed by the first view open (#791), not here: a route
    // on the context turns its HTTP cache off, and the workspace tabs would download Penpot's bundles at every open.
  }

  // The page the viewer opens: the one asked for when the file has it, else the file's first page.
  async viewerTarget(file, page) {
    const found = await this.rpc("get-file", { id: file });
    const pages = ((found.data ?? {}).pages ?? []).map(String).filter((p) => UUID.test(p));
    if (page) {
      if (!pages.includes(page)) throw new Reason("view open: the file has no such page");
      return page;
    }
    return pages[0] ?? null;
  }

  openViewer(url, viewport) { return this.viewer.open(url, viewport); }
  viewerNavigate(handle, url, viewport) { return this.viewer.navigate(handle, url, viewport); }
  viewerUrl(handle) { return this.viewer.url(handle); }
  viewerAlive(handle) { return this.viewer.alive(handle); }
  viewerPointer(handle, kind, target) { return this.viewer.pointer(handle, kind, target); }
  viewerScroll(handle, dx, dy) { return this.viewer.scroll(handle, dx, dy); }
  viewerLayout(handle) { return this.viewer.layout(handle); }
  viewerErrors(handle) { return this.viewer.errors(handle); }
  viewerScreenshot(handle) { return this.viewer.screenshot(handle); }
  listScreenshots() { return this.viewer.list(); }
  saveScreenshot(name, bytes, remove) { return this.viewer.save(name, bytes, remove); }
  closeViewer(handle) { return this.viewer.close(handle); }

  async rpc(command, body) {
    const response = await this.context.request.post(`${base}/api/rpc/command/${command}`, { data: body, headers: json });
    if (!response.ok()) throw new Reason(`${command}: HTTP ${response.status()}`);
    return response.json();
  }

  // The profile of the persistent sign-in, signed in again with the identity's password when it expired (168 h idle,
  // 720 h absolute). The address must be the identity's: a profile of anyone else is refused.
  async signIn() {
    let profile = await this.rpc("get-profile", {});
    if (!profile.id || profile.id === "00000000-0000-0000-0000-000000000000") {
      const response = await this.context.request.post(`${base}/api/rpc/command/login-with-password`, {
        data: { email: secret.email, password: secret.password }, headers: json,
      });
      if (!response.ok()) throw new Reason(`sign-in refused: HTTP ${response.status()}`);
      profile = await this.rpc("get-profile", {});
    }
    if ((profile.email ?? "").toLowerCase() !== secret.email.toLowerCase()) throw new Reason("signed in as another profile than the identity");
    return profile.id;
  }

  async openTab(file) {
    const found = await this.rpc("get-file", { id: file });
    const projectId = found["project-id"] ?? found.projectId;
    const project = await this.rpc("get-project", { id: projectId });
    const teamId = project["team-id"] ?? project.teamId;
    if (!teamId) throw new Reason("the file's team is not readable by the identity");
    const page = await this.context.newPage();
    const handle = { file, page, url: `${base}/?screen=workspace&team-id=${teamId}&file-id=${file}`, navigating: true, reported: null, waiters: [] };
    this.pages.set(page, handle);
    page.on("websocket", (socket) => {
      if (!socket.url().includes("/mcp/ws")) return;
      socket.on("framereceived", (frame) => {
        if (typeof frame.payload === "string" && frame.payload.includes('"task"')) this.session.event(file, "traffic");
      });
    });
    // A document load the supervisor did not ask for (Penpot reloading itself): the plugin and its session are new. Not
    // framenavigated, which also fires for the application's own address changes inside the page.
    page.on("load", () => {
      if (!handle.navigating) this.session.event(file, "reloaded");
    });
    page.on("crash", () => this.session.event(file, "reloaded"));
    page.on("close", () => {
      this.pages.delete(page);
      if (!this.closing) this.session.event(file, "closed");
    });
    await this.load(handle, () => page.goto(handle.url, { timeout: timeouts.load }));
    return handle;
  }

  async reload(handle) {
    await this.load(handle, () => handle.page.goto(handle.url, { timeout: timeouts.load }));
  }

  async load(handle, navigate) {
    handle.navigating = true;
    handle.reported = null;
    try {
      await navigate();
      await handle.page.locator('[data-testid="mcp-btn"]').waitFor({ state: "visible", timeout: timeouts.load });
    } finally {
      handle.navigating = false;
    }
  }

  // MCP server → Connect (frontend mcp_menu.cljs: the button mcp-btn, the item "Connect"), then the plugin's own
  // report gives the session id. Connect is never remembered by Penpot: this runs after every load.
  async connect(handle) {
    const { page } = handle;
    if (!(handle.reported && handle.reported.status === "connected" && handle.reported.sessionId)) {
      // The menu also opens on hover, so a click can close it again: click until the item shows, at most three times.
      const item = page.getByRole("menuitem", { name: "Connect", exact: true }).or(page.locator("li", { hasText: /^Connect$/ })).first();
      for (let attempt = 1; ; attempt += 1) {
        await page.locator('[data-testid="mcp-btn"]').click();
        try {
          await item.waitFor({ state: "visible", timeout: 2000 });
          break;
        } catch (error) {
          if (attempt === 3) throw new Reason("the MCP menu shows no Connect item");
        }
      }
      await item.click();
      await page.keyboard.press("Escape");
    }
    const deadline = Date.now() + timeouts.connect;
    while (!(handle.reported && handle.reported.status === "connected" && handle.reported.sessionId)) {
      if (Date.now() > deadline) {
        const last = handle.reported ? handle.reported.status : "none";
        throw new Reason(`the plugin did not connect (last report: ${last})`);
      }
      await page.evaluate(() => window.postMessage({ type: "penpot-mcp-extension:hello" }, window.location.origin));
      await new Promise((resolve) => {
        handle.waiters.push(resolve);
        setTimeout(resolve, 1000);
      });
    }
    return handle.reported.sessionId;
  }

  // The check through the MCP endpoint itself, as a consumer would call it: the session answers, with the identity's
  // profile and the requested file. Read-only; the MCP session is closed again.
  async verify(sessionId) {
    const url = `${base}/mcp/stream`;
    const headers = { Authorization: `Bearer ${secret["mcp-key"]}`, Accept: "application/json, text/event-stream", "Content-Type": "application/json" };
    const call = async (id, method, params, extra = {}) => {
      const response = await fetch(url, {
        method: "POST", headers: { ...headers, ...extra }, body: JSON.stringify({ jsonrpc: "2.0", id, method, params }),
        signal: AbortSignal.timeout(timeouts.request),
      });
      if (!response.ok) throw new Reason(`${method}: HTTP ${response.status}`);
      return { response, message: id === undefined ? null : mcpMessage(response.headers.get("content-type"), await response.text(), id) };
    };
    const init = await call(1, "initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "penpot-session-supervisor", version: "1" } });
    const mcpSession = init.response.headers.get("mcp-session-id");
    const extra = mcpSession ? { "Mcp-Session-Id": mcpSession, "MCP-Protocol-Version": init.message.result?.protocolVersion ?? "2025-06-18" } : {};
    await fetch(url, { method: "POST", headers: { ...headers, ...extra }, body: JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }), signal: AbortSignal.timeout(timeouts.request) });
    try {
      const { message } = await call(2, "tools/call", { name: "execute_code", arguments: { code: IDENTITY_CODE, sessionId } }, extra);
      return identityFrom(message);
    } finally {
      if (mcpSession) await fetch(url, { method: "DELETE", headers: { ...headers, ...extra }, signal: AbortSignal.timeout(5000) }).catch(() => {});
    }
  }

  async closeTab(handle) {
    await handle.page.close();
  }

  async close() {
    this.closing = true;
    if (this.context) await this.context.close();
    this.context = null;
    this.closing = false;
  }
}

// The host-wide cap: other instances that hold a process in the sessions' slice.
function capReached() {
  const own = (readFileSync("/proc/self/cgroup", "utf8").match(/^0::(.*)$/m) ?? [])[1] ?? "";
  const slice = own.split("/").slice(0, -1).join("/");
  const dir = join("/sys/fs/cgroup", slice);
  const entries = readdirSync(dir, { withFileTypes: true }).filter((e) => e.isDirectory()).map((e) => {
    let procs = 0;
    try { procs = readFileSync(join(dir, e.name, "cgroup.procs"), "utf8").trim().split("\n").filter(Boolean).length; } catch { /* gone */ }
    return { name: e.name, procs };
  });
  const others = otherSessions(entries, own.split("/").pop());
  return others >= config.max_concurrent_sessions ? `host-wide limit reached: ${others} other session(s) running (at most ${config.max_concurrent_sessions})` : null;
}

// The files to open again after a restart: written on every change, read only when written in this boot and within
// the idle time (a session that stopped long ago starts empty), with the count of failed runs in a row (review N2).
const tabsFile = join(state, "tabs.json");
const bootId = readFileSync("/proc/sys/kernel/random/boot_id", "utf8").trim();
let failures = 0;
function persist(files) {
  writeFileSync(`${tabsFile}.new`, JSON.stringify({ boot: bootId, at: Date.now(), files, failures }), { mode: 0o600 });
  renameSync(`${tabsFile}.new`, tabsFile);
}
function restorable() {
  try {
    const saved = JSON.parse(readFileSync(tabsFile, "utf8"));
    if (saved.boot !== bootId || Date.now() - saved.at >= config.idle_minutes * 60_000) return { files: [], failures: 0 };
    return { files: saved.files, failures: saved.failures };
  } catch {
    return { files: [], failures: 0 };
  }
}
// How the previous run ended: systemd's $SERVICE_RESULT, written by the unit's ExecStopPost. None yet: a first run.
function lastResult() {
  try {
    return readFileSync(join(state, "last-result"), "utf8").trim();
  } catch {
    return "success";
  }
}

// The monitoring's snapshot (#762): penpot-session-metrics (root, a timer) reads it beside systemd's own figures. The
// counters carry over from the previous run, so that they only ever rise; written whole, 0600 (UMask), numbers only.
const metricsFile = join(state, "metrics.json");
function previousCounters() {
  try {
    return JSON.parse(readFileSync(metricsFile, "utf8"));
  } catch {
    return null;
  }
}
function writeMetrics() {
  try {
    writeFileSync(`${metricsFile}.new`, JSON.stringify(session.metrics()), { mode: 0o600 });
    renameSync(`${metricsFile}.new`, metricsFile);
  } catch {
    log("metrics: cannot write the snapshot");
  }
}

const driver = new Driver();
const session = new Session({ config, driver, log, refuseAll: capReached(), counters: previousCounters() });
driver.session = session;
let leaving = false;

// stop and idle have closed the tabs already (and persisted an empty list); a lost browser, a SIGTERM (systemctl stop,
// OOMPolicy=stop) keep the list for the next start within the idle time (review M1), which restores by core's
// restorePlan: all of it after a run that ended well, one tab after a failed run, none after two (review N2).
async function leave(code) {
  if (leaving) return;
  leaving = true;
  server.close(); // first: no command is accepted once the session leaves (review S1)
  await driver.close().catch(() => {});
  session.browser = false;
  writeMetrics();
  log(`leaving (${code === 0 ? "stopped" : "browser lost: systemd restarts the session"})`);
  process.exit(code);
}

const server = createServer(lineHandler(session, () => {
  writeMetrics();
  if (session.exitCode !== null) setTimeout(() => leave(session.exitCode), 100);
}));
server.listen({ fd: 3 });

session.onChange = (files) => { if (!leaving) persist(files); };
for (const signal of ["SIGTERM", "SIGINT"]) process.on(signal, () => leave(0));
let ticking = false; // a repair can take minutes: ticks never overlap
setInterval(async () => {
  if (ticking) return;
  ticking = true;
  try {
    const outcome = await session.tick();
    writeMetrics();
    if (outcome !== "ok") log(`tick: ${outcome}`);
    if (session.exitCode !== null) await leave(session.exitCode);
  } catch (error) {
    log(`tick failed: ${reason("tick", error)}`);
  } finally {
    ticking = false;
  }
}, 15_000);

if (!session.refuseAll) {
  const saved = restorable();
  const plan = restorePlan(saved.files, lastResult(), saved.failures);
  failures = plan.failures;
  if (plan.note) log(plan.note);
  persist(plan.files); // the count of failed runs is kept before any tab can exhaust memory again
  if (plan.files.length) {
    log(`restoring ${plan.files.length} tab(s) after a restart`);
    session.restore(plan.files);
  }
} else {
  log(session.refuseAll);
}
writeMetrics();
log(`listening for commands (session ${config.key})`);
