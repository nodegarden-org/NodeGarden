/**
 * P3-R2 targeted mutation check (not a CI test).
 *
 * Re-introduces each defect the independent R1 recheck reproduced (F4, F5,
 * F7), one at a time, into a scratch copy of the frontend and expects
 * `scripts/test-ds-v2-first-r2.mjs` to FAIL on an assertion; the
 * unmutated copy must PASS. Targeted, not an exhaustive campaign.
 *
 *   node scripts/ds-v2-first-r2-mutations.mjs <scratch-dir> [results.json]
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
if (!scratch) throw new Error("usage: ds-v2-first-r2-mutations.mjs <scratch-dir> [results.json]");
const copy = path.join(path.resolve(scratch), "frontend");

/** [finding, label, file, defective-replacement pairs]. Each re-introduces the R1 behaviour. */
const MUTATIONS = [
  ["F4", "checks bound by wording only, model not named (R1)", "reference/first/model/resolve.ts", [
    ["const named = claim.method === \"exact_reference\" ? [claim.manufacturer, claim.model] : claim.method === \"visual_match\" ? [claim.visualProfile] : [];", "const named: string[] = [];"],
    ["...identityChecks(r, claim.method, modelName(claim)).map(", "...identityChecks(r, claim.method).map("],
  ]],
  ["F4", "Check again and confirmation keep earlier ticks", "reference/first/model/resolve.ts", [
    ["checked: s.checked.filter((id) => serialOf(id) !== target.serial)", "checked: s.checked"],
    ["checked: s.checked.filter((id) => serialOf(id) !== target.serial)", "checked: s.checked"],
  ]],
  ["F4", "evidence not bound to the physical instance", "reference/first/model/resolve.ts", [["[i.serial, \"identity\"", "[0, \"identity\""], ["[i.serial, \"breakout\"", "[0, \"breakout\""]]],
  ["F4", "confirmations not revalidated against current evidence", "reference/first/model/resolve.ts", [["  if (s.instances.every((i) => !i.match || matchHolds(i, evidence))) return s;", "  return s;"]]],
  ["F5", "a final outcome blocks every edited configuration (R1)", "reference/first/model/submission.ts", [["const edited = draftKey !== null && applied !== null && draftKey !== applied;", "const edited = false;"]]],
  ["F5", "recovered config_pending attempt not associated (R1)", "reference/first/model/submission.ts", [["  if (result.status === 409 && result.error === \"config_pending\") return { key: requestKey, commandId: result.active.commandId };\n", ""]]],
  ["F5", "attempt's configuration identity not recorded by the hub", "reference/first/hub.ts", [["configKey: configIdentity(submission),", "configKey: \"\","]]],
  ["F5", "plan fingerprint taken as configuration identity", "reference/first/model/submission.ts", [["{ fingerprint: c.sensors.expectedFingerprint, request: [...c.sensors.request].sort((a, b) => a.instance_key.localeCompare(b.instance_key)) }", "{ fingerprint: c.sensors.expectedFingerprint }"]]],
  ["F7", "no contact does not block waiting", "reference/first/fixtures/installWorld.ts", [["  if (noContact) return { kind: \"no_contact\", node: noContact };\n", ""]]],
  ["F7", "unknown applied configuration does not block waiting", "reference/first/fixtures/installWorld.ts", [["  if (unknownCoverage) return { kind: \"coverage_unknown\", node: unknownCoverage };\n", ""]]],
  ["F7", "waiting scope limited to set-up nodes (R1)", "reference/first/fixtures/installWorld.ts", [["const scope = Object.values(installation.nodes).filter((n) => n.gardenId === g.id);", "const scope = gardenNodes;"]]],
  ["F7", "absence of readings alone establishes waiting (R1 rule)", "reference/first/fixtures/installWorld.ts", [["    const block = waitingBlock(nodes);", "    const block = null;"], ["const nodeWaits = (n: InstallNode) => waitingBlock([n]) === null;", "const nodeWaits = (_n: InstallNode) => true;"]]],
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
    execFileSync(process.execPath, ["scripts/test-ds-v2-first-r2.mjs"], { cwd: copy, stdio: "pipe" });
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
console.log(`${!baseOk || caught !== total ? "FAIL" : "PASS"} r2 mutations: ${caught}/${total} caught, corrected tree ${baseOk ? "passes" : "FAILS"}`);
if (out) await writeFile(out, `${JSON.stringify({ generatedAt: new Date().toISOString(), caught, total, results }, null, 2)}\n`);
process.exit(!baseOk || caught !== total ? 1 : 0);
