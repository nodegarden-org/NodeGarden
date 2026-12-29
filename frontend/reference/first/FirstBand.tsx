import { useState, type ReactNode } from "react";
import { Button, Checkbox, SelectField } from "../../src/design-system";
import type { ReferenceParams } from "../daily/DailyApp";
import type { Location } from "../daily/router";
import { WORLD_SCENARIOS, type WorldScenarioId } from "../daily/world";
import { NEXT_EVENT, type FirstParams } from "./params";
import { APPLY_SCENARIOS } from "./fixtures/apply";
import { BOOTSTRAP_SCENARIOS } from "./fixtures/bootstrap";
import { CAMERA_SCENARIOS } from "./fixtures/camera";
import { HARDWARE_SCENARIOS } from "./fixtures/discovery";
import { INSTALLATION_SCENARIOS, type InstallNode, type InstallationScenarioId } from "./fixtures/installation";
import { hub, useHub, type HubEvent } from "./hub";

/**
 * Reference tooling, visibly outside the product: fixture scenarios,
 * pacing, hub reachability, explicit fixture data events, a simulated
 * reload and the trace of every fixture hub answer.
 *
 * Setup outcome (P3-OE7): the outcome selector authors how the hub will
 * answer the NEXT "Set up my node"; a setup already running keeps the
 * outcome it started with, and its own scenario and hub response are
 * shown. Stepping advances the real fixture hub one response at a time.
 * A fresh setup is an explicit new fixture hub, never a switch on the
 * screen. The data events are hub data after a setup, not outcomes.
 *
 * P4 (`variant`, `?journey=manage`): the same band with the management
 * reference's own title and controls first; the P3-only Bootstrap,
 * Installation and Demo controls are not offered there, and data events
 * can be limited to the nodes the management fixtures can answer for.
 */
export type BandVariant = {
  title: string;
  fields: ReactNode;
  feedback?: ReactNode;
  trace?: ReactNode;
  eventNodes?: (nodes: InstallNode[]) => InstallNode[];
};

