// After npm run build, run with Playwright (PW_MODULE) and optional CHROMIUM_PATH.
// Every request stays in this browser harness, including the WebSocket.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { join, resolve } from "node:path";

const { chromium } = await import(process.env.PW_MODULE || "playwright");
const dist = resolve(process.env.DIST || "dist");
const origin = "http://127.0.0.1:4193";
const gardens = Array.from({ length: 15 }, (_, i) => ({
  garden_id: "g-" + i, name: "Terrace", systems: [], node_count: 0,
  unassigned_node_count: 0, display_order: i,
}));
const detail = "/gardens/g-8";
// Select a ready node locally. The harness rejects all requests that could
// actually start an update. Use the same legacy fixture as test-ota-product.
const ota = JSON.parse(await readFile(new URL("../src/api/__fixtures__/ota-status-enabled.json", import.meta.url), "utf8"));
ota.library = {
  entries: [{ ...ota.current_firmware, verdict: ota.current_firmware_ota_v1, current: true }],
  listable: true, selected_sha256: ota.current_firmware.sha256,
  ready_node_ids: ["3c71bf"], current_node_ids: ota.nodes.filter(n => n.is_current).map(n => n.node_id),
  blocked_reason: null, config_unconfirmed_node_ids: [],
};
const api = {
  "/api/ota": ota,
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

    await page.goto(origin + "/firmware");
    await page.locator('[data-return-id="firmware-select:3c71bf"]').click();
    await page.locator(".hw-fwbar").waitFor();
    await page.evaluate(() => document.fonts.ready);
    for (const [width, height] of touch ? [[320, 568], [390, 844], [740, 360]] : [[850, 480], [1440, 900]]) {
      await page.setViewportSize({ width, height });
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.locator("main").focus();
      const visited = new Set();
      for (let i = 0; i < 50; i++) {
        await page.keyboard.press("Tab");
        const target = await page.evaluate(async () => {
          await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
          const el = document.activeElement;
          if (!el?.closest("main")) return null;
          const r = el.getBoundingClientRect();
          const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
          return {
            id: el.getAttribute("data-return-id"), label: el.ariaLabel || el.innerText,
            clear: el.contains(hit) || hit?.closest("label")?.control === el,
            covering: hit?.className,
          };
        });
        if (!target) break;
        assert(target.clear, JSON.stringify({ width, height, target }));
        visited.add(target.id);
        if (target.id === "firmware-review") break;
      }
      assert(visited.has("firmware-usb") && visited.has("firmware-review"), "Missing firmware actions at " + width);
    }
    assert.deepEqual(errors, []);
    await page.close();
  }
  console.log("Workshop Garden return and firmware keyboard clearance passed.");
} finally {
  await browser.close();
}
