import { useEffect, useRef, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { Button, Sparkline } from "../../../src/design-system";
import { gaugeSeries, booleanSpans, counterSegments, presentCounter, presentNullableFlag,
  presentEventSeverity, latestCounterValue, presentNumber } from "../../../src/features/nodes/nodeInfoPresentation";
import type { HistoryGauge, HistoryResponse } from "../../../src/api/nodeDetail";
import type { Registration } from "../configurationHub";
import type { Row } from "../interpretation/hub";
import data from "../fixtures/technical-hub.json";

import { stamp } from "../lifecycle";

function Disclosure({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return <details className="ref-freq__adjust ref-evidence" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>{label}<ChevronDown aria-hidden="true" className="ref-more__chev" /></summary>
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
      <pre className="ref-pre" ref={pre} tabIndex={0} aria-label={label}>{JSON.stringify(value, null, 2)}</pre>
      <Button onClick={copy}>Copy {label}</Button>
      <span role="status">{result?.value === value && result?.text}</span>
    </>}
  </Disclosure>;
}

// Each disclosure owns its answer. A failed history request cannot replace its siblings.
function Resource({ children, offline, fail = false, onRetry }: { children: ReactNode; offline: boolean; fail?: boolean; onRetry?: () => void }) {
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setLoaded(true), 200);
    return () => window.clearTimeout(timer);
  }, [attempt]);
  if (!loaded) return <p role="status">Loading history…</p>;
  if (offline || (fail && !attempt)) return <div role="alert">
    <p>{offline ? "Hub unavailable." : "Couldn’t load this history."}</p>
    <Button onClick={() => { onRetry?.(); setLoaded(false); setAttempt(attempt + 1); }}>Retry</Button>
  </div>;
  return children || <p>No entries in this history.</p>;
}

const counters = { wifi_reconnects: "Wi-Fi reconnects", mqtt_reconnects: "MQTT reconnects",
  i2c_resets: "I²C resets", watchdog_resets: "Watchdog resets" };
type Counter = keyof typeof counters;
type Gauge = "battery_voltage" | "battery_percent" | "rssi" | "heap_free";
type Sample = { timestamp: string; usb_present: boolean | null } &
  Record<Gauge, number | HistoryGauge | null> & Record<Counter, number | null>;

function Gauges({ answer, name, label, unit }: {
  answer: HistoryResponse<Sample>; name: Gauge; label: string; unit: string;
}) {
  const mean = gaugeSeries(answer.points, p => p[name]);
  const hourly = answer.source === "downsampled";
  const min = gaugeSeries(answer.points, p => p[name], "min");
  const max = gaugeSeries(answer.points, p => p[name], "max");
  const format = (v: number | null) => presentNumber(v, unit, unit === " V" || hourly ? 2 : 0);
  return <div className="ref-gauge">
    <strong>{label}</strong>
    <Sparkline points={mean.map(p => ({t: Date.parse(p.timestamp), v: p.value}))}
      description={label + (hourly ? " · hourly means" : " · raw observations")} />
    <details>
      <summary>{hourly ? "Mean · minimum · maximum" : "Observations"}</summary>
      <dl className="ref-nc__rows">{mean.map(({timestamp, value}, i) =>
        <div key={timestamp}><dt>{stamp(timestamp)}</dt><dd>{format(value)}
          {hourly && <> · {format(min[i].value)} · {format(max[i].value)}</>}</dd></div>)}</dl>
    </details>
  </div>;
}

