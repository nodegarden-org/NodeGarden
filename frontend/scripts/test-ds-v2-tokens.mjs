/**
 * Design System v2 — token source, contrast and conformance (P1).
 *
 * Proves against the CSS source itself:
 *  1. src/styles/tokens.css carries the exact DS-F01 role values of
 *     docs/planning/ALPHA_DESIGN_SYSTEM_V2_CONTRACT.md rc.2 for Cloud Slate
 *     and Midnight Slate, and the DS-F02–F04 type, spacing, radius and
 *     motion scales;
 *  2. the relevant contrast pairs, including the derived tints the
 *     components actually paint (status capsule, selection fill, hover);
 *  3. reduced motion collapses every duration, by media query and by the
 *     scope attribute;
 *  4. v2 CSS is scoped to [data-ngds] and consumes tokens only: no raw
 *     colour, no !important, no legacy vocabulary, no raw type sizes, no
 *     undefined custom property, container widths only from foundations.ts;
 *  5. legacy colour literals outside the shared values cannot grow.
 *
 * Contrast here is computed on token pairs, not on rendered pixels; it is
 * not a WCAG compliance claim (DS-Q01).
 */
import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = fileURLToPath(new URL("..", import.meta.url));
const ds = path.join(root, "src/design-system");
const ref = path.join(root, "reference");
const read = (p) => readFile(p, "utf8");

async function walk(dir, exts) {
  const out = [];
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "node_modules" || entry.name === "dist") continue;
      out.push(...(await walk(full, exts)));
    } else if (exts.some((e) => entry.name.endsWith(e))) out.push(full);
  }
  return out;
}

const stripComments = (css) => css.replace(/\/\*[\s\S]*?\*\//g, "");

/** Split a selector list on top-level commas only (not inside :where()). */
function splitSelectors(list) {
  const parts = [];
  let depth = 0;
  let current = "";
  for (const ch of list) {
    if (ch === "(") depth += 1;
    if (ch === ")") depth -= 1;
    if (ch === "," && depth === 0) { parts.push(current.trim()); current = ""; } else current += ch;
  }
  parts.push(current.trim());
  return parts;
}

/** Declarations of every top-level rule whose selector list contains the requested selector. */
function declarations(css, selector, { insideMedia = false } = {}) {
  const src = stripComments(css);
  const result = {};
  const re = /([^{}]+)\{([^{}]*)\}/g;
  let depth0 = src;
  if (!insideMedia) depth0 = src.replace(/@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}/g, "");
  for (const m of depth0.matchAll(re)) {
    if (!splitSelectors(m[1]).includes(selector)) continue;
    for (const decl of m[2].split(";")) {
      const i = decl.indexOf(":");
      if (i < 0) continue;
      const name = decl.slice(0, i).trim();
      if (name.startsWith("--")) result[name] = decl.slice(i + 1).trim().replace(/\s+/g, " ");
    }
  }
  return result;
}

const central = "src/styles/tokens.css";
const tokensCss = await read(path.join(root, central));
assert.equal((await read(path.join(ds, "tokens.css"))).trim(), '@import "../styles/tokens.css";',
  "the scoped entry must share the production token source");
assert.doesNotMatch(tokensCss, /--focus-ring\s*:/, "legacy shadow retired");
const light = declarations(tokensCss, "[data-ngds]");
const dark = { ...light, ...declarations(tokensCss, '[data-ngds][data-ngds-theme="dark"]') };

