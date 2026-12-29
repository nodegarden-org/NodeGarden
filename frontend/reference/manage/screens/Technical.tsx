import { useState, type ReactNode } from "react";
import { BatteryMedium, Cpu, Package, Trash2, Wifi } from "lucide-react";
import { Button, buttonClass, ConfirmDialog } from "../../../src/design-system";
import { presentBytes, presentCounter, presentInterval, presentNullableFlag, presentNumber,
  presentRuntimeMode, presentSleepPhase, presentSleepSchedule, presentText } from "../../../src/features/nodes/nodeInfoPresentation";
import { useHub } from "../../first/hub";
import { configurationHub, type Registration } from "../configurationHub";
import { manageHub, useManageHub } from "../hub";
import { technicalRecord, stamp, desiredBody, type Outcome } from "../lifecycle";
import { firmwareNodes, lookOf } from "../model/firmware";
import { statusNow, useOtaHub } from "../otaHub";
import { current, useCalibration } from "../interpretation/hub";
import data from "../fixtures/technical-hub.json";
import { Card } from "./ConfigurationCard";
import { Evidence, History } from "./History";
import "./technical.css";

export type TechnicalOptions = { partial: boolean; removal: Outcome };

function Fact({ label, value, at }: { label: string; value: ReactNode; at?: string | null }) {
  return <div><dt>{label}</dt><dd>{value}
    {at && <time className="ngds-helper" dateTime={at}>{stamp(at)}</time>}
  </dd></div>;
}

function Remove({ id, name, generation, reason, outcome }: {
  id: string; name: string; generation: number; reason: string | null; outcome: Outcome;
}) {
  const [open, setOpen] = useState(false);
  const op = useManageHub().removal;
  const here = op?.id === id && op.generation === generation;
  const busy = op && ["pending", "unknown", "checking"].includes(op.phase);
  const message = busy && !here ? "Check the removal of " + op.name + " first." : reason;
  return <section className="ref-life" aria-label="Node registration">
    <button type="button" className={buttonClass("destructive")} aria-disabled={!!message || !!busy} aria-describedby="registration-status"
      onClick={() => { if (!message && !busy) setOpen(true); }}>
      <Trash2 aria-hidden="true" /><span>Remove from Hub</span>
    </button>
    <div id="registration-status" role="status">
      {message && <p>{message}</p>}
      {here && <>
        {op.phase === "pending" && <p>Removing {name} from the hub…</p>}
        {op.phase === "checking" && <p>Checking the registration…</p>}
        {op.phase === "unknown" && <p>Removal outcome unknown. Check the registration before trying again.</p>}
        {op.phase === "storage" && <p>{data.storage.message} Some files may already be permanently deleted.</p>}
        {op.phase === "refused" && <p>The hub refused removal. The registration remains active.</p>}
        {op.phase === "retained" && <p>The hub confirmed this registration is still active. Check stored media before trying again.</p>}
        {op.phase === "changed" && <p>Registration changed. Review the current node in Hardware.</p>}
      </>}
    </div>
    {here && op.phase === "unknown" && <Button disabled={!!reason} onClick={() => manageHub.checkRemoval(op)}>Check registration</Button>}
    {open && <ConfirmDialog title={`Remove ${name} from Hub?`} destructive confirmLabel="Remove from Hub"
      description="All stored camera snapshots and timelapses will be permanently deleted, including media from previous reinstallations."
      error={message} onCancel={() => setOpen(false)}
      onConfirm={() => { if (!message && manageHub.remove(id, generation, outcome)) setOpen(false); }}>
      <strong className="ref-life__warning">Deleted camera media cannot be restored.</strong>
      <p>The hub ends the active registration, cancels active commands, ends sessions and invalidates pending calibrations. Other grow history follows its normal retention.</p>
      <p>The device stays as it is. It won’t be reset or reflashed. Automatic rediscovery is not guaranteed.</p>
    </ConfirmDialog>}
  </section>;
}

