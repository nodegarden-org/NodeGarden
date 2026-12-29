/**
 * Onboarding Apply lifecycle — frontend contract.
 *
 * The defect this file exists to prevent
 * --------------------------------------
 * Onboarding used to finish on HTTP 201. `pushConfig` returning meant the
 * wizard rendered "Finishing setup...", and the only way off that screen was a
 * first-reading handoff that armed solely for a garden that happened to be
 * dormant when the node was assigned. So:
 *
 *   - a rejected config sat on "Finishing setup..." forever
 *   - an expired config sat on "Finishing setup..." forever
 *   - a completely SUCCESSFUL setup into a garden that already had a node
 *     reporting sat on "Finishing setup..." forever
 *
 * Every assertion below is a way that can no longer happen. The phase is
 * derived from hub truth about one attempt, and every phase resolves to
 * something the user can act on.
 *
 * What is asserted
 * ----------------
 *   1. Acceptance vs application  201 is not success
 *   2. Every lifecycle state      maps to copy with a next action
 *   3. Revision binding           old success cannot vouch for a new attempt
 *   4. Generation safety          a reassociated node resolves, not spins
 *   5. Terminal/running split     retry never races the hub's own retry
 *   6. Pending is not failure     and the user may leave
 *   7. No fake progress           no percentage anywhere
 *   8. Route-backed recovery      refresh reconstructs from the hub
 *   9. Plan freshness             the reviewed plan is the applied plan
 *  10. No duplicate authority     one model decides the phase
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import React from "react";
import { MemoryRouter } from "react-router-dom";
import { renderToStaticMarkup } from "react-dom/server";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
};
const stubStyles = {
  name: "test-stub-css",
  enforce: "pre",
  resolveId: (id) => (id.endsWith(".css") ? "\0stub-css" : null),
  load: (id) => (id === "\0stub-css" ? "export default {};" : null),
};
const importModule = async (relativePath) => (await runnerImport(
  fileURLToPath(new URL(relativePath, import.meta.url)),
  { root, plugins: [stubStyles] },
)).module;
const source = async (path) => readFile(new URL(path, import.meta.url), "utf8");
const stripComments = (text) => text
  .replace(/\/\*[\s\S]*?\*\//g, "")
  .replace(/^\s*\/\/.*$/gm, "");

const {
  applyPhase,
  applyPresentation,
  isTerminal,
  isRunning,
  retryAllowed,
  TERMINAL_APPLY_KINDS,
} = await importModule("../src/features/onboarding/applyModel.ts");
const { SetupStage } = await importModule(
  "../src/features/onboarding/steps/ApplyStep.tsx",
);
const { buildConfigPayload } = await importModule("../src/lib/configBuilder.ts");
const { wiringPlanChanged } = await importModule("../src/api/nodeConfig.ts");

const ATTEMPT = { commandId: "cmd_a1", configVersion: 42 };

/** A command row as `GET /nodes/{id}/commands/{command_id}` returns one. */
const command = (over = {}) => ({
  command_id: "cmd_a1",
  node_id: "90723c",
  cmd_type: "config",
  delivery_status: "pending",
  ack_status: null,
  ack_reason: null,
  origin: "onboarding",
  expects_ack: true,
  restart_expected: false,
  config_version: 42,
  retry_count: 0,
  retry_of_command_id: null,
  delivery_attempts: 0,
  failure_reason: null,
  created_at: "2026-08-17T12:00:00Z",
  last_sent_at: null,
  acked_at: null,
  terminal_at: null,
  expires_at: "2026-08-24T12:00:00Z",
  retry: { availability: "blocked", reason_code: "already_active", reason_message: "" },
  ...over,
});

const configState = (over = {}) => ({
  sync_status: "pending_delivery",
  desired_version: 42,
  sent_version: null,
  applied_version: null,
  rejected_version: null,
  confirmation_source: null,
  desired_config: null,
  ...over,
});

const phaseOf = (over = {}) => applyPhase({
  attempt: ATTEMPT,
  command: command(),
  configState: configState(),
  provisioningState: "onboarding",
  ...over,
});

// ===========================================================================
// 1. HTTP acceptance is not node acceptance
// ===========================================================================

// A command exists and nothing else has happened. This is the exact moment the
// old code declared victory.
assert.deepEqual(phaseOf(), { kind: "sending" });
assert.equal(isRunning(phaseOf()), true, "a created command is not a finished setup");

