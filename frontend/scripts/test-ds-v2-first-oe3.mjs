/**
 * Design System v2 — P3 owner experience revision 3 (OE3): contract for
 * the model changes behind the redesigned Find your node, Meet your node
 * and Select & Resolve. Runs without a browser (CI), on the real modules
 * of the reference. The interaction itself is covered by the focused
 * browser evidence (scripts/ds-v2-first-oe3-evidence.mjs, and
 * scripts/ds-v2-first-oe3-refinement-evidence.mjs for the visual refinement,
 * scripts/ds-v2-first-oe3-sensor-evidence.mjs for the final Sensor Interaction).
 *
 *  B  Board selection shows only catalog profiles; art never identifies.
 *  I  A board is confirmed once: by the person before a VERIFIED install,
 *     or by the person on Meet; never by an unlinked install or a stale one.
 *  S  Selecting a measurement is intent: it may PROPOSE the only supported,
 *     uncontradicted candidate and reuse a physical sensor; it confirms
 *     nothing new and leaves wiring blocked until confirmation.
 *  L  Wire colours are never printed labels and never a check.
 *  W  The workspace layout shows every catalog measurement exactly once.
 *  V  Visual refinement: Board Focus cues and "More options" come only
 *     from catalog facts; chip-named sensors (DS18B20) carry their chip name.
 *  F  Final sensor interaction: the claim follows from the node's evidence,
 *     one confirmation answers exactly the presented claims (bound to
 *     instance, model, method and chip reports), chip-only detection never
 *     resolves a sensor, and only detection that leaves nothing to confirm
 *     does (a documented model-level case: no catalog recipe qualifies).
 *  H  P3-OE4 Guided Wiring & Review: a chip-identified sensor waits only for
 *     its board compatibility, collected in preparation before any plan;
 *     materials, orientation and inspection come from the plan only (wire
 *     colours never aliases); one bound attestation; a correction
 *     invalidates the check and power-up; the Full-plan path is distinct
 *     and skips nothing; Review shows physical instances and the interval.
 *  I  P3-OE5 Completion: the notification copy names one node, never a
 *     "live" Garden, and keeps raw signals raw; the completion's first-data
 *     line promises nothing it can't see; the completion composition keeps
 *     every technical fact behind its disclosure; the reward's live region
 *     exists before its message; populated Gardens lose the permanent
 *     Add-a-node action while empty Gardens keep a contextual one.
 *     Browser evidence: scripts/ds-v2-first-oe4-evidence.mjs.
 *  L  P3-OE7 Living Apply & Recovery: every apply view uses the one
 *     completion composition; tone is the operation (green only after a
 *     qualified success); an action that starts a new attempt is offered
 *     only where the view allows one; nothing to press while the hub works,
 *     retries or the outcome is unknown; leaving is offered only once a
 *     persistent command exists; history is marked historical; the
 *     reference outcome control never touches a running setup.
 *     Browser evidence: scripts/ds-v2-first-oe7-evidence.mjs.
 */
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const stubStyles = {
  name: "stub-styles",
  enforce: "pre",
  resolveId: (id) => (id.endsWith(".css") ? "\0stub-styles.js" : null),
  load: (id) => (id === "\0stub-styles.js" ? "export default {};" : null),
};
const importModule = async (rel) =>
  (await runnerImport(fileURLToPath(new URL(rel, import.meta.url)), { root, plugins: [stubStyles] })).module;

let checks = 0;
const ok = (cond, msg) => { assert.ok(cond, msg); checks += 1; };
const eq = (a, b, msg) => { assert.deepEqual(a, b, msg); checks += 1; };

const R = await importModule("../reference/first/model/resolve.ts");
const guard = await importModule("../reference/first/model/guard.ts");
const boards = await importModule("../reference/first/model/boards.ts");
const measure = await importModule("../reference/first/model/measure.ts");
const session = await importModule("../reference/first/session.ts");
const catalog = await importModule("../reference/first/fixtures/catalog.ts");
const discovery = await importModule("../reference/first/fixtures/discovery.ts");
const { hub } = await importModule("../reference/first/hub.ts");

const BME = "air_bme280_compatible";
const NONE = { i2c: [], onewire: {} };
const BOSCH = { i2c: ["bme280"], onewire: {} };
const BMP = { i2c: ["bmp280"], onewire: {} };
const tickAll = (s, list) => list.reduce((x, c) => R.setCheck(x, c.id, true), s);

/* ---------- B · Board selection from the catalog ---------- */
{
  const { prominent, more } = boards.boardChoices();
  const ids = [...prominent, ...more].map((b) => b.id).sort();
  eq(ids, Object.keys(discovery.BOARD_PROFILES).sort(), "every catalog profile offered exactly once, nothing invented");
  eq(prominent.map((b) => b.id), ["bp_devkit30", "bp_devkit38", "bp_esp32cam", "bp_firebeetle"], "preferred families first");
  ok(prominent.every((b) => b.name === discovery.BOARD_PROFILES[b.id].name), "tiles name the catalog profile");
  ok(boards.boardTile("bp_esp32cam").traits.some((t) => /aren't planned/.test(t)) && !boards.boardTile("bp_devkit30").traits.some((t) => /aren't planned/.test(t)), "capability restrictions come from the catalog profile");
  eq(boards.boardArt(null), "node_generic", "an unreported board gets the generic art");
  ok(boards.boardTile("bp_devkit38").identify.some((t) => /19 on each side/.test(t)), "pin-count hint derived from the catalog name");
}

/* ---------- I · Board identity confirmed once, with evidence ---------- */
{
  const draftFor = (path, board, seq, nodeId) => ({ ...session.newDraft(), path, flashBoard: board, flashConsent: true, flashSeq: seq, nodeId });
  hub.reset({ hardware: "hub_usb", apply: "immediate", installation: "first_run" });
  const rec = hub.simulateFlash({ path: "hub_usb", board: "bp_devkit30" });
  let d = draftFor("hub_usb", "bp_devkit30", rec.seq, "B4E62D");
  eq(guard.boardConfirmation(d, hub.get()), "install", "verified install of the confirmed board: confirmed, not asked again");
  ok(!guard.meetComplete({ ...d, name: "N", gardenId: hub.createGarden("G") }, hub.get()).some((m) => /board/i.test(m)), "Meet asks nothing more about the board");
  eq(guard.boardConfirmation({ ...d, flashBoard: "bp_devkit38" }, hub.get()), null, "another selected board: the install no longer confirms it");
  eq(guard.boardConfirmation({ ...d, flashSeq: null }, hub.get()), null, "a draft without this install: not confirmed");
  hub.confirmBoard("B4E62D", "bp_devkit38");
  eq(guard.boardConfirmation(d, hub.get()), null, "board changed on the hub since the install: needs the person again");
  eq(guard.boardConfirmation({ ...d, boardChecked: true }, hub.get()), "person", "…which the person's check answers");

  hub.reset({ hardware: "browser_usb", apply: "immediate", installation: "first_run" });
  const b = hub.simulateFlash({ path: "browser_usb", board: "bp_devkit30" });
  eq(guard.boardConfirmation(draftFor("browser_usb", "bp_devkit30", b.seq, "7C11A9"), hub.get()), null, "unlinked browser install: the person still confirms the board");

  hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
  eq(guard.boardConfirmation({ ...session.newDraft(), path: "running", nodeId: "90A1C4" }, hub.get()), null, "running node: not confirmed until the person checks");
  hub.reset({ hardware: "unknown_board", apply: "immediate", installation: "first_run" });
  eq(guard.boardConfirmation({ ...session.newDraft(), path: "running", nodeId: "6E3B91", boardChecked: true }, hub.get()), null, "unknown board: no confirmation without a board");
}

/* ---------- S · Selecting is intent ---------- */
{
  let r = R.selectMeasurement(R.emptyResolution(), "humidity", NONE);
  eq(r.choices.humidity.status, "proposed", "single supported candidate: proposed");
  ok(r.instances.length === 1 && r.instances[0].match === null, "…as an unconfirmed physical instance");
  ok(!R.resolutionComplete(r).complete, "a proposal never unblocks wiring");
  r = R.selectMeasurement(r, "air_temperature", NONE);
  eq(r.instances.length, 1, "a second output of the same recipe reuses the one physical sensor");
  eq(R.selectMeasurement(r, "air_temperature", NONE), r, "selecting a selected measurement changes nothing");
  const key = `${BME}#1`;
  const claim = { method: "exact_reference", manufacturer: catalog.recipe(BME).reference_hardware[0].manufacturer, model: catalog.recipe(BME).reference_hardware[0].model };
  r = R.confirmInstance(tickAll(r, R.requiredChecks(r, key, claim, NONE)), key, claim, NONE);
  eq([r.choices.humidity.status, r.choices.air_temperature.status], ["confirmed", "confirmed"], "one confirmation answers both outputs of that sensor");
  r = R.selectMeasurement(r, "air_pressure", NONE);
  eq(r.choices.air_pressure.status, "confirmed", "a further output reuses the already confirmed sensor (no repeated confirmation)");
  eq(r.instances.length, 1, "…still one physical sensor");
  const ec = R.selectMeasurement(R.emptyResolution(), "ec", NONE);
  eq([ec.choices.ec.status, ec.instances.length], ["unresolved", 0], "several candidates: nothing proposed");
  const bmp = R.selectMeasurement(R.seedFromDiscovery(R.emptyResolution(), "n", BMP), "humidity", BMP);
  eq([bmp.choices.humidity.status, bmp.choices.humidity.instanceKeys.length], ["unresolved", 0], "a contradicting chip report: no BME280 proposed for humidity");
  const two = R.proposeRecipe(R.selectMeasurement(R.emptyResolution(), "soil_moisture", NONE), "soil_moisture", "soil_capacitive_v12_compatible", true);
  eq(two.choices.soil_moisture.instanceKeys.length, 2, "another physical probe is a separate instance, never merged");
}

