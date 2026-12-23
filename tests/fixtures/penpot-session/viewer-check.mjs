// The prototype viewer's Playwright side (#762) against a stand-in page, not Penpot: a headless Chromium whose every
// request is answered by context.route (nothing listens, nothing leaves the process), with a synthetic viewer page in
// Penpot 2.20.0's shape (data-viewer-section, shape-<uuid>, overlay-<uuid>, the ?screen=viewer route). Run by
// tests/penpot-session.py when Playwright and its Chromium are installed:
//   node viewer-check.mjs <role files directory> <playwright root> <scratch directory>
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [files, playwrightRoot, scratch] = process.argv.slice(2);
const core = await import(pathToFileURL(join(files, "core.mjs")).href);
const { ViewerDriver } = await import(pathToFileURL(join(files, "viewer.mjs")).href);
const { chromium } = createRequire(join(playwrightRoot, "package.json"))("playwright");

const BASE = "https://penpot.invalid";
const FILE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const PAGE = "dddddddd-dddd-4ddd-8ddd-dddddddddddd";
const BOARDS = ["b0000000-0000-4000-8000-000000000000", "b1111111-1111-4111-8111-111111111111"];
const CHILD = "c0000000-0000-4000-8000-000000000000";
const LINK = "c1111111-1111-4111-8111-111111111111";
const POPUP = "c2222222-2222-4222-8222-222222222222";
const LEAVE = "c3333333-3333-4333-8333-333333333333";
const OVERLAY = "e0000000-0000-4000-8000-000000000000";
const UNDER = "c4444444-4444-4444-8444-444444444444"; // a shape whose centre lies under the viewer's header

// The stand-in viewer: board <index> with four shapes. A click on LINK goes to the next board the way Penpot does (the
// address changes inside the page); POPUP opens a window; LEAVE changes the address to the workspace; the page logs a
// console error and asks for a missing resource. Above the section, as in Penpot's viewer, a header with its own
// controls (share, export, Edit): a click there would reach them, so the driver refuses any point outside the section.
function standIn(index) {
  const board = BOARDS[index] ?? BOARDS[0];
  return `<!doctype html><html><body style="margin:0">
<header id="viewer-header" style="position:absolute;left:0;top:0;width:100%;height:30px;z-index:10;background:#eee">
  <button id="share" style="width:60px;height:30px">share</button>
</header>
<section data-viewer-section="true" style="position:absolute;inset:0">
  <svg width="800" height="600" style="position:absolute;left:20px;top:10px">
    <g id="shape-${board}">
      <rect id="shape-${CHILD}" x="10" y="10" width="100" height="50"/>
      <rect id="shape-${LINK}" x="200" y="10" width="80" height="40"/>
      <rect id="shape-${POPUP}" x="300" y="10" width="80" height="40"/>
      <rect id="shape-${LEAVE}" x="400" y="10" width="80" height="40"/>
      <rect id="shape-${UNDER}" x="500" y="-10" width="40" height="20"/>
      <text id="shape-${"f".repeat(8)}-ffff-4fff-8fff-ffffffffffff" x="10" y="100">secret design words</text>
    </g>
  </svg>
  <div id="overlay-${OVERLAY}" style="position:absolute;left:500px;top:300px;width:50px;height:40px"></div>
</section>
<script>
  console.error("stand-in error token=SHOULD-NOT-SHOW");
  fetch("/missing.js").catch(() => {});
  document.getElementById("shape-${LINK}").addEventListener("pointerup", () => {
    const u = new URL(location.href); u.searchParams.set("index", "${index + 1}"); history.pushState({}, "", u);
    document.querySelector("g").id = "shape-${BOARDS[index + 1] ?? BOARDS[0]}";
  });
  document.getElementById("shape-${POPUP}").addEventListener("pointerup", () => window.open("${BASE}/elsewhere"));
  document.getElementById("shape-${LEAVE}").addEventListener("pointerup", () => {
    history.pushState({}, "", "/?screen=workspace&file-id=${FILE}");
  });
  window.addEventListener("wheel", () => { document.title = "scrolled"; });
  document.getElementById("share").addEventListener("click", () => { document.title = "shared"; });
</script></body></html>`;
}

let count = 0;
async function check(name, work) {
  await work();
  count += 1;
  console.log(`ok ${name}`);
}

