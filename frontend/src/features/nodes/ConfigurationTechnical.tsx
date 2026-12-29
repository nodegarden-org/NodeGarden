import { useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { BatteryMedium, Cpu, Package, Wifi, ChevronDown } from "lucide-react";
import { apiJsonRequest, ApiClientError } from "../../api/client";
import type { NodeSnapshot, NodeAssessmentResponse, ConfigRevision, NodeActionAvailabilityMap } from "../../api/nodeDetail";
import { Button } from "../../design-system/primitives/Button";
import { buttonClass } from "../../design-system/primitives/buttonClass";
import { useConfigRevisions, useConfigRevisionDetail } from "../../hooks/useNodeConfig";
import { useCalibrationHistory, useCalibrationRecord } from "../../hooks/useCalibrationSession";
import { firmwareNodes, lookOf } from "../firmware/firmwareModel";
import { fwMemory, session as firmwareSession, useOtaRead } from "../firmware/firmwareMemory";
import { Card } from "./ConfigurationCard";
import { RemoveRegistration } from "./RemoveRegistration";
import { BatteryHistory, DiagnosticsHistory, TechnicalEvents, CommandHistory } from "./NodeInfoTab";
import { publicConfiguration } from "./configurationModel";
import type { ConfigSession } from "./useConfiguration";
import { presentBytes, presentCounter, presentInterval, presentNullableFlag, presentNumber,
  presentRuntimeMode, presentSleepPhase, presentSleepSchedule, presentText } from "./nodeInfoPresentation";

function stamp(value?: string | null) {
  return value && Number.isFinite(Date.parse(value)) ? new Date(value).toISOString().slice(0,19).replace("T"," ") + " UTC" : "Unknown";
}

function Fact({ label, value, at }: { label: string; value: ReactNode; at?: string | null }) {
  return <div><dt>{label}</dt><dd>{value}
    {at && <time className="ngds-helper" dateTime={at}>{stamp(at)}</time>}
  </dd></div>;
}

function Disclosure({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return <details className="nc-freq__adjust nc-evidence" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>{label}<ChevronDown aria-hidden="true" className="nc-more__chev" /></summary>
    {open && children}
  </details>;
}

export function Evidence({ label, version, value }: { label: string; version?: number; value: unknown }) {
  const pre = useRef<HTMLPreElement>(null);
  const [result, setResult] = useState<{ text: string; value: unknown }>();
  async function copy() {
    const el = pre.current;
    if (!el) return;
    try {
      await navigator.clipboard.writeText(el.innerText);
      setResult({ text: "Copied", value });
    } catch {
      el.focus();
      window.getSelection()?.selectAllChildren(el);
      setResult({ text: "Use your device’s Copy command.", value });
    }
  }
  return <Disclosure label={label}>
    {!value ? <p>Full public evidence unavailable.</p> : <>
      {version != null && <strong>Revision {version}</strong>}
      <pre className="nc-pre" ref={pre} tabIndex={0} aria-label={label}>{JSON.stringify(value, null, 2)}</pre>
      <Button onClick={copy}>Copy {label}</Button>
      <span role="status">{result?.value === value && result?.text}</span>
    </>}
  </Disclosure>;
}


function Revisions({id,applied,desired}: {id:string;applied?:number|null;desired?:number|null}) {
  const [version,open] = useState<number|null>(null);
  const list = useConfigRevisions(id);
  const detail = useConfigRevisionDetail(id,version);
  if (!list.data) return <p>{list.isError ? "Revision history unavailable." : "Loading revisions…"}</p>;
  return <>{list.data.items.map(r=><div key={r.config_version}>
    <button className="nc-sectionaction" type="button" onClick={()=>open(r.config_version)}>Revision {r.config_version}</button>
    {r.config_version===applied && " · Applied"}{r.config_version===desired && " · Desired"} · {r.origin} · {stamp(r.created_at)}
  </div>)}
  {version !== null && <Evidence label="Selected configuration revision" version={version} value={publicConfiguration(detail.data?.body ?? null)}/>}</>;
}

function CalibrationHistory({id}:{id:string}) {
  const history = useCalibrationHistory(id);
  const [selected,open] = useState<string|null>(null);
  const detail = useCalibrationRecord(id,selected);
  if (!history.data) return <p>{history.isError ? "Calibration history unavailable." : "Loading calibrations…"}</p>;
  return <>{!history.data.items.length && <p>No calibration history.</p>}
    {history.data.items.map(row=><div key={row.calibration_id}>
      <button type="button" className="nc-sectionaction" onClick={()=>open(row.calibration_id)}>{row.device_id} · {row.status}</button>
      <p>{stamp(row.calibrated_at)} · {row.calibration_id}</p>
    </div>)}
    {selected && detail.data && <Evidence label="Calibration record" value={detail.data}/>}
  </>;
}

type TechnicalProps = {
  node:NodeSnapshot; assessment:NodeAssessmentResponse|null; actions:NodeActionAvailabilityMap|null;
  live:boolean; appliedRevision:ConfigRevision|null; session:ConfigSession; rules:ReactNode;
};

function RuntimeActions({node,actions,live}: Pick<TechnicalProps,"node"|"actions"|"live">) {
  const [feedback,set] = useState("");
  const [sending,busy] = useState(false);
  const lock = useRef(false);
  const wake = actions?.enter_on_demand_mode, sleep = actions?.enter_sleep_mode;
  const choices = [["Keep awake", "on-demand", wake],["Sleep","sleep",sleep]] as const;
  return <>
    <div className="nc-nc__buttons">
      {choices.map(([label,path,availability])=>{
        const enabled = live && !sending && (availability?.availability==="immediate" || availability?.availability==="queued_until_contact");
        return <button key={path} type="button" className={buttonClass("secondary")} aria-disabled={!enabled}
          aria-describedby={path==="sleep" && sleep?.reason_message!==wake?.reason_message ? "sleep-block":"awake-block"}
          onClick={async()=>{
            if (!enabled || lock.current) return;
            lock.current=true;busy(true);
            try {
              await apiJsonRequest("/nodes/"+encodeURIComponent(node.node_id)+"/commands/"+path, {
                method:"POST",params:{expected_registration_id:node.registration_id},
              });
              set("Request accepted. Check command history for confirmation.");
            } catch (e) { set(e instanceof ApiClientError && e.status ? e.message : "Outcome unknown. Check command history."); }
            finally {lock.current=false;busy(false);}
          }}>{label}</button>;
      })}
    </div>
    <p className="ngds-helper" id="awake-block">{wake?.reason_message ?? (!live || !wake ? "Runtime actions unavailable." : "")}</p>
    {sleep?.reason_message !== wake?.reason_message && <p className="ngds-helper" id="sleep-block">{sleep?.reason_message}</p>}
    {feedback && <p role="status">{feedback}</p>}
  </>;
}

export function Technical({node:s,assessment,actions,live,appliedRevision,session,rules}:TechnicalProps) {
  const id = s.node_id;
  const schedule = assessment?.freshness;
  const d = s.diagnostics;
  const offline = !live;
  const last = (offline || s.connectivity_status!=="online") && <p className="ngds-helper">Last known · current conditions may have changed.</p>;
  const battery = s.battery_percent !== null || s.battery_voltage !== null || s.power_policy === "battery";
  const command = session.state?.command?.command_id;
  const read = useOtaRead(null);
  const target = read.status?.library?.entries.find(e=>e.current);
  const fw = read.status && firmwareNodes(read.status,key=>lookOf(undefined,key,read.status)).find(f=>f.id===id);
  const ready = live && read.actionable && fw?.group==="ready" && actions?.ota_update.availability==="immediate" &&
    session.phase==="in_sync" && !!target;
  const nodeLink = "/firmware/node/"+encodeURIComponent(id);
  const update = "/firmware/review?" + new URLSearchParams({nodes:id,fw:target?.sha256 ?? "",source:"node"});
  const snapshot = publicSnapshot(s);
  return <>
    <Card title="Firmware" icon={<Package aria-hidden="true" />} action={live && read.live && fw &&
      <Link className={ready ? "nc-sectionaction nc-nc__update" : "nc-sectionaction"}
        aria-label={ready ? "Update this node" : undefined} to={ready ? update : nodeLink}
        onClick={()=>{
          if (ready && target) {
            fwMemory.setFirmware(firmwareSession,null);
            fwMemory.setSelected(firmwareSession,target.sha256,[id]);
          }
        }}>{ready ? "Update" : "Details"}</Link>}>
      <div><strong>{offline ? "Last known · " : ""}{presentText(s.fw_version)}
        {s.fw_build_hash && <> · build <code>{s.fw_build_hash}</code></>}</strong>
        <p className="ngds-helper">{!live || !fw || !read.live ? "Update availability unknown" :
          fw.group==="ready" && !ready ? actions?.ota_update.reason_message ?? "Checking update availability…" : fw.line}</p>
      </div>
    </Card>
    <Card collapsed title="Power & runtime" icon={<BatteryMedium aria-hidden="true" />}>
      <div className="nc-tech">
        {last}
        <dl className="nc-nc__rows">
          <Fact label="Power policy" value={presentRuntimeMode(s.power_policy)} at={s.power_policy_observed_at} />
          <Fact label="Runtime mode" value={presentRuntimeMode(s.runtime_mode)} at={s.runtime_mode_observed_at} />
          <Fact label="Sleep schedule" value={presentSleepSchedule(schedule?.sleep_schedule ?? "unknown")} />
          <Fact label="Sleep phase" value={presentSleepPhase(schedule?.sleep_phase ?? "unknown")} />
          <Fact label="USB present" value={presentNullableFlag(s.usb_present)} at={s.usb_present_observed_at} />
          {battery && <>
            <Fact label="Battery voltage" value={presentNumber(s.battery_voltage," V",2)} at={s.battery_voltage_observed_at} />
            <Fact label="Battery level" value={presentNumber(s.battery_percent,"%")} at={s.battery_percent_observed_at} />
          </>}
          <Fact label="Contact interval" value={presentInterval(schedule?.expected_contact_interval_seconds ?? null)} />
          <Fact label="Next expected contact" value={stamp(schedule?.next_expected_contact_at)} />
        </dl>
        <RuntimeActions node={s} actions={actions} live={live}/>
      </div>
    </Card>
    <Card collapsed title="Diagnostics" icon={<Cpu aria-hidden="true" />}>
      <div className="nc-tech">
        {last}
        <h3><Wifi aria-hidden="true" /> Connectivity</h3>
        <dl className="nc-nc__rows">
          <Fact label="Connection" value={presentRuntimeMode(s.connectivity_status)} />
          <Fact label="Last contact" value={stamp(s.last_seen_at)} />
          <Fact label="IP address" value={presentText(s.ip)} at={s.ip_observed_at} />
          <Fact label="Wi-Fi signal" value={presentNumber(s.last_rssi," dBm")} at={s.last_rssi_observed_at} />
        </dl>
        <h3><Cpu aria-hidden="true" /> Hardware & runtime</h3>
        <dl className="nc-nc__rows">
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
        {actions?.view_history.availability === "read_only" ? <div className="nc-history">
          <Disclosure label="Diagnostics history"><DiagnosticsHistory nodeId={id} open/></Disclosure>
          {battery && <Disclosure label="Battery history"><BatteryHistory nodeId={id} open/></Disclosure>}
          <Disclosure label="Technical node events"><TechnicalEvents nodeId={id} open/></Disclosure>
          <Disclosure label="Command history"><CommandHistory nodeId={id} open/></Disclosure>
          <Disclosure label="Configuration revision history"><Revisions id={id} applied={appliedRevision?.config_version} desired={session.state?.desired_version}/></Disclosure>
          <Disclosure label="Calibration history"><CalibrationHistory id={id}/></Disclosure>
          <Link className="nc-link nc-history__firmware" to={nodeLink}>Firmware history</Link>
        </div> : <p>{actions?.view_history.reason_message ?? "History unavailable."}</p>}
        <h3>Raw data</h3>
        <Evidence label="Public Node Snapshot" value={snapshot}/>
        <Evidence label="Applied configuration" version={appliedRevision?.config_version} value={publicConfiguration(appliedRevision?.body ?? null)}/>
        <Evidence label="Desired configuration" version={session.state?.desired_version ?? undefined} value={publicConfiguration(session.state?.desired_config ?? null)}/>
        <Link className="detail-link" to={"/nodes/"+encodeURIComponent(id)+"/node-info"}>Node info and diagnostics</Link>
        {s.camera_configured && <Link className="detail-link" to={"/nodes/"+encodeURIComponent(id)+"/camera"}>Camera</Link>}
        {rules}
      </div>
    </Card>
    <RemoveRegistration node={s} action={live ? actions?.remove_from_hub ?? null : null}/>
  </>;
}

/** Only public fields, even if a later server adds extra properties. */
function publicSnapshot(s:NodeSnapshot) {
  return {
    registration_id: s.registration_id,
    node_id: s.node_id,
    name: s.name,
    garden_id: s.garden_id,
    garden_name: s.garden_name,
    system_id: s.system_id,
    system_name: s.system_name,
    provisioning_state: s.provisioning_state,
    discovered_at: s.discovered_at,
    provisioned_at: s.provisioned_at,
    board_profile_id: s.board_profile_id,
    board_display_name: s.board_display_name,
    board_identity_source: s.board_identity_source,
    chip_model: s.chip_model,
    psram_size: s.psram_size,
    flash_size: s.flash_size,
    has_camera: s.has_camera,
    camera_capable: s.camera_capable,
    camera_configured: s.camera_configured,
    camera_state: s.camera_state,
    camera_sensor: s.camera_sensor,
    camera_failure_code: s.camera_failure_code,
    camera_observed_at: s.camera_observed_at,
    has_microsd: s.has_microsd,
    microsd_capacity: s.microsd_capacity,
    hardware_observed_at: s.hardware_observed_at,
    connectivity_status: s.connectivity_status,
    last_seen_at: s.last_seen_at,
    offline_since: s.offline_since,
    ip: s.ip,
    ip_observed_at: s.ip_observed_at,
    last_rssi: s.last_rssi,
    last_rssi_observed_at: s.last_rssi_observed_at,
    fw_version: s.fw_version,
    fw_version_observed_at: s.fw_version_observed_at,
    fw_build_hash: s.fw_build_hash,
    fw_build_hash_observed_at: s.fw_build_hash_observed_at,
    power_policy: s.power_policy,
    power_policy_observed_at: s.power_policy_observed_at,
    runtime_mode: s.runtime_mode,
    runtime_mode_observed_at: s.runtime_mode_observed_at,
    usb_present: s.usb_present,
    usb_present_observed_at: s.usb_present_observed_at,
    battery_voltage: s.battery_voltage,
    battery_voltage_observed_at: s.battery_voltage_observed_at,
    battery_percent: s.battery_percent,
    battery_percent_observed_at: s.battery_percent_observed_at,
    safe_mode_reason_code: s.safe_mode_reason_code,
    safe_mode_reason_code_observed_at: s.safe_mode_reason_code_observed_at,
    safe_mode_entered_at: s.safe_mode_entered_at,
    safe_mode_entered_at_observed_at: s.safe_mode_entered_at_observed_at,
    recommended_recovery_action_ids: s.recommended_recovery_action_ids,
    config: s.config && { applied_version:s.config.applied_version,desired_version:s.config.desired_version,
      sent_version:s.config.sent_version,rejected_version:s.config.rejected_version,sync_status:s.config.sync_status,
      confirmation_source:s.config.confirmation_source,reject_reason:s.config.reject_reason, applied_revision_status:s.config.applied_revision_status },
    calibrations: s.calibrations.map(({device_id, sensor_class, calibration_id, slope, offset, calibrated_at})=>
      ({device_id,sensor_class,calibration_id,slope,offset,calibrated_at})),
    discovered_hardware: s.discovered_hardware && {schema_version:s.discovered_hardware.schema_version,
      i2c:s.discovered_hardware.i2c, onewire:{ds18b20:s.discovered_hardware.onewire?.ds18b20}},
    diagnostics: s.diagnostics && {
      heap_free:s.diagnostics.heap_free,
      heap_free_observed_at:s.diagnostics.heap_free_observed_at,
      heap_min:s.diagnostics.heap_min,
      heap_min_observed_at:s.diagnostics.heap_min_observed_at,
      i2c_resets:s.diagnostics.i2c_resets,
      i2c_resets_observed_at:s.diagnostics.i2c_resets_observed_at,
      wifi_reconnects:s.diagnostics.wifi_reconnects,
      wifi_reconnects_observed_at:s.diagnostics.wifi_reconnects_observed_at,
      mqtt_reconnects:s.diagnostics.mqtt_reconnects,
      mqtt_reconnects_observed_at:s.diagnostics.mqtt_reconnects_observed_at,
      watchdog_resets:s.diagnostics.watchdog_resets,
      watchdog_resets_observed_at:s.diagnostics.watchdog_resets_observed_at,
    },
  };
}