// Delivered, unanswered.
assert.deepEqual(
  phaseOf({ command: command({ delivery_status: "sent" }) }),
  { kind: "waiting" },
);

// Acked applied, but the config state has not recorded it yet. Neither
// outcome may be claimed from a partial read.
assert.deepEqual(
  phaseOf({
    command: command({ delivery_status: "completed", ack_status: "applied" }),
  }),
  { kind: "waiting" },
);

// Acked and recorded, but the node is not promoted yet.
assert.deepEqual(
  phaseOf({
    command: command({ delivery_status: "completed", ack_status: "applied" }),
    configState: configState({ sync_status: "in_sync", applied_version: 42 }),
  }),
  { kind: "waiting" },
);

// All three agree. Only now.
assert.deepEqual(
  phaseOf({
    command: command({ delivery_status: "completed", ack_status: "applied" }),
    configState: configState({ sync_status: "in_sync", applied_version: 42 }),
    provisioningState: "provisioned",
  }),
  { kind: "succeeded" },
);

// ===========================================================================
// 2. Every lifecycle state resolves, and says something a person can act on
// ===========================================================================

assert.deepEqual(
  phaseOf({
    command: command({
      delivery_status: "failed",
      ack_status: "rejected",
      ack_reason: "pin 34 already in use",
    }),
  }),
  { kind: "rejected", reason: "pin 34 already in use" },
);

assert.deepEqual(
  phaseOf({ command: command({ delivery_status: "expired", failure_reason: "command_expired" }) }),
  { kind: "expired" },
);

assert.deepEqual(
  phaseOf({
    command: command({ delivery_status: "failed", failure_reason: "firmware_not_supported" }),
  }),
  { kind: "unsupported" },
);

assert.deepEqual(
  phaseOf({ command: command({ delivery_status: "superseded" }) }),
  { kind: "superseded" },
);

// The hub retries config delivery itself, on a backoff, for as long as the
// command lives. That is a distinct thing to say — and it is why no Retry
// button appears here.
assert.deepEqual(
  phaseOf({
    command: command({
      delivery_status: "pending",
      delivery_attempts: 2,
      failure_reason: "ack_timeout",
    }),
  }),
  { kind: "retrying", attempts: 2 },
);

// No phase is a dead end: each has copy, and each terminal failure offers a
// way forward.
for (const kind of TERMINAL_APPLY_KINDS) {
  const phase = kind === "rejected"
    ? { kind, reason: "because" }
    : kind === "failed"
      ? { kind, message: "boom" }
      : kind === "plan_changed"
        ? { kind, plan: null }
        : { kind };
  const shown = applyPresentation(phase);
  assert.ok(shown.title && shown.body, `${kind} has copy`);
  assert.equal(isTerminal(phase), true, `${kind} is terminal`);
  assert.doesNotMatch(shown.title, /^(failed|rejected|expired|superseded)$/i,
    `${kind} does not surface a backend enum as its headline`);
  if (kind !== "succeeded") {
    assert.equal(shown.failed, true, `${kind} is reported as not-completed`);
  }
}

// "Finishing setup..." is gone as a concept, not merely reworded.
for (const kind of TERMINAL_APPLY_KINDS) {
  const phase = kind === "rejected"
    ? { kind, reason: null }
    : kind === "failed"
      ? { kind, message: "x" }
      : kind === "plan_changed"
        ? { kind, plan: null }
        : { kind };
  assert.equal(applyPresentation(phase).busy, false,
    `${kind} must not render as still working`);
}

// ===========================================================================
// 3. Success binds to the attempted revision, never to standing truth
// ===========================================================================

// The critical case. Revision 41 succeeded earlier, so the node is provisioned
// and in_sync. Revision 42 is this attempt and the node REJECTED it. Reading
// `provisioning_state` alone would congratulate the user on a config the node
// refused.
assert.deepEqual(
  phaseOf({
    command: command({
      delivery_status: "failed",
      ack_status: "rejected",
      ack_reason: "unsupported device type",
    }),
    configState: configState({
      sync_status: "rejected",
      desired_version: 42,
      applied_version: 41,
      rejected_version: 42,
    }),
    provisioningState: "provisioned",
  }),
  { kind: "rejected", reason: "unsupported device type" },
);