export function FirstBand({
  params,
  setParams,
  first,
  setFirst,
  location,
  onReload,
  onFresh,
  variant,
}: {
  params: ReferenceParams;
  setParams: (p: ReferenceParams) => void;
  first: FirstParams;
  setFirst: (p: FirstParams) => void;
  location: Location;
  onReload: () => void;
  /** Explicit: a new fixture hub and a new setup from the start, with the selected outcome. */
  onFresh: () => void;
  variant?: BandVariant;
}) {
  const state = useHub();
  const [open, setOpen] = useState(false);
  const settled = Object.values(state.installation.nodes).filter((n) => n.provisioning === "provisioned");
  const provisioned = variant?.eventNodes ? variant.eventNodes(settled) : settled;
  const [eventNode, setEventNode] = useState<string>("");
  const target = provisioned.find((n) => n.nodeId === eventNode) ?? provisioned.at(-1);
  const deliver = (type: HubEvent["type"], unreconcilable = false) => target && hub.deliver(target.nodeId, type, { unreconcilable });
  // The setup this page shows, else the latest one: its own authored outcome and hub response.
  const ops = Object.entries(state.operations);
  const shown = (location.params.op && state.operations[location.params.op] ? [location.params.op, state.operations[location.params.op]] as const : ops.at(-1)) ?? null;
  // No installation controls, operation trace or live IDs in the demo.
  if (first.context === "demo") return (
    <div className="ref-band" role="region" aria-label="Reference controls">
      <p className="ref-band__note">Demo context · read only · example data</p>
      <Button variant="ghost" onClick={onReload}>Simulate reload</Button>
      <details className="ref-band__controls">
        <summary>Reference controls</summary>
        <div className="ref-band__fields">
          <SelectField label="Demo scenario" value={first.demoScenario} onChange={e => setFirst({ ...first, demoScenario: e.target.value as WorldScenarioId })} options={WORLD_SCENARIOS.map(s => ({ value: s.id, label: s.label }))} />
          <Checkbox label="Simulate reduced motion" checked={params.reduceMotion} onChange={e => setParams({ ...params, reduceMotion: e.target.checked })} />
        </div>
      </details>
    </div>
  );

  const restart = (next: FirstParams, hash: string) => {
    setFirst(next);
    window.location.hash = hash;
  };

  return (
    <div className="ref-band" role="region" aria-label="Reference controls">
      <p className="ref-band__note">
        <strong>{variant?.title ?? "Connected reference · P3 first experience"}</strong> · installation context · fixture hub · no device, network, flash or configuration action
      </p>
      <div className="ref-band__receipt">
        {first.pace === "step" && (
          <Button variant="secondary" onClick={() => { Object.keys(hub.get().operations).forEach((id) => hub.advance(id)); hub.tick(); window.dispatchEvent(new Event(NEXT_EVENT)); }}>
            Next hub response
          </Button>
        )}
        <Button variant="ghost" onClick={() => hub.setConnectivity(state.connectivity === "connected" ? "unavailable" : "connected")}>
          {state.connectivity === "connected" ? "Disconnect hub" : "Reconnect hub"}
        </Button>
        <Button variant="ghost" onClick={onReload}>Simulate reload</Button>
        {variant?.feedback}
        {state.liveViews.length > 0 && <span className="ref-band__lease" data-live-leases={state.liveViews.length}>Simulated live view open: {state.liveViews.map((v) => v.nodeId).join(", ")}</span>}
        {first.context === "install" && target && (
          <span className="ref-band__events" role="group" aria-label="Fixture data events">
            <span className="ref-band__eventlabel">Data events after setup:</span>
            {provisioned.length > 1 && (
              <SelectField label="Event node" value={target.nodeId} onChange={(e) => setEventNode(e.target.value)} options={provisioned.map((n) => ({ value: n.nodeId, label: `${n.name} · ${n.nodeId}` }))} />
            )}
            {target.channels.length > 0 && <Button variant="ghost" onClick={() => deliver("sensor_reading")}>Event: sensor reading</Button>}
            {target.channels.length > 0 && <Button variant="ghost" onClick={() => deliver("sensor_error")}>Event: sensor error</Button>}
            {target.channels.length > 0 && <Button variant="ghost" onClick={() => deliver("sensor_reading", true)}>Event without change</Button>}
            {target.applied?.camera && <Button variant="ghost" onClick={() => deliver("capture_ack")}>Event: capture ACK</Button>}
            {target.applied?.camera && <Button variant="ghost" onClick={() => deliver("snapshot_available")}>Event: snapshot stored</Button>}
          </span>
        )}
      </div>
      <details className="ref-band__controls" open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
        <summary>Reference controls · <span className="ref-band__scenario">{location.path}</span></summary>
        <div className="ref-band__fields">
          {variant?.fields}
          {!variant && <SelectField label="Bootstrap status" value={first.bootstrap} onChange={(e) => restart({ ...first, bootstrap: e.target.value }, "#/bootstrap")} options={BOOTSTRAP_SCENARIOS.map((s) => ({ value: s.id, label: s.label }))} />}
          <SelectField label="Hardware" value={first.hardware} onChange={(e) => restart({ ...first, hardware: e.target.value, context: "install" }, "#/start")} options={HARDWARE_SCENARIOS.map((s) => ({ value: s.id, label: s.label }))} />
          <fieldset className="ref-band__outcome" data-setup-outcome>
            <legend>Setup outcome</legend>
            <SelectField
              label="Outcome of the next setup"
              value={first.apply}
              onChange={(e) => setFirst({ ...first, apply: e.target.value })}
              options={APPLY_SCENARIOS.map((s) => ({ value: s.id, label: s.label }))}
              helper="Used by the next “Set up my node”. A setup already running keeps the outcome it started with."
            />
            <p className="ref-band__opline" data-band-operation={shown ? shown[0] : undefined}>
              {shown
                ? <>This setup: <strong>{shown[1].scenario.label}</strong> · hub response {Math.min(shown[1].index + 1, shown[1].scenario.reads.length)} of {shown[1].scenario.reads.length} · <code>{shown[0]}</code></>
                : "No setup sent yet."}
            </p>
            <Checkbox label="Step through hub responses" checked={first.pace === "step"} onChange={(e) => setFirst({ ...first, pace: e.target.checked ? "step" : "auto" })} />
            {first.context === "install" && (
              <span className="ref-band__fresh">
                <Button variant="secondary" onClick={onFresh}>Start a fresh setup with this outcome</Button>
                <span className="ngds-helper">A new fixture hub: the current setup and its records are discarded, and Hardware starts again.</span>
              </span>
            )}
          </fieldset>
          <SelectField label="Camera" value={first.camera} onChange={(e) => setFirst({ ...first, camera: e.target.value })} options={CAMERA_SCENARIOS.map((s) => ({ value: s.id, label: s.label }))} />
          {!variant && <SelectField label="Installation" value={first.installation} onChange={(e) => restart({ ...first, installation: e.target.value as InstallationScenarioId, context: "install" }, "#/")} options={INSTALLATION_SCENARIOS.map((s) => ({ value: s.id, label: s.label }))} />}
          <Checkbox label="Simulate reduced motion" checked={params.reduceMotion} onChange={(e) => setParams({ ...params, reduceMotion: e.target.checked })} />
          {!variant && <a className="ref-link" href="#/bootstrap">Restart at Bootstrap</a>}
          {variant && <a className="ref-link" href={`./daily.html?journey=first&theme=${params.theme}`}>P3 first experience</a>}
          <a className="ref-link" href={`./daily.html?theme=${params.theme}`}>P2 daily reference</a>
          <a className="ref-link" href={`./index.html?theme=${params.theme}`}>P1 component gallery</a>
        </div>
        <details className="ref-trace">
          <summary>Fixture hub trace ({state.trace.length})</summary>
          <ol className="ref-trace__list" data-testid="fixture-trace">
            {state.trace.slice(-14).map((t) => (
              <li key={t.seq}><code>{t.call}</code> → {t.answer}</li>
            ))}
          </ol>
        </details>
        {variant?.trace}
      </details>
    </div>
  );
}
