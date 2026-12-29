# Backend TODOs from frontend work

## Apply retention settings to InfluxDB

`retention_days_raw` is documented as changing the live InfluxDB retention
policy through the HTTP API (`docs/influxdb_measurement_design.md:37-46` and
`docs/api_endpoints.md:3566-3581`). The current settings endpoint only updates
the SQLite `hub_settings` row (`hub/nodegarden/settings/api.py:196-213`), so the
displayed setting can diverge from the active policy. This contract-to-source
gap is intentionally not implemented by the Influx reference-qualification
work.
# Backend work surfaced by the frontend extractions

> Living list. Each item is a backend/contract gap the frontend hit while
> extracting the Node Detail work (Move, Config, Rules, Calibration, Camera).
> The frontend degrades honestly around each (TODO in code); this is where the
> real fix lives. Grouped by area. Verify each against `api_endpoints.md` before
> acting — some were reported by an agent describing *client* code, not the
> contract.

## Config tab

- [ ] **`reject_reason` in the config-state response.**
      The Config tab needs a machine reject code to explain a rejected push and
      pick the right fix (edit / firmware / storage). **Note:** `api_endpoints.md`
      *does* specify `reject_reason` as an always-present nullable field
      (config-state notes: "reject_reason is always present"; point 8 "nullable,
      stable field"). An agent audit reported the *running hub* doesn't return it
      yet — so this is an **implementation gap, not a contract gap**: make the hub
      actually emit `reject_reason` (and `rejected_version`) on
      `GET /nodes/:id/config`. Until then the tab falls back to
      `command.ack_reason`.
- [ ] **`sent_version` + `confirmation_source` in `NodeConfigStateFull`.**
      The endpoint returns them (seen in the contract example) but the frontend
      type omits them. Add to the typed read model.
- [ ] **`discovered_hardware` structured type.**
      Currently `Record<string, unknown> | null` on `NodeDetail`. The sensor-row
      "GPIO99 not an analog pin" check needs a shape
      (`{ i2c: string[], onewire: Record<string,string[]>, analog: string[] }`
      per the contract examples). Type it AND verify against a live node response
      before trusting the mismatch check.

## Alert rules

- [ ] **`GET /alerts/rules?reaches_node_id=X` (convenience, non-blocking).**
      The cascade is defined in the contract (rules stack global→garden→system→
      node), but there's no single query for "all rules reaching this node." The
      client currently fans out four scoped queries and merges. A merged endpoint
      would replace that. Nice-to-have.

## Calibration

- [ ] **`NodeCalibration.status` in the Node Detail response.**
      The wizard's result step can't distinguish `pending_apply → applied` vs
      `→ rejected` because `NodeCalibration` (types.ts) carries no `status`.
      Today it honestly shows "pending" and stops. The calibration record *has*
      a status (`pending_apply | active | invalid`); surface it on
      `node.calibrations[]` and the live outcome becomes a small addition.
- [ ] **`calibration_sample` / `calibration_stability` in `WS_EVENT_MAP`
      (optional).** Not required — the wizard uses direct channel listeners for
      the high-frequency stream, which is correct. Only add to the map if some
      query ever needs invalidating on these events.

## Camera (Brief 5 — built; these two gaps remain)

*The Camera tab is built and degrades honestly around both gaps below. Two
contract-freeze docs were written earlier (`CONTRACT_FREEZE_timelapse_poster.md`,
`CONTRACT_FREEZE_timelapse_name.md`) and are NOT yet applied to the backend.
Frontend state: `Timelapse.name` and `Timelapse.has_poster` exist as optional
fields in `api/camera.ts`; the library derives a label from the time range and
shows a play-icon placeholder until the backend fills them. `renameTimelapse`
is wired against the proposed PATCH and fails soft ("naming isn't available
yet") — flip nothing on the frontend when the fields land, it just starts
working.*

- [ ] **Timelapse poster frame.** The camera library must look playable; a
      finished render needs a still to show. `timelapse_assets` has no poster/
      thumbnail field. Backend should write a poster JPEG next to the MP4 at
      render time (one ffmpeg flag), surviving retention. Frontend falls back to
      a play-icon over a neutral tile when absent (`has_poster`).
- [ ] **Timelapse `name` (optional nullable).** For rename/label; derived label
      fallback when null (same pattern as alert-rule name).
- [ ] **Auto-growing timelapse — three gaps (from IA v0.20):**
  - [ ] **Append, don't re-render** — retention would eat the germination frames
        (a correctness requirement, not an optimisation). The API today only
        renders from a range per call.
  - [ ] **An anchor** — which planting event the film belongs to
        (`timelapse_assets` has no such field).
  - [ ] **A lifecycle** — growing / closed-at-harvest (planting+harvest is a
        pair, same lifecycle trap as reminders).

## Cross-cutting / other (from IA + build plan, recorded so they aren't lost)

- [ ] **Deleting a garden — cascade or homeless nodes?** Blocks the honest
      confirmation text for garden delete. Unanswered API question (IA v0.19).
- [ ] **Export (Node Detail readings): format, scope, backend support.** The
      affordance exists; CSV vs XLSX, this-node vs all, and whether the API
      offers it are open.
- [ ] **Per-measurement range/`domain`.** The chart scale is frontend-derived
      from rules ∪ data because no `domain` field exists. Confirm acceptable or
      add a per-measurement range.
- [x] **Hub-side per-measurement state is the contract** — the former
      frontend-derived staleness decision is obsolete. Frontends consume the
      hub result defined in
      [Liveness and measurement staleness](api_endpoints.md#liveness-and-measurement-staleness).
- [ ] **`alert_events.resolution_source = 'user'`** exists in the backend; Alpha
      deliberately doesn't surface user-resolve. (Note, not a task.)

## Notes on process

- The `4a` calibration hook ended up with a slimmer `confirmPoint/save/abort`
  signature (session_id derived internally). If that hook is ever reused
  elsewhere, its signature is the slimmer one, not what an early brief described.
