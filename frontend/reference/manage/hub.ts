/**
 * The management reference's FIXTURE HUB answers, beside the accepted P3
 * fixture hub (../first/hub.ts), which keeps the installation, discovery
 * and setup operations. This module adds what P4.1 reads: the
 * `GET /api/fleet` request lifecycle, the evidence conditions the real hub
 * reports (`evidence.measurements`, `evidence.firmware_artifact`), and a
 * trace of every answer.
 *
 * Like P3 it lives outside React, survives a simulated reload and is
 * restarted by a real browser reload. No network or device command.
 */
import { technicalRecord, removalAnswer, type Removal, type Outcome } from "./lifecycle";
import { useSyncExternalStore } from "react";
import type { FleetResponse } from "../../src/api/fleet";
import { hub as p3 } from "../first/hub";
import { NEXT_EVENT } from "../first/params";
import { calibrationHub } from "./interpretation/hub";
import { configurationHub } from "./configurationHub";
import { PACE_MS } from "../first/session";
import { composeFleet, signatures, type Evidence } from "./model/fleet";
import { RUNNING_SETUP_NODE, workshopScenario, type WorkshopScenarioId } from "./fixtures/seeds";
import { firmwareFacts, OTA_INSTALLATIONS, otaHub } from "./otaHub";

/** How the fixture hub answers Fleet requests (reference control). */
export type AnswerMode = "prompt" | "slow" | "failing";

export type FleetAnswer = {
  response: FleetResponse;
  gaps: readonly string[];
  seq: number;
  attention: boolean;
  /** The running firmware version of each node the answer was composed with (OTA installations, P4.2-OE1). */
  running?: Readonly<Record<string, string | null>>;
};

export type FleetRequest = {
  status: "idle" | "pending" | "answered" | "failed";
  attention: boolean;
  /** The last successful answer; shown as history while the hub is unreachable. */
  last: FleetAnswer | null;
  failure: "unreachable" | "server_error" | null;
};

export type ManageState = {
  removal?: Removal;
  scenario: WorkshopScenarioId;
  evidence: Evidence;
  answers: AnswerMode;
  /** Node signatures when this fixture hub started (model/fleet.ts `signatureOf`). */
  initial: ReadonlyMap<string, string>;
  fleet: FleetRequest;
  trace: ReadonlyArray<{ seq: number; call: string; answer: string }>;
};

const IDLE: FleetRequest = { status: "idle", attention: false, last: null, failure: null };

let state: ManageState = {
  scenario: "household",
  evidence: { measurements: "available", artifact: "present" },
  answers: "prompt",
  initial: new Map(),
  fleet: IDLE,
  trace: [],
};
let seq = 0;
const listeners = new Set<() => void>();

function commit(next: ManageState) {
  state = next;
  listeners.forEach((l) => l());
}

function traced(next: ManageState, call: string, answer: string): ManageState {
  seq += 1;
  return { ...next, trace: [...next.trace, { seq, call, answer }].slice(-40) };
}

function answerNow(s: ManageState, attention: boolean): ManageState {
  const call = `GET /api/fleet${attention ? "?attention=true" : ""}`;
  if (p3.get().connectivity === "unavailable") {
    return traced({ ...s, fleet: { ...s.fleet, status: "failed", attention, failure: "unreachable" } }, call, "hub unreachable (no answer)");
  }
  if (s.answers === "failing") {
    return traced({ ...s, fleet: { ...s.fleet, status: "failed", attention, failure: "server_error" } }, call, "503 (reference: answer failed)");
  }
  // An installation the OTA fixture hub runs: its firmware facts decide the comparison (P4.2-OE1).
  const firmware = OTA_INSTALLATIONS.has(s.scenario) && otaHub.get().workshop === workshopScenario(s.scenario).seed ? firmwareFacts() : undefined;
  const { response, gaps } = composeFleet({ state: p3.get(), scenario: s.scenario, evidence: s.evidence, initial: s.initial, attention, firmware });
  const running = firmware ? Object.fromEntries(response.items.map((i) => [i.node_id, firmware.running(i.node_id)?.version ?? null])) : undefined;
  const next = { ...s, fleet: { status: "answered" as const, attention, failure: null, last: { response, gaps, seq: seq + 1, attention, running } } };
  return traced(next, call, `200 · ${response.items.length} items · ${response.counts.needs_attention} need attention · measurements ${response.evidence.measurements}${firmware ? ` · firmware ${firmware.artifact ? `${firmware.artifact.version} (${firmware.artifact.build_hash})` : "absent"} (OTA fixture hub)` : ""}`);
}