const appLight = declarations(tokensCss, ":root");
const appDark = { ...appLight, ...declarations(tokensCss, ':root[data-theme="dark"]') };
for (const [scope, app] of [[light, appLight], [dark, appDark]]) {
  for (const [role, value] of Object.entries(scope)) {
    if (["--shadow-card", "--elevation-sm", "--elevation-lg"].includes(role)) continue;
    assert.equal(app[role], value, `app and scope must agree on ${role}`);
  }
  assert.equal(scope["--elevation-lg"], "none", "keep the embedded P5 rules dialog flat");
  assert.notEqual(app["--elevation-lg"], "none", "keep the production dialog shadow");
  for (const alias of ["--color-primary", "--color-muted", "--brand-on-garden", "--color-text", "--color-bg-soft"]) {
    assert.equal(scope[alias], app[alias], `mixed scopes must resolve ${alias} locally`);
  }
  assert.equal(app["--focus-ring-width"], "2px");
  assert.equal(app["--focus-ring-offset"], "3px");
  assert.equal(app["--color-primary"], "var(--action-bg)");
  assert.equal(app["--text-inverse"], "var(--action-text)");
  for (const value of Object.values(app)) {
    for (const [, token] of value.matchAll(/var\((--[\w-]+)/g)) {
      assert.ok(token in app, `alias targets missing production role ${token}`);
    }
  }
}

/* ---------- 1. DS-F01 values (contract table, rc.2) ---------- */
const F01 = {
  "--bg-app": ["#EDF0F5", "#121820"],
  "--bg-surface": ["#FFFFFF", "#1C242E"],
  "--bg-surface-soft": ["#E3E8F0", "#252F3B"],
  "--border-subtle": ["#C5CEDA", "#354252"],
  "--border-strong": ["#748294", "#8492A3"],
  "--text-primary": ["#182431", "#E8EDF4"],
  "--text-secondary": ["#43566B", "#A8B5C5"],
  "--text-muted": ["#526274", "#98A7B9"],
  "--brand-garden": ["#6BA46B", "#83B77A"],
  "--brand-node": ["#1F3D45", "#1F3D45"],
  "--action-bg": ["#4B7A4B", "#83B77A"],
  "--action-text": ["#FFFFFF", "#121820"],
  "--action-hover": ["#3E693F", "#96C58C"],
  "--assessment-ok": ["#426C46", "#83B77A"],
  "--assessment-attention": ["#815B17", "#D59A2F"],
  "--assessment-critical": ["#AD3C36", "#D47F7B"],
  "--danger-fill": ["#AD3C36", "#D47F7B"],
  "--assessment-not-assessed": ["#59645F", "#A8B5C5"],
  "--info": ["#2D6978", "#7EBBCB"],
  "--focus-color": ["#2D6978", "#7EBBCB"],
  "--danger-on": ["#FFFFFF", "#121820"],
};
for (const [token, [l, d]] of Object.entries(F01)) {
  assert.equal(light[token], l, `${token} light must be ${l} (DS-F01)`);
  assert.equal(dark[token], d, `${token} dark must be ${d} (DS-F01)`);
}

const F02 = {
  "--font-page": "700 28px/36px", "--font-section": "650 18px/26px", "--font-card": "650 15px/22px",
  "--font-metric": "700 32px/38px", "--font-body": "400 14px/22px", "--font-helper": "500 12px/17px",
  "--font-metric-standard": "700 36px/42px", "--font-metric-compact": "700 29px/36px",
};
for (const [token, prefix] of Object.entries(F02)) {
  assert.ok(light[token]?.startsWith(prefix), `${token} must be ${prefix} (DS-F02)`);
}
assert.match(light["--font-sans"], /^Inter,/, "Inter first, system fallback (DS-F02)");
assert.match(tokensCss, /@fontsource-variable\/inter\/files\/inter-latin-wght-normal\.woff2/, "local Inter asset, no font service");
assert.doesNotMatch(tokensCss, /fonts\.googleapis|https?:\/\//, "no external font service");

const spaces = ["2xs", "xs", "sm", "md", "lg", "xl", "2xl", "3xl"].map((s) => light[`--space-${s}`]);
assert.deepEqual(spaces, ["4px", "8px", "12px", "16px", "24px", "32px", "48px", "64px"], "DS-F03 spacing");
const radii = ["xs", "sm", "md", "lg", "full"].map((s) => light[`--radius-${s}`]);
assert.deepEqual(radii, ["4px", "8px", "12px", "16px", "999px"], "DS-F03 radius");
assert.equal(light["--touch-target-min"], "44px", "44 px touch baseline");
const motion = ["instant", "fast", "base", "slow", "circuit"].map((s) => light[`--motion-${s}`]);
assert.deepEqual(motion, ["90ms", "160ms", "240ms", "400ms", "1100ms"], "DS-F04 motion");

/* ---------- 2. Contrast ---------- */
function resolve(theme, value, seen = new Set()) {
  const v = value.trim();
  const varMatch = v.match(/^var\((--[\w-]+)\)$/);
  if (varMatch) {
    assert.ok(!seen.has(varMatch[1]), `cycle at ${varMatch[1]}`);
    assert.ok(theme[varMatch[1]], `undefined ${varMatch[1]}`);
    return resolve(theme, theme[varMatch[1]], new Set([...seen, varMatch[1]]));
  }
  const mix = v.match(/^color-mix\(in srgb, (.+) (\d+(?:\.\d+)?)%, (.+)\)$/);
  if (mix) return mixHex(resolve(theme, mix[1], seen), resolve(theme, mix[3], seen), Number(mix[2]) / 100);
  assert.match(v, /^#[0-9A-F]{6}$/i, `not a hex colour: ${v}`);
  return v.toUpperCase();
}
const rgb = (hex) => hex.match(/[0-9a-f]{2}/gi).map((h) => parseInt(h, 16));
function mixHex(a, b, p) {
  const [x, y] = [rgb(a), rgb(b)];
  return `#${x.map((c, i) => Math.round(c * p + y[i] * (1 - p)).toString(16).padStart(2, "0")).join("").toUpperCase()}`;
}
const lum = (hex) => rgb(hex).map((c) => c / 255).map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
  .reduce((s, c, i) => s + c * [0.2126, 0.7152, 0.0722][i], 0);
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)]; return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };

