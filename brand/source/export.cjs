// Run with Node.js, e.g. node source/export.cjs <empty-output-directory>.
// SVG export uses only Node built-ins. Add --png to render PNG and ICO with sharp.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const m = require("./identity.json");
const mark = (fill) => `<path fill="${fill}" d="${m.mark.path}"/>`;

function xml(viewBox, body, width, height) {
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${viewBox}" width="${width}" height="${height}" role="img" aria-label="${m.name}">
  <title>${m.name}</title>
  ${body}
</svg>
`;
}

function logo(theme, mode = "logo") {
  const { icon, gap, size, line } = mode === "compact" ? m.compact : m.standard;
  const { unitsPerEm, ascent, descent, advances, paths } = m.inter;
  const x = mode === "wordmark" ? 0 : icon + gap;
  const scale = size / unitsPerEm;
  const baseline = Math.floor(line / 2 + ((ascent + descent) * scale) / 2);
  const width = x + advances.reduce((a, b) => a + b, 0) * scale;
  const elements = [];
  if (x) {
    const transform = `translate(0 ${(line - icon) / 2}) scale(${icon / 32})`;
    elements.push(`<g id="double-leaf" transform="${transform}">${mark(theme.garden)}</g>`);
  }

  // The stored advances and glyph outlines use the font's original y-up coordinates.
  elements.push(`<g id="wordmark" transform="translate(${x} ${baseline}) scale(${scale} ${-scale})">`);
  let offset = 0;
  let index = 0;
  for (const part of ["Node", "Garden"]) {
    const id = part.toLowerCase();
    elements.push(`  <g id="${id}" fill="${theme[id]}">`);
    for (const letter of part) {
      elements.push(`    <path transform="translate(${offset} 0)" d="${paths[letter]}"/>`);
      offset += advances[index++];
    }
    elements.push("  </g>");
  }
  elements.push("</g>");
  return xml(`0 0 ${width} ${line}`, elements.join("\n  "), width, line);
}

function tile() {
  const [x, y, w, h] = m.tileBox.split(" ");
  const rect = `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${m.dark.surface}"/>`;
  return xml(m.tileBox, rect + "\n  " + mark(m.dark.garden), 512, 512);
}

function favicon(adaptive = true) {
  const css = `<style>@media (prefers-color-scheme: dark) { path { fill: ${m.dark.garden}; } }</style>`;
  return xml(m.faviconBox, (adaptive ? css + "\n  " : "") + mark(m.light.garden), 32, 32);
}

function sources() {
  const out = {};
  for (const mode of ["light", "dark", "mono", "inverse"]) {
    const theme = m[mode] || {
      node: mode === "mono" ? m.light.node : "#FFFFFF",
      garden: mode === "mono" ? m.light.node : "#FFFFFF",
    };
    out["svg/nodegarden-logo-" + mode + ".svg"] = logo(theme);
    out["svg/nodegarden-mark-" + mode + ".svg"] = xml(m.mark.viewBox, mark(theme.garden), 32, 32);
    if (m[mode]) {
      out["svg/nodegarden-wordmark-" + mode + ".svg"] = logo(theme, "wordmark");
      out["svg/nodegarden-compact-" + mode + ".svg"] = logo(theme, "compact");
    }
  }
  out["icons/favicon.svg"] = favicon();
  out["icons/app-icon.svg"] = tile();
  return out;
}

// ICO directory followed by the same three PNG payloads served individually.
function ico(sizes, buffers) {
  const head = Buffer.alloc(6 + 16 * sizes.length);
  head.writeUInt16LE(1, 2);
  head.writeUInt16LE(sizes.length, 4);
  let pos = head.length;
  sizes.forEach((n, i) => {
    const at = 6 + 16 * i;
    head[at] = head[at + 1] = n;
    head.writeUInt16LE(1, at + 4);
    head.writeUInt16LE(32, at + 6);
    head.writeUInt32LE(buffers[i].length, at + 8);
    head.writeUInt32LE(pos, at + 12);
    pos += buffers[i].length;
  });
  return Buffer.concat([head, ...buffers]);
}

async function exportFiles(dst, withPng = false) {
  if (fs.existsSync(dst) && fs.readdirSync(dst).length)
    throw Error("Use a new or empty output directory.");
  const save = (name, data) => {
    const p = path.join(dst, name);
    fs.mkdirSync(path.dirname(p), { recursive: true });
    fs.writeFileSync(p, data, { flag: "wx" });
  };
  const out = sources();
  Object.entries(out).forEach(([k, v]) => save(k, v));
  if (!withPng) return;
  const sharp = require("sharp");
  const raster = (svg, n) =>
    sharp(
      Buffer.from(
        svg.replace(/ width="[\d.]+" height="[\d.]+"/, ' width="' + n + '" height="' + n + '"'),
      ),
    )
      .png({ compressionLevel: 9 })
      .toBuffer();
  const sizes = [16, 32, 48],
    pngs = [];
  for (const n of sizes) {
    const buf = await raster(favicon(false), n);
    save("icons/favicon-" + n + "x" + n + ".png", buf);
    pngs.push(buf);
  }
  save("icons/favicon.ico", ico(sizes, pngs));
  save("icons/favicon.png", await raster(favicon(false), 64));
  for (const n of [128, 180, 192, 256, 512, 1024]) {
    const name =
      n === 1024
        ? "github/nodegarden-avatar.png"
        : n === 180
          ? "icons/apple-touch-icon.png"
          : "icons/app-icon-" + n + ".png";
    save(name, await raster(tile(), n));
  }
}
module.exports = { logo, mark, tile, favicon, sources, exportFiles };
if (require.main === module) {
  const dst = process.argv[2];
  if (!dst || dst.startsWith("-")) throw Error("Supply an empty destination directory.");
  exportFiles(dst, process.argv.includes("--png")).catch((e) => {
    console.error(e);
    process.exitCode = 1;
  });
}
