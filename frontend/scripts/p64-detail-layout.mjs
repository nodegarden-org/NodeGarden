/**
 * Run against the isolated P6.4 preview fixture (g1, n1, n_cam).
 * PLAYWRIGHT_MODULE=/path/to/playwright/index.mjs CHROMIUM=/path/to/chromium \
 *   node scripts/p64-detail-layout.mjs http://127.0.0.1:14841
 * Like the P5 browser journeys this uses a separately installed browser.
 */
import assert from "node:assert/strict";

const baseURL = new URL(process.argv[2]);
assert.equal(baseURL.hostname, "127.0.0.1", "Use the local fixture only");
const { chromium } = await import(process.env.PLAYWRIGHT_MODULE ?? "playwright");
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
try {
  for (const colorScheme of ["light", "dark"]) {
    for (const check of [nodeArt, criticalLink, customRanges]) {
      const page = await browser.newPage({
        baseURL: baseURL.origin, viewport: { width: 1440, height: 900 }, colorScheme,
        reducedMotion: "reduce", hasTouch: true, locale: "en-GB", timezoneId: "UTC",
      });
      page.setDefaultTimeout(6000);
      await check(page);
      await page.close();
      console.log(colorScheme, check.name, "passed");
    }
  }
} finally {
  await browser.close();
}

// The reduced-motion fallback still runs 1 ms CSS transitions. Wait for
// the actual viewport and the end of those transitions before measuring.
async function resize(page, width, height) {
  await page.setViewportSize({ width, height });
  await page.waitForFunction(([w, h]) => innerWidth === w && innerHeight === h
    && !document.getAnimations().some(a => a instanceof CSSTransition), [width, height]);
}

async function nodeArt(page) {
  for (const node of ["n1", "n_cam"]) {
    await page.goto("/nodes/" + node);
    const art = page.locator(".ngds-anchor__art");
    await art.locator("img").evaluate(img => img.decode());
    await page.evaluate(() => document.fonts.ready);
    let previous;
    for (const width of [390, 768, 849, 850, 851, 880, 900, 908, 909, 920, 1024, 1440]) {
      await resize(page, width, 900);
      const box = await art.boundingBox();
      if (width < 850) {
        assert.deepEqual([box.width, box.height], [104, 96]);
        continue;
      }
      const column = await page.locator(".ngds-spatial__anchor").boundingBox();
      assert(box.width >= Math.min(column.width, 300) - 1, node + " undersized at " + width);
      assert(Math.abs(box.height - box.width * 8 / 9) < 1);
      if (width === 909) assert(Math.abs(previous - box.width) < 1, "908 to 909 must be continuous");
      previous = box.width;
      assert.equal(await art.locator("img").evaluate(img => getComputedStyle(img).objectFit), "contain");
    }
  }
}

async function criticalLink(page) {
  await page.route("**/api/gardens/g1", async route => {
    const data = await (await route.fetch()).json();
    data.name = "South terrace · Tomatoes, peppers and herbs";
    data.description = "Tomatoes, peppers and herbs on the south-facing terrace. Reservoir and drip irrigation for the raised beds.";
    await route.fulfill({ json: data });
  });
  for (const [width, height] of [[1440, 900], [1280, 720], [1093, 614], [960, 540]]) {
    await resize(page, width, height);
    await page.goto("/gardens/g1");
    const column = page.locator(".ngds-spatial__anchor");
    const link = column.locator("a.detail-link");
    await link.waitFor();
    await page.locator(".ng-illustration-edit img").first().evaluate(img => img.decode());
    await page.evaluate(() => document.fonts.ready);
    const room = await column.evaluate(el => ({
      excess: el.scrollHeight - el.clientHeight, overflow: getComputedStyle(el).overflowY,
      offset: el.querySelector(".ngds-anchor").getBoundingClientRect().top - el.getBoundingClientRect().top,
    }));
    if (width >= 1280) assert.equal(room.excess, 0, "shrink the offset before scrolling");
    if (width === 1440) assert(Math.abs(room.offset - 146) < 1, "keep regular hero position");
    if (room.excess > 0) assert.equal(room.overflow, "auto");
    assert(await page.evaluate(() => document.documentElement.scrollWidth === innerWidth));
    await column.locator(".ng-illustration-edit").focus();
    await page.keyboard.press("Tab");
    assert(await link.evaluate(el => document.activeElement === el));
    const box = await column.boundingBox();
    for (const target of [column.locator(".ngds-assessment"), link]) {
      const bounds = await target.boundingBox();
      assert(bounds.y >= box.y && bounds.y + bounds.height <= box.y + box.height, "fully visible at " + width);
    }
    await page.keyboard.press("Enter");
    await page.waitForURL("**/nodes/n1/readings?focus=gap*");
    if (room.excess > 0) {
      await page.locator(".ngds-anchor__name").waitFor();
      await page.goBack();
      await column.locator("a.detail-link:focus").waitFor();
      const back = await link.boundingBox();
      assert(back.y >= box.y && back.y + back.height <= box.y + box.height, "Back restores a visible focus");
    }
  }
}

async function customRanges(page) {
  for (const path of [
    "/nodes/n1/readings?focus=ec&compare=ph",
    "/gardens/g1?tab=readings&focus=n1%3Aph&compare=n2%3Aph",
    "/gardens/g1/systems/s1?tab=readings&focus=n1%3Aph&compare=n1%3Aec",
  ]) {
    await page.goto(path + "&range=24h");
    const custom = page.getByRole("button", { name: "Choose a custom time range" });
    await page.locator("[data-y-axes]").waitFor();
    await page.evaluate(() => document.fonts.ready);
    for (const [width, height] of [[1440, 900], [320, 568]]) {
      await resize(page, width, height);
      const intact = await custom.evaluate(button => {
        const text = new Range();
        text.selectNodeContents(button.lastChild);
        const group = button.parentElement;
        return text.getClientRects().length === 1 && button.querySelector("svg").getBoundingClientRect().width === 15
          && group.scrollWidth === group.clientWidth && document.documentElement.scrollWidth === innerWidth
          && [...group.children].every(el => el.offsetWidth >= 44 && el.offsetHeight >= 44);
      });
      assert(intact, path + " at " + width);
    }
    const previous = new URL(page.url()).searchParams;
    for (const button of [custom, page.getByRole("button", { name: "Apply window" })]) {
      await button.evaluate(el => el.scrollIntoView({ block: "center", behavior: "instant" }));
      await button.tap();
    }
    await page.waitForURL(url => url.searchParams.get("range") === "custom");
    const selected = page.url();
    const query = new URL(selected).searchParams;
    assert(Date.parse(query.get("start")) < Date.parse(query.get("end")));
    for (const key of ["focus", "compare"]) assert.equal(query.get(key), previous.get(key));
    await page.reload();
    await page.locator("[data-y-axes]").waitFor();
    assert.equal(page.url(), selected);
    assert.equal(await custom.getAttribute("aria-pressed"), "true");
  }
}