const SURFACES = ["var(--bg-app)", "var(--bg-surface)", "var(--bg-surface-soft)"];
const pairs = [];
const pair = (label, fg, bgs, min) => pairs.push({ label, fg, bgs: Array.isArray(bgs) ? bgs : [bgs], min });

for (const t of ["--text-primary", "--text-secondary", "--text-muted"]) pair(`${t} text`, `var(${t})`, SURFACES, 4.5);
for (const t of ["--assessment-ok", "--assessment-attention", "--assessment-critical", "--assessment-not-assessed", "--info"]) {
  pair(`${t} text`, `var(${t})`, SURFACES, 4.5);
  // Status capsule and notice tint as painted in product.css (7 %).
  pair(`${t} on its 7% capsule`, `var(${t})`, `color-mix(in srgb, var(${t}) 7%, var(--bg-surface))`, 4.5);
}
pair("kind icon on 9% info tile (non-text)", "var(--info)", "color-mix(in srgb, var(--info) 9%, var(--bg-surface))", 3);
pair("legacy garden text", "var(--brand-garden-on-surface)", SURFACES, 4.5);
pair("completed onboarding step", "var(--action-bg)", "color-mix(in srgb, var(--action-bg) 5%, var(--bg-surface))", 4.5);
pair("action text on fill", "var(--action-text)", ["var(--action-bg)", "var(--action-hover)"], 4.5);
pair("destructive text on fill", "var(--danger-on)", ["var(--danger-fill)", "var(--danger-hover)"], 4.5);
pair("primary text on selection fill", "var(--text-primary)", "var(--selection-bg)", 4.5);
pair("secondary text on selection fill", "var(--text-secondary)", "var(--selection-bg)", 4.5);
pair("selection indicator on selection fill", "var(--selection-indicator)", "var(--selection-bg)", 3);
pair("control boundary", "var(--border-strong)", SURFACES, 3);
pair("focus indicator", "var(--focus-color)", SURFACES, 3);
pair("data series line", "var(--data-series-1)", ["var(--bg-surface)"], 3);
pair("limit line", "var(--data-limit)", ["var(--bg-surface)"], 3);

const report = [];
for (const [name, theme] of [["light", light], ["dark", dark]]) {
  for (const p of pairs) {
    const fg = resolve(theme, p.fg);
    const worst = Math.min(...p.bgs.map((bg) => ratio(fg, resolve(theme, bg))));
    report.push({ theme: name, pair: p.label, min: Number(worst.toFixed(3)), criterion: p.min });
    assert.ok(worst >= p.min, `${name}: ${p.label} is ${worst.toFixed(2)}:1, needs ${p.min}:1`);
  }
}
// Disabled controls are exempt (WCAG 1.4.3) but stay reported.
for (const [name, theme] of [["light", light], ["dark", dark]]) {
  const r = ratio(resolve(theme, "var(--text-muted)"), resolve(theme, "var(--bg-surface-soft)"));
  report.push({ theme: name, pair: "disabled label (exempt, reported)", min: Number(r.toFixed(3)), criterion: null });
}

