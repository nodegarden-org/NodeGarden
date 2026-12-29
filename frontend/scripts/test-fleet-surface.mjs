import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const stubStyles = {
  name: "stub-styles",
  enforce: "pre",
  resolveId: (id) => (id.endsWith(".css") ? "\0stub-styles.js" : null),
  load: (id) => (id === "\0stub-styles.js" ? "export default {};" : null),
};
const previousWindow = globalThis.window;
const previousFetch = globalThis.fetch;
globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
};

try {
  const importModule = async (relativePath) => (await runnerImport(
    fileURLToPath(new URL(relativePath, import.meta.url)),
    { root, plugins: [stubStyles] },
  )).module;
  const source = (path) => readFile(new URL(path, import.meta.url), "utf8");

  const presentation = await importModule("../src/features/nodes/fleetPresentation.ts");
  const { CardGrid, SetupContinuation } = await importModule("../src/features/nodes/NodeInventoryPage.tsx");
  const { HardwareHeader } = await importModule("../src/features/nodes/HardwareHeader.tsx");
  const workshop = await importModule("../src/features/nodes/workshopModel.ts");
  const { resumeSetup } = await importModule("../src/features/onboarding/resumeSetup.ts");
  const ctx = { generatedAt: "2026-08-14T10:04:00Z", historical: false };
  const render = (Component, props) => renderToStaticMarkup(React.createElement(MemoryRouter, null, React.createElement(Component, props)));
  const { getFleet } = await importModule("../src/api/fleet.ts");

  const technical = (overrides = {}) => ({
    power_policy: "wired",
    battery_percent: null,
    last_contact_at: "2026-08-14T10:00:00Z",
    connectivity_status: "online",
    expected_contact: { sleep_schedule: "not_expected", sleep_phase: "awake" },
    ...overrides,
  });
  const reason = (overrides = {}) => ({
    code: "no_contact",
    severity: "error",
    title: "No contact",
    detail: "Expected continuous connection",
    count: null,
    evidence_tab: "node-info",
    ...overrides,
  });
  const operational = (overrides = {}) => ({
    node_id: "internal-node-id",
    section: "operational",
    identity: {
      display_name: "Tower Climate",
      fallback_label: "ESP32 A1B2C3",
      hardware_label: null,
    },
    placement: {
      scope: "system",
      garden_id: "g-balcony",
      garden_name: "Balcony Garden",
      system_id: "s-tower",
      system_name: "Tower",
    },
    technical_context: technical(),
    setup: null,
    operator: { needs_attention: false, primary_reason: null, secondary_reasons: [] },
    ...overrides,
  });
  const setup = (overrides = {}) => ({
    node_id: "setup-node",
    section: "setup",
    identity: {
      display_name: null,
      fallback_label: "ESP32 90723c",
      hardware_label: "ESP32 DevKit",
    },
    placement: {
      scope: "unplaced",
      garden_id: null,
      garden_name: null,
      system_id: null,
      system_name: null,
    },
    technical_context: technical({ connectivity_status: null }),
    setup: {
      stage: "discovered",
      severity: "info",
      title: "Discovered",
      detail: "Ready to begin setup.",
    },
    operator: null,
    ...overrides,
  });

  // Identity, placement and technical context are presentation-only.
  assert.equal(presentation.fleetDisplayName(operational()), "Tower Climate");
  assert.equal(presentation.fleetDisplayName(setup()), "ESP32 90723c");
  assert.equal(
    presentation.fleetPlacementLabel(operational().placement),
    "Balcony Garden · Tower",
  );
  assert.equal(
    presentation.fleetPlacementLabel({
      ...operational().placement,
      scope: "garden_wide",
      system_id: null,
      system_name: null,
    }),
    "Balcony Garden · Garden-wide",
  );
  assert.equal(presentation.fleetPlacementLabel(setup().placement), null);
  assert.equal(presentation.fleetPowerLabel(technical()), "Wired");
  assert.equal(
    presentation.fleetPowerLabel(technical({ power_policy: "battery", battery_percent: 78 })),
    "Battery · 78%",
  );
  assert.equal(
    presentation.fleetPowerLabel(technical({ power_policy: "battery", battery_percent: null })),
    "Battery",
  );
  // Browser time must not change a contact relative to the Hub snapshot.
  assert.equal(workshop.contactLabel(technical(), ctx.generatedAt), "Seen 4 min ago");
  assert.equal(workshop.contactLabel(technical({ connectivity_status: "offline" }), ctx.generatedAt), "Last seen 4 min ago");
  for (const last_contact_at of [null, "invalid"]) {
    assert.equal(workshop.contactLabel(technical({ last_contact_at }), ctx.generatedAt), "Contact time unavailable");
  }

  // Search never inspects reasons or internal IDs; garden filtering is truthful.
  const infoItem = operational({
    operator: {
      needs_attention: false,
      primary_reason: reason({
        code: "firmware_outdated",
        severity: "info",
        title: "Firmware outdated",
        detail: "Running 0.7.1 · Hub artifact 0.8.0",
      }),
      secondary_reasons: [],
    },
  });
  const items = [setup(), infoItem];
  assert.equal(presentation.filterFleetItems(items, { search: "tower", gardenId: "all" }).length, 1);
  assert.equal(presentation.filterFleetItems(items, { search: "balcony", gardenId: "all" }).length, 1);
  assert.equal(presentation.filterFleetItems(items, { search: "firmware", gardenId: "all" }).length, 0);
  assert.equal(presentation.filterFleetItems(items, { search: "internal-node-id", gardenId: "all" }).length, 0);
  assert.deepEqual(
    presentation.partitionFleetItems(items),
    { setup: [items[0]], operational: [items[1]] },
  );

  const layout = (cards, layout, historical = false) => render(CardGrid, { cards, layout, level: 3, historical });
  const alert = operational({
    node_id: "A & B",
    technical_context: technical({ connectivity_status: "offline", fw_version: "0.2.3" }),
    operator: { needs_attention: true, primary_reason: reason(), secondary_reasons: [reason({ code: "config_rejected" })] },
  });
  const card = workshop.cardOf(alert, ctx);
  assert.equal(card.action.href, "/nodes/A%20%26%20B");
  assert.equal(card.status.more, 1);
  const normal = workshop.cardOf(operational(), ctx);
  assert.equal(normal.status.text, "Connected");
  assert.equal(normal.firmware, null);
  const info = workshop.cardOf(infoItem, ctx);
  assert.equal(info.status.tone, "info");
  assert.equal(info.attention, false);
  for (const mode of ["gallery", "list"]) {
    const html = layout([normal, card], mode);
    assert.match(html, /Tower Climate/);
    assert.match(html, /Balcony Garden/);
    assert.match(html, /Wired/);
    assert.match(html, /No contact/);
    assert.match(html, /data-symbol="alert" data-tone="error"/);
    assert.match(html, /\+1 issue/);
    assert.match(html, /href="\/nodes\/A%20%26%20B"/);
    assert.match(html, /0\.2\.3/);
    assert.match(html, /Not reported/);
    assert.doesNotMatch(html, /Operational|Healthy|Reliable|Complete|In sync/);
    assert.match(layout([info], mode), /Firmware outdated/);
    const historical = layout([workshop.cardOf(alert, { ...ctx, historical: true })], mode, true);
    assert.equal(historical.match(/Last known:/g).length, 1);
    assert.match(historical, /data-symbol="history" data-tone="neutral"/);
  }
  for (const [tab, suffix] of [["readings", "/readings"], ["config", "/config"], ["node-info", ""], [null, ""]]) {
    const row = structuredClone(alert);
    row.operator.primary_reason.evidence_tab = tab;
    assert.equal(workshop.cardOf(row, ctx).action.href, "/nodes/A%20%26%20B" + suffix);
  }
  for (const [source, profile, motif] of [
    ["manual", "bp_devkit30", "esp32-devkit-30"],
    ["reported", "bp_devkit38", "esp32-devkit-38"],
    ["unknown", "bp_devkit30", "default"],
    ["manual", null, "default"],
    ["reported", "other", "default"],
    [undefined, undefined, "default"],
  ]) {
    const row = operational();
    Object.assign(row.identity, { board_identity_source: source, board_profile_id: profile, hardware_label: "ESP32 DevKit" });
    assert.ok(layout([workshop.cardOf(row, ctx)], "gallery").includes(`board.${motif}.webp`));
  }
  for (const [stage, kind, label] of [
    ["discovered", "pending", "Continue setup"], ["awaiting_placement", "pending", "Resume setup"],
    ["awaiting_configuration", "pending", "Resume setup"], ["config_sending", "running", "Check on this setup"],
    ["config_awaiting_confirmation", "running", "Check on this setup"], ["config_rejected", "rejected", "See what happened"],
  ]) {
    const row = setup({ setup: { stage, title: "Hub title", detail: "Hub detail", severity: "warning" } });
    const c = workshop.cardOf(row, ctx);
    const html = render(SetupContinuation, { cards: [c], historical: false });
    assert.equal(c.setupKind, kind);
    assert.equal(c.setupDetail, "Hub detail");
    assert.equal(c.action.href, "/onboarding/setup-node" + (kind === "pending" ? "" : "?resume=setup"));
    assert.ok(html.includes(label));
    assert.match(html, /Hub title/);
    assert.doesNotMatch(html, /Online|Connected|Healthy/);
    if (kind !== "pending") assert.match(html, /Hub detail/);
  }
  const state = { sync_status: "rejected", desired_version: 2, rejected_version: 2 };
  const cmd = { node_id: "A", cmd_type: "config", command_id: "c", config_version: 2, delivery_status: "failed", ack_status: "rejected" };
  assert.deepEqual(resumeSetup("A", state, cmd), { commandId: "c", configVersion: 2 });
  for (const change of [{ node_id: "B" }, { cmd_type: "other" }, { config_version: 1 }, { ack_status: null }]) {
    assert.equal(resumeSetup("A", state, { ...cmd, ...change }), null);
  }
  assert.equal(resumeSetup("A", { ...state, rejected_version: 1 }, cmd), null);
  assert.equal(resumeSetup("A", { ...state, desired_version: 3 }, cmd), null);
  assert.equal(resumeSetup("A", state), null);
  assert.deepEqual(resumeSetup("A", { ...state, sync_status: "pending_ack" },
    { ...cmd, delivery_status: "sent", ack_status: null }), { commandId: "c", configVersion: 2 });

  const second = operational({ node_id: "second", placement: { ...alert.placement, garden_id: "g2", system_id: "s2" } });
  const rows = [alert, second];
  const arrange = (view, snap) => workshop.arrange(rows, { ...workshop.DEFAULT_VIEW, ...view }, ctx, snap);
  assert.deepEqual(arrange({}).groups[0].cards.map(c => c.id), ["A & B", "second"]);
  for (const groupBy of ["garden", "system"]) assert.equal(arrange({ groupBy }).groups.length, 2);
  assert.equal(arrange({ gardenId: "g2" }).shown, 1);
  assert.equal(arrange({ gardenId: "missing" }).shown, 0);
  second.placement.garden_name = "A";
  assert.deepEqual(arrange({ sortBy: "placement" }).groups[0].cards.map(c => c.id), ["second", "A & B"]);
  const snapshot = workshop.technicalSnapshot(rows);
  second.operator = alert.operator;
  const held = arrange({ groupBy: "technical" }, snapshot);
  assert.deepEqual(held.moved, ["second"]);
  assert.equal(held.groups.length, 2);
  assert.equal(held.groups[1].cards[0].status.text, "No contact");
  assert.equal(arrange({ groupBy: "technical" }, workshop.technicalSnapshot(rows)).groups.length, 1);

  // The API layer preserves the backend response and only adds attention=true.
  const response = {
    generated_at: "2026-08-14T10:00:00Z",
    evidence: { measurements: "available", firmware_artifact: "present" },
    counts: { setup: 2, operational: 8, needs_attention: 2 },
    items,
  };
  const urls = [];
  globalThis.fetch = async (input) => {
    urls.push(String(input));
    return new Response(JSON.stringify(response), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  assert.deepEqual((await getFleet()).counts, response.counts);
  assert.deepEqual((await getFleet({ attention: true })).items, response.items);
  assert.equal(new URL(urls[0]).pathname, "/api/fleet");
  assert.equal(new URL(urls[0]).search, "");
  assert.equal(new URL(urls[1]).search, "?attention=true");

  globalThis.fetch = async () => new Response(
    JSON.stringify({ error: "fleet_unavailable", message: "Fleet unavailable" }),
    { status: 500, headers: { "content-type": "application/json" } },
  );
  await assert.rejects(() => getFleet(), (error) => {
    assert.equal(error.name, "ApiClientError");
    assert.equal(error.status, 500);
    return true;
  });

  const attention = { view: "firmware" };
  const blank = render(HardwareHeader, { attention });
  assert.doesNotMatch(blank, /data-counts|0 nodes|Add node/);
  const firmware = render(HardwareHeader, { attention, counts: response.counts });
  assert.match(firmware, /href="\/nodes\?attention=true"/);
  assert.match(firmware, /href="\/onboarding"/);
  assert.match(firmware, /8 nodes/);
  assert.match(firmware, /2 need attention/);
  const nodes = render(HardwareHeader, {
    counts: response.counts, historical: true, attention: { view: "nodes", pressed: true, onToggle() {} },
  });
  assert.match(nodes, /last known/);
  assert.match(nodes, /aria-pressed="true"/);

  const pageSource = await source("../src/features/nodes/NodeInventoryPage.tsx");
  const modelSource = await source("../src/features/nodes/workshopModel.ts");
  assert.match(pageSource, /useFleet\(attention \? \{ attention: true \} : undefined\)/);
  assert.match(pageSource, /useChannel\("nodes"\)/);
  assert.doesNotMatch(pageSource + modelSource, /useNode\(|getNode\(|data:[$]|Unassigned|battery_low|targetVersion|configStatus/);
  const cssSource = await source("../src/features/nodes/NodeInventoryPage.css");
  assert.match(cssSource, /min-height: var\(--touch-target-min\)/);
  assert.match(cssSource, /:focus-visible/);
  assert.doesNotMatch(cssSource, /#[0-9a-fA-F]{3,8}\b|rgba\(/);
  console.log("Fleet production surface checks passed.");
} finally {
  if (previousWindow === undefined) delete globalThis.window;
  else globalThis.window = previousWindow;
  globalThis.fetch = previousFetch;
}