function Series({ battery, id, partial, offline }: { battery: boolean; id: string; partial: boolean; offline: boolean }) {
  const [retried, setRetried] = useState(false);
  const [range, setRange] = useState("24h");
  const [resolution, setResolution] = useState("auto");
  const source = (battery ? data.battery : data.diagnostics) as unknown as Record<string, HistoryResponse<Sample>>;
  const answer = source[range + resolution];
  const points = answer.points;
  function controls(label: string, options: string[], selected: string, set: (option: string) => void) {
    return <div role="group" aria-label={label} className="ref-range">{options.map(value =>
      <button key={value} aria-pressed={value === selected} onClick={() => set(value)}>
        {value === "1h" ? "Hourly" : value === "raw" ? "Raw" : value === "auto" ? "Auto" : value}
      </button>)}</div>;
  }
  return <>
    {controls("History time range", ["24h","7d","30d"], range, setRange)}
    {controls("History resolution", ["auto","raw","1h"], resolution, setResolution)}
    <Resource key={range + resolution} offline={offline} fail={partial && !battery && !retried} onRetry={() => setRetried(true)}>
      {answer.node_id !== id ? <p>No history sample supplied for this node.</p> : points.length > 0 && <>
        <p className="ngds-helper">{answer.source === "raw" ? "Raw samples" : "Downsampled · hourly means and last reported states"}</p>
        {battery ? <>
          <Gauges answer={answer} name="battery_voltage" label="Battery voltage" unit=" V" />
          <Gauges answer={answer} name="battery_percent" label="Battery level" unit="%" />
          <details><summary>USB presence</summary>
            {booleanSpans(points, p => p.usb_present).map(span =>
              <p key={span.start}>{stamp(span.start)} – {stamp(span.end)} · {presentNullableFlag(span.value)}</p>)}
          </details>
        </> : <>
          <Gauges answer={answer} name="rssi" label="Signal" unit=" dBm" />
          <Gauges answer={answer} name="heap_free" label="Free heap" unit=" B" />
          <details><summary>Cumulative totals</summary>
            {(Object.keys(counters) as Counter[]).map(k => <div key={k}>
              <strong>{counters[k]} · {presentCounter(latestCounterValue(points,p => p[k]))}</strong>
              {counterSegments(points,p => p[k]).map(segment => <p key={segment.points[0].timestamp}>
                {stamp(segment.points[0].timestamp)} · {segment.points.map(p => presentCounter(p.value)).join(" → ")}
              </p>)}
            </div>)}
          </details>
        </>}
      </>}
    </Resource>
  </>;
}

export function History({ id, r, partial, battery, offline, calibrations, nodeLink }: {
  id: string; r: Registration; partial: boolean; battery: boolean; offline: boolean; calibrations: Row[]; nodeLink: string;
}) {
  const events = data.events.items.filter(e => e.node_id === id);
  const revisions = [{version:r.desired, command:r.read?.command, hardwareCommand:r.hardwareCommand, phase:r.phase}, ...(r.previous ?? [])];
  const commands = revisions.filter(item => item.command || item.hardwareCommand);
  const records = calibrations.filter(row => row.active || row.candidate);
  return <div className="ref-history">
    <Disclosure label="Diagnostics history"><Series {...{id, partial, offline}} battery={false} /></Disclosure>
    {battery && <Disclosure label="Battery history"><Series {...{id, partial, offline, battery}} /></Disclosure>}
    <Disclosure label="Technical node events"><Resource offline={offline}>
      {events.length > 0 && events.map(e => <p key={e.event_id} data-tone={presentEventSeverity(e.severity)}>
        {stamp(e.occurred_at)} · {e.category} · {e.severity} · {e.message}</p>)}
    </Resource></Disclosure>
    <Disclosure label="Command history"><Resource offline={offline}>
      {commands.length > 0 && commands.map(({command,version,hardwareCommand,phase}) => <p key={version}>
        Revision {version} · {command ? <>{command.cmd_type} · {command.command_id} · {command.delivery_status}
          {command.ack_status && " · " + command.ack_status} {command.failure_reason ?? command.ack_reason}</> :
          <>{hardwareCommand} · {phase}</>}</p>)}
    </Resource></Disclosure>
    <Disclosure label="Configuration revision history"><Resource offline={offline}>
      <div>
        {revisions.filter(item => item.version > 3).map(({version}) =>
          <p key={version}>Revision {version}{version === r.applied ? " · Applied" : version === r.desired ? " · Desired" : ""}</p>)}
        {data.revisions.items.map(item => <p key={item.config_version}>Revision {item.config_version}
          {item.config_version === r.applied && " · Applied"} · {item.origin} · {stamp(item.created_at)}</p>)}
      </div>
    </Resource></Disclosure>
    <Disclosure label="Calibration history"><Resource offline={offline}>
      {records.length > 0 && records.map(({target, active, previous, candidate, result}) => <div key={target.device}>
        <strong>{target.device}</strong>
        {active && <p>Active · {stamp(active.calibrated_at)} · {active.calibration_id}</p>}
        {previous?.map(old => <p key={old.calibration_id}>Previous · {stamp(old.calibrated_at)} · {old.calibration_id}</p>)}
        {candidate && result !== "confirmed" && <p>Candidate · {result ?? "pending"}</p>}
      </div>)}
    </Resource></Disclosure>
    <a className="ref-link ref-history__firmware" href={nodeLink}>Firmware history</a>
  </div>;
}
