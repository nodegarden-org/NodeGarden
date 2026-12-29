/**
 * Living Settings — product surface contract.
 *
 * Proves the frozen contract in docs/frontend/SETTINGS_CONTRACT.md against the
 * built surface: the curated inventory (never the API's row list), the
 * confirm-before-PATCH rule for retention reductions, per-setting saves that
 * reconcile with the hub, secrets that never round-trip, and the absence of
 * Maintenance, a Danger Zone and broker rotation.
 *
 * The save lifecycle is asserted through its reducer rather than through a
 * spy: "cancel issued no PATCH" is then a statement about a returned effect,
 * which cannot pass by accident.
 */

import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { runnerImport } from "vite";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";

const root = fileURLToPath(new URL("..", import.meta.url));
const previousWindow = globalThis.window;
const previousFetch = globalThis.fetch;

globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
};

const requests = [];
globalThis.fetch = async (url, options) => {
  requests.push({ url: String(url), method: options?.method ?? "GET" });
  throw new Error("no network in contract tests");
};

try {
  // Settings components import their stylesheet; the runner has no CSS
  // pipeline, so imports of it resolve to an empty module. Style values are
  // asserted against the CSS source itself further down.
  const stubStyles = {
    name: "stub-styles",
    enforce: "pre",
    resolveId(id) {
      // The virtual id must not itself end in .css, or Vite's own CSS
      // transform picks it up again and fails on a module it never loaded.
      return id.endsWith(".css") ? "\0stub-styles.js" : null;
    },
    load(id) {
      return id === "\0stub-styles.js" ? "export default {};" : null;
    },
  };
  const importModule = async (relativePath) =>
    (
      await runnerImport(fileURLToPath(new URL(relativePath, import.meta.url)), {
        root,
        plugins: [stubStyles],
      })
    ).module;
  const source = (path) => readFile(new URL(path, import.meta.url), "utf8");

  const inventory = await importModule("../src/features/settings/settingsInventory.ts");
  const model = await importModule("../src/features/settings/settingsModel.ts");
  const fieldModel = await importModule("../src/features/settings/settingsFieldModel.ts");
  // Resolve the page and providers in one Vite module graph so the SSR
  // exercises the actual query, theme and connection contexts.
  const { module: { SettingsPage, WSContext, ThemeContext, settingsKeys } } =
    await runnerImport("virtual:settings", { root, plugins: [stubStyles, {
      name: "settings-providers",
      resolveId(id) { if (id === "virtual:settings") return "\0settings"; },
      load(id) {
        if (id === "\0settings") return `
          export { default as SettingsPage } from "/src/features/settings/SettingsPage.tsx";
          export { WSContext } from "/src/providers/WebSocketContext.ts";
          export { ThemeContext } from "/src/hooks/useTheme.ts";
          export { settingsKeys } from "/src/hooks/useSettings.ts";
        `;
      },
    }] });
  const { formatFileSize } = await importModule("../src/lib/formatters.ts");

  // ═══════════════════════════════════════════════════════════════
  // 1. The inventory is curated, closed, and matches the hub contract
  // ═══════════════════════════════════════════════════════════════

  const EXPECTED_KEYS = [
    "global_notifications_enabled",
    "snapshot_retention_days",
    "timelapse_retention_days",
    "timelapse_fps",
    "timelapse_resolution",
    "offline_grace_seconds",
    "multiplier",
    "calibration_timeout_seconds",
  ];
  assert.deepEqual(
    [...inventory.SETTING_KEYS].sort(),
    [...EXPECTED_KEYS].sort(),
    "the Alpha inventory is exactly eight settings and is closed",
  );

  const RETIRED_KEYS = [
    "retention_days_raw",
    "retention_days_downsampled",
    "ntp_sync_interval_wired",
    "ntp_sync_interval_battery",
    "first_run_completed_at",
  ];
  for (const key of RETIRED_KEYS) {
    assert.equal(
      inventory.settingDefinition(key),
      undefined,
      `${key} is retired and must never be a control`,
    );
  }

  // The hub is the validator of record; the frontend bounds must be its bounds,
  // or a control could offer a value the API will refuse.
  const hubContract = await source("../../hub/nodegarden/settings/contract.py");
  const hubRanges = new Map();
  for (const match of hubContract.matchAll(
    /key="(\w+)",\s*\n\s*validate=_strict_int\((\d+),\s*(\d+)\)/g,
  )) {
    hubRanges.set(match[1], { min: Number(match[2]), max: Number(match[3]) });
  }
  assert.equal(hubRanges.size, 6, "six integer settings are range-checked by the hub");
  for (const [key, range] of hubRanges) {
    const definition = inventory.settingDefinition(key);
    assert.ok(definition, `${key} is a hub-configurable setting and must be rendered`);
    assert.equal(definition.min, range.min, `${key} min matches the hub`);
    assert.equal(definition.max, range.max, `${key} max matches the hub`);
    for (const preset of definition.presets) {
      assert.ok(
        preset >= range.min && preset <= range.max,
        `${key} preset ${preset} is inside the hub's range`,
      );
    }
  }

  const hubResolutions = hubContract
    .match(/TIMELAPSE_RESOLUTIONS = \(([^)]*)\)/)[1]
    .match(/"([^"]+)"/g)
    .map((value) => value.replaceAll('"', ""));
  assert.deepEqual(
    inventory.choiceSetting("timelapse_resolution").choices.map((choice) => choice.value),
    hubResolutions,
    "the resolution choices are exactly what the renderer supports",
  );

  // The hub's retired list and the frontend's silence about it must agree.
  const internalBlock = hubContract.slice(hubContract.indexOf("INTERNAL_SETTINGS"));
  for (const key of ["retention_days_raw", "ntp_sync_interval_wired"]) {
    assert.ok(internalBlock.includes(key), `${key} is internal on the hub`);
  }

  // ═══════════════════════════════════════════════════════════════
  // 2. Retention: confirmation only on reduction, copy is specific
  // ═══════════════════════════════════════════════════════════════

  const SNAP = "snapshot_retention_days";
  const TL = "timelapse_retention_days";
  assert.equal(model.requiresRetentionConfirmation(SNAP, 180, 90), true);
  assert.equal(model.requiresRetentionConfirmation(SNAP, 90, 180), false);
  assert.equal(model.requiresRetentionConfirmation(SNAP, 90, 90), false);
  assert.equal(model.requiresRetentionConfirmation(TL, 365, 30), true);
  assert.equal(model.requiresRetentionConfirmation("timelapse_fps", 30, 12), false);
  assert.equal(model.requiresRetentionConfirmation("multiplier", 5, 1), false);
  assert.equal(model.requiresRetentionConfirmation(SNAP, "180", 90), false);

  const confirmation = model.retentionConfirmation(SNAP, 90, 30);
  assert.match(confirmation.title, /snapshot history/i);
  assert.match(confirmation.summary, /from 90 days to 30 days/);
  assert.match(confirmation.consequence, /older than 30 days/);
  assert.match(confirmation.consequence, /next cleanup cycle/i);
  assert.match(confirmation.consequence, /cannot be recovered/i);
  assert.equal(confirmation.confirmLabel, "Keep 30 days");
  assert.doesNotMatch(
    `${confirmation.summary} ${confirmation.consequence}`,
    /immediately|right now|deleted now/i,
    "retention copy must never claim deletion happens at save time",
  );
  assert.doesNotMatch(confirmation.title, /are you sure/i);
  const timelapseConfirmation = model.retentionConfirmation(TL, 365, 90);
  assert.match(timelapseConfirmation.consequence, /Timelapses older than 90 days/);

  // ═══════════════════════════════════════════════════════════════
  // 3. The save lifecycle — every path through the reducer
  // ═══════════════════════════════════════════════════════════════

  const snapshotDefinition = inventory.numberSetting(SNAP);
  const context = (storedValue, definition = snapshotDefinition) => ({
    definition,
    storedValue,
  });
  const drive = (events, ctx, start = fieldModel.initialFieldState) => {
    const effects = [];
    let state = start;
    for (const event of events) {
      const result = fieldModel.fieldReducer(state, event, ctx);
      state = result.state;
      if (result.effect) effects.push(result.effect);
    }
    return { state, effects };
  };

  // Reduction: 180 → 90 asks before it writes, and cancelling writes nothing.
  const reduced = drive(
    [{ type: "select", value: "90" }, { type: "submit" }],
    context(180),
  );
  assert.deepEqual(reduced.effects, [], "a reduction must not PATCH before confirmation");
  assert.deepEqual(reduced.state.confirm, { from: 180, nextValue: 90 });

  const cancelled = drive([{ type: "dismiss-confirm" }], context(180), reduced.state);
  assert.deepEqual(cancelled.effects, [], "cancel must issue no PATCH");
  assert.equal(cancelled.state.draft, null, "cancel restores the stored value");
  assert.equal(cancelled.state.confirm, null);
  assert.equal(
    fieldModel.effectiveValue(cancelled.state, context(180)),
    180,
    "the control shows stored truth again after cancel",
  );

  const confirmed = drive([{ type: "confirm" }], context(180), reduced.state);
  assert.deepEqual(
    confirmed.effects,
    [{ type: "patch", value: 90 }],
    "confirming issues exactly one PATCH",
  );
  assert.equal(confirmed.state.status.kind, "saving");

  // Increase: no confirmation, straight to one write.
  const increased = drive(
    [{ type: "select", value: "180" }, { type: "submit" }],
    context(90),
  );
  assert.deepEqual(increased.effects, [{ type: "patch", value: 180 }]);
  assert.equal(increased.state.confirm, null, "an increase must never confirm");

  // Same value: no dialog, and no pointless write.
  const unchanged = drive(
    [{ type: "select", value: "90" }, { type: "submit" }],
    context(90),
  );
  assert.deepEqual(unchanged.effects, [], "re-submitting the stored value writes nothing");
  assert.equal(unchanged.state.confirm, null);

  // Reconciliation: success drops the draft so the refetched value is shown.
  const settled = drive(
    [{ type: "save-succeeded", warning: "Snapshot retention was reduced…" }],
    context(90),
    confirmed.state,
  );
  assert.equal(settled.state.draft, null, "a saved field follows the hub again");
  assert.equal(settled.state.status.kind, "saved");
  assert.match(settled.state.status.warning, /Snapshot retention was reduced/);

  // Failure: the draft survives for a retry, the hub keeps authority.
  const failed = drive(
    [{ type: "save-failed", message: "The hub couldn't be reached…" }],
    context(90),
    increased.state,
  );
  assert.equal(failed.state.status.kind, "error");
  assert.equal(failed.state.draft, 180, "a failed save keeps the attempted value editable");

  // 7 fps stays representable through the custom path.
  const fpsDefinition = inventory.numberSetting("timelapse_fps");
  const custom = drive(
    [
      { type: "select", value: fieldModel.CUSTOM_OPTION },
      { type: "custom-input", text: "7" },
      { type: "submit" },
    ],
    context(24, fpsDefinition),
  );
  assert.deepEqual(
    custom.effects,
    [{ type: "patch", value: 7 }],
    "a valid non-preset frame rate saves as itself",
  );

  const invalidCustom = drive(
    [
      { type: "select", value: fieldModel.CUSTOM_OPTION },
      { type: "custom-input", text: "0" },
      { type: "submit" },
    ],
    context(24, fpsDefinition),
  );
  assert.deepEqual(invalidCustom.effects, [], "an out-of-range custom value never reaches the hub");
  assert.match(invalidCustom.state.validation, /between 1 and 60/);

  for (const bad of ["", "abc", "3.5", "true", "-5", "61"]) {
    assert.equal(
      model.validateNumberDraft(fpsDefinition, bad).ok,
      false,
      `${JSON.stringify(bad)} is not a frame rate`,
    );
  }
  assert.deepEqual(model.validateNumberDraft(fpsDefinition, " 7 "), { ok: true, value: 7 });

  // ═══════════════════════════════════════════════════════════════
  // 4. Presets never rewrite a stored value
  // ═══════════════════════════════════════════════════════════════

  const sevenFps = model.numberOptions(fpsDefinition, 7);
  assert.ok(
    sevenFps.some((option) => option.value === 7 && option.storedOutsidePresets),
    "a stored 7 fps is offered as itself, not rounded to a preset",
  );
  assert.deepEqual(
    model.numberOptions(fpsDefinition, 24).map((option) => option.value),
    [12, 24, 30],
    "a stored preset adds no extra option",
  );
  assert.equal(model.isSupportedValue(fpsDefinition, 7), true);
  assert.equal(model.isSupportedValue(fpsDefinition, 61), false);
  assert.equal(model.isSupportedValue(fpsDefinition, 12.5), false);
  assert.equal(
    model.isSupportedValue(inventory.choiceSetting("timelapse_resolution"), "1024x768"),
    false,
  );

  // ═══════════════════════════════════════════════════════════════
  // 5. Liveness and calibration copy
  // ═══════════════════════════════════════════════════════════════

  const liveness = model.livenessSentence(2, 120);
  assert.match(liveness, /stale after 2 intervals plus 2 minutes/);
  assert.match(liveness, /offline at 3× that window/);
  assert.equal(model.livenessSentence(0, 120), null);
  assert.equal(model.livenessSentence(2, 601), null);
  assert.match(liveness, /2 minutes/);
  assert.doesNotMatch(
    liveness,
    /every node|all nodes|after \d+ (seconds|minutes) offline/i,
    "no single universal offline duration may be claimed",
  );
  assert.match(model.LIVENESS_RELATIVITY_NOTE, /own reporting interval/);
  assert.equal(model.livenessSentence(undefined, 120), null);
  assert.match(
    inventory.settingDefinition("calibration_timeout_seconds").help,
    /does not stop calibration/i,
  );

  // ═══════════════════════════════════════════════════════════════
  // 6. Broker: product labels, status only
  // ═══════════════════════════════════════════════════════════════

  assert.equal(model.brokerCredentialLabel("hub_internal"), "Hub connection credentials");
  assert.equal(model.brokerCredentialLabel("node_shared"), "Node connection credentials");
  assert.equal(model.brokerStatusLabel("active"), "Configured");

  // ═══════════════════════════════════════════════════════════════
  // 7. Media summary is logical media, never disk capacity
  // ═══════════════════════════════════════════════════════════════

  const summary = (overrides = {}) => ({
    snapshot_count: 208,
    snapshot_storage_bytes: 1_503_238_553,
    timelapse_count: 31,
    timelapse_storage_bytes: 86_010_265,
    total_media_bytes: 1_589_248_818,
    calculated_at: "2026-08-19T16:45:37Z",
    ...overrides,
  });
  assert.equal(model.isMediaSummaryEmpty(summary({ snapshot_count: 0, timelapse_count: 0 })), true);
  assert.equal(model.isMediaSummaryEmpty(summary({ snapshot_count: 0 })), false);
  assert.equal(formatFileSize(0), "0 B");
  assert.equal(formatFileSize(1024), "1 KB");
  assert.equal(formatFileSize(5 * 1024 * 1024), "5.0 MB");
  assert.equal(formatFileSize(3 * 1024 * 1024 * 1024), "3.0 GB");

  // 8. Notification gates and test semantics
  // ═══════════════════════════════════════════════════════════════

  const configured = { enabled: true, configured: true };
  assert.deepEqual(model.channelDeliveryState(true, configured), {
    tone: "ok",
    label: "Delivering alerts",
  });
  assert.equal(model.channelDeliveryState(false, configured).label, "Notifications muted");
  assert.equal(
    model.channelDeliveryState(true, { enabled: false, configured: true }).label,
    "Channel disabled",
  );
  assert.equal(
    model.channelDeliveryState(true, { enabled: true, configured: false }).label,
    "Needs credentials",
  );
  assert.match(model.TEST_BYPASS_COPY, /even when notifications are muted or this channel is disabled/i);

  const testedWhileMuted = model.describeTestOutcome(
    { success: true, message: "Sent" },
    { globalEnabled: false, channelEnabled: true },
  );
  assert.equal(testedWhileMuted.kind, "success");
  assert.match(testedWhileMuted.note, /still won't be delivered/i);
  assert.doesNotMatch(
    `${testedWhileMuted.headline} ${testedWhileMuted.note}`,
    /notifications are enabled|alerts will be delivered/i,
    "a successful test must not claim automatic delivery is on",
  );
  const testedNormally = model.describeTestOutcome(
    { success: true, message: "Sent" },
    { globalEnabled: true, channelEnabled: true },
  );
  assert.equal(testedNormally.note, null);

  const failedTest = model.describeTestOutcome(
    { success: false, message: `HTTPError: HTTP Error 404: Not Found` },
    { globalEnabled: true, channelEnabled: true },
  );
  assert.equal(failedTest.kind, "failure");
  assert.match(failedTest.explanation, /bot token and chat ID/i);
  assert.doesNotMatch(failedTest.explanation, /HTTPError|urllib|api\.telegram\.org/i);
  const notConfiguredTest = model.describeTestOutcome(
    { success: false, message: "Not configured" },
    { globalEnabled: true, channelEnabled: true },
  );
  assert.match(notConfiguredTest.explanation, /Replace credentials/);

  // ═══════════════════════════════════════════════════════════════
  // 9. Production routes and independent query states
  const hubSetting = (key, value, extra = {}) => ({
    setting_key: key,
    value,
    description: `hub description for ${key}`,
    updated_at: "2026-08-19T10:00:00Z",
    ...extra,
  });

  const settingsPayload = {
    generation: 1,
    items: [
      hubSetting("snapshot_retention_days", 90),
      hubSetting("timelapse_retention_days", 365),
      hubSetting("timelapse_fps", 24),
      hubSetting("timelapse_resolution", "1280x720"),
      hubSetting("offline_grace_seconds", 120),
      hubSetting("multiplier", 2),
      hubSetting("calibration_timeout_seconds", 300),
      hubSetting("global_notifications_enabled", true),
      // Rows the API returns and the product does not own.
      hubSetting("retention_days_raw", 30),
      hubSetting("retention_days_downsampled", 365),
      hubSetting("ntp_sync_interval_wired", 3600),
      hubSetting("ntp_sync_interval_battery", 21600),
      hubSetting("first_run_completed_at", null),
      hubSetting("future_example", 515150),
    ],
  };

  const channel = (overrides = {}) => ({
    channel_id: "nc_test",
    channel_type: "telegram",
    label: "Grow Room Alerts",
    configured: true,
    enabled: true,
    last_sent_at: "2026-08-19T08:00:00Z",
    last_sent_current: true,
    config_version: 1,
    last_test_id: null,
    ...overrides,
  });

  const renderPage = (path = "", overrides = {}) => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, gcTime: Infinity } },
    });
    client.setQueryData(settingsKeys.list(), overrides.settings ?? settingsPayload);
    client.setQueryData(settingsKeys.notifications(), {
      items: overrides.channels ?? [channel()],
      global_notifications_enabled: overrides.globalEnabled ?? true,
    });
    client.setQueryData(settingsKeys.mediaStorage(), overrides.media ?? summary());
    client.setQueryData(settingsKeys.broker(), {
      items: [
        { role: "hub_internal", username: "nodegarden_hub", status: "active", created_at: "2026-07-04T16:16:05Z" },
        { role: "node_shared", username: "nodegarden_nodes", status: "active", created_at: "2026-07-04T16:16:05Z" },
      ],
    });

    if (overrides.gardens) client.setQueryData(["gardens", "list"], { items: overrides.gardens });
    const h = React.createElement;
    const preference = { choice: "system", theme: "light", temporary: false };
    const theme = { subscribe: () => () => {}, getSnapshot: () => preference };
    const connection = { status: overrides.offline ? "disconnected" : "connected", reconnectedAt: 0 };
    return renderToStaticMarkup(h(QueryClientProvider, { client },
      h(WSContext.Provider, { value: connection },
        h(ThemeContext.Provider, { value: theme },
          h(MemoryRouter, { initialEntries: ["/settings" + path] }, h(SettingsPage))))));
  };

  const overview = renderPage();
  const routes = ["appearance", "gardens-systems", "data-storage", "notifications", "timelapse", "advanced"];
  assert.deepEqual([...overview.matchAll(/href="\/settings\/([\w-]+)"/g)].map(match => match[1]), routes);
  assert.match(overview, /aria-expanded="false"/);
  assert.doesNotMatch(overview, /<select|Node connectivity|Network &amp; Security|<form|role="switch"/);
  assert.match(renderPage("/no-such-category"), /Unknown Settings link/);
  assert.match(renderPage("/appearance"), /aria-pressed="true"[^>]*>[\s\S]*?Match system/);
  assert.match(renderPage("/gardens-systems", { gardens: [] }), /No gardens yet/);
  const gardens = [
    { garden_id: "Garden_A", name: "Terrace", systems: [{ system_id: "A_1", name: "Lettuce" }, { system_id: "ambiguous" }] },
    { garden_id: "Garden_B", name: "Terrace", systems: [{ system_id: "B_2", garden_id: "Garden_A" }, { system_id: "ambiguous" }] },
  ];
  const spaces = renderPage("/gardens-systems", { gardens });
  assert.match(spaces, /Terrace · #Garden_A/);
  assert.match(spaces, /Terrace · #Garden_B/);
  assert.match(spaces, /href="\/gardens\/Garden_A\/systems\/A_1"/);
  assert.doesNotMatch(spaces, /systems\/(ambiguous|B_2)/);
  assert.match(spaces, /href="\/onboarding\?path=garden"/);
  const disconnected = renderPage("/gardens-systems", { gardens, offline: true });
  assert.match(disconnected, /last known gardens/);
  assert.doesNotMatch(disconnected, /Create garden/);
  assert.doesNotMatch(renderPage("/gardens-systems", { offline: true }), /No gardens yet|Create garden/);

  const data = renderPage("/data-storage");
  const direct = renderPage("/timelapse");
  const advanced = renderPage("/advanced");
  const all = data + direct + advanced;
  assert.equal(all.match(/<select/g)?.length, 7);
  assert.doesNotMatch(all, /<select(?![^>]*id=)/);
  assert.doesNotMatch(all, /Rotate|Regenerate|Maintenance|Danger Zone|Save all|Reset all|Save changes|keep forever/i);
  for (const key of [...RETIRED_KEYS, "future_example", "515150", "InfluxDB", "NTP", "sensor history"]) {
    assert.ok(!all.includes(key), key + " must not appear as a setting");
  }
  for (const key of EXPECTED_KEYS.slice(1)) {
    const definition = inventory.settingDefinition(key);
    assert.ok(all.replaceAll("&#x27;", "'").includes(definition.label), definition.label);
  }
  assert.match(data, /208 images/);
  assert.match(data, /31 videos/);
  assert.match(data, /1.59 GB/);
  assert.match(data, /daily cleanup/);
  assert.doesNotMatch(data, /disk|free space|capacity|days until full|% used/i);
  const empty = renderPage("/data-storage", { media: summary({
    snapshot_count: 0, timelapse_count: 0, snapshot_storage_bytes: 0, timelapse_storage_bytes: 0, total_media_bytes: 0,
  }) });
  assert.match(empty, /No stored camera media/);
  assert.match(renderPage("/data-storage", { media: {} }), /Camera media totals are unavailable/);
  assert.match(renderPage("/data-storage", { offline: true }), /last known settings/);
  assert.equal(direct.match(/<select/g)?.length, 2);
  assert.match(direct, /Frame rate/);
  assert.match(direct, /Resolution/);
  assert.match(direct, /Existing videos remain unchanged/);
  const legacy = renderPage("/timelapse", { settings: { generation: 2, items: [
    hubSetting("timelapse_fps", 7), hubSetting("timelapse_resolution", "3840x2160", { unsupported_value: true }),
  ] } });
  assert.match(legacy, /7 fps/);
  assert.match(legacy, /3840x2160 · Legacy/);
  assert.match(legacy, /1280 × 720/);
  assert.match(advanced, /aria-expanded="true"/);
  assert.match(advanced, /Node connectivity[\s\S]*stale after 2 intervals[\s\S]*offline at 3×/);
  assert.match(advanced, /Calibration continues/);
  assert.match(advanced, /Network &amp; Security/);
  assert.doesNotMatch(advanced.split("<details")[0], /node_shared|hub_internal/);
  assert.match(advanced, /<details[\s\S]*Technical details[\s\S]*hub_internal/);

  const channels = renderPage("/notifications");
  const detail = renderPage("/notifications/nc_test");
  assert.match(channels, /Manage global rules/);
  assert.match(channels, /Send notifications/);
  assert.match(channels, /Turning this off stops automatic delivery. Alerts still trigger/);
  assert.match(channels, /Send test sends even when notifications are muted/);
  assert.match(channels, /2026-08-19 08:00:00 UTC/);
  assert.doesNotMatch(channels, /channel history/i);
  const history = renderPage("/notifications/nc_test", { channels: [channel({ config_version: 2, last_sent_current: false })] });
  assert.match(history, /2026-08-19 08:00:00 UTC/);
  assert.match(history, /channel history/i);
  assert.match(channels, /href="\/settings\/notifications\/nc_test"/);
  assert.match(detail, /Channel enabled/);
  for (const text of ["Edit name", "Replace credentials", "Delete channel", "Send test message"]) assert.ok(detail.includes(text));
  assert.match(renderPage("/notifications/missing"), /Channel unavailable/);
  assert.match(renderPage("/notifications", { channels: [] }), /No channels yet/);
  assert.match(renderPage("/notifications/nc_test", { globalEnabled: false }), /Notifications muted/);
  for (const url of ["/notifications/add", "/notifications/nc_test/replace"]) {
    const form = renderPage(url);
    const passwords = form.match(/<input[^>]*type="password"[^>]*>/g);
    assert.equal(passwords?.length, 2);
    for (const field of passwords) {
      assert.match(field, /autocomplete="new-password"/i);
      assert.doesNotMatch(field, / (name|value)=/);
    }
  }
  assert.deepEqual(requests, [], "No configuration requests during render");

  const folder = new URL("../src/features/settings/", import.meta.url);
  const files = await readdir(folder);
  const settingsCode = (await Promise.all(files.filter(f => /\.tsx?$/.test(f))
    .map(f => readFile(new URL(f, folder), "utf8")))).join("\n");
  assert.doesNotMatch(settingsCode, /(^|[^.\w])confirm\s*\(|window\.confirm|rotateBrokerCredential|useMutation/);
  assert.match(settingsCode, /<ConfirmDialog destructive/);
  assert.doesNotMatch(settingsCode, /snapshot_interval|stream_resolution|power_policy|wifi|pin_/i);
  assert.doesNotMatch(await source("../src/hooks/useSettings.ts"), /useMutation/);
  for (const file of files.filter(f => f.endsWith(".css"))) {
    const css = await readFile(new URL(file, folder), "utf8");
    assert.doesNotMatch(css, /#[0-9a-f]{3,8}\b|\brgba?\(|\bhsla?\(|border-radius:\s*\d+px|box-shadow:\s*\d/i);
  }
  const styles = await source("../src/features/settings/SettingsPage.css");
  assert.match(styles, /--touch-target-min/);
  assert.match(styles, /min-width: 58rem/);

  // P4.5b-OE1. Render settings are directly accessible only in Settings.
  const journal = new URL("../src/features/journal/", import.meta.url);
  for (const file of await readdir(journal)) {
    if (/\.tsx?$/.test(file)) {
      assert.doesNotMatch(await readFile(new URL(file, journal), "utf8"),
        /timelapse|usePatchSetting/i, file);
    }
  }

  console.log("settings surface contract: OK");
} finally {
  globalThis.window = previousWindow;
  globalThis.fetch = previousFetch;
}

await import("./test-setting-write.mjs");
await import("./test-notification-operations.mjs");
