// Built P5 reference only. All page interactions use touch coordinates except
// text entry, keyboard coverage and the browser-owned native option picker.
import assert from "node:assert/strict";
import { box, run, swipe, tap, wait } from "./p5-r03-browser.mjs";

const phones = [{ width: 320, height: 568 }, { width: 390, height: 844 }];
const button = (root, name) => root.getByRole("button", { name, exact: true });
const active = loc => loc.evaluate(el => document.activeElement === el);
const position = p => p.evaluate(() => [scrollY, document.querySelector(".ngds-spatial__board")?.scrollTop]);

async function frame(p, log, label) {
  const { width, height } = p.viewportSize();
  const sizes = await p.evaluate(() => [innerWidth, document.documentElement.scrollWidth, visualViewport.width, scrollX]);
  const dock = await box(p.locator(".ngds-dock"));
  log({ label, sizes, dock });
  assert.deepEqual(sizes, [width, width, width, 0]);
  assert(dock.x >= 0 && dock.x + dock.width <= width && dock.y >= 0 && dock.y + dock.height <= height);
  return dock;
}

// Bring non-interactive evidence into view by swiping. Record arrival separately.
async function reveal(p, target) {
  const { height } = p.viewportSize();
  await target.waitFor();
  for (let i = 0; i < 12; i++) {
    const rect = await box(target);
    if (rect.y >= 74 && rect.y + rect.height <= height - 76) return;
    const delta = rect.y + rect.height / 2 - height / 2;
    const start = delta > 0 ? height - 100 : 100;
    const move = Math.min(height - 200, Math.abs(delta) + 15);
    await swipe(p, start, start - Math.sign(delta) * move, 25);
  }
  assert.fail("Could not reveal " + target);
}

