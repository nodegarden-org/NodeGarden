import { useId, useMemo, useState, type ReactNode } from "react";
import {
  Activity,
  Battery,
  ChevronDown,
  Cpu,
  Radio,
  Settings2,
  ShieldAlert,
  Upload,
  Wifi,
} from "lucide-react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type {
  BatteryHistoryPointDownsampled,
  BatteryHistoryPointRaw,
  ConfigRevision,
  DiagnosticsHistoryPointDownsampled,
  DiagnosticsHistoryPointRaw,
  NodeActionAvailabilityMap,
  NodeAssessmentResponse,
  NodeHistoryParams,
  NodeSnapshot,
  NodeTechnicalEvent,
} from "../../api/nodeDetail";
import type { NodeCommand } from "../../api/commands";
import { NodeOtaPanel } from "../firmware/NodeOtaPanel";
import {
  useNodeBatteryHistory,
  useNodeDiagnosticsHistory,
  useNodeTechnicalEvents,
} from "../../hooks/useNodeDetail";
import { useNodeCommandDetail, useNodeCommandHistory, useRetryCommand } from "../../hooks/useCommands";
import { useNodeConfigState } from "../../hooks/useAnalogScaling";
import { useCalibrationHistory, useCalibrationRecord } from "../../hooks/useCalibrationSession";
import { JsonEvidence } from "../../components/JsonEvidence";
import { formatRelativeTime } from "../../lib/formatters";
import type { NodeTabId, NodeTabRoster } from "./nodeDetailModel";
import {
  UNAVAILABLE,
  booleanSpans,
  commandRetryActivatable,
  counterSegments,
  gaugeSeries,
  isDownsampled,
  latestCounterValue,
  presentAppliedIdentity,
  presentBytes,
  presentCommandLifecycle,
  presentCounter,
  presentEventSeverity,
  presentHistoryError,
  presentInterval,
  presentNullableFlag,
  presentNumber,
  presentRuntimeMode,
  presentSleepPhase,
  presentSleepSchedule,
  presentText,
  TECHNICAL_EVENT_CATEGORIES,
} from "./nodeInfoPresentation";
import "./NodeInfoTab.css";

const HISTORY_RANGES: NonNullable<NodeHistoryParams["range"]>[] = ["24h", "7d", "30d"];
const RESOLUTIONS: NonNullable<NodeHistoryParams["resolution"]>[] = ["auto", "raw", "1h"];
const EVENT_PAGE = 25;
const COMMAND_PAGE = 20;

type Props = {
  node: NodeSnapshot;
  assessment: NodeAssessmentResponse | null;
  /** Assessment-derived availability; null when the assessment is not current. */
  actions: NodeActionAvailabilityMap | null;
  snapshotStale: boolean;
  appliedRevision: ConfigRevision | null;
  appliedRevisionUnavailable: boolean;
  roster: NodeTabRoster;
  onOpenTab: (tab: NodeTabId) => void;
};

/**
 * Node Info — the deepest technical surface.
 *
 * It reads Facts, then Diagnostics, then History and Raw evidence, and each
 * level loads and fails on its own. Nothing here recomputes trust, connectivity,
 * config sync or action availability: those arrive from their canonical
 * resources and Node Info only explains them in more detail.
 */
