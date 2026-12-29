/** R03 · Connected Attention and the shared global rule editor. See p5-r03-browser.mjs. */
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { loadConfigFromFile, runnerImport } from "vite";
import { run, swipe, tap, wait } from "./p5-r03-browser.mjs";

const route = "?journey=manage&attention=critical#/";
const bell = 'button[aria-controls="attention-panel"]';
const settings = ".ap-settings > summary";
const rulesButton = ".ap-settings > button";
const active = loc => loc.evaluate(el => document.activeElement === el);
const advanced = ".rsd-advanced-toggle";
const edit = '[aria-label="Edit Cool reservoir"]';
const severity = ".rsd-severities button";
const picker = ".rsd-field-row > label select";
const save = ".rsd-foot .ng-btn--primary";
const scopeText = ".rsd-rule-main > div > span";
const nameOfSwitch = "Enabled for Cool reservoir";

// Render the real editor against a previously stored, unknown ID and a
// conflicting key. The live reference deliberately cannot create these.
async function storedRules() {
  const path = rel => fileURLToPath(new URL("../" + rel, import.meta.url));
  const { config } = await loadConfigFromFile({ command: "serve", mode: "test" }, path("vite.reference.config.ts"));
  const styles = {
    name: "ignore-test-css", enforce: "pre",
    resolveId: s => s.endsWith(".css") ? "\0styles.js" : null,
    load: s => s === "\0styles.js" ? "export default {}" : null,
  };
  const { RuleScopeDialog } = (await runnerImport(path("src/features/alerts/RuleScopeDialog.tsx"),
    { ...config, plugins: [...config.plugins, styles] })).module;
  const { ruleMeasurements } = (await runnerImport(path("reference/manage/model/ruleMeasurements.ts"))).module;
  const nodes = [
    { nodeId: "a", gardenId: "one", channels: [
      { id: "a1", measurement: "ph" }, { id: "a2", measurement: "ph" }, { id: "mixed", measurement: "ph" }] },
    { nodeId: "b", gardenId: "two", channels: [{ id: "mixed", measurement: "ec" }] }
  ];
  assert.equal(ruleMeasurements(nodes, "global", null).find(c => c.key === "mixed").unit, null);
  assert.equal(ruleMeasurements(nodes, "garden", "two")[0].unit, "µS/cm");
  assert.deepEqual(ruleMeasurements(nodes, "node", null), []);
  const context = { scopeType: "global", scopeId: null, label: "Everywhere",
    measurements: (scope, id) => ruleMeasurements(nodes, scope, id) };
  const rule = { name: "Existing", measurement_id: "former_1", scope_type: "global", scope_id: null,
    operator: "lt", threshold_value: 13, severity: "error", enabled: true, notify: false };
  const render = (initialRule, client = new QueryClient()) => renderToStaticMarkup(
    h(QueryClientProvider, { client }, h(RuleScopeDialog, { context, initialRule, onClose() {} })));
  const previous = render(rule);
  assert.match(previous, /value="former_1" selected=""/);
  assert.match(previous, /value="13"/);
  assert.match(previous, /Unit unavailable/);
  assert.match(previous, /pH · a1/);
  assert.match(previous, /pH · a2/);
  assert.match(render({ ...rule, measurement_id: "mixed" }), /Conflicting measurements/);
  const client = new QueryClient();
  client.setQueryData(["alerts", "rules", {}], { items: [
    { ...rule, alert_rule_id: "one" },
    { ...rule, alert_rule_id: "two", name: "Urgent", enabled: false, severity: "critical" },
  ] });
  const list = render(null, client);
  assert.match(list, /class="rsd-level">Error</);
  assert.match(list, /class="rsd-level">Critical</);
  assert.match(list, /role="switch" aria-checked="false" aria-label="Enabled for Urgent"/);
}

// Check the target size, centre and four edges inside the scrollable panel.
// Only perform manual swipes inside this panel if it clips the target.
async function reveal(p, loc, log, minimum = 44) {
  await loc.waitFor({ state: "visible" });
  for (let i = 0; i < 9; i++) {
    const pos = await loc.evaluate(el => {
      const { x, y, width, height } = el.getBoundingClientRect();
      const clip = el.closest(".rsd-body,.ref-attention")?.getBoundingClientRect();
      const hit = (x, y) => el.contains(document.elementFromPoint(x, y));
      return {
        label: el.ariaLabel || el.innerText.slice(0, 40) || el.tagName,
        x, y, width, height, top: clip?.top ?? 0, bottom: clip?.bottom ?? innerHeight,
        reachable: [x + 1, x + width / 2, x + width - 1].every(px => hit(px, y + height / 2))
          && [y + 1, y + height - 1].every(py => hit(x + width / 2, py))
      };
    });
    log({ target: pos });
    assert(pos.width >= minimum && pos.height >= minimum, pos.label + " too small");
    const { y, height, top, bottom } = pos;
    if (y >= top && y + height <= bottom) {
      assert(pos.reachable, "Hit target obstructed: " + pos.label);
      return;
    }
    const from = y < top ? top + 22 : bottom - 22;
    const dy = Math.min(bottom - top - 44, Math.abs(y + height / 2 - (top + bottom) / 2) + 16);
    await swipe(p, from, from + (y < top ? dy : -dy), 66);
  }
  assert.fail("Could not reveal " + loc);
}

