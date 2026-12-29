/**
 * P3-R1 targeted mutation check (not a CI test).
 *
 * Re-introduces each reviewed defect, one at a time, into a scratch copy of
 * the frontend and expects `scripts/test-ds-v2-first-r1.mjs` to FAIL; the
 * unmutated copy must PASS. Proves the regression checks exercise the
 * defective transitions rather than equivalent happy paths.
 *
 *   node scripts/ds-v2-first-r1-mutations.mjs <scratch-dir> [results.json]
 *
 * Nothing in the working tree is changed: the copy lives in <scratch-dir>
 * and shares node_modules by symlink.
 */
import { execFileSync } from "node:child_process";
import { cp, mkdir, readFile, readdir, rm, symlink, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = fileURLToPath(new URL("..", import.meta.url));
const [scratch, out] = process.argv.slice(2);
if (!scratch) throw new Error("usage: ds-v2-first-r1-mutations.mjs <scratch-dir> [results.json]");
const copy = path.join(path.resolve(scratch), "frontend");

/** [finding, label, file, defective-replacement pairs]. Each is the reviewed defect, re-introduced. */
const MUTATIONS = [
  ["F1", "plan reused after the planner input changed", "reference/first/model/guard.ts", [["draft.plan && draft.plan.input === planInput(draft, state) ? draft.plan : null", "draft.plan ?? null"]]],
  ["F1", "fixture lookup ignores the board identity source", "reference/first/fixtures/planner.ts", [[" || entry.board_identity_source !== board.source", ""]]],
  ["F1", "Apply accepts a stale expected fingerprint", "reference/first/hub.ts", [["current.plan.plan_fingerprint !== sensors.expectedFingerprint", "false"]]],
  ["F2", "flash evidence reused across path and board", "reference/first/model/hardware.ts", [["record.path !== draft.path || record.board !== draft.flashBoard", "false"]]],
  ["F2", "flash fixture chosen regardless of path and board", "reference/first/hub.ts", [["f.path === request.path && f.board === request.board && ", ""]]],
  ["F2", "flash answer alone taken as a verified match", "reference/first/model/hardware.ts", [["!!node && (node.announcedSeq ?? 0) > record.seq && node.board.profileId === record.board", "!!id"]]],
  ["F3", "final check completes without its explicit confirmation", "reference/first/model/wiring.ts", [["    && review.checksConfirmed\n", ""]]],
  ["F3", "cached discovery counts as post-power evidence", "reference/first/model/wiring.ts", [["a.nodeId === review.nodeId && a.seq > review.powerMarker", "a.nodeId === review.nodeId"]]],
  ["F4", "BME280 identified by shape, labels and voltage", "reference/first/model/resolve.ts", [["r.identification && alike.length === 0", "r.identification"]]],
  ["F4", "BME280 claimable against a reported BMP280", "reference/first/model/resolve.ts", [["  if (contradictingEvidence(r, evidence)) return [];\n", ""]]],
  ["F4", "null supply rendered as a confirmation", "reference/first/model/resolve.ts", [["  if (r.supply_rail === null) return [];\n", ""]]],
  ["F4", "optional terminals and aliases dropped from the shared view", "reference/first/model/wiring.ts", [["optional: !t.required,", "optional: false,"]]],
  ["F5", "reconciliation sees active attempts only", "reference/first/hub.ts", [["o.attempt.nodeId === nodeId && o.submission.requestKey === requestKey", "o.attempt.nodeId === nodeId && !isTerminalOp(o, state)"]]],
  ["F5", "reopened Review submits again", "reference/first/screens/Review.tsx", [["const mayStart = (gate.kind === \"start\" || gate.kind === \"again\") && !!content;", "const mayStart = true;"]]],
  ["F5", "re-applying resets measurement state", "reference/first/hub.ts", [["const prior = new Map(node.channels.map((c) => [`${c.instanceKey}|${c.id}`, c]));", "const prior = new Map<string, InstallChannel>();"]]],
  ["F6", "cmd_ack manufactured without a qualifying source", "reference/first/model/apply.ts", [["if (appliedThis && read.config.confirmation_source === \"cmd_ack\" && c.ack_status === \"applied\")", "if (appliedThis)"]]],
  ["F6", "command identity not validated", "reference/first/model/apply.ts", [["return !!c && c.command_id === attempt.commandId && c.config_version === attempt.configVersion && c.generation === attempt.generation;", "return !!c;"]]],
  ["F6", "old registration's script defines the current state", "reference/first/hub.ts", [["generation_id: node.generation,", "generation_id: authored.config.generation_id,"], ["node: { provisioning_state: node.provisioning, registration_generation: node.generation },", "node: authored.node,"]]],
  ["F7", "reduction in never-reported channels rewards (the reviewed rule)", "reference/first/model/firstData.ts", [
    ["const firstReading = p.kind === \"reading\" && before.expected > 0 && !hadData && before.channels[p.channelId!] !== undefined && !qualifyingData(before.channels[p.channelId!]) && qualifyingData(channelNow);", "const firstReading = p.kind === \"reading\" && before.expected > 0 && before.neverReported === before.expected && now.neverReported < now.expected;"],
    ["if (ev.type === \"sensor_reading\" && ev.channelId) pending", "if (ev.type === \"sensor_reading\") pending"],
    ["!s.attributed.includes(ev.nodeId) || !ev.changedState", "!s.attributed.includes(ev.nodeId)"],
  ]],
  ["F7", "a new node makes the whole populated Garden wait", "reference/first/fixtures/installWorld.ts", [["if (channels.every((c) => c.data.state === \"never_reported\")) {", "if (channels.some((c) => c.data.state === \"never_reported\")) {"]]],
  ["F8", "adapter accepts installation changes in the demo", "reference/first/hub.ts", [["  if (state.context !== \"demo\") return false;\n", "  return false;\n"]]],
  ["F8", "setup routes open in the demo context", "reference/first/FirstExperience.tsx", [["if (demo && (route.page === \"start\" || route.page === \"start_garden\" || route.page === \"setup\")) {", "if (false) {"]]],
  ["F9", "answers from an earlier scenario accepted", "reference/first/model/bootstrap.ts", [["  if (from !== s.scenarioId) return s;\n", ""]]],
  ["F9", "Bootstrap keeps its session across scenarios", "reference/first/FirstExperience.tsx", [["<BootstrapScreen key={first.bootstrap} ", "<BootstrapScreen "]]],
];

async function fresh() {
  await rm(copy, { recursive: true, force: true });
  await mkdir(copy, { recursive: true });
  for (const entry of await readdir(here)) {
    if (entry === "node_modules" || entry === "dist" || entry.startsWith(".")) continue;
    await cp(path.join(here, entry), path.join(copy, entry), { recursive: true });
  }
  await symlink(path.join(here, "node_modules"), path.join(copy, "node_modules"));
}
function run() {
  try {
    execFileSync(process.execPath, ["scripts/test-ds-v2-first-r1.mjs"], { cwd: copy, stdio: "pipe" });
    return { failed: false, detail: "PASS" };
  } catch (e) {
    const text = `${e.stdout ?? ""}${e.stderr ?? ""}`;
    // Only a failed assertion counts as caught; a build or import error proves nothing.
    const assertion = text.match(/AssertionError[^\n]*: ([^\n]*)/)?.[1];
    return { failed: !!assertion, detail: (assertion ?? `not an assertion: ${text.split("\n").find((l) => /Error/.test(l)) ?? "failed"}`).slice(0, 200), crashed: !assertion };
  }
}

const results = [];
await fresh();
const base = run();
results.push({ finding: "-", mutation: "none (corrected tree)", expected: "PASS", ok: !base.failed && !base.crashed, detail: base.detail });
for (const [finding, label, file, pairs] of MUTATIONS) {
  await fresh();
  const target = path.join(copy, file);
  let text = await readFile(target, "utf8");
  for (const [from, to] of pairs) {
    if (!text.includes(from)) throw new Error(`${finding} ${label}: anchor not found in ${file}`);
    text = text.replace(from, to);
  }
  await writeFile(target, text);
  const r = run();
  results.push({ finding, mutation: label, file, expected: "FAIL", ok: r.failed, detail: r.detail });
}
await rm(copy, { recursive: true, force: true });
const caught = results.filter((r) => r.expected === "FAIL" && r.ok).length;
const total = results.filter((r) => r.expected === "FAIL").length;
for (const r of results) console.log(`${r.ok ? "✓" : "✗"} ${r.finding} ${r.mutation} → ${r.detail}`);
const baseOk = !base.failed && !base.crashed;
console.log(`${!baseOk || caught !== total ? "FAIL" : "PASS"} r1 mutations: ${caught}/${total} caught, corrected tree ${baseOk ? "passes" : "FAILS"}`);
if (out) await writeFile(out, `${JSON.stringify({ generatedAt: new Date().toISOString(), caught, total, results }, null, 2)}\n`);
process.exit(!baseOk || caught !== total ? 1 : 0);
