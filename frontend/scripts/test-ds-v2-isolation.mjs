/**
 * Design System v2 — reference isolation through P6.6.
 *
 *  1. Production and reference share token values. Only the reviewed
 *     product UI dependencies may cross into production.
 *  2. The design system imports no data adapter, feature or app module,
 *     and no fixture. Only Switch, ModalDialog (DS-P02) and the single
 *     token stylesheet bridge may cross its boundary.
 *  3. No simulation modules or fixture imports in src/. Existing API
 *     test data must stay out of the application graph (DS-E01).
 *  4. The production entry (index.html, vite.config.ts) does not reach
 *     the reference gallery.
 */
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { readFile, readdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";
import ts from "typescript";

const root = fileURLToPath(new URL("..", import.meta.url));
const read = (p) => readFile(p, "utf8");

async function walk(dir, extensions = /\.(ts|tsx|css|mjs|js|jsx|cjs|mts|cts)$/) {
  const out = [];
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name !== "node_modules" && entry.name !== "dist") out.push(...(await walk(full, extensions)));
    } else if (extensions.test(entry.name)) out.push(full);
  }
  return out;
}

function imports(source, rel) {
  if (rel.endsWith(".css")) {
    const css = source.replace(/\/\*[\s\S]*?\*\//g, " ");
    return [...css.matchAll(/@import\s*(?:url\(\s*)?["']?([^"'\s;)]+)/gi)].map(m => m[1]);
  }
  const file = ts.createSourceFile(rel, source, ts.ScriptTarget.Latest);
  const specs = [];
  function literal(target) {
    if (target && ts.isStringLiteralLike(target)) specs.push(target.text);
    else problems.push(rel + ": dynamic import needs a literal target");
  }
  function visit(node) {
    if (ts.isImportDeclaration(node) || (ts.isExportDeclaration(node) && node.moduleSpecifier)) {
      literal(node.moduleSpecifier);
    } else if (ts.isExternalModuleReference(node)) {
      literal(node.expression);
    } else if (ts.isImportTypeNode(node)) {
      literal(node.argument.literal);
    } else if (ts.isCallExpression(node)) {
      const fn = node.expression;
      if (fn.kind === ts.SyntaxKind.ImportKeyword || (ts.isIdentifier(fn) && fn.text === "require")) {
        literal(node.arguments[0]);
      } else if (ts.isPropertyAccessExpression(fn) && ts.isMetaProperty(fn.expression) && fn.name.text === "glob") {
        problems.push(rel + ": glob imports must be checked for isolation");
      }
    } else if (ts.isNewExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === "URL") {
      // Vite can ship a local fixture as an asset without a JS import.
      const base = node.arguments?.[1];
      if (base && ts.isPropertyAccessExpression(base) && ts.isMetaProperty(base.expression) && base.name.text === "url") {
        literal(node.arguments[0]);
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(file);
  return specs;
}

const src = path.join(root, "src");
const dsDir = path.join(src, "design-system");
const problems = [];
const shared = ["src/components/Switch", "src/components/ModalDialog"].map((p) => path.join(root, p));
const fixturePath = /fixture|(?:^|[\\/])rulePort(?:\.|$)/i;
const markers = /nodegarden\.reference\.|Next hub response|fixture data only|[?&]journey=(?:first|manage)|["']scenario["']|reference-rule-port/;

// A helper can re-export or embed test data with no surviving marker in dist.
assert.deepEqual(imports([
  'export { default as data } from // board profile',
  '  "./api/__fixtures__/board-profile-devkit30.json";',
  'new URL("../reference/manage/fixtures/hardware-hub.json", import.meta.url);',
  'import("../reference/manage/rulePort");',
].join("\n"), "src/helper.ts"), [
  "./api/__fixtures__/board-profile-devkit30.json",
  "../reference/manage/fixtures/hardware-hub.json",
  "../reference/manage/rulePort",
]);

// Name both the entry edges and their permitted dependency closure. Checking
// *every* source module also catches a lazy helper reached through a re-export.
const boardImports = new Map([
  ["features/explore/exampleBook.ts", ["product/types"]],
  ["features/dashboard/FirstRunPage.tsx", ["DesignSystemRoot", "layout/Brand", "product/SchematicArt"]],
  ["features/onboarding/FirstPieces.tsx", ["product/SchematicArt", "product/types"]],
  ["features/onboarding/InstallBoard.tsx", ["primitives/Button", "primitives/Choice"]],
  ["features/onboarding/OnboardingPage.tsx", ["primitives/Button", "primitives/Field", "primitives/StateNotice", "product/SchematicArt"]],
  ["features/onboarding/OnboardingWizard.tsx", ["primitives/StateNotice"]],
  ["features/onboarding/hardware/SetupSensors.tsx", ["primitives/StateNotice"]],
  ["features/onboarding/steps/ApplyStep.tsx", ["primitives/Button"]],
  ["features/onboarding/steps/AssignStep.tsx", ["primitives/Button", "primitives/Field"]],
  ["features/onboarding/steps/CameraConfigStep.tsx", ["primitives/Button", "primitives/Field", "primitives/StateNotice"]],
  ["features/onboarding/steps/IdentifyStep.tsx", ["primitives/Button", "primitives/Field"]],
  ["features/onboarding/steps/ReviewStep.tsx", ["primitives/Button", "primitives/Disclosure"]],
  ["features/nodes/CameraSettings.tsx", ["primitives/Field", "primitives/Button"]],
  ["features/nodes/ConfigurationFields.tsx", ["primitives/Field", "primitives/Button", "product/types"]],
  ["features/nodes/ConfigurationTechnical.tsx", ["primitives/Button", "primitives/buttonClass"]],
  ["features/nodes/HardwareEdit.tsx", ["primitives/Button"]],
  ["features/nodes/IdentityCard.tsx", ["primitives/Field"]],
  ["features/nodes/RemoveRegistration.tsx", ["primitives/Button", "primitives/buttonClass", "primitives/Dialog"]],
  ["features/nodes/interpretation/LivingInterpretation.tsx", ["primitives/Button", "primitives/Field", "primitives/Disclosure", "primitives/StateNotice", "product/Setup"]],
  ["features/onboarding/hardware/Review.tsx", ["product/SchematicArt", "primitives/Button", "primitives/Disclosure", "primitives/StateNotice"]],
  ["features/onboarding/hardware/SelectResolve.tsx", ["product/SchematicArt", "primitives/Button", "primitives/Disclosure", "primitives/StateNotice"]],
  ["features/onboarding/hardware/SensorWizard.tsx", ["primitives/StateNotice"]],
  ["features/onboarding/hardware/Wiring.tsx", ["product/types", "product/SchematicArt", "primitives/Button", "primitives/Disclosure", "primitives/StateNotice", "primitives/Choice", "primitives/Tabs"]],
  ["features/onboarding/hardware/common.tsx", ["product/setup.css", "product/Setup"]],
  ["features/onboarding/hardware/pieces.tsx", ["product/SchematicArt", "product/types"]],
  ["features/onboarding/hardware/wiringCatalog.ts", ["product/types", "product/Setup"]],
  ["app/layout/Sidebar.tsx", ["layout/Brand"]],
  ["app/layout/AppShell.tsx", ["DesignSystemRoot", "primitives/primitives.css", "product/product.css", "layout/AppShell"]],
  ["features/alerts/LivingAttentionPanel.tsx", ["product/Assessment", "primitives/Button", "primitives/StateNotice", "product/presentation"]],
  ["features/settings/SettingsPage.tsx", ["primitives/StateNotice"]],
  ["features/settings/Setting.tsx", ["primitives/Button", "primitives/Field", "primitives/Dialog"]],
  ["features/settings/Notifications.tsx", ["primitives/Button", "primitives/Choice", "primitives/Dialog", "primitives/Field", "primitives/StateNotice"]],
  ["features/journal/JournalLiveWorkspace.tsx", ["primitives/Button", "primitives/StateNotice", "layout/clearance"]],
  ["features/journal/JournalCalendar.tsx", ["primitives/Button"]],
  ["features/journal/JournalFilters.tsx", ["primitives/Button", "primitives/Field"]],
  ["features/journal/JournalDayPanel.tsx", ["primitives/Button"]],
  ["features/journal/JournalEvidence.tsx", ["primitives/StateNotice"]],
  ["features/journal/JournalComposer.tsx", ["primitives/Button", "primitives/Field", "primitives/Dialog"]],
  ["features/explore/Explore.tsx", ["DesignSystemRoot", "primitives/primitives.css", "product/product.css",
    "layout/AppShell", "layout/AttentionPanel", "primitives/buttonClass", "primitives/StateNotice", "product/types"]],
  ["features/explore/ExampleObject.tsx", ["layout/AppShell", "primitives/Tabs", "product/MeasurementBoard", "product/ObjectViews", "product/types"]],
  ["features/explore/ExampleJournal.tsx", ["layout/clearance"]],
  ["features/journal/EpisodePanel.tsx", ["product/types"]],
  ["features/dashboard/LivingHome.tsx", ["product/types"]],
  ["features/dashboard/HomeCarousel.tsx", ["context", "layout/AppShell", "layout/ArrivalOverlay", "layout/LivingWelcome",
    "layout/useShowcase", "layout/useSwipe", "product/ObjectViews", "product/types"]],
  ["features/dashboard/homePresentation.ts", ["product/presentation", "product/types"]],
  ["features/gardens/GardenDetailPage.tsx", ["layout/AppShell", "product/ObjectViews", "primitives/Tabs"]],
  ["features/gardens/SystemCard.tsx", ["product/ObjectViews"]],
  ["features/nodes/DetailViews.tsx", ["product/ObjectViews"]],
  ["features/nodes/DetailSections.tsx", ["product/MeasurementCard", "product/types"]],
  ["features/nodes/NodeDetailPage.tsx", ["layout/AppShell", "product/ObjectViews", "product/livingCircuit", "context"]],
  ["features/illustrations/Illustration.tsx", ["primitives/Choice", "primitives/Dialog", "primitives/Button", "primitives/StateNotice", "layout/useSwipe"]],
  ["features/nodes/NodeInventoryPage.tsx", ["primitives/Button", "primitives/Choice", "primitives/Field", "primitives/StateNotice", "context", "product/HardwareCard", "product/HardwareStatus", "product/SchematicArt"]],
  ["features/nodes/HardwareHeader.tsx", ["primitives/Button"]],
  ["features/nodes/workshopModel.ts", ["product/HardwareStatus"]],
  ["features/firmware/FirmwareLibrary.tsx", ["primitives/Button"]],
  ["features/firmware/FirmwareOperations.tsx", ["primitives/Button", "primitives/StateNotice", "product/HardwareStatus"]],
  ["features/firmware/FirmwarePage.tsx", ["primitives/Button", "primitives/StateNotice", "product/HardwareStatus"]],
  ["features/firmware/FirmwarePrimitives.tsx", ["primitives/buttonClass"]],
  ["features/firmware/UploadPage.tsx", ["primitives/Button", "primitives/Field", "primitives/StateNotice"]],
  ["features/firmware/UsbInstall.tsx", ["primitives/Button", "primitives/StateNotice"]],
  ["features/firmware/firmwareModel.ts", ["product/HardwareStatus"]],
  ["features/nodes/ReadingsTab.tsx", ["product/MeasurementBoard", "base.css"]],
  ["features/nodes/measurementBoard.ts", ["product/MeasurementBoard", "product/types"]],
  ["features/nodes/measurementHistory.ts", ["product/types"]],
]);
const boardModules = new Set([
  "product/Setup", "product/setup.css",
  "DesignSystemRoot", "tokens.css", "context", "foundations",
  "layout/AppShell", "layout/Brand", "layout/AttentionPanel", "layout/ArrivalOverlay", "layout/LivingWelcome", "layout/layout.css",
  "layout/useShowcase", "layout/useSwipe", "primitives/Tabs", "primitives/Dialog", "primitives/Button",
  "product/HardwareCard", "product/HardwareStatus",
  "product/ObjectViews", "product/SchematicArt", "product/livingCircuit",
  "base.css", "layout/clearance", "primitives/primitives.css", "primitives/Choice",
  "primitives/Disclosure", "primitives/Field", "primitives/StateNotice", "primitives/buttonClass",
  "product/MeasurementBoard", "product/MeasurementCard", "product/Assessment", "product/Instruments",
  "product/HistoryChart", "product/CompareChart", "product/types", "product/presentation", "product/product.css",
]);
function checkEdges(file, source) {
  const rel = path.relative(src, file);
  const inDs = file.startsWith(dsDir + path.sep);
  const boardFile = inDs && boardModules.has(path.relative(dsDir, file).replace(/\.tsx?$/, ""));
  if (fixturePath.test(rel) || markers.test(source)) problems.push(`${rel}: simulation code in src`);
  for (const spec of imports(source, rel)) {
    const [id] = spec.split(/[?#]/);
    if (fixturePath.test(id) || /(^|\/)(reference|world|simulation)([/.]|$)/i.test(id)) problems.push(`${rel}: simulation import (${spec})`);
    if (!id.startsWith(".") && !id.startsWith("/")) {
      if (boardFile && !["react", "lucide-react", "recharts"].includes(id)) problems.push(`${rel}: unexpected board dependency (${spec})`);
      continue;
    }
    const target = id.startsWith("/") ? path.join(root, id) : path.resolve(path.dirname(file), id);
    if (!target.startsWith(src + path.sep)) problems.push(`${rel}: import outside src (${spec})`);
    if (target.startsWith(dsDir + path.sep) || target === dsDir) {
      const module = path.relative(dsDir, target);
      if (!inDs && !boardImports.get(rel)?.includes(module)) problems.push(`${rel}: unapproved production import (${spec})`);
      if (boardFile && (!boardModules.has(module) || (rel.startsWith("design-system/product/") && module.startsWith("layout/") && module !== "layout/clearance"))) problems.push(`${rel}: outside measurement components (${spec})`);
    } else if (inDs) {
      const tokenBridge = file === path.join(dsDir, "tokens.css") && spec === "../styles/tokens.css";
      const allowed = boardFile ? (target === shared[0] && rel === "design-system/primitives/Choice.tsx")
        || (target === shared[1] && rel === "design-system/primitives/Dialog.tsx") : shared.includes(target);
      if (!tokenBridge && !allowed) problems.push(`${rel}: design system imports outside itself (${spec})`);
    }
  }
}

const reader = "features/nodes/ReadingsTab.tsx";
const board = "design-system/product/MeasurementBoard.tsx";
for (const [file, code, allowed] of [
  [reader, 'import { MeasurementBoard } from "../../design-system/product/MeasurementBoard"', true],
  [reader, 'import "../../design-system/base.css"', true],
  [board, 'import { CompareChart } from "./CompareChart"', true],
  [reader, 'import("../../design-system/product/Setup")', false],
  ["features/firmware/FirmwarePage.tsx", 'import("../../design-system/product/Setup")', false],
  ["features/firmware/FirmwarePage.tsx", 'import("../../../reference/manage/screens/Firmware")', false],
  ["helper.ts", 'export * from "./design-system/product/MeasurementBoard"', false],
  [board, 'export * from "../layout/AppShell"', false],
  [board, 'import("../../../reference/daily/world")', false],
  ["helper.ts", 'import("/reference/manage/rulePort?raw")', false],
  ["helper.ts", 'import("./api/__fixtures__/telemetry.json")', false],
  ["helper.ts", 'import("./simulation")', false],
  ["helper.ts", 'import(name)', false],
  ["helper.ts", 'import.meta.glob("./**/*")', false],
  ["design-system/product/product.css", '@import "../layout/shell.css"', false],
]) {
  checkEdges(path.join(src, file), code);
  assert.equal(problems.splice(0).length === 0, allowed, file + " " + code);
}
const files = await walk(src);
for (const file of files) checkEdges(file, await read(file));

const dsSource = (await Promise.all((await walk(dsDir)).map(read))).join("\n");
assert.doesNotMatch(dsSource, /\bfetch\(|\/api\/|WebSocket|useQuery/, "the design system performs no data access");

const indexHtml = await read(path.join(root, "index.html"));
const viteConfig = await read(path.join(root, "vite.config.ts"));
assert.doesNotMatch(indexHtml + viteConfig, /reference|design-system|ATTENTION_RULE_FIXTURES|rulePort|fixture/, "production entry does not reach the gallery");

// CI builds before running test:* scripts. Include split chunks and the
// shipped HTML, and distinguish a source-only local check.
const dist = path.join(root, "dist");
let bundle = "dist absent, source only";
if (existsSync(dist)) {
  const output = await walk(dist, /\.(?:html|[cm]?js|css|json)$/);
  assert.ok(output.includes(path.join(dist, "index.html")) && output.some(f => f.endsWith(".js")), "incomplete production build");
  for (const file of output) {
    const rel = path.relative(root, file);
    const content = await read(file);
    if (markers.test(content) || /ATTENTION_RULE_FIXTURES|reference\/manage\/|rulePort\.ts|reference\/fixtures\//.test(content)) {
      problems.push(`${rel}: simulation marker in production build`);
    }
  }
  bundle = `${output.length} production text assets scanned`;
}
assert.deepEqual(problems, [], problems.join("\n"));

console.log(`PASS test-ds-v2-isolation (${files.length} src files scanned; ${bundle})`);