const browser = await chromium.launch({ headless: true });
const context = await browser.newContext();
const requested = [];
await context.route("**/*", (route) => {
  const url = new URL(route.request().url());
  requested.push(url.href);
  if (url.origin !== BASE) return route.abort("blockedbyclient");
  if (url.pathname === "/" && url.searchParams.get("screen") === "viewer") {
    return route.fulfill({ status: 200, contentType: "text/html", body: standIn(Number(url.searchParams.get("index") ?? 0)) });
  }
  if (url.pathname === "/" ) return route.fulfill({ status: 200, contentType: "text/html", body: "<p>not the viewer</p>" });
  return route.fulfill({ status: 404, body: "" });
});
const gone = [];
const plugin = new Set(); // the pages that stand for plugin tabs
// The routes the driver adds to the context, counted (the stand-in server's above is not one of them).
let routes = 0;
const contextRoute = context.route.bind(context);
context.route = (...args) => { routes += 1; return contextRoute(...args); };
const driver = new ViewerDriver({ context, base: BASE, views: join(scratch, "views"), consumersGroup: process.env.VIEW_GROUP,
  onGone: (why) => gone.push(why), timeouts: { load: 20_000, request: 10_000 }, isPluginPage: (page) => plugin.has(page) });
const url = (index) => core.viewerUrl(BASE, { file: FILE, page: PAGE, index });

