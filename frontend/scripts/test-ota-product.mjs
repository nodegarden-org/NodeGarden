/**
 * OTA product contract (P7) — what the OTA surfaces may claim and send.
 *
 * Every fixture under src/api/__fixtures__/ota-*.json is a response of the
 * real Hub routes (hub/tests/test_ota_frontend_contract.py generates them and
 * fails when the Hub's shape drifts from them). Rendering uses those
 * responses as they are; nothing here talks to a live appliance.
 *
 * Guards:
 *   · one request key per confirmed request, reused unchanged on retry;
 *   · the artifact SHA shown in the confirmation is the one sent;
 *   · partial acceptance, rejection and replay are reported per node;
 *   · no Update control while the hub gate is closed;
 *   · the unresolved and the latest finished operation both stay visible,
 *     from the status alone (a reload needs no client state);
 *   · success only for `succeeded`; unknown stays unknown; no percentages;
 *   · re-anchor only where the hub says available, refusals by their codes,
 *     and no promise that USB clears a hub-side hold or counter;
 *   · ota_operation_changed invalidates the OTA reads; open views poll;
 *   · a USB-only firmware still uploads and installs over USB.
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
};
// Components import their stylesheets; the runner has no CSS pipeline, so
// those imports resolve to an empty module (as in test-settings-surface).
const stubStyles = {
  name: "stub-styles",
  enforce: "pre",
  // The Node runner cannot import esptool-js's browser entry. Fail if
  // rendering a firmware overview ever attempts to construct a USB driver.
  resolveId: (id) => id === "./WebSerialFlash" ? "\0no-usb.js" : id.endsWith(".css") ? "\0stub-styles.js" : null,
  load: (id) => id === "\0no-usb.js"
    ? 'export function WebSerialFlash() { throw Error("Unexpected serial access") }'
    : id === "\0stub-styles.js" ? "export default {};" : null,
};
const importModule = async (relativePath) => (await runnerImport(
  fileURLToPath(new URL(relativePath, import.meta.url)),
  { root, plugins: [stubStyles] },
)).module;
const source = (path) => readFile(new URL(path, import.meta.url), "utf8");
const fixture = async (name) => JSON.parse(await source(`../src/api/__fixtures__/${name}.json`));
const rendered = (text) => text
  .replace(/\/\*[\s\S]*?\*\//g, "")
  .replace(/^\s*\/\/.*$/gm, "");

const presentation = await importModule("../src/features/firmware/otaPresentation.ts");
const receipt = await importModule("../src/features/firmware/otaReceipt.ts");
const flowModel = await importModule("../src/features/firmware/otaRequestFlow.ts");
const { NodeOtaView } = await importModule("../src/features/firmware/NodeOtaPanel.tsx");
const { Overview } = await importModule("../src/features/firmware/FirmwarePage.tsx");
const { lookOf, firmwareNodes, revalidate, selectAllReady } = await importModule("../src/features/firmware/firmwareModel.ts");
const { livingOta, recoveryFor, nextStep } = await importModule("../src/features/firmware/otaLiving.ts");
const { searchLibrary, releaseOrder } = await importModule("../src/features/firmware/library.ts");
const { OtaLifecycle } = await importModule("../src/features/firmware/OtaLifecycle.tsx");
const { OtaRecovery } = await importModule("../src/features/firmware/OtaRecovery.tsx");
const { OtaRequestOutcome } = await importModule("../src/features/firmware/OtaUpdateRequest.tsx");
const { UploadVerdict } = await importModule("../src/features/firmware/UploadVerdict.tsx");
const { WS_EVENT_MAP } = await importModule("../src/providers/wsEventMap.ts");
const { firmwareKeys } = await importModule("../src/hooks/useFirmware.ts");
const { nodeDetailKeys } = await importModule("../src/hooks/nodeDetailKeys.ts");
const firmwareApi = await importModule("../src/api/firmware.ts");
const { ApiClientError } = await importModule("../src/api/client.ts");

const production = await fixture("ota-status-production");
const enabled = await fixture("ota-status-enabled");
const afterRequest = await fixture("ota-status-after-request");
const fenced = await fixture("ota-status-fenced");
const partial = await fixture("ota-update-partial");
const replayed = await fixture("ota-update-replayed");
const closedStatus = await fixture("ota-status-closed-gate");
const closedGate = await fixture("ota-update-closed-gate");
const detail = await fixture("ota-operation-detail");
const uploadOk = await fixture("ota-upload-compatible");
const uploadUsb = await fixture("ota-upload-usb-only");

const V1_NODE = "3c71bf";
const byId = (status, id) => status.nodes.find((n) => n.node_id === id);
const noop = () => {};
const IDLE = flowModel.IDLE;

function render(element) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return renderToStaticMarkup(
    React.createElement(MemoryRouter, null,
      React.createElement(QueryClientProvider, { client }, element)),
  ).replace(/<!-- -->/g, "");
}
const text = (html) => html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();

const IMMEDIATE = { availability: "immediate", reason_code: null, reason_message: null };
const nodeView = (status, flow = IDLE, action = IMMEDIATE, nodeId = V1_NODE) => render(
  React.createElement(NodeOtaView, {
    nodeId, status, action, flow,
    onRequest: noop, onConfirm: noop, onCancel: noop, onRetry: noop, onDismiss: noop,
  }));
// Add only the optional selected-file fields to the historical wire fixtures.
// Explicit IDs keep the Hub decision independent of the model under test.
function withLibrary(status, readyIds = [V1_NODE]) {
  const file = status.current_firmware;
  return { ...status, library: { entries: file ? [{
    ...file, verdict: status.current_firmware_ota_v1, current: true,
  }] : [], listable: true, selected_sha256: file?.sha256 ?? null,
  ready_node_ids: readyIds, current_node_ids: status.nodes.filter(n => n.is_current).map(n => n.node_id),
  blocked_reason: null, config_unconfirmed_node_ids: [] } };
}
function fleetView(raw) {
  const status = raw.library ? raw : withLibrary(raw);
  return render(React.createElement(Overview, {
    read: { status, library: status.library, live: true, loading: false, at: 1, refresh: noop },
    head: React.createElement("header"), explicit: null, onChoose: noop, gone: null,
    look: id => lookOf(undefined, id, status),
  }));
}
const cards = status => firmwareNodes(status, id => lookOf(undefined, id, status));

let checks = 0;
const check = async (name, fn) => {
  try { await fn(); } catch (error) { error.message = `${name}: ${error.message}`; throw error; }
  checks += 1;
};

const ARTIFACT = presentation.currentArtifact(enabled);

// ---------------------------------------------------------------------------
// Request key, SHA binding, duplicate submission, retry
// ---------------------------------------------------------------------------

await check("a fresh key per confirmed request, from getRandomValues", () => {
  const a = flowModel.newRequestKey();
  const b = flowModel.newRequestKey();
  assert.match(a, /^ui-[0-9a-f]{32}$/);
  assert.notEqual(a, b);
  assert.equal(flowModel.newRequestKey((bytes) => bytes.fill(0xab)), `ui-${"ab".repeat(16)}`);
});

await check("the request carries the confirmed artifact and nodes", () => {
  const request = flowModel.buildUpdateRequest([V1_NODE, V1_NODE, "n1"], ARTIFACT.sha256, "ui-k");
  assert.deepEqual(request, { node_ids: [V1_NODE, "n1"], artifact_sha256: ARTIFACT.sha256, request_key: "ui-k" });
  assert.throws(() => flowModel.buildUpdateRequest([], ARTIFACT.sha256, "ui-k"));
  assert.throws(() => flowModel.buildUpdateRequest(Array.from({ length: 65 }, (_, i) => `n${i}`), ARTIFACT.sha256, "ui-k"));
  assert.throws(() => flowModel.buildUpdateRequest([V1_NODE], "ABC", "ui-k"));
  assert.throws(() => flowModel.buildUpdateRequest([V1_NODE], ARTIFACT.sha256, "has space"));
});

await check("confirm, duplicate confirm, retry with the same request", () => {
  const r = flowModel.otaRequestReducer;
  let s = r(IDLE, { type: "open", nodeIds: [V1_NODE], artifact: ARTIFACT });
  assert.equal(s.phase, "confirming");
  const request = flowModel.buildUpdateRequest(s.nodeIds, s.artifact.sha256, "ui-first");
  s = r(s, { type: "confirm", request });
  assert.equal(s.phase, "submitting");
  // A second Confirm (or a second request) while in flight changes nothing.
  const other = flowModel.buildUpdateRequest([V1_NODE], ARTIFACT.sha256, "ui-second");
  assert.equal(r(s, { type: "confirm", request: other }), s);
  assert.equal(r(s, { type: "open", nodeIds: ["n1"], artifact: ARTIFACT }), s);
  assert.equal(r(s, { type: "retry" }), s);
  assert.equal(r(s, { type: "reset" }), s);
  // The hub did not answer: retry re-sends the identical object.
  s = r(s, { type: "failed", error: flowModel.classifyRequestError(new ApiClientError({ kind: "network", status: null, message: "x" })) });
  assert.equal(s.phase, "failed");
  assert.equal(s.error.retryable, true);
  const retried = r(s, { type: "retry" });
  assert.equal(retried.phase, "submitting");
  assert.equal(retried.request, request, "the same request object, key and artifact");
  assert.equal(retried.attempt, 2);
  const done = r(retried, { type: "succeeded", response: replayed });
  assert.equal(done.phase, "done");
  assert.equal(done.request.request_key, "ui-first");
});

await check("a refused request is not retried", () => {
  const r = flowModel.otaRequestReducer;
  for (const [kind, status, code] of [["conflict", 409, "idempotency_conflict"], ["validation", 422, "invalid_artifact"], ["not_found", 404, "artifact_not_found"]]) {
    const error = flowModel.classifyRequestError(new ApiClientError({ kind, status, message: "m", code }));
    assert.equal(error.retryable, false, code);
    assert.equal(error.code, code);
    let s = r(IDLE, { type: "open", nodeIds: [V1_NODE], artifact: ARTIFACT });
    s = r(s, { type: "confirm", request: flowModel.buildUpdateRequest([V1_NODE], ARTIFACT.sha256, "ui-k") });
    s = r(s, { type: "failed", error });
    assert.equal(r(s, { type: "retry" }), s);
  }
  for (const kind of ["gateway", "server_error", "service_unavailable"]) {
    assert.equal(flowModel.classifyRequestError(new ApiClientError({ kind, status: 503, message: "m" })).retryable, true, kind);
  }
});

await check("only the artifact shown can be confirmed", () => {
  const r = flowModel.otaRequestReducer;
  const s = r(IDLE, { type: "open", nodeIds: [V1_NODE], artifact: ARTIFACT });
  const swapped = flowModel.buildUpdateRequest([V1_NODE], "f".repeat(64), "ui-k");
  assert.equal(r(s, { type: "confirm", request: swapped }), s);
  assert.equal(flowModel.artifactChanged(ARTIFACT, { sha256: ARTIFACT.sha256 }), false);
  assert.equal(flowModel.artifactChanged(ARTIFACT, { sha256: "f".repeat(64) }), true);
  assert.equal(flowModel.artifactChanged(ARTIFACT, null), true);
  const checked = withLibrary(enabled);
  assert.deepEqual(revalidate([V1_NODE], cards(checked)).kept, [V1_NODE]);
  checked.library.selected_sha256 = "f".repeat(64);
  assert.deepEqual(revalidate([V1_NODE], cards(checked)).kept, []);
});

await check("the wire body always names artifact and key", async () => {
  const sent = [];
  globalThis.fetch = async (url, init) => {
    sent.push({ url: String(url), init });
    return new Response(JSON.stringify(partial), { status: 202, headers: { "Content-Type": "application/json" } });
  };
  const request = flowModel.buildUpdateRequest([V1_NODE, "n1", "n3"], ARTIFACT.sha256, "ui-wire");
  const answer = await firmwareApi.triggerOtaUpdate(request);
  await firmwareApi.triggerOtaUpdate(request);
  assert.equal(answer.results.length, 3);
  assert.equal(sent.length, 2);
  for (const call of sent) {
    assert.match(call.url, /\/api\/ota\/update$/);
    assert.equal(call.init.method, "POST");
    assert.deepEqual(JSON.parse(call.init.body), {
      node_ids: [V1_NODE, "n1", "n3"], artifact_sha256: ARTIFACT.sha256, request_key: "ui-wire",
    });
  }
  sent.length = 0;
  await firmwareApi.reanchorOtaNode("node/1");
  assert.match(sent[0].url, /\/api\/ota\/nodes\/node%2F1\/reanchor$/);
  assert.equal(sent[0].init.method, "POST");
  assert.equal(sent[0].init.body, undefined, "re-anchor sends no body, no operator label");
  await firmwareApi.getOtaOperation(detail.operation_id);
  assert.match(sent[1].url, new RegExp(`/api/ota/operations/${detail.operation_id}$`));
});

// ---------------------------------------------------------------------------
// Partial acceptance and replay
// ---------------------------------------------------------------------------

await check("N1.3: reload retains rejected targets, excluding a competing operation", () => {
  const key = "ui-" + "a".repeat(32);
  const request = flowModel.buildUpdateRequest(partial.results.map(r => r.node_id), partial.artifact_sha256, key);
  const saved = JSON.parse(JSON.stringify({ request, response: partial }));
  const [accepted, blocked] = partial.results;
  const binding = { ...request, node_ids: [...request.node_ids].sort(),
    operations: [{ node_id: accepted.node_id, operation_id: accepted.operation_id }] };
  assert.ok(blocked.operation_id && blocked.status === "rejected");
  assert.deepEqual(receipt.acceptedIds(request, partial), [accepted.operation_id]);
  assert.deepEqual(receipt.reconcileRequest(key, binding, saved), [accepted.operation_id]);
  assert.equal(receipt.reconcileRequest(key, binding, { request }), null, "missing verdicts stay unknown");
  assert.equal(receipt.reconcileRequest(key, binding), null, "a copied URL cannot imply overall success");
  assert.equal(receipt.reconcileRequest(key, { ...binding, operations: [
    ...binding.operations, { node_id: blocked.node_id, operation_id: blocked.operation_id },
  ] }, saved), null);
  assert.equal(receipt.reconcileRequest(key, { ...binding, request_key: "ui-" + "b".repeat(32) }, saved), null);
  assert.equal(receipt.reconcileRequest(key, { ...binding, artifact_sha256: "1".repeat(64) }, saved), null);
  assert.equal(receipt.reconcileRequest(key, { ...binding, node_ids: [accepted.node_id] }, saved), null);
  assert.equal(receipt.acceptedIds(request, { ...partial, results: [accepted] }), null);
  assert.equal(receipt.acceptedIds(request, { ...partial, results: [blocked, accepted, partial.results[2]] }), null);
  const swapped = structuredClone(partial);
  swapped.results[0].operation.artifact_sha256 = "2".repeat(64);
  assert.equal(receipt.acceptedIds(request, swapped), null);
  const current = structuredClone(partial);
  current.results[2] = { ...current.results[2], status: "already_current", reason: null, reason_code: null };
  assert.deepEqual(receipt.reconcileRequest(key, binding, { request, response: current }), [accepted.operation_id]);
  const refused = structuredClone(current);
  refused.results[0] = { ...blocked, node_id: accepted.node_id };
  assert.deepEqual(receipt.acceptedIds(request, refused), []);
  assert.equal(receipt.reconcileRequest(key, binding, { request, response: refused }), null);
});

await check("N1.3: read-only recovery of accepted targets is distinct from retry", async () => {
  const key = "ui-" + "b".repeat(32);
  const request = flowModel.buildUpdateRequest([V1_NODE], partial.artifact_sha256, key);
  const operation_id = partial.results[0].operation_id;
  const binding = { ...request, operations: [{ node_id: V1_NODE, operation_id }] };
  const previous = globalThis.fetch;
  const calls = [];
  try {
    globalThis.fetch = async (url, init) => {
      calls.push({ url, method: init.method ?? "GET" });
      return new Response(JSON.stringify(binding), { headers: { "content-type": "application/json" } });
    };
    const stored = await firmwareApi.getOtaRequest(key);
    assert.deepEqual(receipt.reconcileRequest(key, stored, { request }), [operation_id]);
    assert.equal(calls.length, 1);
    assert.equal(calls[0].method, "GET");
    assert.ok(String(calls[0].url).endsWith("/api/ota/requests/" + key));
  } finally { globalThis.fetch = previous; }
});

await check("partial acceptance is reported per node", () => {
  assert.deepEqual(flowModel.countResults(partial), { created: 1, replayed: 0, already_current: 0, rejected: 2 });
  const out = text(render(React.createElement(OtaRequestOutcome, {
    response: partial, nodes: enabled.nodes,
  })));
  assert.match(out, /1 requested · 2 not requested/);
  assert.match(out, /Tower Climate Requested The hub accepted the request and created an update for this node\. This says nothing yet about installation\./);
  assert.match(out, /Greenhouse Not requested An update is already in progress on this node\. ota_in_progress/);
  assert.match(out, /Porch Not requested .*node_ota_unsupported/);
  assert.match(out, /A request is not an installation/);
});

await check("a replay names the original operation and creates nothing new", () => {
  assert.equal(replayed.results[0].operation_id, partial.results[0].operation_id);
  const out = text(render(React.createElement(OtaRequestOutcome, {
    response: replayed, nodes: enabled.nodes,
  })));
  assert.match(out, /1 already requested · 2 not requested/);
  assert.match(out, /Already requested This same request had already created the update; nothing new was created\./);
});

await check("a request that got no answer offers the same request again", () => {
  const failed = {
    phase: "failed", attempt: 1, artifact: ARTIFACT,
    request: flowModel.buildUpdateRequest([V1_NODE], ARTIFACT.sha256, "ui-k"),
    error: flowModel.classifyRequestError(new ApiClientError({ kind: "gateway", status: 502, message: "x" })),
  };
  const retry = flowModel.otaRequestReducer(failed, { type: "retry" });
  assert.equal(retry.request, failed.request);
  assert.equal(retry.phase, "submitting");
  assert.match(failed.error.message, /nothing is created twice/);
  const conflict = { ...failed, error: flowModel.classifyRequestError(new ApiClientError({ kind: "conflict", status: 409, message: "x", code: "idempotency_conflict" })) };
  assert.equal(flowModel.otaRequestReducer(conflict, { type: "retry" }), conflict);
  assert.match(conflict.error.message, /Start a new update instead/);
});

// ---------------------------------------------------------------------------
// Fleet: selection, eligibility, closed gate
// ---------------------------------------------------------------------------

await check("fleet selection follows the hub's assessment", () => {
  const html = fleetView(enabled);
  const buttons = [...html.matchAll(/<button [^>]*data-node="([^"]+)"[^>]*aria-pressed="false"/g)];
  assert.deepEqual(buttons.map(m => m[1]), [V1_NODE]);
  assert.deepEqual(revalidate([V1_NODE, "n1"], cards(withLibrary(enabled))).kept, [V1_NODE]);
  assert.doesNotMatch(html, /Review \d+ node/);
  assert.match(text(html), /Installs over the air/);
  assert.match(text(html), /The firmware on this node cannot be updated over the air; it updates over USB\./);
});

await check("every status row remains present including both operation slots in Node Info", () => {
  const html = fleetView(enabled);
  for (const n of enabled.nodes) assert.ok(html.includes('data-node="' + n.node_id + '"'), n.node_id);
  assert.match(text(html), /Updating to/);
  const out = text(render(React.createElement(OtaLifecycle, {node: byId(enabled, "n1")})));
  assert.match(out, /Current update Waiting for node .* Last finished update Rolled back/);
  assert.match(text(html), /We don.*know yet whether it was installed/);
});

await check("production offers the eligible node on both OTA surfaces", () => {
  assert.equal(byId(production, V1_NODE).ota_capability.executor, "ready");
  assert.match(text(nodeView(production)), /Update this node…/);
  assert.deepEqual(selectAllReady(cards(withLibrary(production))).ids, [V1_NODE]);
});

await check("a closed hub gate offers no update control", () => {
  const fleet = fleetView(closedStatus, { selected: new Set([V1_NODE]) });
  assert.doesNotMatch(fleet, /hw-fwcard--select|Review [0-9]+ node/);
  assert.doesNotMatch(text(fleet), /Update \d* ?selected/);
  assert.match(text(fleet), /Over-the-air updates are not enabled on this hub\..*reinstalled over USB/);
  assert.doesNotMatch(fleet.replace(/<details\b[\s\S]*?<\/details>/g, ""), /firmware_not_supported/);
  assert.match(fleet, /Not enabled on this hub · firmware_not_supported/, "the exact gate code is kept in technical information");
  const node = text(nodeView(closedStatus, IDLE, { availability: "blocked", reason_code: "firmware_not_supported", reason_message: "x" }));
  assert.doesNotMatch(node, /Update this node/);
  assert.match(node, /Update Over-the-air updates are not enabled on this hub\./);
  assert.deepEqual(closedGate.results.map((r) => r.reason_code), ["firmware_not_supported"]);
  assert.equal(presentation.nodeUpdateAvailability(byId(closedStatus, V1_NODE), closedStatus).selectable, false);
  // The hub gate wins even over a node entry that claims eligibility.
  const contradictory = { ...closedStatus, nodes: [byId(enabled, V1_NODE)] };
  const gated = presentation.nodeUpdateAvailability(contradictory.nodes[0], contradictory);
  assert.equal(gated.selectable, false);
  assert.equal(gated.reasons[0].code, "firmware_not_supported");
  assert.doesNotMatch(text(nodeView(contradictory)), /Update this node/);
});

await check("an artifact the hub rejects for OTA blocks selection", () => {
  const usbOnly = { ...enabled, current_firmware_ota_v1: { compatible: false, reason_code: "artifact_dv_missing" } };
  const availability = presentation.nodeUpdateAvailability(byId(usbOnly, V1_NODE), usbOnly);
  assert.equal(availability.selectable, false);
  assert.equal(availability.reasons[0].code, "artifact_dv_missing");
  const html = fleetView(usbOnly, { selected: new Set([V1_NODE]) });
  assert.match(text(html), /USB only/);
  assert.doesNotMatch(html, /hw-fwcard--select|Review [0-9]+ node/);
  const none = { ...enabled, current_firmware_ota_v1: null };
  assert.equal(presentation.nodeUpdateAvailability(byId(none, V1_NODE), none).selectable, false);
});

// ---------------------------------------------------------------------------
// Node Detail
// ---------------------------------------------------------------------------

await check("single node: offered only when hub status and assessment agree", () => {
  const offered = text(nodeView(enabled));
  assert.match(offered, /Update this node…/);
  assert.match(offered, /Available firmware 0\.5\.0-qual\.1/);
  const blocked = text(nodeView(enabled, IDLE, { availability: "blocked", reason_code: "ota_in_progress", reason_message: "x" }));
  assert.doesNotMatch(blocked, /Update this node/);
  assert.doesNotMatch(text(nodeView(enabled, IDLE, null)), /Update this node/, "no assessment, no offer");
});

await check("reload: the status alone shows the active request and the last result", () => {
  // A fresh mount after a reload has no client state: IDLE flow, refetched status.
  const tower = text(nodeView(afterRequest, IDLE, { availability: "blocked", reason_code: "ota_in_progress", reason_message: "x" }));
  assert.match(tower, /Current update Waiting for node Waiting to be sent to the node/);
  assert.match(tower, /An update is already in progress on this node\./);
  const greenhouse = text(nodeView(afterRequest, IDLE, null, "n1"));
  assert.match(greenhouse, /Current update Waiting for node .* Last finished update Rolled back/);
  const lifecycle = text(render(React.createElement(OtaLifecycle, { node: byId(enabled, "n3") })));
  assert.match(lifecycle, /Last finished update Confirmed Updated and confirmed/);
  assert.doesNotMatch(lifecycle, /Current update/);
});

// ---------------------------------------------------------------------------
// Outcomes: only what the hub's state says
// ---------------------------------------------------------------------------

const op = (state, state_class, installation_outcome) => ({
  ...byId(enabled, "n3").latest_terminal_ota, state, state_class, installation_outcome,
});

await check("every state maps to its own phase", () => {
  const table = [
    ["queued", "active", "pending", "waiting"],
    ["dispatched", "active", "pending", "waiting"],
    ["downloading", "active", "pending", "active"],
    ["installed", "active", "pending", "active"],
    ["verifying", "active", "pending", "active"],
    ["unknown", "unresolved", "unknown", "unknown"],
    ["succeeded", "terminal", "installed_and_verified", "succeeded"],
    ["failed", "terminal", "not_installed", "not_installed"],
    ["declined", "terminal", "not_installed", "not_installed"],
    ["expired", "terminal", "not_installed", "not_installed"],
    ["cancelled", "terminal", "not_installed", "not_installed"],
    ["rolled_back", "terminal", "rolled_back", "rolled_back"],
    ["abandoned", "terminal", "unknown", "unknown"],
  ];
  for (const [state, cls, outcome, phase] of table) {
    const view = presentation.presentOperation(op(state, cls, outcome));
    assert.equal(view.phase, phase, state);
    assert.equal(view.label === "Confirmed", state === "succeeded", `${state}: success only for succeeded`);
    assert.doesNotMatch(`${view.title} ${view.label}`, /\d+\s*%|\bETA\b|\bremaining\b|seconds left/i, state);
  }
  // A contradictory row is never promoted to success.
  assert.equal(presentation.operationPhase({ state: "failed", state_class: "terminal", installation_outcome: "installed_and_verified" }), "unknown");
});

await check("unknown outcomes stay visibly unknown", () => {
  const shed = text(render(React.createElement(OtaLifecycle, { node: byId(enabled, "n2") })));
  assert.match(shed, /Current update Unknown Outcome unknown/);
  assert.match(shed, /does not know whether this firmware was installed\. It will not guess\./);
  const abandoned = { ...byId(enabled, "n3"), latest_terminal_ota: op("abandoned", "terminal", "unknown") };
  assert.match(text(render(React.createElement(OtaLifecycle, { node: abandoned }))), /Closed without a result — outcome unknown/);
});

await check("rendered lifecycle never invents progress", async () => {
  for (const status of [enabled, afterRequest, fenced, production]) {
    const html = text(fleetView(status)) + text(nodeView(status));
    assert.doesNotMatch(html, /\d+\s*%|\bETA\b|\bcountdown\b|\bremaining\b/i);
  }
  for (const file of ["OtaLifecycle.tsx", "FirmwarePage.tsx", "FirmwareOperations.tsx", "NodeOtaPanel.tsx", "OtaUpdateRequest.tsx", "OtaRecovery.tsx"]) {
    const src = rendered(await source(`../src/features/firmware/${file}`));
    assert.doesNotMatch(src, /progress_percent|<progress|role="progressbar"/, file);
  }
});

// ---------------------------------------------------------------------------
// Recovery
// ---------------------------------------------------------------------------

await check("re-anchor only where the hub reports it available", () => {
  const tower = byId(fenced, V1_NODE);
  assert.deepEqual(presentation.nodeRecovery(tower), { kind: "reanchor" });
  const html = text(render(React.createElement(OtaRecovery, { node: tower })));
  assert.match(html, /Re-anchor this node…/);
  assert.match(html, /The hub has stopped over-the-air updates for this node\./);
  // R-1: with the action withdrawn, the hold is still explained, not offered.
  const withdrawn = presentation.nodeRecovery(tower, false);
  assert.equal(withdrawn.kind, "reanchor_refused");
  assert.match(withdrawn.reason.message, /does not clear the hub's hold/);
  for (const status of [production, enabled]) {
    for (const node of status.nodes) {
      assert.equal(presentation.nodeRecovery(node).kind, "none", node.node_id);
      assert.equal(render(React.createElement(OtaRecovery, { node })), "");
    }
  }
});

await check("re-anchor refusals by code; exhaustion never promised to USB", () => {
  const codes = ["node_not_found", "node_not_provisioned", "not_fenced", "no_live_session",
    "no_reported_configuration", "generation_exhausted", "no_configuration",
    "config_version_exhausted", "ota_sessions_unavailable"];
  for (const code of codes) {
    const reason = presentation.presentReanchorRefusal(code);
    assert.notEqual(reason.message, "The hub refused recovery for this node.", code);
    assert.doesNotMatch(reason.message, /USB reinstall (fixes|resolves|clears)|reinstall .* clears/i, code);
  }
  const node = { ...byId(fenced, V1_NODE), ota_recovery: { reanchor: { available: false, reason_code: "config_version_exhausted" } } };
  const view = presentation.nodeRecovery(node);
  assert.equal(view.kind, "reanchor_refused");
  assert.match(view.reason.message, /counter on the hub is exhausted/);
  assert.doesNotMatch(text(render(React.createElement(OtaRecovery, { node }))), /Re-anchor this node|Reinstall over USB/);
  assert.equal(presentation.presentReason("op_seq_exhausted").remedy, "none");
  // A node-side cause USB does address is pointed to USB reinstall.
  const journal = { ...byId(enabled, V1_NODE), ota_eligibility: { eligible: false, reason_codes: ["journal_not_ready"] } };
  const usb = render(React.createElement(OtaRecovery, { node: journal }));
  assert.match(usb, /href="\/firmware\?reinstall_node=3c71bf"/);
});

await check("the re-anchor confirmation states consequences, not authority", async () => {
  const src = rendered(await source("../src/features/firmware/OtaRecovery.tsx"));
  for (const consequence of [/accepts the firmware this node reports running now/, /closed without recording an installation result/, /sent its current configuration again/, /No firmware is installed and no update is started/]) {
    assert.match(src, consequence);
  }
  assert.doesNotMatch(src, /operator|password|authori[sz]ed by/i);
  assert.match(src, /reanchor\.mutate\(\)/, "the hub call takes no caller-supplied label");
});

// ---------------------------------------------------------------------------
// Live updates
// ---------------------------------------------------------------------------

await check("ota_operation_changed invalidates the OTA reads", () => {
  const rule = WS_EVENT_MAP.ota_operation_changed({ node_id: V1_NODE, operation_id: detail.operation_id, state: "downloading" });
  const keys = rule.queryKeys.map((k) => JSON.stringify(k));
  for (const key of [firmwareKeys.ota(), firmwareKeys.operation(detail.operation_id), nodeDetailKeys.assessment(V1_NODE), nodeDetailKeys.commands(V1_NODE)]) {
    assert.ok(keys.includes(JSON.stringify(key)), JSON.stringify(key));
  }
  assert.ok(rule.debounceMs > 0, "mirrored on commands:{id} and nodes: refetch once");
  assert.ok(WS_EVENT_MAP.firmware_artifact_changed({}).queryKeys.some((k) => JSON.stringify(k) === JSON.stringify(firmwareKeys.all)));
});

await check("open OTA views poll; nothing else does", async () => {
  assert.equal(presentation.OTA_STATUS_POLL_MS, 30_000);
  const hooks = rendered(await source("../src/hooks/useFirmware.ts"));
  assert.match(hooks, /refetchInterval: live \? OTA_STATUS_POLL_MS : false/);
  assert.match(hooks, /retry: false/);
  assert.match(rendered(await source("../src/features/firmware/firmwareMemory.ts")), /refetchInterval: OTA_STATUS_POLL_MS/);
  assert.match(rendered(await source("../src/features/firmware/NodeOtaPanel.tsx")), /useOtaStatus\(\{ live: true \}\)/);
  assert.match(rendered(await source("../src/features/firmware/FirmwarePage.tsx")), /useOtaRead\(/);
  const tab = rendered(await source("../src/features/nodes/NodeInfoTab.tsx"));
  assert.match(tab, /<NodeOtaPanel nodeId=\{node\.node_id\}/);
});

// ---------------------------------------------------------------------------
// USB preserved
// ---------------------------------------------------------------------------

await check("a USB-only upload is stored and says it installs over USB", async () => {
  assert.equal(uploadUsb.ota_v1.compatible, false);
  const usb = text(render(React.createElement(UploadVerdict, { uploaded: uploadUsb })));
  assert.match(usb, /Installs over USB only/);
  assert.match(usb, /no over-the-air identity record/);
  const ok = text(render(React.createElement(UploadVerdict, { uploaded: uploadOk })));
  assert.match(ok, /Installs over the air/);
  const page = rendered(await source("../src/features/firmware/UsbInstall.tsx"));
  assert.match(page, /<HubDirectFlash/);
  assert.match(page, /<WebSerialFlash/);
  assert.match(page, /reinstallNodeId/);
});

// ---------------------------------------------------------------------------
// P7 review corrections (F1–F5)
// ---------------------------------------------------------------------------

const withNode = (status, node) => ({
  ...status, nodes: status.nodes.map((n) => (n.node_id === node.node_id ? node : n)),
});
const TOWER = byId(enabled, V1_NODE);

await check("F1: matching labels with a different running SHA still update", () => {
  const sameLabels = {
    ...TOWER, fw_version: ARTIFACT.version, fw_build_hash: ARTIFACT.build_hash, is_current: true,
  };
  assert.equal(sameLabels.ota_eligible, true);
  assert.equal(enabled.current_firmware_ota_v1.compatible, true);
  assert.notEqual(sameLabels.ota_session.running.app_sha256, ARTIFACT.sha256);
  const status = withNode(enabled, sameLabels);
  assert.equal(presentation.runsTargetArtifact(sameLabels, status.current_firmware), false);
  assert.deepEqual(presentation.nodeUpdateAvailability(sameLabels, status), { selectable: true, reasons: [] });
  const fleet = fleetView(status);
  assert.match(fleet, /hw-fwcard--select/);
  assert.deepEqual(selectAllReady(cards(withLibrary(status))).ids, [V1_NODE]);
  const node = text(nodeView(status));
  assert.match(node, /Update this node…/);
  assert.doesNotMatch(node + text(fleet), /Already running this firmware/);
});

await check("F1: genuine already-current, closed gate and incompatible artifact still block", () => {
  const running = { ...TOWER.ota_session.running, app_sha256: ARTIFACT.sha256 };
  const current = { ...TOWER, is_current: false, ota_session: { ...TOWER.ota_session, running } };
  const status = withNode(enabled, current);
  const view = presentation.nodeUpdateAvailability(current, status);
  assert.equal(view.selectable, false);
  assert.equal(view.reasons[0].code, "already_current");
  assert.doesNotMatch(text(nodeView(status)), /Update this node/);
  assert.doesNotMatch(fleetView(status), /hw-fwcard--select/);
  // Without a v1 report, the labels still stand in.
  const legacy = { ...byId(enabled, "n3"), is_current: true };
  assert.equal(presentation.nodeUpdateAvailability(legacy, withNode(enabled, legacy)).reasons[0].code, "already_current");
  // The gate and the artifact verdict are unchanged by F1.
  const sameLabels = { ...TOWER, fw_version: ARTIFACT.version, fw_build_hash: ARTIFACT.build_hash, is_current: true };
  const closed = { ...closedStatus, current_firmware: enabled.current_firmware, nodes: [sameLabels] };
  assert.equal(presentation.nodeUpdateAvailability(sameLabels, closed).reasons[0].code, "firmware_not_supported");
  const usbOnly = { ...withNode(enabled, sameLabels), current_firmware_ota_v1: { compatible: false, reason_code: "artifact_dv_missing" } };
  assert.equal(presentation.nodeUpdateAvailability(sameLabels, usbOnly).reasons[0].code, "artifact_dv_missing");
});

await check("F2: a hello that unblocks the node refreshes the stale assessment", async () => {
  const stale = { ...TOWER, ota_eligible: false, ota_blocked_reason: "session_snapshot_stale",
    ota_eligibility: { eligible: false, reason_codes: ["session_snapshot_stale"] } };
  const before = presentation.readinessSignature(stale);
  const after = presentation.readinessSignature(TOWER);
  assert.notEqual(before, after, "the polled status sees the eligibility change");
  const staleAction = { availability: "blocked", reason_code: "session_snapshot_stale", reason_message: "x" };
  // With the stale assessment the view stays blocked — hence the refetch.
  assert.doesNotMatch(text(nodeView(enabled, IDLE, staleAction)), /Update this node/);
  assert.equal(presentation.shouldRefreshAssessment(before, after, true), true);
  // First sight of a disagreeing assessment refetches it too; agreement does not.
  assert.equal(presentation.shouldRefreshAssessment(null, after, true), true);
  assert.equal(presentation.shouldRefreshAssessment(null, after, false), false);
  // Once per signature: no refetch loop while the two still disagree.
  assert.equal(presentation.shouldRefreshAssessment(after, after, true), false);
  // A hello that only renews last_seen_at changes nothing: no redundant fetch.
  const renewed = { ...TOWER, ota_session: { ...TOWER.ota_session, last_seen_at: "2099-01-01T00:00:00Z" } };
  assert.equal(presentation.readinessSignature(renewed), after);
  // With the refetched assessment the update is offered.
  assert.match(text(nodeView(enabled, IDLE, IMMEDIATE)), /Update this node…/);
  const panel = rendered(await source("../src/features/firmware/NodeOtaPanel.tsx"));
  assert.match(panel, /useAssessmentFollowsOtaStatus\(\s*nodeId,\s*node \? readinessSignature\(node\) : null,/);
  const hooks = rendered(await source("../src/hooks/useFirmware.ts"));
  assert.match(hooks, /shouldRefreshAssessment\(previous, signature, disagrees\)[\s\S]{0,120}invalidateQueries\(\{ queryKey: nodeDetailKeys\.assessment\(nodeId\) \}\)/);
});

await check("F3: a USB-context failure leaves the fleet request mounted and retryable", async () => {
  const page = rendered(await source("../src/features/firmware/FirmwarePage.tsx"));
  const review = rendered(await source("../src/features/firmware/FirmwareOperations.tsx"));
  assert.match(page, /return <Review /);
  assert.match(review, /useOtaUpdateFlow\(request =>/);
  assert.match(review, /replace: true, state: \{ ota: \{ request \} \}/);
  assert.doesNotMatch(page + review, /useFlashContext|flash\.isError/);
  const usb = rendered(await source("../src/features/firmware/UsbInstall.tsx"));
  assert.match(usb, /flash\.isError/);
  assert.match(usb, /flash\.refetch\(\)/);

  // The outage: confirm, lose the POST response, retry the same request.
  const artifact = ARTIFACT;
  let state = flowModel.otaRequestReducer(flowModel.IDLE, { type: "open", nodeIds: [V1_NODE, "n1"], artifact });
  const request = flowModel.buildUpdateRequest(state.nodeIds, artifact.sha256, flowModel.newRequestKey());
  state = flowModel.otaRequestReducer(state, { type: "confirm", request });
  const lost = flowModel.classifyRequestError(new ApiClientError({ kind: "network", status: 0, message: "offline" }));
  state = flowModel.otaRequestReducer(state, { type: "failed", error: lost });
  assert.equal(state.phase, "failed");
  assert.equal(state.error.retryable, true);
  state = flowModel.otaRequestReducer(state, { type: "retry" });
  assert.equal(state.phase, "submitting");
  assert.equal(state.request, request, "same object: key, nodes and SHA unchanged");
  assert.deepEqual(state.request, { node_ids: [V1_NODE, "n1"], artifact_sha256: artifact.sha256, request_key: request.request_key });
});

await check("F4: read and integrity failures are never shown as USB compatibility", async () => {
  const kinds = {
    compatible: [{ compatible: true, reason_code: null }, "ota", "Over the air and USB"],
    usb_only: [{ compatible: false, reason_code: "artifact_dv_missing" }, "usb_only", "USB only"],
    unreadable: [{ compatible: false, reason_code: "artifact_unreadable" }, "unavailable", "Not readable now"],
    missing: [{ compatible: false, reason_code: "artifact_not_found" }, "unavailable", "Not readable now"],
    integrity: [{ compatible: false, reason_code: "artifact_unavailable" }, "invalid", "Failed integrity check"],
  };
  for (const [name, [verdict, kind, label]] of Object.entries(kinds)) {
    const view = presentation.presentArtifactVerdict(verdict);
    assert.equal(view.kind, kind, name);
    assert.equal(view.label, label, name);
    if (kind === "unavailable" || kind === "invalid") {
      assert.doesNotMatch(`${view.label} ${view.message}`, /USB/, name);
      const status = { ...enabled, current_firmware_ota_v1: verdict };
      const fleet = text(fleetView(status, { selected: new Set([V1_NODE]) }));
      assert.doesNotMatch(fleet, /USB only/, name);
      assert.doesNotMatch(fleet, /Ready to update over the air|Review 1 node/, name);
      assert.doesNotMatch(text(nodeView(status)), /USB only|Update this node/, name);
      const upload = text(render(React.createElement(UploadVerdict, { uploaded: { ...uploadUsb, ota_v1: { ...verdict, identity: null } } })));
      assert.doesNotMatch(upload, /installs over USB/i, name);
    }
  }
  assert.equal(presentation.presentArtifactVerdict(null).kind, "none");
});

await check("F5: wording claims only what the record shows", async () => {
  const dispatched = presentation.presentOperation(op("dispatched", "active", "pending"));
  assert.doesNotMatch(dispatched.title, /\bSent\b/);
  assert.match(dispatched.title, /may not have reached the node/);
  const created = presentation.presentResult(partial.results.find((r) => r.status === "created"));
  assert.match(created.message, /accepted the request/);
  assert.doesNotMatch(created.message, /has not installed|installed anything|will install|installing/);
  const recovery = rendered(await source("../src/features/firmware/OtaRecovery.tsx"));
  const success = recovery.slice(recovery.indexOf("reanchor.isSuccess"), recovery.indexOf("</p>", recovery.indexOf("reanchor.isSuccess")));
  assert.match(success, /queued its configuration for\s+delivery/);
  assert.doesNotMatch(success, /become available|can be updated again|updates resume/i);
});

await check("P6.5b · #49 current and empty, 64 limit, selected SHA and search", () => {
  const all = withLibrary({ ...enabled, nodes: Array.from({length:65}, (_,i) => ({ ...TOWER, node_id: String(i) })) });
  all.library.ready_node_ids = all.nodes.map(n => n.node_id);
  assert.deepEqual(selectAllReady(cards(all)), { ids: all.library.ready_node_ids.slice(0,64), capped:true });
  assert.deepEqual(selectAllReady(cards(enabled)).ids, [], "no selected-file evidence from a legacy read");
  const e = all.library.entries[0], f = {...e, build_hash:"second", sha256:"f".repeat(64), current:false, verdict:null};
  all.library.entries.push(f);
  assert.equal(searchLibrary(all.library, "sha256:ffff").length,1);
  assert.equal(searchLibrary(all.library,"second")[0].entry.sha256,f.sha256);
  assert.equal(searchLibrary(all.library,e.version).length,2);
  assert.equal(releaseOrder("0.2.2","0.2.3"),-1);
  assert.ok(firmwareNodes(all,id=>lookOf(undefined,id),f).every(n=>n.group!=="ready"));
  all.library.config_unconfirmed_node_ids = ["1"];
  assert.equal(cards(all)[1].group,"other");
  assert.match(cards(all)[1].line,/Configuration not confirmed/);
  const current = withLibrary({...enabled,nodes:[{...TOWER,ota_session:{...TOWER.ota_session,running:{app_sha256:ARTIFACT.sha256}}}]},[]);
  const html=fleetView(current);
  assert.match(text(html),/All nodes are running this firmware./);
  assert.ok(html.includes('data-node="'+V1_NODE+'"'));
  assert.doesNotMatch(html,/hw-fwcard--select|Review 1 node/);
  assert.match(text(fleetView({...current,nodes:[]})),/No nodes yet/);
});

await check("P6.5b · #53 transient trial evidence, real holds and lack of confirmation", () => {
  for (const state of ["queued","dispatched","downloading","installed","verifying","unknown"]) {
    const unknown=state==="unknown";
    const pending=op(state,unknown?"unresolved":"active",unknown?"unknown":"pending");
    const node={...TOWER,ota_eligible:false,pending_ota:pending,ota_eligibility:{eligible:false,reason_codes:["journal_not_ready","running_image_unconfirmed"]}};
    assert.equal(presentation.operationRecovery(node).kind,"none");
    assert.equal(recoveryFor(node,pending,true).kind,"none");
    const living=livingOta(pending,{node,live:true});
    assert.equal(living.view,unknown?"unknown":"updating");
    assert.equal(nextStep(living.view,{selectable:true,target:"other",reason:null}).kind,"none");
    assert.equal(livingOta(pending,{node,live:false}).view,"historical");
    assert.doesNotMatch(text(nodeView(withNode(enabled,node))), /Reinstall over USB|Needs recovery/i);
    const held={...node,ota_authority:{fenced:true,fence:"test"}};
    assert.equal(recoveryFor(held,pending,true).kind,"reanchor_refused");
  }
  for(const state of ["failed","declined","cancelled","expired","rolled_back","abandoned","succeeded"]){
    const outcome=state==="rolled_back"?state:state==="abandoned"?"unknown":state==="succeeded"?"installed_and_verified":"not_installed";
    const record=op(state,"terminal",outcome);
    assert.equal(livingOta(record,{node:TOWER,live:true}).view,state);
    if (state === "succeeded") {
      const different = { ...TOWER, ota_session: { running: { app_sha256: "e".repeat(64) } } };
      const result = livingOta(record, {node:different,live:true});
      assert.doesNotMatch(result.line, /Now running/);
      assert.match(result.line, /Confirmed update/);
    }
  }
});

console.log(`OTA product contract: OK (${checks} checks)`);
