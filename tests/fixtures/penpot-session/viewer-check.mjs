// The prototype viewer's Playwright side (#762) against a stand-in page, not Penpot: a headless Chromium whose every
// request is answered by context.route (nothing listens, nothing leaves the process), with a synthetic viewer page in
// Penpot 2.20.0's shape as deployed (#794): the board drawn on a canvas, an svg of hotspots over it (no ids), the
// boards' thumbnails outside the viewer's section, overlay-<uuid>, the ?screen=viewer route; the shapes' ids and boxes
// in a stand-in of the file's get-file answer. Run by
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
const ROOT = "00000000-0000-0000-0000-000000000000";
const BOARDS = ["b0000000-0000-4000-8000-000000000000", "b1111111-1111-4111-8111-111111111111", "b2222222-2222-4222-8222-222222222222"];
const CHILD = "c0000000-0000-4000-8000-000000000000";
const LINK = "c1111111-1111-4111-8111-111111111111";
const POPUP = "c2222222-2222-4222-8222-222222222222";
const LEAVE = "c3333333-3333-4333-8333-333333333333";
const OVERLAY = "e0000000-0000-4000-8000-000000000000";
const UNDER = "c4444444-4444-4444-8444-444444444444"; // a shape whose centre lies under the viewer's header
const TEXT = "c5555555-5555-4555-8555-555555555555";
const GROUP = "c6666666-6666-4666-8666-666666666666";
const NESTED = "c7777777-7777-4777-8777-777777777777"; // inside GROUP
const HIDDEN = "c8888888-8888-4888-8888-888888888888";
const ROTATED = "c9999999-9999-4999-8999-999999999999";
const OUTSIDE = "caaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"; // clipped by the board: its centre is past the board's edge
const CHILD1 = "cbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"; // on board 1
const CHILD2 = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"; // on board 2

// The file's page as get-file answers it (camelCase keys, as Penpot's JSON): board 0 at (1000, 200) in the file,
// 400 × 300; board 1 at the origin; board 2 drawn past its box (a shadow): its drawing's view box is larger.
function shape(id, type, parentId, x, y, width, height, extra = {}) {
  return { id, type, name: "secret name", parentId, frameId: parentId, x, y, width, height,
    selrect: { x, y, width, height, x1: x, y1: y, x2: x + width, y2: y + height },
    points: [{ x, y }, { x: x + width, y }, { x: x + width, y: y + height }, { x, y: y + height }], ...extra };
}
const OBJECTS = Object.fromEntries([
  shape(ROOT, "frame", ROOT, 0, 0, 0, 0, { shapes: BOARDS }),
  shape(BOARDS[0], "frame", ROOT, 1000, 200, 400, 300, { shapes: [CHILD, LINK, POPUP, LEAVE, UNDER, TEXT, GROUP, HIDDEN, ROTATED, OUTSIDE] }),
  shape(CHILD, "rect", BOARDS[0], 1005, 205, 50, 25),
  shape(LINK, "rect", BOARDS[0], 1100, 205, 40, 20, { interactions: [{ eventType: "click" }] }),
  shape(POPUP, "rect", BOARDS[0], 1150, 205, 40, 20, { interactions: [{ eventType: "click" }] }),
  shape(LEAVE, "rect", BOARDS[0], 1200, 205, 40, 20, { interactions: [{ eventType: "click" }] }),
  shape(UNDER, "rect", BOARDS[0], 1250, 202, 20, 5),
  shape(TEXT, "text", BOARDS[0], 1005, 250, 100, 20, { content: { type: "root", children: [{ text: "secret design words" }] } }),
  shape(GROUP, "group", BOARDS[0], 1010, 300, 20, 20, { shapes: [NESTED] }),
  shape(NESTED, "rect", GROUP, 1010, 300, 20, 20),
  shape(HIDDEN, "rect", BOARDS[0], 1300, 300, 10, 10, { hidden: true }),
  { ...shape(ROTATED, "rect", BOARDS[0], 1295, 255, 20, 20), points: [{ x: 1300, y: 250 }, { x: 1320, y: 260 }, { x: 1310, y: 280 }, { x: 1290, y: 270 }] },
  shape(OUTSIDE, "rect", BOARDS[0], 1390, 450, 40, 40),
  shape(BOARDS[1], "frame", ROOT, 0, 0, 400, 300, { shapes: [CHILD1] }),
  shape(CHILD1, "rect", BOARDS[1], 10, 10, 100, 50),
  shape(BOARDS[2], "frame", ROOT, 2000, 0, 400, 300, { shapes: [CHILD2], shadow: [{ style: "drop-shadow", blur: 10 }] }),
  shape(CHILD2, "rect", BOARDS[2], 2010, 10, 100, 50),
].map((s) => [s.id, s]));
const FILE_ANSWER = { id: FILE, data: { pages: [PAGE], pagesIndex: { [PAGE]: { id: PAGE, name: "secret page", objects: OBJECTS } } } };

