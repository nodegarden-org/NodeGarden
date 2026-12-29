import assert from "node:assert/strict";
import { readFileSync, existsSync, readdirSync } from "node:fs";
import { resolve, dirname, relative } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const src = resolve(root, "src");
const file = name => readFileSync(resolve(src, name), "utf8");
const load = async name => (await runnerImport(resolve(src, "features/explore/" + name + ".ts"))).module;
const { examplePage: parse } = await load("exampleNavigation");
const { nodes, exampleHistory } = await load("exampleBook");
assert.equal(parse("").kind, "home");
for (const hash of ["#/onboarding", "#/setup/review", "#/start/garden", "#/bootstrap", "#/welcome"]) {
  assert.equal(parse(hash).kind, "guard");
}
for (const hash of ["#/settings", "#/nodes/real", "#/journal?item=old", "#/gardens/backyard?focus=ph-a",
  "#/nodes/bed-node?focus=soil-temp&episode=demo-nft-ec", "#/nodes/bed-node?focus=soil-temp&focus=ph-a", "#/systems/raised-bed?focus=soil-temp&compare=soil-temp",
  "#/nodes/terrace-camera?tab=measurements", "#/systems/strawberry-tower?period=30d"]) {
  assert.equal(parse(hash).kind, "unavailable", hash);
}
const rows = exampleHistory();
assert.equal(rows.length, 4);
for (const item of rows) {
  assert.deepEqual(item.allowed_actions, ["open"]);
  assert.equal(item.time.effective_date, "2026-06-18");
  assert.match(item.time.effective_at, /\+02:00$/);
  assert.equal(parse("#/journal?item=" + item.item_id).item, item.item_id);
}
const bed = rows.find(r => r.item_id === "demo-bed-rule");
const ec = rows.find(r => r.item_id === "demo-nft-ec");
assert.equal(bed.alert_episode.closure_reason, "rule_disabled");
assert.equal(ec.alert_episode.closure_reason, "measurement_recovered");
function omit(id, transform) {
  return exampleHistory(nodes.map(n => ({ ...n, channels: n.channels.map(c => c.id === id ? transform(c) : c) })))
    .filter(i => i.item_type === "alert").map(i => i.item_id);
}
assert.deepEqual(omit("soil-temp", c => ({ ...c, reading: { status: "waiting" }, history: undefined })), [ec.item_id]);
assert.deepEqual(omit("nft-ec", c => ({ ...c, history: { points: c.history.points
  .filter(p => p.t !== Date.parse(ec.alert_episode.resolved_at)) } })), [bed.item_id]);

// Follow emitted runtime edges (including re-exports and lazy imports) without
// executing browser modules. Even an unused data-provider import is a failure.
const seen = new Set();
function visit(path) {
  if (seen.has(path)) return;
  seen.add(path);
  const name = relative(src, path);
  assert.doesNotMatch(name, /^(?:api|providers|app)\/|^hooks\/(?!useTheme\.)|journal\/(?:useJournalEditor|JournalLive|JournalComposer)|imageMutation/, name);
  const source = file(name);
  assert.doesNotMatch(source, /\b(?:fetch|WebSocket|EventSource|XMLHttpRequest|sendBeacon|localStorage|sessionStorage|indexedDB|useQuery|useMutation)\b/, name);
  const js = ts.transpileModule(source, { fileName: path, compilerOptions: {
    target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX, verbatimModuleSyntax: true,
  } }).outputText;
  assert.doesNotMatch(js, /["'`]\/api\//, name);
  const tree = ts.createSourceFile(name + ".js", js, ts.ScriptTarget.Latest);
  function walk(node) {
    const spec = (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) ? node.moduleSpecifier :
      ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword ? node.arguments[0] : null;
    if (spec) {
      assert.ok(ts.isStringLiteralLike(spec), name);
      const id = spec.text;
      if (!id.startsWith(".")) assert.ok(["react", "react/jsx-runtime", "lucide-react", "recharts"].includes(id), id);
      else if (!id.endsWith(".css")) {
        const target = resolve(dirname(path), id);
        visit([target + ".ts", target + ".tsx", target + "/index.ts"].find(existsSync) ?? target);
      }
    }
    ts.forEachChild(node, walk);
  }
  walk(tree);
}
visit(resolve(src, "features/explore/Explore.tsx"));
const dist = resolve(root, "dist/assets");
if (existsSync(dist)) {
  const js = readdirSync(dist).filter(f => f.endsWith(".js"));
  const books = js.filter(f => readFileSync(resolve(dist, f), "utf8").includes("demo-nft-ec"));
  assert.equal(books.length, 1);
  assert.match(books[0], /^Explore-/);
}
console.log("PASS Explore routing, read-only evidence, N1, recovery and " + seen.size + " isolated runtime modules");