// And an older APPLIED version cannot satisfy a newer attempt either.
assert.deepEqual(
  phaseOf({
    command: command({ delivery_status: "completed", ack_status: "applied" }),
    configState: configState({ sync_status: "in_sync", applied_version: 41 }),
    provisioningState: "provisioned",
  }),
  { kind: "waiting" },
  "a previous revision's success is not this attempt's success",
);

// ===========================================================================
// 4. A node that reassociated mid-setup resolves rather than spinning
// ===========================================================================

assert.deepEqual(
  phaseOf({ command: undefined, attemptGone: true }),
  { kind: "attempt_gone" },
);
assert.equal(isTerminal({ kind: "attempt_gone" }), true);
assert.equal(retryAllowed({ kind: "attempt_gone" }), true);

// A read that has simply not returned yet is NOT the same thing.
assert.deepEqual(phaseOf({ command: undefined }), { kind: "preparing" });
assert.equal(isRunning({ kind: "preparing" }), true);

// ===========================================================================
// 5. Retry never races the hub
// ===========================================================================

for (const phase of [
  { kind: "preparing" },
  { kind: "sending" },
  { kind: "waiting" },
  { kind: "retrying", attempts: 1 },
]) {
  assert.equal(retryAllowed(phase), false,
    `${phase.kind} must not offer a competing retry`);
  assert.equal(isRunning(phase), true);
}
assert.equal(retryAllowed({ kind: "succeeded" }), false,
  "a successful setup is not retried");
for (const phase of [
  { kind: "rejected", reason: null },
  { kind: "expired" },
  { kind: "unsupported" },
  { kind: "failed", message: "x" },
]) {
  assert.equal(retryAllowed(phase), true, `${phase.kind} may be retried`);
}

// ===========================================================================
// 6. Pending is not failure, and the user may leave
// ===========================================================================

const waitingEarly = applyPresentation({ kind: "waiting" }, 1_000);
const waitingLate = applyPresentation({ kind: "waiting" }, 40_000);
assert.equal(waitingEarly.failed, false);
assert.equal(waitingLate.failed, false, "a long wait is still not a failure");
assert.notEqual(waitingEarly.body, waitingLate.body,
  "a long wait gets more context, not the same sentence forever");
assert.match(waitingLate.body, /leave this page/i);

function stage(phase, persistent = true) {
  const node = {node_id:"90723c", board_profile_id:"bp_devkit30",board_identity_source:"reported",garden_id:"g"};
  return renderToStaticMarkup(React.createElement(MemoryRouter, null, React.createElement(SetupStage, {
    node, phase, name:"Basil",garden:"Terrace",system:null,
    read:persistent ? {command:command({ack_reason:phase.reason})} : undefined,
    onReviewSetup:()=>{},onReviewWiring:()=>{},
  })));
}
for (const kind of ["waiting","retrying","sending"]) {
  const markup = stage({kind,attempts:1});
  assert.match(markup, /leave this page/);
  assert.match(markup, /Your hub keeps going/);
  assert.doesNotMatch(markup, /Try again/);
}
assert.doesNotMatch(stage({kind:"preparing"},false), /leave this page/);
assert.doesNotMatch(stage({kind:"unknown",message:"Checking"},false), /leave this page|Try again/);

// ===========================================================================
// 7. No fake progress
// ===========================================================================

for (const [phase, elapsed] of [
  [{ kind: "preparing" }, 0],
  [{ kind: "sending" }, 5_000],
  [{ kind: "waiting" }, 30_000],
  [{ kind: "retrying", attempts: 3 }, 120_000],
  [{ kind: "succeeded" }, 0],
]) {
  const shown = applyPresentation(phase, elapsed);
  const text = `${shown.title} ${shown.body}`;
  assert.doesNotMatch(text, /\d+\s*%/, "no invented percentage");
  assert.doesNotMatch(text, /\bstep \d+ of \d+\b/i, "no invented step count");
}
const applyStepSource = stripComments(
  await source("../src/features/onboarding/steps/ApplyStep.tsx"),
);
assert.doesNotMatch(applyStepSource, /progress|percent|<progress/i,
  "the apply screen has no progress bar to mislead with");

// ===========================================================================
// 8. Success and failure survive a refresh, because neither is stored locally
// ===========================================================================