// The stand-in viewer, board <index>, drawn the way the deployed Penpot draws it: in the viewer's section a canvas
// (pointer-events none) and over it an svg of the board's bounds (view box "0 0 400 300", drawn at 800 × 600 from
// (20, 10): zoom 2), holding one hotspot (a g and a rect, no id) per shape with an interaction; board 2's view box is
// larger than its box (a shadow). Outside the section, the thumbnails strip: one svg per board, its outermost element
// shape-<board> (one holds a nested svg, as an svg shape would). A click on LINK's hotspot goes to the next board the way
// Penpot does (the address changes inside the page); POPUP opens a window; LEAVE changes the address to the workspace;
// the page logs a console error and asks for a missing resource. Above the section, as in Penpot's viewer, a header with
// its own controls (share, export, Edit): a click there would reach them, so the driver refuses any point outside the
// section.
function standIn(index) {
  const board = BOARDS[index] ?? BOARDS[0];
  const [vw, vh] = index === 2 ? [420, 320] : [400, 300];
  const hotspot = (name, x) => `<g data-hotspot="${name}" style="cursor:pointer"><rect x="${x}" y="5" width="40" height="20" pointer-events="all" fill-opacity="0"/></g>`;
  const thumbs = BOARDS.map((b, i) => `<button><div class="thumbnail-preview${i === index ? " selected" : ""}"><svg viewBox="0 0 400 300">
    <g id="shape-${b}"><rect id="shape-${i === 0 ? CHILD : i === 1 ? CHILD1 : CHILD2}"/>${i === 0 ? `<svg><g id="shape-${NESTED}"></g></svg>` : ""}</g></svg></div></button>`).join("");
  return `<!doctype html><html><body style="margin:0">
<header id="viewer-header" style="position:absolute;left:0;top:0;width:100%;height:30px;z-index:10;background:#eee">
  <button id="share" style="width:60px;height:30px">share</button>
</header>
<section data-viewer-section="true" style="position:absolute;inset:0">
  <div style="position:absolute;left:20px;top:10px;width:${vw * 2}px;height:${vh * 2}px">
    <div style="position:absolute;inset:0">
      <canvas id="screenshot-${board}" width="${vw * 2}" height="${vh * 2}" style="width:100%;height:100%;pointer-events:none"></canvas>
      <svg viewBox="0 0 ${vw} ${vh}" width="${vw * 2}" height="${vh * 2}" fill="none" style="position:absolute;top:0;left:0">
        <g>${index === 0 ? hotspot("link", 100) + hotspot("popup", 150) + hotspot("leave", 200) : ""}</g>
      </svg>
    </div>
  </div>
  <div id="overlay-${OVERLAY}" style="position:absolute;left:500px;top:300px;width:50px;height:40px"></div>
</section>
<section class="viewer-thumbnails" style="position:absolute;left:0;bottom:0;width:100%;height:0;overflow:hidden">${thumbs}</section>
<script>
  console.error("stand-in error token=SHOULD-NOT-SHOW");
  fetch("/missing.js").catch(() => {});
  const on = (name, work) => { const el = document.querySelector('[data-hotspot="' + name + '"]'); if (el) el.addEventListener("pointerup", work); };
  on("link", () => {
    const u = new URL(location.href); u.searchParams.set("index", "${index + 1}"); history.pushState({}, "", u);
  });
  on("popup", () => window.open("${BASE}/elsewhere"));
  on("leave", () => {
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
const reads = []; // the files the driver read (get-file)
const driver = new ViewerDriver({ context, base: BASE, views: join(scratch, "views"), consumersGroup: process.env.VIEW_GROUP,
  onGone: (why) => gone.push(why), timeouts: { load: 20_000, request: 10_000 }, isPluginPage: (page) => plugin.has(page),
  readFile: async (id) => { reads.push(id); return structuredClone(FILE_ANSWER); } });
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

  await check("layout of a board drawn on a canvas (#794): the board from the thumbnails, ids and boxes from the file, no text", async () => {
    const layout = core.layoutReport(await driver.layout(handle), driver.url(handle));
    assert.equal(layout.board, BOARDS[0]);
    assert.equal(layout.index, 0);
    assert.equal(layout.unavailable, undefined);
    assert.deepEqual(layout.boardBox, { x: 20, y: 10, width: 800, height: 600 }, "the svg over the canvas: the board at zoom 2");
    assert.deepEqual(layout.overlays.map((o) => o.id), [OVERLAY]);
    assert.deepEqual(layout.children.map((c) => c.id), [CHILD, LINK, POPUP, LEAVE, UNDER, TEXT, GROUP, NESTED, ROTATED, OUTSIDE],
      "depth first in the board's order; the hidden shape left out");
    const at = Object.fromEntries(layout.children.map((c) => [c.id, c]));
    assert.deepEqual(at[CHILD], { id: CHILD, x: 30, y: 20, width: 100, height: 50 }, "file (1005, 205) 50 × 25: offset by the board's origin, zoom 2");
    assert.deepEqual(at[ROTATED], { id: ROTATED, x: 600, y: 110, width: 60, height: 60 }, "a rotated shape: the box of its corners");
    assert.ok(!/secret/.test(JSON.stringify(layout)), "no text, no name");
    assert.ok(reads.length > 0 && reads.every((id) => id === FILE), "only the viewer's file was read");
  });

  await check("click on a hotspot follows the interaction: next board, same tab", async () => {
    await driver.pointer(handle, "click", { shape: LINK });
    const layout = core.layoutReport(await driver.layout(handle), driver.url(handle));
    assert.equal(layout.index, 1);
    assert.equal(layout.board, BOARDS[1]);
    assert.deepEqual(layout.children, [{ id: CHILD1, x: 40, y: 30, width: 200, height: 100 }]);
    assert.deepEqual(gone, []);
    await assert.rejects(driver.pointer(handle, "click", { shape: "99999999-9999-4999-8999-999999999999" }), /no such shape/);
  });

  await check("a click or hover outside the prototype (the viewer's header) is refused, nothing reached", async () => {
    await driver.navigate(handle, url(0), core.VIEWPORTS.desktop);
    for (const kind of ["click", "hover"]) {
      await assert.rejects(driver.pointer(handle, kind, { x: 20, y: 10 }), /outside the prototype/);
    }
    await assert.rejects(driver.pointer(handle, "click", { shape: UNDER }), /outside the prototype/);
    await assert.rejects(driver.pointer(handle, "click", { shape: OUTSIDE }), /not on the board in the viewport/);
    await assert.rejects(driver.pointer(handle, "click", { shape: HIDDEN }), /no such shape/);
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

  await check("a board drawn past its box (a shadow): its id, no positions, and a click on a shape refused (#794)", async () => {
    await driver.navigate(handle, url(2), core.VIEWPORTS.desktop);
    const layout = core.layoutReport(await driver.layout(handle), driver.url(handle));
    assert.equal(layout.board, BOARDS[2]);
    assert.deepEqual([layout.boardBox, layout.children], [null, []]);
    assert.equal(layout.unavailable, core.LAYOUT_UNAVAILABLE.bounds);
    await assert.rejects(driver.pointer(handle, "click", { shape: CHILD2 }), /shapes have no position here/);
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
