/**
 * P1 browser evidence for the Design System v2 reference gallery.
 *
 * NOT a CI test (CI has no browser): a reproducible capture the owner or a
 * reviewer runs against the real React gallery. It needs a Playwright
 * install and a Chromium; neither is a project dependency.
 *
 *   npm run reference:build && npm run reference:preview      # serves :4174
 *   PLAYWRIGHT_MODULE=/abs/path/node_modules/playwright/index.mjs \
 *   CHROMIUM=/abs/path/to/chromium \
 *   node scripts/ds-v2-reference-evidence.mjs http://localhost:4174/ <out-dir> [curated|full]
 *
 * DS_EVIDENCE_DPR sets the screenshot device scale factor (default 1, the
 * size committed under docs/evidence/frontend/alpha-p1/; 2 for viewing).
 *
 * Per view it records: horizontal overflow (document, board and cards),
 * page errors, a rendered-text contrast scan, touch-target sizes, and
 * then keyboard/focus and reduced-motion journeys. Screenshots: the
 * curated set (default) or every matrix view (full).
 *
 * Scope of the claim: Chromium, fixture data, synthetic interaction. Not a
 * WCAG audit, not assistive-technology testing, not a device or Pi test.
 */
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";

const [baseUrl = "http://localhost:4174/", outDir = "ds-v2-evidence", set = "curated"] = process.argv.slice(2);
const { chromium } = await import(process.env.PLAYWRIGHT_MODULE ?? "playwright");
await mkdir(outDir, { recursive: true });

const DPR = Number(process.env.DS_EVIDENCE_DPR ?? 1);
const VIEWPORTS = { 1440: { width: 1440, height: 900 }, 390: { width: 390, height: 844 }, 320: { width: 320, height: 780 } };
const SECTIONS = ["foundations", "primitives", "instruments", "objects", "states"];
const SCENARIOS = ["normal", "attention", "critical", "unassessed", "waiting", "overdue", "hub_unavailable", "calibration"];

const CURATED = new Set([
  "instruments-attention-terrace-1440-light", "instruments-attention-terrace-1440-dark",
  "instruments-attention-terrace-390-light", "instruments-attention-terrace-390-dark",
  "instruments-attention-terrace-320-light",
  "instruments-waiting-terrace-390-light", "instruments-hub_unavailable-terrace-390-dark",
  "instruments-calibration-terrace-390-light", "instruments-critical-backyard-1440-light",
  "instruments-overdue-terrace-390-light", "instruments-overdue-backyard-1440-dark",
  "primitives-attention-terrace-1440-light", "primitives-attention-terrace-390-dark",
  "objects-attention-terrace-1440-light", "objects-attention-terrace-390-dark",
  "states-attention-terrace-320-dark", "foundations-attention-terrace-1440-dark",
]);

const views = [];
for (const section of SECTIONS) for (const vp of Object.keys(VIEWPORTS)) for (const theme of ["light", "dark"]) {
  views.push({ section, scenario: "attention", garden: "terrace", vp, theme });
}
for (const scenario of SCENARIOS) for (const garden of ["terrace", "backyard"]) for (const vp of ["1440", "390"]) for (const theme of ["light", "dark"]) {
  if (scenario === "attention" && garden === "terrace") continue;
  views.push({ section: "instruments", scenario, garden, vp, theme });
}

const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined });
const results = { baseUrl, set, deviceScaleFactor: DPR, chromium: browser.version(), generatedAt: new Date().toISOString(), views: [], journeys: {} };