/* ---------- L · Wire colours are not printed labels ---------- */
{
  const ds = catalog.recipe("water_temp_ds18b20_3wire");
  eq(R.patternKind("red / black / yellow"), "wire_colours", "colour list recognised");
  eq(R.patternKind("VCC GND SCL SDA"), "printed", "printed labels recognised");
  eq(R.patternKind("two wires, unmarked"), "unmarked", "unmarked wires recognised");
  ok(!R.breakoutChecks(ds).some((c) => /\b(red|black|yellow)\b/i.test(c)), "no check built from wire colours");
  ok(/aren't printed labels/.test(R.wireColourNote(ds)), "wire colours stated as non-identifying");
  eq(R.printedLabels(ds), [], "DS18B20 has no printed labels in the catalog");
  ok(R.breakoutChecks(catalog.recipe(BME)).some((c) => /printed labels read VCC GND SCL SDA/.test(c)), "printed labels still checked where printed");
  ok(R.breakoutChecks(catalog.recipe("level_float_switch_2wire")).some((c) => /two wires, unmarked/.test(c)), "unmarked wires still stated as such");
}

/* ---------- W · Workspace layout ---------- */
{
  const all = catalog.MEASUREMENTS.map((m) => m.measurement);
  const flat = (l) => [...l.common, ...l.explore.flatMap((g) => g.measurements)];
  for (const pinned of [[], ["air_pressure"], ["air_pressure", "soil_moisture", "water_level_switch"]]) {
    const l = measure.workspaceLayout(pinned);
    eq(flat(l).slice().sort(), all.slice().sort(), `every catalog measurement exactly once (pinned ${pinned.join(",") || "none"})`);
    ok(pinned.every((m) => l.common.includes(m)), "pinned measurements up front");
  }
  ok(catalog.MEASUREMENTS.filter((m) => m.tier === "primary").every((m) => measure.workspaceLayout([]).common.includes(m.measurement)), "common measurements up front");
  eq(measure.groupOf("unheard_of"), "Other measurements", "an ungrouped future measurement still has a place");
  const seeded = R.seedFromDiscovery(R.emptyResolution(), "n", BOSCH);
  eq(measure.selectedBeyondCommon(seeded), ["air_pressure"], "a suggested less-common measurement is kept visible");
  eq(measure.hardwareState(seeded, "humidity"), { kind: "suggested", name: "BME280" }, "suggested, not confirmed");
}

/* ---------- V · Visual refinement: Board Focus cues and sensor names from the catalog ---------- */
{
  const d30 = boards.boardTile("bp_devkit30");
  eq(d30.cues.map((c) => c.kind), ["name", "pins"], "DevKit 30-pin: name and pin-count cues only");
  ok(d30.cues[1].text === "15 pins on each side", "pin cue derived from the catalog name (final polish: concise)");
  ok(boards.boardTile("bp_esp32cam").cues.some((c) => c.kind === "camera") && !boards.boardTile("bp_firebeetle").cues.some((c) => c.kind !== "name"), "camera cue only for camera profiles; no invented cue where the catalog says nothing");
  for (const id of Object.keys(discovery.BOARD_PROFILES)) {
    const t = boards.boardTile(id);
    // Final polish: the cue says what to check; the full name (the heading) and where to find it live in the help.
    ok(t.cues[0].text === "Check the model name" && !t.cues.some((c) => c.text.includes(discovery.BOARD_PROFILES[id].name)) && t.identify[0].includes(discovery.BOARD_PROFILES[id].name) && /packaging|listing/.test(t.identify[0]) && t.identify.some((x) => x.includes(discovery.BOARD_PROFILES[id].layout)), `${id}: concise cue; name, where to find it and layout in the help`);
  }
  const { prominent, more } = boards.boardChoices();
  eq(prominent.length + more.length, Object.keys(discovery.BOARD_PROFILES).length, "More options lists exactly the catalog's remaining profiles (none invented)");
  eq(measure.shortName(catalog.recipe("water_temp_ds18b20_3wire")), "DS18B20", "DS18B20 named by its chip");
  eq(measure.shortName(catalog.recipe("soil_capacitive_v12_compatible")), "Soil moisture sensor", "unnamed analog parts keep their plain label");
  eq(measure.shortName(catalog.recipe("ph_gravity_v2_compatible")), "pH probe", "analog pH keeps its plain label");
}

/* ---------- F · Final sensor interaction: one deliberate confirmation ---------- */
{
  const DS = "water_temp_ds18b20_3wire";
  const LIGHT = "light_bh1750_compatible";
  const EC_B = "ec_budget_tds_analog_compatible";
  const EC_K = "ec_bnc_k1_analog_compatible";
  const FIRMWARE_EMPTY = { i2c: [], onewire: { ds18b20: [] } };
  const ids = (s, key, claim, ev) => R.requiredChecks(s, key, claim, ev).map((c) => c.id);

  // The claim follows from the node's evidence; nobody picks a method.
  eq(R.confirmationClaim(catalog.recipe(BME), BOSCH), { method: "auto_detected" }, "BME280 chip reported: identity from detection");
  eq(R.confirmationClaim(catalog.recipe(BME), NONE), { method: "exact_reference", manufacturer: "Bosch Sensortec", model: "BME280" }, "no report, a look-alike exists: the named model");
  eq(R.confirmationClaim(catalog.recipe(BME), BMP), null, "a contradicting BMP280 report: nothing to confirm a BME280 with");
  eq(R.confirmationClaim(catalog.recipe(DS), NONE).method, "visual_match", "DS18B20 (never chip-reported): the catalog's visual identification");
  eq(R.confirmationClaim(catalog.recipe(LIGHT), NONE).method, "visual_match", "BH1750 (bus presence only, never reported): visual");
  eq(R.confirmationClaim(catalog.recipe("air_bmp280_detected"), BMP), { method: "auto_detected" }, "a reported BMP280: from detection");

  // Firmware discovery: Bosch chip ID only. An empty OneWire list is no detection.
  eq(R.detectedTypes(FIRMWARE_EMPTY), [], "the firmware's always-empty ds18b20 list detects nothing");
  eq(R.seedFromDiscovery(R.emptyResolution(), "n", FIRMWARE_EMPTY).selected, [], "…and seeds nothing");
  ok(catalog.RECIPES.every((rc) => [NONE, BOSCH, BMP, FIRMWARE_EMPTY].every((ev) => !R.detectionResolves(rc, ev))), "no catalog recipe is resolved by detection alone: chip ID names the chip, not the breakout or supply");

  // Chip-only detection: identity is not asked again; breakout labels and supply remain.
  let s = R.seedFromDiscovery(R.emptyResolution(), "n", BOSCH);
  const key = `${BME}#1`;
  const chipRows = R.requiredChecks(s, key, { method: "auto_detected" }, BOSCH);
  eq(chipRows.map((c) => c.kind), ["labels", "supply"], "chip identified: only printed labels and the 3.3 V supply are presented");
  ok(chipRows.every((c) => c.title && c.detail), "every claim has a short title and explanation");
  ok(!chipRows.some((c) => /powered from|pin\b.*connected|is connected/i.test(c.label)) && /3\.3 V/.test(chipRows[1].label), "supply is compatibility, not a claim about wiring that hasn't happened");
  eq(measure.hardwareAction(s, "humidity", BOSCH), { kind: "detected_pending", name: "BME280" }, "tile: detected, details still to confirm (not resolved)");
  ok(!R.resolutionComplete(s).complete, "chip-only detection never unblocks wiring");

  // One confirmation answers exactly the presented claims.
  const presented = ids(s, key, { method: "auto_detected" }, BOSCH);
  eq(R.confirmPresented(s, key, { method: "auto_detected" }, presented.slice(0, 1), BOSCH), s, "a claim not presented: refused");
  eq(R.confirmPresented(s, key, { method: "auto_detected" }, [...presented, "[\"extra\"]"], BOSCH), s, "a claim presented that isn't needed: refused");
  eq(R.confirmPresented(s, key, { method: "auto_detected" }, presented, NONE), s, "presented against other evidence (detection gone): refused");
  const done = R.confirmPresented(s, key, { method: "auto_detected" }, presented, BOSCH);
  eq([done.choices.air_temperature.status, done.choices.humidity.status, done.choices.air_pressure.status], ["confirmed", "confirmed", "confirmed"], "one confirmed BME280 resolves every selected output it provides");
  eq(done.checked, [], "the confirmation uses its answers up");
  eq(R.plannerRequest(done, {})[0].match_provenance, { match_method: "auto_detected" }, "provenance stays the node's detection");
  eq(measure.hardwareAction(done, "humidity", BOSCH), { kind: "confirmed", name: "BME280", count: 1 }, "tile: confirmed by the person (not 'detected': the person answered the breakout)");
  eq(R.revalidate(done, NONE).instances[0].match, null, "detection later gone: the confirmation no longer holds");
  eq(R.revalidate(done, BMP).choices.humidity.status, "proposed", "contradicting report later: back to unresolved hardware");

  // Bound to model, instance and method.
  let l = R.proposeRecipe(R.toggleMeasurement(R.emptyResolution(), "light"), "light", LIGHT);
  const lk = `${LIGHT}#1`;
  const ROHM = { method: "exact_reference", manufacturer: "ROHM", model: "BH1750FVI" };
  const GY = { method: "exact_reference", manufacturer: "Generic", model: "GY-302 breakout" };
  const vis = R.confirmationClaim(catalog.recipe(LIGHT), NONE);
  eq(R.confirmPresented(l, lk, GY, ids(l, lk, ROHM, NONE), NONE).instances[0].match, null, "rows presented for one model never confirm another");
  eq(R.confirmPresented(l, lk, vis, ids(l, lk, ROHM, NONE), NONE).instances[0].match, null, "…nor another claim");
  const lDone = R.confirmPresented(l, lk, vis, ids(l, lk, vis, NONE), NONE);
  eq([lDone.instances[0].match?.method, lDone.choices.light.status], ["visual_match", "confirmed"], "the claim actually presented confirms");
  const re = R.proposeRecipe(R.toggleMeasurement(R.toggleMeasurement(l, "light"), "light"), "light", LIGHT);
  eq(R.confirmPresented(re, lk, vis, ids(l, lk, vis, NONE), NONE).instances[0].match, null, "rows shown for a removed sensor never confirm the new one with the same key");
  eq(R.confirmPresented(R.proposeRecipe(R.toggleMeasurement(R.emptyResolution(), "light"), "light", LIGHT), lk, { method: "exact_reference", manufacturer: "Generic", model: "BH1750 clone" }, [], NONE).instances[0].match, null, "nothing presented, nothing confirmed");

  // Model change invalidates; two same-type sensors are two confirmations.
  let ec = R.proposeRecipe(R.selectMeasurement(R.emptyResolution(), "ec", NONE), "ec", EC_B);
  const ecv = R.confirmationClaim(catalog.recipe(EC_B), NONE);
  ec = R.confirmPresented(ec, `${EC_B}#1`, ecv, ids(ec, `${EC_B}#1`, ecv, NONE), NONE);
  eq(ec.choices.ec.status, "confirmed", "budget EC probe confirmed");
  const switched = R.proposeRecipe(ec, "ec", EC_K);
  eq([switched.choices.ec.status, switched.instances.map((i) => i.key)], ["proposed", [`${EC_K}#1`]], "another model chosen: the earlier confirmation is gone with its sensor");
  let soil = R.proposeRecipe(R.proposeRecipe(R.toggleMeasurement(R.emptyResolution(), "soil_moisture"), "soil_moisture", "soil_capacitive_v12_compatible"), "soil_moisture", "soil_capacitive_v12_compatible", true);
  const sv = R.confirmationClaim(catalog.recipe("soil_capacitive_v12_compatible"), NONE);
  const SOIL = "soil_capacitive_v12_compatible";
  eq(R.confirmPresented(soil, `${SOIL}#2`, sv, ids(soil, `${SOIL}#1`, sv, NONE), NONE), soil, "probe 1's rows never confirm probe 2");
  soil = R.confirmPresented(soil, `${SOIL}#1`, sv, ids(soil, `${SOIL}#1`, sv, NONE), NONE);
  eq([soil.choices.soil_moisture.status, !!soil.instances[1].match], ["proposed", false], "one of two probes confirmed: still blocked");
  soil = R.confirmPresented(soil, `${SOIL}#2`, sv, ids(soil, `${SOIL}#2`, sv, NONE), NONE);
  eq(soil.choices.soil_moisture.status, "confirmed", "each physical probe confirmed on its own");

  // Model-level case: detection that leaves nothing to confirm (no catalog recipe today).
  // One module graph (catalog, resolve, measure share the catalog instance) holding a TEST-ONLY recipe.
  const dir = mkdtempSync(join(tmpdir(), "ngds-oe3f-"));
  const entry = join(dir, "graph.ts");
  const abs = (rel) => fileURLToPath(new URL(rel, import.meta.url));
  writeFileSync(entry, ["catalog", "resolve", "measure"].map((n, i) => `export * as ${n} from ${JSON.stringify(abs(["../reference/first/fixtures/catalog.ts", "../reference/first/model/resolve.ts", "../reference/first/model/measure.ts"][i]))};`).join("\n"));
  const G = (await runnerImport(entry, { root, plugins: [stubStyles] })).module;
  rmSync(dir, { recursive: true, force: true });
  const TEST = { ...G.catalog.recipe(BME), recipe_id: "test_fully_detected", identification: null, supply_rail: null, match_methods: ["auto_detected"], interpretation: { ...G.catalog.recipe(BME).interpretation, device_type: "testchip" } };
  const CHIP = { i2c: ["testchip"], onewire: {} };
  G.catalog.RECIPES.push(TEST);
  {
    const R = G.resolve;
    const measure = G.measure;
    eq([R.detectionResolves(TEST, CHIP), R.detectionResolves(TEST, NONE)], [true, false], "fully established only on this node's positive report");
    const auto = R.autoResolve(R.proposeRecipe(R.toggleMeasurement(R.emptyResolution(), "air_temperature"), "air_temperature", TEST.recipe_id), CHIP);
    eq([auto.instances[0].match?.method, auto.choices.air_temperature.status], ["auto_detected", "confirmed"], "resolved without any interaction");
    eq(measure.hardwareAction(auto, "air_temperature", CHIP), { kind: "detected", name: measure.shortName(TEST), count: 1 }, "tile: detected, nothing to confirm");
    eq(R.revalidate(auto, NONE).choices.air_temperature.status, "proposed", "report gone: no longer resolved");
    eq(R.autoResolve(R.proposeRecipe(R.toggleMeasurement(R.emptyResolution(), "air_temperature"), "air_temperature", TEST.recipe_id), NONE).instances[0].match, null, "no report: never resolved automatically");
  }
}

/* ---------- G · Final polish: physical sensors, not outputs ---------- */
{
  const SOIL = "soil_capacitive_v12_compatible";
  // Another copy is offered only where every copy takes its own exclusive input; never for shared-bus chips.
  const offered = catalog.RECIPES.filter((r) => measure.additionalInstanceSupport(r)).map((r) => r.recipe_id).sort();
  eq(offered, ["ec_bnc_k1_analog_compatible", "ec_budget_tds_analog_compatible", "level_float_switch_2wire", "ph_gravity_v2_compatible", SOIL, "water_temp_ds18b20_3wire"].sort(), "exclusive-input recipes only");
  ok(!measure.additionalInstanceSupport(catalog.recipe(BME)) && !measure.additionalInstanceSupport(catalog.recipe("light_bh1750_compatible")) && !measure.additionalInstanceSupport(catalog.recipe("air_bmp280_detected")), "I2C chips (fixed addresses) are not offered");
  ok(!measure.additionalInstanceSupport(catalog.recipe("ec_industrial_continuous_unqualified")), "a non-Standard recipe is not offered");

  // Outstanding confirmations count physical instances once, whatever they serve.
  const seeded = R.seedFromDiscovery(R.emptyResolution(), "n", BOSCH);
  const o1 = measure.outstanding(seeded);
  eq([o1.instances.length, o1.instances[0].key, o1.noSensor], [1, `${BME}#1`, []], "one detected BME280 for three outputs: ONE outstanding sensor");
  let s = R.toggleMeasurement(seeded, "ec");
  s = R.selectMeasurement(s, "water_temperature", BOSCH);
  const o2 = measure.outstanding(s);
  eq([o2.instances.map((i) => i.key), o2.noSensor], [[`${BME}#1`, "water_temp_ds18b20_3wire#1"], ["ec"]], "pending sensors and measurements without one, separately");
  const claim = R.confirmationClaim(catalog.recipe(BME), BOSCH);
  s = R.confirmPresented(s, `${BME}#1`, claim, R.requiredChecks(s, `${BME}#1`, claim, BOSCH).map((c) => c.id), BOSCH);
  eq(measure.outstanding(s).instances.map((i) => i.key), ["water_temp_ds18b20_3wire#1"], "one confirmation clears the shared sensor everywhere");
  ok(["air_temperature", "humidity", "air_pressure"].every((m) => s.choices[m].status === "confirmed"), "and resolves all its selected outputs");
  ok(!R.resolutionComplete(s).complete, "wiring still blocked by what is open");

  // A second copy: new identity, nothing copied; cancelling it leaves the first as it was.
  let soil = R.selectMeasurement(R.emptyResolution(), "soil_moisture", NONE);
  const sv = R.confirmationClaim(catalog.recipe(SOIL), NONE);
  soil = R.confirmPresented(soil, `${SOIL}#1`, sv, R.requiredChecks(soil, `${SOIL}#1`, sv, NONE).map((c) => c.id), NONE);
  const first = soil.instances[0];
  const two = R.proposeRecipe(soil, "soil_moisture", SOIL, true);
  const added = two.instances.find((i) => i.key === `${SOIL}#2`);
  ok(added && added.match === null && added.serial !== first.serial, "the added copy is a new physical instance without a match");
  eq(measure.outstanding(two).instances.map((i) => [i.key, i.ordinal, i.copies]), [[`${SOIL}#2`, 2, 2]], "only the new copy is outstanding, named by its position");
  eq(measure.hardwareState(two, "soil_moisture").kind, "suggested", "two copies, one open: not confirmed");
  const cancelled = R.removeInstance(two, `${SOIL}#2`);
  eq([cancelled.instances, cancelled.choices.soil_moisture], [[first], { status: "confirmed", instanceKeys: [`${SOIL}#1`] }], "cancelling the new copy leaves the original identical and confirmed");
  const both = R.confirmPresented(two, `${SOIL}#2`, sv, R.requiredChecks(two, `${SOIL}#2`, sv, NONE).map((c) => c.id), NONE);
  eq(R.plannerRequest(both, {}).map((d) => d.instance_key), [`${SOIL}#1`, `${SOIL}#2`], "two confirmed copies reach the planner as two devices");
  const kept = R.removeInstance(both, `${SOIL}#2`);
  eq(kept.instances[0], first, "removing one copy keeps the other's identity and confirmation");
}

/* ---------- H · P3-OE4 Guided Wiring & Review ---------- */
{
  const React = (await import("react")).default;
  const { renderToStaticMarkup } = await import("react-dom/server");
  const h = React.createElement;
  const ds = await importModule("../src/design-system/index.ts");
  const planner = await importModule("../reference/first/fixtures/planner.ts");
  const wiring = await importModule("../reference/first/model/wiring.ts");
  const review = await importModule("../reference/first/screens/Review.tsx");
  const sub = await importModule("../reference/first/model/submission.ts");
  const F = planner.PLANNER_FIXTURES;
  const DS = "water_temp_ds18b20_3wire";

  // §3: a chip-identified sensor needs only its board compatibility, collected before any plan exists.
  const sel = R.selectMeasurement(R.emptyResolution(), "air_temperature", BOSCH);
  const pend = measure.chipIdentified(sel, BOSCH);
  eq(pend.map((p) => [p.key, p.claim.method]), [[`${BME}#1`, "auto_detected"]], "a BME280 reported by its chip is identified, not yet confirmed");
  ok(pend[0].checks.length > 0 && pend[0].checks.every((c) => c.group === "breakout"), "only breakout compatibility remains to be checked");
  ok(sel.instances[0].match === null && sel.choices.air_temperature.status !== "confirmed", "nothing is confirmed or manufactured by the identification");
  ok(measure.preparationPending(sel, BOSCH), "preparation may open while only compatibility is pending");
  eq(measure.chipIdentified(R.selectMeasurement(R.emptyResolution(), "air_temperature", NONE), NONE), [], "without a chip report nothing is chip-identified");
  ok(!measure.preparationPending(R.selectMeasurement(R.emptyResolution(), "air_temperature", NONE), NONE), "…and preparation stays closed");
  eq(measure.chipIdentified(sel, BMP), [], "a contradicting chip report never identifies a BME280");
  const withDs = R.selectMeasurement(sel, "water_temperature", BOSCH);
  ok(!measure.preparationPending(withDs, BOSCH), "another sensor still to be resolved keeps preparation closed");
  eq(R.plannerRequest(sel, {}), [], "a pending sensor never reaches the planner");
  const done = R.confirmPresented(sel, `${BME}#1`, pend[0].claim, pend[0].checks.map((c) => c.id), BOSCH);
  ok(R.resolutionComplete(done).complete && measure.chipIdentified(done, BOSCH).length === 0, "confirming exactly the presented checks completes it (R1/R2 binding)");
  ok(R.confirmPresented(sel, `${BME}#1`, pend[0].claim, pend[0].checks.slice(1).map((c) => c.id), BOSCH).instances[0].match === null, "a partial answer confirms nothing");

  hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
  const g = hub.createGarden("Kitchen Garden");
  const draft = { ...session.newDraft(), nodeId: "90A1C4", name: "Basil Node", gardenId: g, boardChecked: true, intent: "sensors", resolution: sel };
  ok(guard.wiringPreparation(draft, hub.get()) && guard.guardStep("wiring", draft, hub.get()).ok, "the wiring route opens for preparation only");
  ok(guard.currentPlan(draft, hub.get()) === null, "…with no plan and so no wiring instruction");
  ok(!guard.guardStep("review", draft, hub.get()).ok, "review stays closed");

  // §6: wire colours are hints, never aliases; the person is sent to the documentation.
  const pair = F.pair_bme280_ds18b20.plan;
  const dsDev = pair.devices.find((d) => d.recipe_id === DS);
  const views = dsDev.resolved_terminals.map((t) => wiring.terminalView(dsDev, t));
  ok(views.some((v) => v.wireColours.length > 0), "the DS18B20 plan lists wire colours");
  ok(views.every((v) => v.printedAliases.every((a) => !/^(red|black|yellow|white|blue)$/i.test(a))), "…which are never printed aliases");
  ok(/documentation/.test(wiring.colourCaution(dsDev)) && /don't go by colour alone/.test(wiring.colourCaution(dsDev)), "colour caution points to the documentation");
  ok(wiring.colourHint("Usually the red wire.") && !wiring.colourHint("Printed VCC on most boards."), "colour notes are recognised as hints");
  const bmeDev = pair.devices.find((d) => d.recipe_id === BME);
  eq(wiring.colourCaution(bmeDev), null, "a printed-label breakout gets no colour caution");

  // §5: materials only from the plan.
  const mats = wiring.materials(pair);
  eq(mats.map((m) => m.kind), ["board", "sensor", "sensor", "part", "wires", "shared"], "board, each sensor, the part, wires, the shared function");
  ok(mats[0].name === "ESP32 DevKit" && mats[0].detail === "30-pin", "board named from the plan");
  ok(mats.find((m) => m.kind === "part").art === "part_resistor" && /4\.7/.test(mats.find((m) => m.kind === "part").name), "the resistor the plan names");
  ok(mats.filter((m) => m.kind === "wires" || m.kind === "shared").every((m) => m.quantity === 0), "no wire or connector count invented");
  const multi = wiring.materials(F.multi.plan);
  eq(multi.find((m) => m.id === "sensor:soil_capacitive_v12_compatible").quantity, 2, "copies of one sensor counted, not duplicated");
  ok(!wiring.materials(F["single:air_bme280_compatible:auto_detected"].plan).some((m) => m.kind === "shared" || m.kind === "part"), "no shared point or part where the plan has none");

  // §6: orientation groups.
  const og = wiring.orientationGroups(pair);
  eq(og.map((x) => x.id)[0], "board", "board labels first");
  eq(og[0].terminals.map((t) => t.label).sort(), wiring.boardLabels(pair).slice().sort(), "board group lists exactly the plan's board labels");
  const bmeG = og.find((x) => x.id === `${BME}#1`);
  ok(bmeG.terminals.some((t) => t.optional) && bmeG.terminals.find((t) => t.label === "VCC").aliases.includes("VIN"), "optional terminals and printed aliases kept");
  ok(og.some((x) => x.id.includes(":part:") && x.notes.some((n) => /^Between DQ/.test(n))), "the part with its placement");

  // §9: concrete inspection, one deliberate attestation.
  const items = wiring.inspectionItems(pair);
  eq(items.map((i) => i.id), wiring.requiredChecks(pair).map((c) => c.id), "one item per plan check, same ids");
  ok(items.some((i) => i.kind === "part" && /Between DQ \(the wire to D4\) and your shared 3V3 point/.test(i.detail)), "resistor placement from its endpoints");
  ok(items.some((i) => i.kind === "unconnected" && /SDO and CSB/.test(i.detail)), "free terminals named");
  const ids = items.map((i) => i.id);
  const tasks = wiring.wiringTasks(pair).map((t) => t.id);
  let rv = { ...wiring.emptyReview(pair.plan_fingerprint, "90A1C4"), prepared: true, oriented: true };
  eq(wiring.attestInspection(rv, pair, ids), rv, "refused before every connection is attested");
  rv = tasks.reduce((x, id) => wiring.markConnected(x, id), rv);
  ok(wiring.connectionsComplete(rv, pair) && wiring.markConnected(rv, tasks[0]) === rv, "Connected records each step once");
  eq(wiring.attestInspection(rv, pair, ids.slice(1)), rv, "refused unless exactly the presented items");
  eq(wiring.attestInspection({ ...rv, fingerprint: "other" }, pair, ids).checksConfirmed, false, "refused for another plan");
  eq(wiring.attestInspection({ ...rv, prepared: false }, pair, ids).checksConfirmed, false, "refused without power-off preparation");
  const att = wiring.attestInspection({ ...rv, powerMarker: 3 }, pair, ids);
  ok(att.checksConfirmed && att.checks.length === ids.length && att.powerMarker === null, "attested; earlier power evidence dropped");
  const back = { ...att, powerMarker: 4, returned: { seq: 5, nodeId: "90A1C4" } };
  ok(wiring.reviewComplete(back, pair, "90A1C4"), "guided path completes with fresh return");
  ok(!wiring.reviewComplete({ ...back, returned: { seq: 4, nodeId: "90A1C4" } }, pair, "90A1C4"), "a record from before power-up does not count");

  // §7: a correction invalidates everything that relied on it.
  const re = wiring.reopenConnection(back, tasks[2]);
  ok(!re.done.includes(tasks[2]) && re.checks.length === 0 && !re.checksConfirmed && re.powerMarker === null && re.returned === null, "Not connected yet reopens the step, the check and power-up");
  ok(!wiring.reviewComplete(re, pair, "90A1C4"), "…and Review closes");

  // §8: expert path distinguished, nothing skipped.
  const fresh = wiring.emptyReview(pair.plan_fingerprint, "90A1C4");
  eq(wiring.wireFromPlan(fresh), fresh, "Full-plan completion requires the power-off preparation");
  const ex = wiring.wireFromPlan({ ...fresh, prepared: true });
  ok(ex.planWired && ex.oriented && ex.done.length === 0, "expert completion does not mark guided steps");
  ok(!ex.checksConfirmed && !wiring.reviewComplete(ex, pair, "90A1C4"), "…the final check is still required");
  const exDone = { ...wiring.attestInspection(ex, pair, ids), powerMarker: 1, returned: { seq: 2, nodeId: "90A1C4" } };
  ok(wiring.reviewComplete(exDone, pair, "90A1C4"), "…then power-up and a fresh announcement complete it");
  ok(!wiring.reopenConnection(exDone, tasks[0]).planWired, "a correction also withdraws the expert completion");

  // §7: steps grouped by physical object, shared points first.
  const groups = wiring.taskGroups(pair);
  eq(groups[0].id, "shared", "shared points first");
  eq(groups.flatMap((x) => x.tasks.map((t) => t.id)).sort(), tasks.slice().sort(), "every step exactly once");
  ok(groups.flatMap((x) => x.tasks).some((t) => wiring.taskHeading(t) === "Add the resistor"), "the resistor is a step of its own");

  // §11/§12: Review.
  hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
  const g2 = hub.createGarden("Kitchen Garden");
  let three = ["air_temperature", "humidity", "air_pressure"].reduce((x, m) => R.selectMeasurement(x, m, BOSCH), R.emptyResolution());
  const p3 = measure.chipIdentified(three, BOSCH)[0];
  three = R.confirmPresented(three, p3.key, p3.claim, p3.checks.map((c) => c.id), BOSCH);
  const d2 = { ...session.newDraft(), nodeId: "90A1C4", name: "Basil Node", gardenId: g2, boardChecked: true, intent: "sensors", resolution: three };
  const plan2 = guard.requestPlan(d2, hub.get());
  const t2 = wiring.wiringTasks(plan2.plan).map((t) => t.id);
  const walked = { ...wiring.emptyReview(plan2.plan.plan_fingerprint, "90A1C4"), prepared: true, oriented: true, done: t2, checks: wiring.requiredChecks(plan2.plan).map((c) => c.id), checksConfirmed: true, powerMarker: 1, returned: { seq: 2, nodeId: "90A1C4" } };
  const page = (d) => renderToStaticMarkup(h(ds.DesignSystemRoot, { theme: "light" }, h(review.ReviewScreen, { state: hub.get(), draft: d, setDraft: () => {} })));
  const html = page({ ...d2, plan: plan2, review: walked });
  ok(/Ready to grow\./.test(html) && /Wiring completed/.test(html) && /Checked by you · Node communicating again/.test(html), "Review: hero and concise wiring status");
  ok(/Reading frequency/.test(html) && /30 seconds/.test(html) && /Adjust per sensor/.test(html), "Review: reading frequency with the actual value");
  ok(/3 measurements from 1 sensor</.test(html), "the BME280 is one physical sensor with three measurements");
  eq([...html.matchAll(/data-instance="([^"]+)"/g)].map((m) => m[1]), [`${BME}#1`, `${BME}#1`, `${BME}#1`], "…its three tiles name the same instance");
  ok(/Set up my node/.test(html) && /Technical details/.test(html) && /marked done by you/.test(html), "submission and factual review kept");
  ok(!/directly in the Garden/.test(html), "no pseudo-System");
  const ex2 = page({ ...d2, plan: plan2, review: { ...walked, done: [], planWired: true } });
  ok(/data-wiring="full_plan"/.test(ex2) && /Wired from the full plan/.test(ex2), "the expert path is named as such");
  const diff = page({ ...d2, plan: plan2, review: walked, intervals: { [`${BME}#1`]: 60 } });
  ok(/1 minute|60 seconds/.test(diff), "an edited interval is shown");
  const e60 = { ...d2, plan: plan2, review: walked, intervals: { [`${BME}#1`]: 60 } };
  ok(guard.currentPlan(e60, hub.get()) !== null && guard.guardStep("review", e60, hub.get()).ok, "an interval edit keeps the plan and the wiring evidence");
  ok(sub.configIdentity(sub.draftContent(e60, hub.get())) !== sub.configIdentity(sub.draftContent({ ...e60, intervals: {} }, hub.get())), "…but changes what would be submitted");
}

/* ---------- I · P3-OE5 Completion, First Reading notification, Garden entry ---------- */
{
  const React = (await import("react")).default;
  const { renderToStaticMarkup } = await import("react-dom/server");
  const { readFileSync } = await import("node:fs");
  const h = React.createElement;
  const ds = await importModule("../src/design-system/index.ts");
  const FD = await importModule("../reference/first/model/firstData.ts");
  const planner = await importModule("../reference/first/fixtures/planner.ts");
  const router = await importModule("../reference/daily/router.ts");
  const applyScreen = await importModule("../reference/first/screens/Apply.tsx");
  const rewardScreen = await importModule("../reference/first/screens/Reward.tsx");

  // Notification copy: one node, never a "live" Garden; raw stays raw; a snapshot only once stored.
  const reading = FD.rewardCopy({ nodeId: "n", kind: "reading", eventSeq: 4 }, "Sensor Node");
  eq(reading, { title: "Your first reading is in.", body: "Received from Sensor Node." }, "reading: the owner's copy with the attributed node");
  const raw = FD.rewardCopy({ nodeId: "n", kind: "reading", eventSeq: 4, raw: true }, "pH Node");
  ok(!/reading|is live/i.test(raw.title) && /raw signal/i.test(raw.body) && /calibrat/i.test(raw.body), "raw: a signal, never a calibrated reading");
  const snap = FD.rewardCopy({ nodeId: "c", kind: "snapshot", eventSeq: 9 }, "Camera Node");
  ok(snap.title === "Your first snapshot is in." && snap.body === "Received from Camera Node. Stored on your hub.", "snapshot: named as stored");
  ok([reading, raw, snap].every((c) => !/garden/i.test(c.title + c.body) && !/is live/i.test(c.title + c.body)), "no copy claims a Garden became live");
  ok(FD.REWARD_VISIBLE_MS === 3800 && FD.REWARD_NOTIFICATION_MS >= 5000 && FD.REWARD_NOTIFICATION_MS <= 10000, "the historical banner duration is kept; the notification stays readable");
  ok(FD.rewardId({ nodeId: "n", eventSeq: 4 }) !== FD.rewardId({ nodeId: "n", eventSeq: 5 }) && FD.rewardId({ nodeId: "n", eventSeq: 4 }) === FD.rewardId({ nodeId: "n", eventSeq: 4, kind: "reading" }), "a reward is identified by node and event");

  // Completion first-data line from canonical evidence.
  const ev = (channels, extra = {}) => ({ nodeId: "n", provisioned: true, contact: "ok", expected: Object.keys(channels).length, neverReported: Object.values(channels).filter((x) => x === "never_reported").length, failed: Object.values(channels).filter((x) => x === "failed").length, channels, snapshots: 0, camera: false, ...extra });
  const line = (e) => FD.completionReadings(e);
  eq(line(ev({ a: "never_reported", b: "never_reported" })), { kind: "pending", text: "Your first readings will arrive automatically." }, "expected and pending: the will-arrive line");
  eq(line(ev({ a: "reported", b: "never_reported" })).kind, "received", "a reading already there is said as such");
  const rawLine = line(ev({ a: "raw_only" }));
  ok(rawLine.kind === "raw_received" && /calibrat/.test(rawLine.text) && !/readings have arrived/.test(rawLine.text), "a raw signal is not a reading");
  const prob = line(ev({ a: "failed", b: "never_reported" }));
  ok(prob.kind === "problem" && !/will arrive/.test(prob.text), "a sensor error replaces the promise");
  eq(line(ev({}, { camera: true })).kind, "snapshot_pending", "camera-only: snapshot, no readings promise");
  eq(line(ev({}, { camera: true, snapshots: 1 })).kind, "snapshot_stored", "camera with a stored snapshot");
  eq(line(ev({})), null, "nothing expected: no line");

  // The completion composition, rendered from hub state (separate module graph: state is passed in).
  hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
  const g = hub.createGarden("Terrace Garden");
  const pf = planner.PLANNER_FIXTURES[`single:${BME}:auto_detected`];
  const sent = hub.submitConfig({ nodeId: "90A1C4", requestKey: "oe5-1", metadata: { name: "Sensor Node", gardenId: g, systemId: null }, sensors: { request: pf.request, expectedFingerprint: pf.plan.plan_fingerprint, intervals: {} }, camera: null });
  for (let i = 0; i < 6; i += 1) hub.advance(sent.attempt.commandId);
  const render = () => renderToStaticMarkup(h(ds.DesignSystemRoot, { theme: "light" }, h(applyScreen.ApplyScreen, {
    state: hub.get(), draft: session.newDraft(), setDraft: () => {}, location: router.parseHash(`#/setup/apply?op=${sent.attempt.commandId}`, { firstJourney: true }),
    cache: {}, onCache: () => {}, pace: "auto", onHandoff: () => {}, onReconciled: () => {},
  })));
  const done = render();
  ok(/You did it\./.test(done) && /Your node is ready to grow with you\./.test(done) && /Sensor Node/.test(done) && /Terrace Garden/.test(done) && /Setup complete/.test(done), "completion: headline, warm line, node, garden, completion indication");
  ok(/data-entry="reveal"/.test(done) && /data-readings="pending"/.test(done) && /Your first readings will arrive automatically\./.test(done), "first sighting reveals once; readings pending");
  const actions = done.indexOf("Go to my garden");
  ok(actions > 0 && done.indexOf("Set up another node") > actions && /ref-done__actions/.test(done), "primary then secondary action, stacked");
  const tech = done.slice(done.indexOf('class="ref-more ref-more--center ref-done__tech"'));
  ok(/<details class="ref-more ref-more--center ref-done__tech">/.test(done) && ["Node identity", "By your node", "Command", "Config revision", "Registration generation", "Wiring plan"].every((k) => tech.includes(k)), "every fact sits behind the collapsed Technical details");
  ok(!/ref-apply__assignment/.test(done) && done.indexOf("Command") > done.indexOf("Technical details"), "no technical summary card in the normal composition");
  ok(!/data-operation=/.test(done), "the operation anchor gives way to the completion hero");

  // The reward notification: the live region exists before the message; nothing for no reward.
  const toastOf = (reward, name) => renderToStaticMarkup(h(rewardScreen.RewardNotification, { reward, nodeName: name, onDismiss: () => {} }));
  const none = toastOf(null, null);
  ok(/role="status"/.test(none) && /aria-live="polite"/.test(none) && !/ref-toast"/.test(none) && !/class="ref-toast/.test(none), "no reward: an empty polite region, no surface");
  const t = toastOf({ nodeId: "90A1C4", kind: "reading", eventSeq: 7 }, "Sensor Node");
  ok(/Your first reading is in\. Received from Sensor Node\./.test(t) && /aria-label="Dismiss notification"/.test(t) && /aria-label="Notification"/.test(t) && /data-node="90A1C4"/.test(t), "notification: announced text, labelled surface, dismiss button, attributed node");
  ok(!/ref-reward/.test(t) && !/tabindex/.test(t) && !/autofocus/i.test(t), "no in-page banner and no focus capture");
  ok(/Raw signal from pH Node/.test(toastOf({ nodeId: "n", kind: "reading", eventSeq: 7, raw: true }, "pH Node")), "raw notification keeps the raw wording");

  // Garden entry points (source contract): no permanent Add-a-node; empty Gardens and Hardware keep setup reachable.
  const fe = readFileSync(fileURLToPath(new URL("../reference/first/FirstExperience.tsx", import.meta.url)), "utf8");
  const daily = readFileSync(fileURLToPath(new URL("../reference/daily/DailyApp.tsx", import.meta.url)), "utf8");
  ok(!/Add a node to \{garden\.name\}/.test(fe) && /garden && empty &&/.test(fe), "Add a node only for an empty Garden");
  ok(/Check on this setup/.test(fe) && /#\/setup\/apply\?op=\$\{op\.commandId\}/.test(fe), "a running setup stays resumable by its own operation");
  ok(/hardwareHref: "#\/start"/.test(fe) && /ext\.hardwareHref\s*\n?\s*\?/.test(daily) && /unavailableNote: "arrives with P4, not in this reference" \}/.test(daily), "Hardware leads to node setup in the installation; unavailable without it (P2 demo)");
}

/* ---------- J · P3-OE6 Camera Experience ---------- */
{
  const React = (await import("react")).default;
  const { renderToStaticMarkup } = await import("react-dom/server");
  const { readFileSync } = await import("node:fs");
  const h = React.createElement;
  const ds = await importModule("../src/design-system/index.ts");
  const FD = await importModule("../reference/first/model/firstData.ts");
  const CM = await importModule("../reference/first/model/camera.ts");
  const CF = await importModule("../reference/first/fixtures/camera.ts");
  const steps = await importModule("../reference/first/model/steps.ts");
  const router = await importModule("../reference/daily/router.ts");
  const cameraScreen = await importModule("../reference/first/screens/Camera.tsx");
  const reviewScreen = await importModule("../reference/first/screens/Review.tsx");
  const applyScreen = await importModule("../reference/first/screens/Apply.tsx");
  const viewScreen = await importModule("../reference/first/screens/CameraView.tsx");
  const wrap = (el) => renderToStaticMarkup(h(ds.DesignSystemRoot, { theme: "light" }, el));

  // Supported choices only (CAMERA_RUNTIME_CONTRACT.md §8): VGA/SVGA snapshots, QVGA/VGA live, hub storage, 15 min default.
  eq(session.CAMERA_DEFAULTS, { snapshot_resolution: "svga", stream_resolution: "vga", snapshot_interval: 900, storage_mode: "hub" }, "standard camera block");
  eq(CM.SNAPSHOT_SIZES.map((x) => x.value), ["svga", "vga"], "snapshot sizes: SVGA, VGA (no QVGA, no UXGA)");
  eq(CM.LIVE_SIZES.map((x) => x.value), ["vga", "qvga"], "live sizes: VGA, QVGA");
  eq([...session.SNAPSHOT_INTERVAL_PRESETS], [300, 600, 900, 1800, 3600], "snapshot intervals as onboarding offers them");

  // The camera path's four steps, once established; never from an empty selection.
  hub.reset({ hardware: "camera", apply: "immediate", installation: "first_run" });
  const d0 = { ...session.withNode(session.newDraft(), "C4B7E2"), name: "Garden Camera" };
  eq(steps.stepsFor(d0, "meet").length, 5, "unconfirmed board: no camera path yet");
  ok(!guard.cameraOnlyConfirmed(d0, hub.get()) && guard.cameraOnlyConfirmed({ ...d0, boardChecked: true }, hub.get()), "a confirmed camera-only board establishes the path; a reported one alone does not");
  eq(steps.stepsFor(d0, "meet", true).map((x) => x.id), ["discover", "meet", "camera", "review"], "camera journey: four steps");
  eq(steps.stepsFor({ ...d0, intent: "camera" }, "review").map((x) => x.label), ["Find your node", "Meet your node", "Camera", "Review"], "explicit camera intent: four steps");
  ok(d0.intent === null && steps.stepsFor({ ...d0, intent: null, boardChecked: false }, "measure").some((x) => x.id === "wiring"), "intent is never inferred: an empty draft keeps the sensor journey");

  // Camera status in the production order: hub, reachability, camera state; unknown is never ready.
  const g = hub.createGarden("Terrace Garden");
  const sent = hub.submitConfig({ nodeId: "C4B7E2", requestKey: "oe6-1", metadata: { name: "Garden Camera", gardenId: g, systemId: null }, sensors: null, camera: session.CAMERA_DEFAULTS });
  for (let i = 0; i < 6; i += 1) hub.advance(sent.attempt.commandId);
  const op = sent.attempt.commandId;
  const kindFor = (id) => { hub.setCameraScenario(id); return CM.cameraNow(hub.get(), "C4B7E2").kind; };
  eq(CF.CAMERA_SCENARIOS.map((x) => kindFor(x.id)), ["ready", "ready", "ready", "failed", "offline", "unknown"], "every fixture scenario maps to its production status");
  hub.setCameraScenario("ready");
  hub.setConnectivity("unavailable");
  eq(CM.cameraNow(hub.get(), "C4B7E2").kind, "hub_unavailable", "no hub: nothing current is said");
  hub.setConnectivity("connected");
  const exp = (k, n = 0) => CM.snapshotExpectation(k === "failed" ? { kind: "failed", headline: "x" } : { kind: k }, n);
  ok(exp("ready").text === "Its first snapshot will arrive automatically." && exp("ready", 1).kind === "snapshot_stored", "ready: the snapshot line; stored when stored");
  ok(["failed", "offline", "unknown", "hub_unavailable"].every((k) => !/will arrive automatically/.test(exp(k).text)), "no promise unless the camera is ready");
  ok(/live preview/.test(CM.previewEntryCopy({ kind: "ready" })) && ["offline", "unknown", "hub_unavailable"].every((k) => !/Use a live preview/.test(CM.previewEntryCopy({ kind: k }))), "the positioning entry promises a preview only when ready");

  // Simulated live view: one viewer, released, and never media, events, submissions or revisions.
  const before = hub.get();
  const evNow = () => ({ C4B7E2: FD.evidenceOf(hub.get().installation.nodes.C4B7E2, true) });
  const rs = FD.attribute(FD.newSession(hub.get().events.length), evNow().C4B7E2);
  const fingerprint = (s) => JSON.stringify([s.events, s.installation.nodes.C4B7E2.snapshots, s.submissions, s.operations, s.installation.nodes.C4B7E2.appliedVersion]);
  eq(hub.openLive("C4B7E2", 1), { ok: true }, "ready camera: the preview opens");
  eq(hub.get().liveViews, [{ nodeId: "C4B7E2", attempt: 1 }], "one lease, held");
  eq(hub.openLive("C4B7E2", 2), { ok: false, category: "stream_in_use" }, "a second viewer is refused, not joined");
  hub.closeLive("C4B7E2");
  eq(hub.get().liveViews, [], "released on close");
  hub.closeLive("C4B7E2");
  for (const [id, cat] of [["busy", "stream_in_use"], ["stream_failed", "stream_connect_failed"], ["failed", "camera_not_ready"], ["offline", "node_unreachable"], ["unknown", "camera_not_ready"]]) {
    hub.setCameraScenario(id);
    eq(hub.openLive("C4B7E2", 3), { ok: false, category: cat }, `${id}: ${cat}, no lease`);
  }
  hub.setCameraScenario("ready");
  ok(fingerprint(hub.get()) === fingerprint(before) && hub.get().liveViews.length === 0, "a preview changes no event, snapshot, submission, operation or revision");
  eq(FD.observe(rs, hub.get().events, evNow()).rewards, [], "a preview earns no reward");

  // Camera setup: the illustrated composition, actual defaults, no verbose blocks.
  const draft = { ...d0, boardChecked: true, gardenId: g, intent: "camera" };
  const setup = wrap(h(cameraScreen.CameraScreen, { state: hub.get(), draft, setDraft: () => {} }));
  ok(/Watch your garden grow\./.test(setup) && /data-art="node_camera"/.test(setup), "headline and camera board");
  ok(/Every 15 minutes · 800 × 600/.test(setup) && /When you open it · 640 × 480/.test(setup) && /Stored on your hub/.test(setup), "snapshots with the configured interval, live on demand, hub storage");
  ok(!/What it will do|Set up, then working/.test(setup) && !/fps|frames per second|SD card|compression|QVGA 320 × 240 \(default\)/i.test(setup), "no verbose blocks, no unsupported promises");
  ok(/<details class="ref-freq__adjust ref-cam__adjust">/.test(setup) && /Continue to review/.test(setup) && /Camera started · OV2640, reported by your node/.test(setup), "optional settings collapsed; full-width continue; runtime stated as the node's report");
  ok(steps.stepsFor(draft, "camera").length === 4 && /Step 3 of 4/.test(setup), "progress: step 3 of 4");
  hub.setCameraScenario("failed");
  const setupFailed = wrap(h(cameraScreen.CameraScreen, { state: hub.get(), draft, setDraft: () => {} }));
  ok(/The camera sensor wasn(&#x27;|')t detected/.test(setupFailed) && /seated firmly/.test(setupFailed) && /data-camera="failed"/.test(setupFailed), "a failed camera stays visible with its next step");
  hub.setCameraScenario("ready");
  const edited = { ...draft, camera: { ...draft.camera, snapshot_interval: 1800, stream_resolution: "qvga" } };
  const setupEdited = wrap(h(cameraScreen.CameraScreen, { state: hub.get(), draft: edited, setDraft: () => {} }));
  ok(/Every 30 minutes · 800 × 600/.test(setupEdited) && /When you open it · 320 × 240/.test(setupEdited), "summary follows the draft");

  // Camera Review: same draft, illustrated cards, capture frequency, no sensor modules.
  const rv = wrap(h(reviewScreen.ReviewScreen, { state: hub.get(), draft: edited, setDraft: () => {} }));
  ok(/Ready to grow\./.test(rv) && /Garden Camera is almost ready\./.test(rv) && /Terrace Garden/.test(rv), "review: headline, identity and place");
  ok(/Snapshots/.test(rv) && /On demand · 320 × 240/.test(rv) && /id="rv-capture"/.test(rv) && /data-interval="1800"/.test(rv) && /30 minutes/.test(rv), "cards and capture frequency show the edited draft");
  ok(!/id="rv-freq"|data-wiring|Your measurements|Wiring completed|Reading frequency/.test(rv), "no sensor measurements, intervals or wiring claim");
  ok(/Adjust camera settings/.test(rv) && /Snapshot interval/.test(rv) && /Snapshot size/.test(rv) && /Live view size/.test(rv), "settings adjustable from Review on the same fields");
  ok(/&quot;snapshot_interval&quot;: 1800|"snapshot_interval": 1800/.test(rv) && /Set up my node/.test(rv), "what will be sent carries the edited settings; one primary action");
  ok(/Reported started by the node \(OV2640\)/.test(rv), "technical details: runtime evidence separate from configuration");

  // Camera Completion: the OE5 moment, the optional positioning entry, both actions.
  const appliedRender = () => wrap(h(applyScreen.ApplyScreen, { state: hub.get(), draft: session.newDraft(), setDraft: () => {}, location: router.parseHash(`#/setup/apply?op=${op}`, { firstJourney: true }), cache: {}, onCache: () => {}, pace: "auto", onHandoff: () => {}, onReconciled: () => {} }));
  const done = appliedRender();
  ok(/You did it\./.test(done) && /A new perspective on your garden\./.test(done) && /Garden Camera/.test(done) && /Setup complete/.test(done), "camera completion: headline, lead, node, completion");
  ok(new RegExp(`href="#/setup/view\\?op=${op}"`).test(done) && /Find the perfect view/.test(done) && /Use a live preview to position your camera\./.test(done), "optional positioning entry");
  ok(done.indexOf("Find the perfect view") < done.indexOf("Go to my garden") && done.indexOf("Go to my garden") < done.indexOf("Set up another node") && /ref-done__tech/.test(done), "entry, then both continuation actions; technical details kept");
  ok(/data-readings="snapshot_pending"/.test(done), "first snapshot expected, not claimed");
  hub.setCameraScenario("failed");
  const doneFailed = appliedRender();
  ok(/data-camera="failed"/.test(doneFailed) && !/Use a live preview/.test(doneFailed) && /data-readings="snapshot_blocked"/.test(doneFailed) && /Setup complete/.test(doneFailed), "failed camera: setup success kept, runtime said truthfully");
  hub.setCameraScenario("ready");

  // Positioning workspace: nothing starts by itself; skipping always possible; simulated is labelled.
  const view = (st, hash) => wrap(h(viewScreen.CameraViewScreen, { state: st, location: router.parseHash(hash, { firstJourney: true }), pace: "auto", onHandoff: () => {} }));
  const idle = view(hub.get(), `#/setup/view?op=${op}`);
  ok(/Find the perfect view\./.test(idle) && /Position your camera so you can watch your plants grow\./.test(idle) && /Start preview/.test(idle), "heading, instruction, explicit start");
  ok(!/<img/.test(idle) && /data-session="idle"/.test(idle), "no preview before it is asked for");
  ok(/Do this later/.test(idle) && !/I(&#x27;|')m happy with the view/.test(idle), "skipping is always offered; approval only after a preview showed");
  ok(/isn(&#x27;|')t saved to your snapshot history/.test(idle) && /data-reference-note/.test(idle) && /Adjust your camera/.test(idle), "not a snapshot; reference behaviour named; guidance");
  hub.setCameraScenario("offline");
  ok(/isn(&#x27;|')t reachable right now/.test(view(hub.get(), `#/setup/view?op=${op}`)) && !/Start preview/.test(view(hub.get(), `#/setup/view?op=${op}`)), "offline: explained, no start");
  hub.setCameraScenario("unknown");
  ok(/hasn(&#x27;|')t reported yet/.test(view(hub.get(), `#/setup/view?op=${op}`)), "unknown: explained");
  hub.setCameraScenario("ready");
  ok(/data-view="not_available"/.test(view(hub.get(), "#/setup/view?op=missing")) && !/Start preview/.test(view(hub.get(), "#/setup/view?op=missing")), "no confirmed camera setup: no preview");
  ok(router.parseHash("#/setup/view?op=x", { firstJourney: true }).route.step === "view", "a reference route of its own, not a wizard step");
  ok(/SIMULATED PREVIEW/.test(decodeURIComponent(CF.FIXTURE_PREVIEW_FRAME)), "the fixture frame is labelled on the image");
  const src = readFileSync(fileURLToPath(new URL("../reference/first/screens/CameraView.tsx", import.meta.url)), "utf8");
  // First Snapshot Reward: a capture ACK never; a genuine stored snapshot, attributed to the camera node.
  hub.deliver("C4B7E2", "capture_ack");
  eq(FD.observe(rs, hub.get().events, evNow()).rewards, [], "capture ACK: no reward");
  hub.deliver("C4B7E2", "snapshot_available");
  const got = FD.observe(rs, hub.get().events, evNow()).rewards;
  ok(got.length === 1 && got[0].kind === "snapshot" && got[0].nodeId === "C4B7E2" && FD.rewardCopy(got[0], "Garden Camera").body === "Received from Garden Camera. Stored on your hub.", "stored snapshot: one reward, attributed to the camera node");
  ok(/liveSessionReducer/.test(src) && /hub\.closeLive/.test(src) && /visibilitychange/.test(src) && !/deliver\(|submitConfig|snapshot_available/.test(src), "production session reducer; released on exit and when hidden; no events or submissions");
}

/* ---------- K · P3-OE6 identity polish: board confirmation in the Node Visual Anchor ---------- */
{
  const React = (await import("react")).default;
  const { renderToStaticMarkup } = await import("react-dom/server");
  const { readFileSync } = await import("node:fs");
  const h = React.createElement;
  const ds = await importModule("../src/design-system/index.ts");
  const meet = await importModule("../reference/first/screens/Meet.tsx");
  const meetPage = (d) => renderToStaticMarkup(h(ds.DesignSystemRoot, { theme: "light" }, h(meet.MeetScreen, { state: hub.get(), draft: d, setDraft: () => {} })));
  const stepText = (html) => /Step (\d) of (\d)/.exec(html)?.slice(1).join("/");
  const askOpen = (html) => /class="ref-boardask" data-open="true"/.test(html);

  // Running camera node, reported board: the question in the anchor, no separate card.
  hub.reset({ hardware: "camera", apply: "immediate", installation: "first_run" });
  const cam = { ...session.withNode(session.newDraft(), "C4B7E2"), path: "running", name: "Camera Node" };
  const unconf = meetPage(cam);
  ok(!/ref-boardcheck/.test(unconf) && !/Is this your|that(&#x27;|')s my board|It(&#x27;|')s a different board/.test(unconf), "no separate board-confirmation card or its old wording");
  ok(/ref-nodeanchor__model">ESP32-CAM · AI-Thinker</.test(unconf) && /class="ref-nodeanchor__id"><span class="ngds-sr-only">Node ID <\/span><span class="ref-mono">C4B7E2</.test(unconf), "anchor: reported board model, Node ID as its own secondary line");
  ok(/data-identity="reported">Reported by your node</.test(unconf) && !/Board confirmed/.test(unconf), "status: what the identity rests on, not a verification");
  ok(askOpen(unconf) && /Does this match your board\?/.test(unconf) && />Yes, it matches</.test(unconf) && />Different board</.test(unconf), "question and both compact answers under the anchor");
  ok(unconf.indexOf("ref-boardask") > unconf.indexOf("ref-nodeanchor__text") && unconf.indexOf("ref-boardask") < unconf.indexOf("ref-nodeanchor__more") && unconf.indexOf("ref-nodeanchor__more") < unconf.indexOf("ref-meet__intro"), "order: anchor, question, Identity details, then the step");
  ok(/Identity details/.test(unconf) && /<details class="ref-more ref-more--center ref-nodeanchor__more">/.test(unconf), "Identity details collapsed");
  ok(/How to check your board/.test(unconf) && /it should read “ESP32-CAM AI-Thinker”/.test(unconf) && /doesn(&#x27;|')t identify it/.test(unconf), "identification guidance available before confirmation; the art never identifies the board");
  ok(/Reported by the node(&#x27;|')s firmware/.test(unconf) && /<dt>Installation<\/dt><dd>Not installed during this setup/.test(unconf) && /<dt>Your confirmation<\/dt><dd>Not confirmed yet/.test(unconf), "provenance kept apart: firmware report, installation, the person's confirmation");
  eq(stepText(unconf), "2/5", "unconfirmed firmware report: no camera path inferred");

  // Confirmed by the person: collapsed question, compact check, Change board; four steps.
  const conf = meetPage({ ...cam, boardChecked: true });
  ok(/class="ref-boardask" data-open="false" inert=""/.test(conf), "question collapsed, hidden and inert after confirmation");
  ok(/data-identity="confirmed"><svg[\s\S]*?<\/svg> Board confirmed<\/span>/.test(conf) && /data-focus-target="change"[^>]*>Change board</.test(conf), "Board confirmed with a secondary Change board");
  ok(/<dt>Your confirmation<\/dt><dd>Confirmed by you/.test(conf), "the person's confirmation recorded as theirs");
  eq(stepText(conf), "2/4", "established camera-only path: Step 2 of 4");
  ok(/Set up the camera/.test(conf), "camera continuation");

  // Already-running sensor node: the same anchor; five steps after confirmation too.
  hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
  const sen = { ...session.withNode(session.newDraft(), "90A1C4"), path: "running", name: "Sensor Node" };
  ok(askOpen(meetPage(sen)) && /ESP32 DevKit · 30-pin/.test(meetPage(sen)), "sensor node: same confirmation in the anchor");
  eq([stepText(meetPage(sen)), stepText(meetPage({ ...sen, boardChecked: true }))], ["2/5", "2/5"], "sensor journey stays five steps");

  // Previously verified installation: no redundant question.
  hub.reset({ hardware: "hub_usb", apply: "immediate", installation: "first_run" });
  const rec = hub.simulateFlash({ path: "hub_usb", board: "bp_devkit30" });
  const inst = { ...session.withNode(session.newDraft(), "B4E62D"), path: "hub_usb", flashBoard: "bp_devkit30", flashSeq: rec.seq, flashConsent: true, name: "Sensor Node" };
  if (guard.boardConfirmation(inst, hub.get()) === "install") {
    const ip = meetPage(inst);
    ok(/class="ref-boardask" data-open="false"/.test(ip) && /Board confirmed/.test(ip) && /Confirmed when NodeGarden was installed on it/.test(ip) && /The hub read its MAC address/.test(ip), "verified install: confirmed, not asked again; install evidence in Identity details");
  } else ok(false, "verified install fixture reached");

  // Unknown board: selection reuses the illustrative board grid; nothing guessed.
  hub.reset({ hardware: "unknown_board", apply: "immediate", installation: "first_run" });
  const unk = meetPage({ ...session.withNode(session.newDraft(), "6E3B91"), path: "running", name: "Node" });
  ok(/Board unknown/.test(unk) && /Not reported by your node/.test(unk) && /Which board is this node\?/.test(unk) && /class="ref-boardgrid" aria-label="Boards NodeGarden supports"/.test(unk) && !/class="ref-boardask"/.test(unk), "unknown board: the shared board grid, no confirmation question");
  ok(/data-art="node_generic"|ref-nodeanchor__art/.test(unk) && !/Board confirmed/.test(unk), "unknown board: generic art, unconfirmed");

  // Source: one shared selection and Board Focus; the change still invalidates the plan.
  const meetSrc = readFileSync(fileURLToPath(new URL("../reference/first/screens/Meet.tsx", import.meta.url)), "utf8");
  const discSrc = readFileSync(fileURLToPath(new URL("../reference/first/screens/Discover.tsx", import.meta.url)), "utf8");
  ok(/<BoardCatalog/.test(meetSrc) && /<BoardCatalog/.test(discSrc) && /<BoardCues/.test(meetSrc) && /<BoardCues/.test(discSrc) && !/PickGrid[\s\S]{0,200}legend="Board model"/.test(meetSrc), "Meet reuses Find your node's board grid and Board Focus cues; no technical form");
  ok(/hub\.confirmBoard\(draft\.nodeId, boardChoice as BoardProfileId\)/.test(meetSrc) && /boardChecked: true, intent: null/.test(meetSrc), "a changed board is a new planner input (intent and plan reset)");
  ok(/Finish choosing the board, or cancel the change\./.test(meetSrc), "no continuing in the middle of a board change");
}

/* ---------- L · P3-OE7 Living Apply & Recovery ---------- */
{
  const React = (await import("react")).default;
  const { renderToStaticMarkup } = await import("react-dom/server");
  const { readFileSync } = await import("node:fs");
  const h = React.createElement;
  const ds = await importModule("../src/design-system/index.ts");
  const living = await importModule("../reference/first/model/living.ts");
  const apply = await importModule("../reference/first/model/apply.ts");
  const planner = await importModule("../reference/first/fixtures/planner.ts");
  const router = await importModule("../reference/daily/router.ts");
  const applyScreen = await importModule("../reference/first/screens/Apply.tsx");

  // Presenter: one grammar for every view kind.
  const ctx = { nodeName: "Sensor Node", gardenName: "Terrace Garden" };
  const views = [
    [{ kind: "working", phase: "preparing", persistent: false }, "working", "working"],
    [{ kind: "working", phase: "waiting", persistent: true }, "working", "working"],
    [{ kind: "retrying", attempts: 2 }, "working", "retrying"],
    [{ kind: "unknown", why: "hub_unreachable" }, "checking", "checking"],
    [{ kind: "unknown", why: "ambiguous_submission" }, "checking", "checking"],
    [{ kind: "unknown", why: "stale_cache" }, "checking", "checking"],
    [{ kind: "unknown", why: "mismatched_evidence" }, "checking", "checking"],
    [{ kind: "succeeded", confirmation: "cmd_ack" }, "confirmed", "confirmed"],
    [{ kind: "succeeded", confirmation: "traffic_observed" }, "confirmed", "confirmed"],
    [{ kind: "rejected", reason: "sensor_init_failed: air_bme280_compatible#1" }, "attention", "attention"],
    [{ kind: "rejected", reason: null }, "attention", "attention"],
    [{ kind: "expired" }, "attention", "attention"],
    [{ kind: "unsupported" }, "attention", "attention"],
    [{ kind: "superseded", landed: true }, "neutral", "history"],
    [{ kind: "superseded", landed: false }, "neutral", "history"],
    [{ kind: "generation_changed", generation: 3 }, "attention", "attention"],
    [{ kind: "plan_changed" }, "attention", "attention"],
    [{ kind: "failed_before_command", message: "x" }, "attention", "attention"],
  ];
  const NO_PROGRESS = /\d+\s?%|\bETA\b|seconds? left|minutes? left|almost done/;
  for (const [v, tone, symbol] of views) {
    const p = living.livingPresentation(v, ctx);
    const tag = `${v.kind}${v.why ? `:${v.why}` : ""}`;
    eq([p.tone, p.symbol], [tone, symbol], `${tag}: tone and symbol`);
    ok(p.headline && p.lead && p.status, `${tag}: headline, sentence and status line`);
    ok(!living.startsNewAttempt(p.primary) || living.newAttemptAllowed(v), `${tag}: a new attempt is offered only where the view allows one`);
    ok(!NO_PROGRESS.test([p.headline, p.lead, p.status, p.guidance ?? ""].join(" ")), `${tag}: no percentage, ETA or artificial progress`);
    if (["working", "retrying", "unknown"].includes(v.kind)) ok(p.primary === "none" && p.secondary === null, `${tag}: nothing to press while the hub works or the outcome is unknown`);
    if (v.kind !== "succeeded") ok(p.tone !== "confirmed" && !/Setup complete|You did it/.test(p.headline + p.status), `${tag}: green and completion only after a qualified success`);
  }
  // Every allowed new attempt has its concrete action (never a generic Retry).
  for (const [v] of views.filter(([v]) => living.newAttemptAllowed(v))) ok(living.startsNewAttempt(living.livingPresentation(v, ctx).primary), `${v.kind}: the concrete next action`);
  ok(living.livingPresentation({ kind: "working", phase: "waiting", persistent: true }, ctx).leaveSafe && !living.livingPresentation({ kind: "working", phase: "preparing", persistent: false }, ctx).leaveSafe, "leaving is offered only once a persistent command exists");
  ok(!living.livingPresentation({ kind: "unknown", why: "hub_unreachable" }, ctx).leaveSafe, "an unknown outcome is not called safe to leave");
  eq(living.livingPresentation({ kind: "unknown", why: "hub_unreachable" }, ctx).status, "Waiting for your hub", "an unreachable hub is said as such");
  ok(/Nothing will be sent again/.test(living.livingPresentation({ kind: "unknown", why: "ambiguous_submission" }, ctx).guidance), "unknown: nothing will be sent again");
  eq(living.livingPresentation({ kind: "succeeded", confirmation: "cmd_ack" }, { ...ctx, camera: true }).lead, "A new perspective on your garden.", "camera completion keeps its accepted line");
  ok(/never received/.test(living.livingPresentation({ kind: "failed_before_command", message: "x" }, { ...ctx, neverArrived: true }).lead), "a reconciled never-arrived request is said as such");
  eq(apply.applyCopy({ kind: "rejected", reason: null }, ctx).headline, "Let's get this sorted.", "rejection: the owner's headline");
  eq(apply.applyCopy({ kind: "unknown", why: "ambiguous_submission" }, ctx).headline, "Let's check on your node.", "unknown: the owner's headline");

  // Rejection reasons in plain language; a sensor named only for a setup that plans sensors.
  const rr = living.rejectionReason(`sensor_init_failed: ${BME}#1`);
  ok(rr.sensor && /^It couldn't start the [a-z]/.test(rr.text) && /\(1\)/.test(rr.text) && /Check its wiring/.test(rr.text), "sensor_init_failed: the sensor and its wiring");
  const rrCam = living.rejectionReason(`sensor_init_failed: ${BME}#1`, false);
  ok(!rrCam.sensor && rrCam.text === "Review your settings before trying again.", "no sensor named for a camera-only setup");
  ok(/didn't say why/.test(living.rejectionReason(null).text), "no reason: said as unknown, never guessed");
  ok(!living.rejectionReason("weird_code_42").sensor && !/weird_code_42/.test(living.rejectionReason("weird_code_42").text), "unknown codes are not shown raw or guessed");
  eq(living.livingPresentation({ kind: "rejected", reason: `sensor_init_failed: ${BME}#1` }, ctx).secondary, "wiring", "a sensor that couldn't start: Check the wiring as the only secondary");

  // Rendered from fixture hub state: the one completion composition for every state.
  const pf = planner.PLANNER_FIXTURES[`single:${BME}:auto_detected`];
  const submitWith = (scenario) => {
    hub.reset({ hardware: "identical", apply: scenario, installation: "first_run" });
    const g = hub.createGarden("Terrace Garden");
    const r = hub.submitConfig({ nodeId: "90A1C4", requestKey: `oe7-${scenario}`, metadata: { name: "Sensor Node", gardenId: g, systemId: null }, sensors: { request: pf.request, expectedFingerprint: pf.plan.plan_fingerprint, intervals: {} }, camera: null });
    return r.attempt?.commandId ?? null;
  };
  const page = (hash, cache = {}) => renderToStaticMarkup(h(ds.DesignSystemRoot, { theme: "light" }, h(applyScreen.ApplyScreen, {
    state: hub.get(), draft: session.newDraft(), setDraft: () => {}, location: router.parseHash(hash, { firstJourney: true }),
    cache, onCache: () => {}, pace: "step", onHandoff: () => {}, onReconciled: () => {},
  })));
  const viewOf = (m) => /data-view="([a-z_]+)"/.exec(m)?.[1];
  const toneOf = (m) => /class="ref-workspace ref-wizard ref-done ref-apply"[^>]*data-tone="([a-z]+)"/.exec(m)?.[1];
  const shared = (m) => /class="ref-workspace ref-wizard ref-done ref-apply"/.test(m) && /ref-done__hero/.test(m) && /<h1[^>]*id="page-title"/.test(m) && /class="ref-done__status"/.test(m) && /<details class="ref-more ref-more--center ref-done__tech">/.test(m);
  const noRetry = (m) => !/>Retry</.test(m) && !/>Try again</.test(m);

  let cmd = submitWith("delayed");
  const working = page(`#/setup/apply?op=${cmd}`);
  ok(viewOf(working) === "working" && toneOf(working) === "working" && shared(working), "working: the shared composition, working tone");
  ok(/Bringing your node to life\./.test(working) && /Setting up/.test(working) && /Your setup is in progress\./.test(working) && !/ref-done__actions/.test(working) && noRetry(working), "working: owner copy, no action");
  ok(!/data-tone="confirmed"/.test(working) && !/Setup complete/.test(working), "working: no success shown early");

  cmd = submitWith("auto_retry");
  let retry = page(`#/setup/apply?op=${cmd}`);
  for (let i = 0; i < 6 && viewOf(retry) !== "retrying"; i += 1) { hub.advance(cmd); retry = page(`#/setup/apply?op=${cmd}`); }
  ok(viewOf(retry) === "retrying" && toneOf(retry) === "working" && shared(retry), "retrying: reached, shared composition, working tone");
  ok(/Taking a little longer\./.test(retry) && /Retrying automatically/.test(retry) && !/ref-done__actions/.test(retry) && noRetry(retry) && !/unsuccessful|failed/i.test(retry.slice(0, retry.indexOf("Technical details"))), "retrying: no terminal-failure wording, nothing to press");

  submitWith("response_lost");
  const unknown = page(`#/setup/apply?reconcile=90A1C4&req=oe7-response_lost`);
  ok(viewOf(unknown) === "unknown" && toneOf(unknown) === "checking" && shared(unknown), "unknown (lost answer): shared composition, neutral tone");
  ok(/Let(?:'|&#x27;)s check on your node\./.test(unknown) && /Nothing will be sent again until we know what happened\./.test(unknown) && !/ref-done__actions/.test(unknown) && noRetry(unknown) && !/ref-done__leave/.test(unknown), "unknown: no resend, no leave claim");

  cmd = submitWith("rejected");
  let rej = page(`#/setup/apply?op=${cmd}`);
  for (let i = 0; i < 8 && viewOf(rej) !== "rejected"; i += 1) { hub.advance(cmd); rej = page(`#/setup/apply?op=${cmd}`); }
  ok(viewOf(rej) === "rejected" && toneOf(rej) === "attention" && shared(rej), "rejected: shared composition, attention tone");
  ok(/Let(?:'|&#x27;)s get this sorted\./.test(rej) && /Setup unsuccessful/.test(rej) && />Review settings</.test(rej) && noRetry(rej), "rejected: plain reason and Review settings, no generic Retry");

  // A qualified success stays the accepted green completion.
  cmd = submitWith("delayed");
  for (let i = 0; i < 6; i += 1) hub.advance(cmd);
  const fresh = page(`#/setup/apply?op=${cmd}`);
  ok(viewOf(fresh) === "succeeded" && toneOf(fresh) === "confirmed" && /You did it\./.test(fresh), "qualified success: green and You did it.");

  // Source: the reference outcome control is explicit about running setups; a fresh setup is explicit.
  const band = readFileSync(fileURLToPath(new URL("../reference/first/FirstBand.tsx", import.meta.url)), "utf8");
  const fe = readFileSync(fileURLToPath(new URL("../reference/first/FirstExperience.tsx", import.meta.url)), "utf8");
  const hubSrc = readFileSync(fileURLToPath(new URL("../reference/first/hub.ts", import.meta.url)), "utf8");
  const applySrc = readFileSync(fileURLToPath(new URL("../reference/first/screens/Apply.tsx", import.meta.url)), "utf8");
  ok(/data-setup-outcome/.test(band) && /A setup already running keeps the outcome it started with\./.test(band) && /data-band-operation/.test(band), "the band says which outcome the running setup has and that the select is for the next one");
  ok(/Start a fresh setup with this outcome/.test(band) && /onFresh=\{\(\) => \{\s*hub\.reset\(/.test(fe), "a fresh setup is an explicit, separate action (a new fixture hub)");
  ok(/setApplyScenario\(apply: string\)/.test(hubSrc) && /op\.scenario/.test(hubSrc) && /epoch\(\)/.test(hubSrc), "scenario bound per operation; epoch for a new fixture hub");
  ok(/\(historical\)/.test(applySrc) && /data-historical/.test(applySrc) && /shownKey/.test(applySrc), "historical evidence marked; completion reveals once per operation");
  ok(!/SpatialLayout|SetupAnchor/.test(applySrc), "no parallel apply layout");
}

console.log(`PASS test-ds-v2-first-oe3 (${checks} checks)`);