async function camera({ open, log, shot }, phone) {
  const { width } = phone;
  const p = await open("?journey=manage#/gardens/terrace", { ...phone, dark: width === 390 });
  for (const place of ["garden", "node"]) {
    if (place === "node") {
      await tap(p, p.getByRole("link", { name: "Open Terrace Camera" }));
      await p.waitForURL(/#\/nodes\/c4a012/);
      assert.deepEqual(await p.getByRole("tab").allInnerTexts(), ["Overview", "Configuration"]);
    }
    const opener = button(p, "View stored snapshot from Terrace Camera");
    const image = opener.locator("img");
    const dialog = p.getByRole("dialog", { name: "Terrace Camera" });
    await image.waitFor();
    log({ case: "022", place, arrival: await box(image) });
    // At 390 the node preview already has a clear centre, but its lower
    // edge is behind the dock. Touch it without changing that position.
    if (place !== "node" || width !== 390) await reveal(p, image);
    const before = await position(p);
    const thumb = await box(image);
    for (const action of ["touch", "keyboard"]) {
      if (action === "touch") await tap(p, image, { scroll: false });
      else await p.keyboard.press("Enter");
      await dialog.waitFor();
      const close = button(dialog, "Close Terrace Camera");
      const full = dialog.locator("img");
      const rect = await box(full);
      const text = await dialog.innerText();
      log({ case: "022", place, action, before, thumb, rect, text });
      assert(await active(close));
      assert.match(text, /Terrace Garden/);
      assert.match(text, /Stored snapshot · stored 10:36 UTC · SVGA · Not a live view/);
      assert.equal(await full.getAttribute("src"), await image.getAttribute("src"));
      assert(await full.evaluate(el => el.complete && el.naturalWidth > 0 && getComputedStyle(el).objectFit === "contain"));
      assert(rect.width > thumb.width && rect.y > 0 && rect.y + rect.height <= phone.height);
      assert.equal(await dialog.getByRole("button").count(), 1);
      if (action === "touch") {
        await shot(p, "022-" + width + "-" + place);
        await swipe(p, rect.y + rect.height - 30, rect.y + 30, 120);
        assert.deepEqual(await position(p), before);
        await tap(p, close, { scroll: false });
      } else await p.keyboard.press("Escape");
      await dialog.waitFor({ state: "detached" });
      await wait(280);
      const after = await position(p);
      log({ place, action, after, returned: await active(opener) });
      assert(await active(opener));
      assert.deepEqual(after, before);
    }
  }
}

async function placeholder({ open, log, shot }) {
  const p = await open("?scenario=hub_unavailable#/nodes/terrace-camera");
  for (const [state, expected] of [["unavailable", "Camera unavailable"], ["waiting", "Waiting for first snapshot"]]) {
    // The shared gallery offers a waiting camera without provisioning a node.
    if (state === "waiting") await p.goto(new URL("/index.html?camera=waiting&section=states", p.url()).href);
    const card = p.locator('.ngds-camera[data-camera="' + state + '"]');
    await reveal(p, card);
    assert((await card.innerText()).includes(expected));
    assert.equal(await card.locator("img, button, [role=dialog]").count(), 0);
    log({ case: "022", state, text: await card.innerText() });
    await shot(p, "022-" + state);
  }
}

// Only vertical finger swipes may bring content into view. The dock must
// already be reachable, including after a sideways swipe across the facts.
async function swipeAcrossFacts(p, list, log) {
  const { x, y, width, height } = await box(list);
  const cdp = await p.context().newCDPSession(p);
  const left = () => p.evaluate(() => [scrollX, visualViewport.pageLeft]);
  const offsets = [await left()];
  try {
    for (let i = 0; i <= 10; i++) {
      await cdp.send("Input.dispatchTouchEvent", {
        type: i ? "touchMove" : "touchStart",
        touchPoints: [{ x: x + width * (0.9 - i * 0.08), y: y + height / 2 }],
      });
      await wait(20);
      offsets.push(await left());
    }
    await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    await wait(300);
    offsets.push(await left());
  } finally {
    await cdp.detach();
  }
  log({ case: "014", horizontalSwipe: { x, y, width, height }, offsets });
  assert(offsets.every(([layout, visual]) => layout === 0 && visual === 0));
}

async function checkFacts(p, log, name, label) {
  const title = "Connection and power · " + name;
  const card = p.getByRole("region", { name: title, exact: true });
  const list = card.locator(":scope > dl");
  await reveal(p, card);
  const bounds = await card.evaluate(el => {
    const root = document.documentElement;
    const text = [...el.querySelectorAll(":scope > h3, :scope > dl :is(dt, dd)")].map(node => {
      const range = document.createRange();
      range.selectNodeContents(node);
      const lines = [...range.getClientRects()].map(r => {
        const y = r.top + r.height / 2;
        const visible = [r.left + 1, r.right - 1].every(x => node.contains(document.elementFromPoint(x, y)));
        return { ...r.toJSON(), visible };
      });
      return { value: node.textContent, rect: node.getBoundingClientRect().toJSON(), lines };
    });
    return { client: root.clientWidth, scroll: root.scrollWidth, card: el.getBoundingClientRect().toJSON(), text };
  });
  log({ case: "014", label, ...bounds });
  assert.equal(bounds.client, p.viewportSize().width);
  assert(bounds.scroll <= bounds.client + 1);
  assert(bounds.card.left >= 0 && bounds.card.right <= bounds.client);
  assert.equal(bounds.text[0].value, title);
  assert.deepEqual(bounds.text.slice(1).map(t => t.value),
    ["Connectivity", "Online", "Last contact", "1 min ago", "Power policy", "Wired"]);
  for (const { value, rect, lines } of bounds.text) {
    assert(value && lines.length);
    for (const r of lines) {
      assert(r.visible, value);
      for (const area of [bounds.card, rect]) {
        assert(r.left >= area.left - 1 && r.right <= area.right + 1 &&
          r.top >= area.top - 1 && r.bottom <= area.bottom + 1, value);
      }
    }
  }
  await swipeAcrossFacts(p, list, log);
  const actions = await p.locator(".ngds-dock__button").evaluateAll(links => links.map(el => {
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
    return { rect: r.toJSON(), reachable: el.contains(hit) };
  }));
  log({ case: "014", label, actions });
  assert.equal(actions.length, 4);
  const { width, height } = p.viewportSize();
  for (const { rect, reachable } of actions) {
    assert(reachable && rect.left >= 0 && rect.right <= width && rect.top >= 0 && rect.bottom <= height);
  }
}

async function identity({ open, log, shot }, phone) {
  const names = ["Vanilla8".repeat(8), "Reservoir Node"];
  if (phone.width === 320) names.push("W".repeat(64));
  for (const name of names) {
    for (const via of ["hardware", "direct"]) {
      const p = await open("?journey=manage#/nodes/90723c?tab=configuration", phone);
      const label = ["014", phone.width, name.split(" ")[0].slice(0, 8), via].join("-");
      log({ label, name });
      const touch = async target => {
        await reveal(p, target);
        await tap(p, target, { scroll: false });
      };
      if (name !== "Reservoir Node") {
        const card = p.getByRole("region", { name: "Identity & placement" });
        await touch(button(card, "Edit"));
        assert(await active(card.getByRole("textbox", { name: "Name" })));
        await p.keyboard.press("Control+a");
        await p.keyboard.insertText(name);
        await touch(button(card, "Save"));
        await p.getByText("Saved on the hub.", { exact: true }).waitFor();
      }
      const crumb = p.locator('.ngds-crumbs [aria-current="page"]');
      await crumb.filter({ hasText: name }).waitFor();
      const checkName = async target => {
        await reveal(p, target);
        assert.equal(await target.textContent(), name);
        const rect = await box(target);
        assert(rect.x >= 0 && rect.x + rect.width <= phone.width);
      };
      await checkName(p.locator(".ngds-anchor__name"));
      await checkName(crumb);
      await frame(p, log, label + " configuration");

      const openFromHardware = async () => {
        await tap(p, p.locator('.ngds-dock a[href="#/hardware"]'), { scroll: false });
        await p.waitForURL(/#\/hardware$/);
        const link = p.locator('.ngds-hwcard__link[href="#/nodes/90723c"]');
        await checkName(link.locator("span"));
        await frame(p, log, label + " hardware");
        await tap(p, link, { scroll: false });
        await p.waitForURL(/#\/nodes\/90723c$/);
      };
      if (via === "hardware") await openFromHardware();
      else await touch(p.getByRole("tab", { name: "Overview" }));
      await checkFacts(p, log, name, label);
      if (via === "hardware" && name.length === 64) await shot(p, label);
      await openFromHardware();
      await checkFacts(p, log, name, label + " reopened");
    }
  }
}

async function focus({ open, log, shot }, phone) {
  const route = "?theme=light&scenario=critical#/gardens/terrace?tab=measurements&focus=ph-a";
  let p = await open(route, phone);
  async function header(label, expected) {
    const title = p.locator(".ngds-focus__title");
    const close = button(p, "Close");
    await title.waitFor();
    await wait(450);
    const dock = await frame(p, log, "016 " + label);
    const capsule = await box(p.locator(".ngds-capsule"));
    const parts = [await box(p.locator(".ngds-focus__head .ngds-eyebrow")), await box(title), await box(close)];
    log({ label, capsule, parts, title: await title.innerText(), url: p.url() });
    await shot(p, "016-" + phone.width + "-" + label);
    assert.equal(await title.textContent(), expected);
    for (const r of parts) assert(r.y >= capsule.y + capsule.height && r.y + r.height <= dock.y, label);
  }
  await header("focus", "Reservoir pH A");
  const picker = p.getByLabel("Compare with", { exact: true });
  await tap(p, picker);
  assert(await active(picker));
  await shot(p, "016-" + phone.width + "-picker");
  const steps = await picker.evaluate(s => Array.from(s.options).findIndex(o => o.value === "ph-b"));
  assert(steps > 0);
  log({ nativePicker: "ArrowDown then Enter", steps });
  for (let i = 0; i < steps; i++) await p.keyboard.press("ArrowDown");
  await p.keyboard.press("Enter");
  await p.locator('[data-compare-id="ph-b"]').waitFor();
  await header("compare", "Reservoir pH A and Reservoir pH B");
  await p.reload();
  await header("reload", "Reservoir pH A and Reservoir pH B");
  const before = await position(p);
  await swipe(p, 390, 160, 25);
  const manual = await position(p);
  await wait(850);
  const later = await position(p);
  log({ case: "016", before, manual, later });
  assert(manual[0] > before[0] + 100);
  assert.deepEqual(later, manual);
  p = await open(route + "&compare=ec-tower", phone);
  await header("ec", "Reservoir pH A and EC");
  await tap(p, button(p, "Close"), { scroll: false });
  await p.locator('[data-expand-id="ph-a"]').waitFor();
}

async function refusal({ open, log, shot }, phone) {
  const p = await open("?journey=manage&ws=update&otaupload=identity_conflict#/hardware/firmware/upload", phone);
  for (const name of ["Choose a file", "Fill in its labels", "Upload and check"]) await tap(p, button(p, name));
  const notice = p.locator('[data-upload="refused"] .ngds-notice__body span');
  await notice.waitFor();
  await frame(p, log, "033 refused");
  await reveal(p, notice);
  const sha = "23a3399f8a0c39d0cfa2f596a8a14bf3f22a52e9c5cb37cbf0babfe10fbacdc8";
  assert.equal(await notice.textContent(), "Firmware 0.2.3/b7e41c2a is already stored with different bytes (sha256 " + sha + ")");
  const proof = await notice.evaluate((el, digest) => {
    const range = document.createRange();
    const offset = el.textContent.indexOf(digest);
    range.setStart(el.firstChild, offset);
    range.setEnd(el.firstChild, offset + digest.length);
    return { value: range.toString(), lines: [...range.getClientRects()].map(r => [r.left, r.right]),
      selectable: getComputedStyle(el).userSelect !== "none" };
  }, sha);
  log({ case: "033", proof });
  assert(proof.selectable && proof.value === sha && proof.lines.length > 1);
  for (const [left, right] of proof.lines) assert(left >= 0 && right <= phone.width);
  await shot(p, "033-" + phone.width + "-conflict");
  await tap(p, p.getByRole("link", { name: "Back to firmware" }));
  await p.locator('[data-firmware="overview"] [data-role="current"]').waitFor();
  assert.equal(await p.locator("[data-selected-sha]").getAttribute("data-selected-sha"), sha);
  await frame(p, log, "033 unchanged");
}

await run(async helpers => {
  if (process.argv.includes("--014")) {
    for (const phone of phones) await identity(helpers, phone);
    return;
  }
  for (const phone of phones) {
    await camera(helpers, phone);
    await identity(helpers, phone);
    await refusal(helpers, phone);
    await focus(helpers, phone);
  }
  await placeholder(helpers);
});