async function mobile({ open, shot, log }, width) {
  const p = await open(route + (width === 390 ? "hardware" : ""), { width, height: width === 320 ? 568 : 844, dark: width === 320 });
  const loc = selector => p.locator(selector).first();
  const touch = async (selector, minimum) => {
    const el = loc(selector);
    await reveal(p, el, log, minimum);
    await tap(p, el, { scroll: false });
  };
  const fits = () => p.evaluate(() => [document.documentElement, ...document.querySelectorAll(
    ".rsd-dialog,.rsd-body,.rsd-editor,.rsd-rule,.rsd-rule-actions,.rsd-severities"
  )].every(el => el.scrollWidth <= el.clientWidth + 1));
  const openRules = async () => {
    await touch(bell);
    await touch(settings);
    await touch(rulesButton);
    await loc(edit).waitFor();
    assert(await fits());
  };
  const url = p.url(), length = await p.evaluate(() => history.length);
  const dock = () => p.locator(".ngds-dock [aria-current]").getAttribute("href");
  const current = await dock();
  await openRules();
  assert.deepEqual(await p.locator(".rsd-level").allTextContents(), ["Warning", "Critical"]);
  await shot(p, "rules-" + width);
  assert.equal(await p.locator(".rsd-rule-main a").count(), 0);
  await touch(scopeText, 0);
  await p.keyboard.press("Escape");
  await loc(".rsd-dialog").waitFor({ state: "detached" });
  assert(await active(loc(bell)));
  assert.equal(p.url(), url);
  assert.equal(await p.evaluate(() => history.length), length);
  assert.equal(await dock(), current);
  log({ case: "#024", width, current, url, length });

  await openRules();
  for (const selector of [".rsd-icon-button", ".rsd-switch", edit, '[aria-label="Delete Cool reservoir"]']) {
    await reveal(p, loc(selector), log);
  }
  const toggle = p.getByRole("switch", { name: nameOfSwitch });
  assert.equal(await toggle.getAttribute("aria-checked"), "true");
  await touch(".rsd-switch");
  await p.getByText(/Change unavailable/).waitFor();
  assert.equal(await toggle.getAttribute("aria-checked"), "true");
  assert(await toggle.isEnabled());
  await touch(edit);
  await loc(".rsd-impact strong").waitFor();
  assert.match(await loc(".rsd-impact").innerText(), /1 of 8/);
  assert.equal(await loc(picker).inputValue(), "water_temp_1");
  assert.equal(await loc(picker + " option:checked").innerText(), "Water temperature · °C");
  assert.equal(await loc(".rsd-condition input").inputValue(), "20.1");
  assert.match(await loc(".rsd-condition").innerText(), /Value \(°C\)/);
  assert.match(await loc(".rsd-hint").innerText(), /Reservoir Node/);
  await shot(p, "edit-" + width);
  for (const el of await p.locator(severity).all()) await reveal(p, el, log);
  const selected = async expected => assert.deepEqual(
    await p.locator(severity + '[aria-pressed="true"]').allTextContents(), [expected]);
  await selected("Warning");
  await touch(severity + ":nth-of-type(3)");
  await selected("Error");
  await touch(severity + ":nth-of-type(4)");
  await selected("Critical");
  await shot(p, "critical-" + width);
  await touch(save);
  await loc(".rsd-error").waitFor();
  await selected("Critical");
  await touch(severity + ":nth-of-type(2)");
  await selected("Warning");
  await touch(advanced);
  assert.equal(await loc(".rsd-advanced-key input").inputValue(), "water_temp_1");
  const notify = p.getByLabel("Send a notification when this fires");
  const enabled = p.getByRole("checkbox", { name: "Enabled" });
  assert(!await notify.isChecked() && await enabled.isChecked());
  await touch(".rsd-check");
  assert(await notify.isChecked() && await enabled.isChecked());
  assert(await fits());
  await touch(save);
  await loc(edit).waitFor();
  await touch(edit);
  await touch(advanced);
  assert(await notify.isChecked() && await enabled.isChecked());
  assert.equal(await loc(".rsd-condition input").inputValue(), "20.1");
  await touch('[aria-label="Back to rules"]');
  await touch('[aria-label="Close alert rules"]');
  assert(await active(loc(bell)));
  log({ case: "#007 #008 #026", width, refused: ["Enabled", "Critical"], persisted: "Notify" });
}