export function Technical({ id, r, partial, removal }: TechnicalOptions & { id: string; r: Registration }) {
  const state = useHub();
  const m = useManageHub();
  const ota = useOtaHub();
  const calibration = useCalibration();
  const view = technicalRecord(configurationHub.get().seed, id, r.generation);
  if (!view) return <p>Technical evidence unavailable for this registration.</p>;
  const { snapshot: s, actions, schedule } = view;
  const d = s.diagnostics;
  const offline = state.connectivity !== "connected" || state.context !== "install";
  const stale = offline || s.connectivity_status !== "online";
  const { nodes, gardens, systems } = state.installation;
  const n = nodes[id];
  const nodeLink = "#/hardware/firmware/node/" + encodeURIComponent(id);
  const fw = firmwareNodes(statusNow(ota), key => lookOf(state, key, key === id ? r : undefined)).find(item => item.id === id);
  const available = !offline && fw && m.evidence.artifact !== "absent";
  const ready = fw?.group === "ready";
  const running = fw?.entry;
  const last = stale && <p className="ngds-helper">Last known · current conditions may have changed.</p>;
  const command = r.op?.commandId ?? r.hardwareCommand;
  const calibrations = Object.values(calibration).filter(row => row.target.node === id && current(row));
  const config = r.read?.state ?? r.profile.state;
  // Whitelist the public snapshot fields. Never stringify the fixture hub, requests or a stored plan.
  const snapshot = { ...s, name: n.name, garden_id: n.gardenId, system_id: n.systemId,
    garden_name: gardens.find(g => g.id === n.gardenId)?.name ?? null,
    system_name: systems.find(system => system.id === n.systemId)?.name ?? null,
    fw_version: running ? running.fw_version : s.fw_version,
    fw_build_hash: running ? running.fw_build_hash : s.fw_build_hash,
    fw_version_observed_at: running && running.fw_version !== s.fw_version ? null : s.fw_version_observed_at,
    fw_build_hash_observed_at: running && running.fw_build_hash !== s.fw_build_hash ? null : s.fw_build_hash_observed_at,
    config: { ...s.config, desired_version: r.desired, applied_version: r.applied,
      sent_version: r.hardwareCommand ? null : config.sent_version,
      sync_status: r.hardwareCommand ? (r.phase === "in_sync" ? "in_sync" : "unknown") : config.sync_status,
      confirmation_source: r.hardwareCommand ? n.confirmation : config.confirmation_source,
      rejected_version: r.hardwareCommand ? null : config.rejected_version,
      reject_reason: r.hardwareCommand ? null : config.reject_reason },
    calibrations: calibrations.flatMap(({active}) => {
      const record = active?.detail;
      return record ? [{ calibration_id: active.calibration_id, device_id: record.device_id,
        sensor_class: record.sensor_class, slope: record.slope, offset: record.offset, calibrated_at: active.calibrated_at }] : [];
    }) };
  const battery = s.battery_percent !== null || s.battery_voltage !== null || s.power_policy === "battery";
  return <>
    <Card title="Firmware" icon={<Package aria-hidden="true" />} action={available &&
      <a className={ready ? "ref-sectionaction ref-nc__update" : "ref-sectionaction"}
        aria-label={ready ? "Update this node" : undefined}
        href={ready ?
        "#/hardware/firmware/review?nodes=" + encodeURIComponent(id) : nodeLink}>
        {ready ? "Update" : "Details"}</a>}>
      <div><strong>{offline ? "Last known · " : ""}{presentText(snapshot.fw_version)}
        {snapshot.fw_build_hash && <> · build <code>{snapshot.fw_build_hash}</code></>}</strong>
        <p className="ngds-helper">{available ? fw.line : "Update availability unknown"}</p>
      </div>
    </Card>
    <Card collapsed title="Power & runtime" icon={<BatteryMedium aria-hidden="true" />}>
      <div className="ref-tech">
        {last}
        <dl className="ref-nc__rows">
          <Fact label="Power policy" value={presentRuntimeMode(s.power_policy)} at={s.power_policy_observed_at} />
          <Fact label="Runtime mode" value={presentRuntimeMode(s.runtime_mode)} at={s.runtime_mode_observed_at} />
          <Fact label="Sleep schedule" value={presentSleepSchedule(schedule.sleep_schedule)} />
          <Fact label="Sleep phase" value={presentSleepPhase(schedule.sleep_phase)} />
          <Fact label="USB present" value={presentNullableFlag(s.usb_present)} at={s.usb_present_observed_at} />
          {battery && <>
            <Fact label="Battery voltage" value={presentNumber(s.battery_voltage," V",2)} at={s.battery_voltage_observed_at} />
            <Fact label="Battery level" value={presentNumber(s.battery_percent,"%")} at={s.battery_percent_observed_at} />
          </>}
          <Fact label="Contact interval" value={presentInterval(schedule.expected_contact_interval_seconds)} />
          <Fact label="Next expected contact" value={stamp(schedule.next_expected_contact_at)} />
        </dl>
        <div className="ref-nc__buttons">
          <button type="button" className={buttonClass("secondary")} aria-disabled="true" aria-describedby="awake-block">Keep awake</button>
          <button type="button" className={buttonClass("secondary")} aria-disabled="true" aria-describedby={actions.enter_sleep_mode.reason_message === actions.enter_on_demand_mode.reason_message ? "awake-block" : "sleep-block"}>Sleep</button>
        </div>
        <p className="ngds-helper" id="awake-block">{actions.enter_on_demand_mode.reason_message}</p>
        {actions.enter_sleep_mode.reason_message !== actions.enter_on_demand_mode.reason_message &&
          <p className="ngds-helper" id="sleep-block">{actions.enter_sleep_mode.reason_message}</p>}
      </div>
    </Card>
    <Card collapsed title="Diagnostics" icon={<Cpu aria-hidden="true" />}>
      <div className="ref-tech">
        {last}
        <h3><Wifi aria-hidden="true" /> Connectivity</h3>
        <dl className="ref-nc__rows">
          <Fact label="Connection" value={presentRuntimeMode(s.connectivity_status)} />
          <Fact label="Last contact" value={stamp(s.last_seen_at)} />
          <Fact label="IP address" value={presentText(s.ip)} at={s.ip_observed_at} />
          <Fact label="Wi-Fi signal" value={presentNumber(s.last_rssi," dBm")} at={s.last_rssi_observed_at} />
        </dl>
        <h3><Cpu aria-hidden="true" /> Hardware & runtime</h3>
        <dl className="ref-nc__rows">
          <Fact label="Node ID" value={<code>{id}</code>} />
          <Fact label="Board" value={presentText(s.board_display_name)} at={s.hardware_observed_at} />
          {s.chip_model && <Fact label="Chip" value={s.chip_model} at={s.hardware_observed_at} />}
          <Fact label="Free heap" value={presentBytes(d?.heap_free)} at={d?.heap_free_observed_at} />
          <Fact label="Minimum free heap" value={presentBytes(d?.heap_min)} at={d?.heap_min_observed_at} />
          <Fact label="Wi-Fi reconnects" value={presentCounter(d?.wifi_reconnects)} at={d?.wifi_reconnects_observed_at} />
          <Fact label="MQTT reconnects" value={presentCounter(d?.mqtt_reconnects)} at={d?.mqtt_reconnects_observed_at} />
          <Fact label="I²C resets" value={presentCounter(d?.i2c_resets)} at={d?.i2c_resets_observed_at} />
          <Fact label="Watchdog resets" value={presentCounter(d?.watchdog_resets)} at={d?.watchdog_resets_observed_at} />
          {command && <Fact label="Command ID" value={<code>{command}</code>} />}
        </dl>
        <p className="ngds-helper">Reconnects and resets are cumulative totals. Times are UTC.</p>
        <h3>History & evidence</h3>
        {actions.view_history.availability === "read_only" ?
          <History {...{id, r, partial, battery, offline, calibrations, nodeLink}} /> : <p>{actions.view_history.reason_message}</p>}
        <h3>Raw data</h3>
        <Evidence label="Public Node Snapshot" value={calibrations.some(row => row.active && !row.active.detail) ? null : snapshot} />
        <Evidence label="Applied configuration" version={r.applied} value={r.profile.body} />
        <Evidence label="Desired configuration" version={r.desired} value={desiredBody(state, id, r)} />
      </div>
    </Card>
    <Remove id={id} name={n.name} generation={r.generation} outcome={removal}
      reason={offline ? "Reconnect to the hub to manage registration." :
        actions.remove_from_hub.availability === "immediate" ? null : actions.remove_from_hub.reason_message ?? "Removal unavailable."} />
  </>;
}