export function NodeInfoTab({
  node,
  assessment,
  actions,
  snapshotStale,
  appliedRevision,
  appliedRevisionUnavailable,
  roster,
  onOpenTab,
}: Props) {
  const freshness = assessment?.freshness ?? null;
  const signal = assessment?.preconditions.signal ?? null;
  const applied = presentAppliedIdentity(node.config);

  return (
    <div className="ni">
      {snapshotStale && (
        <p className="ni-stale" role="status">
          These are the node facts NodeGarden loaded last. Refreshing the node snapshot failed,
          so they are not confirmed as current.
        </p>
      )}

      {/* ---------------- Level 1 — Facts ---------------- */}
      <section className="ni-level" aria-labelledby="ni-facts-title">
        <header className="ni-level-head">
          <h2 id="ni-facts-title">Facts</h2>
          <p>What this node is and what it last reported. Each value carries the moment it was observed.</p>
        </header>

        <div className="ni-groups">
          <FactGroup icon={<Cpu size={16} />} title="Identity">
            <Fact label="Node ID" value={<code>{node.node_id}</code>} />
            <Fact label="Name" value={presentText(node.name)} />
            <Fact label="Garden" value={presentText(node.garden_name)} />
            <Fact label="System" value={presentText(node.system_name)} />
            <Fact label="Board" value={presentText(node.board_display_name ?? node.board_profile_id)} observedAt={node.hardware_observed_at} />
            <Fact label="Chip" value={presentText(node.chip_model)} observedAt={node.hardware_observed_at} />
            <Fact label="Provisioned" value={node.provisioned_at ? absolute(node.provisioned_at) : UNAVAILABLE} />
          </FactGroup>

          <FactGroup icon={<Wifi size={16} />} title="Connectivity">
            <Fact label="Status" value={connectivityLabel(freshness?.connectivity_status ?? node.connectivity_status)} />
            <Fact label="Last contact" value={freshness?.last_contact_at ?? node.last_seen_at ? relativeWithAbsolute((freshness?.last_contact_at ?? node.last_seen_at)!) : UNAVAILABLE} />
            <Fact label="Offline since" value={node.offline_since ? absolute(node.offline_since) : UNAVAILABLE} />
            <Fact label="IP address" value={node.ip ? <code>{node.ip}</code> : UNAVAILABLE} observedAt={node.ip_observed_at} />
            <Fact
              label="Signal"
              value={signal ? `${presentNumber(signal.rssi_dbm, " dBm")} · ${signalClassLabel(signal.signal_class)}` : presentNumber(node.last_rssi, " dBm")}
              observedAt={signal?.rssi_observed_at ?? node.last_rssi_observed_at}
            />
          </FactGroup>

          <FactGroup icon={<Upload size={16} />} title="Firmware">
            {/* Version and build hash are independent facts with their own
                observation times — one is never stamped with the other's. */}
            <Fact label="Version" value={presentText(node.fw_version)} observedAt={node.fw_version_observed_at} />
            <Fact label="Build hash" value={node.fw_build_hash ? <code>{node.fw_build_hash}</code> : UNAVAILABLE} observedAt={node.fw_build_hash_observed_at} />
          </FactGroup>

          <FactGroup icon={<Battery size={16} />} title="Power">
            <Fact label="Power policy" value={presentText(node.power_policy)} observedAt={node.power_policy_observed_at} />
            <Fact label="USB present" value={presentNullableFlag(node.usb_present)} observedAt={node.usb_present_observed_at} />
            <Fact label="Battery voltage" value={presentNumber(node.battery_voltage, " V", 2)} observedAt={node.battery_voltage_observed_at} />
            <Fact label="Battery charge" value={presentNumber(node.battery_percent, "%")} observedAt={node.battery_percent_observed_at} />
          </FactGroup>

          <FactGroup icon={<Activity size={16} />} title="Runtime and sleep">
            <Fact label="Runtime mode" value={presentRuntimeMode(node.runtime_mode)} observedAt={node.runtime_mode_observed_at} />
            <Fact label="Sleep schedule" value={presentSleepSchedule(freshness?.sleep_schedule ?? "unknown")} />
            <Fact label="Current sleep state" value={presentSleepPhase(freshness?.sleep_phase ?? "unknown")} />
            <Fact label="Expected contact interval" value={presentInterval(freshness?.expected_contact_interval_seconds ?? null)} />
            <Fact label="Next expected contact" value={freshness?.next_expected_contact_at ? absolute(freshness.next_expected_contact_at) : UNAVAILABLE} />
            {(freshness?.sleep_schedule === "unknown" || freshness?.sleep_phase === "unknown") && (
              <p className="ni-note">
                The hub has no confirmed sleep evidence for this node. Sleep is never inferred from power
                policy or from a missing contact.
              </p>
            )}
          </FactGroup>

          <FactGroup icon={<Settings2 size={16} />} title="Configuration">
            <Fact label="Applied revision" value={applied.label} />
            {applied.detail && <p className="ni-note">{applied.detail}</p>}
            <Fact label="Desired revision" value={node.config?.desired_version != null ? `v${node.config.desired_version}` : UNAVAILABLE} />
            <Fact label="Sync status" value={syncLabel(node.config?.sync_status ?? assessment?.preconditions.config.sync_status ?? "unknown")} />
            <Fact label="Confirmed by" value={presentText(node.config?.confirmation_source)} />
            <button type="button" className="ni-link" onClick={() => onOpenTab("config")}>
              Open Config
            </button>
          </FactGroup>

          <FactGroup icon={<Radio size={16} />} title="Hardware">
            {/* Hardware evidence keeps Yes / No / Unknown apart. It never decides
                which tabs exist — Applied Config does that. */}
            <Fact label="Camera detected" value={presentNullableFlag(node.has_camera)} observedAt={node.hardware_observed_at} />
            <Fact label="microSD detected" value={presentNullableFlag(node.has_microsd)} observedAt={node.hardware_observed_at} />
            <Fact label="microSD capacity" value={node.microsd_capacity != null ? `${node.microsd_capacity} MB` : UNAVAILABLE} observedAt={node.hardware_observed_at} />
            <Fact label="PSRAM" value={presentBytes(node.psram_size)} observedAt={node.hardware_observed_at} />
            <Fact label="Flash" value={presentBytes(node.flash_size)} observedAt={node.hardware_observed_at} />
            <DiscoveredHardware node={node} />
            {roster.capabilities.camera.state === "usable" && (
              <button type="button" className="ni-link" onClick={() => onOpenTab("camera")}>
                Open Camera
              </button>
            )}
          </FactGroup>
        </div>

        {node.runtime_mode === "safe_mode" && (
          <SafeModeEvidence node={node} actions={actions} />
        )}

        <OtaEvidence node={node} actions={actions} />
      </section>

      {/* ---------------- Level 2 — Diagnostics ---------------- */}
      <section className="ni-level" aria-labelledby="ni-diagnostics-title">
        <header className="ni-level-head">
          <h2 id="ni-diagnostics-title">Diagnostics</h2>
          <p>Runtime counters as the node reported them. Counters are cumulative totals, not per-day rates.</p>
        </header>

        <CurrentDiagnostics node={node} />

        <Disclosure title="Diagnostics history" description="Signal, heap and cumulative counters over time.">
          {(open) => <DiagnosticsHistory nodeId={node.node_id} open={open} />}
        </Disclosure>

        <Disclosure title="Battery history" description="Voltage, charge and USB presence over time.">
          {(open) => <BatteryHistory nodeId={node.node_id} open={open} />}
        </Disclosure>
      </section>

      {/* ---------------- Level 3 — History / Raw ---------------- */}
      <section className="ni-level" aria-labelledby="ni-evidence-title">
        <header className="ni-level-head">
          <h2 id="ni-evidence-title">History and raw evidence</h2>
          <p>Technical evidence used by NodeGarden. Everything here is read-only.</p>
        </header>

        <Disclosure title="Technical events" description="Connectivity, sensor and lifecycle events recorded by the hub.">
          {(open) => <TechnicalEvents nodeId={node.node_id} open={open} />}
        </Disclosure>

        <Disclosure title="Commands" description="Delivery and acknowledgement history for this node.">
          {(open) => <CommandHistory nodeId={node.node_id} open={open} />}
        </Disclosure>

        <Disclosure title="Configuration evidence" description="The applied revision payload and the desired payload, exactly as the hub stores them.">
          {(open) => (
            <ConfigEvidence
              nodeId={node.node_id}
              open={open}
              appliedRevision={appliedRevision}
              appliedRevisionUnavailable={appliedRevisionUnavailable}
              onOpenConfig={() => onOpenTab("config")}
            />
          )}
        </Disclosure>

        <Disclosure title="Calibration evidence" description="Stored calibration records with their coefficients and reference points.">
          {(open) => <CalibrationEvidence nodeId={node.node_id} open={open} onOpenConfig={() => onOpenTab("config")} />}
        </Disclosure>

        <Disclosure title="Node snapshot" description="The public node resource this page is built from.">
          {() => (
            <JsonEvidence
              label="Node snapshot"
              value={node}
              description="GET /api/nodes/{node_id} — the stable public snapshot."
            />
          )}
        </Disclosure>
      </section>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Fact primitives
// ---------------------------------------------------------------------------

function FactGroup({ icon, title, children }: { icon: ReactNode; title: string; children: ReactNode }) {
  const titleId = useId();
  return (
    <section className="ni-group" aria-labelledby={titleId}>
      <h3 id={titleId}><span aria-hidden="true">{icon}</span>{title}</h3>
      <dl className="ni-facts">{children}</dl>
    </section>
  );
}

/**
 * One fact. `observedAt` belongs to this field alone — a shared page timestamp
 * would claim freshness the hub never reported.
 */
function Fact({ label, value, observedAt }: { label: string; value: ReactNode; observedAt?: string | null }) {
  return (
    <div className="ni-fact">
      <dt>{label}</dt>
      <dd>
        <span>{value}</span>
        {observedAt && <small>Observed {formatRelativeTime(observedAt)} · {absolute(observedAt)}</small>}
      </dd>
    </div>
  );
}

function DiscoveredHardware({ node }: { node: NodeSnapshot }) {
  const discovered = node.discovered_hardware;
  if (!discovered) return <Fact label="Discovered peripherals" value={UNAVAILABLE} />;
  const i2c = discovered.i2c ?? [];
  const oneWire = discovered.onewire?.ds18b20 ?? [];
  return (
    <>
      <Fact label="I²C addresses" value={i2c.length > 0 ? <code>{i2c.join(", ")}</code> : "None reported"} observedAt={node.hardware_observed_at} />
      <Fact label="OneWire DS18B20" value={oneWire.length > 0 ? <code>{oneWire.join(", ")}</code> : "None reported"} observedAt={node.hardware_observed_at} />
    </>
  );
}

// ---------------------------------------------------------------------------
// Safe mode and OTA
// ---------------------------------------------------------------------------

function SafeModeEvidence({ node, actions }: { node: NodeSnapshot; actions: NodeActionAvailabilityMap | null }) {
  return (
    <section className="ni-safe" aria-labelledby="ni-safe-title">
      <header><ShieldAlert size={18} aria-hidden="true" /><h3 id="ni-safe-title">Safe mode evidence</h3></header>
      <dl className="ni-facts">
        <Fact label="Runtime mode" value={presentRuntimeMode(node.runtime_mode)} observedAt={node.runtime_mode_observed_at} />
        <Fact
          label="Reported reason"
          value={node.safe_mode_reason_code ? <code>{node.safe_mode_reason_code}</code> : "Reason unavailable"}
          observedAt={node.safe_mode_reason_code_observed_at}
        />
        <Fact
          label="Entered"
          value={node.safe_mode_entered_at ? absolute(node.safe_mode_entered_at) : UNAVAILABLE}
          observedAt={node.safe_mode_entered_at_observed_at}
        />
      </dl>
      {node.safe_mode_reason_code === null && (
        <p className="ni-note">The node did not report a reason. NodeGarden does not guess one from diagnostic counters.</p>
      )}
      {node.recommended_recovery_action_ids.length > 0 && (
        <div className="ni-recovery">
          <strong>Recommended recovery</strong>
          <ul>
            {node.recommended_recovery_action_ids.map((id) => {
              const action = actions?.[id as keyof NodeActionAvailabilityMap] ?? null;
              return (
                <li key={id}>
                  <span>{RECOVERY_LABELS[id] ?? id}</span>
                  <AvailabilityText action={action} />
                </li>
              );
            })}
          </ul>
          <p className="ni-note">
            The recommendation comes from the node. Whether each action can run is decided by the hub and shown beside it.
          </p>
        </div>
      )}
    </section>
  );
}

const RECOVERY_LABELS: Record<string, string> = {
  config_push: "Push configuration",
  ota_update: "Update firmware",
  enter_on_demand_mode: "Keep awake",
  enter_sleep_mode: "Sleep",
  find: "Find node",
};

/**
 * Single-node firmware evidence and update.
 *
 * Availability is `assessment.actions.ota_update` together with the hub's
 * OTA status for this node (both from the same hub assessment) and the hub's
 * verdict on the firmware — no version string is compared in the browser to
 * decide whether an update is possible.
 */
function OtaEvidence({ node, actions }: { node: NodeSnapshot; actions: NodeActionAvailabilityMap | null }) {
  return (
    <section className="ni-ota" aria-labelledby="ni-ota-title">
      <header><Upload size={17} aria-hidden="true" /><h3 id="ni-ota-title">Firmware update</h3></header>
      <dl className="ni-facts">
        <Fact label="Installed version" value={presentText(node.fw_version)} observedAt={node.fw_version_observed_at} />
      </dl>
      <NodeOtaPanel nodeId={node.node_id} action={actions?.ota_update ?? null} />
    </section>
  );
}

function AvailabilityText({ action }: { action: { availability: string; reason_message: string | null } | null }) {
  if (!action) return <span className="ni-availability">Availability unavailable</span>;
  const label = action.availability === "immediate" ? "Available"
    : action.availability === "queued_until_contact" ? "Queued until contact"
      : action.availability === "read_only" ? "Read only"
        : "Not available";
  return (
    <span className={`ni-availability ni-availability--${action.availability}`}>
      {label}
      {action.reason_message && <em> — {action.reason_message}</em>}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Level 2 — diagnostics
// ---------------------------------------------------------------------------

function CurrentDiagnostics({ node }: { node: NodeSnapshot }) {
  const diagnostics = node.diagnostics;
  if (!diagnostics) {
    return <p className="ni-muted">This node has not reported any runtime diagnostics yet.</p>;
  }
  return (
    <dl className="ni-facts ni-facts--grid">
      <Fact label="Heap free" value={presentBytes(diagnostics.heap_free)} observedAt={diagnostics.heap_free_observed_at} />
      <Fact label="Heap minimum" value={presentBytes(diagnostics.heap_min)} observedAt={diagnostics.heap_min_observed_at} />
      <Fact label="I²C resets" value={presentCounter(diagnostics.i2c_resets)} observedAt={diagnostics.i2c_resets_observed_at} />
      <Fact label="Wi-Fi reconnects" value={presentCounter(diagnostics.wifi_reconnects)} observedAt={diagnostics.wifi_reconnects_observed_at} />
      <Fact label="MQTT reconnects" value={presentCounter(diagnostics.mqtt_reconnects)} observedAt={diagnostics.mqtt_reconnects_observed_at} />
      <Fact label="Watchdog resets" value={presentCounter(diagnostics.watchdog_resets)} observedAt={diagnostics.watchdog_resets_observed_at} />
    </dl>
  );
}

function useHistoryControls() {
  const [range, setRange] = useState<NonNullable<NodeHistoryParams["range"]>>("24h");
  const [resolution, setResolution] = useState<NonNullable<NodeHistoryParams["resolution"]>>("auto");
  return { range, setRange, resolution, setResolution };
}

function HistoryControls({
  range,
  resolution,
  onRange,
  onResolution,
}: {
  range: string;
  resolution: string;
  onRange: (value: NonNullable<NodeHistoryParams["range"]>) => void;
  onResolution: (value: NonNullable<NodeHistoryParams["resolution"]>) => void;
}) {
  return (
    <div className="ni-controls">
      <div className="ni-btn-group" role="group" aria-label="History time range">
        {HISTORY_RANGES.map((value) => (
          <button key={value} type="button" aria-pressed={range === value} className={range === value ? "is-active" : ""} onClick={() => onRange(value)}>
            {value}
          </button>
        ))}
      </div>
      <div className="ni-btn-group" role="group" aria-label="History resolution">
        {RESOLUTIONS.map((value) => (
          <button key={value} type="button" aria-pressed={resolution === value} className={resolution === value ? "is-active" : ""} onClick={() => onResolution(value)}>
            {value === "1h" ? "Hourly" : value === "raw" ? "Raw" : "Auto"}
          </button>
        ))}
      </div>
    </div>
  );
}

export function DiagnosticsHistory({ nodeId, open }: { nodeId: string; open: boolean }) {
  const { range, setRange, resolution, setResolution } = useHistoryControls();
  const query = useNodeDiagnosticsHistory(nodeId, { range, resolution }, open);
  const points = useMemo(
    () => (query.data?.points ?? []) as (DiagnosticsHistoryPointRaw | DiagnosticsHistoryPointDownsampled)[],
    [query.data],
  );
  const downsampled = isDownsampled(query.data);

  const rssi = useMemo(() => mergeGauges(points, (point) => point.rssi, downsampled), [downsampled, points]);
  const heap = useMemo(() => mergeGauges(points, (point) => point.heap_free, downsampled), [downsampled, points]);

  return (
    <div className="ni-history">
      <HistoryControls range={range} resolution={resolution} onRange={setRange} onResolution={setResolution} />
      <HistoryState query={query} label="Diagnostics history" />
      {points.length > 0 && (
        <>
          <ResolutionNote source={query.data?.source} resolution={query.data?.resolution} />
          <GaugeChart title="Signal (RSSI)" unit=" dBm" series={rssi} downsampled={downsampled} />
          <GaugeChart title="Heap free" unit=" B" series={heap} downsampled={downsampled} />
          <CounterTable points={points} />
        </>
      )}
    </div>
  );
}

export function BatteryHistory({ nodeId, open }: { nodeId: string; open: boolean }) {
  const { range, setRange, resolution, setResolution } = useHistoryControls();
  const query = useNodeBatteryHistory(nodeId, { range, resolution }, open);
  const points = useMemo(
    () => (query.data?.points ?? []) as (BatteryHistoryPointRaw | BatteryHistoryPointDownsampled)[],
    [query.data],
  );
  const downsampled = isDownsampled(query.data);
  const voltage = useMemo(() => mergeGauges(points, (point) => point.battery_voltage, downsampled), [downsampled, points]);
  const percent = useMemo(() => mergeGauges(points, (point) => point.battery_percent, downsampled), [downsampled, points]);
  const usb = useMemo(() => booleanSpans(points, (point) => point.usb_present), [points]);

  return (
    <div className="ni-history">
      <HistoryControls range={range} resolution={resolution} onRange={setRange} onResolution={setResolution} />
      <HistoryState query={query} label="Battery history" />
      {points.length > 0 && (
        <>
          <ResolutionNote source={query.data?.source} resolution={query.data?.resolution} />
          <GaugeChart title="Battery voltage" unit=" V" series={voltage} downsampled={downsampled} />
          <GaugeChart title="Battery charge" unit="%" series={percent} downsampled={downsampled} />
          <UsbTimeline spans={usb} />
        </>
      )}
    </div>
  );
}

/** Loading, empty, telemetry-down and cached-failure are four different answers. */
function HistoryState({
  query,
  label,
}: {
  query: { isPending: boolean; isError: boolean; error: unknown; data: unknown; refetch: () => unknown };
  label: string;
}) {
  const hasData = Boolean(query.data);
  if (query.isPending && !hasData) return <p className="ni-muted" role="status">Loading {label.toLowerCase()}…</p>;
  if (query.isError) {
    const presentation = presentHistoryError(query.error);
    return (
      <div className="ni-inline-error" role="alert">
        <strong>{presentation.title}</strong>
        <span>{presentation.message}</span>
        {hasData && <span>The points below are the last ones loaded successfully.</span>}
        {!presentation.request_must_change && (
          <button type="button" className="ni-btn" onClick={() => query.refetch()}>Retry</button>
        )}
      </div>
    );
  }
  const points = (query.data as { points?: unknown[] } | undefined)?.points;
  if (points && points.length === 0) {
    return <p className="ni-muted">No {label.toLowerCase()} was recorded in this range.</p>;
  }
  return null;
}

function ResolutionNote({ source, resolution }: { source?: string; resolution?: string }) {
  if (!source || !resolution) return null;
  return (
    <p className="ni-muted">
      {resolution === "1h"
        ? "Hourly buckets. Gauges show mean, minimum and maximum; counters show the last cumulative value in each bucket."
        : "Raw points as stored."}
    </p>
  );
}

type GaugeSeries = {
  points: { timestamp: string; mean: number | null; min: number | null; max: number | null }[];
};

function mergeGauges<TPoint extends { timestamp: string }>(
  points: TPoint[],
  read: (point: TPoint) => number | { mean: number | null; min: number | null; max: number | null } | null,
  downsampled: boolean,
): GaugeSeries {
  const mean = gaugeSeries(points, read, "mean");
  const min = downsampled ? gaugeSeries(points, read, "min") : mean;
  const max = downsampled ? gaugeSeries(points, read, "max") : mean;
  return {
    points: mean.map((point, index) => ({
      timestamp: point.timestamp,
      mean: point.value,
      min: downsampled ? min[index].value : null,
      max: downsampled ? max[index].value : null,
    })),
  };
}

function GaugeChart({ title, unit, series, downsampled }: { title: string; unit: string; series: GaugeSeries; downsampled: boolean }) {
  const captionId = useId();
  const values = series.points.map((point) => point.mean).filter((value): value is number => value !== null);
  if (values.length === 0) {
    return <p className="ni-muted">{title}: no values were reported in this range.</p>;
  }
  const lowest = Math.min(...values);
  const highest = Math.max(...values);
  const gaps = series.points.length - values.length;
  const summary = `${title}: ${values.length} reported values between ${lowest}${unit} and ${highest}${unit}`
    + (gaps > 0 ? `, ${gaps} intervals without a reported value.` : ".")
    + (downsampled ? " Hourly means with their minimum and maximum." : "");

  return (
    <figure className="ni-chart" aria-labelledby={captionId}>
      <figcaption id={captionId}>{summary}</figcaption>
      <ResponsiveContainer width="100%" height={200}>
        <LineChart data={series.points} margin={{ top: 8, right: 12, bottom: 8, left: 4 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" />
          <XAxis dataKey="timestamp" tickFormatter={shortTime} tick={{ fontSize: 11, fill: "var(--chart-axis)" }} tickLine={false} minTickGap={44} />
          <YAxis tick={{ fontSize: 11, fill: "var(--chart-axis)" }} tickLine={false} axisLine={false} width={62} />
          <Tooltip content={<GaugeTooltip unit={unit} />} />
          {downsampled && <Line type="monotone" dataKey="min" stroke="var(--chart-axis)" strokeWidth={1} dot={false} connectNulls={false} isAnimationActive={false} name="min" />}
          {downsampled && <Line type="monotone" dataKey="max" stroke="var(--chart-axis)" strokeWidth={1} dot={false} connectNulls={false} isAnimationActive={false} name="max" />}
          {/* Gaps stay gaps: a missing value is never joined across. */}
          <Line type="monotone" dataKey="mean" stroke="var(--brand-data)" strokeWidth={2} dot={false} connectNulls={false} isAnimationActive={false} name={downsampled ? "mean" : "value"} />
        </LineChart>
      </ResponsiveContainer>
    </figure>
  );
}

function GaugeTooltip({ active, payload, unit }: { active?: boolean; payload?: Array<{ payload: { timestamp: string; mean: number | null; min: number | null; max: number | null } }>; unit: string }) {
  if (!active || !payload?.length) return null;
  const point = payload[0].payload;
  return (
    <div className="ni-tooltip">
      <span>{absolute(point.timestamp)}</span>
      <strong>{point.mean === null ? "No value" : `${point.mean}${unit}`}</strong>
      {point.min !== null && point.max !== null && <span>min {point.min}{unit} · max {point.max}{unit}</span>}
    </div>
  );
}

const COUNTERS = [
  { key: "i2c_resets", label: "I²C resets" },
  { key: "wifi_reconnects", label: "Wi-Fi reconnects" },
  { key: "mqtt_reconnects", label: "MQTT reconnects" },
  { key: "watchdog_resets", label: "Watchdog resets" },
] as const;

/**
 * Cumulative counters. The last reported total is the fact; a drop between two
 * delivered values is a reset or wrap, reported as a sequence break rather than
 * turned into a negative delta or an average.
 */
function CounterTable({ points }: { points: { timestamp: string; [key: string]: unknown }[] }) {
  return (
    <table className="ni-table">
      <caption>Cumulative counters in this range</caption>
      <thead>
        <tr><th scope="col">Counter</th><th scope="col">Last reported total</th><th scope="col">Sequence</th></tr>
      </thead>
      <tbody>
        {COUNTERS.map(({ key, label }) => {
          const read = (point: { [k: string]: unknown }) =>
            typeof point[key] === "number" ? (point[key] as number) : null;
          const last = latestCounterValue(points, read);
          const segments = counterSegments(points, read);
          return (
            <tr key={key}>
              <th scope="row">{label}</th>
              <td>{last === null ? UNAVAILABLE : last}</td>
              <td>{segments.length > 1 ? `${segments.length} sequences — the counter reset or wrapped` : segments.length === 1 ? "Continuous" : "No values reported"}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function UsbTimeline({ spans }: { spans: { start: string; end: string; value: boolean | null }[] }) {
  if (spans.length === 0) return null;
  return (
    <div className="ni-timeline">
      <h4>USB presence</h4>
      <ol>
        {spans.map((span) => (
          <li key={`${span.start}-${String(span.value)}`} className={`ni-span ni-span--${span.value === null ? "unknown" : span.value ? "on" : "off"}`}>
            <strong>{span.value === null ? "Unknown" : span.value ? "USB present" : "No USB"}</strong>
            <span>{absolute(span.start)}{span.end !== span.start ? ` → ${absolute(span.end)}` : ""}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Level 3 — technical events
// ---------------------------------------------------------------------------

export function TechnicalEvents({ nodeId, open }: { nodeId: string; open: boolean }) {
  const [category, setCategory] = useState<string | null>(null);
  const query = useNodeTechnicalEvents(nodeId, { category: category ?? undefined, limit: EVENT_PAGE }, open);
  const items = query.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <div className="ni-evidence">
      <div className="ni-btn-group" role="group" aria-label="Event category">
        <button type="button" aria-pressed={category === null} className={category === null ? "is-active" : ""} onClick={() => setCategory(null)}>All</button>
        {TECHNICAL_EVENT_CATEGORIES.map((value) => (
          <button key={value} type="button" aria-pressed={category === value} className={category === value ? "is-active" : ""} onClick={() => setCategory(value)}>
            {value}
          </button>
        ))}
      </div>

      {query.isPending && items.length === 0 ? (
        <p className="ni-muted" role="status">Loading technical events…</p>
      ) : query.isError && items.length === 0 ? (
        <div className="ni-inline-error" role="alert">
          <span>Technical events could not be loaded.</span>
          <button type="button" className="ni-btn" onClick={() => void query.refetch()}>Retry</button>
        </div>
      ) : items.length === 0 ? (
        <p className="ni-muted">No technical events have been recorded for this node.</p>
      ) : (
        <ul className="ni-events">
          {items.map((event) => <EventRow key={event.event_id} event={event} />)}
        </ul>
      )}

      {query.isError && items.length > 0 && (
        <p className="ni-inline-error" role="alert">Refreshing technical events failed — the events above are the last ones loaded.</p>
      )}
      {query.hasNextPage && (
        <button type="button" className="ni-btn" onClick={() => void query.fetchNextPage()} disabled={query.isFetchingNextPage}>
          {query.isFetchingNextPage ? "Loading…" : "Load older events"}
        </button>
      )}
    </div>
  );
}

function EventRow({ event }: { event: NodeTechnicalEvent }) {
  const bodyId = useId();
  const [open, setOpen] = useState(false);
  const tone = presentEventSeverity(event.severity);
  return (
    <li className="ni-event">
      <div className="ni-event-head">
        <span className={`ni-tag ni-tag--${tone}`}>{event.severity}</span>
        <span className="ni-tag">{event.category}</span>
        <div className="ni-event-body">
          <strong>{event.message}</strong>
          <small><code>{event.code}</code> · {absolute(event.occurred_at)} · {formatRelativeTime(event.occurred_at)}</small>
        </div>
        {event.details && (
          <button type="button" className="ni-btn ni-btn--quiet" aria-expanded={open} aria-controls={bodyId} onClick={() => setOpen((value) => !value)}>
            Details <ChevronDown size={14} aria-hidden="true" className={open ? "ni-chevron--open" : ""} />
          </button>
        )}
      </div>
      {open && event.details && (
        <div id={bodyId} className="ni-event-detail">
          <JsonEvidence label="Event details" value={event.details} />
        </div>
      )}
    </li>
  );
}

// ---------------------------------------------------------------------------
// Level 3 — commands
// ---------------------------------------------------------------------------

export function CommandHistory({ nodeId, open }: { nodeId: string; open: boolean }) {
  const query = useNodeCommandHistory(nodeId, { limit: COMMAND_PAGE }, open);
  const retry = useRetryCommand(nodeId);
  const [selected, setSelected] = useState<string | null>(null);
  const items = query.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <div className="ni-evidence">
      {query.isPending && items.length === 0 ? (
        <p className="ni-muted" role="status">Loading command history…</p>
      ) : query.isError && items.length === 0 ? (
        <div className="ni-inline-error" role="alert">
          <span>Command history could not be loaded.</span>
          <button type="button" className="ni-btn" onClick={() => void query.refetch()}>Retry</button>
        </div>
      ) : items.length === 0 ? (
        <p className="ni-muted">No commands have been sent to this node.</p>
      ) : (
        <ul className="ni-commands">
          {items.map((command) => (
            <CommandRow
              key={command.command_id}
              nodeId={nodeId}
              command={command}
              selected={selected === command.command_id}
              onSelect={() => setSelected((current) => current === command.command_id ? null : command.command_id)}
              onRetry={() => retry.mutate(command.command_id)}
              retryPending={retry.isPending}
            />
          ))}
        </ul>
      )}

      {query.isError && items.length > 0 && (
        <p className="ni-inline-error" role="alert">Refreshing commands failed — the commands above are the last ones loaded.</p>
      )}
      {retry.isError && (
        <p className="ni-inline-error" role="alert">
          {retry.error instanceof Error ? retry.error.message : "The retry request failed."}
        </p>
      )}
      {query.hasNextPage && (
        <button type="button" className="ni-btn" onClick={() => void query.fetchNextPage()} disabled={query.isFetchingNextPage}>
          {query.isFetchingNextPage ? "Loading…" : "Load older commands"}
        </button>
      )}
    </div>
  );
}

function CommandRow({
  nodeId,
  command,
  selected,
  onSelect,
  onRetry,
  retryPending,
}: {
  nodeId: string;
  command: NodeCommand;
  selected: boolean;
  onSelect: () => void;
  onRetry: () => void;
  retryPending: boolean;
}) {
  const bodyId = useId();
  const lifecycle = presentCommandLifecycle(command);
  const canRetry = commandRetryActivatable(command);

  return (
    <li className="ni-command">
      <div className="ni-command-head">
        <div className="ni-command-body">
          <strong>{command.cmd_type}</strong>
          <span className="ni-command-states">
            {/* Delivery and acknowledgement stay two separate axes, always in text. */}
            <span className={`ni-tag ni-tag--${lifecycle.delivery.tone}`}>Delivery: {lifecycle.delivery.label}</span>
            <span className={`ni-tag ni-tag--${lifecycle.ack?.tone ?? "neutral"}`}>
              Acknowledgement: {lifecycle.ack?.label ?? "None yet"}
            </span>
          </span>
          <small>
            Created {absolute(command.created_at)}
            {command.last_sent_at && ` · sent ${absolute(command.last_sent_at)}`}
            {lifecycle.terminal_at && ` · finished ${absolute(lifecycle.terminal_at)}`}
          </small>
          {lifecycle.reason && <small className="ni-command-reason">{lifecycle.reason}</small>}
          {command.retry_of_command_id && (
            <small>Retry of <code>{command.retry_of_command_id}</code> — the earlier command keeps its own outcome.</small>
          )}
        </div>
        <div className="ni-command-actions">
          <button type="button" className="ni-btn ni-btn--quiet" aria-expanded={selected} aria-controls={bodyId} onClick={onSelect}>
            Evidence <ChevronDown size={14} aria-hidden="true" className={selected ? "ni-chevron--open" : ""} />
          </button>
          {/* Retry follows this command's own availability, not its status. */}
          <button type="button" className="ni-btn" onClick={onRetry} disabled={!canRetry || retryPending}>
            Retry
          </button>
        </div>
      </div>
      {!canRetry && command.retry.reason_message && (
        <p className="ni-note">Retry: {command.retry.reason_message}</p>
      )}
      {selected && (
        <div id={bodyId} className="ni-command-detail">
          <CommandEvidence nodeId={nodeId} commandId={command.command_id} />
        </div>
      )}
    </li>
  );
}

function CommandEvidence({ nodeId, commandId }: { nodeId: string; commandId: string }) {
  const detail = useNodeCommandDetail(nodeId, commandId);
  if (detail.isPending) return <p className="ni-muted" role="status">Loading command evidence…</p>;
  if (detail.isError || !detail.data) {
    return (
      <div className="ni-inline-error" role="alert">
        <span>This command's evidence could not be loaded.</span>
        <button type="button" className="ni-btn" onClick={() => void detail.refetch()}>Retry</button>
      </div>
    );
  }
  return (
    <>
      <JsonEvidence label="Command payload" value={detail.data.payload} description="What the hub sent to the node." />
      <JsonEvidence label="Acknowledgement" value={detail.data.ack_payload} description="What the node sent back." />
    </>
  );
}

// ---------------------------------------------------------------------------
// Level 3 — config and calibration evidence
// ---------------------------------------------------------------------------

function ConfigEvidence({
  nodeId,
  open,
  appliedRevision,
  appliedRevisionUnavailable,
  onOpenConfig,
}: {
  nodeId: string;
  open: boolean;
  appliedRevision: ConfigRevision | null;
  appliedRevisionUnavailable: boolean;
  onOpenConfig: () => void;
}) {
  const configState = useNodeConfigState(nodeId);

  return (
    <div className="ni-evidence">
      <p className="ni-muted">
        Config is edited in the Config tab. This section shows the same revisions as stored payloads.
        <button type="button" className="ni-link" onClick={onOpenConfig}>Open Config</button>
      </p>

      {appliedRevision ? (
        <JsonEvidence
          label={`Applied config · v${appliedRevision.config_version}`}
          value={appliedRevision.body}
          description={`Immutable revision, created ${absolute(appliedRevision.created_at)} (${appliedRevision.origin}).`}
        />
      ) : (
        <p className="ni-muted">
          {appliedRevisionUnavailable
            ? "The applied revision payload could not be loaded. Its version is still known above."
            : open ? "No applied revision payload is available for this node." : ""}
        </p>
      )}

      {configState.isPending ? (
        <p className="ni-muted" role="status">Loading desired configuration…</p>
      ) : configState.isError ? (
        <div className="ni-inline-error" role="alert">
          <span>The desired configuration could not be loaded.</span>
          <button type="button" className="ni-btn" onClick={() => void configState.refetch()}>Retry</button>
        </div>
      ) : configState.data?.desired_config ? (
        <JsonEvidence
          label={configState.data.desired_version != null ? `Desired config · v${configState.data.desired_version}` : "Desired config"}
          value={configState.data.desired_config}
          description="What the hub wants this node to run. It is not necessarily what the node is running."
        />
      ) : (
        <p className="ni-muted">No desired configuration is stored for this node.</p>
      )}
    </div>
  );
}

function CalibrationEvidence({
  nodeId,
  open,
  onOpenConfig,
}: {
  nodeId: string;
  open: boolean;
  onOpenConfig: () => void;
}) {
  const history = useCalibrationHistory(nodeId, open);
  const [selected, setSelected] = useState<string | null>(null);
  const record = useCalibrationRecord(nodeId, selected);
  const items = history.data?.items ?? [];

  return (
    <div className="ni-evidence">
      <p className="ni-muted">
        Calibration is performed in the Config tab. This section shows the stored records.
        <button type="button" className="ni-link" onClick={onOpenConfig}>Open Config</button>
      </p>

      {history.isPending ? (
        <p className="ni-muted" role="status">Loading calibration history…</p>
      ) : history.isError ? (
        <div className="ni-inline-error" role="alert">
          <span>Calibration history could not be loaded.</span>
          <button type="button" className="ni-btn" onClick={() => void history.refetch()}>Retry</button>
        </div>
      ) : items.length === 0 ? (
        <p className="ni-muted">No calibration records are stored for this node.</p>
      ) : (
        <ul className="ni-records">
          {items.map((item) => (
            <li key={item.calibration_id}>
              <button
                type="button"
                className={`ni-record ${selected === item.calibration_id ? "is-active" : ""}`}
                aria-pressed={selected === item.calibration_id}
                onClick={() => setSelected((current) => current === item.calibration_id ? null : item.calibration_id)}
              >
                <strong>{item.device_id}</strong>
                <span className="ni-tag">{item.status}</span>
                <small>{absolute(item.calibrated_at)}</small>
              </button>
            </li>
          ))}
        </ul>
      )}

      {selected && (
        record.isPending ? <p className="ni-muted" role="status">Loading calibration record…</p>
          : record.isError || !record.data ? (
            <div className="ni-inline-error" role="alert">
              <span>This calibration record could not be loaded.</span>
              <button type="button" className="ni-btn" onClick={() => void record.refetch()}>Retry</button>
            </div>
          ) : (
            <JsonEvidence
              label={`Calibration ${record.data.calibration_id}`}
              value={record.data}
              description="Coefficients, reference points and session evidence as stored by the hub."
            />
          )
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Disclosure
// ---------------------------------------------------------------------------

/**
 * Progressive depth. The body is only rendered once opened, which is also what
 * keeps its queries from running until the user asks for them.
 */
function Disclosure({
  title,
  description,
  children,
}: {
  title: string;
  description: string;
  children: (open: boolean) => ReactNode;
}) {
  const bodyId = useId();
  const [open, setOpen] = useState(false);
  return (
    <section className="ni-disclosure">
      <button type="button" className="ni-disclosure-head" aria-expanded={open} aria-controls={bodyId} onClick={() => setOpen((value) => !value)}>
        <ChevronDown size={16} aria-hidden="true" className={open ? "ni-chevron--open" : ""} />
        <span>
          <strong>{title}</strong>
          <small>{description}</small>
        </span>
      </button>
      <div id={bodyId} className="ni-disclosure-body" hidden={!open}>
        {open && children(open)}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function absolute(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function relativeWithAbsolute(iso: string): string {
  return `${formatRelativeTime(iso)} · ${absolute(iso)}`;
}

function shortTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function connectivityLabel(status: string): string {
  if (status === "online") return "Online";
  if (status === "stale") return "Stale";
  if (status === "offline") return "Offline";
  return UNAVAILABLE;
}

function signalClassLabel(signalClass: string): string {
  if (signalClass === "unknown") return "class unavailable";
  return `${signalClass} signal`;
}

function syncLabel(status: string): string {
  if (status === "in_sync") return "In sync";
  if (status === "pending_delivery") return "Pending delivery";
  if (status === "pending_ack") return "Awaiting acknowledgement";
  if (status === "rejected") return "Rejected";
  if (status === "no_config") return "No applied config";
  return UNAVAILABLE;
}
