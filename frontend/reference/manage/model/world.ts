/**
 * The daily pages' projection with the hub's runtime facts (P4).
 *
 * The P3 projection (../../first/fixtures/installWorld.ts) assumes every
 * node it set up is wired, online and just seen, which is true for a node
 * the wizard has just configured. A seeded installation also has nodes
 * that are offline, on battery, stale or on older firmware. Node Detail
 * must say the same as the Workshop (FLEET_CONTRACT.md §9, NODE_DETAIL
 * facts), so this overlays the hub's runtime record of each seeded node
 * that the session has not changed. It also gives every node its board
 * family's art, the P3 board illustration the Workshop shows.
 *
 * Pure. Judgments stay the P3 projection's; only facts are replaced.
 */
import type { MeasurementPresentation, TechnicalFact } from "../../../src/design-system";
import type { NodeRecord, World } from "../../daily/world";
import type { HubState } from "../../first/hub";
import { boardArt } from "../../first/model/boards";
import { clockMinus, type RuntimeFacts } from "../fixtures/seeds";
import { signatureOf } from "./fleet";
import { minutesAgo } from "./workshop";

const CONNECTIVITY: Record<RuntimeFacts["connectivity"], string> = { online: "Online", stale: "Contact stale", offline: "Offline", unknown: "Unknown" };

export function withRuntime(world: World, state: HubState, runtime: ReadonlyMap<string, RuntimeFacts>, initial: ReadonlyMap<string, string>): World {
  const hubUp = state.connectivity === "connected";
  const nodes = new Map<string, NodeRecord>();
  const measurements = new Map<string, MeasurementPresentation>(world.measurements);
  for (const [id, record] of world.nodes) {
    const install = state.installation.nodes[record.hardwareId];
    const art = record.camera || install?.applied?.camera ? "node_camera" : boardArt(install?.boardProfileId);
    const facts = runtime.get(record.hardwareId);
    const untouched = facts && initial.get(record.hardwareId) === signatureOf(state, record.hardwareId);
    if (!facts || !untouched || !hubUp) {
      nodes.set(id, { ...record, art, card: { ...record.card, art } });
      continue;
    }
    const replace = (f: TechnicalFact): TechnicalFact => {
      switch (f.label) {
        case "Connectivity": return { ...f, value: CONNECTIVITY[facts.connectivity], actionable: facts.connectivity === "offline" || facts.connectivity === "stale" || undefined };
        case "Last contact": return { ...f, value: minutesAgo(facts.lastSeenMinutes) };
        case "Power policy": return { ...f, value: facts.power === "battery" ? `Battery${facts.battery !== null ? ` · ${facts.battery}%` : ""}` : "Wired" };
        case "Wi-Fi signal": return { ...f, value: `${facts.rssi} dBm` };
        case "Firmware": return { ...f, value: facts.firmware ?? "Not reported" };
        default: return f;
      }
    };
    const all = record.facts.facts.map(replace);
    const summary = new Set(record.facts.summary.map((f) => f.label));
    if (facts.readings === "stale") {
      // Readings exist but none is current: last known only, never presented as current.
      for (const mid of record.channelIds) {
        const m = measurements.get(mid);
        if (!m || m.reading.status !== "current") continue;
        measurements.set(mid, {
          ...m,
          reading: { status: "unavailable", lastKnown: { display: m.reading.display } },
          assessment: { state: "not_assessed", reason: `No current reading · last reported ${clockMinus(facts.lastSeenMinutes)}` },
          freshness: `Last reported ${clockMinus(facts.lastSeenMinutes)}`,
        });
      }
    }
    nodes.set(id, {
      ...record,
      art,
      card: { ...record.card, art, preview: { label: "Connectivity", value: CONNECTIVITY[facts.connectivity] } },
      facts: {
        ...record.facts,
        facts: all,
        summary: all.filter((f) => summary.has(f.label) || f.actionable),
        details: all.filter((f) => !summary.has(f.label) && !f.actionable),
      },
      receiptCapable: record.receiptCapable && facts.readings === "current" && facts.connectivity === "online",
    });
  }
  return { ...world, nodes, measurements };
}
