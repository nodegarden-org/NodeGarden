/** Keep the Hub, exported lockups and browser icons on the same Alpha artwork. */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { runnerImport } from "vite";
import artwork from "../../brand/source/export.cjs";

const root = new URL("../", import.meta.url);
const read = (path) => readFileSync(new URL(path, root), "utf8");
const generated = artwork.sources();
for (const name of ["logo-light", "logo-dark", "mark-light", "mark-dark", "wordmark-light"]) {
  const file = `nodegarden-${name}.svg`;
  assert.equal(read(`public/brand/${file}`), generated[`svg/${file}`], file);
}
assert.equal(read("public/favicon.svg"), generated["icons/favicon.svg"]);

const paths = (svg) => Array.from(svg.matchAll(/<path\b[^>]*\sd="([^"]+)"/g), (m) => m[1]);
const { module: { Brand } } = await runnerImport(fileURLToPath(new URL("src/design-system/layout/Brand.tsx", root)));
const live = renderToStaticMarkup(createElement(Brand));
const mark = paths(read("public/brand/nodegarden-mark-light.svg"));
const word = paths(read("public/brand/nodegarden-wordmark-light.svg"));
assert.equal(mark.length, 1);
assert.equal(word.length, 10);
assert.deepEqual(paths(live), mark);
assert.match(live, /<span class="ngds-brand__word">Node<span>Garden<\/span><\/span>/);
for (const theme of ["light", "dark"]) {
  assert.deepEqual(paths(read(`public/brand/nodegarden-logo-${theme}.svg`)), [...mark, ...word]);
}
assert.deepEqual(paths(read("public/favicon.svg")), mark);

const html = read("index.html");
const links = html.match(/<link\b[^>]*\brel="(?:apple-touch-)?icon"[^>]*>/g);
const targets = [16, 32, 48].map((size) => [`favicon-${size}x${size}.png`, `${size}x${size}`]);
targets.push(["favicon.svg", "any"], ["apple-touch-icon.png", "180x180"]);
assert.equal(links.length, targets.length);
for (const [i, [name, size]] of targets.entries()) {
  assert.ok(links[i].includes(`sizes="${size}"`) && links[i].includes(`href="/${name}?v=double-leaf-1"`), name);
  if (size === "any") continue;
  const png = readFileSync(new URL(`public/${name}`, root));
  assert.equal(`${png.readUInt32BE(16)}x${png.readUInt32BE(20)}`, size, name);
}
console.log("PASS NodeGarden Alpha brand and browser icons");
