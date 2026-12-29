/** Exercise the production browser store without React or a running hub. */
import { runInNewContext } from "node:vm";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createThemeStore } from "../src/hooks/themeStore.ts";

const main = await readFile(new URL("../src/main.tsx", import.meta.url), "utf8");
assert.match(main, /createThemeStore\(window, exploring\)[\s\S]*createRoot\([\s\S]*<ThemeContext.Provider value=\{theme\}>\s*<App \/>/);
assert.equal(main.match(/createThemeStore\(/g)?.length, 1);

// The choice must be set in the head before Vite's blocking stylesheet.
// Only the browser bar needs to wait for the CSS token in the body.
const htmlSource = await readFile(new URL("../index.html", import.meta.url), "utf8");
const [head, body] = htmlSource.split("</head>");
const early = head.match(/<script>([\s\S]*?)<\/script>/)?.[1];
const bar = body.split('<div id="root">')[0].match(/<script>([\s\S]*?)<\/script>/)?.[1];
assert.ok(early && bar, "set the theme before CSS and the bar colour before React");
for (const saved of [null, "unknown", "system", "light", "dark"]) {
  for (const matches of [false, true]) {
    for (const blocked of [false, true]) {
      const root = { dataset: {} };
      const meta = {};
      const document = { documentElement: root, querySelector: () => meta };
      const localStorage = { getItem(key) {
        assert.equal(key, "nodegarden.theme");
        if (blocked) throw new Error("denied");
        return saved;
      } };
      runInNewContext(early, { localStorage, document, window: { matchMedia: () => ({ matches }) } });
      const theme = !blocked && (saved === "light" || saved === "dark") ? saved : matches ? "dark" : "light";
      assert.equal(root.dataset.theme, theme);
      runInNewContext(bar, { document,
        getComputedStyle: () => ({ getPropertyValue: () => "canvas-" + root.dataset.theme }) });
      assert.equal(meta.content, "canvas-" + theme);
    }
  }
}

function setup(saved, blocked = false, localOnly = false) {
  const media = Object.assign(new EventTarget(), { matches: true });
  const html = { dataset: {}, style: {} };
  const meta = {};
  const writes = [];
  const storage = {
    getItem(key) { assert.equal(key, "nodegarden.theme"); return saved; },
    setItem(key, value) { writes.push([key, value]); saved = value; },
  };
  const browser = new EventTarget();
  Object.assign(browser, {
    document: {
      documentElement: html,
      querySelector: (selector) => selector === 'meta[name="theme-color"]' ? meta : null,
    },
    matchMedia: () => media,
    getComputedStyle: () => ({
      getPropertyValue: (property) => property === "--bg-app" ? " canvas-" + html.dataset.theme + " " : "",
    }),
  });
  Object.defineProperty(browser, "localStorage", {
    get() { if (blocked) throw new Error("storage unavailable"); return storage; },
  });
  const store = createThemeStore(browser, localOnly);
  return {
    store,
    browser,
    writes,
    check(choice, theme, temporary = false) {
      assert.deepEqual(store.getSnapshot(), { choice, theme, temporary });
      assert.equal(html.dataset.theme, theme);
      assert.equal(html.style.colorScheme, theme);
      assert.equal(meta.content, "canvas-" + theme);
    },
    os(matches) {
      media.matches = matches;
      media.dispatchEvent(new Event("change"));
    },
    otherTab(value, key = "nodegarden.theme", storageArea = storage) {
      saved = value;
      browser.dispatchEvent(Object.assign(new Event("storage"), { storageArea, key }));
    },
  };
}

for (const value of [null, "invalid", "system", "light", "dark"]) {
  const s = setup(value);
  const explicit = value === "light" || value === "dark";
  s.check(explicit ? value : "system", explicit ? value : "dark");
  s.os(false);
  s.check(explicit ? value : "system", explicit ? value : "light");
  assert.deepEqual(s.writes, []);
  s.store.dispose();
}

const fixed = setup("dark");
fixed.os(false);
fixed.check("dark", "dark");
fixed.store.setChoice("system");
fixed.check("system", "light");
fixed.os(true);
fixed.check("system", "dark");
assert.deepEqual(fixed.writes, [["nodegarden.theme", "system"]]);
fixed.store.dispose();

const tab = setup(null);
let changes = 0;
const unsubscribe = tab.store.subscribe(() => { changes++; });
assert.equal(tab.store.setChoice("dark"), true);
tab.os(false);
tab.check("dark", "dark");
assert.equal(changes, 1, "identical appearance still updates the choice");
tab.otherTab("light", "nodegarden.reference.appearance");
tab.otherTab("light", "nodegarden.theme", {}); // sessionStorage
tab.check("dark", "dark");
tab.otherTab("light");
tab.check("light", "light");
unsubscribe();
tab.otherTab(null, null); // localStorage.clear()
tab.check("system", "light");
tab.os(true);
tab.check("system", "dark");
assert.equal(changes, 2);
assert.deepEqual(tab.writes, [["nodegarden.theme", "dark"]], "no echo writes");
tab.store.dispose();
tab.os(false);
tab.otherTab("light");
tab.check("system", "dark");

const demo = setup("light", false, true);
demo.check("light", "light");
demo.store.setChoice("dark");
demo.otherTab("light");
demo.check("dark", "dark", true);
assert.deepEqual(demo.writes, []);
demo.store.dispose();

const quota = setup("dark");
const storage = quota.browser.localStorage;
storage.setItem = () => { throw new Error("quota exceeded"); };
assert.equal(quota.store.setChoice("light"), false);
quota.check("light", "light", true);
quota.os(true);
quota.check("light", "light", true);
quota.otherTab("light");
quota.check("light", "light");
quota.store.dispose();

const blocked = setup(null, true);
blocked.check("system", "dark");
assert.equal(blocked.store.setChoice("light"), false);
blocked.os(false);
blocked.os(true);
blocked.otherTab("dark");
blocked.check("light", "light", true);
blocked.store.setChoice("system");
blocked.check("system", "dark", true);
blocked.os(false);
blocked.check("system", "light", true);
blocked.store.dispose();
console.log("PASS test-theme (startup, OS, explicit choice, storage events, denied storage, disposal)");
