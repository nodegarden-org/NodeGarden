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
    for (const check of [spatialJourney, journalLayout, hardwareLayout, settingsLayout, onboardingLayout, nodeArt, moveDialog, criticalLink, customRanges]) {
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

// Explore uses the same shell and detail components with a stable set of objects.
async function spatialJourney(page) {
  for (const [width, height] of [[1440, 900], [390, 844]]) {
    await resize(page, width, height);
    await page.goto("/explore#/?garden=terrace");
    const panel = page.locator(".ngds-spatial");
    async function checkPanel(mode) {
      await panel.waitFor();
      assert.equal(await panel.getAttribute("data-mode"), mode);
      const surface = await panel.evaluate(el => {
        const style = getComputedStyle(el);
        return {
          fill: style.backgroundColor, radius: style.borderTopLeftRadius,
          width: el.clientWidth, overflow: document.documentElement.scrollWidth - innerWidth,
        };
      });
      const dark = await page.evaluate(() => matchMedia("(prefers-color-scheme: dark)").matches);
      assert.equal(surface.fill, dark ? "rgb(28, 36, 46)" : "rgb(255, 255, 255)");
      assert.equal(surface.radius, width < 850 ? "22px" : "28px");
      if (width === 1440) assert.equal(surface.width, mode === "welcome" ? 1100 : 1260);
      assert.equal(surface.overflow, 0);
    }
    const garden = panel.locator('.ngds-anchor__name a[href="#/gardens/terrace"]');
    await garden.waitFor();
    await page.evaluate(() => document.fonts.ready);
    await checkPanel("welcome");
    await garden.click();
    const node = panel.locator('.ngds-object-card a[href="#/nodes/climate-node"]');
    await node.waitFor();
    await checkPanel("detail");
    await node.click();
    await panel.locator(".detail-node-anchor").waitFor();
    await checkPanel("detail");
    assert.equal(await panel.locator(".ngds-mc").count(), 2);
    const tabs = panel.getByRole("tab");
    assert.equal(await tabs.count(), 3);
    assert(await tabs.evaluateAll(items => items.every(el => el.offsetHeight >= 44 && el.scrollWidth <= el.clientWidth)));
    await panel.getByRole("tab", { name: "Measurements" }).click();
    await panel.locator(".nd-readings-ranges").waitFor();
  }
}

// The read-only journal shares the calendar, filters and entry disclosure
// with the Hub. Its example day has both manual entries and alerts.
async function journalLayout(page) {
  await page.goto("/explore#/journal");
  const journal = page.locator(".jn-journal");
  const days = journal.locator(".jn-grid button");
  await days.first().waitFor();
  await page.evaluate(() => document.fonts.ready);
  for (const [width, height] of [[1440, 900], [850, 720], [849, 720], [390, 844], [320, 568]]) {
    await resize(page, width, height);
    const calendar = await journal.locator(".jn-calendar").boundingBox();
    const day = await journal.locator(".jn-day").boundingBox();
    if (width >= 850) assert(Math.abs(calendar.y - day.y) < 1 && day.x >= calendar.x + calendar.width);
    else assert(day.y >= calendar.y + calendar.height);
    assert.equal(await days.count(), 42);
    assert(await days.evaluateAll(buttons => buttons.every(button => {
      const box = button.getBoundingClientRect();
      return box.width >= 44 && box.height >= 44 && button.scrollWidth <= button.clientWidth;
    })), "keep all seven days usable at " + width);
    assert(await journal.evaluate(el => el.scrollWidth <= el.clientWidth && document.documentElement.scrollWidth === innerWidth));
  }
  const selected = journal.locator(".jn-grid [aria-pressed=true]");
  await selected.focus();
  await page.keyboard.press("ArrowRight");
  await journal.locator(".jn-grid [aria-pressed=true]:not([aria-current]):focus").waitFor();
  await journal.getByRole("button", { name: "Example day" }).tap();
  await journal.getByRole("button", { name: "Manual", exact: true }).tap();
  await journal.locator(".jn-day summary").first().tap();
  await journal.locator(".jn-day details[open] .jn-evidence").waitFor();
}

// Use the route links in both directions. Stay on read-only surfaces.
async function hardwareLayout(page) {
  await page.goto("/nodes");
  const panel = page.locator(".hw-workshop");
  const views = panel.getByRole("navigation", { name: "Hardware views" });
  await panel.locator(".ngds-hwcard").first().waitFor();
  await page.evaluate(() => document.fonts.ready);
  for (const [width, height] of [[1440, 900], [850, 720], [849, 720], [390, 844], [320, 568]]) {
    await resize(page, width, height);
    for (const name of ["Firmware", "Nodes"]) {
      await views.getByRole("link", { name, exact: true }).tap();
      await panel.locator(name === "Nodes" ? ".ngds-hwcard" : ".hw-fwsel").first().waitFor();
      assert.equal(await views.getByRole("link", { name }).getAttribute("aria-current"), "page");
      assert(await views.getByRole("link").evaluateAll(links => links.length === 2 && links.every(link => {
        const box = link.getBoundingClientRect();
        const text = document.createRange();
        text.selectNodeContents(link);
        return box.width >= 44 && box.height >= 44 && text.getClientRects().length === 1;
      })), "keep hardware route links on one line at " + width);
      assert(await panel.evaluate(el => el.scrollWidth <= el.clientWidth && document.documentElement.scrollWidth <= innerWidth));
    }
  }
  await panel.getByRole("button", { name: "Filter and arrange" }).tap();
  const filters = panel.locator(".hw-filters");
  await filters.waitFor();
  assert(await filters.evaluate(el => el.scrollWidth <= el.clientWidth));
}

// Appearance is local to this isolated browser context. Exercise the
// category breakpoint without writing any settings to the Hub.
async function settingsLayout(page) {
  await page.goto("/settings");
  const settings = page.locator(".living-settings");
  const categories = settings.getByRole("navigation", { name: "Settings categories" });
  const choices = settings.locator(".st-themes");
  await categories.waitFor();
  await page.evaluate(() => document.fonts.ready);
  for (const [width, height] of [[1440, 900], [928, 720], [927, 720], [390, 844], [320, 568]]) {
    await resize(page, width, height);
    const links = await categories.getByRole("link").evaluateAll(items => items.map(item => {
      const { x, y, width, height } = item.getBoundingClientRect();
      return { x, y, width, height };
    }));
    assert.equal(links.length, 6);
    assert(links.every(link => link.width >= 44 && link.height >= 44));
    if (width >= 928) assert(links[0].y === links[1].y && links[1].x >= links[0].x + links[0].width);
    if (width <= 390) assert(links[1].y >= links[0].y + links[0].height);
    await categories.getByRole("link", { name: /Appearance/ }).tap();
    await choices.waitFor();
    assert.equal(await categories.isVisible(), width >= 928);
    assert(await choices.getByRole("button").evaluateAll(items => items.length === 3 && items.every(item =>
      item.clientHeight >= 44 && item.scrollWidth <= item.clientWidth)));
    assert.equal(await choices.locator('[aria-pressed="true"]').count(), 1);
    assert(await settings.evaluate(el => el.scrollWidth <= el.clientWidth && document.documentElement.scrollWidth <= innerWidth));
    await settings.getByRole("link", { name: "Settings", exact: true }).tap();
    await settings.locator(".st-category").first().waitFor();
  }
}

// Expanding requirements is independent of choosing a setup path.
// Network discovery is read-only and always offered, even without Web Serial.
async function onboardingLayout(page) {
  await page.goto("/onboarding");
  const entry = page.locator(".fe-hwentry");
  const network = entry.locator('[data-path="running"]');
  const details = network.locator("summary");
  await entry.locator("img").evaluate(img => img.decode());
  assert.match(await entry.locator("img").getAttribute("src"), /board\.default\.webp$/);
  await page.evaluate(() => document.fonts.ready);
  for (const [width, height] of [[1440, 900], [1024, 720], [1023, 720], [390, 844], [320, 568]]) {
    await resize(page, width, height);
    const cards = await entry.locator(".fe-conn").evaluateAll(nodes => nodes.map(node => {
      const { x, y } = node.getBoundingClientRect();
      return { x, y, fits: node.scrollWidth <= node.clientWidth };
    }));
    assert.equal(cards.length, 3);
    assert(cards.every(card => card.fits));
    assert.equal(new Set(cards.map(card => card.y)).size, width >= 1024 ? 1 : 3);
    assert.equal(new Set(cards.map(card => card.x)).size, width >= 1024 ? 3 : 1);
    await details.focus();
    await page.keyboard.press("Enter");
    await network.locator("details[open]").waitFor();
    assert.equal(new URL(page.url()).pathname, "/onboarding");
    assert(await entry.evaluate(el => el.scrollWidth <= el.clientWidth && document.documentElement.scrollWidth <= innerWidth));
    await page.keyboard.press("Enter");
    await network.locator("details:not([open])").waitFor();
  }
  await network.getByRole("button").click();
  const steps = page.getByRole("navigation", { name: "Setup steps" });
  await steps.locator(".ngds-steps__compact").waitFor();
  assert.equal(new URL(page.url()).searchParams.get("path"), "running");
  await resize(page, 1440, 900);
  await steps.locator('[aria-current="step"]').waitFor();
  assert.equal(await steps.locator(".ngds-steps__compact").isVisible(), false);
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

// Never submit the move. Scroll each target independently, including
// the header after visiting the footer in a short landscape viewport.
async function moveDialog(page) {
  await page.goto("/nodes/n1");
  await page.locator(".nha-menu-trigger").tap();
  await page.getByRole("menuitem", { name: "Move", exact: true }).tap();
  const dialog = page.locator(".nha-dialog");
  await dialog.waitFor();
  await page.evaluate(() => document.fonts.ready);
  // Exercise native select sizing without changing the garden or its ID.
  await dialog.locator("select option").first().evaluate(el => {
    el.text = "Conservatory and greenhouse on the south-facing terrace beside the kitchen";
  });
  for (const [width, height] of [[320, 568], [568, 320], [740, 360], [850, 480], [1440, 900]]) {
    await resize(page, width, height);
    const hidden = await dialog.evaluate(el => {
      const missed = [];
      if (el.scrollWidth > el.clientWidth) missed.push("horizontal overflow");
      for (const control of el.querySelectorAll("select, .nha-dialog-foot button, .nha-icon-button")) {
        control.scrollIntoView({ block: "center", behavior: "instant" });
        const r = control.getBoundingClientRect();
        if (!control.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2))) {
          missed.push(control.getAttribute("aria-label") || control.innerText);
        }
      }
      return missed;
    });
    assert.deepEqual(hidden, [], "Move dialog at " + width + " × " + height);
  }
  await dialog.getByRole("button", { name: "Cancel" }).tap();
  await dialog.waitFor({ state: "hidden" });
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
    const room = await column.evaluate(el => {
      const bounds = el.getBoundingClientRect();
      const anchor = el.querySelector(".ngds-anchor").getBoundingClientRect();
      return {
        excess: el.scrollHeight - el.clientHeight, overflow: getComputedStyle(el).overflowY,
        // A restored focus on the evidence link may already have scrolled the column.
        above: anchor.top - bounds.top + el.scrollTop, below: bounds.bottom - anchor.bottom,
      };
    });
    if (width >= 1280) assert.equal(room.excess, 0, "fit the garden and its link without scrolling");
    if (room.excess > 0) {
      assert.equal(room.overflow, "auto");
      assert(room.above >= 0, "keep the start of a long description reachable");
    } else {
      assert(Math.abs(room.above - room.below) < 1, "centre the garden and its link when they fit");
    }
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
