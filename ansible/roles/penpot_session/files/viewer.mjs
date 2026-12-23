// Managed by homelab-iac (ansible/roles/penpot_session; #762, docs/guides/penpot-agent-sessions.md "Prototype viewer").
// The prototype viewer's tab, on the Playwright side: opened in the session's own browser context (the persistent
// profile, signed in as the project's identity), beside the plugin tabs and never one of them. supervisor.mjs creates it
// with the context; tests/fixtures/penpot-session/viewer-check.mjs drives it against a stand-in page.
//
// What it guarantees:
// - the tab loads only viewer routes of the session's Penpot (core.mjs, isViewerUrl): a document navigation elsewhere
//   is aborted before it leaves (the tab's own route); an address change of the application itself to another screen
//   closes the tab. A redirect is the exception: Playwright's routes see a navigation's first request only, not its
//   redirect hops, so a viewer address that the server redirects elsewhere loads there, and the tab is then closed
//   (framenavigated) after the page has loaded, not before;
// - across the whole context (guard), from the first view open on: a document navigation of any page that is neither a
//   plugin tab nor the viewer's tab is aborted, so a window an interaction opens ("open URL", target=_blank) loads
//   nothing before it is closed (installed lazily: a route turns the context's HTTP cache off, #791);
// - a click or a hover lands on the prototype only: the element at the point must be inside the viewer's section,
//   never its header (share link, export, Edit);
// - the layout is ids, positions and sizes read from the rendered shapes' element ids (Penpot 2.20.0,
//   frontend/src/app/main/ui/shapes/shape.cljs: each shape's element has the id shape-<uuid>; viewer.cljs: the
//   viewport is the element with data-viewer-section, an overlay the element overlay-<uuid>): no text, no name;
// - errors are kept by kind (console, page, request) with a bounded buffer; core.mjs (errorReport) decides what a
//   consumer sees.
// Nothing here listens, opens a debugging port or writes outside the session's views directory.
import { chmodSync, chownSync, closeSync, fchmodSync, fchownSync, mkdirSync, openSync, readFileSync, readdirSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { Reason, SCREENSHOT_NAME, isViewerUrl } from "./core.mjs";

const RAW_ERRORS = 200; // kept between two "errors" calls; the rest is counted
const RAW_TEXT = 1000; // characters of an error's text kept when recorded (core.mjs cuts what a consumer sees to 200)
const EVALUATE_MS = 10_000; // an evaluation in the page (layout, point checks) that takes longer is abandoned
const SETTLE_MS = 400; // after a click, a hover, a scroll: Penpot's transitions start on pointer up

// The layout, read in the page: element ids and boxes only.
function readLayout() {
  const section = document.querySelector("[data-viewer-section]");
  if (!section) return null;
  const box = (el) => {
    const r = el.getBoundingClientRect();
    return { x: r.x, y: r.y, width: r.width, height: r.height };
  };
  const overlays = [...section.querySelectorAll('[id^="overlay-"]')];
  const inOverlay = (el) => overlays.some((o) => o.contains(el));
  // The board: the first shape with no shape around it (closest() walks the ancestors: linear, not shape × shape).
  const board = [...section.querySelectorAll('[id^="shape-"]')]
    .find((el) => !inOverlay(el) && !(el.parentElement && el.parentElement.closest('[id^="shape-"]'))) ?? null;
  const all = board ? [...board.querySelectorAll('[id^="shape-"]')] : [];
  return {
    board: board ? board.id.slice(6) : null,
    boardBox: board ? box(board) : null,
    overlays: overlays.map((o) => ({ id: o.id.slice(8), ...box(o) })),
    children: all.slice(0, 600).map((el) => ({ id: el.id.slice(6), ...box(el) })),
    total: all.length,
  };
}

// Whether the element at a point of the viewport is inside the viewer's section (the prototype), not its header.
function insideViewer(point) {
  const section = document.querySelector("[data-viewer-section]");
  const el = document.elementFromPoint(point.x, point.y);
  return Boolean(section && el && section.contains(el));
}

// The point at the centre of a shape's rendered box, inside the viewport, or null.
function shapePoint(id) {
  const el = document.getElementById(`shape-${id}`);
  const section = document.querySelector("[data-viewer-section]");
  if (!el || !section || !section.contains(el)) return null;
  const r = el.getBoundingClientRect();
  const x = r.x + r.width / 2;
  const y = r.y + r.height / 2;
  return x >= 0 && y >= 0 && x < window.innerWidth && y < window.innerHeight ? { x, y } : null;
}

export class ViewerDriver {
  // context: the session's BrowserContext; base: Penpot's address; views: the directory for screenshots (created on
  // first use, group consumersGroup, mode 0750, each file given the group); onGone(why): the tab went away on its own.
  // isPluginPage(page): whether a page is one of the session's plugin tabs (guard).
  constructor({ context, base, views, consumersGroup, onGone, timeouts, isPluginPage = () => false }) {
    Object.assign(this, { context, base, views, consumersGroup, onGone, timeouts, isPluginPage });
    this.viewerPages = new Map(); // the viewer's page -> its handle
    this.guarding = null; // the guard's installation, once (#791)
  }

  // Whether the guard is installed: only once a viewer has been asked for.
  get guarded() { return this.guarding !== null; }

  // Once per context, at the first view open (#791), not at the browser's launch: Playwright turns the HTTP cache off
  // for a context with a route, so a guard installed with the browser would make every workspace tab download Penpot's
  // bundles again. The guard is there for windows a prototype's interactions open, and those need a viewer; the
  // trade-off: before the first view open, a window a workspace tab (Penpot itself) opened is not stopped. From then on
  // a document navigation of a page that is neither a plugin tab nor the viewer's tab is aborted.
  // Registered after any other context route, so it runs first; what it lets through falls back to them. Concurrent
  // calls share one installation; a failed one is tried again by the next call.
  guard() {
    this.guarding ??= this.install().catch((error) => {
      this.guarding = null;
      throw error;
    });
    return this.guarding;
  }

  async install() {
    await this.context.route("**/*", (route) => {
      const request = route.request();
      if (!request.isNavigationRequest()) return route.fallback();
      let page = null;
      try {
        page = request.frame().page();
      } catch {
        // A window still opening has no frame yet (Playwright: "Frame for this navigation request is not available"):
        // the first navigation of a window an interaction opened. Refused; the session has one viewer, which says so.
        for (const handle of this.viewerPages.values()) {
          handle.record({ kind: "viewer", text: "an interaction opened a new window: nothing loaded, closed" });
        }
        return route.abort("aborted");
      }
      if (this.viewerPages.has(page) || this.isPluginPage(page)) return route.fallback();
      // A window opened by the viewer (or any stray page): nothing loads, the window is closed, and the viewer that
      // opened it says so in its errors. Playwright reports no popup event for a window whose first navigation failed.
      this.stray(page);
      return route.abort("aborted");
    });
  }

  stray(page) {
    page.opener().then((opener) => {
      const handle = opener ? this.viewerPages.get(opener) : null;
      if (handle) handle.record({ kind: "viewer", text: "an interaction opened a new window: nothing loaded, closed" });
    }).catch(() => {}).finally(() => {
      if (!this.viewerPages.has(page) && !this.isPluginPage(page)) page.close().catch(() => {});
    });
  }

  // page.evaluate has no timeout of its own: a page that does not answer is abandoned after EVALUATE_MS.
  async evaluate(page, fn, arg) {
    let timer;
    const late = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Reason("the viewer's page did not answer in time")), EVALUATE_MS);
    });
    try {
      return await Promise.race([page.evaluate(fn, arg), late]);
    } finally {
      clearTimeout(timer);
    }
  }

  async open(url, viewport) {
    if (!isViewerUrl(url, this.base)) throw new Reason("view open: not a viewer address");
    await this.guard(); // before the viewer's page exists, so nothing it opens escapes
    const page = await this.context.newPage();
    const handle = { page, errors: [], dropped: 0, closing: false };
    this.viewerPages.set(page, handle);
    const record = (entry) => {
      if (typeof entry.text === "string") entry.text = entry.text.slice(0, RAW_TEXT);
      if (typeof entry.url === "string") entry.url = entry.url.slice(0, RAW_TEXT);
      if (handle.errors.length < RAW_ERRORS) handle.errors.push(entry);
      else handle.dropped += 1;
    };
    handle.record = record;
    // Before anything loads: a document navigation of the tab to anything but a viewer route never leaves.
    await page.route("**/*", (route) => {
      const request = route.request();
      if (request.isNavigationRequest() && request.frame() === page.mainFrame() && !isViewerUrl(request.url(), this.base)) {
        record({ kind: "viewer", text: "a navigation away from the viewer was refused" });
        return route.abort("aborted"); // ERR_ABORTED: the navigation is cancelled, no error page commits
      }
      return route.fallback();
    });
    page.on("framenavigated", (frame) => {
      if (frame === page.mainFrame() && !handle.closing && frame.url() !== "about:blank" && !isViewerUrl(frame.url(), this.base)) {
        this.gone(handle, "the application left the viewer");
      }
    });
    page.on("popup", (popup) => {
      record({ kind: "viewer", text: "an interaction opened a new window: closed" });
      popup.close().catch(() => {});
    });
    page.on("console", (message) => {
      if (message.type() === "error") record({ kind: "console", text: message.text() });
    });
    page.on("pageerror", (error) => record({ kind: "page", text: error && error.message }));
    page.on("requestfailed", (request) => {
      const failure = request.failure();
      record({ kind: "request", method: request.method(), url: request.url(), failure: failure ? failure.errorText : "failed" });
    });
    page.on("response", (response) => {
      if (response.status() >= 400) record({ kind: "request", method: response.request().method(), url: response.url(), status: response.status() });
    });
    page.on("crash", () => this.gone(handle, "the viewer's tab crashed"));
    page.on("close", () => {
      this.viewerPages.delete(page);
      if (!handle.closing) {
        handle.closing = true;
        this.onGone("the viewer's tab closed");
      }
    });
    try {
      await this.navigate(handle, url, viewport);
    } catch (error) {
      handle.closing = true;
      await page.close().catch(() => {});
      throw error;
    }
    return handle;
  }

  async navigate(handle, url, viewport) {
    if (!isViewerUrl(url, this.base)) throw new Reason("view: not a viewer address");
    if (handle.closing) throw new Reason("view: the viewer's tab is gone");
    const { page } = handle;
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url, { timeout: this.timeouts.load });
    await page.locator("[data-viewer-section]").waitFor({ state: "visible", timeout: this.timeouts.load });
  }

  gone(handle, why) {
    if (handle.closing) return;
    handle.closing = true;
    handle.page.close().catch(() => {});
    this.onGone(why);
  }

  url(handle) {
    return handle.page.url();
  }

  alive(handle) {
    return !handle.closing;
  }

  async pointer(handle, kind, target) {
    const { page } = handle;
    let point = target;
    if (target.shape) {
      point = await this.evaluate(page, shapePoint, target.shape);
      if (!point) throw new Reason(`view ${kind}: no such shape in the viewport`);
    }
    // Only the prototype: never the viewer's header (share link, export, Edit), whatever the coordinates.
    if (!(await this.evaluate(page, insideViewer, point))) {
      throw new Reason(`view ${kind}: the point is outside the prototype (the viewer's own controls are not reachable)`);
    }
    if (kind === "click") await page.mouse.click(point.x, point.y);
    else await page.mouse.move(point.x, point.y);
    await page.waitForTimeout(SETTLE_MS);
  }

  async scroll(handle, dx, dy) {
    const { page } = handle;
    const size = page.viewportSize();
    await page.mouse.move(size.width / 2, size.height / 2);
    await page.mouse.wheel(dx, dy);
    await page.waitForTimeout(SETTLE_MS);
  }

  async layout(handle) {
    return this.evaluate(handle.page, readLayout);
  }

  errors(handle) {
    const taken = { entries: handle.errors.splice(0), dropped: handle.dropped };
    handle.dropped = 0;
    return taken;
  }

  async screenshot(handle) {
    return handle.page.screenshot({ type: "png", fullPage: false, timeout: this.timeouts.request });
  }

  // The directory consumers read screenshots from: owned by the session's account, group the consumers' group, 0750.
  // No setgid bit: the unit's RestrictSUIDSGID=yes refuses it (EPERM). Each file is given the group itself (save). The
  // session runs with that group as a supplementary group (the unit's SupplementaryGroups=), so it may give it.
  prepareViews() {
    if (this.viewsReady) return;
    const entry = readFileSync("/etc/group", "utf8").split("\n").map((l) => l.split(":")).find((f) => f[0] === this.consumersGroup);
    const gid = entry ? Number(entry[2]) : NaN;
    if (!Number.isInteger(gid)) throw new Reason("view screenshot: the consumers' group is unknown on this host");
    try {
      mkdirSync(this.views, { mode: 0o750 });
    } catch (error) {
      if (error.code !== "EEXIST") throw new Reason("view screenshot: cannot create the views directory");
    }
    if (!statSync(this.views).isDirectory()) throw new Reason("view screenshot: the views path is not a directory");
    chownSync(this.views, process.getuid(), gid);
    chmodSync(this.views, 0o750);
    this.gid = gid;
    this.viewsReady = true;
  }

  list() {
    this.prepareViews();
    return readdirSync(this.views).filter((n) => SCREENSHOT_NAME.test(n));
  }

  save(name, bytes, remove) {
    this.prepareViews();
    if (!SCREENSHOT_NAME.test(name)) throw new Reason("view screenshot: bad name");
    for (const old of remove) {
      if (SCREENSHOT_NAME.test(old)) {
        try { unlinkSync(join(this.views, old)); } catch { /* gone already */ }
      }
    }
    const path = join(this.views, name);
    // Through the descriptor of the file this call created (wx: never an existing name, never through a link): the
    // consumers' group, then 0640 (the unit's UMask=0077 took the group's read away at creation).
    const fd = openSync(path, "wx", 0o600);
    try {
      writeFileSync(fd, bytes);
      fchownSync(fd, process.getuid(), this.gid);
      fchmodSync(fd, 0o640);
    } finally {
      closeSync(fd);
    }
    return path;
  }

  async close(handle) {
    if (handle.closing) return;
    handle.closing = true;
    await handle.page.close();
  }
}
