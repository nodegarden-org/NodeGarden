/**
 * Flash experience contract — what the flash UI is allowed to claim.
 *
 * The defects this guards, all of which shipped:
 *
 *   · a bar that stretched 0–100% over the whole job, jumped to a hardcoded
 *     20% when the erase returned, and then never moved because the parser
 *     could not match the installed esptool;
 *   · a stage renderer whose `default:` branch made `writing_firmware` — the
 *     stage a flash spends nearly all its time in — read "Preparing...";
 *   · "Flash complete" presented as "the Node is ready", when the node had
 *     not yet joined Wi-Fi and might never;
 *   · form controls with no labels;
 *   · an OTA tab offering an Update button that could only ever refuse;
 *   · a board picker advertising camera support that does not exist;
 *   · a Web Serial path that read the chip name and never compared it.
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
};
const importModule = async (relativePath) => (await runnerImport(
  fileURLToPath(new URL(relativePath, import.meta.url)),
  { root },
)).module;
const source = async (path) => readFile(new URL(path, import.meta.url), "utf8");

/**
 * Source with comments removed.
 *
 * Checks about what the UI *says* have to look at rendered copy, not at
 * documentation — a comment explaining which raw error must never be shown
 * would otherwise trip the check that it is never shown.
 */
const rendered = (text) => text
  .replace(/\/\*[\s\S]*?\*\//g, "")
  .replace(/^\s*\/\/.*$/gm, "");

const stages = await importModule("../src/features/firmware/flashStages.ts");
const boards = await importModule("../src/features/firmware/boardGuidance.ts");
const chip = await importModule("../src/features/firmware/chipCompatibility.ts");

const hubDirect = await source("../src/features/firmware/HubDirectFlash.tsx");
const progress = await source("../src/features/firmware/FlashProgress.tsx");
const failure = await source("../src/features/firmware/FlashFailureNotice.tsx");
const handoff = await source("../src/features/firmware/NodeHandoff.tsx");
const picker = await source("../src/features/firmware/BoardPicker.tsx");
const page = await source("../src/features/firmware/FirmwarePage.tsx");
const webSerial = await source("../src/features/firmware/WebSerialFlash.tsx");

let checks = 0;
const check = (fn) => { fn(); checks += 1; };

// ---------------------------------------------------------------------------
// Every backend stage is mapped explicitly (§19, §60)
// ---------------------------------------------------------------------------

const BACKEND_STAGES = [
  "preparing", "connecting", "erasing", "writing",
  "verifying", "restarting", "completed", "failed",
];

check(() => {
  for (const stage of BACKEND_STAGES) {
    const presented = stages.FLASH_STAGES[stage];
    assert.ok(presented, `backend stage '${stage}' has no presentation`);
    assert.ok(presented.label && presented.label.length > 2,
      `stage '${stage}' needs a real label`);
    assert.ok(presented.detail && presented.detail.length > 5,
      `stage '${stage}' needs a real description`);
  }
});

check(() => {
  assert.deepEqual(Object.keys(stages.FLASH_STAGES).sort(),
    [...BACKEND_STAGES].sort(),
    "the stage map must cover exactly the stages the hub reports — no more, " +
    "no fewer");
});

check(() => {
  // The specific regression: writing must not read as preparing.
  assert.notEqual(stages.FLASH_STAGES.writing.label,
    stages.FLASH_STAGES.preparing.label,
    "writing rendered as 'Preparing' is the bug this replaced");
  assert.match(stages.FLASH_STAGES.writing.label, /writ/i);
  assert.match(stages.FLASH_STAGES.erasing.label, /eras/i);
  assert.match(stages.FLASH_STAGES.connecting.label, /connect/i);
  assert.match(stages.FLASH_STAGES.verifying.label, /verif/i);
  assert.match(stages.FLASH_STAGES.restarting.label, /restart/i);
});

// ---------------------------------------------------------------------------
// Only writing shows a number (§17, §18, §19)
// ---------------------------------------------------------------------------

check(() => {
  const measured = BACKEND_STAGES.filter((s) => stages.FLASH_STAGES[s].measured);
  assert.deepEqual(measured, ["writing", "completed"],
    "only the write phase measures itself; completion is terminal");
});

const statusFor = (stage, percent, extra = {}) => ({
  session_id: "fs_test", port: "/dev/ttyUSB0", status: "running",
  stage, reached_stage: stage, progress_percent: percent, elapsed_seconds: 12,
  board_profile_id: "bp_devkit30", firmware_target: "esp32",
  firmware_version: "0.1.0", firmware_build_hash: "abc1234",
  intent: "install", node_id: null, detected_node_id: null, chip: "ESP32",
  started_at: "2026-08-18T12:00:00Z", finished_at: null,
  technical_log: [], error: null, ...extra,
});

check(() => {
  for (const stage of ["preparing", "connecting", "erasing", "verifying",
                       "restarting"]) {
    // Even when a percentage is somehow present, an indeterminate stage
    // must not render one.
    assert.equal(stages.displayPercent(statusFor(stage, 20)), null,
      `stage '${stage}' must never show a percentage`);
    assert.equal(stages.displayPercent(statusFor(stage, 0)), null,
      `stage '${stage}' must not show 0% either`);
  }
});

check(() => {
  assert.equal(stages.displayPercent(statusFor("writing", 37)), 37,
    "a measured write percentage must be shown as reported");
  assert.equal(stages.displayPercent(statusFor("writing", null)), null,
    "a write with no measurement yet must show nothing, not 0");
});

check(() => {
  // The exact fabricated constant that used to appear.
  assert.doesNotMatch(rendered(progress), /\b20\b\s*%/,
    "no hardcoded 20% may survive in the progress renderer");
  assert.doesNotMatch(rendered(hubDirect), /progress[^;]*=\s*20\b/i,
    "no hardcoded progress constant in the flash flow");
});

check(() => {
  assert.match(progress, /progress_percent|displayPercent/,
    "the renderer must read the hub's measurement rather than deriving one");
  assert.doesNotMatch(rendered(progress), /Math\.min\(\s*9\d/,
    "no capped fake progress crawl");
});

// ---------------------------------------------------------------------------
// Progress accessibility (§20)
// ---------------------------------------------------------------------------

check(() => {
  assert.match(progress, /<progress/,
    "a measured phase must use a real progress element");
  assert.match(progress, /role="progressbar"/,
    "an indeterminate phase must still expose progressbar semantics");
  assert.match(progress, /aria-valuetext=/,
    "progress must carry text a screen reader can read");
  assert.match(progress, /aria-live="polite"/,
    "stage changes must be announced");
});

check(() => {
  assert.equal(typeof stages.progressValueText, "function");
  const text = stages.progressValueText(statusFor("erasing", null));
  assert.match(text, /eras/i);
  assert.doesNotMatch(text, /\d+\s*percent/,
    "an indeterminate stage must not announce a percentage");
  assert.match(stages.progressValueText(statusFor("writing", 37)),
    /37 percent/);
});

check(() => {
  assert.match(failure, /role="alert"/,
    "a failed flash must be announced as an alert");
  assert.match(hubDirect, /tabIndex=\{-1\}/,
    "focus must move to the outcome when a flash finishes");
});

// ---------------------------------------------------------------------------
// Form accessibility (§21)
// ---------------------------------------------------------------------------

check(() => {
  for (const id of ["fp-port", "fp-ssid", "fp-wifi-password"]) {
    assert.match(hubDirect, new RegExp(`htmlFor="${id}"`),
      `control '${id}' needs a label`);
    assert.match(hubDirect, new RegExp(`id="${id}"`),
      `label for '${id}' needs a matching control id`);
  }
});

check(() => {
  assert.match(picker, /<legend/,
    "a group of board radios needs a legend, not a bare label");
  assert.match(picker, /htmlFor=\{inputId\}/,
    "each board radio needs its own label");
});

check(() => {
  // The faux tablist is gone; there is one flash path on the standard page.
  assert.doesNotMatch(rendered(page), /fw-method-tabs/,
    "the faux flash-method tabs were replaced by the USB installation route");
});

// ---------------------------------------------------------------------------
// Password handling (§22, §24)
// ---------------------------------------------------------------------------

check(() => {
  assert.match(hubDirect, /type=\{showPassword \? "text" : "password"\}/,
    "the password field needs a working show/hide");
  assert.match(hubDirect, /aria-pressed=\{showPassword\}/,
    "the reveal control must expose its state");
});

check(() => {
  assert.doesNotMatch(rendered(page), /wifi_password_cached/,
    "the 'Cached' chip claimed a cache the user could not use; it is gone");
  assert.doesNotMatch(rendered(page), /\bCached\b/,
    "no cache claim without a user-visible benefit");
});

// ---------------------------------------------------------------------------
// Flash complete is not Node online (§31, §33)
// ---------------------------------------------------------------------------

check(() => {
  assert.match(handoff, /Firmware installed/,
    "success copy states what was actually proven");
  assert.match(handoff, /written and verified/,
    "success explains what 'installed' means");
  assert.doesNotMatch(rendered(handoff), /Node (is )?ready/i,
    "'Node ready' before discovery conflates two different truths");
});

// ---------------------------------------------------------------------------
// A finished flash reports where it got to (§30, §33)
// ---------------------------------------------------------------------------

check(() => {
  const failedAtWriting = statusFor("failed", null, {
    status: "failed", reached_stage: "writing",
  });
  assert.equal(stages.stageStanding("connecting", failedAtWriting), "done",
    "phases the flash actually completed must not read as 'waiting'");
  assert.equal(stages.stageStanding("erasing", failedAtWriting), "done");
  assert.equal(stages.stageStanding("writing", failedAtWriting), "stopped",
    "the phase it stopped in must be named, not left 'in progress'");
  assert.equal(stages.stageStanding("verifying", failedAtWriting), "pending",
    "phases that never ran did not fail either");
});

check(() => {
  assert.match(rendered(progress), /running && \(/,
    "the moving indicator must not keep sweeping after a flash has stopped");
});

check(() => {
  assert.match(handoff, /Waiting for this Node to join/,
    "joining the network is a separate, visible state");
  assert.match(handoff, /couldn’t confirm a matching announcement/,
    "a timeout must be reported honestly");
  assert.match(handoff, /installed successfully/,
    "a discovery timeout must not retroactively fail the flash");
});

check(() => {
  assert.match(handoff, /2\.4 GHz/,
    "a node that never appears is usually a 2.4 GHz problem; say so");
});

// ---------------------------------------------------------------------------
// Failure presentation (§28, §29, §30)
// ---------------------------------------------------------------------------

check(() => {
  assert.match(failure, /failure\.message/,
    "the primary copy is the hub's classified message");
  assert.match(failure, /failure\.next_action/,
    "every failure must offer a next action");
  assert.match(failure, /Technical details/,
    "diagnostics belong behind a disclosure");
  assert.match(failure, /aria-expanded=\{showTechnical\}/,
    "the disclosure must expose its state");
});

check(() => {
  assert.match(failure, /node_needs_reflash/,
    "a write that failed after the erase must warn the Node will not boot");
});

check(() => {
  assert.doesNotMatch(rendered(failure), /CalledProcessError|Traceback|argv/,
    "raw Python detail must never be primary copy");
});

// ---------------------------------------------------------------------------
// Session survives a reload (§44, §46)
// ---------------------------------------------------------------------------

check(() => {
  assert.match(hubDirect, /flash_session/,
    "the active session must be route-backed so a reload can resume it");
  assert.match(hubDirect, /useSearchParams/,
    "session identity lives in the URL, not in volatile component state");
});

check(() => {
  assert.match(hubDirect, /result of that flash is unknown/,
    "a hub restart mid-flash must be reported as unknown, never as success");
  assert.match(hubDirect, /err\.status === 404/,
    "a missing session must be distinguished from a transient poll failure");
});

// ---------------------------------------------------------------------------
// Port busy (§13)
// ---------------------------------------------------------------------------

check(() => {
  assert.match(hubDirect, /409/,
    "a busy port must be surfaced with its own copy");
  assert.match(hubDirect, /already running on that USB port/,
    "the busy message must say what is in the way");
});

// ---------------------------------------------------------------------------
// No OTA control that can only refuse (§43, revised for P7)
// ---------------------------------------------------------------------------
//
// USB and the library have separate routes under the same hardware header.
const usb = await source("../src/features/firmware/UsbInstall.tsx");
const model = await source("../src/features/firmware/firmwareModel.ts");

check(() => {
  assert.doesNotMatch(rendered(page), /firmware_not_supported|OTA Updates|Advanced/);
  assert.match(rendered(page), /<UsbInstall \/>/);
  assert.match(rendered(usb), /<HubDirectFlash/);
  assert.match(rendered(usb), /<WebSerialFlash/);
  assert.match(rendered(usb), /reinstallNodeId=\{nodeId\}/);
  assert.match(rendered(usb), /node\.pending_ota/);
  assert.doesNotMatch(rendered(usb), /wifi_password_cached|fw-method-tabs/);
});

check(() => {
  assert.match(rendered(model), /if \(status.ota_support.enabled\) return null/);
  assert.match(rendered(model), /reinstalled over USB/);
  assert.match(rendered(page), /showReady = !gate && card.target !== null/);
  assert.match(rendered(page), /showReady && selected.length > 0/);
});

// ---------------------------------------------------------------------------
// ESP32-CAM is offered, as a camera board (§27, revised after hardware)
// ---------------------------------------------------------------------------

check(() => {
  // Camera firmware now exists and has been accepted on a physical
  // AI-Thinker ESP32-CAM, so the board a person is holding is pickable.
  assert.equal(boards.isStandardFlashBoard("bp_esp32cam"), true,
    "ESP32-CAM is qualified and must be offered on the standard flash path");
  for (const id of ["bp_devkit30", "bp_devkit38", "bp_firebeetle"]) {
    assert.equal(boards.isStandardFlashBoard(id), true,
      `${id} is a supported flash target and must be offered`);
  }
  assert.equal(boards.isStandardFlashBoard("bp_unknown_board"), false,
    "an unqualified board is still not offered");
});

check(() => {
  const guidance = boards.boardGuidance("bp_esp32cam");
  assert.ok(guidance, "the ESP32-CAM needs recognition help like any board");
  assert.equal(guidance.role, "Camera only",
    "the ESP32-CAM must be presented as camera-oriented, never as a normal " +
    "general-purpose sensor board");
  assert.equal(guidance.pinCount, 16);
  assert.doesNotMatch(
    JSON.stringify(guidance), /GPIO\s*\d|\bpin\s*\d+/i,
    "board guidance is recognition help and never a second pin authority");
});

check(() => {
  assert.match(picker, /guidance\?\.role/,
    "the picker must surface a board's role when it has one");
  assert.doesNotMatch(rendered(page), /has_camera && <Chip>Camera<\/Chip>/,
    "the board list must not derive a Camera label from the legacy flag");
});

// ---------------------------------------------------------------------------
// Board guidance is recognition help, not a second pin authority (§26)
// ---------------------------------------------------------------------------

check(() => {
  assert.equal(boards.boardGuidance("bp_devkit30").pinCount, 30);
  assert.equal(boards.boardGuidance("bp_devkit38").pinCount, 38);
  assert.equal(boards.boardGuidance("bp_unknown_board"), null,
    "an unknown profile gets no guidance, and must not break the picker");
});

check(() => {
  assert.match(picker, /I'm not sure/,
    "a beginner needs a way out of the board choice");
});

// ---------------------------------------------------------------------------
// Web Serial chip validation (§48)
// ---------------------------------------------------------------------------

check(() => {
  assert.equal(chip.chipFamilyMismatch("ESP32-D0WD-V3", "esp32"), null,
    "a classic ESP32 revision must be accepted for an esp32 plan");
  assert.equal(chip.chipFamilyMismatch("ESP32", "esp32"), null);
  assert.ok(chip.chipFamilyMismatch("ESP32-S3", "esp32"),
    "an ESP32-S3 must never be written with an ESP32 target bundle");
  assert.ok(chip.chipFamilyMismatch("ESP32-C3", "esp32"));
  assert.ok(chip.chipFamilyMismatch("ESP8266", "esp32"));
  assert.equal(chip.chipFamilyMismatch(undefined, "esp32"), null,
    "an unreported chip is not evidence of a wrong board");
});

check(() => {
  assert.match(webSerial, /chipFamilyMismatch\(/,
    "Web Serial must compare the connected chip to the plan");
  const flashBody = webSerial.slice(0, webSerial.indexOf("writeFlash"));
  assert.ok(flashBody.includes("chipFamilyMismatch"),
    "the chip check must happen before anything is written or erased");
});

// ---------------------------------------------------------------------------
// Serial device honesty (§25)
// ---------------------------------------------------------------------------

check(() => {
  assert.doesNotMatch(rendered(hubDirect), /ESP32 USB serial/,
    "the UI must not relabel every serial device as an ESP32");
  assert.match(hubDirect, /device\.description/,
    "the hub's truthful description is what gets shown");
});

// ---------------------------------------------------------------------------
// Reinstall framing (§36)
// ---------------------------------------------------------------------------

check(() => {
  assert.match(hubDirect, /erases the software and local settings/,
    "a reinstall must state what it erases before it erases it");
  assert.match(hubDirect, /keeps its name, Garden assignment and history/,
    "and what it keeps");
  assert.doesNotMatch(rendered(hubDirect), /NVS|nvs_/,
    "no partition terminology in grower-facing copy");
});

check(() => {
  assert.match(hubDirect, /Erase and reinstall firmware/,
    "the destructive action must name itself");
});

console.log(`flash experience contract: ${checks} checks passed`);