/* ---------- In-page probes ---------- */
const PROBE = () => {
  const parse = (c) => {
    const m = c.match(/[\d.]+/g)?.map(Number) ?? [0, 0, 0, 0];
    if (c.startsWith("color(")) return [m[0] * 255, m[1] * 255, m[2] * 255, m[3] ?? 1];
    return [m[0], m[1], m[2], m[3] ?? 1];
  };
  const over = (top, bottom) => top.slice(0, 3).map((v, i) => v * top[3] + bottom[i] * (1 - top[3])).concat(1);
  const lum = (c) => c.slice(0, 3).map((v) => v / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
    .reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)]; return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  function background(el) {
    const layers = [];
    for (let n = el; n; n = n.parentElement) {
      const bg = parse(getComputedStyle(n).backgroundColor);
      if (bg[3] > 0) { layers.push(bg); if (bg[3] >= 1) break; }
    }
    return layers.reverse().reduce((acc, layer) => over(layer, acc), [255, 255, 255, 1]);
  }
  const visible = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.opacity !== "0"; };

  const contrast = [];
  const walker = document.createTreeWalker(document.querySelector("[data-ngds]"), NodeFilter.SHOW_TEXT);
  const seen = new Set();
  for (let t = walker.nextNode(); t; t = walker.nextNode()) {
    const el = t.parentElement;
    if (!t.textContent.trim() || seen.has(el) || el.closest("svg, [aria-hidden='true'], .ngds-sr-only, option") || !visible(el)) continue;
    seen.add(el);
    const s = getComputedStyle(el);
    if (el.closest(":disabled, [aria-disabled='true']:not([aria-busy='true'])")) continue;
    const fg = parse(s.color);
    const bg = background(el);
    const size = parseFloat(s.fontSize);
    const large = size >= 24 || (size >= 18.66 && Number(s.fontWeight) >= 700);
    const r = ratio(over(fg, bg), bg);
    contrast.push({ text: t.textContent.trim().slice(0, 40), ratio: Math.round(r * 100) / 100, need: large ? 3 : 4.5 });
  }
  const failures = contrast.filter((c) => c.ratio < c.need);
  const min = contrast.reduce((m, c) => (c.ratio / c.need < m.ratio / m.need ? c : m), { ratio: 99, need: 1 });

  const targets = [];
  for (const el of document.querySelectorAll("[data-ngds] :is(button, a[href], select, input:not([type=checkbox]):not([type=radio]), textarea, summary, [role=tab])")) {
    if (!visible(el) || el.matches(".ngds-object-card__link")) continue; // stretched over its card
    const r = el.getBoundingClientRect();
    if (r.width < 43.5 || r.height < 43.5) targets.push({ el: el.outerHTML.slice(0, 70), w: Math.round(r.width), h: Math.round(r.height) });
  }
  for (const input of document.querySelectorAll("[data-ngds] input[type=checkbox], [data-ngds] input[type=radio]")) {
    const label = input.closest("label");
    const r = (label ?? input).getBoundingClientRect();
    if (r.height < 43.5) targets.push({ el: "choice label", w: Math.round(r.width), h: Math.round(r.height) });
  }
  const objectCards = [...document.querySelectorAll(".ngds-object-card")].filter((c) => c.getBoundingClientRect().height < 44).length;

  const doc = document.documentElement;
  const clipped = [...document.querySelectorAll(".ngds-board, .ngds-mc, .ngds-panel, .ngds-object-card")]
    .filter((e) => e.scrollWidth > e.clientWidth + 1).map((e) => e.className.slice(0, 40));
  return {
    overflowX: doc.scrollWidth - doc.clientWidth,
    clipped,
    contrast: { checked: contrast.length, failures, min },
    smallTargets: targets,
    objectCardsUnder44: objectCards,
  };
};

async function open(view, extra = {}) {
  const page = await browser.newPage({ viewport: VIEWPORTS[view.vp], deviceScaleFactor: extra.dpr ?? 1, reducedMotion: extra.reducedMotion ?? "no-preference" });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  const q = new URLSearchParams({ section: view.section, scenario: view.scenario, garden: view.garden, theme: view.theme, ...(extra.params ?? {}) });
  await page.goto(`${baseUrl}?${q}`);
  await page.waitForSelector("[data-ngds]");
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(250);
  return { page, errors };
}

/* ---------- Matrix ---------- */
for (const view of views) {
  const name = `${view.section}-${view.scenario}-${view.garden}-${view.vp}-${view.theme}`;
  const shoot = set === "full" || CURATED.has(name);
  const { page, errors } = await open(view, { dpr: shoot ? DPR : 1 });
  const probe = await page.evaluate(PROBE);
  if (shoot) await page.screenshot({ path: path.join(outDir, `${name}.png`), fullPage: true });
  results.views.push({ name, ...view, screenshot: shoot ? `${name}.png` : null, errors, ...probe });
  await page.close();
}

