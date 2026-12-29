// After npm run build, run with Playwright (PW_MODULE) and optional CHROMIUM_PATH.
// Every request stays in this browser harness, including the WebSocket.
import assert from "node:assert/strict";
import { join, resolve } from "node:path";

const { chromium } = await import(process.env.PW_MODULE || "playwright");
const dist = resolve(process.env.DIST || "dist");
const origin = "http://127.0.0.1:4193";
const gardens = Array.from({ length: 15 }, (_, i) => ({
  garden_id: "g-" + i, name: "Terrace", systems: [], node_count: 0,
  unassigned_node_count: 0, display_order: i,
}));
const detail = "/gardens/g-8";
const api = {
  "/api/gardens": { items: gardens },
  ["/api" + detail]: { ...gardens[8], nodes: [] },
  "/api/nodes": { items: [] },
  "/api/garden-health": { gardens: [] },
  "/api/fleet": {
    generated_at: "2026-08-14T10:00:00Z",
    evidence: { measurements: "available", firmware_artifact: "absent" },
    counts: { setup: 0, operational: 0, needs_attention: 0 }, items: [],
  },
};

const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH });
try {
  for (const touch of [true, false]) {
    const page = await browser.newPage({
      hasTouch: touch, isMobile: touch, serviceWorkers: "block",
      viewport: touch ? { width: 320, height: 568 } : { width: 1440, height: 900 },
    });
    const errors = [];
    let delay = false;
    page.on("pageerror", e => errors.push(e.message));
    await page.routeWebSocket("**/*", ws => ws.send(JSON.stringify({ type: "connected", session_id: "local" })));
    await page.route("**/*", async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (request.method() !== "GET" || url.origin !== origin) {
        errors.push(request.url());
        return route.abort();
      }
      if (url.pathname.startsWith("/api/")) {
        if (delay && url.pathname === "/api/gardens") await new Promise(done => setTimeout(done, 500));
        return route.fulfill({ json: api[url.pathname] ?? { items: [] } });
      }
      const file = request.resourceType() === "document" ? "index.html" : url.pathname;
      return route.fulfill({ path: join(dist, file) });
    });
    if (touch) await page.addInitScript(() => {
      // Reading an old value still works when writing new choices fails.
      Storage.prototype.setItem = () => { throw new DOMException("Full", "QuotaExceededError"); };
    });
    const activate = async loc => {
      await loc.evaluate(el => el.scrollIntoView({ block: "center" }));
      if (touch) return loc.tap();
      await loc.focus();
      await page.keyboard.press("Enter");
    };
    await page.goto(origin + "/nodes");
    const panel = page.locator("details.garden-management");
    await page.locator("[data-empty-hub]").waitFor();
    await page.evaluate(() => document.fonts.ready);
    const link = panel.locator('a[href="' + detail + '"]');
    assert.equal(await panel.evaluate(el => el.open), false);
    await activate(panel.locator("summary"));

    // A fresh history entry on the same route also remounts the editor.
    const input = panel.getByRole("textbox");
    await input.fill("Unsaved");
    let blocked = false;
    page.once("dialog", dialog => { blocked = true; return dialog.dismiss(); });
    await activate(page.locator('.ngds-dock a[href="/nodes"]'));
    assert(blocked);
    assert.equal(await input.inputValue(), "Unsaved");
    await input.fill("");
    await link.evaluate(el => el.scrollIntoView({ block: "center" }));
    const top = await link.evaluate(el => el.getBoundingClientRect().top);
    await activate(link);
    await page.waitForURL(origin + detail);
    if (!touch) {
      delay = true;
      await page.reload(); // Cold React Query cache on Back.
    }
    await page.goBack();
    await page.waitForFunction(path => document.activeElement?.pathname === path, detail);
    await page.locator("[data-empty-hub]").waitFor();
    await page.waitForFunction(() => !document.querySelector('main [aria-busy="true"]'));
    const result = await link.evaluate(el => {
      const r = el.getBoundingClientRect();
      return {
        open: el.closest("details").open, focused: el === document.activeElement, top: r.top,
        reachable: el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)),
      };
    });
    assert(result.open && result.focused && result.reachable);
    assert(Math.abs(top - result.top) < 2, JSON.stringify({touch, top, result}));
    await activate(page.locator('.ngds-dock a[href="/nodes"]'));
    await page.waitForFunction(() => !document.querySelector("details.garden-management").open);
    assert.deepEqual(errors, []);
    await page.close();
  }
  console.log("Workshop Garden return passed with touch, keyboard, quota and delayed reads.");
} finally {
  await browser.close();
}