const wizardSource = await source("../src/features/onboarding/OnboardingWizard.tsx");
const wizardCode = stripComments(wizardSource);

// The attempt's IDENTITY is in the URL; its OUTCOME never is.
assert.match(wizardCode, /params\.set\("command", attempt.commandId\)/);
assert.match(wizardCode, /params\.set\("cv", String\(attempt.configVersion\)\)/);
assert.match(wizardCode, /params\.set\("request", attempt.requestId\)/);
assert.doesNotMatch(wizardCode, /finishRequested|setFinishRequested/,
  "the boolean that could not be resolved is gone");
assert.doesNotMatch(wizardCode, /useState<[^>]*succeeded|isDone|isProvisioned|configApplied/,
  "no local completion flag can contradict the hub");

// A refresh with nothing to watch recovers the running command from the hub
// rather than losing the operation.
assert.match(wizardCode, /getNodeCommands[\s\S]*active:\s*true/);
const applyHookSource = stripComments(
  await source("../src/features/onboarding/useOnboardingApply.ts"),
);
assert.match(applyHookSource, /active: true/,
  "only a command the hub is still working on may be adopted");

// ===========================================================================
// 9. The reviewed plan is the applied plan
// ===========================================================================

const built = buildConfigPayload(
  {
    powerPolicy: "wired", intervalMode: "standard", standardInterval: 300,
    snapshotResolution: "uxga", storageMode: "hub", snapshotInterval: 900,
    streamResolution: "vga",
  },
  false,
  { devices: [{ instance_key: "air#1", recipe_id: "air_bme280_compatible", recipe_version: 1, match_provenance: { match_method: "auto_detected" } }] },
  "fp_deadbeef",
);
assert.equal(built.expected_plan_fingerprint, "fp_deadbeef",
  "apply carries the identity of the plan that was on screen");
assert.deepEqual(built.devices, {}, "the hub still owns the device map");

// Without a plan there is nothing to pin, and nothing is claimed.
const noSensors = buildConfigPayload(
  { powerPolicy: "wired", intervalMode: "standard", standardInterval: 300,
    snapshotResolution: "uxga", storageMode: "hub", snapshotInterval: 900,
    streamResolution: "vga" },
  false, null, null,
);
assert.equal(noSensors.expected_plan_fingerprint, undefined);
assert.equal(noSensors.wiring_request, undefined);

// The hub's refusal is recognised and routed back to the wiring guide.
const refusal = wiringPlanChanged({
  status: 409,
  detail: {
    error: "wiring_plan_changed",
    message: "changed",
    wiring_plan: { node_id: "90723c" },
  },
});
assert.equal(refusal.error, "wiring_plan_changed");
assert.deepEqual(refusal.wiring_plan, { node_id: "90723c" });
assert.equal(wiringPlanChanged({ status: 409, detail: { error: "config_pending" } }), null,
  "an unrelated 409 is not a plan change");
assert.equal(wiringPlanChanged({ status: 422, fieldErrors: [] }), null);

const changedMarkup = stage({kind:"plan_changed",plan:null},false);
assert.match(changedMarkup,/Review the updated wiring/);
assert.match(changedMarkup,/wiring plan changed/i);
const successMarkup = stage({kind:"succeeded"});
assert.match(successMarkup,/Setup complete/);
assert.match(successMarkup,/Go to my garden/);
assert.match(successMarkup,/Set up another node/);
assert.doesNotMatch(successMarkup,/leave this page|first reading|waiting for data|receiving/i);
const rejectedMarkup = stage({kind:"rejected",reason:"pin conflict"});
assert.match(rejectedMarkup,/Review settings/);
assert.match(rejectedMarkup,/Check the wiring/);
assert.doesNotMatch(rejectedMarkup,/Go to my garden|Try again/);
assert.match(rejectedMarkup,/pin conflict/);
assert.match(rejectedMarkup,/Technical details/);
assert.match(rejectedMarkup,/aria-live="polite"/);
// Raw command fields may be displayed in technical details. Decisions belong to setupPhase.
assert.match(applyStepSource, /setupPhase\(fresh,attempt,read\)/);
assert.doesNotMatch(applyStepSource, /(?:delivery_status|ack_status|sync_status|provisioning_state)\s*[!=]==/);
console.log("Onboarding apply lifecycle contract checks passed.");