/* ---------- Keyboard, focus and dialog journeys ---------- */
const focusInfo = (page) => page.evaluate(() => {
  const a = document.activeElement;
  const s = getComputedStyle(a);
  const card = a.closest(".ngds-mc, .ngds-object-card");
  const cs = card ? getComputedStyle(card) : null;
  return {
    tag: a.tagName, text: a.textContent.trim().slice(0, 40), label: a.getAttribute("aria-label"),
    expandId: a.dataset.expandId ?? null, outline: `${s.outlineStyle} ${s.outlineWidth}`,
    cardOutline: cs ? `${cs.outlineStyle} ${cs.outlineWidth}` : null,
  };
});

{
  const { page } = await open({ section: "instruments", scenario: "attention", garden: "terrace", vp: "1440", theme: "light" }, { dpr: DPR });
  let first;
  for (let i = 0; i < 40; i += 1) {
    await page.keyboard.press("Tab");
    first = await focusInfo(page);
    if (first.expandId) break;
  }
  await page.locator(`[data-expand-id="${first.expandId}"]`).evaluate((b) => b.closest(".ngds-mc").scrollIntoView({ block: "center" }));
  await page.locator(".ngds-board").screenshot({ path: path.join(outDir, "keyboard-card-focus-1440-light.png") });
  await page.keyboard.press("Enter");
  await page.waitForTimeout(300);
  const opened = await focusInfo(page);
  const panel = await page.locator(".ngds-focus").count();
  await page.locator(".ngds-focus").screenshot({ path: path.join(outDir, "keyboard-expanded-1440-light.png") });
  await page.keyboard.press("Escape");
  await page.waitForTimeout(100);
  const closed = await focusInfo(page);
  results.journeys.instrumentFocus = {
    firstFocus: first, cardFocusVisible: first.cardOutline?.startsWith("solid"),
    openedFocus: opened, panelOpened: panel === 1, focusOnClose: opened.text === "Close",
    afterEscape: closed, focusReturned: closed.expandId === first.expandId,
    panelClosed: (await page.locator(".ngds-focus").count()) === 0,
  };
  await page.close();
}
{
  const { page } = await open({ section: "primitives", scenario: "attention", garden: "terrace", vp: "390", theme: "light" }, { dpr: DPR });
  const tab = page.getByRole("tab", { name: "Overview" });
  await tab.focus();
  await page.keyboard.press("ArrowRight");
  const tabs = { focused: (await focusInfo(page)).text, selected: await page.getByRole("tab", { name: "Measurements" }).getAttribute("aria-selected") };
  await page.keyboard.press("End");
  tabs.end = (await focusInfo(page)).text;

  const help = page.getByRole("button", { name: "Help: EC" });
  await help.focus();
  await page.keyboard.press("Enter");
  const helpOpen = await help.getAttribute("aria-expanded");
  await page.keyboard.press("Escape");
  const helpClosed = await help.getAttribute("aria-expanded");
  const helpFocus = (await focusInfo(page)).label;

  const opener = page.getByRole("button", { name: "Shorten retention to 30 days" });
  await opener.focus();
  const openerFocus = await focusInfo(page);
  await page.keyboard.press("Enter");
  await page.waitForSelector("[role=dialog]");
  const initial = await focusInfo(page);
  await page.screenshot({ path: path.join(outDir, "keyboard-dialog-390-light.png") });
  let trapped = true;
  for (let i = 0; i < 8; i += 1) {
    await page.keyboard.press("Tab");
    trapped &&= await page.evaluate(() => !!document.activeElement.closest("[role=dialog]"));
  }
  await page.keyboard.press("Escape");
  await page.waitForTimeout(100);
  const afterDialog = await focusInfo(page);
  results.journeys.primitives = {
    tabs, tabsArrowKeys: tabs.focused === "Measurements" && tabs.selected === "true" && tabs.end === "Configuration",
    contextHelp: { opened: helpOpen === "true", closedByEscape: helpClosed === "false", focusKept: helpFocus === "Help: EC" },
    dialog: {
      openerFocusVisible: openerFocus.outline.startsWith("solid"), initialFocus: initial,
      initialFocusSafe: !/Keep 30 days/.test(initial.text), focusTrapped: trapped,
      closedByEscape: (await page.locator("[role=dialog]").count()) === 0,
      focusReturned: afterDialog.text === "Shorten retention to 30 days",
    },
  };
  await page.close();
}