/* ---------- 3. Reduced motion ---------- */
const reducedMedia = stripComments(tokensCss).match(/@media \(prefers-reduced-motion: reduce\) \{\s*:root,\s*\[data-ngds\] \{([^}]*)\}/);
assert.ok(reducedMedia, "reduced-motion media block on the scope");
const reducedAttr = declarations(tokensCss, '[data-ngds][data-ngds-motion="reduce"]');
for (const step of ["instant", "fast", "base", "slow", "circuit", "process"]) {
  assert.match(reducedMedia[1], new RegExp(`--motion-${step}: 0ms`), `media: --motion-${step} collapses`);
  assert.equal(reducedAttr[`--motion-${step}`], "0ms", `attribute: --motion-${step} collapses`);
}
assert.match(reducedMedia[1], /--motion-travel: 0px/, "no travel under reduced motion");

/* ---------- 4. Scope and conformance ---------- */
const cssFiles = [...(await walk(ds, [".css"])), ...(await walk(ref, [".css"]))];
const componentCss = cssFiles.filter((f) => !f.endsWith("tokens.css"));
const defined = new Set([...Object.keys(light), ...Object.keys(dark), "--assessment-color", "--notice-color", "--swatch"]);
const foundations = await read(path.join(ds, "foundations.ts"));
const allowedWidths = new Set([...foundations.matchAll(/^\s+\w+: (\d+),/gm)].map((m) => Number(m[1])));
assert.deepEqual([...allowedWidths].sort(), [310, 430, 640, 850], "foundations.ts container widths");
const LEGACY = /--(color|sidebar|shadow|status)-|--brand-garden-strong|--elevation-sm|--ease-calm|--focus-ring(?![-\w])/;
const problems = [];