async function keyboard({ open, shot, log }) {
  const desktop = { width: 1280, height: 844, desktop: true };
  for (const path of ["hardware", "settings", "journal"]) {
    const p = await open(route + path, desktop);
    const key = async key => { await p.keyboard.press(key); await wait(35); };
    const to = async selector => {
      for (let i = 0; i < 40; i++) {
        if (await p.evaluate(selector => document.activeElement.matches(selector), selector)) return;
        await key("Tab");
      }
      assert.fail("Keyboard target not reached: " + selector);
    };
    const panel = p.locator("#attention-panel");
    const start = async () => {
      await to(bell); await key("Enter");
      assert(await active(p.locator("#attention-panel-title")));
    };
    await start();
    await key("Shift+Tab");
    assert(await panel.isHidden());
    assert(await active(p.locator(".ngds-capsule button").last()));
    await key("Shift+Tab");
    await start();
    await to(settings);
    await key("Tab");
    assert(await panel.isHidden());
    const target = p.locator(":focus");
    assert.equal(await target.getAttribute("href"), "#/");
    assert(await target.evaluate(el => {
      const r = el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
    }));
    assert.equal(new URL(p.url()).hash, "#/" + path);
    log({ case: "#013", path, focus: await target.getAttribute("href") });
    if (path !== "hardware") {
      await key("Enter");
      assert.equal(new URL(p.url()).hash, "#/");
      continue;
    }
    await key("Shift+Tab"); await key("Shift+Tab");
    await start();
    await to(settings); await key("Enter");
    await to(rulesButton); await key("Enter");
    await to(".rsd-switch"); await key("Space");
    await p.getByText(/Change unavailable/).waitFor();
    assert.equal(await p.getByRole("switch", { name: nameOfSwitch }).getAttribute("aria-checked"), "true");
    await to(edit); await key("Enter");
    await to(severity + ":nth-of-type(3)"); await key("Space");
    assert.equal(await p.locator(severity + '[aria-pressed="true"]').innerText(), "Error");
    await to(save); await key("Enter");
    await p.locator(".rsd-error").waitFor();
    assert.equal(await p.locator(severity + '[aria-pressed="true"]').innerText(), "Error");
    await to('[aria-label="Back to rules"]'); await key("Enter");
    await to(save); await key("Enter");
    await to(picker);
    await key("ArrowDown");
    await p.locator(".rsd-impact strong").filter({ hasText: /1 of 8/ }).waitFor();
    assert.match(await p.locator(".rsd-impact").innerText(), /1 of 8/);
    await to(".rsd-condition select"); await key("End");
    const limits = p.locator(".rsd-condition input");
    assert.deepEqual(await p.locator(".rsd-condition span").allTextContents(), ["Condition", "Min (°C)", "Max (°C)"]);
    await key("Tab"); await key("1"); await key("Tab"); await key("2");
    await shot(p, "new-rule-range");
    await key("Shift+Tab"); await key("Shift+Tab"); await key("Shift+Tab");
    assert(await active(p.locator(picker)));
    await key("ArrowDown");
    assert(!await p.locator(".rsd-impact").getByText(/1 of 8/).count());
    assert.deepEqual(await limits.evaluateAll(fields => fields.map(el => el.value)), ["", ""]);
    assert.deepEqual(await p.locator(".rsd-condition span").allTextContents(), ["Condition", "Min (pH)", "Max (pH)"]);
    assert.match(await p.locator(".rsd-hint").innerText(), /Reservoir Node, pH Node B, NFT Node/);
    await key("ArrowDown");
    assert.match(await p.locator(".rsd-hint").innerText(), /Unit unavailable/);
    await key("Home"); await key("ArrowDown");
    await p.locator(".rsd-impact strong").filter({ hasText: /1 of 8/ }).waitFor();
    await key("Shift+Tab"); await key("ArrowDown");
    assert.equal(await p.locator(".rsd-impact").count(), 0);
    assert(!/°C/.test(await p.locator(".rsd-condition").innerText()));
    await key("Tab"); await key("ArrowDown");
    assert.match(await p.locator(".rsd-condition").innerText(), /°C/);
    await key("ArrowDown");
    assert(!/°C/.test(await p.locator(".rsd-condition").innerText()));
    assert.equal(await p.locator(picker).inputValue(), "water_temp_1");
    assert.match(await p.locator(".rsd-hint").innerText(), /Unit unavailable/);
    await key("Escape");
    assert(await active(p.locator(bell)));
    assert.equal(new URL(p.url()).hash, "#/hardware");
    await start();
    await to(".ap-footer > a"); await key("Enter");
    assert.match(new URL(p.url()).hash, /^#\/journal\?/);
    log({ case: "#026", reach: "reset", units: ["°C", "pH", "unavailable"], scope: "garden" });
  }
}

await storedRules();
await run(async session => {
  await mobile(session, 390);
  await mobile(session, 320);
  await keyboard(session);
});