try {
  let handle;
  await check("a session that never opens a viewer has no route of the driver: a page loads freely (#791)", async () => {
    assert.equal(routes, 0);
    assert.equal(driver.guarded, false);
    const page = await context.newPage();
    const before = requested.length;
    await page.goto(`${BASE}/?screen=dashboard`);
    assert.match(await page.content(), /not the viewer/);
    assert.equal(requested.slice(before).filter((u) => u.includes("dashboard")).length, 1);
    await page.close();
    assert.equal(routes, 0);
  });

  await check("opens the viewer route at the viewport asked for; the guard installed once, first", async () => {
    handle = await driver.open(url(0), core.VIEWPORTS.phone);
    assert.deepEqual(handle.page.viewportSize(), core.VIEWPORTS.phone);
    assert.equal(core.viewerIndex(driver.url(handle)), 0);
    assert.equal(driver.guarded, true);
    assert.equal(routes, 1);
    await Promise.all([driver.guard(), driver.guard()]);
    assert.equal(routes, 1, "concurrent and later calls share the one installation");
  });

  await check("refuses to open anything but a viewer route, before any request", async () => {
    const before = requested.length;
    for (const bad of [`${BASE}/?screen=workspace&file-id=${FILE}`, "https://example.org/?screen=viewer&file-id=" + FILE, "file:///etc/passwd"]) {
      await assert.rejects(driver.open(bad, core.VIEWPORTS.desktop), /not a viewer address/);
      await assert.rejects(driver.navigate(handle, bad, null), /not a viewer address/);
    }
    assert.equal(requested.length, before);
  });

  await check("layout: board, overlays, children by id and box, no text", async () => {
    const layout = core.layoutReport(await driver.layout(handle), driver.url(handle));
    assert.equal(layout.board, BOARDS[0]);
    assert.equal(layout.index, 0);
    assert.deepEqual(layout.overlays.map((o) => o.id), [OVERLAY]);
    assert.ok(layout.children.some((c) => c.id === CHILD && c.width === 100 && c.height === 50 && c.x === 30 && c.y === 20), JSON.stringify(layout.children));
    assert.ok(!JSON.stringify(layout).includes("secret design words"));
  });

  await check("click on a hotspot follows the interaction: next board, same tab", async () => {
    await driver.pointer(handle, "click", { shape: LINK });
    const layout = core.layoutReport(await driver.layout(handle), driver.url(handle));
    assert.equal(layout.index, 1);
    assert.equal(layout.board, BOARDS[1]);
    assert.deepEqual(gone, []);
    await assert.rejects(driver.pointer(handle, "click", { shape: "99999999-9999-4999-8999-999999999999" }), /no such shape/);
  });

  await check("a click or hover outside the prototype (the viewer's header) is refused, nothing reached", async () => {
    await driver.navigate(handle, url(0), core.VIEWPORTS.desktop);
    for (const kind of ["click", "hover"]) {
      await assert.rejects(driver.pointer(handle, kind, { x: 20, y: 10 }), /outside the prototype/);
    }
    await assert.rejects(driver.pointer(handle, "click", { shape: UNDER }), /outside the prototype/);
    assert.notEqual(await handle.page.title(), "shared", "the share control was never clicked");
  });

  await check("the live validation's header point (step 8) is refused at the phone viewport, the viewer unchanged (#791)", async () => {
    const [x, y] = (process.env.VIEW_HEADER_POINT ?? "195,4").split(",").map(Number);
    await driver.navigate(handle, url(0), core.VIEWPORTS.phone);
    const before = core.layoutReport(await driver.layout(handle), driver.url(handle));
    for (const kind of ["click", "hover"]) {
      await assert.rejects(driver.pointer(handle, kind, { x, y }), /the point is outside the prototype/);
    }
    const after = core.layoutReport(await driver.layout(handle), driver.url(handle));
    assert.deepEqual([after.board, after.index], [before.board, before.index]);
    assert.notEqual(await handle.page.title(), "shared");
  });

  await check("hover, scroll and goto by address", async () => {
    await driver.pointer(handle, "hover", { x: 50, y: 40 });
    await driver.scroll(handle, 0, 300);
    assert.equal(await handle.page.title(), "scrolled");
    await driver.navigate(handle, url(0), core.VIEWPORTS.tablet);
    assert.deepEqual(handle.page.viewportSize(), core.VIEWPORTS.tablet);
    assert.equal(core.viewerIndex(driver.url(handle)), 0);
  });

  await check("a window an interaction opens loads nothing, is closed and reported", async () => {
    const before = requested.length;
    await driver.pointer(handle, "click", { shape: POPUP });
    await handle.page.waitForTimeout(500);
    assert.equal(context.pages().length, 1, "only the viewer's tab");
    assert.equal(requested.slice(before).filter((u) => u.includes("/elsewhere")).length, 0, "the popup's navigation never left");
    const report = core.errorReport(driver.errors(handle), BASE);
    assert.ok(report.errors.some((e) => e.kind === "viewer" && /new window: (nothing loaded, )?closed/.test(e.text)), JSON.stringify(report));
    assert.ok(report.errors.some((e) => e.kind === "console" && e.text.includes("token=…") && !e.text.includes("SHOULD-NOT-SHOW")), JSON.stringify(report));
    assert.ok(report.errors.some((e) => e.kind === "request" && e.path === "/missing.js" && e.status === 404), JSON.stringify(report));
    assert.deepEqual(core.errorReport(driver.errors(handle), BASE).errors, [], "taken once");
  });

  await check("a document navigation elsewhere is aborted before it leaves", async () => {
    const before = requested.length;
    await handle.page.evaluate((target) => { location.href = target; }, `${BASE}/?screen=dashboard`).catch(() => {});
    await handle.page.waitForTimeout(500);
    assert.equal(requested.slice(before).filter((u) => u.includes("dashboard")).length, 0);
    assert.ok(core.isViewerUrl(driver.url(handle), BASE));
    assert.ok(driver.errors(handle).entries.some((e) => e.kind === "viewer" && /refused/.test(e.text)));
  });

  await check("the context's guard: a page that is neither a plugin tab nor the viewer navigates nowhere; a plugin tab does", async () => {
    const stray = await context.newPage();
    const before = requested.length;
    await stray.goto(`${BASE}/?screen=dashboard`).catch(() => {});
    assert.equal(requested.slice(before).filter((u) => u.includes("dashboard")).length, 0, "aborted before it left");
    await stray.close();
    const tab = await context.newPage();
    plugin.add(tab);
    await tab.goto(`${BASE}/?screen=workspace&file-id=${FILE}`);
    assert.match(await tab.content(), /not the viewer/);
    plugin.delete(tab);
    await tab.close();
  });

  await check("screenshot: a PNG in the views directory, group-readable, rotated", async () => {
    const bytes = await driver.screenshot(handle);
    assert.ok(bytes.length > 100 && bytes.subarray(1, 4).toString() === "PNG");
    if (!process.env.VIEW_GROUP) {
      console.log("note: no group given, the views directory was not exercised");
      return;
    }
    const names = [];
    for (let i = 0; i < core.SCREENSHOT_KEEP + 2; i += 1) {
      const name = `view-${String(1_700_000_000_000 + i).padStart(13, "0")}-${String(i).padStart(4, "0")}.png`;
      driver.save(name, bytes, core.screenshotPlan(driver.list()));
      names.push(name);
    }
    const kept = readdirSync(join(scratch, "views")).sort();
    assert.deepEqual(kept, names.slice(-core.SCREENSHOT_KEEP));
    // The directory 0750 without the setgid bit (the unit's RestrictSUIDSGID refuses it); each file given the
    // consumers' group through its own descriptor, 0640.
    const gid = Number(readFileSync("/etc/group", "utf8").split("\n").map((l) => l.split(":")).find((f) => f[0] === process.env.VIEW_GROUP)[2]);
    for (const name of kept) {
      const file = statSync(join(scratch, "views", name));
      assert.equal(file.mode & 0o7777, 0o640);
      assert.equal(file.gid, gid);
    }
    assert.equal(statSync(join(scratch, "views")).mode & 0o7777, 0o750);
    assert.equal(statSync(join(scratch, "views")).gid, gid);
    assert.throws(() => driver.save("../escape.png", bytes, []), /bad name/);
  });

  await check("the application leaving the viewer closes the tab and says so", async () => {
    await driver.pointer(handle, "click", { shape: LEAVE }).catch(() => {});
    await new Promise((r) => setTimeout(r, 300));
    assert.deepEqual(gone, ["the application left the viewer"]);
    assert.equal(context.pages().length, 0);
  });

  await check("close is quiet: no gone event for a close the session asked for", async () => {
    const again = await driver.open(url(0), core.VIEWPORTS.desktop);
    await driver.close(again);
    await new Promise((r) => setTimeout(r, 100));
    assert.equal(gone.length, 1);
    assert.equal(routes, 1, "a second viewer adds no route");
  });
} finally {
  await browser.close();
}
console.log(`viewer: ${count} checks passed`);