for (const file of cssFiles) {
  const rel = path.relative(root, file);
  const raw = await read(file);
  const css = stripComments(raw);
  // Scope: every rule selector inside the [data-ngds] subtree.
  for (const m of css.matchAll(/(^|[{}])\s*([^{}@]+)\{/g)) {
    const selector = m[2].trim();
    if (!selector || /^(from|to|\d+%)$/.test(selector)) continue;
    for (const part of splitSelectors(selector)) {
      const ok = part.startsWith("[data-ngds]") || part.startsWith(":where([data-ngds]) ") || (rel === "reference/gallery.css" && /^(html|body)$/.test(part));
      if (!ok) problems.push(`${rel}: unscoped selector "${part}"`);
    }
  }
  if (/!important/.test(css)) problems.push(`${rel}: !important`);
  if (!file.endsWith("tokens.css")) {
    for (const m of css.matchAll(/@container[^{]*/g)) {
      for (const w of m[0].matchAll(/(\d+)px/g)) {
        if (!allowedWidths.has(Number(w[1]))) problems.push(`${rel}: container width ${w[1]}px not in DS_CONTAINER_BREAKPOINTS`);
      }
    }
  }
  for (const m of css.matchAll(/var\((--[\w-]+)/g)) {
    if (!defined.has(m[1])) problems.push(`${rel}: undefined custom property ${m[1]}`);
  }
}

for (const file of componentCss) {
  const rel = path.relative(root, file);
  const lines = (await read(file)).split("\n");
  lines.forEach((line, i) => {
    const where = `${rel}:${i + 1}`;
    const code = line.replace(/\/\*.*?\*\//g, "");
    if (/#[0-9a-f]{3,8}\b|\brgba?\(|\bhsla?\(/i.test(code)) problems.push(`${where}: raw colour`);
    if (LEGACY.test(code)) problems.push(`${where}: legacy token vocabulary`);
    if (/\bfont-size\s*:|\bline-height\s*:/.test(code)) problems.push(`${where}: raw type size (use a --font-* role)`);
    const font = code.match(/\bfont\s*:\s*([^;]+)/);
    if (font && !/^(var\(--font-[\w-]+\)|inherit)$/.test(font[1].trim())) problems.push(`${where}: font must be a --font-* role`);
    const spacing = code.match(/\b(margin|padding|gap|row-gap|column-gap)(-[a-z-]+)?\s*:\s*([^;]+)/);
    if (spacing && /\b\d*\.?\d+px\b/.test(spacing[3].replace(/calc\([^)]*\)/g, "")) && !/ds-lint-allow/.test(line)) {
      problems.push(`${where}: raw spacing ${spacing[3].trim()}`);
    }
  });
}

const tsxFiles = [...(await walk(ds, [".tsx", ".ts"])), ...(await walk(ref, [".tsx"]))];
for (const file of tsxFiles) {
  const rel = path.relative(root, file);
  if (rel.endsWith("product/SchematicArt.tsx")) continue; // documented artwork exception
  const src = await read(file);
  for (const m of src.matchAll(/["'`]#[0-9a-f]{3,8}["'`]|\brgba?\(/gi)) problems.push(`${rel}: raw colour ${m[0]}`);
  if (LEGACY.test(src)) problems.push(`${rel}: legacy token vocabulary`);
  for (const m of src.matchAll(/var\((--[\w-]+)/g)) {
    // `var(--space-${step})` is a template over defined steps; skip the stem.
    if (m[1].endsWith("-")) continue;
    if (!defined.has(m[1])) problems.push(`${rel}: undefined custom property ${m[1]}`);
  }
}
assert.deepEqual(problems, [], `conformance problems:\n${problems.join("\n")}`);

/* ---------- 5. DS-E02: keep the original baseline, separate the palette ---------- */
const legacyFiles = (await walk(path.join(root, "src"), [".css", ".tsx", ".ts"])).filter((f) => !f.startsWith(ds));
const counts = {};
const usage = {};
const usageCap = JSON.parse(await read(path.join(root, "scripts/p6-alias-usage.json")));
for (const file of legacyFiles) {
  const source = await read(file);
  const rel = path.relative(root, file).split(path.sep).join("/");
  assert.doesNotMatch(source, /var\(\s*--focus-ring\s*[,)]/, file);
  const n = (source.match(/#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})\b/gi) ?? []).length;
  if (n) counts[rel] = n;
  if (rel === central) continue;
  // Match direct reads. Retire aliases only after checking indirect CSS callers too.
  const code = stripComments(source);
  const reads = code.matchAll(/(?:var\(\s*|(?:getPropertyValue|setProperty|removeProperty)\(\s*["'])(--[\w-]+)/g);
  for (const [, token] of reads) {
    if (!LEGACY.test(token) && !token.startsWith("--dark-")) continue;
    const callers = (usage[token] ??= {});
    callers[rel] = (callers[rel] ?? 0) + 1;
    assert.ok(callers[rel] <= (usageCap[token]?.[rel] ?? 0), `new legacy caller ${rel} for ${token}`);
  }
}
if (process.env.NG_TOKEN_USAGE === "1") console.log(JSON.stringify(usage, null, 2));
const total = Object.values(counts).reduce((a, b) => a + b, 0);
const baseline = JSON.parse(await read(path.join(root, "scripts/ds-v2-legacy-baseline.json")));
assert.equal(baseline.metric, "raw hex colour literals in src/ outside src/design-system", "baseline metric");
const outside = total - counts[central];
const prior = baseline.total - baseline.perFile[central];
for (const [file, n] of Object.entries(counts)) {
  if (file !== central) assert.ok(n <= (baseline.perFile[file] ?? 0), `new raw hex colour in ${file}`);
}
assert.ok(outside <= prior, "legacy colours outside the palette must not increase");

console.log("ds-v2 tokens: DS-F01 values, type, spacing, radius and motion scales match rc.2");
console.log(`ds-v2 contrast: ${report.length} theme/pair checks; lowest per theme:`);
for (const theme of ["light", "dark"]) {
  const worst = report.filter((r) => r.theme === theme && r.criterion).sort((a, b) => a.min / a.criterion - b.min / b.criterion)[0];
  console.log(`  ${theme}: ${worst.pair} ${worst.min}:1 (needs ${worst.criterion}:1)`);
}
if (process.env.DS_V2_CONTRAST_JSON) console.log(JSON.stringify(report));
console.log(`ds-v2 conformance: ${cssFiles.length} CSS and ${tsxFiles.length} TS/TSX files scoped and token-only`);
console.log(`ds-v2 hex literals: ${counts[central]} in the shared palette, ${outside} outside (limit ${prior})`);
console.log("PASS test-ds-v2-tokens");
