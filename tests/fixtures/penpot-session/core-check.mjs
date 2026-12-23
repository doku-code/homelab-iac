// The design session's state machine with a fake browser and a fake clock (#696; run by tests/penpot-session.py when
// node is available): node core-check.mjs <path of core.mjs>. Prints one line per check, exits 1 on the first failure.
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { createConnection, createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const core = await import(pathToFileURL(process.argv[2]).href);
const { Session, otherSessions, mcpMessage, identityFrom, checkConfig, lineHandler, MAX_LINE, STALE_MS, EMPTY_IDLE_MS, Gone,
  pluginReport, restorePlan, viewerUrl, isViewerUrl, viewerIndex, layoutReport, errorReport, screenshotPlan, VIEWPORTS,
  SCREENSHOT_KEEP, SCREENSHOT_MAX_BYTES, restoreCounters, Reason, boardLayout, pageObjects, LAYOUT_UNAVAILABLE, NIL_UUID } = core;
// What a Playwright error can carry in its call log (review B1): never shown to a consumer, never logged.
const COOKIE = "Cookie: auth-token=SECRET-SESSION-COOKIE";

const PROFILE = "11111111-1111-4111-8111-111111111111";
const A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const C = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
const PAGE = "dddddddd-dddd-4ddd-8ddd-dddddddddddd";
const BOARD = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee";
const CONFIG = { key: "infra-validation", base_url: "https://penpot.doku-lab.net", playwright_root: "/opt/playwright-mcp",
  max_tabs: 2, idle_minutes: 30, lease_minutes: 120, max_concurrent_sessions: 1 };

class FakeDriver {
  constructor() {
    this.calls = [];
    this.profile = PROFILE;
    this.seen = {}; // sessionId -> { user, file }
    this.counter = 0;
    this.failConnect = false;
  }
  async launch() { this.calls.push("launch"); }
  async signIn() { this.calls.push("signIn"); return this.profile; }
  async openTab(file) { this.calls.push(`open ${file}`); await new Promise((r) => setTimeout(r, 5)); return { file }; }
  async reload(handle) { this.calls.push(`reload ${handle.file}`); }
  async connect(handle) {
    this.calls.push(`connect ${handle.file}`);
    if (this.failConnect) throw new Error("the plugin did not connect");
    const id = `session-${++this.counter}`;
    this.seen[id] = { user: this.profile, file: handle.file };
    return id;
  }
  async verify(sessionId) {
    this.calls.push(`verify ${sessionId}`);
    // After an MCP pod restart the server holds none of the old session ids: its definitive answer (review N1).
    if (this.restarted && this.restarted.has(sessionId)) {
      return identityFrom({ jsonrpc: "2.0", id: 2, error: { code: -32000, message: `No Penpot sessions are connected (${COOKIE})` } });
    }
    return this.seen[sessionId] ?? { user: null, file: null };
  }
  async closeTab(handle) { this.calls.push(`close ${handle.file}`); }
  async close() { this.calls.push("close"); }
  // The prototype viewer (#762): a handle of its own, { viewer: n }, never a plugin tab's.
  async viewerTarget(file, page) { this.calls.push(`target ${file}`); return page ?? PAGE; }
  async openViewer(url, viewport) {
    this.calls.push(`view-open ${viewport.width}`);
    this.viewerAt = url;
    return { viewer: ++this.counter };
  }
  async viewerNavigate(handle, url, viewport) {
    assert.ok(handle.viewer, "a viewer action got a plugin tab's handle");
    this.calls.push(`view-goto ${viewerIndex(url)} ${viewport.width}`);
    this.viewerAt = url;
  }
  async viewerUrl(handle) { assert.ok(handle.viewer); return this.viewerAt; }
  viewerAlive(handle) { assert.ok(handle.viewer); return !this.goneOnOpen; }
  async viewerPointer(handle, kind, target) {
    assert.ok(handle.viewer);
    if (this.failViewer) throw new Error(`mouse.click: Target closed\n  - ${COOKIE}`);
    this.calls.push(`view-${kind} ${JSON.stringify(target)}`);
  }
  async viewerScroll(handle, dx, dy) { assert.ok(handle.viewer); this.calls.push(`view-scroll ${dx} ${dy}`); }
  async viewerLayout(handle) {
    assert.ok(handle.viewer);
    return { board: BOARD, boardBox: { x: 0, y: 0, width: 390, height: 844 }, overlays: [], total: 2,
      children: [{ id: A, x: 1, y: 2, width: 3, height: 4, text: "design words" }, { id: "not-a-uuid", x: 0, y: 0, width: 1, height: 1 }] };
  }
  async viewerErrors(handle) { assert.ok(handle.viewer); return { entries: [{ kind: "console", text: `boom ${COOKIE}` }], dropped: 0 }; }
  async viewerScreenshot(handle) { assert.ok(handle.viewer); return this.shot ?? Buffer.from("PNGDATA"); }
  async listScreenshots() { return this.shots ?? []; }
  async saveScreenshot(name, bytes, remove) { this.calls.push(`save ${name} -${remove.length}`); return `/state/views/${name}`; }
  async closeViewer(handle) { assert.ok(handle.viewer); this.calls.push("view-close"); }
}

function make(overrides = {}) {
  const clock = { t: 1_000_000 };
  const driver = new FakeDriver();
  const logs = [];
  let n = 0;
  const session = new Session({ config: { ...CONFIG, ...overrides }, driver, now: () => clock.t,
    token: () => (++n).toString(16).padStart(32, "0"), log: (line) => logs.push(line) });
  return { session, driver, clock, logs };
}

function timeout() {
  const error = new Error(`page.goto: Timeout 90000ms exceeded.\nCall log:\n  - navigating, waiting until "load"\n  - ${COOKIE}`);
  error.name = "TimeoutError";
  return error;
}

let count = 0;
async function check(name, work) {
  await work();
  count += 1;
  console.log(`ok ${name}`);
}

await check("readiness sequence, in order, before ready", async () => {
  const { session, driver } = make();
  const answer = await session.handle({ op: "start", file: A });
  assert.equal(answer.ok, true);
  assert.equal(answer.state, "ready");
  assert.equal(answer.sessionId, "session-1");
  assert.deepEqual(driver.calls, ["launch", "signIn", `open ${A}`, `connect ${A}`, "verify session-1"]);
});

await check("start reuses a ready tab", async () => {
  const { session, driver } = make();
  await session.handle({ op: "start", file: A });
  const again = await session.handle({ op: "start", file: A });
  assert.equal(again.reused, true);
  assert.equal(driver.calls.filter((c) => c.startsWith("open")).length, 1);
});

await check("the lock: two simultaneous starts open one tab", async () => {
  const { session, driver } = make();
  const [one, two] = await Promise.all([session.handle({ op: "start", file: A }), session.handle({ op: "start", file: A })]);
  assert.equal(one.ok && two.ok, true);
  assert.equal(driver.calls.filter((c) => c === `open ${A}`).length, 1);
  assert.equal(driver.calls.filter((c) => c === "launch").length, 1);
  assert.equal(two.reused, true);
});

await check("status answers at once while a start waits", async () => {
  const { session, driver } = make();
  let open;
  driver.openTab = (file) => new Promise((resolve) => { open = () => resolve({ file }); });
  const start = session.handle({ op: "start", file: A });
  await new Promise((r) => setTimeout(r, 5));
  const status = await session.handle({ op: "status" });
  assert.equal(status.tabs[0].state, "opening");
  open();
  assert.equal((await start).state, "ready");
});

await check("tab limit", async () => {
  const { session } = make();
  await session.handle({ op: "start", file: A });
  await session.handle({ op: "start", file: B });
  const third = await session.handle({ op: "start", file: C });
  assert.equal(third.ok, false);
  assert.match(third.error, /tab limit reached \(2 per session\)/);
});

await check("malformed requests refused", async () => {
  const { session, driver } = make();
  for (const request of [{ op: "start", file: "A" }, { op: "start" }, { op: "connect", file: "../../etc" },
    { op: "explode" }, {}, { op: "release", file: A, lease: "short" }]) {
    const answer = await session.handle(request);
    assert.equal(answer.ok, false, JSON.stringify(request));
  }
  assert.deepEqual(driver.calls, []);
});

await check("connect refused before start and while not ready", async () => {
  const { session, driver } = make();
  assert.match((await session.handle({ op: "connect", file: A })).error, /start it first/);
  driver.failConnect = true;
  const start = await session.handle({ op: "start", file: A });
  assert.equal(start.ok, false);
  assert.equal(start.state, "failed");
  assert.match((await session.handle({ op: "connect", file: A })).error, /not ready \(failed: connecting: failed\)/);
});

await check("lease: one consumer per tab, renewal, release", async () => {
  const { session } = make();
  await session.handle({ op: "start", file: A });
  const first = await session.handle({ op: "connect", file: A });
  assert.equal(first.ok, true);
  assert.equal(first.sessionId, "session-1");
  assert.match(first.lease, /^[0-9a-f]{32}$/);
  const second = await session.handle({ op: "connect", file: A });
  assert.match(second.error, /leased to another consumer/);
  const renewed = await session.handle({ op: "connect", file: A, lease: first.lease });
  assert.equal(renewed.lease, first.lease);
  assert.match((await session.handle({ op: "release", file: A, lease: "f".repeat(32) })).error, /not the tab's/);
  assert.equal((await session.handle({ op: "release", file: A, lease: first.lease })).released, true);
  assert.match((await session.handle({ op: "release", file: A, lease: first.lease })).error, /holds no lease/);
  assert.equal((await session.handle({ op: "connect", file: A })).ok, true);
});

await check("a lease expires, and MCP traffic in its tab extends it", async () => {
  const { session, clock } = make();
  await session.handle({ op: "start", file: A });
  const lease = await session.handle({ op: "connect", file: A });
  clock.t += 100 * 60_000;
  session.event(A, "traffic");
  clock.t += 100 * 60_000; // 200 minutes after connect, 100 after the traffic
  assert.match((await session.handle({ op: "connect", file: A })).error, /leased/);
  clock.t += 21 * 60_000;
  const other = await session.handle({ op: "connect", file: A });
  assert.equal(other.ok, true);
  assert.notEqual(other.lease, lease.lease);
});

await check("a session answering as another profile or file is not ready", async () => {
  const { session, driver } = make();
  driver.verify = async () => ({ user: "22222222-2222-4222-8222-222222222222", file: A });
  const start = await session.handle({ op: "start", file: A });
  assert.equal(start.ok, false);
  assert.match(start.error, /another profile/);
  const other = make();
  other.driver.verify = async () => ({ user: PROFILE, file: B });
  assert.match((await other.session.handle({ op: "start", file: A })).error, /another file/);
});

await check("connect checks again, and refuses on a mismatch", async () => {
  const { session, driver } = make();
  await session.handle({ op: "start", file: A });
  driver.seen["session-1"] = { user: PROFILE, file: B };
  const answer = await session.handle({ op: "connect", file: A });
  assert.match(answer.error, /not ready: the session has another file open/);
  assert.equal(session.status().tabs[0].state, "failed");
  assert.equal(session.status().tabs[0].sessionId, null);
});

await check("no signed-in profile, not ready", async () => {
  const { session, driver } = make();
  driver.profile = "00000000-0000-0000-0000-000000000000";
  assert.match((await session.handle({ op: "start", file: A })).error, /no signed-in profile/);
});

await check("a reload invalidates the lease and the session id; the tick repairs the tab", async () => {
  const { session, driver } = make();
  await session.handle({ op: "start", file: A });
  await session.handle({ op: "connect", file: A });
  session.event(A, "reloaded");
  let tab = session.status().tabs[0];
  assert.equal(tab.state, "stale");
  assert.equal(tab.leased, false);
  assert.equal(tab.sessionId, null);
  assert.match((await session.handle({ op: "connect", file: A })).error, /not ready \(stale/);
  assert.equal(await session.tick(), "repaired");
  tab = session.status().tabs[0];
  assert.equal(tab.state, "ready");
  assert.equal(tab.sessionId, "session-2");
  assert.ok(driver.calls.includes(`reload ${A}`));
});

await check("a changed session id or a closed tab invalidates", async () => {
  const { session, driver } = make();
  await session.handle({ op: "start", file: A });
  session.event(A, "status", { status: "connected", sessionId: "session-1" });
  assert.equal(session.status().tabs[0].state, "ready");
  session.event(A, "status", { status: "connected", sessionId: "other-session" });
  assert.equal(session.status().tabs[0].state, "stale");
  await session.tick();
  session.event(A, "closed");
  assert.equal(session.status().tabs[0].state, "stale");
  await session.tick();
  assert.equal(driver.calls.filter((c) => c === `open ${A}`).length, 2, "a closed tab is opened again");
});

await check("a plugin that stopped reporting connected is reconnected after a minute", async () => {
  const { session, clock } = make();
  await session.handle({ op: "start", file: A });
  session.event(A, "status", { status: "disconnected", sessionId: null });
  clock.t += STALE_MS - 1000;
  assert.equal(await session.tick(), "ok");
  clock.t += 2000;
  assert.equal(await session.tick(), "repaired");
  assert.equal(session.status().tabs[0].state, "ready");
});

await check("stop refused while a lease is held, then stops everything", async () => {
  const { session, driver } = make();
  await session.handle({ op: "start", file: A });
  const lease = await session.handle({ op: "connect", file: A });
  assert.match((await session.handle({ op: "stop" })).error, /a lease is held/);
  assert.equal(session.exitCode, null);
  await session.handle({ op: "release", file: A, lease: lease.lease });
  assert.equal((await session.handle({ op: "stop" })).stopped, true);
  assert.equal(session.exitCode, 0);
  assert.deepEqual(session.persisted(), []);
  assert.ok(driver.calls.includes(`close ${A}`) && driver.calls.at(-1) === "close");
});

await check("idle: never while leased, after the idle time otherwise; status does not count as activity", async () => {
  const { session, clock } = make();
  await session.handle({ op: "start", file: A });
  const lease = await session.handle({ op: "connect", file: A });
  clock.t += 31 * 60_000;
  assert.equal(await session.tick(), "ok");
  await session.handle({ op: "release", file: A, lease: lease.lease });
  clock.t += 29 * 60_000;
  await session.handle({ op: "status" });
  assert.equal(await session.tick(), "ok");
  clock.t += 2 * 60_000;
  assert.equal(await session.tick(), "idle");
  assert.equal(session.exitCode, 0);
  assert.equal(session.browser, false);
});

await check("traffic keeps a session without lease alive", async () => {
  const { session, clock } = make();
  await session.handle({ op: "start", file: A });
  clock.t += 29 * 60_000;
  session.event(A, "traffic");
  clock.t += 29 * 60_000;
  assert.equal(await session.tick(), "ok");
});

await check("a supervisor without browser leaves after a minute", async () => {
  const { session, clock } = make();
  await session.handle({ op: "status" });
  clock.t += EMPTY_IDLE_MS;
  assert.equal(await session.tick(), "idle");
});

await check("browser lost: leases gone, the files kept for the restart, exit 1", async () => {
  const { session } = make();
  await session.handle({ op: "start", file: A });
  await session.handle({ op: "start", file: B });
  await session.handle({ op: "connect", file: A });
  session.browserLost();
  assert.equal(session.exitCode, 1);
  assert.deepEqual(session.persisted(), [A, B]);
  assert.ok(session.status().tabs.every((t) => !t.leased && t.sessionId === null && t.state === "lost"));
});

await check("restore after a restart opens the files again, without leases, within the tab limit", async () => {
  const { session, driver } = make();
  await session.restore([A, B, C, "not-a-file"]);
  assert.deepEqual(session.persisted(), [A, B]);
  assert.ok(session.status().tabs.every((t) => t.state === "ready" && !t.leased));
  assert.equal(driver.calls.filter((c) => c === "launch").length, 1);
});

await check("the host-wide limit refuses every command and starts nothing", async () => {
  const driver = new FakeDriver();
  const session = new Session({ config: CONFIG, driver, refuseAll: "host-wide limit reached: 1 other session(s) running (at most 1)" });
  for (const op of ["start", "status", "connect", "stop"]) {
    assert.match((await session.handle({ op, file: A })).error, /host-wide limit/);
  }
  assert.deepEqual(driver.calls, []);
});

await check("other sessions on the host", async () => {
  const entries = [{ name: "penpot-session@a.service", procs: 3 }, { name: "penpot-session@b.service", procs: 0 },
    { name: "penpot-session@me.service", procs: 5 }, { name: "something.scope", procs: 1 }];
  assert.equal(otherSessions(entries, "penpot-session@me.service"), 1);
});

await check("MCP answers as JSON and as events; the identity check's result", async () => {
  const result = { content: [{ type: "text", text: '"{\\"penpotSessionCheck\\":{\\"user\\":\\"u\\",\\"file\\":\\"f\\"}}"' }] };
  assert.deepEqual(identityFrom(mcpMessage("application/json", JSON.stringify({ jsonrpc: "2.0", id: 2, result }), 2)), { user: "u", file: "f" });
  const sse = `event: message\ndata: ${JSON.stringify({ jsonrpc: "2.0", id: 1, result: {} })}\n\nevent: message\ndata: ${JSON.stringify({ jsonrpc: "2.0", id: 2, result: { content: [{ type: "text", text: '{"penpotSessionCheck":{"user":"u","file":null}}' }] } })}\n\n`;
  assert.deepEqual(identityFrom(mcpMessage("text/event-stream", sse, 2)), { user: "u", file: null });
  assert.throws(() => mcpMessage("application/json", "{}", 2), /no answer/);
  assert.throws(() => identityFrom({ result: { isError: true, content: [{ type: "text", text: "boom" }] } }), /failed in the tab/);
  assert.throws(() => identityFrom({ error: { message: "No Penpot sessions are connected" } }), /^Error: MCP: the session is not connected to the server$/);
  assert.throws(() => identityFrom({ error: { message: COOKIE } }), (e) => e.message === "MCP: the server answered with an error");
  assert.throws(() => identityFrom({ result: { isError: true, content: [{ type: "text", text: COOKIE }] } }),
    (e) => !e.message.includes("SECRET"));
});

await check("configuration checked", async () => {
  for (const bad of [{ key: "../x" }, { base_url: "http://x" }, { max_tabs: 0 }, { idle_minutes: "30" }]) {
    assert.throws(() => checkConfig({ ...CONFIG, ...bad }), /invalid configuration/);
  }
});

await check("a driver's error text reaches neither a consumer nor the log (B1)", async () => {
  const { session, driver, logs } = make();
  driver.openTab = async () => { throw timeout(); };
  const start = await session.handle({ op: "start", file: A });
  assert.equal(start.ok, false);
  assert.equal(start.error, "not ready: opening: timeout");
  driver.signIn = async () => { throw new Error(`apiRequestContext.post: ${COOKIE}`); };
  const again = await session.handle({ op: "start", file: A });
  assert.equal(again.error, "not ready: signing-in: failed");
  const status = await session.handle({ op: "status" });
  const everything = JSON.stringify([start, again, status, logs]);
  assert.ok(!everything.includes("SECRET") && !everything.includes("Cookie") && !everything.includes("Call log"), everything);
  const failing = make();
  failing.session.stop = async () => { throw new Error(COOKIE); };
  const stop = await failing.session.handle({ op: "stop" });
  assert.equal(stop.error, "failed: command: failed");
  assert.ok(!JSON.stringify(failing.logs).includes("SECRET"));
});

await check("connect queued behind a repair, then an idle tick: the lease holds, nothing closes (S1)", async () => {
  const { session, driver, clock } = make();
  await session.handle({ op: "start", file: A });
  clock.t += 31 * 60_000; // idle by the clock
  session.event(A, "reloaded");
  let finish;
  driver.reload = (handle) => { driver.calls.push(`reload ${handle.file}`); return new Promise((r) => { finish = r; }); };
  const tick = session.tick();
  await new Promise((r) => setTimeout(r, 5));
  const connect = session.handle({ op: "connect", file: A }); // queued behind the repair
  finish();
  assert.equal(await tick, "repaired");
  const answer = await connect;
  assert.equal(answer.ok, true, JSON.stringify(answer));
  assert.equal(session.exitCode, null);
  assert.equal(session.status().tabs[0].leased, true);
  assert.ok(!driver.calls.includes("close"));
});

await check("once stopping, every queued command is refused (S1)", async () => {
  const { session, clock } = make();
  await session.handle({ op: "start", file: A });
  clock.t += 31 * 60_000;
  const tick = session.tick();
  const late = session.handle({ op: "start", file: B });
  assert.equal(await tick, "idle");
  assert.match((await late).error, /the session is stopping/);
  assert.match((await session.handle({ op: "connect", file: A })).error, /the session is stopping/);
});

await check("a transport error in connect's check refuses and changes nothing (S5)", async () => {
  const { session, driver } = make();
  await session.handle({ op: "start", file: A });
  const lease = await session.handle({ op: "connect", file: A });
  const verify = driver.verify.bind(driver);
  driver.verify = async () => { throw timeout(); };
  const refused = await session.handle({ op: "connect", file: A, lease: lease.lease });
  assert.match(refused.error, /could not be checked now \(verifying: timeout\): nothing changed/);
  assert.ok(!refused.error.includes("SECRET"));
  const tab = session.status().tabs[0];
  assert.equal(tab.state, "ready");
  assert.equal(tab.leased, true);
  driver.verify = verify;
  const renewed = await session.handle({ op: "connect", file: A, lease: lease.lease });
  assert.equal(renewed.ok, true);
  assert.equal(renewed.sessionId, "session-1");
});

await check("start checks a ready tab again; a leased tab's session id goes to its holder only (M4)", async () => {
  const { session, driver } = make();
  await session.handle({ op: "start", file: A });
  const before = driver.calls.filter((c) => c.startsWith("verify")).length;
  const reused = await session.handle({ op: "start", file: A });
  assert.equal(reused.reused, true);
  assert.equal(reused.sessionId, "session-1");
  assert.equal(driver.calls.filter((c) => c.startsWith("verify")).length, before + 1);
  const lease = await session.handle({ op: "connect", file: A });
  assert.equal(lease.sessionId, "session-1");
  assert.equal((await session.handle({ op: "start", file: A })).sessionId, null);
  assert.equal((await session.handle({ op: "status" })).tabs[0].sessionId, null);
  assert.equal((await session.handle({ op: "status" })).tabs[0].leased, true);
  // A mismatch found by start: the tab is made ready again from scratch, its lease gone.
  driver.seen["session-1"] = { user: PROFILE, file: B };
  const fresh = await session.handle({ op: "start", file: A });
  assert.equal(fresh.ok, true);
  assert.equal(fresh.sessionId, "session-2");
  assert.equal(fresh.leased, false);
  assert.ok(driver.calls.includes(`reload ${A}`));
});

await check("the control socket: one line, a size cap, malformed JSON, nothing after the first line (M3)", async () => {
  const { session } = make();
  const dir = mkdtempSync(join(tmpdir(), "penpot-session-"));
  // A socket's path has at most 107 bytes and TMPDIR can be deeper (the merge gate's is): bound and reached by its name
  // relative to its directory.
  const before = process.cwd();
  process.chdir(dir);
  const path = "s.sock";
  let after = 0;
  const server = createServer(lineHandler(session, () => { after += 1; }, 2000));
  await new Promise((r) => server.listen(path, r));
  const talk = (payload) => new Promise((resolve) => {
    const client = createConnection(path);
    let data = "";
    client.setEncoding("utf8");
    client.on("data", (d) => { data += d; });
    client.on("close", () => resolve(data));
    client.on("error", () => resolve(data));
    client.write(payload);
  });
  try {
    const status = JSON.parse(await talk('{"op":"status"}\n'));
    assert.equal(status.ok, true);
    assert.match(JSON.parse(await talk("not json\n")).error, /unknown command/);
    assert.match(JSON.parse(await talk("[1,2]\n")).error, /unknown command/);
    assert.equal(await talk("x".repeat(MAX_LINE + 10)), "", "an oversized line is cut off without an answer");
    assert.equal(await talk(`{"op":"status","pad":"${"x".repeat(MAX_LINE)}"}\n`), "", "also when its newline came with it");
    const two = await talk('{"op":"status"}\n{"op":"stop"}\n');
    assert.equal(two.trim().split("\n").length, 1);
    assert.equal(JSON.parse(two).session, "infra-validation");
    assert.equal(session.exitCode, null, "the second line was never run");
    assert.equal(after, 4);
  } finally {
    server.close();
    process.chdir(before);
    rmSync(dir, { recursive: true, force: true });
  }
});

await check("the server no longer holds the session (an MCP restart): connect marks the tab stale, the tick repairs it, start rebuilds it (N1)", async () => {
  const { session, driver, clock, logs } = make();
  await session.handle({ op: "start", file: A });
  const first = await session.handle({ op: "connect", file: A });
  assert.equal(first.ok, true);
  driver.restarted = new Set(["session-1"]);
  const refused = await session.handle({ op: "connect", file: A, lease: first.lease });
  assert.equal(refused.ok, false);
  assert.match(refused.error, /not connected to the server: the tab is being reconnected/);
  assert.equal(session.tabs.get(A).state, "stale", "not left ready with a dead session id");
  assert.equal(session.tabs.get(A).lease, null, "the dead session's lease goes with it");
  clock.t += 15_000;
  assert.equal(await session.tick(), "repaired");
  const again = await session.handle({ op: "connect", file: A });
  assert.equal(again.ok, true);
  assert.equal(again.sessionId, "session-2");
  // start on a ready tab whose session the server lost: rebuilt at once, under a new id.
  driver.restarted.add("session-2");
  await session.handle({ op: "release", file: A, lease: again.lease });
  const started = await session.handle({ op: "start", file: A });
  assert.equal(started.ok, true);
  assert.equal(started.reused, false);
  assert.equal(started.sessionId, "session-3");
  // A timeout is still not this: it changes nothing (S5).
  driver.verify = async () => { throw Object.assign(new Error("fetch timed out"), { name: "TimeoutError" }); };
  const lease = (await session.handle({ op: "connect", file: A })).lease;
  assert.equal(lease, undefined);
  assert.equal(session.tabs.get(A).state, "ready");
  assert.ok(!JSON.stringify(logs).includes("SECRET-SESSION-COOKIE"));
  assert.ok(new Gone("x") instanceof core.Reason);
});

await check("a restart restores every tab after a good run, one after a failed run, none after two (N2)", async () => {
  const saved = [A, B, "not-a-uuid"];
  assert.deepEqual(restorePlan(saved, "success", 3), { files: [A, B], failures: 0, note: null });
  const once = restorePlan(saved, "oom-kill", 0);
  assert.deepEqual([once.files, once.failures], [[A], 1]);
  assert.match(once.note, /ended with oom-kill \(1 in a row\): 1 of 2 tab\(s\) restored/);
  const twice = restorePlan(saved, "exit-code", once.failures);
  assert.deepEqual([twice.files, twice.failures], [[], 2]);
  assert.deepEqual(restorePlan(saved, "success", twice.failures).files, [A, B], "a good run resets the count");
  assert.deepEqual(restorePlan(saved, "<script>", undefined).files, [A], "an unreadable result counts as a failure");
  assert.match(restorePlan(saved, "<script>", undefined).note, /ended with unknown/);
  assert.deepEqual(restorePlan(null, "success", 0).files, []);
});

await check("the plugin's report is filtered before it reaches a tab, a consumer or the log (N3)", async () => {
  assert.deepEqual(pluginReport("connected", "ABCDEF234567QRST"), { status: "connected", sessionId: "ABCDEF234567QRST" });
  assert.deepEqual(pluginReport(`x ${COOKIE}`, "ABCDEF234567QRST"), { status: "invalid", sessionId: null });
  assert.deepEqual(pluginReport("connected", "bad id with spaces"), { status: "connected", sessionId: null });
  assert.deepEqual(pluginReport(42, null), { status: "invalid", sessionId: null });
  const { session, clock, logs } = make();
  await session.handle({ op: "start", file: A });
  session.event(A, "status", { status: COOKIE, sessionId: "session-1" });
  clock.t += STALE_MS;
  await session.tick();
  const view = await session.handle({ op: "status" });
  assert.ok(!JSON.stringify(view).includes("SECRET-SESSION-COOKIE"), "not in status");
  assert.ok(!logs.join("\n").includes("SECRET-SESSION-COOKIE"), "not in the log");
  assert.ok(logs.some((l) => l.includes("the plugin reports invalid")), logs.join("\n"));
});

await check("viewer: the route built and recognised (Penpot 2.20.0's ?screen=viewer)", async () => {
  const url = viewerUrl(CONFIG.base_url, { file: A, page: PAGE, index: 3 });
  assert.equal(url, `https://penpot.doku-lab.net/?screen=viewer&file-id=${A}&page-id=${PAGE}&section=interactions&index=3`);
  assert.ok(isViewerUrl(url, CONFIG.base_url));
  assert.equal(viewerIndex(url), 3);
  for (const bad of [`https://penpot.doku-lab.net/?screen=workspace&file-id=${A}`, `https://evil.example/?screen=viewer&file-id=${A}`,
    `https://penpot.doku-lab.net/x?screen=viewer&file-id=${A}`, `https://penpot.doku-lab.net/?screen=viewer&file-id=nope`,
    `https://penpot.doku-lab.net/?screen=viewer&screen=workspace&file-id=${A}`, `https://penpot.doku-lab.net/?screen=viewer&file-id=${A}&share-id=${B}`,
    `https://penpot.doku-lab.net/?screen=viewer&file-id=${A}&section=inspect`, "javascript:alert(1)", "about:blank", ""]) {
    assert.equal(isViewerUrl(bad, CONFIG.base_url), false, bad);
  }
});

await check("viewer: open, act, layout, close; it never touches a plugin tab, its file or its lease", async () => {
  const { session, driver } = make();
  await session.handle({ op: "start", file: A });
  const lease = (await session.handle({ op: "connect", file: A })).lease;
  const before = JSON.stringify(session.view(session.tabs.get(A)));
  driver.calls.length = 0;
  const open = await session.handle({ op: "view", action: "open", file: B, viewport: "phone" });
  assert.equal(open.ok, true, JSON.stringify(open));
  assert.deepEqual([open.file, open.page, open.viewport, open.index, open.board], [B, PAGE, "phone", 0, BOARD]);
  assert.equal((await session.handle({ op: "view", action: "click", shape: A })).ok, true);
  assert.equal((await session.handle({ op: "view", action: "click", x: 10, y: 20 })).ok, true);
  assert.equal((await session.handle({ op: "view", action: "hover", x: 389, y: 843 })).ok, true);
  assert.equal((await session.handle({ op: "view", action: "scroll", dy: 400 })).ok, true);
  assert.equal((await session.handle({ op: "view", action: "goto", index: 2 })).index, 2);
  assert.equal((await session.handle({ op: "view", action: "goto", step: "next" })).index, 3);
  assert.equal((await session.handle({ op: "view", action: "goto", step: "prev" })).index, 2);
  const layout = await session.handle({ op: "view", action: "layout" });
  assert.deepEqual(layout.children, [{ id: A, x: 1, y: 2, width: 3, height: 4 }], "ids and boxes only, bad ids dropped");
  assert.equal(layout.truncated, 1);
  assert.ok(!JSON.stringify(layout).includes("design words"));
  const status = await session.handle({ op: "status" });
  assert.deepEqual(status.viewer, { file: B, page: PAGE, viewport: "phone" });
  assert.equal(status.tabs.length, 1, "the viewer is no tab of a file");
  assert.equal((await session.handle({ op: "view", action: "close" })).closed, true);
  assert.equal((await session.handle({ op: "view", action: "layout" })).error, "no viewer open: view open first");
  assert.equal(JSON.stringify(session.view(session.tabs.get(A))), before, "the plugin tab as it was");
  assert.equal(session.tabs.get(A).lease.token, lease);
  assert.ok(!driver.calls.some((c) => /^(open|reload|connect|verify|close) /.test(c) || c === "close"), driver.calls.join("\n"));
  assert.deepEqual(driver.calls.slice(0, 3), ["signIn", `target ${B}`, "view-open 390"]);
});

await check("viewer: counts in max_tabs, both ways", async () => {
  const { session } = make();
  await session.handle({ op: "start", file: A });
  await session.handle({ op: "start", file: B });
  assert.match((await session.handle({ op: "view", action: "open", file: A })).error, /tab limit reached \(2 per session, the viewer's tab counts as one\)/);
  await session.handle({ op: "stop" });
  const second = make();
  await second.session.handle({ op: "start", file: A });
  assert.equal((await second.session.handle({ op: "view", action: "open", file: A })).ok, true);
  assert.match((await second.session.handle({ op: "start", file: B })).error, /tab limit reached \(2 per session, the viewer's tab included\)/);
  assert.equal((await second.session.handle({ op: "view", action: "open", file: B, viewport: "tablet" })).ok, true, "opening again reuses the viewer's tab");
  assert.equal(second.driver.calls.filter((c) => c.startsWith("view-open")).length, 1);
  assert.ok(second.driver.calls.includes("view-goto 0 834"));
  await second.session.handle({ op: "view", action: "close" });
  assert.equal((await second.session.handle({ op: "start", file: B })).ok, true);
});

await check("viewer: wrong arguments refused before the browser is touched", async () => {
  const { session, driver } = make();
  for (const request of [{ action: "explode" }, { action: "open" }, { action: "open", file: A, viewport: "watch" },
    { action: "open", file: A, index: -1 }, { action: "open", file: A, page: "x" }, { action: "click" },
    { action: "click", x: "1", y: 2 }, { action: "click", shape: A, x: 1, y: 1 }, { action: "scroll" },
    { action: "scroll", dx: 0.5 }, { action: "scroll", dy: 999999 }, { action: "goto" }, { action: "goto", step: "up" },
    { action: "goto", index: 1, step: "next" }]) {
    const answer = await session.handle({ op: "view", ...request });
    assert.equal(answer.ok, false, JSON.stringify(request));
  }
  assert.equal((await session.handle({ op: "view", action: "click", x: 1, y: 1 })).error, "no viewer open: view open first");
  assert.deepEqual(driver.calls, []);
  await session.handle({ op: "view", action: "open", file: A, viewport: "phone" });
  assert.match((await session.handle({ op: "view", action: "click", x: 390, y: 10 })).error, /inside the phone viewport \(390 × 844\)/);
});

await check("viewer: a driver failure is reported by its kind, never its text", async () => {
  const { session, driver, logs } = make();
  await session.handle({ op: "view", action: "open", file: A });
  driver.failViewer = true;
  const answer = await session.handle({ op: "view", action: "click", x: 1, y: 1 });
  assert.equal(answer.error, "view click: failed");
  const errors = await session.handle({ op: "view", action: "errors" });
  assert.deepEqual(errors.errors, [{ kind: "console", text: "boom Cookie: auth-token=…" }]);
  assert.ok(!JSON.stringify([answer, errors, logs]).includes("SECRET-SESSION-COOKIE"));
});

await check("viewer: screenshots bounded in size and count", async () => {
  const { session, driver, clock } = make();
  await session.handle({ op: "view", action: "open", file: A });
  driver.shots = Array.from({ length: SCREENSHOT_KEEP + 3 }, (_, i) => `view-${String(1_000 + i).padStart(13, "0")}-0001.png`).concat(["other.txt"]);
  const shot = await session.handle({ op: "view", action: "screenshot" });
  assert.equal(shot.ok, true);
  assert.equal(shot.removed, 4, "the newest KEEP - 1 stay beside the new one");
  assert.match(shot.path, /^\/state\/views\/view-0000001000000-0001\.png$/);
  assert.deepEqual(screenshotPlan(["a.png", "view-0000000000001-0001.png"]), []);
  driver.shot = Buffer.alloc(SCREENSHOT_MAX_BYTES + 1);
  clock.t += 1;
  assert.match((await session.handle({ op: "view", action: "screenshot" })).error, /larger than/);
  assert.equal(driver.calls.filter((c) => c.startsWith("save")).length, 1);
});

await check("viewer: gone on its own, closed by stop, cleared by a lost browser", async () => {
  const { session, driver } = make();
  await session.handle({ op: "view", action: "open", file: A });
  session.viewerGone("the application left the viewer");
  assert.equal((await session.handle({ op: "status" })).viewer, null);
  await session.handle({ op: "view", action: "open", file: A });
  await session.handle({ op: "stop" });
  assert.ok(driver.calls.includes("view-close"));
  const lost = make();
  await lost.session.handle({ op: "view", action: "open", file: A });
  lost.session.browserLost();
  assert.equal(lost.session.viewer, null);
});

await check("viewer: a tab gone between its load and its registration is not kept (it would hold a tab of max_tabs)", async () => {
  const { session, driver } = make();
  driver.goneOnOpen = true;
  const answer = await session.handle({ op: "view", action: "open", file: A });
  assert.equal(answer.ok, false);
  assert.match(answer.error, /went away as it opened/);
  assert.equal((await session.handle({ op: "status" })).viewer, null);
  driver.goneOnOpen = false;
  assert.equal((await session.handle({ op: "view", action: "open", file: A })).ok, true, "the next open works");
});

await check("viewer: the layout of a board drawn on a canvas, from the file's data (#794)", async () => {
  const id = (n) => `${String(n).padStart(8, "0")}-0000-4000-8000-000000000000`;
  const [board, a, b, c, inner] = [1, 2, 3, 4, 5].map(id);
  // kebab-case keys (the other spelling of Penpot's JSON; the viewer's stand-in uses camelCase)
  const objects = {
    [NIL_UUID]: { id: NIL_UUID, type: "frame", "parent-id": NIL_UUID, shapes: [board] },
    [board]: { id: board, type: "frame", "parent-id": NIL_UUID, selrect: { x: -100, y: 50, width: 200, height: 100 }, shapes: [a, b, c, a] },
    [a]: { id: a, type: "rect", "parent-id": board, selrect: { x: -90, y: 60, width: 10, height: 20 } },
    [b]: { id: b, type: "frame", "parent-id": board, selrect: { x: 0, y: 50, width: 50, height: 50 }, shapes: [inner] },
    [inner]: { id: inner, type: "path", "parent-id": b, selrect: { x: 10, y: 60, width: "1", height: 2 } },
    [c]: { id: c, type: "text", "parent-id": board, hidden: true, selrect: { x: 0, y: 0, width: 1, height: 1 } },
  };
  const file = { data: { "pages-index": { [id(9)]: { objects } } } };
  assert.equal(pageObjects(file, id(9)), objects);
  assert.deepEqual([pageObjects(file, id(8)), pageObjects(file, "x"), pageObjects(null, id(9)), pageObjects({ data: {} }, id(9))], [null, null, null, null]);
  // drawn at (10, 20), zoom 1.5
  const drawing = { x: 10, y: 20, width: 300, height: 150, viewBox: { x: 0, y: 0, width: 200, height: 100 } };
  const layout = boardLayout(objects, board, drawing);
  assert.deepEqual(layout.boardBox, { x: 10, y: 20, width: 300, height: 150 });
  assert.deepEqual(layout.children, [{ id: a, x: 25, y: 35, width: 15, height: 30 }, { id: b, x: 160, y: 20, width: 75, height: 75 }],
    "a repeated id once; a hidden shape and a shape without a numeric box left out; a nested board's content walked");
  assert.equal(layout.total, 2);
  assert.equal(boardLayout(objects, board, { ...drawing, viewBox: { x: 0, y: 0, width: 220, height: 110 } }).unavailable, LAYOUT_UNAVAILABLE.bounds);
  assert.equal(boardLayout(objects, board, { ...drawing, viewBox: { x: -10, y: -10, width: 200, height: 100 } }).unavailable, LAYOUT_UNAVAILABLE.bounds);
  assert.equal(boardLayout(objects, board, { ...drawing, viewBox: null }).unavailable, LAYOUT_UNAVAILABLE.drawing);
  for (const other of [b, a, id(7), "nope"]) {
    assert.deepEqual(boardLayout(objects, other, drawing), { board: null, unavailable: LAYOUT_UNAVAILABLE.page }, "only a board of the page");
  }
  assert.deepEqual(boardLayout(null, board, drawing), { board: null, unavailable: LAYOUT_UNAVAILABLE.page });
  // The reason travels to the consumer only as one of the fixed texts.
  assert.equal(layoutReport({ board, unavailable: LAYOUT_UNAVAILABLE.bounds }, "").unavailable, LAYOUT_UNAVAILABLE.bounds);
  assert.equal("unavailable" in layoutReport({ board, unavailable: "secret design words" }, ""), false);
});

await check("viewer: reports filtered (layout ids and boxes, errors one safe line, requests by path)", async () => {
  const many = Array.from({ length: 600 }, (_, i) => ({ id: `${String(i).padStart(8, "0")}-0000-4000-8000-000000000000`, x: i, y: 0, width: 1, height: 1 }));
  const report = layoutReport({ board: BOARD, children: many, total: 600, overlays: [{ id: "bad", x: 0, y: 0, width: 1, height: 1 }] }, "nope");
  assert.equal(report.children.length, 500);
  assert.equal(report.truncated, 100);
  assert.deepEqual(report.overlays, []);
  assert.equal(report.index, null);
  assert.deepEqual(layoutReport(null, "").children, []);
  const errors = errorReport({ dropped: 2, entries: [
    { kind: "request", method: "GET", url: "https://penpot.doku-lab.net/api/x?token=abc", status: 500 },
    { kind: "request", method: "POST", url: "https://other.example/a/b", failure: "net::ERR_BLOCKED_BY_CLIENT" },
    { kind: "request", method: "get;", url: "::", failure: "something odd" },
    { kind: "page", text: "line one Bearer abc.def\nline two" }, { kind: "nope", text: "x" },
    ...Array.from({ length: 60 }, () => ({ kind: "console", text: "x".repeat(500) }))] }, CONFIG.base_url);
  assert.deepEqual(errors.errors[0], { kind: "request", method: "GET", path: "/api/x", status: 500, failure: null });
  assert.deepEqual(errors.errors[1], { kind: "request", method: "POST", path: "https://other.example/…", status: null, failure: "net::ERR_BLOCKED_BY_CLIENT" });
  assert.deepEqual(errors.errors[2], { kind: "request", method: "?", path: "?", status: null, failure: "failed" });
  assert.deepEqual(errors.errors[3], { kind: "page", text: "line one Bearer …" });
  // C1 controls, bidirectional overrides and isolates, zero-width characters: spaces; a presigned address's signature
  // and credential redacted.
  const hostile = errorReport({ entries: [
    { kind: "console", text: "a\u009b31mb\u202ec\u2066d\u200be\u0085f\ufeffg" },
    { kind: "page", text: "GET /x?X-Amz-Credential=AKIDEXAMPLE%2F20261222&X-Amz-Signature=0123abcd&X-Amz-Security-Token=tok" }] }, CONFIG.base_url);
  assert.equal(hostile.errors[0].text, "a 31mb c d e f g");
  assert.ok(!/[\u0080-\u009f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]/.test(hostile.errors[0].text));
  assert.equal(hostile.errors[1].text, "GET /x?X-Amz-Credential=…&X-Amz-Signature=…&X-Amz-Security-Token=…");
  assert.equal(errors.errors.length, 50);
  assert.equal(errors.errors[4].text.length, 200);
  assert.equal(errors.dropped, 2 + 65 - 50);
  assert.deepEqual(Object.keys(VIEWPORTS), ["desktop", "tablet", "phone"]);
});

await check("monitoring counters: by step, sign-in refused, start and reconnect failures, browser lost, last ready (#762)", async () => {
  const { session, driver, clock } = make({}, );
  await session.handle({ op: "start", file: A });
  assert.equal(session.counters.lastReady, clock.t);
  driver.signIn = async () => { throw new Reason("sign-in refused: HTTP 400"); };
  assert.equal((await session.handle({ op: "start", file: B })).ok, false);
  assert.deepEqual([session.counters.readinessFailures["signing-in"], session.counters.signinRefused, session.counters.startFailures], [1, 1, 1]);
  driver.signIn = async () => PROFILE;
  driver.failConnect = true;
  session.event(A, "reloaded");
  await session.tick();
  assert.deepEqual([session.counters.readinessFailures.connecting, session.counters.repairFailures, session.counters.startFailures], [1, 1, 1]);
  session.browserLost();
  const m = session.metrics();
  assert.deepEqual(Object.keys(m).sort(), ["at", "browser", "browserLost", "lastReady", "leases", "readinessFailures", "ready",
    "repairFailures", "signinRefused", "startFailures", "tabs", "viewer"]);
  assert.equal(m.browserLost, 1);
  assert.equal(m.browser, false);
  assert.ok(!JSON.stringify(m).includes(A), "no file id");
});

await check("monitoring counters carry over a restart and refuse what is not a count", async () => {
  const carried = make({}).session.metrics();
  carried.readinessFailures.opening = 7;
  carried.signinRefused = 2;
  const { session } = (() => {
    const clock = { t: 5 };
    return { session: new Session({ config: CONFIG, driver: new FakeDriver(), now: () => clock.t, counters: JSON.parse(JSON.stringify(carried)) }) };
  })();
  assert.equal(session.counters.readinessFailures.opening, 7);
  assert.equal(session.counters.signinRefused, 2);
  assert.deepEqual(restoreCounters({ signinRefused: -1, startFailures: "3", repairFailures: 1.5, browserLost: 2 ** 60,
    readinessFailures: { opening: 2, "file-id": 9 } }), { readinessFailures: { starting: 0, "signing-in": 0, opening: 2, connecting: 0, verifying: 0 },
    signinRefused: 0, startFailures: 0, repairFailures: 0, browserLost: 0, lastReady: 0 });
  assert.deepEqual(restoreCounters(null).readinessFailures.verifying, 0);
});

console.log(`core: ${count} checks passed`);