/* ---------- Reduced motion ---------- */
async function motion(extra) {
  const { page } = await open({ section: "instruments", scenario: "attention", garden: "terrace", vp: "1440", theme: "light" }, extra);
  await page.locator("[data-expand-id]").first().click();
  await page.waitForSelector(".ngds-focus");
  const result = await page.evaluate(() => ({
    motionBase: getComputedStyle(document.querySelector("[data-ngds]")).getPropertyValue("--motion-base").trim(),
    panelAnimation: getComputedStyle(document.querySelector(".ngds-focus")).animationDuration,
  }));
  await page.close();
  const primitives = await open({ section: "primitives", scenario: "attention", garden: "terrace", vp: "1440", theme: "light" }, extra);
  result.spinnerAnimation = await primitives.page.evaluate(() => getComputedStyle(document.querySelector(".ngds-spinner")).animationName);
  await primitives.page.close();
  return result;
}
results.journeys.motion = {
  normal: await motion({}),
  osReduced: await motion({ reducedMotion: "reduce" }),
  galleryForced: await motion({ params: { motion: "reduce" } }),
};

await browser.close();

/* ---------- Summary ---------- */
const m = results.journeys.motion;
const summary = {
  views: results.views.length,
  screenshots: results.views.filter((v) => v.screenshot).length + 3,
  documentOverflow: results.views.filter((v) => v.overflowX > 0).map((v) => v.name),
  clippedContainers: results.views.filter((v) => v.clipped.length).map((v) => `${v.name}: ${v.clipped.join(", ")}`),
  pageErrors: results.views.filter((v) => v.errors.length).map((v) => `${v.name}: ${v.errors[0]}`),
  contrastTextChecked: results.views.reduce((n, v) => n + v.contrast.checked, 0),
  contrastFailures: results.views.flatMap((v) => v.contrast.failures.map((f) => `${v.name}: "${f.text}" ${f.ratio}:1 < ${f.need}:1`)),
  lowestContrast: results.views.map((v) => ({ view: v.name, ...v.contrast.min })).sort((a, b) => a.ratio / a.need - b.ratio / b.need)[0],
  smallTargets: [...new Set(results.views.flatMap((v) => v.smallTargets.map((t) => `${t.el} ${t.w}×${t.h}`)))],
  keyboard: {
    instrumentFocusVisible: results.journeys.instrumentFocus.cardFocusVisible,
    expandedOpensWithFocusOnClose: results.journeys.instrumentFocus.panelOpened && results.journeys.instrumentFocus.focusOnClose,
    escapeReturnsFocus: results.journeys.instrumentFocus.focusReturned && results.journeys.instrumentFocus.panelClosed,
    tabsArrowKeys: results.journeys.primitives.tabsArrowKeys,
    contextHelp: Object.values(results.journeys.primitives.contextHelp).every(Boolean),
    dialog: Object.entries(results.journeys.primitives.dialog).filter(([k]) => k !== "initialFocus").every(([, v]) => v === true),
  },
  reducedMotion: {
    normalBase: m.normal.motionBase, osReducedBase: m.osReduced.motionBase, forcedBase: m.galleryForced.motionBase,
    noTravelWhenReduced: m.osReduced.panelAnimation === "0s" && m.galleryForced.panelAnimation === "0s",
    spinnerStaticWhenReduced: m.osReduced.spinnerAnimation === "none" && m.galleryForced.spinnerAnimation === "none",
  },
};
results.summary = summary;
await writeFile(path.join(outDir, "p1-reference-results.json"), `${JSON.stringify(results, null, 2)}\n`);
console.log(JSON.stringify(summary, null, 2));
const ok = !summary.documentOverflow.length && !summary.clippedContainers.length && !summary.pageErrors.length
  && !summary.contrastFailures.length && Object.values(summary.keyboard).every(Boolean)
  && summary.reducedMotion.noTravelWhenReduced && summary.reducedMotion.spinnerStaticWhenReduced;
console.log(ok ? "EVIDENCE PASS" : "EVIDENCE FINDINGS — see summary");
process.exitCode = ok ? 0 : 1;
