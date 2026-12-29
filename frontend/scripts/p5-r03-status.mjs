// Touch the visible field, then confirm the browser-owned menu by keyboard.
import assert from "node:assert/strict";
import { run, tap, wait } from "./p5-r03-browser.mjs";

const role = (p, r, name) => p.getByRole(r, { name, exact: true });
const btn = (p, name) => role(p, "button", name);
const card = (p, name) => role(p, "region", name);
const cfg = "?journey=manage&pace=step#/nodes/90723c?tab=configuration";

async function select(p, loc, value) {
  const key = await loc.evaluate((e, v) => [...e.options].findIndex(o => o.value === v), value);
  assert(key >= 0);
  await tap(p, loc);
  await p.keyboard.press("Home");
  for (let i = 0; i < key; i++) await p.keyboard.press("ArrowDown");
  await p.keyboard.press("Enter");
  await wait(160);
  assert.equal(await loc.inputValue(), value);
}

async function control(p, label, value) {
  const summary = p.locator(".ref-band__controls > summary");
  await tap(p, summary);
  await select(p, p.getByLabel(label, { exact: true }), value);
  await tap(p, summary);
}

async function change(p) {
  const c = card(p, "Reading frequency");
  await tap(p, btn(c, "Change"));
  await select(p, c.locator("select").first(), "60");
  await tap(p, btn(c, "Save"));
}

async function status(p) {
  return {
    phase: await p.locator(".ref-nc[data-phase]").getAttribute("data-phase"),
    frequency: await card(p, "Reading frequency").innerText(),
    fw: await card(p, "Firmware").innerText(),
  };
}

const previous = "2026-12-16 20:55:00 UTC";
const latest = "2026-12-16T22:55:00Z";
await run(async ({open, log, shot}) => {
  for (const zone of ["Europe/Berlin", "UTC"]) {
    const p = await open("?journey=manage#/settings", { timezoneId: zone, dark: zone === "UTC" });
    if (zone === "UTC") await control(p, "Journal time zone", zone);
    await tap(p, p.locator('a[href="#/settings/notifications"]').first());
    const sent = p.locator(".nt-channel time").first();
    const prior = await sent.innerText();
    assert.equal(prior, previous);
    await tap(p, btn(p, "Send test"), { delay: 550 });
    const current = await sent.innerText();
    assert.equal(await sent.getAttribute("datetime"), latest);
    assert.equal(current, "2026-12-16 22:55:00 UTC");
    await tap(p, role(p, "link", "Journal"));
    await tap(p, btn(p, "Add entry"));
    await tap(p, btn(p, "Note"));
    const note = [await p.locator("input[type=date]").inputValue(), await p.locator("input[type=time]").inputValue()];
    log({ id: "019", zone, prior, current, note });
    assert.deepEqual(note, ["2026-12-16", zone === "UTC" ? "22:55" : "23:55"]);
  }
  for (const mode of ["test-failed", "transport"]) {
    const p = await open("?journey=manage&notifications=" + mode + "#/settings/notifications");
    const test = btn(p, "Send test");
    await tap(p, test, { delay: 550 });
    const last = await p.locator(".nt-channel time").first().innerText();
    assert.equal(last, previous);
    assert.match(await p.locator("main").innerText(), mode === "transport" ? /may have been sent/ : /not delivered/i);
    assert.equal(await test.isDisabled(), mode === "transport");
    log({ id: "019", mode, last, disabled: await test.isDisabled() });
  }
  for (const outcome of ["unknown", "applied"]) {
    const p = await open(cfg, { dark: outcome === "applied" });
    if (outcome === "unknown") await control(p, "Interval outcome", outcome);
    await change(p);
    const phases = ["pending_delivery", "pending_ack", outcome === "unknown" ? "unknown" : "in_sync"];
    for (const [step, phase] of phases.entries()) {
      if (step) await tap(p, btn(p, "Next hub response"));
      const s = await status(p);
      log({ id: "034", outcome, step, ...s });
      assert.equal(s.phase, phase);
      if (phase === "in_sync") {
        assert.match(s.frequency, /Applied interval for every sensor\s+1 minute/);
        assert.doesNotMatch(s.frequency, /Requested/);
        assert.doesNotMatch(s.fw, /still being delivered|not confirmed/);
      } else {
        assert.match(s.frequency, /Applied interval for every sensor\s+30 seconds\s+Requested · revision 4[\s\S]+1 minute/);
        assert.match(s.fw, phase === "unknown" ? /Configuration not confirmed/ : /still being delivered/);
        assert.equal(await role(card(p, "Firmware"), "link", "Update").count(), 0);
      }
    }
    if (outcome === "unknown") {
      await tap(p, role(card(p, "Firmware"), "link", "Details"));
      const detail = await p.locator("main").innerText();
      log({ id: "034", detail });
      assert.match(detail, /Configuration not confirmed/);
      assert.match(detail, /Update blocked/);
      assert.doesNotMatch(detail, /still being delivered|Review the update|Busy with a change|Nothing to do right now/);
      await shot(p, "034-details");
    }
  }
});
