// Run from frontend with DIST pointing at a built reference and OUT outside
// the source tree. PW_MODULE can name a local Playwright ESM entry point.
import assert from "node:assert/strict";
import { appendFileSync, mkdirSync, realpathSync } from "node:fs";
import { basename, join, resolve, sep } from "node:path";

export const wait = ms => new Promise(done => setTimeout(done, ms));
export const box = loc => loc.boundingBox();
const sessions = new WeakMap();
const origin = "http://127.0.0.1:4193";

export async function swipe(p, fromY, toY, x = 190) {
  const { cdp, log } = sessions.get(p);
  log({ swipe: [x, fromY, x, toY] });
  const touch = (type, y) => cdp.send("Input.dispatchTouchEvent", {
    type, touchPoints: y == null ? [] : [{ x, y: Math.round(y), id: 1 }]
  });
  await touch("touchStart", fromY);
  for (let i = 1; i <= 10; i++) {
    await touch("touchMove", fromY + (toY - fromY) * i / 10);
    await wait(14);
  }
  await wait(110);
  await touch("touchEnd");
  await wait(180);
}

export async function tapAt(p, x, y, delay = 190) {
  x = Math.round(x);
  y = Math.round(y);
  const { width, height } = p.viewportSize();
  assert(x >= 0 && y >= 0 && x < width && y < height, "Outside viewport");
  const tag = await p.evaluate(([x,y]) => document.elementFromPoint(x,y)?.tagName, [x,y]);
  sessions.get(p).log({ tap: [x, y], tag });
  await p.touchscreen.tap(x, y);
  await wait(delay);
}

// Measure before any gesture. Only a coordinate touch on the real hit target
// counts. Use scroll:false for an arrival or an action that must already fit.
export async function tap(p, loc, { scroll = true, x, delay = 190 } = {}) {
  const { width, height } = p.viewportSize();
  await loc.waitFor({state: "visible"});
  for (let i = 0; i <= 12; i++) {
    const hit = await loc.evaluate(el => {
      const { x, y, width, height } = el.getBoundingClientRect();
      const cx = Math.round(x + width / 2), cy = Math.round(y + height / 2);
      const top = document.elementFromPoint(cx, cy);
      return { x, y, width, height, cx, cy, owns: el.contains(top), tag: el.tagName };
    });
    sessions.get(p).log({ before: hit });
    if (hit.owns) return tapAt(p, hit.cx, hit.cy, delay);
    assert(scroll && i < 12, "Cannot touch target at " + JSON.stringify(hit));
    const margin = Math.round(Math.min(150, height / 5));
    const dy = Math.min(height - 2 * margin, Math.max(110, Math.abs(hit.cy - height / 2) + 15));
    const up = hit.cy > height / 2;
    const from = up ? height - margin : margin;
    await swipe(p, from, up ? from - dy : from + dy, x ?? Math.round(width / 2));
  }
}

export async function run(test) {
  const { chromium } = await import(process.env.PW_MODULE || "playwright");
  const root = realpathSync(process.env.DIST || "reference/dist");
  assert(process.env.OUT, "Set OUT to the evidence directory");
  const out = resolve(process.env.OUT);
  mkdirSync(out, { recursive: true });
  const log = entry => appendFileSync(join(out, basename(process.argv[1], ".mjs") + ".jsonl"),
    JSON.stringify({ time: new Date().toISOString(), ...entry }) + "\n");
  const browser = await chromium.launch({ args: ["--disable-background-networking",
    "--disable-component-update", "--disable-sync", "--host-resolver-rules=MAP * ~NOTFOUND"] });
  const errors = [];
  let context;
  async function open(route, { width = 390, height = 844, desktop = false, dark = false, timezoneId = "UTC" } = {}) {
    await context?.close();
    context = await browser.newContext({
      viewport: { width, height }, screen: { width, height }, isMobile: !desktop, hasTouch: !desktop,
      locale: "en-GB", timezoneId, deviceScaleFactor: 1, serviceWorkers: "block",
      colorScheme: dark ? "dark" : "light"
    });
    await context.route("**/*", async request => {
      const url = new URL(request.request().url());
      if (url.origin === origin && request.request().method() === "GET") {
        try {
          const path = realpathSync(resolve(root, "." + url.pathname));
          if (path.startsWith(root + sep)) return request.fulfill({ path });
        } catch { /* Reject paths outside the built reference. */ }
      }
      errors.push("Unexpected request");
      return request.abort();
    });
    await context.routeWebSocket("**/*", ws => { errors.push("Unexpected WebSocket"); ws.close(); });
    const p = await context.newPage();
    sessions.set(p, { cdp: await context.newCDPSession(p), log });
    p.setDefaultTimeout(4500);
    p.on("pageerror", e => errors.push(e.name));
    const url = new URL("/daily.html" + route, origin);
    if (dark) url.searchParams.set("theme", "dark");
    log({ route, width, height, desktop, dark, browser: browser.version() });
    await p.goto(url.href);
    await p.evaluate(() => document.fonts.ready);
    await wait(url.hash === "#/" ? 1450 : 500);
    return p;
  }
  const shot = (p, key) => p.screenshot({ path: join(out, basename(key) + ".png") });
  try {
    await test({ open, log, shot });
    assert.deepEqual(errors, [], "Browser errors");
    log({ passed: true });
  } finally {
    await browser.close();
  }
}