export const manageHub = {
  get: () => state,
  subscribe(listener: () => void) {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  },

  /**
   * After every new P3 fixture hub: remember what the seed looks like, then
   * run the scenario's own preparation (a setup another session already
   * sent). Keeps the evidence and answer controls.
   */
  start(scenario: WorkshopScenarioId, calibration = "active") {
    pace();
    seq = 0;
    commit({ ...state, scenario, removal: undefined, initial: signatures(p3.get()), fleet: IDLE, trace: [] });
    const s = workshopScenario(scenario);
    configurationHub.start(s.seed, calibration);
    calibrationHub.reset(calibration, configurationHub.get().nodes);
    if ("setup" in s) {
      const outcome = p3.get().params.apply;
      // The pre-sent setup keeps its own scripted outcome (bound per operation, as in P3).
      p3.setApplyScenario(s.setup);
      p3.submitConfig({
        nodeId: RUNNING_SETUP_NODE.nodeId,
        requestKey: "other-session-1",
        metadata: { name: "Backyard Camera", gardenId: "backyard", systemId: null },
        sensors: null,
        camera: { snapshot_resolution: "svga", stream_resolution: "vga", snapshot_interval: 300, storage_mode: "hub" },
      });
      p3.setApplyScenario(outcome);
    }
  },

  setEvidence(evidence: Evidence) {
    commit(traced({ ...state, evidence }, "reference: hub evidence", `measurements ${evidence.measurements} · firmware artifact ${evidence.artifact}`));
  },

  setAnswers(answers: AnswerMode) {
    commit(traced({ ...state, answers }, "reference: Fleet answers", answers));
  },

  /** A Fleet request from the page. Slow answers wait for the hub's next response. */
  request(attention: boolean) {
    if (state.answers === "slow" && p3.get().connectivity === "connected") {
      commit(traced({ ...state, fleet: { ...state.fleet, status: "pending", attention, failure: null } }, `GET /api/fleet${attention ? "?attention=true" : ""}`, "pending"));
      return;
    }
    commit(answerNow(state, attention));
  },

  /** The hub answers a pending request (auto pace or "Next hub response"). */
  remove(id: string, generation: number, outcome: Outcome) {
    const hub = p3.get();
    const node = hub.installation.nodes[id];
    const cfg = configurationHub.get();
    if (!hub.params.seed || hub.context !== "install" || hub.connectivity !== "connected" ||
        node?.generation !== generation || cfg.nodes[id]?.generation !== generation ||
        technicalRecord(cfg.seed, id, generation)?.actions.remove_from_hub.availability !== "immediate" ||
        (state.removal && ["pending", "checking", "unknown"].includes(state.removal.phase))) return false;
    commit(traced({ ...state, removal: { id, name: node.name, generation, outcome, phase: "pending" } },
      "DELETE /api/nodes/" + id, "pending · generation " + generation));
    return true;
  },

  checkRemoval(op: Removal) {
    if (state.removal !== op || op.phase !== "unknown" || p3.get().connectivity !== "connected") return;
    commit(traced({ ...state, removal: { ...op, phase: "checking" } }, "GET /api/nodes/" + op.id, "reconcile registration"));
  },

  respond() {
    const op = state.removal;
    if (op && (op.phase === "pending" || op.phase === "checking")) {
      const { id, generation } = op;
      const hub = p3.get();
      const phase = removalAnswer(op, hub.installation.nodes[id]?.generation, hub.connectivity === "connected");
      if (phase === "removed" && p3.retire(id, generation)) {
        configurationHub.retire(id, generation);
        calibrationHub.retire(id, generation);
        otaHub.retire(id);
        commit(traced({ ...state, fleet: IDLE, removal: { ...op, phase } }, id,
          op.phase === "checking" ? "Registration absent · 404" : "Removed · 204"));
      } else {
        commit(traced({ ...state, removal: { ...op, phase: phase === "removed" ? "changed" : phase } }, id, phase));
      }
    }
    configurationHub.tick();
    calibrationHub.tick();
    if (state.fleet.status !== "pending") return;
    commit(answerNow(state, state.fleet.attention));
  },
};

/**
 * The P3 pace drives pending Fleet answers too: one hub response per tick,
 * or per "Next hub response" when stepping. Started by the first
 * management hub, so the P2 and P3 journeys never run it.
 */
let paced = false;
function pace() {
  if (paced || typeof window === "undefined") return;
  paced = true;
  window.addEventListener(NEXT_EVENT, () => manageHub.respond());
  setInterval(() => {
    if (new URLSearchParams(window.location.search).get("pace") !== "step") manageHub.respond();
  }, PACE_MS);
}

export function useManageHub(): ManageState {
  return useSyncExternalStore(manageHub.subscribe, manageHub.get, manageHub.get);
}
